import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { serve } from "@hono/node-server";
import { makeSignature } from "better-auth/crypto";
import type { Env } from "../src/env.js";
import { app } from "../src/index.js";
import { migrateLegacyItems } from "../src/native-companion.js";
import { installBrainFixture } from "../test/helpers/brain-fixture.js";
import {
  articlesBuiltMixedFiles, articlesBundleFiles, articlesReaderFiles, articlesStatementReaderFiles, bindArticles,
  longReaderFiles, matrixReaderFiles,
} from "../test/helpers/articles.js";
import { FORMULA_SLUG, SEED_ANNOTATIONS, WP_FIXTURE, WP_FORMULA_FIXTURE, REVID, setup } from "../test/helpers/fixture.js";

const HOST = "127.0.0.1";
const PORT = Number.parseInt(process.env.WIKILEAN_E2E_PORT ?? "4173", 10);
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

const SOURCE_ASSETS = new Map<string, { path: string; contentType: string }>([
  ["/assets/style.css", { path: resolve(ROOT, "../site/assets/style.css"), contentType: "text/css; charset=utf-8" }],
  ["/assets/script.js", { path: resolve(ROOT, "../site/assets/script.js"), contentType: "text/javascript; charset=utf-8" }],
  ["/assets/review.css", { path: resolve(ROOT, "../site/assets/review.css"), contentType: "text/css; charset=utf-8" }],
  ["/assets/articles.css", { path: resolve(ROOT, "../site/assets/articles.css"), contentType: "text/css; charset=utf-8" }],
  ["/assets/articles.js", { path: resolve(ROOT, "../site/assets/articles.js"), contentType: "text/javascript; charset=utf-8" }],
  ["/assets/articles-reader.css", { path: resolve(ROOT, "../site/assets/articles-reader.css"), contentType: "text/css; charset=utf-8" }],
  ["/assets/articles-reader.js", { path: resolve(ROOT, "../site/assets/articles-reader.js"), contentType: "text/javascript; charset=utf-8" }],
  ["/assets/editor.js", { path: resolve(ROOT, "assets/editor.js"), contentType: "text/javascript; charset=utf-8" }],
]);

// A made-up declaration index in the shape build-public ships (scripts/build-decl-index.ts and
// build-suffix-index.ts): whole names by prefix shard, and the same names by their last segment.
// The "Add a Lean link" form suggests from it (e2e/articles.spec.ts). Every name is invented;
// one is also on the Gadget's page under another library, one is in a module no library of the
// fixture universe claims, and two carry the characters a page must escape (one of them a real
// tag, in a valid Lean name's shape, which only markup written as text keeps inert).
const DECL_FIXTURE: Array<[string, string]> = [
  ["Gadget.connected", "TauCeti.Gadget.Basic"],
  ["Gadget.connected_iff", "Mathlib.Combinatorics.Widget.Gadget"],
  ["Sprocket.balanced_cog", "Mathlib.Mechanics.Sprocket"],
  ["Sprocket.balanced_cog_finite", "Mathlib.Mechanics.Sprocket"],
  ["Sprocket.cog_weight_eq", "Batteries.Mechanics.Sprocket"],
  ["Sprocket.ghost_cog", "Aesop.Sprocket"],
  ["Sprocket.«odd<&\"cog»", "Mathlib.Mechanics.Sprocket"],
  ["Sprocket.<img/src/onerror=x>", "Mathlib.Mechanics.Sprocket"],
  ["Sprocket.cog_ℵ₀", "Mathlib.Mechanics.Sprocket"],
].sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0)) as Array<[string, string]>;
const shardKeyOf = (s: string, len: number) =>
  [...s.slice(0, len).padEnd(len, "_")].map((ch) => (/[a-z0-9]/.test(ch.toLowerCase()) ? ch.toLowerCase() : "_")).join("");
const lastSegment = (name: string) => name.slice(name.lastIndexOf(".") + 1);
const declShards = new Map<string, Array<[string, string]>>();
const suffixShards = new Map<string, Record<string, Array<[string, string]>>>();
for (const pair of DECL_FIXTURE) {
  const key = shardKeyOf(pair[0], 2);
  declShards.set(key, [...(declShards.get(key) ?? []), pair]);
  const seg = lastSegment(pair[0]);
  const bucket = [...seg].map((ch) => shardKeyOf(ch, 1)).join("");
  const shard = suffixShards.get(shardKeyOf(seg, 2)) ?? {};
  shard[bucket] = [...(shard[bucket] ?? []), pair];
  suffixShards.set(shardKeyOf(seg, 2), shard);
}
const indexManifest = (shards: Map<string, unknown>) => JSON.stringify({
  v: 1, scheme: { kind: "prefix", min_len: 2, max_len: 4, pad: "_" },
  shards: Object.fromEntries([...shards.keys()].sort().map((key) => [key, 1])),
});

const GENERATED_ASSET_FIXTURES = new Map<string, { body: string; contentType: string }>([
  ["/favicon.ico", { body: "", contentType: "image/x-icon" }],
  ["/assets/mathlib-index.json", { body: "[]", contentType: "application/json" }],
  ["/assets/decl-index/manifest.json", { body: indexManifest(declShards), contentType: "application/json" }],
  ...[...declShards].map(([key, pairs]) =>
    [`/assets/decl-index/${key}.json`, { body: JSON.stringify(pairs), contentType: "application/json" }] as const),
  ["/assets/suffix-index/manifest.json", { body: indexManifest(suffixShards), contentType: "application/json" }],
  ...[...suffixShards].map(([key, shard]) =>
    [`/assets/suffix-index/${key}.json`, { body: JSON.stringify(shard), contentType: "application/json" }] as const),
]);

// Production serves /brain asset-first: the release-neutral page that
// site/build_brain_page.py generates, which then selects an immutable release
// through /assets/brain/current.json. The harness serves those page bytes with
// one change, d3 from a loopback stand-in instead of the CDN (the harness never
// leaves loopback; drawing is not under test), plus the Worker tests' fixture
// release. Public entry pages do not load this graph until the reader opens /brain.
const D3_CDN_TAG = '<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>';
const INERT_D3_PATH = "/__e2e/inert-d3.js";
const generatedBrainPage = execFileSync(
  "python3",
  [
    "-I",
    "-B",
    "-c",
    "import sys; sys.path.insert(0, sys.argv[1]); import build_brain_page; sys.stdout.buffer.write(build_brain_page.HTML.encode('utf-8'))",
    resolve(ROOT, "../site"),
  ],
  { encoding: "utf8", maxBuffer: 16 * 1024 * 1024 },
);
if (generatedBrainPage.split(D3_CDN_TAG).length !== 2) {
  throw new Error(`site/build_brain_page.py no longer has exactly one ${D3_CDN_TAG}; update the browser harness`);
}
const BRAIN_PAGE = generatedBrainPage.replace(D3_CDN_TAG, `<script src="${INERT_D3_PATH}"></script>`);
// Every d3 call returns the same inert callable, so module-level setup runs and
// nothing draws. It is never a thenable, coerces to 0 or "", and iterates empty.
const INERT_D3 = `(() => {
  const inert = new Proxy(function () { "use strict"; }, {
    get: (_target, key) =>
      key === "then" ? undefined
        : key === Symbol.toPrimitive ? (hint) => (hint === "number" ? 0 : "")
        : key === Symbol.iterator ? function* () {}
        : inert,
    apply: () => inert,
    construct: () => inert,
  });
  globalThis.d3 = inert;
})();
`;
const brainRelease = {} as Env;
// WIKILEAN_E2E_BRAIN_PLAN=1 adds the fixture's Tau Ceti roadmap cell, to look at a
// plan card by hand (brain/SCHEMA.md "Plan cells"); the specs run without it.
installBrainFixture(brainRelease, { planCell: process.env.WIKILEAN_E2E_BRAIN_PLAN === "1" });

const harness = setup();
const nativeSeed = migrateLegacyItems(SEED_ANNOTATIONS, { wikipediaTitle: "Native Article", revid: REVID }).items;
nativeSeed[0].links.push({ id: "pdf-companion", base_uri: "https://example.net/annotations/group.json", annotation: {
  subject: [{ type: "pdf", uri: "../group.pdf", location: { page: 2 }, extensions: { publisher: { retained: true } } }],
  object: [{ type: "generic", uri: "../lean.html#External" }], extensions: { custom: { nested: [1, "keep", null] } },
} });
nativeSeed[1].unlinked.push({ type: "html", uri: "https://example.net/narrative.html", location: { fragment: "result" } });
harness.db.prepare("INSERT INTO articles (slug,wikipedia_title,display_title,revid,annotations,schema_version,version,created_at,updated_at) VALUES (?,?,?,?,?,4,1,?,?)")
  .run("Native_Article", "Native Article", "Native Article", REVID, JSON.stringify(nativeSeed), Date.now(), Date.now());
await harness.wpHtml.put(`wp:Native_Article:${REVID}`, WP_FIXTURE);
// The formalization reader: the golden fixture store (scripts/articles/fixtures),
// plus an article whose Wikipedia title the articles covers, for the summary box.
bindArticles(harness.env);
harness.db.prepare("INSERT INTO articles (slug,wikipedia_title,display_title,revid,annotations,schema_version,version,created_at,updated_at) VALUES (?,?,?,?,?,3,1,?,?)")
  .run("Widget_lemma", "Widget lemma", "Widget lemma", REVID, "[]", Date.now(), Date.now());
await harness.wpHtml.put(`wp:Widget_lemma:${REVID}`, WP_FIXTURE);
// An article whose body holds formulas in both shapes of MediaWiki's parse output.
harness.db.prepare("INSERT INTO articles (slug,wikipedia_title,display_title,revid,annotations,schema_version,version,created_at,updated_at) VALUES (?,?,?,?,?,3,1,?,?)")
  .run(FORMULA_SLUG, "Formula article", "Formula article", REVID, "[]", Date.now(), Date.now());
await harness.wpHtml.put(`wp:${FORMULA_SLUG}:${REVID}`, WP_FORMULA_FIXTURE);
// An article whose pinned revision carries the shapes the UX audit of 2026-12-02 found
// on /Abelian_group (B12): an image with no alt inside a link with no text of its own,
// Wikipedia's indentation <dl> of <dd>s with no <dt>, and an annotated range that
// covers the article's own links. e2e/wiki.spec.ts runs axe over it.
const A11Y_SLUG = "A11y_Article";
const A11Y_FIXTURE = [
  '<p>An <b>a11y group</b> is a <a href="/wiki/Group_(mathematics)">group</a> whose operation is commutative,',
  ' named after <a href="/wiki/Niels_Henrik_Abel">Abel</a>.</p>',
  '<p><a href="/wiki/File:Cyclic_group.svg"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==" width="1" height="1"></a></p>',
  "<h2>Properties</h2>",
  "<dl><dd>Every subgroup of an abelian group is normal.</dd></dl>",
  "<ul><li>one</li><li>two</li></ul>",
  "<p>The fundamental theorem of finite abelian groups classifies them completely.</p>",
].join("\n");
const A11Y_ANNOTATIONS = [
  {
    id: "cccccccccccc",
    status: "formalized",
    kind: "definition",
    label: "A11y group",
    provenance: "ai",
    anchor: { section: "(lead)", snippet: "group whose operation is commutative" },
    mathlib: { decl: "AddCommGroup", module: "Mathlib.Algebra.Group.Defs", match_kind: "exact" },
  },
];
harness.db.prepare("INSERT INTO articles (slug,wikipedia_title,display_title,revid,annotations,schema_version,version,created_at,updated_at) VALUES (?,?,?,?,?,3,1,?,?)")
  .run(A11Y_SLUG, "A11y group", "A11y group", REVID, JSON.stringify(A11Y_ANNOTATIONS), Date.now(), Date.now());
await harness.wpHtml.put(`wp:${A11Y_SLUG}:${REVID}`, A11Y_FIXTURE);

// The 404 page is a static asset the build copies from site/build_static_pages.py, so the
// Worker reaches it through the ASSETS binding and the harness serves the generator's own
// bytes (e2e/public-pages.spec.ts checks its shared header).
const notFoundPage = execFileSync(
  "python3",
  ["-I", "-B", "-c",
   "import sys; sys.path.insert(0, sys.argv[1]); import build_static_pages as b;"
   + " sys.stdout.buffer.write(b.NOT_FOUND_TEMPLATE.encode('utf-8'))",
   resolve(ROOT, "../site")],
  { encoding: "utf8", maxBuffer: 4 * 1024 * 1024 },
);
harness.env.ASSETS = {
  fetch: async (request: Request) =>
    new URL(request.url).pathname === "/404.html"
      ? new Response(notFoundPage, { headers: { "Content-Type": "text/html; charset=utf-8" } })
      : new Response("not found", { status: 404 }),
} as unknown as Env["ASSETS"];

const runtimeFetch = globalThis.fetch;
// Turnstile's siteverify, for the listeners given a secret (below), is answered here: a `tok-…`
// token passes once and any token seen before fails, as Cloudflare's single-use tokens do.
const TURNSTILE_SEEN = new Set<string>();
globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input instanceof Request ? input.url : input);
  if (url === "https://challenges.cloudflare.com/turnstile/v0/siteverify") {
    const token = new URLSearchParams(String(init?.body ?? "")).get("response") ?? "";
    const ok = token.startsWith("tok-") && !TURNSTILE_SEEN.has(token);
    TURNSTILE_SEEN.add(token);
    return Response.json(ok ? { success: true } : { success: false, "error-codes": ["timeout-or-duplicate"] });
  }
  throw new Error(`browser harness attempted an external fetch: ${url}`);
}) as typeof globalThis.fetch;

// better-auth only answers in oauth mode, so sign-out (e2e/sign-out.spec.ts) gets
// a second loopback listener: the same database and assets, the app in oauth mode.
// Its two /__e2e routes make and count session rows, which a spec cannot reach.
const OAUTH_PORT = PORT + 1;
const OAUTH_SECRET = "0123456789abcdef0123456789abcdef";
const oauthEnv: Env = {
  ...harness.env,
  AUTH_MODE: "oauth",
  BETTER_AUTH_SECRET: OAUTH_SECRET,
  BETTER_AUTH_URL: `http://${HOST}:${OAUTH_PORT}`,
};

async function createSession(): Promise<Response> {
  const token = `e2e-${crypto.randomUUID()}`;
  const now = Math.floor(Date.now() / 1000);
  harness.db
    .prepare(
      "INSERT INTO sessions (id, user_id, token, expires_at, ip_address, user_agent, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
    )
    .run(token, "u-human", token, now + 3600, "127.0.0.1", "playwright", now, now);
  return Response.json({ token, cookie: encodeURIComponent(`${token}.${await makeSignature(token, OAUTH_SECRET)}`) });
}

function sessionRows(token: string | null): Response {
  const row = harness.db.prepare("SELECT COUNT(*) AS n FROM sessions WHERE token = ?").get(token) as { n: number };
  return Response.json({ rows: row.n });
}

function oauthFetch(request: Request): Promise<Response> | Response {
  const url = new URL(request.url);
  if (url.pathname === "/__e2e/session") return createSession();
  if (url.pathname === "/__e2e/session-rows") return sessionRows(url.searchParams.get("token"));
  return fetch(request, oauthEnv);
}

async function fetch(request: Request, env: Env = harness.env): Promise<Response> {
  const pathname = new URL(request.url).pathname;
  const asset = SOURCE_ASSETS.get(pathname);
  if (asset) {
    return new Response(await readFile(asset.path), {
      headers: {
        "Cache-Control": "no-store",
        "Content-Type": asset.contentType,
        "X-Content-Type-Options": "nosniff",
      },
    });
  }
  if (pathname === "/brain") {
    return new Response(BRAIN_PAGE, {
      headers: { "Cache-Control": "no-store", "Content-Type": "text/html; charset=utf-8" },
    });
  }
  if (pathname === INERT_D3_PATH) {
    return new Response(INERT_D3, {
      headers: { "Cache-Control": "no-store", "Content-Type": "text/javascript; charset=utf-8" },
    });
  }
  if (pathname.startsWith("/assets/brain/")) return brainRelease.ASSETS.fetch(request);
  const generated = GENERATED_ASSET_FIXTURES.get(pathname);
  if (generated) {
    return new Response(generated.body, {
      headers: { "Cache-Control": "no-store", "Content-Type": generated.contentType },
    });
  }
  return app.fetch(request, env);
}

const server = serve({ fetch: (request) => fetch(request), hostname: HOST, port: PORT }, (info) => {
  console.log(`WikiLean browser harness listening on http://${HOST}:${info.port}`);
});
const oauthServer = serve({ fetch: oauthFetch, hostname: HOST, port: OAUTH_PORT }, (info) => {
  console.log(`WikiLean oauth-mode browser harness listening on http://${HOST}:${info.port}`);
});
// The articles article reader (e2e/articles.spec.ts): a third loopback listener, the same database
// and assets, with the golden store plus the Widget lemma's marked revision
// (test/helpers/articles.ts articlesReaderFiles), so the main listener keeps the card list.
const READER_PORT = PORT + 2;
// It also serves the Gizmo theorem (longReaderFiles), an article long enough for the panel's
// summary of the section in view to change as it scrolls; it is in no index shard, so /articles
// on this listener lists the same rows as the golden store.
const readerEnv: Env = { ...harness.env };
const readerFiles = articlesReaderFiles();
for (const [key, value] of longReaderFiles()) readerFiles.set(key, value);
// And the Matrix gizmo (matrixReaderFiles): a formula taller than its line inside a highlight.
for (const [key, value] of matrixReaderFiles()) readerFiles.set(key, value);
bindArticles(readerEnv, readerFiles);
const readerServer = serve({ fetch: (request) => fetch(request, readerEnv), hostname: HOST, port: READER_PORT }, (info) => {
  console.log(`WikiLean articles-reader browser harness listening on http://${HOST}:${info.port}`);
});

// The community coverage bundle (issue #173): a fourth loopback listener, the same database,
// serving the /2 store the overlay needs with the Gadget's covered theorem stripped of its
// sealed claim (test/helpers/articles.ts articlesBundleFiles) — two hasPart links and nothing
// saying they together state the passage, which is the shape the bundle form is for. The other
// listeners keep the committed /1 store, where no overlay form is offered at all.
const BUNDLE_PORT = PORT + 3;
const bundleEnv: Env = { ...harness.env };
bindArticles(bundleEnv, articlesBundleFiles());
const bundleServer = serve({ fetch: (request) => fetch(request, bundleEnv), hostname: HOST, port: BUNDLE_PORT }, (info) => {
  console.log(`WikiLean articles-bundle browser harness listening on http://${HOST}:${info.port}`);
});

// Phase 1 (e2e/articles.spec.ts, "statements"): a fifth loopback listener holding a store of
// ONE statement-only article and its marked revision (test/helpers/articles.ts
// articlesStatementReaderFiles), so the other listeners keep their located fixtures.
const STATEMENTS_PORT = PORT + 4;
const statementsEnv: Env = { ...harness.env };
bindArticles(statementsEnv, articlesStatementReaderFiles());
const statementsServer = serve({ fetch: (request) => fetch(request, statementsEnv), hostname: HOST, port: STATEMENTS_PORT }, (info) => {
  console.log(`WikiLean statements browser harness listening on http://${HOST}:${info.port}`);
});

// Phase 1's two halves joined (e2e/articles.spec.ts, "the built mixed store"): a sixth
// loopback listener over the store the PYTHON BUILDER writes — the record set beside the
// pipeline's sealed cut, with the cut's marked revision — committed at
// scripts/articles/fixtures/store-mixed and rebuilt byte for byte by the builder's own test.
// Every other listener serves a fixture written by hand in test/helpers/articles.ts.
const BUILT_PORT = PORT + 5;
const builtEnv: Env = { ...harness.env };
bindArticles(builtEnv, articlesBuiltMixedFiles());
const builtServer = serve({ fetch: (request) => fetch(request, builtEnv), hostname: HOST, port: BUILT_PORT }, (info) => {
  console.log(`WikiLean built-store browser harness listening on http://${HOST}:${info.port}`);
});

// The CC0 agreement with its Turnstile widget (e2e/articles.spec.ts, "the agreement in the form"):
// a seventh loopback listener over the statements store, with a site key and a secret, so the
// reader renders the widget and the server checks its token against the siteverify stand-in
// above. The spec answers the widget's script with a stub of its own; nothing leaves the machine.
const TURNSTILE_PORT = PORT + 6;
const turnstileEnv: Env = { ...harness.env, TURNSTILE_SITE_KEY: "1x00000000000000000000e2e", TURNSTILE_SECRET: "e2e-secret" };
bindArticles(turnstileEnv, articlesStatementReaderFiles());
const turnstileServer = serve({ fetch: (request) => fetch(request, turnstileEnv), hostname: HOST, port: TURNSTILE_PORT }, (info) => {
  console.log(`WikiLean turnstile browser harness listening on http://${HOST}:${info.port}`);
});

// The same for the bundle form (the agreement inside its fieldset): an eighth loopback listener
// over the bundle store, with the site key and the secret.
const BUNDLE_TURNSTILE_PORT = PORT + 7;
const bundleTurnstileEnv: Env = { ...turnstileEnv };
bindArticles(bundleTurnstileEnv, articlesBundleFiles());
const bundleTurnstileServer = serve({ fetch: (request) => fetch(request, bundleTurnstileEnv), hostname: HOST, port: BUNDLE_TURNSTILE_PORT }, (info) => {
  console.log(`WikiLean bundle turnstile browser harness listening on http://${HOST}:${info.port}`);
});

// A site key with no secret (e2e/articles.spec.ts, "a site key with no secret"): a ninth loopback
// listener over the statements store. The reader draws the widget and the server skips the check,
// as a deployment the maintainer has not yet given a secret does.
const NO_SECRET_PORT = PORT + 8;
const noSecretEnv: Env = { ...harness.env, TURNSTILE_SITE_KEY: "1x00000000000000000000e2e" };
bindArticles(noSecretEnv, articlesStatementReaderFiles());
const noSecretServer = serve({ fetch: (request) => fetch(request, noSecretEnv), hostname: HOST, port: NO_SECRET_PORT }, (info) => {
  console.log(`WikiLean no-secret turnstile browser harness listening on http://${HOST}:${info.port}`);
});

function shutdown(): void {
  oauthServer.close();
  noSecretServer.close();
  turnstileServer.close();
  bundleTurnstileServer.close();
  readerServer.close();
  bundleServer.close();
  statementsServer.close();
  builtServer.close();
  server.close(() => {
    globalThis.fetch = runtimeFetch;
    harness.db.close();
    process.exit(0);
  });
}

process.once("SIGINT", shutdown);
process.once("SIGTERM", shutdown);
