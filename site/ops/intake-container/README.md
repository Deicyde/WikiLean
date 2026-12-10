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
the other). The container validates one copy and `intake_worker.py`, outside any
container from a full `git archive` of `VALIDATOR_COMMIT`, the other; the verdicts must
be byte-identical apart from the two fields naming the job (its agent and its arrival
time). It also checks that the image's `/opt/validator` is exactly the pin's files the
Dockerfile copies (bar the `__pycache__/` bytecode the build compiles from them) and
that the container runs as uid 10001. The base URL is required and must be
`http://127.0.0.1:<port>`; production is refused (`e2e/guard.ts`). CI (`ci.yml`) runs
the unit tests on every run (job `intake-container`) and the image build and this test
(job `intake-image`) whenever this directory, `.github/intake-validator/`,
`.github/workflows/intake-validator.yml` or `ci.yml` changes, or one of this test's
inputs: `wiki/e2e/`, `wiki/src/submissions.ts`, `wiki/src/agents.ts`,
`wiki/test/helpers/`, `wiki/migrations/`, `wiki/package.json`, `wiki/package-lock.json`
or `scripts/pipeline/fixtures/recordset/`. Both are required when they run.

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
   - root directory `/site/ops/intake-container/`;
   - build command `npm ci` (the locked dependencies, wrangler among them);
   - deploy command `npx wrangler deploy`;
   - Settings → Build → Build watch paths: include paths `site/ops/intake-container/*`,
     exclude paths empty;
   - Settings → Build → Branch control: clear **Enable Preview Builds** (Cloudflare:
     "When enabled, every push to a branch that is not your production branch triggers a
     preview build").

   The syntax is Cloudflare's own (read 2026-12-10). The root directory follows
   [Advanced setups](https://developers.cloudflare.com/workers/ci-cd/builds/advanced-setups/#monorepos):
   "Set the root directory of each Worker to where its Wrangler configuration file is
   located. For example, for `product-service`, the root directory should be
   `/workers/product-service/`." The watch path follows
   [Build watch paths](https://developers.cloudflare.com/workers/ci-cd/builds/build-watch-paths/),
   Example 1, "If you want to trigger a build from all changes within a set of
   directories, such as all changes in the folders `project-a/` and `packages/`", whose
   answer is "Include paths: `project-a/*, packages/*`". That page also says "A wildcard will match
   zero or more characters" and that a push with "3000+ file changes or 20+ commits"
   builds regardless. Neither page says outright that paths are relative to the
   repository rather than to the root directory; both examples are written from the
   repository's top, and so are these. Workers Builds "will use the Wrangler version set
   in your `package.json`"
   ([Configuration](https://developers.cloudflare.com/workers/ci-cd/builds/configuration/)),
   so the pinned 4.172.1.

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

A `basic` instance is 1/4 vCPU, 1 GiB of memory and 4 GB of disk. Containers are billed
per 10 ms while running: memory and disk on the provisioned size, CPU on active use only.
One tick a minute is 43,200 passes in a 30-day month.

**Measured** (the image as built here, `podman run --cpus 0.25 --memory 1g` against the
loopback harness, 12 passes of each kind after one warm-up; CPU from the container's own
cgroup, wall time from `podman run` start to exit):

| Pass | CPU-s (mean, range) | Wall s (mean, range) |
|---|---|---|
| idle (one claim, nothing queued) | 0.19 (0.17–0.21) | 0.87 (0.78–0.95) |
| one job (validate one submission, then one idle claim) | 0.39 (0.32–0.46) | 1.70 (1.40–2.04) |

Almost every minute the queue is empty (submissions are capped at 20 per owner per day),
so the month below is 43,200 idle passes; a one-job pass adds about 0.8 s and 0.2 CPU-s.

| Included (Workers Paid) and rate | at the measured 0.87 s and 0.19 CPU-s a pass | at twice that: 1.74 s and 0.37 CPU-s |
|---|---|---|
| Memory: 25 GiB-h (90,000 GiB-s), then $0.0000025/GiB-s | 43,200 × 0.87 s × 1 GiB = 37,584 GiB-s: **$0** | 75,168 GiB-s: **$0** |
| Disk: 200 GB-h (720,000 GB-s), then $0.00000007/GB-s | 37,584 s × 4 GB = 150,336 GB-s: **$0** | 300,672 GB-s: **$0** |
| CPU: 375 vCPU-min (22,500 vCPU-s), then $0.000020/vCPU-s | 43,200 × 0.186 = 8,035 vCPU-s: **$0** | 16,070 vCPU-s: **$0** |
| Beyond the $5 plan | **$0** | **$0** |

The included allowances run out at about 2.08 s a pass for memory (90,000 / 43,200),
0.52 CPU-s a pass for CPU, and 4.17 s a pass for disk. Past them, each further second a
pass costs about $0.11 a month in memory (43,200 × $0.0000025) and $0.01 in disk, and each
further 0.1 CPU-s a pass $0.09 a month in CPU. Cloudflare's own container start
(scheduling, an image pull on a cold machine) and its CPU speed were not measured and come
on top of the wall times above; read the account's Containers usage after the first days
rather than trusting these totals.

The Durable Object is billed 128 MB of duration while it is active: even awake the whole
month that is 2,592,000 s × 0.125 GB = 324,000 GB-s, inside Workers Paid's included
400,000 GB-s. The 43,200 cron invocations are a small part of the plan's included
requests. Logs (observability is on) are billed under Cloudflare's Observability pricing,
shared across the account, and are not estimated here.

## Known limits

- **Legacy container scheduling.** wrangler (4.172.1) warns on every deploy, the
  maintainer's first Workers Builds log included: "DEPRECATED: Legacy container
  scheduling … Migrate to Durable Object scheduling. Existing applications need code
  changes and a replacement application; changing the setting alone will not migrate
  them. This warning does not block deployment." The warning is expected. The fields
  this Worker needs (`image`, `instance_type`, `max_instances`) are refused under
  `"scheduling_policy": "durable_object"`, and `@cloudflare/containers` 0.3.7 (the latest)
  has no support for it. Moving to `scheduling_policy: "durable_object"` needs a newer
  `@cloudflare/containers` and a replacement application, so it is a later, separate
  change.
