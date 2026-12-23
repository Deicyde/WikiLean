#!/usr/bin/env python3
"""The contributor's side of contribute mode: claim a package, run it, seal it, send it.

docs/PIPELINE.md section 3 (stage 11). One command on a machine this coordinator cannot
reach over ssh::

    python3 scripts/pipeline/contribute/run_package.py --repo <clone> --workdir <dir> \\
        [--package loc-7] [--machine-id <id>] [--stage claim|run|seal|results] \\
        [--execute]
    python3 scripts/pipeline/contribute/run_package.py --claims --workdir <dir> \\
        [--stage claim|index|run|seal|results|release] [--execute]

**Claims mode** (``--claims``, in place of ``--repo``) is the same run for a machine with
a WikiLean agent token and no work repo (:mod:`claims`): ``claim`` takes a package from
the claims API and unpacks it to ``<workdir>/packages/<run id>/``, its gate code held to
the public commit it names; ``index`` downloads the index bundle it names and links the
index and search corpus into the root; ``run`` renews the lease first and every half
hour after a task; ``seal`` takes the package's campaign; ``results`` submits the sealed set through
intake and links the receipt to the claim; ``release --reason`` ends the claim. The
token is read from ``$WIKILEAN_AGENT_TOKEN`` once and taken out of the environment.

**A DRY RUN IS THE DEFAULT, and it is the documented way to start.** Without
``--execute``, nothing is pushed and no model is called. Run previews write local
staging files; results previews write and verify a local bundle. The seal stage always
writes its local sealed set and sends nothing, with or without ``--execute``.
``--execute`` is the only thing in this command that starts a paid run or pushes to
the work repo, and no command
line can start a paid run by omitting a flag.

Two more checks that cost nothing, and are worth running before any paid call:

* ``--stage run`` with no ``--execute`` **stages every task's working directory** and
  then reads the rendered prompts, pulling out every path they name and asking whether
  staging put it there. A prompt naming a file that is not staged is the defect that
  stops a paid run halfway; finding it here is free.
* ``--stage results`` with no ``--execute`` runs ``verify_submission.py`` over a sealed
  set — the same nine checks the submission endpoint runs — and pushes nothing.

**The claim no two machines can share.** ``claim/<run-id>`` holds a single commit whose
one file names this machine and a random nonce. git answers a push of a commit the
remote already holds with "Everything up-to-date" and exit 0, so a claim branch that is
merely the clone's HEAD double-books every package two contributors race for. The push
carries ``--force-with-lease=refs/heads/claim/<run-id>:`` — an *empty* lease, "only if
the remote has no such ref", which overwrites nothing — and this command then fetches
the ref back and starts only if it is its own commit. The lease is not the mechanism;
the unique commit plus the read-back is.

**The middle.** ``--stage run`` (:mod:`work`) lays the package out as a run root,
**stages each task's working directory from this machine's own files** (the coordinator
never sends its staged directories — they hold its copy of the article text), calls the
worker once per task through the sandbox, runs the gate out of tree as the runner's own
validation call, retries once on a refusal, and harvests what passed into a corpus with
a receipt. A package can carry each source's fetched bytes, its candidates and the
inventory run it was cut from; ``--stage run`` renders the bytes, checks every sha the
gate will check, and installs the inventory before it stages anything. What a
contributor supplies by hand is the declaration index and the search corpus (and, for a
package that ships no bytes, the sources refetched at their pinned revisions and the
candidates). ``--stage run`` names any that are missing and runs nothing without them.

**The seal.** ``--stage seal`` (:mod:`seal`) is stage 8 and stage 6 on this machine: the
harvested documents become outcome rows, the rows become a sealed record set, and the
set is put through the intake contract here. It needs ``--set-id``, ``--campaign``,
``--producer-commit`` and ``--created``, because a seal is a statement about bytes and
about who made them and neither is inferred from a working directory.

**What travels back**: the gated documents, the run's own records, and — when the
contributor has sealed one — a record set, which is checked here by
``scripts/articles/verify_submission.py`` before anything is pushed, so a defect is seen
on this machine and not first on the coordinator's. Findings carry passage quotations;
full source-layer files are excluded.

**The spend cap is recorded, not enforced.** No watchdog runs on a contributor machine,
so a person watches the cost and stops the run.

Exit codes: 0 done, 2 refused (the reason on stderr), 3 the command failed. Claims mode
adds two, so a program driving it (the ``wikilean`` CLI's locate unit) can tell a wait
from a failure (:data:`EXIT_HELP`): 4, the run stage stopped before any task ran and no
earlier run in the workdir paid for one, so nothing was paid for; 75, try again later (the network, the site's write brake, a rate
limit, claims closed, or intake still deciding before ``release --reason done``).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
for _candidate in (HERE, PIPELINE, PIPELINE / "gate", PIPELINE / "run"):
    if str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import claims as claims_mod  # noqa: E402
import extract as extract_mod  # noqa: E402
import package as package_mod  # noqa: E402
import results as results_mod  # noqa: E402
import seal as seal_mod  # noqa: E402
import side_by_side  # noqa: E402
import task as task_mod  # noqa: E402
import work as work_mod  # noqa: E402
import workdir as workdir_mod  # noqa: E402
import workrepo  # noqa: E402

#: The stages in the order a contributor meets them. ``seal`` is not in the default
#: sequence: a set is sealed once, deliberately, with pins a person supplies.
STAGES = ("claim", "index", "run", "seal", "results", "release")
DEFAULT_STAGES = ("claim", "run", "results")
#: Claims mode's default: claim, install the index, run. Sealing takes pins a person
#: supplies, and results and release follow it.
CLAIMS_STAGES = ("claim", "index", "run")
#: The stages only claims mode has: the index arrives as a bundle, and a claim is released.
CLAIMS_ONLY = ("index", "release")
#: Where ``--stage index`` keeps downloaded bundles, one directory per manifest sha.
INDEX_CACHE = Path.home() / ".cache" / "wikilean" / "index"
#: Where ``--stage seal`` writes, under the working directory, unless told otherwise.
SET_DIR = "set"
#: What a contributor's workdir records about the package it holds, so a second
#: invocation takes the same one instead of reading its own claim branch as a rival's.
CLAIM_JSON = "claim.json"
CLAIM_SCHEMA = "wikilean.contribute.claim/1"


class RunProblem(ValueError):
    """Something a contributor must fix before this machine runs or sends anything."""


class RetryLater(RunProblem):
    """Claims mode: nothing is wrong with the work, and the same command later may go on."""


class NotRun(RunProblem):
    """Claims mode: the run stage stopped before any task ran, so nothing was paid for."""


class Unfinished(RunProblem):
    """Claims mode, an extraction package: the run ran, and the gate refused some cuts."""


#: Claims mode's exit codes. 0, 2 and 3 mean what they mean in git mode; 4 and 75 are
#: two kinds of 2 and 3 that a caller must not count as a failure of the work.
EXIT_DONE, EXIT_REFUSED, EXIT_FAILED, EXIT_NOT_RUN, EXIT_UNFINISHED = 0, 2, 3, 4, 5
#: sysexits.h's EX_TEMPFAIL: "a temporary failure; the user is invited to retry later".
EXIT_RETRY = 75
#: The claims API's refusals that say "not now" rather than "no" (wiki/src/claims.ts and
#: the write brake's answer, which contrib_transport names ``brake``). ``access_changed``
#: is the Worker's answer to a race with a change of access. A renewal at the claim's
#: seven-day ``expires_at`` is ``claim_expired``, an end: renew caps the lease there.
RETRY_CODES = ("brake", "rate_limit", "claims_closed", "claim_quota", "claim_limit",
               "access_changed")
EXIT_HELP = """\
exit codes:
  0   done
  2   refused: the reason is on stderr, and it is something to fix
  3   the command failed
  claims mode (--claims) adds:
  4   --stage run stopped before any task ran, because an input is missing, an
      input is not what its pins say, or a prompt names a path staging did not put
      there, and no earlier run in this workdir paid for a task: nothing was paid
      for (after a paid run it is 2)
  5   an extraction package's run ran, and the gate refused the cut of some articles
      after every attempt: run --stage run --execute again, which runs only those
      (the ones that passed are not paid for again)
  75  try again later: the network, the site's write brake, a rate limit, claims
      closed, another run_package.py --claims in this workdir, or (release --reason
      done) intake has not decided yet. Nothing is wrong with the work
"""
#: The lock that keeps two claims-mode commands out of one working directory.
LOCK_NAME = ".run_package.lock"


#: What exit 2 means: something a contributor can read and fix. Every one of these is
#: a stage of the pipeline saying no by name, and ``--stage seal`` reaches four that
#: nothing else here does — the tally, the corpus's own gate check, the export and the
#: index reader. They are all ``ValueError`` subclasses, so leaving them out would land
#: them in the ``except (OSError, ValueError, KeyError)`` catch-all and report them as
#: "the run failed" with exit 3, which is for a command that broke and not for a
#: contributor who has something to go and fix.
REFUSALS = (RunProblem, package_mod.PackageProblem, results_mod.ResultProblem,
            extract_mod.ExtractProblem,
            seal_mod.SealProblem, work_mod.WorkProblem, workrepo.WorkRepoProblem,
            workdir_mod.WorkdirProblem, task_mod.TaskProblem,
            seal_mod.tally_mod.TallyProblem, seal_mod.corpus_mod.CorpusProblem,
            seal_mod.export_records.ExportProblem, seal_mod.index_mod.IndexProblem,
            claims_mod.ClaimProblem, claims_mod.transport().TransportError)


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def held(workdir: Path) -> dict:
    path = Path(workdir) / CLAIM_JSON
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except ValueError:
        return {}


def claim_payload(package: str, machine: str) -> dict:
    """What the claim commit says: this machine, this package, and a nonce.

    **The nonce is the mechanism.** A commit over this payload is one no other machine
    can produce, which is what makes a second push a real rejection. Nothing of this
    machine's filesystem is in it.
    """
    return {"schema": CLAIM_SCHEMA, "package": package, "machine_id": machine,
            "nonce": secrets.token_hex(16), "at": now()}


def record_claim(workdir: Path, package: str, machine: str, repo: Path,
                 claim: dict | None = None, commit: str = "") -> Path:
    """What this workdir holds, written only once the claim is made."""
    Path(workdir).mkdir(parents=True, exist_ok=True)
    record = {**(claim or {}), "package": package, "machine_id": machine,
              "repo": str(repo), "at": (claim or {}).get("at") or now()}
    if commit:
        record["claim_commit"] = commit
    path = Path(workdir) / CLAIM_JSON
    path.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def claim(*, repo: Path, workdir: Path, machine: str, package: str | None = None,
          take_over: bool = False, execute: bool = False, log=print) -> str:
    """Claim a package, or raise. Returns the package's run id."""
    workdir = Path(workdir)
    mine = held(workdir)
    if mine.get("package") and package in (None, mine["package"]):
        log(f"package {mine['package']}: held by this workdir since {mine.get('at')}")
        return str(mine["package"])
    if workrepo.has_remote(repo) and execute:
        workrepo.fetch(repo, "+refs/heads/*:refs/remotes/origin/*")
        branch = workrepo.current_branch(repo)
        if branch and branch != "HEAD" and workrepo.is_clean(repo):
            # fast-forward only: nothing here may rewrite or merge what the coordinator pushed
            workrepo.git(repo, "merge", "--ff-only", "-q", f"origin/{branch}", check=False)
    claimed = {name.split("/", 1)[1]
               for name in workrepo.branches(repo, f"{workrepo.CLAIM_PREFIX}/*") if "/" in name}
    available = package_mod.available(repo)
    if not available:
        raise RunProblem(f"{repo} holds no package ({workrepo.PACKAGES}/); the coordinator "
                         "publishes one with publish_package.py")
    if package:
        if package not in available:
            raise RunProblem(f"no package {package!r} in {repo} (have: {', '.join(available[:8])})")
        if package in claimed and not take_over:
            raise RunProblem(
                f"the claim on {package} was refused: {workrepo.CLAIM_PREFIX}/{package} is "
                "already pushed, so another machine holds it. Run another package, or pass "
                "--take-over when the machine that claimed it will not finish")
    else:
        free = [name for name in available if name not in claimed]
        if not free:
            raise RunProblem(f"every package in {repo} is claimed already "
                             f"({', '.join(sorted(claimed)[:8])}); ask the coordinator to "
                             "publish another, or name one with --package --take-over")
        package = free[0]
    manifest = package_mod.read(package_mod.package_dir(repo, package))
    branch = f"{workrepo.CLAIM_PREFIX}/{package}"
    log(f"package {package}: {manifest['mode']}, {len(manifest['tasks'])} task(s), "
        f"{len(manifest['sources'])} source(s), cap USD {manifest.get('max_cost')}")
    if not execute:
        # a dry run holds nothing: writing the claim record here would make the next
        # invocation skip the claim it never made
        log(f"# dry run: would claim it by pushing {branch}")
        return package
    payload, commit = claim_payload(package, machine), ""
    if workrepo.has_remote(repo):
        taken = workrepo.remote_sha(repo, branch) if take_over else ""
        commit = workrepo.claim_commit(
            repo, branch, json.dumps(payload, indent=1, sort_keys=True) + "\n",
            f"contribute: {machine} claims {package}", parent=taken)
        pushed = workrepo.push_claim(repo, branch, expect_absent=not taken)
        if pushed.returncode != 0:
            raise RunProblem(
                f"the claim on {package} was refused: {branch} is already pushed, so another "
                f"machine holds it. The push's own words: {(pushed.stderr or '').strip()[:200]}")
        # the exit status is not the answer: git answers a push of a commit the remote
        # already holds with "Everything up-to-date" and exit 0, so the claim holds only
        # if the ref the remote now has is this machine's own commit
        on_remote = workrepo.remote_sha(repo, branch, fetch_first=True)
        if on_remote != commit:
            raise RunProblem(
                f"the claim on {package} is not this machine's: {branch} is "
                f"{(on_remote or 'absent')[:12]} and this machine pushed {commit[:12]}, so "
                "another machine holds it")
        log(f"  claimed  : {branch} ({commit[:12]}, {workrepo.CLAIM_FILE} names {machine} "
            f"and nonce {payload['nonce'][:8]})")
    else:
        log(f"  warning  : {repo} has no remote, so the claim is local only and nothing "
            f"stops a second machine taking {package}")
    record_claim(workdir, package, machine, repo, payload, commit)
    return package


def send_results(*, repo: Path, workdir: Path, machine: str, package: str,
                 documents: Path | None = None, host: Path | None = None,
                 record_set: Path | None = None, max_cost: float | None = None,
                 received_at: str | None = None, execute: bool = False,
                 log=print) -> dict:
    """Lay this machine's result out in the work repo, check it, and push it."""
    manifest = package_mod.read(package_mod.package_dir(repo, package))
    out = Path(repo) / workrepo.RESULTS / package / machine
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    landed = results_mod.copy_tree(Path(documents), out / results_mod.DOCUMENTS, "*.json") \
        if documents else []
    if host:
        results_mod.copy_tree(Path(host), out / results_mod.HOST)
    submission = None
    if record_set:
        results_mod.copy_tree(Path(record_set), out / results_mod.RECORD_SET)
        # the intake contract, run here so a defect is seen on this machine first
        submission = results_mod.verify_record_set(
            out / results_mod.RECORD_SET, machine_id=machine,
            received_at=received_at or now())
        log(f"  set      : accepted by {submission['verifier']} — "
            f"{submission['records']} record(s), seal {submission['seal_sha256'][:12]}")
    tasks = [str(t) for t in manifest.get("tasks") or []]
    merged = sorted({path.parent.name for path in (out / results_mod.DOCUMENTS).rglob("*.json")})
    owed = [task for task in tasks if task not in merged]
    if owed:
        log(f"  warning  : {len(owed)} of {len(tasks)} task(s) have no document "
            f"({', '.join(owed[:5])}); the result is partial")
    receipt_path = results_mod.write_receipt(out, {
        "package": package, "run_id": manifest["run_id"], "machine_id": machine,
        "mode": manifest["mode"], "documents": len(landed),
        "max_cost": max_cost if max_cost is not None else manifest.get("max_cost"),
        "tasks": {"merged": sorted(merged), "owed": owed},
        "producer_commit": manifest.get("producer_commit"),
        "submission": submission,
    })
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    rel = f"{workrepo.RESULTS}/{package}/{machine}"
    branch = f"{workrepo.RESULT_PREFIX}/{package}/{machine}"
    log(f"  results  : {len(landed)} document(s) and the run's own records -> {out} "
        f"({receipt_path.name})")
    # The result is checked where it stands, before the commit moves the clone off it.
    problems = results_mod.check_receipt(out)
    if problems:
        raise results_mod.ResultProblem("this result does not match the receipt just "
                                        "written: " + "; ".join(problems[:5]))
    if not execute:
        log(f"# dry run: would commit {rel} and push {branch}")
        return {"path": str(out), "branch": branch, "documents": len(landed),
                "submission": submission, "receipt": receipt}
    # the clone goes back to the branch it was on, whatever happens: the packages live
    # there, and a clone left on result/… would have the next claim built over this
    # machine's results instead
    was = workrepo.current_branch(repo)
    workrepo.git(repo, "checkout", "-q", "-B", branch)
    try:
        head = workrepo.commit_paths(
            repo, [rel],
            f"contribute: {package} results from {machine} ({len(landed)} document(s))")
        if workrepo.has_remote(repo):
            pushed = workrepo.push(repo, f"{branch}:{branch}")
            if pushed.returncode != 0:
                raise RunProblem(f"pushing {branch} failed: {(pushed.stderr or '').strip()[:300]}"
                                 f"; the commit {head[:12]} is in the clone, on {branch}")
    finally:
        if was and was != "HEAD":
            workrepo.git(repo, "checkout", "-q", was, check=False)
    log(f"  pushed   : {branch} ({head[:12]}); the clone is back on {was}. The result is "
        f"on that branch, not in the working tree the clone is on now.")
    return {"path": str(out), "branch": branch, "documents": len(landed),
            "submission": submission, "receipt": receipt, "commit": head}


def staged_notice(log=print) -> None:
    log("# next: `--stage run` materialises the package, stages each task's working")
    log("# directory from YOUR files, calls a worker per task, runs the gate out of")
    log("# tree and harvests what passed with a receipt.")
    log("# Before it, fill what the plan names and the package does not carry: the")
    log("# declaration index and the search corpus, and for a package that ships no")
    log("# fetched bytes, the sources refetched at their pins and the candidates.")
    log("# `--stage run` names any missing, and renders and checks what it ships.")
    log("# Run it WITHOUT --execute first: it stages everything and checks every path")
    log("# the prompts name, free, and calls no model.")
    log("# Workers read staged inputs and write their own results; the runner runs the gate.")


def run_stage(*, repo: Path, workdir: Path, package: str, worker_command: str = "",
              execute: bool = False, model: str | None = None,
              max_cost: float | None = None, reviewer: bool = True,
              max_attempts: int | None = None, after_task=None, resume: bool = False,
              parallel: int = 1, log=print) -> dict:
    """``--stage run``: the middle (:mod:`work`). A dry run unless ``--execute``.

    A dry run materialises the package, stages every task's working directory, says
    which inputs are missing, checks that every path the prompts name is staged, and
    calls no model and writes no document — so a contributor sees the shape of the run,
    and its defects, before paying for one.

    ``parallel`` is an extraction package's alone: any other runs one task at a time.
    """
    manifest = package_mod.read(package_mod.package_dir(repo, package))
    log(f"package {package}: {manifest['mode']}, {len(manifest['tasks'])} task(s)")
    if parallel > 1 and manifest["mode"] != extract_mod.MODE:
        log("  parallel : --parallel is for extraction packages; one task at a time")
        parallel = 1
    extra = {} if max_attempts is None else {"max_attempts": max_attempts}
    return work_mod.run_middle(
        package_dir=package_mod.package_dir(repo, package), workdir=Path(workdir),
        run_id=str(manifest.get("run_id") or package), worker_command=worker_command,
        execute=execute, model=model, reviewer=reviewer,
        max_cost=manifest.get("max_cost") if max_cost is None else max_cost, log=log,
        after_task=after_task, resume=resume, parallel=parallel, **extra)


def seal_stage(*, repo: Path, workdir: Path, package: str, set_id: str, campaign: str,
               producer_commit: str, created: str, index: Path | None = None,
               out: Path | None = None, sourceset: str = "",
               challenge_runs: tuple[str, ...] = (), unchallenged: bool = False,
               runs: Path | None = None, byte_budget: int = 0, machine: str = "",
               received_at: str = "", log=print) -> dict:
    """``--stage seal``: tally, export and check a set on this machine (:mod:`seal`).

    The set is written and then put straight through the intake contract, so the
    contributor's last step before sending is the coordinator's first step on
    receiving — the same function, the same refusal codes and the same HTTP statuses.
    Nothing is pushed here.
    """
    package_dir = package_mod.package_dir(repo, package)
    manifest = package_mod.read(package_dir)
    root = Path(workdir) / work_mod.ROOT_DIR
    if not (root / "run.json").is_file():
        raise RunProblem(f"{root} is not a materialised package; run `--stage run` "
                         "first (a dry run is enough to lay the root out)")
    if index is None:
        config = work_mod.gate_config(root)
        named = (config.get("index") or {}).get("path")
        if not named:
            raise RunProblem("this run's plan names no declaration index, so --index "
                             "has to say where yours is: the tally joins every "
                             "location's proof status from it")
        path = Path(str(named))
        index = path if path.is_absolute() else (root / "gate" / path).resolve()
    out = Path(out) if out else Path(workdir) / SET_DIR
    log(f"package {package}: sealing {manifest.get('run_id')} into {out}")
    done = seal_mod.seal(root=root, workdir=Path(workdir), package_dir=package_dir,
                         manifest=manifest, out=out, set_id=set_id, campaign=campaign,
                         producer_commit=producer_commit, created=created, index=index,
                         sourceset=sourceset, challenge_runs=challenge_runs,
                         unchallenged=unchallenged, runs=runs, byte_budget=byte_budget,
                         log=log)
    # the intake contract, here, before anything is pushed: the same answer the
    # coordinator and the endpoint will give, with the rule's own name on a refusal
    submission = results_mod.verify_record_set(
        out, machine_id=machine or "contributor", received_at=received_at or now())
    log(f"  intake   : accepted by {submission['verifier']} — "
        f"{submission['records']} record(s), seal {submission['seal_sha256'][:12]}")
    log(f"# next: --stage results --record-set {out}")
    return {**done, "submission": submission}


def package_mode(workdir: Path, run_id: str | None) -> str | None:
    """The mode of the package a claims workdir holds, unpacked; None when it is not there."""
    if not run_id:
        return None
    try:
        return package_mod.read(package_mod.package_dir(Path(workdir), run_id)).get("mode")
    except (package_mod.PackageProblem, OSError, ValueError):
        return None


def extract_notice(log=print) -> None:
    log("# an extraction package: no index to download. Next, `--stage run` WITHOUT")
    log("# --execute renders the package's articles, stages every task and checks every")
    log("# path the prompts name; then --execute runs the cut, gated, article by article.")


def claims_notice(log=print) -> None:
    log("# next: `--stage index` downloads the declaration index and search corpus the")
    log("# package names and links them into the root; then `--stage run`, WITHOUT")
    log("# --execute first, stages everything and checks every path the prompts name.")
    log("# A package that ships no fetched bytes needs its sources refetched by hand.")


def accepted_receipt(*, workdir: Path, base: str, token: str, log=print) -> str:
    """A linked submission intake accepted, asked of the service now; or RunProblem.

    ``done`` tells the coordinator there is a result to collect, so it waits for intake's
    verdict: a set still queued is not yet a result, and a rejected one never is.
    """
    import submit as submit_mod  # noqa: PLC0415
    import submission_transport  # noqa: PLC0415

    mine = claims_mod.held(workdir) or {}
    if not claims_mod.live(mine):
        raise RunProblem("this workdir holds no live claim to release")
    held = sorted(claims_mod.receipts_dir(workdir, mine["claim_id"]).glob("sub-*.json"))
    states = {}
    for path in held:
        try:
            result = submit_mod.status(path.stem, base_url=base, token=token)
        except submission_transport.TransportError as exc:
            raise by_cause(exc, f"could not ask intake about {path.stem}: {exc}") from exc
        states[path.stem] = (result.get("submission") or {}).get("state")
        if states[path.stem] == "accepted":
            log(f"  accepted : {path.stem}")
            return path.stem
    if not states:
        raise RunProblem("no receipt is linked from this workdir; --stage results --execute "
                         "sends the sealed set first")
    waiting = [sub for sub, state in states.items() if state in ("queued", "validating")]
    if waiting:
        raise RetryLater(f"intake has not decided on {', '.join(sorted(waiting))} yet; "
                         "release as done once it accepts one")
    raise RunProblem("intake accepted none of this claim's sets ("
                     + ", ".join(f"{sub[:16]}… {state}" for sub, state in sorted(states.items()))
                     + "); fix and resubmit, or release with another --reason")


def submit_and_link(*, workdir: Path, record_set: Path, base: str, token: str,
                    execute: bool, wait: float = 0, package: Path | None = None,
                    log=print) -> dict:
    """Claims mode's ``--stage results``: the sealed set through intake, its receipt linked.

    The receipt is kept as ``submissions/<id>.json`` and ``SUBMISSION.json``; a set intake
    turned away is linked to nothing. ``package`` is the extraction package a statement
    set was cut from, which the set is checked against before it is sent.
    """
    from submit import submit as submit_set  # noqa: PLC0415
    import submission_transport  # noqa: PLC0415

    problem = submission_transport.intake.build_store.interpreter_problem()
    if problem:
        raise RunProblem(problem)
    try:
        receipt = submit_set(record_set, base_url=base, execute=execute, token=token,
                             wait_seconds=wait if execute else 0,
                             **({"package": package} if package is not None else {}))
    except submission_transport.TransportError as exc:
        # by cause: the preflight's refusal (over 4 MiB, or a set intake's checks turn
        # away) and a 4xx are the same answer every time, so a 2; only the network, a
        # 429, a 5xx and the brake are a wait
        raise by_cause(exc, str(exc)) from exc
    except submission_transport.intake.build_store.ArticlesError as exc:
        raise RunProblem(str(exc)) from exc
    log(json.dumps(receipt, indent=2))
    if not execute:
        log("# dry run: would submit this set and link its receipt to the claim")
        return receipt
    claims_mod.save_receipt(workdir, claims_mod.held(workdir)["claim_id"], receipt)
    submission = receipt.get("submission") or {}
    if submission.get("state") in ("rejected", "failed"):
        raise RunProblem(f"intake turned the set away ({submission.get('state')}); nothing "
                         f"was linked. The receipt is in {Path(workdir) / 'SUBMISSION.json'}")
    if not isinstance(submission.get("id"), str):
        raise RunProblem("intake's receipt names no submission id to link to the claim")
    claims_mod.link(base=base, token=token, workdir=workdir, submission_id=submission["id"],
                    log=log)
    log("# next: --stage release --reason done --execute, once every set is linked")
    return receipt


def retry_later(exc: BaseException) -> bool:
    """Whether a claims-mode failure says "not now" rather than "no" (exit 75).

    By cause: the site could not be reached or its answer was cut off (``TransportFailure``,
    the only TransportErrors that are the network's), or the service answered 429, 5xx or
    a code that means not now. Any other answer, and any refusal made here (a malformed
    token, a path this client does not request), is a 2: the same command later would be
    refused the same way.
    """
    import submission_transport  # noqa: PLC0415 — contrib_transport's errors are its

    if isinstance(exc, (RetryLater, submission_transport.TransportFailure)):
        return True
    code, status = getattr(exc, "code", None), getattr(exc, "status", None)
    return (isinstance(code, str) and code in RETRY_CODES) \
        or (isinstance(status, int) and (status == 429 or status >= 500))


def by_cause(exc: BaseException, message: str) -> RunProblem:
    """A submission TransportError as RetryLater or RunProblem, by :func:`retry_later`."""
    return (RetryLater if retry_later(exc) else RunProblem)(message)


def claims_exit(exc: BaseException) -> int:
    """Claims mode's exit code for what stopped it (:data:`EXIT_HELP`), said on stderr."""
    if retry_later(exc):
        print(f"{exc}\n# try again later: nothing is wrong with the work", file=sys.stderr)
        return EXIT_RETRY
    if isinstance(exc, NotRun):
        print(str(exc), file=sys.stderr)
        return EXIT_NOT_RUN
    if isinstance(exc, Unfinished):
        print(str(exc), file=sys.stderr)
        return EXIT_UNFINISHED
    if isinstance(exc, REFUSALS):
        print(str(exc), file=sys.stderr)
        return EXIT_REFUSED
    print(f"the run failed: {exc!r}", file=sys.stderr)
    return EXIT_FAILED


def lock_workdir(workdir: Path):
    """An exclusive, non-blocking lock on the working directory, or RetryLater.

    Held for the whole command: two commands in one workdir would renew, run and write
    the same tasks' attempts and documents over each other, and pay for them twice.
    """
    import fcntl  # noqa: PLC0415 — POSIX; the contributor machines are macOS and Linux

    workdir.mkdir(parents=True, exist_ok=True)
    handle = open(workdir / LOCK_NAME, "a+", encoding="utf-8")  # noqa: SIM115
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # EWOULDBLOCK/EAGAIN: the one answer that means another process holds it
        handle.close()
        raise RetryLater(f"another run_package.py --claims is running in {workdir}; let it "
                         "finish, or use another --workdir") from None
    except OSError as exc:
        # ENOLCK, EOPNOTSUPP and the like: the filesystem cannot lock, so waiting never helps
        handle.close()
        raise RunProblem(f"cannot lock {workdir / LOCK_NAME}: the filesystem it is on does "
                         f"not support file locks ({exc.strerror or exc}); some network "
                         "mounts (SMB, NFS) do not. Use a --workdir on a local disk") from None
    return handle


def run_claims(args, stages: tuple[str, ...], machine: str) -> int:
    """Claims mode (``--claims``): every stage against WikiLean's claims API, no work repo.

    The working directory stands in for the clone: the claimed package unpacks to
    ``<workdir>/packages/<run id>/``, where ``run_stage`` and ``seal_stage`` read it.
    A command that may write there holds :func:`lock_workdir` while it runs.
    """
    workdir = Path(args.workdir).expanduser()
    # read once and taken out of the environment, so no stage's child process inherits it
    token = os.environ.pop(claims_mod.TOKEN_ENV, "")
    if not token:
        raise RunProblem(f"claims mode needs an agent token in ${claims_mod.TOKEN_ENV}: mint "
                         "one at /agents, then read -s it into the environment")
    # a dry run in a workdir that is not there yet writes nothing, so there is nothing to lock
    lock = lock_workdir(workdir) if args.execute or workdir.exists() else None
    try:
        return _run_claims(args, stages, machine, workdir, token)
    finally:
        if lock is not None:
            lock.close()


def _run_claims(args, stages: tuple[str, ...], machine: str, workdir: Path,
                token: str) -> int:
    base = args.base_url
    package = None
    for number, stage in enumerate(stages):
        if stage == "claim":
            try:
                package = claims_mod.claim(base=base, token=token, workdir=workdir,
                                           package=args.package, execute=args.execute,
                                           mode=args.mode)
            except claims_mod.NothingFree as exc:
                print(str(exc))
                return 0
            if not claims_mod.live(claims_mod.held(workdir)):
                if stages[number + 1:]:
                    print("# dry run: the stages after the claim need the claimed package; "
                          "claim it with --execute")
                return 0
            held_mode = package_mode(workdir, package)
            if args.mode and held_mode != args.mode:
                raise RunProblem(f"{workdir} holds a claim on {package}, a {held_mode!r} package, "
                                 f"and this command asked for {args.mode!r}: release it "
                                 "(--stage release --reason other) or use another --workdir")
            if held_mode == extract_mod.MODE:
                found = extract_mod.problems(package_mod.package_dir(workdir, package),
                                             package_mod.read(
                                                 package_mod.package_dir(workdir, package)))
                if found:
                    raise RunProblem("the claimed package is no extraction package this "
                                     "checkout runs: " + "; ".join(found) + ". Release it "
                                     "with --stage release --reason other")
                extract_notice()
            else:
                claims_notice()
            continue
        mine = claims_mod.held(workdir)
        if stage == "release":
            if args.reason == "done" and args.execute:
                accepted_receipt(workdir=workdir, base=base, token=token)
            claims_mod.release(base=base, token=token, workdir=workdir,
                               reason=args.reason or "", note=args.note,
                               execute=args.execute)
            continue
        if not mine:
            raise RunProblem(f"{workdir} holds no claim: claim a package first "
                             "(--stage claim --execute)")
        package = mine["run_id"]
        if args.package not in (None, package):
            raise RunProblem(f"{workdir} holds the claim on {package}, not {args.package}")
        if stage == "index":
            if not claims_mod.live(mine):
                raise RunProblem(f"the claim on {package} has ended ({mine.get('state')})")
            if package_mode(workdir, package) == extract_mod.MODE:
                print(f"package {package}: an extraction package reads no declaration index "
                      "and no search corpus, so there is nothing to download")
                continue
            claims_mod.install_index(base=base, token=token, workdir=workdir, record=mine,
                                     cache=Path(args.index_cache).expanduser(),
                                     execute=args.execute)
        elif stage == "run":
            claims_run(args, workdir=workdir, base=base, token=token, package=package,
                       mine=mine)
        elif stage == "seal" and package_mode(workdir, package) == extract_mod.MODE:
            missing = [name for name, value in
                       (("--set-id", args.set_id), ("--producer-commit", args.producer_commit),
                        ("--created", args.created)) if not value]
            if missing:
                raise RunProblem(f"--stage seal needs {', '.join(missing)}: the package pins "
                                 "the campaign, the sourceset and the cut rules, and the set's "
                                 "id, the commit of the code that produced it and when it was "
                                 "made are yours to give")
            if args.campaign and args.campaign != f"run:{package}":
                raise RunProblem(f"an extraction package's set is sealed under run:{package}, "
                                 f"not {args.campaign}")
            package_dir = package_mod.package_dir(workdir, package)
            extract_mod.seal(workdir=workdir, package_dir=package_dir,
                             manifest=package_mod.read(package_dir),
                             out=Path(args.set_out) if args.set_out else workdir / SET_DIR,
                             set_id=args.set_id, producer_commit=args.producer_commit,
                             created=args.created)
            print(f"# next: --stage results --execute sends {args.set_out or workdir / SET_DIR}")
        elif stage == "seal":
            pins = package_mod.read(package_mod.package_dir(workdir, package)).get("seal") or {}
            campaign = args.campaign or pins.get("campaign")
            unchallenged = args.unchallenged or (not args.challenge_run
                                                 and pins.get("unchallenged") is True)
            missing = [name for name, value in
                       (("--set-id", args.set_id), ("--campaign", campaign),
                        ("--producer-commit", args.producer_commit),
                        ("--created", args.created)) if not value]
            if missing:
                raise RunProblem(f"--stage seal needs {', '.join(missing)}: the package pins "
                                 "the campaign, and the set's id, the commit of the code "
                                 "that produced it and when it was made are yours to give")
            seal_stage(repo=workdir, workdir=workdir, package=package, set_id=args.set_id,
                       campaign=campaign, producer_commit=args.producer_commit,
                       created=args.created, index=args.index, out=args.set_out,
                       sourceset=args.sourceset, challenge_runs=tuple(args.challenge_run),
                       unchallenged=unchallenged, runs=args.runs,
                       byte_budget=args.byte_budget, machine=machine)
        elif stage == "results":
            record_set = args.record_set or args.set_out or workdir / SET_DIR
            if not Path(record_set).is_dir():
                raise RunProblem(f"no sealed set at {record_set}: seal one first (--stage "
                                 "seal), or pass --record-set")
            if not claims_mod.live(mine):
                raise RunProblem(f"the claim on {package} has ended ({mine.get('state')}), so "
                                 "a receipt cannot be linked to it")
            if args.execute:
                # the service's word on the claim, before a set is sent for it
                claims_mod.renew(base=base, token=token, workdir=workdir)
            extracting = package_mode(workdir, package) == extract_mod.MODE
            submit_and_link(workdir=workdir, record_set=Path(record_set), base=base,
                            token=token, execute=args.execute, wait=args.wait,
                            package=(package_mod.package_dir(workdir, package)
                                     if extracting else None))
    return 0


def claims_run(args, *, workdir: Path, base: str, token: str, package: str,
               mine: dict) -> dict:
    """Claims mode's ``--stage run``: checked, renewed, then run, resuming a run cut short."""
    if not claims_mod.live(mine):
        raise RunProblem(f"the claim on {package} has ended ({mine.get('state')}); "
                         "a run of it would not be taken")
    # the gate code runs on this machine: checked against its commit every time, and
    # the root it runs in for code the package did not bring, before a renewal spends
    # the agent's write budget on a run that would be refused
    target, manifest = claims_mod.fetch_package(base=base, token=token, workdir=workdir,
                                                record=mine, execute=args.execute)
    claims_mod.checked_root(workdir, target, manifest)
    after_task = None
    if args.execute:
        claims_mod.renew(base=base, token=token, workdir=workdir)
        after_task = claims_mod.renewer(base=base, token=token, workdir=workdir)
    # resume: a task an earlier run finished is not run, or paid for, again
    done = run_stage(repo=workdir, workdir=workdir, package=package,
                     worker_command=args.worker_command or "", execute=args.execute,
                     model=args.model, reviewer=not args.no_reviewer,
                     max_attempts=args.max_attempts, max_cost=args.max_cost,
                     after_task=after_task, resume=True, parallel=args.parallel)
    # git mode's run stops and says so; here a stopped run is a failure, so that
    # nothing driving these stages takes it for a run and goes on to seal it
    unready = [task for task, got in (done.get("prompts") or {}).items()
               if not got.get("ok")]
    if manifest.get("mode") == extract_mod.MODE and done.get("harvested") \
            and done.get("rejected") and (args.execute or args.worker_command):
        # a statement set covers every article of its package, so a cut the gate refused
        # is the run not finished: the next run pays only for those, as a resumed run does
        raise Unfinished(f"the gate refused the cut of {len(done['rejected'])} article(s) "
                         f"after every attempt ({', '.join(done['rejected'][:5])}); run "
                         "--stage run --execute again to try those once more (the "
                         f"{len(done['passed'])} that passed are not paid for again)")
    if done.get("missing_inputs") or done.get("refused") or unready:
        paid = paid_attempts(Path(done["root"]))
        if paid:
            # a resumed run: this invocation ran nothing, but an earlier one paid for these,
            # so the claim is not one to give up as if nothing had been spent on it
            raise RunProblem(f"the run stopped before any task ran (said above), and an "
                             f"earlier run of this claim paid for {len(paid)} task(s) "
                             f"({', '.join(paid[:5])}): fill what is missing and run again, "
                             "and the tasks that passed are not paid for again")
        raise NotRun("the run stopped before any task ran (said above): fill what is "
                     "missing and run again, or release the claim with --stage release "
                     "--reason sources_mismatch when an input does not render to its pins")
    return done


def paid_attempts(root: Path) -> list[str]:
    """The tasks whose ``attempts/<task>.json`` records a call that may have been paid for.

    A dry run's call is priced at exactly 0 (``run/agent.py``); any other price, or none (a
    real call that failed, which is unpriced), is counted, so "nothing was paid for" is
    never said of a workdir where something may have been.
    """
    paid = []
    for path in sorted((Path(root) / "attempts").glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        calls = [step for step in record.get("attempts") or [] if isinstance(step, dict)]
        if isinstance(record.get("reviewer"), dict):
            calls.append(record["reviewer"])
        if any(call.get("cost_usd") != 0 for call in calls):
            paid.append(str(record.get("task_id") or path.stem))
    return paid


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=EXIT_HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path,
                        help="a clone of the work repo (git mode; or --claims)")
    parser.add_argument("--claims", action="store_true",
                        help="claims mode: claim, download and send through WikiLean's claims "
                             f"API with the agent token in ${claims_mod.TOKEN_ENV}, with no "
                             "work repo")
    parser.add_argument("--base-url", default=claims_mod.transport().BASE_URL,
                        help="the WikiLean site claims mode and --submit talk to")
    parser.add_argument("--mode", choices=("locate", extract_mod.MODE), default=None,
                        help="with --claims --stage claim: claim a package of this mode only "
                             "(without it and without --package the claims API hands out a "
                             "locate package)")
    parser.add_argument("--index-cache", type=Path, default=INDEX_CACHE,
                        help="with --claims --stage index: where index bundles are kept "
                             "(default: ~/.cache/wikilean/index)")
    parser.add_argument("--reason", choices=claims_mod.RELEASE_REASONS, default=None,
                        help="with --claims --stage release: why the claim ends; done "
                             "needs a linked receipt")
    parser.add_argument("--wait", type=float, default=60,
                        help="with --claims --stage results --execute: seconds to wait for "
                             "intake's verdict before linking (0 to 300; it is linked either "
                             "way, and release --reason done waits for an accepted one)")
    parser.add_argument("--note", default=None,
                        help="with --claims --stage release: a note for the coordinator")
    parser.add_argument("--workdir", required=True, type=Path,
                        help="where this machine's claim and working files go (created)")
    parser.add_argument("--package", default=None,
                        help="the package to run (default: the first unclaimed one)")
    parser.add_argument("--take-over", action="store_true",
                        help="run a package another machine has claimed, for a machine that "
                             "will not finish. Two machines running one package is two "
                             "results, which collect_results.py takes as two")
    parser.add_argument("--machine-id", default=None,
                        help="this machine's id in results/<package>/<machine-id>/ "
                             "(default: $WIKILEAN_MACHINE_ID, else the host name)")
    parser.add_argument("--stage", choices=STAGES, default=None,
                        help="run this stage only (default: claim, run, then results, or "
                             "with --claims claim, index, then run; seal is never in the "
                             "default sequence, and index and release are claims mode's)")
    parser.add_argument("--worker-command",
                        help="with --stage run: a local command that stands in for the "
                             "model, run once per task in its own worktree")
    parser.add_argument("--model", default=None, help="with --stage run and --execute")
    parser.add_argument("--no-reviewer", action="store_true",
                        help="with --stage run: skip the form-only reviewer call, which "
                             "is one model call per task of your own money")
    parser.add_argument("--max-attempts", type=int, default=None,
                        help="with --stage run: worker calls per task; 2 (the default) "
                             "is the first call and one retry on a gate refusal")
    parser.add_argument("--parallel", type=int, default=1, metavar="N",
                        help="with --stage run --execute and an extraction package: cut up "
                             f"to N articles at once (1 to {side_by_side.MOST}, default 1); "
                             "it costs the same and reaches the plan's usage limit sooner")
    parser.add_argument("--set-id", default=None, help="with --stage seal: the set's id")
    parser.add_argument("--campaign", default=None,
                        help="with --stage seal: the campaign token the set is sealed "
                             "under, 'run:<run>[+<challenge run>]'")
    parser.add_argument("--producer-commit", default=None,
                        help="with --stage seal: the 40-hex commit of the WikiLean "
                             "checkout that produced it (git rev-parse HEAD)")
    parser.add_argument("--created", default=None,
                        help="with --stage seal: the set's creation time, ISO 8601 UTC "
                             "ending in Z; given so the set is a function of its inputs")
    parser.add_argument("--sourceset", default="",
                        help="with --stage seal: the sourceset's id, when the plan "
                             "records none")
    parser.add_argument("--index", type=Path, default=None,
                        help="with --stage seal: the declaration index the tally joins "
                             "proof statuses from (default: the one the plan names)")
    parser.add_argument("--challenge-run", action="append", default=[],
                        help="with --stage seal: a challenge run whose verdicts apply. "
                             "Nothing leaves this pipeline without a challenge value, "
                             "so a set with neither this nor --unchallenged exports "
                             "no record")
    parser.add_argument("--unchallenged", action="store_true",
                        help="with --stage seal: seal a run no challenge ran over. Every "
                             "record reads not_required, which the pages show as "
                             "unchallenged; the campaign names no challenge run")
    parser.add_argument("--runs", type=Path, default=None,
                        help="with --stage seal: where this machine's own runs are — "
                             "its cut and its challenge runs "
                             f"(default: <workdir>/{seal_mod.RUNS_DIR})")
    parser.add_argument("--byte-budget", type=int, default=0,
                        help="with --stage seal: a per-source byte budget (0: none)")
    parser.add_argument("--set-out", type=Path, default=None,
                        help="with --stage seal: where the set is written "
                             f"(default: <workdir>/{SET_DIR})")
    parser.add_argument("--documents", type=Path, help="the gated documents to send back")
    parser.add_argument("--host", type=Path, help="the run's own records to send back")
    parser.add_argument("--record-set", type=Path,
                        help="a sealed record set to send back; it is checked against the "
                             "intake contract here before anything is pushed")
    parser.add_argument("--submit", action="store_true",
                        help="with --stage results: submit the sealed set directly to WikiLean "
                             "instead of pushing results to the work repo; needs --execute to upload")
    parser.add_argument("--max-cost", type=float, default=None,
                        help="recorded and printed, not enforced: no watchdog runs here")
    parser.add_argument("--execute", action="store_true",
                        help="really claim, really call a model, really push; without it "
                             "every step that would prints what it would do")
    args = parser.parse_args(argv)
    if bool(args.repo) == bool(args.claims):
        parser.error("give one of --repo (git mode) and --claims (claims mode)")
    if args.claims and args.take_over:
        parser.error("--take-over is git mode's; the claims API gives a package to one agent")
    if args.stage in CLAIMS_ONLY and not args.claims:
        parser.error(f"--stage {args.stage} is claims mode's (--claims)")
    if not 0 <= args.wait <= 300:
        parser.error("--wait must be between 0 and 300 seconds")
    if not 1 <= args.parallel <= side_by_side.MOST:
        parser.error(f"--parallel must be between 1 and {side_by_side.MOST}")
    if args.stage == "release" and not args.reason:
        parser.error("--stage release needs --reason")
    stages = (args.stage,) if args.stage else (CLAIMS_STAGES if args.claims
                                                else DEFAULT_STAGES)
    if args.submit and args.stage != "results":
        parser.error("--submit requires --stage results and --record-set")
    if args.submit and args.record_set is None and not args.claims:
        parser.error("--submit requires --record-set")
    try:
        machine = workrepo.machine_id(args.machine_id)
        package = args.package
        # `seal` is not one of the stages --execute governs: it writes a set and pushes
        # nothing either way. Preview stages can also write local staging/result files;
        # describe the model and push boundary explicitly.
        if not args.execute and set(stages) - {"seal"}:
            if args.claims:
                print("# DRY RUN: nothing is claimed, downloaded, sent or released and no "
                      "model is called; only small read-only\n# requests are made, and "
                      "local staging files may be written. This is the default. Read what "
                      "follows,\n# then add --execute if you agree with it.")
            else:
                print("# DRY RUN: nothing is pushed and no model is called; local staging "
                      "and result files may be written.\n# This is the default. Read what "
                      "follows, then add --execute if you agree with it.")
        if "seal" in stages:
            print("# --stage seal writes a record set and pushes nothing, with or "
                  "without --execute.\n# `--stage results` is what sends it.")
        if args.claims:
            try:
                return run_claims(args, stages, machine)
            except (OSError, ValueError, KeyError) as exc:
                return claims_exit(exc)
        repo = workrepo.check_clone(args.repo)
        if "claim" in stages:
            package = claim(repo=repo, workdir=args.workdir, machine=machine,
                            package=args.package, take_over=args.take_over,
                            execute=args.execute)
            staged_notice()
        documents = args.documents
        record_set = args.record_set
        if "run" in stages:
            package = package or held(args.workdir).get("package")
            if not package:
                raise RunProblem("no package: claim one first, or pass --package")
            done = run_stage(repo=repo, workdir=args.workdir, package=package,
                             worker_command=args.worker_command or "",
                             execute=args.execute, model=args.model,
                             reviewer=not args.no_reviewer,
                             max_attempts=args.max_attempts,
                             max_cost=args.max_cost, parallel=args.parallel)
            if documents is None and done["receipt"]["actual"]["count"]:
                documents = Path(args.workdir) / work_mod.CORPUS_DIR / done["receipt"]["run_id"]
        if "seal" in stages:
            package = package or held(args.workdir).get("package")
            if not package:
                raise RunProblem("no package: claim one first, or pass --package")
            missing = [name for name, value in
                       (("--set-id", args.set_id), ("--campaign", args.campaign),
                        ("--producer-commit", args.producer_commit),
                        ("--created", args.created)) if not value]
            if missing:
                raise RunProblem(
                    f"--stage seal needs {', '.join(missing)}: a seal pins the set's "
                    "id, its campaign, the commit of the code that produced it and "
                    "when it was made, and none of those is a thing to infer from a "
                    "working directory")
            sealed = seal_stage(
                repo=repo, workdir=args.workdir, package=package, set_id=args.set_id,
                campaign=args.campaign, producer_commit=args.producer_commit,
                created=args.created, index=args.index, out=args.set_out,
                sourceset=args.sourceset,
                challenge_runs=tuple(args.challenge_run),
                unchallenged=args.unchallenged, runs=args.runs,
                byte_budget=args.byte_budget, machine=machine)
            if record_set is None:
                record_set = Path(sealed["set_dir"])
        if "results" in stages:
            if args.submit:
                from submit import submit as submit_set
                import submission_transport
                try:
                    receipt = submit_set(args.record_set, base_url=args.base_url,
                                         execute=args.execute)
                except (submission_transport.TransportError, submission_transport.intake.build_store.ArticlesError) as exc:
                    raise RunProblem(str(exc)) from exc
                args.workdir.mkdir(parents=True, exist_ok=True)
                (args.workdir / "SUBMISSION.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
                print(json.dumps(receipt, indent=2))
                return 2 if receipt.get("submission", {}).get("state") in ("rejected", "failed") else 0
            package = package or held(args.workdir).get("package")
            if not package:
                raise RunProblem("no package: claim one first, or pass --package")
            if args.max_cost is not None:
                print(f"  spend cap: USD {args.max_cost} — recorded, not enforced here")
            send_results(repo=repo, workdir=args.workdir, machine=machine, package=package,
                         documents=documents, host=args.host,
                         record_set=record_set, max_cost=args.max_cost,
                         execute=args.execute)
    except REFUSALS as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"the run failed: {exc!r}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
