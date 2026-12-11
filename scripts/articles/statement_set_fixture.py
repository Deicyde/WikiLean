#!/usr/bin/env python3
"""An extraction package and statement sets cut from it, for the intake image's e2e.

New code. ``site/ops/intake-container/e2e/run.ts`` runs this from the full tree of its
``VALIDATOR_COMMIT`` to get a statement-set case to send through the image and through
``intake_worker.py`` outside it: scripts/pipeline/contribute/test_extract.py's synthetic
articles, published as an extraction package and cut by its stub worker through
``run_package.py --claims`` against a stand-in claims API (no network, no model), then
sealed and checked as the contributor's machine checks it.

    python3 scripts/articles/statement_set_fixture.py --out <empty dir>

writes::

    <out>/bucket/packages/v1/<sha256>.json   the envelope, where the Worker reads it from R2
    <out>/MANIFEST.json                      the index bundle the package names
    <out>/register.json                      the body of POST /api/packages
    <out>/cases.json                         {"run_id", "cases": [{name, files, expect, code}]}

The cases are the set as sealed (accepted, ``verified``) and the same set with a URL in
one statement, its seal rehashed (rejected, ``content``). Exit 0, or 3 if anything failed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "pipeline" / "contribute"))


def _files(set_dir: Path) -> dict[str, str]:
    return {path.relative_to(set_dir).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(set_dir.rglob("*")) if path.is_file()}


def _with_a_url(files: dict[str, str]) -> dict[str, str]:
    """The set with one statement carrying a URL, its seal's file hash recomputed."""
    import keys  # noqa: PLC0415

    out = dict(files)
    path = sorted(p for p in files if p.startswith("statements/"))[0]
    rows = [json.loads(line) for line in files[path].splitlines() if line.strip()]
    row = next(r for r in rows if r.get("statement"))
    row["statement"] = row["statement"].rstrip(".") + "; see https://spam.example/x."
    out[path] = "".join(keys.canonical_line(r) for r in rows)
    seal = json.loads(files["SEAL.json"])
    seal["files"][path] = hashlib.sha256(out[path].encode("utf-8")).hexdigest()
    out["SEAL.json"] = keys.canonical_line(seal)
    return out


def build(out: Path) -> dict:
    import test_extract as fixtures  # noqa: PLC0415 — the synthetic articles and stub worker

    case = fixtures.SealTests("test_a_cut_seals_whole_and_passes_the_intake_check_here")
    case.setUp()
    try:
        case.cut()
        code, log, err = case.seal()
        if code != 0:
            raise RuntimeError(f"the fixture's set did not seal: {log}{err}")
        data = case.path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        (out / "bucket" / "packages" / "v1").mkdir(parents=True)
        (out / "bucket" / "packages" / "v1" / f"{sha}.json").write_bytes(data)
        shutil.copyfile(case.bundle / "MANIFEST.json", out / "MANIFEST.json")
        (out / "register.json").write_text(json.dumps(
            fixtures.publish_package.registration(data), indent=1, sort_keys=True) + "\n",
            encoding="utf-8")
        valid = _files(case.workdir / "set")
        cases = {"run_id": case.api.run_id, "cases": [
            {"name": "statement set", "files": valid, "expect": "accepted", "code": "verified"},
            {"name": "statement set with a URL", "files": _with_a_url(valid),
             "expect": "rejected", "code": "content"}]}
        (out / "cases.json").write_text(json.dumps(cases, indent=1, sort_keys=True) + "\n",
                                        encoding="utf-8")
        return cases
    finally:
        case.doCleanups()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path, help="an empty directory")
    args = parser.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        print(f"statement_set_fixture: {args.out} is not empty", file=sys.stderr)
        return 3
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        cases = build(args.out.resolve())
    except Exception as exc:  # noqa: BLE001 — the e2e reads one line, not a traceback
        print(f"statement_set_fixture: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    print(json.dumps({"run_id": cases["run_id"],
                      "cases": [c["name"] for c in cases["cases"]]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
