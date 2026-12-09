// Public entry routes must stay usable without loading the graph or corpus.
import { describe, it, expect, vi } from "vitest";
import { setup, get, blockNetwork } from "./helpers/harness.js";

blockNetwork();

describe("public entry pages", () => {
  for (const path of ["/", "/about", "/contribute"]) {
    it(`${path} serves primary navigation and licensing without D1 reads`, async () => {
      const h = setup();
      const query = vi.spyOn(h.env.DB, "prepare");
      const response = await get(h.env, path);
      expect(response.status).toBe(200);
      const html = await response.text();
      for (const href of ["/articles", "https://litgraph.jackmccarthy.org/", "/contribute", "/about"]) {
        expect(html).toContain(`href="${href}"`);
      }
      expect(html).toContain("https://creativecommons.org/licenses/by-sa/4.0/");
      expect(html).toContain("https://creativecommons.org/publicdomain/zero/1.0/");
      expect(html).not.toContain("<iframe");
      expect(query).not.toHaveBeenCalled();
    });
  }

  // The maintainer's decision of 2026-12-09: the home and About pages point at LitGraph,
  // in the same tab, where they pointed at the Brain. The About page's developer links
  // (the Brain API, the MCP tools, the concept dataset) are unchanged in this phase.
  it("the home and About pages point at LitGraph, not the Brain", async () => {
    const h = setup();
    const home = await (await get(h.env, "/")).text();
    expect(home).toContain('<section><h2>See the whole graph</h2><p>LitGraph joins WikiLean’s links with papers, Lean libraries, ' +
      'reference databases and Wikidata in one graph.</p><a href="https://litgraph.jackmccarthy.org/">Open LitGraph →</a></section>');
    expect(home).not.toContain("Explore the connections");
    expect(home).not.toContain('href="/brain"');
    const about = await (await get(h.env, "/about")).text();
    expect(about).toContain('WikiLean’s links feed <a href="https://litgraph.jackmccarthy.org/">LitGraph</a>, ' +
      "which joins them with papers, reference databases and Wikidata.</p>");
    expect(about).not.toContain("brings those connections together");
    expect(about).not.toContain('href="/brain"');
    expect(about).toContain('<a href="/brain/api">Brain API</a>');
    for (const html of [home, about]) expect(html).not.toMatch(/href="https:\/\/litgraph[^"]*"[^>]*target=/);
  });

  it("replaces cached landing and About pages from the retired workflow", async () => {
    const h = setup();
    await h.renderCache.put("page:home:v12", "old landing without the example");
    await h.renderCache.put("page:about:v4", "old entry shell");
    for (const [path, key] of [["/", "page:home:v18"], ["/about", "page:about:v8"]]) {
      const first = await (await get(h.env, path)).text();
      expect(first).toContain("<!doctype html>");
      expect(h.renderCache.store.get(key)).toBe(first);
      expect(await (await get(h.env, path)).text()).toBe(first);
    }
  });

  it("distinguishes direct submission and validation from publication", async () => {
    const html = await (await get(setup().env, "/contribute")).text();
    for (const href of ["/login", "/agents", "/articles"]) expect(html).toContain(`href="${href}"`);
    expect(html).toContain("CC0 contribution agreement");
    expect(html).toContain("submit a sealed pipeline result directly");
    expect(html).toContain("accepted submissions await publication");
    expect(html).toContain("Full tag history, diffs, and revert are still planned");
    expect(html).toContain("CONTRIBUTING.md#data--research-notice");
  });
});
