// The accessibility repairs the annotated article page makes to the Wikipedia
// revision it serves (src/engine/a11y.ts; the UX audit of 2026-12-02, B12).
//
// The contract is narrow on purpose: the pass ADDS attributes and does nothing
// else, so the revision's text, its nodes and their order are exactly what the
// wrap engine produced.

import { describe, it, expect } from "vitest";
import { accessibleArticleBody } from "../src/engine/a11y.js";

const stripped = (html: string) => accessibleArticleBody(html).replace(/<[^>]*>/g, "");

describe("the revision's accessibility repairs", () => {
  it("gives an image with no alt an empty one, and leaves one that has alt alone", () => {
    const out = accessibleArticleBody(`<p><img src="https://x/a.png" width="20"></p>`);
    expect(out).toBe(`<p><img src="https://x/a.png" width="20" alt=""></p>`);
    const kept = `<p><img src="https://x/a.png" alt="A diagram"></p>`;
    expect(accessibleArticleBody(kept)).toBe(kept);
  });

  it("puts the alt inside a self-closing tag, not after its slash", () => {
    expect(accessibleArticleBody(`<p><img src="a.png"/></p>`)).toBe(`<p><img src="a.png" alt=""/></p>`);
  });

  it("names a link that has no text, no image alt and no title of its own", () => {
    const out = accessibleArticleBody(
      `<a href="https://en.wikipedia.org/wiki/File:Cyclic_group.svg"><img src="s.png"></a>`,
    );
    expect(out).toContain(`aria-label="File:Cyclic group.svg"`);
    expect(out).toContain(`alt=""`);
  });

  it("leaves a link that already has a name: its text, its image's alt, its title or its label", () => {
    for (const link of [
      `<a href="/wiki/Group">Group</a>`,
      `<a href="/wiki/Group"><img src="s.png" alt="The group"></a>`,
      `<a href="/wiki/Group" title="Group (mathematics)"><img src="s.png" alt=""></a>`,
      `<a href="/wiki/Group" aria-label="Group"><span></span></a>`,
    ]) {
      expect(accessibleArticleBody(link)).not.toContain(`aria-label="Group"` + " ");
      expect(accessibleArticleBody(link).match(/aria-label=/g)?.length ?? 0).toBeLessThan(2);
    }
    expect(accessibleArticleBody(`<a href="/wiki/Group">Group</a>`)).toBe(`<a href="/wiki/Group">Group</a>`);
  });

  it("marks Wikipedia's indentation <dl> presentational, and keeps a real definition list", () => {
    const indent = accessibleArticleBody(`<dl><dd><span class="mwe-math-element">x</span></dd></dl>`);
    expect(indent).toBe(`<dl role="presentation"><dd role="presentation"><span class="mwe-math-element">x</span></dd></dl>`);
    const real = `<dl><dt>Group</dt><dd>A set with an operation.</dd></dl>`;
    expect(accessibleArticleBody(real)).toBe(real);
  });

  it("leaves a list alone, stray child and all: ARIA cannot repair one without taking it away", () => {
    const list = `<ul><style>.x{}</style><li>one</li><ul><li>two</li></ul></ul>`;
    expect(accessibleArticleBody(list)).toBe(list);
  });

  it("never rewrites the revision's text, and leaves a body with nothing to fix byte-for-byte", () => {
    const body = `<p>In mathematics, an <b>abelian group</b> is a <a href="/wiki/Group">group</a>.</p>`;
    expect(accessibleArticleBody(body)).toBe(body);
    const messy = `<!-- <img src="a"> --><p>a &amp; b <img src="x.png"> <script>var a = "<li>";</script></p>`;
    // The projection of the OUTPUT's text against the INPUT's: the pass adds attributes,
    // so after the tags are stripped the two bodies read the same word for word.
    expect(stripped(messy)).toBe(messy.replace(/<[^>]*>/g, ""));
    expect(stripped(body)).toBe(body.replace(/<[^>]*>/g, ""));
    expect(accessibleArticleBody(messy)).toContain(`<!-- <img src="a"> -->`);
    expect(accessibleArticleBody(messy)).toContain(`<script>var a = "<li>";</script>`);
  });

  // String.toLowerCase is not length-preserving ("İ", U+0130, lowercases to two code
  // units), so the end of a <script>/<style> must be found in the body's own indices.
  // Looking it up in a lowercased copy made the scanner resume past real markup and
  // drop every repair after it — here the indentation <dl>.
  it("finds the end of a raw element in the body's own indices, whatever the text before it lowercases to", () => {
    const tail = `<style>.x{}</style><dl><dd>indent</dd></dl><p><img src="a.png"></p>`;
    const repaired = `<style>.x{}</style><dl role="presentation"><dd role="presentation">indent</dd></dl>`
      + `<p><img src="a.png" alt=""></p>`;
    for (const lead of ["I".repeat(20), "İ".repeat(20), "ẞ", "Σ"]) {
      expect(accessibleArticleBody(`<p>${lead}</p>${tail}`), lead).toBe(`<p>${lead}</p>${repaired}`);
    }
  });

  it("repairs an image and a link inside an annotation wrapper", () => {
    const out = accessibleArticleBody(
      `<span class="anno anno-formalized" data-anno-indices="0"><a href="/wiki/Abel"><img src="a.png"></a></span>`,
    );
    expect(out).toContain(`aria-label="Abel"`);
    expect(out).toContain(`alt=""`);
  });
});
