# The intake validator as a Cloudflare Container

`wikilean-intake` is a small Cloudflare Worker that, every minute, runs one pass of the
intake validator (`scripts/articles/intake_worker.py --once`, `docs/INTAKE.md`) in a
Cloudflare Container. It replaces the per-minute cron on ffmain and the Actions
workflow `.github/workflows/intake-validator.yml` (scheduled every five minutes, but
rarely run by GitHub) once the cutover below is done.

**Why a container.** The checker refuses every interpreter except CPython 3.12.13 or a
later 3.12 (`build_store.interpreter_problem`: its reader scan depends on that
`html.parser`), so a Python Worker (Pyodide) cannot run it. A container runs the same
CPython the workflow does.

**What runs.** The image (`Dockerfile`) holds the validator's files **at the pinned
`VALIDATOR_COMMIT`**, not at the commit the image is built from: a builder stage fetches
that commit from GitHub and the build fails unless `git rev-parse HEAD` is the pin. The
build also fails unless the interpreter passes `interpreter_problem()` and the pinned
checker accepts the repository's own sealed fixture. Dependencies are
`requirements.txt`, a byte-for-byte copy of `.github/intake-validator/requirements.txt`,
installed with `--require-hashes --no-deps`. The container runs as uid 10001.

One pass (`entrypoint.sh`) runs `--once` in a loop until the queue is idle or about 45 s
have passed, then exits 0; a failed `--once` is logged and its exit status is the
pass's. Everything goes to stdout; the token is never printed.

**The Worker** (`src/index.ts`, `src/pass.ts`). The cron wakes one named Durable Object
instance (`intake`), which owns the container. Its storage is the lock: a tick while a
pass holds it answers `busy`, so overlapping crons never run two passes. When the
container exits, the object records the outcome (`ok`, `exit_<n>`, `timeout`,
`start_failed`, `misconfigured`, `lost`) and releases the lock. `ok` and `exit_<n>` come
only from an exit the object saw; a container that died while the object was restarting
(a deploy, an eviction) is `lost`, never `ok`. A pass that runs past
150 s is killed (the container's inactivity timeout; no request ever renews it), and a
lock older than 180 s is stale whatever the runtime says. `GET /health` answers
`{"last_run_at", "last_outcome", "last_ok_at"}` (when the last pass ended, how, and when
the last `ok` pass ended: ISO times, or `null`) and nothing else;
every other path is 404, and no route starts a pass.

| File | What |
|---|---|
| `wrangler.jsonc` | the Worker: cron `* * * * *`, container `basic` × 1, Durable Object and its migration, observability, `WIKILEAN_BASE_URL` |
| `src/index.ts`, `src/pass.ts` | the cron, the Durable Object, the lock and the health record |
| `Dockerfile`, `entrypoint.sh`, `VALIDATOR_COMMIT`, `requirements.txt` | the image |
| `test/` | unit tests (`npm test`): the lock, the health record, no token in `/health` or a log, and the pins |
| `e2e/` | the image against wiki/'s loopback harness (`npm run test:e2e`) |

## Tests

```sh
npm ci && npm run test:ci            # typecheck + unit tests
npm ci --prefix ../../../wiki        # the harness the end-to-end test starts
npm run test:e2e -- --base-url http://127.0.0.1:4273 --python <CPython 3.12.13+ with requirements.txt>
```

The end-to-end test builds the image (podman, or docker; `--image` skips the build),
starts `wiki/e2e/server.ts` on the base URL's port, and seeds the same four submissions
for two agents: one accepted, two rejected for different reasons (`seal`,
`record_set`), and one the checker fails on (`validator_error`: no usable temporary
directory, a read-only container on one side and `tempfile.tempdir` pointing nowhere on
the other). The container validates one copy and `intake_worker.py` at
`VALIDATOR_COMMIT`, outside any container, the other; the verdicts must be
byte-identical apart from the two fields naming the job (its agent and its arrival
time). It also checks that the image's `/opt/validator` is exactly the pin's files and
that the container runs as uid 10001. The base URL is required and must be
`http://127.0.0.1:<port>`; production is refused (`e2e/guard.ts`). CI runs all of it
(`ci.yml`, job `intake-container`).

`wrangler dev` with the container runs under rootless podman only with a shim (podman
lacks `--provenance` and cannot read a Dockerfile from a socket on stdin) and the `runc`
runtime (`crun` refuses the memory swappiness workerd sets). The cron then starts the
container and the health record follows it, but the container cannot reach a loopback
harness from wrangler's container network, and the validator takes plain HTTP only on
loopback, so a full validation through `wrangler dev` is not possible; the end-to-end
test is the full check. wrangler dev also creates the container with the restart policy
`on-failure`, so locally a pass that exits non-zero is restarted by the engine, behind
the Durable Object's back, until the object goes idle.

## One-time setup (the maintainer, in the Cloudflare dashboard)

1. **Workers Paid.** Containers need it (Workers & Pages → Plans).
2. **Connect the repository** (Workers & Pages → Create → Import a repository →
   GitHub → `Deicyde/WikiLean`):
   - Project name `wikilean-intake` (it must match `name` in `wrangler.jsonc`);
   - production branch `main`;
   - root directory `site/ops/intake-container`;
   - build command `npm ci` (the locked dependencies, wrangler among them);
   - deploy command `npx wrangler deploy`;
   - Settings → Build → Build watch paths: include `site/ops/intake-container/*` only;
   - Settings → Build → Branch control: builds for non-production branches **off**.

   The first build builds the image on Cloudflare and pushes it to the account's
   registry; the container can take a few minutes to become available after the first
   deploy. Until the secret is set, every tick records `misconfigured` and starts nothing.
3. **The secret.** Worker → Settings → Variables and Secrets → Add → type Secret, name
   `PIPELINE_TOKEN`, the value the site Worker's bearer has (the same copy the Actions
   secret holds). Or, at a prompt, `npx wrangler secret put PIPELINE_TOKEN --name
   wikilean-intake`. Either deploys a new version of `wikilean-intake` only: the site
   Worker and its promoter are not involved (`docs/SECRETS.md`).
4. **Check it.** After a minute or two,
   `curl https://wikilean-intake.<your-subdomain>.workers.dev/health` shows
   `"last_outcome": "ok"` and a recent `last_ok_at`. The Worker's Logs tab shows each
   tick (`intake: tick: started` / `busy`) and the pass's own lines.

## Cutover

Keep the ffmain cron and the Actions workflow running until this validator has
validated a real submission: its log shows a non-idle line
(`{"ok": true, "id": "sub-…", "state": "accepted"}` or `rejected`) and that receipt has
its verdict. Running all three at once is safe: a job is leased to one validator, and a
lease that is not completed expires and is claimed again. Then, on the maintainer's
word, retire both: remove the ffmain crontab line, and disable the workflow
(`gh workflow disable intake-validator.yml --repo Deicyde/WikiLean`, then delete the file
in a reviewed PR together with this README's mentions of it). The Actions secret
`PIPELINE_TOKEN` stays: the backup and the poller still use it.

## Re-pinning `VALIDATOR_COMMIT`

The pin is in two files, and `test/pin.test.ts` fails CI unless they agree:
`.github/workflows/intake-validator.yml` (`env.VALIDATOR_COMMIT`) and
`site/ops/intake-container/VALIDATOR_COMMIT`. Change both in one reviewed PR, with the
full 40-hex commit; while the ffmain cron still runs, move its checkout to the same
commit. If the checker's dependencies move, regenerate
`.github/intake-validator/requirements.txt` (its header says how) and copy it here
byte for byte (the same test checks). Merging the PR redeploys `wikilean-intake`, whose
next build fetches and verifies the new commit. A merge that touches neither file does
not change what intake accepts.

## Cost

A `basic` instance is 1/4 vCPU, 1 GiB of memory and 4 GB of disk. One tick a minute is
43,200 passes in a 30-day month. Locally an idle pass took 0.5 s and a pass validating
three submissions 1.7 s, so 5 s a pass allows about 4 s for a cold start; 10 s is the
pessimistic case. Memory and disk are billed while the container runs; CPU only for
active use.

| | 5 s a pass (216,000 s a month) | 10 s a pass (432,000 s) |
|---|---|---|
| Memory, $0.0000025/GiB-s, 25 GiB-h (90,000 GiB-s) included | 216,000 GiB-s; (216,000 − 90,000) × $0.0000025 = **$0.32** | 432,000 GiB-s; 342,000 × $0.0000025 = **$0.86** |
| Disk, $0.00000007/GB-s, 200 GB-h (720,000 GB-s) included | 864,000 GB-s; 144,000 × $0.00000007 = **$0.01** | 1,728,000 GB-s; 1,008,000 × $0.00000007 = **$0.07** |
| CPU, $0.000020/vCPU-s, 375 vCPU-min (22,500 vCPU-s) included | about 0.25 vCPU-s a pass (1 s at the instance's 1/4 vCPU) = 10,800 vCPU-s: **$0** | 0.5 vCPU-s a pass = 21,600 vCPU-s: **$0** |
| Total beyond the plan | **about $0.33 a month** | **about $0.93 a month** |

The Worker's 43,200 cron invocations and the Durable Object's requests and duration
(128 MB while a pass runs, about 27,000 GB-s at 5 s a pass) are inside Workers Paid's
included usage. So the validator costs the $5 Workers Paid plan plus well under $1 a
month.
