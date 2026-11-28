// What the Brain API answers about a Tau Ceti plan (brain/SCHEMA.md "Plan cells"): a
// roadmap is listed and marked, and never answers for the library. The ordering and
// store-seam tests are in brain-store.test.ts.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { _resetBrainAssetMemo } from "../src/brain.js";
import { _resetXrefCaches, _setBrainStoreForTests } from "../src/brain-store.js";
import { setup, get, blockNetwork } from "./helpers/harness.js";
import {
  installBrainFixture,
  type BrainFixtureOpts,
  ABELIAN_CELL,
  LINALG_SUPER,
  MODULE_CELL,
  PLAN_CELL,
  PLAN_CELL_2,
  PLAN_LAYER0,
  PLAN_LAYER1,
  PLAN_LAYER2,
  PLAN_PARTNER2,
  PLAN_ROADMAP,
  PLAN_TOPIC,
} from "./helpers/brain-fixture.js";

blockNetwork();
beforeEach(() => {
  _resetBrainAssetMemo();
  _resetXrefCaches();
});
afterEach(() => _setBrainStoreForTests(null));

const enc = encodeURIComponent;
type Row = Record<string, unknown>;

async function ask(path: string, opts: BrainFixtureOpts = { planCell: true }) {
  const h = setup();
  installBrainFixture(h.env, opts);
  const res = await get(h.env, path);
  return { status: res.status, j: (await res.json()) as Row };
}
const bridge = (q: string, opts?: BrainFixtureOpts) => ask(`/api/brain/bridge?q=${enc(q)}`, opts);
const toFormal = (q: string, opts?: BrainFixtureOpts) =>
  ask(`/api/brain/transfer?q=${enc(q)}&direction=informal_to_formal`, opts);
const toInformal = (q: string, opts?: BrainFixtureOpts) =>
  ask(`/api/brain/transfer?q=${enc(q)}&direction=formal_to_informal`, opts);
const planRow = (id: string) => expect.objectContaining({ id, plan: true });
const FOLDERS = [PLAN_TOPIC, "path:Plans/TauCeti", "path:Plans"];

describe("when only roadmaps match, the 404 lists them", () => {
  // The statement pass finds names INSIDE q and the suggestions' search finds names
  // CONTAINING q, so a q longer than a roadmap's title is found by the first alone.
  for (const q of [
    "Representation theory",
    "Representation theory.",
    "Prove that representation theory.",
    "(representation theory)",
  ]) {
    it(`bridge: ${q}`, async () => {
      const { status, j } = await bridge(q);
      expect(status).toBe(404);
      expect(j).toMatchObject({ ok: false, error: "no atom matched q", match: "none" });
      expect(j.suggestions).toEqual([planRow(PLAN_CELL)]);
      expect((j.suggestions as Row[])[0]).toMatchObject({ label: "Representation theory", supercell: PLAN_TOPIC });
    });
  }

  it("lists every one of them marked, each once, however many", async () => {
    const both = [planRow(PLAN_CELL_2), planRow(PLAN_CELL)];
    const opts = { planCell: true, secondPlanCell: true };
    const transfer = await toFormal("characters", opts);
    expect(transfer.status).toBe(404);
    expect(transfer.j).toMatchObject({ ok: false, error: "no atom matched q" });
    expect(transfer.j.suggestions).toEqual(both);
    const search = await bridge("characters", opts);
    expect(search.status).toBe(404);
    expect(search.j.suggestions).toEqual(both);
    // found by the statement pass alone, longest title first
    const statement = await bridge("Characters of finite groups in representation theory.", opts);
    expect(statement.status).toBe(404);
    expect(statement.j.suggestions).toEqual(both);
    // found by both passes, listed once
    const twice = await bridge("Layer 1: characters", opts);
    expect(twice.status).toBe(404);
    expect(twice.j.suggestions).toEqual([planRow(PLAN_CELL)]);
    // one by each pass: q is inside the first's title and contains the second's
    const longer = { id: "cell:tauceti:TauCetiRoadmap/FiniteGroups", f: 1 << 16,
      label: "Representation theory of finite groups", p: PLAN_TOPIC };
    const each = await bridge("representation theory of", { planCell: true, prependLabels: [longer] });
    expect(each.status).toBe(404);
    expect(each.j.suggestions).toEqual([planRow(longer.id), planRow(PLAN_CELL)]);
  });

  it("lists a roadmap whose shard cannot be read, and still never answers with it", async () => {
    const unsharded = { id: "cell:tauceti:TauCetiRoadmap/Quasicrystals", label: "Quasicrystals", f: 1 << 16 };
    const { status, j } = await bridge("Quasicrystals.", { planCell: true, prependLabels: [unsharded] });
    expect(status).toBe(404);
    expect(j.suggestions).toEqual([planRow(unsharded.id)]);
  });

  it("keeps the empty list when nothing at all matches", async () => {
    const { status, j } = await bridge("zzz qqq xxx");
    expect(status).toBe(404);
    expect(j.suggestions).toEqual([]);
  });

  it("answers a library atom and a plan side by side, marking only the plan", async () => {
    const { status, j } = await bridge("group");
    expect(status).toBe(200);
    const atoms = j.atoms as Row[];
    expect(atoms.map(({ id, resolved_from }) => ({ id, resolved_from }))).toEqual([
      { id: ABELIAN_CELL, resolved_from: "search" },
      { id: PLAN_CELL, resolved_from: "search" },
    ]);
    expect(atoms[0]).not.toHaveProperty("plan");
    expect(atoms[1]).toMatchObject({ plan: true });
    expect((j.depends as { total: number }).total).toBeGreaterThan(0); // the library atom's
  });
});

describe("a plan's own id answers with the plan and nothing else", () => {
  // "tauceti" inside every folder id, "module" inside PLAN_LAYER2: the statement pass
  // would find a library atom in each, and its declarations would become the hits. The
  // second row's label contains every folder id, so the search pass would find it.
  const withTauCetiName: BrainFixtureOpts = {
    planCell: true,
    prependLabels: [
      { id: ABELIAN_CELL, label: "TauCeti", f: 5, p: "path:Mathlib/Algebra/Group/Defs" },
      { id: MODULE_CELL, label: `Notes on ${PLAN_TOPIC}`, f: 7, p: "path:Mathlib/Algebra/Module/Defs" },
    ],
  };
  for (const id of [PLAN_CELL, PLAN_ROADMAP, PLAN_LAYER0, PLAN_LAYER1, PLAN_LAYER2, ...FOLDERS]) {
    it(`bridge and transfer: ${id}`, async () => {
      const atom = id.startsWith("path:") ? id : PLAN_CELL;
      for (const opts of [{ planCell: true }, withTauCetiName]) {
        const b = await bridge(id, opts);
        expect(b.status).toBe(200);
        expect(b.j.atoms).toEqual([planRow(atom)]);
        expect(b.j.nearest).toEqual([planRow(atom)]);
        expect(b.j).toMatchObject({ ok: true, match: "none", hits: [], depends: { partners: [], total: 0 } });
        const t = await toFormal(id, opts);
        expect(t.status).toBe(200);
        expect(t.j).toMatchObject({ ok: true, id: atom, match: "none", plan: true, hits: [] });
        expect(t.j).not.toHaveProperty("container");
        expect(t.j).not.toHaveProperty("suggestions");
        const back = await toInformal(id, opts);
        expect(back.status).toBe(200);
        expect(back.j).toMatchObject({ ok: true, id: atom, plan: true, hits: [] });
        expect(String(back.j.note)).toContain(id.startsWith("path:") ? "folder of Tau Ceti roadmaps" : "Tau Ceti roadmap");
        expect(String(back.j.note)).not.toContain("formal-only");
        expect(back.j).not.toHaveProperty("suggestions");
      }
    });
  }

  it("says what a plan and a folder of plans are, and lists the plan's containers", async () => {
    const plan = await toFormal(PLAN_CELL);
    expect(plan.j.containers).toEqual([PLAN_TOPIC]);
    expect(String(plan.j.note)).toContain("it plans a formalization");
    expect(String(plan.j.note)).not.toContain("folder of");
    const folder = await toFormal(PLAN_TOPIC);
    expect(String(folder.j.note)).toContain("folder of Tau Ceti roadmaps");
    expect(folder.j).not.toHaveProperty("containers");
  });

  it("still runs both passes for a library atom's own id", async () => {
    const { status, j } = await bridge(MODULE_CELL);
    expect(status).toBe(200);
    expect((j.atoms as Row[])[0]).toMatchObject({ id: MODULE_CELL });
    expect((j.hits as Row[]).length).toBeGreaterThan(0);
    const without = await bridge(MODULE_CELL, {});
    expect(j.hits).toEqual(without.j.hits);
  });
});

describe("every listing of a plan says plan: true", () => {
  const marked = (rows: unknown) =>
    (rows as Row[]).filter((r) => r.plan === true).map((r) => r.id);

  it("a search, promoted or not", async () => {
    for (const id of [PLAN_CELL, PLAN_LAYER2]) {
      const { j } = await ask(`/api/brain/search?q=${enc(id)}`);
      expect((j.hits as Row[])[0]).toMatchObject({ id: PLAN_CELL, plan: true });
      expect((j.hits as Row[])[0]).toHaveProperty("matched");
    }
    for (const id of FOLDERS) {
      const { j } = await ask(`/api/brain/search?q=${enc(id)}`);
      expect((j.hits as Row[])[0]).toMatchObject({ id, plan: true });
      expect((j.hits as Row[])[0]).toHaveProperty("matched");
    }
  });

  it("a formal_to_informal answer's suggestions", async () => {
    const { j } = await toInformal("No.Such.characters");
    expect(j.suggestions).toEqual([planRow(PLAN_CELL)]);
    expect(j).not.toHaveProperty("plan");
  });

  it("a filter's rows, cells and folders", async () => {
    const cells = await ask("/api/brain/filter?f=0&limit=500");
    expect(marked(cells.j.hits)).toEqual([PLAN_CELL]);
    expect((cells.j.hits as Row[]).length).toBeGreaterThan(1);
    const folders = await ask("/api/brain/filter?f=0&type=supercell&limit=500");
    expect(marked(folders.j.hits).sort()).toEqual([...FOLDERS].sort());
    expect((folders.j.hits as Row[]).length).toBeGreaterThan(FOLDERS.length);
  });

  it("a card, its synapse preview, a neighborhood and its rows", async () => {
    const roadmaps = [PLAN_CELL, PLAN_PARTNER2];
    for (const route of [`cell?key=${enc(MODULE_CELL)}`, `unit?key=${enc(MODULE_CELL)}`]) {
      const { j } = await ask(`/api/brain/${route}`);
      expect(marked(j.synapses_preview)).toEqual(roadmaps);
      expect(j).not.toHaveProperty("plan");
    }
    const near = await ask(`/api/brain/neighborhood?id=${enc(MODULE_CELL)}`);
    expect(marked(near.j.synapses)).toEqual(roadmaps);
    expect(near.j).not.toHaveProperty("plan");
    for (const id of [PLAN_CELL, PLAN_LAYER0, ...FOLDERS]) {
      for (const route of [`cell?key=${enc(id)}`, `unit?key=${enc(id)}`, `neighborhood?id=${enc(id)}`, `snippets?id=${enc(id)}`]) {
        const { status, j } = await ask(`/api/brain/${route}`);
        expect([route, status, j.plan]).toEqual([route, 200, true]);
      }
    }
    // the roadmap's own partner is a library cell, whatever kinds the bond has
    const own = await ask(`/api/brain/neighborhood?id=${enc(PLAN_CELL)}`);
    expect((own.j.synapses as Row[]).map((r) => r.id)).toEqual([MODULE_CELL]);
    expect(marked(own.j.synapses)).toEqual([]);
  });

  it("and no library answer carries the key", async () => {
    const supers = await ask("/api/brain/search?q=linear%20alg&type=supercell");
    expect(supers.j.hits).toContainEqual(expect.objectContaining({ id: LINALG_SUPER }));
    expect(JSON.stringify(supers.j.hits)).not.toContain('"plan"');
    const transfer = await toFormal("Vector space");
    expect(transfer.status).toBe(200);
    expect(transfer.j).not.toHaveProperty("plan");
    for (const route of ["filter?f=0&limit=500", "filter?f=0&type=supercell", `cell?key=${enc(MODULE_CELL)}`,
      `neighborhood?id=${enc(MODULE_CELL)}`, `snippets?id=${enc(MODULE_CELL)}`, "bridge?q=Vector%20space",
      "transfer?q=Module&direction=formal_to_informal"]) {
      const { status, j } = await ask(`/api/brain/${route}`, {});
      expect(status).toBe(200);
      expect(JSON.stringify(j)).not.toContain('"plan"');
    }
  });

  it("never the TauCeti library's own folder", async () => {
    const opts = { planCell: true, libraryTauCeti: true };
    const search = await ask("/api/brain/search?q=tauceti", opts);
    const folder = (search.j.hits as Row[]).find((x) => x.id === "path:TauCeti");
    expect(folder).toBeDefined();
    expect(folder).not.toHaveProperty("plan");
    const transfer = await toFormal("path:TauCeti", opts);
    expect(transfer.j).toMatchObject({ ok: true, match: "field", container: "path:TauCeti" });
    expect(transfer.j).not.toHaveProperty("plan");
    const filter = await ask("/api/brain/filter?f=0&type=supercell&limit=500", opts);
    expect(marked(filter.j.hits)).not.toContain("path:TauCeti");
  });
});
