#!/usr/bin/env python3
"""The coordinator's side of contribute mode: collect what the contributors sent back.

docs/PIPELINE.md section 3 (stage 11)::

    python3 scripts/pipeline/contribute/collect_results.py --run-id loc-7 \\
        --repo <work-repo clone> --out <dir> [--machine <id>] [--fetch]
    PIPELINE_TOKEN=... python3 scripts/pipeline/contribute/collect_results.py --api \\
        --run-id loc-7 --out <dir> [--base-url <origin>]

**With --api** the results come from the claims API rather than a work repo. The
coordinator's view of the package (``GET /api/packages/<run>/claims``) lists every claim
and the intake receipts linked to it; each *accepted* one is downloaded
(``GET /api/submissions/<id>/body``), held to the digest intake stored, unpacked, and put
through the intake contract again, with the agent as its machine and the package's
campaign and universe as its scope, so a set linked to the wrong package is refused here.
What lands under ``--out``::

    <out>/set/<submission id>/...                each accepted set, verified again
    <out>/COLLECTED.json                         what came from which claim and agent

Promotion stays the reviewed step after it (``scripts/articles/promote_submission.py``,
docs/INTAKE.md). Receipts intake has not accepted are listed and skipped.

Each machine's result lives on its own branch, so this reads it out of the fetched ref
rather than checking it out: the clone's HEAD never moves, and several machines'
results are collected in one go.

**A result is untrusted input**, even though a trusted person pushed it. Every result is
checked against its own ``RESULT.json`` (every file, by sha256, and nothing unnamed),
refused if it carries article text by name, and — when it carries a sealed record set —
put through ``scripts/articles/verify_submission.py``, the intake contract, with the
same refusal codes and HTTP statuses the submission endpoint will answer with. The
contributor ran the same function before pushing, so a refusal here is a surprise and
says so.

What lands under ``--out``::

    <out>/documents/<task-id>/<source-id>.json   every machine's documents, merged
    <out>/host/<machine-id>/...                  each machine's own records
    <out>/set/<machine-id>/...                   each sealed record set, verified
    <out>/COLLECTED.json                         what came from where

Re-gating the documents and running the tally are pipeline stages 7 and 8, which are
**TODO**; the export, stage 6, is built and reads the rows the tally will write.

Exit codes: 0 collected, 2 a result was refused, 3 the collector failed.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import results as results_mod  # noqa: E402
import workrepo  # noqa: E402

COLLECTED_JSON = "COLLECTED.json"
COLLECTED_SCHEMA = "wikilean.contribute.collected/1"


class CollectProblem(ValueError):
    """A result the coordinator refuses to take."""


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def result_dirs(repo: Path, run_id: str, machines: list[str],
                scratch: Path) -> dict[str, Path]:
    """``{machine id: directory}`` of every result for this run.

    A directory already in the working tree (a branch checked out by hand, or a clone
    with no remote) is taken as it stands; anything else is extracted from its fetched
    ref into ``scratch``.
    """
    out: dict[str, Path] = {}
    base = Path(repo) / workrepo.RESULTS / run_id
    if base.is_dir():
        for path in sorted(base.iterdir()):
            if path.is_dir() and (not machines or path.name in machines):
                out[path.name] = path
    prefix = f"{workrepo.RESULT_PREFIX}/{run_id}/"
    for branch in workrepo.branches(repo, f"{prefix}*"):
        machine = branch[len(prefix):]
        if not machine or machine in out or (machines and machine not in machines):
            continue
        target = Path(scratch) / machine
        if target.exists():
            shutil.rmtree(target)
        workrepo.extract(repo, f"refs/remotes/origin/{branch}",
                         f"{workrepo.RESULTS}/{run_id}/{machine}", target)
        landed = target / workrepo.RESULTS / run_id / machine
        if landed.is_dir():
            out[machine] = landed
    return out


def collect(*, repo: Path, run_id: str, out: Path, machines: list[str] | None = None,
            fetch: bool = False, received_at: str | None = None, log=print) -> dict:
    """Fetch, check and lay out every machine's result; returns the collection receipt."""
    clone = workrepo.check_clone(repo)
    if fetch and workrepo.has_remote(clone):
        workrepo.fetch(clone, "+refs/heads/*:refs/remotes/origin/*")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    found = result_dirs(clone, run_id, list(machines or []), out / ".fetched")
    if not found:
        raise CollectProblem(
            f"no result for {run_id} in {clone} "
            f"({workrepo.RESULTS}/{run_id}/<machine-id>/); a contributor pushes "
            f"{workrepo.RESULT_PREFIX}/{run_id}/<machine-id>")
    documents = out / results_mod.DOCUMENTS
    if documents.exists():
        shutil.rmtree(documents)
    receipt = {"schema": COLLECTED_SCHEMA, "run_id": run_id, "collected_at": now(),
               "machines": {}}
    for machine, directory in sorted(found.items()):
        problems = results_mod.check_receipt(directory)
        if problems:
            raise CollectProblem(
                f"the result from {machine} does not match its {results_mod.RESULT_JSON}: "
                + "; ".join(problems[:5])
                + " — fetch the work repo again; a result is never edited in place")
        landed = results_mod.copy_tree(directory / results_mod.DOCUMENTS, documents, "*.json")
        results_mod.copy_tree(directory / results_mod.HOST,
                              out / results_mod.HOST / machine)
        row = {"documents": len(landed)}
        set_dir = directory / results_mod.RECORD_SET
        if (set_dir / "SEAL.json").is_file():
            # the intake contract again: a result is untrusted input, whoever pushed it
            try:
                submission = results_mod.verify_record_set(
                    set_dir, machine_id=machine, received_at=received_at or now())
            except results_mod.ResultProblem as exc:
                raise CollectProblem(
                    f"the sealed set from {machine} is refused by the intake contract, which "
                    f"the contributor ran before pushing, so this is a surprise:\n{exc}") from exc
            results_mod.copy_tree(set_dir, out / results_mod.RECORD_SET / machine)
            row["submission"] = submission
            log(f"  {machine}: set accepted — {submission['records']} record(s), seal "
                f"{submission['seal_sha256'][:12]}")
        receipt["machines"][machine] = row
        log(f"  {machine}: {len(landed)} document(s)")
    (out / COLLECTED_JSON).write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n",
                                      encoding="utf-8")
    return receipt


# ---- the claims API (--api) ----------------------------------------------------------

API_COLLECTED_SCHEMA = "wikilean.contribute.collected-api/1"
TOKEN_ENV = "PIPELINE_TOKEN"
INCOMING = ".incoming"
SUBMISSION_RE = re.compile(r"sub-[0-9a-f]{64}")
SHA_RE = re.compile(r"[0-9a-f]{64}")
#: An account id this collector prints into a command: agents.ts mints ``agent-<12 hex>``.
ACCOUNT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
#: Milliseconds up to 9999-12-31T23:59:59.999Z, the last time an ISO year of four digits holds.
MAX_MS = 253_402_300_799_999


def transports():
    """contrib_transport and submission_transport: the network is scripts/articles'."""
    import contrib_transport  # noqa: PLC0415 — results.py put scripts/articles on sys.path
    import submission_transport  # noqa: PLC0415

    return contrib_transport, submission_transport


def iso_ms(ms: int) -> str:
    return _dt.datetime.fromtimestamp(ms / 1000, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _receipt_fields(claim: dict, sub: dict) -> None:
    """Refuse a listing this collector cannot act on safely, before any download."""
    if not isinstance(sub.get("id"), str) or not SUBMISSION_RE.fullmatch(sub["id"]):
        raise CollectProblem(f"the claims view lists a malformed submission id: {str(sub.get('id'))[:80]!r}")
    if sub.get("state") != "accepted":
        return
    if (any(not isinstance(sub.get(key), str) or not SHA_RE.fullmatch(sub[key])
            for key in ("body_sha256", "seal_sha256"))
            or not isinstance(sub.get("received_at"), int) or isinstance(sub["received_at"], bool)
            or not 0 <= sub["received_at"] <= MAX_MS
            or not isinstance(claim.get("agent_id"), str) or not ACCOUNT_RE.fullmatch(claim["agent_id"])):
        raise CollectProblem(f"the claims view lists {sub['id']} as accepted without its digests, "
                             f"its receipt time or its agent")


def collect_api(*, base_url: str, token: str, run_id: str, out: Path, log=print,
                client=None, transport=None) -> dict:
    """Download, check and lay out every accepted set linked to the run's claims."""
    if client is None or transport is None:
        client, transport = transports()
    intake = transport.intake
    try:
        view = client.call(base_url, f"/api/packages/{run_id}/claims", token)
    except client.Refusal as exc:
        raise CollectProblem(f"the claims API refused the claims of {run_id}: {exc}") from None
    package = view.get("package")
    claims = view.get("claims")
    if not isinstance(claims, list) or not all(isinstance(k, dict) for k in claims):
        raise CollectProblem(f"the claims view of {run_id} has no list of claims")
    # The scope is what refuses a set linked to the wrong package, and an empty one
    # narrows nothing (verify_submission.KeyScope), so a view without it is refused.
    if (not isinstance(package, dict) or package.get("run_id") != run_id
            or not isinstance(package.get("campaign"), str) or not package["campaign"]
            or not isinstance(package.get("universe_sha256"), str)
            or not SHA_RE.fullmatch(package["universe_sha256"])):
        raise CollectProblem(f"the claims view of {run_id} does not name the package's run id, "
                             f"campaign and universe, which every set is held to")
    scope_campaigns, scope_universes = (package["campaign"],), (package["universe_sha256"],)

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    # COLLECTED.json describes one collection: a stale one for another run would sit
    # beside sets it does not list, and one for this run is rewritten at the end.
    old = out / COLLECTED_JSON
    if old.exists():
        try:
            previous = json.loads(old.read_text(encoding="utf-8")).get("run_id")
        except (ValueError, AttributeError):
            previous = None
        if previous != run_id:
            raise CollectProblem(f"{out} holds the collection of another run; use a fresh --out")
        old.unlink()
    incoming = out / INCOMING
    receipt = {"schema": API_COLLECTED_SCHEMA, "run_id": run_id, "collected_at": now(),
               "base_url": base_url,
               "package": {key: package.get(key) for key in
                           ("campaign", "universe_sha256", "state", "envelope_sha256")},
               "submissions": {}, "skipped": {}}
    seen: set[str] = set()
    for claim in claims:
        subs = claim.get("submissions") if isinstance(claim.get("submissions"), list) else []
        for sub in subs:
            if not isinstance(sub, dict):
                raise CollectProblem(f"the claims view of {run_id} lists a receipt that is not an object")
            _receipt_fields(claim, sub)
            sid = sub["id"]
            if sid in seen:
                continue
            seen.add(sid)
            if sub.get("state") != "accepted":
                # null: intake no longer holds the receipt (an archive removed it)
                receipt["skipped"][sid] = {"claim_id": claim.get("id"), "state": sub.get("state")}
                log(f"  {sid[:16]}…: {sub.get('state') or 'no longer held by intake'}, skipped")
                continue
            code, body = transport.request(base_url, f"/api/submissions/{sid}/body", token)
            if code != 200:
                try:
                    transport.response_json(code, body)
                except transport.TransportError as exc:
                    raise CollectProblem(f"the body of {sid} could not be downloaded: {exc}") from None
                raise CollectProblem(f"the body of {sid} came back with HTTP {code}")
            if transport.sha(body) != sub["body_sha256"]:
                raise CollectProblem(f"the body of {sid} does not match the digest intake stored")
            try:
                files = transport.unpack(body)
            except transport.TransportError as exc:
                raise CollectProblem(f"the body of {sid} is not a submission envelope: {exc}") from None
            staging = incoming / sid
            if staging.exists():
                shutil.rmtree(staging)
            for rel, data in files.items():   # unpack held every path to the set's own names
                target = staging / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(data)
            scope = intake.KeyScope(machine_id=claim["agent_id"], campaigns=scope_campaigns,
                                    universes=scope_universes, max_body_bytes=transport.MAX_BYTES)
            try:
                outcome = intake.verify(staging, scope=scope, received_at=iso_ms(sub["received_at"]),
                                        envelope=intake.Envelope(len(body), transport.sha(body),
                                                                 sub["body_sha256"], sub["seal_sha256"]))
            except Exception as exc:  # noqa: BLE001 — as intake_worker: a checker crash on untrusted bytes
                shutil.rmtree(staging)
                raise CollectProblem(f"the intake checker failed on {sid}: {type(exc).__name__}") from None
            if isinstance(outcome, intake.Refusal):
                shutil.rmtree(staging)
                raise CollectProblem(
                    f"the set {sid} from claim {claim.get('id')} is refused by the intake contract "
                    f"under this package's scope, though intake accepted it:\n{outcome.report()}")
            landed = out / results_mod.RECORD_SET / sid
            if landed.exists():
                shutil.rmtree(landed)
            landed.parent.mkdir(parents=True, exist_ok=True)
            staging.rename(landed)
            row = {"claim_id": claim.get("id"), "agent_id": claim["agent_id"],
                   "owner_id": claim.get("owner_id"), "received_at": iso_ms(sub["received_at"]),
                   "seal_sha256": sub["seal_sha256"], "body_sha256": sub["body_sha256"],
                   "set_id": outcome.submission.get("set_id"),
                   "campaign": outcome.submission.get("campaign"),
                   "records": len(outcome.records)}
            receipt["submissions"][sid] = row
            log(f"  {sid[:16]}…: set {row['set_id']} accepted again, {row['records']} record(s), "
                f"agent {row['agent_id']}")
    if incoming.is_dir() and not any(incoming.iterdir()):
        incoming.rmdir()
    if not receipt["submissions"]:
        states = sorted({str(row["state"]) for row in receipt["skipped"].values()})
        raise CollectProblem(
            f"no accepted submission is linked to a claim on {run_id}"
            + (f" (receipts: {', '.join(states)})" if states else " (no receipt is linked yet)"))
    (out / COLLECTED_JSON).write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n",
                                      encoding="utf-8")
    return receipt


def main_api(args) -> int:
    client, transport = transports()
    problem = transport.intake.build_store.interpreter_problem()
    if problem:
        print(problem, file=sys.stderr)
        return 3
    token = os.environ.get(TOKEN_ENV, "")
    if not token:
        print(f"{TOKEN_ENV} is required: the claims of a package are the coordinator's to read",
              file=sys.stderr)
        return 3
    try:
        receipt = collect_api(base_url=args.base_url or transport.BASE_URL, token=token,
                              run_id=args.run_id, out=args.out, client=client, transport=transport)
    except transport.TransportFailure as exc:
        print(f"collecting failed: {exc}", file=sys.stderr)
        return 3
    except (CollectProblem, transport.TransportError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"collecting failed: {exc!r}", file=sys.stderr)
        return 3
    print(f"collected {len(receipt['submissions'])} accepted set(s) for {args.run_id} -> {args.out}"
          + (f"; skipped {len(receipt['skipped'])} receipt(s) intake has not accepted"
             if receipt["skipped"] else ""))
    print("  next, the reviewed step, one set at a time:")
    for sid, row in sorted(receipt["submissions"].items()):
        command = ["python3", "scripts/articles/promote_submission.py",
                   "--record-set", str(Path(args.out) / results_mod.RECORD_SET / sid),
                   "--added-by", row["agent_id"], "--machine-id", row["agent_id"],
                   "--run-id", args.run_id, "--created-at", now()]
        print("    " + shlex.join(command) + " --json <file> --report <file>")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--api", action="store_true",
                        help=f"collect accepted sets through the claims API ({TOKEN_ENV} "
                             "from the environment) instead of a work repo")
    parser.add_argument("--base-url", default=None,
                        help="the WikiLean origin, with --api (default: the live site)")
    parser.add_argument("--repo", type=Path, help="a clone of the work repo")
    parser.add_argument("--out", required=True, type=Path, help="where the results land")
    parser.add_argument("--machine", dest="machines", action="append", default=[],
                        help="collect only this machine's result (repeatable)")
    parser.add_argument("--fetch", action="store_true",
                        help="fetch the work repo's refs first")
    args = parser.parse_args(argv)
    if args.api:
        if args.repo or args.machines or args.fetch:
            parser.error("--api reads the claims API: --repo, --machine and --fetch are the work repo's")
        return main_api(args)
    if args.base_url:
        parser.error("--base-url goes with --api")
    if not args.repo:
        parser.error("--repo is required without --api")
    try:
        receipt = collect(repo=args.repo, run_id=args.run_id, out=args.out,
                          machines=args.machines, fetch=args.fetch)
    except (CollectProblem, results_mod.ResultProblem, workrepo.WorkRepoProblem) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"collecting failed: {exc!r}", file=sys.stderr)
        return 3
    total = sum(row["documents"] for row in receipt["machines"].values())
    print(f"collected {total} document(s) for {args.run_id} from "
          f"{len(receipt['machines'])} machine(s) -> {args.out}")
    print("  next: re-gate them out of tree (scripts/pipeline/gate/verify_locate.py "
          "--findings-dir) and tally the run (scripts/pipeline/tally.py)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
