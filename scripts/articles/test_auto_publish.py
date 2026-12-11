#!/usr/bin/env python3
"""auto_publish.py: accepted statement sets published to the live store, one a pass, and undone.

Offline. The bucket is test_upload_store.FakeS3 (SigV4 checked on every request), here also
honouring If-Match and If-None-Match on PUT as R2 does; the site is
test_collect_statement_sets.FakeSite (the claims API, the package route, the accepted body). The
set is the one test_extract.py's stub worker cuts and seals from its extraction package ext-t-1;
the live store is a build of the pipeline's synthetic cut, split into two sets, under that
package's universe.

Run: python3 scripts/articles/test_auto_publish.py
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts" / "pipeline" / "contribute"))

import add_to_store  # noqa: E402
import auto_publish as ap  # noqa: E402
import build_store as bs  # noqa: E402
import contrib_transport  # noqa: E402
import submission_transport as transport  # noqa: E402
import test_add_to_store  # noqa: E402 — its helpers; its tests run on their own
import test_collect_statement_sets as collect_tests  # noqa: E402
import test_upload_store as s3_tests  # noqa: E402
import upload_store  # noqa: E402

PREFIX = ap.PREFIX
CURRENT, MANIFEST = ap.CURRENT_KEY, ap.MANIFEST_KEY
TOKEN = "test-pipeline-token-not-real-0123456789"
STATEMENTSET = test_add_to_store.STATEMENTSET


class ConditionalS3(s3_tests.FakeS3):
    """FakeS3 that evaluates If-Match and If-None-Match on PUT with the write, as R2 does."""

    def __init__(self):
        super().__init__(bucket=s3_tests.BUCKET)
        self.fail_after: int | None = None   # writes (PUT and DELETE) to let through, then fail
        self.store_writes = 0
        self.before_put: dict[str, object] = {}  # key -> called just before a PUT of it is judged

    def handle(self, request):
        if request.command in ("PUT", "DELETE"):
            if self.fail_after is not None and self.store_writes >= self.fail_after:
                length = int(request.headers.get("Content-Length") or 0)
                if length:
                    request.rfile.read(length)
                with self.lock:
                    self.log.append((request.command, "!failed"))
                return self.reply(request, 500, s3_tests.error_xml("InternalError", "injected crash"))
            self.store_writes += 1
        return super().handle(request)

    def put(self, request, key, body):
        callback = self.before_put.pop(key, None)
        if callback is not None:
            callback()
        with self.lock:
            exists = key in self.objects
            etag = self.etags.get(key)
        none_match = request.headers.get("If-None-Match")
        match = request.headers.get("If-Match")
        if (none_match == "*" and exists) or (match is not None and (not exists or match.strip('"') != etag)):
            return self.reply(request, 412, s3_tests.error_xml("PreconditionFailed", "precondition failed"))
        return super().put(request, key, body)

    def writes(self) -> list[tuple[str, str]]:
        return [(m, k) for m, k in self.log if m in ("PUT", "DELETE")]


class Fixture:
    """Made once: the sealed set of ext-t-1 and ext-t-2 (the same cut, named for each), their
    envelopes, the package universe, and the live store."""

    def __init__(self):
        import test_extract as fixtures  # noqa: PLC0415

        self.tmp = Path(tempfile.mkdtemp(prefix="wikilean-autopub-test-"))
        case = fixtures.SealTests("test_a_cut_seals_whole_and_passes_the_intake_check_here")
        case.setUp()
        try:
            case.cut()
            code, out, err = case.seal()
            assert code == 0, out + err
            self.set_dir = self.tmp / "set"
            shutil.copytree(case.workdir / "set", self.set_dir)
            self.envelope = case.path.read_bytes()
            self.envelope2 = case.envelope("ext-t-2").read_bytes()
            self.universe = case.universe.read_bytes()
        finally:
            case.doCleanups()
        self.files = {p.relative_to(self.set_dir).as_posix(): p.read_bytes()
                      for p in sorted(self.set_dir.rglob("*")) if p.is_file()}
        self.files2 = dict(self.files)
        seal = json.loads(self.files["SEAL.json"])
        seal["campaign"], seal["set_id"] = "run:ext-t-2", "ext-t-2." + seal["set_id"].split(".", 1)[1]
        self.files2["SEAL.json"] = bs.canonical(seal)
        (self.tmp / "universe.json").write_bytes(self.universe)
        a = test_add_to_store.one_article_of(STATEMENTSET, "enwiki-1005-3006", self.tmp / "a")
        b = test_add_to_store.one_article_of(STATEMENTSET, "enwiki-1007-3008", self.tmp / "b")
        seal_b = json.loads((b / "SEAL.json").read_text())
        seal_b["set_id"] = seal_b["set_id"].replace("-one", "-two")
        (b / "SEAL.json").write_bytes(bs.canonical(seal_b))
        self.base = bs.build([], campaign="autopub-fixture", built_at="2026-12-01T00:00:00Z",
                             statement_sets=[a, b], tagging_universe=self.tmp / "universe.json")
        self.expected = add_to_store.add(add_to_store.Base(self.base.get), [self.set_dir])

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


FIX: Fixture | None = None


def setUpModule():
    global FIX
    FIX = Fixture()


def tearDownModule():
    if FIX is not None:
        FIX.close()


class PassCase(unittest.TestCase):
    def setUp(self):
        self.s3 = ConditionalS3()
        self.addCleanup(self.s3.close)
        for key, data in FIX.base.items():
            self.s3.put_object(key, data)
        self.site = collect_tests.FakeSite()
        self.site_calls: list[str] = []
        real_call = self.site.call

        def call(base, path, token, payload=None):
            self.site_calls.append(path)
            assert payload is None, "the publisher never writes to the site"
            return real_call(base, path, token, payload)
        for patcher in (patch.object(contrib_transport, "call", call),
                        patch.object(contrib_transport, "download", self.site.download),
                        patch.object(transport, "request", self.site.request)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.env = {ap.SWITCH_VAR: "on", ap.TOKEN_VAR: TOKEN, ap.BASE_URL_VAR: "https://wikilean.example",
                    ap.BUCKET_VAR: s3_tests.BUCKET,
                    s3_tests.ACCESS_VAR: s3_tests.ACCESS_KEY_ID, s3_tests.SECRET_VAR: s3_tests.SECRET_ACCESS_KEY}
        self.outputs: list[str] = []

    def tearDown(self):
        for text in self.outputs:
            for secret in (TOKEN, s3_tests.ACCESS_KEY_ID, s3_tests.SECRET_ACCESS_KEY):
                self.assertNotIn(secret, text)
        self.assertEqual(self.s3.refusals, [])

    # -- helpers --------------------------------------------------------------------------------

    def done(self, run="ext-t-1", files=None, envelope=None, campaign=None, state="accepted", claim_state="completed"):
        self.site.package(run, envelope or (FIX.envelope if run == "ext-t-1" else FIX.envelope2))
        body = collect_tests.body_of(files or (FIX.files if run == "ext-t-1" else FIX.files2))
        self.site.claim(run, state=claim_state, receipts=[self.site.receipt(body, campaign or f"run:{run}", state=state)])

    def enroll(self, *runs, wave="w1"):
        self.s3.put_object(f"{ap.RUNS_PREFIX}{wave}.json", ap.enrollment(wave, list(runs)))

    def invoke(self, *argv, env=None, clock=None) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        if clock is not None:
            with patch.object(ap, "Clock", clock):
                code = ap.main(list(argv), environ=self.env if env is None else env, stdout=out, stderr=err,
                               sleep=lambda _s: None)
        else:
            code = ap.main(list(argv), environ=self.env if env is None else env, stdout=out, stderr=err,
                           sleep=lambda _s: None)
        text = out.getvalue() + err.getvalue()
        self.outputs.append(text)
        return code, text

    def pass_(self, **kwargs) -> tuple[int, str]:
        return self.invoke("pass", "--endpoint", self.s3.endpoint, **kwargs)

    def tool(self, *argv, env=None) -> tuple[int, str]:
        return self.invoke(argv[0], "--bucket", s3_tests.BUCKET, "--endpoint", self.s3.endpoint, *argv[1:], env=env)

    def store(self) -> dict[str, bytes]:
        return self.s3.under_prefix()

    def state(self) -> dict:
        return json.loads(self.s3.objects[ap.STATE_KEY])

    def published_tree(self) -> dict[str, bytes]:
        return FIX.expected.tree(add_to_store.Base(FIX.base.get))


class SwitchTests(PassCase):
    def test_off_reads_and_writes_nothing(self):
        self.done()
        self.enroll("ext-t-1")
        for value in (None, "", "off", "On", "yes", "on "):
            env = dict(self.env)
            if value is None:
                del env[ap.SWITCH_VAR]
            else:
                env[ap.SWITCH_VAR] = value
            self.s3.log.clear()
            code, text = self.pass_(env=env)
            self.assertEqual((code, self.s3.log, self.site_calls), (0, [], []), value)
            self.assertEqual(len(text.strip().splitlines()), 1)
            self.assertIn("off", text)

    def test_a_missing_credential_is_misconfigured_and_touches_nothing(self):
        for name in (ap.TOKEN_VAR, s3_tests.ACCESS_VAR, s3_tests.SECRET_VAR, ap.BASE_URL_VAR):
            env = {k: v for k, v in self.env.items() if k != name}
            self.s3.log.clear()
            code, text = self.pass_(env=env)
            self.assertEqual((code, self.s3.log, self.site_calls), (78, [], []), name)
            self.assertIn(name, text)
            self.assertEqual(len(text.strip().splitlines()), 1)
        env = {k: v for k, v in self.env.items()}
        code, text = self.invoke("pass", env=env)  # no endpoint, so the account id is needed
        self.assertEqual(code, 78)
        self.assertIn(ap.ACCOUNT_VAR, text)


class PublishTests(PassCase):
    def test_a_done_set_is_published_journaled_and_a_second_pass_publishes_nothing(self):
        self.done()
        self.enroll("ext-t-1")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"outcome": "published"', text)
        self.assertEqual(self.store(), self.published_tree())
        # current.json was the last write to the store
        store_writes = [k for m, k in self.s3.writes() if k.startswith(PREFIX)]
        self.assertEqual(store_writes[-1], CURRENT)
        state = self.state()
        self.assertEqual(state["runs"]["ext-t-1"]["state"], "published")
        self.assertEqual([v["kind"] for v in state["versions"]], ["base", "add"])
        # the journal: the base's pair, what version 1 replaced and wrote, the set, its skim
        v1 = json.loads(self.s3.objects[ap.VERSIONS_PREFIX + "1/version.json"])
        for key, sha in v1["replaced"].items():
            self.assertEqual(hashlib.sha256(self.s3.objects[f"{ap.VERSIONS_PREFIX}1/replaced/{key}"]).hexdigest(), sha)
            self.assertEqual(FIX.base[key], self.s3.objects[f"{ap.VERSIONS_PREFIX}1/replaced/{key}"])
        self.assertIn(CURRENT, v1["replaced"])
        self.assertIn(MANIFEST, v1["replaced"])
        self.assertEqual(set(v1["replaced"]), set(FIX.expected.changed))
        for rel, data in FIX.files.items():
            self.assertEqual(self.s3.objects[f"{ap.VERSIONS_PREFIX}1/set/{rel}"], data)
        self.assertEqual(json.loads(self.s3.objects[f"{ap.VERSIONS_PREFIX}1/set/universe.json"]), json.loads(FIX.universe))
        skim = self.s3.objects[f"{ap.VERSIONS_PREFIX}1/skim.md"].decode()
        self.assertTrue(skim.startswith("# Statements to skim before the store build"))
        self.assertIn("## ext-t-1", skim)
        self.assertEqual(self.s3.objects[f"{ap.VERSIONS_PREFIX}0/written/{CURRENT}"], FIX.base[CURRENT])
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        # idempotence
        before = len(self.s3.writes())
        calls = len(self.site_calls)
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"outcome": "idle"', text)
        self.assertEqual(len(self.s3.writes()), before)
        self.assertEqual(len(self.site_calls), calls, "a published run is not asked about again")

    def test_a_run_not_done_waits_and_the_store_is_untouched(self):
        self.site.package("ext-t-1", FIX.envelope, state="open")
        self.enroll("ext-t-1")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"outcome": "idle"', text)
        self.assertEqual(self.store(), FIX.base)
        self.assertNotIn("ext-t-1", self.state()["runs"])

    def test_an_unenrolled_run_is_never_asked_about(self):
        self.done()
        code, text = self.pass_()
        self.assertEqual((code, self.site_calls), (0, []))
        self.assertEqual(self.store(), FIX.base)

    def test_at_most_one_set_a_pass(self):
        self.done("ext-t-1")
        self.done("ext-t-2")
        self.enroll("ext-t-1", "ext-t-2")
        self.pass_()
        state = self.state()
        self.assertEqual(sorted(state["runs"]), ["ext-t-1"])
        self.assertEqual(self.store(), self.published_tree())
        code, text = self.pass_()
        # the same articles: the second set is a conflict for the maintainer, never published
        self.assertEqual(self.state()["runs"]["ext-t-2"]["state"], "conflict")
        self.assertEqual(self.store(), self.published_tree())

    def test_the_time_budget_stops_a_pass_before_it_writes(self):
        self.done()
        self.enroll("ext-t-1")
        ticks = iter([0.0] + [1000.0] * 100)

        class Late(ap.Clock):
            def __init__(self, budget, monotonic=None):
                super().__init__(budget, lambda: next(ticks))
        code, text = self.pass_(clock=Late)
        self.assertEqual(code, 3, text)
        self.assertIn("time budget", text)
        self.assertEqual(self.store(), FIX.base)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)


class RefusalTests(PassCase):
    def assertSettled(self, word: str, fragment: str):
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        entry = self.state()["runs"]["ext-t-1"]
        self.assertEqual(entry["state"], word, entry)
        self.assertIn(fragment, entry["reason"])
        self.assertEqual(self.store(), FIX.base)

    def test_a_set_verify_statements_refuses_now(self):
        rows = [json.loads(line) for line in FIX.files[next(p for p in FIX.files if p.startswith("statements/"))].splitlines()]
        path = next(p for p in FIX.files if p.startswith("statements/"))
        rows[0]["statement"] = "Sprockets turn widgets; see https://spam.example/x."
        files = dict(FIX.files)
        files[path] = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                              for r in rows).encode()
        seal = json.loads(files["SEAL.json"])
        seal["files"][path] = hashlib.sha256(files[path]).hexdigest()
        files["SEAL.json"] = bs.canonical(seal)
        self.done(files=files)
        self.enroll("ext-t-1")
        self.assertSettled("refused", "refuses it again: content")

    def test_a_set_on_no_claim_released_done_or_rejected(self):
        self.done(claim_state="released")
        self.enroll("ext-t-1")
        self.assertSettled("refused", "no claim was released done")

    def test_a_set_accepted_for_another_package(self):
        self.done(campaign="run:ext-t-9")
        self.enroll("ext-t-1")
        self.assertSettled("refused", "accepted for another campaign")

    def test_bytes_that_are_not_the_receipts(self):
        self.site.package("ext-t-1", FIX.envelope)
        body = collect_tests.body_of(FIX.files)
        self.site.claim("ext-t-1", receipts=[self.site.receipt(body, "run:ext-t-1", body_sha256="0" * 64)])
        self.enroll("ext-t-1")
        self.assertSettled("refused", "not the sha256")

    def test_a_package_of_another_universe(self):
        for key in list(self.s3.objects):
            del self.s3.objects[key]
        for key, data in bs.build([test_add_to_store.RECORDSET], statement_sets=[], campaign=None).items():
            self.s3.put_object(key, data)
        current = json.loads(self.s3.objects[CURRENT])
        current["campaign"] = "fixture-store"   # a combined build's id, so only the universe differs
        self.s3.put_object(CURRENT, bs.canonical(current))
        manifest = json.loads(self.s3.objects[MANIFEST])
        manifest["files"][CURRENT] = {"bytes": len(self.s3.objects[CURRENT]),
                                      "sha256": hashlib.sha256(self.s3.objects[CURRENT]).hexdigest()}
        self.s3.put_object(MANIFEST, bs.canonical(manifest))
        before = self.store()
        self.done()
        self.enroll("ext-t-1")
        code, text = self.pass_()
        entry = self.state()["runs"]["ext-t-1"]
        self.assertEqual(entry["state"], "refused")
        self.assertIn("names universe", entry["reason"])
        self.assertEqual(self.store(), before)

    def test_an_article_already_in_the_store_is_a_conflict(self):
        for key, data in self.published_tree().items():
            self.s3.put_object(key, data)
        self.done("ext-t-2")
        self.enroll("ext-t-2")
        before = self.store()
        code, text = self.pass_()
        entry = self.state()["runs"]["ext-t-2"]
        self.assertEqual(entry["state"], "conflict")
        self.assertIn("never replaced", entry["reason"])
        self.assertEqual(self.store(), before)
        # forget lets a pass look again (the maintainer's call)
        code, text = self.tool("forget", "--run", "ext-t-2", "--execute")
        self.assertEqual(code, 0, text)
        self.assertNotIn("ext-t-2", self.state()["runs"])


class CrashTests(PassCase):
    """A failure after each write: the old current.json stays live until the publish is whole,
    and the next passes leave exactly the published store, with no orphan and no intent."""

    def count_writes(self) -> int:
        self.done()
        self.enroll("ext-t-1")
        start = self.s3.store_writes
        self.pass_()
        return self.s3.store_writes - start

    def test_a_crash_after_each_write(self):
        total = self.count_writes()
        self.assertGreater(total, 10)
        for k in range(total):
            with self.subTest(after=k):
                s3 = ConditionalS3()
                try:
                    for key, data in FIX.base.items():
                        s3.put_object(key, data)
                    s3.put_object(f"{ap.RUNS_PREFIX}w1.json", ap.enrollment("w1", ["ext-t-1"]))
                    self.s3, keep = s3, self.s3
                    s3.fail_after = k
                    code, text = self.pass_()
                    self.assertNotEqual(code, 0, text)
                    live = s3.objects[CURRENT]
                    self.assertIn(live, (FIX.base[CURRENT], self.published_tree()[CURRENT]))
                    if live == FIX.base[CURRENT]:
                        # what the Worker reads by current.json is still the base's
                        current = json.loads(live)
                        for shard in current["index"]["shards"]:
                            self.assertIn(f"{PREFIX}index/{shard}.json", s3.objects)
                    s3.fail_after = None
                    for _ in range(4):
                        code, text = self.pass_()
                        self.assertEqual(code, 0, text)
                    self.assertEqual(s3.under_prefix(), self.published_tree())
                    self.assertNotIn(ap.PENDING_KEY, s3.objects)
                    self.assertEqual(json.loads(s3.objects[ap.STATE_KEY])["runs"]["ext-t-1"]["state"], "published")
                finally:
                    self.s3 = keep
                    s3.close()

    def test_an_undone_publish_leaves_the_base_byte_for_byte(self):
        total = self.count_writes()
        s3 = ConditionalS3()
        self.addCleanup(s3.close)
        for key, data in FIX.base.items():
            s3.put_object(key, data)
        s3.put_object(f"{ap.RUNS_PREFIX}w1.json", ap.enrollment("w1", ["ext-t-1"]))
        self.s3 = s3
        s3.fail_after = total - 4   # within the store writes, before current.json
        self.pass_()
        self.assertIn(ap.PENDING_KEY, s3.objects)
        self.assertNotEqual(s3.under_prefix(), FIX.base)
        s3.fail_after = None
        code, text = self.pass_()
        self.assertIn('"how": "undone"', text)
        self.assertEqual(s3.under_prefix(), FIX.base)


class ConcurrentWriterTests(PassCase):
    def test_current_json_changed_by_another_writer_is_never_overwritten(self):
        self.done()
        self.enroll("ext-t-1")
        theirs = FIX.base[CURRENT].replace(b'"autopub-fixture"', b'"someone-else"')
        first_new = next(k for k in sorted(FIX.expected.new, key=upload_store.upload_rank))
        self.s3.on_put[first_new] = lambda: self.s3.put_object(CURRENT, theirs)
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertEqual(self.s3.objects[CURRENT], theirs)
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("another writer published", text)
        self.assertEqual(self.s3.objects[CURRENT], theirs)

    def test_current_json_changed_just_before_the_last_write_is_never_overwritten(self):
        """After the check that nothing moved, before current.json: only the conditional write
        itself can see it, and it does."""
        self.done()
        self.enroll("ext-t-1")
        theirs = FIX.base[CURRENT].replace(b'"autopub-fixture"', b'"someone-else"')
        self.s3.before_put[CURRENT] = lambda: self.s3.put_object(CURRENT, theirs)
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertEqual(self.s3.objects[CURRENT], theirs)

    def test_a_shard_rewritten_under_the_publish_stops_it(self):
        self.done()
        self.enroll("ext-t-1")
        shard = MANIFEST   # an object the publish replaces
        first_new = next(k for k in sorted(FIX.expected.new, key=upload_store.upload_rank))
        self.s3.on_put[first_new] = lambda: self.s3.put_object(shard, b'{"theirs":true}\n')
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertEqual(self.s3.objects[CURRENT], FIX.base[CURRENT])
        self.assertEqual(self.s3.objects[shard], b'{"theirs":true}\n')

    def test_a_second_publisher_is_held_off_by_the_intent(self):
        self.done()
        self.enroll("ext-t-1")
        self.s3.put_object(ap.PENDING_KEY, b"{}")
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertEqual(self.store(), FIX.base)


class BaseCheckTests(PassCase):
    def test_a_base_object_changed_under_its_manifest_is_refused_before_any_write(self):
        """An object the add itself never reads (an article of the base), changed in the bucket
        with its manifest entry left alone: the read-back of every base object refuses it."""
        self.done()
        self.enroll("ext-t-1")
        key = PREFIX + "articles/1005.json"
        data = self.s3.objects[key]
        self.s3.put_object(key, data.replace(b'"mid"', b'"low"', 1))
        self.assertEqual(len(self.s3.objects[key]), len(data))
        before = self.store()
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("not its manifest", text)
        self.assertEqual(self.store(), before)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)


class ToolTests(PassCase):
    def published(self):
        self.done()
        self.enroll("ext-t-1")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)

    def test_plan_writes_nothing_and_says_what_it_would_publish(self):
        self.done()
        self.enroll("ext-t-1")
        self.s3.log.clear()
        code, text = self.tool("plan", env={**self.env})
        self.assertEqual(code, 0, text)
        self.assertIn("would_publish", text)
        self.assertEqual(self.s3.writes(), [])

    def test_status_names_each_run_and_the_live_version(self):
        self.published()
        self.enroll("ext-t-1", "ext-t-2")
        code, text = self.tool("status")
        self.assertEqual(code, 0, text)
        self.assertIn("ext-t-1          published", text)
        self.assertIn("ext-t-2          pending", text)
        self.assertIn("the live store is that version", text)

    def test_rollback_to_the_base_then_forward_again(self):
        self.published()
        code, text = self.tool("rollback", "--to", "0")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.published_tree(), "a dry run writes nothing")
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), FIX.base)
        journal = [k for k in self.s3.objects if k.startswith(ap.JOURNAL)]
        self.assertTrue(any(k.startswith(ap.VERSIONS_PREFIX + "1/") for k in journal), "the journal is kept")
        code, text = self.tool("rollback", "--to", "1", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.published_tree())

    def test_drop_removes_the_one_set_and_prints_the_reopen_command(self):
        self.published()
        code, text = self.tool("drop", "--run", "ext-t-1", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), FIX.base)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "dropped")
        self.assertIn("/api/packages/ext-t-1/state", text)
        self.assertIn("-H @-", text)
        code, text = self.pass_()
        self.assertEqual(self.store(), FIX.base, "a dropped run is not published again")

    def test_rebuild_inputs_gives_the_sealed_sets_the_live_store_holds(self):
        self.published()
        out = Path(tempfile.mkdtemp(prefix="wikilean-rebuild-"))
        self.addCleanup(shutil.rmtree, out, True)
        code, text = self.tool("rebuild-inputs", "--out", str(out / "inputs"))
        self.assertEqual(code, 0, text)
        set_id = json.loads(FIX.files["SEAL.json"])["set_id"]
        for rel, data in FIX.files.items():
            self.assertEqual((out / "inputs" / "sets" / set_id / rel).read_bytes(), data)
        self.assertEqual((out / "inputs" / "tagging-universe.json").read_bytes(),
                         self.s3.objects[f"{ap.VERSIONS_PREFIX}1/set/universe.json"])
        self.assertIn("--statement-set", text)

    def test_enroll_is_a_dry_run_until_execute_and_only_grows(self):
        code, text = self.tool("enroll", "--wave-id", "w9", "--run", "ext-t-1")
        self.assertEqual(code, 0, text)
        self.assertNotIn(ap.RUNS_PREFIX + "w9.json", self.s3.objects)
        code, text = self.tool("enroll", "--wave-id", "w9", "--run", "ext-t-1", "--run", "ext-t-2", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(self.s3.objects[ap.RUNS_PREFIX + "w9.json"])["runs"], ["ext-t-1", "ext-t-2"])
        code, text = self.tool("enroll", "--wave-id", "w9", "--run", "ext-t-1", "--execute")
        self.assertEqual(code, 2, text)


class BoundaryTests(unittest.TestCase):
    def test_the_actions_workflow_and_the_validator_never_publish(self):
        workflow = (ROOT / ".github" / "workflows" / "intake-validator.yml").read_text(encoding="utf-8")
        for word in ("auto_publish", "WIKILEAN_AUTO_PUBLISH", "WIKILEAN_ARTICLES_R2", "upload_store", "add_to_store"):
            self.assertNotIn(word, workflow)
        for name in ("intake_worker.py", "verify_submission.py", "verify_statements.py", "submission_transport.py"):
            source = (HERE / name).read_text(encoding="utf-8")
            for word in ("auto_publish", "upload_store", "add_to_store"):
                self.assertNotIn(f"import {word}", source, name)

    def test_the_wave_one_enrollment_command(self):
        data = ap.enrollment("w1", [f"ext-w1-{n:03d}" for n in range(1, 21)])
        doc = json.loads(data)
        self.assertEqual((doc["wave"], len(doc["runs"]), doc["runs"][0], doc["runs"][-1]),
                         ("w1", 20, "ext-w1-001", "ext-w1-020"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
