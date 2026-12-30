// The site navigation and the formalization reader at /articles (docs/ARTICLES.md
// section 14, item 8, and "The rename"). Pins: the header of every Worker page that
// carries the site's navigation links /articles exactly once, labelled "Articles" and
// before LitGraph, which took the Brain's place on 2026-12-09 (the order the reader's
// own header has), and links the Brain no more; the
// pages the rename moved to a new cache key carry the link in their cached bytes and
// left nothing under the old key; and /api/articles, whose bytes did not change, keeps
// its key, while the sitemap drops /articles, which now asks not to be indexed.

import { describe, expect, it } from "vitest";
import { blockNetwork, get, setup, SLUG } from "./helpers/harness.js";

blockNetwork();

// One page from each shell the header comes from, with a user who may see it.
// /articles is not here: it is the reader's own shell (test/articles.test.ts).
const PAGES: Array<{ path: string; user?: string }> = [
  { path: `/${SLUG}` }, // engine/page.ts
  { path: "/" }, // home.ts landingPage
  { path: "/contribute" },
  { path: "/about" }, // home.ts aboutPage
  { path: "/stats" }, // pages.ts shell, and the pages below
  { path: "/recent-changes" },
  { path: `/${SLUG}/history` },
  { path: `/${SLUG}/diff/1/1` },
  { path: "/u/u-human" },
  { path: "/flags", user: "u-patroller" },
  { path: "/proposals", user: "u-patroller" },
  { path: "/wikifunctions" }, // wikifunctions.ts
  { path: "/wikifunctions/verify" }, // wikifunctions-verify.ts
];

const ARTICLES_HREF = /<a (?:class="wl-navlink" )?href="\/articles">Articles<\/a>/g;
const LITGRAPH_HREF = /<a class="wl-navlink" href="https:\/\/litgraph\.jackmccarthy\.org\/">LitGraph<\/a>/g;

function header(html: string): string {
  const start = html.indexOf('<header class="wl-header"');
  expect(start, "the page has the site header").toBeGreaterThanOrEqual(0);
  const end = html.indexOf("</header>", start);
  expect(end).toBeGreaterThan(start);
  return html.slice(start, end);
}

describe("the site navigation", () => {
  for (const { path, user } of PAGES) {
    it(`links /articles once from the header of ${path}`, async () => {
      const h = setup();
      const res = await get(h.env, path, user ? { user } : {});
      expect(res.status).toBe(200);
      const head = header(await res.text());
      expect(head.match(ARTICLES_HREF)).toHaveLength(1);
      // Nothing links the reader under its old path any more.
      expect(head).not.toContain('href="/atlas"');
      const articles = head.search(ARTICLES_HREF);
      expect(head.match(LITGRAPH_HREF)).toHaveLength(1);
      expect(articles).toBeLessThan(head.search(LITGRAPH_HREF));
      expect(head).not.toContain('href="/brain"');
      expect(head).not.toContain("aria-current=\"page\">LitGraph");
      // A "·" between links keeps a space on each side ("Brain · Recent changes").
      expect(head.replace(/<[^>]*>/g, "")).not.toMatch(/\S·|·\S/);
    });
  }
});

describe("the cached pages", () => {
  // 2026-12-09: every page that carries the nav moved again when LitGraph took the Brain's
  // place; /api/articles and the sitemap carry no nav, so their bytes and keys stay.
  it("each moved to a new key, and its cached bytes carry the links", async () => {
    const h = setup();
    const moved: Array<[path: string, key: string, before: string[]]> = [
      [`/${SLUG}`, `render:v28:${SLUG}:1`, ["render:v26:", "render:v27:"]],
      ["/about", "page:about:v10", ["page:about:v8", "page:about:v9"]],
      ["/stats", "page:stats:v14", ["page:stats:v12", "page:stats:v13"]],
      ["/wikifunctions", "page:wikifunctions:v7", ["page:wikifunctions:v6"]],
      ["/wikifunctions/verify", "page:wikifunctions-verify:v7", ["page:wikifunctions-verify:v6"]],
    ];
    for (const [path, key, before] of moved) {
      expect((await get(h.env, path)).status, path).toBe(200);
      const cached = h.renderCache.store.get(key);
      expect(cached, key).toBeDefined();
      expect(header(cached!).match(ARTICLES_HREF), key).toHaveLength(1);
      expect(header(cached!).match(LITGRAPH_HREF), key).toHaveLength(1);
      const keys = [...h.renderCache.store.keys()];
      for (const prefix of before) expect(keys.some((k) => k.startsWith(prefix)), prefix).toBe(false);
    }
  });

  it("the homepage caches data only and always renders the current navigation", async () => {
    const h = setup();
    for (let visit = 0; visit < 2; visit++) {
      const head = header(await (await get(h.env, "/")).text());
      expect(head.match(ARTICLES_HREF)).toHaveLength(1);
      expect(head.match(LITGRAPH_HREF)).toHaveLength(1);
    }
    expect([...h.renderCache.store.keys()].filter((k) => k.startsWith("page:home:"))).toEqual(["page:home:v21"]);
  });

  it("the old /articles directory key is retired and nothing writes it", async () => {
    const h = setup();
    for (const path of ["/", "/about", "/stats", `/${SLUG}`]) await get(h.env, path);
    const keys = [...h.renderCache.store.keys()];
    expect(keys.some((k) => k.startsWith("page:articles:"))).toBe(false);
  });

  // Jack's decision of 2026-12-02 (the UX audit's item 8): /articles and its reader pages are
  // what the site offers a search engine, so the sitemap lists /articles (v6); v7 caps
  // the reader section at the protocol's 50,000 URLs.
  it("the article index keeps its key, and the sitemap lists /articles", async () => {
    const h = setup();
    expect((await get(h.env, "/api/articles")).status).toBe(200);
    const sitemap = await get(h.env, "/sitemap.xml");
    expect(sitemap.status).toBe(200);
    expect(h.renderCache.store.has("page:articles-index:v1")).toBe(true);
    expect(h.renderCache.store.has("page:sitemap:v7")).toBe(true);
    const xml = await sitemap.text();
    expect(xml).toContain("<loc>https://wikilean.jackmccarthy.org/articles</loc>");
    expect(xml).not.toContain("/atlas");
  });
});
