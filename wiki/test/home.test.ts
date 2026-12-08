import { describe, it, expect } from "vitest";
import { SITEMAP_MAX_READER_PAGES, SITEMAP_MAX_URLS, sitemapXml } from "../src/home.js";
import { computeCounts } from "../scripts/backfill-counts.js";

describe("sitemapXml", () => {
  // The old /:slug pages left the sitemap with Jack's decision of 2026-12-02 (the UX
  // audit's item 8); the reader's pages took their place. The rows are still what
  // dates the homepage.
  it("emits a standard urlset of the reader's pages, with the homepage dated by the rows", () => {
    const xml = sitemapXml([
      { slug: "Zorn_lemma", updatedAt: Date.UTC(2026, 5, 11) },
      { slug: "Abelian_group", updatedAt: Date.UTC(2026, 0, 2) },
    ], [{ href: "/articles/23538/Probability_interpretations" }]);
    expect(xml.startsWith('<?xml version="1.0" encoding="UTF-8"?>\n')).toBe(true);
    expect(xml).toContain('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">');
    expect(xml).toContain(
      "<url><loc>https://wikilean.jackmccarthy.org/articles</loc><priority>0.8</priority></url>",
    );
    expect(xml).toContain(
      "<url><loc>https://wikilean.jackmccarthy.org/articles/23538/Probability_interpretations</loc><priority>0.7</priority></url>",
    );
    expect(xml).not.toContain("/Abelian_group<");
    expect(xml).not.toContain("/Zorn_lemma<");
    expect(xml.trimEnd().endsWith("</urlset>")).toBe(true);
    // Homepage root is listed first at top priority (brand-query target),
    // lastmod tracking the most recently updated article.
    expect(xml).toContain(
      "<url><loc>https://wikilean.jackmccarthy.org/</loc><lastmod>2026-06-11</lastmod><priority>1.0</priority></url>",
    );
    expect(xml.indexOf("<loc>https://wikilean.jackmccarthy.org/</loc>")).toBeLessThan(
      xml.indexOf("/articles<"),
    );
  });

  it("escapes a reader page's path in <loc>", () => {
    // W3 fix #10: the path is XML-escaped (articlesHref percent-encodes the slug).
    const xml = sitemapXml([], [{ href: "/articles/1/A&B" }]);
    expect(xml).toContain("<loc>https://wikilean.jackmccarthy.org/articles/1/A&amp;B</loc>");
    expect(xml).not.toContain("/A&B<");
  });

  it("still lists the homepage root and the flagships with no pages at all", () => {
    const xml = sitemapXml([]);
    // No articles, but the homepage + flagship static pages always exist —
    // root first with no lastmod, then the flagships at 0.8.
    expect(xml).toContain(
      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
        "  <url><loc>https://wikilean.jackmccarthy.org/</loc><priority>1.0</priority></url>\n" +
        "  <url><loc>https://wikilean.jackmccarthy.org/articles</loc><priority>0.8</priority></url>\n" +
        "  <url><loc>https://wikilean.jackmccarthy.org/brain</loc><priority>0.8</priority></url>\n" +
        "  <url><loc>https://wikilean.jackmccarthy.org/mcp</loc><priority>0.8</priority></url>\n" +
        "  <url><loc>https://wikilean.jackmccarthy.org/concepts</loc><priority>0.8</priority></url>\n" +
        "  <url><loc>https://wikilean.jackmccarthy.org/about</loc><priority>0.8</priority></url>\n" +
        "</urlset>",
    );
  });

  it("stops at the protocol's 50,000 URLs, keeping the homepage, the flagships and the first reader pages", () => {
    const pages = Array.from({ length: SITEMAP_MAX_URLS + 10 }, (_, i) => ({ href: `/articles/${i + 1}/P` }));
    const xml = sitemapXml([], pages);
    expect(xml.match(/<url>/g)?.length).toBe(SITEMAP_MAX_URLS);
    expect(xml).toContain("<loc>https://wikilean.jackmccarthy.org/</loc>");
    expect(xml).toContain("<loc>https://wikilean.jackmccarthy.org/about</loc>");
    expect(xml).toContain(`/articles/${SITEMAP_MAX_READER_PAGES}/P</loc>`);
    expect(xml).not.toContain(`/articles/${SITEMAP_MAX_READER_PAGES + 1}/P</loc>`);
    expect(xml.trimEnd().endsWith("</urlset>")).toBe(true);
    // Exactly at the cap nothing is dropped.
    const full = sitemapXml([], pages.slice(0, SITEMAP_MAX_READER_PAGES));
    expect(full.match(/<url>/g)?.length).toBe(SITEMAP_MAX_URLS);
  });
});

describe("computeCounts (backfill-counts, D-C5)", () => {
  it("counts by status and excludes rejected tombstones", () => {
    expect(
      computeCounts([
        { status: "formalized" },
        { status: "formalized" },
        { status: "partial" },
        { status: "not_formalized" },
        { status: "rejected" }, // human veto — excluded
        { status: "something_else" }, // unknown — excluded
        {},
      ]),
    ).toEqual({ n_formalized: 2, n_partial: 1, n_not_formalized: 1 });
  });

  it("returns zeros for an empty array", () => {
    expect(computeCounts([])).toEqual({ n_formalized: 0, n_partial: 0, n_not_formalized: 0 });
  });
});
