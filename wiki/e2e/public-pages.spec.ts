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
  await expect(page.locator("main pre").first()).toHaveText("curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh");
  await expect(page.getByRole("link", { name: "Mint a token", exact: true })).toHaveAttribute("href", "/agents");
  const signIn = page.getByRole("link", { name: "Sign in", exact: true });
  await expect(signIn).toHaveCount(2);
  await expect(signIn.first()).toHaveAttribute("href", "/login?returnTo=%2Fcontribute");
  await expect(signIn.nth(1)).toHaveAttribute("href", "/login");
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

// Two commands (the maintainer: "make it really easy for anyone to start contributing", and "2/3 at
// most"): sign in, paste the installer (`wikilean start` asks the rest), then `wikilean work --loop`;
// the extras below. The page keeps its links and fits a phone.
test("Contribute leads with sign-in and the two commands, keeps its links, and fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/contribute");
  await expect(page.locator("main h2")).toHaveText(["Contribute with your own Claude", "Check or add a link by hand", "What you are sharing"]);
  await expect(page.locator("main ol.steps > li")).toHaveCount(3);
  await expect(page.locator("main ol.steps > li").first().getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login?returnTo=%2Fcontribute");
  await expect(page.locator("main pre")).toHaveText(["curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh",
    "wikilean work --loop", "wikilean                              # what is open, and what you last did\nwikilean work                         # one round\nwikilean work --loop --only extract   # only extraction"], { useInnerText: false });
  await expect(page.locator("main ol.steps pre")).toHaveCount(2);
  for (const href of ["/articles", "/login", "/agents", "https://github.com/Deicyde/WikiLean/blob/main/worker/install.sh",
    "https://github.com/Deicyde/WikiLean/blob/main/docs/START-CONTRIBUTING.md#3-run-the-whole-locate-pipeline-on-your-machine--open",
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

// The one line wraps inside its box at any width (review N11 and S-C, 2026-12-10), and its Copy
// button sits beside it and copies it whole. Each of the two commands has one; the block of
// extras (several lines, which pasted whole would run in turn) has none.
test("Contribute's one line wraps at every width and copies whole with its Copy button", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const line = "curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh";
  const block = page.locator("main pre").first();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await page.goto("/contribute");
    await expect(page.locator("main pre")).toHaveCount(3);
    await expect(page.locator("main .cmd .copy")).toHaveCount(2);
    await expect(page.locator("main .cmd pre")).toHaveText([line, "wikilean work --loop"]);
    const box = await block.evaluate((el) => {
      const pre = el as unknown as { scrollWidth: number; clientWidth: number; getBoundingClientRect(): { right: number }; nextElementSibling: { getBoundingClientRect(): { left: number } } | null };
      return { scroll: pre.scrollWidth, client: pre.clientWidth, right: pre.getBoundingClientRect().right, button: pre.nextElementSibling!.getBoundingClientRect().left };
    });
    expect(box.scroll, `${width}`).toBeLessThanOrEqual(box.client);
    expect(box.right, `${width}`).toBeLessThanOrEqual(width);
    expect(box.right, `${width}`).toBeLessThanOrEqual(box.button);
    expect(await page.locator("html").evaluate((el) => el.scrollWidth - el.clientWidth), `${width}`).toBe(0);
  }
  const copy = page.getByRole("button", { name: /^Copy: / }).first();
  await expect(copy).toHaveAccessibleName(`Copy: ${line}`);
  await copy.click();
  await expect(copy).toHaveText("Copied");
  await expect(page.getByRole("status")).toHaveText("Copied to the clipboard.");
  expect(await page.evaluate(() => (globalThis as unknown as { navigator: { clipboard: { readText(): Promise<string> } } }).navigator.clipboard.readText()))
    .toBe(line);
});
