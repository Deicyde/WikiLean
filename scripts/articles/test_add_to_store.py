#!/usr/bin/env python3
"""add_to_store.py: statement sets added to a built store equal a full build, byte for byte.

Offline. The record set is the golden fixture (fixtures/recordset, whose store is fixtures/store),
the first statement set the pipeline's synthetic cut (scripts/pipeline/fixtures/statementset, beside
it in fixtures/store-mixed), and a second one the cut test_extract.py's stub worker makes and seals,
of other articles. A third, the first cut's one article, gives a set holding one article already in
a store and one new one.

Run: python3 scripts/articles/test_add_to_store.py
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts" / "pipeline" / "contribute"))

import add_to_store  # noqa: E402
import build_store as bs  # noqa: E402

RECORDSET = HERE / "fixtures" / "recordset"
STORE = HERE / "fixtures" / "store"
# The Worker's own test of an added store (wiki/test/articles-store-added.test.ts) serves these bytes.
ADDED_STORE = HERE / "fixtures" / "store-added"
MIXED_STORE = HERE / "fixtures" / "store-mixed"
STATEMENTSET = ROOT / "scripts" / "pipeline" / "fixtures" / "statementset"
UNIVERSE = RECORDSET / "universe.json"
READER_HTML = HERE / "fixtures" / "reader-html-statements.json"
PREFIX = "articles/v1/"

_TMP: Path | None = None
_SECOND: Path | None = None


def second_set() -> Path:
    """The stub worker's sealed cut of test_extract.py's synthetic articles (made once)."""
    global _TMP, _SECOND
    if _SECOND is None:
        import test_extract as fixtures  # noqa: PLC0415 — imported here, so its tests are not run twice

        _TMP = Path(tempfile.mkdtemp(prefix="wikilean-add-test-"))
        case = fixtures.SealTests("test_a_cut_seals_whole_and_passes_the_intake_check_here")
        case.setUp()
        try:
            case.cut()
            code, out, err = case.seal()
            assert code == 0, out + err
            _SECOND = _TMP / "second"
            shutil.copytree(case.workdir / "set", _SECOND)
        finally:
            case.doCleanups()
    return _SECOND


def tearDownModule():
    if _TMP is not None:
        shutil.rmtree(_TMP, ignore_errors=True)


def one_article_of(set_dir: Path, source_id: str, into: Path) -> Path:
    """The set cut down to one of its articles, resealed under its own set_id."""
    shutil.copytree(set_dir, into)
    for path in (into / "statements").glob("*.jsonl"):
        if path.stem != source_id:
            path.unlink()
    rows = [line for line in (into / "sources.jsonl").read_text().splitlines()
            if json.loads(line)["source_id"] == source_id]
    (into / "sources.jsonl").write_text("".join(row + "\n" for row in rows))
    seal = json.loads((into / "SEAL.json").read_text())
    seal["set_id"] += "-one"
    seal["files"] = {rel: hashlib.sha256((into / rel).read_bytes()).hexdigest()
                     for rel in ["sources.jsonl", f"statements/{source_id}.jsonl"]}
    (into / "SEAL.json").write_bytes(bs.canonical(seal))
    return into


def tree_of(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def base_of(tree: dict[str, bytes]) -> add_to_store.Base:
    return add_to_store.Base(tree.get)


class AddCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wikilean-add-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def full(self, cuts: list[Path], *, campaign: str, built_at: str, **kwargs) -> dict[str, bytes]:
        return bs.build([RECORDSET], built_at=built_at, campaign=campaign, statement_sets=cuts,
                        tagging_universe=UNIVERSE, **kwargs)

    def assertSameTree(self, got: dict[str, bytes], want: dict[str, bytes]):
        self.assertEqual(sorted(got), sorted(want))
        differing = [key for key in want if got[key] != want[key]]
        self.assertEqual(differing, [])

    def audit_file(self) -> Path:
        seal = hashlib.sha256((RECORDSET / "SEAL.json").read_bytes()).hexdigest()
        path = self.tmp / "audit.json"
        path.write_text(json.dumps({
            "schema": bs.AUDIT_SUMMARY_SCHEMA, "record_sets": [seal], "items": 4,
            "audit": {"run_id": "audit-fixture", "operator": "tester",
                      "window_utc": {"start": "2026-10-18T00:00:00Z", "end": "2026-10-18T01:00:00Z"},
                      "models": [{"model": "judge-1", "model_name": "Judge 1"}], "blind": True, "independent": False},
            "figures": [{"id": "primary", "label": "Links right", "share": 0.5, "ci95": [0.2, 0.8],
                         "weights": None, "n_eff": 4, "drawn": 4, "population": 7}]}))
        return path


class PropertyTests(AddCase):
    def test_one_set_onto_the_golden_store_is_the_full_build(self):
        """The store held no statement set: every article and every shard gains the stamp."""
        base = base_of(tree_of(STORE))
        current = base.current
        added = add_to_store.add(base, [STATEMENTSET])
        want = self.full([STATEMENTSET], campaign=current["campaign"], built_at=current["built_at"])
        self.assertSameTree(added.tree(base), want)
        self.assertEqual(sorted(added.stamped), [PREFIX + "articles/1001.json", PREFIX + "articles/1003.json"])
        self.assertEqual(add_to_store.check_add(base, [STATEMENTSET], added.objects), [])

    def test_the_second_set_and_both_at_once(self):
        second = second_set()
        base = base_of(tree_of(STORE))
        current = base.current
        want = self.full([STATEMENTSET, second], campaign=current["campaign"], built_at=current["built_at"])
        both = add_to_store.add(base, [STATEMENTSET, second])
        self.assertSameTree(both.tree(base), want)
        first = add_to_store.add(base, [STATEMENTSET])
        middle = first.tree(base)
        then = add_to_store.add(base_of(middle), [second])
        self.assertSameTree(then.tree(base_of(middle)), want)
        self.assertEqual(then.stamped, [])
        # The second add writes its articles, its shard(s), current.json and manifest.json, and no more.
        touched = {key for key in then.objects if key.startswith(PREFIX + "index/")}
        self.assertLessEqual(len(touched), 2)
        for key, entry in json.loads(middle[PREFIX + "manifest.json"])["files"].items():
            if key not in then.objects:
                self.assertEqual(json.loads(then.objects[PREFIX + "manifest.json"])["files"][key], entry, key)

    def test_onto_the_mixed_store_with_its_side_file(self):
        """The store already holds a statement set and a side file: nothing is stamped, and the new
        articles name the side file as the builder names it on every article of the build."""
        second = second_set()
        base = base_of(tree_of(MIXED_STORE))
        added = add_to_store.add(base, [second])
        want = self.full([STATEMENTSET, second], campaign="mixed-fixture", built_at=base.current["built_at"],
                         supplements=bs.Supplements.read(reader_html=READER_HTML))
        self.assertSameTree(added.tree(base), want)
        self.assertEqual(added.stamped, [])
        for key in added.new:
            if key.startswith(PREFIX + "articles/"):
                view = json.loads(added.objects[key])
                self.assertEqual(set(view["supplements"]), {"reader_html"})
                self.assertIs(view["checked"], False)

    def test_an_article_with_no_formal_math_statement_gets_no_page(self):
        """Its set is added, a set of nothing else included, and neither road writes a page for it."""
        source_id = json.loads((STATEMENTSET / "sources.jsonl").read_text().splitlines()[0])["source_id"]
        prose = one_article_of(STATEMENTSET, source_id, self.tmp / "prose")
        path = prose / "statements" / f"{source_id}.jsonl"
        rows = []
        for line in path.read_text().splitlines():
            row = {**json.loads(line), "scope": "non_math", "prominence": "supporting"}
            rows.append({key: value for key, value in row.items() if key not in ("conjuncts", "shape")})
        path.write_bytes(b"".join(bs.canonical(row).rstrip(b"\n") + b"\n" for row in rows))
        seal = json.loads((prose / "SEAL.json").read_text())
        seal["files"][f"statements/{source_id}.jsonl"] = hashlib.sha256(path.read_bytes()).hexdigest()
        (prose / "SEAL.json").write_bytes(bs.canonical(seal))
        base = base_of(tree_of(MIXED_STORE))
        current = base.current
        added = add_to_store.add(base, [prose])
        self.assertEqual(added.sets[0]["pageids"], [])
        self.assertEqual([key for key in added.new if key.startswith(PREFIX + "articles/")], [])
        after = json.loads(added.objects[PREFIX + "current.json"])
        self.assertEqual((after["counts"], after["index"]), (current["counts"], current["index"]))
        self.assertEqual(add_to_store.check_add(base, [prose], added.objects), [])
        base = base_of(tree_of(STORE))
        self.assertSameTree(add_to_store.add(base, [prose]).tree(base),
                            self.full([prose], campaign=base.current["campaign"],
                                      built_at=base.current["built_at"]))

    def test_with_an_audit_the_full_build_keeps_it_and_the_add_agrees(self):
        """build_store: an audit describes the record sets, so a build that adds a statement set keeps
        it, and the statement articles cite none."""
        audit = bs.Supplements.read(audit_summary=self.audit_file())
        built = bs.build(RECORDSET, supplements=audit)
        base = base_of(built)
        added = add_to_store.add(base, [STATEMENTSET])
        want = self.full([STATEMENTSET], campaign=base.current["campaign"], built_at=base.current["built_at"],
                         supplements=bs.Supplements.read(audit_summary=self.audit_file()))
        self.assertSameTree(added.tree(base), want)
        view = json.loads(added.objects[PREFIX + "articles/1005.json"])
        self.assertNotIn("audit", view)
        self.assertEqual(set(view["supplements"]), {"audit_summary"})
        self.assertIn("audit", json.loads(added.objects[PREFIX + "articles/1001.json"]))

    def test_not_checked_is_never_folded_into_not_formalized(self):
        added = add_to_store.add(base_of(tree_of(STORE)), [STATEMENTSET])
        current = json.loads(added.objects[PREFIX + "current.json"])
        base_current = json.loads((STORE / "articles/v1/current.json").read_text())
        self.assertEqual(current["counts"]["by_status"]["not_formalized"],
                         base_current["counts"]["by_status"]["not_formalized"])
        self.assertGreater(current["counts"]["by_status"]["not_checked"], 0)
        for key in added.new:
            if key.startswith(PREFIX + "articles/"):
                view = json.loads(added.objects[key])
                self.assertEqual(view["summary"]["by_status"]["not_formalized"], 0)
                self.assertEqual(view["summary"]["by_status"]["not_checked"], view["summary"]["passages"])


class GoldenTests(AddCase):
    def test_the_committed_added_store_is_the_add_and_the_full_build(self):
        base = base_of(tree_of(STORE))
        added = add_to_store.add(base, [STATEMENTSET])
        self.assertEqual(bs.check_tree(ADDED_STORE, added.tree(base)), [])
        want = self.full([STATEMENTSET], campaign=base.current["campaign"], built_at=base.current["built_at"])
        self.assertEqual(bs.check_tree(ADDED_STORE, want), [])


class PolicyTests(AddCase):
    def test_an_article_already_in_the_store_is_a_conflict(self):
        with self.assertRaises(add_to_store.Conflict) as caught:
            add_to_store.add(base_of(tree_of(MIXED_STORE)), [STATEMENTSET])
        self.assertIn("page 1005", str(caught.exception))

    def test_a_set_with_one_old_and_one_new_article_is_refused_whole(self):
        one = one_article_of(STATEMENTSET, "enwiki-1005-3006", self.tmp / "one")
        base_tree = add_to_store.add(base_of(tree_of(STORE)), [one]).tree(base_of(tree_of(STORE)))
        with self.assertRaises(add_to_store.Conflict) as caught:
            add_to_store.add(base_of(base_tree), [STATEMENTSET])
        self.assertIn("page 1005", str(caught.exception))
        self.assertNotIn("page 1007", str(caught.exception))

    def test_a_title_already_in_the_store_under_another_page_is_a_conflict(self):
        tree = tree_of(STORE)
        current = json.loads(tree[PREFIX + "current.json"])
        # Rename article 1001's index row to the cut's first title, as a redirect would make it.
        title = json.loads((STATEMENTSET / "sources.jsonl").read_text().splitlines()[0])["title"]
        shards = {}
        for key in [k for k in tree if k.startswith(PREFIX + "index/")]:
            shard = json.loads(tree.pop(key))
            for row in shard["articles"]:
                if row[1] == 1001:
                    row[0] = title.replace(" ", "_")
            shards.setdefault(bs.title_shard(shard["articles"][0][0]), []).extend(shard["articles"])
        for name, rows in shards.items():
            tree[f"{PREFIX}index/{name}.json"] = bs.canonical({"schema": bs.INDEX_SCHEMA, "shard": name,
                                                              "fields": bs.INDEX_FIELDS, "articles": rows})
        current["index"]["shards"] = sorted(shards)
        tree[PREFIX + "current.json"] = bs.canonical(current)
        manifest = json.loads(tree[PREFIX + "manifest.json"])
        manifest["files"] = {k: {"bytes": len(v), "sha256": bs.sha256_hex(v)} for k, v in sorted(tree.items())
                             if k != PREFIX + "manifest.json"}
        tree[PREFIX + "manifest.json"] = bs.canonical(manifest)
        with self.assertRaises(add_to_store.Conflict) as caught:
            add_to_store.add(base_of(tree), [STATEMENTSET])
        self.assertIn("title", str(caught.exception))

    def test_a_base_object_that_is_not_its_manifest_is_refused(self):
        for change in (lambda d: d + b" ", lambda d: d.replace(b'"schema"', b'"schemb"', 1)):  # longer; same size
            tree = tree_of(STORE)
            tree[PREFIX + "index/1.json"] = change(tree[PREFIX + "index/1.json"])
            with self.assertRaises(add_to_store.Refused) as caught:
                add_to_store.add(base_of(tree), [STATEMENTSET])
            self.assertIn("not the object the base's", str(caught.exception))

    def test_a_single_run_store_takes_no_add(self):
        tree = tree_of(STORE)
        current = json.loads(tree[PREFIX + "current.json"])
        current["campaign"] = "run:loc-1"
        tree[PREFIX + "current.json"] = bs.canonical(current)
        manifest = json.loads(tree[PREFIX + "manifest.json"])
        manifest["files"][PREFIX + "current.json"] = {"bytes": len(tree[PREFIX + "current.json"]),
                                                      "sha256": bs.sha256_hex(tree[PREFIX + "current.json"])}
        tree[PREFIX + "manifest.json"] = bs.canonical(manifest)
        with self.assertRaises(add_to_store.Refused) as caught:
            add_to_store.add(base_of(tree), [STATEMENTSET])
        self.assertIn("one run's", str(caught.exception))


class CheckTests(AddCase):
    def setUp(self):
        super().setUp()
        self.base = base_of(tree_of(STORE))
        self.added = add_to_store.add(self.base, [STATEMENTSET])

    def objects(self, key: str, change) -> dict[str, bytes]:
        objects = dict(self.added.objects)
        objects[key] = change(objects[key])
        manifest = json.loads(objects[PREFIX + "manifest.json"])
        manifest["files"][key] = {"bytes": len(objects[key]), "sha256": bs.sha256_hex(objects[key])}
        objects[PREFIX + "manifest.json"] = bs.canonical(manifest)
        return objects

    def test_an_existing_article_changed_beyond_the_stamp_is_caught(self):
        def edit(data: bytes) -> bytes:
            view = json.loads(data)
            view["passages"][0]["status"] = "formalized" if view["passages"][0]["status"] != "formalized" else "partial"
            return bs.canonical(view)
        problems = add_to_store.check_add(self.base, [STATEMENTSET], self.objects(PREFIX + "articles/1001.json", edit))
        self.assertTrue(any(p.startswith("replaced: articles/v1/articles/1001.json") for p in problems), problems)

    def test_an_untouched_entry_changed_or_dropped_is_caught(self):
        objects = dict(self.added.objects)
        manifest = json.loads(objects[PREFIX + "manifest.json"])
        del manifest["files"][PREFIX + "records/1003.jsonl"]
        objects[PREFIX + "manifest.json"] = bs.canonical(manifest)
        problems = add_to_store.check_add(self.base, [STATEMENTSET], objects)
        self.assertIn("dropped: articles/v1/records/1003.jsonl is in the base and not in the new manifest", problems)

    def test_the_unstamp_is_the_inverse(self):
        for key in self.added.stamped:
            self.assertEqual(add_to_store.unstamp_article(self.added.objects[key]), self.base.get(key))


class CommandTests(AddCase):
    def setUp(self):
        super().setUp()
        for quiet in (redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO())):
            quiet.__enter__()
            self.addCleanup(quiet.__exit__, None, None, None)

    def test_out_then_check(self):
        out = self.tmp / "new"
        self.assertEqual(add_to_store.main(["--base", str(STORE), "--statement-set", str(STATEMENTSET),
                                            "--out", str(out)]), 0)
        self.assertEqual(add_to_store.main(["--base", str(STORE), "--statement-set", str(STATEMENTSET),
                                            "--out", str(out), "--check"]), 0)
        (out / "articles/v1/articles/1005.json").write_bytes(b"{}\n")
        self.assertEqual(add_to_store.main(["--base", str(STORE), "--statement-set", str(STATEMENTSET),
                                            "--out", str(out), "--check"]), 1)
        self.assertEqual(add_to_store.main(["--base", str(MIXED_STORE), "--statement-set", str(STATEMENTSET),
                                            "--out", str(self.tmp / "conflict")]), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
