#!/usr/bin/env python3
"""End-to-end offline CLI, cancellation, usage and persistence checks."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from wikilean.config import Config
from wikilean.site import Limited, SiteError
from wlc import cli, providers, evidence
from wlc.common import Answer, ModelError, run_child
from wlc.state import State, exclusive


class WorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "state"
        self.store = State(self.root)
        self.addCleanup(self.store.close)
        self.config = Config(interval=5)
        self.driver = providers.Driver("codex")
        self.stdout = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.stdout))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(os.environ, {"WIKILEAN_AGENT": "auto", "WIKILEAN_MODEL": ""}))
        self.enterContext(patch.object(cli, "directory", return_value=self.root))
        self.enterContext(patch.object(Config, "load", return_value=self.config))

    def run_loop(self, results, *args):
        opts = cli.parser().parse_args(["work", "--loop", *args])
        with patch.object(cli, "survey", side_effect=results) as survey:
            code = cli.drive(opts, None, self.config, self.store, self.driver, ["review"], sleep=lambda _: None)
        return code, survey.call_count

    def test_start_forwards_options_without_selecting_a_model(self):
        with patch("wlc.onboarding.start", return_value=0) as start, patch.object(providers, "choose") as choose:
            self.assertEqual(cli.run(["start", "--paste", "--links-only"]), 0)
        start.assert_called_once_with(self.config, paste=True, links_only=True)
        choose.assert_not_called()

    def test_dry_run_keeps_existing_progress_and_calls_no_agent(self):
        self.store.put("cursor", 3)
        def probe(opts, site, config, state, ask, units):
            self.assertEqual(state.get("cursor"), 3)
            state.put("cursor", 7)
            return {"unit":"tag", "outcome":"dry-run", "summary":"preview"}
        with patch.object(cli, "survey", side_effect=probe), patch.object(cli, "load_token") as token, \
                patch.object(providers, "choose") as choose:
            self.assertEqual(cli.run(["work", "--only", "tag", "--dry-run"]), 0)
            token.assert_not_called()
            choose.assert_not_called()
        self.assertEqual(self.store.get("cursor"), 3)
        self.assertEqual(list(self.store.recent()), [])

    def test_selection_and_invalid_combinations(self):
        for args in (["--only", "tag", "--skip", "tag"], ["--pageid", "1", "--only", "extract"],
                     ["--command=tool"], ["--agent","ollama"], ["--only", "unknown"], ["--max-rounds","0"],
                     ["--preview","--loop"], ["--interval","1"], ["--preview","--dry-run"]):
            with self.subTest(args=args), self.assertRaises(SystemExit), patch.object(cli, "connect", side_effect=AssertionError):
                cli.run(["work", *args])
        with patch.object(cli, "work", return_value=0) as run:
            cli.run(["work", "--skip", "extract,tag"])
            self.assertEqual(run.call_args.args[2], ["review"])

    def test_check_auth_is_mandatory_and_endpoint_is_fixed(self):
        with patch.object(cli, "load_token", return_value=None):
            self.assertEqual(cli.run(["work", "--only", "tag"]), 1)
        with patch.object(cli, "load_token", side_effect=AssertionError):
            self.config.base_url = "https://example.com"
            self.assertEqual(cli.run(["work"]), 1)

    def test_invalid_token_is_never_sent_to_the_site(self):
        with patch.object(cli, "load_token", return_value=Mock(token="unrelated-credential")), \
                patch.object(cli, "Site") as site:
            self.assertEqual(cli.run(["work", "--only", "review"]), 1)
        site.assert_not_called()
        self.assertNotIn("unrelated-credential", self.stdout.getvalue())

    def test_preview_executes_custom_backend_in_clean_environment(self):
        script = self.root / "judge.py"
        script.write_text('import json,sys,os\nq=json.load(sys.stdin)\nassert q["model"]=="tiny"\n'
                          'assert "WIKILEAN_AGENT_TOKEN" not in os.environ\nprint(json.dumps({"verdict":"unsure"}))')
        def preview(opts, site, config, state, ask, units):
            self.assertTrue(opts.preview)
            self.assertEqual(units, ["review","tag"])
            self.assertEqual(ask("Example").value["verdict"], "unsure")
            return {"unit": "review", "outcome":"skipped", "summary":"unsure"}
        with patch.object(cli, "survey", side_effect=preview), patch.object(cli, "load_token", side_effect=AssertionError):
            self.assertEqual(cli.run(["work", "--preview", "--agent", "command", "--model", "tiny",
                                      "--command", f'"{sys.executable}" "{script}"', "--json"]), 0)
        self.assertEqual(json.loads(self.stdout.getvalue().splitlines()[-1])["calls"], 1)

    def test_capped_rounds_and_unique_receipts(self):
        queued = {"outcome":"pending", "published":True, "summary":"waiting", "submission":"1"}
        other = dict(queued, submission="2")
        self.assertEqual(self.run_loop([queued.copy(), queued.copy(), other], "--max-submissions","2"), (0,3))
        self.assertEqual(self.run_loop([{"outcome":"idle"}]*4, "--max-rounds","3"), (0,3))

    def test_http_pause_survives_restart(self):
        exc = Limited("wait", status=429, retry_after=120)
        self.assertEqual(self.run_loop([exc], "--max-rounds", "1"), (75,1))
        with contextlib.closing(State(self.root)) as other:
            self.assertGreater(other.get("pause"), time.time()+110)

    def test_outage_stops_after_three(self):
        self.assertEqual(self.run_loop([SiteError("offline")]*3), (1,3))

    def test_nonrecoverable_login_or_quota_stops(self):
        for exc in [SiteError("login", status=403), ModelError("limit", limit=True)]:
            with self.assertRaises(type(exc)):
                self.run_loop([exc])
        self.assertIn("limit", [r["outcome"] for r in self.store.recent()])

    def test_provider_selection_is_sticky(self):
        with patch.object(providers, "check", side_effect=[ModelError("absent"), "ready"]) as check:
            self.assertEqual(providers.choose("auto"), ("claude", "ready"))
            self.assertEqual([c.args[0] for c in check.call_args_list], ["codex", "claude"])
        with patch("wlc.codex.ask", side_effect=ModelError("quota", limit=True)), \
                patch("wlc.other.ask_claude", side_effect=AssertionError), self.assertRaises(ModelError):
            self.driver("hello")

    def test_bad_model_stops_before_claim_or_provider_process(self):
        # The generic CLI permits slashes in command and local model IDs.
        # Neither subscription CLI accepts that syntax, even in auto mode.
        self.config.extract_consent = "yes"
        with patch.object(cli, "connect", return_value=(Mock(), True)), \
                patch.object(cli, "extraction_ready", return_value=True), \
                patch.object(cli.extraction, "run", side_effect=AssertionError("no claims")), \
                patch("wlc.codex.run_child", side_effect=AssertionError("no Codex process")), \
                patch("wlc.other.run_child", side_effect=AssertionError("no Claude process")):
            for agent in ("codex", "claude", "auto"):
                with self.subTest(agent=agent):
                    self.assertEqual(cli.run(["work", "--only", "extract", "--agent", agent,
                                              "--model", "provider/model"]), 1)
        self.assertIn("Invalid Codex model ID", self.stdout.getvalue())
        self.assertIn("Invalid Claude model name", self.stdout.getvalue())

    def test_call_limit_and_provider_token_reporting(self):
        self.driver.max_calls = 1
        with patch("wlc.codex.ask", return_value=Answer({}, "model", 2, 333)) as ask:
            self.driver("one")
            with self.assertRaises(providers.BudgetReached):
                self.driver("two")
            self.assertEqual(self.driver.tokens, 333)
            ask.assert_called_once()

    def test_exclusive_lock_and_reopen(self):
        with exclusive(self.root):
            with self.assertRaises(RuntimeError), exclusive(self.root):
                pass
        with exclusive(self.root):
            pass
        self.store.mark("example", "dispatching")
        with contextlib.closing(State(self.root)) as after:
            self.assertTrue(after.seen("example"))

    def test_subprocess_is_reaped_on_timeout(self):
        with self.assertRaises(ModelError):
            run_child([sys.executable, "-c", "import time; time.sleep(30)"], data="", cwd=str(self.root), env={}, timeout=0.1)

    def test_source_allowlist_and_unambiguous_match(self):
        good = {"repo": "https://github.com/acme/lib", "commit":"a"*40}
        with patch.object(evidence, "_source", return_value="theorem hello : True := trivial") as src:
            self.assertIn("hello", evidence.excerpt(good, "A.B", "A.hello"))
            self.assertTrue(src.call_args.args[0].startswith("https://raw.githubusercontent.com/acme/lib/"))
            self.assertEqual(evidence.excerpt(dict(good, repo="https://bad.test/owner/repo"), "A", "hello"), "")
            self.assertEqual(evidence.excerpt(good, "../../etc", "hello"), "")
            src.assert_called_once()
            src.return_value = "theorem hello : True\ntheorem hello : False"
            self.assertEqual(evidence.excerpt(good, "A", "hello"), "")

    def test_source_outage_is_not_cached(self):
        source = "https://raw.githubusercontent.com/an/example/test"
        evidence._source.cache_clear()
        with patch.object(evidence.urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = TimeoutError
            for _ in range(2):
                with self.assertRaises(evidence.SourceUnavailable):
                    evidence._source(source)
            self.assertEqual(opener.return_value.open.call_count, 2)

    def test_custom_loop_two_rounds_and_resume(self):
        from test_agent_links import article, LIB, TAG, YES, PAIR, DECL, MODULE
        from types import SimpleNamespace
        script = self.root / "driver.py"
        script.write_text(
            "import json,sys\nrequest=json.load(sys.stdin)\n"
            "assert request['model']=='tiny'\n"
            f"print(json.dumps({YES!r} if request['prompt'].startswith('Audit') else {TAG!r}))")
        site = Mock()
        site.article.return_value = article()
        site.overlay.return_value = []
        site.universe.return_value = {"libraries": [LIB]}
        site.declaration.return_value = {"ok":True, "decl":DECL, "module":MODULE}
        site.write.return_value = SimpleNamespace(data={"ok":True, "pair_key":PAIR, "state":"live","version":1})
        opts = cli.parser().parse_args(["work", "--loop", "--only", "tag", "--pageid", "11", "--max-rounds", "2"])
        driver = providers.Driver("command","tiny", f'"{sys.executable}" "{script}"')
        with patch.object(evidence, "_source", return_value="theorem add_zero (n : ℕ) : n + 0 = n := Nat.add_zero n"):
            self.assertEqual(cli.drive(opts, site, self.config, self.store, driver, ["tag"], sleep=lambda _:None), 0)
            site.write.assert_called_once()
            self.assertEqual(driver.calls, 2)
            self.assertEqual([r["outcome"] for r in self.store.recent()], ["idle", "submitted", "dispatching"])
            with contextlib.closing(State(self.root)) as reopened:
                self.assertEqual(cli.drive(opts, site, self.config, reopened, driver, ["tag"], sleep=lambda _:None), 0)
                site.write.assert_called_once()
                self.assertEqual(driver.calls, 2)

    def test_status_without_worker_and_no_prompt_in_log(self):
        self.assertEqual(cli.run(["status", "--json"]), 0)
        self.assertIn("No live rounds", self.stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
