#!/usr/bin/env python3
"""The non-mathematics exclusion list of an extraction wave, written from recorded inputs.

New code. ``plan_wave.py --exclude`` takes a list of WikiProject Mathematics pages that are
not mathematics proper: prizes, lectures, contests, journals, societies, institutes and
software, and a few pages read one by one. This writes that list from two inputs, so a
wave's list can be rebuilt and reviewed:

* ``waves/nonmath-reviewed.txt`` beside this script: pages decided by reading their leads,
  copied verbatim;
* the catalog (``catalog/data/articles.jsonl``): every page whose title :data:`KINDS` names
  as one of those things, but for :data:`KEEP`, the mathematical titles the rule would
  catch (Union (set theory), Association scheme, Millennium Prize Problems, ...), each one
  reviewed. Biographies are left to ``plan_wave.py``, which drops them anyway.

Deferrals are not exclusions: ``waves/deferred.txt`` (the single integers, physics proper)
goes to ``plan_wave.py --defer`` as it is, and a later wave may take those pages.

    python3 scripts/pipeline/contribute/exclude_nonmath.py --out <exclude-nonmath.txt>
        [--catalog catalog/data/articles.jsonl] [--reviewed waves/nonmath-reviewed.txt]

The output is a function of its inputs: its header names both and their sha256.
Exit codes: 0 written, 2 an input refused, 3 failed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKOUT = HERE.parents[2]
CATALOG = CHECKOUT / "catalog" / "data" / "articles.jsonl"
REVIEWED = HERE / "waves" / "nonmath-reviewed.txt"

#: What a title says the page is, tried in order; the first match names it.
KINDS = (
    ("a journal", re.compile(r"\((journal|magazine|book series)\)$|\b(Journal|Journals|Bulletin|Notices|"
                             r"Annals|Annales|Proceedings|Transactions|Magazine|Newsletter|Review|"
                             r"Zentralblatt|Monthly|Inventiones|Acta)\b")),
    ("a prize or a lecture", re.compile(r"\b(Prize|Prizes|prize|Award|Awards|Medal|Medals|medalists|"
                                        r"Lecture|Lectures|Lectureship|Fellowship|Fellows|fellows)\b")),
    ("a contest", re.compile(r"(?i)\b(Olympiad|Olympiads|Competition|Competitions|Contest|Contests|"
                             r"Mathcounts|Mathematical Kangaroo)\b")),
    ("an organisation", re.compile(
        r"\((mathematical )?association\)|\b(Society|Societies|Association|Institute|Institut|Academy|"
        r"Council|Federation|Foundation|Committee|Congress|Union of|Union$)\b|"
        r"\b(Centre|Center) (for|de|of Mathematics|International)\b|\b(Department|Faculty|School) of "
        r"Mathemat|\bSchool for Mathemat|Mathematical School|\bMaths School\b|\bDepartment of "
        r"Mathematical|\bSchool of Mathematical Sciences\b|Mathematics Project$|"
        r"Mathematics Study Group$|Scholars Program$|Project NExT|Genealogy Project|Algebra Project|"
        r"Cunningham Project")),
    ("software", re.compile(r"\b(software|Software|computer algebra system)\b|\(programming language\)|"
                            r"\(software\)|Programming Language$")),
)
#: Mathematical titles a kind above would catch, each reviewed (2026-12-11): kept.
KEEP = frozenset({
    "Union (set theory)", "Tagged union", "Axiom of union", "Disjoint union",
    "Disjoint union (topology)", "Disjoint union of graphs", "Union-closed sets conjecture",
    "Association scheme", "Millennium Prize Problems",
})


class InputProblem(ValueError):
    """An input this script refuses."""


def kind_of(title: str) -> str | None:
    """What the title says the page is, or None for a page of mathematics."""
    if title in KEEP:
        return None
    return next((kind for kind, pattern in KINDS if pattern.search(title)), None)


def by_title(rows: list[dict]) -> list[tuple[int, str, str]]:
    """``(page id, title, kind)`` of every catalog page the title rule leaves out, in order."""
    found, seen = [], set()
    for row in rows:
        pageid, title = row.get("pageid"), str(row.get("title") or "")
        if not isinstance(pageid, int) or row.get("is_human") or pageid in seen:
            continue
        kind = kind_of(title)
        if kind:
            seen.add(pageid)
            found.append((pageid, title, kind))
    return found


def reviewed_ids(text: str) -> set[int]:
    ids = set()
    for line in text.splitlines():
        token = line.split("#", 1)[0].strip()
        if token:
            if not token.isdigit():
                raise InputProblem(f"the reviewed list holds {token!r}, which is no page id")
            ids.add(int(token))
    return ids


def write(*, catalog: Path, reviewed: Path, out: Path) -> dict:
    catalog_bytes, reviewed_bytes = Path(catalog).read_bytes(), Path(reviewed).read_bytes()
    rows = [json.loads(line) for line in catalog_bytes.decode("utf-8").splitlines() if line.strip()]
    reviewed_text = reviewed_bytes.decode("utf-8")
    skip = reviewed_ids(reviewed_text)
    titled = [entry for entry in by_title(rows) if entry[0] not in skip]
    lines = [
        "# WikiProject Mathematics pages that are not mathematics proper, left out of extraction",
        "# waves (plan_wave.py --exclude). Written by scripts/pipeline/contribute/exclude_nonmath.py",
        f"# from {Path(reviewed).name} (sha256 {hashlib.sha256(reviewed_bytes).hexdigest()}) and",
        f"# the catalog {Path(catalog).name} (sha256 {hashlib.sha256(catalog_bytes).hexdigest()}).",
        "# Pages deferred, not excluded (the single integers, physics proper), are in",
        "# waves/deferred.txt, for plan_wave.py --defer.",
        "",
        "# ==== read one by one: " + Path(reviewed).name,
        *[line for line in reviewed_text.splitlines() if not line.startswith("# ") or line.startswith("# ---")],
        "",
        f"# ==== by title ({len(titled)}): prizes, lectures, contests, journals, organisations and software",
        *[f"{pageid}\t# {title} — {kind}" for pageid, title, kind in titled],
    ]
    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"reviewed": len(skip), "by_title": len(titled)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument("--reviewed", type=Path, default=REVIEWED)
    args = parser.parse_args(argv)
    try:
        counts = write(catalog=args.catalog, reviewed=args.reviewed, out=args.out)
    except InputProblem as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"exclude_nonmath: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    print(f"{args.out}: {counts['reviewed']} page(s) read one by one, {counts['by_title']} by title")
    return 0


if __name__ == "__main__":
    sys.exit(main())
