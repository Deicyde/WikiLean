#!/usr/bin/env python3
"""The locate unit's two opt-ins and its wiring, and the read-only commands."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fakes
from wikilean import locate, model, secrets
from wikilean.cli import main
from wikilean.config import Config
from wikilean.work import EX_FAILED, EX_NOTHING, EX_OK, Options

TOKEN = "wla_" + "E" * 43


class LocateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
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
                   "ANTHROPIC_BASE_URL": "https://elsewhere.invalid"}
        with mock.patch.dict(os.environ, ambient):
            environment = locate.child_environment(TOKEN)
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
    """run_package.py --claims as the unit sees it: exit codes and the claim it records."""

    COMMIT = "c" * 40

    def __init__(self, *, free: bool = True, fail: str | None = None, ended: bool = False,
                 interpreter: str = ""):
        self.free, self.fail, self.ended, self.interpreter = free, fail, ended, interpreter
        self.calls: list[str] = []
        self.environments: list[dict] = []
        self.workdirs: list[Path] = []

    def __call__(self, argv, env=None, cwd=None, capture_output=False, text=False):
        if argv[0] == "git":
            return mock.Mock(returncode=0, stdout=self.COMMIT + "\n")
        if argv[1] == "-I":
            self.calls.append("interpreter")
            return mock.Mock(returncode=0, stdout=self.interpreter + "\n", stderr="")
        assert "--claims" in argv, argv
        stage = argv[argv.index("--stage") + 1]
        self.workdir = Path(argv[argv.index("--workdir") + 1])
        self.workdirs.append(self.workdir)
        claim = locate._read(self.workdir / locate.CLAIM_JSON)
        held = bool(claim and claim.get("state") == "live")
        key = stage + ("" if "--execute" in argv else "-preview")
        key = {"index": "index", "seal": "seal", "release": "release"}.get(stage, key)
        if key == "claim" and held and self.calls == ["interpreter"]:
            key = "renew"       # a round that opens with claim --execute resumes a held claim
        if key == "release" and "gave_up" in argv:
            key = "give-up"
        self.calls.append(key)
        self.environments.append(env)
        if key == "renew" and self.ended:
            claim["state"] = "ended"
            (self.workdir / locate.CLAIM_JSON).write_text(json.dumps(claim), encoding="utf-8")
            return mock.Mock(returncode=2)
        if key == self.fail:
            return mock.Mock(returncode=1)
        if key == "claim" and self.free:
            self.workdir.mkdir(parents=True, exist_ok=True)
            if not held:
                (self.workdir / locate.CLAIM_JSON).write_text(json.dumps(
                    {"schema": locate.CLAIM_SCHEMA, "claim_id": f"clm-{len(self.calls)}",
                     "run_id": "loc-7", "state": "live"}), encoding="utf-8")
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
        self.assertEqual(self.round(FakeRunPackage(fail="release")).code, EX_FAILED)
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
        for number in range(1, locate.GIVE_UP_AFTER):
            outcome = self.round(FakeRunPackage(fail="seal"))
            self.assertIn(f"({number} of {locate.GIVE_UP_AFTER})", outcome.summary)
        last = FakeRunPackage(fail="seal")
        outcome = self.round(last)
        self.assertEqual(outcome.code, EX_FAILED)
        self.assertIn("released as gave_up", outcome.summary)
        self.assertEqual(last.calls[-2:], ["seal", "give-up"])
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
