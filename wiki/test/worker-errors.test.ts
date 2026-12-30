// Roadmap 1.4: the handled errors that still answer 200 log at error level. Each is caught,
// so its request or cron run succeeds; each logs with console.error, not console.log, in the
// JSON shape it always had, pinned here byte for byte. wrangler.jsonc turns Workers Issues on
// (pinned with the config's other pins in articles-binding.test.ts).

import { afterEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { scheduled } from "../src/drift.js";
import { articlesReaderFiles, bindArticles, readerHtml, WIDGET_PAGEID } from "./helpers/articles.js";
import { blockNetwork, get, setup, SLUG, WP_FIXTURE } from "./helpers/harness.js";

blockNetwork();

// The lines one console method was given for `event`, as logged.
function lines(spy: MockInstance<typeof console.log>, event: string): string[] {
  return spy.mock.calls.map((call) => String(call[0])).filter((line) => line.includes(`"event":"${event}"`));
}

function consoleSpies() {
  return {
    error: vi.spyOn(console, "error").mockImplementation(() => {}),
    log: vi.spyOn(console, "log").mockImplementation(() => {}),
  };
}

// A bucket whose every read fails, as R2 does when it is down.
const r2Down = () => ({ get: async () => { throw new Error("R2 down"); } });

describe("handled errors that still answer 200 log at error level", () => {
  afterEach(() => vi.restoreAllMocks());

  it("drift_error: the cron run survives a failed MediaWiki batch", async () => {
    const h = setup();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("", { status: 503 }));
    const { error, log } = consoleSpies();
    await scheduled({} as ScheduledController, h.env, {} as ExecutionContext);
    expect(lines(error, "drift_error")).toEqual([
      JSON.stringify({ event: "drift_error", msg: "Error: MediaWiki HTTP 503", cursor: null }),
    ]);
    expect(lines(log, "drift_error")).toEqual([]);
  });

  it("render-null-revid: an article row without a revid still renders", async () => {
    const h = setup();
    h.db.prepare("UPDATE articles SET revid = NULL WHERE slug = ?").run(SLUG);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ parse: { text: WP_FIXTURE, revid: 4242 } })));
    const { error, log } = consoleSpies();
    expect((await get(h.env, `/${SLUG}`)).status).toBe(200);
    expect(lines(error, "render-null-revid")).toEqual([
      JSON.stringify({ event: "render-null-revid", slug: SLUG, resolved_revid: 4242 }),
    ]);
    expect(lines(log, "render-null-revid")).toEqual([]);
  });

  it("articles-reader-mismatch: a marked revision with other bytes than the view names leaves the card list", async () => {
    const h = setup();
    bindArticles(h.env, articlesReaderFiles({ html: readerHtml().replace("widget lemma", "gadget lemma") }));
    const { error, log } = consoleSpies();
    const res = await get(h.env, `/articles/${WIDGET_PAGEID}/Widget_lemma`);
    expect(res.status).toBe(200);
    const html = await res.text();
    expect(html).not.toContain('id="articles-reader"');
    expect(html).toContain('<main class="wl-articles" id="articles-article"');
    expect(lines(error, "articles-reader-mismatch")).toEqual([
      JSON.stringify({ event: "articles-reader-mismatch", pageid: WIDGET_PAGEID }),
    ]);
    expect(lines(log, "articles-reader-mismatch")).toEqual([]);
  });

  it("articles-box-error: a store that cannot be read leaves an article page without its box", async () => {
    const h = setup();
    (h.env as unknown as { ARTICLES: unknown }).ARTICLES = r2Down();
    const { error, log } = consoleSpies();
    const res = await get(h.env, `/${SLUG}`);
    expect(res.status).toBe(200);
    expect(await res.text()).not.toContain("wl-articles-box");
    expect(lines(error, "articles-box-error")).toEqual([
      JSON.stringify({ event: "articles-box-error", msg: "Error: R2 down" }),
    ]);
    expect(lines(log, "articles-box-error")).toEqual([]);
  });

  it("articles-example-error: a store that cannot be read leaves the home page without its example", async () => {
    const h = setup();
    (h.env as unknown as { ARTICLES: unknown }).ARTICLES = r2Down();
    const { error, log } = consoleSpies();
    const res = await get(h.env, "/");
    expect(res.status).toBe(200);
    expect(await res.text()).not.toContain('<section class="example"');
    expect(lines(error, "articles-example-error")).toEqual([
      JSON.stringify({ event: "articles-example-error", msg: "Error: R2 down" }),
    ]);
    expect(lines(log, "articles-example-error")).toEqual([]);
  });
});
