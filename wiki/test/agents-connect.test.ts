// /agents/connect (src/agents.ts): the page both CLIs open through worker/wikilean/start.py to
// receive a token over the loopback. It takes exactly a port and a state, sends a signed-out
// person through sign-in and back, mints through POST /api/agents after the same agreement and
// Turnstile step as /agents, and posts the token to http://127.0.0.1:<port>/callback, which only
// its own policy allows.

import { describe, it, expect, vi } from "vitest";
import { setup, get, post, blockNetwork } from "./helpers/harness.js";
import { CC0_AGREEMENT_VERSION } from "../src/articles-overlay.js";
import { AGENT_CAP, AGENT_MINT_CAP, connectQuery } from "../src/agents.js";

blockNetwork();

const STATE = "Abc-_123".repeat(5) + "xyz"; // 43 characters, as secrets.token_urlsafe(32) makes
const PAGE = `/agents/connect?port=51234&state=${STATE}`;

function agree(h: ReturnType<typeof setup>, user = "u-human"): void {
  h.db.prepare("INSERT OR REPLACE INTO user_agreements (user_id, cc0_version, accepted_at, verified_at) VALUES (?,?,?,NULL)")
    .run(user, CC0_AGREEMENT_VERSION, Date.now());
}

function directives(csp: string | null): Map<string, string[]> {
  return new Map((csp ?? "").split(",")[0].split(";").map((d) => d.trim().split(/\s+/)).filter((d) => d[0])
    .map(([name, ...values]) => [name, values]));
}

describe("the query", () => {
  it("takes one plain port from 1024 to 65535 and one state of 16 to 128 URL-safe characters", () => {
    expect(connectQuery(new URLSearchParams(`port=51234&state=${STATE}`))).toEqual({ port: 51234, state: STATE });
    expect(connectQuery(new URLSearchParams(`state=${STATE}&port=1024`))).toEqual({ port: 1024, state: STATE });
    expect(connectQuery(new URLSearchParams(`port=65535&state=${"a".repeat(128)}`))).toEqual({ port: 65535, state: "a".repeat(128) });
  });

  const refused: Array<[string, string]> = [
    ["no port", `state=${STATE}`],
    ["no state", "port=51234"],
    ["a host for a port", `port=127.0.0.1:51234&state=${STATE}`],
    ["a name for a port", `port=evil.example&state=${STATE}`],
    ["a non-numeric port", `port=abc&state=${STATE}`],
    ["a port below 1024", `port=80&state=${STATE}`],
    ["port 1023", `port=1023&state=${STATE}`],
    ["a port above 65535", `port=65536&state=${STATE}`],
    ["a padded port", `port=051234&state=${STATE}`],
    ["a leading zero on a four-digit port", `port=01024&state=${STATE}`],
    ["a signed port", `port=%2B51234&state=${STATE}`],
    ["a fractional port", `port=5123.4&state=${STATE}`],
    ["two ports", `port=51234&port=51235&state=${STATE}`],
    ["a host parameter", `port=51234&state=${STATE}&host=evil.example`],
    ["a callback parameter", `port=51234&state=${STATE}&callback=https://evil.example/`],
    ["a state too long", `port=51234&state=${"a".repeat(129)}`],
    ["a state too short", `port=51234&state=${"a".repeat(15)}`],
    ["a space in the state", `port=51234&state=${encodeURIComponent(STATE.slice(1) + " ")}`],
    ["markup in the state", `port=51234&state=${encodeURIComponent("<script>alert(1)</script>")}`],
    ["a quote in the state", `port=51234&state=${encodeURIComponent(STATE + '"')}`],
    ["a percent in the state", `port=51234&state=${encodeURIComponent(STATE + "%")}`],
  ];
  for (const [what, query] of refused) {
    it(`refuses ${what}`, async () => {
      expect(connectQuery(new URLSearchParams(query))).toBeNull();
      const h = setup();
      // Refused before sign-in is asked for, so a bad link never round-trips through /login,
      // and the same for someone signed in.
      for (const opts of [{}, { user: "u-human" }]) {
        const res = await get(h.env, `/agents/connect?${query}`, opts);
        expect(res.status, `${what} ${JSON.stringify(opts)}`).toBe(400);
        expect(res.headers.get("Location")).toBeNull();
        const message = await res.text();
        expect(message).toContain("wikilean-agent start");
        expect(message).toContain("wikilean start");
      }
    });
  }
});

describe("signing in", () => {
  it("sends a signed-out person through sign-in and back to the same port and state", async () => {
    const h = setup();
    const res = await get(h.env, PAGE);
    expect(res.status).toBe(302);
    const location = res.headers.get("Location")!;
    expect(location).toBe(`/login?returnTo=${encodeURIComponent(PAGE)}`);
    // The login route keeps it (dev mode hands it on to the dev sign-in, which returns there).
    const login = await get(h.env, location);
    const onward = new URL(login.headers.get("Location")!, "http://x");
    expect(onward.searchParams.get("returnTo")).toBe(PAGE);
  });

  it("refuses the pipeline bearer and agents: minting is a person's act", async () => {
    const h = setup();
    const minted = await post(h.env, "/api/agents", { name: "A" }, { user: "u-human" });
    const { token } = (await minted.json()) as { token: string };
    expect((await get(h.env, PAGE, { bearer: token })).status).toBe(403);
    expect((await get(h.env, PAGE, { bearer: "test-pipeline-token" })).status).toBe(403);
  });
});

describe("the page", () => {
  it("warns people to connect only from their own installer or terminal", async () => {
    const h = setup();
    const html = await (await get(h.env, PAGE, { user: "u-human" })).text();
    const warning = html.slice(html.indexOf("Only press Connect"), html.indexOf('<button id="connect"'));
    expect(warning).toContain("WikiLean installer");
    expect(warning).toContain("<code>wikilean-agent start</code>");
    expect(warning).toContain("<code>wikilean start</code>");
    expect(warning).toContain("on this computer and your terminal is waiting");
    expect(warning).toContain("If someone sent you this link, close this tab.");
  });

  it("posts to the one loopback port, with the state, and holds no token", async () => {
    const h = setup();
    agree(h);
    const res = await get(h.env, PAGE, { user: "u-human" });
    expect(res.status).toBe(200);
    expect(res.headers.get("Cache-Control")).toBe("no-store");
    const html = await res.text();
    expect(html).toContain('<meta name="robots" content="noindex">');
    expect(html).toContain('<form id="handoff" method="post" action="http://127.0.0.1:51234/callback" hidden>');
    expect(html).toContain(`<input type="hidden" name="state" value="${STATE}">`);
    expect(html).toContain('<input type="hidden" name="token" id="handoff-token" value="" autocomplete="off">');
    expect(html).toMatch(/<button id="connect" class="wl-btn" type="button">Connect<\/button>/);
    expect(html).not.toMatch(/wla_[A-Za-z0-9_-]{10}/);
    // It mints through the route /agents uses, and fetches nothing else.
    const fetched = [...html.matchAll(/post\("([^"]+)"/g)].map((m) => m[1]).sort();
    expect(fetched).toEqual(["/api/agents", "/api/agents/agreement"]);
    expect(html).toContain('post("/api/agents", { name: "wikilean on " + new Date().toISOString().slice(0, 10) })');
    expect(html).toContain("form.submit()");
    expect(html).toContain('window.addEventListener("pagehide", function(){ field.value = ""; });');
  });

  it("has its own words for a hand-off nobody took and for the token cap", async () => {
    const h = setup();
    agree(h);
    const html = await (await get(h.env, PAGE, { user: "u-human" })).text();
    const retry = html.slice(html.indexOf('<p id="no-answer"'), html.indexOf('<p id="at-cap"'));
    expect(retry).toContain('role="alert" hidden>WikiLean did not answer.');
    expect(retry).toContain("press Connect again to resend the same token");
    expect(retry).toContain('revoke the unused token on <a href="/agents">your agents</a>');
    expect(retry).toContain("<code>wikilean-agent start</code>");
    expect(retry).toContain("<code>wikilean start</code>");
    expect(html).toContain(`<p id="at-cap" class="wl-alert" role="alert" hidden>You have reached the token limit: at most ${AGENT_CAP} live tokens, and ${AGENT_MINT_CAP} ever, per person.`);
    // Minted once per page load; a retry sends the same token (wiki/e2e/connect.spec.ts presses it).
    expect(html).toContain("if (minted) { button.disabled = true; deliver(); return; }");
  });

  it("widens form-action by that one loopback port, on that page only", async () => {
    const h = setup();
    agree(h);
    const page = await get(h.env, PAGE, { user: "u-human" });
    const own = directives(page.headers.get("Content-Security-Policy"));
    expect(own.get("form-action")).toEqual(["'self'", "http://127.0.0.1:51234"]);
    expect(own.get("default-src")).toEqual(["'none'"]);
    expect(own.get("frame-ancestors")).toEqual(["'none'"]);
    expect(page.headers.get("Content-Security-Policy")).toContain("frame-ancestors 'none'");
    for (const path of ["/agents", "/agents/connect/done", "/contribute", "/", "/about"]) {
      const other = await get(h.env, path, { user: "u-human" });
      const header = `${other.headers.get("Content-Security-Policy")} ${other.headers.get("Content-Security-Policy-Report-Only")}`;
      expect(header, path).not.toContain("127.0.0.1");
    }
    expect(directives((await get(h.env, "/agents", { user: "u-human" })).headers.get("Content-Security-Policy")).get("form-action"))
      .toEqual(["'self'"]);
  });

  it("asks for the same agreement, with the same Turnstile, as /agents when it is not on file", async () => {
    const h = setup({ turnstileSecret: "fixture-secret", turnstileSiteKey: "fixture-site-key" });
    const connect = await get(h.env, PAGE, { user: "u-human" });
    const agents = await get(h.env, "/agents", { user: "u-human" });
    const [a, b] = [await connect.text(), await agents.text()];
    const terms = (html: string) => html.slice(html.indexOf("<label><input type=\"checkbox\" id=\"cc0-agreement\">"), html.indexOf("</script>", html.indexOf("cf-turnstile")));
    expect(terms(a)).toContain('data-sitekey="fixture-site-key"');
    expect(terms(a)).toBe(terms(b));
    expect(connect.headers.get("Content-Security-Policy")).toContain("https://challenges.cloudflare.com");
    // Once it is on file, neither asks.
    agree(h);
    expect(await (await get(h.env, PAGE, { user: "u-human" })).text()).not.toContain('id="cc0-agreement"');
  });

  it("adds no route of its own that mints: the POST is /api/agents, with its origin check and caps", async () => {
    const h = setup();
    expect((await post(h.env, PAGE, { port: 51234 }, { user: "u-human" })).status).toBe(404);
    expect((await post(h.env, "/api/agents", { name: "wikilean on 2026-12-10" }, { user: "u-human", origin: "https://evil.example" })).status).toBe(403);
    expect((await post(h.env, "/api/agents", { name: "wikilean on 2026-12-10" })).status).toBe(401);
    for (let i = 0; i < AGENT_CAP; i++) {
      expect((await post(h.env, "/api/agents", { name: "wikilean on 2026-12-10" }, { user: "u-human" })).status).toBe(201);
    }
    expect((await post(h.env, "/api/agents", { name: "wikilean on 2026-12-10" }, { user: "u-human" })).status).toBe(422);
  });

  it("puts the token in no URL and no log", async () => {
    const h = setup();
    agree(h);
    const logged: string[] = [];
    const spies = (["log", "info", "warn", "error"] as const).map((level) =>
      vi.spyOn(console, level).mockImplementation((...args: unknown[]) => { logged.push(args.map(String).join(" ")); }));
    try {
      const page = await get(h.env, PAGE, { user: "u-human" });
      const minted = await post(h.env, "/api/agents", { name: "wikilean on 2026-12-10" }, { user: "u-human" });
      const { token } = (await minted.json()) as { token: string };
      expect(minted.headers.get("Cache-Control")).toBe("no-store");
      expect(logged.join("\n")).not.toContain(token);
      expect(logged.join("\n")).not.toContain(token.slice(4));
      expect(page.headers.get("Location")).toBeNull();
      const done = await get(h.env, "/agents/connect/done");
      expect(done.status).toBe(200);
      expect(await done.text()).not.toContain("wla_");
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });

  it("says Connected on the page the CLI sends the browser back to", async () => {
    const h = setup();
    const done = await get(h.env, "/agents/connect/done");
    expect(done.headers.get("Cache-Control")).toBe("no-store");
    const html = await done.text();
    expect(html).toContain("<h1>Connected.</h1>");
    expect(html).toContain("go back to your terminal. Follow the prompts there to finish setup.");
    expect(html).toContain('<meta name="robots" content="noindex">');
  });
});

describe("/agents", () => {
  it("explains automatic connection and the manual token fallback for both CLIs", async () => {
    const h = setup();
    const html = await (await get(h.env, "/agents", { user: "u-human" })).text();
    const hint = html.slice(html.indexOf('id="cli-hint"'), html.indexOf('<section aria-label="Contribution agreement">'));
    expect(hint).toContain('href="/contribute"');
    for (const command of ["wikilean-agent start", "wikilean start"]) {
      expect(hint).toContain(`<code>${command}</code>`);
      expect(html).toContain(`<code>${command} --paste</code>`);
    }
    expect(hint).toContain("Press <b>Connect</b>");
    expect(html).toContain("paste just the token at the hidden prompt in your terminal");
    expect(html).toContain("Never paste it into a chat or model prompt.");
    expect(html).toContain("Authorization: Bearer &lt;token&gt;");
  });
});
