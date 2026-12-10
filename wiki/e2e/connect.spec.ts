import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, test } from "@playwright/test";

// `wikilean start` (worker/wikilean/start.py) listens on 127.0.0.1, opens /agents/connect with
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
      await expect(page.getByRole("heading", { level: 1 })).toHaveText("Connect the wikilean command");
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

test("a bad port or state is refused before sign-in", async ({ page }) => {
  for (const query of ["port=127.0.0.1:5000&state=" + "s".repeat(32), "port=80&state=" + "s".repeat(32), "port=5000&state=%3Cscript%3E"]) {
    const res = await page.goto(`/agents/connect?${query}`);
    expect(res!.status(), query).toBe(400);
  }
});
