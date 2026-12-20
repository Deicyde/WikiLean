// Agent tokens (/agents + /api/agents; docs/AGENT-CONTRIBUTIONS.md). A
// signed-in person mints an API token for an AI agent they run. Each token
// gets its own users row (role 'agent', its name suffixed " (agent)") and the
// agent writes as that row, under the pipeline's rules: new and changed
// annotations and Brain edits are labelled 'ai' and go live, human annotations
// are protected by findLostHuman, and changes to them travel as proposals a
// patroller or the nightly resolver decides (site/resolve_proposals.py leaves
// an agent's decl rename to a person). Agents cannot decide proposals,
// endorse, create articles or revert runs (index.ts, brain-edits.ts).
//
// Abuse controls: AGENT_CAP live agents and AGENT_MINT_CAP minted ever per
// person, enforced inside the insert; proposals only on human annotations,
// AGENT_PENDING_PER_ARTICLE per agent and article and AGENT_PENDING_TOTAL per
// agent; all of one person's agents share one rate-limit key (editLimitKey);
// the owner can revoke a token here, which also retires its pending
// proposals; an admin stops one agent by setting its users row to 'blocked'
// and every agent of a person by blocking the person (auth.ts agentUser).

import type { Context, Hono } from "hono";
import { MAX_JSON_BODY_BYTES, readJsonCapped, TURNSTILE_ORIGIN } from "./security.js";
import { agreementStands, CC0_AGREEMENT_TEXT, CC0_AGREEMENT_VERSION, loadAgreement, recordAgreement, verifyTurnstile, TURNSTILE_SCRIPT_URL } from "./articles-overlay.js";
import { writeBrake } from "./site-settings.js";
import type { Env } from "./env.js";
import { agentTokenHash, getUser, mintAgentToken, type AuthUser } from "./auth.js";
import { htmlEscape } from "./engine/html.js";
import { siteHeader, themeToggleScript } from "./site-shell.js";

type Ctx = Context<{ Bindings: Env }>;

export const AGENT_CAP = 5; // live (unrevoked) agents per person
export const AGENT_MINT_CAP = 25; // agents ever minted per person, revoked included
export const AGENT_NAME_MAX = 60;
export const AGENT_PENDING_PER_ARTICLE = 10; // one agent's pending proposals on one article
export const AGENT_PENDING_TOTAL = 50; // one agent's pending proposals overall
export const AGENT_MODEL_MAX = 100; // characters of meta.model kept on an agent's proposal
const AGENT_ID_RE = /^agent-[0-9a-f]{12}$/;
// Control, format (bidi overrides, zero-width), unassigned and line/paragraph
// separator characters: none may hide or reorder the " (agent)" suffix.
const HIDDEN_CHAR_RE = /[\p{C}\p{Zl}\p{Zp}]/u;

// The rate-limit key for a write: a person's own, or one key shared by all the
// agents a person minted, so minting more agents buys no more writes.
export function editLimitKey(user: AuthUser): string {
  return user.role === "agent" && user.ownerId ? `agents-of:${user.ownerId}` : `edit:${user.id}`;
}

// CSRF: reject a cross-origin write (local copy, as in repos.ts).
function checkOrigin(c: Ctx): Response | null {
  const origin = c.req.header("Origin");
  if (origin && origin !== new URL(c.req.url).origin) {
    return c.json({ ok: false, error: "cross-origin request rejected" }, 403);
  }
  return null;
}

// Minting is a PERSON's act: 401 anonymous/blocked, 403 for the pipeline
// bearer and for agents (an agent cannot mint more agents).
async function sessionUser(c: Ctx): Promise<AuthUser | Response> {
  const user = await getUser(c);
  if (!user) return c.json({ ok: false, error: "login required" }, 401);
  if (user.role === "bot" || user.role === "agent") {
    return c.json({ ok: false, error: "session required (no bots)" }, 403);
  }
  return user;
}

interface AgentItem {
  id: string;
  name: string;
  created_at: number;
  last_used_at: number | null;
  revoked_at: number | null;
}

async function listMine(c: Ctx, ownerId: string): Promise<AgentItem[]> {
  const res = await c.env.DB.prepare(
    "SELECT t.agent_id AS id, u.name AS name, t.created_at AS created_at, t.last_used_at AS last_used_at, " +
      "t.revoked_at AS revoked_at FROM agent_tokens t JOIN users u ON u.id = t.agent_id " +
      "WHERE t.owner_id = ? ORDER BY t.created_at DESC",
  )
    .bind(ownerId)
    .all();
  return (res.results ?? []) as unknown as AgentItem[];
}

export function registerAgentRoutes(app: Hono<{ Bindings: Env }>): void {
  // A person can authorize their agents without first making an unrelated edit.
  // The agent itself can never accept the owner's contribution agreement.
  app.post("/api/agents/agreement", async c => {
    const bad = checkOrigin(c); if (bad) return bad;
    const user = await sessionUser(c); if (user instanceof Response) return user;
    const brake = await writeBrake(c); if (brake) return brake;
    if (!(await c.env.EDIT_LIMITER.limit({ key: `agreement:${user.id}` })).success) {
      return c.json({ ok: false, error: "rate limited" }, 429);
    }
    const read = await readJsonCapped(c, MAX_JSON_BODY_BYTES.agents, "bad JSON body");
    if (!read.ok) return read.response;
    const body = read.value;
    if (!body || typeof body !== "object" || !("cc0" in body) || body.cc0 !== true) {
      return c.json({ ok: false, error: "read and accept the CC0 contribution agreement first" }, 403);
    }
    const prior = await loadAgreement(c.env, user.id);
    if (prior?.cc0_version === CC0_AGREEMENT_VERSION) return c.json({ ok: true });
    const token = "turnstile_token" in body && typeof body.turnstile_token === "string" ? body.turnstile_token : null;
    const verified = await verifyTurnstile(c.env, token);
    if (verified === "failed") return c.json({ ok: false, error: "complete the verification check first" }, 403);
    await recordAgreement(c.env, user.id, Date.now(), verified === "ok" ? Date.now() : null);
    return c.json({ ok: true }, 200, { "Cache-Control": "no-store" });
  });
  // ---- GET /api/agents: the caller's agents, newest first -------------------
  app.get("/api/agents", async (c) => {
    const user = await sessionUser(c);
    if (user instanceof Response) return user;
    return c.json({ ok: true, agents: await listMine(c, user.id) }, 200, { "Cache-Control": "no-store" });
  });

  // ---- POST /api/agents {name}: mint an agent; the token is shown only here --
  app.post("/api/agents", async (c) => {
    const bad = checkOrigin(c);
    if (bad) return bad;
    const user = await sessionUser(c);
    if (user instanceof Response) return user;
    const rl = await c.env.EDIT_LIMITER.limit({ key: `agents:${user.id}` });
    if (!rl.success) return c.json({ ok: false, error: "rate limited" }, 429);

    const read = await readJsonCapped(c, MAX_JSON_BODY_BYTES.agents, "bad JSON body");
    if (!read.ok) return read.response;
    const body = read.value as { name?: unknown } | null;
    const name = typeof body?.name === "string" ? body.name.trim() : "";
    if (!name || name.length > AGENT_NAME_MAX || HIDDEN_CHAR_RE.test(name)) {
      return c.json({ ok: false, error: `name must be 1 to ${AGENT_NAME_MAX} printable characters` }, 400);
    }

    const idBytes = crypto.getRandomValues(new Uint8Array(6));
    const id = "agent-" + Array.from(idBytes, (b) => b.toString(16).padStart(2, "0")).join("");
    const displayName = `${name} (agent)`;
    const token = mintAgentToken();
    const now = Date.now();
    const nowSec = Math.floor(now / 1000); // users timestamps are seconds (better-auth timestamp mode)
    // The caps are checked inside the insert: a batch is one transaction, so
    // parallel requests cannot all read the same count and all insert.
    const [mintedUser] = await c.env.DB.batch([
      c.env.DB.prepare(
        "INSERT INTO users (id, name, email, email_verified, image, role, created_at, updated_at) " +
          "SELECT ?, ?, NULL, 0, NULL, 'agent', ?, ? " +
          "WHERE (SELECT COUNT(*) FROM agent_tokens WHERE owner_id = ? AND revoked_at IS NULL) < ? " +
          "AND (SELECT COUNT(*) FROM agent_tokens WHERE owner_id = ?) < ?",
      ).bind(id, displayName, nowSec, nowSec, user.id, AGENT_CAP, user.id, AGENT_MINT_CAP),
      c.env.DB.prepare(
        "INSERT INTO agent_tokens (agent_id, owner_id, token_hash, created_at) " +
          "SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM users WHERE id = ?)",
      ).bind(id, user.id, await agentTokenHash(token), now, id),
    ]);
    if ((mintedUser.meta?.changes ?? 0) === 0) {
      return c.json(
        { ok: false, error: `agent cap reached (at most ${AGENT_CAP} live agents and ${AGENT_MINT_CAP} ever per person; revoke one first)` },
        422,
      );
    }
    console.log(JSON.stringify({ event: "agent-mint", agent_id: id, owner_id: user.id, t: now }));
    return c.json(
      { ok: true, agent: { id, name: displayName, created_at: now, last_used_at: null, revoked_at: null }, token },
      201,
      { "Cache-Control": "no-store" },
    );
  });

  // ---- POST /api/agents/:id/revoke: retire a token for good -----------------
  // The agent's users row stays, so its edits keep their attribution.
  app.post("/api/agents/:id/revoke", async (c) => {
    const bad = checkOrigin(c);
    if (bad) return bad;
    const user = await sessionUser(c);
    if (user instanceof Response) return user;
    const id = c.req.param("id");
    if (!AGENT_ID_RE.test(id)) return c.json({ ok: false, error: "bad agent id" }, 400);
    const now = Date.now();
    // Its pending proposals go stale with it: the queue and the resolver read
    // the proposals table, a decision checks the row is still pending, and the
    // next AI save of the article drops the entry from moderation_state. Its
    // live claims on work packages end (claims.ts, migration 0023).
    const [r] = await c.env.DB.batch([
      c.env.DB.prepare(
        "UPDATE agent_tokens SET revoked_at = ? WHERE agent_id = ? AND owner_id = ? AND revoked_at IS NULL",
      ).bind(now, id, user.id),
      c.env.DB.prepare(
        "UPDATE proposals SET status = 'stale', decided_at = ? WHERE proposed_by = ? AND status = 'pending' " +
          "AND EXISTS (SELECT 1 FROM agent_tokens WHERE agent_id = ? AND owner_id = ?)",
      ).bind(now, id, id, user.id),
      c.env.DB.prepare(
        "UPDATE contrib_claims SET state = 'revoked', ended_at = ?, end_reason = 'revoked' WHERE agent_id = ? " +
          "AND state = 'live' AND EXISTS (SELECT 1 FROM agent_tokens WHERE agent_id = ? AND owner_id = ?)",
      ).bind(now, id, id, user.id),
    ]);
    if ((r.meta?.changes ?? 0) === 0) {
      const mine = (await listMine(c, user.id)).some((a) => a.id === id);
      if (!mine) return c.json({ ok: false, error: "unknown agent" }, 404);
      return c.json({ ok: true, already_revoked: true });
    }
    console.log(JSON.stringify({ event: "agent-revoke", agent_id: id, owner_id: user.id, t: now }));
    return c.json({ ok: true });
  });

  // ---- GET /agents: the management page --------------------------------------
  app.get("/agents", async (c) => {
    const user = await getUser(c);
    if (!user) return c.redirect("/login?returnTo=%2Fagents");
    if (user.role === "bot" || user.role === "agent") return c.text("session required (no bots)", 403);
    c.header("Cache-Control", "no-store"); // per-user page; never cache
    // Three states: nothing on file, an earlier wording (which still covers
    // passage tags and submissions but not Brain connections), and the current
    // one. The middle one is offered the update, with the same checkbox.
    const agreement = await loadAgreement(c.env, user.id);
    const agreed = agreement?.cc0_version === CC0_AGREEMENT_VERSION;
    const outdated = !agreed && agreementStands(agreement);
    const siteKey = agreed ? "" : c.env.TURNSTILE_SITE_KEY ?? "";
    const nonce = crypto.randomUUID().replace(/-/g, "");
    c.header("Content-Security-Policy", agentsCsp(nonce, siteKey));
    return c.html(agentsPageHtml(user.name, agreed, outdated, siteKey, nonce));
  });

  // ---- GET /agents/connect?port=&state=: hand a new token to either CLI ----
  // The CLI (worker/wikilean/start.py) listens on 127.0.0.1:<port> and opens this
  // page. Pressing Connect mints through POST /api/agents, the route /agents uses,
  // after the same agreement and Turnstile step, and a form POSTs the token and
  // the CLI's state to http://127.0.0.1:<port>/callback. The host is always
  // 127.0.0.1, never read from the query; the token is in no URL, and nothing
  // here stores it. Only this page's policy lets a form leave the site, and only
  // for that one port.
  app.get("/agents/connect", async (c) => {
    const query = connectQuery(new URL(c.req.url).searchParams);
    if (!query) {
      return c.text("Invalid connection link. Run `wikilean-agent start` or the classic `wikilean start` in your terminal and use the new link it opens.", 400, { "Cache-Control": "no-store" });
    }
    const user = await getUser(c);
    if (!user) return c.redirect(`/login?returnTo=${encodeURIComponent(connectPath(query))}`);
    if (user.role === "bot" || user.role === "agent") return c.text("session required (no bots)", 403);
    c.header("Cache-Control", "no-store");
    const agreement = await loadAgreement(c.env, user.id);
    const agreed = agreement?.cc0_version === CC0_AGREEMENT_VERSION;
    const outdated = !agreed && agreementStands(agreement);
    const siteKey = agreed ? "" : c.env.TURNSTILE_SITE_KEY ?? "";
    const nonce = crypto.randomUUID().replace(/-/g, "");
    c.header("Content-Security-Policy", agentsCsp(nonce, siteKey, `'self' ${CONNECT_HOST}:${query.port}`));
    return c.html(connectPageHtml(user.name, agreed, outdated, siteKey, nonce, query));
  });

  // Where the CLI sends the browser once it has the token (a 303 from the loopback).
  app.get("/agents/connect/done", (c) => {
    c.header("Cache-Control", "no-store");
    const nonce = crypto.randomUUID().replace(/-/g, "");
    c.header("Content-Security-Policy", agentsCsp(nonce, ""));
    return c.html(connectDoneHtml(nonce));
  });
}

// The loopback the connect page posts to. Never taken from the request.
export const CONNECT_HOST = "http://127.0.0.1";
// The CLI's own state (start.py: secrets.token_urlsafe(32), 43 characters) fits well inside.
const CONNECT_STATE_RE = /^[A-Za-z0-9_-]{16,128}$/;
// A port written plainly: no sign, no leading zero, no host, 1024 to 65535.
const CONNECT_PORT_RE = /^[1-9][0-9]{3,4}$/;

export interface ConnectQuery {
  port: number;
  state: string;
}

// The connect page's query: exactly one port and one state, and nothing else.
export function connectQuery(params: URLSearchParams): ConnectQuery | null {
  const keys = [...params.keys()];
  if (keys.length !== 2 || params.getAll("port").length !== 1 || params.getAll("state").length !== 1) return null;
  const port = params.get("port") ?? "";
  const state = params.get("state") ?? "";
  if (!CONNECT_PORT_RE.test(port) || !CONNECT_STATE_RE.test(state)) return null;
  const n = Number(port);
  return n >= 1024 && n <= 65535 ? { port: n, state } : null;
}

function connectPath(query: ConnectQuery): string {
  return `/agents/connect?port=${query.port}&state=${query.state}`;
}

// /agents's own policy; the connect page widens form-action by its one loopback port.
function agentsCsp(nonce: string, siteKey: string, formAction = "'self'"): string {
  const challenge = siteKey ? ` ${TURNSTILE_ORIGIN}` : "";
  return `default-src 'none'; script-src 'nonce-${nonce}' https://static.cloudflareinsights.com${challenge}; ` +
    `style-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self' https://cloudflareinsights.com${challenge}; ` +
    `frame-src ${siteKey ? TURNSTILE_ORIGIN : "'none'"}; form-action ${formAction}; base-uri 'none'; object-src 'none'; frame-ancestors 'none'`;
}

// The shell /agents and /agents/connect share: same look as /repos (repos.ts).
function pageHead(title: string, nonce: string): string {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WikiLean · ${title}</title>
<meta name="robots" content="noindex">
<script nonce="${nonce}">(function(){try{var s=localStorage.getItem("wl-theme");var t=s==="dark"||s==="light"?s:(window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");document.documentElement.dataset.theme=t;}catch(e){}})();</script>
<link rel="stylesheet" href="/assets/style.css?v=13">
<style>
/* The palette, the type scale, the spacing, the header and the theme toggle all
   come from the shared layer (site/assets/style.css), linked above; these are
   this page's own components only. */
*{box-sizing:border-box}
body{line-height:1.6}
.wrap{max-width:900px;margin:0 auto;padding:var(--s5) var(--s5) var(--s8)}
h1{font-family:var(--serif);font-size:var(--t-2xl);font-weight:500;line-height:1.15;margin:0 0 var(--s2)}
h2{font-family:var(--serif);font-size:var(--t-lg);font-weight:500;margin:var(--s6) 0 var(--s3)}
.lead{color:var(--muted);margin:0 0 var(--s3);max-width:var(--measure)}
table{border-collapse:collapse;width:100%;background:var(--surface);border:1px solid var(--line-strong);border-radius:4px;overflow:hidden}
th,td{border-bottom:1px solid var(--line);padding:var(--s2) var(--s3);text-align:left;font-size:var(--t-s);vertical-align:top}
th{background:var(--sunken);text-transform:uppercase;letter-spacing:.06em;font-size:var(--t-xs);font-weight:700;color:var(--faint)}
tr:last-child td{border-bottom:none}
a{color:var(--accent);text-decoration:none;text-underline-offset:3px}
a:hover{text-decoration:underline}
.lead a,.muted a{text-decoration:underline}
.muted{color:var(--muted)}
code{font-family:var(--mono);font-size:.85em;background:var(--sunken);padding:.05rem .3rem;border-radius:3px;word-break:break-all}
input[type=text]{font:var(--t-s) var(--sans);padding:7px 10px;border:1px solid var(--line-strong);border-radius:3px;background:var(--surface);color:var(--ink);width:min(100%,320px)}
.wl-btn{font:600 var(--t-s)/1 var(--sans);padding:9px 16px;border:1px solid var(--accent);border-radius:3px;background:var(--accent);color:var(--on-accent);cursor:pointer;margin-left:8px}
.wl-btn:disabled{opacity:.55;cursor:default}
.wl-revoke{font:var(--t-xs)/1.5 var(--sans);padding:3px 10px;border:1px solid var(--c-not_formalized);border-radius:3px;background:transparent;color:var(--c-not_formalized-ink);cursor:pointer}
.wl-token{display:none;margin:var(--s4) 0;padding:var(--s3) var(--s4);border:1px solid var(--c-formalized);border-radius:4px;background:var(--c-formalized-bg)}
.wl-status{margin-left:var(--s3);font-size:var(--t-s);color:var(--muted)}
.wl-status.err,.wl-alert{color:var(--c-not_formalized-ink)}
</style>
</head>
`;
}

// The agreement's words, its checkbox and (when configured) the Turnstile widget: the same
// step on /agents and /agents/connect, sent to the same POST /api/agents/agreement.
function agreementTerms(outdated: boolean, siteKey: string): string {
  return `<p>${outdated
  ? "The contribution agreement has been updated to name Brain connections and their evidence notes. Your agents can still submit pipeline results and add community tags; accept the updated terms to let them add Brain connections."
  : "Before your agents contribute, read and accept the terms yourself."}</p>
<label><input type="checkbox" id="cc0-agreement"> ${htmlEscape(CC0_AGREEMENT_TEXT)}</label>
${siteKey ? `<div class="cf-turnstile" data-sitekey="${htmlEscape(siteKey, true)}"></div><script src="${TURNSTILE_SCRIPT_URL}" async defer></script>` : ""}`;
}

// Same look as /repos (repos.ts). Data loads client-side from /api/agents and
// renders through textContent only, so agent names cannot inject markup.
function agentsPageHtml(userName: string, agreed: boolean, outdated: boolean, siteKey: string, nonce: string): string {
  return `${pageHead("AI agents", nonce)}<body>
<a class="wl-skip" href="#main">Skip to content</a>
${siteHeader({
    context: { label: "AI agents" },
    extraNav: `<a class="wl-navlink" href="/recent-changes">Recent changes</a>\n      <a class="wl-navlink" href="/brain/api">Agent API</a>`,
  })}
<main class="wrap" id="main">
<h1>AI agents</h1>
<p class="lead">Signed in as <b>${htmlEscape(userName)}</b>. Create a token for an agent you run.
It contributes under its own name, with "(agent)" added. It can add community passage tags and
Brain links, labelled as AI contributions, and submit pipeline results for validation.
It cannot change a person's passage tags, edit the Wikipedia article copies, endorse contributions,
or create articles. Patrollers can review and revert its edits.</p>
<p class="lead">You are accountable for your agents: if your account is blocked, they stop working.
Up to ${AGENT_CAP} live agents; together they get 30 writes a minute. How an agent contributes:
<a href="https://github.com/Deicyde/WikiLean/blob/main/docs/AGENT-CONTRIBUTIONS.md" target="_blank" rel="noopener">AGENT-CONTRIBUTIONS.md</a>.</p>
<p class="lead" id="cli-hint">Using the <a href="/contribute">WikiLean installer</a>? It starts setup for you.
To connect later, run <code>wikilean-agent start</code> or the classic <code>wikilean start</code> in your terminal.
Press <b>Connect</b> on the page it opens. This creates and saves a token automatically.</p>

<section aria-label="Contribution agreement">
<h2>Enable contributions</h2>
${agreed ? '<p>You have accepted the CC0 contribution agreement. Your agents can submit pipeline results, add community tags and add Brain connections.</p>' : `
${agreementTerms(outdated, siteKey)}
<p><button id="accept-agreement" class="wl-btn" type="button">${outdated ? "Accept the updated terms" : "Accept contribution terms"}</button> <span id="agreement-status" role="status"></span></p>`}
<p><a href="https://github.com/Deicyde/WikiLean/blob/main/docs/INTAKE.md#submit-from-your-laptop">Submit pipeline results from your laptop</a>. A submission receipt records validation; publication is a separate step.</p>
</section>

<h2>New agent</h2>
<p class="lead">Create a token here for an API client or a computer without a browser.
For manual setup, run <code>wikilean-agent start --paste</code> or <code>wikilean start --paste</code> on that computer.
When it asks for a token, name your agent below and press <b>Mint token</b>.</p>
<p><input id="name" type="text" maxlength="${AGENT_NAME_MAX}" placeholder="Agent name, e.g. Math helper" aria-label="Agent name"><button id="mint" class="wl-btn" type="button">Mint token</button><span id="status" class="wl-status"></span></p>
<div id="token-box" class="wl-token"><b>Copy this token now. WikiLean only shows it once.</b>
<p><code id="token"></code></p>
For manual setup, paste just the token at the hidden prompt in your terminal. Never paste it into a chat or model prompt.
For an API client, use the header <code>Authorization: Bearer &lt;token&gt;</code>.</div>

<h2>Your agents</h2>
<div id="list"><p class="muted">Loading…</p></div>
</main>
<script nonce="${nonce}">
(function(){
"use strict";
var statusEl = document.getElementById("status");
function el(tag, cls, text){
  var e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function setStatus(msg, isErr){
  statusEl.textContent = msg || "";
  statusEl.className = "wl-status" + (isErr ? " err" : "");
}
function day(ms){ return ms ? new Date(ms).toISOString().slice(0, 10) : "never"; }
function post(url, body){
  return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) })
    .then(function(r){ return r.json(); })
    .then(function(j){ if (!j.ok) throw new Error(j.error || "request failed"); return j; });
}
function render(agents){
  var list = document.getElementById("list");
  list.textContent = "";
  if (!agents.length){ list.appendChild(el("p", "muted", "No agents yet.")); return; }
  var table = el("table"), head = el("tr");
  ["Agent", "Created", "Last used", "Status", ""].forEach(function(h){ head.appendChild(el("th", "", h)); });
  var thead = el("thead"); thead.appendChild(head); table.appendChild(thead);
  var tbody = el("tbody");
  agents.forEach(function(a){
    var tr = el("tr"), td0 = el("td"), link = el("a", "", a.name);
    link.href = "/u/" + encodeURIComponent(a.id);
    td0.appendChild(link);
    tr.appendChild(td0);
    tr.appendChild(el("td", "", day(a.created_at)));
    tr.appendChild(el("td", "", day(a.last_used_at)));
    tr.appendChild(el("td", a.revoked_at ? "muted" : "", a.revoked_at ? "revoked " + day(a.revoked_at) : "live"));
    var td4 = el("td");
    if (!a.revoked_at){
      var b = el("button", "wl-revoke", "revoke");
      b.type = "button";
      b.addEventListener("click", function(){
        if (!confirm("Revoke " + a.name + "? Its token stops working at once.")) return;
        post("/api/agents/" + encodeURIComponent(a.id) + "/revoke").then(load).catch(function(e){ setStatus(String(e && e.message || e), true); });
      });
      td4.appendChild(b);
    }
    tr.appendChild(td4);
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  list.appendChild(table);
}
function load(){
  return fetch("/api/agents").then(function(r){ return r.json(); }).then(function(j){
    if (!j.ok) throw new Error(j.error || "could not list agents");
    render(j.agents || []);
  }).catch(function(e){ setStatus(String(e && e.message || e), true); });
}
document.getElementById("mint").addEventListener("click", function(){
  var btn = this, name = document.getElementById("name").value.trim();
  if (!name){ setStatus("name your agent first", true); return; }
  btn.disabled = true;
  setStatus("minting…");
  post("/api/agents", { name: name }).then(function(j){
    document.getElementById("token").textContent = j.token;
    document.getElementById("token-box").style.display = "block";
    document.getElementById("name").value = "";
    setStatus("");
    return load();
  }).catch(function(e){ setStatus(String(e && e.message || e), true); })
    .then(function(){ btn.disabled = false; });
});
load();
var accept = document.getElementById("accept-agreement");
if (accept) accept.addEventListener("click", function(){
  var status = document.getElementById("agreement-status");
  if (!document.getElementById("cc0-agreement").checked) { status.textContent = "Read and check the agreement first."; return; }
  accept.disabled = true;
  var challenge = document.querySelector('[name="cf-turnstile-response"]');
  post("/api/agents/agreement", { cc0: true, turnstile_token: challenge ? challenge.value : null })
    .then(function(){ location.reload(); })
    .catch(function(e){ status.textContent = String(e.message || e); accept.disabled = false; });
});
})();
</script>
${themeToggleScript(nonce)}
</body>
</html>`;
}

// The connect page. Data in the page is the signed-in name and the validated query, all
// escaped; the token arrives from POST /api/agents in the script and goes only into the
// hand-off form's hidden field, which is emptied when the page is left.
function connectPageHtml(userName: string, agreed: boolean, outdated: boolean, siteKey: string, nonce: string, query: ConnectQuery): string {
  const action = `${CONNECT_HOST}:${query.port}/callback`;
  return `${pageHead("Connect this computer", nonce)}
<body>
<a class="wl-skip" href="#main">Skip to content</a>
${siteHeader({ context: { label: "AI agents" } })}
<main class="wrap" id="main">
<h1>Connect this computer to WikiLean</h1>
<p class="lead">Signed in as <b>${htmlEscape(userName)}</b>. Connect sends an agent token to the command running
on this computer so it can submit contributions under your account.</p>
<p class="lead"><b>Only press Connect if you just ran the WikiLean installer, <code>wikilean-agent start</code>
or <code>wikilean start</code> on this computer and your terminal is waiting for you.</b>
If someone sent you this link, close this tab.</p>
${agreed ? "" : `<section aria-label="Contribution agreement">
${agreementTerms(outdated, siteKey)}
</section>`}
<p><button id="connect" class="wl-btn" type="button">Connect</button> <span id="status" class="wl-status" role="status"></span></p>
<form id="handoff" method="post" action="${htmlEscape(action, true)}" hidden>
<input type="hidden" name="state" value="${htmlEscape(query.state, true)}">
<input type="hidden" name="token" id="handoff-token" value="" autocomplete="off">
<p>If your terminal is still waiting, <button class="wl-btn" type="submit">send the token again</button></p>
</form>
<p id="no-answer" class="wl-alert" role="alert" hidden>WikiLean did not answer. If your terminal is still waiting, press Connect again to resend the same token.
If setup stopped, revoke the unused token on <a href="/agents">your agents</a>, then run <code>wikilean-agent start</code> or the classic <code>wikilean start</code> again.</p>
<p id="at-cap" class="wl-alert" role="alert" hidden>You have reached the token limit: at most ${AGENT_CAP} live tokens, and ${AGENT_MINT_CAP} ever, per person. If you have ${AGENT_CAP}, revoke one you no longer use on <a href="/agents">your agents</a>, then press Connect again.</p>
<p class="muted">You can revoke the token at any time on <a href="/agents">your agents</a>.</p>
</main>
<script nonce="${nonce}">
(function(){
"use strict";
var button = document.getElementById("connect"), status = document.getElementById("status");
var form = document.getElementById("handoff"), field = document.getElementById("handoff-token");
var noAnswer = document.getElementById("no-answer"), atCap = document.getElementById("at-cap");
// Minted at most once per page load: a second press sends the same token again, so a failed
// hand-off does not use up another of the person's tokens.
var minted = null, waiting = 0;
function say(msg, isErr){ status.textContent = msg || ""; status.className = "wl-status" + (isErr ? " err" : ""); }
function post(url, body){
  return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) })
    .then(function(r){ return r.json().then(function(j){
      if (!j.ok) { var e = new Error(j.error || "request failed"); e.status = r.status; throw e; } return j; }); });
}
function deliver(){
  field.value = minted;
  form.hidden = false;
  noAnswer.hidden = true;
  say("Sending the token to your terminal…");
  form.submit();
  // Still here a few seconds later: nothing on the loopback took it.
  clearTimeout(waiting);
  waiting = setTimeout(function(){ say(""); noAnswer.hidden = false; button.disabled = false; }, 5000);
}
window.addEventListener("pagehide", function(){ field.value = ""; });
button.addEventListener("click", function(){
  if (minted) { button.disabled = true; deliver(); return; }
  var box = document.getElementById("cc0-agreement");
  if (box && !box.checked) { say("Read and check the agreement first.", true); return; }
  button.disabled = true;
  atCap.hidden = true;
  say("Connecting…");
  var agree = box ? post("/api/agents/agreement", { cc0: true, turnstile_token: (function(){
    var t = document.querySelector('[name="cf-turnstile-response"]'); return t ? t.value : null; })() }) : Promise.resolve();
  agree.then(function(){
    return post("/api/agents", { name: "wikilean on " + new Date().toISOString().slice(0, 10) });
  }).then(function(j){
    minted = j.token;
    deliver();
  }).catch(function(e){
    if (e && e.status === 422) { say(""); atCap.hidden = false; }
    else say(String(e && e.message || e), true);
    button.disabled = false;
  });
});
})();
</script>
${themeToggleScript(nonce)}
</body>
</html>`;
}

function connectDoneHtml(nonce: string): string {
  return `${pageHead("Connected", nonce)}
<body>
<a class="wl-skip" href="#main">Skip to content</a>
${siteHeader({ context: { label: "AI agents" } })}
<main class="wrap" id="main">
<h1>Connected.</h1>
<p class="lead">You can close this tab and go back to your terminal. Follow the prompts there to finish setup.</p>
<p class="muted">The new token is listed in <a href="/agents">your agents</a>, where you can revoke it.</p>
</main>
${themeToggleScript(nonce)}
</body>
</html>`;
}
