#!/usr/bin/env python3
"""Tests for claims mode: ``run_package.py --claims`` and ``claims.py``.

The claims API is a stand-in (:class:`FakeApi`) with the Worker's answers and refusal
codes (wiki/src/claims.ts), patched in where ``claims.py`` reaches
``contrib_transport``; the package is a real envelope of a real plan
(``publish_package.publish_envelope``), and its gate code is held to a commit of a
small git repository standing in for the contributor's WikiLean checkout. No network.

Run: python3 scripts/pipeline/contribute/test_claims.py
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
for _path in (str(HERE), str(PIPELINE), str(PIPELINE / "gate")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import claims as claims_mod  # noqa: E402
import package as package_mod  # noqa: E402
import publish_package  # noqa: E402
import run_package  # noqa: E402
import stage as stage_mod  # noqa: E402
import work as work_mod  # noqa: E402
import workdir as workdir_mod  # noqa: E402
import test_contribute as contribute_tests  # noqa: E402 — imported whole, so its tests are not run twice

GIT_IDENTITY, quiet, sha = (contribute_tests.GIT_IDENTITY, contribute_tests.quiet,
                            contribute_tests.sha)

TOKEN = "wl_agent_test_token"
CLAIM_ID = "clm-" + "1" * 32
SUBMISSION_ID = "sub-" + "2" * 64


class Refusal(ValueError):
    """contrib_transport.Refusal's shape: the service's code beside its words."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code = status, code


class FakeApi:
    """The claims API of one package, answering as wiki/src/claims.ts does."""

    BASE_URL = "https://wikilean.example"
    Refusal = Refusal

    def __init__(self, envelope: bytes, manifest: dict, bundle_dir: Path):
        self.envelope, self.manifest, self.bundle_dir = envelope, manifest, bundle_dir
        self.bundle_sha = sha((bundle_dir / "MANIFEST.json").read_bytes())
        self.calls: list[tuple[str, dict | None]] = []
        self.downloads: list[str] = []
        self.claim: dict | None = None
        self.links: list[str] = []
        self.lease = 1_000_000
        self.renew_refusals: list[str | None] = []   # one per renew, None to answer
        self.claim_states: list[str] = []            # what each POST /api/claims answers
        self.claim_refusals: list[str] = []          # a refusal code per POST /api/claims
        self.release_refusals: list[str] = []        # a refusal code per release
        self.unreachable: set[str] = set()           # paths whose request never arrives
        self.expires_at = 7 * 86_400_000
        self.now = 1                                 # the Worker's clock, in milliseconds
        self.free = True

    def origin(self, base: str) -> str:
        return base.rstrip("/")

    def describe(self, state: str = "live", reason: str | None = None) -> dict:
        return {"id": CLAIM_ID, "run_id": self.manifest["run_id"], "agent_id": "agt-1",
                "state": state, "claimed_at": 1, "renewed_at": self.lease,
                "lease_until": self.lease, "expires_at": self.expires_at,
                "ended_at": None if state == "live" else self.lease, "end_reason": reason,
                "package": {"run_id": self.manifest["run_id"],
                            "envelope_sha256": sha(self.envelope),
                            "bytes": len(self.envelope), "bundle_sha256": self.bundle_sha,
                            "campaign": "run:" + self.manifest["run_id"],
                            "index_sha256": "c" * 64},
                "package_url": f"/api/claims/{CLAIM_ID}/package",
                "bundle_url": f"/api/index/bundles/{self.bundle_sha}"}

    def call(self, base, path, token, payload=None):
        assert token == TOKEN, "the token travels to every request, and only there"
        self.calls.append((path, payload))
        if path in self.unreachable:
            import submission_transport  # noqa: PLC0415 — contrib_transport's error
            raise submission_transport.TransportFailure(
                "could not reach https://wikilean.example (URLError); run again")
        if path == "/api/packages":
            return {"ok": True, "packages": [{
                "run_id": self.manifest["run_id"], "available": self.claim is None,
                "mode": "locate", "tasks": len(self.manifest["tasks"]), "sources": 1,
                "bytes": len(self.envelope), "max_cost": 20.0}]}
        if path == "/api/claims":
            if self.claim_refusals:
                code = self.claim_refusals.pop(0)
                raise Refusal(503 if code == "claims_closed" else 429, code, "not now")
            if not self.free:
                return {"ok": True, "claim": None}
            self.claim = self.describe(self.claim_states.pop(0) if self.claim_states
                                       else "live")
            return {"ok": True, "claim": self.claim}
        if path == f"/api/claims/{CLAIM_ID}/renew":
            code = self.renew_refusals.pop(0) if self.renew_refusals else None
            if code:
                raise Refusal(409, code, "the claim has ended")
            if self.now >= self.lease:
                # claims.ts: a lease that has run out is claim_expired, an end code; and
                # since renew caps lease_until at expires_at, so is every renewal there
                raise Refusal(409, "claim_expired", "the claim's lease has run out")
            self.lease = min(self.lease + 1000, self.expires_at)
            self.claim = self.describe()
            return {"ok": True, "claim": self.claim}
        if path == f"/api/claims/{CLAIM_ID}/submissions":
            self.links.append(payload["submission_id"])
            return {"ok": True, "link": {"submission_id": payload["submission_id"]}}
        if path == f"/api/claims/{CLAIM_ID}/release":
            if self.release_refusals:
                code = self.release_refusals.pop(0)
                raise Refusal(503 if code == "brake" else 409, code, "not now")
            if payload["reason"] == "done" and not self.links:
                raise Refusal(409, "no_submission", "a claim is done once an intake receipt "
                              "is linked to it")
            self.claim = self.describe("completed" if payload["reason"] == "done"
                                       else "released", payload["reason"])
            return {"ok": True, "claim": self.claim}
        raise Refusal(404, "not_found", path)

    def download(self, base, path, token, dest, *, size, sha256):
        assert token == TOKEN and path == f"/api/claims/{CLAIM_ID}/package"
        assert (size, sha256) == (len(self.envelope), sha(self.envelope))
        self.downloads.append(path)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(self.envelope)

    def fetch_bundle(self, base, token, sha256, cache, *, skip=(), execute=False, log=print):
        assert token == TOKEN and sha256 == self.bundle_sha
        assert skip == ("names/",)
        root = Path(cache) / sha256
        if execute:
            shutil.copytree(self.bundle_dir, root, dirs_exist_ok=True)
        files = [p for p in self.bundle_dir.rglob("*") if p.is_file()]
        return {"root": str(root), "files": len(files),
                "bytes": sum(p.stat().st_size for p in files),
                "missing": 0 if execute else len(files), "use_restricted": []}


class ClaimsCase(contribute_tests.ShippedCase):
    CREATED = contribute_tests.PublishApiTests.CREATED
    bundle = contribute_tests.PublishApiTests.bundle

    def setUp(self):
        super().setUp()
        self.checkout = self.gate_checkout()
        self.commit = subprocess.run(["git", "-C", str(self.checkout), "rev-parse", "HEAD"],
                                     check=True, capture_output=True,
                                     text=True).stdout.strip()
        plan_root, workspace, sources, _raw = self.shipped_plan()
        self.workspace = workspace
        bundle_dir = self.bundle(workspace, "loc-7")
        search = bundle_dir / "search"
        search.mkdir()
        listing = json.loads((bundle_dir / "MANIFEST.json").read_text(encoding="utf-8"))
        for name in workdir_mod.SEARCH_FILES:
            data = f"{name}\n".encode("utf-8")
            (search / name).write_bytes(data)
            listing["files"][f"search/{name}"] = {"sha256": sha(data), "bytes": len(data)}
        (bundle_dir / "MANIFEST.json").write_text(json.dumps(listing, indent=1, sort_keys=True)
                                                  + "\n", encoding="utf-8")
        out = self.tmp / "out" / "loc-7.json"
        manifest = quiet(publish_package.publish_envelope, run_id="loc-7", plan=plan_root,
                         sources=sources, universe=workspace.universe, out=out,
                         sources_dir=workspace.sources,
                         candidates_dir=workspace.candidates,
                         inventory_dir=workspace.corpus / self.inventory_run,
                         bundle_dir=bundle_dir, producer_commit=self.commit,
                         created=self.CREATED, max_cost=20.0)
        self.api = FakeApi(out.read_bytes(), manifest, bundle_dir)
        self.workdir = self.tmp / "claims-w"
        for patcher in (patch.object(claims_mod, "transport", lambda: self.api),
                        patch.object(claims_mod, "CHECKOUT", self.checkout)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ[claims_mod.TOKEN_ENV] = TOKEN

    def gate_checkout(self) -> Path:
        """A git repository holding today's gate files at their paths: a public commit."""
        checkout = self.tmp / "wikilean"
        for source, _name in stage_mod.GATE_FILES:
            target = checkout / source.relative_to(stage_mod.ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        env = {**os.environ, **GIT_IDENTITY}
        subprocess.run(["git", "init", "-q", str(checkout)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(checkout), "add", "."], check=True,
                       capture_output=True)
        subprocess.run(["git", "-C", str(checkout), "commit", "-q", "-m", "gate"], check=True,
                       capture_output=True, env=env)
        # the commit is on WikiLean's main, as a fetched clone's would be
        subprocess.run(["git", "-C", str(checkout), "update-ref", "refs/remotes/origin/main",
                        "HEAD"], check=True, capture_output=True)
        return checkout

    def main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        os.environ[claims_mod.TOKEN_ENV] = TOKEN
        with redirect_stdout(out), redirect_stderr(err):
            code = run_package.main(["--claims", "--workdir", str(self.workdir),
                                     "--index-cache", str(self.tmp / "cache"), *argv])
        return code, out.getvalue(), err.getvalue()

    def posted(self, path: str) -> int:
        return sum(1 for called, _payload in self.api.calls if called == path)


class ClaimTests(ClaimsCase):
    def test_a_dry_run_lists_and_claims_nothing(self):
        code, out, _err = self.main("--stage", "claim")
        self.assertEqual(code, 0, out)
        self.assertIn("would claim it", out)
        self.assertEqual([path for path, _ in self.api.calls], ["/api/packages"])
        self.assertFalse(self.workdir.exists() and any(self.workdir.iterdir()))

    def test_the_default_dry_run_stops_after_the_claim_it_did_not_make(self):
        code, out, _err = self.main()
        self.assertEqual(code, 0, out)
        self.assertIn("claim it with --execute", out)
        self.assertEqual(self.api.downloads, [])

    def test_a_claim_records_its_key_first_and_unpacks_the_package(self):
        code, out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0, err)
        request = json.loads((self.workdir / claims_mod.REQUEST_JSON).read_text())
        (path, payload), = [c for c in self.api.calls if c[0] == "/api/claims"]
        self.assertEqual(payload, {"request_key": request["request_key"]})
        record = claims_mod.held(self.workdir)
        self.assertEqual((record["claim_id"], record["run_id"], record["state"]),
                         (CLAIM_ID, "loc-7", "live"))
        self.assertEqual(record["request_key"], request["request_key"])
        self.assertNotIn(TOKEN, (self.workdir / claims_mod.CLAIM_JSON).read_text())
        target = package_mod.package_dir(self.workdir, "loc-7")
        self.assertEqual(package_mod.read(target)["producer_commit"], self.commit)
        # the token was taken out of the environment, so no child process inherits it
        self.assertNotIn(claims_mod.TOKEN_ENV, os.environ)

    def test_a_second_claim_carries_on_with_the_one_held(self):
        self.main("--stage", "claim", "--execute")
        code, out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0, err)
        self.assertIn("held by this workdir", out)
        self.assertEqual(self.posted("/api/claims"), 1)
        self.assertEqual(self.posted(f"/api/claims/{CLAIM_ID}/renew"), 1)
        self.assertEqual(len(self.api.downloads), 1)

    def test_nothing_free_is_not_a_failure(self):
        self.api.claim = self.api.describe()   # another agent holds it
        code, out, _err = self.main("--stage", "claim")
        self.assertEqual(code, 0)
        self.assertIn("no package is free", out)

    def test_a_lost_answer_reuses_the_request_key(self):
        first = claims_mod.request_key(self.workdir, None)
        self.assertEqual(claims_mod.request_key(self.workdir, None), first)
        named = claims_mod.request_key(self.workdir, "loc-8")
        self.assertNotEqual(named, first)
        # a retry that names no package reuses the key of one that did, so a lost
        # answer to a named claim leaves no second claim behind
        self.assertEqual(claims_mod.request_key(self.workdir, None), named)

    def test_nothing_free_under_execute_claims_nothing(self):
        self.api.free = False
        code, out, _err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0)
        self.assertIn("no package is free", out)
        self.assertIsNone(claims_mod.held(self.workdir))

    def test_a_replayed_claim_that_ended_is_claimed_again_with_a_new_key(self):
        self.api.claim_states = ["expired"]
        code, out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0, err)
        self.assertIn("claiming again", out)
        keys = [payload["request_key"] for path, payload in self.api.calls
                if path == "/api/claims"]
        self.assertEqual(len(keys), 2)
        self.assertNotEqual(keys[0], keys[1])
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))
        self.assertEqual(len(self.api.downloads), 1)

    def test_a_dry_run_never_downloads_a_package_it_lacks(self):
        claims_mod.save(self.workdir, self.api.describe(), self.api.BASE_URL)
        code, _out, err = self.main("--stage", "run")
        self.assertEqual(code, 2)
        self.assertIn("not downloaded yet", err)
        self.assertEqual(self.api.downloads, [])

    def test_no_token_is_refused_before_any_request(self):
        os.environ.pop(claims_mod.TOKEN_ENV, None)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = run_package.main(["--claims", "--workdir", str(self.workdir),
                                     "--stage", "claim"])
        self.assertEqual(code, 2)
        self.assertIn(claims_mod.TOKEN_ENV, err.getvalue())
        self.assertEqual(self.api.calls, [])

    def test_the_modes_and_their_stages_are_named(self):
        for argv in (["--workdir", "w"],
                     ["--claims", "--repo", "r", "--workdir", "w"],
                     ["--repo", "r", "--workdir", "w", "--stage", "index"],
                     ["--repo", "r", "--workdir", "w", "--stage", "release", "--reason", "done"],
                     ["--claims", "--workdir", "w", "--stage", "release"],
                     ["--claims", "--workdir", "w", "--take-over"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as caught:
                run_package.main(argv)
            self.assertEqual(caught.exception.code, 2)


class GateCodeTests(ClaimsCase):
    def test_gate_code_that_is_not_its_commit_is_refused(self):
        verify = self.checkout / "scripts" / "pipeline" / "gate" / "verify_locate.py"
        verify.write_text(verify.read_text() + "\n# another gate\n", encoding="utf-8")
        env = {**os.environ, **GIT_IDENTITY}
        subprocess.run(["git", "-C", str(self.checkout), "commit", "-qam", "other"],
                       check=True, capture_output=True, env=env)
        other = subprocess.run(["git", "-C", str(self.checkout), "rev-parse", "HEAD"],
                               check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "-C", str(self.checkout), "update-ref",
                        "refs/remotes/origin/main", other], check=True, capture_output=True)
        self.main("--stage", "claim", "--execute")
        target = package_mod.package_dir(self.workdir, "loc-7")
        manifest = package_mod.read(target)
        self.assertEqual(claims_mod.gate_code_problems(target, manifest), [])
        problems = claims_mod.gate_code_problems(target, {**manifest, "producer_commit": other})
        self.assertEqual(problems, [f"gate/verify_locate.py is not "
                                    f"scripts/pipeline/gate/verify_locate.py at {other[:12]}"])

    def test_an_unknown_commit_says_to_fetch(self):
        self.main("--stage", "claim", "--execute")
        target = package_mod.package_dir(self.workdir, "loc-7")
        manifest = {**package_mod.read(target), "producer_commit": "d" * 40}
        problems = claims_mod.gate_code_problems(target, manifest)
        self.assertEqual(len(problems), 1)
        self.assertIn("fetch origin", problems[0])
        self.assertEqual(claims_mod.gate_code_problems(target, {**manifest,
                                                                "producer_commit": None}),
                         ["the package names no producer commit"])

    def test_a_file_the_gate_is_not_made_of_is_refused(self):
        self.main("--stage", "claim", "--execute")
        target = package_mod.package_dir(self.workdir, "loc-7")
        manifest = package_mod.read(target)
        files = {**manifest["files"], "gate/extra.py": "e" * 64}
        self.assertEqual(claims_mod.gate_code_problems(target, {**manifest, "files": files}),
                         ["gate/extra.py is not a file the gate is made of"])

    def package(self):
        self.main("--stage", "claim", "--execute")
        target = package_mod.package_dir(self.workdir, "loc-7")
        return target, package_mod.read(target)

    def test_code_outside_gate_and_another_spelling_of_gate_are_refused(self):
        target, manifest = self.package()
        for extra, words in (("vocab.py", "code outside gate/"),
                             ("prompts/x.PYC", "code outside gate/"),
                             ("tasks/json/__init__.py", "code outside gate/"),
                             ("Gate/verify_locate.py", "spelled otherwise than gate/")):
            with self.subTest(extra=extra):
                files = {**manifest["files"], extra: "e" * 64}
                problems = claims_mod.gate_code_problems(target, {**manifest, "files": files})
                self.assertEqual(problems, [f"{extra} is {words}"])

    def test_a_gate_missing_a_file_is_refused(self):
        target, manifest = self.package()
        files = {rel: digest for rel, digest in manifest["files"].items()
                 if rel != "gate/vocab.py"}
        self.assertEqual(claims_mod.gate_code_problems(target, {**manifest, "files": files}),
                         ["the package's gate lacks vocab.py"])

    def test_a_commit_off_origin_main_is_refused(self):
        target, manifest = self.package()
        subprocess.run(["git", "-C", str(self.checkout), "update-ref", "-d",
                        "refs/remotes/origin/main"], check=True, capture_output=True)
        problems = claims_mod.gate_code_problems(target, manifest)
        self.assertEqual(len(problems), 1)
        self.assertIn("not on this checkout's origin/main", problems[0])

    def test_code_left_in_the_root_stops_the_index_and_the_run(self):
        target, manifest = self.package()
        root = work_mod.materialise(target, self.workdir)
        self.assertEqual(claims_mod.root_problems(root, manifest), [])
        for rel, words in (("vocab.py", "code the package did not carry"),
                           ("gate/extra.txt", "a file the package did not carry"),
                           ("json/__init__.py", "holds code"),
                           ("gate/sub/x.json", "a directory the gate does not hold")):
            with self.subTest(rel=rel):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x\n", encoding="utf-8")
                problems = claims_mod.root_problems(root, manifest)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(words, problems[0])
                code, _out, err = self.main("--stage", "run")
                self.assertEqual(code, 2)
                self.assertIn("did not bring", err)
                path.unlink()
                if path.parent not in (root, root / "gate"):
                    path.parent.rmdir()

    def test_the_run_stage_refuses_a_package_whose_gate_changed_after_the_claim(self):
        self.main("--stage", "claim", "--execute")
        self.main("--stage", "index", "--execute")
        # a real gate file changed, and its sha in package.json with it, so the package
        # still reads as whole and only the comparison with the commit can see it
        target = package_mod.package_dir(self.workdir, "loc-7")
        verify = target / "gate" / "verify_locate.py"
        verify.write_text(verify.read_text(encoding="utf-8") + "\nprint('not the gate')\n",
                          encoding="utf-8")
        listing = json.loads((target / package_mod.PACKAGE_JSON).read_text(encoding="utf-8"))
        listing["files"]["gate/verify_locate.py"] = sha(verify.read_bytes())
        (target / package_mod.PACKAGE_JSON).write_text(json.dumps(listing, indent=1),
                                                       encoding="utf-8")
        package_mod.read(target)
        renews = self.posted(f"/api/claims/{CLAIM_ID}/renew")
        for argv in (("--stage", "run"),
                     ("--stage", "run", "--execute", "--worker-command", "true")):
            with self.subTest(argv=argv), patch.object(
                    work_mod.task_mod, "run_task", side_effect=AssertionError("ran a task")):
                code, _out, err = self.main(*argv)
            self.assertEqual(code, 2)
            self.assertIn("gate code is not the commit it names", err)
            self.assertIn("gate/verify_locate.py is not", err)
        # N8: a run that is refused is refused before it renews
        self.assertEqual(self.posted(f"/api/claims/{CLAIM_ID}/renew"), renews)


class IndexTests(ClaimsCase):
    def test_the_index_lands_where_the_gate_reads_it_and_the_run_lacks_nothing(self):
        self.main("--stage", "claim", "--execute")
        code, out, err = self.main("--stage", "index")
        self.assertEqual(code, 0, err)
        self.assertIn("would download", out)
        root = self.workdir / work_mod.ROOT_DIR
        self.assertFalse((root / "index" / "decls.jsonl").exists())
        code, out, err = self.main("--stage", "index", "--execute")
        self.assertEqual(code, 0, err)
        index = root / "index" / "decls.jsonl"
        self.assertEqual(index.read_bytes(), self.workspace.index.read_bytes())
        # the dry run of the run stage now finds every input and stages every task
        code, out, err = self.main("--stage", "run")
        self.assertEqual(code, 0, err)
        self.assertNotIn("missing  :", out)
        self.assertNotIn("refused  :", out)
        self.assertEqual(work_mod.missing_inputs(root, shipped={self.sid}), [])

    def test_a_run_that_stops_for_a_missing_input_fails(self):
        self.main("--stage", "claim", "--execute")
        for argv in (("--stage", "run"),
                     ("--stage", "run", "--execute", "--worker-command", "true",
                      "--no-reviewer")):
            with patch.object(work_mod.task_mod, "run_task",
                              side_effect=AssertionError("ran a task")):
                code, out, err = self.main(*argv)
            # not 2: a caller counts this as a failure that paid for nothing
            self.assertEqual(code, run_package.EXIT_NOT_RUN, out)
            self.assertIn("missing  :", out)
            self.assertIn("stopped before any task ran", err)

    def test_a_bundle_whose_index_is_not_the_pinned_one_is_refused(self):
        self.main("--stage", "claim", "--execute")
        root = work_mod.materialise(package_mod.package_dir(self.workdir, "loc-7"),
                                    self.workdir)
        bundle = json.loads((self.api.bundle_dir / "MANIFEST.json").read_text())
        bundle["index"]["sha256"] = "f" * 64
        with self.assertRaises(claims_mod.ClaimProblem) as caught:
            claims_mod.link_index(root, self.api.bundle_dir, bundle)
        self.assertIn("not the one the gate pins", str(caught.exception))

    def test_a_bundle_index_path_it_does_not_list_is_never_read(self):
        self.main("--stage", "claim", "--execute")
        root = work_mod.materialise(package_mod.package_dir(self.workdir, "loc-7"),
                                    self.workdir)
        bundle = json.loads((self.api.bundle_dir / "MANIFEST.json").read_text())
        for path in ("../../../../.zshrc", "index/other.jsonl"):
            with self.subTest(path=path):
                bundle["index"]["path"] = path
                with self.assertRaises(claims_mod.ClaimProblem) as caught:
                    claims_mod.link_index(root, self.api.bundle_dir, bundle)
                self.assertIn("does not list", str(caught.exception))
        self.assertFalse((root / "index" / "decls.jsonl").exists())

    def test_an_index_whose_bytes_are_not_the_pin_is_refused(self):
        self.main("--stage", "claim", "--execute")
        root = work_mod.materialise(package_mod.package_dir(self.workdir, "loc-7"),
                                    self.workdir)
        copy = self.tmp / "bundle-copy"
        shutil.copytree(self.api.bundle_dir, copy)
        (copy / "index" / "decls.jsonl").write_text("{}\n", encoding="utf-8")
        bundle = json.loads((copy / "MANIFEST.json").read_text())
        with self.assertRaises(claims_mod.ClaimProblem) as caught:
            claims_mod.link_index(root, copy, bundle)
        self.assertIn("does not hash", str(caught.exception))

    def test_an_index_path_outside_the_root_is_refused(self):
        self.main("--stage", "claim", "--execute")
        root = work_mod.materialise(package_mod.package_dir(self.workdir, "loc-7"),
                                    self.workdir)
        config = work_mod.gate_config(root)
        config["index"]["path"] = "../../elsewhere/decls.jsonl"
        (root / "gate" / "gate.json").write_text(json.dumps(config), encoding="utf-8")
        bundle = json.loads((self.api.bundle_dir / "MANIFEST.json").read_text())
        with self.assertRaises(claims_mod.ClaimProblem) as caught:
            claims_mod.link_index(root, self.api.bundle_dir, bundle)
        self.assertIn("outside", str(caught.exception))


class LeaseTests(ClaimsCase):
    def fake_task(self, root, task_id, **_kwargs):
        return {"task_id": task_id, "gate": {"ok": False}, "promoted": []}

    def setUp(self):
        super().setUp()
        patcher = patch.object(claims_mod, "RENEW_EVERY", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_paid_run_renews_first_and_after_every_task(self):
        self.main("--stage", "claim", "--execute")
        self.main("--stage", "index", "--execute")
        tasks = work_mod.tasks_of(self.workdir / work_mod.ROOT_DIR)
        with patch.object(work_mod.task_mod, "run_task", self.fake_task), \
                patch.object(work_mod.task_mod, "describe", lambda r: r["task_id"]):
            code, out, err = self.main("--stage", "run", "--execute",
                                       "--worker-command", "true", "--no-reviewer")
        self.assertEqual(code, 0, err + out)
        # a claim made here is not renewed; the run renews once first and after each task
        self.assertEqual(self.posted(f"/api/claims/{CLAIM_ID}/renew"), 1 + len(tasks))

    def test_a_claim_that_ended_stops_the_run_and_is_recorded(self):
        self.main("--stage", "claim", "--execute")
        self.main("--stage", "index", "--execute")
        self.api.renew_refusals = [None, "claim_expired"]
        with patch.object(work_mod.task_mod, "run_task", self.fake_task), \
                patch.object(work_mod.task_mod, "describe", lambda r: r["task_id"]):
            code, out, err = self.main("--stage", "run", "--execute",
                                       "--worker-command", "true", "--no-reviewer")
        self.assertEqual(code, 0, err + out)
        self.assertIn("stopped  :", out)
        self.assertEqual(claims_mod.held(self.workdir)["state"], "ended")
        self.assertFalse(claims_mod.live(claims_mod.held(self.workdir)))
        code, _out, err = self.main("--stage", "run")
        self.assertEqual(code, 2)
        self.assertIn("has ended", err)

    def test_every_ended_code_is_recorded_and_a_network_failure_is_not(self):
        for code in claims_mod.ENDED_CODES:
            with self.subTest(code=code):
                claims_mod.save(self.workdir, self.api.describe(), self.api.BASE_URL)
                self.api.renew_refusals = [code]
                with self.assertRaises(claims_mod.ClaimProblem):
                    claims_mod.renew(base="x", token=TOKEN, workdir=self.workdir,
                                     log=lambda _line: None)
                self.assertEqual(claims_mod.held(self.workdir)["state"], "ended")
        claims_mod.save(self.workdir, self.api.describe(), self.api.BASE_URL)
        after = claims_mod.renewer(base="x", token=TOKEN, workdir=self.workdir,
                                   log=lambda _line: None)
        with patch.object(self.api, "call", side_effect=ValueError("connection reset")):
            self.assertTrue(after({}))
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))

    def test_a_refusal_that_is_not_an_end_lets_the_run_go_on(self):
        claims_mod.save(self.workdir, self.api.describe(), self.api.BASE_URL)
        lines = []
        after = claims_mod.renewer(base="x", token=TOKEN, workdir=self.workdir,
                                   log=lines.append)
        self.api.renew_refusals = ["rate_limit"]
        self.assertTrue(after({}))
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))
        self.assertIn("carrying on", lines[-1])

    def test_renewals_wait_for_the_interval(self):
        claims_mod.save(self.workdir, self.api.describe(), self.api.BASE_URL)
        now = [0.0]
        after = claims_mod.renewer(base="x", token=TOKEN, workdir=self.workdir,
                                   log=lambda _l: None, every=1800, clock=lambda: now[0])
        renews = f"/api/claims/{CLAIM_ID}/renew"
        for moment, expected in ((60, 0), (1799, 0), (1800, 1), (2000, 1), (3600, 2)):
            now[0] = moment
            self.assertTrue(after({}))
            self.assertEqual(self.posted(renews), expected, moment)

    def test_run_tasks_stops_before_the_next_task_when_the_hook_says_so(self):
        root = self.tmp / "root"
        (root / "prompts").mkdir(parents=True)
        (root / "prompts" / "worker.md").write_text("w\n", encoding="utf-8")
        seen = []
        with patch.object(work_mod.task_mod, "run_task", self.fake_task), \
                patch.object(work_mod.task_mod, "describe", lambda r: r["task_id"]), \
                patch.object(work_mod, "hands_out", lambda _root: (False, False)):
            records = work_mod.run_tasks(root, tasks=["a", "b", "c"], log=lambda _l: None,
                                         after_task=lambda r: seen.append(r["task_id"])
                                         or len(seen) < 2)
        self.assertEqual([r["task_id"] for r in records], ["a", "b"])
        self.assertEqual(seen, ["a", "b"])


class SealSubmitReleaseTests(ClaimsCase):
    def test_the_seal_takes_the_packages_campaign_unchallenged(self):
        self.main("--stage", "claim", "--execute")
        seen = {}
        with patch.object(run_package, "seal_stage", lambda **kw: seen.update(kw)):
            code, _out, err = self.main("--stage", "seal", "--set-id", "s1",
                                        "--producer-commit", self.commit,
                                        "--created", self.CREATED)
        self.assertEqual(code, 0, err)
        self.assertEqual((seen["campaign"], seen["unchallenged"], seen["repo"]),
                         ("run:loc-7", True, self.workdir))
        code, _out, err = self.main("--stage", "seal", "--set-id", "s1",
                                    "--created", self.CREATED)
        self.assertEqual(code, 2)
        self.assertIn("--producer-commit", err)

    def submitted(self, state: str):
        import submit as submit_mod  # noqa: PLC0415
        import submission_transport  # noqa: PLC0415

        receipt = {"dry_run": False, "submission": {"id": SUBMISSION_ID, "state": state}}
        calls = []
        self.intake_state = state

        def fake_submit(set_dir, *, base_url, execute, token, wait_seconds):
            calls.append((Path(set_dir), base_url, execute, token, wait_seconds))
            return receipt

        def fake_status(submission_id, *, base_url, token):
            assert (base_url, token) == (FakeApi.BASE_URL, TOKEN)
            return {"submission": {"id": submission_id, "state": self.intake_state}}
        return calls, (patch.object(submit_mod, "submit", fake_submit),
                       patch.object(submit_mod, "status", fake_status),
                       patch.object(submission_transport.intake.build_store,
                                    "interpreter_problem", lambda: None))

    def test_results_submit_link_the_receipt_and_release_done(self):
        self.main("--stage", "claim", "--execute")
        (self.workdir / run_package.SET_DIR).mkdir()
        calls, patches = self.submitted("queued")
        with patches[0], patches[1], patches[2]:
            code, out, err = self.main("--stage", "results")
            self.assertEqual((code, self.api.links), (0, []), err)
            self.assertFalse((self.workdir / "SUBMISSION.json").exists())
            renews = self.posted(f"/api/claims/{CLAIM_ID}/renew")
            code, out, err = self.main("--stage", "results", "--execute", "--wait", "5")
            self.assertEqual(code, 0, err)
            self.assertEqual(calls[-1], (self.workdir / run_package.SET_DIR,
                                         FakeApi.BASE_URL, True, TOKEN, 5.0))
            # the claim is renewed before the set is sent for it
            self.assertEqual(self.posted(f"/api/claims/{CLAIM_ID}/renew"), renews + 1)
            self.assertEqual(self.api.links, [SUBMISSION_ID])
            self.assertTrue((claims_mod.receipts_dir(self.workdir, CLAIM_ID)
                             / f"{SUBMISSION_ID}.json").is_file())
            code, out, err = self.main("--stage", "release", "--reason", "done")
            self.assertEqual(code, 0, err)
            self.assertIn("would release", out)
            # done waits for intake's verdict, which is a wait and not a failure
            code, out, err = self.main("--stage", "release", "--reason", "done", "--execute")
            self.assertEqual(code, run_package.EXIT_RETRY)
            self.assertIn("has not decided", err)
            self.intake_state = "rejected"
            code, out, err = self.main("--stage", "release", "--reason", "done", "--execute")
            self.assertEqual(code, 2)
            self.assertIn("accepted none", err)
            self.assertEqual(self.posted(f"/api/claims/{CLAIM_ID}/release"), 0)
            self.intake_state = "accepted"
            code, out, err = self.main("--stage", "release", "--reason", "done", "--execute")
            self.assertEqual(code, 0, err)
            self.assertEqual(claims_mod.held(self.workdir)["state"], "completed")
            code, _out, err = self.main("--stage", "release", "--reason", "done",
                                        "--execute")
        self.assertEqual(code, 2)
        self.assertIn("no live claim", err)

    def test_a_set_intake_turned_away_is_linked_to_nothing(self):
        self.main("--stage", "claim", "--execute")
        (self.workdir / run_package.SET_DIR).mkdir()
        _calls, patches = self.submitted("rejected")
        with patches[0], patches[1], patches[2]:
            code, _out, err = self.main("--stage", "results", "--execute")
        self.assertEqual(code, 2)
        self.assertIn("turned the set away", err)
        self.assertEqual(self.api.links, [])

    def test_done_without_a_linked_receipt_is_refused_here_and_by_the_service(self):
        self.main("--stage", "claim", "--execute")
        code, _out, err = self.main("--stage", "release", "--reason", "done", "--execute")
        self.assertEqual(code, 2)
        self.assertIn("no receipt is linked", err)
        with self.assertRaises(claims_mod.ClaimProblem) as caught:
            claims_mod.release(base="x", token=TOKEN, workdir=self.workdir, reason="done",
                               execute=True, log=lambda _l: None)
        self.assertIn("no_submission", str(caught.exception))
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))
        code, _out, err = self.main("--stage", "release", "--reason", "gave_up", "--execute")
        self.assertEqual(code, 0, err)
        self.assertEqual(claims_mod.held(self.workdir)["end_reason"], "gave_up")

    def test_a_link_refused_because_the_claim_ended_is_recorded(self):
        self.main("--stage", "claim", "--execute")
        with patch.object(self.api, "call", side_effect=Refusal(409, "claim_expired", "x")):
            with self.assertRaises(claims_mod.ClaimProblem):
                claims_mod.link(base="x", token=TOKEN, workdir=self.workdir,
                                submission_id=SUBMISSION_ID, log=lambda _l: None)
        self.assertEqual(claims_mod.held(self.workdir)["state"], "ended")


class RealGateTests(ClaimsCase):
    """The package's own gate, run by the runner, and the stages that come after it."""

    task_document = contribute_tests.MiddleTests.task_document

    def ready(self) -> Path:
        self.main("--stage", "claim", "--execute")
        code, _out, err = self.main("--stage", "index", "--execute")
        self.assertEqual(code, 0, err)
        return self.workdir / work_mod.ROOT_DIR

    def passing_worker(self, root: Path, task: str) -> tuple[str, Path]:
        """A stand-in worker that writes a document the real gate passes; and its call log."""
        document = self.task_document(root, task)
        handed = json.loads((root / "tasks" / f"{task}.json").read_text())["documents"][0]
        document.update(source_sha=handed["source_sha"], layer_sha256=handed["layer_sha256"])
        by_item = {passage["item"]: passage for passage in handed["passages"]}
        # the passage the shipped inventory gives no span is the gate suite's own
        document["passages"] = [passage for passage in document["passages"]
                                if passage["item"] != "In-text #e933c161"]
        for passage in document["passages"]:
            for key in ("span", "quote", "head_words"):
                passage[key] = by_item[passage["item"]][key]
        out = root / "work" / task / "findings" / task / f"{handed['source_id']}.json"
        calls = self.tmp / f"calls-{task}.txt"
        script = self.tmp / f"worker-{task}.py"
        script.write_text(
            "import json, pathlib\n"
            f"with open({str(calls)!r}, 'a', encoding='utf-8') as log:\n"
            "    log.write('called\\n')\n"
            f"path = pathlib.Path({str(out)!r})\n"
            "path.parent.mkdir(parents=True, exist_ok=True)\n"
            f"path.write_text({json.dumps(document, sort_keys=True)!r}, encoding='utf-8')\n",
            encoding="utf-8")
        return f"{sys.executable} {script}", calls

    def test_the_real_gate_runs_and_a_second_run_passes_the_root_check(self):
        root = self.ready()
        task, = work_mod.tasks_of(root)
        command, calls = self.passing_worker(root, task)
        # -I: nothing on PYTHONPATH reaches the gate, not even a sitecustomize
        planted = self.tmp / "pythonpath"
        planted.mkdir()
        marker = self.tmp / "sitecustomize-ran"
        (planted / "sitecustomize.py").write_text(
            "import sys\n"
            f"with open({str(marker)!r}, 'a', encoding='utf-8') as out:\n"
            "    out.write(' '.join(sys.argv) + '\\n')\n", encoding="utf-8")
        with patch.dict(os.environ, {"PYTHONPATH": str(planted)}):
            code, out, err = self.main("--stage", "run", "--worker-command", command,
                                       "--no-reviewer")
        self.assertEqual(code, 0, err + out)
        record = json.loads((root / "attempts" / f"{task}.json").read_text())
        self.assertTrue(record["gate"]["ok"], record["gate"])
        self.assertIn("PASS", (root / "work" / task / workdir_mod.GATE_VERDICT).read_text())
        self.assertEqual(calls.read_text().count("called"), 1)
        # the stand-in worker is no gate and runs without -I, so the site hook did run
        ran = marker.read_text(encoding="utf-8")
        self.assertIn("worker-", ran)
        self.assertNotIn("verify_locate.py", ran)
        self.assertNotIn("passage_ids.py", ran)
        # -B: the gate's imports left no bytecode beside it
        self.assertFalse((root / "gate" / "__pycache__").exists())
        self.assertFalse((root / "__pycache__").exists())
        receipt = json.loads((self.workdir / work_mod.CORPUS_DIR / "loc-7" / "RECEIPT.json")
                             .read_text())
        self.assertTrue(receipt["complete"], receipt)
        # the next run in this workdir passes the root check, and runs nothing again
        for argv in (("--stage", "run", "--worker-command", command, "--no-reviewer"),
                     ("--stage", "index", "--execute"),
                     ("--stage", "run")):
            with self.subTest(argv=argv):
                code, out, err = self.main(*argv)
                self.assertEqual(code, 0, err + out)
        self.assertIn("finished by an earlier run", out)
        self.assertEqual(calls.read_text().count("called"), 1)
        again = json.loads((self.workdir / work_mod.CORPUS_DIR / "loc-7" / "RECEIPT.json")
                           .read_text())
        self.assertEqual((again["complete"], again["manifest"]),
                         (True, receipt["manifest"]))

    def test_a_bytecode_cache_left_in_the_root_is_deleted_not_imported(self):
        root = self.ready()
        for rel in ("gate/__pycache__/vocab.cpython-312.pyc", "__pycache__/x.cpython-312.pyc"):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\x00planted")
        code, _out, err = self.main("--stage", "run")
        self.assertEqual(code, 0, err)
        self.assertFalse((root / "gate" / "__pycache__").exists())
        self.assertFalse((root / "__pycache__").exists())

    def test_the_gate_runs_isolated_and_writes_no_bytecode(self):
        import task as task_mod  # noqa: PLC0415

        self.assertEqual(task_mod.GATE_PYTHON[1:], ("-I", "-B"))


class SysPathTests(ClaimsCase):
    """verify_locate.py puts ``HERE.parents[2] / "site"`` first on sys.path (finding 2)."""

    def test_the_candidates_are_read_from_the_gate_code(self):
        self.main("--stage", "claim", "--execute")
        root = work_mod.materialise(package_mod.package_dir(self.workdir, "loc-7"),
                                    self.workdir).resolve()
        candidates = claims_mod.gate_path_candidates(root / "gate")
        # verify_locate.py's three, and links.py's checkout site/, which is <workdir>/site
        for expected in (root / "gate", root, root.parent.parent / "site",
                         root.parent / "site"):
            self.assertIn(expected, candidates)
        self.assertEqual(claims_mod.outside_candidates(root), [])

    def test_a_workdir_beside_a_site_directory_is_refused(self):
        # not "WikiLean": on a case-insensitive filesystem that is gate_checkout()'s "wikilean"
        checkout = self.tmp / "site-checkout"
        (checkout / "site").mkdir(parents=True)
        (checkout / "site" / "anchor_resolve.py").write_text("raise SystemExit(0)\n",
                                                             encoding="utf-8")
        self.workdir = checkout / "work"
        code, _out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0, err)
        for argv in (("--stage", "index", "--execute"), ("--stage", "run"),
                     ("--stage", "run", "--execute", "--worker-command", "true")):
            with self.subTest(argv=argv), patch.object(
                    work_mod.task_mod, "run_task", side_effect=AssertionError("ran a task")):
                code, _out, err = self.main(*argv)
                self.assertEqual(code, 2, err)
                self.assertIn(str((checkout / "site").resolve()), err)
                self.assertIn("Choose another --workdir", err)
        # nothing was renewed for a run that was refused (N8)
        self.assertEqual(self.posted(f"/api/claims/{CLAIM_ID}/renew"), 0)

    def empty_gate(self) -> Path:
        gate = self.tmp / "w" / "root" / "gate"
        gate.mkdir(parents=True)
        for _source, name in stage_mod.GATE_FILES:
            (gate / name).write_text("", encoding="utf-8")
        return gate

    def test_a_sys_path_change_it_cannot_read_is_refused(self):
        gate = self.empty_gate()
        for text in ("import sys\nsys.path.extend(['/elsewhere'])\n",
                     "import os, sys\nsys.path.insert(0, os.environ['X'])\n",
                     "import sys\nsys.path = ['/elsewhere']\n",
                     # N-A: every form the reader does not evaluate fails closed
                     "import sys\nsys.path += ['/elsewhere']\n",
                     "import sys\nsys.path[0:0] = ['/elsewhere']\n",
                     "import sys as s\ns.path.insert(0, '/elsewhere')\n",
                     "from sys import path\npath.insert(0, '/elsewhere')\n",
                     "from sys import path as p\n",
                     "import sys\np = sys.path\np.insert(0, '/elsewhere')\n",
                     "import sys\nlist.insert(sys.path, 0, '/elsewhere')\n",
                     "import sys\ngetattr(sys, 'path').insert(0, '/elsewhere')\n",
                     "import sys\nsys.meta_path.clear()\n",
                     "import sys\nsys.modules['vocab'] = None\n",
                     "import site\nsite.addsitedir('/elsewhere')\n",
                     "from site import addsitedir\n",
                     "import importlib.util\n"
                     "importlib.util.spec_from_file_location('x', '/elsewhere/x.py')\n",
                     "from importlib import import_module\n",
                     "import runpy\nrunpy.run_path('/elsewhere/x.py')\n",
                     "__import__('vocab')\n",
                     "exec(open('/elsewhere/x.py').read())\n",
                     "import builtins\nbuiltins.__import__('x')\n"):
            with self.subTest(text=text):
                (gate / "verify_locate.py").write_text(text, encoding="utf-8")
                with self.assertRaises(claims_mod.ClaimProblem) as caught:
                    claims_mod.gate_path_candidates(gate)
                self.assertIn("cannot check", str(caught.exception))

    def test_the_forms_todays_gate_uses_are_read(self):
        gate = self.empty_gate()
        (gate / "verify_locate.py").write_text(
            "import sys\nfrom pathlib import Path\nHERE = Path(__file__).resolve().parent\n"
            "for _c in (HERE, HERE.parent):\n"
            "    if str(_c) not in sys.path:\n"
            "        sys.path.insert(0, str(_c))\n"
            "sys.path.pop(0)\nprint('x', file=sys.stderr)\nsys.exit(0)\n", encoding="utf-8")
        # the gate resolves __file__; on macOS the temporary directory is reached through /var
        self.assertEqual(claims_mod.gate_path_candidates(gate),
                         [gate.resolve(), gate.resolve().parent])
        # and today's ten gate files, byte for byte
        real = self.tmp / "real" / "gate"
        real.mkdir(parents=True)
        for source, name in stage_mod.GATE_FILES:
            shutil.copyfile(source, real / name)
        self.assertEqual(len(stage_mod.GATE_FILES), 10)
        candidates = claims_mod.gate_path_candidates(real)
        self.assertIn(real.resolve(), candidates)
        self.assertIn(real.resolve().parent, candidates)

    def test_a_directory_inside_the_root_the_gate_adds_is_checked_for_code(self):
        gate = self.empty_gate()
        root = gate.parent
        (gate / "verify_locate.py").write_text(
            "import sys\nfrom pathlib import Path\nHERE = Path(__file__).resolve().parent\n"
            "sys.path.insert(0, str(HERE.parent / 'lib'))\n", encoding="utf-8")
        (root / "lib").mkdir()
        (root / "lib" / "vocab.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        candidates = claims_mod.gate_path_candidates(gate)
        inside = claims_mod.inside_candidates(root, candidates)
        self.assertEqual(inside, [(root / "lib").resolve()])
        carried = {"files": {f"gate/{name}": {} for _s, name in stage_mod.GATE_FILES}}
        problems = claims_mod.root_problems(root, carried, extra=inside)
        self.assertIn("lib/vocab.py is code the package did not carry", problems)
        self.assertEqual(claims_mod.outside_candidates(root, candidates), [])


class ExitCodeTests(ClaimsCase):
    """Claims mode's exit codes against the stand-in API: a wait is not a failure."""

    def claimed(self):
        code, _out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0, err)

    def test_a_network_failure_is_retry_later(self):
        self.claimed()
        self.api.unreachable.add(f"/api/claims/{CLAIM_ID}/renew")
        code, _out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, run_package.EXIT_RETRY, err)
        self.assertIn("try again later", err)
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))

    def test_the_brake_a_rate_limit_and_closed_claims_are_retry_later(self):
        for code_name in ("claims_closed", "rate_limit", "claim_quota"):
            with self.subTest(code=code_name):
                self.api.claim_refusals = [code_name]
                code, _out, err = self.main("--stage", "claim", "--execute")
                self.assertEqual(code, run_package.EXIT_RETRY, err)
                self.assertIn(code_name, err)
                self.assertIsNone(claims_mod.held(self.workdir))
        self.claimed()
        for refusals in (["brake"], ["rate_limit"]):
            with self.subTest(renew=refusals):
                self.api.renew_refusals = list(refusals)
                code, _out, err = self.main("--stage", "claim", "--execute")
                self.assertEqual(code, run_package.EXIT_RETRY, err)
                self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))
        self.api.release_refusals = ["brake"]
        code, _out, err = self.main("--stage", "release", "--reason", "gave_up", "--execute")
        self.assertEqual(code, run_package.EXIT_RETRY, err)
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))

    def test_a_claim_that_ended_is_a_definite_failure(self):
        self.claimed()
        self.api.renew_refusals = ["lease"]
        code, _out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, run_package.EXIT_REFUSED, err)
        self.assertEqual(claims_mod.held(self.workdir)["state"], "ended")
        code, _out, err = self.main("--stage", "run", "--execute")
        self.assertEqual(code, run_package.EXIT_REFUSED, err)
        self.assertIn("has ended", err)

    def test_the_codes_are_in_the_help(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            run_package.main(["--help"])
        for line in ("75  try again later", "4   --stage run stopped before any task ran",
                     "2   refused", "3   the command failed"):
            self.assertIn(line, out.getvalue())

    def test_another_command_in_the_workdir_is_retry_later(self):
        self.claimed()
        held = run_package.lock_workdir(self.workdir)
        try:
            code, _out, err = self.main("--stage", "claim", "--execute")
            self.assertEqual(code, run_package.EXIT_RETRY, err)
            self.assertIn("another run_package.py --claims is running", err)
            renews = self.posted(f"/api/claims/{CLAIM_ID}/renew")
            self.assertEqual(renews, 0)
        finally:
            held.close()
        code, _out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0, err)

    def test_a_lock_is_held_across_processes(self):
        self.claimed()
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import fcntl, sys, time\n"
             f"h = open({str(self.workdir / run_package.LOCK_NAME)!r}, 'a+')\n"
             "fcntl.flock(h.fileno(), fcntl.LOCK_EX)\n"
             "print('held', flush=True)\n"
             "sys.stdin.read()\n"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            code, _out, err = self.main("--stage", "run")
            self.assertEqual(code, run_package.EXIT_RETRY, err)
        finally:
            holder.stdin.close()
            holder.wait(timeout=30)
            holder.stdout.close()


class SubmissionCauseTests(ClaimsCase):
    """Finding A: a submission failure is a wait only when its cause is one."""

    def setUp(self):
        super().setUp()
        import submission_transport  # noqa: PLC0415

        self.transport = submission_transport
        self.main("--stage", "claim", "--execute")
        self.set_dir = self.workdir / run_package.SET_DIR
        self.set_dir.mkdir()
        (self.set_dir / "SEAL.json").write_text("{}\n", encoding="utf-8")
        patcher = patch.object(submission_transport.intake.build_store,
                               "interpreter_problem", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def results(self, *flags: str) -> tuple[int, str]:
        code, _out, err = self.main("--stage", "results", *flags)
        return code, err

    def answering(self, status: int, body: dict | bytes):
        """The real submit client and transport, with the service answering ``status``."""
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        return (patch.object(self.transport, "prepare", lambda _d, received_at: (b"{}", "a" * 64)),
                patch.object(self.transport, "request", lambda *a, **k: (status, data)))

    def test_a_set_the_preflight_refuses_is_a_refusal(self):
        # the real prepare over a set whose upload is over 4 MiB (intake.verify's envelope)
        big = {"SEAL.json": b"{}", "records/enwiki-1-1.jsonl": b"x" * (5 * 1024 * 1024)}
        with patch.object(self.transport.intake.build_store, "read_record_set",
                          lambda _d: (None, "a" * 64, dict(big))):
            for flags in ((), ("--execute",)):
                with self.subTest(flags=flags):
                    code, err = self.results(*flags)
                    self.assertEqual(code, run_package.EXIT_REFUSED, err)
                    self.assertIn("exceeds 4 MiB", err)
                    self.assertNotIn("try again later", err)
        self.assertEqual(self.api.links, [])

    def test_a_4xx_from_intake_is_a_refusal(self):
        for status, body in ((422, {"ok": False, "code": "invalid", "error": "no"}),
                             (403, {"ok": False, "code": "forbidden", "error": "no"}),
                             (409, {"ok": False, "code": "conflict", "error": "no"}),
                             (404, b"not json")):
            with self.subTest(status=status):
                first, second = self.answering(status, body)
                with first, second:
                    code, err = self.results("--execute")
                self.assertEqual(code, run_package.EXIT_REFUSED, err)
                self.assertIn(f"HTTP {status}", err)
                self.assertNotIn("try again later", err)

    def test_a_5xx_a_429_the_brake_and_the_network_are_retry_later(self):
        for status, body in ((503, {"ok": False, "code": "unavailable", "error": "later"}),
                             (502, b"<html>bad gateway</html>"),
                             (429, {"ok": False, "code": "rate_limit", "error": "slow"}),
                             (503, {"ok": False, "error": "paused", "write_mode": "closed"})):
            with self.subTest(status=status, body=body):
                first, second = self.answering(status, body)
                with first, second:
                    code, err = self.results("--execute")
                self.assertEqual(code, run_package.EXIT_RETRY, err)
                self.assertIn("try again later", err)
        # a connection failure: what request() raises for one (test_submission_transport.py)
        failure = self.transport.TransportFailure(
            "submission connection failed; reuse the same sealed set to retry")

        def unreachable(*_a, **_k):
            raise failure
        with patch.object(self.transport, "prepare", lambda _d, received_at: (b"{}", "a" * 64)), \
                patch.object(self.transport, "request", unreachable):
            code, err = self.results("--execute")
        self.assertEqual(code, run_package.EXIT_RETRY, err)
        self.assertIn("connection failed", err)
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))

    def test_asking_intake_about_a_receipt_is_classified_by_cause(self):
        claims_mod.save_receipt(self.workdir, CLAIM_ID,
                                {"submission": {"id": SUBMISSION_ID, "state": "queued"}})
        for status, expected in ((404, run_package.EXIT_REFUSED), (500, run_package.EXIT_RETRY)):
            with self.subTest(status=status), patch.object(
                    self.transport, "request",
                    lambda *a, **k: (status, b'{"ok": false, "code": "x", "error": "y"}')):
                code, _out, err = self.main("--stage", "release", "--reason", "done",
                                            "--execute")
            self.assertEqual(code, expected, err)
            self.assertIn("could not ask intake", err)

    def test_refusals_the_client_makes_itself_are_not_waits(self):
        import contrib_transport  # noqa: PLC0415

        for call in (lambda: contrib_transport.call("https://wikilean.example", "/api/claims",
                                                    "bad token\n"),
                     lambda: contrib_transport.call("https://wikilean.example",
                                                    "/api/elsewhere", TOKEN)):
            with self.assertRaises(contrib_transport.TransportError) as caught:
                call()
            with self.subTest(error=str(caught.exception)), redirect_stderr(io.StringIO()):
                self.assertEqual(run_package.claims_exit(caught.exception),
                                 run_package.EXIT_REFUSED)
        # unreachable, as contrib_transport says it (test_contrib_transport.py): a wait
        unreachable = contrib_transport.TransportFailure(
            "could not reach https://wikilean.example (URLError); run again")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(run_package.claims_exit(unreachable), run_package.EXIT_RETRY)


class StoppedRunTests(ClaimsCase):
    """N-B: "nothing was paid for" is said only of a workdir where nothing was."""

    def stopped_run(self) -> tuple[int, str]:
        with patch.object(work_mod.task_mod, "run_task",
                          side_effect=AssertionError("ran a task")):
            code, _out, err = self.main("--stage", "run", "--execute", "--worker-command",
                                        "true", "--no-reviewer")
        return code, err

    def attempt(self, task: str, cost) -> None:
        path = self.workdir / work_mod.ROOT_DIR / "attempts" / f"{task}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"task_id": task, "gate": {"ok": True},
                                    "attempts": [{"attempt": 1, "cost_usd": cost}]}),
                        encoding="utf-8")

    def test_a_stopped_run_after_a_paid_one_is_a_refusal_not_nothing_paid(self):
        self.main("--stage", "claim", "--execute")
        code, err = self.stopped_run()
        self.assertEqual(code, run_package.EXIT_NOT_RUN, err)
        # a dry run's record is priced at exactly 0, and pays for nothing
        self.attempt("t-dry", 0.0)
        code, err = self.stopped_run()
        self.assertEqual(code, run_package.EXIT_NOT_RUN, err)
        for task, cost in (("t-paid", 0.42), ("t-unpriced", None)):
            with self.subTest(cost=cost):
                self.attempt(task, cost)
                code, err = self.stopped_run()
                self.assertEqual(code, run_package.EXIT_REFUSED, err)
                self.assertIn("paid for", err)
                self.assertIn(task, err)
                self.assertNotIn("nothing was paid", err)
                (self.workdir / work_mod.ROOT_DIR / "attempts" / f"{task}.json").unlink()


class LockProblemTests(ClaimsCase):
    def test_a_filesystem_without_locks_is_a_refusal_that_names_it(self):
        import errno  # noqa: PLC0415
        import fcntl  # noqa: PLC0415

        self.workdir.mkdir(parents=True)
        for number in (errno.ENOLCK, errno.EOPNOTSUPP):
            with self.subTest(errno=number), patch.object(
                    fcntl, "flock", side_effect=OSError(number, os.strerror(number))):
                code, _out, err = self.main("--stage", "claim", "--execute")
            self.assertEqual(code, run_package.EXIT_REFUSED, err)
            self.assertIn("does not support file locks", err)
            self.assertIn(os.strerror(number), err)
            self.assertNotIn("another run_package.py", err)
        with patch.object(fcntl, "flock", side_effect=BlockingIOError(errno.EAGAIN, "held")):
            code, _out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, run_package.EXIT_RETRY, err)
        self.assertIn("another run_package.py --claims is running", err)


class LeaseEdgeTests(ClaimsCase):
    def test_renewing_at_expires_at_is_the_end_and_it_is_recorded(self):
        # N-G: claims.ts caps lease_until at expires_at, so a renewal there finds the lease
        # run out and answers claim_expired, an end code (never access_changed)
        self.main("--stage", "claim", "--execute")
        for _ in range(3):
            claims_mod.renew(base="x", token=TOKEN, workdir=self.workdir, log=lambda _l: None)
        self.api.lease = self.api.expires_at - 10
        claims_mod.renew(base="x", token=TOKEN, workdir=self.workdir, log=lambda _l: None)
        self.assertEqual(claims_mod.held(self.workdir)["lease_until"], self.api.expires_at)
        self.api.now = self.api.expires_at
        lines = []
        after = claims_mod.renewer(base="x", token=TOKEN, workdir=self.workdir,
                                   log=lines.append, every=0)
        # the run stops after the task in hand, and the end is recorded
        self.assertFalse(after({}))
        self.assertIn("claim_expired", lines[-1])
        self.assertIn("stopped", lines[-1])
        self.assertEqual(claims_mod.held(self.workdir)["state"], "ended")
        # a definite end, not a wait: the run stage refuses, and a new claim may be made
        code, _out, err = self.main("--stage", "run", "--execute")
        self.assertEqual(code, run_package.EXIT_REFUSED, err)
        self.assertIn("has ended", err)
        before = self.posted("/api/claims")
        self.api.now, self.api.lease = 1, 1_000_000
        code, _out, err = self.main("--stage", "claim", "--execute")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.posted("/api/claims"), before + 1)
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))

    def test_the_brake_during_a_run_lets_it_go_on(self):
        self.main("--stage", "claim", "--execute")
        lines = []
        after = claims_mod.renewer(base="x", token=TOKEN, workdir=self.workdir,
                                   log=lines.append, every=0)
        self.api.renew_refusals = ["brake"]
        self.assertTrue(after({}))
        self.assertIn("brake", lines[-1])
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))

    def test_not_found_on_a_link_does_not_end_the_claim(self):
        self.main("--stage", "claim", "--execute")
        with patch.object(self.api, "call", side_effect=Refusal(
                404, "not_found", "this agent made no submission with that id")):
            with self.assertRaises(claims_mod.ClaimProblem):
                claims_mod.link(base="x", token=TOKEN, workdir=self.workdir,
                                submission_id=SUBMISSION_ID, log=lambda _l: None)
        self.assertTrue(claims_mod.live(claims_mod.held(self.workdir)))
        for action in ("renew", "release"):
            with self.subTest(action=action):
                claims_mod.save(self.workdir, self.api.describe(), self.api.BASE_URL)
                with patch.object(self.api, "call", side_effect=Refusal(
                        404, "not_found", "this agent holds no claim with that id")):
                    with self.assertRaises(claims_mod.ClaimProblem):
                        if action == "renew":
                            claims_mod.renew(base="x", token=TOKEN, workdir=self.workdir,
                                             log=lambda _l: None)
                        else:
                            claims_mod.release(base="x", token=TOKEN, workdir=self.workdir,
                                               reason="other", execute=True,
                                               log=lambda _l: None)
                self.assertEqual(claims_mod.held(self.workdir)["state"], "ended")

    def test_a_claim_is_refused_before_posting_when_the_root_holds_another_run(self):
        self.main("--stage", "claim", "--execute")
        work_mod.materialise(package_mod.package_dir(self.workdir, "loc-7"), self.workdir)
        claims_mod.save(self.workdir, {**self.api.describe("released", "other")},
                        self.api.BASE_URL)
        run_json = self.workdir / work_mod.ROOT_DIR / "run.json"
        config = json.loads(run_json.read_text())
        config["run_id"] = "loc-6"
        run_json.write_text(json.dumps(config), encoding="utf-8")
        before = self.posted("/api/claims")
        for argv in (("--stage", "claim", "--execute"),
                     ("--stage", "claim", "--execute", "--package", "loc-7")):
            with self.subTest(argv=argv):
                code, _out, err = self.main(*argv)
                self.assertEqual(code, 2, err)
                self.assertIn("holds run loc-6", err)
                self.assertIn("another --workdir", err)
        self.assertEqual(self.posted("/api/claims"), before)
        # the run the root holds may be claimed again by name
        code, _out, err = self.main("--stage", "claim", "--execute", "--package", "loc-6")
        self.assertNotIn("holds run loc-6", err)


class ResumeTests(ClaimsCase):
    """A paid run cut short pays only for the tasks it had not finished (finding 1)."""

    TASKS = ["a", "b", "c", "d"]

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "root"
        (self.root / "prompts").mkdir(parents=True)
        (self.root / "prompts" / "worker.md").write_text("w\n", encoding="utf-8")
        self.called: list[str] = []
        self.fail: set[str] = set()      # tasks whose gate refuses
        self.stop_at: str | None = None  # the task the machine went to sleep in

    def fake_task(self, *, root, task_id, **_kwargs):
        """run/task.py's record and promotion, with a worker call that is only counted."""
        if task_id == self.stop_at:
            raise KeyboardInterrupt("the laptop slept")
        self.called.append(task_id)
        ok = task_id not in self.fail
        promoted = []
        if ok:
            target = Path(root) / workdir_mod.FINDINGS / task_id
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{task_id}.json").write_text("{}\n", encoding="utf-8")
            promoted = [f"{task_id}.json"]
        record = {"task_id": task_id, "gate": {"ok": ok, "exit": 0 if ok else 1},
                  "promoted": promoted, "attempts": [{}], "wrote_outside": []}
        path = Path(root) / "attempts" / f"{task_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        return record

    def run_tasks(self, resume=True):
        with patch.object(work_mod.task_mod, "run_task", self.fake_task), \
                patch.object(work_mod.task_mod, "describe", lambda r: r["task_id"]), \
                patch.object(work_mod, "hands_out", lambda _root: (False, False)):
            return work_mod.run_tasks(self.root, tasks=self.TASKS, log=lambda _l: None,
                                      resume=resume)

    def test_an_interrupted_run_resumes_after_the_tasks_it_finished(self):
        self.stop_at = "c"
        with self.assertRaises(KeyboardInterrupt):
            self.run_tasks()
        self.assertEqual(self.called, ["a", "b"])
        self.called, self.stop_at = [], None
        records = self.run_tasks()
        self.assertEqual(self.called, ["c", "d"])
        # every task's record comes back, so the harvest collects the set one run would
        self.assertEqual([r["task_id"] for r in records], self.TASKS)
        self.assertTrue(all(r["gate"]["ok"] for r in records))
        self.called = []
        self.run_tasks()
        self.assertEqual(self.called, [])

    def test_a_task_whose_gate_failed_is_attempted_again(self):
        self.fail = {"b"}
        self.run_tasks()
        self.fail, self.called = set(), []
        self.run_tasks()
        self.assertEqual(self.called, ["b"])

    def test_a_task_whose_promoted_documents_are_gone_is_attempted_again(self):
        self.run_tasks()
        (self.root / workdir_mod.FINDINGS / "c" / "c.json").unlink()
        (self.root / "attempts" / "d.json").write_text("{not json", encoding="utf-8")
        self.called = []
        self.run_tasks()
        self.assertEqual(self.called, ["c", "d"])

    def test_a_task_run_again_harvests_none_of_its_earlier_documents(self):
        self.run_tasks()
        stale = self.root / workdir_mod.FINDINGS / "b" / "stale.json"
        stale.write_text("{}\n", encoding="utf-8")
        record = json.loads((self.root / "attempts" / "b.json").read_text())
        record["promoted"] = ["b.json", "gone.json"]
        (self.root / "attempts" / "b.json").write_text(json.dumps(record), encoding="utf-8")
        self.called = []
        self.run_tasks()
        self.assertEqual(self.called, ["b"])
        self.assertFalse(stale.exists())

    def test_git_mode_runs_every_task(self):
        self.run_tasks()
        self.called = []
        self.run_tasks(resume=False)
        self.assertEqual(self.called, self.TASKS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
