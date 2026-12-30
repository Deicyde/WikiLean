import { Hono, type Context } from "hono";
import { drizzle } from "drizzle-orm/d1";
import { eq, and, desc, gt, sql, inArray, isNull, type SQL } from "drizzle-orm";
import { alias } from "drizzle-orm/sqlite-core";
import type { BatchItem } from "drizzle-orm/batch";
import {
  articles,
  revisions,
  users,
  moderationState,
  proposals,
  annotationEvents,
  flags,
  pipelineRuns,
  watchlist,
  agentTokens,
  type ArticleRow,
  type AnnotationEventInsert,
} from "./db/schema.js";
import { absolutizeWikipediaUrls, wrapAnnotations } from "./engine/wrap.js";
import { renderArticlePage } from "./engine/page.js";
import { getWikipediaHtml } from "./wikipedia.js";
import { getUser, requireRole, registerAuthRoutes } from "./auth.js";
import { scheduled } from "./drift.js";
import {
  injectArticlesSummary,
  injectSlugRobots,
  injectAuthAndEditor,
  historyPage,
  recentChangesPage,
  flagsPage,
  proposalsQueuePage,
  type ProposalQueueRow,
  diffPage,
  statsPage,
  userProfilePage,
  RECENT_KINDS,
  type StatsEventCell,
  type UserProfileRow,
} from "./pages.js";
import { aboutPage, contributePage, landingPage, SITEMAP_MAX_READER_PAGES, sitemapXml } from "./home.js";
import { wikifunctionsPage } from "./wikifunctions.js";
import { wikifunctionsVerifyPage } from "./wikifunctions-verify.js";
import { registerReviewRoutes } from "./review.js";
import { registerDeclRoutes } from "./decl.js";
import { registerBrainEditRoutes } from "./brain-edits.js";
import { registerBrainApiRoutes } from "./brain-api.js";
import { registerMcpRoutes } from "./mcp.js";
import { registerQueueRoutes } from "./queue.js";
import { registerRepoRoutes } from "./repos.js";
import { AGENT_MODEL_MAX, AGENT_PENDING_PER_ARTICLE, AGENT_PENDING_TOTAL, editLimitKey, registerAgentRoutes } from "./agents.js";
import { registerNativeMigrationRoutes } from "./native-migration-api.js";
import { registerCompanionRoutes } from "./companion.js";
import { articlesExample, articlesHref, articlesSitemapPages, articlesSummaryFor, registerArticlesRoutes } from "./articles.js";
import { articlesSummaryBox } from "./articles-render.js";
import {
  NATIVE_SCHEMA_VERSION, isNativeItem, validateNativeItems,
  publicItems, editorItems, restorePrivateMetadata, articleLocalOccurrences, repinArticleSources, type SourceContext,
} from "./native-companion.js";
import { checkOrigin, limiterIp, MAX_JSON_BODY_BYTES, readJsonCapped, registerSecurityHeaders, researchExportSalt } from "./security.js";
import { slugEditingAllowed } from "./site-settings.js";
import { registerVersionRoutes } from "./version.js";
import { registerSubmissionRoutes } from "./submissions.js";
import { registerBundleRoutes } from "./bundles.js";
import { registerClaimRoutes } from "./claims.js";
import type { Annotation } from "./engine/types.js";
import type { Env } from "./env.js";
import {
  ANNOTATION_STATUSES,
  FLAG_REASONS,
  MAX_ANNOTATIONS,
  MAX_ANNOTATIONS_BYTES,
  MAX_FIELD_LEN,
  MAX_FLAG_COMMENT_LEN,
  MAX_META_BYTES,
  MAX_TEXT_LEN,
  anchorSig,
  deepEqual,
  diffAnnotations,
  findLostHuman,
  findMatch,
  serializeFieldChanges,
  stampProvenance,
  type AnnotationChange,
  type AnnRecord,
} from "./validation.js";
import {
  applyProposalFields,
  fieldsSig,
  isProposalId,
  mergeProposals,
  parsePending,
  parseRejected,
  validRejectReason,
} from "./proposals.js";

const RESERVED = new Set([
  "assets",
  "api",
  "favicon.ico",
  "robots.txt",
  "sitemap.xml",
  "recent-changes",
  "flags",
  "stats",
  "wikifunctions",
  "wikifunctions/verify",
  "login",
  "logout",
  "graph",
  "graph_data.json",
  "article-graph",
  "article-graph-data.json",
  "review",
  "queue",
  "quickstatements",
  "u",
  "decl",
  "proposals",
  "atlas", // still reserved: /atlas 301s to /articles (src/articles.ts, docs/ARTICLES.md)
  "brain",
  "articles", // the formalization reader (src/articles.ts, docs/ARTICLES.md)
  "mcp",
  "repos",
  "agents",
  "about",
  "contribute",
  // Static assets in wiki/public/ + the names of the DELETED old-graph-stack
  // routes (/map, /map-v2, /graph, /article-graph, graph_data.json,
  // atlas_data.json — handlers deleted 2026-08-04; they now fall through to
  // the /:slug catch-all and 404). The names stay squatted here so an article
  // can never be created under an old URL (the invariant: every non-article
  // top-level path is listed here). /atlas is not one of them any more: it
  // carried the formalization reader until the reader moved to /articles, and
  // now 301s there (atlasRedirect below), so it stays squatted too.
  "concepts",
  "map",
  "map-v2",
  "map_data_v2.json",
  "atlas_data.json",
  "wikilean.ttl",
  "404.html",
  "brain.html",
  "concepts.html",
]);

const app = new Hono<{ Bindings: Env }>();
registerSecurityHeaders(app); // first: middleware must wrap every route below
registerAuthRoutes(app);
registerSubmissionRoutes(app);
registerBundleRoutes(app);
registerClaimRoutes(app);
registerReviewRoutes(app);
registerDeclRoutes(app);
registerBrainEditRoutes(app);
registerBrainApiRoutes(app);
registerMcpRoutes(app);
registerQueueRoutes(app);
registerRepoRoutes(app);
registerAgentRoutes(app);
registerCompanionRoutes(app);
registerNativeMigrationRoutes(app);
registerVersionRoutes(app);
registerArticlesRoutes(app);

// The formalization reader was at /atlas until 2026-11-05 (docs/ARTICLES.md,
// "The rename"). Every URL it answered 301s to its new path, query string kept:
// /atlas → /articles, /atlas/<rest> → /articles/<rest>, /api/atlas/<rest> →
// /api/articles/<rest>. The old graph stack's own names are NOT this plane's and
// keep the plain 404 they have answered since 2026-08-04 (test/retired-routes):
// the bare /api/atlas and /atlas_data.json, which no prefix below matches — and
// if a trailing wildcard did match the bare one, moved stays null and the
// handler falls through to the same 404. Registered before the /:slug
// catch-all, which the RESERVED set keeps off "atlas" anyway.
function atlasRedirect(c: Context<{ Bindings: Env }>): Response | Promise<Response> {
  const url = new URL(c.req.url);
  const path = url.pathname;
  let moved: string | null = null;
  if (path === "/atlas") moved = "/articles";
  else if (path.startsWith("/atlas/")) moved = `/articles/${path.slice("/atlas/".length)}`;
  else if (path.startsWith("/api/atlas/")) moved = `/api/articles/${path.slice("/api/atlas/".length)}`;
  if (moved === null) return c.notFound();
  return c.redirect(moved + url.search, 301);
}
app.all("/atlas", atlasRedirect);
app.all("/atlas/*", atlasRedirect);
app.all("/api/atlas/*", atlasRedirect);

// Renders (and KV-caches) the anonymous base page for an article. Takes the
// already-SELECTed row so the cached base and the caller's injected editor
// model come from one consistent read (no double-read race with concurrent
// saves).
async function renderArticleBase(env: Env, row: ArticleRow): Promise<string> {
  const slug = row.slug;

  // Bump the prefix when the engine's wrap behavior changes — old keys would
  // serve pre-change HTML. v6: wraps now carry data-provenance="ai|human" so
  // human-curated annotations can be visually distinguished. v7: post-XSS-
  // hardening + status-validation — evicts any XSS-poisoned/stale cached pages.
  // v8: tombstone skip — status='rejected' annotations are no longer wrapped
  // and drop out of header badge counts / anonymous client data. v9: cached
  // pages embed /assets/script.js?v=5 (the ⚑ flag micro-form) — evict so all
  // readers refetch the new script. v10: warm-palette redesign — page template
  // links style.css?v=6 + retuned .wl-attribution. v11: page-template changes
  // shipping in the same review wave (frontend agent) — evict in lockstep.
  // v12 (now v13): snippet-respect — engine no longer promotes prose-snippet
  // wraps to a whole-block <div> at all. Math nested inside the sentence used
  // to force a promotion that swept in sibling sentences in the same <p>; the
  // .anno-X .mwe-math-element-block CSS rule paints display math directly now,
  // so a span sentence-wrap is fine even when it contains a display equation.
  // Editing the snippet actually tightens the highlight box, and the next
  // sentence in the same <p> stays unannotated.
  // v14: dark mode — page template carries the no-FOUC theme script + 🌓
  // toggle button; cached HTML must reflect those + style.css?v=8.
  // v15: unified nav (Articles/Brain/Recent changes/Stats before About) + the
  // header article-search box (engine/searchbox.ts) + style.css?v=9 (hides
  // Wikipedia's .mw-editsection [edit] links, which survive in the wrapped
  // body — CSS-only so anchor signatures are untouched).
  // v16: trust signals (P2) — the N/M human-reviewed header badge + the "?"
  // legend popover (engine/page.ts; CSS/JS inline in the page shell).
  // v17: attribution links are always underlined so they do not rely on color.
  // v18: native Literature Links occurrences, complete-match telemetry, direct formal links.
  // v19: style.css?v=10, which draws the MathML of Wikipedia's current formula
  // markup (a span classed only mwe-math-mathml-a11y); with v=9 formulas were blank.
  // v20: /articles is the formalization reader (docs/ARTICLES.md), so the
  // header's "Articles" link leads somewhere else; bumped so no reader keeps a
  // page cached from before the move.
  // v21: style.css?v=11, which gives the links inside the rendered article the
  // page's accent in both themes (they were the browser's default blue, unreadable
  // on the dark surface).
  // v22: the Ledger restyle — the page template carries the shared site header
  // (src/site-shell.ts) instead of its own copy, and links style.css?v=12.
  // v23: style.css?v=13 (the /articles key is a closed fold and the sortable column
  // heads carry a mark), from the UX-audit pass of 2026-12-02.
  // v24: the revision's own markup is repaired for accessibility as it is served
  // (engine/a11y.ts), and script.js?v=9 makes one control of an annotation that wraps
  // the article's links instead of two (the same pass, B12).
  // v25: script.js?v=10, whose Alt+ArrowDown takes the keyboard into the tooltip of an
  // annotation that wraps links, and the header search box drawn above the nav links
  // on a narrow screen, where Tab reaches it first (engine/searchbox.ts).
  // v26: the nav links LitGraph where it linked the Brain (the maintainer's decision of 2026-12-09).
  // v27: the header search leads on to the list of all articles, and its field is as wide as its hint
  // (engine/searchbox.ts): both are part of the cached page.
  // v28: on a phone or a tablet no page is wider than the screen, a jump to a section stops below the sticky
  // header, the list at the foot names only annotations that are highlighted nowhere (engine/page.ts), and
  // script.js?v=11, where the first tap on a highlight opens its box.
  const cacheKey = `render:v28:${slug}:${row.version}`;
  const cached = await env.RENDER_CACHE.get(cacheKey);
  if (cached) return cached;

  const wp = await getWikipediaHtml(env.WP_HTML, slug, row.wikipediaTitle, row.revid);
  // Revid policy: articles.revid advances only atomically with the annotations
  // payload — the old patch-back write here (a write in a read path) is gone;
  // all 709 rows carry a non-null revid, so this log line firing means a
  // create/seed path regressed.
  if (row.revid === null) {
    console.error(JSON.stringify({ event: "render-null-revid", slug, resolved_revid: wp.revid }));
  }

  const annotations = JSON.parse(row.annotations) as Annotation[];
  const src = absolutizeWikipediaUrls(wp.html);
  const { html: body, matched } = wrapAnnotations(src, annotations, { wikipediaTitle: row.wikipediaTitle, revid: row.revid });
  // Anchor-rot telemetry (P1): one structured line per cache-miss render,
  // straight off the wrap engine's real match results (never recomputed).
  // Engine contract: matched[i] is true for tombstones ("excluded, not an
  // anchor failure"), so matched === total on a healthy page and the gap is
  // exactly the rotted-anchor count. Log-only by design — the
  // articles.anchored_count column (write from live-pinned renders) is
  // deferred; this path performs no D1 write.
  console.log(
    JSON.stringify({
      event: "render",
      slug,
      version: row.version,
      revid: row.revid,
      matched: matched.filter(Boolean).length,
      total: matched.length,
    }),
  );
  const page = renderArticlePage({
    slug,
    displayTitle: row.displayTitle,
    wikipediaTitle: row.wikipediaTitle,
    revid: row.revid,
    body,
    annotations,
    matched,
    wpHtml: src,
  });
  await env.RENDER_CACHE.put(cacheKey, page, { expirationTtl: 60 * 60 * 24 * 30 });
  return page;
}

// Annotation count for the history page. Excludes tombstones
// (status='rejected') so the per-revision counts agree with the page-header
// badges, which already skip them (UI#12).
function annCount(json: string): number {
  try {
    const a = JSON.parse(json);
    if (!Array.isArray(a)) return 0;
    return a.filter((x) => !(typeof x === "object" && x !== null && (x as AnnRecord).status === "rejected"))
      .length;
  } catch {
    return 0;
  }
}

const STATUS_SET = new Set<string>(ANNOTATION_STATUSES);

// ---- stable annotation ids (C1) -------------------------------------------
// ID1 contract: 12 lowercase hex chars = 6 crypto-random bytes (twins:
// scripts/backfill-ids.ts randomHexId, Python secrets.token_hex(6)). Ids are
// immutable once assigned; posted ids are validated below and the save path
// lazily heals any annotation still lacking one, so every save converges the
// article on full id coverage.
const ANNOTATION_ID_RE = /^[0-9a-f]{12}$/;

function freshAnnotationId(): string {
  const bytes = new Uint8Array(6);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

// Lazy id-heal, applied AFTER findLostHuman/stampProvenance (which match a
// posted-without-id annotation to its stored twin by anchor signature) and
// BEFORE persisting. For each final annotation lacking an id:
//   1. If findMatch pairs it with a stored annotation that carries a valid id
//      (and no other posted annotation already claimed that id), ADOPT the
//      stored id — minting a fresh one here would break identity continuity
//      for an annotation that merely round-tripped through a client that
//      dropped the field.
//   2. Only truly-new annotations (no stored twin, or a twin without an id)
//      get a fresh id, collision-checked against every id in the article
//      (posted + stored, so a concurrently-dropped id can't be reissued).
// Annotations that already carry an id pass through untouched — posted ids
// were format- and uniqueness-validated in validateAnnotations.
function healAnnotationIds(stored: AnnRecord[], finals: AnnRecord[]): AnnRecord[] {
  const taken = new Set<string>();
  for (const a of finals) {
    if (typeof a.id === "string") taken.add(a.id);
  }
  const storedIds = new Set<string>();
  for (const s of stored) {
    if (typeof s.id === "string") storedIds.add(s.id);
  }
  return finals.map((a) => {
    if (typeof a.id === "string" && ANNOTATION_ID_RE.test(a.id)) return a;
    const match = findMatch(a, stored);
    let id: string | undefined =
      match && typeof match.id === "string" && ANNOTATION_ID_RE.test(match.id) && !taken.has(match.id)
        ? match.id
        : undefined;
    if (id === undefined) {
      do {
        id = freshAnnotationId();
      } while (taken.has(id) || storedIds.has(id));
    }
    taken.add(id);
    return { ...a, id };
  });
}

// Server-side annotation validation (P0). Returns null if valid, else an
// error response to send. `annJson` is the pre-serialized array so callers
// don't double-stringify for the payload-size check.
function validateAnnotations(
  c: Context<{ Bindings: Env }>,
  annotations: unknown[],
  annJson: string,
  context?: SourceContext,
): Response | null {
  // Payload caps first (cheap, bounds the work below). Native records are
  // validated once, with their article's source context, on the final array.
  if (annJson.length > MAX_ANNOTATIONS_BYTES || annotations.length > MAX_ANNOTATIONS) {
    return c.json({ ok: false, error: "payload too large" }, 413);
  }
  if (context && annotations.some(isNativeItem)) {
    const problems = validateNativeItems(annotations, context);
    if (problems.length) return c.json({ ok: false, error: "invalid native annotations", problems: problems.slice(0, 20) }, 400);
  }
  const seenIds = new Set<string>();
  for (const a of annotations) {
    if (typeof a !== "object" || a === null || Array.isArray(a)) {
      return c.json({ ok: false, error: "annotation must be an object" }, 400);
    }
    const ann = a as Record<string, unknown>;
    if (typeof ann.status !== "string" || !STATUS_SET.has(ann.status)) {
      return c.json({ ok: false, error: "invalid status" }, 400);
    }
    // C1: ids are optional (absent → lazily healed on save) but when present
    // must be canonical 12-hex strings and unique within the posted array.
    if (ann.id !== undefined) {
      if (typeof ann.id !== "string" || !ANNOTATION_ID_RE.test(ann.id)) {
        return c.json({ ok: false, error: "invalid annotation id" }, 400);
      }
      if (seenIds.has(ann.id)) {
        return c.json({ ok: false, error: "duplicate annotation id" }, 400);
      }
      seenIds.add(ann.id);
    }
    // Length-cap free-text fields (flat + nested mathlib.*).
    const mathlib = (typeof ann.mathlib === "object" && ann.mathlib !== null ? ann.mathlib : {}) as Record<
      string,
      unknown
    >;
    // [name, value, cap]. Identifier/enum fields use MAX_FIELD_LEN; free-text
    // fields (label, note, proof_note) use the generous MAX_TEXT_LEN.
    const fields: Array<[string, unknown, number]> = [
      ["kind", ann.kind, MAX_FIELD_LEN],
      ["label", ann.label, MAX_TEXT_LEN],
      ["note", ann.note, MAX_TEXT_LEN],
      ["proof_note", ann.proof_note, MAX_TEXT_LEN],
      ["match_kind", ann.match_kind, MAX_FIELD_LEN],
      ["decl", ann.decl, MAX_FIELD_LEN],
      ["module", ann.module, MAX_FIELD_LEN],
      ["mathlib.decl", mathlib.decl, MAX_FIELD_LEN],
      ["mathlib.module", mathlib.module, MAX_FIELD_LEN],
      ["mathlib.match_kind", mathlib.match_kind, MAX_FIELD_LEN],
    ];
    for (const [name, v, cap] of fields) {
      if (typeof v === "string" && v.length > cap) {
        return c.json({ ok: false, error: `field ${name} too long` }, 400);
      }
    }
  }
  return null;
}

// Cheap CSRF defense-in-depth: checkOrigin (security.ts) blocks cross-site
// browser writes. Requests with no Origin header (non-browser/script clients,
// same-origin GETs) pass. It returns a 403 response to send, or null to proceed.

type DrizzleDB = ReturnType<typeof drizzle>;

// Per-status annotation counts (D-C5), tombstones excluded. Written alongside
// the annotations blob in EVERY write path (save/create/revert/endorse) so the
// homepage can render coverage without parsing 709 JSON blobs per request.
function statusCounts(annotations: AnnRecord[]): {
  nFormalized: number;
  nPartial: number;
  nNotFormalized: number;
} {
  const counts = { nFormalized: 0, nPartial: 0, nNotFormalized: 0 };
  for (const a of annotations) {
    if (a.status === "formalized") counts.nFormalized += 1;
    else if (a.status === "partial") counts.nPartial += 1;
    else if (a.status === "not_formalized") counts.nNotFormalized += 1;
  }
  return counts;
}

// Plain SHA-256 hex. The research export salts its pseudonyms with
// researchExportSalt() before hashing.
async function sha256Hex(s: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

// Each mutation unit bundles its guarded article write, revision, events, and
// moderation/proposal bookkeeping into ONE db.batch(). D1 executes a batch
// sequentially in one transaction, and the test shim mirrors that behavior.
// The events' revision_id can't be bound
// before the batch runs, so event rows reference the batch's own revision
// insert via a per-slug MAX(id) subquery — valid because the revision insert
// precedes the event inserts in the same sequential batch.
function newRevisionId(slug: string): SQL<number> {
  return sql<number>`(SELECT MAX(${revisions.id}) FROM ${revisions} WHERE ${revisions.slug} = ${slug})`;
}

// AnnotationEventInsert with the batch-time revision_id expression allowed.
type EventRowInsert = Omit<AnnotationEventInsert, "revisionId"> & {
  revisionId: number | SQL<number>;
};

// Map by-id diff results (validation.ts diffAnnotations) to annotation_events
// rows. `eventTypeOverride` collapses every change kind to 'revert_restore'
// for the revert path ("one event per annotation that CHANGED vs the
// pre-revert state"); field_changes ride along whenever the differ produced
// field-level detail.
function eventRowsFromChanges(
  changes: AnnotationChange[],
  opts: {
    revisionId: number | SQL<number>;
    slug: string;
    actorType: "human" | "pipeline";
    userId: string;
    now: number;
    eventTypeOverride?: "revert_restore";
  },
): EventRowInsert[] {
  return changes.map((ch) => ({
    revisionId: opts.revisionId,
    slug: opts.slug,
    annotationId: ch.annotationId,
    eventType: opts.eventTypeOverride ?? ch.changeType,
    actorType: opts.actorType,
    userId: opts.userId,
    fieldChanges: serializeFieldChanges(ch.fields),
    createdAt: opts.now,
  }));
}

// Chunked multi-row inserts: ~10 bind params per row, so 10 rows stays well
// under D1's 100-parameter statement cap. Returned as statements so the
// caller can fold them into its write batch (F9).
const EVENT_INSERT_CHUNK = 10;

function eventInsertStatements(db: DrizzleDB, rows: EventRowInsert[]): BatchItem<"sqlite">[] {
  const stmts: BatchItem<"sqlite">[] = [];
  for (let i = 0; i < rows.length; i += EVENT_INSERT_CHUNK) {
    stmts.push(db.insert(annotationEvents).values(rows.slice(i, i + EVENT_INSERT_CHUNK)));
  }
  return stmts;
}

type WriteBatch = [BatchItem<"sqlite">, ...BatchItem<"sqlite">[]];

// A guarded article write deliberately assigns NULL to the NOT NULL version
// column on a lost CAS. D1 aborts the whole batch, so revision/events and
// moderation/proposal lifecycle writes cannot commit without the article.
function isArticleVersionStaleError(error: unknown): boolean {
  let current: unknown = error;
  for (let depth = 0; depth < 5 && current !== null; depth += 1) {
    const message = current instanceof Error ? current.message : typeof current === "string" ? current : "";
    if (message.includes("NOT NULL constraint failed: articles.version")) return true;
    current = typeof current === "object" && "cause" in current ? (current as { cause?: unknown }).cause : null;
  }
  return false;
}

function guardedBotSaveVersion(
  slug: string,
  expectedVersion: number,
  nextVersion: number,
  expectedProposalJson: string | null,
): SQL<number> {
  return sql<number>`CASE WHEN
    ${articles.version} = ${expectedVersion}
    AND (
      SELECT ${moderationState.proposal} FROM ${moderationState}
      WHERE ${moderationState.slug} = ${slug}
    ) IS ${expectedProposalJson}
    THEN ${nextVersion}
    ELSE NULL
  END`;
}

function guardedProposalDecisionVersion(
  slug: string,
  proposalId: string,
  expectedVersion: number,
  nextVersion: number,
  expectedProposalJson: string | null,
): SQL<number> {
  return sql<number>`CASE WHEN
    ${articles.version} = ${expectedVersion}
    AND EXISTS (
      SELECT 1 FROM ${proposals}
      WHERE ${proposals.id} = ${proposalId}
        AND ${proposals.status} = 'pending'
    )
    AND EXISTS (
      SELECT 1 FROM ${moderationState}
      WHERE ${moderationState.slug} = ${slug}
        AND ${moderationState.proposal} IS ${expectedProposalJson}
    )
    THEN ${nextVersion}
    ELSE NULL
  END`;
}

async function runGuardedArticleBatch(
  c: Context<{ Bindings: Env }>,
  db: DrizzleDB,
  slug: string,
  fallback: { version: number; annotations: string },
  batch: WriteBatch,
): Promise<Response | null> {
  try {
    await db.batch(batch);
    return null;
  } catch (error) {
    if (!isArticleVersionStaleError(error)) throw error;
    const fresh = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
    return c.json(
      {
        error: "stale",
        version: fresh ? fresh.version : fallback.version,
        annotations: (await getUser(c))?.role === "bot"
          ? JSON.parse(fresh ? fresh.annotations : fallback.annotations)
          : editorItems(JSON.parse(fresh ? fresh.annotations : fallback.annotations) as AnnRecord[]),
      },
      409,
    );
  }
}

// ---- public entry pages and sitemap ----
// build-public.ts excludes the old static entry pages so assets cannot shadow
// these routes. The sitemap still reads D1; public entry copy does not.
// Public entry pages do not query a corpus or load the graph on arrival.
// The one store read on this page is articlesExample: one passage of a real article
// beside the Lean declaration that formalizes it, plus the published build's totals.
// It never throws, and an unbound or unpublished store simply leaves the block out.
app.get("/", async (c) => {
  // v16: the home page's one example is the whole sentence the store carries, not the
  // quote, which the record format caps at twelve words (the UX audit of 2026-12-02, B1).
  // v17: style.css?v=13.
  // v18: the nav links LitGraph where it linked the Brain (the maintainer's decision of 2026-12-09),
  // and "See the whole graph" replaces "Explore the connections".
  // v19: the contribution box in two short sentences, agents first, and the shared page style's
  // command blocks (wider to their command, wrapping at any width, a Copy button's style) (2026-12-10).
  // v20: search, illustrated articles and a direct link to the published example.
  const cacheKey = "page:home:v20";
  const cached = await c.env.RENDER_CACHE.get(cacheKey);
  if (cached) return c.html(cached);
  const html = landingPage(await articlesExample(c.env));
  await c.env.RENDER_CACHE.put(cacheKey, html, { expirationTtl: 300 });
  return c.html(html);
});

app.get("/contribute", (c) => c.html(contributePage()));

// The one-line installer, `curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh`
// (worker/install.sh). A redirect to the file on main, not a copy: what a contributor reads
// on GitHub is what runs, and main is also what the script installs the CLI from.
// Registered before the /:slug catch-all, so no article can shadow it. "install.sh" is not
// in RESERVED because it does not need to be: only the pipeline bearer creates articles, their
// slugs are Wikipedia titles, which start with a capital letter, and routes match case by case
// (/INSTALL.SH is a 404), so no slug can be "install.sh".
export const INSTALL_SCRIPT_URL = "https://raw.githubusercontent.com/Deicyde/WikiLean/main/worker/install.sh";
app.get("/install.sh", (c) => c.redirect(INSTALL_SCRIPT_URL, 302));

// ---- /api/articles — compact article index for the header search box -------
// Serialized as arrays to keep the payload small
// ([slug, display_title, n_formalized, n_partial,
// n_not_formalized]; count columns pass through null pre-backfill). KV-cached
// in RENDER_CACHE, plus browser/CDN Cache-Control so a reader's
// session fetches it at most once per page view.
app.get("/api/articles", async (c) => {
  const cacheKey = "page:articles-index:v1";  // v1: initial [slug,title,f,p,n] shape
  const headers = {
    "Content-Type": "application/json",
    "Cache-Control": "public, max-age=300",
    "X-Content-Type-Options": "nosniff",
  };
  const cached = await c.env.RENDER_CACHE.get(cacheKey);
  if (cached) return c.body(cached, 200, headers);
  const db = drizzle(c.env.DB);
  const rows = await db
    .select({
      slug: articles.slug,
      displayTitle: articles.displayTitle,
      nFormalized: articles.nFormalized,
      nPartial: articles.nPartial,
      nNotFormalized: articles.nNotFormalized,
    })
    .from(articles)
    .orderBy(articles.displayTitle);
  const body = JSON.stringify({
    v: 1,
    articles: rows.map((r) => [r.slug, r.displayTitle, r.nFormalized, r.nPartial, r.nNotFormalized]),
  });
  await c.env.RENDER_CACHE.put(cacheKey, body, { expirationTtl: 300 });
  return c.body(body, 200, headers);
});

// About describes the current workflow; counts stay with their corpus.
app.get("/about", async (c) => {
  // v7: style.css?v=13 (the UX-audit pass of 2026-12-02).
  // v8: the nav links LitGraph where it linked the Brain (the maintainer's decision of 2026-12-09),
  // and the page says WikiLean's links feed LitGraph.
  // v9: short sections, each claim said once, and the shared page style's command blocks
  // (wider to their command, wrapping at any width, a Copy button's style) (2026-12-10).
  // v10: the shared public shell no longer embeds home-only example styles.
  const cacheKey = "page:about:v10";
  const cached = await c.env.RENDER_CACHE.get(cacheKey);
  if (cached) return c.html(cached);
  const html = aboutPage();
  await c.env.RENDER_CACHE.put(cacheKey, html, { expirationTtl: 300 });
  return c.html(html);
});

app.get("/sitemap.xml", async (c) => {
  // v6: + /articles and every reader page, − the 778 old /:slug pages (Jack's
  // decision of 2026-12-02; the UX audit's item 8). v7: the reader section is capped
  // at the sitemap protocol's 50,000 URLs (home.ts SITEMAP_MAX_URLS).
  const cacheKey = "page:sitemap:v7";
  const headers = { "Content-Type": "application/xml; charset=utf-8" };
  const cached = await c.env.RENDER_CACHE.get(cacheKey);
  if (cached) return c.body(cached, 200, headers);
  const db = drizzle(c.env.DB);
  const rows = await db
    .select({ slug: articles.slug, updatedAt: articles.updatedAt })
    .from(articles)
    .orderBy(articles.slug);
  const readerPages = (await articlesSitemapPages(c.env)).map((page) => ({
    href: articlesHref(page.pageid, page.title),
  }));
  if (readerPages.length > SITEMAP_MAX_READER_PAGES) {
    console.log(JSON.stringify({
      event: "sitemap-capped", reader_pages: readerPages.length, listed: SITEMAP_MAX_READER_PAGES,
    }));
  }
  const xml = sitemapXml(rows, readerPages);
  await c.env.RENDER_CACHE.put(cacheKey, xml, { expirationTtl: 3600 });
  return c.body(xml, 200, headers);
});

// ---- /favicon.ico — WikiLean's mark: the "W" drawn as a graph of connected
// nodes (a constellation), which is what the site now IS — the Brain, a network
// joining concepts, code, and databases. The lit central node nods to the
// formal-join layer. Font-independent (paths); long-cached + immutable.
app.get("/favicon.ico", (c) =>
  c.body(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">` +
      `<rect width="32" height="32" rx="7" fill="#0969da"/>` +
      `<polyline points="6.5,9 11.5,22 16,12.5 20.5,22 25.5,9" fill="none" ` +
      `stroke="#fff" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/>` +
      `<circle cx="6.5" cy="9" r="2.3" fill="#fff"/>` +
      `<circle cx="11.5" cy="22" r="2.3" fill="#fff"/>` +
      `<circle cx="16" cy="12.5" r="2.8" fill="#8fd0ff"/>` +
      `<circle cx="20.5" cy="22" r="2.3" fill="#fff"/>` +
      `<circle cx="25.5" cy="9" r="2.3" fill="#fff"/></svg>`,
    200,
    { "Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=86400" },
  ),
);

// ---- /wikifunctions — Wikifunctions-formalization tracker (static; public) --
// A self-contained status page rendered from the embedded verified corpus
// (wikifunctions-data.ts) — no D1, no migrations. Pure-function output, so it
// is KV-cached with a long TTL; bump the cache key suffix when the page or the
// embedded data changes.
app.get("/wikifunctions", async (c) => {
  // v6: the page IS on src/site-shell.ts and /assets/style.css now — the shared header,
  // one <main>, the shared footer and the shared token set (the UX audit of 2026-12-02,
  // item 10), so its bytes did change.
  // v7: the nav links LitGraph where it linked the Brain (the maintainer's decision of 2026-12-09).
  const cacheKey = "page:wikifunctions:v7";
  const cached = await c.env.RENDER_CACHE.get(cacheKey);
  if (cached) return c.html(cached);
  const html = wikifunctionsPage();
  await c.env.RENDER_CACHE.put(cacheKey, html, { expirationTtl: 3600 });
  return c.html(html);
});

// ---- /wikifunctions/verify — verification-methodology explainer (static) ----
// Sibling of /wikifunctions: how the Wikifunctions↔Mathlib proofs work (three
// layers of assurance + two worked examples). Pure-function output, same KV
// cache pattern; bump the suffix when the page copy changes. Registered before
// the /:slug catch-all (which only matches a single path segment anyway).
app.get("/wikifunctions/verify", async (c) => {
  // v6: the page is on src/site-shell.ts and /assets/style.css now, with its sibling
  // (the UX audit of 2026-12-02, item 10).
  // v7: the nav links LitGraph where it linked the Brain (the maintainer's decision of 2026-12-09).
  const cacheKey = "page:wikifunctions-verify:v7";
  const cached = await c.env.RENDER_CACHE.get(cacheKey);
  if (cached) return c.html(cached);
  const html = wikifunctionsVerifyPage();
  await c.env.RENDER_CACHE.put(cacheKey, html, { expirationTtl: 3600 });
  return c.html(html);
});

// ---- /stats — live experiment instrumentation (P2a; public) ----
// Every number is a cheap SQL aggregate: the per-article count columns (D-C5)
// plus GROUP BYs over annotation_events / flags / revisions / pipeline_runs.
// Annotation blobs are never parsed here. KV-cached with TTL-only
// invalidation (a write can be up to 5 minutes stale — fine for a dashboard).
app.get("/stats", async (c) => {
  // v12: the header search box is drawn above the nav links on a narrow screen (engine/searchbox.ts).
  // v13: the nav links LitGraph where it linked the Brain (the maintainer's decision of 2026-12-09).
  // v14: the header search leads on to the list of all articles, and the reader's corpus is no longer called much smaller.
  const cacheKey = "page:stats:v14"; // v11: a link in a grey paragraph is underlined (quick win 11), and the two planes are not called disjoint
  const cached = await c.env.RENDER_CACHE.get(cacheKey);
  if (cached) return c.html(cached);
  const db = drizzle(c.env.DB);
  const cutoff = Date.now() - 30 * 24 * 3600 * 1000; // "fresh"/"last 30d" boundary

  // Articles by review state (never/fresh/stale, drifted, parked). LEFT JOIN:
  // no moderation row reads as never-reviewed/not-drifted/not-parked.
  const review = (
    await db
      .select({
        total: sql<number>`COUNT(*)`,
        neverReviewed: sql<number>`COALESCE(SUM(CASE WHEN ${moderationState.lastReviewedAt} IS NULL THEN 1 ELSE 0 END), 0)`,
        fresh: sql<number>`COALESCE(SUM(CASE WHEN ${moderationState.lastReviewedAt} >= ${cutoff} THEN 1 ELSE 0 END), 0)`,
        stale: sql<number>`COALESCE(SUM(CASE WHEN ${moderationState.lastReviewedAt} < ${cutoff} THEN 1 ELSE 0 END), 0)`,
        drifted: sql<number>`COALESCE(SUM(CASE WHEN COALESCE(${moderationState.wpDrifted}, 0) = 1 THEN 1 ELSE 0 END), 0)`,
        parked: sql<number>`COALESCE(SUM(CASE WHEN ${moderationState.state} IN ('moved','deleted','needs_human') THEN 1 ELSE 0 END), 0)`,
      })
      .from(articles)
      .leftJoin(moderationState, eq(moderationState.slug, articles.slug))
  )[0];

  // AI review passes, counted apart from the stamp above. last_reviewed_at is
  // stamped by EVERY bot save and bot create (AI review, Wikipedia re-pin,
  // unchanged no-op), so it cannot show a review outage. A review that changed
  // annotations leaves a pipeline revision commented `ai-moderate:review:<runId>`
  // (site/moderate.py); a review that changed nothing writes no revision and
  // is not counted here. kind='pipeline' keeps session edits, whose comment
  // is free text, out of the count.
  const aiReview = (
    await db
      .select({
        fresh: sql<number>`COUNT(DISTINCT CASE WHEN ${revisions.createdAt} >= ${cutoff} THEN ${revisions.slug} END)`,
        latest: sql<number | null>`MAX(${revisions.createdAt})`,
      })
      .from(revisions)
      .where(and(eq(revisions.kind, "pipeline"), sql`${revisions.comment} LIKE 'ai-moderate:review:%'`))
  )[0];

  // Annotation totals by status from the count columns (NOT a blob parse —
  // see the page's own note; provenance signals come from events).
  const ann = (
    await db
      .select({
        formalized: sql<number>`COALESCE(SUM(${articles.nFormalized}), 0)`,
        partial: sql<number>`COALESCE(SUM(${articles.nPartial}), 0)`,
        notFormalized: sql<number>`COALESCE(SUM(${articles.nNotFormalized}), 0)`,
        pendingCounts: sql<number>`COALESCE(SUM(CASE WHEN ${articles.nFormalized} IS NULL THEN 1 ELSE 0 END), 0)`,
      })
      .from(articles)
  )[0];

  const events: StatsEventCell[] = await db
    .select({
      eventType: annotationEvents.eventType,
      actorType: annotationEvents.actorType,
      allTime: sql<number>`COUNT(*)`,
      last30d: sql<number>`COALESCE(SUM(CASE WHEN ${annotationEvents.createdAt} >= ${cutoff} THEN 1 ELSE 0 END), 0)`,
    })
    .from(annotationEvents)
    .groupBy(annotationEvents.eventType, annotationEvents.actorType)
    .orderBy(annotationEvents.eventType, annotationEvents.actorType);

  const flagAgg = (
    await db
      .select({
        open: sql<number>`COALESCE(SUM(CASE WHEN ${flags.status} = 'open' THEN 1 ELSE 0 END), 0)`,
        fixed: sql<number>`COALESCE(SUM(CASE WHEN ${flags.status} = 'fixed' THEN 1 ELSE 0 END), 0)`,
        dismissed: sql<number>`COALESCE(SUM(CASE WHEN ${flags.status} = 'dismissed' THEN 1 ELSE 0 END), 0)`,
      })
      .from(flags)
  )[0];

  const revByKind = await db
    .select({ kind: revisions.kind, count: sql<number>`COUNT(*)` })
    .from(revisions)
    .groupBy(revisions.kind)
    .orderBy(revisions.kind);

  const patrol = (
    await db
      .select({
        unpatrolledEdits: sql<number>`COALESCE(SUM(CASE WHEN ${revisions.kind} = 'edit' AND ${revisions.patrolledBy} IS NULL THEN 1 ELSE 0 END), 0)`,
        patrolledEdits: sql<number>`COALESCE(SUM(CASE WHEN ${revisions.kind} = 'edit' AND ${revisions.patrolledBy} IS NOT NULL THEN 1 ELSE 0 END), 0)`,
      })
      .from(revisions)
  )[0];

  const runs = await db
    .select({
      kind: pipelineRuns.kind,
      runs: sql<number>`COUNT(*)`,
      articles: sql<number>`COALESCE(SUM(${pipelineRuns.articlesProcessed}), 0)`,
      errors: sql<number>`COALESCE(SUM(${pipelineRuns.errors}), 0)`,
      tokens: sql<number>`COALESCE(SUM(${pipelineRuns.tokens}), 0)`,
      // SUM over all-NULL costs is NULL → rendered as "—" (unknown ≠ $0).
      cost: sql<number | null>`SUM(${pipelineRuns.costUsdEquiv})`,
    })
    .from(pipelineRuns)
    .groupBy(pipelineRuns.kind)
    .orderBy(pipelineRuns.kind);

  // The last 10 run reports (the same rows GET /api/runs serves).
  const recentRuns = await recentRunRows(db, null, 10);

  // Propose-then-approve outcomes (the AI-precision measure): counts by
  // status, acceptance rate, and mean time-to-decision — from the proposals
  // lifecycle table. Zero-denominator guards live in statsPage.
  const proposalAgg = (
    await db
      .select({
        pending: sql<number>`COALESCE(SUM(CASE WHEN ${proposals.status} = 'pending' THEN 1 ELSE 0 END), 0)`,
        approved: sql<number>`COALESCE(SUM(CASE WHEN ${proposals.status} = 'approved' THEN 1 ELSE 0 END), 0)`,
        rejected: sql<number>`COALESCE(SUM(CASE WHEN ${proposals.status} = 'rejected' THEN 1 ELSE 0 END), 0)`,
        stale: sql<number>`COALESCE(SUM(CASE WHEN ${proposals.status} = 'stale' THEN 1 ELSE 0 END), 0)`,
        // Human-at-boundaries telemetry: decisions made by the pipeline bearer
        // (decided_by resolves to a role='bot' user) vs human patrollers.
        decidedByAi: sql<number>`COALESCE(SUM(CASE WHEN ${proposals.status} IN ('approved','rejected') AND ${proposals.decidedBy} IN (SELECT id FROM users WHERE role = 'bot') THEN 1 ELSE 0 END), 0)`,
        meanDecisionMs: sql<number | null>`AVG(CASE WHEN ${proposals.decidedAt} IS NOT NULL AND ${proposals.status} IN ('approved','rejected') THEN ${proposals.decidedAt} - ${proposals.createdAt} END)`,
      })
      .from(proposals)
  )[0];

  const html = statsPage({
    articles: { ...review, aiReviewedFresh: aiReview.fresh, aiReviewLatest: aiReview.latest },
    annotations: ann,
    events,
    flags: flagAgg,
    revisions: revByKind,
    patrol,
    runs,
    recentRuns,
    proposals: proposalAgg,
  });
  await c.env.RENDER_CACHE.put(cacheKey, html, { expirationTtl: 300 });
  return c.html(html);
});

// ---- recent changes (global patrol feed) ----
// ?kind=edit|revert|seed|pipeline|contribution narrows to one revisions.kind
// (anything else reads as "all"). Patrol affordances: see pages.ts patrolCell.
app.get("/recent-changes", async (c) => {
  const kindParam = c.req.query("kind") ?? null;
  const kind =
    kindParam !== null && (RECENT_KINDS as readonly string[]).includes(kindParam) ? kindParam : null;
  // P3: ?watching=1 filters to articles in the viewer's watchlist. Requires
  // login — anonymous users with the param get the unfiltered feed, no error.
  const wantWatching = c.req.query("watching") === "1";
  const user = await getUser(c);
  const watching = wantWatching && user !== null;

  const db = drizzle(c.env.DB);
  const patrollers = alias(users, "patrollers");
  const watchedOnly = watching
    ? sql`EXISTS (
        SELECT 1 FROM ${watchlist}
        WHERE ${watchlist.userId} = ${user!.id}
          AND ${watchlist.slug} = ${revisions.slug}
      )`
    : undefined;

  const rows = await db
    .select({
      id: revisions.id,
      slug: revisions.slug,
      userId: revisions.userId,
      comment: revisions.comment,
      kind: revisions.kind,
      patrolledBy: revisions.patrolledBy,
      patrolledAt: revisions.patrolledAt,
      createdAt: revisions.createdAt,
      displayTitle: articles.displayTitle,
      userName: users.name,
      patrollerName: sql<string | null>`${patrollers.name}`.as("patroller_name"),
    })
    .from(revisions)
    .leftJoin(articles, eq(articles.slug, revisions.slug))
    .leftJoin(users, eq(users.id, revisions.userId))
    .leftJoin(patrollers, eq(patrollers.id, revisions.patrolledBy))
    .where(
      and(
        kind === null ? undefined : eq(revisions.kind, kind),
        watchedOnly,
      ),
    )
    .orderBy(desc(revisions.createdAt))
    .limit(100);
  const canPatrol = user !== null && (user.role === "patroller" || user.role === "admin");
  const html = recentChangesPage(
    rows.map((r) => ({
      slug: r.slug,
      displayTitle: r.displayTitle ?? r.slug,
      id: r.id,
      userId: r.userId,
      userName: r.userName,
      comment: r.comment,
      createdAt: r.createdAt,
      kind: r.kind,
      patrolledBy: r.patrolledBy,
      patrolledAt: r.patrolledAt,
      patrollerName: r.patrollerName,
    })),
    { kind, canPatrol, watching, loggedIn: user !== null },
  );
  return c.html(html);
});

// ---- /u/:id — user profile (P3 contribution-loop) --------------------------
// Public read of any user's stats + recent revisions. When the viewer IS the
// profile owner, also includes their watchlist (private signal — not exposed
// to other users; we don't want to leak which articles someone follows).
app.get("/u/:id", async (c) => {
  const profileId = c.req.param("id");
  const db = drizzle(c.env.DB);
  const profile = (await db.select().from(users).where(eq(users.id, profileId)).limit(1))[0];
  if (!profile) return c.notFound();
  const viewer = await getUser(c);
  const isSelf = viewer !== null && viewer.id === profile.id;

  // Stats. One round-trip per metric is fine — these are cheap on the indexed
  // user_id column.
  const [totalEdits, articlesTouched, humanRevs] = await Promise.all([
    db.select({ n: sql<number>`count(*)` }).from(revisions).where(eq(revisions.userId, profile.id)),
    db
      .select({ n: sql<number>`count(distinct ${revisions.slug})` })
      .from(revisions)
      .where(eq(revisions.userId, profile.id)),
    db
      .select({ n: sql<number>`count(*)` })
      .from(revisions)
      .where(and(eq(revisions.userId, profile.id), inArray(revisions.kind, ["edit", "agent"]))),
  ]);

  const recent = await db
    .select({
      id: revisions.id,
      slug: revisions.slug,
      comment: revisions.comment,
      kind: revisions.kind,
      createdAt: revisions.createdAt,
      displayTitle: articles.displayTitle,
    })
    .from(revisions)
    .leftJoin(articles, eq(articles.slug, revisions.slug))
    .where(eq(revisions.userId, profile.id))
    .orderBy(desc(revisions.createdAt))
    .limit(50);

  let watching: string[] = [];
  if (isSelf) {
    const ws = await db
      .select({ slug: watchlist.slug })
      .from(watchlist)
      .where(eq(watchlist.userId, profile.id))
      .orderBy(desc(watchlist.createdAt));
    watching = ws.map((r) => r.slug);
  }

  // An agent's profile names the person who minted it (agents.ts), blocked
  // agents included: that is when a patroller needs the owner.
  const owners = alias(users, "owners");
  const operator =
    (
      await db
        .select({ id: owners.id, name: owners.name })
        .from(agentTokens)
        .innerJoin(owners, eq(owners.id, agentTokens.ownerId))
        .where(eq(agentTokens.agentId, profile.id))
        .limit(1)
    )[0] ?? null;

  const html = userProfilePage(
    {
      id: profile.id,
      name: profile.name,
      image: profile.image,
      role: profile.role,
      // users.createdAt is stored as `timestamp` (Date object via Drizzle); the
      // page helper takes ms (so format/relative-time work). Fall back to null.
      createdAt: profile.createdAt instanceof Date ? profile.createdAt.getTime() : null,
    },
    {
      totalEdits: totalEdits[0]?.n ?? 0,
      articlesTouched: articlesTouched[0]?.n ?? 0,
      humanRevs: humanRevs[0]?.n ?? 0,
    },
    recent.map(
      (r): UserProfileRow => ({
        id: r.id,
        slug: r.slug,
        displayTitle: r.displayTitle ?? r.slug,
        comment: r.comment,
        kind: r.kind,
        createdAt: r.createdAt,
      }),
    ),
    watching,
    isSelf,
    operator,
  );
  return c.html(html);
});

// ---- /api/watch/:slug — toggle watchlist entry (P3) ------------------------
// POST adds (idempotent — duplicate rows would 1555 in SQLite; OR IGNORE keeps
// the round-trip a single insert), DELETE removes.
app.post("/api/watch/:slug", async (c) => {
  const bad = checkOrigin(c);
  if (bad) return bad;
  const user = await getUser(c);
  if (!user) return c.json({ ok: false, error: "login required" }, 401);
  const slug = c.req.param("slug");
  const db = drizzle(c.env.DB);
  // Confirm slug exists — don't let clients spam arbitrary keys.
  const art = (await db.select({ slug: articles.slug }).from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  if (!art) return c.json({ ok: false, error: "unknown slug" }, 404);
  await c.env.DB.prepare(
    "INSERT OR IGNORE INTO watchlist (user_id, slug, created_at) VALUES (?, ?, ?)",
  )
    .bind(user.id, slug, Date.now())
    .run();
  return c.json({ ok: true, watching: true });
});
app.delete("/api/watch/:slug", async (c) => {
  const bad = checkOrigin(c);
  if (bad) return bad;
  const user = await getUser(c);
  if (!user) return c.json({ ok: false, error: "login required" }, 401);
  const slug = c.req.param("slug");
  const db = drizzle(c.env.DB);
  await db
    .delete(watchlist)
    .where(and(eq(watchlist.userId, user.id), eq(watchlist.slug, slug)));
  return c.json({ ok: true, watching: false });
});

// ---- /flags — open-flag patrol queue (D-C6) ----
// Any logged-in user may view (the queue is a contribution surface, not a
// secret), but resolve buttons render only for patroller/admin; the resolve
// endpoint enforces the same gate server-side.
// NB: the bot bearer also gets 200 here — intentional: a harmless read
// (getUser treats the bearer as logged-in), and resolving stays role-gated.
// ---- /proposals — cross-article propose-then-approve review queue ----------
// Before this page, a proposal on an unvisited article was invisible forever;
// approval throughput is the bottleneck of the whole experiment. Reads the
// proposals lifecycle table (pending only) + each target's CURRENT values so
// the reviewer can decide in place. Two consumers, ONE row-builder
// (pendingProposalRows): the human page below, and the bearer-only
// GET /api/proposals machine twin that site/resolve_proposals.py reads —
// forking the delta semantics between them is how a UI and its automation
// drift apart, so both reuse applyProposalFields via the same code path.
async function pendingProposalRows(db: ReturnType<typeof drizzle>): Promise<{ total: number; rows: ProposalQueueRow[] }> {
  const [{ total }] = await db
    .select({ total: sql<number>`COUNT(*)` })
    .from(proposals)
    .where(eq(proposals.status, "pending"));
  const pending = await db
    .select({
      proposalId: proposals.id,
      slug: proposals.slug,
      annotationId: proposals.annotationId,
      fields: proposals.fields,
      reason: proposals.reason,
      model: proposals.model,
      proposedBy: proposals.proposedBy,
      proposerName: users.name,
      createdAt: proposals.createdAt,
    })
    .from(proposals)
    .leftJoin(users, eq(users.id, proposals.proposedBy))
    .where(eq(proposals.status, "pending"))
    .orderBy(desc(proposals.createdAt))
    .limit(200);
  // One article fetch per DISTINCT slug (not per proposal row — the join was
  // duplicating each article's full annotations blob per row).
  const slugs = [...new Set(pending.map((p) => p.slug))];
  const arts = slugs.length
    ? await db
        .select({ slug: articles.slug, displayTitle: articles.displayTitle, version: articles.version, annotations: articles.annotations })
        .from(articles)
        .where(inArray(articles.slug, slugs))
    : [];
  const bySlug = new Map(arts.map((a) => [a.slug, a]));
  // The annotation's quoted article text: anchor.snippet (v3 multi-anchor
  // annotations carry it in anchors[0] instead), else a legacy `quote` field.
  // HOSTILE text — the page escapes it; here we only pick + truncate.
  const isObj = (v: unknown): v is Record<string, unknown> =>
    typeof v === "object" && v !== null && !Array.isArray(v);
  const quoteOf = (a: AnnRecord): { quote: string | null; section: string | null } => {
    const anc = isObj(a.anchor)
      ? a.anchor
      : Array.isArray(a.anchors) && a.anchors.length > 0 && isObj(a.anchors[0])
        ? (a.anchors[0] as Record<string, unknown>)
        : {};
    const raw = typeof anc.snippet === "string" ? anc.snippet : typeof a.quote === "string" ? a.quote : null;
    return {
      quote: raw === null ? null : raw.length > 200 ? raw.slice(0, 200) + "…" : raw,
      section: typeof anc.section === "string" ? anc.section : null,
    };
  };
  const rows: ProposalQueueRow[] = pending.map((p) => {
    const art = bySlug.get(p.slug);
    let label = "";
    let current: Record<string, unknown> | null = null;
    let quote: string | null = null;
    let section: string | null = null;
    let provenance: string | null = null;
    let target: AnnRecord | undefined;
    try {
      const anns = JSON.parse(art?.annotations ?? "[]") as AnnRecord[];
      // Same liveness predicate as approve_proposal: a tombstoned (rejected)
      // target must render the dead-target fallback, not a live-looking delta
      // — approve on it 409s and drops the proposal as stale, and a
      // "rejected -> X" card would read as the AI proposing to overturn a
      // human veto.
      target = anns.find((a) => a.id === p.annotationId && a.status !== "rejected");
      if (target) {
        label = typeof target.label === "string" ? target.label : "";
        current = {
          status: target.status,
          mathlib: target.mathlib,
          note: target.note,
          label: target.label,
          kind: target.kind,
        };
        ({ quote, section } = quoteOf(target));
        provenance = typeof target.provenance === "string" ? target.provenance : null;
      }
    } catch {
      /* render with unknown current values rather than 500 */
      target = undefined;
    }
    let fields: Record<string, unknown> = {};
    try {
      fields = JSON.parse(p.fields) as Record<string, unknown>;
    } catch {
      /* leave empty */
    }
    // The REAL delta, with the exact semantics approve will use: reuse
    // applyProposalFields against the live target (whole-field replace over
    // the approvable whitelist, deep-equal per field). changed === null means
    // "target gone/unparseable" (approve would drop the proposal as stale),
    // which is distinct from noChange (target present, delta empty).
    const changed = target ? applyProposalFields(target, fields).changed : null;
    return {
      proposalId: p.proposalId,
      slug: p.slug,
      displayTitle: art?.displayTitle ?? p.slug,
      version: art?.version ?? 0,
      annotationId: p.annotationId,
      label,
      current,
      fields,
      changed,
      noChange: changed !== null && changed.length === 0,
      quote,
      section,
      provenance,
      reason: p.reason ?? "",
      model: p.model,
      proposedBy: p.proposedBy,
      proposerName: p.proposerName,
      createdAt: p.createdAt,
    };
  });
  return { total, rows };
}

app.get("/proposals", async (c) => {
  const user = await getUser(c);
  if (!user) return c.redirect("/login?returnTo=%2Fproposals");
  // Same gate as the decide actions: deciding is patroller/admin moderation.
  if (user.role !== "patroller" && user.role !== "admin") {
    return c.html(proposalsQueuePage([], { total: 0, forbidden: true }), 403);
  }
  const db = drizzle(c.env.DB);
  const { total, rows } = await pendingProposalRows(db);
  return c.html(proposalsQueuePage(rows, { total }));
});

// Machine twin of /proposals for the deterministic resolver
// (site/resolve_proposals.py) — PIPELINE_TOKEN bearer only. Same rows, same
// applyProposalFields delta; `noChange`/`changed === null` mean exactly what
// they mean on the page (empty delta / target gone).
app.get("/api/proposals", async (c) => {
  const user = await getUser(c);
  if (!user) return c.json({ ok: false, error: "auth required" }, 401);
  if (user.role !== "bot") return c.json({ ok: false, error: "bearer only" }, 403);
  const db = drizzle(c.env.DB);
  const { total, rows } = await pendingProposalRows(db);
  return c.json({ ok: true, total, rows }, 200, { "Cache-Control": "no-store" });
});

app.get("/flags", async (c) => {
  const user = await getUser(c);
  if (!user) return c.redirect("/login?returnTo=%2Fflags");
  const db = drizzle(c.env.DB);
  const rows = await db
    .select({
      id: flags.id,
      slug: flags.slug,
      displayTitle: articles.displayTitle,
      annotationId: flags.annotationId,
      reason: flags.reason,
      comment: flags.comment,
      status: flags.status,
      createdAt: flags.createdAt,
    })
    .from(flags)
    .leftJoin(articles, eq(articles.slug, flags.slug))
    .where(eq(flags.status, "open"))
    .orderBy(desc(flags.createdAt), desc(flags.id))
    .limit(200);
  const canResolve = user.role === "patroller" || user.role === "admin";
  return c.html(
    flagsPage(
      rows.map((r) => ({ ...r, displayTitle: r.displayTitle ?? r.slug })),
      canResolve,
    ),
  );
});

// ---- per-article revision history ----
app.get("/:slug/history", async (c) => {
  const slug = c.req.param("slug");
  const db = drizzle(c.env.DB);
  const art = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  if (!art) return c.notFound();
  const revs = await db
    .select({
      id: revisions.id,
      userId: revisions.userId,
      comment: revisions.comment,
      createdAt: revisions.createdAt,
      annotations: revisions.annotations,
      userName: users.name,
    })
    .from(revisions)
    .leftJoin(users, eq(users.id, revisions.userId))
    .where(eq(revisions.slug, slug))
    .orderBy(desc(revisions.createdAt))
    .limit(200);
  const user = await getUser(c);
  const html = historyPage(
    slug,
    art.displayTitle,
    revs.map((r) => ({
      id: r.id,
      userId: r.userId,
      userName: r.userName,
      comment: r.comment,
      createdAt: r.createdAt,
      count: annCount(r.annotations),
    })),
    // UI#3: revert is patroller/admin-only server-side (requireRole on the
    // endpoint) — don't render revert buttons that always 403 for plain users.
    user !== null && (user.role === "patroller" || user.role === "admin"),
  );
  return c.html(html);
});

// ---- field-level diff between two revisions (D-C6; public) ----
// A pure read over the public revision history: the backend computes the
// by-id diff (the same differ that feeds annotation_events) and pages.ts
// renders it. 'reject' folds into 'modify' for display — the status field
// change carries the signal.
app.get("/:slug/diff/:fromId/:toId", async (c) => {
  const slug = c.req.param("slug");
  const fromId = parseInt(c.req.param("fromId"), 10);
  const toId = parseInt(c.req.param("toId"), 10);
  if (Number.isNaN(fromId) || Number.isNaN(toId)) return c.notFound();
  const db = drizzle(c.env.DB);
  const art = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  if (!art) return c.notFound();
  // Both revisions must exist AND belong to this slug (no cross-article reads).
  const revs = await db
    .select({ id: revisions.id, annotations: revisions.annotations })
    .from(revisions)
    .where(and(eq(revisions.slug, slug), inArray(revisions.id, [fromId, toId])));
  const from = revs.find((r) => r.id === fromId);
  const to = revs.find((r) => r.id === toId);
  if (!from || !to) return c.notFound();
  let fromArr: unknown;
  let toArr: unknown;
  try {
    fromArr = JSON.parse(from.annotations);
    toArr = JSON.parse(to.annotations);
  } catch {
    return c.text("corrupt revision", 400);
  }
  if (!Array.isArray(fromArr) || !Array.isArray(toArr)) return c.text("corrupt revision", 400);
  const nativeHistory = [...fromArr, ...toArr].some(isNativeItem);
  const publicHistory = (values: unknown[]) => publicItems(values as AnnRecord[], nativeHistory).filter((a): a is AnnRecord => a !== null);
  const changes = diffAnnotations(publicHistory(fromArr), publicHistory(toArr)).map((ch) => ({
    annotationId: ch.annotationId,
    changeType: (ch.changeType === "reject" ? "modify" : ch.changeType) as "add" | "modify" | "delete",
    label: ch.label,
    fields: ch.fields,
  }));
  return c.html(diffPage(slug, art.displayTitle, fromId, toId, changes));
});

// ---- machine-readable article JSON (the pipeline read path; public) ----
// F15: tombstones (status='rejected') are replaced with null placeholders for
// everyone EXCEPT the bearer-authenticated pipeline — mirroring the rendered
// page (engine/page.ts buildClientData), so vetoed content can't be read back
// out through the API. The bearer bot gets the full array because the runner
// must echo tombstones verbatim or its next save 422s; an agent bearer gets the
// editor view a signed-in person's article page carries, for the same reason.
// The {.+\.json} suffix pattern wins over the catch-all /:slug routes by
// registration order, so a slug literally named "x.json" can't shadow this
// route (it'd be served at /api/article/x.json.json).
app.get("/api/article/:slug{.+\\.json}", async (c) => {
  const slug = c.req.param("slug").replace(/\.json$/, "");
  const db = drizzle(c.env.DB);
  const row = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  if (!row) return c.json({ ok: false, error: "unknown slug" }, 404);
  const user = await getUser(c);
  const annotations = JSON.parse(row.annotations) as unknown[];
  const full = user?.role === "bot";
  // An agent gets the human editor's view: tombstones included (it must post
  // human ones back unchanged), private metadata left out (the save restores it).
  const items = full
    ? annotations
    : user?.role === "agent"
      ? editorItems(annotations as AnnRecord[])
      : publicItems(annotations as AnnRecord[]);
  return c.json({
    slug: row.slug,
    wikipedia_title: row.wikipediaTitle,
    display_title: row.displayTitle,
    version: row.version,
    wikidata_qid: row.wikidataQid,
    revid: row.revid,
    latest_revid: row.latestRevid,
    schema_version: row.schemaVersion,
    annotations: items,
  });
});

// ---- create an article (pipeline bearer only; D-C1) ----
// The moderate.py `new` mode's missing write path: bot-discovered articles
// enter D1 here (POST 404s on unknown slugs by design — creation is explicit).
app.put("/api/article/:slug", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  const user = await requireRole(c, ["bot"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const { success: allowed } = await c.env.EDIT_LIMITER.limit({ key: `edit:${user.id}` });
  if (!allowed) return c.json({ ok: false, error: "rate limited — slow down" }, 429);
  const slug = c.req.param("slug");
  if (RESERVED.has(slug)) return c.json({ ok: false, error: "reserved slug" }, 400);

  let posted: {
    wikipedia_title?: unknown;
    display_title?: unknown;
    wikidata_qid?: unknown;
    revid?: unknown;
    annotations?: unknown;
    schema_version?: unknown;
    comment?: unknown;
    meta?: unknown;
  };
  const body = await readJsonCapped(c, MAX_JSON_BODY_BYTES.article);
  if (!body.ok) return body.response;
  posted = body.value as typeof posted;
  if (!posted || typeof posted !== "object" || Array.isArray(posted)) return c.json({ ok: false, error: "expected JSON object" }, 400);
  if (
    typeof posted.wikipedia_title !== "string" ||
    posted.wikipedia_title.length === 0 ||
    posted.wikipedia_title.length > MAX_FIELD_LEN
  ) {
    return c.json({ ok: false, error: "bad wikipedia_title" }, 400);
  }
  if (
    posted.display_title !== undefined &&
    (typeof posted.display_title !== "string" ||
      posted.display_title.length === 0 ||
      posted.display_title.length > MAX_FIELD_LEN)
  ) {
    return c.json({ ok: false, error: "bad display_title" }, 400);
  }
  if (
    posted.wikidata_qid !== undefined &&
    (typeof posted.wikidata_qid !== "string" || posted.wikidata_qid.length > MAX_FIELD_LEN)
  ) {
    return c.json({ ok: false, error: "bad wikidata_qid" }, 400);
  }
  // F16: pipeline creates must pin the Wikipedia revision they annotated
  // against. All 709 production rows carry a non-null revid — this codifies
  // that reality (a null pin would also break drift detection for the row).
  if (typeof posted.revid !== "number" || !Number.isSafeInteger(posted.revid) || posted.revid <= 0) {
    return c.json({ ok: false, error: "revid required for pipeline creates" }, 400);
  }
  const revid: number = posted.revid;
  let metaJson: string | null = null;
  if (posted.meta !== undefined) {
    if (typeof posted.meta !== "object" || posted.meta === null || Array.isArray(posted.meta)) {
      return c.json({ ok: false, error: "meta must be an object" }, 400);
    }
    metaJson = JSON.stringify(posted.meta);
    if (metaJson.length > MAX_META_BYTES) return c.json({ ok: false, error: "meta too large" }, 413);
  }
  if (!Array.isArray(posted.annotations)) return c.json({ ok: false, error: "missing annotations" }, 400);
  const postedJson = JSON.stringify(posted.annotations);
  const validationErr = validateAnnotations(c, posted.annotations, postedJson);
  if (validationErr) return validationErr;

  const db = drizzle(c.env.DB);
  const existing = (
    await db.select({ slug: articles.slug }).from(articles).where(eq(articles.slug, slug)).limit(1)
  )[0];
  if (existing) return c.json({ error: "exists" }, 409);

  // Same id discipline as saves: posted ids were validated above; annotations
  // without one get a fresh id (no stored pool to adopt from on create).
  if (posted.schema_version !== undefined && ![3, NATIVE_SCHEMA_VERSION].includes(posted.schema_version as number)) {
    return c.json({ ok: false, error: "unknown application storage format" }, 400);
  }
  // An explicit schema_version wins; otherwise the posted items decide, so a
  // legacy envelope that never named its format is not validated as native.
  const createSchemaVersion = posted.schema_version === 3 || (posted.schema_version === undefined && !posted.annotations.some(isNativeItem))
    ? 3 : NATIVE_SCHEMA_VERSION;
  if (createSchemaVersion === 3 && posted.annotations.some(isNativeItem)) return c.json({ ok: false, error: "native records require native storage format" }, 400);
  if (createSchemaVersion === NATIVE_SCHEMA_VERSION) {
    const errors = validateNativeItems(posted.annotations, { wikipediaTitle: posted.wikipedia_title as string, revid });
    if (errors.length) return c.json({ ok: false, error: "invalid native annotations", problems: errors.slice(0, 20) }, 400);
  }
  const finalAnnotations = healAnnotationIds([], restorePrivateMetadata([], posted.annotations as AnnRecord[]).map(a => ({
    ...a, ...(a.provenance === "human" ? { provenance: "ai" } : {}),
  })));
  const annJson = JSON.stringify(finalAnnotations);
  const now = Date.now();
  const comment = typeof posted.comment === "string" ? posted.comment.slice(0, 500) : null;

  // F9: the whole create (article row + revision + moderation_state + 'add'
  // events, D-C3) lands in one atomic batch — a PK conflict on a racing
  // duplicate create aborts everything.
  const createBatch: WriteBatch = [
    db.insert(articles).values({
      slug,
      wikipediaTitle: posted.wikipedia_title,
      displayTitle: (posted.display_title as string | undefined) ?? posted.wikipedia_title,
      wikidataQid: (posted.wikidata_qid as string | undefined) ?? null,
      revid,
      annotations: annJson,
      schemaVersion: createSchemaVersion,
      version: 1,
      ...statusCounts(finalAnnotations),
      createdAt: now,
      updatedAt: now,
    }),
    db.insert(revisions).values({
      slug,
      userId: user.id,
      annotations: annJson,
      sourceRevid: revid,
      schemaVersion: createSchemaVersion,
      comment: comment ?? "create",
      kind: "pipeline",
      meta: metaJson,
      parentId: null,
      createdAt: now,
    }),
    db
      .insert(moderationState)
      .values({ slug, lastReviewedAt: now, lastReviewedVersion: 1, updatedAt: now })
      .onConflictDoUpdate({
        target: moderationState.slug,
        set: { lastReviewedAt: now, lastReviewedVersion: 1, updatedAt: now },
      }),
    ...eventInsertStatements(
      db,
      eventRowsFromChanges(diffAnnotations([], finalAnnotations), {
        revisionId: newRevisionId(slug),
        slug,
        actorType: "pipeline",
        userId: user.id,
        now,
      }),
    ),
  ];
  await db.batch(createBatch);
  console.log(
    JSON.stringify({
      event: "create",
      slug,
      user_id: user.id,
      annotations: finalAnnotations.length,
      revid,
      t: now,
    }),
  );
  return c.json({ ok: true, slug, version: 1 }, 201);
});

// Editing is off on the annotated article pages (decision 5, option (b) of the
// signed public-editing plan, 2026-11-06, carrying Jack's 2026-11-05
// retirement decision: "Editing goes; Confirm and Report replace it"). The
// pages and their routes stay, and stay readable; what stops is the writing.
// A later Release 2 cutover deletes the routes and assets — it is NOT run here
// and waits for R2, which gives the overlay history, diffs and revert.
//
// Refused: human saves, proposal decisions and PR #126's agent annotation
// saves. NOT refused: the pipeline bearer (the nightly still writes
// annotations), revert, patrol, flags, watchlists and every read. Brain writes
// are untouched.
export const SLUG_EDITING_OFF =
  "editing has moved off the annotated article pages; tag the passage on its /articles page instead";

async function editingOffHere(c: Context<{ Bindings: Env }>, slug: string): Promise<Response> {
  const db = drizzle(c.env.DB);
  const row = (await db.select({ title: articles.wikipediaTitle }).from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  const entry = row ? await articlesSummaryFor(c.env, row.title) : null;
  const href = entry ? articlesHref(entry.pageid, entry.title) : null;
  return c.json({
    ok: false,
    error: SLUG_EDITING_OFF,
    articles_href: href,
    detail: href
      ? "This article's passages are on its formalization page, where anyone signed in can tag them, change a tag or say a link is wrong."
      : "No record set covers this article yet, so it has no formalization page; nothing here takes edits.",
  }, 403);
}

// ---- save an edit (pipeline bearer with role 'bot'; sessions and agents are
// refused — editing has moved to the formalization reader's overlay) ----
app.post("/api/article/:slug", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  const user = await getUser(c);
  if (!user) return c.json({ ok: false, error: "login required" }, 401);
  // Decision 5(b): off unless an admin turned the plane's editing back on
  // (site_settings.slug_editing), which needs no release.
  if (user.role !== "bot" && !(await slugEditingAllowed(c.env))) {
    return editingOffHere(c, c.req.param("slug"));
  }
  const isBot = user.role === "bot";
  // An agent token (agents.ts) writes under the pipeline's rules (base_version
  // required, human annotations protected, proposals for the rest) but holds
  // none of its powers: no revid re-pin, no proposal decisions, no review stamp.
  const isAgent = user.role === "agent";
  const isAi = isBot || isAgent;
  const revisionKind = isBot ? "pipeline" : isAgent ? "agent" : "edit";
  const { success: allowed } = await c.env.EDIT_LIMITER.limit({ key: editLimitKey(user) });
  if (!allowed) return c.json({ ok: false, error: "rate limited — slow down" }, 429);
  const slug = c.req.param("slug");
  const db = drizzle(c.env.DB);
  const row = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  if (!row) return c.json({ ok: false, error: "unknown slug" }, 404);

  let posted: {
    annotations?: unknown;
    schema_version?: unknown;
    comment?: unknown;
    base_version?: unknown;
    revid?: unknown;
    meta?: unknown;
    action?: unknown;
    annotation_id?: unknown;
    proposal_id?: unknown;
  };
  const body = await readJsonCapped(c, MAX_JSON_BODY_BYTES.article);
  if (!body.ok) return body.response;
  posted = body.value as typeof posted;
  if (!posted || typeof posted !== "object" || Array.isArray(posted)) return c.json({ ok: false, error: "expected JSON object" }, 400);

  // ---- endorse (D-C2): {action:'endorse', annotation_id, base_version} ----
  // The human-agreement signal: flips one stored annotation's provenance to
  // 'human' server-side, content untouched. Session users only — a bot
  // endorsing itself would be meaningless (403). This replaces the editor's
  // old provenance-flip-and-save, which stampProvenance reverts by design.
  if (posted.action !== undefined) {
    // ---- approve/reject a pending AI proposal (docs/propose-then-approve.md) --
    // Proposals live inert in moderation_state. A SESSION approve applies the
    // delta and keeps provenance:'human' (Jack owns it — findLostHuman keeps
    // protecting it). Under the Human-at-boundaries policy (ROADMAP binding
    // decision, ratified 2026-08-06) the PIPELINE_TOKEN bearer may also
    // decide: an AI approve that changes a human annotation's bytes re-labels
    // it 'ai-moderated' (attribution is never laundered — AI-changed bytes
    // are never left marked 'human', and 'human' is never minted here).
    // Humans still gate every cross-site push (mathlib4 PRs, Wikidata, WP).
    if (posted.action === "approve_proposal" || posted.action === "reject_proposal") {
      // Deciding a proposal is a MODERATION act (reject permanently suppresses
      // re-proposals) — patroller/admin sessions or the pipeline bearer.
      // Ordinary users still see nothing: the banner/queue are role-gated too.
      if (!isBot && user.role !== "patroller" && user.role !== "admin") {
        return c.json({ ok: false, error: "forbidden" }, 403);
      }
      if (!isProposalId(posted.proposal_id)) return c.json({ ok: false, error: "bad proposal_id" }, 400);
      const proposalId = posted.proposal_id;
      // D1 has no read-in-batch, so the decision batch below revalidates both
      // this exact proposal blob and the lifecycle row's pending status before
      // it changes article or moderation state. A concurrent merge or decision
      // aborts the whole transaction through the fail-closed article guard.
      const ms = (await db.select().from(moderationState).where(eq(moderationState.slug, slug)).limit(1))[0];
      const expectedProposalJson = ms?.proposal ?? null;
      const pending = parsePending(expectedProposalJson);
      const prop = pending.find((p) => p.proposalId === proposalId);
      if (!prop) return c.json({ ok: false, error: "proposal not found" }, 404);
      const now = Date.now();
      const remaining = pending.filter((p) => p.proposalId !== proposalId);
      const remainingJson = remaining.length ? JSON.stringify(remaining) : null;

      if (posted.action === "reject_proposal") {
        const rejected = parseRejected(ms?.rejectedProposals);
        rejected.push({ annotationId: prop.annotationId, fieldsSig: fieldsSig(prop.fields) });
        const rejectReason = validRejectReason((posted as { reject_reason?: unknown }).reject_reason);
        const rejectBatch: WriteBatch = [
          db
            .update(articles)
            .set({
              version: guardedProposalDecisionVersion(
                slug,
                proposalId,
                row.version,
                row.version,
                expectedProposalJson,
              ),
            })
            .where(eq(articles.slug, slug)),
          db
            .update(moderationState)
            .set({ proposal: remainingJson, rejectedProposals: JSON.stringify(rejected.slice(-500)), updatedAt: now })
            .where(eq(moderationState.slug, slug)),
          // Lifecycle log (dual-write): the decision + the human's reason enum.
          db
            .update(proposals)
            .set({ status: "rejected", rejectReason, decidedAt: now, decidedBy: user.id })
            .where(and(eq(proposals.id, proposalId), eq(proposals.status, "pending"))),
        ];
        const stale = await runGuardedArticleBatch(c, db, slug, row, rejectBatch);
        if (stale) return stale;
        console.log(JSON.stringify({ event: "proposal-reject", slug, user_id: user.id, actor: isBot ? "ai" : "human", proposal_id: proposalId, reject_reason: rejectReason, t: now }));
        return c.json({ ok: true, rejected: true });
      }

      // approve_proposal — mutates the annotation, so CAS on version.
      if (typeof posted.base_version !== "number") return c.json({ ok: false, error: "base_version required" }, 400);
      if (posted.base_version !== row.version) {
        return c.json({ error: "stale", version: row.version, annotations: isBot ? JSON.parse(row.annotations) : editorItems(JSON.parse(row.annotations) as AnnRecord[]) }, 409);
      }
      const stored = JSON.parse(row.annotations) as AnnRecord[];
      // A tombstoned target is as dead as a missing one: a `rejected`
      // annotation is a human veto, and approving a pre-tombstone proposal
      // would resurrect it (flip rejected → formalized). Same rule as
      // mergeProposals' validIds and the bot-save sweep.
      const idx = stored.findIndex((a) => a.id === prop.annotationId && a.status !== "rejected");
      if (idx === -1) {
        // Target annotation gone — drop the stale proposal, no content write.
        const staleTargetBatch: WriteBatch = [
          db
            .update(articles)
            .set({
              version: guardedProposalDecisionVersion(
                slug,
                proposalId,
                row.version,
                row.version,
                expectedProposalJson,
              ),
            })
            .where(eq(articles.slug, slug)),
          db.update(moderationState).set({ proposal: remainingJson, updatedAt: now }).where(eq(moderationState.slug, slug)),
          db
            .update(proposals)
            .set({ status: "stale", decidedAt: now, decidedBy: user.id })
            .where(and(eq(proposals.id, proposalId), eq(proposals.status, "pending"))),
        ];
        const stale = await runGuardedArticleBatch(c, db, slug, row, staleTargetBatch);
        if (stale) return stale;
        return c.json({ ok: false, error: "annotation gone", dropped: true }, 409);
      }
      if (isNativeItem(stored[idx]) && ["mathlib", "decl", "module", "anchor", "anchors"].some(key => key in prop.fields)) {
        return c.json({ ok: false, error: "legacy proposal requires explicit native rebase", proposal_id: proposalId }, 409);
      }
      const { next, changed } = applyProposalFields(stored[idx], prop.fields);
      if (changed.length === 0) {
        // Already matches (e.g. applied by an earlier edit) — just clear it.
        // Lifecycle: approved (the human accepted it; the delta is in effect).
        const noopApprovalBatch: WriteBatch = [
          db
            .update(articles)
            .set({
              version: guardedProposalDecisionVersion(
                slug,
                proposalId,
                row.version,
                row.version,
                expectedProposalJson,
              ),
            })
            .where(eq(articles.slug, slug)),
          db.update(moderationState).set({ proposal: remainingJson, updatedAt: now }).where(eq(moderationState.slug, slug)),
          db
            .update(proposals)
            .set({ status: "approved", decidedAt: now, decidedBy: user.id })
            .where(and(eq(proposals.id, proposalId), eq(proposals.status, "pending"))),
        ];
        const stale = await runGuardedArticleBatch(c, db, slug, row, noopApprovalBatch);
        if (stale) return stale;
        return c.json({ ok: true, noop: true, version: row.version });
      }
      if (isBot) {
        // AI decision (Human-at-boundaries): NEVER mint 'human'. AI-changed
        // bytes on a human-owned annotation re-label to 'ai-moderated'; any
        // other provenance passes through untouched.
        if (next.provenance === "human") next.provenance = "ai-moderated";
      } else {
        next.provenance = "human"; // Jack approved it; keep it human-protected
      }
      const finals = stored.slice();
      finals[idx] = next;
      const finalsJson = JSON.stringify(finals);
      const validationErr = validateAnnotations(c, finals, finalsJson, { wikipediaTitle: row.wikipediaTitle, revid: row.revid });
      if (validationErr) return validationErr;
      const newVersion = row.version + 1;
      const prior = (
        await db.select({ id: revisions.id }).from(revisions).where(eq(revisions.slug, slug)).orderBy(desc(revisions.id)).limit(1)
      )[0];
      const approvalBatch: WriteBatch = [
        db
          .update(articles)
          .set({
            annotations: finalsJson,
            version: guardedProposalDecisionVersion(
              slug,
              proposalId,
              row.version,
              newVersion,
              expectedProposalJson,
            ),
            updatedAt: now,
            ...statusCounts(finals),
          })
          .where(eq(articles.slug, slug)),
        db.insert(revisions).values({
          slug,
          userId: user.id,
          annotations: finalsJson,
          sourceRevid: row.revid,
          schemaVersion: row.schemaVersion,
          // comment prefix agrees with the kind so feeds/exports read right
          comment: `${isBot ? "proposal-decided-ai" : "proposal-approved"}:${proposalId}`,
          // Distinct kind for AI decisions so /recent-changes, the RQ exports
          // and the revisions ladder can separate the two decision channels.
          kind: isBot ? "proposal-decided-ai" : "proposal-approved",
          parentId: prior?.id ?? null,
          createdAt: now,
        }),
        ...eventInsertStatements(db, [
          {
            revisionId: newRevisionId(slug),
            slug,
            annotationId: prop.annotationId,
            eventType: "modify",
            // 'pipeline' IS the schema's AI actor label (0005 CHECK constraint;
            // bot saves already log it) — the decision channel is separated by
            // the revision kind 'proposal-decided-ai', not by a third enum value.
            actorType: isBot ? "pipeline" : "human",
            userId: user.id,
            fieldChanges: serializeFieldChanges(changed),
            createdAt: now,
          },
        ]),
        db.update(moderationState).set({ proposal: remainingJson, updatedAt: now }).where(eq(moderationState.slug, slug)),
        db
          .update(proposals)
          .set({ status: "approved", decidedAt: now, decidedBy: user.id })
          .where(and(eq(proposals.id, proposalId), eq(proposals.status, "pending"))),
      ];
      const stale = await runGuardedArticleBatch(c, db, slug, row, approvalBatch);
      if (stale) return stale;
      console.log(JSON.stringify({ event: "proposal-approve", slug, user_id: user.id, actor: isBot ? "ai" : "human", proposal_id: proposalId, version: newVersion, t: now }));
      return c.json({ ok: true, version: newVersion });
    }

    if (posted.action !== "endorse") return c.json({ ok: false, error: "unknown action" }, 400);
    // endorse stays session-only: it flips provenance to 'human', and a bot
    // or agent endorsing (minting 'human') would launder attribution — hard line.
    if (isAi) return c.json({ ok: false, error: "forbidden" }, 403);
    const annotationId = posted.annotation_id;
    if (typeof annotationId !== "string" || !ANNOTATION_ID_RE.test(annotationId)) {
      return c.json({ ok: false, error: "bad annotation_id" }, 400);
    }
    if (typeof posted.base_version !== "number") {
      return c.json({ ok: false, error: "base_version required" }, 400);
    }
    if (posted.base_version !== row.version) {
      return c.json(
        { error: "stale", version: row.version, annotations: isBot ? JSON.parse(row.annotations) : editorItems(JSON.parse(row.annotations) as AnnRecord[]) },
        409,
      );
    }
    const stored = JSON.parse(row.annotations) as AnnRecord[];
    const idx = stored.findIndex((a) => a.id === annotationId);
    if (idx === -1) return c.json({ error: "annotation not found" }, 404);
    const priorProvenance = stored[idx].provenance ?? null;
    const finals = stored.slice();
    finals[idx] = { ...stored[idx], provenance: "human" };
    const annJson = JSON.stringify(finals);
    const validationErr = validateAnnotations(c, finals, annJson, { wikipediaTitle: row.wikipediaTitle, revid: row.revid });
    if (validationErr) return validationErr;
    const now = Date.now();
    const newVersion = row.version + 1;
    const prior = (
      await db.select({ id: revisions.id }).from(revisions).where(eq(revisions.slug, slug)).orderBy(desc(revisions.id)).limit(1)
    )[0];
    const endorseBatch: WriteBatch = [
      db
        .update(articles)
        .set({
          annotations: annJson,
          version: sql`CASE WHEN ${articles.version} = ${row.version} THEN ${newVersion} ELSE NULL END`,
          updatedAt: now,
          ...statusCounts(finals),
        })
        .where(eq(articles.slug, slug)),
      db.insert(revisions).values({
        slug,
        userId: user.id,
        annotations: annJson,
        sourceRevid: row.revid,
        schemaVersion: row.schemaVersion,
        comment: `endorse:${annotationId}`,
        kind: "edit",
        parentId: prior?.id ?? null,
        createdAt: now,
      }),
      ...eventInsertStatements(db, [
        {
          revisionId: newRevisionId(slug),
          slug,
          annotationId,
          eventType: "endorse",
          actorType: "human",
          userId: user.id,
          fieldChanges: serializeFieldChanges([
            { field: "provenance", from: priorProvenance, to: "human" },
          ]),
          createdAt: now,
        },
      ]),
    ];
    const stale = await runGuardedArticleBatch(c, db, slug, row, endorseBatch);
    if (stale) return stale;
    console.log(
      JSON.stringify({
        event: "endorse",
        slug,
        user_id: user.id,
        annotation_id: annotationId,
        version: newVersion,
        t: now,
      }),
    );
    return c.json({ ok: true, version: newVersion });
  }

  if (!Array.isArray(posted.annotations)) return c.json({ ok: false, error: "missing annotations" }, 400);

  const postedJson = JSON.stringify(posted.annotations);
  const validationErr = validateAnnotations(c, posted.annotations, postedJson);
  if (validationErr) return validationErr;
  const postedAnnotations = restorePrivateMetadata(JSON.parse(row.annotations) as AnnRecord[], posted.annotations as AnnRecord[]);
  if (row.schemaVersion === NATIVE_SCHEMA_VERSION) {
    if (posted.annotations.some(a => !isNativeItem(a))) return c.json({ ok: false, error: "native article requires native work items" }, 400);
  } else if (posted.annotations.some(isNativeItem) || posted.schema_version === NATIVE_SCHEMA_VERSION) {
    return c.json({ ok: false, error: "explicit native migration required" }, 409);
  }

  // Bearer request fields. Bearer saves (pipeline and agents) must rebase
  // explicitly (no back-compat carve-out) and may attach metadata for the
  // revision log; only the pipeline may re-pin the article's Wikipedia revid.
  // An agent may not claim a run_id: revert-run selects revisions by it.
  let postedRevid: number | null = null;
  let metaJson: string | null = null;
  if (isAi) {
    if (typeof posted.base_version !== "number") {
      return c.json({ ok: false, error: "base_version required for pipeline writes" }, 400);
    }
    if (isAgent && posted.revid !== undefined) {
      return c.json({ ok: false, error: "revid is pipeline-only" }, 400);
    }
    if (posted.revid !== undefined) {
      if (typeof posted.revid !== "number" || !Number.isSafeInteger(posted.revid) || posted.revid <= 0) {
        return c.json({ ok: false, error: "bad revid" }, 400);
      }
      postedRevid = posted.revid;
    }
    if (posted.meta !== undefined) {
      if (typeof posted.meta !== "object" || posted.meta === null || Array.isArray(posted.meta)) {
        return c.json({ ok: false, error: "meta must be an object" }, 400);
      }
      if (isAgent && "run_id" in posted.meta) {
        return c.json({ ok: false, error: "meta.run_id is pipeline-only" }, 400);
      }
      metaJson = JSON.stringify(posted.meta);
      if (metaJson.length > MAX_META_BYTES) return c.json({ ok: false, error: "meta too large" }, 413);
    }
  }

  // Optimistic concurrency: if the client sent the version it edited against and
  // it no longer matches the current row, reject without writing so the client
  // can rebase. Absent base_version → write unconditionally (back-compat,
  // session saves only — bearer writes were required to send it above).
  if (typeof posted.base_version === "number" && posted.base_version !== row.version) {
    return c.json(
      { error: "stale", version: row.version, annotations: isBot ? JSON.parse(row.annotations) : editorItems(JSON.parse(row.annotations) as AnnRecord[]) },
      409,
    );
  }

  const stored = JSON.parse(row.annotations) as AnnRecord[];
  let finalAnnotations: AnnRecord[];
  if (isAi) {
    // Human-preservation assertion (server-side _preserve_human twin): a bot
    // or agent write may never lose or alter a stored provenance='human' annotation —
    // tombstones (status='rejected') included; they are human vetoes.
    // A pin advance moves every active article-local source; that move is
    // article metadata, so human items are compared in their repinned form.
    const expected = row.schemaVersion === NATIVE_SCHEMA_VERSION && postedRevid !== null && postedRevid !== row.revid
      ? repinArticleSources(stored, { wikipediaTitle: row.wikipediaTitle, revid: row.revid }, postedRevid) : stored;
    const missing = findLostHuman(expected, postedAnnotations);
    if (missing.length > 0) {
      return c.json({ ok: false, error: "human annotation lost", missing }, 422);
    }
    // Human ownership can be retained only from the protected stored record.
    // A client (including an imported annotation extension) cannot mint endorsement.
    // An agent's new and changed annotations are stamped 'ai' outright: it
    // cannot mint 'ai-moderated' either, which only a proposal decision earns.
    finalAnnotations = isAgent
      ? stampProvenance(stored, postedAnnotations, "ai")
      : postedAnnotations.map(a => ({ ...a,
        ...(a.provenance === "human" && findMatch(a, stored)?.provenance !== "human" ? { provenance: "ai" } : {}),
      }));
  } else {
    // Session saves: provenance is stamped server-side from the actor — new or
    // changed annotations become 'human'; unchanged ones keep their stored
    // provenance. Clients can't launder provenance in either direction.
    finalAnnotations = stampProvenance(stored, postedAnnotations);
  }
  if (isAgent) {
    // stampProvenance matches an id-less item to its stored twin by anchor
    // signature, so a second copy of a human annotation would keep 'human'.
    // Each stored annotation lends its provenance to one posted item: the one
    // carrying its id, else the first id-less match (healAnnotationIds pairs
    // them the same way). Every other item is the agent's own: 'ai'.
    const byId = new Map(stored.filter((a) => typeof a.id === "string").map((a): [unknown, AnnRecord] => [a.id, a]));
    const claimed = new Set<AnnRecord>(finalAnnotations.flatMap((a) => (byId.has(a.id) ? [byId.get(a.id)!] : [])));
    const fresh = new Set<AnnRecord>();
    finalAnnotations = finalAnnotations.map((a) => {
      if (byId.has(a.id)) return a;
      const twin = findMatch(a, stored);
      if (twin && !claimed.has(twin)) {
        claimed.add(twin);
        return a;
      }
      const own = { ...a, provenance: "ai" };
      fresh.add(own);
      return own;
    });
    // A human tombstone vetoes its statement: an agent may not annotate it anew
    // (the pipeline's prompt carries the same rule, site/batch_annotate.py).
    const vetoed = new Set(stored.filter((a) => a.provenance === "human" && a.status === "rejected").map(anchorSig));
    const revived = [...fresh].filter((a) => a.status !== "rejected" && vetoed.has(anchorSig(a)));
    if (revived.length > 0) {
      return c.json({ ok: false, error: "statement vetoed by a person", vetoed: revived.map((a) => a.label ?? anchorSig(a)) }, 422);
    }
  }
  // C1 lazy-heal (both branches): adopt the stored twin's id for annotations
  // posted without one, mint fresh ids for truly-new annotations. Runs after
  // the helpers above (they match posted-without-id to stored-by-signature)
  // and before persisting, so every save converges on full id coverage.
  finalAnnotations = healAnnotationIds(stored, finalAnnotations);
  const finalValidationErr = row.schemaVersion === NATIVE_SCHEMA_VERSION
    ? validateAnnotations(c, finalAnnotations, JSON.stringify(finalAnnotations), { wikipediaTitle: row.wikipediaTitle, revid: postedRevid ?? row.revid }) : null;
  if (finalValidationErr) return finalValidationErr;

  // Propose-then-approve: a bot review may carry proposals to update human
  // annotations it could NOT change (findLostHuman preserved them verbatim).
  // Merge any into moderation_state.proposal — inert advisory data until Jack
  // approves — deduped vs already-pending / previously-rejected deltas, and only
  // for proposals that target a currently-live annotation id. Runs before the
  // no-op short-circuit so a "reviewed, changed nothing but proposed X" pass is
  // captured. Never touches articles.annotations.
  const incomingProposals =
    isAi && posted.meta && typeof posted.meta === "object"
      ? (posted.meta as { ladder?: { proposals?: unknown } }).ladder?.proposals
      : undefined;
  let proposalReconciliationStatements: BatchItem<"sqlite">[] = [];
  let expectedProposalJson: string | null = null;
  // Runs on EVERY bot save
  // Runs on EVERY bot save (not only ones carrying new proposals): the
  // staleness sweep below must fire even when meta.ladder.proposals is empty,
  // or a dead-target pending proposal survives until someone clicks approve.
  // Agent saves run it too: they file proposals the same way.
  if (isAi) {
    const pnow = Date.now();
    const ms = (await db.select().from(moderationState).where(eq(moderationState.slug, slug)).limit(1))[0];
    expectedProposalJson = ms?.proposal ?? null;
    const existingPending = parsePending(expectedProposalJson);
    // Exclude tombstones: a `rejected` annotation is a human veto and must
    // never be a proposal target (else an approved proposal could resurrect a
    // veto). mergeProposals drops any proposal whose id isn't in this set.
    // liveById additionally powers the no-delta guard: the concrete delta each
    // proposal would apply is computed against these exact annotations.
    const liveById = new Map<string, AnnRecord>();
    for (const a of finalAnnotations) {
      if (a.status !== "rejected" && typeof a.id === "string") liveById.set(a.id, a);
    }
    const liveIds = new Set(liveById.keys());
    // Blob↔table reconciliation (the dual-write self-heal): a decision racing
    // a bot save on the same slug can diverge the two stores in either
    // direction (a blind blob overwrite erases a just-merged entry → zombie
    // pending table row; a bot merge re-writes an entry a human just decided →
    // ghost blob entry). Every bot save heals both.
    const tableRows = await db
      .select({ id: proposals.id, status: proposals.status })
      .from(proposals)
      .where(eq(proposals.slug, slug));
    const tableStatus = new Map(tableRows.map((r) => [r.id, r.status]));
    // Ghost heal: blob entries whose lifecycle row is already decided.
    const undecided = existingPending.filter((p) => (tableStatus.get(p.proposalId) ?? "pending") === "pending");
    // Staleness sweep: pending proposals whose target no longer exists (or was
    // tombstoned since) can never be approved — drop them from the hot blob and
    // record the silent expiry in the lifecycle log instead of losing it.
    const staleNow = undecided.filter((p) => !liveIds.has(p.annotationId));
    const liveStillPending = undecided.filter((p) => liveIds.has(p.annotationId));
    // No-delta sweep (self-heal): a pending proposal whose delta vs the CURRENT
    // target is now empty — either it was filed as a "confirmation" before the
    // merge guard existed, or a later edit already applied the same values —
    // can only ever approve to a no-op. Same applyProposalFields computation as
    // the incoming-merge guard, so historical no-delta rows (e.g. the 2026-08
    // batch of 8) disappear from the queue on the next nightly bot save that
    // touches their slug, with the expiry recorded as 'stale' in the lifecycle
    // log — no manual cleanup pass needed.
    const noDeltaNow = liveStillPending.filter((p) => {
      const live = liveById.get(p.annotationId);
      return live !== undefined && applyProposalFields(live, p.fields).changed.length === 0;
    });
    const noDeltaIds = new Set(noDeltaNow.map((p) => p.proposalId));
    const stillPending = liveStillPending.filter((p) => !noDeltaIds.has(p.proposalId));
    // posted.meta may be absent entirely (the sweep runs on every bot save).
    const postedMeta = (posted.meta && typeof posted.meta === "object" ? posted.meta : {}) as {
      run_id?: unknown;
      model?: unknown;
    };
    // An agent proposes only on human annotations (it edits the rest itself),
    // and keeps at most AGENT_PENDING_PER_ARTICLE pending on one article and
    // AGENT_PENDING_TOTAL overall, so no agent can fill an article's queue
    // (MAX_PENDING) or push other proposals out of the 200-row review window.
    let incoming = incomingProposals;
    if (isAgent && Array.isArray(incomingProposals)) {
      const [{ pendingTotal }] = await db
        .select({ pendingTotal: sql<number>`COUNT(*)` })
        .from(proposals)
        .where(and(eq(proposals.proposedBy, user.id), eq(proposals.status, "pending")));
      const room = Math.min(
        AGENT_PENDING_PER_ARTICLE - stillPending.filter((p) => p.proposedBy === user.id).length,
        AGENT_PENDING_TOTAL - pendingTotal,
      );
      incoming = incomingProposals
        .filter((p) => {
          const id = (p as { annotationId?: unknown } | null)?.annotationId;
          return typeof id === "string" && liveById.get(id)?.provenance === "human";
        })
        .slice(0, Math.max(0, room));
    }
    const postedModel = typeof postedMeta.model === "string" ? postedMeta.model : undefined;
    const { merged, droppedNoDelta } = mergeProposals(stillPending, parseRejected(ms?.rejectedProposals), incoming, {
      now: pnow,
      runId: typeof postedMeta.run_id === "string" ? postedMeta.run_id : undefined,
      model: isAgent ? postedModel?.slice(0, AGENT_MODEL_MAX) : postedModel,
      proposedBy: isAgent ? user.id : undefined,
      validIds: liveIds,
      liveById,
    });
    if (droppedNoDelta > 0 || noDeltaNow.length > 0) {
      // Structured log for the save: how many no-delta proposals were stopped
      // at the door (incoming) vs swept out of the existing queue (pending).
      console.log(
        JSON.stringify({ event: "proposal-no-delta-drop", slug, incoming_dropped: droppedNoDelta, pending_swept: noDeltaNow.length, t: pnow }),
      );
    }
    // Zombie heal: table rows still 'pending' that are in neither the incoming
    // blob nor the pre-existing one (their blob entry was lost to a race) —
    // sweep to stale so /proposals and /stats can't show undecidable rows.
    const mergedIds = new Set(merged.map((p) => p.proposalId));
    const blobIds = new Set(existingPending.map((p) => p.proposalId));
    const zombies = tableRows.filter((r) => r.status === "pending" && !mergedIds.has(r.id) && !blobIds.has(r.id));
    const blobChanged = merged.length !== existingPending.length ||
      merged.some((p, i) => p.proposalId !== existingPending[i]?.proposalId);
    if (blobChanged || staleNow.length > 0 || noDeltaNow.length > 0 || zombies.length > 0) {
      const proposalJson = merged.length ? JSON.stringify(merged) : null;
      const newOnes = merged.slice(stillPending.length);
      proposalReconciliationStatements = [
        db
          .insert(moderationState)
          .values({ slug, proposal: proposalJson, updatedAt: pnow })
          .onConflictDoUpdate({ target: moderationState.slug, set: { proposal: proposalJson, updatedAt: pnow } }),
        // Lifecycle log (dual-write): one row per NEW proposal…
        ...newOnes.map((p) =>
          db.insert(proposals).values({
            id: p.proposalId,
            slug,
            annotationId: p.annotationId,
            fields: JSON.stringify(p.fields),
            fieldsSig: fieldsSig(p.fields),
            reason: p.reason || null,
            runId: p.runId ?? null,
            model: p.model ?? null,
            proposedBy: p.proposedBy ?? null,
            status: "pending",
            createdAt: p.createdAt,
          }),
        ),
        // …the silent expiries (dead targets + no-delta self-heal), and the
        // zombie rows healed to stale.
        ...[...staleNow.map((p) => p.proposalId), ...noDeltaNow.map((p) => p.proposalId), ...zombies.map((z) => z.id)].map((pid) =>
          db
            .update(proposals)
            .set({ status: "stale", decidedAt: pnow })
            .where(and(eq(proposals.id, pid), eq(proposals.status, "pending"))),
        ),
      ];
    }
  }

  // TESTAGENT#2: short-circuit no-op saves. If post-heal annotations are
  // deep-equal to what's stored and the save doesn't move the revid pin,
  // write NOTHING — no article UPDATE, no revision, no events (version-
  // bumping no-ops were churning the render cache and the revision log).
  // EXCEPTION: a bot no-op still stamps moderation_state (last_reviewed_at/
  // version), otherwise a reviewed-but-unchanged article never leaves the
  // review queue (and the F2 recency-aware flagged tier never releases it).
  // An agent no-op writes only its proposals (it is not the review the queue
  // tracks); session no-op saves skip the stamp.
  if (deepEqual(stored, finalAnnotations) && (postedRevid === null || postedRevid === row.revid)) {
    if (isAi) {
      const now = Date.now();
      const noopBatch: WriteBatch = [
        db
          .update(articles)
          .set({
            version: guardedBotSaveVersion(slug, row.version, row.version, expectedProposalJson),
          })
          .where(eq(articles.slug, slug)),
        ...proposalReconciliationStatements,
      ];
      if (isBot) {
        noopBatch.push(
          db
            .insert(moderationState)
            .values({ slug, lastReviewedAt: now, lastReviewedVersion: row.version, updatedAt: now })
            .onConflictDoUpdate({
              target: moderationState.slug,
              set: { lastReviewedAt: now, lastReviewedVersion: row.version, updatedAt: now },
            }),
        );
      }
      const stale = await runGuardedArticleBatch(c, db, slug, row, noopBatch);
      if (stale) return stale;
    }
    console.log(
      JSON.stringify({
        event: "save-noop",
        slug,
        user_id: user.id,
        kind: revisionKind,
        version: row.version,
      }),
    );
    return c.json({ ok: true, noop: true, version: row.version });
  }

  const annJson = JSON.stringify(finalAnnotations);
  const annotations = finalAnnotations as unknown as Annotation[];

  // Re-render to report how many annotations actually anchored (same UX as
  // serve_review). A bot re-pin anchors against the NEW revision's HTML.
  const wp = await getWikipediaHtml(c.env.WP_HTML, slug, row.wikipediaTitle, postedRevid ?? row.revid);
  const { matched } = wrapAnnotations(absolutizeWikipediaUrls(wp.html), annotations, { wikipediaTitle: row.wikipediaTitle, revid: postedRevid ?? row.revid });
  const matchedCount = matched.filter(Boolean).length;
  if (row.schemaVersion === NATIVE_SCHEMA_VERSION && postedRevid !== null && postedRevid !== row.revid) {
    const local = articleLocalOccurrences(finalAnnotations, { wikipediaTitle: row.wikipediaTitle, revid: postedRevid });
    const reanchored = wrapAnnotations(absolutizeWikipediaUrls(wp.html), local as unknown as Annotation[], { wikipediaTitle: row.wikipediaTitle, revid: postedRevid });
    if (reanchored.matched.some(ok => !ok)) return c.json({ ok: false, error: "every active article occurrence must resolve before advancing its source revision" }, 422);
  }

  const now = Date.now();
  const newVersion = row.version + 1;
  const comment = typeof posted.comment === "string" ? posted.comment.slice(0, 500) : "";
  // Revid policy: articles.revid advances only atomically with the annotations
  // payload — a bot-posted revid re-pins in this same UPDATE, never separately.
  const newRevid = postedRevid ?? wp.revid ?? row.revid;
  const prior = (
    await db.select({ id: revisions.id }).from(revisions).where(eq(revisions.slug, slug)).orderBy(desc(revisions.id)).limit(1)
  )[0];
  const saveBatch: WriteBatch = [
    db
      .update(articles)
      .set({
        annotations: annJson,
        version: isAi
          ? guardedBotSaveVersion(slug, row.version, newVersion, expectedProposalJson)
          : sql`CASE WHEN ${articles.version} = ${row.version} THEN ${newVersion} ELSE NULL END`,
        updatedAt: now,
        revid: newRevid,
        ...statusCounts(finalAnnotations),
      })
      .where(eq(articles.slug, slug)),
    db.insert(revisions).values({
      slug,
      userId: user.id,
      annotations: annJson,
      sourceRevid: newRevid,
      schemaVersion: row.schemaVersion,
      comment: comment || null,
      kind: revisionKind,
      meta: metaJson,
      parentId: prior?.id ?? null,
      createdAt: now,
    }),
    // D-C3: per-annotation change log, diffed by id against the pre-save state.
    // actor_type comes from the auth seam, never from client-claimed provenance.
    ...eventInsertStatements(
      db,
      eventRowsFromChanges(diffAnnotations(stored, finalAnnotations), {
        revisionId: newRevisionId(slug),
        slug,
        // 'pipeline' is the schema's only AI actor label (0005 CHECK); agent
        // events are told apart by user_id and their revision's kind.
        actorType: isAi ? "pipeline" : "human",
        userId: user.id,
        now,
      }),
    ),
    ...proposalReconciliationStatements,
  ];
  if (isBot) {
    // Bookkeep the review in moderation_state (feeds /api/work priority).
    // wp_drifted resets only when this write re-pinned revid to latest_revid
    // (or no upstream revid is known); otherwise an existing drift flag stands.
    const stillDrifted = row.latestRevid !== null && (newRevid === null || newRevid < row.latestRevid);
    saveBatch.push(
      db
        .insert(moderationState)
        .values({
          slug,
          lastReviewedAt: now,
          lastReviewedVersion: newVersion,
          wpDrifted: stillDrifted,
          updatedAt: now,
        })
        .onConflictDoUpdate({
          target: moderationState.slug,
          set: {
            lastReviewedAt: now,
            lastReviewedVersion: newVersion,
            updatedAt: now,
            ...(stillDrifted ? {} : { wpDrifted: false }),
          },
        }),
    );
  }
  const stale = await runGuardedArticleBatch(c, db, slug, row, saveBatch);
  if (stale) return stale;
  // A successful re-pin supersedes the old revision's cached Wikipedia HTML.
  // Delete only after the complete mutation batch commits.
  if (postedRevid !== null && row.revid !== null && postedRevid !== row.revid) {
    void c.env.WP_HTML.delete(`wp:${slug}:${row.revid}`).catch(() => {});
  }
  console.log(
    JSON.stringify({
      event: "save",
      slug,
      user_id: user.id,
      kind: revisionKind,
      version: newVersion,
      matched: matchedCount,
      total: annotations.length,
      bytes: annJson.length,
      t: now,
    }),
  );

  return c.json({ ok: true, matched: `${matchedCount}/${annotations.length}`, version: newVersion });
});

// ---- revert to a prior revision (patroller/admin only) ----
app.post("/api/article/:slug/revert/:revid", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  const user = await requireRole(c, ["patroller", "admin"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const { success: allowed } = await c.env.EDIT_LIMITER.limit({ key: `edit:${user.id}` });
  if (!allowed) return c.json({ ok: false, error: "rate limited — slow down" }, 429);
  const slug = c.req.param("slug");
  const revid = parseInt(c.req.param("revid"), 10);
  if (Number.isNaN(revid)) return c.json({ ok: false, error: "bad revision id" }, 400);
  const db = drizzle(c.env.DB);
  const rev = (
    await db.select().from(revisions).where(and(eq(revisions.id, revid), eq(revisions.slug, slug))).limit(1)
  )[0];
  if (!rev) return c.json({ ok: false, error: "unknown revision" }, 404);
  const row = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  if (!row) return c.json({ ok: false, error: "unknown slug" }, 404);

  // The snapshot is already-validated data, but validate defensively (cheap) so
  // a malformed historical row can't be re-promoted to current.
  let revAnnotations: unknown;
  try {
    revAnnotations = JSON.parse(rev.annotations);
  } catch {
    return c.json({ ok: false, error: "corrupt revision" }, 400);
  }
  if (!Array.isArray(revAnnotations)) return c.json({ ok: false, error: "corrupt revision" }, 400);
  // Old history keeps a NULL source pin and legacy items by design; a native
  // article restores only snapshots that know their source revision.
  if (row.schemaVersion === NATIVE_SCHEMA_VERSION && (rev.sourceRevid === null || (revAnnotations as AnnRecord[]).some(a => !isNativeItem(a)))) {
    return c.json({ ok: false, error: "historical snapshot predates native storage" }, 409);
  }
  if (row.schemaVersion !== NATIVE_SCHEMA_VERSION &&
      (rev.schemaVersion === NATIVE_SCHEMA_VERSION || (revAnnotations as AnnRecord[]).some(isNativeItem))) {
    return c.json({ ok: false, error: "explicit native migration required" }, 409);
  }
  const restoreRevid = rev.sourceRevid ?? row.revid;
  const restoreSchemaVersion = row.schemaVersion;
  const restoreJson = JSON.stringify(revAnnotations);
  const revValidationErr = validateAnnotations(c, revAnnotations as unknown[], restoreJson, { wikipediaTitle: row.wikipediaTitle, revid: restoreRevid });
  if (revValidationErr) return revValidationErr;

  const now = Date.now();
  const newVersion = row.version + 1;
  const prior = (
    await db.select({ id: revisions.id }).from(revisions).where(eq(revisions.slug, slug)).orderBy(desc(revisions.id)).limit(1)
  )[0];
  const revertBatch: WriteBatch = [
    db
      .update(articles)
      .set({
        annotations: restoreJson,
        revid: restoreRevid,
        schemaVersion: restoreSchemaVersion,
        version: sql`CASE WHEN ${articles.version} = ${row.version} THEN ${newVersion} ELSE NULL END`,
        updatedAt: now,
        ...statusCounts(revAnnotations as AnnRecord[]),
      })
      .where(eq(articles.slug, slug)),
    db.insert(revisions).values({
      slug,
      userId: user.id,
      annotations: restoreJson,
      sourceRevid: restoreRevid,
      schemaVersion: restoreSchemaVersion,
      comment: `revert to #${revid}`,
      kind: "revert",
      parentId: prior?.id ?? null,
      createdAt: now,
    }),
    // D-C3: one 'revert_restore' per annotation that CHANGED vs the pre-revert
    // state (whatever the underlying change kind), field detail riding along.
    // Snapshot entries without ids (pre-backfill history) are skipped by the
    // differ — they can't key an event row.
    ...eventInsertStatements(
      db,
      eventRowsFromChanges(diffAnnotations(JSON.parse(row.annotations) as AnnRecord[], revAnnotations as AnnRecord[]), {
        revisionId: newRevisionId(slug),
        slug,
        actorType: "human",
        userId: user.id,
        now,
        eventTypeOverride: "revert_restore",
      }),
    ),
  ];
  const stale = await runGuardedArticleBatch(c, db, slug, row, revertBatch);
  if (stale) return stale;
  console.log(
    JSON.stringify({
      event: "revert",
      slug,
      user_id: user.id,
      from_revid: revid,
      new_version: newVersion,
      t: now,
    }),
  );
  return c.json({ ok: true, version: newVersion });
});

// ---- run-level revert: undo a whole AI-moderation batch (admin OR bot) ------
// POST /api/admin/revert-run/:runId — insurance against a bad pipeline batch.
// A pipeline run stamps every revision it writes with meta.run_id = <runId>
// (and a comment like `ai-moderate:review:<runId>` / `wp-update:stage0:<runId>`,
// the LIKE fallback for rows whose meta is null). This finds every article the
// run touched and rolls each back to the state JUST BEFORE the run first
// touched it — reusing the exact save/revert mechanics (CAS-guarded UPDATE,
// kind='revert' revision, revert_restore events, recomputed counts, one batch
// per slug).
//
// SAFETY + IDEMPOTENCE SEMANTICS (load-bearing — read before changing):
//   * HUMAN-PRESERVATION: if a human revision (kind 'edit'/'revert') landed
//     AFTER the run's last touch of a slug, that slug is SKIPPED
//     ('human-edited-since'). We never clobber human work to undo a bot batch;
//     the human can revert the offending revision themselves. An agent's
//     revision (kind 'agent') blocks the same way: it is not the run's work.
//     Seed/pipeline revisions after the run do NOT block (they aren't human work).
//   * ALREADY-REVERTED (the re-run guard): if this endpoint has already
//     reverted a slug for THIS run, its latest revision is our own marker
//     (kind='revert', comment `revert-run:<runId>`). A second call detects that
//     marker as the latest revision and skips the slug ('already-reverted') —
//     it does NOT re-revert. A no-op (the article is already byte-identical to
//     its pre-run state, e.g. the run changed nothing for this slug, or a human
//     already restored it) is likewise reported 'already-reverted' and writes
//     nothing. NB: the run's own revisions stay in history on a second call —
//     we key idempotence off "is the slug already at its pre-run state / behind
//     our marker", not off deleting the run's rows.
//   * CONFLICT: each slug reverts independently under its own CAS. A concurrent
//     write that bumps the version between our read and UPDATE leaves the slug
//     'conflict' (no error) — the rest of the batch still reverts.
//   * PRE-RUN STATE: restore the annotations of the revision immediately before
//     the run FIRST touched the slug (the earliest run revision's parent_id if
//     set, else the highest-id revision below it). If the run CREATED the
//     article (no prior revision), the pre-run state is the empty array.
//   * Unknown / no-touch runId → 200 {reverted:[], skipped:[]} (idempotent, not
//     404): "revert this run" is a safe no-op when there's nothing to undo.
app.post("/api/admin/revert-run/:runId", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  // Admin session OR the pipeline bot (the insurance is run by either an
  // operator from the site or the runner/ops tooling holding the bearer).
  const user = await requireRole(c, ["admin", "bot"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const { success: allowed } = await c.env.EDIT_LIMITER.limit({ key: `edit:${user.id}` });
  if (!allowed) return c.json({ ok: false, error: "rate limited — slow down" }, 429);
  const runId = c.req.param("runId");
  if (typeof runId !== "string" || runId.length === 0 || runId.length > MAX_FIELD_LEN) {
    return c.json({ ok: false, error: "bad run id" }, 400);
  }
  const revertComment = `revert-run:${runId}`;

  const db = drizzle(c.env.DB);
  // Every revision the run stamped, keyed by run_id in meta (the LIKE fallback
  // catches pipeline rows whose meta is null — comment ends in `:<runId>`; a
  // session or agent writes its own comment, so it may not claim a run that
  // way). Drizzle's sql template parameterizes runId, so it's injection-safe.
  const runRevs = await db
    .select({ id: revisions.id, slug: revisions.slug })
    .from(revisions)
    .where(
      sql`json_extract(${revisions.meta}, '$.run_id') = ${runId} OR (${revisions.meta} IS NULL AND ${revisions.kind} = 'pipeline' AND ${revisions.comment} LIKE ${"%:" + runId})`,
    );

  // Group the run's revisions by slug; track the earliest and latest run
  // revision id per slug (earliest = where to revert TO the state before;
  // latest = the watermark for the human-edited-since check).
  const bySlug = new Map<string, { earliest: number; latest: number }>();
  for (const r of runRevs) {
    const cur = bySlug.get(r.slug);
    if (!cur) bySlug.set(r.slug, { earliest: r.id, latest: r.id });
    else {
      if (r.id < cur.earliest) cur.earliest = r.id;
      if (r.id > cur.latest) cur.latest = r.id;
    }
  }

  const reverted: string[] = [];
  const skipped: Array<{ slug: string; reason: string }> = [];

  for (const [slug, { earliest, latest }] of bySlug) {
    // All revisions for the slug (id-ordered): the pre-run snapshot, the
    // human-edited-since watermark, and the already-reverted marker all read
    // off this one list.
    const revs = await db
      .select({
        id: revisions.id,
        kind: revisions.kind,
        comment: revisions.comment,
        parentId: revisions.parentId,
        annotations: revisions.annotations,
        sourceRevid: revisions.sourceRevid,
        schemaVersion: revisions.schemaVersion,
      })
      .from(revisions)
      .where(eq(revisions.slug, slug))
      .orderBy(revisions.id);
    const runIds = new Set(runRevs.filter((r) => r.slug === slug).map((r) => r.id));

    // ALREADY-REVERTED: our own marker is the slug's latest revision → this run
    // was already reverted here; do not re-revert.
    const top = revs[revs.length - 1];
    if (top && top.kind === "revert" && top.comment === revertComment) {
      skipped.push({ slug, reason: "already-reverted" });
      continue;
    }

    // HUMAN-PRESERVATION: a human edit/revert landed after the run's last touch.
    const humanAfter = revs.some(
      (r) => r.id > latest && !runIds.has(r.id) && (r.kind === "edit" || r.kind === "agent" || r.kind === "revert" || r.kind === "proposal-approved" || r.kind.startsWith("native-migration")),
    );
    if (humanAfter) {
      skipped.push({ slug, reason: "human-edited-since" });
      continue;
    }

    // PRE-RUN STATE: the revision immediately before the run's earliest touch —
    // parent_id if it points at a real revision, else the highest id below the
    // earliest run revision. No prior revision (run created the article) → [].
    const earliestRev = revs.find((r) => r.id === earliest);
    let preRev: { annotations: string; sourceRevid: number | null; schemaVersion: number | null } | undefined;
    if (earliestRev?.parentId != null) {
      preRev = revs.find((r) => r.id === earliestRev.parentId);
    }
    if (!preRev) {
      const below = revs.filter((r) => r.id < earliest);
      preRev = below.length > 0 ? below[below.length - 1] : undefined;
    }
    const preAnnotations: AnnRecord[] = preRev ? (JSON.parse(preRev.annotations) as AnnRecord[]) : [];

    // Current article state (for CAS + the by-id event diff).
    const row = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
    if (!row) {
      // The run touched a revision for a slug with no article row — nothing to
      // restore (shouldn't happen; revisions outlive deletes only via a path we
      // don't ship). Treat as a conflict-class skip rather than erroring.
      skipped.push({ slug, reason: "conflict" });
      continue;
    }
    const current = JSON.parse(row.annotations) as AnnRecord[];
    if (row.schemaVersion === NATIVE_SCHEMA_VERSION && preRev && (preRev.sourceRevid === null || preAnnotations.some(a => !isNativeItem(a)))) {
      skipped.push({ slug, reason: "unknown-source-revision" }); continue;
    }
    if (row.schemaVersion !== NATIVE_SCHEMA_VERSION && preRev &&
        (preRev.schemaVersion === NATIVE_SCHEMA_VERSION || preAnnotations.some(isNativeItem))) {
      skipped.push({ slug, reason: "native-migration-required" }); continue;
    }
    const restoreRevid = preRev?.sourceRevid ?? row.revid;
    const restoreSchemaVersion = row.schemaVersion;
    const preAnnJson = JSON.stringify(preAnnotations);
    if (validateAnnotations(c, preAnnotations, preAnnJson, { wikipediaTitle: row.wikipediaTitle, revid: restoreRevid })) {
      skipped.push({ slug, reason: "invalid-historical-snapshot" }); continue;
    }

    // No-op: already byte-identical to the pre-run state (run changed nothing
    // here, or a human already restored it). Report 'already-reverted', write
    // nothing — keeps the revert log clean and the operation idempotent.
    if (deepEqual(current, preAnnotations) && row.revid === restoreRevid && row.schemaVersion === restoreSchemaVersion) {
      skipped.push({ slug, reason: "already-reverted" });
      continue;
    }

    const now = Date.now();
    const newVersion = row.version + 1;
    const prior = (
      await db
        .select({ id: revisions.id })
        .from(revisions)
        .where(eq(revisions.slug, slug))
        .orderBy(desc(revisions.id))
        .limit(1)
    )[0];
    const revertBatch: WriteBatch = [
      db
        .update(articles)
        .set({
          annotations: preAnnJson,
          revid: restoreRevid,
          schemaVersion: restoreSchemaVersion,
          version: sql`CASE WHEN ${articles.version} = ${row.version} THEN ${newVersion} ELSE NULL END`,
          updatedAt: now,
          ...statusCounts(preAnnotations),
        })
        .where(eq(articles.slug, slug)),
      db.insert(revisions).values({
        slug,
        userId: user.id,
        annotations: preAnnJson,
        sourceRevid: restoreRevid,
        schemaVersion: restoreSchemaVersion,
        comment: revertComment,
        kind: "revert",
        meta: JSON.stringify({ reverted_run: runId }),
        parentId: prior?.id ?? null,
        createdAt: now,
      }),
      ...eventInsertStatements(
        db,
        eventRowsFromChanges(diffAnnotations(current, preAnnotations), {
          revisionId: newRevisionId(slug),
          slug,
          actorType: user.role === "bot" ? "pipeline" : "human",
          userId: user.id,
          now,
          eventTypeOverride: "revert_restore",
        }),
      ),
    ];
    try {
      await db.batch(revertBatch);
    } catch (error) {
      if (!isArticleVersionStaleError(error)) throw error;
      skipped.push({ slug, reason: "conflict" });
      continue;
    }
    reverted.push(slug);
  }

  console.log(
    JSON.stringify({
      event: "revert-run",
      run_id: runId,
      user_id: user.id,
      reverted: reverted.length,
      skipped: skipped.length,
      t: Date.now(),
    }),
  );
  return c.json({ ok: true, run_id: runId, reverted, skipped });
});

// ---- anonymous flag pipeline (D-C4) ----
const FLAG_REASON_SET = new Set<string>(FLAG_REASONS);

// Report a problem — NO auth required (the whole point: a reader on mobile can
// flag a wrong decl in two taps). Abuse posture: same-origin check, a
// dedicated per-IP rate limit, and a silent per-target open-flag cap.
app.post("/api/flag/:slug", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  const ip = limiterIp(c.req.header("CF-Connecting-IP")) ?? "";
  const { success: allowed } = await c.env.FLAG_LIMITER.limit({ key: `flag:${ip}` });
  if (!allowed) return c.json({ ok: false, error: "rate limited — slow down" }, 429);
  const slug = c.req.param("slug");

  let posted: { annotation_id?: unknown; reason?: unknown; comment?: unknown };
  const body = await readJsonCapped(c, MAX_JSON_BODY_BYTES.flag);
  if (!body.ok) return body.response;
  posted = body.value as typeof posted;
  if (typeof posted.reason !== "string" || !FLAG_REASON_SET.has(posted.reason)) {
    return c.json({ ok: false, error: "bad reason" }, 400);
  }
  let annotationId: string | null = null;
  if (posted.annotation_id !== undefined && posted.annotation_id !== null) {
    if (typeof posted.annotation_id !== "string" || !ANNOTATION_ID_RE.test(posted.annotation_id)) {
      return c.json({ ok: false, error: "bad annotation_id" }, 400);
    }
    annotationId = posted.annotation_id;
  }
  let comment: string | null = null;
  if (posted.comment !== undefined && posted.comment !== null) {
    if (typeof posted.comment !== "string" || posted.comment.length > MAX_FLAG_COMMENT_LEN) {
      return c.json({ ok: false, error: "bad comment" }, 400);
    }
    comment = posted.comment;
  }

  const db = drizzle(c.env.DB);
  const art = (
    await db.select({ slug: articles.slug }).from(articles).where(eq(articles.slug, slug)).limit(1)
  )[0];
  if (!art) return c.json({ ok: false, error: "unknown slug" }, 404);

  // Anti-spam cap: ≥5 open flags on the same target (slug + annotation-or-
  // article) → pretend success without inserting. Silent by design — a
  // flooder learns nothing, a genuine fifth reporter loses nothing (the
  // target is already maximally prioritized in /api/work).
  const openSame = await db
    .select({ id: flags.id })
    .from(flags)
    .where(
      and(
        eq(flags.slug, slug),
        eq(flags.status, "open"),
        annotationId === null ? isNull(flags.annotationId) : eq(flags.annotationId, annotationId),
      ),
    )
    .limit(5);
  if (openSame.length >= 5) return c.json({ ok: true });

  const user = await getUser(c);
  const now = Date.now();
  await db.insert(flags).values({
    slug,
    annotationId,
    reason: posted.reason,
    comment,
    userId: user?.id ?? null,
    // Never store anything derived from the IP: nothing reads it, and an
    // unsalted IPv4 hash is reversible. FLAG_LIMITER and the per-target cap
    // are the abuse defenses. Migration 0013 scrubbed the legacy values.
    ipHash: null,
    createdAt: now,
  });
  // flag_count feeds the /api/work priority ladder (flagged sorts first).
  await db
    .insert(moderationState)
    .values({ slug, flagCount: 1, updatedAt: now })
    .onConflictDoUpdate({
      target: moderationState.slug,
      set: { flagCount: sql`${moderationState.flagCount} + 1`, updatedAt: now },
    });
  console.log(
    JSON.stringify({
      event: "flag",
      slug,
      annotation_id: annotationId,
      reason: posted.reason,
      user_id: user?.id ?? null,
      t: now,
    }),
  );
  return c.json({ ok: true });
});

// Resolve a flag (patroller/admin). Only an OPEN flag resolves — a repeat
// resolve 404s instead of double-decrementing flag_count.
app.post("/api/flag/:id/resolve", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  const user = await requireRole(c, ["patroller", "admin"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const id = parseInt(c.req.param("id"), 10);
  if (Number.isNaN(id)) return c.json({ ok: false, error: "bad flag id" }, 400);
  let posted: { resolution?: unknown };
  const body = await readJsonCapped(c, MAX_JSON_BODY_BYTES.flagResolve);
  if (!body.ok) return body.response;
  posted = body.value as typeof posted;
  if (posted.resolution !== "fixed" && posted.resolution !== "dismissed") {
    return c.json({ ok: false, error: "bad resolution" }, 400);
  }
  const db = drizzle(c.env.DB);
  const flag = (await db.select().from(flags).where(eq(flags.id, id)).limit(1))[0];
  if (!flag || flag.status !== "open") return c.json({ ok: false, error: "unknown flag" }, 404);
  const now = Date.now();
  // Guard on status='open' (CAS) so two concurrent resolves can't both
  // decrement flag_count.
  const updated = await db
    .update(flags)
    .set({ status: posted.resolution, resolvedBy: user.id, resolvedAt: now })
    .where(and(eq(flags.id, id), eq(flags.status, "open")));
  if (updated.meta.changes === 0) return c.json({ ok: false, error: "unknown flag" }, 404);
  await db
    .update(moderationState)
    .set({ flagCount: sql`MAX(${moderationState.flagCount} - 1, 0)`, updatedAt: now })
    .where(eq(moderationState.slug, flag.slug));
  console.log(
    JSON.stringify({
      event: "flag-resolve",
      flag_id: id,
      slug: flag.slug,
      resolution: posted.resolution,
      user_id: user.id,
      t: now,
    }),
  );
  return c.json({ ok: true });
});

// Machine-readable flag list (patroller/admin) — the /flags page's data,
// for scripts and the moderation pipeline.
app.get("/api/flags", async (c) => {
  const user = await requireRole(c, ["patroller", "admin"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const status = c.req.query("status") ?? "open";
  const db = drizzle(c.env.DB);
  const rows = await db
    .select({
      id: flags.id,
      slug: flags.slug,
      displayTitle: articles.displayTitle,
      annotationId: flags.annotationId,
      reason: flags.reason,
      comment: flags.comment,
      status: flags.status,
      createdAt: flags.createdAt,
    })
    .from(flags)
    .leftJoin(articles, eq(articles.slug, flags.slug))
    .where(eq(flags.status, status))
    .orderBy(desc(flags.createdAt), desc(flags.id))
    .limit(200);
  return c.json({
    flags: rows.map((r) => ({
      id: r.id,
      slug: r.slug,
      display_title: r.displayTitle ?? r.slug,
      annotation_id: r.annotationId,
      reason: r.reason,
      comment: r.comment,
      status: r.status,
      created_at: r.createdAt,
    })),
  });
});

// ---- work queue for the moderation pipeline (bot role only) ----
// One ORDER BY implements the binding priority policy: flagged > drifted >
// human-edited-since-review > oldest-reviewed (NULL last_reviewed_at = never
// reviewed sorts first within that tier). mode=wp-update narrows to articles
// whose pinned revid trails upstream.
//
// F2: the flagged tier is RECENCY-AWARE — an article counts as flagged only
// while it has an open flag created AFTER its last review, so a bot review
// releases it from the tier even though the flag row stays open for human
// patrol (no flagged-livelock). moderation_state.flag_count keeps counting
// ALL open flags as the patrol-pressure metric; only the queue tier uses the
// recency predicate.
//
// F4/F11: articles parked by the update flow (state 'moved'/'deleted'/
// 'needs_human') are excluded from BOTH modes — they need a human (or the
// drift cron observing the page back to normal) before re-entering, and
// re-probing 'needs_human' rows would wedge stage-0 on the same articles.
app.get("/api/work", async (c) => {
  const user = await requireRole(c, ["bot"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const mode = c.req.query("mode") ?? "review";
  if (mode !== "review" && mode !== "wp-update") {
    return c.json({ ok: false, error: "unknown mode" }, 400);
  }
  const limitRaw = parseInt(c.req.query("limit") ?? "50", 10);
  // wp-update is zero-token stage-0 and a failed re-pin writes nothing, so a
  // 100-row page lets the same failures hold its head every night; serve the
  // whole drifted set instead (the corpus is under 1000). Review stays at 100.
  // If the drifted set nears 1000, wp-update needs real rotation instead.
  const cap = mode === "wp-update" ? 1000 : 100;
  const limit = Math.min(Math.max(Number.isNaN(limitRaw) ? 50 : limitRaw, 1), cap);

  const db = drizzle(c.env.DB);
  const humanEdited = sql<number>`CASE WHEN ${moderationState.lastReviewedVersion} IS NOT NULL AND ${articles.version} > ${moderationState.lastReviewedVersion} THEN 1 ELSE 0 END`;
  // F2: open flags newer than the last review (never reviewed → every open
  // flag counts). COUNT (not EXISTS) so heavier-flagged articles still sort
  // first within the tier.
  const recentOpenFlags = sql<number>`(SELECT COUNT(*) FROM ${flags} WHERE ${flags.slug} = ${articles.slug} AND ${flags.status} = 'open' AND ${flags.createdAt} > COALESCE(${moderationState.lastReviewedAt}, 0))`;
  // F4/F11: LEFT JOIN → no moderation row reads as state NULL (not parked).
  const notParked = sql`(${moderationState.state} IS NULL OR ${moderationState.state} NOT IN ('moved','deleted','needs_human'))`;
  const where =
    mode === "wp-update"
      ? sql`${notParked} AND (COALESCE(${moderationState.wpDrifted}, 0) = 1 OR (${articles.latestRevid} IS NOT NULL AND ${articles.latestRevid} > ${articles.revid}))`
      : notParked;
  const rows = await db
    .select({
      slug: articles.slug,
      version: articles.version,
      revid: articles.revid,
      latestRevid: articles.latestRevid,
      lastReviewedAt: moderationState.lastReviewedAt,
      lastReviewedVersion: moderationState.lastReviewedVersion,
      recentOpenFlags: recentOpenFlags.as("recent_open_flags"),
      wpDrifted: moderationState.wpDrifted,
    })
    .from(articles)
    .leftJoin(moderationState, eq(moderationState.slug, articles.slug))
    .where(where)
    .orderBy(
      sql`${recentOpenFlags} DESC`,
      sql`COALESCE(${moderationState.wpDrifted}, 0) DESC`,
      sql`${humanEdited} DESC`,
      // NULLS FIRST is deliberate (F13) and diverges from the roadmap's
      // original 'oldest-reviewed > new' wording: every article already has
      // one pipeline annotation pass, so first-moderation coverage of
      // never-reviewed articles beats re-reviewing old ones. (Roadmap text
      // update is on the lead.)
      sql`${moderationState.lastReviewedAt} ASC NULLS FIRST`,
      // Ties (e.g. every never-reviewed article) come back in a stable order.
      articles.slug,
    )
    .limit(limit);

  // `reason` names the rule that selected the row, aligned with the ORDER BY
  // tiers (and, in wp-update mode, with the filter — where latest_revid >
  // revid counts as drift even without the wp_drifted flag).
  const jobs = rows.map((r) => {
    let reason: string;
    if ((r.recentOpenFlags ?? 0) > 0) reason = "flagged";
    else if (
      r.wpDrifted ||
      (mode === "wp-update" && r.latestRevid !== null && r.revid !== null && r.latestRevid > r.revid)
    )
      reason = "drifted";
    else if (r.lastReviewedVersion !== null && r.version > r.lastReviewedVersion) reason = "human-edited";
    else if (r.lastReviewedAt === null) reason = "never-reviewed";
    else reason = "stale-review";
    return {
      slug: r.slug,
      version: r.version,
      revid: r.revid,
      latest_revid: r.latestRevid,
      last_reviewed_at: r.lastReviewedAt,
      last_reviewed_version: r.lastReviewedVersion,
      reason,
    };
  });
  return c.json({ jobs });
});

// ---- pipeline-run registry (P2a; cross-agent contract RUNS-API) -------------
// GET /api/runs (public read, below) serves the stored reports.
// POST /api/runs — bot bearer only. The runner reports each invocation once,
// after it finishes; retries are idempotent on run_id (duplicate → 200
// {ok:true, duplicate:true}, first-report row wins and is never overwritten).
const RUN_ID_RE = /^[0-9a-f]{8}$/;
const RUN_KINDS = new Set(["review", "wp-update", "new", "all"]);

// Newest first by server receipt time: started_at/finished_at are
// runner-reported and unbounded, so one bad timestamp must not pin the top row.
// Counts only; notes stay in D1, read with wrangler or on the host.
async function recentRunRows(db: DrizzleDB, kind: string | null, limit: number) {
  return db
    .select({
      runId: pipelineRuns.runId,
      kind: pipelineRuns.kind,
      startedAt: pipelineRuns.startedAt,
      finishedAt: pipelineRuns.finishedAt,
      articles: pipelineRuns.articlesProcessed,
      errors: pipelineRuns.errors,
      tokens: pipelineRuns.tokens,
      cost: pipelineRuns.costUsdEquiv,
      model: pipelineRuns.model,
      promptSha: pipelineRuns.promptSha,
    })
    .from(pipelineRuns)
    .where(kind === null ? undefined : eq(pipelineRuns.kind, kind))
    .orderBy(desc(pipelineRuns.createdAt), desc(pipelineRuns.runId))
    .limit(limit);
}

// GET /api/runs — public, read-only per-run reports (newest first), so the
// session-start status check can read run error counts without a bearer token.
// ?kind filters on the run's own kind (one of RUN_KINDS; 'all' is the kind a
// combined `moderate.py all` run records, not a wildcard; the nightly posts
// separate wp-update and review rows); omit it for every kind. ?limit 1..50,
// default 10. Unknown kind or a bad limit → 400 (no clamping).
app.get("/api/runs", async (c) => {
  const kindRaw = c.req.query("kind");
  if (kindRaw !== undefined && !RUN_KINDS.has(kindRaw)) return c.json({ ok: false, error: "bad kind" }, 400);
  const limitRaw = c.req.query("limit") ?? "10";
  if (!/^[0-9]{1,2}$/.test(limitRaw) || Number(limitRaw) < 1 || Number(limitRaw) > 50) {
    return c.json({ ok: false, error: "bad limit" }, 400);
  }
  const rows = await recentRunRows(drizzle(c.env.DB), kindRaw ?? null, Number(limitRaw));
  return c.json(
    {
      runs: rows.map((r) => ({
        run_id: r.runId,
        kind: r.kind,
        started_at: r.startedAt,
        finished_at: r.finishedAt,
        articles_processed: r.articles,
        errors: r.errors,
        tokens: r.tokens,
        cost_usd_equiv: r.cost,
        model: r.model,
        prompt_sha: r.promptSha,
      })),
    },
    200,
    { "Cache-Control": "public, max-age=300" },
  );
});

app.post("/api/runs", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  const user = await requireRole(c, ["bot"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  let posted: Record<string, unknown>;
  const body = await readJsonCapped(c, MAX_JSON_BODY_BYTES.runs);
  if (!body.ok) return body.response;
  posted = body.value as typeof posted;
  if (typeof posted.run_id !== "string" || !RUN_ID_RE.test(posted.run_id)) {
    return c.json({ ok: false, error: "bad run_id" }, 400);
  }
  if (typeof posted.kind !== "string" || !RUN_KINDS.has(posted.kind)) {
    return c.json({ ok: false, error: "bad kind" }, 400);
  }
  // Optional identifier-sized strings.
  for (const f of ["model", "prompt_sha"] as const) {
    const v = posted[f];
    if (v !== undefined && v !== null && (typeof v !== "string" || v.length === 0 || v.length > MAX_FIELD_LEN)) {
      return c.json({ ok: false, error: `bad ${f}` }, 400);
    }
  }
  // Required non-negative integers (ms timestamps + counters).
  for (const f of ["started_at", "finished_at", "articles_processed", "errors", "tokens"] as const) {
    const v = posted[f];
    if (typeof v !== "number" || !Number.isInteger(v) || v < 0) {
      return c.json({ ok: false, error: `bad ${f}` }, 400);
    }
  }
  let cost: number | null = null;
  if (posted.cost_usd_equiv !== undefined && posted.cost_usd_equiv !== null) {
    if (
      typeof posted.cost_usd_equiv !== "number" ||
      !Number.isFinite(posted.cost_usd_equiv) ||
      posted.cost_usd_equiv < 0
    ) {
      return c.json({ ok: false, error: "bad cost_usd_equiv" }, 400);
    }
    cost = posted.cost_usd_equiv;
  }
  // notes is free text — size-capped like every other free-text field.
  let notes: string | null = null;
  if (posted.notes !== undefined && posted.notes !== null) {
    if (typeof posted.notes !== "string") return c.json({ ok: false, error: "bad notes" }, 400);
    if (posted.notes.length > MAX_TEXT_LEN) return c.json({ ok: false, error: "notes too long" }, 413);
    notes = posted.notes;
  }
  const now = Date.now();
  const db = drizzle(c.env.DB);
  // Idempotency without a pre-select race: INSERT OR IGNORE on the run_id PK;
  // 0 rows changed = this run was already reported.
  const inserted = await db
    .insert(pipelineRuns)
    .values({
      runId: posted.run_id,
      kind: posted.kind,
      model: typeof posted.model === "string" ? posted.model : null,
      promptSha: typeof posted.prompt_sha === "string" ? posted.prompt_sha : null,
      startedAt: posted.started_at as number,
      finishedAt: posted.finished_at as number,
      articlesProcessed: posted.articles_processed as number,
      errors: posted.errors as number,
      tokens: posted.tokens as number,
      costUsdEquiv: cost,
      notes,
      createdAt: now,
    })
    .onConflictDoNothing({ target: pipelineRuns.runId });
  if (inserted.meta.changes === 0) return c.json({ ok: true, duplicate: true });
  console.log(
    JSON.stringify({
      event: "run-report",
      run_id: posted.run_id,
      kind: posted.kind,
      articles: posted.articles_processed,
      errors: posted.errors,
      tokens: posted.tokens,
      t: now,
    }),
  );
  return c.json({ ok: true });
});

// ---- research export (P2a): pseudonymized annotation_events JSONL ----------
// GET /api/research/export.jsonl — bot bearer OR admin session. Streams one
// JSON object per annotation_events row (id-ascending, joined to its
// revision), paged through D1 so the response never materializes in memory.
// Privacy contract: NO emails, IPs, names, or free-text comments — the only
// user-linked field is `pseudonym`, sha256(user_id + salt) truncated to 12 hex.
// The salt is researchExportSalt(): the dedicated RESEARCH_EXPORT_SALT secret
// when set, else PIPELINE_TOKEN, so pseudonyms stay stable until the
// maintainer sets the new secret (docs/SECRETS.md). Pseudonyms are stable
// across exports while the salt is stable; changing it rotates them, which is
// acceptable — it unlinks, never re-identifies. Pipeline events carry
// pseudonym null.
app.get("/api/research/export.jsonl", async (c) => {
  const user = await requireRole(c, ["bot", "admin"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const db = drizzle(c.env.DB);
  const salt = researchExportSalt(c.env);
  const pseudoCache = new Map<string, string>();
  const pseudonymFor = async (userId: string): Promise<string> => {
    let p = pseudoCache.get(userId);
    if (p === undefined) {
      p = (await sha256Hex(userId + salt)).slice(0, 12);
      pseudoCache.set(userId, p);
    }
    return p;
  };

  const PAGE = 500;
  let cursor = 0;
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    pull: async (controller) => {
      const rows = await db
        .select({
          id: annotationEvents.id,
          slug: annotationEvents.slug,
          annotationId: annotationEvents.annotationId,
          eventType: annotationEvents.eventType,
          actorType: annotationEvents.actorType,
          userId: annotationEvents.userId,
          fieldChanges: annotationEvents.fieldChanges,
          revisionId: annotationEvents.revisionId,
          createdAt: annotationEvents.createdAt,
          revisionKind: revisions.kind,
          revisionMeta: revisions.meta,
        })
        .from(annotationEvents)
        .leftJoin(revisions, eq(revisions.id, annotationEvents.revisionId))
        .where(gt(annotationEvents.id, cursor))
        .orderBy(annotationEvents.id)
        .limit(PAGE);
      if (rows.length === 0) {
        controller.close();
        return;
      }
      cursor = rows[rows.length - 1].id;
      let out = "";
      for (const r of rows) {
        // run_id lives in revisions.meta JSON (the runner's ID3 stamp).
        let runId: string | null = null;
        if (r.revisionMeta) {
          try {
            const m = JSON.parse(r.revisionMeta) as Record<string, unknown>;
            if (typeof m.run_id === "string") runId = m.run_id;
          } catch {
            // corrupt meta → run_id null
          }
        }
        let fieldChanges: unknown = null;
        if (r.fieldChanges) {
          try {
            fieldChanges = JSON.parse(r.fieldChanges);
          } catch {
            fieldChanges = null;
          }
        }
        out +=
          JSON.stringify({
            event_id: r.id,
            slug: r.slug,
            annotation_id: r.annotationId,
            event_type: r.eventType,
            actor_type: r.actorType,
            pseudonym:
              r.actorType === "pipeline" || r.userId === null ? null : await pseudonymFor(r.userId),
            field_changes: fieldChanges,
            revision_id: r.revisionId,
            revision_kind: r.revisionKind,
            run_id: runId,
            created_at: r.createdAt,
          }) + "\n";
      }
      controller.enqueue(encoder.encode(out));
    },
  });
  return new Response(body, {
    headers: {
      "Content-Type": "application/x-ndjson; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
});

// ---- mark a human revision patrolled (P2a patrol polish) --------------------
// patroller/admin only. Only kind='edit' and kind='agent' revisions take a
// patrol mark (seed/pipeline/revert rows aren't patrol targets; 'contribution'
// joins when that flow ships). CAS-ish: the UPDATE is guarded on
// patrolled_by IS NULL, so a repeat (or a raced double-click) returns 200
// {ok:true, duplicate:true} and never overwrites the first patroller's mark.
app.post("/api/revision/:id/patrol", async (c) => {
  const originErr = checkOrigin(c);
  if (originErr) return originErr;
  const user = await requireRole(c, ["patroller", "admin"]);
  if (!user) return c.json({ ok: false, error: "forbidden" }, 403);
  const id = parseInt(c.req.param("id"), 10);
  if (Number.isNaN(id)) return c.json({ ok: false, error: "bad revision id" }, 400);
  const db = drizzle(c.env.DB);
  const rev = (
    await db
      .select({ id: revisions.id, kind: revisions.kind, patrolledBy: revisions.patrolledBy })
      .from(revisions)
      .where(eq(revisions.id, id))
      .limit(1)
  )[0];
  if (!rev) return c.json({ ok: false, error: "unknown revision" }, 404);
  if (rev.kind !== "edit" && rev.kind !== "agent") {
    return c.json({ ok: false, error: "only human and agent edits are patrolled" }, 400);
  }
  const now = Date.now();
  const updated = await db
    .update(revisions)
    .set({ patrolledBy: user.id, patrolledAt: now })
    .where(and(eq(revisions.id, id), isNull(revisions.patrolledBy)));
  if (updated.meta.changes === 0) return c.json({ ok: true, duplicate: true });
  console.log(JSON.stringify({ event: "patrol", revision_id: id, user_id: user.id, t: now }));
  return c.json({ ok: true });
});

// ---- article pages (clean + legacy .html) ----
async function serveArticle(c: Context<{ Bindings: Env }>, slug: string) {
  if (RESERVED.has(slug)) return c.notFound();
  const db = drizzle(c.env.DB);
  const row = (await db.select().from(articles).where(eq(articles.slug, slug)).limit(1))[0];
  if (!row) return c.notFound();
  const base = await renderArticleBase(c.env, row);
  const user = await getUser(c);
  const annotations = JSON.parse(row.annotations) as Annotation[];
  // P3: look up the viewer's watch state for this slug so the ★ Watch toggle
  // renders with the correct initial state (no client roundtrip on first paint).
  let isWatching = false;
  let proposals: unknown[] = [];
  if (user) {
    const w = await db
      .select({ slug: watchlist.slug })
      .from(watchlist)
      .where(and(eq(watchlist.userId, user.id), eq(watchlist.slug, slug)))
      .limit(1);
    isWatching = w.length > 0;
    // Propose-then-approve: pending AI proposals, surfaced as an inline banner
    // (per-request, never in the cached base page). Patroller/admin only —
    // deciding is a moderation act, so ordinary users see no banner at all.
    if (user.role === "patroller" || user.role === "admin") {
      const ms = (
        await db.select({ proposal: moderationState.proposal }).from(moderationState).where(eq(moderationState.slug, slug)).limit(1)
      )[0];
      proposals = parsePending(ms?.proposal);
    }
  }
  // Formalization summary box: per request, never in the cached base
  // (pages.ts injectArticlesSummary). Null when ARTICLES is unbound or the
  // title has no entry; a store failure never breaks the article page.
  const entry = await articlesSummaryFor(c.env, row.wikipediaTitle);
  const articlesPage = entry ? articlesHref(entry.pageid, entry.title) : null;
  // With editing off (decision 5(b)) the page keeps its reader and its
  // formalization box and loses the editor; the injection is per request, so
  // flipping the setting changes the page with no render-cache key bump.
  const slugEditing = await slugEditingAllowed(c.env);
  const formalizationBox = entry ? articlesSummaryBox(entry, articlesPage as string, row.revid) : null;
  // latestRevid/revid feed the per-request staleness banner (rendered by
  // injectAuthAndEditor — never baked into the cached base page).
  const page = injectSlugRobots(injectArticlesSummary(injectAuthAndEditor(base, {
    slug,
    user,
    annotations: editorItems(annotations as unknown as AnnRecord[]) as unknown as Annotation[],
    wikipediaTitle: row.wikipediaTitle,
    schemaVersion: row.schemaVersion,
    version: row.version,
    latestRevid: row.latestRevid,
    revid: row.revid,
    isWatching,
    proposals,
    ...(slugEditing ? {} : { editingOff: { articlesHref: articlesPage } }),
  }), formalizationBox), articlesPage);
  return c.html(page);
}

app.get("/:slug{.+\\.html}", (c) => serveArticle(c, c.req.param("slug").replace(/\.html$/, "")));
app.get("/:slug", (c) => serveArticle(c, c.req.param("slug")));

app.notFound(async (c) => {
  const res = await c.env.ASSETS.fetch(new Request(new URL("/404.html", c.req.url)));
  return new Response(res.body, { status: 404, headers: res.headers });
});

// Global error handler — catch-all so uncaught throws return a generic 500
// (no stack to clients) while the stack is logged for observability.
app.onError((err, c) => {
  console.log(
    JSON.stringify({
      event: "error",
      path: c.req.path,
      method: c.req.method,
      msg: String((err && err.stack) || err),
    }),
  );
  return c.json({ ok: false, error: "internal" }, 500);
});

// Module-format Worker export: HTTP via the Hono app, plus the Wikipedia
// drift-detection cron (src/drift.ts `scheduled`, wired to wrangler.jsonc's
// `triggers.crons`).
export { app }; // direct Hono handle for tests (app.request)
export default { fetch: app.fetch, scheduled };
