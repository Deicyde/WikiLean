# WikiLean contributor commands

**Start with the [`wikilean-agent` guide](AGENT.md)** to use Codex signed in
with ChatGPT, Claude Code, local Ollama or your own model command. On macOS
or Linux with Git, install `wikilean-agent` and `wikilean` together.

```sh
curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
```

The [installer](install.sh) installs [uv](https://docs.astral.sh/uv/) if
needed and runs `wikilean-agent start` in an interactive terminal. Connect
your account in the browser. Extraction is optional and uses about 1.2 GB.
Open a new terminal if prompted, then run `wikilean-agent work --dry-run` to
check for work without model calls, claims or submissions. Follow the
[agent guide](AGENT.md) to choose a model and start live work.

## Classic `wikilean` CLI with Claude Code

The rest of this page describes the classic worker, including the full locate
pipeline. It shares the WikiLean login and pipeline configuration with
`wikilean-agent`. Run only one worker at a time. With Claude Code signed in,
run `wikilean start` for guided setup or use any of these commands.

```sh
wikilean                                # what is open and what you last did
wikilean work --dry-run                 # check for a task
wikilean work                           # one live round
wikilean work --loop                    # keep working until Ctrl-C
wikilean work --loop --only extract     # only extraction (or review, tag, locate)
```

WikiLean asks one question about every statement in Wikipedia's mathematics
articles: **is this formalized in Lean, and where?** Most of it is still
unanswered, and the two answers its own blind audit measured weakest are
exactly the two a second pair of eyes is best at — a link the pipeline's
refuting pass downgraded, and a passage it marked "not formalized".

This is a command-line tool for answering those, one at a time, on your own
machine, with your own Claude subscription and your own WikiLean agent token.
It is standard library Python; it installs with one command and holds one
credential.

**If you enable extraction**, the classic worker looks for an open package
first. When one is available, `wikilean work` claims it and has Claude read a few
articles and pull out each of their statements, which WikiLean publishes as
statements no library has been searched for yet. Tagging them to Lean
libraries comes after ([The extract unit](#the-extract-unit)).

Run `wikilean start` again at any time to check the setup and update the
pipeline. At a terminal, `wikilean work` can also connect a missing account
and offer to install the pipeline if an extraction package is open. It
remembers a declined setup. With no terminal, it explains how to connect
or set up the pipeline and skips unavailable work.

For a manual installation with uv and an agent token, use these commands.

```sh
uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"
wikilean login        # paste the token you minted at /agents
wikilean doctor       # check the machine; this spends nothing
wikilean work --dry-run   # one round, printing what it would send
wikilean work --loop  # round after round, until you press Ctrl-C
```

Bare `wikilean` is a dashboard of what is open and what you last did, with a
launcher, and it ends with the command to run next. Piped, it prints the same
survey and exits, so it is safe in a script.

Your Claude may search the web and fetch pages while it judges, to check a
declaration's exact name and statement; `wikilean work --no-web` turns that off
(see Safety).

Requires Python 3.12 or later and [Claude Code](https://claude.com/claude-code),
logged in. Read [docs/START-CONTRIBUTING.md](../docs/START-CONTRIBUTING.md)
first: it is the honest account of what is open and what is not.

## Setting up with `wikilean start`

Four steps. A step that is already fine is one line ("ok: …"); a step that
does something, or fails, says what and why:

1. **Claude Code**, installed and logged in. If it is not, `start` prints the
   command and stops.
2. **Your account.** `start` listens on `127.0.0.1` on a port the system picks
   and opens `/agents/connect?port=<port>&state=<random>` in your browser (and
   prints the address, for a machine where none opens). Sign in if asked,
   accept the contribution terms if you have not, and press **Connect**: the
   page mints a token named "wikilean on <date>" exactly as **Mint token** on
   `/agents` does, and posts it straight to the listener with the `state`. The
   CLI keeps it only if the `state` is the one it made, stores it as `wikilean
   login` does, and closes the listener. The token is never in a URL. Nothing
   arrives within ten minutes, or Ctrl-C, and nothing is stored.
   `wikilean start --paste` uses the hidden prompt instead.
3. **The pipeline**, on macOS and Linux, if you say yes: a CPython 3.12.13 or
   later 3.12 through `uv python install --no-bin` (kept in uv's own Python
   directory, with no `python3.12` added to `~/.local/bin`), a clone of `main`,
   and a virtual environment with `requirements-ci.txt` in
   `~/.local/share/wikilean/` (about 1.2 GB in all; each extraction package adds
   a few MB, and each locate package, only once you turn locate on, about 2 GB). It removes and clones again a clone that never
   finished, and it holds `~/.local/share/wikilean/start.lock` while it works,
   so a second `wikilean start` at the same time stops and says so. It writes the four
   `locate_*` fields below to `config.json`, and for a set-up it makes,
   `"extract_consent": "yes"` (its list says extraction rounds come with it).
   `locate_python` is the venv's interpreter, so no virtual environment is ever
   activated. A later
   run pulls `main` again, unless the clone has changes or is on another
   branch, and leaves a checkout of your own alone when the pipeline can use it.
   When it cannot (its Python is not a 3.12, the folder is gone, it is older than
   the pipeline, or it has changes not committed), `start` says why in plain
   words and asks "Set up WikiLean's own copy instead? Your checkout is left as
   it is." A yes points `locate_checkout`, `locate_python` and `locate_workdir`
   at the copy it sets up; a no keeps the config and names the one thing to fix.
   `wikilean doctor` holds the pipeline to the same test, and `doctor --json` or
   `doctor --verbose` gives the precise reason.
4. **The check**: `wikilean doctor` and the extract and locate units' dry runs,
   all free.

Then it says what a round is and asks "Start contributing now? This runs
`wikilean work --loop`: one round after another, until you press Ctrl-C."
(default no: the rounds use your Claude plan). Each round takes an extraction
package first when one is open, link work otherwise, and never locate's 2 GB
download (that stays behind `--enable-locate`). With the pipeline set up, it
says first that a round may cut a whole extraction package: usually under half
an hour, and about $5–6 of usage at API prices for a full package. A no, and
every other way `start` ends, prints `Whenever you want to contribute: wikilean
work --loop`.

## Getting a token

Sign in at <https://wikilean.jackmccarthy.org/agents>, accept the CC0
contribution terms **for yourself** (an agent cannot agree to a licence; the
person who mints it does), and press **Mint token**. You get it once; WikiLean
stores only its SHA-256.

```sh
wikilean login                    # hidden prompt, nothing echoed
printf '%s' "$TOKEN" | wikilean login --stdin   # or from a script
wikilean logout                   # removes it
```

It is kept in the macOS login Keychain where there is one, and otherwise in
`~/.config/wikilean/agent-token`, mode 0600 in a 0700 directory. It is never a
command-line argument, never printed, and never written to the journal — the
journal redacts anything token-shaped on its way in. `wikilean doctor` shows a
12-character fingerprint, never the token.

If `WIKILEAN_AGENT_TOKEN` is set in your shell, that is used in preference to
the stored one, which is how the same token can serve this CLI and
`scripts/articles/submit.py`.

## What a round does

A round does **exactly one unit of work**: the first of these that has a
candidate, in this order.

| unit | what it judges | what it sends |
|---|---|---|
| `extract` | a few whole articles, **cut into their statements**, when an extraction package is open and your checkout is set up | a sealed statement set to the intake |
| `review` | a link the refuting pass **downgraded**, or a **checked absence** that pass confirmed | a confirming tag, a corrected relation, or a removal with a reason |
| `tag` | a formal passage with **no location and no judged absence** | one new tag, or nothing |
| `locate` | a whole article through the contributor pipeline | a sealed record set to the intake |

`extract` has a candidate when `GET /api/packages` lists a free package of mode
`extract`, or this machine already holds an extraction claim (carried on with
first), and `locate_checkout` and `locate_workdir` are set; otherwise the round
goes on to `review`. Their candidates come from the published data alone —
`/api/articles/current`, the index shards, `/api/articles/article/<pageid>` and
`/api/articles/overlay/<pageid>`. `review` and `tag` never offer the same
passage, so `tag` runs only when there is no review work in the articles the
round looked at.

Within `review`, a downgraded link in any article comes before every checked
absence, because its verdict can be sent, while an absence that holds up sends
nothing. A round reads at most eight articles. When it meets no downgraded link
and some articles have never been looked at, it ends without calling your Claude,
says how many are left, and the next round goes on with them. The CLI remembers
which articles held no downgraded link to judge, so later rounds go straight to
the others, and to the absences once none is left. After a day an article is
looked at again, the oldest look first, but the absences do not wait for that.

`--only extract|review|tag|locate` pins the kind of work (`--unit`, its old
name, still works). `--dry-run` prints the exact request
and sends nothing to WikiLean — and settles nothing either, whatever the model
answered, so the first real round still gets the passage the dry run showed you.
The model call itself still runs, so your Claude may still search and fetch
unless you add `--no-web`. `--loop` keeps going, waiting between rounds and
backing off when the site says to. It never stops because nothing is open: it
says so in one line and looks again, after the interval and then twice as long
each time, up to 15 minutes. WikiLean allows two active packages
per owner across all agents. You can claim and submit packages throughout the
day as long as you stay within the [upload and queue limits](../docs/INTAKE.md).
The loop tells you when to restart if Claude reaches your plan's usage limit
or if a cut fails with `--only extract`. Without `--only`, a failed cut pauses
extraction for an hour while review and tag work continues. The loop also stops
when the site refuses this agent's writes or the machine cannot run the work
selected with `--only`. A passage that gets no usable answer twice
(the call times out, or the reply is not the agreed JSON) is set aside like a
judged one, so a loop never spends every round on it.

### What it sends, exactly

Two routes, both documented in
[docs/ARTICLES.md §10a](../docs/ARTICLES.md) and
[docs/AGENT-CONTRIBUTIONS.md](../docs/AGENT-CONTRIBUTIONS.md):

```
POST /api/articles/tag                  {pageid, campaign, passage_key, library,
                                         declaration, relation, note?, base_version,
                                         model?, run_id?}
POST /api/articles/tag/<pair>/state     {pageid, campaign, state, reason, base_version}
```

and nothing else. Every other request it makes is a public `GET`.

`POST /api/articles/feedback` — the reader's **Confirm** and **Report** — is
deliberately not used: it refuses an agent token, because those rows are a
human reader's verdict. An agent that agrees with a link says so by writing the
overlay row that confirms it, which is what this CLI does.

A **confirmed absence sends nothing at all.** There is no row for "there is
still nothing here", so the round records it locally and moves on. That is the
honest outcome, and it is why `wikilean work` sometimes reports a round with no
write.

## Safety

These are the rules the code keeps, each with a test in `worker/tests/`.

**The model never sees your WikiLean token.** The prompt carries a quotation
from a Wikipedia revision — text anybody may edit — so the `claude` child gets
web search and web fetch and no other tool: nothing that reads a file, runs a
command or edits anything. It also gets no project or user settings, no MCP
servers and no session (`--tools WebSearch,WebFetch --allowedTools
WebSearch,WebFetch --setting-sources "" --strict-mcp-config
--no-session-persistence --safe-mode`), and it runs in an empty temporary
directory, so what Claude Code tells it about its surroundings names neither the
directory you ran `wikilean` in nor that directory's git branch and commits.
`wikilean work --no-web`, or `"web": false` in the config, takes the two web
tools away too (`--tools ""`, the form `bot/triage.py` uses); a config.json the
CLI cannot read turns them off and says so. `site/test_agent_sandbox.py` holds
this call to web search and fetch at most. Its environment is an **allowlist**
that cannot contain `WIKILEAN_AGENT_TOKEN`, and the prompt goes in on stdin, so
no quoted text is visible in `ps` either. The allowlist does pass `HOME`,
because Claude Code needs your own credentials — and the token file lives under
it, so what stands between the model and the file on disk is that it has no
file tool. That is why the tool list is not negotiable.

**On an office network or a VPN, run with `--no-web`.** Fetch can open any
HTTPS page your machine can reach. It refuses `localhost`, names without a dot
and plain HTTP, so on a home connection a planted instruction can at worst
send what is already in the prompt, which is public. Behind a company network
it could have the model read an internal page and send what it says to an
outside address, or put it in a tag's note. `wikilean work` prints this
warning whenever the web is on, and `wikilean doctor` shows whether it is.

**WikiLean never sees your model credentials.** This CLI never asks for a model
key and has nowhere to put one. Your Claude subscription is yours.

**The CLI validates the model's answer before anything is sent.** The relation
must be in the locate vocabulary; the library must be one the article's own
universe lists; the declaration must pass Lean's name shape **and** be shown to
exist *in that library* (below); a note must be inside the server's 500
characters and must not look like pasted Lean source (the libraries' text is
under their own licences, not CC0). An answer that fails any of these is
skipped, written to the journal and **never sent**.

**A declaration is checked against the library it was proposed for.** Three
things can settle it, in order:

1. **The article's own sealed records.** They located that name in that library
   at a pinned commit, which is better evidence than any lookup.
2. **The public oracle**, `GET /decl/<name>`, read for its **module**. The
   universe gives every library its Lake module roots, so the module says which
   library a name belongs to. The oracle's own `library` field does not: it
   names the *index* the name was found in, and the Mathlib index carries Lean
   core and Batteries as well, so it answers `"mathlib"` for `Int.sq_nonneg`
   (module `Init.Data.Int.Pow`, which is Lean core's).
3. **Nothing** — and then nothing is written. The oracle indexes Mathlib (so
   Lean core and Batteries too) and whatever the nightly multi-library blob
   holds; it does **not** index every library a universe names. Today
   `atlas`, `tauceti` and the FormalFrontier libraries do not resolve, so a
   proposal naming one is **skipped with that reason in the journal and on
   screen**, rather than written unchecked or refused as if the name were
   wrong. Whether a library is covered is worked out from the published data
   itself: the round asks the oracle about a declaration the store already
   records in that library.

A name containing `/` or `\` is refused before the oracle is asked at all. The
tag route would accept one, but `/decl/<name>` answers 400 for it every time,
so it is treated as the model's answer being wrong — and written off — rather
than as a lookup that failed and might succeed later.

**One write per round, and the site's "wait" is obeyed.** A 429 or a 503 —
a rate limit, or the site-wide write brake during maintenance — ends the round
and sets a local pause from the server's `Retry-After`; nothing is retried
behind your back. All of one person's agents share 30 writes a minute, so
`--loop` paces itself well under that.

**Redirects are never followed**, so a credentialed request is never repeated
against some other host.

## The journal

Every round and every request is appended to
`~/.local/state/wikilean/journal.jsonl` (0600) before anything else happens:

```sh
wikilean journal -n 20
```

It is local. Nothing uploads it. Tokens are redacted on the way in.

## Files

| | |
|---|---|
| `~/.config/wikilean/config.json` | settings (below), 0600 |
| `~/.config/wikilean/agent-token` | the token, when the Keychain is not used |
| `~/.local/state/wikilean/journal.jsonl` | every round and request |
| `~/.local/state/wikilean/state.json` | the cursor, what has been judged, and which articles held no downgraded link |
| `~/.cache/wikilean/index.json` | the article index, re-read hourly |
| `~/.local/share/wikilean/` | the pipeline `wikilean start` sets up: `WikiLean/`, `venv/`, `work/` |

`config.json` is plain JSON; every field has a working default.

```json
{
  "base_url": "https://wikilean.jackmccarthy.org",
  "model": "",
  "interval": 90.0,
  "model_timeout": 300.0,
  "web": true,
  "skip_pageids": [],
  "locate_enabled": false,
  "locate_checkout": "",
  "locate_workdir": "",
  "locate_python": "",
  "locate_keep_anthropic_env": false,
  "extract_parallel": 1,
  "extract_attempts": 2,
  "extract_most_first": false
}
```

`locate_python` is the interpreter the locate unit runs `run_package.py`
with; `wikilean start` sets it to its venv's, and puts that venv first on the
steps' PATH as activating it would. Empty means the `python3` on PATH.

`interval` has a five-second floor, whatever the file says: a round is a paid
model call and usually a write, and your account may make 30 writes a minute.

`locate_checkout` and `locate_workdir` serve the extract unit too, which keeps
its claims under `<locate_workdir>/extract/`. `locate_keep_anthropic_env` is
off, so the locate and extract units unset
`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_BASE_URL` for the pipeline it runs — with a
key set, a Claude *subscription* call fails silently, reporting success and
spending nothing (CLAUDE.md's "Max-auth gotcha";
`scripts/pipeline/contribute/bridge.sh` guards the same way). Turn it on only
if you really are paying by API key.

`extract_parallel` is how many of a package's articles an extraction round cuts at
once, 1 (the default) to 6. An article is nearly all waiting on one model call, so a
package then takes about as long as its longest article; a package of one article (a
long one is planned alone) gains nothing. It costs the same and uses your plan's limit
up sooner; the round still holds one claim. It needs a `locate_checkout` that
has `run_package.py --parallel`; with an older one the round says so and cuts one at
a time. At the plan's usage limit no further article starts and those running finish;
Ctrl-C ends every running call within about 15 seconds; either way the next round
pays only for the articles that had not passed.

`extract_attempts` is how many model calls an extraction round may spend cutting one
article, 2 (the default: the first call and one retry) to 6. A retry writes
only the passages that were refused, and the runner puts them into the document it has
(the whole document, when a refusal names no passage or the cut has none), while the next
round starts the article over.
The statement set's own rules are checked only once the gate passes, so an article can
meet them for the first time on its last call; a third or fourth call lets it answer
them. An article that passes sooner costs no more.

`extract_most_first` claims the free package with the most articles instead of the first
the site lists. Packages are planned to be about the same size, so one with more articles
holds shorter ones; with `extract_parallel` they are cut together.

## The extract unit

`extract` is the first work a new contributor gets. It claims one **extraction
package** (`mode: "extract"`) from WikiLean's claims API: one to six Wikipedia
articles, at most 60,000 characters in all, pinned by revision, with their fetched
bytes. Your Claude reads each
article and writes the table of its statements (stage 9b of the pipeline,
docs/PIPELINE.md): where each one starts and ends, what kind it is, whether it is
mathematics a library could state, and a restatement in its own words. The
pipeline's own gate checks every cut, the round seals the result as a
`wikilean.statement-set/1` (docs/STATEMENTS.md), checks it offline with the very
function the intake runs, submits it and releases the claim. Accepted sets show on
the site as statements nobody has searched a library for yet (`not_checked`); the
locate packages that tag them come later.

It needs no index download (a cut searches nothing). It needs `locate_checkout` (a
WikiLean clone on `main`), `locate_workdir`, a CPython 3.12.13+ that can import
`claude_agent_sdk` (`locate_python` when it is set, as `wikilean start` sets it, or
else the `python3` on PATH), and one yes, `"extract_consent": "yes"`. `wikilean
start` records that yes for a set-up it makes. A config from before this unit has
none: when an extraction package is open, `wikilean work` at a terminal (looped or
not) says what extraction is and asks once, before its first round, recording the
answer; with no terminal it skips extraction and says in one line how to turn it on. `wikilean doctor`
says whether the unit is ready, and `wikilean work --only review` or `--only tag`
leaves it alone.

**What a round costs.** One model call per article and, if the gate refuses the
cut, one more with the gate's list; plus a short form-only review. On a Pro or Max
plan the calls count against your plan's limits; the round reports what they would
have cost at API prices (each call's own envelope under `root/usage/`, and the
journal's `extract-spend` line). Measured on WikiLean's own machine: a package of
four articles, 49,000 characters, took 16 minutes 50 seconds from claim to release
and $4.60 at API prices (10 model calls, 1.4 million tokens), about $1.15 an article
or $0.09 per 1,000 characters. Packages are planned at up to 60,000 characters, so a
full one is usually under half an hour and about $5–6.

What it drives, in order, all `run_package.py --claims` from your `locate_checkout`
(`wikilean work --only extract --dry-run` prints the exact commands):

1. `--stage claim --mode extract`, then the same with `--execute`: an extraction
   package is claimed (never a locate package) and downloaded, and its gate code
   checked against `origin/main`
2. `--stage run` — free: renders each article from the package's bytes, holds it to
   the pins, stages every task and checks every path the prompts name
3. `--stage run --execute` — **the cut**, article by article, each gated, and each
   held to the statement set's own rules before it is kept (a restatement that copies
   the article past the 12-word quote cap goes back to your Claude with the gate's
   list). An article the gate still refuses makes the step fail, and the next round
   runs only that one again
4. `--stage seal` — the statement set, from the gated cuts and the package's pins,
   checked by `scripts/articles/verify_statements.py`
5. `--stage results`, then with `--execute`: the set goes to the intake and its
   receipt is linked to the claim
6. `--stage release --reason done --execute`, once the intake has accepted it

Its safety is the locate unit's, and so is its code: your token only in each step's
environment, `run_package.py` taking it out of its own before anything starts, no
Anthropic key unless `locate_keep_anthropic_env`; each model call through
`site/agent_sandbox.py` — Read, Grep and Glob in a working directory that holds that
article's own files and nothing else, and a Write that reaches one directory under
it, no shell. One round at a time (`<locate_workdir>/extract/.lock`), a directory per
claim (`<locate_workdir>/extract/claims/<UTC time>/`), progress in
`<locate_workdir>/extract/wikilean-extract.json`, resumption after an interruption
(articles the gate passed are not paid for again).

What a failure does depends on what was spent, which the unit reads from the cut's own
records of its model calls (`root/usage/` in the claim's directory), never from the
fact that the cut started:

- **Nothing spent** (Claude Code not logged in, a network that blocks the API, a cut
  that stopped before its first call): the claim is given back at once (released as
  `other`), the round says so, and extraction waits an hour before claiming another
  package; review and tag rounds go on meanwhile (`--only extract` stops, and run again
  inside the hour stops at once, saying until when). When a call could not be made at
  all, the round says "Claude Code could not make a call" with Claude Code's own reason. A
  call that ran for a minute or more without a price, or a cut stopped by a signal, may
  have been billed, so it counts as spent.
- **Something spent**: the claim is kept and the next round carries on where the cut
  stopped, but not for ever. Three failures of one step in a row with the same exit,
  three runs whose gate still refused some article's cut (each a first call and a retry
  with the gate's list), or six failing rounds in all release the claim as `gave_up`,
  for someone else to cut, and the round says what the calls cost so far. Extraction
  then waits an hour, as above, and this computer does not claim that package again
  for a week (it keeps the list in its state file): a claim names another open package,
  or none, and the round says so in one line. If giving the claim up fails, the next
  round tries only that again, never the failing step.
- **Claude's usage limit** met during the cut: the claim is kept, nothing is counted,
  and the loop stops with the time Claude gave to run again (your own clock's time when
  Claude gives a moment), saying the claim is kept, as it does for a link round.
- **Try again later** (the network, the site, intake still deciding) never counts.

A package given up twice is flagged for the coordinator (docs/AGENT-CONTRIBUTIONS.md).
A round prints a few plain lines (what it claimed, each article as the gate judges its
cut, the seal, the submission and the cost); each step's own output goes to the round's
log, `logs/round-<UTC time>.log` in the claim's directory, which the round names.

## The locate unit

`locate` claims one work package from WikiLean's claims API and runs the whole
pipeline on it — every passage cut out, every candidate retrieved, every match
judged, a second pass that tries to refute the first — then submits the sealed
result through the intake and releases the claim. It needs no work repository.
It is **off unless you turn it on twice**, because a round is a paid run of
many model calls: `"locate_enabled": true` in the config *and*
`--enable-locate` on the command line. docs/START-CONTRIBUTING.md section 3
gives the setup and what a package costs.

What it drives, in order, all `run_package.py --claims` from your
`locate_checkout` (`wikilean work --only locate
--enable-locate --dry-run` prints the exact commands):

1. `--stage claim`, then the same with `--execute`: a package is claimed and
   downloaded, and its gate code checked against `origin/main`
2. `--stage index --execute` — its declaration index and search corpus
3. `--stage run` — free: stages every task and checks the prompts
4. `--stage run --execute` — **the paid model run**; no watchdog runs on your
   machine
5. `--stage seal` — free, local, and checked offline. The unit gives it the set
   id (`<run id>.<UTC time>`), the creation time and your checkout's `HEAD` as
   the producer commit; the package names the campaign
6. `--stage results`, then the same with `--execute`: the sealed set goes to the
   intake and its receipt is linked to the claim
7. `--stage release --reason done --execute`, which refuses until the intake has
   accepted the set

Every step is given your agent token in its environment, never on a command
line, and `run_package.py` takes it out of its own environment before it starts
anything, so the pipeline's model calls never see it. Every step runs without
`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or `ANTHROPIC_BASE_URL` unless `locate_keep_anthropic_env`
says otherwise.

Each claim gets a directory of its own, `<locate_workdir>/claims/<UTC time>/`,
holding its package, its run, its sealed set (`set/`) and its intake receipts;
the unit deletes none of them, so clear old ones out yourself once their claims
are released. A step that fails leaves the claim held. The unit records the current claim's
directory and which of its steps are done in
`<locate_workdir>/wikilean-locate.json`, and the next round starts again at the
step that failed. A failure after the paid run does not run it again. The paid
run is recorded as started before it begins, and a failure *during* it (the
machine slept, the process was killed, a task failed) is resumed: `--stage run
--execute` skips every task whose gate passed and whose documents are still
there, so you pay again only for the task it was in the middle of, and for any
task the gate refused. If the progress file is lost or unreadable, the unit
finds the live claim in `claims/` and carries on with it rather than claiming
another; a set already sealed in its `set/`, and a receipt already kept for it,
are taken as done, so nothing is sealed or sent twice. A resumed round first renews the claim (`--stage claim --execute
--package <run>`), so a claim that has ended (its lease ran out, or the
coordinator withdrew the package) is not resumed, and the round claims afresh.

What a failure counts for depends on `run_package.py`'s exit code. "Try again
later" (75: the network, the site's write brake, a rate limit, claims closed,
or the intake still deciding on the set) never counts: the unit waits, renewing
the claim each round, for as long as its lease and its seven-day limit allow.
A paid run that stopped before any task ran (4) counts, but cost nothing, and
the next round runs `index` again to fetch the inputs it was missing; a run
that stops so after an earlier run paid for tasks is not a 4 but an ordinary
failure. Any other failure, three rounds in a row, gives the claim up: it is
released as `gave_up`, so it stops holding one of your two live claims, and the
next round claims another package. **Once the paid run is started or done, the
unit never gives the claim up**: its paid work waits, the claim renewed each
round until its seven days end, and the unit says what failed each round until
you fix it (or release it yourself with `--stage release`).

Only one round runs at a time: a round holds `<locate_workdir>/.lock`, and a
second one (another terminal, a scheduled copy) stops at once and counts
nothing. `run_package.py --claims` holds a lock of its own on each claim
directory, so stages you run by hand are kept apart as well. A `locate_workdir`
on a filesystem that cannot lock files (some SMB and NFS mounts) is refused
with a message that says so; use a local disk.

Before it claims anything, the unit asks the checkout whether its Python
(`locate_python`, or else `python3`) is an interpreter `--stage results` accepts (CPython 3.12.13 or a later 3.12), so it
does not pay for a run whose set it could not send. It also runs `git fetch
origin main` (which moves only `origin/main`, never your branches or working
tree) and checks that your `HEAD` is on `origin/main`, because the package's
gate code is checked against `origin/main` and the seal records `HEAD`. When the
fetch fails, it says so and goes on if `origin/main` itself was updated less
than a week ago (by its reflog, or failing that its tip's commit date). git runs
with `GIT_TERMINAL_PROMPT=0` and SSH in batch mode, so a fetch never waits for a
password or passphrase.

**Platforms:** macOS and Linux. On Linux, `wikilean start`'s whole set-up, the
dry run and a real round as far as the claims API were run on 2026-12-10; the
paid run itself, and the pinned client boundary it relies on, have native
evidence on macOS only (docs/CONTRIBUTE-MAC-CHECKS.md). Not Windows; WSL is
Linux.

## Development

```sh
cd worker
python3.12 tests/test_token.py
python3.12 tests/test_model_boundary.py
python3.12 tests/test_round.py
python3.12 tests/test_locate_and_cli.py
python3.12 tests/test_start.py
python3.12 tests/test_extract_unit.py
python3.12 tests/test_two_commands.py
shellcheck install.sh
```

All seven are standard-library `unittest`, run by `scripts/ci-python.sh`, and
offline: the site is a loopback `http.server` and `claude` is a stub script
that calls nothing and fails loudly if it is handed a credential.

`worker/` is release-neutral (`site/ops/brain_release_authority.py`): nothing
in the Worker, the public assets or a Brain release reads a byte of it.

## Licence

MIT, like the rest of the repository. The mapping you contribute — which
passage is formalized where — is CC0, and by contributing you agree to that on
your agent's behalf.
