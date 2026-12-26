#!/usr/bin/env python3
"""add_to_store.py: a record set in the place of the statement set it was made from equals the full
build that holds the record set instead, byte for byte.

Offline. The statement sets are test_add_to_store.py's, beside the pipeline's own /2 record set (the
golden fixture is a /1 set, whose records carry no passage key). ``locate_set`` writes the record set
a locate run over a statement set would seal.

Run: python3 scripts/articles/test_located.py
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import unittest
from collections.abc import Callable
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "pipeline"))

import add_to_store  # noqa: E402
import build_store as bs  # noqa: E402
import export_records  # noqa: E402
import status as status_rules  # noqa: E402
import test_add_to_store as fixtures  # noqa: E402 — its helpers; its tests run on their own
from add_to_store import Located  # noqa: E402

PREFIX = fixtures.PREFIX
STATEMENTSET = fixtures.STATEMENTSET
RECORDSET = HERE.parent / "pipeline" / "fixtures" / "recordset"
UNIVERSE = RECORDSET / "universe.json"


def json_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def reseal(set_dir: Path, *names: str) -> None:
    """SEAL.json's sha256 of these changed files, as they are now."""
    seal = json.loads((set_dir / "SEAL.json").read_text())
    for name in names:
        seal["files"][name] = bs.sha256_hex((set_dir / name).read_bytes())
    (set_dir / "SEAL.json").write_bytes(bs.canonical(seal))


def without_statements(cut: Path, source_id: str) -> None:
    """The statement set ``cut`` changed so that this article's cut publishes no statement."""
    path = cut / "statements" / f"{source_id}.jsonl"
    rows = json_lines(path)
    for row in rows:
        row.update(scope="expository", prominence="supporting", statement="")
        row.pop("conjuncts", None)
        row.pop("shape", None)
    path.write_text("".join(json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"
                            for row in rows))
    reseal(cut, f"statements/{source_id}.jsonl")


class Kept(list):
    """A list that counts as one with something in it, empty or not."""

    def __bool__(self) -> bool:
        return True


def empty_pages():
    """While it lasts the builder writes a page for an article with no published statement, as it did for the first
    stores: a live store can hold such a page whatever the builder does today."""
    real = bs.statement_passages
    return patch.object(bs, "statement_passages", lambda *args: Kept(real(*args)))


def no_empty_pages():
    """While it lasts the builder writes no page for an article with no published statement."""
    real = bs.build_statement_set

    def build(*args) -> bs.BuiltSet:
        built = real(*args)
        built.articles = [(view, records) for view, records in built.articles if view["passages"]]
        kept = {view["pageid"] for view, _ in built.articles}
        built.statement_rows = {pageid: rows for pageid, rows in built.statement_rows.items() if pageid in kept}
        return built
    return patch.object(bs, "build_statement_set", build)


#: The builders a store with such a page can meet: today's, and one that makes none. They are the same one once
#: build_store.py makes none itself; the second is here so that these tests do not depend on that.
BUILDERS = (nullcontext, no_empty_pages)


def locate_set(cut: Path, out: Path, universe: Path, *, set_id: str = "loc-1", campaign: str = "run:loc-1",
               status_rule: int = 3, edit: Callable[[int, dict], None] | None = None, skip: int = 0) -> Path:
    """The record set of a locate run over the statement set ``cut``: its statements found, absent and
    unresolved in turn. ``edit(n, row)`` changes the n-th row (from 1); the first ``skip`` are left out."""
    libraries = json.loads(universe.read_text())
    library = libraries["libraries"][0]["id"]
    sources = json_lines(cut / "sources.jsonl")
    statements = [(source["source_id"], s) for source in sources
                  for s in json_lines(cut / "statements" / f"{source['source_id']}.jsonl") if s["scope"] == "formal_math"]
    rows = []
    for n, (source_id, s) in enumerate(statements, 1):
        row = {"source_id": source_id, "item": s["item"], "passage_kind": s["passage_kind"], "span": s["span"],
               "section": s["section"], "prominence": s["prominence"], "challenge": "not_required",
               "outcome": ("unresolved", "located", "absent")[n % 3], "locations": [],
               "cut": {"quote": dict(s["quote"]), "span_sha256": s["span_sha256"]}}
        if row["outcome"] == "located":
            row["locations"] = [{
                "location_key": hashlib.sha256(f"{source_id}{s['item']}".encode()).hexdigest(),
                "relation": "exactMatch", "library": library, "declaration": f"Lib.d{n}", "module": "Lib.M",
                "path": "Lib/M.lean", "line": n, "end_line": n + 1, "rank": 1, "confidence": "high",
                "proof_status": "definition" if s["passage_kind"] in bs.DEFINITION_KINDS else "proved",
                "challenge": "not_required"}]
        if row["outcome"] == "absent":
            row["absence"] = {"challenge": "not_required", "receipt": {
                "queries": [f"alpha {n}", f"beta {n}", f"gamma {n}"],
                "candidates": [{"library": library, "declaration": "Lib.no", "verdict": "rejected",
                                "reason": "It states another thing."}]}}
        row["status"] = None if row["outcome"] == "unresolved" else status_rules.derive(
            row["passage_kind"], row["locations"], row["outcome"] == "absent", None, status_rule)
        if edit is not None:
            edit(n, row)
        rows.append(row)
    report = export_records.build_set(
        rows=rows[skip:], sources=sources, universe=libraries, out=out, set_id=set_id, campaign=campaign,
        sourceset="test", sourceset_manifest="ab" * 32, producer_commit="cd" * 20, created="2026-12-25T00:00:00Z",
        status_rule=status_rule, in_checkout=True)
    assert not report["refused"], report["refused"][:3]
    # test_extract.py's universe has a field the exporter leaves out; the real one comes out as it went in.
    (out / "universe.json").write_bytes(universe.read_bytes())
    reseal(out, "universe.json")
    return out


def swap_prominence(n: int, row: dict) -> None:
    if n == 2:
        row["prominence"] = "supporting" if row["prominence"] == "central" else "central"


class LocatedCase(fixtures.AddCase):
    def full(self, record_sets: list[Path], cuts: list[Path]) -> dict[str, bytes]:
        return bs.build(record_sets, built_at="2026-12-01T00:00:00Z", campaign="located-fixture", statement_sets=cuts,
                        tagging_universe=UNIVERSE)

    def setUp(self):
        super().setUp()
        self.base = fixtures.base_of(self.full([RECORDSET], [STATEMENTSET]))

    def located(self, name: str = "loc", cut: Path = STATEMENTSET, **kwargs) -> Located:
        return Located(locate_set(cut, self.tmp / name, UNIVERSE, **kwargs), cut)

    def put(self, base: add_to_store.Base, pair: Located) -> add_to_store.Base:
        """The store with ``pair`` put in, checked."""
        added = add_to_store.add(base, [], [pair])
        self.assertEqual(add_to_store.check_add(base, [], added.objects, [pair]), [])
        return fixtures.base_of(added.tree(base))


class PropertyTests(LocatedCase):
    def assertFullBuild(self, pair: Located):
        """Beside a second statement set, so that the full build still holds one; in either order."""
        second = fixtures.second_set()
        want = self.full([RECORDSET, pair.record_set], [second])
        both = fixtures.base_of(add_to_store.add(self.base, [second]).tree(self.base))
        self.assertSameTree(add_to_store.add(both, [], [pair]).tree(both), want)
        first = self.put(self.base, pair)
        self.assertSameTree(add_to_store.add(first, [second]).tree(first), want)

    def test_the_store_is_the_full_build_with_the_record_set_instead(self):
        self.assertFullBuild(self.located())

    def test_a_challenge_may_change_a_prominence(self):
        pair = self.located(edit=swap_prominence, campaign="run:loc-1+chl-1")
        self.assertFullBuild(pair)
        self.assertNotEqual(self.put(self.base, pair).current["counts"]["by_prominence"]["central"]["passages"],
                            self.base.current["counts"]["by_prominence"]["central"]["passages"])

    def test_an_article_with_no_published_statement_stays_with_its_statement_set(self):
        cut = self.tmp / "cut"
        shutil.copytree(STATEMENTSET, cut)
        without_statements(cut, "enwiki-1007-3008")
        with empty_pages():
            base = fixtures.base_of(self.full([RECORDSET], [cut]))
        pair = self.located(cut=cut)
        for builder in BUILDERS:
            with self.subTest(builder.__name__), builder():
                self.assertEqual(add_to_store.add(base, [], [pair]).replaced, [PREFIX + "articles/1005.json"])
                after = self.put(base, pair)
                self.assertEqual({e["set_id"] for e in after.current["record_sets"]},
                                 {e["set_id"] for e in base.current["record_sets"]} | {"loc-1"})
                self.assertEqual(after.current["counts"]["articles"], base.current["counts"]["articles"])
                self.assertEqual(after.get(PREFIX + "articles/1007.json"), base.get(PREFIX + "articles/1007.json"))
                with self.assertRaises(add_to_store.Refused):
                    add_to_store.add(after, [], [pair])
        # build_store.py has no such rule yet, so a full build cannot hold both sets.
        with self.assertRaisesRegex(bs.ArticlesError, "is also in"):
            self.full([RECORDSET, pair.record_set], [cut])

    def test_a_full_build_needs_the_record_set_in_the_provenance_and_the_audit(self):
        """So a store built with those side files has no full build once a record set is put in."""
        sets = [RECORDSET, self.located().record_set]
        for flag, fields, refusal in (
                ("provenance", {"runs": {}, "record_sets": {}, "records": {}}, r"record_sets\[loc-1\]: is missing"),
                ("audit_summary", {"record_sets": []}, "must list the seal sha256 of each record set")):
            path = self.tmp / f"{flag}.json"
            path.write_bytes(bs.canonical({"schema": bs.SUPPLEMENT_SCHEMAS[flag], **fields}))
            with self.subTest(flag), self.assertRaisesRegex(bs.ArticlesError, refusal):
                bs.build(sets, built_at="2026-12-01T00:00:00Z", campaign="located-fixture",
                         supplements=bs.Supplements.read(**{flag: path}))


class PolicyTests(LocatedCase):
    def assertRefused(self, pattern: str, pair: Located, base: add_to_store.Base | None = None,
                      kind: type = add_to_store.Refused):
        with self.assertRaisesRegex(kind, pattern):
            add_to_store.add(base or self.base, [], [pair])

    def test_a_record_set_of_other_passages_is_refused(self):
        def another_section(n, row):
            if n == 2:
                row["section"] = ["Elsewhere"]

        def another_span(n, row):
            if n == 1:
                row["span"] = [row["span"][0] + 1, row["span"][1] + 1]
        self.assertRefused("1 of its .* passages are not in the record set", self.located("a", skip=1))
        self.assertRefused("section differ", self.located("b", edit=another_section))
        self.assertRefused("its span is not the statement's", self.located("c", edit=another_span))

    def test_a_prominence_changed_with_no_challenge_is_refused(self):
        self.assertRefused("prominence differs, and no challenge", self.located(edit=swap_prominence))

    def test_another_status_rule_is_refused(self):
        self.assertRefused("status_rule", self.located(status_rule=2))

    def test_part_of_a_statement_set_is_refused(self):
        part = fixtures.one_article_of(STATEMENTSET, "enwiki-1005-3006", self.tmp / "one")
        pair = self.located(cut=part)
        self.assertRefused("is not in the store", pair, kind=add_to_store.Conflict)
        self.assertRefused("covers pages", Located(pair.record_set, STATEMENTSET))

    def test_a_statement_set_is_replaced_once_and_never_comes_back_over_it(self):
        pair = self.located()
        after = self.put(self.base, pair)
        self.assertRefused("is not in the store", pair, after, kind=add_to_store.Conflict)
        with self.assertRaisesRegex(add_to_store.Conflict, "already in the store"):
            add_to_store.add(after, [STATEMENTSET])

    def test_an_article_that_is_not_what_the_statement_set_built_is_refused(self):
        tree = self.full([RECORDSET], [STATEMENTSET])
        key = PREFIX + "articles/1005.json"
        tree[key] = bs.canonical({**json.loads(tree[key]), "wikidata": "Q1"})
        manifest = json.loads(tree[PREFIX + "manifest.json"])
        manifest["files"][key] = {"bytes": len(tree[key]), "sha256": bs.sha256_hex(tree[key])}
        tree[PREFIX + "manifest.json"] = bs.canonical(manifest)
        self.assertRefused("is not what statement set", self.located(), fixtures.base_of(tree))


class CheckTests(LocatedCase):
    def test_a_passage_lost_or_changed_after_the_add_is_caught(self):
        pair = self.located()
        added = add_to_store.add(self.base, [], [pair])
        key = PREFIX + "articles/1005.json"
        for change, problem in ((lambda passages: passages.pop(), "are not in the record set"),
                                (lambda passages: passages.append(passages[0]), "or one is there twice"),
                                (lambda passages: passages[0].update(kind="other"), "kind differ")):
            view = json.loads(added.objects[key])
            change(view["passages"])
            problems = add_to_store.check_add(self.base, [], {**added.objects, key: bs.canonical(view)}, [pair])
            self.assertTrue(any(p.startswith(f"replaced: {key}") and problem in p for p in problems), problems)


class CommandTests(LocatedCase):
    def test_located_then_check(self):
        store, out, pair = self.tmp / "store", self.tmp / "out", self.located()
        bs.write_tree(store, self.full([RECORDSET], [STATEMENTSET]), replace=False)
        arguments = ["--base", str(store), "--located", str(pair.record_set), str(pair.statement_set), "--out", str(out)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(add_to_store.main(arguments), 0)
            self.assertEqual(add_to_store.main([*arguments, "--check"]), 0)
            self.assertEqual(add_to_store.main(["--base", str(store), "--out", str(self.tmp / "none")]), 2)
        self.assertSameTree(fixtures.tree_of(out), add_to_store.add(self.base, [], [pair]).tree(self.base))


def tearDownModule():
    fixtures.tearDownModule()


if __name__ == "__main__":
    unittest.main(verbosity=2)
