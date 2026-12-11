// Public entry routes must stay usable without loading the graph or corpus.
import { describe, it, expect, vi } from "vitest";
import { setup, get, blockNetwork } from "./helpers/harness.js";
import { EXTRA_LINES, INSTALL_LINE, LOOP_LINE } from "../src/home.js";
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

  it("keeps sign-in, the reader, agents and the research notice; drops the old command list", async () => {
    const html = await (await get(setup().env, "/contribute")).text();
    for (const href of ["/login?returnTo=%2Fcontribute", "/login", "/agents", "/articles"]) expect(html).toContain(`href="${href}"`);
    expect(html).toContain("CC0 contribution agreement");
    expect(html).toContain("full history and revert are still planned");
    expect(html).toContain("CONTRIBUTING.md#data--research-notice");
    // The one line replaces the hand-run sequence; that sequence stays in the guide.
    for (const gone of ["uv tool install", "wikilean login", "--enable-locate"]) expect(html).not.toContain(gone);
  });

  // "Make it really easy for anyone to start contributing" (the maintainer), and "a single command
  // they can run? Or like 2/3 at most?": sign in, paste one line (`wikilean start`,
  // worker/wikilean/start.py, asks the rest), then `wikilean work --loop`. The page stays short.
  it("leads with sign-in and the two commands, then the extras and a few short facts", async () => {
    const html = await (await get(setup().env, "/contribute")).text();
    const main = html.slice(html.indexOf("<main"), html.indexOf("</main>"));
    const headings = [...main.matchAll(/<h2>([^<]*)<\/h2>/g)].map((m) => m[1]);
    expect(headings).toEqual(["Contribute with your own Claude", "Check or add a link by hand", "What you are sharing"]);
    const steps = main.slice(main.indexOf('<ol class="steps">'), main.indexOf("</ol>"));
    expect(steps.match(/<li>/g)).toHaveLength(3);
    expect(steps).toContain('<li><a href="/login?returnTo=%2Fcontribute">Sign in</a>.</li>');
    const commands = [...main.matchAll(/<pre tabindex="0"><code>([\s\S]*?)<\/code><\/pre>/g)].map((m) => m[1]);
    expect(commands.map((c) => c.replace("<wbr>", ""))).toEqual([INSTALL_LINE, LOOP_LINE, EXTRA_LINES]);
    expect(LOOP_LINE).toBe("wikilean work --loop");
    expect(steps).toContain("<li>Contribute until you press Ctrl-C:");
    // At 390 px the line may break after "https://" and nowhere inside the host name.
    expect(commands[0]).toContain("https://<wbr>wikilean.jackmccarthy.org");
    expect(INSTALL_LINE).toBe("curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh");
    expect(main).toContain("Paste this into a terminal; it installs <code>wikilean</code>, connects your account and sets up:");
    // The extras, below the two commands, in one block of several lines (so no Copy button).
    expect(EXTRA_LINES.split("\n").map((line) => line.split("#")[0].trim())).toEqual(["wikilean", "wikilean work", "wikilean work --loop --only extract"]);
    expect(main.indexOf("Then, as you like:")).toBeGreaterThan(main.indexOf("</ol>"));
    expect(main).toContain("You need macOS or Linux, git (on a Mac, Apple’s command-line tools) and <a href=\"https://claude.com/claude-code\">Claude Code</a> on your own plan.");
    // What a round is, in the order `wikilean work` tries its units: extraction when a package waits, then a link.
    expect(main).toContain("Each round, your Claude cuts a few articles into their statements or, when none wait, re-checks a link.");
    for (const href of ["https://github.com/Deicyde/WikiLean/blob/main/worker/install.sh",
      "https://github.com/Deicyde/WikiLean/blob/main/docs/START-CONTRIBUTING.md#3-run-the-whole-locate-pipeline-on-your-machine--open"]) {
      expect(main, href).toContain(`href="${href}"`);
    }
    expect(main).toContain("Prefer to look first?");
    // By hand: a passage's one control, whatever it is called on that passage.
    expect(main).toContain("select a passage, then open its one control to confirm, report or add a link.");
    // At most the 156 visible words the agents-first page had; commands, headings and the copy script aside.
    const words = main.replace(/<pre[^>]*>[\s\S]*?<\/pre>|<h[12]>[^<]*<\/h[12]>|<script>[\s\S]*?<\/script>/g, " ").replace(/<[^>]+>/g, " ").split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w));
    expect(words.length).toBeLessThanOrEqual(140);
  });

  it("serves /install.sh as a redirect to the script on main", async () => {
    const h = setup();
    const res = await get(h.env, "/install.sh");
    expect(res.status).toBe(302);
    expect(res.headers.get("Location")).toBe("https://raw.githubusercontent.com/Deicyde/WikiLean/main/worker/install.sh");
    expect(INSTALL_SCRIPT_URL).toBe(res.headers.get("Location"));
  });
});
