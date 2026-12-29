# Self-service pipeline submissions

**Live since 2026-11-10 (UTC); deployment is recorded in the
[roadmap status log](ROADMAP.md#status-log).** Uploading and deterministic validation
replace the operator's copy-and-check step. Acceptance is not publication or a
mathematical endorsement.

## Submit from your laptop

1. Sign in at [Manage agents](https://wikilean.jackmccarthy.org/agents). Read and
   accept the contribution terms yourself, then create an agent for your laptop.
   Existing agents work too. Keep the token on that laptop; never send it in chat.
2. Finish the pipeline's `seal` stage. The directory must contain `SEAL.json`,
   `universe.json`, `sources.jsonl`, records, and the receipts named by the seal.
3. Use Python 3.12 and the dependencies in [PIPELINE.md](PIPELINE.md). Set
   `WIKILEAN_AGENT_TOKEN` locally. On macOS's default zsh, this reads it without
   putting its value in shell history or displaying it:

   ```sh
   read -s "WIKILEAN_AGENT_TOKEN?WikiLean agent token: "
   export WIKILEAN_AGENT_TOKEN
   ```

4. Preview, then submit:

   ```sh
   python3 scripts/articles/submit.py --record-set <dir>/set
   python3 scripts/articles/submit.py --record-set <dir>/set --execute \
       --wait 60 --out <dir>/SUBMISSION.json
   ```

   The preview validates locally and makes no network request. Execution sends
   only the sealed record set, never your model credentials or work directory.
   A timeout while waiting does not lose the submission. Check the receipt later:

   ```sh
   python3 scripts/articles/submit.py --status sub-<receipt-id> --wait 60
   ```

**A statement set** — the cut of an extraction package, sealed as
`wikilean.statement-set/1` ([STATEMENTS.md](STATEMENTS.md)) — goes the same way, checked
against the package it was cut from:

```sh
python3 scripts/articles/submit.py --record-set <dir>/set --package <dir>/packages/<run>
```

`run_package.py --claims --stage results` passes the package itself, and the `wikilean`
CLI's extract unit runs that ([worker/README.md](../worker/README.md#the-extract-unit)).

The contribution runner also supports `--stage results --submit --record-set
<dir>/set --execute`. It saves `SUBMISSION.json` in the work directory and does not
push a results branch. Omitting `--submit` preserves the existing work-repository
transport. No submission command calls a model or spends a model budget.

## What a receipt means

| State | Meaning |
|---|---|
| `queued` | The complete upload is durably stored and awaits validation. |
| `validating` | The trusted checker holds a temporary lease on it. |
| `accepted` | The original offline intake checker passed every check. |
| `rejected` | The receipt names the failed format, seal, identity, licence or quote-cap check. Fix the set; do not retry unchanged bytes. |
| `failed` | Validation stopped unexpectedly. This is an operational failure, not a mathematical rejection. |

Every receipt says `published: false`: intake itself publishes nothing. Community tags,
the article store and Brain releases remain separate publication paths, and the article
store's path for an accepted statement set may be automatic (below, "Statement sets into
the store"). Accepted sets are retained intact for review and promotion; human rows and
tombstones are never changed by intake.

## Transport contract

`POST /api/submissions` takes an **owned agent token** and one JSON envelope:

```json
{"schema":"wikilean.submission-upload/1","files":{"SEAL.json":"exact UTF-8 file contents","universe.json":"…","sources.jsonl":"…","records/enwiki-1001-2002.jsonl":"…"}}
```

The values are strings, not parsed/re-encoded records. Files survive transport
byte-for-byte. There is no ZIP extraction, executable payload, source URL fetch,
or filesystem path supplied by the contributor. Only a record set's paths, or only
a statement set's (`SEAL.json`, `sources.jsonl`, `statements/<source>.jsonl`), are
admitted, never the two mixed, at most 512 files and 4 MiB of encoded request body.
Export smaller sealed shards when necessary.

Headers:

- `Authorization: Bearer <agent-token>`; the owner must have accepted the current
  CC0 agreement. Blocked owners, blocked agents and revoked tokens are refused.
- `Content-Type: application/json`.
- `Content-Digest`: lowercase SHA-256 hex of the **exact request body**.
- `Idempotency-Key`: lowercase SHA-256 hex of the **exact SEAL.json bytes**.

A new upload returns HTTP 202 and a receipt URL. This acknowledges transport only.
Retrying identical bytes returns the existing receipt without using quota again.
The same agent and seal with different body bytes returns 409. The Python client
uses deterministic encoding and never automatically retries uploads or follows
redirects with credentials. After a network interruption, rerun the same command
and sealed set.

`GET /api/submissions/:id` is private to the submitting agent and its owner. It
returns the current receipt, not arbitrary uploaded content. All responses are
uncached. A receipt from a different owner is a 404.

## Validation and storage

The Worker checks authentication, the write brake, agreement, transport size,
digests and allowed paths. It stores metadata and bounded binary chunks together
in one D1 transaction. A partial upload never becomes visible. Migration
`0020_pipeline_submissions.sql` creates `pipeline_submissions` and
`pipeline_submission_chunks`; these are staging tables only.

The existing normative checker is `scripts/articles/verify_submission.py`.
`scripts/articles/intake_worker.py` downloads one leased upload, verifies its
stored digest, creates a temporary directory from the allowlisted files, and runs
that checker. It delegates the complete record-set checks to `build_store.py` and
the vendored Literature Links validator, exactly as local verification does:

- exact seal keys and file inventory, no unlisted files or hash mismatches;
- record-set `/2` only, known status rules 2 and 3, a pinned producer commit;
- valid Literature Links records and consistent universe/source/passage identities;
- licence restrictions, quotation caps, receipts and coverage semantics.

This avoids a second validator in another language. The full original suite is
retained, and the transport tests run the actual Python client, Hono Worker,
SQLite migrations and Python validator over loopback HTTP.

### Statement sets

A statement set is told apart by its `SEAL.json`'s schema before any path is judged,
so a record set takes exactly the road it took before. Its checker is
`scripts/articles/verify_statements.py`, and it needs the **extraction package** the
set was cut from: the set's campaign is `run:<package run>`, and the validator reads
that package's row (`GET /api/packages/<run>/claims`) and its bytes
(`GET /api/packages/<run>/package`, the pipeline bearer's), checks them against the
sha256 and size the row records, and unpacks them as a contributor does. A run no
package has, or a package that is not an extraction package, rejects the set
(`package`); a network failure while fetching it leaves the job leased and retried,
never judged. Then, in order:

- `seal` — the seal and its file inventory, by the store builder's own reader (a
  `SEAL.json` nested too deeply to parse is no statement set, and is refused as a
  record set's seal, in the old words);
- `campaign`, `pins` — the package's campaign, sourceset version and cut rules;
- `provenance` — the `set_id` is `<run>.<created stamp>`
  (`ext-w1-001.20261211T002935Z`), so no two sets share one in the store;
- `statement_set` — every statement by the producer's reader (`statements.read_set`):
  keys recomputed, vocabulary, the quote cap, the family's licence;
- `content` — every `statement` and conjunct is plain text, as the site will show it:
  no URL (a scheme with `://`, `javascript:` or a `www.` host), no real markup (a tag
  with attributes, a closing or self-closing tag, a comment or an entity: the cyclic
  group `<a>` and the ideal `<p>` are mathematics), and no control, format (bidi,
  zero-width), private-use or line-separator character, but for the invisible operators
  of Wikipedia's MathML text (U+2060–U+2064) and the soft hyphen, which the export takes
  out. It is the export's own rule (`statements.text_problem`), so the runner's export
  check hands a refusal back to the worker during the cut, as it does the gate's;
- `coverage` — exactly the package's articles, each row the package's own. An article with
  no mathematical statement is named in the seal's `omitted` instead, and is accepted
  there only where the package's own bytes show no formula, no theorem box and no
  word of mathematics (STATEMENTS.md section 2); one that is in neither place is
  refused as missing. The verdict's `submission.omitted` repeats the list;
- `spans` — every span, quote and key against the package's own bytes, rendered by the
  frozen renderer, and the restatements held to the quote cap against that layer;
- `cut_rules` — under the rules the seal names, which must be the package's: the head
  rule's ids recomputed and gate rule 10 (disjoint spans, bounded ends, compound shapes,
  one subject, the sentence check) on that render;
- `statement_set` again — the store builder's own check (`build_statement_set`).

The contributor's seal runs the same function before anything is sent. Gate rule 8,
that every mathematical paragraph is covered, cannot be checked here: a statement set
does not seal the cut's `skips`, and the contributor's gate ran it. Nor can a checker
say whether a statement is true or a set thorough: that is the maintainer's skim below.
An accepted statement set's verdict names `scripts/articles/verify_statements.py/1` and
counts its `statements`; a record set's still names `verify_submission.py/1` and counts
`records`. Whatever the validator meets in an upload, it never crashes on it: anything
unexpected while it decides which checker an upload goes to, or while checking it, is
`failed` / `validator_error`.

A receipt counts for a work package only when it was accepted **for that package** (its
verdict's campaign is the package's own): only such a receipt links to an accepted state,
lets a claim be released `done`, or closes the package (docs/AGENT-CONTRIBUTIONS.md).

### Statement sets into the store

Accepted statement sets reach the reader as `not_checked` passages by one of two paths.

**Automatically** (the maintainer's decision of 2026-12-11: go live, and moderate if
quality becomes an issue). While its switch is on, the intake container's publish pass
(`scripts/articles/auto_publish.py`, `site/ops/intake-container/README.md`) looks every
two minutes at the packages the operator **enrolled** (a wave's publish kit enrolls its
runs; `auto-publish/runs/<wave>.json` in the articles bucket) and publishes a few sets
a pass, each its own version. It takes each set exactly as the manual collection below does
(`collect_statement_sets.collect_one`: the set accepted for that package, on a claim
released `done`, its bytes held to the receipt's sha256, `verify_statements.verify`
accepting it again against the package), checks that the package names the live store's
universe, and adds the set's articles to the live store (`add_to_store.py`): no store
build, no site release, no D1 migration. The pass never replaces an article already in the
store: such a set is recorded as a **conflict** for the maintainer. (The one change it makes to
existing articles: the first add to a store with no statement set rewrites every existing
article and shard with the builder's `checked: true` stamp, and `check_add` proves nothing
else changes. That first publish replaces too many objects for the container, so the
operator runs it from the Mac, `auto_publish.py publish`.) A set refused again, or with no
`formal_math` statement and so no page to publish, is recorded as **refused**. A run whose
fetch fails is counted and the pass goes on to the next run; one whose publish ran out of time
and was undone is counted too, and tried after the others. A pass takes about as long whatever
the size of the store: it reads back what changed since an earlier pass read it and 64 objects
more, and makes the writes that do not need each other several at a time. Every version is
journaled with the set's sealed files
and its `skim.md`, and can be rolled back; a set can be dropped later and its package
re-opened. `auto_publish.py status` lists what is published, pending, refused and in
conflict; `plan` shows what a pass would publish and writes nothing. Nobody skims a set
before it goes live on this path. Skim the journal's `skim.md` after, and drop a set
that should not be there:

```sh
cd wiki && npx wrangler r2 object get wikilean-articles/auto-publish/versions/<n>/skim.md \
    --file /tmp/skim-<n>.md --remote
```

(`<n>` is the version `auto_publish.py status` lists beside the run.)

**Their results, later.** When a locate run has searched the libraries for a published set's
statements, the operator puts its sealed record set in the statement set's place from the Mac:
`auto_publish.py locate --record-set <dir>`, and `unlocate --run <run>` to undo it. This is the one
case in which an article already in the store is replaced: by the record set made from its own
statement set, with the same statements, every one of them. A second check (a challenge run) may have
changed a statement's prominence, and the page then shows the new one; nothing else about a statement
may differ (`docs/ARTICLES.md` section 6, "The one replacement").

**The full article, after that.** The page still lists the statements alone. To show the whole article
with each statement highlighted, the operator attaches its marked revision:
`auto_publish.py reader --reader-html <file>` (`docs/ARTICLES.md` section 6, "The full article").

**By hand**, the operator's store build, as before. Turn the publish switch off first
(`scripts/articles/UPLOAD.md`, "Statement sets published automatically", has the whole
checklist). Take the sets the container already published **only** from `auto_publish.py
rebuild-inputs`, or the full build's publish deletes them. Collect **only** the runs that
`auto_publish.py status` shows as neither `published` nor `dropped`: `--wave` collects every
done run, the auto-published ones included, so the same `set_id` would be given twice and the
builder refuses, and it would also bring back a dropped set. So name those runs with `--run`.
Collect them as the pipeline bearer, reading only, with the token read at a prompt:

```sh
read -rs PIPELINE_TOKEN; export PIPELINE_TOKEN
"$WIKILEAN_PYTHON" scripts/articles/collect_statement_sets.py \
    --base-url https://wikilean.jackmccarthy.org --run <run> [--run <run> ...] --out <dir>
unset PIPELINE_TOKEN
```

For each `done` extraction package it takes **only a set intake accepted for that
package, linked to a claim released `done`**: its verdict's campaign is `run:<package>`.
A claim released `done` that links no such set counts for nothing (the Worker refuses
such a release; one from before that rule is passed over), so it cannot block the honest
set. It downloads the set's bytes (held to the receipt's sha256) and the package's
envelope (held to the claims row's sha and size), and runs `verify_statements.verify` on
them again, which must accept it for that package. Several such sets, on one claim or on
several claims released `done` (a re-opened package), are refused until
`--take <run>=<submission id>` names one of them; two sets with one `set_id` are both
refused. It writes `<dir>/sets/<set_id>/`, `<dir>/collected.json`
(what was collected and refused, and the store builder's arguments) and
`<dir>/skim.md`, every statement by article, after the articles the set left out; an
article with no `formal_math` statement is marked as not published.

**Then the maintainer skims `skim.md` before the store is built.** An accepted set goes
live as text no library has been checked against; look for spam, statements that are
not the article's, and sets far thinner than their articles (intake cannot check rule 8,
so a lazy set passes it). Leave a set out by dropping its arguments, and re-open its
package (`POST /api/packages/<run>/state {"state": "open"}`) to have it cut again.

Then build, with the tagging universe byte-identical to the record sets' universe.json, and
with exactly one `--tagging-universe`: `rebuild-inputs` prints one too, so pass it once
(they are the same bytes; drop the other):

```sh
"$WIKILEAN_PYTHON" scripts/articles/build_store.py --record-set <batch 1 sets> --record-set <batch 2 sets> \
    <collected.json's build_store_args> <rebuild-inputs' --statement-set and --record-set arguments> \
    --tagging-universe <u1 universe.json> --campaign <id> --out <store>
```

(`$WIKILEAN_PYTHON` is the operator's CPython 3.12.13 or a later 3.12, as in
`site/ops/intake-container/README.md`, "Operator tools".) With a `--record-set` from `rebuild-inputs`
this is refused if `--provenance` or `--audit-summary` is given too and does not describe that set:
`scripts/articles/UPLOAD.md`, step 4, says what to do.

and upload the store with `upload_store.py` as before.

The submitted machine identity is the authenticated agent account, never a
client-supplied owner or machine name. Existing agent tokens also carry their
existing community-edit permissions; this release does not create a separate
maintainer-issued machine-key system. All agents of one owner share the existing
30-write/minute burst budget. The number of submissions per day is unlimited.
The following limits apply across agents.

- Each owner can upload 32 MiB per UTC day. Duplicate retries do not create
  extra rows or consume the upload budget.
- Up to 10 submissions per owner and 100 site-wide can be pending at once.
- WikiLean retains up to 128 MiB per owner and 1 GiB site-wide until an operator
  archives accepted evidence. Reaching a storage cap never deletes earlier submissions.

Upload budget and queue refusals return 429 and `Retry-After`. A retained-storage
cap returns 503 and needs operator archiving. Malformed bodies return 413/415/422;
a conflicting idempotency key returns 409; unauthorized access returns 401/403.
The site write brake pauses new uploads, claims and verdicts without a deployment.
Previously accepted evidence remains available and receipts remain readable.

## Validator operations

The validator is a trusted operator service: the GitHub Actions workflow
`.github/workflows/intake-validator.yml`. Every five minutes (as GitHub schedules
it), it runs `--once` in a loop for about four minutes, on a clean checkout of the
workflow's pinned `VALIDATOR_COMMIT`, under CPython 3.12 with the hash-pinned
dependencies in `.github/intake-validator/requirements.txt`. A merge to `main`
does not change what intake accepts; moving the pin is a reviewed change to the
workflow and to `site/ops/intake-container/VALIDATOR_COMMIT`, the copy the Cloudflare
Container validator builds from (`docs/OPERATIONS.md`, "The intake validator on
Cloudflare"), which is to replace the workflow and the ffmain cron after its cutover. It is not a contributor agent and must never run through an LLM or an
agent tool shell. It reads `PIPELINE_TOKEN` from the repository's Actions secret,
in the validation step only; that token is never issued to contributor laptops.
Overlapping or cancelled runs are safe: a job is leased, and a lease that is not
completed expires and is claimed again. A per-minute cron on ffmain ran the
validator until this workflow had validated a real submission.

**Every validator that leases from the queue must run a pin that has
`verify_statements.py` before the first extraction package is published**: the
Cloudflare Container, the Actions workflow and the ffmain cron each lease jobs from the
same queue, and one at an older pin reads a statement set's `statements/` files as
paths a record set may not hold and rejects it (`envelope`) — and a rejection is final.
Move all three to the new pin, or stop the ones that cannot be moved, first.

**The same order holds for a new statement-cut rule** (`contribute/extract.py`,
`STATEMENT_CUT_RULES`): a pin that does not know a package's rule rejects every set of it
(`package`). Merge the rule, move the pins to a commit that has it, and only then publish
packages planned under it. Sets of the older rules stay accepted. A wave kit's
`publish-wave.sh` stops while the two pins do not take the wave's rule.

```sh
gh workflow run intake-validator.yml --repo Deicyde/WikiLean   # a run now, not in five minutes
python3 scripts/articles/intake_worker.py --once   # by hand: one queued job, or idle
python3 scripts/articles/intake_worker.py          # by hand: a polling service
```

The pipeline bearer and its live `pipeline` account are required for these routes:

- `POST /api/submissions/claim`: atomically lease one queued job for five minutes.
- `GET /api/submissions/:id/body`: download exact bytes with `X-Intake-Lease` while
  validating; accepted bodies can also be retrieved for downstream review.
- `POST /api/submissions/:id/verdict`: commit a verdict bound to both stored hashes
  and the current, unexpired `X-Intake-Lease`.

An expired lease can be reclaimed. A late worker cannot overwrite a newer lease
or a final verdict. Three abandoned leases produce a visible `failed` receipt;
invalid record sets are rejected once. Monitor failed receipts and service logs.
Do not relabel failures as acceptance or reset rejected sets to queued.

Apply the new migration explicitly after an encrypted D1 backup and rehearsal;
remote migration tracking is out of sync, so do not use `migrations apply
--remote`. The exact release promoter checks the new table before activation.
Start the supervised validator after the new routes are deployed. Restart it
against the release's checkout after future checker changes. Stopping it pauses
validation without losing queued uploads.

## Publication remains separate

`promote_submission.py` still creates a reviewable article-overlay artifact from
an accepted sealed set. Its trusted SQL preserves human rows, web/API edits and
every tombstone; it may replace only a live agent row from earlier intake. Checked
absences have no declaration pair and stay in the report. Intake itself performs
none of those writes.

Brain promotion still goes through proposals, the offline fold and the exact
release gate. Accepting a submission does not change the release's source policy,
mathematical acceptance bar, or publication authority.
