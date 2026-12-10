#!/usr/bin/env python3
"""Validate queued contributions using WikiLean's existing offline intake checker.

Operator service, not contributor software. PIPELINE_TOKEN stays on the operator
host. Each job has a short lease; only its matching digest and lease may commit
a verdict. A rejected set is never retried. This process publishes no live data.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import submission_transport as transport


def fetch_package(base_url: str, token: str, run_id: str, into: Path):
    """The extraction package a statement set names, unpacked under ``into``; or a Refusal.

    Its row from the claims API (``GET /api/packages/<run>/claims``, the pipeline
    bearer's) and its envelope from the bucket (``…/package``), downloaded against the
    sha256 and size that row records, then unpacked with every path, key and sha
    checked (``envelope.unpack``). A run with no package, or a package of another mode,
    is the set's fault and refuses it; anything the network did is a TransportError,
    which leaves the job leased and retried rather than judged.
    """
    import verify_statements  # noqa: PLC0415 — puts scripts/pipeline/contribute on sys.path
    import contrib_transport  # noqa: PLC0415
    import envelope as envelope_mod  # noqa: PLC0415

    try:
        answer = contrib_transport.call(base_url, f"/api/packages/{run_id}/claims", token)
    except contrib_transport.Refusal as exc:
        if exc.status == 404:
            return transport.intake.Refusal("package", 422, False,
                                            f"the set names campaign run:{run_id}, and no "
                                            "work package has that run")
        raise
    package = answer.get("package") if isinstance(answer.get("package"), dict) else {}
    if package.get("mode") != "extract":
        return transport.intake.Refusal("package", 422, False,
                                        f"package {run_id} is a {package.get('mode')!r} "
                                        "package; a statement set comes from an extraction "
                                        "package")
    sha, size = package.get("envelope_sha256"), package.get("bytes")
    if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)
            and isinstance(size, int) and 0 < size <= envelope_mod.MAX_ENVELOPE_BYTES):
        raise transport.TransportError(f"the claims API names no envelope for package {run_id}")
    dest = into / f"{sha}.json"
    contrib_transport.download(base_url, f"/api/packages/{run_id}/package", token, dest,
                               size=size, sha256=sha)
    target, _manifest = envelope_mod.unpack(dest.read_bytes(), into / "packages")
    return target


def process_one(*, base_url: str, token: str) -> dict:
    code, data = transport.request(base_url, "/api/submissions/claim", token, body=b"{}")
    claimed = transport.response_json(code, data)
    if "job" not in claimed:
        raise transport.TransportError("validator service returned an invalid claim")
    job = claimed["job"]
    if job is None:
        return {"ok": True, "idle": True}
    if (not isinstance(job, dict) or not isinstance(job.get("id"), str)
            or not re.fullmatch(r"sub-[0-9a-f]{64}", job["id"])
            or not isinstance(job.get("lease_id"), str)
            or not re.fullmatch(r"[0-9a-f-]{36}", job["lease_id"])
            or not isinstance(job.get("agent_id"), str)
            or not isinstance(job.get("received_at"), int)
            or not isinstance(job.get("bytes"), int) or not 1 <= job["bytes"] <= transport.MAX_BYTES
            or any(not isinstance(job.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", job[key])
                   for key in ("body_sha256", "seal_sha256"))):
        raise transport.TransportError("validator service returned an invalid claim")
    headers = {"X-Intake-Lease": job["lease_id"]}
    code, body = transport.request(base_url, f"/api/submissions/{job['id']}/body", token, headers=headers)
    if code != 200:
        transport.response_json(code, body)
        raise transport.TransportError("validator could not download the leased upload")
    if len(body) != job["bytes"] or transport.sha(body) != job["body_sha256"]:
        raise transport.TransportError("leased upload digest mismatch")
    received = datetime.fromtimestamp(job["received_at"] / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # A statement set is checked against the extraction package it names, fetched here
    # before the checker runs: the network is the transport's to fail, never a verdict.
    if not transport.statement_body(body):
        state, verdict = judge(body, job, received)
    elif (run_id := transport.upload_run(body)) is None:
        import verify_statements  # noqa: PLC0415

        state, verdict = judge(body, job, received, verifier=verify_statements.VERIFIER)
    else:
        import verify_statements  # noqa: PLC0415

        with tempfile.TemporaryDirectory(prefix="wikilean-package-") as scratch:
            package = fetch_package(base_url, token, run_id, Path(scratch))
            if isinstance(package, transport.intake.Refusal):
                state, verdict = "rejected", {"verifier": verify_statements.VERIFIER,
                                              "code": package.code,
                                              "error": package.reason[:2000], "retryable": False}
            else:
                state, verdict = judge(body, job, received, package=package,
                                       verifier=verify_statements.VERIFIER)
    payload = {"state": state, "body_sha256": job["body_sha256"],
               "seal_sha256": job["seal_sha256"], "verdict": verdict}
    code, data = transport.request(base_url, f"/api/submissions/{job['id']}/verdict", token,
                                   body=json.dumps(payload, separators=(",", ":")).encode(), headers=headers)
    result = transport.response_json(code, data)
    receipt = transport.receipt(result)
    if receipt["id"] != job["id"] or receipt["state"] != state or receipt["body_sha256"] != job["body_sha256"] or receipt["seal_sha256"] != job["seal_sha256"]:
        raise transport.TransportError("validator receipt does not match the completed job")
    return {"ok": True, "id": job["id"], "state": receipt["state"]}


def judge(body: bytes, job: dict, received: str, *, package: Path | None = None,
          verifier: str | None = None) -> tuple[str, dict]:
    """``(state, verdict)`` of one downloaded upload: the checker's answer, or a failure.

    A record set's verdict counts its records; a statement set's (``package`` given)
    counts its statements, and names verify_statements.py as its verifier.
    """
    statements = verifier is not None
    verifier = verifier or transport.intake.VERIFIER
    try:
        if package is None and not statements:
            result = transport.verify_upload(body, machine_id=job["agent_id"], received_at=received,
                                             body_sha256=job["body_sha256"], seal_sha256=job["seal_sha256"])
        else:
            result = transport.verify_upload(body, machine_id=job["agent_id"], received_at=received,
                                             body_sha256=job["body_sha256"],
                                             seal_sha256=job["seal_sha256"], package=package)
        if isinstance(result, transport.intake.Refusal):
            state = "rejected"
            verdict = {"verifier": verifier, "code": result.code,
                       "error": result.reason[:2000], "retryable": False}
        elif not statements:
            state = "accepted"
            verdict = {"verifier": verifier, "code": "verified",
                       "submission": result.submission, "records": len(result.records),
                       "files": len(result.files), "published": False}
        else:
            state = "accepted"
            verdict = {"verifier": verifier, "code": "verified",
                       "submission": result.submission,
                       "statements": result.submission["statements"],
                       "files": len(result.files), "published": False}
    except Exception as exc:
        # Unexpected checker failures are visible operational failures, not
        # mathematical rejections and not automatic repeated validation runs.
        state = "failed"
        verdict = {"verifier": verifier, "code": "validator_error",
                   "error": "intake checker failed: " + type(exc).__name__, "retryable": False}
    return state, verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default=transport.BASE_URL)
    parser.add_argument("--once", action="store_true", help="process at most one job and exit")
    parser.add_argument("--poll-seconds", type=float, default=10)
    args = parser.parse_args(argv)
    problem = transport.intake.build_store.interpreter_problem()
    if problem:
        print(problem, file=sys.stderr)
        return 3
    if not 1 <= args.poll_seconds <= 300:
        parser.error("--poll-seconds must be between 1 and 300")
    token = os.environ.get("PIPELINE_TOKEN", "")
    if not token:
        print("PIPELINE_TOKEN is required on the validator host", file=sys.stderr)
        return 3
    transport.origin(args.base_url)
    while True:
        try:
            result = process_one(base_url=args.base_url, token=token)
            if not result.get("idle") or args.once:
                print(json.dumps(result), flush=True)
            if args.once:
                return 0
            if not result.get("idle"):
                continue
        except transport.TransportError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr, flush=True)
            if args.once:
                return 2
        time.sleep(args.poll_seconds)


if __name__ == "__main__":
    sys.exit(main())
