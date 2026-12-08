// Accessibility repairs for the Wikipedia body an annotated article page serves.
//
// The old /:slug plane copies a pinned Wikipedia revision and wraps the annotated
// ranges in it (engine/wrap.ts). The revision's own markup carries the page's whole
// accessibility bill (the UX audit of 2026-12-02, B12): the site's only `critical`
// axe finding, an `image-alt`, plus `link-name` and fourteen `definition-list`
// nodes — Wikipedia's indentation idiom, a <dl> of <dd>s with no <dt>, which is
// layout wearing a definition list's clothes.
//
// The audit's `list` / `listitem` pair (one node each) is NOT repaired here. axe's
// only-listitems judges a list's children by tag name alone, so the only repair an
// attribute can make is role="presentation" on the <ul> and on every <li> under it —
// which buys a clean axe run by taking the list away from the readers the rule
// exists for. A list with a stray child is a markup fix, not an ARIA one.
//
// This pass runs on the WRAPPED body, after engine/wrap.ts, so the wrap engine's
// output stays byte-identical to render.py's (test/engine.golden.test.ts) and the
// annotation anchors never see it. It only ever ADDS an attribute to a tag that is
// already there: it moves no node, drops no node and rewrites no text, so it cannot
// produce markup the revision did not. Where it cannot tell what a thing is, it
// leaves it alone.

import { htmlEscape } from "./html.js";

// HTML's void elements: no end tag, so they are never pushed on the stack.
const VOID = new Set([
  "area", "base", "br", "col", "embed", "hr", "img", "input",
  "link", "meta", "param", "source", "track", "wbr",
]);
// Elements whose content is text, not markup: a "<" inside them opens nothing.
const RAW = new Set(["script", "style", "textarea", "title"]);
const TAG = /<(\/?)([a-zA-Z][a-zA-Z0-9:_-]*)((?:"[^"]*"|'[^']*'|[^>"'])*?)(\/?)>/y;

const hasAttr = (attrs: string, name: string) =>
  new RegExp(`(^|\\s)${name}\\s*=`, "i").test(attrs);

function attrValue(attrs: string, name: string): string | null {
  const m = attrs.match(new RegExp(`(?:^|\\s)${name}\\s*=\\s*("([^"]*)"|'([^']*)'|([^\\s>]+))`, "i"));
  return m ? (m[2] ?? m[3] ?? m[4] ?? "") : null;
}

// Where a raw-text element's content ends: the index, IN `html`, of its closing tag,
// or the end of the body when it has none. Searched case-insensitively on `html`
// itself rather than on a lowercased copy, because String.toLowerCase is not
// length-preserving — "İ" (U+0130) lowercases to two code units — so an index into
// html.toLowerCase() is not an index into html, and a revision carrying one of those
// before a TemplateStyles <style> would make the scanner resume past real markup and
// silently drop the repairs after it. It also avoids copying the whole body per
// raw element.
const rawClose = new Map<string, RegExp>();
function rawTextEnd(html: string, name: string, from: number): number {
  let re = rawClose.get(name);
  if (!re) {
    re = new RegExp(`</${name}`, "gi");
    rawClose.set(name, re);
  }
  re.lastIndex = from;
  const m = re.exec(html);
  return m ? m.index : html.length;
}

// A readable name for a link whose content says nothing: the page the href names.
// "…/wiki/File:Octahedral_group.svg" reads as "File: Octahedral group.svg", which is
// what the link opens — never a bare URL, and never a guess about the picture.
function nameFromHref(href: string): string {
  let path = href.split("#")[0].split("?")[0].replace(/\/+$/, "");
  const slash = path.lastIndexOf("/");
  if (slash !== -1) path = path.slice(slash + 1);
  if (!path) return "";
  try {
    path = decodeURIComponent(path);
  } catch {
    // A malformed escape stays as it is; the point is a name, not a round trip.
  }
  return path.replace(/_/g, " ").trim();
}

// `gt` is where an attribute is inserted: the index of the tag's ">", or of the "/"
// of a self-closing one, so the insertion never lands after the slash.
interface Child { name: string; gt: number; attrs: string }
interface Frame { name: string; gt: number; attrs: string; children: Child[] }

export function accessibleArticleBody(html: string): string {
  // position -> attribute text to insert just before that tag's ">".
  const inserts = new Map<number, string>();
  const add = (gt: number, text: string) => {
    if (!inserts.has(gt)) inserts.set(gt, text);
  };
  const presentational = (child: Child) => {
    if (!hasAttr(child.attrs, "role")) add(child.gt, ` role="presentation"`);
  };

  const stack: Frame[] = [];
  let i = 0;
  while (i < html.length) {
    const lt = html.indexOf("<", i);
    if (lt === -1) break;
    if (html.startsWith("<!--", lt)) {
      const end = html.indexOf("-->", lt + 4);
      i = end === -1 ? html.length : end + 3;
      continue;
    }
    TAG.lastIndex = lt;
    const m = TAG.exec(html);
    if (!m) {
      i = lt + 1;
      continue;
    }
    const closing = m[1] === "/";
    const gt = TAG.lastIndex - (m[4] === "/" ? 2 : 1);
    const name = m[2].toLowerCase();
    const attrs = m[3];
    i = TAG.lastIndex;

    if (closing) {
      const at = stack.map((f) => f.name).lastIndexOf(name);
      if (at === -1) continue;
      const frame = stack[at];
      stack.length = at;
      if (frame.name === "a") closeLink(frame, lt);
      if (frame.name === "dl") closeDefinitionList(frame);
      continue;
    }

    const parent = stack[stack.length - 1];
    if (parent) parent.children.push({ name, gt, attrs });
    // An image with no alt at all is announced as its file name, or as nothing at
    // all; alt="" says "this picture carries no information the words don't", which
    // is the honest reading of an unlabelled decoration in a copied revision.
    if (name === "img" && !hasAttr(attrs, "alt")) add(gt, ` alt=""`);
    if (VOID.has(name) || m[4] === "/") continue;
    if (RAW.has(name)) {
      i = rawTextEnd(html, name, i);
      continue;
    }
    stack.push({ name, gt, attrs, children: [] });
  }

  if (!inserts.size) return html;
  const at = [...inserts.keys()].sort((a, b) => a - b);
  let out = "";
  let from = 0;
  for (const gt of at) {
    out += html.slice(from, gt) + inserts.get(gt);
    from = gt;
  }
  return out + html.slice(from);

  // A link with no text, no image alt and no label of its own has no accessible
  // name at all (axe link-name). `title` is already a name, so a link that has one
  // is left exactly as the revision wrote it.
  function closeLink(frame: Frame, closeAt: number): void {
    if (!hasAttr(frame.attrs, "href")) return;
    if (hasAttr(frame.attrs, "aria-label") || hasAttr(frame.attrs, "aria-labelledby")) return;
    if ((attrValue(frame.attrs, "title") ?? "").trim()) return;
    const inner = html.slice(html.indexOf(">", frame.gt) + 1, closeAt);
    if (inner.replace(/<[^>]*>/g, "").trim()) return;
    for (const m of inner.matchAll(/<img\b((?:"[^"]*"|'[^']*'|[^>"'])*)>/gi)) {
      if ((attrValue(m[1], "alt") ?? "").trim()) return;
      if ((attrValue(m[1], "aria-label") ?? "").trim()) return;
    }
    const name = nameFromHref(attrValue(frame.attrs, "href") ?? "");
    if (name) add(frame.gt, ` aria-label="${htmlEscape(name, true)}"`);
  }

  // Wikipedia indents a displayed formula with <dl><dd>…</dd></dl> and no <dt>. That
  // is not a definition list — there is nothing being defined — and axe says so
  // (definition-list, fourteen nodes on /Abelian_group). Marking the block
  // presentational tells a screen reader the truth: the formula is indented, not
  // listed. A <dl> that does define terms keeps every bit of its semantics.
  function closeDefinitionList(frame: Frame): void {
    if (frame.children.some((c) => c.name === "dt")) return;
    if (!frame.children.some((c) => c.name === "dd")) return;
    if (!hasAttr(frame.attrs, "role")) add(frame.gt, ` role="presentation"`);
    for (const child of frame.children) {
      if (child.name === "dd" || child.name === "dt") presentational(child);
    }
  }
}
