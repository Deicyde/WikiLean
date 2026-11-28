#!/usr/bin/env python3
"""BRAIN v3 builder — cells, supercells, synapses.

Derives the v3 ATOM layer from the v1/v2 ORGAN layer (`brain/data/{nodes,edges}.jsonl`).
Particles — Mathlib decls, Wikidata concepts, external DB pages, WikiLean articles,
arXiv statements — merge into CELLS; modules become SUPERCELLS that cells render
inside; every weak bond between two cells aggregates into ONE SYNAPSE that retains
all of its traces.

Contract: `brain/SCHEMA.md` (v3 section) — normative. Design: `docs/BRAIN-V3.md`.

The merge is a FUNCTION, never a transitive closure (SCHEMA rules 1-5). Measured,
a closure fuses Module<->EuclideanSpace<->plane into one 28-organ cell and, via
coarse DLMF pages, produces a 212-organ blob. `merge()` is where that is enforced;
`test_cells.py` (C1-C3) is where it is proven.

Outputs:
  brain/data/cells.jsonl     {id, anchor, label, organs[], supercells[], f, xy}
  brain/data/synapses.jsonl  {src, dst, weight, kinds{}, traces[]}

Usage:
  python3 brain/build_cells.py [--no-layout] [--stats]
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from build_context import BuildContext, BuildContextError
from stage_io import (
    assert_outputs_absent,
    ensure_private_directory,
    owned_directory,
    publish_files_no_replace,
    require_same_filesystem,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BRAIN_DATA = HERE / "data"
CATALOG_DATA = ROOT / "catalog" / "data"
BOT_STATE = ROOT / "bot" / "state"

NODES_IN = BRAIN_DATA / "nodes.jsonl"
EDGES_IN = BRAIN_DATA / "edges.jsonl"
EDGES_LINKS_IN = BRAIN_DATA / "edges_links.jsonl"      # optional (gitignored, 146MB)
REJECTED_IN = BRAIN_DATA / "discovery_rejected.jsonl"  # optional
OVERRIDES_IN = CATALOG_DATA / "grounding_overrides.jsonl"

CELLS_OUT = BRAIN_DATA / "cells.jsonl"
SYNAPSES_OUT = BRAIN_DATA / "synapses.jsonl"
REVIEW_OUT = BRAIN_DATA / "cell_review.jsonl"  # tagger-quality worklist

STAGE_ID = "cells"
STAGE_PROGRAM = "brain/build_cells.py"
STAGE_ARGV: tuple[str, ...] = ()
STAGE_NEEDS = ("base-graph",)
STAGE_OUTPUTS = (
    ("file", "brain/data/cell_review.jsonl"),
    ("file", "brain/data/cells.jsonl"),
    ("file", "brain/data/synapses.jsonl"),
)


@dataclass(frozen=True, slots=True)
class CellInputPaths:
    nodes: Path
    edges: Path
    edges_links: Path
    grounding_overrides: Path | None
    discovery_rejected: Path | None
    bot_cut_log: Path | None
    bot_seed_queue: Path | None
    bot_recycle_queue: Path | None
    bot_brain_queue: Path | None
    bot_pool_candidates: Path | None

    def queue_paths(self) -> tuple[tuple[str, Path | None], ...]:
        return (
            ("seed_queue.json", self.bot_seed_queue),
            ("recycle_queue.json", self.bot_recycle_queue),
            ("brain_queue.json", self.bot_brain_queue),
            ("pool_candidates.json", self.bot_pool_candidates),
        )


def _legacy_input_paths() -> CellInputPaths:
    return CellInputPaths(
        nodes=NODES_IN,
        edges=EDGES_IN,
        edges_links=EDGES_LINKS_IN,
        grounding_overrides=OVERRIDES_IN,
        discovery_rejected=REJECTED_IN,
        bot_cut_log=BOT_STATE / "cut_log.json",
        bot_seed_queue=BOT_STATE / "seed_queue.json",
        bot_recycle_queue=BOT_STATE / "recycle_queue.json",
        bot_brain_queue=BOT_STATE / "brain_queue.json",
        bot_pool_candidates=BOT_STATE / "pool_candidates.json",
    )

# ---- SCHEMA v3 constants ----------------------------------------------------

# The merge set. `exact` fuses both ways; generalization/special_case attach ONE
# way to a SINGLE best target; every other match_kind is a synapse.
FUSE = "exact"
ATTACH = ("generalization", "special_case")
MERGE_KINDS = frozenset((FUSE,) + ATTACH)
CELL_MAX_ORGANS = 48  # C3 guard: exceeding this means the merge rule broke

# Rule 2 ranking: confidence, then generalization before special_case, then id.
# ATTACH_RANK must cover every kind `--attach` accepts, or the ranking KeyErrors.
CONF_RANK = {"high": 0, "medium": 1, "low": 2}
ATTACH_RANK = {"generalization": 0, "special_case": 1, "invocation": 2, "related": 3}
ATTACHABLE = tuple(ATTACH_RANK)  # what --attach may name (default stays ATTACH)

# Weak bonds -> synapses. `formalizes` with match_kind invocation/related joins
# them (rule 3); top-level `invocation` edges (frontier decl -> Mathlib decl,
# method fq-name-in-statement) are synapses the same way — never merges;
# `contains` is containment (supercells), never a synapse.
WEAK_EDGE_KINDS = frozenset(("depends", "mentions", "relates", "cites", "links",
                             "invocation"))

TRACE_CAP = 64  # safety valve; `truncated` records what a cap dropped (never silent)

# Plans (brain/SCHEMA.md "Plans layer", v3 "Plan cells"): what Tau Ceti PLANS, never
# what a library contains. A roadmap is a cell and its layers are its organs; no merge
# rule ever touches them. Their bonds are synapses of their own kinds, so a roadmap's
# dependency (a verified README line) never passes for a kernel-extracted `depends`,
# and a plan citing a Stacks tag never claims the page (rule 4 stays the libraries').
PLAN_SOURCE = "tauceti_plans"
# What a plan organ's card shows, copied from its node onto the organ itself, so the
# shard projection (build_cell_shards.organ_payload) and its independent verifier
# (brain/tools/authority_contracts.py) both pass it through unchanged.
PLAN_ORGAN_FIELDS = ("plan_kind", "key", "state", "ordinal", "origin", "topic", "source",
                     "status_source", "planned_names", "unqualified_names", "arxiv_ids",
                     "stacks_tags")
PLAN_SYNAPSE_KIND = {"depends": "plan-depends", "mentions": "plan-mentions",
                     "xref": "plan-xref", "cites": "plan-cites"}
# A plan cell's only facet: bit 16 (build_common.F_PLAN). Its nodes' other bit (7, for a
# citation of a Stacks tag or an arXiv paper) is a base-graph fact about edges; on a CELL
# it means "holds an arXiv statement organ", which a plan cell never does.
F_PLAN = 1 << 16


def is_plan_edge(edge: dict) -> bool:
    return (edge.get("provenance") or {}).get("source") == PLAN_SOURCE

# SCHEMA v2 facet bit 8 = "this node IS an external page". A cell is never an ext
# node, so the bit is masked off when a page organ's facets fold into its cell (the
# DB bits 9+ ARE kept: "this atom has an nLab page" is a useful node-level filter).
F_EXT = 1 << 8


# ---- small helpers ----------------------------------------------------------

def _iter_jsonl(
    path: Path,
    *,
    skip_meta: bool = True,
    required: bool = False,
):
    """Yield rows of a brain JSONL, skipping the leading `_meta` line."""
    if not path.exists():
        if required:
            raise FileNotFoundError(f"sealed cells input disappeared: {path}")
        return
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            if skip_meta and "_meta" in row and len(row) == 1:
                continue
            yield row


def _jsonl_meta(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        row = json.loads(next(fh))
    meta = row.get("_meta")
    if not isinstance(meta, dict):
        raise ValueError(f"{path} has no first-line _meta object")
    return meta


def _bare(decl_id: str) -> str:
    """`decl:Mathlib:Foo.bar` -> `Foo.bar`."""
    parts = decl_id.split(":", 2)
    return parts[2] if len(parts) == 3 else decl_id


class Prov:
    """Interns provenance dicts so organs/traces carry a small int index.

    The table ships in the file's `_meta.prov`; `prov` on an organ or trace is an
    index into it. This is what makes a queued (AI) tag provenance-distinguishable
    from a merged `@[wikidata]` one (acceptance C7) without repeating the dict on
    every row.
    """

    def __init__(self) -> None:
        self._index: dict[str, int] = {}
        self.table: list[dict] = []

    def intern(self, prov: dict | None) -> int:
        p = prov or {}
        key = json.dumps(p, sort_keys=True)
        if key not in self._index:
            self._index[key] = len(self.table)
            self.table.append(p)
        return self._index[key]


class DSU:
    """Union-find. Roots are chosen by lowest id so output is deterministic."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        p = self.parent
        p.setdefault(x, x)
        root = x
        while p[root] != root:
            root = p[root]
        while p[x] != root:  # path compression
            p[x], x = root, p[x]
        return root

    def union(self, a: str, b: str) -> str:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        if rb < ra:  # deterministic: the smaller id becomes the root
            ra, rb = rb, ra
        self.parent[rb] = ra
        return ra

    def groups(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = defaultdict(list)
        for x in self.parent:
            out[self.find(x)].append(x)
        return out


# ---- inputs -----------------------------------------------------------------

def load_overrides(
    path: Path | None = OVERRIDES_IN,
    *,
    required: bool = False,
) -> dict[str, dict]:
    """`grounding_overrides.jsonl` -> {qid: {"match_kind:<Decl>": kind, ...}}.

    These point-fixes are applied upstream by `catalog/build_graph_v2.py`, but that
    is a heavy rebuild; applying the same file here too makes a curated fix effective
    on the next cell build and is idempotent once upstream catches up.
    """
    out: dict[str, dict] = {}
    if path is None:
        return out
    for row in _iter_jsonl(path, skip_meta=False, required=required):
        qid = row.get("qid")
        if qid and isinstance(row.get("set"), dict):
            out.setdefault(qid, {}).update(row["set"])
    return out


def _load_rejected(
    *,
    cut_log_path: Path | None,
    discovery_rejected_path: Path | None,
    strict: bool,
) -> set[tuple[str, str]]:
    """(qid, bare decl) claims a reviewer or skeptic REJECTED — never bond (C7).

    Two sources: the LLM triage's `cut` decisions (`bot/state/cut_log.json`) and the
    discovery pipeline's skeptic rejections (`brain/data/discovery_rejected.jsonl`).
    """
    rejected: set[tuple[str, str]] = set()
    if cut_log_path is not None:
        try:
            rows = json.loads(cut_log_path.read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                raise ValueError("expected a JSON array")
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError("expected every cut-log row to be an object")
                qid = row.get("qid")
                triage = row.get("triage") or {}
                decl = triage.get("suggested_decl") or row.get("decl")
                if qid and decl:
                    rejected.add((qid, decl))
        except Exception as exc:
            if strict:
                raise ValueError(f"invalid sealed cut log {cut_log_path}: {exc}") from exc
            # Legacy builds retain their historical fail-soft queue behavior.
            print(f"  ! cut_log unreadable ({exc}) — continuing", file=sys.stderr)
    if discovery_rejected_path is not None:
        for row in _iter_jsonl(
            discovery_rejected_path,
            skip_meta=False,
            required=strict,
        ):
            if row.get("verdict") == "reject" and row.get("qid") and row.get("decl"):
                rejected.add((row["qid"], row["decl"]))
    return rejected


def load_rejected() -> set[tuple[str, str]]:
    """Load rejected claims from the historical repository-local paths."""
    return _load_rejected(
        cut_log_path=BOT_STATE / "cut_log.json",
        discovery_rejected_path=REJECTED_IN,
        strict=False,
    )


def _load_tag_queue(
    paths: tuple[tuple[str, Path | None], ...],
    *,
    strict: bool,
) -> list[dict]:
    """The `@[wikidata]` tag queue, read LOCALLY from `bot/state/` — no network.

    Mirrors the assembly of `bot/publish_queue.py` (which POSTs the same rows to
    /api/queue). A queue tag makes the SAME claim as a merged `@[wikidata]`
    attribute, but AI-generated: it is a strong bond whose provenance must stay
    distinguishable (SCHEMA "Strong-bond sources", C7).

    Fail-soft by contract: a missing/!unreadable queue yields NO queue organs and
    never a hard error.
    """
    items: list[dict] = []

    def _read(name: str, path: Path | None) -> list:
        if path is None:
            return []
        if not strict and not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                rows = data.get("items", [])
            elif isinstance(data, list):
                rows = data
            else:
                raise ValueError("expected a JSON array or an object with items")
            if not isinstance(rows, list) or not all(
                isinstance(row, dict) for row in rows
            ):
                raise ValueError("expected queue items to be an array of objects")
            return rows
        except Exception as exc:
            if strict:
                raise ValueError(f"invalid sealed tag queue {path}: {exc}") from exc
            print(f"  ! {name} unreadable ({exc}) — skipping", file=sys.stderr)
            return []

    by_name = dict(paths)
    for row in _read("seed_queue.json", by_name.get("seed_queue.json")):
        # A seed item's (qid, decl) is ALREADY the corrected claim; any reject/revise
        # note refers to the superseded decl, not this one.
        items.append({"qid": row.get("qid"), "decl": row.get("decl"),
                      "status": row.get("status", "unreviewed"), "src": "seed_queue"})
    for row in _read("recycle_queue.json", by_name.get("recycle_queue.json")):
        triage = row.get("triage") or {}
        qid = triage.get("suggested_qid") or row.get("qid")
        decl = triage.get("suggested_decl") or row.get("decl") or row.get("current_decl")
        items.append({"qid": qid, "decl": decl, "status": "recycled",
                      "orig_qid": row.get("qid"), "src": "recycle_queue"})
    for row in _read("brain_queue.json", by_name.get("brain_queue.json")):
        items.append({"qid": row.get("qid"), "decl": row.get("decl"),
                      "status": "brain", "src": "brain_queue"})
    for row in _read("pool_candidates.json", by_name.get("pool_candidates.json")):
        items.append({"qid": row.get("qid"), "decl": row.get("decl"),
                      "status": row.get("status", "unreviewed"), "src": "pool_candidates"})
    return [i for i in items if i.get("qid") and i.get("decl")]


def load_tag_queue() -> list[dict]:
    """Load tag queues from the historical repository-local paths."""
    return _load_tag_queue(_legacy_input_paths().queue_paths(), strict=False)


def queue_bonds(nodes: dict[str, dict], rejected: set[tuple[str, str]],
                stats: Counter, overrides: dict[str, dict] | None = None,
                queue_items: list[dict] | None = None,
                ) -> list[dict]:
    """Resolve queue items to (qid, decl node id) strong bonds.

    Drops: rejected claims (C7), unknown QIDs, and decls that do not resolve to a
    decl node (e.g. a stale name like `Basis` after the `Module.Basis` rename).

    Grounding overrides bind here exactly as `apply_overrides` binds them to real
    formalizes edges: an override re-labelling (qid, decl) away from `exact` demotes
    the queue claim to that kind (carried on the bond as `kind`), so an unreviewed
    AI candidate can never outrank an explicit human override — the moderation
    contract (see the Q13471665 "Vector" case, 2026-07-17).
    """
    by_bare: dict[str, str] = {}
    for nid, node in nodes.items():
        if node["type"] == "decl":
            by_bare.setdefault(node["label"], nid)

    bonds: list[dict] = []
    for item in load_tag_queue() if queue_items is None else queue_items:
        qid, decl = item["qid"], item["decl"]
        if (qid, decl) in rejected:
            stats["queue_rejected"] += 1
            continue
        # A retargeted item supersedes its original claim: that (orig_qid, decl)
        # pair was rejected by a reviewer and must never bond.
        if item.get("orig_qid") and item["orig_qid"] != qid:
            rejected.add((item["orig_qid"], decl))
        if qid not in nodes or nodes[qid]["type"] != "concept":
            stats["queue_unknown_qid"] += 1
            continue
        decl_id = by_bare.get(decl)
        if not decl_id:
            stats["queue_unresolved_decl"] += 1
            continue
        want = (overrides or {}).get(qid, {}).get("match_kind:" + decl)
        if want and want != FUSE:
            stats["queue_overridden"] += 1
        else:
            want = FUSE
            stats["queue_bonded"] += 1
        bonds.append({"qid": qid, "decl": decl_id, "status": item["status"],
                      "src": item["src"], "kind": want})
    return bonds


# ---- the merge function (SCHEMA rules 1-5) ----------------------------------

def merge(nodes: dict[str, dict], formalizes: list[dict], qbonds: list[dict],
          stats: Counter, attach_kinds: tuple[str, ...] = ATTACH
          ) -> tuple[DSU, dict[str, list], dict[str, list]]:
    """Fuse organs into cells. A FUNCTION — chaining is structurally impossible.

    Returns (dsu, exact_by_qid, attach_by_qid). Container-targeted (`field`) edges
    are NOT merged here: rule 5 routes them to supercell organs.
    """
    dsu = DSU()
    exact_by_qid: dict[str, list] = defaultdict(list)
    attach_by_qid: dict[str, list] = defaultdict(list)

    for edge in formalizes:
        kind = (edge.get("evidence") or {}).get("match_kind")
        src, dst = edge["src"], edge["dst"]
        if dst.startswith("path:"):
            continue  # rule 5 — supercell organ, never a cell merge
        if kind == FUSE:
            exact_by_qid[src].append(edge)
        elif kind in attach_kinds:
            attach_by_qid[src].append(edge)
        # rule 3: invocation/related fall through to synapses

    # A queue tag is the same claim as `@[wikidata]` -> treat as `exact` (rule 1),
    # but keep its own provenance so C7 can tell the two apart. A grounding
    # override on the pair (bond["kind"] != exact) beats the unreviewed claim:
    # the edge is classified at the overridden strength like any curated edge —
    # attach kinds go through rule 2, anything weaker never merges (rule 3).
    for bond in qbonds:
        kind = bond.get("kind", FUSE)
        edge = {
            "src": bond["qid"], "dst": bond["decl"], "kind": "formalizes",
            "confidence": "medium",
            "provenance": {"source": "tag-queue",
                           "method": f"AI-queued @[wikidata] candidate ({bond['status']})",
                           "queue": bond["src"]},
            "evidence": {"match_kind": kind, "queued": True, "status": bond["status"]},
        }
        if kind == FUSE:
            exact_by_qid[bond["qid"]].append(edge)
        elif kind in attach_kinds:
            edge["evidence"]["override"] = True
            attach_by_qid[bond["qid"]].append(edge)
        else:  # overridden below attach strength — never merges (rule 3)
            stats["queue_override_severed"] += 1

    # Every (concept, decl) pair actually used for a merge. Any formalizes edge NOT
    # in here stays a synapse — including an attach edge skipped because the concept
    # already had an exact home, which would otherwise be dropped on the floor.
    merged_pairs: set[tuple[str, str]] = set()

    # Rule 1 — `exact` fuses BOTH ways. A concept fuses all of its exact decls; a
    # decl fuses every concept that exact-formalizes it (the Module case).
    for qid, edges in exact_by_qid.items():
        for edge in edges:
            dsu.union(qid, edge["dst"])
            merged_pairs.add((qid, edge["dst"]))
            stats["fuse_exact"] += 1

    # Rule 2 — a concept with NO exact decl of its own (no formal home) attaches to
    # its SINGLE best generalization/special_case target. One target => it can never
    # bridge two cells, which is precisely what a transitive closure gets wrong.
    for qid in sorted(attach_by_qid):
        if qid in exact_by_qid:
            stats["attach_skipped_has_exact"] += 1
            continue
        best = min(attach_by_qid[qid], key=lambda e: (
            CONF_RANK.get(e.get("confidence"), 3),
            ATTACH_RANK[(e.get("evidence") or {})["match_kind"]],
            e["dst"],
        ))
        dsu.union(qid, best["dst"])
        merged_pairs.add((qid, best["dst"]))
        stats["attach_single_best"] += 1

    return dsu, exact_by_qid, attach_by_qid, merged_pairs


def apply_overrides(formalizes: list[dict], overrides: dict[str, dict],
                    stats: Counter) -> None:
    """Re-label curated match_kinds in place (`match_kind:<bare decl>` keys)."""
    for edge in formalizes:
        setter = overrides.get(edge["src"])
        if not setter or not edge["dst"].startswith("decl:"):
            continue
        want = setter.get("match_kind:" + _bare(edge["dst"]))
        evidence = edge.setdefault("evidence", {})
        if want and evidence.get("match_kind") != want:
            evidence["match_kind"] = want
            evidence["override"] = True
            stats["override_applied"] += 1


# ---- cell assembly ----------------------------------------------------------

def anchor_of(members: list[str], exact_concepts: set[str]) -> str:
    """The cell's canonical organ — it NAMES the atom, so it must be the concept the
    atom actually is.

    An `exact` concept wins over one merely absorbed by rule 2: a plain "lowest QID"
    rule names the Euclidean-space atom "plane" (Q17285 < Q17295) and the polygon
    atom "Quadrilateral", because a generalization/special_case organ can easily
    carry a lower QID than the exact match. Ties break on lowest QID, so the choice
    stays deterministic.
    """
    qids = [m for m in members if m.startswith("Q") and m[1:].isdigit()]
    exact = [q for q in qids if q in exact_concepts]
    pool = exact or qids
    if pool:
        return min(pool, key=lambda q: int(q[1:]))
    decls = sorted(m for m in members if m.startswith("decl:"))
    return decls[0] if decls else min(members)


def build_cells(nodes: dict[str, dict], edges_by_kind: dict[str, list],
                qbonds: list[dict], stats: Counter, prov: Prov,
                attach_kinds: tuple[str, ...] = ATTACH
                ) -> tuple[dict[str, dict], dict[str, str], dict[str, dict]]:
    """Assemble cells, supercell organs, and the organ->cell owner map."""
    formalizes = edges_by_kind["formalizes"]
    dsu, exact_by_qid, attach_by_qid, merged_pairs = merge(
        nodes, formalizes, qbonds, stats, attach_kinds)

    # Bond + provenance for every merged organ, so the cell card can say WHY the
    # organ is here (and C7 can separate queued from merged tags).
    organ_meta: dict[tuple[str, str], tuple[str, int]] = {}  # (root, organ) -> (bond, prov)

    def prov_rank(edge: dict) -> tuple:
        """Strongest evidence first; ties broken on ids so the pick is deterministic.

        An organ fused by BOTH a merged `@[wikidata]` attribute and an AI queue
        candidate must show the MERGED provenance. Last-write-wins let the synthetic
        queue bond (appended after the real edges) overwrite it, inverting C7 on 12
        shipped organs — the queue's entire contract is that it stays distinguishable
        from, and weaker than, a tag that actually landed in Mathlib.
        """
        p = edge.get("provenance") or {}
        method = p.get("method") or ""
        if p.get("source") == "tag-queue":
            tier = 2
        else:
            tier = 0 if "@[wikidata] attribute" in method else 1
        return (tier, edge["src"], edge["dst"])

    best: dict[tuple[str, str], dict] = {}

    def offer(key: tuple[str, str], edge: dict) -> None:
        cur = best.get(key)
        if cur is None or prov_rank(edge) < prov_rank(cur):
            best[key] = edge

    for qid, edge_list in exact_by_qid.items():
        for edge in edge_list:
            offer((dsu.find(qid), qid), edge)
            offer((dsu.find(edge["dst"]), edge["dst"]), edge)
    for key, edge in best.items():
        organ_meta[key] = (FUSE, prov.intern(edge.get("provenance")))
    for qid, edge_list in attach_by_qid.items():
        if qid in exact_by_qid:
            continue
        best = min(edge_list, key=lambda e: (
            CONF_RANK.get(e.get("confidence"), 3),
            ATTACH_RANK[(e.get("evidence") or {})["match_kind"]], e["dst"]))
        pidx = prov.intern(best.get("provenance"))
        organ_meta[(dsu.find(qid), qid)] = (
            (best.get("evidence") or {})["match_kind"], pidx)
        # The attach target itself needs a bond too: in a cell formed ONLY by rule 2
        # the decl would otherwise carry no bond at all and the card could not say
        # why it is here.
        organ_meta.setdefault((dsu.find(best["dst"]), best["dst"]), ("formalizes", pidx))

    groups = dsu.groups()

    # Rule 5 — concept->container: the concept is an organ of the SUPERCELL,
    # **never a cell** ("Linear algebra" is the LinearAlgebra folder, not the
    # `Module` atom; "Function" is the Function namespace area, not a missing
    # decl). A concept that ALSO merged into a cell keeps the cell as its owner and
    # is merely listed on the supercell too.
    supercell_organs: dict[str, list] = defaultdict(list)
    supercell_only: set[str] = set()
    for edge in formalizes:
        if not edge["dst"].startswith("path:"):
            continue
        supercell_organs[edge["dst"]].append({
            "kind": "concept", "id": edge["src"],
            "label": (nodes.get(edge["src"]) or {}).get("label"),
            "bond": (edge.get("evidence") or {}).get("match_kind", "field"),
            "prov": prov.intern(edge.get("provenance")),
        })
        stats["supercell_concept_organ"] += 1
        if edge["src"] not in dsu.parent:
            # Its only home is the supercell. It owns no cell — but it keeps its
            # edges: they now hang off the SUPERCELL (see owner[] below). These are
            # high-altitude hubs, so dropping their relates/mentions/links instead
            # would cost ~10.8k synapses.
            supercell_only.add(edge["src"])

    # Lone particles: a concept or decl that merged with nothing is still an atom —
    # unless rule 5 already gave it a supercell home.
    for nid, node in nodes.items():
        if node["type"] in ("concept", "decl") and nid not in dsu.parent:
            if nid in supercell_only:
                stats["field_concept_no_cell"] += 1
                stats["supercell_concept_no_cell"] += 1
                continue
            groups[nid] = [nid]

    # ---- cells
    cells: dict[str, dict] = {}
    owner: dict[str, str] = {}  # organ id -> cell id (the aliases.json backbone)
    parent = {e["dst"]: e["src"] for e in edges_by_kind["contains"]}

    exact_concepts = set(exact_by_qid)
    for root, members in groups.items():
        members = sorted(members)
        anchor = anchor_of(members, exact_concepts)
        cid = "cell:" + anchor
        organs, supercells, facets = [], [], 0
        for mid in members:
            node = nodes.get(mid)
            if node is None:
                continue
            bond, pidx = organ_meta.get((root, mid), (None, None))
            kind = {"concept": "concept", "decl": "decl"}.get(node["type"], node["type"])
            organ = {"kind": kind, "id": mid, "label": node.get("label")}
            if bond:
                organ["bond"] = bond
            if pidx is not None:
                organ["prov"] = pidx
            organs.append(organ)
            owner[mid] = cid
            facets |= node.get("f", 0)
            if node["type"] == "decl":
                container = parent.get(mid)
                if container and container not in supercells:
                    supercells.append(container)
        if not organs:
            continue
        label = (nodes.get(anchor) or {}).get("label") or anchor
        cell = {"id": cid, "anchor": anchor, "label": label, "organs": organs}
        if supercells:
            cell["supercells"] = sorted(supercells)
        if facets:
            cell["f"] = facets
        cells[cid] = cell

    # A rule-5 supercell-only concept owns no cell, but its bonds are real: route
    # them to the supercell that DOES hold it, so a synapse may legitimately land
    # on a module ("this atom relates to the whole of LinearAlgebra"). v2 already
    # drew container-level rollup edges between bubbles, so this is a shape the
    # renderer understands.
    for path, organs in supercell_organs.items():
        for organ in organs:
            if organ["kind"] == "concept" and organ["id"] in supercell_only:
                owner[organ["id"]] = path

    plan_cells(nodes, parent, cells, owner, stats)
    return cells, owner, supercell_organs, merged_pairs


def _plan_card(node: dict) -> dict:
    return {k: node[k] for k in PLAN_ORGAN_FIELDS if node.get(k) is not None}


def plan_cells(nodes: dict[str, dict], parent: dict[str, str], cells: dict[str, dict],
               owner: dict[str, str], stats: Counter) -> None:
    """One cell per roadmap; its layers are its organs (brain/SCHEMA.md, "Plan cells").

    The roadmap organ is the anchor (bond `exact`: it IS the atom), the layers follow in
    roadmap order (bond `layer`). The cell sits in its nearest `path:` ancestor, the
    `path:Plans/TauCeti/<topic>` container; a nested roadmap is a cell of its own in the
    same container, and its anchor organ names its parent roadmap. Inert, byte for byte,
    without plan nodes.
    """
    layers: dict[str, list[str]] = defaultdict(list)
    roadmaps: list[str] = []
    for nid, node in nodes.items():
        if node.get("type") != "plan":
            continue
        if node.get("plan_kind") == "roadmap":
            roadmaps.append(nid)
        else:
            layers[parent.get(nid, "")].append(nid)
    if not roadmaps:
        return
    for rid in sorted(roadmaps):
        node = nodes[rid]
        anchor = {"kind": "plan", "id": rid, "label": node.get("label"), "bond": "exact",
                  **_plan_card(node)}
        up = parent.get(rid)
        if up is not None and (nodes.get(up) or {}).get("type") == "plan":
            anchor["parent"] = up
        organs = [anchor]
        for lid in sorted(layers.pop(rid, []),
                          key=lambda i: (nodes[i].get("ordinal", 0), i)):
            organs.append({"kind": "plan", "id": lid, "label": nodes[lid].get("label"),
                           "bond": "layer", **_plan_card(nodes[lid])})
        home, seen = up, set()
        while home is not None and not home.startswith("path:") and home not in seen:
            seen.add(home)
            home = parent.get(home)
        cid = "cell:" + rid
        cell = {"id": cid, "anchor": rid, "label": node.get("label") or rid,
                "organs": organs}
        if home is not None and home.startswith("path:"):
            cell["supercells"] = [home]
        cell["f"] = F_PLAN
        cells[cid] = cell
        for organ in organs:
            owner[organ["id"]] = cid
        stats["plan_cells"] += 1
        stats["plan_layer_organs"] += len(organs) - 1
    # A layer whose roadmap is no node cannot happen in a verified export; never drop it
    # silently if it does.
    orphans = sum(len(v) for v in layers.values())
    if orphans:
        stats["plan_layers_without_roadmap"] += orphans


def attach_pages(cells: dict[str, dict], owner: dict[str, str], nodes: dict[str, dict],
                 xrefs: list[dict], supercell_organs: dict[str, list],
                 stats: Counter, prov: Prov) -> list[dict]:
    """Rule 4 — pages NEVER bridge.

    A page claimed by exactly one cell attaches as that cell's organ. A page claimed
    by >1 cell is an AREA page: it becomes an organ of the claimants' common module
    ancestor (a supercell) and emits a weak synapse between the claimants instead.
    Returns the co-claim synapse seeds.
    """
    claims: dict[str, list[dict]] = defaultdict(list)
    for edge in xrefs:
        cid = owner.get(edge["src"])
        page = edge["dst"]
        if cid and page in nodes:
            claims[page].append({"cell": cid, "edge": edge})

    co_claims: list[dict] = []
    for page, rows in sorted(claims.items()):
        claimants = sorted({r["cell"] for r in rows})
        node = nodes[page]
        if len(claimants) == 1 and claimants[0].startswith("path:"):
            # Its sole claimant is a rule-5 field concept, which lives on a supercell
            # — so its pages do too ("linear algebra" the nLab page belongs to the
            # LinearAlgebra folder, not to any atom inside it).
            supercell_organs[claimants[0]].append({
                "kind": "page", "id": page, "label": node.get("label"),
                "db": node.get("db"), "bond": "xref",
                "prov": prov.intern(rows[0]["edge"].get("provenance")),
            })
            owner[page] = claimants[0]
            stats["page_organ_supercell"] += 1
            continue

        if len(claimants) == 1:
            cid = claimants[0]
            cells[cid]["organs"].append({
                "kind": "page", "id": page, "label": node.get("label"),
                "db": node.get("db"), "bond": "xref",
                "prov": prov.intern(rows[0]["edge"].get("provenance")),
            })
            # Take the page's DB bits (bit9+: "this atom has an nLab/Stacks/... page"
            # — a useful node-level filter) but MASK OFF bit8 F_EXT. Bit 8 is the
            # node-type predicate "this node IS an external page"; a cell never is,
            # and OR-ing it set the bit on 1,868 non-ext cells.
            cells[cid]["f"] = cells[cid].get("f", 0) | (node.get("f", 0) & ~F_EXT)
            owner[page] = cid
            stats["page_organ"] += 1
            continue

        # multi-claimant -> supercell organ + weak synapses between the claimants
        stats["page_area"] += 1
        home = common_supercell(cells, claimants)
        if home:
            stats["page_area_homed"] += 1
        else:
            # No common ancestor (claimants span libraries, or none has a decl at
            # all). Without a fallback the page attaches NOWHERE — not a cell, not a
            # supercell — and vanishes from the graph. That silently swallowed 15 of
            # 123 area pages, DLMF 1.9 among them, which is the SCHEMA's own worked
            # example of rule 4. Fall back to the shallowest supercell any claimant
            # has (the library root), and only give up if no claimant has one.
            home = fallback_supercell(cells, claimants)
            stats["page_area_fallback" if home else "page_area_homeless"] += 1
        if home:
            supercell_organs[home].append({
                "kind": "page", "id": page, "label": node.get("label"),
                "db": node.get("db"), "bond": "area-page",
                "claimants": claimants,
                "prov": prov.intern(rows[0]["edge"].get("provenance")),
            })
        for i, a in enumerate(claimants):
            for b in claimants[i + 1:]:
                co_claims.append({
                    "src": a, "dst": b, "kind": "co-page",
                    "trace": {"kind": "co-page", "src": page, "dst": page,
                              "evidence": {"page": page, "db": node.get("db"),
                                           "label": node.get("label"),
                                           "note": "both cells cross-reference this page"},
                              "prov": prov.intern(rows[0]["edge"].get("provenance"))},
                })
    return co_claims


def _stake(cells: dict[str, dict], claimant: str) -> str | None:
    """The supercell a claimant stands in — itself, if it IS one (rule-5 concepts)."""
    if claimant.startswith("path:"):
        return claimant
    sups = (cells.get(claimant) or {}).get("supercells") or []
    # a cell may span modules: take its shallowest home as that cell's stake
    return min(sups, key=lambda s: (s.count("/"), s)) if sups else None


def common_supercell(cells: dict[str, dict], claimants: list[str]) -> str | None:
    """Deepest `path:` prefix shared by every claimant's supercell."""
    paths: list[list[str]] = []
    for cid in claimants:
        stake = _stake(cells, cid)
        if not stake:
            return None
        paths.append(stake.split("/"))
    shared: list[str] = []
    for parts in zip(*paths):
        if len(set(parts)) != 1:
            break
        shared.append(parts[0])
    return "/".join(shared) if len(shared) > 1 else None


def fallback_supercell(cells: dict[str, dict], claimants: list[str]) -> str | None:
    """Shallowest supercell any claimant has — the last stop before a page is lost.

    Reached when the claimants share no common ancestor (or a claimant is a
    concept-only cell with no decl and therefore no supercell at all). A library
    root is a coarse home, but a coarse home beats vanishing.
    """
    sups = sorted({s for cid in claimants
                   for s in ([cid] if cid.startswith("path:")
                             else (cells.get(cid) or {}).get("supercells") or [])})
    return min(sups, key=lambda s: (s.count("/"), s)) if sups else None


def attach_articles(cells: dict[str, dict], owner: dict[str, str],
                    nodes: dict[str, dict], stats: Counter, prov: Prov) -> None:
    """A WikiLean article about the object is a strong bond (organ attach)."""
    pidx = prov.intern({"source": "wikilean", "method": "annotated article (D1)"})
    for cid, cell in cells.items():
        for organ in list(cell["organs"]):
            if organ["kind"] != "concept":
                continue
            node = nodes.get(organ["id"]) or {}
            slug = node.get("slug")
            if not slug or not node.get("article_annotations"):
                continue
            cell["organs"].append({
                "kind": "article", "id": slug, "label": slug.replace("_", " "),
                "bond": "article", "prov": pidx,
                "annotations": node["article_annotations"],
            })
            owner.setdefault(slug, cid)
            stats["article_organ"] += 1


def attach_statements(cells: dict[str, dict], owner: dict[str, str],
                      nodes: dict[str, dict], matches: list[dict],
                      stats: Counter, prov: Prov) -> list[dict]:
    """TheoremGraph `matches` (arXiv statement <-> Mathlib theorem) — organ attach.

    Rule 4 generalises beyond pages: NO organ may bridge. TheoremGraph matches the
    same arXiv statement to decls living in different cells (219 of them), so a
    naive attach puts one organ in two cells and `aliases.json` stops being a
    function — which every API/MCP route depends on (acceptance C4).

    So: claimed by exactly one cell => organ. Claimed by >1 => it is EVIDENCE that
    those cells are related, not that either owns it => a synapse whose trace names
    the shared statement.
    """
    claims: dict[str, list[dict]] = defaultdict(list)
    for edge in matches:
        cid = owner.get(edge["src"])
        if cid and cid in cells:
            claims[edge["dst"]].append({"cell": cid, "edge": edge})

    shared: list[dict] = []
    for sid, rows in sorted(claims.items()):
        claimants = sorted({r["cell"] for r in rows})
        node = nodes.get(sid) or {}
        if len(claimants) == 1:
            cid = claimants[0]
            cells[cid]["organs"].append({
                "kind": "statement", "id": sid, "label": node.get("label"),
                "bond": "matches", "prov": prov.intern(rows[0]["edge"].get("provenance")),
            })
            owner.setdefault(sid, cid)
            stats["statement_organ"] += 1
            continue
        stats["statement_shared"] += 1
        for i, a in enumerate(claimants):
            for b in claimants[i + 1:]:
                shared.append({
                    "src": a, "dst": b, "kind": "co-statement",
                    "trace": {"kind": "co-statement", "src": sid, "dst": sid,
                              "evidence": {"statement": sid, "label": node.get("label"),
                                           "note": "both cells are matched to this arXiv "
                                                   "statement by TheoremGraph"},
                              "prov": prov.intern(rows[0]["edge"].get("provenance"))},
                })
    return shared


# ---- synapses ---------------------------------------------------------------

def page_areas(supercell_organs: dict[str, list]) -> dict[str, str]:
    """page id -> the supercell that holds it as an organ (rule 4's area pages)."""
    return {organ["id"]: path for path, organs in supercell_organs.items()
            for organ in organs if organ.get("kind") == "page"}


def build_synapses(cells: dict[str, dict], owner: dict[str, str],
                   edges_by_kind: dict[str, list], co_claims: list[dict],
                   merged_pairs: set[tuple[str, str]],
                   stats: Counter, prov: Prov, *,
                   supercells: set[str] | None = None,
                   page_areas: dict[str, str] | None = None,
                   links_path: Path = EDGES_LINKS_IN,
                   links_required: bool = False) -> list[dict]:
    """Aggregate every weak bond into ONE synapse per endpoint pair, keeping traces.

    Both endpoints must resolve to an ATOM — a cell, or a supercell for a rule-5
    field concept (which owns no cell but keeps its bonds). That resolution IS the
    v3 projection: unanchored frontier pages own nothing, so their links drop out
    (docs/BRAIN-V3.md "Dropped in v3") — they carried no concept-level connectivity
    anyway.
    """
    agg: dict[tuple[str, str], dict] = {}
    valid = set(cells) | (supercells or set())

    def add(a: str, b: str, kind: str, trace: dict) -> None:
        # Counted HERE, not at the call sites: an edge whose endpoints land in the
        # same cell is an INTRA-cell bond and is dropped, so counting before this
        # guard over-reports every weak kind.
        if a == b:
            stats[f"intracell_{kind}"] += 1
            return
        if a not in valid or b not in valid:
            stats[f"unowned_{kind}"] += 1
            return
        stats[f"synapse_{kind}"] += 1
        key = (a, b) if a < b else (b, a)
        row = agg.get(key)
        if row is None:
            row = agg[key] = {"src": key[0], "dst": key[1], "weight": 0,
                              "kinds": Counter(), "traces": [], "truncated": 0}
        row["weight"] += 1
        row["kinds"][kind] += 1
        if len(row["traces"]) < TRACE_CAP:
            row["traces"].append(trace)
        else:
            row["truncated"] += 1

    def trace_of(edge: dict, kind: str) -> dict:
        trace = {"kind": kind, "src": edge["src"], "dst": edge["dst"],
                 "prov": prov.intern(edge.get("provenance"))}
        if edge.get("evidence"):
            trace["evidence"] = edge["evidence"]
        return trace

    # in-memory weak kinds (a plan's bonds come last, below)
    for kind in ("depends", "mentions", "relates", "cites", "invocation"):
        for edge in edges_by_kind[kind]:
            if is_plan_edge(edge):
                continue
            a, b = owner.get(edge["src"]), owner.get(edge["dst"])
            if a and b:
                add(a, b, kind, trace_of(edge, kind))

    # Rule 3 — invocation/related are synapses, never merges. This also catches any
    # gen/special_case edge that did NOT produce a merge (the concept already had an
    # exact home, or the kind is not in the merge set): the relationship is real and
    # is kept as a synapse rather than dropped.
    for edge in edges_by_kind["formalizes"]:
        mk = (edge.get("evidence") or {}).get("match_kind")
        if edge["dst"].startswith("path:") or (edge["src"], edge["dst"]) in merged_pairs:
            continue
        a, b = owner.get(edge["src"]), owner.get(edge["dst"])
        if a and b:
            add(a, b, mk or "formalizes", trace_of(edge, mk or "formalizes"))

    # rule 4 — co-claimed area pages
    for row in co_claims:
        add(row["src"], row["dst"], row["kind"], row["trace"])

    # `links` streams: 630k rows / 146MB. This is the payoff of ingesting each
    # database's INTERNAL links — a page-to-page link becomes a cell-to-cell synapse
    # whose trace names both pages.
    #
    # edges_links.jsonl carries the same fact in TWO forms: 618k raw ext->ext page
    # links, and 11,540 concept->concept rows that build_edges already projected from
    # those same links (evidence.projected, naming src_page/dst_page). Consuming both
    # blindly double-counts every pre-projected link — two traces and weight 2 for one
    # nLab hyperlink. But dropping the projected rows loses MORE than it saves: a page
    # claimed by several cells is an area page and owns no cell (rule 4), so its links
    # cannot project through ownership — and area pages are precisely the hubs that
    # carry the most links. Raw-only measured 6,415 bonds vs 11,540 pre-projected.
    #
    # So: keep both, deduplicated at the FACT level. Raw links go first (their trace
    # names both pages, which is what the evidence drawer shows); a projected row is
    # then used only if its underlying page pair was not already consumed.
    if not links_path.exists():
        if links_required:
            raise FileNotFoundError(
                f"sealed cells input disappeared: {links_path}"
            )
        # LOUD: this file is gitignored (146MB), so a fresh clone silently loses every
        # external-DB link synapse — the whole point of ingesting internal links.
        print(f"  ! {links_path.name} absent — NO link synapses will be built "
              f"(rebuild: python3 brain/build_snapshot.py)", file=sys.stderr)
        stats["links_file_missing"] = 1

    consumed: set[tuple[str, str]] = set()
    projected: list[dict] = []
    for edge in _iter_jsonl(links_path, required=links_required):
        ev = edge.get("evidence") or {}
        if ev.get("projected"):
            projected.append(edge)       # 11,540 rows — buffered, resolved below
            continue
        a, b = owner.get(edge["src"]), owner.get(edge["dst"])
        if a and b:
            add(a, b, "links", trace_of(edge, "links"))
            consumed.add((edge["src"], edge["dst"]))

    for edge in projected:
        ev = edge["evidence"]
        via = ev.get("via")
        pair = (f"xref:{via}:{ev.get('src_page')}", f"xref:{via}:{ev.get('dst_page')}")
        if pair in consumed:
            stats["links_preprojected_deduped"] += 1
            continue
        a, b = owner.get(edge["src"]), owner.get(edge["dst"])
        if a and b:
            add(a, b, "links", trace_of(edge, "links"))
            stats["links_preprojected_kept"] += 1

    # A plan's bonds, each a synapse of its own kind (PLAN_SYNAPSE_KIND). Added after
    # every library bond, so the provenance table keeps every library index it had: a
    # build with plans changes no other synapse's bytes. A Stacks citation bonds to the
    # cell (or area) that owns the page and never claims it (attach_pages leaves plan
    # xrefs out). A cited arXiv PAPER owns no atom in v3, so most `cites` cannot bond;
    # the card lists every cited paper instead. Either is counted, never silent.
    # An area page (rule 4: claimed by several cells) is no cell's organ but its area's,
    # so a plan citing it bonds to that area (`page_areas`: page -> supercell).
    # A plan cites a Stacks tag as a `cites` to its page (plans_layer, never an xref):
    # that bond is `plan-xref`; a cited arXiv paper is `plan-cites`.
    for kind in ("depends", "mentions", "cites", "xref"):
        for edge in edges_by_kind[kind]:
            if not is_plan_edge(edge):
                continue
            to_page = edge["dst"].startswith("xref:")
            k = "plan-xref" if to_page else PLAN_SYNAPSE_KIND[kind]
            a, b = owner.get(edge["src"]), owner.get(edge["dst"])
            if b is None and to_page:
                b = (page_areas or {}).get(edge["dst"])
            if a and b:
                add(a, b, k, trace_of(edge, k))
            else:
                stats[f"unowned_{k}"] += 1

    out = []
    for (a, b), row in sorted(agg.items()):
        row["kinds"] = dict(sorted(row["kinds"].items()))
        if not row["truncated"]:
            row.pop("truncated")
        out.append(row)
    return out


# ---- tagger-quality diagnostic ----------------------------------------------

def cell_review(cells: dict[str, dict], nodes: dict[str, dict],
                stats: Counter, *, min_absorbed: int = 2) -> list[dict]:
    """Flag cells that ballooned via rule 2 — a tagger-quality worklist.

    Jack's rule (2026-07-17): a cell that balloons is not a merge-rule failure, it
    means the AI taggers mis-graded a `related`/`invocation` as
    `generalization`/`special_case`. So rule 2 stays exactly as contracted and the
    SIZE becomes the signal: a decl absorbing several home-less concepts is the
    shape of a bad grade.

    Each row names the exact claim to re-grade and is shaped to drop straight into
    `catalog/data/grounding_overrides.jsonl` (see the Q13471665 "Vector" fix, which
    this diagnostic is the generalisation of). Feeds the tag-quality loop.
    """
    review: list[dict] = []
    for cid, cell in cells.items():
        concepts = [o for o in cell["organs"] if o["kind"] == "concept"]
        decls = [o["id"] for o in cell["organs"] if o["kind"] == "decl"]
        absorbed = [o for o in concepts if o.get("bond") in ATTACH]

        # Rule-2 balloon: one decl absorbing several home-less concepts.
        rule = "rule2-absorption" if len(absorbed) >= min_absorbed else None

        # Rule-1 weld: `exact` fuses BOTH ways, so it is transitive by design (that
        # is what puts riemannZeta AND completedRiemannZeta in one atom). The cost is
        # that ONE over-broad exact grade welds every decl it names, plus every
        # concept naming those, into a single atom — e.g. the survey concept
        # "Bijection, injection and surjection" exact-claiming Function.{Bijective,
        # Injective,Surjective} drags Bijection and Surjective function into one cell,
        # though no edge joins them. Scoping this worklist to rule 2 left exactly that
        # case invisible — the only chaining that actually occurs. Same doctrine, same
        # channel: surface the grade, do not bend the rule.
        exact_concepts = [o for o in concepts if o.get("bond") == FUSE]
        if len(exact_concepts) >= 2 and len(decls) >= 2:
            rule = "rule1-exact-weld"

        if rule is None:
            continue
        suspects = absorbed if rule == "rule2-absorption" else exact_concepts
        note = ("each suspect claim asserts this concept has no formal home of its own "
                "and belongs in this atom; if that is wrong the grade should be "
                "`related` or `invocation`"
                if rule == "rule2-absorption" else
                "several concepts `exact`-claim several decls here, welding them into "
                "one atom; `exact` means IDENTITY, so an over-broad survey concept "
                "claiming many decls is the likely mis-grade")
        review.append({
            "cell": cid,
            "label": cell["label"],
            "rule": rule,
            "n_organs": len(cell["organs"]),
            "n_absorbed": len(suspects),
            "decls": decls,
            "suspect_claims": [
                {"qid": o["id"], "label": o.get("label"), "match_kind": o.get("bond"),
                 "absorbed_into": decls[0] if decls else None}
                for o in suspects
            ],
            "note": note + " — fix via catalog/data/grounding_overrides.jsonl",
        })
    review.sort(key=lambda r: (-r["n_absorbed"], -r["n_organs"], r["cell"]))
    stats["cells_flagged_rule2"] = sum(1 for r in review if r["rule"] == "rule2-absorption")
    stats["cells_flagged_rule1"] = sum(1 for r in review if r["rule"] == "rule1-exact-weld")
    stats["cells_flagged_for_review"] = len(review)
    return review


# ---- output -----------------------------------------------------------------

def write_jsonl(path: Path, meta: dict, rows: list[dict]) -> None:
    """Atomically publish a derived JSONL artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps({"_meta": meta}, separators=(",", ":")) + "\n")
        for row in rows:
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")
    tmp.replace(path)


def _write_jsonl_exclusive(path: Path, meta: dict, rows: list[dict]) -> None:
    """Durably stream one context artifact into fresh stage scratch space."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            descriptor = -1
            os.fchmod(handle.fileno(), 0o644)
            handle.write(json.dumps({"_meta": meta}, separators=(",", ":")) + "\n")
            for row in rows:
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        path.unlink(missing_ok=True)
        raise


def _synapse_meta(meta: dict) -> dict:
    keys = (
        "schema",
        "generated_at",
        "generation_id",
        "base_generated_at",
        "base_snapshot_id",
        "prov",
    )
    return {key: meta[key] for key in keys if key in meta} | {
        "counts": meta["counts"]
    }


def _review_meta(meta: dict, review: list[dict]) -> dict:
    rule_counts = Counter(row["rule"] for row in review)
    return {
        "schema": "brain/SCHEMA.md#v3",
        "generated_at": meta["generated_at"],
        **({"generation_id": meta["generation_id"]}
           if "generation_id" in meta else {}),
        "note": "cells flagged as tagger-quality worklist items: rule-2 "
                "absorptions and rule-1 exact welds; fix via "
                "grounding_overrides.jsonl",
        "counts": {
            "flagged": len(review),
            "rule2_absorption": rule_counts["rule2-absorption"],
            "rule1_exact_weld": rule_counts["rule1-exact-weld"],
        },
    }


def build(
    *,
    do_layout: bool = True,
    attach_kinds: tuple[str, ...] = ATTACH,
    links_path: Path | None = None,
    input_paths: CellInputPaths | None = None,
    strict_inputs: bool = False,
    layout_iterations: int = 200,
    generated_at: str | None = None,
    generation_id: str | None = None,
) -> tuple[list[dict], list[dict], dict, list[dict]]:
    paths = input_paths or _legacy_input_paths()
    if links_path is not None:
        paths = replace(paths, edges_links=Path(links_path))
    stats: Counter = Counter()
    prov = Prov()

    print("reading organ layer…", file=sys.stderr)
    nodes = {
        node["id"]: node
        for node in _iter_jsonl(paths.nodes, required=strict_inputs)
    }
    edges_by_kind: dict[str, list] = defaultdict(list)
    for edge in _iter_jsonl(paths.edges, required=strict_inputs):
        edges_by_kind[edge["kind"]].append(edge)
    print(f"  {len(nodes)} organs, "
          f"{sum(len(v) for v in edges_by_kind.values())} edges", file=sys.stderr)

    overrides = load_overrides(
        paths.grounding_overrides,
        required=strict_inputs and paths.grounding_overrides is not None,
    )
    apply_overrides(edges_by_kind["formalizes"], overrides, stats)
    rejected = _load_rejected(
        cut_log_path=paths.bot_cut_log,
        discovery_rejected_path=paths.discovery_rejected,
        strict=strict_inputs,
    )
    queue_items = _load_tag_queue(paths.queue_paths(), strict=strict_inputs)
    qbonds = queue_bonds(
        nodes, rejected, stats, overrides, queue_items=queue_items
    )
    print(f"  tag queue: {stats['queue_bonded']} bonded, "
          f"{stats['queue_rejected']} rejected, "
          f"{stats['queue_unresolved_decl']} unresolved, "
          f"{stats['queue_overridden']} overridden", file=sys.stderr)

    print("merging organs into cells…", file=sys.stderr)
    cells, owner, supercell_organs, merged_pairs = build_cells(
        nodes, edges_by_kind, qbonds, stats, prov, attach_kinds)
    # Rule 4 is the libraries': a plan citing a Stacks tag bonds to the page's owner
    # (build_synapses, `plan-xref`) and never claims the page itself.
    co_claims = attach_pages(cells, owner, nodes,
                             [e for e in edges_by_kind["xref"] if not is_plan_edge(e)],
                             supercell_organs, stats, prov)
    attach_articles(cells, owner, nodes, stats, prov)
    co_claims += attach_statements(cells, owner, nodes, edges_by_kind["matches"],
                                   stats, prov)
    print(f"  {len(cells)} cells", file=sys.stderr)

    print("aggregating synapses…", file=sys.stderr)
    synapses = build_synapses(cells, owner, edges_by_kind, co_claims, merged_pairs,
                              stats, prov, supercells=set(supercell_organs),
                              page_areas=page_areas(supercell_organs),
                              links_path=paths.edges_links,
                              links_required=strict_inputs)
    print(f"  {len(synapses)} synapses", file=sys.stderr)

    review = cell_review(cells, nodes, stats)
    print(f"  {len(review)} cells flagged for tagger review", file=sys.stderr)

    if do_layout:
        from layout import layout_cells  # local import: numpy only needed for layout
        print("laying out (build-time force sim)…", file=sys.stderr)
        layout_cells(cells, synapses, iterations=layout_iterations)

    rows = [cells[k] for k in sorted(cells)]
    base_meta = _jsonl_meta(paths.nodes)
    meta = {
        "schema": "brain/SCHEMA.md#v3",
        "generated_at": (
            generated_at
            if generated_at is not None
            else datetime.now(timezone.utc).isoformat(timespec="seconds")
        ),
        **({"generation_id": generation_id} if generation_id is not None else {}),
        "base_generated_at": base_meta.get("generated_at"),
        **({"base_snapshot_id": base_meta["snapshot_id"]}
           if base_meta.get("snapshot_id") else {}),
        "prov": prov.table,
        "supercell_organs": {k: v for k, v in sorted(supercell_organs.items())},
        "counts": {
            "cells": len(rows),
            "synapses": len(synapses),
            "organs": sum(len(c["organs"]) for c in rows),
            "multi_organ_cells": sum(1 for c in rows if len(c["organs"]) > 1),
            "largest_cell": max((len(c["organs"]) for c in rows), default=0),
        },
        "stats": dict(sorted(stats.items())),
    }
    return rows, synapses, meta, review


def _require_context_file(path: Path, label: str) -> Path:
    try:
        mode = path.lstat().st_mode
    except OSError as exc:
        raise BuildContextError(f"cells input {label!r} is unavailable: {path}") from exc
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise BuildContextError(f"cells input {label!r} is not a regular file: {path}")
    return path


def _context_input_paths(context: BuildContext) -> CellInputPaths:
    paths = CellInputPaths(
        nodes=context.dependency_output_for(
            STAGE_ID, "base-graph", "brain/data/nodes.jsonl"
        ),
        edges=context.dependency_output_for(
            STAGE_ID, "base-graph", "brain/data/edges.jsonl"
        ),
        edges_links=context.dependency_output_for(
            STAGE_ID, "base-graph", "brain/data/edges_links.jsonl"
        ),
        grounding_overrides=context.optional_one("grounding-overrides"),
        discovery_rejected=context.optional_one("brain-discovery-rejected"),
        bot_cut_log=context.optional_one("bot-cut-log"),
        bot_seed_queue=context.optional_one("bot-seed-queue"),
        bot_recycle_queue=context.optional_one("bot-recycle-queue"),
        bot_brain_queue=context.optional_one("bot-brain-queue"),
        bot_pool_candidates=context.optional_one("bot-pool-candidates"),
    )
    for label in ("nodes", "edges", "edges_links"):
        _require_context_file(getattr(paths, label), label)
    for label in (
        "grounding_overrides",
        "discovery_rejected",
        "bot_cut_log",
        "bot_seed_queue",
        "bot_recycle_queue",
        "bot_brain_queue",
        "bot_pool_candidates",
    ):
        path = getattr(paths, label)
        if path is not None:
            _require_context_file(path, label)
    return paths


def build_cells_from_context(context: BuildContext) -> tuple[Path, ...]:
    """Build and publish the sealed cells stage without ambient path discovery."""
    context.require_stage(
        STAGE_ID,
        program=STAGE_PROGRAM,
        argv=STAGE_ARGV,
        needs=STAGE_NEEDS,
        outputs=STAGE_OUTPUTS,
    )
    input_paths = _context_input_paths(context)
    outputs = tuple(
        context.output_for(STAGE_ID, relative) for _kind, relative in STAGE_OUTPUTS
    )
    assert_outputs_absent(outputs)
    require_same_filesystem(context.roots.scratch, context.roots.output)

    cells, synapses, meta, review = build(
        do_layout=context.configuration.layout_enabled,
        attach_kinds=context.configuration.cell_attach_kinds,
        input_paths=input_paths,
        strict_inputs=True,
        layout_iterations=context.configuration.layout_iterations,
        generated_at=context.generation_id,
        generation_id=context.generation_id,
    )
    documents = (
        (_review_meta(meta, review), review),
        (meta, cells),
        (_synapse_meta(meta), synapses),
    )
    output_parent = outputs[0].parent
    if any(output.parent != output_parent for output in outputs):
        raise BuildContextError("cells outputs must share one directory")
    # Keep publication as the final fallible operation in sealed mode.
    print(json.dumps(meta["counts"], indent=1), file=sys.stderr)
    print(
        "writing "
        + " + ".join(str(path.relative_to(context.roots.output)) for path in outputs),
        file=sys.stderr,
    )
    ensure_private_directory(context.roots.output, output_parent)
    scratch = context.scratch_for(STAGE_ID, "publish")
    with owned_directory(context.roots.scratch, scratch) as ownership:
        publications = []
        for output, (artifact_meta, rows) in zip(outputs, documents):
            staged = scratch / output.name
            _write_jsonl_exclusive(staged, artifact_meta, rows)
            publications.append((staged, output))
        require_same_filesystem(scratch, output_parent)
        publish_files_no_replace(publications, scratch=ownership)
    return outputs


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-layout", action="store_true",
                    help="skip the build-time force sim (fast iteration)")
    ap.add_argument("--stats", action="store_true", help="print the stats table and exit")
    ap.add_argument("--attach",
                    help="match_kinds that may attach a home-less concept (SCHEMA rule 2); "
                         "the excluded ones become synapses instead. "
                         f"choose from: {', '.join(ATTACHABLE)}")
    ap.add_argument("--build-context", type=Path)
    ap.add_argument("--stage-id")
    args = ap.parse_args(argv)

    if args.build_context is not None or args.stage_id is not None:
        if args.build_context is None or args.stage_id is None:
            ap.error("--build-context and --stage-id must be provided together")
        if args.stage_id != STAGE_ID:
            ap.error(f"this reducer only supports context stage {STAGE_ID!r}")
        if args.no_layout or args.stats or args.attach is not None:
            ap.error("context mode forbids --no-layout, --stats, and --attach")
        build_cells_from_context(BuildContext.load(args.build_context))
        return

    # Validate: an unknown kind used to be accepted silently (and quietly build a
    # DIFFERENT graph), while a real-but-unranked kind raised a bare KeyError deep
    # in merge(). Widening the merge set is a contract change — fail loudly here.
    attach_kinds = tuple(k for k in (args.attach or ",".join(ATTACH)).split(",") if k)
    unknown = [k for k in attach_kinds if k not in ATTACH_RANK]
    if unknown:
        ap.error(f"--attach: unknown match_kind(s) {unknown}; "
                 f"choose from {list(ATTACHABLE)}")
    cells, synapses, meta, review = build(do_layout=not args.no_layout,
                                          attach_kinds=attach_kinds)
    if args.stats:
        print(json.dumps({"counts": meta["counts"], "stats": meta["stats"]}, indent=1))
        return

    write_jsonl(CELLS_OUT, meta, cells)
    write_jsonl(SYNAPSES_OUT, _synapse_meta(meta), synapses)
    write_jsonl(REVIEW_OUT, _review_meta(meta, review), review)
    print(json.dumps(meta["counts"], indent=1), file=sys.stderr)
    print(f"wrote {CELLS_OUT.relative_to(ROOT)} + {SYNAPSES_OUT.relative_to(ROOT)}"
          f" + {REVIEW_OUT.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    main()
