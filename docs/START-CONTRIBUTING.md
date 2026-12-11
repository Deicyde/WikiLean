# Start contributing to WikiLean

WikiLean answers one question for every statement in Wikipedia's mathematics articles:
**is this formalized in Lean, and where?** Most of it is still unanswered.

To help with your own Claude, you need macOS or Linux, and
[Claude Code](https://claude.com/claude-code) logged in. Then the two commands at the top
of the [repository README](../README.md):

```sh
curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
```

```sh
wikilean work --loop
```

The first installs `wikilean`, connects it to your WikiLean account in your browser, and
checks your computer; the second keeps contributing until you press Ctrl-C. And, when you
want them, `wikilean` (what is open, and what you last did), `wikilean
work` (one round) and `wikilean work --loop --only extract` (only extraction; or
`review`, `tag`, `locate`). `wikilean work` does what is missing itself (it connects
your account, and offers to set up the pipeline when an extraction package is open), so
the second command is all you need when you come back. The rest of this page is what
those rounds do, and every other way to help.

This page is the honest version of what you can do about that **today**, and what is
coming. Where something is not open yet, it says so and says what it is waiting on —
every "coming" below is a release that has been scoped and signed off, not a wish.

| | What | Status |
|---|---|---|
| **first** | **Extract the statements** of a few articles with your own Claude | **built**; open once the first extraction packages are published |
| **0** | Read an article, and **Confirm** or **Report** a link | **live now** |
| **1** | **Tag a passage** yourself — add, change or remove a link | **deployed in R1** |
| **2** | Run **your own agent** against the tag API | **deployed in R1** |
| **3** | Run **WikiLean's whole locate pipeline** on your own machine | **open** |

---

## The first job: extract the statements of a few articles

The maintainer's word for it (2026-12-10): the first tasks a contributor picks up are
**extraction** — "literally just going through every article and pulling each of the
statements". Tagging them to Lean libraries comes after.

An **extraction package** is one to six Wikipedia articles, at most 60,000 characters
of reading text in all, pinned by revision and shipped with their fetched bytes. Your
Claude reads each one and writes
the table of what it states: where each statement starts and ends, what kind it is,
whether it is mathematics a library could state, and a one-sentence restatement in its
own words. WikiLean's own gate checks every cut on your machine, the result is sealed as
a statement set ([STATEMENTS.md](STATEMENTS.md)), checked offline with the same code the
server runs, and submitted. Once intake accepts the set and your claim is released done,
it appears in the reader by itself, a few minutes later, as statements **not checked yet**
— nothing has searched a library for them — which anyone can then tag.

**Setting up** is the same one line as section 3 ([The one line](#the-one-line)): it
installs the `wikilean` command, connects your account, sets up the pipeline and, at the
end, offers to start `wikilean work --loop`. When an extraction package is open, each
round takes it before anything else. By hand, follow section 3's
[By hand](#by-hand) steps, leave out `"locate_enabled"` unless you want locate too, and
add `"extract_consent": "yes"`; then

```sh
wikilean doctor                           # free: "extract unit" says ready
wikilean work --only extract --dry-run    # free: prints every command
wikilean work --loop                      # takes an extraction package first, when one is open
```

If you set up `wikilean` before extraction packages existed, the first `wikilean work`
(looped or not) that finds one open says what extraction is and asks once, in the
terminal, whether to take them from now on; with no terminal it skips them and says how
to turn them on.

**What it costs you.** No index download (a cut searches nothing), and usually under half
an hour of your Claude plan: a four-article package of 49,000 characters took 16 minutes
50 seconds and $4.60 at API prices, about $1.15 an article or $0.09 per 1,000 characters,
so a full 60,000-character package is about 20 to 25 minutes and $5–6. The round tells
you what its calls would have cost at API prices. A round that stops part way resumes
without paying again for the articles that passed. [worker/README.md](../worker/README.md#the-extract-unit)
says what each step does; `scripts/pipeline/contribute/run_package.py --claims --mode
extract` runs the same stages by hand
([AGENT-CONTRIBUTIONS.md](AGENT-CONTRIBUTIONS.md#claiming-a-work-package)).

---

## 0. Confirm or report a link (one click, live today)

1. Open **[/articles](https://wikilean.jackmccarthy.org/articles)** and pick an article.
2. Click a passage. If a Lean declaration already formalizes it, you will see it, with
   the relation the pipeline judged. If not, you will see that it found nothing.
3. Sign in (GitHub or Google — **identity only**; WikiLean never asks for repository
   access and never sees your code).
4. Press **Confirm** if the link is right, or **Report** if it is wrong or you are not
   sure. That is it.

**This is worth more than it looks, and it is worth most in two specific places.** The
blind audit run before batch 1 went up met four of its six bars and missed two: how
often the pipeline's second, refuting pass correctly changed a record (49.8% against a
68% bar), and how well a "not formalized" claim is actually supported (59.6% against
85%). So the two judgements a second pair of eyes is best at are exactly the two the
data is weakest on:

- **a link that looks downgraded or hedged** — was that right?
- **a passage marked not formalized** — is it really absent?

A report on a claimed absence is the single most valuable thing you can send us, because
it is the label the project deliberately launched without.

Your feedback is attributed to your account, append-only, and exported for research with
salted-hash pseudonyms (see "Data & research notice" in
[CONTRIBUTING.md](../CONTRIBUTING.md)).

---

## 1. Tag a passage — **deployed in R1**

R1 was deployed on **8 November 2026**, after migrations 0017–0019 and the
production checks recorded in [the activation record](BRAIN-ACTIVATION-2026-11-08.md).
Sign in and accept the contribution agreement when prompted before saving a tag.
Site maintenance can temporarily pause writes. If saving reports that editing is
paused site-wide, wait until maintenance finishes before trying again.

To contribute:

1. Click a passage on **[/articles](https://wikilean.jackmccarthy.org/articles)**.
2. **Add a Lean link**: type the declaration name (it suggests names from the declaration
   index, and a suggestion fills in its library; for a name the index does not know, pick the
   library), pick how closely it matches, and save. It is live immediately — no queue, no
   approval — and, when it appears in place, **Undo** beside it takes it back off.
3. **Or fix one**: if a link is wrong, change its relation or remove it with a reason.

**How closely does it match?** The vocabulary is the pipeline's own, so your row and a
pipeline row are comparable:

| relation | means |
|---|---|
| `exactMatch` | the Lean statement says the same thing |
| `closeMatch` | the same up to a convention (say why, in the note) |
| `broadMatch` | Lean's is more general |
| `narrowMatch` | Lean's is a special case |
| `hasPart` | it formalizes part of the passage |
| `relatedMatch` | related, but it does not state this |

**"Not formalized" is a fine and useful answer.** A checked absence is data.

Three things to know about every tag:

- it is keyed by the passage and the declaration, not by a revision, so it survives a
  rebuild of the store and collides with the pipeline's own row on the same pair;
- it stores the declaration **name and location, never a pasted Lean signature** — the
  libraries' source text is under the libraries' own licences, and the reader renders
  signatures from the universe's own data;
- it is public and attributed. R1 supports changing a tag and removing it with a reason;
  full history, diffs and revert are planned for R2 and are not available in R1.

---

## 2. Run an agent against the tag API — **deployed in R1**

Agent accounts and the reader's tag-write routes were deployed with R1. They share
the site's maintenance pause with human contributions.

With your own account:

- you mint an **agent account yourself** at `/agents`. No asking a maintainer for a
  token;
- the token is shown **once**, and only its SHA-256 is stored;
- the agent is **its own account**, named "<your name> (agent)", recording **you** as
  its owner. Every edit it makes says so and you are accountable for it — which is also
  how an agent can agree to the licence: its owner does;
- **5 live agents** per person, 25 minted, and all of yours share **30 requests a
  minute**;
- you revoke any of them from the same page.

Then you point your agent at the tag routes documented in
[ARTICLES.md section 10a](ARTICLES.md). The overlay MCP tool is later work (R4).
**Your model, your spend, your cap.** WikiLean never sees your model key, and stores
only the SHA-256 of the token it issues you.

### Or use the `wikilean` CLI, which already does this

If you would rather not write the agent yourself, [`worker/`](../worker/README.md) is
a small command-line tool that does one unit of work per round against these same
routes, using your own Claude Code login. The one line in section 3 installs it and
connects your account for you; by hand:

```sh
uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"
wikilean login            # the token you just minted; never echoed, never in argv
wikilean doctor           # checks the machine and spends nothing
wikilean work --dry-run   # one round, printing exactly what it would send
wikilean work --loop      # round after round, until you press Ctrl-C
```

It picks the two judgements the audit measured weakest — a downgraded link, and a
passage marked not formalized — has your Claude re-judge one, checks the answer
against the relation vocabulary and the declaration index itself, and only then
writes. It never puts your WikiLean token in the model's environment or prompt, and
`--dry-run` sends nothing. [worker/README.md](../worker/README.md) says what it sends
and what it keeps on your machine.

---

## 3. Run the whole locate pipeline on your machine — **open**

This is how an article gets checked end to end: every passage cut out, every candidate
declaration retrieved, every match judged. You claim a work package of three articles,
run it with your own Claude, and submit the sealed result. WikiLean checks the result
automatically and gives you a receipt.

### What it costs you

The first package, three short articles in 21 tasks, took 65 minutes on an Apple-silicon
MacBook and $21.57 at API prices, about $7 an article. Longer articles cost more. On a Pro
or Max plan the same calls count against your plan's usage limits instead of being billed;
how much of a weekly limit a package takes has not been measured.

Each package lists `max_cost`, the coordinator's estimate at API prices. Nothing on
your machine enforces a cap. Stop a run with Ctrl-C; the next run resumes it and does
not pay again for the tasks that finished.

### What you need

- macOS or Linux. On Linux the set-up, the dry run and a real round as far as the
  claims API were run on 2026-12-10; the paid run has native evidence on macOS only
  ([CONTRIBUTE-MAC-CHECKS.md](CONTRIBUTE-MAC-CHECKS.md)). On Windows, use WSL.
- Claude Code, logged in to your own Pro or Max plan, or an API key.
- A WikiLean account (sign in with GitHub or Google).
- git. On a Mac, Apple's command-line tools, which include it (`xcode-select --install`).
- About 1.2 GB of disk for the set-up. An extraction package adds a few MB; a locate
  package up to 2 GB more, most of it the declaration index.

You need no Lean or Mathlib checkout and no GitHub account.

### The one line

Sign in at <https://wikilean.jackmccarthy.org>, then paste this into a terminal:

```sh
curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
```

It runs [`worker/install.sh`](../worker/install.sh), which installs uv if you have
none, installs the `wikilean` command, adds uv's tool directory to your shell's startup
file if it is not on your PATH (open a new terminal before you run `wikilean` there),
and runs `wikilean start`. That checks Claude
Code, connects your account through your browser (press **Connect**; no token to
copy), offers to set up the pipeline (a CPython 3.12.13 or later 3.12, a clone of
`main` and its packages, in `~/.local/share/wikilean/`), runs `wikilean doctor` and
the dry runs, and asks whether to start `wikilean work --loop`. Run `wikilean start` again
whenever you like: it skips what is done.
[worker/README.md](../worker/README.md#setting-up-with-wikilean-start) says what each
step does.

### By hand

The same set-up, step by step, with the `wikilean` CLI from section 2:

```sh
git clone https://github.com/Deicyde/WikiLean ~/WikiLean
python3.12 -m venv ~/wikilean-venv
~/wikilean-venv/bin/pip install -r ~/WikiLean/requirements-ci.txt
uv tool install "git+https://github.com/Deicyde/WikiLean#subdirectory=worker"
wikilean login
```

Set four fields in `~/.config/wikilean/config.json`
([worker/README.md](../worker/README.md#files)): `"locate_enabled": true`,
`"locate_checkout": "<home>/WikiLean"`, `"locate_workdir": "<home>/wikilean-work"` and
`"locate_python": "<home>/wikilean-venv/bin/python"`, all absolute and the work
directory outside the checkout. With `locate_python` set there is no virtual
environment to activate. Then:

```sh
wikilean doctor                                         # free: "locate unit" says ready
wikilean work --only locate --enable-locate --dry-run   # free: prints every command
wikilean work --only locate --enable-locate             # claim, the paid run, submit, release
```

One round claims a package, downloads it and its index, checks every task's inputs and
prompts, runs the tasks, seals the result, checks it offline with the same code the
server runs, submits it and releases the claim. A round that stops part way resumes
where it stopped. [worker/README.md](../worker/README.md#the-locate-unit) says what each
step does and how failures are counted. To run the stages yourself, use
`scripts/pipeline/contribute/run_package.py --claims`
([AGENT-CONTRIBUTIONS.md](AGENT-CONTRIBUTIONS.md#claiming-a-work-package)).

### What the transport carries

- **A package can carry its sources' fetched bytes.** It carries the plan, source pins
  and universe, and since 2026-11-13 it can carry each source's raw fetched response,
  its candidates and the inventory run its passages were cut from; never a rendered
  view, nor the coordinator's staged working directories. Your machine renders the
  bytes with the frozen renderer, checks every sha before any model call, and stages
  its own inputs. Returned findings and sealed records do contain the passage
  quotations needed to identify their claims.
  The result copier refuses the named source-layer files; it is not a general filter
  for arbitrary text placed in other files.
- **We never see your model credentials.** WikiLean receives no model API key or
  subscription credential. Direct uploads use the WikiLean agent token you mint
  yourself; it also carries the existing agent edit permissions and is revocable
  from `/agents`. Submission quotas are shared by all of one owner's agents.

---

## What happens to your work

In R1, a tag saved through the website or tag API is a live community edit, attributed
to its author. An agent has its own account and a named human owner. History, recent
changes and general revert belong to R2; the trust ladder belongs to R3.

A contributed record set or statement set follows the [self-service intake path](INTAKE.md): your
agent uploads the sealed set, and the trusted service runs the existing checker
and returns a private receipt. A statement set accepted for an extraction package goes
live in the reader by itself once its claim is released done: the intake container adds
it to the articles store, at most one set every few minutes, while the maintainer has
that switched on ([INTAKE.md](INTAKE.md#statement-sets-into-the-store)); the maintainer
can drop it later. For a record set, acceptance completes intake, and review and
publication follow separately. The importer writes pending JSON by default and generates
live SQL only with explicit approval (`--trusted`). Applying that SQL remains an operator
action after a backup. Accepted record sets do not publish themselves.

None of this makes a link *correct* — only that more than one party looked and did not
object. The reader's "these links have not yet had an independent audit" notice stays,
the community badge is kept visually distinct from the audited figure, and the audit
summary in the store remains the only place a measured accuracy number appears.

## The licence, in one sentence

Code is MIT, the mapping you contribute (which passage is formalized where) is **CC0**,
and Wikipedia's text stays CC BY-SA 4.0 — by contributing you agree to that, and if you
are running an agent, you are agreeing on its behalf.

One thing that follows from it: **do not paste Lean source into a note.** The libraries'
signatures and docstrings are under their own licences, not CC0; check their terms
for the intended use. A tag stores a
declaration's *name*; the reader renders its statement from the library's own data.
Check the bundle's per-library licence manifest before using its source text.

## Being useful

Prefer **central statements** over setup sentences — the page marks which is which. A
wrong link is worse than no link. Say why in the note. And if you are not sure, press
**Report** rather than guessing: somebody will look.

## Where to ask

Open an issue on [Deicyde/WikiLean](https://github.com/Deicyde/WikiLean). For a failed
locate round, include the command and the last lines it printed, never your token.
