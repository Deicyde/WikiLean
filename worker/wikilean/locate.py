"""The locate unit: the whole contributor pipeline on one claimed package, then intake.

This unit is **off unless the contributor turns it on twice** — ``locate_enabled``
in the config file and ``--enable-locate`` on the command line — because
docs/START-CONTRIBUTING.md path 3 says to open an issue before running it. Nothing
here is a reimplementation: the unit drives the script the repository already ships,

    scripts/pipeline/contribute/run_package.py --claims
        claim → index → run → seal → results → release

from a WikiLean checkout the contributor names, against WikiLean's claims API
(docs/AGENT-CONTRIBUTIONS.md, "Claiming a work package"), with no work repository.
Three consequences are worth stating plainly:

* The paid model stages belong to ``--stage run --execute``, and no watchdog runs
  on a contributor's machine (START-CONTRIBUTING, "What it costs you"). Turning
  both switches on is the consent for that.
* Every step talks to the claims API, so every step is given ``WIKILEAN_AGENT_TOKEN``
  in its environment, never on its command line. ``run_package.py --claims`` takes
  it out of its own environment before it starts anything, so the pipeline's model
  calls never inherit it; the model child of the other units (model.py) never sees
  it either.
* Each claim gets a directory of its own under ``<locate_workdir>/claims/``: a work
  directory that ran one package refuses the next. A step that fails leaves the claim
  held, and the next round renews the claim and starts again at that step
  (``PROGRESS_JSON``), so a failure after the paid run never pays for it twice. A step
  that keeps failing gives the claim up (``GIVE_UP_AFTER``).

:func:`preconditions` names everything that has to be in place, and
``wikilean doctor`` prints it.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import journal
from .config import Config
from .secrets import ENV_TOKEN, load_token

RUN_PACKAGE = "scripts/pipeline/contribute/run_package.py"
# The claims client run_package.py --claims drives; a checkout without it predates claims mode.
CLAIMS = "scripts/pipeline/contribute/claims.py"
# run_package.py's record of the claim a work directory holds (claims.py CLAIM_JSON, CLAIM_SCHEMA).
CLAIM_JSON = "claim.json"
CLAIM_SCHEMA = "wikilean.contribute.claim/2"
# This unit's own record, in locate_workdir: the current claim's directory, which of its
# steps are done, and the seal's values.
PROGRESS_JSON = "wikilean-locate.json"
PROGRESS_SCHEMA = "wikilean.worker.locate/1"
CLAIMS_DIR = "claims"
# How long `--stage results` waits for intake to decide before it links the receipt.
INTAKE_WAIT = "60"
# Rounds in a row one step of a claim may fail before the claim is released as gave_up,
# so a step that cannot succeed does not hold one of its owner's two live claims until
# its lease runs out. The release waits on the intake's decision, which takes longer.
GIVE_UP_AFTER = 3
RELEASE_GIVE_UP_AFTER = 12
# The interpreter --stage results needs, asked of the checkout's own rule.
INTERPRETER_CHECK = ("import sys; sys.path.insert(0, sys.argv[1]); import build_store; "
                     "print(build_store.interpreter_problem() or '')")

# Unset for every step unless the contributor opts in: see child_environment.
ANTHROPIC_ENV_KEYS: tuple[str, ...] = ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL")


@dataclass(frozen=True)
class Missing:
    what: str
    detail: str


@dataclass(frozen=True)
class Step:
    key: str
    name: str
    argv: list[str]


def preconditions(config: Config) -> list[Missing]:
    """Everything that must be true before the unit can run, and is not."""
    missing: list[Missing] = []
    if not config.locate_enabled:
        missing.append(Missing("the config flag", 'set "locate_enabled": true in config.json'))
    checkout = Path(config.locate_checkout).expanduser() if config.locate_checkout else None
    if not checkout or not checkout.is_dir():
        missing.append(Missing("a WikiLean checkout", 'set "locate_checkout" to a clone of Deicyde/WikiLean'))
    else:
        for script in (RUN_PACKAGE, CLAIMS):
            if not (checkout / script).is_file():
                missing.append(Missing(f"{script}", f"not in {checkout}; pull a newer main"))
    if not config.locate_workdir:
        missing.append(Missing("a work directory", 'set "locate_workdir" to a scratch directory'))
    if not shutil.which("python3"):
        missing.append(Missing("python3", "the pipeline runs under CPython 3.12"))
    if not shutil.which("git"):
        missing.append(Missing("git", "the seal records the checkout's commit, and the gate "
                                      "code is checked against origin/main"))
    if load_token() is None:
        missing.append(Missing("an agent token", "run `wikilean login`; every claims API call needs it"))
    return missing


def _paths(config: Config) -> tuple[str, Path]:
    return (str(Path(config.locate_checkout).expanduser()),
            Path(config.locate_workdir).expanduser())


def _package(config: Config, workdir: str) -> list[str]:
    checkout, _top = _paths(config)
    return ["python3", f"{checkout}/{RUN_PACKAGE}", "--claims", "--workdir", workdir,
            "--base-url", config.base_url]


def renew_step(config: Config, workdir: str) -> Step:
    """Run first on a resumed claim: the service's word on it, and its package checked again."""
    return Step("renew", "renew the claim and check its package again",
                [*_package(config, workdir), "--stage", "claim", "--execute"])


def give_up_step(config: Config, workdir: str, failed: Step, count: int) -> Step:
    return Step("give-up", f"release the claim: {failed.name} failed {count} rounds in a row",
                [*_package(config, workdir), "--stage", "release", "--reason", "gave_up",
                 "--note", f"wikilean CLI: {failed.key} failed {count} rounds in a row",
                 "--execute"])


def steps(config: Config, workdir: str | None = None, seal: dict | None = None) -> list[Step]:
    """The exact commands, in order, that one locate unit runs in a claim's ``workdir``.

    ``seal`` holds the values the unit gives ``--stage seal`` once a package is claimed
    (:func:`seal_values`); without them the commands carry placeholders, which is what
    ``--dry-run`` prints. Kept pure, so a test can read the sequence without a checkout.
    """
    _checkout, top = _paths(config)
    workdir = workdir or f"{top / CLAIMS_DIR}/<UTC time>"
    seal = seal or {"set_id": "<run id>.<created>", "created": "<created>",
                    "producer_commit": "<the checkout's HEAD>"}
    package = _package(config, workdir)
    return [
        Step("claim-preview", "see which package would be claimed (preview)",
             [*package, "--stage", "claim"]),
        Step("claim", "claim it and download its package", [*package, "--stage", "claim", "--execute"]),
        Step("index", "download its declaration index and search corpus",
             [*package, "--stage", "index", "--execute"]),
        Step("run-preview", "stage and check every prompt (free, calls no model)",
             [*package, "--stage", "run"]),
        Step("run", "the paid model run", [*package, "--stage", "run", "--execute"]),
        Step("seal", "seal the result locally and check it offline",
             [*package, "--stage", "seal", "--set-id", seal["set_id"], "--created", seal["created"],
              "--producer-commit", seal["producer_commit"]]),
        Step("results-preview", "submit the sealed set (preview)", [*package, "--stage", "results"]),
        Step("results", "submit the sealed set and link it to the claim",
             [*package, "--stage", "results", "--execute", "--wait", INTAKE_WAIT]),
        Step("release", "release the claim as done, once intake accepts the set",
             [*package, "--stage", "release", "--reason", "done", "--execute"]),
    ]


CLAIM_KEYS = ("claim-preview", "claim")


def child_environment(token: str | None, *, keep_anthropic_env: bool = False) -> dict[str, str]:
    """The environment one step runs in: the token, and never an Anthropic key.

    Every step is ``run_package.py --claims``, which reads the token from
    ``WIKILEAN_AGENT_TOKEN`` and removes it from its own environment first thing.

    **The Max-auth gotcha** (CLAUDE.md, "Security / credentials"): with
    ``ANTHROPIC_API_KEY`` set, a subscription `claude` call fails silently —
    "error result: success", 0 tokens. scripts/pipeline/contribute/bridge.sh
    unsets it before running exactly this pipeline, and model.py keeps it off
    its own child's allowlist, so this CLI unsets it too (and
    ``ANTHROPIC_BASE_URL`` with it: a base URL pointed at some other endpoint
    is the same failure wearing a different name). A contributor who really is
    paying by API key sets ``"locate_keep_anthropic_env": true`` and gets the
    variables passed through untouched.
    """
    environment = dict(os.environ)
    environment.pop(ENV_TOKEN, None)
    if not keep_anthropic_env:
        for name in ANTHROPIC_ENV_KEYS:
            environment.pop(name, None)
    if token:
        environment[ENV_TOKEN] = token
    return environment


def _read(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def live_claim(workdir: Path) -> dict | None:
    """The live claim run_package.py records in ``workdir``, or None."""
    record = _read(workdir / CLAIM_JSON)
    if record and record.get("schema") == CLAIM_SCHEMA and record.get("state") == "live" \
            and isinstance(record.get("claim_id"), str) and isinstance(record.get("run_id"), str):
        return record
    return None


def progress_of(top: Path) -> tuple[dict | None, Path | None]:
    """This unit's progress record and the claim directory it names, when both are sound."""
    record = _read(top / PROGRESS_JSON)
    if not (record and record.get("schema") == PROGRESS_SCHEMA
            and isinstance(record.get("done"), list) and isinstance(record.get("workdir"), str)):
        return None, None
    current = Path(record["workdir"])
    # its own file, but a claim directory is always one of ours
    if current.parent != top / CLAIMS_DIR:
        return None, None
    return record, current


def new_claim_dir(top: Path) -> Path:
    base = top / CLAIMS_DIR / _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate, number = base, 1
    while candidate.exists():
        number += 1
        candidate = base.with_name(f"{base.name}-{number}")
    candidate.mkdir(parents=True)
    return candidate


def save_progress(top: Path, record: dict) -> None:
    top.mkdir(parents=True, exist_ok=True)
    path = top / PROGRESS_JSON
    scratch = path.with_name(f".{PROGRESS_JSON}.part")
    scratch.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(scratch, path)


def seal_values(claim: dict, producer_commit: str, moment: _dt.datetime | None = None) -> dict:
    """``--stage seal``'s values for a claimed package: chosen once, kept in the progress."""
    moment = (moment or _dt.datetime.now(_dt.timezone.utc)).astimezone(_dt.timezone.utc)
    return {"set_id": f"{claim['run_id']}.{moment.strftime('%Y%m%dT%H%M%SZ')}",
            "created": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "producer_commit": producer_commit}


def interpreter_problem(checkout: str) -> str | None:
    """Why `python3` cannot send a sealed set (--stage results refuses it), or None."""
    done = subprocess.run(["python3", "-I", "-c", INTERPRETER_CHECK,
                           str(Path(checkout) / "scripts" / "articles")],
                          capture_output=True, text=True)
    if done.returncode != 0:
        return f"python3 could not run the checkout's interpreter check: {done.stderr.strip()[-300:]}"
    return done.stdout.strip() or None


def head_commit(checkout: str) -> str | None:
    done = subprocess.run(["git", "-C", checkout, "rev-parse", "HEAD"],
                          capture_output=True, text=True)
    commit = done.stdout.strip()
    if done.returncode == 0 and len(commit) == 40 and all(c in "0123456789abcdef" for c in commit):
        return commit
    return None


def run_locate(config: Config, options, *, log=print):
    """Drive the unit, or explain exactly why it will not run."""
    from .work import EX_FAILED, EX_NOTHING, EX_OK, Outcome

    if not (config.locate_enabled and options.enable_locate):
        return Outcome(EX_NOTHING, unit="locate",
                       summary="locate is off: it needs --enable-locate and \"locate_enabled\": true, "
                               "and docs/START-CONTRIBUTING.md asks you to open an issue first")
    gaps = preconditions(config)
    if gaps:
        for gap in gaps:
            log(f"  missing {gap.what}: {gap.detail}")
        journal.write("round", ok=False, unit="locate", stage="preconditions",
                      missing=[gap.what for gap in gaps])
        return Outcome(EX_FAILED, unit="locate", summary=f"{len(gaps)} prerequisite(s) missing")

    checkout, top = _paths(config)
    if options.dry_run:
        plan = steps(config)
        log("\n--- would run --------------------------------------------------")
        for step in plan:
            log(f"# {step.name}\n" + " ".join(step.argv))
        log("--- and nothing else -------------------------------------------\n")
        journal.write("round", ok=True, unit="locate", dry_run=True, sent=False,
                      steps=[step.key for step in plan])
        return Outcome(EX_OK, unit="locate", summary=f"dry run: {len(plan)} steps")

    stored = load_token()
    token = stored.token if stored else None
    environment = child_environment(token, keep_anthropic_env=config.locate_keep_anthropic_env)

    def run(step: Step) -> int:
        log(f"  {step.name}")
        journal.write("locate-step", step=step.key, argv=step.argv)
        return subprocess.run(step.argv, env=environment, cwd=checkout).returncode

    def failed(step: Step, code: int, claim: dict | None, progress: dict | None = None):
        journal.write("round", ok=False, unit="locate", stage=step.key, exit=code,
                      claim=(claim or {}).get("claim_id"))
        if not claim:
            return Outcome(EX_FAILED, unit="locate", summary=f"{step.name} exited {code}")
        failures = progress.setdefault("failures", {}) if progress is not None else {}
        failures[step.key] = count = failures.get(step.key, 0) + 1
        if progress is not None:
            save_progress(top, progress)
        limit = RELEASE_GIVE_UP_AFTER if step.key == "release" else GIVE_UP_AFTER
        if count < limit:
            return Outcome(EX_FAILED, unit="locate",
                           summary=f"{step.name} exited {code} ({count} of {limit}); claim "
                                   f"{claim['claim_id']} is still held, and the next round "
                                   "starts again here")
        give_up = give_up_step(config, str(current), step, count)
        released = run(give_up)
        journal.write("round", ok=False, unit="locate", stage="give-up", exit=released,
                      claim=claim["claim_id"], failed=step.key, failures=count)
        if released == 0:
            return Outcome(EX_FAILED, unit="locate",
                           summary=f"{step.name} failed {count} rounds in a row, so claim "
                                   f"{claim['claim_id']} was released as gave_up; the next "
                                   "round claims another package")
        return Outcome(EX_FAILED, unit="locate",
                       summary=f"{step.name} failed {count} rounds in a row, and releasing claim "
                               f"{claim['claim_id']} failed too (exit {released})")

    problem = interpreter_problem(checkout)
    if problem:
        journal.write("round", ok=False, unit="locate", stage="interpreter", error=problem)
        return Outcome(EX_FAILED, unit="locate",
                       summary=f"python3 cannot send a sealed set, so nothing was claimed: {problem}")

    progress, current = progress_of(top)
    claim = live_claim(current) if current else None
    resumed = False
    if progress and claim and progress.get("claim_id") == claim["claim_id"] and progress.get("seal"):
        # a step that only reads local files never hears that the claim has ended, so
        # the service is asked first
        renew = renew_step(config, str(current))
        code = run(renew)
        if live_claim(current) is None:
            log(f"  claim {claim['claim_id']} has ended; claiming another package")
            progress, claim = None, None
        elif code != 0:
            return failed(renew, code, claim, progress)
        else:
            resumed = True
            log(f"  resuming claim {claim['claim_id']} on {claim['run_id']} after "
                f"{progress['done'][-1]}")
    if not resumed:
        # A directory whose claim is live, or that has not got one yet (an answer to the
        # claim may have been lost, and run_package.py retries it with the same key), is
        # carried on with; one whose claim has ended gives way to a new directory.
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
            journal.write("round", ok=True, unit="locate", result="no package free")
            return Outcome(EX_NOTHING, unit="locate", summary="no package is free to claim")
        commit = head_commit(checkout)
        if commit is None:
            journal.write("round", ok=False, unit="locate", stage="producer-commit")
            return Outcome(EX_FAILED, unit="locate",
                           summary=f"{checkout} has no commit to record as the set's producer")
        progress.update(claim_id=claim["claim_id"], run_id=claim["run_id"],
                        seal=seal_values(claim, commit), done=list(CLAIM_KEYS), failures={})
        save_progress(top, progress)

    for step in steps(config, str(current), progress["seal"]):
        if step.key in progress["done"]:
            continue
        code = run(step)
        if code != 0:
            return failed(step, code, claim, progress)
        progress["done"].append(step.key)
        save_progress(top, progress)
    journal.write("round", ok=True, unit="locate", sent=True, result="released",
                  claim=claim["claim_id"], set_id=progress["seal"]["set_id"])
    return Outcome(EX_OK, unit="locate", wrote=True,
                   summary=f"set {progress['seal']['set_id']} was accepted and the claim released")
