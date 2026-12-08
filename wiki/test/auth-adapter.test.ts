// Covers Better Auth's Drizzle adapter against the real D1 shim and migrations.
// The shared fixtures default to dev auth, so production OAuth adapter queries
// need an explicit fixture to remain part of the hermetic CI suite. A GitHub
// sign-in, first or later, stores none of GitHub's tokens, and better-auth's
// routes that would hand a stored one back answer 404 (auth.ts).

import type { DatabaseSync } from "node:sqlite";
import { parseSetCookieHeader } from "better-auth/cookies";
import { makeSignature } from "better-auth/crypto";
import { describe, expect, it } from "vitest";
import { makeAuth } from "../src/auth.js";
import type { Env } from "../src/env.js";
import { app } from "../src/index.js";
import { blockNetwork } from "./helpers/harness.js";
import { setup } from "./helpers/fixture.js";

const AUTH_SECRET = "0123456789abcdef0123456789abcdef";
const SESSION_COOKIE = "__Secure-better-auth.session_token";
const STATE_COOKIE = "__Secure-better-auth.state";

async function signedCookieValue(value: string): Promise<string> {
  return encodeURIComponent(`${value}.${await makeSignature(value, AUTH_SECRET)}`);
}

function oauthFixture() {
  const harness = setup();
  const bindings = harness.env as unknown as Record<string, unknown>;
  bindings.AUTH_MODE = "oauth";
  bindings.BETTER_AUTH_SECRET = AUTH_SECRET;
  bindings.BETTER_AUTH_URL = "https://wikilean.example";
  bindings.GITHUB_CLIENT_ID = "Iv1.test";
  bindings.GITHUB_CLIENT_SECRET = "test-secret";
  return harness;
}

// One GitHub sign-in of the same GitHub user (id 1234567) through better-auth's
// own routes: sign-in/social, then the callback with GitHub's code, GitHub
// answered here and handing out `tokens`. Returns the callback's response, the
// GitHub URLs asked, and the Unix seconds around the callback.
async function gitHubSignIn(
  env: Env,
  db: DatabaseSync,
  tokens: { access: string; refresh: string },
): Promise<{ response: Response; requestURLs: string[]; startedAt: number; finishedAt: number }> {
  const signInResponse = await app.request(
    "https://wikilean.example/api/auth/sign-in/social",
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ provider: "github", callbackURL: "/" }),
    },
    env,
  );
  expect(signInResponse.status).toBe(200);

  const signInBody = (await signInResponse.json()) as { url: string };
  const state = new URL(signInBody.url).searchParams.get("state");
  expect(state).toMatch(/^[A-Za-z0-9_-]{32}$/);

  const stateCookie = parseSetCookieHeader(signInResponse.headers.get("set-cookie") ?? "").get(STATE_COOKIE);
  expect(stateCookie).toBeDefined();
  const verificationRow = db
    .prepare("SELECT value FROM verifications WHERE identifier = ?")
    .get(`auth-state:${state}`) as { value: string } | undefined;
  expect(verificationRow).toBeDefined();
  const verification = JSON.parse(verificationRow!.value) as { codeVerifier: string };

  const githubCode = "github-authorization-code";
  const requestURLs: string[] = [];
  const blockedFetch = globalThis.fetch;
  const startedAt = Math.floor(Date.now() / 1000);

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init);
    requestURLs.push(request.url);

    if (request.url === "https://github.com/login/oauth/access_token") {
      expect(request.method).toBe("POST");
      expect(request.headers.get("accept")).toBe("application/json");
      expect(request.headers.get("content-type")).toBe("application/x-www-form-urlencoded");
      const body = new URLSearchParams(await request.clone().text());
      expect(Object.fromEntries(body)).toEqual({
        grant_type: "authorization_code",
        code: githubCode,
        code_verifier: verification.codeVerifier,
        redirect_uri: "https://wikilean.example/api/auth/callback/github",
        client_id: "Iv1.test",
        client_secret: "test-secret",
      });
      return Response.json({
        access_token: tokens.access,
        refresh_token: tokens.refresh,
        token_type: "bearer",
        scope: "read:user user:email",
        expires_in: 3600,
        refresh_token_expires_in: 7200,
      });
    }

    if (request.url === "https://api.github.com/user") {
      expect(request.method).toBe("GET");
      expect(request.headers.get("authorization")).toBe(`Bearer ${tokens.access}`);
      expect(request.headers.get("user-agent")).toBe("better-auth");
      expect(await request.clone().text()).toBe("");
      return Response.json({
        id: 1234567,
        login: "octo-tester",
        name: "Octo Tester",
        email: null,
        avatar_url: "https://avatars.example/octo-tester.png",
      });
    }

    if (request.url === "https://api.github.com/user/emails") {
      expect(request.method).toBe("GET");
      expect(request.headers.get("authorization")).toBe(`Bearer ${tokens.access}`);
      expect(request.headers.get("user-agent")).toBe("better-auth");
      expect(await request.clone().text()).toBe("");
      return Response.json([
        { email: "secondary@example.org", primary: false, verified: true, visibility: null },
        { email: "octo@example.org", primary: true, verified: true, visibility: "private" },
      ]);
    }

    throw new Error(`unexpected network fetch in OAuth callback test: ${request.method} ${request.url}`);
  }) as typeof fetch;

  let response: Response;
  try {
    response = await app.request(
      `https://wikilean.example/api/auth/callback/github?code=${githubCode}&state=${state}`,
      {
        headers: {
          cookie: `${STATE_COOKIE}=${encodeURIComponent(stateCookie!.value)}`,
          "user-agent": "oauth-callback-test",
        },
      },
      env,
    );
  } finally {
    globalThis.fetch = blockedFetch;
  }
  const finishedAt = Math.floor(Date.now() / 1000);
  expect(db.prepare("SELECT COUNT(*) AS count FROM verifications WHERE identifier = ?").get(`auth-state:${state}`)).toEqual({
    count: 0,
  });
  return { response, requestURLs, startedAt, finishedAt };
}

// Every "table.column" of the database holding one of `needles` in some row.
function cellsHolding(db: DatabaseSync, needles: string[]): string[] {
  const found = new Set<string>();
  const tables = db.prepare("SELECT name FROM sqlite_master WHERE type = 'table'").all() as Array<{ name: string }>;
  for (const { name } of tables) {
    for (const row of db.prepare(`SELECT * FROM "${name}"`).all() as Array<Record<string, unknown>>) {
      for (const [column, value] of Object.entries(row)) {
        if (typeof value === "string" && needles.some((needle) => value.includes(needle))) found.add(`${name}.${column}`);
      }
    }
  }
  return [...found];
}

const ACCOUNT_COLUMNS =
  "id, user_id, account_id, provider_id, access_token, refresh_token, id_token, access_token_expires_at, refresh_token_expires_at, scope, created_at, updated_at";

interface AccountRow {
  id: string;
  user_id: string;
  account_id: string;
  provider_id: string;
  access_token: string | null;
  refresh_token: string | null;
  id_token: string | null;
  access_token_expires_at: number | null;
  refresh_token_expires_at: number | null;
  scope: string;
  created_at: number;
  updated_at: number;
}

// Other spellings of a route path: a trailing slash, other case, a %-escape, a
// doubled slash.
const SPELLINGS: Array<(path: string) => string> = [
  (path) => `${path}/`,
  (path) => path.toUpperCase(),
  (path) => path.replace("-", "%2D"),
  (path) => `/${path}`,
];

// What sign-in leaves of GitHub's tokens: nothing, the expiry times included.
const NO_TOKENS = {
  access_token: null,
  refresh_token: null,
  id_token: null,
  access_token_expires_at: null,
  refresh_token_expires_at: null,
};

describe("Better Auth Drizzle adapter", () => {
  blockNetwork();

  it("instantiates against the D1 schema", () => {
    const { env, db } = oauthFixture();
    try {
      expect(typeof makeAuth(env).handler).toBe("function");
    } finally {
      db.close();
    }
  });

  it("reads unauthenticated, bogus, and valid sessions through the adapter", async () => {
    const { env, db } = oauthFixture();
    try {
      const auth = makeAuth(env);
      expect(await auth.api.getSession({ headers: new Headers() })).toBeNull();

      const bogusHeaders = new Headers({
        cookie: `${SESSION_COOKIE}=deadbeef.sig`,
      });
      expect(await auth.api.getSession({ headers: bogusHeaders })).toBeNull();

      const token = "session-token-u-human";
      const now = Math.floor(Date.now() / 1000);
      const expiresAt = now + 7 * 24 * 60 * 60;
      db.prepare(
        "INSERT INTO sessions (id, user_id, token, expires_at, ip_address, user_agent, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
      ).run("session-u-human", "u-human", token, expiresAt, "203.0.113.7", "vitest", now, now);

      const headers = new Headers({
        cookie: `${SESSION_COOKIE}=${await signedCookieValue(token)}`,
      });
      const result = await auth.api.getSession({ headers });
      expect(result).not.toBeNull();
      expect(result!.session).toMatchObject({
        id: "session-u-human",
        userId: "u-human",
        token,
        ipAddress: "203.0.113.7",
        userAgent: "vitest",
      });
      expect(result!.session.expiresAt.getTime()).toBe(expiresAt * 1000);
      expect(result!.user).toMatchObject({
        id: "u-human",
        name: "Human Tester",
        email: "human@example.org",
        emailVerified: false,
        role: "user",
      });
    } finally {
      db.close();
    }
  });

  it("serves the Better Auth session route in OAuth mode", async () => {
    const { env, db } = oauthFixture();
    try {
      const response = await app.request(
        "https://wikilean.example/api/auth/get-session",
        { headers: new Headers() },
        env,
      );
      expect(response.status).toBe(200);
      expect(response.headers.get("content-type")).toBe("application/json");
      expect(await response.json()).toBeNull();
    } finally {
      db.close();
    }
  });

  it("persists social sign-in PKCE state through Drizzle", async () => {
    const { env, db } = oauthFixture();
    try {
      const response = await app.request(
        "https://wikilean.example/api/auth/sign-in/social",
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ provider: "github", callbackURL: "/" }),
        },
        env,
      );

      expect(response.status).toBe(200);
      expect(response.headers.get("content-type")).toBe("application/json");
      const body = (await response.json()) as { redirect: boolean; url: string };
      expect(body.redirect).toBe(true);
      expect(response.headers.get("location")).toBe(body.url);

      const authorizationURL = new URL(body.url);
      expect(authorizationURL.origin).toBe("https://github.com");
      expect(authorizationURL.pathname).toBe("/login/oauth/authorize");
      const state = authorizationURL.searchParams.get("state");
      expect(state).toMatch(/^[A-Za-z0-9_-]{32}$/);

      const cookies = parseSetCookieHeader(response.headers.get("set-cookie") ?? "");
      const stateCookie = cookies.get(STATE_COOKIE);
      expect(stateCookie).toMatchObject({
        secure: true,
        httponly: true,
        samesite: "lax",
        path: "/",
      });
      const signedState = stateCookie!.value;
      const signatureStart = signedState.lastIndexOf(".");
      const cookieState = signedState.slice(0, signatureStart);
      const signature = signedState.slice(signatureStart + 1);
      expect(cookieState).toBe(state);
      expect(signature).toBe(await makeSignature(cookieState, AUTH_SECRET));

      const row = db
        .prepare("SELECT identifier, value FROM verifications WHERE identifier = ?")
        .get(`auth-state:${state}`) as { identifier: string; value: string } | undefined;
      expect(row).toBeDefined();
      expect(row!.identifier).toBe(`auth-state:${state}`);
      const verification = JSON.parse(row!.value) as {
        callbackURL: string;
        codeVerifier: string;
        oauthState: string;
      };
      expect(verification).toMatchObject({ callbackURL: "/", oauthState: state });
      expect(verification.codeVerifier).toMatch(/^[A-Za-z0-9_-]{128}$/);

      const challengeBytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verification.codeVerifier));
      expect(authorizationURL.searchParams.get("code_challenge")).toBe(Buffer.from(challengeBytes).toString("base64url"));
      expect(authorizationURL.searchParams.get("code_challenge_method")).toBe("S256");
    } finally {
      db.close();
    }
  });

  it("persists a first GitHub login through the OAuth callback, and none of GitHub's tokens", async () => {
    const { env, db } = oauthFixture();
    try {
      const accessToken = "gho_test_access_token";
      const refreshToken = "ghr_test_refresh_token";
      const {
        response: callbackResponse,
        requestURLs,
        startedAt: callbackStartedAt,
        finishedAt: callbackFinishedAt,
      } = await gitHubSignIn(env, db, { access: accessToken, refresh: refreshToken });

      expect(callbackResponse.status).toBe(302);
      expect(callbackResponse.headers.get("location")).toBe("/");
      expect(requestURLs).toEqual([
        "https://github.com/login/oauth/access_token",
        "https://api.github.com/user",
        "https://api.github.com/user/emails",
      ]);

      const user = db
        .prepare(
          "SELECT id, name, email, email_verified, image, role, created_at, updated_at FROM users WHERE email = ?",
        )
        .get("octo@example.org") as
        | {
            id: string;
            name: string;
            email: string;
            email_verified: number;
            image: string;
            role: string;
            created_at: number;
            updated_at: number;
          }
        | undefined;
      expect(user).toBeDefined();
      expect(user).toMatchObject({
        name: "Octo Tester",
        email: "octo@example.org",
        email_verified: 1,
        image: "https://avatars.example/octo-tester.png",
        role: "user",
      });
      expect(user!.id).toMatch(/^[A-Za-z0-9_-]{32}$/);
      expect(user!.created_at).toBeGreaterThanOrEqual(callbackStartedAt);
      expect(user!.created_at).toBeLessThanOrEqual(callbackFinishedAt);
      expect(user!.updated_at).toBe(user!.created_at);

      const account = db.prepare(`SELECT ${ACCOUNT_COLUMNS} FROM accounts WHERE provider_id = ?`).get("github") as
        | AccountRow
        | undefined;
      expect(account).toBeDefined();
      // The account names the person and keeps none of GitHub's tokens, nor
      // when they would have expired (auth.ts NO_OAUTH_TOKENS).
      expect(account).toMatchObject({
        user_id: user!.id,
        account_id: "1234567",
        provider_id: "github",
        ...NO_TOKENS,
        scope: "read:user,user:email",
      });
      expect(account!.id).toMatch(/^[A-Za-z0-9_-]{32}$/);
      expect(account!.created_at).toBeGreaterThanOrEqual(callbackStartedAt);
      expect(account!.created_at).toBeLessThanOrEqual(callbackFinishedAt);
      expect(account!.updated_at).toBe(account!.created_at);
      // Nor does any other table.
      expect(cellsHolding(db, [accessToken, refreshToken])).toEqual([]);

      const session = db
        .prepare(
          "SELECT id, user_id, token, expires_at, user_agent, created_at, updated_at FROM sessions WHERE user_id = ?",
        )
        .get(user!.id) as
        | {
            id: string;
            user_id: string;
            token: string;
            expires_at: number;
            user_agent: string;
            created_at: number;
            updated_at: number;
          }
        | undefined;
      expect(session).toBeDefined();
      expect(session).toMatchObject({ user_id: user!.id, user_agent: "oauth-callback-test" });
      expect(session!.id).toMatch(/^[A-Za-z0-9_-]{32}$/);
      expect(session!.token).toMatch(/^[A-Za-z0-9_-]{32}$/);
      expect(session!.created_at).toBeGreaterThanOrEqual(callbackStartedAt);
      expect(session!.created_at).toBeLessThanOrEqual(callbackFinishedAt);
      expect(session!.updated_at).toBe(session!.created_at);
      const sevenDays = 7 * 24 * 60 * 60;
      expect(session!.expires_at).toBeGreaterThanOrEqual(callbackStartedAt + sevenDays);
      expect(session!.expires_at).toBeLessThanOrEqual(callbackFinishedAt + sevenDays);

      const callbackCookies = parseSetCookieHeader(callbackResponse.headers.get("set-cookie") ?? "");
      const sessionCookie = callbackCookies.get(SESSION_COOKIE);
      expect(sessionCookie).toMatchObject({
        secure: true,
        httponly: true,
        samesite: "lax",
        path: "/",
      });
      expect(sessionCookie!.value).toBe(`${session!.token}.${await makeSignature(session!.token, AUTH_SECRET)}`);
    } finally {
      db.close();
    }
  });

  it("keeps no GitHub token on a later sign-in either, and clears one a row kept from before", async () => {
    const { env, db } = oauthFixture();
    try {
      const first = await gitHubSignIn(env, db, { access: "gho_first_access_token", refresh: "ghr_first_refresh_token" });
      expect(first.response.status).toBe(302);
      const user = db.prepare("SELECT id FROM users WHERE email = ?").get("octo@example.org") as { id: string } | undefined;
      expect(user).toBeDefined();
      const created = db.prepare(`SELECT ${ACCOUNT_COLUMNS} FROM accounts WHERE provider_id = ?`).get("github") as
        | AccountRow
        | undefined;
      expect(created).toMatchObject(NO_TOKENS);

      // The row as a sign-in from before NO_OAUTH_TOKENS left it: GitHub's tokens
      // and their expiry times stored, last written an hour ago.
      const hourAgo = first.startedAt - 3600;
      db.prepare(
        "UPDATE accounts SET access_token = ?, refresh_token = ?, id_token = ?, access_token_expires_at = ?, refresh_token_expires_at = ?, updated_at = ? WHERE id = ?",
      ).run("gho_kept_from_before", "ghr_kept_from_before", "id_kept_from_before", hourAgo + 3600, hourAgo + 7200, hourAgo, created!.id);
      // (The probe the test ends with finds a token where there is one.)
      expect(cellsHolding(db, ["gho_kept_from_before", "id_kept_from_before"])).toEqual(["accounts.access_token", "accounts.id_token"]);

      // The same person signs in again, and better-auth updates their account row.
      const second = await gitHubSignIn(env, db, { access: "gho_second_access_token", refresh: "ghr_second_refresh_token" });
      expect(second.response.status).toBe(302);
      expect(second.response.headers.get("location")).toBe("/");
      expect(second.requestURLs).toEqual([
        "https://github.com/login/oauth/access_token",
        "https://api.github.com/user",
        "https://api.github.com/user/emails",
      ]);
      expect(db.prepare("SELECT id FROM users WHERE email = ?").all("octo@example.org")).toEqual([{ id: user!.id }]);
      const rows = db.prepare(`SELECT ${ACCOUNT_COLUMNS} FROM accounts`).all() as unknown as AccountRow[];
      expect(rows).toHaveLength(1);
      expect(rows[0]).toMatchObject({
        id: created!.id,
        user_id: user!.id,
        account_id: "1234567",
        provider_id: "github",
        ...NO_TOKENS,
        scope: "read:user,user:email",
        created_at: created!.created_at,
      });
      // It was written by this sign-in, not left alone.
      expect(rows[0].updated_at).toBeGreaterThanOrEqual(second.startedAt);
      expect(rows[0].updated_at).toBeLessThanOrEqual(second.finishedAt);
      expect(db.prepare("SELECT COUNT(*) AS count FROM sessions WHERE user_id = ?").get(user!.id)).toEqual({ count: 2 });
      expect(
        cellsHolding(db, [
          "gho_first_access_token",
          "ghr_first_refresh_token",
          "gho_kept_from_before",
          "ghr_kept_from_before",
          "id_kept_from_before",
          "gho_second_access_token",
          "ghr_second_refresh_token",
        ]),
      ).toEqual([]);
    } finally {
      db.close();
    }
  });

  it("hands no stored token back: better-auth's token routes answer 404 to the session that owns it", async () => {
    const { env, db } = oauthFixture();
    try {
      // A live session of u-human, and the GitHub account row a sign-in from
      // before NO_OAUTH_TOKENS left: a public_repo access token good for another
      // hour, a refresh token and an id token.
      const now = Math.floor(Date.now() / 1000);
      const sessionToken = "session-token-legacy-row";
      db.prepare(
        "INSERT INTO sessions (id, user_id, token, expires_at, ip_address, user_agent, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
      ).run("session-legacy-row", "u-human", sessionToken, now + 3600, "203.0.113.7", "vitest", now, now);
      db.prepare(`INSERT INTO accounts (${ACCOUNT_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)`).run(
        "acc-legacy",
        "u-human",
        "4242",
        "github",
        "gho_legacy_public_repo_token",
        "ghr_legacy_refresh_token",
        "id_legacy_token",
        now + 3600,
        now + 7200,
        "read:user,public_repo",
        now - 86400,
        now - 86400,
      );
      const stored = ["gho_legacy_public_repo_token", "ghr_legacy_refresh_token", "id_legacy_token"];
      const rowBefore = db.prepare(`SELECT ${ACCOUNT_COLUMNS} FROM accounts`).all();
      const headers = {
        cookie: `${SESSION_COOKIE}=${await signedCookieValue(sessionToken)}`,
        origin: "https://wikilean.example",
      };

      // The routes by better-auth's own names for them, so a rename upstream fails
      // here rather than leaving disabledPaths naming a path nothing serves.
      const auth = makeAuth(env);
      const routes = {
        getAccessToken: auth.api.getAccessToken.path,
        refreshToken: auth.api.refreshToken.path,
        accountInfo: auth.api.accountInfo.path,
      };
      expect(routes).toEqual({
        getAccessToken: "/get-access-token",
        refreshToken: "/refresh-token",
        accountInfo: "/account-info",
      });

      const fetched: string[] = [];
      const answers: Array<{ route: string; status: number; body: string }> = [];
      const blockedFetch = globalThis.fetch;
      globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const request = input instanceof Request ? input : new Request(input, init);
        fetched.push(`${request.method} ${request.url}`);
        throw new Error(`unexpected network fetch in token-route test: ${request.method} ${request.url}`);
      }) as typeof fetch;
      try {
        // The session is live: better-auth lists its account, the token fields
        // left out, so a 404 below is a route switched off, not a session refused.
        const listed = await app.request("https://wikilean.example/api/auth/list-accounts", { headers }, env);
        expect(listed.status).toBe(200);
        const listedBody = await listed.text();
        expect(JSON.parse(listedBody)).toEqual([
          expect.objectContaining({ id: "acc-legacy", providerId: "github", accountId: "4242" }),
        ]);
        expect(stored.filter((token) => listedBody.includes(token))).toEqual([]);

        const withJson = { ...headers, "content-type": "application/json" };
        const post = (): RequestInit => ({ method: "POST", headers: withJson, body: JSON.stringify({ accountId: "acc-legacy" }) });
        const asked: Array<[string, RequestInit]> = [
          [routes.getAccessToken, post()],
          [routes.refreshToken, post()],
          [`${routes.accountInfo}?accountId=acc-legacy`, { headers }],
          ...SPELLINGS.map((spell): [string, RequestInit] => [spell(routes.getAccessToken), post()]),
        ];
        for (const [route, init] of asked) {
          const response = await app.request(`https://wikilean.example/api/auth${route}`, init, env);
          answers.push({ route, status: response.status, body: await response.text() });
        }
      } finally {
        globalThis.fetch = blockedFetch;
      }
      expect({ answers, fetched }).toEqual({
        answers: [
          { route: "/get-access-token", status: 404, body: "Not Found" },
          { route: "/refresh-token", status: 404, body: "Not Found" },
          { route: "/account-info?accountId=acc-legacy", status: 404, body: "Not Found" },
          // Nor does another spelling of a route reach it.
          ...["/get-access-token/", "/GET-ACCESS-TOKEN", "/get%2Daccess-token", "//get-access-token"].map((route) => ({
            route,
            status: 404,
            body: expect.not.stringMatching(/gho_|ghr_|id_legacy/),
          })),
        ],
        // Nothing went to GitHub with a stored token.
        fetched: [],
      });
      expect(db.prepare(`SELECT ${ACCOUNT_COLUMNS} FROM accounts`).all()).toEqual(rowBefore);
    } finally {
      db.close();
    }
  });
});
