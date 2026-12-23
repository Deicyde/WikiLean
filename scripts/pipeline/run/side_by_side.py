#!/usr/bin/env python3
"""Stage 10: several tasks of one root at the same time, each a process of its own.

A task is nearly all waiting on one model call, so a package's articles cut side by side
finish in about the time of the longest one. Each task here is ``run/task.py``'s own
command line (``--lifeline``), not a thread: the Agent SDK's event loop, its cancellation
on SIGINT and the runner's lazy imports stay one task to a process, as they always were.

**What two tasks share.** Every path a task writes carries its id (``work/<task>/``,
``usage/<task>.…``, ``attempts/<task>.json``, ``findings/<task>/``) but one: the gate's log,
``gate-log/<run>.jsonl``, to which each gate call appends one line in one ``O_APPEND``
write. Everything about the run as a whole stays in the calling process, one task at a
time as each finishes: ``after_task`` (the claim's renewal), the log, and the harvest.

**Stopping.** Each task leads a process group and holds the read end of a pipe from here
as its stdin (``task.hold_lifeline``). Closing the pipe cancels its model call and ends the
group; so does this process dying, by any signal.

* Ctrl-C, or any error here: every running task is stopped before it is passed on.
* The plan's usage limit (a task refused after a call that said so): no further task
  starts, and those running finish, or meet the limit themselves.
* A task that ends without its record (it could not be staged, it crashed): the same, and
  then TaskProblem, so what the others paid for is recorded and not paid for again.
* ``after_task`` answering false (the claim has ended): no further task starts, and those
  running are stopped, since nothing they finish would be taken.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from typing import Callable, Iterable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import task as task_mod  # noqa: E402

#: The most tasks run at once, whatever is asked for: an extraction package's most articles.
MOST = 6
#: Seconds between looks at the running tasks.
POLL = 0.1
#: How much of what a task printed is passed on, in lines.
SAID_LINES = 40


class _Running:
    """One task's process, the write end of its lifeline and what it prints."""

    def __init__(self, root: Path, task_id: str, options: list[str]):
        self.task_id = task_id
        self.path = Path(root) / "attempts" / f"{task_id}.json"
        self.before = self._written()
        self.said = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            [sys.executable, str(Path(task_mod.__file__).resolve()), "--root", str(root),
             "--task", task_id, *options, "--lifeline"],
            stdin=subprocess.PIPE, stdout=self.said, stderr=subprocess.STDOUT,
            process_group=0)

    def _written(self) -> int | None:
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return None

    def let_go(self) -> None:
        """Close the lifeline: the task cancels its call and ends its group."""
        with suppress(OSError):
            self.process.stdin.close()

    def sweep(self) -> None:
        """Kill whatever is left in the task's group (nothing, after a clean end)."""
        with suppress(OSError):
            os.killpg(self.process.pid, signal.SIGKILL)

    def record(self) -> dict | None:
        """The record this process wrote, or None: an earlier run's is not this one's."""
        if self._written() in (None, self.before):
            return None
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    def output(self) -> list[str]:
        self.said.seek(0)
        text = self.said.read().decode("utf-8", "replace")
        self.said.close()
        return [line for line in text.splitlines() if line.strip()][-SAID_LINES:]


def _stop(running: list[_Running]) -> None:
    """End every running task and wait until each is gone."""
    for one in running:
        one.let_go()
    until = time.monotonic() + task_mod.STOP_GRACE + 5
    for one in running:
        try:
            one.process.wait(timeout=max(0.1, until - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        one.sweep()
        one.process.wait()
        one.said.close()
    running.clear()


def usage_limited(record: dict) -> bool:
    """Whether a task was left refused by a call that said the plan's limit is reached."""
    attempts = record.get("attempts") or [{}]
    return not (record.get("gate") or {}).get("ok") and bool(attempts[-1].get("usage_limit"))


def run_tasks(root: Path, tasks: Iterable[str], options: list[str], *, parallel: int,
              log=print, after_task: Callable[[dict], bool] | None = None) -> dict[str, dict]:
    """Run ``tasks``, at most ``parallel`` at once; ``{task id: record}`` of those that ran.

    ``options`` is the rest of ``run/task.py``'s command line, the same for every task.
    """
    waiting = deque(tasks)
    running: list[_Running] = []
    records: dict[str, dict] = {}
    broken: list[str] = []
    stopped = over = False
    try:
        while running or (waiting and not stopped):
            while waiting and not stopped and len(running) < min(parallel, MOST):
                running.append(_Running(root, waiting.popleft(), options))
                log(f"  {running[-1].task_id}: started ({len(running)} running, "
                    f"{len(waiting)} waiting)")
            ended = [one for one in running if one.process.poll() is not None]
            if not ended:
                time.sleep(POLL)
            for one in ended:
                running.remove(one)
                one.let_go()
                one.sweep()
                record, said = one.record(), one.output()
                if record is None:
                    why = said[-1] if said else "it said nothing"
                    broken.append(f"{one.task_id} ended (exit {one.process.returncode}) "
                                  f"without a record: {why}")
                    log(f"  {broken[-1]}")
                    stopped = True
                    continue
                described = task_mod.describe(record)
                for line in said:
                    if line != described:
                        log(f"    {one.task_id} | {line}")
                log("  " + described)
                records[one.task_id] = record
                if usage_limited(record) and not stopped:
                    stopped = True
                    log(f"  stopped  : Claude says the plan's usage limit is reached; "
                        f"{len(waiting)} task(s) not started, {len(running)} still running")
                if after_task is not None and not over and not after_task(record):
                    over = True
            if over:
                log(f"  stopped  : {len(running)} running task(s) stopped, "
                    f"{len(waiting)} not started")
                break
    finally:
        _stop(running)
    if broken:
        raise task_mod.TaskProblem("; ".join(broken))
    return records
