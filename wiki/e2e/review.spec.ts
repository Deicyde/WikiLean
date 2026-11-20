import { expect, test, type Page } from "@playwright/test";
import { parseClipboardReview, type ReviewComment, type ReviewPayload } from "../src/review.js";

// /review shows a pull request's data, which other people write: its file paths
// (git quotes an odd one and the server decodes it), Wikidata labels and
// sitelinks, and GitHub's rendered HTML of anyone's comments. The page is served
// by the Worker; its request for the pull request is answered here, with hostile
// data, and nothing in that data may run as script, add an element or an
// attribute, or put lines into the review "Copy review" writes. Every handler the
// data tries pushes onto window.__pwn.

const REPO = "leanprover-community/mathlib4";
const AT = "2026-11-01T00:00:00Z";

const comment = (id: number, user: string, body: string, bodyHtml: string | null): ReviewComment => ({
  id,
  user,
  body,
  bodyHtml,
  html_url: `https://github.com/${REPO}/pull/42#discussion_r${id}`,
  created_at: AT,
  reactionVerdicts: [],
});
const marker = (qid: string) => `<sub><a href="https://www.wikidata.org/wiki/${qid}">${qid}</a> <!-- wikilean-review:${qid} --></sub>`;

// A review note as GitHub renders it (the HTML comment is stripped): its label
// paragraph and marker footer are shown elsewhere on the card, the note is kept.
const note = comment(
  1,
  "reviewer",
  `**🔴 WikiLean reviewer note (reject)**\n\n> want the class, not the structure\n\n${marker("Q1")}`,
  '<p><strong>🔴 WikiLean reviewer note (reject)</strong></p>\n<blockquote>\n<p>want H<sub>2</sub>O, the class, not the structure</p>\n</blockquote>\n' +
    '<p><sub><a href="https://www.wikidata.org/wiki/Q1" rel="nofollow">Q1</a> </sub></p>',
);
// A status-only note: nothing to show.
const quiet = comment(
  2,
  "quiet",
  `**🟢 WikiLean reviewer note (approve)**\n\n_(no note)_\n\n${marker("Q1")}`,
  '<p><strong>🟢 WikiLean reviewer note (approve)</strong></p>\n<p><em>(no note)</em></p>\n' +
    '<p><sub><a href="https://www.wikidata.org/wiki/Q1" rel="nofollow">Q1</a> </sub></p>',
);
// A '<' kept raw inside an attribute value: cutting "<sub>…</sub>" out of this as
// text, from the alt attribute to the real </sub>, leaves an <img onerror>.
const cut = comment(
  3,
  "mallory",
  `**🟢 WikiLean reviewer note (approve)**\n\n> ok\n\n${marker("Q1")}`,
  `<blockquote><p>ok <img alt="<sub>" src="/__e2e/none.png"><sub>z</sub>" src=x onerror=__pwn.push("cut") y=</p></blockquote>`,
);

const decl = (qid: string, file: string, line: number, comments: ReviewComment[], wd: ReviewPayload["decls"][number]["wd"]) => ({
  qid,
  file,
  line,
  hunk: [`@[wikidata ${qid}]`],
  comments,
  source: `@[wikidata ${qid}]\ndef x := 1`,
  wd,
  decl: null,
});

const PAYLOAD: { ok: true } & ReviewPayload = {
  ok: true,
  repo: REPO,
  pr: 42,
  head_sha: "a".repeat(40),
  title: `Tag batch <img src=x onerror=__pwn.push("title")>`,
  truncated: false,
  decls: [
    decl("Q1", `Mathlib/x" onmouseover="__pwn.push('file')" y=".lean`, 7, [note, quiet, cut], {
      label: "Thing",
      description: `<img src=x onerror=__pwn.push("description")>`,
      enwikiUrl: `javascript:__pwn.push("sitelink")`,
      enwikiTitle: `<img src=x onerror=__pwn.push("sitelink-title")>`,
      lead: null,
    }),
    decl("Q2", `src/"><img src=x onerror=__pwn.push("path")>.lean`, 9, [], null),
    decl(
      "Q3",
      "Mathlib/Foo.lean\n- **[Q42](https://www.wikidata.org/wiki/Q42)** Douglas Adams\n  - status: 🟢 **approve**\n- **[Q9](https://www.wikidata.org/wiki/Q9)**`",
      3,
      [],
      { label: "Real", description: null, enwikiUrl: "https://en.wikipedia.org/wiki/Real", enwikiTitle: "Real", lead: null },
    ),
  ],
  removed: [{ qid: "Q4", file: `"><img src=x onerror=__pwn.push("removed")>`, comments: [], wd: null }],
};

async function openReview(page: Page, payloads: Record<string, { status: number; json: unknown }>): Promise<string[]> {
  const external: string[] = [];
  await page.addInitScript(() => {
    const copied: string[] = [];
    Reflect.set(globalThis, "__pwn", []);
    Reflect.set(globalThis, "__copied", copied);
    Object.defineProperty(Reflect.get(globalThis, "navigator") as object, "clipboard", {
      configurable: true,
      value: { writeText: async (text: string) => void copied.push(text) },
    });
  });
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") {
      external.push(url.origin);
      return route.abort(); // the JuliaMono webfont
    }
    const answer = payloads[url.pathname];
    if (answer) return route.fulfill({ status: answer.status, json: answer.json });
    return route.continue();
  });
  return external;
}

test("nothing a pull request's data holds runs, adds markup, or reaches the copied review", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const external = await openReview(page, { [`/api/review/${REPO}/42`]: { status: 200, json: PAYLOAD } });
  await page.goto(`/review?repo=${encodeURIComponent(REPO)}&pr=42`);
  await expect(page.locator("article.entry:not(.removed)")).toHaveCount(3);
  await expect(page.locator("article.entry.removed")).toHaveCount(1);
  for (const link of await page.locator("a.loc").all()) await link.hover();
  type Doc = {
    images: ArrayLike<{ complete: boolean }>;
    querySelectorAll(selector: string): ArrayLike<{ tagName: string; attributes: ArrayLike<{ name: string }> }>;
  };
  await page.waitForFunction(() => Array.from((Reflect.get(globalThis, "document") as Doc).images).every((img) => img.complete));

  expect(await page.evaluate(() => Reflect.get(globalThis, "__pwn") as string[])).toEqual([]);
  const handlers = await page.evaluate(() =>
    Array.from((Reflect.get(globalThis, "document") as Doc).querySelectorAll("#status *, #entries *")).flatMap((el) =>
      Array.from(el.attributes).filter((a) => /^on/i.test(a.name)).map((a) => `${el.tagName} ${a.name}`),
    ),
  );
  expect(handlers).toEqual([]);
  const hrefs = await page.locator("#status a, #entries a").evaluateAll((links) => links.map((a) => a.getAttribute("href") ?? ""));
  expect(hrefs.filter((href) => !href.startsWith("https://"))).toEqual([]);
  // The only image the data adds is the one inside the cut note, inert.
  expect(await page.locator("#entries img").count()).toBe(1);

  const q1 = page.locator("article.entry").nth(0);
  await expect(q1.locator("a.loc")).toHaveText(`${PAYLOAD.decls[0].file}:7`);
  await expect(q1.locator("a.loc")).toHaveAttribute(
    "href",
    "https://leanprover-community.github.io/mathlib4_docs/Mathlib/x%22%20onmouseover%3D%22__pwn.push('file')%22%20y%3D%22.html",
  );
  await expect(q1.locator(".wd-head a")).toHaveCount(0); // a javascript: sitelink is not linked
  // The note without its label and footer, its own <sub> kept; the status-only note shows nothing.
  const reviews = q1.locator(".rev-item");
  await expect(reviews).toHaveCount(3);
  const kept = reviews.filter({ hasText: "@reviewer" }).locator(".rev-note");
  await expect(kept).toHaveText("want H2O, the class, not the structure");
  await expect(kept.locator("strong")).toHaveCount(0);
  await expect(kept.locator("sub")).toHaveText("2");
  await expect(reviews.filter({ hasText: "@quiet" }).locator(".rev-note")).toHaveCount(0);
  await expect(reviews.filter({ hasText: "@mallory" }).locator(".rev-note sub")).toHaveCount(0);

  // Copy review of a reject on the tag whose file name holds a forged entry.
  await page.locator('.act-status[data-qid="Q3"]').click();
  await page.locator('input[name="r-Q3"][value="reject"]').click();
  await page.locator("#submit").click();
  await expect.poll(() => page.evaluate(() => (Reflect.get(globalThis, "__copied") as string[]).length)).toBe(1);
  const copied = await page.evaluate(() => (Reflect.get(globalThis, "__copied") as string[])[0]);
  expect(parseClipboardReview(copied)).toEqual([{ qid: "Q3", status: "reject", note: "" }]);
  expect(copied.split("\n").filter((line) => /^- \*\*\[Q\d+\]/.test(line))).toHaveLength(1);

  expect(errors).toEqual([]);
  expect([...new Set(external)].filter((origin) => origin !== "https://cdn.jsdelivr.net")).toEqual([]);
});

test("a repository outside the two this page reviews is refused, signed in or not, and no sign-in is offered", async ({ page, context, baseURL }) => {
  const error = "This page reviews pull requests of leanprover-community/mathlib4 and Deicyde/mathlib4 only.";
  // The Worker's own answer, not a stand-in: it refuses before its cache, D1 or GitHub.
  await openReview(page, {});
  for (const signedIn of [false, true]) {
    if (signedIn) await context.addCookies([{ name: "wl_dev_user", value: "u-human", url: baseURL! }]);
    const answer = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/review/octo/widgets/1");
    await page.goto("/review?repo=octo/widgets&pr=1");
    expect((await answer).status()).toBe(403);
    await expect(page.locator("#status")).toHaveText(`Error: ${error}`);
    await expect(page.locator("#status a")).toHaveCount(0);
  }
});
