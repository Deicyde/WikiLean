#!/usr/bin/env python3
"""Offline tests of plan cells (brain/SCHEMA.md v3 "Plan cells").

A small organ layer: the plan nodes and edges brain/plans_layer.py builds from the real
producer's fixture export, beside one Mathlib declaration, the Stacks page it claims, and
one arXiv paper. The cells, page attachment, synapses, card payloads and frontier partition
are built from it by the real code paths.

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
        # bit 16 alone: Alpha's nodes cite Stacks and arXiv (base-graph bits 3, 7), but
        # the cell holds no page or statement organ, and a plan is no formalization
        self.assertTrue(self.nodes[A_L0]["f"] & (bc.F_ANY_XREF | bc.F_LITERATURE))
        self.assertEqual(cell["f"], bc.F_PLAN)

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


class Search(unittest.TestCase):
    """brain/query.py search: a plan ranks after every atom and supercell (SCHEMA "Plan cells")."""

    def run_search(self, text: str, labels: list[dict], supercells: dict) -> list[str]:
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
        return [hit["id"] for hit in json.loads(out.getvalue())["hits"]]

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


if __name__ == "__main__":
    unittest.main()
