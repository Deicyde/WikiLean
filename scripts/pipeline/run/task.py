#!/usr/bin/env python3
"""Stage 10: run one task — stage, call, key, gate, retry, review, promote.

docs/PIPELINE.md section 3 (stage 10). Stage 9 writes the prompts and stage 10 makes
the call, and until 2026-11-06 nothing joined the two: the prompts described a worker
sitting in the run root with a shell, and the sandbox gives a worker one directory,
three read tools and no shell at all. **This module is the join.** Everything a prompt
names, the runner stages; everything a prompt used to tell the worker to *run*, the
runner runs.

One task, in order:

1. **stage** — ``workdir.stage`` fills ``work/<task-id>/`` with the manifest, the
   article's rendered views, the candidates and the declaration search, and makes the
   one directory the worker may write in;
2. **the worker call** — through :mod:`agent`, with ``site/agent_sandbox``'s options:
   Read, Grep, Glob, and a Write that reaches ``findings/<task-id>/`` and nowhere else.
   An inventory's prompt ends with where the gate reads this article differently from
   the page (:func:`cut_help.notes`);
3. **the ids** — for an inventory, ``gate/passage_ids.py`` puts each quote on the layer
   and fills ``item``, ``head_words`` and ``span``. Mechanical, and never the model's.
   Before it, a refused start with one right place is moved there (:func:`cut_help.repair`).
   Where it refuses a passage, the others are numbered without that one
   (:func:`number_the_rest`), and the retry hears its reason (:func:`cut_help.unnumbered`)
   where the gate can only say "span None";
4. **the gate** — ``gate/verify_locate.py``, out of tree, by absolute path, as the
   run's own validation call so the watchdog's gate-failure rule and the harvest's
   receipt both see it. **The runner runs it. The worker never did and never could;**
   For an extraction package's cut (``run.json``'s ``work.export_check``), a gate pass
   is followed by **the export check** (:func:`export_refusals`): stage 6b's own rule
   set, which the contributor seals the cut under, run over every passage, so a
   restatement that copies the article past the quote cap comes back to the worker
   like a refusal of the gate instead of leaving a hole in the sealed set;
5. **the retry** — an exit 1 is handed back to the worker as feedback, once per
   ``--max-attempts``. The plan's attempt rules are the caller's: ``--max-attempts 2``
   is one retry, and a task still refused after the last attempt is left unharvested
   and recorded, which is stop rule S7's "carry on". An inventory's retry is shown the
   refused passages and writes those alone, and the runner puts them in the document it
   has (:func:`cut_help.correct`). It writes the whole document again when a refusal
   names no passage, skip or paragraph or the cut has no passage, as any other mode does;
6. **the reviewer** — form only, reading the documents and the gate's own output, which
   the runner leaves in the working directory for it;
7. **the promotion** — a document the gate passed is copied to
   ``<root>/findings/<task-id>/``, which is what the harvest reads. A document the gate
   refused is left where it is: the corpus holds gated documents or it is not a corpus.

``attempts/<task-id>.json`` records every step with its exit, so a shard's history is
on disk and not in a terminal.

    python3 scripts/pipeline/run/task.py --root <root> --task <task-id> \\
        --sources <dir> [--candidates <dir>] [--search <dir>] \\
        [--model <name>] [--max-attempts 2] [--no-reviewer] \\
        [--execute | --worker-command '<cmd>' | --stub-worker '<cmd>']
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
for _candidate in (HERE, PIPELINE, PIPELINE / "gate"):
    if str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import agent as agent_mod  # noqa: E402
import cut_help  # noqa: E402
import vocab  # noqa: E402
import workdir as workdir_mod  # noqa: E402

#: The gate's exit vocabulary, as scripts/pipeline/prompts.py reads it back.
GATE_OK, GATE_REJECTED, GATE_BROKEN = 0, 1, 3
#: How many times a worker is called for one task by default: the first call and one
#: retry, which is what the signed plan's §2 budgets for.
MAX_ATTEMPTS = 2
#: What the feedback turn says, above the gate's own refusal list.
FEEDBACK_HEAD = """
---

## The gate refused your document; this is attempt {attempt} of {total}

The runner ran the gate over what you wrote, out of tree, against this run's own pins.
It refused the document with the problems below, each naming the rule it broke. **Fix
exactly these and write the document again**, to the same path. Change nothing the gate
did not name, and never weaken a judgement to make a refusal go away: a passage honestly
left `unresolved` passes the gate, and a wrong `located` does not stop being wrong. A cut
with no passage, of an article that shows mathematics, is no such honest outcome.

```
{refusals}
```
"""


#: How the runner starts the package's gate code: ``-I`` (no ``PYTHONPATH``, no user site
#: directory, no script directory or current directory on ``sys.path``; each gate file
#: puts its own siblings there) and ``-B`` (no ``__pycache__`` written beside them, which
#: claims mode's root check would otherwise find and refuse on the next run).
GATE_PYTHON = (sys.executable, "-I", "-B")


class TaskProblem(ValueError):
    """A task that cannot be run as asked, named rather than run another way."""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_prompt(path: Path | None) -> str:
    return Path(path).read_text(encoding="utf-8") if path else ""


# ---- the runner's two mechanical steps --------------------------------------------


def run_passage_ids(root: Path, task_id: str) -> dict:
    """Key an inventory's passages from their quotes, before the gate sees them."""
    documents = workdir_mod.documents(root, task_id)
    if not documents:
        return {"ran": False, "why": "the worker left no document"}
    tool = Path(root) / "gate" / "passage_ids.py"
    if not tool.is_file():
        raise TaskProblem(f"the gate directory has no passage_ids.py at {tool}")
    argv = [*GATE_PYTHON, str(tool), "--gate-config", str(root / "gate" / "gate.json"),
            "--write"]
    for path in documents:
        argv += ["--document", str(path)]
    proc = subprocess.run(argv, capture_output=True, text=True, check=False)
    return {"ran": True, "exit": proc.returncode,
            "output": (proc.stdout + proc.stderr)[-4000:]}


def run_gate(root: Path, task_id: str) -> dict:
    """The gate, out of tree, over this task's own documents. The runner's call.

    It goes in as ``--changed-files``, which is the run's **validation** call: that is
    the record the spend watchdog's gate-failure rule counts and the harvest receipt
    reads, and it is what makes rule 7 — "the changed files are this task's own" —
    actually run.
    """
    work = Path(root) / "work" / task_id
    documents = workdir_mod.documents(root, task_id)
    listing = work / "changed-files.txt"
    listing.write_text("".join(
        f"{workdir_mod.FINDINGS}/{task_id}/{path.name}\n" for path in documents),
        encoding="utf-8")
    proc = subprocess.run(
        [*GATE_PYTHON, str(Path(root) / "gate" / "verify_locate.py"),
         "--gate-config", str(Path(root) / "gate" / "gate.json"),
         "--root", str(work), "--changed-files", str(listing),
         "--task-id", task_id],
        capture_output=True, text=True, check=False,
        env={**os.environ, "TEND_TASK_ID": task_id})
    output = (proc.stdout + proc.stderr).strip()
    (work / workdir_mod.GATE_VERDICT).write_text(
        f"$ verify_locate.py --task-id {task_id}\nexit {proc.returncode}\n\n{output}\n",
        encoding="utf-8")
    listing.unlink(missing_ok=True)
    return {"exit": proc.returncode, "ok": proc.returncode == GATE_OK,
            "documents": [path.name for path in documents], "output": output[-8000:]}


#: What the export check prints above its refusals: the gate's own mark, so the worker
#: and the reviewer read it as they read the gate (scripts/pipeline/prompts.py).
EXPORT_REJECTED = ("VALIDATION FAILED: {count} problem(s) — the gate passed the document, and "
                   "the statement set it is sealed into refuses these passages "
                   "(scripts/pipeline/statements.py, the export's rule set)")


def export_check(root: Path) -> bool:
    """Whether the plan asks for the export check (``run.json``'s ``work.export_check``)."""
    path = Path(root) / "run.json"
    try:
        work = json.loads(path.read_text(encoding="utf-8")).get("work") or {}
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(work, dict) and work.get("export_check") is True


def cut_rule(root: Path) -> int:
    """The statement-cut rule this run's own gate holds a cut to (``gate/gate.json``)."""
    config = json.loads((Path(root) / "gate" / "gate.json").read_text(encoding="utf-8"))
    return int(config.get("statement_cut_rule") or 0)


def export_refusals(root: Path, task_id: str, sources: Path) -> list[str]:
    """Every passage of the task's documents that stage 6b would refuse, by name.

    The very function the seal runs (``export_statements.source_statements``), over the
    keyed documents and the source's rendered layer, so a cut that passes here seals
    whole. The gate already holds the cut's rules; what this adds is the statement
    set's own, which the gate does not run on a cut: chiefly a restatement or a
    conjunct that carries more of the article verbatim than the quote cap allows.

    An empty cut is held to the gate's own rule here too: a package published before that
    rule carries a gate without it, and this checkout's code judges the cut either way.
    """
    import export_statements  # noqa: PLC0415 — only a cut sealed as a statement set needs it
    import verify_locate  # noqa: PLC0415 — this checkout's rules, not the package's gate

    out: list[str] = []
    for path in workdir_mod.documents(root, task_id):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            out.append(f"{path.name}: not readable JSON ({exc})")
            continue
        source_id = str((document or {}).get("source_id") or "") \
            if isinstance(document, dict) else ""
        parts = source_id.rsplit("-", 2)
        layer_path = Path(sources) / source_id / "layer.txt"
        if len(parts) != 3 or not parts[1].isdigit() or not layer_path.is_file():
            out.append(f"{path.name}: no rendered layer for source {source_id!r}")
            continue
        if not document.get("passages"):
            empty = verify_locate.empty_cut_problem(document, layer_path.parent)
            if empty:
                out.append(f"{path.name}: {empty}")
            continue
        layer = layer_path.read_text(encoding="utf-8")
        _kept, refused = export_statements.source_statements(
            {"source_id": source_id, "pageid": int(parts[1])},
            [p for p in document.get("passages") or []], layer)
        out.extend(f"{path.name}: {case['item'] or '(no item)'}: {case['reason']}"
                   for case in refused)
    return out


def promote(root: Path, task_id: str) -> list[str]:
    """Copy the gated documents to ``<root>/findings/<task-id>/``, what the harvest reads."""
    target = Path(root) / workdir_mod.FINDINGS / task_id
    target.mkdir(parents=True, exist_ok=True)
    out = []
    for path in workdir_mod.documents(root, task_id):
        shutil.copyfile(path, target / path.name)
        out.append(path.name)
    return out


# ---- an inventory's help -------------------------------------------------------------


def _write_document(path: Path, document: dict) -> None:
    path.write_text(json.dumps(document, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def _inventory(path: Path) -> dict | None:
    """The document at ``path`` when it can be keyed and corrected, else None."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) and all(
        isinstance(document.get(key) or [], list) for key in ("passages", "skips")) else None


def number_the_rest(root: Path, task_id: str, path: Path, document: dict,
                    why: dict[int, str]) -> dict:
    """Key a cut without the passages ``why`` names, which stay in it with no id or span.

    Two equal openings leave every passage of the document without an id, and one whose
    ``until`` is nowhere still ends the passage before it. With them set aside the gate
    judges the others as they are, so that one retry hears of everything that is wrong.
    """
    passages = document["passages"]
    _write_document(path, {**document, "passages": [
        {} if number in why else passage for number, passage in enumerate(passages)]})
    ran = run_passage_ids(root, task_id)
    keyed = json.loads(path.read_text(encoding="utf-8"))
    for number in why:
        keyed["passages"][number] = {key: value for key, value in passages[number].items()
                                     if key not in cut_help.DERIVED}
    _write_document(path, keyed)
    return {"without": sorted(why), **ran}


def take_corrections(path: Path, draft: tuple[Path, str] | None,
                     article: "cut_help.Article | None") -> tuple[str, list[str]]:
    """Put a retry's ``corrections.json`` into the document the gate refused.

    Returns why it could not be applied, or "", and the keys it holds that were ignored.
    The file never stays among the documents, and the document it corrects is the refused
    one, whatever else the call left there.
    """
    ignored: list[str] = []
    if not path.is_file():
        return "", ignored
    text = path.read_text(encoding="utf-8", errors="replace")
    path.unlink()
    if draft is None or article is None:
        return "", ignored
    target, before = draft
    target.write_text(before, encoding="utf-8")
    try:
        corrections = json.loads(text)
        if isinstance(corrections, dict):
            ignored = sorted(set(corrections) - cut_help.CORRECTION_KEYS)
        _write_document(target, cut_help.correct(json.loads(before), corrections, article))
    except ValueError as exc:      # CorrectionProblem, and what is not JSON
        return f"{cut_help.CORRECTIONS} was not applied: {exc}", ignored
    return "", ignored


# ---- the task ----------------------------------------------------------------------


def run_task(*, root: Path, task_id: str, sources: Path, candidates: Path | None = None,
             search: Path | None = None, prompts: Path | None = None,
             model: str | None = None, execute: bool = False,
             worker_command: str = "", reviewer: bool = True,
             max_attempts: int = MAX_ATTEMPTS, timeout: float = 5400.0) -> dict:
    """Run one task end to end and return its record; writes ``attempts/<task>.json``."""
    root = Path(root)
    if max_attempts < 1:
        raise TaskProblem(f"a task is attempted at least once, not {max_attempts} times")
    prompts = Path(prompts) if prompts else root / "prompts"
    mode = str(json.loads((root / "run.json").read_text(encoding="utf-8")).get("mode")
               or "") if (root / "run.json").is_file() else ""

    staged = workdir_mod.stage(root=root, task_id=task_id, sources=Path(sources),
                               candidates=Path(candidates) if candidates else None,
                               search=Path(search) if search else None)
    record: dict = {"schema": "wikilean.pipeline.attempts/1", "task_id": task_id,
                    "mode": mode, "started": _now(), "staged": len(staged["files"]),
                    "attempts": [], "gate": None, "reviewer": None,
                    "promoted": [], "wrote_outside": []}

    checked = mode == vocab.MODE_INVENTORY and export_check(root)
    system = read_prompt(prompts / "worker-system.md")
    base = read_prompt(prompts / "worker.md")
    # an inventory task names one source, which is what a correction corrects
    article = None
    if mode == vocab.MODE_INVENTORY and len(staged["sources"]) == 1:
        article = cut_help.Article(Path(sources) / staged["sources"][0],
                                   cut_rule=cut_rule(root))
        base += cut_help.notes(article)
    corrections = workdir_mod.findings_dir(root, task_id) / cut_help.CORRECTIONS
    corrections.unlink(missing_ok=True)      # an interrupted call's
    draft: tuple[Path, str] | None = None    # the refused document a retry corrects
    gate: dict = {"exit": None, "ok": False, "output": "", "documents": []}
    for attempt in range(1, max_attempts + 1):
        refusals = gate.get("output") or ""
        if attempt == 1:
            prompt = base
        elif draft and article and cut_help.correctable(refusals):
            prompt = base + cut_help.feedback(
                json.loads(draft[1]), article, refusals, attempt=attempt, total=max_attempts,
                directory=staged["findings_dir"])
        else:
            prompt = base + FEEDBACK_HEAD.format(attempt=attempt, total=max_attempts,
                                                 refusals=refusals)
        envelope = agent_mod.call(root=root, task_id=task_id, role="worker",
                                  prompt=prompt, system=system, model=model,
                                  worker_command=worker_command, execute=execute,
                                  timeout=timeout, step=f"attempt{attempt}")
        step: dict = {"attempt": attempt, "at": _now(),
                      "cost_usd": envelope.get("total_cost_usd"),
                      "is_error": bool(envelope.get("is_error"))}
        if agent_mod.usage_limited(envelope):
            step["usage_limit"] = True
        problem, ignored = take_corrections(corrections, draft, article)
        if ignored:
            step["corrections_ignored"] = ignored
        step["documents"] = [p.name for p in workdir_mod.documents(root, task_id)]
        if problem:
            # the refusals still stand, so the next call is shown both
            gate = {"exit": GATE_REJECTED, "ok": False, "documents": step["documents"],
                    "output": f"{problem}\n{refusals}"}
            step["gate"] = {**gate, "output": gate["output"][-2000:]}
            record["attempts"].append(step)
            continue
        if not step["documents"]:
            step["gate"] = {"exit": None, "ok": False,
                            "output": "the worker wrote no document"}
            record["attempts"].append(step)
            gate = step["gate"]
            continue
        only = workdir_mod.documents(root, task_id)[0] if len(step["documents"]) == 1 else None
        why: dict[int, str] = {}
        if mode == vocab.MODE_INVENTORY:
            document = _inventory(only) if only and article else None
            if document and (moved := cut_help.repair(document, article)):
                _write_document(only, document)
                step["starts_moved"] = moved
            step["ids"] = run_passage_ids(root, task_id)
            if document and step["ids"]["exit"]:
                why = cut_help.unnumbered(document, article)
            if why:
                step["ids_again"] = number_the_rest(root, task_id, only, document, why)
        gate = run_gate(root, task_id)
        gate["output"] = cut_help.explained(gate["output"], why)
        if gate["ok"] and checked:
            refused = export_refusals(root, task_id, Path(sources))
            step["export"] = {"ok": not refused, "refused": len(refused)}
            if refused:
                output = "\n".join([EXPORT_REJECTED.format(count=len(refused)),
                                    *(f"  export: {line}" for line in refused)])
                gate = {**gate, "exit": GATE_REJECTED, "ok": False, "output": output}
                (Path(root) / "work" / task_id / workdir_mod.GATE_VERDICT).write_text(
                    f"$ export check --task-id {task_id}\nexit {GATE_REJECTED}\n\n{output}\n",
                    encoding="utf-8")
        step["gate"] = {key: gate[key] for key in ("exit", "ok", "documents")}
        step["gate"]["output"] = gate["output"][-2000:]
        record["attempts"].append(step)
        # a cut with no passage has nothing to correct: its retry writes the whole document
        draft = (only, only.read_text(encoding="utf-8")) \
            if only and article and (_inventory(only) or {}).get("passages") else None
        if gate["ok"] or gate["exit"] == GATE_BROKEN:
            # a broken gate is an infrastructure fault, and a second paid call would
            # buy another document nobody can judge
            break
    record["gate"] = {key: gate.get(key) for key in ("exit", "ok")}
    record["gate"]["output"] = (gate.get("output") or "")[-8000:]

    if reviewer and workdir_mod.documents(root, task_id):
        envelope = agent_mod.call(
            root=root, task_id=task_id, role="reviewer",
            prompt=read_prompt(prompts / "reviewer.md"),
            system=read_prompt(prompts / "reviewer-system.md"), model=model,
            worker_command="", execute=execute, timeout=timeout)
        record["reviewer"] = {"cost_usd": envelope.get("total_cost_usd"),
                              "is_error": bool(envelope.get("is_error")),
                              "verdict_text": str(envelope.get("result") or "")[-4000:]}

    record["wrote_outside"] = workdir_mod.wrote_outside(root, task_id, staged)
    if record["gate"]["ok"]:
        record["promoted"] = promote(root, task_id)
    record["finished"] = _now()
    path = root / "attempts" / f"{task_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return record


def describe(record: dict) -> str:
    gate = record.get("gate") or {}
    return (f"{record['task_id']}: {len(record['attempts'])} attempt(s), gate exit "
            f"{gate.get('exit')}, {len(record['promoted'])} document(s) promoted"
            + (f", WROTE OUTSIDE: {', '.join(record['wrote_outside'])}"
               if record["wrote_outside"] else ""))


# ---- one task as a process of its own (run/side_by_side.py) --------------------------


#: Seconds a stopped task has to close its model call before its process group is killed.
#: The Agent SDK gives ``claude`` 5 s to leave after its stdin closes and 5 s after SIGTERM.
STOP_GRACE = 15.0


def hold_lifeline(grace: float = STOP_GRACE) -> None:
    """Stop this task, and everything it started, once stdin closes.

    ``side_by_side`` runs each task in a process group of its own and holds the other end
    of this process's stdin, writing nothing to it. The pipe closes when that parent asks
    for a stop and when it dies, however it dies (the contributor CLI's ``subprocess.run``
    kills it a quarter of a second after a Ctrl-C), so no task outlives it. A stop is the
    main thread's KeyboardInterrupt, which cancels the model call as Ctrl-C does; what has
    not ended ``grace`` seconds later is killed with the whole group.
    """
    if os.getpgrp() != os.getpid():
        os.setpgid(0, 0)      # killpg below must reach this task's processes and no others
    lifeline = os.dup(0)      # not inherited, so nothing this task starts reads or holds it
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    # a parent started in the background may hand SIGINT down ignored
    signal.signal(signal.SIGINT, signal.default_int_handler)
    main_thread = threading.main_thread().ident

    def watch() -> None:
        try:
            while os.read(lifeline, 1):
                pass
        except OSError:
            pass
        agent_mod.STOPPING.set()
        signal.pthread_kill(main_thread, signal.SIGINT)
        time.sleep(grace)
        os.killpg(0, signal.SIGKILL)

    threading.Thread(target=watch, daemon=True, name="lifeline").start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--task", required=True)
    parser.add_argument("--sources", required=True, type=Path)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--search", type=Path)
    parser.add_argument("--prompts", type=Path)
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    parser.add_argument("--no-reviewer", action="store_true")
    parser.add_argument("--timeout", type=float, default=5400.0)
    parser.add_argument("--worker-command", default="",
                        help="a local command that stands in for the model")
    parser.add_argument("--execute", action="store_true",
                        help="make the real calls; without it nothing is spent")
    parser.add_argument("--lifeline", action="store_true",
                        help="stop the task and all it started when stdin closes "
                             "(run/side_by_side.py passes it)")
    args = parser.parse_args(argv)
    if args.execute and args.worker_command:
        print("task: --execute and --worker-command name two different runs",
              file=sys.stderr)
        return 2
    if args.lifeline:
        hold_lifeline()
    try:
        record = run_task(root=args.root, task_id=args.task, sources=args.sources,
                          candidates=args.candidates, search=args.search,
                          prompts=args.prompts, model=args.model, execute=args.execute,
                          worker_command=args.worker_command,
                          reviewer=not args.no_reviewer,
                          max_attempts=args.max_attempts, timeout=args.timeout)
    except (TaskProblem, workdir_mod.WorkdirProblem, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        if args.lifeline:
            # the call was cancelled and its envelope written; nothing in the group stays
            os.killpg(0, signal.SIGKILL)
        raise
    print(describe(record))
    if record["wrote_outside"]:
        return 3
    return 0 if (record["gate"] or {}).get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
