import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") {
      throw new Error(`browser test attempted an external request: ${url.href}`);
    }
    await route.continue();
  });
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`public entry pages are readable on a phone in ${colorScheme} mode`, async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    await page.emulateMedia({ colorScheme });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    for (const path of ["/", "/contribute", "/about"]) {
      await page.goto(path);
      await expect(page.getByRole("main")).toBeVisible();
      expect(await page.locator("html").evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
      const audit = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
      expect(audit.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    }
    expect(errors).toEqual([]);
  });
}

// The 404 is the one page of the site the Worker never renders — it is a static asset
// built by site/build_static_pages.py — and it carried the pre-restyle header, no
// <main>, no <h1> and no footer (the UX audit of 2026-12-02, item 10 and B5).
test("the 404 page is on the shared chrome, with a main landmark and a heading", async ({ page }) => {
  const response = await page.goto("/no-such-page-ux-audit-2026");
  expect(response?.status()).toBe(404);
  await expect(page.locator("header.wl-header .wl-brand")).toHaveText("WikiLean");
  await expect(page.locator("header.wl-header").getByRole("link", { name: "Articles", exact: true }))
    .toHaveAttribute("href", "/articles");
  await expect(page.locator("#wl-theme-toggle")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByRole("main")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("That page is not here");
  await expect(page.locator("footer").getByRole("link", { name: "Wikifunctions" })).toHaveCount(1);
  const audit = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa", "best-practice"]).analyze();
  expect(audit.violations.filter((v) => ["landmark-one-main", "page-has-heading-one", "region"]
    .includes(v.id))).toEqual([]);
});

test("a new visitor can reach an article and find the contribution instructions", async ({ page }) => {
  const graphRequests: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname.startsWith("/brain")) graphRequests.push(request.url());
  });
  await page.goto("/");
  await page.getByRole("link", { name: "Browse articles", exact: true }).click();
  await expect(page.locator("#articles-q")).toBeVisible();
  await expect(page.locator("#articles-about")).not.toHaveAttribute("open");
  await expect(page.getByRole("region", { name: "Table: By library" })).toBeHidden();
  await page.locator("#articles-list").getByRole("link", { name: "Widget lemma", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Widget lemma");
  await page.locator("header").getByRole("link", { name: "Contribute", exact: true }).click();
  await expect(page.getByRole("link", { name: "Manage agents", exact: true })).toHaveAttribute("href", "/agents");
  await expect(page.getByRole("link", { name: "Sign in", exact: true })).toHaveAttribute("href", "/login");
  expect(graphRequests).toEqual([]);
});

test("an owner can enable laptop contributions without editing an article", async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: "wl_dev_user", value: "u-patroller", url: baseURL! }]);
  await page.goto("/agents");
  await expect(page.getByRole("heading", { name: "Enable contributions" })).toBeVisible();
  await page.getByRole("button", { name: "Accept contribution terms" }).click();
  await expect(page.getByRole("status")).toHaveText("Read and check the agreement first.");
  await page.locator("#cc0-agreement").check();
  await page.getByRole("button", { name: "Accept contribution terms" }).click();
  await expect(page.getByText("You have accepted the CC0 contribution agreement.", { exact: false })).toBeVisible();
  await expect(page.getByRole("link", { name: "Submit pipeline results from your laptop" })).toBeVisible();
});

// Agents first, and short (the maintainer, 2026-12-10). Every link the old Contribute page had is
// still on it, and the commands are code a phone can scroll sideways, not a page that does.
test("Contribute leads with the agent path, keeps every link it had, and fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/contribute");
  await expect(page.locator("main h2")).toHaveText(["Contribute with an agent", "Check or add a link by hand", "What you are sharing"]);
  await expect(page.locator("main ol.steps > li")).toHaveCount(4);
  await expect(page.locator("main pre").first()).toHaveText('uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"');
  for (const href of ["/articles", "/login", "/agents", "https://github.com/Deicyde/WikiLean/blob/main/docs/START-CONTRIBUTING.md",
    "https://github.com/Deicyde/WikiLean/blob/main/docs/INTAKE.md#submit-from-your-laptop",
    "https://github.com/Deicyde/WikiLean/blob/main/CONTRIBUTING.md#data--research-notice"]) {
    expect(await page.locator(`main a[href="${href}"]`).count(), href).toBeGreaterThan(0);
  }
  expect(await page.locator("html").evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
  await page.goto("/about");
  for (const href of ["/articles", "https://github.com/Deicyde/WikiLean/blob/main/docs/COMPANION-NATIVE.md", "https://litgraph.jackmccarthy.org/",
    "/contribute", "/proposals", "/flags", "/recent-changes", "https://github.com/Deicyde/WikiLean/blob/main/CONTRIBUTING.md#data--research-notice",
    "/brain/api", "/mcp", "/concepts", "https://github.com/Deicyde/WikiLean"]) {
    expect(await page.locator(`main a[href="${href}"]`).count(), href).toBeGreaterThan(0);
  }
});

// Review N11 and the second review's S-C (2026-12-10): at any width a long command wraps inside
// its box, so none is cut off with no sign that it scrolls (at 1440 the Copy button beside it once
// hid the install command's `worker"`), and each command has a Copy button that copies it whole.
test("Contribute's commands wrap at every width and each copies whole with its Copy button", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const blocks = page.locator("main pre");
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await page.goto("/contribute");
    await expect(blocks).toHaveCount(4);
    await expect(page.locator("main .cmd .copy")).toHaveCount(3);
    for (let i = 0; i < 4; i++) {
      const box = await blocks.nth(i).evaluate((el) => {
        const pre = el as unknown as { scrollWidth: number; clientWidth: number; getBoundingClientRect(): { right: number }; nextElementSibling: { className: string; getBoundingClientRect(): { left: number } } | null };
        const copy = pre.nextElementSibling && pre.nextElementSibling.className === "copy" ? pre.nextElementSibling : null;
        return { scroll: pre.scrollWidth, client: pre.clientWidth, right: pre.getBoundingClientRect().right, button: copy ? copy.getBoundingClientRect().left : null };
      });
      expect(box.scroll, `${width} pre ${i}`).toBeLessThanOrEqual(box.client);
      expect(box.right, `${width} pre ${i}`).toBeLessThanOrEqual(width);
      // Its Copy button sits beside it, never over it.
      if (box.button !== null) expect(box.right, `${width} pre ${i}`).toBeLessThanOrEqual(box.button);
    }
    expect(await page.locator("html").evaluate((el) => el.scrollWidth - el.clientWidth), `${width}`).toBe(0);
  }
  // One per one-line command: the three-line block of step 3 has none, since pasted whole it would
  // send straight after its preview.
  const copies = page.getByRole("button", { name: /^Copy: / });
  await expect(copies).toHaveCount(3);
  await expect(copies.first()).toHaveAccessibleName('Copy: uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"');
  await expect(copies.nth(1)).toHaveAccessibleName("Copy: wikilean login");
  await expect(copies.nth(2)).toHaveAccessibleName("Copy: wikilean work --unit locate --enable-locate");
  await copies.first().click();
  await expect(copies.first()).toHaveText("Copied");
  await expect(page.getByRole("status")).toHaveText("Copied to the clipboard.");
  expect(await page.evaluate(() => (globalThis as unknown as { navigator: { clipboard: { readText(): Promise<string> } } }).navigator.clipboard.readText()))
    .toBe('uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"');
  await copies.nth(2).click();
  expect(await page.evaluate(() => (globalThis as unknown as { navigator: { clipboard: { readText(): Promise<string> } } }).navigator.clipboard.readText()))
    .toBe("wikilean work --unit locate --enable-locate");
  // Nothing scrolls sideways, buttons and all.
  expect(await page.locator("html").evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
});
