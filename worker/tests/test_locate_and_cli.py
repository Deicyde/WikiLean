#!/usr/bin/env python3
"""The locate unit's two opt-ins and its wiring, and the read-only commands."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fakes
from wikilean import locate, model, secrets
from wikilean.cli import main
from wikilean.config import Config
from wikilean.work import EX_FAILED, EX_NOTHING, EX_OK, EX_WAIT, Options

TOKEN = "wla_" + "E" * 43


class LocateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # resolved: on macOS the temporary directory is reached through the /var link
        self.directory = Path(self.tmp.name).resolve()
        self.env = mock.patch.dict(os.environ, fakes.private_home(self.directory), clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop(secrets.ENV_TOKEN, None)
        # On macOS the token lookup asks the login Keychain through `security`, a subprocess the
        # dry-run test forbids; these tests read the token file only, as on Linux.
        keychain = mock.patch.object(secrets, "_security", return_value=None)
        keychain.start()
        self.addCleanup(keychain.stop)

    def ready_config(self) -> Config:
        """A config in which every precondition but the token is satisfied."""
        checkout = self.directory / "WikiLean"
        for script in (locate.RUN_PACKAGE, locate.CLAIMS):
            path = checkout / script
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# stand-in\n", encoding="utf-8")
        return Config(locate_enabled=True, locate_checkout=str(checkout),
                      locate_workdir=str(self.directory / "wd"))


class LocateGateTest(LocateCase):
    def test_the_config_flag_alone_does_not_start_it(self):
        outcome = locate.run_locate(self.ready_config(), Options(enable_locate=False), log=lambda *_: None)
        self.assertEqual(outcome.code, EX_NOTHING)
        self.assertIn("--enable-locate", outcome.summary)

    def test_the_command_flag_alone_does_not_start_it(self):
        config = self.ready_config()
        config.locate_enabled = False
        outcome = locate.run_locate(config, Options(enable_locate=True), log=lambda *_: None)
        self.assertEqual(outcome.code, EX_NOTHING)
        self.assertIn("locate_enabled", outcome.summary)

    def test_with_both_opt_ins_it_still_refuses_until_the_prerequisites_exist(self):
        config = Config(locate_enabled=True)
        gaps = locate.preconditions(config)
        self.assertTrue(any("checkout" in gap.what for gap in gaps))
        self.assertTrue(any("work directory" in gap.what for gap in gaps))
        self.assertTrue(any("agent token" in gap.what for gap in gaps))
        outcome = locate.run_locate(config, Options(enable_locate=True), log=lambda *_: None)
        self.assertEqual(outcome.code, EX_FAILED)

    def test_a_ready_configuration_reports_only_the_missing_token(self):
        gaps = locate.preconditions(self.ready_config())
        self.assertEqual([gap.what for gap in gaps], ["an agent token"])

    def test_a_checkout_from_before_claims_mode_is_named(self):
        config = self.ready_config()
        (Path(config.locate_checkout) / locate.CLAIMS).unlink()
        self.assertEqual([gap.what for gap in locate.preconditions(config)],
                         [locate.CLAIMS, "an agent token"])

    def test_the_dry_run_prints_the_sequence_and_runs_nothing(self):
        secrets.store_token(TOKEN, prefer="file")
        printed: list[str] = []
        with mock.patch.object(locate.subprocess, "run", side_effect=AssertionError("ran a command")):
            outcome = locate.run_locate(self.ready_config(), Options(enable_locate=True, dry_run=True),
                                        log=printed.append)
        self.assertEqual(outcome.code, EX_OK)
        text = "\n".join(printed)
        self.assertIn("run_package.py --claims", text)
        for stage in ("claim", "index", "run", "seal", "results", "release"):
            self.assertIn(f"--stage {stage}", text)
        self.assertNotIn("--repo", text)
        self.assertNotIn(TOKEN, text)
        self.assertFalse((Path(self.ready_config().locate_workdir) / locate.PROGRESS_JSON).exists())

    def test_the_free_stages_come_before_the_paid_one(self):
        argvs = [" ".join(step.argv) for step in locate.steps(self.ready_config())]
        claimed = next(i for i, argv in enumerate(argvs) if "--stage claim --execute" in argv)
        preview = next(i for i, argv in enumerate(argvs) if argv.endswith("--stage run"))
        paid = next(i for i, argv in enumerate(argvs) if "--stage run --execute" in argv)
        sealed = next(i for i, argv in enumerate(argvs) if "--stage seal" in argv)
        submitted = next(i for i, argv in enumerate(argvs) if "--stage results" in argv and "--execute" in argv)
        released = next(i for i, argv in enumerate(argvs) if "--stage release" in argv)
        self.assertEqual([claimed, preview, paid, sealed, submitted, released],
                         sorted([claimed, preview, paid, sealed, submitted, released]))
        self.assertTrue(argvs[released].endswith("--reason done --execute"))

    def test_every_step_is_given_the_token_in_its_environment(self):
        environment = locate.child_environment(TOKEN)
        self.assertEqual(environment[secrets.ENV_TOKEN], TOKEN)

    def test_the_token_is_never_an_argument_of_any_step(self):
        seal = locate.seal_values({"run_id": "loc-7"}, "a" * 40)
        for step in locate.steps(self.ready_config(), "/tmp/wd/claims/x", seal):
            self.assertNotIn(TOKEN, " ".join(step.argv))
            self.assertFalse(any(part.startswith("wla_") for part in step.argv))

    def test_an_inherited_token_is_replaced_by_the_stored_one(self):
        with mock.patch.dict(os.environ, {secrets.ENV_TOKEN: "wla_" + "Z" * 43}):
            self.assertNotIn(secrets.ENV_TOKEN, locate.child_environment(None))
            self.assertEqual(locate.child_environment(TOKEN)[secrets.ENV_TOKEN], TOKEN)

    def test_no_step_is_handed_an_anthropic_key(self):
        """CLAUDE.md's "Max-auth gotcha": with ANTHROPIC_API_KEY set, a
        subscription `claude` call fails silently ("error result: success", 0
        tokens). scripts/pipeline/contribute/bridge.sh unsets it before running
        exactly this pipeline; so does model.py's allowlist; so does this."""
        ambient = {"ANTHROPIC_API_KEY": "sk-should-not-travel",
                   "ANTHROPIC_AUTH_TOKEN": "sk-bearer-should-not-travel",
                   "ANTHROPIC_BASE_URL": "https://elsewhere.invalid"}
        with mock.patch.dict(os.environ, ambient):
            environment = locate.child_environment(TOKEN)
        self.assertEqual(set(ambient) - set(locate.ANTHROPIC_ENV_KEYS), set(),
                         "the bearer form of the key is unset too")
        for variable in locate.ANTHROPIC_ENV_KEYS:
            self.assertNotIn(variable, environment)

    def test_a_contributor_who_pays_by_api_key_can_keep_it(self):
        ambient = {"ANTHROPIC_API_KEY": "sk-mine", "ANTHROPIC_BASE_URL": "https://mine.invalid"}
        with mock.patch.dict(os.environ, ambient):
            environment = locate.child_environment(None, keep_anthropic_env=True)
        self.assertEqual(environment["ANTHROPIC_API_KEY"], "sk-mine")
        self.assertEqual(environment["ANTHROPIC_BASE_URL"], "https://mine.invalid")

    def test_the_opt_in_is_a_config_field_and_is_off_by_default(self):
        self.assertFalse(Config().locate_keep_anthropic_env)
        self.assertTrue(Config(locate_keep_anthropic_env=True).locate_keep_anthropic_env)

    def test_the_set_id_and_creation_time_are_what_the_seal_accepts(self):
        import datetime
        import re
        moment = datetime.datetime(2026, 11, 30, 19, 5, 7, tzinfo=datetime.timezone.utc)
        seal = locate.seal_values({"run_id": "loc-" + "x" * 60}, "b" * 40, moment)
        # build_store.py TOKEN_RE, and seal's ISO 8601 UTC ending in Z
        self.assertRegex(seal["set_id"], r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
        self.assertTrue(seal["set_id"].endswith(".20261130T190507Z"))
        self.assertEqual(seal["created"], "2026-11-30T19:05:07Z")
        self.assertTrue(re.fullmatch(r"[0-9a-f]{40}", seal["producer_commit"]))


class FakeRunPackage:
    """run_package.py --claims as the unit sees it: exit codes and the claim it records.

    Each call is named from its own argv: ``--stage claim --execute --package <run>`` is
    the renewal of a held claim (locate.renew_step), and plain ``--stage claim
    --execute`` the claim. ``fail`` names the steps that fail, with the exit code each
    gets (a name alone exits 1, a definite failure). A renewal once the lease has run
    out records the end and exits 2, as run_package.py does with the Worker's
    ``claim_expired`` (``ends_at_expiry``). ``moved_days`` and ``tip_days`` are how long
    ago ``origin/main``'s reflog and its tip's commit say it moved (None: git has none).
    """

    COMMIT = "c" * 40

    def __init__(self, *, free: bool = True, fail: str | dict | None = None,
                 ended: bool = False, interpreter: str = "", fetch: int = 0,
                 contains: bool = True, expires_in: float = 7 * 86400,
                 ends_at_expiry: bool = True, moved_days: float | None = 0.5,
                 tip_days: float | None = 3.0):
        self.free, self.ended, self.interpreter = free, ended, interpreter
        self.ends_at_expiry, self.moved_days, self.tip_days = ends_at_expiry, moved_days, tip_days
        self.git_environments: list[dict] = []
        self.fail = {fail: 1} if isinstance(fail, str) else dict(fail or {})
        self.fetch, self.contains, self.expires_in = fetch, contains, expires_in
        self.calls: list[str] = []
        self.environments: list[dict] = []
        self.workdirs: list[Path] = []
        self.git: list[list[str]] = []
        self.other_environments: list[dict] = []

    def __call__(self, argv, env=None, cwd=None, capture_output=False, text=False, timeout=None):
        if argv[0] == "git":
            command = list(argv[3:])
            self.git.append(command)
            self.other_environments.append(env)
            self.git_environments.append(env)
            if command[0] == "fetch":
                return mock.Mock(returncode=self.fetch, stdout="", stderr="could not resolve host")
            if command[:2] == ["rev-parse", "--git-path"]:
                return mock.Mock(returncode=0, stdout=".git/FETCH_HEAD\n", stderr="")
            if command[0] in ("reflog", "log"):
                days = self.moved_days if command[0] == "reflog" else self.tip_days
                if days is None:
                    return mock.Mock(returncode=0 if command[0] == "reflog" else 128,
                                     stdout="", stderr="")
                moment = int(time.time() - days * 86400)
                return mock.Mock(returncode=0, stderr="",
                                 stdout=(f"origin/main@{{{moment}}}" if command[0] == "reflog"
                                         else str(moment)) + "\n")
            if command[0] == "merge-base":
                return mock.Mock(returncode=0 if self.contains else 1, stdout="", stderr="")
            return mock.Mock(returncode=0, stdout=self.COMMIT + "\n", stderr="")
        if argv[1] == "-I":
            self.calls.append("interpreter")
            self.other_environments.append(env)
            return mock.Mock(returncode=0, stdout=self.interpreter + "\n", stderr="")
        assert "--claims" in argv, argv
        stage = argv[argv.index("--stage") + 1]
        self.workdir = Path(argv[argv.index("--workdir") + 1])
        self.workdirs.append(self.workdir)
        claim = locate._read(self.workdir / locate.CLAIM_JSON)
        held = bool(claim and claim.get("state") == "live")
        key = stage + ("" if "--execute" in argv else "-preview")
        key = {"index": "index", "seal": "seal", "release": "release"}.get(stage, key)
        if key == "claim" and "--package" in argv and "--mode" not in argv:
            key = "renew"   # a claim naming its package (extract's, past a given-up one) has --mode
        if key == "release" and "gave_up" in argv:
            key = "give-up"
        self.calls.append(key)
        self.environments.append(env)
        if key == "renew" and self.ends_at_expiry and claim \
                and claim.get("lease_until", float("inf")) <= time.time() * 1000:
            # claims.ts caps the lease at expires_at and answers claim_expired once it is
            # out; run_package.py records the end and exits 2
            self.ended = True
        if key == "renew" and self.ended:
            claim["state"] = "ended"
            (self.workdir / locate.CLAIM_JSON).write_text(json.dumps(claim), encoding="utf-8")
            return mock.Mock(returncode=2)
        if key in self.fail:
            return mock.Mock(returncode=self.fail[key])
        if key == "claim" and self.free:
            self.workdir.mkdir(parents=True, exist_ok=True)
            if not held:
                now = time.time()
                (self.workdir / locate.CLAIM_JSON).write_text(json.dumps(
                    {"schema": locate.CLAIM_SCHEMA, "claim_id": f"clm-{len(self.calls)}",
                     "run_id": argv[argv.index("--package") + 1] if "--package" in argv else "loc-7",
                     "state": "live", "claimed_at": now * 1000,
                     "lease_until": (now + min(86400, self.expires_in)) * 1000,
                     "expires_at": (now + self.expires_in) * 1000}), encoding="utf-8")
        if key in ("release", "give-up"):
            claim = json.loads((self.workdir / locate.CLAIM_JSON).read_text(encoding="utf-8"))
            claim["state"] = "completed" if key == "release" else "released"
            (self.workdir / locate.CLAIM_JSON).write_text(json.dumps(claim), encoding="utf-8")
        return mock.Mock(returncode=0)


class LocateRoundTest(LocateCase):
    """A real (not dry) locate round, with run_package.py replaced by FakeRunPackage."""

    ALL = ["interpreter", "claim-preview", "claim", "index", "run-preview", "run", "seal",
           "results-preview", "results", "release"]

    def setUp(self):
        super().setUp()
        secrets.store_token(TOKEN, prefer="file")
        self.config = self.ready_config()
        self.workdir = Path(self.config.locate_workdir)

    def progress(self) -> dict:
        return json.loads((self.workdir / locate.PROGRESS_JSON).read_text(encoding="utf-8"))

    def round(self, fake: FakeRunPackage):
        with mock.patch.object(locate.subprocess, "run", side_effect=fake):
            return locate.run_locate(self.config, Options(enable_locate=True), log=lambda *_: None)

    def test_a_round_claims_runs_seals_submits_and_releases(self):
        fake = FakeRunPackage()
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertTrue(outcome.wrote)
        self.assertEqual(fake.calls, self.ALL)
        for environment in fake.environments:
            self.assertEqual(environment[secrets.ENV_TOKEN], TOKEN)

    def test_nothing_free_is_no_work_not_a_failure(self):
        fake = FakeRunPackage(free=False)
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_NOTHING)
        self.assertEqual(fake.calls, ["interpreter", "claim-preview", "claim"])

    def test_a_failure_after_the_paid_run_resumes_without_paying_again(self):
        first = FakeRunPackage(fail="results")
        outcome = self.round(first)
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("still held", outcome.summary)
        sealed = self.progress()["seal"]
        second = FakeRunPackage()
        self.assertEqual(self.round(second).code, EX_OK)
        # the service is asked about the claim first, then only what is left runs
        self.assertEqual(second.calls, ["interpreter", "renew", "results", "release"])
        # the seal's values are chosen once per claim
        self.assertEqual(self.progress()["seal"], sealed)
        self.assertEqual(set(second.workdirs), set(first.workdirs))

    def test_a_release_intake_has_not_decided_on_is_tried_again_alone(self):
        outcome = self.round(FakeRunPackage(fail={"release": locate.RP_RETRY}))
        self.assertEqual(outcome.code, EX_WAIT, outcome.summary)
        again = FakeRunPackage()
        self.assertEqual(self.round(again).code, EX_OK)
        self.assertEqual(again.calls, ["interpreter", "renew", "release"])

    def test_the_next_round_after_a_release_claims_a_new_package_in_a_new_directory(self):
        # a work directory that ran one package refuses the next (work.materialise)
        first = FakeRunPackage()
        self.assertEqual(self.round(first).code, EX_OK)
        nxt = FakeRunPackage()
        self.assertEqual(self.round(nxt).code, EX_OK)
        self.assertEqual(nxt.calls, self.ALL)
        self.assertEqual(len(set(first.workdirs)), 1)
        self.assertEqual(len(set(nxt.workdirs)), 1)
        self.assertNotEqual(first.workdirs[0], nxt.workdirs[0])
        for directory in (first.workdirs[0], nxt.workdirs[0]):
            self.assertEqual(directory.parent, self.workdir / locate.CLAIMS_DIR)

    def test_a_round_that_claimed_nothing_keeps_its_directory_for_the_next(self):
        # run_package.py retries a claim whose answer was lost with the request key it
        # left in that directory, so the next round must claim from the same one
        idle = FakeRunPackage(free=False)
        self.assertEqual(self.round(idle).code, EX_NOTHING)
        busy = FakeRunPackage()
        self.assertEqual(self.round(busy).code, EX_OK)
        self.assertEqual(set(busy.workdirs), set(idle.workdirs))

    def test_a_progress_file_pointing_elsewhere_is_not_followed(self):
        elsewhere = self.directory / "elsewhere"
        elsewhere.mkdir()
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / locate.PROGRESS_JSON).write_text(json.dumps(
            {"schema": locate.PROGRESS_SCHEMA, "workdir": str(elsewhere), "claim_id": None,
             "done": []}), encoding="utf-8")
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertEqual(fake.workdirs[0].parent, self.workdir / locate.CLAIMS_DIR)

    def test_a_claim_the_service_says_has_ended_starts_over_with_a_new_one(self):
        failed = FakeRunPackage(fail="seal")
        self.round(failed)
        fresh = FakeRunPackage(ended=True)
        self.assertEqual(self.round(fresh).code, EX_OK)
        self.assertEqual(fresh.calls, ["interpreter", "renew"] + self.ALL[1:])
        self.assertNotEqual(fresh.workdirs[-1], failed.workdirs[0])

    def test_a_step_that_keeps_failing_gives_the_claim_up(self):
        # a definite failure (exit 2) before the paid run, three rounds in a row
        for number in range(1, locate.GIVE_UP_AFTER):
            outcome = self.round(FakeRunPackage(fail={"run-preview": 2}))
            self.assertIn(f"({number} of {locate.GIVE_UP_AFTER})", outcome.summary)
        last = FakeRunPackage(fail={"run-preview": 2})
        outcome = self.round(last)
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("released as gave_up", outcome.summary)
        self.assertEqual(last.calls[-2:], ["run-preview", "give-up"])
        nxt = FakeRunPackage()
        self.assertEqual(self.round(nxt).code, EX_OK)
        self.assertEqual(nxt.calls, self.ALL)
        self.assertNotEqual(nxt.workdirs[0], last.workdirs[0])

    def test_a_failing_claim_step_counts_too(self):
        # a package whose gate code this checkout cannot vouch for fails the claim step
        # every round, renewing the claim each time, until it is given up
        self.round(FakeRunPackage(fail="index"))
        for _ in range(locate.GIVE_UP_AFTER):
            last = FakeRunPackage(fail="renew")
            outcome = self.round(last)
        self.assertIn("released as gave_up", outcome.summary)
        self.assertEqual(last.calls, ["interpreter", "renew", "give-up"])

    def test_an_interpreter_results_would_refuse_claims_nothing(self):
        fake = FakeRunPackage(interpreter="build_store needs CPython 3.12.13 or a later 3.12")
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("nothing was claimed", outcome.summary)
        self.assertEqual(fake.calls, ["interpreter"])


    # ---- the paid run (finding 1) ------------------------------------------------

    def test_a_failed_paid_run_is_recorded_as_started_and_resumed(self):
        first = FakeRunPackage(fail="run")
        outcome = self.round(first)
        self.assertEqual(outcome.code, EX_FAILED)
        progress = self.progress()
        self.assertEqual(progress["started"], "run")
        self.assertNotIn("run", progress["done"])
        second = FakeRunPackage()
        self.assertEqual(self.round(second).code, EX_OK)
        # the next round resumes the run (run_package.py skips the finished tasks) and
        # goes on; nothing before it runs again
        self.assertEqual(second.calls, ["interpreter", "renew", "run", "seal",
                                        "results-preview", "results", "release"])
        self.assertNotIn("started", self.progress())

    def test_the_run_is_started_before_it_is_paid_for(self):
        seen = []

        class Watching(FakeRunPackage):
            def __call__(inner, argv, **kwargs):
                if "--stage" in argv and argv[argv.index("--stage") + 1] == "run" \
                        and "--execute" in argv:
                    seen.append(self.progress().get("started"))
                return super().__call__(argv, **kwargs)

        self.assertEqual(self.round(Watching()).code, EX_OK)
        self.assertEqual(seen, ["run"])

    def test_a_run_that_stopped_before_any_task_is_a_free_failure(self):
        outcome = self.round(FakeRunPackage(fail={"run": locate.RP_NOT_RUN}))
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("nothing was paid for", outcome.summary)
        self.assertIn(f"(1 of {locate.GIVE_UP_AFTER})", outcome.summary)
        self.assertNotIn("started", self.progress())
        self.assertEqual(self.progress()["failures"], {"run": 1})

    # ---- what a failure counts for (finding 3) -------------------------------------

    def test_a_ten_minute_outage_after_a_finished_run_gives_nothing_up(self):
        outcome = self.round(FakeRunPackage(fail={"results": locate.RP_RETRY}))
        self.assertEqual(outcome.code, EX_WAIT, outcome.summary)
        self.assertIn("run", self.progress()["done"])
        # the --loop's rounds during the outage: each renewal cannot reach the site
        for _ in range(locate.GIVE_UP_AFTER * 3):
            fake = FakeRunPackage(fail={"renew": locate.RP_RETRY})
            outcome = self.round(fake)
            self.assertEqual(outcome.code, EX_WAIT, outcome.summary)
            self.assertLessEqual(outcome.wait, locate.RETRY_WAIT)
            self.assertNotIn("give-up", fake.calls)
        self.assertEqual(self.progress()["failures"], {})
        back = FakeRunPackage()
        self.assertEqual(self.round(back).code, EX_OK)
        self.assertEqual(back.calls, ["interpreter", "renew", "results", "release"])

    def test_a_slow_intake_waits(self):
        self.assertEqual(self.round(FakeRunPackage(fail={"release": locate.RP_RETRY})).code, EX_WAIT)
        for _ in range(20):
            fake = FakeRunPackage(fail={"release": locate.RP_RETRY})
            self.assertEqual(self.round(fake).code, EX_WAIT)
            self.assertEqual(fake.calls, ["interpreter", "renew", "release"])
        self.assertEqual(self.progress()["failures"], {})
        self.assertEqual(self.round(FakeRunPackage()).code, EX_OK)

    def test_a_definite_failure_still_gives_up_after_three(self):
        for number in range(1, locate.GIVE_UP_AFTER + 1):
            last = FakeRunPackage(fail={"index": 2})
            outcome = self.round(last)
        self.assertIn("released as gave_up", outcome.summary)
        self.assertEqual(last.calls[-1], "give-up")

    def test_a_retry_later_before_the_paid_run_does_not_count_either(self):
        for _ in range(locate.GIVE_UP_AFTER + 2):
            fake = FakeRunPackage(fail={"index": locate.RP_RETRY})
            self.assertEqual(self.round(fake).code, EX_WAIT)
            self.assertNotIn("give-up", fake.calls)

    def test_a_claim_whose_paid_run_is_done_is_never_released_by_the_unit(self):
        for _ in range(locate.GIVE_UP_AFTER + 2):
            fake = FakeRunPackage(fail={"results": 2})
            outcome = self.round(fake)
            self.assertEqual(outcome.code, EX_FAILED)
            self.assertIn("never given up", outcome.summary)
            self.assertNotIn("give-up", fake.calls)
        self.assertEqual(self.progress()["failures"], {"results": locate.GIVE_UP_AFTER + 2})

    def test_the_wait_is_bounded_by_the_claim_not_by_rounds(self):
        # a claim with a minute left: the wait is no longer than the minute
        outcome = self.round(FakeRunPackage(fail={"release": locate.RP_RETRY}, expires_in=60))
        self.assertEqual(outcome.code, EX_WAIT)
        self.assertLessEqual(outcome.wait, 60)
        # once the claim can be held no longer, a wait counts as a failure (and, the
        # paid run being done, still releases nothing)
        claim_path = Path(self.progress()["workdir"]) / locate.CLAIM_JSON
        claim = json.loads(claim_path.read_text())
        claim["lease_until"] = claim["expires_at"] = (time.time() - 1) * 1000
        claim_path.write_text(json.dumps(claim), encoding="utf-8")
        # (the Worker would end the claim at its renewal; this is a local clock ahead of
        # the Worker's, so the renewal still succeeds and only the deadline has passed)
        fake = FakeRunPackage(fail={"release": locate.RP_RETRY}, ends_at_expiry=False)
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertEqual(self.progress()["failures"], {"release": 1})
        self.assertNotIn("give-up", fake.calls)

    def test_a_transient_failure_of_the_claim_step_is_a_wait(self):
        fake = FakeRunPackage(fail={"claim": locate.RP_RETRY})
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_WAIT, outcome.summary)

    # ---- one round at a time (finding 5) ---------------------------------------------

    def test_a_second_round_stops_while_one_is_running(self):
        held = locate.take_lock(self.workdir)
        self.assertIsNotNone(held)
        try:
            fake = FakeRunPackage()
            outcome = self.round(fake)
            self.assertEqual(outcome.code, EX_WAIT)
            self.assertIn("another locate round is running", outcome.summary)
            self.assertEqual(fake.calls, [])
            self.assertFalse((self.workdir / locate.PROGRESS_JSON).exists())
        finally:
            held.close()
        self.assertEqual(self.round(FakeRunPackage()).code, EX_OK)

    def test_the_lock_is_held_for_the_whole_round(self):
        seen = []

        class Probing(FakeRunPackage):
            def __call__(inner, argv, **kwargs):
                other = locate.take_lock(self.workdir)
                seen.append(other is None)
                if other is not None:
                    other.close()
                return super().__call__(argv, **kwargs)

        self.assertEqual(self.round(Probing()).code, EX_OK)
        self.assertTrue(seen and all(seen))

    # ---- the progress file (N3, N4) ---------------------------------------------------

    def test_a_corrupt_progress_file_resumes_the_live_claim(self):
        self.round(FakeRunPackage(fail="run"))
        held = Path(self.progress()["workdir"])
        (self.workdir / locate.PROGRESS_JSON).write_text("{not json", encoding="utf-8")
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertNotIn("claim", fake.calls)
        self.assertEqual(fake.calls[:3], ["interpreter", "renew", "index"])
        self.assertEqual(set(fake.workdirs), {held})

    def test_a_lost_progress_file_resumes_the_live_claim(self):
        self.round(FakeRunPackage(fail="seal"))
        held = Path(self.progress()["workdir"])
        (self.workdir / locate.PROGRESS_JSON).unlink()
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertNotIn("claim", fake.calls)
        self.assertEqual(set(fake.workdirs), {held})

    def test_a_stale_progress_file_gives_way_to_the_live_claim(self):
        # the progress names a directory whose claim has ended; another holds a live one
        self.round(FakeRunPackage(fail="seal"))
        live = Path(self.progress()["workdir"])
        stale = self.workdir / locate.CLAIMS_DIR / "20260101T000000Z"
        stale.mkdir()
        (stale / locate.CLAIM_JSON).write_text(json.dumps(
            {"schema": locate.CLAIM_SCHEMA, "claim_id": "clm-old", "run_id": "loc-6",
             "state": "released"}), encoding="utf-8")
        record = self.progress()
        record.update(workdir=str(stale), claim_id="clm-old")
        (self.workdir / locate.PROGRESS_JSON).write_text(json.dumps(record), encoding="utf-8")
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertNotIn("claim", fake.calls)
        self.assertEqual(set(fake.workdirs), {live})

    def test_a_progress_workdir_that_only_looks_like_a_claim_directory_is_not_followed(self):
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / locate.CLAIMS_DIR).mkdir()
        elsewhere = self.directory / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / locate.CLAIM_JSON).write_text(json.dumps(
            {"schema": locate.CLAIM_SCHEMA, "claim_id": "clm-x", "run_id": "loc-9",
             "state": "live"}), encoding="utf-8")
        link = self.workdir / locate.CLAIMS_DIR / "20260101T000000Z"
        link.symlink_to(elsewhere, target_is_directory=True)
        for named in (self.workdir / locate.CLAIMS_DIR / "..", link,
                      self.workdir / locate.CLAIMS_DIR / "not-a-claim-dir"):
            with self.subTest(named=str(named)):
                self.assertIsNone(locate.ours(self.workdir, named))
                (self.workdir / locate.PROGRESS_JSON).write_text(json.dumps(
                    {"schema": locate.PROGRESS_SCHEMA, "workdir": str(named),
                     "claim_id": "clm-x", "done": ["claim-preview", "claim"],
                     "seal": {"set_id": "x", "created": "y", "producer_commit": "z"}}),
                    encoding="utf-8")
                self.assertEqual(locate.progress_of(self.workdir), (None, None))
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertIn("claim", fake.calls)
        self.assertNotEqual(fake.workdirs[0], link)
        self.assertNotEqual(fake.workdirs[0].resolve(), elsewhere.resolve())

    # ---- the third review (N-B, N-C, N-D, N-F, N-G) -------------------------------------

    def test_a_run_that_stopped_before_any_task_fetches_the_index_again(self):
        self.round(FakeRunPackage(fail={"run": locate.RP_NOT_RUN}))
        self.assertNotIn("index", self.progress()["done"])
        again = FakeRunPackage()
        self.assertEqual(self.round(again).code, EX_OK)
        self.assertEqual(again.calls, ["interpreter", "renew", "index", "run-preview", "run",
                                       "seal", "results-preview", "results", "release"])

    def test_a_started_run_that_keeps_failing_is_never_released(self):
        # run_package.py exits 2 (not 4) once an earlier run paid for tasks
        for number in range(1, locate.GIVE_UP_AFTER + 3):
            fake = FakeRunPackage(fail={"run": 2})
            outcome = self.round(fake)
            self.assertEqual(outcome.code, EX_FAILED)
            self.assertIn("is started", outcome.summary)
            self.assertIn("never given up", outcome.summary)
            self.assertNotIn("give-up", fake.calls)
            self.assertEqual(self.progress()["started"], "run")
            self.assertEqual(self.progress()["failures"], {"run": number})

    def adopt(self, sealed: bool, receipt: str | None) -> FakeRunPackage:
        """A claim whose progress is lost after the seal (and perhaps the results)."""
        self.round(FakeRunPackage(fail={"release": locate.RP_RETRY}))
        progress = self.progress()
        held = Path(progress["workdir"])
        if sealed:
            (held / locate.SET_DIR).mkdir()
            (held / locate.SET_DIR / "SEAL.json").write_text(json.dumps(
                {"schema": "cf-locate-recordset/2", "set_id": "loc-7.20261201T000000Z",
                 "created": "2026-12-01T00:00:00Z", "skill_commit": "d" * 40}), encoding="utf-8")
        if receipt:
            kept = held / locate.SUBMISSIONS_DIR / progress["claim_id"]
            kept.mkdir(parents=True)
            (kept / ("sub-" + "2" * 64 + ".json")).write_text(json.dumps(
                {"submission": {"id": "sub-" + "2" * 64, "state": receipt}}), encoding="utf-8")
        (self.workdir / locate.PROGRESS_JSON).unlink()
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertEqual(set(fake.workdirs), {held})
        return fake

    def test_an_adopted_claim_keeps_its_sealed_set_and_its_receipt(self):
        fake = self.adopt(sealed=True, receipt="queued")
        self.assertEqual(fake.calls, ["interpreter", "renew", "release"])
        self.assertEqual(self.progress()["seal"], {"set_id": "loc-7.20261201T000000Z",
                                                   "created": "2026-12-01T00:00:00Z",
                                                   "producer_commit": "d" * 40})

    def test_an_adopted_claim_with_a_set_and_no_receipt_sends_that_set(self):
        for receipt in (None, "rejected"):
            with self.subTest(receipt=receipt):
                self.fresh_workdir()
                fake = self.adopt(sealed=True, receipt=receipt)
                self.assertEqual(fake.calls, ["interpreter", "renew", "results-preview",
                                              "results", "release"])
                self.assertEqual(self.progress()["seal"]["set_id"], "loc-7.20261201T000000Z")

    def fresh_workdir(self):
        """Start the next subtest from an empty locate_workdir."""
        import shutil
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_an_adopted_claim_with_no_set_seals_as_of_its_claim(self):
        self.round(FakeRunPackage(fail="seal"))
        held = Path(self.progress()["workdir"])
        claim = json.loads((held / locate.CLAIM_JSON).read_text())
        claim["claimed_at"] = 1_796_000_000_000
        (held / locate.CLAIM_JSON).write_text(json.dumps(claim), encoding="utf-8")
        (self.workdir / locate.PROGRESS_JSON).unlink()
        fake = FakeRunPackage(fail="seal")
        self.round(fake)
        self.assertEqual(fake.calls[:3], ["interpreter", "renew", "index"])
        seal = self.progress()["seal"]
        self.assertEqual(seal["created"], "2026-11-30T00:53:20Z")
        self.assertEqual(seal["set_id"], "loc-7.20261130T005320Z")
        # and the next adoption chooses the very same values
        (self.workdir / locate.PROGRESS_JSON).unlink()
        self.round(FakeRunPackage(fail="seal"))
        self.assertEqual(self.progress()["seal"], seal)

    def test_a_filesystem_that_cannot_lock_is_a_failure_that_says_so(self):
        import errno
        import fcntl
        fake = FakeRunPackage()
        with mock.patch.object(fcntl, "flock",
                               side_effect=OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))):
            outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("does not support file locks", outcome.summary)
        self.assertIn(os.strerror(errno.ENOLCK), outcome.summary)
        self.assertNotIn("another locate round", outcome.summary)
        self.assertEqual(fake.calls, [])
        with mock.patch.object(fcntl, "flock", side_effect=BlockingIOError(errno.EAGAIN, "held")):
            outcome = self.round(FakeRunPackage())
        self.assertEqual(outcome.code, EX_WAIT)
        self.assertIn("another locate round is running", outcome.summary)

    def test_a_renewal_that_succeeds_clears_its_failures(self):
        # renewals that fail now and then, never GIVE_UP_AFTER in a row, give nothing up
        self.round(FakeRunPackage(fail={"index": locate.RP_RETRY}))
        for _ in range(locate.GIVE_UP_AFTER + 1):
            failing = FakeRunPackage(fail={"renew": 2})
            self.assertEqual(self.round(failing).code, EX_FAILED)
            self.assertEqual(self.progress()["failures"].get("renew"), 1)
            self.assertNotIn("give-up", failing.calls)
            self.assertEqual(self.round(FakeRunPackage(fail={"index": locate.RP_RETRY})).code, EX_WAIT)
            self.assertNotIn("renew", self.progress()["failures"])

    def test_a_claim_that_reaches_its_end_while_waiting_gives_way_to_a_new_one(self):
        # N-G: the Worker answers a renewal past the lease (capped at expires_at) with
        # claim_expired, run_package.py records the end, and the unit claims another
        self.round(FakeRunPackage(fail={"results": locate.RP_RETRY}))
        held = Path(self.progress()["workdir"])
        claim = json.loads((held / locate.CLAIM_JSON).read_text())
        claim["lease_until"] = claim["expires_at"] = (time.time() - 1) * 1000
        (held / locate.CLAIM_JSON).write_text(json.dumps(claim), encoding="utf-8")
        fresh = FakeRunPackage()
        outcome = self.round(fresh)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertEqual(fresh.calls, ["interpreter", "renew"] + self.ALL[1:])
        self.assertEqual(json.loads((held / locate.CLAIM_JSON).read_text())["state"], "ended")
        self.assertNotEqual(fresh.workdirs[-1], held)

    def test_the_exit_codes_are_run_package_py_s(self):
        # the two copies of one contract: RP_RETRY/RP_NOT_RUN here, EXIT_RETRY/EXIT_NOT_RUN
        # in run_package.py, read from its --help as a caller would
        import re
        import subprocess
        repo = Path(__file__).resolve().parents[2]
        script = repo / locate.RUN_PACKAGE
        if not script.is_file():
            self.skipTest("not in a WikiLean checkout")
        shown = subprocess.run([sys.executable, str(script), "--help"], capture_output=True,
                               text=True, timeout=120, env=locate.child_environment(None))
        self.assertEqual(shown.returncode, 0, shown.stderr)
        retry = re.search(r"^\s+([0-9]+)\s+try again later", shown.stdout, re.M)
        not_run = re.search(r"^\s+([0-9]+)\s+--stage run stopped before any task ran",
                            shown.stdout, re.M)
        self.assertIsNotNone(retry, shown.stdout)
        self.assertIsNotNone(not_run, shown.stdout)
        self.assertEqual((int(retry.group(1)), int(not_run.group(1))),
                         (locate.RP_RETRY, locate.RP_NOT_RUN))

    # ---- the checkout (N5) and the children's environment (N7) ------------------------

    def fetch_head(self, days_old: float) -> None:
        path = Path(self.config.locate_checkout) / ".git" / "FETCH_HEAD"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        moment = time.time() - days_old * 86400
        os.utime(path, (moment, moment))

    def test_the_checkout_is_fetched_and_checked_before_claiming(self):
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertIn(["fetch", "--quiet", "origin", "main"], fake.git)
        self.assertIn(["merge-base", "--is-ancestor", FakeRunPackage.COMMIT, "origin/main"], fake.git)

    def test_a_head_not_on_origin_main_claims_nothing(self):
        fake = FakeRunPackage(contains=False)
        outcome = self.round(fake)
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("not on its origin/main", outcome.summary)
        self.assertEqual(fake.calls, ["interpreter"])

    def test_a_failed_fetch_goes_on_with_a_recent_origin_main_and_stops_with_a_stale_one(self):
        printed = []
        with mock.patch.object(locate.subprocess, "run",
                               side_effect=FakeRunPackage(fetch=128, moved_days=1)):
            outcome = locate.run_locate(self.config, Options(enable_locate=True), log=printed.append)
        self.assertEqual(outcome.code, EX_OK, outcome.summary)
        self.assertTrue(any("git fetch origin main failed" in line for line in printed))
        # N-E: origin/main's own age, not FETCH_HEAD's, which a fetch of anything rewrites
        self.fetch_head(days_old=0)
        for moved, tip, recent in ((locate.STALE_AFTER_DAYS + 3, 0.1, False),
                                   (None, 1, True),
                                   (None, locate.STALE_AFTER_DAYS + 3, False),
                                   (None, None, False)):
            with self.subTest(moved=moved, tip=tip):
                (self.workdir / locate.PROGRESS_JSON).unlink(missing_ok=True)
                fake = FakeRunPackage(fetch=128, moved_days=moved, tip_days=tip)
                outcome = self.round(fake)
                if recent:
                    self.assertEqual(outcome.code, EX_OK, outcome.summary)
                    continue
                self.assertEqual(outcome.code, EX_FAILED)
                self.assertIn("last updated", outcome.summary)
                self.assertEqual(fake.calls, ["interpreter"])
                self.assertTrue(any(c[:2] == ["reflog", "-1"] and c[-1] == "refs/remotes/origin/main"
                                    for c in fake.git))

    def test_git_never_prompts_for_a_password_or_a_passphrase(self):
        fake = FakeRunPackage()
        with mock.patch.dict(os.environ, {"GIT_SSH_COMMAND": "ssh -i ~/.ssh/other"}):
            self.assertEqual(self.round(fake).code, EX_OK)
            self.assertEqual(locate.child_environment(None)["GIT_SSH_COMMAND"], "ssh -i ~/.ssh/other")
        self.assertTrue(fake.git_environments)
        for environment in fake.git_environments:
            self.assertEqual(environment["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(environment["GIT_SSH_COMMAND"], "ssh -i ~/.ssh/other -o BatchMode=yes")
        fake = FakeRunPackage()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GIT_SSH_COMMAND", None)
            with mock.patch.object(locate.subprocess, "run", side_effect=fake):
                locate._git(self.config.locate_checkout, "rev-parse", "HEAD")
        self.assertEqual(fake.git_environments[-1]["GIT_SSH_COMMAND"], "ssh -o BatchMode=yes")

    def test_a_resumed_round_does_not_fetch(self):
        self.round(FakeRunPackage(fail="seal"))
        fake = FakeRunPackage()
        self.assertEqual(self.round(fake).code, EX_OK)
        self.assertFalse(any(command[0] == "fetch" for command in fake.git))

    def test_the_interpreter_check_and_git_get_no_token(self):
        fake = FakeRunPackage()
        with mock.patch.dict(os.environ, {secrets.ENV_TOKEN: "wla_" + "Z" * 43}):
            self.assertEqual(self.round(fake).code, EX_OK)
        self.assertTrue(fake.other_environments)
        for environment in fake.other_environments:
            self.assertIsNotNone(environment)
            self.assertNotIn(secrets.ENV_TOKEN, environment)
        # the run_package.py steps, and only they, are given a token
        for environment in fake.environments:
            self.assertIn(secrets.ENV_TOKEN, environment)

    def test_renew_is_named_by_its_argv(self):
        step = locate.renew_step(self.config, "/tmp/wd/claims/x", "loc-7")
        self.assertEqual(step.argv[-5:], ["--stage", "claim", "--execute", "--package", "loc-7"])
        claim = next(s for s in locate.steps(self.config) if s.key == "claim")
        self.assertNotIn("--package", claim.argv)


class ReadOnlyCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.site_server = fakes.FakeWikiLean()
        self.addCleanup(self.site_server.close)
        overrides = fakes.private_home(self.directory)
        overrides[model.CLAUDE_CMD_ENV] = fakes.write_fake_claude(self.directory)
        overrides["WIKILEAN_BASE_URL"] = self.site_server.base_url
        self.env = mock.patch.dict(os.environ, overrides, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop(secrets.ENV_TOKEN, None)
        secrets.store_token(TOKEN, prefer="file")

    def run_cli(self, argv: list[str]) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err), \
                mock.patch.object(secrets, "_security", return_value=None):
            code = main(argv)
        return code, out.getvalue() + err.getvalue()

    def test_status_json_is_a_read_only_survey_without_the_token(self):
        code, out = self.run_cli(["status", "--json"])
        self.assertEqual(code, 0, out)
        found = json.loads(out)
        self.assertTrue(found["reachable"])
        self.assertEqual(found["role"], "agent")
        self.assertEqual(found["work"]["not_formalized"], 2)
        self.assertEqual(found["writes_per_minute"], 30)
        self.assertNotIn(TOKEN, out)
        self.assertEqual(self.site_server.writes, [])

    def test_the_dashboard_snapshot_writes_nothing_and_shows_no_token(self):
        code, out = self.run_cli([])
        self.assertEqual(code, 0, out)
        self.assertIn("WikiLean contributor", out)
        self.assertIn("Fixture (agent)", out)
        self.assertNotIn(TOKEN, out)
        self.assertEqual(self.site_server.writes, [])

    def claude_is_logged_in(self) -> None:
        """Claude Code's credentials file, under the test's own HOME. doctor
        only looks for it; nothing reads or writes a credential."""
        credentials = Path(os.environ["HOME"]) / ".claude" / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text("{}", encoding="utf-8")

    def test_doctor_spends_nothing_and_checks_the_sandbox(self):
        self.claude_is_logged_in()
        code, out = self.run_cli(["doctor", "--json"])
        checks = {check["name"]: check for check in json.loads(out)}
        self.assertTrue(checks["site reachable"]["ok"], out)
        self.assertTrue(checks["token accepted"]["ok"], out)
        self.assertTrue(checks["agent token stored"]["ok"])
        self.assertTrue(checks["the model sandbox"]["ok"], out)
        self.assertNotIn(TOKEN, out)
        self.assertEqual(self.site_server.writes, [])
        # Everything that matters passed, so the exit code says so — and the
        # locate unit, which has NOT been set up, must not change that: it is
        # the one check marked non-fatal.
        self.assertFalse(checks["locate unit"]["ok"])
        self.assertFalse(checks["locate unit"]["fatal"])
        self.assertEqual(code, 0, out)

    def test_doctor_names_a_token_that_is_not_an_agent(self):
        self.claude_is_logged_in()
        self.site_server.role = "user"
        code, out = self.run_cli(["doctor", "--json"])
        checks = {check["name"]: check for check in json.loads(out)}
        self.assertFalse(checks["token accepted"]["ok"])
        self.assertIn("/agents", checks["token accepted"]["note"])
        # And a failed fatal check is what the exit code is for.
        self.assertEqual(code, 1, out)

    def test_the_doctor_report_agrees_with_the_json_exit_code(self):
        from wikilean.doctor import Check, report

        printed: list[str] = []
        self.assertEqual(report([Check("a", True), Check("b", False, fatal=False)], log=printed.append), 0)
        self.assertEqual(report([Check("a", True), Check("b", False)], log=printed.append), 1)
        self.assertIn("1 check(s) failed", "\n".join(printed))

    def test_work_warns_that_the_web_is_on_and_no_web_silences_it(self):
        from wikilean.cli import WEB_NOTICE

        code, out = self.run_cli(["work", "--dry-run"])
        self.assertIn(WEB_NOTICE, out)
        self.assertIn("--no-web", WEB_NOTICE)
        code, out = self.run_cli(["work", "--dry-run", "--no-web"])
        self.assertNotIn(WEB_NOTICE, out)

    def test_a_config_this_cannot_read_turns_the_web_off_and_says_so(self):
        from wikilean.config import config_path, config_problem

        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        for written in ('{"web": false,}', '[]', '{"web": "false"}'):
            with self.subTest(written=written):
                path.write_text(written, encoding="utf-8")
                self.assertFalse(Config.load().web)
                self.assertIn("web is off", config_problem())
                code, out = self.run_cli(["doctor", "--json"])
                checks = {check["name"]: check for check in json.loads(out)}
                self.assertFalse(checks["config.json"]["ok"])
                self.assertFalse(checks["config.json"]["fatal"])
                self.assertTrue(checks["web tools"]["note"].startswith("off"))
        path.unlink()
        self.assertTrue(Config.load().web)
        self.assertIsNone(config_problem())

    def test_work_without_a_token_refuses_before_any_request(self):
        secrets.delete_token()
        code, out = self.run_cli(["work"])
        self.assertEqual(code, 2)
        self.assertEqual(self.site_server.calls, [])


class PrivateHomeTest(unittest.TestCase):
    """fakes.private_home must decide the whole environment doctor reads.

    `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_OAUTH_TOKEN` are Claude Code's own
    overrides, so they are set on exactly the machines this CLI is for — and
    doctor.py consults both BEFORE it looks under HOME. A test that let either
    through would be answered by the host rather than by itself: green where
    nothing is set, red (or vacuously green) where something is.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        hostile = self.directory / "hostile"      # a config dir with no credentials in it
        hostile.mkdir()
        # The host, as unhelpful as it is allowed to be.
        self.host = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(hostile),
                                                 "CLAUDE_CODE_OAUTH_TOKEN": "ambient"}, clear=False)
        self.host.start()
        self.addCleanup(self.host.stop)
        self.env = mock.patch.dict(os.environ, fakes.private_home(self.directory), clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_the_host_s_claude_code_environment_does_not_reach_doctor(self):
        from wikilean import doctor

        config = doctor.claude_config_dir()
        self.assertEqual(config, Path(os.environ["HOME"]) / ".claude")
        credentials = config / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text("{}", encoding="utf-8")
        ok, note = doctor.claude_logged_in()
        self.assertTrue(ok)
        # The test's own file is the reason, not the ambient OAuth token: that
        # one would make the answer True without the file existing at all.
        self.assertEqual(note, str(credentials))


if __name__ == "__main__":
    unittest.main()
