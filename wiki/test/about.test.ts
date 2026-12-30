// Public entry routes must stay usable without loading the graph or corpus.
import { describe, it, expect, vi } from "vitest";
import { setup, get, blockNetwork } from "./helpers/harness.js";
import { INSTALL_LINE, SURVEY_LINE } from "../src/home.js";
import { INSTALL_SCRIPT_URL } from "../src/index.js";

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
    expect(home).toContain('href="https://litgraph.jackmccarthy.org/">Open LitGraph</a>');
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
    await h.renderCache.put("page:home:v20", "old landing with a fixed example");
    await h.renderCache.put("page:about:v4", "old entry shell");
    const home = await (await get(h.env, "/")).text();
    expect(home).toContain("<!doctype html>");
    // Cache the absence of a store, not a visitor's chosen HTML.
    expect(h.renderCache.store.get("page:home:v21")).toBe("null");
    expect(await (await get(h.env, "/")).text()).toBe(home);
    const about = await (await get(h.env, "/about")).text();
    expect(about).toContain("<!doctype html>");
    expect(h.renderCache.store.get("page:about:v10")).toBe(about);
    expect(await (await get(h.env, "/about")).text()).toBe(about);
  });

  it("keeps sign-in, the reader, agents and the research notice; drops the old command list", async () => {
    const html = await (await get(setup().env, "/contribute")).text();
    for (const href of ["/login?returnTo=%2Fcontribute", "/login", "/agents", "/articles"]) expect(html).toContain(`href="${href}"`);
    expect(html).toContain("CC0 contribution agreement");
    expect(html).toContain("Full history and revert are still planned");
    expect(html).toContain("CONTRIBUTING.md#data--research-notice");
    // The one line replaces the hand-run sequence; that sequence stays in the guide.
    for (const gone of ["uv tool install", "wikilean login", "--enable-locate"]) expect(html).not.toContain(gone);
  });

  it("connects, surveys and then shows a provider-specific live command", async () => {
    const html = await (await get(setup().env, "/contribute")).text();
    const main = html.slice(html.indexOf("<main"), html.indexOf("</main>"));
    const steps = main.slice(main.indexOf('<ol class="steps">'), main.indexOf("</ol>"));
    expect(steps.match(/<li>/g)).toHaveLength(3);
    expect(steps).toContain('<a href="/login?returnTo=%2Fcontribute">Sign in</a>');
    expect(steps).toContain("press <b>Connect</b>");
    expect(steps).toContain("without model calls or submissions");
    expect(steps).toContain("submits public edits");
    expect(steps).toContain("Ctrl-C");
    const commands = [...steps.matchAll(/<pre tabindex="0"><code>([\s\S]*?)<\/code><\/pre>/g)].map((m) => m[1]);
    expect(commands[0]).toContain("https://<wbr>wikilean.jackmccarthy.org");
    expect(INSTALL_LINE).toBe("curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh");
    expect(SURVEY_LINE).toBe("wikilean-agent work --dry-run");
    expect(commands.map((c) => c.replace(/<[^>]+>/g, ""))).toEqual([
      INSTALL_LINE, SURVEY_LINE,
      "wikilean-agent work --loop --agent codex",
      "wikilean-agent work --loop --agent claude",
      "wikilean-agent work --loop --agent ollama --model NAME",
      "wikilean-agent work --loop --agent command --command /path/to/adapter",
    ]);
    for (const text of ["codex login", "claude auth login", "ollama list", "wikilean-agent start --paste",
      "wikilean-agent status", "--preview --only review", "select a passage", "Confirm, report or add a link"]) {
      expect(main).toContain(text);
    }
    for (const file of ["install.sh", "AGENT.md", "AGENT.md#custom-adapters"]) {
      expect(main).toContain(`href="https://github.com/Deicyde/WikiLean/blob/main/worker/${file}"`);
    }
  });

  it("serves /install.sh as a redirect to the script on main", async () => {
    const h = setup();
    const res = await get(h.env, "/install.sh");
    expect(res.status).toBe(302);
    expect(res.headers.get("Location")).toBe("https://raw.githubusercontent.com/Deicyde/WikiLean/main/worker/install.sh");
    expect(INSTALL_SCRIPT_URL).toBe(res.headers.get("Location"));
  });
});
