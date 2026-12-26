#!/usr/bin/env python3
"""auto_publish.py's locate and unlocate: record sets put in place of published statement sets, undone,
and kept whole beside the pass, the other tools and a second publisher.

Offline, on test_auto_publish.py's loopback bucket and site. Runs ext-s-1, ext-s-2, ... each publish a
statement set of one article onto the fixture's store; test_located.locate_set makes the record sets.

Run: python3 scripts/articles/test_auto_locate.py
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import add_to_store  # noqa: E402
import auto_publish as ap  # noqa: E402
import build_store as bs  # noqa: E402
import test_auto_publish as harness  # noqa: E402 — its cases' base; its tests run on their own
import test_located  # noqa: E402

CURRENT = ap.CURRENT_KEY


def setUpModule():
    harness.setUpModule()


def tearDownModule():
    harness.tearDownModule()


class LocateCase(harness.ManyCase):
    def setUp(self):
        super().setUp()
        self.done_sets(3)
        self.tmp = Path(tempfile.mkdtemp(prefix="wikilean-autopub-locate-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.universe = self.tmp / "universe.json"
        self.universe.write_bytes(harness.FIX.universe)

    # -- the commands ---------------------------------------------------------------------------

    def publish(self, *runs: str) -> dict[str, bytes]:
        """These runs enrolled and published by a pass; the store then."""
        self.enroll(*runs, wave="sets")
        code, text = self.pass_()
        self.assertEqual(code, 0, text)
        return self.store()

    def ok(self, *argv: str) -> str:
        code, text = self.tool(*argv)
        self.assertEqual(code, 0, text)
        return text

    def refused(self, *argv: str) -> str:
        """The command's words; it must exit 2 and leave the store as it was."""
        before = self.store()
        code, text = self.tool(*argv)
        self.assertEqual((code, self.store()), (2, before), text)
        return text

    def locate(self, *record_sets: Path) -> str:
        return self.ok("locate", *self.sets_given(*record_sets), "--execute")

    @staticmethod
    def sets_given(*record_sets: Path) -> list[str]:
        return [word for path in record_sets for word in ("--record-set", str(path))]

    def cut(self, run: str, articles: list[tuple[int, str]], empty: tuple[int, ...] = ()) -> None:
        """``run``'s statement set is of these articles from now on; the cut of those ``empty`` published no statement."""
        cut = harness.renamed_set(Path(tempfile.mkdtemp(dir=self.tmp)), f"{run}.set", articles)
        for source in test_located.json_lines(cut / "sources.jsonl"):
            if source["pageid"] in empty:
                test_located.without_statements(cut, source["source_id"])
        self.sets[run] = cut

    # -- what they should give ------------------------------------------------------------------

    def record_set(self, run: str, checked: str = "") -> Path:
        """Its locate run's record set; ``checked``: as the challenge run of that name left it."""
        return test_located.locate_set(self.sets[run], self.tmp / f"loc-{run}{checked}", self.universe,
                                       set_id=f"loc-{run}{checked.replace('+', '.')}",
                                       campaign=f"run:loc-{run}{checked}")

    def expected(self, runs: list[str], located: dict[str, Path]) -> dict[str, bytes]:
        """The fixture's store with these runs' statement sets, then these runs' record sets."""
        tree = self.tree_with(harness.FIX.base, runs)
        for run, record_set in located.items():
            base = add_to_store.Base(tree.get)
            tree = add_to_store.add(base, [], [add_to_store.Located(record_set, self.sets[run])]).tree(base)
        return tree


class CommandTests(LocateCase):
    def test_locate_is_a_dry_run_until_execute_then_a_version_each(self):
        before = self.publish("ext-s-1", "ext-s-2")
        one, two = self.record_set("ext-s-1"), self.record_set("ext-s-2")
        text = self.ok("locate", *self.sets_given(one, two))
        self.assertIn("dry run", text)
        self.assertIn("replaces  ext-s-1.set (version 1), by run:loc-ext-s-1", text)
        self.assertEqual(self.store(), before)
        self.locate(one, two)
        self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-2"], {"ext-s-1": one, "ext-s-2": two}))
        self.assertEqual([v["kind"] for v in self.state()["versions"]], ["base", "add", "add", "locate", "locate"])
        self.assertIn("ext-s-1          published, located by loc-ext-s-1", self.ok("status"))
        self.assertIn("is live", self.refused("forget", "--run", "ext-s-1", "--execute"))
        self.assertIn("is live already", self.refused("locate", *self.sets_given(one), "--execute"))

    def test_a_refused_set_does_not_hold_up_the_next(self):
        self.publish("ext-s-1")
        code, text = self.tool("locate", *self.sets_given(self.record_set("ext-s-2"), self.record_set("ext-s-1")),
                               "--execute")
        self.assertEqual(code, 2, text)
        self.assertIn("no live statement set the journal published holds the articles of loc-ext-s-2", text)
        self.assertIn("loc-ext-s-1", ap.sets_of(self.store()[CURRENT]))

    def test_a_run_takes_one_record_set_and_another_only_after_unlocate(self):
        before = self.publish("ext-s-1")
        unchecked, checked = self.record_set("ext-s-1"), self.record_set("ext-s-1", "+chl-1")
        for flags in ([], ["--execute"]):
            text = self.refused("locate", *self.sets_given(unchecked, checked), *flags)
            self.assertIn("hold results for the same articles (pages 700001)", text)
        self.assertEqual(self.store(), before)
        self.locate(unchecked)
        text = self.refused("locate", *self.sets_given(checked))
        self.assertIn("ext-s-1 has its results from loc-ext-s-1 already", text)
        self.assertIn("unlocate --run ext-s-1", text)
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.locate(checked)
        self.assertEqual(self.store(), self.expected(["ext-s-1"], {"ext-s-1": checked}))

    def test_the_pass_goes_on_publishing_after_a_locate(self):
        self.publish("ext-s-1")
        self.locate(self.record_set("ext-s-1"))
        before = self.store()
        self.assertEqual(self.publish("ext-s-1", "ext-s-2"), self.tree_with(before, ["ext-s-2"]))

    def test_drop_keeps_the_other_runs_record_sets_and_takes_its_own(self):
        self.publish("ext-s-1", "ext-s-2", "ext-s-3")
        located = {run: self.record_set(run) for run in ("ext-s-1", "ext-s-2")}
        self.locate(*located.values())
        self.ok("drop", "--run", "ext-s-3", "--execute")
        self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-2"], located))
        self.ok("drop", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), self.expected(["ext-s-2"], {"ext-s-2": located["ext-s-2"]}))

    def test_unlocate_puts_one_statement_set_back_and_keeps_what_came_later(self):
        self.publish("ext-s-1", "ext-s-2")
        located = {run: self.record_set(run) for run in ("ext-s-1", "ext-s-2")}
        self.assertIn("has no record set", self.refused("unlocate", "--run", "ext-s-1", "--execute"))
        self.locate(*located.values())
        everything = self.publish("ext-s-1", "ext-s-2", "ext-s-3")
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-2", "ext-s-3"], {"ext-s-2": located["ext-s-2"]}))
        self.locate(located["ext-s-1"])
        self.assertEqual(self.store(), everything)

    def test_unlocate_when_the_statement_set_is_in_the_journals_base(self):
        """A base taken after ext-s-1 was published: its record set can go, the run itself cannot."""
        before = self.publish("ext-s-1")
        state = self.state()
        state["current_sha256"] = "0" * 64      # as after a manual publish of a build that holds ext-s-1
        self.s3.put_object(ap.STATE_KEY, ap.canonical(state))
        self.assertEqual(self.pass_()[0], 0)
        self.assertEqual(self.state()["base_version"], 2)
        self.locate(self.record_set("ext-s-1"))
        self.assertIn("published before version 2", self.refused("drop", "--run", "ext-s-1", "--execute"))
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), before)

    def test_an_article_with_no_statement_stays_through_locate_unlocate_and_drop(self):
        """Its page is live already. A builder that makes no such page leaves it alone until a drop or an unlocate
        builds the store again: then it goes, and its statement set with it when nothing else names that."""
        for builder in test_located.BUILDERS:
            with self.subTest(builder.__name__):
                self.setUp()
                self.cut("ext-s-1", [(700001, "Many article 1"), (700011, "Empty article")], empty=(700011,))
                with test_located.empty_pages():
                    before = self.publish("ext-s-1", "ext-s-2")
                page = f"{ap.PREFIX}articles/700011.json"
                self.assertEqual(json.loads(before[page])["passages"], [])
                record_set = self.record_set("ext-s-1")
                with builder():
                    self.locate(record_set)
                    self.assertLessEqual({"ext-s-1.set", "loc-ext-s-1"}, set(ap.sets_of(self.store()[CURRENT])))
                    self.assertEqual(self.store()[page], before[page])
                    self.ok("drop", "--run", "ext-s-2", "--execute")
                    self.assertEqual(self.store(), self.expected(["ext-s-1"], {"ext-s-1": record_set}))
                    self.ok("unlocate", "--run", "ext-s-1", "--execute")
                    self.assertEqual(self.store(), self.tree_with(harness.FIX.base, ["ext-s-1"]))
                self.assertNotEqual(self.store(), before)

    def test_a_statement_set_left_with_no_page_leaves_the_store_too(self):
        """Its one page holds no statement. A drop or an unlocate of another run takes the page out, so the set
        goes as well, and the dry run says both."""
        for undo, runs in (("drop", ["ext-s-3"]), ("unlocate", ["ext-s-2", "ext-s-3"])):
            with self.subTest(undo):
                self.setUp()
                self.cut("ext-s-1", [(700001, "Empty article")], empty=(700001,))
                with test_located.empty_pages():
                    self.publish("ext-s-1", "ext-s-2", "ext-s-3")
                located = {run: self.record_set(run) for run in ("ext-s-2", "ext-s-3")}
                self.locate(*located.values())
                with test_located.no_empty_pages():
                    text = self.ok(undo, "--run", "ext-s-2")
                    self.assertIn("also out  page 700001 (Empty article) of ext-s-1: it holds no statement", text)
                    self.assertIn("also out  statement set ext-s-1.set of ext-s-1: no page of it is left", text)
                    self.assertEqual(text.count("also out"), 2, text)
                    self.ok(undo, "--run", "ext-s-2", "--execute")
                self.assertEqual(self.store(), self.expected(runs, {"ext-s-3": located["ext-s-3"]}))
                self.assertIn("ext-s-1          published, NOT LIVE", self.ok("status"))

    def test_an_unlocate_says_that_its_own_page_with_no_statement_goes(self):
        self.cut("ext-s-1", [(700001, "Many article 1"), (700011, "Empty article")], empty=(700011,))
        with test_located.empty_pages():
            self.publish("ext-s-1")
        self.locate(self.record_set("ext-s-1"))
        with test_located.no_empty_pages():
            self.assertIn("also out  page 700011 (Empty article) of ext-s-1", self.ok("unlocate", "--run", "ext-s-1"))
            self.assertNotIn("also out", self.ok("drop", "--run", "ext-s-1"))

    def test_an_article_cut_again_by_a_later_run_is_located_for_that_run(self):
        """Its first cut published no statement of it. That run's version still names its page id."""
        for located in (False, True):
            with self.subTest(first_run_located=located):
                self.setUp()
                self.cut("ext-s-1", [(700001, "Many article 1"), (700011, "Article cut twice")], empty=(700011,))
                self.cut("ext-s-3", [(700011, "Article cut twice")])
                with test_located.empty_pages():
                    self.publish("ext-s-1", "ext-s-2")
                first = {"ext-s-1": self.record_set("ext-s-1")} if located else {}
                if located:
                    self.locate(*first.values())
                with test_located.no_empty_pages():
                    self.ok("drop", "--run", "ext-s-2", "--execute")
                    self.publish("ext-s-1", "ext-s-3")
                    second = {"ext-s-3": self.record_set("ext-s-3")}
                    self.locate(*second.values())
                    self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-3"], {**first, **second}))

    def test_rebuild_inputs_leave_out_a_statement_set_the_store_shows_no_statement_of(self):
        """ext-s-1's one page is empty; ext-s-2's record set took all of its set's articles but the empty one."""
        self.cut("ext-s-1", [(700001, "Empty article")], empty=(700001,))
        self.cut("ext-s-2", [(700002, "Many article 2"), (700012, "Another empty article")], empty=(700012,))
        with test_located.empty_pages():
            self.publish("ext-s-1", "ext-s-2", "ext-s-3")
        record_set = self.record_set("ext-s-2")
        self.locate(record_set)
        text = self.ok("rebuild-inputs", "--out", str(self.tmp / "inputs"))
        self.assertEqual(re.findall(r"left out  (\S+)", text), ["ext-s-1.set", "ext-s-2.set"])
        self.assertEqual([Path(p).name for p in re.findall(r"--(?:record|statement)-set (\S+)", text)],
                         ["ext-s-3.set", "loc-ext-s-2"])

    def test_rebuild_inputs_name_each_live_set_once_and_the_full_build_is_the_store(self):
        self.publish("ext-s-1", "ext-s-2")
        record_set = self.record_set("ext-s-1")
        self.locate(record_set)
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.locate(record_set)
        text = self.ok("rebuild-inputs", "--out", str(self.tmp / "inputs"))
        record_sets, cuts = ([Path(p) for p in re.findall(rf"--{flag} (\S+)", text)]
                             for flag in ("record-set", "statement-set"))
        self.assertEqual(([p.name for p in record_sets], [p.name for p in cuts]), (["loc-ext-s-1"], ["ext-s-2.set"]))
        base = json.loads(harness.FIX.base[CURRENT])
        self.assertEqual(self.store(), bs.build(
            record_sets, campaign=base["campaign"], built_at=base["built_at"],
            statement_sets=[harness.FIX.tmp / "a", harness.FIX.tmp / "b", *cuts],
            tagging_universe=self.tmp / "inputs" / "tagging-universe.json"))


class UndoneTests(LocateCase):
    """Sets that were taken out and came back: the journal lists several versions of one set."""

    def test_a_set_published_twice_is_located_dropped_beside_and_rebuilt(self):
        def drop_and_republish():
            self.ok("drop", "--run", "ext-s-1", "--execute")
            self.ok("forget", "--run", "ext-s-1", "--republish-dropped", "--execute")

        def roll_back_and_republish():
            self.ok("rollback", "--to", "0", "--execute")
            for run in ("ext-s-1", "ext-s-2"):
                self.ok("forget", "--run", run, "--execute")
        for undo in (drop_and_republish, roll_back_and_republish):
            with self.subTest(undo.__name__):
                self.setUp()
                before = self.publish("ext-s-1", "ext-s-2")
                undo()
                self.assertEqual(self.publish("ext-s-1", "ext-s-2"), before)
                record_set = self.record_set("ext-s-1")
                self.locate(record_set)
                self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-2"], {"ext-s-1": record_set}))
                self.ok("rebuild-inputs", "--out", str(self.tmp / "inputs"))
                self.ok("drop", "--run", "ext-s-2", "--execute")
                self.assertEqual(self.store(), self.expected(["ext-s-1"], {"ext-s-1": record_set}))

    def test_an_unlocate_rolled_back_is_located_again_for_every_tool(self):
        before = self.publish("ext-s-1", "ext-s-2")
        record_set = self.record_set("ext-s-1")
        self.locate(record_set)
        version, located = self.state()["version"], self.store()
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), before)
        self.ok("rollback", "--to", str(version), "--execute")
        self.assertEqual(self.store(), located)
        self.assertIn("published, located by loc-ext-s-1", self.ok("status"))
        self.assertIn("is live", self.refused("forget", "--run", "ext-s-1", "--execute"))
        self.ok("drop", "--run", "ext-s-2", "--execute")
        self.assertEqual(self.store(), self.expected(["ext-s-1"], {"ext-s-1": record_set}))
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), self.expected(["ext-s-1"], {}))

    def test_a_drop_rolled_back_leaves_every_run_as_the_restored_version_had_it(self):
        self.publish("ext-s-1", "ext-s-2", "ext-s-3")
        located = {run: self.record_set(run) for run in ("ext-s-1", "ext-s-2")}
        self.locate(*located.values())
        version, runs, store = self.state()["version"], self.state()["runs"], self.store()
        for forgotten in (False, True):
            with self.subTest(forgotten=forgotten):
                self.ok("drop", "--run", "ext-s-1", "--execute")
                if forgotten:
                    self.ok("forget", "--run", "ext-s-1", "--republish-dropped", "--execute")
                self.ok("rollback", "--to", str(version), "--execute")
                self.assertEqual(self.store(), store)
                self.assertEqual({run: (e["state"], e["set_id"]) for run, e in self.state()["runs"].items()},
                                 {run: (e["state"], e["set_id"]) for run, e in runs.items()})
        self.assertIn("ext-s-1          published, located by loc-ext-s-1", self.ok("status"))
        self.ok("unlocate", "--run", "ext-s-2", "--execute")
        self.ok("drop", "--run", "ext-s-3", "--execute")
        self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-2"], {"ext-s-1": located["ext-s-1"]}))
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.ok("drop", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), self.expected(["ext-s-2"], {}))

    def test_a_drop_rolled_back_then_located_is_unlocated(self):
        before = self.publish("ext-s-1")
        self.ok("drop", "--run", "ext-s-1", "--execute")
        self.ok("rollback", "--to", "1", "--execute")
        self.locate(self.record_set("ext-s-1"))
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), before)

    def base_by_hand(self) -> tuple[dict[str, bytes], dict[str, bytes]]:
        """Version 1 holds ext-s-1; a full build published by hand adds ext-s-3 and is taken as the base,
        version 2; version 3 rolls it back. The stores of versions 1 and 2."""
        before = self.publish("ext-s-1")
        by_hand = self.tree_with(before, ["ext-s-3"])
        for key, data in by_hand.items():
            self.s3.put_object(key, data)
        self.assertEqual(self.publish("ext-s-1"), by_hand)
        self.assertEqual(self.state()["base_version"], 2)
        self.ok("rollback", "--to", "1", "--execute")
        self.assertEqual((self.store(), self.state()["base_version"]), (before, 0))
        return before, by_hand

    def test_a_base_rolled_back_does_not_come_back_with_unlocate_or_drop(self):
        before, by_hand = self.base_by_hand()
        self.locate(self.record_set("ext-s-1"))
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), before)
        self.ok("rollback", "--to", "2", "--execute")       # and the base is version 2 again
        self.assertEqual((self.store(), self.state()["base_version"]), (by_hand, 2))
        self.assertIn("published before version 2", self.refused("drop", "--run", "ext-s-1", "--execute"))
        self.ok("rollback", "--to", "1", "--execute")
        self.ok("drop", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), harness.FIX.base)

    def test_a_rebuild_that_would_put_another_set_back_is_refused(self):
        self.base_by_hand()
        state = self.state()
        state["versions"] = [v for v in state["versions"] if v["kind"] != "rollback"]       # a damaged journal
        self.s3.put_object(ap.STATE_KEY, ap.canonical(state))
        self.locate(self.record_set("ext-s-1"))
        self.assertIn("also take out or put back ext-s-3.set", self.refused("unlocate", "--run", "ext-s-1", "--execute"))

    def test_a_drop_that_would_lose_a_set_the_journal_cannot_build_again_is_refused(self):
        self.publish("ext-s-1", "ext-s-2")
        self.locate(self.record_set("ext-s-1"))
        # The damage an older pass's adopt could do: a base written over the located version's journal.
        prefix = ap.version_dir(self.state()["version"])
        record = json.loads(self.s3.objects[prefix + "version.json"])
        del record["replaces"], record["seal_sha256"]
        self.s3.put_object(prefix + "version.json", ap.canonical({**record, "kind": "base"}))
        self.assertIn("also take out or put back loc-ext-s-1", self.refused("drop", "--run", "ext-s-2", "--execute"))


class SecondPublisherTests(LocateCase):
    """The Mac's locate (version 2) beside a container pass that publishes ext-s-2, neither holding the
    other off: each reads the journal and the store before the other's publish and acts on them after."""

    def setUp(self):
        super().setUp()
        self.before = self.publish("ext-s-1")
        self.record_set_1 = self.record_set("ext-s-1")
        self.enroll("ext-s-1", "ext-s-2", wave="sets")

    def before_first(self, owner: object, name: str, act: Callable[[], None]) -> None:
        """``act`` runs once, just before the first call of ``owner.name``."""
        real, calls = getattr(owner, name), []

        def hooked(*args, **kwargs):
            if not calls:
                calls.append(name)
                act()
            return real(*args, **kwargs)
        patcher = patch.object(owner, name, hooked)
        patcher.start()
        self.addCleanup(patcher.stop)

    def journal_of(self, n: int) -> dict[str, bytes]:
        return {key: self.s3.objects[key] for key in self.journal_keys(n)}

    def overtaken_pass(self) -> None:
        code, text = self.pass_()
        self.assertEqual(code, 2, text)
        self.assertIn("another publisher published", text)

    def assertLocateWhole(self):
        """The located version and its journal are whole: the next pass goes on, and both undo exactly."""
        located = self.expected(["ext-s-1"], {"ext-s-1": self.record_set_1})
        self.assertEqual(self.store(), located)
        self.assertEqual(self.publish("ext-s-1", "ext-s-2"), self.tree_with(located, ["ext-s-2"]))
        self.ok("drop", "--run", "ext-s-2", "--execute")
        self.assertEqual(self.store(), located)
        self.ok("unlocate", "--run", "ext-s-1", "--execute")
        self.assertEqual(self.store(), self.before)

    def test_a_whole_locate_between_a_passes_reads_of_the_journal_and_the_store(self):
        self.before_first(ap, "read_live", lambda: self.locate(self.record_set_1))
        self.overtaken_pass()
        self.assertLocateWhole()

    def test_a_pass_that_reads_the_store_of_a_locate_not_yet_in_the_journal(self):
        """The locate's current.json is live and its state.json is not saved: only pending.json says so."""
        def locate_up_to_current_json():
            with patch.object(ap, "finish", side_effect=ap.Transient("the connection was cut")):
                code, text = self.tool("locate", *self.sets_given(self.record_set_1), "--execute")
            self.assertEqual(code, ap.EXIT_FAILED, text)
        self.before_first(ap, "read_live", locate_up_to_current_json)
        self.overtaken_pass()
        self.lease_passes(ap.LEASE_SECONDS + 1)
        self.assertIn('"how": "finished"', self.pass_()[1])
        self.assertLocateWhole()

    def test_a_locate_that_ends_between_a_passes_reads_of_state_and_pending(self):
        real_finish, real_get = ap.finish, ap.Store.get
        finished = []

        def finish(store, journal, console, lease):
            def get(reader, key):
                if key == ap.PENDING_KEY and reader is not store and not finished:
                    finished.append(real_finish(store, journal, console, lease))
                return real_get(reader, key)
            with patch.object(ap, "finish", real_finish), patch.object(ap.Store, "get", get):
                self.overtaken_pass()
            return finished[0]
        with patch.object(ap, "finish", finish):
            self.locate(self.record_set_1)
        self.assertLocateWhole()

    def test_an_overtaken_publish_whose_lease_has_passed_leaves_the_next_ones_intent(self):
        """It hangs after its own intent, its lease passes, and another publisher's pending.json takes the
        place of its own: backing out must not delete that one."""
        theirs = b'{"another": "publisher"}\n'

        def hang():
            self.lease_passes(ap.LEASE_SECONDS + 1)
            self.s3.objects[ap.PENDING_KEY] = theirs

        def whole_pass():
            self.publish("ext-s-1", "ext-s-2")
            self.before_first(ap.Journal, "catch_up", hang)     # the next look, right after the intent
        self.before_first(ap.Lease, "take", whole_pass)
        code, text = self.tool("locate", *self.sets_given(self.record_set_1), "--execute")
        self.assertNotEqual(code, 0, text)
        self.assertEqual(self.s3.objects.get(ap.PENDING_KEY), theirs, text)

    def test_a_whole_pass_before_the_locates_intent(self):
        """Before the locate looks again, or between that look and its intent, whose own check then
        backs out; and with the connection failing as it does, so that its pending.json stays."""
        for name, cut in (("publish", False), ("take", False), ("take", True)):
            with self.subTest(before=name, cut=cut):
                self.setUp()
                theirs = {}

                def whole_pass():
                    theirs["store"] = self.publish("ext-s-1", "ext-s-2")
                    theirs["journal"] = self.journal_of(2)
                    if cut:             # the intent is written, and nothing after it
                        self.s3.fail_after = self.s3.store_writes + 1
                self.before_first(ap if name == "publish" else ap.Lease, name, whole_pass)
                code, text = self.tool("locate", *self.sets_given(self.record_set_1), "--execute")
                self.s3.fail_after = None
                self.assertEqual(code, ap.EXIT_FAILED if cut else ap.EXIT_REFUSED, text)
                self.assertEqual((self.store(), self.journal_of(2)), (theirs["store"], theirs["journal"]))
                self.assertEqual(ap.PENDING_KEY in self.s3.objects, cut)
                if cut:
                    self.lease_passes(ap.LEASE_SECONDS + 1)
                    self.assertIn("this one wrote nothing", self.ok("recover"))
                    self.refused("recover", "--abandon", "--execute")
                    self.ok("recover", "--execute")
                    self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
                self.locate(self.record_set_1)
                self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-2"], {"ext-s-1": self.record_set_1}))

    def test_a_pass_undoes_an_intent_that_wrote_nothing(self):
        def whole_pass():
            self.publish("ext-s-1", "ext-s-2")
            self.s3.fail_after = self.s3.store_writes + 1
        self.before_first(ap.Lease, "take", whole_pass)
        code, text = self.tool("locate", *self.sets_given(self.record_set_1), "--execute")
        self.assertEqual(code, ap.EXIT_FAILED, text)
        self.s3.fail_after = None
        before = self.store()
        self.lease_passes(ap.LEASE_SECONDS + 1)
        self.assertIn('"how": "undone"', self.pass_()[1])
        self.assertEqual(self.store(), before)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)

    def count_a_failure(self) -> None:
        """state.json as a pass saves it when a fetch fails."""
        state = self.state()
        state.setdefault("failures", {})["ext-s-9"] = {"count": 1, "reason": "x", "at": ap.now_iso()}
        self.s3.put_object(ap.STATE_KEY, ap.canonical(state))

    def test_state_json_saved_meanwhile_stops_no_batch(self):
        self.publish("ext-s-1", "ext-s-2")
        located = {"ext-s-1": self.record_set_1, "ext-s-2": self.record_set("ext-s-2")}
        self.s3.before_put[CURRENT] = self.count_a_failure
        self.locate(*located.values())
        self.assertEqual(self.store(), self.expected(["ext-s-1", "ext-s-2"], located))
        self.assertEqual(self.state()["failures"]["ext-s-9"]["count"], 1)
        self.assertNotIn(ap.PENDING_KEY, self.s3.objects)

    def test_state_json_saved_meanwhile_stops_no_pass_of_several_sets(self):
        self.s3.before_put[CURRENT] = self.count_a_failure
        self.publish("ext-s-1", "ext-s-2", "ext-s-3")
        self.assertEqual(self.store(), self.tree_with(self.before, ["ext-s-2", "ext-s-3"]))
        self.assertEqual(self.state()["failures"]["ext-s-9"]["count"], 1)


class CrashTests(LocateCase):
    def test_a_crash_after_each_write_of_a_locate_leaves_the_old_store_or_the_new(self):
        before = self.publish("ext-s-1")
        given = self.sets_given(self.record_set("ext-s-1"))
        objects, writes = dict(self.s3.objects), self.s3.store_writes
        self.ok("locate", *given, "--execute")
        writes, after = self.s3.store_writes - writes, self.store()
        outcomes = []
        for n in range(1, writes):
            self.s3.objects.clear()
            for key, data in objects.items():
                self.s3.put_object(key, data)
            self.s3.fail_after = self.s3.store_writes + n
            code, text = self.tool("locate", *given, "--execute")
            self.s3.fail_after = None
            self.assertNotEqual(code, 0, text)
            self.lease_passes(ap.LEASE_SECONDS + 1)
            code, text = self.pass_()
            self.assertEqual(code, 0, text)
            self.assertNotIn(ap.PENDING_KEY, self.s3.objects)
            self.assertIn(self.store(), (before, after), n)
            outcomes.append(self.store() == after)
        self.assertEqual(outcomes, sorted(outcomes), "undone up to current.json, finished from there on")
        self.assertEqual(set(outcomes), {False, True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
