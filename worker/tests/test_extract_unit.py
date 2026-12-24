#!/usr/bin/env python3
"""The extract unit: its steps, its round, its safety, and `work` choosing it first."""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fakes
from test_locate_and_cli import TOKEN, FakeRunPackage, LocateCase
from wikilean import doctor, extract, locate, secrets, start, work
from wikilean.config import UNITS, Config, config_path
from wikilean.site import Site
from wikilean.work import EX_FAILED, EX_NOTHING, EX_OK, EX_WAIT, Options


class FakeExtractPackage(FakeRunPackage):
    """run_package.py --claims --mode extract, as the extract unit drives it.

    The locate fake's answers, its renewals and its claim record, with the run leaving
    the envelopes of its model calls under ``root/usage/`` and each article's record under
    ``root/attempts/`` as the pipeline's runner does. ``spend=False`` is a run whose calls
    cost nothing (a Claude Code that is not logged in); ``limit`` is what a call that met
    the plan's usage limit said.
    """

    def __init__(self, *, spend: bool = True, limit: str | None = None, elapsed: float = 0.4,
                 **kwargs):
        super().__init__(**kwargs)
        self.spend, self.limit, self.elapsed = spend, limit, elapsed

    def __call__(self, argv, env=None, cwd=None, capture_output=False, text=False, timeout=None):
        if not hasattr(self, "argvs"):
            self.argvs: list[list[str]] = []
        if argv[0] != "git":
            self.argvs.append(list(argv))
        if "--claims" in argv and "--stage" in argv:
            stage = argv[argv.index("--stage") + 1]
            if stage == "claim" and "--package" not in argv:
                assert argv[argv.index("--mode") + 1] == "extract", argv
            if stage == "index":
                raise AssertionError("an extraction round downloads no index")
        answer = super().__call__(argv, env=env, cwd=cwd, capture_output=capture_output,
                                  text=text, timeout=timeout)
        if "--claims" in argv and argv[argv.index("--stage") + 1] == "run" \
                and "--execute" in argv:
            usage = self.workdir / "root" / "usage"
            usage.mkdir(parents=True, exist_ok=True)
            envelope = usage / f"inv-a.worker.attempt1.{len(self.calls)}.json"
            if self.limit is not None:
                envelope.write_text(json.dumps(
                    {"type": "result", "subtype": "success", "is_error": True,
                     "result": self.limit, "total_cost_usd": 0,
                     "usage": {"input_tokens": 0, "output_tokens": 0}}), encoding="utf-8")
            elif self.spend:
                envelope.write_text(json.dumps(
                    {"total_cost_usd": 0.42, "duration_ms": 61000,
                     "usage": {"input_tokens": 1200, "output_tokens": 800,
                               "cache_read_input_tokens": 30000,
                               "cache_creation_input_tokens": 4000}}), encoding="utf-8")
            else:
                envelope.write_text(json.dumps(
                    {"total_cost_usd": None, "is_error": True,
                     "agent_call": {"elapsed_s": self.elapsed, "why": "ProcessError: not logged in"}}),
                    encoding="utf-8")
            attempts = self.workdir / "root" / "attempts"
            attempts.mkdir(parents=True, exist_ok=True)
            ok = answer.returncode == 0
            # a call that failed is an attempt marked is_error, as the runner records it
            tried = {"is_error": True} if not (self.spend or self.limit) else {}
            (attempts / "inv-enwiki-1-2.json").write_text(json.dumps(
                {"task_id": "inv-enwiki-1-2", "attempts": [tried, tried] if not ok else [{}],
                 "gate": {"ok": ok}}), encoding="utf-8")
        return answer


class ExtractCase(LocateCase):
    def setUp(self):
        super().setUp()
        # The stand-in checkout has no build_store.py and python3 here no Agent SDK: the
        # pipeline's own test (start.pipeline_problem) is test_two_commands', not these.
        ready = mock.patch.object(start, "pipeline_problem", return_value=None)
        ready.start()
        self.addCleanup(ready.stop)

    def ready_config(self) -> Config:
        config = super().ready_config()
        checkout = Path(config.locate_checkout)
        path = checkout / extract.EXTRACT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# stand-in\n", encoding="utf-8")
        # extract needs no opt-in of locate's, only its own yes (ConsentTest asks for it)
        return Config(locate_checkout=config.locate_checkout, locate_workdir=config.locate_workdir,
                      extract_consent="yes")


class StepsTest(ExtractCase):
    def test_the_steps_claim_by_mode_and_never_download_an_index(self):
        keys = [step.key for step in extract.steps(self.ready_config())]
        self.assertEqual(keys, ["claim-preview", "claim", "run-preview", "run", "seal",
                                "results-preview", "results", "release"])
        claim = extract.steps(self.ready_config())[1].argv
        self.assertEqual(claim[claim.index("--mode") + 1], "extract")
        self.assertIn("--execute", claim)
        for step in extract.steps(self.ready_config()):
            self.assertNotIn(TOKEN, " ".join(step.argv))
            self.assertIn("--claims", step.argv)

    def test_articles_are_cut_at_once_only_when_asked_and_the_checkout_can(self):
        config = self.ready_config()
        script = Path(config.locate_checkout) / extract.RUN_PACKAGE

        def asked() -> dict[str, str]:
            return {step.key: step.argv[step.argv.index("--parallel") + 1]
                    for step in extract.steps(config) if "--parallel" in step.argv}

        script.write_text('parser.add_argument("--parallel")\n', encoding="utf-8")
        self.assertEqual(asked(), {}, "the default is one at a time")
        config.extract_parallel = 3
        self.assertEqual(asked(), {"run": "3"})
        script.write_text("# from before the flag\n", encoding="utf-8")
        self.assertEqual(asked(), {}, "an older run_package.py would refuse the flag")

    def test_extract_parallel_is_read_as_a_whole_number_in_range(self):
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        for value, read in ((3, 3), (0, 1), (99, 6), (True, 1), ("4", 1), (2.5, 1)):
            with self.subTest(value=value):
                path.write_text(json.dumps({"extract_parallel": value}), encoding="utf-8")
                self.assertEqual(Config.load().extract_parallel, read)

    def test_the_fullest_package_is_taken_only_when_asked(self):
        rows = [{"run_id": "ext-1", "mode": "extract", "available": True, "tasks": 1},
                {"run_id": "ext-2", "mode": "extract", "available": True, "tasks": 4},
                {"run_id": "ext-3", "mode": "extract", "available": True, "tasks": 4},
                {"run_id": "ext-4", "mode": "extract", "available": False, "tasks": 6},
                {"run_id": "loc-1", "mode": "locate", "available": True, "tasks": 6},
                {"run_id": "ext-5", "mode": "extract", "available": True}]
        site = mock.Mock(packages=mock.Mock(return_value={"packages": rows}))

        def taken(**options):
            return (extract.open_package(site, **options) or {}).get("run_id")

        self.assertEqual(taken(), "ext-1")
        self.assertEqual(taken(most_first=True), "ext-2", "the first listed among equals")
        self.assertEqual(taken(most_first=True, skip={"ext-2"}), "ext-3")
        self.assertIsNone(taken(most_first=True, skip={"ext-1", "ext-2", "ext-3", "ext-5"}))

    def test_an_article_gets_more_calls_only_when_asked_and_the_checkout_can(self):
        config = self.ready_config()
        script = Path(config.locate_checkout) / extract.RUN_PACKAGE

        def asked() -> dict[str, str]:
            return {step.key: step.argv[step.argv.index("--max-attempts") + 1]
                    for step in extract.steps(config) if "--max-attempts" in step.argv}

        script.write_text('parser.add_argument("--max-attempts")\n', encoding="utf-8")
        self.assertEqual(asked(), {}, "the default is the pipeline's own two")
        config.extract_attempts = 4
        self.assertEqual(asked(), {"run": "4"})
        script.write_text("# from before the flag\n", encoding="utf-8")
        self.assertEqual(asked(), {}, "an older run_package.py would refuse the flag")

    def test_extract_attempts_is_read_as_a_whole_number_in_range(self):
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        for value, read in ((4, 4), (0, 2), (1, 2), (99, 6), (True, 2), ("4", 2), (2.5, 2)):
            with self.subTest(value=value):
                path.write_text(json.dumps({"extract_attempts": value}), encoding="utf-8")
                self.assertEqual(Config.load().extract_attempts, read)

    def test_the_unit_is_first_in_the_order_and_its_own_directory(self):
        self.assertEqual(UNITS[0], "extract")
        self.assertEqual(work.units_wanted(Options(), Config())[:3], ["extract", "review", "tag"])
        config = self.ready_config()
        self.assertEqual(extract.top_dir(config), Path(config.locate_workdir) / "extract")

    def test_the_dry_run_prints_the_sequence_and_runs_nothing(self):
        secrets.store_token(TOKEN, prefer="file")
        printed: list[str] = []
        with mock.patch.object(extract.subprocess, "run",
                               side_effect=lambda argv, **_: mock.Mock(returncode=0)) as ran:
            outcome = extract.run_extract(self.ready_config(), Options(dry_run=True),
                                          log=printed.append)
        self.assertEqual(outcome.code, EX_OK)
        # only the SDK check ran, and it is a read
        self.assertTrue(all(call.args[0][:2] == ["python3", "-I"] for call in ran.call_args_list))
        self.assertIn("--mode extract", "\n".join(printed))

    def test_missing_preconditions_are_named(self):
        outcome = extract.run_extract(Config(), Options(), log=lambda *_: None)
        self.assertEqual(outcome.code, EX_FAILED)
        named = [gap.what for gap in extract.preconditions(Config(), sdk=False)]
        self.assertIn("a WikiLean checkout", named)
        self.assertIn("a work directory", named)

    def test_a_python_without_the_agent_sdk_is_named(self):
        secrets.store_token(TOKEN, prefer="file")
        with mock.patch.object(extract.subprocess, "run",
                               side_effect=lambda argv, **_: mock.Mock(returncode=1)):
            named = [gap.what for gap in extract.preconditions(self.ready_config())]
        self.assertEqual(named, ["the Claude Agent SDK"])

    def test_a_checkout_from_before_extraction_packages_is_named(self):
        config = self.ready_config()
        (Path(config.locate_checkout) / extract.EXTRACT).unlink()
        named = [gap.what for gap in extract.preconditions(config, sdk=False)]
        self.assertIn(extract.EXTRACT, named)

    def test_doctor_reports_the_unit(self):
        secrets.store_token(TOKEN, prefer="file")
        with mock.patch.object(doctor, "run_checks", wraps=doctor.run_checks):
            with mock.patch.object(extract.subprocess, "run",
                                   side_effect=lambda argv, **_: mock.Mock(returncode=0, stdout="",
                                                                           stderr="")):
                checks = doctor.run_checks(self.ready_config(),
                                           site_factory=lambda *a, **k: (_ for _ in ()).throw(
                                               doctor.SiteError("offline")))
        unit = next(check for check in checks if check.name == "extract unit")
        self.assertTrue(unit.ok, unit.note)
        self.assertFalse(unit.fatal)


class SaidAlikeTest(ExtractCase):
    """S-e: doctor, start and the loop say one thing about a computer that cannot cut."""

    def test_doctor_never_says_all_passed_over_a_unit_that_is_not_ready(self):
        printed: list[str] = []
        checks = [doctor.Check("site reachable", True, "ok"),
                  doctor.Check("extract unit", False, "its Python is 3.13.5", fatal=False)]
        self.assertEqual(doctor.report(checks, log=printed.append), 0)
        self.assertNotIn("all checks passed", printed[-1])
        self.assertIn("not ready: extract unit (`wikilean start` sets them up)", printed[-1])
        printed.clear()
        doctor.report(checks[:1], log=printed.append)
        self.assertEqual(printed[-1], "all checks passed")

    def test_start_and_the_loop_say_the_same_line_once(self):
        line = extract.cannot_cut("its Python is 3.13.5")
        self.assertIn("this computer cannot cut it yet (its Python is 3.13.5): `wikilean start` sets it up",
                      line)
        self.assertNotIn("machine", line)
        printed: list[str] = []
        extract._SAID.discard(line)
        extract.say_once(printed.append, line)
        extract.say_once(printed.append, extract.cannot_cut("its Python is 3.13.5"))
        self.assertEqual(printed, [line])
        self.assertEqual(extract.cannot_cut("not set up yet"),
                         "  an extraction package is open, but this computer cannot cut it yet: "
                         "`wikilean start` sets it up. Other work goes on meanwhile.")


class ExtractRoundTest(ExtractCase):
    ALL = ["interpreter", "interpreter", "claim-preview", "claim", "run-preview", "run", "seal",
           "results-preview", "results", "release"]

    def setUp(self):
        super().setUp()
        secrets.store_token(TOKEN, prefer="file")
        self.config = self.ready_config()
        self.top = extract.top_dir(self.config)

    def round(self, fake: FakeRunPackage):
        with mock.patch.object(extract.subprocess, "run", side_effect=fake), \
                mock.patch.object(locate.subprocess, "run", side_effect=fake):
            return extract.run_extract(self.config, Options(), log=lambda *_: None)

    def progress(self) -> dict:
        return json.loads((self.top / extract.PROGRESS_JSON).read_text(encoding="utf-8"))

    def test_a_round_claims_cuts_seals_submits_releases_and_says_what_it_spent(self):
        fake = FakeExtractPackage()
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertEqual(fake.calls, self.ALL)
        self.assertIn("$0.42 at API prices", outcome.summary)
        self.assertEqual(outcome.details["spend"]["output_tokens"], 800)
        for environment in fake.environments:
            self.assertEqual(environment[secrets.ENV_TOKEN], TOKEN)
            self.assertNotIn("ANTHROPIC_API_KEY", environment)
        # its claims live under extract/, apart from the locate unit's
        self.assertTrue(str(fake.workdir).startswith(str(self.top / "claims")))

    def test_an_anthropic_key_is_never_handed_to_a_step(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-x", "ANTHROPIC_BASE_URL": "x"}):
            fake = FakeExtractPackage()
            self.round(fake)
        for environment in fake.environments:
            self.assertNotIn("ANTHROPIC_API_KEY", environment)
            self.assertNotIn("ANTHROPIC_BASE_URL", environment)

    def test_nothing_free_is_no_work(self):
        fake = FakeExtractPackage(free=False)
        self.assertEqual(self.round(fake).code, EX_NOTHING)

    def test_a_paid_cut_that_fails_is_held_and_resumed(self):
        for number in range(1, 3):
            fake = FakeExtractPackage(fail="run")
            outcome = self.round(fake)
            self.assertEqual(outcome.code, EX_FAILED)
            self.assertIn(f"{number} of 3 times the same way", outcome.summary)
            self.assertIn("still held", outcome.summary)
            self.assertIn("at API prices so far", outcome.summary)
            self.assertNotIn("give-up", fake.calls)
            self.assertEqual(self.progress()["started"], "run")
        fake = FakeExtractPackage()
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        # resumed: renewed, then the run again (the runner skips what passed), then onwards
        self.assertEqual(fake.calls, ["interpreter", "interpreter", "renew", "run", "seal",
                                      "results-preview", "results", "release"])

    def test_a_cut_the_gate_keeps_refusing_is_given_up_after_three_runs(self):
        for number in range(1, 3):
            fake = FakeExtractPackage(fail={"run": extract.RP_UNFINISHED})
            outcome = self.round(fake)
            self.assertIn(f"{number} of 3 runs", outcome.summary)
            self.assertNotIn("give-up", fake.calls)
        fake = FakeExtractPackage(fail={"run": extract.RP_UNFINISHED})
        outcome = self.round(fake)
        self.assertIn("give-up", fake.calls)
        self.assertIn("released as gave_up", outcome.summary)

    def test_a_paid_cut_failing_the_same_way_is_given_up_after_three_rounds(self):
        """N2: a claim with spend on it is kept, but not retried for ever."""
        for number in range(1, 3):
            outcome = self.round(FakeExtractPackage(fail={"run": 3}))
            self.assertIn(f"{number} of 3 times the same way", outcome.summary)
        fake = FakeExtractPackage(fail={"run": 3})
        outcome = self.round(fake)
        self.assertIn("give-up", fake.calls)
        self.assertIn("the cut failed 3 rounds in a row, so claim", outcome.summary)
        self.assertIn("released as gave_up, for someone else to cut", outcome.summary)

    def test_a_paid_cut_failing_in_different_ways_is_given_up_after_six_rounds(self):
        for number, code in enumerate((3, 1, 3, 1, 3), start=1):
            fake = FakeExtractPackage(fail={"run": code})
            outcome = self.round(fake)
            self.assertIn("1 of 3 times the same way", outcome.summary, number)
            self.assertNotIn("give-up", fake.calls)
        fake = FakeExtractPackage(fail={"run": 1})
        outcome = self.round(fake)
        self.assertIn("give-up", fake.calls)
        self.assertIn("6 rounds failed, so claim", outcome.summary)

    def test_a_cut_that_fails_before_spending_anything_gives_the_claim_back(self):
        """N2: nothing spent, nothing kept: the claim is released as other, at once."""
        fake = FakeExtractPackage(fail={"run": 3}, spend=False)
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_FAILED)
        # F3: Claude Code's own reason, from the first failed envelope
        self.assertIn("Claude Code could not make a call (ProcessError: not logged in)",
                      outcome.summary)
        self.assertIn("so nothing was spent, and loc-7 went back for someone else to take",
                      outcome.summary)
        self.assertNotIn("paid", outcome.summary)
        release = fake.argvs[-1]
        self.assertEqual(release[release.index("--stage") + 1], "release")
        self.assertEqual(release[release.index("--reason") + 1], "other")
        self.assertEqual(outcome.details["cap"], "unspent")
        self.assertGreater(outcome.details["until"], time.time() + 3000)
        self.assertNotIn("started", self.progress())
        # the next round claims afresh: the old claim was given back
        fake = FakeExtractPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertIn("claim", fake.calls)

    def test_a_long_unpriced_call_or_a_killed_run_keeps_the_claim(self):
        """Given back only when nothing can have been spent: an unpriced call that ran for
        minutes may have been billed, and so may a run killed by a signal part-way."""
        for fake in (FakeExtractPackage(fail={"run": 3}, spend=False, elapsed=600.0),
                     FakeExtractPackage(fail={"run": -9}, spend=False)):
            with self.subTest(fail=fake.fail):
                outcome = self.round(fake)
                self.assertIn("still held", outcome.summary)
                self.assertNotIn("went back", outcome.summary)
                self.assertNotIn("release", [argv[argv.index("--stage") + 1] for argv in fake.argvs
                                             if "--stage" in argv])
                self.round(FakeExtractPackage())   # finish it, for the next case

    def test_an_unspent_failure_holds_extraction_and_link_work_goes_on(self):
        until = time.time() + 3600
        unspent = work.Outcome(EX_FAILED, unit="extract", summary="the cut stopped before any "
                               "model call cost anything", details={"cap": "unspent", "until": until})
        printed: list[str] = []
        with mock.patch.object(extract, "run_extract", return_value=unspent), \
                mock.patch.object(extract, "open_package", return_value={"run_id": "ext-1"}), \
                mock.patch.object(extract, "preconditions", return_value=[]):
            self.assertIsNone(work._try_extract(None, self.config, Options(), log=printed.append))
        self.assertIn("until then, rounds do review and tag work", printed[-1])
        self.assertGreaterEqual(work.state.held_until("extract"), until - 1)

    def test_a_usage_limit_inside_the_cut_keeps_the_claim_and_stops_the_loop(self):
        """S-c: Claude's usage limit met during the cut is a stop with when to resume, not a
        failure of the cut: the claim is kept, nothing is counted, and the loop ends."""
        epoch = int(time.time()) + 7200
        fake = FakeExtractPackage(fail={"run": extract.RP_UNFINISHED},
                                  limit=f"Claude AI usage limit reached|{epoch}")
        printed: list[str] = []
        with mock.patch.object(extract.subprocess, "run", side_effect=fake), \
                mock.patch.object(locate.subprocess, "run", side_effect=fake):
            code = work.run_loop(None, self.config, Options(unit="extract", verbose=False),
                                 log=printed.append, sleep=lambda _s: None, rounds=3)
        self.assertEqual(code, EX_WAIT)
        self.assertNotIn("give-up", fake.calls)
        self.assertNotIn("release", [argv[argv.index("--stage") + 1] for argv in fake.argvs
                                     if "--stage" in argv])
        self.assertIn("stopped: Claude says your plan's usage limit is reached", printed[-1])
        # S5: the stop line says the claim is kept, and the time is the person's own
        self.assertIn("is kept, and the cut carries on where it stopped", printed[-1])
        self.assertIn(extract.resume_time(epoch), printed[-1])
        self.assertIn("your time", printed[-1])
        self.assertEqual(self.progress().get("failures"), {})
        self.assertEqual(self.progress()["started"], "run")

    def test_a_round_says_plain_lines_and_keeps_the_steps_output_in_its_log(self):
        """S-d: claimed what, each article, the gate, sealed, sent, the cost; no raw log."""
        printed: list[str] = []
        fake = FakeExtractPackage()
        with mock.patch.object(extract.subprocess, "run", side_effect=fake), \
                mock.patch.object(locate.subprocess, "run", side_effect=fake):
            outcome = extract.run_extract(self.config, Options(), log=printed.append)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        text = "\n".join(printed)
        for line in ("claimed ", "the round's log: ", "cutting ", "the gate passed its cut",
                     "the gate passed the cut of 1 of", "sealed ", "sent the set to WikiLean",
                     "intake accepted it", "cost: 1 model call(s)"):
            self.assertIn(line, text)
        for raw in ("DRY RUN", "--execute", "gate exit", "0 of 0", "#"):
            self.assertNotIn(raw, text)
        logs = list((fake.workdir / extract.LOGS_DIR).glob("round-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertIn("--stage run --execute", logs[0].read_text(encoding="utf-8"))

    def test_the_free_previews_records_are_not_said_as_the_cut(self):
        """The preview writes a record a task (no cut, nothing gated); only records the run
        writes again are said, so a run that stops at once says no article."""
        claim = self.directory / "claim"
        attempts = claim / "root" / "attempts"
        attempts.mkdir(parents=True)
        (attempts / "inv-a.json").write_text(json.dumps({"task_id": "inv-a", "attempts": [{}],
                                                         "gate": {"ok": False}}))
        printed: list[str] = []
        watcher = extract._CutWatcher(claim, printed.append, time.time())
        watcher.start()
        watcher.stop()
        self.assertEqual(printed, [])
        watcher = extract._CutWatcher(claim, printed.append, time.time())
        watcher.start()
        time.sleep(0.01)
        (attempts / "inv-a.json").write_text(json.dumps({"task_id": "inv-a", "attempts": [{}],
                                                         "gate": {"ok": True}}))
        os.utime(attempts / "inv-a.json", ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
        watcher.stop()
        self.assertEqual(printed, ["    a: the gate passed its cut"])

    def test_broken_paid_runs_do_not_count_towards_giving_a_refused_cut_up(self):
        """Two runs that broke after paying, then one the gate refused: the refused run is
        the first of three, not the third failure."""
        for number in range(1, 3):
            fake = FakeExtractPackage(fail={"run": 3})
            outcome = self.round(fake)
            self.assertIn("times the same way", outcome.summary)
        fake = FakeExtractPackage(fail={"run": extract.RP_UNFINISHED})
        outcome = self.round(fake)
        self.assertNotIn("give-up", fake.calls)
        self.assertIn("(1 of 3 runs)", outcome.summary)
        self.assertEqual(self.progress()["failures"], {"run": 2, extract.UNFINISHED_KEY: 1})
        for number in (2, 3):
            fake = FakeExtractPackage(fail={"run": extract.RP_UNFINISHED})
            outcome = self.round(fake)
        self.assertIn("give-up", fake.calls)
        self.assertIn("the gate refused the cut of some article(s) in 3 runs", outcome.summary)
        note = fake.argvs[-1][fake.argvs[-1].index("--note") + 1]
        self.assertIn("the gate refused some article's cut in 3 runs", note)

    def test_a_run_that_passes_clears_both_counts(self):
        self.round(FakeExtractPackage(fail={"run": extract.RP_UNFINISHED}))
        self.round(FakeExtractPackage(fail={"run": 3}))
        self.assertEqual(self.round(FakeExtractPackage()).code, EX_OK)
        self.assertEqual(self.progress()["failures"], {})

    def test_locate_python_runs_every_step_and_check(self):
        """`wikilean start` writes locate_python, its venv's interpreter, and puts nothing on
        PATH: every step, the interpreter check and the SDK check run it, in its venv."""
        venv = self.directory / "venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("home = /usr\n")
        python = venv / "bin" / "python"
        python.symlink_to(sys.executable)
        self.config.locate_python = str(python)
        self.assertTrue(all(step.argv[0] == str(python) for step in extract.steps(self.config)))
        ran: list[list[str]] = []
        with mock.patch.object(extract.subprocess, "run",
                               side_effect=lambda argv, **kw: ran.append(argv) or mock.Mock(returncode=0)):
            self.assertEqual(extract.preconditions(self.config), [])
        self.assertEqual(ran[0][:2], [str(python), "-I"])
        fake = FakeExtractPackage()
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertTrue(fake.argvs, "the fake recorded the steps' argv")
        self.assertTrue(all(argv[0] == str(python) for argv in fake.argvs))
        for environment in fake.environments:
            self.assertEqual(environment["PATH"].split(os.pathsep)[0], str(venv / "bin"))
            self.assertEqual(environment["VIRTUAL_ENV"], str(venv))
        # a locate_python that is gone is named, not replaced by the python3 on PATH
        self.config.locate_python = str(self.directory / "gone" / "python")
        named = [gap.what for gap in extract.preconditions(self.config, sdk=False)]
        self.assertIn("the pipeline's Python", named)

    def test_a_step_before_the_cut_that_keeps_failing_gives_the_claim_up(self):
        for number in range(1, 4):
            fake = FakeExtractPackage(fail="run-preview")
            outcome = self.round(fake)
        self.assertIn("give-up", fake.calls)
        self.assertIn("released as gave_up", outcome.summary)

    def test_a_release_intake_has_not_decided_waits(self):
        fake = FakeExtractPackage(fail={"release": locate.RP_RETRY})
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_WAIT)
        fake = FakeExtractPackage()
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_OK)
        self.assertEqual(fake.calls[-2:], ["renew", "release"])

    def test_a_lost_progress_file_resumes_the_live_claim(self):
        self.round(FakeExtractPackage(fail="seal"))
        (self.top / extract.PROGRESS_JSON).unlink()
        fake = FakeExtractPackage()
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertNotIn("claim", fake.calls)

    def test_a_second_round_stops_while_one_is_running(self):
        held = locate.take_lock(self.top)
        try:
            outcome = self.round(FakeExtractPackage())
        finally:
            held.close()
        self.assertEqual(outcome.code, EX_WAIT)

    def test_the_spend_of_a_run_is_read_from_its_own_envelopes(self):
        root = self.directory / "claim" / "root" / "usage"
        root.mkdir(parents=True)
        (root / "a.json").write_text(json.dumps({"total_cost_usd": 1.5, "duration_ms": 2000,
                                                 "usage": {"input_tokens": 3}}))
        (root / "b.json").write_text(json.dumps({"total_cost_usd": None,
                                                 "agent_call": {"elapsed_s": 5}}))
        (root / "c.json").write_text(json.dumps({"total_cost_usd": 0.0, "dry_run": True}))
        total = extract.spend(self.directory / "claim")
        self.assertEqual((total["calls"], total["unpriced"], total["usd"], total["seconds"],
                          total["input_tokens"]), (2, 1, 1.5, 7.0, 3))


class RoundCase(ExtractCase):
    """A real extract round against FakeExtractPackage, as ExtractRoundTest drives it."""

    def setUp(self):
        super().setUp()
        secrets.store_token(TOKEN, prefer="file")
        extract._SAID.clear()
        self.config = self.ready_config()
        self.top = extract.top_dir(self.config)

    def round(self, fake, printed: list[str] | None = None, options: Options = Options()):
        with mock.patch.object(extract.subprocess, "run", side_effect=fake), \
                mock.patch.object(locate.subprocess, "run", side_effect=fake):
            return extract.run_extract(self.config, options,
                                       log=printed.append if printed is not None else lambda *_: None)

    def progress(self) -> dict:
        return json.loads((self.top / extract.PROGRESS_JSON).read_text(encoding="utf-8"))

    def give_up(self, printed: list[str] | None = None, **fail):
        """Three paid rounds failing the same way: the third gives the claim up."""
        for _ in range(2):
            self.round(FakeExtractPackage(fail={"run": 3}))
        fake = FakeExtractPackage(fail={"run": 3, **fail})
        return self.round(fake, printed), fake


def listing(*run_ids: str) -> dict:
    return {"packages": [{"run_id": run, "mode": "extract", "available": True} for run in run_ids]}


class GiveUpTest(RoundCase):
    """F1: a give-up holds extraction, and the package is not claimed, nor paid for, again."""

    def test_a_give_up_holds_extraction_and_records_the_package(self):
        outcome, fake = self.give_up()
        self.assertIn("give-up", fake.calls)
        self.assertIn("released as gave_up", outcome.summary)
        self.assertEqual(outcome.details["cap"], "gave_up")
        self.assertGreater(outcome.details["until"], time.time() + 3000)
        self.assertIn("Extraction waits until", outcome.summary)
        self.assertIn("does not claim loc-7 again", outcome.summary)
        self.assertEqual(work.state.gave_up(), {"loc-7"})

    def test_after_a_give_up_the_next_round_does_other_work(self):
        """2d/2e: the round that gives up holds extraction, and the next round, inside the
        hold or after it, claims nothing and goes on to link work."""
        for _ in range(2):
            self.round(FakeExtractPackage(fail={"run": 3}))
        printed: list[str] = []
        site = mock.Mock()
        site.packages.return_value = listing("loc-7")
        fake = FakeExtractPackage(fail={"run": 3})
        with mock.patch.object(extract.subprocess, "run", side_effect=fake), \
                mock.patch.object(locate.subprocess, "run", side_effect=fake), \
                mock.patch.object(extract, "preconditions", return_value=[]):
            self.assertIsNone(work._try_extract(site, self.config, Options(), log=printed.append))
        self.assertIn("give-up", fake.calls)
        self.assertIn("released as gave_up", printed[-2])
        self.assertIn("until then, rounds do review and tag work", printed[-1])
        self.assertEqual(work.state.held_why("extract"), "gave_up")
        with mock.patch.object(extract, "run_extract") as again, \
                mock.patch.object(extract, "preconditions", return_value=[]):
            self.assertIsNone(work._try_extract(site, self.config, Options(), log=printed.append))
            # the hour is over: the package is open, and still not this computer's to claim
            work.state.held_until("extract", time.time() - 1, why="gave_up")
            self.assertIsNone(work._try_extract(site, self.config, Options(), log=printed.append))
            self.assertIsNone(work._try_extract(site, self.config, Options(), log=printed.append))
        again.assert_not_called()
        said = [line for line in printed if "gave it up in the last week" in line]
        self.assertEqual(len(said), 1, printed)
        self.assertIn("loc-7 is open, but this computer gave it up", said[0])

    def test_the_next_claim_names_another_package_and_skips_the_given_up_one(self):
        work.state.gave_up("loc-7")
        printed: list[str] = []
        fake = FakeExtractPackage()
        with mock.patch("wikilean.site.Site.packages", return_value=listing("loc-7", "ext-2")):
            outcome = self.round(fake, printed)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        claims = [argv for argv in fake.argvs if "--mode" in argv]
        self.assertEqual(len(claims), 2)
        for argv in claims:
            self.assertEqual(argv[argv.index("--package") + 1], "ext-2")
        self.assertTrue(any("gave it up in the last week" in line for line in printed), printed)
        # only the given-up one open: nothing is claimed, and nothing is run
        fake = FakeExtractPackage()
        with mock.patch("wikilean.site.Site.packages", return_value=listing("loc-7")):
            outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_NOTHING)
        self.assertEqual([call for call in fake.calls if call != "interpreter"], [])

    def test_a_round_asked_for_the_fullest_package_names_it_in_its_claim(self):
        self.config.extract_most_first = True
        listed = listing("ext-1", "ext-2")
        listed["packages"][1]["tasks"] = 4
        fake = FakeExtractPackage()
        with mock.patch("wikilean.site.Site.packages", return_value=listed):
            outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertEqual([argv[argv.index("--package") + 1] for argv in fake.argvs if "--mode" in argv],
                         ["ext-2", "ext-2"])
        # nothing listed: the claim is left to the site, as without the setting
        fake = FakeExtractPackage()
        with mock.patch("wikilean.site.Site.packages", return_value={"packages": []}):
            self.round(fake)
        claims = [argv for argv in fake.argvs if "--mode" in argv]
        self.assertTrue(claims)
        self.assertFalse(any("--package" in argv for argv in claims))

    def test_a_give_up_whose_release_fails_tries_only_the_release_again(self):
        outcome, _ = self.give_up(**{"give-up": 1})
        self.assertIn("the next round tries only the release again", outcome.summary)
        fake = FakeExtractPackage(fail={"run": 3})
        outcome = self.round(fake)
        self.assertEqual([call for call in fake.calls if call != "interpreter"], ["renew", "give-up"])
        self.assertIn("released as gave_up", outcome.summary)
        self.assertNotIn("run", fake.calls, "the cut is not paid for again")


class EndedClaimTest(RoundCase):
    def test_a_claim_that_ended_with_nothing_else_free_says_so(self):
        """3a: "claim … has ended; claiming another package", then that none was free,
        before the round goes on to link work."""
        self.round(FakeExtractPackage(fail="seal"))
        printed: list[str] = []
        outcome = self.round(FakeExtractPackage(ended=True, free=False), printed)
        self.assertEqual(outcome.code, EX_NOTHING)
        self.assertIn("has ended; claiming another package", printed[0])
        self.assertEqual(printed[-1], "  no other extraction package is free to claim")


class HeldOnlyExtractTest(RoundCase):
    """F2: `--only extract` keeps the hold an earlier round set, and sets its own."""

    def test_only_extract_waits_out_the_hold_with_the_loops_stop_line(self):
        until = time.time() + 3600
        work.state.held_until("extract", until, why="unspent")
        printed: list[str] = []
        with mock.patch.object(extract.subprocess, "run",
                               side_effect=AssertionError("nothing runs while held")), \
                mock.patch.object(locate.subprocess, "run",
                                  side_effect=AssertionError("nothing runs while held")):
            code = work.run_loop(None, self.config, Options(unit="extract"), log=printed.append,
                                 sleep=lambda _s: None, rounds=3)
        self.assertEqual(code, EX_WAIT)
        self.assertEqual(len(printed), 1, printed)
        self.assertIn(f"[extract] stopped: extraction waits until {extract.resume_time(until)}, "
                      "because an earlier cut stopped before any model call cost anything",
                      printed[0])
        self.assertIn(f"Run `wikilean work --loop --only extract` again after "
                      f"{extract.resume_time(until)}.", printed[0])

    def test_only_extract_sets_the_hold_itself(self):
        fake = FakeExtractPackage(fail={"run": 3}, spend=False)
        with mock.patch.object(extract.subprocess, "run", side_effect=fake), \
                mock.patch.object(locate.subprocess, "run", side_effect=fake):
            outcome = work.run_round(None, self.config, Options(unit="extract"), log=lambda *_: None)
        self.assertEqual(outcome.details["cap"], "unspent")
        self.assertGreater(work.state.held_until("extract"), time.time() + 3000)
        self.assertEqual(work.state.held_why("extract"), "unspent")

    def test_a_claim_in_progress_is_carried_on_with_though_held(self):
        self.round(FakeExtractPackage(fail="seal"))
        work.state.held_until("extract", time.time() + 3600, why="unspent")
        fake = FakeExtractPackage()
        with mock.patch.object(extract.subprocess, "run", side_effect=fake), \
                mock.patch.object(locate.subprocess, "run", side_effect=fake):
            outcome = work.run_round(None, self.config, Options(unit="extract"), log=lambda *_: None)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)


class PlainFailureTest(RoundCase):
    """F3, X3, X7 and X13: what a failed cut says, and what counts as spent."""

    GATE_WORDS = ("the gate refused the cut of 2 article(s) after every attempt (inv-enwiki-1-2, "
                  "inv-enwiki-3-4); run --stage run --execute again to try those once more (the 0 "
                  "that passed are not paid for again)")

    def saying(self, fake, stdout: str = "", stderr: str = ""):
        """``fake``, with the run step saying ``stdout`` and ``stderr`` as the runner would."""
        def run(argv, **kwargs):
            answer = fake(argv, **kwargs)
            if "--claims" in argv and argv[argv.index("--stage") + 1] == "run" and "--execute" in argv:
                return mock.Mock(returncode=answer.returncode, stdout=stdout, stderr=stderr)
            return answer
        return run

    def test_a_call_claude_code_could_not_make_is_said_with_its_reason(self):
        """2f: the SDK failed and nothing was spent: Claude Code's reason, and never the
        runner's words about the gate, --execute, task ids or "0 that passed"."""
        fake = FakeExtractPackage(fail={"run": extract.RP_UNFINISHED}, spend=False)
        printed: list[str] = []
        outcome = self.round(self.saying(fake, stdout=self.GATE_WORDS), printed)
        self.assertIn("Claude Code could not make a call (ProcessError: not logged in), so nothing "
                      "was spent", outcome.summary)
        after = "\n".join(line for line in printed if not line.startswith("  cutting "))
        self.assertIn("Claude Code could not make a call (2 attempt(s))", after)
        for raw in ("gate", "--execute", "inv-", "0 that passed", "tries this article again"):
            self.assertNotIn(raw, outcome.summary)
            self.assertNotIn(raw, after)

    def test_an_article_whose_calls_all_failed_is_not_said_as_the_gates(self):
        record = {"task_id": "inv-enwiki-1-2", "gate": {"ok": False},
                  "attempts": [{"is_error": True}, {"is_error": True}]}
        line = extract.describe_cut(record, {"enwiki-1-2": "Identity function"})
        self.assertEqual(line, "Identity function: Claude Code could not make a call (2 attempt(s))")
        record["attempts"][1] = {"is_error": False}
        self.assertIn("the gate refused its cut", extract.describe_cut(record, {}))

    def test_tokens_alone_are_spent(self):
        """X3: a call that recorded tokens and no price was paid for."""
        self.assertTrue(extract.spent({"usd": 0.0, "input_tokens": 12}))
        self.assertTrue(extract.spent({"usd": 0.0, "cache_read_tokens": 3}))
        self.assertFalse(extract.spent({"usd": 0.0, "unpriced": 1, "seconds": 2.0}))

    def test_a_usage_limit_said_only_in_the_steps_output_stops_the_loop(self):
        """X7: no envelope says it (2b): the step's stderr is read too."""
        fake = FakeExtractPackage(fail={"run": 3}, spend=False)
        run = self.saying(fake, stderr="error: You've hit your limit · resets 3pm (UTC)\n")
        printed: list[str] = []
        with mock.patch.object(extract.subprocess, "run", side_effect=run), \
                mock.patch.object(locate.subprocess, "run", side_effect=run):
            code = work.run_loop(None, self.config, Options(unit="extract", verbose=False),
                                 log=printed.append, sleep=lambda _s: None, rounds=3)
        self.assertEqual(code, EX_WAIT)
        self.assertIn("usage limit is reached", printed[-1])
        self.assertIn("once it resets, at 3pm (UTC)", printed[-1])
        self.assertNotIn("release", [argv[argv.index("--stage") + 1] for argv in fake.argvs
                                     if "--stage" in argv])

    def test_a_steps_own_output_never_reaches_the_person(self):
        """X13: what a step prints goes to the round's log, not to the screen."""
        marker = "RUNNER-OWN-LINE 4f1c"

        def run(argv, **kwargs):
            answer = fake(argv, **kwargs)
            if argv[0] != "git" and "--claims" in argv:
                return mock.Mock(returncode=answer.returncode, stdout=marker + "\n", stderr=marker)
            return answer
        fake = FakeExtractPackage()
        printed: list[str] = []
        outcome = self.round(run, printed)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertNotIn(marker, "\n".join(printed) + outcome.summary)
        log = next((fake.workdir / extract.LOGS_DIR).glob("round-*.log")).read_text(encoding="utf-8")
        self.assertIn(marker, log)


class WorkChoosesExtractTest(ExtractCase):
    """`work` tries extract first whenever an extraction package is open."""

    def setUp(self):
        super().setUp()
        secrets.store_token(TOKEN, prefer="file")
        self.site = fakes.FakeWikiLean()
        self.addCleanup(self.site.close)
        self.client = Site(self.site.base_url, TOKEN)

    def run_round(self, config: Config, options: Options = Options()):
        called = []

        def fake_extract(cfg, opts, *, log=print):
            called.append(opts.unit)
            return work.Outcome(EX_OK, unit="extract", summary="cut")

        with mock.patch.object(extract, "run_extract", side_effect=fake_extract), \
                mock.patch.object(extract, "preconditions",
                                  side_effect=lambda cfg, sdk=True: [] if cfg.locate_checkout
                                  else [locate.Missing("a WikiLean checkout", "")]), \
                mock.patch.object(work, "find_candidate", return_value=None):
            outcome = work.run_round(self.client, config, options, log=lambda *_: None)
        return outcome, called

    def test_an_open_extraction_package_is_the_round(self):
        self.site.packages = [{"run_id": "ext-1", "mode": "extract", "available": True}]
        outcome, called = self.run_round(self.ready_config())
        self.assertEqual((outcome.unit, called), ("extract", [None]))

    def test_no_open_package_hands_the_round_to_review_and_tag(self):
        self.site.packages = [{"run_id": "loc-1", "mode": "locate", "available": True},
                              {"run_id": "ext-1", "mode": "extract", "available": False}]
        outcome, called = self.run_round(self.ready_config())
        self.assertEqual(called, [])
        self.assertEqual(outcome.code, EX_NOTHING)

    def test_a_machine_that_cannot_cut_is_never_handed_one(self):
        self.site.packages = [{"run_id": "ext-1", "mode": "extract", "available": True}]
        outcome, called = self.run_round(Config())
        self.assertEqual(called, [])
        self.assertFalse(any(call["path"] == "/api/packages" for call in self.site.calls))

    def test_an_open_package_this_machine_cannot_cut_leaves_the_round_to_review(self):
        self.site.packages = [{"run_id": "ext-1", "mode": "extract", "available": True}]
        printed: list[str] = []
        with mock.patch.object(extract, "preconditions",
                               side_effect=lambda cfg, sdk=True:
                               [locate.Missing("the Claude Agent SDK", "pip install")] if sdk else []), \
                mock.patch.object(extract, "run_extract") as ran, \
                mock.patch.object(work, "find_candidate", return_value=None):
            outcome = work.run_round(self.client, self.ready_config(), Options(), log=printed.append)
        ran.assert_not_called()
        self.assertEqual(outcome.code, EX_NOTHING)
        self.assertTrue(any("cannot cut it" in line for line in printed), printed)

    def test_unit_extract_forces_it(self):
        outcome, called = self.run_round(self.ready_config(), Options(unit="extract"))
        self.assertEqual(called, ["extract"])
        self.assertFalse(any(call["path"] == "/api/packages" for call in self.site.calls))

    def test_a_claim_in_progress_is_carried_on_with_though_none_is_listed(self):
        config = self.ready_config()
        directory = extract.top_dir(config) / "claims" / "20261210T000000Z"
        directory.mkdir(parents=True)
        (directory / locate.CLAIM_JSON).write_text(json.dumps(
            {"schema": locate.CLAIM_SCHEMA, "claim_id": "clm-1", "run_id": "ext-1",
             "state": "live", "lease_until": (time.time() + 3600) * 1000}), encoding="utf-8")
        outcome, called = self.run_round(config)
        self.assertEqual(called, [None])

    def test_a_package_another_contributor_took_first_is_no_failure(self):
        self.site.packages = [{"run_id": "ext-1", "mode": "extract", "available": True}]
        with mock.patch.object(extract, "run_extract",
                               return_value=work.Outcome(EX_NOTHING, unit="extract")), \
                mock.patch.object(extract, "preconditions", return_value=[]), \
                mock.patch.object(work, "find_candidate", return_value=None):
            outcome = work.run_round(self.client, self.ready_config(), Options(),
                                     log=lambda *_: None)
        self.assertIsNone(outcome.unit)
        self.assertEqual(outcome.code, EX_NOTHING)


class ConsentTest(ExtractCase):
    """A config from before the extract unit says yes once before its first extraction round."""

    def setUp(self):
        super().setUp()
        secrets.store_token(TOKEN, prefer="file")
        self.site = fakes.FakeWikiLean()
        self.addCleanup(self.site.close)
        self.client = Site(self.site.base_url, TOKEN)

    def older_config(self) -> Config:
        config = self.ready_config()
        config.extract_consent = ""
        return config

    def saved(self) -> dict:
        from wikilean.config import config_path
        path = config_path()
        return json.loads(path.read_text()) if path.exists() else {}

    def round_with(self, config: Config, options: Options):
        printed: list[str] = []
        called = []
        with mock.patch.object(extract, "run_extract",
                               side_effect=lambda cfg, opts, *, log=print: called.append(opts.unit)
                               or work.Outcome(EX_OK, unit="extract", summary="cut")), \
                mock.patch.object(extract, "preconditions", return_value=[]), \
                mock.patch.object(work, "find_candidate", return_value=None):
            outcome = work.run_round(self.client, config, options, log=printed.append)
        return outcome, called, printed

    def test_nobody_to_ask_skips_extraction_in_one_line(self):
        self.site.packages = [{"run_id": "ext-1", "mode": "extract", "available": True}]
        outcome, called, printed = self.round_with(self.older_config(), Options())
        self.assertEqual(called, [])
        self.assertEqual(outcome.code, EX_NOTHING, "the round goes on to review and tag")
        self.assertEqual(len(printed), 1, printed)
        self.assertIn('"extract_consent": "yes"', printed[0])
        self.assertNotIn("extract_consent", self.saved(), "nothing is recorded for a question not asked")

    def test_yes_at_the_terminal_is_recorded_and_the_round_cuts(self):
        self.site.packages = [{"run_id": "ext-1", "mode": "extract", "available": True}]
        asked: list[str] = []
        config = self.older_config()
        outcome, called, printed = self.round_with(
            config, Options(prompt=lambda question: asked.append(question) or "y"))
        self.assertEqual(len(asked), 1)
        self.assertIn(extract.NOTICE, "\n".join(printed), "it says what extraction is first")
        self.assertIn("$5", extract.NOTICE)
        self.assertEqual(called, [None])
        self.assertEqual(self.saved()["extract_consent"], "yes")
        journal = [json.loads(line) for line in
                   (Path(os.environ["XDG_STATE_HOME"]) / "wikilean" / "journal.jsonl")
                   .read_text().splitlines()]
        self.assertIn({"answer": "yes"}, [{k: v for k, v in entry.items() if k == "answer"}
                                          for entry in journal if entry.get("event") == "extract-consent"])
        # and it is never asked again
        outcome, called, printed = self.round_with(config, Options(prompt=lambda q: self.fail("asked twice")))
        self.assertEqual(called, [None])

    def test_no_is_recorded_and_not_asked_again(self):
        self.site.packages = [{"run_id": "ext-1", "mode": "extract", "available": True}]
        config = self.older_config()
        outcome, called, printed = self.round_with(config, Options(prompt=lambda q: "n"))
        self.assertEqual(called, [])
        self.assertEqual(self.saved()["extract_consent"], "no")
        outcome, called, printed = self.round_with(config, Options(prompt=lambda q: self.fail("asked twice")))
        self.assertEqual(called, [])
        self.assertTrue(any("you said no" in line for line in printed), printed)

    def test_no_package_open_asks_nothing(self):
        self.site.packages = []
        outcome, called, printed = self.round_with(self.older_config(),
                                                   Options(prompt=lambda q: self.fail("asked")))
        self.assertEqual(called, [])

    def test_unit_extract_with_nobody_to_ask_refuses(self):
        outcome, called, printed = self.round_with(self.older_config(), Options(unit="extract"))
        self.assertEqual(called, [])
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("not turned on", outcome.summary)

    def test_a_dry_run_needs_no_yes(self):
        outcome, called, printed = self.round_with(self.older_config(),
                                                   Options(unit="extract", dry_run=True))
        self.assertEqual(called, ["extract"])

    def test_the_cli_asks_only_a_person_at_a_terminal_in_a_single_round(self):
        from wikilean import cli
        seen = {}

        def capture(site, config, options, **kwargs):
            seen["prompt"] = options.prompt
            return work.Outcome(EX_NOTHING) if "rounds" not in kwargs else 0

        for argv, tty, expected in ((["work"], True, input), (["work", "--loop"], True, None),
                                    (["work"], False, None)):
            with mock.patch.object(cli, "run_round", side_effect=capture), \
                    mock.patch.object(cli, "run_loop", side_effect=capture), \
                    mock.patch.object(cli.sys.stdin, "isatty", return_value=tty), \
                    mock.patch.object(cli.sys.stdout, "isatty", return_value=tty):
                cli.main(["--base-url", self.site.base_url, *argv])
            self.assertIs(seen["prompt"], expected, argv)


if __name__ == "__main__":
    unittest.main(verbosity=2)
