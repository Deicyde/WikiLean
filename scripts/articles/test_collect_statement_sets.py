#!/usr/bin/env python3
"""collect_statement_sets.py: which accepted set of a done package reaches the store build.

Offline: test_extract.py's synthetic extraction package and the set a stub worker cuts
from it, behind a stand-in claims API and submissions body route. No network.

Run: python3 scripts/articles/test_collect_statement_sets.py
"""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "pipeline" / "contribute"))
sys.path.insert(0, str(HERE))

import test_extract as fixtures  # noqa: E402 — imported whole, so its tests are not run twice

import collect_statement_sets as collect_mod  # noqa: E402
import contrib_transport  # noqa: E402
import submission_transport as transport  # noqa: E402
import verify_statements  # noqa: E402

keys = fixtures.keys
CREATED = fixtures.CREATED


def body_of(files: dict[str, bytes]) -> bytes:
    return json.dumps({"schema": transport.SCHEMA, "files": {p: b.decode("utf-8") for p, b in files.items()}},
                      ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


class FakeSite:
    """GET /api/packages/<run>/claims, …/package and /api/submissions/<id>/body, as the Worker answers."""

    def __init__(self):
        self.views: dict[str, dict] = {}
        self.envelopes: dict[str, bytes] = {}
        self.bodies: dict[str, bytes] = {}

    def package(self, run: str, envelope: bytes, state: str = "done", mode: str = "extract"):
        self.envelopes[run] = envelope
        self.views[run] = {"ok": True, "package": {
            "run_id": run, "mode": mode, "state": state, "envelope_sha256": keys.sha256_bytes(envelope),
            "bytes": len(envelope)}, "claims": []}

    def claim(self, run: str, *, state="completed", end_reason="done", receipts=()) -> dict:
        claim = {"id": f"clm-{len(self.views[run]['claims']):032d}", "agent_id": "agt-1", "owner_id": "u-1",
                 "state": state, "end_reason": end_reason, "submissions": list(receipts)}
        self.views[run]["claims"].append(claim)
        return claim

    def receipt(self, body: bytes, campaign: str, state="accepted", verifier=verify_statements.VERIFIER,
                body_sha256: str | None = None) -> dict:
        sub = "sub-" + keys.sha256_bytes(body + campaign.encode() + state.encode())
        self.bodies[sub] = body
        return {"id": sub, "state": state, "body_sha256": body_sha256 or keys.sha256_bytes(body),
                "received_at": 1796950000000,
                "verdict": {"verifier": verifier, "code": "verified", "submission": {"campaign": campaign}}}

    def call(self, base, path, token, payload=None):
        run = path.split("/")[3]
        if run not in self.views:
            raise contrib_transport.Refusal(404, "not_found", "no package has that run id")
        return self.views[run]

    def download(self, base, path, token, dest, *, size, sha256):
        Path(dest).write_bytes(self.envelopes[path.split("/")[3]])

    def request(self, base, path, token, **kwargs):
        return 200, self.bodies[path.split("/")[3]]


class CollectTests(fixtures.ClaimedCase):
    def setUp(self):
        super().setUp()
        self.cut()
        code, out, err = self.seal()
        self.assertEqual(code, 0, out + err)
        self.set = self.workdir / "set"
        self.files = {p.relative_to(self.set).as_posix(): p.read_bytes()
                      for p in sorted(self.set.rglob("*")) if p.is_file()}
        self.body = body_of(self.files)
        self.site = FakeSite()
        self.site.package("ext-t-1", self.path.read_bytes())
        for patcher in (patch.object(contrib_transport, "call", self.site.call),
                        patch.object(contrib_transport, "download", self.site.download),
                        patch.object(transport, "request", self.site.request)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.out = self.tmp / "collected"

    def collect(self, runs=("ext-t-1",), takes=None) -> dict:
        with redirect_stdout(io.StringIO()):
            return collect_mod.collect(base="https://wikilean.example", token="t", runs=list(runs),
                                       out=self.out, takes=takes)

    def test_the_accepted_set_of_the_claim_released_done_is_collected_verified_and_skimmed(self):
        self.site.claim("ext-t-1", state="released", end_reason="gave_up")
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-1")])
        summary = self.collect()
        self.assertEqual(summary["refused"], [])
        [record] = summary["collected"]
        self.assertEqual((record["run_id"], record["set_id"], record["statements"]),
                         ("ext-t-1", "ext-t-1.20261210T000000Z", 6))
        for rel, data in self.files.items():
            self.assertEqual((self.out / record["set_dir"] / rel).read_bytes(), data, rel)
        skim = (self.out / "skim.md").read_text(encoding="utf-8")
        self.assertIn("Each sprocket has finitely many parts.", skim)
        self.assertIn("Article 11", skim)
        self.assertEqual(summary["build_store_args"],
                         ["--statement-set", record["set_dir"], "--producer", "ext-t-1.20261210T000000Z=u-1"])
        self.assertEqual(json.loads((self.out / "collected.json").read_text())["collected"][0]["set_id"],
                         record["set_id"])

    def test_a_package_not_done_waits(self):
        self.site.package("ext-t-1", self.path.read_bytes(), state="open")
        summary = self.collect()
        self.assertEqual((summary["collected"], summary["refused"], summary["not_done"]), ([], [], ["ext-t-1"]))

    def test_only_a_set_accepted_for_this_package_counts(self):
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-2")])
        summary = self.collect()
        self.assertEqual(summary["collected"], [])
        self.assertIn("accepted for another campaign", summary["refused"][0]["reason"])

    def test_a_record_set_verdict_or_a_rejected_set_does_not_count(self):
        self.site.claim("ext-t-1", receipts=[
            self.site.receipt(self.body, "run:ext-t-1", verifier="scripts/articles/verify_submission.py/1"),
            self.site.receipt(self.body, "run:ext-t-1", state="rejected")])
        self.assertIn("no claim released done links a set intake accepted", self.collect()["refused"][0]["reason"])

    def test_several_claims_released_done_need_a_maintainer_who_may_take_either(self):
        first = self.site.receipt(self.body, "run:ext-t-1")
        second = dict(first, id="sub-" + "d" * 64)
        self.site.bodies[second["id"]] = self.body
        self.site.claim("ext-t-1", receipts=[first])
        other = self.site.claim("ext-t-1", receipts=[second])
        reason = self.collect()["refused"][0]["reason"]
        self.assertIn("2 claims released done", reason)
        self.assertIn("--take ext-t-1=", reason)
        summary = self.collect(takes={"ext-t-1": second["id"]})
        self.assertEqual(summary["refused"], [])
        self.assertEqual((summary["collected"][0]["submission_id"], summary["collected"][0]["claim_id"]),
                         (second["id"], other["id"]))

    def test_a_junk_claim_released_done_does_not_block_the_honest_set(self):
        """CHECK2 N3 (grief.sh): a claim released done with only a rejected set, or a set
        accepted for another package, counts for nothing; the honest claim's set is collected."""
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-1", state="rejected")])
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-2")])
        honest = self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-1")])
        summary = self.collect()
        self.assertEqual(summary["refused"], [])
        self.assertEqual(summary["collected"][0]["claim_id"], honest["id"])

    def test_a_set_verified_for_another_package_than_the_one_named_is_refused(self):
        """C5: the set is held to the package collect was asked for, even if the package it
        fetched to verify against were another's (its own run check gone wrong)."""
        other = self.envelope("ext-t-2")
        self.site.package("ext-t-2", other.read_bytes())
        rows = {}
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-1")])
        real = collect_mod.intake_worker.fetch_package

        def wrong(base, token, run, into):
            rows["asked"] = run
            return real(base, token, "ext-t-2", into)

        # the set must name ext-t-2 for verify to accept it against ext-t-2's package
        files = dict(self.files)
        seal = json.loads(files["SEAL.json"])
        seal["campaign"] = "run:ext-t-2"
        seal["set_id"] = "ext-t-2.20261210T000000Z"
        files["SEAL.json"] = keys.canonical_line(seal).encode()
        self.site.views["ext-t-1"]["claims"][0]["submissions"] = [
            self.site.receipt(body_of(files), "run:ext-t-1")]
        with patch.object(collect_mod.intake_worker, "fetch_package", wrong):
            summary = self.collect()
        self.assertEqual(rows["asked"], "ext-t-1")
        self.assertEqual(summary["collected"], [])
        self.assertIn("accepted it for ext-t-2, not ext-t-1", summary["refused"][0]["reason"])

    def test_several_accepted_sets_need_take(self):
        first = self.site.receipt(self.body, "run:ext-t-1")
        second = dict(self.site.receipt(self.body, "run:ext-t-1"), id="sub-" + "e" * 64)
        self.site.bodies[second["id"]] = self.body
        self.site.claim("ext-t-1", receipts=[first, second])
        self.assertIn("--take", self.collect()["refused"][0]["reason"])
        summary = self.collect(takes={"ext-t-1": second["id"]})
        self.assertEqual(summary["collected"][0]["submission_id"], second["id"])

    def test_bytes_that_are_not_the_receipts_are_refused(self):
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-1", body_sha256="0" * 64)])
        self.assertIn("not the sha256", self.collect()["refused"][0]["reason"])

    def test_a_set_verify_statements_refuses_is_not_collected(self):
        """Accepted then, refused now (a URL in a statement, here): the check runs again."""
        rows = [json.loads(line) for line in self.files[f"statements/{self.sources[0]}.jsonl"].splitlines()]
        rows[0]["statement"] = "Sprockets turn widgets; see https://spam.example/x."
        files = dict(self.files)
        files[f"statements/{self.sources[0]}.jsonl"] = "".join(keys.canonical_line(r) for r in rows).encode()
        seal = json.loads(files["SEAL.json"])
        seal["files"][f"statements/{self.sources[0]}.jsonl"] = keys.sha256_bytes(
            files[f"statements/{self.sources[0]}.jsonl"])
        files["SEAL.json"] = keys.canonical_line(seal).encode()
        self.site.claim("ext-t-1", receipts=[self.site.receipt(body_of(files), "run:ext-t-1")])
        summary = self.collect()
        self.assertEqual(summary["collected"], [])
        self.assertIn("refuses it again: content", summary["refused"][0]["reason"])
        self.assertFalse((self.out / "sets" / "ext-t-1.20261210T000000Z").exists())

    def test_a_set_that_cannot_be_read_is_refused_and_the_rest_is_collected(self):
        """A bad body (not an envelope, or a SEAL.json that is not JSON) refuses its own
        package and names why; it no longer aborts the whole collection with exit 3."""
        files = dict(self.files)
        files["SEAL.json"] = b"{not json"
        for run, body in (("ext-t-2", b"not an envelope"), ("ext-t-3", body_of(files))):
            self.site.package(run, self.path.read_bytes())
            self.site.claim(run, receipts=[self.site.receipt(body, f"run:{run}")])
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-1")])
        summary = self.collect(runs=("ext-t-2", "ext-t-3", "ext-t-1"))
        self.assertEqual([r["run_id"] for r in summary["collected"]], ["ext-t-1"])
        self.assertEqual([r["run_id"] for r in summary["refused"]], ["ext-t-2", "ext-t-3"])
        for refused in summary["refused"]:
            self.assertIn("cannot be read as a sealed set", refused["reason"])
        with patch.dict("os.environ", {"PIPELINE_TOKEN": "t"}), redirect_stdout(io.StringIO()), \
                patch("sys.stderr", io.StringIO()):
            self.assertEqual(collect_mod.main(["--run", "ext-t-2", "--run", "ext-t-1",
                                               "--out", str(self.tmp / "again")]), 2)

    def test_a_set_id_seen_twice_refuses_both(self):
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-1")])
        summary = self.collect(runs=("ext-t-1", "ext-t-1"))
        self.assertEqual(summary["collected"], [])
        self.assertEqual(len(summary["refused"]), 2)
        self.assertTrue(all("ext-t-1.20261210T000000Z" in r["reason"] for r in summary["refused"]))
        self.assertFalse((self.out / "sets" / "ext-t-1.20261210T000000Z").exists())

    def test_a_locate_package_or_an_unknown_run_is_refused(self):
        self.site.package("ext-t-1", self.path.read_bytes(), mode="locate")
        summary = self.collect(runs=("ext-t-1", "ext-t-9"))
        self.assertIn("not an extraction package", summary["refused"][0]["reason"])
        self.assertIn("404", summary["refused"][1]["reason"])

    def test_the_command_line_needs_the_pipeline_token_and_names_refusals(self):
        with patch.dict("os.environ", {"PIPELINE_TOKEN": ""}):
            self.assertEqual(collect_mod.main(["--run", "ext-t-1", "--out", str(self.out)]), 3)
        self.site.claim("ext-t-1", receipts=[self.site.receipt(self.body, "run:ext-t-2")])
        with patch.dict("os.environ", {"PIPELINE_TOKEN": "t"}), redirect_stdout(io.StringIO()), \
                patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(collect_mod.main(["--run", "ext-t-1", "--out", str(self.out),
                                               "--base-url", "https://wikilean.example"]), 2)
        self.assertIn("refused ext-t-1", err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
