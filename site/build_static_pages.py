#!/usr/bin/env python3
"""Generate WikiLean's static chrome: a 404 page, robots.txt, and a sitemap
covering every rendered page.

(The About page is no longer built here — it is served dynamically by the
Worker at GET /about with live D1 counts; see wiki/src/home.ts aboutPage().)

Run LAST, after render.py / build_index.py / export_wikidata_rdf.py, so the
sitemap picks up index.html, concepts.html, and every article in out/.

Outputs:
    out/404.html
    out/robots.txt
    out/sitemap.xml
"""
from __future__ import annotations

import datetime
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "out"
BASE_URL = "https://wikilean.jackmccarthy.org"

# Pages that are not articles get friendlier sitemap priorities / no per-article
# treatment. Everything else in out/*.html is an annotated article.
# (graph/article-graph dropped — the old graph stack's pages are deleted and
# their out/ files removed.)
NON_ARTICLE = {"index", "concepts", "about", "404"}


def write_404() -> None:
    (OUT_DIR / "404.html").write_text(NOT_FOUND_TEMPLATE)


def write_robots() -> None:
    (OUT_DIR / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n"
        f"Sitemap: {BASE_URL}/sitemap.xml\n"
    )


def write_sitemap() -> None:
    today = datetime.date.today().isoformat()
    urls = []
    for f in sorted(OUT_DIR.glob("*.html")):
        stem = f.stem
        if stem == "404":
            continue
        if stem == "index":
            loc, prio = f"{BASE_URL}/", "1.0"
        elif stem in NON_ARTICLE:
            loc, prio = f"{BASE_URL}/{stem}", "0.8"
        else:
            loc, prio = f"{BASE_URL}/{urllib.parse.quote(stem)}", "0.6"
        urls.append(
            f"  <url><loc>{loc}</loc><lastmod>{today}</lastmod>"
            f"<priority>{prio}</priority></url>"
        )
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(urls)
        + "\n</urlset>\n"
    )
    (OUT_DIR / "sitemap.xml").write_text(body)
    print(f"Wrote out/sitemap.xml — {len(urls)} URLs")


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    write_404()
    write_robots()
    write_sitemap()
    print("Wrote out/404.html, out/robots.txt")


# The one site chrome, in the exact bytes wiki/src/site-shell.ts emits for a page
# with no search box, no context label and no extra nav: the static 404 is the only
# page of the site the Worker never renders, so the header it shows has to be written
# out here rather than imported. Keep it in step with site-shell.ts siteHeader() /
# THEME_BOOTSTRAP / THEME_TOGGLE_BUTTON / themeToggleScript() and site-nav.ts
# (siteNav, SITE_TOOLS); wiki/e2e/public-pages.spec.ts compares the rendered page with
# a Worker-rendered one.
STYLE_CSS = "/assets/style.css?v=13"

# Run before any stylesheet so the theme is set before first paint (no flash).
NO_FOUC = (
    '<script>(function(){try{var s=localStorage.getItem("wl-theme");'
    'var t=s==="dark"||s==="light"?s:(window.matchMedia&&'
    'window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");'
    'document.documentElement.dataset.theme=t;}catch(e){}})();</script>'
)

THEME_TOGGLE_BTN = (
    '<button id="wl-theme-toggle" class="wl-theme-toggle" type="button" '
    'aria-pressed="false" aria-label="Dark mode" title="Toggle dark mode">\U0001f313</button>'
)

THEME_TOGGLE_SCRIPT = (
    '<script>(function(){var b=document.getElementById("wl-theme-toggle");if(!b)return;'
    'var r=document.documentElement;'
    'var mark=function(){b.setAttribute("aria-pressed",r.dataset.theme==="dark"?"true":"false");};mark();'
    'b.addEventListener("click",function(){'
    'var n=r.dataset.theme==="dark"?"light":"dark";r.dataset.theme=n;mark();'
    'try{localStorage.setItem("wl-theme",n);}catch(e){}});})();</script>'
)

SITE_NAV = "\n".join(
    f'<a class="wl-navlink" href="{href}">{label}</a>'
    for href, label in (
        ("/articles", "Articles"),
        ("https://litgraph.jackmccarthy.org/", "LitGraph"),
        ("/contribute", "Contribute"),
        ("/about", "About"),
    )
)

SITE_TOOLS = (
    '<a href="/recent-changes">Recent changes</a> \u00b7 <a href="/stats">Stats</a> \u00b7 '
    '<a href="/concepts">Concept data</a> \u00b7 <a href="/wikifunctions">Wikifunctions</a> \u00b7 '
    '<a href="/mcp">Agent API</a>'
)

SITE_HEADER = (
    '<header class="wl-header">\n'
    '  <div class="wl-title">\n'
    '    <a class="wl-brand" href="/">WikiLean</a>\n'
    '    <nav class="wl-nav" aria-label="Site">\n'
    "      \n"
    f"      {SITE_NAV}\n"
    "      \n"
    f"      {THEME_TOGGLE_BTN}\n"
    "    </nav>\n"
    "  </div>\n"
    "</header>"
)


NOT_FOUND_TEMPLATE = (
    """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WikiLean \u2014 Page not found</title>
<meta name="description" content="That page is not here. Find WikiLean's formalization reader, its annotated articles, or the Brain.">
<meta name="robots" content="noindex">
%NOFOUC%
<link rel="stylesheet" href="%STYLE_CSS%">
<style>
/* The palette, the type scale, the header and the theme toggle come from the shared
   layer (site/assets/style.css), linked above, so this page is the site's chrome and
   not a copy of a chrome the site stopped using (the UX audit of 2026-12-02, item 10).
   Only the 404 block itself is here. */
* { box-sizing:border-box; }
body { margin:0; background:var(--paper); color:var(--ink); font:var(--t-base)/1.62 var(--serif); }
main { max-width:var(--page); margin:0 auto; padding:var(--s8) var(--s5) var(--s7); }
h1 { font-family:var(--serif); font-size:var(--t-2xl); font-weight:500; margin:0 0 var(--s3); }
.nf { text-align:center; padding:var(--s7) 0; }
.nf .code { font:700 3rem/1 var(--sans); color:var(--accent); margin:0 0 var(--s4); }
.nf p { color:var(--muted); }
.nf a { color:var(--accent); text-decoration:underline; text-underline-offset:3px; }
footer { max-width:var(--page); margin:0 auto; border-top:1px solid var(--line);
  padding:var(--s5) var(--s5) var(--s7); color:var(--muted); font:var(--t-xs)/1.6 var(--sans); }
footer p { margin:var(--s1) 0; }
footer a { color:var(--accent); text-decoration:underline; text-underline-offset:2px; }
</style>
</head>
<body>
<a class="wl-skip" href="#main">Skip to content</a>
%HEADER%
<main id="main">
  <div class="nf">
    <p class="code">404</p>
    <h1>That page is not here</h1>
    <p>It may not be one of the annotated articles, or one of the articles the formalization reader covers, yet.</p>
    <p><a href="/articles">Browse the formalization reader</a> &middot; <a href="/brain">Brain</a> &middot; <a href="/about">About &amp; method</a></p>
  </div>
</main>
<footer>
<p>%SITE_TOOLS%</p>
<p><a href="https://github.com/Deicyde/WikiLean">Source on GitHub</a> &middot; A project by <a href="https://jackmccarthy.org">Jack McCarthy</a></p>
</footer>
%TOGGLE_SCRIPT%
</body>
</html>
"""
    .replace("%NOFOUC%", NO_FOUC)
    .replace("%STYLE_CSS%", STYLE_CSS)
    .replace("%HEADER%", SITE_HEADER)
    .replace("%SITE_TOOLS%", SITE_TOOLS)
    .replace("%TOGGLE_SCRIPT%", THEME_TOGGLE_SCRIPT)
)


if __name__ == "__main__":
    main()
