# WikiLean Development Roadmap

> **Living document.** Produced 2026-06-10 from a full architecture audit (8 investigation
> agents + 2 adversarial verifiers, cross-checked against the codebase). Update statuses
> as work lands; do not re-litigate the binding decisions below without new evidence.

For the current contributor workflow, start at [START-CONTRIBUTING.md](START-CONTRIBUTING.md).
The [status log](#status-log) records completed work; check the live `/api/version`
before treating an older activation record or decision snapshot as production state.

## Waiting on Jack (decision snapshot from 2026-10-17, with later amendments)

Decisions only. Each lists its evidence and the options on the table, with no
recommendation. Remove an item once its decision is recorded below.

1. **P1C: release B and the rollback drill.** All P1C items after release A are unchecked.
   Release B is a new build at current `main`; PR #45 puts that chain at about 5.5 hours.
   Current `main` contains migration 0014, so apply it to D1 first
   (docs/COMPANION-NATIVE.md); the promoter refuses otherwise.
   Because current `main` is not release-neutral relative to `2eb31baa` (it changed
   `brain/tools/semantic_diff.py` and `reproducibility_gate.py`), release A also cannot be
   re-promoted from it after a rollback; roll-forward would use `wrangler rollback` to the
   recorded candidate version. Options: run P1C now, defer it, or drop the drill and rely on
   the documented manual rollback.
2. **Public-release source policy for the live manifest.** The last committed record
   (2026-09-26 queue below) says every private/public source decision is pending. PR #41's
   approval covered private local replay only. Production has served manifest `fa645b2b…`
   since 2026-10-04 with no committed public-policy record. Options: run
   `brain/tools/review_source_policy.py` against it and record the decisions, record an
   explicit exception, or record where an off-repo approval lives.
3. **Curation ADR** ([BRAIN-SQLITE-CURATION-DECISION.md](BRAIN-SQLITE-CURATION-DECISION.md),
   "Status: Proposed", 2026-09-08). Options: accept, revise, or reject.
4. **Brain scope versus the End goal (open question, not yet asked or recorded).** All 30
   PRs merged from 2026-08-29 to 2026-10-08 (#16–#45) are Brain or release work, and the End
   goal below does not mention the Brain. The Bridge report v3.1 (2026-08-18) found that
   tools beat no tools (+27 ± 14 points grounded typecheck, p=0.0004) while the preregistered
   factorial's join effect was null (+3 ± 12 points, p=0.65); it concludes the join's measured
   value is "verification and routing, not content". Remaining Brain phases: P1C, P0-R
   residuals, P2B–P2D, P3A–P3D, Phase 4. Options: amend the End goal to make the Brain and
   agent API a co-equal product, gate Brain P2B–P4 behind written triggers the way the
   product's "P3 — Deferred" items are gated, or continue the plan as written.
5. **User acquisition (open question, not yet asked or recorded).** Every one of the 23 human revisions in the 778 article histories
   (2026-05-29 to 2026-08-06) comes from one account. `/stats` (2026-10-13) shows 0 human
   events in the last 30 days, 0 endorsements, 0 rejections, and 0 patrolled edits. The
   roadmap has no outreach item. Options: add an outreach or announcement item (for example
   to the Lean community or WikiProject Mathematics on Wikidata), or keep the wiki
   unannounced.
6. **newtags on or off (mission op 1).** The 03:10 job was committed on 2026-07-03 and has
   not run as a routine since: `/stats` still shows 7 `new` runs in total (the 2026-08-04
   token memo calls them one-offs), the last `ai-create` revisions are from 2026-07-03, and
   the corpus has been 778 articles since 2026-07-08. The memo treats loading the LaunchAgent
   as an open decision; whether it was ever loaded on the nightly host is not recorded.
   [token_budget.md](token_budget.md) §3 sizes the backlog drain. Options: load the
   LaunchAgent at `WIKILEAN_NEWTAGS_LIMIT` (40 in `nightly.env`), run one supervised batch
   first, or leave it off.
7. **Review cadence.** `WIKILEAN_REVIEW_LIMIT` is 15/night; token_budget.md §4 computes
   ≈26/night for 30-day freshness. No AI review revision has posted since 2026-09-17 (status
   log), so this matters only once reviews post again. Options: 15, ≈26, or another
   value.
8. **Worker-only hotfix path.** Under PR #45's rule, Worker source, `wiki/scripts/`,
   lockfiles and site assets are release-affecting, so any Worker fix (including a cache-key
   bump or the `/about` copy, which still promises human approval of AI proposals on human
   annotations) rides a new release, a fresh P1B, and a promotion. No hotfix path is
   documented. Options: define one, or accept that every Worker change rides a release.
   **Sharper since 2026-11-06:** release R1 opens public editing, so an abuse bug is a
   5.5-hour exposure. R1 ships the `site_settings` write brake as the substitute — one D1
   statement closes every community write surface and every agent write — and the signed
   plan's decision 3 accepts it as that substitute *for those surfaces*. It is not a hotfix
   path for anything else, so this item stays open.
   **Answered 2026-11-13: define one — the code-only release.** Jack approved designing
   a faster path for a website-only change. It is not a lane that skips review: it is
   the full promotion with the Brain rebuild removed, because the frozen release
   production serves is reused byte for byte. Eligibility is decided by
   `site/ops/brain_code_only_release.py` (policy `wikilean.code-only-release-paths/v1`,
   deny-by-default), and the promoter measures the claim rather than trusting it: every
   Brain-owned byte it is about to publish is fetched back from production and must
   match, modulo the selector's `audited_at`. `site/build_brain_page.py` is blocking —
   the `/brain` page is a release artifact — so a change there still takes the full
   path. Commands: `docs/BRAIN-RELEASE-RUNBOOK.md`, "Code-only release". The
   `site_settings` write brake stays the instant lever; this shortens the ~5.5-hour
   exposure for everything else to roughly the 30–45 minutes the evidence phases take.
9. **`annotation_events.actor_type` literal.** AI decisions record `'pipeline'`, not `'ai'`
    (flagged 2026-08-07; binding decisions above). Options: keep `'pipeline'`, or rebuild the
    table to allow `'ai'`.
10. **P2 privacy.** Stop storing better-auth session `ip_address`, and file an IRB exemption
    before any paper (P2 below). Options: do either or both now, or defer until a paper is
    planned.
11. **`WIKILEAN_BRAIN_AGENTS`.** It is 0 in `site/ops/nightly.env` ("OFF until Jack flips
    it"). Options: enable the propose-only agent team, or keep it off.
12. **mathlib4 #42608 (`@[wikidata]` batch 7).** Open since 2026-08-10 and labelled
    `merge-conflict` (last updated 2026-09-28). Upstream contact is human-gated. Options: ask
    a mathlib maintainer to review once the branch is rebuilt, close it, or wait.
13. **Wikifunctions.** The verification project moved to `Deicyde/wikifunctions` on
    2026-07-02 (last push 2026-07-10). The in-repo data pipeline's last change is
    2026-07-05, and `/wikifunctions` still serves. Options: mark it paused, retire it, or
    resume it.
14. **Site queues.** `/stats` (2026-10-13) shows 1 proposal awaiting a human and 2 open reader
    flags. Options: triage them now, or let them wait.
15. **Native companion cutover completed (#64 plus the 2026-11-07 transition work).**
    The release is live and all 778 canonical D1 articles were converted on
    2026-11-08. The full before/after preservation audit passed, and the completed
    browser journal confirms 778 applied with no error. The recorded schedules
    were restored and contributor editing reopened at 09:26:32Z; the maintenance
    window is closed and old slug editing remains off. Citations from canonical
    D1, the private graph source export and runtime autocomplete passed verification.
    The remaining Mathlib-only readers, reverse citations, Brain/catalog reductions, benchmark,
    autocomplete, exports and repair tools now consume native links. Pinned and
    multi-target repairs require explicit per-target review. The schema and
    validator are pinned to Literature Links 1.0.2.
    - docs/COMPANION-NATIVE.md now describes the freeze, copied-snapshot
      rehearsal, admin-session preview/apply path, concurrent-write refusals,
      post-migration audit and guarded per-article rollback. The exact frozen
      release, baseline, fresh P1B and exclusive operator window were recorded
      for this conversion.
    - The 2026-11-07 read-only canonical snapshot and copied application-database
      rehearsal converted all 778 articles without a blocked item. The old cached
      not_applicable report was absent from canonical D1. The rehearsal retained
      all prior history, human annotations, source revisions and exact archives;
      that rehearsal was followed by a fresh frozen-window backup, the live
      conversion and a successful full preservation audit on 2026-11-08. See
      the [activation record](BRAIN-ACTIVATION-2026-11-08.md).
    - A separate declaration-projection audit found 97 legacy mappings with no
      module (80 formalized, 17 partial). Migration now retains their declaration
      as a native Lean target with an optional module. The repeated copied-cohort
      audit preserves all 15,963 per-item declaration targets and review statuses
      across 38,259 items, including all 35 human records. This checks structural
      preservation, not mathematical correctness.
    - Sealed reducer imports are checked against every declared inventory scope.
      Historical source verification retains its reviewed helper closure and
      original legacy annotation semantics; current exports use fresh profiles.
    - Migration retains ambiguous special_case direction and missing Mathlib
      commit pins without inventing a relation, pin or noMatch. Imported native
      records keep their existing relation, version/hash and carrier bases.
    - This structural migration does not authorize the old plane's R2 cutover,
      reopen /:slug editing or ship R2–R6.
16. **The formalization reader at `/articles` (docs/ARTICLES.md).**
    A read-only data plane for the locate pipeline's sealed record sets: a store builder,
    `/articles` pages and APIs behind the R2 binding `ARTICLES` (`wiki/wrangler.jsonc`, a
    private bucket under the proposed name `wikilean-articles`; unbound, every route of the
    plane answers 503), a per-request summary box on the old article pages, and a feedback
    table (migration 0015). Decided on 2026-11-02 (docs/ARTICLES.md §14): R2 with one private
    bucket; uploads by the maintainer from the operator Mac with a token scoped to that
    bucket; the public licence statement; launch without absence feedback. Decided on
    2026-11-05: the reader replaces the old article system and takes `/articles`, and the
    "atlas" name is dropped (it collided with facebookresearch's atlas-lean, which the
    reader's own library universe lists as "Atlas"); release 1 is the rename and the move,
    deleting the old system is later. Decided on 2026-11-05 too: the End-goal amendment is
    ratified and the producer contract notes (§14, item 7) are agreed. Still open there:
    - The bucket's name (§14, item 2): `wikilean-articles` is proposed. Options: confirm it,
      or name another (the binding and its test change with it).
    - Whether the bearer-only feedback export may carry readers' free-text notes. Options:
      keep them, or drop them as the research export does.
    - When to build absence feedback ("this is formalized, here" against a "not found").
      Options: build it next, or later.
    - When to delete the old article system (`/:slug` pages, `home.ts homePage()`, which is
      now unrouted). Options: next, or after the reader has real data.

## End goal (verbatim from Jack)

### Contributor vision

Jack's direction is for WikiLean to become “like a social media site where anybody
can post formalizations.” The reader and Brain should support one contribution
loop: find a statement, contribute its formalization links, and review the evidence.
The current posting surface is passage tags. Self-service pipeline intake is
implemented (deployment status below); a feed and expanded profiles remain further work. Keep the main UI focused on
reading and contributing, with operational detail available on demand.

### End-goal amendment — proposed 2026-10-17, ratified by Jack 2026-11-05

> Determine what parts of WikiProject Mathematics have been formalized in Lean and where,
> then build a knowledge graph from it.

These are Jack's words, recorded 2026-10-17 and ratified 2026-11-05. They are the End goal:
"where" means the library (Mathlib, Lean core and Batteries, TauCeti,
the FormalFrontier libraries and others), the declaration and the commit, and the knowledge
graph is built from those located passages. The first deliverable is the read-only
formalization reader at `/articles` (docs/ARTICLES.md), fed by the formal-companion
skill's locate pipeline.
The three routine operations and the human+AI moderation experiment below serve that goal
rather than define it. The ratification is recorded in the status log (2026-11-05) and closes
Waiting on Jack item 16. Nothing below is deleted; the End goal as stated on
2026-06-10 follows unchanged.

A complete interface mapping Wikipedia statements to their formal implementation in
Mathlib (and eventually CSLib, PhysLib, etc.). Primarily AI-moderated via three routine
operations: **(1)** generate annotations for new articles, **(2)** review previous
articles and correct mistakes, **(3)** update articles as Wikipedia's content changes.
Anyone can donate compute ("token donations": run the script locally on their own
Claude account/API key). Humans can quickly correct errors on the site. The project is
an **experiment in human+AI database moderation** — collecting data about that
interaction is a first-class goal. Clean UI is key.

## Public editing and outside contribution (plan signed 2026-11-06)

Jack signed a plan on 2026-11-06 for opening WikiLean to outside editing: *"just like
wikipedia where anybody can edit and add/change stuff. There can be moderation of course,
but mostly it will be free to edit."* The plan is a working document held outside this
repository; what it **decided**, and what it schedules, is recorded here, because the next
person to pick this up will read these documents and not that one.

**The shape of it.** Community tagging happens on the **formalization reader's overlay**, not
on the old annotation plane: the reader is where batch 1's data is, the producer's
`pair_key` makes a community tag and a pipeline location the same row, and a D1 overlay over
the sealed store needs no change to any existing invariant. The sealed record set is never
written.

**Product direction (Jack, 2026-11-06).** WikiLean should become a place where anybody
can post formalizations, with human and agent identities, visible contributions and
community moderation. R0 and R1 establish the contribution and posting paths. Profiles,
recent changes and trust remain in the later releases below. Self-service intake
was separately requested on 2026-11-09, as recorded below; this direction alone
does not mark the other releases authorised or deployed.

### The releases

| | What | Migrations | State |
|---|---|---|---|
| **R0** | The contributor kit: the start-contributing guide, contribute-mode polish, the Mac checks, measuring what one article costs on a subscription, the submission promoter, publishing the declaration index, and merging the agent-token work. Release-neutral — it ships on merge | PR #126's `0017`, `0018` applied | in progress |
| **R1** | **"Tag this passage."** One release: the overlay's write surface, the merged reader, the abuse controls and the site-wide write brake. [docs/ARTICLES.md section 10a](ARTICLES.md) | `0019` applied | **live (2026-11-08 UTC)**; [activation record](BRAIN-ACTIVATION-2026-11-08.md) |
| **R2** | The wiki furniture: history, diffs, revert open to established editors, recent changes with paging and filters, the article watchlist, overlay edits on profiles | assign at merge | not authorised |
| **R3** | Moderation at scale: trust tiers, page protection, the overlay patrol queue, user-scoped mass revert, the disputed-rows page | assign at merge | not authorised |
| **R4** | Agent accounts in full on the overlay, scoped machine keys, the per-edit research fields, the MCP tool | assign at merge | not authorised |
| **R5** | Intake and claims: submitted record sets verified on the server, the claims API, promotion into overlay rows | `0020` applied for intake; remaining numbers assigned at merge | intake separately authorised on 2026-11-09 and **live (2026-11-10 UTC)**; deployment record below. The claims API authorised on 2026-11-11 (outside contributors, below); promotion remains not authorised |
| **R6** | The long tail, not scheduled: an anonymous suggestion queue, challenge packaging, the overlay research export, folding mature rows back into a published store | — | not scheduled |

The original signing authorised **R0, R1 and the decisions below**. R2–R6 were **not** authorised and
should be re-scoped once R1 has run for a month and there is real data about who turns up
and what they do — except for one ordering, which is signed: the Release 2 cutover of the
old article system waits for R2.

**Separate intake request (Jack, 2026-11-09).** Jack requested self-service pipeline
contributions so his other laptop can submit results without operator intake.
This authorises the R5 submission-and-validation portion implemented in
[PR #168](https://github.com/Deicyde/WikiLean/pull/168). It does not ship the claims
API or publish accepted sets into the overlay or Brain. Migration `0020` is now
assigned to intake; the earlier numbers for unmerged releases were placeholders.

**Outside contributors (Jack, 2026-11-11 to 2026-11-13).** "I want outside contributors
now", and "And I want them to be able to work with internet access." His answers to the
questions that followed, verbatim:

- The declaration index: "Token-gated download (Recommended)". The Worker streams each
  packaged bundle, licence manifest included, from a private R2 bucket to agent-token
  holders. This replaces decision 10's signed URL.
- Work packages: "Build a claims API". Contributors claim a package through WikiLean with
  their agent token, rather than through invitations to a git work repository. This
  authorises R5's claims API. Promotion into overlay rows stays a reviewed operator step
  and is not authorised.
- ATLAS: "Include ATLAS" in the outside bundle, despite the LICENSE line at the u1 pin
  `64c2773f`: "Codebase is not intended for use to train, fine-tune, distill, evaluate, or
  otherwise develop ML models". Each bundle is to carry its libraries' licence texts.
- Who: "Everyone with a token". No invitation list: every live agent token is to be able
  to download and claim, under the caps and levers those routes set.
- Internet: "Open web search or whatever they want. This is like Wikipedia, it is
  anarchic, heterogeneous". The contributor CLI's model call gets web search and fetch
  ([#191](https://github.com/Deicyde/WikiLean/pull/191)); on fetch he chose "Keep fetch
  open, warn".
- A proof run of internet-enabled workers before inviting anyone: "Again, I don't see why
  we need proof runs at all?"
- The challenge (stage 9d): "What's "we run the challenge" mean? Why do we need to run any
  lean code, we're just tagging literature links". For WikiLean's own waves he then chose
  "Waves, no challenge (Recommended)". A set no challenge ran over is sealed with
  `tally.py --unchallenged` ([#183](https://github.com/Deicyde/WikiLean/pull/183)), so
  outside results need neither a challenge run of their own nor R6's challenge packaging.
- QIDs on unchallenged records: "Carry the QID (Recommended)". A subject passage's records
  of an unchallenged run carry the article's Wikidata QID, as a challenged run's do
  (decision B5 still holds it back from a `challenge_pending` record).
- What a work package carries: "Ship HTML in packages (Recommended)". A refetch at the
  pinned revisions reproduced one source of three on 2026-11-07, because Wikipedia renders
  an old revision with today's templates. A package, which now travels through the
  token-gated bucket rather than a git repository, is to carry each source's fetched HTML
  and its candidates, so a contributor renders and retrieves exactly what was planned.
- A licence acknowledgement before the first index download: "No checkbox
  (Recommended)". Each bundle carries its libraries' licence texts, and
  `docs/AGENT-CONTRIBUTIONS.md` quotes ATLAS's line.

**The migration numbering rule, now that one collision has happened:** *a migration number is
claimed by merge order, not by authorship order. A branch that finds its number taken on
`main` renumbers itself before merging; `main` never renumbers.*

### The decisions

| # | Decision | Answer |
|---|---|---|
| 1 | Which plane carries community tagging | the formalization reader's overlay |
| 2 | Anonymous editing | an account is required (two clicks of an OAuth button); an anonymous suggestion queue is an R6 option. IP-attributed editing is refused: migration 0013 scrubbed the last IP hashes and keeping them again would reverse that |
| 3 | The Worker-only hotfix path (Waiting on Jack item 8) | **answered 2026-11-13: define one — the code-only release** (item 8 above; runbook section "Code-only release"). The `site_settings` write brake remains the one-second lever for community and agent writes; the code-only path cuts a website-only release from ~5.5 hours to the evidence phases alone |
| 4 | Does an edit move the published status? | yes — merged by default, with "As published" one click away. Otherwise editing has no visible effect and nobody does it twice |
| 5 | The retirement conflict: the plan copies the old plane's furniture, and that plane is being deleted | **take editing off `/:slug` now** (it has had 23 human revisions ever, from one account), keep the routes read-only, and **cut over only once R2 has given the overlay history, diffs and revert**. Nothing is reversed, only sequenced. R1 does the first half |
| 6 | Revert open to established editors | yes, in R2; patroller-only is a queue with no patrollers |
| 7 | One actor vocabulary across the four the codebase uses | unify on `human`/`agent`, by R4. The overlay's own tables already do; nothing else was renamed in R1 |
| 8 | Who may hold an agent token | keep the self-service minting already shipped, with its caps and its named owner; use the brake rather than a gate if it is abused |
| 9 | Contribute mode's trigger | native Mac boundary and offline checks passed; real refetch matched one of three old packages, so two need new source plans; one-article subscription usage and controlled index access remain. From 2026-11-13 a package is to carry each source's fetched HTML (outside contributors, above), so a contributor will not refetch |
| 10 | Where the declaration index and search corpus are published | **changed 2026-11-11** (outside contributors, above): the Worker is to stream each bundle from a private R2 bucket to agent-token holders, each library's licence texts inside it. Was: a bucket behind a short-lived signed URL, issued per contributor. Not git, under any option |
| 11 | The CC0 agreement | a checkbox at a person's first edit, recorded with a timestamp. **Jack kept the existing wording (2026-11-07)**, version `cc0-1.0/2026-11`; `cc0-1.1/2026-11` then named Brain connections and their notes. The reader's tag routes and pipeline submissions take either (`CC0_ACCEPTED_VERSIONS` — 1.0's words describe their data exactly); the Brain's two text-storing writes take 1.1 only (`CC0_BRAIN_VERSIONS`) and ask a contributor on 1.0 once. Each person accepts at their first edit |
| 12 | Announcement | after R2, not after R1: an announcement into a site with no history or revert is the window decision 5 exists to close |
| 13 | The agent-token work (PR #126) | merge it, then extend it. R1 opens its `agent` role to the two tag routes and keeps every other refusal, the reader's confirm/report included |

### What R1 left for later, deliberately

No history, diff, revert, watchlist or patrol queue on the overlay (R2); no trust-tier table,
page protection, per-article flood cap, open-dispute cap or user-scoped mass revert (R3); no
anonymous suggestion queue (R6). R1's correction model is the Brain overlay's: live on
create, soft delete with a gravestone, and an admin reverts by writing the row back.

Two items of **Waiting on Jack** are now load-bearing on this: item 8 (the hotfix path,
decision 3) and item 5 (announcement, decision 12).

## The central finding

The human+AI loop is currently **severed in four places**:

1. **AI moderation never sees human edits.** Pipeline reads `site/annotations/*.json`
   (disk); humans write only to D1. No D1→disk path exists, so `_preserve_human`
   (batch_annotate.py) has never run against a real human edit.
2. **Human-edited articles are frozen out of AI review forever** —
   `seed-refresh.ts` permanently skips slugs with a `user_id IS NOT NULL` revision.
3. **The review selector self-terminates** — `find_old_articles()` only selects
   pre-v3 articles; nothing records "last reviewed at."
4. **Wikipedia-update tracking is 0% built** — revids pinned forever at four layers
   (local HTML cache, WP_HTML KV, D1 COALESCE, save handler); nothing detects drift.

## Binding architecture decisions (verifier-adjudicated)

These resolved real conflicts between competing proposals. Build each thing **once**:

- **D1-direct pipeline, not disk-canonical.** The pipeline reads via
  `GET /api/article/:slug.json` and writes via bearer-authenticated
  `POST /api/article/:slug` with `expected_version`. Disk files demote to
  cache/backup artifacts. `seed-delta`/`seed-refresh` retire to legacy migration tools.
- **One optimistic-concurrency mechanism.** Field name `base_version`; server returns
  409 + current `{version, annotations}` on mismatch. Same contract for editor and
  pipeline. (Four investigators proposed this independently under different names.)
- **One work table** (`moderation_state`: last_reviewed_at, last_reviewed_version,
  wp_latest_revid, wp_drifted, flag_count, state, proposal) + `GET /api/work` with the
  priority policy in one ORDER BY: **flagged > drifted > human-edited-since-review >
  never-moderated > oldest-reviewed**. (REVISED 2026-06-12 with evidence, per the
  review pass: never-moderated sorts before stale-reviewed — every article already
  carries one pipeline annotation pass, so first-moderation coverage beats re-review;
  the original wording had "new" last. Also: "flagged" means flagged-SINCE-last-review,
  or open flags livelock the queue front; moved/deleted/needs_human states are
  excluded from selection entirely.) No separate `article_updates` table; the
  claim-based `jobs` table is deferred behind the first-real-donor trigger and
  replaces /api/work's internals, not the runner.
- **One runner script** — `site/moderate.py` with subcommands `new | review | wp-update`,
  flags `--auth subscription|api-key` and `--mode trusted|contributor`. No separate
  contrib_runner.py.
- **One bearer scheme.** Start with a single `PIPELINE_TOKEN` Worker secret checked in
  `getUser` (single auth seam, auth.ts). Graduate to an `api_tokens` table with a
  `scope` column when a second token-holder exists.
- **One status enum**, defined once and imported by wrap.ts, the save validator, and
  any future gauntlet: `{formalized, partial, not_formalized}` now; `rejected`
  (human-deletion tombstones) is added **in the same patch** that ships tombstones +
  the wrap-skip, never separately.
- **One revid policy (the most important invariant in the system):**
  `articles.revid` advances **only atomically with a re-anchored annotations payload**.
  Stale-but-consistent is the product guarantee. `latest_revid` /
  `last_upstream_check` columns may be written freely (they never bump `version` and
  the staleness UI is injected per-request, never baked into the cached base page).
- **One Mathlib decl index artifact** (~300k names from doc-gen4 declaration-data):
  sharded static files consumed by editor autocomplete AND server-side
  hallucinated-decl validation. The current mathlib-index.json (4,598 self-bootstrapped
  decls) is an autocomplete boost tier, not an oracle.
- **Token donations: never take custody of keys.** Local runner with the donor's own
  key/subscription is v1. The safe "donate a key" is a GitHub Actions fork template
  (key lives in the donor's fork secrets). Claude subscription credentials are
  categorically un-donatable. No server-side key vault, ever, unless demand forces a
  re-evaluation priced as a major ongoing security commitment.
- **Attribution lives at revision level** (`revisions.kind` + `meta` JSON), never in
  the annotation-level provenance enum — `_preserve_human` and the PRIORITY ladder do
  exact string matching on `human`/`ai-moderated`/`ai`.
- **Human-at-boundaries decision policy (RATIFIED 2026-08-06, supersedes the
  human-gate on intra-site proposals).** Jack, verbatim: "I think humans need to
  come in only for adding cross-refs between sites where one site only allows
  human edits. e.g. Mathlib, Wikipedia." Confirmed via explicit prompt, both
  parts: (1) AI decides ALL pending proposals in WikiLean's own D1 — including
  those targeting provenance:'human' annotations, which flip to 'ai-moderated'
  when AI-changed (attribution is NEVER laundered: AI decisions record
  actorType 'ai', distinct revision kind, never mint 'human'); (2) the nightly
  auto-decides unattended (WIKILEAN_AUTO_DECIDE=1) via a deterministic resolver.
  Humans remain the gate ONLY where WikiLean pushes into human-edited systems
  (mathlib4 PRs, Wikidata submissions, Wikipedia). findLostHuman's 422 on bot
  SAVES survives as an anti-clobber guard, not a policy gate — deliberate
  change flows through the decide path. Companion policy, same date:
  proof_wanted stubs badge 'partial' ('formalized' alone is an overclaim).
  BUILT 2026-08-07 (bearer decide path + GET /api/proposals +
  site/resolve_proposals.py + nightly WIKILEAN_AUTO_DECIDE + stats v5).
  *Implementation note on the letter of (1):* annotation_events.actor_type is
  constrained by migration 0005 to {'human','pipeline'} — AI decisions record
  the schema's existing AI-actor value **'pipeline'** (the same label every
  bot save already carries), with the channel separated by revision kind
  `proposal-decided-ai` + proposals.decided_by. Recording literally 'ai'
  would need a D1 table rebuild to relabel a synonym; flagged to Jack
  2026-08-07 — say the word if the literal enum value matters.
- *Superseded by the native companion direction below: D1 `schema_version` 4 now
  means native Literature Links work items, where several formal ends are several
  links.* **Schema v4 (multi-library `formalizations[]`) is deferred** and must be **bundled
  into the annotation-ID backfill migration** (one corpus rewrite, not two). Written
  trigger: CSLib covers a typical undergrad algorithms course. Wikidata property
  proposal stays Mathlib-only (one external-ID property per library is the Wikidata
  convention).

### Native companion direction (2026-10-06)

Jack requests that WikiLean store Literature Links records natively rather than
maintain a permanent conversion/export layer. The target link representation is
the shared Literature Links record; the earlier deferred `formalizations[]`
proposal is not an additional authoritative representation to build alongside it.
`docs/COMPANION-NATIVE.md` is the runbook for the storage, editor, pipeline,
history and renderer changes and for the copied-database cutover.

Each link is one Literature Links 1.0 record. A work item with no formal end
keeps its source selections in its `unlinked` list, and they leave WikiLean as
records with `"object": []`.

---

## Brain authority, storage, and release

The binding design is [`docs/BRAIN-ARCHITECTURE.plan.md`](BRAIN-ARCHITECTURE.plan.md).
The Brain keeps separate representations for separate jobs: reviewed Git authority and
sealed source transitions; deterministic JSONL compatibility exports; an immutable,
generated SQLite projection for complete offline queries; static release-qualified
cell shards for bounded public reads; and a release-pinned D1 overlay for immediate
community edits. SQLite, D1, static assets, and any future PostgreSQL projection are
never independent semantic writers.

- [x] **Indexed local SQLite projection** — landed 2026-08-28. Atomic rebuild,
  JSONL parity/freshness checks, cells, organ ownership, synapses, and indexed
  endpoint traversal are implemented; JSONL remains reviewable interchange.
- [x] **Phase 0 contracts** — canonical encoding/logical roots, reducer-input
  inventory, source/offline-pack schemas, release/attestation schemas, offline
  verification runner, and semantic snapshot diff landed 2026-08-29.
- [ ] **Finish Phase 0 reproducibility (P0-R below)** — seal real source manifests/objects,
  eliminate ambient checkout/mtime/cache identity from authoritative reduction,
  and prove two network-disabled clean-room builds produce the same logical roots.
- [x] **Phase 1 immutable-release implementation** — implemented 2026-08-31;
  the SQLite stack and subsequent PRs #32–#34 are merged as of 2026-09-21.
  Graph, SQLite, cells, frontier, shards, traces, xrefs, and the Brain page now
  freeze under one release ID; Worker reads and cursors are release-qualified;
  independent verification checks full closure; public staging retains current
  and previous immutable namespaces plus byte-identical compatibility aliases;
  release-aware canaries are wired. Deployment remains explicitly gated, and
  rollback is manual-only because Wrangler exposes no compare-and-swap primitive.
- [ ] **Phase 1 production activation and rollback drill (P1A–P1C below)** — review one shadow
  result, enable one production release from a clean `main`, measure CDN/isolate
  convergence, deliberately exercise the documented rollback path, and record
  the observed recovery time before claiming a rollback SLO. **Release A promoted
  2026-10-04** ([activation record](BRAIN-ACTIVATION-2026-10-04.md)). Its attempt was
  reconciled on 2026-10-08; release B and the rollback drill are not done.
- [x] **SQLite v2 hardening** — landed 2026-08-31. Stable base/projection/release
  identities, distinct logical and raw-file digests, pinned-source/race checks,
  durable atomic publication, persisted planner statistics, indexed bounded
  endpoint probes, streamed release verification, and machine-readable
  performance/resource metrics are implemented.
- [ ] **Phase 2 Git authority (P2A–P2D below)** — immutable curated changesets and reviewed source
  transitions, first-parent/CAS validation, semantic migrations, deterministic
  replay, and a reviewed genesis import. Do not expand deterministic source facts
  into one Git operation per edge.
- [ ] **Phase 3 release-pinned D1 overlay (P3A–P3D below)** — append-only operations and decisions,
  stable assertion IDs/tombstones, monotonic sequences, deterministic rebase,
  exactly-once promotion receipts, compatible rollback generations, and proven
  backup RPO/RTO.
- [ ] **Phase 4 generated-artifact retirement from Git** — publish generated
  JSONL/SQLite/shards as immutable release artifacts while retaining reproducible
  compatibility-export commands.

### All of TauCeti, served from D1 (plan 2026-11-08)

Every TauCeti declaration (about 311k; the live Brain has 7,860) gets its own cell, which
outgrows static files, so the Brain moves to a D1 database read by bounded queries. Rows are
keyed by serving dataset, so a release with unchanged Brain tables imports nothing.
Plan: [`docs/BRAIN-TAUCETI.md`](BRAIN-TAUCETI.md); read layer:
[`docs/BRAIN-D1.md`](BRAIN-D1.md); tracking: #152. Jack's decisions:
- Storage (2026-11-06): "Sure take them out of git. The data should really live on our
  CloudFlare SQLite database."
- Search and explorer (2026-11-06): "Whatever you think would be most useful for humans and
  agents." / "I like the current explorer, but I'm open to improving it if you have ideas."
- Layout (2026-11-06): "Yes this bubble idea sounds very cool to me I love it."
- Database (2026-11-06): Workers Paid (#135), and "I think one shared database is best".
- Row keying (2026-11-08): Jack chose rows keyed by serving dataset over rows keyed by release.
- Replay (2026-11-08): asked whether D1 releases should be compatibility-only until the replay
  tools learn the D1 layout, Jack answered "Whatever is better long-term." So the replay tools
  learn the D1 layout before the cutover.

State (2026-11-08): step 1 (the serving database builder) is open as #153 and the layout PR
#137 is open. Next: the D1 probe #150 runs on the operator Mac; merging #137 is Jack's call.

### Current Brain execution queue (updated 2026-10-13)

**Production state (2026-10-13).** Since 2026-10-04 the selector has named release
`sha256:8305822b…` (manifest `fa645b2b…`, profile `brain-offline-replay-v1`, authority
`2eb31baa`, offline pack `sha256:294b1fc7…`); the [activation record](BRAIN-ACTIVATION-2026-10-04.md)
has the full IDs. Most of the 2026-09-26 "immediate queue" below was worked through in PRs
#35–#43: the inventory landed and the baseline was frozen, the seven-stage legacy baseline ran
(PR #41: every difference was provenance representation), the private replay gate passed
(PR #43), and the release was built at `2eb31baa` from a new pack (`294b1fc7…`) and promoted.
No refresh of the exact-ID private policy decisions is recorded.
The promoter's canary failed on `/brain` because Cloudflare Web Analytics injects a script into
`text/html` responses (fixed in PR #44). The attempt was journaled `manual_intervention_required`
and reconciled on 2026-10-08 (`deployed_reconciled`), so no incomplete attempt blocks the next
promotion.

**Immediate queue:** (1) copy the remaining journal-only values into the activation record;
(2) decide P1C (release B is a new build at current `main`); (3) record the public-release source-policy decision
for the live manifest; (4) decide what produces the next replay release. The nightly still
freezes the compatibility profile, so the Brain data and its search indexes stay frozen at
this release's inputs until then.

The paragraphs from here to the P1A heading are the 2026-09-26 record, kept as history; their
"production selector absent" statements predate the promotion. P1A–P1C below are current.

The 2026-09-26 operational checkpoint is
[`BRAIN-SQLITE-HANDOFF-2026-09-26.md`](archive/BRAIN-SQLITE-HANDOFF-2026-09-26.md), with the
retained pack/source details in the [September 23 handoff](archive/BRAIN-SQLITE-HANDOFF-2026-09-23.md).
The SQLite stack and PRs #32–#34 merged on 2026-09-21. Earlier handoffs and the
[review map](archive/BRAIN-SQLITE-PR-REVIEW.md) preserve implementation history; their missing-store,
pending-merge, live-process, and quota instructions are no longer the current queue.

The September 26 continuation fixes a publication mismatch: the verified replay
producer emits `brain-offline-replay-v1`, while public staging previously accepted
only `brain-current-v1`. Staging now validates both profiles with shared Python/TypeScript
conformance cases, preserves replay bindings and exact manifest bytes, and retains
the independent full-release verification gates. PR #35's prepared 2,699-file public
inventory was rehashed and its required payload/index closure rechecked. On 2026-09-26
production still served the August 28 snapshot with no release selector. Full-corpus
execution remains pending storage, final-commit binding, and the recorded source-policy
and semantic decisions.

The original Mac's private evidence store was recovered. New work under
`/Users/jack/.local/share/wikilean-migration/completion-20260923` preserves the old captures
and drafts. Kerodon and replacement OpenAlex evidence independently verify, the final
proposal/fold generation was regenerated, and the corrected candidate covers **113 Brain
sources and all 43 input groups**. The initial 114-source plan's evidence verifier checked
**84 acquisition receipts, 108 normalization lineages, and 9,944 request preimages**.
Its full compiler later rejected one source used only by separate search indexes;
`candidate-04` removes exactly that unbound entry and preserves its retained data/indexes.
The corrected candidate has now compiled into the first real v3 pack and passed a
separate full verification: **113 sources, 80,128 distinct source objects, 90,410 files,
and 7,408,247,678 bytes**, pack ID `sha256:5fa8e3d5ed91db4b0615696d6a3ff7e0d8e25619b821c6e6283ca6bccb621d74`.
Its 43 bindings, 83 receipts, 107 lineages, and 9,940 request preimages verify.
This is retained technical evidence, not approved authority or a completed replay.

The native Linux runtime for `7627ccba` passed strict sandbox and runtime checks; its legacy
bootstrap probe remains a fixture. The complete non-Brain asset tree is prepared privately
(2,699 files, 96.3 MB), including three pinned search-index families. Its exact inventory is
prepared for review at `wiki/public-asset-source-attestation.json`; freeze awaits the
reviewed main commit. An actual-content audit checked every generated row and found no
private paths or credential patterns; the exported mathematical fields are identifiers,
titles, links, and edges. Cloudflare's exact read-only status/history checks passed, while the
production selector still returns 404. No production mutation occurred. Source-policy review
covers all 114 sources in 19 families; every private/public decision remains pending.
The official pack-bound private-policy draft independently verified the actual pack and
matches all 113 Brain sources to that matrix; MathNetwork remains separately pending for
the premise index. No approval was inferred from either successful verification.

Candidate `candidate-03` passed structural/control/evidence preflight, with all 15
required inputs present. The initial capacity check failed at 1.7 GiB free. Stopping the
idle migration VM recovered enough headroom for a fresh preflight to report
`compile_ready: true`; full-pack compilation then caught the unused-source error. Its
temporary output was cleaned, and the independently checked `candidate-04` succeeded on
retry. A preflight regression check now catches unbound sources before corpus copying.
The corrected normative preflight passed with zero compilation blockers and an estimated
7.92 GiB compiler peak. The fix passed all 90 local Python checks and every hosted CI job.
Replay needs additional storage beyond compilation. Source/publication readiness remains false;
source policies are still restricted.

**Immediate queue as of 2026-09-26** (items 1, 2, 4 and 5 done per PRs #35–#43; item 3's new
pack was used, but no policy refresh is recorded): (1) provide native replay storage headroom: 30 GiB free on the host
after pack creation and 25 GiB in the guest is the recorded operational allowance;
(2) review/land the tested code and prepared asset inventory as main commit C, then freeze
the unchanged non-Brain tree against C; (3) rebind/qualify the runtime and independently
verify the final C-bound pack, refreshing exact-ID private policy decisions;
(4) run the seven-stage same-input legacy baseline and obtain its semantic/provenance/graph
decisions; (5) run two actual isolated candidate builds and review/finalize reproducibility
evidence before separate P1B/P1C work. Direct non-Brain assembly has no bootstrap Brain
release prerequisite, so establish C before those expensive final runs. Later findings
that change code/assets still require a new C and the affected evidence to be repeated.

P1B evidence and P1C activation/rollback remain separate reviewed operations from clean
`main`. No candidate, fixture, index build, merge, or runtime descriptor supplies production
approval. P2B and later remain blocked on P0-R; Phase 3 follows the reviewed Phase 2 genesis.

#### P1A — exact frozen-release promotion `[IMPLEMENTED 2026-09-02; USED 2026-10-04]`

- [x] Add `site/ops/brain-promote-release.sh <release-id> --release-root <absolute-path>`,
  where `<release-id>` is the complete `sha256:<64hex>` identity. It must never run
  ingest or reduction: verify the named immutable release, require its recorded authority
  commit to equal a clean `main` HEAD, retain the exact live release, stage the named
  current/previous pair, run Worker checks, fence production as
  status A → selector A → status A, deploy once, and canary the requested release ID.
  Run promotion from a separate clean checkout/worktree at the release's authority commit
  and read the candidate through an explicit read-only release-root/store path produced by
  the isolated build. Do not weaken the clean-tree gate by ignoring generated dirtiness.
  Require a separately frozen, content-addressed non-Brain public-asset baseline, and deploy
  only the sealed dry-run Worker bundle plus the sealed external asset tree. Provide a
  no-mutation `--dry-run` that executes all local checks, live transport preflight,
  read-only Wrangler identity/status/history calls, and Wrangler's local no-upload compile
  validation, but never invokes a mutating deploy or rollback.
- [x] Write a crash-safe append-only deployment journal. Before any mutating Wrangler call,
  fsync an intent record containing the attempt ID, requested/prior release IDs, authority
  commit, and predeploy Worker version. Append immutable invocation, deploy-result, canary,
  reconciliation, and final-state records linked to that attempt; a derived summary may be generated but
  never overwrites evidence.
  Require an absolute `WIKILEAN_BRAIN_RECEIPT_DIR` outside the checkout and gitignored
  `site/out`; fail if it is unset or unwritable, never garbage-collect it automatically,
  include it in host backups, and attach the event-chain hash to the rollout review. On
  startup, refuse another mutation until every incomplete attempt is reconciled against
  live Wrangler and selector state.
- [x] Fix Python TLS trust for the canary using a maintained CA source (`truststore` or
  `certifi`); never disable certificate verification. Run a transport preflight with the
  same opener before invoking Wrangler. HTTP 200 proves the normal path. A missing selector
  is admitted during P1B dry-run only with `--allow-first-deploy-without-selector` and no
  approval string. P1C execution additionally requires Jack's approval for that exact
  release and window; the approval and exception are fsynced in the intent journal before
  mutation. TLS, DNS, and timeout failures fail closed.
- [x] Add failure-injection tests for exact-ID mismatch, dirty/wrong Git authority,
  unattested public bytes, incomplete index families, selector/version races, Wrangler
  returning nonzero after a possible remote commit, interrupted child-process cleanup,
  malformed or unwritable journals, crash/SIGKILL after Wrangler, first-deploy flag misuse,
  canary timeout, and uncertain-command reconciliation.

**Done when:** a reviewed shadow release can be promoted without rebuilding, the requested,
staged, deployed, and canaried release IDs are identical, and every attempt either has a
complete immutable event chain or is detected and reconciled before any later mutation.
Keep deployment disabled through P1B and until the explicit P1C approval window. Automatic
rollback is not implemented; recovery is manual and independently approved. The legacy
`WIKILEAN_BRAIN_DEPLOY=1` nightly path and its deployment code are deleted because it rebuilt
before deployment.

#### P1B — activation evidence bundle `[BUNDLE STEPS DONE FOR RELEASE A, 2026-10-04]`

At `2eb31baa`, the promoter refuses `--execute` without a verified activation bundle
(`execution requires --activation-bundle-id …`), so the 2026-10-04 promotion implies the
bundle steps below ran for release A; those boxes are checked. The promotion does not show
who authorized the host context or how it was provisioned, so those two boxes stay open
until the journal is read. The bundle, baseline and dry-run IDs and the approval texts are in
the operator journal, not in Git (activation record, "Operator must fill").

- [x] Implement `site/ops/brain_activation_ci.py`. It runs the exact `npm ci`,
  `npm run test:ci`, and `PYTHON=<selected> ./scripts/ci-python.sh` gates in the clean
  promotion checkout, checks Node 22/Python 3.12 and Git authority before and after,
  strips inherited credentials and Git overrides, and emits canonical
  `wikilean.brain-activation-ci/v3` evidence with complete command output and exact Node
  executable identity.
- [x] Implement `site/ops/brain_activation_bundle.py context|freeze|verify`. The immutable
  bundle contains exactly 11 evidence files, validates their identities and external
  worktree/artifact roots before freezing, generates fresh CI evidence in-process using
  explicit absolute Git/Node/npm/Python paths with caller `PATH` discarded, and freezes a
  fresh fixed-setting SQLite measurement. It remains independently verifiable after the
  mutable build context is gone when retained with its required content-addressed promoter
  companion root. Its semantic comparison requires an externally supplied prior
  release ID, rejects candidate self-comparison, and requires
  `wikilean.semantic-diff/v3` coverage of all seven compatibility paths: nodes, both edge
  streams, cells, synapses, frontier rows, and the frontier graph.
- [x] Make promoter dry-run evidence durable and inspectable. With
  `--retain-dry-run-store`, the no-mutation path atomically freezes the exact sealed public
  tree, Worker bundle, Wrangler config, and raw selector/status/history bodies in an
  external content-addressed read-only root; the activation freezer re-verifies those
  bytes before and immediately before publication. Verification also proves the complete
  retained non-Brain public file closure equals the immutable baseline and refuses to pass
  if this companion root is unavailable.
- [x] **P1A merge prerequisite:** the final Phase 1/P1A tooling was reviewed and merged
  onto `main` in PR #32. This did not authorize a production activation.
- [ ] **Jack host-context prerequisite:** authorize the read-only Mathlib checkout, reviewed
  canonical Wikidata observation plan plus its SHA-256, and Git/Node/npm/Python executable
  paths used by the launch job.
- [ ] Provision and verify those paths plus gitignored `site/ops/nightly.local.env` in the
  same launch context used by the job, including the external retained-dry-run and
  activation-bundle stores and the approved absolute Git/Node/npm/Python executables. Keep
  agents and deploy disabled.
- [x] At the reviewed tip, run activation-bundle `freeze` from the clean promotion
  checkout with the approved Git, Node, npm, and Python executables. The freezer itself
  executes and retains the exact Worker and Python CI evidence; standalone or hand-written
  summaries are not freeze inputs.
- [x] Run the shadow nightly in an isolated build worktree/output context so its
  timestamp-bearing generated files cannot dirty the clean promotion checkout.
- [x] Build all non-Brain Worker assets once (including declaration/suffix/premise indexes
  and shell files generated by `site/export_wikidata_rdf.py` followed by
  `site/build_static_pages.py`), render `brain_public_baseline.py attest` into the fixed
  `wiki/public-asset-source-attestation.json`, review and commit that exact inventory, then
  freeze the unchanged ignored public tree against the resulting authority commit. Never
  rebuild the timestamp-bearing indexes between attestation and freeze. Record the exact
  baseline ID/root beside the exact Brain release ID/root, and verify the promoter's
  baseline-aware canary samples every required family.
  The three index families were generated and independently checked from pinned inputs on
  2026-09-23. An explicit verified D1 membership mode now removes the concepts export's
  dependency on ignored rendered article files. The complete 2,699-file tree and canonical
  attestation are now prepared and independently checked, including an audit of actual
  public fields and source provenance. The inventory landed in `ba40b9f6` (PR #35) and is
  tracked at the release authority `2eb31baa`; the baseline was frozen for release A (ID in
  the journal; PR #44 cites `sha256:0ee63469…`).
  A bootstrap Brain release is unnecessary for this direct non-Brain assembly.
- [x] Freeze or identify a complete trusted semantic pre-activation comparison bundle, and
  store the release/store/public metrics plus JSON from this command:

  ```bash
  "${WIKILEAN_PYTHON:-.venv/bin/python3}" brain/tools/semantic_diff.py \
    --from <baseline-release-root-or-manifest> \
    --to <candidate-release-root-or-manifest> \
    > <review-bundle>/semantic-diff.json
  ```

  The semantic report (`semantic-diff/v3` since PR #45; release A's bundle used v2) must
  completely compare the seven compatibility paths:
  `nodes.jsonl`, `edges.jsonl`, `edges_links.jsonl`, `cells.jsonl`, `synapses.jsonl`,
  `frontier.jsonl`, and `frontier_graph.json`. The activation bundle separately verifies
  the complete candidate/baseline release manifests, including SQLite and release-coupled
  static artifacts. A sealed `brain/data` comparison is partial supplemental evidence only;
  it cannot satisfy activation-bundle freeze or P0-R semantic parity.
- [x] Run the exact promoter through local verification and transport dry-run with
  `--retain-dry-run-store`, adding `--allow-first-deploy-without-selector` only while the
  production selector is absent. P1B dry-run forbids a first-deploy approval string. Review
  its proposed intent and retain the referenced content-addressed execution-artifact root
  without invoking a mutating Wrangler command.
- [x] Generate the verified two-worktree context, assemble all 11 evidence files, freeze
  them under `WIKILEAN_BRAIN_ACTIVATION_BUNDLE_STORE`, and independently run
  `brain_activation_bundle.py verify` with both the expected bundle ID and reviewed prior
  release ID on the resulting immutable bundle.

**Done when:** exact release A and its complete two-root review set (activation bundle plus
the referenced retained promoter artifacts) are ready, all automated checks pass, and
production has not changed.

#### P1C — production activation and rollback drill `[JACK GATE; RELEASE A PROMOTED 2026-10-04]`

- [ ] Jack approves the exact release A ID, manifest digest, baseline and activation-bundle
  IDs/roots, exclusive deployment window, journal location, and (only if applicable) the
  first-deploy missing-selector exception. This approval is supplied only at execution,
  after P1B review, and is fsynced before Wrangler can mutate production. **Pending the
  journal:** the 2026-10-04 promotion ran, and at `2eb31baa` execution requires a non-empty
  `--approval-note` and `--first-deploy-approval`, but their text, the window and the journal
  location are journal items (activation record).
- [ ] Promote release A through the manual-only recovery path and record end-to-end canary
  convergence. A first compatibility deployment does not by itself prove rollback.
  **PARTIAL:** release A was promoted on 2026-10-04, but the promoter's canary failed on
  `/brain` (Web Analytics injection, fixed in PR #44), and no convergence time was recorded.
  The attempt was reconciled on 2026-10-08: its `final_state` is `deployed_reconciled`, which
  the promoter records only after the candidate's release canary passes.
- [ ] Build and review exact release B. Jack separately approves B's exact ID and promotion
  window before it is promoted.
- [ ] Jack separately approves the rollback action/window; manually roll B back to the
  Worker A version/release pair recorded before B, canary A, and record convergence.
- [ ] Jack chooses and approves the final A-or-B state before any final mutation. Roll
  forward only with the already-recorded
  Worker B version or the exact frozen release B; never rerun the nightly and accidentally
  introduce an unreviewed release C.
- [ ] Keep unattended deployment off until P0-R is complete and the drill evidence has
  been reviewed. Installing the LaunchAgent in shadow-only mode is safe after host setup.

**Done when:** two release-qualified versions have been exercised in production, rollback
and roll-forward both converge across selector, page, REST, MCP, cursor, and alias checks,
and the measured recovery time is recorded. Production changes always require Jack's
explicit approval.

#### P0-R — sealed inputs and deterministic clean-room replay `[PRIMARY ENGINEERING]`

- [x] **Evolve the contracts explicitly.** Added new, versioned source-manifest,
  offline-pack, reducer-input-inventory, and build-attestation contracts rather than
  loosening v1 in place. The v2 contracts represent raw plus normalized source objects,
  curated Git trees, the complete multi-file reducer DAG, `offline_pack_id`,
  `source_set_root`, and required-versus-absent optional inputs. The v2 document shapes are
  validation-ready and the fixture replay path is implemented. The v2 fixture path remains
  supported. The first real v3 pack is now compiled and independently verified. A
  full-corpus replay release (`brain-offline-replay-v1`, pack `294b1fc7…`) has served
  production since 2026-10-04; this box's remaining items are unchanged. The v1 compatibility profile remains
  available for legacy comparison.
- [x] **Repair declared input-inventory closure.** Replaced the ineffective Python brace glob
  `catalog/data/external/*_{pages,links}.jsonl` with explicit page/link patterns; added
  consumed `brain/data/discovery_rejected.jsonl`, optional
  `catalog/data/tauceti_links.jsonl`, and reducer code `brain/layout.py`; represented the
  external Mathlib tree explicitly; distinguished required inputs from deliberately absent
  optional inputs.
- [ ] **Separate acquisition from replay.** Network-enabled acquisition, including
  Wikidata checks used by `fold_proposals.py`, ends by sealing normalized/folded objects.
  The authoritative full-DAG replay begins after that boundary and performs no network or
  live D1 reads.
  - [x] Define canonical `acquisition-receipt/v1` and `normalization-lineage/v1`
    evidence: canonical query-free upstream URI plus hashed request parameters, native pin,
    acquisition time, tool identity, complete fail-closed request-set status,
    origin-tagged receipt/parent-manifest inputs, normalization configuration, and output
    hashes. Required audit timestamps are excluded from logical evidence identities. The
    Python validator is normative for semantic constraints JSON Schema cannot express.
  - [x] Add explicit source-manifest/offline-pack/source-plan v3 contracts that require and
    seal validated receipt/lineage documents and request-parameter preimages for non-Git
    sources. Do not silently tighten v2, and do not synthesize evidence from incomplete
    historical metadata. The validators enforce exact evidence closure, raw/normalized
    coherence, request-preimage coverage, and parent-manifest DAG semantics while keeping
    receipt audit clocks out of logical source identities.
  - [x] Integrate v3 plans through the compiler, bounded preflight, workspace preparation,
    and replay dispatch. Keep v1-plan→v2-pack byte compatibility unchanged; require evidence
    tampering to fail before workspace materialization or reducer execution. The v1 fixture
    retains its exact golden pack identity; v3 compilation copies/deduplicates the evidence
    closure, preflight derives freshness from validated receipts, and replay re-verifies the
    full pack before staging or execution.
  - [x] Carry the initially dispatched `offline_pack_id` into preparation as an additional
    same-schema path-swap fence. Current preparation still fully verifies whichever v2/v3
    pack is present; dispatch now binds both the expected schema and exact pack identity.
  - [x] Make external `*_pages.jsonl` + `*_links.jsonl` publication
    generation-coherent. New writes share a semantic generation, serialize publishers,
    retain a hard-linked prior generation behind a durable journal, recover after caught
    failures or `SIGKILL`, and make build/fold/agent/acceptance readers reject mixed,
    orphaned, malformed, or unregistered bound inputs. Legacy unsealed pairs remain a
    migration compatibility path, not authority evidence.
  - [ ] Acquire D1 annotations/community rows from one consistent export or snapshot rather
    than separate live queries, then issue receipts before normalization.
    - [x] Implement the sealed acquisition command: one read-only ordered statement covers
      articles, all community edges including tombstones, community nodes, row counts, and
      exact schema columns. It binds the production account/database UUID, checked-in
      request preimage, pinned Wrangler/Node closure, and sanitized environment; publishes
      a private content-addressed bundle with clock-free normalized bytes plus validated
      acquisition receipt and normalization lineage. The logical receipt/lineage IDs stay
      clock-free, while the directory identity binds their exact audit-bearing bytes so a
      later unchanged read cannot silently inherit an older observation time. Hermetic tests
      cover malformed, truncated, duplicate, reordered, concurrent, hostile-target,
      freshness, and real `SIGKILL` cases. No remote query was run while landing this tool.
    - [x] Make community graduation consume only an explicitly supplied, independently
      verified sealed bundle. The harvester has no live-query or fixture path, validates
      the complete edge/node/tombstone generation, and nightly execution is disabled unless
      an operator configures an absolute bundle directory.
    - [x] Make the annotation cache mirror consume only an explicitly supplied, independently
      verified sealed bundle. It stages an exact D1 article generation, preserves exact JSON
      numbers, atomically swaps the complete cache, and moves disk-only sidecars into an
      ignored, non-authoritative recovery quarantine. The retired `pull-annotations.ts`
      live-query path no longer exists.
    - [x] Capture and independently verify a fresh canonical production bundle. The
      2026-09-08 read captured 778 articles and zero community edges/nodes; the private
      bundle and receipt/lineage identities are recorded in
      `docs/archive/BRAIN-SQLITE-CONTINUATION-2026-09-08.md`. It performed no production writes.
    - [x] Bind the retained receipt/lineage and exact normalized annotation/community
      outputs into the complete private candidate source plan on 2026-09-23. The exporter
      preserves original capture evidence and derives sidecars without ambient cache
      metadata. Historical bundles remain verifiable through exact reviewed tool generations.
    - [ ] Before materially larger D1 corpora, replace full-response/full-cache cloning with
      bounded streaming or incremental staging, report safely removable post-crash sibling
      generations, and strengthen bootstrap executable discovery beyond the currently
      digest-bound operator `PATH`. Add versioned verifier profiles only if old bundle
      generations need long-term compatibility.
  - [x] Separate proposal-fold Wikidata acquisition from folding. `fold_proposals.py`
    deterministically emits the exact canonical unknown-QID plan, performs no network I/O,
    and accepts only an explicit absolute bundle whose independently verified request set
    exactly equals the current plan. The isolated acquirer preserves request preimages and
    the complete response/bisection transcript, validates redirects and missing identities,
    seals normalized entities plus receipt/lineage evidence, and publishes by atomic
    no-replace rename into a private content-addressed store. Logical receipt/lineage IDs are
    clock-free, while the bundle target binds the exact audit-bearing evidence generation.
    Failures preserve every fold output byte.
  - [x] Version the proposal/fold exporter to generation 2 and canonicalize every zero-byte
    raw, normalized, and support object as `application/octet-stream`. Historical generation
    1 profiles and exports remain exactly verifiable, while generation 2 removes the retained
    fold's NDJSON/octet-stream empty-object collision without weakening the pack compiler's
    global digest/size/media alias rule. The real private fold was re-exported, independently
    verified, and bound into the 2026-09-23 candidate; policy and semantic acceptance remain
    separate decisions.
  - [x] Put that boundary on the Brain-nightly hard path. An empty plan skips acquisition;
    a non-empty plan must acquire successfully into the checkout-derived private store and pass
    strict returned-path validation before the bundle is passed explicitly to the fold.
    Planning, acquisition, verification, or folding failure aborts build and release. The
    single-instance lock is never stolen by age; recovery is a manual operator action only
    after confirming no process owns it.
  - [x] Make the legacy Wikidata universe, relation-edge, and description harvesters
    all-or-nothing and atomic. They validate response shape, deterministic ordering,
    duplicates, redirects, per-source coverage, and prior-generation volume floors; a
    failed or suspiciously collapsed run preserves the prior bytes. Description output no
    longer merges mixed-age cache rows or embeds observation/run timestamps. A reviewed
    collapse requires the explicit `BRAIN_INGEST_FORCE=1` override.
  - [ ] Replace the legacy Wikidata universe, relation-edge, and description jobs with one
    shared sealed observation generation, common receipt/lineage evidence, and serialized
    publication. Preserve the existing WDQS universe/edge and Action API description
    semantics, and explicitly identify the result as independent live requests rather than
    an upstream transaction/snapshot. Add an inventory-v3 coherence group requiring all three
    bindings to share one source manifest, and resolve or bind the edge collector's dependency
    on prior `brain/data/nodes.jsonl`. Bind both that shared generation and
    the completed proposal-entity bundle evidence into the reviewed v3 current-corpus source
    plan; neither bundle alone is an authority or production-release claim.
    - [x] Implement the shared acquirer, complete transcript verification, immutable bundle,
      explicit five-input request plan, inventory-v3 coherence checks, and recoverable
      installation. Nightly now requires the explicit reviewed plan and gates all readers
      on the complete generation; the three standalone live publishing CLIs are retired.
      Exact tool-generation profiles preserve historical verification, including non-NFC
      corpus/response handling without changing hashed source bytes.
    - [x] Complete and independently verify a real observation, then bind its retained
      generation into the independently verified 2026-09-23 pack. Final authority and
      policy decisions remain pending.
    - [x] Fix `brain/sync_agents.py` to unwrap the current `{_meta, descriptions}` envelope
      while retaining its legacy flat-map reader, so agent candidates receive the 2,582
      descriptions already present in the current corpus.
  - [x] Resolve and enforce exact Hugging Face revisions for `uw-math-ai/math-graph`,
    `uw-math-ai/theorem-matching`, and `MathNetwork/MathlibGraph`. The reviewed registry
    binds all six files by full commit, byte count, and SHA-256; acquisition rejects
    branches/tags and mutable `resolve/main`, ignores user curl configuration, stages and
    verifies complete datasets, and publishes through separate acquisition/publication
    locks plus a durable recovery journal. Python and premise-index consumers hold a
    verified generation for their full read. Sidecars prove local consistency; v3
    receipt/lineage integration remains the authority boundary.
  - [ ] Remove observation time, local absolute paths, and other ambient values from
    normalized data bytes. Hierarchy and theoremgraph-link outputs now use immutable
    revision/hash lineage; external harvests and other catalog outputs still embed ambient
    values that must move to audit/receipt evidence. Frontier stateability is now derived
    from its bound cells/synapses, and community provenance is pinned to the sealed D1
    normalization-lineage identity.
    - [x] At the shared external-pair writer, remove `fetched_at`, require a nonempty source
      pin, and reject every field outside an explicit normalized-metadata allowlist. Remove
      DLMF/EOM/Kerodon/OEIS run/cache counters and replace ProofWiki's mtime-derived pin with
      a before/after SHA-256 of the exact dump bytes. Identical normalized rows now emit
      byte-identical page/link pairs across clocks, and unsealed legacy pairs remain readable;
      the tracked corpus was deliberately not rewritten or promoted as authority.
    - [ ] When the shared sealed acquisition generation lands, retain removed operational
      telemetry in audit/receipt evidence, re-harvest the legacy pair files, and add direct
      adapter fixtures across cache states/API pagination plus a hostile ProofWiki source-swap
      test. Current static endpoint labels are not immutable upstream pins.
    - [x] Remove the repeated `built_at` field from all 1,376 `concept_layer.jsonl` rows,
      regenerate the tracked artifact with no other semantic change, and make the generator
      atomic and reproducible across input location/mtime. The required CI check compares the
      checked-in artifact byte-for-byte with a fresh generation.
    - [x] Remove acquisition clocks and API/cache-dependent counts from the standalone Erdos,
      formal-conjecture, Lean-repository, and OpenAlex inputs. Their shared atomic writer now
      rejects run-local and unknown metadata, and a required regression protects the four
      checked-in artifacts plus future user-repository harvests. Data rows are unchanged.
    - [ ] Replace the absolute checkout path in `mathlib_tag_xrefs.jsonl` with logical root,
      Mathlib revision, and declaration-oracle digest, and canonicalize absolute
      `decl_renames.jsonl` source locations. Immutable Git harvesting and portable rename
      export tools are implemented; tracked corpus regeneration remains pending. Official
      documentation artifact/run evidence now ties the existing declaration oracle to
      Mathlib `e861750b15eff0d5bc98279911ce457bb1a1382f`; that exact source tree was acquired
      separately from the bot checkout. Seal the retained evidence before claiming authority.
    - [x] Make the Formal Conjectures, Erdős, and generic Lean-repository harvesters read exact
      blobs from one captured Git commit rather than a mutable worktree. The shared reader
      captures `HEAD^{commit}` once, enumerates a literal scope with `ls-tree`, reads selected
      blobs through one `cat-file --batch`, scrubs inherited Git selectors, disables replacement
      objects and lazy fetches, and rejects partial clones, symlinks, gitlinks, unsafe paths,
      invalid UTF-8, and bounded-resource violations. All three producers now derive both rows
      and commit metadata from that same snapshot; required tests cover dirty, staged, deleted,
      untracked, and moving-HEAD cases. This proves exact local Git-object coherence, not that a
      checkout came from its advertised remote; future acquisition evidence must bind origin and
      fetch policy before these inputs become source-plan authority.
- [x] **Introduce an explicit build context.** Add one full-DAG replay entry point with
  separate read-only input and writable output roots. Route builders through explicit
  file lists, source pins, generation identity, and versioned reducer configuration
  instead of repository globals, live `BRAIN_*` environment lookups, or discovered glob
  members.
  - [x] Define a strict immutable runtime context with relocation-independent generation
    identity, exact input bindings/source pins, versioned reducer knobs, disjoint physical
    roots, and stage-scoped output/scratch accessors.
  - [x] Assign every DAG output to one non-overlapping stage and give the base-graph stage
    a JSONL-only mode so SQLite has one owner.
  - [x] Materialize bound normalized pack objects and reducer files into read-only input/code
    views, then generate the runtime context without trusting caller paths or environment.
    Preparation uses copy-only private staging, exact modes, fsync, case/Unicode and ancestry
    checks, and atomic no-replace publication; it never executes reducer code.
  - [x] Route all seven stages through the context and add the single fail-closed replay
    entry point. `needs` records direct generated-byte dependencies; the runner executes
    every stage in inventory order, including independent leaves.
    - [x] Route `top-level-shards` through exact base-graph and sealed source inputs.
    - [x] Route `sqlite-with-cells` through all five exact JSONL predecessor outputs.
    - [x] Route the input-free `brain-page` stage without claiming a false shard dependency.
    - [x] Add shared deterministic-mode, durable, atomic no-replace file publication with
      pair rollback and stage-owned scratch cleanup.
    - [x] Route `base-graph` through an explicit adapter over `build_common.py` inputs and
      eliminate its repository globals, environment reads, globs, and mtime discovery.
    - [x] Route `cells`, `frontier`, and `cell-shards` through exact context inputs and
      predecessor outputs; generated inputs that replay requires must fail closed.
    - [x] Add the single replay runner, make `run_offline.py` dispatch verified v2 packs to
      it, and require supported OS isolation with network disabled and writes confined to
      output/scratch on the host (Linux also gets an isolated ephemeral `/tmp`). The runner
      verifies the sealed input and reducer closures before
      execution, rechecks reducer bytes after every stage, and enforces output ownership and
      predecessor immutability. Its CLI refuses execution unless the original Python process
      was launched with `-I`, so caller `PYTHONPATH`, user-site, and startup hooks cannot run
      before the replay boundary is established.
- [ ] **Prove the narrowed execution namespace on supported clean hosts.** The generated
  Linux boundary now replaces the former host-root bind with only the exact prepared
  workspace, selected Python runtime roots, isolated `/tmp`, and namespace-local `/proc`
  and `/dev`; Darwin grants only the workspace, selected runtime roots, and Apple's standard
  system runtime reads, while denying process forks and networking. Add real kernel-level
  integration tests for both policies, then bind them to the pinned runtime identity before
  treating this as clean-room evidence. Completed predecessor outputs are still protected by
  cryptographic post-stage checks rather than stage-specific read-only mounts.
  - [x] Add a kernel-level hostile-probe suite over the production sandbox command, with
    explicit local skip reporting and fail-closed Darwin/Linux clean-host modes.
  - [ ] Run and retain strict evidence on both supported clean-host policies under their
    pinned environment identities.
- [x] **Remove ambient identity from the v2 replay path.** Context-mode reducers use exact
  source-manifest pins and the pack-derived generation ID for logical `generated_at` values;
  they do not consult input mtimes or the wall clock. Legacy live-build entry points retain
  their compatibility timestamps and are not authoritative replay evidence. Observation and
  build times remain outside v2 logical roots and snapshot IDs.
- [ ] **Pin the execution environment.** Record an exact Python, NumPy, SQLite, dependency
  lock, locale, and runner/container identity. A floating `numpy>=1.24` environment is not
  sufficient evidence for release-ID reproducibility.
  - [x] Define and enforce canonical `execution-environment/v1` descriptors in
    offline-pack/v2, with separate non-authoritative development-host and digest-pinned
    authoritative OCI profiles.
  - [x] Materialize the exact verified descriptor as a copy-only read-only workspace file;
    make the runner reject missing, altered, linked, writable, noncanonical, invalid, or
    reducer-commit-mismatched descriptors before sandbox selection or stage execution.
  - [x] Fail closed before stage one when the live Python, NumPy import/runtime closure,
    SQLite extension/build, effective UTF-8/hash settings, runner-file closure, development
    host fingerprint, or sandbox executable/version/policy disagrees with the sealed
    descriptor. The bounded canonical probe runs through the exact production sandbox and
    child environment; direct authoritative-OCI replay remains disabled.
  - [ ] Build a trusted OCI launcher that verifies and starts the exact platform manifest
    digest before handing structured runtime evidence to the runner. Freeze dependency
    artifacts and a CPU-dispatch/baseline policy, then capture strict clean-host sandbox
    evidence under that exact identity; caller-authored evidence files are not sufficient.
    - [x] Implement the local native-Linux launcher, platform manifest/layer/DiffID and
      wheel verification, container inspection/cleanup, isolated startup, and measured
      NumPy/OpenBLAS dispatch policy. Runtime v2 explicitly binds builtin SQLite modules;
      v1's extension-file contract is retained. Packaging rejects lazy-fetch Git sources.
    - [x] Build the actual pinned image/dependency artifacts and retain native Linux
      strict sandbox and runtime-probe evidence. The earlier `c64438d2` evidence remains
      retained; a new image for `7627ccba` passed actual native checks on 2026-09-23,
      including two matching runtime probes and the synthetic legacy bootstrap.
    - [ ] Bind the final reducer generation to a verified environment descriptor and
      retain the full-corpus launch/replay evidence under that exact identity.
- [ ] **Build one real offline pack.** Add a pack compiler and content-addressed source
  object store for the pinned Mathlib tree and declaration oracle, TheoremGraph inputs,
  sealed D1 annotations/community data, external normalized files, and curated Git inputs.
  Restricted or link-only raw objects remain local/non-exportable while their digests,
  acquisition receipts, normalization outputs, and policy still close the pack.
  Bind the verified `offline_pack_id` and real `source_set_root` into release attestations;
  retire the compatibility `legacy_declared_input_root` from authoritative releases.
  - [x] Make source-pack and semantic-diff integrity verification stream opaque files so
    large corpus objects do not require matching in-memory byte allocations.
  - [x] Add a deterministic, network-free v2 pack compiler and canonical source-plan
    contract. The compiler binds every approved object by digest/size, reads curated inputs
    and reducer bytes from pinned Git trees, records required presence or explicit absence
    together with the responsible source-manifest IDs, rechecks mutable selectors and
    top-level root identities before sealing, rejects portable path collisions, uses a
    private content-addressed store, and verifies read-only same-ID reuse. Publication and
    cleanup are descriptor-relative, candidate bytes are reverified after sealing, and
    reuse is fenced by directory identity checks. Synthetic relocation, race,
    Git-worktree-independence, traversal, policy, CLI, and schema tests are required by the
    hermetic Python gate.
  - [x] Allow one wildcard input binding to reference multiple source manifests, so external
    databases and future user repositories retain distinct pins and license policies. Carry
    source review/audit/lineage fields through compilation. Exclude the tracked D1 pull
    receipt from the annotation payload selector while retaining Unicode slug support.
  - [x] Recover the immutable D1, Mathlib/oracle, Hugging Face and other source evidence;
    finish Kerodon/OpenAlex and proposal/fold exports; assemble the complete v3 candidate.
    The corrected 2026-09-23 candidate has 113 Brain sources and 43 unchanged groups;
    the one removed search-index-only source remains retained separately.
    D1 remains the sealed September 8 observation, not a claim about today's live state.
  - [x] Complete isolated staging and source-plan preflight. Registry-root and canonical-schema
    control corrections are retained in `candidate-03`; all required inputs and v3 evidence
    validate. A fresh capacity check passed after the idle VM was stopped; compilation
    started with a monitored host reserve but failed its final unused-source check.
    Candidate-04 removes that exact unused source and subsequently compiled and verified;
    the new preflight regression prevents late discovery. Full replay needs more capacity.
  - [ ] Review the candidate's exact source scope, freshness, cross-source pins and concrete
    private/public policies before claiming accepted authority.
    The 19-family policy audit preserves unresolved terms, including theorem-matching,
    and grants no approval.
  - [x] Add a bounded source-plan preflight that reports availability, selector membership,
    pin strength, freshness against a configured age threshold, redistribution policy, lineage
    evidence, and required free space without copying or hashing large payloads. Structural
    mismatches fail; policy concerns remain explicit blockers/warnings in canonical output.
    Its readiness fields are explicitly source-plan-only and do not claim runtime, replay,
    release, or deployment readiness.
  - [x] Compile and independently verify the first real v3 pack. The September 23 result
    contains 113 sources and 90,410 files totaling 7.408 GB; exact IDs and full SHA/evidence
    verification are retained in the [September 23 handoff](archive/BRAIN-SQLITE-HANDOFF-2026-09-23.md)
    and private `full-pack-attempt-02`.
  - [ ] Bind the final authority generation's verified `offline_pack_id` and
    `source_set_root` into build-attestation/v2 and release verification.
    Pack-bound release production/verification is implemented in the continuation:
    `brain-offline-replay-v1` hashes the exact replay roots and generation, requires
    build-attestation/v2, and freezes all outputs plus two sealed provenance inputs.
    The first actual pack exists. A full replay release built at `2eb31baa` from pack
    `294b1fc7…` has served production since 2026-10-04 (activation record).
  - [ ] Before repeated full-corpus builds, derive the candidate identity before materializing
    duplicate bytes so a verified same-ID pack can be reused without another full staging
    copy; add a safe shared-CAS/reflink strategy if cross-pack storage pressure warrants it.
  - [ ] Eliminate the residual hostile-same-UID ABA window during path-based candidate and
    existing-pack content verification, either by making the verifier fully dirfd-relative
    or by running compilation inside an isolated privilege boundary. The reproduced
    publication, cleanup, reuse, and post-seal mutation races are already covered by tests.
- [ ] **Prove cross-object coherence.** Verify Mathlib archive ↔ declared commit,
  declaration oracle ↔ Mathlib revision, paired external pages/links ↔ one
  acquisition, TheoremGraph objects ↔ declared dataset revisions, and folded outputs ↔
  sealed proposal/source inputs. Compile from immutable acquisition snapshots (or an
  equivalent whole-tree stability fence) so sequential final selector checks cannot leave a
  mutation window between independently acquired roots.
- [x] **Add the dual-build gate.** Build the same pack in two different absolute paths
  with randomized mtimes, isolated temp/cache roots, and adversarial `BRAIN_*` values, with
  network disabled at the runner/container boundary. Mount the verified pack as the only
  readable data input and use a separate writable output mount, then require byte-identical
  JSON/JSONL/static output plus equal base snapshot, projection, semantic, and release IDs.
  `brain/tools/reproducibility_gate.py` owns the two real launcher subprocesses and
  frozen releases, with no imported-success CLI. Its 26 focused tests pass. The private
  replay gate ran on the full corpus and passed on `bbdd3d38` (PR #43); the completion
  criteria below are not recorded as signed off.
- [ ] **Prove compatibility, not only repeatability.** Compare the clean-room result with
  the approved pre-refactor baseline and require zero graph/topology/content changes. Since
  replacing mtime/date pins intentionally changes provenance, require either a documented
  legacy-pin normalization comparison or an explicitly reviewed provenance-only migration
  report. Include fixtures for prior snippet-loss and fold/source-mismatch regressions.
  - [x] Implement exact old-input preparation, schema-1-to-schema-2 SQLite projection,
    comparison release assembly, and fixture-scale semantic checks without treating them as
    baseline approval.
  - [x] Close the native legacy-driver containment review. Independent audit repaired the
    read-only parent and nested-bind `EXDEV` failures; exact old programs and data inputs are
    overlaid read-only from a disjoint verified source, staging and `brain/data` share one
    writable mount, all permitted Brain outputs are closed over, and the 53-test focused
    family passes. This is driver/tooling verification, not a real baseline result.
    The current native fixture also passed all 13 isolation checks on 2026-09-23;
    it did not execute the seven old full-corpus stages.
  - [ ] Run all seven old stages under the reviewed native Linux runtime from the real verified
    pack, retain the complete launch evidence, and submit the result for semantic-baseline
    approval.
- [x] **Define a reproducibility attestation schema.** Record both build identities, pack
  and environment IDs, compared roots/digests, normalized provenance result, and pass/fail;
  the existing validation attestation is not a substitute.
  Implemented at `brain/authority/schemas/attestation/reproducibility-v1.json`.
  Finalization re-verifies an explicitly reviewed exact producer session; fixture
  scope remains diagnostic and cannot satisfy full-corpus authority.
- [ ] **Close provenance/license coverage.** Require every emitted provenance source to
  resolve to a sealed source manifest and policy entry. Resolve the current `tag-queue` and
  `wikilean` registry-name gaps and record explicit policy for nLab, OEIS, LMFDB, and each
  differently licensed TheoremGraph object before making this gate strict.
  - [x] Implement independently reviewed standalone exact-pack private policy and
    exact-release public policy records, a 25-family provenance coverage checker,
    and a separate private qualification gate. Original restrictions and production
    profiles remain unchanged; fixtures do not supply a full-corpus approval.
  - [ ] Complete the concrete full-pack policy decisions and release-specific
    provenance mapping, then rerun their verifiers on the real retained outputs.
    The first actual pack's canonical pending draft and its complete correspondence to
    the source-policy matrix are retained; its pending identity is not an approval ID.

**Next P0-R execution order:** resolve storage headroom; review/land the prepared code and
public-asset inventory to establish C; freeze that unchanged asset tree; bind/qualify the
runtime and verify the final pack for C; complete exact-pack private-policy review; run and
review the seven-stage legacy baseline; execute the two-path adversarial clean-room gate
and finalize its reviewed reproducibility evidence. The current verified pack/runtime are
bound to `7627ccba`. Establishing final C before full runs avoids a planned repetition after
merging the inventory. Acquisition and proposal folding remain outside replay.
No merge, candidate plan, or fixture result authorizes production activation.

**Done when:** two clean-room full-corpus builds from one verified pack are identical;
touching files changes nothing; undeclared, missing-required, substituted, or silently
appearing optional inputs fail before reduction; graph/content parity plus the reviewed
provenance migration are proven; and the reproducibility attestation is stored with the
release.

#### P2A — shadow assertion kernel `[IMPLEMENTED 2026-09-08; SHADOW ONLY]`

- [x] Freeze the v1 operation envelope and assertion state plus the minimal
  operation family: entity assertion, relationship assertion, assertion retraction, and
  exact-retraction restoration. Use an explicitly experimental fixture wrapper and fixture
  relationship-kind policy—not accepted `changeset/v1`—so source transitions, reducer
  schedules, semantic migrations, and authoritative kind policy can wait for P0-R without
  mutating a frozen schema. Do not conflate authored kinds with generated `depends`/bulk
  `links` edges.
- [x] Implement `brain/tools/validate_authority.py` and
  `brain/tools/replay_authority.py` using the existing canonical JSON/hash primitives.
  The semantic root must bind inactive assertions and exact retraction history, not only
  the currently active graph.
- [x] Add stable operation/assertion IDs, assertion revisions, predecessor/root checks,
  tombstone state transitions, derived conflict footprints, and deterministic full plus
  incremental replay.
- [x] Shadow-import `brain/data/container_links.jsonl` and
  `brain/data/discovery_proposals.jsonl` first. Prove canonical source-contribution parity
  against those legacy rows; leave runtime inputs and `authority.through_changeset`
  unchanged. Full graph semantic parity waits for P2B's compatibility exporter and P0-R
  build context.
- [x] Add adversarial fixtures for unknown versions/fields, duplicate or reused IDs,
  authored `cell:` endpoints, stale expected revisions, bad predecessor roots, invalid
  retract/restore chains, and equivalent independent assertions. Prove independence from
  physical file enumeration and JSON serialization order; permute only operation classes
  whose commutativity is explicitly registered and tested.

The [experimental v1 spec](../brain/authority/specs/experimental-assertions-v1.md)
and frozen history vector are implemented with 17 tests. The actual native Git
pilot at `c64438d2` has an empty canonical contribution diff for 104 container and
326 discovery rows. All 24 permutations of the four registered operation classes
on disjoint histories converge to the same semantic root; chain roots preserve
order. Incremental replay rechecks complete retained prefix bytes. Actor fields
in arbitrary fixtures do not authenticate authors or confer authority.

**Done when:** fixture full/incremental roots converge, the pilot legacy-vs-shadow semantic
contribution diff is empty, and no production bytes/routes change. Genesis acceptance and
cutover remain blocked on P0-R and the P1C rollback drill.

#### Later authority and overlay milestones

- [ ] **P2B — complete authority semantics (depends on P0-R):** freeze accepted
  `changeset/v1`, source-transition, reducer-schedule, semantic-migration, and authority
  policy contracts; add `attach_evidence`, curated attributes, proposal accept/reject,
  verification/veto, supersession with cycle prevention, and alias/merge/split identity
  operations. Test source-name-to-manifest state, prior-manifest continuity, missing
  objects/manifests, duplicate transitions, source-set-root convergence, migration fixtures,
  and the compatibility exporter that feeds the P0-R build context.
- [ ] **P2C — protected genesis:** inventory every legacy input family as assertion,
  decision/evidence, source transition, compatibility-only archive, or excluded with a
  rationale. Compile a candidate genesis outside accepted `changesets/`; preserve
  independent equivalent assertions and avoid original/verified/folded double counting.
  Put first-parent validation, exactly one changeset in
  authority-changing commits (otherwise an explicit no-transition declaration), protected
  append-only paths, and the duplicate-ID registry in read-only CI. Account for shallow
  GitHub checkouts. Implement the actual landing-head CAS in branch protection/merge queue
  or a separately reviewed authorized landing tool—never broaden validation-only
  `.github/workflows/ci.yml`. Review the candidate and full semantic parity, but do not land
  genesis yet.
- [ ] **P2D — authority cutover:** quiesce every named legacy curated writer, seal the
  inclusive watermark/digest, regenerate or verify the candidate against that exact
  watermark, then CAS-land genesis and enable authority validation. Make replay emit
  deterministic legacy compatibility exports for derived/folded inputs. Preserve original
  proposals, verified decisions, and other evidence under an explicit immutable archival
  disposition rather than regenerating them. Route
  `build_common.py`, `build_cells.py`, and `build_shards.py` only through replay state or
  those exports; order the nightly as replay → exports → release. Stop hardcoding
  `through_changeset: null`; verify the non-null chain/root before accepting a release, and
  retain old derived/folded files only as generated compatibility outputs.
- [ ] **P3A — append-only overlay foundation:** only after complete Phase 2 contracts, add
  a new ordered migration after `0012` (never edit applied migrations `0010`/`0011`) for
  operation, changeset, decision, rebase, promotion, and receipt tables. Deterministically
  backfill all `brain_nodes` plus live and deleted `brain_edges`, preserve legacy IDs as
  origin references and tombstones, do not collapse independently sourced equivalent
  assertions through `(src,dst,kind)` uniqueness, expose a compatibility current view, and
  require shadow read parity before writer cutover.
- [ ] **P3B — release-pinned atomic writes:** make node, edge, and bulk submissions one
  atomic changeset with base release, monotonic sequence, stable IDs, expected absence or
  revision checks, and idempotent retry receipts.
- [ ] **P3C — overlay generations and rebase:** implement deterministic classifications,
  immutable per-base materializations, atomic compatible release/generation selection, and
  retained rollback generations. Every overlay response exposes base release, generation,
  sequence, and effective graph token. Define the post-promotion hook that rebases remaining
  overlay operations against the new accepted base and prepares the next generation.
- [ ] **P3D — exactly-once promotion and recovery:** add fenced reservation/receipt,
  duplicate-promotion handling, crash-after-Git-before-receipt adoption, backup checksums,
  and measured restore/reconciliation RPO/RTO drills. Every successful or adopted promotion
  must run P3C's deterministic rebase, expose conflicts/orphans/quarantine, and atomically
  switch to the compatible new overlay generation.

PostgreSQL, R2, and graph-native serving remain measurement-triggered projections,
not current dependencies. Start PostgreSQL shadowing only for a demonstrated shared
history/concurrency need or after optimized representative queries miss 500 ms p95.
Start R2 shadowing when compressed releases exceed 500 MB, releases exceed 10,000
objects, deploys exceed five minutes p95, or Worker retention/rollback limits bind.

---

## P0 — Before public announcement  `[DEPLOYED 2026-06-10 — version 99a27390]`

Security + embarrassment fixes. Shipped to production via 4 parallel agents (disjoint
file ownership) + adversarial integration review + live smoke test.

- [x] **XSS-1 (launch blocker):** `status`/`provenance` now htmlEscape'd in wrap.ts
  attributes; `a.status` escaped in script.js. **DEPLOYED.**
- [x] **XSS-2 (launch blocker):** `a.mathlib_url` escapeHtml'd at the script.js href
  sink; `mathlibDocsUrl` now encodeURIComponent's module segments + decl fragment.
  **DEPLOYED.** (Smoke-tested: cross-origin POST→403, normal anchors intact.)
- [x] **Server-side validation** in POST /api/article/:slug: shared
  ANNOTATION_STATUSES enum (incl. `rejected` for future tombstones), per-field caps
  (MAX_FIELD_LEN=300 ids / MAX_TEXT_LEN=2000 free-text — raised from a too-tight 200
  that the review caught would 400 saves on 120 articles with long notes), payload
  caps (256 KB / 2000 → 413). Re-validated: 0 violations across all 1,369 files.
- [x] **Optimistic concurrency:** `window.__WL_VERSION__` injected; editor sends
  `base_version`; CAS-guarded UPDATE (`WHERE slug=? AND version=?`, 0-change→409);
  409 returns `{error:'stale', version, annotations}`; client reloads. Back-compat:
  absent base_version writes unconditionally. **DEPLOYED.**
- [x] **Role gate:** `requireRole` in auth.ts; revert gated to patroller/admin (403
  else); `role='blocked'`→getUser returns null (anonymous everywhere). Save stays
  open. **Jack seeded as admin (jack.mccarthy107@gmail.com).** DEPLOYED.
- [x] **app.onError** structured {event:'error'} logging + clean 500. DEPLOYED.
- [x] **Origin-header allowlist** on both write endpoints (vs request URL origin);
  `useSecureCookies:true` + `sameSite:'lax',secure:true` on better-auth. DEPLOYED.
- [x] **Editor: panel close** — × button + Escape-to-close + Cmd/Ctrl+Enter-save.
- [x] **Editor: save() spread fix** — `{...original, ...built}` preserves unknown
  fields (proof_note etc.). DEPLOYED.
- [x] **CC BY-SA attribution footer** on every article page (Wikipedia link + CC
  BY-SA 4.0 + annotations CC0). DEPLOYED + smoke-tested present.
- [x] **Data-collection notice** in editor panel footer + CONTRIBUTING.md ("Data &
  research notice") + token-donation policy ("Donating compute", marked planned).
- [x] **Mobile triage CSS** — bottom-sheet panel + wrapping bar @640px; overflow-x
  table wrappers in pages.ts. DEPLOYED.
- [x] **Cache prefix bump v6→v7** + asset `?v=` bumps (style/script v4, review v3,
  editor v5). DEPLOYED — evicts any XSS-poisoned cached pages.
- [x] **Deploy + verify live** (version 99a27390) + pre-deploy backup
  (backups/wikilean-20260610T070201Z.sql, 32 MB).

**P0 manual follow-ups:**
- [x] `CLOUDFLARE_API_TOKEN` repo secret added (account API token; needed **D1
  Edit**, not just Read — export creates a job via POST). Workflow verified
  end-to-end 2026-06-10: run 27260232307 green, 5 MB artifact (32 MB raw),
  nightly cron live at 08:27 UTC. Workflow made self-contained (no dependency on
  wiki/ in the checkout) and committed to main (c79296c).
- [x] **Backend committed to git (2026-06-10).** Jack's standing instruction: commit
  everything to Deicyde/WikiLean going forward — maximum version control. Excluded
  (gitignored): secrets (.dev.vars), node_modules/.venv/.wrangler/backups,
  re-fetchable site/cache/*.html + derived sections.json (351 MB + 35 MB),
  generated site/out (241 MB), generated seed/delta/refresh.sql, wiki/public build
  output. INCLUDED deliberately: site/cache/*.meta.json revid sidecars (5.4 MB —
  NOT reproducible; they pin which Wikipedia revision each article was annotated
  against). Secret scan run pre-commit: no values, only env-var name references.
- [x] **GitHub Actions Node 24 migration** — all official actions across CI, D1 backup,
  and the Wikidata poller are pinned to exact current Node-24 release commits; configured
  project Node versions are 22. The expanded 90-command Python job has a 45-minute bound,
  while required CI still aggregates only the hermetic Worker and Python gates.

**P0 asset pipeline note:** canonical sources are `site/assets/{script.js,review.css,
style.css}` and `wiki/assets/editor.js`; `wiki/scripts/build-public.ts` copies them
into `wiki/public/assets/`. Brain assets and `brain.html` are the exception: they
must come from one explicit verified frozen release. Edit sources, freeze/verify,
then run build-public with that release; never edit `wiki/public/assets/` directly.

## P1 — Close the loop (the core re-architecture)

- [x] **One-time rescue pull** — DONE 2026-06-10. The historical
  `wiki/scripts/pull-annotations.ts` path (now retired in favor of sealed-bundle mirroring)
  pulled 709 rows: 47 sidecars created, 8 real content updates
  (the 7 user-edited slugs' human edits rescued + Tangent_bundle stale-sidecar fix),
  manifest at site/annotations/.d1_pull_manifest.json. Human edits now in git.
- [x] **Stable annotation IDs** — DONE 2026-06-11, applied to production: 31,394 ids
  across 706 articles (CAS-guarded SQL, idempotent re-run verified, zero drift).
  Worker lazy-heal ADOPTS stored ids on sig-match (identity continuity), mints
  fresh only for new; malformed/duplicate → 400. Editor stamps on add. Runner
  echo-validates (unknown/missing id → inherit-by-sig else fresh).
- [x] **Worker API read/write path** — DONE 2026-06-10 (deployed 613da078). GET
  /api/article/:slug.json (public); bearer branch in getUser vs PIPELINE_TOKEN
  secret (backed by users row 'pipeline', role 'bot'; kill switch = delete row or
  role='blocked'); bot POSTs REQUIRE base_version (400), may carry revid (atomic
  re-pin in the same UPDATE) + meta (revisions.meta, 16KB cap); revisions
  kind='pipeline'/'edit'/'revert' + parent_id stamped. Token in wiki/.dev.vars.
- [x] **Server-side provenance stamping + human preservation** — DONE. Session
  saves: changed/new → forced 'human', unchanged keep stored provenance (anti-
  laundering both directions; judged with provenance stripped). Bot saves:
  provenance verbatim + findLostHuman 422 if any stored human annotation
  (incl. tombstones) is missing or altered (deep-equal, id-else-anchor-sig match).
  Anchor-only carve-out for update jobs still TODO when stage-1 re-anchoring lands.
- [x] **Tombstones** — DONE. Editor delete on persisted annotations → status
  'rejected' + provenance 'human' (spread-preserving); never-persisted still
  splice. Both engines skip rejected in lockstep (matched=true semantics — not
  anchor rot); excluded from badges + anonymous __WL_ANNOTATIONS__ (null
  placeholder keeps data-anno-indices aligned); editors still see/undo vetoes.
- [x] **moderation_state + GET /api/work** — DONE. Bot-only; modes review|wp-update;
  priority: flag_count DESC, wp_drifted DESC, human-edited-since-review,
  last_reviewed_at ASC NULLS FIRST; per-row reason string. Bot saves upsert
  last_reviewed_at/version + conditional wp_drifted reset.
- [x] **Unified runner `site/moderate.py`** — DONE (new|review|wp-update|all;
  --auth subscription|api-key via guarded key-pop; WIKILEAN_MATHLIB env; ID3 meta
  with ladder + id-discipline stats; 409/422/429 handling; D1-backed selection via
  /api/work). update_old_annotations.py removed (v1/v2→v3 migration complete);
  seed-delta/refresh retired to legacy. [GAP CLOSED — contract D-C1: bot-only
  `PUT /api/article/:slug` create endpoint shipped (index.ts, 201/409/400-reserved,
  full row init incl. counts + moderation_state + events); `new` mode creates via
  PUT (moderate.py build_create_body/put_article) — verified 23/25 created in the
  2026-06-18 run. This note previously claimed "no D1 create path — POST 404s";
  stale since D-C1 landed. Corrected 2026-08-04.]
- [x] **Wikipedia drift detection** — DONE (cron 17 6 * * * deployed; first tick
  pending). wiki/src/drift.ts: prop=info batches of 50, ≤8 batches/run with KV
  cursor (drift:cursor in RENDER_CACHE), full sweep every ~2 days at 709 articles.
  Drifted → latest_revid + moderation_state.wp_drifted=1; missing → state
  'deleted'; redirect → 'moved' (NB: redirects=0 param deliberately OMITTED —
  MediaWiki treats presence as true). Never bumps version. Staleness banner
  injected per-request when latest_revid > revid, with ?diff=cur&oldid= link.
- [x] **Stage-0 re-pin** — DONE (site/update_from_upstream.py; render.py gained
  target_revid + revid-keyed cache, legacy path byte-identical). FIRST PRODUCTION
  RUN 2026-06-11: 8/10 drifted articles re-pinned cleanly (incl. 102/102 anchors on
  Algebraic_K-theory); 2 held back with failing anchors recorded to
  .wp_update_report.jsonl. Stages 1-2 still gated on telemetry volume. Hazard on
  record: 'if'→'iff' edits keep high text similarity but invalidate formalization.
- **DRIFT REALITY CHECK (cron tick 1, 2026-06-11):** 145 of the first 400 articles
  (36%) had drifted from their pinned revisions. Upstream churn is much higher than
  assumed — wp-update is a first-class workload, not an edge case. Stage-0 clears
  ~80% of drift for zero tokens (first-run sample).
- [x] **Anchor-rot telemetry (log increment)** — DONE 2026-08-04 (fd64e7d9):
  cache-miss renders log {event:'render', slug, version, revid, matched, total}
  from the wrap engine's real results. REMAINING: articles.anchored_count column
  (needs a migration; write it only from live-pinned renders).
- [x] **Staleness banner** — shipped in Wave B (per-request injection, post-cache,
  ?diff=cur&oldid= link); this line had drifted from the Wave B log. Verified
  live 2026-08-04 (Banach_space shows the pinned-revision banner).
- [x] **Dynamic homepage/sitemap from D1** — DONE 2026-06-12 (Wave D). GET / and
  /sitemap.xml render from per-article count columns (KV-cached 5min/1h); static
  copies removed from build-public so the Worker routes aren't shadowed.
- [x] **Integration test harness** — DONE (Wave A, extended every wave since;
  111 tests incl. the full edit-safety cycle: seed → human save → bot echo →
  intact / bot drop → 422).
- [x] **WP_HTML TTL** (90d, Wave A) + delete-old-key on re-pin (Wave D).
- [x] **Token-budget memo** — refreshed 2026-08-04 with August run data (448b5e69,
  docs/token_budget.md). Original scope: tokens/article (from cache/.batch_run.log) × corpus ×
  cadence vs Max-plan limits. Gates the "AI-moderated" claim and sizes donations ask.
- [x] Fix serveArticle double-read race (Wave A).
- [x] Remove the GET-path revid write (Wave D; all 709 revids verified non-null).
- [x] discover_articles.py (Wave C) → feeds moderate.py new --from-file (Wave D).

## P2 — Experiment instrumentation + contribution UX

- [x] **One revisions migration:** kind (edit|revert|seed|contribution|pipeline),
  meta TEXT (run_id, model, tokens, cost, mathlib_sha, auth_mode), parent_id, run_id.
  Backfill (comment LIKE 'revert to #%' → revert; user_id IS NULL → seed) BEFORE
  first bearer write. DONE 2026-06-10 in `wiki/migrations/0004_p1_loop.sql`: `kind`,
  `meta` (which carries `run_id`) and `parent_id`, plus both backfills (949 seed / 15 edit
  verified; status log, 2026-06-10).
- [x] **annotation_events table** — DONE 2026-06-12 (Wave D, migration 0005).
  Field-level diffs by annotation id on every write path; event types add|modify|
  delete|endorse|reject|revert_restore; actor session-vs-bearer. Endorse is now an
  explicit action (POST {action:'endorse', annotation_id, base_version}) since
  stampProvenance deliberately reverts bare provenance flips.
- [x] **Ladder stats** — DONE (Waves C + fix wave; moderation_flag dissent
  harvested per F14; flows into revisions.meta and the decisions sidecar).
- [x] **decisions.jsonl + pipeline_runs** — DONE 2026-06-12 (P2 wave): per-article
  decision lines (outcome taxonomy posted|noop|409-rebased|422|error|dry-run) in
  site/cache/.decisions.jsonl; pipeline_runs table (migration 0006) + POST /api/runs
  (idempotent); runner registers real runs, tolerates pre-deploy 404s.
  DEFERRED pieces: per-annotation confidence/considered fields + tool transcripts
  (need an Agent-2 output-schema change; see research-plan RQ6/RQ7).
- [x] **Anonymous flag pipeline** — DONE 2026-06-12 (Wave D). flags table by
  annotation_id; POST /api/flag/:slug (no auth, FLAG_LIMITER 5/min/IP, 5-open cap
  silent); ⚑ micro-form in the tooltip; /flags patrol queue with role-gated
  resolve; flag_count feeds /api/work priority. Verified live end-to-end.
  Turnstile remains the documented escalation if abuse appears.
- [x] **Patrol tooling** — DONE (diff pages Wave D; kind filter + patrolled_by/at
  + mark-patrolled with CAS, P2 wave migration 0006).
- [x] **Full Mathlib decl index** — DONE 2026-06-12: 411,273 decls from doc-gen4
  declaration-data.bmp, 849 recursive-prefix shards (<400KB each) in
  public/assets/decl-index/ (rebuild: npm run build:decl-index); editor
  autocomplete = curated boost tier + full-index shards + on-blur existence tick
  (never blocks saves). Server-side oracle consumption deferred to the
  contribution gauntlet.
- [x] **/stats + research export + research plan** — DONE 2026-06-12: /stats
  (public, RQ-labeled live counts, 300s KV cache); GET /api/research/export.jsonl
  (bot/admin, streamed, pseudonymized — sha256(user_id+salt), no PII) + nightly
  artifact riding backup-d1.yml (PIPELINE_TOKEN repo secret set);
  docs/research-plan.md (RQ1-RQ8 with exists-today status per question).
  NOTE: annotation_events is legitimately ZERO so far (re-pins echo verbatim,
  no-op reviews skip events) — first substantive edit starts the dataset.
- [x] Editor save UX — DONE 2026-08-04 (fd64e7d9): kind/match_kind selects
  (unknown stored values preserved), comment cleared only after 2xx, panel title
  by label/quote, alt-click opens Mathlib docs, orphaned-anchor Re-anchor flow
  (__WL_MATCHED__ distinguishes true rot from overlap-suppressed highlights —
  the latter get truthful copy and NO Re-anchor). REMAINING: in-place body swap
  (deliberate refactor with initAnnotations(), NOT a line item).
- [x] **Propose-then-approve: AI may propose updates to human annotations**: LIVE
  2026-08-06 ([propose-then-approve.md](propose-then-approve.md): `/proposals` queue and
  inline editor surface). The human-approval gate was then superseded by the
  Human-at-boundaries policy (binding decisions above; built 2026-08-07): the nightly
  auto-decides proposals. Original design note follows. Designed in
  [propose-then-approve.md](propose-then-approve.md), awaiting Jack's
  UX pick (§5) before build. Foundation already exists (dormant
  `moderation_state.proposal` column + F14 `moderation_flag` harvest + `endorse`
  template); the agent never mutates a human annotation — it proposes, Jack
  one-click approves. `findLostHuman` 422 stays the floor. Jack's directive:
  "human-curated does NOT mean it shouldn't be updated by reviewers."
- [x] Trust signals — DONE 2026-08-04 (fd64e7d9): "N/M human-reviewed" badge
  (tombstones excluded both sides), keyboard-accessible legend popover
  (viewport-clamped), "Least recently reviewed" strip on / (moderation_state
  NULLS FIRST, parked states excluded).
- [ ] Privacy: stop storing session ip_address if better-auth allows; IRB exemption
  filed before any paper.

## P3 — Deferred, with written triggers

| Item | Trigger |
|---|---|
| jobs/contributions/api_tokens queue + validation gauntlet + trust ladder (design is written — see audit; atomic claim via single UPDATE…RETURNING) | First real compute donor asks |
| GitHub Actions donation fork template; Batches-API path for tool-free Agent 1 (50% cost) | First donor on the Actions path |
| Libraries registry (schema v4 `formalizations[]` is superseded: native items hold several links, `docs/COMPANION-NATIVE.md`) | CSLib covers a typical undergrad algorithms course |
| Mass-revert: offline admin script over revision snapshots (NOT a deployed endpoint; D1 Time Travel is whole-DB and not a substitute) | First vandalism spree |
| Re-anchoring stages 1-2 (fuzzy + AI semantic) | Anchor-rot telemetry shows stage-0 clears <90% |
| WikiProject CS corpus ingestion, Agent 2 multi-checkout, library picker UI | With the libraries registry (CSLib trigger above) |
| physlib evaluation (its "informal definition" stubs must NOT count as formalized — needs a distinct match_kind) | When physlib registration is proposed |
| **/review posting via least-privilege GitHub App — CODE SHIPPED 2026-06-20 (review.ts: no-scope authorize w/ Iv-prefix sniff for zero-downtime, refresh-token-aware reviewToken, installUrl on 403).** Replaces the `public_repo` OAuth app (write to ALL the reviewer's public repos) with a GitHub App scoped to **Pull requests: write**; **user-to-server** tokens still post *as the reviewer* (preserving settle.py's maintainer-by-author gate). REMAINING (Jack): register the GitHub App (perms Pull requests + Issues: R&W; callback /review/auth/callback), set REVIEW_GITHUB_CLIENT_ID/SECRET to it + REVIEW_GITHUB_APP_SLUG. Then an **org owner must INSTALL** it on leanprover-community to actually post there — GitHub Apps do NOT bypass org approval (researched: user-to-server write needs the app installed). **DONE 2026-06-20 + cutover live (client_id Iv23…, no scope).** **ALSO shipped option A (REVIEW_POSTING_PAT):** a classic `public_repo` PAT used to post ONLY for its owner (the submitter must be connected AS the PAT account — public-endpoint-safe), so Jack can post his own reviews to mathlib **today, no install** (classic PATs are exempt from OAuth-App restrictions). The App stays the least-privilege *multi-reviewer* end-state; Copy review is the always-works fallback. | App install on lean-community (org owner) only when reviewers beyond Jack want one-click posting |

## Standing risks & invariants (check before touching these areas)

- Any change to wrap output bytes requires a render-cache prefix bump (render:vN).
- Any new D1 write path outside the Worker must bump `version` or readers see stale
  pages for up to 30 days.
- editor.js / review.css / script.js changes require `?v=` bumps (pages.ts and
  engine/page.ts).
- Never re-seed D1 from disk; transform D1 blobs in place (human edits live only in D1
  until the rescue pull, and are canonical in D1 always).
- revisions.user_id NULL = system convention is load-bearing until the kind/meta
  migration lands; retire NULL-keyed logic and backfill in the same change.
- The ~9 pending D1 schema changes go through ordered wrangler d1 migrations.
- Sequencing hazard: do NOT remove seed-refresh's user-edit skip or run --moderate
  against user-touched slugs before the D1 read path is live and verified.
- EDIT_LIMITER is per-isolate (advisory, not global); don't treat it as a hard cap.
- Wikipedia page moves/deletions: drift cron must handle redirect/missing or the
  update loop wedges on first contact.

## Review + eval infrastructure (added overnight 2026-06-12)

- **Four-agent review pass** (moderation workflow + UI, both adversarial): 16
  workflow findings (4 HIGH: wrong-revision reviews F1, flagged-queue livelock F2,
  drift-tier token misdirection F3, moved/deleted unconsumed F4) + 12 UI findings
  (4 pre-announcement: .html flag 404s, unreachable tombstone recovery,
  guaranteed-fail revert buttons, keyboard-inaccessible tooltips) + 3 test-agent
  findings (anchorSig anchors[] blind spot, no-op save churn, bot /flags access).
  All triaged into one fix wave. The "verified-solid" lists from both reviews are
  in the agent reports (session transcripts) — the 422 human-preservation core
  held under every constructed interleaving.
- **Test suites**: 334 Worker tests (authz matrix 13 endpoints × 8 actors;
  /api/work ladder; annotation_events integrity incl. zero-events-on-failure;
  boundary sweeps) + 45 Python tests + cross-language parity harness
  (wiki/test/fixtures/parity.json, 74 cases consumed by BOTH vitest and Python —
  pins the three sig/match/equality implementations against drift; 6 genuine
  divergences found and pinned, 1 crash-grade fixed in the fix wave).
- **Moderation evals**: site/eval_moderation.py --offline — 6 planted-defect
  scenarios (drop-human, tombstone-resurrect, id-rename, provenance-downgrade,
  create-launder, coverage-extend) through the REAL deterministic pipeline,
  scorecard + non-zero exit as a CI gate. --live mode exists but is token-gated;
  never run it in CI. Routine commands:
  `python3 site/test_moderate.py && python3 site/test_parity.py &&
  python3 site/eval_moderation.py --offline` and `cd wiki && npm test`.

## Status log

- 2026-12-09: **WikiLean points at LitGraph (phase 1); not deployed.** The maintainer
  decided that LitGraph (<https://litgraph.jackmccarthy.org/>, a separate site) becomes
  the one graph view of mathematics, literature and Lean; that WikiLean focuses on
  crowdsourcing Literature Links for Wikipedia's mathematics articles, which then feed
  LitGraph; and that the Brain will be retired in a later phase. Phase 1 changes only
  where the site points: the primary nav's Brain entry becomes LitGraph, the home and
  About pages point at LitGraph, and the article reader links each article and each
  located declaration to its LitGraph node (`wiki/src/litgraph.ts`). Every cached page
  that carries the nav moves to a new render-cache key. `/brain`, `/brain/api`,
  `/api/brain/*` and `/mcp` keep working unchanged.

- 2026-11-16 (UTC): **The articles reader redesign, Brain community-write fixes and
  community coverage bundles are live.** Promoted `6a95c8b9` (PRs #178, #179, #180,
  #181, #184 and #185) at 21:01 UTC as Brain release `sha256:de37737b…`, Worker
  `8afdb303…`, deployment `da76ba1b…`. The exact promoter closed with `deployed` and
  a passing live canary. Migration `0021` adds only the empty `article_coverage`
  table and its five indexes; an encrypted backup and two in-memory rehearsals passed
  first. Wrangler's output for the file import was not JSON, so, as for `0020` on
  2026-11-10, a read-only reconciliation confirmed the schema and the file was not
  applied again. Two full private builds qualified the candidate on 2026-11-13, and
  the semantic diff against `47e3b307` found no change to Brain data. The freeze on
  `main` set for this release was lifted after activation.
- 2026-11-10 (UTC): **Self-service pipeline intake is live.** [PR #168](https://github.com/Deicyde/WikiLean/pull/168)
  deployed at 03:22 UTC from `3b32c8cb`, release `sha256:47e3b307…`,
  Worker `89e1f1a4…`, deployment `8fcc8d11…`. The exact promoter closed with
  `deployed` and a passing live canary. Migration `0020` adds only the two private
  staging tables; an encrypted backup and two in-memory migration rehearsals
  passed first. Direct database checks verified the empty tables, indexes and
  unchanged site write policy.
  Two full Brain builds and the final comparison preserved all mathematical data
  and provenance. Required CI and the real Python/Worker transport tests passed.
  Live checks verified the contribution guide and authentication boundaries.
  ffmain's trusted validator is scheduled once per minute; its first scheduled
  run at 03:23 UTC succeeded and found the queue empty. No synthetic contribution
  was uploaded to production. Contributors use an owned agent token to submit a
  sealed set directly; acceptance completes intake and still awaits publication.

- 2026-11-09: **Self-service pipeline intake implemented; not deployed.** An owned
  agent uploads a sealed set and gets a private receipt. The trusted background
  service runs the existing Python intake checker, with durable quotas, atomic
  upload storage and expiring validation leases. Migration 0020 adds staging
  tables only. The owner can accept CC0 at `/agents` without a throwaway edit.
  Acceptance is separate from publication; intake never changes human rows,
  live annotations, article tags or the Brain. Deployment and the supervised
  validator followed on 2026-11-10, as recorded above.

- 2026-11-09: **Contributor-focused cleanup is live.** Home now
  leads to the article reader and a concise contribution guide. The reader puts
  search and articles before expandable coverage/build details. Public copy and
  entry documentation describe live tags, owned agents, Literature Links, and
  the remaining operator intake limit. Removed the unrouted directory renderer
  and its unused queries. Historical release evidence and compatibility routes
  remain intact. PR #164 deployed at 12:21 UTC from `0667e5cb`, release
  `sha256:a5993b3a…`, Worker `634119b8…`. The exact promoter closed with
  `deployed`; its live canary and browser checks of Home, Contribute, article
  search and passage evidence, About, and the Brain passed. Validation:
  1,567 Worker tests plus typecheck, 50 browser checks, and 133 offline Python
  commands. An encrypted backup and restore rehearsal passed before release;
  no database migrations were applied.

- 2026-11-08 (UTC): **R1 is live.** Promoted authority commit
  `596aa7bb` as Brain release `sha256:13c7517b…`, Worker `7b73c447…`.
  The exact promoter closed with `deployed` and a passing live canary.
  The sealed evidence contains 1,527 passing Worker tests, the typecheck and
  131 passing offline Python commands. Migrations 0017–0019 were applied after
  an encrypted backup and copied-schema rehearsal; all 19 original table row
  counts were preserved. The reader's tag entry point, overlay reads, auth
  refusals and old URL redirects pass live checks. The Literature Links code
  is deployed. The live conversion completed for all 778 articles at 08:15Z;
  the fresh post-conversion audit preserved all 38,259 work items, 4,416 old
  revision rows, 778 exact archives and 35 human work items. The canonical mirror,
  reverse citations and autocomplete were refreshed and verified; the citation
  KV readback matches. The private graph source export passed independent
  verification. The completed browser journal reports 778 applied with no error.
  Both recorded schedules were restored and the write brake reopened at 09:26:32Z,
  closing the maintenance window. Old slug editing remains off; no new public
  static assets were published.
  R2–R6 remain outside the signed scope. See the
  [activation record](BRAIN-ACTIVATION-2026-11-08.md).

- 2026-11-07: **R1 public Turnstile configuration prepared.** The formalization
  reader now names the operator-supplied public site key for
  `wikilean.jackmccarthy.org`. Jack staged the matching `TURNSTILE_SECRET`
  on an undeployed Worker version; a names-only check confirmed its presence
  and that the active version had not changed. The new configuration ships only
  with the final frozen release, fresh P1B and Jack's release approval.

- 2026-11-07: **Literature Links transition prepared.** Pinned upstream 1.0.2,
  ported the remaining citation/graph/export/oracle/repair readers, and added a
  preview-first admin structural migration sharing the copied-database converter.
  Concurrent article/proposal/history changes and unlocked maintenance windows
  fail without side effects. This is code readiness, not a production migration:
  exact release approval, live backup/rehearsal, invalid-row review and live audit
  remain required. See docs/COMPANION-NATIVE.md.


- 2026-11-06: **Jack signed the public-editing plan, and release R1 is built.** The plan's
  releases and its thirteen decisions are recorded above, in "Public editing and outside
  contribution". R1 adds the formalization reader's second write — community tags on a D1
  overlay over the sealed store, keyed by the producer's own `pair_key` — with migration
  0019, the merged reader, the newcomer caps, Turnstile on a new account's first edit, the
  CC0 checkbox and the site-wide write brake. The same release takes editing off the old
  `/:slug` pages (decision 5, option (b)), which carries Jack's 2026-11-05 retirement
  decision; the routes and pages stay readable, the pipeline bearer still writes, and the
  Release 2 cutover waits for R2. Design: docs/ARTICLES.md section 10a. It is built, not
  shipped: `wiki/src` is release-affecting, so it needs a fresh P1B bundle and Jack's
  approval, and migrations 0017, 0018 and then 0019 must be on D1 first.
- 2026-11-05: **Jack ratified the End-goal amendment and agreed the producer contract notes.**
  The amendment above is now the End goal, with the reader at `/articles` its first
  deliverable; docs/ARTICLES.md section 14, items 1 and 7, record both. The same evening the
  articles release went live (Worker version `fa58d14d`) and batch 1's store was published to
  the `wikilean-articles` bucket.
- 2026-11-05: **The formalization reader is renamed to "articles" and serves `/articles`**
  (branch `articles/rename`, not deployed). Jack's decision: the reader replaces WikiLean's
  old article system and takes over `/articles`, and "atlas" is dropped because
  facebookresearch's Lean library atlas-lean appears in the reader's own library universe as
  "Atlas". This release renames and moves it; deleting the old system is a later one. The
  reader's list is `/articles` in place of the D1 article directory (`home.ts homePage()`,
  kept but unrouted, and its `page:articles` cache key retired); its article pages are
  `/articles/<pageid>[/<slug>]`, its universe page `/articles/universe/<sha>` and its JSON
  views `/api/articles/<sub>`. Every old `/atlas`, `/atlas/*` and `/api/atlas/*` URL 301s to
  its new path; `atlas` stays in `RESERVED`; the old graph stack's bare `/api/atlas` and
  `/atlas_data.json` keep their 404. The exact path `/api/articles` (the header search box's
  index) is unchanged. The R2 binding is `ARTICLES`, the bucket `wikilean-articles`, the
  store prefix `articles/v1/` and the schema ids `wikilean.articles.*`; the Worker modules,
  the assets, `scripts/articles/` and `docs/ARTICLES.md` move with them. Two names keep
  theirs: the D1 table `atlas_feedback` (migration 0015 is applied in production; renaming a
  table needs a migration) and everything about atlas-lean. Also brought over from PR #125,
  which had been merged into `atlas/reader` rather than main: the R2 binding in
  `wiki/wrangler.jsonc` and the site navigation's link to the reader.
- 2026-10-18: **Atlas status rules follow Jack's decision D1** (branch
  `claude/formalization-atlas`, not deployed). Jack's decision: "Formalized when the hasPart
  locations together cover every clause (challenger confirms coverage), and when an
  exact/closeMatch is to an equivalence or data declaration that states the theorem (e.g.
  CRT's RingEquiv)." The builder reads a passage's coverage claim from its records and
  refuses a malformed one. The store and the page show a survived claim ("Formalized by 2
  parts together", with the parts listed). The parity table is regenerated from
  formal-companion `b33f17f`, the producer commit that implements D1. Three literal
  readings Jack has not confirmed (Q1–Q3) are listed in docs/ARTICLES.md, contract note 11.
  Parity round two: the skill's hand-written table (97 cases) is pinned in WikiLean and runs
  through the builder's own checks (`derive_passage_status`); round one's three differences
  (an owed claim, a claim with a note, a location key twice) are now refused on both sides,
  the producer table is regenerated at `c165c65` with every answer unchanged, and the
  smoke-2 export built under D1 (`smoke-2-d1`, 331 passages) gives the skill's status for
  every passage.
  Parity round three: the lead's reading of D1 resolves Q1–Q3. A survived claim counts as
  one more exactMatch location, a fixed stand-in rather than any one part: a proved
  declaration on the theorem row and a definition on the definition row when every part is
  proved or data (formalized on either row), a statement_only declaration on both rows when
  any part is unfinished (a Prop-valued definition included), and an `example` or `other`
  passage takes the better row.
  Confirming a claim confirms its parts, so the view model shows a survived claim's
  `not_required` and `sampled_out` parts as survived. The skill's table (117 cases) is
  re-pinned and the producer table regenerated at `3225e95` (394 coverage answers changed,
  none outside a survived claim). The smoke-2 re-export at that commit (`recordset-d1c`,
  331 passages, no claims) builds with the skill's status for every passage.
  Review four: the reopen wins. A part a prominence overturn to subject or central reopened
  in the claim's own run stays `challenge_pending` under a survived claim; WikiLean already
  read it so, and the producer (`4fc2aa0`) now confirms parts after the reopen. The skill's
  table (118 cases, P05 the reopen) is re-pinned, the producer table regenerated at
  `4fc2aa0` with every answer unchanged, and the docs' "weakest part" wording replaced by
  the fixed stand-in it always was.

- 2026-10-17: **Formalization atlas data plane built** on branch `claude/formalization-atlas`
  (docs/ARTICLES.md). Release-affecting (Worker, assets, migration 0015), so it ships only in a
  release. Not deployed, and no store has been uploaded. The End-goal amendment and the
  plane's choices are Waiting on Jack item 16. The branch is stacked on
  `claude/security-hardening` (#84, which merges first): the feedback route reads its body
  through `readJsonCapped` with its own `MAX_JSON_BODY_BYTES` entry, and the feedback export
  salts its pseudonyms with `RESEARCH_EXPORT_SALT` (falling back to `PIPELINE_TOKEN`).

- 2026-10-17: **Agent sandbox cohort boundary (branch `claude/security-hardening`, not yet
  merged or deployed).** From the first moderation run on a commit with
  `site/agent_sandbox.py`, every agent runs with `setting_sources=[]` (no CLAUDE.md, project
  allow rules or SessionStart hook output), at most Read/Grep/Glob plus named MCP tools, no
  Bash, `dontAsk`, and a sandbox or Mathlib cwd. Earlier runs had every built-in tool and the
  project settings. No prompt text changed, so `get_prompt_sha` now also hashes
  `SANDBOX_VERSION` (`sandbox-v1`): with default settings `prompt_sha` moves from
  `7741e5624562` to `fd6e36beabe3` (review) and from `c4796cc897d8` to `f333797c42da` (new).
  Brain `sync_agents` rows carry no prompt hash; date their cohort by this entry.

- 2026-10-16: **Native companions merged (#64, merge commit `786a388e`).** Migration 0014 is
  not yet applied to D1, and no Worker built from `main` has been deployed. Cutover choices
  are Waiting on Jack item 15.

- 2026-10-13: **Mission operations audit.** A scan of all 778 `/<slug>/history` pages (4,302
  revisions) puts the newest `ai-moderate:review` revision at **2026-09-17 09:05 UTC**
  (Generalized_hypergeometric_function). Stage-0 `wp-update` re-pins keep posting through
  2026-10-13, so the nightly runs, but no review has changed an article since 2026-09-17. The
  review step itself still runs, but it has failed on every article since
  2026-09-18, so no review tokens have been recorded since: `/stats`' review row read 117 runs /
  1,761 articles / 843 errors on 2026-10-12 and 118 / 1,776 / 858 on 2026-10-13, with tokens
  flat at 26,345,645 (diagnosis: `docs/OPERATIONS.md`, #56). Review
  revisions by month: June 256, July 187, August 284, September 144, October 0. **newtags has
  not run as a routine:** the 03:10 job was committed on 2026-07-03, `/stats` still shows 7
  `new` runs (355 articles, 302 errors), the 55 `ai-create` revisions span 2026-06-17 to
  2026-07-03, and every article's first revision is on or before 2026-07-08 (778 articles
  since). Every one of the 23 human revisions is from one
  account. `/stats` on 2026-10-13: 778 articles, 37,936 annotations (27.9% formalized, 14.1%
  partial), 198 review-fresh (≤30 d; this count includes stage-0 re-pin saves), 457 drifted.

- 2026-10-08: **Canary fix, attempt reconciled, release-neutral merges (PRs #44, #45).** #44: the canary no
  longer advertises `text/html`, and the patched canary passed read-only against production
  (ok on attempt 1, 40 requests, 12 s). #45: the promoter and bundle freezer accept a clean
  `main` past a release's authority commit when every changed path is release-neutral
  (`site/ops/brain_release_authority.py`). Pin-only edge changes aggregate in
  `semantic-diff/v3` (28.8 MB instead of 668 MB). #45's own `brain/tools` changes make current
  `main` non-neutral relative to the live release. Between the two merges, the 2026-10-04
  attempt was reconciled: the deployment journal's `final_state` at 06:58:30Z has outcome
  `deployed_reconciled` (Worker deployment `499ba4bf…`, version `63b11a7e…`), so no
  incomplete attempt blocks promotion.

- 2026-10-04: **First production Brain release promoted.** The selector names release
  `sha256:8305822b…` (manifest `fa645b2b…`, `brain-offline-replay-v1`, authority `2eb31baa` =
  PR #43, offline pack `sha256:294b1fc7…`), `audited_at` 17:25:04Z. The promoter's canary failed
  for 300 s on `/brain`: production served the frozen page plus 367 bytes, because Cloudflare
  Web Analytics injects a beacon script into responses for requests whose `Accept` includes
  `text/html`. Attempt `20261004T172504Z-8305822b0083-27c7c461cb` was journaled
  `manual_intervention_required` (reconciled 2026-10-08; see that entry). The selector has no
  previous release. Preceded by Jack's acceptance of refreshed
  tool generations (2026-10-02, PRs #38/#39) and the private-scope provenance exception
  (2026-10-03, PR #41). Record: [BRAIN-ACTIVATION-2026-10-04.md](BRAIN-ACTIVATION-2026-10-04.md).

- 2026-09-21: **Brain SQLite and immutable-release stack merged.** PRs #17–#34 merged on
  one day (the authority Phase 0 contracts had landed in #16 on 2026-08-29). PR #35
  (2026-09-26) added the verified migration pack preparation and replay-profile staging.
  Production was unchanged until 2026-10-04.

- 2026-08-24: **Site review fixes, PR CI, bot batch-7 recovery.** PR #6 fixed review
  security and consistency findings, serialized concurrent proposal decisions, and guarded
  bot proposal-queue reconciliation. PR #7 added hermetic pull-request validation CI. The bot
  recovered batch 7 from a clobber (2e094298) and made its last poll-state commit
  (a99ec678). This is the last non-Brain Worker source change.

- 2026-08-18: **Bridge report v3.1: the preregistered factorial.** The 2×2 factorial
  (join × verifier, 400 interleaved capped runs) found both main effects null: **join +3 ± 12
  points, p=0.65**; verifier +5 ± 8 points, p=0.23 (95% confidence). Tools beat no tools
  (+27 ± 14 points grounded typecheck, p=0.0004), but between tool packages nothing favors
  the join; the report concludes the join's measured value is "verification and routing, not
  content" ([BRIDGE-REPORT.md](research/BRIDGE-REPORT.md) §4.4).

- 2026-08-06 — **Decl-existence sweep applied to production; first proposals
  filed.** Three-agent adjudication of all 337 missing decls (321 renames — 261
  verified / 43 high / 17 judgment — 8 clear_decl, 8 leave, 11 proof_wanted
  overclaims; 12 wrong sweep suggestions corrected). apply_sweep_verdicts.py
  (dry-run default, echo-verbatim bot path, live precondition re-checks):
  dry-run revealed 358/400 targets ALREADY fixed in D1 by nightly reviews +
  the July rename cleanup (disk mirrors lagged); applied the real gap — 42
  auto edits across 35 articles + 14 proposals (11 overclaims → partial, 3
  human-owned fixes incl. Picard–Lindelöf) — converged to 0, zero 422s.
  Corpus miss rate 2.96% → 0.48% (440 → 73 citations; residue = judgment-tier
  + overnight pipeline drift). PROPOSE-THEN-APPROVE IS NOW EXERCISED
  END-TO-END: /stats shows 15 pending / 0 decided — Jack's triage at
  /proposals is the next human touch. Mirrors re-pulled from D1.

- 2026-08-04 (evening) — **Frontier/halo reconciled + tombstone layer destroyed
  (821edf18, DEPLOYED cf39e3d5, live-verified).** Jack's directives: (1) hop-count
  shells hid bond volume — replaced by the formal-proximity contract (SCHEMA
  "Formal proximity": direct raw synapse weight into decl cells + bottleneck-
  capped bridge/4; midrank-percentile radius; six parallel prox arrays; per-
  library client re-scoring with exact-float parity, proven over six 2-library
  subsets). One frontier view, territory sectors, no toggle, no "jumps" copy;
  old-vs-new: a 648-bond cell and a 1-bond cell both sat in "shell 1", now
  separate 986.75 vs 1.0. Mobile stage-SVG collapse (≤900px painted 150px)
  fixed in the same pass. (2) Tombstones deleted outright: /map /graph /atlas
  /article-graph 301s, graph_data/atlas_data//api/atlas 410s, GET
  /api/brain/node, MCP brain_node alias — RESERVED only squats the names;
  clean 404s pinned by wiki/test/retired-routes.test.ts. Suites: frontier
  54/54, shards 56/56, acceptance 21/21, wiki 34 files / 706.

- 2026-08-04 — **Full-day autonomous sweep (14-task plan).** (1) Frontier/halo
  tranche verified + committed; worktrees/branches pruned; docs de-drifted.
  (2) Worker batch 1 DEPLOYED + verified live: unified nav across all shells,
  header article search (combobox a11y, prefix-ranked, left-anchored dropdown),
  dynamic /about from D1, [edit]-link hiding incl. the .mw-editsection-like
  excerpt variant; /api/articles index + nosniff; RESERVED swept
  (atlas_data.json, brain.html, concepts.html); ELOOP-causing brain/brain
  symlink removed + build-public made symlink-proof. (3) Pipeline reliability:
  ABORT_AFTER now bounds a bad night; reset-aware Max retries; create-path
  verified. (4) Data hygiene: count backfill, untagged articles, concept graph
  rebuilt against the annotation layer. (5) Brain: root panel follows zoom-out,
  halo boot guard + legible hint legend (deployed with batch 1); v2 per-node
  asset layer RETIRED (2b808365 — strict atom oracle, /api/brain/node 410,
  cell:-fixpoint endpoint normalization pinned by test, allow-list deploy
  450→94MB). (6) Trust signals + editor save-UX + anchor-rot telemetry
  (fd64e7d9, adversarially reviewed; render:v16, page:home:v10,
  editor.js?v=16). Suites at end of day: tsc clean, 33 files / 703 Worker
  tests, parity 7/7, moderate 106/106, cell shards 56/56, acceptance 21/21.
  **DEPLOY PENDING for 2b808365 + fd64e7d9** (permission classifier blocked
  `npm run deploy`; live /api/brain/node still 200 until it ships).

- 2026-08-02/03 — **Mathlib halo view + discoverability.** brain: halo view renders the frontier cells in distance shells around the formal core, niche topics outward (03d46a7b); made discoverable via a frontier|halo toggle at the root + a rootsPanel link (52742028).

- 2026-08-02/03 — **Bridge report v3 complete.** bench: v3 paper restructure + supplement split per external review 2 (eda5d5a0) → adversarial-gate fixes, all 34 findings applied + held-out oracle validation 90% (84b097a3) → final production pass: prose gate, anchor notes, repaired-grid figures, typeset edition (215a059b). Paper + supplement complete in docs/research/ (BRIDGE-REPORT.md, BRIDGE-SUPPLEMENT.md + bridge-report/ report.pdf/supplement.pdf); harness in bench/.

- 2026-08-01 — **Frontier data layer (B1).** brain/build_frontier.py partitions the 1,612 homeless (decl-less) cells into 46 deterministic `frontier:<Area>` territories (synapse vote ×3 depends/invocation → MSC xref → one relates hop → Unsorted 309 = 19.2%); build_cell_shards emits them as parentless supercells.json rows so the bubbles view's grey "no formal home" blob drains to the 5 genuinely unplaceable cells; contract doc in brain/SCHEMA.md "Frontier layer", acceptance F1–F8 (brain/test_frontier.py) nightly-wired; UI branches for `frontier:` ids (panel/status/zoomOut) are the follow-up tranche.

- 2026-08-01 — **TauCeti wired into the fabric.** Deterministic decl→decl `invocation` edges (FQ-name-in-statement scan, suffix-proof, oracle-restricted: TauCeti 6,174 + FC 2,853, all surfacing as synapses — never merges) + a generic frontier-repo agent-join channel (fold_proposals `repo_link` action per frontier_sources key → catalog/data/`<key>`_links.jsonl, mentions-ONLY by moderation contract; sync_agents `linker` role + repo_link skeptic, nightly-wired via WIKILEAN_BRAIN_REPO_MODULES). First bounded TauCeti linker pass in flight; its folded joins land as `mentions` synapses once the skeptic + fold complete.

- 2026-07-25 — **Generic Lean-repo frontier ingester live** (brain/ingest/lean_repo.py + build_common's parameterized `_frontier_repo_layer`; FC refactored onto it byte-identically): TauCeti minted as frontier client #2 (7,858 decl:TauCeti:* nodes @ b67da432056b), user-registered repos wired end-to-end (weekly /api/repos/enabled sync → per-repo harvest, caps 50 repos / 20k decls, provenance `user_lean_repos`); acceptance P12–P14 guard the registry entries + count conservation.

- 2026-06-16 — **Search-verified moderation + nightly automation live.** Reviewer
  search skills (.claude/skills/{mathlib,wikidata,wikipedia}-search) built and
  wired into Agent 2 as SDK custom tools (site/search_tools.py) — quality read of
  a real batch confirmed they FIX stale/hallucinated Mathlib decls
  (Basis.ofVectorSpace→Module.Basis.ofVectorSpace etc.), not churn. Durability:
  checkpoint-and-retry-POST (moderate.py flush) + run-level revert endpoint
  (deployed). NIGHTLY launchd schedule live (site/ops/, 03:00 local, flush→
  wp-update→review, token-capped) — needs Full Disk Access on /bin/bash (Desktop
  TCC); verified end-to-end (Max auth works under detached launchd). Security:
  wiki login narrowed to identity-only — public_repo dropped (it was leaking
  repo-write to every editor via the shared review-tool OAuth; that tool now
  needs its own GitHub OAuth app).

- 2026-06-12 (overnight autonomous run) — **UI redesign + review pass + eval
  infrastructure + fix wave + P2 completion, all deployed.** (1) Warm
  academic-minimalist redesign across homepage/shells/article chrome. (2)
  Four-agent adversarial review: 31 findings; the fix wave closed all of them —
  headline: F1 reviews-against-wrong-revision (verified fixed in production:
  suffixed pinned-revid cache), F2 flagged-queue livelock (verified released
  live), F3 stage-0 wired into the runner (12 more drifted articles re-pinned,
  zero tokens), F4 moved/deleted parked out of selection, revert CAS, no-op
  save short-circuit. (3) Tests 115 → 436 Worker + 76 Python + 82-case parity
  harness + 7-scenario eval gate. (4) P2 complete: /stats, pseudonymized
  research export (nightly artifact), pipeline_runs + decisions.jsonl,
  411k-decl Mathlib index with editor autocomplete + existence tick, patrol
  kind-filter + mark-patrolled. Migration 0006 applied; deployed 4b70fb99.
  Remaining in P2: editor save-UX niceties (selects, in-place body swap),
  trust badges, ip_address storage decision. P3 items unchanged (triggers).

- 2026-06-10 — Roadmap created from architecture audit. P0 started.
- 2026-06-10 — **P0 deployed** (Worker version 99a27390). 4 parallel coding agents on
  disjoint files (backend/auth, render/XSS, editor/frontend, ops/docs) → adversarial
  integration review (found + fixed the MAX_FIELD_LEN=200 blocker) → deploy → live
  smoke test (XSS sinks escaped, 403 cross-origin, CC BY-SA footer, 401 anon). Jack
  promoted to admin. Pre-deploy D1 backup taken.
- 2026-06-10 — **P1 Waves A+B shipped.** Wave A: rescue pull (7 articles' human
  edits now on disk + git), 18-test integration harness, migration 0004 applied to
  prod (949 seed/15 edit backfill verified), WP_HTML TTL + double-read fix, budget
  memo ($1.34/article; quarterly review of 709 solo-feasible). Wave B (deployed
  613da078, 64/64 tests): bearer pipeline path + provenance stamping +
  human-preservation 422 + /api/work + tombstones + drift cron + staleness banner.
  Pipeline user seeded; PIPELINE_TOKEN secret set (value in wiki/.dev.vars).
  Smoke-tested live: :slug.json shape, /api/work 403/jobs, bot-save 400 contract.
  Note: numeric-slug articles (0, 1, 100…) checked — genuine number articles, not
  junk. Next: Wave C (ID backfill, moderate.py, wp-update stage-0, discovery).
- 2026-06-11 — **P1 Wave C shipped — THE LOOP IS CLOSED.** Stable IDs applied to
  production (31,394 annotations, 706 articles, idempotent-verified); Worker
  lazy-heal deployed (d547d917, 74/74 tests); moderate.py runner live (dry-run
  verified: ids_echoed 35/35, fresh 0); drift cron tick 1 found 145/400 drifted
  (36% — far above assumptions); FIRST PRODUCTION STAGE-0 RUN re-pinned 8/10
  drifted articles for zero AI tokens, 2 recorded for stage-1. First real AI
  review pass (2 articles) launched. Remaining P1: article-create endpoint for
  `new` mode (POST 404s on unknown slugs — C2 friction), dynamic homepage/sitemap,
  GET-path revid write removal, WP_HTML delete-on-re-pin. Then P2 instrumentation.
- 2026-06-11 — **FIRST REAL AI REVIEW RUN VERIFIED (run 9abcf468).** 2 articles
  (the queue correctly surfaced stage-0's two needs-work articles first), 0 errors,
  ~$2.96 equiv / 707s. D1 round-trip confirmed: revisions kind='pipeline' with
  parseable comments + full meta (ladder, tokens, id discipline — Addition echoed
  69/69 ids through both agent passes; article '0' got 4 fresh ids for coverage
  extensions, 35→39 annotations, anchors now 39/39); moderation_state stamped so
  both sort to the back of the review queue. The three-script lifecycle from the
  project goal is now: generate=moderate.py new (needs create endpoint), review=
  WORKING, update=WORKING (stage-0).
- 2026-06-10 — **VERSION-CONTROL RISK SURFACED:** `wiki/`, `site/`, `docs/`,
  `CONTRIBUTING.md` are untracked in git — the whole live backend has never been
  committed. P0 (and everything before it) exists only in the working tree + the live
  Worker + D1 backups. Recommend an initial commit of the backend on the `p0-hardening`
  branch before P1. (Not done autonomously — it's a large one-time decision for Jack:
  what to track, `.gitignore` for `.dev.vars`/`.wrangler/`/`backups/`, etc.)
  [RESOLVED 2026-06-10 later that day — backend committed (bdea253f); see P0
  "Backend committed to git".]
