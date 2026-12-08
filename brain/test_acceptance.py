#!/usr/bin/env python3
"""BRAIN acceptance gate — the datapoints of brain/SCHEMA.md §Acceptance + invariants.

Runs against brain/data/{nodes,edges,edges_links}.jsonl and exits 0 only if
every check passes (plain python3, no pytest — usable as a CI gate). The edge
set ships split across two files (GitHub 100 MB limit): edges.jsonl = every
kind except `links`; edges_links.jsonl = only kind=='links' rows — gitignored
and rebuilt by brain/build_edges.py, absent ⇒ treated as empty. Beyond the
datapoints it enforces the schema laws: every edge carries
kind/provenance/confidence; every provenance.source is a key in
catalog/data/source_registry.json (the single source of truth for provenance);
every `formalizes` dst resolves to a node in nodes.jsonl — build_edges only
emits decls that passed the existence oracle, so at test time nodes.jsonl
membership IS the oracle proxy (re-running the oracle here would just re-test
the builder); every `contains` edge joins two existing nodes; node ids are
unique.

P3 (insphere multi-QID) and P4 (Q217413 container link) depend on the agent
discovery workflow's verified fold-in; until that lands they fail with a
distinct PENDING DISCOVERY tag. Pending is still not passing — exit stays 1.

v2 datapoints P6-P10 (ext nodes / projected links / snippet licensing / units +
gold facet bits / literature bibliography links) auto-SKIP — with a printed
note, never counted as passing — when catalog/data/external/ lacks the needed
ingest file (P6-P8, P10) or when nodes.jsonl predates the v2 unit build (P9).
Skipped checks don't gate exit. P12-P14 cover the generic Lean-repo frontier
(registry entries; TauCeti minted + count-conserved; FC count conservation);
P13/P14 auto-SKIP without their catalog/data harvest files. P15/P16 cover the
deterministic frontier→Mathlib `invocation` edges: P15 re-verifies every
invocation edge against its harvest snippet (full-FQ-name word-boundary match
— a bare suffix like 'Basis' inside 'h.Basis'/'Module.Basis' must never have
minted an edge, and 'decl:Mathlib:Basis' never appears as a target unless the
snippet contained the standalone full string); P16 requires TauCeti invocation
edges to exist when the tauceti harvest does. P18: no xref row names a plan (a
plan CITES a Stacks tag), neither in the base graph nor in the graduated community
edges, the two inputs build_shards folds into xref_index.json.

    python3 brain/test_acceptance.py
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from itertools import chain
from pathlib import Path

from ingest.common import ExternalPairError, validate_external_directory
from plans_layer import PLAN_PREFIX, PLANS_ROOT, SOURCE as PLANS_SOURCE, check_plans

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data"
NODES = DATA / "nodes.jsonl"
EDGES = DATA / "edges.jsonl"
EDGES_LINKS = DATA / "edges_links.jsonl"   # split-out links rows; absent ⇒ empty
REGISTRY = ROOT / "catalog" / "data" / "source_registry.json"
EXTERNAL = Path(os.environ.get("BRAIN_EXTERNAL_DIR",
                               str(ROOT / "catalog" / "data" / "external")))
TAGS = ROOT / "catalog" / "data" / "mathlib_tag_xrefs.jsonl"
# build_shards.py's other xref input (graduated community edges; absent ⇒ empty) and its
# output, which the nightly builds only AFTER this gate (site/ops/brain-nightly.sh)
COMMUNITY_EDGES = DATA / "community_edges.jsonl"
XREF_INDEX = ROOT / "site" / "assets" / "brain" / "xref_index.json"
PLAN_CELL_PREFIX = "cell:" + PLAN_PREFIX

MAX_EXAMPLES = 5  # cap per-failure example spam

# Datapoint targets (SCHEMA.md §Acceptance)
ABELIAN = "Q181296"
COMM_GROUP = "decl:Mathlib:CommGroup"
# Accept the canonical encodings of "the LMFDB knowl group.abelian" — the
# registry key is lmfdb_knowl, the SCHEMA prose says lmfdb:group.abelian.
LMFDB_ABELIAN = re.compile(r"^(?:xref:|obj:)?lmfdb(?:_knowl)?:group\.abelian$")
MODULE_DECL = "decl:Mathlib:Module"
MODULE_QIDS = {"Q18848", "Q125977"}
INSPHERE_DECL = "decl:Mathlib:Affine.Simplex.insphere"
INSPHERE_QIDS = {"Q354337", "Q683362"}
CAT_THEORY = "Q217413"
CAT_CONTAINER = "path:Mathlib/CategoryTheory"
FIELD_P31 = "Q1936384"  # "area of mathematics"

PENDING_DISCOVERY = {"P3", "P4"}


def registry_source_keys() -> set[str]:
    """All valid provenance.source values: the spine key plus every entry key
    of every *_sources-style section (nested dict-of-dicts)."""
    reg = json.loads(REGISTRY.read_text())
    keys: set[str] = set()
    for section, val in reg.items():
        if not isinstance(val, dict):
            continue
        if section == "spine":
            if isinstance(val.get("key"), str):
                keys.add(val["key"])
            continue
        for k, v in val.items():
            if isinstance(v, dict) and ("name" in v or "kind" in v):
                keys.add(k)
    return keys


def registry_crossrefs() -> dict[str, dict]:
    """crossref_sources — valid ext `db` values + per-source snippet policy."""
    return json.loads(REGISTRY.read_text()).get("crossref_sources", {})


def first_meta(path: Path) -> dict:
    """The first-line {"_meta": ...} payload of a jsonl artifact, {} if absent."""
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                return {}
            return rec.get("_meta", {}) if isinstance(rec, dict) else {}
    return {}


def iter_jsonl(path: Path, require_key: str):
    """Stream records, skipping blank lines and _meta/attribution rows
    (rows lacking the identity key)."""
    with path.open() as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                raise SystemExit(f"FATAL: {path.name}:{lineno} is not valid JSON")
            if isinstance(rec, dict) and require_key in rec:
                yield rec


def is_plan_id(node_id: object, plan_ids: set[str]) -> bool:
    """A plan node (type "plan"), any `tauceti:` id, a plan cell (`cell:tauceti:`), or a
    `path:Plans` container."""
    return isinstance(node_id, str) and (
        node_id in plan_ids or node_id.startswith(PLAN_PREFIX)
        or node_id.startswith(PLAN_CELL_PREFIX)
        or node_id == PLANS_ROOT or node_id.startswith(PLANS_ROOT + "/"))


def is_plan_xref(rec: dict, plan_ids: set[str]) -> bool:
    """An xref row with a plan endpoint or a plan's provenance (P18)."""
    prov = rec.get("provenance")
    return rec.get("kind") == "xref" and (
        is_plan_id(rec.get("src"), plan_ids) or is_plan_id(rec.get("dst"), plan_ids)
        or (isinstance(prov, dict) and prov.get("source") == PLANS_SOURCE))


def plan_ids_in_xref_index(path: Path, plan_ids: set[str]) -> list[str]:
    """Every plan id xref_index.json names, as a page key or as a node under one."""
    index = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(index, dict):
        raise ValueError("not a page -> [node ids] object")
    named: set[str] = set()
    for page, ids in index.items():
        named.update(i for i in [page, *(ids if isinstance(ids, list) else [])]
                     if is_plan_id(i, plan_ids))
    return sorted(named)


def main() -> int:
    missing = [p for p in (NODES, EDGES, REGISTRY) if not p.exists()]
    if missing:
        print("BRAIN acceptance: FAIL — required artifacts missing:")
        for p in missing:
            print(f"  - {p.relative_to(ROOT)}")
        print("(run brain/build_nodes.py + brain/build_edges.py first)")
        return 1

    if EXTERNAL.is_dir():
        try:
            validate_external_directory(EXTERNAL)
        except (OSError, ValueError, ExternalPairError) as exc:
            print(f"BRAIN acceptance: FAIL — external ingest pair invalid: {exc}")
            return 1

    valid_sources = registry_source_keys()
    crossrefs = registry_crossrefs()
    no_snippet_dbs = {k for k, v in crossrefs.items()
                      if not (v.get("ingest") or {}).get("snippets")}

    # ---- nodes pass: id set, duplicates, targeted payloads -------------------
    node_ids: set[str] = set()
    dup_ids: Counter[str] = Counter()
    n_nodes = 0
    cat_node = None
    n_ext = 0
    ext_bad_db: Counter[str] = Counter()
    ext_snippet_bad: list[str] = []
    lmfdb_ext: dict | None = None
    n_units = 0
    unit_has_decls: set[str] = set()
    gold_bit_decls: set[str] = set()   # bare decl labels with f bit0
    decl_labels: set[str] = set()
    lit_paper_ids: set[str] = set()    # lit:<arxiv_id> paper-level nodes
    n_tc_decl_nodes = 0                # decl:TauCeti:* nodes (P13)
    n_fc_decl_nodes = 0                # decl:FormalConjectures:* nodes (P14)
    n_plan_nodes = 0                   # plan nodes (P17)
    plan_ids: set[str] = set()         # their ids (P18)
    for rec in iter_jsonl(NODES, "id"):
        n_nodes += 1
        nid = rec["id"]
        if nid in node_ids:
            dup_ids[nid] += 1
        node_ids.add(nid)
        if nid == CAT_THEORY:
            cat_node = rec
        t = rec.get("type")
        if t == "ext":
            n_ext += 1
            if rec.get("db") not in crossrefs:
                ext_bad_db[str(rec.get("db"))] += 1
            if rec.get("db") in no_snippet_dbs and "snippet" in rec \
                    and len(ext_snippet_bad) < MAX_EXAMPLES:
                ext_snippet_bad.append(nid)
            if LMFDB_ABELIAN.match(nid):
                lmfdb_ext = rec
        elif t == "concept":
            u = rec.get("unit")
            if isinstance(u, dict):
                n_units += 1
                if u.get("decls"):
                    unit_has_decls.add(nid)
        elif t == "decl":
            decl_labels.add(rec.get("label"))
            if rec.get("f", 0) & 1:
                gold_bit_decls.add(rec.get("label"))
            if nid.startswith("decl:TauCeti:"):
                n_tc_decl_nodes += 1
            elif nid.startswith("decl:FormalConjectures:"):
                n_fc_decl_nodes += 1
        elif t == "literature" and "#" not in nid:
            lit_paper_ids.add(nid)
        elif t == "plan":
            n_plan_nodes += 1
            plan_ids.add(nid)

    # ---- edges pass: invariants + targeted captures, one streaming pass ------
    n_edges = 0
    bad_shape: list[str] = []          # missing kind/provenance/confidence
    n_bad_shape = 0
    unknown_sources: Counter[str] = Counter()
    fz_bad_dst: list[str] = []         # formalizes dst not a known node / bad prefix
    n_fz_bad_dst = 0
    contains_bad: list[str] = []
    n_contains_bad = 0

    abelian_fz: set[str] = set()       # formalizes dsts of Q181296
    abelian_xref: set[str] = set()     # xref dsts of Q181296
    module_in: set[str] = set()        # formalizes srcs into Module
    insphere_in: set[str] = set()      # formalizes srcs into insphere
    cat_fz: set[str] = set()           # formalizes dsts of Q217413
    fz_concepts: set[str] = set()      # concepts with >=1 formalizes->decl
    n_projected = 0                    # concept->concept projected links edges
    n_biblio = 0                       # paper->paper bibliography links edges
    n_fc_fz = 0                        # formalizes edges onto FormalConjectures decls
    fc_e1_xref = False                 # Erdos1.erdos_1 -> xref:erdos:1 witness
    n_invocation = 0                   # deterministic frontier->Mathlib invocation
    n_tc_invocation = 0                # ... with a decl:TauCeti:* src
    inv_shape_bad: list[str] = []      # malformed invocation edges (P15)
    n_inv_shape_bad = 0
    inv_edges: list[tuple[str, str, str]] = []  # (src, dst, evidence.name)
    plan_edge_keys: set[tuple[str, str, str]] = set()  # (kind, src, dst), P17
    plan_xref: list[str] = []          # xref rows naming a plan (P18)
    n_plan_xref = 0

    edge_streams = [iter_jsonl(EDGES, "src")]
    if EDGES_LINKS.exists():
        edge_streams.append(iter_jsonl(EDGES_LINKS, "src"))
    else:
        print(f"NOTE: {EDGES_LINKS.relative_to(ROOT)} missing — links edges "
              f"treated as empty (rebuild with brain/build_edges.py)")
    for rec in chain(*edge_streams):
        n_edges += 1
        src, dst, kind = rec["src"], rec.get("dst", ""), rec.get("kind")
        prov = rec.get("provenance")
        if not kind or not isinstance(prov, dict) or not prov.get("source") \
                or not rec.get("confidence"):
            n_bad_shape += 1
            if len(bad_shape) < MAX_EXAMPLES:
                bad_shape.append(f"{src} -{kind}-> {dst}")
        elif prov["source"] not in valid_sources:
            unknown_sources[prov["source"]] += 1
        if isinstance(prov, dict) and prov.get("source") == PLANS_SOURCE:
            plan_edge_keys.add((kind, src, dst))
        if kind == "xref" and is_plan_xref(rec, plan_ids):
            n_plan_xref += 1
            if len(plan_xref) < MAX_EXAMPLES:
                plan_xref.append(f"{src} -xref-> {dst}")

        if kind == "formalizes":
            if not (dst.startswith("decl:") or dst.startswith("path:")) \
                    or dst not in node_ids:
                n_fz_bad_dst += 1
                if len(fz_bad_dst) < MAX_EXAMPLES:
                    fz_bad_dst.append(f"{src} -> {dst}")
            if src.startswith("Q") and dst.startswith("decl:"):
                fz_concepts.add(src)
            if dst.startswith("decl:FormalConjectures:"):
                n_fc_fz += 1
            if src == ABELIAN:
                abelian_fz.add(dst)
            elif src == CAT_THEORY:
                cat_fz.add(dst)
            if dst == MODULE_DECL:
                module_in.add(src)
            elif dst == INSPHERE_DECL:
                insphere_in.add(src)
        elif kind == "contains":
            if src not in node_ids or dst not in node_ids:
                n_contains_bad += 1
                if len(contains_bad) < MAX_EXAMPLES:
                    contains_bad.append(f"{src} -> {dst}")
        elif kind == "xref" and src == ABELIAN:
            abelian_xref.add(dst)
        elif kind == "xref" and dst == "xref:erdos:1" \
                and src == "decl:FormalConjectures:Erdos1.erdos_1":
            fc_e1_xref = True
        elif kind == "invocation":
            n_invocation += 1
            if src.startswith("decl:TauCeti:"):
                n_tc_invocation += 1
            name = (rec.get("evidence") or {}).get("name")
            bare = dst.split(":", 2)[2] if dst.count(":") >= 2 else ""
            if (not src.startswith("decl:") or src.startswith("decl:Mathlib:")
                    or not dst.startswith("decl:Mathlib:")
                    or dst not in node_ids or src not in node_ids
                    or name != bare
                    or (rec.get("provenance") or {}).get("method")
                    != "fq-name-in-statement"):
                n_inv_shape_bad += 1
                if len(inv_shape_bad) < MAX_EXAMPLES:
                    inv_shape_bad.append(f"{src} -> {dst} (name={name!r})")
            else:
                inv_edges.append((src, dst, name))
        elif kind == "links":
            ev = rec.get("evidence") or {}
            if ev.get("projected") is True \
                    and src.startswith("Q") and dst.startswith("Q"):
                n_projected += 1
            elif ev.get("context") == "bibliography" \
                    and src in lit_paper_ids and dst in lit_paper_ids:
                n_biblio += 1

    # ---- checks ---------------------------------------------------------------
    # (id, description, ok, details)
    checks: list[tuple[str, str, bool, list[str]]] = []

    has_lmfdb = any(LMFDB_ABELIAN.match(d) for d in abelian_xref)
    has_cg = COMM_GROUP in abelian_fz
    checks.append((
        "P1", f"{ABELIAN} abelian group: xref->lmfdb:group.abelian + formalizes->{COMM_GROUP}",
        has_lmfdb and has_cg,
        ([] if has_lmfdb else [f"no lmfdb group.abelian xref (xrefs seen: {sorted(abelian_xref)[:MAX_EXAMPLES]})"])
        + ([] if has_cg else [f"no formalizes->{COMM_GROUP} (has: {sorted(abelian_fz)[:MAX_EXAMPLES]})"]),
    ))

    mod_missing = MODULE_QIDS - module_in
    checks.append((
        "P2", f"{MODULE_DECL} has >=2 inbound formalizes incl. Q18848+Q125977",
        len(module_in) >= 2 and not mod_missing,
        [f"inbound={sorted(module_in)}, missing={sorted(mod_missing)}"] if (len(module_in) < 2 or mod_missing) else [],
    ))

    ins_missing = INSPHERE_QIDS - insphere_in
    checks.append((
        "P3", f"{INSPHERE_DECL} has >=2 inbound formalizes incl. Q354337+Q683362",
        len(insphere_in) >= 2 and not ins_missing,
        [f"inbound={sorted(insphere_in)}, missing={sorted(ins_missing)}"] if (len(insphere_in) < 2 or ins_missing) else [],
    ))

    has_container = CAT_CONTAINER in cat_fz
    p31 = (cat_node or {}).get("altitude_evidence", {}).get("p31", [])
    has_p31 = FIELD_P31 in p31
    checks.append((
        "P4", f"{CAT_THEORY} category theory: formalizes->{CAT_CONTAINER} + P31 {FIELD_P31}",
        has_container and has_p31,
        ([] if has_container else [f"no formalizes->{CAT_CONTAINER} (has: {sorted(cat_fz)[:MAX_EXAMPLES]})"])
        + ([] if has_p31 else [f"altitude_evidence.p31={p31}"
                               + ("" if cat_node else f" (node {CAT_THEORY} missing)")]),
    ))

    checks.append((
        "P5a", "every edge has kind + provenance.source + confidence",
        n_bad_shape == 0,
        [f"{n_bad_shape} malformed edges, e.g. {bad_shape}"] if n_bad_shape else [],
    ))
    checks.append((
        "P5b", "every provenance.source is a source_registry.json key",
        not unknown_sources,
        [f"unknown source '{s}' on {c} edges" for s, c in unknown_sources.most_common(MAX_EXAMPLES)],
    ))
    checks.append((
        "P5c", "every formalizes dst is an existing decl:/path: node (oracle proxy)",
        n_fz_bad_dst == 0,
        [f"{n_fz_bad_dst} bad formalizes dsts, e.g. {fz_bad_dst}"] if n_fz_bad_dst else [],
    ))
    checks.append((
        "P5d", "every contains edge joins two existing nodes",
        n_contains_bad == 0,
        [f"{n_contains_bad} dangling contains edges, e.g. {contains_bad}"] if n_contains_bad else [],
    ))
    checks.append((
        "P5e", "no duplicate node ids",
        not dup_ids,
        [f"'{i}' appears {c + 1}x" for i, c in dup_ids.most_common(MAX_EXAMPLES)],
    ))

    # Rollups carry provenance at artifact level (_meta first line) by design —
    # per-row provenance on 287MB of weights would say the same thing 3M times.
    rollup_bad: list[str] = []
    rollups = sorted(DATA.glob("rollup_edges.*.jsonl"))
    for rp in rollups:
        with rp.open() as f:
            first = json.loads(f.readline() or "{}")
        meta = first.get("_meta") if isinstance(first, dict) else None
        if not isinstance(meta, dict) or meta.get("provenance_source") not in valid_sources:
            rollup_bad.append(f"{rp.name}: _meta.provenance_source="
                              f"{(meta or {}).get('provenance_source')!r}")
    checks.append((
        "P5f", f"rollup artifacts ({len(rollups)}) carry a registry-keyed _meta provenance",
        not rollup_bad,
        rollup_bad[:MAX_EXAMPLES],
    ))

    # ---- v2 datapoints (SCHEMA.md 6-9) — auto-skip without their inputs -------
    # ok == "skip": external ingest (P6-P8) or the v2 unit build (P9) hasn't run
    # here yet; a skip prints its reason and never counts as passing.
    lmfdb_pages = any((EXTERNAL / f"{k}_pages.jsonl").exists()
                      for k in ("lmfdb_knowl", "lmfdb"))
    if not lmfdb_pages:
        checks.append(("P6", "ext lmfdb group.abelian node w/ CC-BY-SA snippet, "
                       "reached from Q181296", "skip",
                       [f"no lmfdb pages file under {EXTERNAL} — ingest not run"]))
    else:
        has_node = lmfdb_ext is not None
        has_snip = bool(has_node and lmfdb_ext.get("snippet")
                        and "CC-BY-SA" in (lmfdb_ext.get("snippet_license") or ""))
        reached = any(LMFDB_ABELIAN.match(d) and d in node_ids
                      for d in abelian_xref)
        checks.append((
            "P6", "ext lmfdb group.abelian node w/ CC-BY-SA snippet, reached from Q181296",
            has_node and has_snip and reached,
            ([] if has_node else ["no ext node matching lmfdb group.abelian"])
            + ([] if has_snip else ["node lacks a CC-BY-SA snippet"
                                    + (f" (license={lmfdb_ext.get('snippet_license')!r})"
                                       if has_node else "")])
            + ([] if reached else [f"{ABELIAN} has no xref edge landing on the node"]),
        ))

    if not any(EXTERNAL.glob("*_links.jsonl")):
        checks.append(("P7", ">=1 projected links edge joins two concept QIDs",
                       "skip",
                       [f"no *_links.jsonl under {EXTERNAL} — ingest not run"]))
    else:
        checks.append((
            "P7", ">=1 projected links edge joins two concept QIDs",
            n_projected >= 1,
            [] if n_projected else ["no links edge with evidence.projected==true "
                                    "between two Q-ids"],
        ))

    if not any(EXTERNAL.glob("*_pages.jsonl")):
        checks.append(("P8", "every ext db is a registry crossref key; "
                       "no-content dbs carry no snippet", "skip",
                       [f"no *_pages.jsonl under {EXTERNAL} — ingest not run"]))
    else:
        checks.append((
            "P8", f"every ext db ({n_ext} ext nodes) is a registry crossref key; "
                  f"no-content dbs carry no snippet",
            not ext_bad_db and not ext_snippet_bad,
            [f"unregistered db '{d}' on {c} ext nodes"
             for d, c in ext_bad_db.most_common(MAX_EXAMPLES)]
            + [f"snippet stored on no-content-source node {i}"
               for i in ext_snippet_bad],
        ))

    if n_units == 0:
        checks.append(("P9", "formalized concepts carry unit.decls; f bit0 == "
                       "gold @[wikidata] tag rows", "skip",
                       ["no concept carries `unit` — nodes.jsonl predates the "
                        "v2 build (rerun brain/build_nodes.py)"]))
    else:
        unit_missing = sorted(fz_concepts - unit_has_decls)
        details = ([f"{len(unit_missing)} formalized concepts lack unit.decls, "
                    f"e.g. {unit_missing[:MAX_EXAMPLES]}"] if unit_missing else [])
        gold_ok = True
        if TAGS.exists():
            expected = set()
            with TAGS.open() as f:
                for line in f:
                    line = line.strip()
                    if line:
                        r = json.loads(line)
                        if r.get("db") == "wikidata" and r.get("decl") in decl_labels:
                            expected.add(r["decl"])
            extra = sorted(gold_bit_decls - expected)
            missing = sorted(expected - gold_bit_decls)
            gold_ok = not extra and not missing
            if extra:
                details.append(f"f bit0 set on non-gold decls: {extra[:MAX_EXAMPLES]}")
            if missing:
                details.append(f"gold-tagged decls missing f bit0: {missing[:MAX_EXAMPLES]}")
        else:
            details.append(f"NOTE: {TAGS.name} missing — gold-bit equality half skipped")
        checks.append((
            "P9", "formalized concepts carry unit.decls; f bit0 == gold @[wikidata] tag rows",
            not unit_missing and gold_ok,
            details,
        ))

    if not (EXTERNAL / "arxiv_citations.jsonl").exists():
        checks.append(("P10", ">=1 bibliography links edge joins two lit "
                       "paper nodes", "skip",
                       [f"no arxiv_citations.jsonl under {EXTERNAL} — "
                        f"openalex ingest not run"]))
    else:
        checks.append((
            "P10", ">=1 bibliography links edge joins two lit paper nodes",
            n_biblio >= 1,
            [] if n_biblio else
            ["no links edge with evidence.context=='bibliography' between two "
             "lit:<arxiv_id> paper nodes (rebuild edges_links.jsonl with "
             "brain/build_edges.py)"],
        ))

    # ---- unsolved-problems frontier (SCHEMA "Unsolved-problems frontier") ----
    if not (ROOT / "catalog" / "data" / "formal_conjectures.jsonl").exists():
        checks.append(("P11", "Erdős round-trip: FC decl node + minted "
                       "xref:erdos page + >=1 concept formalizes join", "skip",
                       ["no catalog/data/formal_conjectures.jsonl — "
                        "formal-conjectures ingest not run"]))
    else:
        e1 = "decl:FormalConjectures:Erdos1.erdos_1"
        has_decl = e1 in node_ids
        has_page = "xref:erdos:1" in node_ids
        checks.append((
            "P11", "Erdős round-trip: Erdos1.erdos_1 decl node -> xref:erdos:1 "
                   "(minted page) + >=1 concept formalizes join onto FC",
            has_decl and has_page and fc_e1_xref and n_fc_fz >= 1,
            ([] if has_decl else [f"{e1} not a node"])
            + ([] if has_page else ["xref:erdos:1 not minted as an ext node"])
            + ([] if fc_e1_xref else [f"no xref edge {e1} -> xref:erdos:1"])
            + ([] if n_fc_fz else ["no formalizes edge lands on any "
                                   "decl:FormalConjectures:* node"]),
        ))

    # ---- generic Lean-repo frontier (TauCeti + user-registered repos) --------
    frontier = json.loads(REGISTRY.read_text()).get("frontier_sources", {})
    p12_bad: list[str] = []
    for key in ("tauceti", "user_lean_repos"):
        entry = frontier.get(key)
        if not isinstance(entry, dict):
            p12_bad.append(f"frontier_sources.{key} missing")
            continue
        for field in ("name", "layer", "our_provenance", "target_license",
                      "ingest"):
            if not entry.get(field):
                p12_bad.append(f"frontier_sources.{key}.{field} missing")
        if key not in valid_sources:
            p12_bad.append(f"'{key}' not accepted as a provenance source")
    checks.append((
        "P12", "frontier registry: tauceti + user_lean_repos entries valid and "
               "accepted as provenance sources",
        not p12_bad, p12_bad[:MAX_EXAMPLES],
    ))

    nodes_notes = first_meta(NODES).get("notes", {})
    tc_ingest = ROOT / "catalog" / "data" / "tauceti.jsonl"
    if not tc_ingest.exists():
        checks.append(("P13", "TauCeti frontier: decl:TauCeti:* nodes + "
                       "path:TauCeti container; count matches the harvest",
                       "skip",
                       ["no catalog/data/tauceti.jsonl — tauceti ingest not "
                        "run (brain/ingest/lean_repo.py tauceti)"]))
    else:
        tc_stats = (nodes_notes.get("frontier_repos") or {}).get("TauCeti", {})
        tc_expected = first_meta(tc_ingest).get("n_decls")
        conserved = (isinstance(tc_expected, int)
                     and n_tc_decl_nodes == tc_stats.get("decls")
                     and n_tc_decl_nodes + tc_stats.get("duplicate_decls", 0)
                     == tc_expected)
        checks.append((
            "P13", "TauCeti frontier: decl:TauCeti:* nodes + path:TauCeti "
                   "container; count matches the harvest",
            n_tc_decl_nodes >= 1 and "path:TauCeti" in node_ids and conserved,
            ([] if n_tc_decl_nodes else ["no decl:TauCeti:* node in nodes.jsonl"])
            + ([] if "path:TauCeti" in node_ids else ["path:TauCeti not a node"])
            + ([] if conserved else
               [f"count drift: {n_tc_decl_nodes} nodes vs notes {tc_stats} vs "
                f"harvest n_decls={tc_expected} (rerun brain/build_nodes.py)"]),
        ))

    fc_ingest = ROOT / "catalog" / "data" / "formal_conjectures.jsonl"
    if not fc_ingest.exists():
        checks.append(("P14", "FC decl-count conservation: minted == harvested "
                       "- duplicates", "skip",
                       ["no catalog/data/formal_conjectures.jsonl — "
                        "formal-conjectures ingest not run"]))
    else:
        fc_expected = first_meta(fc_ingest).get("n_decls")
        fc_minted = nodes_notes.get("fc_decls")
        fc_dups = nodes_notes.get("fc_duplicate_decls", 0)
        fc_ok = (isinstance(fc_expected, int) and n_fc_decl_nodes == fc_minted
                 and n_fc_decl_nodes + fc_dups == fc_expected)
        checks.append((
            "P14", "FC decl-count conservation: minted == harvested - duplicates",
            fc_ok,
            [] if fc_ok else
            [f"count drift: {n_fc_decl_nodes} decl:FormalConjectures:* nodes, "
             f"notes fc_decls={fc_minted} fc_duplicate_decls={fc_dups}, "
             f"harvest n_decls={fc_expected} (rerun brain/build_nodes.py)"],
        ))

    # ---- deterministic invocation edges (frontier decl -> Mathlib decl) ------
    # P15 re-verifies every invocation edge against its source's harvest
    # snippet: the FULL FQ name must occur at word boundaries (identifier chars
    # + dots on either side break the match), so a suffix occurrence — 'Basis'
    # inside 'h.Basis' or 'Module.Basis' — can never justify an edge. The
    # decl:Mathlib:Basis sentinel is the same law applied to the historic
    # failure mode: it may be a target ONLY if the snippet contains the
    # standalone full string 'Basis'.
    snippet_of: dict[str, str] = {}    # decl node id -> statement snippet
    harvests: list[tuple[str, Path]] = []
    if tc_ingest.exists():
        harvests.append(("TauCeti", tc_ingest))
    if fc_ingest.exists():
        harvests.append(("FormalConjectures", fc_ingest))
    user_repo_dir = ROOT / "catalog" / "data" / "user_repos"
    if user_repo_dir.is_dir():
        for up in sorted(user_repo_dir.glob("*.jsonl")):
            lib = first_meta(up).get("lib")
            if lib:
                harvests.append((str(lib), up))
    for lib, hp in harvests:
        # same row filter as the builder's _read_frontier_jsonl
        rows = [r for r in iter_jsonl(hp, "decl")
                if r.get("module") and r.get("file")]
        for r in sorted(rows, key=lambda r: r["decl"]):
            # first-in-sorted-order wins, matching the builder's dedupe
            snippet_of.setdefault(f"decl:{lib}:{r['decl']}", r.get("code") or "")
    inv_unverifiable = 0
    inv_no_snippet_match: list[str] = []
    n_inv_no_snippet_match = 0
    basis_targets = 0
    for src, dst, name in inv_edges:
        if dst == "decl:Mathlib:Basis":
            basis_targets += 1
        code = snippet_of.get(src)
        if code is None:
            inv_unverifiable += 1      # harvest for this repo absent here
            continue
        if not re.search(r"(?<![\w'!?.])" + re.escape(name) + r"(?![\w'!?.])",
                         code):
            n_inv_no_snippet_match += 1
            if len(inv_no_snippet_match) < MAX_EXAMPLES:
                inv_no_snippet_match.append(f"{src} -> {dst}: {name!r} not a "
                                            f"whole token in the snippet")
    p15_details = (
        ([f"{n_inv_shape_bad} malformed invocation edges, e.g. {inv_shape_bad}"]
         if n_inv_shape_bad else [])
        + ([f"{n_inv_no_snippet_match} edges whose full FQ name is NOT a "
            f"word-bounded token of the source snippet (suffix-match bug), "
            f"e.g. {inv_no_snippet_match}"] if n_inv_no_snippet_match else [])
        + ([f"NOTE: {inv_unverifiable} invocation edges lack a local harvest "
            f"snippet — content check skipped for those"]
           if inv_unverifiable else [])
        + ([f"NOTE: decl:Mathlib:Basis is a target {basis_targets}x — each "
            f"occurrence passed the standalone-full-string check above"]
           if basis_targets else []))
    # Unverifiable edges (harvest absent locally) gate visibly as 'skip'
    # rather than silently passing — a fresh checkout without gitignored
    # user-repo harvests must not report a green content check it never ran.
    p15_ok: bool | str = (n_inv_shape_bad == 0 and n_inv_no_snippet_match == 0)
    if p15_ok and inv_unverifiable:
        p15_ok = "skip"
    checks.append((
        "P15", f"invocation edges ({n_invocation}) are frontier-decl -> existing "
               f"decl:Mathlib:* with evidence.name == full FQ name, re-verified "
               f"word-bounded in the harvest snippet (no suffix matches; "
               f"Basis sentinel)",
        p15_ok,
        p15_details,
    ))

    if not tc_ingest.exists():
        checks.append(("P16", "TauCeti invocation edges exist (>0)", "skip",
                       ["no catalog/data/tauceti.jsonl — tauceti ingest not "
                        "run (brain/ingest/lean_repo.py tauceti)"]))
    else:
        checks.append((
            "P16", "TauCeti invocation edges exist (>0)",
            n_tc_invocation >= 1,
            [] if n_tc_invocation else
            ["tauceti.jsonl present but no invocation edge has a "
             "decl:TauCeti:* src (rerun brain/build_edges.py)"],
        ))

    # ---- the plans layer and its held list (brain/plans_layer.py) -------------
    # A held edge never disappears silently: against the previous build's held
    # list, each one is still held, emitted, or gone with its export row.
    p17_ok, p17_details = check_plans(
        nodes_meta=first_meta(NODES), n_plan_nodes=n_plan_nodes, node_ids=node_ids,
        plan_edge_keys=plan_edge_keys, data_dir=DATA)
    checks.append((
        "P17", "plans layer: the staged export is the one the build read; every held "
               "edge is accounted for (previous - emitted - gone + new = current)",
        p17_ok, p17_details,
    ))

    # ---- no xref names a plan (SCHEMA "Plans layer") ---------------------------
    # A plan CITES a Stacks tag, never xrefs it: build_shards folds every xref row of
    # edges.jsonl and of community_edges.jsonl into xref_index.json, whose readers take a
    # shared page as "these are one object". Both inputs gate here. The index itself is
    # built after this gate (brain-nightly.sh), so the one on disk is the previous
    # build's: it is reported, never gated (the clean inputs above fix the next one, and
    # a red gate would keep build_shards from ever replacing it).
    community_plan_xref: list[str] = []
    n_community_plan_xref = 0
    if COMMUNITY_EDGES.exists():
        for rec in iter_jsonl(COMMUNITY_EDGES, "src"):
            if is_plan_xref(rec, plan_ids):
                n_community_plan_xref += 1
                if len(community_plan_xref) < MAX_EXAMPLES:
                    community_plan_xref.append(f"{rec['src']} -xref-> {rec.get('dst')}")
    p18_details = (
        ([f"{n_plan_xref} base-graph xref rows name a plan, e.g. {plan_xref}"]
         if n_plan_xref else [])
        + ([f"{n_community_plan_xref} community xref rows "
            f"({COMMUNITY_EDGES.name}) name a plan, e.g. {community_plan_xref}"]
           if n_community_plan_xref else []))
    if XREF_INDEX.exists():
        try:
            indexed = plan_ids_in_xref_index(XREF_INDEX, plan_ids)
        except (OSError, ValueError) as exc:
            indexed = []
            p18_details.append(f"NOTE: the {XREF_INDEX.name} on disk is unreadable "
                               f"({exc}); not checked")
        if indexed:
            p18_details.append(
                f"NOTE: the {XREF_INDEX.name} on disk names {len(indexed)} plan ids, "
                f"e.g. {indexed[:MAX_EXAMPLES]}; the nightly runs brain/build_shards.py "
                f"after this gate, so it may be the previous build's (rebuild it)")
    checks.append((
        "P18", "no xref names a plan: no base-graph or community xref row has a plan "
               "endpoint (type plan, tauceti:*, cell:tauceti:*, path:Plans*) or a "
               "plan's provenance, "
               "so xref_index.json can name none",
        not n_plan_xref and not n_community_plan_xref, p18_details,
    ))

    # ---- report ---------------------------------------------------------------
    print(f"BRAIN acceptance — {n_nodes:,} nodes, {n_edges:,} edges "
          f"({len(valid_sources)} registry source keys)\n")
    return report(checks)


def report(checks: list) -> int:
    """Print each (id, description, ok, details) check and the summary; the exit code: 0
    only when every check that ran passed (a skip is neither)."""
    n_pass = n_hard = n_pending = n_skip = 0
    for cid, desc, ok, details in checks:
        if ok == "skip":
            tag, n_skip = "SKIP", n_skip + 1
        elif ok:
            tag, n_pass = "PASS", n_pass + 1
        elif cid in PENDING_DISCOVERY:
            tag, n_pending = "FAIL PENDING DISCOVERY", n_pending + 1
        else:
            tag, n_hard = "FAIL", n_hard + 1
        print(f"[{tag}] {cid}  {desc}")
        for d in details:
            print(f"        - {d}")

    print(f"\n{n_pass}/{len(checks) - n_skip} passed"
          f" ({n_hard} hard failures, {n_pending} pending-discovery, "
          f"{n_skip} skipped)")
    if n_hard == 0 and n_pending:
        print("pending-discovery checks land with the discovery fold-in; "
              "exit stays 1 until they pass.")
    return 0 if n_pass == len(checks) - n_skip else 1


if __name__ == "__main__":
    sys.exit(main())
