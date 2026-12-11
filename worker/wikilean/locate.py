"""The locate unit: the whole contributor pipeline on one claimed package, then intake.

This unit is **off unless the contributor turns it on twice** — ``locate_enabled``
in the config file and ``--enable-locate`` on the command line — because one
round is a paid run of many model calls (docs/START-CONTRIBUTING.md section 3). Nothing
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
  (``PROGRESS_JSON``). **What is and is not paid for twice:** a step after the paid
  run never runs the paid run again. The paid run is recorded as *started* before it
  begins, and a round that finds it started runs it again in resume mode
  (``run_package.py --claims --stage run`` skips every task whose gate passed and whose
  promoted documents are still there), so a run cut short pays again only for the task
  it was in the middle of, and for any task whose gate refused it (that task is retried,
  as one uninterrupted run would retry it).
* run_package.py's exit codes decide what a failure counts for. 75 is "try again
  later" (the network, the write brake, a rate limit, claims closed, intake still
  deciding): it never counts, and the unit waits for as long as the claim's lease and
  its seven-day ``expires_at`` allow, renewing it each round. 4 is a run stage that
  stopped before any task ran, in a work directory where no run paid for one: it counts
  but paid for nothing, and ``index`` runs again next round to fetch the inputs it
  installs. Anything else is a definite failure; ``GIVE_UP_AFTER`` of those in a row
  release the claim as ``gave_up``, **except once the paid run is started or done**:
  that claim is never released by the unit. Its paid work waits, renewed each round
  and bounded only by the claim's ``expires_at``, and each round's message says which
  step to fix; the contributor can still release it by hand.
* One round at a time: a round holds ``<locate_workdir>/.lock`` (``flock``) from start
  to finish, and a second one stops at once without counting a failure. A filesystem
  that cannot lock at all is a definite failure that says so.

:func:`preconditions` names everything that has to be in place, and
``wikilean doctor`` prints it.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import time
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
# run_package.py --claims's exit codes (its EXIT_HELP): try again later, and a run
# stage that stopped before any task ran.
RP_RETRY, RP_NOT_RUN = 75, 4
# How long a round that was told to try again later waits before the next one, at most:
# each round renews the claim, which spends the agent's write budget.
RETRY_WAIT = 600.0
# The round's lock, in locate_workdir.
LOCK_NAME = ".lock"
# A claim directory's name: new_claim_dir's UTC time, and a number when two collide.
CLAIM_DIR_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z(?:-[0-9]+)?")
# How old origin/main may be when this round cannot fetch it.
STALE_AFTER_DAYS = 7
# run_package.py's sealed set and the receipts it links (run_package.SET_DIR,
# claims.SUBMISSIONS_DIR), read when a claim is adopted without its progress.
SET_DIR = "set"
SUBMISSIONS_DIR = "submissions"
# The interpreter --stage results needs, asked of the checkout's own rule.
INTERPRETER_CHECK = ("import sys; sys.path.insert(0, sys.argv[1]); import build_store; "
                     "print(build_store.interpreter_problem() or '')")

# Unset for every step unless the contributor opts in: see child_environment.
# ANTHROPIC_AUTH_TOKEN is the bearer form of the same key, and fails the same way.
ANTHROPIC_ENV_KEYS: tuple[str, ...] = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                                       "ANTHROPIC_BASE_URL")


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
    if config.locate_python:
        if not os.access(python_of(config), os.X_OK):
            missing.append(Missing("the pipeline's Python", f"{config.locate_python} is not there; "
                                                            "run `wikilean start` to set it up again"))
    elif not shutil.which("python3"):
        missing.append(Missing("python3", "the pipeline runs under CPython 3.12"))
    if not shutil.which("git"):
        missing.append(Missing("git", "the seal records the checkout's commit, and the gate "
                                      "code is checked against origin/main"))
    if load_token() is None:
        missing.append(Missing("an agent token", "run `wikilean login`; every claims API call needs it"))
    return missing


def python_of(config: Config) -> str:
    """The interpreter every step runs under: ``locate_python`` (the checkout's venv, which
    `wikilean start` makes), or the ``python3`` on PATH when that is empty."""
    return str(Path(config.locate_python).expanduser()) if config.locate_python else "python3"


def _paths(config: Config) -> tuple[str, Path]:
    return (str(Path(config.locate_checkout).expanduser()),
            Path(config.locate_workdir).expanduser())


def _package(config: Config, workdir: str) -> list[str]:
    checkout, _top = _paths(config)
    return [python_of(config), f"{checkout}/{RUN_PACKAGE}", "--claims", "--workdir", workdir,
            "--base-url", config.base_url]


def renew_step(config: Config, workdir: str, run_id: str) -> Step:
    """Run first on a resumed claim: the service's word on it, and its package checked again.

    It names the package, so it can only carry on with the claim the directory holds.
    """
    return Step("renew", "renew the claim and check its package again",
                [*_package(config, workdir), "--stage", "claim", "--execute",
                 "--package", run_id])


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


def child_environment(token: str | None, *, keep_anthropic_env: bool = False,
                      python: str = "") -> dict[str, str]:
    """The environment one step runs in: the token, and never an Anthropic key.

    Every step is ``run_package.py --claims``, which reads the token from
    ``WIKILEAN_AGENT_TOKEN`` and removes it from its own environment first thing.

    **The Max-auth gotcha** (CLAUDE.md, "Security / credentials"): with
    ``ANTHROPIC_API_KEY`` set, a subscription `claude` call fails silently —
    "error result: success", 0 tokens. scripts/pipeline/contribute/bridge.sh
    unsets it before running exactly this pipeline, and model.py keeps it off
    its own child's allowlist, so this CLI unsets it too (and
    ``ANTHROPIC_AUTH_TOKEN``, its bearer form, and ``ANTHROPIC_BASE_URL`` with it:
    a base URL pointed at some other endpoint is the same failure wearing a
    different name). A contributor who really is
    paying by API key sets ``"locate_keep_anthropic_env": true`` and gets the
    variables passed through untouched.

    ``python``, when it is a venv's interpreter (``locate_python``), puts that venv first
    on PATH as activating it would, so nothing the pipeline starts by name finds another.
    """
    environment = dict(os.environ)
    venv = Path(python).parent.parent if python and Path(python).is_absolute() else None
    if venv is not None and (venv / "pyvenv.cfg").is_file():
        environment["VIRTUAL_ENV"] = str(venv)
        environment["PATH"] = os.pathsep.join([str(Path(python).parent), environment.get("PATH", "")])
        environment.pop("PYTHONHOME", None)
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
    current = ours(top, Path(record["workdir"]))
    return (record, current) if current else (None, None)


def ours(top: Path, directory: Path) -> Path | None:
    """``directory`` resolved, when it is one of this unit's claim directories; else None.

    Resolved on both sides, so neither ``claims/..`` nor a symlink under ``claims/`` that
    leads elsewhere passes, and named as :func:`new_claim_dir` names them.
    """
    try:
        resolved = directory.resolve()
        claims = (top / CLAIMS_DIR).resolve()
    except (OSError, RuntimeError):
        return None
    if resolved.parent != claims or not CLAIM_DIR_RE.fullmatch(resolved.name):
        return None
    return resolved


def orphaned_claim(top: Path) -> tuple[Path, dict] | None:
    """A live claim in one of this unit's claim directories, the newest; or None.

    A progress file that was lost, corrupted or tidied away leaves its claim live on the
    service and holding one of its owner's two slots, perhaps with a paid run in it, so
    the unit carries on with that claim instead of taking another.
    """
    found = []
    for path in sorted((top / CLAIMS_DIR).glob(f"*/{CLAIM_JSON}")):
        directory = ours(top, path.parent)
        record = live_claim(directory) if directory else None
        if record:
            found.append((directory, record))
    return found[-1] if found else None


def deadline(claim: dict) -> float | None:
    """When the claim can be held no longer, in seconds: its lease or its seven-day end."""
    moments = [claim.get(key) for key in ("lease_until", "expires_at")]
    moments = [value / 1000 for value in moments if isinstance(value, (int, float))]
    return min(moments) if moments else None


def take_lock(top: Path):
    """The round's exclusive lock on ``locate_workdir``, or None when another round holds it.

    Only ``BlockingIOError`` (EWOULDBLOCK/EAGAIN) means held. Any other ``OSError`` (a
    filesystem that cannot lock, such as some SMB and NFS mounts) is raised: waiting
    would never help.
    """
    import fcntl

    top.mkdir(parents=True, exist_ok=True)
    handle = open(top / LOCK_NAME, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    except OSError:
        handle.close()
        raise
    return handle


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


def adopted_progress(directory: Path, claim: dict, producer_commit: str) -> dict:
    """The progress of a live claim found with none recorded (:func:`orphaned_claim`).

    What the directory already holds decides it, so nothing is sealed or sent twice:
    a sealed set (``set/SEAL.json``) gives the seal's values and marks every step up to
    the seal done, and a receipt kept for this claim (``submissions/<claim>/``) that
    intake did not turn away marks the results done too. Without a set, the seal's
    creation time is the claim's ``claimed_at``, so the values do not depend on when
    the progress was lost.
    """
    keys = [step.key for step in steps(Config())]
    done = list(CLAIM_KEYS)
    sealed = _read(directory / SET_DIR / "SEAL.json")
    commit_ok = re.compile(r"[0-9a-f]{40}")
    if sealed and isinstance(sealed.get("set_id"), str) and isinstance(sealed.get("created"), str) \
            and isinstance(sealed.get("skill_commit"), str) and commit_ok.fullmatch(sealed["skill_commit"]):
        seal = {"set_id": sealed["set_id"], "created": sealed["created"],
                "producer_commit": sealed["skill_commit"]}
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


def interpreter_problem(checkout: str, python: str = "python3") -> str | None:
    """Why ``python`` cannot send a sealed set (--stage results refuses it), or None."""
    try:
        # -B: importing the checkout's build_store must not leave a __pycache__ in it
        done = subprocess.run([python, "-I", "-B", "-c", INTERPRETER_CHECK,
                               str(Path(checkout) / "scripts" / "articles")],
                              capture_output=True, text=True, env=child_environment(None, python=python))
    except OSError as exc:
        return f"{python} could not be run: {exc.strerror or exc}"
    if done.returncode != 0:
        return f"{python} could not run the checkout's interpreter check: {done.stderr.strip()[-300:]}"
    return done.stdout.strip() or None


def plain_interpreter_problem(problem: str, python: str) -> str:
    """:func:`interpreter_problem`'s reason in the words a person reads. The precise one,
    which names the checkout's own rule, is for `doctor --json`, `--verbose` and the journal."""
    found = re.search(r"\(this is (\w+) ([0-9][0-9.]*)\)", problem)
    if found:
        name = "" if found.group(1) == "cpython" else f"{found.group(1)} "
        return (f"its Python is {name}{found.group(2)}, and the pipeline needs Python 3.12 "
                "(3.12.13 or a later 3.12)")
    if "could not be run" in problem:
        return f"its Python ({python}) could not be run"
    return f"its Python ({python}) cannot run the pipeline"


def _git(checkout: str, *argv: str, timeout: float = 60) -> subprocess.CompletedProcess:
    environment = child_environment(None)
    environment["GIT_TERMINAL_PROMPT"] = "0"   # a fetch never waits for a password
    # nor for an SSH passphrase or host-key prompt (GIT_TERMINAL_PROMPT is HTTPS only)
    environment["GIT_SSH_COMMAND"] = (environment.get("GIT_SSH_COMMAND") or "ssh") \
        + " -o BatchMode=yes"
    try:
        return subprocess.run(["git", "-C", checkout, *argv], capture_output=True, text=True,
                              env=environment, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["git", *argv], 124, "", "timed out")


def head_commit(checkout: str) -> str | None:
    done = _git(checkout, "rev-parse", "HEAD")
    commit = (done.stdout or "").strip()
    if done.returncode == 0 and len(commit) == 40 and all(c in "0123456789abcdef" for c in commit):
        return commit
    return None


def origin_main_age(checkout: str, now: float) -> float | None:
    """How many days ago ``origin/main`` last moved here, or None when git cannot say.

    Its own reflog's newest entry, or failing that its tip's committer date. Not
    ``FETCH_HEAD``, which any fetch of any remote or branch rewrites.
    """
    moved = _git(checkout, "reflog", "-1", "--date=unix", "--format=%gd", "refs/remotes/origin/main")
    found = re.search(r"@\{([0-9]+)\}", moved.stdout or "") if moved.returncode == 0 else None
    if found is None:
        tip = _git(checkout, "log", "-1", "--format=%ct", "refs/remotes/origin/main")
        found = re.fullmatch(r"\s*([0-9]+)\s*", tip.stdout or "") if tip.returncode == 0 else None
    return None if found is None else (now - int(found.group(1))) / 86400


def checkout_problem(checkout: str, *, log=print, now: float | None = None) -> str | None:
    """Why this checkout should not claim a package now, or None.

    The package's gate code is held to a commit on the checkout's ``origin/main``, and
    the seal records the checkout's HEAD as the set's producer, so a checkout whose
    ``origin/main`` is weeks old claims a package and then fails its gate check round
    after round. ``git fetch origin main`` moves only ``refs/remotes/origin/main`` and
    ``FETCH_HEAD``, never a branch or the working tree, so the round fetches first; when
    the fetch fails it says so and goes on with ``origin/main`` as it is, if that moved
    recently (:func:`origin_main_age`).
    """
    fetched = _git(checkout, "fetch", "--quiet", "origin", "main", timeout=120)
    if fetched.returncode != 0:
        log(f"  warning: git fetch origin main failed ({(fetched.stderr or '').strip()[-200:]}); "
            "going on with the last fetch")
        age = origin_main_age(checkout, time.time() if now is None else now)
        if age is None or age > STALE_AFTER_DAYS:
            return (f"origin/main in {checkout} was last updated "
                    + (f"{age:.0f} days ago" if age is not None else "never, as far as git says")
                    + ", and this round could not fetch it: run `git -C "
                    f"{checkout} fetch origin` and try again")
    commit = head_commit(checkout)
    if commit is None:
        return f"{checkout} has no commit to record as the set's producer"
    contained = _git(checkout, "merge-base", "--is-ancestor", commit, "origin/main")
    if contained.returncode != 0:
        return (f"the checkout's HEAD {commit[:12]} is not on its origin/main, and the seal "
                "records HEAD as the code that produced the set: check out main and pull "
                f"(git -C {checkout} pull --ff-only origin main)")
    return None


def run_locate(config: Config, options, *, log=print):
    """Drive the unit, or explain exactly why it will not run."""
    from .work import EX_FAILED, EX_NOTHING, EX_OK, EX_WAIT, Outcome

    if not (config.locate_enabled and options.enable_locate):
        return Outcome(EX_NOTHING, unit="locate", details={"setup": True},
                       summary="locate is off: it needs --enable-locate and \"locate_enabled\": true "
                               "(docs/START-CONTRIBUTING.md section 3)")
    gaps = preconditions(config)
    if gaps:
        for gap in gaps:
            log(f"  missing {gap.what}: {gap.detail}")
        journal.write("round", ok=False, unit="locate", stage="preconditions",
                      missing=[gap.what for gap in gaps])
        return Outcome(EX_FAILED, unit="locate", summary=f"{len(gaps)} prerequisite(s) missing",
                       details={"setup": True})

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

    try:
        lock = take_lock(top)
    except OSError as exc:
        journal.write("round", ok=False, unit="locate", stage="lock", error=str(exc))
        return Outcome(EX_FAILED, unit="locate",
                       summary=f"cannot lock {top / LOCK_NAME}: the filesystem it is on does not "
                               f"support file locks ({exc.strerror or exc}); some network mounts "
                               "(SMB, NFS) do not. Set \"locate_workdir\" to a directory on a "
                               "local disk")
    if lock is None:
        journal.write("round", ok=True, unit="locate", result="another round is running")
        return Outcome(EX_WAIT, unit="locate", wait=RETRY_WAIT,
                       summary=f"another locate round is running in {top}; this one did nothing")
    try:
        return _run_locate(config, checkout, top, log=log)
    finally:
        lock.close()


def _run_locate(config: Config, checkout: str, top: Path, *, log=print):
    from .work import EX_FAILED, EX_NOTHING, EX_OK, EX_WAIT, Outcome

    stored = load_token()
    token = stored.token if stored else None
    environment = child_environment(token, keep_anthropic_env=config.locate_keep_anthropic_env,
                                    python=python_of(config))
    current: Path | None = None

    def run(step: Step) -> int:
        log(f"  {step.name}")
        journal.write("locate-step", step=step.key, argv=step.argv)
        return subprocess.run(step.argv, env=environment, cwd=checkout).returncode

    def failed(step: Step, code: int, claim: dict | None, progress: dict | None = None):
        journal.write("round", ok=False, unit="locate", stage=step.key, exit=code,
                      claim=(claim or {}).get("claim_id"))
        if not claim:
            if code == RP_RETRY:
                return Outcome(EX_WAIT, unit="locate", wait=RETRY_WAIT,
                               summary=f"{step.name}: the site said try again later")
            return Outcome(EX_FAILED, unit="locate", summary=f"{step.name} exited {code}")
        if code == RP_RETRY:
            # a wait, not a failure: for as long as the claim can be held
            ends = deadline(live_claim(current) or claim) if current else deadline(claim)
            left = None if ends is None else ends - time.time()
            if left is None or left > 0:
                wait = RETRY_WAIT if left is None else max(1.0, min(RETRY_WAIT, left))
                return Outcome(EX_WAIT, unit="locate", wait=wait,
                               summary=f"{step.name}: try again later (the site, the network or "
                                       f"intake); claim {claim['claim_id']} is still held, and "
                                       "nothing counts towards giving it up")
            log(f"  claim {claim['claim_id']}'s lease or its seven days ran out while waiting")
        if progress is not None and code == RP_NOT_RUN:
            # nothing was paid for in this work directory (run_package.py says 2 when an
            # earlier run paid), so the run is not started after all; and the inputs it
            # stopped for are what index installs, so index runs again next round, and
            # the free preview after it checks them again before the paid run
            if step.key == "run":
                progress.pop("started", None)
            progress["done"] = [key for key in progress.get("done", [])
                                if key not in ("index", "run-preview")]
        # a started paid run is held like a finished one: its money is in the directory
        paid = progress is not None and ("run" in progress.get("done", [])
                                         or progress.get("started") == "run")
        failures = progress.setdefault("failures", {}) if progress is not None else {}
        failures[step.key] = count = failures.get(step.key, 0) + 1
        if progress is not None:
            save_progress(top, progress)
        free = " (nothing was paid for)" if code == RP_NOT_RUN else ""
        if paid:
            return Outcome(EX_FAILED, unit="locate",
                           summary=f"{step.name} exited {code}{free} ({count} in a row); the paid "
                                   f"run of claim {claim['claim_id']} is "
                                   + ("done" if "run" in progress.get("done", []) else "started")
                                   + ", so the claim is still held and is never given up by "
                                   "this unit (it can be held until its seven days end): "
                                   f"read the step's message, fix it, and the next round "
                                   f"starts again here ({current})")
        if count < GIVE_UP_AFTER:
            return Outcome(EX_FAILED, unit="locate",
                           summary=f"{step.name} exited {code}{free} ({count} of {GIVE_UP_AFTER}); "
                                   f"claim {claim['claim_id']} is still held, and the next round "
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

    problem = interpreter_problem(checkout, python_of(config))
    if problem:
        journal.write("round", ok=False, unit="locate", stage="interpreter", error=problem)
        return Outcome(EX_FAILED, unit="locate", details={"setup": True, "detail": problem},
                       summary="nothing was claimed: the pipeline cannot run here, because "
                               + plain_interpreter_problem(problem, python_of(config))
                               + " (`wikilean start` sets up a Python that can)")

    progress, current = progress_of(top)
    claim = live_claim(current) if current else None
    if not (progress and claim and progress.get("claim_id") == claim["claim_id"]
            and progress.get("seal")):
        # no progress for a claim this unit holds: one left live by a lost or corrupt
        # progress file is carried on with before another is taken (and its paid run
        # resumed, not paid for again)
        orphan = orphaned_claim(top)
        if orphan and not (progress and current == orphan[0] and progress.get("seal")):
            current, claim = orphan
            commit = head_commit(checkout)
            if commit is None:
                journal.write("round", ok=False, unit="locate", stage="producer-commit")
                return Outcome(EX_FAILED, unit="locate",
                               summary=f"{checkout} has no commit to record as the set's producer")
            log(f"  found claim {claim['claim_id']} on {claim['run_id']} live in {current} "
                "with no progress recorded; carrying on with it")
            progress = adopted_progress(current, claim, commit)
            save_progress(top, progress)
    resumed = False
    if progress and claim and progress.get("claim_id") == claim["claim_id"] and progress.get("seal"):
        # a step that only reads local files never hears that the claim has ended, so
        # the service is asked first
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
            # only a run of definite failures in a row gives a claim up
            if progress.get("failures", {}).pop("renew", None) is not None:
                save_progress(top, progress)
            log(f"  resuming claim {claim['claim_id']} on {claim['run_id']} after "
                f"{progress['done'][-1]}")
    if not resumed:
        problem = checkout_problem(checkout, log=log)
        if problem:
            journal.write("round", ok=False, unit="locate", stage="checkout", error=problem)
            return Outcome(EX_FAILED, unit="locate", summary=f"nothing was claimed: {problem}")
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
        if step.key == "run":
            # started before it is paid for, so no later round takes it for a run that
            # never began; a started run is resumed, and finished tasks are not paid again
            if progress.get("started") == "run":
                log("  the paid run was started by an earlier round: resuming it (finished "
                    "tasks are skipped)")
            progress["started"] = "run"
            save_progress(top, progress)
        code = run(step)
        if code != 0:
            return failed(step, code, claim, progress)
        progress["done"].append(step.key)
        progress.pop("started", None)
        progress.get("failures", {}).pop(step.key, None)
        save_progress(top, progress)
    journal.write("round", ok=True, unit="locate", sent=True, result="released",
                  claim=claim["claim_id"], set_id=progress["seal"]["set_id"])
    return Outcome(EX_OK, unit="locate", wrote=True,
                   summary=f"set {progress['seal']['set_id']} was accepted and the claim released")
