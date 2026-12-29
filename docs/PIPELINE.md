# WikiLean's own locate pipeline

**Status (2026-11-06): all eleven stages are built.** Section 4's table is the order the
stages are built in and says, per stage, whether it is built yet; section 10 lists what is
not. What is left is not a stage but a **measurement**: stage 9's three model stages are
built and their plans are proved against batch 1, and whether their *prompts* produce the
same judgements needs a paid run, which has not been made (section 12). The declaration
index's home (section 11, question 3) is now a blocker for that run and not only a design
question. Nothing here changes a published result: section 7 is the argument, and section 8
is how each stage is proved against batch 1 — including the loop from batch 1's own
harvested documents to its two seals, byte for byte.

## 0. Why this document exists

The formalization reader ([ARTICLES.md](ARTICLES.md)) takes **sealed locate record sets**.
Until now every one of them was produced by the formal-companion skill's locate pipeline,
and WikiLean held only the consumer half: `scripts/articles/build_store.py`, which reads a
set, re-derives every status in it and writes the static store.

The maintainer's ruling of 2026-11-06:

> "Formal-companion is for making Lean companions/informalizations. It is related, but not
> the same as WikiLean which has it's own independent pipeline (or at least it should). The
> only connection is that they both use Literature Links."

and, earlier, "Contribute mode is for wikilean, not for formal companion skill."

So WikiLean grows the **producer** half. The rules that follow from the ruling, and that
every section below is held to:

1. **No import of formal-companion, and no formal-companion command.** Not as a library, not
   as a vendored copy, not as a subprocess. A stage that cannot be built here without one is
   not built here yet, and says so.
2. **One shared piece: Literature Links.** Both sides vendor it; neither vendors the other.
   Section 6 is the pin.
3. **The record-set format stays the contract both sides implement.** It is not
   formal-companion's property: it is written down in ARTICLES.md section 3, checked by
   `build_store.py`, and now written by WikiLean's own export. A set from either producer
   builds the same store.
4. **No published result moves.** Batch 1's exports, their receipts and the live store are
   bytes; the move adds a second producer of those bytes and changes none of them
   (section 7).

## 1. What was already WikiLean's

This is worth stating first, because it is most of the hard part and it is done.

`scripts/articles/build_store.py` is **not** a formal-companion client. It is a WikiLean
implementation of the record-set contract that already:

- reads a sealed `cf-locate-recordset/1` or `/2` set and checks the seal, every file's
  sha256, and that nothing unnamed is present;
- holds the universe, the sources, every record and every locate-extension key to the
  contract, refusing by name;
- validates every record against the **vendored** Literature Links schema, through
  `site/native_annotations.validate_link_record`, with the schema's sha256 checked against
  `wiki/src/vendor/literature-links/provenance.json` first;
- recomputes `passage_key`, `pair_key` and `bundle_key` and refuses a record whose keys
  disagree;
- **re-derives every passage's status** under status rules 1, 2 and 3 and refuses the set
  when a stamped status differs, in either direction;
- is pinned to the producer's own answers by six fixtures in `scripts/articles/fixtures/`:
  `producer_derive_status{,-2,-3}.json` (1679 + 3197 + 3197 cases) and
  `status_parity{,-2,-3}.json` (118 + 58 + 81 hand-written shared cases).

So the *judgement* in a record set is already checked independently of its producer. What
WikiLean lacked was everything that **makes** one: the sources, the cut, the locate and
challenge runs, the gate, the tally, the carry-over, the export that seals a set, and the
transport that brings work back from a machine ssh cannot reach.

## 2. Where the new code lives

**`scripts/pipeline/`**, beside `scripts/articles/`.

Not a new top-level `pipeline/`. `site/ops/brain_release_authority.py` makes every path
release-affecting by default and lists the neutral directories explicitly; `scripts` is one
of them and a new top-level directory is not. A release-affecting pipeline would block
`main` from moving past a frozen release's authority commit for a change that never reaches
a Worker byte. `scripts/` is where the articles plane already keeps its release-neutral
tools, and ARTICLES.md section 5 says so in as many words ("`scripts/` is release-neutral,
so the builder can change without a release"). The producer belongs next to the consumer.

```
scripts/pipeline/README.md          what the pipeline is, and the stage order
scripts/pipeline/links.py           stage 1: Literature Links, pinned and validated
scripts/pipeline/keys.py            stage 2: the revision-free keys, canonical JSON
scripts/pipeline/vocab.py           the locate vocabulary (relations, verdicts, rules)
scripts/pipeline/status.py          stage 3: the derived status, rules 1, 2 and 3
scripts/pipeline/readback.py        stage 4: a sealed set read back into outcome rows
scripts/pipeline/statements.py      stage 4b: a sealed statement set read back
scripts/pipeline/records.py         stage 5: the Literature Links records of one passage
scripts/pipeline/export_records.py  stage 6: the sealed set, written and verified
scripts/pipeline/export_statements.py  stage 6b: the sealed statement set, written
scripts/pipeline/gate/              stage 7: the out-of-tree gate
  gate/verify_locate.py               rules 1 to 10, with the 0/1/3 exit vocabulary
  gate/locate_text.py                 the head rule, the quote, the span end, the blocks
  gate/stage.py                       the gate directory, written outside this checkout
scripts/pipeline/tally.py           stage 8: outcomes, the challenge and the counts
scripts/pipeline/carry.py           stage 8: the carry-over map between two cuts
scripts/pipeline/corpus.py          which files of a run's corpus are documents
scripts/pipeline/index.py           the declaration index the proof statuses join from
scripts/pipeline/items.py           the passage item grammar: clean() and join_key()
scripts/pipeline/sources.py         stage 9a: the web-source families
scripts/pipeline/sourceset.py       stage 9a: the append-only, versioned manifest
scripts/pipeline/render_web.py      stage 9a: the web-html/3 renderer
scripts/pipeline/wikinet.py         stage 9a: the one module that may fetch
scripts/pipeline/fetch_sources.py   stage 9a: fetch and render, behind --execute
scripts/pipeline/cut.py             stage 9b: the statement-level cut
scripts/pipeline/candidates.py      stage 9c: candidate retrieval over the index
scripts/pipeline/locate.py          stage 9c: the locate run
scripts/pipeline/challenge.py       stage 9d: which records a challenge judges
scripts/pipeline/prompts.py         stage 9: the prompt renderer
scripts/pipeline/prompts/*.tmpl     stage 9: the prompts themselves
scripts/pipeline/run/               stage 10: plan, agent, harvest, cost, watchdog
scripts/pipeline/contribute/        stage 11: the work-repo transport, and its middle
scripts/pipeline/test_*.py          the tests, each named by scripts/ci-python.sh
scripts/pipeline/fixtures/          synthetic fixtures only
```

**CLI idiom.** One module per job, run by path from the repository root with spelled-out
flags, as `scripts/articles/build_store.py`, `brain/fold_proposals.py` and `manage/status.py`
are. No `cf`-style subcommand tree, no PATH shim, no workspace object. Python 3.12 (the gate
`scripts/ci-python.sh` runs), standard library plus what `requirements-ci.txt` already pins.

**Fixtures are synthetic.** WikiLean is public: no article text, no host names, no paths from
an operator machine, no tokens (AGENTS.md; ARTICLES.md section 5's fixture rule). Batch 1's
record sets are *not* committed; they are read from a path the operator passes.

## 3. The pipeline, stage by stage

The data flow, as WikiLean now owns it:

```
  sources ──► the cut ──► locate ──► the gate ──► challenge ──► the tally ──► the export
   (9a)        (9b)        (9c)        (7)          (9d)          (8)           (5,6)
     │                        │                                     │              │
     └── the universe ────────┴─────────────────────────────────────┘              ▼
         (the declaration index)                                        sealed record set
                                                                                   │
   carry-over (8) re-uses a prior run's verdicts across a re-cut                    ▼
                                                                    scripts/articles/build_store.py
   contribute (11) is a transport for 9c/9d/7 on a machine ssh cannot reach   ──►  the store
```

Each stage below gives: what it is, its source in formal-companion, what changes in the
move, and what proves it. Section 8 collects the proofs; section 4 gives the order.

### Stage 1 — Literature Links, pinned (`scripts/pipeline/links.py`)

**What it is.** The one piece both repositories vendor: the record format, its JSON schema
and its checker. Every record this pipeline writes is validated against it before it is
sealed.

**Source in formal-companion.** `vendor/literature_links/` (the Python package at tag
`v1.0.2`, commit `e7eeafb8`), used through `records.check` / `check_all`.

**What changes.** Nothing is copied from formal-companion. WikiLean already vendors the same
release at the same commit — `wiki/src/vendor/literature-links/`, whose `provenance.json`
names tag `v1.0.2`, commit `e7eeafb823eb3bc64a8ab2077cd3569f572d459f`, and the schema's
sha256 `9387537f…` — and already has a Python checker over it,
`site/native_annotations.validate_link_record`, which refuses to run until the schema's bytes
match that provenance. `links.py` is a thin, explicit front door to that pair:
`validate(record) -> [problem, ...]`, `validate_all(records)`, and `pin()` returning the
vendored version and schema sha so the export and a receipt can record which checker passed a
set. Section 6 is the pinning rule in full.

**Cost.** None; deterministic, offline.

### Stage 2 — the keys (`scripts/pipeline/keys.py`)

**What it is.** The revision- and commit-free identities a `/2` record carries, and the one
JSON spelling of a record:

- `passage_key = sha256("<pageid>\n<span_sha256>")`
- `pair_key = sha256("<passage_key>\n<lean end uri>\n<declaration>")`
- `bundle_key = sha256` of the passage key and the parts' pair keys, sorted, one per line
- `canonical(obj)` — sorted keys, no spaces, UTF-8, the spelling every sealed file uses
- `sha256_text`, `sha256_file`

**Source in formal-companion.** `scripts/cflib/hashing.py` (`passage_key`, `pair_key`,
`bundle_key`), restated in lockstep in `scripts/locate/records.py` so the gate can carry it to
a run host.

**What changes.** WikiLean already computes all three inside `build_store.py` (to check them);
`keys.py` is the producer's copy, in its own module, and a test pins the two implementations
to each other on every record of batch 1 and on the refusal cases. Spelling, argument order
and refusals are unchanged, because the hash must be the same byte string: a change here
re-keys every vote in `atlas_feedback` and every row a promotion would write.

**Cost.** None; deterministic, offline.

### Stage 3 — the status rules (`scripts/pipeline/status.py`)

**What it is.** The derived status of a passage, from its kind, its locations' relations,
proof statuses and `statement` flags, its absence and its coverage claim — under status rule
1 (D1), 2 (the bundle) or 3 (R-BROAD). The producer stamps it on every record of the passage;
the consumer re-derives it and refuses a disagreement.

**Source in formal-companion.** `scripts/cflib/vocab.py` `derive_status`, with
`decide_proof_status` and the vocabulary beside it.

**What changes.** The function is already in WikiLean twice over: `build_store.derive_status`
implements all three rules, and the six fixtures in `scripts/articles/fixtures/` are the
producer's own answers (3197 cases per rule at commit `d85385aa`, which is batch 1's
`skill_commit`) and the hand-written shared tables. `status.py` is the **producer-side**
entry: `derive(kind, locations, absent, coverage, status_rule)` taking the producer's
argument shape, so the tally can stamp what the consumer will re-derive.

It is a second implementation in one repository, deliberately. The alternative — making
`build_store.py` import `scripts/pipeline/status`— would make the store builder, which
`verify_submission.py` delegates to and which a contributor runs by hand against a checkout,
depend on a package; that is a change to a working, operator-facing tool for no gain today.
The two are held together by a parity test that runs both over all three producer tables, all
three shared tables, and every passage of batch 1. **Question for Jack (Q1, section 11):**
whether to consolidate them later, with `build_store.py` importing the pipeline's.

**Cost.** None; deterministic, offline.

### Stage 4 — the record set, read back (`scripts/pipeline/readback.py`)

**What it is.** A sealed record set read back into the rows the tally produced: one row per
passage (`source_id`, `item`, `passage_kind`, `span`, `section`, `prominence`, `challenge`,
`status`, `outcome`, `locations[]`, `absence`, `coverage`) plus the sources, the universe and
the seal. It checks the seal while it reads, and refuses a set whose records of one passage
disagree.

**Source in formal-companion.** None — this is the inverse of
`scripts/locate/records.passage_records`, and formal-companion has no need of it: its rows
come from its own workspace.

**What changes.** It is new code, and it is not only a test harness. It is what a promotion
into `brain/proposals/*.jsonl` will read, what lets an operator
diff two sets of one page, and what makes the re-export of stage 6 possible without the
producer's workspace. It is also the honest boundary of the batch-1 proof: a layer-derived
value (the capped quote and `span_sha256`) cannot be recomputed from a record, so readback
carries it through as the **cut** the record already states (stage 5).
The [intake receipt](INTAKE.md#what-a-receipt-means) records validation;
promotion into the Brain remains a separate operation.

**Cost.** None; deterministic, offline.

### Stage 5 — the records (`scripts/pipeline/records.py`)

**What it is.** The three record shapes of one passage outcome — a location record, a checked
absence with its receipt, an unresolved record — their subject end, their locate extension,
the coverage bundle, the absence's minimal lean ends, and the capped quote.

**Source in formal-companion.** `scripts/locate/records.py` (908 lines), which imports no
`cflib` and is already standard-library-only.

**What changes.**

| formal-companion | WikiLean |
|---|---|
| `locate/records.py`, imported by the export and copied into the gate directory | `scripts/pipeline/records.py`, imported by the export and by the gate |
| `passage_records(source, passage, layer, universe, status_rule=)` | `passage_records(source, row, cut, universe, status_rule=)` — the **cut** is explicit |
| `cap_quote(layer, start, end)` cut inside the record builder | `cut_passage(layer, span) -> Cut(quote, span_sha256)`, a stage of its own |
| `locate_text.find_quote` on `sys.path` by file copy | `scripts/pipeline/links.py` has no part in it; the quote finder is `records.find_quote`, inlined |
| `RecordError` | `RecordProblem` (WikiLean names a refusal for what it is, as `build_store` does) |
| the vendored `literature_links.check` | `links.validate` (stage 1) |

Splitting the cut out is the one real interface change, and it is what makes stage 5
provable: the layer is the article's text, which never enters this repository and is not in
a sealed set, so a record can only be rebuilt from a record if the layer's two outputs travel
with the row. `cut_passage` is still the only thing that may produce a `Cut` from a layer, and
it is held to the same caps (12 words of `exact`, 32 characters of prefix and of suffix,
widened only until the quote is unique).

**Cost.** None; deterministic, offline.

### Stage 6 — the sealed set (`scripts/pipeline/export_records.py`)

**What it is.** The writer: outcome rows, sources, a universe and a seal in, a directory of
`SEAL.json`, `universe.json`, `sources.jsonl`, `records/<source-id>.jsonl` and
`receipts/<sha256>.json` out, byte for byte reproducible. And the reader's half,
`verify_set(dir)`, which is what a consumer checks.

**Source in formal-companion.** `scripts/locate/export.py` (`build_set`, `_universe_json`,
`check_target`, `_write_set`, `verify_seal`, `campaign_token`, `check_token`,
`licence_problem`).

**What changes.**

| formal-companion | WikiLean |
|---|---|
| `cf export literature-links --run <r> --set-id <s>` | `python3 scripts/pipeline/export_records.py --rows <file> --sources <file> --universe <file> --seal <file> --out <dir>` |
| inputs come from a workspace (`WorkspacePaths`, `outcomes.build`, `Sourceset.pinned`, `Registry`) | inputs are **files**, named on the command line: the rows the tally wrote, the sources, the universe, and the seal's pins |
| the campaign token is derived from `run.yaml` | the campaign token is a flag, `--campaign`, held to the same grammar |
| `skill_commit()` reads this checkout's git HEAD | `--producer-commit <40 hex>`: the seal names the commit that produced the set, and WikiLean's producer is a different repository from formal-companion's, so the value is given, never guessed |
| `created` is the newest harvest time of the runs | `--created <ISO-Z>`, for the same reason, with the same rule written down (the newest harvest, so a re-export is byte-identical) |
| refuses a target inside the skill repo or a companion | refuses a target inside this checkout, a symlink, or a non-empty directory that is not an earlier set |
| the licence check reads `registry/sources.yaml` | the licence check reads the source row's own `licence_class` against `scripts/pipeline/sources.py`'s table (stage 9a); until that stage lands, `--licence-class` states it and the export refuses a class that may not be quoted |
| writes `reports/export.<set-id>.json` into the workspace | writes the same report to `--report <file>`, or stdout |
| — | `--statement-set <dir> --rendered-sources <dir>` (new, and the two go together): the run was planned from a published cut, so every passage's quote and `span_sha256` are the **set's**, checked against the pinned render and against the sources this export seals, and a row whose own cut states another is refused (STATEMENTS.md section 5) |

The seal's `schema` stays `cf-locate-recordset/1` or `/2` and its keys stay exactly the agreed
ones. **The format is the contract, not the producer's name**: a seal that said
`wikilean-locate-recordset/1` would refuse to build in `build_store.py`, would not be the set
INTAKE.md section 1 specifies, and would make batch 1's sets unreproducible. Nothing in the
seal names formal-companion; `skill_commit` is a 40-hex commit of whatever produced the set,
and the field keeps its name because renaming it is a format change on both sides at once
(ARTICLES.md contract note 10). **Question for Jack (Q2):** whether to rename it
`producer_commit` in a future `/3`.

**Cost.** None; deterministic, offline.

### Stages 6b and 4b — the statement set (`export_statements.py`, `statements.py`)

**What it is.** Phase 1 of the maintainer's 2026-11-12 split: a harvested **cut** (stage
9b) sealed and published on its own, before any locate run, as
`wikilean.statement-set/1`. The format and every refusal are
[STATEMENTS.md](STATEMENTS.md); the short of it is a sibling of the record set, not a
profile of it, built from the same parts — `keys.py`'s recipes, the canonical spelling,
the seal grammar, the quote cap — and carrying no universe, no receipts, no `challenge`
and no status, because a cut judged none of those. Nothing shared with formal-companion
changes.

**New code**, not ported: formal-companion has no such format.

`statements.py` reads one back into the `{source_id: [passage]}` shape
`cut.frozen_inventory` returns, **recomputing every `span_sha256` and `passage_key`
against the pinned revision's own render and refusing on any difference**, so the keys
cannot drift between the phases and a tag written on a statement in phase 1 is the row
the pipeline's location fills in in phase 2.

**Cost.** None; deterministic, offline.

### Stage 7 — the gate (`scripts/pipeline/gate/`)

**What it is.** The out-of-tree check of a worker's documents: rules 1–10 over one task's own
documents, run by absolute path from a directory the worker cannot edit, with the exit
vocabulary 0 / 1 (documents rejected) / 3 (the gate could not run). `verify_locate.py` is the
rules, `locate_text.py` the text layer they read, and `stage.py` writes the gate directory —
refusing to write it inside this checkout, because a gate a worker can edit is no gate.

**Source in formal-companion.** `scripts/gate/verify_locate.py`, `locate_text.py`,
`scripts/locate/passage_ids.py`.

**What changes.** The pins are a WikiLean `gate.json` (`wikilean-gate-locate/1`), written by
the planner of stage 10; the proof-status join is stage 8's declaration index rather than a
workspace's database; and the text layer is **WikiLean's own**. `locate_text.normalize_text`
is NFKC followed by `site/anchor_resolve.collapse` — the Literature Links whitespace rule this
repository already implements for the editor's anchors — so there is one definition of the
layer's whitespace here and the gate is a use of it. formal-companion's renderer says it is a
port of `site/anchor_resolve.text_layer`, so the move returns the rule to where it came from;
the vendored legacy annotation package its passage id hashed through does not move, and does
not need to, because that hash is the first eight hex of the sha256 of the normalised head.
A relative path in `gate.json` is taken from the gate directory, so a planned root moves to
another machine unchanged — which is what lets a contribute package carry one.

**What is proved.** From batch 1's layers alone, the head rule reproduces all 5,791 passage
ids of the inventory corpus and the span-end rule all 5,791 span ends; and all 997 harvested
documents of the four corpora re-gate PASS, as their receipts say. Each rule has a synthetic
breaking case, and the suite asserts all ten are covered. That re-gate is of the rule set
those runs pinned, which is statement-cut rule 3 and below; it says nothing about the
sentence check rule 4 adds.

**Statement-cut rule 4 — the sentence check (issue #172).** Rule 10 refuses a passage that
starts inside a sentence where no rule of the cut starts one: a bare "and" or "or", a list
comma, or the step from a hypothesis to its conclusions. `locate_text.Blocks.allowed_cut`
holds what the inventory prompt does allow there — a piece after one of `CUT_CONNECTIVES`,
the fact after the reason its sentence opens with, a display formula of its own (R-SPLIT),
and a list item — and `cuts_a_sentence` is the refusal. Because span-end rules 2 and 3 end a
passage at the next passage's start, a head placed inside a sentence truncates the passage
before it too, so **the finding names both passages**; the worker is called again with it,
the same path as every other span fault. The prompt moved in the same commit: its start rule
is the gate's, and R-INSTANCE now cuts per structure only where each piece may start, the
rest of the time writing one compound passage with a conjunct per structure. The published
records predate the check, and `gate/audit_sentences.py` measures an exported record set
against it without re-running anything.

**Statement-cut rule 5 — a paragraph starts a passage with no space before it.** The layer
puts no space where one element ends and the next begins, so a paragraph, a list item or a
theorem box can follow the text before it as if it were the rest of its last word ("…in
1921, states that:Any set of d + 2 points…"). Up to rule 4 the gate read its first character
as the inside of a word, and no passage could start there: the article on Radon's theorem
could not hold the theorem. From rule 5 on, the first character of every block of
`paragraphs.json` starts a word (`locate_text.paragraph_starts`), for `passage_ids.py`, for
rule 2 and for the intake's check alike. Nothing else moves: not the layer, the renderer or
its finders, not the id of a start, which is made of the words from the start on, not an end,
and not rule 10. So what passes under rule 4 passes under rule 5 with the same ids and spans.
Rule 10's sentence check reads one outermost block at a time, so the gate also takes a
paragraph that goes on with a sentence after a display ("then there is …"), as rule 4 does
where a space stands before it; the notes in the worker's prompt offer no such start
(`run/cut_help.py`). A run keeps the rule its `gate.json` names: an extraction package
planned under 4 is still run, sealed and accepted under 4 (`contribute/extract.py`,
`STATEMENT_CUT_RULES`).

**Judgment rules 5 — a challenge verdict faces the relation rules (issue #175).** Until
rules 5 the whole challenge branch of rule 9 was `rule9_verdict`: a `confirm` owed a
non-empty witness and nothing else, so every relation rule the challenge prompt states —
a strong relation names every clause, a `closeMatch` names a convention, a `hasPart` says
what it alone entails, a strong note that admits a missing clause — bound a locate
document and nothing a challenger wrote. At rules 5 the gate builds **the location the
verdict leaves** (`_verdict_location`): the record from the task manifest, under the
relation a `downgrade` names, with every judgment field the verdict writes replacing the
record's and every field the new relation does not take dropped as `tally._fit_fields`
drops it. `rule9_location` then runs over it, with the record's `conjuncts` as the clause
ids. Levels 0 to 4 are untouched, so a replay of a run pinned at 4 gates exactly as it
did.

**The note the verdict leaves is the note the record keeps.** The one legal answer to "a
strong record whose own note admits a clause it does not state, and the note is wrong" is
a `confirm` that writes its own `note` — the gate holds that note and the planner refutes
such a record by default on the strength of the old one. So from plan rule 2 the tally
takes a verdict's `note` onto the location it leaves, beside its `step`, `convention` and
`instantiation` (`tally.VERDICT_NOTE_FIELDS`). Before it, a verdict's note reached a
record only through `records.downgrade_note`, on a downgrade to `closeMatch` over a
location with none: on every other verdict the worker's note stood, the export carried a
strong relation whose note said it stated less than the passage, and the next plan
refuted the record by default again for ever. It is gated on the **challenge run's own
`plan_rule`**, which the tally reads from `challenge-plan.json`, so a replay of a run
drawn under rule 1 yields the rows it always did; draw at plan rule 2 when you gate at
judgment rules 5. The note is free-text checked at export like any other
(`records.check_free_text`).

Rules 5 also add **three checks** (`rule9_checks`), in the prompt and the gate in one
commit, on every verdict that leaves a strong relation or a `hasPart`:

- **`reading` and `states`** — the facts the passage asserts in the challenger's own
  words, 1 to `MAX_CONJUNCTS` of them, and the positions of that reading the declaration
  itself states. A strong relation stands only when it states every one; a `hasPart` that
  states none is a `relatedMatch`. This is the clause check the inventory's ids cannot
  make: a passage cut as simple has one clause id, so naming it says nothing.
- **`direction`** on a `broadMatch` (the record's own or a part's `conjunct_relation`) —
  the instantiation that yields the passage, and every hypothesis the passage does not
  have, or a line beginning with the word `none`. A named hypothesis is at most a
  `narrowMatch` (R2, PD4).
- **`kind_check`** — whether the passage is a notation passage or a worked example, which
  the judgment rules now read the same way in both prompts: on a notation passage the
  declaration that is the operation the notation denotes is a `relatedMatch`, because what
  the passage asserts is the notation.

A `checks` block on a verdict that leaves a weaker relation is extra and no refusal: the
tally drops it with every other field that relation does not take. The tally keeps the
block beside the location it credits, for the audit; nothing of it is exported.

Rules 5 also keep the prompt's one outstanding promise about the index: a downgrade to
`relatedMatch` names `bridge`, "the lemma the connection needs, which the gate looks up
in the index", and until now nothing looked anything up. `rule9_bridge` holds the field
to `{library, declaration, why}` and runs the same index lookup rule 3 runs over a
location, naming the item as `<item> (bridge)`. Only on a verdict that leaves a
`relatedMatch`, which is where the tally keeps the field.

**What is not ported, and is TODO** (`verify_locate.TODO_CHECKS`, which `--self-check`
prints): rule 8's prose floor; rule 9's signature-driven instance-binder check and its
naturals-for-integers tripwire, both of which need the declaration index to carry
signatures; rule 9's free-text check against the reading copy's spellings as well as the
layer; and rule 10's sentence, display and connective counts for the harvest receipt (which
refuse nothing).

**Cost.** None at run time; the gate is model-free by rule.

### Stage 8 — the tally and carry-over (`scripts/pipeline/tally.py`, `carry.py`)

**What it is.** Harvested documents → finding rows → the challenge's verdicts applied → the
derived status, as outcome rows. And the carry-over map: what a re-cut of a page does to each
passage of the old cut, so a verdict, a gold label or a known answer carries where the
passage's text is unchanged.

**Source in formal-companion.** `scripts/locate/outcomes.py` (1630 lines), `carry.py` (484),
and the `--locate` branch of its tally command.

**What changes.** The status half is stage 3, which was already here. There is no workspace
object: a run is a corpus directory and a run directory named on the command line, and the
universe is the `universe.json` shape stage 6 already writes. The **declaration index** is a
stated input with two readers (`index.py`: a JSONL snapshot and a `decls` table) rather than
a database the producer happens to hold — where WikiLean's own copy lives is section 11's
question 3, still open. The bundle's conjuncts are computed here, in the one place that holds
both the inventory's conjuncts and the parts' clauses. Carry-over is computed from spans and
span text only — never from an item, a statement or a model — and uses stage 2's
`passage_key`. **Either side may be a sealed statement set** (`--from-set`/`--to-set`,
docs/STATEMENTS.md section 5a), and `--store-out` writes the map one `<pageid>.json` a
page, which `build_store.py --carry` publishes at `articles/v1/carry/<pageid>.json` so
the reader can show the tags of the cut before it.
A run no challenge ran over is tallied with `--unchallenged`: every record a
challenge would judge is `not_required`, which the pages show as not re-checked, so the export
has a challenge value for each and a coverage claim upgrades nothing; a subject passage's
records still carry the article's QID (Jack, 2026-11-13). It is refused beside
`--challenge-run`, and contribute mode's seal takes it too.

**What is proved.** From batch 1's four corpora,
`reports/locate-outcomes.loc-tierA-b1a.jsonl` (549 rows) and `.loc-tierA-b1b.jsonl` (5,242
rows) are reproduced **byte for byte**, and
`locate-tally.{loc-tierA-b1a,loc-tierA-b1b,inv-tierA-b1r}.json` match on counts, problems,
finding rows, gates, sourceset and universe. Feeding those rows through stage 6 re-exports
both sealed sets byte for byte, SEAL sha256s included. That closes the loop from a harvested
document to the seal.

**The honest boundary.** This host holds no `corpus.sqlite`, so the facts the index states
about each declaration — the proof status, the Prop-valued-definition flag, the module and
the source position — are *carried* from batch 1's own rows into the snapshot the run reads,
exactly as the cut was carried in the stage 5 and 6 proof. Everything the tally **derives**
around them is recomputed: which locations survive, their ranks, every challenge value, every
status, the coverage bundles, the problems and the counts.

**Cost.** None; deterministic, offline. The documents it reads cost model time (stage 9c).

### Stage 9 — the model stages

These are the four that spend money. All four are built; **none has been run from this
host, and no model call of any kind has been made** (section 12 is the plan for the one
that should be).

**9a — sources.** `sources.py` is the web-source families (which site a source belongs to,
its permalink template, its licence class). `sourceset.py` is the sourceset: a directory of
`manifest-<n>.jsonl` versions, append-only — version *n+1* holds every source of version *n*
with every non-null field unchanged, names version *n*'s sha as `previous_sha256`, and is a
snapshot or a delta, read by replaying the chain back to the nearest snapshot. A run and a
seal pin `(id, version, manifest_sha256)`. `render_web.py` is the frozen `web-html/3`
renderer. `wikinet.py` is the one module of this pipeline that may fetch, and
`fetch_sources.py` its only caller: a dry run by default, recorded responses under
`--fixtures`, the network only under `--execute`, and each revision fetched once.
*Source in formal-companion:* `scripts/sources/{sourceset,render_html,websource,wikinet}.py`.

**What changes, and it is the whole point of the port: the layer is not computed here.** It
is `site/anchor_resolve.text_layer`'s — the Literature Links layer this repository already
implements for the editor's anchors — and `render_web` is a *use* of it. `_Layer` takes the
tree's text and that function's layer and aligns them: a layer character that is not `" "`
is a non-`White_Space` text character, in document order, and every `" "` stands for a
collapsed run. So the offset map every view is cut by is derived from the layer rather than
from a second copy of the collapse rule, and a body the two readers disagree about is
**refused** rather than rendered to a quietly different layer. The tree's raw-text set is
pinned to what `anchor_resolve` skips, which also makes the renderer independent of the
interpreter — CPython changed its own `html.parser` tuples within 3.14, and under
formal-companion's rule a 3.12 could not render at all.

The two sourceset schema strings stay the agreed ones (`cf-sourceset/1`,
`cf-sourceset-delta/1`), as the record set's do and for the same reason: the format is the
contract, not the producer's name, and batch 1's seals name a sha of a file in that format.
*Cost:* network only, no model.

**9b — the cut (`scripts/pipeline/cut.py`).** The statement-level inventory: which spans of a
revision state something, each one's kind, prominence and scope, keyed by the frozen
`In-text #<hex>` head rule. One task per source, one model call per task plus a reviewer; the
task's document carries the source's pins and the **deterministic finders'** passages,
pre-filled from the renderer's `finders.json`, which gate rule 8 makes a floor rather than a
suggestion. `cut.py` also reads a harvested inventory back as the later stages read it —
including each passage's **reading-copy span**, mapped from its layer span through the
renderer's own layer map, which is the only thing that relates the text a quote is cut from
to the text a worker reads.
*Source:* `scripts/locate/plan.py`'s `locate-inventory` preset and
`templates/prompts/locate-inventory*`.

**9c — locate (`scripts/pipeline/locate.py`, `candidates.py`).** The retrieval runs over
**WikiLean's declaration index** and not over a companion workspace's database. A **curated**
hit is the `@[wikidata]` tag a library carries on the article's own Wikidata item — which is
WikiLean's own, since `bot/` proposes those tags and a human reviews them, so the join is a
lookup and nothing else — and it binds gate rule 4: a worker must accept or reject each one
with a reason. A **lexical** hit is a hint: a deterministic token-overlap search over the
index's declaration names and modules, scored by Sørensen–Dice, because this pipeline has no
full-text engine to rank by and a plan must be reproducible. The task cut, the manifests,
`gate.json` and the root stay stage 10's. The cut it plans over is a harvested run
(`--inventory`) or a sealed statement set (`--statement-set`, refused beside it:
stages 6b and 4b above), and the task manifests are the same either way but for the
quote handed to the worker.
*Source:* `scripts/locate/{plan,candidates,prompts,presets}.py`.

**This is narrower than formal-companion's retrieval, deliberately and at a cost.** Batch 1's
curated hits also came from two curated lists and from Wikipedia URLs in docstrings; those
are a companion registry's facts, not WikiLean's, and they do not move. So WikiLean's curated
list is *shorter*, and a passage batch 1 located from a curated hit may come back absent.
Section 12 says how to read that.

**9d — challenge (`scripts/pipeline/challenge.py`).** Which records a challenge judges, over
the outcome rows of harvested locate runs: every location on a subject or central passage and
every coverage claim and subject prominence are **refuted by default**; every absence and
unresolved outcome on such a passage is **hunted**; every strong location whose own note
admits a clause it does not state is refuted too, whatever the prominence; a supporting
passage's **bases** — the locations that set its derived status on their own — are required;
and the rest is a **seeded, stratified sample** drawn with exact arithmetic, so 0.07 of 100
records is 7 and never the 8 a float product rounds to. A passage is one unit and is never
split over two tasks, and a required prominence sample carries its passage's unrequired
records into the same task marked `conditional: "prominence"`, so an overturn does not reopen
records no task held. The verdict vocabulary is `vocab.py`'s and the verdict semantics are
`tally.py`'s, both already proved on batch 1's real verdicts.
*Source:* `scripts/locate/challenge_plan.py`.

**Plan rule 2 (issue #175).** Which rules a plan was drawn under is its `plan_rule`, in
`challenge-plan.json`. Rule 1 is what the first runs were drawn with. Rule 2 changes two
things, both on supporting passages: a **basis is required whatever its relation** (under
rule 1 only a strong basis was, so a `hasPart` that alone made a passage `partial` fell to
its stratum at `sample_rate`), and `hasPart` and `narrowMatch` **draw at
`strong_sample_rate`** — the review behind the issue found 18 of its 22 wrong partial
links sampled out at 0.2. Rule 2 also reads a location's own status under the **run's**
status rule when it asks whether it is a basis: the command line never passed
`--status-rule` on to `bases()`, so every plan was drawn with bases computed under status
rule 1, and a `broadMatch` that alone makes a passage `formalized` under status rule 3 —
the relation the issue found wrong most often — was not seen as a basis at all. On a
synthetic corpus of 4,000 passages shaped like the issue's own counts that is 11% of the
bases. Rule 1 keeps the old reading, so a replay is unchanged. It also adds one
model-free refusal by default: a `hasPart`
**on a passage with no conjuncts**, since R4 gives a part to a passage that says several
things and the inventory read this one as saying one, so either the cut is wrong or the
part is a `relatedMatch`. That rule reads a passage's `conjuncts`, so it applies only on
a run that reads bundles; on one that does not, no row carries them and "no conjuncts"
would mean every passage. `challenge.py`'s `--plan-rule` defaults to 2 and
`challenge.plan()`'s argument to 1, so a replay of an older plan passes the rule it was
drawn with and gets the same records back. The rule is also what the tally reads to
decide whether a verdict's own `note` replaces the worker's (stage 7 above): a plan drawn
under rule 2 is a run whose verdicts were written and gated under judgment rules 5.

**The prompts (`scripts/pipeline/prompts/`).** WikiLean's own, rendered from the run's own
paths by `prompts.py`, which refuses a template with an unfilled slot. Four files per root:
a shared `worker-system.md`, the mode's `worker.md`, and the two reviewer prompts. Three
differences from formal-companion's worth stating:

- **No conditional arms.** formal-companion's templates carry `{{#if}}` blocks for the rule
  versions a plan may run under; WikiLean's are written for the one set its gate enforces —
  span-end rule 3, statement-cut rule 5, judgment rules 5 — and a change of rule is a change
  of prompt in the same commit as the gate.
- **The judgment rules are one text.** R1 to R7, the policy defaults and the readings live in
  `prompts/judgment-rules.md.part`, which both the locate and the challenge prompt render.
  formal-companion keeps two copies, and they have drifted.
- **The reviewer judges form, and the prompt says why.** Judgment is 9d's, which is a run of
  its own with its own records and its own gate; a reviewer that argued about the mathematics
  would be a second, unrecorded judge whose verdict no tally reads.

Every agent call goes through `site/agent_sandbox.py` — WikiLean's hard invariant for every
SDK agent (Read/Grep/Glob at most, never Bash, never `bypassPermissions`, cwd outside every
checkout), enforced by `site/test_agent_sandbox.py`. A locate worker reads untrusted article
text, which is the prompt-injection surface that invariant exists for, and the system prompt
tells the worker so: the material is data, and there is no shell for it to address.
formal-companion's agentbox is a run host's tool and does not move.

**The declaration index** that 9c retrieves over is now a **blocker**, not only a design
question. Its shape is built (`index.py`, two readers) and `candidates.py` adds a second view
of the same rows for the retrieval, but this host holds no index with the `@[wikidata]` tags
the curated join needs. **Question for Jack (Q3)** is therefore precondition P1 of the paid
proof: a new SQLite under `scripts/pipeline/`, or the Brain's own declaration data plus the
tagging bot's `catalog/data/*.jsonl`. *Recommendation:* the Brain plus the catalog — the tags
are already WikiLean's and already reviewed.

### Stage 10 — the run, the harvest and the watchdog (`scripts/pipeline/run/`)

**What it is.** Planning a batch and the root the agents run on (`plan.py`), the one agent
call and the envelope it leaves (`agent.py`), bringing the documents home with a receipt that
proves the corpus is whole (`harvest.py`), what a run cost (`cost.py`), and the model-free
spend watchdog that drains a shard before it overspends (`watchdog.py`).

**Source in formal-companion.** `scripts/run/` (`agent_call.py`, `watchdog.py`),
`scripts/harvest/`, `scripts/cost/fleet.py`, `scripts/locate/{plan,tend_root}.py`.

**The export check.** A plan made with `export_check` (an inventory only; extraction
packages are) has `run/task.py` run stage 6b's own rule set over each document the gate
passed before promoting it, and hand a refusal back to the worker like the gate's: a cut
sealed as a statement set cannot lose a passage at export without leaving a hole.

**Help for a cut (`run/cut_help.py`).** Around an inventory's calls the runner does four
things with the gate's own functions, and none of them passes a document, adds a skip or
writes a word of a statement:

- the prompt ends with the places of this article where the gate refuses a start or an end
  that looks right on the page, and with the starts to check a draft for; in a run of
  statement-cut rule 5 it also lists, as starts, the paragraphs and items with no space
  before them, but for one that goes on with the sentence before it;
- before the ids, a refused start is moved left where one place only is right: over an
  opening bracket or an invisible character stuck to its first word, or over a label of at
  most four words that the gate reads as the start of the same sentence and no passage holds;
- where the numbering step (`gate/passage_ids.py`) refuses a passage, the retry is told why.
  The gate says only "span None" of it, so the reason takes that line's place, under the
  passage's name (`passages[4]: …`): no space before its first word, with the start and the
  `until` of a passage that may run on over that spot, and the passages it takes in, or that the
  gate lets none; the same first 40 words as another passage, which is named too; an `until`
  that is not on the layer. The other passages are numbered without it: two equal openings
  would otherwise leave the whole document without ids, and hide every other refusal;
- a retry is shown the refused passages alone, and writes `corrections.json`
  (`{"remove": […], "passages": […], "skips": […], "notes": "…"}`, naming entries as the
  refusals do), which the runner puts into the document it has, the notes after its own. Any
  other key is ignored and named in the attempt record. A whole document is still taken, and
  is what the retry asks for when a refusal names no passage, skip or paragraph (a wrong
  header field) or when the refused cut has no passage.

In a run of statement-cut rule 4 the prompt allows one skip that drops a statement: of a
paragraph the layer has no space before, where no passage can start. The worker writes it,
never the runner, with that reason, and names the statement in `notes`.

The text is the runner's, added to the package's pinned prompt as the refusal list always
was, so it reaches packages already published, and this help by itself moves no package or
intake pin. A change to the gate or to a prompt template is another matter: each package
carries its own copy of both, and one already published keeps the copy it has.

**What changes, and what does not.** The *substrate* — tend, agentbox, the run host — is not
formal-companion's either; it is a separate tool a run host has, and WikiLean's pipeline
drives it rather than vendoring it, exactly as the contribute transport (stage 11) does. What
moves is the **harvest's reconciliation rule** — list the source, transfer, list the
destination, diff, write `RECEIPT.json`, and refuse to mark it complete on any mismatch —
and the **watchdog's caps**, both model-free. Every agent call goes through
`site/agent_sandbox.py`, which replaces agentbox: a locate worker reads untrusted article
text, which is the prompt-injection surface that invariant exists for. Nothing runs a model
without `--execute`; `--worker-command` runs a local command in its place, which is what a
contributor's stub worker and the tests use.

**The per-task rule's two lessons**, which the watchdog is built around:

1. **It must not false-trip before enough tasks merge.** Cost per merged task over two tasks
   is noise, and a rule that fires on noise is a rule an operator turns off. The rule is held
   back below `--min-tasks`, and it does not fire at all when the merged count could not be
   read — an unreadable merge target is no evidence. The gate-failure rule has the same floor.
2. **It must not exit leaving a cap unenforced after a drain.** A drain starts nothing new,
   but the calls in flight keep spending, and the original exited the moment the drain
   returned. After draining this one **settles**: it keeps checking until the spend stops
   moving or `--settle-timeout` passes, and its last record carries `spend_after_drain_usd`
   and `over_cap_after_drain`. It exits 3 when the cap was still over, which stops the
   campaign rather than being a line in a log nobody read. `--no-settle` keeps the older
   behaviour and the record says which was chosen.

**What is proved.** Against batch 1: the harvest reconciles all four corpora to their
recorded receipts — expected names, actual count, the full sha256 manifest, `by_source` and
`complete` all identical — and the cost block reproduces each run's dollars to the cent. The
watchdog replays over the same envelopes and gate logs: it keeps going at twice the spend and
drains at half it, and it finds what a priced floor counts as zero — `loc-tierA-b1b` left
1,052 calls with no priced envelope, of which 1,046 returned empty at once and cost nothing
and **six timed out after 32,867 seconds between them**, 9.1 hours of agent time the floor
prices at $0 and the estimate at $411.68, taking the run from $2,241.95 to $2,653.64.
`chal-tierA-b1`'s 1,590 unpriced calls all returned empty, so its estimate is $0.00 and its
figure does not move: a call's own ``elapsed_s`` is the authority, at zero as much as at
5,400. No run was launched and no model was called.

**Cost.** None of its own; it is what spends stage 9's budget, and the watchdog is the cap.

### Stage 11 — contribute mode (`scripts/pipeline/contribute/`)

**Where it fits.** Inside WikiLean's pipeline, as a **transport for stages 9b, 9c, 9d and 7** —
the ones that run agents — on a machine `ssh` cannot reach. Since 2026-12-10 the first of
them a contributor gets is 9b, the cut: an **extraction package** (`contribute/extract.py`)
is a planned inventory run of a few articles whose result is a sealed statement set,
checked at the seal and again at intake by `scripts/articles/verify_statements.py`
(`contribute/README.md`, "Extraction packages"). It replaces the run host's rsync +
ssh leg and agentbox, and nothing else: the plan is still the coordinator's (9c), the gate is
still the gate (7), the tally, the export and the store are unchanged (8, 6,
`build_store.py`). The maintainer ruled it WikiLean's, and this is why it is coherent there:
the only reason to run locate work on a stranger's Mac is to fill WikiLean's articles plane,
and the thing that comes back is a WikiLean record set.

**Source in formal-companion.** The unmerged branch `locate/contribute` (`c8859fa`):
`docs/contribute.md`, `scripts/contribute/{workrepo,package,materialise,results,sandbox}.py`,
`scripts/cfcmd/contribute.py`, `scripts/run/bridge-claude-p.sh`.

**What changes.**

| formal-companion | WikiLean |
|---|---|
| `cf contribute publish\|run\|collect` | `python3 scripts/pipeline/contribute/publish_package.py`, `run_package.py`, `collect_results.py` |
| `scripts/contribute/workrepo.py` | `scripts/pipeline/contribute/workrepo.py` — the git transport, unchanged in substance |
| `scripts/contribute/sandbox.py` | Current execution uses guarded SDK options in `site/agent_sandbox.py`; the old settings helper remains a compatibility fixture |
| `scripts/run/bridge-claude-p.sh` | Current execution calls `run/agent.py` directly; the bridge remains a compatibility fixture |
| the whole of `cf contribute run` | claim, staged run, harvest, local seal/verification and results are implemented |
| a result is the gated documents and the run's records | **and**, new: the contributor may seal and verify its own set |
| the results leg's "designed replacement" is WikiLean's endpoint | `--submit` sends the sealed set directly; the contributor and trusted intake service both run `scripts/articles/verify_submission.py` |

**The wiring to `verify_submission.py`** is the piece that makes this WikiLean's rather than a
copy. The [submission guide](INTAKE.md#submit-from-your-laptop) starts with local
verification before posting. Here verification is a step of the command:

- `run_package.py --stage results`, when the contributor has sealed a set, runs
  `verify_submission.verify()` over it **before anything is pushed** and puts the verdict in
  `RESULT.json`; a refusal stops the push and names the code, the HTTP status and the retry
  rule;
- Adding `--submit --record-set <dir>/set --execute` sends the verified set to
  WikiLean and saves a private `SUBMISSION.json` receipt instead of pushing a
  results branch. The trusted intake service runs the same checker independently.
  See [INTAKE.md](INTAKE.md) for deployment status and receipt meanings.
- `collect_results.py` still runs `verify_submission.verify()` on the coordinator's
  side for the work-repository transport. Both transports use the same checker;
  a coordinator refusal after local acceptance is reported as an unexpected result.

**Three invariants that must not be lost in the move**, each with its reason:

1. **A claim no two machines can share.** `claim/<run-id>` holds a single commit whose one
   file names the machine and a random nonce. Git answers a push of a commit the remote
   already holds with "Everything up-to-date" and exit 0, so a claim branch that is merely the
   clone's HEAD double-books every package two contributors race for. The push carries
   `--force-with-lease=refs/heads/claim/<run-id>:` — an *empty* lease, "only if the remote has
   no such ref", which overwrites nothing — and the contributor then fetches the ref back and
   starts only if it is its own commit. The lease is not the mechanism; the unique commit plus
   the read-back is.
2. **Task inputs and writes have separate scopes.** The runner stages each task's
   inputs under its own working directory. The SDK receives only Read, Grep, Glob
   and Write, with no shell, Edit, imported settings or MCP servers. Its host-side
   hook permits Write only with an absolute path resolving inside that task's
   findings directory. The runner then runs the gate itself, supplying TEND_TASK_ID.
   Workers cannot approve their own files by running the gate.
3. **Compare physical paths.** Both the working directory and allowed findings
   directory are resolved before comparison, including macOS's /var and /tmp
   symlinks into /private. Relative Write paths fail closed. Native Mac client
   checks cover inside writes and outside, relative and symlink refusals.

**Full source layers are not packaged.** A package carries no rendered view: no layer and
no canonical body. Since 2026-11-13 it can carry each source's raw response, its candidates
and the harvested inventory run. The publisher checks them before it ships them (each source
renders to the plan's pins, its candidates match that rendering and the gate's index, the
inventory is a complete, gated harvest of the plan's inventory run over the same renderings),
and the contributor renders the bytes and makes the gate's sha comparisons before it stages
anything (`work.render_sources`, `work.check_pins`). For a package that ships none,
the contributor refetches and regenerates pinned inputs.
Results carry gated findings and receipts, including passage quotations, and refuse the
named source-layer files. This filename check does not filter arbitrary file contents.

**Cost.** The contributor's own Claude subscription. Nothing is spent from this host, and the
spend cap is recorded, not enforced: no watchdog runs on a contributor machine.

## 4. The order, and what is built

Stages are implemented in the order that each can be **proved**, not in data-flow order.
That is why the export comes before the run that fills it: the export can be proved against
batch 1 today, and the run cannot be proved at all without paying for one.

| # | Stage | Module | Built | Proof on batch 1 |
|---|---|---|---|---|
| 1 | Literature Links, pinned | `links.py` | yes | all 7,583 records validate (R1) |
| 2 | the keys | `keys.py` | yes | all keys recomputed (R2) |
| 3 | the status rules | `status.py` | yes | all 4,285 passages + 3 producer tables + 3 shared tables (R3) |
| 4 | the record set, read back | `readback.py` | yes | both sets read, seals checked (R4) |
| 5 | the records | `records.py` | yes | all 7,583 records rebuilt byte for byte (R5) |
| 6 | the sealed set | `export_records.py` | yes | both sets re-exported byte for byte, both SEAL shas (R6) |
| 7 | the gate | `gate/` | yes | all 5,791 ids and span ends; all 997 documents PASS (R8) |
| 8 | the tally, carry-over | `tally.py`, `carry.py` | yes | both outcome files byte for byte; the loop to the seal (R9) |
| 9a | sources, the sourceset, the renderer | `sources.py`, `sourceset.py`, `render_web.py`, `wikinet.py` | yes | all 128 rendered sources re-rendered byte for byte; the seven-version chain read and its pin reproduced (R12, R13) |
| 9b–d | the cut, locate, challenge | `cut.py`, `locate.py`, `candidates.py`, `challenge.py` | yes | the plans reproduce batch 1's; the prompts are **not** proved without a paid run (R14, R15, section 12) |
| 10 | the run, harvest, watchdog | `run/` | yes | four receipts reconciled; the watchdog replayed (R10) |
| 11 | contribute mode | `contribute/` | yes | synthetic end-to-end (R7, R11); a Mac is section 9 |

The **Built** column is `—` until the stage lands and `yes` after. Stage 9 is built and its
*plans* are proved; what a plan cannot prove is what a model does with the prompt it stages,
which is section 12.

## 5. What stays in formal-companion

Companion work, and nothing of it moves:

- **the faithfulness stages** — onboarding, discovery and inference over a companion
  repository, the adapters, `pair`, `detect`, `route`, `recheck`, `score`, `share`, the
  ledger, the reports: the forward question, "is this companion faithful to its source?";
- **the PDF overlay** (`scripts/overlay/`, `templates/overlay/`) and the `pdf-to-companion`
  proposal;
- **the legacy annotation format** (`vendor/formal_companion_annotations/`) and the exporters
  around it;
- **the companion registry** (`registry/sources.yaml`) — facts about editions of books;
- **agentbox**, the run host's Linux sandbox, and the run-host runbook;
- **its own copy of the locate pipeline.** The ruling does not ask formal-companion to delete
  anything. Two producers of one format is the normal state of an agreed format, and it is
  also the safety margin: batch 1 was produced by one of them and is reproduced by the other
  (section 8).

What formal-companion stops being is **WikiLean's dependency**. Nothing under
`scripts/pipeline/` or `scripts/articles/` imports it, invokes it, or needs it installed; the
only thing that must agree is the format, and the format is written down in ARTICLES.md
section 3 and checked by two implementations.

## 6. The one vendored piece, and how WikiLean pins it

**Literature Links 1.0.2** — and nothing else.

WikiLean's pin is `wiki/src/vendor/literature-links/provenance.json`:

```
repository  https://github.com/mathlib-initiative/literature-links
tag         v1.0.2
commit      e7eeafb823eb3bc64a8ab2077cd3569f572d459f
version     1.0.2
schema      schema/companion.schema.json
sha256      9387537f21e69dc368357fcc8939fffa3c6846d33ab2b3a3b7c2a20a4350a797
```

The rules:

1. **The pin is the provenance file, and the schema's bytes are checked against it before any
   record is validated.** `site/native_annotations.py` reads the schema from the vendored
   path; `build_store.schema_validator()` compares its sha256 with `provenance.json` and
   refuses the build on a mismatch. `scripts/pipeline/links.py` goes through the same pair, so
   there is one checker and one pin in this repository, not two.
2. **A sealed set records which checker passed it.** The export's report carries
   `links_version` and `links_schema_sha256` from `links.pin()`, so a set can be told from a
   set validated against another release. The seal itself does not carry it: the seal's keys
   are exactly the agreed ones, and adding one is a format change on both sides.
3. **WikiLean does not take formal-companion's copy.** The two happen to be the same release
   at the same commit today, which is why batch 1 reproduces. Formal-companion's unmerged
   `locate/contribute` branch has already moved its vendor to an unreleased `format-2.0`
   branch (`2bb328c`, a different schema sha); WikiLean stays on `v1.0.2` until the version
   it pins is a release, and a set validated against anything else is a different format.
4. **Upgrading the pin is its own change**: a new `provenance.json`, a new
   `companion.schema.json` and `validate.js`, and both the Worker tests and
   `scripts/ci-python.sh` green on the same commit — never a side effect of a pipeline change.
   `scripts/pipeline/test_links.py` asserts the pin's values, so an upgrade fails until it is
   deliberate.
5. **Nothing else is vendored in either direction.** Not `cflib`, not the gate, not the
   prompts, not `corpus.sqlite`'s schema.

## 7. Batch 1 stays valid

Batch 1 is two sealed sets, `tierA-b1a` (SEAL `f1e67e43…`, 5 sources, 768 records) and
`tierA-b1b` (SEAL `23710337…`, 43 sources, 6,815 records), both
`cf-locate-recordset/2`, status rule 3, sourceset `wpm3` at manifest `04abae03…`, universe
`u1` at `12e9eacf…`, skill commit `d85385aa…`, created `2026-11-01T14:25:17Z`.

Why the move changes no published result:

1. **The sets are bytes, and the bytes do not move.** Nothing in this plan rewrites, re-seals
   or re-exports a published set. The re-export of section 8 writes into a scratch directory
   and is compared, never installed.
2. **A seal is a statement about bytes, not about a producer.** `SEAL.json` names the schema,
   the set, the campaign, the universe, the sourceset, the producing commit, the time and
   every file's sha256. None of those changes meaning because a second implementation can also
   write such a file. `skill_commit` on batch 1 is and stays `d85385aa…`, the commit that
   really produced it.
3. **The receipts are content-addressed.** `receipts/<sha256>.json` is named by the sha256 of
   its own bytes, and an absence references it by that sha and the lengths of its two lists.
   1,959 of them are in batch 1; a re-export of the same rows reproduces every name.
4. **The live store is already built from those bytes by WikiLean's own code.** The store's
   `record_set` is the seal's sha256, each article's `records_sha256` is its records file's,
   and the uploader checks every object against `manifest.json`. None of that reads the
   producer. A store built today from batch 1 is byte for byte the store built before this
   work (section 8, test R0).
5. **The feedback rows keep their keys.** `atlas_feedback` rows carry `location_key`,
   `pair_key`, `record_set` and `campaign`. `location_key` is the producer's opaque key, which
   the pipeline copies and never recomputes (ARTICLES.md contract note 4); `pair_key` is
   recomputed, and stage 2 reproduces it on every one of batch 1's 5,571 location records. A
   verdict stays attached to the judgment it was cast on.
6. **The store's contract did not change.** No new schema string, no new store field, no
   change to `build_store.py`. The plane is not touched; `wiki/` is not touched.

## 8. The reproduction tests

All run offline, under the Python 3.12 of `scripts/ci-python.sh`. Batch 1's exports, its
corpora and its runs are **not** committed (public repository, article text): the committed
tests run on synthetic fixtures, and the batch-1 runs are commands an operator runs with the
data under its own path, their results recorded in the report.

| id | stage | what it proves |
|---|---|---|
| R0 | — | `build_store.py` builds batch 1 to the same 114 files before and after this work |
| R1 | 1 | every record of batch 1 validates against the vendored checker, and `links.pin()` is the provenance file |
| R2 | 2 | `passage_key` recomputed on all 7,583 records, `pair_key` on all location records, `bundle_key` on all bundles, each equal to the record's; and equal to `build_store`'s |
| R3 | 3 | `status.derive` equals the stamped status on all 4,285 passages; equals `build_store.derive_status` and the producer's three tables, case for case |
| R4 | 4 | both sets read back; the seal checks; no passage's records disagree; the row count is the passage count |
| R5 | 5 | every one of the 7,583 records rebuilt from its read-back row is byte-identical to the sealed line, under `keys.canonical` |
| R6 | 6 | a re-export of both sets into a scratch directory is byte-identical to the sealed set, file for file, including `SEAL.json` and its sha256 (`f1e67e43…`, `23710337…`) |
| R7 | 11 | a synthetic end-to-end contribute run: publish → claim → a second machine refused → run → results → collect → `verify_submission` accepts |
| R8 | 7 | the head rule gives all 5,791 inventory passage ids and the span-end rule all 5,791 span ends, from the layers alone; all 997 harvested documents of the four corpora re-gate PASS; each of the ten rules fires on a synthetic breaking case |
| R9 | 8 | both `locate-outcomes.*.jsonl` reproduced byte for byte (549 and 5,242 rows) and all three `locate-tally.*.json` on counts, problems, rows, gates, sourceset and universe; those rows through stage 6 re-export both sealed sets byte for byte, SEAL sha256s included |
| R10 | 10 | the harvest reconciles all four corpora to their recorded receipts (names, count, sha manifest, `by_source`, `complete`) and prices each run to the cent; the watchdog replayed over the same envelopes keeps going at twice the spend and drains at half it, and prices the calls that left no priced envelope |
| R11 | 10, 11 | plan → a stub worker → the gate → harvest → the tally, and claim → run → results → collect, both end to end on a synthetic task with no model called |
| R12 | 9a | every one of batch 1's 128 rendered `wpm3` sources re-rendered from its stored `body.html`: `layer.txt`, `text.txt`, `head.txt`, `formulas.json`, `layer_map.json`, `sections.json`, `paragraphs.json`, `finders.json` and `render.json` byte for byte, and each manifest entry's `html_sha256`, `layer_sha256` and `renderer` reproduced |
| R13 | 9a | every one of the 7,583 sealed records' `span_sha256` and capped quote verified against the **re-rendered** layer, and the sourceset's seven-version chain read back — every entry validated, the append-only rule checked at each delta step — reproducing the pin `04abae03…` both seals name |
| R14 | 9b, 9c | WikiLean's own planners re-plan batch 1: all 50 inventory task manifests identical as canonical JSON, and all 556 locate task manifests identical in every document, passage and curated hit (the task **id** differs, by design: WikiLean's carries the run id) |
| R15 | 9d | the whole of `chal-tierA-b1`'s `challenge-plan.json` reproduced from batch 1's own pre-challenge outcome rows: all 13,079 records, every rule, stratum, planned value, conditional mark and task id, and all 351 task manifests |
| R16 | 9b–d | a sourceset → the cut → the retrieval → locate → the gate → harvest → the tally → a challenge plan, end to end on one synthetic article with a stub worker and no model called |

**What R5 and R6 do and do not prove.** The record and the set are rebuilt from the rows that
`readback.py` extracts from the sealed records. Three kinds of value are in play:

- **derived** — recomputed from scratch and compared: every key, the absence's lean-end set,
  the canonical JSON spelling and key order, the record's shape and the locate extension's
  keys at each of its three places, the receipt's sidecar bytes and its name, the seal's file
  list and shas, `universe.json`'s sort order and display-name rule, the per-source record
  order (by span start, then item) and the per-passage location order (by rank, library,
  declaration). A mistake in any of these is a byte difference.
- **carried** — taken from the record and written back: the capped quote, `span_sha256`, the
  note, the confidence, `location_key`, the receipt's queries and candidates. These come from
  the article's text layer or from a model, neither of which is in a sealed set or in this
  repository, so they can be round-tripped but not re-derived. `cut_passage` (the one function
  that makes them from a layer) is tested on synthetic layers instead, against the caps and
  the uniqueness rule.
- **stated** — the seal's pins, given on the command line: `--campaign`, `--created`,
  `--producer-commit`, `--set-id`, the sourceset's id and manifest sha. These are an input to
  any export; the test gives batch 1's.

So R6 is a strong test of the writer and a weak test of the workspace it would normally read.
That is the honest boundary, and it is exactly where stages 8, 9 and 10 sit.

**Fixture tests, for the stages batch 1 cannot reach.** Every model stage is tested on
synthetic fixtures under `scripts/pipeline/fixtures/`: a two-article synthetic record set
(the one `scripts/articles/fixtures/recordset/` already holds, which this pipeline can now
*write* as well as read), a synthetic layer for the cut, and recorded agent answers for the
prompt renderers. No test calls a model; `scripts/ci-python.sh` unsets every credential
variable before it runs.

## 9. Native Mac checks (stage 11)

[CONTRIBUTE-MAC-CHECKS.md](CONTRIBUTE-MAC-CHECKS.md) records the current SDK
execution path, the platform/version evidence and the repeatable manual check.
On 2026-11-07, the complete offline Python suite passed on macOS, and the real
pinned SDK/client handled 24 scripted tool calls against a loopback-only fake
provider. Inside reads/searches/writes succeeded; outside paths and symlinks
revealed no outside files or contents; invalid writes and unlisted shell/Edit
calls were refused. No model or subscription was used by this fixture.

The former seven-question checklist concerned a settings-file/bridge execution
path. Current execution uses guarded SDK options and a runner-owned gate.
The real refetch check also ran: one of the three pinned sources reproduced
exactly; two returned different source bytes at the requested revisions and
were correctly refused. Their packages need fresh source plans. The separate
one-article subscription-usage measurement remains pending. See the linked
check report for article/revision counts and the retained-body control.

## 10. What is not done

- Two of the three real refetched sources need fresh source plans after their
  pinned hashes failed to reproduce. `--stage run` refuses them before any model
  call (`work.check_pins`), and a package that ships its sources' fetched bytes needs
  no refetch. One article's subscription allowance consumption remains unmeasured.
- The declaration-index/search bundle is built and coverage-tested, but controlled
  publication and access still require the operator's licence review and upload.
- The submission endpoint and automatic validation are implemented; see
  [INTAKE.md](INTAKE.md) for deployment status. Work assignment still uses the work
  repository. A claims API and automatic publication remain separately scoped work.
- The optional biography flag (wikinet) remains unported. flags.biography stays
  null; an undetermined flag causes planning rather than skipping.
- Four gate checks remain listed in verify_locate.TODO_CHECKS and printed by
  --self-check. A passing implemented gate does not imply these checks ran.

The three-article paid proof is complete; it is no longer a prerequisite waiting
for its first model call. Its result does not authorize publication, a new paid
run or bypassing the contributor prerequisites above.

## 12. The completed paid proof of stage 9

The signed 2026-11-06 proof used Group homomorphism, Distributive property and
Gradient from batch 1's pinned wpm3 sources. WikiLean re-cut, re-located and
re-challenged them, then compared only passages whose carry-over fate was
unchanged. The producer commit remains b24858ed; later fixes do not relabel
that run.

All **51/51 tasks passed** the gate. Derived status agreed on **172/203
unchanged passages (84.73%)**, above the signed 80% bar. The conservative
total was **$228.83 under the $400 cap**, including coordinator and unpriced
allowances. The own-universe index contained 572,467 declarations across 48
libraries and covered **208/208** baseline declarations before the run.

See [PIPELINE-PROOF-2026-11-06.md](PIPELINE-PROOF-2026-11-06.md) for the
verdict, stage metrics, stop rules, spend accounting and limitations.
Agreement with batch 1 is not mathematical accuracy. No new paid run is
authorized by this report.

## 11. Questions for Jack

1. **One `derive_status` or two?** `build_store.py` and `scripts/pipeline/status.py` both
   implement the three status rules, held together by a parity test (section 3). Consolidate —
   `build_store.py` imports the pipeline's — or keep the store builder self-contained for
   contributors and the intake verifier? *Recommendation:* keep two until stage 8 lands, then
   consolidate in one change with the parity test as the gate.
2. **`skill_commit`.** The seal's field name says "skill". WikiLean's producer is not a skill.
   Rename it `producer_commit` in a future `/3`, or leave it — it is a 40-hex commit of
   whatever produced the set, and renaming is a change on both sides at once. *Recommendation:*
   leave it; note it for `/3`.
3. **Declaration index publication.** The proof's own-universe corpus is now
   converted and coverage-checked: 572,467 declarations, 48 libraries and all
   208 baseline declarations. Source selection no longer blocks the proof.
   The signed R0 destination is a bucket behind short-lived signed URLs, with
   a per-library licence manifest. Operator licence review and publication
   remain required.
4. **Does formal-companion keep its locate pipeline?** The ruling does not say. Two producers
   of one format is a safety margin (section 5) and costs nothing here, but it is two things to
   keep in step. *Recommendation:* keep both; the shared parity tables are the join.
5. **Paid proof completed.** Section 12 and the proof report record its signed
   verdict and conservative spend. Any new prompt-changing run needs its own scope.
6. **Contribute mode's trigger.** Native Mac boundary and offline checks now have
   evidence. Real refetch exposed two old packages needing new source plans;
   subscription usage and controlled bundle access also remain gates before
   inviting a compute contributor.
7. **Consolidating `derive_status` (question 1) is now unblocked.** Stage 8 has landed, which
   was the condition in that recommendation.
8. **The task id.** WikiLean names a locate task `<run>-<source>-<n>` where
   formal-companion names it `loc-<source>-<n>`; it is the one difference left between the
   two sides' task manifests (R14). WikiLean's is the safer name — two runs over one source
   in one root collide under the other, which batch 1's `loc-tierA-b1a` and `loc-tierA-b1b`
   came close to — but it means a document of one producer cannot be dropped into the
   other's root unrenamed. *Recommendation:* keep WikiLean's; nothing published reads a task
   id.
