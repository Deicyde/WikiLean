import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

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
  await page.getByText("Connection problems?").click();
  await expect(page.getByRole("link", { name: "Mint a token", exact: true })).toHaveAttribute("href", "/agents");
  const signIn = page.getByRole("link", { name: "Sign in", exact: true });
  await expect(signIn).toHaveCount(2);
  await expect(signIn.first()).toHaveAttribute("href", "/login?returnTo=%2Fcontribute");
  await expect(signIn.nth(1)).toHaveAttribute("href", "/login");
  expect(graphRequests).toEqual([]);
});

// Each of the three single-declaration examples in the fixture store has its own
// passage address. The fourth formalization needs two parts and cannot stand alone.
const examples = new Map([
  ["/articles/1001/Widget_lemma#p-3fa91c07", {
    title: "Widget lemma", revision: 2002, quote: "every finite widget admits a spanning gadget",
    declaration: "Widget.exists_spanning_gadget",
  }],
  ["/articles/1003/Gadget_(mathematics)#p-7d2c9e10", {
    title: "Gadget (mathematics)", revision: 2004, quote: "a gadget is a widget together with a chosen basepoint",
    declaration: "Gadget",
  }],
  ["/articles/1003/Gadget_(mathematics)#p-c93b0d58", {
    title: "Gadget (mathematics)", revision: 2004,
    quote: "Moreover, the gadgets on a widget correspond bijectively to all its vertices.",
    declaration: "Gadget.equivVertex",
  }],
]);

async function currentAnnotation(page: Page) {
  const current = page.locator(".example-current");
  const context = current.getByRole("link", { name: "See in context" });
  await expect(context).toBeVisible();
  const href = await context.getAttribute("href") ?? "";
  const annotation = examples.get(href);
  if (!annotation) throw new Error(`Unexpected annotation address ${href}`);
  await expect(current.locator("h2 a")).toHaveAttribute("href", href);
  await expect(current.locator("h2 a")).toHaveText(annotation.title);
  await expect(current.locator("blockquote mark")).toHaveText(annotation.quote);
  await expect(current.locator("figcaption")).toContainText(String(annotation.revision));
  await expect(current.locator("code")).toHaveText(annotation.declaration);
  return { href, title: annotation.title, context };
}

test("home search filters articles by title and the example links to its exact passage", async ({ page }) => {
  await page.goto("/");
  const search = page.getByRole("searchbox", { name: "Search articles by title" });
  await search.fill("Widget");
  await search.press("Enter");
  await expect(page).toHaveURL(/\/articles\?q=Widget$/);
  await expect(page.locator("#articles-q")).toHaveValue("Widget");
  await expect(page.locator("#articles-list").getByRole("link", { name: "Widget lemma" })).toBeVisible();
  await page.goto("/");
  const { href, title, context } = await currentAnnotation(page);
  await context.click();
  await expect(page).toHaveURL(href);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(title);
  await expect(page.locator(new URL(page.url()).hash)).toBeVisible();
});

test("refresh and dice use every annotation before repeating, without reloading on a roll", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  await page.goto("/");
  await page.getByRole("link", { name: "Random annotation" }).click();
  await expect(page.getByRole("button", { name: "Roll again" })).toBeInViewport();
  const first = await currentAnnotation(page);
  await page.reload();
  const second = await currentAnnotation(page);
  expect(second.href).not.toBe(first.href);
  const requests: string[] = [];
  page.on("request", request => requests.push(request.url()));
  const roll = page.getByRole("button", { name: "Roll again" });
  await expect(page.locator(".example-current")).toHaveAttribute("aria-live", "polite");
  await roll.focus();
  await page.keyboard.press("Enter");
  await expect(roll).toBeFocused();
  const third = await currentAnnotation(page);
  expect(new Set([first.href, second.href, third.href])).toEqual(new Set(examples.keys()));
  await roll.click();
  expect((await currentAnnotation(page)).href).not.toBe(third.href);
  expect(await page.locator("html").evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0);
  expect(requests).toEqual([]);
});

test("home works with scripts off and hides inactive illustration controls", async ({ browser, baseURL }) => {
  const page = await browser.newPage({ javaScriptEnabled: false, baseURL });
  try {
    await page.goto("/");
    await expect(page.getByRole("link", { name: "Read Sphere" })).toBeVisible();
    await expect(page.locator(".plate-controls")).toBeHidden();
    await currentAnnotation(page);
    await expect(page.locator(".example button")).toBeHidden();
    await page.getByRole("searchbox", { name: "Search articles by title" }).fill("Widget");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(page.locator("#articles-list").getByRole("link", { name: "Widget lemma" })).toBeVisible();
  } finally {
    await page.close();
  }
});

test("illustration buttons cycle through linked articles in both directions", async ({ page }) => {
  await page.goto("/");
  const current = page.locator(".plates figure:visible a");
  await expect(current).toHaveAttribute("href", "/articles/27859/Sphere");
  const next = page.getByRole("button", { name: "Next illustration" });
  await next.click();
  await expect(current).toHaveAttribute("href", "/articles/26513034/Pythagorean_theorem");
  await next.click();
  await expect(current).toHaveAttribute("href", "/articles/59038/Fourier_series");
  await next.click();
  await expect(current).toHaveAccessibleName("Read Sphere");
  await page.getByRole("button", { name: "Previous illustration" }).click();
  await expect(current).toHaveAccessibleName("Read Fourier series");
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

// Everyone sees just the installer, the survey and one live command. The other
// providers and troubleshooting details should not crowd out the first run.
test("Contribute keeps three steps, setup help and a short path on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/contribute");
  await expect(page.locator("main h2")).toHaveText(["Contribute automatically", "Check a link by hand", "What you share", "Setup help"]);
  await expect(page.locator("main ol.steps > li")).toHaveCount(3);
  await expect(page.locator("main ol.steps > li").first().getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login?returnTo=%2Fcontribute");
  await expect(page.locator("main ol.steps pre:visible")).toHaveCount(3);
  await expect(page.getByRole("radio", { name: "ChatGPT" })).toBeChecked();
  // The 140-word budget applies to visible prose, excluding headings and commands.
  let prose = await page.locator("main").innerText();
  for (const text of await page.locator("main :is(h1,h2,pre,button):visible").allInnerTexts()) {
    prose = prose.replace(text, " ");
  }
  expect(prose.split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length).toBeLessThanOrEqual(140);
  await page.getByText("Connection problems?").click();
  await expect(page.getByText("wikilean-agent start --paste", { exact: true })).toBeVisible();
  await page.getByText("Limits and progress").click();
  await expect(page.getByText("wikilean-agent status", { exact: true })).toBeVisible();
  for (const href of ["/articles", "/login", "/agents", "https://github.com/Deicyde/WikiLean/blob/main/worker/install.sh",
    "https://github.com/Deicyde/WikiLean/blob/main/worker/AGENT.md",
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

// A command's Copy button must copy it whole, even when the display wraps.
test("Contribute's one line wraps at every width and copies whole with its Copy button", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const line = "curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh";
  const block = page.locator("main pre").first();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    await page.goto("/contribute");
    await expect(page.locator("main .cmd .copy:visible")).toHaveCount(3);
    await expect(page.locator("main .cmd pre:visible")).toHaveText([line, "wikilean-agent work --dry-run", "wikilean-agent work --loop --agent codex"]);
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

test("each model shows its own setup and copies only the selected live command", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/contribute");
  for (const [label, setup, args] of [
    ["ChatGPT", "codex login", "codex"],
    ["Claude", "claude auth login", "claude"],
    ["Ollama", "ollama list", "ollama --model NAME"],
    ["Other", "JSON instructions", "command --command /path/to/adapter"],
  ]) {
    await page.locator("fieldset label").filter({ hasText: label }).click();
    await expect(page.getByRole("radio", { name: label })).toBeChecked();
    await expect(page.locator(".provider:visible")).toHaveCount(1);
    await expect(page.locator(".provider:visible")).toContainText(setup);
    const command = "wikilean-agent work --loop --agent " + args;
    await page.getByRole("button", { name: "Copy: " + command, exact: true }).click();
    await expect.poll(() => page.evaluate(() => (globalThis as unknown as { navigator: { clipboard: { readText(): Promise<string> } } }).navigator.clipboard.readText())).toBe(command);
    expect(await page.locator("html").evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
    expect(await page.locator(".provider:visible pre").evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
  }
});

test("provider choice and commands still work without JavaScript", async ({ browser, baseURL }) => {
  const page = await browser.newPage({ javaScriptEnabled: false, baseURL });
  try {
    await page.goto("/contribute");
    await page.locator('label[for="use-claude"]').click();
    await expect(page.locator("fieldset pre:visible")).toHaveText("wikilean-agent work --loop --agent claude");
    await expect(page.locator("main button.copy")).toHaveCount(0);
  } finally {
    await page.close();
  }
});
