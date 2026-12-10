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
    for (const [path, key] of [["/", "page:home:v19"], ["/about", "page:about:v9"]]) {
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
    expect(html).toContain('<a href="https://github.com/Deicyde/WikiLean/blob/main/docs/INTAKE.md#submit-from-your-laptop">submit from your laptop</a>');
    // A review or tag round gets no receipt; only a work package's intake does (worker/README.md
    // "What a round does", docs/START-CONTRIBUTING.md section 3).
    expect(html).toContain("<b>See what it did.</b> A review or tag edit is live at once (<code>wikilean journal</code> lists it); " +
      "a package returns a validation receipt, and accepted results await publication.");
    expect(html).not.toContain("Get a receipt");
    expect(html).toContain("full history and revert are still planned");
    expect(html).toContain("CONTRIBUTING.md#data--research-notice");
  });

  // Agents first (the maintainer, 2026-12-10: "most people are probably going to contribute
  // with agents so this should be at the top"): the agent section leads, its four steps carry
  // the CLI's own commands (worker/README.md, docs/START-CONTRIBUTING.md), and the page is short.
  it("leads with the agent path, in four steps with the CLI's exact commands", async () => {
    const html = await (await get(setup().env, "/contribute")).text();
    const main = html.slice(html.indexOf("<main"), html.indexOf("</main>"));
    const headings = [...main.matchAll(/<h2>([^<]*)<\/h2>/g)].map((m) => m[1]);
    expect(headings).toEqual(["Contribute with an agent", "Check or add a link by hand", "What you are sharing"]);
    const steps = main.slice(main.indexOf('<ol class="steps">'), main.indexOf("</ol>"));
    expect(steps.match(/<li>/g)).toHaveLength(4);
    const commands = [...main.matchAll(/<pre tabindex="0"><code>([^<]*)<\/code><\/pre>/g)].flatMap((m) => m[1].split("\n"));
    expect(commands).toEqual([
      'uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"',
      "wikilean login",
      "wikilean doctor",
      "wikilean work --dry-run",
      "wikilean work",
      "wikilean work --unit locate --enable-locate",
    ]);
    for (const href of ["/agents", "https://github.com/Deicyde/WikiLean/blob/main/docs/START-CONTRIBUTING.md"]) {
      expect(steps + main, href).toContain(`href="${href}"`);
    }
    // A round's model call runs on the contributor's Claude Code login: the child gets no API key
    // (worker/wikilean/model.py CLAUDE_ENV_KEYS); only the locate unit may keep one.
    expect(steps).toContain("<b>Run a round</b> with your own Claude Code login, under your plan’s limits: check, preview, then send.");
    // Its setup is the contributor guide's section 3, linked from those words.
    expect(steps).toContain('For a work package, <a href="https://github.com/Deicyde/WikiLean/blob/main/docs/START-CONTRIBUTING.md#3-run-the-whole-locate-pipeline-on-your-machine--open">set up the locate unit</a> (it can use an API key if you opt in), then:');
    expect(steps).not.toMatch(/plan or API key/);
    // By hand: a passage's one control, whatever it is called on that passage (Add the first…,
    // Confirm or report…), not a button only some passages have.
    expect(main).toContain("select a passage, then open its one control to confirm, report or add a link.");
    // About 150 visible words, commands, headings and the copy script aside.
    const words = main.replace(/<pre[^>]*>[\s\S]*?<\/pre>|<h[12]>[^<]*<\/h[12]>|<script>[\s\S]*?<\/script>/g, " ").replace(/<[^>]+>/g, " ").split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w));
    expect(words.length).toBeLessThan(160);
  });
});
