import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, test } from "@playwright/test";

// The shared setup code (worker/wikilean/start.py) listens on 127.0.0.1, opens /agents/connect with
// its port and state, and waits for the page to POST the new token back. This stands in for
// the CLI's listener: it answers as start.py does, 303 to the site's /agents/connect/done.

test.beforeEach(async ({ page }) => {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") {
      throw new Error(`browser test attempted an external request: ${url.href}`);
    }
    await route.continue();
  });
});

interface Delivery { method: string; path: string; type: string; fields: URLSearchParams }

function listen(site: string): Promise<{ server: Server; port: number; received: Delivery[] }> {
  const received: Delivery[] = [];
  const server = createServer((req: IncomingMessage, res) => {
    let body = "";
    req.on("data", (chunk) => { body += chunk; });
    req.on("end", () => {
      received.push({ method: req.method ?? "", path: req.url ?? "", type: req.headers["content-type"] ?? "", fields: new URLSearchParams(body) });
      res.writeHead(303, { Location: `${site}/agents/connect/done`, "Content-Length": "0" });
      res.end();
    });
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () =>
    resolve({ server, port: (server.address() as AddressInfo).port, received })));
}

for (const width of [1440, 390]) {
  test(`Connect hands a working token to the loopback, with the CLI's state, at ${width}`, async ({ page, baseURL, request }) => {
    await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
    const { server, port, received } = await listen(baseURL!);
    const state = `e2e-${width}-` + "s".repeat(30);
    const urls: string[] = [];
    page.on("request", (r) => urls.push(r.url()));
    try {
      // Signed out: through sign-in (the harness's dev sign-in) and back to the same port and state.
      await page.goto(`/agents/connect?port=${port}&state=${state}`);
      await expect(page).toHaveURL(`${baseURL}/agents/connect?port=${port}&state=${state}`);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Connect this computer to WikiLean");
      const warning = page.getByText("Only press Connect", { exact: false });
      await expect(warning).toContainText("wikilean-agent start");
      await expect(warning).toContainText("wikilean start");
      expect(await page.locator("html").evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
      const terms = page.locator("#cc0-agreement");
      if (await terms.count()) {
        await page.getByRole("button", { name: "Connect" }).click();
        await expect(page.locator("#status")).toHaveText("Read and check the agreement first.");
        await terms.check();
      }
      await page.getByRole("button", { name: "Connect" }).click();
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Connected.");
      await expect(page.getByText("You can close this tab and go back to your terminal.")).toBeVisible();
      expect(page.url()).toBe(`${baseURL}/agents/connect/done`);

      expect(received).toHaveLength(1);
      const [delivery] = received;
      expect([delivery.method, delivery.path, delivery.type]).toEqual(["POST", "/callback", "application/x-www-form-urlencoded"]);
      expect(delivery.fields.get("state")).toBe(state);
      const token = delivery.fields.get("token") ?? "";
      expect(token).toMatch(/^wla_[A-Za-z0-9_-]{43}$/);
      // In no URL the browser asked for.
      for (const url of urls) expect(url).not.toContain(token.slice(4));

      // The token works against the API, as an agent of the signed-in person.
      const me = await (await request.get("/api/auth/me", { headers: { Authorization: `Bearer ${token}` } })).json();
      expect(me.user).toMatchObject({ role: "agent" });
      expect(me.user.name).toMatch(/^wikilean on \d{4}-\d{2}-\d{2} \(agent\)$/);

      // Leave the agent cap as it was: revoke it from the person's own session.
      const revoked = await page.evaluate(async (id) => (await fetch(`/api/agents/${id}/revoke`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).status, me.user.id);
      expect(revoked).toBe(200);
    } finally {
      server.close();
    }
  });
}

// When nothing on the loopback answers, the page says so after a few seconds, and pressing
// Connect again sends the token it already has rather than minting another. The mint and the
// loopback are stood in for here, so no real token is made and the person's caps are untouched.
test("a hand-off nobody takes is said after 5 s, and a retry reuses the one token", async ({ page }) => {
  const port = 61999;
  const state = "e2e-retry-" + "r".repeat(30);
  const mints: string[] = [];
  const held: string[] = [];
  await page.route("**/api/agents", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    mints.push(route.request().postData() ?? "");
    await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ ok: true, token: "wla_" + "R".repeat(43) }) });
  });
  await page.route(`http://127.0.0.1:${port}/**`, async (route) => {
    // 204 No Content: the browser stays on the page, as when nothing takes the hand-off.
    held.push(new URLSearchParams(route.request().postData() ?? "").get("token") ?? "");
    await route.fulfill({ status: 204 });
  });
  await page.goto(`/agents/connect?port=${port}&state=${state}`);
  const terms = page.locator("#cc0-agreement");
  if (await terms.count()) await terms.check();
  const connect = page.getByRole("button", { name: "Connect" });
  await connect.click();
  await expect.poll(() => held.length).toBe(1);
  const noAnswer = page.getByText("WikiLean did not answer. If your terminal is still waiting");
  await expect(noAnswer).toBeHidden();
  await expect(noAnswer).toBeVisible({ timeout: 8000 });
  await expect(page.locator("#no-answer a")).toHaveAttribute("href", "/agents");
  await expect(connect).toBeEnabled();

  await connect.click();
  await expect.poll(() => held.length).toBe(2);
  expect(mints).toHaveLength(1);
  expect(held).toEqual(["wla_" + "R".repeat(43), "wla_" + "R".repeat(43)]);
});

test("the token cap is said in this page's own words", async ({ page }) => {
  await page.route("**/api/agents", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    await route.fulfill({ status: 422, contentType: "application/json",
      body: JSON.stringify({ ok: false, error: "agent cap reached (at most 5 live agents and 25 ever per person; revoke one first)" }) });
  });
  await page.goto(`/agents/connect?port=61998&state=e2e-cap-${"c".repeat(30)}`);
  const terms = page.locator("#cc0-agreement");
  if (await terms.count()) await terms.check();
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText("You have reached the token limit: at most 5 live tokens, and 25 ever, per person.")).toBeVisible();
  await expect(page.getByText("agent cap reached")).toHaveCount(0);
  await expect(page.locator("#at-cap a")).toHaveAttribute("href", "/agents");
  await expect(page.getByRole("button", { name: "Connect" })).toBeEnabled();
});

test("a bad port or state is refused before sign-in", async ({ page }) => {
  for (const query of ["port=127.0.0.1:5000&state=" + "s".repeat(32), "port=80&state=" + "s".repeat(32), "port=5000&state=%3Cscript%3E"]) {
    const res = await page.goto(`/agents/connect?${query}`);
    expect(res!.status(), query).toBe(400);
  }
});
