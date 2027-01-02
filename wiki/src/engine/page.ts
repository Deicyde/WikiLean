// Assembles the full article page around the engine-wrapped body. Mirrors
// render.py's PAGE_TEMPLATE + client_data, but links /assets/style.css and
// /assets/script.js externally (served as static assets) instead of inlining —
// the annotation wrapping in <main> is byte-identical to the static site.

import { isNativeItem, legacyAnchorOccurrences } from "../native-companion.js";
import { accessibleArticleBody } from "./a11y.js";
import { formalLinks } from "./formal-links.js";
import { htmlEscape } from "./html.js";
import { SEARCHBOX_CSS, SEARCHBOX_HTML, SEARCHBOX_SCRIPT } from "./searchbox.js";
import { siteHeader } from "../site-shell.js";
import type { Annotation } from "./types.js";

export const BASE_URL = "https://wikilean.jackmccarthy.org";
const MATHLIB_DOCS = "https://leanprover-community.github.io/mathlib4_docs";

// Build a mathlib4_docs URL from a module path + decl name. `module`/`decl`
// are annotation-controlled and end up in an href attribute, so each path
// segment and the fragment must be URL-encoded to guarantee the result can
// never contain attribute-breaking characters (" < > space etc.). The "/"
// separators between module segments, the ".html" suffix, and the "#" fragment
// separator are kept literal. mathlib4_docs anchors use the raw dotted decl
// name in the fragment; encodeURIComponent leaves alphanumerics, ".", "_", "-"
// and "~" untouched, so a normal decl like "Ideal.IsPrime" is preserved exactly.
export function mathlibDocsUrl(module?: string | null, decl?: string | null): string | null {
  if (!module) return null;
  const rel = module.split(".").map(encodeURIComponent).join("/") + ".html";
  return decl ? `${MATHLIB_DOCS}/${rel}#${encodeURIComponent(decl)}` : `${MATHLIB_DOCS}/${rel}`;
}

interface ClientAnno {
  formal_links?: Array<{target: string; label: string; url?: string}>;
  // Stable annotation id — lets the anonymous flag form target a specific
  // annotation (POST /api/flag/:slug). Inert in rendering.
  id?: string;
  status: string;
  label?: string;
  kind?: string;
  note?: string;
  proof_note?: string;
  provenance?: string;
  match_kind?: string;
  decl?: string;
  module?: string;
  mathlib_url?: string;
}

export function buildClientData(annotations: Annotation[]): Array<ClientAnno | null> {
  const out: Array<ClientAnno | null> = [];
  for (const a of annotations) {
    // Human-deletion tombstones (status="rejected") must not ship to
    // anonymous readers — they're unrendered noise and would leak vetoed
    // content. A null placeholder (not a filter) keeps the array index-
    // aligned with data-anno-indices in the wrapped HTML; tombstones are
    // never wrapped, so no index references the null, and script.js
    // .filter(Boolean)s its lookups anyway. Mirrored in render.py client_data.
    if (a.status === "rejected") {
      out.push(null);
      continue;
    }
    if (isNativeItem(a)) {
      const item: ClientAnno = { status: a.status, formal_links: formalLinks(a) };
      for (const key of ["id", "label", "kind", "note", "provenance", "match_kind"] as const)
        if (typeof a[key] === "string" && a[key]) item[key] = a[key];
      const first = item.formal_links!.find(link => link.url);
      if (first) item.mathlib_url = first.url; // Existing alt-click navigation.
      if (item.formal_links!.length) item.decl = item.formal_links![0].label;
      out.push(item);
      continue;
    }
    const m = a.mathlib ?? {};
    const decl = m.decl || a.decl;
    const module = m.module || a.module;
    const item: ClientAnno = { status: a.status };
    if (typeof a.id === "string") item.id = a.id;
    for (const k of ["label", "kind", "note", "proof_note", "provenance"] as const) {
      if (a[k]) item[k] = a[k] as string;
    }
    if (m.match_kind) item.match_kind = m.match_kind;
    if (decl) item.decl = decl;
    if (module) item.module = module;
    const url = mathlibDocsUrl(module, decl);
    if (url) item.mathlib_url = url;
    out.push(item);
  }
  return out;
}

// Embed JSON in <script> safely (mirrors render.py._safe_json_for_script).
function safeJsonForScript(obj: unknown): string {
  return JSON.stringify(obj).replaceAll("</", "<\\/");
}

export interface PageInput {
  slug: string;
  displayTitle: string;
  wikipediaTitle: string;
  revid?: number | null;
  body: string; // engine-wrapped <main> content
  annotations: Annotation[];
  matched: boolean[];
  wpHtml: string; // absolutized source, for the unannotated-math count
}

export function renderArticlePage(input: PageInput): string {
  const { slug, displayTitle, wikipediaTitle, body, annotations, matched, wpHtml } = input;

  // "rejected" (human-deletion tombstone) is deliberately absent from
  // `counts`, so tombstones never reach the header badges or `desc`.
  const counts = { formalized: 0, partial: 0, not_formalized: 0 } as Record<string, number>;
  for (const a of annotations) {
    if (a.status in counts) counts[a.status] += 1;
  }
  const nTotal = counts.formalized + counts.partial + counts.not_formalized;

  // Trust signal (P2): the "N/M human-reviewed" header badge. N = non-rejected
  // annotations whose provenance is EXACTLY 'human' (the invariant enum —
  // 'ai-moderated' deliberately does not count), M = all non-rejected
  // annotations. Rendered even at 0/M — honesty about AI-only pages is the
  // point. Tombstones are excluded from both sides, mirroring `counts` above.
  let nHuman = 0;
  let nLive = 0;
  for (const a of annotations) {
    if (a.status === "rejected") continue;
    nLive += 1;
    if (a.provenance === "human") nHuman += 1;
  }

  const nDisplayTotal = (wpHtml.match(/<span class="mwe-math-element mwe-math-element-block">/g) ?? []).length;
  let nDisplayAnnotated = 0;
  for (let i = 0; i < annotations.length; i++) {
    // Tombstones report matched=true from the wrap engine ("excluded, not an
    // anchor failure") but emit no wrap, so any math element they once
    // covered counts as unannotated again.
    if (annotations[i].status === "rejected") continue;
    if (isNativeItem(annotations[i])) {
      if (matched[i]) nDisplayAnnotated += new Set(legacyAnchorOccurrences(annotations[i],
        { wikipediaTitle, revid: input.revid ?? null }).filter(a => a?.type === "math_alttext").map(a => a!.value)).size;
    } else if (matched[i] && annotations[i].anchor?.type === "math_alttext") nDisplayAnnotated += 1;
  }
  // Rendered as a header badge only when non-zero — "0 unannotated math" is
  // noise on fully-covered (or math-free) articles (W3 fix #12).
  const nUntouched = Math.max(0, nDisplayTotal - nDisplayAnnotated);

  const desc =
    nTotal > 0
      ? `${displayTitle} from Wikipedia, annotated with links into Mathlib4: ${counts.formalized} of ${nTotal} definitions, theorems, and proofs formalized in Lean (${counts.partial} partial).`
      : `${displayTitle} from Wikipedia, annotated with links into Mathlib4 / Lean.`;

  const title = htmlEscape(displayTitle, false);
  // Attribute positions (og:title content="...") need quotes escaped too;
  // <title>/text positions keep the quote-unescaped form (W3 fix #7).
  const titleAttr = htmlEscape(displayTitle, true);
  const descEsc = htmlEscape(desc, true);
  const canonical = `${BASE_URL}/${encodeURIComponent(slug)}`;
  const wpLink = encodeURIComponent(wikipediaTitle.replaceAll(" ", "_"));
  const clientData = buildClientData(annotations);
  const data = safeJsonForScript(clientData);
  // An annotation is matched only where every one of its places was found (wrap.ts). One that is highlighted at
  // some of them is on the page all the same: listed are those that are highlighted nowhere.
  const highlighted = new Set([...body.matchAll(/ data-anno-indices="([\d,]+)"/g)].flatMap((m) => m[1].split(",").map(Number)));
  const unresolved = annotations.flatMap((a, i) => !isNativeItem(a) || a.status === "rejected" || matched[i] || highlighted.has(i) ? [] : [
    `<li><strong>${htmlEscape(typeof a.label === "string" && a.label ? a.label : `Annotation ${i + 1}`, false)}</strong>: location not displayed on this page. ` +
      (clientData[i]?.formal_links ?? []).map(link => link.url
        ? `<a href="${htmlEscape(link.url, true)}" target="_blank" rel="noopener">${htmlEscape(link.label, false)}</a>`
        : `<code>${htmlEscape(link.label, false)}</code>`).join(" · ") + `</li>`
  ]);
  const unresolvedPanel = unresolved.length ? `<aside class="wl-attribution" aria-label="Other annotation locations"><details><summary>${unresolved.length === 1 ? "1 annotation whose location is not displayed" : `${unresolved.length} annotations with locations not displayed`}</summary><ul>${unresolved.join("")}</ul></details></aside>` : "";

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WikiLean · ${title}</title>
<meta name="description" content="${descEsc}">
<link rel="canonical" href="${canonical}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="WikiLean">
<meta property="og:title" content="${titleAttr}">
<meta property="og:description" content="${descEsc}">
<meta property="og:url" content="${canonical}">
<meta name="twitter:card" content="summary">
<script>
/* Set the theme attr BEFORE the stylesheet parses so dark mode applies on
   first paint (no flash of light content). Priority: localStorage > OS
   preference > light default. The toggle in the header (script at the
   bottom of body) flips between "dark" / "light" and persists in
   localStorage. */
(function(){try{var s=localStorage.getItem("wl-theme");
var t=s==="dark"||s==="light"?s:(window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");
document.documentElement.dataset.theme=t;}catch(e){}})();
/* Safari hands down to every element, as a style, which kinds of wheel and pointer listeners the window and the
   elements around it have, and whether the page waits for them. A kind that comes once the page is laid out changes
   the style of the formulas, and Safari then draws a tall bracket at the size of one letter. So every kind that
   script.js adds, to the window or to a highlight, is on the window before the first formula: as one that waits
   where script.js has one that waits. */
["wheel","pointermove"].forEach(function(kind){addEventListener(kind,function(){},{capture:true,passive:true});});
["pointerdown","pointercancel"].forEach(function(kind){addEventListener(kind,function(){},true);});
</script>
<link rel="stylesheet" href="/assets/style.css?v=13">
<style>
/* Use the article-stylesheet's tokens so the attribution footer recolors in
   dark mode along with the rest of the chrome. */
.wl-attribution { max-width: 1000px; margin: 24px auto 40px; padding: 12px 16px 0; border-top: 1px solid var(--line-strong); color: var(--muted); font-size: 12px; line-height: 1.5; }
.wl-attribution p { margin: 4px 0; }
.wl-attribution a { color: var(--accent); text-decoration: underline; text-underline-offset: 2px; }
.wl-attribution a:hover { text-decoration-thickness: 2px; }
/* Trust signals (P2): the human-reviewed badge + the header legend popover.
   Styled with the stylesheet's tokens only, so dark mode recolors them for
   free ([data-theme="dark"] remaps every var used here). */
.wl-badge.wl-human-reviewed { background: transparent; border: 1px solid var(--line-strong); color: var(--muted); }
.wl-legend { position: relative; display: inline-block; }
.wl-legend-btn { width: 20px; height: 20px; padding: 0; border-radius: 50%; border: 1px solid var(--line-strong);
  background: var(--surface); color: var(--muted); font-size: 12px; font-family: inherit; line-height: 1; cursor: pointer; }
.wl-legend-btn:hover, .wl-legend-btn[aria-expanded="true"] { border-color: var(--accent); color: var(--accent); }
.wl-legend-pop { position: absolute; top: calc(100% + 8px); left: 0; z-index: 300; width: min(320px, calc(100vw - 24px));
  background: var(--surface); border: 1px solid var(--line-strong); border-radius: 8px; padding: 10px 14px;
  box-shadow: 0 6px 24px rgba(0, 0, 0, .18); font-size: 12px; line-height: 1.55; color: var(--ink); font-weight: 400; text-align: left; }
.wl-legend-pop ul { list-style: none; margin: 0; padding: 0; }
.wl-legend-pop li { margin: 5px 0; }
.wl-legend-pop .sw { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px; }
.wl-legend-pop .sw-f { background: var(--c-formalized); }
.wl-legend-pop .sw-p { background: var(--c-partial); }
.wl-legend-pop .sw-n { background: var(--c-not_formalized); }
.wl-legend-pop .sw-u { background: var(--c-untouched); }
/* On a phone or a tablet nothing is wider than the page, or the box that a tap opens stands beside the screen: a
   picture shrinks to the column (not in a table), a long address breaks, and a formula in a line of its own (<dd>)
   scrolls there. What is wider all the same scrolls with the text under a finger, and not with the page. (In a narrow
   window with a mouse it does scroll with the page, whose bar is at the window's foot: the text's own would be at the
   article's end.) Not on paper, where nothing scrolls. */
@media screen and (pointer: coarse) { main.wl-article-body { position: relative; overflow-x: auto; overflow-y: hidden; } }
@media screen and (max-width: 640px), screen and (pointer: coarse) {
  /* (Nothing but an address: words that may break run down the strip beside a floated box in pieces.) */
  main.wl-article-body a.external { overflow-wrap: break-word; }
  main.wl-article-body img { max-width: 100%; height: auto; }
  main.wl-article-body table img { max-width: none; }
  /* (The least width is for the same strip: with less room than that the line stands below the box. The room below is
     for the foot of a fraction, which reaches out of its line.) */
  main.wl-article-body dd { min-width: min(60%, 120px); overflow-x: auto; overflow-y: hidden; padding-bottom: 0.4em; margin-bottom: -0.4em; }
}
/* The box that a highlight opens stays in the window, 8px from its edges (12px and 14px are its own padding).
   script.js measures it before it places it, and one squeezed afterwards grew over the words that were tapped. One
   taller than the window scrolls, a long declaration name breaks instead of running out of it, and the notice at the
   window's foot (pages.ts) lies below it. */
#wl-tooltip { z-index: 5001; max-width: min(420px, calc(100vw - 44px)); max-height: calc(100vh - 40px); max-height: calc(100dvh - 40px); overflow-y: auto; overflow-wrap: break-word; }
/* A jump to a section stops below the sticky header. How high that is depends on how its rows wrap: script.js
   measures it, and these stand in until then. The room is that of the text's own parts. As the page's
   (scroll-padding) it would hold for the header's field as well, and the page would run up with every letter typed there. */
html { --below-header: 104px; }
@media (max-width: 640px) { html { --below-header: 266px; } }
/* (The Tab key's next stop needs room below as well: the notice at the window's foot, pages.ts, reaches 95px up. And
   the aside above the text, the summary box of articles-render.ts, holds the stop before the first of the text.) */
main *, body > aside *, .wl-attribution * { scroll-margin-top: var(--below-header); scroll-margin-bottom: 100px; }
/* No style inside a formula may change with the header's height, not even one that is only handed down: Safari draws a
   tall bracket at the size of one letter as soon as any does. So a formula that scrolls by itself, which is a stop of
   the Tab key, has the room of a phone's header at every width (275px with a long title). */
main math { --below-header: 0px; scroll-margin-top: 290px; }
/* In a table's title, and in what <td align="center"> or <center> centres, Safari centres every letter and sign of a
   formula by itself: gaps open between them, wider ones each time the formula is laid out again. */
main math > * { text-align: start; }
/* The article's own style gives a numbered equation that a link has led to another text colour, and Safari then draws
   its signs small. It keeps the colour of the text around it; its ground shows which one it is. */
main .mw-parser-output table.numblk:target { color: inherit; background-color: rgba(110,154,223,.3); }
${SEARCHBOX_CSS}</style>
</head>
<body class="show-all">
${siteHeader({
  // Plain text: siteHeader escapes it. `title` above is already escaped for the
  // <title> element, so passing that here would show the entities through.
  context: { label: displayTitle },
  search: SEARCHBOX_HTML,
  extraNav:
    `<a class="wl-navlink" href="/recent-changes">Recent changes</a>\n` +
    `      <a class="wl-navlink" href="/stats">Stats</a>\n` +
    `      <a class="wl-navlink" href="/${encodeURIComponent(slug)}/history">History</a>\n` +
    `      <a class="wl-wikilink" href="https://en.wikipedia.org/wiki/${wpLink}" target="_blank" rel="noopener">view on Wikipedia ↗</a>`,
}, `  <div class="wl-controls">
    <span class="wl-coverage">
      <span class="wl-badge wl-formalized">${counts.formalized} formalized</span>
      <span class="wl-badge wl-partial">${counts.partial} partial</span>
      <span class="wl-badge wl-not_formalized">${counts.not_formalized} not formalized</span>
      ${nUntouched > 0 ? `<span class="wl-badge wl-untouched">${nUntouched} unannotated math</span>` : ""}
      <span class="wl-badge wl-human-reviewed" title="${nHuman} of ${nLive} annotations on this page were written or verified by a human editor — the rest are AI-generated and not yet human-reviewed.">${nHuman}/${nLive} human-reviewed</span>
    </span>
    <span class="wl-legend">
      <button id="wl-legend-btn" class="wl-legend-btn" type="button" aria-expanded="false" aria-controls="wl-legend-pop" aria-label="What do these labels mean?" title="What do these labels mean?">?</button>
      <div id="wl-legend-pop" class="wl-legend-pop" role="region" aria-label="Annotation legend" hidden>
        <ul>
          <li><i class="sw sw-f"></i><b>Formalized</b> — a Mathlib declaration captures this statement as stated.</li>
          <li><i class="sw sw-p"></i><b>Partial</b> — Mathlib has a related, weaker, or special-case form only.</li>
          <li><i class="sw sw-n"></i><b>Not formalized</b> — no matching Mathlib declaration found at annotation time.</li>
          <li><i class="sw sw-u"></i><b>Unannotated math</b> — display math with no annotation yet; the &ldquo;Dim unannotated&rdquo; toggle fades it.</li>
          <li><b>N/M human-reviewed</b> — how many of this page&#x27;s annotations were written or verified by a human (the rest are AI-generated).</li>
          <li><b>⚑</b> — report a problem: open any highlighted statement&#x27;s tooltip and use its ⚑ link.</li>
        </ul>
      </div>
    </span>
    <span class="wl-toggles" role="group" aria-label="Filter annotations by status">
      <button data-mode="all" class="active" aria-pressed="true">All</button>
      <button data-mode="formalized" aria-pressed="false">Formalized only</button>
      <button data-mode="not_formalized" aria-pressed="false">Not-formalized only</button>
      <button data-mode="dim" aria-pressed="false">Dim unannotated</button>
    </span>
  </div>`)}
<main class="wl-article-body">
${accessibleArticleBody(body)}
</main>
${unresolvedPanel}
<footer class="wl-attribution">
  <p>Article text from <a href="https://en.wikipedia.org/wiki/${wpLink}" target="_blank" rel="noopener">Wikipedia</a>, available under <a href="https://creativecommons.org/licenses/by-sa/4.0/" target="_blank" rel="noopener">CC BY-SA 4.0</a>.</p>
  <p>WikiLean annotations are released under <a href="https://creativecommons.org/publicdomain/zero/1.0/" target="_blank" rel="noopener">CC0</a>.</p>
</footer>
<div id="wl-tooltip" hidden></div>
<script>
window.__WL_ANNOTATIONS__ = ${data};
/* Per-annotation anchor-match results from the wrap engine, index-aligned
   with __WL_ANNOTATIONS__ (tombstones report true — "excluded, not an anchor
   failure"). Lets the editor tell true anchor rot (matched=false) apart from
   a highlight the overlap-resolver dropped (matched=true but no .anno wrap)
   — the latter must NOT be offered Re-anchor: the anchor is healthy, and
   re-saving it would only launder provenance to human. */
window.__WL_MATCHED__ = ${JSON.stringify(matched)};
</script>
<script>
/* Theme toggle. Flips between explicit "dark" / "light" and persists in
   localStorage so the choice survives across articles. */
(function(){var b=document.getElementById("wl-theme-toggle");if(!b)return;
var r=document.documentElement;
var mark=function(){b.setAttribute("aria-pressed",r.dataset.theme==="dark"?"true":"false");};mark();
b.addEventListener("click",function(){
var n=r.dataset.theme==="dark"?"light":"dark";r.dataset.theme=n;mark();
try{localStorage.setItem("wl-theme",n);}catch(e){}});})();
</script>
<script>
/* Legend popover (P2 trust signals). Button toggles; Escape closes and
   returns focus to the button; clicking outside closes. Static content — no
   state beyond aria-expanded/hidden. */
(function(){var b=document.getElementById("wl-legend-btn"),p=document.getElementById("wl-legend-pop");
if(!b||!p)return;
function set(open){p.hidden=!open;b.setAttribute("aria-expanded",open?"true":"false");
/* Clamp against the right viewport edge: the popover is left-anchored at the
   ? button, which sits far enough right at tablet widths (~660-920px) that a
   fixed-width box would overflow and clip mid-word. */
if(open){p.style.left="0px";var r=p.getBoundingClientRect();
var over=r.right-(document.documentElement.clientWidth-8);
if(over>0)p.style.left=(-over)+"px";}}
b.addEventListener("click",function(e){e.stopPropagation();set(p.hidden);});
document.addEventListener("click",function(e){if(!p.hidden&&!p.contains(e.target)&&e.target!==b)set(false);});
document.addEventListener("keydown",function(e){if(e.key==="Escape"&&!p.hidden){set(false);b.focus();}});})();
</script>
${SEARCHBOX_SCRIPT}
<script src="/assets/script.js?v=11"></script>
<script>
/* As soon as Safari works out the styles anew after the page is laid out, it draws a bar, an arrow or a bracket that
   spans an expression at the size of one letter: with the theme, when the width crosses 640px, when a tab that came in
   behind is first shown, when the window goes to another display, when macOS says that memory is short. Put in anew, the
   sign spans its expression. (Only the signs: a formula on a line of its own that is taken out of a highlight and put in
   again leaves an empty piece of the highlight behind, one more each time. GestureEvent is in Safari's engine only.) */
if ("GestureEvent" in window && "ResizeObserver" in window) (function () {
  function again() {
    var mark = getSelection(), from = mark.anchorNode, start = mark.anchorOffset, to = mark.focusNode, end = mark.focusOffset;
    document.querySelectorAll("main mo, #wl-watched mo").forEach(function (mo) { mo.parentNode.insertBefore(mo, mo.nextSibling); });
    // What is marked stays marked, and up to the same sign.
    if (from && (mark.anchorNode !== from || mark.anchorOffset !== start || mark.focusNode !== to || mark.focusOffset !== end))
      mark.setBaseAndExtent(from, start, to, end);
  }
  // Some of these moments tell the page nothing (memory, another display), and a list of the others would always miss one.
  // So it watches one more formula, which nobody sees or hears: when the arrow there shrinks, as all the others do, the
  // size of that formula changes, and the page knows before anything is drawn. (Nor does the header's height reach that
  // formula, as with those of the text: "main math" above.)
  var watched = document.createElement("div"), formula, right;
  watched.id = "wl-watched"; watched.style.cssText = "--below-header:0px;position:absolute;top:0;left:0;visibility:hidden";
  watched.innerHTML = "<math><mover><mrow><mi>P</mi><mi>Q</mi></mrow><mo>&rarr;</mo></mover></math>";
  document.body.appendChild(watched); formula = watched.firstChild;
  function size() { var box = formula.getBoundingClientRect(); return box.width + " " + box.height; }
  // (The first call has no size to compare with and puts all signs in anew: the tab may have been shown for the first time
  // while the page was still coming in.)
  var watch = new ResizeObserver(function () {
    if (size() === right) return;
    watch.disconnect(); again(); right = size();   // (not watched meanwhile: that would be a loop, and an error)
    setTimeout(function () { watch.observe(formula); });
  });
  watch.observe(formula);
  // On paper nothing can be watched, but there the page is told beforehand (not of a second layout for the same paper,
  // after an option of the print dialog is changed).
  var paper = matchMedia("print"); if (paper.addEventListener) paper.addEventListener("change", again);
})();
</script>
</body>
</html>
`;
}
