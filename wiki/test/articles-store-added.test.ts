// The Worker over a store an ADD wrote: the intake container's publish pass adds an accepted
// statement set to the live store with scripts/articles/add_to_store.py, from the store's own
// objects and the sealed set, with no builder inputs. This file binds the committed result of
// that add on the record set's golden store (scripts/articles/fixtures/store-added, held by
// scripts/articles/test_add_to_store.py to the add and to a full build, byte for byte) and says
// what a reader sees: the list, the article page, /api/articles/current and the summary box on
// an old page, with not_checked on its own and never folded into not_formalized.

import { describe, it, expect } from "vitest";
import { setup, get, type Harness } from "./helpers/harness.js";
import { articlesBuiltAddedFiles, articlesFixtureFiles, bindArticles, BUILT_CUT_PAGEID, BUILT_CUT_PATH } from "./helpers/articles.js";
import { SLUG } from "./helpers/fixture.js";

const jsonOf = async (res: Response): Promise<any> => res.json();

function added(): Harness {
  const h = setup();
  bindArticles(h.env, articlesBuiltAddedFiles());
  return h;
}

describe("the Worker over a store an add wrote", () => {
  it("lists the added article with its statements not checked, and the build's totals apart", async () => {
    const h = added();
    const html = await (await get(h.env, "/articles")).text();
    const row = html.slice(html.indexOf('data-title="sprocket bundle"'),
      html.indexOf("</tr>", html.indexOf('data-title="sprocket bundle"')));
    expect(row).toContain('<td class="num">0 of 4 checked</td>');
    expect(row).toContain('data-not-checked="4"');
    expect(html).toContain("<p>4 articles · 12 passages (6 checked, 6 not checked yet) · 7 Lean locations · 1 related declaration</p>");
    expect(html).toContain('>Not formalized <span class="articles-n">1</span></span>');
  });

  it("serves the added article's page as a cut article, with no marked revision", async () => {
    const h = added();
    const res = await get(h.env, BUILT_CUT_PATH);
    expect(res.status).toBe(200);
    const html = await res.text();
    expect(html).toContain('<p class="articles-counts" id="articles-counts"><b>4 statements</b>' +
      '<span class="articles-dot" aria-hidden="true">·</span>' +
      '<span class="articles-mini" data-status="not_checked"><span class="articles-ico" aria-hidden="true">○</span>none checked yet</span></p>');
    expect(html).toContain("Not checked yet — no library has been searched for this statement.");
    expect(html).not.toMatch(/data-status="not_formalized"[^>]*>[^<]*[1-9]/);
    const view = await jsonOf(await get(h.env, `/api/articles/article/${BUILT_CUT_PAGEID}`));
    expect(view).toEqual(JSON.parse(articlesBuiltAddedFiles().get(`articles/v1/articles/${BUILT_CUT_PAGEID}.json`)!));
    expect(view.checked).toBe(false);
    expect(view.summary.by_status).toMatchObject({ not_checked: 4, not_formalized: 0 });
  });

  it("answers /api/articles/current with the added build's current.json, the set among its sets", async () => {
    const h = added();
    const res = await get(h.env, "/api/articles/current");
    expect(res.status).toBe(200);
    const stored = articlesBuiltAddedFiles().get("articles/v1/current.json")!;
    const current = await jsonOf(res);
    expect(current).toEqual(JSON.parse(stored));
    expect(current.counts.by_status).toMatchObject({ not_checked: 6, not_formalized: 1 });
    expect(current.record_sets.map((s: any) => s.set_id)).toEqual(["fixture-set", "pipeline-statement-fixture"]);
    expect(current.index.entries).toBe(4);
  });

  it("gives an old page whose title the added article covers its summary box, cut and not checked", async () => {
    const h = added();
    h.db.prepare("UPDATE articles SET wikipedia_title = 'Sprocket_bundle' WHERE slug = ?").run(SLUG);
    const html = await (await get(h.env, `/${SLUG}`)).text();
    expect(html).toContain('<aside class="wl-articles-box" aria-label="Formalization">');
    expect(html).toContain("WikiLean cut 4 statements from Wikipedia revision 3006, none checked against a Lean library yet.");
    const box = html.slice(html.indexOf('<aside class="wl-articles-box"'), html.indexOf("</aside>"));
    expect(box).not.toMatch(/not formalized/);
  });

  it("leaves the located articles' pages exactly as the store before the add served them", async () => {
    const before = setup();
    bindArticles(before.env, articlesFixtureFiles());
    const h = added();
    for (const path of ["/articles/1001/Widget_lemma", "/articles/1003/Gadget_(mathematics)"]) {
      expect(await (await get(h.env, path)).text(), path).toBe(await (await get(before.env, path)).text());
    }
  });
});
