// What the pages say once a store holds a record set added after its build. The audit, the
// runs, the signatures and the build date are about the build's own record sets, and a set
// added later brings none of them, so each line that says one names the sets it covers, one
// line says what the later sets lack, and an article of a later set claims neither. A store
// with no later set keeps every line as it was.

import { describe, it, expect } from "vitest";
import { setup, get } from "./helpers/harness.js";
import {
  articlesBuiltAddedFiles, bindArticles, BUILT_CUT_PAGEID, BUILT_CUT_PATH, fixtureArticle, WIDGET_PAGEID,
} from "./helpers/articles.js";
import { UNMEASURED, NOT_AUDITED } from "../src/articles-render.js";

const CURRENT = "articles/v1/current.json";
const articleKey = (pageid: number) => `articles/v1/articles/${pageid}.json`;
const LATER_CREATED = "2026-12-25T00:00:00Z";
const LATER_SEAL = "e".repeat(64);

const run = (run_id: string, mode: string, started: string, harvested: string) => ({
  run_id, mode, model: "model-x", model_name: "Model X", reviewer_model: "model-r", reviewer_model_name: "Model R",
  operator: "alice", started, harvested, skill_commit: "3bceabcee0724ffdf50ce65dde3ab10048c72cba",
});
const INVENTORY = run("inv-fx", "locate-inventory", "2026-10-15T01:00:00Z", "2026-10-15T02:00:00Z");
const LOCATE_A = run("loc-fx-a", "locate", "2026-10-16T01:00:00Z", "2026-10-16T02:00:00Z");
const LOCATE_B = run("loc-fx-b", "locate", "2026-10-16T03:00:00Z", "2026-10-16T04:00:00Z");
const CHALLENGE = {
  ...run("chal-fx", "locate-challenge", "2026-10-17T01:00:00Z", "2026-10-17T02:00:00Z"),
  sampling: { seed: 0, sample_rate: 0.2, strong_sample_rate: 0.5, absence_sample_rate: 0.25 },
};
const AUDIT = {
  run_id: "audit-fx", operator: "alice", started: "2026-10-18T02:44:00Z", ended: "2026-10-18T05:07:00Z",
  models: [{ model: "model-z", model_name: "Model Z" }], blind: true, independent: false, items: 20,
  figures: [{ id: "strong", label: "Strong links judged right", share: 0.8, ci95: [0.62, 0.91], weights: null, n_eff: 16, drawn: 16, population: 400 }],
};
const SUPPLEMENTS = {
  audit_summary: { schema: "wikilean.articles.audit-summary/1", sha256: "a".repeat(64) },
  provenance: { schema: "wikilean.articles.provenance/1", sha256: "d".repeat(64) },
  signatures: { schema: "wikilean.articles.signatures/1", sha256: "b".repeat(64), corpus_sha256: "c".repeat(64),
    corpus_built: "2026-10-18T06:14:30Z", universe: "u-fixture" },
};

// The live store's shape, small: a build of two record sets with an audit, runs and signatures,
// and a statement set of two articles that an add put beside them.
/* eslint-disable @typescript-eslint/no-explicit-any */
function builtStore(): Map<string, string> {
  const files = articlesBuiltAddedFiles();
  const current = JSON.parse(files.get(CURRENT)!);
  const [first, statements] = current.record_sets;
  current.record_sets = [
    { ...first, set_id: "fx-a", campaign: "run:loc-fx-a+chal-fx" },
    { ...first, set_id: "fx-b", campaign: "run:loc-fx-b+chal-fx", seal_sha256: "f".repeat(64) },
    statements,
  ];
  current.audit = AUDIT;
  current.supplements = SUPPLEMENTS;
  current.provenance = { runs: [
    { ...CHALLENGE, rechecked: { central: { locations: [2, 2], absences: [1, 1] }, supporting: { locations: [1, 2], absences: [0, 0] } } },
    INVENTORY, LOCATE_A, LOCATE_B] };
  files.set(CURRENT, JSON.stringify(current));
  for (const [key, value] of files) {
    if (!key.startsWith("articles/v1/articles/")) continue;
    const article = JSON.parse(value);
    article.supplements = SUPPLEMENTS;
    if (article.checked) {
      Object.assign(article, { campaign: "run:loc-fx-a+chal-fx", audit: AUDIT,
        provenance: { inventory: INVENTORY, locate: LOCATE_A, challenge: CHALLENGE } });
      for (const passage of article.passages) for (const loc of passage.locations) loc.signature = { text: "theorem X : True", elided: false };
    }
    files.set(key, JSON.stringify(article));
  }
  return files;
}

// One later set in it: the record set of a locate run over the statement set's first article,
// which add_to_store publishes with the store's `supplements` and no audit, run or signature.
// The other article stays as cut, and so does the statement set's entry.
function withLaterSet(files: Map<string, string>, campaign: string, setId = "later-1"): Map<string, string> {
  const current = JSON.parse(files.get(CURRENT)!);
  const seal = { set_id: setId, schema: "cf-locate-recordset/2", status_rule: 3, created: LATER_CREATED, skill_commit: "9".repeat(40) };
  current.record_sets.push({ ...seal, campaign, seal_sha256: LATER_SEAL, byte_budget: 0 });
  files.set(CURRENT, JSON.stringify(current));
  const article = JSON.parse(files.get(articleKey(BUILT_CUT_PAGEID))!);
  const [located, , absent] = fixtureArticle(WIDGET_PAGEID).passages;
  const challenge = campaign.includes("+") ? "survived" : "not_required";
  article.passages = article.passages.map((passage: any, i: number) => i === 0
    ? { ...passage, outcome: "located", status: "formalized", basis: located.basis, locations: [{ ...located.locations[0], challenge }] }
    : { ...passage, outcome: "absent", status: "not_formalized", absence: { ...absent.absence, challenge } });
  Object.assign(article, { campaign, checked: true, record_set: LATER_SEAL, records_sha256: "1".repeat(64), seal });
  Object.assign(article.summary, { locations: 1, related: 0,
    by_library: { mathlib: { complete: 1, incomplete: 0, locations: 1, passages: 1, related: 0 } },
    by_status: { formalized: 1, statement_only: 0, partial: 0, not_formalized: 3, unresolved: 0, not_checked: 0 } });
  files.set(articleKey(BUILT_CUT_PAGEID), JSON.stringify(article));
  return files;
}
/* eslint-enable @typescript-eslint/no-explicit-any */

const UNCHECKED = "run:loc-later-1", RECHECKED = "run:loc-later-1+chl-later-1";

async function page(files: Map<string, string>, path: string): Promise<string> {
  const h = setup();
  bindArticles(h.env, files);
  const res = await get(h.env, path);
  expect(res.status, path).toBe(200);
  return res.text();
}

// The lines of the About fold's "How these links were made", as a reader sees them.
async function lines(files: Map<string, string>, path: string): Promise<string[]> {
  const html = await page(files, path);
  const list = /<h([23]) class="articles-about-h">How these links were made<\/h\1><ul class="articles-prov-list">(.*?)<\/ul>/s.exec(html);
  expect(list, path).not.toBeNull();
  return [...list![2].matchAll(/<li>(.*?)<\/li>/gs)].map((m) => m[1].replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'"));
}

const BOTH = "record sets fx-a and fx-b";
const MODELS = "worker Model X (model-x), reviewer Model R (model-r).";

describe("a store with a record set added after its build", () => {
  it("names on /articles the record sets each figure, run, date and type is about", async () => {
    for (const campaign of [UNCHECKED, RECHECKED]) {
      const said = await lines(withLaterSet(builtStore(), campaign), "/articles");
      expect(said[0]).toBe(`Accuracy of ${BOTH}, from an audit of a sample of 20 items (blind, not independent): ` +
        "Strong links judged right: 80% (95% interval 62–91%), from 16 drawn of 400.");
      expect(said).toContain(`Campaign fixture-2026-10, from ${BOTH}, exported 17 Oct 2026.`);
      expect(said).toContain(`Challenge run chal-fx (${BOTH}), run by alice, 17 Oct 2026, 01:00–02:00 UTC: ${MODELS} In those record sets it ` +
        "re-checked every Lean location and absence on a central or subject passage (2 locations and 1 absence); on supporting passages, a " +
        "seeded sample (seed 0; drawn at 0.5 for strong matches, 0.2 for weaker links and 0.25 for absences): 1 of 2 locations. " +
        "In all, 3 of 4 Lean locations (75%) and 1 of 1 absences (100%) were re-checked.");
      expect(said).toContain(`Inventory run inv-fx (${BOTH}), run by alice, 15 Oct 2026, 01:00–02:00 UTC: ${MODELS} ` +
        "It listed the formal passages, each with its kind and prominence, that the locate run then searched.");
      expect(said).toContain(`Locate run loc-fx-a (record set fx-a), run by alice, 16 Oct 2026, 01:00–02:00 UTC: ${MODELS}`);
      expect(said).toContain(`Locate run loc-fx-b (record set fx-b), run by alice, 16 Oct 2026, 03:00–04:00 UTC: ${MODELS}`);
      expect(said).toContain(`Lean code, in ${BOTH}: each declaration's type, from the declaration corpus of universe u-fixture ` +
        "(built 18 Oct 2026, sha256 cccccccccccc), at the commit its card links.");
      expect(said.join("\n")).not.toContain("Across the build");
    }
  });

  it("says once on /articles that a later set has no audit, and whether its results were re-checked", async () => {
    const rest = "The model and the operator of its runs are not recorded.";
    const unchecked = await lines(withLaterSet(builtStore(), UNCHECKED), "/articles");
    expect(unchecked[2]).toBe(`The later record set later-1 has no audit yet. Nothing in it was re-checked. ${rest}`);
    expect(unchecked).toContain("Locate run loc-later-1, not re-checked by a challenge run.");
    const rechecked = await lines(withLaterSet(builtStore(), RECHECKED), "/articles");
    expect(rechecked[2]).toBe("The later record set later-1 has no audit yet. " +
      `A challenge run re-checked its results, all or a sample. ${rest}`);
    expect(rechecked).toContain("Locate run loc-later-1, re-checked by challenge run chl-later-1.");
    for (const said of [unchecked, rechecked]) expect(said.filter((line) => line.includes("no audit yet"))).toHaveLength(1);
  });

  it("speaks of a later set's results, not of links, since the set may hold none", async () => {
    for (const campaign of [UNCHECKED, RECHECKED]) {
      const files = withLaterSet(builtStore(), campaign);
      const article = JSON.parse(files.get(articleKey(BUILT_CUT_PAGEID))!);
      const absent = article.passages[1];
      article.passages[0] = { ...article.passages[0], outcome: "absent", status: "not_formalized", basis: null, locations: [], absence: absent.absence };
      Object.assign(article.summary, { locations: 0, by_library: {}, by_status: { ...article.summary.by_status, formalized: 0, not_formalized: 4 } });
      files.set(articleKey(BUILT_CUT_PAGEID), JSON.stringify(article));
      const line = (await lines(files, "/articles"))[2];
      expect(line).toContain("later-1 has no audit yet.");
      expect(line).not.toMatch(/link/i);
    }
  });

  it("counts several later sets, and how many of them were re-checked", async () => {
    const later = async (...campaigns: string[]) => (await lines(
      campaigns.reduce((files, campaign, i) => withLaterSet(files, campaign, `later-${i}`), builtStore()), "/articles"))[2];
    const rest = "The model and the operator of their runs are not recorded.";
    expect(await later("run:l1", "run:l2")).toBe(`The 2 later record sets have no audit yet. Nothing in them was re-checked. ${rest}`);
    expect(await later("run:l1+c1", "run:l2", "run:l3")).toBe("The 3 later record sets have no audit yet. " +
      `A challenge run re-checked the results, all or a sample, of 1 of them; nothing in the rest was re-checked. ${rest}`);
    expect(await later("run:l1+c1", "run:l2+c2")).toBe("The 2 later record sets have no audit yet. " +
      `A challenge run re-checked the results, all or a sample, of each. ${rest}`);
  });

  it("folds more than a handful of later sets up under one line, so the rest of the fold stays in reach", async () => {
    const campaigns = Array.from({ length: 7 }, (_, i) => `run:l${i}`);
    const files = (n: number) => campaigns.slice(0, n).reduce((all, campaign, i) => withLaterSet(all, campaign, `later-${i}`), builtStore());
    const seven = await page(files(7), "/articles");
    const fold = /<li><details class="articles-sets"><summary>(.*?)<\/summary><ul class="articles-prov-list">(.*?)<\/ul><\/details><\/li>/s.exec(seven)!;
    expect(fold[1]).toBe("The 7 later record sets: the run, the date and the seal of each");
    // Three lines for each of them, all in the fold; the build's own sets stay in the open.
    expect(fold[2].match(/<li>/g)).toHaveLength(21);
    const open = seven.replace(fold[0], "");
    for (let i = 0; i < 7; i++) {
      expect(fold[2]).toContain(`Locate run <code>l${i}</code>, not re-checked by a challenge run.`);
      expect(open).not.toContain(`<code>later-${i}</code>`);
    }
    expect(open).toContain("Record set <code>fx-a</code>");
    expect(open).toContain("The 7 later record sets have no audit yet.");
    // Six are listed as they are.
    expect(await page(files(6), "/articles")).not.toContain("articles-sets");
  });

  it("folds up the sets of a build that tells no later ones from its own, and counts them where it would name them all", async () => {
    const files = builtStore();
    const current = JSON.parse(files.get(CURRENT)!);
    const [own, , statements] = current.record_sets;
    const locate = (i: number) => ({ ...LOCATE_A, run_id: `loc-own-${i}` });
    current.record_sets = [...Array.from({ length: 8 }, (_, i) => ({ ...own, set_id: `own-${i}`, campaign: `run:loc-own-${i}` })), statements];
    current.provenance = { runs: Array.from({ length: 8 }, (_, i) => locate(i)) };
    files.set(CURRENT, JSON.stringify(current));
    const html = await page(files, "/articles");
    expect(html).toContain('<li><details class="articles-sets"><summary>9 record sets: the run, the date and the seal of each</summary>');
    // With a ninth set added later, the figures of the build are about "8 record sets", not eight names.
    const said = await lines(withLaterSet(files, UNCHECKED), "/articles");
    expect(said[0]).toMatch(/^Accuracy of 8 record sets, from an audit of a sample of 20 items/);
  });

  it("a cut run's line speaks for the statements still unchecked, since a later set may have taken the others", async () => {
    const cutRun = (files: Map<string, string>) => {
      const current = JSON.parse(files.get(CURRENT)!);
      current.record_sets.find((set: { schema?: string }) => set.schema?.startsWith("wikilean.statement-set/")).campaign = "run:ext-1";
      files.set(CURRENT, JSON.stringify(current));
      return files;
    };
    expect(await lines(cutRun(builtStore()), "/articles")).toContain("Cut run ext-1; no locate run has run over these statements.");
    expect(await lines(cutRun(withLaterSet(builtStore(), UNCHECKED)), "/articles"))
      .toContain("Cut run ext-1; no locate run has run over the statements shown from it.");
  });

  it("a later set's article says no audit has covered it, and gives no origin for Lean types it does not show", async () => {
    for (const [campaign, check] of [[UNCHECKED, "not re-checked by a challenge run"], [RECHECKED, "re-checked by challenge run chl-later-1"]]) {
      const files = withLaterSet(builtStore(), campaign);
      expect(await page(files, BUILT_CUT_PATH)).not.toContain("declaration corpus");
      const said = await lines(files, BUILT_CUT_PATH);
      expect(said[0]).toBe(NOT_AUDITED.replace(/&#x27;/g, "'"));
      expect(said[1]).toBe(`Locate run loc-later-1, ${check}.`);
      expect(said).toContain("The record set does not record the model or the operator that ran these runs.");
      expect(said).not.toContain(UNMEASURED);
    }
  });

  it("counts one query and one candidate of a search in the singular", async () => {
    const files = withLaterSet(builtStore(), UNCHECKED);
    const article = JSON.parse(files.get(articleKey(BUILT_CUT_PAGEID))!);
    Object.assign(article.passages[1].absence.receipt, { queries: 1, candidates: 1 });
    files.set(articleKey(BUILT_CUT_PAGEID), JSON.stringify(article));
    const html = await page(files, BUILT_CUT_PATH);
    expect(html).toContain("the search receipt lists 1 query and 1 candidate examined (receipt");
    expect(html).toContain("the search receipt lists 4 queries and 2 candidates examined (receipt");
  });

  it("leaves the build's own article pages as they were", async () => {
    for (const path of [`/articles/${WIDGET_PAGEID}`, "/articles/1003", "/articles/1007"]) {
      expect(await page(withLaterSet(builtStore(), RECHECKED), path), path).toBe(await page(builtStore(), path));
    }
  });

  it("a store with no later set keeps its lines: statement sets added since are not later record sets", async () => {
    const said = await lines(builtStore(), "/articles");
    expect(said[0]).toMatch(/^Accuracy, from an audit of a sample of 20 items/);
    expect(said[2]).toBe("Campaign fixture-2026-10, built 17 Oct 2026.");
    expect(said.join("\n")).toContain(`Challenge run chal-fx, run by alice, 17 Oct 2026, 01:00–02:00 UTC: ${MODELS} Across the build it re-checked every`);
    expect(said.join("\n")).toContain("Lean code: each declaration's type");
    expect(said.join("\n")).not.toContain("later record set");
  });

  it("a build with no recorded runs tells a later set by its export date", async () => {
    const files = withLaterSet(builtStore(), UNCHECKED);
    const current = JSON.parse(files.get(CURRENT)!);
    delete current.provenance;
    files.set(CURRENT, JSON.stringify(current));
    const said = await lines(files, "/articles");
    expect(said[2]).toBe("The later record set later-1 has no audit yet. Nothing in it was re-checked.");
    expect(said).toContain("The record set does not record the model or the operator that ran these runs.");
  });
});
