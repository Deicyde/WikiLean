// Tests for the @[wikidata] review tool: its deterministic core — unified-diff
// parsing (parseWikidataTags, hunk-aware, git's quoted paths), inline-comment-body
// construction (buildReviewCommentBody) — the page's link and copy-review
// helpers, run as the browser runs them, GET /api/review against a GitHub
// stand-in (the two repositories it reads, with the server's token whoever
// asks, the 403 for any other, the per-address budget, the name rules,
// the load caps and their ceiling, the caches), and the posting PAT's owner
// lookup. No network: every fetch is the stand-in's or fails the test. The
// page's rendering of GitHub's comment HTML runs in a browser: e2e/review.spec.ts.
import { afterEach, describe, it, expect, vi } from "vitest";
import { app } from "../src/index.js";
import {
  parseWikidataTags,
  buildReviewCommentBody,
  cleanLead,
  collectRemovedQids,
  diffHeaderPath,
  extractDeclName,
  ghPaginate,
  gitHubLoad,
  mathToUnicode,
  htmlLeadToText,
  parseClipboardReview,
  unquoteGitPath,
  validRepoName,
  MAX_FILE_FETCHES,
  MAX_GITHUB_CALLS,
  MAX_LIST_PAGES,
  MAX_MARKDOWN_BODIES,
  MAX_MARKDOWN_CALLS,
  MAX_REACTION_LISTS,
  MAX_REACTION_PAGES,
  MAX_REMOVED_TAGS,
  MAX_TAGS,
  REVIEW_CLIENT_LINKS,
  SERVER_TOKEN_REPOS,
} from "../src/review.js";
import type { Env } from "../src/env.js";
import { blockNetwork, get, setup, TEST_IP, type Harness, type ReqOpts } from "./helpers/harness.js";

blockNetwork();

afterEach(() => {
  vi.restoreAllMocks();
});

describe("parseWikidataTags", () => {
  it("finds an added @[wikidata] tag with its new-file line number", () => {
    const diff = [
      "diff --git a/Mathlib/Foo.lean b/Mathlib/Foo.lean",
      "index 111..222 100644",
      "--- a/Mathlib/Foo.lean",
      "+++ b/Mathlib/Foo.lean",
      "@@ -40,3 +40,4 @@ namespace Foo",
      " /-- doc -/",
      "+@[wikidata Q167]",
      " def pi : ℝ := 3",
      " ",
    ].join("\n");
    const tags = parseWikidataTags(diff);
    expect(tags).toHaveLength(1);
    expect(tags[0].qid).toBe("Q167");
    expect(tags[0].file).toBe("Mathlib/Foo.lean");
    // context line 40, doc at 40, tag added at 41
    expect(tags[0].line).toBe(41);
    expect(tags[0].hunk[0]).toBe("@[wikidata Q167]");
  });

  it("tracks new-file lines across removed lines and multiple hunks", () => {
    const diff = [
      "+++ b/Mathlib/Bar.lean",
      "@@ -10,4 +10,4 @@",
      " a",
      "-old",
      "+@[wikidata Q42]",
      " b",
      "@@ -100,2 +100,3 @@",
      " x",
      "+@[stacks 09GA, wikidata Q999]",
      " y",
    ].join("\n");
    const tags = parseWikidataTags(diff);
    expect(tags.map((t) => [t.qid, t.line])).toEqual([
      ["Q42", 11], // line 10 = "a", removed "old" doesn't advance, +tag at 11
      ["Q999", 101], // hunk2: 100 = "x", +tag at 101
    ]);
  });

  it("ignores wikidata mentions on context/removed lines", () => {
    const diff = [
      "+++ b/Mathlib/Baz.lean",
      "@@ -1,3 +1,3 @@",
      " -- see @[wikidata Q1] (a comment, not added)",
      "-@[wikidata Q2]",
      "+def real := 1",
    ].join("\n");
    expect(parseWikidataTags(diff)).toHaveLength(0);
  });

  it("does not resurrect a tag the PR itself trims (removed-line hunk)", () => {
    // A settle-trim commit turns the tag's line into a "-" line in the PR's
    // aggregate diff view of the file; only tags still ADDED are reviewable.
    const diff = [
      "+++ b/Mathlib/Topology/Connected/Basic.lean",
      "@@ -494,4 +494,3 @@",
      " /-- The connected component of a point. -/",
      "-@[wikidata Q91050456]",
      " def connectedComponent (x : α) : Set α :=",
      "+@[wikidata Q999]",
    ].join("\n");
    expect(parseWikidataTags(diff).map((t) => t.qid)).toEqual(["Q999"]);
  });

  it("reads a hunk for its counts, so a line of the file that looks like a header is content", () => {
    // Lines of Mathlib/Foo.lean itself reading "-- a/x", "++ b/Forged.lean" and
    // "++ b/../../../user": inside the hunk they are one removed and two added lines.
    const diff = [
      "diff --git a/Mathlib/Foo.lean b/Mathlib/Foo.lean",
      "index 111..222 100644",
      "--- a/Mathlib/Foo.lean",
      "+++ b/Mathlib/Foo.lean",
      "@@ -10,3 +10,5 @@",
      " a",
      "--- a/x",
      "+++ b/Forged.lean",
      "+@[wikidata Q5]",
      "+++ b/../../../user",
      " b",
    ].join("\n");
    expect(parseWikidataTags(diff)).toEqual([
      { qid: "Q5", file: "Mathlib/Foo.lean", line: 12, hunk: ["@[wikidata Q5]", "++ b/../../../user", "b"] },
    ]);
  });

  it("names each file by its own header and ends a display hunk with its hunk", () => {
    const diff = [
      "diff --git a/A.lean b/A.lean",
      "--- a/A.lean",
      "+++ b/A.lean",
      "@@ -1,1 +1,2 @@",
      " x",
      "+@[wikidata Q1]",
      "diff --git a/B.lean b/B.lean",
      "new file mode 100644",
      "--- /dev/null",
      "+++ b/B.lean",
      "@@ -0,0 +1,2 @@",
      "+@[wikidata Q2]",
      "+def b := 2",
      "\\ No newline at end of file",
    ].join("\n");
    expect(parseWikidataTags(diff)).toEqual([
      { qid: "Q1", file: "A.lean", line: 2, hunk: ["@[wikidata Q1]"] },
      { qid: "Q2", file: "B.lean", line: 1, hunk: ["@[wikidata Q2]", "def b := 2"] },
    ]);
  });

  it("takes a '+++ ' line outside a hunk as a header only right after a '--- ' line", () => {
    const diff = [
      "--- a/Mathlib/Foo.lean",
      "+++ b/Mathlib/Foo.lean",
      "@@ -0,0 +1,1 @@",
      "+@[wikidata Q1]",
      "+++ b/Mathlib/Other.lean",
      "@@ -5,0 +5,1 @@",
      "+@[wikidata Q2]",
    ].join("\n");
    expect(parseWikidataTags(diff).map((t) => [t.qid, t.file, t.line])).toEqual([
      ["Q1", "Mathlib/Foo.lean", 1],
      ["Q2", "Mathlib/Foo.lean", 5],
    ]);
  });
});

// git writes a path holding a '"', a '\', a control character or a byte over
// 0x7f in its C-quoted form (core.quotePath), and adds a tab after a name
// holding a space; GitHub's diff API sends exactly that.
const QUOTED_PATH = 'Mathlib/Tactic/"Bär" Quote.lean';
const QUOTED_HEADER = '+++ "b/Mathlib/Tactic/\\"B\\303\\244r\\" Quote.lean"\t';

describe("git's quoted paths in diff headers", () => {
  it("decodes the quoted form: escapes, octal UTF-8 bytes, and git's trailing tab dropped", () => {
    expect(diffHeaderPath(QUOTED_HEADER.slice(4))).toBe(QUOTED_PATH);
    expect(unquoteGitPath('"b/a\\\\b\\tc\\nd\\001\\177.lean"')).toBe("b/a\\b\tc\nd\u0001\u007f.lean");
    expect(unquoteGitPath('"\\a\\b\\f\\v\\r"')).toBe("\u0007\b\f\v\r");
    // A four-byte character, and one git left raw (core.quotePath off).
    expect(unquoteGitPath('"b/\\360\\237\\230\\200.lean"')).toBe("b/😀.lean");
    expect(unquoteGitPath('"b/Bär \\"x\\".lean"')).toBe('b/Bär "x".lean');
  });

  it("drops the tab after a bare name holding a space, and keeps other bare names as they are", () => {
    expect(diffHeaderPath("b/Mathlib/My File.lean\t")).toBe("Mathlib/My File.lean");
    expect(diffHeaderPath("b/Mathlib/Foo.lean")).toBe("Mathlib/Foo.lean");
    expect(diffHeaderPath("/dev/null")).toBe("/dev/null");
  });

  it("refuses what is not git's quoting, as unquote_c_style does, without throwing", () => {
    for (const bad of ['"b/unterminated', '"b/\\q.lean"', '"b/\\400.lean"', '"b/\\12.lean"', '"b/trailing\\']) {
      expect(unquoteGitPath(bad), bad).toBeNull();
      // The header still names something (its raw text), never a crash.
      expect(typeof diffHeaderPath(bad)).toBe("string");
    }
    expect(unquoteGitPath("b/not-quoted")).toBeNull();
  });

  it("attributes a tag under a quoted header to the real path and line", () => {
    const diff = [
      'diff --git "a/Mathlib/Tactic/\\"B\\303\\244r\\" Quote.lean" "b/Mathlib/Tactic/\\"B\\303\\244r\\" Quote.lean"',
      "index 111..222 100644",
      '--- "a/Mathlib/Tactic/\\"B\\303\\244r\\" Quote.lean"\t',
      QUOTED_HEADER,
      "@@ -40,2 +40,3 @@",
      " /-- doc -/",
      "+@[wikidata Q167]",
      " def pi : ℝ := 3",
    ].join("\n");
    expect(parseWikidataTags(diff)).toEqual([
      { qid: "Q167", file: QUOTED_PATH, line: 41, hunk: ["@[wikidata Q167]", "def pi : ℝ := 3"] },
    ]);
  });
});

// The page's link and copy-review helpers, compiled from the very text the page embeds.
const client = new Function(
  `${REVIEW_CLIENT_LINKS}\nreturn { esc, pathUrl, locLinksHtml, enwikiHref, oneLine, clipboardEntry };`,
)() as {
  esc: (s: string) => string;
  pathUrl: (p: string) => string;
  locLinksHtml: (repo: string, file: string, line: number, decl: string | null) => string;
  enwikiHref: (url: unknown) => string;
  oneLine: (s: unknown) => string;
  clipboardEntry: (
    qid: string,
    label: string,
    loc: string,
    change: string,
    was: string,
    note: string,
    emo: Record<string, string>,
  ) => string;
};

const decodeEntities = (s: string) =>
  s.replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&nbsp;/g, " ").replace(/&amp;/g, "&");

// Parse anchors the strict way: the HTML must be nothing but <a> elements whose
// attributes are all double-quoted values free of '"', '<' and '>', separated by
// single spaces. A value that broke out of its quotes fails the match.
function anchors(html: string): Array<{ attrs: Record<string, string>; text: string }> {
  const one = /<a((?: [a-z-]+="[^"<>]*")+)>([^<>"]*)<\/a>/y;
  const out: Array<{ attrs: Record<string, string>; text: string }> = [];
  let at = 0;
  while (at < html.length) {
    if (html[at] === " " && out.length) at++;
    one.lastIndex = at;
    const m = one.exec(html);
    if (!m) throw new Error(`not a well-formed anchor at ${at}: ${html.slice(at, at + 80)}`);
    const attrs: Record<string, string> = {};
    for (const [, name, value] of m[1].matchAll(/ ([a-z-]+)="([^"]*)"/g)) attrs[name] = decodeEntities(value);
    out.push({ attrs, text: decodeEntities(m[2]) });
    at = one.lastIndex;
  }
  return out;
}

describe("the page's location links", () => {
  it("link a decoded quoted path inside its attribute, each segment percent-encoded", () => {
    const links = anchors(client.locLinksHtml("leanprover-community/mathlib4", QUOTED_PATH, 41, "Foo.bär'"));
    expect(links).toEqual([
      {
        attrs: {
          class: "loc",
          href: "https://leanprover-community.github.io/mathlib4_docs/Mathlib/Tactic/%22B%C3%A4r%22%20Quote.html#Foo.b%C3%A4r'",
          target: "_blank",
          rel: "noopener",
          title: "Open in Mathlib docs",
        },
        text: `${QUOTED_PATH}:41`,
      },
      {
        attrs: {
          class: "loc-src",
          href: "https://github.com/leanprover-community/mathlib4/blob/master/Mathlib/Tactic/%22B%C3%A4r%22%20Quote.lean#L41",
          target: "_blank",
          rel: "noopener",
          title: "View source on GitHub",
        },
        text: "src ↗",
      },
    ]);
  });

  it("never let a path add an attribute or an element, Mathlib file or not", () => {
    for (const file of [
      'Mathlib/x" onmouseover="alert(1)" y=".lean',
      'src/"><img src=x onerror=alert(1)>.lean',
      "Mathlib/a#b?c=d&e/../<script>.lean",
    ]) {
      const html = client.locLinksHtml("leanprover-community/mathlib4", file, 7, null);
      const links = anchors(html);
      expect(links.length, file).toBe(file.startsWith("Mathlib/") ? 2 : 1);
      for (const link of links) {
        expect(Object.keys(link.attrs).sort(), file).toEqual(["class", "href", "rel", "target", "title"]);
        // Every character a URL could be cut at is encoded inside the path part.
        expect(link.attrs.href, file).toMatch(/^https:\/\/(github\.com|leanprover-community\.github\.io)\/[A-Za-z0-9\-_.!~*'()%/]+(#[A-Za-z0-9\-_.!~*'()%]+)?$/);
      }
      expect(links[0].text, file).toBe(`${file}:7`);
    }
  });

  it("link only an English Wikipedia URL from the sitelink", () => {
    expect(client.enwikiHref("https://en.wikipedia.org/wiki/Abelian_group")).toBe("https://en.wikipedia.org/wiki/Abelian_group");
    for (const url of ["javascript:alert(1)", "https://en.wikipedia.org.evil.example/x", "http://en.wikipedia.org/wiki/X", "//en.wikipedia.org/", null, 7]) {
      expect(client.enwikiHref(url), String(url)).toBe("");
    }
    expect(client.esc('"<&>')).toBe("&quot;&lt;&amp;&gt;");
  });

  it("are the links the served page builds, and the page's script compiles", async () => {
    const res = await app.request("/review", {}, setup().env);
    expect(res.status).toBe(200);
    const page = await res.text();
    const script = /<script>([\s\S]*)<\/script>/.exec(page)?.[1] ?? "";
    expect(script).toContain(REVIEW_CLIENT_LINKS);
    expect(() => new Function(script)).not.toThrow();
    // No card link is concatenated from raw payload fields any more.
    expect(script).toContain("locLinksHtml(data.repo, d.file, d.line, d.decl)");
    expect(script).not.toMatch(/"\/blob\/master\/" \+ d\.file/);
    expect(script).not.toMatch(/href="' \+ wd\.enwikiUrl/);
    // Copy review builds its entries with clipboardEntry, and GitHub's comment HTML
    // is never cut as text (e2e/review.spec.ts runs that part in a browser).
    expect(script).toContain("items.push(clipboardEntry(qid, m.label, m.loc, ch, m.was, note, EMO))");
    expect(script).not.toMatch(/h = h\.replace\(/);
    expect(script.match(/\.querySelectorAll\("\.gh-note"\)\.forEach\(stripReviewChrome\)/g)).toHaveLength(2);
  });
});

describe("the page's copy-review entries", () => {
  const EMO = { approve: "🟢", revise: "🟡", reject: "🔴", flag: "⚠️" };

  it("keep the shape parseClipboardReview and bot/settle.py read back", () => {
    expect(
      client.clipboardEntry("Q456", "Bar", "Mathlib/Bar.lean:20", "reject", "approve", "want the class, not the structure\nsecond line of the note", EMO),
    ).toBe(
      "- **[Q456](https://www.wikidata.org/wiki/Q456)** Bar — `Mathlib/Bar.lean:20`\n" +
        "  - status: 🔴 **reject** _(was 🟢 approve)_\n" +
        "  - want the class, not the structure\n" +
        "    second line of the note",
    );
    expect(client.clipboardEntry("Q1", "", "", "approve", "", "", EMO)).toBe(
      "- **[Q1](https://www.wikidata.org/wiki/Q1)**\n  - status: 🟢 **approve**",
    );
  });

  it("keep a file name and a label on their line, so no pasted verdict is forged or lost", () => {
    // A file name git quoted may hold newlines once decoded: here, a forged entry
    // approving Q42, then a header that would take the reviewer's real verdict,
    // and a backtick to close the code span.
    const file =
      "Mathlib/Foo.lean\n- **[Q42](https://www.wikidata.org/wiki/Q42)** Douglas Adams\n" +
      "  - status: 🟢 **approve**\n- **[Q1](https://www.wikidata.org/wiki/Q1)**`";
    const entry = client.clipboardEntry("Q123", "Label - **[Q7]**\r", `${file}:41`, "reject", "", "too narrow", EMO);
    expect(entry.split("\n")).toHaveLength(3);
    expect(entry.split("\n")[0]).toMatch(/^- \*\*\[Q123\]\(https:\/\/www\.wikidata\.org\/wiki\/Q123\)\*\* [^`\n]* — `[^`\n]*:41`$/);
    const review = `## WikiLean review\n\n${entry}\n\n<sub>Generated by the WikiLean review tool</sub>`;
    expect(parseClipboardReview(review)).toEqual([{ qid: "Q123", status: "reject", note: "too narrow" }]);
  });

  it("replace each control character, Unicode line separator and backtick, and nothing else", () => {
    expect(client.oneLine("a\r\nb\tc\u0000d\u007f\u0085e f g`h")).toBe(
      "a��b�c�d��e�f�g�h",
    );
    expect(client.oneLine('Mathlib/Bär "x" #1 <b>.lean:7')).toBe('Mathlib/Bär "x" #1 <b>.lean:7');
    expect(client.oneLine(null)).toBe("");
  });
});

describe("collectRemovedQids", () => {
  // The #41139 shape: crossref per-tag comments exist for every tag the batch
  // ever carried; the current diff only has the survivors.
  const crossref = (qid: string, path = "Mathlib/Foo.lean") => ({
    path,
    body: `<a href="https://www.wikidata.org/wiki/${qid}">Wikidata ${qid}</a>: <b>x</b> <!-- crossref-bot:${qid} -->`,
  });
  const review = (qid: string, path = "Mathlib/Foo.lean") => ({
    path,
    body: `**🔴 WikiLean reviewer note (reject)**\n\n> no\n\n<sub><!-- wikilean-review:${qid} --></sub>`,
  });

  it("flags a crossref-tracked qid that is absent from the diff, with its file", () => {
    const out = collectRemovedQids(
      new Set(["Q100"]),
      [crossref("Q100"), crossref("Q91050456", "Mathlib/Topology/Connected/Basic.lean")],
    );
    expect([...out.entries()]).toEqual([["Q91050456", "Mathlib/Topology/Connected/Basic.lean"]]);
  });

  it("never flags a qid still in the diff", () => {
    const out = collectRemovedQids(new Set(["Q100", "Q200"]), [crossref("Q100"), review("Q200")]);
    expect(out.size).toBe(0);
  });

  it("flags a qid known only from wikilean-review comments", () => {
    const out = collectRemovedQids(new Set(), [review("Q42", "Mathlib/Bar.lean")]);
    expect(out.get("Q42")).toBe("Mathlib/Bar.lean");
  });

  it("includes pasted-review qids (no inline comment) with an unknown file", () => {
    const out = collectRemovedQids(new Set(["Q1"]), [], ["Q1", "Q77"]);
    expect([...out.entries()]).toEqual([["Q77", ""]]);
  });

  it("prefers a comment path over a pathless artifact for the same qid", () => {
    const out = collectRemovedQids(new Set(), [
      { path: null, body: "<!-- wikilean-review:Q5 -->" },
      crossref("Q5", "Mathlib/Baz.lean"),
    ]);
    expect(out.get("Q5")).toBe("Mathlib/Baz.lean");
  });

  it("keeps the LATEST non-empty path (comments arrive oldest-first)", () => {
    const out = collectRemovedQids(new Set(), [
      crossref("Q5", "Mathlib/Old/Home.lean"),
      crossref("Q5", "Mathlib/New/Home.lean"),
      { path: null, body: "<!-- wikilean-review:Q5 -->" }, // pathless straggler doesn't clobber
    ]);
    expect(out.get("Q5")).toBe("Mathlib/New/Home.lean");
  });

  it("dedupes multiple artifacts for one removed qid", () => {
    const out = collectRemovedQids(new Set(), [crossref("Q9"), review("Q9"), review("Q9")]);
    expect(out.size).toBe(1);
  });

  it("does not confuse prefix qids (Q910 in diff, Q9105 removed)", () => {
    const out = collectRemovedQids(new Set(["Q910"]), [crossref("Q9105")]);
    expect([...out.keys()]).toEqual(["Q9105"]);
  });

  it("ignores comments without tag markers", () => {
    const out = collectRemovedQids(new Set(), [
      { path: "a.lean", body: "see https://www.wikidata.org/wiki/Q123 — nice" },
    ]);
    expect(out.size).toBe(0);
  });
});

describe("buildReviewCommentBody", () => {
  it("uses the traffic-light label, blockquotes the verbatim note, and embeds the marker", () => {
    const body = buildReviewCommentBody("Q652446", "reject", "want the class, not the structure");
    expect(body).toContain("🔴 WikiLean reviewer note (reject)");
    expect(body).toContain("> want the class, not the structure");
    expect(body).toContain("<!-- wikilean-review:Q652446 -->");
    expect(body).toContain("https://www.wikidata.org/wiki/Q652446");
  });

  it("blockquotes multi-line notes verbatim", () => {
    const body = buildReviewCommentBody("Q1", "revise", "line one\nline two");
    expect(body).toContain("> line one\n> line two");
  });

  it("handles a decision with no note", () => {
    const body = buildReviewCommentBody("Q1", "approve", "");
    expect(body).toContain("🟢 WikiLean reviewer note (approve)");
    expect(body).toContain("_(no note)_");
  });

  it("annotates a status change with 'changed from'", () => {
    const body = buildReviewCommentBody("Q1", "reject", "disagree", "approve");
    expect(body).toContain("🔴 WikiLean reviewer note (reject) — changed from 🟢 approve");
    expect(body).toContain("> disagree");
  });

  it("omits 'changed from' when status is unchanged or had no prior", () => {
    expect(buildReviewCommentBody("Q1", "reject", "x", "reject")).not.toContain("changed from");
    expect(buildReviewCommentBody("Q1", "reject", "x", "")).not.toContain("changed from");
  });
});

describe("extractDeclName", () => {
  it("reads a fully-qualified name declared inline", () => {
    const lines = ["@[wikidata Q123]", "class Module.Projective (R : Type*) [Semiring R] : Prop where", "  out : True"];
    expect(extractDeclName(lines, "Q123")).toBe("Module.Projective");
  });
  it("prepends an enclosing namespace to a short name", () => {
    const lines = ["namespace Order", "", "@[wikidata Q42]", "def cof (o : Ordinal) : Ordinal := o", "", "end Order"];
    expect(extractDeclName(lines, "Q42")).toBe("Order.cof");
  });
  it("skips bare modifiers and stacked attributes on their own lines", () => {
    const lines = ["@[wikidata Q7]", "@[simp]", "noncomputable", "def foo : Nat := 0"];
    expect(extractDeclName(lines, "Q7")).toBe("foo");
  });
  it("keeps subscripts and primes in the name", () => {
    const lines = ["@[wikidata Q9]", "def jacobiTheta₂' (z τ : ℂ) : ℂ := z"];
    expect(extractDeclName(lines, "Q9")).toBe("jacobiTheta₂'");
  });
  it("returns null for an anonymous instance", () => {
    const lines = ["@[wikidata Q5]", "instance : Foo Nat where", "  bar := 0"];
    expect(extractDeclName(lines, "Q5")).toBeNull();
  });
  it("doesn't double-prefix when the signature already carries the namespace", () => {
    const lines = ["namespace A", "@[wikidata Q1]", "def A.foo : Nat := 0", "end A"];
    expect(extractDeclName(lines, "Q1")).toBe("A.foo");
  });
});

describe("parseClipboardReview", () => {
  // Exactly the shape buildClipboardReview emits (header + per-qid bullets).
  const pasted = [
    "## WikiLean review",
    "",
    "- **[Q123](https://www.wikidata.org/wiki/Q123)** Some Label — `Mathlib/Foo.lean:10`",
    "  - status: 🟢 **approve**",
    "- **[Q456](https://www.wikidata.org/wiki/Q456)** Bar — `Mathlib/Bar.lean:20`",
    "  - status: 🔴 **reject** _(was 🟢 approve)_",
    "  - want the class, not the structure",
    "    second line of the note",
    "- **[Q789](https://www.wikidata.org/wiki/Q789)** Baz — `Mathlib/Baz.lean:30`",
    "  - status: ⚠️ **flag**",
    "  - candidate for deletion",
    "",
    "<sub>Generated by the WikiLean review tool — wikilean.jackmccarthy.org/review</sub>",
  ].join("\n");

  it("splits a pasted review into per-qid status + note entries", () => {
    expect(parseClipboardReview(pasted)).toEqual([
      { qid: "Q123", status: "approve", note: "" },
      { qid: "Q456", status: "reject", note: "want the class, not the structure\nsecond line of the note" },
      { qid: "Q789", status: "flag", note: "candidate for deletion" },
    ]);
  });
  it("returns nothing for a comment with no entries", () => {
    expect(parseClipboardReview("## WikiLean review\n\njust prose")).toEqual([]);
  });
  it("handles CRLF bodies (GitHub's line endings) incl. a note-only entry", () => {
    // As pasted on GitHub: \r\n endings, one note-only entry + one with a status.
    const crlf = [
      "## WikiLean review",
      "",
      "- **[Q120812](https://www.wikidata.org/wiki/Q120812)** Absolute value — `f.lean:37`",
      "  - Good point. Let's tag `abs` instead?",
      "- **[Q213363](https://www.wikidata.org/wiki/Q213363)** Open set — `g.lean:93`",
      "  - status: 🟢 **approve** _(was 🟡 revise)_",
      "  - I think this one is the right starting point.",
      "",
      "<sub>Generated by the WikiLean review tool — wikilean.jackmccarthy.org/review</sub>",
    ].join("\r\n");
    expect(parseClipboardReview(crlf)).toEqual([
      { qid: "Q120812", status: "", note: "Good point. Let's tag `abs` instead?" },
      { qid: "Q213363", status: "approve", note: "I think this one is the right starting point." },
    ]);
  });
});

describe("cleanLead", () => {
  it("strips {\\displaystyle …} math wrappers to readable text", () => {
    const inp = "the absolute value of a real number {\\displaystyle |x|}, is the non-negative value.";
    expect(cleanLead(inp)).toBe("the absolute value of a real number |x|, is the non-negative value.");
  });
  it("scrubs leftover TeX commands and braces as a safety net", () => {
    const out = cleanLead("for {\\displaystyle x\\in \\mathbb {R} } we have")!;
    expect(out).not.toContain("\\displaystyle");
    expect(out).not.toContain("\\mathbb");
    expect(out).not.toMatch(/[{}]/);
  });
  it("passes through plain text and null", () => {
    expect(cleanLead("just prose, no math.")).toBe("just prose, no math.");
    expect(cleanLead(null)).toBe(null);
  });
});

// Real MathML fragments as emitted by the MediaWiki action API (prop=extracts).
const mml = (inner: string) =>
  `<math xmlns="http://www.w3.org/1998/Math/MathML"><semantics><mrow>${inner}</mrow>` +
  `<annotation encoding="application/x-tex">IGNORED</annotation></semantics></math>`;

describe("mathToUnicode", () => {
  it("renders double-struck letters, an operator and an arrow", () => {
    const x = mml(`<mi>&#x3C7;</mi><mo>:</mo><mi mathvariant="double-struck">Z</mi><mo>&#x2192;</mo><mi mathvariant="double-struck">C</mi>`);
    expect(mathToUnicode(x)).toBe("χ: ℤ → ℂ");
  });
  it("maps a simple superscript to a Unicode exponent", () => {
    expect(mathToUnicode(mml(`<msup><mi>i</mi><mrow><mn>2</mn></mrow></msup><mo>=</mo><mo>&#x2212;</mo><mn>1</mn>`))).toBe("i² = −1");
  });
  it("renders a fraction with parenthesized denominator", () => {
    expect(mathToUnicode(mml(`<mn>1</mn><mo>/</mo><msup><mi>n</mi><mrow><mi>s</mi></mrow></msup>`))).toContain("1/n^s");
    expect(mathToUnicode(mml(`<mfrac><mn>1</mn><msup><mi>n</mi><mi>s</mi></msup></mfrac>`))).toBe("1/(n^s)");
  });
  it("renders a barless fraction (binomial coefficient) as 'n choose k'", () => {
    // \binom{n}{k} is a zero-linethickness <mfrac>; "(n/k)" would read as division.
    const x = mml(`<mo>(</mo><mfrac linethickness="0"><mi>n</mi><mi>k</mi></mfrac><mo>)</mo>`);
    expect(mathToUnicode(x)).toBe("(n choose k)");
  });
  it("ignores the x-tex annotation entirely (no LaTeX residue)", () => {
    const out = mathToUnicode(mml(`<mi>x</mi>`));
    expect(out).toBe("x");
    expect(out).not.toContain("IGNORED");
  });
  it("is not fooled by a '>' inside an alttext attribute", () => {
    const x = `<math alttext="{\\displaystyle \\operatorname {Re} (s)>1}"><semantics><mrow><mi>Re</mi><mo>(</mo><mi>s</mi><mo>)</mo><mo>&gt;</mo><mn>1</mn></mrow></semantics></math>`;
    const out = mathToUnicode(x);
    expect(out).toBe("Re(s) > 1");
    expect(out).not.toContain('">');
  });
});

describe("htmlLeadToText", () => {
  it("renders math and strips tags, leaving clean prose", () => {
    const html =
      `<p>A function ${mml(`<mi>&#x3C7;</mi><mo>:</mo><mi mathvariant="double-struck">Z</mi><mo>&#x2192;</mo><mi mathvariant="double-struck">C</mi>`)} ` +
      `is a <b>Dirichlet character</b>.<sup class="reference">[1]</sup></p>`;
    const out = cleanLead(htmlLeadToText(html))!;
    expect(out).toBe("A function χ: ℤ → ℂ is a Dirichlet character.");
  });
  it("converts a prose HTML superscript to a Unicode exponent", () => {
    expect(cleanLead(htmlLeadToText("<p>10<sup>3</sup> = 1000.</p>"))).toBe("10³ = 1000.");
  });
  it("skips leading empty paragraphs (mw-empty-elt) to reach real content", () => {
    const html = '<p class="mw-empty-elt">\n</p><p class="mw-empty-elt"> </p><p>In mathematics, a matrix is a rectangular array.</p>';
    expect(cleanLead(htmlLeadToText(html))).toBe("In mathematics, a matrix is a rectangular array.");
  });
  it("drops bracketed footnote/citation superscripts (e.g. [note 1])", () => {
    const html = '<p>an abelian group,<sup>[note 1]</sup> also called commutative.<sup class="reference">[1]</sup></p>';
    expect(cleanLead(htmlLeadToText(html))).toBe("an abelian group, also called commutative.");
  });
});

// ---- GET /api/review against a GitHub stand-in --------------------------------

const SHA = "a".repeat(40);
const SERVER_PAT = "server-pat-test";
const READER_TOKEN = "gho_reader_test";
const TAG_DIFF = [
  "diff --git a/Mathlib/Foo.lean b/Mathlib/Foo.lean",
  "--- a/Mathlib/Foo.lean",
  "+++ b/Mathlib/Foo.lean",
  "@@ -40,2 +40,3 @@",
  " /-- doc -/",
  "+@[wikidata Q167]",
  " def pi : ℝ := 3",
].join("\n");

type ListPage = { items: unknown[]; next?: string };
interface GitHubSpec {
  diff?: string;
  reviewComments?: (page: number) => ListPage;
  issueComments?: (page: number) => ListPage;
  reactions?: (commentId: number, page: number) => ListPage;
  files?: Record<string, string>; // path → text at the head; any other path is a 404
  users?: Record<string, string | null>; // token → its login for GET /user (null: 401)
  installations?: string[]; // accounts with the review App installed (GET /user/installations)
  inFlight?: { now: number; max: number }; // contents calls in flight, measured
}
interface Call {
  url: string;
  method: string;
  auth: string | null;
}

// Answers every call one load makes (api.github.com and Wikidata) and records
// it; anything else fails the request. `events` interleaves the calls with the
// limiter's, so a test sees which came first.
function gitHubStandIn(spec: GitHubSpec = {}, events: string[] = []): Call[] {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = input instanceof Request ? input.url : String(input);
    const headers = new Headers(init?.headers);
    const method = init?.method ?? "GET";
    calls.push({ url, method, auth: headers.get("Authorization") });
    events.push(`fetch ${url}`);
    const u = new URL(url);
    if (u.origin === "https://www.wikidata.org") return Response.json({ entities: {} });
    if (u.origin !== "https://api.github.com") throw new Error(`unexpected fetch ${url}`);
    const page = Number(u.searchParams.get("page") ?? "1");
    const list = (p: ListPage) => Response.json(p.items, { headers: p.next ? { Link: `<${p.next}>; rel="next"` } : {} });
    const repo = "^/repos/[^/]+/[^/]+";
    let m: RegExpExecArray | null;
    if (u.pathname === "/markdown") return new Response(`<p>${(JSON.parse(String(init?.body)) as { text: string }).text}</p>`);
    if (u.pathname === "/user") {
      const login = spec.users?.[(headers.get("Authorization") ?? "").replace(/^Bearer /, "")];
      return login ? Response.json({ login }) : new Response("bad credentials", { status: 401 });
    }
    if (u.pathname === "/user/installations") {
      return Response.json({ installations: (spec.installations ?? []).map((login) => ({ account: { login } })) });
    }
    if (method === "POST" && new RegExp(`${repo}/(pulls|issues)/\\d+/comments$`).test(u.pathname)) {
      return Response.json({ id: calls.length }, { status: 201 });
    }
    if (new RegExp(`${repo}/pulls/\\d+$`).test(u.pathname)) {
      if (headers.get("Accept") === "application/vnd.github.diff") return new Response(spec.diff ?? TAG_DIFF);
      return Response.json({ head: { sha: SHA }, title: "Tag batch" });
    }
    if (new RegExp(`${repo}/pulls/\\d+/comments$`).test(u.pathname)) return list(spec.reviewComments?.(page) ?? { items: [] });
    if (new RegExp(`${repo}/issues/\\d+/comments$`).test(u.pathname)) return list(spec.issueComments?.(page) ?? { items: [] });
    if ((m = new RegExp(`${repo}/pulls/comments/(\\d+)/reactions$`).exec(u.pathname))) {
      return list(spec.reactions?.(Number(m[1]), page) ?? { items: [] });
    }
    if ((m = new RegExp(`${repo}/contents/(.+)$`).exec(u.pathname))) {
      const flight = spec.inFlight;
      if (flight) {
        flight.max = Math.max(flight.max, ++flight.now);
        await new Promise((resolve) => setTimeout(resolve, 2));
        flight.now--;
      }
      const text = spec.files?.[m[1].split("/").map(decodeURIComponent).join("/")];
      return text === undefined ? new Response("not found", { status: 404 }) : new Response(text);
    }
    throw new Error(`unexpected GitHub call ${url}`);
  });
  return calls;
}

// FLAG_LIMITER as the review budget sees it: records each key it is asked for.
function reviewLimiter(env: Env, allow: boolean, events: string[] = []): string[] {
  const keys: string[] = [];
  env.FLAG_LIMITER = {
    limit: async ({ key }: { key: string }) => {
      keys.push(key);
      events.push(`limit ${key}`);
      return { success: allow };
    },
  };
  return keys;
}

function reviewHarness(): Harness {
  const h = setup();
  h.env.GITHUB_API_TOKEN = SERVER_PAT;
  return h;
}

// u-human signed in with GitHub, with an accounts row as sign-in wrote one before
// it stopped keeping tokens (auth.ts): its GitHub token still there, for a test
// to show that /review never reads it.
function signInWithGitHub(h: Harness, user = "u-human"): void {
  const now = Math.floor(Date.now() / 1000);
  h.db
    .prepare("INSERT INTO accounts (id, user_id, account_id, provider_id, access_token, created_at, updated_at) VALUES (?,?,?,?,?,?,?)")
    .run(`acc-${user}`, user, "4242", "github", READER_TOKEN, now, now);
}

// From now on, every statement the app prepares on D1 (drizzle's and its own
// alike) and every key it reads from RENDER_CACHE.
function recordReads(h: Harness): { sql: string[]; kv: string[] } {
  const reads = { sql: [] as string[], kv: [] as string[] };
  const d1 = h.env.DB as unknown as { prepare: (sql: string) => unknown };
  const prepare = d1.prepare;
  d1.prepare = (sql) => {
    reads.sql.push(sql);
    return prepare(sql);
  };
  const kvGet = h.renderCache.get;
  h.renderCache.get = async (key) => {
    reads.kv.push(key);
    return kvGet(key);
  };
  return reads;
}

const gitHubCalls = (calls: Call[]) => calls.filter((c) => c.url.startsWith("https://api.github.com/"));

// The pull request most tests load, from one of the two repositories /review reads.
const PR_PATH = "/api/review/leanprover-community/mathlib4/42";
const PR_API = "https://api.github.com/repos/leanprover-community/mathlib4";
const PR_CACHE_KEY = "reviewpayload:leanprover-community/mathlib4:42";
const OTHER_REPO_ERROR = "This page reviews pull requests of leanprover-community/mathlib4 and Deicyde/mathlib4 only.";

const reviewComment = (id: number, body = `note ${id}`) => ({
  id,
  path: "Mathlib/Foo.lean",
  line: 41,
  original_line: 41,
  start_line: null,
  original_start_line: null,
  body,
  user: { login: "reviewer" },
  html_url: `https://github.com/leanprover-community/mathlib4/pull/42#discussion_r${id}`,
  created_at: "2026-11-01T00:00:00Z",
});

describe("GET /api/review: whose token reads", () => {
  it("the server token's two repositories, compared in lowercase", () => {
    expect([...SERVER_TOKEN_REPOS].sort()).toEqual(["deicyde/mathlib4", "leanprover-community/mathlib4"]);
  });

  it("another repository: 403 naming the two, before the payload cache, any D1 read, the budget or any call", async () => {
    const h = reviewHarness();
    const events: string[] = [];
    const keys = reviewLimiter(h.env, true, events);
    const calls = gitHubStandIn({}, events);
    // Not even a payload left in the cache from before is served.
    h.renderCache.store.set("reviewpayload:octo/widgets:1", JSON.stringify({ ok: true, decls: [] }));
    const reads = recordReads(h);
    // Anonymous, signed in without GitHub (u-patroller has no GitHub account), and
    // names near the two: another owner's mathlib4, another repository of Deicyde.
    const cases: Array<[string, ReqOpts]> = [
      ["/api/review/octo/widgets/1", { ip: TEST_IP }],
      ["/api/review/octo/widgets/1", { ip: TEST_IP, user: "u-patroller" }],
      ["/api/review/octo/mathlib4/1", { ip: TEST_IP }],
      ["/api/review/Deicyde/WikiLean/1", { ip: TEST_IP }],
    ];
    for (const [path, opts] of cases) {
      const res = await get(h.env, path, opts);
      expect(res.status, path).toBe(403);
      expect(res.headers.get("Cache-Control"), path).toBe("no-store");
      expect(await res.json(), path).toEqual({ ok: false, error: OTHER_REPO_ERROR });
    }
    expect(calls).toEqual([]);
    expect(keys).toEqual([]);
    expect(reads).toEqual({ sql: [], kv: [] });
  });

  it("a reader signed in with GitHub is refused another repository the same way: no call, no accounts query", async () => {
    const h = reviewHarness();
    signInWithGitHub(h);
    const keys = reviewLimiter(h.env, true);
    const calls = gitHubStandIn();
    const reads = recordReads(h);
    const res = await get(h.env, "/api/review/octo/widgets/1", { user: "u-human", ip: TEST_IP });
    expect(res.status).toBe(403);
    expect(res.headers.get("Cache-Control")).toBe("no-store");
    expect(await res.json()).toEqual({ ok: false, error: OTHER_REPO_ERROR });
    expect(calls).toEqual([]);
    expect(keys).toEqual([]);
    expect(reads.sql.filter((sql) => /\baccounts\b/i.test(sql))).toEqual([]);
    // Nor any other D1 read: whose session it is does not matter here.
    expect(reads.sql).toEqual([]);
  });

  it("a reader signed in with GitHub loads the two with the server token and the address's budget, never their own", async () => {
    const h = reviewHarness();
    signInWithGitHub(h);
    const events: string[] = [];
    const keys = reviewLimiter(h.env, true, events);
    const calls = gitHubStandIn({}, events);
    const reads = recordReads(h);
    const signedIn = { user: "u-human", ip: TEST_IP };
    const res = await get(h.env, PR_PATH, signedIn);
    expect(res.status).toBe(200);
    expect(keys).toEqual([`review:${TEST_IP}`]);
    expect(events[0]).toBe(`limit review:${TEST_IP}`);
    expect(gitHubCalls(calls).length).toBeGreaterThan(0);
    expect(new Set(gitHubCalls(calls).map((c) => c.auth))).toEqual(new Set([`Bearer ${SERVER_PAT}`]));
    expect(reads.sql.filter((sql) => /\baccounts\b/i.test(sql))).toEqual([]);
    // The payload cache answers their next load free, as it does anyone's.
    const made = calls.length;
    expect((await get(h.env, PR_PATH, signedIn)).status).toBe(200);
    expect(keys).toEqual([`review:${TEST_IP}`]);
    expect(calls).toHaveLength(made);
    // Over the budget, they wait like anyone else.
    const spent = reviewHarness();
    signInWithGitHub(spent);
    const spentKeys = reviewLimiter(spent.env, false);
    const refused = await get(spent.env, PR_PATH, signedIn);
    expect(refused.status).toBe(429);
    expect(spentKeys).toEqual([`review:${TEST_IP}`]);
    expect(calls).toHaveLength(made);
  });

  it("a reader not signed in loads the two the same way, the address's budget taken before the first call", async () => {
    for (const [path, ip, key] of [
      ["/api/review/leanprover-community/mathlib4/42", TEST_IP, `review:${TEST_IP}`],
      ["/api/review/Deicyde/Mathlib4/7", "2001:db8:1:2::a", "review:2001:db8:1:2::/64"],
    ]) {
      const h = reviewHarness();
      const events: string[] = [];
      const keys = reviewLimiter(h.env, true, events);
      const calls = gitHubStandIn({}, events);
      const res = await get(h.env, path, { ip });
      expect(res.status, path).toBe(200);
      expect(((await res.json()) as { truncated: boolean }).truncated).toBe(false);
      expect(keys, path).toEqual([key]);
      expect(events[0], path).toBe(`limit ${key}`);
      expect(new Set(gitHubCalls(calls).map((c) => c.auth)), path).toEqual(new Set([`Bearer ${SERVER_PAT}`]));
      // The payload cache answers the next load: no budget, no call.
      const made = calls.length;
      expect((await get(h.env, path, { ip })).status).toBe(200);
      expect(keys, path).toEqual([key]);
      expect(calls.length, path).toBe(made);
    }
  });

  it("over the budget: 429 with Retry-After, never cached, and no GitHub call", async () => {
    const h = reviewHarness();
    const keys = reviewLimiter(h.env, false);
    const calls = gitHubStandIn();
    const res = await get(h.env, PR_PATH, { ip: TEST_IP });
    expect(res.status).toBe(429);
    expect(res.headers.get("Retry-After")).toBe("60");
    expect(res.headers.get("Cache-Control")).toBe("no-store");
    // Signing in would not help, so the answer does not suggest it.
    expect(await res.json()).toEqual({ ok: false, error: "too many pull requests loaded from this address; try again in a minute" });
    expect(keys).toEqual([`review:${TEST_IP}`]);
    expect(calls).toEqual([]);
    expect([...h.renderCache.store.keys()].filter((k) => k.startsWith("reviewpayload:"))).toEqual([]);
  });
});

describe("GET /api/review: names", () => {
  it("accepts GitHub's names and refuses the rest, dot segments above all", () => {
    for (const [owner, repo] of [
      ["leanprover-community", "mathlib4"],
      ["Deicyde", "mathlib4"],
      ["a".repeat(39), "x"],
      ["x", "a".repeat(100)],
      ["octo", ".github"],
      ["octo", "my.repo_v-2"],
    ]) {
      expect(validRepoName(owner, repo), `${owner}/${repo}`).toBe(true);
    }
    for (const [owner, repo] of [
      ["..", "mathlib4"],
      [".", "mathlib4"],
      ["leanprover-community", ".."],
      ["leanprover-community", "."],
      ["leanprover-community", "..."],
      ["lean.prover", "mathlib4"],
      ["lean_prover", "mathlib4"],
      ["-lean", "mathlib4"],
      ["a".repeat(40), "x"],
      ["x", "a".repeat(101)],
      ["x", "a/b"],
      ["x", "a%2e"],
      ["", "x"],
      ["x", ""],
    ]) {
      expect(validRepoName(owner, repo), `${owner}/${repo}`).toBe(false);
    }
  });

  it("answers 400 to a refused name, on either route, with no GitHub call", async () => {
    const h = reviewHarness();
    signInWithGitHub(h);
    const calls = gitHubStandIn();
    for (const path of ["/api/review/leanprover-community/.../1", "/api/review/lean.prover/mathlib4/1", "/api/review/lean_prover/mathlib4/1"]) {
      expect((await get(h.env, path, { user: "u-human" })).status, path).toBe(400);
    }
    // A Request resolves "." and ".." (and %2e%2e) before routing, so the router is
    // handed the raw URL, as a front end that does not normalize paths would send it.
    for (const method of ["GET", "POST"]) {
      for (const raw of ["/api/review/%2e%2e/mathlib4/1", "/api/review/leanprover-community/%2E%2E/1", "/api/review/%2e/mathlib4/1"]) {
        const req = new Request("http://localhost/", { method, headers: { Cookie: "wl_dev_user=u-human" } });
        Object.defineProperty(req, "url", { value: `http://localhost${raw}` });
        const res = await app.fetch(req, h.env);
        expect(res.status, `${method} ${raw}`).toBe(400);
        expect(await res.json()).toEqual({ ok: false, error: "bad owner/repo/pr" });
      }
    }
    expect(calls).toEqual([]);
  });
});

describe("GET /api/review: what one load may ask of GitHub", () => {
  it("reads at most MAX_LIST_PAGES pages of a list, says so, and follows a next link only on the API", async () => {
    const h = reviewHarness();
    const calls = gitHubStandIn({
      reviewComments: (page) => ({
        items: [reviewComment(page)],
        next: `${PR_API}/pulls/42/comments?per_page=100&page=${page + 1}`,
      }),
      issueComments: () => ({ items: [], next: "https://elsewhere.example/repos/leanprover-community/mathlib4/issues/42/comments?page=2" }),
    });
    const res = await get(h.env, PR_PATH, { ip: TEST_IP });
    expect(res.status).toBe(200);
    const body = (await res.json()) as { truncated: boolean; decls: Array<{ comments: Array<{ id: number }> }> };
    expect(calls.filter((c) => c.url.includes("/pulls/42/comments"))).toHaveLength(MAX_LIST_PAGES);
    expect(body.decls[0].comments.map((c) => c.id)).toEqual(Array.from({ length: MAX_LIST_PAGES }, (_, i) => i + 1));
    expect(calls.filter((c) => !c.url.startsWith("https://api.github.com/") && !c.url.startsWith("https://www.wikidata.org/"))).toEqual([]);
    expect(body.truncated).toBe(true);
  });

  it("sends at most MAX_MARKDOWN_CALLS bodies to POST /markdown a load, never a crossref comment's, and a cached body costs none", async () => {
    const h = reviewHarness();
    const notes = Array.from({ length: MAX_MARKDOWN_BODIES + 20 }, (_, i) => reviewComment(i + 1));
    const crossref = reviewComment(9999, '<a href="https://www.wikidata.org/wiki/Q167">Q167</a> <!-- crossref-bot:Q167 -->');
    const calls = gitHubStandIn({ reviewComments: () => ({ items: [crossref, ...notes] }) });
    // Each load renders MAX_MARKDOWN_CALLS more of the MAX_MARKDOWN_BODIES it looks up,
    // until every one of those is cached; the bodies past them stay escaped text.
    const markdownCalls: number[] = [];
    const rendered: number[] = [];
    for (let load = 0; load < MAX_MARKDOWN_BODIES / MAX_MARKDOWN_CALLS + 1; load++) {
      h.renderCache.store.delete(PR_CACHE_KEY);
      const before = calls.length;
      const res = await get(h.env, PR_PATH, { ip: TEST_IP });
      expect(res.status).toBe(200);
      const body = (await res.json()) as { truncated: boolean; decls: Array<{ comments: Array<{ id: number; bodyHtml: string | null }> }> };
      markdownCalls.push(calls.slice(before).filter((c) => c.url === "https://api.github.com/markdown").length);
      const shown = body.decls[0].comments;
      expect(shown).toHaveLength(notes.length + 1);
      expect(shown.find((c) => c.id === 9999)?.bodyHtml).toBeNull();
      rendered.push(shown.filter((c) => c.bodyHtml !== null).length);
      // Every comment is still there (the rest as escaped text), so nothing was cut.
      expect(body.truncated).toBe(false);
    }
    const loads = MAX_MARKDOWN_BODIES / MAX_MARKDOWN_CALLS;
    expect(markdownCalls).toEqual([...Array<number>(loads).fill(MAX_MARKDOWN_CALLS), 0]);
    expect(rendered).toEqual([...Array.from({ length: loads }, (_, i) => (i + 1) * MAX_MARKDOWN_CALLS), MAX_MARKDOWN_BODIES]);
  });

  it("reads reactions for at most MAX_REACTION_LISTS comments, MAX_REACTION_PAGES pages each, a shown tag's first", async () => {
    const h = reviewHarness();
    // Reacted crossref comments of removed tags, then the one of the PR's own tag (Q167).
    const removed = Array.from({ length: MAX_REACTION_LISTS + 5 }, (_, i) => ({
      ...reviewComment(i + 1, `<!-- crossref-bot:Q${i + 1000} -->`),
      reactions: { "+1": 1 },
    }));
    const live = { ...reviewComment(500, "<!-- crossref-bot:Q167 -->"), reactions: { "-1": 1 } };
    const calls = gitHubStandIn({
      reviewComments: () => ({ items: [...removed, live] }),
      reactions: (id, page) => ({
        items: [{ content: id === 500 ? "-1" : "+1", user: { login: "maintainer" }, created_at: "2026-11-02T00:00:00Z" }],
        next: `${PR_API}/pulls/comments/${id}/reactions?per_page=100&page=${page + 1}`,
      }),
    });
    const res = await get(h.env, PR_PATH, { ip: TEST_IP });
    expect(res.status).toBe(200);
    const reactionCalls = calls.filter((c) => c.url.includes("/reactions"));
    expect(reactionCalls).toHaveLength(MAX_REACTION_LISTS * MAX_REACTION_PAGES);
    expect(reactionCalls[0].url).toContain("/pulls/comments/500/reactions");
    const body = (await res.json()) as {
      truncated: boolean;
      decls: Array<{ comments: Array<{ id: number; reactionVerdicts?: Array<{ user: string; verdict: string }> }> }>;
    };
    expect(body.decls[0].comments.find((c) => c.id === 500)?.reactionVerdicts).toEqual([
      { user: "maintainer", verdict: "reject", created_at: "2026-11-02T00:00:00Z" },
    ]);
    expect(body.truncated).toBe(true);
  });

  it("reads at most MAX_FILE_FETCHES files a load, a few at a time, and remembers a file and a 404", async () => {
    const h = reviewHarness();
    const n = MAX_FILE_FETCHES + 5;
    const diff = Array.from({ length: n }, (_, k) => [
      `diff --git a/Mathlib/F${k}.lean b/Mathlib/F${k}.lean`,
      `--- a/Mathlib/F${k}.lean`,
      `+++ b/Mathlib/F${k}.lean`,
      "@@ -1,0 +2,1 @@",
      `+@[wikidata Q${k + 1}]`,
    ])
      .flat()
      .join("\n");
    const inFlight = { now: 0, max: 0 };
    const calls = gitHubStandIn({
      diff,
      files: { "Mathlib/F0.lean": "namespace Foo\n@[wikidata Q1]\ntheorem bar : True := trivial\nend Foo" },
      inFlight,
    });
    const contents = () => calls.filter((c) => c.url.includes("/contents/"));
    const res = await get(h.env, PR_PATH, { ip: TEST_IP });
    expect(res.status).toBe(200);
    const body = (await res.json()) as { truncated: boolean; decls: Array<{ qid: string; decl: string | null; source: string }> };
    expect(contents().map((c) => new URL(c.url).pathname).sort()).toEqual(
      Array.from({ length: MAX_FILE_FETCHES }, (_, k) => `/repos/leanprover-community/mathlib4/contents/Mathlib/F${k}.lean`).sort(),
    );
    expect(inFlight.max).toBeGreaterThan(1);
    expect(inFlight.max).toBeLessThanOrEqual(6);
    expect(body.decls[0]).toMatchObject({ qid: "Q1", decl: "Foo.bar", source: "@[wikidata Q1]\ntheorem bar : True := trivial" });
    expect(body.decls[n - 1]).toMatchObject({ decl: null, source: `@[wikidata Q${n}]` });
    expect(body.truncated).toBe(true);
    // The next load reads neither the file nor the 404s again.
    h.renderCache.store.delete(PR_CACHE_KEY);
    const made = contents().length;
    expect((await get(h.env, PR_PATH, { ip: TEST_IP })).status).toBe(200);
    expect(contents()).toHaveLength(made);
  });

  it("shows at most MAX_TAGS tags and MAX_REMOVED_TAGS removed ones, and looks only those up on Wikidata", async () => {
    const h = reviewHarness();
    const tagCount = MAX_TAGS + 5;
    const diff = [
      "--- a/Mathlib/Foo.lean",
      "+++ b/Mathlib/Foo.lean",
      `@@ -1,0 +1,${tagCount} @@`,
      ...Array.from({ length: tagCount }, (_, k) => `+@[wikidata Q${k + 1}]`),
    ].join("\n");
    // Markers anyone may write: one comment names many tags no longer in the diff,
    // and a crossref comment names a tag that is in it, past MAX_TAGS.
    const markers = Array.from({ length: MAX_REMOVED_TAGS + 5 }, (_, k) => `<!-- crossref-bot:Q${k + 9000} -->`).join(" ");
    const calls = gitHubStandIn({
      diff,
      reviewComments: () => ({ items: [reviewComment(1, markers), reviewComment(2, `<!-- crossref-bot:Q${tagCount} -->`)] }),
    });
    const res = await get(h.env, PR_PATH, { ip: TEST_IP });
    expect(res.status).toBe(200);
    const body = (await res.json()) as { truncated: boolean; decls: Array<{ qid: string }>; removed: Array<{ qid: string }> };
    expect(body.decls.map((d) => d.qid)).toEqual(Array.from({ length: MAX_TAGS }, (_, k) => `Q${k + 1}`));
    expect(body.removed.map((d) => d.qid)).toEqual(Array.from({ length: MAX_REMOVED_TAGS }, (_, k) => `Q${k + 9000}`));
    expect(body.truncated).toBe(true);
    const looked = calls
      .filter((c) => c.url.startsWith("https://www.wikidata.org/"))
      .flatMap((c) => (new URL(c.url).searchParams.get("ids") ?? "").split("|"));
    expect(new Set(looked)).toEqual(new Set([...body.decls, ...body.removed].map((d) => d.qid)));
  });

  it("makes at most MAX_GITHUB_CALLS calls a load, the server token's included, however the PR is built", async () => {
    expect(MAX_GITHUB_CALLS).toBe(
      2 + 2 * MAX_LIST_PAGES + MAX_REACTION_LISTS * MAX_REACTION_PAGES + MAX_MARKDOWN_CALLS + MAX_FILE_FETCHES,
    );
    const h = reviewHarness();
    reviewLimiter(h.env, true);
    // Every dimension past its cap: more files with tags, full pages of comments
    // (renderable notes and reacted crossref comments) that always have a next
    // page, reactions and issue comments that always have a next page.
    const files = MAX_FILE_FETCHES + 10;
    const diff = Array.from({ length: files }, (_, k) => [
      `--- a/Mathlib/F${k}.lean`,
      `+++ b/Mathlib/F${k}.lean`,
      "@@ -1,0 +1,1 @@",
      `+@[wikidata Q${k + 1}]`,
    ])
      .flat()
      .join("\n");
    const pageOf = (p: number) =>
      Array.from({ length: 100 }, (_, i) =>
        i < 10
          ? { ...reviewComment(p * 1000 + i, `<!-- crossref-bot:Q${p * 1000 + i} -->`), reactions: { "+1": 1 } }
          : reviewComment(p * 1000 + i),
      );
    const next = (path: string, page: number) => `https://api.github.com/repos/leanprover-community/mathlib4/${path}?per_page=100&page=${page + 1}`;
    const calls = gitHubStandIn({
      diff,
      reviewComments: (page) => ({ items: pageOf(page), next: next("pulls/42/comments", page) }),
      issueComments: (page) => ({ items: [], next: next("issues/42/comments", page) }),
      reactions: (id, page) => ({
        items: [{ content: "+1", user: { login: "maintainer" }, created_at: "2026-11-02T00:00:00Z" }],
        next: next(`pulls/comments/${id}/reactions`, page),
      }),
    });
    const res = await get(h.env, "/api/review/leanprover-community/mathlib4/42", { ip: TEST_IP });
    expect(res.status).toBe(200);
    expect(((await res.json()) as { truncated: boolean }).truncated).toBe(true);
    const made = gitHubCalls(calls);
    const kind = (url: string) =>
      url.endsWith("/markdown") ? "markdown"
        : url.includes("/reactions") ? "reactions"
          : url.includes("/contents/") ? "contents"
            : url.includes("/pulls/42/comments") ? "review comments"
              : url.includes("/issues/42/comments") ? "issue comments"
                : "pull request";
    const counts: Record<string, number> = {};
    for (const c of made) counts[kind(c.url)] = (counts[kind(c.url)] ?? 0) + 1;
    expect(counts).toEqual({
      "pull request": 2,
      "review comments": MAX_LIST_PAGES,
      "issue comments": MAX_LIST_PAGES,
      reactions: MAX_REACTION_LISTS * MAX_REACTION_PAGES,
      markdown: MAX_MARKDOWN_CALLS,
      contents: MAX_FILE_FETCHES,
    });
    expect(made).toHaveLength(MAX_GITHUB_CALLS);
    expect(new Set(made.map((c) => c.auth))).toEqual(new Set([`Bearer ${SERVER_PAT}`]));
  });

  it("stops every call once a load's MAX_GITHUB_CALLS are spent, and says the load was cut short", async () => {
    const calls = gitHubStandIn({
      reviewComments: (page) => ({
        items: [reviewComment(page)],
        next: `https://api.github.com/repos/octo/widgets/pulls/1/comments?per_page=100&page=${page + 1}`,
      }),
    });
    const load = gitHubLoad("t");
    expect(load).toEqual({ token: "t", left: MAX_GITHUB_CALLS, cut: false });
    load.left = 2;
    const url = "https://api.github.com/repos/octo/widgets/pulls/1/comments";
    expect(await ghPaginate(load, url)).toEqual({ items: [reviewComment(1), reviewComment(2)], complete: false });
    expect(await ghPaginate(load, url)).toEqual({ items: [], complete: false });
    expect(calls).toHaveLength(2);
    expect(load).toMatchObject({ left: 0, cut: true });
  });

  it("shares the payload and markdown caches between a repository's letter cases", async () => {
    const h = reviewHarness();
    const keys = reviewLimiter(h.env, true);
    const calls = gitHubStandIn({ reviewComments: () => ({ items: [reviewComment(1)] }) });
    expect((await get(h.env, "/api/review/leanprover-community/mathlib4/42", { ip: TEST_IP })).status).toBe(200);
    const made = calls.length;
    // The same pull request in other letter cases: the payload cache answers.
    for (const path of ["/api/review/LEANPROVER-community/mathlib4/42", "/api/review/leanprover-community/MathLib4/42"]) {
      expect((await get(h.env, path, { ip: TEST_IP })).status, path).toBe(200);
    }
    expect(calls).toHaveLength(made);
    expect(keys).toEqual([`review:${TEST_IP}`]);
    // Once that entry is gone, a load in other cases still finds the rendered body.
    h.renderCache.store.delete("reviewpayload:leanprover-community/mathlib4:42");
    expect((await get(h.env, "/api/review/LeanProver-Community/Mathlib4/42", { ip: TEST_IP })).status).toBe(200);
    expect(calls.slice(made).filter((c) => c.url.endsWith("/markdown"))).toEqual([]);
  });
});

describe("GET /api/review: a quoted path, end to end", () => {
  it("serves the real path, reads it from the contents API encoded, and the page links it inside its attributes", async () => {
    const h = reviewHarness();
    reviewLimiter(h.env, true);
    const diff = [
      'diff --git "a/Mathlib/Tactic/\\"B\\303\\244r\\" Quote.lean" "b/Mathlib/Tactic/\\"B\\303\\244r\\" Quote.lean"',
      '--- "a/Mathlib/Tactic/\\"B\\303\\244r\\" Quote.lean"\t',
      QUOTED_HEADER,
      "@@ -40,2 +40,3 @@",
      " /-- doc -/",
      "+@[wikidata Q167]",
      " def pi : ℝ := 3",
    ].join("\n");
    const calls = gitHubStandIn({ diff });
    const res = await get(h.env, "/api/review/leanprover-community/mathlib4/42", { ip: TEST_IP });
    expect(res.status).toBe(200);
    const body = (await res.json()) as { repo: string; decls: Array<{ file: string; line: number; decl: string | null }> };
    expect(body.decls.map((d) => [d.file, d.line])).toEqual([[QUOTED_PATH, 41]]);
    expect(calls.map((c) => c.url)).toContain(
      `https://api.github.com/repos/leanprover-community/mathlib4/contents/Mathlib/Tactic/%22B%C3%A4r%22%20Quote.lean?ref=${SHA}`,
    );
    const [d] = body.decls;
    const links = anchors(client.locLinksHtml(body.repo, d.file, d.line, d.decl));
    expect(links.map((l) => l.attrs.href)).toEqual([
      "https://leanprover-community.github.io/mathlib4_docs/Mathlib/Tactic/%22B%C3%A4r%22%20Quote.html",
      "https://github.com/leanprover-community/mathlib4/blob/master/Mathlib/Tactic/%22B%C3%A4r%22%20Quote.lean#L41",
    ]);
    expect(links[0].text).toBe(`${QUOTED_PATH}:41`);
  });

  it("reads a file's lines that look like headers as its content: one file, one contents call", async () => {
    const h = reviewHarness();
    reviewLimiter(h.env, true);
    // Mathlib/Foo.lean adds 40 pairs of lines "++ b/Mathlib/FakeK.lean" (or a path
    // out of the tree) and "@[wikidata QK]": 40 tags, all in Mathlib/Foo.lean.
    const forged = Array.from({ length: 40 }, (_, k) => [
      k % 2 ? `+++ b/Mathlib/Fake${k}.lean` : `+++ b/../../../user${k}`,
      `+@[wikidata Q${k + 1}]`,
    ]).flat();
    const diff = [
      "diff --git a/Mathlib/Foo.lean b/Mathlib/Foo.lean",
      "--- a/Mathlib/Foo.lean",
      "+++ b/Mathlib/Foo.lean",
      `@@ -1,1 +1,${forged.length + 1} @@`,
      " x",
      ...forged,
    ].join("\n");
    const calls = gitHubStandIn({ diff });
    const res = await get(h.env, "/api/review/leanprover-community/mathlib4/42", { ip: TEST_IP });
    expect(res.status).toBe(200);
    const decls = ((await res.json()) as { decls: Array<{ qid: string; file: string; line: number }> }).decls;
    expect(decls).toHaveLength(40);
    expect(new Set(decls.map((d) => d.file))).toEqual(new Set(["Mathlib/Foo.lean"]));
    expect(decls.slice(0, 2).map((d) => d.line)).toEqual([3, 5]);
    expect(calls.filter((c) => c.url.includes("/contents/")).map((c) => c.url)).toEqual([
      `https://api.github.com/repos/leanprover-community/mathlib4/contents/Mathlib/Foo.lean?ref=${SHA}`,
    ]);
    expect(gitHubCalls(calls).filter((c) => !c.url.startsWith("https://api.github.com/repos/leanprover-community/mathlib4/"))).toEqual([]);
  });
});

// ---- the posting PAT's owner ---------------------------------------------------

const POSTING_PAT = "ghp_posting_test";
const REVIEWER_TOKEN = "ghu_reviewer_test";

// A browser connected for posting as `login`: the review App's token in KV, as
// /review/auth/callback leaves it without REVIEW_TOKEN_KEY.
function connectedReviewer(h: Harness, login: string): string {
  h.env.REVIEW_GITHUB_CLIENT_ID = "Iv1.test";
  h.env.REVIEW_GITHUB_CLIENT_SECRET = "secret";
  h.env.REVIEW_POSTING_PAT = POSTING_PAT;
  h.renderCache.store.set("reviewtok:session-1", JSON.stringify({ token: REVIEWER_TOKEN, login }));
  return "wl_review_gh=session-1";
}

const patCalls = (calls: Call[], pat = POSTING_PAT) => calls.filter((c) => c.auth === `Bearer ${pat}`);

async function connectedState(h: Harness, cookie: string, owner = "x"): Promise<Record<string, unknown>> {
  const res = await app.request(`/api/review/connected?owner=${owner}`, { headers: { Cookie: cookie } }, h.env);
  expect(res.status).toBe(200);
  return (await res.json()) as Record<string, unknown>;
}

describe("the posting PAT's owner", () => {
  it("is asked of GitHub once, not on every /api/review/connected anyone connected sends", async () => {
    const h = setup();
    const cookie = connectedReviewer(h, "stranger");
    const calls = gitHubStandIn({ users: { [POSTING_PAT]: "Deicyde" } });
    for (let i = 0; i < 25; i++) {
      expect(await connectedState(h, cookie)).toMatchObject({ connected: true, login: "stranger", canPost: false });
    }
    expect(patCalls(calls).map((c) => c.url)).toEqual(["https://api.github.com/user"]);
  });

  it("still lets the token's owner post through it", async () => {
    const h = setup();
    const cookie = connectedReviewer(h, "Deicyde");
    const calls = gitHubStandIn({ users: { [POSTING_PAT]: "Deicyde" } });
    for (let i = 0; i < 3; i++) {
      expect(await connectedState(h, cookie, "leanprover-community")).toMatchObject({ canPost: true, postVia: "pat" });
    }
    expect(patCalls(calls)).toHaveLength(1);
  });

  it("is never read from a cached value the token did not sign, and a rotated token's is looked up afresh", async () => {
    const h = setup();
    const cookie = connectedReviewer(h, "mallory");
    // A KV writer names the connected reviewer as the token's owner.
    h.renderCache.store.set("reviewpat:login:v1", "mallory.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA");
    const calls = gitHubStandIn({ users: { [POSTING_PAT]: "Deicyde", ghp_rotated: "Deicyde" } });
    expect(await connectedState(h, cookie)).toMatchObject({ canPost: false, postVia: "none" });
    expect(patCalls(calls)).toHaveLength(1);
    expect(h.renderCache.store.get("reviewpat:login:v1")).toMatch(/^Deicyde\.[A-Za-z0-9_-]{43}$/);
    expect(await connectedState(h, cookie)).toMatchObject({ canPost: false });
    expect(patCalls(calls)).toHaveLength(1);
    h.env.REVIEW_POSTING_PAT = "ghp_rotated";
    expect(await connectedState(h, cookie)).toMatchObject({ canPost: false });
    expect(patCalls(calls, "ghp_rotated")).toHaveLength(1);
  });

  it("is remembered for six hours once found, and a failed lookup for five minutes", async () => {
    const h = setup();
    const cookie = connectedReviewer(h, "stranger");
    const ttls: unknown[] = [];
    const put = h.renderCache.put;
    h.renderCache.put = async (key, value, opts) => {
      if (key === "reviewpat:login:v1") ttls.push((opts as { expirationTtl?: number } | undefined)?.expirationTtl);
      return put(key, value, opts);
    };
    const users: Record<string, string | null> = { [POSTING_PAT]: null };
    const calls = gitHubStandIn({ users });
    for (let i = 0; i < 3; i++) await connectedState(h, cookie);
    expect(patCalls(calls)).toHaveLength(1);
    users[POSTING_PAT] = "Deicyde";
    h.renderCache.store.delete("reviewpat:login:v1"); // the five minutes are up
    for (let i = 0; i < 3; i++) await connectedState(h, cookie);
    expect(patCalls(calls)).toHaveLength(2);
    expect(ttls).toEqual([5 * 60, 6 * 60 * 60]);
  });

  it("is not looked up by a POST that posts nothing, and its owner's review is posted through it", async () => {
    const h = setup();
    const cookie = connectedReviewer(h, "Deicyde");
    const calls = gitHubStandIn({ users: { [POSTING_PAT]: "Deicyde", [REVIEWER_TOKEN]: "Deicyde" } });
    const postReview = (decisions: unknown) =>
      app.request(
        "/api/review/leanprover-community/mathlib4/42",
        { method: "POST", headers: { Cookie: cookie, "Content-Type": "application/json" }, body: JSON.stringify({ decisions }) },
        h.env,
      );
    for (const decisions of [{}, { Q167: { status: "", notes: "" } }, { Q999: { status: "approve" } }]) {
      const res = await postReview(decisions);
      expect(res.status).toBe(200);
      expect(await res.json()).toMatchObject({ ok: true, posted: 0 });
    }
    expect(patCalls(calls)).toEqual([]);
    const res = await postReview({ Q167: { status: "approve", notes: "" } });
    expect(await res.json()).toMatchObject({ ok: true, posted: 1 });
    expect(calls.filter((c) => c.method === "POST").map((c) => [new URL(c.url).pathname, c.auth])).toEqual([
      ["/repos/leanprover-community/mathlib4/pulls/42/comments", `Bearer ${POSTING_PAT}`],
      ["/repos/leanprover-community/mathlib4/issues/42/comments", `Bearer ${POSTING_PAT}`],
    ]);
    expect(patCalls(calls).filter((c) => c.method === "GET").map((c) => c.url)).toEqual(["https://api.github.com/user"]);
  });

  it("posts anyone else's review with their own token", async () => {
    const h = setup();
    const cookie = connectedReviewer(h, "stranger");
    const calls = gitHubStandIn({ users: { [POSTING_PAT]: "Deicyde", [REVIEWER_TOKEN]: "stranger" } });
    const res = await app.request(
      "/api/review/leanprover-community/mathlib4/42",
      {
        method: "POST",
        headers: { Cookie: cookie, "Content-Type": "application/json" },
        body: JSON.stringify({ decisions: { Q167: { status: "reject", notes: "too narrow" } } }),
      },
      h.env,
    );
    expect(await res.json()).toMatchObject({ ok: true, posted: 1 });
    expect(new Set(calls.filter((c) => c.method === "POST").map((c) => c.auth))).toEqual(new Set([`Bearer ${REVIEWER_TOKEN}`]));
  });
});
