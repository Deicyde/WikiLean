export interface Env {
  DB: D1Database;
  RENDER_CACHE: KVNamespace;
  WP_HTML: KVNamespace;
  // Optional dedicated namespace for /review GitHub user tokens (review.ts
  // reviewTokenStore). Unbound, the tokens stay in RENDER_CACHE. Not in
  // wrangler.jsonc: the maintainer creates it and adds the binding
  // (docs/SECRETS.md, "P1: seal review tokens and give them their own KV
  // namespace"). KV access is account-wide, so REVIEW_TOKEN_KEY, not the
  // namespace, is what keeps a KV reader from the tokens.
  REVIEW_TOKENS?: KVNamespace;
  ASSETS: Fetcher;
  EDIT_LIMITER: {
    limit: (opts: { key: string }) => Promise<{ success: boolean }>;
  };
  // Anonymous flag-report limiter, keyed flag:<CF-Connecting-IP> (an IPv6 /64,
  // limiterIp in security.ts; the flag endpoint has no auth, so the user-keyed
  // EDIT_LIMITER can't cover it). It also caps the CSP report sink under
  // csp:<CF-Connecting-IP> keys (security.ts) and the /review loads the server's
  // GitHub token pays for, a signed-in reader's too, under
  // review:<CF-Connecting-IP> keys (review.ts): separate counters, shared limit
  // and period.
  FLAG_LIMITER: {
    limit: (opts: { key: string }) => Promise<{ success: boolean }>;
  };
  // Looser limiter for API/bearer brain-edge writes (scripts + agents post in
  // bursts). Keyed brainapi:<user.id>. Browser brain-edge writes use EDIT_LIMITER.
  BRAIN_API_LIMITER: {
    limit: (opts: { key: string }) => Promise<{ success: boolean }>;
  };
  // Anonymous /mcp JSON-RPC limiter, keyed mcp:<CF-Connecting-IP> (an IPv6 /64). Optional so
  // deploys predating the binding fall back to BRAIN_API_LIMITER (mcp.ts). The plane's
  // anonymous reads take the same budget under their own keys (articles.ts readAllowed):
  // articles-q:<ip> for a ?q= search, articles-read:<ip> for an article page and its JSON views,
  // articles-meta:<ip> for the small JSON objects (current.json, the universe, an index shard).
  MCP_LIMITER?: {
    limit: (opts: { key: string }) => Promise<{ success: boolean }>;
  };
  // Per-user repo-registration write limiter (/api/repos), keyed
  // repos:<user.id>. Optional so deploys predating the binding fall back to
  // EDIT_LIMITER (repos.ts).
  REPO_LIMITER?: {
    limit: (opts: { key: string }) => Promise<{ success: boolean }>;
  };
  // Community-tag writes on the articles overlay (articles.ts, the three tag
  // routes), 60/min, keyed tag:<user.id> for an established editor and
  // tagnew:<user.id> for a newcomer, who therefore gets a tenth of the budget
  // (articles-overlay.ts tagLimitKey). Agents are NOT keyed here: all of one
  // person's agents share PR #126's single 30/min EDIT_LIMITER key, so minting
  // agents buys no more writes. Optional so a deploy predating the binding
  // falls back to EDIT_LIMITER.
  TAG_LIMITER?: {
    limit: (opts: { key: string }) => Promise<{ success: boolean }>;
  };
  // The newcomer half of the same control, 6/min keyed tagnew:<user.id>. A
  // Cloudflare rate-limit binding carries one limit, so the plan's two burst
  // budgets are two bindings. Optional, falling back to TAG_LIMITER.
  TAG_NEW_LIMITER?: {
    limit: (opts: { key: string }) => Promise<{ success: boolean }>;
  };

  // The formalization reader's store (docs/ARTICLES.md): an R2 bucket holding the static
  // tree scripts/articles/build_store.py writes (keys articles/v1/...), which
  // wrangler.jsonc binds to the private bucket wikilean-articles (docs/ARTICLES.md
  // section 6). Read-only, and optional so a config or test harness without it
  // keeps working: when unbound every articles route but the feedback export (D1
  // only) answers 503 "articles store not configured", and article pages show no
  // articles box.
  ARTICLES?: R2Bucket;

  // The contributor bucket (src/bundles.ts): the declaration-index bundles outside
  // contributors download with an agent token, under index/v1/<manifest sha256>/,
  // which scripts/articles/upload_contrib.py puts there. wrangler.jsonc binds it to
  // the private bucket wikilean-contrib, a bucket of its own because an R2 token is
  // scoped to buckets and the articles upload must not be able to overwrite a bundle.
  // Read-only, and optional: unbound, every download route answers 503 "not configured".
  CONTRIB?: R2Bucket;

  AUTH_MODE: string; // "dev" (cookie stub) | "oauth" (better-auth)

  // Cloudflare Turnstile, which gates a NEW account's FIRST overlay edit and
  // nothing after it (articles-overlay.ts verifyTurnstile). The site key is
  // public configuration — a plain var in wrangler.jsonc, rendered into the
  // widget; the secret is a Worker secret, listed by name in docs/SECRETS.md
  // and never a value anywhere. Both optional: without the site key no widget
  // is rendered, and without the secret the check is skipped and logged, so a
  // deployment the maintainer has not yet given keys still takes edits under
  // the other controls (account required, the burst and daily caps, the brake).
  TURNSTILE_SITE_KEY?: string;
  TURNSTILE_SECRET?: string;

  // Worker Version identity for GET /api/version (src/version.ts), from the
  // wrangler.jsonc version_metadata binding. Optional: without it (e.g. the
  // test harness) the route reports nulls.
  CF_VERSION_METADATA?: WorkerVersionMetadata;

  // Shared bearer secret for the moderation pipeline (site/moderate.py).
  // Optional: when unset, the bearer branch in getUser is disabled entirely.
  // Single-token scheme by decision — graduate to an api_tokens table when a
  // second token-holder exists.
  PIPELINE_TOKEN?: string;

  // Salt for the research export's user pseudonyms (GET
  // /api/research/export.jsonl). Optional secret: when unset the export falls
  // back to PIPELINE_TOKEN, which keeps the pseudonyms already published stable.
  // Setting it rotates every pseudonym once (docs/SECRETS.md).
  RESEARCH_EXPORT_SALT?: string;

  // better-auth (used when AUTH_MODE === "oauth"). Sign-in identifies a person
  // and keeps none of the provider's OAuth tokens (auth.ts NO_OAUTH_TOKENS).
  BETTER_AUTH_SECRET?: string;
  BETTER_AUTH_URL?: string;
  GITHUB_CLIENT_ID?: string;
  GITHUB_CLIENT_SECRET?: string;
  GOOGLE_CLIENT_ID?: string;
  GOOGLE_CLIENT_SECRET?: string;

  // GitHub token for the /review tool's READ calls (PR diff, comments, file
  // contents, /markdown). Authenticated reads get 5000/hr vs the shared 60/hr
  // unauthenticated limit a single page load would blow. A no-scope classic PAT
  // (or fine-grained read-only) suffices — it only reads public PRs. Every
  // /review load reads with it, signed in or not (no reader's own GitHub token
  // is read, and sign-in stores none: auth.ts), of the repositories in review.ts
  // SERVER_TOKEN_REPOS only (any other gets a 403 before any call), within a
  // per-address budget (FLAG_LIMITER), and at most review.ts MAX_GITHUB_CALLS
  // calls a load. Posting uses the reviewer's own "Connect GitHub" token (the
  // REVIEW_GITHUB_* app below), never this one.
  GITHUB_API_TOKEN?: string;

  // Dedicated GitHub *App* for the /review tool's POSTING flow only — kept SEPARATE
  // from the wiki login (GITHUB_CLIENT_ID above stays identity-only). Register a
  // GitHub App (NOT an OAuth app) with: permission "Pull requests: Read & write" +
  // "Issues: Read & write" (the top-level summary is an issue comment); user
  // authorization callback {BETTER_AUTH_URL}/review/auth/callback; "Request user
  // authorization (OAuth) during installation" optional. CLIENT_ID/SECRET are the
  // App's. A reviewer who clicks "Connect GitHub" grants ONLY PR-comment write (via
  // a user-to-server token), never public_repo. To post into an org the App must be
  // INSTALLED there; APP_SLUG builds the install URL shown when a post is blocked.
  REVIEW_GITHUB_CLIENT_ID?: string;
  REVIEW_GITHUB_CLIENT_SECRET?: string;
  REVIEW_GITHUB_APP_SLUG?: string;
  // Personal-token posting (option A): a classic PAT (public_repo) that posts the
  // PR comments so they land WITHOUT the org installing the App — classic PATs are
  // exempt from OAuth-App restrictions. SECURITY: used ONLY for its owner — the
  // submitter must be connected AS the PAT account — so this public endpoint can't
  // post through it on anyone else's behalf. Comments appear from the PAT owner.
  // Its owner's login is looked up once and cached (review.ts postingPatLogin), so
  // a connected stranger's requests do not spend the token's rate limit.
  REVIEW_POSTING_PAT?: string;
  // Seals /review GitHub user tokens at rest (review.ts sealReviewTok): with it
  // set, a stored token is AES-GCM ciphertext bound to its cookie id, under a
  // KV key that is a digest of the cookie id. At least 32 characters
  // (`openssl rand -base64 48`). Unset, tokens stay plaintext JSON. Rotating it
  // signs reviewers out of /review posting (their stored tokens no longer open).
  REVIEW_TOKEN_KEY?: string;
}
