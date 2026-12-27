#!/usr/bin/env python3
"""The marked revisions put on live articles (add_to_store.attach, auto_publish.py reader), and kept by what
is published after them.

Offline, on test_auto_locate.py's cases: runs ext-s-1, ext-s-2, ... each publish a statement set of one
article and take its record set. The marked revision of an article here is the fixture cut's own text.

Run: python3 scripts/articles/test_auto_reader.py
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "pipeline" / "fixtures"))

import add_to_store  # noqa: E402
import auto_publish as ap  # noqa: E402
import build_store as bs  # noqa: E402
import make_statement_fixture as fixture_cut  # noqa: E402
import test_auto_locate as locate_tests  # noqa: E402 — its cases' base; its tests run on their own
import test_located  # noqa: E402

PREFIX, CURRENT = ap.PREFIX, ap.CURRENT_KEY
ONE, TWO, THREE = 700001, 700002, 700003        # the articles of ext-s-1, ext-s-2 and ext-s-3


def setUpModule():
    locate_tests.setUpModule()


def tearDownModule():
    locate_tests.tearDownModule()
    test_located.tearDownModule()


def marked(view: dict, note: str = "") -> dict:
    """One --reader-html entry for an article of the fixture cut as the store shows it: a paragraph a statement,
    each that has a status marked. ``note`` goes in an attribute, so it changes the page and not its text."""
    source = next(s for s in fixture_cut.sources() if s["layer_sha256"] == view["source"]["layer_sha256"])
    passages = {p["item"]: p for p in view["passages"]}
    html, unplaced = [], []
    for row, text in zip(fixture_cut.passages(source["source_id"]), fixture_cut.CUTS[source["source_id"]]):
        passage, inner = passages.get(row["item"]), text["text"]
        status = bs.passage_status_word(passage) if passage else None
        if status == "unresolved":
            unplaced.append({"item": row["item"], "reason": "no status"})
        elif status is not None:
            hex_ = row["item"].removeprefix("In-text #")
            inner = f'<mark class="atl" data-p="{hex_}" data-status="{status}" id="p-{hex_}">{inner}</mark>'
        html.append(f"<p>{inner}</p>")
    return {"source_id": view["source_id"], "revision": view["revision"], "html_sha256": view["source"]["html_sha256"],
            "layer_sha256": view["source"]["layer_sha256"], "renderer": source["renderer"], "unplaced": unplaced,
            "html": f'<div class="mw-parser-output"{f" title={chr(34)}{note}{chr(34)}" if note else ""}>\n'
                    + "\n".join(html) + "\n</div>"}


def without_side_file(tree: dict[str, bytes]) -> dict[str, object]:
    """The store but for what names its side file by sha256 (``supplements``), and the manifest's own sha256s."""
    out: dict[str, object] = {}
    for key, data in tree.items():
        if key == ap.MANIFEST_KEY:
            out[key] = sorted(json.loads(data)["files"])
        elif key.endswith(".json"):
            doc = json.loads(data)
            if isinstance(doc, dict):
                doc.pop("supplements", None)
            out[key] = doc
        else:
            out[key] = data
    return out


class PropertyTests(test_located.LocatedCase):
    """attach(build(R + L, F), H) == build(R + L, F + H), but for the side file's sha256."""

    def setUp(self):
        super().setUp()
        self.record_set = test_located.locate_set(test_located.STATEMENTSET, self.tmp / "loc", test_located.UNIVERSE)
        plain = self.built(None)
        views = [json.loads(data) for key, data in plain.items() if key.startswith(PREFIX + "articles/")]
        self.pages = {str(v["pageid"]): marked(v) for v in views if v["source_id"].startswith(("enwiki-1005", "enwiki-1007"))}
        self.assertEqual(sorted(self.pages), ["1005", "1007"])

    def built(self, pages: dict[str, dict] | None) -> dict[str, bytes]:
        supplements = None
        if pages is not None:
            path = self.tmp / "reader-html.json"
            path.write_text(json.dumps({"schema": bs.READER_HTML_SCHEMA, "articles": pages}))
            supplements = bs.Supplements.read(reader_html=path)
        return bs.build([test_located.RECORDSET, self.record_set], built_at="2026-12-01T00:00:00Z",
                        campaign="located-fixture", supplements=supplements)

    def test_the_store_is_the_full_build_with_both_side_files_in_one(self):
        first, both = self.built({"1005": self.pages["1005"]}), self.built(self.pages)
        base = add_to_store.Base(first.get)
        added = add_to_store.attach(base, {"1007": self.pages["1007"]})
        got = added.tree(base)
        self.assertEqual(without_side_file(got), without_side_file(both))
        self.assertEqual(sorted(added.objects), sorted([
            CURRENT, ap.MANIFEST_KEY, f"{PREFIX}articles/1007.json", f"{PREFIX}reader/1007.html"]))
        # The one difference: whose sha256 the side file's is. Its counts are of every marked revision.
        for doc in ("current.json", "articles/1005.json", "articles/1007.json"):
            had, want = (json.loads(tree[PREFIX + doc])["supplements"]["reader_html"] for tree in (got, both))
            self.assertEqual(had.pop("sha256"), json.loads(first[CURRENT])["supplements"]["reader_html"]["sha256"])
            want.pop("sha256")
            self.assertEqual(had, want, doc)
        listed = json.loads(got[ap.MANIFEST_KEY])["files"]
        self.assertEqual(listed, {key: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                                  for key, data in sorted(got.items()) if key != ap.MANIFEST_KEY})

    def test_a_page_given_again_replaces_the_one_before_and_counts_once(self):
        tree = self.built(self.pages)
        base = add_to_store.Base(tree.get)
        again = add_to_store.attach(base, {"1005": marked(base.json(f"{PREFIX}articles/1005.json"), "again")})
        self.assertIn(b'title="again"', again.objects[f"{PREFIX}reader/1005.html"])
        self.assertEqual(json.loads(again.objects[CURRENT]), base.current)
        same = add_to_store.attach(base, self.pages)
        self.assertEqual(sorted(same.objects), sorted([CURRENT, ap.MANIFEST_KEY]))
        self.assertEqual({key: tree[key] for key in same.objects}, same.objects)


class ReaderCase(locate_tests.LocateCase):
    def live(self, *runs: str) -> dict[str, bytes]:
        """These runs published, and their record sets in place of them; the store then."""
        self.publish(*runs)
        self.located = {run: self.record_set(run) for run in runs}
        self.locate(*self.located.values())
        return self.store()

    def view(self, pageid: int) -> dict:
        return json.loads(self.store()[f"{PREFIX}articles/{pageid}.json"])

    def side_file(self, *pageids: int, note: str = "", name: str = "pages", **change: object) -> Path:
        path = self.tmp / f"{name}.json"
        path.write_text(json.dumps({"schema": bs.READER_HTML_SCHEMA, "articles": {
            str(p): {**marked(self.view(p), note), **change} for p in pageids}}))
        return path

    def attach(self, *pageids: int, note: str = "") -> dict[str, bytes]:
        self.ok("reader", "--reader-html", str(self.side_file(*pageids, note=note)), "--execute")
        return self.store()

    def credited(self, author: str, name: str) -> Path:
        """ONE's side file with a picture, by ``author``."""
        path = self.side_file(ONE, name=name)
        doc = json.loads(path.read_text())
        entry = doc["articles"][str(ONE)]
        entry["html"] = entry["html"].replace(
            "<p>", '<p><img alt="" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Sprocket.svg">', 1)
        entry["images"] = {"Sprocket.svg": {
            "project": "commons", "licence": "CC BY-SA 4.0", "licence_id": "cc-by-sa-4.0", "author": author,
            "licence_url": "https://creativecommons.org/licenses/by-sa/4.0", "restrictions": []}}
        path.write_text(json.dumps(doc))
        return path

    def by_hand(self, **change: object) -> None:
        """The store as someone publishes it by hand: with this in its current.json, and nothing in the journal."""
        store = self.store()
        current = bs.canonical({**json.loads(store[CURRENT]), **change})
        manifest = json.loads(store[ap.MANIFEST_KEY])
        manifest["files"][CURRENT] = {"bytes": len(current), "sha256": hashlib.sha256(current).hexdigest()}
        self.s3.put_object(CURRENT, current)
        self.s3.put_object(ap.MANIFEST_KEY, bs.canonical(manifest))

    def pages(self) -> list[int]:
        """The articles with a marked revision: those that name one, which must be those that have one."""
        store = self.store()
        named = {}
        for key, data in store.items():
            if key.startswith(PREFIX + "articles/"):
                view = json.loads(data)
                if "reader" in view:
                    named[view["pageid"]] = view["reader"]["sha256"]
        files = {int(Path(key).stem): hashlib.sha256(data).hexdigest() for key, data in store.items()
                 if key.startswith(PREFIX + "reader/")}
        self.assertEqual(named, files)
        return sorted(named)


class CommandTests(ReaderCase):
    def test_it_is_a_dry_run_until_execute_then_a_version_for_each_file(self):
        before = self.live("ext-s-1", "ext-s-2")
        files = [word for n, page in enumerate((ONE, TWO)) for word in ("--reader-html", str(self.side_file(page, name=f"f{n}")))]
        text = self.ok("reader", *files)
        self.assertEqual(text.count("1 articles, 1 of their marked revisions new or changed"), 2, text)
        self.assertIn("dry run", text)
        self.assertEqual(self.store(), before)
        self.ok("reader", *files, "--execute")
        self.assertEqual(self.pages(), [ONE, TWO])
        self.assertEqual([v["kind"] for v in self.state()["versions"]][-3:], ["locate", "reader", "reader"])
        # Nothing of an article changes but its marked revision, and nothing else of the store at all.
        after = self.store()
        self.assertEqual({key: json.loads(data) for key, data in before.items() if "/articles/" in key},
                         {key: {k: v for k, v in json.loads(data).items() if k != "reader"}
                          for key, data in after.items() if "/articles/" in key})
        self.assertEqual({key for key in after if after[key] != before.get(key)}, {
            ap.MANIFEST_KEY, *(f"{PREFIX}{where}" for page in (ONE, TWO) for where in (f"articles/{page}.json", f"reader/{page}.html"))})
        self.assertEqual(self.ok("reader", *files, "--execute").count("nothing to write: every one is live already"), 2)
        self.assertEqual(self.store(), after)
        self.assertIn("reader", self.ok("status"))

    def test_a_page_that_does_not_check_refuses_its_file_and_the_next_goes_on(self):
        self.live("ext-s-1", "ext-s-2", "ext-s-3")
        good = self.view(ONE)
        wrong = {
            "is not the revision's layer": lambda e: e.update(html=e["html"].replace("sprocket", "socket", 1)),
            "exactly the passages the html leaves unmarked": lambda e: e.update(
                unplaced=[{"item": "In-text #00000000", "reason": "x"}]),
            "onclick": lambda e: e.update(html=e["html"].replace("<p>", '<p onclick="x">', 1)),
            "revision must be the article's": lambda e: e.update(revision=1)}
        for words, change in wrong.items():
            with self.subTest(words):
                path = self.side_file(ONE, TWO)
                doc = json.loads(path.read_text())
                change(doc["articles"][str(TWO)])
                path.write_text(json.dumps(doc))
                text = self.refused("reader", "--reader-html", str(path), "--execute")
                self.assertIn(words, text)
                self.assertIn(f"page {TWO} (Many article 2)", text)
                self.assertNotIn(f"page {ONE} ", text)
        self.assertEqual(self.view(ONE), good)
        code, text = self.tool("reader", "--reader-html", str(path), "--reader-html",
                               str(self.side_file(THREE, name="next")), "--execute")
        self.assertEqual((code, self.pages()), (2, [THREE]), text)

    def test_a_correction_of_the_credits_alone_goes_live_and_is_what_rebuild_inputs_gives_back(self):
        """A picture's author is in the article's JSON, not in its page, which stays as it was."""
        self.live("ext-s-1")
        self.ok("reader", "--reader-html", str(self.credited("Wrong Name", "wrong")), "--execute")
        page = self.store()[f"{PREFIX}reader/{ONE}.html"]
        right = str(self.credited("Right Name", "right"))
        self.assertIn("1 articles, 1 of their marked revisions new or changed",
                      self.ok("reader", "--reader-html", right, "--execute"))
        self.assertEqual(self.view(ONE)["reader"]["images"][0]["author"], "Right Name")
        self.assertEqual(self.store()[f"{PREFIX}reader/{ONE}.html"], page)
        self.assertIn("every one is live already", self.ok("reader", "--reader-html", right, "--execute"))
        self.ok("rebuild-inputs", "--out", str(self.tmp / "inputs"))
        back = json.loads((self.tmp / "inputs" / "reader-html.json").read_text())["articles"][str(ONE)]
        self.assertEqual((back["images"]["Sprocket.svg"]["author"], back["html"].encode()), ("Right Name", page))

    def test_it_waits_while_a_publish_is_unfinished_and_says_what_finishes_it(self):
        self.live("ext-s-1", "ext-s-2")
        path = str(self.side_file(ONE))
        self.s3.fail_after = self.s3.store_writes + 5
        self.assertNotEqual(self.tool("reader", "--reader-html", path, "--execute")[0], 0)
        self.s3.fail_after = None
        self.lease_passes(ap.LEASE_SECONDS + 1)
        self.assertIn("recover --execute", self.refused("reader", "--reader-html", path, "--execute"))
        self.ok("recover", "--execute")
        self.ok("reader", "--reader-html", path, "--execute")
        self.assertEqual(self.pages(), [ONE])

    def test_a_page_whose_statements_were_judged_anew_is_refused(self):
        """Its highlights say what the record set of before said."""
        self.live("ext-s-1")
        path = self.side_file(ONE)
        doc = json.loads(path.read_text())
        entry = doc["articles"][str(ONE)]
        entry["html"] = entry["html"].replace('data-status="not_formalized"', 'data-status="formalized"')
        path.write_text(json.dumps(doc))
        self.assertIn(f"page {ONE}", self.refused("reader", "--reader-html", str(path), "--execute"))

    def test_what_takes_no_page(self):
        self.publish("ext-s-1")
        self.assertIn("nothing has searched for its statements",
                      self.refused("reader", "--reader-html", str(self.side_file(ONE)), "--execute"))
        self.locate(self.record_set("ext-s-1"))
        path = self.side_file(ONE)
        doc = json.loads(path.read_text())
        path.write_text(json.dumps({**doc, "articles": {"123": doc["articles"][str(ONE)]}}))
        self.assertIn("page 123: not in the store", self.refused("reader", "--reader-html", str(path), "--execute"))
        path.write_text(json.dumps({**doc, "articles": {}}))
        self.assertIn("names no article", self.refused("reader", "--reader-html", str(path), "--execute"))
        path.write_text(json.dumps({**doc, "articles": []}))
        self.assertIn("keyed by page id", self.refused("reader", "--reader-html", str(path), "--execute"))
        path.write_text(json.dumps({**doc, "schema": "x/1"}))
        self.assertIn("schema must be", self.refused("reader", "--reader-html", str(path), "--execute"))


class KeptTests(ReaderCase):
    def test_the_pass_and_a_locate_go_on_after_it(self):
        self.live("ext-s-1")
        with_page = self.attach(ONE)
        self.assertEqual(self.publish("ext-s-1", "ext-s-2"), self.tree_with(with_page, ["ext-s-2"]))
        self.locate(self.record_set("ext-s-2"))
        self.assertEqual(self.pages(), [ONE])

    def test_a_drop_keeps_the_other_runs_pages_and_takes_its_own(self):
        self.live("ext-s-1", "ext-s-2", "ext-s-3")
        pages = self.attach(ONE, TWO)
        self.ok("drop", "--run", "ext-s-3", "--execute")
        self.assertEqual(self.pages(), [ONE, TWO])
        for key, data in pages.items():
            if str(THREE) not in key and "/reader/" in key or key == f"{PREFIX}articles/{ONE}.json":
                self.assertEqual(self.store()[key], data, key)
        self.ok("drop", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.pages(), [TWO])

    def test_an_unlocate_takes_its_own_page_alone_and_it_comes_back_after_the_next_locate(self):
        self.live("ext-s-1", "ext-s-2")
        with_pages = self.attach(ONE, TWO)
        path = self.side_file(ONE)
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.pages(), [TWO])
        self.assertIs(self.view(ONE)["checked"], False)
        self.locate(self.located["ext-s-1"])
        self.ok("reader", "--reader-html", str(path), "--execute")
        self.assertEqual(self.store(), with_pages)

    def test_a_rollback_takes_them_out_and_puts_them_back(self):
        before = self.live("ext-s-1")
        n = self.state()["version"]
        after = self.attach(ONE)
        self.ok("rollback", "--to", str(n), "--execute")
        self.assertEqual((self.pages(), self.store()), ([], before))
        self.ok("rollback", "--to", str(n + 1), "--execute")
        self.assertEqual((self.pages(), self.store()), ([ONE], after))

    def test_a_drop_after_a_page_was_given_again_keeps_the_newer(self):
        self.live("ext-s-1", "ext-s-2")
        self.attach(ONE)
        self.attach(ONE, note="again")
        self.ok("drop", "--run", "ext-s-2", "--execute")
        self.assertIn(b'title="again"', self.store()[f"{PREFIX}reader/{ONE}.html"])

    def test_a_page_given_again_wins_over_the_one_the_base_itself_holds(self):
        """The first marked revisions came with a full build, published by hand: a drop builds on that base."""
        self.live("ext-s-1")
        self.attach(ONE)
        self.by_hand(built_at="2026-12-02T00:00:00Z")
        self.publish("ext-s-1", "ext-s-2")
        self.assertEqual([v["kind"] for v in self.state()["versions"]][-2:], ["base", "add"])
        newer = self.attach(ONE, note="again")
        self.ok("drop", "--run", "ext-s-2", "--execute")
        for where in (f"reader/{ONE}.html", f"articles/{ONE}.json"):
            self.assertEqual(self.store()[PREFIX + where], newer[PREFIX + where], where)
        self.assertEqual(self.pages(), [ONE])

    def test_a_drop_keeps_corrected_credits_of_a_page_the_base_itself_holds(self):
        """The page is the base's byte for byte: only the article's JSON says whose picture it shows."""
        self.live("ext-s-1")
        self.ok("reader", "--reader-html", str(self.credited("Wrong Name", "wrong")), "--execute")
        self.by_hand(built_at="2026-12-02T00:00:00Z")
        self.publish("ext-s-1", "ext-s-2")
        self.ok("reader", "--reader-html", str(self.credited("Right Name", "right")), "--execute")
        self.ok("drop", "--run", "ext-s-2", "--execute")
        self.assertEqual(self.view(ONE)["reader"]["images"][0]["author"], "Right Name")

    def test_a_drop_says_how_many_pages_of_other_runs_it_takes_out(self):
        """After a change to the builder no article is as it makes it now, so none can keep its page."""
        self.live("ext-s-1", "ext-s-2", "ext-s-3")
        self.attach(ONE, TWO, THREE)
        self.assertNotIn("also out", self.ok("drop", "--run", "ext-s-3"))
        self.assertNotIn("also out", self.ok("unlocate", "--run", "ext-s-3"))
        with patch.object(ap, "readers_kept", lambda *_args: {}):
            for command in ("drop", "unlocate"):
                self.assertIn("also out  the marked revisions of 2 articles of other runs",
                              self.ok(command, "--run", "ext-s-3"))

    def test_a_drop_reads_the_journal_several_files_at_a_time(self):
        """Read one after another, a journal of a thousand sets takes most of an hour."""
        self.live("ext-s-1", "ext-s-2", "ext-s-3")
        lock, now, most = threading.Lock(), [0], [0]
        real = type(self.s3).handle

        def handle(s3, request):
            with lock:
                now[0] += request.command == "GET"
                most[0] = max(most[0], now[0])
            time.sleep(0.01)
            try:
                return real(s3, request)
            finally:
                with lock:
                    now[0] -= request.command == "GET"
        with patch.object(type(self.s3), "handle", handle):
            self.ok("drop", "--run", "ext-s-3")
        self.assertGreaterEqual(most[0], 4)

    def test_rebuild_inputs_give_them_back_and_the_full_build_with_them_is_the_store(self):
        self.live("ext-s-1", "ext-s-2")
        self.attach(ONE, TWO)
        self.attach(ONE, note="again")
        self.ok("unlocate", "--run", "ext-s-2", "--execute")
        text = self.ok("rebuild-inputs", "--out", str(self.tmp / "inputs"))
        self.assertIn("1 marked revisions attached since", text)
        path = self.tmp / "inputs" / "reader-html.json"
        self.assertEqual(sorted(json.loads(path.read_text())["articles"]), [str(ONE)])
        record_sets, cuts = ([Path(p) for p in re.findall(rf"--{flag} (\S+)", text)]
                             for flag in ("record-set", "statement-set"))
        base = json.loads(locate_tests.harness.FIX.base[CURRENT])
        built = bs.build(record_sets, campaign=base["campaign"], built_at=base["built_at"],
                         statement_sets=[locate_tests.harness.FIX.tmp / "a", locate_tests.harness.FIX.tmp / "b", *cuts],
                         tagging_universe=self.tmp / "inputs" / "tagging-universe.json",
                         supplements=bs.Supplements.read(reader_html=path))
        self.assertEqual(without_side_file(self.store()), without_side_file(built))


    def test_rebuild_inputs_give_back_a_page_whose_article_was_stamped_since(self):
        """The first statement set writes ``checked`` into every article, those with a page too."""
        fix = locate_tests.harness.FIX
        sets = [test_located.locate_set(fix.tmp / x, self.tmp / f"loc-{x}", self.universe, set_id=f"loc-{x}",
                                        campaign=f"run:loc-{x}") for x in "ab"]
        self.s3.objects.clear()
        for key, data in bs.build(sets, campaign="autopub-fixture", built_at="2026-12-01T00:00:00Z").items():
            self.s3.put_object(key, data)
        self.assertEqual(self.pass_()[0], 0)
        self.attach(1005)
        self.enroll("ext-s-1", wave="sets")
        with patch.object(ap, "prompt_secret", lambda _: locate_tests.harness.TOKEN):
            self.ok("publish", "--execute")
        self.assertIn("checked", self.view(1005))
        self.assertEqual(self.pages(), [1005])
        self.assertIn("1 marked revisions attached since", self.ok("rebuild-inputs", "--out", str(self.tmp / "inputs")))


class SideFileCase(ReaderCase):
    """On a store whose base was built with a side file, as the live one was: current.json counts what it marked."""

    def setUp(self):
        super().setUp()
        store = self.store()
        current = bs.canonical({**json.loads(store[CURRENT]), "supplements": {"reader_html": {
            "schema": bs.READER_HTML_SCHEMA, "sha256": "0" * 64, "articles": 0, "passages": 0, "marks": 0}}})
        manifest = json.loads(store[ap.MANIFEST_KEY])
        manifest["files"][CURRENT] = {"bytes": len(current), "sha256": hashlib.sha256(current).hexdigest()}
        self.s3.put_object(CURRENT, current)
        self.s3.put_object(ap.MANIFEST_KEY, bs.canonical(manifest))

    def assertCounted(self, *pageids: int):
        self.assertEqual(self.pages(), sorted(pageids))
        readers = [self.view(p)["reader"] for p in pageids]
        self.assertEqual(json.loads(self.store()[CURRENT])["supplements"]["reader_html"], {
            "schema": bs.READER_HTML_SCHEMA, "sha256": "0" * 64, "articles": len(readers),
            "passages": sum(r["passages"] for r in readers), "marks": sum(r["marks"] for r in readers)})


class CountTests(SideFileCase):
    def test_every_marked_revision_is_counted_whatever_put_it_there_or_took_it_out(self):
        self.live("ext-s-1", "ext-s-2", "ext-s-3")
        self.assertCounted()
        self.attach(ONE, TWO)
        self.assertCounted(ONE, TWO)
        self.attach(ONE, THREE, note="again")
        self.assertCounted(ONE, TWO, THREE)
        n = self.state()["version"]
        self.ok("drop", "--run", "ext-s-3", "--execute")
        self.assertCounted(ONE, TWO)
        self.ok("unlocate", "--run", "ext-s-2", "--execute")
        self.assertCounted(ONE)
        self.ok("rollback", "--to", str(n), "--execute")
        self.assertCounted(ONE, TWO, THREE)


def crash_everywhere(case: ReaderCase, given: tuple[str, ...]) -> None:
    """The command stopped after each of its writes in turn, then a pass: the old store or the new, whole."""
    before, objects, writes = case.store(), dict(case.s3.objects), case.s3.store_writes
    case.ok(*given)
    writes, after = case.s3.store_writes - writes, case.store()
    case.assertNotEqual(before, after)
    outcomes = []
    for n in range(1, writes):
        case.s3.objects.clear()
        for key, data in objects.items():
            case.s3.put_object(key, data)
        case.s3.fail_after = case.s3.store_writes + n
        code, text = case.tool(*given)
        case.s3.fail_after = None
        case.assertNotEqual(code, 0, text)
        case.lease_passes(ap.LEASE_SECONDS + 1)
        code, text = case.pass_()
        case.assertEqual(code, 0, text)
        case.assertNotIn(ap.PENDING_KEY, case.s3.objects)
        case.assertIn(case.store(), (before, after), n)
        outcomes.append(case.store() == after)
    case.assertEqual(outcomes, sorted(outcomes), "undone up to the last write, finished from there on")
    case.assertEqual(set(outcomes), {False, True})


class CrashTests(SideFileCase):
    def test_a_crash_after_each_write_leaves_the_old_store_or_the_new(self):
        self.live("ext-s-1")
        crash_everywhere(self, ("reader", "--reader-html", str(self.side_file(ONE)), "--execute"))

    def test_so_does_one_whose_current_json_stays_as_it_is(self):
        """A page given again with as many marks, or taken back: current.json cannot say whether the publish got there.
        Nor does version.json before everything else is there, which is all that the container's older pass looks at."""
        self.live("ext-s-1")
        self.attach(ONE)
        first, current = str(self.state()["version"]), self.store()[CURRENT]
        for given in (("reader", "--reader-html", str(self.side_file(ONE, note="again"))),
                      ("reader", "--reader-html", str(self.credited("Right Name", "right"))),
                      ("rollback", "--to", first)):
            self.s3.log.clear()
            crash_everywhere(self, (*given, "--execute"))
            self.assertEqual(self.store()[CURRENT], current)
            wrote = [key for method, key in self.s3.log if method == "PUT"]
            said = next(i for i, key in enumerate(wrote) if key.endswith("/version.json"))
            self.assertEqual({key for key in wrote[:said] if key.startswith(PREFIX)},
                             {key for key in wrote if key.startswith(PREFIX)} - {CURRENT})

    def test_so_does_a_rollback_to_the_live_version_that_repairs_an_object(self):
        whole = self.live("ext-s-1")
        records = f"{PREFIX}records/{ONE}.jsonl"
        for damage in (lambda: self.s3.put_object(records, b"another writer's\n"),
                       lambda: self.s3.objects.pop(records)):
            damage()
            crash_everywhere(self, ("rollback", "--to", str(self.state()["version"]), "--execute"))
            self.assertEqual(self.store(), whole)

    def test_a_rollback_stopped_among_its_deletes_goes_on_with_those_left(self):
        before = self.live("ext-s-1", "ext-s-2", "ext-s-3")
        n = self.state()["version"]
        self.attach(ONE, TWO, THREE)
        real, gone, lock = type(self.s3).handle, [], threading.Lock()

        def handle(s3, request):
            if request.command == "DELETE" and "/reader/" in request.path:
                with lock:
                    gone.append(request.path)
                    first = len(gone) == 1
                if not first:
                    return s3.reply(request, 500, b"<Error><Code>InternalError</Code></Error>")
            return real(s3, request)
        with patch.object(type(self.s3), "handle", handle):
            self.assertNotEqual(self.tool("rollback", "--to", str(n), "--execute")[0], 0)
        left = sorted(key for key in self.store() if key.startswith(PREFIX + "reader/"))
        self.assertEqual(len(left), 2)
        self.lease_passes(ap.LEASE_SECONDS + 1)
        self.s3.log.clear()
        self.assertEqual(self.pass_()[0], 0)
        self.assertEqual(sorted(key for method, key in self.s3.log if method == "DELETE" and "/reader/" in key), left)
        self.assertEqual(self.store(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
