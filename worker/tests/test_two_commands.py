#!/usr/bin/env python3
"""Two commands: `start` ending in `work --loop`, and `work` doing what is missing itself.

`work` with no token or no pipeline, at a terminal and not; `--only` and the old `--unit`;
the loop waiting while nothing is open (a fake clock) and stopping on a cap or limit;
`start`'s step 3 switching an older checkout of one's own for WikiLean's copy; and
`doctor` failing where step 3 fails. The site is the loopback FakeWikiLean, uv and git
are start.World's stand-ins, and no model is called.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fakes
from test_extract_unit import ExtractCase, FakeExtractPackage
from test_start import TOKEN, Browser, StartCase, Tools, deliver
from wikilean import cli, doctor, extract, locate, model, secrets, start, state, work
from wikilean.config import Config, config_path
from wikilean.site import Site
from wikilean.work import EX_FAILED, EX_NOTHING, EX_OK, EX_USAGE, EX_WAIT, Options, Outcome

# What an older checkout's own rule says of a Python 3.14 (scripts/articles/build_store.py).
OLD_PYTHON = ("build_store needs CPython 3.12.13 or a later 3.12: ReaderScan relies on that "
              "html.parser (this is cpython 3.14.0)")
OLD_BUILD_STORE = f"def interpreter_problem():\n    return {OLD_PYTHON!r}\n"
OPEN = [{"run_id": "ext-1", "mode": "extract", "available": True}]


def tree(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


class TwoCommandsCase(StartCase):
    def setUp(self):
        super().setUp()
        self.claude_is_logged_in()
        extract._SAID.clear()

    def own_checkout(self, *, build_store: str = OLD_BUILD_STORE) -> Path:
        """An older checkout of the person's own, named by the config, whose Python is 3.14."""
        own = self.directory / "mine"
        Tools(self)(["git", "clone", "x", str(own)])
        (own / "scripts" / "articles" / "build_store.py").write_text(build_store)
        (own / "notes.txt").write_text("my own work\n")
        config_path().parent.mkdir(parents=True, exist_ok=True)
        config_path().write_text(json.dumps({"locate_enabled": True, "locate_checkout": str(own),
                                             "locate_workdir": str(self.directory / "wd")}))
        return own

    def work(self, argv: list[str], *, terminal: bool, world: start.World | None = None):
        """`wikilean work …` through the CLI, the round itself stood in for; what it printed."""
        out, err = io.StringIO(), io.StringIO()
        rounds: list[tuple[Config, Options]] = []

        def one(site, config, options, **kwargs):
            rounds.append((config, options))
            return Outcome(EX_OK, unit="review", summary="a stand-in round")

        def loop(site, config, options, **kwargs):
            rounds.append((config, options))
            return EX_OK

        out.isatty = lambda: terminal
        patches = [mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err),
                   mock.patch.object(cli, "run_round", side_effect=one),
                   mock.patch.object(cli, "run_loop", side_effect=loop),
                   mock.patch.object(cli.sys.stdin, "isatty", return_value=terminal)]
        if world is not None:
            patches.append(mock.patch.object(start, "World", side_effect=lambda **_: world))
        for patch in patches:
            patch.start()
        try:
            code = cli.main(["--base-url", self.site_server.base_url, *argv])
        finally:
            for patch in reversed(patches):
                patch.stop()
        return code, rounds, out.getvalue(), err.getvalue()


class StartEndsInTheLoopTest(TwoCommandsCase):
    def test_yes_runs_work_loop_through_the_cli(self):
        self.answers = ["", "y"]
        with mock.patch.object(cli, "run_loop", return_value=EX_OK) as loop:
            code = start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        self.assertEqual(code, EX_OK, self.text())
        loop.assert_called_once()
        self.assertIn("running: wikilean work --loop", self.text())

    def test_every_other_ending_names_the_loop(self):
        os.environ[model.CLAUDE_CMD_ENV] = str(self.directory / "no-such-claude")
        self.assertEqual(start.run_start(self.config(), world=self.world()), 1)
        self.assertEqual(self.said[-1], "Whenever you want to contribute: wikilean work --loop")
        self.said.clear()
        os.environ[model.CLAUDE_CMD_ENV] = fakes.write_fake_claude(self.directory)
        with self.assertRaises(KeyboardInterrupt):
            start.run_start(self.config(), world=self.world(
                browser=lambda url: (_ for _ in ()).throw(KeyboardInterrupt)))
        self.assertEqual(self.said[-1], "Whenever you want to contribute: wikilean work --loop",
                         "Ctrl-C too")


class WorkWithNoTokenTest(TwoCommandsCase):
    def test_not_at_a_terminal_it_names_start_in_one_line(self):
        code, rounds, out, err = self.work(["work", "--loop"], terminal=False)
        self.assertEqual(code, EX_USAGE)
        self.assertEqual(rounds, [])
        lines = [line for line in err.splitlines() if line and not line.startswith("web:")]
        self.assertEqual(len(lines), 1, err)
        self.assertIn("`wikilean start`", lines[0])

    def test_at_a_terminal_it_connects_first_then_works(self):
        world = self.world(browser=Browser(deliver()))
        code, rounds, out, err = self.work(["work", "--loop"], terminal=True, world=world)
        self.assertEqual(code, EX_OK, self.text())
        self.assertEqual(secrets.load_token().token, TOKEN)
        self.assertIn("connects it first", self.text())
        self.assertIn("connected as Fixture (agent)", self.text())
        self.assertNotIn("2. ", self.text(), "no step number outside `start`")
        self.assertEqual(len(rounds), 1)
        self.assertIsNone(rounds[0][1].prompt, "the loop's rounds ask nobody")

    def test_a_dry_run_needs_no_token(self):
        code, rounds, out, err = self.work(["work", "--dry-run"], terminal=False)
        self.assertEqual((code, len(rounds)), (EX_OK, 1))


class WorkWithNoPipelineTest(TwoCommandsCase):
    def setUp(self):
        super().setUp()
        secrets.store_token(TOKEN, prefer="file")
        self.site_server.packages = list(OPEN)

    def test_not_at_a_terminal_it_does_other_work_and_says_how_in_one_line(self):
        code, rounds, out, err = self.work(["work", "--loop"], terminal=False)
        self.assertEqual(code, EX_OK)
        self.assertEqual(self.tools.calls, [])
        said = [line for line in err.splitlines() if "extraction package is open" in line]
        self.assertEqual(len(said), 1, err)
        self.assertIn("`wikilean start` sets it up", said[0])
        self.assertEqual(len(rounds), 1, "other work goes on")
        self.assertFalse(config_path().exists())

    def test_at_a_terminal_it_sets_the_pipeline_up_first(self):
        self.answers = ["y"]
        code, rounds, out, err = self.work(["work", "--loop"], terminal=True, world=self.world())
        self.assertEqual(code, EX_OK, self.text())
        self.assertIn("Set it up now, and cut it? [Y/n]", self.text())
        self.assertIn(start.DISK_NOTE, self.text(), "its one question says what it takes on disk")
        self.assertEqual(self.tools.names(), ["uv python", "git clone", "uv venv", "uv pip"])
        config = rounds[0][0]
        self.assertEqual(config.locate_checkout, str(start.pipeline_paths()[0]))
        self.assertEqual(config.extract_consent, "yes")
        self.assertEqual(config.base_url, self.site_server.base_url)

    def test_a_no_is_recorded_and_not_asked_again(self):
        self.answers = ["n"]
        code, rounds, out, err = self.work(["work"], terminal=True, world=self.world())
        self.assertEqual((code, len(rounds)), (EX_OK, 1))
        self.assertEqual(state.note("pipeline_offer"), "no")
        self.assertEqual(self.tools.calls, [])
        self.said.clear()
        extract._SAID.clear()   # the next `wikilean work` is a new process
        code, rounds, out, err = self.work(["work"], terminal=True, world=self.world())
        self.assertNotIn("Set it up now", self.text())
        self.assertIn("`wikilean start` sets it up", self.text())

    def test_with_no_package_open_nothing_is_offered(self):
        self.site_server.packages = []
        code, rounds, out, err = self.work(["work"], terminal=True, world=self.world())
        self.assertEqual(self.said, [])
        self.assertEqual(len(rounds), 1)


class OnlyTest(unittest.TestCase):
    def test_only_pins_the_kind_of_work_and_unit_is_its_hidden_alias(self):
        parser = cli.build_parser()
        for flag in ("--only", "--unit"):
            for unit in ("extract", "review", "tag", "locate"):
                self.assertEqual(parser.parse_args(["work", flag, unit]).unit, unit)
        with self.assertRaises(SystemExit), mock.patch.object(sys, "stderr", io.StringIO()):
            parser.parse_args(["work", "--only", "everything"])
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out), self.assertRaises(SystemExit):
            parser.parse_args(["work", "--help"])
        self.assertIn("--only", out.getvalue())
        self.assertNotIn("--unit", out.getvalue())

    def test_only_reaches_the_round(self):
        self.assertEqual(work.units_wanted(Options(unit="tag"), Config()), ["tag"])


class LoopTest(unittest.TestCase):
    """run_loop with its rounds stood in for and a fake clock: what it waits, and when it stops."""

    def setUp(self):
        self.tmp = __import__("tempfile").TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, fakes.private_home(Path(self.tmp.name)), clear=False)
        env.start()
        self.addCleanup(env.stop)

    def loop(self, outcomes: list[Outcome], options: Options = Options(verbose=False)):
        printed: list[str] = []
        slept: list[float] = []
        clock = {"now": 0.0}

        def sleep(seconds):
            slept.append(seconds)
            clock["now"] += seconds

        with mock.patch.object(work, "run_round", side_effect=list(outcomes)):
            code = work.run_loop(None, Config(interval=90.0), options, log=printed.append,
                                 sleep=sleep, rounds=len(outcomes))
        return code, slept, printed

    def test_nothing_open_waits_backing_off_to_a_quarter_hour_and_never_stops(self):
        code, slept, printed = self.loop([Outcome(EX_NOTHING)] * 8)
        self.assertEqual(code, EX_OK)
        self.assertEqual(slept, [90, 180, 360, 720, 900, 900, 900])
        said = [line for line in printed if "nothing is open right now" in line]
        self.assertEqual(len(said), 7)
        self.assertEqual(len(printed), 7, "one line a round")
        self.assertIn("looking again in 15 min (Ctrl-C to stop)", printed[-1])

    def test_work_appearing_ends_the_back_off(self):
        code, slept, printed = self.loop([Outcome(EX_NOTHING), Outcome(EX_NOTHING),
                                          Outcome(EX_OK, unit="review", summary="sent: agree"),
                                          Outcome(EX_NOTHING), Outcome(EX_NOTHING)])
        self.assertEqual(slept, [90, 180, 90, 90])

    def test_a_usage_limit_from_claude_stops_it_saying_when_to_start_again(self):
        limit = Outcome(EX_WAIT, unit="review", summary="Claude says your plan's usage limit is reached",
                        details={"stop": "Claude says your plan's usage limit is reached",
                                 "resume": "once it resets, at 3pm (Europe/London)"})
        code, slept, printed = self.loop([Outcome(EX_NOTHING), limit, Outcome(EX_OK)])
        self.assertEqual(code, EX_WAIT)
        self.assertEqual(slept, [90])
        self.assertIn("stopped: Claude says your plan's usage limit is reached. Run `wikilean work "
                      "--loop` again once it resets, at 3pm (Europe/London).", printed[-1])

    def test_the_daily_claim_cap_stops_only_a_loop_pinned_to_extract(self):
        until = time.time() + 3600
        capped = Outcome(EX_WAIT, unit="extract", summary="this account has made today's extraction claims",
                         details={"cap": "claims", "until": until})
        code, slept, printed = self.loop([capped, Outcome(EX_OK)], Options(unit="extract", verbose=False))
        self.assertEqual(code, EX_WAIT)
        self.assertEqual(slept, [])
        self.assertIn("Run `wikilean work --loop --only extract` again after "
                      + extract.resume_time(until), printed[-1])

    def test_a_pinned_kind_this_machine_cannot_do_stops_rather_than_waiting(self):
        off = Outcome(EX_NOTHING, unit="locate", summary="locate is off", details={"setup": True})
        code, slept, printed = self.loop([off, off], Options(unit="locate", verbose=False))
        self.assertEqual(code, EX_FAILED)
        self.assertEqual(slept, [])
        self.assertIn("`wikilean start` sets it up", printed[-1])

    def test_unpinned_the_same_answer_is_only_nothing_open(self):
        off = Outcome(EX_NOTHING, unit="locate", summary="locate is off", details={"setup": True})
        code, slept, printed = self.loop([off, off])
        self.assertEqual((code, len(slept)), (EX_OK, 1))


    def test_only_review_with_nothing_open_is_labelled_review(self):
        code, slept, printed = self.loop([Outcome(EX_NOTHING)], Options(unit="review", verbose=False))
        self.assertEqual(printed, [])  # one round, nothing to wait for
        code, slept, printed = self.loop([Outcome(EX_NOTHING)] * 2, Options(unit="review", verbose=False))
        self.assertTrue(printed[0].startswith("[review] nothing is open right now"), printed)


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = __import__("tempfile").TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, fakes.private_home(Path(self.tmp.name)), clear=False)
        env.start()
        self.addCleanup(env.stop)

    def test_the_last_rounds_leave_out_dry_runs_and_counts_read_as_english(self):
        from wikilean import dashboard, journal  # noqa: PLC0415

        journal.write("round", ok=True, unit="extract", dry_run=True, sent=False)
        journal.write("round", ok=True, unit="review", sent=True, result="agree")
        journal.write("round", ok=False, unit="extract", stage="run", exit=3)
        def offline(*_a, **_k):
            raise dashboard.SiteError("offline")
        found = dashboard.survey(Config(base_url="http://127.0.0.1:9"), site_factory=offline)
        self.assertEqual([entry.get("unit") for entry in found.rounds], ["review", "extract"])
        found.work = {"not_formalized": 1, "partial": 0, "articles": 2}
        found.extraction_open = 1
        printed: list[str] = []
        dashboard.render(found, log=printed.append)
        text = "\n".join(printed)
        self.assertIn("1 passage marked not formalized", text)
        self.assertIn("across 2 articles", text)
        self.assertIn("1 extraction package open to claim", text)
        self.assertNotIn("dry run", text)
        self.assertIn("agree", text)
        self.assertIn("the cut stopped (exit 3)", text)


class UsageLimitTest(unittest.TestCase):
    def test_the_ways_claude_says_it(self):
        self.assertEqual(model.usage_limit("You've hit your limit · resets 3pm (Europe/London)"),
                         "3pm (Europe/London)")
        self.assertEqual(model.usage_limit("5-hour limit reached ∙ resets 11am"), "11am")
        epoch = int(time.time()) + 7200
        self.assertEqual(model.usage_limit(f"Claude AI usage limit reached|{epoch}"),
                         extract.resume_time(epoch))
        self.assertTrue(model.usage_limit(f"Claude AI usage limit reached|{epoch}").endswith(" your time"))
        self.assertEqual(model.usage_limit("Usage limit reached."), "")
        self.assertIsNone(model.usage_limit("`claude` exited 1: network unreachable"))

    def test_a_failed_call_carries_it(self):
        for done in (subprocess.CompletedProcess([], 1, "", "You've hit your limit · resets 3pm"),
                     subprocess.CompletedProcess([], 0, json.dumps(
                         {"is_error": True, "result": "You've hit your limit · resets 3pm"}), "")):
            with self.assertRaises(model.ModelError) as raised:
                model.ask("x", runner=lambda *a, **k: done)
            self.assertEqual(raised.exception.limit, "3pm")
            self.assertFalse(raised.exception.passage, "the plan's limit is not the passage's doing")
        with self.assertRaises(model.ModelError) as raised:
            model.ask("x", runner=lambda *a, **k: subprocess.CompletedProcess([], 1, "", "boom"))
        self.assertIsNone(raised.exception.limit)


class DailyCapTest(ExtractCase):
    """The site's daily claim cap (claims.ts claim_quota), as the extract unit meets it."""

    def setUp(self):
        super().setUp()
        secrets.store_token(TOKEN, prefer="file")
        extract._SAID.clear()
        self.site = fakes.FakeWikiLean()
        self.addCleanup(self.site.close)
        self.site.packages = list(OPEN)

    def capped(self):
        fake = FakeExtractPackage()

        def run(argv, **kwargs):
            if "--claims" in argv and argv[argv.index("--stage") + 1] == "claim" \
                    and "--execute" not in argv:
                return mock.Mock(returncode=locate.RP_RETRY, stdout="", stderr=(
                    "the claims API refused /api/claims: this account made 10 claims today; claim "
                    "again after the indicated delay\n# try again later: nothing is wrong with the work\n"))
            return fake(argv, **kwargs)
        return run

    def test_it_is_told_from_any_other_try_again_later(self):
        with mock.patch.object(extract.subprocess, "run", side_effect=self.capped()), \
                mock.patch.object(locate.subprocess, "run", side_effect=self.capped()), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            outcome = extract.run_extract(self.ready_config(), Options(), log=lambda *_: None)
        self.assertEqual(outcome.code, EX_WAIT)
        self.assertEqual(outcome.details["cap"], "claims")
        self.assertEqual(outcome.details["until"] % 86400, 0, "the next UTC midnight")
        self.assertIn("can claim again after", outcome.summary)

    def test_unpinned_the_round_goes_on_to_link_work_and_extract_waits_for_the_day(self):
        client = Site(self.site.base_url, TOKEN)
        printed: list[str] = []
        with mock.patch.object(extract.subprocess, "run", side_effect=self.capped()), \
                mock.patch.object(locate.subprocess, "run", side_effect=self.capped()), \
                mock.patch.object(sys, "stderr", io.StringIO()), \
                mock.patch.object(work, "find_candidate", return_value=None):
            outcome = work.run_round(client, self.ready_config(), Options(), log=printed.append)
            self.assertEqual(outcome.code, EX_NOTHING, "review and tag had the round")
            self.assertGreater(state.held_until("extract"), time.time())
            with mock.patch.object(extract, "run_extract") as again:
                work.run_round(client, self.ready_config(), Options(), log=printed.append)
            again.assert_not_called()
        self.assertTrue(any("until then, rounds do review and tag work" in line for line in printed))


class OlderCheckoutTest(TwoCommandsCase):
    """Step 3 with a checkout of one's own the pipeline cannot use, and doctor agreeing."""

    QUESTION = "Set up WikiLean's own copy instead? Your checkout is left as it is. [Y/n]"

    def test_yes_switches_to_the_managed_copy_and_leaves_the_checkout_alone(self):
        own = self.own_checkout()
        before = tree(own)
        self.answers = ["", "n"]          # the switch: the default (yes); the loop: no
        code = start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        self.assertEqual(code, EX_OK, self.text())
        self.assertIn(self.QUESTION, self.text())
        self.assertIn("its Python is 3.14.0, and the pipeline needs Python 3.12", self.text())
        for word in ("ReaderScan", "html.parser", "build_store"):
            self.assertNotIn(word, self.text())
        checkout, venv, workdir = start.pipeline_paths()
        saved = json.loads(config_path().read_text())
        self.assertEqual((saved["locate_checkout"], saved["locate_python"], saved["locate_workdir"]),
                         (str(checkout), str(venv / "bin" / "python"), str(workdir)))
        self.assertIn("git clone", self.tools.names())
        self.assertEqual(tree(own), before, "the older checkout is untouched")
        self.assertFalse(any(str(own) in " ".join(argv) for argv in self.tools.calls),
                         "nothing was run in it")
        self.assertIn("\nReady.\n", self.text())

    def test_no_keeps_the_config_and_names_the_one_fix(self):
        own = self.own_checkout()
        before = config_path().read_text()
        self.answers = ["n", "n"]
        code = start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        self.assertEqual(code, EX_OK, self.text())
        self.assertEqual(config_path().read_text(), before)
        self.assertEqual(self.tools.calls, [])
        self.assertIn('Kept as it is. To use your checkout: set "locate_python"', self.text())
        self.assertIn("Ready for link work", self.text())
        for word in ("ReaderScan", "html.parser"):
            self.assertNotIn(word, self.text())
        # step 4 never calls a unit ready that step 3 found it cannot run
        self.assertNotIn("[ok  ] locate unit", self.text())
        self.assertIn("-- locate unit: its Python is 3.14.0", self.text())
        self.assertIn("-- extract unit: its Python is 3.14.0", self.text())
        self.assertTrue(own.is_dir())

    def test_doctor_fails_where_step_3_fails_and_keeps_the_precise_reason(self):
        self.own_checkout()
        secrets.store_token(TOKEN, prefer="file")
        config = self.config()
        self.assertIsNotNone(start.pipeline_problem(config))
        checks = {check.name: check for check in doctor.run_checks(config)}
        for name in ("extract unit", "locate unit"):
            self.assertFalse(checks[name].ok, name)
            self.assertNotIn("ReaderScan", checks[name].note)
            self.assertIn("its Python is 3.14.0", checks[name].note)
        detail = {row["name"]: row for row in json.loads(doctor.as_json(list(checks.values())))}
        self.assertIn("ReaderScan", detail["locate unit"]["detail"])
        printed: list[str] = []
        doctor.report(list(checks.values()), log=printed.append, verbose=True)
        self.assertTrue(any("ReaderScan" in line for line in printed), "--verbose shows it")
        printed.clear()
        doctor.report(list(checks.values()), log=printed.append)
        self.assertFalse(any("ReaderScan" in line for line in printed))

    def test_doctor_and_step_3_agree_on_a_good_checkout_too(self):
        self.own_checkout(build_store="def interpreter_problem():\n    return None\n")
        secrets.store_token(TOKEN, prefer="file")
        config = self.config()
        self.assertIsNone(start.pipeline_problem(config))
        checks = {check.name: check for check in doctor.run_checks(config)}
        self.assertTrue(checks["locate unit"].ok, checks["locate unit"].note)
        self.assertTrue(checks["extract unit"].ok, checks["extract unit"].note)

    def test_a_round_says_once_that_it_cannot_cut_and_asks_nothing(self):
        self.own_checkout()
        secrets.store_token(TOKEN, prefer="file")
        self.site_server.packages = list(OPEN)
        client = Site(self.site_server.base_url, TOKEN)
        printed: list[str] = []
        with mock.patch.object(work, "find_candidate", return_value=None), \
                mock.patch.object(extract, "run_extract") as ran:
            for _ in range(2):
                outcome = work.run_round(client, self.config(),
                                         Options(prompt=lambda q: self.fail(f"asked: {q}")),
                                         log=printed.append)
                self.assertEqual(outcome.code, EX_NOTHING)
        ran.assert_not_called()
        said = [line for line in printed if "cannot cut it" in line]
        self.assertEqual(len(said), 1, printed)
        self.assertIn("its Python is 3.14.0", said[0])
        self.assertFalse(any("extraction rounds are off" in line for line in printed), printed)

    def test_only_extract_says_the_real_reason_once_and_stops(self):
        """S4 (6e): `--only extract` on a computer whose pipeline cannot cut says why, once,
        and stops: no "other work goes on", and no consent question or line."""
        self.own_checkout()
        secrets.store_token(TOKEN, prefer="file")
        for packages in (list(OPEN), []):
            with self.subTest(open=bool(packages)):
                self.site_server.packages = packages
                extract._SAID.clear()
                code, rounds, out, err = self.work(["work", "--loop", "--only", "extract"],
                                                   terminal=False)
                self.assertEqual(code, EX_FAILED)
                self.assertEqual(rounds, [])
                lines = [line for line in err.splitlines() if line and not line.startswith("web:")]
                self.assertEqual(len(lines), 1, err)
                self.assertIn("`--only extract` cannot run here", lines[0])
                self.assertIn("its Python is 3.14.0, and the pipeline needs Python 3.12", lines[0])
                for contradiction in ("Other work goes on", "extraction rounds are off", "doctor"):
                    self.assertNotIn(contradiction, err)

    def test_only_extract_at_a_terminal_after_a_no_stops_with_the_reason(self):
        self.own_checkout()
        secrets.store_token(TOKEN, prefer="file")
        self.site_server.packages = list(OPEN)
        self.answers = ["n"]
        code, rounds, out, err = self.work(["work", "--loop", "--only", "extract"], terminal=True,
                                           world=self.world())
        self.assertEqual(code, EX_FAILED, self.text())
        self.assertEqual(rounds, [])
        self.assertIn("`--only extract` cannot run here", self.said[-1])
        self.assertNotIn("Other work goes on", self.text())

    def test_an_only_extract_round_checks_the_pipeline_before_asking_anything(self):
        self.own_checkout()
        secrets.store_token(TOKEN, prefer="file")
        with mock.patch.object(extract, "run_extract") as ran:
            outcome = work.run_round(None, self.config(),
                                     Options(unit="extract", prompt=lambda q: self.fail(f"asked: {q}")),
                                     log=lambda line: self.fail(f"said: {line}"))
        ran.assert_not_called()
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertTrue(outcome.details["setup"])
        self.assertIn("its Python is 3.14.0", outcome.summary)

    def test_a_missing_or_changed_checkout_is_said_in_plain_words(self):
        own = self.own_checkout(build_store="def interpreter_problem():\n    return None\n")
        real = locate._git

        def changed(checkout, *argv, **kwargs):
            if argv[:1] == ("status",):
                return subprocess.CompletedProcess(argv, 0, " M scripts/pipeline/x.py\n", "")
            return real(checkout, *argv, **kwargs)

        with mock.patch.object(locate, "_git", side_effect=changed):
            problem = start.pipeline_problem(self.config())
        self.assertIn("has changes not committed", problem.plain)
        self.assertIn("commit or stash them", problem.fix)
        raw = json.loads(config_path().read_text())
        raw["locate_checkout"] = str(self.directory / "moved")
        config_path().write_text(json.dumps(raw))
        self.assertIn("is not there", start.pipeline_problem(self.config()).plain)
        self.assertTrue(own.is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
