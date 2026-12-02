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
