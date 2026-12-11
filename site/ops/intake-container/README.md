# The intake validator as a Cloudflare Container

`wikilean-intake` is a small Cloudflare Worker that, every minute, runs one pass of the
intake validator (`scripts/articles/intake_worker.py --once`, `docs/INTAKE.md`) in a
Cloudflare Container. It replaces the per-minute cron on ffmain and the Actions
workflow `.github/workflows/intake-validator.yml` (scheduled every five minutes, but
rarely run by GitHub) once the cutover below is done. While its switch is on it also
runs the **publish pass**, which adds accepted statement sets to the live articles store
([below](#the-publish-pass)); the switch is off unless the maintainer turns it on.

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
the last `ok` pass ended: ISO times, or `null`) and, once the publish switch has been on,
the publish pass's four fields ([below](#health)), and nothing else;
every other path is 404, and no route starts a pass.

| File | What |
|---|---|
| `wrangler.jsonc` | the Worker: cron `* * * * *`, container `basic` × 2 (the validation pass's and the publish pass's), Durable Object and its migration, observability, and the plain vars `WIKILEAN_BASE_URL`, `WIKILEAN_ARTICLES_ACCOUNT_ID`, `WIKILEAN_ARTICLES_BUCKET`, `WIKILEAN_AUTO_PUBLISH_MINUTES` |
| `src/index.ts`, `src/pass.ts` | the cron, the Durable Object, the two passes' locks and health records, the switch |
| `Dockerfile`, `entrypoint.sh`, `VALIDATOR_COMMIT`, `requirements.txt` | the image; `entrypoint.sh` runs the publish pass when `WIKILEAN_PASS=publish` |
| `test/` | unit tests (`npm test`): the locks, the health records, the switch and the publish pass's interval, no secret in `/health` or a log, and the pins |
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

## The publish pass

`scripts/articles/auto_publish.py pass`, at the same `VALIDATOR_COMMIT`, publishes each
statement set intake accepts for an enrolled extraction package by adding its article(s) to
the live articles store (`docs/INTAKE.md`, "Statement sets into the store";
`docs/ARTICLES.md` section 6, "Automatic publishing of accepted statement sets"). A pass
reads the bucket, finishes or undoes an unfinished publish if there is one, asks the claims
API about each enrolled run it has not yet published, refused or found in conflict, and
publishes **at most one set**, journaled under `auto-publish/` in `wikilean-articles`. It is
bounded at 100 s (`WIKILEAN_PUBLISH_SECONDS`) and writes nothing unless at least 40 s of
that are left; the container's 150 s kill is the hard bound.

**Separate from validation.** The publish pass runs in its own Durable Object instance,
`publish`, with its own lock (`publish_lock`), its own health record and its own container
(`max_instances` 2): it never runs inside a validation pass and never makes one wait. The
cron wakes it at most every `WIKILEAN_AUTO_PUBLISH_MINUTES` (5) minutes, counted from its
last start, and only while the switch is on. With the switch off or missing, the Worker
does not touch the `publish` instance's container, and the validation pass is the pass it
always was. The container gets the switch, `PIPELINE_TOKEN`, the base URL, the R2 token,
the account id, the bucket and the budget as environment variables, never on a command
line. Outcomes: `ok` (exit 0: published one set, recorded one as refused or in conflict, or
had nothing to do; the log line `{"ok": true, "outcome": …}` says which), `misconfigured`
(a setting missing; exit 78, which is also what an image whose pinned files have no
`auto_publish.py` gives), `exit_2` (it refused to write: the live store is not as expected,
or another writer moved it), `exit_1`, `exit_3`, `timeout`, `start_failed` and `lost`, as
for the validation pass.

### The switch

The secret `WIKILEAN_AUTO_PUBLISH`. The pass runs only while it is exactly `on`; a missing
secret, or any other value, is off. A secret, because secrets survive every Workers Builds
redeploy from `main`, where a `vars` entry is replaced by each deploy (`keep_vars` only keeps
variables set in the dashboard, and would keep any stale one too); and a var with the
secret's name would delete the secret on the next deploy, so `wrangler.jsonc` never names
it (`test/pin.test.ts`). One command at a prompt, no PR, no site release:

```sh
cd site/ops/intake-container
npx wrangler secret put WIKILEAN_AUTO_PUBLISH --name wikilean-intake      # type: on
npx wrangler secret delete WIKILEAN_AUTO_PUBLISH --name wikilean-intake   # off
```

Each deploys a new version of `wikilean-intake` only, within a minute. Turning it off stops
the next tick from waking the publish pass; one already running finishes (at most 150 s)
and leaves the store consistent. Off does not undo anything: roll back or drop with the
tools below.

### /health

Once the switch has been on, `/health` also has `publish_switch` (`on` or `off`),
`publish_last_run_at`, `publish_last_outcome` and `publish_last_ok_at`. Until then it is
the three validation fields alone. No secret, no account id and nothing else is in it.

### Operator tools

From the Mac, with `upload_store.py`'s credential rules (`scripts/articles/UPLOAD.md`), each
a dry run until `--execute`; `--bucket wikilean-articles --account-id <id>
--credentials-file <file>` on each:

| Command | What |
|---|---|
| `auto_publish.py status` | the live version, every journaled version, each run published (and whether still live), pending, refused or in conflict |
| `auto_publish.py plan` | a whole pass against the live bucket and site (`PIPELINE_TOKEN` read at a prompt) that judges every done run and writes nothing; use it before switching on |
| `auto_publish.py rollback --to <n>` | restore version `n` exactly, the base (version 0, `tierA-b1`) included: its objects from the bucket or the journal, `current.json` last, then delete only the `articles/v1/` objects its manifest does not list; the journal is kept |
| `auto_publish.py drop --run <run>` | a new version without that run's set (the other sets added since the base kept), then prints, without running it, the bearer command that re-opens the package |
| `auto_publish.py rebuild-inputs --out <dir>` | the sealed sets the live store holds and their tagging universe, with the builder arguments a later full build must add |
| `auto_publish.py enroll --wave-id <w> --envelopes <kit>/envelopes.tsv` | enroll a wave's runs; `enrollment` writes the same object locally, for `wrangler r2 object put` (what the publish kit does) |
| `auto_publish.py forget --run <run>` | let the next pass look again at a run recorded as refused or in conflict |

A run recorded as refused or in conflict stays so until `forget`; a dropped run is never
published again by the pass (publish a re-cut set of it by hand, `docs/INTAKE.md`).

### Cost

Estimated, not measured: the publish pass has not run on Cloudflare. An idle publish pass
(nothing done among the enrolled runs: about 20 claims reads and a few bucket reads) is
taken as 3 s and 0.5 CPU-s, every 5 minutes: 8,640 passes in a 30-day month, 25,920 GiB-s of
memory, 103,680 GB-s of disk and 4,320 vCPU-s. Beside the validation pass's month above
(37,584 GiB-s, 150,336 GB-s, 8,035 vCPU-s) that is 63,504 GiB-s of the included 90,000,
254,016 GB-s of 720,000 and 12,355 vCPU-s of 22,500: **$0** beyond the plan. A pass that
publishes reads the whole store back (about 40 MB for `tierA-b1`) and writes a few hundred
objects the first time (every article is stamped once), and a handful after; there are at
most a few a day. R2 operations: an idle pass is about 4 Class B reads and 1 Class A list,
about 43,000 Class B and 8,640 Class A a month, inside R2's free 10 million and 1 million.
Read the account's Containers and R2 usage after the first days.

## Rollout runbook

In this order. Nothing before step 6 publishes anything.

1. **Merge PR A** (the code). Workers Builds redeploys `wikilean-intake`: its image is still
   built from the old `VALIDATOR_COMMIT`, which has no `auto_publish.py`, and the switch is
   not set. Check: `/health` shows the three fields only, and the Logs tab shows
   `intake: tick: started` each minute and no `publish tick`.
2. **Re-pin with PR B**: both pins (`.github/workflows/intake-validator.yml` and
   `VALIDATOR_COMMIT`) to PR A's squash commit, in one reviewed PR. After it merges, the
   image build fetches that commit and its `verify_statements.py --check-imports` imports the
   publisher too. Check `/health` and the next Actions run; move the ffmain cron checkout to
   the same commit if it still runs.
3. **The R2 token** (the maintainer, in the dashboard): R2 → Manage API tokens → Create,
   permission **Object Read & Write**, applied to **`wikilean-articles` only**, with an expiry
   (90 days). Enter its two values at prompts, never on a command line:

   ```sh
   cd site/ops/intake-container
   npx wrangler secret put WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID --name wikilean-intake
   npx wrangler secret put WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY --name wikilean-intake
   ```

   For the Mac's tools, put a token's pair in a 0600 file as `scripts/articles/UPLOAD.md`
   says: a second token of the same scope (so each can be revoked alone), or the same one.
   Record each expiry in `docs/SECRETS.md`'s register.
4. **Enroll wave 1** (`ext-w1-001` … `ext-w1-020`), from a checkout of main after PR A, with
   wrangler's login:

   ```sh
   python3 scripts/articles/auto_publish.py enrollment --wave-id w1 \
     $(for n in $(seq -w 1 20); do printf -- '--run ext-w1-0%s ' "$n"; done) --out /tmp/w1-enrollment.json
   (cd wiki && npx wrangler r2 object put wikilean-articles/auto-publish/runs/w1.json \
     --file /tmp/w1-enrollment.json --content-type application/json --remote)
   ```

   (or `auto_publish.py enroll --wave-id w1 --run … --bucket wikilean-articles --account-id
   <id> --credentials-file <file> --execute`). Later waves' publish kits enroll themselves.
5. **Plan**, from the Mac, with the pipeline bearer read at a prompt:

   ```sh
   read -rs PIPELINE_TOKEN; export PIPELINE_TOKEN
   python3 scripts/articles/auto_publish.py plan --bucket wikilean-articles \
     --account-id <id> --credentials-file <file>
   unset PIPELINE_TOKEN
   ```

   It must say `would_publish` for `ext-w1-001` (E, the mathematical constant), name the
   other runs not done yet or why each is refused, print `0 writes`, and say how long the
   reading took (a pass has 100 s). Read the set's statements before switching on: they go
   live as they are.
6. **Switch on**: `npx wrangler secret put WIKILEAN_AUTO_PUBLISH --name wikilean-intake`, type
   `on`.
7. **Check**, within about five minutes and then one more for the Worker's cache:
   `/health` shows `publish_last_outcome` `ok`; `auto_publish.py status` shows version 0
   (base, `tierA-b1`) and version 1 (add, `ext-w1-001`); `GET /api/articles/current` lists 49
   entries and the set among `record_sets`, with `not_checked` counted apart from
   `not_formalized`; and E's article (`/articles/<pageid>`) says its statements are
   **not checked yet**, with no "not formalized" among them.

**To turn it off:** `npx wrangler secret delete WIKILEAN_AUTO_PUBLISH --name wikilean-intake`.
To take a set down: `auto_publish.py drop --run <run> --execute`. To go back to the store
before any automatic set: `auto_publish.py rollback --to 0 --execute`.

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
- **The publish pass on Cloudflare is untested.** Its unit tests drive the Worker over a
  stand-in runtime, and `scripts/articles/test_auto_publish.py` drives the publisher against a
  loopback S3 server that checks SigV4 and evaluates conditional writes. Neither measures R2's
  latency from a container: if the first publish (every article stamped) does not fit in its
  100 s, the pass stops before writing and tries again, so it would never publish; `plan`'s
  reading time is the warning.
