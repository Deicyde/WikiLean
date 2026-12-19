#!/usr/bin/env python3
"""Model-independent setup. No network, keychain, installer or provider calls."""
from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wikilean.config import Config
from wikilean.secrets import Stored
from wikilean.site import SiteError
from wlc import onboarding as ob

TOKEN = "wla_" + "A" * 43


class AgentStartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(ob.os.environ, {"XDG_DATA_HOME": self.tmp,
                                                     "XDG_CONFIG_HOME": self.tmp,
                                                     "XDG_STATE_HOME": self.tmp,
                                                     ob.setup.REPO_ENV: ob.setup.REPO_URL}))
        self.config = Config()
        self.world = ob.setup.World(ask=Mock(return_value=""), say=Mock(),
                                    site_factory=Mock(), read_secret=Mock(return_value=TOKEN),
                                    run=Mock(side_effect=AssertionError("no subprocess")))
        self.world.site_factory.return_value.me.return_value = {"role": "agent", "ownerId": "owner"}
        self.enterContext(patch.object(ob.setup, "World", return_value=self.world))
        self.read = self.enterContext(patch.object(ob, "load_token", return_value=None))
        self.save = self.enterContext(patch.object(ob, "store_token", return_value="keychain"))
        self.browser = self.enterContext(patch.object(ob.setup, "receive_token", return_value=TOKEN))
        self.install = self.enterContext(patch.object(ob.setup, "set_up_pipeline", return_value=Config()))
        self.lock = self.enterContext(patch.object(ob.setup, "pipeline_lock", return_value=nullcontext()))
        self.enterContext(patch.object(ob.setup, "step_claude", side_effect=AssertionError("no model login")))

    def tearDown(self):
        self.assertNotIn(TOKEN, str(self.world.say.call_args_list))
        self.assertNotIn("--loop", str(self.world.say.call_args_list))

    def test_default_browser_no_install_or_live_work(self):
        self.assertEqual(ob.start(self.config), 0)
        self.browser.assert_called_once_with(self.world, ob.BASE_URL)
        self.world.read_secret.assert_not_called()
        self.world.site_factory.assert_called_once_with(ob.BASE_URL, TOKEN)
        self.save.assert_called_once_with(TOKEN)
        self.world.ask.assert_called_once()
        self.assertIn("[y/N]", self.world.ask.call_args.args[0])
        self.install.assert_not_called()
        self.lock.assert_not_called()
        self.assertIn("work --dry-run", str(self.world.say.call_args_list))

    def test_hidden_paste_checks_owner_before_saving(self):
        self.world.site_factory.return_value.me.return_value = {"role": "agent"}
        self.assertEqual(ob.start(self.config, paste=True), 1)
        self.browser.assert_not_called()
        self.world.read_secret.assert_called_once()
        self.save.assert_not_called()
        self.assertEqual(self.world.ask.call_count, 0)
        self.world.site_factory.return_value.me.return_value = {"role": "agent", "ownerId": "owner"}
        self.assertEqual(ob.start(self.config, paste=True, links_only=True), 0)
        self.save.assert_called_once_with(TOKEN)
        self.world.ask.assert_not_called()

    def test_reuse_saved_agent_and_skip_setup(self):
        self.read.return_value = Stored(TOKEN, "file")
        self.assertEqual(ob.start(self.config, links_only=True), 0)
        self.world.site_factory.return_value.me.assert_called_once()
        self.browser.assert_not_called()
        self.save.assert_not_called()
        self.world.ask.assert_not_called()
        self.lock.assert_not_called()
        self.assertIn("--only review,tag", str(self.world.say.call_args_list))

    def test_new_pipeline_requires_affirmative_answer(self):
        self.world.ask.return_value = "y"
        self.assertEqual(ob.start(self.config), 0)
        self.lock.assert_called_once()
        self.install.assert_called_once()
        self.assertEqual(self.install.call_args.kwargs, {"new": True})
        self.install.call_args.args[0].say("Retry wikilean start.")
        self.world.say.assert_called_with("Retry wikilean-agent start.")
        self.assertEqual(Config.load().extract_consent, "yes")

    def test_existing_configuration_reused_and_previous_no_requires_consent(self):
        with patch.object(ob, "_installed", return_value=True):
            self.config.extract_consent = "yes"
            self.assertEqual(ob.start(self.config), 0)
            self.world.ask.assert_not_called()
            self.config.extract_consent = "no"
            self.config.save()
            self.assertEqual(ob.start(self.config), 0)
            self.assertEqual(Config.load().extract_consent, "no")
            self.world.ask.return_value = "yes"
            self.assertEqual(ob.start(self.config), 0)
            self.assertEqual(Config.load().extract_consent, "yes")
        self.install.assert_not_called()

    def test_invalid_origin_and_network_error_never_mint_or_overwrite(self):
        self.read.return_value = Stored(TOKEN, "file")
        self.assertEqual(ob.start(Config(base_url="https://example.invalid")), 1)
        self.read.assert_not_called()
        self.world.site_factory.return_value.me.side_effect = SiteError("outage", status=503)
        with self.assertRaises(SiteError):
            ob.start(self.config)
        self.save.assert_not_called()
        self.browser.assert_not_called()

    def test_rejected_environment_token_requires_manual_correction(self):
        self.read.return_value = Stored(TOKEN, "environment")
        self.world.site_factory.return_value.me.side_effect = SiteError("expired", status=401)
        self.assertEqual(ob.start(self.config), 1)
        self.browser.assert_not_called()
        self.save.assert_not_called()

    def test_setup_lock_or_failed_download_never_enables_extraction(self):
        self.world.ask.return_value = "yes"
        self.lock.return_value = None
        self.assertEqual(ob.start(self.config), 1)
        self.install.assert_not_called()
        self.lock.return_value = nullcontext()
        self.install.return_value = None
        self.assertEqual(ob.start(self.config), 1)
        self.assertNotEqual(Config.load().extract_consent, "yes")


if __name__ == "__main__":
    unittest.main()
