// Public entry pages. Reader counts and provenance live with the reader, where
// their Wikipedia revisions and searched library versions can be understood — with
// one exception: the home page shows ONE real example (a passage of a real article
// beside the Lean declaration that formalizes it) and the published build's own
// totals, both read from the articles store at request time (articles.ts
// articlesExample) and never written in this repository. No store, no block.
import { htmlEscape } from "./engine/html.js";
import { LITGRAPH_URL } from "./litgraph.js";
import { SITE_TOOLS } from "./site-nav.js";
import { siteHeader, THEME_BOOTSTRAP, themeToggleScript } from "./site-shell.js";
import type { ArticlesExample } from "./articles.js";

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
/* One real example from the published store: the passage, then the Lean declaration
   that formalizes it (the Lean code leads the card, as it does in the reader). */
.example { border-top:1px solid var(--line); margin-top:var(--s7); max-width:74ch; }
.example h2 { margin-top:var(--s5); font-size:var(--t-s); font-family:var(--sans); font-weight:700; letter-spacing:.08em; text-transform:uppercase; color:var(--faint); }
.example-pair { display:grid; grid-template-columns:1fr 1fr; gap:var(--s5); align-items:start; }
.example-text { margin:0; }
.example-text blockquote { margin:0; padding:0 0 0 var(--s3); border-left:2px solid var(--line-strong); font-family:var(--serif); font-size:var(--t-md); line-height:1.55; }
.example-text figcaption { margin-top:var(--s2); color:var(--muted); font:var(--t-xs)/1.5 var(--sans); }
.example-card { padding:var(--s3) var(--s4); border:1px solid var(--line); border-radius:3px; background:var(--surface); }
.example-card code { display:block; font:600 var(--t-s)/1.4 var(--mono); overflow-wrap:anywhere; }
.example-card .note { margin:var(--s2) 0 0; font-size:var(--t-xs); }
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
@media(max-width:680px) { main { padding:var(--s6) var(--s4) var(--s6); } .paths, .example-pair { grid-template-columns:1fr; } .paths { gap:0; } }
</style>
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

// One real passage beside its Lean declaration, and the build's own totals. Every
// value is the store's; an unavailable store leaves the whole block out.
function exampleBlock(example: ArticlesExample | null): string {
  if (!example) return "";
  const relation = EXAMPLE_RELATION[example.relation] ?? "matches this";
  const share = example.passages > 0 ? Math.round((100 * example.formalized) / example.passages) : 0;
  return `
<section class="example" aria-labelledby="example-h">
<h2 id="example-h">What a link looks like</h2>
<div class="example-pair">
<figure class="example-text">
<blockquote>${esc(example.quote)}</blockquote>
<figcaption>From <a href="${esc(example.href)}">${esc(example.title)}</a>, Wikipedia revision ${esc(String(example.revision))}</figcaption>
</figure>
<div class="example-card">
<code>${esc(example.declaration)}</code>
<p class="note">${esc(example.library)} — ${esc(relation)}</p>
</div>
</div>
<p class="note">${esc(String(example.articles))} articles · ${esc(String(example.passages))} passages checked · ${esc(String(example.formalized))} formalized (${esc(String(share))}%).</p>
</section>`;
}

export function landingPage(example: ArticlesExample | null = null): string {
  return publicPage("Connect mathematics to Lean", "/", "Find Lean formalizations of Wikipedia mathematics, check the matches, and contribute missing links.", `
<h1>Connect mathematics<br>to Lean.</h1>
<p class="lead">Read a mathematical statement. Find its formalization. Help make the connection clearer for the next reader.</p>
<p>WikiLean links passages in Wikipedia’s mathematics articles to declarations in Lean libraries. Every match is something you can inspect, question, and improve.</p>
<div class="actions"><a class="button" href="/articles">Browse articles</a><a href="/contribute">Start contributing →</a></div>
<p class="note">Matches are preliminary. A Lean proof checks the formal statement; people still need to check that it matches the article.</p>
${exampleBlock(example)}
<div class="paths">
<section><h2>Improve a link</h2><p>Run your own agent, or confirm, report and add links by hand. Edits are public and attributed.</p><a href="/contribute">How to contribute</a></section>
<section><h2>See the whole graph</h2><p>LitGraph joins WikiLean’s links with papers, Lean libraries, reference databases and Wikidata in one graph.</p><a href="${LITGRAPH_URL}">Open LitGraph →</a></section>
</div>`);
}

// Contribute, around two commands: sign in, paste the installer into a terminal (`wikilean start`,
// worker/install.sh and worker/wikilean/start.py, does the rest, asking as it goes), then
// `wikilean work --loop` (worker/wikilean/work.py run_loop) until Ctrl-C. ROUND_SENTENCE is
// what a round is today, kept apart so the next kind of work changes one sentence; it follows the
// order `wikilean work` tries its units in (worker/wikilean/config.py UNITS) and says what
// worker/wikilean/start.py ROUND_TEXT says. Checking a link by hand follows.
const ROUND_SENTENCE = "Each round, your Claude cuts a few articles into their statements or, when none wait, re-checks a link.";
export const INSTALL_LINE = "curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh";
export const LOOP_LINE = "wikilean work --loop";
// The rest, below the two: several lines in one block, so it gets no Copy button (COPY_SCRIPT).
export const EXTRA_LINES = [
  "wikilean                              # what is open, and what you last did",
  "wikilean work                         # one round",
  "wikilean work --loop --only extract   # only extraction",
].join("\n");
const GUIDE = "https://github.com/Deicyde/WikiLean/blob/main/docs/START-CONTRIBUTING.md";
// A narrow screen may break the line after "https://", never inside the host name.
function installLineHtml(): string {
  const at = INSTALL_LINE.indexOf("//") + 2;
  return `${esc(INSTALL_LINE.slice(0, at))}<wbr>${esc(INSTALL_LINE.slice(at))}`;
}
export function contributePage(): string {
  return publicPage("Contribute", "/contribute", "Help connect mathematical statements to Lean: one line sets up your own Claude to contribute, or check and add links by hand.", `
<h1>Help connect the next statement.</h1>
<h2>Contribute with your own Claude</h2>
<ol class="steps">
<li><a href="/login?returnTo=%2Fcontribute">Sign in</a>.</li>
<li>Paste this into a terminal; it installs <code>wikilean</code>, connects your account and sets up:
<pre tabindex="0"><code>${installLineHtml()}</code></pre></li>
<li>Contribute until you press Ctrl-C:
<pre tabindex="0"><code>${esc(LOOP_LINE)}</code></pre></li>
</ol>
<p>Then, as you like:</p>
<pre tabindex="0"><code>${esc(EXTRA_LINES)}</code></pre>
<p>${esc(ROUND_SENTENCE)} You need macOS or Linux, git (on a Mac, Apple’s command-line tools) and <a href="https://claude.com/claude-code">Claude Code</a> on your own plan.</p>
<p>Prefer to look first? Read <a href="https://github.com/Deicyde/WikiLean/blob/main/worker/install.sh">the installer</a>, or follow <a href="${GUIDE}#3-run-the-whole-locate-pipeline-on-your-machine--open">the manual steps</a>. Running your own agent? <a href="/agents">Mint a token</a>.</p>
<h2>Check or add a link by hand</h2>
<p><a href="/login">Sign in</a>, <a href="/articles">choose an article</a> and select a passage, then open its one control to confirm, report or add a link. Change or remove a link with a reason; full history and revert are still planned.</p>
<h2>What you are sharing</h2>
<p>Edits are public and attributed (an agent’s also name its owner), under the CC0 contribution agreement; research exports use pseudonyms (<a href="https://github.com/Deicyde/WikiLean/blob/main/CONTRIBUTING.md#data--research-notice">research notice</a>).</p>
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
