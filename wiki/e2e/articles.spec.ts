import AxeBuilder from "@axe-core/playwright";
import { inflateSync } from "node:zlib";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { CSP_REPORT_ONLY, SECURITY_HEADERS, articlesCsp } from "../src/security.js";

// The formalization reader's pages over the golden fixture store
// (scripts/articles/fixtures/store, bound in e2e/server.ts).
const WIDGET = "/articles/1001/Widget_lemma";
// Its two theorems show decision D1: a conjunction covered by two parts, and an equivalence.
const GADGET = "/articles/1003/Gadget_(mathematics)";

function collectPageErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(`console: ${message.text()}`);
  });
  page.on("response", (response) => {
    if (response.status() >= 400) errors.push(`response ${response.status()}: ${response.url()}`);
  });
  return errors;
}

// The pipeline's figures live in one closed "About this page" fold (the reader-polish
// pass, 2026-11-11): a test that reads one opens it first, as a reader would.
async function openAbout(page: Page, name = "About this page"): Promise<void> {
  const fold = page.locator("#articles-about");
  await fold.getByText(name, { exact: true }).click();
  await expect(fold).toHaveAttribute("open", "");
  // An article's fold says four things and keeps the rest one fold further in (2026-12-10).
  const more = fold.locator("#articles-about-more");
  if (await more.count()) {
    await more.locator("> summary").click();
    await expect(more).toHaveAttribute("open", "");
  }
}

// A passage's one "Confirm or report…" control (2026-12-09), opened, and the row in it of the
// declaration whose name holds `declaration`: the row holds that card's Confirm and Report.
async function controlsRow(passage: Locator, declaration: string): Promise<Locator> {
  const fold = passage.locator("details.articles-act");
  if ((await fold.getAttribute("open")) === null) await fold.locator("> summary").click();
  return fold.locator(".articles-act-row", { hasText: declaration });
}

// One attribute of every element a locator matches, in document order.
// The reader's stepper (#atlr-pos): what the strip shows, which leaves out the text kept for
// screen readers (.articles-sr), and what the accessibility tree reads out of the live region.
async function expectStepper(page: Page, shown: string, heard = shown): Promise<void> {
  const pos = page.locator("#atlr-pos");
  await expect.poll(() => pos.evaluate((node) => {
    const copy = (node as unknown as { cloneNode(deep: boolean): { querySelectorAll(s: string): Array<{ remove(): void }>; textContent: string } }).cloneNode(true);
    copy.querySelectorAll(".articles-sr").forEach((n) => n.remove());
    return copy.textContent;
  })).toBe(shown);
  await expect(pos).toMatchAriaSnapshot(`- text: ${heard}`);
}

async function attributes(locator: Locator, name: string): Promise<Array<string | null>> {
  const count = await locator.count();
  const values: Array<string | null> = [];
  for (let i = 0; i < count; i++) values.push(await locator.nth(i).getAttribute(name));
  return values;
}

// A screenshot's pixels: an 8-bit, non-interlaced RGB or RGBA PNG, as Chromium writes them,
// decoded with zlib so a test can read the paint itself (the math highlight, below).
function decodePng(png: Buffer): { width: number; height: number; pixel(x: number, y: number): number[] } {
  let at = 8;
  const idat: Buffer[] = [];
  let width = 0, height = 0, channels = 0;
  while (at < png.length) {
    const length = png.readUInt32BE(at);
    const type = png.toString("latin1", at + 4, at + 8);
    const data = png.subarray(at + 8, at + 8 + length);
    if (type === "IHDR") {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
      if (data[8] !== 8 || data[12] !== 0 || (data[9] !== 2 && data[9] !== 6)) throw new Error("unsupported PNG");
      channels = data[9] === 6 ? 4 : 3;
    } else if (type === "IDAT") {
      idat.push(data);
    }
    at += 12 + length;
  }
  const raw = inflateSync(Buffer.concat(idat));
  const stride = width * channels;
  const out = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)];
    for (let x = 0; x < stride; x++) {
      const v = raw[y * (stride + 1) + 1 + x];
      const a = x >= channels ? out[y * stride + x - channels] : 0;
      const b = y > 0 ? out[(y - 1) * stride + x] : 0;
      const c = x >= channels && y > 0 ? out[(y - 1) * stride + x - channels] : 0;
      const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
      const predictor = [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][filter];
      out[y * stride + x] = (v + predictor) & 0xff;
    }
  }
  return { width, height, pixel: (x, y) => Array.from(out.subarray(y * stride + x * channels, y * stride + x * channels + 3)) };
}

async function expectNoSeriousViolations(page: Page): Promise<void> {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious).toEqual([]);
}

test.beforeEach(async ({ page }) => {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") {
      throw new Error(`browser test attempted an external request: ${url.href}`);
    }
    await route.continue();
  });
});

for (const scheme of ["light", "dark"] as const) {
  test(`the coverage page and dashboard pass axe in ${scheme} mode`, async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto(WIDGET);
    await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Widget lemma");
    await expectNoSeriousViolations(page);
    await page.goto(GADGET);
    await expect(page.locator(".articles-coverage")).toHaveCount(1);
    await expectNoSeriousViolations(page);
    await page.goto("/articles");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Articles");
    await expectNoSeriousViolations(page);
    expect(errors).toEqual([]);
  });

  // Phone width: the tables scroll sideways inside focusable regions, the page
  // itself never does, and each table row keeps its label in view.
  test(`at 375px the reader's pages pass axe and do not scroll sideways in ${scheme} mode`, async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.setViewportSize({ width: 375, height: 812 });
    await page.emulateMedia({ colorScheme: scheme });
    for (const path of [WIDGET, GADGET, "/articles", "/articles/universe/0e6efcaae05b9aee11c90b919b55052636ee2932901127ea571268dc3a8d6a25"]) {
      await page.goto(path);
      await expectNoSeriousViolations(page);
      const overflow = await page.locator("html").evaluate((root) => root.scrollWidth - root.clientWidth);
      expect(overflow, path).toBeLessThanOrEqual(0);
    }
    await page.goto("/articles");
    const wrap = page.getByRole("region", { name: "Table: Articles" });
    await wrap.focus();
    await expect(wrap).toBeFocused();
    await wrap.evaluate((node) => { node.scrollLeft = node.scrollWidth; });
    const label = wrap.locator("tbody th").first();
    const box = await label.boundingBox();
    const frame = await wrap.boundingBox();
    expect(box && frame && box.x >= frame.x - 1).toBe(true);
    expect(errors).toEqual([]);
  });
}

test("a survived coverage claim names its parts under 'Formalized by 2 parts together'", async ({ page }) => {
  await page.goto(`${GADGET}#p-a41f6c2e`);
  const passage = page.locator("#p-a41f6c2e");
  await expect(passage.locator(".articles-p-st")).toContainText("Formalized");
  // The claim is the status sentence, which is in More detail (2026-12-09).
  const claim = passage.locator(".articles-coverage");
  await expect(claim).toBeHidden();
  await passage.getByText("More detail", { exact: true }).click();
  await expect(claim.locator(".articles-why")).toHaveText("Formalized by 2 parts together:");
  await expect(claim.getByRole("listitem")).toHaveCount(2);
  await expect(claim.getByRole("listitem").first()).toContainText("Gadget.connected");
  await expect(claim.getByRole("listitem").first()).toBeVisible();
});

test("passage headings name the subject or the selected words, with kind and status in the metadata", async ({ page }) => {
  await page.goto(WIDGET);
  await expect(page.locator("#p-91aa02de .articles-p-meta")).toHaveText("∅Not formalized · Definition · Definitions · main statement");
  await expect(page.locator("#p-3fa91c07 .articles-p-meta")).toHaveText("✓Formalized · Theorem · Statement · subject of the article");
  await expect(page.locator("#p-91aa02de h3")).toHaveText("A widget is balanced if every gadget has equal weight");
  await expect(page.locator("#p-3fa91c07 h3")).toHaveText("Widget lemma");
  await expect(page.locator("#p-91aa02de h3")).toHaveAccessibleName("A widget is balanced if every gadget has equal weight Not formalized · Definition · § Definitions · main statement");
  await expect(page.locator("#p-3fa91c07 h3")).toHaveAccessibleName("Widget lemma Formalized · Theorem · § Statement · subject of the article");
  await expect(page.locator("#p-91aa02de")).toMatchAriaSnapshot(`
    - heading "A widget is balanced if every gadget has equal weight Not formalized · Definition · § Definitions · main statement" [level=3]
  `);
  await expect(page.getByRole("heading", { level: 3, name: /^Theorem / })).toHaveCount(0);
  // The status is in words; its colour is the bar's, never alone.
  await expect(page.locator("#p-91aa02de .articles-p-head")).toHaveCSS("border-left-style", "double");
  await expect(page.locator("#p-3fa91c07 .articles-p-head")).toHaveCSS("border-left-style", "solid");
  await page.goto(GADGET);
  await expect(page.locator("#p-7d2c9e10 .articles-p-meta")).toHaveText("✓Formalized · Definition · subject of the article");
});

// The export quotes at most a passage's first 12 words; a capped head ends in
// an ellipsis outside the highlighted quotation, and the quote stays verbatim.
test("a capped quote ends in an ellipsis outside the quotation; a whole one does not", async ({ page }) => {
  await page.goto(WIDGET);
  const quote = page.locator("#p-5b0e44a1 blockquote");
  await expect(quote.locator("mark")).toHaveText("Moreover, the number of spanning gadgets of a widget is at most");
  const cut = quote.locator("[data-quote-cut]");
  await expect(cut).toBeVisible();
  await expect(cut.locator('[aria-hidden="true"]')).toHaveText(" …");
  const mark = await quote.locator("mark").boundingBox();
  const dots = await cut.locator('[aria-hidden="true"]').boundingBox();
  // After the highlight: to its right on its last line, or on a line below it.
  expect(mark && dots && (dots.x >= mark.x + mark.width - 1 || dots.y >= mark.y + mark.height - 1)).toBe(true);
  await openAbout(page);
  await expect(page.locator("#articles-about")).toContainText("Quotes show at most the first 12 words of a passage " +
    "(the record format's quotation cap; a formula's MathML text counts toward it). " +
    "A … after the highlighted quote means the passage continues; “Read it in context on Wikipedia” shows the rest. " +
    "Hover a formula for its TeX.");
  await expect(page.locator("#p-3fa91c07 [data-quote-cut]")).toHaveCount(0);
  // Exactly 12 words, the whole passage: no ellipsis.
  await page.goto(GADGET);
  await expect(page.locator("#p-c93b0d58 blockquote mark")).toHaveText("Moreover, the gadgets on a widget correspond bijectively to all its vertices.");
  await expect(page.locator("[data-quote-cut]")).toHaveCount(0);
  await openAbout(page);
  await expect(page.locator("#articles-about")).not.toContainText("Quotes show at most the first 12 words");
});

// The vertical gap from the bottom of `a` to the top of `b` (negative when `b`
// starts above `a`'s bottom), so a test can say which comes first on the page.
async function gapBelow(page: Page, a: string, b: string): Promise<number> {
  const first = await page.locator(a).first().boundingBox();
  const second = await page.locator(b).first().boundingBox();
  expect(first && second).toBeTruthy();
  return second!.y - (first!.y + first!.height);
}

// The gap after each comma of the central-statements line is the space alone:
// the summary box's ".articles-mini + .articles-mini" margin does not reach it. (The
// e2e files compile without the DOM lib, so getComputedStyle is typed here.)
async function expectPlainCommaGaps(page: Page): Promise<void> {
  const margins = await page.locator("#articles-central .articles-mini").evaluateAll((spans) => {
    const style = Reflect.get(globalThis, "getComputedStyle") as (element: unknown) => { marginLeft: string };
    return spans.map((span) => style(span).marginLeft);
  });
  expect(margins.length).toBeGreaterThan(1);
  expect(margins.every((m) => m === "0px")).toBe(true);
}

test("the article's own statements are counted inside the About fold, under what the page is", async ({ page }) => {
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(WIDGET);
    // Closed, the page opens with the article: the figures are one click away, not above it.
    await expect(page.locator("#articles-central")).toBeHidden();
    await openAbout(page);
    await expect(page.locator("#articles-central")).toHaveText(
      "Central statements: 2 of the 3 passages state the article's subject or a named result or definition; " +
      "the other one is supporting (examples, setup). Of these 2: ✓1 formalized, ∅1 not formalized.");
    // In the fold: what the page is, then the line, then the Subject row.
    expect(await gapBelow(page, '[aria-labelledby="articles-h-subject"]', "#articles-central")).toBeLessThan(0);
    await expectPlainCommaGaps(page);
    await page.goto("/articles");
    await openAbout(page, "About this build");
    await expect(page.locator("#articles-about .articles-bar")).toHaveCount(1);
    await expect(page.locator("#articles-central")).toHaveText(
      "Central statements: 4 of the 6 passages, across 2 articles, state an article's subject or a named result or definition; " +
      "the other 2 are supporting (examples, setup). Of these 4: ✓3 formalized, ∅1 not formalized.");
    expect(await gapBelow(page, ".articles-legend", "#articles-central")).toBeGreaterThanOrEqual(0);
    await expectPlainCommaGaps(page);
  }
});

test("the by-library table leads with the libraries that hold passages and lists the empty ones apart", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/articles");
  await openAbout(page, "About this build");
  const rows = page.getByRole("region", { name: "Table: By library" }).locator("tbody th");
  await expect(rows).toHaveText(["Mathlib", "FormalFrontier · WidgetTheory", "TauCeti", "Batteries"]);
  const more = page.locator("#articles-libs-empty");
  // The table's column notes follow it; the list of empty libraries comes after them.
  const notes = page.locator('section[aria-labelledby="articles-h-libs"] > p.articles-muted');
  await expect(notes).toContainText("A passage counts toward every library that states it.");
  expect(await gapBelow(page, '[aria-label="Table: By library"]', 'section[aria-labelledby="articles-h-libs"] > p.articles-muted')).toBeGreaterThanOrEqual(0);
  // The list keeps the notes' margin rather than touching the table's last row.
  expect(await gapBelow(page, 'section[aria-labelledby="articles-h-libs"] > p.articles-muted', "#articles-libs-empty")).toBeGreaterThan(0);
  await expect(more.locator("summary")).toHaveText("1 more library searched, with no locations in this build");
  await expect(more.getByRole("listitem")).toBeHidden();
  await more.locator("summary").click();
  await expect(more.getByRole("listitem")).toHaveText(["Lean core @1465a20"]);
  await expect(more.getByRole("link", { name: "@1465a20" })).toHaveAttribute("href", /\/tree\/1465a20b72ff3532c8f25b2532812415f8fbb0e1$/);
  await expectNoSeriousViolations(page);
  const overflow = await page.locator("html").evaluate((root) => root.scrollWidth - root.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("a passage permalink is not hidden under the sticky header", async ({ page }) => {
  await page.goto(`${WIDGET}#p-5b0e44a1`);
  const header = await page.locator(".wl-header").boundingBox();
  const head = await page.locator("#p-5b0e44a1 .articles-p-head").boundingBox();
  expect(header && head && head.y >= header.y + header.height).toBe(true);
});

test("the About fold's Subject row links the article's subject passage", async ({ page }) => {
  await page.goto(WIDGET);
  const subject = page.locator(".articles-passage.is-subject");
  await expect(subject).toHaveCount(1);
  await expect(subject.locator(".articles-standing")).toHaveText("subject of the article");
  await openAbout(page);
  await page.getByRole("list", { name: "Subject" }).getByRole("link").click();
  await expect(page).toHaveURL(new RegExp(`${WIDGET}#p-3fa91c07$`));
  const header = await page.locator(".wl-header").boundingBox();
  const head = await page.locator("#p-3fa91c07 .articles-p-head").boundingBox();
  expect(header && head && head.y >= header.y + header.height).toBe(true);
});

test("the legend filters by status, and the fold beside it by library", async ({ page }) => {
  await page.goto(WIDGET);
  // The conjecture has no status, so it is set aside: three passages, and no undecided chip.
  const passages = page.locator(".articles-passage");
  await expect(passages).toHaveCount(3);
  await expect(page.locator('.articles-chip[data-status="unresolved"]')).toHaveCount(0);
  // The legend under the title is the status filter, and it shows no counts of its own:
  // the one line above it carries them.
  const key = page.getByRole("group", { name: "Show passages by status" });
  await expect(key).toBeVisible();
  await expect(key.locator(".articles-n")).toHaveCount(0);
  await expect(page.locator("#articles-counts")).toContainText("3 passages");
  const chip = key.locator('.articles-chip[data-filter="status:statement_only"]');
  await chip.click();
  await expect(chip).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".articles-passage:visible")).toHaveCount(1);
  await expect(page.locator(".articles-filter-text")).toHaveText("Showing 1 of 3 passages: Statement only.");
  // Status and library are two facets, combined: TauCeti's statement-only
  // passage is not in Mathlib.
  await page.getByText("More ways to filter", { exact: true }).click();
  const mathlib = page.locator('.articles-chip[data-filter="library:mathlib"]');
  await mathlib.click();
  await expect(chip).toHaveAttribute("aria-pressed", "true");
  await expect(mathlib).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".articles-passage:visible")).toHaveCount(0);
  await expect(page.locator(".articles-filter-text")).toHaveText("Showing 0 of 3 passages: Statement only, in Mathlib.");
  // Pressing a pressed chip clears only its own facet.
  await chip.click();
  await expect(chip).toHaveAttribute("aria-pressed", "false");
  await expect(page.locator(".articles-passage:visible")).toHaveCount(1);
  await expect(page.locator(".articles-filter-text")).toHaveText("Showing 1 of 3 passages: in Mathlib.");
  await page.getByRole("button", { name: "Show all passages" }).click();
  await expect(page.locator(".articles-passage:visible")).toHaveCount(3);
  await expect(mathlib).toHaveAttribute("aria-pressed", "false");
});

// ---- the article list (the reader-polish pass, 2026-11-11) -----------------------------------

test("each row of the list is a name, a bar and its share, a passage count and how many libraries", async ({ page }) => {
  await page.goto("/articles");
  const row = page.locator("#articles-list tbody tr").filter({ hasText: "Widget lemma" });
  const cells = row.locator("td");
  await expect(cells).toHaveCount(3);
  // The bar is one image whose name says what it is made of — all four counts, since no
  // count words sit beside it — so it is never colour alone; the one figure is the share.
  await expect(cells.nth(0).getByRole("img"))
    .toHaveAccessibleName("3 passages: 1 formalized, 1 statement only, 0 partial, 1 not formalized");
  await expect(cells.nth(0).locator(".articles-pct")).toHaveText("33%");
  await expect(cells.nth(0).locator(".articles-cov-tip")).toBeHidden();
  await expect(cells.nth(1)).toHaveText("3");
  await expect(cells.nth(2)).toHaveText("3 libraries");
  await expect(cells.nth(2).locator("span")).toHaveAttribute("title", "FormalFrontier · WidgetTheory, Mathlib, TauCeti");
  // No spreadsheet: no per-status column, no library chips, no importance column.
  await expect(page.locator("#articles-list td[data-status]")).toHaveCount(0);
  await expect(page.locator("#articles-list .articles-libtag")).toHaveCount(0);
  await expect(page.locator("#articles-list thead th")).toHaveText([/^Article/, /^Formalized/, /^Passages/, /^Libraries/]);
  // Importance is a figure in the fold's own table, not a column of the list.
  await expect(page.locator("#articles-list")).not.toContainText("Importance");
  await expect(page.locator("#articles-about")).toContainText("By WikiProject importance");
});

// A row's counts are not hover-only: a keyboard focus on the row's link shows them in words
// under the bar, and so does a tap on the bar (its cell takes focus, never a Tab stop). The tip
// is aria-hidden, because the bar's accessible name already says the same counts.
test("a row's counts show in words on keyboard focus and on a tap, not only on hover", async ({ page }) => {
  await page.goto("/articles");
  const row = page.locator("#articles-list tbody tr").filter({ hasText: "Widget lemma" });
  const tip = row.locator(".articles-cov-tip");
  await expect(tip).toBeHidden();
  await expect(tip).toHaveAttribute("aria-hidden", "true");
  await row.getByRole("link", { name: "Widget lemma" }).focus();
  await expect(tip).toBeVisible();
  await expect(tip).toHaveText("1 formalized · 1 statement only · 1 not formalized");
  // The tip floats: showing it moves nothing and widens nothing.
  const wrap = page.locator(".articles-table-wrap").filter({ has: page.locator("#articles-list") });
  expect(await wrap.evaluate((node) => (node as unknown as { scrollWidth: number; clientWidth: number }).scrollWidth
    - (node as unknown as { clientWidth: number }).clientWidth)).toBeLessThanOrEqual(0);
  await page.locator("body").click({ position: { x: 2, y: 2 } });
  await page.mouse.move(0, 0);
  await expect(tip).toBeHidden();
  // A tap on the bar's cell focuses it, which shows the tip; the cell is no Tab stop.
  await expect(row.locator("td.articles-cov")).toHaveAttribute("tabindex", "-1");
  await row.locator("td.articles-cov").evaluate((node) => (node as unknown as { focus(): void }).focus());
  await expect(tip).toBeVisible();
});

// The table's box cuts off what stands out of it below: in the last row that a search leaves, too, the counts stand above the bar.
test("the counts at a row's bar are whole in the last row that a search leaves", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/articles");
  const names = await page.locator("#articles-list tbody tr th, #articles-list tbody tr td:first-child").allTextContents();
  for (const name of ["Widget lemma", "Gadget"]) {
    expect(names.join(" ")).toContain(name);
    await page.locator("#articles-q").fill(name);
    const row = page.locator("#articles-list tbody tr:visible");
    await expect(row).toHaveCount(1);
    await expect(row).toContainText(name);
    await row.locator(".articles-cov").hover();
    const tip = (await row.locator(".articles-cov-tip").boundingBox())!, bar = (await row.locator(".articles-bar").boundingBox())!;
    expect(tip.y + tip.height, name).toBeLessThanOrEqual(bar.y + 1);
  }
  // Sorted the other way round, another row is the last one shown, with rows the search has hidden behind it both times.
  await page.route("**/articles", async (route) => {
    const response = await route.fetch(), body = await response.text(), [gadget] = body.match(/<tr data-title="[^"]*gadget[\s\S]*?<\/tr>/)!;
    const named = (name: string) => gadget.replace(/data-title="[^"]*"/, `data-title="${name.toLowerCase()}"`).replace(/(<th scope="row"><a [^>]*>)[^<]*/, `$1${name}`);
    await route.fulfill({ response, body: body.replace(gadget, ["An axle", "Gadget one", "Gadget two"].map(named).join("")) });
  });
  await page.goto("/articles");
  await page.locator("#articles-q").fill("gadget");
  const shown = page.locator("#articles-list tbody tr:visible"), counts = shown.locator(".articles-cov-tip");
  await expect(shown).toHaveCount(2);
  for (const last of ["Gadget two", "Gadget one"]) {
    await expect(shown.nth(1).locator("a").first()).toHaveText(last);
    await expect(counts.nth(1)).toHaveCSS("margin-bottom", "2px");
    await expect(counts.nth(0)).not.toHaveCSS("margin-bottom", "2px");
    await page.locator('#articles-list th[data-sort="title"] .articles-sort').click();
  }
});

// Fix pass 4, defect 3: forced colours (Windows High Contrast) paint every segment Canvas, so
// the bar alone says nothing; there each row's counts are text under the bar, with no hover,
// and a phone's row still fits the screen.
for (const width of [1440, 390]) {
  test(`under forced colours a row's counts are text under its bar at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ forcedColors: "active" });
    await page.goto("/articles");
    expect(await page.evaluate("matchMedia('(forced-colors: active)').matches")).toBe(true);
    const row = page.locator("#articles-list tbody tr").filter({ hasText: "Widget lemma" });
    const tip = row.locator(".articles-cov-tip");
    await page.mouse.move(0, 0);
    await expect(tip).toBeVisible();
    await expect(tip).toHaveText("1 formalized · 1 statement only · 1 not formalized");
    await expect(tip).toHaveCSS("position", "static");
    // Every row's tip is shown, and it sits under the bar inside the row, not over the next one.
    const tips = page.locator("#articles-list tbody .articles-cov-tip");
    expect(await tips.count()).toBeGreaterThan(1);
    for (let i = 0; i < await tips.count(); i++) await expect(tips.nth(i)).toBeVisible();
    const box = await tip.boundingBox();
    const bar = await row.locator(".articles-bar").boundingBox();
    const cell = await row.locator("td.articles-cov").boundingBox();
    expect(box!.y).toBeGreaterThanOrEqual(bar!.y + bar!.height - 1);
    expect(box!.y + box!.height).toBeLessThanOrEqual(cell!.y + cell!.height + 1);
    expect(await page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")).toBeLessThanOrEqual(0);
  });
}

// On a phone (600px or narrower) the list is two columns, the name and the bar: the Passages
// and Libraries figures are one muted line under the name, so a row fits with no sideways
// scroll. At any width exactly one of the two is displayed, so the figures are read once.
test("on a phone a row's figures move under its name, and the list fits with no sideways scroll", async ({ page }) => {
  const shown = (p: Page) => p.locator("#articles-list tbody tr").filter({ hasText: "Widget lemma" });
  const visibleText = (p: Page) => shown(p).evaluate((node) => (node as unknown as { innerText: string }).innerText);
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/articles");
    const row = shown(page);
    const sub = row.locator(".articles-row-sub");
    const cells = row.locator("td.num");
    if (width < 600) {
      await expect(sub).toBeVisible();
      await expect(sub).toHaveText("3 passages · 3 libraries");
      await expect(sub.locator("span")).toHaveAttribute("title", "FormalFrontier · WidgetTheory, Mathlib, TauCeti");
      await expect(cells.first()).toBeHidden();
      await expect(page.locator("#articles-list thead th")).toHaveText([/^Article/, /^Formalized/, /^Passages/, /^Libraries/]);
      await expect(page.locator("#articles-list thead th").nth(2)).toBeHidden();
      // The two heads that remain still sort.
      await expect(page.locator('#articles-list thead th[data-sort="formalized"] button')).toBeVisible();
      const wrap = page.locator(".articles-table-wrap").filter({ has: page.locator("#articles-list") });
      expect(await wrap.evaluate((node) => {
        const el = node as unknown as { scrollWidth: number; clientWidth: number };
        return el.scrollWidth - el.clientWidth;
      })).toBeLessThanOrEqual(0);
      const box = await row.boundingBox();
      expect(box && box.x + box.width <= width).toBe(true);
    } else {
      await expect(sub).toBeHidden();
      await expect(cells.first()).toBeVisible();
    }
    // The figures once, whichever way they are shown.
    expect((await visibleText(page)).match(/3 libraries/g)).toHaveLength(1);
    await expect(row.getByRole("rowheader")).toHaveAccessibleName(width < 600 ? "Widget lemma 3 passages · 3 libraries" : "Widget lemma");
  }
});

test("the list's columns sort, and the server's order stands without the script", async ({ page }) => {
  const titles = () => page.locator("#articles-list tbody th a").allTextContents();
  await page.goto("/articles");
  // Server order: by title. The script marks the column it is sorted by.
  expect(await titles()).toEqual(["Gadget (mathematics)", "Widget lemma"]);
  const article = page.locator('#articles-list th[data-sort="title"]');
  await expect(article).toHaveAttribute("aria-sort", "ascending");
  await article.getByRole("button").click();
  await expect(article).toHaveAttribute("aria-sort", "descending");
  expect(await titles()).toEqual(["Widget lemma", "Gadget (mathematics)"]);
  // A measure sorts from the most: the Gadget article is wholly formalized.
  await page.locator('#articles-list th[data-sort="formalized"]').getByRole("button").click();
  await expect(page.locator('#articles-list th[data-sort="formalized"]')).toHaveAttribute("aria-sort", "descending");
  expect(await titles()).toEqual(["Gadget (mathematics)", "Widget lemma"]);
  // The column not in force still says it is sortable: aria-sort="none" and a muted mark,
  // so the table reads as sortable before anything is clicked (the UX audit, quick win 1).
  await expect(article).toHaveAttribute("aria-sort", "none");
  await expect(article.locator(".articles-sort-mark")).toHaveText("⇅");
  // Without the script the heads are plain words over the server's own order.
  await page.setContent("");
  const res = await page.request.get("/articles");
  const html = await res.text();
  expect(html).toContain('<th scope="col" class="articles-sortable" data-sort="title" data-sort-title="Sort by title">Article</th>');
  expect(html).not.toContain("articles-sort-mark");
  expect(html.indexOf("Gadget (mathematics)")).toBeLessThan(html.indexOf("Widget lemma"));
});

// Every link on these pages takes the theme's accent. The browser's default blue
// (#0000ee) is nearly unreadable on the dark surface and well under 4.5:1.
test("no link falls back to the browser's blue in dark mode", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  for (const path of [WIDGET, `${WIDGET}?view=cards`, "/articles", "/", "/about", "/contribute", "/Widget_lemma",
    "/articles/universe/0e6efcaae05b9aee11c90b919b55052636ee2932901127ea571268dc3a8d6a25"]) {
    await page.goto(path);
    await page.locator("details").evaluateAll((folds) => folds.forEach((fold) => fold.setAttribute("open", "")));
    const defaulted = await page.locator("a").evaluateAll((links) => {
      const style = Reflect.get(globalThis, "getComputedStyle") as (element: unknown) => { color: string };
      return links
        .map((a) => [((a as unknown as { textContent: string }).textContent || "").trim().slice(0, 40), style(a).color])
        .filter(([, colour]) => /^rgb\((?:0, 0, 238|0, 0, 255|85, 26, 139)\)$/.test(String(colour)));
    });
    expect(defaulted, path).toEqual([]);
  }
});

test("a signed-in reader confirms and reports a location", async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto(`/login?returnTo=${encodeURIComponent(WIDGET)}`);
  await expect(page).toHaveURL(new RegExp(`${WIDGET}$`));
  const card = await controlsRow(page.locator("#p-3fa91c07"), "Widget.exists_spanning_gadget");
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card.getByRole("status")).toHaveText("Thanks: you confirmed this link.");
  await expect(card.getByRole("button", { name: "Confirm" })).toHaveAttribute("aria-pressed", "true");
  await card.getByRole("button", { name: "Report" }).click();
  await card.getByLabel(/What is wrong with this link/).fill("States the finite case only.");
  await card.getByRole("button", { name: "Send report" }).click();
  await expect(card.getByRole("status")).toHaveText("Thanks: your report was recorded.");
  await expect(card.getByRole("button", { name: "Report" })).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(await controlsRow(page.locator("#p-3fa91c07"), "Widget.exists_spanning_gadget")).toContainText("You reported this link.");
  expect(errors).toEqual([]);
});

test("the dashboard filters its list as you type", async ({ page }) => {
  await page.goto("/articles");
  await page.getByLabel("Search covered articles").fill("gadg");
  await expect(page.locator("#articles-list tbody tr:visible")).toHaveCount(1);
  await expect(page.locator("#articles-count")).toHaveText("1 of 2 articles match.");
  await expect(page.locator("#articles-list tbody tr:visible td").nth(2)).toHaveText("1 library");
  // A status chip keeps an article with one such passage, and the count line says so.
  await page.getByLabel("Search covered articles").fill("");
  await page.locator('.articles-chip[data-list="status:formalized"]').click();
  await expect(page.locator("#articles-count"))
    .toHaveText(/^\d+ of 2 articles match \(with a passage that is formalized\)\.$/);
});

// The list is server-rendered and then kept live: a search for more than the rows the
// server sent makes articles.js build them again from the index shards. A rebuilt row has
// to be the row the server would have sent — the bar, its segments' titles, its accessible
// name with all four counts, and the one figure beside it (the declutter pass of
// 2026-12-09, which took the count words out from under every bar and the Key fold off the
// page: the status chips are the legend). The rebuilt row was lost once (the finishing
// pass, 2026-11-19), so it is pinned here.
test("a row rebuilt from the index shards is the row the server sent: one figure, every count on the bar", async ({ page }) => {
  const errors = collectPageErrors(page);
  const cov = (p: Page) => p.locator("#articles-list tbody tr").filter({ hasText: "Widget lemma" }).locator("td.articles-cov");
  const shape = async (p: Page) => ({
    bar: await cov(p).locator(".articles-bar").getAttribute("aria-label"),
    segments: await attributes(cov(p).locator(".articles-seg"), "title"),
    share: await cov(p).locator(".articles-pct").textContent(),
    shareTitle: await cov(p).locator(".articles-pct").getAttribute("title"),
    tip: await cov(p).locator(".articles-cov-tip").textContent(),
    tabindex: await cov(p).getAttribute("tabindex"),
    sub: await p.locator("#articles-list tbody tr").filter({ hasText: "Widget lemma" }).locator(".articles-row-sub")
      .evaluate((node) => (node as unknown as { outerHTML: string }).outerHTML),
  });
  await page.goto("/articles");
  await expect(page.locator(".wl-key")).toHaveCount(0);
  await expect(page.locator(".articles-cov-words")).toHaveCount(0);
  await expect(cov(page).locator(".articles-bar"))
    .toHaveAccessibleName("3 passages: 1 formalized, 1 statement only, 0 partial, 1 not formalized");
  const sent = await shape(page);
  expect(sent).toEqual({
    bar: "3 passages: 1 formalized, 1 statement only, 0 partial, 1 not formalized",
    segments: ["1 formalized", "1 statement only", "1 not formalized"],
    share: "33%",
    shareTitle: "1 of 3 checked passages formalized",
    tip: "1 formalized · 1 statement only · 1 not formalized",
    tabindex: "-1",
    sub: '<span class="articles-row-sub">3 passages · <span title="FormalFrontier · WidgetTheory, Mathlib, TauCeti">3 libraries</span></span>',
  });
  // The bar and its figure sit on one line, and no row grows a second line of count words.
  const bar = await cov(page).locator(".articles-bar").boundingBox();
  const pct = await cov(page).locator(".articles-pct").boundingBox();
  expect(bar && pct && Math.abs((bar.y + bar.height / 2) - (pct.y + pct.height / 2)) <= 2).toBe(true);
  // A query the page the server sent cannot answer from its own rows: it rendered none at
  // all, so the script fetches the shards and builds the matching rows itself.
  await page.goto("/articles?q=zzzz");
  await expect(page.locator("#articles-list tbody tr")).toHaveCount(0);
  await page.getByLabel("Search covered articles").fill("widget");
  await expect(page.locator("#articles-list tbody tr")).toHaveCount(1);
  expect(await shape(page)).toEqual(sent);
  // The legend is the status chips, with the server's own glyphs (STATUS_DATA), still there.
  await expect(page.locator('.articles-chip[data-list="status:not_formalized"] .wl-tok')).toHaveText("∅");
  await expect(page.locator(".wl-key")).toHaveCount(0);
  expect(errors).toEqual([]);
});

// Clearing a search shows the whole list again: a searched page holds only its matches, so the
// script builds the rest from the shards, as many rows as the server would send, and sorts them all.
test("the list keeps what was typed, filtered and sorted by when one comes back from an article", async ({ page }) => {
  const row = page.locator("#articles-list tbody tr:visible"), search = page.getByLabel("Search covered articles");
  const chip = page.locator('[data-list="status:not_formalized"]'), title = page.locator('#articles-list th[data-sort="title"]');
  const measure = page.locator('#articles-list th[data-sort="formalized"]');
  await page.goto("/articles");
  // One after the other, each kept by itself, also when the browser has dropped the page meanwhile and loads it anew.
  await measure.getByRole("button").click();
  await page.reload();
  await expect(measure).toHaveAttribute("aria-sort", "descending");
  await chip.click();
  await expect(row).toHaveCount(1);
  await page.reload();
  await expect(chip).toHaveAttribute("aria-pressed", "true");
  await expect(row).toHaveCount(1);
  await search.fill("w");
  await expect(page).toHaveURL(/\/articles\?q=w$/);
  // Safari sets the box back to its first value when it brings the page back from its cache.
  const first = () => search.evaluate((node) => (node as unknown as { defaultValue: string }).defaultValue);
  expect(await first()).toBe("w");
  await row.locator("a").first().click();
  await expect(page).toHaveURL(/\/articles\/\d+/);
  await page.goBack();
  for (const anew of [false, true]) {
    if (anew) await page.reload();
    await expect(search).toHaveValue("w");
    await expect(chip).toHaveAttribute("aria-pressed", "true");
    await expect(measure).toHaveAttribute("aria-sort", "descending");
    await expect(row).toHaveCount(1);
  }
  await page.locator("#articles-list-clear").click();
  await expect(page).toHaveURL(/\/articles$/);
  expect(await first()).toBe("");
  await page.reload();
  await expect(chip).toHaveAttribute("aria-pressed", "false");
  await expect(row).toHaveCount(2);
  // A search that comes with the address, from the header's box or a link, begins with no filter.
  await page.goto("/articles?q=widget");
  await expect(row).toHaveCount(1);
  await expect(title).toHaveAttribute("aria-sort", "ascending");
  // The way back to the whole list stands beside the words alone, too.
  await page.locator("#articles-list-clear").click();
  await expect(page).toHaveURL(/\/articles$/);
  await expect(row).toHaveCount(2);
});

test("clearing a search lists every article, and a sort orders all of them", async ({ page }) => {
  const errors = collectPageErrors(page);
  let added = false;
  await page.route("**/api/articles/index/*", async (route) => {
    const response = await route.fetch();
    const shard = await response.json() as { fields: string[]; articles: unknown[][] };
    if (!added) {
      added = true;
      const row = (title: string, pageid: number, formalized: number) => shard.fields.map((name) =>
        name === "title" ? title : name === "pageid" ? pageid : name === "passages" ? 1 : name === "formalized" ? formalized
          : name === "not_formalized" ? 1 - formalized : name === "libraries" ? [] : name === "importance" ? null : 0);
      for (let i = 0; i < 300; i++) shard.articles.push(row(`Lemma ${1000 + i}`, 5000 + i, 0));
      shard.articles.push(row("Zorn", 6000, 1), row("Łoś–Tarski theorem", 6001, 0));
    }
    await route.fulfill({ response, json: shard });
  });
  await page.goto("/articles?q=zzzz");
  await page.getByLabel("Search covered articles").fill("");
  await expect(page.locator("#articles-count")).toHaveText("304 articles.");
  await expect(page.locator("#articles-list tbody tr")).toHaveCount(304);
  // In title order Ł is with L, and a typed hyphen finds the title's en dash.
  await expect(page.locator("#articles-list tbody tr").nth(301)).toContainText("Łoś–Tarski theorem");
  // An article that no library holds a match in says so in the server's words.
  await expect(page.locator("#articles-list tbody tr").nth(301).locator("td.num").last()).toHaveText("none (5 searched)");
  await page.getByLabel("Search covered articles").fill("los-tarski");
  await expect(page.locator("#articles-count")).toHaveText("1 of 304 articles match.");
  await page.getByLabel("Search covered articles").fill("");
  await expect(page.locator("#articles-list tbody tr")).toHaveCount(304);
  // The last title, wholly formalized: it comes up beside the Gadget, the fixture's one other.
  await page.locator('#articles-list th[data-sort="formalized"] .articles-sort').click();
  await expect(page.locator("#articles-list tbody tr").nth(1)).toContainText("Zorn");
  // The last row shown, and no other, has its counts above its bar, whatever a search has hidden and a sort has moved.
  const last = () => page.evaluate(`(() => { const shown = [...document.querySelectorAll("#articles-list tbody tr")].filter((row) => !row.hidden);
    const above = shown.filter((row) => getComputedStyle(row.querySelector(".articles-cov-tip")).top === "auto" || getComputedStyle(row.querySelector(".articles-cov-tip")).marginBottom === "2px");
    return [shown.length, above.length, above[0] === shown[shown.length - 1], above[0].textContent.match(/Lemma \\d{4}|$/)[0]]; })()`);
  await page.getByLabel("Search covered articles").fill("lemma 10");
  await page.locator('#articles-list th[data-sort="title"] .articles-sort').click();
  await expect.poll(last).toEqual([100, 1, true, "Lemma 1099"]);
  await page.locator('#articles-list th[data-sort="title"] .articles-sort').click();
  await expect.poll(last).toEqual([100, 1, true, "Lemma 1000"]);
  await page.getByLabel("Search covered articles").fill("");
  await expect.poll(async () => (await last() as unknown[]).slice(0, 3)).toEqual([304, 1, true]);
  expect(errors).toEqual([]);
});

// The rebuilt row's tail: a row with checked passages AND statements waiting names them after
// its four counts, in the bar's name and in its tip, as the server's row does
// (test/articles.test.ts). No fixture store has such a row, so the shard is rewritten in flight,
// on the built mixed store (e2e/server.ts, the sixth listener): its build has statements waiting,
// so its pages carry the "not checked yet" words (statusData), as a real such build's would.
test("a row rebuilt from a shard names the statements still waiting, after its four counts", async ({ page }) => {
  const errors = collectPageErrors(page);
  const built = `http://127.0.0.1:${Number.parseInt(process.env.WIKILEAN_E2E_PORT ?? "4173", 10) + 5}`;
  await page.route("**/api/articles/index/*", async (route) => {
    const response = await route.fetch();
    const shard = await response.json() as { fields: string[]; articles: unknown[][] };
    if (!shard.fields.includes("not_checked")) {
      shard.fields.push("not_checked");
      for (const row of shard.articles) row.push(0);
    }
    const at = (name: string) => shard.fields.indexOf(name);
    for (const row of shard.articles) {
      if (row[at("title")] !== "Widget lemma") continue;
      row[at("not_checked")] = 2;
      row[at("passages")] = Number(row[at("passages")]) + 2;
    }
    await route.fulfill({ response, json: shard });
  });
  await page.goto(`${built}/articles?q=zzzz`);
  await expect(page.locator("#articles-list tbody tr")).toHaveCount(0);
  await page.getByLabel("Search covered articles").fill("widget");
  const row = page.locator("#articles-list tbody tr").filter({ hasText: "Widget lemma" });
  await expect(row).toHaveCount(1);
  await expect(row.locator(".articles-bar"))
    .toHaveAccessibleName("3 checked passages: 1 formalized, 1 statement only, 0 partial, 1 not formalized; 2 not checked yet");
  await expect(row.locator(".articles-pct")).toHaveText("33%");
  await expect(row.locator(".articles-cov-tip")).toHaveText("1 formalized · 1 statement only · 1 not formalized · 2 not checked yet");
  await expect(row).toHaveAttribute("data-not-checked", "2");
  await expect(row.locator("td.num").first()).toHaveText("3 of 5 checked");
  await expect(row.locator(".articles-row-sub")).toHaveText("3 of 5 passages checked · 3 libraries");
  expect(errors).toEqual([]);
});

test("an article the reader covers shows the summary box", async ({ page }) => {
  await page.goto("/Widget_lemma");
  const box = page.getByRole("complementary", { name: "Formalization" });
  // The passages with a status, as the article's articles page counts them, and how many more there are.
  await expect(box).toContainText("3 passages of Wikipedia revision 2002");
  await expect(box).not.toContainText("no status yet");
  await expect(box).not.toContainText("undecided");
  await expect(box).toContainText("This page shows revision");
  await expectNoSeriousViolations(page);
  await box.getByRole("link", { name: /See where/ }).click();
  await expect(page).toHaveURL(new RegExp(`${WIDGET}$`));
});

// The site's navigation links /articles from every page's header (docs/ARTICLES.md section
// 14, item 8). From an old article page the header's link opens the reader's list, which alone
// marks it as the current page; at phone width the header wraps its links instead of widening
// the page. The reader's own header also names itself beside the brand, so the nav link is
// taken by its class, not by its name.
const NAV_ARTICLES = 'header.wl-header a.wl-navlink[href="/articles"]';
test("the site header's Articles link opens the reader from an article page", async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto("/Test_Article");
  const link = page.locator(NAV_ARTICLES);
  await expect(link).toHaveText("Articles");
  await expect(link).not.toHaveAttribute("aria-current", "page");
  await link.click();
  await expect(page).toHaveURL(/\/articles$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Articles");
  await expect(page.locator(NAV_ARTICLES)).toHaveAttribute("aria-current", "page");
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/Test_Article");
  await expect(page.locator(NAV_ARTICLES)).toBeVisible();
  const overflow = await page.locator("html").evaluate((root) => root.scrollWidth - root.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

// Every CSP violation a page reports, as "<disposition> <directive> <blocked URI>".
async function watchViolations(page: Page): Promise<() => Promise<string[]>> {
  await page.addInitScript(() => {
    const seen: string[] = [];
    Reflect.set(globalThis, "__csp", seen);
    // The e2e files compile without the DOM lib, so the document is typed here.
    type Violation = { disposition: string; effectiveDirective: string; blockedURI: string };
    const doc = Reflect.get(globalThis, "document") as {
      addEventListener(type: "securitypolicyviolation", listener: (event: Violation) => void): void;
    };
    doc.addEventListener("securitypolicyviolation", (event) => {
      seen.push(`${event.disposition} ${event.effectiveDirective} ${event.blockedURI}`);
    });
  });
  return () => page.evaluate(() => Reflect.get(globalThis, "__csp") as string[]);
}

// The policy an articles page served from `url`'s origin enforces, with the framing ban beside it.
const articlesPolicy = (url: string) => `${articlesCsp(new URL(url).origin)}, ${SECURITY_HEADERS["Content-Security-Policy"]}`;

// The reader's pages enforce their own policy (src/security.ts articlesCsp, beside the framing ban),
// as served. The article page with the summary box is not an articles page: it gets the Worker's
// Report-Only policy (CSP_REPORT_ONLY) served as an enforced one, as enforcing it would. Every
// articles flow works, and no violation fires, whether reported or enforced.
test("the reader's flows work under its enforced policy, and the article box under the Report-Only one enforced", async ({ page, context, baseURL }) => {
  const errors = collectPageErrors(page);
  await page.route("**/*", async (route) => {
    const request = route.request();
    if (request.resourceType() !== "document" || request.method() !== "GET") return route.fallback();
    const url = new URL(request.url());
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") return route.fallback();
    const response = await route.fetch({ maxRedirects: 0 });
    const headers = response.headers();
    expect(headers["content-security-policy-report-only"], url.pathname).toBe(CSP_REPORT_ONLY);
    if (url.pathname === "/articles" || url.pathname.startsWith("/articles/")) {
      expect(headers["content-security-policy"], url.pathname).toBe(articlesPolicy(url.href));
      return route.fulfill({ response });
    }
    expect(headers["content-security-policy"], url.pathname).toBe(SECURITY_HEADERS["Content-Security-Policy"]);
    await route.fulfill({
      response,
      headers: { ...headers, "content-security-policy": `${CSP_REPORT_ONLY}; frame-ancestors 'none'` },
    });
  });
  const violations = await watchViolations(page);
  await context.addCookies([{ name: "wl_dev_user", value: "u-patroller", url: baseURL! }]);

  // The coverage page: inline theme bootstrap, articles.js, the filter chips and feedback.
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto(WIDGET);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.locator('.articles-chip[data-filter="status:statement_only"]').click();
  await expect(page.locator(".articles-passage:visible")).toHaveCount(1);
  await page.getByRole("button", { name: "Show all passages" }).click();
  await expect(page.locator(".articles-passage:visible")).toHaveCount(3);
  const card = await controlsRow(page.locator("#p-3fa91c07"), "Widget.exists_spanning_gadget");
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card.getByRole("status")).toHaveText("Thanks: you confirmed this link.");
  expect(await violations()).toEqual([]);

  // The dashboard's live search (it fetches index shards). The header search box is NOT
  // on this page: it searches the other plane, and one page gets one box.
  await page.goto("/articles");
  // Each row's bar is sized by style="width:…", which the policy still allows.
  const widths = await page.locator(".articles-seg").evaluateAll((segs) =>
    segs.map((seg) => (seg as unknown as { style: { width: string } }).style.width));
  expect(widths.length).toBeGreaterThan(0);
  expect(widths.every((width) => /%$/.test(width))).toBe(true);
  await page.getByLabel("Search covered articles").fill("gadg");
  await expect(page.locator("#articles-count")).toHaveText("1 of 2 articles match.");
  await expect(page.locator("#wl-search")).toHaveCount(0);
  expect(await violations()).toEqual([]);

  // The header search, an inline script the policy allows by its hash (it fetches
  // /api/articles), on a page of the plane that has no search of its own.
  await page.goto(WIDGET);
  await page.locator("#wl-search").fill("Test");
  await expect(page.locator("#wl-search-list")).toBeVisible();
  await expect(page.locator("#wl-search-list a").first()).toContainText("Test Article");
  expect(await violations()).toEqual([]);

  await page.goto("/articles/universe/0e6efcaae05b9aee11c90b919b55052636ee2932901127ea571268dc3a8d6a25");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  expect(await violations()).toEqual([]);

  // The article page's summary box.
  await page.goto("/Widget_lemma");
  await expect(page.getByRole("complementary", { name: "Formalization" })).toContainText("3 passages");
  expect(await violations()).toEqual([]);
  expect(errors).toEqual([]);
});

test("the header's search leads on to the list of all articles, also for a name it does not know", async ({ page }) => {
  await page.goto(WIDGET);
  const box = page.locator("#wl-search"), rows = page.locator("#wl-search-list a");
  await box.fill("Test");
  await expect(rows.first()).toContainText("Test Article");
  await expect(rows.last()).toHaveText("Search all articles for “Test”");
  // The gadget is an article of the reader, which this box does not search: its one row leads there.
  await box.fill("gadg");
  await expect(rows).toHaveCount(1);
  await box.press("Enter");
  await expect(page).toHaveURL(/\/articles\?q=gadg$/);
  await expect(page.locator("#articles-count")).toHaveText("1 of 2 articles match “gadg”.");
});

test("the header's search keeps a row chosen while its names were on their way, and leaves an input method its Enter", async ({ page }) => {
  let answer = () => {};
  const asked = new Promise<void>((go) => { answer = go; });
  await page.route("**/api/articles", async (route) => { await asked; await route.continue(); });
  await page.goto(WIDGET);
  const box = page.locator("#wl-search"), rows = page.locator("#wl-search-list a");
  await box.fill("Test");
  await expect(rows).toHaveCount(1);
  await box.press("ArrowDown");
  await expect(rows.first()).toHaveClass(/active/);
  answer();
  await expect(rows.first()).toContainText("Test Article");
  await expect(page.locator("#wl-search-list a.active")).toHaveText("Search all articles for “Test”");
  await expect(box).toHaveAttribute("aria-activedescendant", (await rows.last().getAttribute("id"))!);
  // The Enter that only ends a word in Japanese, Chinese or Korean.
  const here = page.url();
  await box.evaluate((node) => {
    const g = globalThis as unknown as { KeyboardEvent: new (type: string, init: object) => Event };
    node.dispatchEvent(new g.KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true, cancelable: true }));
  });
  await page.waitForTimeout(150);
  expect(page.url()).toBe(here);
  await box.press("Enter");
  await expect(page).toHaveURL(/\/articles\?q=Test$/);
});

// ---- the article reader ---------------------------------------------------------------------
//
// The third harness listener (e2e/server.ts) serves the golden store plus the Widget lemma's
// marked revision (test/helpers/articles.ts articlesReaderFiles): its three passages with a status read
// in the order 3fa91c07, 91aa02de, 5b0e44a1 (three marks, the middle one link text); the fourth,
// 0c4d77b1, has no status, so it is plain text and set aside.
test.describe("the article reader", () => {
  const READER = `http://127.0.0.1:${Number.parseInt(process.env.WIKILEAN_E2E_PORT ?? "4173", 10) + 2}`;
  test.use({ baseURL: READER });
  const panelPassage = (page: Page) => page.locator("section.atlr-pp:not([hidden])");

  for (const scheme of ["light", "dark"] as const) {
    test(`the reader passes axe with and without a passage selected in ${scheme} mode`, async ({ page }) => {
      const errors = collectPageErrors(page);
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto(WIDGET);
      await expect(page.locator("#atlr-article")).toContainText("In combinatorics, the widget lemma states that");
      await expect(page.locator("#atlr-article mark.atl")).toHaveCount(5);
      await expectNoSeriousViolations(page);
      await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').click();
      await expect(panelPassage(page)).toHaveCount(1);
      await expectNoSeriousViolations(page);
      expect(errors).toEqual([]);
    });
  }

  // The panel follows the reader, as the Formal Companions viewer's summary of the page in view
  // does (2026-12-09): with nothing selected it names the article's section in view, counts its
  // passages, lists their rows, and the address names the section. The Gizmo theorem
  // (test/helpers/articles.ts longReaderFiles) is long enough to scroll through its sections.
  const GIZMO = "/articles/1007/Gizmo_theorem";
  // A wheel tick over the article, and the page has seen it: the reader's own listener (on the
  // window, in the capture phase, registered at load) runs before this one, so once the flag is
  // set the page knows the reader has moved. Waiting on the event, not on time: the tick can
  // reach the page after a scroll sent later (review fix pass 2, defect 1).
  const wheelTick = async (page: Page, dy: number) => {
    const window = page.viewportSize()!;
    await page.mouse.move(Math.min(400, window.width - 40), Math.min(500, window.height - 40));
    await page.evaluate(`window.__e2eWheel = false; window.addEventListener("wheel", () => { window.__e2eWheel = true; }, { capture: true, once: true })`);
    await page.mouse.wheel(0, dy);
    await page.waitForFunction(() => Reflect.get(globalThis, "__e2eWheel") === true);
  };
  // The heading near the top of the window, well above the reading line (a third of the way down),
  // as a reader scrolls there: a wheel tick first, so the page knows the reader has moved.
  const scrollToHeading = async (page: Page, id: string) => {
    await wheelTick(page, 1);
    await page.evaluate(`(() => { const h = document.getElementById(${JSON.stringify(id)}); window.scrollTo(0, h.getBoundingClientRect().top + window.scrollY - 160); })()`);
  };
  const shownRows = (page: Page) => page.locator("#atlr-index a.atlr-row:visible");

  test("with nothing selected the panel names the section in view and follows the reader down the article", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    const heading = page.locator("#atlr-h-index");
    const meta = page.locator("#atlr-index-meta");
    await expect(heading).toHaveText("Lead");
    await expect(meta).toHaveText("2 passages · 1 formalized");
    await expect(shownRows(page)).toHaveCount(2);
    expect(await attributes(shownRows(page), "data-p")).toEqual(["7a01c0de", "7a02c0de"]);
    // The heading names the section, so the list's own group headings are not shown with it.
    await expect(page.locator("#atlr-index .atlr-group-h:visible")).toHaveCount(0);
    await expect(page).toHaveURL(new RegExp(`${GIZMO}$`));
    await scrollToHeading(page, "Properties");
    await expect(heading).toHaveText("Properties");
    await expect(meta).toHaveText("3 passages · 2 formalized");
    expect(await attributes(shownRows(page), "data-p")).toEqual(["7a05c0de", "7a06c0de", "7a07c0de"]);
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#Properties$`));
    // A section with no passage says so, and offers the nearest ones that have some.
    await scrollToHeading(page, "History");
    await expect(heading).toHaveText("History");
    await expect(meta).toHaveText("No passages in this section");
    await expect(shownRows(page)).toHaveCount(0);
    await expect(page.locator("#atlr-jump .atlr-jump-btn")).toHaveText(["‹ Properties", "Generalizations ›"]);
    await expect(page.getByRole("button", { name: "Next section with passages: Generalizations" })).toBeVisible();
    await page.getByRole("button", { name: "Next section with passages: Generalizations" }).click();
    await expect(heading).toHaveText("Generalizations");
    await expect(heading).toBeFocused();
    await expect(meta).toHaveText("1 passage · 0 formalized");
    expect(await attributes(shownRows(page), "data-p")).toEqual(["7a08c0de"]);
    // Back at the top, the lead, and an address with no section.
    await wheelTick(page, -1);
    await page.evaluate("window.scrollTo(0, 0)");
    await expect(heading).toHaveText("Lead");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}$`));
    expect(errors).toEqual([]);
  });

  test("an anchor the page was opened at stays in the address until the reader moves", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${GIZMO}#cite_note-1`);
    // The page's own jump took it to the end, and the panel follows it there (the references are
    // too short to reach the reading line, so the section in view is the one above them).
    await expect(page.locator("#atlr-h-index")).toHaveText("Generalizations");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#cite_note-1$`));
    await scrollToHeading(page, "History");
    await expect(page.locator("#atlr-h-index")).toHaveText("History");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#History$`));
    // A footnote followed from the text is a jump of the same kind (review fix pass 2, defect 2):
    // its anchor stays in the address, and Back returns to where the reader was, until the
    // reader moves again. Clicking scrolls the lead's link into view first, and that scroll is
    // the reader's (the address names the lead, which has no fragment).
    await page.locator('#atlr-article a[href="#cite_note-1"]').click();
    await expect(page.locator("#atlr-h-index")).toHaveText("Generalizations");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#cite_note-1$`));
    await scrollToHeading(page, "Properties");
    await expect(page.locator("#atlr-h-index")).toHaveText("Properties");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#Properties$`));
  });

  // Review fix pass 2, defect 1: the address follows the section whenever it differs, not only on
  // the frame where the list changes. Here the list changes first, before the reader has moved
  // (a scroll the page makes itself), and the address catches up on the reader's next scroll
  // inside the same section.
  test("the address catches up with the section in view on the reader's next scroll", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    await expect(page.locator("#atlr-h-index")).toHaveText("Lead");
    await page.evaluate(`(() => { const h = document.getElementById("Definitions"); window.scrollTo(0, h.getBoundingClientRect().top + window.scrollY - 160); })()`);
    await expect(page.locator("#atlr-h-index")).toHaveText("Definitions");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}$`));
    await wheelTick(page, 40);
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#Definitions$`));
    await expect(page.locator("#atlr-h-index")).toHaveText("Definitions");
  });

  // Fix pass 4, defect 1: a heading id that is not ASCII (Wikipedia's often are) is percent-encoded
  // in location.hash and not in the id, so the two are compared decoded. Compared as written they
  // never matched, and the address was rewritten on every frame of a scroll through the section.
  const MOBIUS = "Möbius_gizmos_and_their_frames";
  test("a heading id that is not ASCII names the section in the address", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    await scrollToHeading(page, MOBIUS);
    await expect(page.locator("#atlr-h-index")).toHaveText("Möbius gizmos and their frames");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#${encodeURIComponent(MOBIUS)}$`));
    expect(await page.evaluate("decodeURIComponent(location.hash)")).toBe(`#${MOBIUS}`);
    // Back in an ASCII section, the address follows as before.
    await scrollToHeading(page, "History");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#History$`));
  });

  test("scrolling within a section whose heading id is not ASCII writes the address once", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.addInitScript(`(() => {
      const replace = history.replaceState.bind(history);
      window.__e2eReplace = 0;
      history.replaceState = (...args) => { window.__e2eReplace += 1; return replace(...args); };
    })()`);
    await page.goto(GIZMO);
    await scrollToHeading(page, MOBIUS);
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#${encodeURIComponent(MOBIUS)}$`));
    const start = (await page.evaluate("window.scrollY")) as number;
    for (let i = 0; i < 6; i++) {
      await wheelTick(page, 40);
      // Two frames: the scroll's own, and the one followReader runs in.
      await page.evaluate("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))");
    }
    expect((await page.evaluate("window.scrollY")) as number).toBeGreaterThan(start);
    await expect(page.locator("#atlr-h-index")).toHaveText("Möbius gizmos and their frames");
    expect(await page.evaluate("window.__e2eReplace")).toBeLessThanOrEqual(1);
  });

  test("the full list is one press away and remembered, and a passage goes back to the section in view", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    const scope = page.locator("#atlr-scope");
    await expect(scope).toHaveText("All 8 passages");
    await scope.click();
    await expect(page.locator("#atlr-h-index")).toHaveText("Passages");
    await expect(page.locator("#atlr-index-meta")).toBeHidden();
    await expect(shownRows(page)).toHaveCount(8);
    await expect(page.locator("#atlr-index .atlr-group-h:visible")).toHaveText(["Lead", "Definitions", "Properties", "Generalizations"]);
    await expect(scope).toHaveText("Only the section in view");
    await expect(scope).toBeFocused();
    await page.reload();
    await expect(shownRows(page)).toHaveCount(8);
    await page.locator("#atlr-scope").click();
    await expect(page.locator("#atlr-h-index")).toHaveText("Lead");
    expect(await page.evaluate("localStorage.getItem('wl-atlr-list')")).toBe("view");
    // With nothing selected the arrow keys start in the section in view.
    await scrollToHeading(page, "Properties");
    await expect(page.locator("#atlr-h-index")).toHaveText("Properties");
    await page.keyboard.press("ArrowRight");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-7a05c0de");
    await expect(page.locator("#atlr-back")).toHaveText("← Properties");
    await page.keyboard.press("Escape");
    await expect(page.locator("#atlr-h-index")).toHaveText("Properties");
    await expect(page).toHaveURL(new RegExp(`${GIZMO}#Properties$`));
  });

  test("the panel's legend, at its foot, says each status in words beside its mark", async ({ page }) => {
    await page.goto(WIDGET);
    const legend = page.locator("#atlr-index ul.atlr-legend");
    await expect(legend).toBeVisible();
    await expect(legend).toHaveAttribute("aria-label", "What the marks mean");
    await expect(legend.locator("li")).toHaveText(["Formalized", "Statement only", "Partial", "Not formalized"]);
    await expect(legend.locator("li").first()).toHaveAttribute("title", /^Formalized: a Lean declaration states it/);
    await expect(legend.locator(".atlr-swatch[aria-hidden=true]")).toHaveCount(4);
    // Under the list, as the viewer has it.
    const below = await page.evaluate(`!!(document.querySelector(".atlr-toc").compareDocumentPosition(document.querySelector(".atlr-legend")) & 4)`);
    expect(below).toBe(true);
  });

  test("the keyboard moves through the section in view in order, past the rows it does not show", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    await page.locator("#atlr-scope").focus();
    await page.keyboard.press("Tab");
    await expect(page.locator('a.atlr-row[data-p="7a01c0de"]')).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.locator('a.atlr-row[data-p="7a02c0de"]')).toBeFocused();
    // The next stop is the relation legend under the list, not a row of another section.
    await page.keyboard.press("Tab");
    await expect(page.locator("#atlr-index .articles-legend-rel > summary")).toBeFocused();
    // Enter on a row selects it and moves focus to its heading; Esc comes back to the row.
    await page.locator('a.atlr-row[data-p="7a02c0de"]').focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("#atlr-pp-h-7a02c0de")).toBeFocused();
    await page.locator("#atlr-back").click();
    await expect(page.locator('a.atlr-row[data-p="7a02c0de"]')).toBeFocused();
    // A focused row whose section scrolls away hands focus to the heading, which names the
    // section now in view, and the next Tab goes on from there (review fix pass 2, defect 3).
    await scrollToHeading(page, "Properties");
    await expect(page.locator("#atlr-h-index")).toHaveText("Properties");
    await expect(page.locator("#atlr-h-index")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.locator("#atlr-scope")).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.locator('a.atlr-row[data-p="7a05c0de"]')).toBeFocused();
  });

  // Review fix pass 2, defect 4: a passage whose only highlight is in content the reader hides
  // (a navigation box) is not "in the text", so the panel keeps its quote.
  test("a passage whose highlight the page hides keeps its quote in the panel", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.route(`**${GIZMO}`, async (route) => {
      const response = await route.fetch();
      const body = (await response.text()).replace(
        /(<p>(?:(?!<\/p>).)*?<mark class="atl" data-p="7a04c0de"(?:(?!<\/p>).)*?<\/p>)/s, '<div class="navbox">$1</div>');
      await route.fulfill({ response, body });
    });
    await page.goto(`${GIZMO}#p-7a04c0de`);
    await expect(page.locator('#atlr-article mark.atl[data-p="7a04c0de"]')).toBeHidden();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-7a04c0de");
    await expect(panelPassage(page).locator(".articles-quote")).toBeVisible();
    await expect(panelPassage(page).locator(".articles-quote")).toContainText("a gizmo is tame if each of its frames is finite");
    // A passage marked where the reader can see it still leaves its quote to the article.
    await page.locator('#atlr-article mark.atl[data-p="7a05c0de"]').click();
    await expect(panelPassage(page).locator(".articles-quote")).toBeHidden();
  });

  // Item 8 of review fix pass 2: the stepper counts within the selected passage's section, as the
  // viewer's counts within its page, and goes on into the next section at the last one; the
  // back link and the list name the same section. Fix pass 3: as in the viewer's strip
  // ("← Page 4 … ‹ 1 of 2 ›"), the back link names the place and the stepper only counts; the
  // count's screen-reader text names the section. With the full list on, the back link names
  // none, so the count does.
  test("the stepper counts within the passage's section and goes on into the next one", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    const pos = page.locator("#atlr-pos");
    const back = page.locator("#atlr-back");
    await page.locator('#atlr-article mark.atl[data-p="7a01c0de"]').click();
    await expectStepper(page, "1 of 2", "1 of 2 in Lead");
    await expect(pos.locator(".atlr-pos-sec")).toHaveCount(0);
    await expect(back).toHaveText("← Lead");
    await expect(page.locator("#atlr-prev")).toBeDisabled();
    await page.locator("#atlr-next").click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-7a02c0de");
    await expectStepper(page, "2 of 2", "2 of 2 in Lead");
    // Past the section's last passage, "›" goes on to the next section's first, and the strip
    // names that section.
    await page.locator("#atlr-next").click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-7a03c0de");
    await expectStepper(page, "1 of 2", "1 of 2 in Definitions");
    await expect(back).toHaveText("← Definitions");
    // "‹" goes back across the boundary the same way.
    await page.locator("#atlr-prev").click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-7a02c0de");
    await expectStepper(page, "2 of 2", "2 of 2 in Lead");
    await expect(back).toHaveText("← Lead");
    // The arrow keys step the same way, and a section with no passage (History) is passed by.
    await page.locator('#atlr-article mark.atl[data-p="7a06c0de"]').click();
    await expectStepper(page, "2 of 3", "2 of 3 in Properties");
    await expect(back).toHaveText("← Properties");
    await page.keyboard.press("ArrowRight");
    await expectStepper(page, "3 of 3", "3 of 3 in Properties");
    await page.keyboard.press("ArrowRight");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-7a08c0de");
    await expectStepper(page, "1 of 1", "1 of 1 in Generalizations");
    await expect(back).toHaveText("← Generalizations");
    await page.keyboard.press("ArrowLeft");
    await expectStepper(page, "3 of 3", "3 of 3 in Properties");
    await expect(back).toHaveText("← Properties");
    // Back goes to the section the strip named, and its list says the same (once the glide to
    // the passage has brought it on screen).
    await expect(page.locator('#atlr-article mark.atl[data-p="7a07c0de"]')).toBeInViewport();
    await back.click();
    await expect(page.locator("#atlr-h-index")).toHaveText("Properties");
    // Fix pass 4, defect 2: a selected passage the reader scrolls away from leaves the back link
    // naming the section in view, so the count names its own section, and comes back to the
    // count alone when the passage is in view again.
    await page.locator('#atlr-article mark.atl[data-p="7a01c0de"]').click();
    await expectStepper(page, "1 of 2", "1 of 2 in Lead");
    await scrollToHeading(page, "Properties");
    await expect(back).toHaveText("← Properties");
    await expectStepper(page, "Lead · 1 of 2");
    await expect(pos.locator(".atlr-pos-sec")).toHaveAttribute("title", "Lead");
    await expect(pos.locator(".articles-sr")).toHaveCount(0);
    await wheelTick(page, -1);
    await page.evaluate("window.scrollTo(0, 0)");
    await expect(back).toHaveText("← Lead");
    await expectStepper(page, "1 of 2", "1 of 2 in Lead");
    await back.click();
    // With the full list on, the strip still counts within the section.
    await page.locator("#atlr-scope").click();
    await page.locator('a.atlr-row[data-p="7a04c0de"]').click();
    await expectStepper(page, "Definitions · 2 of 2");
    await expect(pos.locator(".atlr-pos-sec")).toHaveAttribute("title", "Definitions");
    await expect(pos.locator(".articles-sr")).toHaveCount(0);
    await expect(back).toHaveText("← All passages");
    // Stepping keeps the full list's form, into the next section too.
    await page.locator("#atlr-next").click();
    await expectStepper(page, "Properties · 1 of 3");
    await expect(back).toHaveText("← All passages");
  });

  // Fix pass 4 (a gap CHECK3's mutation run found): selecting a passage makes its section the
  // section in view at once, so the back link and the count name it from the first frame. The
  // layout pass (debounced, 100 ms) would correct it later for a passage on screen, so the strip
  // is read in the same task as the click; a passage the glide has not reached yet has no later
  // correction until it arrives.
  test("a passage selected below the reading line is in its own section at once", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    await page.evaluate(`(() => { const h = document.getElementById("Definitions"); window.scrollTo(0, h.getBoundingClientRect().top + window.scrollY - 650); })()`);
    await page.evaluate("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))");
    await expect(page.locator("#atlr-h-index")).toHaveText("Lead");
    await expect(page.locator('#atlr-article mark.atl[data-p="7a03c0de"]')).toBeInViewport();
    const strip = await page.evaluate(`(() => {
      document.querySelector('#atlr-article mark.atl[data-p="7a03c0de"]').click();
      const pos = document.getElementById("atlr-pos");
      return { back: document.getElementById("atlr-back").textContent, count: pos.querySelector(".atlr-pos-n").textContent,
        named: pos.querySelectorAll(".atlr-pos-sec").length, heard: pos.textContent };
    })()`);
    expect(strip).toEqual({ back: "← Definitions", count: "1 of 2", named: 0, heard: "1 of 2 in Definitions" });
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-7a03c0de");
    await expectStepper(page, "1 of 2", "1 of 2 in Definitions");
  });

  // Fix pass 3: with only the count in the stepper, a long section name in the back link gives
  // way, never the count; with the full list on, the stepper's own name is cut, never the count.
  test("a long section name is cut in the strip, never the count, at 390 px", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route(`**${GIZMO}`, async (route) => {
      const response = await route.fetch();
      const body = (await response.text()).replace('<h2 id="Properties">Properties</h2>',
        '<h2 id="Properties">Properties of tame gizmos and their frames</h2><h3 id="Products_and_embeddings_of_tame_gizmos">Products and embeddings of tame gizmos</h3>');
      await route.fulfill({ response, body });
    });
    await page.goto(GIZMO);
    const strip = () => page.locator("#atlr-nav").evaluate((nav) => {
      type Box = { scrollWidth: number; clientWidth: number; getBoundingClientRect(): { left: number; right: number } };
      const q = (s: string) => (nav as unknown as { querySelector(s: string): Box | null }).querySelector(s);
      const box = (s: string) => { const e = q(s); if (!e) return null; const r = e.getBoundingClientRect(); return { cut: e.scrollWidth > e.clientWidth + 1, left: r.left, right: r.right }; };
      return { back: box("#atlr-back"), count: box(".atlr-pos-n"), name: box(".atlr-pos-sec"), next: box("#atlr-next") };
    });
    await page.locator('#atlr-article mark.atl[data-p="7a06c0de"]').click();
    const label = "Properties of tame gizmos and their frames › Products and embeddings of tame gizmos";
    await expectStepper(page, "2 of 3", `2 of 3 in ${label}`);
    let got = await strip();
    expect(got.back?.cut).toBe(true);
    expect(got.count?.cut).toBe(false);
    expect(got.count!.right).toBeLessThanOrEqual(got.next!.left);
    expect(got.next!.right).toBeLessThanOrEqual(390);
    // The full list: the stepper's own name gives way (the back link shares the cut, as before).
    await page.locator("#atlr-back").click();
    await page.locator("#atlr-scope").click();
    await page.locator('a.atlr-row[data-p="7a06c0de"]').click();
    await expect(page.locator("#atlr-back")).toHaveText("← All passages");
    await expectStepper(page, `${label} · 2 of 3`);
    got = await strip();
    expect(got.name?.cut).toBe(true);
    expect(got.count?.cut).toBe(false);
    expect(got.count!.right).toBeLessThanOrEqual(got.next!.left);
    expect(got.next!.right).toBeLessThanOrEqual(390);
  });

  test("at the article's last passage, focus stays on the stepper", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    await page.locator('#atlr-article mark.atl[data-p="7a07c0de"]').click();
    await page.locator("#atlr-next").focus();
    await page.keyboard.press("Enter");
    await expectStepper(page, "1 of 1", "1 of 1 in Generalizations");
    // "›" is disabled now; focus moved to "‹" before it was, rather than falling to the page.
    await expect(page.locator("#atlr-next")).toBeDisabled();
    await expect(page.locator("#atlr-prev")).toBeFocused();
    await page.keyboard.press("Enter");
    await expectStepper(page, "3 of 3", "3 of 3 in Properties");
    await expect(page.locator("#atlr-prev")).toBeFocused();
    // And at the first passage, "‹" hands it to "›".
    await page.locator('#atlr-article mark.atl[data-p="7a02c0de"]').click();
    await page.locator("#atlr-prev").focus();
    await page.keyboard.press("Enter");
    await expectStepper(page, "1 of 2", "1 of 2 in Lead");
    await expect(page.locator("#atlr-prev")).toBeDisabled();
    await expect(page.locator("#atlr-next")).toBeFocused();
  });

  // The UX audit of 2026-12-02, item 1 (B1/B2): the index used to render quote.exact, the
  // record format's twelve-word head, so most rows read as sentences cut mid-clause. It now
  // renders the whole passage the store carries, and an ellipsis marks a cut and nothing else.
  test("the passage index shows whole sentences, not the capped quote", async ({ page }) => {
    await page.goto(WIDGET);
    const row = page.locator('.atlr-row[data-p="5b0e44a1"]');
    await expect(row.locator(".atlr-row-text")).toHaveText(
      /Moreover, the number of spanning gadgets of a widget is at most its rank\.$/,
    );
    // The quote alone stopped at "at most"; nothing in the row now ends there, and the row
    // carries no ellipsis, because nothing was cut.
    await expect(row.locator(".atlr-row-text")).not.toContainText("…");
    await expect(row.locator(".atlr-row-text")).toHaveAttribute("title", "Moreover, the number of spanning gadgets of a widget is at most its rank.");
    // A passage the store has no text for keeps the quote, and a capped one says it is cut.
    const capped = page.locator('.atlr-row[data-p="3fa91c07"] .atlr-row-text');
    await expect(capped).toHaveText("Formalized: every finite widget admits a spanning gadget");
  });

  // The UX audit of 2026-12-02, B9: on a phone the panel is a bottom sheet and the column
  // toggle is gone, so the index could only be reached from the floating button in the
  // corner or by tapping a highlight somewhere in a very long article.
  test("a phone reader reaches the passage list from the article's head", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto(WIDGET);
    const link = page.locator("#atlr-to-panel");
    await expect(link).toBeVisible();
    await expect(link).toHaveText(/See the 3 passages as a list/);
    await expect(page.locator("#atlr-panel")).toBeHidden();
    await link.click();
    await expect(page.locator("#atlr-panel")).toBeVisible();
    await expect(page.locator("#atlr-index .atlr-row")).toHaveCount(3);
    // The floating button says what it opens, not just a count.
    await page.locator("#atlr-close").click();
    await expect(page.locator("#atlr-fab")).toHaveAttribute("aria-label", "Show the list of 3 passages");
    // A window wide enough for the panel beside the article does not offer the link.
    await page.setViewportSize({ width: 1280, height: 900 });
    await expect(link).toBeHidden();
  });

  test("the notice heads the article column, and the panel still fits the window before any scroll", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(WIDGET);
    // The notice ends the hint's own line: one line over the article, not two (2026-12-09).
    const notice = page.locator(".atlr-head > .atlr-hint > #articles-notice");
    await expect(notice).toHaveText("Preliminary: these links have not yet had an independent audit.");
    const header = await page.locator(".wl-header").boundingBox();
    const strip = await page.locator(".wl-ctx").boundingBox();
    const box = await notice.boundingBox();
    expect(header && box && box.y >= header.y + header.height).toBe(true);
    // The chrome is the one header and the context strip that sticks under it; the sticky
    // panel starts under both and ends at the window's bottom edge.
    const chromeBottom = (header?.y ?? 0) + (header?.height ?? 0) + (strip?.height ?? 0);
    expect(strip && header && Math.abs(strip.y - (header.y + header.height)) <= 1).toBe(true);
    const panel = await page.locator("#atlr-panel").boundingBox();
    expect(panel && Math.abs(panel.y - chromeBottom) <= 1).toBe(true);
    expect(panel && panel.y + panel.height <= 800 + 1).toBe(true);
  });

  test("selecting a highlight shows its passage quietly in the panel: title, one line, the declarations, More detail closed", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto(WIDGET);
    await expect(page.locator("#atlr-index")).toBeVisible();
    await expect(page.locator("#atlr-nav")).toBeHidden();
    await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').click();
    await expect(page).toHaveURL(new RegExp(`${WIDGET}#p-3fa91c07$`));
    const shown = panelPassage(page);
    await expect(shown).toHaveAttribute("id", "atlr-pp-3fa91c07");
    await expect(shown.locator("h3")).toHaveText("Widget lemma");
    await expect(shown).toHaveAccessibleName("Widget lemma Formalized · Theorem · § Statement · subject of the article");
    await expect(shown.locator(".articles-pill, .articles-lib, .articles-commit:visible, .articles-rel")).toHaveCount(0);
    // Beside the article the passage is highlighted, so the panel does not quote it again.
    await expect(shown.locator(".articles-quote")).toBeHidden();
    // More detail is closed: the status sentence and each card's facts wait behind it.
    await expect(shown.locator(".articles-detail")).not.toHaveAttribute("open", "");
    await expect(shown.locator(".articles-why")).toBeHidden();
    const card = shown.locator(".articles-card").first();
    await expect(card.locator(".articles-decl-line")).toHaveText("Widget.exists_spanning_gadget");
    await expect(card.locator(".articles-card-links a")).toHaveText(["View in source ↗ (opens Mathlib at commit bcb35bd, lines 612–640)", "LitGraph ↗ (opens Widget.exists_spanning_gadget or its library in LitGraph)"]);
    await expect(card.locator(".articles-card-words")).toHaveText("");
    await expect(shown.locator(".articles-card").nth(1).locator(".articles-card-words")).toHaveText("close match");
    await expect(card.locator(".articles-card-detail")).toBeHidden();
    // Signing in from the panel comes back to this passage.
    await expect(shown.locator("a.articles-fb-signin")).toHaveCount(1);
    await expect(shown.locator("a.articles-fb-signin")).toHaveAttribute("href", `/login?returnTo=${encodeURIComponent(`${WIDGET}#p-3fa91c07`)}`);
    await expect(page.locator("#atlr-index")).toBeHidden();
    await expectStepper(page, "1 of 1", "1 of 1 in Lead");
    await expect(page.locator("#atlr-back")).toHaveText("← Lead");
    await expect(page.locator("#atlr-mbar")).toBeVisible();
    await expect(page.locator('#atlr-article mark.atl[data-p="3fa91c07"]')).toHaveClass(/is-sel/);
    // The switch to the card list carries the passage.
    await expect(page.locator("#atlr-to-cards")).toHaveAttribute("href", `${WIDGET}?view=cards#p-3fa91c07`);
    // The stepper walks the article's reading order, and counts within the section.
    await page.locator("#atlr-next").click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-91aa02de");
    await expect(panelPassage(page).locator(".articles-absence")).toContainText("Searched 5 libraries");
    await expectStepper(page, "1 of 1", "1 of 1 in Definitions");
    // Back goes to the section in view, which it names; the address names that section too,
    // and no longer the passage.
    const back = page.locator("#atlr-back");
    await expect.poll(async () => (await back.textContent()) === `← ${await page.locator("#atlr-h-index").textContent()}`).toBe(true);
    await back.click();
    await expect(page.locator("#atlr-index")).toBeVisible();
    await expect(page).not.toHaveURL(/#p-/);
    expect(errors).toEqual([]);
  });

  // "More detail" (2026-12-09) holds everything the card used to show and no longer does: the
  // status sentence, the absence's search, and in each card its library, module, lines,
  // commit, proof status (unless it is a warning), note and provenance, beside its declaration. It stays open from
  // passage to passage, as the viewer's does.
  test("More detail holds each fact the card moved out of view, beside its declaration, and stays open", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(WIDGET);
    await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').click();
    const shown = panelPassage(page);
    const toggle = shown.locator(".articles-detail > summary");
    // It names itself both ways; the other word is not displayed, so it is not read either.
    await expect(toggle).toHaveAccessibleName("More detail");
    const [mathlib, ff] = [shown.locator(".articles-card").nth(0), shown.locator(".articles-card").nth(1)];
    for (const hidden of [shown.locator(".articles-why"), mathlib.locator(".articles-card-detail"), ff.locator(".articles-note")]) {
      await expect(hidden).toBeHidden();
    }
    await toggle.click();
    await expect(toggle).toHaveAccessibleName("Less detail");
    await expect(shown.locator(".articles-why")).toBeVisible();
    await expect(shown.locator(".articles-why")).toHaveText("Mathlib states this exactly (proved).");
    await expect(mathlib.locator(".articles-module")).toBeVisible();
    await expect(mathlib.locator(".articles-module")).toHaveText("Mathlib · Mathlib.Combinatorics.Widget.Basic · lines 612–640 · commit bcb35bd · proved");
    await expect(mathlib.locator(".articles-lib-name")).toHaveAttribute("title", "Mathlib · https://github.com/leanprover-community/mathlib4");
    await expect(mathlib.locator(".articles-prov-list li").first()).toHaveText("Found in campaign fixture-2026-10: candidate 1 for this passage, high confidence.");
    await expect(mathlib.locator(".articles-prov-list li").last()).toHaveText(/^Location key [0-9a-f]{12}\.$/);
    await expect(ff.locator(".articles-module")).toHaveText(/^FormalFrontier · WidgetTheory · WidgetTheory\.Spanning · line 88 · commit 4b544d8 · proved$/);
    await expect(ff.locator(".articles-note")).toHaveText("Why close, not exact: Counts gadgets from 1, where the article counts from 0.");
    await expect(ff.locator(".articles-prov-list li").nth(1)).toHaveText("Re-checked in challenge run (unnamed), which downgraded it.");
    // Each fact sits in its own card, under its declaration's name and above the next card.
    const name = await mathlib.locator(".articles-decl-line").boundingBox();
    const facts = await mathlib.locator(".articles-card-detail").boundingBox();
    const next = await ff.boundingBox();
    expect(name && facts && next && facts.y > name.y && facts.y + facts.height <= next.y).toBe(true);
    // The next passage opens with More detail open too: its search's receipt and its re-check.
    await page.locator("#atlr-next").click();
    const absent = panelPassage(page);
    await expect(absent).toHaveAttribute("id", "atlr-pp-91aa02de");
    await expect(absent.locator(".articles-detail")).toHaveAttribute("open", "");
    await expect(absent.locator(".articles-absence-prov")).toBeVisible();
    await expect(absent.locator(".articles-absence-prov li").first()).toContainText("the search receipt lists 4 queries and 2 candidates examined");
    await expect(absent.locator(".articles-prominence")).toHaveCount(0);
    await absent.locator(".articles-detail > summary").click();
    await expect(absent.locator(".articles-absence-prov")).toBeHidden();
    await page.locator("#atlr-next").click();
    await expect(panelPassage(page).locator(".articles-detail")).not.toHaveAttribute("open", "");
    // The card list's passages are the same card, and its More detail works without the reader's script.
    await page.goto(`${WIDGET}?view=cards`);
    const item = page.locator("#p-5b0e44a1");
    await expect(item.locator(".articles-prominence")).toBeHidden();
    // An unfinished proof is a warning, not a detail (fix pass 4, nit 4): it is in the card's
    // head with More detail closed, and the facts line does not say it again.
    const alert = item.locator(".articles-card-head .articles-ps.is-alert");
    await expect(alert).toBeVisible();
    await expect(alert).toHaveText("statement only");
    await expect(alert).toHaveAttribute("title", "Statement only: the proof is not finished");
    await item.locator(".articles-detail > summary").click();
    await expect(item.locator(".articles-prominence")).toHaveText("A supporting passage of the article.");
    await expect(item.locator(".articles-module")).toHaveText(/^TauCeti · TauCeti\.Widget\.Bounds · lines 41–57 · commit 7a3642b$/);
    await expect(item.locator(".articles-ps")).toHaveCount(1);
  });

  test("with a passage selected, the keyboard moves from its title through its card in reading order", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(GIZMO);
    await page.locator('a.atlr-row[data-p="7a01c0de"]').focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("#atlr-pp-h-7a01c0de")).toBeFocused();
    const stops: string[] = [];
    for (let i = 0; i < 10; i++) {
      await page.keyboard.press("Tab");
      stops.push(String(await page.evaluate(`(() => { const a = document.activeElement; return a.tagName.toLowerCase() + ":" + a.textContent.replace(/\\s+/g, " ").trim().slice(0, 24); })()`)));
    }
    expect(stops).toEqual([
      "summary:More detailLess detail",
      "a:View in source ↗ (opens ", "a:LitGraph ↗ (opens Gizmo.", "pre:theorem Gizmo.exists_uni",
      "a:View in source ↗ (opens ", "a:LitGraph ↗ (opens Widget", "pre:theorem WidgetTheory.Giz",
      "a:Sign in to confirm or re", "button:Copy link", "a:Read on Wikipedia ↗",
    ]);
    // Backwards from the title: the nav strip above it, the stepper then the back control (the
    // first passage's "previous" is disabled, so focus passes it by).
    await page.locator("#atlr-pp-h-7a01c0de").focus();
    await page.keyboard.press("Shift+Tab");
    await expect(page.locator("#atlr-next")).toBeFocused();
    await expect(page.locator("#atlr-prev")).toBeDisabled();
    await page.keyboard.press("Shift+Tab");
    await expect(page.locator("#atlr-back")).toBeFocused();
    await expect(page.locator("#atlr-back")).toHaveText("← Lead");
  });

  // The panel is a column beside the article, narrower than the article and foldable
  // away; the choice is a reader's, kept in localStorage (the reader-polish pass).
  test("the passage list is narrower than the article, folds away, and is remembered", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(WIDGET);
    const article = await page.locator("#atlr-main").boundingBox();
    const panel = await page.locator("#atlr-panel").boundingBox();
    expect(article && panel && article.width).toBeGreaterThan(panel!.width * 2);
    const toggle = page.getByRole("button", { name: "Hide the passage list" });
    await toggle.click();
    await expect(page.locator("#atlr-panel")).toBeHidden();
    await expect(page.getByRole("button", { name: "Show the passage list" })).toHaveAttribute("aria-expanded", "false");
    const wide = await page.locator("#atlr-main").boundingBox();
    expect(wide && article && wide.width).toBeGreaterThan(article!.width);
    expect(await page.evaluate(() => {
      const store = Reflect.get(globalThis, "localStorage") as { getItem(key: string): string | null };
      return store.getItem("wl-atlr-panel");
    })).toBe("closed");
    // It stays folded on the next page, and selecting a passage brings it back,
    // because that is where the passage's cards are.
    await page.goto(WIDGET);
    await expect(page.locator("#atlr-panel")).toBeHidden();
    await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').click();
    await expect(page.locator("#atlr-panel")).toBeVisible();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-3fa91c07");
    await page.getByRole("button", { name: "Hide the passage list" }).click();
    await page.getByRole("button", { name: "Show the passage list" }).click();
    await expect(page.locator("#atlr-panel")).toBeVisible();
    expect(await page.evaluate(() => {
      const store = Reflect.get(globalThis, "localStorage") as { getItem(key: string): string | null };
      return store.getItem("wl-atlr-panel");
    })).toBe("open");
  });

  // A row of the list is a status mark, a one-line excerpt and its lead declaration (the
  // declutter pass of 2026-12-09). The excerpt is clamped to one line, which the browser cuts
  // at the end of the line with an ellipsis rather than by squeezing words; the whole
  // passage is the row's title, a screen reader reads the row's whole text (the stylesheet
  // only clips it), and a keyboard focus unfolds it in place.
  test("a passage row is one line, carries its words in full, and unfolds on keyboard focus", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(WIDGET);
    // Every row, not only the section in view's.
    await page.locator("#atlr-scope").click();
    const row = page.locator('a.atlr-row[data-p="91aa02de"]');
    // The whole passage is the excerpt's title, not the link's: on the link it was also the
    // link's description, and a screen reader read the passage twice.
    await expect(row.locator(".atlr-row-text")).toHaveAttribute("title", "a widget is balanced if every gadget has equal weight");
    await expect(row).not.toHaveAttribute("title");
    await expect(row).toHaveAccessibleDescription("");
    // An absence's row repeats nothing after its excerpt; its status is the mark's and the
    // screen reader's word, and its scope is the card's.
    await expect(row.locator(".atlr-row-lead")).toHaveCount(0);
    await expect(row).not.toContainText("libraries searched");
    await expect(row).toHaveAccessibleName("Not formalized: a widget is balanced if every gadget has equal weight");
    const style = (selector: string) => page.locator(selector).first().evaluate((node) => {
      const s = (Reflect.get(globalThis, "getComputedStyle") as (e: unknown) => Record<string, string>)(node);
      return { whiteSpace: s.whiteSpace, clamp: s.webkitLineClamp, lineHeight: s.lineHeight };
    });
    const text = 'a.atlr-row[data-p="5b0e44a1"] .atlr-row-text';
    const clamped = await style(text);
    expect(clamped.whiteSpace).not.toBe("nowrap");
    expect(clamped.clamp).toBe("1");
    const line = Number.parseFloat(clamped.lineHeight);
    const before = await page.locator(text).boundingBox();
    expect(before && before.height <= line + 1).toBe(true);
    // The longest row is cut, and its full text is still the row's, for the title and for a
    // screen reader.
    await expect(page.locator(text)).toHaveText(/at most its rank\.$/);
    // Tab to the row: the excerpt unfolds to the whole passage.
    await page.locator('a.atlr-row[data-p="91aa02de"]').focus();
    await page.keyboard.press("Tab");
    await expect(page.locator('a.atlr-row[data-p="5b0e44a1"]')).toBeFocused();
    const open = await page.locator(text).boundingBox();
    expect(open && before && open.height).toBeGreaterThan(before!.height + 1);
    expect((await style(text)).clamp).toBe("none");
  });

  // The one-line clamp never cuts a formula: one that does not fit on the excerpt's line moves
  // whole behind the ellipsis, so the excerpt never reads as if the formula ended early.
  for (const width of [1440, 390]) {
    test(`a passage row's clamp moves a long formula whole behind its ellipsis at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(WIDGET);
      if (width < 720) await page.locator("#atlr-to-panel").click();
      const text = page.locator('a.atlr-row[data-p="3fa91c07"] .atlr-row-text');
      await expect(text).toBeVisible();
      await text.evaluate((node) => {
        const terms = Array.from({ length: 14 }, (_, i) =>
          `<i>a</i><sub>${i + 1}</sub><span class="m-frac"><span class="m-num"><i>x</i></span><span class="m-den">${i + 2}</span></span>`).join(" + ");
        (node as { innerHTML: string }).innerHTML =
          `<span class="articles-sr">Formalized: </span>the sum <span class="articles-math">${terms}</span> converges`;
      });
      // Both boxes in one frame: on a phone the sheet may still be sliding in.
      const fits = await text.evaluate((node) => {
        type Box = { top: number; bottom: number; right: number };
        const el = node as unknown as { getBoundingClientRect(): Box; querySelector(s: string): { getBoundingClientRect(): Box } };
        const box = el.getBoundingClientRect();
        const math = el.querySelector(".articles-math").getBoundingClientRect();
        // Either the whole formula is on the visible line, or none of it is.
        return (math.bottom <= box.bottom + 1 && math.right <= box.right + 1) || math.top >= box.bottom - 1;
      });
      expect(fits).toBe(true);
      await expect(text).toHaveCSS("-webkit-line-clamp", "1");
    });
  }

  test("the keyboard selects, steps and goes back, one stop per passage", async ({ page }) => {
    await page.goto(WIDGET);
    await expect(page.locator("#atlr-article mark.atl[role=button]")).toHaveCount(3);
    const stop = page.locator('#atlr-article mark.atl[data-p="5b0e44a1"][role=button]');
    // The name is the highlight's own words and nothing else — this mark's run of the
    // passage, which a link cuts in three — so a speech-input user can say exactly what
    // they can see (WCAG 2.5.3; the UX audit of 2026-12-02, B11). The status sentence is
    // a DESCRIPTION, read after the words rather than in place of them.
    await expect(stop).toHaveAccessibleName("Moreover, the number of");
    // The words are only the passage's first piece, so the description gives its whole sentence first.
    await expect(stop).toHaveAccessibleDescription(/^Moreover, the number of spanning gadgets of a widget is at most its rank\. Statement only, TauCeti /);
    await expect(stop).not.toHaveAttribute("aria-label", /./);
    // Every passage's description sits outside the article, so the prose reads once.
    await expect(page.locator("#atlr-article #atlr-mark-desc")).toHaveCount(0);
    await expect(page.locator("#atlr-mark-desc span")).toHaveCount(3);
    await stop.focus();
    await page.keyboard.press("Enter");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-5b0e44a1");
    await expect(page.locator("#atlr-pp-h-5b0e44a1")).toBeFocused();
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("ArrowLeft");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-3fa91c07");
    await page.keyboard.press("ArrowRight");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-91aa02de");
    await page.keyboard.press("Escape");
    await expect(page.locator("#atlr-index")).toBeVisible();
    await expect(page.locator('#atlr-article mark.atl[data-p="91aa02de"][role=button]')).toBeFocused();
  });

  test("on a phone a selected definition names the actual passage and wraps within the panel", async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 780 });
    await page.goto(`${WIDGET}#p-91aa02de`);
    const heading = panelPassage(page).locator("h3");
    await expect(heading).toBeVisible();
    await expect(heading).toHaveText("A widget is balanced if every gadget has equal weight");
    expect(await heading.evaluate((h) => h.scrollWidth <= h.clientWidth && h.getBoundingClientRect().right <= h.ownerDocument.documentElement.clientWidth)).toBe(true);
  });

  test("a #p- link opens the reader on its passage, and an unknown one says so", async ({ page }) => {
    await page.goto(`${WIDGET}#p-5b0e44a1`);
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-5b0e44a1");
    const mark = await page.locator("#p-5b0e44a1").boundingBox();
    const header = await page.locator(".wl-header").boundingBox();
    expect(mark && header && mark.y >= header.y + header.height).toBe(true);
    await page.goto(`${WIDGET}#p-00000000`);
    await expect(page.locator("#atlr-missing")).toHaveText("No passage #00000000 on this page; here are its passages.");
    // A passage with no status is set aside, so a link to it finds none either.
    await page.goto(`${WIDGET}#p-0c4d77b1`);
    await expect(page.locator("#atlr-missing")).toHaveText("No passage #0c4d77b1 on this page; here are its passages.");
    await expect(page.locator("#atlr-article")).toContainText("It is conjectured that every balanced widget is the image of a regular one.");
    await expect(page.locator("#atlr-index")).toBeVisible();
    // "Here are its passages" is all of them, not the section the page opened at.
    await expect(page.locator("#atlr-h-index")).toHaveText("Passages");
    await expect(page.locator("#atlr-index a.atlr-row:visible")).toHaveCount(3);
    // The index row of a passage selects it.
    await page.locator('a.atlr-row[data-p="91aa02de"]').click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-91aa02de");
    await expect(page).toHaveURL(new RegExp(`${WIDGET}#p-91aa02de$`));
  });

  // Everything a status is drawn with has one definition, the server's STATUS table, which
  // the page hands the script (STATUS_DATA on <body data-wl-status>). After the script has
  // run, the line the server wrote still says ∅ for "not formalized", the notice inside the
  // card says it too, and so does the peek the script writes itself.
  test("after the script has run, 'not formalized' is ∅ in the counts line, the notice and the peek", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto(WIDGET);
    await expect(page.locator("#articles-counts"))
      .toHaveText("3 passages·✓1 formalized·◐1 statement only·∅1 not formalized");
    await expect(page.locator("#articles-counts")).not.toContainText("✕");
    await page.locator('#atlr-article mark.atl[data-p="91aa02de"]').hover();
    await expect(page.locator("#atlr-peek")).toHaveText("∅ Not formalized · searched 5 libraries");
    await page.locator('#atlr-article mark.atl[data-p="91aa02de"]').click();
    await expect(panelPassage(page).locator(".articles-p-st")).toHaveText("∅Not formalized");
    // The absence notice is marked with the status it states, not with a cross.
    await expect(panelPassage(page).locator(".articles-absence .articles-ico")).toHaveText("∅");
    // The one ✕ the reader still shows is the phone sheet's close icon, which is not a status.
    await expect(page.locator(".articles-absence")).not.toContainText("✕");
    await expect(page.locator("#atlr-close")).toHaveText("✕");
    expect(errors).toEqual([]);
  });

  test("the hover peek names the status and the lead declaration", async ({ page }) => {
    await page.goto(WIDGET);
    await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').hover();
    await expect(page.locator("#atlr-peek")).toBeVisible();
    await expect(page.locator("#atlr-peek")).toHaveText("✓ Formalized · Widget.exists_spanning_gadget +1 · exact match");
    await expect(page.locator('#atlr-article mark.atl[data-p="3fa91c07"]')).toHaveClass(/is-hover/);
    await page.mouse.move(5, 5);
    await expect(page.locator("#atlr-peek")).toBeHidden();
  });

  test("a status filter leaves the other passages as plain text and the stepper among the rest", async ({ page }) => {
    await page.goto(WIDGET);
    // The status filter is the first row of the fold under the title (2026-12-09): the article's
    // head is its title and its counts, and the legend is at the panel's foot.
    const statusChip = page.locator('.articles-key .articles-chip[data-filter="status:not_formalized"]');
    await expect(statusChip).toBeHidden();
    await expect(page.locator(".atlr-head > .articles-key")).toHaveCount(0);
    const fold = page.locator(".atlr-head details.articles-filters");
    await fold.locator("summary").focus();
    await page.keyboard.press("Enter");
    await expect(fold.locator(".articles-strip-row").first().locator(".articles-strip-h")).toHaveText("Status");
    await statusChip.click();
    await expect(statusChip).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("#atlr-filter-text")).toHaveText("Showing 1 of 3 passages: Not formalized.");
    await expect(page.locator("#atlr-article mark.atl.is-off")).toHaveCount(4);
    // The section in view (the lead) has no such passage: the panel says so and points to the one that has.
    await expect(page.locator("a.atlr-row:visible")).toHaveCount(0);
    await expect(page.locator("#atlr-jump")).toContainText("None of them matches the filter.");
    await expect(page.locator("#atlr-jump .atlr-jump-btn")).toHaveText(["Definitions ›"]);
    await page.locator("#atlr-scope").click();
    await expect(page.locator("a.atlr-row:visible")).toHaveCount(1);
    const off = page.locator('#atlr-article mark.atl[data-p="3fa91c07"]');
    // No wash once its transition has run.
    await expect.poll(() => off.evaluate((m) =>
      (Reflect.get(globalThis, "getComputedStyle") as (e: unknown) => { backgroundColor: string })(m).backgroundColor)).toBe("rgba(0, 0, 0, 0)");
    await off.click();
    await expect(page.locator("#atlr-index")).toBeVisible();
    await page.locator('#atlr-article mark.atl[data-p="91aa02de"]').click();
    // The full list is on (above), so the back link names no section and the count does.
    await expectStepper(page, "Definitions · 1 of 1");
    await expect(page.locator("#atlr-back")).toHaveText("← All passages");
    await expect(page.locator("#atlr-next")).toBeDisabled();
    await page.locator("#atlr-back").click();
    await page.getByRole("button", { name: "Show all passages" }).click();
    await expect(page.locator("#atlr-article mark.atl.is-off")).toHaveCount(0);
  });

  test("at 375px the article is the page, a tap opens the bottom sheet, and nothing scrolls sideways", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto(WIDGET);
    const overflow = await page.locator("html").evaluate((root) => root.scrollWidth - root.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    await expect(page.locator("#atlr-fab")).toBeVisible();
    await expect(page.locator("#atlr-panel")).toBeHidden();
    await expectNoSeriousViolations(page);
    await page.locator('#atlr-article mark.atl[data-p="91aa02de"]').click();
    await expect(page.locator("#atlr-panel")).toBeVisible();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-91aa02de");
    const sheet = await page.locator("#atlr-panel").boundingBox();
    expect(sheet && sheet.height < 812 * 0.6 && sheet.y > 812 * 0.4).toBe(true);
    await expectNoSeriousViolations(page);
    await page.getByRole("button", { name: "Close the panel" }).click();
    await expect(page.locator("#atlr-panel")).toBeHidden();
    await page.locator("#atlr-fab").click();
    await expect(page.locator("#atlr-index")).toBeVisible();
    expect(errors).toEqual([]);
  });

  test("jumps stop below the header, a filter stays with its article, formulas use a math font, and the phone sheet keeps the article", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto(WIDGET);
    // Every in-page jump (Wikipedia's [1] and ↑ among them) stops below the sticky header.
    const header = await page.locator(".wl-header").boundingBox();
    const padding = await page.locator("html").evaluate((root) =>
      (Reflect.get(globalThis, "getComputedStyle") as (e: unknown) => { scrollPaddingTop: string })(root).scrollPaddingTop);
    expect(header && Number.parseFloat(padding) >= header.height).toBe(true);
    // The revision's formulas are drawn in a font with a MATH table, with what MathML Core leaves
    // out: \mathbb{R} is U+211D (not a plain R), and \log n has its thin space.
    expect(await page.locator("#atlr-article math").first().evaluate((m) =>
      (Reflect.get(globalThis, "getComputedStyle") as (e: unknown) => { fontFamily: string })(m).fontFamily)).toContain("STIX Two Math");
    await expect(page.locator('#atlr-article mi[mathvariant="double-struck"]')).toHaveText("\u211d");
    const apply = page.locator("#atlr-article mo").filter({ hasText: "\u2061" });
    await expect(apply).toHaveAttribute("rspace", "0.1667em");
    await expect(page.locator("#atlr-article annotation").first()).toHaveText("{\\displaystyle \\mathbb {R} }");
    // A filter is this article's: kept under its page id, never the tab's.
    await page.getByText("More ways to filter", { exact: true }).click();
    await page.locator('.articles-key .articles-chip[data-filter="status:not_formalized"]').click();
    const saved = await page.evaluate(() => {
      const store = Reflect.get(globalThis, "sessionStorage") as { getItem(key: string): string | null };
      return [store.getItem("atlr-filter"), JSON.parse(store.getItem("atlr-filter:1001") ?? "null")?.status];
    });
    expect(saved).toEqual([null, "not_formalized"]);
    await page.getByRole("button", { name: "Show all passages" }).click();
    // On a phone, the sheet leaves the article the screen above it: the site header alone stays,
    // the context strip scrolls away with the text; its button reopens the index from the top. The sheet
    // quotes the passage (2026-12-09): it covers half the screen, so the text is not beside it. The chrome is the header plus the strip (the Ledger
    // restyle, 2026-11-19) — never a second header row.
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto(WIDGET);
    // As in Safari, which does not make up for what changes its height above the text.
    await page.addStyleTag({ content: "html { overflow-anchor: none }" });
    const passage = page.locator('#atlr-article mark.atl[data-p="91aa02de"]');
    await passage.evaluate((node) => (node as unknown as { scrollIntoView(how: object): void }).scrollIntoView({ block: "start" }));
    // How far down the window the chrome covers the text.
    const chrome = async () => Math.max(...await Promise.all([".wl-header", ".wl-ctx"].map(async (bar) => {
      const box = await page.locator(bar).boundingBox();
      return box ? box.y + box.height : 0;
    })));
    const closed = await chrome(), before = (await passage.boundingBox())!.y;
    await passage.click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-91aa02de");
    await expect(page.locator(".wl-ctx")).not.toBeInViewport();
    // Nothing moves under the finger.
    expect(Math.abs((await passage.boundingBox())!.y - before)).toBeLessThanOrEqual(1);
    await expect(panelPassage(page).locator(".atlr-clamp")).toBeVisible();
    await expect(panelPassage(page).locator(".atlr-clamp mark")).toHaveText("a widget is balanced if every gadget has equal weight");
    // The view switch is out of the window with the strip, so the card list's link is in the foot.
    await expect(panelPassage(page).getByRole("link", { name: "Open in card list" })).toBeVisible();
    await expect(panelPassage(page).locator(".articles-absence")).toBeVisible();
    expect(await chrome()).toBeLessThan(closed - 20);
    await page.locator("#atlr-panel").evaluate((panel) => { panel.scrollTop = 200; });
    await page.getByRole("button", { name: "Close the panel" }).click();
    await expect(page.locator(".wl-ctx")).toBeInViewport({ ratio: 1 });
    expect(Math.abs((await passage.boundingBox())!.y - before)).toBeLessThanOrEqual(1);
    await page.locator("#atlr-fab").click();
    await expect(page.locator("#atlr-index")).toBeVisible();
    expect(await page.locator("#atlr-panel").evaluate((panel) => panel.scrollTop)).toBe(0);
    expect(errors).toEqual([]);
  });

  // articlesCsp, as served: the shell's inline scripts run by their hashes and the reader's script
  // from its file, with no violation; a script the page did not ship, inline, as a handler or as
  // another same-origin file, never runs and is reported.
  test("the reader runs under its enforced policy with no violation, and a script the page did not ship never runs", async ({ page }) => {
    const errors = collectPageErrors(page);
    const violations = await watchViolations(page);
    await page.emulateMedia({ colorScheme: "dark" });
    const res = await page.goto(WIDGET);
    expect(res!.headers()["content-security-policy"]).toBe(articlesPolicy(page.url()));
    // The theme bootstrap ran, and articles-reader.js.
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-3fa91c07");
    // The header search ran: it lists WikiLean's articles from /api/articles.
    await page.locator("#wl-search").fill("Test");
    await expect(page.locator("#wl-search-list a").first()).toContainText("Test Article");
    expect(await violations()).toEqual([]);
    expect(errors).toEqual([]);
    await page.evaluate(() => {
      type El = { textContent: string; setAttribute(name: string, value: string): void; click(): void };
      const doc = Reflect.get(globalThis, "document") as {
        createElement(tag: string): El;
        body: { appendChild(node: El): void };
      };
      const script = doc.createElement("script");
      script.textContent = "globalThis.__ran = 'inline'";
      doc.body.appendChild(script);
      const button = doc.createElement("span");
      button.setAttribute("onclick", "globalThis.__ran = 'handler'");
      doc.body.appendChild(button);
      button.click();
    });
    await expect.poll(violations).toEqual(["enforce script-src-elem inline", "enforce script-src-attr inline"]);
    expect(await page.evaluate(() => Reflect.get(globalThis, "__ran"))).toBeUndefined();
    // Another script file of the site, same-origin as the page, is refused too: the policy names
    // the reader's two files, not 'self'.
    await page.evaluate(() => {
      type El = { setAttribute(name: string, value: string): void };
      const doc = Reflect.get(globalThis, "document") as { createElement(tag: string): El; body: { appendChild(node: El): void } };
      const file = doc.createElement("script");
      file.setAttribute("src", "/assets/script.js");
      doc.body.appendChild(file);
    });
    const other = new URL("/assets/script.js", page.url()).href;
    await expect.poll(violations).toEqual(["enforce script-src-elem inline", "enforce script-src-attr inline",
      `enforce script-src-elem ${other}`]);
    // The only errors since are the browser's own notes of the refusals (Chromium and WebKit
    // write "Content Security Policy", Firefox "Content-Security-Policy").
    expect(errors.length).toBeGreaterThan(0);
    expect(errors.filter((error) => !/Content[- ]Security[- ]Policy/.test(error))).toEqual([]);
  });

  // The revision is paint-contained (articles-reader.css): an absolutely positioned element of it with
  // the highest z-index covers the article's own box and nothing of the page around it.
  test("an overlay inside the revision covers neither the header, the panel, the page head nor the footer", async ({ page }) => {
    type Box = { x: number; y: number; width: number; height: number };
    const covered = (box: Box | null) => page.evaluate(([x, y]) => {
      const doc = Reflect.get(globalThis, "document") as {
        elementFromPoint(x: number, y: number): { closest(selector: string): unknown } | null;
      };
      return doc.elementFromPoint(x, y)?.closest("#e2e-overlay") != null;
    }, [box!.x + box!.width / 2, box!.y + Math.min(box!.height / 2, 20)]);
    const inject = () => page.evaluate(() => {
      const doc = Reflect.get(globalThis, "document") as {
        createElement(tag: string): { id: string; setAttribute(name: string, value: string): void };
        querySelector(selector: string): { appendChild(node: unknown): void } | null;
      };
      const overlay = doc.createElement("div");
      overlay.id = "e2e-overlay";
      overlay.setAttribute("style", "position:absolute;top:-3000px;left:-3000px;width:9000px;height:20000px;" +
        "z-index:2147483647;background:#c00");
      doc.querySelector("#atlr-article .mw-parser-output")!.appendChild(overlay);
    });
    await page.goto(WIDGET);
    await expect(page.locator("#atlr-article mark.atl")).toHaveCount(5);
    await inject();
    expect(await covered(await page.locator(".atlr-head h1").boundingBox())).toBe(false);
    expect(await covered(await page.locator(".wl-header").boundingBox())).toBe(false);
    expect(await covered(await page.locator("#atlr-panel").boundingBox())).toBe(false);
    // It is there: the article's own box is under it.
    const hatnote = page.locator("#atlr-article .hatnote");
    await hatnote.scrollIntoViewIfNeeded();
    expect(await covered(await hatnote.boundingBox())).toBe(true);
    // Clipped to the article, it does not make the page 17,000px taller either.
    expect(await page.locator("html").evaluate((root) => root.scrollHeight)).toBeLessThan(8000);
    await page.locator("footer.atlr-foot").scrollIntoViewIfNeeded();
    expect(await covered(await page.locator("footer.atlr-foot").boundingBox())).toBe(false);
    // On a phone, the header and the panel's button stay on top too.
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto(WIDGET);
    await expect(page.locator("#atlr-fab")).toBeVisible();
    await inject();
    expect(await covered(await page.locator(".wl-header").boundingBox())).toBe(false);
    expect(await covered(await page.locator("#atlr-fab").boundingBox())).toBe(false);
  });

  test("the card list is one click away and leads back to each passage in the article", async ({ page }) => {
    await page.goto(WIDGET);
    await page.locator("#atlr-to-cards").click();
    await expect(page).toHaveURL(new RegExp(`${WIDGET}\\?view=cards$`));
    await expect(page.locator(".articles-passages > .articles-passage")).toHaveCount(3);
    await expect(page.locator('.atlr-switch a[aria-current="page"]')).toHaveText("Card list");
    await expectNoSeriousViolations(page);
    await page.locator("#p-5b0e44a1").getByRole("link", { name: "Show in article" }).click();
    await expect(page).toHaveURL(new RegExp(`${WIDGET}#p-5b0e44a1$`));
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-5b0e44a1");
    // From a card-list passage, the switch keeps the passage.
    await page.goto(`${WIDGET}?view=cards#p-91aa02de`);
    await expect(page.locator("#atlr-to-article")).toHaveAttribute("href", `${WIDGET}#p-91aa02de`);
  });

  // Signed out, a passage asks to sign in once, at its foot — not under its pill and again under
  // each of its cards — and the link comes back to the passage. Signed in, the foot is one
  // "Confirm or report…" that opens every card's own Confirm and Report, each beside the
  // declaration it is on (2026-12-09).
  test("signed out a passage asks to sign in once, at its foot; signed in its one control has every card's buttons", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(WIDGET);
    await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').click();
    const shown = panelPassage(page);
    await expect(shown.locator(".articles-card")).toHaveCount(2);
    await expect(shown.getByText(/Sign in to/)).toHaveCount(1);
    const ask = shown.getByRole("link", { name: "Sign in to confirm or report a link" });
    await expect(ask).toHaveAttribute("href", `/login?returnTo=${encodeURIComponent(`${WIDGET}#p-3fa91c07`)}`);
    await expect(shown.locator(".atlr-cta")).toHaveCount(0);
    await expect(shown.getByRole("button", { name: "Confirm" })).toHaveCount(0);
    // At the foot: below the last card, above the panel's own links.
    const lastCard = await shown.locator(".articles-card").last().boundingBox();
    const at = await ask.boundingBox();
    const links = await shown.locator(".atlr-links").boundingBox();
    expect(lastCard && at && links && at.y >= lastCard.y + lastCard.height && at.y < links.y).toBe(true);
    // Signing in comes back to the passage, and its one control is there, closed, at its foot.
    await ask.click();
    await expect(page).toHaveURL(new RegExp(`${WIDGET}#p-3fa91c07$`));
    const signedIn = panelPassage(page);
    await expect(signedIn).toHaveAttribute("id", "atlr-pp-3fa91c07");
    await expect(signedIn.getByText(/Sign in to/)).toHaveCount(0);
    await expect(signedIn.locator(".atlr-cta")).toHaveCount(0);
    const control = signedIn.locator("details.articles-act");
    await expect(control).toHaveCount(1);
    await expect(control.locator("> summary")).toHaveText("Confirm or report…");
    await expect(signedIn.getByRole("button", { name: "Confirm" })).toHaveCount(0);
    // Opened, it has each card's Confirm and Report, unchanged, named by its declaration.
    await control.locator("> summary").click();
    await expect(control.locator(".articles-act-row")).toHaveCount(2);
    await expect(control.locator(".articles-act-name")).toHaveText(["Widget.exists_spanning_gadget", "WidgetTheory.spanning_gadget_exists"]);
    for (const row of await control.locator(".articles-act-row").all()) {
      await expect(row.getByRole("button", { name: "Confirm" })).toHaveCount(1);
      await expect(row.getByRole("button", { name: "Report" })).toHaveCount(1);
      await expect(row.getByRole("button", { name: "Confirm" })).toHaveAttribute("aria-pressed", "false");
    }
    for (const card of await signedIn.locator(".articles-card").all()) await expect(card.getByRole("button")).toHaveCount(0);
  });

  // Fix pass 4 (a gap CHECK3's mutation run found): the server writes each passage's sign-in link
  // with its own #p-… already, so the card list, which the reader's script never rewrites, and
  // a reader with no script come back to the passage too: to the reader's page, which opens on
  // it. Signed out, in the card list.
  test("the card list's sign-in link comes back to its own passage", async ({ page }) => {
    await page.goto(`${WIDGET}?view=cards`);
    const passages = page.locator("#articles-article li.articles-passage, ol.articles-passages > li.articles-passage");
    const count = await passages.count();
    expect(count).toBeGreaterThan(1);
    for (let i = 0; i < count; i++) {
      const item = passages.nth(i);
      const id = (await item.getAttribute("id"))!;
      expect(id).toMatch(/^p-[0-9a-f]{8}$/);
      const ask = item.locator("a.articles-fb-signin");
      await expect(ask).toHaveCount(1);
      await expect(ask).toHaveAttribute("href", `/login?returnTo=${encodeURIComponent(`${WIDGET}#${id}`)}`);
    }
  });

  test("a signed-in reader confirms a location from the panel", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto(`/login?returnTo=${encodeURIComponent(WIDGET)}`);
    await expect(page).toHaveURL(new RegExp(`${WIDGET}$`));
    await page.locator('#atlr-article mark.atl[data-p="3fa91c07"]').click();
    const card = await controlsRow(panelPassage(page), "Widget.exists_spanning_gadget");
    await card.getByRole("button", { name: "Confirm" }).click();
    await expect(card.getByRole("status")).toHaveText("Thanks: you confirmed this link.");
    expect(errors).toEqual([]);
  });
  // ---- a formula taller than its line, inside a highlight (the maintainer's report, 2026-12-10) ----
  //
  // The highlight used to be the mark's own inline box: a band one text line high, with its stroke
  // under that line, so a matrix stood out above and below it and the stroke cut it in half. The
  // Matrix gizmo (test/helpers/articles.ts matrixReaderFiles) holds both shapes Wikipedia writes:
  // an inline displaystyle formula alone in a <dd>, and a display formula, a block. Each is cut out
  // of a screenshot and read pixel by pixel: the rows at the formula's top are washed (none is the
  // bare page), the rows at its foot carry the status's stroke, and no row through its middle does.
  const MATRIX = "/articles/1009/Matrix_gizmo";
  const STATUSES = ["formalized", "statement_only", "partial", "not_formalized", "unchecked"];
  const cssColour = (value: string): [number, number, number] => {
    const v = value.trim();
    const hex = /^#([0-9a-f]{6})$/i.exec(v);
    if (hex) return [0, 2, 4].map((i) => Number.parseInt(hex[1].slice(i, i + 2), 16)) as [number, number, number];
    const mixed = /^color\(srgb ([\d.]+) ([\d.]+) ([\d.]+)\)$/.exec(v);
    if (mixed) return [1, 2, 3].map((i) => Number(mixed[i]) * 255) as [number, number, number];
    const rgb = /rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)/.exec(v);
    if (!rgb) throw new Error(`not a colour: ${v}`);
    return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])];
  };
  const near = (px: number[], c: [number, number, number], d: number) =>
    Math.abs(px[0] - c[0]) + Math.abs(px[1] - c[1]) + Math.abs(px[2] - c[2]) <= d;

  async function measureFormula(page: Page, hex: string, block: boolean) {
    const marks = page.locator(`#atlr-article mark.atl[data-p="${hex}"]`);
    const box = block ? marks.locator(".mwe-math-element-block") : marks.locator("math");
    await box.scrollIntoViewIfNeeded();
    const geo = await box.evaluate((node, isBlock) => {
      const g = globalThis as unknown as { getComputedStyle(e: unknown): { getPropertyValue(p: string): string; backgroundColor: string } };
      const n = node as unknown as { getBoundingClientRect(): { top: number; bottom: number; left: number; right: number }; closest(s: string): unknown };
      const mark = n.closest("mark") as { getClientRects(): ArrayLike<{ top: number; bottom: number }> } & object;
      const article = n.closest("#atlr-article");
      const r = n.getBoundingClientRect();
      const lines = Array.from(mark.getClientRects()).map((x) => [x.top, x.bottom]);
      return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, lines, isBlock,
        st: g.getComputedStyle(mark).getPropertyValue("--st"), ground: g.getComputedStyle(article).backgroundColor };
    }, block);
    // The clip runs to the pixel row the box's foot falls in: with fallback math fonts a formula's box
    // can end part-way through a pixel, and its stroke is painted on that row.
    const top = Math.ceil(geo.top), bottom = Math.ceil(geo.bottom), left = Math.ceil(geo.left) + 2, right = Math.floor(geo.right) - 2;
    const png = await page.screenshot({ clip: { x: left, y: top, width: right - left, height: bottom - top } });
    const img = decodePng(png);
    const row = (y: number) => Array.from({ length: img.width }, (_, x) => img.pixel(x, y));
    const share = (y: number, test: (px: number[]) => boolean) => row(y).filter(test).length / img.width;
    const ground = cssColour(geo.ground), stroke = cssColour(geo.st);
    return {
      geo, img,
      bareTop: Math.max(...[0, 1, 2].map((y) => share(y, (px) => near(px, ground, 6)))),
      strokeFoot: Math.max(...[1, 2, 3, 4].map((d) => share(img.height - d, (px) => near(px, stroke, 90)))),
      // The rows between the formula's top and its foot, past the text's own band, carry no stroke.
      strokeMiddle: Math.max(...Array.from({ length: Math.max(0, img.height - 12) }, (_, i) => share(i + 6, (px) => near(px, stroke, 40)))),
      // The mean colour of the rows between the top and the foot: the wash and the glyphs.
      mean: (() => {
        const sum = [0, 0, 0];
        let n = 0;
        for (let y = 6; y < img.height - 6; y++) for (const px of row(y)) { sum[0] += px[0]; sum[1] += px[1]; sum[2] += px[2]; n++; }
        return sum.map((v) => v / Math.max(n, 1));
      })(),
    };
  }

  for (const [width, scheme] of [[1440, "light"], [1440, "dark"], [390, "light"]] as const) {
    test(`a highlight covers a formula taller than its line, top to bottom, its stroke at the foot, at ${width}px in ${scheme} mode`, async ({ page }) => {
      test.setTimeout(120_000);
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
      await page.goto(MATRIX);
      // The prose either side of the formula keeps the article's line height.
      const lineHeights = await page.locator("#atlr-article p").evaluateAll((ps) => ps.slice(0, 3).map((p) => {
        const g = globalThis as unknown as { getComputedStyle(e: unknown): { lineHeight: string } };
        return g.getComputedStyle(p).lineHeight;
      }));
      expect(new Set(lineHeights).size).toBe(1);
      const prose = page.locator("#atlr-article p", { hasText: "The line after the formula" });
      const proseHeight = (await prose.boundingBox())!.height;
      for (const [hex, block] of [["9a01c0de", false], ["9a02c0de", true]] as const) {
        for (const status of width === 1440 && scheme === "light" ? STATUSES : ["statement_only"]) {
          let unselected: number[] = [];
          for (const selected of [false, true]) {
            await page.locator(`#atlr-article mark.atl[data-p="${hex}"]`).evaluateAll((marks, st) => {
              for (const m of marks) (m as unknown as { setAttribute(a: string, v: string): void }).setAttribute("data-status", st);
            }, status);
            if (selected) await page.locator(`#atlr-article mark.atl[data-p="${hex}"]`).first().click({ position: { x: 4, y: 4 } });
            else await page.mouse.move(1, 1);
            if (selected && width < 600) await page.locator("#atlr-close").click();
            const m = await measureFormula(page, hex, block);
            const label = `${hex} ${status}${selected ? " selected" : ""}`;
            if (!block) {
              // The fixture is what the report showed: the formula stands above and below its text line.
              const band = Math.max(...m.geo.lines.map(([t, b]) => b - t));
              expect(m.geo.bottom - m.geo.top, label).toBeGreaterThan(band + 4);
            }
            expect(m.bareTop, label).toBeLessThan(0.02);
            expect(m.strokeFoot, label).toBeGreaterThan(0.3);
            expect(m.strokeMiddle, label).toBeLessThan(0.3);
            // Selected, the formula's own wash deepens as the text's does: its box is not the
            // unselected one's.
            if (!selected) unselected = m.mean;
            else expect(m.mean.reduce((d, v, i) => d + Math.abs(v - unselected[i]), 0), label).toBeGreaterThan(4);
            if (selected && width > 600) {
              // The margin bar runs from the formula's top to its foot.
              const bar = (await page.locator("#atlr-mbar").boundingBox())!;
              expect(bar.y, label).toBeLessThanOrEqual(m.geo.top + 1);
              expect(bar.y + bar.height, label).toBeGreaterThanOrEqual(m.geo.bottom - 1);
            }
            await page.keyboard.press("Escape");
          }
        }
      }
      expect((await prose.boundingBox())!.height).toBe(proseHeight);
    });
  }

  test("the stroke under a formula with nothing below its line runs under its letters, not through them", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
    await page.goto(MATRIX);
    // The matrix's formula cut down to "u = 1" among words, in the shape Wikipedia writes today: the
    // math element itself, with no wrapper and no TeX inside.
    const mark = page.locator('#atlr-article mark.atl[data-p="9a01c0de"]');
    await mark.evaluate((node) => {
      (node as unknown as { innerHTML: string }).innerHTML = 'so that <math class="mwe-math-element mwe-math-element-inline" '
        + 'xmlns="http://www.w3.org/1998/Math/MathML"><mrow><mi>u</mi><mo>=</mo><mn>1</mn></mrow></math> holds';
    });
    for (const status of STATUSES) {
      const m = await mark.evaluate((node, st) => {
        const g = globalThis as unknown as { getComputedStyle(e: unknown): Record<string, string> };
        type El = { setAttribute(a: string, v: string): void; querySelector(s: string): El; closest(s: string): El; style: Record<string, string>;
          getBoundingClientRect(): { top: number; bottom: number; height: number } };
        const mk = node as unknown as El, math = mk.querySelector("math"), line = mk.closest("dd");
        mk.setAttribute("data-status", st);
        const height = line.getBoundingClientRect().height, box = math.getBoundingClientRect(), text = mk.getBoundingClientRect();
        const foot = Number.parseFloat(g.getComputedStyle(math).paddingBottom);
        // The same line with the formula's box ending at its glyphs again.
        Object.assign(math.style, { paddingBottom: "0", marginBottom: "0" });
        const bare = line.getBoundingClientRect().height;
        Object.assign(math.style, { paddingBottom: "", marginBottom: "" });
        return { height, bare, foot, below: box.bottom - text.bottom };
      }, status);
      // The widest stroke is 3px: it lies in the foot, below the glyphs, and level with the text's own.
      expect(m.foot, status).toBeGreaterThanOrEqual(3);
      expect(Math.abs(m.below), status).toBeLessThanOrEqual(3);
      expect(m.height, status).toBe(m.bare);
    }
  });

  // ---- what real revisions hold and the made-up articles do not ----
  //
  // Each test puts a few such parts, in Wikipedia's own markup with made-up words, at the head of the
  // Matrix gizmo's revision as it is served, and measures what the stylesheet and the script make of them.
  async function withParts(page: Page, parts: string): Promise<void> {
    await page.route(`**${MATRIX}`, async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, body: (await response.text()).replace('<div class="mw-parser-output">', (open) => open + parts) });
    });
    await page.goto(MATRIX);
    await expect(page.locator("#atlr-article mark.atl").first()).toBeVisible();
  }
  const shown = (page: Page, selector: string, pseudo?: string) =>
    page.locator(`#atlr-article ${selector}`).evaluateAll((nodes, part) => nodes.map((node) => {
      const n = node as unknown as { getBoundingClientRect(): { left: number; right: number; top: number; bottom: number };
        getAttribute(name: string): string | null; scrollWidth: number; clientWidth: number; scrollHeight: number; clientHeight: number };
      const s = (globalThis as unknown as { getComputedStyle(e: unknown, p?: string): Record<string, string> }).getComputedStyle(node, part);
      const { left, right, top, bottom } = n.getBoundingClientRect();
      return { left, right, top, bottom, width: right - left, hidden: n.scrollWidth - n.clientWidth, below: n.scrollHeight - n.clientHeight, stop: n.getAttribute("tabindex"),
        float: s.float, display: s.display, overflow: s.overflowX, content: s.content, colour: s.color, weight: s.fontWeight, line: s.textDecorationLine,
        ground: s.backgroundColor, filter: s.filter, wrap: s.whiteSpace, size: Number.parseFloat(s.fontSize), marginBottom: Number.parseFloat(s.marginBottom),
        paddingBottom: Number.parseFloat(s.paddingBottom), borderRight: Number.parseFloat(s.borderRightWidth),
        marginLeft: Number.parseFloat(s.marginLeft), marginRight: Number.parseFloat(s.marginRight), bullet: s.listStyleType };
    }), pseudo);
  const newMath = (block: boolean, body: string) => `<math class="mwe-math-element mwe-math-element-${block ? 'block" display="block' : "inline"}" `
    + `xmlns="http://www.w3.org/1998/Math/MathML"><mrow data-mjx-texclass="ORD"><mstyle displaystyle="true" scriptlevel="0">${body}</mstyle></mrow></math>`;

  test("the dark theme brings Wikipedia's own dark styles, and a box the article paints light keeps dark words", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
    await page.route("https://upload.wikimedia.org/**", (route) => route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"/>' }));
    const drawn = (id: string, size: number, file = "") =>
      `<img id="${id}" alt="" width="${size}" height="${size}" src="${file ? `https://upload.wikimedia.org/wikipedia/commons/${file}` : "data:image/gif;base64,R0lGODlhAQABAAAAACw="}">`;
    await withParts(page, '<p id="plain">Plain words.</p><p id="light" style="background:#ffffcc">Words on light yellow.</p>'
      + '<p id="deep" style="background-color:#223344;color:#eeeeee">Words on deep blue.</p>'
      + '<p>A <span id="navy" style="color:#000080">navy</span> gizmo.</p><p style="background:#ffffcc">A <span id="ink" style="color:#000080">navy</span> gizmo.</p>'
      + '<table class="wikitable"><tbody><tr><td id="yellow" style="background:#ffff66">1</td><td id="pink" bgcolor="#ffcccc">2</td><td id="bare">3</td><th id="head" bgcolor="#e7dcc3">4</th>'
      + '<td id="grey" style="background:gainsboro">5</td><td id="white" bgcolor="#ffffff">6</td></tr></tbody></table>'
      + '<p id="named" style="background:var(--background-color-neutral-subtle, #f8f9fa);color:var(--color-base, #202122)">A box in the colours Wikipedia gives a name.</p>'
      + `<p>${drawn("line-art", 120)} ${drawn("tick", 20)} <span class="skin-invert-image">${drawn("turned", 120)}</span></p>`
      // Black lines on no ground: small drawings, and pieces of diagrams that Wikipedia does not mark for the dark theme.
      + `<p>${drawn("small", 50, "a/ab/Truncated_gizmo_graph.png")} ${drawn("piece", 9, "a/ab/Dyn-node.png")}</p>`
      + `<table class="wikitable"><tbody><tr><td id="lit" style="background:#ffff66"><span class="skin-invert-image">${drawn("unturned", 9, "a/ab/CDel_node.png")}</span></td></tr></tbody></table>`);
    const mean = (value: string) => cssColour(value).reduce((sum, v) => sum + v, 0) / 3;
    const brightness = async (id: string) => mean((await shown(page, id))[0].colour);
    const root = page.locator("html"), night = /(^| )skin-theme-clientpref-night( |$)/;
    await expect(root).not.toHaveClass(night);
    expect(await brightness("#plain")).toBeLessThan(90);
    await page.locator("#wl-theme-toggle").click();
    await expect(root).toHaveAttribute("data-theme", "dark");
    await expect(root).toHaveClass(night);
    expect(await brightness("#plain")).toBeGreaterThan(165);
    expect(await brightness("#light")).toBeLessThan(90);
    expect(await brightness("#deep")).toBeGreaterThan(165);
    // Navy words: a lighter blue on the dark ground, as they are on a light one.
    expect(await brightness("#navy")).toBeGreaterThan(130);
    expect(await brightness("#ink")).toBeLessThan(60);
    // A cell of a data table keeps the colour the text speaks of; the others stand on the dark ground.
    for (const [id, own] of [["#yellow", "rgb(255, 255, 102)"], ["#pink", "rgb(255, 204, 204)"]]) {
      expect((await shown(page, id))[0].ground, id).toBe(own);
      expect(await brightness(id), id).toBeLessThan(90);
    }
    const [bare] = await shown(page, "#bare");
    expect(mean(bare.colour)).toBeGreaterThan(165);
    for (const id of ["#head", "#white"]) expect((await shown(page, id))[0].ground, id).toBe(bare.ground);
    // Light grey is shading: a tone of the dark page, with its light words.
    const [grey] = await shown(page, "#grey");
    expect(grey.ground).not.toBe(bare.ground);
    expect(mean(grey.ground)).toBeLessThan(90);
    expect(mean(grey.colour)).toBeGreaterThan(165);
    // Wikipedia's names for its colours stand for this page's.
    expect(mean((await shown(page, "#named"))[0].ground)).toBeLessThan(90);
    expect(await brightness("#named")).toBeGreaterThan(165);
    // A picture stands on a light ground, a little dimmed; one Wikipedia marks for it is inverted; an icon stays.
    expect((await shown(page, "#line-art"))[0]).toMatchObject({ ground: "rgb(255, 255, 255)", filter: "brightness(0.8)" });
    expect((await shown(page, "#turned"))[0].filter).toMatch(/^invert\(1\)/);
    expect((await shown(page, "#tick"))[0].filter).toBe("none");
    expect((await shown(page, "#small"))[0]).toMatchObject({ ground: "rgb(255, 255, 255)", filter: "brightness(0.8)" });
    expect((await shown(page, "#piece"))[0].filter).toMatch(/^invert\(1\)/);
    // In a cell that stays light, it is black as ever.
    expect((await shown(page, "#unturned"))[0].filter).toBe("none");
    await page.locator("#wl-theme-toggle").click();
    await expect(root).not.toHaveClass(night);
    expect(await brightness("#plain")).toBeLessThan(90);
    expect(await brightness("#navy")).toBeLessThan(60);
    // In the light theme every cell is as the article has it.
    for (const [id, own] of [["#yellow", "rgb(255, 255, 102)"], ["#grey", "rgb(220, 220, 220)"], ["#white", "rgb(255, 255, 255)"]]) expect((await shown(page, id))[0].ground, id).toBe(own);
  });

  for (const width of [1440, 390]) {
    test(`what is wider than the article scrolls in its own box, and nothing narrower does, at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      const cells = (n: number, last: string) => `<tbody><tr>${"<td>a&nbsp;row&nbsp;of&nbsp;gizmo&nbsp;weights</td>".repeat(n)}<td id="${last}">`
        + `${newMath(false, "<mi>u</mi><mo>+</mo><mi>v</mi><mo>=</mo><mn>1</mn>")}</td></tr></tbody>`;
      const drawing = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Gizmo_plot.svg";
      await page.route(drawing, (route) => route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="250" height="100"/>' }));
      const plot = `<td><figure typeof="mw:File"><img id="plot" alt="A plot" width="250" height="100" src="${drawing}"></figure></td>`;
      const long = `<p><mark class="atl" data-p="0" data-status="formalized"><span id="long" class="mwe-math-element mwe-math-element-inline"><math xmlns="http://www.w3.org/1998/Math/MathML"><mrow>${"<mi>u</mi><mo>+</mo>".repeat(60)}<mi>v</mi></mrow></math></span></mark></p>`;
      // The newer format's math element is its own box, which Safari does not scroll: the script puts one around it.
      const sum = `${"<mi>u</mi><mo>+</mo>".repeat(60)}<mi>v</mi>`;
      const newer = `<p id="newer">${newMath(false, sum)}</p><p id="newer-block">${newMath(true, sum)}</p>`;
      // A row of pictures that Wikipedia gives a width of its own, which no part of the row can go below.
      const trio = '<div class="thumb tmulti floatright"><div class="thumbinner multiimageinner" id="trio" style="width:1900px;max-width:1900px">'
        + '<div class="trow" style="display:flex;width:1880px">Three pictures side by side</div></div></div>';
      const inner = `<td><table id="inner">${cells(1, "within")}</table></td>`;
      // One that hangs out at the left only has to come in, and has nothing to scroll to.
      const hung = '<table id="hung" style="margin-left:-90px"><tbody><tr><td>Hung out</td></tr></tbody></table>';
      const equation = `<div class="equation-box" id="equation" style="display:table;margin:0">${newMath(false, sum)}</div>`;
      await withParts(page, `${long}${newer}${trio}${hung}${equation}<table id="wide" style="width:200px">${cells(12, "end").replace("</td>", `</td>${plot}`).replace("</tr>", `${inner}</tr>`)}</table><table id="narrow">${cells(1, "near")}</table>`);
      const [article] = await shown(page, ".mw-parser-output");
      const [wide] = await shown(page, "#wide"), [narrow] = await shown(page, "#narrow");
      expect(wide).toMatchObject({ overflow: "auto", stop: "0" });
      expect(wide.hidden).toBeGreaterThan(100);
      expect(wide.right).toBeLessThanOrEqual(article.right + 1);
      expect(wide.width).toBeGreaterThan(article.width - 2);
      // A table in one of its cells is reached by scrolling it, and gets no box of its own.
      expect((await shown(page, "#inner"))[0]).toMatchObject({ stop: null, ...(width > 767 && { overflow: "visible" }) });
      const [hanging] = await shown(page, "#hung"), [equals] = await shown(page, "#equation");
      expect(hanging.left).toBeGreaterThanOrEqual(article.left - 1);
      expect(hanging.stop).toBeNull();
      expect(equals).toMatchObject({ overflow: "auto", stop: "0" });
      expect(equals.right).toBeLessThanOrEqual(article.right + 1);
      expect((await shown(page, "#equation .mwe-math-element-inline"))[0].stop).toBeNull();
      // A picture among wide cells is not squeezed to a strip of itself.
      expect((await shown(page, "#plot"))[0].width).toBeGreaterThanOrEqual(149);
      expect(narrow).toMatchObject({ stop: null });
      expect(narrow.hidden).toBeLessThanOrEqual(1);
      // A highlighted formula that scrolls keeps the status's stroke, at its foot, inside its box.
      expect((await shown(page, "#long"))[0]).toMatchObject({ overflow: "auto", stop: "0" });
      expect((await shown(page, "#long math"))[0].bottom).toBeLessThanOrEqual((await shown(page, "#long"))[0].bottom + 0.5);
      expect((await shown(page, "#long math"))[0].marginBottom).toBe(0);
      for (const [id, kind] of [["#newer", "inline"], ["#newer-block", "block"]]) {
        await expect(page.locator(`#atlr-article ${id} math.mwe-math-element-${kind}`)).toHaveCount(0);
        const [box] = await shown(page, `${id} span.mwe-math-element-${kind}`);
        expect(box, id).toMatchObject({ overflow: "auto", stop: "0" });
        expect(box.hidden, id).toBeGreaterThan(100);
        expect(box.right, id).toBeLessThanOrEqual(article.right + 1);
      }
      const [row] = await shown(page, "#trio");
      expect(row).toMatchObject({ overflow: "auto", stop: "0" });
      expect(row.left).toBeGreaterThanOrEqual(article.left - 1);
      expect(row.right).toBeLessThanOrEqual(article.right + 1);
      // The formula in the last cell is reached by scrolling the table, and has no box of its own to scroll.
      const [formula] = await shown(page, "#end math");
      expect(formula).toMatchObject({ stop: null });
      expect(formula.overflow).not.toBe("auto");
      await page.locator("#wide").focus();
      await page.locator("#wide").evaluate((node) => { (node as unknown as { scrollLeft: number }).scrollLeft = 99_999; });
      const [end] = await shown(page, "#end"), [last] = await shown(page, "#inner");
      expect(end.right).toBeLessThanOrEqual(wide.right + 1);
      expect(last.right).toBeLessThanOrEqual(wide.right + 1);
      // The page itself never scrolls sideways.
      expect(await page.locator("html").evaluate((root) => root.scrollWidth)).toBeLessThanOrEqual(width);
    });
  }

  test("a picture that does not load leaves its words in its own box, and an icon keeps its place in the line", async ({ page }) => {
    const picture = (w: number, h: number, alt = "") =>
      `<img width="${w}" height="${h}"${alt && ` alt="${alt}"`} src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Gone.svg">`;
    await page.route("https://upload.wikimedia.org/**", (route) => route.abort());
    await withParts(page, `<p id="row">The diagram ${picture(6, 23).repeat(9)} is one: ${picture(13, 13, "Yes")}</p><p id="big">${picture(240, 120, "A plot of the gizmo")}</p>`
      + `<table><tbody><tr><td style="width:20px"><span id="diagram" style="display:inline-block;">${`<span typeof="mw:File"><span>${picture(13, 23)}</span></span>`.repeat(5)}</span></td></tr></tbody></table>`);
    // In a cell with less room than the diagram needs, too.
    const nodes = await shown(page, "#diagram .atlr-img-alt");
    expect(nodes).toHaveLength(5);
    expect(new Set(nodes.map((node) => node.top)).size).toBe(1);
    await expect(page.locator("#atlr-article #row .atlr-img-alt")).toHaveCount(10);
    const icons = await shown(page, "#row .atlr-img-alt"), [big] = await shown(page, "#big .atlr-img-alt");
    // Nine nodes of one diagram: side by side in one line, each the size of its picture.
    for (const [i, icon] of icons.slice(0, 9).entries()) {
      expect([icon.width, icon.bottom - icon.top, icon.top]).toEqual([6, 23, icons[0].top]);
      if (i) expect(icon.left).toBeGreaterThanOrEqual(icons[i - 1].right - 0.5);
    }
    await expect(page.locator("#atlr-article #row")).toHaveText(/^The diagram\s+is one: Yes$/);
    expect([big.width, big.bottom - big.top]).toEqual([240, 120]);
    await expect(page.locator("#atlr-article #big")).toHaveText("A plot of the gizmo");
  });

  test("a picture's words take its room to the pixel, in a line, in a table that shrinks it and in a gallery", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route("https://upload.wikimedia.org/**", (route) => route.request().url().includes("Gone") ? route.abort()
      : route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="150"/>' }));
    const parts = (kind: string) => {
      const picture = (alt: string) => `<img width="200" height="150" alt="${alt}" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/${kind}.svg">`;
      return `<p id="${kind}-line">Beside ${picture("A")} words.</p><table class="wikitable" id="${kind}-table"><tbody><tr><td>${picture("θ")}<br>One</td><td>${picture("A gizmo seen from its side")}<br>Two gizmos</td></tr></tbody></table>`
        + `<table class="wikitable" id="${kind}-narrow"><tbody><tr>${`<td>${picture("Gizmotronicalityofthesecondkind")}</td>`.repeat(3)}</tr></tbody></table>`
        + `<ul class="gallery" id="${kind}-gallery"><li class="gallerybox" style="width:235px"><div class="thumb" style="width:230px;height:170px"><span>${picture("θ")}</span></div><div class="gallerytext">Three</div></li></ul>`;
    };
    await withParts(page, parts("Here") + parts("Gone"));
    await expect(page.locator("#atlr-article .atlr-img-alt")).toHaveCount(7);
    await expect.poll(() => page.evaluate(`[...document.querySelectorAll('#atlr-article img[src*="Here"]')].every((it) => it.complete && it.naturalWidth)`)).toBe(true);
    for (const part of ["line", "table", "table td", "narrow", "narrow td", "gallery .thumb", "gallery .thumb > span"]) {
      const [here, gone] = [await shown(page, `#Here-${part}`), await shown(page, `#Gone-${part}`)];
      expect(gone, part).toHaveLength(here.length);
      for (const [i, it] of here.entries()) {
        expect(Math.abs(gone[i].width - it.width), part).toBeLessThanOrEqual(1);
        expect(Math.abs((gone[i].bottom - gone[i].top) - (it.bottom - it.top)), part).toBeLessThanOrEqual(1);
      }
    }
  });

  test("on a phone no box stands beside the words, and the lists of other articles Wikipedia hides there are hidden", async ({ page }) => {
    const parts = '<table class="infobox" id="box" style="float:right;width:22em"><tbody><tr><td>What a gizmo weighs</td></tr></tbody></table>'
      + '<div class="floatleft" id="aside" style="width:200px">Set aside</div><table class="sidebar nomobile" id="side"><tbody><tr><td>More gizmos</td></tr></tbody></table>'
      + `<p id="beside">${"The words of the article run beside a box only where there is room for both. ".repeat(4)}</p>`
      + '<p><span id="line" style="white-space:nowrap">A gizmo that weighs as much as every other gizmo of its size</span> or <span class="nowrap" id="kept">x = 1</span></p>'
      + '<style>@media(min-width:420px){.mw-parser-output .texhtml{white-space:nowrap}}</style><p><span class="texhtml" id="texhtml">gcd(u, v, w) = gcd(u, gcd(v, w)) = gcd(gcd(u, v), w) = gcd(gcd(u, w), v)</span></p>'
      + '<div class="mw-stack" id="stack" style="width:700px">Two gizmos, one on the other</div>'
      + '<table><tbody><tr><td style="width:220px"><figure typeof="mw:File/Thumb" id="celled"><a><img alt="" width="180" height="40" src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a><figcaption>A gizmo</figcaption></figure></td></tr></tbody></table>';
    await page.setViewportSize({ width: 390, height: 844 });
    await withParts(page, parts);
    const [article] = await shown(page, ".mw-parser-output"), [words] = await shown(page, "#beside");
    for (const id of ["#box", "#aside"]) {
      const [box] = await shown(page, id);
      expect(box.float, id).toBe("none");
      expect(box.bottom, id).toBeLessThanOrEqual(words.top + 1);
      expect(box.right, id).toBeLessThanOrEqual(article.right + 1);
    }
    expect((await shown(page, "#side"))[0].display).toBe("none");
    for (const id of ["#line", "#stack"]) expect((await shown(page, id))[0].right, id).toBeLessThanOrEqual(article.right + 1);
    // On a large phone Wikipedia's style keeps a formula written as text on one line, wider than the screen.
    await page.setViewportSize({ width: 430, height: 932 });
    expect((await shown(page, "#texhtml"))[0].right).toBeLessThanOrEqual((await shown(page, ".mw-parser-output"))[0].right + 1);
    await page.setViewportSize({ width: 1440, height: 900 });
    expect((await shown(page, "#kept"))[0].wrap).toBe("nowrap");
    // A framed picture in a cell has the cell's room, not a part of it.
    expect((await shown(page, "#celled"))[0].width).toBeGreaterThan(150);
    expect((await shown(page, "#box"))[0].float).toBe("right");
    expect((await shown(page, "#aside"))[0].float).toBe("left");
    expect((await shown(page, "#side"))[0].display).not.toBe("none");
  });

  test("on a tablet a framed picture stands beside a box that floats, and not under it", async ({ page }) => {
    await page.setViewportSize({ width: 800, height: 1000 });
    await withParts(page, '<table class="infobox" id="box" style="float:right;width:300px;height:400px"><tbody><tr><td>What a gizmo weighs</td></tr></tbody></table>'
      + '<figure id="frame" class="mw-default-size mw-halign-left" typeof="mw:File/Thumb"><a href="https://en.wikipedia.org/wiki/File:Gizmo.png"><img alt="A gizmo" width="250" height="250" src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a>'
      + "<figcaption>A gizmo, seen from the side on which its weight is given</figcaption></figure>");
    const [box] = await shown(page, "#box"), [frame] = await shown(page, "#frame");
    expect(frame.top).toBeLessThan(box.bottom);
    expect(frame.right).toBeLessThanOrEqual(box.left + 1);
    expect(frame.right - frame.left).toBeGreaterThan(250);
  });

  test("a box stands beside the words where both have room, and above them where the words would be a strip", async ({ page }) => {
    const words = (id: string) => `<p id="${id}">${"The words of the article run beside a box only where there is room for both. ".repeat(3)}</p>`;
    const box = (id: string, kind: string, width: number) => `<div class="${kind}" id="${id}" style="width:${width}px;height:120px">A gizmo</div>`;
    const beside = async (id: string, side: string) => {
      const [it] = await shown(page, `#${id}`), [text] = await shown(page, `#by-${id}`);
      expect(it.float, id).toBe(side);
      expect(text.top, id).toBeLessThan(it.bottom - 60);
    };
    const above = async (id: string) => {
      const [it] = await shown(page, `#${id}`), [text] = await shown(page, `#by-${id}`);
      expect(it.float, id).toBe("none");
      expect(text.top, id).toBeGreaterThanOrEqual(it.bottom - 1);
    };
    await page.setViewportSize({ width: 1440, height: 900 });
    await withParts(page, [box("small", "floatright", 200) + words("by-small"), box("half", "tright", 440) + words("by-half"),
      box("broad", "thumb tmulti floatright", 600) + words("by-broad"),
      // One on each side has room alone; both at once have not. The later one gives way.
      box("left", "floatleft", 320) + box("right", "floatright", 320) + words("by-right"),
      // What floats inside a box, or in a cell, is that box's own affair.
      `<div class="floatright" id="outer" style="width:400px;height:120px">${box("inner", "floatleft", 300)}</div>${words("by-outer")}`,
      `<table style="width:100%"><tbody><tr><td>${box("celled", "floatright", 560)}Words in the cell</td></tr></tbody></table>`].join('<div style="clear:both"></div>'));
    await beside("small", "right");
    await beside("half", "right");
    await beside("outer", "right");
    await above("broad");
    await above("right");
    for (const [id, side] of [["#left", "left"], ["#inner", "left"], ["#celled", "right"]]) expect((await shown(page, id))[0].float, id).toBe(side);
    // In a narrower column the half is too much, and in the wider one it goes back beside the words.
    await page.setViewportSize({ width: 1024, height: 900 });
    await expect(page.locator("#half")).toHaveCSS("float", "none");
    await above("half");
    await beside("small", "right");
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(page.locator("#half")).toHaveCSS("float", "right");
    await beside("half", "right");
  });

  for (const width of [1440, 800, 390]) {
    test(`a table is as large as its cells need, whatever size the article gives it, at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      const cells = `<tbody>${`<tr>${"<td>a&nbsp;gizmo's&nbsp;weight</td>".repeat(2)}</tr>`.repeat(3)}</tbody>`;
      await withParts(page, `<table id="attribute" width="90">${cells}</table><table id="style" style="width:90px;height:40px">${cells}</table>`
        + `<table id="broader" style="width:90px;height:40px"><tbody>${`<tr>${"<td>a&nbsp;gizmo's&nbsp;weight</td>".repeat(12)}</tr>`.repeat(3)}</tbody></table>`);
      for (const id of ["#attribute", "#style"]) {
        const [table] = await shown(page, id);
        expect(table.width, id).toBeGreaterThan(180);
        expect(table.hidden, id).toBeLessThanOrEqual(1);
        expect(table.below, id).toBeLessThanOrEqual(1);
      }
      // One wider than the column scrolls sideways, and hides no row.
      const [broader] = await shown(page, "#broader");
      expect(broader.hidden).toBeGreaterThan(100);
      expect(broader.bottom - broader.top).toBeGreaterThan(75);
    });
  }

  test("without scripts a formula on its own line is centred, and a wide table scrolls on a tablet", async ({ browser, baseURL }) => {
    const page = await browser.newPage({ javaScriptEnabled: false, baseURL, viewport: { width: 800, height: 1000 } });
    await withParts(page, `<p id="own">${newMath(true, "<mi>u</mi><mo>=</mo><mn>1</mn>")}</p><table id="wide"><tbody><tr>${"<td>a&nbsp;row&nbsp;of&nbsp;gizmo&nbsp;weights</td>".repeat(6)}</tr></tbody></table>`);
    const [article] = await shown(page, ".mw-parser-output"), [row] = await shown(page, "#own mstyle"), [wide] = await shown(page, "#wide");
    expect(Math.abs((row.left - article.left) - (article.right - row.right))).toBeLessThanOrEqual(3);
    expect(row.left - article.left).toBeGreaterThan(100);
    expect(wide.overflow).toBe("auto");
    expect(wide.right).toBeLessThanOrEqual(article.right + 1);
    await page.close();
  });

  test("a formula in Wikipedia's newer format is centred, its columns aligned, its rows and signs spaced as in TeX", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const row = (left: string, right: string, gap = "") => `<mtr><mtd${gap} class="mwe-math-columnalign-r"><mrow class="l">${left}</mrow></mtd>`
      + `<mtd${gap} class="mwe-math-columnalign-l"><mrow class="r"><mo stretchy="false">=</mo>${right}</mrow></mtd></mtr>`;
    const pair = (gap = "") => '<mtable class="mwe-math-columnspacing-0em-2em" displaystyle="true">'
      + `${row("<mi>u</mi>", "<mi>v</mi>", gap)}${row("<mi>u</mi><mo>+</mo><mi>v</mi><mo>+</mo><mi>w</mi>", "<mi>v</mi><mo>+</mo><mn>12345</mn>")}</mtable>`;
    const cells = (first: string) => `<mtr><mtd${first}><mn>1</mn></mtd><mtd><mn>2</mn></mtd></mtr>`;
    await withParts(page, `<p id="pair">${newMath(true, pair())}</p><p id="gap">${newMath(true, pair(' style="padding-bottom: 2em;"'))}</p>`
      + `<p id="bars">${newMath(false, '<mo stretchy="false">|</mo><mi>u</mi><mo stretchy="false">|</mo><mspace width="-0.167em"></mspace><mi>v</mi><mrow data-mjx-texclass="ORD"><mo>/</mo></mrow><mi>w</mi>')}</p>`
      + `<p id="split">${newMath(false, `<mtable class="mwe-math-matrix">${cells(' class="mwe-math-matrix-right"')}</mtable><mtable class="mwe-math-smallmatrix">${cells("")}</mtable>`)}</p>`
      + `<table id="middle" class="wikitable"><tbody><tr align="center"><td>${newMath(false, "<mfrac><mrow><mi>n</mi><mo>+</mo><mn>1</mn></mrow><mn>2</mn></mfrac>")}</td></tr></tbody></table>`);
    const [block] = await shown(page, "#pair math"), [table] = await shown(page, "#pair mtable");
    expect(Math.abs((table.left - block.left) - (block.right - table.right))).toBeLessThanOrEqual(2);
    expect(table.left - block.left).toBeGreaterThan(50);
    const left = await shown(page, "#pair mrow.l"), right = await shown(page, "#pair mrow.r");
    expect(Math.abs(left[0].right - left[1].right)).toBeLessThanOrEqual(1);
    expect(left[0].left - left[1].left).toBeGreaterThan(10);
    expect(Math.abs(right[0].left - right[1].left)).toBeLessThanOrEqual(1);
    // The alignment of a formula's cell, and of the table's cell round a formula, is not handed on to what is in it: Safari would pull the letters apart by it.
    for (const id of ["#pair", "#middle"]) expect(new Set(await page.locator(`#atlr-article ${id} mrow`).evaluateAll((nodes) => nodes.map((node) =>
      (globalThis as unknown as { getComputedStyle(e: unknown): { textAlign: string } }).getComputedStyle(node).textAlign))), id).toEqual(new Set(["start"]));
    // The aligned pair is one formula: nothing but the sign's own space stands between its columns.
    expect(right[1].left - left[1].right).toBeLessThanOrEqual(2);
    // The gap TeX writes as \\[1.5em] is in the cells of the row above it.
    const apart = async (id: string) => { const rows = await shown(page, `${id} mrow.l`); return rows[1].top - rows[0].top; };
    expect(await apart("#gap") - await apart("#pair")).toBeGreaterThan(15);
    // A bar round a letter is a fence, and a braced / a letter among letters, with no operator's space on either side; \! pulls its neighbours together.
    const bars = page.locator("#atlr-article #bars mo");
    for (const side of ["lspace", "rspace"]) expect(await bars.evaluateAll((nodes, name) => nodes.map((node) => node.getAttribute(name)), side), side).toEqual(["0px", "0px", "0px"]);
    const [space] = await shown(page, "#bars mspace");
    expect(space.marginLeft + space.marginRight).toBeLessThan(-1);
    // The line that parts a matrix, and a small matrix's smaller entries.
    const [parted, plain, small] = await shown(page, "#split mtd").then(([a, b, c]) => [a, b, c]);
    expect(parted.borderRight).toBeGreaterThan(0.5);
    expect(plain.borderRight).toBe(0);
    expect(small.size).toBeLessThan(plain.size * 0.85);
    // The foot that keeps a deep formula's ink inside its box.
    expect((await shown(page, "#pair .mwe-math-element-block"))[0].paddingBottom).toBeGreaterThan(2);
  });

  test("a formula in Wikipedia's older format has its rows meet at the sign, too", async ({ page }) => {
    const row = (left: string, right: string) => `<mtr><mtd>${left}</mtd><mtd><mi></mi><mo>=</mo>${right}</mtd></mtr>`;
    await withParts(page, '<p id="older"><span class="mwe-math-element mwe-math-element-block"><span class="mwe-math-mathml-display mwe-math-mathml-a11y">'
      + '<math display="block" xmlns="http://www.w3.org/1998/Math/MathML"><semantics><mrow class="MJX-TeXAtom-ORD"><mstyle displaystyle="true" scriptlevel="0">'
      + '<mtable columnalign="right left" columnspacing="0em 2em" rowspacing="3pt" displaystyle="true">'
      + `${row("<mi>u</mi><mo>+</mo><mi>v</mi><mo>+</mo><mi>w</mi>", "<mn>1</mn>")}${row("<msub><mi>u</mi><mn>1</mn></msub>", "<mn>12345</mn>")}</mtable>`
      + '</mstyle></mrow><annotation encoding="application/x-tex">u+v+w</annotation></semantics></math></span></span></p>');
    const left = await shown(page, "#older mtd:first-child > :last-child"), signs = await shown(page, "#older mtd:last-child > mo");
    expect(Math.abs(left[0].right - left[1].right)).toBeLessThanOrEqual(1);
    expect(Math.abs(signs[0].left - signs[1].left)).toBeLessThanOrEqual(1);
  });

  test("a sign after dots, the word mod, a determinant's bars and an operator's name have TeX's space beside them", async ({ page }) => {
    const cells = (a: string, b: string) => `<mtr><mtd><mi>${a}</mi></mtd><mtd><mi>${b}</mi></mtd></mtr>`;
    // (One with nothing in it, first of all, must not keep the script from the rest.)
    await withParts(page, `<p>${newMath(false, "<munder></munder><mover></mover>")}</p><p id="dots">${newMath(false, "<mi>a</mi><mo>+</mo><mo>⋯</mo><mo>+</mo><mi>b</mi><mo>=</mo><mi>n</mi><mo>!</mo><mo>−</mo><mn>1</mn>")}</p>`
      + `<p id="prefix">${newMath(false, '<mo stretchy="false">(</mo><mo>−</mo><mn>1</mn><mo stretchy="false">)</mo>')}</p>`
      + `<p id="mod">${newMath(false, '<mi>a</mi><mrow data-mjx-texclass="ORD"><mo lspace="thickmathspace" rspace="thickmathspace">mod</mo></mrow><mi>n</mi>')}</p>`
      + `<p id="det">${newMath(false, `<mrow data-mjx-texclass="INNER"><mo data-mjx-texclass="OPEN">|</mo><mtable>${cells("a", "b")}${cells("c", "d")}</mtable><mo data-mjx-texclass="CLOSE">|</mo></mrow>`)}</p>`
      + `<p id="name">${newMath(false, '<munder><mi data-mjx-texclass="OP">colim</mi><mi>i</mi></munder><msub><mi>F</mi><mi>i</mi></msub>')}</p>`
      + `<p id="tight">${newMath(false, '<mi>P</mi><mspace width="-0.167em"></mspace><mrow><mo>(</mo><mi>x</mi><mo>)</mo></mrow><mo>=</mo><mo>(</mo><mspace width="-0.167em"></mspace><mo>(</mo><mi>i</mi><mspace width="-0.167em"></mspace><mi>j</mi>')}</p>`);
    const spaces = (id: string) => page.locator(`#atlr-article ${id} mo`).evaluateAll((nodes) => nodes.map((node) => node.getAttribute("lspace")));
    // Between two terms, after dots or a factorial as after a letter; before a number in brackets it is the number's own.
    expect(await spaces("#dots")).toEqual([null, null, null, null, null, null]);
    expect((await spaces("#prefix"))[1]).toBe("0px");
    expect(await spaces("#mod")).toEqual(["0.2778em"]);
    const [open, close] = await shown(page, "#det mo"), [first, second] = await shown(page, "#det mtd mi");
    expect(first.left - open.right).toBeGreaterThan(2.5);
    expect(close.left - second.right).toBeGreaterThan(2.5);
    const [name] = await shown(page, "#name munder"), [letter] = await shown(page, "#name msub");
    expect(letter.left - name.right).toBeGreaterThan(1.5);
    // \! before a bracket takes back a space that is not there; between two brackets or two letters it counts.
    expect(await page.locator("#atlr-article #tight mspace").evaluateAll((nodes) => nodes.map((node) => node.getAttribute("style")))).toEqual([null, "margin-inline-end: -0.167em;", "margin-inline-end: -0.167em;"]);
  });

  test("the stroke under an exponent runs level with the one under its letter", async ({ page }) => {
    const mark = (body: string) => `<mark class="atl" data-p="9a01c0de" data-status="not_formalized">${body}</mark>`;
    await withParts(page, `<p id="power"><i>${mark("x")}</i><sup>${mark("2")}</sup>${mark(" + 32")}<i>${mark("y")}</i><sup><i>${mark("n")}</i></sup></p>`);
    const strokes = (await shown(page, "#power mark.atl")).map((it) => it.bottom);
    expect(strokes).toHaveLength(5);
    expect(Math.max(...strokes) - Math.min(...strokes)).toBeLessThanOrEqual(2);
  });

  test("a formula that a box beside it would cut off stands below the box, if that is near", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const sum = newMath(true, Array(24).fill("<mi>u</mi>").join("<mo>+</mo>"));
    const box = (id: string, height: number) => `<table class="infobox" id="${id}" style="float:right;clear:both;width:300px;height:${height}px"><tbody><tr><td>What a gizmo weighs</td></tr></tbody></table>`;
    await withParts(page, `${box("near", 160)}<p>The weights add up:</p><p id="by-near">${sum}</p><div style="clear:both"></div>${box("far", 700)}<p>The weights add up:</p><p id="by-far">${sum}</p><div style="height:3000px"></div>`);
    const [near] = await shown(page, "#near"), [below] = await shown(page, "#by-near .mwe-math-element-block");
    expect(below.top).toBeGreaterThanOrEqual(near.bottom - 1);
    expect(below.hidden).toBeLessThanOrEqual(1);
    // Under a tall box it would leave the column empty for a screen: there it stays, and scrolls.
    const [far] = await shown(page, "#far"), [beside] = await shown(page, "#by-far .mwe-math-element-block");
    expect(beside.top).toBeLessThan(far.top + 200);
    expect(beside.hidden).toBeGreaterThan(10);
    // It is laid out in the same way while both are above the window.
    await page.evaluate("window.scrollTo(0, 1100)");
    await page.setViewportSize({ width: 1160, height: 900 });
    await page.waitForTimeout(300);
    const [above] = await shown(page, "#near"), [still] = await shown(page, "#by-near .mwe-math-element-block");
    expect(above.bottom).toBeLessThan(0);
    expect(still.top).toBeGreaterThanOrEqual(above.bottom - 1);
  });

  test("the lists a side box folds up on Wikipedia are folded, and open at a press; one with a passage in it is open", async ({ page }) => {
    const list = (id: string, title: string, body: string) => `<div class="sidebar-list mw-collapsible mw-collapsed" id="${id}"><div class="sidebar-list-title">${title}</div>`
      + `<div class="sidebar-list-content mw-collapsible-content">${body}</div></div>`;
    await withParts(page, `<table class="sidebar"><tbody><tr><td>${list("kinds", "Kinds of gizmo", "<p>Round gizmo</p>")}`
      + `${list("inner", '<div class="sidebar-list-title-c">More gizmos</div>', "<p>Square gizmo</p>")}`
      + `${list("held", "What they weigh", '<p><mark class="atl" data-p="9a01c0de" data-status="formalized">A gizmo weighs one</mark></p>')}</td></tr></tbody></table>`);
    const links = page.locator("#kinds .sidebar-list-content"), fold = page.locator("#kinds button");
    await expect(links).toBeHidden();
    await expect(fold).toHaveAccessibleName("show: Kinds of gizmo");
    await expect(fold).toHaveAttribute("aria-expanded", "false");
    await fold.click();
    await expect(links).toBeVisible();
    await expect(fold).toHaveAccessibleName("hide: Kinds of gizmo");
    await expect(fold).toHaveAttribute("aria-expanded", "true");
    await expect(page.locator("#held .sidebar-list-content")).toBeVisible();
    await expect(page.locator("#held button")).toHaveCount(0);
    await expect(page.locator("#inner .sidebar-list-title-c > button")).toHaveText("show");
    // On paper there is no button to press: every list is printed whole, and folded again on the screen.
    await fold.click();
    await page.emulateMedia({ media: "print" });
    for (const id of ["#kinds", "#inner", "#held"]) await expect(page.locator(`${id} .sidebar-list-content`), id).toBeVisible();
    await expect(fold).toBeHidden();
    await page.emulateMedia({ media: "screen" });
    await expect(links).toBeHidden();
    await expect(fold).toBeVisible();
  });

  test("a side box that grows when one of its lists is opened takes room from the formulas beside it, which then scroll with a sign", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const long = newMath(true, "<mi>w</mi><mo>=</mo>" + "<mi>gizmos</mi><mo>+</mo>".repeat(9) + "<mi>z</mi>");
    await withParts(page, `<table class="sidebar"><tbody><tr><td><p>A box</p><div class="sidebar-list mw-collapsible mw-collapsed" id="kinds"><div class="sidebar-list-title">Kinds</div>`
      + `<div class="sidebar-list-content mw-collapsible-content">${"<p>Round gizmo</p>".repeat(14)}</div></div></td></tr></tbody></table>`
      + `${"<p>Some words before the formula, on a line of their own.</p>".repeat(4)}<dl id="beside"><dd>${long}</dd></dl>`);
    // It either has room or says that it goes on: what is cut without a sign is what must not be.
    const cut = () => page.evaluate(`(() => { const b = document.querySelector("#beside .mwe-math-element-block, #beside math"); const box = b.closest(".mwe-math-element-block") || b;
      const side = document.querySelector("#atlr-article table.sidebar").getBoundingClientRect(), own = box.getBoundingClientRect();
      const free = own.top >= side.bottom - 1 || own.right <= side.left + 1;
      return { free, hidden: box.scrollWidth - box.clientWidth > 1, sign: box.classList.contains("atlr-on-right"), stop: box.getAttribute("tabindex") }; })()`) as Promise<{ free: boolean; hidden: boolean; sign: boolean; stop: string | null }>;
    const before = await cut();
    expect(before.free).toBe(true);
    expect(before.hidden).toBe(before.sign);
    await page.locator("#kinds button").click();
    await expect(page.locator("#kinds .sidebar-list-content")).toBeVisible();
    await expect.poll(async () => { const now = await cut(); return now.free && now.hidden === now.sign && (!now.hidden || now.stop === "0"); }).toBe(true);
  });

  // A long revision to read in: thirty paragraphs under a heading, then a note.
  const LONG = `<h2 id="Weights">Weights</h2>${Array.from({ length: 30 }, (_, i) => `<p id="long-${i}">${"The words of the article go on for many lines, before the note and after it. ".repeat(9)}`
    + `${i === 14 ? '<sup class="reference" id="cite_ref-7"><a href="#cite_note-7">[7]</a></sup>' : ""}</p>`).join("")}<ol class="references"><li id="cite_note-7"><a href="#cite_ref-7">↑</a> A note.</li></ol>`;
  const readAt = async (page: Page, id: string, top: number) => {
    await wheelTick(page, 1);
    await page.evaluate(`window.scrollBy(0, document.getElementById(${JSON.stringify(id)}).getBoundingClientRect().top - ${top})`);
    // The address follows: the page has seen where the reader is.
    await expect(page).toHaveURL(/#Weights$/);
  };
  const topOf = (page: Page, id: string) => page.evaluate(`document.getElementById(${JSON.stringify(id)}).getBoundingClientRect().top`) as Promise<number>;
  // Until the page has stood still for ten frames: a passage just chosen may have to glide into view.
  const still = (page: Page) => page.evaluate(`new Promise((done) => { let last = -1, same = 0;
    const look = () => { same = scrollY === last ? same + 1 : 0; last = scrollY; if (same >= 10) done(true); else requestAnimationFrame(look); }; look(); })`);

  test("Back from a footnote returns to the words it was followed from, not to the section's heading", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await withParts(page, LONG);
    await readAt(page, "cite_ref-7", 480);
    const before = await topOf(page, "cite_ref-7");
    await page.locator("#cite_ref-7 a").click();
    await expect(page).toHaveURL(/#cite_note-7$/);
    await expect.poll(() => topOf(page, "cite_ref-7")).toBeLessThan(-1000);
    await page.goBack();
    await expect(page).toHaveURL(/#Weights$/);
    await expect.poll(async () => Math.abs(await topOf(page, "cite_ref-7") - before)).toBeLessThanOrEqual(3);
    // One who reads on from there finds the later place after Forward and Back.
    await wheelTick(page, 1);
    await page.evaluate("window.scrollBy(0, 900)");
    await page.waitForTimeout(500);
    await page.goForward();
    await expect.poll(() => topOf(page, "cite_ref-7")).toBeLessThan(-1500);
    await page.goBack();
    await expect.poll(async () => Math.abs(await topOf(page, "cite_ref-7") - (before - 901))).toBeLessThanOrEqual(3);
  });

  test("a phone turned between a footnote and Back shows the words it was followed from, clear of the header and the foot", async ({ page }) => {
    await withParts(page, LONG);
    // Upright they stood lower than the lying window is high; lying, where the upright window has its header.
    for (const [width, height, at] of [[390, 844, 480], [844, 390, 30]]) {
      await page.setViewportSize({ width, height });
      await page.goto(MATRIX);
      await readAt(page, "cite_ref-7", at);
      const from = (await page.locator("#cite_ref-7 a").boundingBox())!;
      await page.mouse.click(from.x + from.width / 2, from.y + from.height / 2);
      await expect(page).toHaveURL(/#cite_note-7$/);
      await page.setViewportSize({ width: height, height: width });
      await still(page);
      await page.goBack();
      await expect(page).toHaveURL(/#Weights$/);
      await expect.poll(() => topOf(page, "cite_ref-7")).toBeGreaterThan(0);
      await still(page);
      const [top, header] = await page.evaluate(`["#cite_ref-7", ".wl-ctx"].map((s) => document.querySelector(s).getBoundingClientRect()).map((r, i) => i ? Math.max(0, r.bottom) : r.top)`) as number[];
      // Only the upright window has the header standing in it.
      expect(header > 40).toBe(width > height);
      expect(top).toBeGreaterThanOrEqual(header);
      expect(top).toBeLessThanOrEqual(width - 70);
    }
    // So too where Back is pressed in the same moment, before the page has seen to its new lines.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(MATRIX);
    await readAt(page, "cite_ref-7", 480);
    await page.locator("#cite_ref-7 a").click();
    await expect(page).toHaveURL(/#cite_note-7$/);
    await page.waitForTimeout(400);
    await page.evaluate(`window.addEventListener("resize", () => history.back(), { once: true })`);
    await page.setViewportSize({ width: 844, height: 390 });
    await expect(page).toHaveURL(/#Weights$/);
    await page.waitForTimeout(400);
    await still(page);
    expect(await topOf(page, "cite_ref-7")).toBeGreaterThanOrEqual(0);
    expect(await topOf(page, "cite_ref-7")).toBeLessThanOrEqual(320);
  });

  test("a passage chosen where it stands stays in sight when the phone is turned, and is back at its place when it is turned back", async ({ page }) => {
    await page.setViewportSize({ width: 412, height: 915 });
    await withParts(page, LONG.replace('<p id="long-12">', '<p id="long-12"><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark> '));
    await readAt(page, "chosen", 320);
    await page.waitForTimeout(400);
    const [mark] = await shown(page, "#chosen"), from = await page.evaluate("scrollY");
    await page.mouse.click(mark.left + 20, (mark.top + mark.bottom) / 2);
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    await still(page);
    // It stands above the sheet already, so nothing scrolls.
    expect(await page.evaluate("scrollY")).toBe(from);
    for (let i = 0; i < 2; i++) {
      await page.setViewportSize({ width: 915, height: 412 });
      await page.waitForTimeout(300);
      await still(page);
      const [lying] = await shown(page, "#chosen"), sheet = (await page.locator(".atlr-panel").boundingBox())!;
      expect(lying.top).toBeGreaterThanOrEqual(0);
      expect(lying.bottom).toBeLessThanOrEqual(sheet.y);
      await page.setViewportSize({ width: 412, height: 915 });
      await page.waitForTimeout(300);
      await still(page);
      expect(Math.abs((await shown(page, "#chosen"))[0].top - mark.top)).toBeLessThanOrEqual(2);
    }
  });

  test("a passage chosen on a tablet's wide side stays where it stands when the tablet is turned, and its sheet opens again unless it was closed by hand", async ({ page }) => {
    const html = page.locator("html"), wide = { width: 1180, height: 820 }, high = { width: 820, height: 1180 };
    await page.setViewportSize(wide);
    await withParts(page, LONG.replace('<p id="long-12">', '<p id="long-12"><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark> '));
    await readAt(page, "chosen", 420);
    await page.waitForTimeout(400);
    const from = await page.evaluate("scrollY");
    await page.locator("#chosen").click();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
    await still(page);
    // In the wide window it is in the panel beside the text, and nothing has scrolled.
    expect(await page.evaluate("scrollY")).toBe(from);
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    const below = () => page.evaluate(`document.getElementById("chosen").getBoundingClientRect().top - Number.parseFloat(document.body.style.getPropertyValue("--atlr-top"))`) as Promise<number>;
    const stood = await below();
    for (let i = 0; i < 2; i++) {
      await page.setViewportSize(high);
      await expect(html).toHaveClass(/atlr-sheet-open/);
      await page.waitForTimeout(300);
      await still(page);
      expect(Math.abs(await below() - stood)).toBeLessThanOrEqual(3);
      const [mark] = await shown(page, "#chosen"), sheet = (await page.locator(".atlr-panel").boundingBox())!;
      expect(mark.bottom).toBeLessThanOrEqual(sheet.y);
      await page.setViewportSize(wide);
      await expect(html).not.toHaveClass(/atlr-sheet-open/);
      await expect(panelPassage(page)).toBeVisible();
      await page.waitForTimeout(300);
      await still(page);
      expect(Math.abs(await below() - stood)).toBeLessThanOrEqual(3);
    }
    // Closed by hand it stays closed, though the passage is chosen still.
    await page.setViewportSize(high);
    await expect(html).toHaveClass(/atlr-sheet-open/);
    await page.locator("#atlr-close").click();
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    for (const size of [wide, high]) {
      await page.setViewportSize(size);
      await page.waitForTimeout(300);
      await still(page);
    }
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    await expect(page.locator("#chosen")).toHaveClass(/is-sel/);
    // So does one whose list was hidden with its button on the wide side.
    await page.setViewportSize(wide);
    await page.locator("#chosen").click();
    await page.locator("#atlr-panel-toggle").click();
    await page.setViewportSize(high);
    await page.waitForTimeout(300);
    await still(page);
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
  });

  test("a tablet turned at a note does not lay the sheet over it, and turned back at the passage it opens the sheet unless that was closed", async ({ page }) => {
    const html = page.locator("html"), wide = { width: 1180, height: 820 }, high = { width: 820, height: 1180 };
    const turn = async (...sizes: { width: number; height: number }[]) => {
      for (const size of sizes) {
        await page.setViewportSize(size);
        await page.waitForTimeout(300);
        await still(page);
      }
    };
    const choose = async () => {
      await page.evaluate(`window.scrollBy(0, document.getElementById("chosen").getBoundingClientRect().top - 300)`);
      await page.waitForTimeout(300);
      await page.locator("#chosen").click();
      await expect(page).toHaveURL(/#p-9a01c0de$/);
      await still(page);
    };
    const follow = async () => {
      await page.locator("#cite_ref-7 a").click();
      await expect(page).toHaveURL(/#cite_note-7$/);
      await page.waitForTimeout(400);
    };
    const back = async () => {
      await page.goBack();
      await expect(page).toHaveURL(/#p-9a01c0de$/);
      await page.waitForTimeout(400);
    };
    // The place kept with the address goes along (250 ms after the last scroll), and what was closed is kept with it.
    const readOn = async () => {
      await wheelTick(page, 40);
      await page.waitForTimeout(600);
    };
    await page.setViewportSize(wide);
    await withParts(page, LONG.replace('<sup class="reference"', '<mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark><sup class="reference"'));
    // Beside the panel nothing is closed: at the note no sheet, after Back it opens.
    await choose();
    await follow();
    await turn(high);
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    await turn(wide);
    await back();
    await readOn();
    await turn(high);
    await expect(html).toHaveClass(/atlr-sheet-open/);
    // Closed by hand, and then a note, followed beside the panel: it stays closed at the note and after Back.
    await page.locator("#atlr-close").click();
    await turn(wide);
    await follow();
    await turn(high);
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    await back();
    await readOn();
    await turn(wide, high);
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    // The page itself closes it to show a note: so too.
    await choose();
    await expect(html).toHaveClass(/atlr-sheet-open/);
    await follow();
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    await turn(wide, high);
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
    await back();
    await turn(wide, high);
    await expect(html).not.toHaveClass(/atlr-sheet-open/);
  });

  // The column is as wide at 1440px, beside the panel, as at 960px without it. The reader's place was noted in between.
  test("a window made narrow by its edge and wide again keeps the line that is read, with a passage chosen too", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const plot = '<figure class="mw-default-size mw-halign-right" typeof="mw:File/Thumb" style="width:380px"><div style="width:380px;height:300px;background:#eee"></div><figcaption>A plot of the weights.</figcaption></figure>';
    await withParts(page, LONG.replace('<p id="long-2">', `${plot}<p id="long-2">`).replace('<p id="long-5">', `${plot}<p id="long-5">`)
      .replace('<p id="long-12">', '<p id="long-12"><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark> '));
    const below = () => page.evaluate(`document.getElementById("long-16").getBoundingClientRect().top - Number.parseFloat(document.body.style.getPropertyValue("--atlr-top"))`) as Promise<number>;
    await readAt(page, "chosen", 340);
    await page.locator("#chosen").click();
    await expect(page).toHaveURL(/#p-9a01c0de$/);
    await page.evaluate(`window.scrollBy(0, document.getElementById("long-16").getBoundingClientRect().top - 160)`);
    await page.waitForTimeout(400);
    const stood = await below();
    const drag = async (from: number, to: number) => {
      for (let width = from; width !== to; width += Math.sign(to - from) * 20) await page.setViewportSize({ width, height: 900 });
      await page.setViewportSize({ width: to, height: 900 });
      await page.waitForTimeout(400);
      await still(page);
    };
    await drag(1440, 800);
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    expect(Math.abs(await below() - stood)).toBeLessThanOrEqual(3);
    await drag(800, 1440);
    expect(Math.abs(await below() - stood)).toBeLessThanOrEqual(3);
  });

  test("a large tablet turned where the column is as wide as before shows the passage above its sheet, and the way to its whole quote", async ({ page }) => {
    await page.setViewportSize({ width: 1368, height: 912 });
    const plot = '<figure class="mw-default-size mw-halign-right" typeof="mw:File/Thumb" style="width:380px"><div style="width:380px;height:300px;background:#eee"></div><figcaption>A plot of the weights.</figcaption></figure>';
    await withParts(page, LONG.replace('<p id="long-2">', `${plot}<p id="long-2">`)
      .replace('<p id="long-12">', `<p id="long-12"><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">${"A gizmo weighs one on every frame of it. ".repeat(12)}</mark> `));
    const wide = await page.evaluate("document.getElementById('atlr-article').clientWidth");
    await readAt(page, "chosen", 560);
    await page.waitForTimeout(400);
    await page.locator("#chosen").click({ position: { x: 20, y: 8 } });
    await still(page);
    await page.setViewportSize({ width: 912, height: 1368 });
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    await page.waitForTimeout(300);
    await still(page);
    expect(await page.evaluate("document.getElementById('atlr-article').clientWidth")).toBe(wide);
    const [mark] = await shown(page, "#chosen"), sheet = (await page.locator(".atlr-panel").boundingBox())!;
    expect(mark.top).toBeGreaterThanOrEqual(0);
    expect(mark.top).toBeLessThan(sheet.y - 24);
    await expect(page.locator("#atlr-pp-9a01c0de .atlr-more")).toBeVisible();
  });

  // A tab behind the one in front is told of no scroll until one goes to it, and of the window's new width in the same moment.
  // The place kept was then the one before the jump: the top of the article, or the words that a note was followed from.
  const DEAF = `addEventListener("scroll", (e) => e.stopImmediatePropagation(), true)`;
  test("a passage opened by its address is in sight when the window has changed its width before the page heard of its own scroll", async ({ page }) => {
    await withParts(page, LONG.replace('<p id="long-12">', '<p id="long-12"><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark> '));
    await page.addInitScript(DEAF);
    for (const [from, to] of [[1440, 1100], [1440, 960], [820, 1180]]) {
      await page.setViewportSize({ width: from, height: 900 });
      await page.goto("about:blank");
      await page.goto(`${MATRIX}#p-9a01c0de`);
      await expect(page.locator("#chosen")).toHaveClass(/is-sel/);
      const before = await topOf(page, "chosen");
      await page.setViewportSize({ width: to, height: 900 });
      await page.waitForTimeout(300);
      await still(page);
      expect(Math.abs(await topOf(page, "chosen") - before), `${from} to ${to}`).toBeLessThanOrEqual(60);
    }
  });

  test("a note just followed is in sight when the window changes its width before the page heard of the jump", async ({ page }) => {
    for (const [from, to] of [[1440, 960], [1180, 820], [820, 1180]]) {
      await page.setViewportSize({ width: from, height: 900 });
      await withParts(page, LONG);
      await readAt(page, "cite_ref-7", 480);
      await page.waitForTimeout(400);
      await page.evaluate(DEAF);
      await page.locator("#cite_ref-7 a").click();
      await expect(page).toHaveURL(/#cite_note-7$/);
      // Not in the first moment: the page notes the place in a task of its own after the click, and this one comes later.
      await page.evaluate("new Promise((done) => setTimeout(done, 0))");
      await page.setViewportSize({ width: to, height: 900 });
      await page.waitForTimeout(300);
      await still(page);
      expect(await topOf(page, "cite_note-7"), `${from} to ${to}`).toBeGreaterThan(0);
      expect(await topOf(page, "cite_note-7"), `${from} to ${to}`).toBeLessThan(900);
    }
  });

  // With a key held down a note is followed in another tab, and here nothing has been left: neither the place to which a
  // window made small and large again goes back, nor the sheet that a narrow one opened with the passage.
  test("a note opened in another tab or window leaves the passage, its sheet and the place as they were", async ({ page, context }) => {
    const words = LONG.replace('<p id="long-12">', '<p id="long-12"><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark><sup class="reference" id="beside"><a href="#cite_note-7">[7]</a></sup> ');
    for (const [width, height, key] of [[1100, 500, "ControlOrMeta"], [1100, 500, "Shift"], [960, 700, "ControlOrMeta"]] as const) {
      const which = `${key} at ${width}`, sheet = page.locator("html.atlr-sheet-open");
      await page.setViewportSize({ width: 1440, height: 900 });
      await withParts(page, words);
      await readAt(page, "chosen", 700);
      await page.waitForTimeout(400);
      await page.locator("#chosen").click();
      await still(page);
      const stood = await topOf(page, "chosen");
      await page.setViewportSize({ width, height });
      await page.waitForTimeout(300);
      await still(page);
      const there = await topOf(page, "chosen");
      expect(there, which).toBeLessThan(height - 100);
      await expect(sheet, which).toHaveCount(width > 1000 ? 0 : 1);
      const [other] = await Promise.all([context.waitForEvent("page"), page.locator("#beside a").click({ modifiers: [key] })]);
      await other.close();
      await page.waitForTimeout(200);
      expect(await topOf(page, "chosen"), which).toBe(there);
      await expect(sheet, which).toHaveCount(width > 1000 ? 0 : 1);
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.waitForTimeout(300);
      await still(page);
      expect(Math.abs(await topOf(page, "chosen") - stood), which).toBeLessThanOrEqual(2);
    }
    // Made narrow once more, or loaded anew there, the window shows the sheet again: nothing has closed it.
    await page.setViewportSize({ width: 960, height: 700 });
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    await page.reload();
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
  });

  // Which key opens a tab is the system's: Cmd on Apple's, Ctrl on the others. The other of the two changes nothing there, and
  // the note is followed here. (The browser of this test knows only its own system: so the click is made, and goes nowhere.)
  for (const [system, platform, opens, follows] of [["a Mac", "MacIntel", "metaKey", "ctrlKey"], ["Windows", "Win32", "ctrlKey", "metaKey"]] as const) {
    test(`on ${system} a note clicked with ${opens} or shiftKey leaves the sheet open, and with ${follows} it is followed here`, async ({ page }) => {
      await page.addInitScript(`Object.defineProperty(navigator, "platform", { get: () => "${platform}" }); addEventListener("click", (e) => { if (!e.isTrusted) e.preventDefault(); });`);
      await page.setViewportSize({ width: 960, height: 700 });
      await withParts(page, LONG.replace('<p id="long-12">', '<p id="long-12"><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark><sup class="reference" id="beside"><a href="#cite_note-7">[7]</a></sup> '));
      await page.locator("#chosen").click();
      const sheet = page.locator("html.atlr-sheet-open"), kept = () => page.evaluate("history.state && history.state.note || null");
      await expect(sheet).toHaveCount(1);
      for (const key of [opens, "shiftKey", follows]) {
        await page.evaluate(`document.querySelector("#beside a").dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, ${key}: true }))`);
        await page.waitForTimeout(100);
        await expect(sheet, key).toHaveCount(key === follows ? 0 : 1);
        expect(await kept(), key).toBe(key === follows ? "beside" : null);
      }
    });
  }

  test("a phone turned where only a tall box at the side has something in it stays at the same part of that box", async ({ browser, baseURL }) => {
    const page = await browser.newPage({ baseURL, viewport: { width: 915, height: 412 }, isMobile: true, hasTouch: true });
    await page.route("https://upload.wikimedia.org/**", (route) => route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"/>' }));
    // Pictures one below the other at the right, without a word beside them or in them: the rest of the column is blank.
    const plots = Array.from({ length: 12 }, (_, i) => `<img id="plot-${i}" alt="" width="300" height="300" style="display:block" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Plot_${i}.svg">`).join("");
    await withParts(page, `${LONG}<div class="floatright" style="float:right;clear:both;width:300px">${plots}</div><p style="clear:both">And the words go on.</p>`);
    await page.evaluate(`window.scrollBy(0, document.getElementById("plot-8").getBoundingClientRect().top - 40)`);
    await page.waitForTimeout(500);
    const seen = () => page.evaluate(`[...document.querySelectorAll('[id^="plot-"]')].filter((it) => { const r = it.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight; }).map((it) => it.id)`) as Promise<string[]>;
    expect(await seen()).toContain("plot-8");
    await page.setViewportSize({ width: 412, height: 915 });
    await page.waitForTimeout(300);
    await still(page);
    expect(await seen()).toContain("plot-8");
    const [plot] = await shown(page, "#plot-8");
    expect(plot.top).toBeGreaterThan(-60);
    expect(plot.top).toBeLessThan(420);
    await page.close();
  });

  test("a phone turned where only a box of words at the right has something in it keeps the line that stood at the top", async ({ browser, baseURL }) => {
    const page = await browser.newPage({ baseURL, viewport: { width: 915, height: 412 }, isMobile: true, hasTouch: true });
    const rows = Array.from({ length: 60 }, (_, i) => `<p id="row-${i}" style="margin:0;line-height:50px">Row ${i}</p>`).join("");
    await withParts(page, `${LONG}<div class="floatright" style="float:right;clear:both;width:300px">${rows}</div><p style="clear:both">And the words go on.</p>`);
    await page.evaluate(`window.scrollBy(0, document.getElementById("row-30").getBoundingClientRect().top - 90)`);
    await page.waitForTimeout(500);
    const top = () => page.evaluate(`document.getElementById("row-30").getBoundingClientRect().top - Number.parseFloat(document.body.style.getPropertyValue("--atlr-top"))`) as Promise<number>;
    const stood = await top();
    await page.setViewportSize({ width: 412, height: 915 });
    await page.waitForTimeout(300);
    await still(page);
    expect(Math.abs(await top() - stood)).toBeLessThanOrEqual(3);
    await page.close();
  });

  test("hiding the passage list, or turning a phone, leaves what one is reading where it stands", async ({ page }) => {
    await page.setViewportSize({ width: 1100, height: 800 });
    await withParts(page, LONG);
    await readAt(page, "long-20", 200);
    // By the mouse alone: click() first scrolls to bring the button into view, though it stands in the sticky strip.
    const press = async (name: string) => {
      const at = (await page.getByRole("button", { name }).boundingBox())!;
      await page.mouse.click(at.x + at.width / 2, at.y + at.height / 2);
    };
    await press("Hide the passage list");
    await expect(page.getByRole("button", { name: "Show the passage list" })).toBeVisible();
    await expect.poll(async () => Math.abs(await topOf(page, "long-20") - 200)).toBeLessThan(120);
    await press("Show the passage list");
    await expect(page.getByRole("button", { name: "Hide the passage list" })).toBeVisible();
    await expect.poll(async () => Math.abs(await topOf(page, "long-20") - 200)).toBeLessThan(120);
    // Turned, a phone's lines break anew, and with them everything above the words one is reading. One who scrolls on
    // at once, before the page has seen to that, is not taken back to the old place.
    await page.setViewportSize({ width: 412, height: 915 });
    await readAt(page, "long-10", 150);
    // It remembers the place when a scroll has ended.
    await page.waitForTimeout(600);
    expect(Math.round(await topOf(page, "long-10"))).toBe(150);
    await page.setViewportSize({ width: 915, height: 412 });
    await expect.poll(async () => Math.abs(await topOf(page, "long-10") - 60)).toBeLessThan(200);
  });

  test("a phone turned while its page still rolls stays with the words that go by, and a passage on its way arrives", async ({ browser, baseURL }) => {
    const page = await browser.newPage({ baseURL, viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true });
    await withParts(page, `<p><mark class="atl" data-p="9a01c0de" data-status="formalized" id="first">A gizmo weighs one.</mark></p>${LONG}<p><mark class="atl" data-p="9a02c0de" data-status="formalized" id="last">A gizmo weighs two.</mark></p>`);
    await page.locator("#long-2").scrollIntoViewIfNeeded();
    await page.waitForTimeout(400);
    // Forty frames without a stop, as after a flick; the turn comes before the scroll has ended.
    const passing = await page.evaluate(`new Promise((done) => { let n = 0; const roll = () => { window.scrollBy(0, 100); if (++n < 40) requestAnimationFrame(roll);
      else done([...document.querySelectorAll('[id^="long-"]')].find((it) => it.getBoundingClientRect().bottom > 150).id); }; roll(); })`) as string;
    expect(Number(passing.slice(5))).toBeGreaterThan(7);
    await page.setViewportSize({ width: 915, height: 412 });
    await still(page);
    expect(Math.abs(await topOf(page, passing))).toBeLessThan(700);
    // The next passage, far down: the turn cuts its way short.
    await page.setViewportSize({ width: 412, height: 915 });
    await page.evaluate("window.scrollTo(0, 0)");
    await still(page);
    await page.locator("#first").tap();
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    await still(page);
    for (const far of [60, 1500, 6000]) {
      await page.setViewportSize({ width: 412, height: 915 });
      await page.locator("#atlr-next").tap();
      await page.waitForFunction((y) => Number(Reflect.get(globalThis, "scrollY")) > y, far);
      await page.setViewportSize({ width: 915, height: 412 });
      await still(page);
      const [last] = await shown(page, "#last");
      expect(last.top, String(far)).toBeGreaterThanOrEqual(0);
      expect(last.bottom, String(far)).toBeLessThanOrEqual(412);
      await page.setViewportSize({ width: 412, height: 915 });
      await page.locator("#atlr-prev").tap();
      await still(page);
    }
    await page.close();
  });

  test("a phone turned and turned back finds its place above the article and below it, too", async ({ browser, baseURL }) => {
    const page = await browser.newPage({ baseURL, viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true });
    await page.route("https://upload.wikimedia.org/**", (route) => route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="2600"/>' }));
    await withParts(page, `${LONG}<p><img id="tall" alt="" style="width:100%;height:2600px" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Tall.svg"></p>`);
    // More words at the head and at the foot than the made-up article has.
    const lines = (kind: string) => Array.from({ length: 14 }, (_, i) => `<p id="${kind}-${i}">${"Some words about this page and where it comes from. ".repeat(6)}</p>`).join("");
    await page.evaluate(`document.querySelector("#atlr-main").insertAdjacentHTML("afterbegin", ${JSON.stringify(lines("head"))}); document.querySelector(".atlr-foot").insertAdjacentHTML("beforeend", ${JSON.stringify(lines("foot"))})`);
    for (const id of ["head-5", "foot-5"]) {
      await page.evaluate(`window.scrollBy(0, document.getElementById("${id}").getBoundingClientRect().top - 150)`);
      await page.waitForTimeout(400);
      const before = await topOf(page, id);
      await page.setViewportSize({ width: 915, height: 412 });
      await still(page);
      // In the low window the header is out of the way: the words stand in it.
      expect(await topOf(page, id), id).toBeGreaterThan(-30);
      expect(await topOf(page, id), id).toBeLessThan(250);
      await page.setViewportSize({ width: 412, height: 915 });
      await still(page);
      expect(Math.abs(await topOf(page, id) - before), id).toBeLessThanOrEqual(3);
    }
    // Where a picture fills the window there is no letter to go by: the same part of the picture stays.
    await page.evaluate(`window.scrollBy(0, document.getElementById("tall").getBoundingClientRect().top + 700)`);
    await page.waitForTimeout(400);
    await page.setViewportSize({ width: 915, height: 412 });
    await still(page);
    const [tall] = await shown(page, "#tall");
    expect(tall.top).toBeLessThan(-500);
    expect(tall.bottom).toBeGreaterThan(300);
    await page.close();
    // Without the script the browser finds the place, by what it sees at the top of the window. That must not be the
    // header, which in a low window scrolls away with the text: it would go up to the top of the page.
    const bare = await browser.newPage({ baseURL, viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true, javaScriptEnabled: false });
    await withParts(bare, LONG);
    await bare.evaluate("window.scrollTo(0, 6000)");
    await bare.waitForTimeout(300);
    await bare.setViewportSize({ width: 915, height: 412 });
    await bare.waitForTimeout(500);
    expect(await bare.evaluate("scrollY")).toBeGreaterThan(1500);
    await bare.close();
  });

  test("a sheet closed by hand stays closed when the page is loaded anew, and the passage opens again at a tap", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await withParts(page, `${LONG}<p><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark></p>`);
    await page.locator("#chosen").click();
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    await still(page);
    // As a shared link does, the passage's address opens it; closed, it is the reader's own page.
    await page.reload();
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    await page.locator("#atlr-close").click();
    await expect(page.locator("html")).not.toHaveClass(/atlr-sheet-open/);
    await wheelTick(page, 1);
    await page.evaluate("window.scrollBy(0, -300)");
    await still(page);
    const before = await topOf(page, "chosen");
    await page.reload();
    await expect(page.locator("#chosen")).toHaveClass(/is-sel/);
    await still(page);
    await expect(page.locator("html")).not.toHaveClass(/atlr-sheet-open/);
    expect(Math.abs(await topOf(page, "chosen") - before)).toBeLessThanOrEqual(3);
    // So too where one had read on, far from the passage.
    await wheelTick(page, 1);
    await page.evaluate("window.scrollBy(0, -4000)");
    await still(page);
    const far = await topOf(page, "chosen");
    await page.reload();
    await expect(page.locator("#chosen")).toHaveClass(/is-sel/);
    await still(page);
    expect(Math.abs(await topOf(page, "chosen") - far)).toBeLessThanOrEqual(3);
    await page.locator("#chosen").click();
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
  });

  test("Back from a footnote keeps the passage chosen before, and a phone's sheet stays closed", async ({ page }) => {
    await withParts(page, `<p><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark></p>${LONG}`);
    const panelAt = () => page.evaluate(`document.querySelector(".atlr-panel").scrollTop`);
    for (const [width, height] of [[1440, 900], [390, 844]]) {
      await page.setViewportSize({ width, height });
      await page.goto(MATRIX);
      await page.locator("#chosen").click();
      await expect(page).toHaveURL(/#p-9a01c0de$/);
      await still(page);
      // A passage with much to say, read a little way down.
      await page.evaluate(`document.getElementById("atlr-pp-9a01c0de").style.minHeight = "1200px"; document.querySelector(".atlr-panel").scrollTop = 40`);
      expect(await panelAt()).toBe(40);
      await wheelTick(page, 1);
      await page.evaluate(`window.scrollBy(0, document.getElementById("cite_ref-7").getBoundingClientRect().top - 300)`);
      await still(page);
      // The second time the passage is given up at the note: Back chooses it again.
      for (const leave of [false, true]) {
        const before = await topOf(page, "cite_ref-7"), panel = await panelAt(), at = (await page.locator("#cite_ref-7 a").boundingBox())!;
        await page.mouse.click(at.x + at.width / 2, at.y + at.height / 2);
        await expect(page).toHaveURL(/#cite_note-7$/);
        await expect.poll(() => topOf(page, "cite_ref-7")).toBeLessThan(-1000);
        // The sheet about the passage lay over the note.
        await expect(page.locator("html")).not.toHaveClass(/atlr-sheet-open/);
        if (leave) await page.keyboard.press("Escape");
        await expect(panelPassage(page)).toHaveCount(leave ? 0 : 1);
        await page.goBack();
        await expect(page).toHaveURL(/#p-9a01c0de$/);
        await expect.poll(async () => Math.abs(await topOf(page, "cite_ref-7") - before)).toBeLessThanOrEqual(3);
        // The passage's own address does not take the reader up to it either, once everything has settled.
        await page.waitForTimeout(400);
        await still(page);
        expect(Math.abs(await topOf(page, "cite_ref-7") - before)).toBeLessThanOrEqual(3);
        await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
        await expect(page.locator("html")).not.toHaveClass(/atlr-sheet-open/);
        // Kept, it is as it was left; chosen again, it begins at its top.
        expect(await panelAt()).toBe(leave ? 0 : panel);
      }
    }
  });

  test("in a low window the header scrolls away with the text, and a passage comes to the top of the window", async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 380 });
    await withParts(page, `${LONG}<p><mark class="atl" data-p="9a01c0de" data-status="formalized" id="last">A gizmo weighs one.</mark></p>`);
    await page.goto(`${MATRIX}#p-9a01c0de`);
    await still(page);
    await page.reload();
    await expect.poll(async () => (await page.locator(".wl-header").boundingBox())!.y).toBeLessThan(-60);
    expect(await page.evaluate(`getComputedStyle(document.body).getPropertyValue("--atlr-top").trim()`)).toBe("0px");
    await still(page);
    const [last] = await shown(page, "#last");
    expect(last.top).toBeGreaterThanOrEqual(0);
    expect(last.bottom).toBeLessThanOrEqual(380);
    // A long title in a narrow window makes the strip high: out of sight it is all the same.
    await page.setViewportSize({ width: 320, height: 256 });
    await page.evaluate(`document.querySelector(".wl-ctx-h").textContent = "The gizmo of all the weights that a gizmo may have in a frame of its own".repeat(2)`);
    await wheelTick(page, 1);
    await page.evaluate(`window.scrollBy(0, document.getElementById("long-20").getBoundingClientRect().top)`);
    await still(page);
    const strip = (await page.locator(".wl-ctx").boundingBox())!;
    expect(strip.height).toBeGreaterThan(125);
    expect(strip.y + strip.height).toBeLessThanOrEqual(0);
  });

  test("on a phone the open sheet leaves room below the page, so that the last lines can stand above it", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await withParts(page, `<p><mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one.</mark></p>`);
    await page.locator("#chosen").click();
    await expect(page.locator("html")).toHaveClass(/atlr-sheet-open/);
    // What the browser brings into view by itself, a hit of its search or the next stop of the Tab key, stands above it too.
    await expect.poll(() => page.evaluate("parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom)")).toBeGreaterThan(300);
    await still(page);
    await page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)");
    await still(page);
    const sheet = (await page.locator(".atlr-panel").boundingBox())!, foot = (await page.locator(".articles-foot").boundingBox())!;
    expect(foot.y + foot.height).toBeLessThanOrEqual(sheet.y);
  });

  test("a highlight has its own colour from the start, and does not fade into it from the browser's yellow", async ({ page }) => {
    await page.goto(MATRIX);
    const fades = await page.locator("#atlr-article mark.atl").evaluateAll((nodes) => nodes.map((node) =>
      (globalThis as unknown as { getComputedStyle(e: unknown): { transitionProperty: string } }).getComputedStyle(node).transitionProperty));
    expect(fades.length).toBeGreaterThan(0);
    expect(new Set(fades)).toEqual(new Set(["filter"]));
  });

  test("a passage in a table that scrolls sideways comes into view there, from the list and by its own link", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const cells = "<td>a&nbsp;row&nbsp;of&nbsp;gizmo&nbsp;weights</td>".repeat(4);
    const table = (words: string) => `<table id="wide"><tbody><tr>${cells}<td><mark class="atl" data-p="9a01c0de" data-status="formalized" id="far">${words}</mark></td>${cells}</tr></tbody></table>`;
    const inside = async () => {
      const [far] = await shown(page, "#far"), [wide] = await shown(page, "#wide");
      return [far.left >= wide.left, far.right <= wide.right];
    };
    const choose = async () => {
      const row = page.locator('.atlr-row[data-p="9a01c0de"]').first();
      if (!await row.isVisible()) await page.locator("#atlr-scope").click();
      await row.click();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
    };
    await withParts(page, table("A gizmo weighs something."));
    expect(await inside()).toEqual([true, false]);
    await page.locator("#atlr-fab").click();
    await choose();
    await expect.poll(inside).toEqual([true, true]);
    // One in view already stays where the reader has put it.
    const across = () => page.locator("#wide").evaluate((node) => (node as unknown as { scrollLeft: number }).scrollLeft);
    await page.locator("#wide").evaluate((node) => { (node as unknown as { scrollLeft: number }).scrollLeft -= 20; });
    const put = await across();
    await page.keyboard.press("Escape");
    await choose();
    expect(await across()).toBe(put);
    // One wider than the screen shows from its start.
    await page.unroute(`**${MATRIX}`);
    await withParts(page, table("A&nbsp;gizmo&nbsp;weighs&nbsp;something&nbsp;and&nbsp;goes&nbsp;on&nbsp;for&nbsp;longer&nbsp;than&nbsp;the&nbsp;screen."));
    await page.goto(`${MATRIX}#p-9a01c0de`);
    await page.reload();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
    expect(await inside()).toEqual([true, false]);
    expect(await across()).toBeGreaterThan(0);
  });

  test("a passage's formulas and raised letters keep their shape in the panel", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const mark = (body: string) => `<mark class="atl" data-p="9a01c0de" data-status="formalized">${body}</mark>`;
    const power = newMath(false, "<msup><mn>2</mn><mn>3</mn></msup><mo>=</mo><mn>8</mn>");
    const cells = (...row: number[]) => `<mtr>${row.map((n) => `<mtd><mn>${n}</mn></mtd>`).join("")}</mtr>`;
    const matrix = newMath(false, `<mrow><mo>(</mo><mtable>${cells(1, 0, 0)}${cells(0, 1, 0)}${cells(0, 0, 1)}</mtable><mo>)</mo></mrow>`);
    await withParts(page, `<p>${mark(`Raising 2 to the power of 3 gives 8: ${power} and x`)}<sup>${mark("2")}</sup><sup class="reference">${mark("[7]")}</sup>`
      + `${mark(` weighs <a href="https://en.wikipedia.org/wiki/Gizmo">gizmo</a> ${matrix} `)}</p><p>${mark("and the words after them go on for longer than a row of the list has room. ".repeat(3))}</p>`);
    const row = page.locator('.atlr-row[data-p="9a01c0de"]').first(), words = row.locator(".atlr-row-text");
    await expect(words).toHaveClass(/(^| )is-words( |$)/);
    // Drawn as the text draws them, without the footnote's number or a link inside the row's own, after the status only a screen reader says.
    await expect(words.locator("math msup")).toHaveCount(1);
    await expect(words.locator("sup")).toHaveText("2");
    const size = (node: unknown) => Number.parseFloat((globalThis as unknown as { getComputedStyle(e: unknown): { fontSize: string } }).getComputedStyle(node).fontSize);
    expect(await words.locator("sup").evaluate(size)).toBeLessThan(await words.evaluate(size) * 0.8);
    await expect(words.locator("a, [id], mark")).toHaveCount(0);
    await expect(words.locator(".articles-sr").first()).toHaveText(/: $/);
    // On one line in the title and in the row's name, where a table of three rows would not fit the list either.
    const said = "Raising 2 to the power of 3 gives 8: 2^3=8 and x^2 weighs gizmo (1 0 0; 0 1 0; 0 0 1) and the words";
    const title = (await words.getAttribute("title"))!;
    expect(title.slice(0, said.length)).toBe(said);
    expect(title).toMatch(/ …$|\S…$/);
    expect(title.length).toBeLessThan(160);
    await expect(row).toHaveAccessibleName(/gives 8: 2\^3=8 and x ?2 weighs/);
    await expect(row).toHaveAccessibleName(/\(the passage continues\)/);
    // A row that is not in the section in view is shown by the full list.
    if (!await row.isVisible()) await page.locator("#atlr-scope").click();
    expect((await words.boundingBox())!.height).toBeLessThan(30);
    // On a phone the selected passage's words are in the sheet, in full, drawn alike.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${MATRIX}#p-9a01c0de`);
    const quote = page.locator("#atlr-pp-9a01c0de .articles-quote mark");
    await expect(quote.locator("math", { has: page.locator("msup") }).first()).toBeAttached();
    await expect(quote.locator("math", { has: page.locator("mtable") }).first()).toBeAttached();
    await expect(quote).not.toContainText("[7]");
    expect((await quote.textContent())!.match(/go on for longer/g)).toHaveLength(3);
  });

  test("what the text raises is raised too in the card of a passage whose verified text the store has", async ({ page }) => {
    const mark = (body: string) => `<mark class="atl" data-p="9a01c0de" data-status="formalized">${body}</mark>`;
    const square = '<span class="mwe-math-element mwe-math-element-inline"><math xmlns="http://www.w3.org/1998/Math/MathML"><semantics><msup><mi>x</mi><mn>2</mn></msup>'
      + '<annotation encoding="application/x-tex">{\\displaystyle x^{2}}</annotation></semantics></math></span>';
    // The verified text in the card: the rest of the sentence round it, or a whole sentence and no highlight.
    const card = { beside: '<span class="articles-affix">With 48 = 24, </span><mark>a gizmo weighs 23 = 8</mark><span class="articles-affix"> and so on.</span>', whole: "A gizmo weighs 23 = 8" };
    for (const [form, inside] of Object.entries(card)) {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.route(`**${MATRIX}`, async (route) => {
        const response = await route.fetch(), body = await response.text();
        const quote = /(id="atlr-pp-9a01c0de"[\s\S]*?<div class="atlr-clamp">)<blockquote[\s\S]*?<\/blockquote>/;
        expect(body).toMatch(quote);
        await route.fulfill({ response, body: body.replace(quote, (_all, open: string) => `${open}<blockquote class="articles-quote articles-text" data-quote="full">${inside}</blockquote>`)
          .replace('<div class="mw-parser-output">', (open) => `${open}<p>${mark("A gizmo weighs 2")}<sup>${mark("3")}</sup>${mark(` = 8, or ${square}`)}</p>`) });
      });
      await page.goto(MATRIX);
      const words = page.locator('.atlr-row[data-p="9a01c0de"] .atlr-row-text').first();
      await expect(words.locator("sup"), form).toHaveText("3");
      await expect(words.locator("msup").first(), form).toBeAttached();
      await expect(words, form).toHaveAttribute("title", /^A gizmo weighs 2\^3 = 8, or x\^2/);
      await page.setViewportSize({ width: 390, height: 844 });
      await page.goto(`${MATRIX}#p-9a01c0de`);
      const quote = page.locator("#atlr-pp-9a01c0de .articles-quote");
      await expect(quote.locator("sup"), form).toHaveText("3");
      await expect(quote, form).not.toContainText(/displaystyle|With 48/);
      await expect(quote.locator("mark"), form).toHaveCount(form === "whole" ? 0 : 1);
      await expect(quote.locator(".articles-affix, annotation"), form).toHaveCount(0);
      await page.unroute(`**${MATRIX}`);
    }
  });

  test("the panel names a section by its heading's words alone, and a long name stays inside the panel", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const long = "The weights and measures of gizmos in every size that has been made";
    await withParts(page, '<h2 id="cond">The condition in <span class="texhtml"><style>.mw-parser-output .texhtml{white-space:nowrap}</style><i>L</i><sup>1</sup></span></h2>'
      + `<p style="height:700px">Words with no statement among them.</p><h2 id="long">${long}</h2><p><mark class="atl" data-p="9a01c0de" data-status="formalized">A gizmo has a weight.</mark></p>`);
    await page.locator("#cond").evaluate((head) => (head as unknown as { scrollIntoView(): void }).scrollIntoView());
    await expect(page.locator("#atlr-h-index")).toHaveText("The condition in L^1");
    const next = page.locator(".atlr-jump-btn", { hasText: long }), panel = (await page.locator("#atlr-panel").boundingBox())!;
    await expect(next).toBeVisible();
    const box = (await next.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(panel.x);
    expect(box.x + box.width).toBeLessThanOrEqual(panel.x + panel.width);
    expect(await next.evaluate((button) => button.scrollWidth - button.clientWidth)).toBeLessThanOrEqual(1);
  });

  test("galleries stand in rows, a link to the article itself is bold text, a missing picture says so, and notes to editors are hidden", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const item = (picture: string) => `<li class="gallerybox" style="width: 155px"><div class="thumb" style="width: 150px; height: 150px;"><span>${picture}</span></div>`
      + '<div class="gallerytext">A gizmo at rest</div></li>';
    const image = '<img alt="A gizmo" width="40" height="40" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">';
    await withParts(page, `<ul class="gallery mw-gallery-traditional">${item(image)}${item(image)}${item("")}</ul>`
      + '<p id="words">A <a class="mw-selflink selflink">matrix gizmo</a> and a <a class="new" title="Gizmo weight (page does not exist)">gizmo weight</a>.'
      + '<span class="cs1-visible-error citation-comment" id="cite">Missing or empty title (help)</span></p>'
      + '<div id="toc" class="toc" role="navigation" aria-labelledby="mw-toc-heading"><h2 id="mw-toc-heading">Contents</h2><ul><li><a href="#words">Words</a></li></ul></div>'
      // The revision brings Wikipedia's own styles for these, further on in the page.
      + '<style>.mw-parser-output .navbar{display:inline}.mw-parser-output .compact-ambox .ambox{display:block}</style>'
      + '<table class="ambox box-Expand_language" id="note"><tbody><tr><td>You can help expand this article</td></tr></tbody></table><div class="navbar" id="vte">v t e</div>'
      + '<div class="compact-ambox"><table class="ambox box-Expand_language" id="compact"><tbody><tr><td>How to translate it</td></tr></tbody></table></div>'
      + '<strong class="error" id="error">Missing argument</strong><strong class="error" id="marked"><mark class="atl" data-p="9a01c0de" data-status="formalized">A gizmo weighs something.</mark></strong>'
      + '<p>A gizmo <span typeof="mw:File" id="outside"></span></p><table><tbody><tr><td><span typeof="mw:File" id="in-cell"></span></td></tr></tbody></table>'
      + `<figure class="mw-default-size" typeof="mw:File/Thumb" id="gone"><figcaption>The gizmo ${newMath(false, "<mi>u</mi>")}</figcaption></figure>`
      + `<figure class="mw-default-size" typeof="mw:File/Thumb" id="here"><a>${image}</a><figcaption>Another gizmo</figcaption></figure>`
      + `<div class="thumb tmulti"><div class="thumbinner multiimageinner"><div class="tsingle"><div class="thumbimage">${image}</div><div class="thumbcaption">A third gizmo</div></div></div></div>`);
    const items = await shown(page, "li.gallerybox");
    expect(new Set(items.map((x) => Math.round(x.top))).size).toBe(1);
    expect(items[1].left).toBeGreaterThanOrEqual(items[0].right - 1);
    expect((await shown(page, "ul.gallery"))[0].bullet).toBe("none");
    const missing = '"Picture not shown here; it is in the article on Wikipedia."';
    expect((await shown(page, ".gallerybox .thumb", "::before")).map((x) => x.content)).toEqual(["none", "none", missing]);
    expect((await shown(page, "#gone", "::before"))[0].content).toBe(missing);
    expect((await shown(page, "#here", "::before"))[0].content).toBe("none");
    // A caption is small in the older kind of frame too.
    const [newer] = await shown(page, "#here figcaption");
    expect((await shown(page, ".thumbcaption"))[0]).toMatchObject({ size: newer.size, colour: newer.colour });
    // Where the picture had no frame, too, and in a cell in few words.
    expect((await shown(page, "#outside", "::before"))[0].content).toBe(missing);
    expect((await shown(page, "#in-cell", "::before"))[0].content).toBe('"Picture not shown"');
    const [words] = await shown(page, "#words"), [self, unwritten] = await shown(page, "#words a");
    expect(self).toMatchObject({ colour: words.colour, line: "none", weight: "700" });
    expect(unwritten).toMatchObject({ colour: words.colour, line: "none", weight: words.weight });
    for (const id of ["#cite", "#note", "#vte", "#compact", "#error", "#toc"]) expect((await shown(page, id))[0].display, id).toBe("none");
    expect((await shown(page, "#marked"))[0].display).not.toBe("none");
    // A list of contents is no section of the article: the panel goes from the lead to the first of them.
    await expect(page.locator("#atlr-panel")).not.toContainText("Contents");
  });

  test("under forced colours a tall formula keeps its highlight and its stroke in the status's pattern, top to bottom", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(MATRIX);
    // A display formula in the middle of its paragraph, and the article as a whole: their heights
    // in normal colours, which forced colours must keep.
    const para = page.locator("#atlr-article p", { hasText: "the sentence going on after the formula" });
    await expect(para.locator(".mwe-math-element-block")).toHaveCount(1);
    const heights = async () => [(await para.boundingBox())!.height, (await page.locator("#atlr-article").boundingBox())!.height];
    const normal = await heights();
    await page.emulateMedia({ forcedColors: "active" });
    const lines: Record<string, string> = { formalized: "solid", statement_only: "dashed", partial: "dotted", not_formalized: "double", unchecked: "dashed" };
    for (const status of STATUSES) {
      const math = page.locator('#atlr-article mark.atl[data-p="9a01c0de"] math');
      await page.locator('#atlr-article mark.atl[data-p="9a01c0de"]').evaluate((m, st) => {
        (m as unknown as { setAttribute(a: string, v: string): void }).setAttribute("data-status", st);
      }, status);
      const style = await math.evaluate((node) => {
        const s = (globalThis as unknown as { getComputedStyle(e: unknown): Record<string, string> }).getComputedStyle(node);
        return { line: s.borderBottomStyle, width: Number.parseFloat(s.borderBottomWidth), foot: Number.parseFloat(s.paddingBottom),
          margin: Number.parseFloat(s.marginBottom), adjust: s.forcedColorAdjust };
      });
      expect(style.line, status).toBe(lines[status]);
      expect(style.width, status).toBeGreaterThan(0);
      // The border's height is given back, and the foot's above it: no line moves.
      expect(style.margin, status).toBeCloseTo(-style.width - style.foot, 1);
      expect(style.adjust, status).toBe("none");
      // The display formula: its stroke in the same pattern, and its paragraph no taller.
      await page.locator('#atlr-article mark.atl[data-p="9a02c0de"]').evaluateAll((marks, st) => {
        for (const m of marks) (m as unknown as { setAttribute(a: string, v: string): void }).setAttribute("data-status", st);
      }, status);
      const block = await para.locator(".mwe-math-element-block").evaluate((node) => {
        const s = (globalThis as unknown as { getComputedStyle(e: unknown): Record<string, string> }).getComputedStyle(node);
        return { line: s.borderBottomStyle, width: Number.parseFloat(s.borderBottomWidth) };
      });
      expect(block.line, status).toBe(lines[status]);
      expect(block.width, status).toBeGreaterThan(0);
      expect(await heights(), status).toEqual(normal);
    }
  });

  test("in a dark contrast theme every word of a passage can be read, chosen by the filter or left out by it", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ forcedColors: "active", colorScheme: "dark" });
    const marked = (status: string, hex: string, body: string) => `<mark class="atl" data-p="${hex}" data-status="${status}">${body}</mark>`;
    await withParts(page, `<p id="left">${marked("statement_only", "9a01c0de", 'A gizmo has a <a href="/wiki/Weight">weight</a>')}, and <a href="/wiki/Frame">${marked("statement_only", "9a01c0de", "a frame")}</a>.</p>`
      + `<p id="kept">${marked("formalized", "9a02c0de", 'The <a href="/wiki/Group">group</a> of it')} and <a href="/wiki/Ring">${marked("formalized", "9a02c0de", "its ring")}</a>.</p>`);
    const look = (selector: string) => page.locator(selector).evaluateAll((nodes) => nodes.map((node) => {
      const g = globalThis as unknown as { getComputedStyle(e: unknown): Record<string, string>; document: { createElement(n: string): any; body: { appendChild(n: unknown): void } } };
      // The browser's own colours for this theme, by name.
      const named = (name: string) => { const probe = g.document.createElement("span"); probe.style.color = name; probe.style.forcedColorAdjust = "none"; g.document.body.appendChild(probe);
        const seen = g.getComputedStyle(probe).color; probe.remove(); return seen; };
      const name = (colour: string) => ["MarkText", "CanvasText", "LinkText"].find((n) => named(n) === colour) ?? colour;
      const s = g.getComputedStyle(node);
      return { colour: name(s.color), line: name(s.textDecorationColor), adjust: s.forcedColorAdjust, position: s.position, ground: s.backgroundColor === named("Mark"), chosen: s.backgroundColor === named("Highlight") };
    }));
    // All chosen: words, links and their underlines in the highlight's own colour, on its ground.
    for (const id of ["#left", "#kept"]) {
      expect((await look(`${id} mark`)).map((m) => m.colour), id).toEqual(["MarkText", "MarkText"]);
      expect((await look(`${id} a`)).map((a) => a.line), id).toEqual(["MarkText", "MarkText"]);
    }
    expect((await look(`#kept mark a`))[0].colour).toBe("MarkText");
    // A display formula stands above its paragraph: the browser lays a plate in the page's colour under the words there.
    const formula = '#atlr-article mark.atl[data-p="9a02c0de"] .mwe-math-element-block';
    expect((await look(formula))[0]).toMatchObject({ colour: "MarkText", adjust: "none", position: "relative" });
    // The filter leaves the statement out: it reads as plain text, and its links as links.
    await page.locator(".atlr-head details.articles-filters summary").click();
    await page.locator('.articles-key .articles-chip[data-filter="status:formalized"]').click();
    await expect(page.locator("#left mark.is-off")).toHaveCount(2);
    expect((await look("#left mark")).map((m) => m.colour)).toEqual(["CanvasText", "LinkText"]);
    expect((await look("#left mark a"))[0].colour).toBe("LinkText");
    expect((await look("#kept mark")).map((m) => m.colour)).toEqual(["MarkText", "MarkText"]);
    // The card list sets its quotes in the same colours.
    await page.goto(`${MATRIX}?view=cards`);
    expect((await look("#p-9a02c0de .articles-quote mark"))[0]).toMatchObject({ colour: "MarkText", ground: true });
    // So does the panel, with the quote's formulas: the browser would lay a plate in the page's colour under every letter of them.
    await page.goto(`${MATRIX}#p-9a01c0de`);
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
    expect((await look("#atlr-pp-9a01c0de .atlr-clamp .articles-quote mark math"))[0]).toMatchObject({ colour: "MarkText", ground: true, adjust: "none" });
    // The bar beside the chosen passage has the system's colour for what is chosen, in the page's light theme and in its dark one.
    await expect(page.locator("#atlr-mbar")).toBeVisible();
    for (const theme of ["light", "dark"]) {
      await page.evaluate(`document.documentElement.setAttribute("data-theme", "${theme}")`);
      expect((await look("#atlr-mbar"))[0], theme).toMatchObject({ chosen: true });
    }
  });

  test("in a dark contrast theme a drawing keeps the light ground that its black lines need", async ({ page }) => {
    await page.route("https://upload.wikimedia.org/**", (route) => route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120"><path d="M0 60H240" stroke="#000" stroke-width="4"/></svg>' }));
    await withParts(page, '<p><img id="plot" alt="A plot of the gizmo" width="240" height="120" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Gizmo.svg">'
      + '<img id="formula" class="mwe-math-fallback-image-inline" alt="x" width="12" height="12" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/X.svg"></p>');
    const ground = async (id: string) => (await shown(page, id))[0].ground;
    // In the site's own themes the picture has the ground it had.
    const usual = await ground("#plot");
    for (const theme of ["light", "dark"] as const) {
      await page.emulateMedia({ forcedColors: "active", colorScheme: theme });
      expect(await ground("#plot"), theme).toBe("rgb(255, 255, 255)");
      expect(await page.locator("#plot").evaluate((node) => (globalThis as unknown as { getComputedStyle(e: unknown): { forcedColorAdjust: string } }).getComputedStyle(node).forcedColorAdjust), theme).toBe("none");
      // A formula's picture is no drawing: its colour is the text's.
      expect(await ground("#formula"), theme).not.toBe("rgb(255, 255, 255)");
    }
    await page.emulateMedia({ forcedColors: "none", colorScheme: "light" });
    expect(await ground("#plot")).toBe(usual);
  });

  test("a highlight that shows all of its passage's words does not have them read a second time", async ({ page }) => {
    // The passage in two pieces, the second one a link's words, in place of the two the article has.
    let first = "";
    await page.route(`**${MATRIX}`, async (route) => {
      const response = await route.fetch(), marked = (body: string) => `<mark class="atl" data-p="9a02c0de" data-status="formalized">${body}</mark>`;
      await route.fulfill({ response, body: (await response.text()).replace(/<mark[^>]*data-p="9a02c0de"[\s\S]*?(?= with entries in the gizmo)/, `${marked(first)} and <a href="/wiki/Weight">${marked("its weights")}</a>`) });
    });
    const stop = page.locator('#atlr-article mark.atl[data-p="9a02c0de"][role=button]');
    const words = "The frame group of a gizmo is the group of matrices G = (u v; 0 u⁻¹)";
    first = `${words}, one for each of its weights`;
    await page.goto(MATRIX);
    await expect(stop).toHaveAccessibleName(first);
    await expect(stop).toHaveAccessibleDescription("formalized, Mathlib MatrixGizmo.frameGroup");
    // Where the first piece holds a part of the words only, the description begins with all of them.
    first = "The frame group";
    await page.reload();
    await expect(stop).toHaveAccessibleName(first);
    await expect(stop).toHaveAccessibleDescription(`${words}. Formalized, Mathlib MatrixGizmo.frameGroup`);
  });

  test("a highlight that holds only a formula is named after it", async ({ page }) => {
    await page.goto(MATRIX);
    await expect(page.locator('#atlr-article mark.atl[data-p="9a01c0de"][role=button]')).toHaveAccessibleName(/^ψ_k ?\(.*\) ?= ?u\^k/);
    // The words in one keep their spaces.
    await withParts(page, `<p><mark class="atl" data-p="9a01c0de" data-status="formalized" id="worded">${newMath(false, "<mi>u</mi><mo>=</mo><mn>1</mn><mtext>&nbsp;if&nbsp;</mtext><mi>k</mi><mtext>&nbsp;is even&nbsp;</mtext>")}</mark></p>`);
    await expect(page.locator("#worded")).toHaveAccessibleName(/^u ?= ?1 if k is even$/);
  });

  // The Matrix gizmo's definition in other pieces than the two it has; `cut` ends its quote in the panel with the list's sign that it goes on.
  async function definedAs(page: Page, pieces: (mark: (body: string) => string) => string, cut = false): Promise<void> {
    await page.route(`**${MATRIX}`, async (route) => {
      const response = await route.fetch();
      const body = (await response.text()).replace(/<mark[^>]*data-p="9a02c0de"[\s\S]*?(?= with entries in the gizmo)/,
        pieces((words) => `<mark class="atl" data-p="9a02c0de" data-status="formalized">${words}</mark>`));
      await route.fulfill({ response, body: cut ? body.replace(/(id="atlr-pp-9a02c0de"[\s\S]*?<blockquote[\s\S]*?<\/mark>)/, '$1<span class="articles-affix" data-quote-cut="">…</span>') : body });
    });
    await page.goto(`${MATRIX}#p-9a02c0de`);
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a02c0de");
  }

  test("words that the article sets on two lines keep a space between them in the panel", async ({ page }) => {
    await definedAs(page, (mark) => `${mark("Scalene gizmo")}<br>${mark("p2 symmetry")}`);
    await expect(panelPassage(page).locator(".atlr-clamp .articles-quote")).toContainText("Scalene gizmo p2 symmetry");
    const words = page.locator('.atlr-row[data-p="9a02c0de"] .atlr-row-text');
    await expect(words).toContainText("Scalene gizmo p2 symmetry");
    await expect(words).toHaveAttribute("title", /^Scalene gizmo p2 symmetry/);
  });

  test("a raised letter and the lowered one under it have no space between them in the panel, and any other line break is one", async ({ page }) => {
    await definedAs(page, (mark) => `${mark("Provable by Π")}<sup>${mark("1")}</sup><br><sub>${mark("1")}</sub>${mark("-comprehension")}<br>${mark("for every n")}<sup>${mark("2")}</sup><br>${mark("in the set")}`);
    await expect(panelPassage(page).locator(".atlr-clamp .articles-quote")).toContainText("Provable by Π11-comprehension for every n2 in the set");
    await expect(page.locator('.atlr-row[data-p="9a02c0de"] .atlr-row-text')).toHaveAttribute("title", /^Provable by Π\^1_1-comprehension for every n\^2 in the set/);
  });

  test("a click on a passage leaves the keys to the article, and its words can be marked from the first letter", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await withParts(page, `<p>It is known that <mark class="atl" data-p="9a01c0de" data-status="formalized" id="chosen">A gizmo weighs one, whatever it is made of.</mark></p><video id="film" controls width="200" height="80"></video>`);
    const [mark] = await shown(page, "#chosen"), y = (mark.top + mark.bottom) / 2;
    await page.mouse.move(mark.left + 1, y);
    await page.mouse.down();
    await page.mouse.move(mark.left + 60, y, { steps: 6 });
    await page.mouse.up();
    expect(await page.evaluate("String(getSelection())")).toMatch(/^A gizm/);
    await expect(page.locator("#chosen")).toHaveAttribute("tabindex", "0");
    await page.mouse.click(mark.left + 90, y);
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
    expect(await page.evaluate(`!!document.activeElement.closest(".atlr-panel")`)).toBe(false);
    // The arrow keys step from passage to passage, but not while a film is being wound with them.
    await page.locator("#film").focus();
    await page.keyboard.press("ArrowRight");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
    await page.evaluate("document.activeElement.blur()");
    await page.keyboard.press("ArrowRight");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a02c0de");
  });

  test("a quote that the list cuts short is whole in the panel", async ({ page }) => {
    await definedAs(page, (mark) => mark("The frame group of a gizmo is the group of matrices that keep all of its weights and the order of its frames"), true);
    const quote = panelPassage(page).locator(".atlr-clamp .articles-quote");
    await expect(quote).toContainText("keep all of its weights and the order of its frames");
    await expect(quote.locator("[data-quote-cut]")).toHaveCount(0);
  });

  test("shown whole, a quote with a long formula scrolls in its own box, and the sheet stays where it is", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await withParts(page, `<p><mark class="atl" data-p="9a01c0de" data-status="formalized">The weights add up to ${newMath(false, Array(24).fill("<mi>u</mi>").join("<mo>+</mo>"))} here.</mark></p>`);
    await page.goto(`${MATRIX}#p-9a01c0de`);
    await page.reload();
    const card = page.locator("#atlr-pp-9a01c0de"), quote = card.locator(".atlr-clamp .articles-quote"), more = card.locator(".atlr-more");
    const look = () => page.evaluate(`(() => { const q = document.querySelector("#atlr-pp-9a01c0de .atlr-clamp .articles-quote"), p = document.querySelector(".atlr-panel");
      return { hidden: q.scrollWidth - q.clientWidth > 10, scrolls: getComputedStyle(q).overflowX, stop: q.getAttribute("tabindex"), fades: getComputedStyle(q).maskImage !== "none", sheet: p.scrollWidth - p.clientWidth }; })()`);
    await expect(more).toHaveText("Show all");
    expect(await look()).toEqual({ hidden: true, scrolls: "hidden", stop: null, fades: false, sheet: 0 });
    await more.click();
    expect(await look()).toEqual({ hidden: true, scrolls: "auto", stop: "0", fades: true, sheet: 0 });
    await quote.evaluate((node) => { (node as unknown as { scrollLeft: number }).scrollLeft = 99_999; });
    await expect.poll(look).toMatchObject({ fades: false });
    // Where the turned phone has room for the whole of it, nothing scrolls and nothing fades.
    await page.setViewportSize({ width: 960, height: 420 });
    await expect.poll(look).toEqual({ hidden: false, scrolls: "auto", stop: null, fades: false, sheet: 0 });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect.poll(look).toMatchObject({ hidden: true, stop: "0", fades: true });
    await more.click();
    await expect.poll(look).toEqual({ hidden: true, scrolls: "hidden", stop: null, fades: false, sheet: 0 });
  });

  test("in a quote cut to three lines a display formula's parts run on with the words, and stand by themselves once it is shown whole", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${MATRIX}#p-9a01c0de`);
    const card = page.locator("#atlr-pp-9a01c0de"), quote = card.locator(".atlr-clamp .articles-quote"), more = card.locator(".atlr-more");
    await expect(quote).toBeVisible();
    // As the store's verified text is drawn (articles-math renderQuote): Safari ended the cut quote at a part that is a box of its own.
    await quote.locator("mark").evaluate((node) => {
      const part = (from: number) => `<span class="m-chunk">${Array.from({ length: 14 }, (_, i) => `<i>a</i><sub>${from + i}</sub>`).join(" + ")}</span>`;
      (node as unknown as { innerHTML: string }).innerHTML = `The weights add up to <span class="articles-math-display"><span class="articles-math">${part(1)} ${part(15)}</span></span> on every frame of the gizmo.`;
    });
    // Another width, and the quote is measured anew.
    await page.setViewportSize({ width: 380, height: 844 });
    await expect(more).toBeVisible();
    const drawn = () => quote.locator(".articles-math-display, .m-chunk").evaluateAll((nodes) =>
      nodes.map((node) => (globalThis as unknown as { getComputedStyle(e: unknown): { display: string } }).getComputedStyle(node).display));
    expect(await drawn()).toEqual(["inline", "inline", "inline"]);
    await more.click();
    expect(await drawn()).toEqual(["block", "inline-block", "inline-block"]);
    await more.click();
    expect(await drawn()).toEqual(["inline", "inline", "inline"]);
  });

  test("in Safari's engine a cut quote with a formula drawn from TeX is laid out a second time, and once more whenever its height changes by itself", async ({ page }) => {
    await page.addInitScript("window.GestureEvent = function () {}");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${MATRIX}#p-9a01c0de`);
    const quote = page.locator("#atlr-pp-9a01c0de .atlr-clamp .articles-quote"), more = page.locator("#atlr-pp-9a01c0de .atlr-more");
    await expect(quote).toBeVisible();
    await quote.evaluate((node) => {
      (node as unknown as { innerHTML: string }).innerHTML = `The weights add up to <span class="articles-math"><i>a</i><sub>1</sub></span> ${"on every frame of the gizmo ".repeat(20)}`;
    });
    await page.evaluate(`window.again = 0; new MutationObserver((seen) => { window.again += seen.length; }).observe(document.querySelector("#atlr-pp-9a01c0de .atlr-clamp .articles-quote"), { attributes: true, attributeFilter: ["style"] })`);
    const again = () => page.evaluate("window.again") as Promise<number>;
    // Another width, and the quote is measured anew.
    await page.setViewportSize({ width: 380, height: 844 });
    await expect.poll(again).toBeGreaterThan(0);
    await page.waitForTimeout(400);
    // At rest it is left alone. (That engine lays the page out again by itself; here a style does it.)
    const before = await again();
    await page.waitForTimeout(400);
    expect(await again()).toBe(before);
    await page.addStyleTag({ content: "#atlr-pp-9a01c0de .articles-quote { line-height: 31px; }" });
    await expect.poll(again).toBeGreaterThan(before);
    await page.waitForTimeout(300);
    const after = await again();
    await page.waitForTimeout(400);
    expect(await again()).toBe(after);
    // Shown whole it is not cut.
    await more.click();
    await page.waitForTimeout(300);
    await expect(more).toHaveText("Show less");
    expect(await again()).toBe(after);
  });

  test("the way back to all passages is written out, however narrow the panel", async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 900 });
    await page.goto(GIZMO);
    if (/^All/.test((await page.locator("#atlr-scope").textContent())!)) await page.locator("#atlr-scope").click();
    await shownRows(page).nth(2).click();
    const back = page.locator("#atlr-back");
    await expect(back).toHaveText("← All passages");
    expect(await back.evaluate((node) => { const n = node as unknown as { scrollWidth: number; clientWidth: number }; return n.scrollWidth - n.clientWidth; })).toBeLessThanOrEqual(0);
  });

  test("what scrolls sideways fades out where it goes on, and neither with the focus nor on paper", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await withParts(page, `<table id="wide"><tbody><tr>${"<td>a&nbsp;row&nbsp;of&nbsp;gizmo&nbsp;weights</td>".repeat(6)}</tr></tbody></table>`);
    const wide = page.locator("#wide");
    const sides = async (across: number) => {
      await wide.evaluate((node, left) => { (node as unknown as { scrollLeft: number }).scrollLeft = left; }, across);
      return () => wide.evaluate((node) => {
        const g = globalThis as unknown as { getComputedStyle(e: unknown): { maskImage: string } }, n = node as unknown as { classList: { contains(c: string): boolean } };
        return [n.classList.contains("atlr-on-left"), n.classList.contains("atlr-on-right"), g.getComputedStyle(node).maskImage !== "none"];
      });
    };
    await expect.poll(await sides(0)).toEqual([false, true, true]);
    await expect.poll(await sides(120)).toEqual([true, true, true]);
    await expect.poll(await sides(99_999)).toEqual([true, false, true]);
    // How far is not handed down to what stands in the box: Safari would draw a formula's braces small at every change.
    const far = (selector: string) => page.locator(selector).first().evaluate((node) =>
      ["l", "r"].map((side) => (globalThis as unknown as { getComputedStyle(e: unknown): { getPropertyValue(n: string): string } }).getComputedStyle(node).getPropertyValue(`--atlr-on-${side === "l" ? "left" : "right"}`)));
    expect(await far("#wide")).toEqual(["60px", "0px"]);
    expect(await far("#wide td")).toEqual(["0px", "0px"]);
    await page.emulateMedia({ media: "print" });
    await expect(wide).toHaveCSS("mask-image", "none");
    await page.emulateMedia({ media: "screen" });
    await wide.focus();
    await expect(wide).toHaveCSS("mask-image", "none");
  });

  test("on paper the article stands alone and dark on white, whatever the screen shows", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await page.goto(`${MATRIX}#p-9a01c0de`);
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.evaluate(`window.dispatchEvent(new Event("beforeprint"))`);
    await page.emulateMedia({ media: "print", colorScheme: "dark" });
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    for (const part of [".wl-header", ".atlr-panel", ".atlr-switch", ".atlr-panel-toggle"]) await expect(page.locator(part).first(), part).toBeHidden();
    await expect(page.locator("#atlr-article")).toBeVisible();
    await expect(page.locator("#atlr-article mark.atl").first()).toBeVisible();
    await page.evaluate(`window.dispatchEvent(new Event("afterprint"))`);
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  });

  test("a picture that Wikimedia refuses is asked for once more", async ({ page }) => {
    let asked = 0;
    await page.route("https://upload.wikimedia.org/**", (route) => (asked += 1) === 1 ? route.abort()
      : route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120"/>' }));
    await withParts(page, '<p><img id="plot" alt="A plot of the gizmo" width="240" height="120" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Gizmo.svg"></p>');
    await expect(page.locator("#atlr-article .atlr-img-alt")).toHaveText("A plot of the gizmo");
    await expect(page.locator("#atlr-article .atlr-img-alt")).toHaveCount(0, { timeout: 8_000 });
    await expect(page.locator("#plot")).toBeVisible();
    expect(asked).toBe(2);
  });

  test("a page read at the words that stand for a picture stays where it is when the picture comes after all", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const asked = new Map<string, number>();
    await page.route("https://upload.wikimedia.org/**", (route) => {
      const url = route.request().url(), times = (asked.get(url) ?? 0) + 1;
      asked.set(url, times);
      return times === 1 ? route.abort() : route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120"/>' });
    });
    const plot = (id: string) => `<p id="${id}"><img alt="A plot of the gizmo" width="240" height="120" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/${id}.svg"></p>`;
    await withParts(page, `${LONG.replace('<p id="long-9">', `${plot("one")}${plot("two")}<p id="long-9">`)}`);
    await expect(page.locator("#atlr-article .atlr-img-alt")).toHaveCount(2);
    const header = await page.evaluate(`document.querySelector(".wl-ctx").getBoundingClientRect().bottom`) as number;
    await readAt(page, "one", header + 4);
    await page.waitForTimeout(400);
    const from = await page.evaluate("scrollY");
    await expect(page.locator("#atlr-article .atlr-img-alt")).toHaveCount(0, { timeout: 8_000 });
    await page.waitForTimeout(300);
    expect(await page.evaluate("scrollY")).toBe(from);
    expect(Math.abs(await topOf(page, "one") - header - 4)).toBeLessThanOrEqual(2);
  });

  // The first request for a picture waits until refuse() is called, and fails; the second one is answered, when again() is done.
  async function refusedOnce(page: Page, width: number, height: number, again: () => Promise<void> = async () => {}): Promise<() => void> {
    let refuse = () => {}, asked = 0;
    const wait = new Promise<void>((go) => { refuse = go; });
    await page.unroute("https://upload.wikimedia.org/**");
    await page.route("https://upload.wikimedia.org/**", async (route) => {
      if ((asked += 1) > 1) {
        await again();
        return route.fulfill({ contentType: "image/svg+xml", body: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"/>` });
      }
      await wait;
      return route.abort();
    });
    return refuse;
  }

  test("a page stays where it is when the picture that fills the window is refused, also while the phone is turned, and when it comes after all", async ({ page }) => {
    const words = page.locator("#atlr-article .atlr-img-alt"), at = () => page.evaluate("scrollY") as Promise<number>;
    let there = 0;
    for (const during of [false, true]) {
      await page.setViewportSize({ width: 844, height: 390 });
      const refuse = await refusedOnce(page, 700, 900);
      await withParts(page, LONG.replace('<p id="long-9">', '<p><img id="tall" alt="A gizmo from top to toe" width="700" height="900" loading="lazy" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Tall.svg"></p><p id="long-9">'));
      await wheelTick(page, 1);
      await page.evaluate(`window.scrollBy(0, document.getElementById("tall").getBoundingClientRect().top + 240)`);
      await page.waitForTimeout(400);
      await page.setViewportSize({ width: 390, height: 844 });
      if (!during) {
        await page.waitForTimeout(400);
        there = await at();
      }
      refuse();
      await expect(words).toHaveCount(1);
      await page.waitForTimeout(400);
      expect(Math.abs(await at() - there), `refused, ${during}`).toBeLessThanOrEqual(2);
      await expect(words).toHaveCount(0, { timeout: 8_000 });
      await page.waitForTimeout(400);
      expect(Math.abs(await at() - there), `come, ${during}`).toBeLessThanOrEqual(2);
    }
  });

  test("a phone turned at the moment when a refused picture comes after all keeps the reader's place, at the words that stood for it and beside them", async ({ page }) => {
    const words = page.locator("#atlr-article .atlr-img-alt"), at = () => page.evaluate("scrollY") as Promise<number>;
    // At 240 px of the picture its words are in the window, at 480 px they are above it.
    for (const far of [240, 480]) {
      let there = 0;
      for (const during of [false, true]) {
        let asked = () => {}, answer = () => {};
        const again = new Promise<void>((go) => { asked = go; }), wait = new Promise<void>((go) => { answer = go; });
        await page.setViewportSize({ width: 844, height: 390 });
        const refuse = await refusedOnce(page, 700, 900, () => { asked(); return wait; });
        await withParts(page, LONG.replace('<p id="long-9">', '<p><img id="tall" alt="A gizmo from top to toe" width="700" height="900" loading="lazy" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Tall.svg"></p><p id="long-9">'));
        await wheelTick(page, 1);
        await page.evaluate(`window.scrollBy(0, document.getElementById("tall").getBoundingClientRect().top + ${far})`);
        await page.waitForTimeout(400);
        refuse();
        await expect(words).toHaveCount(1);
        await again;
        if (!during) {
          answer();
          await expect(words).toHaveCount(0);
          await page.waitForTimeout(400);
        }
        await page.setViewportSize({ width: 390, height: 844 });
        answer();
        await expect(words).toHaveCount(0);
        await page.waitForTimeout(400);
        if (during) expect(Math.abs(await at() - there), `${far}`).toBeLessThanOrEqual(2);
        else there = await at();
      }
    }
  });

  test("the reader's place is not looked for in what is hidden meanwhile", async ({ page }) => {
    await page.setViewportSize({ width: 844, height: 390 });
    const refuse = await refusedOnce(page, 240, 120), words = page.locator("#atlr-article .atlr-img-alt"), at = () => page.evaluate("scrollY") as Promise<number>;
    await withParts(page, LONG.replace('<p id="long-9">', '<p><img alt="A plot of the gizmo" width="240" height="120" loading="lazy" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Gizmo.svg"></p><p id="long-9">'));
    await readAt(page, "long-12", 0);
    await page.waitForTimeout(400);
    // As in Safari, which does not keep the page in its place by itself.
    await page.evaluate(`for (const box of [document.documentElement, document.body]) box.style.overflowAnchor = "none"`);
    // Turned, the page is put back at a letter of the paragraph, which then goes.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(400);
    await page.evaluate(`document.getElementById("long-12").style.display = "none"`);
    await page.waitForTimeout(400);
    const there = await at();
    refuse();
    await expect(words).toHaveCount(1);
    await page.waitForTimeout(400);
    expect(Math.abs(await at() - there)).toBeLessThanOrEqual(2);
  });

  test("a formula that was scrolled sideways in a box of one column stays there when a picture is refused, and when it comes after all", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const refuse = await refusedOnce(page, 240, 120), words = page.locator("#atlr-article .atlr-img-alt");
    await withParts(page, `<table class="wikitable" id="proof"><tbody><tr><td><p>The weights add up:</p>${newMath(true, Array(24).fill("<mi>u</mi>").join("<mo>+</mo>"))}</td></tr></tbody></table>`
      + '<p><img alt="A plot of the gizmo" width="240" height="120" loading="lazy" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Gizmo.svg"></p>');
    const formula = page.locator("#proof .mwe-math-element-block").first();
    const across = (to?: number) => formula.evaluate((node, left) => { const box = node as unknown as { scrollLeft: number }; if (left !== undefined) box.scrollLeft = left; return box.scrollLeft; }, to);
    expect(await across(70)).toBe(70);
    refuse();
    await expect(words).toHaveCount(1);
    await page.waitForTimeout(400);
    expect(await across()).toBe(70);
    await expect(words).toHaveCount(0, { timeout: 8_000 });
    await page.waitForTimeout(400);
    expect(await across()).toBe(70);
  });

  test("a table that was scrolled sideways stays there when the phone is turned, and when it is turned back", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await withParts(page, `<table class="wikitable" id="weights"><tbody><tr>${Array.from({ length: 24 }, (_, i) => `<td>gizmo ${i}</td>`).join("")}</tr></tbody></table>`);
    const across = (to?: number) => page.locator("#weights").evaluate((node, left) => { const box = node as unknown as { scrollLeft: number }; if (left !== undefined) box.scrollLeft = left; return box.scrollLeft; }, to);
    expect(await across(300)).toBe(300);
    // On its side the table scrolls by its class (atlr-wide), upright by the style rule for phones.
    for (const [width, height] of [[844, 390], [390, 844]]) {
      await page.setViewportSize({ width: width!, height: height! });
      await page.waitForTimeout(400);
      expect(await across(), `${width}`).toBe(300);
    }
  });

  test("a table that grows because words stand in for its signs scrolls in its own box, and leaves the reader's place alone", async ({ page }) => {
    await page.setViewportSize({ width: 1100, height: 800 });
    let fail = () => {}, wait: Promise<void>;
    const hold = () => { wait = new Promise((go) => { fail = go; }); };
    hold();
    await page.route("https://upload.wikimedia.org/**", async (route) => { await wait; await route.abort(); });
    const cell = (alt: string, w: number, h: number) => `<td><img alt="${alt}" width="${w}" height="${h}" loading="lazy" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Gone.svg"></td>`;
    await withParts(page, `<table id="signs"><tbody><tr>${cell("Gizmotronicality", 20, 20).repeat(9)}</tr></tbody></table><table id="plates"><tbody><tr>${cell("A gizmo", 200, 60).repeat(5)}</tr></tbody></table>${LONG}`);
    const [plates] = await shown(page, "#plates");
    expect((await shown(page, "#signs"))[0]).toMatchObject({ stop: null });
    // The page has noted one place, and the reader is on the way to the next.
    await wheelTick(page, 1);
    await page.evaluate(`window.scrollBy(0, document.getElementById("long-1").getBoundingClientRect().top - 300)`);
    await page.waitForTimeout(400);
    await page.evaluate(`window.scrollBy(0, document.getElementById("long-4").getBoundingClientRect().top - 300)`);
    fail();
    await expect(page.locator("#signs")).toHaveAttribute("tabindex", "0");
    const [signs] = await shown(page, "#signs"), [article] = await shown(page, ".mw-parser-output");
    expect(signs.hidden).toBeGreaterThan(10);
    expect(signs.right).toBeLessThanOrEqual(article.right + 1);
    expect(Math.abs(await topOf(page, "long-4") - 300)).toBeLessThanOrEqual(3);
    // A picture's words take the picture's room, so a table of pictures stays as it was.
    await expect(page.locator("#plates .atlr-img-alt")).toHaveCount(5);
    const [after] = await shown(page, "#plates");
    expect([after.right - after.left, after.bottom - after.top, after.stop]).toEqual([plates.right - plates.left, plates.bottom - plates.top, null]);
    // Nor does it throw a page back that is rolling just then: 100 frames of 30 px are 3,000 px.
    hold();
    await page.reload();
    await page.evaluate("window.scrollTo(0, 400)");
    const rolled = page.evaluate(`new Promise((done) => { const at = () => document.getElementById("long-9").getBoundingClientRect().top, from = at(); let n = 0;
      const roll = () => { window.scrollBy(0, 30); if (++n < 100) requestAnimationFrame(roll); else requestAnimationFrame(() => done(Math.round(from - at()))); }; roll(); })`) as Promise<number>;
    await page.waitForTimeout(300);
    fail();
    expect(Math.abs(await rolled - 3000)).toBeLessThanOrEqual(5);
    await expect(page.locator("#signs")).toHaveAttribute("tabindex", "0");
    // One who scrolls such a box with the keys stays in it when another picture fails.
    await page.locator("#signs").focus();
    await page.evaluate(`document.getElementById("long-9").insertAdjacentHTML("beforebegin", '<p><img id="late" alt="A late gizmo" width="200" height="60" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Late.svg"></p>')`);
    await expect(page.locator("#late + .atlr-img-alt")).toHaveCount(1);
    await page.waitForTimeout(400);
    await expect(page.locator("#signs")).toBeFocused();
    await page.setViewportSize({ width: 390, height: 800 });
    await page.waitForTimeout(400);
    await expect(page.locator("#signs")).toBeFocused();
  });

  test("a formula in a line beside a tall box stays in its line, and scrolls", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const sum = newMath(false, Array(24).fill("<mi>u</mi>").join("<mo>+</mo>"));
    await withParts(page, `<table class="infobox" id="tall" style="float:right;clear:both;width:300px;height:900px"><tbody><tr><td>What a gizmo weighs</td></tr></tbody></table>`
      + `<p id="line">The weights add up to ${sum} here.</p><div style="clear:both"></div>`);
    const [tall] = await shown(page, "#tall"), [box] = await shown(page, "#line .mwe-math-element-inline");
    expect(box.top).toBeLessThan(tall.top + 200);
    expect(box.right).toBeLessThanOrEqual(tall.left + 1);
    expect(box.hidden).toBeGreaterThan(10);
    expect(box.stop).toBe("0");
    // On paper, where nothing scrolls, it goes below the box, whole.
    await page.emulateMedia({ media: "print" });
    expect((await shown(page, "#line .mwe-math-element-inline"))[0].hidden).toBeLessThanOrEqual(1);
  });

  test("on a phone a proof in a box of one column has the width of the column, and only its long formulas scroll", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const sum = (block: boolean) => newMath(block, Array(24).fill("<mi>u</mi>").join("<mo>+</mo>")), words = "The weights of the gizmos are added one after the other. ";
    await withParts(page, `<table class="wikitable" id="proof"><tbody><tr><th>Proof of what a gizmo weighs</th></tr><tr><td><p id="words">${words.repeat(4)}</p>${sum(true)}<p id="line">They add up to ${sum(false)} here.</p></td></tr></tbody></table>`
      + `<table class="wikitable" id="columns"><tbody><tr><td>${words}</td><td>${sum(false)}</td></tr></tbody></table>`);
    const [article] = await shown(page, ".mw-parser-output"), [proof] = await shown(page, "#proof");
    expect(proof).toMatchObject({ stop: null, display: "block" });
    expect(proof.hidden).toBeLessThanOrEqual(1);
    for (const part of ["#proof", "#words", "#line"]) expect((await shown(page, part))[0].right, part).toBeLessThanOrEqual(article.right + 1);
    for (const kind of ["block", "inline"]) {
      const [box] = await shown(page, `#proof .mwe-math-element-${kind}`);
      expect(box, kind).toMatchObject({ overflow: "auto", stop: "0" });
      expect(box.hidden, kind).toBeGreaterThan(10);
      expect(box.right, kind).toBeLessThanOrEqual(proof.right);
    }
    // A table of several columns scrolls as a whole, as before.
    expect((await shown(page, "#columns"))[0]).toMatchObject({ stop: "0" });
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect.poll(async () => (await shown(page, "#proof"))[0].display).toBe("table");
  });

  test("a framed picture is as wide as its picture, and its caption stands under it on several lines", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const picture = '<img alt="" width="180" height="40" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">';
    const caption = "<figcaption>A gizmo, seen from the side on which its weight is given in small letters</figcaption>";
    await withParts(page, `<figure typeof="mw:File/Thumb" id="frame"><a>${picture}</a>${caption}</figure><figure class="mw-halign-center" typeof="mw:File/Thumb" id="middle"><a>${picture}</a>${caption}</figure>`
      + `<figure typeof="mw:File/Frameless" id="bare"><a>${picture}</a>${caption}</figure>`);
    for (const id of ["#frame", "#middle"]) {
      const [frame] = await shown(page, id), [words] = await shown(page, `${id} figcaption`);
      expect(frame.width, id).toBeLessThanOrEqual(192);
      expect(words.bottom - words.top, id).toBeGreaterThan(40);
    }
    // One without a frame has no caption on Wikipedia either.
    expect((await shown(page, "#bare figcaption"))[0].display).toBe("none");
  });

  test("a plain table keeps the gaps between its cells, a wikitable has none; what lost its template's styles is drawn all the same", async ({ page }) => {
    const table = (id: string, kind: string) => `<table id="${id}"${kind}><tbody><tr><td>One</td><td>two</td></tr></tbody></table>`;
    await withParts(page, `${table("plain", "")}${table("lined", ' class="wikitable"').replace("two", table("within", ""))}`
      + '<p>A <span class="sfrac tion" id="half" role="math"><span class="num">1</span><span class="sr-only">/</span><span class="den">2</span></span> gizmo, '
      + '<span class="texhtml" id="letters">x</span>, <b><span class="texhtml" id="bold">y</span></b>, <span class="rt-commentedText oo-ui-icon-volumeUp" id="play"></span></p>'
      + '<p><span class="sfrac tion" id="marked"><span class="num"><mark class="atl" data-p="9a01c0de" data-status="formalized">1</mark></span><span class="den"><mark class="atl" data-p="9a01c0de" data-status="formalized">2</mark></span></span></p>'
      + '<table class="infobox" id="box"><tbody><tr><th class="infobox-label">Weight</th><td class="infobox-data">one<br>or two</td></tr><tr><td colspan="2" class="infobox-below">Gizmos</td></tr></tbody></table>');
    const [one, two] = await shown(page, "#plain td"), [left, right] = await shown(page, "#lined > * > * > td");
    expect(two.left - one.right).toBeGreaterThanOrEqual(1);
    expect(right.left - left.right).toBeLessThanOrEqual(0);
    // A plain table in a cell of a wikitable has no lines of its own.
    expect([left.borderRight, (await shown(page, "#within td"))[0].borderRight]).toEqual([1, 0]);
    const [over] = await shown(page, "#half .num"), [under] = await shown(page, "#half .den");
    expect(under.top).toBeGreaterThanOrEqual(over.bottom - 1);
    await expect(page.locator("#half .num")).toHaveCSS("border-bottom-style", "solid");
    await expect(page.locator("#letters")).toHaveCSS("font-family", /Times/);
    await expect(page.locator("#bold")).toHaveCSS("font-weight", "700");
    // A highlight's stroke under the number above would run through the bar.
    await expect(page.locator("#marked .num mark")).toHaveCSS("border-bottom-color", "rgba(0, 0, 0, 0)");
    await expect(page.locator("#marked .den mark")).not.toHaveCSS("border-bottom-color", "rgba(0, 0, 0, 0)");
    const [play] = await shown(page, "#play");
    expect([play.width, play.bottom - play.top]).toEqual([16, 14]);
    await expect(page.locator("#play")).toHaveCSS("clip-path", /^path\(/);
    await expect(page.locator("#box .infobox-label")).toHaveCSS("text-align", "left");
    await expect(page.locator("#box .infobox-below")).toHaveCSS("text-align", "center");
    // On paper the ground behind small numbers goes: a browser that leaves grounds out paints it white, over the bar.
    const ground = () => page.locator("#marked .num mark").evaluate((node) => {
      const s = (globalThis as unknown as { getComputedStyle(e: unknown): Record<string, string> }).getComputedStyle(node);
      return s.backgroundImage !== "none" || s.backgroundColor !== "rgba(0, 0, 0, 0)";
    });
    expect(await ground()).toBe(true);
    await page.emulateMedia({ media: "print" });
    expect(await ground()).toBe(false);
    await page.emulateMedia({ media: "screen" });
    // A phone has no room for gaps between the cells of a plain table.
    await page.setViewportSize({ width: 390, height: 844 });
    const [near, next] = await shown(page, "#plain td");
    expect(next.left - near.right).toBeLessThanOrEqual(0.5);
  });

  test("where only Safari's engine errs, a sign joins its letter, and brackets and bars are put in anew when a style changes", async ({ page }) => {
    // The script knows that engine by an event which only it has.
    await page.addInitScript("window.GestureEvent = function () {}");
    const bar = (body: string, more = ' stretchy="false"') => `<mover>${body}<mo${more}>¯</mo></mover>`;
    const half = "<mfrac><mn>1</mn><mn>2</mn></mfrac>";
    await withParts(page, `<p>${newMath(false, "<mover></mover><munder></munder>")}</p><p id="square">${newMath(false, `<msup>${bar("<mi>x</mi>")}<mn>2</mn></msup><mo>+</mo>${half}${half}`)}</p>`
      + `<p id="bold">${newMath(false, '<mover><mtext mathvariant="bold">\u{1D431}</mtext><mo>˙</mo></mover>')}</p>`
      + `<p id="pair">${newMath(false, `<mrow data-mjx-texclass="OPEN"><mo>(</mo></mrow><mi>n</mi><mrow data-mjx-texclass="CLOSE"><mo>)</mo></mrow><mo>=</mo>${bar("<mrow><mi>a</mi><mi>b</mi></mrow>", ' id="long"')}`)}</p>`);
    await expect(page.locator("#square msup > mi")).toHaveText("\u{1D465}\u0304");
    await expect(page.locator("#square mfrac + mspace + mfrac")).toHaveCount(1);
    // A bold letter set as text stays bold and upright.
    await expect(page.locator("#bold mi")).toHaveText("\u{1D431}\u0307");
    await expect(page.locator("#pair mrow[data-mjx-texclass] > mo:only-child")).toHaveCount(0);
    await expect(page.locator("#pair mo").first()).toHaveText("(");
    // The bar over an expression is written as the low line there, which lies close; it is a new node's worth of work after each change.
    await expect(page.locator("#long")).toHaveText("_");
    expect(await page.evaluate(`new Promise((done) => {
      new MutationObserver((seen) => done(seen.some((it) => [...it.addedNodes].some((node) => node.id === "long")))).observe(document.getElementById("pair"), { childList: true, subtree: true });
      document.documentElement.setAttribute("data-theme", document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");
      setTimeout(() => done(false), 3000); })`)).toBe(true);
    // The formulas of the panel's quote are put in anew as well, and the quote is measured anew after them: Safari ends it below its first line otherwise.
    await page.goto(`${MATRIX}#p-9a01c0de`);
    await page.reload();
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-9a01c0de");
    await page.waitForTimeout(500);
    expect(await page.evaluate(`new Promise((done) => {
      const quote = document.querySelector("#atlr-pp-9a01c0de .atlr-clamp .articles-quote");
      new MutationObserver((seen) => done(seen.some((it) => it.target === quote))).observe(quote, { attributes: true, attributeFilter: ["style"] });
      document.documentElement.setAttribute("data-theme", document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark");
      setTimeout(() => done(false), 3000); })`)).toBe(true);
  });

  test("in Safari's engine a determinant's bars are as high as its rows, and a bar or a hat stands close over its letter", async ({ page }) => {
    await page.addInitScript("window.GestureEvent = function () {}");
    const row = (...cells: number[]) => `<mtr>${cells.map((n) => `<mtd><mn>${n}</mn></mtd>`).join("")}</mtr>`;
    const barred = (rows: string, more = "") => `<mrow data-mjx-texclass="INNER"><mo data-mjx-texclass="OPEN"${more}>|</mo><mtable>${rows}</mtable><mo data-mjx-texclass="CLOSE">|</mo></mrow>`;
    const over = (body: string, sign: string) => `<mover>${body}<mo stretchy="false">${sign}</mo></mover>`;
    // (A sign with no letter under it, first of all, must not keep the script from the rest.)
    await withParts(page, `<p>${newMath(false, over("", "¯"))}</p><p id="two">${newMath(false, barred(row(1, 2) + row(3, 4)))}</p><p id="one">${newMath(false, barred(row(1, 2)))}</p>`
      + `<p id="own">${newMath(false, barred(row(1, 2) + row(3, 4), ' minsize="3em"'))}</p>`
      + `<p id="signs">${newMath(false, `${over("<mi>x</mi>", "¯")}<mo>+</mo>${over("<mi>p</mi>", "^")}<mo>+</mo>${over("<mi>q</mi>", "~")}`)}</p><p id="long">${newMath(false, over("<mrow><mi>A</mi><mi>B</mi></mrow>", "¯"))}</p>`);
    // The font has no bar between one line and 1.9 em; one row needs none, and what the formula itself says is left.
    const sizes = (id: string) => page.locator(`${id} mo[data-mjx-texclass]`).evaluateAll((nodes) => nodes.map((node) => (node as unknown as { getAttribute(n: string): string | null }).getAttribute("minsize")));
    expect(await sizes("#two")).toEqual(["1.9em", "1.9em"]);
    expect(await sizes("#one")).toEqual([null, null]);
    expect(await sizes("#own")).toEqual(["3em", "1.9em"]);
    // Only the ink moves down to the letter: no box changes. A bar over several letters stands where it did.
    const tops = (id: string) => page.locator(`${id} mover > mo`).evaluateAll((nodes) => nodes.map((node) => (node as unknown as { style: { position: string; top: string } }).style).map((s) => [s.position, s.top]));
    // (The keyboard's own hat has its ink lower than the font's, and its tilde stands close as it is.)
    expect(await tops("#signs")).toEqual([["relative", "0.3em"], ["relative", "0.1em"], ["", ""]]);
    expect(await tops("#long")).toEqual([["", ""]]);
  });

  test("in Safari's engine the marks are drawn anew when the system goes dark and when the browser brings the page back", async ({ page }) => {
    await page.addInitScript("window.GestureEvent = function () {}");
    // The reader has chosen a theme, so the page does not follow the system: only its layout is made anew.
    await page.addInitScript('localStorage.setItem("wl-theme", "light")');
    await page.emulateMedia({ colorScheme: "light" });
    await withParts(page, `<p id="braced">${newMath(false, '<munder><mrow><mi>a</mi><mo>+</mo><mi>b</mi></mrow><mo id="brace">⏟</mo></munder>')}</p>`);
    await page.waitForTimeout(500);
    await page.evaluate(`window.drawn = 0; new MutationObserver((seen) => { if (seen.some((it) => [...it.addedNodes].some((node) => node.id === "brace"))) window.drawn += 1; })
      .observe(document.getElementById("braced"), { childList: true, subtree: true })`);
    await page.emulateMedia({ colorScheme: "dark" });
    await expect.poll(() => page.evaluate("window.drawn")).toBe(1);
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    // An ordinary arrival needs nothing; the way back to a page that was kept does.
    await page.evaluate(`window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: false }))`);
    await page.waitForTimeout(200);
    expect(await page.evaluate("window.drawn")).toBe(1);
    await page.evaluate(`window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }))`);
    await expect.poll(() => page.evaluate("window.drawn")).toBe(2);
  });

  test("a picture that comes late has the braces of the formulas drawn anew in Safari's engine", async ({ page }) => {
    await page.addInitScript("window.GestureEvent = function () {}");
    let come = () => {}, asked = 0;
    const wait = new Promise<void>((go) => { come = go; });
    await page.route("https://upload.wikimedia.org/**", async (route) => {
      if ((asked += 1) === 1) return route.abort();
      await wait;
      return route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120"/>' });
    });
    await withParts(page, `<p id="braced">${newMath(false, '<munder><mrow><mi>a</mi><mo>+</mo><mi>b</mi></mrow><mo id="brace">⏟</mo></munder>')}</p>`
      + '<p><img id="plot" alt="A plot of the gizmo" width="240" height="120" src="https://upload.wikimedia.org/wikipedia/commons/a/ab/Gizmo.svg"></p>');
    await expect(page.locator("#atlr-article .atlr-img-alt")).toHaveCount(1);
    await expect.poll(() => asked, { timeout: 8_000 }).toBe(2);
    // By now the page has long come to rest: what follows is the picture's doing.
    await page.waitForTimeout(500);
    await page.evaluate(`window.drawn = 0; new MutationObserver((seen) => { if (seen.some((it) => [...it.addedNodes].some((node) => node.id === "brace"))) window.drawn += 1; })
      .observe(document.getElementById("braced"), { childList: true, subtree: true })`);
    come();
    await expect(page.locator("#atlr-article .atlr-img-alt")).toHaveCount(0);
    await expect.poll(() => page.evaluate("window.drawn")).toBeGreaterThan(0);
    // And that is the end of it: drawing the brace anew does not set off another round.
    await page.waitForTimeout(600);
    const rounds = await page.evaluate("window.drawn") as number;
    expect(rounds).toBeLessThanOrEqual(3);
    await page.waitForTimeout(600);
    expect(await page.evaluate("window.drawn")).toBe(rounds);
  });

  test("the header's search shows the whole of its hint", async ({ page }) => {
    for (const width of [700, 800, 1440]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto(MATRIX);
      const room = await page.locator("#wl-search").evaluate((node) => {
        const g = globalThis as unknown as { document: any; getComputedStyle(e: unknown): Record<string, string> }, n = node as any, s = g.getComputedStyle(node);
        const pen = g.document.createElement("canvas").getContext("2d");
        pen.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
        return n.clientWidth - Number.parseFloat(s.paddingLeft) - Number.parseFloat(s.paddingRight) - pen.measureText(n.placeholder).width;
      });
      expect(room, `${width}`).toBeGreaterThanOrEqual(width < 760 ? -20 : 0);
    }
  });

  test("the About fold says four things, keeps the rest one fold further in, and loses no link", async ({ page }) => {
    await page.goto(WIDGET);
    const fold = page.locator("#articles-about");
    await fold.locator("> summary").click();
    const first = fold.locator(".articles-about-body > .articles-about-sec").first();
    await expect(first.locator("li")).toHaveText([
      /^Wikipedia revision 2002, pinned/,
      /^Searched 5 Lean libraries, pinned 2026-10-17.* Linked here: Batteries df6f786, .*Mathlib bcb35bd, TauCeti 7a3642b\.$/,
      "A language model found these links; the runs are named under More about this page.",
      /^Data: view model \(JSON\) · Literature Links records \(JSONL\) · annotated article on WikiLean · Explore in LitGraph\.$/,
    ]);
    const more = fold.locator("#articles-about-more");
    await expect(more).not.toHaveAttribute("open", "");
    await expect(more.locator("#articles-central")).toBeHidden();
    await more.locator("> summary").click();
    await expect(more.locator("h3")).toHaveText(["The article", "What the colours mean", "How these links were made", "How the text is shown"]);
    await expect(more.locator("#articles-central")).toBeVisible();
    // Every link the fold and the panel's data line had is still on the page.
    for (const href of ["/api/articles/article/1001", "/api/articles/records/1001", "/articles/litgraph/1001",
      "/articles/universe/0e6efcaae05b9aee11c90b919b55052636ee2932901127ea571268dc3a8d6a25", "#p-3fa91c07", `${WIDGET}?view=cards`]) {
      expect(await page.locator(`a[href="${href}"]`).count(), href).toBeGreaterThan(0);
    }
    await expectNoSeriousViolations(page);
  });
});

// ---- the community coverage bundle (issue #173) ----------------------------------------------
//
// The fourth harness listener (e2e/server.ts) serves the /2 store with the Gadget's covered
// theorem stripped of its sealed claim: two proved hasPart links, published "partial". An
// editor says the two together state the passage, and the merged status becomes "formalized"
// without any link being described more strongly than it is.
test.describe("the coverage bundle form", () => {
  const BUNDLE = `http://127.0.0.1:${Number.parseInt(process.env.WIKILEAN_E2E_PORT ?? "4173", 10) + 3}`;
  test.use({ baseURL: BUNDLE });
  // The covered theorem's passage on the card list.
  const PASSAGE = "#p-a41f6c2e";

  test("an editor says two parts together state the passage, and the status follows", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto(`/login?returnTo=${encodeURIComponent(GADGET)}`);
    // The title's brackets are the page's, not a pattern's.
    await expect(page).toHaveURL(new RegExp(`${GADGET.replace(/[()]/g, "\\$&")}$`));
    const passage = page.locator(PASSAGE);
    await expect(passage).toHaveAttribute("data-status", "partial");
    await expectNoSeriousViolations(page);

    // The bundle form, like the Tag form, is in the passage's one control at its foot.
    await passage.locator("details.articles-act > summary").click();
    await passage.getByRole("button", { name: "These together state the passage" }).click();
    const form = passage.locator(".articles-bundle-form");
    await expect(form).toBeVisible();
    await expectNoSeriousViolations(page);
    const rows = form.locator(".articles-bundle-parts > li");
    await expect(rows).toHaveCount(2);
    await rows.nth(0).locator('input[type="checkbox"]').check();
    await rows.nth(0).locator('input[type="text"]').fill("a gadget is connected");
    await rows.nth(1).locator('input[type="checkbox"]').check();
    await rows.nth(1).locator('input[type="text"]').fill("its basepoint has finite degree");
    await form.getByLabel("How the parts together match the passage").selectOption("exactMatch");

    // The first edit's licence is in the form, above its Save, as a first tag's is: one tick,
    // one Save.
    const agreement = form.locator("#articles-cc0");
    await expect(agreement).toBeVisible();
    await agreement.locator("#articles-cc0-box").check();
    await form.getByRole("button", { name: "Save", exact: true }).click();

    // The page reloads: the bundle is one group under the two cards, and the
    // passage is formalized by them together.
    await expect(page.locator(`${PASSAGE} .articles-bundle`)).toHaveCount(1);
    await expect(page.locator(PASSAGE)).toHaveAttribute("data-status", "formalized");
    await expect(page.locator(`${PASSAGE} .articles-bundle .articles-why`))
      .toHaveText("Formalized by 2 parts together:");
    await expect(page.locator(`${PASSAGE} .articles-bundle`)).toContainText("a gadget is connected");
    await expectNoSeriousViolations(page);

    // "As published" is the sealed set, with no bundle and the published status.
    await page.goto(`${GADGET}?overlay=off`);
    await expect(page.locator(`${PASSAGE} .articles-bundle`)).toHaveCount(0);
    await expect(page.locator(PASSAGE)).toHaveAttribute("data-status", "partial");

    // Withdrawing it puts the passage back, and leaves the gravestone.
    await page.goto(GADGET);
    await page.locator(`${PASSAGE} .articles-bundle`).getByRole("button", { name: "Withdraw this" }).click();
    await page.locator(`${PASSAGE} .articles-card-form textarea`).fill("they leave a clause out");
    await page.locator(`${PASSAGE} .articles-card-form`).getByRole("button", { name: "Withdraw this" }).click();
    await expect(page.locator(PASSAGE)).toHaveAttribute("data-status", "partial");
    await expect(page.locator(`${PASSAGE} .articles-bundle.is-removed`)).toContainText("they leave a clause out");
    // No request failed: the licence went with the first save, so the gate never refused one.
    expect(errors).toEqual([]);
  });
  // The Gadget's page links Gadget.connected in Mathlib; the made-up index puts a declaration of
  // the same name in TauCeti. The form fills in neither: it says so and asks.
  test("a name the page and the index place in two libraries asks which; Change uses the same segments", async ({ page }) => {
    const errors = collectPageErrors(page);
    const posts: Array<Record<string, unknown>> = [];
    await page.route("**/api/articles/tag", async (route) => {
      posts.push(JSON.parse(route.request().postData() ?? "{}") as Record<string, unknown>);
      // The server's own refusal of a stale write: its word "stale" is for code, not the person.
      await route.fulfill({ status: 409, json: { ok: false, error: "stale", version: 1 } });
    });
    await page.goto(`/login?returnTo=${encodeURIComponent(GADGET)}`);
    const passage = page.locator(PASSAGE);
    await passage.locator("details.articles-act > summary").click();
    const open = passage.getByRole("button", { name: "Add a Lean link" });
    await open.click();
    const form = passage.locator(".articles-tag-form");
    const field = form.getByRole("combobox", { name: "Declaration" });
    await expect(field).toBeFocused();
    await page.keyboard.type("Gadget.conn");
    await expect(form.getByRole("option")).toHaveText(["Gadget.connectedMathlib", "Gadget.connectedTauCeti", "Gadget.connected_iffMathlib"]);
    await page.keyboard.type("ected");
    await expect(form.locator(".articles-tag-libline")).toHaveText("This name is in more than one library: choose which.");
    await expect(form.getByLabel("Library", { exact: true })).toBeVisible();
    await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
    // Esc closes the list, then the form.
    await page.keyboard.press("Escape");
    await expect(form.getByRole("listbox")).toBeHidden();
    await page.keyboard.press("Escape");
    await expect(form).toBeHidden();
    await expect(open).toBeFocused();
    // Change: the add form's six segments, the link's own relation checked, its meaning beside it.
    const row = await controlsRow(passage, "Gadget.connected");
    await row.getByRole("button", { name: "Change" }).click();
    const change = row.locator(".articles-card-form");
    await expect(change.getByRole("group", { name: "How does this declaration match the passage?" }).getByRole("radio")).toHaveCount(6);
    await expect(change.getByRole("radio", { name: "Part" })).toBeChecked();
    await expect(change.getByRole("radio", { name: "Part" })).toBeFocused();
    await expect(change.locator(".articles-kind-hint")).toHaveText("States one part of it.");
    await page.keyboard.press("ArrowLeft");
    await expect(change.getByRole("radio", { name: "Special case" })).toBeChecked();
    await change.locator("label", { hasText: "More general" }).click();
    await expect(change.locator(".articles-kind-hint")).toHaveText("States a more general result, which implies it.");
    await change.getByRole("button", { name: "Save change" }).click();
    await expect(row.locator(".articles-tag-actions .articles-tag-msg")).toHaveText("Somebody edited this first; reload the page to see their version.");
    // The request the Change form always sent, for this choice.
    expect(posts).toHaveLength(1);
    expect(Object.keys(posts[0]).sort()).toEqual(["base_version", "campaign", "declaration", "library", "pageid", "passage_key", "relation"]);
    expect(posts[0]).toMatchObject({ pageid: 1003, library: "mathlib", declaration: "Gadget.connected", relation: "broadMatch", base_version: 0 });
    expect(errors.filter((e) => !e.includes("409"))).toEqual([]);
  });
});

// ---- phase 1: statements, cut and not checked ------------------------------------------------
//
// The fifth harness listener (e2e/server.ts) serves a store of one statement-only article and
// its marked revision: three statements, outcome "unchecked", no status, and a tagging universe
// nothing has searched. Everything here must hold in light and in dark, with the keyboard.
test.describe("a statement-only article", () => {
  const STATEMENTS = `http://127.0.0.1:${Number.parseInt(process.env.WIKILEAN_E2E_PORT ?? "4173", 10) + 4}`;
  test.use({ baseURL: STATEMENTS });
  const SPROCKET = "/articles/1005/Sprocket_theorem";
  const panelPassage = (page: Page) => page.locator("section.atlr-pp:not([hidden])");

  for (const scheme of ["light", "dark"] as const) {
    test(`the reader, the card list and the list pass axe in ${scheme} mode`, async ({ page }) => {
      const errors = collectPageErrors(page);
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto(SPROCKET);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Sprocket theorem");
      // Every statement is highlighted — neutrally, not by its absence.
      await expect(page.locator("#atlr-article mark.atl")).toHaveCount(3);
      await expectNoSeriousViolations(page);
      // With a statement selected: the panel's card, its words and its tag form.
      await page.locator('#atlr-article mark.atl[data-p="a1b2c3d4"]').click();
      await expect(panelPassage(page)).toHaveCount(1);
      await expectNoSeriousViolations(page);
      await page.goto(`${SPROCKET}?view=cards`);
      await expect(page.getByRole("heading", { name: "Statements", exact: true }).first()).toBeVisible();
      await expectNoSeriousViolations(page);
      await page.goto("/articles");
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Articles");
      await expectNoSeriousViolations(page);
      expect(errors).toEqual([]);
    });
  }

  test("the highlight is neutral and visible, and its colour is not a status colour", async ({ page }) => {
    await page.goto(SPROCKET);
    const mark = page.locator('#atlr-article mark.atl[data-p="a1b2c3d4"]');
    const paint = await mark.evaluate((node) => {
      const style = (Reflect.get(globalThis, "getComputedStyle") as (e: unknown) => Record<string, string>)(node);
      return [style.backgroundColor, style.borderBottomStyle, style.borderBottomWidth];
    });
    // A wash of its own, not the transparent nothing an unread passage gets.
    expect(paint[0]).not.toBe("rgba(0, 0, 0, 0)");
    // Its own pattern: a dashed rule under the line.
    expect(paint[1]).toBe("dashed");
    expect(Number.parseFloat(paint[2])).toBeGreaterThan(0);
    // Selecting it deepens the wash, as it does for every other status.
    const before = paint[0];
    await mark.click();
    const selected = await mark.evaluate((node) =>
      (Reflect.get(globalThis, "getComputedStyle") as (e: unknown) => Record<string, string>)(node).backgroundImage);
    expect(selected).not.toBe("none");
    // Not one of the three status colours: the status is never claimed by colour.
    const statusWash = await page.locator("html").evaluate((root) => {
      const style = (Reflect.get(globalThis, "getComputedStyle") as (e: unknown) => { getPropertyValue(p: string): string })(root);
      return ["--c-formalized", "--c-partial", "--c-not_formalized"].map((name) => style.getPropertyValue(name).trim());
    });
    expect(statusWash.includes(before)).toBe(false);
  });

  test("the panel says the statement is not checked, offers the tag form and no verdict buttons", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto(`/login?returnTo=${encodeURIComponent(SPROCKET)}`);
    await expect(page).toHaveURL(new RegExp(`${SPROCKET}$`));
    await page.locator('#atlr-article mark.atl[data-p="b2c3d4e5"]').click();
    const shown = panelPassage(page);
    await expect(shown).toHaveAttribute("id", "atlr-pp-b2c3d4e5");
    // The box under the title says it, so the title's line does not say it again.
    await expect(shown.locator(".articles-p-st")).toHaveCount(0);
    await expect(shown.locator(".articles-unchecked")).toHaveText("○Not checked yet — no library has been searched for this statement.");
    await expect(shown.locator(".articles-fb")).toHaveCount(0);
    await expect(shown.locator(".articles-card")).toHaveCount(0);
    // Its one control offers the Tag form, and names nothing to confirm or report.
    const control = shown.locator("details.articles-act > summary");
    await expect(control).toHaveText("Add the first Lean declaration…");
    await control.click();
    // With nothing to confirm, the control opens straight onto the form, its field focused.
    await expect(shown.getByRole("form", { name: "Add a Lean link" })).toBeVisible();
    await expect(shown.locator(".articles-tag-open")).toHaveCount(0);
    await expect(shown.getByRole("combobox", { name: "Declaration" })).toBeFocused();
    await expectNoSeriousViolations(page);
    expect(errors).toEqual([]);
  });

  // Review fix pass 2, defect 7, and the first-save pass of 2026-12-10: a first edit from the
  // reader's panel shows the CC0 agreement inside the form, just above Save, from the moment the
  // form opens, so one tick and one Save make the first save. A person of their own, so the
  // agreement is still owed whatever ran before; the save is answered here, so nothing is written
  // to the shared store. Unticked, the server's refusal brings the same message to the same place.
  test("a first editor tags from the reader's panel and ticks the agreement in the form", async ({ page }, info) => {
    const name = `First editor ${info.workerIndex} ${info.repeatEachIndex} ${info.retry}`;
    await page.goto(`/api/auth/dev-login?name=${encodeURIComponent(name)}&returnTo=${encodeURIComponent(SPROCKET)}`);
    await expect(page).toHaveURL(new RegExp(`${SPROCKET}$`));
    const posts: Array<Record<string, unknown>> = [];
    await page.route("**/api/articles/tag", async (route) => {
      posts.push(JSON.parse(route.request().postData() ?? "{}") as Record<string, unknown>);
      if (posts.length === 1) await route.continue();
      else await route.fulfill({ status: 503, json: { ok: false, error: "Answered by the test." } });
    });
    await page.locator('#atlr-article mark.atl[data-p="a1b2c3d4"]').click();
    const shown = panelPassage(page);
    await expect(shown).toHaveAttribute("id", "atlr-pp-a1b2c3d4");
    await shown.locator("details.articles-act > summary").click();
    const form = shown.locator(".articles-tag-form");
    // The agreement is in the form, the last thing before its buttons, and not in the index.
    const agreement = form.locator("#articles-cc0");
    await expect(agreement).toBeVisible();
    await expect(page.locator("#atlr-index")).toBeHidden();
    expect(await agreement.evaluate((box) => {
      const b = box as unknown as { nextElementSibling: { classList: { contains(c: string): boolean } } | null };
      return b.nextElementSibling !== null && b.nextElementSibling.classList.contains("articles-tag-buttons");
    })).toBe(true);
    await expect(agreement).toHaveAccessibleName("Before your first edit");
    await form.locator("input[name=declaration]").fill("Sprocket.made_up_decl");
    // A name no index knows is still saved; the form asks which library it is in.
    await expect(form.locator(".articles-tag-libline")).toHaveText("Not in WikiLean’s index (Mathlib, Lean core, Batteries). Choose its library.");
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    // Unticked: the server refuses, and the form says so beside the box and focuses it.
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(form.locator("#articles-cc0-msg")).toHaveText("Please agree to the licence above, then press “Save link” again.");
    await expect(form.locator("#articles-cc0-box")).toBeFocused();
    await page.keyboard.press("Space");
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(form.locator(".articles-tag-msg").last()).toHaveText("Answered by the test.");
    expect(posts).toHaveLength(2);
    expect(posts[0].cc0).toBeUndefined();
    expect(posts[1]).toMatchObject({ cc0: true, declaration: "Sprocket.made_up_decl", library: "tauceti" });
  });

  // ---- "Add a Lean link" (2026-12-10): declaration first, suggestions from the declaration index --
  //
  // The harness serves a made-up index (e2e/server.ts DECL_FIXTURE) in the shape build-public
  // ships, so these run against the same static files the site serves, with no endpoint of their own.
  const signInFresh = async (page: Page, label: string) => {
    const name = `${label} ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
    await page.goto(`/api/auth/dev-login?name=${encodeURIComponent(name)}&returnTo=${encodeURIComponent(SPROCKET)}`);
    await expect(page).toHaveURL(new RegExp(`${SPROCKET}$`));
  };
  const openForm = async (page: Page, hex: string) => {
    await page.locator(`#atlr-article mark.atl[data-p="${hex}"]`).click();
    const shown = panelPassage(page);
    await expect(shown).toHaveAttribute("id", `atlr-pp-${hex}`);
    await shown.locator("details.articles-act > summary").click();
    const form = shown.locator(".articles-tag-form");
    await expect(form.getByRole("combobox", { name: "Declaration" })).toBeFocused();
    return form;
  };

  // The add form of a passage in whatever state the page is in: selected or not, its control open
  // or not, the form behind an "Add a Lean link" button (a passage with links) or not.
  const ensureForm = async (page: Page, hex: string) => {
    if ((await page.locator(`section#atlr-pp-${hex}:not([hidden])`).count()) === 0) {
      await page.locator(`#atlr-article mark.atl[data-p="${hex}"]`).first().click();
      await expect(panelPassage(page)).toHaveAttribute("id", `atlr-pp-${hex}`);
    }
    const shown = panelPassage(page);
    const fold = shown.locator("details.articles-act");
    if ((await fold.getAttribute("open")) === null) await fold.locator("> summary").click();
    const form = shown.locator(".articles-tag-form");
    const open = shown.locator(".articles-tag-open");
    if (!(await form.isVisible()) && (await open.count())) await open.click();
    await expect(form.getByRole("combobox", { name: "Declaration" })).toBeFocused();
    return form;
  };

  // Every listener of this store shares one database, and the tests after a save expect the
  // statements unlinked: a test that leaves a link live takes it off again, as an editor would.
  const removeLink = async (page: Page, hex: string, decl: string) => {
    if ((await page.locator(`section#atlr-pp-${hex}:not([hidden])`).count()) === 0) {
      await page.locator(`#atlr-article mark.atl[data-p="${hex}"]`).first().click();
    }
    const row = await controlsRow(panelPassage(page), decl);
    await row.getByRole("button", { name: "This link is wrong" }).click();
    await row.locator(".articles-card-form textarea").fill("Cleared by the test that added it.");
    await row.locator(".articles-card-form").getByRole("button", { name: "Remove this link" }).click();
    const exact = new RegExp(`^${decl.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`);
    await expect(panelPassage(page).locator(".articles-removed .articles-decl", { hasText: exact })).toHaveCount(1);
  };

  test("the form opens on its field and suggests declarations with their libraries; a pick fills the library", async ({ page }) => {
    test.setTimeout(120_000);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      const errors = collectPageErrors(page);
      await signInFresh(page, `Suggest ${width}`);
      const form = await openForm(page, "b2c3d4e5");
      const field = form.getByRole("combobox", { name: "Declaration" });
      await expect(field).toBeFocused();
      await expect(form.getByLabel("Library", { exact: true })).toBeHidden();
      // By whole-name prefix: each suggestion names its library, read off its module's roots.
      await page.keyboard.type("Sprocket.bal");
      const list = form.getByRole("listbox", { name: "Suggested declarations" });
      await expect(list.getByRole("option")).toHaveText(["Sprocket.balanced_cogMathlib", "Sprocket.balanced_cog_finiteMathlib"]);
      await expect(field).toHaveAttribute("aria-expanded", "true");
      // In view, even at the foot of a phone's bottom sheet.
      await expect(list.getByRole("option").last()).toBeInViewport();
      await page.keyboard.press("ArrowDown");
      await expect(list.getByRole("option").first()).toHaveAttribute("aria-selected", "true");
      await expect(field).toHaveAttribute("aria-activedescendant", "tagsugg-b2c3d4e5-0");
      // Enter picks the highlighted suggestion; it does not save.
      await page.keyboard.press("Enter");
      await expect(field).toHaveValue("Sprocket.balanced_cog");
      await expect(list).toBeHidden();
      await expect(form.locator(".articles-tag-libline")).toHaveText("In Mathlib · Mathlib.Mechanics.Sprocket · Another library");
      await expect(form.getByLabel("Library", { exact: true })).toBeHidden();
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("mathlib");
      // By the name's last segment, from the suffix index.
      await field.fill("");
      await page.keyboard.type("cog_we");
      await expect(list.getByRole("option")).toHaveText(["Sprocket.cog_weight_eqBatteries"]);
      await list.getByRole("option").first().click();
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("batteries");
      // A module no library of the universe claims: no guess, the picker asks.
      await field.fill("");
      await page.keyboard.type("Sprocket.gho");
      await expect(list.getByRole("option")).toHaveText(["Sprocket.ghost_coglibrary unknown"]);
      await expect(list.locator(".articles-tag-option-lib")).toHaveAttribute("title", "Aesop.Sprocket");
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Enter");
      await expect(form.locator(".articles-tag-libline")).toHaveText("Indexed in Aesop.Sprocket, which no library here claims: choose its library.");
      await expect(form.getByLabel("Library", { exact: true })).toBeVisible();
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
      // Nested module roots: the longest root that holds a module names its library
      // (worker/wikilean/store.py module_library). The fixture universe nests none, so one
      // library here, listed after Mathlib, is given a root inside Mathlib's, as a universe may.
      await form.locator('select[name="library"] option[value="tauceti"]').evaluate((option) => {
        (option as unknown as { setAttribute(a: string, v: string): void }).setAttribute("data-roots", "TauCeti Mathlib.Mechanics");
      });
      await field.fill("");
      await page.keyboard.type("Sprocket.balanced_cog_f");
      await expect(list.getByRole("option")).toHaveText(["Sprocket.balanced_cog_finiteTauCeti"]);
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Enter");
      await expect(form.locator(".articles-tag-libline")).toHaveText("In TauCeti · Mathlib.Mechanics.Sprocket · Another library");
      await form.locator('select[name="library"] option[value="tauceti"]').evaluate((option) => {
        (option as unknown as { setAttribute(a: string, v: string): void }).setAttribute("data-roots", "TauCeti");
      });
      // A name with the characters a page must escape is text, never markup: a real tag in a
      // valid Lean name's shape stays its characters, and no element is made of it.
      await field.fill("");
      await page.keyboard.type("Sprocket.<im");
      await expect(list.locator("code")).toHaveText(["Sprocket.<img/src/onerror=x>"]);
      await expect(list.locator("img")).toHaveCount(0);
      await field.fill("");
      await page.keyboard.type("Sprocket.«odd");
      await expect(list.locator("code")).toHaveText(['Sprocket.«odd<&"cog»']);
      await expect(list.locator("li *:not(code):not(span):not(b)")).toHaveCount(0);
      // Esc closes the list first, then the form, and only the form: the passage stays selected
      // (the reader's own Esc, back to the list, waits for the next press). The reader leaves a
      // key typed in a field alone, so the form's own Esc is pressed from one of its buttons.
      await page.keyboard.press("Escape");
      await expect(list).toBeHidden();
      await expect(form).toBeVisible();
      await form.getByRole("button", { name: "Add a note" }).focus();
      await page.keyboard.press("Escape");
      await expect(panelPassage(page).locator("details.articles-act")).not.toHaveAttribute("open", "");
      await expect(panelPassage(page).locator("details.articles-act > summary")).toBeFocused();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-b2c3d4e5");
      await expect(page.locator("#atlr-index")).toBeHidden();
      expect(errors).toEqual([]);
    }
  });

  test("errors show beside their field, Enter saves, the new link shows at once, and Undo takes it off", async ({ page }) => {
    test.setTimeout(120_000);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      const errors = collectPageErrors(page);
      await signInFresh(page, `Undo ${width}`);
      const posts: Array<{ path: string; body: Record<string, unknown> }> = [];
      page.on("request", (request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname.startsWith("/api/articles/tag")) {
          posts.push({ path: new URL(request.url()).pathname, body: JSON.parse(request.postData() ?? "{}") as Record<string, unknown> });
        }
      });
      const form = await openForm(page, "c3d4e5f6");
      const field = form.getByRole("combobox", { name: "Declaration" });
      // Enter with nothing typed: the error is beside the field, which says it is invalid.
      await page.keyboard.press("Enter");
      await expect(form.locator("#tagdecl-err-c3d4e5f6")).toHaveText("Name the Lean declaration first.");
      await expect(field).toHaveAttribute("aria-invalid", "true");
      await expect(field).toBeFocused();
      await page.keyboard.type("Sprocket.made up");
      await expect(field).not.toHaveAttribute("aria-invalid", "true");
      await page.keyboard.press("Enter");
      await expect(form.locator("#tagdecl-err-c3d4e5f6")).toHaveText("A Lean name has no spaces and no empty part between dots.");
      // An invisible character (here a zero-width space) is the server's refusal too
      // (articles-overlay.ts CONTROL_RE): said here, in words about it, and nothing is sent.
      await field.fill("Sprocket.zero\u200bwidth");
      await field.press("Enter");
      await expect(form.locator("#tagdecl-err-c3d4e5f6")).toHaveText("This name has an invisible or control character in it; type it again.");
      // And the ones only the server's \p{C} names, which an older C0/C1 test let through: a
      // private-use character and a soft hyphen.
      for (const odd of ["Sprocket.private\ue000use", "Sprocket.soft\u00adhyphen"]) {
        await field.fill(odd);
        await expect(form.locator("#tagdecl-err-c3d4e5f6")).toBeHidden();
        await field.press("Enter");
        await expect(form.locator("#tagdecl-err-c3d4e5f6"), JSON.stringify(odd)).toHaveText("This name has an invisible or control character in it; type it again.");
        await expect(form.locator("#taglib-err-c3d4e5f6")).toBeHidden();
      }
      // A name no index knows is never refused; the library is asked for beside the picker.
      const decl = `Sprocket.made_up_${Date.now()}_${width}`;
      await field.fill(decl);
      await expect(form.locator(".articles-tag-libline")).toHaveText("Not in WikiLean’s index (Mathlib, Lean core, Batteries). Choose its library.");
      await field.press("Enter");
      await expect(form.locator("#taglib-err-c3d4e5f6")).toHaveText("Choose the library this declaration is in.");
      await expect(form.getByLabel("Library", { exact: true })).toBeFocused();
      expect(posts).toEqual([]);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      await expect(form.locator("#taglib-err-c3d4e5f6")).toBeHidden();
      // How it matches: a segment, and its meaning in the one hint line.
      const segments = form.getByRole("group", { name: "How it matches" }).getByRole("radio");
      await expect(segments).toHaveCount(6);
      await expect(form.getByRole("radio", { name: "Exact" })).toBeChecked();
      await form.locator("label", { hasText: "Special case" }).click();
      await expect(form.getByRole("radio", { name: "Special case" })).toBeChecked();
      await expect(form.locator(".articles-kind-hint")).toHaveText("States a special case of it.");
      // The note is behind "Add a note", with its licence line only when it is open.
      await expect(form.getByText("No Lean source")).toBeHidden();
      await form.getByRole("button", { name: "Add a note" }).click();
      await expect(form.getByLabel("Note", { exact: true })).toBeFocused();
      await expect(form.getByText("No Lean source")).toBeVisible();
      await page.keyboard.type("Only for finite cogs.");
      // A person of their own: the licence is in the form, above Save. One tick, then Enter saves.
      await expect(form.locator("#articles-cc0")).toBeVisible();
      await form.locator("#articles-cc0-box").check();
      await field.press("Enter");
      const shown = panelPassage(page);
      const card = shown.locator(".articles-card.is-new");
      await expect(card).toHaveCount(1);
      await expect(card.locator(".articles-decl")).toHaveText(decl);
      await expect(card.locator(".articles-rel-word")).toHaveText("special case");
      await expect(card.getByRole("button", { name: "Undo" })).toBeFocused();
      await expect(card.locator(".articles-tag-saved")).toContainText("Saved");
      await expect(shown.locator(".articles-p-head + .articles-overlay-line")).toContainText("With community edits:");
      await expect(page.locator("#articles-cc0")).toBeHidden();
      // The control no longer asks for the first declaration: it says what the server says of a
      // passage whose only links are the community's.
      await expect(shown.locator("details.articles-act > summary")).toHaveText("Change or add a link…");
      // The request is the one the form always sent, for these choices, and since the third review's
      // B-1 it says it expects no row (base_version 0).
      expect(posts.map((p) => p.path)).toEqual(["/api/articles/tag"]);
      expect(posts[0].body).toEqual({
        pageid: 1005, campaign: "run:cut-fixture-2026-11", passage_key: await form.locator("xpath=..").getAttribute("data-passage-key"),
        library: "tauceti", declaration: decl, relation: "narrowMatch", note: "Only for finite cogs.", cc0: true, base_version: 0,
      });
      // Undo removes it, on the server too: a reload shows it among the removed links, not the live ones.
      await card.getByRole("button", { name: "Undo" }).click();
      await expect(card).toHaveCount(0);
      await expect(shown).toHaveAttribute("data-status", "not_checked");
      await expect(shown.locator(".articles-p-head + .articles-overlay-line")).toHaveCount(0);
      await expect(shown.locator("details.articles-act > summary")).toHaveText("Add the first Lean declaration…");
      await expect(shown.locator("details.articles-act > summary")).toBeFocused();
      expect(posts).toHaveLength(2);
      expect(posts[1].path).toMatch(/^\/api\/articles\/tag\/[0-9a-f]{64}\/state$/);
      expect(posts[1].body).toEqual({
        pageid: 1005, campaign: "run:cut-fixture-2026-11", state: "removed", reason: "Undone by its author right after saving.", base_version: 1,
      });
      // The address carries the passage (#p-…), so the reloaded reader opens on it.
      await page.reload();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-c3d4e5f6");
      await expect(panelPassage(page).locator(".articles-cards:not(.is-removed) .articles-decl", { hasText: decl })).toHaveCount(0);
      await expect(panelPassage(page).locator(".articles-removed .articles-decl", { hasText: decl })).toHaveCount(1);
      // No request failed: the licence went with the first save.
      expect(errors).toEqual([]);
    }
  });

  // ---- the fix pass of 2026-12-10, after the independent review ------------------------------

  // The review's top suggestion: the CC0 agreement at the point of the first save. A new editor
  // sees it in the form, beside Save, at 1440 and in the phone's bottom sheet at 390; one tick and
  // one Save save the link; a second save carries no agreement; and every body is the one the form
  // always sent for these choices (the base tree's flow sent the same keys, cc0 on the accepted save).
  test("a first save shows the agreement in the form: one tick, one Save; a second save asks nothing", async ({ page }) => {
    test.setTimeout(120_000);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      const errors = collectPageErrors(page);
      await signInFresh(page, `First save ${width}`);
      const posts: Array<{ path: string; body: Record<string, unknown> }> = [];
      const onRequest = (request: import("@playwright/test").Request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname === "/api/articles/tag") {
          posts.push({ path: new URL(request.url()).pathname, body: JSON.parse(request.postData() ?? "{}") as Record<string, unknown> });
        }
      };
      page.on("request", onRequest);
      const form = await openForm(page, "a1b2c3d4");
      const key = await form.locator("xpath=..").getAttribute("data-passage-key");
      const agreement = form.locator("#articles-cc0");
      const tick = agreement.getByRole("checkbox");
      const save = form.getByRole("button", { name: "Save link" });
      await expect(agreement).toBeVisible();
      await expect(tick).not.toBeChecked();
      // Beside Save: just above its row, so the tick and the press are one glance apart.
      const a = (await agreement.boundingBox())!, b = (await save.boundingBox())!;
      expect(b.y - (a.y + a.height)).toBeGreaterThanOrEqual(0);
      expect(b.y - (a.y + a.height)).toBeLessThan(24);
      const decl = `Sprocket.first_save_${Date.now()}_${width}`;
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      // A note opened, typed and then hidden is not sent: here the browser's own form restore
      // puts text in the hidden box, which nobody can see.
      await form.locator('textarea[name="note"]').evaluate((n) => { (n as unknown as { value: string }).value = "a note nobody can see"; });
      // In the bottom sheet too, the box and Save are in view together: no scroll between them.
      await save.scrollIntoViewIfNeeded();
      await expect(tick).toBeInViewport();
      await expect(save).toBeInViewport();
      await tick.check();
      await save.click();
      const shown = panelPassage(page);
      const card = shown.locator(".articles-card.is-new");
      await expect(card).toHaveCount(1);
      await expect(card.locator(".articles-decl")).toHaveText(decl);
      expect(posts).toEqual([{ path: "/api/articles/tag", body: {
        pageid: 1005, campaign: "run:cut-fixture-2026-11", passage_key: key, library: "tauceti", declaration: decl,
        relation: "exactMatch", cc0: true, base_version: 0,
      } }]);
      // The second save, on another passage of the same page: no agreement anywhere, none sent.
      const second = await openForm(page, "b2c3d4e5");
      await expect(page.locator("#articles-cc0")).toBeHidden();
      const decl2 = `${decl}_again`;
      await second.getByRole("combobox", { name: "Declaration" }).fill(decl2);
      await second.getByLabel("Library", { exact: true }).selectOption("batteries");
      await second.getByRole("button", { name: "Save link" }).click();
      await expect(panelPassage(page).locator(".articles-card.is-new .articles-decl")).toHaveText(decl2);
      expect(posts).toHaveLength(2);
      expect(posts[1].body).toEqual({
        pageid: 1005, campaign: "run:cut-fixture-2026-11", passage_key: await second.locator("xpath=..").getAttribute("data-passage-key"),
        library: "batteries", declaration: decl2, relation: "exactMatch", base_version: 0,
      });
      // Both taken off again (Undo), which needs no agreement either.
      await panelPassage(page).locator(".articles-card.is-new").getByRole("button", { name: "Undo" }).click();
      await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(0);
      await page.locator('#atlr-article mark.atl[data-p="a1b2c3d4"]').first().click();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-a1b2c3d4");
      await panelPassage(page).locator(".articles-card.is-new").getByRole("button", { name: "Undo" }).click();
      await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(0);
      await expect(page.locator("#articles-cc0")).toBeHidden();
      // After a reload the server knows: no agreement on the page at all.
      await page.reload();
      await expect(page.locator("#articles-cc0")).toHaveCount(0);
      page.off("request", onRequest);
      expect(errors).toEqual([]);
    }
  });

  // Review S1: saving the same link twice in one visit is one card, not two. The third review's
  // B-1: the second save is not sent at all, since the add form never changes a live link; the
  // line points to its card. And a link saved, undone and saved again is one card whose Undo works
  // (its own version), the second save expecting the row the Undo left.
  test("the same name saved twice is one card; saved, undone and saved again, its Undo works", async ({ page }) => {
    test.setTimeout(120_000);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      const errors = collectPageErrors(page);
      await signInFresh(page, `Twice ${width}`);
      const states: Array<{ status: number; body: Record<string, unknown> }> = [];
      page.on("response", async (response) => {
        if (/\/api\/articles\/tag\/[0-9a-f]{64}\/state$/.test(new URL(response.url()).pathname)) {
          states.push({ status: response.status(), body: JSON.parse(response.request().postData() ?? "{}") as Record<string, unknown> });
        }
      });
      const marks = page.locator('#atlr-article mark.atl[data-p="c3d4e5f6"]');
      const painted = await attributes(marks, "data-status");
      const adds: Array<Record<string, unknown>> = [];
      page.on("request", (request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname === "/api/articles/tag") adds.push(JSON.parse(request.postData() ?? "{}") as Record<string, unknown>);
      });
      let form = await openForm(page, "c3d4e5f6");
      await form.locator("#articles-cc0-box").check();
      const decl = `Sprocket.twice_${Date.now()}_${width}`;
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      await form.locator("label", { hasText: "Related" }).click();
      await form.getByRole("button", { name: "Save link" }).click();
      const shown = panelPassage(page);
      await expect(shown.locator(".articles-card.is-new")).toHaveCount(1);
      expect(adds.at(-1)!.base_version).toBe(0);
      // The article's own highlights keep the published status the server paints them with.
      expect(await attributes(marks, "data-status")).toEqual(painted);
      // Again, the same name: it is live here in TauCeti, saved a moment ago, so nothing is filled
      // in, nothing is sent, and the line points to its card.
      form = await ensureForm(page, "c3d4e5f6");
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      const libline = form.locator(".articles-tag-libline");
      await expect(libline).toHaveText("Already linked here in TauCeti; change it from its card. · Another library");
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
      await form.getByRole("button", { name: "Save link" }).click();
      await expect(libline).toContainText("Already linked here in TauCeti");
      expect(adds).toHaveLength(1);
      await expect(shown.locator(".articles-card.is-new")).toHaveCount(1);
      // "its card" goes to it: here the card saved in place, its Undo focused.
      await libline.getByRole("button", { name: "its card" }).click();
      await expect(shown.locator(".articles-card.is-new").getByRole("button", { name: "Undo" })).toBeFocused();
      await page.reload();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-c3d4e5f6");
      const live = panelPassage(page).locator(".articles-cards:not(.is-removed) .articles-decl", { hasText: decl });
      await expect(live).toHaveCount(1);
      // A related link is in the fold the server keeps for them, and the control says what the
      // server says of a passage whose only links are the community's.
      await expect(panelPassage(page).locator(".atlr-related .articles-decl", { hasText: decl })).toHaveCount(1);
      await expect(panelPassage(page).locator("details.articles-act > summary")).toHaveText("Change or add a link…");
      expect(await attributes(marks, "data-status")).toEqual(painted);
      // Saved, undone, saved again: one card each time, and the second Undo is not stale.
      const again = `${decl}_b`;
      for (const round of [1, 2]) {
        form = await ensureForm(page, "c3d4e5f6");
        await form.getByRole("combobox", { name: "Declaration" }).fill(again);
        await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
        await form.locator("label", { hasText: "Related" }).click();
        await form.getByRole("button", { name: "Save link" }).click();
        const card = panelPassage(page).locator(".articles-card.is-new");
        await expect(card).toHaveCount(1);
        // In place, a related link goes in the related fold too, with its count.
        await expect(panelPassage(page).locator(".atlr-related .articles-card.is-new")).toHaveCount(1);
        await expect(panelPassage(page).locator(".atlr-related > summary")).toHaveText("Related, but states something else (2)");
        await expect(panelPassage(page).locator(".articles-cards:not(.is-removed) .articles-decl", { hasText: again })).toHaveCount(1);
        await card.getByRole("button", { name: "Undo" }).click();
        await expect(card).toHaveCount(0);
        await expect(panelPassage(page).locator(".atlr-related > summary")).toHaveText("Related, but states something else (1)");
        expect(states.at(-1)!.status, `round ${round}`).toBe(200);
        expect(states.at(-1)!.body.base_version, `round ${round}`).toBe(round === 1 ? 1 : 3);
        // The save expected no row, then the one the first Undo left.
        expect(adds.at(-1)!.base_version, `round ${round}`).toBe(round === 1 ? 0 : 2);
      }
      await removeLink(page, "c3d4e5f6", decl);
      expect(errors).toEqual([]);
    }
  });

  // Review B1: a link removed as wrong never fills in its library, and one Enter cannot put it
  // back. The form says the link was removed, and why, and leaves the library to the person.
  test("a link an editor removed never fills in its library: the form says why and asks", async ({ page }) => {
    test.setTimeout(120_000);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      const errors = collectPageErrors(page);
      await signInFresh(page, `Removed ${width}`);
      const posts: string[] = [];
      page.on("request", (request) => { if (request.method() === "POST") posts.push(new URL(request.url()).pathname); });
      const decl = `Sprocket.wrong_lib_${Date.now()}_${width}`;
      let form = await openForm(page, "b2c3d4e5");
      await form.locator("#articles-cc0-box").check();
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      await form.getByRole("button", { name: "Save link" }).click();
      await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
      // Another editor says it is wrong.
      await page.reload();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-b2c3d4e5");
      const row = await controlsRow(panelPassage(page), decl);
      await row.getByRole("button", { name: "This link is wrong" }).click();
      await row.locator(".articles-card-form textarea").fill("Wrong library: this is not TauCeti's.");
      await row.locator(".articles-card-form").getByRole("button", { name: "Remove this link" }).click();
      await expect(panelPassage(page).locator(".articles-removed .articles-decl", { hasText: decl })).toHaveCount(1);
      // Typing its name: the picker, empty, and the reason; no "In TauCeti".
      form = await ensureForm(page, "b2c3d4e5");
      const field = form.getByRole("combobox", { name: "Declaration" });
      await field.fill(decl);
      await expect(form.locator(".articles-tag-libline")).toHaveText("The TauCeti link was removed: Wrong library: this is not TauCeti's.");
      await expect(form.getByLabel("Library", { exact: true })).toBeVisible();
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
      // No suggestion offers its library either.
      await expect(form.getByRole("option", { name: new RegExp(`${decl.replace(/\./g, "\\.")}TauCeti`) })).toHaveCount(0);
      // Enter does not put it back: the library is asked for, and nothing is sent.
      const before = posts.length;
      await field.press("Enter");
      await expect(form.locator(".articles-tag-err").last()).toHaveText("Choose the library this declaration is in.");
      expect(posts.length).toBe(before);
      // Chosen on purpose, it goes back: a link the passage shows (as removed) is changed, not
      // added, so the page reloads and shows it once, live.
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      const putBack = page.waitForRequest((r) => r.method() === "POST" && new URL(r.url()).pathname === "/api/articles/tag");
      await form.getByRole("button", { name: "Save link" }).click();
      // It expects the removed row, at the version the removal left.
      expect(JSON.parse((await putBack).postData() ?? "{}")).toMatchObject({ library: "tauceti", base_version: 2 });
      await expect(panelPassage(page).locator(".articles-removed .articles-decl", { hasText: decl })).toHaveCount(0);
      await expect(panelPassage(page).locator(".articles-cards:not(.is-removed) .articles-decl", { hasText: decl })).toHaveCount(1);
      await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(0);
      await removeLink(page, "b2c3d4e5", decl);
      expect(errors).toEqual([]);
    }
  });

  // Review N-2: a link its author took back off with Undo, typed again after a reload, is not
  // "removed" in the words for a link somebody judged wrong. The third review's S-2: in words true
  // for whoever reads them, since the page cannot tell who pressed Undo.
  test("a link taken back off with Undo, typed again after a reload, says so in words true for anyone", async ({ page }) => {
    test.setTimeout(60_000);
    await signInFresh(page, "Undone");
    const decl = `Sprocket.undone_${Date.now()}`;
    let form = await openForm(page, "a1b2c3d4");
    await form.locator("#articles-cc0-box").check();
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.getByRole("button", { name: "Save link" }).click();
    const card = panelPassage(page).locator(".articles-card.is-new");
    await card.getByRole("button", { name: "Undo" }).click();
    await expect(card).toHaveCount(0);
    await page.reload();
    form = await ensureForm(page, "a1b2c3d4");
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await expect(form.locator(".articles-tag-libline")).toHaveText("Its author took this link back off right after saving; choose its library to add it again.");
    await expect(form.getByLabel("Library", { exact: true })).toBeVisible();
    await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
  });

  // The second review's surviving mutant c2-b1-removed-feeds: a link removed on one passage never
  // fills in its library when the name is typed on another, where no "removed" line applies.
  test("a link removed on one passage never fills in its library on another", async ({ page }) => {
    test.setTimeout(60_000);
    await signInFresh(page, "Removed elsewhere");
    const decl = `Sprocket.removed_elsewhere_${Date.now()}`;
    let form = await openForm(page, "a1b2c3d4");
    await form.locator("#articles-cc0-box").check();
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
    await page.reload();
    await removeLink(page, "a1b2c3d4", decl);
    // On the next passage: nothing on the page vouches for its library, so the picker asks.
    form = await ensureForm(page, "b2c3d4e5");
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await expect(form.locator(".articles-tag-libline")).toHaveText("Not in WikiLean’s index (Mathlib, Lean core, Batteries). Choose its library.");
    await expect(form.getByLabel("Library", { exact: true })).toBeVisible();
    await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
  });

  // Second review S-B: once the page or the index names one library, "Another library" opens the
  // picker with that one chosen, and choosing another sends it, adding the second link.
  test("a name linked in one library can be added in another: \"Another library\" opens the picker", async ({ page }) => {
    test.setTimeout(120_000);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
      const errors = collectPageErrors(page);
      await signInFresh(page, `Another ${width}`);
      const posts: Array<Record<string, unknown>> = [];
      page.on("request", (request) => {
        if (request.method() === "POST" && new URL(request.url()).pathname === "/api/articles/tag") posts.push(JSON.parse(request.postData() ?? "{}") as Record<string, unknown>);
      });
      const decl = `Sprocket.twolib_${Date.now()}_${width}`;
      let form = await openForm(page, "b2c3d4e5");
      await form.locator("#articles-cc0-box").check();
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      await form.getByRole("button", { name: "Save link" }).click();
      await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
      await page.reload();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-b2c3d4e5");
      // The name again: the page links it in TauCeti, here, so the form fills nothing in (the third
      // review's B-1) and points to its card, picker hidden, "Another library" offered.
      form = await ensureForm(page, "b2c3d4e5");
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      const libline = form.locator(".articles-tag-libline");
      await expect(libline).toHaveText("Already linked here in TauCeti; change it from its card. · Another library");
      const picker = form.getByLabel("Library", { exact: true });
      await expect(picker).toBeHidden();
      await expect(picker).toHaveValue("");
      // "Another library": the picker, nothing chosen, focused.
      await libline.getByRole("button", { name: "Another library" }).click();
      await expect(picker).toBeVisible();
      await expect(picker).toHaveValue("");
      await expect(picker).toBeFocused();
      await expect(libline.getByRole("button", { name: "Another library" })).toBeHidden();
      // The line keeps what it said, without the separator the button took with it.
      await expect(libline).toHaveText("Already linked here in TauCeti; change it from its card.", { useInnerText: true });
      await picker.selectOption("mathlib");
      const before = posts.length;
      await form.getByRole("button", { name: "Save link" }).click();
      await expect.poll(() => posts.length).toBe(before + 1);
      expect(posts.at(-1)).toMatchObject({ declaration: decl, library: "mathlib", relation: "exactMatch" });
      // A second link, not TauCeti's changed: two live cards after a reload.
      await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
      await page.reload();
      await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-b2c3d4e5");
      const live = panelPassage(page).locator(".articles-cards:not(.is-removed) .articles-card", { has: page.locator(".articles-decl", { hasText: decl }) });
      await expect(live).toHaveCount(2);
      expect((await live.locator(".articles-lib-name").allInnerTexts()).sort()).toEqual(["Mathlib", "TauCeti"]);
      // Both taken off again, one at a time, TauCeti's first.
      const takeOff = async (library: string, reason: string, count: number) => {
        const row = (await controlsRow(panelPassage(page), decl)).filter({ has: page.locator(`.articles-tag-actions[data-library="${library}"]`) })
          .filter({ has: page.getByRole("button", { name: "This link is wrong" }) });
        await row.getByRole("button", { name: "This link is wrong" }).click();
        await row.locator(".articles-card-form textarea").fill(reason);
        await row.locator(".articles-card-form").getByRole("button", { name: "Remove this link" }).click();
        await expect(panelPassage(page).locator(".articles-removed .articles-decl", { hasText: decl })).toHaveCount(count);
      };
      await takeOff("tauceti", "Wrong library: TauCeti has no such name.", 1);
      // Review N-1: a removed link is matched on its name and its library. The live Mathlib link
      // is the one the line speaks of, and nothing says "This link was removed"; it is live, so
      // nothing is filled in and Enter sends nothing (the third review's B-1, live plus removed).
      form = await ensureForm(page, "b2c3d4e5");
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await expect(libline).toHaveText("Already linked here in Mathlib; change it from its card. · Another library");
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
      const sent = posts.length;
      await form.getByRole("combobox", { name: "Declaration" }).press("Enter");
      await expect(libline).toContainText("Already linked here in Mathlib");
      expect(posts.length).toBe(sent);
      await form.getByRole("button", { name: "Cancel" }).click();
      await takeOff("mathlib", "Cleared by the test that added it.", 2);
      // Both removed: the line names the library of the one it speaks of, and asks.
      form = await ensureForm(page, "b2c3d4e5");
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await expect(libline).toHaveText(/^The (TauCeti|Mathlib) link was removed: /);
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
      await form.getByRole("button", { name: "Cancel" }).click();
      expect(errors).toEqual([]);
    }
  });

  // ---- the third review's B-1: the add form never overwrites somebody's live link -------------
  //
  // A link is seeded here as its editor's own browser would save it: the tag route, signed in, from
  // the page's origin.
  const seedTag = async (page: Page, hex: string, decl: string, library: string, extra: Record<string, unknown> = {}) => {
    const passageKey = await page.locator(`#atlr-pp-${hex} .articles-tag`).first().getAttribute("data-passage-key");
    const res = await page.request.post("/api/articles/tag", {
      headers: { Origin: new URL(page.url()).origin },
      data: { pageid: 1005, campaign: "run:cut-fixture-2026-11", passage_key: passageKey, library, declaration: decl, relation: "exactMatch", base_version: 0, cc0: true, ...extra },
    });
    expect(res.status()).toBe(200);
    return (await res.json()) as { pair_key: string; version: number };
  };
  const seedRemoval = async (page: Page, key: string, version: number, reason: string) => {
    const res = await page.request.post(`/api/articles/tag/${key}/state`, {
      headers: { Origin: new URL(page.url()).origin },
      data: { pageid: 1005, campaign: "run:cut-fixture-2026-11", state: "removed", reason, base_version: version, cc0: true },
    });
    expect(res.status()).toBe(200);
  };
  const watchAdds = (page: Page) => {
    const posts: Array<Record<string, unknown>> = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname.startsWith("/api/articles/tag")) {
        posts.push(JSON.parse(request.postData() ?? "{}") as Record<string, unknown>);
      }
    });
    return posts;
  };
  // A Save refused for a link saved here meanwhile: the library line says it as the message does,
  // the picker is hidden with nothing chosen, and the message wears the error style of the form's
  // field errors.
  const expectRefusedLook = async (form: Locator, words: string) => {
    await expect(form.locator(".articles-tag-libline")).toHaveText(words);
    const picker = form.getByLabel("Library", { exact: true });
    await expect(picker).toBeHidden();
    await expect(picker).toHaveValue("");
    const message = form.locator(":scope > .articles-tag-msg");
    await expect(message).toHaveClass(/\bis-error\b/);
    const look = (e: unknown) => {
      const style = (Reflect.get(globalThis, "getComputedStyle") as (element: unknown) => { color: string; fontWeight: string })(e);
      return [style.color, style.fontWeight];
    };
    const errorLook = await form.locator(".articles-tag-err").first().evaluate(look);
    expect(await message.evaluate(look)).toEqual(errorLook);
  };
  const cardOf = (page: Page, decl: string, library: string) =>
    panelPassage(page).locator(`.articles-cards:not(.is-removed) .articles-card[data-library="${library}"]`, { has: page.locator(".articles-decl", { hasText: decl }) });
  const signInAs = async (page: Page, name: string) => {
    await page.goto(`/api/auth/dev-login?name=${encodeURIComponent(name)}&returnTo=${encodeURIComponent(SPROCKET)}`);
    await expect(page).toHaveURL(new RegExp(`${SPROCKET}$`));
  };
  // What the page shows at an element's centre, its top edge and its bottom edge: the element
  // itself ("self"), or what covers it there. (No DOM lib here, so the document is typed.)
  const uncovered = (target: Locator) => target.evaluate((b) => {
    const doc = Reflect.get(globalThis, "document") as { elementFromPoint(x: number, y: number): { className?: unknown; tagName: string } | null };
    const r = b.getBoundingClientRect();
    const at = (y: number) => {
      const hit = doc.elementFromPoint(r.left + r.width / 2, y);
      return hit && (hit === b || b.contains(hit as never)) ? "self" : hit ? String(hit.className || hit.tagName) : "nothing";
    };
    return [at(r.top + r.height / 2), at(r.top + 2), at(r.bottom - 2)];
  });

  // Bob links a name as Close, with a note. Dana types the same name on the same passage and presses
  // Enter at once, before the lookup has said anything: nothing is sent, the line points to Bob's
  // card, and the card is Bob's still after a reload, its relation, its note and its attribution.
  test("a name somebody linked here is never saved over by the add form, even with Enter pressed at once", async ({ page, browser }) => {
    test.setTimeout(150_000);
    for (const width of [1440, 390]) {
      const viewport = { width, height: width > 600 ? 900 : 844 };
      await page.setViewportSize(viewport);
      const bob = `Bob ${width} ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
      await signInAs(page, bob);
      const decl = `Sprocket.ow_live_${Date.now()}_${width}`;
      let form = await ensureForm(page, "b2c3d4e5");
      await form.locator("#articles-cc0-box").check();
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      await form.locator("label", { hasText: "Close" }).click();
      await form.getByRole("button", { name: "Add a note" }).click();
      await form.getByLabel("Note", { exact: true }).fill("Up to the sign convention of Jones.");
      await form.getByRole("button", { name: "Save link" }).click();
      await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
      // Dana, in another browser.
      const other = await browser.newContext({ viewport, baseURL: new URL(page.url()).origin });
      const dana = await other.newPage();
      const errors = collectPageErrors(dana);
      await signInFresh(dana, `Dana ${width}`);
      const posts = watchAdds(dana);
      form = await ensureForm(dana, "b2c3d4e5");
      const field = form.getByRole("combobox", { name: "Declaration" });
      await field.fill(decl);
      await field.press("Enter");
      const libline = form.locator(".articles-tag-libline");
      await expect(libline).toHaveText("Already linked here in TauCeti; change it from its card. · Another library");
      await expect(form.getByLabel("Library", { exact: true })).toHaveValue("");
      await dana.screenshot({ path: `${process.env.FIX3_SHOTS ?? "test-results"}/fix3-already-linked-${width}.png` }).catch(() => undefined);
      // Enter again, after the line: still nothing.
      await field.press("Enter");
      expect(posts).toEqual([]);
      // "its card": the card's Change, in view and focused.
      await libline.getByRole("button", { name: "its card" }).click();
      const change = panelPassage(dana).locator(".articles-act-row", { hasText: decl }).getByRole("button", { name: "Change" });
      await expect(change).toBeFocused();
      await expect(change).toBeInViewport();
      // In view means seen: nothing (the phone sheet's sticky header) lies over the button, or over
      // the name above it that says which link this is.
      await expect.poll(() => uncovered(change)).toEqual(["self", "self", "self"]);
      await expect.poll(() => uncovered(panelPassage(dana).locator(".articles-act-row", { hasText: decl }).locator(".articles-decl"))).toEqual(["self", "self", "self"]);
      // Bob's link, after a reload: Close, the note, and Bob's name.
      await dana.reload();
      await expect(panelPassage(dana)).toHaveAttribute("id", "atlr-pp-b2c3d4e5");
      const card = cardOf(dana, decl, "tauceti");
      await expect(card).toHaveCount(1);
      await expect(card).toHaveAttribute("data-relation", "closeMatch");
      await expect(card).toContainText("Up to the sign convention of Jones.");
      await expect(card).toContainText(`Added by ${bob}`);
      expect(posts).toEqual([]);
      expect(errors).toEqual([]);
      await other.close();
      await page.reload();
      await removeLink(page, "b2c3d4e5", decl);
    }
  });

  // CHECK3's live-plus-removed case: live in Mathlib, removed as the wrong library in TauCeti, on one
  // passage. The line speaks of the live one, and Enter at once sends nothing.
  test("a name live in one library and removed in another is never saved over either", async ({ page, browser }) => {
    test.setTimeout(90_000);
    const bob = `Bob both ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
    await signInAs(page, bob);
    const decl = `Sprocket.ow_both_${Date.now()}`;
    const math = await seedTag(page, "b2c3d4e5", decl, "mathlib", { relation: "closeMatch", note: "Up to the sign convention of Jones." });
    const tau = await seedTag(page, "b2c3d4e5", decl, "tauceti");
    await seedRemoval(page, tau.pair_key, tau.version, "Wrong library: this is not TauCeti's.");
    const other = await browser.newContext({ baseURL: new URL(page.url()).origin });
    const dana = await other.newPage();
    await signInFresh(dana, "Dana both");
    const posts = watchAdds(dana);
    const form = await ensureForm(dana, "b2c3d4e5");
    const field = form.getByRole("combobox", { name: "Declaration" });
    await field.fill(decl);
    await field.press("Enter");
    await expect(form.locator(".articles-tag-libline")).toHaveText("Already linked here in Mathlib; change it from its card. · Another library");
    expect(posts).toEqual([]);
    await dana.reload();
    const card = cardOf(dana, decl, "mathlib");
    await expect(card).toHaveAttribute("data-relation", "closeMatch");
    await expect(card).toContainText("Up to the sign convention of Jones.");
    await expect(card).toContainText(`Added by ${bob}`);
    await expect(panelPassage(dana).locator(".articles-removed .articles-decl", { hasText: decl })).toHaveCount(1);
    await other.close();
    await seedRemoval(page, math.pair_key, math.version, "Cleared by the test that added it.");
  });

  // The fourth review's S-1, for related links: three of them, and "its card" for the first focuses
  // its Change where it is seen, under no sticky header, on a phone too.
  test("\"its card\" for a link in the related fold focuses a Change nothing covers, at 1440 and 390", async ({ page, browser }) => {
    test.setTimeout(150_000);
    for (const width of [1440, 390]) {
      const viewport = { width, height: width > 600 ? 900 : 844 };
      await page.setViewportSize(viewport);
      await signInAs(page, `Bob related ${width} ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`);
      const stamp = Date.now();
      const decls = [0, 1, 2].map((i) => `Sprocket.ow_related_${stamp}_${width}_${i}`);
      const seeded = [];
      for (const decl of decls) seeded.push(await seedTag(page, "b2c3d4e5", decl, "tauceti", { relation: "relatedMatch" }));
      const other = await browser.newContext({ viewport, baseURL: new URL(page.url()).origin });
      const dana = await other.newPage();
      const errors = collectPageErrors(dana);
      await signInFresh(dana, `Dana related ${width}`);
      const posts = watchAdds(dana);
      const form = await ensureForm(dana, "b2c3d4e5");
      await form.getByRole("combobox", { name: "Declaration" }).fill(decls[0]);
      const libline = form.locator(".articles-tag-libline");
      await expect(libline).toHaveText("Already linked here in TauCeti; change it from its card. · Another library");
      await libline.getByRole("button", { name: "its card" }).click();
      const row = panelPassage(dana).locator(".articles-act-row", { hasText: decls[0] });
      const change = row.getByRole("button", { name: "Change" });
      await expect(change).toBeFocused();
      await expect.poll(() => uncovered(change)).toEqual(["self", "self", "self"]);
      await expect.poll(() => uncovered(row.locator(".articles-decl"))).toEqual(["self", "self", "self"]);
      expect(posts).toEqual([]);
      expect(errors).toEqual([]);
      await other.close();
      for (const s of seeded) await seedRemoval(page, s.pair_key, s.version, "Cleared by the test that added it.");
    }
  });

  // The race: Dana's form has looked the name up (nobody has linked it) and Dana has chosen its
  // library; Bob saves the same link from another browser; then Dana presses Save. The save expected
  // no row (base_version 0), so the server refuses it (409), the form says so in words, and Bob's
  // link stands.
  test("a link somebody saves while the form is open is not overwritten: the 409 is said in words", async ({ page, browser }) => {
    test.setTimeout(90_000);
    await signInFresh(page, "Dana race");
    const errors = collectPageErrors(page);
    const posts = watchAdds(page);
    const decl = `Sprocket.ow_race_${Date.now()}`;
    const form = await ensureForm(page, "b2c3d4e5");
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await expect(form.locator(".articles-tag-libline")).toHaveText("Not in WikiLean’s index (Mathlib, Lean core, Batteries). Choose its library.");
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.locator("#articles-cc0-box").check();
    // Bob, meanwhile.
    const other = await browser.newContext({ baseURL: new URL(page.url()).origin });
    const bobPage = await other.newPage();
    const bob = `Bob race ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
    await signInAs(bobPage, bob);
    const bobs = await seedTag(bobPage, "b2c3d4e5", decl, "tauceti", { relation: "closeMatch", note: "Up to the sign convention of Jones." });
    await other.close();
    const refused = page.waitForResponse((r) => r.request().method() === "POST" && new URL(r.url()).pathname === "/api/articles/tag");
    await form.getByRole("button", { name: "Save link" }).click();
    expect((await refused).status()).toBe(409);
    await expect(form.locator(":scope > .articles-tag-msg")).toHaveText("This link was saved here in TauCeti while the form was open; reload the page to see it.");
    // The fourth review's N-a: the line above says the same, no library stays chosen, and the
    // message is in the form's error style, not the muted one of the notes beside it.
    await expectRefusedLook(form, "This link was saved here in TauCeti while the form was open; reload the page to see it.");
    await page.screenshot({ path: `${process.env.FIX3_SHOTS ?? "test-results"}/fix3-race-409.png` }).catch(() => undefined);
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatchObject({ declaration: decl, library: "tauceti", relation: "exactMatch", base_version: 0, cc0: true });
    await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(0);
    await page.reload();
    const card = cardOf(page, decl, "tauceti");
    await expect(card).toHaveAttribute("data-relation", "closeMatch");
    await expect(card).toContainText("Up to the sign convention of Jones.");
    await expect(card).toContainText(`Added by ${bob}`);
    expect(errors.filter((e) => !/status of 409|response 409: .*\/api\/articles\/tag$/.test(e))).toEqual([]);
    await seedRemoval(page, bobs.pair_key, bobs.version, "Cleared by the test that added it.");
  });

  // CHECK2's "lost answer": the first Save reaches the server and saves, but its answer never comes
  // back; the person presses Save again. That Save expected no row and finds the person's own, so
  // it is refused (409) and the row is left as the first Save wrote it; the message is true for a
  // save of the person's own as much as for somebody else's.
  test("a Save whose answer was lost, pressed again, leaves the link as saved and says so", async ({ page }) => {
    test.setTimeout(60_000);
    await signInFresh(page, "Lost answer");
    const errors = collectPageErrors(page);
    const decl = `Sprocket.lost_answer_${Date.now()}`;
    let first = true;
    await page.route("**/api/articles/tag", async (route) => {
      if (!first) return route.continue();
      first = false;
      await route.fetch();
      await route.abort("connectionreset");
    });
    const form = await ensureForm(page, "b2c3d4e5");
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.locator("#articles-cc0-box").check();
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(form.locator(":scope > .articles-tag-msg")).toHaveText("Could not reach WikiLean; try again.");
    const again = page.waitForResponse((r) => r.request().method() === "POST" && new URL(r.url()).pathname === "/api/articles/tag");
    await form.getByRole("button", { name: "Save link" }).click();
    expect((await again).status()).toBe(409);
    await expect(form.locator(":scope > .articles-tag-msg")).toHaveText("This link was saved here in TauCeti while the form was open; reload the page to see it.");
    await expectRefusedLook(form, "This link was saved here in TauCeti while the form was open; reload the page to see it.");
    await page.unroute("**/api/articles/tag");
    await page.reload();
    const row = panelPassage(page).locator(".articles-act-row", { hasText: decl });
    await expect(row.locator(".articles-tag-actions")).toHaveAttribute("data-version", "1");
    await expect(cardOf(page, decl, "tauceti")).toHaveCount(1);
    expect(errors.filter((e) => !/status of 409|response 409: .*\/api\/articles\/tag$|ERR_CONNECTION_RESET/.test(e))).toEqual([]);
    await removeLink(page, "b2c3d4e5", decl);
  });

  // CHECK3's surviving mutant c3-n1-submit-unfiltered: Save's own lookup leaves out a library whose
  // link was removed here, not only the line. The name is live in TauCeti on another passage (so the
  // page vouches for TauCeti) and removed in TauCeti on this one; Enter pressed at once, before the
  // line, sends nothing and asks for the library.
  test("Enter pressed at once never puts back a link removed here, even one live on another passage", async ({ page }) => {
    test.setTimeout(60_000);
    await signInFresh(page, "Removed at once");
    const decl = `Sprocket.removed_at_once_${Date.now()}`;
    await seedTag(page, "a1b2c3d4", decl, "tauceti");
    const here = await seedTag(page, "b2c3d4e5", decl, "tauceti");
    await seedRemoval(page, here.pair_key, here.version, "Wrong library: this is not TauCeti's.");
    await page.reload();
    const posts = watchAdds(page);
    const form = await ensureForm(page, "b2c3d4e5");
    const field = form.getByRole("combobox", { name: "Declaration" });
    await field.fill(decl);
    await field.press("Enter");
    await expect(form.locator("#taglib-err-b2c3d4e5")).toHaveText("Choose the library this declaration is in.");
    await expect(form.locator(".articles-tag-libline")).toHaveText("The TauCeti link was removed: Wrong library: this is not TauCeti's.");
    expect(posts).toEqual([]);
    await form.getByRole("button", { name: "Cancel" }).click();
    await removeLink(page, "a1b2c3d4", decl);
  });

  // Review S2: a match kind's meaning is in its radio's accessible name, in the add form and in
  // Change; the hint line describes the group and follows the chosen segment.
  test("each match kind's radio names its meaning, and the hint that describes the group follows it", async ({ page }) => {
    await signInFresh(page, "Kinds");
    const form = await openForm(page, "a1b2c3d4");
    const group = form.getByRole("group", { name: "How it matches" });
    await expect(group.getByRole("radio", { name: /^Close: states it up to a convention/ })).toHaveCount(1);
    for (const [word, meaning] of [["Exact", "states the passage exactly"], ["More general", "states a more general result, which implies it"],
      ["Special case", "states a special case of it"], ["Part", "states one part of it"], ["Related", "states something related but different; never counted"]]) {
      await expect(group.getByRole("radio", { name: `${word}: ${meaning}`, exact: true })).toHaveCount(1);
    }
    // The segment still shows its word alone.
    await expect(form.locator('label[for$="-closeMatch"]')).toHaveText("Close");
    await expect(group).toHaveAccessibleDescription("States the passage exactly.");
    await form.locator("label", { hasText: "Part" }).click();
    await expect(group).toHaveAccessibleDescription("States one part of it.");
    // Change builds the same names from these: save a link, reload, and open its Change.
    await form.locator("#articles-cc0-box").check();
    const decl = `Sprocket.kinds_${Date.now()}`;
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
    await page.reload();
    const row = await controlsRow(panelPassage(page), decl);
    await row.getByRole("button", { name: "Change" }).click();
    const change = row.locator(".articles-card-form").getByRole("group", { name: "How does this declaration match the passage?" });
    await expect(change.getByRole("radio", { name: /^Close: states it up to a convention/ })).toHaveCount(1);
    await expect(change.getByRole("radio", { name: "Part: states one part of it", exact: true })).toBeChecked();
    await expect(change).toHaveAccessibleDescription("States one part of it.");
    await page.keyboard.press("ArrowLeft");
    await expect(change).toHaveAccessibleDescription("States a special case of it.");
    await page.keyboard.press("Escape");
    await removeLink(page, "a1b2c3d4", decl);
  });

  // The self-review that followed: Undo of one of two links saved in place keeps the other's
  // status and the control's words, and the agreement goes on to a form still open when the form
  // holding it is cancelled, instead of hiding with it.
  test("Undo of one of two saves keeps the other's status; the agreement follows the form still open", async ({ page }) => {
    test.setTimeout(90_000);
    await signInFresh(page, "Two saves");
    let form = await openForm(page, "a1b2c3d4");
    await form.locator("#articles-cc0-box").check();
    const first = `Sprocket.two_a_${Date.now()}`, second = `Sprocket.two_b_${Date.now()}`;
    for (const decl of [first, second]) {
      if (decl === second) form = await ensureForm(page, "a1b2c3d4");
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      await form.getByRole("button", { name: "Save link" }).click();
      await expect(panelPassage(page).locator(".articles-card.is-new .articles-decl", { hasText: decl })).toHaveCount(1);
    }
    const summary = panelPassage(page).locator("details.articles-act > summary");
    await panelPassage(page).locator(".articles-card.is-new", { hasText: first }).getByRole("button", { name: "Undo" }).click();
    await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
    await expect(panelPassage(page)).not.toHaveAttribute("data-status", "not_checked");
    await expect(summary).toHaveText("Change or add a link…");
    await panelPassage(page).locator(".articles-card.is-new").getByRole("button", { name: "Undo" }).click();
    await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(0);
    await expect(panelPassage(page)).toHaveAttribute("data-status", "not_checked");
    await expect(summary).toHaveText("Add the first Lean declaration…");

    // A link of somebody else's, live; a new editor opens its Change, then the add form, then
    // cancels the add form: the agreement is back in the Change form, beside its Save.
    form = await ensureForm(page, "a1b2c3d4");
    const theirs = `Sprocket.theirs_${Date.now()}`;
    await form.getByRole("combobox", { name: "Declaration" }).fill(theirs);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(panelPassage(page).locator(".articles-card.is-new")).toHaveCount(1);
    await signInFresh(page, "Follower");
    await page.locator('#atlr-article mark.atl[data-p="a1b2c3d4"]').first().click();
    const row = await controlsRow(panelPassage(page), theirs);
    await row.getByRole("button", { name: "Change" }).click();
    const change = row.locator(".articles-card-form");
    await expect(change.locator("#articles-cc0")).toBeVisible();
    await panelPassage(page).getByRole("button", { name: "Add a Lean link" }).click();
    const add = panelPassage(page).locator(".articles-tag-form");
    await expect(add.locator("#articles-cc0")).toBeVisible();
    await add.getByRole("button", { name: "Cancel" }).click();
    await expect(change.locator("#articles-cc0")).toBeVisible();
    // Saved unticked: the card's own message, beside its buttons above the form, points down to
    // the agreement, which is below it; the agreement names the button to press again.
    await change.getByRole("button", { name: "Save change" }).click();
    const waiting = row.locator(".articles-tag-actions .articles-tag-msg");
    await expect(waiting).toHaveText("Waiting for the agreement below.");
    await expect(change.locator("#articles-cc0-msg")).toHaveText("Please agree to the licence above, then press “Save change” again.");
    expect(await waiting.evaluate((m) => (m as unknown as { getBoundingClientRect(): { bottom: number } }).getBoundingClientRect().bottom))
      .toBeLessThanOrEqual(await change.locator("#articles-cc0").evaluate((b) => (b as unknown as { getBoundingClientRect(): { top: number } }).getBoundingClientRect().top));
    // Esc closes the Change form and hands focus back to its button.
    await change.locator("#articles-cc0-box").focus();
    await page.keyboard.press("Escape");
    await expect(row.locator(".articles-card-form")).toHaveCount(0);
    await expect(row.getByRole("button", { name: "Change" })).toBeFocused();
    await expect(page.locator("#articles-cc0")).toBeHidden();
    // Taken off again, by this editor, who agrees in the removal form (asked first by its name).
    await row.getByRole("button", { name: "This link is wrong" }).click();
    await row.locator(".articles-card-form textarea").fill("Cleared by the test that added it.");
    await row.locator(".articles-card-form").getByRole("button", { name: "Remove this link" }).click();
    await expect(row.locator(".articles-card-form #articles-cc0-msg")).toHaveText("Please agree to the licence above, then press “Remove this link” again.");
    await row.locator(".articles-card-form #articles-cc0-box").check();
    await row.locator(".articles-card-form").getByRole("button", { name: "Remove this link" }).click();
    await expect(panelPassage(page).locator(".articles-removed .articles-decl", { hasText: theirs })).toHaveCount(1);
  });

  // On the card list a related link saved in place goes under the list's own "Related, but states
  // something else" heading, and the heading goes when its last card is undone.
  test("on the card list, related links saved in place sit under their heading, which goes with the last", async ({ page }) => {
    await signInFresh(page, "Card list");
    await page.goto(`${SPROCKET}?view=cards`);
    const passage = page.locator("#p-b2c3d4e5");
    await passage.locator("details.articles-act > summary").click();
    let form = passage.locator(".articles-tag-form");
    await form.locator("#articles-cc0-box").check();
    const names = [`Sprocket.list_a_${Date.now()}`, `Sprocket.list_b_${Date.now()}`];
    for (const decl of names) {
      if (!(await form.isVisible())) {
        await passage.locator("details.articles-act > summary").click();
        form = passage.locator(".articles-tag-form");
      }
      await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
      await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
      await form.locator("label", { hasText: "Related" }).click();
      await form.getByRole("button", { name: "Save link" }).click();
      await expect(passage.locator(".articles-cards.is-related .articles-decl", { hasText: decl })).toHaveCount(1);
    }
    await expect(passage.locator("h4.articles-related-h")).toHaveCount(1);
    for (const decl of names) await passage.locator(".articles-card.is-new", { hasText: decl }).getByRole("button", { name: "Undo" }).click();
    await expect(passage.locator(".articles-card.is-new")).toHaveCount(0);
    await expect(passage.locator("h4.articles-related-h")).toHaveCount(0);
    await expect(passage.locator(".articles-cards.is-related")).toHaveCount(0);
  });

  test("the keyboard selects a statement, steps and goes back", async ({ page }) => {
    await page.goto(SPROCKET);
    await expect(page.locator("#atlr-article mark.atl[role=button]")).toHaveCount(3);
    const stop = page.locator('#atlr-article mark.atl[data-p="a1b2c3d4"][role=button]');
    await expect(stop).toHaveAccessibleName("every sprocket admits a balanced cog");
    await expect(stop).toHaveAccessibleDescription("not checked yet");
    await stop.focus();
    await page.keyboard.press("Enter");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-a1b2c3d4");
    await expect(page.locator("#atlr-pos")).toHaveText(/^1 of \d in Lead$/);
    await expect(page.locator("#atlr-back")).toHaveText("← Lead");
    await page.keyboard.press("ArrowRight");
    await expect(panelPassage(page)).toHaveAttribute("id", "atlr-pp-b2c3d4e5");
    await page.keyboard.press("Escape");
    await expect(page.locator("#atlr-index")).toBeVisible();
  });

  test("the counts line, the legend filter and the list say statements, never not formalized", async ({ page }) => {
    await page.goto(SPROCKET);
    await expect(page.locator("#articles-counts")).toHaveText("3 statements·○none checked yet");
    const chip = page.locator('.articles-key .articles-chip[data-filter="status:not_checked"]');
    await page.getByText("More ways to filter", { exact: true }).click();
    await expect(chip).toBeVisible();
    await chip.click();
    await expect(page.locator("#atlr-filter-text")).toHaveText("Showing 3 of 3 statements: Not checked yet.");
    await page.getByRole("button", { name: "Show all statements" }).click();
    await expect(page.locator("#atlr-article mark.atl.is-off")).toHaveCount(0);
    // The list row: nothing checked, and an empty bar rather than a coverage claim.
    await page.goto("/articles");
    const row = page.locator('tr[data-title="sprocket theorem"]');
    await expect(row.locator(".articles-bar.is-empty")).toHaveAttribute("aria-label", "3 statements: none checked yet");
    await expect(row.locator("td.num").first()).toHaveText("0 of 3 checked");
    await expect(page.locator("#articles-list")).not.toContainText("not formalized");
  });
});

// ---- the agreement in the form, with its Turnstile widget (the fix pass of 2026-12-10) -----------
//
// The seventh harness listener (e2e/server.ts) is the statements store with a Turnstile site key
// and a secret: the reader renders the widget's container and its script tag, and the server
// checks each token against the harness's siteverify stand-in, which passes a `tok-…` token once.
// Cloudflare's script is answered here by a stand-in that follows the documented explicit API: it
// draws nothing by itself, calls the script URL's onload callback, and render returns a widget id
// that reset and remove must be given (anything else throws). Its widget is 300 px wide whatever
// size it is asked for, the worst case for a narrow form. It counts its calls, so the moves can
// be watched. Nothing leaves the machine.
const TURNSTILE_STUB = (failFirst: boolean, silent = false) => `(function () {
  var pg = Math.random().toString(36).slice(2, 8), n = 0, ids = 0, widgets = {};
  var ts = window.__ts = { renders: 0, removes: [], resets: [], keys: [], sizes: [], tokens: [] };
  var issue = function (el) {
    n++;
    var tok = (${failFirst} && n === 1 ? "bad-" : "tok-") + pg + "-" + n;
    ts.tokens.push(tok);
    var field = el.querySelector('[name="cf-turnstile-response"]');
    if (!field) { field = document.createElement("input"); field.type = "hidden"; field.name = "cf-turnstile-response"; el.appendChild(field); }
    field.value = tok;
  };
  var widget = function (id) { if (typeof id !== "string" || !widgets[id]) throw new Error("not a widget id: " + id); return widgets[id]; };
  window.turnstile = {
    render: function (el, opts) {
      ts.targets = (ts.targets || []).concat([typeof el === "string" ? el : "element"]);
      if (typeof el === "string") el = document.querySelector(el);
      var id = "w" + (++ids);
      widgets[id] = el;
      ts.renders++; ts.keys.push(opts && opts.sitekey); ts.sizes.push(opts && opts.size);
      el.textContent = "";
      var box = document.createElement("div");
      box.className = "ts-stub";
      box.style.cssText = "width:300px;height:65px;box-sizing:border-box;border:1px solid #888";
      box.textContent = "check " + ids;
      el.appendChild(box);
      // Silent: a widget that never issues a token (a hostname its key does not list, say).
      if (!${silent}) issue(el);
      return id;
    },
    // A reset starts a new check; the fresh token comes once the person passes it (solve). The old
    // one is left in its field, the worst case: emptying it is the page's own job.
    reset: function (id) { ts.resets.push(id); widget(id); ts.pending = id; },
    remove: function (id) { ts.removes.push(id); var el = widget(id); delete widgets[id]; el.textContent = ""; }
  };
  ts.solve = function () { if (ts.pending) { issue(widgets[ts.pending]); ts.pending = null; } };
  var cb = new URL(document.currentScript.src).searchParams.get("onload");
  if (cb && typeof window[cb] === "function") window[cb]();
})();`;
type TurnstileCounts = { renders: number; removes: string[]; resets: string[]; keys: string[]; sizes: string[]; tokens: string[] };
const turnstileCounts = (page: Page) => page.evaluate(() => {
  const ts = (globalThis as unknown as { __ts: TurnstileCounts }).__ts;
  return { renders: ts.renders, removes: ts.removes, resets: ts.resets, keys: ts.keys, sizes: ts.sizes, tokens: ts.tokens };
});
const routeTurnstile = async (page: Page, failFirst = false, silent = false) => {
  const scripts: string[] = [];
  await page.route("https://challenges.cloudflare.com/**", (route) => {
    scripts.push(route.request().url());
    return route.fulfill({ status: 200, contentType: "text/javascript; charset=utf-8", body: TURNSTILE_STUB(failFirst, silent) });
  });
  return scripts;
};
const E2E_PORT = Number.parseInt(process.env.WIKILEAN_E2E_PORT ?? "4173", 10);

test.describe("the agreement in the form, with its Turnstile widget", () => {
  const TURNSTILE = `http://127.0.0.1:${E2E_PORT + 6}`;
  test.use({ baseURL: TURNSTILE });
  const SPROCKET = "/articles/1005/Sprocket_theorem";
  const KEY = "1x00000000000000000000e2e";
  const signIn = async (page: Page, label: string) => {
    const name = `${label} ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
    await page.goto(`/api/auth/dev-login?name=${encodeURIComponent(name)}&returnTo=${encodeURIComponent(SPROCKET)}`);
    await expect(page).toHaveURL(new RegExp(`${SPROCKET}$`));
  };
  const watchPosts = (page: Page) => {
    const posts: Array<Record<string, unknown>> = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/api/articles/tag") {
        posts.push(JSON.parse(request.postData() ?? "{}") as Record<string, unknown>);
      }
    });
    return posts;
  };
  const shownOf = (page: Page) => page.locator("section.atlr-pp:not([hidden])");
  const openOn = async (page: Page, hex: string) => {
    const shown = shownOf(page);
    await page.locator(`#atlr-article mark.atl[data-p="${hex}"]`).click();
    await expect(shown).toHaveAttribute("id", `atlr-pp-${hex}`);
    await shown.locator("details.articles-act > summary").click();
    return shown.locator(".articles-tag-form");
  };

  test("the widget moves with the agreement into the form being saved, rendered afresh, and its token goes with the save", async ({ page }) => {
    test.setTimeout(60_000);
    const scripts = await routeTurnstile(page);
    const errors = collectPageErrors(page);
    await signIn(page, "Turnstile");
    const posts = watchPosts(page);
    // Explicit rendering: the loader is asked not to draw by itself, and the container carries
    // no cf-turnstile class for it to find. Nothing is drawn while the agreement is parked.
    await expect.poll(() => scripts.length).toBe(1);
    expect(scripts[0]).toBe("https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=wikileanTurnstileLoad");
    await expect(page.locator(".cf-turnstile")).toHaveCount(0);
    await expect(page.locator("#articles-cc0")).toBeHidden();
    expect((await turnstileCounts(page)).renders).toBe(0);
    // Into the first form opened: drawn there. The reader's panel leaves the widget less than the
    // 300 px a normal one takes, so it is asked for the compact one.
    let form = await openOn(page, "a1b2c3d4");
    await expect(form.locator("#articles-cc0 .articles-turnstile")).toBeVisible();
    expect(await form.locator("#articles-cc0 .articles-turnstile").evaluate((w) => (w as unknown as { clientWidth: number }).clientWidth)).toBeLessThan(300);
    expect(await turnstileCounts(page)).toMatchObject({ renders: 1, removes: [], keys: [KEY], sizes: ["compact"] });
    // Rendered by selector, as Cloudflare's guide does it.
    expect(await page.evaluate(() => (globalThis as unknown as { __ts: { targets: string[] } }).__ts.targets)).toEqual(["#articles-turnstile"]);
    // And on into the next one: removed by its id, drawn afresh; one widget on the page, always.
    form = await openOn(page, "b2c3d4e5");
    await expect(form.locator("#articles-cc0 .articles-turnstile")).toBeVisible();
    const counts = await turnstileCounts(page);
    expect(counts).toMatchObject({ renders: 2, removes: ["w1"], keys: [KEY, KEY] });
    await expect(page.locator(".articles-turnstile")).toHaveCount(1);
    await expect(page.locator('[name="cf-turnstile-response"]')).toHaveCount(1);
    const decl = `Sprocket.turnstile_${Date.now()}`;
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.locator("#articles-cc0-box").check();
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(shownOf(page).locator(".articles-card.is-new .articles-decl")).toHaveText(decl);
    // One save, with the licence and the token the widget in the form gave.
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatchObject({ declaration: decl, library: "tauceti", relation: "exactMatch", cc0: true, turnstile_token: counts.tokens[1] });
    // This listener shares the statements store's database: the link is taken off again.
    await shownOf(page).locator(".articles-card.is-new").getByRole("button", { name: "Undo" }).click();
    await expect(shownOf(page).locator(".articles-card.is-new")).toHaveCount(0);
    expect(errors).toEqual([]);
  });

  // Review N-3: in a phone's bottom sheet the agreement with its widget is tall; a tick brings
  // the Save beside it into view.
  test("on a phone, ticking the agreement brings Save into view", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await routeTurnstile(page);
    await signIn(page, "Tick 390");
    const form = await openOn(page, "a1b2c3d4");
    await expect(form.locator("#articles-cc0 .articles-turnstile .ts-stub")).toBeVisible();
    await form.locator("#articles-cc0-box").scrollIntoViewIfNeeded();
    await form.locator("#articles-cc0-box").check();
    await expect(form.locator("#articles-cc0-box")).toBeInViewport();
    // Whole, give or take the sub-pixel rounding of the sheet's position (one run in eight left
    // 99.4% of it showing).
    await expect(form.getByRole("button", { name: "Save link" })).toBeInViewport({ ratio: 0.95 });
  });

  // CHECK3's N-c: in the desktop panel the agreement's message line can push Save below a 900 px
  // fold; when the agreement is asked for in a form, the form's buttons come into view after it.
  test("asked for the licence in the desktop panel, Save stays in view below the message", async ({ page }) => {
    test.setTimeout(60_000);
    await page.setViewportSize({ width: 1440, height: 900 });
    await routeTurnstile(page);
    await signIn(page, "Fold 1440");
    const form = await openOn(page, "a1b2c3d4");
    await expect(form.locator("#articles-cc0 .articles-turnstile .ts-stub")).toBeVisible();
    await form.getByRole("combobox", { name: "Declaration" }).fill(`Sprocket.fold_${Date.now()}`);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    // Save at the very foot of the window, as a long form leaves it: the message line then pushes it.
    const save = form.getByRole("button", { name: "Save link" });
    await save.evaluate((button) => (button as unknown as { scrollIntoView(o: object): void }).scrollIntoView({ block: "end" }));
    await save.click();
    await expect(form.locator("#articles-cc0-msg")).toHaveText("Please agree to the licence above, then press “Save link” again.");
    await expect(form.locator("#articles-cc0-box")).toBeFocused();
    await expect(form.locator("#articles-cc0-box")).toBeInViewport();
    // Whole, give or take the panel's sub-pixel rounding (98% of it in one run; none without the scroll).
    await expect(save).toBeInViewport({ ratio: 0.95 });
  });

  test("a refused token is never sent again: the widget is reset by its id, and the save goes through with a fresh token", async ({ page }) => {
    test.setTimeout(60_000);
    await routeTurnstile(page, true);
    const errors = collectPageErrors(page);
    await signIn(page, "Refused");
    const posts = watchPosts(page);
    const statuses: number[] = [];
    page.on("response", (response) => {
      if (response.request().method() === "POST" && new URL(response.url()).pathname === "/api/articles/tag") statuses.push(response.status());
    });
    const form = await openOn(page, "a1b2c3d4");
    const decl = `Sprocket.refused_${Date.now()}`;
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.locator("#articles-cc0-box").check();
    const field = form.locator('#articles-cc0 [name="cf-turnstile-response"]');
    const first = await field.inputValue();
    expect(first).toMatch(/^bad-/);
    // The server refuses the token: the widget is reset, by the id render gave, and the spent
    // token's field is emptied at once.
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(form.locator("#articles-cc0-msg")).toHaveText("Please complete the check above, then press “Save link” again.");
    expect(statuses).toEqual([403]);
    expect((await turnstileCounts(page)).resets).toEqual(["w1"]);
    await expect(field).toHaveValue("");
    // Save before the fresh token is in: the person is asked for the check, and nothing is sent.
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(form.locator("#articles-cc0-msg")).toHaveText("Please complete the check above, then press “Save link” again.");
    expect(posts).toHaveLength(1);
    // CHECK3's c3-pending-licence: with the box unticked meanwhile, the licence is asked for first,
    // as the server would, and its box focused. Still nothing is sent.
    await form.locator("#articles-cc0-box").uncheck();
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(form.locator("#articles-cc0-msg")).toHaveText("Please agree to the licence above, then press “Save link” again.");
    await expect(form.locator("#articles-cc0-box")).toBeFocused();
    expect(posts).toHaveLength(1);
    await form.locator("#articles-cc0-box").check();
    // The check passes: the next Save carries the new token, and saves.
    await page.evaluate(() => (globalThis as unknown as { __ts: { solve(): void } }).__ts.solve());
    const fresh = await field.inputValue();
    expect(fresh).toMatch(/^tok-/);
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(shownOf(page).locator(".articles-card.is-new .articles-decl")).toHaveText(decl);
    expect(statuses).toEqual([403, 200]);
    expect(posts).toHaveLength(2);
    expect(posts[0]).toMatchObject({ declaration: decl, cc0: true, turnstile_token: first });
    expect(posts[1]).toMatchObject({ declaration: decl, cc0: true, turnstile_token: fresh });
    expect(fresh).not.toBe(first);
    expect((await turnstileCounts(page)).resets).toEqual(["w1"]);
    await shownOf(page).locator(".articles-card.is-new").getByRole("button", { name: "Undo" }).click();
    await expect(shownOf(page).locator(".articles-card.is-new")).toHaveCount(0);
    // The one refusal is the only error the page saw.
    expect(errors.filter((e) => !/status of 403|response 403: .*\/api\/articles\/tag$/.test(e))).toEqual([]);
  });

  // CHECK3's c3-onload-gone: a loader that arrives after the form opened draws the widget there,
  // through the onload callback the script URL names. The stand-in's script is held back until the
  // form is open (the page is not waited on to load, which an unanswered async script delays).
  test("a loader that arrives after the form opened draws the widget in it, through its onload", async ({ page }) => {
    test.setTimeout(60_000);
    let release!: () => void;
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route("https://challenges.cloudflare.com/**", async (route) => {
      await held;
      await route.fulfill({ status: 200, contentType: "text/javascript; charset=utf-8", body: TURNSTILE_STUB(false) });
    });
    const name = `Late loader ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
    await page.goto(`/api/auth/dev-login?name=${encodeURIComponent(name)}&returnTo=${encodeURIComponent(SPROCKET)}`, { waitUntil: "domcontentloaded" });
    await expect(page).toHaveURL(new RegExp(`${SPROCKET}$`));
    const form = await openOn(page, "a1b2c3d4");
    await expect(form.locator("#articles-cc0")).toBeVisible();
    expect(await page.evaluate(() => typeof (globalThis as unknown as { turnstile?: unknown }).turnstile)).toBe("undefined");
    release();
    await expect.poll(() => page.evaluate(() => (globalThis as unknown as { __ts?: { renders: number } }).__ts?.renders ?? -1)).toBe(1);
    await expect(form.locator("#articles-cc0 .articles-turnstile .ts-stub")).toBeVisible();
    await expect(form.locator('#articles-cc0 [name="cf-turnstile-response"]')).toHaveValue(/^tok-/);
  });
});

// CHECK3's S-1: a deployment with the site key and no secret (`wrangler dev`, a preview host the
// key does not list) draws the widget, which may never issue a token. The server skips the check
// there (docs/ARTICLES.md), so a first Save must reach it: only a widget reset after a refusal holds
// a Save back. The ninth harness listener is the statements store with a site key and no secret.
test.describe("a site key with no secret", () => {
  test.use({ baseURL: `http://127.0.0.1:${E2E_PORT + 8}` });
  const SPROCKET = "/articles/1005/Sprocket_theorem";

  test("a first Save whose widget never issued a token is sent, and saves", async ({ page }) => {
    test.setTimeout(60_000);
    await routeTurnstile(page, false, true);
    const errors = collectPageErrors(page);
    const name = `No secret ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
    await page.goto(`/api/auth/dev-login?name=${encodeURIComponent(name)}&returnTo=${encodeURIComponent(SPROCKET)}`);
    await expect(page).toHaveURL(new RegExp(`${SPROCKET}$`));
    const posts: Array<Record<string, unknown>> = [];
    const statuses: number[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/api/articles/tag") posts.push(JSON.parse(request.postData() ?? "{}") as Record<string, unknown>);
    });
    page.on("response", (response) => {
      if (response.request().method() === "POST" && new URL(response.url()).pathname === "/api/articles/tag") statuses.push(response.status());
    });
    const shown = page.locator("section.atlr-pp:not([hidden])");
    await page.locator('#atlr-article mark.atl[data-p="a1b2c3d4"]').click();
    await expect(shown).toHaveAttribute("id", "atlr-pp-a1b2c3d4");
    const fold = shown.locator("details.articles-act");
    if ((await fold.getAttribute("open")) === null) await fold.locator("> summary").click();
    const form = shown.locator(".articles-tag-form");
    if (!(await form.isVisible())) await shown.locator(".articles-tag-open").click();
    // Drawn, and silent: no token.
    await expect(form.locator("#articles-cc0 .articles-turnstile .ts-stub")).toBeVisible();
    expect((await turnstileCounts(page)).renders).toBe(1);
    expect(await form.locator('#articles-cc0 [name="cf-turnstile-response"]').count()).toBe(0);
    const decl = `Sprocket.no_secret_${Date.now()}`;
    await form.getByRole("combobox", { name: "Declaration" }).fill(decl);
    await form.getByLabel("Library", { exact: true }).selectOption("tauceti");
    await form.locator("#articles-cc0-box").check();
    await form.getByRole("button", { name: "Save link" }).click();
    await expect(shown.locator(".articles-card.is-new .articles-decl")).toHaveText(decl);
    expect(statuses).toEqual([200]);
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatchObject({ declaration: decl, library: "tauceti", cc0: true, base_version: 0 });
    expect(posts[0].turnstile_token).toBeUndefined();
    await page.screenshot({ path: `${process.env.FIX3_SHOTS ?? "test-results"}/fix3-no-secret-first-save.png` }).catch(() => undefined);
    await shown.locator(".articles-card.is-new").getByRole("button", { name: "Undo" }).click();
    await expect(shown.locator(".articles-card.is-new")).toHaveCount(0);
    expect(errors).toEqual([]);
  });
});

// The second review's S-D: inside the bundle form's fieldset, the agreement and a 300 px widget
// never widen the form past its card. The eighth harness listener is the bundle store with the
// Turnstile keys; the stand-in's widget is 300 px whatever size it is asked for.
test.describe("the agreement in the bundle form, on a phone", () => {
  test.use({ baseURL: `http://127.0.0.1:${E2E_PORT + 7}` });
  const GADGET = "/articles/1003/Gadget_(mathematics)";

  test("a 300 px widget leaves the bundle form inside its card, with no sideways scroll, at 390, 360 and 320", async ({ page }) => {
    test.setTimeout(90_000);
    await routeTurnstile(page);
    for (const width of [390, 360, 320]) {
      await page.setViewportSize({ width, height: 844 });
      const errors = collectPageErrors(page);
      const name = `Bundle widget ${width} ${Date.now()} ${Math.random().toString(36).slice(2, 8)}`;
      await page.goto(`/api/auth/dev-login?name=${encodeURIComponent(name)}&returnTo=${encodeURIComponent(GADGET)}`);
      const passage = page.locator("#p-a41f6c2e");
      const fold = passage.locator("details.articles-act");
      if ((await fold.getAttribute("open")) === null) await fold.locator("> summary").click();
      await passage.getByRole("button", { name: "These together state the passage" }).click();
      const form = passage.locator(".articles-bundle-form");
      await expect(form.locator("#articles-cc0 .articles-turnstile .ts-stub")).toBeVisible();
      const box = await form.evaluate((f) => {
        const el = f as unknown as { querySelector(s: string): { getBoundingClientRect(): { right: number }; clientWidth: number } | null; getBoundingClientRect(): { right: number } };
        const doc = (globalThis as unknown as { document: { documentElement: { scrollWidth: number; clientWidth: number } } }).document.documentElement;
        return {
          form: el.getBoundingClientRect().right,
          fieldset: el.querySelector("fieldset")!.getBoundingClientRect().right,
          agreement: el.querySelector("#articles-cc0")!.getBoundingClientRect().right,
          widget: el.querySelector("#articles-cc0 .articles-turnstile")!.clientWidth,
          sideways: doc.scrollWidth - doc.clientWidth,
        };
      });
      expect(box.sideways, `${width}`).toBe(0);
      expect(box.fieldset, `${width}`).toBeLessThanOrEqual(box.form);
      expect(box.agreement, `${width}`).toBeLessThanOrEqual(box.fieldset);
      // Asked for the compact widget wherever a normal one would not fit.
      const sizes = (await turnstileCounts(page)).sizes;
      expect(sizes.at(-1), `${width}`).toBe(box.widget < 300 ? "compact" : "normal");
      expect(errors).toEqual([]);
    }
  });
});

// ---- phase 1's two halves joined: the store the Python builder writes ------------------------
//
// Every fixture above is written by hand from the design. The sixth harness listener
// (e2e/server.ts) serves scripts/articles/fixtures/store-mixed, the committed golden store of a
// MIXED build — the record set beside the pipeline's synthetic sealed cut, with the cut's first
// article's marked revision — whose bytes scripts/articles/test_build_store.py rebuilds from
// its inputs byte for byte. What a reader meets on real builder output, in a browser.
test.describe("the built mixed store", () => {
  const BUILT = `http://127.0.0.1:${Number.parseInt(process.env.WIKILEAN_E2E_PORT ?? "4173", 10) + 5}`;
  test.use({ baseURL: BUILT });
  const CUT = "/articles/1005/Sprocket_bundle";

  for (const scheme of ["light", "dark"] as const) {
    test(`the cut's reader page and the mixed list pass axe in ${scheme} mode`, async ({ page }) => {
      const errors = collectPageErrors(page);
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto(CUT);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Sprocket bundle");
      // The builder's own marks: one a published statement, each neutral.
      await expect(page.locator('#atlr-article mark.atl[data-status="unchecked"]')).toHaveCount(4);
      await expectNoSeriousViolations(page);
      await page.goto("/articles");
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Articles");
      await expectNoSeriousViolations(page);
      expect(errors).toEqual([]);
    });
  }

  test("a statement of the cut opens its card, and the located article keeps its own", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto(CUT);
    await page.locator('#atlr-article mark.atl[data-p="785c06ff"]').click();
    const shown = page.locator("section.atlr-pp:not([hidden])");
    await expect(shown).toHaveAttribute("id", "atlr-pp-785c06ff");
    await expect(shown.locator(".articles-unchecked"))
      .toHaveText("○Not checked yet — no library has been searched for this statement.");
    await expect(shown.locator(".articles-fb")).toHaveCount(0);
    // The same build's located article is the page it always was: cards with their statuses.
    await page.goto("/articles/1001/Widget_lemma");
    await expect(page.locator('.articles-passage[data-status="formalized"]').first()).toBeVisible();
    await expect(page.locator(".articles-unchecked")).toHaveCount(0);
    expect(errors).toEqual([]);
  });

  // The store's quote is the record format's capped head (twelve words); a mark covers the
  // whole passage. An accessible name built from the quote would leave out text the button
  // shows — WCAG 2.5.3, which the hand-written fixtures could not catch, because their marks
  // are exactly their quotes. The status rides the description, so the name is the text alone.
  test("a highlight's accessible name holds all of the text it shows", async ({ page }) => {
    await page.goto(CUT);
    const stop = page.locator('#atlr-article mark.atl[data-p="4c9ae6f6"][role=button]');
    const shown = (await stop.innerText()).replace(/\s+/g, " ").trim();
    expect(shown).toBe("A sprocket bundle is a widget equipped with a chosen sprocket over each handle.");
    await expect(stop).toHaveAccessibleName(shown);
    await expect(stop).toHaveAccessibleDescription("not checked yet");
    // The store's own quote of it stops twelve words in, which is why the name is not it.
    const quote = page.locator("#atlr-pp-4c9ae6f6 blockquote.articles-quote mark");
    expect((await quote.textContent())?.trim())
      .toBe("A sprocket bundle is a widget equipped with a chosen sprocket over");
  });

  test("the list counts the cut's statements apart from the build's checked passages", async ({ page }) => {
    await page.goto("/articles");
    const row = page.locator('tr[data-title="sprocket bundle"]');
    await expect(row.locator(".articles-bar.is-empty")).toHaveAttribute("aria-label", "4 statements: none checked yet");
    await expect(row.locator("td.num").first()).toHaveText("0 of 4 checked");
    // The located rows keep their coverage bars, and the build's totals name both figures.
    await expect(page.locator('tr[data-title="widget lemma"] .articles-bar:not(.is-empty)')).toHaveCount(1);
    await expect(page.locator("#articles-h-totals").locator("xpath=following-sibling::p[1]"))
      .toHaveText("4 articles · 12 passages (6 checked, 6 not checked yet) · 7 Lean locations · 1 related declaration");
  });
});
