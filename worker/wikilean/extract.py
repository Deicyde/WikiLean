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
  and a cut it refused is retried on the next round. A claim whose run has started is
  never given up by the unit, with one bound: ``GIVE_UP_AFTER`` runs whose gate still
  refused some article (each one a first call and a retry; counted as ``unfinished``,
  apart from the run's other failures, which never give a paid claim up) release the
  claim as ``gave_up``, so a cut no model gets through cannot spend for ever; anything
  before the run is released after ``GIVE_UP_AFTER`` definite failures in a row.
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
import sys
import time
from pathlib import Path

from . import journal
from .config import Config, config_path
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


def steps(config: Config, workdir: str | None = None, seal: dict | None = None) -> list[Step]:
    """The exact commands, in order, one extract round runs in a claim's ``workdir``."""
    workdir = workdir or f"{top_dir(config) / 'claims'}/<UTC time>"
    seal = seal or {"set_id": "<run id>.<created>", "created": "<created>",
                    "producer_commit": "<the checkout's HEAD>"}
    package = _package(config, workdir)
    return [
        Step("claim-preview", "see which extraction package would be claimed (preview)",
             [*package, "--stage", "claim", "--mode", MODE]),
        Step("claim", "claim it and download its package",
             [*package, "--stage", "claim", "--mode", MODE, "--execute"]),
        Step("run-preview", "render its articles, stage every task and check every prompt "
                            "(free, calls no model)", [*package, "--stage", "run"]),
        Step("run", "the cut: one model call per article, gated", [*package, "--stage", "run",
                                                                    "--execute"]),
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


def open_package(site) -> dict | None:
    """The first free extraction package the site lists, or None (any error is None)."""
    try:
        listed = site.packages()
    except Exception:  # noqa: BLE001 — a listing that fails just means "not this round"
        return None
    for row in listed.get("packages") or []:
        if isinstance(row, dict) and row.get("mode") == MODE and row.get("available"):
            return row
    return None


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

    said: dict[str, str] = {}

    def run(step: Step) -> int:
        log(f"  {step.name}")
        journal.write("extract-step", step=step.key, argv=step.argv)
        if step.key not in CLAIM_KEYS:
            return subprocess.run(step.argv, env=environment, cwd=checkout).returncode
        # A claim step is short, and what it says is how the site's daily cap is told
        # from any other "try again later": kept, and passed on as it was printed.
        done = subprocess.run(step.argv, env=environment, cwd=checkout, capture_output=True,
                              text=True)
        out, err = (text if isinstance(text, str) else "" for text in (done.stdout, done.stderr))
        sys.stdout.write(out)
        sys.stderr.write(err)
        said[step.key] = f"{out}\n{err}"
        return done.returncode

    def report_spend(progress: dict | None) -> dict | None:
        if current is None:
            return None
        total = spend(current)
        if total["calls"]:
            log(f"  spent    : {describe_spend(total)}")
            journal.write("extract-spend", claim=(progress or {}).get("claim_id"), **total)
        return total

    def failed(step: Step, code: int, claim: dict | None, progress: dict | None = None):
        journal.write("round", ok=False, unit="extract", stage=step.key, exit=code,
                      claim=(claim or {}).get("claim_id"))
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
                               summary=f"{step.name}: the site said try again later")
            return Outcome(EX_FAILED, unit="extract", summary=f"{step.name} exited {code}")
        if code == RP_RETRY:
            ends = deadline(live_claim(current) or claim) if current else deadline(claim)
            left = None if ends is None else ends - time.time()
            if left is None or left > 0:
                wait = RETRY_WAIT if left is None else max(1.0, min(RETRY_WAIT, left))
                return Outcome(EX_WAIT, unit="extract", wait=wait,
                               summary=f"{step.name}: try again later (the site, the network or "
                                       f"intake); claim {claim['claim_id']} is still held")
            log(f"  claim {claim['claim_id']}'s lease or its seven days ran out while waiting")
        if progress is not None and code == RP_NOT_RUN and step.key == "run":
            # nothing was paid for in this directory, so the run is not started after all
            progress.pop("started", None)
            progress["done"] = [key for key in progress.get("done", []) if key != "run-preview"]
        paid = progress is not None and ("run" in progress.get("done", [])
                                         or progress.get("started") == "run")
        # A run the gate refused (it ran, and some article's cut did not pass) is counted
        # apart from the run's other failures: only those give a paid claim up.
        unfinished = code == RP_UNFINISHED and step.key == "run"
        counter = UNFINISHED_KEY if unfinished else step.key
        failures = progress.setdefault("failures", {}) if progress is not None else {}
        failures[counter] = count = failures.get(counter, 0) + 1
        if progress is not None:
            save_progress(top, progress)
        if unfinished and count < GIVE_UP_AFTER:
            return Outcome(EX_FAILED, unit="extract",
                           summary=f"the gate refused the cut of some article(s) ({count} of "
                                   f"{GIVE_UP_AFTER} runs); claim {claim['claim_id']} is still "
                                   "held, and the next round runs only those again")
        if paid and not unfinished:
            return Outcome(EX_FAILED, unit="extract",
                           summary=f"{step.name} exited {code} ({count} in a row); the cut of "
                                   f"claim {claim['claim_id']} is paid for, so the claim is still "
                                   "held and never given up by this unit: read the step's message, "
                                   f"and the next round starts again here ({current})")
        if count < GIVE_UP_AFTER:
            return Outcome(EX_FAILED, unit="extract",
                           summary=f"{step.name} exited {code} ({count} of {GIVE_UP_AFTER}); claim "
                                   f"{claim['claim_id']} is still held, and the next round starts "
                                   "again here")
        released = run(give_up_step(config, str(current), step, count, unfinished=unfinished))
        journal.write("round", ok=False, unit="extract", stage="give-up", exit=released,
                      claim=claim["claim_id"], failed=counter, failures=count)
        why = (f"the gate refused the cut of some article(s) in {count} runs" if unfinished
               else f"{step.name} failed {count} rounds in a row")
        return Outcome(EX_FAILED, unit="extract",
                       summary=f"{why}, so claim {claim['claim_id']} was "
                               + ("released as gave_up" if released == 0
                                  else f"to be released, and that failed too (exit {released})"))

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
            log(f"  found claim {claim['claim_id']} on {claim['run_id']} live in {current} with "
                "no progress recorded; carrying on with it")
            progress = adopted_progress(current, claim, commit)
            save_progress(top, progress)
    resumed = False
    if progress and claim and progress.get("claim_id") == claim["claim_id"] and progress.get("seal"):
        renew = renew_step(config, str(current), claim["run_id"])
        code = run(renew)
        if live_claim(current) is None:
            log(f"  claim {claim['claim_id']} has ended; claiming another package")
            progress, claim = None, None
        elif code != 0:
            return failed(renew, code, claim, progress)
        else:
            resumed = True
            claim = live_claim(current)
            if progress.get("failures", {}).pop("renew", None) is not None:
                save_progress(top, progress)
            log(f"  resuming claim {claim['claim_id']} on {claim['run_id']} after "
                f"{progress['done'][-1]}")
    if not resumed:
        problem = checkout_problem(checkout, log=log)
        if problem:
            journal.write("round", ok=False, unit="extract", stage="checkout", error=problem)
            return Outcome(EX_FAILED, unit="extract", summary=f"nothing was claimed: {problem}")
        reuse = bool(progress and current and current.is_dir()
                     and (claim or progress.get("claim_id") is None))
        failures = dict(progress.get("failures") or {}) if reuse else {}
        if not reuse:
            current = new_claim_dir(top)
        progress = {"schema": PROGRESS_SCHEMA, "workdir": str(current), "claim_id": None,
                    "done": [], "failures": failures}
        save_progress(top, progress)
        for step in steps(config, str(current))[:len(CLAIM_KEYS)]:
            code = run(step)
            if code != 0:
                return failed(step, code, live_claim(current), progress)
        claim = live_claim(current)
        if claim is None:
            journal.write("round", ok=True, unit="extract", result="no package free")
            return Outcome(EX_NOTHING, unit="extract", summary="no extraction package is free to claim")
        commit = head_commit(checkout)
        if commit is None:
            return Outcome(EX_FAILED, unit="extract",
                           summary=f"{checkout} has no commit to record as the set's producer")
        progress.update(claim_id=claim["claim_id"], run_id=claim["run_id"],
                        seal=seal_values(claim, commit), done=list(CLAIM_KEYS), failures={})
        save_progress(top, progress)

    for step in steps(config, str(current), progress["seal"]):
        if step.key in progress["done"]:
            continue
        if step.key == "run":
            if progress.get("started") == "run":
                log("  the cut was started by an earlier round: resuming it (articles the gate "
                    "passed are not paid for again)")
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
        progress.get("failures", {}).pop(step.key, None)
        if step.key == "run":
            progress.get("failures", {}).pop(UNFINISHED_KEY, None)
        save_progress(top, progress)
    total = progress.get("spend") or report_spend(progress) or {}
    journal.write("round", ok=True, unit="extract", sent=True, result="released",
                  claim=claim["claim_id"], set_id=progress["seal"]["set_id"], spend=total)
    return Outcome(EX_OK, unit="extract", wrote=True,
                   summary=f"statement set {progress['seal']['set_id']} was accepted and the claim "
                           "released" + (f"; {describe_spend(total)}" if total.get("calls") else ""),
                   details={"spend": total})
