// WikiLean @[wikidata] review tool.
//
// A logged-in reviewer pastes a PR (owner/repo/number); the page fetches the
// PR's `@[wikidata Q…]` tags + any existing inline review comments from GitHub
// (via the Worker, server-side) and renders each tagged declaration with the
// comments underneath and a decision/notes form. Submitting posts the decision
// as inline review comments on GitHub.
//
// The PR's CURRENT diff is the single source of reviewable tags. A tag that
// carries review artifacts (crossref/wikilean-review comments, pasted reviews)
// but no longer has an added line in the diff — trimmed off the branch by a
// settle — renders as an explicit non-reviewable "removed from this PR" card,
// and pending decisions on it are never counted, copied, or submitted
// (PR #41139: a since-trimmed Q91050456 collected a maintainer reject — a
// wasted review this layer now prevents).
//
// This module is DETERMINISTIC end to end — plain fetch/parse/post, no LLM.
//
// Increment 1 (this file): read-only — `GET /review` page + `GET /api/review/...`
// JSON (diff tags + existing comments). Posting (`POST /api/review/...`) and the
// OAuth `public_repo` scope land in increment 2.

import type { Context, Hono } from "hono";
import { getCookie, setCookie, deleteCookie } from "hono/cookie";
import { limiterIp, MAX_JSON_BODY_BYTES, readJsonCapped } from "./security.js";
import type { Env } from "./env.js";
import { getUser, internalReturnPath } from "./auth.js";

const GH_API = "https://api.github.com";
const UA = "WikiLean-review/0.1 (+https://wikilean.jackmccarthy.org)";

// ---- dedicated review-posting OAuth (separate app from the wiki login) ----
// A reviewer who wants in-app posting clicks "Connect GitHub"; we run a classic
// OAuth flow against the REVIEW_GITHUB_* app (scope public_repo) and stash the
// token server-side in KV keyed by an opaque cookie id. Kept entirely off the
// identity-only wiki login (auth.ts), so article editors never see repo-write.
const REVIEW_COOKIE = "wl_review_gh"; // opaque session id → KV token
const REVIEW_STATE_COOKIE = "wl_review_oauth"; // CSRF state for the OAuth round-trip
const REVIEW_TOK_TTL = 60 * 60 * 12; // 12h
const GH_OAUTH_AUTHORIZE = "https://github.com/login/oauth/authorize";
const GH_OAUTH_TOKEN = "https://github.com/login/oauth/access_token";

function reviewBaseUrl(c: Ctx): string {
  return (c.env.BETTER_AUTH_URL || new URL(c.req.url).origin).replace(/\/$/, "");
}

// A connected reviewer's stashed GitHub credentials. The review app is a GitHub
// App: user access tokens may expire (~8h) and carry a refresh token (~6mo). A
// plain OAuth app instead returns a long-lived token (refresh_token/expires_at
// absent) — both shapes are handled, so swapping the app type needs no migration.
type ReviewTok = { token?: string; login?: string | null; refresh_token?: string; expires_at?: number };

// Exchange a `code` (callback) or a `refresh_token` for a user access token.
// SAME endpoint for OAuth apps and GitHub Apps — a GitHub App additionally returns
// refresh_token + expires_in when "expire user authorization tokens" is on. {} on fail.
async function ghTokenExchange(c: Ctx, params: Record<string, string>): Promise<ReviewTok> {
  try {
    const r = await fetch(GH_OAUTH_TOKEN, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json", "User-Agent": UA },
      body: JSON.stringify({
        client_id: c.env.REVIEW_GITHUB_CLIENT_ID,
        client_secret: c.env.REVIEW_GITHUB_CLIENT_SECRET,
        ...params,
      }),
    });
    const d = (await r.json()) as { access_token?: string; refresh_token?: string; expires_in?: number };
    if (!d.access_token) return {};
    return {
      token: d.access_token,
      refresh_token: d.refresh_token,
      expires_at: d.expires_in ? Date.now() + d.expires_in * 1000 : undefined,
    };
  } catch {
    return {};
  }
}

// Where reviewer GitHub tokens are stashed: the REVIEW_TOKENS namespace when it
// is bound, else RENDER_CACHE. A namespace of their own keeps them out of the
// cache the nightly host rewrites, but it is not access isolation: Cloudflare
// grants KV access per account, so any credential that can write RENDER_CACHE
// (the nightly host's `wrangler login` included) can read REVIEW_TOKENS too.
// REVIEW_TOKEN_KEY is the protection at rest (sealReviewTok below).
export function reviewTokenStore(env: Pick<Env, "REVIEW_TOKENS" | "RENDER_CACHE">): KVNamespace {
  return env.REVIEW_TOKENS ?? env.RENDER_CACHE;
}

// Plaintext record under the cookie id itself: the only form without
// REVIEW_TOKEN_KEY, and the form written before the key existed.
const plainTokKey = (id: string) => `reviewtok:${id}`;

const enc = new TextEncoder();
const SEALED_VALUE_PREFIX = "rt1.";
const MIN_REVIEW_TOKEN_KEY_CHARS = 32;

function b64url(bytes: Uint8Array): string {
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromB64url(text: string): Uint8Array {
  const bin = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

// The AES-256-GCM key, derived (HKDF-SHA-256) from the REVIEW_TOKEN_KEY secret,
// or null when the secret is unset. A secret under 32 characters is refused.
async function reviewSealKey(env: Pick<Env, "REVIEW_TOKEN_KEY">): Promise<CryptoKey | null> {
  const secret = env.REVIEW_TOKEN_KEY;
  if (!secret) return null;
  if (secret.length < MIN_REVIEW_TOKEN_KEY_CHARS) {
    throw new Error(`REVIEW_TOKEN_KEY must be at least ${MIN_REVIEW_TOKEN_KEY_CHARS} characters`);
  }
  const material = await crypto.subtle.importKey("raw", enc.encode(secret), "HKDF", false, ["deriveKey"]);
  return crypto.subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: new Uint8Array(0), info: enc.encode("wikilean/review-token/aes-gcm/v1") },
    material,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

// Sealed records live under a digest of the cookie id, so listing the
// namespace reveals no live cookie value.
async function sealedTokKey(id: string): Promise<string> {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(id)));
  return `reviewtok:s1:${[...digest].map((b) => b.toString(16).padStart(2, "0")).join("")}`;
}

// AES-GCM with a fresh 96-bit IV; the cookie id is the additional data, so a
// sealed value copied to another session's key does not open.
async function sealReviewTok(key: CryptoKey, id: string, json: string): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(
    await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc.encode(plainTokKey(id)) }, key, enc.encode(json)),
  );
  return `${SEALED_VALUE_PREFIX}${b64url(iv)}.${b64url(ct)}`;
}

// The JSON a sealed value holds, or null when it does not open (another key,
// another cookie id, or tampering): the reviewer simply reconnects.
async function openReviewTok(key: CryptoKey, id: string, sealed: string): Promise<string | null> {
  if (!sealed.startsWith(SEALED_VALUE_PREFIX)) return null;
  const [iv, ct] = sealed.slice(SEALED_VALUE_PREFIX.length).split(".");
  if (!iv || !ct) return null;
  try {
    const plain = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: fromB64url(iv), additionalData: enc.encode(plainTokKey(id)) },
      key,
      fromB64url(ct),
    );
    return new TextDecoder().decode(plain);
  } catch {
    return null;
  }
}

// Once REVIEW_TOKENS is bound, both forms of a record left in RENDER_CACHE from
// before the binding (plaintext, or sealed when the key came first).
async function deleteRenderCacheCopies(env: Env, id: string): Promise<void> {
  if (!env.REVIEW_TOKENS) return;
  await env.RENDER_CACHE.delete(plainTokKey(id));
  await env.RENDER_CACHE.delete(await sealedTokKey(id));
}

async function putReviewTok(env: Env, id: string, json: string): Promise<void> {
  const store = reviewTokenStore(env);
  const key = await reviewSealKey(env);
  if (key) {
    await store.put(await sealedTokKey(id), await sealReviewTok(key, id, json), { expirationTtl: REVIEW_TOK_TTL });
    await store.delete(plainTokKey(id));
  } else {
    await store.put(plainTokKey(id), json, { expirationTtl: REVIEW_TOK_TTL });
  }
  await deleteRenderCacheCopies(env, id);
}

// A sealed record first (with the key), then a plaintext one; each first in
// reviewTokenStore, then in RENDER_CACHE from before REVIEW_TOKENS was bound.
// With the key set, a record found in any other form or place is re-written
// sealed to reviewTokenStore and its other copies deleted. So neither setting
// the key nor then binding the namespace (docs/SECRETS.md P1, in that order)
// signs anybody out, and neither plaintext nor a RENDER_CACHE copy outlives
// the next read (or the 12 h TTL). A sealed record that does not open (another
// key, another cookie id, tampering) reads as "not connected".
async function readReviewTok(env: Env, id: string): Promise<string | null> {
  const store = reviewTokenStore(env);
  const key = await reviewSealKey(env);
  if (key) {
    const sealedKey = await sealedTokKey(id);
    const sealed = await store.get(sealedKey);
    if (sealed !== null) return openReviewTok(key, id, sealed);
    const cached = env.REVIEW_TOKENS ? await env.RENDER_CACHE.get(sealedKey) : null;
    if (cached !== null) {
      const opened = await openReviewTok(key, id, cached);
      if (opened !== null) await putReviewTok(env, id, opened);
      return opened;
    }
  }
  let plain = await store.get(plainTokKey(id));
  if (plain === null && env.REVIEW_TOKENS) plain = await env.RENDER_CACHE.get(plainTokKey(id));
  if (plain !== null && key) await putReviewTok(env, id, plain);
  return plain;
}

async function writeReviewTok(env: Env, id: string, tok: ReviewTok): Promise<void> {
  await putReviewTok(env, id, JSON.stringify(tok));
}

async function deleteReviewTok(env: Env, id: string): Promise<void> {
  const store = reviewTokenStore(env);
  await store.delete(plainTokKey(id));
  await store.delete(await sealedTokKey(id));
  await deleteRenderCacheCopies(env, id);
}

// The connected reviewer's GitHub token + login, from the cookie→KV mapping. If
// the (GitHub App) access token is at/near expiry and we hold a refresh token,
// transparently mint a fresh one and re-stash on a rolling TTL so an active
// reviewer never has to re-connect mid-session.
async function reviewToken(c: Ctx): Promise<ReviewTok> {
  const id = getCookie(c, REVIEW_COOKIE);
  if (!id) return {};
  const raw = await readReviewTok(c.env, id);
  if (!raw) return {};
  let tok: ReviewTok;
  try {
    tok = JSON.parse(raw) as ReviewTok;
  } catch {
    return {};
  }
  if (tok.refresh_token && tok.expires_at && Date.now() > tok.expires_at - 60_000) {
    const fresh = await ghTokenExchange(c, { grant_type: "refresh_token", refresh_token: tok.refresh_token });
    if (fresh.token) {
      tok = { token: fresh.token, login: tok.login, refresh_token: fresh.refresh_token ?? tok.refresh_token, expires_at: fresh.expires_at };
      await writeReviewTok(c.env, id, tok);
    }
  }
  return tok;
}

type Ctx = Context<{ Bindings: Env }>;

// ---- GitHub fetch helpers (server-side; optional token for rate limits) ----

function ghHeaders(token?: string, accept = "application/vnd.github+json"): Record<string, string> {
  const h: Record<string, string> = { "User-Agent": UA, Accept: accept };
  if (token) h.Authorization = `Bearer ${token}`;
  return h;
}

// The authenticated user's GitHub login (for per-author idempotency). Null if
// unauthenticated or the call fails.
async function ghLogin(token: string | undefined): Promise<string | null> {
  if (!token) return null;
  try {
    const r = await fetch(`${GH_API}/user`, { headers: ghHeaders(token) });
    if (!r.ok) return null;
    const d = (await r.json()) as { login?: string };
    return d.login ?? null;
  } catch {
    return null;
  }
}

// What one load of a PR may ask of GitHub, whoever's token pays for it, so that
// a pull request's size, or anything its author or commenters write, cannot
// make a load cost more:
// - the pull request and its diff (2 calls);
// - each list (review comments, issue comments): MAX_LIST_PAGES pages of 100;
// - reactions: of MAX_REACTION_LISTS reacted crossref comments (the shown tags'
//   first), MAX_REACTION_PAGES page each;
// - POST /markdown: MAX_MARKDOWN_CALLS bodies, of the MAX_MARKDOWN_BODIES looked
//   up in the KV cache first (a cached body costs no call); the rest are shown as
//   escaped text until a later load has rendered them;
// - file contents: MAX_FILE_FETCHES files, a 404 cached too (FILE_MISS_TTL);
//   past that, a declaration is shown as its diff lines.
// MAX_GITHUB_CALLS is their sum, and every call of a load is counted against it
// (GitHubLoad), so no load makes more. The page also shows at most MAX_TAGS tags
// and MAX_REMOVED_TAGS removed ones, which bounds the Wikidata and Wikipedia
// lookups and the KV operations that go with them. A tagging batch is 10 tags
// (bot/pool.py BATCH_SIZE; earlier ones held about 20), on PRs of a few dozen
// comments, about a dozen of them reacted (#41139, #42608): inside every cap.
// GITHUB_CONCURRENCY bounds the calls in flight.
export const MAX_LIST_PAGES = 3;
export const MAX_REACTION_LISTS = 20;
export const MAX_REACTION_PAGES = 1;
export const MAX_MARKDOWN_CALLS = 20;
export const MAX_MARKDOWN_BODIES = 100;
export const MAX_FILE_FETCHES = 20;
export const MAX_TAGS = 50;
export const MAX_REMOVED_TAGS = 30;
export const MAX_GITHUB_CALLS =
  2 + 2 * MAX_LIST_PAGES + MAX_REACTION_LISTS * MAX_REACTION_PAGES + MAX_MARKDOWN_CALLS + MAX_FILE_FETCHES;
const FILE_MISS_TTL = 10 * 60;
const GITHUB_CONCURRENCY = 6;

// One load's GitHub calls: the token they carry and how many of MAX_GITHUB_CALLS
// are left. Once none are, ghFetch makes no call and records that the load was
// cut short. The caps above already add up to MAX_GITHUB_CALLS, so this is the
// backstop for a call a later change adds without a cap of its own. (Exported,
// with ghPaginate, for test/review.test.ts.)
export interface GitHubLoad {
  token: string | undefined;
  left: number;
  cut: boolean;
}

export function gitHubLoad(token: string | undefined): GitHubLoad {
  return { token, left: MAX_GITHUB_CALLS, cut: false };
}

// A GitHub call counted against the load, or null when the load has none left.
async function ghFetch(
  load: GitHubLoad,
  url: string,
  accept?: string,
  init: { method?: string; body?: string; headers?: Record<string, string> } = {},
): Promise<Response | null> {
  if (load.left <= 0) {
    load.cut = true;
    return null;
  }
  load.left--;
  return fetch(url, { ...init, headers: { ...ghHeaders(load.token, accept), ...init.headers } });
}

async function ghJson<T>(load: GitHubLoad, url: string): Promise<T> {
  const r = await ghFetch(load, url);
  if (!r) throw new Error(`no GitHub calls left for ${url}`);
  if (!r.ok) throw new Error(`GitHub ${r.status} for ${url}: ${(await r.text()).slice(0, 200)}`);
  return r.json() as Promise<T>;
}

// Paginate a GitHub list endpoint, following rel="next" Link headers on the API's
// own origin only (the token goes nowhere else), for at most `maxPages` pages.
// `complete` is false when a next page was left unread.
export async function ghPaginate<T>(
  load: GitHubLoad,
  url: string,
  maxPages = MAX_LIST_PAGES,
): Promise<{ items: T[]; complete: boolean }> {
  const items: T[] = [];
  let next: string | null = `${url}${url.includes("?") ? "&" : "?"}per_page=100`;
  for (let page = 0; next !== null; page++) {
    if (page >= maxPages) return { items, complete: false };
    const r: Response | null = await ghFetch(load, next);
    if (!r) return { items, complete: false };
    if (!r.ok) throw new Error(`GitHub ${r.status} for ${next}`);
    items.push(...((await r.json()) as T[]));
    const link: string = r.headers.get("Link") || "";
    const m: RegExpMatchArray | null = link.match(/<([^>]+)>;\s*rel="next"/);
    if (m && !m[1].startsWith(`${GH_API}/`)) return { items, complete: false };
    next = m ? m[1] : null;
  }
  return { items, complete: true };
}

// ---- diff parsing: find every +@[wikidata Q…] line + its hunk context ----

const WIKIDATA_RE = /wikidata\s+(Q\d+)/;

export interface DeclTag {
  qid: string;
  file: string;
  line: number; // 1-based new-file line of the attribute
  hunk: string[]; // a few source lines starting at the tag (for display)
}

// git's C-quoted path form (quote.c): a path holding a '"', a '\', a control
// character or (core.quotePath, on by default) any byte over 0x7f is written in
// double quotes, with \" \\ \a \b \t \n \v \f \r and three-digit octal escapes.
// Returns the path itself, its bytes decoded as UTF-8, or null when `quoted` is
// not one quoted string (unquote_c_style's errors); anything after the closing
// quote is ignored.
const C_ESCAPES: ReadonlyMap<string, number> = new Map([
  ['"', 0x22], ["\\", 0x5c], ["a", 0x07], ["b", 0x08], ["t", 0x09], ["n", 0x0a], ["v", 0x0b], ["f", 0x0c], ["r", 0x0d],
]);

export function unquoteGitPath(quoted: string): string | null {
  if (!quoted.startsWith('"')) return null;
  const bytes: number[] = [];
  for (let i = 1; i < quoted.length; ) {
    const ch = quoted[i];
    if (ch === '"') return new TextDecoder().decode(new Uint8Array(bytes));
    if (ch !== "\\") {
      // A character git left as it is (a non-ASCII one only when core.quotePath is off).
      const char = String.fromCodePoint(quoted.codePointAt(i)!);
      bytes.push(...enc.encode(char));
      i += char.length;
      continue;
    }
    const escape = quoted[i + 1];
    const named = escape === undefined ? undefined : C_ESCAPES.get(escape);
    if (named !== undefined) {
      bytes.push(named);
      i += 2;
    } else if (/^[0-3][0-7]{2}$/.test(quoted.slice(i + 1, i + 4))) {
      bytes.push(parseInt(quoted.slice(i + 1, i + 4), 8));
      i += 4;
    } else {
      return null;
    }
  }
  return null; // no closing quote
}

// The path a "+++ " header line names, without its "b/" prefix: the quoted form
// decoded (unquoteGitPath), the bare form up to the tab git appends after a name
// holding a space. A bare name never holds a tab (git would have quoted it).
export function diffHeaderPath(header: string): string {
  const quoted = header.startsWith('"') ? unquoteGitPath(header) : null;
  const path = quoted ?? header.split("\t")[0];
  return path.replace(/^b\//, "");
}

// A hunk header's ranges, "@@ -a[,b] +c[,d] @@": b old lines and d new lines
// follow, starting at new-file line c (a count left out is 1).
const HUNK_RE = /^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

// What a line inside a hunk is: "+" added, "-" removed, " " context (an empty
// line too, as patch(1) reads it), "\" git's "No newline at end of file";
// anything else is not a hunk line at all.
function hunkLineKind(ln: string): "added" | "removed" | "context" | "marker" | null {
  if (ln === "" || ln[0] === " ") return "context";
  if (ln[0] === "+") return "added";
  if (ln[0] === "-") return "removed";
  if (ln[0] === "\\") return "marker";
  return null;
}

// Parse a unified diff (git's form, which GitHub's diff media type sends) and,
// for each added line containing `wikidata Q…`, record its qid, file and
// new-file line, plus the next few added/context lines of its hunk as a display
// hunk. Each hunk is read for exactly the line counts its "@@" header gives, so
// every line inside it is the file's content, whatever it begins with: a file is
// named only by a "+++ " line outside any hunk, right after the "--- " line of
// the same header. (Taking every "+++ " line as a header let an added line
// beginning "++ " name any file it liked.) A line inside a hunk that is no hunk
// line ends the hunk early; git never writes one.
export function parseWikidataTags(diff: string): DeclTag[] {
  const tags: DeclTag[] = [];
  const lines = diff.split("\n");
  let file = "";
  let oldLeft = 0; // lines of the current hunk still to come, old side
  let newLeft = 0; // and new side
  let newLine = 0; // the new-file line of the next added or context line
  let afterOldHeader = false; // the line before was a file header's "--- " line
  for (let i = 0; i < lines.length; i++) {
    const ln = lines[i];
    if (oldLeft > 0 || newLeft > 0) {
      const kind = hunkLineKind(ln);
      if (kind === "added") {
        const content = ln.slice(1);
        const m = content.match(WIKIDATA_RE);
        if (m) {
          // Display hunk: this line + up to 7 following added/context lines of the hunk.
          const hunk: string[] = [content];
          let more = newLeft - 1;
          for (let j = i + 1; j < lines.length && hunk.length < 8 && more > 0; j++, more--) {
            const nx = lines[j];
            const nk = hunkLineKind(nx);
            if (nk === "added" || (nk === "context" && nx !== "")) hunk.push(nx.slice(1));
            else break;
          }
          tags.push({ qid: m[1], file, line: newLine, hunk });
        }
        newLeft = Math.max(0, newLeft - 1);
        newLine++;
        continue;
      }
      if (kind === "removed") {
        oldLeft = Math.max(0, oldLeft - 1);
        continue;
      }
      if (kind === "context") {
        oldLeft = Math.max(0, oldLeft - 1);
        newLeft = Math.max(0, newLeft - 1);
        newLine++;
        continue;
      }
      if (kind === "marker") continue;
      oldLeft = newLeft = 0; // not a hunk line: the hunk is over, read it as a header
    }
    const hunk = HUNK_RE.exec(ln);
    if (hunk) {
      oldLeft = hunk[1] === undefined ? 1 : parseInt(hunk[1], 10);
      newLine = parseInt(hunk[2], 10);
      newLeft = hunk[3] === undefined ? 1 : parseInt(hunk[3], 10);
      afterOldHeader = false;
      continue;
    }
    if (ln.startsWith("+++ ") && afterOldHeader) file = diffHeaderPath(ln.slice(4));
    else if (ln.startsWith("diff --git ")) file = "";
    afterOldHeader = ln.startsWith("--- ");
  }
  return tags;
}

// ---- existing inline review comments, grouped by path:line ----

interface GhReviewComment {
  id: number;
  path: string;
  line: number | null;
  original_line: number | null;
  start_line: number | null; // multi-line comments (e.g. crossref's start_line=tag, line=tag+1)
  original_start_line: number | null;
  body: string;
  user: { login: string } | null;
  html_url: string;
  created_at: string;
  reactions?: { "+1"?: number; "-1"?: number }; // free summary on the list payload
}

interface GhReaction {
  content: string; // "+1" | "-1" | laugh | confused | heart | hooray | rocket | eyes
  user: { login: string } | null;
  created_at: string;
}

// A 👍/👎 reaction on the crossref per-tag comment = approve/reject by the reactor.
export interface ReactionVerdict {
  user: string;
  verdict: "approve" | "reject";
  created_at: string;
}

export interface ReviewComment {
  id: number;
  user: string;
  body: string;
  bodyHtml: string | null; // GitHub-rendered (sanitized) markdown, or null on fallback
  html_url: string;
  created_at: string;
  reactionVerdicts?: ReactionVerdict[]; // 👍/👎 on this comment (crossref per-tag comments only)
}

async function sha256Hex(s: string): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, "0")).join("");
}

// Render comment bodies to HTML via GitHub's own /markdown (GFM) endpoint, so
// they match GitHub exactly AND are sanitized by GitHub (safe to inject — public
// PR comments are untrusted). Cached in KV by a hash of the repository (in
// lowercase, as GitHub compares names) and the text; null on failure, and past
// one load's caps (MAX_MARKDOWN_BODIES looked up, MAX_MARKDOWN_CALLS rendered by
// GitHub, each counted as it starts), when the caller falls back to escaped
// plaintext.
function markdownRenderer(
  repoFull: string,
  load: GitHubLoad,
  env: Env,
): (text: string) => Promise<string | null> {
  let bodies = MAX_MARKDOWN_BODIES;
  let calls = MAX_MARKDOWN_CALLS;
  return async (text) => {
    if (bodies <= 0) return null;
    bodies--;
    try {
      const key = "md:" + (await sha256Hex(repoFull.toLowerCase() + "\n" + text));
      const cached = await env.RENDER_CACHE.get(key);
      if (cached !== null) return cached;
      if (calls <= 0) return null;
      calls--;
      const r = await ghFetch(load, `${GH_API}/markdown`, undefined, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, mode: "gfm", context: repoFull }),
      });
      if (!r || !r.ok) return null;
      const html = await r.text();
      await env.RENDER_CACHE.put(key, html, { expirationTtl: 60 * 60 * 24 * 7 });
      return html;
    } catch {
      return null;
    }
  };
}

function keyOf(path: string, line: number): string {
  return `${path}:${line}`;
}

// ---- removed-tag detection (diff is the sole source of reviewable tags) ----
//
// A tag can be trimmed off the PR branch after review starts (settle
// recycle/cut). Its artifacts stay behind on the PR — the crossref per-tag
// comment posted at batch open, inline wikilean-review comments, pasted
// reviews — while its added line leaves the diff. Those tags must not simply
// vanish from the page (reviewers wonder where their verdict went), and must
// never be reviewable (PR #41139: a since-trimmed Q91050456 collected a
// maintainer reject — a wasted review). This cross-checks the on-PR artifacts
// against the current diff and returns qid → last-known file path ("" when
// only pasted artifacts exist) for every tag that is discussed but gone.
export function collectRemovedQids(
  diffQids: ReadonlySet<string>,
  comments: Array<{ path?: string | null; body?: string | null }>,
  pastedQids: Iterable<string> = [],
): Map<string, string> {
  const out = new Map<string, string>();
  for (const c of comments) {
    for (const m of (c.body ?? "").matchAll(/(?:crossref-bot|wikilean-review):(Q\d+)/g)) {
      const qid = m[1];
      if (diffQids.has(qid)) continue;
      // Comments arrive oldest-first; keep the latest non-empty path so a tag
      // that moved files between settles shows where it last lived.
      if (!out.has(qid) || c.path) out.set(qid, c.path ?? (out.get(qid) || ""));
    }
  }
  for (const q of pastedQids) if (!diffQids.has(q) && !out.has(q)) out.set(q, "");
  return out;
}

// True for a wikilean-review comment that carries only a status (no note) — the
// client drops these (the status shows in the "Existing review" row), so we
// skip rendering their markdown.
function statusOnlyReviewComment(body: string): boolean {
  if (!/wikilean-review:Q/.test(body)) return false;
  const rest = body
    .split("\n")
    .filter((l) => !/^\s*\*\*/.test(l) && !/<sub>/.test(l) && l.trim() !== "")
    .map((l) => l.replace(/^>\s?/, ""))
    .join("\n")
    .trim();
  return rest === "" || rest === "_(no note)_";
}

// Whether the page shows a comment's body rendered, so it is worth a /markdown
// call: not a status-only review comment, and not a crossref per-tag comment,
// which the client drops from the card (the Wikidata pane says the same) and
// reads only for its 👍/👎 reactions.
function bodyShownRendered(body: string): boolean {
  if (statusOnlyReviewComment(body)) return false;
  return !/crossref-bot:Q/.test(body) || /wikilean-review:Q/.test(body);
}

// ---- Wikidata label/description/enwiki + Wikipedia lead (cached) ----

export interface WdInfo {
  label: string | null;
  description: string | null;
  enwikiUrl: string | null;
  enwikiTitle: string | null;
  lead: string | null;
}

const WD_API = "https://www.wikidata.org/w/api.php";

// Batched wbgetentities (50 ids/call) → label, description, enwiki sitelink.
// Per-qid KV cache (7d).
async function fetchWikidata(qids: string[], env: Env): Promise<Map<string, WdInfo>> {
  const out = new Map<string, WdInfo>();
  const missing: string[] = [];
  for (const q of qids) {
    const c = await env.RENDER_CACHE.get(`wd:${q}`);
    if (c !== null) out.set(q, JSON.parse(c) as WdInfo);
    else missing.push(q);
  }
  for (let i = 0; i < missing.length; i += 50) {
    const chunk = missing.slice(i, i + 50);
    const url =
      `${WD_API}?action=wbgetentities&ids=${chunk.join("|")}` +
      `&props=labels|descriptions|sitelinks/urls&languages=en&sitefilter=enwiki&format=json&origin=*`;
    let data: any;
    try {
      const r = await fetch(url, { headers: { "User-Agent": UA } });
      if (!r.ok) continue;
      data = await r.json();
    } catch {
      continue;
    }
    for (const q of chunk) {
      const e = data?.entities?.[q] ?? {};
      const sl = e?.sitelinks?.enwiki ?? {};
      const info: WdInfo = {
        label: e?.labels?.en?.value ?? null,
        description: e?.descriptions?.en?.value ?? null,
        enwikiUrl: sl?.url ?? null,
        enwikiTitle: sl?.title ?? null,
        lead: null,
      };
      out.set(q, info);
      await env.RENDER_CACHE.put(`wd:${q}`, JSON.stringify(info), { expirationTtl: 60 * 60 * 24 * 7 });
    }
  }
  return out;
}

// ---- MathML → Unicode (for rendering Wikipedia math leads cleanly) ----
//
// The Wikipedia REST summary `extract` leaks broken LaTeX for math articles
// (e.g. ":\mathbb {Z} \rightarrow \mathbb {C} }"). Instead we fetch the action
// API's HTML intro, where each formula is a self-contained <math> element with
// full presentation MathML (the glyphs are already Unicode), and render it to
// compact inline Unicode ("χ: ℤ → ℂ", "i² = −1", "∑ₙ₌₁^∞ 1/(n^s)").

const DS_UP: Record<string, string> = { C: "ℂ", H: "ℍ", N: "ℕ", P: "ℙ", Q: "ℚ", R: "ℝ", Z: "ℤ" };
// Map ASCII to blackboard-bold (double-struck), honoring the Letterlike-Symbols
// exceptions (ℂℍℕℙℚℝℤ live outside the Mathematical Alphanumeric block).
function doubleStruck(s: string): string {
  let o = "";
  for (const ch of s) {
    const c = ch.codePointAt(0)!;
    if (DS_UP[ch]) o += DS_UP[ch];
    else if (ch >= "A" && ch <= "Z") o += String.fromCodePoint(0x1d538 + (c - 65));
    else if (ch >= "a" && ch <= "z") o += String.fromCodePoint(0x1d552 + (c - 97));
    else if (ch >= "0" && ch <= "9") o += String.fromCodePoint(0x1d7d8 + (c - 48));
    else o += ch;
  }
  return o;
}
const SUP_MAP: Record<string, string> = { "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹", "+": "⁺", "-": "⁻", "−": "⁻", "=": "⁼", "(": "⁽", ")": "⁾", n: "ⁿ", i: "ⁱ" };
const SUB_MAP: Record<string, string> = { "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉", "+": "₊", "-": "₋", "−": "₋", "=": "₌", "(": "₍", ")": "₎", n: "ₙ", i: "ᵢ", k: "ₖ", a: "ₐ", x: "ₓ", j: "ⱼ", m: "ₘ", s: "ₛ", t: "ₜ", l: "ₗ", p: "ₚ", r: "ᵣ", u: "ᵤ", v: "ᵥ", o: "ₒ", e: "ₑ", h: "ₕ" };
function toScript(s: string, map: Record<string, string>): string | null {
  if (!s) return null;
  let o = "";
  for (const ch of s) {
    if (!map[ch]) return null;
    o += map[ch];
  }
  return o;
}
// Invisible/format chars: soft hyphen, ZWSP/ZWNJ/ZWJ, word joiner, the four
// invisible math operators (function application, invisible times/comma), BOM.
const INVIS = /[­​‌‍⁠⁡⁢⁣⁤﻿]/g;
function decodeEntities(s: string): string {
  return s
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#160;|&nbsp;/g, " ")
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(+n))
    .replace(/&#x([0-9a-fA-F]+);/g, (_, n) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&amp;/g, "&");
}
// Index just past the '>' that ends the tag starting at `lt`, skipping quoted
// attribute values (so a '>' inside alttext="…>…" doesn't terminate the tag).
function tagEnd(s: string, lt: number): number {
  let q = "";
  for (let i = lt + 1; i < s.length; i++) {
    const c = s[i];
    if (q) {
      if (c === q) q = "";
    } else if (c === '"' || c === "'") q = c;
    else if (c === ">") return i + 1;
  }
  return s.length;
}

interface MNode {
  t: string;
  attrs?: string;
  kids?: MNode[];
  text?: string;
}
const SPACED = ["⟺", "⟹", "⟶", "↦", "→", "⇒", "⇔", "≡", "≅", "≈", "≤", "≥", "≠", "∈", "∉", "⊆", "⊂", "⊇", "⊃", "=", "×", "≪", "≫", "<", ">"];

// Render one <math>…</math> element (presentation MathML) to inline Unicode.
export function mathToUnicode(xml: string): string {
  xml = xml
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<annotation(-xml)?\b[\s\S]*?<\/annotation(-xml)?>/g, "");
  let i = 0;
  function children(): MNode[] {
    const kids: MNode[] = [];
    while (i < xml.length) {
      if (xml[i] !== "<") {
        const j = xml.indexOf("<", i);
        const stop = j < 0 ? xml.length : j;
        kids.push({ t: "#text", text: xml.slice(i, stop) });
        i = stop;
        continue;
      }
      const end = tagEnd(xml, i);
      const raw = xml.slice(i + 1, end - 1);
      i = end;
      if (raw[0] === "/") return kids;
      const self = raw.endsWith("/");
      const name = raw.replace(/^\s+/, "").split(/[\s/>]/)[0];
      if (self) {
        kids.push({ t: name, attrs: raw, kids: [] });
        continue;
      }
      kids.push({ t: name, attrs: raw, kids: children() });
    }
    return kids;
  }
  const root = children();
  const wrap = (s: string): string => ((s = s || ""), s.length > 1 ? "(" + s + ")" : s);
  const scr = (s: string, map: Record<string, string>, fb: string): string => {
    s = (s || "").trim();
    const m = toScript(s, map);
    return m !== null ? m : fb + wrap(s);
  };
  function rend(node: MNode): string {
    if (node.t === "#text") return decodeEntities(node.text ?? "").replace(INVIS, "");
    const all = node.kids ?? [];
    // Inter-element whitespace is insignificant in presentation MathML; drop it
    // (so "f⁡(x)" → "f(x)") except inside <mtext>, where spaces are literal.
    const keep = node.t === "mtext" ? all : all.filter((k) => !(k.t === "#text" && !(k.text ?? "").trim()));
    const r = keep.map(rend);
    const e = keep.filter((k) => k.t !== "#text").map((k) => rend(k).trim());
    switch (node.t) {
      case "mi":
      case "mn":
      case "mo":
      case "mtext": {
        let t = keep.map(rend).join("");
        const mv = (node.attrs?.match(/mathvariant="([^"]+)"/) || [])[1];
        if (mv === "double-struck") t = doubleStruck(t);
        return t;
      }
      case "mspace":
        return " ";
      case "msup": {
        const sup = toScript((e[1] || "").trim(), SUP_MAP);
        return (e[0] || "") + (sup !== null ? sup : "^" + wrap(e[1]));
      }
      case "msub": {
        const sub = toScript((e[1] || "").trim(), SUB_MAP);
        return (e[0] || "") + (sub !== null ? sub : "_" + wrap(e[1]));
      }
      case "msubsup":
        return (e[0] || "") + scr(e[1], SUB_MAP, "_") + scr(e[2], SUP_MAP, "^");
      case "munderover":
        return (e[0] || "") + scr(e[1], SUB_MAP, "_") + scr(e[2], SUP_MAP, "^");
      case "munder":
        return (e[0] || "") + "_" + wrap(e[1]);
      case "mover":
        return (e[0] || "") + "^" + wrap(e[1]);
      case "mfrac": {
        // A zero-thickness fraction bar is \binom{n}{k} — render as "n choose k"
        // rather than "(n/k)", which would misleadingly read as division.
        const bar = (node.attrs?.match(/linethickness="([^"]*)"/) || [])[1];
        if (bar !== undefined && /^0/.test(bar)) return wrap(e[0]) + " choose " + wrap(e[1]);
        return wrap(e[0]) + "/" + wrap(e[1]);
      }
      case "msqrt":
        return "√" + wrap(e.join(""));
      case "mroot":
        return (e[1] || "") + "√" + wrap(e[0]);
      default:
        return r.join("");
    }
  }
  let s = root.map(rend).join("").replace(/\s+/g, " ").trim();
  for (const op of SPACED) s = s.split(op).join(" " + op + " ");
  s = s.replace(/([,;:])(?=[^\s)\]])/g, "$1 "); // space after , ; : when crowded
  return s.replace(/\s+/g, " ").trim();
}

// Turn the action API's HTML intro into plain text: take the first paragraphs,
// render each <math> to Unicode, convert prose <sup>/<sub>, drop everything else.
export function htmlLeadToText(html: string): string {
  // Skip empty/structural paragraphs (Wikipedia leads can open with a couple of
  // `mw-empty-elt` <p>s) so "first 2 paragraphs" lands on real content. A
  // formula-only paragraph survives — its MathML glyphs aren't empty after the
  // tag strip.
  const paras = [...html.matchAll(/<p\b[^>]*>([\s\S]*?)<\/p>/g)]
    .map((m) => m[1])
    .filter((p) => decodeEntities(p.replace(/<[^>]+>/g, "")).trim() !== "");
  const body = paras.slice(0, 2).join(" ") || html;
  let out = "";
  let k = 0;
  for (;;) {
    const lt = body.indexOf("<math", k);
    if (lt < 0) {
      out += body.slice(k);
      break;
    }
    out += body.slice(k, lt);
    const close = body.indexOf("</math>", lt);
    if (close < 0) {
      out += body.slice(lt);
      break;
    }
    out += mathToUnicode(body.slice(lt, close + 7));
    k = close + 7;
  }
  const sb = (c: string, map: Record<string, string>): string => {
    const x = decodeEntities(c.replace(/<[^>]+>/g, "")).trim();
    if (/^\[.*\]$/.test(x)) return ""; // footnote/citation marker, e.g. [1] or [note 1]
    const u = toScript(x, map);
    return u !== null ? u : x ? (map === SUP_MAP ? "^" : "_") + (x.length > 1 ? "(" + x + ")" : x) : "";
  };
  out = out
    .replace(/<sup\b[^>]*class="[^"]*reference[^"]*"[^>]*>[\s\S]*?<\/sup>/g, "") // drop citation markers
    .replace(/<sup\b[^>]*>([\s\S]*?)<\/sup>/g, (_, c) => sb(c, SUP_MAP))
    .replace(/<sub\b[^>]*>([\s\S]*?)<\/sub>/g, (_, c) => sb(c, SUB_MAP))
    .replace(/<style\b[\s\S]*?<\/style>/g, "")
    .replace(/<(?:[^>"']|"[^"]*"|'[^']*')*>/g, ""); // quote-aware tag strip
  return decodeEntities(out);
}

// Final tidy + safety net: collapse whitespace and orphaned punctuation, and
// strip any TeX/brace residue that slipped past the MathML renderer.
export function cleanLead(t: string | null): string | null {
  if (!t) return t;
  for (let i = 0; i < 4; i++) {
    t = t.replace(/\{\\(?:display|text)style\s*([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}/g, "$1");
  }
  t = t.replace(/\\[a-zA-Z]+\s*/g, "").replace(/[{}]/g, "");
  return t
    .replace(INVIS, "")
    .replace(/[ \t\n]{2,}/g, " ")
    .replace(/\s+([,.;:)\]])/g, "$1")
    .replace(/([([])\s+/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

// Run async tasks with a bounded concurrency (a worker pool).
async function runPool<T>(items: T[], limit: number, fn: (item: T) => Promise<void>): Promise<void> {
  const queue = [...items];
  const worker = async () => {
    for (let it = queue.shift(); it !== undefined; it = queue.shift()) await fn(it);
  };
  await Promise.all(Array.from({ length: Math.min(limit, queue.length) }, worker));
}

// Wikipedia leads via the action API HTML intro, KV-cached. We render math from
// the MathML the action API embeds — far cleaner than the REST summary
// `extract`, which leaks broken LaTeX for math-heavy articles. Fetched through a
// small worker pool with one retry: firing all titles at once bursts Wikipedia's
// per-IP rate limit, so a cold load of a fresh PR was getting only ~half its
// leads (the rest filled in over later loads as the cache warmed).
async function fetchLeads(titles: string[], env: Env): Promise<Map<string, string>> {
  const out = new Map<string, string>();
  const fetchOne = async (t: string) => {
    const key = `wplead5:${t}`; // bumped from wplead4: — skip empty leading paragraphs
    const cached = await env.RENDER_CACHE.get(key);
    if (cached !== null) {
      out.set(t, cached);
      return;
    }
    const u =
      `https://en.wikipedia.org/w/api.php?action=query&prop=extracts&exintro=1` +
      `&redirects=1&format=json&titles=${encodeURIComponent(t)}`;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const r = await fetch(u, { headers: { "User-Agent": UA } });
        if (!r.ok) {
          if (attempt === 0) {
            await new Promise((res) => setTimeout(res, 300));
            continue;
          }
          return;
        }
        const j = (await r.json()) as { query?: { pages?: Record<string, { extract?: string }> } };
        const page = Object.values(j.query?.pages ?? {})[0];
        const lead = (cleanLead(htmlLeadToText(page?.extract ?? "")) ?? "").slice(0, 1000);
        out.set(t, lead);
        await env.RENDER_CACHE.put(key, lead, { expirationTtl: 60 * 60 * 24 * 7 });
        return;
      } catch {
        if (attempt === 0) await new Promise((res) => setTimeout(res, 300));
      }
    }
  };
  await runPool(titles, 5, fetchOne);
  return out;
}

// ---- full decl-body extraction from the file at the PR head (cached) ----

const TOPLEVEL_PREFIXES = [
  "irreducible_def ",
  "def ", "theorem ", "lemma ", "class ", "structure ", "inductive ", "abbrev ",
  "instance ", "instance:", "example ", "axiom ", "constant ", "opaque ",
  "noncomputable ", "protected ", "private ", "public ", "nonrec ", "mutual ",
  "@[", "attribute ", "/--", "/-!", "/-", "namespace ", "end ", "section",
  "variable ", "open ", "export ", "import ", "notation", "scoped ", "local ",
  "infix", "prefix", "postfix", "syntax", "macro", "elab", "add_decl_doc",
  "initialize ", "builtin_", "#", "--",
];
const BARE_MODIFIERS = new Set(["noncomputable", "private", "protected", "public", "nonrec", "unsafe", "partial"]);

function isTopLevel(line: string): boolean {
  if (!line || line[0] === " " || line[0] === "\t") return false;
  if (line.startsWith("deriving ")) return false;
  return TOPLEVEL_PREFIXES.some((p) => line.startsWith(p));
}

// Given file lines and a qid, return the full declaration slice (docstring +
// attributes + modifiers + signature + body) around its @[wikidata Qxxx] tag.
export function extractDeclBody(lines: string[], qid: string): string | null {
  const pat = new RegExp(`wikidata\\s+${qid}\\b`);
  const idx = lines.findIndex((l) => pat.test(l));
  if (idx < 0) return null;
  // Forward: skip the attribute block + bare-modifier lines to the signature,
  // then walk to the next top-level construct.
  let sig = idx + 1;
  while (sig < lines.length && (lines[sig].trimStart().startsWith("@[") || BARE_MODIFIERS.has(lines[sig].trim()))) sig++;
  let end = sig + 1;
  while (end < lines.length && !isTopLevel(lines[end])) end++;
  while (end > sig + 1 && lines[end - 1].trim() === "") end--;
  // Backward: include the attribute block, interleaved `--` comments, the
  // docstring, and a `variable … in` clause.
  let start = idx;
  while (start > 0) {
    const prev = lines[start - 1].trimStart();
    if (prev.startsWith("@[") || prev.startsWith("-- ") || prev === "--") start--;
    else break;
  }
  if (start > 0 && lines[start - 1].trimEnd().endsWith("-/")) {
    if (lines[start - 1].includes("/--")) start--;
    else {
      let j = start - 1;
      while (j >= 0 && !lines[j].includes("/--")) j--;
      if (j >= 0) start = j;
    }
  }
  if (start > 0 && /^variable\s.*\sin\s*$/.test(lines[start - 1].trimEnd())) start--;
  return lines.slice(start, end).join("\n");
}

const DECL_SIG_RE =
  /^(?:protected\s+|private\s+|noncomputable\s+|public\s+|nonrec\s+|unsafe\s+|partial\s+|scoped\s+|local\s+)*(?:irreducible_def|def|theorem|lemma|class|structure|inductive|abbrev|instance|opaque|axiom)\s+([^\s:({\[]+)/;

// Given file lines and a qid, return the fully-qualified declaration name around
// its @[wikidata Qxxx] tag (e.g. "Module.Projective"), by reading the signature
// line and prepending any enclosing `namespace`s. Used to anchor the Mathlib
// docs link. Null when there is no named signature (e.g. an anonymous instance).
export function extractDeclName(lines: string[], qid: string): string | null {
  const pat = new RegExp(`wikidata\\s+${qid}\\b`);
  const idx = lines.findIndex((l) => pat.test(l));
  if (idx < 0) return null;
  let sig = idx + 1;
  while (sig < lines.length && (lines[sig].trimStart().startsWith("@[") || BARE_MODIFIERS.has(lines[sig].trim()))) sig++;
  const m = (lines[sig] ?? "").match(DECL_SIG_RE);
  if (!m) return null;
  const short = m[1];
  // Namespace walk from the file top to the signature line (`end <name>` pops a
  // namespace; a bare `end` closing a section doesn't match and is ignored).
  const stack: string[] = [];
  for (let i = 0; i < sig; i++) {
    const t = lines[i].trim();
    const o = t.match(/^namespace\s+(\S+)/);
    const c = t.match(/^end\s+(\S+)/);
    if (o) stack.push(o[1]);
    else if (c && stack.length && stack[stack.length - 1] === c[1]) stack.pop();
  }
  if (stack.length) {
    const prefix = stack.join(".");
    if (!short.startsWith(prefix + ".") && short !== prefix) return prefix + "." + short;
  }
  return short;
}

// Fetch a file's text at a commit (raw contents API), KV-cached by sha+path. A
// 404 is cached as well, for FILE_MISS_TTL, so a path the commit does not hold
// costs one call, not one on every load. Null when there is no text to show.
async function fetchFileLines(
  repoFull: string,
  path: string,
  sha: string,
  load: GitHubLoad,
  env: Env,
): Promise<string[] | null> {
  const key = `ghfile:${sha}:${path}`;
  const missKey = `ghfile404:${sha}:${path}`;
  try {
    const cached = await env.RENDER_CACHE.get(key);
    if (cached !== null) return cached.split("\n");
    if ((await env.RENDER_CACHE.get(missKey)) !== null) return null;
    const r = await ghFetch(
      load,
      `${GH_API}/repos/${repoFull}/contents/${path.split("/").map(encodeURIComponent).join("/")}?ref=${sha}`,
      "application/vnd.github.raw",
    );
    if (!r) return null;
    if (r.status === 404) {
      await env.RENDER_CACHE.put(missKey, "1", { expirationTtl: FILE_MISS_TTL });
      return null;
    }
    if (!r.ok) return null;
    const text = await r.text();
    await env.RENDER_CACHE.put(key, text, { expirationTtl: 60 * 60 * 24 * 30 });
    return text.split("\n");
  } catch {
    return null;
  }
}

// ---- the assembled review payload returned to the browser ----

// A tag with review artifacts on the PR but no line in its CURRENT diff —
// trimmed (recycled/cut) since review started. Rendered non-reviewable.
export interface RemovedTag {
  qid: string;
  file: string; // last-known path from its PR comments; "" if only pasted artifacts
  comments: ReviewComment[];
  wd: WdInfo | null;
}

export interface ReviewPayload {
  repo: string;
  pr: number;
  head_sha: string;
  title: string;
  decls: Array<DeclTag & { comments: ReviewComment[]; source: string; wd: WdInfo | null; decl: string | null }>;
  removed: RemovedTag[];
  // A load cap (MAX_GITHUB_CALLS and the caps it adds up) left something out:
  // comments, reactions, tags past MAX_TAGS or MAX_REMOVED_TAGS, or the full
  // source of a declaration, which is then shown as its diff lines.
  truncated: boolean;
}

// A path as git keeps it in a tree: relative, with no empty, "." or ".."
// segment. Only such a path is read from the contents API; a header naming
// anything else ("/dev/null", or a malformed diff's) is shown, never fetched.
function isTreePath(path: string): boolean {
  return path !== "" && path.split("/").every((part) => part !== "" && part !== "." && part !== "..");
}

async function buildReviewPayload(
  owner: string,
  repo: string,
  pr: number,
  token?: string,
  env?: Env,
  renderMarkdown = false,
): Promise<ReviewPayload> {
  const full = `${owner}/${repo}`;
  const load = gitHubLoad(token);
  const meta = await ghJson<{ head: { sha: string }; title: string }>(load, `${GH_API}/repos/${full}/pulls/${pr}`);
  const diffResp = await ghFetch(load, `${GH_API}/repos/${full}/pulls/${pr}`, "application/vnd.github.diff");
  if (!diffResp || !diffResp.ok) throw new Error(`GitHub diff ${diffResp?.status ?? "not fetched"}`);
  const diff = await diffResp.text();
  const allTags = parseWikidataTags(diff);
  // The page shows at most MAX_TAGS tags; posting (no page) resolves every one.
  const tags = renderMarkdown ? allTags.slice(0, MAX_TAGS) : allTags;
  let truncated = tags.length < allTags.length;

  const listed = await ghPaginate<GhReviewComment>(load, `${GH_API}/repos/${full}/pulls/${pr}/comments`);
  const comments = listed.items;
  if (!listed.complete) truncated = true;
  // Render bodies to HTML (cached), a few calls at a time, within the load's
  // markdown caps. Only for the page read path, and only bodies the page shows
  // rendered (bodyShownRendered), saving a /markdown call each.
  const htmlById = new Map<number, string>();
  const render = renderMarkdown && env ? markdownRenderer(full, load, env) : null;
  if (render) {
    await runPool(
      comments.filter((c) => bodyShownRendered(c.body)),
      GITHUB_CONCURRENCY,
      async (c) => {
        const html = await render(c.body);
        if (html !== null) htmlById.set(c.id, html);
      },
    );
  }
  // 👍/👎 reactions on the crossref per-tag comments = approve/reject by the reactor.
  // Page mode only, and only for comments the free list-summary says actually have a
  // thumbs reaction — so we add one /reactions call per reacted crossref comment, for
  // at most MAX_REACTION_LISTS of them: the shown tags' comments first, so that
  // past the cap it is removed tags' reactions that are left out.
  const reactionsById = new Map<number, ReactionVerdict[]>();
  if (renderMarkdown) {
    const shownQids = new Set(tags.map((t) => t.qid));
    const crossrefQid = (c: GhReviewComment) => /crossref-bot:(Q\d+)/.exec(c.body || "")?.[1];
    const withThumbs = comments
      .filter((c) => crossrefQid(c) && c.reactions && ((c.reactions["+1"] ?? 0) + (c.reactions["-1"] ?? 0)) > 0)
      .sort((a, b) => Number(!shownQids.has(crossrefQid(a)!)) - Number(!shownQids.has(crossrefQid(b)!)));
    if (withThumbs.length > MAX_REACTION_LISTS) truncated = true;
    await runPool(
      withThumbs.slice(0, MAX_REACTION_LISTS),
      GITHUB_CONCURRENCY,
      async (c) => {
        const listedReactions = await ghPaginate<GhReaction>(
          load,
          `${GH_API}/repos/${full}/pulls/comments/${c.id}/reactions`,
          MAX_REACTION_PAGES,
        ).catch(() => ({ items: [] as GhReaction[], complete: true }));
        if (!listedReactions.complete) truncated = true;
        const v = listedReactions.items
          .filter((r) => r.content === "+1" || r.content === "-1")
          .map((r) => ({
            user: r.user?.login ?? "",
            verdict: (r.content === "+1" ? "approve" : "reject") as "approve" | "reject",
            created_at: r.created_at,
          }))
          .filter((r) => r.user);
        if (v.length) reactionsById.set(c.id, v);
      },
    );
  }
  // One ReviewComment per GitHub comment, shared between the per-line index
  // (live decls) and the removed-tag cards (whose anchors are stale).
  const rcById = new Map<number, ReviewComment>();
  const rcOf = (c: GhReviewComment): ReviewComment => {
    let rc = rcById.get(c.id);
    if (!rc) {
      rc = {
        id: c.id,
        user: c.user?.login ?? "unknown",
        body: c.body,
        bodyHtml: htmlById.get(c.id) ?? null,
        html_url: c.html_url,
        created_at: c.created_at,
        reactionVerdicts: reactionsById.get(c.id) ?? [],
      };
      rcById.set(c.id, rc);
    }
    return rc;
  };
  const byLine = new Map<string, ReviewComment[]>();
  for (const c of comments) {
    // Index under every anchor line a comment carries. Multi-line comments (the
    // crossref tool posts start_line=tag, line=tag+1) would otherwise only key
    // on `line` and miss the decl, which is pinned to the tag (start) line.
    const anchors = new Set<number>();
    for (const v of [c.line, c.start_line, c.original_line, c.original_start_line]) {
      if (v != null) anchors.add(v);
    }
    if (!anchors.size) continue;
    const rc = rcOf(c);
    for (const ln of anchors) {
      const k = keyOf(c.path, ln);
      if (!byLine.has(k)) byLine.set(k, []);
      byLine.get(k)!.push(rc);
    }
  }

  // Page mode: also pull top-level "## WikiLean review" comments (the pasted
  // copy-paste reviews) and fold their per-qid entries into the matching cards,
  // in the same inline shape the client renders.
  const pastedByQid = new Map<string, ReviewComment[]>();
  if (renderMarkdown) {
    const issueComments = await ghPaginate<{
      id: number;
      body: string;
      user: { login: string } | null;
      html_url: string;
      created_at: string;
    }>(load, `${GH_API}/repos/${full}/issues/${pr}/comments`);
    if (!issueComments.complete) truncated = true;
    for (const ic of issueComments.items) {
      if (!ic.body || !isWikiLeanReview(ic.body)) continue;
      for (const e of parseClipboardReview(ic.body)) {
        const body = synthReviewBody(e.qid, e.status, e.note);
        // The same caps as the inline comments above.
        const bodyHtml = e.note && render ? await render(body) : null;
        if (!pastedByQid.has(e.qid)) pastedByQid.set(e.qid, []);
        pastedByQid.get(e.qid)!.push({
          id: ic.id,
          user: ic.user?.login ?? "unknown",
          body,
          bodyHtml,
          html_url: ic.html_url,
          created_at: ic.created_at,
        });
      }
    }
  }

  // Cross-check: qids discussed on the PR but absent from its current diff (all
  // of it: a tag past MAX_TAGS is not shown, but it is not removed either). At
  // most MAX_REMOVED_TAGS of them, as markers in comments are anyone's to write.
  const removedAll = [...collectRemovedQids(new Set(allTags.map((t) => t.qid)), comments, pastedByQid.keys())];
  if (removedAll.length > MAX_REMOVED_TAGS) truncated = true;
  const removedFiles = new Map(removedAll.slice(0, MAX_REMOVED_TAGS));

  // Page mode (renderMarkdown): also fetch the full decl body per tag and the
  // Wikidata description + Wikipedia lead per qid. Skipped for the POST path.
  const sourceByQid = new Map<string, string>();
  const declByQid = new Map<string, string>();
  let wdByQid = new Map<string, WdInfo>();
  if (renderMarkdown && env) {
    // Full bodies: fetch each unique file once, a few at a time and at most
    // MAX_FILE_FETCHES of them, then slice. Past that, a tag shows its diff lines.
    const fileCache = new Map<string, string[] | null>();
    const uniqueFiles = [...new Set(tags.map((t) => t.file))].filter(isTreePath);
    if (uniqueFiles.length > MAX_FILE_FETCHES) truncated = true;
    await runPool(uniqueFiles.slice(0, MAX_FILE_FETCHES), GITHUB_CONCURRENCY, async (f) => {
      fileCache.set(f, await fetchFileLines(full, f, meta.head.sha, load, env));
    });
    for (const t of tags) {
      const lines = fileCache.get(t.file) ?? null;
      const body = lines ? extractDeclBody(lines, t.qid) : null;
      if (body) sourceByQid.set(t.qid, body);
      const name = lines ? extractDeclName(lines, t.qid) : null;
      if (name) declByQid.set(t.qid, name);
    }
    // Wikidata + Wikipedia leads (removed tags included — their cards still
    // show the concept label/description).
    const qids = [...new Set([...tags.map((t) => t.qid), ...removedFiles.keys()])];
    wdByQid = await fetchWikidata(qids, env);
    const titles = [...wdByQid.values()].map((w) => w.enwikiTitle).filter((x): x is string => !!x);
    const leads = await fetchLeads(titles, env);
    for (const [, w] of wdByQid) if (w.enwikiTitle) w.lead = leads.get(w.enwikiTitle) ?? null;
  }

  // Removed tags keep their full comment history (matched by the per-qid
  // markers, since their line anchors are stale) so the reviewer can see what
  // happened — but the client renders them non-reviewable.
  const removed: RemovedTag[] = [...removedFiles].map(([qid, file]) => {
    const marker = new RegExp(`(?:crossref-bot|wikilean-review):${qid}\\b`);
    return {
      qid,
      file,
      comments: [...comments.filter((c) => marker.test(c.body || "")).map(rcOf), ...(pastedByQid.get(qid) ?? [])],
      wd: wdByQid.get(qid) ?? null,
    };
  });

  return {
    repo: full,
    pr,
    head_sha: meta.head.sha,
    title: meta.title,
    decls: tags.map((t) => ({
      ...t,
      comments: [...(byLine.get(keyOf(t.file, t.line)) ?? []), ...(pastedByQid.get(t.qid) ?? [])],
      source: sourceByQid.get(t.qid) ?? t.hunk.join("\n"),
      wd: wdByQid.get(t.qid) ?? null,
      decl: declByQid.get(t.qid) ?? null,
    })),
    removed,
    truncated: truncated || load.cut,
  };
}

// ---- routes -------------------------------------------------------------

// GitHub's own name rules, which also keep every API URL built from them on the
// path it names: an account (user or organization) is 1 to 39 letters, digits
// and hyphens, not starting with a hyphen; a repository is 1 to 100 letters,
// digits, '.', '-' and '_', and never dots alone ("." and ".." are dot segments).
const OWNER_RE = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}$/;
const REPO_RE = /^(?!\.+$)[A-Za-z0-9._-]{1,100}$/;

export function validRepoName(owner: string, repo: string): boolean {
  return OWNER_RE.test(owner) && REPO_RE.test(repo);
}

// The repositories whose pull requests anyone may load through the server's own
// token (GITHUB_API_TOKEN): the tagging bot's two. Compared in lowercase, as
// GitHub compares names. Any other repository is read with the reader's own
// GitHub token (their GitHub sign-in), or not at all.
export const SERVER_TOKEN_REPOS: ReadonlySet<string> = new Set([
  "leanprover-community/mathlib4",
  "deicyde/mathlib4",
]);

const NO_STORE = { "Cache-Control": "no-store" };
const SIGN_IN_ERROR =
  "Sign in with GitHub to load a pull request outside leanprover-community/mathlib4 and Deicyde/mathlib4.";

// A load the server's token pays for takes a budget per address (an IPv6 client
// by its /64, limiterIp): FLAG_LIMITER's 5 a minute, under review:<ip> keys, a
// counter of their own beside the flag:<ip> and csp:<ip> ones. Over it: 429 with
// Retry-After (the limiter's period is 60 seconds), never stored by a cache.
async function serverReadAllowed(c: Ctx): Promise<boolean> {
  const ip = limiterIp(c.req.header("CF-Connecting-IP")) || "unknown";
  const { success } = await c.env.FLAG_LIMITER.limit({ key: `review:${ip}` });
  return success;
}

// The payload cache's key, the repository in lowercase as GitHub compares
// names, so that a URL in other letter cases is the same entry and not a fresh
// load at the address's expense.
function reviewCacheKey(owner: string, repo: string, pr: number): string {
  return `reviewpayload:${`${owner}/${repo}`.toLowerCase()}:${pr}`;
}

// The GitHub login REVIEW_POSTING_PAT belongs to. /api/review/connected and a
// POST that posts compare it with the connected reviewer's, and anyone can
// connect, so it is not asked of GitHub on every request: it is kept in
// RENDER_CACHE for PAT_LOGIN_TTL (a failed lookup, as no login, for
// PAT_LOGIN_MISS_TTL), with an HMAC keyed by the token itself, so that a KV writer
// cannot make another account the token's owner, and a rotated token looks its
// owner up afresh. Null when the token is unset or names no account.
const PAT_LOGIN_KEY = "reviewpat:login:v1";
const PAT_LOGIN_TTL = 6 * 60 * 60;
const PAT_LOGIN_MISS_TTL = 5 * 60;

async function postingPatLogin(env: Env): Promise<string | null> {
  const pat = env.REVIEW_POSTING_PAT;
  if (!pat) return null;
  const key = await crypto.subtle.importKey("raw", enc.encode(pat), { name: "HMAC", hash: "SHA-256" }, false, [
    "sign",
    "verify",
  ]);
  const message = (login: string) => enc.encode(`wikilean/review-posting-pat-login/v1\n${login}`);
  try {
    const cached = await env.RENDER_CACHE.get(PAT_LOGIN_KEY);
    const dot = cached === null ? -1 : cached.lastIndexOf(".");
    if (cached !== null && dot >= 0) {
      const login = cached.slice(0, dot);
      if (await crypto.subtle.verify("HMAC", key, fromB64url(cached.slice(dot + 1)), message(login))) return login || null;
    }
  } catch {
    // Unreadable or not ours: look the owner up again.
  }
  const login = await ghLogin(pat);
  try {
    const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, message(login ?? "")));
    await env.RENDER_CACHE.put(PAT_LOGIN_KEY, `${login ?? ""}.${b64url(mac)}`, {
      expirationTtl: login ? PAT_LOGIN_TTL : PAT_LOGIN_MISS_TTL,
    });
  } catch {
    // Not cached: the next request asks again.
  }
  return login;
}

export function registerReviewRoutes(app: Hono<{ Bindings: Env }>): void {
  // JSON: PR tags + existing comments, read with the reader's own GitHub token
  // when they are signed in with GitHub (5000/hr vs 60/hr). Without one, only
  // SERVER_TOKEN_REPOS load, through the server's token and a per-address budget.
  app.get("/api/review/:owner/:repo/:pr", async (c) => {
    const owner = c.req.param("owner");
    const repo = c.req.param("repo");
    const pr = parseInt(c.req.param("pr"), 10);
    if (!validRepoName(owner, repo) || !Number.isInteger(pr) || pr <= 0) {
      return c.json({ ok: false, error: "bad owner/repo/pr" }, 400);
    }
    const serverRepo = SERVER_TOKEN_REPOS.has(`${owner}/${repo}`.toLowerCase());
    // Another repository needs the reader's own token before anything else, the
    // payload cache included: without one, 401 and no GitHub call.
    let token: string | undefined;
    if (!serverRepo) {
      token = (await githubAccountFor(c)).token;
      if (!token) return c.json({ ok: false, error: SIGN_IN_ERROR, needsSignIn: true }, 401, NO_STORE);
    }
    // Full-payload cache (60s) — a refresh within the window returns instantly
    // from KV with zero GitHub calls. Busted on POST so a just-submitted review
    // shows immediately; external comments are at most 60s stale.
    const pageKey = reviewCacheKey(owner, repo, pr);
    const cached = await c.env.RENDER_CACHE.get(pageKey);
    if (cached) return c.body(cached, 200, { "Content-Type": "application/json" });

    if (!token) token = (await githubAccountFor(c)).token;
    if (!token) {
      // Not signed in with GitHub, so a SERVER_TOKEN_REPOS pull request read with
      // the server's token. A load makes at most MAX_GITHUB_CALLS GitHub calls
      // (a real one about 15, up to 40 before its caches fill); the address's
      // budget is taken before the first.
      if (!(await serverReadAllowed(c))) {
        return c.json(
          { ok: false, error: "too many pull requests loaded from this address; try again in a minute, or sign in with GitHub" },
          429,
          { "Retry-After": "60", ...NO_STORE },
        );
      }
      token = c.env.GITHUB_API_TOKEN;
    }
    try {
      const payload = await buildReviewPayload(owner, repo, pr, token, c.env, true);
      const json = JSON.stringify({ ok: true, ...payload });
      await c.env.RENDER_CACHE.put(pageKey, json, { expirationTtl: 60 });
      return c.body(json, 200, { "Content-Type": "application/json" });
    } catch (e) {
      return c.json({ ok: false, error: String(e instanceof Error ? e.message : e) }, 502);
    }
  });

  // Post the reviewer's decisions/notes as inline PR comments, via the token
  // from the dedicated review OAuth app ("Connect GitHub" flow above) — NOT the
  // identity-only wiki login. Verbatim notes, never LLM-authored.
  app.post("/api/review/:owner/:repo/:pr", async (c) => {
    // CSRF defense-in-depth: reject cross-origin browser POSTs.
    const origin = c.req.header("Origin");
    if (origin && origin !== new URL(c.req.url).origin) {
      return c.json({ ok: false, error: "cross-origin request rejected" }, 403);
    }
    const owner = c.req.param("owner");
    const repo = c.req.param("repo");
    const pr = parseInt(c.req.param("pr"), 10);
    if (!validRepoName(owner, repo) || !Number.isInteger(pr) || pr <= 0) {
      return c.json({ ok: false, error: "bad owner/repo/pr" }, 400);
    }
    if (!c.env.REVIEW_GITHUB_CLIENT_ID || !c.env.REVIEW_GITHUB_CLIENT_SECRET) {
      return c.json(
        { ok: false, error: "in-app posting isn't configured — use Copy review.", needsConnect: false },
        503,
      );
    }
    const { token } = await reviewToken(c);
    if (!token) {
      return c.json(
        { ok: false, error: "Connect GitHub to post your review.", needsConnect: true },
        401,
      );
    }

    const read = await readJsonCapped(c, MAX_JSON_BODY_BYTES.reviewPost);
    if (!read.ok) return read.response;
    const body = read.value as { decisions?: Record<string, { status?: string; notes?: string; was?: string }> };
    const decisions = body.decisions ?? {};

    // Resolve qid → (file, line) + head sha + already-posted markers from the PR.
    let payload: ReviewPayload;
    try {
      payload = await buildReviewPayload(owner, repo, pr, token);
    } catch (e) {
      return c.json({ ok: false, error: String(e instanceof Error ? e.message : e) }, 502);
    }
    const tagByQid = new Map(payload.decls.map((d) => [d.qid, d]));
    // Idempotency by GitHub login (comment author), tracking my LATEST status per
    // tag so a reviewer can still change their mind (revise→approve) or add a
    // note — we only skip a true no-op (same status, no new note).
    const myLogin = await ghLogin(token);
    // POSTING CREDENTIAL (option A). A configured personal PAT (REVIEW_POSTING_PAT)
    // is exempt from the org's OAuth-App restriction, so it posts to mathlib with no
    // App install — but ONLY for its OWNER: you must be connected AS the PAT account.
    // That gate is load-bearing (this endpoint is public) — it stops anyone else from
    // posting through your token. Everyone else keeps their own token (posts as
    // themselves; 403s cleanly until the App is installed for them). The comment
    // author is always myLogin, since the PAT is used only when owner == connectee.
    // Decided when the first comment is about to be posted, so a POST that posts
    // nothing never looks the PAT's owner up (postingPatLogin, cached).
    let postToken: string | null = null;
    const postingToken = async (): Promise<string> => {
      if (postToken === null) {
        postToken = token;
        if (c.env.REVIEW_POSTING_PAT && myLogin) {
          const patLogin = await postingPatLogin(c.env);
          if (patLogin && patLogin.toLowerCase() === myLogin.toLowerCase()) postToken = c.env.REVIEW_POSTING_PAT;
        }
      }
      return postToken;
    };
    const myLatest = new Map<string, { status: string; at: string }>();
    for (const d of payload.decls) {
      for (const cm of d.comments) {
        const m = cm.body.match(/wikilean-review:(Q\d+)/);
        if (!m || !myLogin || cm.user !== myLogin) continue;
        let st = "";
        if (/Deletion candidate/.test(cm.body)) st = "flag";
        else {
          const sm = cm.body.match(/\((approve|revise|reject)\)/);
          if (sm) st = sm[1];
        }
        const prev = myLatest.get(m[1]);
        if (!prev || (cm.created_at || "") > prev.at) myLatest.set(m[1], { status: st, at: cm.created_at || "" });
      }
    }

    const results: Array<{ qid: string; posted: boolean; skipped?: string; error?: string }> = [];
    let changed = 0; // posted comments that set a status differing from the existing one
    for (const [qid, dec] of Object.entries(decisions)) {
      const status = (dec.status ?? "").trim();
      const notes = (dec.notes ?? "").trim();
      const was = (dec.was ?? "").trim();
      if (!status && !notes) continue; // nothing to post
      const mine = myLatest.get(qid);
      if (mine && mine.status === status && !notes) {
        results.push({ qid, posted: false, skipped: "no change from your last review" });
        continue;
      }
      const tag = tagByQid.get(qid);
      if (!tag) {
        // A stored decision for a tag that's since been TRIMMED from the PR (a
        // recycled/rejected tag). Not an error — nothing to post. Skip it so it
        // doesn't inflate the "failed" count with stale, unactionable noise.
        results.push({ qid, posted: false, skipped: "not in this PR (trimmed)" });
        continue;
      }
      // "changed from" should reflect MY own prior status when I've reviewed
      // this tag before; else fall back to the client-sent prior.
      const prior = mine ? mine.status : was;
      const commentBody = buildReviewCommentBody(qid, status, notes, prior);
      const r = await fetch(`${GH_API}/repos/${owner}/${repo}/pulls/${pr}/comments`, {
        method: "POST",
        headers: { ...ghHeaders(await postingToken()), "Content-Type": "application/json" },
        body: JSON.stringify({
          body: commentBody,
          commit_id: payload.head_sha,
          path: tag.file,
          line: tag.line,
          side: "RIGHT",
        }),
      });
      if (r.ok) {
        results.push({ qid, posted: true });
        if (status && status !== prior) changed++;
      } else {
        results.push({ qid, posted: false, error: `GitHub ${r.status}: ${(await r.text()).slice(0, 300)}` });
      }
    }
    const posted = results.filter((x) => x.posted).length;
    // Invalidate the page cache so the submitter's refresh shows the new
    // comments immediately (rather than the up-to-60s-stale cached page).
    if (posted > 0) await c.env.RENDER_CACHE.delete(reviewCacheKey(owner, repo, pr));
    // Top-level "Reviewed" summary comment (one per submission that posted
    // anything), so the PR thread logs each review pass.
    if (posted > 0) {
      const who = myLogin ? `@${myLogin}` : "a reviewer";
      const summary =
        `**Reviewed by ${who}.** Added ${posted} inline comment${posted === 1 ? "" : "s"}` +
        (changed ? `, including ${changed} status change${changed === 1 ? "" : "s"}` : "") +
        `. <!-- wikilean-review-summary -->`;
      await fetch(`${GH_API}/repos/${owner}/${repo}/issues/${pr}/comments`, {
        method: "POST",
        headers: { ...ghHeaders(await postingToken()), "Content-Type": "application/json" },
        body: JSON.stringify({ body: summary }),
      }).catch(() => {});
    }
    // When a post is blocked because the GitHub App isn't installed on the org
    // ("Resource not accessible by integration"), the client points the reviewer
    // at the install page — the one owner action that unblocks in-app posting.
    const installUrl = c.env.REVIEW_GITHUB_APP_SLUG
      ? `https://github.com/apps/${c.env.REVIEW_GITHUB_APP_SLUG}/installations/new`
      : undefined;
    return c.json({ ok: true, posted, changed, results, installUrl });
  });

  // ---- dedicated review-posting OAuth flow (separate GitHub app) ----

  // Whether the current browser is connected for posting (+ the GitHub login), and —
  // when ?owner= is given — whether an in-app Submit to that org would ACTUALLY land.
  // canPost is true two ways: (1) the connected user IS the personal-PAT owner (a classic
  // PAT posts to any public repo), or (2) the WikiLean App is installed on `owner`'s org
  // (an org-owner action) so the user's user-to-server token can write there. Everyone
  // else is blocked by GitHub, so the client steers them to Copy review instead of a
  // Submit button that would 403. Per-request + uncached (it depends on this session);
  // the PAT owner's login comes from postingPatLogin's cache, not a GitHub call per request.
  app.get("/api/review/connected", async (c) => {
    const cid = c.env.REVIEW_GITHUB_CLIENT_ID;
    const configured = !!(cid && c.env.REVIEW_GITHUB_CLIENT_SECRET);
    // GitHub App client IDs start with "Iv" (Iv1./Iv23…); a classic OAuth app's don't.
    // The two post very differently: an OAuth app's public_repo token can comment on ANY
    // public repo, while a GitHub-App user-to-server token can only write where the app
    // is installed. So canPost is derived differently per app type (below).
    const isGitHubApp = !!cid && cid.startsWith("Iv");
    const { token, login } = await reviewToken(c);
    const owner = (c.req.query("owner") || "").toLowerCase();
    let canPost = false;
    let postVia = "none";
    if (login && owner) {
      const patLogin = (await postingPatLogin(c.env))?.toLowerCase() ?? null;
      if (patLogin && patLogin === login.toLowerCase()) {
        canPost = true;
        postVia = "pat";
      } else if (!isGitHubApp && token) {
        // Classic OAuth app: the reviewer's own public_repo token can comment on any
        // public PR (posting AS them, so settle.py's maintainer-by-author gate still
        // holds). Allow optimistically — an org that restricts third-party OAuth apps
        // returns a 403 on POST, which the client already collapses into the "use Copy
        // review" nudge. Copy review stays the guaranteed, no-approval path either way.
        canPost = true;
        postVia = "oauth";
      } else if (token) {
        // A GitHub-App user-to-server token lists only THIS app's installations the user
        // can see; an install on `owner`'s org means their token can write PR comments there.
        const r = await fetch(`${GH_API}/user/installations`, { headers: ghHeaders(token) });
        if (r.ok) {
          const j = (await r.json().catch(() => ({}))) as { installations?: Array<{ account?: { login?: string } }> };
          if ((j.installations || []).some((i) => (i.account?.login || "").toLowerCase() === owner)) {
            canPost = true;
            postVia = "app";
          }
        }
      }
    }
    const installUrl = c.env.REVIEW_GITHUB_APP_SLUG
      ? `https://github.com/apps/${c.env.REVIEW_GITHUB_APP_SLUG}/installations/new`
      : null;
    return c.json({ configured, connected: !!login, login: login ?? null, canPost, postVia, installUrl });
  });

  // Step 1: redirect to GitHub to authorize the review GitHub App (user-to-server).
  // MIGRATED from a public_repo OAuth app to a GitHub App (docs/ROADMAP.md P3): NO
  // `scope` param — a GitHub App derives permissions from its own config ("Pull
  // requests: write"), so authorizing grants ONLY PR-comment write, never the old
  // public_repo write-to-all. User-to-server tokens still post AS the reviewer, so
  // settle.py's maintainer-by-author gate survives. Posting to an org additionally
  // needs the App INSTALLED there (owner action — see installUrl in POST results);
  // until then Copy review is the no-approval fallback.
  app.get("/review/auth/start", (c) => {
    const cid = c.env.REVIEW_GITHUB_CLIENT_ID;
    if (!cid || !c.env.REVIEW_GITHUB_CLIENT_SECRET) {
      return c.text("Review OAuth app not configured (set REVIEW_GITHUB_CLIENT_ID/SECRET).", 503);
    }
    const safeReturn = internalReturnPath(c.req.query("returnTo"), "/review");
    const state = crypto.randomUUID();
    setCookie(c, REVIEW_STATE_COOKIE, state + "|" + safeReturn, {
      path: "/review/auth",
      httpOnly: true,
      secure: true,
      sameSite: "Lax",
      maxAge: 600,
    });
    const u = new URL(GH_OAUTH_AUTHORIZE);
    u.searchParams.set("client_id", cid);
    u.searchParams.set("redirect_uri", reviewBaseUrl(c) + "/review/auth/callback");
    u.searchParams.set("state", state);
    // GitHub App client IDs start with "Iv" (Iv1./Iv23…) and take NO scope — perms
    // come from the App config. A legacy/"Ov23…" OAuth-app ID still needs public_repo.
    // Sniffing the prefix keeps the migration zero-downtime: correct for whichever
    // app is configured, so swapping the secret to the GitHub App needs no code change.
    if (!cid.startsWith("Iv")) u.searchParams.set("scope", "public_repo");
    return c.redirect(u.toString());
  });

  // Step 2: exchange the code for a token, stash it in KV, set the session cookie.
  app.get("/review/auth/callback", async (c) => {
    const code = c.req.query("code");
    const state = c.req.query("state");
    const saved = getCookie(c, REVIEW_STATE_COOKIE) || "";
    deleteCookie(c, REVIEW_STATE_COOKIE, { path: "/review/auth" });
    const [savedState, returnTo] = saved.split("|");
    if (!code || !state || !savedState || state !== savedState) {
      return c.text("Invalid OAuth state — try connecting again.", 400);
    }
    // Same token endpoint for OAuth apps and GitHub Apps; ghTokenExchange also
    // captures refresh_token + expires_at when the App expires user tokens.
    const ex = await ghTokenExchange(c, { code, redirect_uri: reviewBaseUrl(c) + "/review/auth/callback" });
    if (!ex.token) return c.text("GitHub token exchange failed — try again.", 502);
    const login = await ghLogin(ex.token);
    const id = crypto.randomUUID();
    await writeReviewTok(c.env, id, { token: ex.token, login, refresh_token: ex.refresh_token, expires_at: ex.expires_at });
    setCookie(c, REVIEW_COOKIE, id, {
      path: "/",
      httpOnly: true,
      secure: true,
      sameSite: "Lax",
      maxAge: REVIEW_TOK_TTL,
    });
    return c.redirect(internalReturnPath(returnTo, "/review"));
  });

  // Disconnect: drop the stored token + cookie.
  app.get("/review/auth/logout", async (c) => {
    const id = getCookie(c, REVIEW_COOKIE);
    if (id) await deleteReviewTok(c.env, id);
    deleteCookie(c, REVIEW_COOKIE, { path: "/" });
    return c.redirect(internalReturnPath(c.req.query("returnTo"), "/review"));
  });

  // The review page (shell + client script). no-cache so a deploy's updated
  // client reaches reviewers immediately (must-revalidate, not stale browser copy).
  app.get("/review", (c) => {
    c.header("Cache-Control", "no-cache, must-revalidate");
    return c.html(reviewPageHtml());
  });
}

const EMOJI: Record<string, string> = { approve: "🟢", revise: "🟡", reject: "🔴" };

// Build the inline-comment body: traffic-light label + the reviewer's VERBATIM
// note (blockquoted), plus the idempotency marker. Identical shape to the CLI
// poster (post_review_comments.py), so both tools interoperate via the marker.
export function buildReviewCommentBody(
  qid: string,
  status: string,
  notes: string,
  wasStatus = "",
): string {
  const em = EMOJI[status] ?? "";
  let label = status ? `${em} WikiLean reviewer note (${status})`.trim() : "WikiLean reviewer note";
  if (status && wasStatus && wasStatus !== status) {
    const we = EMOJI[wasStatus] ?? "";
    label += ` — changed from ${we} ${wasStatus}`.replace("  ", " ");
  }
  const quoted = notes ? notes.split("\n").map((l) => "> " + l).join("\n") : "_(no note)_";
  return (
    `**${label}**\n\n${quoted}\n\n` +
    `<sub><a href="https://www.wikidata.org/wiki/${qid}">${qid}</a> ` +
    `<!-- wikilean-review:${qid} --></sub>`
  );
}

// ---- pasted top-level reviews ("Copy review for GitHub" output) ----
//
// The web tool's copy-paste flow assembles a "## WikiLean review" Markdown list
// (buildClipboardReview), which the reviewer pastes as a single top-level PR
// comment. Those live under /issues/:pr/comments (not the inline
// /pulls/:pr/comments the tool normally reads), so we fetch them separately,
// recognize them, split them back into per-qid entries, and re-emit each in the
// inline-comment shape so the existing per-card rendering picks them up.

function isWikiLeanReview(body: string): boolean {
  return /^\s*##\s*WikiLean review/m.test(body) || /wikilean\.jackmccarthy\.org\/review/.test(body);
}

export interface PastedEntry {
  qid: string;
  status: string; // approve | revise | reject | flag | ""
  note: string;
}

// Parse a pasted "## WikiLean review" comment back into per-qid {status, note}.
// Mirrors the client's buildClipboardReview format (entry header + indented
// `- status:` and note sub-bullets).
export function parseClipboardReview(body: string): PastedEntry[] {
  const out: PastedEntry[] = [];
  let cur: PastedEntry | null = null;
  let note: string[] = [];
  const flush = () => {
    if (cur) {
      cur.note = note.join("\n").trim();
      out.push(cur);
    }
  };
  // Normalize CRLF→LF first: GitHub serves comment bodies with \r\n, and a
  // trailing \r breaks the note regex's `$` anchor (`.` doesn't match \r),
  // which would drop every note (and any note-only entry entirely).
  for (const ln of body.replace(/\r\n?/g, "\n").split("\n")) {
    const h = ln.match(/^-\s*\*\*\[(Q\d+)\]/);
    if (h) {
      flush();
      cur = { qid: h[1], status: "", note: "" };
      note = [];
      continue;
    }
    if (!cur) continue;
    const st = ln.match(/^\s*-\s*status:[^\n]*\*\*(approve|revise|reject|flag)\*\*/i);
    if (st) {
      cur.status = st[1].toLowerCase();
      note = [];
      continue;
    }
    const nb = ln.match(/^\s*-\s+(.*)$/);
    if (nb) {
      note = [nb[1]];
      continue;
    }
    if (note.length && /^\s+\S/.test(ln)) note.push(ln.trim());
  }
  flush();
  return out.filter((e) => e.status || e.note);
}

// Re-emit a parsed pasted entry in the inline-comment body shape so the client's
// parseStatus/reviewNote handle it identically to a real inline review comment.
function synthReviewBody(qid: string, status: string, note: string): string {
  if (status === "flag") {
    const quoted = note ? note.split("\n").map((l) => "> " + l).join("\n") : "_(no note)_";
    return (
      `**⚠️ WikiLean reviewer note (Deletion candidate)**\n\n${quoted}\n\n` +
      `<sub><a href="https://www.wikidata.org/wiki/${qid}">${qid}</a> <!-- wikilean-review:${qid} --></sub>`
    );
  }
  return buildReviewCommentBody(qid, status, note);
}

// Read the logged-in user's stored GitHub OAuth token + granted scope
// (better-auth `accounts`). Empty object if not logged in / no github account.
async function githubAccountFor(c: Ctx): Promise<{ token?: string; scope?: string }> {
  const user = await getUser(c);
  if (!user) return {};
  // Lazy import to keep this module's top-level deps light.
  const { drizzle } = await import("drizzle-orm/d1");
  const { eq, and } = await import("drizzle-orm");
  const { accounts } = await import("./db/schema.js");
  const db = drizzle(c.env.DB);
  const row = (
    await db
      .select({ token: accounts.accessToken, scope: accounts.scope })
      .from(accounts)
      .where(and(eq(accounts.userId, user.id), eq(accounts.providerId, "github")))
      .limit(1)
  )[0];
  return { token: row?.token ?? undefined, scope: row?.scope ?? undefined };
}

// ---- page HTML ----------------------------------------------------------

function reviewPageHtml(): string {
  // Self-contained: warm palette to match the site; vanilla JS, no deps.
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WikiLean · @[wikidata] review</title>
<style>
/* JuliaMono — full Lean glyph coverage (subscript letters like ₗ in →ₗ, 𝕜, ↪, ⋀, …)
   that system monospace fonts lack. font-display:swap → text shows immediately
   in a fallback, then swaps in once loaded (cached after first visit). */
@font-face{font-family:"JuliaMono";font-style:normal;font-weight:400;font-display:swap;
  src:url("https://cdn.jsdelivr.net/gh/cormullion/juliamono@v0.058/webfonts/JuliaMono-Regular.woff2") format("woff2");}
:root{--bg:#faf7f1;--card:#fffdf9;--rule:#e3dccb;--ink:#1f1d1a;--muted:#6b6457;--accent:#7a3d2a;--code:#f3efe6;
      --g:#2d7a4a;--y:#b77a14;--r:#a02828;--gb:#e8f4ec;--yb:#fbf3e0;--rb:#fbe8e8;}
*{box-sizing:border-box}
body{font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;color:var(--ink);background:var(--bg);margin:0;padding:1.5rem 1rem 5rem}
.wrap{max-width:1100px;margin:0 auto}
h1{font-size:1.4rem;margin:0 0 .3rem}
.lede{color:var(--muted);margin:0 0 1.3rem}
form.load{display:flex;gap:.5rem;flex-wrap:wrap;align-items:center;margin:0 0 1.5rem;background:var(--card);border:1px solid var(--rule);border-radius:8px;padding:.8rem}
form.load input{font:inherit;padding:.45rem .6rem;border:1px solid var(--rule);border-radius:6px;background:#fff}
form.load input#repo{width:230px}form.load input#pr{width:90px}
form.load button{font:inherit;font-weight:600;padding:.45rem 1rem;border:1px solid var(--accent);background:var(--accent);color:#fff;border-radius:6px;cursor:pointer}
#status{color:var(--muted);font-size:.9rem;margin:.5rem 0}
.entry{background:var(--card);border:1px solid var(--rule);border-left:5px solid var(--rule);border-radius:6px;margin:1rem 0;overflow:hidden}
.entry[data-status=approve]{border-left-color:var(--g)}.entry[data-status=revise]{border-left-color:var(--y)}.entry[data-status=reject]{border-left-color:var(--r)}
.entry header{display:flex;gap:.5rem;align-items:baseline;flex-wrap:wrap;padding:.6rem .9rem;background:#f6f2e9;border-bottom:1px solid var(--rule)}
.entry header .qid a{font-family:"SF Mono",Menlo,monospace;color:var(--accent);text-decoration:none;font-size:.85rem}
.entry header .loc{color:var(--muted);font-size:.82rem;font-family:"SF Mono",Menlo,monospace;text-decoration:none}
.entry header .loc:hover{color:var(--accent);text-decoration:underline}
.entry header .loc-src{color:var(--muted);font-size:.74rem;font-family:"SF Mono",Menlo,monospace;text-decoration:none;opacity:.7;margin-left:.4rem}
.entry header .loc-src:hover{color:var(--accent);opacity:1;text-decoration:underline}
pre.lean{font-family:"JuliaMono","JetBrains Mono","SF Mono",Menlo,Consolas,monospace;font-size:.82rem;background:var(--code);margin:0;padding:.7rem .9rem;overflow:auto;white-space:pre-wrap;border-bottom:1px solid var(--rule)}
.comments{padding:.5rem .9rem;display:flex;flex-direction:column;gap:.5rem}
.cmt{font-size:.88rem;background:#fbf9f3;border:1px solid var(--rule);border-radius:6px;padding:.45rem .6rem}
.cmt .who{font-weight:600;font-size:.8rem;color:var(--muted)}
.cmt .body{white-space:pre-wrap;margin-top:.2rem}
.cmt .body.md{white-space:normal}
.cmt .body.md p{margin:.2rem 0}
.cmt .body.md blockquote{margin:.3rem 0;padding:.1rem .7rem;border-left:3px solid var(--rule);color:#4a463c}
.cmt .body.md code{background:var(--code);padding:.05em .35em;border-radius:3px;font-family:"JuliaMono","SF Mono",Menlo,monospace;font-size:.92em}
.cmt .body.md pre{background:var(--code);padding:.5rem .7rem;border-radius:5px;overflow:auto}
.cmt .body.md a{color:var(--accent)}
.cmt .body.md sub{color:var(--muted)}
.cmt .body.md h1,.cmt .body.md h2,.cmt .body.md h3{font-size:1rem;margin:.3rem 0}
.none{color:var(--muted);font-size:.85rem;font-style:italic;padding:.2rem .9rem .5rem}
.panes{display:grid;grid-template-columns:1fr 1fr;border-bottom:1px solid var(--rule)}
.src{border-right:1px solid var(--rule);background:#fdfcf8;overflow:auto}
.src pre.lean{border-bottom:none;margin:0}
.wiki-pane{padding:.7rem .9rem}
.wd-desc{font-size:.95rem;line-height:1.45;margin:0 0 .7rem;padding:.5rem .7rem;background:#fbf6ec;border-left:3px solid var(--accent);border-radius:0 3px 3px 0;color:#3a2a20;font-style:italic}
.wd-desc.empty{background:none;border-left:none;padding:0;color:var(--muted);font-style:italic}
.wd-head{font-size:.9rem;margin:0 0 .3rem}.wd-head a{color:var(--ink);font-weight:600;text-decoration:none}.wd-head a:hover{text-decoration:underline}
.wd-lead summary{cursor:pointer;color:var(--accent);font-weight:500;font-size:.85rem}
.wd-lead p{font-size:.88rem;line-height:1.5;margin:.4rem 0 0}
.wd-lead .more{font-size:.8rem;margin-top:.3rem}.wd-lead .more a{color:var(--accent)}
/* Lean syntax palette (Mathlib-docs-derived) */
/* Standard Lean palette — VS Code "Light+" token colors (how Lean looks in
   the default editor). */
pre.lean .sd{color:#008000;font-style:italic}
pre.lean .c1{color:#008000;font-style:italic}
pre.lean .kn{color:#0000ff}
pre.lean .kt{color:#267f99}
pre.lean .nf{color:#795e26}
pre.lean .o{color:#000000}
pre.lean .s{color:#a31515}
pre.lean .mi{color:#098658}
pre.lean .n{color:#1f1f1f}
@media (max-width:820px){.panes{grid-template-columns:1fr}.src{border-right:none;border-bottom:1px solid var(--rule)}}
#controls{margin:0 0 1rem;display:flex;gap:1rem;align-items:center;flex-wrap:wrap;font-size:.9rem}
#controls select{font:inherit;padding:.25rem .4rem;border:1px solid var(--rule);border-radius:6px;background:#fff}
#open-all{font:inherit;font-size:.83rem;padding:.3rem .7rem;border:1px solid var(--accent);background:#fff;color:var(--accent);border-radius:6px;cursor:pointer}
#open-all:hover{background:#fbf6ec}
.entry.pending{box-shadow:inset 3px 0 0 #1a4b8c}
.cur{font-size:.88rem;margin-bottom:.45rem}
.cur-label{font-weight:600;color:var(--muted);margin-right:.4rem;font-size:.82rem;text-transform:uppercase;letter-spacing:.03em}
.rev-item{margin:.25rem 0}
.rev-note{margin:.15rem 0 .15rem 1.1rem;font-size:.9rem}
.rev-note p{margin:.15rem 0}
.rev-note blockquote{margin:.2rem 0;padding:.05rem .6rem;border-left:3px solid var(--rule);color:#4a463c}
.rev-note code{background:var(--code);padding:.05em .35em;border-radius:3px;font-family:"JuliaMono","SF Mono",Menlo,monospace;font-size:.92em}
.rev-note a{color:var(--accent)}
.comments-label{font-weight:600;color:var(--muted);font-size:.82rem;text-transform:uppercase;letter-spacing:.03em}
.cur .badge{padding:.1rem .5rem;border-radius:12px;font-weight:600}
.cur .badge.approve{background:var(--gb);color:var(--g)}
.cur .badge.revise{background:var(--yb);color:var(--y)}
.cur .badge.reject{background:var(--rb);color:var(--r)}
.cur .badge.flag{background:#f3e8fb;color:#6b1f9c}
.cur .badge.none{background:#eee;color:var(--muted)}
.cur .by{color:var(--muted)}
.acts{display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:.4rem}
.acts button{font:inherit;font-size:.83rem;padding:.3rem .7rem;border:1px solid var(--accent);background:#fff;color:var(--accent);border-radius:6px;cursor:pointer}
.acts button:hover{background:#fbf6ec}
.acts button.on{background:var(--accent);color:#fff}
.acts button.act-clear{border-color:var(--rule);color:var(--muted)}
.acts button.act-clear:hover{background:#f4efe6;color:var(--ink)}
.form{padding:.6rem .9rem;border-top:1px dashed var(--rule);background:#fcfaf4}
.form .row{display:flex;gap:.5rem;flex-wrap:wrap;align-items:center;margin-bottom:.4rem}
.form .row[hidden]{display:none}
.form label{display:inline-flex;align-items:center;gap:.3rem;padding:.15rem .55rem;border:1px solid var(--rule);border-radius:14px;background:#fff;cursor:pointer;font-size:.85rem}
.form label:has(input[value=approve]:checked){background:var(--gb);border-color:var(--g);color:var(--g);font-weight:600}
.form label:has(input[value=revise]:checked){background:var(--yb);border-color:var(--y);color:var(--y);font-weight:600}
.form label:has(input[value=reject]:checked){background:var(--rb);border-color:var(--r);color:var(--r);font-weight:600}
.form textarea{width:100%;min-height:44px;font:inherit;font-size:.88rem;padding:.4rem .5rem;border:1px solid var(--rule);border-radius:6px;resize:vertical}
#bar{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--rule);padding:.6rem 1.3rem;display:flex;justify-content:space-between;align-items:center;gap:1rem;box-shadow:0 -2px 8px rgba(0,0,0,.06)}
#bar .counts span{padding:.1rem .5rem;border-radius:12px;font-size:.85rem;margin-right:.4rem}
#bar button{font:inherit;font-weight:600;padding:.4rem 1rem;border:1px solid var(--accent);background:var(--accent);color:#fff;border-radius:6px;cursor:pointer}
#bar #submit-gh{background:#fff;color:var(--accent)}
#bar button:disabled{opacity:.5;cursor:default}
.note{font-size:.8rem;color:var(--muted)}
.removed-head h2{font-size:1.05rem;margin:1.8rem 0 .15rem}
.removed-head .note{margin:0 0 .2rem}
.entry.removed{opacity:.85;background:#f8f5ee}
.entry.removed header{background:#efe9db}
.removed-badge{font-size:.74rem;font-weight:600;color:#8a6d1f;background:#f7eed6;border:1px solid #e0d3a8;border-radius:12px;padding:.08rem .55rem;margin-left:auto}
.entry.removed .form{background:#f4f0e6}
.ghost-pending{font-size:.85rem;color:#7a3d2a;background:#fbf0e8;border:1px solid #ecd9c8;border-radius:6px;padding:.4rem .6rem;margin-top:.4rem}
.ghost-pending button{font:inherit;font-size:.8rem;margin-left:.4rem;padding:.15rem .55rem;border:1px solid var(--rule);background:#fff;color:var(--muted);border-radius:6px;cursor:pointer}
</style></head>
<body><div class="wrap">
<h1>WikiLean · <code>@[wikidata]</code> review</h1>
<p class="lede">Paste a pull request; review each tagged declaration with its existing GitHub comments, then submit your decisions.</p>
<form class="load" onsubmit="return false">
  <input id="repo" placeholder="owner/repo" value="leanprover-community/mathlib4" autocomplete="off">
  <input id="pr" placeholder="PR #" inputmode="numeric" autocomplete="off">
  <button id="load">Load PR</button>
  <span class="note">e.g. <code>leanprover-community/mathlib4</code></span>
</form>
<div id="status"></div>
<div id="controls" hidden>
  <label>Filter by your review:
    <select id="filter">
      <option value="all">All</option>
      <option value="approve">🟢 approve</option>
      <option value="reject">🔴 reject</option>
      <option value="flag">⚠️ deletion-candidate</option>
      <option value="none">◯ no review yet</option>
    </select>
  </label>
  <button id="open-all" type="button">Open all reviews</button>
  <span id="dist" class="note"></span>
</div>
<div id="entries"></div>
</div>
<div id="bar" hidden>
  <div class="counts">
    <span id="c-pending" style="background:#e8edf7;color:#1a4b8c">0 changes pending</span>
  </div>
  <div>
    <span class="note" id="submit-note"></span>
    <button id="submit">📋 Copy review</button>
    <button id="submit-gh">✅ Submit to GitHub</button>
  </div>
</div>
<dialog id="copybox">
  <p style="margin:.2rem 0 .5rem">Paste this as a comment on <a id="pr-link" href="#" target="_blank" rel="noopener">the PR ↗</a>:</p>
  <textarea id="copytext" readonly style="width:min(80vw,640px);height:40vh;font:13px/1.5 'SF Mono',Menlo,monospace;border:1px solid #d8d0bd;border-radius:6px;padding:.6rem"></textarea>
  <div style="text-align:right;margin-top:.5rem"><button id="copybox-close" style="font:inherit;padding:.4rem 1rem;border:1px solid #7a3d2a;background:#7a3d2a;color:#fff;border-radius:6px;cursor:pointer">Done</button></div>
</dialog>
<script>
${reviewClientScript()}
</script></body></html>`;
}

// The start of the page's script: escaping, every link a card builds from the
// PR's data, and the entries "Copy review" writes. A file path is untrusted (a
// PR may name any file), so each of its segments is percent-encoded into the
// URL, every attribute value goes through esc(), and a pasted entry holds it on
// one line. Self-contained, so test/review.test.ts runs it on its own.
export const REVIEW_CLIENT_LINKS = String.raw`
const esc = (s) => (s||"").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
// A repository path as a URL path, each segment percent-encoded: a quote, a
// space, a "#" or a non-ASCII letter in a file name stays inside its segment.
function pathUrl(p){ return String(p == null ? "" : p).split("/").map(encodeURIComponent).join("/"); }
// A card's file:line location. A Mathlib file links to its declaration in the
// Mathlib docs (module page + #name anchor), with a small "src ↗" to the exact
// line on GitHub; any other file links to the line on GitHub. Both point at
// master, not the PR branch: the @[wikidata] PR only ADDS the attribute line,
// and the reviewer wants the merged declaration.
function locLinksHtml(repo, file, line, decl){
  file = String(file == null ? "" : file);
  const text = esc(file) + ":" + esc(String(line));
  const src = "https://github.com/" + pathUrl(repo) + "/blob/master/" + pathUrl(file) + "#L" + encodeURIComponent(String(line));
  if(!/^Mathlib\//.test(file))
    return '<a class="loc" href="' + esc(src) + '" target="_blank" rel="noopener" title="View source on GitHub">' + text + '</a>';
  const docs = "https://leanprover-community.github.io/mathlib4_docs/" + pathUrl(file.replace(/\.lean$/, ".html")) +
    (decl ? "#" + encodeURIComponent(decl) : "");
  return '<a class="loc" href="' + esc(docs) + '" target="_blank" rel="noopener" title="Open in Mathlib docs">' + text + '</a>' +
    ' <a class="loc-src" href="' + esc(src) + '" target="_blank" rel="noopener" title="View source on GitHub">src&nbsp;↗</a>';
}
// The English Wikipedia URL of Wikidata's sitelink, or "" (not linked) for anything else.
function enwikiHref(url){ return typeof url === "string" && url.indexOf("https://en.wikipedia.org/") === 0 ? url : ""; }
// A field of the pasted review kept to its line: a control character (a file
// name git quoted may hold a newline), a Unicode line separator or a backtick
// could add lines to the review or close its code span, so each becomes U+FFFD.
// (Built from a string: the bundler writes a \u escape for a character outside
// ASCII out as the character, and U+2028 would end a regex literal's line.)
const NOT_ONE_LINE = new RegExp("[\\u0000-\\u001f\\u007f-\\u009f\\u2028\\u2029\\x60]", "g");
function oneLine(s){ return String(s == null ? "" : s).replace(NOT_ONE_LINE, String.fromCharCode(0xfffd)); }
// One entry of the "## WikiLean review" comment, in the shape
// parseClipboardReview (review.ts) and bot/settle.py parse_pasted read back.
// Only the reviewer's own note may span lines; emo maps a status to its emoji.
function clipboardEntry(qid, label, loc, change, was, note, emo){
  const bt = String.fromCharCode(96);
  let line = "- **["+qid+"](https://www.wikidata.org/wiki/"+qid+")**" +
    (label ? " "+oneLine(label) : "") + (loc ? " — "+bt+oneLine(loc)+bt : "");
  if(change) line += "\n  - status: "+(emo[change]||"")+" **"+change+"**" +
    (was && was!==change ? " _(was "+(emo[was]||"")+" "+was+")_" : "");
  if(note) line += "\n  - "+note.split("\n").join("\n    ");
  return line;
}
`;

function reviewClientScript(): string {
  // Vanilla JS. Loads /api/review/:owner/:repo/:pr, renders decls + comments +
  // a decision/notes form. Decisions persist in localStorage per repo+pr.
  return String.raw`${REVIEW_CLIENT_LINKS}
const $ = (s) => document.querySelector(s);
let STATE = {};   // qid -> {status, notes}
let KEY = "";
let CUR = null;   // {owner, repo, pr} of the loaded PR
let DATA = null;  // last loaded payload (for re-render on filter change)
let DATA_AT = 0;  // when DATA was FETCHED (not re-rendered) — Copy/Submit re-pull a stale tab

// The PR can be trimmed while this tab sits open (settle recycle/cut). Before
// assembling a review, re-pull the tag list so decisions on since-removed tags
// are dropped instead of posted. Pinned to CUR — the PR that's actually loaded
// — never the form inputs (the reviewer may have typed the next PR number
// without clicking Load; fetching by the form here would silently retarget the
// review). Best-effort freshness: the server caches the payload 60s, so the
// effective staleness bound is ~2min; a failed re-fetch proceeds on old DATA
// (the server's own not-in-this-PR skip still backstops the Submit path).
async function ensureFresh(){
  if(!CUR || Date.now() - DATA_AT < 60000) return;
  await fetchAndRender(CUR.owner, CUR.repo, CUR.pr);
}

async function fetchAndRender(owner, repo, pr){
  try {
    const r = await fetch("/api/review/" + owner + "/" + repo + "/" + pr);
    const data = await r.json();
    if(!data.ok){
      $("#status").textContent = "Error: " + data.error;
      if(data.needsSignIn){   // a repository outside the server token's two: the reader's own GitHub sign-in
        const a = document.createElement("a");
        a.href = "/login?returnTo=" + encodeURIComponent("/review?repo=" + encodeURIComponent(owner + "/" + repo) + "&pr=" + encodeURIComponent(pr));
        a.textContent = "Sign in";
        $("#status").append(" ", a);
      }
      return false;
    }
    DATA_AT = Date.now();   // fetch time — a filter re-render must NOT refresh this
    render(data);
    refreshConnected();   // re-check canPost now that the PR's org is known
    return true;
  } catch(e){ $("#status").textContent = "Fetch failed: " + e; return false; }
}

function storageKey(repo, pr){ return "wl-review:" + repo + "#" + pr; }
function load(){ try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch(e){ return {}; } }
function save(){ localStorage.setItem(KEY, JSON.stringify(STATE)); }

async function loadPR(){
  const repo = $("#repo").value.trim();
  const pr = $("#pr").value.trim();
  // The server's name rules (validRepoName): no "." or ".." segment, and a PR
  // number of digits only, so the API path below is exactly the one meant.
  const m = repo.match(/^([A-Za-z0-9][A-Za-z0-9-]*)\/([A-Za-z0-9._-]+)$/);
  if(!m || /^\.+$/.test(m[2]) || !/^[1-9][0-9]*$/.test(pr)){ $("#status").textContent = "Enter owner/repo and a PR number."; return; }
  KEY = storageKey(repo, pr); STATE = load();
  CUR = { owner: m[1], repo: m[2], pr: pr };
  $("#status").textContent = "Loading " + repo + " #" + pr + "…";
  $("#entries").innerHTML = "";
  await fetchAndRender(m[1], m[2], pr);
}

// Minimal Lean 4 highlighter → spans with the Mathlib-palette classes.
function hl(src){
  const KW = new Set(["def","theorem","lemma","class","structure","inductive","abbrev","instance","where","extends","noncomputable","protected","private","partial","mutual","namespace","end","open","variable","variables","import","deriving","by","fun","let","in","do","match","with","if","then","else","from","attribute","scoped","local","nonrec","opaque","example","section","return","have","show","calc"]);
  const DECL = new Set(["def","theorem","lemma","class","structure","inductive","abbrev","instance","opaque"]);
  const TY = new Set(["Type","Prop","Sort"]);
  const re = /(\/-[-!]?[\s\S]*?-\/)|(--[^\n]*)|("(?:[^"\\]|\\.)*")|([A-Za-z_À-￿][A-Za-z0-9_'.À-￿]*)|(\d[\d.]*)|(\s+)|([^\s])/g;
  let out="", m, afterDecl=false;
  while((m = re.exec(src))){
    if(m[1]) out += '<span class="sd">'+esc(m[1])+'</span>';
    else if(m[2]) out += '<span class="c1">'+esc(m[2])+'</span>';
    else if(m[3]) out += '<span class="s">'+esc(m[3])+'</span>';
    else if(m[4]){ const w=m[4]; let cls;
      if(KW.has(w)){ cls="kn"; afterDecl = DECL.has(w); }
      else if(TY.has(w)){ cls="kt"; afterDecl=false; }
      else { cls = afterDecl ? "nf" : "n"; afterDecl=false; }
      out += '<span class="'+cls+'">'+esc(w)+'</span>'; }
    else if(m[5]) out += '<span class="mi">'+esc(m[5])+'</span>';
    else if(m[6]) out += esc(m[6]);
    else out += '<span class="o">'+esc(m[7])+'</span>';
  }
  return out;
}

const EMO = {approve:"🟢",revise:"🟡",reject:"🔴",flag:"⚠️"};

// Your existing review status for a decl, parsed from the latest
// wikilean-review GitHub comment (the one you posted via the CLI/web tool).
function parseStatus(comments){
  let best=null;
  (comments||[]).forEach(c=>{ if(/wikilean-review:Q/.test(c.body||"")){
    if(!best || (c.created_at||"") > (best.created_at||"")) best=c; } });
  if(!best) return {status:"", by:""};
  let status="";
  if(/Deletion candidate/.test(best.body)) status="flag";
  else { const m=best.body.match(/\((approve|revise|reject)\)/); if(m) status=m[1]; }
  return {status, by:best.user||""};
}
function statusBadge(s){
  if(!s) return '<span class="badge none">◯ no review yet</span>';
  const label = s==="flag" ? "deletion-candidate" : s;
  return '<span class="badge '+s+'">'+(EMO[s]||"")+' '+label+'</span>';
}

// For a wikilean-review comment, the NOTE html to show (the status label and the
// marker footer are already shown by the "Reviews" row, so they'd be redundant),
// or "" for a status-only comment (nothing to add). GitHub's rendered HTML is
// never edited as text, where a cut could fall inside a tag or an attribute value
// and change what the browser parses: it is returned as GitHub sent it, to go
// into a "gh-note" element, from which stripReviewChrome then removes the label
// and the footer as parsed elements. Whether anything is left is decided the same
// way, on an inert parse (a <template>: nothing in it loads or runs).
function reviewNote(c){
  const h = c.bodyHtml || "";
  if(!h){
    const lines=(c.body||"").split("\n").filter(l=>!/^\*\*/.test(l.trim())&&!/<sub>/.test(l)&&l.trim()!=="");
    const t=lines.map(l=>l.replace(/^>\s?/,"")).join("\n").trim();
    return (t && t!=="_(no note)_") ? "<p>"+esc(t)+"</p>" : "";
  }
  const probe = document.createElement("template");
  probe.innerHTML = h;
  stripReviewChrome(probe.content);
  const rest = (probe.content.textContent || "").trim();
  if((rest === "" || rest === "(no note)") && !probe.content.querySelector("img,picture,video,audio,svg,math")) return "";
  return h;
}
// Remove what a rendered review comment repeats from the card, from a parsed
// tree: the label paragraph ("🔴 WikiLean reviewer note (reject)", a top-level
// <p> opening with that <strong>) and the marker footer (the last <sub> of the
// last block, with the block when nothing else is in it).
function stripReviewChrome(root){
  const label = [...root.children].find(b => {
    const s = b.firstElementChild;
    if(b.tagName !== "P" || !s || s.tagName !== "STRONG") return false;
    if(b.firstChild !== s && (b.firstChild.textContent || "").trim()) return false;
    return /WikiLean reviewer note|Deletion candidate/i.test(s.textContent || "");
  });
  if(label) label.remove();
  const last = root.lastElementChild;
  const subs = last ? last.querySelectorAll("sub") : [];
  if(!subs.length) return;
  subs[subs.length - 1].remove();
  if(!(last.textContent || "").trim() && !last.querySelector("img,picture,video,audio,svg,math")) last.remove();
}
// Render one comment; review comments show note-only (or are dropped), others full.
function commentHtml(c){
  if(/wikilean-review:Q/.test(c.body||"")){
    const note = reviewNote(c);
    if(!note) return "";
    return '<div class="cmt"><div class="who">'+esc(c.user)+'</div><div class="body md gh-note">'+note+'</div></div>';
  }
  return '<div class="cmt"><div class="who">'+esc(c.user)+'</div>'+
    (c.bodyHtml ? '<div class="body md">'+c.bodyHtml+'</div>' : '<div class="body">'+esc(c.body)+'</div>')+'</div>';
}

// All verdicts for a decl, per reviewer — combining wikilean-review comments AND
// 👍/👎 reactions on the crossref per-tag comment, latest-wins per login (a reaction
// can overturn an earlier comment by the same person, and vice-versa).
function declVerdicts(d){
  const by = {}; // login -> {status, at, note, reaction}
  (d.comments||[]).forEach(c => {
    if(/wikilean-review:Q/.test(c.body||"")){
      let s=""; if(/Deletion candidate/.test(c.body)) s="flag";
      else { const m=c.body.match(/\((approve|revise|reject)\)/); if(m) s=m[1]; }
      const login=c.user||"", at=c.created_at||"";
      if(s && login){ const p=by[login]; if(!p||at>p.at) by[login]={status:s, at, note:reviewNote(c), reaction:false}; }
    }
    (c.reactionVerdicts||[]).forEach(rv => {
      const p=by[rv.user];
      if(rv.user && (!p || (rv.created_at||"")>(p.at||""))) by[rv.user]={status:rv.verdict, at:rv.created_at||"", note:"", reaction:true};
    });
  });
  return by;
}
// The decl's headline status = the most recent verdict across all reviewers/sources.
function declStatus(d){
  let best=null; const v=declVerdicts(d);
  Object.keys(v).forEach(login => { const x=v[login]; if(!best || (x.at||"")>(best.at||"")) best={status:x.status, by:login, at:x.at}; });
  return best ? {status:best.status, by:best.by} : {status:"", by:""};
}

// One row per reviewer: written verdicts AND 👍/👎 reactions, newest first.
function reviewsBlockHtml(d){
  const verds = declVerdicts(d);
  const verdLogins = Object.keys(verds).sort((a,b) => (verds[b].at||"").localeCompare(verds[a].at||""));
  if(!verdLogins.length) return '<div class="cur"><span class="cur-label">Reviews</span> ' + statusBadge("") + '</div>';
  return '<div class="cur"><span class="cur-label">Reviews</span>' +
    verdLogins.map(login => { const x = verds[login];
      return '<div class="rev-item">' + statusBadge(x.status) +
        ' <span class="by">@' + esc(login) + '</span>' +
        (x.reaction ? ' <span class="by" title="via 👍/👎 reaction">(reacted)</span>' : '') +
        (x.note ? '<div class="rev-note md gh-note">' + x.note + '</div>' : '') + '</div>';
    }).join("") + '</div>';
}

function render(data){
  DATA = data;
  // Ghost cards = server-reported removed tags ∪ pending localStorage decisions
  // for qids in neither list (a tag trimmed from a PR with no crossref/review
  // artifacts) — a typed decision must never vanish without being surfaced.
  const removed = (data.removed || []).slice();
  const known = new Set(data.decls.map(d => d.qid));
  removed.forEach(d => known.add(d.qid));
  Object.keys(STATE).forEach(qid => {
    const s = STATE[qid] || {};
    if(/^Q\d+$/.test(qid) && !known.has(qid) && (s.changeStatus || (s.note && s.note.trim())))
      removed.push({ qid, file: "", comments: [], wd: null });
  });
  // Per-decl existing status (latest verdict — comment OR reaction).
  const cur = data.decls.map(declStatus);
  // Distribution across ALL decls.
  const dist = {approve:0,revise:0,reject:0,flag:0,none:0};
  cur.forEach(c => dist[c.status||"none"]++);
  $("#dist").textContent = "🟢 "+dist.approve+" · 🟡 "+dist.revise+" · 🔴 "+dist.reject+
    " · ⚠️ "+dist.flag+" · ◯ "+dist.none;
  $("#controls").hidden = false;
  $("#status").innerHTML = "<b>" + esc(data.title) + "</b> — " + data.decls.length +
    " tagged declarations" + (removed.length ? " · " + removed.length + " removed" : "") +
    " · commit <code>" + esc(String(data.head_sha || "").slice(0,10)) + "</code>" +
    ' · <a href="' + esc(prUrl()) + '" target="_blank" rel="noopener">' + esc(data.repo) + ' #' + esc(String(data.pr)) + ' ↗</a>' +
    (data.truncated ? ' · <span class="note">part of this pull request was not loaded (too much to fetch at once)</span>' : '');

  const filter = $("#filter").value;
  const root = $("#entries"); root.innerHTML = "";
  data.decls.forEach((d, i) => {
    const cs = cur[i].status;                       // your existing status
    if(filter!=="all" && (filter==="none" ? cs!=="" : cs!==filter)) return;
    const st = (STATE[d.qid] || {});                // reviewer's pending input
    const pending = !!(st.changeStatus || (st.note && st.note.trim()));
    const el = document.createElement("article");
    el.className = "entry" + (pending?" pending":""); el.dataset.status = cs || "";
    // Split existing comments: WikiLean reviews (folded into the "Reviews"
    // block, status + note together) vs. other discussion. Johan's crossref-bot
    // comments are dropped from "Other comments" — they just restate the
    // Wikidata label/description already shown in the card's Wikidata pane.
    const otherCmts = d.comments.filter(c =>
      !/wikilean-review:Q/.test(c.body||"") && !/crossref-bot:Q/.test(c.body||""));
    const otherHtml = otherCmts.map(commentHtml).filter(Boolean).join("");
    // Reviews block: one row per reviewer, written verdicts AND 👍/👎 reactions, newest first.
    const reviewBlock = reviewsBlockHtml(d);
    const wd = d.wd || {};
    const enwiki = enwikiHref(wd.enwikiUrl);
    const wikiHead = enwiki
      ? '<p class="wd-head"><a href="' + esc(enwiki) + '" target="_blank">' + esc(wd.enwikiTitle || wd.label || d.qid) + '</a></p>'
      : (wd.label ? '<p class="wd-head">' + esc(wd.label) + '</p>' : '');
    const descHtml = wd.description
      ? '<p class="wd-desc">' + esc(wd.description) + '</p>'
      : '<p class="wd-desc empty">(no Wikidata description)</p>';
    const leadHtml = wd.lead
      ? '<details class="wd-lead"><summary>Wikipedia lead ↓</summary><p>' + esc(wd.lead.slice(0,900)) + '</p>' +
        (enwiki ? '<p class="more"><a href="' + esc(enwiki) + '" target="_blank">Read full article ↗</a></p>' : '') +
        '</details>'
      : (enwiki ? '<p class="wd-lead"><a href="' + esc(enwiki) + '" target="_blank">Read on Wikipedia ↗</a></p>' : '');
    const showStatus = !!st.changeStatus;
    const showNote = !!(st.note && st.note.length);
    const locHtml = locLinksHtml(data.repo, d.file, d.line, d.decl);
    el.innerHTML =
      '<header><span class="qid"><a href="https://www.wikidata.org/wiki/' + d.qid +
        '" target="_blank">' + d.qid + '</a></span>' +
        locHtml + '</header>' +
      '<div class="panes">' +
        '<section class="src"><pre class="lean">' + hl(d.source || "") + '</pre></section>' +
        '<section class="wiki-pane">' + wikiHead + descHtml + leadHtml + '</section>' +
      '</div>' +
      (otherHtml ? '<div class="comments"><div class="comments-label">Other comments</div>' + otherHtml + '</div>' : '') +
      '<div class="form">' +
        reviewBlock +
        '<div class="acts">' +
          '<button class="act-status' + (showStatus?" on":"") + '" data-qid="' + d.qid + '">Add Review</button>' +
          '<button class="act-note' + (showNote?" on":"") + '" data-qid="' + d.qid + '">Add note</button>' +
          '<button class="act-clear" data-qid="' + d.qid + '"' + (showStatus||showNote?"":" hidden") + '>Clear</button>' +
        '</div>' +
        '<div class="row status-ctrl" data-qid="' + d.qid + '"' + (showStatus?"":" hidden") + '>' +
          radio(d.qid,"approve","🟢 Approve",st.changeStatus) +
          radio(d.qid,"reject","🔴 Reject",st.changeStatus) +
        '</div>' +
        '<textarea class="note-ctrl" data-qid="' + d.qid + '"' + (showNote?"":" hidden") +
          ' placeholder="Your note (verbatim, posted to GitHub)…">' + esc(st.note||"") + '</textarea>' +
      '</div>';
    el.querySelectorAll(".gh-note").forEach(stripReviewChrome);
    root.appendChild(el);
  });
  // Removed tags: reviewed/bot-tracked qids with no line in the PR's CURRENT
  // diff (trimmed after review started). Shown so they don't silently vanish —
  // but explicitly non-reviewable (no form), and any stale pending decision a
  // reviewer typed before the trim is surfaced instead of quietly kept.
  if(removed.length){
    const head = document.createElement("div");
    head.className = "removed-head";
    head.innerHTML = '<h2>Removed from this PR (' + removed.length + ')</h2>' +
      '<p class="note">These tags were reviewed or tracked on this PR but are no longer in its diff (trimmed to a later revision) — they can’t be reviewed here.</p>';
    root.appendChild(head);
    removed.forEach(d => {
      const el = document.createElement("article");
      el.className = "entry removed";
      const wd = d.wd || {};
      const enwiki = enwikiHref(wd.enwikiUrl);
      const wikiHead = enwiki
        ? '<p class="wd-head"><a href="' + esc(enwiki) + '" target="_blank">' + esc(wd.enwikiTitle || wd.label || d.qid) + '</a></p>'
        : (wd.label ? '<p class="wd-head">' + esc(wd.label) + '</p>' : '');
      const descHtml = wd.description ? '<p class="wd-desc">' + esc(wd.description) + '</p>' : '';
      const otherCmts = (d.comments||[]).filter(c =>
        !/wikilean-review:Q/.test(c.body||"") && !/crossref-bot:Q/.test(c.body||""));
      const otherHtml = otherCmts.map(commentHtml).filter(Boolean).join("");
      const st = STATE[d.qid] || {};
      const stale = !!(st.changeStatus || (st.note && st.note.trim()));
      const pendWarn = stale
        ? '<div class="ghost-pending">⚠️ Your pending ' +
          (st.changeStatus ? '“' + esc(st.changeStatus) + '”' + (st.note && st.note.trim() ? ' + note' : '') : 'note') +
          ' won’t be posted — this tag is no longer in the PR.' +
          '<button class="ghost-discard" data-qid="' + d.qid + '">Discard it</button></div>'
        : '';
      el.innerHTML =
        '<header><span class="qid"><a href="https://www.wikidata.org/wiki/' + d.qid +
          '" target="_blank">' + d.qid + '</a></span>' +
          (d.file ? '<span class="loc">' + esc(d.file) + '</span>' : '') +
          '<span class="removed-badge" title="No @[wikidata ' + d.qid + '] line in the PR’s current diff">removed from this PR — not reviewable</span></header>' +
        ((wikiHead || descHtml) ? '<div class="wiki-pane">' + wikiHead + descHtml + '</div>' : '') +
        (otherHtml ? '<div class="comments"><div class="comments-label">Other comments</div>' + otherHtml + '</div>' : '') +
        '<div class="form">' + reviewsBlockHtml(d) + pendWarn + '</div>';
      el.querySelectorAll(".gh-note").forEach(stripReviewChrome);
      root.appendChild(el);
    });
    root.querySelectorAll('.ghost-discard').forEach(b => b.addEventListener("click", e => {
      delete STATE[e.target.dataset.qid]; save();
      const w = e.target.closest('.ghost-pending'); if(w) w.remove();
      counts();
    }));
  }
  // Wire actions.
  root.querySelectorAll('.act-status').forEach(b => b.addEventListener("click", e => {
    const qid=e.target.dataset.qid, ctrl=root.querySelector('.status-ctrl[data-qid="'+qid+'"]');
    ctrl.hidden = !ctrl.hidden; e.target.classList.toggle("on", !ctrl.hidden); syncOpenAll(); }));
  root.querySelectorAll('.act-note').forEach(b => b.addEventListener("click", e => {
    const qid=e.target.dataset.qid, ta=root.querySelector('.note-ctrl[data-qid="'+qid+'"]');
    ta.hidden = !ta.hidden; e.target.classList.toggle("on", !ta.hidden); if(!ta.hidden) ta.focus(); }));
  // Click (not change) so clicking the already-selected option deselects it.
  root.querySelectorAll('.status-ctrl input[type=radio]').forEach(r =>
    r.addEventListener("click", e => {
      const qid=e.target.dataset.qid, val=e.target.value;
      if(((STATE[qid]||{}).changeStatus)===val){ e.target.checked=false; set(qid,"changeStatus",""); }
      else set(qid,"changeStatus",val);
    }));
  root.querySelectorAll('textarea.note-ctrl').forEach(t =>
    t.addEventListener("input", e => set(e.target.dataset.qid, "note", e.target.value)));
  // Clear: drop this decl's status + note entirely (it leaves the summary).
  root.querySelectorAll('.act-clear').forEach(b => b.addEventListener("click", e => {
    const qid=e.target.dataset.qid; delete STATE[qid]; save();
    const card=e.target.closest('.entry');
    card.querySelectorAll('.status-ctrl input[type=radio]').forEach(r => { r.checked=false; });
    const ta=card.querySelector('textarea.note-ctrl'); if(ta) ta.value="";
    card.classList.remove("pending"); e.target.hidden=true; counts();
  }));
  $("#bar").hidden = false; counts(); syncOpenAll();
}

// Open (or close) every "Add Review" form at once. Toggles based on whether any
// are currently closed: any closed → open all; all open → close all.
function toggleAllReviews(){
  const root = $("#entries");
  const ctrls = [...root.querySelectorAll('.status-ctrl')];
  if(!ctrls.length) return;
  const anyHidden = ctrls.some(c => c.hidden);
  ctrls.forEach(c => { c.hidden = !anyHidden; });
  root.querySelectorAll('.act-status').forEach(b => b.classList.toggle("on", anyHidden));
  syncOpenAll();
}
function syncOpenAll(){
  const oa = $("#open-all"); if(!oa) return;
  const ctrls = [...$("#entries").querySelectorAll('.status-ctrl')];
  const allOpen = ctrls.length > 0 && ctrls.every(c => !c.hidden);
  oa.textContent = allOpen ? "Close all reviews" : "Open all reviews";
}

function radio(qid, val, label, cur){
  return '<label><input type="radio" name="r-' + qid + '" value="' + val + '" data-qid="' + qid +
    '"' + (cur===val?" checked":"") + '>' + label + '</label>';
}
function set(qid, field, value){
  STATE[qid] = STATE[qid] || {}; STATE[qid][field] = value; save();
  const el = [...document.querySelectorAll(".entry")].find(e => {
    const b=e.querySelector('.act-status'); return b && b.dataset.qid===qid; });
  if(el){ const st=STATE[qid]; const pend=!!(st.changeStatus || (st.note&&st.note.trim()));
    el.classList.toggle("pending", pend);
    const cb=el.querySelector('.act-clear'); if(cb) cb.hidden=!pend; }
  counts();
}
// Qids reviewable RIGHT NOW = in the loaded PR's current diff. Decisions for
// anything else (a tag trimmed since they were typed) are never counted,
// copied, or submitted — the removed cards surface them instead.
function validQids(){ return new Set(((DATA && DATA.decls) || []).map(d => d.qid)); }
function counts(){
  const valid = validQids();
  let pending=0;
  Object.keys(STATE).forEach(qid => { const s=STATE[qid]||{};
    if(valid.has(qid) && (s.changeStatus || (s.note && s.note.trim()))) pending++; });
  $("#c-pending").textContent = pending + (pending===1?" change":" changes") + " pending";
}

// Assemble the reviewer's pending changes/notes into a Markdown review to paste
// as a PR comment. (The always-works fallback beside GitHub-App auto-posting,
// which shipped 2026-06-20 — see reviewToken/installUrl above and the
// "/review posting" row of docs/ROADMAP.md's P3 table.)
function buildClipboardReview(){
  if(!DATA) return "";
  const meta = {};
  DATA.decls.forEach(d => { meta[d.qid] = {
    label: (d.wd && (d.wd.enwikiTitle || d.wd.label)) || "",
    loc: d.file + ":" + d.line,
    was: parseStatus(d.comments).status,
  };});
  const items = [];
  Object.keys(STATE).forEach(qid => {
    const s = STATE[qid] || {}; const ch=(s.changeStatus||"").trim(); const note=(s.note||"").trim();
    if(!ch && !note) return;
    // Only tags in the PR's CURRENT diff — a decision typed before a trim must
    // not be pasted as a review of a tag that isn't there (#41139 Q91050456).
    const m = meta[qid];
    if(!m) return;
    items.push(clipboardEntry(qid, m.label, m.loc, ch, m.was, note, EMO));
  });
  if(!items.length) return "";
  // PR-specific review-page link (Johan's request): a GitHub reader who doesn't
  // know the tool can click straight through to THIS PR's review page, which
  // reads ?repo=&pr= and auto-loads (see init below). Keeping the
  // "wikilean.jackmccarthy.org/review" substring also keeps isWikiLeanReview()
  // recognizing the pasted comment.
  const reviewUrl = "https://wikilean.jackmccarthy.org/review?repo=" +
    encodeURIComponent(DATA.repo) + "&pr=" + DATA.pr;
  return "## WikiLean review\n\n" + items.join("\n") +
    "\n\n<sub>Generated by the WikiLean review tool — [review this PR](" + reviewUrl + ")</sub>";
}

function prUrl(){ return DATA ? "https://github.com/" + DATA.repo + "/pull/" + DATA.pr : "#"; }

async function copyReview(){
  await ensureFresh();   // a trim may have landed while this tab sat open
  const md = buildClipboardReview();
  if(!md){ $("#submit-note").textContent = "Nothing to copy — set a status change or add a note first."; return; }
  const link = $("#pr-link"); if(link) link.href = prUrl();
  try {
    await navigator.clipboard.writeText(md);
    $("#submit-note").innerHTML = '✓ Copied — paste it as a comment on <a href="' + esc(prUrl()) + '" target="_blank" rel="noopener">the PR ↗</a>.';
  } catch(e){
    // Clipboard blocked → show a dialog with the text to copy manually.
    const ta = $("#copytext"); ta.value = md; const dlg = $("#copybox");
    if(dlg.showModal) dlg.showModal(); ta.focus(); ta.select();
    $("#submit-note").textContent = "Select-all + copy from the box.";
  }
}

// --- dedicated review-posting connection state (separate from wiki login) ---
let GH_CONFIGURED=false, GH_CONNECTED=false, GH_LOGIN="", GH_CANPOST=false, GH_INSTALL_URL="";
async function refreshConnected(){
  try {
    const owner = DATA ? DATA.repo.split("/")[0] : "";   // canPost is per-org
    const r = await fetch("/api/review/connected" + (owner ? "?owner="+encodeURIComponent(owner) : ""));
    const j = await r.json();
    GH_CONFIGURED=!!j.configured; GH_CONNECTED=!!j.connected; GH_LOGIN=j.login||"";
    GH_CANPOST=!!j.canPost; GH_INSTALL_URL=j.installUrl||"";
  } catch(e){}
  updateSubmitBtn();
}
function updateSubmitBtn(){
  const b = $("#submit-gh"); if(!b) return;
  b.disabled=false; b.style.opacity=""; b.style.cursor="";
  const note = document.getElementById("submit-note");
  if(GH_CONFIGURED && GH_CONNECTED && GH_CANPOST){
    b.textContent = "✅ Submit as @"+GH_LOGIN; b.title="Post your review as inline PR comments";
    // Keep Copy review visible as the reliable path (a Submit can still 403 on an
    // org that restricts the app/OAuth). Only fill when idle — never stomp a
    // transient "Posting…/✓ Posted" message that submitToGitHub owns.
    if(note && !note.textContent.trim()) note.innerHTML = "Posts as <b>@"+esc(GH_LOGIN)+"</b> — or <b>📋 Copy review</b> to paste it yourself.";
  } else if(GH_CONFIGURED && GH_CONNECTED){
    // Connected, but GitHub will block a post here (not the configured poster AND the app
    // isn't installed on this org). Don't offer a Submit that 403s — disable it and steer
    // to Copy review, which posts as the reviewer in-browser with no install.
    const org = DATA ? DATA.repo.split("/")[0] : "this org";
    b.textContent = "🔒 Submit unavailable here";
    b.title = "GitHub blocks in-app posting for @"+GH_LOGIN+" on "+org+" — the WikiLean review app isn’t installed there. Use “📋 Copy review” (it posts as you).";
    b.disabled=true; b.style.opacity=".5"; b.style.cursor="not-allowed";
    if(note) note.innerHTML = "In-app Submit isn’t available for <b>@"+esc(GH_LOGIN)+"</b> on "+esc(org)+" — use <b>📋 Copy review</b> (posts as you, no install needed)."
      + (GH_INSTALL_URL ? " An org owner can enable it by <a href=\""+esc(GH_INSTALL_URL)+"\" target=\"_blank\" rel=\"noopener\">installing the app</a>." : "");
  } else if(GH_CONFIGURED){
    b.textContent = "🔗 Connect GitHub to post"; b.title="Authorize the review app to post on your behalf";
  } else {
    b.textContent = "✅ Submit to GitHub"; b.title="In-app posting isn’t set up yet — use Copy review";
  }
}
function connectGitHub(){
  // Carry the loaded PR in returnTo so the page re-loads it after the OAuth
  // round-trip; pending decisions persist in localStorage (keyed by repo#pr).
  const ret = DATA ? ("/review?repo="+encodeURIComponent(DATA.repo)+"&pr="+DATA.pr) : (location.pathname+location.search);
  location.href = "/review/auth/start?returnTo=" + encodeURIComponent(ret);
}

// Post pending decisions as inline PR comments via the dedicated review OAuth
// token. If not connected, kick off the Connect-GitHub flow first.
async function submitToGitHub(){
  if(!DATA) return;
  if(GH_CONFIGURED && !GH_CONNECTED){ connectGitHub(); return; }
  if(GH_CONFIGURED && GH_CONNECTED && !GH_CANPOST){   // GitHub would 403 — go straight to Copy review
    $("#submit-note").textContent = "In-app posting isn’t available for @"+GH_LOGIN+" on this org — copy the review and paste it (it posts as you).";
    copyReview(); return;
  }
  await ensureFresh();   // a trim may have landed while this tab sat open
  const parts = DATA.repo.split("/"); const owner=parts[0], repo=parts[1];
  const wasByQid = {}; DATA.decls.forEach(d => { wasByQid[d.qid] = parseStatus(d.comments).status; });
  const valid = validQids();   // never submit a decision for a since-trimmed tag
  const decisions = {};
  Object.keys(STATE).forEach(qid => {
    if(!valid.has(qid)) return;
    const s = STATE[qid] || {}; const status=(s.changeStatus||"").trim(); const notes=(s.note||"").trim();
    if(!status && !notes) return;
    decisions[qid] = { status, notes, was: wasByQid[qid]||"" };
  });
  const note = $("#submit-note");
  if(!Object.keys(decisions).length){ note.textContent = "Nothing to submit — set a status change or add a note first."; return; }
  note.textContent = "Posting to GitHub…";
  try {
    const r = await fetch("/api/review/"+owner+"/"+repo+"/"+DATA.pr,
      {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({decisions})});
    let j = {}; try { j = await r.json(); } catch(e){}
    if(j.needsConnect){ note.textContent = "Connecting to GitHub…"; connectGitHub(); return; }
    if(!j.ok){ note.textContent = j.error || ("Could not post (HTTP "+r.status+") — use Copy review."); return; }
    const res = j.results || [];
    res.filter(x=>x.posted).forEach(x=>{ delete STATE[x.qid]; }); save();
    const skipped = res.filter(x=>x.skipped).length;
    const errs = res.filter(x=>x.error);
    // Org-side blocks are identical and unactionable per tag, so collapse them into
    // ONE nudge. Two shapes: the legacy OAuth-App restriction, and the GitHub App
    // not being installed on the org ("Resource not accessible by integration").
    // Both unblock via Copy review (pastes as YOU in-browser) — and, for the App,
    // by an org owner installing it (installUrl).
    const BLOCKED = /appear to have the correct authorization|OAuth App access restrictions|organization has enabled|Resource not accessible by integration/;
    const blocked = errs.filter(e=>BLOCKED.test(e.error||""));
    const other = errs.filter(e=>!BLOCKED.test(e.error||""));
    const parts = ["Posted "+j.posted+" comment"+(j.posted===1?"":"s")+
      (j.changed?(" ("+j.changed+" status change"+(j.changed===1?"":"s")+")"):"")];
    if(skipped) parts.push(skipped+" skipped (not in this PR)");
    if(other.length) parts.push(other.length+" failed — "+other.map(e=>e.qid+": "+e.error).join("; "));
    let msg = parts.join(" · ");
    if(blocked.length){
      msg += " · ⚠️ "+blocked.length+" couldn’t post: this org hasn’t enabled in-app posting. "
        + "Click “📋 Copy review” and paste it as a PR comment — it posts as you."
        + (j.installUrl ? " (Or an org owner can install the app: "+j.installUrl+")" : "");
    }
    if(j.posted>0){
      note.innerHTML = "✓ "+esc(msg)+' — see <a href="'+esc(prUrl())+'" target="_blank" rel="noopener">the PR ↗</a>. Reloading…';
      loadPR();
    } else {
      note.textContent = (errs.length?"⚠️ ":"")+msg+(res.length?"":" — nothing to submit.");
    }
  } catch(e){ note.textContent = "Network error: "+e; }
}

$("#load").addEventListener("click", loadPR);
$("#pr").addEventListener("keydown", e => { if(e.key==="Enter") loadPR(); });
$("#submit").addEventListener("click", copyReview);
$("#submit-gh").addEventListener("click", submitToGitHub);
$("#filter").addEventListener("change", () => { if(DATA) render(DATA); });
$("#open-all").addEventListener("click", toggleAllReviews);
const cbClose = document.getElementById("copybox-close");
if(cbClose) cbClose.addEventListener("click", () => { const d=$("#copybox"); if(d.close) d.close(); });
// Deep-link support: /review?repo=owner/name&pr=6
const qp = new URLSearchParams(location.search);
// Always default to upstream Mathlib on load (overriding any browser session
// restore); a ?repo= deep-link still wins.
$("#repo").value = qp.get("repo") || "leanprover-community/mathlib4";
if(qp.get("pr")){ $("#pr").value = qp.get("pr"); loadPR(); }
refreshConnected();
`;
}
