# CLAUDE.md — WikiLean

Auto-loaded every session. **Durable conventions + invariants only.** Live state comes
from `python3 manage/status.py` (a SessionStart hook runs it) and the live site (`/stats`,
`/assets/brain/current.json`); evolving facts live in `docs/`: the `docs/ROADMAP.md` status
log, the Brain checkpoint named by `docs/BRAIN-SQLITE-HANDOFF.md`, and
`docs/BRAIN-ACTIVATION-2026-10-04.md` for production. Agent memory is per-host and may be
empty, so don't rely on it. `docs/ROADMAP.md` is the canonical plan; `HANDOFF.md` is the
onboarding map. When this file contradicts the code, trust the code and fix this file.

## What WikiLean is

An annotated-Wikipedia math mirror where every statement carries its **Mathlib**
formalization status — an experiment in **human + AI database moderation** (collecting
interaction data is a first-class goal; clean UI matters). Three components share the repo:

1. **The wiki** (`wiki/`) — the live site: a Cloudflare Worker (Hono + Drizzle/D1 +
   better-auth). LIVE at https://wikilean.jackmccarthy.org.
2. **The `@[wikidata]` tagging bot** (`bot/`) — automated PRs into
   `leanprover-community/mathlib4` (from fork `Deicyde/mathlib4`), gated by human review;
   runs unattended on GitHub Actions.
3. **Wikifunctions** (`wikifunctions/`): the QID → Wikifunctions ZID → Mathlib data
   pipeline behind `/wikifunctions`. The verification project (Lean proofs, spec corpus)
   moved to `Deicyde/wikifunctions` on 2026-07-02.

Mission = three routine AI operations: (1) generate annotations for new articles,
(2) review/correct existing ones, (3) update on Wikipedia drift.

## Where things live

| What | Where |
|---|---|
| Live site (Worker) | `wiki/` — entry `wiki/src/index.ts` (`export default { fetch, scheduled }`) |
| Annotation data | `site/annotations/*.json` — disk is cache/backup; **D1 is canonical** |
| Tagging bot | `bot/` + `.github/workflows/wikidata-poll.yml`; live state on the `bot-state` branch (`bot/state/` on main is a frozen snapshot; see `bot/README.md`) |
| Tag catalog | `catalog/data/*.jsonl` |
| Management control plane | `manage/` — centrality × coverage → worklists (see `manage/README.md`) |
| The Brain (map of mathematics) | `brain/` pipeline → `site/build_brain_page.py` + `brain/build_shards.py` → **`/brain`** (bubbles/web/ego/explorer; contract `brain/SCHEMA.md`; design `docs/BRAIN-V2.md`). v2 adds `ext` nodes (10 external DBs via `brain/ingest/*.py` → `catalog/data/external/`), `links` edges, `unit` cards, `f` facet bits. The old graph stack is **deleted** (retired 2026-07-10, tombstones destroyed 2026-08-04): `/map`, `/map-v2`, `/graph`, `/article-graph`, `/graph_data.json`, `/atlas_data.json`, the bare `/api/atlas` and `GET /api/brain/node` answer plain 404s — `RESERVED` (index.ts) only squats the names (`/atlas` is not among them: it carried the formalization reader until 2026-11-05 and now 301s to `/articles`, below); agents use `/api/brain/*` + `POST /mcp` (docs: `/mcp` in a browser, which other clients get as a JSON 405, and `/brain/api`). `catalog/data/source_registry.json` = provenance single-source-of-truth. |
| Wikibrain agent API + MCP | `wiki/src/brain-api.ts` (release-qualified, rate-limited reads: `GET /api/brain/{cell,unit,transfer,neighborhood,snippets,filter,search,decl,premises,bridge}`; reference page `GET /brain/api`) + `wiki/src/brain-edits.ts` (community overlay in D1: `POST /api/brain/edge`, `GET /api/brain/edges` (read), `POST /api/brain/node`, `DELETE /api/brain/{edge,node}/:id` or `POST …/:id/delete`, `POST /api/brain/quickstatements`) + `wiki/src/mcp.ts` (stateless streamable-HTTP MCP at `POST /mcp`, 9 tools); reference `docs/BRAIN-API.md` + live `/brain/api`; benchmark harness `bench/` (no_tools vs wikibrain arms) |
| Nightly ops | `site/ops/` (launchd; brain 02:20, moderate 03:20). newtags (03:10) has a plist but has not run as a routine job (evidence: ROADMAP status log, 2026-10-13); switching it on is Jack's decision. **Nightly host:** jobs run only on the one operator Mac where the LaunchAgents are installed and loaded, and the repo does not record which Mac that is. Check `launchctl print gui/$(id -u)/org.wikilean.moderate` before assuming a checkout runs anything; a checkout without them runs nothing. Tracked tunables in `nightly.env`, host-local paths in gitignored `nightly.local.env`, and generated plists via `nightly-launchd.py`. Community graduation is opt-in from an explicit sealed D1 bundle; nightly never acquires it implicitly. Brain nightly = `brain-nightly.sh`: cadenced ingest → canonical proposal-QID plan → sealed Wikidata entity acquisition only when nonempty → offline-only `fold_proposals` with the explicit verified bundle → unified `build_snapshot` (JSONL + generated local SQLite index) → `test_acceptance` (red aborts publish) → cells/shards → frozen-release verification + shadow staging/Worker checks only. Planning/acquisition/fold failure aborts the build; the Brain lock is never stolen by age and requires verified manual recovery. Nonzero `WIKILEAN_BRAIN_DEPLOY` is rejected. Exact production promotion is a separate approved operator action via `site/ops/brain-promote-release.sh`, an attested immutable public baseline, and a durable external journal. The Worker still serves static cell shards and D1 remains the community overlay; agent team `brain/sync_agents.py` (`WIKILEAN_BRAIN_AGENTS=1`) |
| Formalization reader (the articles plane) | Which WikiProject Mathematics passages are formalized in Lean, and where: design `docs/ARTICLES.md`. `scripts/articles/build_store.py` (CPython 3.12.13 or a later 3.12) turns one or several sealed locate record sets (formal-companion's export, `cf-locate-recordset/1` or `/2`), with optional side files it checks (passage text, Lean signatures, run provenance, each article's marked revision, an audit summary), into a static store, and `scripts/articles/upload_store.py` publishes a built store to the bucket (operator only, a dry run by default; `scripts/articles/UPLOAD.md`), with one exception: `scripts/articles/add_to_store.py` adds sealed statement sets to a published store from the store's own objects (byte for byte the full build; an article already in the store is never replaced, except that the first add to a store with no statement set rewrites every existing article and shard with the builder's `checked: true` stamp, and `check_add` proves nothing else changes; and except that `auto_publish.py locate`, run by the operator, puts the record set made from a statement set in that set's place), and `scripts/articles/auto_publish.py`, the intake container's publish pass, publishes each accepted statement set of an enrolled package that way while its switch is on, conditional writes, `current.json` last, every version journaled under `auto-publish/` in the same bucket for rollback (`docs/ARTICLES.md` section 6); the Worker reads it read-only via `wiki/src/articles.ts` (+ `articles-render.ts`, `articles-math.ts`, `libraries.ts`; assets `site/assets/articles{,-reader}.{css,js}`) through the R2 binding `ARTICLES` (`wiki/wrangler.jsonc` binds the private bucket `wikilean-articles`, which must exist before a deploy; unbound → every route of the plane 503s; `current.json` is the publish switch, and without it every route answers 503 too). Routes `/articles` (the list, which replaced the old D1 article directory on 2026-11-05), `/articles/:pageid[/:slug]` (the article reader; `?view=cards` the card list), `/articles/universe/:sha`, `/api/articles/<sub>`; every old `/atlas`, `/atlas/*` and `/api/atlas/*` URL 301s to its new path, and `atlas` stays in `RESERVED`. The exact path `/api/articles` is NOT the plane's: it is the header search box's index of WikiLean's own articles (`index.ts`), unchanged and not noindexed. The plane's pages enforce their own policy (`security.ts` `articlesCsp`); `/articles` and its reader pages are indexable and in the sitemap (Jack, 2026-12-02), while the card view (`?view=cards`, canonical to its reader page), `/articles/universe/*`, the JSON routes and the plane's errors stay `noindex` (`articles.ts` `articlesIndexable`), and an old `/:slug` page carries a canonical to its reader page or, uncovered, `noindex` (`pages.ts` `injectSlugRobots`), and anonymous reads take per-IP budgets (`articles-q`, `articles-read`, `articles-meta`); old article pages get a per-request summary box (never in the render cache), and the home page shows one real example from the store (`articlesExample`; no store, no block — it is the only page outside the plane that reads the binding). Its only D1 table is **`atlas_feedback`, which keeps its name** (migration 0015 is applied in production and renaming a table needs a migration; 0016, an optional index the operator may apply at any time, indexes `articles.wikipedia_title` for its slug lookup); it never writes annotations. |
| LitGraph links | Since the maintainer's decision of 2026-12-09 the site points at LitGraph (https://litgraph.jackmccarthy.org/, a separate site) where it pointed at the Brain: the primary nav's second entry, labelled `LitGraph` and never `aria-current` (`wiki/src/site-nav.ts`, mirrored byte for byte by `site/build_static_pages.py` `SITE_NAV` for the static 404, and in `site/render.py`); the home page's "See the whole graph" section and the About page's Literature Links sentence (`home.ts`); and in the reader an "Open in LitGraph" link in the About fold's "This page" section and a "LitGraph" link beside each located card's source link (`articles-render.ts`). The base URL, the `enc1` node encoding and the repository → library-token table live in `wiki/src/litgraph.ts`. `/brain`, `/brain/api`, `/api/brain/*` and `/mcp` are unchanged; `site/build_index.py` and `site/export_wikidata_rdf.py` (`concepts.html`) still carry a Brain nav entry. |
| Agent contributions | Self-serve agent tokens: `wiki/src/agents.ts` (page `/agents`, table `agent_tokens`, migrations 0017 and 0018; `/agents/connect` mints through the same route for `wikilean start` and posts the token to `http://127.0.0.1:<port>/callback`, the one page whose policy lets a form leave the site). An agent (role `agent`) writes **community tags on the formalization reader's overlay** (`POST /api/articles/tag`, `…/tag/:pair_key/state`; migration 0019) and Brain edges and nodes as `ai`; it may not change or remove a tag a person wrote, give feedback in the reader, or save an annotation at `/:slug` (editing is off there for everyone but the pipeline bearer). Doc: `docs/AGENT-CONTRIBUTIONS.md` |
| Community tags (the articles overlay) | Release R1 of the signed public-editing plan: `wiki/src/articles-overlay.ts` (keys, merge, caps, Turnstile), the three tag routes in `wiki/src/articles.ts`, `wiki/src/site-settings.ts` (the site-wide write brake and the `/:slug` editing switch), migration 0019. A tag is a D1 row keyed by the producer's `pair_key`, so a community tag of a declaration the pipeline already located **is that location's row**; the sealed store is never written and `/api/articles/article/:pageid` stays the sealed, cacheable view model. Doc: `docs/ARTICLES.md` section 10a |
| Coverage bundles (the same overlay) | "These 2 to 5 links together state this passage" (issue #173): table `article_coverage` (migration **0021**), `POST /api/articles/coverage` and `…/coverage/:bundle_key/state`, keyed by `bundle_key` = sha256 of the passage key and the sorted part pair keys. Same auth, CC0, brake, caps and agent rules as a tag. It counts only when every part is a live merged location whose relation is `hasPart`, judged by the TS port of the builder's stand-in (`articles-render.ts` `coverageStatus`, pinned against `scripts/articles/fixtures/status_parity{,-2,-3}.json`). Doc: `docs/ARTICLES.md` section 10a, "The coverage bundle" |
| Index downloads | `wiki/src/bundles.ts`: the declaration-index bundles outside contributors download with an owned agent token (`GET /api/index/bundles`, `…/<manifest sha256>`, `…/<sha>/files/<path>` with Range), streamed from the private R2 bucket `wikilean-contrib` (binding `CONTRIB`, read-only; unbound → 503). Registered by the pipeline bearer (`POST /api/index/bundles`) after `scripts/articles/upload_contrib.py` uploads one; migration 0022 (`index_bundles`, `index_downloads`, the download log and per-owner daily byte quota). The `index_downloads` row of `site_settings` is a lever that stays shut unless opened (`leverOpen`): migration 0022 seeds it `closed`. Doc: `docs/AGENT-CONTRIBUTIONS.md` |
| Work-package claims | `wiki/src/claims.ts`: outside contributors' agents claim the coordinator's work packages (`GET /api/packages`, `POST /api/claims`, `GET /api/claims/<id>/package`, `…/renew`, `…/submissions` to link intake receipts, `…/release`), each one planned run whose envelope is in `wikilean-contrib` at `packages/v1/<sha256>.json`. A package's `mode` is `extract` (an **extraction package**, the first work a contributor gets since Jack's 2026-12-10 ruling: a planned cut of a few articles whose result is a statement set, `scripts/pipeline/contribute/extract.py`; it names its universe's live bundle, which `bundle_sha256` requires, and its contributor never downloads it) or `locate`; a claim may name a `mode`, and one naming neither run nor mode takes a `locate` package. The pipeline bearer publishes (`POST /api/packages`), moves (`…/<run>/state`, which ends a live claim) and reads (`…/<run>/claims`, and a package's bytes at `…/<run>/package`, which intake needs) packages. `publish_package.py --extract`/`--check` and `plan_wave.py` (a wave and its publish kit) are the coordinator's tools. Leases of 24 h, at most 7 days; at most 2 live claims per owner across all agents, with no daily claim count limit; agent revocation ends its claims. Migration 0023 (`contrib_packages`, `contrib_claims`, `contrib_claim_submissions`). The `claims` row of `site_settings` is a lever that stays shut unless opened: migration 0023 seeds it `closed`. Doc: `docs/AGENT-CONTRIBUTIONS.md` |
| Statements, cut and not checked (phase 1) | The reader half of the statement-set design of 2026-11-12: an article built from a sealed statement set carries passages with `outcome: "unchecked"` and no status, a fifth summary status **`not_checked`**, `checked: false`, and a *tagging* universe nothing has searched. **`not_checked` is never folded into `not_formalized`** — they are opposite claims — on the article page, in `/articles`, in the summary box or in the dashboard totals; the overlay keeps that too (removing every community tag leaves a statement `not_checked`). The highlight is neutral and has its own swatch and pattern; the card says "Not checked yet — no library has been searched for this statement" and offers the Tag form and no Confirm/Report. Doc: `docs/ARTICLES.md` section 9a |
| Pipeline submissions | `wiki/src/submissions.ts`: owned-agent uploads and private receipts at `/api/submissions`, of a sealed record set or a sealed statement set (never the two mixed); `scripts/articles/submit.py` is the laptop client, `scripts/articles/intake_worker.py` is the trusted non-LLM validator (a statement set is checked by `verify_statements.py` against the extraction package its campaign names, which the validator fetches by sha; record sets take exactly the old road), run by `.github/workflows/intake-validator.yml` at its pinned `VALIDATOR_COMMIT` (and, once set up, every minute in a Cloudflare Container by the separate Worker `wikilean-intake`, `site/ops/intake-container/`, whose `VALIDATOR_COMMIT` file must equal the workflow's). Migration 0020 creates private staging tables. Validation uses the existing Literature Links checker; acceptance itself never publishes or changes human rows. While the secret `WIKILEAN_AUTO_PUBLISH` is `on`, `wikilean-intake` also runs a publish pass in a second Durable Object instance with its own lock and container (`scripts/articles/auto_publish.py pass`, at most every 2 minutes, at most five sets a pass, each its own version), which adds each statement set accepted for an enrolled extraction package (a wave's publish kit enrolls its runs) to the live articles store; off or missing, the cron never wakes it and nothing starts its container (`/health` only reads its record). The Actions workflow never publishes. Contract: `docs/INTAKE.md`; switch, tools and runbook: `site/ops/intake-container/README.md`. |
| Contributor CLI | `worker/` — the `wikilean` command a volunteer installs with `curl -LsSf https://wikilean.jackmccarthy.org/install.sh \| sh` (`worker/install.sh`; `/install.sh` is a 302 to it on main) or `uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"`; `wikilean start` (`worker/wikilean/start.py`) is the guided, rerunnable set-up, taking its token over the loopback from `/agents/connect`, and ends by offering `wikilean work --loop` (round after round until Ctrl-C; `--only <unit>` pins one kind of work, `--unit` is its hidden old name), which itself connects the account and sets up the pipeline when they are missing. Standard library Python 3.12; one unit of work a round (extract → review → tag → locate; `extract`, `worker/wikilean/extract.py`, runs whenever an extraction package is open and the checkout is configured) against the public routes with the volunteer's own agent token and their own Claude Code login. The token never reaches the model call, which gets an allowlisted environment, an empty temporary working directory and web search and fetch as its only tools (`--tools WebSearch,WebFetch`, or none with `--no-web`; office networks and VPNs should use `--no-web`), and every model answer is validated against the locate vocabulary and the decl index before a write. Release-neutral. Doc: `worker/README.md` |
| Plans/docs | `docs/` — `ROADMAP.md` canonical |
| Mathlib checkout | External, read-only, and host-configured through `WIKILEAN_MATHLIB` / `BRAIN_MATHLIB_CHECKOUT`; the bot's checkout must never be edited |

Repo remote: `origin` = `Deicyde/WikiLean`. Branch from `main`; PRs → `Deicyde/WikiLean`.

## Commands

Use Node 22 and Python 3.12. The JavaScript package root is `wiki/`; use `npm ci`
there to reproduce the lockfile exactly.

```bash
# Required, hermetic CI checks (Worker and Python; the browser tests below are required too)
cd wiki && npm ci
cd wiki && npm run test:ci         # typecheck + hermetic Worker tests
./scripts/ci-python.sh             # deterministic Python checks (run at repo root)

# Browser tests, required in CI (Chromium; local loopback only, no external requests)
cd wiki && npx playwright install chromium
cd wiki && npm run test:e2e

# Corpus-dependent local checks (not required fresh-checkout CI)
cd wiki && npm run test:corpus     # renderer/annotation/decl-index corpora
python3 brain/test_fold_xref.py    # real catalog + private decl cache/Mathlib checkout

# Site (wiki/). Production deploys ONLY via the exact promoter; see docs/BRAIN-RELEASE-RUNBOOK.md.
# `npm run deploy` refuses. Never run `wrangler deploy` directly: it uploads local wiki/src and
# wiki/public outside the promoter, replacing the Brain selector and the whole asset tree.
bash site/ops/brain-promote-release.sh sha256:<release-hex> --release-root <abs> ...  # see runbook
cd wiki && node --experimental-strip-types scripts/build-public.ts \
  --brain-release-manifest ../site/out/brain-releases/<manifest-hex>/release.json \
  --brain-release-dir ../site/out/brain-releases/<manifest-hex>       # verified assets; RUN FROM wiki/
# Tagging bot
gh workflow run wikidata-poll.yml --repo Deicyde/WikiLean
python3 bot/poll.py --mathlib /tmp/unused --decide     # act|wait for main's frozen snapshot, with YOUR gh login;
                                                       # exits non-zero (POLL_ERROR) on any gh failure. The CI
                                                       # poller's verdict is its latest workflow run.
# Management
python3 manage/status.py [--live]  # ground-truth snapshot (the SessionStart hook runs this)
python3 manage/refresh.py [--snapshot-bundle /absolute/path] # rebuild control plane
# Operator-only live read: the launcher enforces isolated CPython 3.12 (-I -S).
brain/acquire-d1-snapshot.sh [--store /absolute/private/snapshot/store]
# Proposal Wikidata acquisition: emit the exact plan first; skip acquisition for qids:[].
python3 brain/fold_proposals.py \
  --write-wikidata-request-plan /absolute/private/request-plan.json
brain/acquire-wikidata-entities.sh /absolute/private/request-plan.json \
  --store /absolute/private/entity-bundle/store
# Then rerun fold_proposals.py with --wikidata-entity-bundle <printed-absolute-path>.
```

## Hard invariants — do not break

**Site / D1**
- **`articles.revid` advances ONLY atomically with a re-anchored annotations payload** — the
  product's "stale-but-consistent" guarantee. `latest_revid` / `last_upstream_check` may be
  written freely and must **never** bump `version`.
- **D1 is canonical; never re-seed from disk.** Human edits live only in D1. Any new D1 write
  path outside the Worker must bump `version`, or readers see stale pages for up to 30 days.
- **`findLostHuman` 422 is the floor** — a bot save that drops/alters any `provenance:"human"`
  annotation (tombstones included) must 422. It is an anti-clobber guard, not a policy gate:
  under Human-at-boundaries (ROADMAP, ratified 2026-08-06) the PIPELINE_TOKEN bearer MAY
  decide proposals (approve/reject), and an AI approve that changes human bytes re-labels
  them `ai-moderated` — **AI-changed bytes are never left marked `human`, and bots never
  mint `human`** (endorse stays session-only; 403). Humans gate only cross-site pushes.
- **Render-cache keys are manually versioned + load-bearing** (currently `render:v29:`,
  `page:home:v21`, `page:articles-index:v1`, `page:about:v10`,
  `page:sitemap:v7`, `page:stats:v14`, `page:wikifunctions:v7`,
  `page:wikifunctions-verify:v7` — all in `index.ts`; `page:articles` is retired with the
  D1 article directory the formalization reader replaced at `/articles`) — bump the
  prefix whenever output bytes change, or readers get stale HTML for up to 30 days. Asset
  changes need `?v=` bumps.
- **The `RESERVED` set (`index.ts`) must list every non-article top-level path** or the
  `/:slug` catch-all swallows it. Provenance is matched by exact string
  (`human`/`ai-moderated`/`ai`) — don't rename.
- **The sealed articles store is never written** by the Worker: a new version comes only from `upload_store.py` or the intake container's publish pass (`auto_publish.py`). Community edits are a D1 overlay
  (`article_tags`) over it; `records_sha256` still holds and `/api/articles/records/:pageid`
  still passes its own hash check. Never merge the overlay into
  `/api/articles/article/:pageid`, which is `public, max-age=300`: the merge is per request,
  on pages that send no `Cache-Control`, so it needs no render-key bump.
- **Four rows in `site_settings` are operator levers, read per request, and need no release.**
  `site_write_mode` (`open` | anything else) is the site-wide write brake over every
  community write surface and every agent write; `slug_editing` (`on` | anything else) is
  the annotation plane's editing switch, which migration 0019 seeds `off`;
  `index_downloads` (`open` | anything else, a missing row included) serves the index
  bundles, and migration 0022 seeds it `closed`; `claims` (the same reading) takes new claims
  on work packages, and migration 0023 seeds it `closed`. All four fail in the safe direction;
  keep it that way.
- Schema changes go through ordered, numbered files in `wiki/migrations/`. **Remote migration
  tracking is out of sync**: the headers of `0009`, `0010` and `0012` say so, and all four of
  `0009`–`0012` give the manual command.
  Apply a new migration the same way, as an operator action after a D1 backup (`cd wiki && npm run backup:d1`; it needs `age` installed and `BACKUP_AGE_RECIPIENTS` exported, see `docs/BACKUP.md`):
  `cd wiki && npx wrangler d1 execute wikilean --remote --file=migrations/<NNNN_name>.sql`.
  Never `wrangler d1 migrations apply --remote`, which could re-run files the remote tracking
  table does not list (`0008`'s `ALTER TABLE … ADD COLUMN` fails on a re-run). Keep new files
  idempotent (`CREATE … IF NOT EXISTS`, as `0009`–`0012` are). SQLite has no
  `ADD COLUMN IF NOT EXISTS`, so an `ALTER TABLE … ADD COLUMN` migration is the exception:
  its header must say it is not idempotent and runs once, and the operator verifies it after
  applying (e.g. `SELECT name FROM pragma_table_info('<table>')`). Reconciling the remote
  `d1_migrations` table is an open operator task.

**Bot pipeline (deterministic — no LLM on the git path)**
- The ONLY LLM in the whole pipeline is `triage.py`. Gate / tag application / split / comments /
  table are plain fetch/parse/git/gh. Keep it that way.
- No local `lake build` on the live path. Fresh-clone runner: `git checkout -B <branch>
  FETCH_HEAD` (never `reset --hard`); **never `git add -A`** (stage explicit paths + leak guard).

**Brain acquisition / replay**
- `fold_proposals.py` is offline-only: emit its canonical Wikidata QID plan first, skip
  acquisition for an empty plan, otherwise pass the exact absolute bundle printed by
  `acquire-wikidata-entities.sh`. Never restore an implicit network fallback.
- Wikidata acquisition receipt/lineage logical IDs are clock-free. The bundle directory ID
  separately binds the exact canonical audit-bearing receipt and lineage bytes; do not
  collapse a later unchanged acquisition onto an older evidence generation. A bundle is not
  v3 source authority until its evidence is explicitly bound into a reviewed source plan.

**Security / credentials**
- **`docs/SECRETS.md` is the credential inventory** (every secret name, holder, scope, rotation,
  expiry) and lists the P0 production steps only the maintainer runs. Add a row there with any
  new secret; never write a value anywhere.
- `.github/workflows/ci.yml` is validation only: read-only repository permissions, checkout
  credentials disabled, no secrets, no deployments, no production writes, and no token-consuming
  agent calls. Its `required` job aggregates the hermetic `worker` and `python` gates, the
  loopback-only `browser` gate, the hermetic `intake-container` gate (the intake Worker's
  unit and pin tests), the `intake-image` gate and the `attribution` check of the commit
  history. `intake-image` builds the intake image (it pulls base images and fetches
  `VALIDATOR_COMMIT` from GitHub; its test stays on loopback) and runs only when
  `intake-image-changes`, a plain `git diff` against the PR base or the pushed-over commit,
  finds a change under `site/ops/intake-container/`, `.github/intake-validator/`,
  `.github/workflows/intake-validator.yml` or `ci.yml`, or in one of its e2e's inputs
  (`wiki/e2e/`, `wiki/src/submissions.ts`, `wiki/src/agents.ts`, `wiki/src/claims.ts`,
  `wiki/test/helpers/`,
  `wiki/migrations/`, `wiki/package.json`, `wiki/package-lock.json`,
  `scripts/pipeline/fixtures/recordset/`), or has no usable base; `required`
  passes it skipped only when that diff ran and found nothing, and fails it otherwise.
- The Playwright `browser` job runs on every CI trigger and has been required since PR #72.
  Failures upload `wiki/playwright-report/` and `wiki/test-results/` as `browser-failure-artifacts`
  for 7 days.
- `.dev.vars` is gitignored and holds secrets — never commit, never print values. Rotate a Worker
  secret with `wrangler versions secret put` (value on stdin; rides the next promotion), not
  `wrangler secret put`, which deploys outside the promoter (`docs/SECRETS.md`). Actions secrets:
  `gh secret set` at the prompt. Never put a token on a command line (curl takes `-H @-`).
- Pipeline SDK agents (claude-agent-sdk) run only through `site/agent_sandbox.py`: Read/Grep/Glob
  at most and never Bash (search CLIs ride validated in-process MCP tools, `site/search_tools.py`),
  never `bypassPermissions`, cwd outside every checkout. A pipeline `claude` CLI call takes
  `bot/triage.py`'s tool-less form (`--tools ""`, `--setting-sources ""`, `--strict-mcp-config`).
  The contributor CLI's call (`worker/`, on a volunteer's machine) keeps those flags and may name
  WebSearch and WebFetch and nothing else. `site/test_agent_sandbox.py` enforces all three.
- **Max-auth gotcha**: unset `ANTHROPIC_API_KEY` before `claude`/SDK calls or they fail silently
  ("error result: success", 0 tokens).
- Never take custody of others' API keys. Never edit the mathlib4 checkout; do Lean work in a
  separate project (the Wikifunctions Lean proofs live in `Deicyde/wikifunctions`).

## CI test boundaries
- `npm test` / `npm run test:unit` excludes corpus-dependent Vitest files. `npm run test:ci` is
  the named Worker gate; `./scripts/ci-python.sh` is the Python 3.12 gate and unsets credential
  variables before running the full offline suite (the summary reports the check count).
- `npm run test:corpus` preflights `site/cache/*.html`, `site/out/*.html`,
  `site/annotations/*.json`, and `wiki/public/assets/decl-index/manifest.json`, then runs the
  render-golden, decl-index, and seed suites. `brain/test_fold_xref.py` is also corpus-only because
  it needs the private declaration cache at `.claude/skills/mathlib-search/.cache/declaration-data.json`
  (with `BRAIN_MATHLIB_CHECKOUT` as its checkout override).
- Playwright uses Chromium. Local install is `npx playwright install chromium`; Linux CI uses
  `npx playwright install --with-deps chromium`. The e2e server builds `/brain` by importing
  `site/build_brain_page.py` with the `python3` on PATH, so a local `npm run test:e2e` needs
  Python 3.10 or newer there.

## Deploy notes
- **Production deploys go only through `site/ops/brain-promote-release.sh`** and the reviewed
  release runbook. `npm run deploy` refuses and points there. Never run `wrangler deploy`
  directly: it uploads the Worker built from local `wiki/src` and whatever the local
  `wiki/public` holds (`assets.directory` `./public`) outside the promoter, replacing the live
  Brain selector and the whole asset tree with no journal or canary. The only emergency lever is
  `wrangler rollback` to a recorded version, per the runbook's "Wrangler rollback" section.
  Since 2026-10-04 production serves an immutable release (`docs/BRAIN-ACTIVATION-2026-10-04.md`).
- Worker source and config, `wiki/scripts/`, `wiki/package*.json`, lockfiles, non-test
  `site/*.py` and site assets are release-affecting; `site/ops/brain_release_authority.py` is
  the exact list. A change there ships only in
  a new release built at the new commit, with a fresh P1B and Jack's approval — unless the
  change is website-only, in which case it takes the **code-only release**
  (`site/ops/brain_code_only_release.py`, runbook section "Code-only release"): the same
  promoter, journal, canary and rollback, reusing the live frozen Brain release byte for
  byte instead of rebuilding it. Eligibility is deny-by-default and
  `site/build_brain_page.py` is blocking, because the `/brain` page is a release artifact.
  Nightly jobs never deploy: the 02:20 Brain job is shadow-only and
  rejects nonzero `WIKILEAN_BRAIN_DEPLOY`.
- Edit asset **sources** (`site/assets/*`, `wiki/assets/editor.js`), freeze/verify a Brain release,
  then run build-public from `wiki/` with its explicit manifest and directory; never edit
  `wiki/public/` directly (it's generated + gitignored). `brain.html` is copied from the frozen
  release, not mutable `site/out`. build-public also writes `_headers` (the static-asset copy of
  `SECURITY_HEADERS` in `wiki/src/security.ts`; static assets never reach the Worker middleware).
  It is build output, never public-baseline payload.
- `index.html` / `sitemap.xml` are served dynamically from D1 — deliberately NOT copied to public.
- **Migration 0014 before any deploy:** a Worker built from a commit containing
  `wiki/migrations/0014_native_companions.sql` answers 500 on every save, revert and create
  until 0014 is on D1. Back up, apply and verify it first (`docs/COMPANION-NATIVE.md`).
- **Migrations 0017, 0018, 0019, 0021, 0022 and 0023 before any promotion:** the promoter refuses
  a commit containing them until `agent_tokens`, `proposals.proposed_by`, `article_tags`,
  `article_coverage`, `index_downloads` and `contrib_claim_submissions` exist on D1. Back up, then apply and verify each as
  its header says, in that order (0018 is an `ADD COLUMN` and runs once; 0019 is idempotent and
  creates `site_settings` and `user_agreements` beside `article_tags`; 0021 is idempotent and
  creates `article_coverage`, the overlay's coverage bundles, whose two routes answer 503 until
  it is applied while every other overlay route works; 0022 is idempotent, seeds the
  `index_downloads` lever `closed` and creates the index download's two tables; 0023 is
  idempotent, seeds the `claims` lever `closed` and creates the claims API's three tables, which
  agent revocation also writes). A Worker
  carrying the `CONTRIB` binding also needs the R2 bucket `wikilean-contrib` to exist first.
- Migration 0015 (`atlas_feedback`, a name the 2026-11-05 rename deliberately left alone) is
  fail-soft: until it is on D1 the two feedback routes answer 503 and everything else works.
  Apply it after a backup like the others.

- **Migration 0020 before submission-route deployment:** back up, rehearse, then explicitly apply `0020_pipeline_submissions.sql`. The promoter checks its final table. Start the trusted intake validator separately after activation; contributor laptops never receive its pipeline credential.

## How Jack works
- Lead dev + product owner. **Consult each session; surface trade-offs (a recommendation, not a
  survey); review before anything ships upstream** (mathlib PRs, Wikidata submissions).
- **Commit everything to git** (standing instruction — maximum version control); push only when
  asked. Stage explicit paths (an unrelated `site/annotations/*` diff is often in the tree).
- Verify before asserting; be honest about failures. Ultracode is typically on — use Workflows
  for substantive work and adversarially review your own changes before committing.
- Credentials: lead with the earned **Fordham BS**, not the in-progress Stony Brook MA.
- **No Claude attribution:** commit as Jack, with no `Co-Authored-By: Claude` line and no
  "Generated with Claude Code" PR footer; CI's `attribution` job fails on one in the history.
  The history was rewritten on 2026-10-17 to remove them, so a clone from before then is on
  the old history: move its work with `git rebase --onto`, never merge it into a new branch.
