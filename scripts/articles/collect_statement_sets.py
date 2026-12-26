#!/usr/bin/env python3
"""Collect the accepted statement sets of done extraction packages, for the store build.

Operator tool, the first step of docs/INTAKE.md's "Statement sets into the store". For
each package it is given (``--run``, or every package of a ``--wave`` file), as the
pipeline bearer and reading only:

1. the package must be ``done``;
2. of its claims released ``done``, it takes the one linked receipt intake **accepted for
   this package**: its verdict's campaign is ``run:<package>`` and its verifier
   verify_statements.py. A done claim linking no such receipt counts for nothing, so a
   junk claim cannot block the honest one; several such receipts, on one claim or several,
   are refused until ``--take <run>=<submission id>`` names one;
3. it downloads that set's bytes (``GET /api/submissions/<id>/body``, held to the
   receipt's sha256) and the package's envelope (``intake_worker.fetch_package``: the
   claims row's sha and size, the mode, the run), and runs ``verify_statements.verify``
   on the two again, which must accept it for this package;
4. no two collected sets may share a ``set_id``.

What passes is written under ``--out``: ``sets/<set_id>/`` (the sealed set, exactly the
bytes intake accepted), ``collected.json`` (package, claim, receipt, set, statement
count and contributor for each, and every package refused with why), and ``skim.md``,
every statement of every set by article, which the maintainer reads before the store is
built: an accepted set goes live as ``not_checked`` text, and intake cannot judge
whether a statement is true, or lazy. Then the store build takes each set as
``--statement-set sets/<set_id>``.

    PIPELINE_TOKEN=... python3 scripts/articles/collect_statement_sets.py \\
        --base-url https://wikilean.jackmccarthy.org --wave <wave dir>/wave.json --out <dir>

Exit codes: 0 every package named was collected or is not done yet, 2 one or more
packages were refused (each named in collected.json and on stderr; a set whose bytes
cannot be read is one of them, and the others are still collected), 3 failed (the network,
the token, the output directory).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import intake_worker  # noqa: E402
import submission_transport as transport  # noqa: E402
import verify_statements  # noqa: E402 — puts scripts/pipeline/contribute on sys.path

import contrib_transport  # noqa: E402

SCHEMA = "wikilean.statement-sets-collected/1"
SUBMISSION_ID = re.compile(r"sub-[0-9a-f]{64}")


class Refused(ValueError):
    """A package whose set this step will not hand to the store build, and why."""


def runs_of(wave: Path) -> list[str]:
    record = json.loads(Path(wave).read_text(encoding="utf-8"))
    return [str(pkg["run_id"]) for pkg in record.get("packages") or []]


def chosen_receipt(run: str, view: dict, take: str | None) -> tuple[dict, dict]:
    """``(claim, receipt)``: the one set intake accepted for this package on a claim released done.

    Only a claim released done that links a set intake accepted for this package counts: the
    Worker refuses ``done`` without one, and a claim from before that rule which links only a
    rejected, queued or foreign set is passed over here too, so it cannot block the honest
    set. Several such sets, on one claim or on several (a re-opened package), need a
    maintainer's ``--take <run>=<submission id>``, which may name any of them.
    """
    campaign = f"run:{run}"
    done = [k for k in view.get("claims") or []
            if k.get("state") == "completed" and k.get("end_reason") == "done"]
    if not done:
        raise Refused("no claim was released done")
    found: list[tuple[dict, dict]] = []
    others = 0
    for claim in done:
        for s in claim.get("submissions") or []:
            if (s.get("state") == "accepted" and isinstance(s.get("verdict"), dict)
                    and s["verdict"].get("verifier") == verify_statements.VERIFIER
                    and (s["verdict"].get("submission") or {}).get("campaign") == campaign):
                found.append((claim, s))
            elif s.get("state") == "accepted":
                others += 1
    if take is not None:
        found = [(claim, s) for claim, s in found if s.get("id") == take]
        if not found:
            raise Refused(f"--take {run}={take} names no set intake accepted for {campaign} on a "
                          "claim released done")
    if not found:
        raise Refused(f"no claim released done links a set intake accepted for {campaign}"
                      + (f" ({others} accepted for another campaign or verifier)" if others else ""))
    if len(found) > 1:
        claims = sorted({str(claim.get("id")) for claim, _s in found})
        raise Refused(f"{len(found)} sets accepted for {campaign}, on "
                      + (f"claim {claims[0]}" if len(claims) == 1 else f"{len(claims)} claims released done")
                      + f"; name one with --take {run}=<submission id> ("
                      + ", ".join(str(s.get("id")) for _claim, s in found) + ")")
    claim, receipt = found[0]
    if not (isinstance(receipt.get("id"), str) and SUBMISSION_ID.fullmatch(receipt["id"])
            and isinstance(receipt.get("body_sha256"), str)):
        raise Refused(f"claim {claim.get('id')}'s receipt is not one intake still holds")
    return claim, receipt


def download_body(base: str, token: str, receipt: dict) -> bytes:
    code, body = transport.request(base, f"/api/submissions/{receipt['id']}/body", token)
    if code != 200:
        transport.response_json(code, body)
        raise transport.TransportError(f"could not download {receipt['id']}")
    if transport.sha(body) != receipt["body_sha256"]:
        raise Refused(f"{receipt['id']}'s bytes are not the sha256 its receipt records")
    return body


def collect_one(base: str, token: str, run: str, out: Path, take: str | None,
                seen: dict[str, str], *, on_package=None) -> dict | None:
    """The record of one package's set, written under ``out``; None if it is not done yet.

    ``on_package(package_dir)``, when given, is called with the unpacked package the set was
    verified against, before it is removed (auto_publish.py reads its universe there)."""
    view = contrib_transport.call(base, f"/api/packages/{run}/claims", token)
    package = view.get("package") if isinstance(view.get("package"), dict) else {}
    if package.get("mode") != "extract":
        raise Refused(f"a {package.get('mode')!r} package, not an extraction package")
    if package.get("state") != "done":
        return None
    claim, receipt = chosen_receipt(run, view, take)
    body = download_body(base, token, receipt)
    try:
        # bytes that cannot be read refuse this package, never the whole collection
        files = transport.unpack(body)
        seal = json.loads(files["SEAL.json"]) if transport.statement_upload(files) else None
    except (ValueError, KeyError, TypeError) as exc:
        raise Refused(f"{receipt['id']}'s bytes cannot be read as a sealed set: "
                      f"{type(exc).__name__}: {str(exc)[:300]}") from exc
    if seal is None:
        raise Refused(f"{receipt['id']} is not a statement set")
    if not isinstance(seal, dict):
        raise Refused(f"{receipt['id']}'s SEAL.json is not an object")
    set_id = seal.get("set_id")
    if not isinstance(set_id, str) or not set_id or "/" in set_id or set_id.startswith("."):
        raise Refused(f"{receipt['id']}'s set_id {str(set_id)[:80]!r} cannot name a directory")
    if set_id in seen:
        raise Refused(f"set_id {set_id} is also package {seen[set_id]}'s; two sets may never "
                      "share one in the store")
    received = receipt.get("received_at")
    received_at = (datetime.fromtimestamp(received / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                   if isinstance(received, int) else seal.get("created"))
    with tempfile.TemporaryDirectory(prefix="wikilean-collect-") as scratch:
        scratch = Path(scratch)
        unpacked = scratch / "set"
        for path, data in files.items():
            (unpacked / path).parent.mkdir(parents=True, exist_ok=True)
            (unpacked / path).write_bytes(data)
        package_dir = intake_worker.fetch_package(base, token, run, scratch)
        if isinstance(package_dir, transport.intake.Refusal):
            raise Refused(f"its package: {package_dir.reason}")
        try:
            verdict = verify_statements.verify(unpacked, package_dir=Path(package_dir),
                                               received_at=received_at,
                                               machine_id=str(claim.get("agent_id")))
        except (ValueError, KeyError, TypeError) as exc:
            raise Refused(f"verify_statements.py could not read it: {type(exc).__name__}: "
                          f"{str(exc)[:300]}") from exc
        if isinstance(verdict, verify_statements.Refusal):
            raise Refused(f"verify_statements.py refuses it again: {verdict.code}: "
                          f"{verdict.reason[:300]}")
        if verdict.submission["campaign"] != f"run:{run}" or verdict.submission["package"] != run:
            raise Refused(f"verify_statements.py accepted it for {verdict.submission['package']}, "
                          f"not {run}")
        target = out / "sets" / set_id
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(unpacked, target)
        skim = skim_lines(run, target, package_dir)
        if on_package is not None:
            on_package(Path(package_dir))
    seen[set_id] = run
    return {"run_id": run, "claim_id": claim.get("id"), "agent_id": claim.get("agent_id"),
            "owner_id": claim.get("owner_id"), "submission_id": receipt["id"],
            "body_sha256": receipt["body_sha256"], "seal_sha256": verdict.submission["seal_sha256"],
            "set_id": set_id, "statements": verdict.submission["statements"],
            "sources": verdict.submission["sources"], "set_dir": f"sets/{set_id}",
            "skim": skim}


def skim_lines(run: str, set_dir: Path, package_dir: Path) -> list[str]:
    """The statements of one set as the maintainer reads them, by article."""
    titles = {}
    # the package's rows, not the set's: they name the articles the set leaves out too
    for line in (package_dir / "sources.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            titles[row.get("source_id")] = row.get("title")
    lines = [f"## {run}", ""]
    for sid in json.loads((set_dir / "SEAL.json").read_text(encoding="utf-8")).get("omitted") or []:
        lines += [f"**Left out, not published**: {titles.get(sid, sid)} ({sid}), as an article "
                  "with no mathematical statement", ""]
    for path in sorted((set_dir / "statements").glob("*.jsonl")):
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        lines.append(f"### {titles.get(path.stem, path.stem)} ({path.stem}, {len(rows)} statements)")
        lines.append("")
        if not any(row.get("scope") == "formal_math" for row in rows):
            lines += ["**Not published**: no statement of it is formal_math", ""]
        for row in rows:
            text = row.get("statement") or "(no restatement)"
            lines.append(f"- `{row.get('item')}` {row.get('passage_kind')}/{row.get('scope')}: {text}")
            for conjunct in row.get("conjuncts") or []:
                lines.append(f"  - {conjunct.get('id')}: {conjunct.get('text')}")
        lines.append("")
    return lines


def skim_document(skims: list[list[str]]) -> str:
    """skim.md: each collected set's skim_lines under one heading."""
    lines = ["# Statements to skim before the store build", "",
             "Every statement of every collected set. Look for spam, markup that slipped through, "
             "statements that are not the article's, and sets far thinner than their articles.", ""]
    for skim in skims:
        lines.extend(skim)
    return "\n".join(lines) + "\n"


def collect(*, base: str, token: str, runs: list[str], out: Path,
            takes: dict[str, str] | None = None, log=print) -> dict:
    out = Path(out)
    (out / "sets").mkdir(parents=True, exist_ok=True)
    seen: dict[str, str] = {}
    collected, refused, waiting = [], [], []
    for run in runs:
        try:
            record = collect_one(base, token, run, out, (takes or {}).get(run), seen)
        except Refused as exc:
            refused.append({"run_id": run, "reason": str(exc)})
            log(f"  refused  : {run}: {exc}")
            continue
        except contrib_transport.Refusal as exc:
            refused.append({"run_id": run, "reason": f"the claims API: {exc}"})
            log(f"  refused  : {run}: the claims API: {exc}")
            continue
        if record is None:
            waiting.append(run)
            log(f"  not done : {run}")
            continue
        collected.append(record)
        log(f"  collected: {run}: {record['set_id']} ({record['statements']} statements)")
    # A set_id seen twice refuses both packages, the first one included.
    for twice in [r for r in refused if "two sets may never share" in r["reason"]]:
        first = next((c for c in collected if c["set_id"] in twice["reason"]), None)
        if first:
            collected.remove(first)
            shutil.rmtree(out / first["set_dir"], ignore_errors=True)
            refused.append({"run_id": first["run_id"], "reason": f"set_id {first['set_id']} is "
                            f"also package {twice['run_id']}'s"})
    (out / "skim.md").write_text(skim_document([record.pop("skim") for record in collected]),
                                 encoding="utf-8")
    summary = {"schema": SCHEMA, "base_url": base, "collected": collected, "refused": refused,
               "not_done": waiting,
               # No --producer: the builder names record sets' producers only, and refuses a name
               # for a statement set (its seal names its producer_commit).
               "build_store_args": [arg for r in collected for arg in ("--statement-set", r["set_dir"])]}
    (out / "collected.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n",
                                        encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default=transport.BASE_URL)
    parser.add_argument("--wave", type=Path, help="a plan_wave.py wave.json: every package in it")
    parser.add_argument("--run", action="append", default=[], help="a package run id (repeatable)")
    parser.add_argument("--take", action="append", default=[], metavar="RUN=SUBMISSION",
                        help="the receipt to take for a package with several accepted sets")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    token = os.environ.get("PIPELINE_TOKEN", "")
    if not token:
        print("PIPELINE_TOKEN is required (the pipeline bearer reads claims and accepted bodies)",
              file=sys.stderr)
        return 3
    runs = (runs_of(args.wave) if args.wave else []) + args.run
    if not runs:
        parser.error("name packages with --wave or --run")
    takes = {}
    for item in args.take:
        run, _, sub = item.partition("=")
        if not SUBMISSION_ID.fullmatch(sub):
            parser.error(f"--take {item}: RUN=sub-<64 hex>")
        takes[run] = sub
    try:
        summary = collect(base=args.base_url, token=token, runs=runs, out=args.out, takes=takes)
    except (transport.TransportError, contrib_transport.TransportError, OSError, ValueError) as exc:
        print(f"collect failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    for item in summary["refused"]:
        print(f"refused {item['run_id']}: {item['reason']}", file=sys.stderr)
    print(f"{len(summary['collected'])} set(s) collected, {len(summary['refused'])} refused, "
          f"{len(summary['not_done'])} not done; read {args.out / 'skim.md'} before the store build")
    return 2 if summary["refused"] else 0


if __name__ == "__main__":
    sys.exit(main())
