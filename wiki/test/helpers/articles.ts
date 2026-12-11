// The articles plane's contract fixture for Worker tests: the golden store that
// scripts/articles/build_store.py builds from scripts/articles/fixtures/recordset
// (its Python test pins that the committed store equals a fresh build), served
// through a minimal R2-shaped bucket so the real ARTICLES code path runs.

import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Env } from "../../src/env.js";

export const ARTICLES_STORE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../../scripts/articles/fixtures/store");

export const WIDGET_PAGEID = 1001;
export const GADGET_PAGEID = 1003;
export const FIXTURE_CAMPAIGN = "fixture-2026-10";
export const FIXTURE_UNIVERSE_SHA = "0e6efcaae05b9aee11c90b919b55052636ee2932901127ea571268dc3a8d6a25";

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) walk(path, out);
    else out.push(path);
  }
  return out;
}

// Store path ("articles/v1/...") → file text.
export function articlesFixtureFiles(): Map<string, string> {
  const files = new Map<string, string>();
  for (const path of walk(ARTICLES_STORE_ROOT)) {
    files.set(relative(ARTICLES_STORE_ROOT, path).split("\\").join("/"), readFileSync(path, "utf8"));
  }
  return files;
}

export interface FakeBucket {
  get(key: string): Promise<{ text(): Promise<string> } | null>;
  gets: string[];
}

export function fakeBucket(files: Map<string, string>): FakeBucket {
  const gets: string[] = [];
  return {
    gets,
    async get(key: string) {
      gets.push(key);
      const value = files.get(key);
      return value === undefined ? null : { text: async () => value };
    },
  };
}

// Binds ARTICLES on a harness env; returns the bucket so tests can count reads.
export function bindArticles(env: Env, files: Map<string, string> = articlesFixtureFiles()): FakeBucket {
  const bucket = fakeBucket(files);
  (env as unknown as { ARTICLES: FakeBucket }).ARTICLES = bucket;
  return bucket;
}

export function fixtureArticle(pageid = WIDGET_PAGEID): Record<string, any> {
  return JSON.parse(articlesFixtureFiles().get(`articles/v1/articles/${pageid}.json`)!);
}

// ---- the /2 store the community overlay needs ----------------------------------------------
//
// The committed fixture is a cf-locate-recordset/1 store: it carries neither
// passage_key nor pair_key, and the tag routes refuse it by design (a /1 set
// cannot take an overlay — docs/ARTICLES.md, "Community tags"). These helpers
// derive a /2 shape from it in the test process alone, so the Python builder's
// golden fixture is untouched: every passage gets a passage_key and every
// location the pair_key the server recomputes from it, by the producer's own
// formulas (scripts/articles/build_store.py passage_key / pair_key).

const sha256 = (s: string) => createHash("sha256").update(s, "utf8").digest("hex");

// passage_key = sha256("<pageid>\n<span_sha256>"). The fixture records no span
// hash in its view model, so the test stands one in, deterministically.
export function passageKeyFor(pageid: number, passageId: string): string {
  return sha256(`${pageid}\n${sha256(passageId)}`);
}

// pair_key = sha256("<passage_key>\n<repository>\n<declaration>"), the
// repository being the Lean end's URI — NOT the library id.
export function pairKeyFor(passageKey: string, repository: string, declaration: string): string {
  return sha256(`${passageKey}\n${repository}\n${declaration}`);
}

export const MATHLIB_REPO = "https://github.com/leanprover-community/mathlib4";

// The golden store with the /2 keys and a /2 seal. `status_rule` 2 leaves every
// location's own status unchanged (only rule 3, R-BROAD, changes one), so the
// published statuses still hold.
export function articlesPairedFiles(files: Map<string, string> = articlesFixtureFiles()): Map<string, string> {
  const out = new Map(files);
  for (const pageid of [WIDGET_PAGEID, GADGET_PAGEID]) {
    const key = `articles/v1/articles/${pageid}.json`;
    const article = JSON.parse(out.get(key)!);
    article.seal = {
      set_id: "fixture-set",
      schema: "cf-locate-recordset/2",
      status_rule: 2,
      created: "2026-10-17T12:00:00Z",
      skill_commit: "3bceabcee0724ffdf50ce65dde3ab10048c72cba",
    };
    for (const passage of article.passages) {
      passage.passage_key = passageKeyFor(pageid, passage.id);
      for (const loc of passage.locations) {
        loc.pair_key = pairKeyFor(passage.passage_key, loc.repo, loc.declaration);
      }
    }
    out.set(key, JSON.stringify(article));
  }
  return out;
}

// One passage of the /2 fixture, by page id and index in the view model.
export function pairedPassage(pageid: number, index: number): Record<string, any> {
  const files = articlesPairedFiles();
  const article = JSON.parse(files.get(`articles/v1/articles/${pageid}.json`)!);
  return article.passages[index];
}

// ---- the passage a community coverage bundle is made on (issue #173) -----------------------
//
// The /2 fixture with the Gadget's covered theorem (page 1003, passage 1) stripped of its
// SEALED claim: two proved hasPart locations and nothing saying they together state the
// passage, which is exactly the shape the issue is about — the published status says
// formalized because of the claim, and without one the parts alone leave it partial. A
// community bundle over those two parts must put it back, so the fixture's status is set to
// what the parts alone give. Derived in the test process; the committed store is untouched.
export const COVERED_PAGEID = GADGET_PAGEID;
export const COVERED_INDEX = 1;

export function articlesBundleFiles(files: Map<string, string> = articlesPairedFiles()): Map<string, string> {
  const out = new Map(files);
  const key = `articles/v1/articles/${COVERED_PAGEID}.json`;
  const article = JSON.parse(out.get(key)!);
  const passage = article.passages[COVERED_INDEX];
  delete passage.coverage;
  passage.status = "partial";
  passage.basis = null;
  // The article's own counts say the same thing, as a built store's would.
  article.summary.by_status.formalized -= 1;
  article.summary.by_status.partial += 1;
  out.set(key, JSON.stringify(article));
  return out;
}

// That passage, as the bundle fixture's store serves it.
export function bundlePassage(): Record<string, any> {
  const article = JSON.parse(articlesBundleFiles().get(`articles/v1/articles/${COVERED_PAGEID}.json`)!);
  return article.passages[COVERED_INDEX];
}

// ---- a statement-only article (phase 1) -----------------------------------------------------
//
// The store side of phase 1 is P3's; this is the contract the Worker reads, written out by
// hand from the design's section 3 so the two can be built in parallel: passages with
// outcome "unchecked" and no status, a fifth summary status not_checked, per-article
// `checked: false`, a statement set's seal, and the golden store's universe attached as the
// TAGGING universe (the libraries a community tag may name — nothing has searched them).
// Every word of the article is invented; no Wikipedia text is in this repository.

export const SPROCKET_PAGEID = 1005;
export const SPROCKET_TITLE = "Sprocket theorem";
export const SPROCKET_REVISION = 3003;
export const STATEMENT_CAMPAIGN = "run:cut-fixture-2026-11";
export const STATEMENT_SET_SCHEMA = "wikilean.statement-set/1";
export const STATEMENT_SEAL_SHA = "a".repeat(64);
// Its three statements, in the store's order; the first is the article's subject.
export const SPROCKET_HEXES = ["a1b2c3d4", "b2c3d4e5", "c3d4e5f6"];

const SPROCKET_PASSAGES = [
  {
    hex: SPROCKET_HEXES[0], kind: "theorem", prominence: "subject", section: ["Statement"],
    quote: { exact: "every sprocket admits a balanced cog", prefix: "The sprocket theorem states that ", suffix: " of finite order." },
    statement: "Every sprocket admits a balanced cog of finite order.", conjuncts: null,
  },
  {
    hex: SPROCKET_HEXES[1], kind: "definition", prominence: "central", section: ["Definitions"],
    quote: { exact: "a sprocket is balanced if every cog has equal weight", prefix: "Following Jones, ", suffix: "." },
    statement: "A sprocket is balanced when every one of its cogs has equal weight.", conjuncts: null,
  },
  {
    hex: SPROCKET_HEXES[2], kind: "theorem", prominence: "supporting", section: ["Properties"],
    quote: { exact: "every balanced sprocket is finite and has a unique cog", prefix: "It follows that ", suffix: "." },
    statement: "Every balanced sprocket is finite, and it has exactly one cog.",
    conjuncts: [{ id: "c1", text: "Every balanced sprocket is finite." }, { id: "c2", text: "A balanced sprocket has exactly one cog." }],
  },
];

function sprocketArticle(): Record<string, any> {
  const sourceId = `enwiki-${SPROCKET_PAGEID}-${SPROCKET_REVISION}`;
  const passages = SPROCKET_PASSAGES.map((p) => {
    const id = `${sourceId}::In-text #${p.hex}`;
    return {
      id,
      item: `In-text #${p.hex}`,
      passage_key: passageKeyFor(SPROCKET_PAGEID, id),
      kind: p.kind,
      section: p.section,
      prominence: p.prominence,
      quote: p.quote,
      quote_capped: false,
      passage_ends_in_suffix: false,
      subject_uri: `https://en.wikipedia.org/w/index.php?title=Sprocket_theorem&oldid=${SPROCKET_REVISION}`,
      // The phase-1 shape: the cut ran, no locate run has.
      outcome: "unchecked",
      status: null,
      basis: null,
      coverage: null,
      statement: p.statement,
      conjuncts: p.conjuncts,
      locations: [],
      absence: null,
      unresolved: null,
    };
  });
  const byStatus = { formalized: 0, statement_only: 0, partial: 0, not_formalized: 0, not_checked: 0, unresolved: 0 };
  const prominence: Record<string, any> = {};
  for (const passage of passages) {
    byStatus.not_checked += 1;
    const bucket = prominence[passage.prominence] ?? (prominence[passage.prominence] = {
      passages: 0, by_status: { formalized: 0, statement_only: 0, partial: 0, not_formalized: 0, not_checked: 0, unresolved: 0 },
    });
    bucket.passages += 1;
    bucket.by_status.not_checked += 1;
  }
  return {
    schema: "wikilean.articles.article/1",
    pageid: SPROCKET_PAGEID,
    title: SPROCKET_TITLE,
    revision: SPROCKET_REVISION,
    source_id: sourceId,
    source: { html_sha256: "b".repeat(64), layer_sha256: "c".repeat(64), renderer: "web-html/3" },
    wikidata: null,
    assessment: { class: "C", importance: "mid" },
    campaign: STATEMENT_CAMPAIGN,
    // The tagging universe: the same libraries the golden store's articles name, which is
    // what makes POST /api/articles/tag work on a statement-only article.
    universe: { id: "u-fixture", sha256: FIXTURE_UNIVERSE_SHA, frozen: "2026-10-17", libraries: 5 },
    checked: false,
    record_set: STATEMENT_SEAL_SHA,
    records_sha256: null,
    licence: { text: "CC-BY-SA-4.0", mapping: "CC0-1.0" },
    seal: {
      set_id: "fixture-statements",
      schema: STATEMENT_SET_SCHEMA,
      created: "2026-11-12T09:00:00Z",
      producer_commit: "7c1d9a2e5b4f6083a1cc27d4e9f0b3a85d6172ef",
    },
    summary: {
      passages: passages.length,
      locations: 0,
      related: 0,
      by_status: byStatus,
      by_prominence: prominence,
      by_library: {},
      by_proof_status: {},
      by_relation: {},
    },
    passages,
  };
}

// The index row of one article, in the shard's own field order. not_checked is written LAST,
// after `libraries`: the Worker reads a shard's columns by name, so where the builder puts
// the new one does not matter.
const STATEMENT_INDEX_FIELDS = ["title", "pageid", "revision", "passages", "formalized", "statement_only",
  "partial", "not_formalized", "unresolved", "importance", "libraries", "not_checked"];

function indexRow(article: Record<string, any>): unknown[] {
  const by = article.summary.by_status;
  return [article.title, article.pageid, article.revision, article.summary.passages, by.formalized,
    by.statement_only, by.partial, by.not_formalized, by.unresolved,
    article.assessment?.importance ?? null, [], by.not_checked];
}

// The shard a title falls in (build_store INDEX_HEX = 1).
function shardOf(title: string): string {
  return sha256(title.normalize("NFC").replace(/[\s_]+/g, " ").trim()).slice(0, 1);
}

// A store of one statement-only article: its view, its index shard, the golden store's
// universe object, and a current.json whose counts are all not_checked.
export function articlesStatementFiles(): Map<string, string> {
  const golden = articlesFixtureFiles();
  const article = sprocketArticle();
  const shard = shardOf(SPROCKET_TITLE);
  const files = new Map<string, string>();
  files.set(`articles/v1/universes/${FIXTURE_UNIVERSE_SHA}.json`, golden.get(`articles/v1/universes/${FIXTURE_UNIVERSE_SHA}.json`)!);
  files.set(`articles/v1/articles/${SPROCKET_PAGEID}.json`, JSON.stringify(article));
  files.set(`articles/v1/index/${shard}.json`, JSON.stringify({
    schema: "wikilean.articles.index/1", shard, fields: STATEMENT_INDEX_FIELDS, articles: [indexRow(article)],
  }));
  files.set("articles/v1/current.json", JSON.stringify({
    schema: "wikilean.articles.current/1",
    campaign: STATEMENT_CAMPAIGN,
    built_at: "2026-11-12T09:00:00Z",
    universe: article.universe,
    record_set: {
      seal_sha256: STATEMENT_SEAL_SHA, set_id: "fixture-statements", created: "2026-11-12T09:00:00Z",
      producer_commit: article.seal.producer_commit, schema: STATEMENT_SET_SCHEMA, byte_budget: 0,
    },
    counts: {
      articles: 1,
      passages: article.summary.passages,
      locations: 0,
      related: 0,
      by_status: article.summary.by_status,
      by_prominence: article.summary.by_prominence,
      by_library: {},
      by_importance: { mid: { articles: 1, passages: article.summary.passages, by_status: article.summary.by_status } },
    },
    index: { hex: 1, shards: [shard], entries: 1 },
  }));
  return files;
}

// The same article beside the golden store's located ones: one build, both kinds, which is
// what the combine rule allows (the statement-set design, section 3).
export function articlesMixedFiles(): Map<string, string> {
  const files = articlesPairedFiles();
  const statements = articlesStatementFiles();
  const article = JSON.parse(statements.get(`articles/v1/articles/${SPROCKET_PAGEID}.json`)!);
  files.set(`articles/v1/articles/${SPROCKET_PAGEID}.json`, statements.get(`articles/v1/articles/${SPROCKET_PAGEID}.json`)!);
  const shard = shardOf(SPROCKET_TITLE);
  const key = `articles/v1/index/${shard}.json`;
  const existing = files.has(key)
    ? JSON.parse(files.get(key)!)
    : { schema: "wikilean.articles.index/1", shard, fields: STATEMENT_INDEX_FIELDS, articles: [] };
  // The shard the golden store wrote has no not_checked column; the combined build's does.
  const fields: string[] = existing.fields.includes("not_checked") ? existing.fields : [...existing.fields, "not_checked"];
  const rows = existing.articles.map((row: unknown[]) => (row.length === fields.length ? row : [...row, 0]));
  files.set(key, JSON.stringify({ ...existing, fields, articles: [...rows, indexRow(article)] }));
  const current = JSON.parse(files.get("articles/v1/current.json")!);
  current.counts.articles += 1;
  current.counts.passages += article.summary.passages;
  current.counts.by_status.not_checked = article.summary.by_status.not_checked;
  for (const [name, bucket] of Object.entries(article.summary.by_prominence as Record<string, any>)) {
    const into = current.counts.by_prominence[name] ??= { passages: 0, by_status: {} };
    into.passages += bucket.passages;
    into.by_status.not_checked = (into.by_status.not_checked ?? 0) + bucket.by_status.not_checked;
  }
  const mid = current.counts.by_importance.mid ??= { articles: 0, passages: 0, by_status: {} };
  mid.articles += 1;
  mid.passages += article.summary.passages;
  mid.by_status.not_checked = (mid.by_status.not_checked ?? 0) + article.summary.by_status.not_checked;
  current.index.entries += 1;
  if (!current.index.shards.includes(shard)) current.index.shards = [...current.index.shards, shard].sort();
  files.set("articles/v1/current.json", JSON.stringify(current));
  return files;
}

// The statement-only article's marked revision: every mark data-status="unchecked", the
// passage's own outcome, as the design's section 3 writes it.
export function statementReaderHtml(): string {
  const mark = (hex: string, body: string) =>
    `<mark class="atl" data-p="${hex}" data-status="unchecked" id="p-${hex}">${body}</mark>`;
  return `<div class="mw-parser-output">
<p>In mechanics, the <b>sprocket theorem</b> states that ${mark(SPROCKET_HEXES[0], "every sprocket admits a balanced cog")} of finite order.</p>
<h2 id="Definitions">Definitions</h2>
<p>Following Jones, ${mark(SPROCKET_HEXES[1], "a sprocket is balanced if every cog has equal weight")}.</p>
<h2 id="Properties">Properties</h2>
<p>It follows that ${mark(SPROCKET_HEXES[2], "every balanced sprocket is finite and has a unique cog")}.</p>
</div>`;
}

// That store with the marked revision, as build_store --reader-html would publish it.
export function articlesStatementReaderFiles(): Map<string, string> {
  const files = articlesStatementFiles();
  const html = statementReaderHtml();
  const article = JSON.parse(files.get(`articles/v1/articles/${SPROCKET_PAGEID}.json`)!);
  article.reader = {
    sha256: createHash("sha256").update(html, "utf8").digest("hex"),
    bytes: Buffer.byteLength(html, "utf8"),
    marks: (html.match(/<mark class="atl"/g) ?? []).length,
    passages: article.passages.length,
    unplaced: [],
  };
  files.set(`articles/v1/articles/${SPROCKET_PAGEID}.json`, JSON.stringify(article));
  files.set(`articles/v1/reader/${SPROCKET_PAGEID}.html`, html);
  return files;
}

// ---- the article reader (build_store --reader-html) ----------------------------------------
//
// A synthetic marked revision of the Widget lemma fixture (page 1001), in the shape the builder
// stores as reader/<pageid>.html: MediaWiki-like parse HTML, each passage's text wrapped in
// <mark class="atl" data-p="<item hex>" data-status="<status>">, the first mark of each passage
// with id="p-<hex>". The passages read in another order than the store lists them (the
// definition comes first), and the bound's text runs through a link, so it is three marks. The
// conjecture has no status (it is unresolved in the store), so it is never marked: the builder
// refuses a mark on it, and the view lists it as unplaced.
// Every value is made up; the builder's own tests check the real contract.

export const READER_ORDER = ["3fa91c07", "91aa02de", "5b0e44a1"];
// The passage with no status, which the pages set aside.
export const NO_STATUS_HEX = "0c4d77b1";

const mark = (hex: string, status: string, text: string, first = true) =>
  `<mark class="atl" data-p="${hex}" data-status="${status}"${first ? ` id="p-${hex}"` : ""}>${text}</mark>`;

// Two formulas outside the passages, as Wikipedia's MathML writes them: a double-struck R (which
// MathML Core draws as a plain R) and an operator name with its function application.
const formula = (tex: string, mathml: string) =>
  `<span class="mwe-math-element mwe-math-element-inline"><span class="mwe-math-mathml-inline mwe-math-mathml-a11y">` +
  `<math xmlns="http://www.w3.org/1998/Math/MathML" alttext="{\\displaystyle ${tex}}"><semantics><mrow class="MJX-TeXAtom-ORD">` +
  `<mstyle displaystyle="true" scriptlevel="0">${mathml}</mstyle></mrow>` +
  `<annotation encoding="application/x-tex">{\\displaystyle ${tex}}</annotation></semantics></math></span></span>`;
const MATH_R = formula("\\mathbb {R} ", `<mrow class="MJX-TeXAtom-ORD"><mi mathvariant="double-struck">R</mi></mrow>`);
const MATH_LOG = formula("\\log n", `<mi>log</mi><mo>&#x2061;</mo><mi>n</mi>`);

export function readerHtml(omit: string[] = []): string {
  const m = (hex: string, status: string, text: string, first = true) => (omit.includes(hex) ? text : mark(hex, status, text, first));
  return `<div class="mw-parser-output"><style data-mw-deduplicate="TemplateStyles:r1">.mw-parser-output .hatnote{font-style:italic;padding-left:1.6em}</style>
<div role="note" class="hatnote navigation-not-searchable">This article is about widgets. For gadgets, see <a href="/articles/1003/Gadget_(mathematics)">Gadget (mathematics)</a>.</div>
<p>In combinatorics, the <b>widget lemma</b> states that ${m("3fa91c07", "formalized", "every finite widget admits a spanning gadget")} of minimal degree.<sup class="reference" id="cite_ref-1"><a href="#cite_note-1">[1]</a></sup></p>
<h2 id="Definitions">Definitions</h2>
<p>Following Smith, ${m("91aa02de", "not_formalized", "a widget is balanced if every gadget has equal weight")}.</p>
<p>A widget over ${MATH_R} has at most ${MATH_LOG} gadgets.</p>
<h2 id="Statement">Statement</h2>
<p>${m("5b0e44a1", "statement_only", "Moreover, the number of ")}<a href="https://en.wikipedia.org/wiki/Spanning_tree" target="_blank" rel="noopener noreferrer">${m("5b0e44a1", "statement_only", "spanning gadgets", false)}</a>${m("5b0e44a1", "statement_only", " of a widget is at most its rank.", false)}</p>
<h2 id="Open_problems">Open problems</h2>
<p>It is conjectured that every balanced widget is the image of a regular one.</p>
<h2 id="References">References</h2>
<ol class="references"><li id="cite_note-1"><span class="reference-text">A. Smith, <i>Widgets</i> (2020).</span></li></ol>
</div>`;
}

// The passage whose quote the record format's twelve-word cap cuts mid-clause, and the
// whole sentence the store carries for it (build_store --passage-text). The reader shows
// the sentence; without the supplement it would show "…is at most".
export const READER_FULL_TEXT_HEX = "5b0e44a1";
export const READER_FULL_TEXT = "Moreover, the number of spanning gadgets of a widget is at most its rank.";

// The golden store with the Widget lemma's marked revision: reader/1001.html and the view's
// `reader` (its sha256, as the page checks). One passage carries the store's full text, so
// the reader's index and cards show a whole sentence rather than the capped quote. `omit`
// leaves passages unmarked (unplaced); `html` stores other bytes than the view names (a
// store written in part).
export function articlesReaderFiles(opts: { omit?: string[]; html?: string } = {}): Map<string, string> {
  const files = articlesFixtureFiles();
  const html = readerHtml(opts.omit ?? []);
  const article = fixtureArticle(WIDGET_PAGEID);
  for (const passage of article.passages as Array<{ item: string; text?: unknown }>) {
    if (passage.item.endsWith(`#${READER_FULL_TEXT_HEX}`)) {
      passage.text = { layer: READER_FULL_TEXT, segments: [{ text: READER_FULL_TEXT }] };
    }
  }
  const unplaced = article.passages
    .filter((p: { item: string }) => [...(opts.omit ?? []), NO_STATUS_HEX].some((hex) => p.item.endsWith(`#${hex}`)))
    .map((p: { id: string }) => p.id);
  article.reader = {
    sha256: createHash("sha256").update(html, "utf8").digest("hex"),
    bytes: Buffer.byteLength(html, "utf8"),
    marks: (html.match(/<mark class="atl"/g) ?? []).length,
    passages: article.passages.length - unplaced.length,
    unplaced,
  };
  files.set(`articles/v1/articles/${WIDGET_PAGEID}.json`, JSON.stringify(article));
  files.set(`articles/v1/reader/${WIDGET_PAGEID}.html`, opts.html ?? html);
  return files;
}

// ---- a longer article, for the reader's "in view" panel -------------------------------------
//
// The Widget lemma fits on one screen, so the panel's summary of the section in view never
// changes as it scrolls. The Gizmo theorem is long enough to: eight passages over four of its
// six sections (one section has none), each followed by filler prose, and Lean signatures on
// its located cards. It is served only by the reader listener (e2e/server.ts); the store's own
// fixtures, and every unit test that reads them, are untouched. Every word is made up.

export const LONG_PAGEID = 1007;
export const LONG_TITLE = "Gizmo theorem";
export const LONG_PATH = "/articles/1007/Gizmo_theorem";
export const LONG_SECTIONS = ["Lead", "Definitions", "Properties", "History", "Generalizations", "References"];

const LIBS: Record<string, { repo: string; commit: string; root: string }> = {
  mathlib: { repo: MATHLIB_REPO, commit: "bcb35bd682db2d92ab4e8a54f5e183b8a0b6b795", root: "Mathlib" },
  "ff-widgets": { repo: "https://github.com/FormalFrontier/WidgetTheory", commit: "4b544d8e10e33b0a8606c2eb7150f948885edfb8", root: "WidgetTheory" },
  tauceti: { repo: "https://github.com/TauCetiProject/TauCeti", commit: "7a3642b093c7f44eff30457ccefb6cee2e1b292e", root: "TauCeti" },
};

interface LongLoc { decl: string; lib: string; relation: string; proof: string; sig?: string; note?: string }
interface LongPassage {
  hex: string; section: string[]; status: string; kind: string; prominence: string; text: string; locs: LongLoc[];
}

export const LONG_PASSAGES: LongPassage[] = [
  { hex: "7a01c0de", section: [], status: "formalized", kind: "theorem", prominence: "subject",
    text: "every gizmo has a unique minimal frame", locs: [
      { decl: "Gizmo.exists_unique_minimalFrame", lib: "mathlib", relation: "exactMatch", proof: "proved",
        sig: "theorem Gizmo.exists_unique_minimalFrame {α : Type*} (G : Gizmo α) :\n    ∃! F : Gizmo.Frame α, F.IsMinimal G" },
      { decl: "WidgetTheory.Gizmo.minimal_frame_unique", lib: "ff-widgets", relation: "closeMatch", proof: "proved",
        sig: "theorem WidgetTheory.Gizmo.minimal_frame_unique (G : Gizmo) [G.Finite] :\n    ∃! F, IsMinimalFrame G F",
        note: "Stated for finite gizmos only." }] },
  { hex: "7a02c0de", section: [], status: "statement_only", kind: "theorem", prominence: "supporting",
    text: "the frame of a composite gizmo is the meet of the frames of its parts", locs: [
      { decl: "TauCeti.Gizmo.frame_comp", lib: "tauceti", relation: "exactMatch", proof: "statement_only",
        sig: "theorem TauCeti.Gizmo.frame_comp {α : Type*} (G H : Gizmo α) :\n    (G.comp H).frame = G.frame ⊓ H.frame" }] },
  { hex: "7a03c0de", section: ["Definitions"], status: "formalized", kind: "definition", prominence: "central",
    text: "a gizmo is a set together with a compatible family of frames", locs: [
      { decl: "Gizmo", lib: "mathlib", relation: "exactMatch", proof: "definition", sig: "structure Gizmo (α : Type*) : Type*" }] },
  { hex: "7a04c0de", section: ["Definitions"], status: "not_formalized", kind: "definition", prominence: "supporting",
    text: "a gizmo is tame if each of its frames is finite", locs: [] },
  { hex: "7a05c0de", section: ["Properties"], status: "formalized", kind: "theorem", prominence: "central",
    text: "the product of two tame gizmos is tame", locs: [
      { decl: "Gizmo.IsTame.prod", lib: "mathlib", relation: "exactMatch", proof: "proved",
        sig: "theorem Gizmo.IsTame.prod {α β : Type*} {G : Gizmo α} {H : Gizmo β} :\n    G.IsTame → H.IsTame → (G.prod H).IsTame" }] },
  { hex: "7a06c0de", section: ["Properties"], status: "partial", kind: "theorem", prominence: "supporting",
    text: "every tame gizmo embeds in a free gizmo of the same rank", locs: [
      { decl: "Gizmo.IsTame.embedding_free", lib: "mathlib", relation: "hasPart", proof: "proved",
        sig: "theorem Gizmo.IsTame.embedding_free {α : Type*} {G : Gizmo α} (h : G.IsTame) :\n    ∃ F : Gizmo.Free α, Nonempty (G ↪g F)",
        note: "Gives the embedding but says nothing about the rank." }] },
  { hex: "7a07c0de", section: ["Properties"], status: "formalized", kind: "theorem", prominence: "supporting",
    text: "the minimal frame of a gizmo depends only on its finite subgizmos", locs: [
      { decl: "Gizmo.minimalFrame_eq_iSup_finite", lib: "mathlib", relation: "exactMatch", proof: "proved",
        sig: "theorem Gizmo.minimalFrame_eq_iSup_finite {α : Type*} (G : Gizmo α) :\n    G.minimalFrame = ⨆ H ∈ G.finiteSubgizmos, H.minimalFrame" }] },
  { hex: "7a08c0de", section: ["Generalizations"], status: "not_formalized", kind: "theorem", prominence: "supporting",
    text: "every locally tame gizmo has a unique minimal frame", locs: [] },
];

// Prose that no passage covers, a few lines of it after each passage, so that each section is
// taller than a screen and the panel's section changes as the reader scrolls.
const FILLER = [
  "Gizmos were first written down as a bookkeeping device for frames, and the name stuck.",
  "Nothing in this paragraph is a statement the reader links; it is here to take up room.",
  "A frame can be pictured as a scaffold around the gizmo, and most arguments build one by hand.",
  "The examples in this section are all small enough to draw on one page of a notebook.",
];
const filler = (n: number) => Array.from({ length: n }, (_, i) => `<p>${FILLER[i % FILLER.length]} ${FILLER[(i + 1) % FILLER.length]}</p>`).join("\n");

export function longReaderHtml(): string {
  const p = (hex: string) => {
    const passage = LONG_PASSAGES.find((x) => x.hex === hex)!;
    return `<p>It is a classical fact that ${mark(hex, passage.status, passage.text)}.</p>\n${filler(3)}`;
  };
  return `<div class="mw-parser-output">
${p("7a01c0de")}
${p("7a02c0de")}
<p>The name is due to Jones.<sup class="reference" id="cite_ref-1"><a href="#cite_note-1">[1]</a></sup></p>
<h2 id="Definitions">Definitions</h2>
${p("7a03c0de")}
${p("7a04c0de")}
<h2 id="Properties">Properties</h2>
${p("7a05c0de")}
${p("7a06c0de")}
${p("7a07c0de")}
<h2 id="History">History</h2>
${filler(8)}
<h2 id="Möbius_gizmos_and_their_frames">Möbius gizmos and their frames</h2>
${filler(8)}
<h2 id="Generalizations">Generalizations</h2>
${p("7a08c0de")}
<h2 id="References">References</h2>
<ol class="references"><li id="cite_note-1"><span class="reference-text">B. Jones, <i>Gizmos</i> (2021).</span></li></ol>
</div>`;
}

// The Gizmo theorem's view and marked revision, as articlesReaderFiles builds the Widget lemma's.
export function longReaderFiles(): Map<string, string> {
  const base = fixtureArticle(WIDGET_PAGEID);
  const html = longReaderHtml();
  const byStatus: Record<string, number> = { formalized: 0, statement_only: 0, partial: 0, not_formalized: 0, unresolved: 0 };
  const byLibrary: Record<string, { complete: number; incomplete: number; locations: number; passages: number; related: number }> = {};
  let locations = 0;
  const passages = LONG_PASSAGES.map((x, index) => {
    byStatus[x.status] += 1;
    const locs = x.locs.map((loc, rank) => {
      const lib = LIBS[loc.lib];
      const module = loc.decl.startsWith(lib.root) ? loc.decl.split(".").slice(0, -1).join(".") : `${lib.root}.Gizmo.Basic`;
      const line = 40 + 30 * index + 12 * rank;
      locations += 1;
      const row = (byLibrary[loc.lib] ??= { complete: 0, incomplete: 0, locations: 0, passages: 0, related: 0 });
      row.locations += 1;
      row.passages += 1;
      row[loc.proof === "statement_only" ? "incomplete" : "complete"] += 1;
      return {
        challenge: "survived", commit: lib.commit, confidence: rank === 0 ? "high" : "medium", declaration: loc.decl,
        end_line: line + 9, library: loc.lib, line, location_key: sha256(`gizmo:${x.hex}:${loc.decl}`), module,
        note: loc.note ?? null, path: `${module.split(".").join("/")}.lean`, proof_status: loc.proof, rank: rank + 1,
        relation: loc.relation, repo: lib.repo, statement: false,
        ...(loc.sig ? { signature: { text: loc.sig } } : {}),
      };
    });
    return {
      absence: locs.length ? null : {
        challenge: "survived", libraries: 5, receipt: { candidates: 3, queries: 5, sha256: sha256(`gizmo-receipt:${x.hex}`) },
        universe: base.universe.id, universe_sha256: base.universe.sha256,
      },
      basis: locs.length ? locs[0].location_key : null, coverage: null,
      id: `enwiki-${LONG_PAGEID}-4004::In-text #${x.hex}`, item: `In-text #${x.hex}`, kind: x.kind, locations: locs,
      outcome: locs.length ? "located" : "absent", passage_ends_in_suffix: false, prominence: x.prominence,
      quote: { exact: x.text, prefix: "It is a classical fact that ", suffix: "." }, quote_capped: false,
      section: x.section, status: x.status,
      subject_uri: `https://en.wikipedia.org/w/index.php?title=Gizmo_theorem&oldid=4004`, unresolved: null,
    };
  });
  const article = {
    ...base, pageid: LONG_PAGEID, title: LONG_TITLE, revision: 4004, source_id: `enwiki-${LONG_PAGEID}-4004`,
    wikidata: "Q99999007", passages,
    supplements: { signatures: { schema: "wikilean.articles.signatures/1", sha256: "b".repeat(64), corpus_sha256: "c".repeat(64),
      corpus_built: "2026-10-18T06:14:30Z", universe: base.universe.id } },
    summary: { ...base.summary, by_status: byStatus, by_library: byLibrary, passages: passages.length, locations, related: 0 },
    reader: {
      sha256: createHash("sha256").update(html, "utf8").digest("hex"), bytes: Buffer.byteLength(html, "utf8"),
      marks: (html.match(/<mark class="atl"/g) ?? []).length, passages: passages.length, unplaced: [],
    },
  };
  return new Map([
    [`articles/v1/articles/${LONG_PAGEID}.json`, JSON.stringify(article)],
    [`articles/v1/reader/${LONG_PAGEID}.html`, html],
  ]);
}

// ---- a formula taller than its line, inside a highlight ---------------------------------------
//
// The maintainer's report of 2026-12-10: a statement-only highlight on a displayed formula, a
// character applied to a 2×2 matrix, painted a band one text line high through the middle of the
// formula, its stroke cutting the matrix in half. Wikipedia writes such a formula inline, with
// displaystyle, in an indented <dd>; a display formula proper is a block, here in the middle of
// its paragraph, the sentence going on after it (forced colours once grew such a paragraph by the
// block's stroke). Both are here, in a
// made-up article with made-up mathematics, served by the reader listener (e2e/server.ts) and
// measured by e2e/articles.spec.ts. Every word and symbol is invented.
export const MATRIX_PAGEID = 1009;
export const MATRIX_TITLE = "Matrix gizmo";
export const MATRIX_PATH = "/articles/1009/Matrix_gizmo";
export const MATRIX_INLINE_HEX = "9a01c0de";
export const MATRIX_BLOCK_HEX = "9a02c0de";

const MATRIX_ROWS = `<mtable rowspacing="4pt" columnspacing="1em"><mtr><mtd><mi>u</mi></mtd><mtd><mi>v</mi></mtd></mtr>` +
  `<mtr><mtd><mn>0</mn></mtd><mtd><msup><mi>u</mi><mrow><mo>&#x2212;</mo><mn>1</mn></mrow></msup></mtd></mtr></mtable>`;
const matrixMath = (block: boolean, tex: string, body: string) => {
  const math = `<math xmlns="http://www.w3.org/1998/Math/MathML"${block ? ' display="block"' : ""} alttext="{\\displaystyle ${tex}}">` +
    `<semantics><mrow class="MJX-TeXAtom-ORD"><mstyle displaystyle="true" scriptlevel="0">${body}</mstyle></mrow>` +
    `<annotation encoding="application/x-tex">{\\displaystyle ${tex}}</annotation></semantics></math>`;
  return block
    ? `<span class="mwe-math-element mwe-math-element-block"><span class="mwe-math-mathml-display mwe-math-mathml-a11y">${math}</span></span>`
    : `<span class="mwe-math-element mwe-math-element-inline"><span class="mwe-math-mathml-inline mwe-math-mathml-a11y">${math}</span></span>`;
};
export const MATRIX_INLINE_MATH = matrixMath(false, "\\psi _{k}{\\begin{pmatrix}u&amp;v\\\\0&amp;u^{-1}\\end{pmatrix}}=u^{k}.",
  `<msub><mi>&#x3C8;</mi><mi>k</mi></msub><mrow><mo>(</mo>${MATRIX_ROWS}<mo>)</mo></mrow><mo>=</mo><msup><mi>u</mi><mi>k</mi></msup><mo>.</mo>`);
export const MATRIX_BLOCK_MATH = matrixMath(true, "G={\\begin{pmatrix}u&amp;v\\\\0&amp;u^{-1}\\end{pmatrix}}",
  `<mi>G</mi><mo>=</mo><mrow><mo>(</mo>${MATRIX_ROWS}<mo>)</mo></mrow>`);

export function matrixReaderHtml(): string {
  return `<div class="mw-parser-output">
<p>In gizmo theory, a <b>matrix gizmo</b> carries a character on each of its upper triangular frames, and the frames are counted with it.</p>
<p>For every frame the character is a power of its corner entry:</p>
<dl><dd>${mark(MATRIX_INLINE_HEX, "statement_only", MATRIX_INLINE_MATH)}</dd></dl>
<p>The line after the formula is ordinary prose, and keeps the height of every other line of the article.</p>
<h2 id="Definition">Definition</h2>
<p>${mark(MATRIX_BLOCK_HEX, "formalized", "The frame group of a gizmo is the group of matrices")}${mark(MATRIX_BLOCK_HEX, "formalized", MATRIX_BLOCK_MATH, false)} with entries in the gizmo's ring of weights, the sentence going on after the formula in the same paragraph.</p>
<p>The paragraph after it is ordinary prose again.</p>
</div>`;
}

export function matrixReaderFiles(): Map<string, string> {
  const base = fixtureArticle(WIDGET_PAGEID);
  const html = matrixReaderHtml();
  const lib = LIBS.mathlib;
  const rows = [
    { hex: MATRIX_INLINE_HEX, status: "statement_only", kind: "theorem", prominence: "subject", section: [] as string[],
      text: "ψ_k(u v; 0 u⁻¹) = u^k.", decl: "MatrixGizmo.psi_upperTriangular", proof: "statement_only", definition: false },
    { hex: MATRIX_BLOCK_HEX, status: "formalized", kind: "definition", prominence: "central", section: ["Definition"],
      text: "The frame group of a gizmo is the group of matrices G = (u v; 0 u⁻¹)", decl: "MatrixGizmo.frameGroup", proof: "definition", definition: true },
  ];
  const passages = rows.map((x, index) => {
    const module = "Mathlib.Gizmo.Matrix";
    const loc = {
      challenge: "survived", commit: lib.commit, confidence: "high", declaration: x.decl, end_line: 30 + index * 20,
      library: "mathlib", line: 21 + index * 20, location_key: sha256(`matrix:${x.hex}`), module, note: null,
      path: "Mathlib/Gizmo/Matrix.lean", proof_status: x.proof, rank: 1, relation: "exactMatch", repo: lib.repo, statement: false,
    };
    return {
      absence: null, basis: loc.location_key, coverage: null,
      id: `enwiki-${MATRIX_PAGEID}-5005::In-text #${x.hex}`, item: `In-text #${x.hex}`, kind: x.kind, locations: [loc],
      outcome: "located", passage_ends_in_suffix: false, prominence: x.prominence,
      quote: { exact: x.text, prefix: "", suffix: "" }, quote_capped: false, section: x.section, status: x.status,
      subject_uri: `https://en.wikipedia.org/w/index.php?title=Matrix_gizmo&oldid=5005`, unresolved: null,
    };
  });
  const article = {
    ...base, pageid: MATRIX_PAGEID, title: MATRIX_TITLE, revision: 5005, source_id: `enwiki-${MATRIX_PAGEID}-5005`,
    wikidata: "Q99999009", passages, supplements: null,
    summary: {
      ...base.summary, passages: 2, locations: 2, related: 0,
      by_status: { formalized: 1, statement_only: 1, partial: 0, not_formalized: 0, unresolved: 0 },
      by_library: { mathlib: { complete: 1, incomplete: 1, locations: 2, passages: 2, related: 0 } },
    },
    reader: {
      sha256: createHash("sha256").update(html, "utf8").digest("hex"), bytes: Buffer.byteLength(html, "utf8"),
      marks: (html.match(/<mark class="atl"/g) ?? []).length, passages: 2, unplaced: [],
    },
  };
  return new Map([
    [`articles/v1/articles/${MATRIX_PAGEID}.json`, JSON.stringify(article)],
    [`articles/v1/reader/${MATRIX_PAGEID}.html`, html],
  ]);
}

// ---- the store the Python builder really writes (phase 1's two halves, joined) ---------------
//
// Every fixture above is written by hand in this file; this one is the committed golden store
// of a MIXED build — the record set beside the pipeline's synthetic sealed cut, with the cut's
// first article's marked revision — which scripts/articles/build_store.py wrote and
// scripts/articles/test_build_store.py (StatementSetTests, on the statements/store branch)
// rebuilds byte for byte from its inputs:
//
//   python3 scripts/articles/build_store.py --record-set scripts/articles/fixtures/recordset \
//       --statement-set scripts/pipeline/fixtures/statementset \
//       --tagging-universe scripts/articles/fixtures/recordset/universe.json \
//       --reader-html scripts/articles/fixtures/reader-html-statements.json \
//       --campaign mixed-fixture --out scripts/articles/fixtures/store-mixed --replace
//
// So the builder and the Worker cannot drift: test/articles-store-mixed.test.ts serves these
// bytes, and the builder's own test says they are the bytes it writes.
export const BUILT_STORE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../../scripts/articles/fixtures/store-mixed");

// The cut's two articles and the record set's two, as the builder names them.
export const BUILT_CUT_PAGEID = 1005;
export const BUILT_CUT_TITLE = "Sprocket bundle";
export const BUILT_CUT_PATH = "/articles/1005/Sprocket_bundle";
export const BUILT_CUT_CAMPAIGN = "fixture-2026-11";
export const BUILT_LOCATED_PAGEID = WIDGET_PAGEID;

export function articlesBuiltMixedFiles(): Map<string, string> {
  const files = new Map<string, string>();
  for (const path of walk(BUILT_STORE_ROOT)) {
    files.set(relative(BUILT_STORE_ROOT, path).split("\\").join("/"), readFileSync(path, "utf8"));
  }
  return files;
}

// ---- the store an add writes (scripts/articles/add_to_store.py) -------------------------------
//
// The golden store above's record set, published alone (scripts/articles/fixtures/store), with
// the pipeline's synthetic cut ADDED to it as the intake container's publish pass adds an
// accepted set: no builder inputs, only the store's own objects and the sealed set.
// scripts/articles/test_add_to_store.py holds these bytes to the add and to a full build:
//
//   python3 scripts/articles/add_to_store.py --base scripts/articles/fixtures/store \
//       --statement-set scripts/pipeline/fixtures/statementset --out scripts/articles/fixtures/store-added
export const ADDED_STORE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../../scripts/articles/fixtures/store-added");

export function articlesBuiltAddedFiles(): Map<string, string> {
  const files = new Map<string, string>();
  for (const path of walk(ADDED_STORE_ROOT)) {
    files.set(relative(ADDED_STORE_ROOT, path).split("\\").join("/"), readFileSync(path, "utf8"));
  }
  return files;
}
