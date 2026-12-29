import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const ARTICLE_PATH = "/Test_Article";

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

async function rejectExternalRequests(page: Page): Promise<void> {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") {
      throw new Error(`browser test attempted an external request: ${url.href}`);
    }
    await route.continue();
  });
}

test.beforeEach(async ({ page }) => {
  await rejectExternalRequests(page);
});

test("renders the seeded article without serious accessibility violations", async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto(ARTICLE_PATH);

  await expect(page).toHaveTitle("WikiLean · Test Article");
  await expect(page.getByRole("main")).toContainText("abelian group");
  await expect(page.locator(".anno")).toHaveCount(2);
  await expect(page.getByRole("link", { name: "Sign in to edit" })).toHaveAttribute(
    "href",
    "/login?returnTo=%2FTest_Article",
  );

  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  const seriousViolations = results.violations.filter(
    (violation) => violation.impact === "serious" || violation.impact === "critical",
  );
  expect(seriousViolations).toEqual([]);
  expect(errors).toEqual([]);
});

// The old /:slug plane was the site's accessibility low point: the only `critical`
// finding on it (an image with no alt), link-name, nested-interactive on every
// annotation that wraps one of the article's own links, and definition-list on
// Wikipedia's indentation idiom (the UX audit of 2026-12-02, B12). e2e/server.ts
// seeds /A11y_Article with one of each.
test("repairs the revision's own accessibility faults on an annotated article page", async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto("/A11y_Article");

  // The annotation covers the article's links, so it is NOT a button: the links inside
  // it stay the only controls, and focusing one still opens the annotation's tooltip.
  const anno = page.locator(".anno").first();
  await expect(anno).toHaveCount(1);
  await expect(anno.locator("a")).not.toHaveCount(0);
  await expect(anno).not.toHaveAttribute("role", "button");
  await expect(anno).toHaveAttribute("aria-describedby", /wl-anno-d-/);
  await expect(anno).not.toHaveAttribute("aria-label", /./);
  await page.locator(".anno a").first().focus();
  await expect(page.locator("#wl-tooltip")).toBeVisible();

  // The image with no alt is decorative, and the link that holds it is named.
  await expect(page.locator('.wl-article-body img[alt=""]')).toHaveCount(1);
  await expect(page.getByRole("link", { name: "File:Cyclic group.svg" })).toHaveCount(1);
  // Wikipedia's indentation <dl> says it is layout, not a definition list.
  await expect(page.locator(".wl-article-body dl[role=presentation]")).toHaveCount(1);

  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"])
    .analyze();
  const ruled = results.violations.filter((violation) =>
    ["image-alt", "link-name", "nested-interactive", "definition-list",
      "label-content-name-mismatch"].includes(violation.id));
  expect(ruled).toEqual([]);
  expect(errors).toEqual([]);
});

// The review of the UX audit's part 2, P1: an annotation that wraps the article's links
// is not a button, so Enter and Space are the link's, and its tooltip sits at the end of
// <body>, where Tab does not reach it. Alt+ArrowDown takes the keyboard in; Escape, or
// Tab past the tooltip's edge, brings focus back to the link.
test("the keyboard reaches the tooltip of an annotation that wraps links, and comes back", async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto("/A11y_Article");
  const link = page.locator(".anno a").first();
  const tooltip = page.locator("#wl-tooltip");
  const inTooltip = () => tooltip.evaluate((el) => el.contains(el.ownerDocument.activeElement));

  // Arrive by Tab, so the focus is keyboard focus: the tooltip then names the key.
  await link.focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  await expect(link).toBeFocused();
  await expect(tooltip).toBeVisible();
  await expect(tooltip.locator(".tt-keys")).toContainText("Alt+↓");

  await page.keyboard.press("Alt+ArrowDown");
  await expect.poll(inTooltip).toBe(true);
  await expect(tooltip).toHaveAttribute("role", "dialog");
  await expect(tooltip.locator(".tt-keys")).toHaveCount(0);

  // The report form: opened from the keyboard, focus is on its first reason, Tab cycles
  // inside it, and Cancel goes back to the report link.
  const report = tooltip.locator(".tt-flag-link").first();
  await report.focus();
  await page.keyboard.press("Enter");
  await expect(tooltip.locator(".tt-chip").first()).toBeFocused();
  await tooltip.locator(".tt-flag-cancel").focus();
  await page.keyboard.press("Tab");
  await expect(tooltip.locator(".tt-chip").first()).toBeFocused();
  await tooltip.locator(".tt-flag-cancel").focus();
  await page.keyboard.press("Enter");
  await expect(tooltip).toBeVisible();
  await expect(tooltip.locator(".tt-flag-link").first()).toBeFocused();

  // Escape closes, focus is back on the article's link, and the tooltip stays closed.
  await page.keyboard.press("Escape");
  await expect(tooltip).toBeHidden();
  await expect(link).toBeFocused();

  // Tab past the last control closes it too, instead of leaving for the end of the page.
  await page.keyboard.press("Alt+ArrowDown");
  await expect.poll(inTooltip).toBe(true);
  await tooltip.locator(".tt-flag-link").last().focus();
  await page.keyboard.press("Tab");
  await expect(tooltip).toBeHidden();
  await expect(link).toBeFocused();
  expect(errors).toEqual([]);
});

// The review of the UX audit's part 1, F4: at 640px and below the header search box
// takes a row of its own. With `order:10` that row was drawn under the links while the
// box, the nav's first child, was still the first thing Tab reached in it (WCAG 2.4.3).
// Every control in the nav is now drawn after the one before it in tab order.
for (const width of [375, 1280]) {
  test(`at ${width}px the header nav is drawn in its tab order`, async ({ page }) => {
    await page.setViewportSize({ width, height: 812 });
    await page.goto(ARTICLE_PATH);
    const nav = page.locator(".wl-header .wl-nav");
    const boxes = await nav.evaluate((el) =>
      [...el.querySelectorAll("a[href], button, input")]
        .map((n) => n.getBoundingClientRect())
        .filter((r) => r.width > 0 && r.height > 0)
        .map((r) => ({ top: r.top, bottom: r.bottom, left: r.left })));
    expect(boxes.length).toBeGreaterThan(2);
    for (let i = 1; i < boxes.length; i++) {
      const [a, b] = [boxes[i - 1], boxes[i]];
      const sameRow = b.top < a.bottom && a.top < b.bottom;
      // On the same row and to the right of the one before it, or on a later row.
      expect(sameRow ? b.left > a.left : b.top >= a.bottom - 1, `control ${i} at ${width}px`).toBe(true);
    }
    const search = await nav.locator("#wl-search").boundingBox();
    const first = await nav.locator("a.wl-navlink").first().boundingBox();
    if (width === 375) expect(search!.y + search!.height).toBeLessThanOrEqual(first!.y + 1);
    else expect(search!.x).toBeLessThan(first!.x);
  });
}

// The article as served, with parts of a revision that the seeded one does not have at the head of its text.
async function withParts(page: Page, parts: string, path = ARTICLE_PATH): Promise<void> {
  await page.route(`**${path}`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, body: (await response.text()).replace('<main class="wl-article-body">', (main) => main + parts) });
  });
}

// The review of the live site of 2026-12-27. A tap sends mouseenter ahead of its click: the one opened the
// highlight's box and the other closed it again, so the first tap seemed to do nothing. And about half of the
// pages were wider than a phone, whose box then stood beside the screen or was cut off.
//
// #strip is the room beside a floated box that is as wide as a phone's: words must not run down it in pieces, nor a line of
// its own, which could hold them, in a column a few letters wide.
const TERMS = Array.from({ length: 40 }, (_, i) => `<msub><mi>a</mi><mn>${i}</mn></msub>`).join("<mo>+</mo>");
const FORMULA = `<span class="mwe-math-element mwe-math-element-inline"><math xmlns="http://www.w3.org/1998/Math/MathML"><mrow>${TERMS}</mrow></math></span>`;
const PLOT = "data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'%20width='1200'%20height='300'/%3E";
for (const [device, width, height] of [["phone", 390, 844], ["tablet", 820, 1180]] as const) {
  test(`on a ${device} the first tap on a highlight opens its box, whole in the window, and the second closes it`, async ({ browser, baseURL }) => {
    const page = await browser.newPage({ baseURL, viewport: { width, height }, isMobile: true, hasTouch: true });
    await rejectExternalRequests(page);
    const beside = '<div style="float:right;clear:both;width:calc(100% - 60px);height:120px;background:#eee"></div>';
    await withParts(page, `<p id="plot"><img alt="A plot" width="1200" height="300" src="${PLOT}"></p><p id="address">See <a rel="nofollow" class="external free" href="https://example.org/">https://example.org/${"address".repeat(40)}</a>.</p>`
      + `${beside}<p id="strip">Differential calculus studies approximations.</p>${beside}<dl id="line-strip"><dd>${FORMULA}</dd></dl>`
      + `<dl id="own-line"><dd>${FORMULA}</dd></dl><p id="in-line">So ${FORMULA} holds.</p><table id="cells"><tbody><tr>${"<td>one of many cells</td>".repeat(24)}</tr><tr><td colspan="24"><img alt="A plot" width="1200" height="300" src="${PLOT}"></td></tr></tbody></table>`);
    await page.goto(ARTICLE_PATH);
    // Nothing makes the page wider than the screen: the picture shrinks in its proportions, the rest scrolls in a box of its own.
    const sizes = await page.evaluate(`(() => { const box = (s) => document.querySelector(s), room = (e) => e.scrollWidth - e.clientWidth, plot = box("#plot img").getBoundingClientRect();
      const text = box("main"), end = () => box("#in-line math").getBoundingClientRect().right; text.scrollLeft = 1e6; const last = end(); text.scrollLeft = 0;
      const own = box("#own-line dd"); own.scrollLeft = 1e6; const line = own.scrollLeft; own.scrollLeft = 0;
      const words = box("#strip").firstChild, lines = [...words.data.matchAll(/\\w+/g)].map((m) => { const r = document.createRange(); r.setStart(words, m.index); r.setEnd(words, m.index + m[0].length); return r.getClientRects().length; });
      return { page: document.documentElement.scrollWidth, plot: plot.width, shape: plot.width / plot.height, line, text: room(text), last, address: room(box("#address")), cell: box("#cells img").getBoundingClientRect().width,
        lines, below: box("#line-strip dd").getBoundingClientRect().top - box("#line-strip").previousElementSibling.getBoundingClientRect().bottom }; })()`) as
      { page: number; plot: number; shape: number; line: number; text: number; last: number; address: number; cell: number; lines: number[]; below: number };
    expect(sizes.page).toBe(width);
    expect(sizes.plot).toBeLessThan(width);
    expect(sizes.shape).toBeCloseTo(4, 1);
    expect(sizes.line).toBeGreaterThan(100);
    expect(sizes.text).toBeGreaterThan(100);
    expect(sizes.last).toBeLessThanOrEqual(width + 1);
    expect(sizes.address, "a long address breaks").toBeLessThanOrEqual(1);
    expect(sizes.cell, "a picture in a table").toBe(1200);
    expect(sizes.lines, "the words beside a floated box are whole").toEqual([1, 1, 1, 1]);
    expect(sizes.below, "a line of its own stands below the box").toBeGreaterThanOrEqual(0);
    const box = page.locator("#wl-tooltip");
    // The tablet has a mouse too (see the next test). On Linux a browser without a window knows a mouse's place from the start.
    if (device === "tablet") await page.mouse.move(3, 3);
    for (const highlight of [page.locator(".anno").first(), page.locator(".anno").last()]) {
      for (const round of ["at first", "again"]) {
        await highlight.tap();
        await expect(box, round).toBeVisible();
        const at = (await box.boundingBox())!;
        expect(at.x, round).toBeGreaterThanOrEqual(0);
        expect(at.y, round).toBeGreaterThanOrEqual(0);
        expect(at.x + at.width, round).toBeLessThanOrEqual(width);
        expect(at.y + at.height, round).toBeLessThanOrEqual(height);
        // It stays: no mouse event that follows the tap closes it.
        await page.waitForTimeout(600);
        await expect(box, round).toBeVisible();
        await highlight.tap();
        await expect(box, round).toBeHidden();
      }
    }
    // A tap beside it closes it too, and the next one on the highlight opens it.
    await page.locator(".anno").first().tap();
    await expect(box).toBeVisible();
    // (At the heading's left end: the box can lie over its middle, or so near it that the browser takes the tap for one on the box.)
    await page.locator("main h2").last().tap({ position: { x: 4, y: 8 } });
    await expect(box).toBeHidden();
    await page.locator(".anno").first().tap();
    await expect(box).toBeVisible();
    // It lies over the notice at the window's foot, not under it.
    const above = await page.evaluate(`["#wl-tooltip", "#wl-signin"].map((s) => Number(getComputedStyle(document.querySelector(s)).zIndex))`) as number[];
    expect(above[0]).toBeGreaterThan(above[1]);
    // On paper nothing scrolls, so there the text is as on a computer.
    await page.emulateMedia({ media: "print" });
    expect(await page.evaluate(`["main", "#own-line dd"].map((s) => getComputedStyle(document.querySelector(s)).overflowX)`)).toEqual(["visible", "visible"]);
    expect((await page.locator("#plot img").boundingBox())!.width).toBe(1200);
    await page.close();
  });
}

// Where the browser knows the place of a mouse too, it tells the highlights of it again right after a tap, though nobody has
// moved it: the box just opened closed by itself, or that of the highlight under the mouse took its place.
test("on a tablet with a mouse a tap opens the box of its own highlight and keeps it, and a mouse that moves is heard at once", async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL, viewport: { width: 820, height: 1180 }, isMobile: true, hasTouch: true });
  await rejectExternalRequests(page);
  // The second highlight stands far enough below the first that no box covers the other's words.
  await withParts(page, `<style>main { padding-bottom: 2000px !important; } main h2 { margin-top: 300px !important; }</style>${"<p>Some words of the article.</p>".repeat(40)}`);
  await page.goto(ARTICLE_PATH);
  await page.evaluate(`window.scrollBy(0, document.querySelector(".anno").getBoundingClientRect().top - 400)`);
  const box = page.locator("#wl-tooltip"), last = page.locator(".anno").last();
  const [x, y] = await page.evaluate(`(() => { const r = document.querySelector(".anno").getClientRects()[0]; return [r.left + 8, r.top + r.height / 2]; })()`) as [number, number];
  await page.mouse.move(x, y);
  await expect(box).toBeVisible();
  const underMouse = await box.innerText();
  await last.tap();
  await page.waitForTimeout(600);
  await expect(box).toBeVisible();
  expect(await box.innerText()).not.toBe(underMouse);
  await last.tap();
  await page.waitForTimeout(600);
  await expect(box).toBeHidden();
  // The mouse rests in the box, and the next tap opens another box elsewhere.
  await last.tap();
  await expect(box).toBeVisible();
  const at = (await box.boundingBox())!;
  await page.mouse.move(at.x + 12, at.y + at.height / 2);
  await page.touchscreen.tap(x, y);
  await page.waitForTimeout(600);
  await expect(box).toBeVisible();
  expect(await box.innerText()).toBe(underMouse);
  const now = (await box.boundingBox())!;
  expect(now.y + now.height, "the mouse is not in this one").toBeLessThan(at.y);
  // Cancel in its report form goes back to it, as on a phone.
  await box.locator(".tt-flag-link").first().tap();
  await box.locator(".tt-flag-cancel").tap();
  await page.waitForTimeout(600);
  await expect(box).toBeVisible();
  await page.touchscreen.tap(x, y);
  await expect(box).toBeHidden();
  // The mouse opens and closes the boxes as ever, and a click of it is not a tap.
  await page.mouse.move(x, y - 70);
  await page.mouse.move(x, y);
  await expect(box).toBeVisible();
  expect(await box.innerText()).toBe(underMouse);
  await page.mouse.move(x, y - 70);
  await expect(box).toBeHidden();
  await page.mouse.click(x, y);
  await expect(box).toBeHidden();
  await page.mouse.click(x, y);
  await expect(box).toBeVisible();
  await page.mouse.move(x, y - 70);
  await expect(box).toBeHidden();
  // Where the mouse stirs while the finger is down, the box stays all the same.
  const finger = await page.context().newCDPSession(page);
  await finger.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] });
  await page.mouse.move(x + 1, y - 70);
  await finger.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await page.waitForTimeout(600);
  await expect(box).toBeVisible();
  expect(await box.innerText()).toBe(underMouse);
  await page.touchscreen.tap(x, y);
  await expect(box).toBeHidden();
  // What the wheel or a key brings under the mouse, opens as ever.
  await page.mouse.wheel(0, 70);
  await expect(box).toBeVisible();
  expect(await box.innerText()).toBe(underMouse);
  await page.mouse.move(x, y - 150);
  await expect(box).toBeHidden();
  await page.touchscreen.tap(x, y - 70);
  await expect(box).toBeVisible();
  await page.touchscreen.tap(x, y - 70);
  await expect(box).toBeHidden();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expect(box).toBeVisible();
  expect(await box.innerText()).toBe(underMouse);
  await page.close();
});

// The box was measured wider than the window has room for and squeezed when it was placed, so that it grew over the words
// that were tapped, and the second tap met the box. A phone on its side cut the foot of a tall one off, out of reach.
test("the box of a highlight keeps clear of its words, holds a long name, and scrolls where the window is lower than it", async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await rejectExternalRequests(page);
  const name = "InnerProductGeometry.norm_sub_sq_eq_norm_sq_add_norm_sq_sub_two_mul_norm_mul_norm_mul_cos_angle";
  await page.route(`**${ARTICLE_PATH}`, async (route) => {
    const response = await route.fetch();
    const body = (await response.text()).replace('"decl":"AddCommGroup"', `"decl":"${name}","note":"${"A note that goes on for some lines of the box. ".repeat(6)}"`);
    await route.fulfill({ response, body: body.replace('<main class="wl-article-body">', (main) => `${main}${"<p>Some words.</p>".repeat(30)}`) });
  });
  await page.goto(ARTICLE_PATH);
  const box = page.locator("#wl-tooltip"), highlight = page.locator('.anno[data-anno-indices="0"]').first();
  const look = () => page.evaluate(`(() => { const box = document.querySelector("#wl-tooltip"), at = box.getBoundingClientRect(), words = document.querySelector('.anno[data-anno-indices="0"]').getBoundingClientRect();
    return { left: at.left, right: innerWidth - at.right, top: at.top, bottom: innerHeight - at.bottom, clear: at.bottom <= words.top || at.top >= words.bottom, across: box.scrollWidth - box.clientWidth, down: box.scrollHeight - box.clientHeight }; })()`) as
    Promise<{ left: number; right: number; top: number; bottom: number; clear: boolean; across: number; down: number }>;
  // Above the words and below them: 8px from the sides, nothing covered, the long name whole.
  for (const from of [0.75, 0.35]) {
    await page.evaluate(`window.scrollBy(0, document.querySelector('.anno[data-anno-indices="0"]').getBoundingClientRect().top - innerHeight * ${from})`);
    await highlight.tap();
    await expect(box).toContainText(name);
    const at = await look();
    expect(at.left, String(from)).toBeGreaterThanOrEqual(8);
    expect(at.right, String(from)).toBeGreaterThanOrEqual(8);
    expect(at.clear, String(from)).toBe(true);
    expect([at.across, at.down], String(from)).toEqual([0, 0]);
    await highlight.tap();
    await expect(box).toBeHidden();
  }
  // Lower than the box: the whole of it is reached by scrolling it, and the next one begins at its top.
  await page.setViewportSize({ width: 700, height: 180 });
  for (const round of ["first", "second"]) {
    await highlight.dispatchEvent("click");
    await expect(box).toBeVisible();
    const at = await look();
    expect(at.top, round).toBeGreaterThanOrEqual(8);
    expect(at.bottom, round).toBeGreaterThanOrEqual(8);
    expect(at.down, round).toBeGreaterThan(20);
    expect(await box.evaluate((node) => (node as unknown as { scrollTop: number }).scrollTop), round).toBe(0);
    await box.evaluate((node) => { (node as unknown as { scrollTop: number }).scrollTop = 9999; });
    await expect(box.locator(".tt-flag-link")).toBeInViewport();
    await highlight.dispatchEvent("click");
    await expect(box).toBeHidden();
  }
  await page.close();
});

// On a computer nothing of this applies: a wide picture keeps its size, and a click on a highlight leaves its box open.
test("with a mouse a click leaves a highlight's box open, and a wide picture has its own size", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 900 });
  await withParts(page, `<p id="plot"><img alt="A plot" width="1200" height="300" src="${PLOT}"></p>`);
  await page.goto(ARTICLE_PATH);
  expect((await page.locator("#plot img").boundingBox())!.width).toBe(1200);
  await page.locator(".anno").first().click();
  await expect(page.locator("#wl-tooltip")).toBeVisible();
  await page.locator(".anno").first().click();
  await expect(page.locator("#wl-tooltip")).toBeVisible();
  // One elsewhere closes it (here without a pointer, so that neither the mouse nor the focus has left the highlight).
  await page.locator("main h2").last().dispatchEvent("click");
  await expect(page.locator("#wl-tooltip")).toBeHidden();
});

// Where the mouse is the first of the two, it says when a box closes, be it one that a finger has opened: as before.
test("on a laptop whose screen is touched too, the box that a finger opened closes when the mouse moves on", async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 900 });
  await page.goto(ARTICLE_PATH);
  const finger = await page.context().newCDPSession(page), box = page.locator("#wl-tooltip");
  const [x, y] = await page.evaluate(`(() => { const first = document.querySelector(".anno"); first.scrollIntoView({ block: "center" }); const r = first.getClientRects()[0]; new MutationObserver(() => { window.opened = true; }).observe(document.querySelector("#wl-tooltip"), { attributes: true }); return [r.left + 8, r.top + r.height / 2]; })()`) as [number, number];
  await finger.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] });
  await finger.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await expect.poll(() => page.evaluate("window.opened === true"), { message: "the tap opened it" }).toBe(true);
  await page.mouse.move(x, y - 150);
  await page.mouse.move(x, y - 155);
  await expect(box).toBeHidden({ timeout: 1500 });
});

// With a mouse the page itself moves sideways: its bar is at the window's foot, and that of the text would be at the
// article's end.
test("in a narrow window with a mouse, what is too wide moves with the page", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 720 });
  await withParts(page, `<p id="in-line">So ${FORMULA} holds.</p>`);
  await page.goto(ARTICLE_PATH);
  expect(await page.evaluate(`getComputedStyle(document.querySelector("main")).overflowX`)).toBe("visible");
  expect(await page.evaluate("document.documentElement.scrollWidth")).toBeGreaterThan(700);
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => page.evaluate("scrollX")).toBeGreaterThan(20);
});

// A jump ended with the heading under the sticky header, which is 92px high on a computer and 254 on a phone.
test("a jump to a section stops below the sticky header, however its rows wrap", async ({ page }) => {
  const lines = "<p>Some words of the article.</p>".repeat(80);
  await withParts(page, `<p><a id="go" href="#Middle">To the middle</a></p>${lines}<h2 id="Middle">Middle</h2>${lines}`);
  const under = () => page.evaluate(`document.getElementById("Middle").getBoundingClientRect().top - document.querySelector(".wl-header").getBoundingClientRect().bottom`) as Promise<number>;
  const heights = new Set<number>();
  for (const width of [1280, 760, 390]) {
    // Opened at the section's own address, and by a link on the page.
    await page.setViewportSize({ width, height: 860 });
    await page.goto("about:blank");
    await page.goto(`${ARTICLE_PATH}#Middle`);
    await expect.poll(under, { message: `opened at ${width}` }).toBeGreaterThanOrEqual(0);
    expect(await under(), `opened at ${width}`).toBeLessThan(40);
    await page.evaluate("window.scrollTo(0, 0)");
    await page.locator("#go").click();
    await expect.poll(under, { message: `followed at ${width}` }).toBeLessThan(40);
    expect(await under(), `followed at ${width}`).toBeGreaterThanOrEqual(0);
    heights.add(Math.round((await page.locator(".wl-header").boundingBox())!.height));
  }
  expect(heights.size).toBe(3);
  // The window made wider while the page is open: the header is lower, and so is the place where a jump stops.
  await page.setViewportSize({ width: 1280, height: 860 });
  await page.evaluate("window.scrollTo(0, 0)");
  await page.locator("#go").click();
  await expect.poll(under).toBeLessThan(40);
  expect(await under()).toBeGreaterThanOrEqual(0);
});

test("a jump to a section stops below the sticky header before the page's script has measured it", async ({ page }) => {
  const lines = "<p>Some words of the article.</p>".repeat(80);
  await withParts(page, `${lines}<h2 id="Middle">Middle</h2>${lines}`);
  await page.route("**/assets/script.js*", (route) => route.abort());
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 860 });
    await page.goto("about:blank");
    await page.goto(`${ARTICLE_PATH}#Middle`);
    const under = await page.evaluate(`document.getElementById("Middle").getBoundingClientRect().top - document.querySelector(".wl-header").getBoundingClientRect().bottom`) as number;
    expect(under, `at ${width}`).toBeGreaterThanOrEqual(0);
    // (The room is set for the highest header that a phone's fonts make. With those of a Linux machine it is a line lower.)
    expect(under, `at ${width}`).toBeLessThan(width > 640 ? 40 : 80);
  }
});

// Where the Tab key goes next, the browser brings into the window and no further. Going back, that was under the header;
// going on, under the notice at the window's foot, which reaches 95px up on a phone. In a narrow window a long formula
// scrolls by itself, and is such a stop too; and the stop before the first of the text is in the box above it. (A long
// title makes the header 275px high on the narrowest phones.)
test("the next stop of the Tab key, forwards and backwards, is clear of the header and of the notice at the window's foot", async ({ page }) => {
  test.setTimeout(90_000);
  const own = `<math class="mwe-math-element mwe-math-element-block" display="block" xmlns="http://www.w3.org/1998/Math/MathML"><mrow>${TERMS}</mrow></math>`;
  await withParts(page, "<style>@media (max-width: 330px) { .wl-header { box-sizing: border-box; height: 275px; } }</style>"
    + Array.from({ length: 60 }, (_, i) => `<p>Some <a href="#one">words</a> of the article, and <a href="#two" id="two-${i}">others</a>.</p>${i % 4 ? "" : own}`).join(""), "/Widget_lemma");
  for (const [width, height] of [[1280, 800], [640, 480], [390, 720], [320, 720]]) {
    await page.setViewportSize({ width, height });
    await page.goto("/Widget_lemma");
    if (width === 320) expect(await page.evaluate(`document.querySelector(".wl-header").getBoundingClientRect().bottom`)).toBe(275);
    await page.locator("#two-30").focus();
    const stops: string[] = [], covered: string[] = [];
    const press = async (key: string) => {
      await page.keyboard.press(key);
      const at = await page.evaluate(`(() => { const e = document.activeElement, r = e.getBoundingClientRect();
        return { tag: e.closest("main") ? e.localName : e.className, under: r.top - document.querySelector(".wl-header").getBoundingClientRect().bottom, over: innerHeight - r.bottom }; })()`) as { tag: string; under: number; over: number };
      stops.push(at.tag);
      if (at.under < 0 || at.over < 95) covered.push(`${key} to stop ${stops.length}, ${at.tag}: ${Math.round(at.under)} below the header, ${Math.round(at.over)} above the foot`);
    };
    for (let i = 0; i < 30; i++) await press("Tab");
    while (stops.length < 160 && stops[stops.length - 1] !== "wl-articles-box-link") await press("Shift+Tab");
    expect(covered, `at ${width}`).toEqual([]);
    expect([...new Set(stops)].sort(), `at ${width}`).toEqual(width > 640 ? ["a", "wl-articles-box-link"] : ["a", "math", "wl-articles-box-link"]);
  }
});

// Safari tells of the focus first and brings the highlight into the window afterwards. Its box was placed by then, and
// with the page moved it lay over the words. (Chrome scrolls first, so what Safari does is done by hand here.)
test("a highlight's box goes along when the page scrolls to the highlight after it got the focus, and not later", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await withParts(page, `<style>main { padding-bottom: 2000px !important; }</style>${"<p>Some words of the article.</p>".repeat(40)}`);
  await page.goto(ARTICLE_PATH);
  const words = page.locator(".anno[tabindex]").first(), box = page.locator("#wl-tooltip");
  await page.evaluate(`window.scrollBy(0, document.querySelector(".anno[tabindex]").getBoundingClientRect().top - 300)`);
  for (const [by, bar] of [[-90, false], [90, false], [90, true]] as const) {
    // (Where the Tab key comes from Safari's address bar, the highlight has the focus before the window, and the page moves a moment later.)
    await page.evaluate(`(async () => { const e = document.querySelector(".anno[tabindex]"); e.blur(); e.focus({ preventScroll: true }); if (${bar}) { window.dispatchEvent(new Event("focus")); await new Promise((done) => setTimeout(done, 20)); } window.scrollBy(0, ${by}); })()`);
    await expect(box).toBeVisible();
    const apart = async () => { const w = (await words.boundingBox())!, b = (await box.boundingBox())!; return Math.round(b.y - w.y - w.height); };
    await expect.poll(apart, { message: `moved by ${by}${bar ? ", from the address bar" : ""}` }).toBe(8);
    // Whoever scrolls on leaves the box where it is, as with the mouse.
    await page.waitForTimeout(600);
    const stood = (await box.boundingBox())!.y;
    await page.evaluate("window.scrollBy(0, -40)");
    await page.waitForTimeout(100);
    expect((await box.boundingBox())!.y).toBe(stood);
    await page.evaluate("window.scrollBy(0, 40)");
  }
});

// A press gives the focus too, but no page moves for it. With the box going along in that first moment, whoever clicked
// and turned the wheel had it under the pointer, and there it stayed, over the text.
test("a click on a highlight and the wheel turned at once leave its box where it opened, and it closes", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await withParts(page, `<style>main { padding-bottom: 2000px !important; }</style>${"<p>Some words of the article.</p>".repeat(40)}`);
  await page.goto(ARTICLE_PATH);
  await page.evaluate(`window.scrollBy(0, document.querySelector(".anno").getBoundingClientRect().top - 300)`);
  const box = page.locator("#wl-tooltip");
  await page.locator(".anno").first().click({ position: { x: 8, y: 6 } });
  await expect(box).toBeVisible();
  for (let i = 0; i < 3; i++) await page.mouse.wheel(0, 20); // (No further: the next highlight would come under the pointer.)
  await page.waitForTimeout(900);
  await expect(box).toBeHidden();
});

// While somebody goes on with the Tab key, the page moves under a mouse pointer that rests on the text. What came under it
// opened its own box, and what left it closed the one that was open: the highlight with the focus had none.
test("a mouse pointer that rests on the text does not take the box from the highlight that the keyboard has come to", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await withParts(page, `<style>main { padding-bottom: 2000px !important; }</style>${"<p>Some words of the article.</p>".repeat(40)}`);
  await page.goto(ARTICLE_PATH);
  const first = page.locator(".anno").first(), box = page.locator("#wl-tooltip");
  const focus = (nth: number, by: number) => page.evaluate(`(() => { document.querySelectorAll(".anno")[${nth}].focus({ preventScroll: true }); window.scrollBy(0, ${by}); })()`);
  await focus(1, 0);
  await expect(box).toBeVisible();
  const words = await box.innerText();
  for (const [rests, by, before] of [["on a highlight, which leaves it", 0, true], ["where a highlight comes under it", -90, false], ["on the box of the highlight before", 60, true]] as const) {
    await page.mouse.move(2, 790);
    await page.evaluate(`document.activeElement.blur(); window.scrollBy(0, document.querySelector(".anno").getBoundingClientRect().top - 300)`);
    const at = (await first.boundingBox())!;
    await page.mouse.move(at.x + 8, at.y + 6 + by);
    if (by > 0) await focus(0, 0);
    await page.waitForTimeout(600);
    await expect(box, rests).toBeVisible({ visible: before });
    if (before) expect(await box.innerText(), rests).not.toBe(words);
    await focus(1, 90);
    await page.waitForTimeout(800);
    await expect(box, rests).toBeVisible();
    expect(await box.innerText(), rests).toBe(words);
  }
});

// Whoever goes on quickly has left a highlight before that first moment is over, and the page moves for the next stop. The box
// that was closing went along with the words; where it came under a resting pointer, it stayed, now and then over the words with
// the focus. And Safari tells of a pointer that rests in the box only when the page has moved (here told by hand), which held it.
test("the box of a highlight that the keyboard has left closes at once, before the page moves to the next stop", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await withParts(page, `<style>main { padding-bottom: 2000px !important; }</style>${'<p>Some <a href="#one">words</a> of the article.</p>'.repeat(40)}`);
  await page.goto(ARTICLE_PATH);
  await page.evaluate(`window.scrollBy(0, document.querySelector(".anno").getBoundingClientRect().top - 330)`);
  const at = (await page.locator(".anno").first().boundingBox())!, box = page.locator("#wl-tooltip");
  await page.mouse.move(at.x + 30, at.y - 60);
  await page.waitForTimeout(400);
  await page.evaluate(`document.querySelector(".anno").focus({ preventScroll: true })`);
  await expect(box).toBeVisible();
  await page.waitForTimeout(80);
  expect(await page.evaluate(`(() => { document.querySelectorAll("main p a")[38].focus({ preventScroll: true }); window.scrollBy(0, 130); return document.querySelector("#wl-tooltip").hidden; })()`)).toBe(true);
  await page.waitForTimeout(80);
  await page.evaluate(`document.querySelector("#wl-tooltip").dispatchEvent(new MouseEvent("mouseenter")); document.querySelectorAll("main p a")[39].focus({ preventScroll: true })`);
  await page.waitForTimeout(700);
  await expect(box).toBeHidden();
});

// The press on "Report a problem" takes the focus from the highlight, and the box was about to close. Chrome gives the focus to the
// link, which stopped it, Safari gives it to nobody: there the form was gone after a moment, and after a slow press the box itself,
// before the click came. (What Safari does is done by hand here.)
test("the report form stays open that the mouse has opened from the box of a highlight with the focus", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await page.goto(ARTICLE_PATH);
  const box = page.locator("#wl-tooltip"), link = box.locator(".tt-flag-link").first();
  for (const way of ["Chrome's", "Safari's", "Safari's, slowly"]) {
    await page.mouse.move(2, 790);
    await page.evaluate(`document.querySelector(".anno").focus()`);
    await expect(link, way).toBeVisible();
    if (way === "Chrome's") await link.click();
    else if (way === "Safari's") await page.evaluate(`document.querySelector(".anno").blur(); document.querySelector("#wl-tooltip .tt-flag-link").click()`);
    else {
      await page.evaluate(`document.addEventListener("mousedown", (e) => { e.preventDefault(); document.activeElement.blur(); }, { once: true })`);
      await link.click({ delay: 600 });
    }
    await page.waitForTimeout(600);
    await expect(box.locator(".tt-flag-form"), way).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(box, way).toBeHidden();
  }
});

// Whoever wanted to mark a name in the box lost the box: the press took the focus from the highlight.
test("a press of the mouse on the words in the box leaves it open, until the mouse goes out of it", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await page.goto(ARTICLE_PATH);
  const box = page.locator("#wl-tooltip"), words = box.locator(".tt-prov").first();
  await page.mouse.move(2, 790);
  await page.evaluate(`document.querySelector(".anno").focus()`);
  await expect(words).toBeVisible();
  await words.click({ delay: 600 });
  expect(await page.evaluate("document.activeElement === document.body")).toBe(true);
  await page.waitForTimeout(600);
  await expect(box).toBeVisible();
  await page.mouse.move(2, 790);
  await expect(box).toBeHidden();
});

// The browser went on taking the mouse for pressed in the box, for good, when it had been pulled out of it until it closed and was
// let go on a highlight. What the keyboard opened after that stayed open over the text.
test("a mouse that was pressed in the box and let go on a highlight does not hold the next box open", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await page.goto(ARTICLE_PATH);
  const first = page.locator(".anno").first(), box = page.locator("#wl-tooltip"), words = box.locator(".tt-prov").first();
  const focus = () => page.evaluate(`document.querySelector(".anno").focus()`);
  await page.mouse.move(2, 790);
  await focus();
  await words.hover();
  await page.mouse.down();
  await page.mouse.move(2, 790);
  await expect(box).toBeHidden();
  await first.hover();
  await expect(box).toBeVisible();
  await page.mouse.up();
  await page.mouse.move(2, 790);
  await expect(box).toBeHidden();
  await page.evaluate("document.activeElement.blur()");
  await focus();
  await expect(box).toBeVisible();
  await page.mouse.click(2, 790, { button: "right" });
  await expect(box).toBeHidden();
});

// A window or a tab that comes back gives the focus once more to the highlight that had it, and be it from a click. Nobody has
// come to it then and no page moves for it: the mouse is heard at once, and the wheel takes no box along. (Here every page always
// has the focus, so what Chrome tells of a window that comes back is told by hand.)
test("in a window that comes back, the mouse opens and closes the boxes at once", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await withParts(page, `<style>main { padding-bottom: 2000px !important; }</style>${"<p>Some words of the article.</p>".repeat(40)}`);
  await page.goto(ARTICLE_PATH);
  await page.evaluate(`window.scrollBy(0, document.querySelector(".anno").getBoundingClientRect().top - 300)`);
  // The second highlight has the focus: its box opens below its words, and the first stays free.
  const box = page.locator("#wl-tooltip"), words = (nth: number) => page.evaluate(`(() => { const r = document.querySelectorAll(".anno")[${nth}].getClientRects()[0]; return [r.left + 8, r.top + r.height / 2]; })()`) as Promise<[number, number]>;
  const back = () => page.evaluate(`(() => { window.dispatchEvent(new Event("focus")); document.activeElement.dispatchEvent(new FocusEvent("focusin", { bubbles: true })); })()`);
  await page.mouse.click(...await words(1));
  await expect(box).toBeVisible();
  const its = await box.innerText();
  expect(await page.evaluate(`document.activeElement === document.querySelectorAll(".anno")[1]`)).toBe(true);
  await page.waitForTimeout(400);
  await back();
  await page.mouse.move(2, 790);
  await page.waitForTimeout(600);
  await expect(box).toBeHidden();
  await back();
  const stood = (await box.boundingBox())!.y;
  await page.mouse.wheel(0, 30);
  await page.waitForTimeout(200);
  expect((await box.boundingBox())!.y).toBe(stood);
  await back();
  await page.mouse.move(...await words(0));
  await page.waitForTimeout(500);
  expect(await box.innerText()).not.toBe(its);
});

test("a half-written report stays where it is when a highlight gets the focus and the page moves", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 800 });
  await withParts(page, `<style>main { padding-bottom: 2000px !important; }</style>${"<p>Some words of the article.</p>".repeat(40)}`);
  await page.goto(ARTICLE_PATH);
  await page.evaluate(`window.scrollBy(0, document.querySelector(".anno").getBoundingClientRect().top - 300)`);
  const box = page.locator("#wl-tooltip"), comment = box.locator(".tt-flag-comment");
  await page.locator(".anno").first().hover();
  await box.locator(".tt-flag-link").first().click();
  await comment.fill("This is only");
  const stood = await box.boundingBox();
  for (const [whose, nth] of [["another highlight", 1], ["its own highlight", 0]] as const) {
    await page.evaluate(`(() => { document.querySelectorAll(".anno")[${nth}].focus({ preventScroll: true }); window.scrollBy(0, 45); })()`);
    await page.waitForTimeout(300);
    expect(await box.boundingBox(), whose).toEqual(stood);
  }
  await expect(comment).toHaveValue("This is only");
});

// Safari draws a tall bracket at the size of one letter as soon as any style of it changes, and be it one that is only
// handed down. So the number that the script writes on <html>, how high the header is, may reach no formula.
test("what the script measures of the header changes no style inside a formula", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 900 });
  await withParts(page, `<p id="in-line">So ${FORMULA} holds.</p><h2 id="Middle">Middle</h2>`);
  await page.goto(ARTICLE_PATH);
  const styles = () => page.evaluate(`["#Middle", "#in-line math", "#in-line mo"].map((s) => [...document.querySelector(s).computedStyleMap()].map(([name, value]) => name + ": " + value).join("\\n"))`) as Promise<string[]>;
  const measured = await styles();
  await page.evaluate(`document.documentElement.removeAttribute("style")`);
  const without = await styles();
  expect(without[0], "a heading has its room from it").not.toBe(measured[0]);
  expect(measured[1]).toContain("--below-header");
  expect(without.slice(1)).toEqual(measured.slice(1));
});

// For the same reason no new kind of wheel or pointer listener may come once a formula is laid out: Safari hands down, as a
// style, which kinds the window and the highlights have. Chromium does not, so the calls are watched: what script.js adds, the
// page's first script has put on the window before (engine/page.ts), as one that waits for the listener where the later one does.
test("the script adds no kind of wheel or pointer listener that the window did not have before the text", async ({ page }) => {
  await withParts(page, `<p>So ${FORMULA} holds.</p>`);
  await page.addInitScript(`(() => {
    const add = EventTarget.prototype.addEventListener; window.__kinds = [];
    EventTarget.prototype.addEventListener = function (kind, does, how) {
      // Above every formula, and where nothing is said the page does not wait there for a wheel or a moving finger.
      const above = [window, document, document.documentElement, document.body].includes(this);
      const passive = how?.passive ?? (above && /^(mouse)?wheel$|^touch(start|move)$/.test(kind));
      if (/wheel|^(pointer|touch|gesture)/.test(kind)) window.__kinds.push({ kind, above, waits: !passive, late: !!document.querySelector("main") });
      return add.call(this, kind, does, how);
    };
  })()`);
  await page.goto(ARTICLE_PATH);
  await page.locator(".anno").first().click();
  await expect(page.locator("#wl-tooltip")).toBeVisible();
  await page.keyboard.press("Escape");
  const kinds = await page.evaluate("window.__kinds") as { kind: string; above: boolean; waits: boolean; late: boolean }[];
  const early = kinds.filter((k) => !k.late && k.above), late = kinds.filter((k) => k.late);
  expect(late.map((k) => k.kind)).toContain("wheel");
  for (const k of late) {
    expect(early.some((e) => e.kind === k.kind && (e.waits || !k.waits)), `${JSON.stringify(k)}: the page's first script needs it too (engine/page.ts)`).toBe(true);
  }
});

// Whenever Safari works out all styles anew it draws the long and the tall signs small, and some of these moments tell the page
// nothing. So it watches a formula of its own, puts all signs in anew when the size of that one changes, before the frame is
// drawn, and nothing but the signs. (Chromium draws them right in any case: here the test says that this is Safari's engine,
// and changes the size of that formula, which has its own again once its sign is put in anew.)
test("in Safari's engine the signs of the formulas are put in anew when a formula that nobody sees changes its size, and for paper", async ({ page }) => {
  const formula = `<math xmlns="http://www.w3.org/1998/Math/MathML"><semantics><mrow><mstyle displaystyle="true"><mover><mi>x</mi><mo>\u00af</mo></mover><mo>=</mo><mtable><mtr><mtd><mo>(</mo></mtd></mtr></mtable></mstyle></mrow></semantics></math>`;
  await withParts(page, `<p id="alone">So ${formula} holds.</p><p id="deep">So <b>that <span class="mwe-math-element"><span>${formula}</span></span></b> holds.</p>`);
  await page.addInitScript(`(() => {
    const put = Node.prototype.insertBefore; window.__put = {}; window.__errors = [];
    Node.prototype.insertBefore = function (node, next) {
      const part = this.closest?.("#alone, #deep, #wl-watched"), what = part && part.id + " " + node.localName;
      if (part) window.__put[what] = (window.__put[what] ?? 0) + 1;
      if (part?.id === "wl-watched") part.querySelector("mi").style.fontSize = "";
      return put.call(this, node, next);
    };
    addEventListener("error", (event) => window.__errors.push(event.message));
  })()`);
  const put = () => page.evaluate("window.__put") as Promise<Record<string, number>>;
  const times = async (count: number, why: string) => {
    const signs: Record<string, number> = count ? { "alone mo": 3 * count, "deep mo": 3 * count, "wl-watched mo": count } : {};
    await expect.poll(put, { message: why }).toEqual(signs);
    await page.waitForTimeout(300);
    expect(await put(), `${why}, and no more than that`).toEqual(signs);
  };
  const stands = () => page.evaluate(`[document.documentElement.scrollWidth, document.documentElement.scrollHeight, ...[...document.querySelectorAll("#alone, #deep")].map((part) => part.innerHTML)]`);
  const shrink = () => page.evaluate(`document.querySelector("#wl-watched mi").style.fontSize = "40px"`);
  await page.goto(ARTICLE_PATH);
  await page.emulateMedia({ media: "print" });
  await page.emulateMedia({ media: "screen" });
  await times(0, "any other engine leaves them alone");
  await expect(page.locator("#wl-watched")).toHaveCount(0);
  const stood = await stands();

  await page.addInitScript("window.GestureEvent = function () {}");
  await page.reload();
  await times(1, "the page is there");
  await expect(page.locator("#wl-watched")).toBeHidden();
  expect(await page.evaluate(`[...document.querySelectorAll("#wl-watched *")].map((part) => [part.localName, ...part.getAttributeNames().filter((name) => name !== "style")].join(" "))`),
    "an arrow over two letters: over one, or if it may not stretch, it could not shrink").toEqual(["math", "mover", "mrow", "mi", "mi", "mo"]);
  await expect(page.locator("#wl-watched")).toHaveText("PQ\u2192");
  expect(await page.evaluate(`[...document.querySelectorAll("#alone mo, #wl-watched mo")].map((sign) => getComputedStyle(sign).getPropertyValue("--below-header"))`),
    "the header's height, which shrinks nothing in the text").toEqual(Array(4).fill("0px"));
  // Words are marked up to a formula's last sign, backwards to its first one, and up to the place behind the second.
  for (const [count, from, to] of [[2, "p.firstChild, 1", "p.querySelector('mtd mo').firstChild, 1"], [3, "p.lastChild, 3", "p.querySelector('mover mo').firstChild, 0"], [4, "p.firstChild, 1", "p.querySelector('mstyle'), 2"]] as const) {
    const marked = () => page.evaluate(`(() => { const p = document.querySelector("#alone"), s = getSelection(), at = (node, end) => { const path = []; for (; node !== p; node = node.parentNode) path.unshift([...node.parentNode.childNodes].indexOf(node)); return path + ":" + end; };
      return [at(s.anchorNode, s.anchorOffset), at(s.focusNode, s.focusOffset)]; })()`);
    await page.evaluate(`(() => { const p = document.querySelector("#alone"); getSelection().setBaseAndExtent(${from}, ${to}); })()`);
    const mark = await marked();
    await shrink();
    await times(count, "the formula that nobody sees has another size");
    expect(await marked(), "what was marked").toEqual(mark);
  }
  // A message comes when the frame has been drawn.
  expect(await page.evaluate(`new Promise((done) => requestAnimationFrame(() => {
    document.querySelector("#wl-watched mi").style.fontSize = "40px";
    const drawn = new MessageChannel(); drawn.port1.onmessage = () => done(window.__put["alone mo"]); drawn.port2.postMessage(0);
  }))`), "before the frame is drawn").toBe(3 * 5);
  await times(5, "in one frame");
  // What is marked is marked anew only where that was lost: otherwise the caret would leave its field.
  const field = (await page.locator("#wl-search").boundingBox())!;
  await page.mouse.click(field.x + 30, field.y + field.height / 2);
  await page.keyboard.type("ab");
  await shrink();
  await times(6, "with the caret in a field");
  await page.keyboard.type("c");
  await expect(page.locator("#wl-search")).toHaveValue("abc");
  await page.emulateMedia({ media: "print" });
  await times(7, "on paper");
  await page.emulateMedia({ media: "screen" });
  await times(8, "after printing");
  expect(await stands(), "where they stood").toEqual(stood);
  expect(await page.evaluate("window.__errors")).toEqual([]);
});

// What centres blocks as well as words is handed down to a formula's letters and signs, and Safari then centres each by itself,
// with gaps between them. Chromium does not, but it hands the style down too.
test("no letter of a formula is centred by itself in a table's title, a centred cell or a centred line", async ({ page }) => {
  // The older pages' formulas have one part more around everything.
  const older = FORMULA.replace("<mrow>", "<semantics><mrow>").replace("</mrow></math>", `</mrow><annotation encoding="application/x-tex">x</annotation></semantics></math>`);
  expect(older).toMatch(/<math[^>]*><semantics><mrow>.*<\/mrow><annotation.*<\/semantics><\/math>/s);
  await withParts(page, `<table><caption>So ${FORMULA}</caption><tr><td align="center">${older}</td></tr></table><center>${FORMULA}</center>`);
  await page.goto(ARTICLE_PATH);
  const aligned = (what: string) => page.evaluate(`[...document.querySelectorAll("main :is(caption, td[align], center)${what}")].map((part) => getComputedStyle(part).textAlign)`) as Promise<string[]>;
  expect(await aligned(":has(math)"), "what is around the formulas").toEqual(Array(3).fill("-webkit-center"));
  const parts = await aligned(" math :is(mi, mo)");
  expect(parts.length).toBeGreaterThan(200);
  expect([...new Set(parts)], "their letters and signs").toEqual(["start"]);
});

// The article's own style colours the text of a numbered equation that a link has led to. That reaches the signs of the formula
// there and no other, so the page cannot notice how Safari draws them small.
test("a numbered equation that a link has led to keeps the colour of its text", async ({ page }) => {
  await withParts(page, `<style>.mw-parser-output table.numblk:target { color: rgb(1, 2, 3); background-color: rgb(207, 232, 253); }</style>`
    + `<p><a id="go" href="#math_6">Equation 6</a></p><div class="mw-parser-output"><table class="numblk" id="math_6"><tr><td>${FORMULA}</td></tr></table></div>`);
  await page.goto(ARTICLE_PATH);
  const look = () => page.evaluate(`[getComputedStyle(document.querySelector("#math_6 mo")).color, getComputedStyle(document.querySelector("#math_6")).backgroundColor]`) as Promise<string[]>;
  const [colour, ground] = await look();
  await page.locator("#go").click();
  await expect(page.locator("#math_6:target")).toHaveCount(1);
  const [then, below] = await look();
  expect(then).toBe(colour);
  expect(below, "what shows which one it is").not.toBe(ground);
});

// The first form of the repair gave the room above a jump's end to the page (scroll-padding). The header's own field stands
// in that room: with every letter typed there the page ran up, and with every press of the Tab key.
test("typing in the header's search field, or the Tab key through the header, leaves the text where it is", async ({ page }) => {
  await withParts(page, "<p>Some words of the article.</p>".repeat(160));
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto(ARTICLE_PATH);
    await page.evaluate("window.scrollTo(0, 2000)");
    // By the mouse itself: a click of the locator may scroll.
    const field = (await page.locator("#wl-search").boundingBox())!;
    await page.mouse.click(field.x + 30, field.y + field.height / 2);
    await expect(page.locator("#wl-search")).toBeFocused();
    for (const key of ["r", "i", "Backspace", "ArrowLeft", "i", "Escape", "Tab", "Tab"]) {
      await page.keyboard.press(key);
      await page.waitForTimeout(80);
      expect(await page.evaluate("scrollY"), `${key} at ${width}`).toBe(2000);
    }
  }
});

test("returns to the article after development login", async ({ page }) => {
  const errors = collectPageErrors(page);
  await page.goto(ARTICLE_PATH);
  await page.getByRole("link", { name: "Sign in to edit" }).click();

  await expect(page).toHaveURL(/\/Test_Article$/);
  await expect(page.locator("#wlr-bar")).toContainText("editing as Dev User");
  await expect(page.getByRole("link", { name: "Sign in to edit" })).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("rejects a hostile login return target without leaving loopback", async ({ page }) => {
  await page.goto(`/login?returnTo=${encodeURIComponent("javascript:globalThis.__wlInjected=true")}`);

  await expect(page).toHaveURL(/\/$/);
  await expect(page).toHaveTitle(/WikiLean/);
  expect(new URL(page.url()).hostname).toBe("127.0.0.1");
  expect(await page.evaluate(() => Reflect.get(globalThis, "__wlInjected"))).toBeUndefined();
});

test("persists an explicit theme selection across reload", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto(ARTICLE_PATH);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

  const toggle = page.getByRole("button", { name: "Dark mode" });
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await toggle.click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  // The toggle announces its state (the UX audit of 2026-12-02, quick win 7).
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect.poll(() => page.evaluate(() => localStorage.getItem("wl-theme"))).toBe("dark");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("moves, traps, and restores focus for the annotation editor", async ({ page }) => {
  await page.goto(`/login?returnTo=${encodeURIComponent(ARTICLE_PATH)}`);
  await expect(page).toHaveURL(/\/Test_Article$/);
  await page.evaluate(() => localStorage.setItem("wl_editor_intro_seen", "1"));
  await page.reload();

  const highlight = page.locator(".anno").first();
  await highlight.click();

  const dialog = page.getByRole("dialog", { name: /Edit: Abelian group/ });
  await expect(dialog).toBeVisible();
  await expect(page.getByLabel("Status", { exact: true })).toBeFocused();

  const close = page.getByRole("button", { name: "Close editor" });
  await close.focus();
  await page.keyboard.press("Shift+Tab");
  await expect(dialog.getByRole("button", { name: "Delete" })).toBeFocused();

  const label = page.getByLabel("Label", { exact: true });
  await label.fill("Unsaved label");
  page.once("dialog", async (confirmation) => confirmation.dismiss());
  await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  await expect(label).toBeFocused();
  await expect(label).toHaveValue("Unsaved label");

  await label.fill("Abelian group");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(highlight).toBeFocused();
});
