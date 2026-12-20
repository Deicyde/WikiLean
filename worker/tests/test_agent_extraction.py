#!/usr/bin/env python3
"""Exercise WikiLean's real gates on two synthetic articles, with no live writes or models."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wikilean.config import BASE_URL, Config
from wlc import extraction as ex
from wlc.common import Answer, ModelError

# Fixture construction runs in a separate interpreter because the pipeline uses bare
# imports. Keep its temporary gate repository and install the pipeline scripts there.
# This exercises the real origin/main and byte checks even on shallow PR checkouts.
FIXTURE = """
import sys, json, shutil
from pathlib import Path
work = Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
from test_extract import ExtractCase, CUTS, FakeApi, envelope_mod, claims_mod
case = ExtractCase()
try:
    case.setUp()
    checkout = Path(sys.argv[3])
    shutil.copytree(case.checkout, checkout)
    repo = Path(sys.argv[2]).parents[2]
    for directory in ("scripts/pipeline", "scripts/articles", "site"):
        source = repo / directory
        paths = source.glob("*.py") if directory == "site" else source.rglob("*.py")
        for path in paths:
            dest = checkout / path.relative_to(repo)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
    data = case.envelope().read_bytes()
    api = FakeApi(data)
    envelope_mod.unpack(data, work / "packages")
    claims_mod.save(work, api.describe(), sys.argv[4])
    print(json.dumps(CUTS))
finally:
    case.doCleanups()
"""


class ExtractionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.state)}))
        self.work = self.state / "extract" / "current"
        self.config = Config(locate_checkout=str(self.state), extract_consent="yes")
        self.site = SimpleNamespace(base_url=BASE_URL, packages=Mock(return_value={"packages": [
            {"mode": "locate", "run_id": "loc-a", "available": True},
            {"mode": "extract", "run_id": "ext-t-1", "available": True},
        ]}))

    def invoke(self, ask=None, dry_run=False):
        return ex.run(site=self.site, config=self.config, state_dir=self.state,
                      ask=ask or Mock(side_effect=AssertionError("No model expected")), dry_run=dry_run)

    def test_preview_cannot_claim_or_call_model(self):
        runner = self.state / ex.RUNNER
        runner.parent.mkdir(parents=True)
        runner.touch()
        with patch.object(ex, "_stage", side_effect=AssertionError("No runner expected")):
            self.assertIn("ext-t-1", self.invoke(dry_run=True)["summary"])
            self.assertFalse(self.work.exists())
            self.config.extract_consent = "no"
            self.assertIsNone(self.invoke())
            self.site.packages.return_value["claims_open"] = False
            self.assertIsNone(self.invoke(dry_run=True))
            self.site.packages.return_value = {"packages": []}
            self.assertIsNone(self.invoke(dry_run=True))

    def test_no_new_claim_before_daily_cap_resets(self):
        runner = self.state / ex.RUNNER
        runner.parent.mkdir(parents=True)
        runner.touch()
        with patch.object(ex, "load_token", return_value=SimpleNamespace(token="wla_" + "x" * 43)), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=75, stderr="claim_quota")):
            with self.assertRaises(ex._Wait):
                ex._stage(self.config, self.work, "claim", "--execute")
        self.assertIsNone(self.invoke())
        self.site.packages.assert_not_called()

    def test_malformed_token_never_reaches_the_runner(self):
        with patch.object(ex, "load_token", return_value=SimpleNamespace(token="unrelated-credential")), \
                patch("subprocess.run") as runner, self.assertRaises(ex.ExtractionError):
            ex._stage(self.config, self.work, "claim", "--execute")
        runner.assert_not_called()

    def test_terminal_rejection_is_released_without_resubmitting(self):
        receipt = {"id": "sub-" + "b"*64, "state": "rejected"}
        ex._save(self.work / "set" / "SEAL.json", {})
        def respond(config, work, stage, *args):
            if stage == "results" and "--execute" in args:
                ex._save(work / "SUBMISSION.json", {"submission": receipt})
                raise ex.ExtractionError("intake declined")
            if stage == "release":
                self.assertIn("gave_up", args)
                raise ex._Wait("later")
        with patch.object(ex, "_stage", side_effect=respond), self.assertRaises(ex._Wait):
            ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "", None, site=self.site)
        with patch.object(ex, "_stage") as stage:
            result = ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "", None, site=self.site)
        stage.assert_called_once_with(self.config, self.work, "release", "--reason", "gave_up", "--execute")
        self.assertEqual(result["outcome"], "skipped")
        self.assertFalse(result["published"])

    def test_only_matching_terminal_status_can_end_a_pending_claim(self):
        sub = "sub-" + "a"*64
        ex._save(self.work / "linked.json", {"id": sub})
        for identity, state in [(sub, "queued"), ("other", "failed"), (sub, "failed")]:
            data = {"submission": {"id": identity, "state": state}}
            self.site.get = Mock(return_value=SimpleNamespace(data=data))
            with patch.object(ex, "_stage", side_effect=[ex.ExtractionError("not accepted"), 0]) as stage:
                if identity == sub and state == "failed":
                    result = ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "", None, site=self.site)
                    self.assertEqual(result["outcome"], "skipped")
                    self.assertIn("gave_up", stage.call_args.args)
                else:
                    with self.assertRaises(ex.ExtractionError):
                        ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "", None, site=self.site)
                    self.assertEqual(stage.call_count, 1)
                self.site.get.assert_called_once_with("/api/submissions/" + sub, authenticated=True, attempts=1)

    def test_give_up_never_submits(self):
        with patch.object(ex, "_cut", return_value=False), patch.object(ex, "_stage") as stage:
            result = ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "a"*40, Mock(), site=self.site)
        self.assertFalse(result["published"])
        stage.assert_called_once_with(self.config, self.work, "release", "--reason", "gave_up", "--execute")

    def test_no_secret_or_provider_command_during_gating(self):
        with patch.dict(os.environ, {"WIKILEAN_AGENT_TOKEN": "secret", "OPENAI_API_KEY": "secret"}), \
                patch.object(ex, "load_token", side_effect=AssertionError("No token expected")), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            ex._stage(self.config, self.work, "run", "--no-reviewer")
            self.assertNotIn("secret", str(run.call_args))
            self.assertNotIn("--execute", run.call_args.args[0])
            with self.assertRaises(ex.ExtractionError):
                ex._stage(self.config, self.work, "run", "--execute", "--no-reviewer")

    def test_quota_and_ctrl_c_keep_the_claim(self):
        for exc in (ModelError("limit", limit=True), KeyboardInterrupt()):
            with patch.object(ex, "_cut", side_effect=exc), patch.object(ex, "_stage") as stage:
                with self.assertRaises(type(exc)):
                    ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "a"*40, Mock(), site=self.site)
                stage.assert_not_called()

    def test_existing_submission_only_rechecks_release(self):
        ex._save(self.work / "linked.json", {"id": "sub-" + "a"*64})
        with patch.object(ex, "_stage", side_effect=[ex._Wait("pending"), 0]) as stage:
            self.assertEqual(ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "", None, site=self.site)["outcome"],
                             "pending")
            self.assertEqual(ex._finish(self.work, self.config, {"run_id": "ext-t-1"}, "", None, site=self.site)["outcome"],
                             "submitted")
            self.assertEqual([c.args[2] for c in stage.call_args_list], ["release", "release"])

    def test_unsupported_origin_is_refused(self):
        runner = self.state / ex.RUNNER
        runner.parent.mkdir(parents=True)
        runner.touch()
        self.site.base_url = "https://example.invalid"
        with self.assertRaises(ex.ExtractionError):
            self.invoke()

    def test_fixture_gates_resume_repair_seal_and_intake_preview(self):
        checkout = self.state / "pipeline"
        fixture = Path(__file__).resolve().parents[2] / ex.RUNNER
        self.config = Config(locate_python=sys.executable, locate_checkout=str(checkout),
                             extract_consent="yes")
        self.work.mkdir(parents=True)
        done = subprocess.run([sys.executable, "-I", "-B", "-c", FIXTURE, str(self.work),
                               str(fixture.parent), str(checkout), BASE_URL],
                              env={"PATH": os.environ["PATH"], "HOME": str(self.state)},
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        cuts = json.loads(done.stdout)
        calls = []
        steps = []
        real = ex._stage

        def model(prompt):
            data = json.loads(prompt.split("including any previous answer.\n", 1)[1])
            sid = "enwiki-11-22" if "gadget" in data["layer"] else "enwiki-33-44"
            calls.append(sid)
            if len(calls) == 2:
                raise ModelError("quota", limit=True)
            rows = [dict(item) for item in cuts[sid]]
            if len(calls) == 1:
                rows[1]["statement"] = "Links to https://example.org are refused."
            if calls.count(sid) > 1 and sid == calls[0]:
                self.assertIn("holds a URL", data["validation_errors"])
            return Answer({"passages": rows, "skips": []}, "fixture", 51)

        def local(config, work, stage, *args):
            steps.append((stage, args))
            if "--execute" not in args:
                return real(config, work, stage, *args)
            if stage == "results":
                ex._save(work / "SUBMISSION.json", {"submission": {"state": "accepted", "id": "sub-" + "a"*64}})
            elif stage not in ("claim", "release"):
                raise AssertionError("No other live stage is allowed")
            return 0

        with patch.object(ex, "_stage", side_effect=local), \
                patch.object(ex, "load_token", side_effect=AssertionError("Offline test")), \
                patch.object(ex, "checkout_problem", side_effect=AssertionError("No fetch")):
            with self.assertRaises(ModelError):
                self.invoke(model)
            self.assertEqual(len(list((self.work / "answers").glob("*.json"))), 1)
            result = self.invoke(model)
        self.assertTrue(result["published"])
        self.assertEqual(len(calls), 4)
        self.assertTrue((self.work / "set" / "SEAL.json").is_file())
        self.assertEqual(sum(len(f.read_text().splitlines())
                             for f in (self.work / "set" / "statements").glob("*.jsonl")), 6)
        self.assertIn(("results", ()), steps)
        self.assertEqual(steps[-1], ("release", ("--reason", "done", "--execute")))
        for key, args in steps:
            if key == "run":
                self.assertNotIn("--execute", args)
                self.assertIn("--no-reviewer", args)
                self.assertIn("--worker-command", args)


if __name__ == "__main__":
    unittest.main()
