#!/usr/bin/env python3
"""Tests for cutting a package's articles side by side (``--parallel``, run/side_by_side.py).

Each test runs the contributor's own command, ``run_package.py --claims --stage run
--execute``, in a process of its own, over a synthetic extraction package of up to five
articles and ``test_extract.FakeApi``. The model is a stand-in for the Agent SDK put first
on ``PYTHONPATH``: ``query`` starts a child process, as the real one starts ``claude``, and
that child sleeps, writes the article's cut and answers with a price, or does what the
test's ``plan.json`` says for its article. So the sandbox's options, the event loop, its
cancellation and the process groups are the real ones, and no model is called.

Run: python3 scripts/pipeline/contribute/test_side_by_side.py
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for _path in (str(HERE), str(ROOT / "worker")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import test_extract  # noqa: E402 — the synthetic sourceset, package and claims API

import agent as agent_mod  # noqa: E402
import extract as extract_mod  # noqa: E402
import package as package_mod  # noqa: E402
import run_package  # noqa: E402
import side_by_side  # noqa: E402
import vocab  # noqa: E402
import work as work_mod  # noqa: E402
from wikilean import config as cli_config  # noqa: E402
from wikilean import extract as cli_extract  # noqa: E402
from wikilean import model as cli_model  # noqa: E402

NOUNS = ("sprocket", "flange", "gasket", "bushing", "washer")
LIMIT = "You've hit your session limit · resets 3pm (Europe/London)"

#: The stand-in for the Agent SDK: the option fields the sandbox fills, and a ``query``
#: that starts one child, waits for its answer and ends it when cancelled.
SDK = '''\
import asyncio, dataclasses, json, os, sys, types
from typing import Any

@dataclasses.dataclass
class HookMatcher:
    matcher: Any = None
    hooks: Any = None

@dataclasses.dataclass
class ClaudeAgentOptions:
    model: Any = None
    system_prompt: Any = None
    tools: Any = None
    allowed_tools: Any = None
    disallowed_tools: Any = None
    permission_mode: Any = None
    setting_sources: Any = None
    cwd: Any = None
    max_turns: Any = None
    hooks: Any = None
    strict_mcp_config: Any = None

async def query(*, prompt, options):
    role = "worker" if "Write" in options.tools else "reviewer"
    child = await asyncio.create_subprocess_exec(
        sys.executable, os.environ["FAKE_CLAUDE"], role, cwd=options.cwd,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE)
    try:
        out, _ = await child.communicate()
    finally:
        if child.returncode is None:
            child.terminate()
            await child.wait()
    if child.returncode == 9:
        os._exit(9)
    yield types.SimpleNamespace(**json.loads(out))
'''

#: The stand-in for ``claude``: one line in ``calls.jsonl`` as it starts and one as it ends.
CLAUDE = '''\
import json, os, pathlib, signal, subprocess, sys, time
here = pathlib.Path(__file__).resolve().parent
plan = json.loads((here / "plan.json").read_text())
manifest = json.loads(pathlib.Path("task.json").read_text())
document = manifest["documents"][0]
source = document["source_id"]
role, does = sys.argv[1], plan["does"].get(source, "cut")

def note(event, **more):
    line = {"event": event, "source": source, "role": role, "pid": os.getpid(),
            "at": time.time(), **more}
    with open(here / "calls.jsonl", "a") as handle:
        handle.write(json.dumps(line) + "\\n")

def answer(result, *, error=False, cost=0.25):
    note("end")
    print(json.dumps({"subtype": "success", "is_error": error, "result": result,
                      "total_cost_usd": cost, "usage": {"output_tokens": 0 if error else 7}}))
    sys.exit(0)

if role == "reviewer":
    note("start")
    answer("fine")
if does == "hang":
    # a helper that ignores SIGTERM, as deaf as a process can be
    helper = subprocess.Popen([sys.executable, "-c", "import signal, time\\n"
                               "signal.signal(signal.SIGTERM, signal.SIG_IGN)\\n"
                               "signal.signal(signal.SIGINT, signal.SIG_IGN)\\ntime.sleep(300)"],
                              stdout=subprocess.DEVNULL)
    note("start", helper=helper.pid, runner=os.getppid())
    time.sleep(300)
note("start", token="WIKILEAN_AGENT_TOKEN" in os.environ, runner=os.getppid())
if does == "limit":
    answer(plan["limit"], error=True, cost=0)
time.sleep(plan["seconds"] * plan["slow"].get(source, 1))
if does == "crash":
    sys.exit(9)
passages = [] if does == "refused" else plan["cuts"][source]
pathlib.Path("findings", manifest["task_id"], source + ".json").write_text(json.dumps({
    "schema": plan["schema"], "mode": "locate-inventory", "run_id": manifest["run_id"],
    "task_id": manifest["task_id"], "source_id": source,
    "source_sha": document["source_sha"], "layer_sha256": document["layer_sha256"],
    "renderer": document["renderer"] if does != "refused" else "another", "passages": passages,
    "skips": [], "notes": "a stub"}, sort_keys=True))
answer("done")
'''

#: ``run_package.py --claims`` with the claims API stood in for, as ClaimedCase patches it.
DRIVER = '''\
import json, pathlib, sys
at = json.loads(sys.argv[1])
sys.path.insert(0, at["here"])
import test_extract, claims, run_package
api = test_extract.FakeApi(pathlib.Path(at["envelope"]).read_bytes())
api.claim = api.describe()
claims.transport = lambda: api
claims.CHECKOUT = pathlib.Path(at["checkout"])
if at["ends"]:                         # the claim ends at the first renewal after a task
    claims.RENEW_EVERY = 0
    call, seen = api.call, []
    def ending(base, path, token, payload=None):
        if path.endswith("/renew"):
            seen.append(path)
            if len(seen) > 1:
                raise api.Refusal(409, "claim_expired", "the claim has ended")
        return call(base, path, token, payload)
    api.call = ending
sys.exit(run_package.main(["--claims", "--workdir", at["workdir"], "--stage", "run",
                           "--execute", *at["argv"]]))
'''


def alive(pid: int) -> bool:
    """Whether a process is there and is not a zombie."""
    shown = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(shown.stdout.strip()) and not shown.stdout.strip().startswith("Z")


def quote(exact: str, section: str | None, kind: str, statement: str) -> dict:
    return {"quote": {"exact": exact, "prefix": "", "suffix": ""},
            "section": [section] if section else [], "fragment": section,
            "passage_kind": kind, "prominence": "central" if section else "subject",
            "scope": "formal_math", "statement": statement, "concept": None,
            "finder": "model" if section else "bold_definition"}


class SideBySide(test_extract.ClaimedCase):
    ARTICLES = 4

    def setUp(self):
        articles, self.cuts = {}, {}
        for number, noun in enumerate(NOUNS[:self.ARTICLES], start=1):
            articles[(number, 100 + number)] = (
                f'<div class="mw-parser-output">\n<p>A <b>{noun}</b> is a rim that holds a '
                'wheel in place.</p>\n<h2><span class="mw-headline" id="Uses">Uses</span></h2>\n'
                f'<p>Every {noun} fits exactly one wheel.</p>\n</div>')
            self.cuts[test_extract.sid(number, 100 + number)] = [
                quote(f"A {noun} is a rim", None, "definition", f"Rims for wheels: the {noun}."),
                quote(f"Every {noun} fits exactly one wheel.", "Uses", "theorem",
                      f"One wheel, and no other, goes with each {noun}.")]
        patcher = patch.object(test_extract, "ARTICLES", articles)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        self.fake = self.tmp / "fake"
        (self.fake / "claude_agent_sdk").mkdir(parents=True)
        (self.fake / "claude_agent_sdk" / "__init__.py").write_text(SDK, encoding="utf-8")
        (self.fake / "claude.py").write_text(CLAUDE, encoding="utf-8")
        self.driver = self.tmp / "driver.py"
        self.driver.write_text(DRIVER, encoding="utf-8")
        code, _out, err = self.main("--stage", "claim", "--mode", "extract", "--execute")
        self.assertEqual(code, 0, err)
        self.plan()

    # ---- the run -----------------------------------------------------------------------

    def plan(self, seconds: float = 0.4, slow: dict | None = None, **does: str) -> None:
        """What each article's call does, by number: ``a2="limit"``; a cut otherwise."""
        (self.fake / "plan.json").write_text(json.dumps({
            "seconds": seconds, "cuts": self.cuts, "schema": vocab.DOCUMENT_SCHEMA,
            "limit": LIMIT, "slow": {self.source(n): by for n, by in (slow or {}).items()},
            "does": {self.source(int(key[1:])): what for key, what in does.items()}}),
            encoding="utf-8")

    def source(self, number: int) -> str:
        return test_extract.sid(number, 100 + number)

    def start(self, *argv: str, workdir: Path | None = None, ends: bool = False):
        environ = {**os.environ, "PYTHONPATH": str(self.fake), "PYTHONUNBUFFERED": "1",
                   "FAKE_CLAUDE": str(self.fake / "claude.py"),
                   "WIKILEAN_AGENT_TOKEN": test_extract.TOKEN}
        at = {"here": str(HERE), "envelope": str(self.path), "checkout": str(self.checkout),
              "workdir": str(workdir or self.workdir), "argv": argv, "ends": ends}
        process = subprocess.Popen([sys.executable, str(self.driver), json.dumps(at)],
                                   env=environ, text=True, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self._end, process)
        return process

    @staticmethod
    def _end(process) -> None:
        if process.poll() is None:
            process.kill()
        process.communicate()

    def run_stage(self, *argv: str, **kwargs) -> tuple[int, str, str]:
        process = self.start(*argv, **kwargs)
        out, err = process.communicate(timeout=120)
        return process.returncode, out, err

    def calls(self, event: str = "start", role: str = "worker") -> list[dict]:
        path = self.fake / "calls.jsonl"
        lines = path.read_text().splitlines() if path.is_file() else []
        return [row for row in map(json.loads, lines)
                if row["event"] == event and row["role"] == role]

    def called(self) -> list[str]:
        return [row["source"] for row in self.calls()]

    def forget(self) -> None:
        (self.fake / "calls.jsonl").unlink(missing_ok=True)

    def most_at_once(self) -> int:
        moments = [(row["at"], 1) for row in self.calls()] \
            + [(row["at"], -1) for row in self.calls("end")]
        now = most = 0
        for _at, change in sorted(moments):
            now += change
            most = max(most, now)
        return most

    def wait_for(self, count: int) -> list[dict]:
        until = time.monotonic() + 30
        while len(self.calls()) < count:
            self.assertLess(time.monotonic(), until, "the calls did not start")
            time.sleep(0.05)
        return self.calls()

    def envelopes(self, role: str = "worker") -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for path in sorted((self.workdir / "root" / "usage").glob(f"*.{role}.*.json")):
            value = json.loads(path.read_text())
            if not value.get("dry_run"):
                out.setdefault(value["task_id"][len("inv-"):], []).append(value)
        return out

    def assert_gone(self, calls: list[dict], within: float) -> None:
        pids = {row[key] for row in calls for key in ("pid", "helper", "runner") if key in row}
        until = time.monotonic() + within
        while (left := {pid for pid in pids if alive(pid)}) and time.monotonic() < until:
            time.sleep(0.1)
        self.assertEqual(left, set(), "processes outlived the run")


class RunTests(SideBySide):
    def test_it_is_faster_and_the_result_is_the_same(self):
        self.plan(seconds=1.5)
        took, held, order = {}, {}, {}
        for parallel in (1, 2, 4):
            workdir = self.tmp / f"w{parallel}"
            with patch.object(self, "workdir", workdir):
                code, _out, err = self.main("--stage", "claim", "--mode", "extract", "--execute")
                self.assertEqual(code, 0, err)
                self.forget()
                began = time.monotonic()
                code, out, err = self.run_stage(*(["--parallel", str(parallel)]
                                                  if parallel > 1 else []))
                took[parallel] = time.monotonic() - began
                self.assertEqual(code, 0, out + err)
                self.assertEqual(self.most_at_once(), parallel)
                self.assertFalse(any(row["token"] for row in self.calls()))
                self.assertEqual({k: len(v) for k, v in self.envelopes().items()},
                                 {self.source(n): 1 for n in range(1, 5)})
                root = workdir / "root"
                held[parallel] = {path.name: path.read_bytes() for path
                                  in sorted((root / "findings").glob("*/*.json"))}
                receipt = json.loads((workdir / "corpus" / "ext-t-1" / "RECEIPT.json").read_text())
                self.assertTrue(receipt["complete"])
                order[parallel] = receipt["actual"]
                self.assertEqual(cli_extract.spend(workdir)["usd"], 2.0)   # 4 cuts, 4 reviews
                code, out, err = self.seal()
                self.assertEqual(code, 0, out + err)
        self.assertEqual(held[1], held[2])
        self.assertEqual(held[1], held[4])
        self.assertEqual(order[1], order[4])
        print("\n  4 articles, 1.5 s a call: "
              + ", ".join(f"{n} at once {s:.1f} s" for n, s in took.items()), file=sys.stderr)
        self.assertLess(took[4], took[2])
        self.assertLess(took[4], 0.6 * took[1])

    def test_one_article_refused_leaves_the_others_and_is_all_the_next_run_pays_for(self):
        self.plan(a2="refused")
        code, out, err = self.run_stage("--parallel", "4")
        self.assertEqual(code, run_package.EXIT_UNFINISHED, out + err)
        self.assertIn("refused the cut of 1 article(s)", err)
        self.assertEqual(sorted(self.called()),
                         sorted([*(self.source(n) for n in (1, 3, 4)), *[self.source(2)] * 2]))
        # the gate's log took every call's line whole
        log = (self.workdir / "root" / "gate-log" / "ext-t-1.jsonl").read_text().splitlines()
        self.assertEqual(len([json.loads(line) for line in log]), 5)
        self.forget()
        self.plan()
        code, out, err = self.run_stage("--parallel", "4")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.called(), [self.source(2)])
        self.assertEqual(out.count("finished by an earlier run"), 3)
        code, out, err = self.seal()
        self.assertEqual(code, 0, out + err)

    def test_a_task_that_dies_is_named_once_the_others_are_recorded(self):
        self.plan(a1="crash", slow={2: 3})
        code, out, err = self.run_stage("--parallel", "2")
        self.assertEqual(code, 2, out + err)
        self.assertIn(f"inv-{self.source(1)} ended (exit 9) without a record", err)
        self.assertEqual(sorted(self.called()), [self.source(1), self.source(2)])
        self.forget()
        self.plan()
        code, out, err = self.run_stage("--parallel", "4")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn(self.source(2), self.called())

    def test_a_claim_that_ends_stops_what_is_running(self):
        self.plan(a2="hang", a3="hang")
        code, out, err = self.run_stage("--parallel", "3", ends=True)
        self.assertEqual(code, 0, out + err)
        self.assertIn("2 running task(s) stopped, 1 not started", out)
        self.assertNotIn(self.source(4), self.called())
        self.assert_gone(self.calls(), within=1)


class LimitTests(SideBySide):
    ARTICLES = 5

    def test_a_usage_limit_starts_nothing_more_and_the_next_run_carries_on(self):
        since = time.time()
        self.plan(a2="limit", slow={1: 5})
        code, out, err = self.run_stage("--parallel", "2")
        self.assertEqual(code, run_package.EXIT_UNFINISHED, out + err)
        self.assertIn("usage limit is reached; 3 task(s) not started, 1 still running", out)
        # the running one finished, and was paid for once; nothing else was started
        self.assertEqual(set(self.called()), {self.source(1), self.source(2)})
        self.assertIn(f"inv-{self.source(1)}: 1 attempt(s), gate exit 0", out)
        # the CLI reads the same envelopes: it keeps the claim and says when to come back
        self.assertEqual(cli_extract.usage_limit_in(self.workdir, since), "3pm (Europe/London)")
        self.forget()
        self.plan()
        code, out, err = self.run_stage("--parallel", "2")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sorted(self.called()), [self.source(n) for n in (2, 3, 4, 5)])


class StopTests(SideBySide):
    def interrupted(self, stop) -> None:
        """Article 1 finishes; 2 to 4 hang, and are running when ``stop`` ends the run."""
        self.plan(a2="hang", a3="hang", a4="hang")
        process = self.start("--parallel", "3")
        calls = self.wait_for(4)
        self.assertTrue(all(alive(row["helper"]) for row in calls if "helper" in row))
        began = time.monotonic()
        stop(process)
        process.communicate(timeout=60)
        self.assertNotEqual(process.returncode, 0)
        self.assert_gone(calls, within=5)
        self.assertLess(time.monotonic() - began, 10)
        # a call stopped part-way left its seconds, and the finished article its price
        spent = self.envelopes()
        self.assertEqual(spent[self.source(1)][0]["total_cost_usd"], 0.25)
        for number in (2, 3, 4):
            self.assertIn("interrupted", spent[self.source(number)][0]["agent_call"]["why"])
        self.forget()
        self.plan()
        code, out, err = self.run_stage("--parallel", "3")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sorted(self.called()), [self.source(n) for n in (2, 3, 4)])

    def test_ctrl_c_ends_every_call_and_the_next_run_pays_only_for_those(self):
        self.interrupted(lambda process: process.send_signal(signal.SIGINT))

    def test_a_killed_runner_takes_its_calls_with_it(self):
        """What the CLI's subprocess.run does to this command 0.25 s after a Ctrl-C."""
        self.interrupted(lambda process: process.kill())

    def test_one_at_a_time_an_interrupted_call_leaves_its_seconds_too(self):
        self.plan(a1="hang")
        process = self.start()
        calls = self.wait_for(1)
        process.send_signal(signal.SIGINT)
        process.wait(timeout=60)
        # one at a time there is no group to end, so the deaf helper is this test's to kill
        os.kill(calls[0]["helper"], signal.SIGKILL)
        self.assertIn("interrupted", self.envelopes()[self.source(1)][0]["agent_call"]["why"])


class SettingTests(unittest.TestCase):
    def test_the_runner_and_the_cli_agree(self):
        self.assertEqual(agent_mod.USAGE_LIMIT.pattern, cli_model._LIMIT.pattern)
        self.assertEqual(side_by_side.MOST, cli_config.MAX_PARALLEL)
        self.assertIn('"--parallel"', (HERE / "run_package.py").read_text(encoding="utf-8"))

    def test_only_an_extraction_package_runs_side_by_side(self):
        for mode, parallel in ((extract_mod.MODE, 4), (vocab.MODE_LOCATE, 1)):
            with self.subTest(mode=mode), \
                    patch.object(package_mod, "read", return_value={"mode": mode, "tasks": []}), \
                    patch.object(work_mod, "run_middle") as ran:
                run_package.run_stage(repo=Path("r"), workdir=Path("w"), package="p", parallel=4,
                                      log=lambda _line: None)
                self.assertEqual(ran.call_args.kwargs["parallel"], parallel)

    def test_the_flag_is_held_to_its_range(self):
        for value in ("0", "7"):
            with self.subTest(value=value), self.assertRaises(SystemExit), \
                    patch.object(sys, "stderr"):
                run_package.main(["--claims", "--workdir", "w", "--parallel", value])


if __name__ == "__main__":
    unittest.main(verbosity=2)
