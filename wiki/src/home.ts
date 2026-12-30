// Public entry pages. Reader counts and provenance live with the reader, where
// their Wikipedia revisions and searched library versions can be understood — with
// one exception: the home page shows ONE real example (a passage of a real article
// beside the Lean declaration that formalizes it) and the published build's own
// totals, both read from the articles store at request time (articles.ts
// articlesExamples) and never written in this repository. No store, no block.
import { htmlEscape } from "./engine/html.js";
import { LITGRAPH_URL } from "./litgraph.js";
import { HOME_STYLE } from "./home-design.js";
import { HOME_FIGURES } from "./home-figures.js";
import { SITE_TOOLS } from "./site-nav.js";
import { siteHeader, THEME_BOOTSTRAP, themeToggleScript } from "./site-shell.js";
import type { AnnotationExample, HomeExamples } from "./articles.js";

export interface SitemapRow { slug: string; updatedAt: number }
// One reader page of the formalization plane, as articlesHref() builds its path.
export interface ReaderPage { href: string }
const SITE_ORIGIN = "https://wikilean.jackmccarthy.org";
// The shared layer. Bump with any change to site/assets/style.css, in step with
// articles-render.ts's STYLE_CSS, which links the same file.
const STYLE_CSS = "/assets/style.css?v=13";
const esc = (s: string) => htmlEscape(s, true);

// One small shell for home, About and Contribute; no corpus or account data.
function publicPage(title: string, path: string, description: string, body: string): string {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WikiLean — ${esc(title)}</title>
<meta name="description" content="${esc(description)}">
<link rel="canonical" href="${SITE_ORIGIN}${path}">
${THEME_BOOTSTRAP}
<link rel="stylesheet" href="${STYLE_CSS}">
<style>
/* The shared layer (site/assets/style.css) carries the palette, the type scale,
   the spacing and the header; these are the entry pages' own components only.
   The palette is NOT restated here — before the restyle of 2026-11-19 it was,
   and every token change had to be made twice. */
* { box-sizing:border-box; }
body { font:var(--t-base)/1.62 var(--serif); }
a { color:var(--accent); text-underline-offset:3px; text-decoration-thickness:1px; }
a:hover { text-decoration-thickness:2px; }
h1,h2 { font-family:var(--serif); font-weight:600; letter-spacing:-.012em; }
main { max-width:var(--page); margin:auto; padding:var(--s8) var(--s5) var(--s7); }
h1 { max-width:15ch; font-size:clamp(2.1rem,6.2vw,var(--t-3xl)); line-height:1.08; font-weight:500; margin:0 0 var(--s4); letter-spacing:-.02em; }
h2 { font-size:var(--t-lg); line-height:1.3; margin:var(--s6) 0 var(--s3); font-weight:500; }
p,ol,ul { max-width:var(--measure); }
.lead { color:var(--muted); font-size:var(--t-md); line-height:1.56; max-width:58ch; }
.actions { display:flex; flex-wrap:wrap; align-items:center; gap:var(--s3) var(--s4); margin:var(--s5) 0; }
.button { display:inline-block; padding:11px var(--s5); background:var(--accent); color:var(--on-accent); border:1px solid var(--accent); border-radius:3px; text-decoration:none; font:600 var(--t-s)/1 var(--sans); }
.button:hover { filter:brightness(1.1); }
.paths { display:grid; grid-template-columns:1fr 1fr; gap:var(--s6); border-top:1px solid var(--line); margin-top:var(--s7); }
.paths h2 { margin-top:var(--s5); }
.note { color:var(--muted); font:var(--t-s)/1.55 var(--sans); }
li { margin:var(--s2) 0; }
/* A command to copy, on Contribute: one per line, each with a Copy button where the browser can
   copy (contributePage's script adds it). At any width a long command wraps inside its box rather
   than being cut off: text selected by hand is then the whole command. */
pre { width:fit-content; max-width:100%; margin:var(--s2) 0; padding:var(--s2) var(--s3); overflow-x:auto; border:1px solid var(--line); border-radius:3px; background:var(--surface); font:var(--t-s)/1.55 var(--mono); white-space:pre-wrap; overflow-wrap:anywhere; }
.cmd { display:flex; align-items:flex-start; gap:var(--s2); max-width:100%; }
.cmd pre { min-width:0; }
.copy { flex:none; margin:var(--s2) 0; padding:var(--s2) var(--s3); border:1px solid var(--line-strong); border-radius:3px; background:var(--paper); color:var(--accent); font:600 var(--t-xs)/1.55 var(--sans); cursor:pointer; }
.copy:hover { border-color:var(--accent); }
.vh { position:absolute; width:1px; height:1px; margin:-1px; padding:0; overflow:hidden; clip:rect(0 0 0 0); white-space:nowrap; border:0; }
.steps > li { margin:var(--s4) 0; }
footer { max-width:var(--page); margin:auto; border-top:1px solid var(--line); padding:var(--s5) var(--s5) var(--s7); color:var(--muted); font:var(--t-xs)/1.6 var(--sans); }
footer p { margin:var(--s1) 0; }
.skip { position:absolute; left:var(--s4); top:-100px; z-index:200; padding:var(--s2) var(--s3); background:var(--surface); border:2px solid var(--accent); border-radius:4px; }
.skip:focus { top:var(--s2); }
@media(max-width:680px) { main { padding:var(--s6) var(--s4) var(--s6); } .paths { grid-template-columns:1fr; } .paths { gap:0; } }
${path === "/contribute" ? CONTRIBUTE_STYLE : path === "/" ? HOME_STYLE : ""}</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
${siteHeader({ current: path })}
<main id="main">${body}</main>
<footer>
<p>${SITE_TOOLS}</p>
<p><a href="https://github.com/Deicyde/WikiLean">Source on GitHub</a> · A project by <a href="https://jackmccarthy.org">Jack McCarthy</a></p>
<p>Wikipedia text: <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>. WikiLean annotations: <a href="https://creativecommons.org/publicdomain/zero/1.0/">CC0</a>. Lean code retains its library’s licence.</p>
</footer>
${themeToggleScript()}
</body>
</html>`;
}

// How a relation reads on the example card, in the reader's own words.
const EXAMPLE_RELATION: Record<string, string> = {
  exactMatch: "states this exactly",
  closeMatch: "states this up to a convention difference",
  broadMatch: "states a more general result",
  narrowMatch: "states a special case",
  hasPart: "states part of this",
  relatedMatch: "states something related",
};

// One passage and its evidence travel together, including both deep links.
function annotationCard(example: AnnotationExample): string {
  const relation = EXAMPLE_RELATION[example.relation] ?? "matches this";
  return `<article>
<div class="example-head">
  <h2><a href="${esc(example.href)}">${esc(example.title)}</a></h2>
  <a class="route" href="${esc(example.href)}">See in context</a>
</div>
<div class="example-pair">
  <figure class="example-text">
    <blockquote><mark>${esc(example.quote)}</mark></blockquote>
    <figcaption>Wikipedia revision ${esc(String(example.revision))}</figcaption>
  </figure>
  <div class="example-card">
    <code>${esc(example.declaration)}</code>
    <p class="note">${esc(example.library)} — ${esc(relation)}</p>
  </div>
</div>
</article>`;
}

// Only the visible example is in the document. The alternatives are inert, and
// the button appears only when there is another valid passage and JS is running.
function exampleBlock(examples: AnnotationExample[]): string {
  if (!examples.length) return "";
  const selected = Math.floor(Math.random() * examples.length);
  const others = examples.filter((_, i) => i !== selected);
  return `<section class="example" aria-labelledby="example-h">
<div class="example-tools">
  <span id="example-h">${others.length ? "Random annotation" : "Featured annotation"}</span>
  ${others.length ? ROLL_BUTTON : ""}
</div>
<div class="example-current" id="annotation" aria-live="polite" aria-atomic="true">${annotationCard(examples[selected])}</div>
${others.length ? `<template id="other-annotations">${others.map(annotationCard).join("")}</template>${ROLL_SCRIPT}` : ""}
</section>`;
}

const ROLL_BUTTON = `<button type="button" id="roll-annotation" aria-controls="annotation" hidden>
<svg aria-hidden="true" width="23" height="23" viewBox="0 0 24 24" fill="currentColor">
  <g transform="rotate(-15 12 12)">
    <rect x="3" y="3" width="18" height="18" rx="3.5" stroke="currentColor" stroke-width="1.6" fill="none"/>
    <circle cx="7.6" cy="7.6" r="1.55"/><circle cx="16.4" cy="7.6" r="1.55"/>
    <circle cx="12" cy="12" r="1.55"/><circle cx="7.6" cy="16.4" r="1.55"/><circle cx="16.4" cy="16.4" r="1.55"/>
  </g>
</svg>Roll again</button>`;

// Track only the current sample in this tab. Prefer another article when
// possible, and exhaust the unseen passages before starting the next cycle.
const ROLL_SCRIPT = `<script>(function(){
  const current = document.getElementById("annotation");
  const button = document.getElementById("roll-annotation");
  const cards = [current.firstElementChild, ...document.getElementById("other-annotations").content.children];
  const href = card => card.querySelector(".route").getAttribute("href");
  const article = url => url.split("#")[0];
  const key = "wl-home-annotations";
  let seen = [];
  try {
    const saved = JSON.parse(sessionStorage.getItem(key));
    if (Array.isArray(saved)) seen = saved.filter(url => cards.some(card => href(card) === url));
  } catch {}
  function draw() {
    const previous = seen[seen.length - 1] || "";
    let choices = cards.filter(card => !seen.includes(href(card)));
    if (!choices.length) {
      seen = [];
      choices = cards.filter(card => href(card) !== previous);
    }
    const fresh = choices.filter(card => article(href(card)) !== article(previous));
    if (fresh.length) choices = fresh;
    const next = choices[Math.floor(Math.random() * choices.length)];
    if (next !== current.firstElementChild) current.replaceChildren(next);
    seen.push(href(next));
    try { sessionStorage.setItem(key, JSON.stringify(seen)); } catch {}
  }
  draw();
  button.addEventListener("click", draw);
  button.hidden = false;
})();</script>`;

export function landingPage(example: HomeExamples | null = null): string {
  const count = (n: number) => n.toLocaleString("en-US");
  const scope = example ? `${count(example.articles)} articles` : "articles";
  const totals = example ? `<p>
    <span><b>${count(example.articles)}</b> articles</span>
    <span><b>${count(example.passages)}</b> passages checked</span>
    <span><b>${count(example.formalized)}</b> formalized</span>
  </p>` : "";
  return publicPage("Wikipedia, with proofs in Lean", "/", "Search Wikipedia articles for mathematical statements and see how they match formal proofs in Lean.", `
<div class="opening">
  <div>
    <h1>Wikipedia, with<br><em>proofs in Lean.</em></h1>
    <p class="intro">Choose a highlighted statement in a Wikipedia article to see the Lean code behind it and how closely the two match.</p>
    <form class="find-article" role="search" method="get" action="/articles">
      <svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.7" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="7.5"/><path d="m16 16 5 5"/></svg>
      <label class="vh" for="find-title">Search articles by title</label>
      <input type="search" id="find-title" name="q" maxlength="200" placeholder="Search ${scope}" autocomplete="off">
      <button type="submit">Search</button>
    </form>
    <p class="quick">Try <a href="/articles/23666/Prime_number">Prime number</a><a href="/articles/32370/Vector_space">Vector space</a>${example && example.annotations.length > 1 ? '<a href="#example-h">Random annotation<span aria-hidden="true"> ↓</span></a>' : '<a href="/articles/4321/Binary_tree">Binary tree</a>'}</p>
  </div>
  ${HOME_FIGURES}
</div>
<div class="collection">${totals}<a class="route" href="/articles">Browse articles</a></div>
${exampleBlock(example?.annotations ?? [])}
<div class="paths">
  <section><h2>Check a match</h2><p>Lean checks the proof. Readers check whether it says what the article says. Sign in to confirm a link or report a mismatch.</p><a class="route" href="/contribute">How to contribute</a></section>
  <section><h2>Follow the references</h2><p>Explore connections between papers, Lean libraries and the Wikipedia articles indexed by LitGraph.</p><a class="route" href="${LITGRAPH_URL}">Open LitGraph</a></section>
</div>`);
}

// Keep the page useful without JavaScript. Native radio buttons choose one command.
// The copy script below is optional and reads only the text of that command.
export const INSTALL_LINE = "curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh";
export const SURVEY_LINE = "wikilean-agent work --dry-run";
const WORKER = "https://github.com/Deicyde/WikiLean/blob/main/worker";
const AGENTS = [
  { id: "codex", label: "ChatGPT", args: "codex",
    setup: 'Install <a href="https://developers.openai.com/codex/cli/">Codex CLI</a>. Run <code>codex login</code> and choose ChatGPT.' },
  { id: "claude", label: "Claude", args: "claude",
    setup: 'Install <a href="https://code.claude.com/docs/en/quickstart">Claude Code</a>. Run <code>claude auth login</code> with your subscription.' },
  { id: "ollama", label: "Ollama", args: "ollama --model NAME",
    setup: 'Start <a href="https://ollama.com/download">Ollama</a>. Replace <code>NAME</code> with an installed local model from <code>ollama list</code>.' },
  { id: "command", label: "Other", args: "command --command /path/to/adapter",
    setup: `Replace <code>/path/to/adapter</code> with a trusted program that follows the <a href="${WORKER}/AGENT.md#custom-adapters">JSON instructions</a>.` },
];

const CONTRIBUTE_STYLE = `
main { padding-top:var(--s7); }
main h1 { max-width:none; }
.guide { display:grid; grid-template-columns:minmax(0,2fr) minmax(0,1fr); gap:var(--s7); }
.guide h2 { margin:0 0 var(--s3); }
.guide section { border-top:1px solid var(--line-strong); padding-top:var(--s4); }
.guide section + section { margin-top:var(--s5); }
.guide p { margin:var(--s2) 0; }
.steps { padding-left:1.5em; margin:0; max-width:none; }
.steps > li::marker { font:600 var(--t-s)/1 var(--sans); color:var(--accent); }
.steps strong { display:block; }
.steps .cmd pre { flex:1; }
.guide code { font-family:var(--mono); font-size:.88em; overflow-wrap:anywhere; }
.guide pre code { font-size:inherit; }
.guide pre span { display:inline-block; max-width:100%; }
@media(max-width:480px) { .guide pre { font-size:var(--t-xs); padding:var(--s2); } }
.guide fieldset { border:0; margin:var(--s2) 0 0; padding:0; min-width:0; }
.guide label { display:inline-block; font:600 var(--t-s)/1.5 var(--sans); cursor:pointer; margin:0 var(--s1) var(--s1) 0; border:1px solid var(--line-strong); border-radius:3px; padding:6px 10px; }
.guide input:focus-visible + label { outline:2px solid var(--accent); outline-offset:2px; }
.guide input:checked + label { color:var(--on-accent); background:var(--accent); border-color:var(--accent); }
.provider { display:none; }
${AGENTS.map(({ id }) => `#use-${id}:checked ~ .${id}`).join(", ")} { display:block; }
.guide summary { color:var(--accent); cursor:pointer; }
@media(max-width:900px) { .guide { grid-template-columns:minmax(0,1fr); gap:var(--s5); } }
@media(max-width:480px) { .guide label { padding:6px; font-size:var(--t-xs); } }
`;

// A narrow screen may break the installer after "https://", never inside the host name.
function command(line: string): string {
  const words = line.split(" ").map((word) => word.startsWith("--") ? `<span>${esc(word)}</span>` : esc(word));
  return `<pre tabindex="0"><code>${words.join(" ").replace("https://", "https://<wbr>")}</code></pre>`;
}

export function contributePage(): string {
  return publicPage("Contribute", "/contribute", "Connect Wikipedia passages to Lean declarations by hand or with ChatGPT, Claude, Ollama or your own model.", `
<h1>Contribute to WikiLean</h1>
<p class="lead">Help match Wikipedia passages to Lean declarations.</p>
<div class="guide">
<section>
<h2>Contribute automatically</h2>
<p>Requires macOS or Linux and Git.</p>
<ol class="steps">
<li><strong>Install and connect</strong>
<a href="/login?returnTo=%2Fcontribute">Sign in</a> to WikiLean. Paste this into your terminal.
${command(INSTALL_LINE)}
Accept the terms if prompted, then press <b>Connect</b> in your browser. In the terminal, choose <b>No</b> for links only or <b>Yes</b> for statement extraction (1.2 GB).</li>
<li><strong>Preview a task</strong>
Check the queue without model calls or submissions.
${command(SURVEY_LINE)}</li>
<li><strong>Choose a model and start</strong>
The loop submits public edits and uses your model allowance. Press <b>Ctrl-C</b> to stop.
<fieldset><legend class="vh">Choose a model</legend>
${AGENTS.map(({ id, label }, i) => `<input class="vh" type="radio" name="agent" id="use-${id}"${i === 0 ? " checked" : ""}><label for="use-${id}">${label}</label>`).join("")}
${AGENTS.map(({ id, args, setup }) => `<div class="provider ${id}"><p>${setup}</p>${command("wikilean-agent work --loop --agent " + args)}</div>`).join("")}
</fieldset></li>
</ol>
</section>
<div>
<section>
<h2>Check a link by hand</h2>
<p><a href="/login">Sign in</a>, <a href="/articles">choose an article</a> and select a passage. Confirm, report or add a link.</p>
</section>
<section>
<h2>What you share</h2>
<p>Edits are public under the CC0 contribution agreement. Agent edits name their owner. Research exports use <a href="https://github.com/Deicyde/WikiLean/blob/main/CONTRIBUTING.md#data--research-notice">pseudonyms</a>.</p>
</section>
<section>
<h2>Setup help</h2>
<details><summary>Connection problems?</summary>
<p>For “command not found”, open a new terminal. Run <code>wikilean-agent start</code> to reconnect. If the browser fails, run <code>wikilean-agent start --paste</code>. <a href="/agents">Mint a token</a> and paste it only at the hidden prompt.</p>
<p>On Windows, use Linux through WSL. On a Mac without Git, run <code>xcode-select --install</code>.</p></details>
<details><summary>Limits and progress</summary>
<p>Remove <code>--loop</code> to run one round. To check a link with your model without submitting, replace <code>--loop</code> with <code>--preview --only review</code>. Model usage still counts.</p>
<p>Run <code>wikilean-agent status</code> for recent results. If the queue is empty, the loop waits and checks again.</p>
<p>You can change or remove a link with a reason. Full history and revert are still planned.</p></details>
<p><a href="${WORKER}/AGENT.md">Worker guide</a> · <a href="${WORKER}/install.sh">Read the installer</a></p>
</section>
</div>
</div>
${COPY_SCRIPT}`);
}

// A Copy button beside each one-line command, added only where the browser can write the
// clipboard, so a page without the script (or without the API) shows no button that does nothing.
// A block of several lines would get none (pasted whole, each line would run in turn). Listeners, no
// inline handler; the public pages' policy allows the page's own inline script.
const COPY_SCRIPT = `<p class="vh" role="status" id="copy-status"></p>
<script>(function(){if(!navigator.clipboard||!navigator.clipboard.writeText)return;` +
  `var said=document.getElementById("copy-status");` +
  `Array.prototype.forEach.call(document.querySelectorAll("main pre"),function(pre){if(pre.textContent.indexOf("\\n")>-1)return;` +
  `var box=document.createElement("div");box.className="cmd";pre.parentNode.insertBefore(box,pre);box.appendChild(pre);` +
  `var b=document.createElement("button");b.type="button";b.className="copy";b.textContent="Copy";` +
  `b.setAttribute("aria-label","Copy: "+pre.textContent);box.appendChild(b);` +
  `b.addEventListener("click",function(){navigator.clipboard.writeText(pre.textContent).then(function(){` +
  `b.textContent="Copied";said.textContent="Copied to the clipboard.";` +
  `setTimeout(function(){b.textContent="Copy";said.textContent="";},2000);},function(){said.textContent="Could not copy; select the text instead.";});});});})();</script>`;

// About: what WikiLean is, what a link claims, where the evidence is, and how to take part, each
// said once. The workflow itself is Contribute's.
export function aboutPage(): string {
  return publicPage("About", "/about", "What WikiLean does, how to read its formalization links, and what remains uncertain.", `
<h1>Mathematics, with links<br>you can check.</h1>
<p class="lead">WikiLean links passages in Wikipedia’s mathematics articles to declarations in Lean libraries, and anyone can check, add or correct a link.</p>
<h2>What a link means</h2>
<p>The <a href="/articles">article reader</a> matches each passage against a pinned set of Lean libraries, Mathlib among them. A match is exact, more general, a special case, partial or only related, and the reader says which. A proved declaration does not prove that it means what the prose means: that is a judgment, and it can be wrong. “Not formalized” means no match in the libraries and versions searched.</p>
<h2>The evidence stays with the claim</h2>
<p>Each article names its Wikipedia revision and each library’s commit, with source links and the build and audit details. The first matches are AI-assisted and preliminary. Links are stored in the <a href="https://github.com/Deicyde/WikiLean/blob/main/docs/COMPANION-NATIVE.md">Literature Links</a> format. WikiLean’s links feed <a href="${LITGRAPH_URL}">LitGraph</a>, which joins them with papers, reference databases and Wikidata.</p>
<h2>Contribute and review</h2>
<p>A person’s or an agent’s edit is live at once and names its author; an agent also names its owner. Maintainers moderate, and can pause editing. See <a href="/contribute">how to contribute</a>. The older annotation pages keep their <a href="/proposals">proposal queue</a>, <a href="/flags">reader reports</a> and <a href="/recent-changes">change log</a>, apart from the reader’s links.</p>
<h2>Open data and research</h2>
<p>WikiLean studies how people and AI moderate a shared database. Edits and their authors are public; research exports use pseudonyms and leave out email and IP addresses (<a href="https://github.com/Deicyde/WikiLean/blob/main/CONTRIBUTING.md#data--research-notice">research notice</a>). For developers: the <a href="/brain/api">Brain API</a>, <a href="/mcp">MCP tools</a>, the <a href="/concepts">concept dataset</a> and the <a href="https://github.com/Deicyde/WikiLean">repository</a>.</p>`);
}

const SITEMAP_FLAGSHIPS = ["articles", "brain", "mcp", "concepts", "about"];
// The sitemap protocol (sitemaps.org) allows one file at most 50,000 URLs and 50 MB;
// 50,000 lines of this length come to about 5 MB, so the URL count is the limit that
// binds. A file over it may be refused whole, so the reader section is cut to fit after
// the homepage and the flagships, keeping the lowest pageids (articlesSitemapPages sorts
// by pageid). A store that outgrows the cap needs a sitemap index over several files,
// not a larger number here.
export const SITEMAP_MAX_URLS = 50_000;
export const SITEMAP_MAX_READER_PAGES = SITEMAP_MAX_URLS - 1 - SITEMAP_FLAGSHIPS.length;

export function sitemapXml(rows: SitemapRow[], readerPages: ReaderPage[] = []): string {
  // Homepage root first, at top priority — it's the page that owns the brand
  // query. lastmod tracks the most recently updated article (the homepage
  // re-renders whenever any article changes).
  const newest = rows.reduce((m, r) => (r.updatedAt > m ? r.updatedAt : m), 0);
  const rootMod = newest ? `<lastmod>${new Date(newest).toISOString().slice(0, 10)}</lastmod>` : "";
  const rootUrl = `  <url><loc>${SITE_ORIGIN}/</loc>${rootMod}<priority>1.0</priority></url>`;
  // Flagship pages (the old /map + /article-graph routes are deleted — not listed).
  // /articles leads them: it is the formalization reader's list, and since Jack's
  // decision of 2026-12-02 it and its reader pages are what the site offers a search
  // engine (the UX audit's item 8).
  const staticUrls = SITEMAP_FLAGSHIPS.map(
    (p) => `  <url><loc>${SITE_ORIGIN}/${p}</loc><priority>0.8</priority></url>`,
  );
  // The old /:slug annotation pages are NOT here any more. They are read-only, the
  // reader does not cover most of them, and a search visitor landing on one met a
  // dead end; the page itself now says so with a canonical or a noindex (pages.ts
  // injectSlugRobots). The plane keeps its pages, its history and its search box —
  // it stops being the site's public face.
  const urls = [
    rootUrl,
    ...staticUrls,
    ...readerPages.slice(0, SITEMAP_MAX_READER_PAGES).map(
      (page) =>
        `  <url><loc>${SITE_ORIGIN}${esc(page.href)}</loc><priority>0.7</priority></url>`,
    ),
  ];
  return (
    `<?xml version="1.0" encoding="UTF-8"?>\n` +
    `<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n` +
    urls.join("\n") +
    (urls.length ? "\n" : "") +
    `</urlset>\n`
  );
}
