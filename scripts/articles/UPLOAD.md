# Publishing the articles store

`upload_store.py` publishes a store built by `build_store.py` to the R2 bucket the Worker reads
as `ARTICLES` (docs/ARTICLES.md, section 6). Publishing is an operator action: run it from your own
machine, never from CI, a shared host or the nightly. The script uses Python's standard library
only. For TLS it uses certifi's or truststore's CA store when either is installed.

**One exception: accepted statement sets.** While its switch is on, the intake container adds each
statement set intake accepts for an enrolled package to the live store by itself
(`auto_publish.py`, below and `site/ops/intake-container/README.md`). It never runs the builder:
it adds the set's articles to the store that is live, keeps every version under `auto-publish/`
in the same bucket, and can be rolled back. It never replaces an article that is already there.
Everything else on this page is still yours to run.

> **Before a manual publish, read [Statement sets published automatically](#statement-sets-published-automatically).**
> A full build that leaves out the sets the container added deletes them from the site when
> `upload_store.py` publishes it.

## What you need

- The articles reader's Worker and builder (`wiki/src/articles.ts` and `scripts/articles/build_store.py`
  as the articles reader change leaves them), merged before this script is used. The default
  `--builder` is the `build_store.py` beside this script: an older one builds a single
  `cf-locate-recordset/1` set with no `--campaign` and no side files, so its `--check` refuses a
  batch-1 store. The publish switch below is that Worker's too: an older Worker reads
  `current.json` only on `/articles` and `/api/articles/current`, so deleting it would leave the
  article pages, the JSON views and the article box serving.
- The store directory (the builder's `--out`, which holds `articles/v1/`) and the exact builder
  arguments that built it. The script runs `build_store.py --check` with them, so run it with
  the Python the builder uses (the builder needs `jsonschema`).
- The bucket's name and the Cloudflare account id. The endpoint is
  `https://<account-id>.r2.cloudflarestorage.com`.
- An R2 API token with Object Read & Write on that bucket only, with an expiry, recorded in
  `docs/SECRETS.md`. The script reads its S3 credentials from
  `WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID` and `WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY`. No option takes
  a credential, the script never prints one, and the builder's check runs without them in its
  environment.

## Credentials

Keep them in a file outside every checkout. Make the file private before anything is written
to it:

```bash
install -m 600 /dev/null <file>
```

Then open it in an editor and add the two lines:

```
WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID=<access key id>
WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY=<secret access key>
```

Pass it with `--credentials-file <file>`. The script refuses a file that is a symbolic link,
belongs to another user, or gives anyone else any access.

To use the environment instead, read both values at prompts that do not echo them:

```bash
printf 'Access key id: ';     read -rs WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID;     echo
printf 'Secret access key: '; read -rs WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY; echo
export WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY
```

Never type a value after `export` or in any other command: the shell saves commands to its
history. `unset` both variables when you are done.

## Run it

The default is a dry run. It checks the store, reads the bucket and prints the plan: every
object it would upload, in order, and every object it would delete. It writes nothing.

```bash
python3 scripts/articles/upload_store.py --store <store-dir> --bucket <bucket> \
  --account-id <account-id> --credentials-file <file> \
  -- --record-set <set-dir> [the other builder arguments]
```

Everything after `--` goes to the builder. Leave out `--out` and `--check`; the script adds them.
When the plan is what you expect, run the same command with `--execute`. It then:

1. verifies every file against `manifest.json` and runs the builder's `--check` on the store,
   refusing if the check fails;
2. lists `articles/v1/` in the bucket, refuses while `auto-publish/pending.json` exists (an
   automatic publish is unfinished; see below), and prints the plan (a dry run stops here);
3. uploads every object except `current.json`: universes, records and reader pages first,
   then articles, index shards and `manifest.json`, each checked by its ETag;
4. uploads `current.json`, which publishes the build, `If-Match` the `current.json` step 2
   listed (`If-None-Match` when there was none): if another writer changed it meanwhile, the
   run stops with exit 1 and its `current.json` is not written;
5. deletes the objects under `articles/v1/` that the new manifest no longer lists, and nothing
   outside `articles/v1/`;
6. lists `articles/v1/` again and checks every object against `manifest.json`: none missing,
   none extra, and each size, ETag and sha256 (read back).

At the end it prints the sha256 of `manifest.json` and `current.json`, and the command that
rolls the articles back to this build. Record them with the build. The site may take a minute to
show the new build: each Worker isolate keeps what it read of `current.json`, the universe and
the index shards for up to 60 seconds. On a first publish nothing shows before `current.json`
lands: until then every articles route answers 503.

While a later publish runs, the previous `current.json` still in place, a reader can briefly see
a new object beside an old one. Each article stays consistent, so the worst cases are short-lived:
a newly added article can answer 404 from the index; an article whose new reader page
(`reader/<pageid>.html`) has landed before its new view, which names the old page's sha256, shows
its card list until the view lands; and records that have landed before their view answer 503
from `/api/articles/records` until it does.

The plan's `listing` line says whether the bucket's listing declared its keys URL-encoded. When
it does not, a key that reads differently decoded could be either of two keys, so the script
refuses the run if it finds one.

## Roll back

A rollback re-runs the builder's `--check` on the kept build. So keep, for every published
build:

- the store directory;
- the exact builder arguments;
- an unchanged copy of every record set and side file those arguments name;
- the builder at its commit (each run prints the builder's sha256).

`--rollback-to` refuses unless they still build that store exactly. A publish ends by printing
the rollback command for its own build. Its general form:

```bash
python3 scripts/articles/upload_store.py --rollback-to <previous-store-dir> --bucket <bucket> \
  --account-id <account-id> --credentials-file <file> -- <that build's builder arguments>
```

It runs the same steps, the check included, as a dry run until you add `--execute`. If an older
builder made that store, point `--builder` at that commit's `build_store.py` (from a worktree at
that commit). The two modes check direction by each build's `built_at`: `--store` refuses a
build older than the live one, and `--rollback-to` refuses one newer than it, so an old
directory cannot be published by mistake.

## Take the articles offline

`current.json` is the publish switch. Without it, every articles route but the feedback export
answers 503 "articles store has no published build" and no article page shows the articles box,
whatever else the bucket holds. Each Worker isolate keeps what it read of `current.json`, its
absence included, for up to a minute, so deleting `articles/v1/current.json` alone takes every articles
route to 503 within about a minute, with no release. Browsers may keep a JSON view they already
fetched for up to 5 minutes (`max-age=300`).

To remove everything:

```bash
python3 scripts/articles/upload_store.py --unpublish --bucket <bucket> \
  --account-id <account-id> --credentials-file <file>
```

It lists `articles/v1/` and prints every object it would delete, as a dry run until you add
`--execute`. With `--execute` it deletes `current.json` first, which takes the articles offline as
above, then every other object under `articles/v1/` and nothing outside it, then lists `articles/v1/`
again to check that nothing is left. It needs no store and runs no builder. To bring the articles
back, publish a kept build.

## Statement sets published automatically

The intake container's publish pass (`scripts/articles/auto_publish.py pass`) adds one accepted
statement set at a time to the live store, with `add_to_store.py`: the set's articles, the index
shards their titles land in, `current.json` and `manifest.json` (and, the first time, the
`checked: true` stamp the builder gives every located article of a build that holds a statement
set). Its order is this script's, `current.json` last, and every write is conditional: a new key
must not exist and a replaced object must still be the one it read, which R2 checks with the
write. Writes that do not need each other (the journal's files, the new articles, the index
shards) go up several at a time, each kind only once the one before is all there. Before each
version it checks that the live store is its manifest, reading back what changed since an earlier
pass read it: `auto-publish/verified.json` keeps the ETag and sha256 of each object read. (A manual
publish needs no care for that file: an object you replace has another ETag, and is read again.)
Then it copies every object it replaces to
`auto-publish/versions/<n>/replaced/`, outside `articles/v1/`, which this script never deletes
from. A publish that stops half-way is undone or finished by the next pass, or, with the switch
off, by `auto_publish.py recover` from the Mac. While it is unfinished (`auto-publish/pending.json`
exists) this script refuses to publish, roll back or unpublish, and says so.

**A manual publish and the automatic sets.** Your full build is built from your inputs. If they
do not include the sets the container added, publishing it removes those articles from the site:
this script deletes every object under `articles/v1/` that the new manifest does not list. So,
before a full build:

1. Turn the switch off (`site/ops/intake-container/README.md`, "The switch"), and note the time.
   A pass already running goes on for up to 165 s, and its lock lasts 180 s.
2. Wait until no pass can still be running: `/health`'s `publish_last_run_at` is later than the
   time you switched off, or 3 minutes have passed.
3. Check that no publish is unfinished. `status` must print no `pending` line:

   ```bash
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py status --bucket wikilean-articles \
     --account-id <account-id> --credentials-file <file>
   ```

   If it prints one, and says its lease has ended, run `auto_publish.py recover` with the same
   arguments (a dry run), then again with `--execute`. While the lease is current (`status` says
   who holds it and until when) a publish may still be writing: wait, and read `status` again.
   This script refuses to start while one is unfinished anyway.
4. Write out the sealed sets the live store holds, and the tagging universe their packages name:

   ```bash
   "$WIKILEAN_PYTHON" scripts/articles/auto_publish.py rebuild-inputs --bucket wikilean-articles \
     --account-id <account-id> --credentials-file <file> --out <dir>
   ```

   It prints the builder arguments to add (`--statement-set <dir>/sets/<set_id>` for each statement
   set, `--record-set <dir>/sets/<set_id>` for each record set put in with `locate`, and
   `--tagging-universe <dir>/tagging-universe.json`). Each set is checked against the seal sha256
   the live `current.json` names. It leaves out, and says so (`left out`), a statement set that no
   live page shows a statement of. The builder makes no page that holds no statement, so the dry run
   in step 5 lists a delete for each one the live store still has: that is right.

   If pages were attached with `reader`, it writes them too, to `<dir>/reader-html.json`, and says how
   many. The build takes one `--reader-html` file, so put their `articles` and those of the last full
   build's file into one; where both hold an article, the entry `rebuild-inputs` wrote is the newer.
   Without them those articles go back to the card list.

   **If it prints any `--record-set`, the build in step 5 is refused** when it is given batch 1's
   `--provenance` or `--audit-summary`: each must describe every record set of the build, and those
   describe batch 1's alone. Unless you have made new ones, run `unlocate --run <run> --execute` for
   each run `status` shows as `located by`, run `rebuild-inputs` again into an empty directory, and
   build and publish from the statement sets. With hundreds of located runs that takes days (some 20
   minutes each at first): when `status` lists no `add` after the first `locate`, one `rollback --to
   <the version before it> --execute` does the same in under an hour. When a pass has taken that build as its base (step 6),
   turn the switch off and `locate` the same record sets again. Until then those articles say "Not
   checked yet". This needs every sealed record set you have published: keep them. It needs the first
   run's `reader-html.json` too: the marks in its pages carry results, so leave it out of the build from
   statement sets, which refuses it, and give it to `auto_publish.py reader` once the sets are located
   again. The second `rebuild-inputs` does not have them.
5. Build with them (`docs/INTAKE.md`, "By hand": one `--tagging-universe`), check, and publish
   with this script as above.
6. Turn the switch back on. The next pass sees a store the journal did not write and takes it as
   its new base (`auto_publish.py status` says so); sets added later go on top of your build.

**The results of a statement set** go in with `auto_publish.py locate`, not with this script. It is the
one case in which an article already in the store is replaced: a published statement set's articles, all
of them, by the sealed record set a locate run made from that same set. The statements must be the
same, every one of them; only a statement's prominence may differ, and only when a second check (a
challenge run) judged the set. Each record set is a version of its own:

```bash
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py locate --record-set <set-dir> [--record-set <set-dir> ...] \
  --bucket wikilean-articles --account-id <account-id> --credentials-file <file>
```

This is the dry run; add `--execute` to publish. `unlocate --run <run>` puts that run's statement set
back, "Not checked yet" again, and leaves everything else as it is; `rollback` also takes out whatever
was published since. One exception: the pages that hold no statement, of every run, go with an
`unlocate` as with a `drop`, because the store is built again and the builder makes no such page any
more, and so does a statement set left with no page. The dry run names each (`also out`). A run has one record set live at a time: to replace it, by the one a second check
gave for example, run `unlocate --run <run> --execute` and then `locate` the other. Two for one run in
one command are refused, in the dry run too. Turn the switch off first, as in steps 1 to 3 above, until the container's
`VALIDATOR_COMMIT` has `locate` too (`docs/ARTICLES.md` section 6, "Two publishers").

**The full article** goes in after its results, with `auto_publish.py reader`. Until then the page shows
the list of its statements. The input is the builder's own `--reader-html` side file
(`docs/ARTICLES.md` section 5), split over as many files as you like, some 200 articles to a file: each
file is a version of its own.

```bash
"$WIKILEAN_PYTHON" scripts/articles/auto_publish.py reader --reader-html <file> [--reader-html <file> ...] \
  --bucket wikilean-articles --account-id <account-id> --credentials-file <file>
```

This is the dry run; add `--execute` to publish. A page that does not check refuses its whole file, named
with the reason, and the other files still go in (exit 2). Running it again is safe: a file that is live
already says `nothing to write`. After an interruption let a pass finish or undo what is left, which it does
once the lease has ended, or run `recover --execute` (never `--abandon`, which would leave old pages and new
ones mixed); then give the same files again. Once a page is attached, run `drop`, `unlocate` and
`rebuild-inputs` only from a checkout that has `reader`: an older one takes the attached pages out, or leaves
them out.

Note the live version (`status`) before the first file, and try one small file and look at its pages on the
site before you give the rest. **The way back:**

- *One page*, or a few: give a file with the page corrected. No command puts a single article back to its
  card list.
- *All of them*: turn the switch off, then `rollback --to <the version you noted>`. It takes out whatever else
  was published since as well, and the store is then exactly that version. It reads several objects for
  every page it takes out and writes every article again, some 400 MB for four thousand pages: run it where
  the line is fast, and allow three quarters of an hour. If it is cut off, finish it with `recover --execute`
  (again a little later, if that says a pass holds the lease); a pass has too little time for that many.

The automatic path has its own tools, each a dry run until `--execute`, with this script's
credential rules: `status`, `plan`, `publish`, `recover`, `rollback --to <version>`, `drop --run
<run>`, `locate`, `unlocate`, `reader`, `rebuild-inputs`, `enroll`, `enrollment` and `forget`
(`site/ops/intake-container/README.md`, "Operator tools"). Do not run this script's `--rollback-to` for an automatic version: `auto_publish.py
rollback` restores any journaled version, the base included, and keeps the journal in step. It
needs every object of that version to be live or in the journal. The journal holds what each
automatic version replaced or wrote, and only `current.json` and `manifest.json` of a base. So
after a manual publish that deleted objects of an earlier version (an article your build left
out), a rollback to that version refuses, names the object, and writes nothing. The way back
past your own publish is then this script's `--rollback-to` with the build you kept.

## Exit codes

| Code | Meaning | What to do |
|---|---|---|
| 0 | Done and checked, or the dry run's plan printed | Nothing |
| 1 | The bucket did not match after writing began: an upload's ETag, a store file that changed during the upload, `current.json` changed by another writer after the listing (this run's was not written), the final check, or objects left after `--unpublish` | The message says what the bucket holds and what readers see. Run again with `--execute`, or roll back |
| 2 | Refused before writing anything: the arguments, the credentials, the store, the builder's check, a bucket listing the script will not act on, or an unfinished automatic publish (`auto-publish/pending.json`) | Fix what the message names |
| 3 | A request failed after three attempts, or an internal error | The message says what the bucket holds and what readers see, or that nothing was written. Run again |
| 130 | Interrupted (Ctrl-C) | The message says what the bucket holds. Run again |

Run one upload at a time, and turn the intake container's publish switch off first, as the
checklist above says. A pass's writes are conditional, and this script refuses to start while a
pass's publish is unfinished and never writes its `current.json` over another writer's. One
interleaving is still possible: your upload, started while a pass was running, can write its
objects between that pass's last check and its `current.json`. Then the pass's `current.json`
lands over your objects, the pass stops at its read-back and leaves `pending.json`, and your run
stops at `current.json` (exit 1, its `current.json` not written). Or your run stops (Ctrl-C, a
network failure) after overwriting one of the objects the pass wrote, before either
`current.json`: then `recover` can neither undo the pass's publish nor finish it, and this
script refuses while `pending.json` exists. To get out of either: `auto_publish.py recover
--abandon` (a dry run, then `--execute`) prints what is left under `articles/v1/` (the pass's
bytes and yours), deletes the `pending.json`, keeps the pass's journal files (so a rollback still
finds every copy it replaced) and moves the journal's next version number past it. Then finish
your upload (run it again with `--execute`) or roll back. Waiting out the running pass (step 2)
prevents all of this. If a pass refuses because `manifest.json` does not list `current.json`, or
because the store is not its manifest, and no upload is under way, a publish whose lease was broken
(`recover --force` on a live one) left objects behind: `auto_publish.py rollback --to <the live
version> --execute` repairs it.

## Tests

`scripts/articles/test_upload_store.py` (in `scripts/ci-python.sh`) runs the script against an
in-process fake S3 server. The server refuses any request whose SigV4 signature, payload hash or
Content-MD5 does not match. The tests cover the order of uploads and deletes, the dry run,
credentials in output, a failing check, verification failures, retries, deletes confined to
`articles/v1/`, listings the script must not act on, what each failure reports and a re-run after
it, `--unpublish`, rollback, including the printed rollback command, the refusal while an
automatic publish is unfinished, and a `current.json` another writer changed after the listing.
