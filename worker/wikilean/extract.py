"""The extract unit: cut a few articles into statements, seal the cut, send it to intake.

The maintainer, 2026-12-10: "I especially want the first tasks they pick up to be
extractions tasks (literally just going through every article and pulling each of the
statements). The tagging to Lean libraries can come after." So ``work`` tries this unit
**first**, whenever the site has an extraction package open (``mode: "extract"``) and
this machine can run one. A round is the repository's own script, as the locate unit's
is, driven stage by stage from the WikiLean checkout the contributor names
(``locate_checkout``)::

    scripts/pipeline/contribute/run_package.py --claims --mode extract
        claim → run (the cut, gated, article by article) → seal (a statement set)
        → results (intake) → release

What a round costs, and the one yes it needs: an extraction package is one to six
articles, at most 60,000 characters (measured: four articles, 49 KB, took 16 min 50 s and
$4.60 at API prices, so a full package is usually under half an hour and about $5–6),
one model call per article plus at most one retry, on the contributor's own Claude Code.
The locate unit needs two opt-ins because it is a long paid run of many calls over a 2 GB
index; this is the work a new contributor is asked to start with, so it needs one,
``extract_consent`` (``consent``). ``wikilean start`` records it for a set-up it makes,
whose list says so; a config from before this unit is asked once, at a terminal, and a
round nobody can answer (``--loop``, a pipe) skips extraction and says how to turn it on.
``work --only review`` or ``--only tag`` leaves it alone, and the round says what it spent.

Its safety is the locate unit's, and reuses its code (``locate.py``):

* **The token never reaches the model.** Every step gets ``WIKILEAN_AGENT_TOKEN`` in its
  environment and nowhere else; ``run_package.py --claims`` takes it out of its own
  environment before it starts anything, and an Anthropic key is unset (the Max-auth
  gotcha) unless ``locate_keep_anthropic_env`` says otherwise. Each model call runs
  through ``site/agent_sandbox.py``: Read, Grep, Glob and a Write that reaches one
  directory, in a working directory that holds the task's own inputs and nothing else.
* **One round at a time**, under ``<locate_workdir>/extract/.lock``; a claim directory per
  claim; a progress record that a round resumes from after an interruption, and a live
  claim found with no progress is carried on with, its paid run included.
* **A paid run is resumed, never paid twice**: a cut the gate passed is not run again,
  and a cut it refused is retried on the next round. "Paid" means what the run's own
  envelopes under ``root/usage/`` say was spent (``spent``), never that a run started:
  a run that stopped before any call cost anything (a Claude Code that is not logged in,
  a network that blocks the API) releases the claim at once as ``other``, says so, and
  holds extraction for ``UNSPENT_HOLD`` so the next round does not claim another package
  only to fail the same way. A claim with spend on it is kept, but never retried for
  ever: ``GIVE_UP_AFTER`` failures of one step in a row with the same exit, or runs whose
  gate still refused some article (``unfinished``; each one a first call and its retries),
  or ``MAX_FAILED_ROUNDS`` failing rounds in all, release it as ``gave_up``. A give-up
  holds extraction for ``GAVE_UP_HOLD`` too, and this machine records the package
  (``state.gave_up``) and claims another one, or none, for a week: a failure that repeats
  is not paid for again on the same package.
* **A usage limit stops the loop**: when Claude says the plan's usage limit is reached
  inside the cut, the claim is kept (the cut resumes where it stopped) and the loop stops
  with the time to run again, as it does for a link round.
* **Plain output**: a round says what it claimed, each article as the gate judges its
  cut, the seal, the submission and what the calls cost; every step's own output goes
  to the round's log file (``logs/`` in the claim's directory), named once.
* **Spend is reported**: after the run, the round sums what the run's model calls cost
  (their own envelopes under ``root/usage/``), the API price and the tokens, and says it.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import journal, state
from .config import MIN_ATTEMPTS, Config, config_path
from .locate import (CLAIM_JSON, GIVE_UP_AFTER, RETRY_WAIT, RP_NOT_RUN, RP_RETRY, Missing,
                     Step, checkout_problem, child_environment, deadline, head_commit,
                     interpreter_problem, live_claim, new_claim_dir, ours, plain_interpreter_problem,
                     python_of, take_lock)
from .secrets import load_token

RUN_PACKAGE = "scripts/pipeline/contribute/run_package.py"
# The checkout's extraction support; a checkout without it predates extraction packages.
EXTRACT = "scripts/pipeline/contribute/extract.py"
# The package mode this unit claims (contrib_packages.mode).
MODE = "extract"
# Where this unit keeps its claims and its own record, under locate_workdir.
SUBDIR = "extract"
PROGRESS_JSON = "wikilean-extract.json"
PROGRESS_SCHEMA = "wikilean.worker.extract/1"
LOCK_NAME = ".lock"
INTAKE_WAIT = "60"
# run_package.py's exit code for a run that ran and whose gate refused some articles'
# cuts after every attempt (its EXIT_UNFINISHED): the next run pays only for those.
RP_UNFINISHED = 5
# The progress record's count of such runs, kept apart from failures["run"].
UNFINISHED_KEY = "unfinished"
# The model calls a run makes need the Agent SDK in the interpreter run_package.py runs under
# (locate.python_of: ``locate_python``, or the python3 on PATH).
SDK_CHECK = "import claude_agent_sdk"
# run_package.py's sealed set (its SET_DIR) and the receipts it keeps (claims.SUBMISSIONS_DIR).
SET_DIR = "set"
SUBMISSIONS_DIR = "submissions"
CLAIM_KEYS = ("claim-preview", "claim")
# Where a claim's rounds keep the steps' own output, one file a round.
LOGS_DIR = "logs"
# How long extraction waits after a cut that failed with nothing spent: the round released
# the claim, and claiming the next package straight away would fail the same way.
UNSPENT_HOLD = 3600.0
# How long extraction waits after a claim was given up (the package itself is not claimed
# again for state.GAVE_UP_TTL).
GAVE_UP_HOLD = UNSPENT_HOLD
# Why extraction is held (state.held_why), as a person reads it.
HELD_WHY = {"unspent": "an earlier cut stopped before any model call cost anything",
            "gave_up": "this computer gave up a package whose cut kept failing",
            "claims": "this account has made today's extraction claims (the site's daily cap)"}
# A claim with spend on it is given up after this many failing rounds, however they failed.
MAX_FAILED_ROUNDS = 2 * GIVE_UP_AFTER
# Each step as a person reads it, when it fails.
PLAIN = {"claim-preview": "looking for a package", "claim": "claiming the package",
         "renew": "renewing the claim", "run-preview": "preparing the articles",
         "run": "the cut", "seal": "sealing the set", "results-preview": "checking the set",
         "results": "sending the set", "release": "releasing the claim"}


# What extraction is, said once to a contributor whose config predates this unit.
NOTICE = ("New: when WikiLean has an extraction package open, `wikilean work` can take it first. "
          "Your Claude cuts a few Wikipedia articles into their statements, in its own words, "
          "and the round submits the checked set. A full package usually takes under half an "
          "hour and about $5–6 of usage at API prices, on your own Claude plan; WikiLean bills "
          "nothing.")


def consent(config: Config, options, *, log=print) -> bool:
    """Whether this machine has said yes to extraction rounds (``extract_consent``).

    Never asked: with somebody at the terminal (``options.prompt``) this says what
    extraction is, asks once, and records the answer in config.json and the journal; with
    nobody there it says, in one line, how to turn it on. A dry run spends nothing, so it
    needs no yes.
    """
    if options.dry_run or config.extract_consent == "yes":
        return True
    how = (f'run `wikilean work` in a terminal and answer yes, or set "extract_consent": "yes" '
           f"in {config_path()}")
    if config.extract_consent == "no" or options.prompt is None:
        said = "you said no" if config.extract_consent == "no" else "not turned on yet"
        say_once(log, f"  an extraction package is open, but extraction rounds are off ({said}): {how}")
        return False
    from .start import save_fields

    log(f"  {NOTICE}")
    try:
        answer = options.prompt("  Take extraction packages from now on? [y/N] ").strip().lower()
    except EOFError:
        answer = ""
    agreed = answer in ("y", "yes")
    config.extract_consent = "yes" if agreed else "no"
    save_fields(extract_consent=config.extract_consent)
    journal.write("extract-consent", answer=config.extract_consent)
    log("  recorded: extraction rounds are on" if agreed
        else f"  recorded: extraction rounds stay off; to turn them on later, set "
             f'"extract_consent": "yes" in {config_path()}')
    return agreed


def top_dir(config: Config) -> Path:
    return Path(config.locate_workdir).expanduser() / SUBDIR


def checkout_of(config: Config) -> str:
    return str(Path(config.locate_checkout).expanduser())


def preconditions(config: Config, *, sdk: bool = True) -> list[Missing]:
    """Everything that must be true before the unit can run, and is not.

    ``sdk`` also asks the pipeline's interpreter (``locate_python``, or ``python3``) whether
    it can import the Agent SDK, which costs a subprocess; ``work`` asks it only when a
    package is open.
    """
    missing: list[Missing] = []
    checkout = Path(config.locate_checkout).expanduser() if config.locate_checkout else None
    if not checkout or not checkout.is_dir():
        missing.append(Missing("a WikiLean checkout",
                               'set "locate_checkout" to a clone of Deicyde/WikiLean '
                               "(`wikilean start` does)"))
    else:
        for script in (RUN_PACKAGE, EXTRACT):
            if not (checkout / script).is_file():
                missing.append(Missing(f"{script}", f"not in {checkout}; pull a newer main"))
    if not config.locate_workdir:
        missing.append(Missing("a work directory", 'set "locate_workdir" to a scratch directory'))
    python = python_of(config)
    if config.locate_python and not os.access(python, os.X_OK):
        missing.append(Missing("the pipeline's Python", f"{config.locate_python} is not there; "
                                                        "run `wikilean start` to set it up again"))
    elif not config.locate_python and not shutil.which("python3"):
        missing.append(Missing("python3", "the pipeline runs under CPython 3.12"))
    elif sdk and subprocess.run([python, "-I", "-c", SDK_CHECK], capture_output=True,
                                env=child_environment(None, python=python)).returncode != 0:
        missing.append(Missing("the Claude Agent SDK",
                               f"{python} cannot import claude_agent_sdk: "
                               + ("run `wikilean start` again" if config.locate_python
                                  else "pip install claude-agent-sdk")
                               + " (the cut's model calls run through it)"))
    if not shutil.which("git"):
        missing.append(Missing("git", "the seal records the checkout's commit"))
    if load_token() is None:
        missing.append(Missing("an agent token", "run `wikilean login`"))
    return missing


def parallel_of(config: Config) -> int:
    """How many articles the run step cuts at once: ``extract_parallel``, or 1 for a
    checkout whose run_package.py is from before ``--parallel`` and would refuse it."""
    if config.extract_parallel <= 1:
        return 1
    return config.extract_parallel if _takes(config, "--parallel") else 1


def attempts_of(config: Config) -> int:
    """How many calls the run step may spend on one article: ``extract_attempts``, or the
    pipeline's own two for a checkout whose run_package.py has no ``--max-attempts``."""
    if config.extract_attempts <= MIN_ATTEMPTS:
        return MIN_ATTEMPTS
    return config.extract_attempts if _takes(config, "--max-attempts") else MIN_ATTEMPTS


def _takes(config: Config, flag: str) -> bool:
    """Whether the checkout's run_package.py declares ``flag``."""
    try:
        script = (Path(checkout_of(config)) / RUN_PACKAGE).read_text(encoding="utf-8")
    except OSError:
        return False
    return f'"{flag}"' in script


def _package(config: Config, workdir: str) -> list[str]:
    return [python_of(config), f"{checkout_of(config)}/{RUN_PACKAGE}", "--claims", "--workdir", workdir,
            "--base-url", config.base_url]


def renew_step(config: Config, workdir: str, run_id: str) -> Step:
    return Step("renew", "renew the claim and check its package again",
                [*_package(config, workdir), "--stage", "claim", "--execute", "--package", run_id])


def give_up_step(config: Config, workdir: str, failed: Step, count: int, *,
                 unfinished: bool = False) -> Step:
    why = (f"the gate refused some article's cut in {count} runs" if unfinished
           else f"{failed.key} failed {count} rounds in a row")
    return Step("give-up", f"release the claim: {why}",
                [*_package(config, workdir), "--stage", "release", "--reason", "gave_up",
                 "--note", f"wikilean CLI: {why}", "--execute"])


def steps(config: Config, workdir: str | None = None, seal: dict | None = None, *,
          run_id: str | None = None) -> list[Step]:
    """The exact commands, in order, one extract round runs in a claim's ``workdir``
    (``run_id``: the package to claim, when not the first free one)."""
    workdir = workdir or f"{top_dir(config) / 'claims'}/<UTC time>"
    seal = seal or {"set_id": "<run id>.<created>", "created": "<created>",
                    "producer_commit": "<the checkout's HEAD>"}
    package = _package(config, workdir)
    parallel = parallel_of(config)
    attempts = attempts_of(config)
    which = ["--package", run_id] if run_id else []
    return [
        Step("claim-preview", "see which extraction package would be claimed (preview)",
             [*package, "--stage", "claim", "--mode", MODE, *which]),
        Step("claim", "claim it and download its package",
             [*package, "--stage", "claim", "--mode", MODE, *which, "--execute"]),
        Step("run-preview", "render its articles, stage every task and check every prompt "
                            "(free, calls no model)", [*package, "--stage", "run"]),
        Step("run", "the cut: one model call per article, gated", [
            *package, "--stage", "run", "--execute",
            *(["--parallel", str(parallel)] if parallel > 1 else []),
            *(["--max-attempts", str(attempts)] if attempts > MIN_ATTEMPTS else [])]),
        Step("seal", "seal the cut as a statement set and check it as intake will",
             [*package, "--stage", "seal", "--set-id", seal["set_id"], "--created",
              seal["created"], "--producer-commit", seal["producer_commit"]]),
        Step("results-preview", "submit the statement set (preview)",
             [*package, "--stage", "results"]),
        Step("results", "submit the statement set and link it to the claim",
             [*package, "--stage", "results", "--execute", "--wait", INTAKE_WAIT]),
        Step("release", "release the claim as done, once intake accepts the set",
             [*package, "--stage", "release", "--reason", "done", "--execute"]),
    ]


def _read(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def progress_of(top: Path) -> tuple[dict | None, Path | None]:
    record = _read(top / PROGRESS_JSON)
    if not (record and record.get("schema") == PROGRESS_SCHEMA
            and isinstance(record.get("done"), list) and isinstance(record.get("workdir"), str)):
        return None, None
    current = ours(top, Path(record["workdir"]))
    return (record, current) if current else (None, None)


def save_progress(top: Path, record: dict) -> None:
    top.mkdir(parents=True, exist_ok=True)
    path = top / PROGRESS_JSON
    scratch = path.with_name(f".{PROGRESS_JSON}.part")
    scratch.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    scratch.replace(path)


def orphaned_claim(top: Path) -> tuple[Path, dict] | None:
    """A live claim in one of this unit's claim directories, the newest; or None."""
    found = []
    for path in sorted((top / "claims").glob(f"*/{CLAIM_JSON}")):
        directory = ours(top, path.parent)
        record = live_claim(directory) if directory else None
        if record:
            found.append((directory, record))
    return found[-1] if found else None


def seal_values(claim: dict, producer_commit: str, moment: _dt.datetime | None = None) -> dict:
    moment = (moment or _dt.datetime.now(_dt.timezone.utc)).astimezone(_dt.timezone.utc)
    return {"set_id": f"{claim['run_id']}.{moment.strftime('%Y%m%dT%H%M%SZ')}",
            "created": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "producer_commit": producer_commit}


def adopted_progress(directory: Path, claim: dict, producer_commit: str) -> dict:
    """The progress of a live claim found with none recorded, from what it already holds."""
    keys = [step.key for step in steps(Config())]
    done = list(CLAIM_KEYS)
    sealed = _read(directory / SET_DIR / "SEAL.json")
    commit_ok = re.compile(r"[0-9a-f]{40}")
    if sealed and isinstance(sealed.get("set_id"), str) and isinstance(sealed.get("created"), str) \
            and isinstance(sealed.get("producer_commit"), str) \
            and commit_ok.fullmatch(sealed["producer_commit"]):
        seal = {"set_id": sealed["set_id"], "created": sealed["created"],
                "producer_commit": sealed["producer_commit"]}
        done = keys[:keys.index("seal") + 1]
        receipts = directory / SUBMISSIONS_DIR / str(claim["claim_id"])
        kept = [_read(path) for path in sorted(receipts.glob("sub-*.json"))] \
            if receipts.is_dir() and not receipts.is_symlink() else []
        if any(((record or {}).get("submission") or {}).get("state") not in (None, "rejected", "failed")
               for record in kept):
            done = keys[:keys.index("results") + 1]
    else:
        claimed = claim.get("claimed_at")
        moment = _dt.datetime.fromtimestamp(claimed / 1000, _dt.timezone.utc) \
            if isinstance(claimed, (int, float)) and claimed > 0 else None
        seal = seal_values(claim, producer_commit, moment)
    return {"schema": PROGRESS_SCHEMA, "workdir": str(directory), "claim_id": claim["claim_id"],
            "run_id": claim["run_id"], "seal": seal, "done": done, "failures": {}}


def spend(workdir: Path) -> dict:
    """What the run's model calls cost, from their own envelopes (``root/usage/*.json``).

    The API price each call reports (``total_cost_usd``; on a Pro or Max plan it is what
    the call would have cost by API, not a charge) and its tokens. A call that left no
    price is counted, not priced: its seconds are in its envelope.
    """
    total = {"calls": 0, "unpriced": 0, "usd": 0.0, "input_tokens": 0, "output_tokens": 0,
             "cache_read_tokens": 0, "cache_write_tokens": 0, "seconds": 0.0}
    for path in sorted((Path(workdir) / "root" / "usage").glob("*.json")):
        record = _read(path)
        if record is None or record.get("dry_run"):
            continue
        total["calls"] += 1
        cost = record.get("total_cost_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            total["usd"] += float(cost)
        else:
            total["unpriced"] += 1
        usage = record.get("usage") if isinstance(record.get("usage"), dict) else {}
        for key, name in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
                          ("cache_read_tokens", "cache_read_input_tokens"),
                          ("cache_write_tokens", "cache_creation_input_tokens")):
            value = usage.get(name)
            if isinstance(value, int) and not isinstance(value, bool):
                total[key] += value
        seconds = record.get("duration_ms")
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
            total["seconds"] += seconds / 1000
        else:
            elapsed = (record.get("agent_call") or {}).get("elapsed_s") \
                if isinstance(record.get("agent_call"), dict) else None
            if isinstance(elapsed, (int, float)):
                total["seconds"] += float(elapsed)
    total["usd"] = round(total["usd"], 4)
    total["seconds"] = round(total["seconds"], 1)
    return total


def describe_spend(total: dict) -> str:
    tokens = (total["input_tokens"] + total["output_tokens"] + total["cache_read_tokens"]
              + total["cache_write_tokens"])
    return (f"{total['calls']} model call(s), {tokens:,} tokens, ${total['usd']:.2f} at API prices"
            + (f" ({total['unpriced']} call(s) left no price)" if total["unpriced"] else ""))


def daily_cap(said: str) -> bool:
    """Whether a claim step's output is the site's daily claim cap (claims.ts ``claim_quota``),
    which no wait shorter than the rest of the UTC day lifts."""
    return "claim_quota" in said or "claims today" in said


def next_utc_midnight(now: float | None = None) -> float:
    """The moment claims.ts counts a new UTC day from."""
    now = time.time() if now is None else now
    return (int(now) // 86400 + 1) * 86400.0


def resume_time(moment: float) -> str:
    """A moment as a person reads it: their own clock, and the day when it is not today."""
    local = time.localtime(moment)
    if time.strftime("%Y-%m-%d", local) == time.strftime("%Y-%m-%d"):
        return time.strftime("%H:%M", local) + " your time"
    return time.strftime("%H:%M on %a %d %b", local) + " your time"


def say_once(log, line: str) -> None:
    """Say a line once in this process: a loop does not repeat it every round."""
    if line not in _SAID:
        _SAID.add(line)
        log(line)


_SAID: set[str] = set()


def cannot_cut(why: str = "") -> str:
    """The one line `start`, `work` and the loop say when an extraction package is open and
    this computer cannot cut it (``why``: the plain reason, if there is one)."""
    return ("  an extraction package is open, but this computer cannot cut it yet"
            + (f" ({why})" if why and why != "not set up yet" else "")
            + ": `wikilean start` sets it up. Other work goes on meanwhile.")


#: An unpriced call that ran this long (a timeout, a call killed part-way) may have been
#: billed, so it counts as spent: a claim is only given back when nothing can have been.
UNPRICED_SPENT_SECONDS = 60.0


def spent(total: dict | None) -> bool:
    """Whether the run's envelopes record anything spent: a price, a token, or an unpriced
    call that ran for a minute or more."""
    total = total or {}
    return bool(total.get("usd")) or any(total.get(key) for key in (
        "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")) \
        or bool(total.get("unpriced") and total.get("seconds", 0) >= UNPRICED_SPENT_SECONDS)


def call_error(workdir: Path, since: float) -> str | None:
    """Why Claude Code could not make a call, in the first failed envelope the run wrote
    since ``since`` (its first line); None when no call failed."""
    for path in sorted((Path(workdir) / "root" / "usage").glob("*.json")):
        try:
            if path.stat().st_mtime < since - 1:
                continue
        except OSError:
            continue
        record = _read(path) or {}
        if record.get("dry_run") or not record.get("is_error"):
            continue
        call = record.get("agent_call") if isinstance(record.get("agent_call"), dict) else {}
        why = str(call.get("why") or record.get("result") or "").strip()
        return why.splitlines()[0][:200] if why else "it gave no reason"
    return None


def usage_limit_in(workdir: Path, since: float, said: str = "") -> str | None:
    """When the run's calls since ``since`` say the plan's usage limit is reached: when it
    resets, in Claude's words ("" for none); None when none says so."""
    from .model import usage_limit

    texts = [said]
    for path in sorted((Path(workdir) / "root" / "usage").glob("*.json")):
        try:
            if path.stat().st_mtime < since - 1:
                continue
        except OSError:
            continue
        record = _read(path) or {}
        if record.get("dry_run") or not record.get("is_error"):
            continue
        call = record.get("agent_call") if isinstance(record.get("agent_call"), dict) else {}
        texts.append(f"{record.get('result') or ''}\n{call.get('why') or ''}")
    for text in texts:
        limit = usage_limit(text)
        if limit is not None:
            return limit
    return None


def package_titles(workdir: Path, run_id: str) -> dict[str, str]:
    """``{source id: title}`` of the claimed package's articles, from its sources.jsonl."""
    titles: dict[str, str] = {}
    path = Path(workdir) / "packages" / run_id / "sources.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return titles
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("source_id"), str):
            titles[row["source_id"]] = str(row.get("title") or row["source_id"])
    return titles


def cut_results(workdir: Path, since: float = 0.0) -> dict[str, dict]:
    """``{task id: its attempts record}`` the runner wrote at or after ``since``."""
    found: dict[str, dict] = {}
    for path in sorted((Path(workdir) / "root" / "attempts").glob("*.json")):
        try:
            if path.stat().st_mtime < since - 1:
                continue
        except OSError:
            continue
        record = _read(path)
        if record and isinstance(record.get("task_id"), str):
            found[record["task_id"]] = record
    return found


def describe_cut(record: dict, titles: dict[str, str]) -> str:
    """One article's cut, as the gate judged it."""
    task = str(record.get("task_id") or "")
    source = task[len("inv-"):] if task.startswith("inv-") else task
    title = titles.get(source, source)
    attempts = [entry for entry in record.get("attempts") or [] if isinstance(entry, dict)]
    tries = len(record.get("attempts") or [])
    if (record.get("gate") or {}).get("ok"):
        return f"{title}: the gate passed its cut" + (" on the retry" if tries > 1 else "")
    if attempts and all(entry.get("is_error") for entry in attempts):
        # no cut at all: nothing reached the gate
        return f"{title}: Claude Code could not make a call ({tries} attempt(s))"
    return (f"{title}: the gate refused its cut ({tries} attempt(s)); the next round "
            "tries this article again")


def open_package(site, *, skip: set[str] | frozenset[str] = frozenset(), log=None,
                 most_first: bool = False) -> dict | None:
    """The first free extraction package the site lists and ``skip`` does not name (the
    packages this machine gave up), or None (any error is None). With ``log``, a free
    package skipped is said, once. ``most_first`` takes the one with the most articles
    instead, the first listed among equals."""
    try:
        listed = site.packages()
    except Exception:  # noqa: BLE001 — a listing that fails just means "not this round"
        return None
    free = [row for row in listed.get("packages") or []
            if isinstance(row, dict) and row.get("mode") == MODE and row.get("available")]
    passed = [str(row.get("run_id")) for row in free if row.get("run_id") in skip]
    if passed and log is not None:
        say_once(log, skipped(passed))
    left = [row for row in free if row.get("run_id") not in skip]
    if most_first:
        return max(left, key=articles_in, default=None)
    return left[0] if left else None


def articles_in(row: dict) -> int:
    """How many articles a listed package holds: its tasks, one each; 0 when not said."""
    count = row.get("tasks")
    return count if type(count) is int else 0


def skipped(run_ids: list[str]) -> str:
    """The one line a round says about free packages this machine gave up and leaves."""
    return (f"  {', '.join(run_ids)} {'is' if len(run_ids) == 1 else 'are'} open, but this computer "
            f"gave {'it' if len(run_ids) == 1 else 'them'} up in the last week, so it claims another "
            "package, or none, and leaves those for someone else")


def in_progress(config: Config) -> bool:
    """Whether this unit holds a live claim, which it carries on with before anything else."""
    if not config.locate_workdir:
        return False
    top = top_dir(config)
    progress, current = progress_of(top)
    if progress and current and live_claim(current):
        return True
    return orphaned_claim(top) is not None


def run_extract(config: Config, options, *, log=print):
    """Drive the unit, or explain exactly why it will not run."""
    from .work import EX_FAILED, EX_OK, EX_WAIT, Outcome

    gaps = preconditions(config)
    if gaps:
        for gap in gaps:
            log(f"  missing {gap.what}: {gap.detail}")
        journal.write("round", ok=False, unit="extract", stage="preconditions",
                      missing=[gap.what for gap in gaps])
        return Outcome(EX_FAILED, unit="extract", summary=f"{len(gaps)} prerequisite(s) missing",
                       details={"setup": True})
    top = top_dir(config)
    if options.dry_run:
        plan = steps(config)
        log("\n--- would run --------------------------------------------------")
        for step in plan:
            log(f"# {step.name}\n" + " ".join(step.argv))
        log("--- and nothing else -------------------------------------------\n")
        journal.write("round", ok=True, unit="extract", dry_run=True, sent=False,
                      steps=[step.key for step in plan])
        return Outcome(EX_OK, unit="extract", summary=f"dry run: {len(plan)} steps")
    try:
        lock = take_lock(top)
    except OSError as exc:
        journal.write("round", ok=False, unit="extract", stage="lock", error=str(exc))
        return Outcome(EX_FAILED, unit="extract",
                       summary=f"cannot lock {top / LOCK_NAME}: the filesystem it is on does not "
                               f"support file locks ({exc.strerror or exc}); set \"locate_workdir\" "
                               "to a directory on a local disk")
    if lock is None:
        journal.write("round", ok=True, unit="extract", result="another round is running")
        return Outcome(EX_WAIT, unit="extract", wait=RETRY_WAIT,
                       summary=f"another extract round is running in {top}; this one did nothing")
    try:
        return _run_extract(config, checkout_of(config), top, log=log)
    finally:
        lock.close()


def _run_extract(config: Config, checkout: str, top: Path, *, log=print):
    from .work import EX_FAILED, EX_NOTHING, EX_OK, EX_WAIT, Outcome

    stored = load_token()
    environment = child_environment(stored.token if stored else None,
                                    keep_anthropic_env=config.locate_keep_anthropic_env,
                                    python=python_of(config))
    current: Path | None = None
    started_at = time.time()
    said: dict[str, str] = {}
    logfile: dict[str, Path] = {}

    def log_path() -> Path | None:
        """This round's log file, in the claim's directory, named to the person once."""
        if current is None:
            return None
        if "path" not in logfile:
            stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            logfile["path"] = current / LOGS_DIR / f"round-{stamp}.log"
            logfile["path"].parent.mkdir(parents=True, exist_ok=True)
        return logfile["path"]

    def run(step: Step) -> int:
        """Run one step; its own output goes to the round's log file, not to the person."""
        journal.write("extract-step", step=step.key, argv=step.argv)
        path = log_path()
        handle = open(path, "a", encoding="utf-8") if path else None
        try:
            if handle:
                handle.write(f"\n$ {step.name}\n$ {' '.join(step.argv)}\n")
                handle.flush()
            started = time.time()
            watcher = _CutWatcher(current, log, started) if step.key == "run" and current else None
            if watcher:
                watcher.start()
            try:
                done = subprocess.run(step.argv, env=environment, cwd=checkout,
                                      capture_output=True, text=True)
            finally:
                if watcher:
                    watcher.stop()
            out, err = (text if isinstance(text, str) else "" for text in (done.stdout, done.stderr))
            if handle:
                handle.write(out + err + f"[exit {done.returncode}]\n")
            said[step.key] = f"{out}\n{err}"
            return done.returncode
        finally:
            if handle:
                handle.close()

    def last_words(key: str) -> str:
        """The last line a step said that a person can read: its reason, usually."""
        lines = [line.strip() for line in said.get(key, "").splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
        return lines[-1][:240] if lines else ""

    def report_spend(progress: dict | None) -> dict | None:
        if current is None:
            return None
        total = spend(current)
        if total["calls"]:
            journal.write("extract-spend", claim=(progress or {}).get("claim_id"), **total)
        return total

    def where() -> str:
        path = logfile.get("path")
        return f". The round's log: {path}" if path else ""

    def failed(step: Step, code: int, claim: dict | None, progress: dict | None = None):
        journal.write("round", ok=False, unit="extract", stage=step.key, exit=code,
                      claim=(claim or {}).get("claim_id"))
        plain = PLAIN.get(step.key, step.name)
        words = last_words(step.key)
        if not claim:
            if code == RP_RETRY and step.key in CLAIM_KEYS and daily_cap(said.get(step.key, "")):
                until = next_utc_midnight()
                return Outcome(EX_WAIT, unit="extract", wait=max(60.0, until - time.time()),
                               summary="this account has made today's extraction claims (the "
                                       "site's daily cap); it can claim again after "
                                       + resume_time(until),
                               details={"cap": "claims", "until": until})
            if code == RP_RETRY:
                return Outcome(EX_WAIT, unit="extract", wait=RETRY_WAIT,
                               summary=f"{plain}: the site said try again later")
            return Outcome(EX_FAILED, unit="extract",
                           summary=f"{plain} failed" + (f": {words}" if words else "") + where())
        if step.key == "run" and current is not None:
            limit = usage_limit_in(current, started_at, said.get(step.key, ""))
            if limit is not None:
                # The plan's limit, not the cut's: kept, and resumed once it resets.
                journal.write("round", ok=False, unit="extract", stage="run", usage_limit=limit,
                              claim=claim["claim_id"])
                resume = "once it resets" + (f", at {limit}" if limit else "")
                kept = (f"Claude says your plan's usage limit is reached; claim "
                        f"{claim['claim_id']} is kept, and the cut carries on where it stopped")
                return Outcome(EX_WAIT, unit="extract", wait=RETRY_WAIT, summary=kept,
                               details={"stop": kept, "resume": resume})
        if code == RP_RETRY:
            ends = deadline(live_claim(current) or claim) if current else deadline(claim)
            left = None if ends is None else ends - time.time()
            if left is None or left > 0:
                wait = RETRY_WAIT if left is None else max(1.0, min(RETRY_WAIT, left))
                return Outcome(EX_WAIT, unit="extract", wait=wait,
                               summary=f"{plain}: try again later (the site, the network or "
                                       f"intake); claim {claim['claim_id']} is still held")
            log(f"  claim {claim['claim_id']}'s lease or its seven days ran out while waiting")
        if progress is not None and code == RP_NOT_RUN and step.key == "run":
            # nothing was paid for in this directory, so the run is not started after all
            progress.pop("started", None)
            progress["done"] = [key for key in progress.get("done", []) if key != "run-preview"]
        total = spend(current) if current is not None else {}
        if step.key == "run" and code not in (RP_NOT_RUN,) and code >= 0 and not spent(total):
            # (a run killed by a signal, code < 0, may have been part-way through a paid call)
            # The cut stopped before any call cost anything: nothing is kept by holding the
            # claim, so it goes back at once, and extraction waits before claiming another.
            released = run(Step("release-other", "release the claim",
                                [*_package(config, str(current)), "--stage", "release",
                                 "--reason", "other", "--note",
                                 f"wikilean CLI: the cut stopped (exit {code}) before any model "
                                 "call cost anything", "--execute"]))
            journal.write("round", ok=False, unit="extract", stage="release-unspent",
                          exit=released, claim=claim["claim_id"], run_exit=code)
            if progress is not None:
                # given back: the next round claims afresh; not given back: it carries on
                # with the live claim from its claim, which a release can follow later
                progress.update(done=[] if released == 0 else list(CLAIM_KEYS), failures={},
                                unspent=True)
                progress.pop("started", None)
                save_progress(top, progress)
            until = time.time() + UNSPENT_HOLD
            error = call_error(current, started_at)
            # Claude Code's own reason when a call failed; never the runner's words about
            # the gate, which only says the calls left no cut
            stopped = (f"Claude Code could not make a call ({error})" if error is not None
                       else "the cut stopped before any model call cost anything"
                       + (f" ({words})" if words and code != RP_UNFINISHED else f" (exit {code})"))
            return Outcome(EX_FAILED, unit="extract",
                           summary=stopped + f", so nothing was spent, and {claim['run_id']} "
                                   + ("went back for someone else to take"
                                      if released == 0 else
                                      f"was to go back, but giving it back failed too (exit {released})")
                                   + ". Extraction waits until " + resume_time(until)
                                   + "; `wikilean doctor` checks that Claude Code works",
                           details={"cap": "unspent", "until": until})
        # A run the gate refused (it ran, and some article's cut did not pass) is counted
        # apart from the steps' other failures, which count only when they repeat.
        unfinished = code == RP_UNFINISHED and step.key == "run"
        counter = UNFINISHED_KEY if unfinished else step.key
        failures = progress.setdefault("failures", {}) if progress is not None else {}
        signature = f"{counter}:{code}"
        if not unfinished and progress is not None and progress.get("last_failure") != signature:
            failures[counter] = 0
        failures[counter] = count = failures.get(counter, 0) + 1
        rounds = 1
        if progress is not None:
            progress["last_failure"] = signature
            progress["failed_rounds"] = rounds = int(progress.get("failed_rounds") or 0) + 1
            save_progress(top, progress)
        paid = spent(total)
        cost = f"; {describe_spend(total)} so far" if paid else ""
        if count < GIVE_UP_AFTER and rounds < MAX_FAILED_ROUNDS:
            if unfinished:
                return Outcome(EX_FAILED, unit="extract",
                               summary=f"the gate refused the cut of some article(s) ({count} of "
                                       f"{GIVE_UP_AFTER} runs); claim {claim['claim_id']} is "
                                       "still held, and the next round runs only those again"
                                       + cost)
            return Outcome(EX_FAILED, unit="extract",
                           summary=f"{plain} failed" + (f" ({words})" if words else
                                                        f" (exit {code})")
                                   + f", {count} of {GIVE_UP_AFTER} times the same way; claim "
                                   f"{claim['claim_id']} is still held, and the next round "
                                   "tries again from there" + cost)
        why = (f"the gate refused the cut of some article(s) in {count} runs" if unfinished
               else f"{plain} failed {count} rounds in a row" if count >= GIVE_UP_AFTER
               else f"{rounds} rounds failed")
        if progress is not None:
            # a release that fails is all the next round tries: never the failing step again
            progress["giving_up"] = {"key": step.key, "count": count, "unfinished": unfinished,
                                     "why": why}
            save_progress(top, progress)
        return give_up(Step(step.key, step.name, []), count, unfinished, why, claim, cost)

    def give_up(step: Step, count: int, unfinished: bool, why: str, claim: dict, cost: str):
        released = run(give_up_step(config, str(current), step, count, unfinished=unfinished))
        journal.write("round", ok=False, unit="extract", stage="give-up", exit=released,
                      claim=claim["claim_id"], failed=step.key, failures=count)
        # this machine does not claim the package again, nor any package for a while
        state.gave_up(claim["run_id"])
        until = time.time() + GAVE_UP_HOLD
        return Outcome(EX_FAILED, unit="extract",
                       summary=f"{why}, so claim {claim['claim_id']} was "
                               + ("released as gave_up, for someone else to cut"
                                  if released == 0
                                  else f"to be released, and that failed too (exit {released}); "
                                       "the next round tries only the release again")
                               + cost + f". Extraction waits until {resume_time(until)}, and this "
                               f"computer does not claim {claim['run_id']} again",
                       details={"cap": "gave_up", "until": until})

    problem = interpreter_problem(checkout, python_of(config))
    if problem:
        journal.write("round", ok=False, unit="extract", stage="interpreter", error=problem)
        return Outcome(EX_FAILED, unit="extract", details={"setup": True, "detail": problem},
                       summary="nothing was claimed: the pipeline cannot run here, because "
                               + plain_interpreter_problem(problem, python_of(config))
                               + " (`wikilean start` sets up a Python that can)")

    progress, current = progress_of(top)
    claim = live_claim(current) if current else None
    if not (progress and claim and progress.get("claim_id") == claim["claim_id"]
            and progress.get("seal")):
        orphan = orphaned_claim(top)
        if orphan and not (progress and current == orphan[0] and progress.get("seal")):
            current, claim = orphan
            commit = head_commit(checkout)
            if commit is None:
                return Outcome(EX_FAILED, unit="extract",
                               summary=f"{checkout} has no commit to record as the set's producer")
            log(f"  found claim {claim['claim_id']} on {claim['run_id']} with no progress "
                "recorded; carrying on with it")
            progress = adopted_progress(current, claim, commit)
            save_progress(top, progress)
    resumed = ended = False
    if progress and claim and progress.get("claim_id") == claim["claim_id"] and progress.get("seal"):
        renew = renew_step(config, str(current), claim["run_id"])
        code = run(renew)
        if live_claim(current) is None:
            log(f"  claim {claim['claim_id']} has ended; claiming another package")
            progress, claim, ended = None, None, True
            logfile.clear()
        elif code != 0:
            return failed(renew, code, claim, progress)
        else:
            resumed = True
            claim = live_claim(current)
            renewed = progress.get("failures", {}).pop("renew", None) is not None
            if str(progress.get("last_failure", "")).startswith("renew:"):
                progress.pop("last_failure")
                renewed = True
            if renewed:
                save_progress(top, progress)
            giving_up = progress.get("giving_up")
            if isinstance(giving_up, dict):
                log(f"  giving claim {claim['claim_id']} on {claim['run_id']} up, as the last "
                    f"round tried to; the round's log: {log_path()}")
                total = spend(current)
                return give_up(Step(str(giving_up.get("key")), "", []),
                               int(giving_up.get("count") or GIVE_UP_AFTER),
                               bool(giving_up.get("unfinished")), str(giving_up.get("why")),
                               claim, f"; {describe_spend(total)} so far" if spent(total) else "")
            last = progress["done"][-1] if progress.get("done") else "claim"
            log(f"  carrying on with {claim['run_id']} (claim {claim['claim_id']}), after "
                f"{PLAIN.get(last, last)}; the round's log: {log_path()}")
    if not resumed:
        problem = checkout_problem(checkout, log=log)
        if problem:
            journal.write("round", ok=False, unit="extract", stage="checkout", error=problem)
            return Outcome(EX_FAILED, unit="extract", summary=f"nothing was claimed: {problem}")
        pick = None
        given = state.gave_up()
        if (given or config.extract_most_first) and not claim:
            # a package this machine gave up is not claimed again, and the fullest one is
            # not always the first: the claim names the package it wants
            from .site import Site

            row = open_package(Site(config.base_url, stored.token if stored else None),
                               skip=given, log=log, most_first=config.extract_most_first)
            if row is None and given:
                journal.write("round", ok=True, unit="extract", result="no package free",
                              skipped=sorted(given))
                return Outcome(EX_NOTHING, unit="extract",
                               summary="no extraction package is free to claim but one this "
                                       "computer gave up")
            pick = str(row["run_id"]) if row else None
        reuse = bool(progress and current and current.is_dir()
                     and (claim or progress.get("claim_id") is None))
        failures = dict(progress.get("failures") or {}) if reuse else {}
        if not reuse:
            current = new_claim_dir(top)
        progress = {"schema": PROGRESS_SCHEMA, "workdir": str(current), "claim_id": None,
                    "done": [], "failures": failures}
        save_progress(top, progress)
        for step in steps(config, str(current), run_id=pick)[:len(CLAIM_KEYS)]:
            code = run(step)
            if code != 0:
                return failed(step, code, live_claim(current), progress)
        claim = live_claim(current)
        if claim is None:
            journal.write("round", ok=True, unit="extract", result="no package free")
            shutil.rmtree(current / LOGS_DIR, ignore_errors=True)
            if ended:
                log("  no other extraction package is free to claim")
            return Outcome(EX_NOTHING, unit="extract", summary="no extraction package is free to claim")
        commit = head_commit(checkout)
        if commit is None:
            return Outcome(EX_FAILED, unit="extract",
                           summary=f"{checkout} has no commit to record as the set's producer")
        progress.update(claim_id=claim["claim_id"], run_id=claim["run_id"],
                        seal=seal_values(claim, commit), done=list(CLAIM_KEYS), failures={})
        save_progress(top, progress)
        titles = package_titles(current, claim["run_id"])
        log(f"  claimed {claim['run_id']}"
            + (f": {len(titles)} article(s) ({', '.join(titles.values())})" if titles else "")
            + f"; the round's log: {log_path()}")

    titles = package_titles(current, claim["run_id"])
    for step in steps(config, str(current), progress["seal"]):
        if step.key in progress["done"]:
            continue
        if step.key == "run":
            if progress.get("started") == "run":
                log("  the cut was started by an earlier round: carrying on (articles the gate "
                    "passed are not paid for again)")
            else:
                parallel = parallel_of(config)
                pace = f"up to {parallel} at once" if parallel > 1 else "one at a time"
                log(f"  cutting {len(titles) or 'the'} article(s) with your Claude, {pace}; "
                    "the gate checks each cut (usually under half an hour)")
                if parallel < config.extract_parallel:
                    say_once(log, f"  (extract_parallel is {config.extract_parallel}, but "
                                  f"{checkout} is from before it: update that checkout)")
            progress["started"] = "run"
            save_progress(top, progress)
        code = run(step)
        if step.key == "run":
            progress["spend"] = report_spend(progress)
            save_progress(top, progress)
        if code != 0:
            return failed(step, code, claim, progress)
        progress["done"].append(step.key)
        progress.pop("started", None)
        progress.pop("last_failure", None)
        progress.get("failures", {}).pop(step.key, None)
        if step.key == "run":
            progress.get("failures", {}).pop(UNFINISHED_KEY, None)
            results = cut_results(current)
            passed = sum(1 for record in results.values() if (record.get("gate") or {}).get("ok"))
            log(f"  the gate passed the cut of {passed} of {len(titles) or len(results)} "
                "article(s)")
        elif step.key == "seal":
            log(f"  sealed {count_statements(current / SET_DIR)} statement(s) into a set, checked "
                "here as intake checks it")
        elif step.key == "results":
            log("  sent the set to WikiLean, where intake checks it again")
        elif step.key == "release":
            log("  intake accepted it, and the claim is released as done")
        save_progress(top, progress)
    total = progress.get("spend") or report_spend(progress) or {}
    if total.get("calls"):
        log(f"  cost: {describe_spend(total)}")
    journal.write("round", ok=True, unit="extract", sent=True, result="released",
                  claim=claim["claim_id"], set_id=progress["seal"]["set_id"], spend=total)
    return Outcome(EX_OK, unit="extract", wrote=True,
                   summary=f"statement set {progress['seal']['set_id']} was accepted and the claim "
                           "released" + (f"; {describe_spend(total)}" if total.get("calls") else ""),
                   details={"spend": total})


def count_statements(set_dir: Path) -> int:
    """How many statements a sealed set holds: one line each in statements/*.jsonl."""
    total = 0
    for path in sorted(Path(set_dir).glob("statements/*.jsonl")):
        try:
            total += sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
        except OSError:
            continue
    return total


class _CutWatcher:
    """Says each article's cut as the gate judges it, while the run step runs.

    The runner writes ``root/attempts/<task>.json`` when a task is done; this polls for new
    ones every few seconds, and once more when the run ends, so every article is said once.
    """

    POLL = 3.0

    def __init__(self, workdir: Path, log, since: float):
        self.workdir, self.log, self.since = Path(workdir), log, since
        self.seen: set[str] = set()
        # the records already there (the free preview writes one a task) are not this run's
        # until the runner writes them again
        self.before = {path.name: path.stat().st_mtime_ns
                       for path in (self.workdir / "root" / "attempts").glob("*.json")}
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.titles: dict[str, str] = {}
        self.lock = threading.Lock()

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.done.set()
        self.thread.join(timeout=10)
        self._say()

    def _loop(self) -> None:
        while not self.done.wait(self.POLL):
            self._say()

    def _say(self) -> None:
        with self.lock:
            if not self.titles:
                claim = live_claim(self.workdir) or {}
                if claim.get("run_id"):
                    self.titles = package_titles(self.workdir, claim["run_id"])
            fresh = {path.name for path in (self.workdir / "root" / "attempts").glob("*.json")
                     if self.before.get(path.name) != path.stat().st_mtime_ns}
            for task, record in sorted(cut_results(self.workdir).items()):
                if task not in self.seen and f"{task}.json" in fresh:
                    self.seen.add(task)
                    self.log(f"    {describe_cut(record, self.titles)}")
