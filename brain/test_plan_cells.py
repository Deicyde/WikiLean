#!/usr/bin/env python3
"""Offline tests of plan cells (brain/SCHEMA.md v3 "Plan cells").

A small organ layer: the plan nodes and edges brain/plans_layer.py builds from the real
producer's fixture export, beside one Mathlib declaration, the Stacks page it claims, and
one arXiv paper. The cells, page attachment, synapses, card payloads and frontier partition
are built from it by the real code paths. The frontier is also built twice from one small
library graph, with a plan bonding to a homeless cell and without any plan, and must come
out the same; and test_acceptance's P18 (no xref names a plan) runs over a synthetic
brain/data, since that gate is otherwise corpus-only.

Run: python3 brain/test_plan_cells.py
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tools"))
sys.path.insert(0, str(HERE.parent))

import authority_contracts  # noqa: E402
import build_cell_shards  # noqa: E402
import build_cells as bcells  # noqa: E402
import build_common as bc  # noqa: E402
import plans_layer as pl  # noqa: E402
from scripts.tauceti_plans import build as producer  # noqa: E402
from scripts.tauceti_plans.test_build import make_inputs  # noqa: E402

ALPHA = "tauceti:TauCetiRoadmap/Alpha"
BETA = "tauceti:TauCetiRoadmap/Beta"
GAMMA = "tauceti:Completed/Gamma"
SUB = "tauceti:TauCetiRoadmap/Alpha/Sub"
A_L0 = f"{ALPHA}#layer-0-abhyankars-lemma"
DECL = "decl:Mathlib:Nat.succ_le"
PAGE = "xref:stacks:0A1B"
PAPER = "lit:0704.0001"


def organ_layer(*, with_plans: bool = True) -> tuple[dict[str, dict], dict[str, list]]:
    """nodes and edges_by_kind, faceted the way build_common leaves them."""
    nodes = [
        {"id": "path:Mathlib", "type": "container", "label": "Mathlib"},
        {"id": DECL, "type": "decl", "label": "Nat.succ_le"},
        {"id": PAGE, "type": "ext", "db": "stacks", "label": "Tag 0A1B"},
        {"id": PAPER, "type": "literature", "label": "a paper", "arxiv_id": "0704.0001"},
    ]
    edges = [
        bc._edge("path:Mathlib", DECL, "contains", "theoremgraph", "tree", "p", "high", {}),
        bc._edge(DECL, PAGE, "xref", "stacks", "@[stacks] attribute", "p", "high", {}),
    ]
    if with_plans:
        layer = pl.build_layer(pl.load_export(EXPORT), node_ids={n["id"] for n in nodes})
        nodes += layer.containers + layer.nodes
        edges += layer.edges
        # a nested roadmap with no layers of its own, under Alpha
        nodes.append({"id": SUB, "type": "plan", "plan_kind": "roadmap", "label": "Sub"})
        edges.append(pl._edge(ALPHA, SUB, "contains", "tree", layer.edges[0]["provenance"]["pin"], {}))
    bc.apply_facets(nodes, edges, [])
    bc.aggregate_facets(nodes, edges)
    by_kind: dict[str, list] = defaultdict(list)
    for e in edges:
        by_kind[e["kind"]].append(e)
    return {n["id"]: n for n in nodes}, by_kind


def run_cells(nodes, by_kind):
    stats, prov = Counter(), bcells.Prov()
    cells, owner, sup_organs, merged = bcells.build_cells(nodes, by_kind, [], stats, prov)
    co = bcells.attach_pages(cells, owner, nodes,
                             [e for e in by_kind["xref"] if not bcells.is_plan_edge(e)],
                             sup_organs, stats, prov)
    with tempfile.TemporaryDirectory() as tmp:
        links = Path(tmp) / "edges_links.jsonl"
        links.write_text("")
        synapses = bcells.build_synapses(cells, owner, by_kind, co, merged, stats, prov,
                                         supercells=set(sup_organs),
                                         page_areas=bcells.page_areas(sup_organs),
                                         links_path=links)
    return cells, owner, synapses, stats


def setUpModule() -> None:
    global TMP, EXPORT
    TMP = Path(tempfile.mkdtemp(prefix="plan-cells-test-"))
    EXPORT = TMP / "export"
    producer.build(make_inputs(str(TMP)), str(EXPORT))


def tearDownModule() -> None:
    shutil.rmtree(TMP, ignore_errors=True)


class PlanCells(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.nodes, cls.by_kind = organ_layer()
        cls.cells, cls.owner, cls.synapses, cls.stats = run_cells(cls.nodes, cls.by_kind)
        cls.syn = {(s["src"], s["dst"]): s for s in cls.synapses}

    def syn_between(self, a: str, b: str) -> dict:
        return self.syn[(a, b) if a < b else (b, a)]

    def test_a_roadmap_is_one_cell_and_its_layers_are_its_organs_in_order(self) -> None:
        cell = self.cells[f"cell:{ALPHA}"]
        self.assertEqual(cell["anchor"], ALPHA)
        self.assertEqual(cell["label"], "Alpha theory")
        organs = cell["organs"]
        self.assertEqual([o["kind"] for o in organs], ["plan"] * len(organs))
        self.assertEqual((organs[0]["id"], organs[0]["bond"]), (ALPHA, "exact"))
        layers = organs[1:]
        self.assertEqual([o["bond"] for o in layers], ["layer"] * 3)
        self.assertEqual([self.nodes[o["id"]]["ordinal"] for o in layers], [0, 1, 2])
        self.assertEqual(cell["supercells"], ["path:Plans/TauCeti/math.NT"])
        # bit 16 alone: Alpha's nodes cite Stacks and arXiv, both as `cites` edges, so
        # base-graph bit 7 and never bit 3 (a plan has no xref); the cell holds no page
        # or statement organ either, and a plan is no formalization
        layer_f = self.nodes[A_L0]["f"]
        self.assertFalse(layer_f & bc.F_ANY_XREF, layer_f)
        self.assertTrue(layer_f & bc.F_LITERATURE, layer_f)
        self.assertTrue(layer_f & bc.F_PLAN, layer_f)
        self.assertFalse([nid for nid, n in self.nodes.items()
                          if n.get("type") == "plan" and n.get("f", 0) & bc.F_ANY_XREF])
        self.assertEqual(cell["f"], bc.F_PLAN)

    def test_the_id_prefix_and_the_facet_bit_name_the_same_cells(self) -> None:
        # a synapse row carries no `f`, so the Worker and query.py mark a partner by its id
        import query
        by_bit = {cid for cid, c in self.cells.items() if c.get("f", 0) & bc.F_PLAN}
        self.assertTrue(by_bit)
        self.assertLess(len(by_bit), len(self.cells))
        self.assertEqual(by_bit, {cid for cid in self.cells if cid.startswith("cell:tauceti:")})
        self.assertEqual(by_bit, {cid for cid in self.cells if query.plan_mark(cid)})

    def test_every_plan_node_is_owned_by_exactly_its_roadmap_cell(self) -> None:
        for nid, node in self.nodes.items():
            if node.get("type") != "plan":
                continue
            roadmap = nid.split("#", 1)[0]
            self.assertEqual(self.owner[nid], f"cell:{roadmap}", nid)
        self.assertEqual(self.stats["plan_cells"], 4)
        self.assertNotIn("plan_layers_without_roadmap", self.stats)

    def test_placement_follows_the_topic_and_a_nested_roadmap_names_its_parent(self) -> None:
        self.assertEqual(self.cells[f"cell:{GAMMA}"]["supercells"],
                         ["path:Plans/TauCeti/unclassified"])
        sub = self.cells[f"cell:{SUB}"]
        self.assertEqual(sub["supercells"], ["path:Plans/TauCeti/math.NT"])
        self.assertEqual(sub["organs"][0]["parent"], ALPHA)
        self.assertNotIn("parent", self.cells[f"cell:{ALPHA}"]["organs"][0])

    def test_a_plan_citing_a_page_leaves_the_page_with_its_library_cell(self) -> None:
        decl_cell = self.owner[DECL]
        self.assertEqual(self.owner[PAGE], decl_cell)
        self.assertIn(PAGE, [o["id"] for o in self.cells[decl_cell]["organs"]])
        self.assertNotIn("page_co_claimed", self.stats)

    def test_plan_bonds_are_synapses_of_their_own_kinds(self) -> None:
        alpha, beta, decl = f"cell:{ALPHA}", f"cell:{BETA}", self.owner[DECL]
        self.assertEqual(self.syn_between(alpha, beta)["kinds"], {"plan-depends": 2})
        # two layers name Nat.succ_le: one synapse, a trace per layer
        alpha_decl = self.syn_between(alpha, decl)
        self.assertEqual(alpha_decl["kinds"], {"plan-mentions": 2, "plan-xref": 1})
        self.assertEqual(sorted(t["src"] for t in alpha_decl["traces"]
                                if t["kind"] == "plan-mentions"),
                         [A_L0, f"{ALPHA}#layer-1--second"])
        kinds = {k for s in self.synapses for k in s["kinds"]}
        self.assertTrue(kinds <= set(bcells.PLAN_SYNAPSE_KIND.values()), kinds)
        # Gamma -> Beta rests only on the atlas's copy: held, so no bond at all
        self.assertNotIn(tuple(sorted((f"cell:{GAMMA}", beta))), self.syn)

    def test_a_cited_paper_with_no_atom_is_counted_not_bonded(self) -> None:
        self.assertEqual(self.stats["unowned_plan-cites"], 1)

    def test_the_card_payload_is_the_same_in_the_builder_and_its_verifier(self) -> None:
        for organ in self.cells[f"cell:{ALPHA}"]["organs"]:
            built = build_cell_shards.organ_payload(organ, self.nodes)
            self.assertEqual(built, authority_contracts._organ_payload(organ, self.nodes))
        layer0 = next(o for o in self.cells[f"cell:{ALPHA}"]["organs"] if o["id"] == A_L0)
        card = build_cell_shards.organ_payload(layer0, self.nodes)
        self.assertEqual((card["plan_kind"], card["key"], card["state"]),
                         ("layer", "Layer 0", "done"))
        self.assertEqual(card["arxiv_ids"], ["0704.0001", "2101.01234"])
        self.assertEqual(card["stacks_tags"], ["0A1B"])
        self.assertIn("TauCeti.Foo.ba", card["planned_names"])

    def test_the_organ_itself_carries_the_card(self) -> None:
        anchor = self.cells[f"cell:{ALPHA}"]["organs"][0]
        self.assertEqual((anchor["plan_kind"], anchor["topic"], anchor["origin"]),
                         ("roadmap", "math.NT", "active"))
        self.assertEqual(anchor["source"]["path"], "TauCetiRoadmap/Alpha/README.md")


class AreaPage(unittest.TestCase):
    def test_a_plan_citing_an_area_page_bonds_to_the_area(self) -> None:
        # Two Mathlib decls in one folder both claim a Stacks page: by rule 4 it is an
        # organ of their folder, owned by no cell. A layer citing it bonds to the folder.
        area, page = "path:Mathlib/Topology", "xref:stacks:0ABC"
        roadmap, layer = "tauceti:TauCetiRoadmap/T", "tauceti:TauCetiRoadmap/T#layer-0-t"
        topic = "path:Plans/TauCeti/math.GN"
        nodes = [{"id": "path:Mathlib", "type": "container", "label": "Mathlib"},
                 {"id": area, "type": "container", "label": "Topology"},
                 {"id": "decl:Mathlib:A", "type": "decl", "label": "A"},
                 {"id": "decl:Mathlib:B", "type": "decl", "label": "B"},
                 {"id": page, "type": "ext", "db": "stacks", "label": "Tag 0ABC"},
                 {"id": topic, "type": "container", "label": "math.GN"},
                 {"id": roadmap, "type": "plan", "plan_kind": "roadmap", "label": "T"},
                 {"id": layer, "type": "plan", "plan_kind": "layer", "label": "L0",
                  "ordinal": 0}]
        edges = [bc._edge("path:Mathlib", area, "contains", "t", "m", "p", "high", {}),
                 bc._edge(area, "decl:Mathlib:A", "contains", "t", "m", "p", "high", {}),
                 bc._edge(area, "decl:Mathlib:B", "contains", "t", "m", "p", "high", {}),
                 bc._edge("decl:Mathlib:A", page, "xref", "stacks", "m", "p", "high", {}),
                 bc._edge("decl:Mathlib:B", page, "xref", "stacks", "m", "p", "high", {}),
                 pl._edge(topic, roadmap, "contains", "tree", "r", {}),
                 pl._edge(roadmap, layer, "contains", "tree", "r", {}),
                 pl._edge(layer, page, "cites", "pattern-scan", "r", {})]
        by_kind: dict[str, list] = defaultdict(list)
        for e in edges:
            by_kind[e["kind"]].append(e)
        _cells, owner, synapses, stats = run_cells({n["id"]: n for n in nodes}, by_kind)
        self.assertNotIn(page, owner)          # an area page owns no cell
        bond = [s for s in synapses if {s["src"], s["dst"]} == {f"cell:{roadmap}", area}]
        self.assertEqual(len(bond), 1)
        self.assertEqual(bond[0]["kinds"], {"plan-xref": 1})
        self.assertNotIn("unowned_plan-xref", stats)


class WithoutPlans(unittest.TestCase):
    def test_no_plan_nodes_means_nothing_about_plans_anywhere(self) -> None:
        nodes, by_kind = organ_layer(with_plans=False)
        cells, owner, synapses, stats = run_cells(nodes, by_kind)
        self.assertFalse([k for k in stats if "plan" in k], stats)
        self.assertFalse([c for c in cells if c.startswith("cell:tauceti:")])
        self.assertEqual(owner[PAGE], owner[DECL])


class Frontier(unittest.TestCase):
    def test_a_plan_cell_is_never_homeless(self) -> None:
        import build_frontier
        nodes, by_kind = organ_layer()
        cells, _owner, synapses, _stats = run_cells(nodes, by_kind)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)

            def dump(name: str, rows: list[dict]) -> Path:
                path = d / name
                with path.open("w", encoding="utf-8") as fh:
                    fh.write(json.dumps({"_meta": {"generated_at": "t"}}) + "\n")
                    for row in rows:
                        fh.write(json.dumps(row) + "\n")
                return path
            # one homeless concept cell beside the plan and decl cells
            nodes_list = list(nodes.values()) + [{"id": "Q1", "type": "concept", "label": "x"}]
            cell_rows = sorted(cells.values(), key=lambda c: c["id"]) + [
                {"id": "cell:Q1", "anchor": "Q1", "label": "x",
                 "organs": [{"kind": "concept", "id": "Q1", "label": "x"}]}]
            overrides = d / "overrides.jsonl"
            overrides.write_text("")
            with redirect_stdout(StringIO()):
                build_frontier.build_frontier(
                    cells_path=dump("cells.jsonl", cell_rows),
                    nodes_path=dump("nodes.jsonl", nodes_list),
                    synapses_path=dump("synapses.jsonl", synapses),
                    edges_path=None, suitability_overrides_path=overrides,
                    secondary_only_path=None, frontier_output=d / "frontier.jsonl",
                    graph_output=d / "frontier_graph.json",
                    review_output=d / "frontier_review.jsonl", generated_at="t")
            graph = json.loads((d / "frontier_graph.json").read_text())
        self.assertEqual(graph["cells"], ["cell:Q1"])

    # A plan bonding to a HOMELESS cell: concept Q claims Stacks page P, so P is Q's page
    # organ (ring 1) and a layer citing P makes a plan-xref synapse cell:R <-> cell:Q.
    # build_frontier skips every synapse with a plan endpoint, so each output must be
    # what the same library graph with no plan node or edge at all gives.
    HD, HD2 = "decl:Mathlib:Foo.bar", "decl:Mathlib:Foo.baz"
    HQ, HQ2 = "Q100", "Q200"
    HP, HP2 = "xref:stacks:0ZZZ", "xref:stacks:0YYY"
    HR, HL = "tauceti:TauCetiRoadmap/Alg", "tauceti:TauCetiRoadmap/Alg#layer-0-a"

    def homeless_layer(self, *, with_plans: bool, relates: bool):
        topic = "path:Plans/TauCeti/math.AG"
        nodes = [
            {"id": "path:Mathlib", "type": "container", "label": "Mathlib"},
            {"id": "path:Mathlib/Algebra", "type": "container", "label": "Algebra"},
            {"id": self.HD, "type": "decl", "label": "Foo.bar"},
            {"id": self.HD2, "type": "decl", "label": "Foo.baz"},
            {"id": self.HQ, "type": "concept", "label": "Foo concept"},
            {"id": self.HP, "type": "ext", "db": "stacks", "label": "Tag 0ZZZ"},
            {"id": self.HP2, "type": "ext", "db": "stacks", "label": "Tag 0YYY"},
        ]
        e = bc._edge
        edges = [
            e("path:Mathlib", "path:Mathlib/Algebra", "contains", "theoremgraph", "tree",
              "p", "high", {}),
            e("path:Mathlib/Algebra", self.HD, "contains", "theoremgraph", "tree", "p",
              "high", {}),
            e("path:Mathlib/Algebra", self.HD2, "contains", "theoremgraph", "tree", "p",
              "high", {}),
            e(self.HD, self.HD2, "depends", "mathlib_deps", "kernel extraction", "p",
              "high", {}),
            e(self.HQ, self.HP, "xref", "wikidata", "Stacks tag", "p", "high", {}),
            e(self.HD, self.HP2, "xref", "stacks", "@[stacks] attribute", "p", "high", {}),
        ]
        if relates:
            # a library neighbour, so Q's stateability, top and formal weight are
            # computed; and a second homeless concept, so the graph has an edge
            nodes.append({"id": self.HQ2, "type": "concept", "label": "Second concept"})
            edges += [
                e(self.HQ, self.HD, "relates", "wikidata", "relates", "p", "medium", {}),
                e(self.HQ2, self.HQ, "relates", "wikidata", "relates", "p", "medium", {}),
            ]
        if with_plans:
            nodes += [
                {"id": "path:Plans", "type": "container", "label": "Plans"},
                {"id": "path:Plans/TauCeti", "type": "container", "label": "Tau Ceti"},
                {"id": topic, "type": "container", "label": "math.AG"},
                {"id": self.HR, "type": "plan", "plan_kind": "roadmap", "label": "Alg"},
                {"id": self.HL, "type": "plan", "plan_kind": "layer", "label": "Layer 0",
                 "ordinal": 0},
            ]
            edges += [
                pl._edge("path:Plans", "path:Plans/TauCeti", "contains", "tree", "r", {}),
                pl._edge("path:Plans/TauCeti", topic, "contains", "tree", "r", {}),
                pl._edge(topic, self.HR, "contains", "tree", "r", {}),
                pl._edge(self.HR, self.HL, "contains", "tree", "r", {}),
                pl._edge(self.HL, self.HP, "cites", "pattern-scan", "r",
                         {"system": "stacks"}),
            ]
        bc.apply_facets(nodes, edges, [])
        bc.aggregate_facets(nodes, edges)
        edges.sort(key=lambda x: (bc.KIND_ORDER.index(x["kind"]), x["src"], x["dst"]))
        by_kind: dict[str, list] = defaultdict(list)
        for edge in edges:
            by_kind[edge["kind"]].append(edge)
        return {n["id"]: n for n in nodes}, by_kind, edges

    def frontier_of(self, *, with_plans: bool, relates: bool, plan_as_src: bool = False):
        """(synapses, frontier _meta, frontier rows, frontier graph, review rows)."""
        import build_frontier
        nodes, by_kind, edges = self.homeless_layer(with_plans=with_plans, relates=relates)
        cells, owner, synapses, _stats = run_cells(nodes, by_kind)
        self.assertEqual(owner[self.HP], f"cell:{self.HQ}")     # P is Q's page organ
        if plan_as_src:
            synapses = [{**s, "src": s["dst"], "dst": s["src"]}
                        if s["dst"] == f"cell:{self.HR}" else s for s in synapses]
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)

            def dump(name: str, rows: list[dict]) -> Path:
                path = d / name
                with path.open("w", encoding="utf-8") as fh:
                    fh.write(json.dumps({"_meta": {"generated_at": "t"}}) + "\n")
                    for row in rows:
                        fh.write(json.dumps(row) + "\n")
                return path
            overrides = d / "overrides.jsonl"
            overrides.write_text("")
            with redirect_stdout(StringIO()):
                build_frontier.build_frontier(
                    cells_path=dump("cells.jsonl", [cells[k] for k in sorted(cells)]),
                    nodes_path=dump("nodes.jsonl", [nodes[k] for k in sorted(nodes)]),
                    synapses_path=dump("synapses.jsonl", synapses),
                    edges_path=dump("edges.jsonl", edges),
                    suitability_overrides_path=overrides, secondary_only_path=None,
                    frontier_output=d / "frontier.jsonl",
                    graph_output=d / "frontier_graph.json",
                    review_output=d / "frontier_review.jsonl", generated_at="t")
            frontier = [json.loads(x) for x in
                        (d / "frontier.jsonl").read_text().splitlines()]
            graph = json.loads((d / "frontier_graph.json").read_text())
            review = [json.loads(x) for x in
                      (d / "frontier_review.jsonl").read_text().splitlines()]
        meta = frontier[0]["_meta"]
        # `inputs` counts every cell and synapse row read, plans' included: the one
        # field that may differ between the two builds
        meta.pop("inputs")
        return synapses, meta, frontier[1:], graph, review

    def assert_plan_changes_no_frontier_output(self, *, relates: bool
                                               ) -> tuple[list[dict], dict]:
        lib_syn, *without = self.frontier_of(with_plans=False, relates=relates)
        # A synapse is undirected and stored with the smaller id as src, so beside a
        # `cell:Q…` the plan cell is always dst; as src it must be skipped all the same.
        for plan_as_src in (False, True):
            plan_syn, *with_plans = self.frontier_of(with_plans=True, relates=relates,
                                                     plan_as_src=plan_as_src)
            # the fixture does what it says: a plan-xref synapse joins the plan cell to
            # Q, and it is the only synapse the plans add
            ends = (f"cell:{self.HQ}", f"cell:{self.HR}")
            bond = [s["kinds"] for s in plan_syn
                    if (s["src"], s["dst"]) == (ends[::-1] if plan_as_src else ends)]
            self.assertEqual(bond, [{"plan-xref": 1}])
            self.assertEqual(len(plan_syn), len(lib_syn) + 1)
            for name, got, want in zip(("frontier _meta", "frontier rows", "frontier graph",
                                        "frontier review"), with_plans, without):
                self.assertEqual(got, want, f"{name}, plan as src: {plan_as_src}")
        _meta, rows, graph, _review = without
        return rows, graph

    def test_a_plan_bond_to_a_homeless_cell_changes_no_frontier_output(self) -> None:
        (row,), graph = self.assert_plan_changes_no_frontier_output(relates=True)
        q, q2 = f"cell:{self.HQ}", f"cell:{self.HQ2}"
        self.assertEqual((row["cells"], graph["cells"]), ([q, q2], [q, q2]))
        # every compared figure is really computed. Q has two library neighbours, one of
        # them a decl cell, so ring-1 stateability 1/2 (a plan counted makes it 1/3), and
        # its top score is its two relates bonds (a plan counted makes it 3)
        self.assertEqual(row["mean_stateability"], 0.5)
        self.assertEqual([(t["cell"], t["score"]) for t in row["top"]], [(q, 2), (q2, 1)])
        self.assertEqual(graph["formal"], {q: {"Mathlib": 1}})
        self.assertEqual(graph["edges"], [[0, 1, 1]])

    def test_a_homeless_cell_bonded_only_to_a_plan_stays_isolated(self) -> None:
        (row,), graph = self.assert_plan_changes_no_frontier_output(relates=False)
        self.assertEqual(graph["cells"], [f"cell:{self.HQ}"])
        # no library neighbour: no stateability (an isolated ring-1 cell), score 0
        self.assertIsNone(row["mean_stateability"])
        self.assertEqual(row["top"][0]["score"], 0)
        self.assertEqual(row["prox"]["s"], [0])


class AcceptanceP18(unittest.TestCase):
    """brain/test_acceptance.py P18, no xref names a plan. test_acceptance is a corpus-only
    gate (it reads the gitignored brain/data of a build), so its main() runs here over a
    small synthetic brain/data and only the P18 line of its report is read."""

    D, P, Q = "decl:Mathlib:Foo.bar", "xref:stacks:0ZZZ", "Q100"
    R, L = "tauceti:TauCetiRoadmap/Alg", "tauceti:TauCetiRoadmap/Alg#layer-0-a"

    def p18(self, extra_edges: tuple[dict, ...] = (), *,
            extra_nodes: tuple[dict, ...] = (), community: list[dict] | None = None,
            xref_index: object = None, xref_text: str | None = None,
            links: list[dict] | None = None) -> tuple[str, list[str]]:
        import re
        from unittest import mock
        import test_acceptance as ta
        nodes = [{"id": "path:Mathlib", "type": "container", "label": "Mathlib"},
                 {"id": self.D, "type": "decl", "label": "Foo.bar"},
                 {"id": self.P, "type": "ext", "db": "stacks", "label": "Tag 0ZZZ"},
                 {"id": self.Q, "type": "concept", "label": "Foo concept"},
                 {"id": self.R, "type": "plan", "plan_kind": "roadmap", "label": "Alg"},
                 {"id": self.L, "type": "plan", "plan_kind": "layer", "label": "L0"},
                 *extra_nodes]
        edges = [bc._edge("path:Mathlib", self.D, "contains", "theoremgraph", "t", "p",
                          "high", {}),
                 bc._edge(self.Q, self.P, "xref", "wikidata", "Stacks tag", "p", "high", {}),
                 bc._edge(self.D, self.P, "xref", "stacks", "@[stacks]", "p", "high", {}),
                 pl._edge(self.R, self.L, "contains", "tree", "r", {}),
                 pl._edge(self.L, self.P, "cites", "pattern-scan", "r", {"system": "stacks"}),
                 *extra_edges]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "brain" / "data"
            data.mkdir(parents=True)

            def dump(path: Path, rows) -> Path:
                path.write_text("".join(json.dumps(r) + "\n" for r in rows))
                return path
            meta = [{"_meta": {"generated_at": "t"}}]
            registry = root / "catalog" / "data" / "source_registry.json"
            registry.parent.mkdir(parents=True)
            registry.write_text(json.dumps({
                "spine": {"key": "wikidata", "name": "Wikidata"},
                "edge_sources": {k: {"name": k} for k in ("theoremgraph", "stacks")},
                "frontier_sources": {"tauceti_plans": {"name": "Tau Ceti plans"}},
                "crossref_sources": {"stacks": {"name": "Stacks"}}}))
            index = root / "site" / "assets" / "brain" / "xref_index.json"
            if xref_index is not None or xref_text is not None:
                index.parent.mkdir(parents=True)
                index.write_text(xref_text if xref_text is not None else json.dumps(xref_index))
            if community is not None:
                dump(data / "community_edges.jsonl", community)
            if links is not None:
                dump(data / "edges_links.jsonl", links)
            paths = {"ROOT": root, "DATA": data, "REGISTRY": registry,
                     "NODES": dump(data / "nodes.jsonl", meta + nodes),
                     "EDGES": dump(data / "edges.jsonl", meta + edges),
                     "EDGES_LINKS": data / "edges_links.jsonl",
                     "EXTERNAL": root / "catalog" / "data" / "external",
                     "TAGS": root / "catalog" / "data" / "mathlib_tag_xrefs.jsonl",
                     "COMMUNITY_EDGES": data / "community_edges.jsonl",
                     "XREF_INDEX": index}
            out = StringIO()
            with mock.patch.multiple(ta, **paths), redirect_stdout(out):
                self.rc = ta.main()
        lines = out.getvalue().splitlines()
        # the summary line: passed, counted and hard failures, as main() derives its exit
        summary = next(re.match(r"(\d+)/(\d+) passed \((\d+) hard failures", line)
                       for line in lines if re.match(r"\d+/\d+ passed \(", line))
        self.summary = tuple(int(g) for g in summary.groups())
        at = next(i for i, line in enumerate(lines) if re.match(r"\[[A-Z ]+\] P18 ", line))
        details = []
        for line in lines[at + 1:]:
            if not line.startswith("        - "):
                break
            details.append(line[len("        - "):])
        return lines[at][1:lines[at].index("]")], details

    def test_a_plan_citing_a_stacks_tag_passes(self) -> None:
        self.assertEqual(self.p18(community=[]), ("PASS", []))
        # library ids that only look like a plan's: Tau Ceti's declarations, and a
        # library folder whose name starts with "Plans"
        lookalikes = tuple(bc._edge(src, self.P, "xref", "stacks", "m", "p", "high", {})
                           for src in ("decl:TauCeti:Foo.bar", "path:PlansLib/Algebra"))
        self.assertEqual(self.p18(lookalikes), ("PASS", []))

    def test_any_xref_naming_a_plan_fails(self) -> None:
        cases = {
            # the pre-eee5b874 shape: a layer's Stacks citation as an xref
            "a plan's xref": [pl._edge(self.L, self.P, "xref", "pattern-scan", "r",
                                       {"system": "stacks"})],
            "a plan's provenance alone": [pl._edge(self.Q, self.P, "xref", "m", "r", {})],
            "a tauceti: id that is no node": [
                bc._edge(self.D, "tauceti:TauCetiRoadmap/Gone", "xref", "stacks", "m",
                         "p", "high", {})],
            "a plan cell": [bc._edge(self.D, f"cell:{self.R}", "xref", "stacks", "m", "p",
                                     "high", {})],
            "the plans root": [bc._edge("path:Plans", self.P, "xref", "stacks", "m", "p",
                                        "high", {})],
            "a plans container": [bc._edge("path:Plans/TauCeti", self.P, "xref", "stacks",
                                           "m", "p", "high", {})],
        }
        for name, extra in cases.items():
            with self.subTest(name):
                tag, details = self.p18(tuple(extra))
                self.assertEqual(tag, "FAIL")
                self.assertIn("1 base-graph xref rows name a plan", details[0])
        with self.subTest("a type-plan node under another prefix"):
            tag, details = self.p18(
                (bc._edge(self.D, "plan:Other", "xref", "stacks", "m", "p", "high", {}),),
                extra_nodes=({"id": "plan:Other", "type": "plan", "label": "Other"},))
            self.assertEqual(tag, "FAIL")
            self.assertIn("plan:Other", details[0])
        with self.subTest("a graduated community xref"):
            tag, details = self.p18(community=[
                {"src": self.Q, "dst": self.P, "kind": "xref"},
                {"src": f"cell:{self.R}", "dst": self.P, "kind": "xref"}])
            self.assertEqual(tag, "FAIL")
            self.assertEqual(len(details), 1)
            self.assertIn("1 community xref rows (community_edges.jsonl) name a plan",
                          details[0])

    def test_the_index_on_disk_is_reported_not_gated(self) -> None:
        # build_shards writes xref_index.json after this gate: the one on disk is the
        # previous build's, and a red gate would stop the build that replaces it
        for index, named in (({self.P: [self.Q, self.D, self.L]}, self.L),
                             ({f"cell:{self.R}": [self.Q]}, f"cell:{self.R}")):
            tag, details = self.p18(xref_index=index)
            self.assertEqual(tag, "PASS")
            self.assertEqual(len(details), 1)
            self.assertTrue(details[0].startswith("NOTE:"), details)
            self.assertIn(f"names 1 plan ids, e.g. ['{named}']", details[0])
        self.assertEqual(self.p18(xref_index={self.P: [self.Q, self.D]}), ("PASS", []))

    # From the lead's review of bee20698 (K30-K37), adapted to the helper above.
    def test_a_graduated_relates_mentions_cites_or_matches_on_a_plan_passes(self) -> None:
        # P18 is xref-only; the harvest drops matches on a plan before it gets here
        for kind in ("relates", "mentions", "cites", "matches"):
            self.assertEqual(self.p18(community=[{"src": self.R, "dst": self.Q, "kind": kind}]),
                             ("PASS", []), kind)

    def test_every_offending_row_is_counted(self) -> None:
        two = [{"src": self.R, "dst": self.P, "kind": "xref"},
               {"src": self.L, "dst": self.P, "kind": "xref"}]
        _tag, details = self.p18(community=two)
        self.assertIn("2 community xref rows", details[0])
        _tag, details = self.p18(tuple(bc._edge(s, self.P, "xref", "stacks", "m", "p", "high", {})
                                       for s in (self.R, self.L)))
        self.assertIn("2 base-graph xref rows", details[0])

    def test_an_index_of_another_shape_is_a_note_not_a_failure(self) -> None:
        for index in (["tauceti:x"], {self.P: "Q1"}, {self.P: None}):
            self.assertEqual(self.p18(xref_index=index)[0], "PASS", index)

    def test_a_community_xref_naming_a_plan_by_dst_or_provenance_fails(self) -> None:
        for row in ({"src": self.Q, "dst": self.R, "kind": "xref"},
                    {"src": self.Q, "dst": self.P, "kind": "xref",
                     "provenance": {"source": pl.SOURCE}}):
            self.assertEqual(self.p18(community=[row])[0], "FAIL", row)

    def test_the_links_rows_are_scanned_too(self) -> None:
        bad = [bc._edge(self.R, self.P, "xref", "stacks", "m", "p", "high", {})]
        self.assertEqual(self.p18(links=bad)[0], "FAIL")

    def test_p18_reads_the_files_the_build_writes_and_folds(self) -> None:
        import build_shards
        import harvest_community_edges as harvest
        import test_acceptance as ta
        self.assertEqual(ta.COMMUNITY_EDGES, harvest.OUT)
        self.assertEqual(ta.XREF_INDEX, ta.ROOT / "site" / "assets" / "brain" / "xref_index.json")
        self.assertIn('ROOT / "brain" / "data" / "community_edges.jsonl"',
                      Path(build_shards.__file__).read_text(encoding="utf-8"))

    def test_a_red_p18_alone_fails_the_exit(self) -> None:
        # main()'s own report over checks where only P18 differs (the lead's KT1): the
        # synthetic build below fails other checks, so its exit code can't show this
        import test_acceptance as ta
        ok = [("P1", "d", True, []), ("P16", "d", "skip", []), ("P18", "d", True, [])]
        red = ok[:2] + [("P18", "d", False, ["an xref names a plan"])]
        with redirect_stdout(StringIO()):
            self.assertEqual(ta.report(ok), 0)
            self.assertEqual(ta.report(red), 1)
            self.assertEqual(ta.report([("P3", "d", False, [])] + ok), 1)

    def test_a_red_p18_is_a_hard_failure_and_a_nonzero_exit(self) -> None:
        # the synthetic build fails other checks too (it is no full build), so the exit
        # code alone can't show P18's part: a red P18 passes one fewer and fails one more
        # hard, on the same build otherwise
        self.assertEqual(self.p18()[0], "PASS")
        passed, counted, hard = self.summary
        self.assertEqual(self.p18(community=[{"src": self.R, "dst": self.P, "kind": "xref"}])[0],
                         "FAIL")
        self.assertEqual(self.summary, (passed - 1, counted, hard + 1))
        self.assertNotEqual(self.rc, 0)

    def test_an_unreadable_index_is_a_note(self) -> None:
        tag, details = self.p18(xref_text="{not json")
        self.assertEqual(tag, "PASS")
        self.assertTrue(any("unreadable" in d for d in details), details)


class Search(unittest.TestCase):
    """brain/query.py search: a plan ranks after every atom and supercell (SCHEMA "Plan cells")."""

    def run_search(self, text: str, labels: list[dict], supercells: dict) -> list[str]:
        return [hit["id"] for hit in self.hits(text, labels, supercells)]

    def hits(self, text: str, labels: list[dict], supercells: dict) -> list[dict]:
        import argparse
        import query
        with tempfile.TemporaryDirectory() as tmp:
            shards = Path(tmp)
            (shards / "labels.json").write_text(json.dumps(labels))
            (shards / "supercells.json").write_text(json.dumps({"supercells": supercells}))
            saved, query.SHARDS = query.SHARDS, shards
            out = StringIO()
            try:
                with redirect_stdout(out):
                    query.cmd_search(argparse.Namespace(text=text, type=None, limit=10))
            finally:
                query.SHARDS = saved
        return json.loads(out.getvalue())["hits"]

    def test_a_plan_titled_like_the_topic_ranks_last(self) -> None:
        # labels.json sorts the plan first, as a roadmap's layer titles make it in real data
        labels = [{"id": f"cell:{ALPHA}", "label": "Class field theory", "f": bc.F_PLAN,
                   "aka": ["Artin reciprocity"]},
                  {"id": "cell:Q1", "label": "Class field theory of a local field", "f": 0}]
        supercells = {"path:Mathlib/NumberTheory/ClassField": {"label": "Class field theory"}}
        self.assertEqual(self.run_search("class field theory", labels, supercells),
                         ["cell:Q1", "path:Mathlib/NumberTheory/ClassField", f"cell:{ALPHA}"])
        # a plan still answers a search nothing else matches
        self.assertEqual(self.run_search("artin reciprocity", labels, supercells),
                         [f"cell:{ALPHA}"])

    def test_a_search_marks_a_plan_and_a_folder_of_plans_and_nothing_else(self) -> None:
        # the annotation agents' brain_search returns these rows as they are
        labels = [{"id": f"cell:{ALPHA}", "label": "Tau Ceti theory", "f": bc.F_PLAN},
                  {"id": "cell:Q1", "label": "Tau Ceti (star)", "f": 0}]
        supercells = {"path:Plans": {"label": "Tau Ceti plans"},
                      "path:Plans/TauCeti": {"label": "Tau Ceti"},
                      "path:TauCeti": {"label": "Tau Ceti library"},
                      "path:PlansOfAnotherKind": {"label": "Tau Ceti, other"}}
        hits = self.hits("tau ceti", labels, supercells)
        self.assertEqual(len(hits), 6)
        self.assertEqual({h["id"] for h in hits if h.get("plan") is True},
                         {f"cell:{ALPHA}", "path:Plans", "path:Plans/TauCeti"})
        self.assertEqual({h["id"] for h in hits if "plan" not in h},
                         {"cell:Q1", "path:TauCeti", "path:PlansOfAnotherKind"})
        # the marker is the first key, before the id, wherever a row carries it
        for h in hits:
            if "plan" in h:
                self.assertEqual(list(h)[:2], ["plan", "id"], h["id"])

    def test_a_labels_row_is_a_plan_by_its_bit_or_its_id(self) -> None:
        # as the Worker reads one (brain.ts isPlanRow): a row with one and not the other
        # ranks last and is marked, rather than passing for a library cell
        labels = [{"id": "cell:plansource:Roadmap/Other", "label": "Zorblax roadmap",
                   "f": bc.F_PLAN},
                  {"id": "cell:tauceti:TauCetiRoadmap/NoBit", "label": "Zorblax plan", "f": 0},
                  {"id": "cell:Q1", "label": "Zorblax theorem", "f": 0}]
        hits = self.hits("zorblax", labels, {})
        self.assertEqual([(h["id"], h.get("plan")) for h in hits],
                         [("cell:Q1", None), ("cell:plansource:Roadmap/Other", True),
                          ("cell:tauceti:TauCetiRoadmap/NoBit", True)])
        self.assertEqual([list(h)[:2] for h in hits[1:]], [["plan", "id"]] * 2)

    # From the lead's review of 5b8d1b97 (their KQ5 and KQ6 for search).
    def test_search_marks_no_library_id_that_only_resembles_a_roadmaps(self) -> None:
        labels = [{"id": "cell:taucetiLib", "label": "Zorblax", "f": 0},
                  {"id": "cell:Q9#tauceti:x", "label": "Zorblax two", "f": 0}]
        self.assertEqual([(h["id"], "plan" in h) for h in self.hits("zorblax", labels, {})],
                         [("cell:taucetiLib", False), ("cell:Q9#tauceti:x", False)])

    def test_a_plan_row_without_an_id_is_still_marked(self) -> None:
        self.assertEqual(self.hits("zorblax", [{"label": "Zorblax roadmap", "f": bc.F_PLAN}], {}),
                         [{"plan": True, "label": "Zorblax roadmap", "f": bc.F_PLAN}])


class Cards(unittest.TestCase):
    """brain/query.py's cards and neighborhoods mark a plan as the API does."""

    def run_cmd(self, fn: str, atom_id: str, entry: dict) -> dict:
        import argparse
        import query
        saved, query.atom = query.atom, lambda key, args: (atom_id, entry)
        out = StringIO()
        try:
            with redirect_stdout(out):
                getattr(query, fn)(argparse.Namespace(key=atom_id, kinds=None, kind=None,
                                                      full=False))
        finally:
            query.atom = saved
        return json.loads(out.getvalue())

    def test_a_plan_is_marked_as_the_atom_and_as_a_partner(self) -> None:
        plan = f"cell:{ALPHA}"
        syn = [{"id": "cell:Q1", "w": 3, "kinds": {"depends": 3}, "traces": []},
               {"id": plan, "w": 2, "kinds": {"plan-mentions": 2}, "traces": []}]
        library = self.run_cmd("cmd_neighborhood", "cell:Q2", {"syn": syn})
        self.assertNotIn("plan", library)
        self.assertEqual([s.get("plan") for s in library["synapses"]], [None, True])
        commands = ("cmd_cell", "cmd_neighborhood", "cmd_organs", "cmd_path")
        for fn in commands:
            self.assertNotIn("plan", self.run_cmd(fn, "cell:Q2", {"syn": syn}), fn)
        for atom_id in (plan, "path:Plans/TauCeti"):
            for fn in commands:
                self.assertIs(self.run_cmd(fn, atom_id, {"syn": []}).get("plan"), True, (fn, atom_id))

    def test_the_full_neighborhood_and_a_folder_are_marked_too(self) -> None:
        import argparse
        import query
        plan = f"cell:{ALPHA}"
        rows = [{"src": "cell:Q1", "dst": "cell:Q2", "w": 3, "kinds": {"depends": 3}},
                {"src": "cell:Q2", "dst": plan, "w": 2, "kinds": {"plan-mentions": 2}}]

        class Store:
            def iter_synapses(self, endpoint, kinds):
                return iter(rows)

            def metadata(self, table):
                return {}

        def run(fn, args, **patches) -> dict:
            saved = {name: getattr(query, name) for name in patches}
            out = StringIO()
            try:
                for name, value in patches.items():
                    setattr(query, name, value)
                with redirect_stdout(out):
                    getattr(query, fn)(args)
            finally:
                for name, value in saved.items():
                    setattr(query, name, value)
            return json.loads(out.getvalue())

        def full(atom_id: str) -> dict:
            return run("cmd_neighborhood", argparse.Namespace(key=atom_id, kinds=None, full=True),
                       atom=lambda key, args: (atom_id, {}), _store=lambda args: Store(),
                       _metadata=lambda store, table: {})

        library = full("cell:Q2")
        self.assertNotIn("plan", library)
        self.assertEqual({s["id"]: s.get("plan") for s in library["synapses"]},
                         {"cell:Q1": None, plan: True})
        self.assertIs(full(plan).get("plan"), True)
        for path, want in (("path:Plans", True), ("path:Plans/TauCeti", True), ("path:TauCeti", None)):
            got = run("cmd_supercell", argparse.Namespace(path=path),
                      supercell_entry=lambda p: {"id": p})
            self.assertEqual(got.get("plan"), want, path)

    def test_every_card_marks_its_partners_and_lists_roadmaps_last(self) -> None:
        import argparse
        plan, beta = f"cell:{ALPHA}", "cell:tauceti:TauCetiRoadmap/Beta"
        # shard order is heaviest first, so two roadmaps lead this library card's rows
        syn = [{"id": plan, "w": 5, "kinds": {"plan-mentions": 5}, "traces": []},
               {"id": beta, "w": 4, "kinds": {"plan-mentions": 4}, "traces": []},
               {"id": "cell:Q1", "w": 3, "kinds": {"depends": 3}, "traces": []},
               {"id": "cell:Q3", "w": 1, "kinds": {"relates": 1}, "traces": []}]
        want = [("cell:Q1", None), ("cell:Q3", None), (plan, True), (beta, True)]

        def rows(got: dict, key: str) -> list:
            return [(r["id"], r.get("plan")) for r in got[key]]

        for fn, key in (("cmd_cell", "syn"), ("cmd_neighborhood", "synapses")):
            got = self.run_cmd(fn, "cell:Q2", {"syn": [dict(r) for r in syn]})
            self.assertNotIn("plan", got, fn)
            self.assertEqual(rows(got, key), want, fn)
        entry = {"id": "path:Mathlib/AlgebraicGeometry", "kind": "supercell",
                 "syn": [dict(r) for r in syn], "cells": [plan]}
        folder = query_run("cmd_supercell", argparse.Namespace(path="Mathlib/AlgebraicGeometry"),
                           supercell_entry=lambda p: entry)
        self.assertNotIn("plan", folder)
        self.assertEqual(rows(folder, "syn"), want)
        self.assertEqual(folder["cells"], [plan])  # bare ids stay bare
        # a roadmap's own card: its library partner (plan-mentions) before a heavier
        # roadmap partner (plan-depends), as the API's planRank orders them by id
        own = [{"id": beta, "w": 5, "kinds": {"plan-depends": 5}, "traces": []},
               {"id": "cell:Q1", "w": 2, "kinds": {"plan-mentions": 2}, "traces": []}]
        for fn, key in (("cmd_cell", "syn"), ("cmd_neighborhood", "synapses")):
            got = self.run_cmd(fn, plan, {"syn": [dict(r) for r in own]})
            self.assertIs(got.get("plan"), True, fn)
            self.assertEqual(rows(got, key), [("cell:Q1", None), (beta, True)], fn)

    def test_a_card_without_roadmap_partners_prints_what_it_printed(self) -> None:
        import argparse
        library = [{"id": "cell:Q1", "w": 3, "kinds": {"depends": 3}, "traces": []},
                   {"id": "cell:Q3", "w": 1, "kinds": {"relates": 1}, "traces": []}]
        entry = {"label": "x", "syn": [dict(r) for r in library], "counts": {"syn": 2}}
        got = self.run_cmd("cmd_cell", "cell:Q2", entry)
        self.assertEqual(list(got), ["ok", "key", "id", "label", "syn", "counts"])
        self.assertEqual(got["syn"], library)
        folder = query_run("cmd_supercell", argparse.Namespace(path="path:Mathlib/X"),
                           supercell_entry=lambda p: {"id": p, "syn": [dict(r) for r in library]})
        self.assertEqual(list(folder), ["ok", "id", "syn"])
        self.assertEqual(folder["syn"], library)
        self.assertEqual(self.run_cmd("cmd_cell", "cell:Q2", {"label": "x"}),
                         {"ok": True, "key": "cell:Q2", "id": "cell:Q2", "label": "x"})

    def test_the_full_neighborhood_lists_a_heavier_roadmap_after_its_library_partners(self) -> None:
        import argparse
        plan = f"cell:{ALPHA}"
        rows = [{"src": "cell:Q2", "dst": plan, "w": 9, "kinds": {"plan-mentions": 9}},
                {"src": "cell:Q1", "dst": "cell:Q2", "w": 3, "kinds": {"depends": 3}},
                {"src": "cell:Q2", "dst": "cell:Q4", "w": 1, "kinds": {"relates": 1}}]

        class Store:
            def iter_synapses(self, endpoint, kinds):
                return iter(rows)

        got = query_run("cmd_neighborhood", argparse.Namespace(key="cell:Q2", kinds=None, full=True),
                        atom=lambda key, args: ("cell:Q2", {}), _store=lambda args: Store(),
                        _metadata=lambda store, table: {})
        self.assertEqual([(r["id"], r.get("plan")) for r in got["synapses"]],
                         [("cell:Q1", None), ("cell:Q4", None), (plan, True)])

    def test_the_marker_reads_the_atom_a_key_resolves_to(self) -> None:
        import argparse
        plan = f"cell:{ALPHA}"
        layer = f"{ALPHA}#layer-0-x"
        for fn in ("cmd_cell", "cmd_organs", "cmd_path", "cmd_neighborhood"):
            got = query_run(fn, argparse.Namespace(key=layer, kind=None, kinds=None, full=False),
                            atom=lambda key, args: (plan, {"syn": []}))
            self.assertIs(got.get("plan"), True, fn)
        # a folder named without its path: prefix
        got = query_run("cmd_supercell", argparse.Namespace(path="Plans/TauCeti"),
                        supercell_entry=lambda p: {"id": p})
        self.assertIs(got.get("plan"), True)
        # a kinds filter keeps the marker on the rows it keeps
        syn = [{"id": plan, "w": 2, "kinds": {"plan-mentions": 2}, "traces": []},
               {"id": "cell:Q1", "w": 3, "kinds": {"depends": 3}, "traces": []}]
        got = query_run("cmd_neighborhood",
                        argparse.Namespace(key="cell:Q2", kinds="plan-mentions", full=False),
                        atom=lambda key, args: ("cell:Q2", {"syn": syn}))
        self.assertEqual([(r["id"], r.get("plan")) for r in got["synapses"]], [(plan, True)])

    def test_a_row_without_a_string_id_is_no_plan(self) -> None:
        import query
        self.assertEqual(query.plan_mark(None), {})
        self.assertEqual(query.plan_mark(7), {})
        self.assertEqual(query.partners([{"w": 1}]), [{"w": 1}])

    def test_the_marker_leads_a_roadmap_row_so_no_cut_shows_its_id_alone(self) -> None:
        # site/search_tools.py cuts an answer at 6,000 characters; a roadmap row whose
        # traces run past it must say plan: true before its id
        import argparse
        plan = f"cell:{ALPHA}"
        traces = [{"kind": "plan-mentions", "src": plan, "dst": "cell:Q2",
                   "evidence": {"text": "x" * 400}}] * 20
        syn = [{"id": "cell:Q1", "w": 3, "kinds": {"depends": 3}, "traces": []},
               {"id": plan, "w": 2, "kinds": {"plan-mentions": 2}, "traces": traces}]
        cards = [(self.run_cmd("cmd_cell", "cell:Q2", {"syn": [dict(r) for r in syn]}), "syn"),
                 (self.run_cmd("cmd_neighborhood", "cell:Q2", {"syn": [dict(r) for r in syn]}),
                  "synapses"),
                 (query_run("cmd_supercell", argparse.Namespace(path="path:Mathlib/X"),
                            supercell_entry=lambda p: {"id": p, "syn": [dict(r) for r in syn]}),
                  "syn")]
        for got, key in cards:
            row = got[key][1]
            self.assertEqual(list(row), ["plan", "id", "w", "kinds", "traces"], key)
            text = json.dumps(got, ensure_ascii=False)
            self.assertLess(text.index('"plan": true'), 6000, key)
            self.assertEqual(list(got[key][0]), ["id", "w", "kinds", "traces"], key)
            # at every cut, a window that shows the roadmap's whole id shows the marker
            # in that row too (the lead's KQ6)
            id_at = text.index(json.dumps(plan))
            row_at = text.rindex("{", 0, id_at)
            bad = [cut for cut in range(id_at + len(json.dumps(plan)), len(text) + 1)
                   if '"plan": true' not in text[row_at:cut]]
            self.assertEqual(bad, [], key)

        class Store:
            def iter_synapses(self, endpoint, kinds):
                return iter([{"src": "cell:Q2", "dst": plan, "w": 2,
                              "kinds": {"plan-mentions": 2}, "traces": traces}])
        full = query_run("cmd_neighborhood", argparse.Namespace(key="cell:Q2", kinds=None, full=True),
                         atom=lambda key, args: ("cell:Q2", {}), _store=lambda args: Store(),
                         _metadata=lambda store, table: {})
        self.assertEqual(list(full["synapses"][0]), ["plan", "id", "w", "kinds", "traces"])

    # From the lead's review of b4fe2c9d (KQ1-KQ4).
    def test_a_card_keeps_shard_order_within_its_library_partners(self) -> None:
        syn = [{"id": "cell:Q9", "w": 5, "kinds": {"depends": 5}},
               {"id": "cell:Q1", "w": 1, "kinds": {"relates": 1}}]
        got = self.run_cmd("cmd_cell", "cell:Q2", {"syn": [dict(s) for s in syn]})
        self.assertEqual(got["syn"], syn)

    def test_a_folder_without_syn_prints_no_syn(self) -> None:
        import argparse
        got = query_run("cmd_supercell", argparse.Namespace(path="path:Mathlib/X"),
                        supercell_entry=lambda p: {"id": p, "cells": ["cell:Q1"]})
        self.assertEqual(list(got), ["ok", "id", "cells"])

    def _full(self, rows: list[dict]) -> dict:
        import argparse

        class Store:
            def iter_synapses(self, endpoint, kinds):
                return iter(rows)
        return query_run("cmd_neighborhood", argparse.Namespace(key="cell:Q2", kinds=None, full=True),
                         atom=lambda key, args: ("cell:Q2", {}), _store=lambda args: Store(),
                         _metadata=lambda store, table: {})

    def test_full_lists_library_partners_by_weight_then_by_id(self) -> None:
        plan = f"cell:{ALPHA}"
        got = self._full([{"src": "cell:Q2", "dst": "cell:Q1", "w": 1, "kinds": {"relates": 1}},
                          {"src": "cell:Q2", "dst": "cell:Q4", "w": 3, "kinds": {"depends": 3}},
                          {"src": "cell:Q2", "dst": plan, "w": 9, "kinds": {"plan-mentions": 9}}])
        self.assertEqual([r["id"] for r in got["synapses"]], ["cell:Q4", "cell:Q1", plan])
        got = self._full([{"src": "cell:Q2", "dst": "cell:Q4", "w": 2, "kinds": {"relates": 2}},
                          {"src": "cell:Q2", "dst": "cell:Q1", "w": 2, "kinds": {"relates": 2}}])
        self.assertEqual([r["id"] for r in got["synapses"]], ["cell:Q1", "cell:Q4"])

    def test_a_syn_that_is_no_list_or_holds_no_rows_prints_as_it_did(self) -> None:
        # what b4fe2c9d's predecessor printed for malformed shard data, not an exception
        import argparse
        import query
        self.assertEqual(self.run_cmd("cmd_cell", "cell:Q2", {"syn": None})["syn"], None)
        folder = query_run("cmd_supercell", argparse.Namespace(path="path:Mathlib/X"),
                           supercell_entry=lambda p: {"id": p, "syn": None})
        self.assertIsNone(folder["syn"])
        plan = f"cell:{ALPHA}"
        self.assertEqual(query.partners([{"id": plan}, 1, "x", None, {"id": "cell:Q1"}]),
                         [1, "x", None, {"id": "cell:Q1"}, {"plan": True, "id": plan}])
        # a neighborhood lists no synapse from a `syn` that is no list (the lead's KQ5),
        # rather than each character or key of it
        for bad in ("not a list", {"id": "cell:Q1"}, None):
            got = self.run_cmd("cmd_neighborhood", "cell:Q2", {"syn": bad})
            self.assertEqual((got["ok"], got["synapses"], got["returned"]), (True, [], 0), bad)
        mixed = self.run_cmd("cmd_neighborhood", "cell:Q2", {"syn": [1, {"id": plan, "w": 1}]})
        self.assertEqual(mixed["synapses"], [1, {"plan": True, "id": plan, "w": 1}])
        # with a kinds filter, an item that is no row matches no kind
        import argparse
        got = query_run("cmd_neighborhood",
                        argparse.Namespace(key="cell:Q2", kinds="plan-mentions", full=False),
                        atom=lambda key, args: ("cell:Q2", {"syn": [1, "x", {
                            "id": plan, "w": 1, "kinds": {"plan-mentions": 1}, "traces": []}]}))
        self.assertEqual([r["id"] for r in got["synapses"]], [plan])

    def test_a_roadmap_with_no_synapses_says_so_marked(self) -> None:
        got = self._full([])
        self.assertEqual(got, {"ok": False, "error": "no synapses (or unknown atom)",
                               "id": "cell:Q2"})
        import argparse

        class Store:
            def iter_synapses(self, endpoint, kinds):
                return iter([])
        plan = f"cell:{ALPHA}"
        got = query_run("cmd_neighborhood", argparse.Namespace(key=plan, kinds=None, full=True),
                        atom=lambda key, args: (plan, {}), _store=lambda args: Store(),
                        _metadata=lambda store, table: {})
        self.assertEqual(got, {"ok": False, "error": "no synapses (or unknown atom)",
                               "id": plan, "plan": True})


def query_run(fn: str, args, **patches) -> dict:
    """Run a brain/query.py command with module attributes patched; its JSON output."""
    import query
    saved = {name: getattr(query, name) for name in patches}
    out = StringIO()
    try:
        for name, value in patches.items():
            setattr(query, name, value)
        with redirect_stdout(out):
            getattr(query, fn)(args)
    finally:
        for name, value in saved.items():
            setattr(query, name, value)
    return json.loads(out.getvalue())


if __name__ == "__main__":
    unittest.main()
