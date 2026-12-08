// Per-user GitHub repo registration (src/repos.ts): /api/repos CRUD, the
// server-side GitHub listing (stubbed fetch + per-user KV cache), the
// validation rules (owner/repo/lib regexes, per-user cap), the owner check
// (only the caller's own GitHub login, in any letter case; 403 when the login
// cannot be determined), the list check (a row is created or enabled only for
// a public repo GitHub lists for that login; 403 when the list cannot be
// read), and the PINNED unauthenticated GET /api/repos/enabled nightly
// contract (shape, enabled-only, cross-user dedup, stable order).

import { describe, it, expect, beforeAll, afterAll, beforeEach } from "vitest";
import { setup, post, get, PIPELINE_TOKEN, botCreate, type Harness, type ReqOpts } from "./helpers/harness.js";
import { app } from "../src/index.js";
import { defaultLibName, REPO_CAP } from "../src/repos.js";
import { BRAKE_MESSAGE } from "../src/site-settings.js";
import type { Env } from "../src/env.js";

// ---- GitHub API stub (this file does NOT use blockNetwork — it installs its
// own fetch that serves the GitHub endpoints repos.ts calls and fails loudly
// on anything else; ghCalls lets the cache tests count upstream hits and
// ghAuth records the Authorization header each one carried).
// /user/{id} is the account id → login read: 777 is octocat (u-human), 888
// pat-roller (u-patroller), 890 aaa (u-admin), 889 a login with capitals, 891
// a login whose repo list fails upstream; 1000 answers without a login, 500
// fails upstream, 1001 is a network error and any other id is a deleted
// account (404).
const GH_USERS: Record<string, unknown> = {
  "777": { login: "octocat" },
  "888": { login: "pat-roller" },
  "889": { login: "Mixed-Case" },
  "890": { login: "aaa" },
  "891": { login: "list-fails" },
  "1000": {},
};
interface GhRepo {
  name: string;
  owner: { login: string };
  language: string | null;
  description: string | null;
  updated_at: string | null;
}
const GH_REPOS: GhRepo[] = [
  {
    name: "my-lean-lib",
    owner: { login: "octocat" },
    language: "Lean",
    description: "a Lean library",
    updated_at: "2026-07-01T00:00:00Z",
  },
  { name: "dotfiles", owner: { login: "octocat" }, language: "Shell", description: null, updated_at: "2026-06-01T00:00:00Z" },
];
// /users/{login}/repos serves each login's public repos 100 a page: octocat's
// are GH_REPOS, a login without a list is unknown (404), and list-fails fails
// upstream. The lists are reset before each test; ownRepos adds to one.
function ghRepo(login: string, name: string): GhRepo {
  return { name, owner: { login }, language: null, description: null, updated_at: null };
}
let ghLists: Record<string, GhRepo[]> = {};
beforeEach(() => {
  ghLists = {
    octocat: [...GH_REPOS],
    "pat-roller": [ghRepo("pat-roller", "my-lean-lib"), ghRepo("pat-roller", "theirs")],
    aaa: [ghRepo("aaa", "zzz")],
    "Mixed-Case": [ghRepo("Mixed-Case", "lean-stuff")],
  };
});
function ownRepos(login: string, ...names: string[]): void {
  ghLists[login].push(...names.map((n) => ghRepo(login, n)));
}
const ghCalls: string[] = [];
const ghAuth: Array<string | null> = [];
const realFetch = globalThis.fetch;
beforeAll(() => {
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input);
    ghCalls.push(url);
    ghAuth.push(new Headers(init?.headers).get("Authorization"));
    const id = /^https:\/\/api\.github\.com\/user\/(\d+)$/.exec(url)?.[1];
    if (id === "500") return new Response("upstream error", { status: 500 });
    if (id === "1001") throw new TypeError("fetch failed");
    if (id !== undefined && id in GH_USERS) return new Response(JSON.stringify(GH_USERS[id]), { status: 200 });
    if (id !== undefined) return new Response(JSON.stringify({ message: "Not Found" }), { status: 404 });
    const list = /^https:\/\/api\.github\.com\/users\/([^/?]+)\/repos\?per_page=100&page=(\d+)&sort=updated$/.exec(url);
    if (list) {
      const login = decodeURIComponent(list[1]);
      if (login === "list-fails") return new Response("upstream error", { status: 500 });
      const repos = ghLists[login];
      if (!repos) return new Response(JSON.stringify({ message: "Not Found" }), { status: 404 });
      const page = Number(list[2]);
      return new Response(JSON.stringify(repos.slice((page - 1) * 100, page * 100)), { status: 200 });
    }
    throw new Error(`unexpected network fetch in test: ${url}`);
  }) as typeof fetch;
});
afterAll(() => {
  globalThis.fetch = realFetch;
});

// Link an account row (better-auth accounts table) for a harness user. Its
// access_token stays NULL unless a test sets one: nothing may depend on it.
function linkGithub(
  h: Harness,
  userId: string,
  accountId = "777",
  opts: { provider?: string; accessToken?: string } = {},
): void {
  const nowSec = Math.floor(Date.now() / 1000);
  const provider = opts.provider ?? "github";
  h.db
    .prepare(
      "INSERT INTO accounts (id, user_id, account_id, provider_id, access_token, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
    )
    .run(`acc-${userId}-${provider}-${accountId}`, userId, accountId, provider, opts.accessToken ?? null, nowSec, nowSec);
}

function setToken(h: Harness): void {
  (h.env as { GITHUB_API_TOKEN?: string }).GITHUB_API_TOKEN = "test-token";
}

// The GitHub identities the registering tests run as: u-human is octocat
// (777), u-patroller is pat-roller (888), u-admin is aaa (890), and the
// server token is set, so each may register the repos ghLists gives their
// login.
function withGithub(h: Harness): Harness {
  setToken(h);
  linkGithub(h, "u-human", "777");
  linkGithub(h, "u-patroller", "888");
  linkGithub(h, "u-admin", "890");
  return h;
}

// A row written straight to D1, as one registered before the owner check (or
// under a login since renamed) is: the route can no longer create it.
function legacyRow(h: Harness, userId: string, owner: string, repo: string, lib: string): void {
  h.db
    .prepare("INSERT INTO user_repos (user_id, owner, repo, lib, enabled, created_at) VALUES (?,?,?,?,1,?)")
    .run(userId, owner, repo, lib, Date.now());
}

async function errorOf(res: Response): Promise<string> {
  return ((await res.json()) as { error: string }).error;
}

function repoRows(h: Harness, userId?: string): Array<Record<string, unknown>> {
  return (
    userId
      ? h.db.prepare("SELECT * FROM user_repos WHERE user_id = ? ORDER BY owner, repo").all(userId)
      : h.db.prepare("SELECT * FROM user_repos ORDER BY user_id, owner, repo").all()
  ) as Array<Record<string, unknown>>;
}

// harness has post/put/get but no DELETE-with-body; same Origin conventions.
function del(env: Env, path: string, body: unknown, opts: ReqOpts = {}): Promise<Response> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (opts.user) headers["Cookie"] = `wl_dev_user=${opts.user}`;
  if (opts.bearer) headers["Authorization"] = `Bearer ${opts.bearer}`;
  if (opts.origin !== null) headers["Origin"] = opts.origin ?? "http://localhost";
  return Promise.resolve(app.request(path, { method: "DELETE", headers, body: JSON.stringify(body) }, env));
}

const ITEM = { owner: "octocat", repo: "my-lean-lib" };

describe("auth gates", () => {
  it("GET/POST/DELETE /api/repos: 401 anonymous, 401 blocked (treated as anonymous), 403 bot bearer", async () => {
    const h = setup();
    expect((await get(h.env, "/api/repos")).status).toBe(401);
    expect((await get(h.env, "/api/repos", { user: "u-blocked" })).status).toBe(401);
    expect((await get(h.env, "/api/repos", { bearer: PIPELINE_TOKEN })).status).toBe(403);
    expect((await post(h.env, "/api/repos", { repos: [ITEM] })).status).toBe(401);
    expect((await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-blocked" })).status).toBe(401);
    expect(
      (await post(h.env, "/api/repos", { repos: [ITEM] }, { bearer: PIPELINE_TOKEN, origin: null })).status,
    ).toBe(403);
    expect((await del(h.env, "/api/repos", { repos: [ITEM] })).status).toBe(401);
    expect((await del(h.env, "/api/repos", { repos: [ITEM] }, { bearer: PIPELINE_TOKEN, origin: null })).status).toBe(403);
    expect((await get(h.env, "/api/repos/github")).status).toBe(401);
    expect(repoRows(h)).toHaveLength(0);
  });

  it("POST/DELETE reject cross-origin browser requests (403)", async () => {
    const h = setup();
    const p = await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human", origin: "http://evil.example" });
    expect(p.status).toBe(403);
    const d = await del(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human", origin: "http://evil.example" });
    expect(d.status).toBe(403);
  });

  it("POST is rate limited via REPO_LIMITER keyed by user id (429)", async () => {
    const h = withGithub(setup());
    const keys: string[] = [];
    (h.env as { REPO_LIMITER?: unknown }).REPO_LIMITER = {
      limit: async ({ key }: { key: string }) => {
        keys.push(key);
        return { success: false };
      },
    };
    const before = ghCalls.length;
    const res = await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" });
    expect(res.status).toBe(429);
    expect(keys).toEqual(["repos:u-human"]);
    expect(ghCalls.length).toBe(before); // limited before the owner check reads GitHub
    expect(repoRows(h)).toHaveLength(0);
  });

  it("GET /repos redirects anonymous readers to login; renders for a session", async () => {
    const h = setup();
    const anon = await get(h.env, "/repos");
    expect(anon.status).toBe(302);
    expect(anon.headers.get("Location")).toBe("/login?returnTo=%2Frepos");
    const page = await get(h.env, "/repos", { user: "u-human" });
    expect(page.status).toBe(200);
    const html = await page.text();
    expect(html).toContain("Repo sources");
    // fixed global sources are always on
    expect(html).toContain("leanprover-community/mathlib4");
    expect(html).toContain("FormalConjectures");
    expect(html).toContain("TauCeti");
  });

  it("'repos' is RESERVED — an article cannot claim the slug", async () => {
    const h = setup();
    const res = await botCreate(h.env, "repos", { wikipedia_title: "Repos", annotations: [] });
    expect(res.status).toBe(400);
    expect(((await res.json()) as { error: string }).error).toMatch(/reserved/);
  });
});

describe("defaultLibName", () => {
  it("CamelCases the repo name with invalid chars stripped", () => {
    expect(defaultLibName("my-lean-lib")).toBe("MyLeanLib");
    expect(defaultLibName("lean4_tauceti-2")).toBe("Lean4Tauceti2");
    expect(defaultLibName("dotfiles")).toBe("Dotfiles");
    expect(defaultLibName("123abc")).toBe("Abc"); // leading digits stripped
    expect(defaultLibName("1234")).toBeNull(); // nothing lib-shaped survives
    expect(defaultLibName("a".repeat(200))!.length).toBe(64); // clamped to the regex cap
  });
});

describe("POST /api/repos validation", () => {
  it("rejects bad owner/repo/lib shapes and oversized calls (400)", async () => {
    const h = withGithub(setup());
    const before = ghCalls.length;
    const cases: Array<Record<string, unknown>> = [
      { owner: ".dot", repo: "ok" }, // owner must not start with '.'
      { owner: "bad/name", repo: "ok" },
      { owner: "a".repeat(101), repo: "ok" },
      { owner: "octocat", repo: "bad name" },
      { owner: "octocat", repo: "" },
      { owner: "octocat", repo: "ok", lib: "lowercase" },
      { owner: "octocat", repo: "ok", lib: "Bad-Char" },
      { owner: "octocat", repo: "1234" }, // underivable default lib
    ];
    for (const bad of cases) {
      const res = await post(h.env, "/api/repos", { repos: [bad] }, { user: "u-human" });
      expect(res.status, JSON.stringify(bad)).toBe(400);
    }
    expect((await post(h.env, "/api/repos", { nope: 1 }, { user: "u-human" })).status).toBe(400);
    expect((await post(h.env, "/api/repos", { repos: [] }, { user: "u-human" })).status).toBe(400);
    const tooMany = Array.from({ length: 51 }, (_, i) => ({ owner: "octocat", repo: `r${i}` }));
    expect((await post(h.env, "/api/repos", { repos: tooMany }, { user: "u-human" })).status).toBe(400);
    expect(repoRows(h)).toHaveLength(0); // nothing was applied
    expect(ghCalls.length).toBe(before); // shape checks come before the owner check's GitHub read
  });

  it("repo MAY start with '.' (only owner is restricted)", async () => {
    const h = withGithub(setup());
    ownRepos("octocat", ".github");
    const res = await post(
      h.env,
      "/api/repos",
      { repos: [{ owner: "octocat", repo: ".github", lib: "DotGithub" }] },
      { user: "u-human" },
    );
    expect(res.status).toBe(200);
    expect(repoRows(h, "u-human")).toHaveLength(1);
  });

  it("enforces the per-user cap with 422 and applies nothing beyond it", async () => {
    const h = withGithub(setup());
    const twenty = Array.from({ length: REPO_CAP }, (_, i) => ({
      owner: "octocat",
      repo: `r${String(i).padStart(2, "0")}`,
    }));
    ownRepos("octocat", ...twenty.map((t) => t.repo), "extra");
    const okRes = await post(h.env, "/api/repos", { repos: twenty }, { user: "u-human" });
    expect(okRes.status).toBe(200);
    expect(repoRows(h, "u-human")).toHaveLength(REPO_CAP);

    // one more fresh repo → 422, nothing written
    const over = await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "extra" }] }, { user: "u-human" });
    expect(over.status).toBe(422);
    // mixing existing rows with a fresh one still trips the cap atomically
    const mixed = await post(
      h.env,
      "/api/repos",
      { repos: [twenty[0], { owner: "octocat", repo: "extra" }] },
      { user: "u-human" },
    );
    expect(mixed.status).toBe(422);
    expect(repoRows(h, "u-human")).toHaveLength(REPO_CAP);
    expect(repoRows(h, "u-human").some((r) => r.repo === "extra")).toBe(false);

    // re-upserting existing rows at the cap is fine (0 fresh)
    const idem = await post(h.env, "/api/repos", { repos: [twenty[0]] }, { user: "u-human" });
    expect(idem.status).toBe(200);

    // the cap is per-user — another user still has room
    const other = await post(
      h.env,
      "/api/repos",
      { repos: [{ owner: "pat-roller", repo: "my-lean-lib" }] },
      { user: "u-patroller" },
    );
    expect(other.status).toBe(200);
  });
});

describe("POST /api/repos takes only the caller's own repositories", () => {
  const notYours = (i: number, owner: string, login: string) =>
    `repos[${i}]: owner '${owner}' is not your GitHub login '${login}'; only your own repositories can be registered`;
  const noLogin = (detail: string) =>
    `cannot determine your GitHub login (${detail}); repos can be registered only under your own GitHub login, so nothing was registered`;

  it("accepts an owner equal to the caller's GitHub login, in any letter case", async () => {
    const h = withGithub(setup());
    ownRepos("octocat", "second", "third");
    const res = await post(
      h.env,
      "/api/repos",
      { repos: [ITEM, { owner: "OctoCat", repo: "second" }, { owner: "OCTOCAT", repo: "third" }] },
      { user: "u-human" },
    );
    expect(res.status).toBe(200);
    // stored as sent: only the comparison ignores case
    expect(repoRows(h, "u-human").map((r) => `${r.owner}/${r.repo}`).sort()).toEqual([
      "OCTOCAT/third",
      "OctoCat/second",
      "octocat/my-lean-lib",
    ]);

    // the other way round: GitHub spells this login with capitals
    const h2 = setup();
    setToken(h2);
    linkGithub(h2, "u-human", "889"); // Mixed-Case
    const lower = await post(h2.env, "/api/repos", { repos: [{ owner: "mixed-case", repo: "lean-stuff" }] }, { user: "u-human" });
    expect(lower.status).toBe(200);
    expect(repoRows(h2, "u-human")).toMatchObject([{ owner: "mixed-case", repo: "lean-stuff", enabled: 1 }]);
  });

  it("refuses another user's repository and an organization's, and applies nothing", async () => {
    const h = withGithub(setup());
    const foreign = [
      { owner: "pat-roller", repo: "theirs" }, // another user (u-patroller's own login)
      { owner: "leanprover-community", repo: "mathlib4" }, // an organization
      { owner: "octocat2", repo: "my-lean-lib" }, // a login that only starts like the caller's
      { owner: "torvalds", repo: "linux", enabled: false }, // a disabled new row is still a registration
    ];
    for (const item of foreign) {
      const res = await post(h.env, "/api/repos", { repos: [item] }, { user: "u-human" });
      expect(res.status, JSON.stringify(item)).toBe(403);
      expect(await errorOf(res)).toBe(notYours(0, item.owner, "octocat"));
    }
    // one foreign item refuses the whole call: no partial application
    const mixed = await post(h.env, "/api/repos", { repos: [ITEM, { owner: "torvalds", repo: "linux" }] }, { user: "u-human" });
    expect(mixed.status).toBe(403);
    expect(await errorOf(mixed)).toBe(notYours(1, "torvalds", "octocat"));
    expect(repoRows(h)).toHaveLength(0);
    expect(await (await get(h.env, "/api/repos/enabled")).json()).toEqual({ repos: [] });
  });

  it("refuses with 403 when the login cannot be determined, never falling back to accepting", async () => {
    const cases: Array<{ name: string; account?: string; provider?: string; token?: false; detail: string }> = [
      { name: "no linked account", detail: "no linked GitHub account" },
      { name: "a Google account only", account: "777", provider: "google", detail: "no linked GitHub account" },
      { name: "a non-numeric account id", account: "octocat", detail: "no linked GitHub account" },
      { name: "no server token", account: "777", token: false, detail: "GITHUB_API_TOKEN not configured" },
      { name: "GitHub fails", account: "500", detail: "GitHub 500 for https://api.github.com/user/500" },
      { name: "a deleted GitHub account", account: "404", detail: "GitHub 404 for https://api.github.com/user/404" },
      { name: "an answer without a login", account: "1000", detail: "GitHub account lookup returned no login" },
      { name: "a network error", account: "1001", detail: "fetch failed" },
    ];
    for (const k of cases) {
      const h = setup();
      if (k.token !== false) setToken(h);
      if (k.account) linkGithub(h, "u-human", k.account, { provider: k.provider });
      const res = await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" });
      expect(res.status, k.name).toBe(403);
      expect(await errorOf(res), k.name).toBe(noLogin(k.detail));
      expect(repoRows(h), k.name).toHaveLength(0);
      expect(h.renderCache.store.size, k.name).toBe(0); // and no answer is cached
    }
  });

  it("reads the login with the server token from the account id, never a stored OAuth token, and caches it", async () => {
    const h = setup();
    setToken(h);
    linkGithub(h, "u-human", "777", { accessToken: "gho_stored_user_token" });
    const before = ghCalls.length;
    expect((await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" })).status).toBe(200);
    expect((await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "dotfiles" }] }, { user: "u-human" })).status).toBe(200);
    // the login, then the list; the second call used both caches
    expect(ghCalls.slice(before)).toEqual([
      "https://api.github.com/user/777",
      "https://api.github.com/users/octocat/repos?per_page=100&page=1&sort=updated",
    ]);
    expect(ghAuth.slice(before)).toEqual(["Bearer test-token", "Bearer test-token"]);
    expect(h.renderCache.store.get("repos:gh-login:777")).toBe("octocat");

    // the cache holds the id → login answer only: the accounts row is read on
    // every call, so an unlinked account is refused at once
    h.db.prepare("DELETE FROM accounts WHERE user_id = ?").run("u-human");
    const unlinked = await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "third" }] }, { user: "u-human" });
    expect(unlinked.status).toBe(403);
    expect(await errorOf(unlinked)).toBe(noLogin("no linked GitHub account"));
    expect(repoRows(h, "u-human")).toHaveLength(2);
  });

  it("shares the login and the list with the GitHub listing, so the page's save reads GitHub no further", async () => {
    const h = withGithub(setup());
    const before = ghCalls.length;
    expect((await get(h.env, "/api/repos/github", { user: "u-human" })).status).toBe(200);
    expect((await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" })).status).toBe(200);
    expect(ghCalls.slice(before)).toEqual([
      "https://api.github.com/user/777",
      "https://api.github.com/users/octocat/repos?per_page=100&page=1&sort=updated",
    ]);
  });

  it("lets a caller turn off a row under another owner they already hold, and nothing more", async () => {
    const h = withGithub(setup());
    legacyRow(h, "u-human", "torvalds", "linux", "Linux");
    legacyRow(h, "u-patroller", "torvalds", "linux", "Linux");

    // the page saves a checked row as enabled:true, which is refused for it
    const keep = await post(
      h.env,
      "/api/repos",
      { repos: [ITEM, { owner: "torvalds", repo: "linux", enabled: true }] },
      { user: "u-human" },
    );
    expect(keep.status).toBe(403);
    expect(await errorOf(keep)).toBe(notYours(1, "torvalds", "octocat"));
    expect(repoRows(h, "u-human")).toHaveLength(1);

    // unchecked, it is saved as enabled:false: turned off, its lib left alone
    const save = await post(
      h.env,
      "/api/repos",
      { repos: [ITEM, { owner: "torvalds", repo: "linux", enabled: false, lib: "Renamed" }] },
      { user: "u-human" },
    );
    expect(save.status).toBe(200);
    expect(repoRows(h, "u-human")).toMatchObject([
      { owner: "octocat", repo: "my-lean-lib", lib: "MyLeanLib", enabled: 1 },
      { owner: "torvalds", repo: "linux", lib: "Linux", enabled: 0 },
    ]);
    expect(repoRows(h, "u-patroller")).toMatchObject([{ owner: "torvalds", repo: "linux", enabled: 1 }]); // not the caller's row

    // it cannot be turned back on
    const again = await post(h.env, "/api/repos", { repos: [{ owner: "torvalds", repo: "linux" }] }, { user: "u-human" });
    expect(again.status).toBe(403);
    expect(repoRows(h, "u-human")[1].enabled).toBe(0);
  });

  it("refuses an agent token before any GitHub read, even for its owner's own repo", async () => {
    const h = withGithub(setup());
    const minted = await post(h.env, "/api/agents", { name: "Claude" }, { user: "u-human" });
    expect(minted.status).toBe(201);
    const { token } = (await minted.json()) as { token: string };
    const before = ghCalls.length;
    // the agent's owner is octocat and the repo is octocat's: still a person's act
    const res = await post(h.env, "/api/repos", { repos: [ITEM] }, { bearer: token, origin: null });
    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ ok: false, error: "session required (no bots)" });
    expect((await del(h.env, "/api/repos", { repos: [ITEM] }, { bearer: token, origin: null })).status).toBe(403);
    expect((await get(h.env, "/api/repos/github", { bearer: token })).status).toBe(403);
    expect(ghCalls.length).toBe(before);
    expect(repoRows(h)).toHaveLength(0);
  });

  it("stays behind the site write brake", async () => {
    const h = withGithub(setup({ siteWriteMode: "locked" }));
    const before = ghCalls.length;
    const res = await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" });
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ ok: false, error: BRAKE_MESSAGE, write_mode: "locked" });
    expect(ghCalls.length).toBe(before);
    expect(repoRows(h)).toHaveLength(0);

    h.db.prepare("UPDATE site_settings SET value = 'open' WHERE key = 'site_write_mode'").run();
    expect((await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" })).status).toBe(200);
  });
});

describe("POST /api/repos creates or enables only a repository GitHub lists for the caller", () => {
  const notListed = (i: number, name: string, login = "octocat") =>
    `repos[${i}]: '${name}' is not one of the public repositories GitHub lists for '${login}' (a list up to 10 minutes old); only those can be registered or enabled`;
  const cantList = (detail: string) =>
    `cannot list your public GitHub repositories (${detail}); only those can be registered or enabled, so nothing was registered`;
  const LIST_PAGE_1 = "https://api.github.com/users/octocat/repos?per_page=100&page=1&sort=updated";

  it("refuses a name under the caller's login that GitHub does not list, such as a transferred repo's old name", async () => {
    // GitHub redirects a transferred repo's old name to its new owner, and the
    // harvester follows that redirect, so the owner name alone is not enough
    const h = withGithub(setup());
    for (const item of [
      { owner: "octocat", repo: "transferred-away" },
      { owner: "octocat", repo: "transferred-away", enabled: false }, // a new disabled row is a registration too
      { owner: "OctoCat", repo: "my-lean-lib2" }, // only starts like a listed name
    ]) {
      const res = await post(h.env, "/api/repos", { repos: [item] }, { user: "u-human" });
      expect(res.status, JSON.stringify(item)).toBe(403);
      expect(await errorOf(res)).toBe(notListed(0, `${item.owner}/${item.repo}`));
    }
    // one unlisted item refuses the whole call: no partial application
    const mixed = await post(
      h.env,
      "/api/repos",
      { repos: [ITEM, { owner: "octocat", repo: "transferred-away" }] },
      { user: "u-human" },
    );
    expect(mixed.status).toBe(403);
    expect(await errorOf(mixed)).toBe(notListed(1, "octocat/transferred-away"));
    expect(repoRows(h)).toHaveLength(0);
    expect(await (await get(h.env, "/api/repos/enabled")).json()).toEqual({ repos: [] });
  });

  it("matches a listed name in any letter case, as GitHub compares names", async () => {
    const h = withGithub(setup());
    const res = await post(h.env, "/api/repos", { repos: [{ owner: "OCTOCAT", repo: "My-Lean-Lib" }] }, { user: "u-human" });
    expect(res.status).toBe(200);
    expect(repoRows(h, "u-human")).toMatchObject([{ owner: "OCTOCAT", repo: "My-Lean-Lib", enabled: 1 }]);
  });

  it("turns off a row GitHub no longer lists without reading the list, and never turns it back on", async () => {
    const h = withGithub(setup());
    legacyRow(h, "u-human", "octocat", "moved-away", "MovedAway"); // registered, then transferred away
    // the page saves it checked, as enabled:true: refused, nothing written
    const keep = await post(
      h.env,
      "/api/repos",
      { repos: [ITEM, { owner: "octocat", repo: "moved-away", enabled: true }] },
      { user: "u-human" },
    );
    expect(keep.status).toBe(403);
    expect(await errorOf(keep)).toBe(notListed(1, "octocat/moved-away"));
    expect(repoRows(h, "u-human")).toMatchObject([{ repo: "moved-away", enabled: 1 }]);

    // unchecked, it is saved as enabled:false, which needs no list
    h.renderCache.store.delete("repos:gh:u-human");
    const before = ghCalls.length;
    const off = await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "moved-away", enabled: false }] }, { user: "u-human" });
    expect(off.status).toBe(200);
    expect(ghCalls.length).toBe(before);
    expect(repoRows(h, "u-human")).toMatchObject([{ repo: "moved-away", lib: "MovedAway", enabled: 0 }]);

    const again = await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "moved-away" }] }, { user: "u-human" });
    expect(again.status).toBe(403);
    expect(await errorOf(again)).toBe(notListed(0, "octocat/moved-away"));
    expect(repoRows(h, "u-human")).toMatchObject([{ repo: "moved-away", enabled: 0 }]);
  });

  it("refuses with 403 when the list cannot be read, caches nothing, and still lets a row be turned off", async () => {
    const h = setup();
    setToken(h);
    linkGithub(h, "u-human", "891"); // list-fails
    const res = await post(h.env, "/api/repos", { repos: [{ owner: "list-fails", repo: "lean" }] }, { user: "u-human" });
    expect(res.status).toBe(403);
    expect(await errorOf(res)).toBe(
      cantList("GitHub 500 for https://api.github.com/users/list-fails/repos?per_page=100&page=1&sort=updated"),
    );
    expect(repoRows(h)).toHaveLength(0);
    expect(h.renderCache.store.has("repos:gh:u-human")).toBe(false);
    expect((await get(h.env, "/api/repos/github", { user: "u-human" })).status).toBe(502); // the page sees it too

    // no server token: a cached login is not enough to enable anything
    const h2 = setup();
    linkGithub(h2, "u-human", "777");
    h2.renderCache.store.set("repos:gh-login:777", "octocat");
    legacyRow(h2, "u-human", "octocat", "my-lean-lib", "MyLeanLib");
    const before = ghCalls.length;
    const on = await post(h2.env, "/api/repos", { repos: [{ owner: "octocat", repo: "dotfiles" }] }, { user: "u-human" });
    expect(on.status).toBe(403);
    expect(await errorOf(on)).toBe(cantList("GITHUB_API_TOKEN not configured"));
    const off = await post(h2.env, "/api/repos", { repos: [{ ...ITEM, enabled: false }] }, { user: "u-human" });
    expect(off.status).toBe(200);
    expect(repoRows(h2, "u-human")).toMatchObject([{ owner: "octocat", repo: "my-lean-lib", enabled: 0 }]);
    expect(ghCalls.length).toBe(before);
  });

  it("reads the list afresh when the cached one names another login or does not parse", async () => {
    for (const stale of [
      // cached before the account was relinked (or renamed)
      JSON.stringify({
        ok: true,
        login: "old-login",
        repos: [{ name: "ghost", owner: "octocat", language: null, description: null, updated_at: null }],
      }),
      "not json",
    ]) {
      const h = withGithub(setup());
      h.renderCache.store.set("repos:gh:u-human", stale);
      const before = ghCalls.length;
      const res = await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "ghost" }] }, { user: "u-human" });
      expect(res.status).toBe(403);
      expect(await errorOf(res)).toBe(notListed(0, "octocat/ghost"));
      expect(ghCalls.slice(before)).toEqual(["https://api.github.com/user/777", LIST_PAGE_1]);
      // the fresh list replaced it, and the listing route serves that one
      const j = (await (await get(h.env, "/api/repos/github", { user: "u-human" })).json()) as {
        login: string;
        repos: Array<{ name: string }>;
      };
      expect(j.login).toBe("octocat");
      expect(j.repos.map((r) => r.name)).toEqual(["my-lean-lib", "dotfiles"]);
      expect(ghCalls.length).toBe(before + 2);
    }
  });

  it("checks against the page's list: three pages of 100, so a repo past the 300th is refused", async () => {
    const h = withGithub(setup());
    // 301 in all: my-lean-lib, dotfiles, then r000 … r298 (r297 is the 300th)
    ownRepos("octocat", ...Array.from({ length: 299 }, (_, i) => `r${String(i).padStart(3, "0")}`));
    const page = (await (await get(h.env, "/api/repos/github", { user: "u-human" })).json()) as { repos: unknown[] };
    expect(page.repos).toHaveLength(300);
    expect((await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "r297" }] }, { user: "u-human" })).status).toBe(200);
    const past = await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "r298" }] }, { user: "u-human" });
    expect(past.status).toBe(403);
    expect(await errorOf(past)).toBe(notListed(0, "octocat/r298"));
  });

  it("refuses a call over the cap before reading the list", async () => {
    const h = withGithub(setup());
    for (let i = 0; i < REPO_CAP; i++) legacyRow(h, "u-human", "octocat", `r${i}`, `R${i}`);
    const before = ghCalls.length;
    const res = await post(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "dotfiles" }] }, { user: "u-human" });
    expect(res.status).toBe(422);
    expect(ghCalls.slice(before)).toEqual(["https://api.github.com/user/777"]);
  });
});

describe("upsert + delete", () => {
  it("upserts idempotently, defaults lib from the repo name, toggles enabled", async () => {
    const h = withGithub(setup());
    const first = await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" });
    expect(first.status).toBe(200);
    const j = (await first.json()) as { repos: Array<Record<string, unknown>> };
    expect(j.repos).toEqual([{ owner: "octocat", repo: "my-lean-lib", lib: "MyLeanLib", enabled: true }]);

    // same item again → still one row
    await post(h.env, "/api/repos", { repos: [ITEM] }, { user: "u-human" });
    expect(repoRows(h, "u-human")).toHaveLength(1);

    // toggle enabled off via upsert
    await post(h.env, "/api/repos", { repos: [{ ...ITEM, enabled: false }] }, { user: "u-human" });
    expect(repoRows(h, "u-human")[0].enabled).toBe(0);

    // an explicit lib overwrites; a later lib-less upsert must NOT clobber it
    await post(h.env, "/api/repos", { repos: [{ ...ITEM, lib: "CustomLib" }] }, { user: "u-human" });
    expect(repoRows(h, "u-human")[0].lib).toBe("CustomLib");
    await post(h.env, "/api/repos", { repos: [{ ...ITEM, enabled: true }] }, { user: "u-human" });
    const row = repoRows(h, "u-human")[0];
    expect(row.lib).toBe("CustomLib");
    expect(row.enabled).toBe(1);
  });

  it("GET /api/repos returns only the caller's rows; DELETE bulk-removes them", async () => {
    const h = withGithub(setup());
    await post(
      h.env,
      "/api/repos",
      { repos: [ITEM, { owner: "octocat", repo: "dotfiles" }] },
      { user: "u-human" },
    );
    await post(h.env, "/api/repos", { repos: [{ owner: "pat-roller", repo: "theirs" }] }, { user: "u-patroller" });

    const mine = (await (await get(h.env, "/api/repos", { user: "u-human" })).json()) as {
      repos: Array<{ owner: string; repo: string }>;
    };
    expect(mine.repos.map((r) => r.repo).sort()).toEqual(["dotfiles", "my-lean-lib"]);

    const d = await del(h.env, "/api/repos", { repos: [{ owner: "octocat", repo: "dotfiles" }] }, { user: "u-human" });
    expect(d.status).toBe(200);
    expect(((await d.json()) as { deleted: number }).deleted).toBe(1);
    expect(repoRows(h, "u-human")).toHaveLength(1);
    expect(repoRows(h, "u-patroller")).toHaveLength(1); // untouched
  });
});

describe("GET /api/repos/enabled (PINNED nightly contract)", () => {
  it("is unauthenticated, enabled-only, distinct across users, capped shape", async () => {
    const h = withGithub(setup());
    // same repo enabled by two users with different libs → once, MIN(lib) wins.
    // Only octocat may register octocat's repo now, but two users can still
    // hold one (a row from before the owner check, or one registered under a
    // login since renamed), so u-patroller's row is written directly.
    await post(h.env, "/api/repos", { repos: [{ ...ITEM, lib: "ZebraLib" }] }, { user: "u-human" });
    legacyRow(h, "u-patroller", "octocat", "my-lean-lib", "AlphaLib");
    // a disabled row must not leak
    await post(
      h.env,
      "/api/repos",
      { repos: [{ owner: "octocat", repo: "dotfiles", enabled: false }] },
      { user: "u-human" },
    );
    await post(h.env, "/api/repos", { repos: [{ owner: "aaa", repo: "zzz" }] }, { user: "u-admin" });

    const res = await get(h.env, "/api/repos/enabled"); // NO auth
    expect(res.status).toBe(200);
    const body = (await res.json()) as Record<string, unknown>;
    expect(Object.keys(body)).toEqual(["repos"]); // exact contract shape
    expect(body.repos).toEqual([
      { owner: "aaa", repo: "zzz", lib: "Zzz" },
      { owner: "octocat", repo: "my-lean-lib", lib: "AlphaLib" },
    ]);
    for (const r of body.repos as Array<{ owner: string; repo: string; lib: string }>) {
      expect(r.owner).toMatch(/^[A-Za-z0-9_.-]{1,100}$/);
      expect(r.owner.startsWith(".")).toBe(false);
      expect(r.repo).toMatch(/^[A-Za-z0-9_.-]{1,100}$/);
      expect(r.lib).toMatch(/^[A-Z][A-Za-z0-9_]{0,63}$/);
    }
  });
});

describe("GET /api/repos/github", () => {
  it("resolves the linked account id → login → public repos, and caches per user", async () => {
    const h = setup();
    linkGithub(h, "u-human");
    (h.env as { GITHUB_API_TOKEN?: string }).GITHUB_API_TOKEN = "test-token";

    const before = ghCalls.length;
    const res = await get(h.env, "/api/repos/github", { user: "u-human" });
    expect(res.status).toBe(200);
    const j = (await res.json()) as { ok: boolean; login: string; repos: Array<Record<string, unknown>> };
    expect(j.ok).toBe(true);
    expect(j.login).toBe("octocat");
    expect(j.repos).toEqual([
      {
        name: "my-lean-lib",
        owner: "octocat",
        language: "Lean",
        description: "a Lean library",
        updated_at: "2026-07-01T00:00:00Z",
      },
      { name: "dotfiles", owner: "octocat", language: "Shell", description: null, updated_at: "2026-06-01T00:00:00Z" },
    ]);
    expect(ghCalls.length).toBe(before + 2); // /user/<id> + /users/<login>/repos

    // second call: served from the per-user KV cache, zero upstream hits
    const again = await get(h.env, "/api/repos/github", { user: "u-human" });
    expect(again.status).toBe(200);
    expect(await again.json()).toEqual(j);
    expect(ghCalls.length).toBe(before + 2);
    expect(h.renderCache.store.has("repos:gh:u-human")).toBe(true);
  });

  it("404 when no GitHub account is linked; 503 without a server token", async () => {
    const h = setup();
    (h.env as { GITHUB_API_TOKEN?: string }).GITHUB_API_TOKEN = "test-token";
    expect((await get(h.env, "/api/repos/github", { user: "u-patroller" })).status).toBe(404);

    const h2 = setup(); // no GITHUB_API_TOKEN in the harness env
    linkGithub(h2, "u-human");
    expect((await get(h2.env, "/api/repos/github", { user: "u-human" })).status).toBe(503);
  });

  it("404 for an account unlinked since, though its list is still cached", async () => {
    const h = withGithub(setup());
    expect((await get(h.env, "/api/repos/github", { user: "u-human" })).status).toBe(200);
    expect(h.renderCache.store.has("repos:gh:u-human")).toBe(true);
    h.db.prepare("DELETE FROM accounts WHERE user_id = ?").run("u-human");
    const res = await get(h.env, "/api/repos/github", { user: "u-human" });
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ ok: false, error: "no linked GitHub account" });
  });

  it("502 when the account lookup fails upstream or names no login", async () => {
    for (const [account, error] of [
      ["500", "GitHub 500 for https://api.github.com/user/500"],
      ["1000", "GitHub account lookup returned no login"],
    ]) {
      const h = setup();
      setToken(h);
      linkGithub(h, "u-human", account);
      const res = await get(h.env, "/api/repos/github", { user: "u-human" });
      expect(res.status, account).toBe(502);
      expect(await res.json()).toEqual({ ok: false, error });
    }
  });
});
