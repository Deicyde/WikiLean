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
165 s is killed (the container's inactivity timeout; no request ever renews it), and a
lock older than 180 s is stale whatever the runtime says. `GET /health` answers
`{"last_run_at", "last_outcome", "last_ok_at"}` (when the last pass ended, how, and when
the last `ok` pass ended: ISO times, or `null`) and, once the publish switch has been on,
the publish pass's four fields ([below](#health)), and nothing else;
every other path is 404, and no route starts a pass.

| File | What |
|---|---|
| `wrangler.jsonc` | the Worker: cron `* * * * *`, container `basic` × 2 (the validation pass's and the publish pass's), Durable Object and its migration, observability, and the plain vars `WIKILEAN_BASE_URL`, `WIKILEAN_ARTICLES_ACCOUNT_ID`, `WIKILEAN_ARTICLES_BUCKET`, `WIKILEAN_AUTO_PUBLISH_MINUTES`, `WIKILEAN_PUBLISH_MAX_REPLACED` |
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
full 40-hex commit. If the checker's dependencies move, regenerate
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
API which enrolled runs it has not yet published, refused or found in conflict are done, and
publishes **at most five sets** (`SETS_PER_PASS`), one after another, each a version of its own
journaled under `auto-publish/` in `wikilean-articles`; its clock usually stops it sooner. It is
bounded at 140 s (`WIKILEAN_PUBLISH_SECONDS`, set in `src/pass.ts`: the most the publisher takes)
and starts writing only with at least 40 s of that left; once writing, it stops before
`current.json` if less than 10 s are left (the next pass undoes what it wrote). The container's
165 s kill is the hard bound. Its log line says how many writes the publish made and how long
they took (`written   <n> writes in <s> s`).

**What fits in a pass.** Until December 2026 a pass read the whole store back for each set and wrote
one object at a time. With 240 to 280 articles in the store, one that published a six-article set
then took about 70 to 82 s: 15 s of asking, about 10 s of reading the store back and 38 to 52 s of
writing. Others ran out of the 100 s they had while writing, and the next pass only undid them. A
pass now reads back what changed and writes several objects at a time (below), so its time no
longer grows with the store. In a rehearsal with delays of 60 ms a read and 900 ms a write, not
measured on Cloudflare, a six-article set took about 33 s and a ten-article set about 36 s at 283,
700 and 2,000 articles alike, and 50 and 53 s at 2,000 when nothing was remembered yet. Asking about
many runs that are not done comes on top, up to 42 s. Once a set is published the pass starts another
whenever 40 s are left. If it cannot finish that one, the next pass undoes it and a later one
publishes it.

**Many runs, and a large store.** The pass asks the claims API about 6 runs at a time
(`LOOKUPS`), for at most 30% of its budget, half that once it has found a done run. If it runs
out of that time it records where it got to (`looked_to` in `state.json`) and the next pass goes
on from there, so a run is reached however many are waiting; the pass's log line counts them
(`asked     <n> not done, <n> to fetch, <n> left for a later pass`). Such a pass that found
nothing done ends `ok`, with `not_asked` in its JSON line.

Before each publish it lists the live store and holds every object to the manifest by sha256. It
reads objects back 8 at a time (`READERS`), each thread over a connection of its own, but not one
that a pass has read already: `auto-publish/verified.json` keeps, for each object read back, its
ETag and its sha256, and while the bucket still lists it under that ETag (the MD5 of the bytes
that were read) and the manifest still names that sha256, it is not read again. So a pass reads
the few objects changed since the last one, and 64 of the others (`RECHECKED`, those read longest
ago first), whatever the size of the store. The file is a cache. If it is missing, damaged or
cannot be read, the pass says so (`verified  …`) and reads the store again; delete it to make the
next pass do that. An object uploaded in parts has no such ETag and is read by every pass. When
there is more to read than a pass has time for (no cache yet, or a store built anew), the pass
keeps what it has checked, ends `exit_3` (`time budget`), and the next goes on from there.

**How a set is written.** The writes that do not need each other are made 8 at a time (`WRITERS`),
each thread over a connection of its own, one group after another: the journal's files, then
`version.json`; the new articles; the index shards; then `manifest.json` and `current.json`, alone.
A group is begun only when every write of the one before is answered. When one fails, or the time
runs short, no more are begun and none is tried again, those already sent are waited for, and only
then does the pass end its lease, so nothing of it lands after the next pass has undone it. A six-article set is about 50
writes and a ten-article one about 70. Made one at a time, as they were before, those of six
articles took 38 to 52 s on the live store (25 December 2026); the `written` line shows what they
take now.

**A run that fails.** When fetching one run fails (the claims API or the accepted body
answering otherwise than it should), the pass counts it in `state.json` (`status` shows
`FAILING, <n> pass(es) in a row`) and goes on to the next done run. A run whose publish stopped
before `current.json` (the time ran short while writing, or the pass was killed) is counted by
the pass that undoes it, and keeps its count, whatever its later fetches do, until it is
published. Done runs are tried in order
of that count, then run id, so a failing run is tried after the others on the next pass. A
run that fails fast never holds up the others. One whose fetch hangs until its timeout (60 s
for a claims call) can use up the rest of that pass's budget, so the runs after it wait for
the next pass, where they come first. A pass in which a run failed and nothing was published
exits 3, naming each failing run and its count; `forget` resets a count.

**The first publish runs from the Mac.** In the container a publish may replace at most
`WIKILEAN_PUBLISH_MAX_REPLACED` existing store objects (a plain var, default **12**). A
steady-state add replaces `current.json`, `manifest.json` and the index shards its titles land
in: 5 for the real `ext-w1-017` added after `ext-r1-001`. The first set onto a store with no
statement set also stamps every located article and shard (`docs/ARTICLES.md` section 6): 65
objects of the live `tierA-b1` store. The pass refuses such a publish before it writes
anything, settles nothing, and exits 4, which the Worker records as
`first_publish_from_mac`; the operator runs that one publish from the Mac (runbook step 5b).

**Separate from validation.** The publish pass runs in its own Durable Object instance,
`publish`, with its own lock (`publish_lock`), its own health record and its own container
(`max_instances` 2): it never runs inside a validation pass and never makes one wait. The
cron wakes it at most every `WIKILEAN_AUTO_PUBLISH_MINUTES` (2) minutes, counted from its
last start, and only while the switch is on. A pass still running then is left alone, and the
next starts at the first tick after it ends. With the switch off or missing, the cron does
not wake the `publish` instance and nothing starts its container; `GET /health` reads that
instance's record, which wakes its Durable Object but not its container. The validation pass
is the pass it always was. The container gets the switch, `PIPELINE_TOKEN`, the base URL, the
R2 token, the account id, the bucket, the budget and the replace limit as environment
variables, never on a command line. Outcomes: `ok` (exit 0: published a set or several, recorded one
as refused or in conflict, or had nothing to do; the log line `{"ok": true, "outcome": …}`
says which, with a `sets` list when it handled several), `first_publish_from_mac` (exit 4, above), `publish_running` (exit 5: an
unfinished publish whose lease is current, below, which the pass leaves alone and writes
nothing), `over_replace_limit` (exit 6, below), `misconfigured` (a setting missing;
exit 78, which is also what an image whose pinned files have no `auto_publish.py` gives),
`exit_2` (it refused to write: the live store is not as expected, or another writer moved
it), `exit_1` (the bucket did not match after writing began, or the pass lost its lease),
`exit_3` (a request failed, a
run's fetch failed, or the time ran short), `timeout`, `start_failed` and `lost`, as for the
validation pass.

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
the next tick from waking the publish pass; one already running finishes (at most 165 s; its
lock lasts 180 s). Off undoes nothing.

**The lease.** A publish writes `auto-publish/pending.json` before it touches the store, with a
lease (`lease_until`) on its own clock: about 180 s ahead, renewed about every 30 s while it
writes, each renewal `If-Match` the `pending.json` it last wrote. Before every write it checks
its lease, and it stops at once, writing nothing more, if the lease has passed (a laptop that
slept) or a renewal is refused (another tool took the publish over). Where the lease is renewed, a
write made beside others is not sent while less than 120 s of it are left (the longest one request
waits for an answer): it waits for the renewal. Once it holds the lease a publish also reads
`state.json` again, and stops before it writes anything if another publisher changed it. A container pass's lease
ends at most 10 s after its 140 s budget, inside its 165 s kill, so the next pass after a killed
one finds it passed. While a lease is current every tool leaves `pending.json` alone: the pass
exits 5 (`publish_running`), and `recover`, `publish`, `rollback`, `drop` and `upload_store.py`
refuse, saying who holds the lease and until when. `status` says the same, and shows the run
being published as `being published`. A publisher that stops on an error ends its own lease, so
only one that was killed, or interrupted (Ctrl-C) with writes still on their way, makes the others
wait. A `lease_until` more than 240 s (the lease and a 60 s
margin) ahead of the reader's clock was stamped by a wrong clock and is not taken as a live lease:
`recover`, and the container pass, act on it and say so, and `status` gives the `recover` command.

If `status` still shows a `pending` line and says the lease has ended, a publish was cut short,
and `rollback` and `drop` refuse until it is cleared. There are two ways out: turn the switch on
until `status` shows no `pending` line (the next pass finishes or undoes it), or run `recover`
from the Mac (below). `recover --force` acts on a current lease, and is only for one known to be
dead (the Mac that held it is off, say). Then roll back or drop with the tools below. If that
publisher was in fact still writing, it stops at its check before `current.json`, but can leave
objects under the live `current.json` with no `pending.json`: no pass undoes them, every pass
refuses, and its message names the repair, `auto_publish.py rollback --to <the live version>
--execute` (the version `status` shows as live).

### /health

Once the switch has been on, `/health` also has `publish_switch` (`on` or `off`),
`publish_last_run_at`, `publish_last_outcome` and `publish_last_ok_at`. Until then it is
the three validation fields alone. No secret, no account id and nothing else is in it.

### Operator tools

They run from the Mac, from a checkout of `main` after PR A, with `upload_store.py`'s
credential rules (`scripts/articles/UPLOAD.md`: the R2 pair in a 0600 `--credentials-file`, or
in the environment, never on a command line). Each is a dry run until `--execute`. They need
**CPython 3.12.13 or a later 3.12** with the repository's `requirements-ci.txt` (`interpreter_problem`
refuses any other interpreter, exit 78), every subcommand included. The repository's convention
for the operator's interpreter is `WIKILEAN_PYTHON` (`docs/BRAIN-RELEASE-RUNBOOK.md`), so, once:

```sh
python3.12 -m venv ~/wikilean-venv          # a CPython 3.12.13 or later 3.12
~/wikilean-venv/bin/pip install -r requirements-ci.txt
export WIKILEAN_PYTHON=~/wikilean-venv/bin/python
"$WIKILEAN_PYTHON" -c 'import sys; print(sys.version)'
```

Every command below is run from the checkout's root. `enrollment` writes a local file and
takes no bucket arguments; every other subcommand takes `--bucket wikilean-articles
--account-id <account-id> --credentials-file <file>`, written out in full each time.

| Command | What |
|---|---|
| `status` | the live version, every journaled version, each run published (and whether still live), pending, failing, refused, in conflict or dropped, and any unfinished publish |
| `plan` | a whole pass against the live bucket and site (`PIPELINE_TOKEN` from the environment) that judges every done run, names each run not done yet, says when a publish must run from the Mac, and writes nothing; use it before switching on |
| `publish [--run <run>]` | one pass, of one set, from the Mac with no container clock and no replace limit: the first, stamping publish (step 5b). With `--run`, that run's set or none. `PIPELINE_TOKEN` is read at a hidden prompt. A dry run until `--execute`; refused while another publish's lease is current |
| `recover` | an unfinished publish (`pending.json`) whose lease has passed: finished when its `current.json` is live, undone when the old one is, exactly as a pass would. An undone attempt's journal files stay until the next publish takes its number. With `--abandon`, for a publish no tool can finish or undo, it prints what deleting `pending.json` leaves behind, then (with `--execute`) deletes it. `--force` acts on a lease known to be dead |
| `rollback --to <n>` | restore journaled version `n` exactly, the base (version 0, `tierA-b1`) included: its objects from the bucket or the journal, `current.json` last, then delete only the `articles/v1/` objects its manifest does not list; the journal is kept. A run whose set version `n` holds is recorded as `published` again, even if it was dropped or forgotten since |
| `drop --run <run>` | a new version without that run's set, its record set included (the other sets added since the base and still live kept). Every page that holds no statement goes too, whichever run it is of, because the builder makes no such page any more, and so does a statement set left with no page; the dry run names each (`also out`). It first reads the whole journal: some 20 minutes and 800 MB with a thousand versions, in the dry run and again with `--execute`. If a pass publishes a set meanwhile it stops (exit 2, nothing written), so turn the switch off first. Then prints, without running it, the bearer command that re-opens the package |
| `locate --record-set <dir> [--record-set <dir> ...]` | put sealed record sets in place of the live statement sets their locate runs were planned from, a version each: their statements get their results. A set that does not match its statement set is refused and the next is tried (exit 2); two for one run are refused before anything is written, and a run already located needs `unlocate` first. The switch off until this container's `VALIDATOR_COMMIT` has `locate` too (`docs/ARTICLES.md` section 6, "Two publishers") |
| `unlocate --run <run>` | a new version with that run's statement set back in place of its record set, "Not checked yet" again, and everything else as it is, but for the pages that hold no statement, which go as with `drop`. It reads for as long as `drop` does |
| `reader --reader-html <file> [--reader-html <file> ...]` | give live articles their marked revisions, so that their pages show the whole article instead of the list of its statements: a version for each file, each page held to the builder's own check. A page that does not check refuses its file and the next is tried (exit 2); a file that is live already writes nothing. After an article's `locate`, never before. Once one is attached, run `drop`, `unlocate` and `rebuild-inputs` only from a checkout that has `reader` (`docs/ARTICLES.md` section 6, "The full article"); the container may be older. After an interruption: the next pass or `recover --execute` (never `--abandon`), then the same files again. The way back: `scripts/articles/UPLOAD.md`, "The full article" |
| `rebuild-inputs --out <dir>` | the sealed sets the live store holds and their tagging universe, with the builder arguments a later full build must add; a statement set no live page shows a statement of is left out of them, and named. The marked revisions attached with `reader` go to `<dir>/reader-html.json` |
| `enroll --wave-id <w> --envelopes <kit>/envelopes.tsv` | enroll a wave's runs (an enrollment only grows) |
| `enrollment --wave-id <w> --run <run> ... [--existing <file>] --out <file>` | write a wave's enrollment object locally, for `wrangler r2 object put` (what the publish kit does); with `--existing` (the bucket's copy), refused if it leaves out a run of it |
| `forget --run <run>` | let the next pass look again at a run recorded as refused or in conflict, a failing run, or a published run that is no longer live (rolled back). A dropped run needs `--republish-dropped` as well: the next pass then publishes its accepted set again, the same set unless the package was cut again. A run whose set is live is dropped, never forgotten |

For example:

```sh
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py status --bucket wikilean-articles \
  --account-id <account-id> --credentials-file <file>
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py recover --bucket wikilean-articles \
  --account-id <account-id> --credentials-file <file>            # then again with --execute
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py drop --run <run> --bucket wikilean-articles \
  --account-id <account-id> --credentials-file <file>            # then again with --execute
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py rollback --to 0 --bucket wikilean-articles \
  --account-id <account-id> --credentials-file <file>            # then again with --execute
```

**What the pass does with each run.** A run recorded as refused or in conflict stays so until
`forget`. A dropped run is never published again by the pass, unless `forget
--republish-dropped` re-arms it (publish a re-cut set by hand otherwise, `docs/INTAKE.md`). A
rollback leaves the runs it took out recorded as `published`: `status` marks each `published,
NOT LIVE`, and the pass does not publish it again. To bring one back, roll forward to a
version that holds it (`rollback --to <n>`), or `forget` it so that the next pass publishes its
set as a new version. A rollback or drop is visible within a minute: each Worker isolate keeps
`current.json` and the index shards it read for up to 60 s, so for that long an isolate may
still list an article that is gone, and its page answers 404.

### Cost

Estimated from the times above, not read from a bill. An idle publish pass with few runs to ask
about (about 20 claims reads and a few bucket reads) is taken as 3 s and 0.5 CPU-s, every
2 minutes: 21,600 passes in a 30-day month, 64,800 GiB-s of memory, 259,200 GB-s of disk and
10,800 vCPU-s. Beside the validation pass's month above (37,584 GiB-s, 150,336 GB-s, 8,035
vCPU-s) that is 102,384 GiB-s of the included 90,000, 409,536 GB-s of 720,000 and 18,835 vCPU-s
of 22,500: about **$0.03** a month beyond the plan. While hundreds of enrolled runs are not done,
an idle pass asks for up to 42 s (30% of its budget): a whole month of 45 s passes is 972,000
GiB-s, about $2.50 of memory and disk. A pass that publishes runs for up to about 150 s. The most
the publish container can cost is one running without a break: 86,400 GiB-s a day, $0.22 of
memory, $0.02 of disk and at most $0.43 of CPU (all of its 1/4 vCPU), under $0.70 a day.

The interval was 5 minutes and the budget 100 s until December 2026: one set a pass, about ten
an hour, fell behind the sets intake accepted. A pass that publishes reads what changed since the
last one and 64 objects more (the whole store, about 40 MB for `tierA-b1`, when it has no
`verified.json`), and writes each new article, the index shards, `manifest.json`,
`current.json` and their journal copies (the first, stamping publish runs from the Mac). R2
operations: an idle pass is about 4 Class B reads and 1 Class A list, about 86,000 Class B and
21,600 Class A a month, inside R2's free 10 million and 1 million. Publishing one
set makes about 100 Class B operations whatever the size of the store, and about 55 Class A
operations for six articles or 80 for ten: 10,000 six-article sets in a month would be about
1 million Class B and 0.55 million Class A. Read the account's Containers and R2 usage
after the first days.

## Rollout runbook

In this order. Nothing before step 5b publishes anything. `<account-id>` is the
`WIKILEAN_ARTICLES_ACCOUNT_ID` of `wrangler.jsonc`, `<file>` the Mac's 0600 credentials file,
and `$WIKILEAN_PYTHON` the interpreter of "Operator tools".

1. **Merge PR A** (the code). Workers Builds redeploys `wikilean-intake`: its image is still
   built from the old `VALIDATOR_COMMIT`, which has no `auto_publish.py`, and the switch is
   not set. Check: `/health` shows the three fields only, and the Logs tab shows
   `intake: tick: started` each minute and no `publish tick`.
2. **Re-pin with PR B**: both pins (`.github/workflows/intake-validator.yml` and
   `VALIDATOR_COMMIT`) to PR A's squash commit, in one reviewed PR. After it merges, the
   image build fetches that commit and its `verify_statements.py --check-imports` imports the
   publisher too. Check `/health` and the next Actions run.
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
4. **Enroll wave 1** (`ext-w1-001` … `ext-w1-020`). `enroll` reads the bucket's copy itself and
   refuses to shrink an enrollment already there; first as a dry run, then with `--execute`:

   ```sh
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py enroll --wave-id w1 \
     $(for n in $(seq -w 1 20); do printf -- '--run ext-w1-0%s ' "$n"; done) \
     --bucket wikilean-articles --account-id <account-id> --credentials-file <file>
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py enroll --wave-id w1 \
     $(for n in $(seq -w 1 20); do printf -- '--run ext-w1-0%s ' "$n"; done) \
     --bucket wikilean-articles --account-id <account-id> --credentials-file <file> --execute
   ```

   Or with wrangler's login, as the publish kit does. Only a key that does not exist means there
   is no enrollment yet. A failed `get` still leaves an empty `/tmp/w1-existing.json`, which
   `enrollment --existing` refuses (exit 2), so the `case` below deletes it only when wrangler
   says the key does not exist; `enrollment` reads a missing file as no enrollment yet. After
   any other failure the empty file stays, `enrollment` refuses it, and you stop here, or the
   `put` could shrink the enrollment:

   ```sh
   rm -f /tmp/w1-existing.json
   if ! got=$(cd wiki && npx wrangler r2 object get wikilean-articles/auto-publish/runs/w1.json \
       --file /tmp/w1-existing.json --remote 2>&1); then
     printf '%s\n' "$got"
     case "$got" in *"does not exist"*|*NoSuchKey*) rm -f /tmp/w1-existing.json ;; esac
   fi
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py enrollment --wave-id w1 \
     $(for n in $(seq -w 1 20); do printf -- '--run ext-w1-0%s ' "$n"; done) \
     --existing /tmp/w1-existing.json --out /tmp/w1-enrollment.json
   (cd wiki && npx wrangler r2 object put wikilean-articles/auto-publish/runs/w1.json \
     --file /tmp/w1-enrollment.json --content-type application/json --remote)
   ```

   Later waves' publish kits enroll themselves.
5. **Plan**, from the Mac, with the pipeline bearer read at a prompt:

   ```sh
   read -rs PIPELINE_TOKEN; export PIPELINE_TOKEN
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py plan --bucket wikilean-articles \
     --account-id <account-id> --credentials-file <file>
   ```

   It must say `would_publish` for `ext-w1-001` (E, the mathematical constant) with a `first`
   line (it replaces 65 objects, so it runs from the Mac), print `not done <run>` for each run
   not done yet and a line for each refused, print `0 writes`, and say how long the reading
   took. Read the set's statements before it goes live: collect it, reading only, and read
   its `skim.md`:

   ```sh
   "$WIKILEAN_PYTHON" scripts/articles/collect_statement_sets.py \
     --base-url https://wikilean.jackmccarthy.org --run ext-w1-001 --out /tmp/w1-001-collected
   unset PIPELINE_TOKEN
   ```

   5b. **The first publish, from the Mac**, with the switch still off. It is one pass with no
   container clock and no replace limit, and it shares every guard of the pass: the intent,
   the conditional writes, the check before `current.json`, the journal. It asks for the
   pipeline bearer at a hidden prompt each time. `--run ext-w1-001` publishes the set you
   skimmed or none, never the next done run if that one's fetch fails. First as a dry run,
   then with `--execute`:

   ```sh
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py publish --run ext-w1-001 \
     --bucket wikilean-articles --account-id <account-id> --credentials-file <file>
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py publish --run ext-w1-001 \
     --bucket wikilean-articles --account-id <account-id> --credentials-file <file> --execute
   ```

   The dry run says `would_publish` for `ext-w1-001` and writes nothing. The real run ends with
   `"outcome": "published"`, a `written` line (writes and seconds), and exit 0. If it stops
   (exit 1, 2 or 3; 2 is a refusal at the check before `current.json`, which leaves the intent),
   read `status`. Once it says the lease has ended (at once, unless the publish was killed or
   lost the network), run `recover` (a dry run, then `--execute`), or run the same `publish
   --execute` again: it first finishes or undoes the cut-short publish, and the next run
   publishes. Then
   check, after a minute for the Worker's caches: `status` shows version 0 (base, `tierA-b1`)
   and version 1 (add, `ext-w1-001`) and no `pending` line; `GET /api/articles/current` lists
   49 entries and the set among `record_sets`, with `not_checked` counted apart from
   `not_formalized`; and E's article (`/articles/<pageid>`) says its statements are **not
   checked yet**, with no "not formalized" among them.
6. **Switch on**: `npx wrangler secret put WIKILEAN_AUTO_PUBLISH --name wikilean-intake`, type
   `on`.
7. **Check**, within about five minutes: `/health` shows `publish_last_outcome` `ok` (the Logs
   tab shows `{"ok": true, "outcome": "idle"}`, or `published` for the next done run), and
   `status` shows each later set as it is published.

**To turn it off:** `npx wrangler secret delete WIKILEAN_AUTO_PUBLISH --name wikilean-intake`.
To take a set down:

```sh
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py drop --run <run> --bucket wikilean-articles \
  --account-id <account-id> --credentials-file <file> --execute
```

To go back to the store before any automatic set:

```sh
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py rollback --to 0 --bucket wikilean-articles \
  --account-id <account-id> --credentials-file <file> --execute
```

(each a dry run without `--execute`; read the dry run first).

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
- **No test runs the publish pass on Cloudflare.** Its unit tests drive the Worker over a
  stand-in runtime, and `scripts/articles/test_auto_publish.py` drives the publisher against a
  loopback S3 server that checks SigV4 and evaluates conditional writes. Neither measures R2's
  latency from a container: that shows only in use ("What fits in a pass", above). The first,
  stamping publish runs from the Mac for that reason. If a set does not fit, the pass stops
  before `current.json`, the next pass undoes it, and the `written` log line shows the time it
  took.
- **Rollback across a manual publish.** The journal holds every object an automatic version
  replaced or wrote, and only `current.json` and `manifest.json` of a base. A rollback to a
  version from before a manual publish that deleted some of its objects refuses, naming the
  object, and writes nothing (`scripts/articles/UPLOAD.md`).
