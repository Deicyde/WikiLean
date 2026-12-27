#!/usr/bin/env python3
"""auto_publish.py: accepted statement sets published to the live store, a few a pass, and undone.

Offline. The bucket is test_upload_store.FakeS3 (SigV4 checked on every request, and If-Match
and If-None-Match on PUT honoured as R2 does); the site is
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
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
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
    """FakeS3 (which evaluates If-Match and If-None-Match on PUT with the write, as R2 does), with
    an injected crash after a number of writes and a hook just before a PUT is judged."""

    def __init__(self):
        super().__init__(bucket=s3_tests.BUCKET)
        self.server.socket.listen(128)       # http.server queues 5 connections and resets the rest
        self.fail_after: int | None = None   # writes (PUT and DELETE) to let through, then fail
        self.store_writes = 0
        self.before_put: dict[str, object] = {}  # key -> called just before a PUT of it is judged
        self.wait: Callable[[str, str], float] | None = None  # (method, key or "?list") -> seconds each takes

    def handle(self, request):
        if self.wait is not None:
            key = request.path.partition("?")[0].partition(f"/{self.bucket}/")[2]
            time.sleep(self.wait(request.command, key or "?list"))
        if request.command in ("PUT", "DELETE"):
            with self.lock:                # several writes may arrive at once
                crashed = self.fail_after is not None and self.store_writes >= self.fail_after
                self.store_writes += not crashed
            if crashed:
                length = int(request.headers.get("Content-Length") or 0)
                if length:
                    request.rfile.read(length)
                with self.lock:
                    self.log.append((request.command, "!failed"))
                return self.reply(request, 500, s3_tests.error_xml("InternalError", "injected crash"))
        return super().handle(request)

    def put(self, request, key, body):
        callback = self.before_put.pop(key, None)
        if callback is not None:
            callback()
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
        # The lease's clock: still unless a test moves it (lease_passes, or a hook).
        self.now = [1_800_000_000.0]
        patcher = patch.object(ap, "wall", lambda: self.now[0])
        patcher.start()
        self.addCleanup(patcher.stop)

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

    # The container pass's lease ends at most this long after it starts (its budget and the slack).
    CONTAINER_LEASE = ap.DEFAULT_BUDGET + ap.LEASE_SLACK_SECONDS

    def lease_passes(self, seconds: float = CONTAINER_LEASE + 1) -> None:
        """The clock moves on: by default past a killed container pass's lease, as by the next cron pass."""
        self.now[0] += seconds

    def crash_before_current(self, lease_passes: bool = True) -> None:
        """ext-t-1's publish stopped among its store writes, before current.json: pending.json left,
        and (unless ``lease_passes`` is False) its lease passed. (The set must be done and enrolled;
        a probe bucket counts the pass's writes first.)"""
        probe, keep = ConditionalS3(), self.s3
        try:
            for key, data in keep.objects.items():
                probe.put_object(key, data)
            self.s3 = probe
            code, text = self.pass_()
            self.assertEqual(code, 0, text)
            total = probe.store_writes
        finally:
            self.s3 = keep
            probe.close()
        self.s3.fail_after = self.s3.store_writes + total - 4
        self.pass_()
        self.s3.fail_after = None
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.s3.objects[CURRENT], FIX.base[CURRENT])
        if lease_passes:
            self.lease_passes()

    def holders_at_writes(self, which: Callable[[str], bool]) -> list:
        """pending.json's lease_holder (None once it is gone) as each publisher write to a key
        ``which`` accepts is sent, from here to the end of the test."""
        seen = []
        real_put, real_delete = ap.Store.put, ap.Store.delete

        def holder():
            data = self.s3.objects.get(ap.PENDING_KEY)
            return json.loads(data).get("lease_holder") if data is not None else None

        def put(store, key, data, *, expect):
            if which(key):
                seen.append(holder())
            return real_put(store, key, data, expect=expect)

        def delete(store, key):
            if which(key):
                seen.append(holder())
            return real_delete(store, key)
        for patcher in (patch.object(ap.Store, "put", put), patch.object(ap.Store, "delete", delete)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return seen

    def journal_keys(self, n: int) -> list[str]:
        return [k for k in self.s3.objects if k.startswith(ap.version_dir(n))]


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

    def test_at_most_sets_per_pass_sets_a_pass(self):
        self.done("ext-t-1")
        self.done("ext-t-2")
        self.enroll("ext-t-1", "ext-t-2")
        with patch.object(ap, "SETS_PER_PASS", 1):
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

    def test_a_set_with_no_formal_math_statement(self):
        """The builder makes no page for it, so the store would list a set that shows nothing."""
        files = dict(FIX.files)
        seal = json.loads(files["SEAL.json"])
        for path in [p for p in files if p.startswith("statements/")]:
            rows = [{**json.loads(line), "scope": "non_math", "prominence": "supporting", "statement": ""}
                    for line in files[path].splitlines()]
            files[path] = "".join(json.dumps({k: v for k, v in row.items() if k not in ("conjuncts", "shape")},
                                             ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
                                  for row in rows).encode()
            seal["files"][path] = hashlib.sha256(files[path]).hexdigest()
        files["SEAL.json"] = bs.canonical(seal)
        self.done(files=files)
        self.enroll("ext-t-1")
        self.assertSettled("refused", "no page to publish")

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
                    self.lease_passes()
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
        self.lease_passes()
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
        self.assertIn("leaves out (ext-t-2)", text)

    def test_enrollment_with_the_buckets_copy_never_shrinks_it(self):
        tmp = Path(tempfile.mkdtemp(prefix="wikilean-enroll-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        existing, out = tmp / "existing.json", tmp / "w9.json"
        code, text = self.invoke("enrollment", "--wave-id", "w9", "--run", "ext-t-1", "--existing", str(existing),
                                 "--out", str(out))
        self.assertEqual(code, 0, text)     # no copy in the bucket yet
        existing.write_bytes(ap.enrollment("w9", ["ext-t-1", "ext-t-2"]))
        out.unlink()
        code, text = self.invoke("enrollment", "--wave-id", "w9", "--run", "ext-t-1", "--existing", str(existing),
                                 "--out", str(out))
        self.assertEqual(code, 2, text)
        self.assertIn("leaves out (ext-t-2)", text)
        self.assertFalse(out.exists())
        code, text = self.invoke("enrollment", "--wave-id", "w9", "--run", "ext-t-1", "--run", "ext-t-2",
                                 "--run", "ext-t-3", "--existing", str(existing), "--out", str(out))
        self.assertEqual(code, 0, text)
        self.assertEqual(json.loads(out.read_bytes())["runs"], ["ext-t-1", "ext-t-2", "ext-t-3"])



class RecoverTests(PassCase):
    """An unfinished publish with the switch off: recover from the Mac, or abandon it."""

    def test_recover_from_the_mac_undoes_it_and_leaves_no_journal_version(self):
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current()
        code, text = self.tool("status")
        self.assertIn("pending   version 1 is unfinished", text)
        self.assertIn("auto_publish.py recover", text)
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual(code, 2, text)
        before = dict(self.s3.objects)
        code, text = self.tool("recover")
        self.assertEqual(code, 0, text)
        self.assertIn("never reached current.json", text)
        self.assertEqual(self.s3.objects, before, "a dry run writes nothing")
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), FIX.base)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        left = self.journal_keys(1)
        self.assertIn(ap.version_dir(1) + "version.json", left, "an undone attempt's journal files stay")
        self.assertIn("journal files stay until the next publish takes number 1", text)
        self.assertEqual(self.state()["next_version"], 1)
        self.assertEqual([v["version"] for v in self.state()["versions"]], [0], "and are no version")
        code, text = self.tool("recover")
        self.assertIn("nothing is unfinished", text)
        # the next publish takes the same number
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn(f"cleared the {len(left)} files an undone attempt at version 1 left", text)
        self.assertEqual(self.store(), self.published_tree())
        self.assertEqual([v["version"] for v in self.state()["versions"]], [0, 1])

    def test_recover_finishes_a_publish_whose_current_json_is_live(self):
        self.done()
        self.enroll("ext-t-1")
        self.s3.fail = {}
        published = self.published_tree()
        # stopped just after current.json: the deletes and the record are left
        probe_total = None
        probe, keep = ConditionalS3(), self.s3
        try:
            for key, data in keep.objects.items():
                probe.put_object(key, data)
            self.s3 = probe
            self.pass_()
            probe_total = probe.store_writes
        finally:
            self.s3 = keep
            probe.close()
        self.s3.fail_after = probe_total - 2
        self.pass_()
        self.s3.fail_after = None
        self.lease_passes()
        self.assertEqual(self.s3.objects[CURRENT], published[CURRENT])
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 0, text)
        self.assertIn("finishes it", text)
        self.assertEqual(self.store(), published)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "published")

    def test_abandon_after_another_writer_published_over_it_then_rollback_gives_exactly_that_version(self):
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current()
        # an operator's full build published by hand over it (objects, current.json; no deletes)
        manual = bs.build([], built_at="2026-12-02T00:00:00Z", statement_sets=[FIX.tmp / "a"], tagging_universe=FIX.tmp / "universe.json")
        for key, data in sorted(manual.items(), key=lambda item: upload_store.upload_rank(item[0])):
            self.s3.put_object(key, data)
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("another writer published", text)
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("--abandon", text)
        before = dict(self.s3.objects)
        code, text = self.tool("recover", "--abandon")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.s3.objects, before, "a dry run writes nothing")
        self.assertIn("leaves behind", text)
        self.assertIn("not in the live manifest", text)
        left = self.journal_keys(1)
        self.assertIn(f"keeps   version 1's {len(left)} journal files", text)
        code, text = self.tool("recover", "--abandon", "--execute")
        self.assertEqual(code, 0, text)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.journal_keys(1), left, "the abandoned attempt's journal files stay")
        state = self.state()
        self.assertEqual([(v["version"], v["kind"]) for v in state["versions"]], [(0, "base"), (2, "base")])
        self.assertEqual(state["current_sha256"], hashlib.sha256(manual[CURRENT]).hexdigest())
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), FIX.base, "exactly version 0, leftovers deleted")
        code, text = self.tool("rollback", "--to", "2", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), manual, "exactly version 2, the manual build")
        code, text = self.tool("recover", "--abandon", "--execute")
        self.assertIn("nothing is unfinished", text)


    def test_an_upload_interleaved_before_current_json_can_be_abandoned_and_published_again(self):
        """The first review's test_upload_store_interleaves: an upload_store.py run already under way
        writes its objects after the pass's check; the pass's current.json lands over them."""
        self.done()
        self.enroll("ext-t-1")
        manual = bs.build([], built_at="2026-12-02T00:00:00Z", statement_sets=[FIX.tmp / "a"],
                          tagging_universe=FIX.tmp / "universe.json")

        def their_objects():
            for key, data in sorted(manual.items(), key=lambda item: upload_store.upload_rank(item[0])):
                if key != CURRENT:
                    self.s3.put_object(key, data)
        self.s3.before_put[CURRENT] = their_objects
        code, text = self.pass_()
        self.assertEqual(code, 1, text)
        self.assertIn("recover --abandon", text)
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("another writer wrote over it", text)
        code, text = self.tool("recover", "--abandon", "--execute")
        self.assertEqual(code, 0, text)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertIn("not taken as a base yet", text)
        # the operator's upload, run again: its objects, current.json, then its deletes
        for key, data in sorted(manual.items(), key=lambda item: upload_store.upload_rank(item[0])):
            self.s3.put_object(key, data)
        for key in list(self.s3.under_prefix()):
            if key not in manual:
                del self.s3.objects[key]
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual(code, 2, text)     # the journal has not taken the manual build as a base yet
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn("is the base later versions add to", text)
        self.assertIn('"outcome": "published"', text, "the abandoned run was never settled: published now")
        # the manual build deleted a base article no version journaled: a rollback to the base
        # refuses, naming it, and writes nothing (UPLOAD.md: the kept build is the way back)
        before = self.store()
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("is neither live nor in the journal", text)
        self.assertEqual(self.store(), before)
        code, text = self.tool("rollback", "--to", "2", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), manual, "exactly the manual build, version 2 (1 was abandoned)")


    def test_deadlock_current_json_old_and_an_object_overwritten(self):
        """CHECK2.md SF2: the pass stopped before current.json; an upload_store.py run already under way
        wrote one of the same objects and stopped (Ctrl-C) before its own current.json. --abandon is
        the way out, and then a rollback."""
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current()
        pending = json.loads(self.s3.objects[ap.PENDING_KEY])
        key = next(k for k, w in sorted(pending["writes"].items())
                   if k != CURRENT and k in self.s3.objects and ap.md5_hex(self.s3.objects[k]) == w["new_md5"])
        self.s3.put_object(key, self.s3.objects[key] + b" ")   # their bytes
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("--abandon", text)
        before = dict(self.s3.objects)
        code, text = self.tool("recover", "--abandon")
        self.assertEqual((code, self.s3.objects), (0, before), text)
        self.assertIn("current.json is still the one it replaced, but 1 object(s) it wrote are neither", text)
        self.assertIn(f"left    {key}: another writer's bytes", text)
        self.assertIn("finish the other writer's upload", text)
        left = self.journal_keys(1)
        holders = self.holders_at_writes(lambda key: key == ap.STATE_KEY)
        code, text = self.tool("recover", "--abandon", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(holders[0], "the Mac's recover --abandon", "it takes the lease over before writing")
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.journal_keys(1), left)
        self.assertGreater(self.state()["next_version"], 1, "the abandoned number is never reused")
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual((code, self.store()), (0, FIX.base), text)


class StoreRefusalTests(PassCase):
    def test_a_shard_changed_under_its_manifest_is_the_stores_problem_not_the_sets(self):
        """The first review's scen_store_refusal: an index shard the add reads is not its
        manifest entry. The pass refuses (exit 2, so /health is not ok) and settles nothing."""
        self.done()
        self.enroll("ext-t-1")
        current = json.loads(self.s3.objects[CURRENT])
        shard = f"{PREFIX}index/{current['index']['shards'][0]}.json"
        good = self.s3.objects[shard]
        self.s3.put_object(shard, good + b" ")
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("not as an add needs it", text)
        self.assertNotIn("ext-t-1", self.state()["runs"])
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.s3.put_object(shard, good)
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"outcome": "published"', text)


class FailingRunTests(PassCase):
    def fail_claims_of(self, run: str, status: int = 403):
        real = contrib_transport.call

        def call(base, path, token, payload=None):
            if f"/{run}/" in path or path.endswith(f"/{run}"):
                raise contrib_transport.Refusal(status, "forbidden", "injected")
            return real(base, path, token, payload)
        patcher = patch.object(contrib_transport, "call", call)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_run_that_keeps_failing_never_blocks_the_runs_after_it(self):
        self.done("ext-t-1")
        self.done("ext-t-2")
        self.enroll("ext-t-1", "ext-t-2")
        self.fail_claims_of("ext-t-1")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn("failed    ext-t-1", text)
        self.assertIn('"run": "ext-t-2"', text)
        self.assertIn('"outcome": "published"', text)
        state = self.state()
        self.assertEqual(state["runs"]["ext-t-2"]["state"], "published")
        self.assertEqual(state["failures"]["ext-t-1"]["count"], 1)
        code, text = self.pass_()
        self.assertEqual(code, 3, text)
        self.assertIn("ext-t-1 (2 in a row)", text)
        code, text = self.tool("status")
        self.assertIn("ext-t-1          pending (wave w1): FAILING, 2 pass(es) in a row", text)
        code, text = self.tool("forget", "--run", "ext-t-1", "--execute")
        self.assertEqual(code, 0, text)
        self.assertNotIn("ext-t-1", self.state().get("failures", {}))

    def test_a_run_whose_fetch_hangs_is_tried_after_the_others(self):
        """CHECK2.md SF3, on a fake clock: ext-t-1's fetch times out after 61 s of the 100 s budget,
        leaving too little for ext-t-2 that pass; the next pass tries ext-t-2 first."""
        self.done("ext-t-1")
        self.done("ext-t-2")
        self.enroll("ext-t-1", "ext-t-2")
        now = [0.0]

        class Fake(ap.Clock):
            def __init__(self, budget, monotonic=None):
                super().__init__(budget, lambda: now[0])
        real = ap.fetch_candidate

        def fetch(base_url, token, run, scratch):
            if run == "ext-t-1":
                now[0] += 61
                raise ap.Transient("URLError: timed out")
            return real(base_url, token, run, scratch)
        with patch.object(ap, "fetch_candidate", fetch):
            code, text = self.pass_(clock=Fake)
            self.assertEqual(code, 3, text)
            last = text.strip().splitlines()[-1]
            self.assertIn("spent its time budget", last)
            self.assertIn("fetching these runs failed this pass: ext-t-1 (1 in a row)", last)
            code, text = self.pass_(clock=Fake)
        self.assertEqual(code, 0, text)
        self.assertNotIn("failed    ext-t-1", text, "ext-t-2, never failing, is tried first")
        state = self.state()
        self.assertEqual(state["runs"]["ext-t-2"]["state"], "published")
        self.assertEqual(state["failures"]["ext-t-1"]["count"], 1)

    def test_a_count_is_reset_once_the_run_is_fetched(self):
        self.site.package("ext-t-1", FIX.envelope, state="open")
        self.enroll("ext-t-1")
        with patch.object(ap, "fetch_candidate", side_effect=ap.Transient("HTTP 503")):
            code, text = self.pass_()
        self.assertEqual(code, 3, text)
        self.assertEqual(self.state()["failures"]["ext-t-1"]["count"], 1)
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertNotIn("ext-t-1", self.state().get("failures", {}))


class GuardTests(PassCase):
    """The guards the first review found untested, each with a test it alone fails."""

    def test_a_second_publisher_with_a_real_intent_is_held_off(self):
        self.done()
        self.enroll("ext-t-1")
        theirs = bs.canonical({"schema": ap.PENDING_SCHEMA, "version": 7, "record": {}, "runs": {},
                               "base_current_sha256": "0" * 64, "new_current_sha256": "1" * 64,
                               "writes": {}, "deletes": {}})
        self.s3.before_put[ap.PENDING_KEY] = lambda: self.s3.put_object(ap.PENDING_KEY, theirs)
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertEqual(self.s3.objects[ap.PENDING_KEY], theirs, "the other publisher's intent stands")
        self.assertEqual(self.store(), FIX.base)

    def test_an_object_that_appears_after_the_store_writes_stops_current_json(self):
        self.done()
        self.enroll("ext-t-1")
        extra = PREFIX + "articles/999999.json"
        self.s3.on_put[MANIFEST] = lambda: self.s3.put_object(extra, b'{"theirs":true}\n')
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("the store changed under this publish before current.json", text)
        self.assertEqual(self.s3.objects[CURRENT], FIX.base[CURRENT])

    def test_a_universe_naming_the_stores_sha256_with_other_bytes_is_refused(self):
        base = add_to_store.Base(FIX.base.get)
        universe = json.loads(FIX.universe)
        candidate = ap.Candidate("ext-t-1", {}, FIX.set_dir, FIX.universe, "")
        self.assertIsNone(ap.universe_problem(candidate, base))
        universe["frozen"] = "2001-01-01"
        other = ap.Candidate("ext-t-1", {}, FIX.set_dir, json.dumps(universe).encode(), "")
        self.assertIn("though it names its sha256", ap.universe_problem(other, base))

    def test_a_hostile_enrollment_is_refused_before_any_site_call(self):
        for runs in (["ext-t-1", "../../etc"], ["ext-t-1/x"], [7], ["ext-t-1\n"]):
            with self.subTest(runs=runs):
                self.s3.put_object(f"{ap.RUNS_PREFIX}w1.json", bs.canonical({"schema": ap.RUNS_SCHEMA, "wave": "w1",
                                                                              "runs": runs}))
                self.site_calls.clear()
                code, text = self.pass_()
                self.assertEqual((code, self.site_calls), (2, []), text)
                self.assertIn("not a run id", text)
                self.assertEqual(self.store(), FIX.base)
        self.s3.put_object(f"{ap.RUNS_PREFIX}w1.json", bs.canonical({"schema": ap.RUNS_SCHEMA, "wave": "w2",
                                                                      "runs": ["ext-t-1"]}))
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("named for its wave", text)


class ContainerLimitTests(PassCase):
    """The container never attempts the first, stamping publish, whatever its size, nor one that
    replaces more than its limit; the Mac's publish runs either."""

    def stamping(self, stamped: int = 3):
        """The add, as if it were the first set onto a store with none (it stamps ``stamped`` articles)."""
        real = ap.add_version

        def add_version(live, base, candidate):
            version = real(live, base, candidate)
            version.record["stamped"] = stamped
            return version
        return patch.object(ap, "add_version", add_version)

    def test_the_first_stamping_publish_is_refused_whatever_its_size(self):
        self.done()
        self.enroll("ext-t-1")
        with self.stamping():
            code, text = self.pass_()
        self.assertEqual(code, ap.EXIT_FIRST_PUBLISH, text)
        self.assertIn("it is the first set onto a store with none, and stamps 3 existing articles", text)
        self.assertIn("2 existing objects replaced", text, "under the default limit of 12")
        self.assertEqual(self.store(), FIX.base)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertNotIn("ext-t-1", self.state()["runs"])
        with self.stamping():
            code, text = self.tool("plan")
        self.assertEqual(code, 0, text)
        self.assertIn("first     ext-t-1: it is the first set", text)

    def test_the_pass_refuses_one_over_the_limit_before_any_write_and_settles_nothing(self):
        self.done()
        self.enroll("ext-t-1")
        replaces = len([k for k in FIX.expected.changed if k in FIX.base])
        self.assertEqual(replaces, 2)   # current.json and manifest.json: its titles land in new shards
        self.assertLessEqual(replaces, ap.DEFAULT_MAX_REPLACED, "a steady-state add fits the default")
        env = {**self.env, ap.MAX_REPLACED_VAR: str(replaces - 1)}
        code, text = self.pass_(env=env)
        self.assertEqual(code, ap.EXIT_REPLACE_LIMIT, text)
        self.assertIn("over the replace limit: ext-t-1: it replaces 2 existing store objects, more than the "
                      "container's 1", text)
        self.assertEqual(self.store(), FIX.base)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.journal_keys(1), [])
        self.assertNotIn("ext-t-1", self.state()["runs"])
        code, text = self.pass_(env={**self.env, ap.MAX_REPLACED_VAR: "x"})
        self.assertEqual(code, ap.EXIT_MISCONFIGURED, text)

    def test_the_macs_publish_is_a_dry_run_then_publishes_with_no_limit(self):
        self.done()
        self.enroll("ext-t-1")
        prompts = []

        def prompt(text):
            prompts.append(text)
            return TOKEN
        env = {k: v for k, v in self.env.items() if k != ap.TOKEN_VAR}
        env[ap.MAX_REPLACED_VAR] = "1"   # the container's limit; the Mac's publish has none
        with patch.object(ap, "prompt_secret", prompt):
            code, text = self.tool("publish", env=env)
            self.assertEqual(code, 0, text)
            self.assertIn("would_publish", text)
            self.assertEqual(self.store(), FIX.base)
            self.assertEqual([k for m, k in self.s3.writes() if k.startswith(PREFIX)], [])
            code, text = self.tool("publish", "--execute", env=env)
        self.assertEqual(code, 0, text)
        self.assertIn('"outcome": "published"', text)
        self.assertIn("written   ", text)
        self.assertIn('"write_seconds"', text)
        self.assertEqual(self.store(), self.published_tree())
        self.assertEqual(len(prompts), 2)
        with patch.object(ap, "prompt_secret", lambda _text: ""):
            code, text = self.tool("publish", env=env)
        self.assertEqual(code, ap.EXIT_MISCONFIGURED, text)

    def test_the_macs_publish_run_publishes_that_run_or_none(self):
        self.done("ext-t-1")
        self.site.package("ext-t-2", FIX.envelope2, state="open")   # not done yet
        self.enroll("ext-t-1", "ext-t-2")
        env = {k: v for k, v in self.env.items() if k != ap.TOKEN_VAR}
        with patch.object(ap, "prompt_secret", lambda _t: TOKEN):
            code, text = self.tool("publish", "--run", "ext-t-9", "--execute", env=env)
            self.assertEqual(code, 2, text)
            self.assertIn("--run ext-t-9 is not an enrolled run", text)
            code, text = self.tool("publish", "--run", "ext-t-2", "--execute", env=env)
            self.assertEqual(code, 0, text)
            self.assertIn('"outcome": "idle"', text)
            self.assertEqual(self.store(), FIX.base)
            self.done("ext-t-2")
            code, text = self.tool("publish", "--run", "ext-t-2", "--execute", env=env)
        self.assertEqual(code, 0, text)
        self.assertIn('"run": "ext-t-2"', text)
        self.assertNotIn("ext-t-1", self.state()["runs"], "the run named, never the one first in order")

    def test_plan_says_when_the_publish_must_run_from_the_mac(self):
        self.done()
        self.enroll("ext-t-1")
        with patch.object(ap, "DEFAULT_MAX_REPLACED", 1):
            code, text = self.tool("plan")
        self.assertEqual(code, 0, text)
        self.assertIn("limit     ext-t-1: it replaces 2", text)
        self.assertIn('"replaces"', text)


class WritePhaseTests(PassCase):
    def test_a_pass_short_of_time_while_writing_stops_before_current_json(self):
        self.done()
        self.enroll("ext-t-1")
        calls = []

        class Short(ap.Clock):
            def check_writing(self):
                calls.append(1)
                if len(calls) > 5:
                    raise ap.Transient("short of time (test)")
        code, text = self.pass_(clock=Short)
        self.assertEqual(code, 3, text)
        self.assertIn("written   ", text)
        self.assertEqual(self.s3.objects[CURRENT], FIX.base[CURRENT])
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        code, text = self.pass_()
        self.assertIn('"how": "undone"', text, "a pass that stopped ends its own lease: no wait")
        self.assertEqual(self.store(), FIX.base)
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.published_tree())
        self.assertEqual(self.journal_keys(2), [])


class LeaseTests(PassCase):
    """Nothing acts on pending.json while its lease is current, and its publisher stops writing once
    it no longer holds it (CHECK2.md B1)."""

    def first_store_key(self) -> str:
        return sorted(k for k in FIX.expected.objects if k.startswith(PREFIX + "articles/") and k not in FIX.base)[0]

    def mac_publish(self, *argv) -> tuple[int, str]:
        env = {k: v for k, v in self.env.items() if k != ap.TOKEN_VAR}
        with patch.object(ap, "prompt_secret", lambda _text: TOKEN):
            return self.tool("publish", *argv, env=env)

    def test_recover_from_the_mac_while_a_pass_is_still_writing_is_refused(self):
        """CHECK2.md's steady-state scenario: status, recover, the Mac's publish and a second pass, all
        while the container's pass is between its store writes."""
        self.done()
        self.enroll("ext-t-1")
        seen = {}

        def meanwhile():
            seen["status"] = self.tool("status")[1]
            seen["recover"] = self.tool("recover", "--execute")
            seen["publish"] = self.mac_publish("--execute")
            seen["pass"] = self.pass_()
        self.s3.on_put[self.first_store_key()] = meanwhile
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn("pending   version 1 is being published: the container's publish pass may be writing",
                      seen["status"])
        self.assertNotIn("recover", seen["status"], "no recover command while the lease is current")
        self.assertIn("ext-t-1          being published (version 1)", seen["status"])
        for name in ("recover", "publish"):
            self.assertEqual(seen[name][0], 2, seen[name][1])
            self.assertIn("may still be running: the container's publish pass holds its lease until", seen[name][1])
        self.assertEqual(seen["pass"][0], ap.EXIT_PUBLISH_RUNNING, seen["pass"][1])
        self.assertEqual(self.store(), self.published_tree())
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "published")

    def test_a_killed_passes_lease_is_left_alone_until_it_passes(self):
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current(lease_passes=False)
        until = ap.lease_end(json.loads(self.s3.objects[ap.PENDING_KEY]))
        self.assertLessEqual(until, self.now[0] + self.CONTAINER_LEASE, "the container's lease ends with its pass")
        before = dict(self.s3.objects)
        code, text = self.tool("status")
        self.assertIn("is being published", text)
        self.assertNotIn("auto_publish.py recover", text)
        code, text = self.pass_()
        self.assertEqual(code, ap.EXIT_PUBLISH_RUNNING, text)
        self.assertIn("a publish is running", text)
        for argv in (("recover",), ("recover", "--execute"), ("recover", "--abandon", "--execute")):
            code, text = self.tool(*argv)
            self.assertEqual(code, 2, text)
            self.assertIn("add --force only if you know that publish is dead", text)
        code, text = self.mac_publish("--execute")
        self.assertEqual(code, 2, text)
        code, text = self.mac_publish()
        self.assertEqual(code, 0, text)
        self.assertIn('"outcome": "pending"', text)
        code, text = self.tool("recover", "--force")
        self.assertEqual(code, 0, text)
        self.assertIn("never reached current.json", text)
        self.assertEqual(self.s3.objects, before, "nothing above wrote anything")
        # the next cron pass after a killed one finds its lease passed
        self.now[0] = until
        code, text = self.tool("status")
        self.assertIn("is unfinished, and its lease (the container's publish pass) ended at", text)
        self.assertIn("auto_publish.py recover", text)
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"how": "undone"', text)
        self.assertEqual(self.store(), FIX.base)

    def test_recover_force_takes_a_current_lease_over(self):
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current(lease_passes=False)
        code, text = self.tool("recover", "--execute", "--force")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), FIX.base)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)

    def test_the_macs_publish_renews_its_lease_while_it_writes(self):
        self.done()
        self.enroll("ext-t-1")
        leases = []

        def later():
            self.now[0] += ap.LEASE_RENEW_SECONDS
            leases.append(json.loads(self.s3.objects[ap.PENDING_KEY])["lease_until"])
        self.s3.on_put[self.first_store_key()] = later
        code, text = self.mac_publish("--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.published_tree())
        self.assertEqual(leases, [ap.iso_at(1_800_000_000 + ap.LEASE_SECONDS)])
        puts = [k for m, k in self.s3.writes() if m == "PUT" and k == ap.PENDING_KEY]
        self.assertEqual(len(puts), 2, "the intent, then one renewal")

    @patch.object(ap, "WRITERS", 1)
    def test_a_renewal_refused_midway_stops_the_publisher(self):
        """recover --force takes the publish over while the Mac's publish writes; at its next renewal
        the publisher finds pending.json not its own and writes nothing more."""
        self.done()
        self.enroll("ext-t-1")
        seen = {}

        def forced():
            self.now[0] += ap.LEASE_RENEW_SECONDS
            seen["recover"] = self.tool("recover", "--execute", "--force")
        self.s3.on_put[self.first_store_key()] = forced
        code, text = self.mac_publish("--execute")
        self.assertEqual(seen["recover"][0], 0, seen["recover"][1])
        self.assertEqual(code, ap.EXIT_MISMATCH, text)
        self.assertIn("another tool took the publish over", text)
        self.assertEqual(self.store(), FIX.base, "the publisher wrote nothing after the take-over")
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)

    @patch.object(ap, "WRITERS", 1)
    def test_a_lease_passed_on_the_publishers_own_clock_stops_it(self):
        """A laptop that slept: before its next write the publisher finds its lease passed and stops."""
        self.done()
        self.enroll("ext-t-1")
        first = self.first_store_key()
        self.s3.on_put[first] = lambda: self.lease_passes(ap.LEASE_SECONDS + 1)
        code, text = self.mac_publish("--execute")
        self.assertEqual(code, ap.EXIT_MISMATCH, text)
        self.assertIn("lease ended at", text)
        changed = sorted(k for k, v in self.store().items() if FIX.base.get(k) != v)
        self.assertEqual(changed, [first], "nothing written after the lease passed")
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), FIX.base)

    def test_recover_takes_the_lease_over_before_its_first_write(self):
        """So that a publisher still running (its lease broken by --force or a clock) stops at its next
        renewal rather than writing on."""
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current()
        holders = self.holders_at_writes(lambda key: key.startswith(PREFIX))
        code, text = self.tool("recover", "--execute")
        self.assertEqual((code, self.store()), (0, FIX.base), text)
        self.assertTrue(holders)
        self.assertEqual(set(holders), {"the Mac's recover"})

    @patch.object(ap, "WRITERS", 1)
    def test_the_lease_has_ended_at_its_lease_until(self):
        self.done()
        self.enroll("ext-t-1")
        first = self.first_store_key()
        self.s3.on_put[first] = lambda: self.now.__setitem__(
            0, ap.lease_end(json.loads(self.s3.objects[ap.PENDING_KEY])))
        code, text = self.mac_publish("--execute")
        self.assertEqual(code, ap.EXIT_MISMATCH, text)
        self.assertIn("lease ended at", text)
        changed = sorted(k for k, v in self.store().items() if FIX.base.get(k) != v)
        self.assertEqual(changed, [first], "nothing written once the clock reached lease_until")

    @patch.object(ap, "WRITERS", 1)
    def test_the_lease_is_checked_before_each_retry_of_a_write(self):
        """A write's first attempt fails, and the lease passes during the wait before its retry (a
        laptop that slept): the retry is never sent."""
        self.done()
        self.enroll("ext-t-1")
        first = self.first_store_key()
        self.s3.fail[("PUT", first)] = [500]
        out, err = io.StringIO(), io.StringIO()

        def sleep(_seconds):
            self.now[0] += ap.LEASE_SECONDS + 1
        env = {k: v for k, v in self.env.items() if k != ap.TOKEN_VAR}
        with patch.object(ap, "prompt_secret", lambda _text: TOKEN):
            code = ap.main(["publish", "--bucket", s3_tests.BUCKET, "--endpoint", self.s3.endpoint, "--execute"],
                           environ=env, stdout=out, stderr=err, sleep=sleep)
        text = out.getvalue() + err.getvalue()
        self.outputs.append(text)
        self.assertEqual(code, ap.EXIT_MISMATCH, text)
        self.assertIn("lease ended at", text)
        self.assertEqual(self.store(), FIX.base, "the retry was not sent")

    def test_the_lease_is_checked_and_renewed_between_read_backs(self):
        """After current.json the publisher reads back every object it wrote (every article, for a
        stamping publish): reads that outlast one lease renew it, and the publish finishes."""
        self.done()
        self.enroll("ext-t-1")
        reading, seen, turn = [], [0.0], threading.Lock()
        real_get, main = upload_store.Bucket.get, threading.main_thread()

        def wall():
            if threading.current_thread() is main:      # the publisher's thread looks at the lease
                seen[0] = self.now[0]
            return self.now[0]

        def get(bucket, key):
            if reading and key.startswith(PREFIX):
                with turn:                              # each read takes as long as a lease goes unrenewed
                    while threading.current_thread() is not main and seen[0] < self.now[0]:
                        time.sleep(0.001)
                    self.now[0] += ap.LEASE_RENEW_SECONDS
            return real_get(bucket, key)
        for patcher in (patch.object(upload_store.Bucket, "get", get), patch.object(ap, "wall", wall)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.s3.on_put[CURRENT] = lambda: reading.append(True)
        code, text = self.mac_publish("--execute")
        self.assertEqual(code, 0, text)
        self.assertGreater(self.now[0] - 1_800_000_000, ap.LEASE_SECONDS, "the read-backs outlast one lease")
        self.assertEqual(self.store(), self.published_tree())
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)

    def test_a_lease_far_ahead_of_the_readers_clock_is_not_a_live_lease(self):
        """A publisher whose clock is a day ahead is killed mid-publish (CHECK3.md): its lease_until is a
        day ahead on every other clock. No live publisher stamps one more than LEASE_SECONDS ahead, so
        status gives the recover command, and the container pass undoes it, saying why."""
        self.done()
        self.enroll("ext-t-1")
        self.now[0] += 86400
        self.crash_before_current(lease_passes=False)
        self.now[0] -= 86400
        code, text = self.tool("status")
        self.assertIn("so the clock that stamped it was wrong and it is not a live lease", text)
        self.assertIn("auto_publish.py recover", text)
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn("the clock that stamped it was wrong. It is not taken as a live lease", text)
        self.assertIn('"how": "undone"', text)
        self.assertEqual(self.store(), FIX.base)

    def test_recover_acts_on_a_lease_only_beyond_the_margin(self):
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current(lease_passes=False)
        edge = self.now[0] + ap.LEASE_SECONDS + ap.LEASE_AHEAD_MARGIN_SECONDS

        def lease_until(at: float) -> None:
            pending = json.loads(self.s3.objects[ap.PENDING_KEY])
            self.s3.put_object(ap.PENDING_KEY, ap.canonical({**pending, "lease_until": ap.iso_at(at)}))
        lease_until(edge)
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("may still be running", text)
        lease_until(edge + 1)
        code, text = self.tool("recover", "--execute")
        self.assertEqual((code, self.store()), (0, FIX.base), text)
        self.assertIn("It is not taken as a live lease", text)

    def test_recover_force_on_a_live_publish_leaves_what_rollback_to_the_live_version_repairs(self):
        """CHECK3.md's first attack: recover --execute --force while the Mac's publish writes, inside one
        renewal period. The publisher never learns of it and writes on; its check before current.json
        stops it with no intent left. It says so: no pass undoes it, rollback --to the live version does."""
        self.done()
        self.enroll("ext-t-1")
        seen = {}
        self.s3.on_put[self.first_store_key()] = lambda: seen.setdefault(
            "recover", self.tool("recover", "--execute", "--force"))
        code, text = self.mac_publish("--execute")
        self.assertEqual(seen["recover"][0], 0, seen["recover"][1])
        self.assertEqual(code, 2, text)
        self.assertIn("pending.json is gone: another tool took this publish over, and no pass undoes", text)
        self.assertIn("auto_publish.py rollback --to 0 --execute (the live version)", text)
        self.assertNotIn("the next pass undoes this one", text)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertNotEqual(self.store(), FIX.base, "the publisher's objects are left under the old current.json")
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("does not list the live current.json", text)
        self.assertIn("auto_publish.py rollback --to 0 --execute repairs that", text)
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual((code, self.store()), (0, FIX.base), text)
        code, text = self.pass_()
        self.assertEqual((code, self.store()), (0, self.published_tree()), text)
        self.s3.refusals.clear()   # the publisher's 412s after the take-over

    def test_an_object_not_in_the_live_manifest_is_refused_with_the_repair(self):
        """What a request landing after a take-over leaves (CHECK3.md): an object under the live store
        that its manifest does not list."""
        code, text = self.pass_()   # nothing enrolled: the base is taken as version 0
        self.assertEqual(code, 0, text)
        key = self.first_store_key()
        self.s3.put_object(key, self.published_tree()[key])
        self.done()
        self.enroll("ext-t-1")
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn(f"the live store is not its manifest: unexpected: {key}", text)
        self.assertIn("auto_publish.py rollback --to 0 --execute repairs that", text)
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual((code, self.store()), (0, FIX.base), text)

    def test_the_container_lease_ends_inside_the_containers_kill(self):
        """pass.ts sets the pass's budget, kills it at PASS_KILL_SECONDS and calls its lock stale at
        PASS_DEADLINE_MS. The lease ends before the kill, and the kill comes before the deadline, each
        by 10 s or more: the publisher starts some seconds after its container, and the container
        some seconds after the lock is taken."""
        text = (ROOT / "site" / "ops" / "intake-container" / "src" / "pass.ts").read_text()
        budget = int(re.search(r'PUBLISH_SECONDS = "(\d+)"', text)[1])
        kill = int(re.search(r"PASS_KILL_SECONDS = (\d+)", text)[1])
        deadline = int(re.search(r"PASS_DEADLINE_MS = ([\d_]+)", text)[1]) / 1000
        settings = ap.settings_from({**self.env, ap.BUDGET_VAR: str(budget)}, self.s3.endpoint)
        self.assertEqual(settings.budget, budget, "a budget the publisher takes")
        self.assertLessEqual(budget + ap.LEASE_SLACK_SECONDS + 10, kill)
        self.assertLessEqual(140 + ap.LEASE_SLACK_SECONDS, kill, "the largest budget settings_from takes")
        self.assertLessEqual(kill + 10, deadline)


class UncoveredBranchTests(PassCase):
    """CHECK2.md SF4: a branch of the fix pass's code each, with a test that fails without it."""

    def test_the_real_clock_rule_stops_writing_with_less_than_ten_seconds_left(self):
        now = [0.0]
        clock = ap.Clock(100, lambda: now[0])
        now[0] = 100 - ap.WRITE_STOP_SECONDS - 1
        clock.check_writing()
        now[0] = 100 - ap.WRITE_STOP_SECONDS + 1
        with self.assertRaises(ap.Transient):
            clock.check_writing()

    def test_a_pass_whose_clock_runs_short_while_writing_stops_before_current_json(self):
        self.done()
        self.enroll("ext-t-1")
        now = [0.0]

        class Ticking(ap.Clock):
            def __init__(self, budget, monotonic=None):
                super().__init__(budget, lambda: now[0])
        first = sorted(k for k in FIX.expected.objects if k.startswith(PREFIX + "articles/") and k not in FIX.base)[0]
        self.s3.on_put[first] = lambda: now.__setitem__(0, 95.0)
        code, text = self.pass_(clock=Ticking)
        self.assertEqual(code, 3, text)
        self.assertIn("short of time", text)
        self.assertEqual(self.s3.objects[CURRENT], FIX.base[CURRENT])

    def test_the_macs_publish_has_no_limit_whatever_the_default(self):
        self.done()
        self.enroll("ext-t-1")
        env = {k: v for k, v in self.env.items() if k != ap.TOKEN_VAR}
        with patch.object(ap, "DEFAULT_MAX_REPLACED", 1), patch.object(ap, "prompt_secret", lambda _t: TOKEN):
            code, text = self.tool("publish", "--execute", env=env)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.published_tree())

    def test_a_publish_replacing_exactly_the_limit_is_published(self):
        self.done()
        self.enroll("ext-t-1")
        code, text = self.pass_(env={**self.env, ap.MAX_REPLACED_VAR: "2"})
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.published_tree())

    def test_recover_refuses_a_version_both_unfinished_and_published(self):
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current()
        state = self.state()
        state["versions"].append({**state["versions"][0], "version": 1})
        self.s3.put_object(ap.STATE_KEY, bs.canonical(state))
        before = self.journal_keys(1)
        code, text = self.tool("recover", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("version 1 is both unfinished and published", text)
        self.assertEqual(self.journal_keys(1), before)
        self.assertIn(ap.PENDING_KEY, self.s3.objects)

    def test_abandon_is_refused_for_a_publish_recover_can_undo_or_finish(self):
        self.done()
        self.enroll("ext-t-1")
        self.crash_before_current()
        before = dict(self.s3.objects)
        code, text = self.tool("recover", "--abandon", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("--abandon is only for a publish no tool can finish or undo", text)
        self.assertEqual(self.s3.objects, before)

    def test_a_run_settled_after_failing_keeps_no_failure_count(self):
        import collect_statement_sets as collect  # noqa: PLC0415
        self.site.package("ext-t-1", FIX.envelope, state="open")
        self.enroll("ext-t-1")
        with patch.object(ap, "fetch_candidate", side_effect=ap.Transient("HTTP 503")):
            self.assertEqual(self.pass_()[0], 3)
        self.assertEqual(self.state()["failures"]["ext-t-1"]["count"], 1)
        with patch.object(ap, "fetch_candidate", side_effect=collect.Refused("refused (test)")):
            code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "refused")
        self.assertNotIn("ext-t-1", self.state().get("failures", {}))

    def test_plan_names_each_run_not_done(self):
        self.site.package("ext-t-1", FIX.envelope, state="open")
        self.enroll("ext-t-1")
        code, text = self.tool("plan")
        self.assertEqual(code, 0, text)
        self.assertIn("not done  ext-t-1", text)


class ForgetTests(PassCase):
    def published(self):
        self.done()
        self.enroll("ext-t-1")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)

    def test_a_dropped_run_is_forgotten_only_with_republish_dropped(self):
        self.published()
        code, text = self.tool("drop", "--run", "ext-t-1", "--execute")
        self.assertEqual(code, 0, text)
        code, text = self.tool("forget", "--run", "ext-t-1", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("--republish-dropped", text)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "dropped")
        code, text = self.tool("forget", "--run", "ext-t-1", "--republish-dropped", "--execute")
        self.assertEqual(code, 0, text)
        code, text = self.pass_()
        self.assertEqual(self.store(), self.published_tree(), "the same accepted set, published again")

    def test_a_live_run_is_never_forgotten_and_a_rolled_back_one_is_marked_and_can_be(self):
        self.published()
        code, text = self.tool("forget", "--run", "ext-t-1", "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("is live", text)
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual(code, 0, text)
        code, text = self.tool("status")
        self.assertIn("published, NOT LIVE (a rollback or a later version left it out", text)
        code, text = self.pass_()
        self.assertEqual(self.store(), FIX.base, "the pass leaves a rolled-back run")
        code, text = self.tool("forget", "--run", "ext-t-1", "--execute")
        self.assertEqual(code, 0, text)
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.published_tree())


def renamed_set(root: Path, name: str, articles: list[tuple[int, str]]) -> Path:
    """The pipeline's fixture statement set with its articles renamed to (pageid, title), sealed as
    ``name`` (the first review's make_set): article i copies fixture article i % 2."""
    rows = [json.loads(line) for line in (STATEMENTSET / "sources.jsonl").read_text().splitlines()]
    out = root / name
    (out / "statements").mkdir(parents=True)
    written = []
    for i, (pageid, title) in enumerate(articles):
        row = dict(rows[i % len(rows)])
        old = row["source_id"]
        row.update(pageid=pageid, title=title, source_id=f"enwiki-{pageid}-{row['revision']}")
        lines = []
        for line in (STATEMENTSET / "statements" / f"{old}.jsonl").read_text().splitlines():
            statement = json.loads(line)
            statement["passage_key"] = hashlib.sha256(f"{pageid}\n{statement['span_sha256']}".encode()).hexdigest()
            lines.append(json.dumps(statement, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
        (out / "statements" / f"{row['source_id']}.jsonl").write_text("".join(line + "\n" for line in lines))
        written.append(row)
    written.sort(key=lambda row: row["source_id"])
    (out / "sources.jsonl").write_text("".join(json.dumps(row, sort_keys=True, ensure_ascii=False,
                                                          separators=(",", ":")) + "\n" for row in written))
    seal = json.loads((STATEMENTSET / "SEAL.json").read_text())
    seal["set_id"] = name
    seal["files"] = {p.relative_to(out).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in sorted(out.rglob("*")) if p.is_file()}
    (out / "SEAL.json").write_bytes(bs.canonical(seal))
    return out


class DropTests(PassCase):
    """Two sets published onto the golden store (the first, stamping, publish included), then
    drop and rollback (the first review's test_drop_first_of_two and test_drop_after_rollback)."""

    GOLDEN = HERE / "fixtures" / "store"

    def setUp(self):
        super().setUp()
        for key in list(self.s3.objects):
            del self.s3.objects[key]
        self.golden = {p.relative_to(self.GOLDEN).as_posix(): p.read_bytes()
                       for p in sorted(self.GOLDEN.rglob("*")) if p.is_file()}
        for key, data in self.golden.items():
            self.s3.put_object(key, data)
        tmp = Path(tempfile.mkdtemp(prefix="wikilean-autopub-drop-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.a = renamed_set(tmp, "drop-A", [(600001, "Alpha article"), (600002, "Beta article")])
        self.b = renamed_set(tmp, "drop-B", [(600003, "Gamma article")])
        golden = add_to_store.Base(self.golden.get)
        self.tree_a = add_to_store.add(golden, [self.a]).tree(golden)
        after_a = add_to_store.Base(self.tree_a.get)
        self.tree_ab = add_to_store.add(after_a, [self.b]).tree(after_a)
        self.tree_b = add_to_store.add(golden, [self.b]).tree(golden)

    def publish_one(self, set_dir: Path, run: str):
        bucket = upload_store.Bucket(upload_store.loopback_endpoint(self.s3.endpoint), s3_tests.BUCKET,
                                     upload_store.load_credentials(None, self.env), sleep=lambda _s: None, tls=None)
        try:
            store = ap.Store(bucket, upload_store.Console(io.StringIO(), io.StringIO()))
            journal, live = ap.Journal.read(store), ap.read_live(store)
            if journal.state["current_sha256"] != live.current_sha:
                ap.adopt(store, journal, live, store.console)
                live = ap.read_live(store)
            base = live.base()
            added = add_to_store.add(base, [set_dir])
            seal = (set_dir / "SEAL.json").read_bytes()
            set_id = json.loads(seal)["set_id"]
            files = {f"set/{rel}": data for rel, data in ap.set_files(set_dir).items()}
            files["set/universe.json"] = (test_add_to_store.RECORDSET / "universe.json").read_bytes()
            version = ap.Version("add", writes=added.objects, deletes=[], files=files,
                                 record={"run": run, "set_id": set_id, "pageids": added.sets[0]["pageids"],
                                         "seal_sha256": hashlib.sha256(seal).hexdigest()},
                                 runs={run: {"state": "published", "set_id": set_id,
                                             "pageids": added.sets[0]["pageids"]}})
            ap.publish(store, journal, live, version, store.console, held=base.held())
        finally:
            bucket.close()

    def crash_transition(self, after_store_writes: int):
        """The base adopted, then the first, stamping publish stopped after this many of its writes."""
        bucket = upload_store.Bucket(upload_store.loopback_endpoint(self.s3.endpoint), s3_tests.BUCKET,
                                     upload_store.load_credentials(None, self.env), sleep=lambda _s: None, tls=None)
        try:
            store = ap.Store(bucket, upload_store.Console(io.StringIO(), io.StringIO()))
            ap.adopt(store, ap.Journal.read(store), ap.read_live(store), store.console)
        finally:
            bucket.close()
        self.s3.fail_after = self.s3.store_writes + after_store_writes
        try:
            with self.assertRaises(upload_store.RemoteError):
                self.publish_one(self.a, "run-a")
        finally:
            self.s3.fail_after = None
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.s3.objects[CURRENT], self.golden[CURRENT])

    def test_abandon_keeps_the_copies_of_the_base_a_rollback_needs(self):
        """CHECK2.md SF1: the stamping publish stopped mid-way; an upload_store.py run already under way
        published tree_b over it (objects, current.json, deletes). Abandon, then roll back to 0: the
        base's articles are held only in the abandoned attempt's journal."""
        self.crash_transition(28)
        self.lease_passes(ap.LEASE_SECONDS + 1)
        for key, data in sorted(self.tree_b.items(), key=lambda kv: upload_store.upload_rank(kv[0])):
            self.s3.put_object(key, data)
        for key in list(self.store()):
            if key not in self.tree_b:
                del self.s3.objects[key]
        article = sorted(k for k in self.golden if k.startswith(PREFIX + "articles/")
                         and self.tree_b.get(k) != self.golden[k])[0]
        self.assertEqual([k for k, v in self.s3.objects.items() if v == self.golden[article]],
                         [ap.version_dir(1) + "replaced/" + article])
        code, text = self.tool("recover", "--abandon")
        self.assertEqual(code, 0, text)
        self.assertIn("a rollback finds every copy it replaced there", text)
        code, text = self.tool("recover", "--abandon", "--execute")
        self.assertEqual(code, 0, text)
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual((code, self.store()), (0, self.golden), text)

    def test_recover_while_the_stamping_publish_is_still_writing_is_refused(self):
        """CHECK2.md's stamping scenario: `recover --execute` in one terminal while the first publish
        writes in another."""
        stamped = sorted(k for k in self.golden if k.startswith(PREFIX + "articles/")
                         and self.tree_a.get(k) != self.golden[k])
        seen = {}
        self.s3.on_put[stamped[0]] = lambda: seen.setdefault("recover", self.tool("recover", "--execute"))
        self.publish_one(self.a, "run-a")
        self.assertEqual(seen["recover"][0], 2, seen["recover"][1])
        self.assertIn("may still be running", seen["recover"][1])
        self.assertEqual(self.store(), self.tree_a)
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual((code, self.store()), (0, self.golden), text)

    def test_rollback_to_0_after_an_undone_stamping_attempt(self):
        self.crash_transition(28)   # the journal and some stamped articles written
        self.assertNotEqual(self.store(), self.golden)
        self.lease_passes(ap.LEASE_SECONDS + 1)
        code, text = self.tool("recover", "--execute")
        self.assertEqual((code, self.store()), (0, self.golden), text)
        left = self.journal_keys(1)
        self.assertTrue(any("/replaced/" + PREFIX + "articles/" in k for k in left), "its copies stay")
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual((code, self.store()), (0, self.golden), text)
        self.publish_one(self.a, "run-a")
        self.assertEqual(self.store(), self.tree_a)
        code, text = self.tool("rollback", "--to", "0", "--execute")
        self.assertEqual((code, self.store()), (0, self.golden), text)

    def test_a_broken_lease_on_a_later_publish_is_repaired_by_rollback_to_the_live_version(self):
        """As LeaseTests' recover --force on a live publish, with the live version 1: two sets that do
        not conflict, the second's publish taken over as it writes."""
        self.publish_one(self.a, "run-a")   # version 1; the golden base is 0
        self.assertEqual(self.store(), self.tree_a)
        new = sorted(k for k in self.tree_ab if k.startswith(PREFIX + "articles/") and k not in self.tree_a)
        seen = {}
        self.s3.on_put[new[0]] = lambda: seen.setdefault("recover", self.tool("recover", "--execute", "--force"))
        with self.assertRaises(ap.Refused) as caught:
            self.publish_one(self.b, "run-b")
        self.assertEqual(seen["recover"][0], 0, seen["recover"][1])
        self.assertIn("no pass undoes what it wrote", str(caught.exception))
        self.assertIn("auto_publish.py rollback --to 1 --execute (the live version)", str(caught.exception))
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertNotEqual(self.store(), self.tree_a)
        code, text = self.tool("rollback", "--to", "1", "--execute")
        self.assertEqual((code, self.store()), (0, self.tree_a), text)
        self.publish_one(self.b, "run-b")
        self.assertEqual(self.store(), self.tree_ab)
        self.s3.refusals.clear()   # the publisher's 412s after the take-over

    def test_the_publish_reads_no_replaced_object_again(self):
        """The first, stamping publish replaces every article and shard: their bytes are the ones
        the add's base already read and held to the manifest, never fetched again before writing."""
        start = []
        real = ap.publish

        def publish(*args, **kwargs):
            start.append(len(self.s3.log))
            return real(*args, **kwargs)
        with patch.object(ap, "publish", publish):
            self.publish_one(self.a, "run-a")
        gets = [k for m, k in self.s3.log[start[0]:] if m == "GET"]
        replaced = [k for k in self.golden if k in self.tree_a and self.tree_a[k] != self.golden[k]
                    and k not in (CURRENT, MANIFEST)]
        self.assertGreater(len(replaced), 3)
        for key in replaced:
            self.assertEqual(gets.count(key), 1, key)   # only the read-back after current.json

    def test_drop_first_of_two(self):
        self.publish_one(self.a, "run-a")
        self.publish_one(self.b, "run-b")
        self.assertEqual(self.store(), self.tree_ab)
        code, text = self.tool("drop", "--run", "run-a", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.tree_b)
        for to, want in ((1, self.tree_a), (2, self.tree_ab), (0, self.golden)):
            code, text = self.tool("rollback", "--to", str(to), "--execute")
            self.assertEqual(code, 0, text)
            self.assertEqual(self.store(), want, to)
        self.assertTrue(self.journal_keys(1), "the journal is kept")

    def test_drop_after_rollback(self):
        self.publish_one(self.a, "run-a")
        self.publish_one(self.b, "run-b")
        code, text = self.tool("rollback", "--to", "1", "--execute")
        self.assertEqual(code, 0, text)
        code, text = self.tool("drop", "--run", "run-a", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.golden, "neither set is live: b was rolled back, a dropped")
        code, text = self.tool("status")
        self.assertIn("run-a            dropped", text)
        self.assertIn("run-b            published, NOT LIVE", text)


class ParallelTests(unittest.TestCase):
    def test_every_item_is_answered_once_by_at_most_that_many_threads_each_with_its_own_client(self):
        lock, now, most, clients = threading.Lock(), [0], [0], []

        @contextmanager
        def client():
            mine = object()
            clients.append(mine)

            def ask(item):
                with lock:
                    now[0] += 1
                    most[0] = max(most[0], now[0])
                time.sleep(0.002)
                with lock:
                    now[0] -= 1
                if item == 7:
                    raise ValueError("seven")
                return item * 2
            yield ask
        got = list(ap.in_parallel(range(40), client, 4))
        self.assertEqual(sorted(item for item, _a, _e in got), list(range(40)))
        self.assertTrue(all(answer == item * 2 for item, answer, error in got if error is None))
        self.assertEqual([item for item, _a, error in got if error is not None], [7])
        self.assertEqual((most[0] <= 4, len(clients)), (True, 4))

    def test_a_read_that_hangs_holds_up_nothing_past_the_grace(self):
        release = threading.Event()
        self.addCleanup(release.set)
        seen = []

        def ask(item):
            if item == 0:
                release.wait(30)
            return item
        started = time.monotonic()
        for item, _answer, _error in ap.in_parallel(range(1000), lambda: nullcontext(ask), 3,
                                                    more=lambda: len(seen) < 10, grace=0.1):
            seen.append(item)
        self.assertLess(time.monotonic() - started, 5)
        self.assertNotIn(0, seen)
        self.assertGreaterEqual(len(seen), 10)

    def test_a_deadline_that_raises_stops_it(self):
        asked = []

        def more():
            if len(asked) > 5:
                raise ap.OutOfTime("late (test)")
            return True

        def ask(item):
            asked.append(item)
            time.sleep(0.005)
        with self.assertRaises(ap.OutOfTime):
            list(ap.in_parallel(range(10_000), lambda: nullcontext(ask), 4, more=more))
        time.sleep(0.05)
        self.assertLess(len(asked), 50)


class ManyCase(PassCase):
    """Many enrolled runs, a base of many objects, and sets of distinct articles."""

    def pad_base(self, count: int, size: int = 2000) -> list[str]:
        """``count`` more objects in the live store, listed in its manifest: what an add never reads."""
        manifest = json.loads(self.s3.objects[MANIFEST])
        keys = [f"{PREFIX}records/pad-{n:05d}.jsonl" for n in range(count)]
        for key in keys:
            data = hashlib.sha256(key.encode()).hexdigest().encode() * (size // 64)
            self.s3.put_object(key, data)
            manifest["files"][key] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        manifest["files"] = dict(sorted(manifest["files"].items()))
        self.s3.put_object(MANIFEST, bs.canonical(manifest))
        return keys

    def open_runs(self, count: int, wave: str = "w1", first: int = 1) -> list[str]:
        runs = [f"ext-o-{n:03d}" for n in range(first, first + count)]
        for run in runs:
            self.site.package(run, FIX.envelope, state="open")
        self.enroll(*runs, wave=wave)
        return runs

    def grow(self, articles: int) -> None:
        """The live store with this many more articles, in all sixteen index shards once there are many."""
        tmp = Path(tempfile.mkdtemp(prefix="wikilean-autopub-grown-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        base = add_to_store.Base(self.store().get)
        grown = renamed_set(tmp, "grown", [(800_000 + n, f"Grown article {n}") for n in range(articles)])
        for key, data in add_to_store.add(base, [grown]).objects.items():
            self.s3.put_object(key, data)

    def done_sets(self, count: int, articles: int = 1) -> list[str]:
        """``count`` done runs ext-s-<n>, each a set of ``articles`` articles of its own; fetch_candidate
        gives the set as collect_one would, after the claims API says the run is done."""
        tmp = Path(tempfile.mkdtemp(prefix="wikilean-autopub-many-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.sets = {}
        for n in range(1, count + 1):
            run = f"ext-s-{n}"
            self.site.package(run, FIX.envelope)
            self.sets[run] = renamed_set(tmp, f"{run}.set", [
                (700_000 + n + 1000 * more, f"Many article {n}" + (f" part {more}" if more else ""))
                for more in range(articles)])
        real = ap.fetch_candidate

        def fetch(base_url, token, run, scratch):
            if run not in self.sets:
                return real(base_url, token, run, scratch)
            directory = self.sets[run]
            seal = (directory / "SEAL.json").read_bytes()
            record = {"set_id": json.loads(seal)["set_id"], "seal_sha256": hashlib.sha256(seal).hexdigest(),
                      "submission_id": "sub", "body_sha256": "b", "claim_id": "c", "agent_id": "a", "owner_id": "o",
                      "statements": 1}
            return ap.Candidate(run, record, directory, FIX.universe, "# skim")
        patcher = patch.object(ap, "fetch_candidate", fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.enroll(*self.sets, wave="sets")
        return list(self.sets)

    def tree_with(self, before: dict[str, bytes], runs) -> dict[str, bytes]:
        """``before`` with each run's set added, one add after another."""
        for run in runs:
            base = add_to_store.Base(before.get)
            before = add_to_store.add(base, [self.sets[run]]).tree(base)
        return before

    def moving(self) -> tuple[list[float], type]:
        now = [0.0]

        class Moving(ap.Clock):
            def __init__(self, budget, monotonic=None):
                super().__init__(budget, lambda: now[0])
        return now, Moving


class BaseReadTests(ManyCase):
    def test_every_base_object_is_read_back_before_the_first_write_to_the_store(self):
        self.done()
        self.enroll("ext-t-1")
        self.pad_base(60)
        files = set(json.loads(self.s3.objects[MANIFEST])["files"])
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        intent = self.s3.log.index(("PUT", ap.PENDING_KEY))
        before = [k for m, k in self.s3.log[:intent] if m == "GET"]
        self.assertEqual(files - set(before), set())
        for key in files:
            self.assertEqual(before.count(key), 1, key)

    def test_one_wrong_object_of_many_is_refused_before_any_write(self):
        self.done()
        self.enroll("ext-t-1")
        keys = self.pad_base(60)
        for spoil, fragment in (
                (lambda k: self.s3.put_object(k, b"x" + self.s3.objects[k][1:]), "sha256: "),
                (lambda k: self.s3.put_object(k, self.s3.objects[k] + b"x"), "size: "),
                (lambda k: self.s3.objects.pop(k), "missing: ")):
            with self.subTest(fragment):
                good = self.s3.objects[keys[41]]
                spoil(keys[41])
                code, text = self.pass_()
                self.assertEqual(code, 2, text)
                self.assertIn(f"not its manifest: {fragment}{keys[41]}", text)
                self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
                self.assertEqual(self.s3.objects[CURRENT], FIX.base[CURRENT])
                self.s3.put_object(keys[41], good)

    def test_a_base_object_the_bucket_will_not_give_stops_the_pass_before_any_write(self):
        self.done()
        self.enroll("ext-t-1")
        keys = self.pad_base(60)
        self.s3.fail[("GET", keys[30])] = [500] * upload_store.ATTEMPTS
        code, text = self.pass_()
        self.assertEqual(code, 3, text)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.pass_()[0], 0)

    def test_an_object_no_thread_read_is_never_taken_as_verified(self):
        self.done()
        self.enroll("ext-t-1")
        self.pad_base(20)
        with patch.object(upload_store.Bucket, "reader", side_effect=RuntimeError("no reader (test)")), \
                patch.object(threading, "excepthook", lambda _args: None):
            code, text = self.pass_()
        self.assertEqual(code, 3, text)
        self.assertIn("base objects were not read back", text)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)

    def test_a_wrong_object_is_said_though_the_time_ran_out_as_it_was_found(self):
        self.done()
        self.enroll("ext-t-1")
        self.pad_base(5)
        now, clock = self.moving()
        real = ap.base_problems

        def slow(*args):
            real(*args)
            now[0] = 61.0
            return ["sha256: wrong (test)"]
        with patch.object(ap, "base_problems", slow):
            code, text = self.pass_(clock=clock)
        self.assertEqual(code, 2, text)
        self.assertIn("not its manifest: sha256: wrong (test)", text)

    def test_the_time_budget_stops_the_read_back(self):
        self.done()
        self.enroll("ext-t-1")
        keys = self.pad_base(300)
        now, clock = self.moving()
        real = ConditionalS3.handle

        def handle(s3, request):
            if keys[40] in request.path:
                now[0] = 61.0
            return real(s3, request)
        with patch.object(ConditionalS3, "handle", handle):
            code, text = self.pass_(clock=clock)
        self.assertEqual(code, 3, text)
        self.assertIn("time budget", text)
        self.assertLess(len([k for _m, k in self.s3.log if k in set(keys)]), 200)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)


class SeveralSetsTests(ManyCase):
    def test_a_pass_publishes_several_sets_each_a_version_and_reads_an_unchanged_object_once(self):
        runs = self.done_sets(3)
        pads = self.pad_base(40)
        base = self.store()
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        result = json.loads(text.strip().splitlines()[-1])
        self.assertEqual((result["outcome"], [s["run"] for s in result["sets"]]), ("published", runs))
        self.assertEqual(self.store(), self.tree_with(base, runs))
        state = self.state()
        self.assertEqual([(v["version"], v["kind"]) for v in state["versions"]],
                         [(0, "base"), (1, "add"), (2, "add"), (3, "add")])
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        gets = [k for m, k in self.s3.log if m == "GET"]
        self.assertEqual({gets.count(k) for k in pads}, {1})
        # every version can still be restored
        code, text = self.tool("rollback", "--to", "1", "--execute")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.tree_with(base, runs[:1]))

    def test_an_object_changed_between_two_sets_is_read_again_and_refused(self):
        self.done_sets(2)
        key = self.pad_base(40)[7]
        changed = b"x" + self.s3.objects[key][1:]
        # after version 1 is recorded, before the store is listed for version 2
        self.s3.on_delete[ap.PENDING_KEY] = lambda: self.s3.put_object(key, changed)
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn(f"not its manifest: sha256: {key}", text)
        self.assertEqual(sorted(self.state()["runs"]), ["ext-s-1"])
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.journal_keys(2), [])

    def test_another_writers_publish_between_two_sets_stops_the_pass(self):
        self.done_sets(2)
        # Another tool puts the version before back, whole, once version 1 is recorded.
        self.s3.on_delete[ap.PENDING_KEY] = lambda: [self.s3.put_object(k, FIX.base[k]) for k in (MANIFEST, CURRENT)]
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("another writer", text)
        self.assertEqual(sorted(self.state()["runs"]), ["ext-s-1"])

    def test_a_pass_with_no_time_for_another_set_ends_ok_and_the_next_goes_on(self):
        self.done_sets(2)
        now, clock = self.moving()
        self.s3.on_delete[ap.PENDING_KEY] = lambda: now.__setitem__(0, 61.0)
        code, text = self.pass_(clock=clock)
        self.assertEqual(code, 0, text)
        self.assertIn('"run": "ext-s-1"', text)
        self.assertEqual(sorted(self.state()["runs"]), ["ext-s-1"])
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.pass_()[0], 0)
        self.assertEqual(sorted(self.state()["runs"]), ["ext-s-1", "ext-s-2"])

    def test_the_macs_publish_handles_one_set(self):
        self.done_sets(3)
        env = {k: v for k, v in self.env.items() if k != ap.TOKEN_VAR}
        with patch.object(ap, "prompt_secret", lambda _t: TOKEN):
            code, text = self.tool("publish", "--execute", env=env)
        self.assertEqual(code, 0, text)
        self.assertEqual(sorted(self.state()["runs"]), ["ext-s-1"])


class RememberedTests(ManyCase):
    """What passes read back is kept in verified.json: a later pass reads what changed since, and
    RECHECKED of the rest. It is a cache: whatever is in it, a wrong store is refused."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(ap, "SETS_PER_PASS", 1)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reads(self, keys) -> int:
        """How many of ``keys`` were read since the last call."""
        keys, log = set(keys), list(self.s3.log)
        self.s3.log.clear()
        return sum(method == "GET" and key in keys for method, key in log)

    def cache(self) -> dict:
        return json.loads(self.s3.objects[ap.VERIFIED_KEY])

    def spoil(self, key: str) -> bytes:
        """Another object of the same size under ``key``; returns what was there."""
        good = self.s3.objects[key]
        self.s3.put_object(key, b"x" + good[1:])
        return good

    def assertRefused(self, key: str) -> None:
        current = self.s3.objects[CURRENT]
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn(f"not its manifest: sha256: {key}", text)
        self.assertEqual(self.s3.objects[CURRENT], current)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)

    def test_a_pass_reads_as_much_of_a_store_of_thousands_as_of_one_of_hundreds(self):
        runs, reads, base = self.done_sets(3), {}, dict(self.s3.objects)
        for size in (300, 3000):
            self.s3.objects.clear()
            for key, data in base.items():
                self.s3.put_object(key, data)
            pads = self.pad_base(size)
            for n, run in enumerate(runs):
                code, text = self.pass_()
                self.assertEqual(code, 0, text)
                self.assertEqual(self.state()["runs"][run]["state"], "published")
                reads[size, n] = self.reads(pads)
        for size in (300, 3000):
            self.assertEqual(reads[size, 0], size)
            for n in (1, 2):                    # the few read again on purpose, some of them no pads
                self.assertLessEqual(reads[size, n], ap.RECHECKED)
                self.assertGreater(reads[size, n], ap.RECHECKED - 10)

    def test_a_slow_store_of_thousands_is_published_to_as_fast_as_one_of_hundreds(self):
        """2 ms a read and 10 ms a write, the second pass over each store (the first fills the cache)."""
        self.done_sets(2)
        base, took = dict(self.s3.objects), {}
        for size in (300, 3000):
            self.s3.objects.clear()
            for key, data in base.items():
                self.s3.put_object(key, data)
            self.pad_base(size)
            self.assertEqual(self.pass_()[0], 0)
            self.s3.wait = lambda method, _key: 0.002 if method == "GET" else 0.01
            started = time.monotonic()
            code, text = self.pass_()
            took[size] = time.monotonic() - started
            self.s3.wait = None
            self.assertEqual(code, 0, text)
            self.assertIn('"run": "ext-s-2"', text)
        print(f"\n  the second pass over 300 objects {took[300]:.2f} s, over 3000 {took[3000]:.2f} s")
        self.assertLess(took[3000], took[300] + 0.6)      # one at a time in 8 threads they take 0.75 s more

    def test_too_much_to_read_in_one_pass_is_read_over_several(self):
        """A read takes 0.1 s of the pass's clock, one after another: a pass has time for about 600 of
        the 1500 objects before it must keep its time to write. The old pass began again every time."""
        self.done_sets(1)
        pads = self.pad_base(1500)
        now, clock = self.moving()
        lock = threading.Lock()

        def wait(method, key):
            if method == "GET" and "/pad-" in key:
                with lock:
                    now[0] += 0.1
            return 0.0
        self.s3.wait = wait
        read = []
        for _ in range(8):
            now[0] = 0.0
            code, text = self.pass_(clock=clock)
            read.append(self.reads(pads))
            if code == 0:
                break
            self.assertEqual(code, 3, text)
            self.assertIn("time budget", text)
            self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(code, 0, read)
        self.assertEqual(self.state()["runs"]["ext-s-1"]["state"], "published")
        self.assertLessEqual(len(read), 4, read)
        # each object once, but for the few read again on purpose and those on their way at each stop
        self.assertLessEqual(sum(read), 1500 + (ap.RECHECKED + ap.READERS) * len(read), read)

    def test_an_object_changed_under_a_remembered_key_is_read_and_refused(self):
        self.done_sets(3)
        key = self.pad_base(200)[150]
        self.assertEqual(self.pass_()[0], 0)
        self.assertIn(key, [k for k, _etag, _sha in self.cache()["objects"]])
        good = self.spoil(key)
        for _ in range(3):                   # and it is never remembered as the wrong object it is
            self.assertRefused(key)
            self.assertNotIn(key, [k for k, _etag, _sha in self.cache()["objects"]])
        self.s3.put_object(key, good)
        self.assertEqual(self.pass_()[0], 0)
        self.assertEqual(sorted(self.state()["runs"]), ["ext-s-1", "ext-s-2"])

    def test_a_remembered_object_the_manifest_names_otherwise_is_read_and_refused(self):
        self.done_sets(2)
        key = self.pad_base(200)[150]
        self.assertEqual(self.pass_()[0], 0)
        manifest = json.loads(self.s3.objects[MANIFEST])
        manifest["files"][key]["sha256"] = "0" * 64
        self.s3.put_object(MANIFEST, bs.canonical(manifest))
        self.assertRefused(key)

    def test_every_remembered_object_is_read_again_in_turn(self):
        """Bytes that changed in the bucket under an unchanged ETag, which no listing shows."""
        self.done_sets(8)
        pads = self.pad_base(50)
        with patch.object(ap, "RECHECKED", 20):
            self.assertEqual(self.pass_()[0], 0)
            self.assertEqual(self.reads(pads), 50)
            seen = []
            for _ in range(3):
                self.assertEqual(self.pass_()[0], 0)
                seen += [k for m, k in self.s3.log if m == "GET" and k in set(pads)]
                self.s3.log.clear()
            self.assertEqual(set(seen), set(pads))
            key = pads[33]
            self.s3.objects[key] = b"x" + self.s3.objects[key][1:]        # the ETag it is listed with stays
            for _ in range(4):
                code, text = self.pass_()
                if code:
                    break
        self.assertEqual(code, 2, text)
        self.assertIn(f"not its manifest: sha256: {key}", text)

    def test_a_damaged_or_unusable_cache_costs_a_reading_and_nothing_else(self):
        self.done_sets(1)
        key = self.pad_base(80)[70]
        self.s3.log.clear()
        good = self.spoil(key)
        files = json.loads(self.s3.objects[MANIFEST])["files"]
        honest = [[k, self.s3.etags[k], files[k]["sha256"]] for k in files if k != key]
        lie = [key, self.s3.etags[key], files[key]["sha256"]]           # what no pass ever wrote

        def cache(objects, **fields) -> bytes:
            return ap.canonical({"schema": ap.VERIFIED_SCHEMA, "objects": objects,
                                 "sha256": hashlib.sha256(ap.canonical(objects)).hexdigest(), **fields})
        whole = cache(honest + [[key, hashlib.md5(good).hexdigest(), files[key]["sha256"]]])
        damaged = {
            "the wrong object's ETag in the right one's place": whole.replace(
                hashlib.md5(good).hexdigest().encode(), self.s3.etags[key].encode()),
            "an entry more than its sha256 was made of": json.dumps(
                {**json.loads(cache(honest)), "objects": honest + [lie]}).encode(),
            "no sha256": ap.canonical({"schema": ap.VERIFIED_SCHEMA, "objects": honest + [lie]}),
            "another schema": cache(honest + [lie], schema="wikilean.auto-publish.verified/2"),
            "a state.json": self.s3.objects.get(ap.STATE_KEY, ap.canonical(ap.empty_state())),
            "cut short": whole[:len(whole) // 2], "empty": b"", "null": b"null", "a list": b"[]", "not UTF-8": b"\xff\xfe",
            "nested too deep": b"[" * 100_000, "objects no list": cache(7), "an entry too short": cache([[key]]),
            "numbers": cache([[1, 2, 3]]), "a list for a key": cache([[[key], *lie[1:]]]),
        }
        self.assertNotEqual(damaged["the wrong object's ETag in the right one's place"], whole)
        for name, data in damaged.items():
            with self.subTest(name):
                self.s3.put_object(ap.VERIFIED_KEY, data)
                self.assertRefused(key)
        for name, data in {**damaged, "whole": whole}.items():
            with self.subTest(name, store="right"):
                kept = dict(self.s3.objects), dict(self.s3.etags)
                self.s3.put_object(key, good)
                self.s3.put_object(ap.VERIFIED_KEY, data)
                code, text = self.pass_()
                self.assertEqual(code, 0, text)
                self.assertEqual(self.state()["runs"]["ext-s-1"]["state"], "published")
                self.assertEqual("is not used" in text, name != "whole", text)
                self.s3.objects, self.s3.etags = kept

    def test_another_stores_cache_never_lets_a_wrong_object_pass(self):
        """The cache of a store that holds, rightly, the very object that is wrong here."""
        self.done_sets(2)
        key = self.pad_base(100)[70]
        ours, etags = dict(self.s3.objects), dict(self.s3.etags)
        good = self.spoil(key)
        manifest = json.loads(self.s3.objects[MANIFEST])
        manifest["files"][key]["sha256"] = hashlib.sha256(self.s3.objects[key]).hexdigest()
        self.s3.put_object(MANIFEST, bs.canonical(manifest))
        self.assertEqual(self.pass_()[0], 0)
        foreign = self.s3.objects[ap.VERIFIED_KEY]
        self.assertIn(key, [k for k, _etag, _sha in json.loads(foreign)["objects"]])
        self.s3.objects, self.s3.etags = ours, etags
        self.s3.put_object(ap.VERIFIED_KEY, foreign)
        self.spoil(key)
        self.assertRefused(key)
        self.s3.put_object(key, good)
        self.assertEqual(self.pass_()[0], 0)

    def test_an_etag_that_is_no_md5_is_never_remembered(self):
        """A multipart upload's, and a listing that gives none: read by every pass, and published over."""
        self.done_sets(3)
        parts, bare = self.pad_base(100)[70:72]
        self.s3.etags[parts] = hashlib.md5(b"parts").hexdigest() + "-2"
        self.s3.no_listing_etag.add(bare)
        for _ in range(2):
            self.s3.log.clear()
            code, text = self.pass_()
            self.assertEqual(code, 0, text)
            self.assertEqual(self.reads([parts, bare]), 2)
            self.assertFalse({parts, bare} & {k for k, _etag, _sha in self.cache()["objects"]})
        # nor is one taken from a cache that has it
        files = json.loads(self.s3.objects[MANIFEST])["files"]
        for key, etag in ((parts, self.s3.etags[parts]), (bare, "")):
            with self.subTest(key):
                good = self.s3.objects[key]
                self.s3.objects[key] = b"x" + good[1:]
                objects = [[key, etag, files[key]["sha256"]]]
                with patch.object(ap, "RECHECKED", 0):
                    self.s3.put_object(ap.VERIFIED_KEY, ap.canonical({
                        "schema": ap.VERIFIED_SCHEMA, "objects": objects,
                        "sha256": hashlib.sha256(ap.canonical(objects)).hexdigest()}))
                    self.assertRefused(key)
                self.s3.objects[key] = good

    def test_a_cache_the_bucket_will_not_give_or_take_holds_up_no_publish(self):
        self.done_sets(3)
        pads = self.pad_base(100)
        self.assertEqual(self.pass_()[0], 0)
        for method, fragment in (("GET", "is not used"), ("PUT", "not kept for the next pass")):
            with self.subTest(method):
                self.s3.fail[(method, ap.VERIFIED_KEY)] = [500] * upload_store.ATTEMPTS
                code, text = self.pass_()
                self.assertEqual(code, 0, text)
                self.assertIn(fragment, text)
                self.assertIn('"outcome": "published"', text)
        self.assertEqual(len(self.state()["runs"]), 3)
        self.assertTrue(pads)

    def test_a_dry_run_reads_the_cache_and_never_writes_it(self):
        self.done_sets(2)
        pads = self.pad_base(100)
        self.assertEqual(self.pass_()[0], 0)
        before = dict(self.s3.objects)
        self.reads([])
        code, text = self.tool("plan")
        self.assertEqual(code, 0, text)
        self.assertIn("would_publish", text)
        self.assertLessEqual(self.reads(pads), ap.RECHECKED)
        with patch.object(ap, "prompt_secret", lambda _text: TOKEN):
            self.assertEqual(self.tool("publish", env={k: v for k, v in self.env.items() if k != ap.TOKEN_VAR})[0], 0)
        self.assertEqual(self.s3.objects, before)

    def test_what_is_kept_is_only_of_objects_the_store_has(self):
        self.done_sets(2)
        gone = self.pad_base(100)[99]
        self.assertEqual(self.pass_()[0], 0)
        manifest = json.loads(self.s3.objects[MANIFEST])
        del manifest["files"][gone], self.s3.objects[gone], self.s3.etags[gone]
        self.s3.put_object(MANIFEST, bs.canonical(manifest))
        self.assertEqual(self.pass_()[0], 0)
        kept = {key: etag for key, etag, _sha in self.cache()["objects"]}
        self.assertNotIn(gone, kept)
        self.assertGreater(len(kept), 90)
        self.assertEqual({k: v for k, v in kept.items() if self.s3.etags[k] != v}, {})


class TogetherTests(ManyCase):
    """The writes of one publish made several at a time: which wait for which, and what one that
    fails, a lease that passes and a clock that runs out among them leave."""

    def ready(self, articles: int = 10, grown: int = 60) -> dict[str, bytes]:
        """A done set of so many articles, and a store of 60 in all its shards (or of ``grown``); the store as it
        should end."""
        self.grow(grown)
        self.before = self.store()
        return self.tree_with(self.before, self.done_sets(1, articles))

    def set_keys(self, tree) -> list[str]:
        return sorted(k for k in tree if k.startswith(PREFIX + "articles/") and k not in self.before)

    def scramble(self) -> None:
        """Each write takes a time of its own, so that those sent together land in another order."""
        self.s3.wait = lambda method, key: (0.0 if method == "GET" else
                                            hashlib.sha256(key.encode()).digest()[0] / 255 * 0.012)

    def test_each_write_finds_everything_it_depends_on_already_there(self):
        tree = self.ready()
        new = self.set_keys(tree)
        shards = sorted(k for k in tree if k.startswith(PREFIX + "index/") and tree[k] != self.before.get(k))
        self.assertEqual(len(new), 10)
        self.assertGreater(len(shards), 3)
        written = new + shards + [MANIFEST, CURRENT]
        folder = ap.version_dir(1)
        copies = [f"{folder}replaced/{k}" for k in written if k in self.before] + [f"{folder}written/{k}" for k in written]
        self.assertGreater(len(copies), len(written) + 4)
        at: dict[str, dict[str, bytes]] = {}
        real_put, real_exchange = ConditionalS3.put, upload_store.Bucket._exchange
        lock, now, most = threading.Lock(), [0], [0]

        def put(s3, request, key, body):
            with lock:
                at.setdefault(key, dict(s3.objects))
            time.sleep(0.003)
            return real_put(s3, request, key, body)

        def exchange(bucket, method, *args):
            with lock:
                now[0] += method == "PUT"
                most[0] = max(most[0], now[0])
            try:
                return real_exchange(bucket, method, *args)
            finally:
                with lock:
                    now[0] -= method == "PUT"
        with patch.object(ConditionalS3, "put", put), patch.object(upload_store.Bucket, "_exchange", exchange):
            code, text = self.pass_()
        self.assertEqual((code, self.store()), (0, tree), text)
        self.assertGreater(most[0], 2, "several at a time")
        self.assertLessEqual(most[0], ap.WRITERS)

        def there(key, wanted):                           # the bytes each of ``wanted`` ends with
            self.assertEqual([k for k in wanted if at[key].get(k) != self.s3.objects[k]], [], key)
        journal = self.journal_keys(1)
        self.assertEqual([k for k in copies if k not in journal], [])
        for key in journal:
            self.assertIn(ap.PENDING_KEY, at[key])
        there(folder + "version.json", [k for k in journal if k != folder + "version.json"])
        for key in written:
            there(key, journal)
        for key in shards:
            there(key, new)
        there(MANIFEST, new + shards)
        there(CURRENT, new + shards + [MANIFEST])

    @patch.object(ap, "READERS", 1)
    def test_a_kill_after_each_write_leaves_what_the_next_passes_put_right(self):
        """Nothing lands after the kill; what landed before it is, among writes sent together, any of them.
        These are more than 100 passes, each over the whole store: so a small one, with a set small enough to
        try every write and large enough that articles, and shards, are written together. A connection for each
        reader and writer of them all would use up a Mac's ports: so one reads at a time, and of the passes that
        put it right, one in four writes several at a time."""
        tree = self.ready(3, grown=16)
        begin, etags = dict(self.s3.objects), dict(self.s3.etags)
        self.scramble()
        self.assertEqual(self.pass_()[0], 0)
        total = self.s3.store_writes
        self.assertGreater(len([k for k in tree if k.startswith(PREFIX + "index/") and tree[k] != self.before.get(k)]), 1)
        self.assertGreater(total, 30)
        undone = 0
        for k in range(total):
            with self.subTest(after=k):
                self.s3.objects, self.s3.etags, self.s3.store_writes = dict(begin), dict(etags), 0
                self.scramble()
                self.s3.fail_after = k
                code, text = self.pass_()
                self.assertNotEqual(code, 0, text)
                self.s3.fail_after = self.s3.wait = None
                live = self.s3.objects[CURRENT]
                changed = {key for key in set(self.store()) | set(self.before)
                           if self.store().get(key) != self.before.get(key)}
                if live == self.before[CURRENT]:
                    if changed:
                        self.assertIn(ap.PENDING_KEY, self.s3.objects)
                        for key in changed & set(self.before):
                            self.assertEqual(self.s3.objects[f"{ap.version_dir(1)}replaced/{key}"], self.before[key])
                    if any(key.startswith(PREFIX + "index/") for key in changed):
                        self.assertLessEqual(set(self.set_keys(tree)), changed, "a shard lists an article not there")
                    if MANIFEST in changed:
                        self.assertEqual({key for key in tree if self.store().get(key) != tree[key]}, {CURRENT})
                else:
                    self.assertEqual(self.store(), tree)
                self.lease_passes()
                writers = ap.WRITERS if k % 4 == 0 else 1
                if ap.PENDING_KEY in self.s3.objects:
                    with patch.object(ap, "WRITERS", writers):
                        code, text = self.pass_()
                    self.assertEqual(code, 0, text)
                    undone += '"how": "undone"' in text
                    self.assertEqual(self.store(), tree if live == tree[CURRENT] else self.before, text)
                    self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
                for _ in range(2):
                    with patch.object(ap, "WRITERS", writers):
                        code, text = self.pass_()
                    self.assertEqual(code, 0, text)
                self.assertEqual(self.store(), tree)
                state = self.state()
                self.assertEqual((state["runs"]["ext-s-1"]["state"], state.get("failures", {})), ("published", {}))
                self.assertEqual([v["kind"] for v in state["versions"]], ["base", "add"])
        self.assertGreater(undone, total // 2)

    def test_one_of_several_that_fails_ends_the_lease_only_once_the_others_are_answered(self):
        tree = self.ready()
        broken, slow = self.set_keys(tree)[:2]
        self.s3.fail[("PUT", broken)] = [500] * upload_store.ATTEMPTS
        self.s3.wait = lambda method, key: 0.6 if (method, key) == ("PUT", slow) else 0.0
        there = []
        self.s3.on_put[ap.PENDING_KEY] = lambda: self.s3.on_put.__setitem__(       # the intent, then the lease's end
            ap.PENDING_KEY, lambda: there.append(slow in self.s3.objects))
        code, text = self.pass_()
        self.assertEqual(code, 3, text)
        self.assertIn(f"PUT {broken} failed after", text)
        self.assertEqual(there, [True], "it could have landed after the next pass undid the rest")
        self.assertEqual({k for k in self.store() if k.startswith(PREFIX + "index/") or k in (MANIFEST, CURRENT)
                          if self.store()[k] != self.before[k]}, set(), "no later write was begun")
        self.s3.wait = None
        code, text = self.pass_()                          # with no wait: the lease was ended
        self.assertEqual(code, 0, text)
        self.assertIn('"how": "undone"', text)
        self.assertEqual(self.store(), self.before)
        self.assertEqual(self.pass_()[0], 0)
        self.assertEqual(self.store(), tree)

    def test_no_write_is_begun_after_one_failed(self):
        tree = self.ready()
        broken = self.set_keys(tree)[0]
        self.s3.fail[("PUT", broken)] = [403]
        self.s3.wait = lambda method, key: 0.05 if method == "PUT" and key != broken else 0.0
        with patch.object(ap, "WRITERS", 3):
            code, text = self.pass_()
        self.assertEqual(code, 3, text)
        self.assertLessEqual(len([k for m, k in self.s3.log if m == "PUT" and k in self.set_keys(tree)]), 3)

    def mac(self) -> tuple[int, str]:
        with patch.object(ap, "prompt_secret", lambda _text: TOKEN):
            return self.tool("publish", "--execute", env={k: v for k, v in self.env.items() if k != ap.TOKEN_VAR})

    def test_no_write_is_tried_again_after_another_failed(self):
        """Nobody renews the lease once a write has failed: a second attempt of another write, sent then,
        could land after the lease ended and the next pass undid this publish."""
        tree = self.ready()
        broken, slow = self.set_keys(tree)[:2]
        for publish in (self.pass_, self.mac):
            with self.subTest(publish.__name__):
                self.s3.log.clear()
                self.s3.fail = {("PUT", broken): [403], ("PUT", slow): [500]}
                sent = threading.Event()             # the one fails only once the other is on its way

                def wait(method, key):
                    if (method, key) == ("PUT", slow):
                        sent.set()
                        return 0.5
                    if (method, key) == ("PUT", broken):
                        sent.wait(5)
                    return 0.0
                self.s3.wait = wait
                with patch.object(ap, "WRITERS", 2):
                    code, text = publish()
                self.assertEqual(code, 3, text)
                self.assertIn("403", text)
                self.assertEqual(self.s3.log.count(("PUT", slow)), 1)
                self.s3.wait = None
                code, text = self.tool("recover", "--execute")
                self.assertEqual((code, self.store()), (0, self.before), text)

    def test_an_attempt_waits_for_a_lease_that_outlasts_it(self):
        """The first attempt of a write fails slowly, and the lease has less left than one attempt may
        take: the next is sent once the publisher's own thread has renewed it."""
        tree = self.ready()
        slow = self.set_keys(tree)[0]
        real, left = ConditionalS3.handle, []

        def handle(s3, request):
            if (request.command, request.path) == ("PUT", f"/{s3.bucket}/{slow}"):
                if not left:
                    self.lease_passes(ap.LEASE_SECONDS - upload_store.TIMEOUT_SECONDS + 20)
                left.append(ap.lease_end(json.loads(s3.objects[ap.PENDING_KEY])) - self.now[0])
            return real(s3, request)
        self.s3.fail[("PUT", slow)] = [500]
        with patch.object(ConditionalS3, "handle", handle):
            code, text = self.mac()
        self.assertEqual((code, self.store()), (0, tree), text)
        self.assertEqual(len(left), 2)
        self.assertGreaterEqual(left[1], upload_store.TIMEOUT_SECONDS)

    def test_the_clock_that_runs_out_among_several_begins_no_more_and_the_pass_is_undone(self):
        tree = self.ready()
        now, clock = self.moving()
        first = self.set_keys(tree)[0]
        self.s3.wait = lambda method, key: 0.03 if method == "PUT" and key != first else 0.0
        self.s3.on_put[first] = lambda: now.__setitem__(0, 95.0)
        with patch.object(ap, "WRITERS", 3):
            code, text = self.pass_(clock=clock)
        self.assertEqual(code, 3, text)
        self.assertIn("short of time", text)
        self.assertLessEqual(len([k for m, k in self.s3.log if m == "PUT" and k in self.set_keys(tree)]), 5)
        self.assertEqual(self.s3.objects[CURRENT], self.before[CURRENT])
        self.assertIn('"how": "undone"', self.pass_()[1])
        self.assertEqual(self.store(), self.before)

    def test_a_lease_that_passes_among_several_stops_every_one_of_them(self):
        """Two articles are on their way when the clock jumps past the lease (a laptop that slept): one
        lands, the other's first attempt failed. Nothing is sent after that, by any thread, the
        retry included."""
        tree = self.ready()
        first, retried = self.set_keys(tree)[:2]
        self.s3.fail[("PUT", retried)] = [500]
        sent, passed, late = threading.Event(), threading.Event(), []
        real = ConditionalS3.handle

        def handle(s3, request):
            if request.command in ("PUT", "DELETE") and passed.is_set():
                late.append(request.path)
            if request.command == "PUT" and request.path == f"/{s3.bucket}/{retried}":
                sent.set()
                passed.wait(5)
            return real(s3, request)

        def land():
            sent.wait(5)
            self.lease_passes(ap.LEASE_SECONDS + 1)
            passed.set()
        self.s3.on_put[first] = land
        with patch.object(ConditionalS3, "handle", handle), patch.object(ap, "WRITERS", 2), \
                patch.object(ap, "prompt_secret", lambda _text: TOKEN):
            code, text = self.tool("publish", "--execute", env={k: v for k, v in self.env.items() if k != ap.TOKEN_VAR})
        self.assertEqual(code, ap.EXIT_MISMATCH, text)
        self.assertIn("lease ended at", text)
        self.assertTrue(passed.is_set())
        self.assertEqual((late, retried in self.s3.objects), ([], False))
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        code, text = self.tool("recover", "--execute")
        self.assertEqual((code, self.store()), (0, self.before), text)

    def test_the_lease_is_renewed_while_several_are_written_and_a_refused_renewal_stops_them(self):
        tree = self.ready()
        self.s3.wait = lambda method, key: 0.02 if method == "PUT" else 0.0
        env = {k: v for k, v in self.env.items() if k != ap.TOKEN_VAR}
        first = self.set_keys(tree)[0]
        # renewed: 80 s pass at each of three writes, more than one lease in all; the two articles may
        # land before the publisher's own thread looks at its clock again
        for key in self.set_keys(tree)[:2] + [MANIFEST]:
            self.s3.on_put[key] = lambda: self.lease_passes(80)
        with patch.object(ap, "prompt_secret", lambda _text: TOKEN):
            code, text = self.tool("publish", "--execute", env=env)
            self.assertEqual((code, self.store()), (0, tree), text)
            self.assertEqual(self.tool("rollback", "--to", "0", "--execute")[0], 0)
            self.assertEqual(self.tool("forget", "--run", "ext-s-1", "--execute")[0], 0)
            # refused: another tool's pending.json is there when it is due
            theirs = []

            def take_over():
                pending = json.loads(self.s3.objects[ap.PENDING_KEY])
                theirs.append(ap.canonical({**pending, "lease_holder": "another tool"}))
                self.s3.put_object(ap.PENDING_KEY, theirs[0])
                self.lease_passes(ap.LEASE_RENEW_SECONDS)
            self.s3.on_put[first] = take_over
            # each article takes long enough that the renewal is due, asked for and refused before the last of them,
            # however slow the machine is
            articles = set(self.set_keys(tree))
            self.s3.wait = lambda method, key: 0.4 if method == "PUT" and key in articles else 0.0
            with patch.object(ap, "WRITERS", 2):
                code, text = self.tool("publish", "--execute", env=env)
        self.assertEqual(code, ap.EXIT_MISMATCH, text)
        self.assertIn("another tool took the publish over", text)
        self.assertEqual(self.s3.objects[ap.PENDING_KEY], theirs[0], "the publisher does not touch the other's intent")
        self.assertEqual(self.s3.objects[CURRENT], self.before[CURRENT])
        self.assertLess(len(set(self.set_keys(tree)) & set(self.s3.objects)), 10)

    def test_a_thread_goes_by_the_lease_the_bucket_holds_not_the_one_being_asked_for(self):
        """While a renewal is on its way the other threads write on under the lease they know they have."""
        self.ready(1)
        self.s3.put_object(ap.PENDING_KEY, b"{}")
        bucket = upload_store.Bucket(upload_store.loopback_endpoint(self.s3.endpoint), s3_tests.BUCKET,
                                     upload_store.load_credentials(None, self.env), sleep=lambda _s: None, tls=None)
        self.addCleanup(bucket.close)
        store = ap.Store(bucket, upload_store.Console(io.StringIO(), io.StringIO()))
        journal = ap.Journal(ap.empty_state(), None, {}, ap.md5_hex(b"{}"))
        lease = ap.Lease("a test")
        with self.assertRaises(ap.LeaseLost):
            lease.held()                                   # not taken yet
        lease.take(store, journal, {"schema": ap.PENDING_SCHEMA}, new=False)
        lease.held()
        seen = []

        def asked():
            for later in (0, ap.LEASE_SECONDS - ap.LEASE_RENEW_SECONDS):
                self.now[0] += later
                try:
                    lease.held()
                    seen.append("held")
                except ap.LeaseLost:
                    seen.append("ended")
        self.now[0] += ap.LEASE_RENEW_SECONDS
        self.s3.before_put[ap.PENDING_KEY] = asked
        lease.check()
        self.assertEqual(seen, ["held", "ended"])
        lease.held()                                       # the renewal is answered: it has the new one
        lease.release()
        with self.assertRaises(ap.LeaseLost):
            lease.held()

    def test_a_publisher_interrupted_among_several_writes_leaves_its_lease_to_pass(self):
        """A Ctrl-C on the Mac: a write may still land, so the lease is not ended, and nobody may
        undo the publish until it has passed."""
        tree = self.ready()
        slow = self.set_keys(tree)[-1]
        self.s3.wait = lambda method, key: 0.3 if (method, key) == ("PUT", slow) else 0.0
        real = upload_store.Console.say

        def say(console, text=""):
            if text.startswith(f"put       {PREFIX}articles/"):
                raise KeyboardInterrupt
            return real(console, text)
        with patch.object(upload_store.Console, "say", say), self.assertRaises(KeyboardInterrupt):
            self.pass_()
        self.assertGreater(ap.lease_end(json.loads(self.s3.objects[ap.PENDING_KEY])), self.now[0])
        self.assertEqual(self.pass_()[0], ap.EXIT_PUBLISH_RUNNING)
        time.sleep(0.4)
        self.s3.wait = None
        self.lease_passes()
        self.assertIn('"how": "undone"', self.pass_()[1])
        self.assertEqual(self.store(), self.before)

    def test_a_write_no_thread_made_is_never_taken_as_made(self):
        self.ready()
        with patch.object(ap.Store, "writing", side_effect=RuntimeError("no connection (test)")), \
                patch.object(threading, "excepthook", lambda _args: None):
            code, text = self.pass_()
        self.assertEqual(code, 3, text)
        self.assertIn("writes were not made", text)
        self.assertEqual(self.store(), self.before)

    def test_the_writes_counted_are_the_writes_made(self):
        self.ready()
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        since_the_intent = self.s3.writes()[self.s3.writes().index(("PUT", ap.PENDING_KEY)):]
        self.assertEqual(int(re.search(r"written   (\d+) writes", text)[1]), len(since_the_intent))

    def test_a_ten_article_set_is_written_several_times_faster_than_one_write_at_a_time(self):
        tree = self.ready()
        begin, etags, took = dict(self.s3.objects), dict(self.s3.etags), {}
        # A write waits far longer than any machine takes to prepare it: what is compared is the waiting.
        self.s3.wait = lambda method, _key: 0.12 if method in ("PUT", "DELETE") else 0.0
        for writers in (1, ap.WRITERS):
            self.s3.objects, self.s3.etags = dict(begin), dict(etags)
            with patch.object(ap, "WRITERS", writers):
                code, text = self.pass_()
            self.assertEqual((code, self.store()), (0, tree), text)
            took[writers] = float(re.search(r"writes in ([0-9.]+) s", text)[1])
        print(f"\n  a ten-article set at 120 ms a write: one at a time {took[1]:.1f} s, "
              f"{ap.WRITERS} at a time {took[ap.WRITERS]:.1f} s")
        self.assertGreater(took[1], 2 * took[ap.WRITERS])


class UndoneRunTests(ManyCase):
    """A set whose publish was undone is counted as failing, so that the others get their turn."""

    def run_out_of_time(self, run: str) -> None:
        """A pass whose clock runs short as the first article of ``run``'s set lands, and the next, which
        undoes what it wrote."""
        now, clock = self.moving()
        page = json.loads((self.sets[run] / "sources.jsonl").read_text().splitlines()[0])["pageid"]
        self.s3.on_put[f"{PREFIX}articles/{page}.json"] = lambda: now.__setitem__(0, 95.0)
        code, text = self.pass_(clock=clock)
        self.assertEqual(code, 3, text)
        self.assertIn("short of time", text)
        self.assertEqual(self.s3.on_put, {}, f"{run} is the one it tried")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"how": "undone"', text)

    def test_a_set_that_runs_out_of_time_while_writing_is_tried_after_the_others(self):
        self.done_sets(3)
        with patch.object(ap, "SETS_PER_PASS", 1):
            self.run_out_of_time("ext-s-1")
            failure = self.state()["failures"]["ext-s-1"]
            self.assertEqual((failure["count"], failure["unpublished"]), (1, True))
            self.assertIn("FAILING, 1 pass(es) in a row", self.tool("status")[1])
            for run in ("ext-s-2", "ext-s-3"):
                code, text = self.pass_()
                self.assertEqual(code, 0, text)
                self.assertIn(f'"run": "{run}"', text)
            self.run_out_of_time("ext-s-1")          # its turn again, and too slow again
            self.assertEqual(self.state()["failures"]["ext-s-1"]["count"], 2, "though it was fetched in between")
            code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"run": "ext-s-1"', text)
        self.assertEqual(self.state()["failures"], {}, "published: nothing is counted any more")

    def test_a_publish_killed_after_its_record_is_listed_once(self):
        """state.json is saved and pending.json not deleted: the next pass finishes the publish again. Two
        entries for one version made a later drop of another run add the same set twice, and refuse."""
        self.done_sets(2)
        with patch.object(ap, "SETS_PER_PASS", 1):
            self.s3.fail[("DELETE", ap.PENDING_KEY)] = [500] * upload_store.ATTEMPTS
            self.assertEqual(self.pass_()[0], 3)
            self.lease_passes()
            self.assertIn('"how": "finished"', self.pass_()[1])
            self.assertEqual(self.pass_()[0], 0)
        self.assertEqual([v["version"] for v in self.state()["versions"]], [0, 1, 2])
        code, text = self.tool("drop", "--run", "ext-s-2", "--execute")
        self.assertEqual((code, self.store()), (0, self.tree_with(FIX.base, ["ext-s-1"])), text)

    def test_a_failed_fetch_in_between_keeps_the_count_of_an_undone_publish(self):
        self.done_sets(1)
        self.run_out_of_time("ext-s-1")
        with patch.object(ap, "fetch_candidate", side_effect=ap.Transient("the claims API is away")):
            self.pass_()
        failure = self.state()["failures"]["ext-s-1"]
        self.assertEqual((failure["count"], failure.get("unpublished")), (2, True))
        self.run_out_of_time("ext-s-1")
        self.assertEqual(self.state()["failures"]["ext-s-1"]["count"], 3, "the good fetch did not clear it")
        self.assertEqual(self.pass_()[0], 0)
        self.assertEqual(self.state()["failures"], {})

    def test_an_undone_drop_counts_no_failure(self):
        self.done_sets(1)
        self.assertEqual(self.pass_()[0], 0)
        self.s3.fail[("PUT", MANIFEST)] = [500] * upload_store.ATTEMPTS
        self.assertEqual(self.tool("drop", "--run", "ext-s-1", "--execute")[0], 3)
        self.assertIn(ap.PENDING_KEY, self.s3.objects)
        self.assertEqual(self.tool("recover", "--execute")[0], 0)
        self.assertEqual(self.state().get("failures", {}), {})
        self.assertEqual(self.state()["runs"]["ext-s-1"]["state"], "published")


class OvertakenTests(ManyCase):
    """What a publisher read at its start is no longer so when it writes its intent, or its recovery
    must tell a publish that changes nothing from a finished one."""

    def test_a_version_published_between_a_publishers_reading_and_its_intent_is_left_whole(self):
        """The Mac's publish has read state.json; a pass publishes a version; then the Mac's intent, which
        names that very version number, is accepted. It must not clear that version's journal."""
        self.done_sets(2)
        after = {}

        def overtake():
            with patch.object(ap, "SETS_PER_PASS", 1):
                after["pass"] = self.pass_()
            after["objects"] = dict(self.s3.objects)
        self.s3.before_put[ap.PENDING_KEY] = overtake
        with patch.object(ap, "prompt_secret", lambda _text: TOKEN):
            code, text = self.tool("publish", "--run", "ext-s-2", "--execute",
                                   env={k: v for k, v in self.env.items() if k != ap.TOKEN_VAR})
        self.assertEqual(after["pass"][0], 0, after["pass"][1])
        self.assertEqual(code, 2, text)
        self.assertIn("run it again", text)
        self.assertEqual(self.s3.objects, after["objects"], "the other's version and its journal, and no intent")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.store(), self.tree_with(FIX.base, ["ext-s-1", "ext-s-2"]))

    def test_a_rollback_that_changes_nothing_counts_only_from_its_version_json(self):
        """Its current.json is live from the start. Stopped before its version.json, it is undone, not
        listed as a version with no record; stopped after it, it is finished."""
        self.done_sets(1)
        self.assertEqual(self.pass_()[0], 0)
        tree = self.store()
        record = ap.version_dir(2) + "version.json"
        for broken, how, versions in ((record, "undone", [0, 1]), (MANIFEST, "finished", [0, 1, 2])):
            for recover in ("pass", "recover"):
                with self.subTest(how=how, by=recover):
                    keep = dict(self.s3.objects)
                    self.s3.fail[("PUT", broken)] = [500] * upload_store.ATTEMPTS
                    self.assertEqual(self.tool("rollback", "--to", "1", "--execute")[0], 3)
                    self.lease_passes()
                    code, text = self.pass_() if recover == "pass" else self.tool("recover", "--execute")
                    self.assertEqual(code, 0, text)
                    self.assertIn(how, text)
                    self.assertEqual([v["version"] for v in self.state()["versions"]], versions)
                    self.assertEqual((record in self.s3.objects, self.store()), (how == "finished", tree))
                    self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
                    for key in set(self.s3.objects) - set(keep):
                        del self.s3.objects[key]
                    for key, data in keep.items():
                        self.s3.put_object(key, data)


class LookUpTests(ManyCase):
    def test_runs_not_done_are_asked_about_once_a_few_at_a_time_and_nothing_is_written(self):
        runs = self.open_runs(40)
        self.assertEqual(self.pass_()[0], 0)     # the base is taken
        self.site_calls.clear()
        writes, lock, now, most = len(self.s3.writes()), threading.Lock(), [0], [0]
        real = contrib_transport.call

        def call(*args):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.002)
            with lock:
                now[0] -= 1
            return real(*args)
        with patch.object(contrib_transport, "call", call):
            code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertIn('"outcome": "idle"', text)
        self.assertEqual(sorted(self.site_calls), [f"/api/packages/{run}/claims" for run in runs])
        self.assertLessEqual(most[0], ap.LOOKUPS)
        self.assertEqual(len(self.s3.writes()), writes)

    def test_a_pass_out_of_time_for_asking_goes_on_there_next_time_and_reaches_every_run(self):
        """Each question takes 1 s of the fake clock, so a pass asks about 30 of the 100 runs (and
        those already on their way); the one done run is the last."""
        self.open_runs(99)
        self.done()
        now, clock = self.moving()
        real = contrib_transport.call

        def call(*args):
            now[0] += 1
            return real(*args)
        asked = []
        with patch.object(contrib_transport, "call", call):
            for _ in range(4):
                now[0] = 0.0
                self.enroll("ext-t-1", wave="last")
                self.site_calls.clear()
                code, text = self.pass_(clock=clock)
                self.assertEqual(code, 0, text)
                asked.append(set(self.site_calls))
                if "ext-t-1" in self.state()["runs"]:
                    break
                self.assertIn('"not_asked"', text)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "published")
        self.assertFalse(asked[0] & asked[1], "the second pass asks about others")
        self.assertEqual(self.store(), self.published_tree())

    def test_a_done_run_found_too_late_to_publish_is_the_next_passs_first_question(self):
        self.open_runs(80)
        self.done()                               # ext-t-1 sorts after every ext-o-<n>
        self.enroll("ext-t-1", wave="last")
        self.open_runs(10, wave="after", first=900)
        now, clock = self.moving()
        journal = ap.empty_state()
        journal["looked_to"] = "ext-o-075"
        self.s3.put_object(ap.STATE_KEY, ap.canonical(journal))
        real = contrib_transport.call

        def call(base, path, *args):
            now[0] += 1
            if "ext-t-1" in path:
                now[0] = 61.0                     # past the time to ask, and too late to write
            return real(base, path, *args)
        with patch.object(contrib_transport, "call", call), patch.object(ap, "LOOKUPS", 1):
            code, text = self.pass_(clock=clock)
        self.assertEqual(code, 3, text)
        self.assertIn("time budget", text)
        now[0] = 0.0
        self.site_calls.clear()
        with patch.object(ap, "LOOKUPS", 1):
            code, text = self.pass_(clock=clock)
        self.assertEqual(code, 0, text)
        self.assertEqual(self.site_calls[0], "/api/packages/ext-t-1/claims")
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "published")

    def test_one_run_whose_question_hangs_holds_up_no_other(self):
        self.open_runs(5)
        self.done()
        self.enroll("ext-t-1", wave="last")
        release = threading.Event()
        self.addCleanup(release.set)
        real = contrib_transport.call

        def call(base, path, *args):
            if "ext-o-001" in path:
                release.wait(30)
            return real(base, path, *args)
        with patch.object(contrib_transport, "call", call), patch.object(ap, "LOOKUP_GRACE_SECONDS", 0.2), \
                patch.object(ap, "SETS_PER_PASS", 1):
            code, text = self.pass_()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "published")


class SpeedTests(ManyCase):
    READ_SECONDS, ASK_SECONDS = 0.004, 0.02

    def timed(self, readers: int, lookups: int) -> float:
        real_call, real_handle = contrib_transport.call, ConditionalS3.handle

        def call(*args):
            time.sleep(self.ASK_SECONDS)
            return real_call(*args)

        def handle(s3, request):
            if request.command == "GET":
                time.sleep(self.READ_SECONDS)
            return real_handle(s3, request)
        started = time.monotonic()
        with patch.object(contrib_transport, "call", call), patch.object(ConditionalS3, "handle", handle), \
                patch.object(ap, "READERS", readers), patch.object(ap, "LOOKUPS", lookups):
            code, text = self.pass_()
        took = time.monotonic() - started
        self.assertEqual(code, 0, text)
        self.assertEqual(self.state()["runs"]["ext-t-1"]["state"], "published")
        return took

    def test_a_pass_over_a_large_store_and_many_waiting_runs_is_several_times_faster(self):
        """400 base objects at 4 ms a read and 60 runs not done at 20 ms a question: one at a time,
        as before, and then READERS and LOOKUPS at a time."""
        self.open_runs(60)
        self.done()
        self.enroll("ext-t-1", wave="last")
        self.pad_base(400)
        objects, etags = dict(self.s3.objects), dict(self.s3.etags)
        one = self.timed(1, 1)
        self.s3.objects, self.s3.etags = objects, etags
        many = self.timed(ap.READERS, ap.LOOKUPS)
        print(f"\n  one read at a time {one:.2f} s; {ap.READERS} reads and {ap.LOOKUPS} questions at a time {many:.2f} s")
        self.assertGreater(one, 2 * many)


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
