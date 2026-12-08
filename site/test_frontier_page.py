#!/usr/bin/env python3
"""Contract checks for the generated Frontier queue UI."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BRAIN = ROOT / "brain"
if str(BRAIN) not in sys.path:
    sys.path.insert(0, str(BRAIN))
BUILDER = HERE / "build_brain_page.py"
PAGE = HERE / "out" / "brain.html"

import build_brain_page  # noqa: E402
import build_context  # noqa: E402
import stage_io  # noqa: E402
from test_build_context import _document  # noqa: E402


# Node harness for test_the_three_views_seat_and_list_library_partners_before_roadmaps:
# the page's own code, cut out of the generated brain.html and run against stubs.
_PAGE_VIEWS_HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
const html = fs.readFileSync(@@PAGE@@, "utf8");
const D3 = '<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>';
const s0 = html.indexOf("<script>", html.indexOf(D3)) + "<script>".length;
const JS = html.slice(s0, html.indexOf("</script>", s0));
function onlyOnce(hay, needle) {
  const i = hay.indexOf(needle);
  if (i < 0 || hay.indexOf(needle, i + 1) >= 0) throw new Error("not once: " + needle);
  return i;
}
const line = start => { const at = onlyOnce(JS, start); return JS.slice(at, JS.indexOf("\n", at)); };
const statement = start => { const at = onlyOnce(JS, start); return JS.slice(at, JS.indexOf(";\n", at) + 1); };
function fn(start) {
  const at = onlyOnce(JS, start);
  for (let i = JS.indexOf("{", at), depth = 0; i < JS.length; i++) {
    if (JS[i] === "{") depth++;
    else if (JS[i] === "}" && --depth === 0) return JS.slice(at, i + 1);
  }
  throw new Error("unbalanced " + start);
}
function block(fnText, from, to) {
  const a = fnText.indexOf(from), b = fnText.indexOf(to, a);
  if (a < 0 || b < 0) throw new Error("block " + from);
  return fnText.slice(a, b);
}
const card = block(fn("async function renderCellPanel(id, e) {"),
  "  // synapses, heaviest first", "  html += `<div id=\"community-slot\"></div>`;");
const sp = fn("async function renderSupercellPanel(p) {");
const folder = block(sp, "  const kinds = activeKinds(), provs = activeProv();\n  const syn = (sc.syn",
  "  html += `<div id=\"community-slot\"></div>`;");
const parts = [
  line("const PLAN_BIT = 1 << 16;"), statement("const isPlanId = id =>"),
  statement("const libraryFirst = (a, b) =>"), statement("const isPlanRow = r =>"),
  fn("function provClass(kind, prov, ev) {"), fn("function synVisible(e, kinds, provs) {"),
  line("const EGO_CAP = "), fn("async function renderCellEgo(seq, entry, anim) {"),
  fn("function dominantKind(kinds) {"), line("const SYN_COLOR = "),
  JS.slice(onlyOnce(JS, "const EDGE_STYLE = {"), JS.indexOf("};\n", onlyOnce(JS, "const EDGE_STYLE = {")) + 2),
  'const esc = s => String(s ?? "");\nconst synLabel = id => "@@" + id + "@@";',
  `function __card(e, nSyn) {\n  let html = "";\n${card}  return {syn, html};\n}`,
  `function __folder(sc) {\n  let html = "";\n${folder}  return {syn, html};\n}`,
  "globalThis.__api = {renderCellEgo, __card, __folder, isPlanRow, isPlanId};",
];
const stub = {selectAll: () => ({remove() {}})};
const ctx = {
  console, manifest: {prov: [], _meta: {caps: {synapses_per_cell: 400}}},
  activeKinds: () => new Set(["relates", "depends", "plan-mentions", "plan-xref"]),
  activeProv: () => new Set(), stageEl: {clientWidth: 0, clientHeight: 0},
  cellItem: id => ({id, type: "cell"}), gEdges: stub, gOverlay: stub, gBubbles: stub,
  drawNodes() {}, drawLabels() {}, renderEdges() {}, drawSelRing() {}, renderCrumb() {},
  updateFilterStat() {}, updateHiddenChip() {}, fadeIn() {}, renderPanel() {},
  statusEl: {textContent: ""}, layout: null, edgeStore: [], selectedId: null,
};
vm.createContext(ctx);
vm.runInContext(parts.join("\n"), ctx);
const api = ctx.__api;
const drawn = html => [...html.matchAll(/data-(?:sc)?syn="\d+">[\s\S]*?<span>@@([\s\S]*?)@@<\/span>/g)].map(m => m[1]);
const ids = rows => rows.map(s => s.id);
// shard order: two heavy roadmaps first, then 70 library partners whose weights RISE
const syn = [{id: "cell:tauceti:R/A", w: 900, kinds: {"plan-mentions": 900}},
             {id: "path:Plans/T", w: 800, kinds: {"plan-xref": 800}},
             ...Array.from({length: 70}, (_, i) => ({id: `cell:Q${i}`, w: i + 1, kinds: {relates: i + 1}}))];
const entry = rows => ({cell: {id: "cell:Q999", label: "x"}, syn: rows.map(s => ({...s})), counts: {syn: rows.length}});
async function ego(rows) {
  ctx.layout = null;
  await api.renderCellEgo(0, entry(rows), false);
  return ctx.layout.leaves.slice(1).map(l => l.data.id);
}
const c = api.__card(entry(syn), syn.length), f = api.__folder({syn: syn.map(s => ({...s}))});
const small = [{id: "cell:tauceti:R/A", w: 9, kinds: {"plan-mentions": 9}},
               {id: "cell:Q1", w: 1, kinds: {relates: 1}},
               {id: "path:Plans/T", w: 8, kinds: {"plan-xref": 8}},
               {id: "cell:Q2", w: 5, kinds: {depends: 5}}];
console.log(JSON.stringify({
  card: drawn(c.html), folder: drawn(f.html), card_all: ids(c.syn), folder_all: ids(f.syn),
  ego: await ego(syn),
  small: {card: drawn(api.__card(entry(small), 4).html), ego: await ego(small)},
  isPlanRow: [{id: "cell:plansource:X", f: 1 << 16}, {id: "cell:tauceti:X", f: 0},
              {id: "cell:Q1", f: 1}, {id: undefined},
              {id: "cell:decl:TauCeti:TauCeti.AddCircle.toCircle", f: 1},
              {id: "cell:Q9#tauceti:x", f: 0}, {id: "cell:taucetiLib", f: 0}].map(api.isPlanRow),
  isPlanId: ["cell:tauceti:X", "path:Plans", "path:Plans/T", "cell:taucetiLib", "path:PlansLib",
             "cell:Q9#tauceti:x"].map(api.isPlanId),
}));
"""


# Node harness for test_the_edge_form_offers_no_roadmap_for_a_refused_kind: the page's own
# renderCommunity and wireCommunity (with searchWikidata and submitCommunityEdge), cut out of
# the generated brain.html and driven with events over a stub DOM and a fake fetch (adapted
# from the lead's review harness for #231). Nothing leaves the process.
_PAGE_FORM_HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
const html = fs.readFileSync(@@PAGE@@, "utf8");
const D3 = '<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>';
const s0 = html.indexOf("<script>", html.indexOf(D3)) + "<script>".length;
const JS = html.slice(s0, html.indexOf("</script>", s0));
function onlyOnce(hay, needle) {
  const i = hay.indexOf(needle);
  if (i < 0 || hay.indexOf(needle, i + 1) >= 0) throw new Error("not once: " + needle);
  return i;
}
function fn(start) {
  const at = onlyOnce(JS, start);
  for (let i = JS.indexOf("{", at), depth = 0; i < JS.length; i++) {
    if (JS[i] === "{") depth++;
    else if (JS[i] === "}" && --depth === 0) return JS.slice(at, i + 1);
  }
  throw new Error("unbalanced " + start);
}
const stmt = start => { const at = onlyOnce(JS, start); return JS.slice(at, JS.indexOf(";\n", at) + 1); };
const upTo = (start, end) => { const at = onlyOnce(JS, start); return JS.slice(at, JS.indexOf(end, at) + end.length); };
const line = start => { const at = onlyOnce(JS, start); return JS.slice(at, JS.indexOf("\n", at)); };
const parts = [stmt("const esc = s =>"), line("const PLAN_BIT = 1 << 16;"), stmt("const isPlanId = id =>"),
  stmt("const isPlanRow = r =>"), stmt("const PLAN_REFUSED_KINDS = "),
  upTo("const COMMUNITY_KINDS_UI = [", "];\n"), upTo("const XREF_DB_OPTIONS = [", "];\n"),
  fn("async function searchWikidata(q) {"), fn("async function submitCommunityEdge(payload) {"),
  fn("function communityTargetHtml(other, nodeLabels) {"), fn("async function renderCommunity(apiId, panelId) {"),
  fn("function wireCommunity(apiId, panelId) {"),
  "globalThis.__api = {renderCommunity, PLAN_REFUSED_KINDS};"];
const unesc = s => s.replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&lt;/g, "<")
  .replace(/&gt;/g, ">").replace(/&amp;/g, "&");
function makeEl(id) {
  const el = {
    id, value: "", textContent: "", disabled: false, checked: false, style: {}, dataset: {},
    _ls: {}, _html: "", _hits: [],
    addEventListener(t, f) { (this._ls[t] ||= []).push(f); },
    fire(t, ev = {}) { return Promise.all((this._ls[t] || []).map(f => f(ev))); },
    querySelectorAll(sel) { return sel === ".cf-hit" ? this._hits : []; },
  };
  Object.defineProperty(el, "innerHTML", {
    get() { return this._html; },
    set(v) {
      this._html = v;
      if (this.id === "community-slot") buildForm(v);
      this._hits = [...String(v).matchAll(/<div class="cf-hit"((?: data-[a-z]+="[^"]*")*)>/g)].map(m => {
        const ds = {};
        for (const a of m[1].matchAll(/ data-([a-z]+)="([^"]*)"/g)) ds[a[1]] = unesc(a[2]);
        const hit = makeEl("hit");
        hit.dataset = ds;
        return hit;
      });
    },
  });
  return el;
}
let doc = {};
function buildForm(h) {
  doc = {"community-slot": doc["community-slot"]};
  for (const m of h.matchAll(/id="([a-z0-9-]+)"/g)) doc[m[1]] = doc[m[1]] || makeEl(m[1]);
  const sel = /<select id="cf-kind">([\s\S]*?)<\/select>/.exec(h);
  if (sel && doc["cf-kind"]) {
    doc["cf-kind"]._options = [...sel[1].matchAll(/<option value="([^"]+)">/g)].map(m => m[1]);
    doc["cf-kind"].value = doc["cf-kind"]._options[0];
  }
  const db = /<select id="cf-db">([\s\S]*?)<\/select>/.exec(h);
  if (db && doc["cf-db"]) doc["cf-db"].value = /<option value="([^"]+)">/.exec(db[1])[1];
}
const BRAIN_HITS = [   // as the Worker answers /api/brain/search: plan hits say plan: true
  {id: "cell:Q18848", label: "Vector space", supercell: "path:Mathlib/LinearAlgebra"},
  {id: "path:Mathlib/LinearAlgebra", kind: "supercell", label: "Linear algebra"},
  {id: "cell:tauceti:TauCetiRoadmap/LinearAlgebra", label: "Vector spaces roadmap", plan: true},
  {id: "path:Plans/TauCeti/math.RA", kind: "supercell", label: "math.RA", plan: true},
];
const WD_HITS = [{id: "Q125977", label: "vector space", description: "basic algebraic structure"}];
let posts = [], timers = [];
const fakeFetch = async (url, opts = {}) => {
  url = String(url);
  if (url.startsWith("/api/brain/search?"))
    return {ok: true, status: 200, json: async () => ({ok: true, hits: BRAIN_HITS.map(h => ({...h}))})};
  if (url.startsWith("https://www.wikidata.org/"))
    return {ok: true, status: 200, json: async () => ({search: WD_HITS.map(h => ({...h}))})};
  if (url === "/api/brain/edge" && opts.method === "POST") {
    posts.push(JSON.parse(opts.body));
    return {ok: true, status: 200, json: async () => ({ok: true})};
  }
  throw new Error("unexpected fetch " + url);
};
const ctx = {
  console, fetch: fakeFetch, encodeURIComponent, JSON, Promise, String, Number, Set, Map,
  setTimeout: f => { timers.push(f); return timers.length; }, clearTimeout: () => {},
  $: sel => sel.startsWith("#") ? (doc[sel.slice(1)] || null) : null,
  currentUser: {name: "tester"}, lastPanelId: null, labelById: null,
  XREF_NAME: {}, enrichEvidence() {}, navigate() {}, confirm: () => true,
  deleteCommunityEdge: async () => {},
  fetchCommunityEdges: async () => ({edges: [], shared: [], nodeLabels: {}, self: null}),
};
vm.createContext(ctx);
vm.runInContext(parts.join("\n"), ctx);
const api = ctx.__api;
async function flush() {
  for (let k = 0; k < 5; k++) {
    const t = timers; timers = [];
    for (const f of t) await f();
    await new Promise(r => setImmediate(r));
  }
}
async function form(panelId, labelsRow) {
  posts = []; timers = [];
  ctx.lastPanelId = panelId;
  ctx.labelById = new Map(labelsRow ? [[panelId, labelsRow]] : []);
  doc = {"community-slot": makeEl("community-slot")};
  await api.renderCommunity("apiid:" + panelId, panelId);
  return doc["cf-kind"] ? doc["cf-kind"]._options : null;
}
const shown = () => doc["cf-hits"]._hits.map(h => h.dataset.id);
async function setKind(k) { doc["cf-kind"].value = k; await doc["cf-kind"].fire("change"); }
async function type(q) { doc["cf-target"].value = q; await doc["cf-target"].fire("input"); await flush(); }
async function pick(id) {
  const h = doc["cf-hits"]._hits.find(x => x.dataset.id === id);
  if (h) await h.fire("click");
  return !!h;
}
async function submit() {
  posts = []; doc["cf-msg"].textContent = ""; await doc["cf-submit"].fire("click"); await flush();
  return {msg: doc["cf-msg"].textContent, posts: posts.map(p => [p.kind, p.dst])};
}
const ROAD = "cell:tauceti:TauCetiRoadmap/LinearAlgebra", FOLD = "path:Plans/TauCeti/math.RA";
const LIB = ["cell:Q18848", {id: "cell:Q18848", label: "Vector space", f: 33944, p: "path:Mathlib/LinearAlgebra"}];
const R = {kinds: {}, hits: {}, stale: {}};
for (const [name, pid, row] of [
  ["library cell", ...LIB], ["roadmap", ROAD, {id: ROAD, label: "r", f: 65536}],
  ["roadmap by its id alone", ROAD, {id: ROAD, label: "r"}], ["roadmap without a labels row", ROAD, null],
  ["plan by its bit alone", "cell:plansource:X", {id: "cell:plansource:X", label: "r", f: 65536}],
  ["path:Plans folder", "path:Plans/TauCeti", null], ["path:Plans root", "path:Plans", null],
  ["library folder path:PlansX", "path:PlansX", null]]) R.kinds[name] = await form(pid, row);
for (const k of ["formalizes", "relates", "xref", "mentions", "matches", "cites"]) {
  await form(...LIB); await setKind(k); await type("vector"); R.hits[k] = shown();
}
for (const [target, k] of [[ROAD, "matches"], [ROAD, "formalizes"], [FOLD, "matches"], [FOLD, "formalizes"],
                           [ROAD, "relates"], [ROAD, "cites"]]) {
  await form(...LIB); await setKind("relates"); await type("vector");
  const picked = await pick(target);
  await setKind(k);
  R.stale[`${target} -> ${k}`] = {picked, ...(await submit())};
}
// a library hit, then a Wikidata hit, picked after a roadmap is sent under matches
await form(...LIB); await setKind("relates"); await type("vector"); await pick(ROAD);
await type("vector"); await pick("cell:Q18848"); await setKind("matches");
R.library_after_roadmap = await submit();
await form(...LIB); await setKind("relates"); await type("vector"); await pick(ROAD);
await type("vector"); await pick("Q125977"); await setKind("formalizes");
R.wikidata_after_roadmap = await submit();
// hits shown under relates, the kind then changed to matches: a roadmap picked from them
await form(...LIB); await setKind("relates"); await type("vector"); await setKind("matches");
R.shown_then_changed = {picked: await pick(ROAD), ...(await submit())};
console.log(JSON.stringify(R));
"""


# Node harness for test_the_plan_chrome_shows_for_a_plan_by_its_bit_or_its_id: the page's own
# ensureLabels with its plan check, releaseJson stubbed to serve a labels.json (adapted from
# the lead's review harness for #231).
_HAS_PLANS_HARNESS = r"""
import fs from "node:fs";
import vm from "node:vm";
const html = fs.readFileSync(@@PAGE@@, "utf8");
const D3 = '<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>';
const s0 = html.indexOf("<script>", html.indexOf(D3)) + "<script>".length;
const JS = html.slice(s0, html.indexOf("</script>", s0));
function onlyOnce(needle) {
  const i = JS.indexOf(needle);
  if (i < 0 || JS.indexOf(needle, i + 1) >= 0) throw new Error("not once: " + needle);
  return i;
}
const line = s => { const at = onlyOnce(s); return JS.slice(at, JS.indexOf("\n", at)); };
const stmt = s => { const at = onlyOnce(s); return JS.slice(at, JS.indexOf(";\n", at) + 1); };
function fn(start) {
  const at = onlyOnce(start);
  for (let i = JS.indexOf("{", at), depth = 0; i < JS.length; i++) {
    if (JS[i] === "{") depth++;
    else if (JS[i] === "}" && --depth === 0) return JS.slice(at, i + 1);
  }
  throw new Error("unbalanced " + start);
}
const code = [
  "let labels = null, labelById = null;",
  line("const PLAN_BIT = 1 << 16;"), line("let hasPlans = "),
  fn("async function ensureLabels() {"),
  stmt("const isPlanId = id =>"), stmt("const isPlanRow = r =>"),
  "globalThis.__run = async rows => { labels = null; labelById = null; globalThis.__rows = rows;" +
  " for (const e of globalThis.__ui) e.style.display = 'none'; await ensureLabels();" +
  " return {hasPlans, display: globalThis.__ui.map(e => e.style.display)}; };",
].join("\n");
const ui = [0, 1, 2, 3].map(() => ({style: {display: "none"}}));
const ctx = {__ui: ui, Map, releaseJson: async () => JSON.parse(JSON.stringify(ctx.__rows)),
  document: {querySelectorAll: sel => (sel === ".plan-ui" ? ui : [])}};
vm.createContext(ctx);
vm.runInContext(code, ctx);
const sets = {
  bit_only: [{id: "cell:Q1", f: 1}, {id: "cell:plansource:X", f: 65536}],
  id_only: [{id: "cell:Q1", f: 1}, {id: "cell:tauceti:X"}],
  id_only_f0: [{id: "cell:Q1", f: 1}, {id: "cell:tauceti:X", f: 0}],
  both: [{id: "cell:tauceti:X", f: 65536}],
  none: [{id: "cell:Q1", f: 1}, {id: "cell:decl:TauCeti:TauCeti.AddCircle.toCircle", f: 1},
         {id: "cell:taucetiLib", f: 0}, {id: "cell:Q9#tauceti:x"}],
  empty: [],
};
const out = {};
for (const [k, rows] of Object.entries(sets)) out[k] = await ctx.__run(rows);
console.log(JSON.stringify(out));
"""


class FrontierPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run([sys.executable, str(BUILDER)], cwd=ROOT, check=True,
                       capture_output=True, text=True)
        cls.html = PAGE.read_text(encoding="utf-8")

    def test_candidate_first_sort_is_primary_in_every_mode(self):
        self.assertIn("const bySuitability = (a, b)", self.html)
        self.assertRegex(
            self.html,
            r'if \(flSort === "az"\)\s+rows\.sort\(\(a, b\) => bySuitability\(a, b\) \|\|',
        )
        self.assertRegex(
            self.html,
            r'else if \(flSort === "evidence"\)\s+rows\.sort\(\(a, b\) => bySuitability\(a, b\) \|\|',
        )
        self.assertRegex(
            self.html,
            r'else\s+rows\.sort\(\(a, b\) => bySuitability\(a, b\) \|\|',
        )

    def test_plan_chrome_and_the_plan_filter_need_a_release_with_plans(self):
        # every piece of plan chrome starts hidden; ensureLabels shows it only for a
        # release whose labels.json holds a plan cell (by the bit or the id, isPlanRow)
        chrome = re.findall(r'<[a-z]+ class="[^"]*\bplan-ui\b[^"]*"([^>]*)>', self.html)
        self.assertEqual(len(chrome), 4)
        for attrs in chrome:
            self.assertIn('style="display:none"', attrs)
        self.assertIn("hasPlans = labels.some(r2 => isPlanRow(r2));", self.html)
        self.assertIn('el.style.display = hasPlans ? "" : "none"', self.html)
        # an f=65536 link on a release without plans must not leave an empty map behind a
        # hidden chip: both places that read the hash's mask drop the plan bit then
        reads = [m.start() for m in re.finditer(r"filterMask = h\.f;", self.html)]
        self.assertEqual(len(reads), 2)
        for at in reads:
            nxt = self.html[at:at + 400]
            self.assertRegex(nxt, r"if \((labels && )?!hasPlans\) filterMask &= ~PLAN_BIT;")
        self.assertIn("filterMask = h.f;\n  if (!hasPlans) filterMask &= ~PLAN_BIT;", self.html)
        self.assertIn("filterMask = h.f;\n  // a plan-bit link", self.html)

    def test_the_plan_chrome_shows_for_a_plan_by_its_bit_or_its_id(self):
        harness = _HAS_PLANS_HARNESS.replace("@@PAGE@@", json.dumps(str(PAGE)))
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as fh:
            fh.write(harness)
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(["node", str(script_path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        shown = {"hasPlans": True, "display": [""] * 4}
        hidden = {"hasPlans": False, "display": ["none"] * 4}
        self.assertEqual(json.loads(result.stdout), {
            "bit_only": shown, "id_only": shown, "id_only_f0": shown, "both": shown,
            "none": hidden, "empty": hidden})

    def test_the_human_provenance_title_names_roadmaps_only_on_plan_bonds(self):
        self.assertIn(
            'human: "human-curated (Wikidata property/claim or a source attribute in Mathlib)"',
            self.html)
        self.assertIn('t.kind && t.kind.startsWith("plan-")\n      ? "human-curated (a line a '
                      'Tau Ceti roadmap states', self.html)

    def test_a_roadmap_form_offers_none_of_the_kinds_the_api_refuses_on_one(self):
        # the API refuses xref, matches and formalizes on a plan (wiki/src/brain-edits.ts),
        # so a roadmap's form hides them (brain/test_harvest.py keeps the lists equal)
        self.assertIn('const PLAN_REFUSED_KINDS = ["xref", "matches", "formalizes"];', self.html)
        self.assertIn("const planPanel = isPlanRow(labelById && labelById.get(panelId)) || isPlanId(panelId);",
                      self.html)
        self.assertIn("COMMUNITY_KINDS_UI.filter(([k]) => !PLAN_REFUSED_KINDS.includes(k))", self.html)
        self.assertIn('kindsUi.map(([k, l]) => `<option value="${k}">', self.html)
        self.assertNotIn('COMMUNITY_KINDS_UI.map(([k, l]) => `<option', self.html)

    def test_the_connection_picker_names_a_roadmap_and_offers_none_for_a_refused_kind(self):
        self.assertIn('type: h.plan ? "Tau Ceti plan" : h.type})),', self.html)
        # a library panel's target search drops roadmaps for matches or formalizes, and a
        # roadmap picked before the type changed is refused before the request
        self.assertIn("if (PLAN_REFUSED_KINDS.includes(kindSel.value)) brainHits = brainHits.filter(h => !h.plan);",
                      self.html)
        self.assertIn("tid.value = el.dataset.id; tid.dataset.plan = el.dataset.plan;", self.html)
        self.assertIn('tid.value = ""; tid.dataset.plan = "";', self.html)
        self.assertIn("if (tid.dataset.plan && PLAN_REFUSED_KINDS.includes(kind)) {", self.html)

    def test_the_edge_form_offers_no_roadmap_for_a_refused_kind(self):
        harness = _PAGE_FORM_HARNESS.replace("@@PAGE@@", json.dumps(str(PAGE)))
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as fh:
            fh.write(harness)
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(["node", str(script_path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        got = json.loads(result.stdout)
        every = ["formalizes", "relates", "xref", "mentions", "matches", "cites"]
        allowed = ["relates", "mentions", "cites"]
        # a roadmap or a path:Plans container, by its bit or its id, offers only these
        self.assertEqual(got["kinds"], {
            "library cell": every, "roadmap": allowed, "roadmap by its id alone": allowed,
            "roadmap without a labels row": allowed,
            "plan by its bit alone": allowed, "path:Plans folder": allowed,
            "path:Plans root": allowed, "library folder path:PlansX": every})
        road = ["cell:tauceti:TauCetiRoadmap/LinearAlgebra", "path:Plans/TauCeti/math.RA"]
        library = ["cell:Q18848", "path:Mathlib/LinearAlgebra"]
        # the picker lists no roadmap under matches or formalizes (xref takes no search)
        for kind in ("matches", "formalizes"):
            self.assertEqual(got["hits"][kind], library + ["Q125977"], kind)
        for kind in allowed:
            self.assertEqual(got["hits"][kind], library + road + ["Q125977"], kind)
        # a roadmap picked under relates, the kind then changed to a refused one, is
        # stopped before the request and says why; under an allowed kind it is sent
        stop = {"msg": "a Tau Ceti roadmap takes relates, mentions or cites", "posts": []}
        for target in road:
            for kind in ("matches", "formalizes"):
                self.assertEqual(got["stale"][f"{target} -> {kind}"], {"picked": True, **stop})
        self.assertEqual(got["stale"][f"{road[0]} -> relates"]["posts"], [["relates", road[0]]])
        self.assertEqual(got["stale"][f"{road[0]} -> cites"]["posts"], [["cites", road[0]]])
        # a later library or Wikidata pick clears the roadmap flag and is sent
        self.assertEqual(got["library_after_roadmap"]["posts"], [["matches", "cell:Q18848"]])
        self.assertEqual(got["wikidata_after_roadmap"]["posts"], [["formalizes", "Q125977"]])
        # hits shown before the kind changed are not refiltered, but the guard stops one
        self.assertEqual(got["shown_then_changed"], {"picked": True, **stop})

    def test_the_three_views_seat_and_list_library_partners_before_roadmaps(self):
        # renderCellEgo runs whole, and the card's and the folder's synapse sections run
        # verbatim, cut out of the generated page; the rows they draw are read back. The
        # shard order below is NOT by weight, so a view that re-sorts by weight, or cuts
        # before it sorts, draws something else.
        harness = _PAGE_VIEWS_HARNESS.replace("@@PAGE@@", json.dumps(str(PAGE)))
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as fh:
            fh.write(harness)
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(["node", str(script_path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        got = json.loads(result.stdout)
        lib = [f"cell:Q{i}" for i in range(70)]
        # the card and the folder list every library partner in shard order, then the
        # roadmaps in shard order; the card draws its first 40, the folder its first 30
        self.assertEqual(got["card"], lib[:40])
        self.assertEqual(got["folder"], lib[:30])
        self.assertEqual(got["card_all"], lib + ["cell:tauceti:R/A", "path:Plans/T"])
        self.assertEqual(got["folder_all"], lib + ["cell:tauceti:R/A", "path:Plans/T"])
        # the ego view seats the first 60 of that order: no roadmap
        self.assertEqual(got["ego"], lib[:60])
        self.assertEqual(got["small"], {"card": ["cell:Q1", "cell:Q2", "cell:tauceti:R/A", "path:Plans/T"],
                                        "ego": ["cell:Q1", "cell:Q2", "cell:tauceti:R/A", "path:Plans/T"]})
        # a labels row is a plan by its bit or its id, as the Worker reads one
        # a TauCeti library decl cell and ids that only contain "tauceti" are no plan
        self.assertEqual(got["isPlanRow"], [True, True, False, False, False, False, False])
        self.assertEqual(got["isPlanId"], [True, True, True, False, False, False])

    def test_a_card_lists_every_roadmap_after_every_library_partner(self):
        # the order is the partner's id, as the API's planRank reads it: a roadmap card's
        # library partners carry plan-* kinds and still come first
        start = self.html.index("const isPlanId = id =>")
        end = self.html.index("\n", self.html.index("const libraryFirst = "))
        harness = self.html[start:end] + """
const lib = {id: "cell:Q1", w: 2, kinds: {"plan-mentions": 2}};
const road = {id: "cell:tauceti:TauCetiRoadmap/B", w: 9, kinds: {"plan-depends": 9}};
const folder = {id: "path:Plans/TauCeti", w: 8, kinds: {"plan-xref": 8}};
const other = {id: "path:PlansLib", w: 1, kinds: {relates: 1}};
const own = [road, lib].sort(libraryFirst).map(s => s.id);
const card = [folder, road, lib, other].sort(libraryFirst).map(s => s.id);
const plain = [{id: "cell:Q3"}, {id: "cell:Q2"}, {id: "cell:Q4"}].sort(libraryFirst).map(s => s.id);
console.log(JSON.stringify({own, card, plain, bad: isPlanId(undefined)}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(harness)
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(["node", str(script_path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "own": ["cell:Q1", "cell:tauceti:TauCetiRoadmap/B"],
            "card": ["cell:Q1", "path:PlansLib", "path:Plans/TauCeti", "cell:tauceti:TauCetiRoadmap/B"],
            "plain": ["cell:Q3", "cell:Q2", "cell:Q4"],
            "bad": False,
        })
        # every view that lists or seats partners sorts by it before it cuts
        self.assertEqual(self.html.count(".sort(libraryFirst);"), 2)
        self.assertIn(".sort((x, y) => libraryFirst({id: x.b}, {id: y.b}));\n"
                      "  const skipped = Math.max(0, shown.length - EGO_CAP);", self.html)
        self.assertNotIn("planSyn", self.html)

    def test_assessment_is_visible_and_deprioritized_rows_are_not_filtered(self):
        self.assertIn(">assessment</span>", self.html)
        self.assertIn("candidates · ${reviewN.toLocaleString()} review needed", self.html)
        self.assertIn("Every structural frontier cell remains searchable", self.html)
        self.assertIn('class="flsuit ${row.suitability.candidate ?', self.html)
        self.assertNotIn("if (!suitability.candidate) continue", self.html)

    def test_library_rescoring_does_not_mutate_suitability(self):
        score_cells = self.html.index("function scoreCells(")
        active_prox = self.html.index("function activeProxFor(")
        suitability = self.html.index("const SUITABILITY_LABELS")
        self.assertNotIn("suitability", self.html[score_cells:active_prox])
        self.assertGreater(suitability, active_prox)

    def test_release_selector_pins_one_immutable_page_session(self):
        self.assertIn('const RELEASE_SELECTOR_URL = "/assets/brain/current.json"', self.html)
        self.assertIn('fetch(RELEASE_SELECTOR_URL, {cache: "no-cache"})', self.html)
        self.assertEqual(self.html.count("await selectRelease()"), 1)
        self.assertIn('const namespace = v2 ? selector.manifest_sha256 : match[1]', self.html)
        self.assertIn('const releaseBase = "/assets/brain/releases/" + namespace + "/"', self.html)
        self.assertIn('await sha256Hex(manifestBytes) !== selector.manifest_sha256', self.html)
        self.assertIn('RELEASE_ARTIFACTS = artifacts', self.html)
        self.assertIn('bytes.byteLength !== expected.bytes', self.html)
        self.assertIn('await sha256Hex(bytes) !== expected.sha256', self.html)
        self.assertIn('"wikilean.release.v1", releaseManifest, ["release_id", "attestations", "created_at"]', self.html)
        self.assertIn('crypto.subtle.digest("SHA-256", bytes)', self.html)
        self.assertIn('"wikilean\\0" + domain + "\\0canonical-json-v1\\0"', self.html)
        self.assertNotIn('"wikilean\\\\0" + domain', self.html)
        self.assertIn('releaseJson("cells/manifest.json")', self.html)
        self.assertIn('releaseJson("sources.json")', self.html)
        self.assertIn('...(v2 ? ["manifest_sha256"] : []), "manifest"]', self.html)
        self.assertIn('Object.keys(selector).some(key => !allowed.has(key))', self.html)
        self.assertIn('selector.previous_manifest_sha256 === selector.manifest_sha256', self.html)
        self.assertIn('"audited_at" in selector', self.html)
        self.assertIn('...(v2 ? ["previous_manifest_sha256"] : []), "previous_manifest"]', self.html)
        self.assertIn('releaseManifest.release_id !== selector.release_id', self.html)
        self.assertIn('releaseEl.textContent = `release ${RELEASE_HEX.slice(0, 12)}`', self.html)
        self.assertIn("releaseEl.title = RELEASE_ID", self.html)
        self.assertNotIn('const BASE = "/assets/brain/cells/"', self.html)
        self.assertNotIn('const SOURCES_URL = "/assets/brain/sources.json"', self.html)
        self.assertNotIn("selector_id", self.html)
        self.assertNotIn('"updated_at" in selector', self.html)
        self.assertNotIn("await fetchManifest(); } catch { return null; }", self.html)

    def test_release_json_rejects_tampered_declared_asset(self):
        start = self.html.index('const RELEASE_SELECTOR_URL = "/assets/brain/current.json"')
        end = self.html.index('const ROOTS_ID = "__libs__"')
        harness = self.html[start:end] + """
RELEASE_BASE = "https://example.test/assets/brain/releases/exact/";
RELEASE_ARTIFACTS = new Map([["cells/labels.json", {
  bytes: 2,
  sha256: "0000000000000000000000000000000000000000000000000000000000000000"
}]]);
globalThis.fetch = async () => new Response("[]", {status: 200});
(async () => {
  try {
    await releaseJson("cells/labels.json");
    process.exitCode = 2;
  } catch (error) {
    if (!String(error).includes("does not match the release manifest")) {
      console.error(error);
      process.exitCode = 3;
    }
  }
})();
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(harness)
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(
            ["node", str(script_path)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_generated_inline_script_parses(self):
        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", self.html,
                             flags=re.DOTALL)
        self.assertGreaterEqual(len(scripts), 2)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            for script in scripts:
                fh.write(script)
                fh.write("\n")
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(["node", "--check", str(script_path)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_context_mode_writes_only_the_owned_output(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            context_path = base / "build-context.json"
            document = _document(base)
            context_path.write_bytes(build_context.canonical_json_bytes(document))
            for root in ("code", "input", "output", "scratch"):
                (base / root).mkdir()

            previous_umask = os.umask(0o777)
            try:
                self.assertEqual(
                    build_brain_page._cli(
                        [
                            "--build-context",
                            str(context_path),
                            "--stage-id",
                            "brain-page",
                        ]
                    ),
                    0,
                )
            finally:
                os.umask(previous_umask)
            output = base / "output/site/out/brain.html"
            self.assertEqual(output.read_text(encoding="utf-8"), build_brain_page.HTML)
            self.assertEqual(output.stat().st_mode & 0o777, 0o644)
            self.assertEqual((base / "output/site").stat().st_mode & 0o777, 0o700)
            self.assertEqual(
                (base / "scratch/brain-page").stat().st_mode & 0o777,
                0o700,
            )
            self.assertFalse((base / "scratch/brain-page/publish").exists())

            output.write_text("competitor", encoding="utf-8")
            with self.assertRaisesRegex(FileExistsError, "already exists"):
                build_brain_page._cli(
                    [
                        "--build-context",
                        str(context_path),
                        "--stage-id",
                        "brain-page",
                    ]
                )
            self.assertEqual(output.read_text(encoding="utf-8"), "competitor")

    def test_context_mode_rejects_stage_contract_drift(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            document = copy.deepcopy(_document(base))
            stage = next(item for item in document["stages"] if item["id"] == "brain-page")
            stage["program"] = "site/not-the-page-builder.py"
            document["generation_id"] = build_context.generation_identity(document)
            context_path = base / "build-context.json"
            context_path.write_bytes(build_context.canonical_json_bytes(document))
            for root in ("code", "input", "output", "scratch"):
                (base / root).mkdir()

            with self.assertRaisesRegex(build_context.BuildContextError, "program is"):
                build_brain_page._cli(
                    [
                        "--build-context",
                        str(context_path),
                        "--stage-id",
                        "brain-page",
                    ]
                )

    def test_context_mode_rolls_back_when_directory_sync_fails(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            context_path = base / "build-context.json"
            context_path.write_bytes(
                build_context.canonical_json_bytes(_document(base))
            )
            for root in ("code", "input", "output", "scratch"):
                (base / root).mkdir()
            output = base / "output/site/out/brain.html"
            real_fsync_directory = stage_io.fsync_directory
            failed = False

            def fail_after_publish(path: Path) -> None:
                nonlocal failed
                if (
                    not failed
                    and Path(path).resolve() == output.parent.resolve()
                    and output.exists()
                ):
                    failed = True
                    raise OSError("injected output directory fsync failure")
                real_fsync_directory(path)

            with mock.patch.object(
                stage_io, "fsync_directory", side_effect=fail_after_publish
            ), self.assertRaisesRegex(OSError, "injected output"):
                build_brain_page._cli(
                    [
                        "--build-context",
                        str(context_path),
                        "--stage-id",
                        "brain-page",
                    ]
                )

            self.assertTrue(failed)
            self.assertFalse(output.exists())
            self.assertFalse((base / "scratch/brain-page/publish").exists())


if __name__ == "__main__":
    unittest.main()
