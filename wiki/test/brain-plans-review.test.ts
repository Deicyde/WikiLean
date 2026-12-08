// Tau Ceti plans: the cases the lead's reviews of #231 found the rest of the suite let
// through (each one fails under a mutant that every other test passes), adopted from
// their review scratch for bee20698 and b4fe2c9d, plus this round's own.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { setup, get, post, blockNetwork, PIPELINE_TOKEN, type Harness } from "./helpers/harness.js";
import { _resetBrainEditCaches } from "../src/brain-edits.js";
import { CC0_AGREEMENT_VERSION } from "../src/articles-overlay.js";
import { _resetBrainAssetMemo, BrainReleaseUnavailableError } from "../src/brain.js";
import { _resetXrefCaches, _setBrainStoreForTests, type AtomHead, type CellEntry } from "../src/brain-store.js";
import { StaticStore } from "../src/brain-store-static.js";
import {
  installBrainFixture, type BrainFixtureOpts, ABELIAN_CELL, DEFAULT_ALIASES, MODULE_CELL, PLAN_CELL, PLAN_ROADMAP, PLAN_TOPIC,
} from "./helpers/brain-fixture.js";

blockNetwork();
beforeEach(() => { _resetBrainEditCaches(); _resetBrainAssetMemo(); _resetXrefCaches(); });
afterEach(() => _setBrainStoreForTests(null));

type Row = Record<string, unknown>;
const CONCEPT = "Q181296", DECL = "decl:Mathlib:CommGroup", XREF_DST = "xref:lmfdb_knowl:group.abelian";
const enc = encodeURIComponent;
const note = { evidence: { note: "n" } };
const user = { user: "u-human" };
const ids = (rows: unknown) => (rows as Row[]).map((r) => r.id);
const json = async (h: Harness, path: string) => (await (await get(h.env, path)).json()) as Row;

function agreed(h: Harness): void {
  h.db.prepare("INSERT OR REPLACE INTO user_agreements (user_id, cc0_version, accepted_at, verified_at) VALUES (?,?,?,NULL)")
    .run("u-human", CC0_AGREEMENT_VERSION, Date.now());
}
function planHarness(opts: BrainFixtureOpts = {}, agree = true): Harness {
  const h = setup();
  installBrainFixture(h.env, { planCell: true, ...opts });
  if (agree) agreed(h);
  return h;
}
const edgeRows = (h: Harness) => h.db.prepare("SELECT * FROM brain_edges ORDER BY created_at").all() as Row[];
const nodeRows = (h: Harness) => h.db.prepare("SELECT * FROM brain_nodes").all() as Row[];
const postEdge = (h: Harness, body: Row) => post(h.env, "/api/brain/edge", body, user);
const postQuick = (h: Harness, body: Row) => post(h.env, "/api/brain/quickstatements", body, user);
async function withWikidata(entities: Record<string, unknown>, fn: () => Promise<Response>): Promise<Response> {
  const prev = globalThis.fetch;
  globalThis.fetch = (async (url: RequestInfo | URL) => {
    const m = String(url).match(/ids=(Q\d+)/);
    const qid = m ? m[1] : "";
    const ent = qid ? (entities[qid] ?? { missing: "" }) : {};
    return new Response(JSON.stringify({ entities: qid ? { [qid]: ent } : {} }), { status: 200 });
  }) as typeof fetch;
  try { return await fn(); } finally { globalThis.fetch = prev; }
}
const QID = "Q5530428";
const WD = { [QID]: { labels: { en: { value: "GNS construction" } }, descriptions: { en: { value: "a construction" } } } };

describe("a refused edge on a roadmap", () => {
  it("is refused on the path:Plans root itself", async () => {
    const h = planHarness();
    expect((await postEdge(h, { src: "path:Plans", dst: XREF_DST, kind: "xref", ...note })).status).toBe(400);
    expect(edgeRows(h)).toHaveLength(0);
  });
  it("is no refusal for a library cell whose id only resembles a roadmap's", async () => {
    for (const id of ["cell:taucetiLib", "cell:Q9#tauceti:x"]) {
      const organ = id.slice("cell:".length);
      const h = planHarness({ prependLabels: [{ id, label: "Zorblax", f: 0 }],
        aliases: { ...DEFAULT_ALIASES, organs: { ...DEFAULT_ALIASES.organs, [organ]: id } } });
      class Custom extends StaticStore {
        async cellPage(want: string): Promise<CellEntry | null> {
          if (want === id) return { cell: { id, anchor: "Q1", label: "Zorblax" }, organs: [], syn: [], counts: { syn: 0, organs: 0 } };
          return super.cellPage(want);
        }
      }
      _setBrainStoreForTests((c, release) => new Custom(c, release));
      const res = await postEdge(h, { src: id, dst: XREF_DST, kind: "xref", ...note });
      expect([id, res.status, String(((await res.json()) as Row).error ?? "")]).toEqual([id, 201, ""]);
      _setBrainStoreForTests(null);
    }
  });
  it("names the refused side and its id", async () => {
    const h = planHarness();
    const a = (await (await postEdge(h, { src: CONCEPT, dst: PLAN_ROADMAP, kind: "formalizes", ...note })).json()) as Row;
    expect(a.dst).toBe(PLAN_ROADMAP);
    expect(a.src).toBeUndefined();
    expect(a.error).toMatch(/^dst: /);
    const b = (await (await postEdge(h, { src: PLAN_ROADMAP, dst: DECL, kind: "formalizes", ...note })).json()) as Row;
    expect(b.src).toBe(PLAN_ROADMAP);
    expect(b.error).toMatch(/^src: /);
  });
  it("mints no community node", async () => {
    const h = planHarness();
    const res = await withWikidata(WD, () => postEdge(h, { src: QID, dst: PLAN_ROADMAP, kind: "formalizes", ...note }));
    expect(res.status).toBe(400);
    expect(nodeRows(h)).toHaveLength(0);
  });
  it("records no CC0 acceptance", async () => {
    const h = planHarness({}, false);
    const res = await postEdge(h, { src: PLAN_ROADMAP, dst: XREF_DST, kind: "xref", cc0: true, ...note });
    expect(res.status).toBe(400);
    expect(h.db.prepare("SELECT COUNT(*) AS n FROM user_agreements").get()).toMatchObject({ n: 0 });
  });
  it("is no plan when a library folder's name only starts with Plans", async () => {
    const h = planHarness();
    class WithLib extends StaticStore {
      async supercell(path: string) {
        if (path === "path:PlansLib") return { entry: { label: "PlansLib" }, breadcrumb: [] } as never;
        return super.supercell(path);
      }
    }
    _setBrainStoreForTests((c, release) => new WithLib(c, release));
    expect((await postEdge(h, { src: "path:PlansLib", dst: XREF_DST, kind: "xref", ...note })).status).toBe(201);
  });
  it("answers 503 when the labels are unavailable, on both routes", async () => {
    class NoLabels extends StaticStore {
      async labelRows(): Promise<never> { throw new BrainReleaseUnavailableError("r", "BRAIN_DB", "test"); }
    }
    const h = planHarness();
    _setBrainStoreForTests((c, release) => new NoLabels(c, release));
    expect((await postEdge(h, { src: CONCEPT, dst: DECL, kind: "formalizes", ...note })).status).toBe(503);
    expect((await postQuick(h, { databases: ["brain", "stacks"], items: [{ brain: CONCEPT, stacks: "0A1B" }] })).status).toBe(503);
  });
  it("is still refused when a stored duplicate exists", async () => {
    const h = planHarness();
    h.db.prepare("INSERT INTO brain_edges (id, src, dst, kind, evidence, added_by, actor_type, status, created_at, version) VALUES ('aaaaaaaaaaaa', ?, ?, 'xref', '{}', 'u-human', 'human', 'live', 1, 1)")
      .run(PLAN_ROADMAP, XREF_DST);
    expect((await postEdge(h, { src: PLAN_ROADMAP, dst: XREF_DST, kind: "xref", ...note })).status).toBe(400);
  });
  it("is refused by its id when the roadmap's labels row is missing", async () => {
    // the id is read first (brain-edits.ts isPlanEndpoint), so a labels row the store
    // cannot find does not let a roadmap through
    class NoPlanRow extends StaticStore {
      async labelRows(want: string[]): Promise<Map<string, AtomHead>> {
        const rows = await super.labelRows(want);
        rows.delete(PLAN_CELL);
        return rows;
      }
    }
    const h = planHarness();
    _setBrainStoreForTests((c, release) => new NoPlanRow(c, release));
    expect((await postEdge(h, { src: PLAN_ROADMAP, dst: XREF_DST, kind: "xref", ...note })).status).toBe(400);
    const q = await postQuick(h, { databases: ["brain", "stacks"], items: [{ brain: PLAN_ROADMAP, stacks: "0A1B" }] });
    expect(((await q.json()) as { rows: Array<{ ok: boolean }> }).rows[0].ok).toBe(false);
    expect(edgeRows(h)).toHaveLength(0);
  });
});

describe("a bulk row naming a roadmap", () => {
  it("is refused whole, wherever the refused edge stands in the row", async () => {
    const h = planHarness();
    for (const databases of [["wikidata", "brain", "stacks"], ["brain", "wikidata", "stacks"], ["wikidata", "mathlib", "brain", "stacks", "nlab"]]) {
      const res = await postQuick(h, { databases, items: [{
        wikidata: CONCEPT, brain: PLAN_ROADMAP, stacks: "0A1B", nlab: "x", mathlib: "CommGroup", file: "Mathlib/Algebra/Group/Defs.lean" }] });
      const j = (await res.json()) as { rows: Array<{ ok: boolean }> };
      expect(j.rows[0].ok, databases.join()).toBe(false);
      expect(edgeRows(h), databases.join()).toHaveLength(0);
    }
  });
  it("mints nothing and queues nothing", async () => {
    const h = planHarness();
    const res = await withWikidata(WD, () => postQuick(h, { databases: ["wikidata", "mathlib", "brain", "lmfdb"], items: [{
      wikidata: QID, brain: PLAN_ROADMAP, lmfdb: "group.abelian", mathlib: "CommGroup", file: "Mathlib/Algebra/Group/Defs.lean" }] }));
    expect(((await res.json()) as { rows: Array<{ ok: boolean }> }).rows[0].ok).toBe(false);
    expect(nodeRows(h)).toHaveLength(0);
    expect(await h.renderCache.get("crossref:lmfdb:queue")).toBeNull();
  });
  it("names its ids", async () => {
    const h = planHarness();
    const res = await postQuick(h, { databases: ["brain", "stacks"], items: [{ brain: PLAN_ROADMAP, stacks: "0A1B" }] });
    expect(((await res.json()) as { rows: Row[] }).rows[0].ids).toEqual({ brain: PLAN_ROADMAP, stacks: "0A1B" });
  });
  it("is refused for the pipeline bearer too, as human or ai, on both routes", async () => {
    for (const actor_type of ["ai", "human"]) {
      const h = planHarness();
      const bearer = { bearer: PIPELINE_TOKEN, origin: null };
      expect((await post(h.env, "/api/brain/edge", { src: PLAN_ROADMAP, dst: XREF_DST, kind: "xref", actor_type, ...note }, bearer)).status).toBe(400);
      const q = await post(h.env, "/api/brain/quickstatements", { databases: ["brain", "stacks"], actor_type, items: [{ brain: PLAN_ROADMAP, stacks: "0A1B" }] }, bearer);
      expect(((await q.json()) as { rows: Array<{ ok: boolean }> }).rows[0].ok).toBe(false);
      expect(edgeRows(h)).toHaveLength(0);
    }
  });
  it("is refused when a person marks the submit ai-generated", async () => {
    const h = planHarness();
    const q = await postQuick(h, { databases: ["brain", "stacks"], actor_type: "ai", items: [{ brain: PLAN_ROADMAP, stacks: "0A1B" }] });
    expect(((await q.json()) as { rows: Array<{ ok: boolean }> }).rows[0].ok).toBe(false);
  });
});

type Syn = NonNullable<CellEntry["syn"]>[number];
function withSyn(syn: Syn[]): Harness {
  const h = setup();
  installBrainFixture(h.env, { planCell: true });
  class Custom extends StaticStore {
    async cellPage(id: string): Promise<CellEntry | null> {
      if (id === "cell:Fake") return { cell: { id: "cell:Fake", anchor: "Q1", label: "Fake" }, organs: [], syn, counts: { syn: syn.length, organs: 0 } };
      return super.cellPage(id);
    }
  }
  _setBrainStoreForTests((c, release) => new Custom(c, release));
  return h;
}
function folderWith(syn: Syn[]): Harness {
  const h = setup();
  installBrainFixture(h.env, { planCell: true });
  class Custom extends StaticStore {
    async supercell(path: string) {
      if (path === "path:Fake") return { entry: { label: "Fake", syn, counts: { syn: syn.length } }, breadcrumb: [] } as never;
      return super.supercell(path);
    }
  }
  _setBrainStoreForTests((c, release) => new Custom(c, release));
  return h;
}
async function walk(h: Harness, url: string, limit = 1, max = 40): Promise<string[]> {
  const seen: string[] = [];
  let cursor: string | undefined;
  for (let i = 0; i < max; i++) {
    const j = await json(h, `${url}&limit=${limit}${cursor ? `&cursor=${enc(cursor)}` : ""}`);
    seen.push(...(ids(j.synapses) as string[]));
    cursor = j.next_cursor as string | undefined;
    if (!cursor) break;
  }
  return seen;
}

describe("partner order", () => {
  it("fills the card's ten-row window with library partners before any roadmap", async () => {
    const plans = Array.from({ length: 12 }, (_, i) => ({ id: `cell:tauceti:P${i}`, w: 100 - i, kinds: { "plan-mentions": 100 - i } }));
    const lib = [{ id: "cell:Q1", w: 3, kinds: { depends: 3 } }, { id: "cell:Q2", w: 1, kinds: { links: 1 } }];
    const h = withSyn([...plans, ...lib] as Syn[]);
    const preview = ids((await json(h, "/api/brain/cell?key=cell:Fake")).synapses_preview);
    expect(preview.slice(0, 2)).toEqual(["cell:Q1", "cell:Q2"]);
    expect(preview).toHaveLength(10);
  });
  it("counts a partner with a plan kind beside a library kind, or with no kinds, as a library partner", async () => {
    const h = withSyn([
      { id: "cell:tauceti:P", w: 9, kinds: { "plan-mentions": 9 } },
      { id: "cell:Mixed", w: 5, kinds: { "plan-mentions": 4, relates: 1 } },
      { id: "cell:Bare", w: 4, kinds: {} },
      { id: "cell:NoKinds", w: 3 },
    ] as Syn[]);
    const want = ["cell:Mixed", "cell:Bare", "cell:NoKinds", "cell:tauceti:P"];
    expect(ids((await json(h, "/api/brain/cell?key=cell:Fake")).synapses_preview)).toEqual(want);
    expect(ids((await json(h, "/api/brain/neighborhood?id=cell:Fake&traces=0")).synapses)).toEqual(want);
  });
  it("walks a weight tie by id within each group, at any page size", async () => {
    const h = withSyn([
      { id: "cell:tauceti:D", w: 7, kinds: { "plan-depends": 7 } },
      { id: "cell:tauceti:C", w: 7, kinds: { "plan-cites": 7 } },
      { id: "cell:tauceti:B", w: 7, kinds: { "plan-xref": 7 } },
      { id: "cell:tauceti:A", w: 7, kinds: { "plan-mentions": 3, "plan-xref": 4 } },
      { id: "cell:Q2", w: 7, kinds: { depends: 7 } },
      { id: "cell:Q1", w: 7, kinds: { links: 7 } },
    ] as Syn[]);
    const want = ["cell:Q1", "cell:Q2", "cell:tauceti:A", "cell:tauceti:B", "cell:tauceti:C", "cell:tauceti:D"];
    expect(ids((await json(h, "/api/brain/neighborhood?id=cell:Fake&traces=0")).synapses)).toEqual(want);
    expect(await walk(h, "/api/brain/neighborhood?id=cell:Fake&traces=0")).toEqual(want);
    expect(await walk(h, "/api/brain/neighborhood?id=cell:Fake&traces=0", 4)).toEqual(want);
  });
  it("puts a heavier roadmap last whichever plan kind bonds it", async () => {
    for (const kind of ["plan-mentions", "plan-xref", "plan-depends", "plan-cites"]) {
      const h = withSyn([
        { id: "cell:tauceti:P", w: 9, kinds: { [kind]: 9 } },
        { id: "cell:Q1", w: 1, kinds: { links: 1 } },
      ] as Syn[]);
      const want = ["cell:Q1", "cell:tauceti:P"];
      expect(ids((await json(h, "/api/brain/cell?key=cell:Fake")).synapses_preview), kind).toEqual(want);
      expect(ids((await json(h, "/api/brain/neighborhood?id=cell:Fake&traces=0")).synapses), kind).toEqual(want);
    }
  });
  it("puts a folder of roadmaps after a lighter library partner too", async () => {
    const h = withSyn([
      { id: "path:Plans/TauCeti/math.RT", w: 9, kinds: { "plan-xref": 9 } },
      { id: "cell:Q1", w: 1, kinds: { links: 1 } },
    ] as Syn[]);
    const want = ["cell:Q1", "path:Plans/TauCeti/math.RT"];
    expect(ids((await json(h, "/api/brain/neighborhood?id=cell:Fake&traces=0")).synapses)).toEqual(want);
    expect(ids((await json(h, "/api/brain/cell?key=cell:Fake")).synapses_preview)).toEqual(want);
  });
  it("keeps a library row's cursor byte-identical to the one before plans", async () => {
    const h = setup();
    const { releaseId } = installBrainFixture(h.env, { planCell: true });
    const j = await json(h, `/api/brain/neighborhood?id=${enc(MODULE_CELL)}&traces=0&limit=1`);
    expect(JSON.parse(atob(String(j.next_cursor)))).toEqual({
      v: 2, r: releaseId, q: JSON.stringify({ id: MODULE_CELL, kinds: [], min_w: 0 }), w: 15, id: ABELIAN_CELL });
    const last = await json(h, `/api/brain/neighborhood?id=${enc(MODULE_CELL)}&traces=0&limit=4`);
    expect(JSON.parse(atob(String(last.next_cursor)))).toMatchObject({ w: 20, id: PLAN_CELL, p: 1 });
  });
  it("keeps shard order on a weight tie in the preview, as before plans", async () => {
    const h = withSyn([
      { id: "cell:Q9", w: 5, kinds: { depends: 5 } },
      { id: "cell:Q1", w: 5, kinds: { depends: 5 } },
    ] as Syn[]);
    expect(ids((await json(h, "/api/brain/cell?key=cell:Fake")).synapses_preview)).toEqual(["cell:Q9", "cell:Q1"]);
  });
  it("says so in brain_neighborhood's MCP description", async () => {
    const h = planHarness();
    const res = await post(h.env, "/mcp", { jsonrpc: "2.0", id: 1, method: "tools/list" });
    const tools = ((await res.json()) as { result: { tools: Array<{ name: string; description: string }> } }).result.tools;
    expect(tools.find((t) => t.name === "brain_neighborhood")!.description).toMatch(/roadmap partner/);
  });
  it("puts roadmaps last on a library folder's card and walk", async () => {
    const rows = [{ id: "cell:tauceti:P", w: 9, kinds: { "plan-xref": 9 } }, { id: "cell:tauceti:R", w: 8, kinds: { "plan-xref": 8 } }, { id: "cell:Q1", w: 1, kinds: { links: 1 } }] as Syn[];
    const h = folderWith(rows);
    const want = ["cell:Q1", "cell:tauceti:P", "cell:tauceti:R"];
    expect(ids((await json(h, "/api/brain/cell?key=path:Fake")).synapses_preview)).toEqual(want);
    expect(await walk(h, "/api/brain/neighborhood?id=path:Fake&traces=0")).toEqual(want);
  });
  it("reaches every roadmap once in a kinds= walk", async () => {
    const rows = [{ id: "cell:tauceti:P", w: 9, kinds: { "plan-xref": 9 } }, { id: "cell:tauceti:R", w: 8, kinds: { "plan-xref": 8 } }, { id: "cell:Q1", w: 1, kinds: { links: 1 } }] as Syn[];
    const h = withSyn(rows);
    expect(await walk(h, "/api/brain/neighborhood?id=cell:Fake&traces=0&kinds=plan-xref")).toEqual(["cell:tauceti:P", "cell:tauceti:R"]);
    expect(await walk(h, "/api/brain/neighborhood?id=cell:Fake&traces=0&kinds=plan-xref,links")).toEqual(["cell:Q1", "cell:tauceti:P", "cell:tauceti:R"]);
  });
  it("answers a library folder whose syn row has no string id, rather than a 500", async () => {
    const h = folderWith([{ w: 2, kinds: { links: 2 } }, { id: 7, w: 3, kinds: { links: 3 } }, { id: null, w: 2, kinds: { links: 2 } },
      { id: "cell:Q1", w: 1, kinds: { links: 1 } }] as unknown as Syn[]);
    for (const path of ["neighborhood?id=path:Fake", "neighborhood?id=path:Fake&traces=0", "cell?key=path:Fake"]) {
      expect((await get(h.env, `/api/brain/${path}`)).status, path).toBe(200);
    }
  });
});

describe("the bridge", () => {
  it("lists a roadmap a two-letter query prefixes in its 404", async () => {
    const zeta = { id: "cell:tauceti:TauCetiRoadmap/Zeta", label: "Zeta functions", f: 1 << 16, p: PLAN_TOPIC };
    const h = planHarness({ prependLabels: [zeta] });
    const res = await get(h.env, "/api/brain/bridge?q=ze");
    expect(res.status).toBe(404);
    expect(ids(((await res.json()) as Row).suggestions)).toEqual([zeta.id]);
  });
  it("marks no library id that only resembles a roadmap's", async () => {
    for (const id of ["cell:taucetiLib", "cell:Q9#tauceti:x"]) {
      const h = planHarness({ prependLabels: [{ id, label: "Zorblax", f: 0 }] });
      const res = await get(h.env, "/api/brain/search?q=zorblax");
      expect([id, res.status]).toEqual([id, 200]);
      const hit = (((await res.json()) as Row).hits as Row[]).find((x) => x.id === id);
      expect(hit, id).toBeDefined();
      expect(hit, id).not.toHaveProperty("plan");
    }
  });
  it("keeps the depends shape it had when the top atom has no shard entry", async () => {
    const h = planHarness({ prependLabels: [{ id: "cell:Q181297", label: "Quuxium" }] });
    const res = await get(h.env, "/api/brain/bridge?q=quuxium");
    expect(res.status).toBe(200);
    expect(((await res.json()) as Row).depends).toEqual({ partners: [], returned: 0, total: 0, truncated: false });
  });
  it("reads a roadmap asked for by its cell id from the atom it fetched, bit included", async () => {
    const OTHER = "cell:plansource:Roadmap/Other";
    class Other extends StaticStore {
      async cellPage(id: string): Promise<CellEntry | null> {
        if (id === OTHER) {
          return { cell: { id: OTHER, anchor: "plansource:Roadmap/Other", label: "Other roadmap", f: 1 << 16 },
                   organs: [], syn: [{ id: MODULE_CELL, w: 1, kinds: { "plan-mentions": 1 } }],
                   counts: { syn: 1, organs: 0 } } as unknown as CellEntry;
        }
        return super.cellPage(id);
      }
    }
    const h = planHarness();
    _setBrainStoreForTests((c, release) => new Other(c, release));
    const res = await get(h.env, `/api/brain/bridge?q=${enc(OTHER)}`);
    const j = (await res.json()) as Row;
    expect(res.status).toBe(200);
    expect(j).toMatchObject({ plan: true, match: "none", hits: [] });
    expect(String(j.note)).toContain("Tau Ceti roadmap");
    expect((j.atoms as Row[])[0]).toMatchObject({ id: OTHER, plan: true });
    expect(j.depends).toEqual({ partners: [], returned: 0, total: 0, withheld_by_shard: 0, truncated: false });
  });
  it("reads a roadmap named by an organ id from its atom, bit included", async () => {
    // the exact lookup resolves an organ id without its atom; the bridge reads that atom
    // first (it is the first one read anyway) and so knows a plan by its bit
    const OTHER = "cell:plansource:Roadmap/Other";
    class Other extends StaticStore {
      async cellPage(id: string): Promise<CellEntry | null> {
        if (id === OTHER) {
          return { cell: { id: OTHER, anchor: "plansource:Roadmap/Other", label: "Other roadmap", f: 1 << 16 },
                   organs: [], syn: [], counts: { syn: 0, organs: 0 } } as unknown as CellEntry;
        }
        return super.cellPage(id);
      }
    }
    const h = planHarness({ aliases: { ...DEFAULT_ALIASES, organs: { ...DEFAULT_ALIASES.organs, "plansource:Roadmap/Other": OTHER } } });
    _setBrainStoreForTests((c, release) => new Other(c, release));
    const res = await get(h.env, `/api/brain/bridge?q=${enc("plansource:Roadmap/Other")}`);
    const j = (await res.json()) as Row;
    expect(res.status).toBe(200);
    expect(j).toMatchObject({ plan: true, match: "none", hits: [] });
    expect((j.atoms as Row[])[0]).toMatchObject({ id: OTHER, resolved_from: "organ", plan: true });
  });
  it("answers a plan cell holding organs with the plan alone, in both directions", async () => {
    // a cell with bit 16 that holds Module's organs: its own id names no formalization
    class BitModule extends StaticStore {
      async cellPage(id: string): Promise<CellEntry | null> {
        const e = await super.cellPage(id);
        return id === MODULE_CELL && e ? { ...e, cell: { ...e.cell, f: (e.cell.f ?? 0) | (1 << 16) } } : e;
      }
    }
    const h = planHarness();
    _setBrainStoreForTests((c, release) => new BitModule(c, release));
    const b = (await (await get(h.env, `/api/brain/bridge?q=${enc(MODULE_CELL)}`)).json()) as Row;
    expect(b).toMatchObject({ plan: true, match: "none", hits: [] });
    expect((b.nearest as Row[])[0]).toMatchObject({ id: MODULE_CELL, plan: true });
    expect(String(b.note)).toContain("Tau Ceti roadmap");
    const t = (await (await get(h.env, "/api/brain/transfer?q=Module&direction=formal_to_informal")).json()) as Row;
    expect(t).toMatchObject({ id: MODULE_CELL, plan: true, hits: [] });
    // without the bit, the same calls find Module's formalization and its concepts
    _setBrainStoreForTests(null);
    const lib = (await (await get(h.env, `/api/brain/bridge?q=${enc(MODULE_CELL)}`)).json()) as Row;
    expect((lib.hits as Row[]).length).toBeGreaterThan(0);
    const back = (await (await get(h.env, "/api/brain/transfer?q=Module&direction=formal_to_informal")).json()) as Row;
    expect((back.hits as Row[]).length).toBeGreaterThan(0);
  });
  it("judges an organ id of a roadmap whose shard is missing by its cell:tauceti: id", async () => {
    // the lead's KB1: with no atom to read, the exact candidate falls back to its id
    const organ = "tauceti:TauCetiRoadmap/Missing";
    const h = planHarness({ aliases: { ...DEFAULT_ALIASES, organs: { ...DEFAULT_ALIASES.organs, [organ]: `cell:${organ}` } } });
    const res = await get(h.env, `/api/brain/bridge?q=${enc(organ)}`);
    const j = (await res.json()) as Row;
    expect([res.status, j.plan, j.match, j.hits]).toEqual([200, true, "none", []]);
    expect((j.atoms as Row[])[0]).toMatchObject({ id: `cell:${organ}`, resolved_from: "organ", plan: true });
  });
  it("reads the exact candidate's atom once, whatever key named it", async () => {
    const reads: string[] = [];
    class Count extends StaticStore {
      async cellPage(id: string): Promise<CellEntry | null> {
        reads.push(id);
        return super.cellPage(id);
      }
    }
    for (const q of [MODULE_CELL, "Q125977", "Vector space"]) {
      reads.length = 0;
      const h = planHarness();
      _setBrainStoreForTests((c, release) => new Count(c, release));
      expect((await get(h.env, `/api/brain/bridge?q=${enc(q)}`)).status, q).toBe(200);
      expect(reads.filter((id) => id === MODULE_CELL), q).toHaveLength(1);
    }
  });
  it("gets a boolean plan on every statement-pass row", async () => {
    const seen: unknown[] = [];
    class Spy extends StaticStore {
      async statementAtoms(q: string, limit: number) {
        const rows = await super.statementAtoms(q, limit);
        seen.push(...rows);
        return rows;
      }
    }
    const h = planHarness();
    _setBrainStoreForTests((c, release) => new Spy(c, release));
    await get(h.env, `/api/brain/bridge?q=${enc("Representation theory of every finitely generated vector space")}`);
    expect(seen.length).toBeGreaterThan(1);
    expect(seen.map((r) => typeof (r as Row).plan)).toEqual(seen.map(() => "boolean"));
    expect(seen.filter((r) => (r as Row).plan === true).map((r) => (r as Row).id)).toContain(PLAN_CELL);
  });
});

// The lead's KT1 and KT2: the agent-facing sentences this PR's reviews asked for.
describe("the agent-facing text about roadmaps", () => {
  it("states the 404's floor and what each direction lists, in the MCP text", async () => {
    const h = planHarness();
    const res = await post(h.env, "/mcp", { jsonrpc: "2.0", id: 1, method: "tools/list" });
    const tools = ((await res.json()) as { result: { tools: Array<{ name: string; description: string }> } }).result.tools;
    const d = (n: string) => tools.find((t) => t.name === n)!.description;
    expect(d("brain_bridge")).toContain("none for a q under two UTF-16 units");
    expect(d("brain_transfer")).toContain("roadmaps whose names contain q (none for a q under two UTF-16 units)");
    expect(d("brain_transfer")).toContain("formal_to_informal answers 200");
    expect(d("brain_transfer")).toContain("except the own id of a roadmap or a path:Plans folder");
    const init = await post(h.env, "/mcp", { jsonrpc: "2.0", id: 2, method: "initialize",
      params: { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "t", version: "0" } } });
    const instructions = String(((await init.json()) as { result: { instructions?: string } }).result.instructions ?? "");
    expect(instructions).toContain("for a q of two or more UTF-16 units");
    expect(instructions).toContain("a roadmap whose title or a layer title is inside q");
  });
  it("states the partner order, the own-id exception, the floor and the write routes on /brain/api", async () => {
    const h = planHarness();
    const html = await (await get(h.env, "/brain/api")).text();
    expect(html).toContain("first partners (library partners heaviest first, then any\nTau Ceti roadmap)");
    expect(html).toContain("except the own id of a Tau Ceti roadmap or a <code>path:Plans</code>");
    expect(html).toContain("of two or more UTF-16\nunits");
    expect(html).toContain("container at either end");
  });
});
