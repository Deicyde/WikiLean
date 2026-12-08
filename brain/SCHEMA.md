# BRAIN schema — cells of organs, joined by synapses

> **v3 (2026-07-17) supersedes the node model below.** The graph's node is now the
> **cell** (atom); the former node types (concept / decl / ext / literature) are
> **organs** inside cells and are no longer rendered as nodes. Containers become
> **supercells**. Ontology edges between cells aggregate into **synapses**. The
> v1/v2 sections below remain the contract for the *organ layer* and the ingest
> pipeline that feeds it — cells are DERIVED from them. Design: `docs/BRAIN-V3.md`.

## v3 — the cell model (normative)

**Organ** — a particle; never a node. Kinds + id forms: `decl:<Lib>:<FQ name>`,
`Q<digits>` (concept), `xref:<db>:<value>` (page), the WikiLean slug (article),
`lit:<arxiv>#<ref>` (statement). Organs MAY repeat within a cell (the `Module`
cell holds Q18848 *and* Q125977).

**Cell** — the atom, and the node of the v3 graph.
`brain/data/cells.jsonl`:
```json
{"id": "cell:Q18848", "anchor": "Q18848", "label": "Module (mathematics)",
 "organs": [{"kind": "concept", "id": "Q18848", "bond": "exact", "prov": 3},
            {"kind": "concept", "id": "Q125977", "bond": "generalization"},
            {"kind": "decl", "id": "decl:Mathlib:Module", "bond": "exact"},
            {"kind": "page", "id": "xref:nlab:module", "bond": "xref"}],
 "supercells": ["path:Mathlib/Algebra/Module/Defs"], "f": 40409, "xy": [412.5, 88.1]}
```
`id` = `cell:<anchor>`. The anchor NAMES the atom, so it is **the `exact` concept**
(lowest QID among them), falling back to lowest QID, then the primary decl. A plain
"lowest QID" rule is WRONG and was measured wrong: it names the Euclidean-space atom
"plane" (Q17285 < Q17295) and the polygon atom "Quadrilateral", because a
rule-2-absorbed organ often carries a lower QID than the exact match (27 cells).

`supercells` = the cell's decl organs' **immediate** containers; ancestors follow
from the container tree, so the bubble view nests exactly as it does today. >1 entry
means a cell spanning modules — it renders inside each. `prov` indexes `_meta.prov`.
`xy` is the BUILD-TIME layout (the client never simulates).

**Supercell** — a module/folder (`path:…`), carrying its own organs: `field`
concepts (Q82571 "Linear algebra" → `path:Mathlib/LinearAlgebra`) and area pages
(DLMF §1.9 → `path:Mathlib/Analysis/Complex`). Cells render inside them.

**Synapse** — ONE aggregated edge per cell pair. `brain/data/synapses.jsonl`:
```json
{"src": "cell:Q18848", "dst": "cell:Q11348", "weight": 37,
 "kinds": {"depends": 31, "links": 4, "relates": 2},
 "traces": [{"kind": "depends", "src": "decl:Mathlib:Module", "dst": "decl:Mathlib:Ring",
             "evidence": {...}, "prov": 0}]}
```
Every constituent bond is retained in `brain/data/synapses.jsonl` (`TRACE_CAP` = 64
is a safety valve that has never fired — the largest synapse carries fewer). The
SHARD then applies two FIXED caps, both declared in `manifest._meta.caps`:
`traces_per_synapse` = 6 and `synapses_per_cell` = 200. Neither is a byte budget.

Nothing is capped by magnitude alone. Both are selected **round-robin by kind, rarest
first**, so every bond kind a synapse (or a cell) actually has is represented before
the cap is spent on more of the commonest — sorting by weight and cutting at N buries
exactly the rare cross-database bond the evidence UI exists to show, because rare
kinds are weight-1 *by nature*. Whatever a cap drops is COUNTED, never silent:
`truncated` (a count), and `tt` (the true trace total) when traces were trimmed.
**`brain/query.py --full` is the only surface serving the untruncated set.**

Supercell synapses ship traceless in `supercells.json` (it is fetched eagerly;
carrying them would treble it) — declared in that file's `_meta.traces`. Their
evidence ships instead in the **trace sidecar**: `cells/traces/<key>.json` lazy
bucket files covering EVERY supercell-involving synapse (cell↔path and
path↔path; 11,325 rows on 2026-08-01), emitted by the same `build_cell_shards.py`
run. The sidecar's `_meta` is the manifest's `traces` section — `{caps:
{traces_per_synapse: 24, synapses_trimmed}, rows, dir, key, lookup, scheme,
files}` (+ its own `prov` table ONLY if `synapses.jsonl`'s ever diverges from
the manifest's; today they are identical, so trace `prov` indexes resolve
against the manifest-level table the drawer already uses). Bucketing is the cell
shards' longest-prefix scheme applied to the pair key `"<src>|<dst>"` (stored
order; `src < dst` lexicographically on every row — builder warns and S7 goes
red otherwise — so a client derives it as `min|max`): normalize like a cell id,
fetch `traces/<longest key in traces.files that prefixes it>.json`, read
`bucket[pair]` → `{tt, traces}`. Traces keep their own `src`/`dst`/`kind`/
`evidence`/`prov`, selected round-robin by kind rarest first, witnesses to their
first pair; per-row `tt` is the synapse's TRUE bond total, so the cap is
counted, never silent (cap 24 trims nothing on live data — max observed 19).
`supercells.json` itself does not grow.
`/api/brain/neighborhood` hydrates ~67% of them from the partner cell's mirror row (a
synapse ships on BOTH endpoints); the rest return `traces_unavailable` with a reason.
It does NOT serve them unconditionally.

`src`/`dst` are ordered lexicographically, not directionally: a synapse is an
UNDIRECTED aggregate of bonds that may run either way (A depends on B while B links
A). Direction lives on each trace, which keeps its own `src`/`dst`.

Supercells and their organs ship in `cells.jsonl`'s `_meta.supercell_organs`
(`{path: [organ, ...]}`) — the cell rows carry only the `supercells` back-reference.

### The merge function — a FUNCTION, never a transitive closure

Precisely: **rule 1 is an equivalence relation and is transitive ON PURPOSE**;
**rules 2–5 cannot chain, and that is where the blob came from.** `exact` asserts
*identity*, and identity must be transitive — it is exactly what puts `riemannZeta`
AND `completedRiemannZeta` in one atom (C7), and Q18848+Q125977 on one decl (C1).
The cost is that a single over-broad `exact` grade welds everything it names: the
survey concept "Bijection, injection and surjection" `exact`-claims
`Function.{Bijective,Injective,Surjective}`, so Bijection and Surjective function
share an atom though no edge joins them. That is a **bad grade, not a bad rule**
(see the tagger-signal section below) — `cell_review.jsonl` flags it as
`rule1-exact-weld` (5 cells today). What is structurally forbidden is chaining
through rules 2–5, which is what produced the measured 28-organ Module↔EuclideanSpace
↔plane cell and the 212-organ DLMF blob.

1. `formalizes` `match_kind == exact` **fuses both ways** (concept↔decl).
2. `generalization`/`special_case` attach a concept that has **no `exact` decl of
   its own** to its **single best** target (rank: confidence, then generalization
   before special_case, then id). One target ⇒ cannot bridge two cells.
3. `invocation`/`related` NEVER merge — they are synapses.
4. **No organ ever bridges.** Claimed by exactly one cell ⇒ organ. Claimed by >1
   ⇒ it is evidence the claimants are *related*, not that either owns it: a page
   becomes a **supercell** organ (the common module ancestor) plus a weak synapse
   between claimants; a shared arXiv statement becomes a synapse alone. Applies to
   pages AND statements — TheoremGraph matches 219 statements to decls in different
   cells, and attaching those would put one organ in two cells, breaking C4.
5. concept→container `formalizes` (`match_kind` such as `field`, `scope`,
   `primitive`, `namespace`, or `survey`) ⇒ supercell organ, **never a cell** —
   not even a lone-particle one, so "Linear algebra" resolves to
   `path:Mathlib/LinearAlgebra`, while broad infrastructure concepts such as
   "Function" resolve to their namespace supercell instead of a stray frontier atom.
   It still keeps its bonds: they hang off that supercell, so **a synapse endpoint
   may be a cell OR a supercell** (supercell-level concepts are hubs — dropping
   their bonds cost 10,801 synapses).

A transitive closure over rules 2–5 is FORBIDDEN: measured, it fuses
Module↔EuclideanSpace↔plane (28 organs) and, via coarse DLMF pages, produces a
212-organ blob. The function above yields **8,914 cells, largest 17** — no blob.

### A ballooning cell is a TAGGER signal, not a merge-rule failure

Rule 2 is deliberately kept wide ({exact, generalization, special_case}) — *Jack,
2026-07-17: "If it causes a cell to balloon to a massive size, that probably means
that the AI taggers are doing a bad job (e.g. tagging something as special_case
when it is actually a related / invocation)."* So the rule does not narrow to dodge
bad data; instead cell size is EMITTED as a diagnostic. `brain/data/cell_review.jsonl`
ranks cells by how many home-less concepts they absorbed and names the exact claim
to re-grade, shaped to drop into `catalog/data/grounding_overrides.jsonl`.

It works: the emitted worklist stays small and targets the bad grades —
`Real.binEntropy` (the binary entropy *function*) absorbing "Information",
"Information theory" AND "Entropy"; `Module.Dual` absorbing "Duality (mathematics)".
Fix the grade, not the rule.

Two flavours, because there are two ways a grade goes wrong:
- `rule2-absorption` — one decl absorbs ≥2 home-less concepts.
- `rule1-exact-weld` — ≥2 concepts `exact`-claim ≥2 decls, welding them into one
  atom (rule 1 is transitive by design, above). Scoping the worklist to rule 2 left
  this — the only chaining that actually occurs — invisible.

The `cell_review.jsonl` metadata reports both per-rule counts so readers do not have
to infer the worklist shape from row bodies.

### Strong-bond sources (organ attach)

`@[wikidata]`/`@[stacks]`/`@[kerodon]` attributes · the **tag queue**
(`/api/queue`) — the same claim as `@[wikidata]` but AI-generated: status
`rejected` ⇒ NO bond, and provenance MUST distinguish merged-into-Mathlib from
AI-queued · the WikiLean article about the object · TheoremGraph `matches` ·
single-claimant Wikidata `xref` pages.

### Weak bonds (synapses)

`depends` · `mentions` · `links` · `relates` · `cites` · TheoremGraph informal
dependency · multi-claimant page sharing.

### Plan cells (Tau Ceti roadmaps)

A plan is what a library PLANS to formalize, never what it contains, so no merge rule
touches it (`plan_cells`, brain/build_cells.py). Built only when plan nodes exist
(the "Plans layer" below); without them every output is byte for byte what it was.

- **One cell per roadmap**, `cell:<roadmap id>`. Its organs, all of kind `plan`: the
  roadmap node (the anchor, bond `exact`) and then its layers in roadmap order (bond
  `layer`). A nested roadmap is a cell of its own, and its anchor organ carries
  `parent`, the enclosing roadmap's id.
- **Placement.** The cell's supercell is its nearest `path:` ancestor, the
  `path:Plans/TauCeti/<topic>` container (supercell ids stay `path:` ids). A plan cell
  is never homeless: the frontier partition leaves it out, and its synapses enter no
  frontier input (the FRONTIER layer below).
- **The card rides on the organ**, in `cells.jsonl` itself: `plan_kind`, `key`,
  `state`, `ordinal`, `origin`, `topic`, `source`, `status_source`, `planned_names`,
  `unqualified_names`, `arxiv_ids`, `stacks_tags`, as the plan node gives them
  (`PLAN_ORGAN_FIELDS`), so the shards and their verifier pass it through unchanged. A
  layer id resolves to its roadmap's cell through `aliases.json`, and layer titles are
  search aliases, at most 16 a cell (`AKA_CAP`, `build_cell_shards.py`): a longer roadmap
  drops the rest, counted in `caps.aka_labels_dropped`, and search finds a dropped title
  nowhere (102 layer titles on 12 roadmaps in Tau Ceti export `42c2a7d1…`, which has
  465 roadmaps). The layer's own id still resolves.
- **Bonds are synapses of their own kinds**, so a plan never passes for a formalization
  claim: `plan-depends` (one roadmap depends on another: a README line naming it,
  verified at the pin; never the kernel-extracted `depends`), `plan-mentions` (a Lean
  name the roadmap uses), `plan-xref` (a Stacks tag it cites: the base graph's `cites`
  edge to the page, never an `xref`) and `plan-cites` (an arXiv paper it cites). A plan
  citing a page never claims it (rule 4 is the libraries'): it
  bonds to the cell that owns it, or for an area page to the area that holds it, and
  counts as `unowned_plan-xref` when none does. A cited paper owns no atom in v3, so most `cites` count as
  `unowned_plan-cites`; the card lists every cited arXiv id and Stacks tag instead,
  held ones included. Their provenance class is human: a line the roadmap states.
- **Facets.** The cell's `f` is bit 16 alone. Its nodes' one other bit is a base-graph
  fact about edges (7, from a `cites` of a Stacks tag or an arXiv paper); on a cell, bit 7
  would claim a literature organ the plan cell does not hold. No formalization bit
  either: a layer's `state` is the roadmap's own claim.
- **Search.** A plan cell never answers an exact name (it resolves by its own ids
  through `aliases.json`) and ranks after every atom and every supercell in a search:
  roadmaps are titled like the topics they plan. The transfer fallback never resolves to
  one, and the bridge ranks it after every library atom (both its search and statement
  passes); when only plans match, both answer the 404, whose suggestions list every plan
  those passes found (none for a q under two UTF-16 units, where suggestions list nothing),
  and the bridge reads no shard to say so. So a plan is the atom a transfer or the bridge
  answers with only when q is one of its own ids (the cell's, the roadmap's, a layer's, a
  `path:Plans` container's). The answer is then that plan alone, with `plan: true`, a note
  saying what a roadmap is, no hits and no `depends`: the bridge reads no library name
  out of the id. A transfer to a `path:Plans` container
  answers `match: "none"`, never `field`. On the page a plan is violet, never the formal
  blue, and `path:Plans` is never a library.
- **The marker.** `plan: true` is on every row object that lists a plan cell or a
  `path:Plans` container, and on every answer about one: search and filter hits,
  suggestions, the bridge's `atoms` and `nearest` and its answer to a plan's own id, both
  transfer directions, a card (`cell`, `unit`) and its `synapses_preview`, a neighborhood
  and its rows, `snippets`, the MCP tools that wrap these, and every `brain/query.py`
  command (a card's and a folder's `syn` rows included). No library row or answer
  carries it (a plan card's `organs_by_kind.plan` counts organs of kind `plan`; it is not
  the marker). A breadcrumb's `{id, label}` entries, a bare id inside an answer
  (`containers`, a folder's `cells` or `children`), a roadmap card's nested `cell` head
  and its organ rows, a trace's endpoints and the community overlay's stored rows
  (`/api/brain/edges`) have none. There a plan is known by its id: `cell:tauceti:…` or
  `path:Plans` and `path:Plans/…` (a breadcrumb is all `path:Plans` containers or none,
  and the answer it sits in carries the marker), and in a trace or a stored community
  row the plan node's own id, `tauceti:…`, since the overlay stores an endpoint without
  its `cell:` envelope (`brain-edits.ts` `normalizeEndpointId`).
- **Bit or id.** A build gives facet bit 16 and the `cell:tauceti:` id to the same cells:
  `test_cell_shards` fails a build where they disagree, and `brain-nightly.sh` then
  publishes nothing, so every case below is about data no release carries. Where a row's
  `f` is at hand, either one makes it a plan, so a row with one and not the other fails
  closed: the Worker's labels and filter rows, every atom it fetches (the bridge's exact
  candidate included, whatever key named it) and its community-edge check;
  `brain/query.py`'s search and `store.py`'s name resolution; the page's `isPlanRow` and
  its plan chrome (`hasPlans`). The id alone is read by a synapse partner and a bare id
  (no `f` is at hand), by `brain/query.py`'s cards and neighborhoods (a card's nested
  `cell` head carries `f`, but they mark by the atom's id), and by the harvest (it has no
  labels, so a stored row naming a plan with the bit and another prefix would graduate;
  the Worker refuses one when it is written). The bit alone is read by the facet filter
  (`f=65536` on the page and `/api/brain/filter`), which selects by facet bits.
- **Order.** A synapse whose partner is a plan cell or a `path:Plans` container, read by
  the partner's id, comes after every library partner, whatever its weight: a card's
  `synapses_preview`, `/api/brain/neighborhood` and its cursor, `brain/query.py`'s cards,
  folders and neighborhoods, and the page's card, folder panel and ego view (which seats
  library partners before its 60-seat cut). Within each group the shard's order (weight,
  then id) holds. On a roadmap's own card every bond is `plan-*`, and its library partners
  still come first. A `plan-mentions` weight counts mentions, so by weight alone a
  roadmap would lead many library cards (752 of 1,910, 39%, in export `42c2a7d1…`).
- **Community edges.** No `xref`, no `matches` (a statement that IS a Lean theorem) and
  no `formalizes` may have a plan (a plan cell, one of its ids, or a `path:Plans`
  container) at either end: the Worker refuses them on both write routes
  (`brain-edits.ts`; the page's form does not offer them on a plan), and
  `harvest_community_edges.py` drops any stored one it knows by id. `relates`, `mentions` and `cites`
  are allowed. `test_acceptance` P18 fails a build whose base-graph or graduated xref
  rows name a plan. It checks xref rows alone because no other graduated row can carry a
  plan into a build output. `build_shards.py` folds only xref rows (into
  `xref_index.json`). The other fold is `bot/brain_queue.py`'s: `build_cells.py` folds
  its tag queue into cells, and its `parse_pair` admits only a QID ↔ `decl:Mathlib:`
  pair, which never names a plan. (The release tools and `authority_contracts.py` read
  the file too, to package and check it.)
- **Layout.** Outside the core sim, as module discs (layout, "Module bubbles").
- A dependency between two layers of one roadmap is a bond inside one cell, so it is
  counted (`intracell_plan-depends`) and shows on no card.

### Layout is BUILD-TIME, and repulsion must be short-range

`brain/layout.py` runs the force sim once at build time and writes `xy`; the client
renders and never simulates. Two properties are load-bearing:

- **Deterministic** (phyllotaxis seeding, no RNG, fixed iterations) — same inputs
  reproduce the same map, so the picture can be *learned*. A map that reshuffles
  every visit cannot be.
- **Short-range repulsion** (`REPULSION_RANGE = 4k`). Textbook Fruchterman-Reingold
  repels every pair at k²/d, which is long-range: a weakly-attached node is pushed out
  until `n·k²/r` balances gravity `g·r`, i.e. `r = √(n·k²/g)`. Under the constants the
  first cut shipped (k=100, g=0.012, n=8,982) that predicts **86,516** — and the run
  put its 488 isolated cells at r≈**84,200** while the 8,494 real cells sat at
  r≈**1,985**. Fit-to-content then zooms out ~42× and the graph renders as a dot inside
  a ring. **That is the reported v2 explorer artefact** ("a ring of nodes that circle
  around the outside, and then a ton of nodes that clump in the middle"); d3-force's
  charge is long-range by default too.

  With the cutoff (and g raised to 0.02, so the formula no longer describes the
  shipped build — there is no halo equilibrium left to predict): max/median radius
  **42× → 3.70×**, p99/median **3.47×**, isolated-cell median radius 84,200 → ~2,400,
  and no two cells share a point (0 exact collisions over 8,914). Regression-tested
  (L1/L2/L3).

Synapse-less cells never enter the sim (they would either halo or pile on the
origin — both read as the clump bug). They are parked deterministically around their
supercell's centre of mass, or in a tidy outer band if they have no supercell.

Repulsion is computed on a grid one cutoff wide (`_repulsion`), so each cell is compared
only with cells in its own and the 8 neighbouring buckets: the same nonzero terms as
comparing every pair, summed in a different order, and linear in the cells while their
density stays bounded.

**Module bubbles.** Density does not stay bounded with all of TauCeti: measured on
2026-11-06 with 152,922 connected cells, attraction to Mathlib hubs piled the cells
together (candidate pairs 28M to 872M over 50 steps). So lone decl cells of libraries
outside `SIMULATED_DECL_LIBS` (Mathlib, Init, Batteries, FormalConjectures) never enter
the sim. The core is laid out exactly as if they did not exist; then each of their
modules (the decl's deepest supercell) becomes a disc of radius k/2·√members, placed as
near as it can get to the core cells its members bond with, with no disc overlapping
another or covering a core cell, and the members spiral inside it (`place_bubbles`).
With all of TauCeti: 13k core cells, 4,116 discs, 300 s for the whole cells stage.
Plan cells are bubble members too, one disc per `path:Plans/TauCeti/<topic>`, anchored
near the cells their plans name, in a second pass after the libraries' discs with every
placed cell fixed: no library cell, core or bubble, moves when plans are added.

### v3 acceptance datapoints (brain/test_cells.py)

C1. `cell:Q18848` contains organs Q18848, Q125977 **and** `decl:Mathlib:Module`
    (Jack's example: Module and Vector space are one atom).
C2. Euclidean space is a **separate** cell from `cell:Q18848` (it has its own
    `exact` decl `EuclideanSpace`) — the anti-chaining guarantee.
C3. No cell exceeds `CELL_MAX_ORGANS` (48) — a blob means the merge rule broke. Plan
    cells are exempt: they are built from a roadmap's own layers, never merged.
C4. Every organ id resolves to exactly one cell via `aliases.json`.
C5. A page claimed by >1 cell is an organ of a supercell, never of a cell.
C6. Every synapse carries ≥1 trace, and no synapse duplicates a cell pair.
C7. Tag-queue organs with status `rejected` are absent; queued (AI) organs are
    provenance-distinguishable from merged `@[wikidata]` ones.
L1. Every cell gets an `xy`.
L2. No halo — guarded at MECHANISM and symptom, because the symptom alone could not
    catch it: L2a probes the force law directly (long-range repulsion AND deleted
    repulsion both fail), L2b settles a DETACHED component and asserts it lands
    nowhere near the predicted halo radius √(n·k²/g). A max/median ratio is NOT a
    sufficient guard — long-range repulsion inflates the core too, so the ratio only
    reaches ~3.1× and slips under any stable threshold. Mutation-proven: restoring
    the bug turns the suite RED while the old ratio checks stay green.
L3. The layout is deterministic across rebuilds.
L4. Grid repulsion matches the all-pairs terms (cutoff-exact pairs, one ulp either side,
    coincident points, one bucket); L5: byte-identical across runs and pass sizes.
B1. With bubbles, the core's positions are byte-identical to laying out the core alone.
B2. Simulated libraries, and decl cells that hold more than their decl, stay in the sim.
B3. One disc per module, radius k/2·√members; no two discs overlap; no disc enters the
    core radius or covers a core cell. B4: every member lies inside its disc.
B5. Byte-identical across runs. B6: the exact no-overlap pass alone, from stacked and
    crowded starts.

Status: green (`python3 brain/test_cells.py`; the nightly aborts on red).

### The FRONTIER layer — a partition of the homeless cells (brain/build_frontier.py)

A cell with no decl organ has no module to nest in; the bubble view used to pool
all of them (1,612 of 20,880 on 2026-08-01) into one grey "no formal home" bucket.
The frontier layer partitions them into named AREAS — `brain/data/frontier.jsonl`.
Broad concepts whose formal content lives at module/folder altitude should enter as
concept→container links and become supercell organs first; they are then not
homeless cells and do not pollute the frontier queue:

```json
{"_meta": {"generated_at": "<the cell build's stamp>", "method": "...",
           "counts": {"homeless": 1614, "assigned": 1299, "unsorted": 315},
           "proximity": {"method": "score = direct + bridge/4 …",
                         "lambda": 0.25,
                         "counts": {"direct": 852, "bridged": 451, "zero": 311}}}}
{"id": "frontier:Analysis", "label": "Analysis frontier", "cells": ["cell:Q…"],
 "n": 509,
 "prox": {"db": [3], "dw": [7], "ib": [2], "iw": [4], "s": [8.0], "r": [0.2081]},
 "near": "path:Mathlib/Analysis", "mean_stateability": 0.3856,
 "top": [{"cell": "cell:Q903783", "label": "Naive set theory", "score": 3436}]}
```

`<Area>` matches `^[A-Za-z][A-Za-z0-9_]{0,63}$`. **The partition IS the contract**:
every homeless cell appears in EXACTLY ONE area — no drops, no dupes — and the
counts must reconcile (asserted in the builder AND in `brain/test_frontier.py`).

Assignment is deterministic, seedless, no LLM — four tiers, each logging what
falls through and why:

1. **Synapse vote.** Neighbors WITH decl organs vote for their owning library
   area — the top-level dir of their supercells (`Mathlib/<Dir>` → `<Dir>`,
   `<Lib>/<Dir>` → `<Lib>_<Dir>`, bare `<Lib>` → `<Lib>`, so TauCeti areas read
   `TauCeti_<Dir>`). Vote weight = per-kind trace count with `depends`/
   `invocation` ×3, everything else ×1; a neighbor spanning several areas splits
   its vote equally; winner by (-score, name) so ties break lexicographically.
2. **MSC.** No formalized neighbors → the cell's MSC top-level class (an
   `xref:msc:*` organ or a concept-organ xref edge) → `frontier:DeepFrontier_
   <MSCName>` (lowest class code wins; name table in the builder).
3. **Relates propagation.** ONE round over `relates`-kind synapses to homeless
   cells already assigned by tiers 1–2 (majority by relates count) — never
   iterated, so distant noise cannot cascade.
4. **`frontier:Unsorted`** — the honest remainder (mostly synapse-less cells).

`near` = the area's formal home (`path:<Lib>[/<Dir>]`, null for DeepFrontier/
Unsorted). `mean_stateability` is derived directly from the current bound
`cells.jsonl` + `synapses.jsonl`: for each ring-1 member (no decl organ, at
least one external page organ) with at least one unique cell↔cell neighbor,
`all_frac` is the share of those neighbors with a decl organ (rounded to four
places), and the area value is the four-place mean of its available member
fractions. It is null when no member qualifies. `manage/data/halo.json` remains
an operational worklist/report but is not an authoritative reducer input.
Stateability survived the 2026-08-04 shell destruction because the areas view
tints each frontier bubble by it (`site/build_brain_page.py`); it is orthogonal
to the destroyed hop tiering. `top` = the area's ≤12 most-connected cells
(score = total effective synapse weight, same ×3/×1 multipliers).

A synapse with a plan cell at either end ("Plan cells") enters none of these inputs: not
the vote, the relates round, `mean_stateability`, `top`, the proximity scores or the
frontier graph. A roadmap is neither formalized nor homeless, so its bond says nothing
about a homeless cell's formal proximity, and a build with plans gives every library
cell the frontier it gives without them.

**Formal proximity** (PROXIMITY CONTRACT — the granular replacement for the
halo hop shells, which were DESTROYED 2026-08-04 on Jack's call: hop counts
made "1 jump over 200 bonds" and "1 jump over one thread" the same tier; no
`shells`, no `shell_counts`, no d=1/2/3/disc anywhere). Every frontier cell
gets a deterministic, bond-weighted score over **RAW synapse weights** (trace
counts — deliberately NOT the vote's ×3 multipliers: the score measures
evidence mass, not vote strength):

```
direct(c) = Σ RAW weight of c's synapses into formalized (≥1 decl organ) cells
bridge(c) = Σ over frontier neighbors u of min(w(c,u), direct(u))
score(c)  = direct(c) + bridge(c) / 4
```

One damped second-order term, λ = 1/4 — exact in binary floats, so builder,
tests and client can demand bit-for-bit equality. `min()` is the bottleneck
rule: a bridge through u is worth no more than the bond to u AND no more than
u's own direct evidence, so one near-isolated intermediary can never stand in
for hundreds of direct bonds (the exact failure of hop tiering). MONOTONE:
more direct bonded weight ⇒ strictly higher score (the bridge term never
depends on the cell's own direct weight). Tooltip sentence: *"score = trace
weight of its bonds straight into formalized cells, plus ¼ of what its
frontier neighbors can bridge (each bridge capped by both the bond and the
neighbor's own direct weight)."*

Each area row's `prox` = six arrays PARALLEL to its sorted `cells` (every
member scored exactly once — no holes, no drops): `db` = # formalized
neighbor cells; `dw` = direct(c); `ib` = # frontier neighbors with
direct(u)>0; `iw` = bridge(c) (all ints ≥ 0); `s` = score (exact ¼-float);
`r` = radius percentile of s over ALL 1,612 frontier cells — `(#cells with
strictly higher s + #equal/2) / N`, rounded 4dp, ties share r, 0 ≈ most
proximal. `r` is RANK-based per the robust-fit rule (a 900-weight hub cannot
stretch the mapping) and computed at build time — the client never re-fits;
for library subsets it re-ranks with the same one-line formula.
`_meta.proximity` = `{method, lambda, counts: {direct, bridged, zero}}`
(2026-08-26 ground truth: direct 852, bridged 451, zero 311 — pinned in
`test_frontier.py` `PROX_PIN`; re-measure on legitimate data drift; the
builder never hardcodes these, only the test pins them). Zero-scored cells
(no formal evidence within two hops) are counted LOUDLY by the builder — on
2026-08-01 data: 35 still carry synapses, 268 are fully synapse-less.
`brain/data/frontier_review.jsonl` is a NON-GATING worklist for homeless cells
that look broad or wrong-altitude and may need `container_links.jsonl` review;
it never filters `frontier.jsonl`.

**Queue suitability** (SUITABILITY CONTRACT) is separate from both structural
Frontier membership and formal proximity. Every area row carries two arrays
parallel to its sorted `cells`:

```json
"suitability": {
  "candidate": [true, false],
  "reason": [null, "existing_formal_coverage"]
}
```

A candidate is a bounded formalization gap according to the current Brain data.
A deprioritized cell remains in the same area, searchable and selectable, but
sorts below candidates because it already has partial/formal coverage, has broad
or ambiguous scope, is elementary, is not itself a formal target, lacks a concept
organ, or needs review as an extreme graph hub. The closed reason vocabulary is
`existing_formal_coverage`, `not_formalization_target`, `broad_scope`,
`ambiguous_scope`, `too_elementary`, `review_needed`, and `no_concept_target`.

The deterministic policy lives in `brain/frontier_suitability.py`. It treats the
CURRENT node `display.status` as authoritative, uses identity-bearing `unit.decls`
only when status is absent, and reads `altitude_evidence.p31`; the legacy binary
`catalog/data/concept_layer.jsonl` status is not authoritative.
Reviewed exceptions live in `brain/data/frontier_suitability_overrides.jsonl`,
keyed by QID with a required rationale. For a multi-concept cell, one viable
concept keeps the cell actionable. `_meta.suitability.counts` reconciles every
candidate and every demotion reason.

Suitability NEVER changes the complete homeless-cell partition, area assignment,
`prox`, radius, `frontier_graph.json`, polar-map geometry, or library-subset
re-scoring. The queue sorts by suitability first and the selected criterion
second, so a library toggle may reorder candidates by proximity but cannot alter
their suitability tier.

**Frontier graph** (FRONTIER GRAPH contract — the CLIENT-side re-scoring
input for the Libraries toggle): `build_frontier.py` also emits
`brain/data/frontier_graph.json`, and `build_cell_shards.py` ships it
byte-copied VERBATIM as `site/assets/brain/cells/frontier_graph.json`
(lazily fetched once; ~152 KB on 2026-08-01 data):

```json
{"_meta": {"generated_at": "<the cell build's stamp>", "method": "…",
           "counts": {"cells": 1614, "formal": 852, "edges": 7324,
                      "libs": {"Mathlib": 672, "Init": 322, "…": 1}}},
 "cells":  ["cell:Q1000660", "…"],
 "formal": {"cell:Q1008566": {"Init": 2, "Init|Mathlib": 5, "Mathlib": 41}},
 "edges":  [[0, 17, 1], [0, 23, 4]]}
```

`cells` = every frontier (homeless) cell id, sorted — exactly the partition's
universe. `formal` = one row per frontier cell with ≥1 formalized (decl-organ)
neighbor: `{root set → summed RAW synapse weight}`, keyed by the neighbor's
EXACT owning-root set, `"|"`-joined sorted (`"Mathlib"`, `"Init|Mathlib"`) —
exact-set keys mean a library-subset restriction NEVER double-counts a
multi-root neighbor (566 such rows on live data; a neighbor counts iff its
root set intersects the enabled set). A neighbor's roots = the first path
component of its supercells; a supercell-less decl cell (Mathlib-archive
names like `Theorems100.*` — 3 cells / 50 rows on live data) falls back to
its decl organ ids' `<Lib>` segment, so attribution is TOTAL (asserted red in
the builder otherwise — parity needs it). `edges` = every frontier↔frontier
synapse as `[i, j, w]` triples into `cells` (i < j, sorted, deduped, w = RAW
weight). The client re-scores from an enabled-library set L:

```
direct_L(c) = Σ formal[c][K] over key-sets K with K ∩ L ≠ ∅
score_L(c)  = direct_L(c) + Σ over edges (c,u,w) of min(w, direct_L(u)) / 4
```

**PARITY LAW: with ALL libraries enabled score_L equals the shipped `s`
EXACTLY (exact float equality — quarter-precision is lossless)** — asserted
in the builder before the file can ship, spec-re-proved per cell in
`test_frontier.py` (F10, including under proper library subsets against an
independent raw-synapse restriction), and transferred to the shipped copy by
`test_cell_shards.py` (S8: byte-identical to the proved file). Deterministic
bytes (sorted keys/lists, input-pinned stamp; F6 pins a rebuild
byte-identical). `libs` in `_meta.counts` = frontier cells adjacent to each
root, each cell once per root (builder-side accounting; the Libraries UI's
badge numbers are the tree's per-root TOTAL cell counts, not these); cells
with no formalized neighbor simply have no `formal` row — the count
difference is logged by the builder, never silent.

**Shard emission** (`build_cell_shards.py`): each area becomes a PARENTLESS
`supercells.json` row `{label, frontier: true, cells, fa?, near?,
stateability?, top?, prox?, suitability?}` — both parallel-array objects pass
through from frontier.jsonl VERBATIM (asserted in `test_cell_shards.py` S5), so
the UI renders the exact scores and assessments the frontier tests proved (`fa`
is emitted only when the member-OR is nonzero; `_meta` also carries
`frontier_*` count keys and frontier.jsonl's `phases`/`inputs`
diagnostics) — so it joins `roots`, renders beside the library roots, and
drains the client's DERIVED "no formal home" bucket (unplaced = labels minus
the union of every row's `cells`) down to the few decl-carrying cells whose
decls have no `contains` parent (5 Mathlib-Archive names today).
`manifest.roots` lists the areas with `frontier: true` so library metadata
never blurs with frontier rows. Stale frontier rows are validated against the
CURRENT cell set: vanished or newly-formalized cells are dropped LOUDLY
(counted in `supercells.json` `_meta.counts.frontier_*`), their `prox` and
`suitability` arrays re-aligned by index to the kept cells (misaligned arrays
NEVER ship — metadata on the wrong cell is worse than none; malformed sets are dropped loudly),
and unclaimed homeless cells are reported — a cap or filter is never silent.
Frontier ids live only in the tree: they never enter the cell shards,
aliases.json or explorer.json, and `path:`/organ-id resolution is untouched.
`frontier_graph.json` ships beside the shard files VERBATIM (byte copy —
never re-serialized), stale-checked against the current homeless set (loud
warning + S8 red on drift; fail-soft-but-loud when the source is absent).

Acceptance: **F1–F10 in `brain/test_frontier.py`** — the partition + count
reconciliation, contract regex, a spec-re-derived vote on pinned + sampled
cells, Unsorted share ceiling, byte-identical determinism (frontier.jsonl AND
frontier_graph.json), current-cell/synapse stateability recomputation, the
shard-side drain, the
formal proximity (F9: six parallel arrays re-derived per cell from the spec —
exact equality on db/dw/ib/iw/s/r — no-NaN/no-negative, the pinned
direct/bridged/zero counts, full-pairwise MONOTONICITY on the real data, and
the JACK REGRESSION: hundreds-of-direct-bonds ≥ 100× one-weak-bond >
one-bridge-through-a-near-isolated-intermediary, with radii ordered the same
way), and the frontier graph (F10: cells == the partition universe, `formal`
re-derived from the spec with canonical exact-root-set keys and positive int
weights, edges == every frontier↔frontier synapse as in-range/sorted/deduped
weighted triples, and the PARITY LAW proved by a client re-score written from
the contract over the emitted bytes — all libraries AND proper subsets); the
shard-side prox pass-through is asserted in `test_cell_shards.py` (S5) and
the graph's verbatim ship in S8. The nightly runs `build_frontier` between
`test_cells` and `build_cell_shards`, and `test_frontier` after
`test_cell_shards`; any RED aborts the publish.

### v3 shard acceptance (brain/test_cell_shards.py) — the artifact the client reads

`site/assets/brain/cells/` is built by `brain/build_cell_shards.py` and can drift from
the atom layer independently (it trims, embeds and re-indexes), so S1–S8 check the
shipped bytes. S1 and S6 SAMPLE (a stratified sample of cells / the first shards),
not the full set — they are a smoke gate, not a proof: S1 the manifest's own
documented lookup rule resolves every sampled cell and
keys are prefix-free · S2 `aliases.json` is a function and resolves the v2 entry
points (`Q125977`→the Module atom, `Q82571`→its folder) · S3 a cell entry is
SELF-CONTAINED (one fetch = the whole card: Lean code, Wikidata description, DB
snippets, breadcrumb, synapse traces) · S4 every explorer edge indexes a shipped node,
nothing is truncated, and omitted supercell edges reconcile · S5 `supercells.json` is
a consistent tree whose leaves are cells, and its frontier rows' `prox` matches
frontier.jsonl per cell · S6 no licensed snippet ships without its
licence · S7 the trace sidecar: `manifest.traces` declares caps/files/rows, sidecar
rows equal the explorer's declared supercell split (set math, zero missing against
every `syn` row `supercells.json` ships), every pair key is `src<dst` and the
documented lookup lands it in its own prefix-free under-budget bucket, every entry
is `{tt, traces}` with `tt` ≥ shipped traces and resolvable `prov` indexes, and
`supercells.json` stays traceless · S8 `frontier_graph.json` ships VERBATIM
(byte-identical to `brain/data/frontier_graph.json`, so F10's parity-law proof
transfers to the shipped copy), is self-consistent (counts == arrays, edges
are `[i, j, w]` triples into `cells` with i<j and positive int weights, formal
keys are frontier cells), and its cell universe == the tree's frontier rows'
cells (the dots the proximity view draws). A
final determinism gate (when `brain/data/` is
present) rebuilds the shards and requires `manifest.json` +
`frontier_graph.json` + the sidecar to
reproduce byte-identically. Status: **56/56 green**.

---

# (v1/v2) organ-layer schema — one graph, seven node types, two edge families

> The canonical data contract for the WikiLean Math Brain. Everything in `brain/data/` is
> built to this spec. It instantiates the granularity model + anti-slop doctrine of
> `docs/research/mathdb-unification-research.json` (`synthesis.granularity_model`,
> `synthesis.join_fabric`, `synthesis.anti_slop_doctrine`) and the roadmap of
> `docs/BRAIN.md`. Where this doc contradicts those, this doc wins — it is the buildable
> subset.

## Local persistence projection

The JSON object schemas in this document remain authoritative. The committed
`nodes.jsonl`, `edges.jsonl`, and small derived JSONL artifacts are the reviewable
interchange and recovery representation. `brain/data/brain.sqlite3` is a generated,
gitignored local projection built with `python3 brain/build_snapshot.py`; it is not
an editable source of truth, a Cloudflare asset, or the D1 community overlay.

SQLite stores stable identity/traversal columns plus each complete canonical JSON
payload. Its `nodes`, `edges`, `cells`, `organ_owners`, and `synapses` tables index
ID, type/kind, endpoints, ownership, and stable JSONL ordinals. Evidence,
provenance, unit cards, facets, and traces remain in payload JSON so an evidence
schema change does not silently reinterpret the graph. Incoming and outgoing edge
and synapse indexes make degree-local queries proportional to the neighborhood
rather than the full corpus.

SQLite schema v2 has application ID `0x574c424e` (`WLBN`). Its `base_snapshot_id`
identifies only the organ graph (`nodes` plus both edge streams), while
`projection_id` identifies every logical artifact present, including cells and
synapses; the legacy `snapshot_id` column is a checked alias of
`base_snapshot_id`.
Every artifact records its `_meta`, row count, canonical `logical_digest`, exact-file
`raw_digest`, source-presence bit, and generation. The legacy `digest` and
`source_digest` columns are checked aliases of the logical and raw digests during the
v1-to-v2 transition. Logical digests and the projection identity are independent of
SQLite page layout and JSONL whitespace; raw digests enforce freshness against the
adjacent interchange files.

The database carries a schema version and `building|complete` state, is constructed
at a temporary path under one transaction, persists `ANALYZE` statistics, passes
SQLite integrity checks, and is published by atomic rename followed by an `fsync`
of the parent directory. The streaming builder opens all JSONL inputs before inspection,
imports through those pinned handles, and rejects replacement or in-place mutation
before publication. Base JSONL publication uses rollback copies for ordinary errors;
a hard interruption between its separate renames is rejected through
generation/snapshot-ID mismatch. Readers open SQLite read-only and accept it only
when every adjacent JSONL presence bit and raw hash match; `auto` then falls back to
a mutually consistent JSONL generation on absence or staleness, while explicit
`sqlite` fails loudly. This freshness rule is load-bearing because ignored files
survive branch switches. Bidirectional endpoint queries use an indexed `UNION ALL`
over the source and destination indexes, exclude the incoming copy of self-loops,
and restore JSONL stream/ordinal order.

The production Worker, REST API, MCP tools, and browser continue reading derived
static cell shards. D1 continues to hold the mutable community graph overlay only.

## Design laws (non-negotiable)

1. **The formal graph is ground truth; the informal graph is a legible index over it;
   the two join only through verified edges.** A node earns its place by resolving
   through an existence oracle or a judged match — never by name similarity alone.
2. **Every edge carries `{kind, provenance, confidence, evidence}` and a version pin.**
   No bare adjacency. An agent (or human) must always be able to ask "why does the
   BRAIN believe this?" and get a machine-checkable answer.
3. **Locality is the rendering unit.** No artifact ever requires a client (human or AI)
   to load the whole graph. Every query is "one node + its neighborhood at grain g".
4. **Multi-to-multi everywhere.** `formalizes` edges are many-to-many by construction
   (`Module` ↔ {Q18848, Q125977}; `Affine.Simplex.insphere` ↔ {Q354337, Q683362}).
   `primary_decl` is a display hint, never identity.
5. **Altitude is an overlay, not a field.** We store the *evidence* (P31 classes,
   match_kind spread, module span, MSC/OpenAlex placement) and the renderer/agent picks
   the altitude at zoom time. Low-confidence placements route to propose-then-approve;
   they are never silently committed.
6. **Tombstone, never delete; persist durable keys only.** No TheoremGraph UUIDs or
   LeanExplore int ids as identity — those are session keys kept inside evidence
   payloads. Durable keys: QID, (library, FQ decl name), arXiv id + ref label,
   LMFDB/OEIS labels, file paths @ pin.

## Node types and stable IDs

Every node has a globally unique string id with a type prefix. IDs are addressable in
the UI (`/brain#<id>`), the API (`/api/brain/cell?key=<id>`), and by agents.

| type | id form | example | identity source |
|---|---|---|---|
| concept | `Q<digits>` | `Q181296` | Wikidata QID (the ONLY dedup layer) |
| container | `path:<Library>[/<Dir>...]` | `path:Mathlib/CategoryTheory` | file-tree path @ snapshot pin |
| decl | `decl:<Library>:<FQ name>` | `decl:Mathlib:CommGroup` | doc-gen4 / TheoremGraph decl name; commit pin in payload |
| literature | `lit:<arxiv_id>#<ref>` (statement) · `lit:<arxiv_id>` (paper) | `lit:1707.04448#thm1.2`, `lit:1707.04448` | arXiv id + printed label; TheoremGraph UUID kept as session key in payload. The paper node `contains` its statement nodes (derived from the id prefix); an empty-ref statement id IS the paper id and doubles as it. Papers carry `f` bit 7 natively |
| object | `obj:<db>:<label>` | `obj:lmfdb:11.a2`, `obj:oeis:A000045` | external DB's own never-reused label |
| ext | `xref:<db>:<value>` | `xref:nlab:abelian+group`, `xref:stacks:0001` | external DB PAGE (v2) — id form is deliberately identical to the historical xref edge dst string, so pre-v2 `xref` edges became node-to-node with zero migration and `xref_index.json` keys are node ids |
| plan | `tauceti:<folder>` (roadmap) · `tauceti:<folder>#<anchor>` (layer) | `tauceti:TauCetiRoadmap/ModularForms`, `tauceti:Completed/AdicSpaces#layer-0-topological-algebra-huber-rings-and-tate-algebras` | the Tau Ceti plans export's own id, unchanged: a folder of TauCetiProject/TauCetiRoadmap holding a `README.md`, and GitHub's anchor of a layer heading in it. What a library PLANS, never what it contains ("Plans layer" below) |

**`ext` node payload** (v2): `{"id","type":"ext","db","label","url","snippet"?,
"snippet_license"?,"kind_hint"?,"qid"?,"f"}`. `db` MUST be a key of
`source_registry.json` `crossref_sources`. `snippet` is stored ONLY where the source
license permits (nlab/stacks/lmfdb/proofwiki/planetmath/oeis); MathWorld/DLMF/EoM/Kerodon
ext nodes are ids+titles+links only — display deep-links out. Minting policy: anchored
(xref target of a concept) + ≤1 link-hop frontier, capped per source (default 8,000/db);
full corpora stay in `catalog/data/external/`.

**`plan` node payload**: `{"id","type":"plan","plan_kind":"roadmap"|"layer","label",
"source","planned_names"?,"unqualified_names"?,"arxiv_ids"?,"stacks_tags"?,"f"}`, plus `origin` and `topic` on a
roadmap and `key`, `state`, `ordinal` and `status_source` on a layer, all as the export
gives them. `source` and `status_source` are pointers `{repo, commit, path, line?}` into the
pinned TauCetiRoadmap commit. A layer's `state` (`done`, `partial`, `untouched`,
`unassessed`) is the coverage claim the roadmap makes about itself: it never feeds
formalization status (`f` bits 4 and 5). `ordinal` is sequence, never a `depends` edge.
`planned_names` (sorted names that exist in no library yet) and `unqualified_names`
(`[{name, candidates, candidates_total, candidate_libraries}]`, at most 8 candidates, as the
export gives them) are attributes, never nodes: neither passes the existence oracle (law 1),
and a candidate becomes an edge only through a reviewed proposal. No atlas text, evidence
quote or README prose enters a node.

WikiLean articles/annotations are NOT brain nodes; an article is the `enwiki` sitelink
of its concept QID and annotations attach through the existing D1 stack. The brain
links to them, it does not duplicate them.

Node payload (JSONL, one per line, `brain/data/nodes.jsonl`):

```json
{"id": "Q181296", "type": "concept", "label": "abelian group",
 "slug": "Abelian_group",            // enwiki sitelink when present
 "altitude_evidence": {"p31": ["Q1936384"], "module_span": ["Mathlib/Algebra"],
                        "match_kinds": ["exact"], "msc": ["20K"]},
 "display": {"primary_decl": "CommGroup", "status": "formalized", "importance": "Top"}}
```

`display.*` is derived, rebuilt nightly, never authoritative. `altitude_evidence` is
the overlay of law 5.

**v2 additions to node payloads:**

- **`unit`** (concept nodes) — the atomic-unit card of one mathematical object:
  `{"qid","label","description"?,"article":{"slug","annotations"}?,
    "decls":[{"name","module","match_kind","confidence"}],"containers":["path:..."],
    "xrefs":{"<db>":[{"id","label"?,"url"}]}}`. Assembled at build time from
  formalizes/xref edges + grounding + `catalog/data/wikidata_descriptions.json`.
  `display.primary_decl` stays a hint; `unit` is the render/query surface.
- **`fa`** (container nodes, children entries, manifest roots) — subtree-AGGREGATE
  facet bits: the OR of `f` over every decl/sub-container in the contains subtree
  plus concepts whose dots render inside it (via formalizes). Lets level views
  keep a folder visible/navigable when its subtree matches an active facet filter.
  Omitted when 0. Bits 0–2 additionally propagate from a tagged decl to the
  concept(s) it formalizes (so `f=1`/`f=17` masks are satisfiable on concepts).
- **`p`** (labels.json rows of facet-bearing decls) — the decl's containment
  path (deepest container id) so clients can restrict facet queries to a
  subtree ("all `@[wikidata]` decls under `path:Mathlib/Algebra`" — the /brain
  flatten view and `/api/brain/filter` consumers).
- **`f`** (every node payload, children entry, and labels.json row) — facet bitmask:
  bit0 gold `@[wikidata]` tag · bit1 `@[stacks]` · bit2 `@[kerodon]` · bit3 any xref ·
  bit4 formalized · bit5 partial · bit6 has WikiLean article · bit7 has literature ·
  bit8 is ext · bit9 lmfdb · bit10 nlab · bit11 mathworld · bit12 proofwiki ·
  bit13 stacks(xref) · bit14 oeis · bit15 has stored snippet · bit16 is plan. Omitted
  when 0. Plan nodes' bits aggregate into their `path:Plans` containers' `fa` like a
  decl's into its library's.

## Edge families

**Taxonomy (`contains`)** — strict single-parent containment, mechanically derived,
one tree: `path:Mathlib` → `path:Mathlib/Algebra` → … → `decl:Mathlib:CommGroup`,
plus the literature forest `lit:<arxiv_id>` → `lit:<arxiv_id>#<ref>` (id-prefix derived),
plus the plans tree `path:Plans` → `path:Plans/<source>` → … ("Plans layer" below).
Never inferred, never LLM-written. Concepts are NOT in the tree (they attach via
ontology edges at whatever altitude their evidence supports).

**Reserved root.** `path:Plans` belongs to the plans layer: no library may claim it.
The build skips a registered repository whose library is `Plans`
(`RESERVED_LIBRARY_ROOTS`, brain/build_common.py) and refuses a build in which any other
layer mints a `path:Plans` container.

**Ontology** — many-to-many, typed, weighted, non-transitive:

| kind | src → dst | native evidence | source of truth |
|---|---|---|---|
| `formalizes` | concept → decl **or container** | match_kind + confidence + method | agent grounding, @[wikidata] tags, P14534, 1000.yaml, LMFDB `mathlib=` xids |
| `mentions` | concept → decl; plan → decl | `{"role": "citation"}` (provenance.source `annotations`); `{"role": "plan", "resolution", "via_namespace"?, "resolved_name"?, "occurrences", "pointer"}` (`tauceti_plans`) | `decl_qid_roles_v2.json` role=citation — annotation-cited decls; the plans export's resolved names (method `exact` or `declared-scope`). EXCLUDED from all formalization-status logic: a roadmap naming a declaration claims nothing about it |
| `depends` | decl → decl (rolled up to file/dir/module grains); plan → plan | edge_type from kernel extraction; `{"evidence", "evidence_public": true, "more_evidence"?, "atlas_kinds"}` | TheoremGraph formal_dependency.csv @ pin; the plans export's `edges.jsonl` (consumer → prerequisite, method `atlas-verified-line`) |
| `matches` | decl ↔ literature | judge + similarity + license flag | theorem_matching.csv (dual-judge) |
| `xref` | concept → external DB page; decl → Stacks/Kerodon tag; decl:FormalConjectures → erdos/OEIS page | Wikidata property id; `@[stacks]`/`@[kerodon]` attribute in the mathlib4 source; verbatim reference URL in the FC source / problems.yaml join | P12987 LMFDB, P4215 nLab, P2812 MathWorld, P6781 ProofWiki, P7554 EoM, P7726 PlanetMath, P829 OEIS, P12888 Metamath, P11497 DLMF, P3285 MSC; `mathlib_tag_xrefs.jsonl` (harvest_mathlib_tags.py); `formal_conjectures.jsonl` + `erdos_joins.jsonl`. An `xref` says the page is about the SAME object (`xref_index.json`), so a plan never makes one |
| `relates` | concept ↔ concept | Wikidata P-property (P279, P361, P2579...) | wikidata_edges.jsonl |
| `links` | ext → ext; concept → concept (projected); literature paper → paper | `{"context": "statement"\|"proof"\|"body"\|"related"\|"bibliography"}`; projected form adds `{"projected": true, "via": "<db>", "src_page", "dst_page"}`; `bibliography` = src paper's bibliography cites dst paper (OpenAlex `referenced_works`, CC0, both endpoints ours) | `catalog/data/external/<db>_links.jsonl` (v2 ingest adapters); projection joins page-level links through xref anchors; `catalog/data/external/arxiv_citations.jsonl` (brain/ingest/openalex_citations.py, provenance `openalex`) |
| `cites` | concept → literature; plan → literature paper or Stacks tag | lifted via decl (transitive join); `{"system": "arxiv"\|"stacks", "occurrences", "pointer"}` | theoremgraph_links.json; the plans export's `xrefs.jsonl` (method `pattern-scan`) |
| `invocation` | frontier decl → decl:Mathlib:* | `{"name": "<full FQ name>"}`, method `fq-name-in-statement` | deterministic scan of the frontier harvest's statement snippets for whole-token fully-qualified Mathlib names (suffix-proof; universe = current minted Mathlib decls). Synapse-only — NEVER a merge kind (rule 3). |
| `instance_of` | object → concept | invariant agreement | LMFDB/OEIS joins (future) |

The **`formalizes` → container** case is the altitude answer for field-of-study
concepts: `Q217413` (Category theory) gets `formalizes → path:Mathlib/CategoryTheory`
with `match_kind: "field"` — a zoomed-out link the leaf-level pipeline cannot express.

Edge payload (`brain/data/edges.jsonl`):

```json
{"src": "Q181296", "dst": "decl:Mathlib:CommGroup", "kind": "formalizes",
 "provenance": {"source": "rebuild_grounding", "method": "agent+oracle", "pin": "2026-07-03"},
 "confidence": "high", "evidence": {"match_kind": "exact", "verified_by": "declaration-data"}}
```

Weights on rolled-up `depends` edges carry the witnessing count and the top witnessing
decl pairs (capped), matching the existing concept-graph precedent.

## Grains and locality artifacts

Five grains: `library` → `module` → `dir` (recursive) → `file` → `decl`, plus the
concept layer floating alongside at every grain. Derived, server-side artifacts:

- `brain/data/rollup_edges.<grain>.jsonl` — `depends` aggregated to each grain with
  hub-suppression fields (raw weight + distinct-witness count) so renderers can prune.
- `wiki/public/assets/brain/cells/<shard>.json` — per-ATOM cell shards (v3, the
  `decl-index/` pattern): atom id → {cell head, organs with embedded payloads,
  synapses, breadcrumb}. Client fetches ONE shard per interaction; nothing global
  ships. (The v2 per-NODE neighborhood shards were retired 2026-08-04 —
  docs/BRAIN-V3.md phase 5; the `GET /api/brain/node` route was deleted
  outright, plain 404.)

## Acceptance datapoints (regression tests, `brain/test_acceptance.py`)

1. `Q181296` has `xref → lmfdb:group.abelian` and `formalizes → decl:Mathlib:CommGroup`.
2. `decl:Mathlib:Module` has ≥2 inbound `formalizes` (Q18848 module, Q125977 vector space).
3. `decl:Mathlib:Affine.Simplex.insphere` has ≥2 inbound `formalizes` (Q354337, Q683362).
4. `Q217413` has `formalizes → path:Mathlib/CategoryTheory` (container, not leaf) and its
   altitude evidence contains P31 = Q1936384.
5. No edge lacks `kind`/`provenance`/`confidence`. No `formalizes` dst fails the
   existence oracle at build time.

v2 datapoints (active once `catalog/data/external/` is populated):

6. `xref:lmfdb:group.abelian` is an `ext` node with a stored CC-BY-SA snippet, and
   `Q181296` reaches it via an `xref` edge whose dst is now a real node.
7. At least one `links` edge exists with `evidence.projected == true` joining two
   concept QIDs through an external DB's internal link.
8. Every `ext` node's `db` is a `source_registry.json` crossref_sources key, and ext
   nodes for no-content sources (mathworld/dlmf/eom/kerodon) carry NO `snippet`.
9. Concept nodes with ≥1 formalization carry a `unit` whose `decls` is non-empty; `f`
   bit0 nodes (gold `@[wikidata]`) are exactly the tag-harvest rows present in the graph.
10. At least one `links` edge with `evidence.context == "bibliography"` joins two
    literature PAPER nodes (`lit:<arxiv_id>`) — OpenAlex `referenced_works`
    (auto-skips when `catalog/data/external/arxiv_citations.jsonl` is absent).
11. (P17) The staged plans export is the one the build read (`logical_root`), every
    roadmap and layer is a plan node, and every held edge is accounted for against the
    previous build: `previous − emitted − gone + newly held = current` by kind and reason
    ("Plans layer" below; skips when no export is staged).
12. (P18) No base-graph or graduated community xref row names a plan (type `plan`,
    `tauceti:*`, `cell:tauceti:*`, `path:Plans` or `path:Plans/*`) or carries a plan's
    provenance, so
    `xref_index.json` can name none ("Plan cells", "Community edges"). The index on disk
    is the previous build's (`build_shards.py` runs after this gate), so it is reported,
    never gated.

## Provenance & licensing

`catalog/data/source_registry.json` remains the single source of truth; every
`provenance.source` value MUST be a key in it. Brain's own edge/node data is CC0.
TheoremGraph-derived edges carry its CC-BY-SA attribution in artifact `_meta`. arXiv
statement TEXT is never redistributed — only ids/labels/links (license-open rows may
render text, per the existing ingest gate).

## Inter-artifact contracts (fixed by the 2026-07-03 audit; builders rely on these)

- **`concept_graph_v2.json` node `xrefs`** is a VALUE MAP joined at build time from
  `wikidata_crossrefs.json` by QID (`{"lmfdb_knowl": ["group.abelian"], "mathlib":
  ["CommGroup"], ...}`), lowercase-canonical keys from the `properties` map. The
  agent-echoed `xrefs_keys` list is dead — never trust it (657 case variants + junk).
- **`decl_qid_roles_v2.json`** (`{decl: {qid: "formalization"|"citation"}}`) sits
  beside `decl_to_qid_v2.json` — the two roles must never be conflated again (the
  insphere→Circle failure class).
- **`grounding_overrides.jsonl`** (`{qid, set:{field:value}, reason}`) — curated
  point-fixes applied by build_graph_v2 AFTER loading the grounding (the grounding
  file itself is the immutable agent audit trail). Seeded with the 6 field-of-study
  `exact`→`invocation` downgrades and the History_of_trigonometry contradiction.
- **`brain/data/container_links.jsonl`** (`{qid, path, match_kind, confidence,
  evidence, skeptic}`) — reviewed concept→container `formalizes` edges (the Q217413
  class, plus broad/scope/primitive concepts such as Q11348 Function). Accepted rows
  are validated against `hierarchy.json`; rows with `skeptic` set to a non-`accept`
  value do not fold.
- **`brain/data/discovery_proposals.jsonl`** — agent-proposed new links/nodes; folded
  only after the deterministic verifier passes (QID exists upstream, decl passes the
  oracle). Rejected rows stay with a `rejected_reason`.
- **`depends` rollups carry per-type weight components** `{"sig": n, "def": n,
  "proof": n}` (sig bucket = sig+field+extends). Default render layer = `sig`;
  weights count DISTINCT (src,dep) decl pairs, never raw rows (18.3% dup inflation);
  witness pairs deduped.
- **Decl slogans** come from `theorem_matching.csv`'s `formal_slogan` column
  (zero-download, covers 925/1,214 grounded decls) — CC-BY-SA-4.0, attribution in
  artifact `_meta`, rendered with a source credit.

## External-source ingest contract (v2 — brain/ingest/, deterministic, no LLM)

Each adapter `brain/ingest/<db>.py` fetches its source by the sanctioned bulk path
(git mirror / dump / open API / Postgres mirror — see `docs/BRAIN-V2.md` matrix), caches
raw material under `catalog/.cache/external/<db>/` (gitignored), and emits:

```
catalog/data/external/<db>_pages.jsonl  {"db","id","title","url","snippet"?,"aliases"?,"qid"?,"kind_hint"?}
catalog/data/external/<db>_links.jsonl  {"db","src","dst","context"}     # native page ids
```

First line =
`{"_meta":{"db","source_pin","n_pages","n_links","n_links_resolved",`
`"n_pages_dropped_bad_id","n_links_dropped_bad_id","pair_schema",`
`"pair_generation",...}}`.
New adapter runs always publish both files, including a metadata-only links file when the
source has no links. `pair_generation` is a domain-separated hash of the database key and
the ordered normalized page/link rows. The writer accepts only an explicit allowlist of
source/content metadata, requires a nonempty `source_pin`, and refuses timestamps, retry/API
counts, cache warmth, fetch budgets, environment knobs, or unknown fields. Operational
telemetry is logged outside these normalized artifacts. A per-database lock, durable
transaction journal, hard-linked prior generation,
fsync ordering, and a pages-last commit point keep concurrent writers serialized and let
readers use the prior complete generation after interruption or `SIGKILL`. Generated
orphans, mixed generations, malformed rows, and unregistered explicitly bound sources fail
closed. Legacy unsealed pairs remain readable only for migration; authoritative v3 packs
must require sealed acquisition and normalization evidence. The checked-in legacy files still
carry old `fetched_at` and run fields; do not rewrite or treat them as authority until their
source evidence is sealed.

Adapters otherwise fail soft (failed fetch leaves the previous readable generation intact)
and honor each source's rate limits / robots policy. `qid` is set ONLY from CC0 Wikidata
property values (P4215/P2812/P6781/P7554/P7726/P829/P11497/P12987), never guessed — fuzzy
anchoring is the agent team's job via `brain/proposals/` + `fold_proposals.py`.

Standalone normalized JSONL inputs written through `brain/ingest/common.write_jsonl`
(`formal_conjectures.jsonl`, `erdos_joins.jsonl`, `tauceti.jsonl`/user-repo harvests, and
`external/arxiv_citations.jsonl`) likewise use a closed metadata allowlist. Their checked-in
bytes contain source/license/revision and deterministic content counts, but no acquisition
clock, API-call count, cache-state count, or run-local resolution/twin count. Such operational
facts belong in future acquisition receipts rather than normalized source objects.

## Unsolved-problems frontier (formal-conjectures + erdosproblems.com)

The open-conjecture corpus enters as a first-class library (the Bridge
Experiment Tier-3 prerequisite):

- `brain/ingest/formal_conjectures.py` (weekly) harvests EVERY declaration of
  google-deepmind/formal-conjectures (Apache-2.0) from a local clone →
  `catalog/data/formal_conjectures.jsonl`: FQ name, module, category/AMS
  attribute, docstring + code header (storable, attributed), and the verbatim
  reference URLs (erdosproblems.com ids, Wikipedia slugs, OEIS A-numbers).
- `brain/ingest/erdosproblems.py` (weekly) reads teorth/erdosproblems
  `data/problems.yaml` (Apache-2.0; the site's prose is never stored) →
  ext db `erdos` pages (id = problem number, kind_hint = open/proved/disproved)
  + `catalog/data/erdos_joins.jsonl` (status/prize/OEIS/tags per problem).
- build_common's formal-conjectures layer (fail-soft) mints
  `decl:FormalConjectures:*` nodes with a `path:FormalConjectures/*` container
  tree, `xref` edges decl→`xref:erdos:<n>` / `xref:oeis:A…` (these anchor the
  erdos pages for ext minting), and deterministic concept joins from docstring
  citations: a single-reference `Wikipedia/` file yields `formalizes`
  (match_kind exact — the file IS the article's conjecture; multi-reference
  headers never weld), all other Wikipedia citations yield `mentions`.
- Fuzzy joins are the agent fleet's job: `action:"fc_link"` rows in
  `brain/proposals/` (kind formalizes|mentions), folded by fold_proposals.py
  into `brain/data/fc_links.jsonl` — decl checked against the harvest (with
  unique dotted-suffix completion), QID live-checked with label agreement,
  and `formalizes` NEVER folds without a skeptic accept (a wrong exact welds
  two atoms).

In the v3 cell layer each conjecture decl is its own atom (or fuses into its
concept's atom via rule 1), its erdos page attaches as a single-claimant organ,
and `path:FormalConjectures/ErdosProblems` renders as a supercell.

## Plans layer (Tau Ceti roadmaps)

What Tau Ceti plans to formalize, beside what the libraries contain. Code
`brain/plans_layer.py`; the producer and its export are `docs/BRAIN-PLANS.md`.

**Input.** The sealed export of `scripts/tauceti_plans` (`wikilean.brain.plans/v1`: six
JSONL files and `manifest.json`), staged at `brain/data/tauceti_plans/` by
`site/ops/brain_producers.py` (weekly, from `site/ops/brain-nightly.sh`) and never
committed. Before reading a row the build checks that the directory holds exactly those
seven files (hidden entries such as a Finder `.DS_Store` are ignored and bound by no
release), that each file's size and sha256 match the manifest, that the manifest's
`logical_root` recomputes (canonical JSON without `logical_root` and every `fetched_at`),
and that rows are sorted by unique `id` and resolve to each other; any failure refuses the
build. No export, no plan nodes: the build says so and goes on. The nodes `_meta` records
`plans: {state, logical_root, counts, held}`, and a release binds the export's bytes through
`reducer-inputs-v1.json`. **Live builds only**: the replay inventories (v2, v3, v3-folded)
do not declare the export, so a replay has no plan nodes and its bytes are unchanged. A
replay carries plans only after four changes: `build_common.py`'s guard, which skips this
layer whenever a replay's `source_set` is set (a pinned file, so a new git-harvest
generation for Jack to accept, coordinated with any other change to it); `plans_layer.py`
in the inventory's reducer scope (only v1 lists it); the export declared in that
inventory; and a `tauceti_plans` family in provenance coverage, without which
`private_replay_gate` refuses the release.

**Nodes and containment.** One `plan` node per roadmap and per layer. Containers:
`path:Plans` (the root; one child per planning source) → `path:Plans/TauCeti` →
`path:Plans/TauCeti/<topic>`, where `<topic>` is a top-level roadmap's `topic` (an arXiv
category such as `math.NT`) or `unclassified` when it has none or it is not a category
token. A top-level roadmap sits in its topic container, a nested roadmap in its export
`parent` (never its own `topic`, which is not inherited), a layer in its roadmap. Layers
have no children.

**Edges.** Every edge has `provenance {"source": "tauceti_plans", "method", "pin": <the
export's logical_root>}` and confidence `high`; the source is a node's export `layer`, or its
`roadmap` for a roadmap-level row.

| kind | from | becomes an edge when | method |
|---|---|---|---|
| `contains` | the tree above | always | `plans export tree (roadmaps.jsonl)` / `(layers.jsonl)` |
| `depends` | `edges.jsonl`, consumer → prerequisite, never flipped | `evidence_public` is `true` and both ends are plan nodes | `atlas-verified-line` |
| `mentions` | `decl_refs.jsonl` rows resolved `mathlib`/`tauceti`; dst `decl:Mathlib:<n>` or `decl:TauCeti:<n>`, `<n>` the `resolved_name` else the `name` | the decl node exists | `exact` or `declared-scope` |
| `cites` | `xrefs.jsonl` rows: system `stacks`, dst `xref:stacks:<TAG>`; system `arxiv`, dst the paper `lit:<id>` (never a statement) | the ext or literature node exists | `pattern-scan` |

A plan's Stacks citation is a `cites`, never an `xref`: an xref says the page is about the
same object, and `xref_index.json` (build_shards) lists every xref source as the page's
partner, so a roadmap would read as the same object as the declarations sharing the tag.

Two names of one source that resolve to one declaration make one `mentions` edge (the
exact resolution kept).

**The held-edge rule.** An edge that does not become an edge is held, never dropped:
`brain/data/held_edges.jsonl` (gitignored, rebuilt every build), a `_meta` line
`{schema: wikilean.brain.held-edges/v1, logical_root, snapshot_id, rows, counts, sha256}`
and then one canonical row `{edge, reason, missing?, logical_root, row}` per held edge,
where `row` is the export row it came from and `sha256` covers the rows. Reasons:
`endpoint_missing` (`missing` names the endpoint this build did not mint) and
`evidence_not_public` (a `depends` row resting only on the atlas's README copies, which no
reader can follow to a public commit). Every build retries every held edge and emits it as
soon as its reason no longer holds; holding is per build, so no state carries over except
through the inputs. The held list's counts by kind and reason and its digest are in the
nodes `_meta` (`plans.held`), which every release carries.

**Accounting** (`test_acceptance` P17). *Completeness*, every build: every edge the
staged export proposes, derived again from its rows alone, is either emitted or held,
and no other plan edge is emitted. So no build can drop one, whatever it wrote.
*Across builds*: `build_snapshot` keeps the held list it replaces as
`held_edges.previous.jsonl`, and by kind and reason
`previous − emitted − gone + newly held = current`, where a previously held edge is
still held, was emitted this build, or is gone because the current export no longer
proposes it (its row went, or the name now resolves to another declaration). The build
also fails on a held edge that is also emitted or held twice, a held list whose digest or
counts disagree with the nodes `_meta`, and a staged export that is not the one the
build read.

On `/brain` each roadmap is a cell (v3 "Plan cells" above). Plan nodes also carry
`arxiv_ids` and `stacks_tags`: every arXiv id and Stacks tag the roadmap or layer cites,
held or not, so the card can list them.

**Not yet** (later, separate changes): serving the held list or a `plan_kind`/`state`
column on D1 (a later `wikilean-brain` migration, numbered when it is written: 0002 to
0004 are taken, docs/BRAIN-D1.md); a deep link into the Tau Ceti atlas,
which needs the atlas's own roadmap and stage ids in the export.

## Build pipeline (brain/*.py, all deterministic, no LLM on the build path)

```
catalog/data/{rebuild_grounding,wikidata_universe,wikidata_crossrefs,hierarchy,...}
catalog/data/external/<db>_{pages,links}.jsonl        (v2: brain/ingest/*.py)
catalog/data/wikidata_descriptions.json               (v2: brain/ingest/wikidata_descriptions.py)
catalog/.cache/{statement_formal,formal_dependency,theorem_matching}.csv
brain/data/tauceti_plans/                             (plans export, staged; gitignored)
        │
        ▼
brain/build_snapshot.py   → brain/data/nodes.jsonl     (v2: + ext nodes, unit, f bits)
                          + brain/data/edges.jsonl     (every kind EXCEPT links; committed)
                          + brain/data/edges_links.jsonl (links only — ~390k rows keeps the
                            joint file over GitHub's 100MB limit; gitignored, rebuilt from
                            the committed external inputs; readers merge both files)
                          + brain/data/brain.sqlite3   (gitignored local query index)
                          + brain/data/held_edges{,.previous}.jsonl (plans layer; gitignored)
brain/build_rollups.py    → brain/data/rollup_edges.*.jsonl
brain/build_shards.py     → site/assets/brain/{xref_index,sources}.json (via wiki
                            build-public; the v2 per-node shard layer is retired —
                            the shipped shards are cells/, build_cell_shards.py)
brain/test_acceptance.py  → CI gate; the datapoints + schema invariants
```

Agent-generated links (Sonnet discovery passes) NEVER write these files directly —
they write `brain/proposals/*.jsonl`, which a deterministic verifier
(existence oracle + schema check) folds into the build inputs, mirroring the
propose-then-approve moderation stack.
