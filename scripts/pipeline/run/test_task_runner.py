#!/usr/bin/env python3
"""Stage 10: the runner — a stub worker runs a synthetic task through gate and harvest.

**No model is called.** The worker here is a local script that stands in for one, and
it is not an ordinary script: every file it touches goes through :class:`StubWorker`,
which applies the sandbox's own rules — ``site/agent_sandbox.tool_decision`` for a
write, and the ``dontAsk`` working-directory scoping for a read — and raises
:class:`Refused` on anything they deny. So a test that says "the worker read its
manifest" means a worker with Read, Grep, Glob and Write could have, and a test that
says "it was refused" means the sandbox refuses it.

What is held:

* a stub worker with only those four tools runs a synthetic task **end to end**: the
  staged directory, the document, the passage ids, the gate, the reviewer, the
  promotion, the harvest and its receipt;
* **the runner runs the gate**, not the worker: the gate log holds the run's
  validation call, and the worker never had a shell to run one with;
* a worker reading or writing **outside its directory is refused**, by path, by
  ``..``, and through a symlink planted in the staged material;
* a document the gate refuses is handed back with the refusals and retried, and after
  the last attempt it is **not promoted** — the corpus holds gated documents only;
* a file that appears in the working directory outside the staged set and the findings
  directory is reported, so a boundary that stopped holding would be noticed.

Run: python3 scripts/pipeline/run/test_task_runner.py
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
REPO = PIPELINE.parents[1]
for _candidate in (HERE, PIPELINE, PIPELINE / "gate", REPO / "site"):
    if str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import agent_sandbox  # noqa: E402 — site/agent_sandbox.py
import cut_help  # noqa: E402
import harvest as harvest_mod  # noqa: E402
import task as task_mod  # noqa: E402
import test_gate as fixture  # noqa: E402 — scripts/pipeline/gate/test_gate.py
import test_run as run_fixture  # noqa: E402
import vocab  # noqa: E402
import workdir as workdir_mod  # noqa: E402


class Refused(PermissionError):
    """What the sandbox does to a tool call it will not make."""


class StubWorker:
    """A worker with Read, Grep, Glob and Write, and the sandbox's limits on each.

    This is the contract an SDK worker runs under, in a form a test can drive:

    * **Read, Grep, Glob** are pre-approved inside ``cwd`` and nowhere else — that is
      what ``permission_mode="dontAsk"`` buys, and ``site/test_agent_sandbox.py`` pins
      the options that ask for it;
    * **Write** goes through :func:`agent_sandbox.tool_decision`, the same function the
      PreToolUse hook calls, against the same ``write_dir``.

    There is no fifth method on purpose: a worker has no shell.
    """

    TOOLS = ("Read", "Grep", "Glob", "Write")

    def __init__(self, cwd: Path, write_dir: Path):
        self.cwd = Path(cwd).resolve()
        self.write_dir = Path(write_dir).resolve()

    def _readable(self, path: Path) -> Path:
        target = Path(path)
        if not target.is_absolute():
            target = self.cwd / target
        resolved = target.resolve()
        if not (resolved == self.cwd or self.cwd in resolved.parents):
            raise Refused(f"Read({path}) is outside the working directory {self.cwd}")
        return resolved

    def read(self, path) -> str:
        return self._readable(path).read_text(encoding="utf-8")

    def glob(self, pattern: str) -> list[str]:
        return sorted(str(p.relative_to(self.cwd))
                      for p in self.cwd.glob(pattern)
                      if p.is_file() and self._ok(p))

    def grep(self, pattern: str, path) -> list[str]:
        rx = re.compile(pattern)
        return [line for line in self.read(path).splitlines() if rx.search(line)]

    def write(self, path, content: str) -> None:
        decision, why = agent_sandbox.tool_decision(
            "Write", {"file_path": str(path), "content": content},
            write_dir=self.write_dir, tools=self.TOOLS)
        if decision != agent_sandbox.ALLOW:
            raise Refused(f"Write({path}): {why}")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def _ok(self, path: Path) -> bool:
        try:
            self._readable(path)
        except Refused:
            return False
        return True


#: The stub worker as a command the runner calls, the way a contributor's own would be.
#: It uses the four methods above and nothing else, so what it can do is what a
#: sandboxed worker can do.
STUB_SOURCE = """\
import json, sys
sys.path[:0] = {paths!r}
import test_task_runner as suite

worker = suite.StubWorker({cwd!r}, {write_dir!r})
manifest = json.loads(worker.read("task.json"))
source_id = manifest["documents"][0]["source_id"]
# the worker reads the article the way its prompt says to, out of its own directory
worker.read("sources/%s/text.txt" % source_id)
worker.read("sources/%s/layer.txt" % source_id)
document = json.loads({document!r})
worker.write(worker.write_dir / ("%s.json" % source_id), json.dumps(document, sort_keys=True))
"""


def _plan(root: Path, workspace, **kw) -> str:
    planned = workspace.plan(root, per_task=8, render_prompts=True, **kw)
    return planned["tasks"][0]["task_id"]


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.ws = run_fixture.Workspace(self.dir / "ws")
        self.root = self.dir / "run"
        self.task = _plan(self.root, self.ws)
        self.work = self.root / "work" / self.task
        self.findings = workdir_mod.findings_dir(self.root, self.task)

    # -- the stub worker ---------------------------------------------------------

    def stub(self) -> StubWorker:
        return StubWorker(self.work, self.findings)

    def document(self, *, good: bool = True) -> dict:
        document = fixture.good_locate_document()
        document["run_id"] = fixture.RUN
        document["task_id"] = self.task
        handed = {p["item"] for p in json.loads(
            (self.root / "tasks" / f"{self.task}.json").read_text()
        )["documents"][0]["passages"]}
        document["passages"] = [p for p in document["passages"] if p["item"] in handed]
        if not good:
            document["source_sha"] = "0" * 64      # rule 1: not the pinned source
        return document

    def command(self, *, good: bool = True) -> str:
        script = self.dir / f"stub-worker-{'good' if good else 'bad'}.py"
        script.write_text(STUB_SOURCE.format(
            paths=[str(HERE), str(PIPELINE), str(PIPELINE / "gate"), str(REPO / "site")],
            cwd=str(self.work), write_dir=str(self.findings),
            document=json.dumps(self.document(good=good))), encoding="utf-8")
        return f"{sys.executable} {script}"

    # -- end to end ---------------------------------------------------------------

    def test_a_stub_worker_runs_a_synthetic_task_through_gate_and_harvest(self):
        record = task_mod.run_task(root=self.root, task_id=self.task,
                                   sources=self.ws.sources, candidates=self.ws.candidates,
                                   worker_command=self.command(), reviewer=False)
        self.assertEqual(len(record["attempts"]), 1, record)
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        self.assertEqual(record["gate"]["exit"], task_mod.GATE_OK)
        self.assertEqual(record["promoted"], [f"{fixture.SOURCE}.json"])
        self.assertEqual(record["wrote_outside"], [])

        # the harvest reads from where the gated documents are, and reconciles
        receipt = harvest_mod.harvest(
            run_id=fixture.RUN, source=self.root / workdir_mod.FINDINGS,
            dest=self.dir / "corpus" / fixture.RUN, usage=self.root / "usage",
            gate_log=self.root / "gate-log" / f"{fixture.RUN}.jsonl",
            run_config=json.loads((self.root / "run.json").read_text()))
        self.assertTrue(receipt["complete"], harvest_mod.describe(receipt))
        self.assertEqual(receipt["actual"]["count"], 1)
        self.assertEqual(sorted(receipt["manifest"]),
                         [f"{self.task}/{fixture.SOURCE}.json"])

    def test_the_runner_ran_the_gate_and_the_worker_had_no_way_to(self):
        task_mod.run_task(root=self.root, task_id=self.task, sources=self.ws.sources,
                          candidates=self.ws.candidates,
                          worker_command=self.command(), reviewer=False)
        log = (self.root / "gate-log" / f"{fixture.RUN}.jsonl").read_text(encoding="utf-8")
        calls = [json.loads(line) for line in log.splitlines() if line.strip()]
        self.assertEqual(len(calls), 1, calls)
        # a validation call: what the watchdog's gate-failure rule and the harvest
        # receipt both count, and what rule 7 runs on
        self.assertTrue(calls[0]["changed_files"])
        self.assertFalse(calls[0]["pre_merge"])
        self.assertEqual(calls[0]["task_id"], self.task)
        self.assertTrue(calls[0]["ok"])
        self.assertFalse(hasattr(self.stub(), "bash"))
        self.assertEqual(StubWorker.TOOLS, ("Read", "Grep", "Glob", "Write"))

    def test_the_gates_own_output_is_left_for_the_reviewer_to_read(self):
        task_mod.run_task(root=self.root, task_id=self.task, sources=self.ws.sources,
                          candidates=self.ws.candidates,
                          worker_command=self.command(), reviewer=False)
        verdict = (self.work / workdir_mod.GATE_VERDICT).read_text(encoding="utf-8")
        self.assertIn("exit 0", verdict)
        self.assertIn("PASS", verdict)
        self.assertEqual(self.stub().read(workdir_mod.GATE_VERDICT), verdict)

    # -- the boundary ---------------------------------------------------------------

    def test_a_worker_reading_outside_its_directory_is_refused(self):
        worker = self.stub()
        self.assertTrue(worker.read("task.json"))
        for path in (str(self.root / "run.json"),
                     str(self.root / "gate" / "gate.json"),
                     str(self.ws.sources / fixture.SOURCE / "layer.txt"),
                     "../../run.json", "../../../ws/universe.json", "/etc/hostname"):
            with self.assertRaises(Refused, msg=path):
                worker.read(path)

    def test_a_worker_writing_outside_its_directory_is_refused(self):
        worker = self.stub()
        worker.write(worker.write_dir / "ok.json", "{}")
        self.assertTrue((self.findings / "ok.json").is_file())
        for path in (str(self.root / "planted.json"),
                     str(self.work / "task.json"),
                     str(self.dir / "planted.json"),
                     "../../task.json", "../../../planted.json"):
            with self.assertRaises(Refused, msg=path):
                worker.write(path, "{}")
        self.assertFalse((self.root / "planted.json").exists())
        self.assertFalse((self.dir / "planted.json").exists())
        self.assertEqual(json.loads((self.work / "task.json").read_text())["task_id"],
                         self.task)

    def test_a_symlink_in_the_staged_material_carries_no_write_out(self):
        link = self.findings / "escape.json"
        link.symlink_to(self.dir / "planted.json")
        with self.assertRaises(Refused):
            self.stub().write(str(link), "{}")
        self.assertFalse((self.dir / "planted.json").exists())

    def test_a_file_outside_the_staged_set_is_reported(self):
        staged = json.loads((self.work / workdir_mod.STAGED_NAME).read_text())
        self.assertEqual(workdir_mod.wrote_outside(self.root, self.task, staged), [])
        (self.work / "stray.txt").write_text("x", encoding="utf-8")
        self.assertEqual(workdir_mod.wrote_outside(self.root, self.task, staged),
                         ["stray.txt"])

    # -- the retry ---------------------------------------------------------------

    def test_a_refused_document_is_retried_with_the_gates_own_refusals(self):
        record = task_mod.run_task(root=self.root, task_id=self.task,
                                   sources=self.ws.sources,
                                   candidates=self.ws.candidates,
                                   worker_command=self.command(good=False),
                                   reviewer=False, max_attempts=2)
        self.assertEqual(len(record["attempts"]), 2)
        for attempt in record["attempts"]:
            self.assertEqual(attempt["gate"]["exit"], task_mod.GATE_REJECTED)
            self.assertIn("VALIDATION FAILED", attempt["gate"]["output"])
        # and what the second call was told
        prompt = task_mod.FEEDBACK_HEAD.format(attempt=2, total=2,
                                               refusals=record["gate"]["output"])
        self.assertIn("attempt 2 of 2", prompt)
        self.assertIn("rule 1", prompt)

    def test_a_document_the_gate_refused_is_never_promoted(self):
        record = task_mod.run_task(root=self.root, task_id=self.task,
                                   sources=self.ws.sources,
                                   candidates=self.ws.candidates,
                                   worker_command=self.command(good=False),
                                   reviewer=False, max_attempts=1)
        self.assertFalse(record["gate"]["ok"])
        self.assertEqual(record["promoted"], [])
        self.assertFalse((self.root / workdir_mod.FINDINGS / self.task).exists())
        # the worker's own document is still on disk, where a person can read it
        self.assertTrue((self.findings / f"{fixture.SOURCE}.json").is_file())

    def test_a_worker_that_writes_nothing_is_recorded_and_not_gated(self):
        record = task_mod.run_task(root=self.root, task_id=self.task,
                                   sources=self.ws.sources,
                                   candidates=self.ws.candidates,
                                   worker_command=f"{sys.executable} -c pass",
                                   reviewer=False, max_attempts=2)
        self.assertEqual(len(record["attempts"]), 2)
        self.assertFalse(record["gate"]["ok"])
        self.assertEqual(record["promoted"], [])
        self.assertIn("no document", record["gate"]["output"])

    # -- the attempt record --------------------------------------------------------

    def test_the_runner_writes_what_it_did(self):
        task_mod.run_task(root=self.root, task_id=self.task, sources=self.ws.sources,
                          candidates=self.ws.candidates,
                          worker_command=self.command(), reviewer=False)
        record = json.loads(
            (self.root / "attempts" / f"{self.task}.json").read_text(encoding="utf-8"))
        self.assertEqual(record["task_id"], self.task)
        self.assertEqual(record["mode"], vocab.MODE_LOCATE)
        self.assertGreater(record["staged"], 5)
        self.assertTrue(record["gate"]["ok"])


#: The inventory stub: it writes the quotes and **not** ``item``, ``head_words`` or
#: ``span``, exactly as the rewritten prompt tells a worker to. If the runner did not
#: key the passages before the gate, every one of them would be refused by rule 2.
INVENTORY_STUB = """\
import json, sys
sys.path[:0] = {paths!r}
import test_task_runner as suite

worker = suite.StubWorker({cwd!r}, {write_dir!r})
manifest = json.loads(worker.read("task.json"))
source_id = manifest["documents"][0]["source_id"]
worker.read("sources/%s/text.txt" % source_id)
document = json.loads({document!r})
worker.write(worker.write_dir / ("%s.json" % source_id), json.dumps(document, sort_keys=True))
"""


def _page(rows: tuple) -> tuple[str, list[dict]]:
    """The layer and the paragraphs of ``(block, section, text)`` rows: a text that starts with
    "~" follows the last with no space, and one with no block, a caption, is no paragraph."""
    layer, blocks = "", []
    for kind, section, text in rows:
        layer += "" if text.startswith("~") or not layer else " "
        text = text.lstrip("~")
        if kind:
            blocks.append({"block": kind, "section": [section], "math": False,
                           "span": [len(layer), len(layer) + len(text)]})
        layer += text
    return layer, blocks


class CutHelpTests(unittest.TestCase):
    """``cut_help``: the gate's reading of a page, on the shapes real first cuts tripped on."""

    PAGE = (
        ("p", "Widgets", "A widget is round. (Every round widget is \u2060sprocketed\u2060.)"),
        ("li", "Widgets", "Set theory Every widget has a core."),
        ("p", "Widgets", "As W is finite, its core is round, and it is unique."),
        ("p", "Widgets", "A gadget is a widget such that"),
        ("li", "Widgets", "It has a core."),
        ("p", "Widgets", "The width of W is then"),
        ("dd", "Widgets", "w = 2 r."),
        ("p", "Widgets", "The size of W is s."),
        ("p", "Widgets", "~The core of W is small."),
        ("p", "References", "Smith, J.: Widgets and cores"),
        ("p", "References", "A second book of widgets"),
    )

    def setUp(self):
        layer, blocks = _page(self.PAGE)
        inner = layer.index("Every widget")       # the item's own nested item
        blocks.insert(2, {**blocks[1], "span": [inner, blocks[1]["span"][1]]})
        self.article = self.rendered(layer, blocks)

    def rendered(self, layer: str, blocks: list[dict], cut_rule: int = 4) -> cut_help.Article:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in (("layer.txt", layer), ("paragraphs.json", json.dumps(blocks)),
                            ("formulas.json", "[]")):
            (Path(tmp.name) / name).write_text(value, encoding="utf-8")
        return cut_help.Article(Path(tmp.name), cut_rule=cut_rule)

    def moved(self, *quotes: str) -> list[str]:
        document = {"passages": [{"quote": {"exact": q, "prefix": "", "suffix": ""}}
                                 for q in quotes]}
        cut_help.repair(document, self.article)
        return [p["quote"]["exact"] for p in document["passages"]]

    def test_a_start_with_one_right_place_is_moved_there(self):
        self.assertEqual(self.moved("Every round", "sprocketed", "Every widget has"),
                         ["(Every round", "\u2060sprocketed", "Set theory Every widget has"])

    def test_a_start_that_is_a_judgement_or_allowed_is_left(self):
        for quotes in (["A widget is"], ["its core is round"], ["it is unique"],
                       ["The core of W"], ["no such words"], ["Set theory", "Every widget has"]):
            self.assertEqual(self.moved(*quotes), quotes)

    def test_the_notes_name_what_the_gate_refuses_and_the_page_does_not_show(self):
        starts = [self.article.layer[at:][:12] for at, _ in
                  cut_help.refused_starts(self.article)]
        self.assertEqual(starts, ["Every widget", "The core of "])
        runs = [(self.article.layer[a:b], self.article.layer[c:d])
                for a, b, c, d in cut_help.refused_runs(self.article)]
        self.assertEqual([("A gadget is a widget such that", "It has a core."),
                          ("The width of W is then", "w = 2 r.")], runs)
        text = cut_help.notes(self.article)
        # a sentence and its display are one statement; a list or a paragraph states its own
        shown, own = (text.split(head)[1].split("**")[0] for head in
                      (cut_help.NOTES_DISPLAYS, cut_help.NOTES_ENDS))
        self.assertEqual(shown.strip(), '- "The width of W is then" | "w = 2 r."')
        self.assertEqual(own.strip(), '- "A gadget is a widget such that" | "It has a core."')
        self.assertIn('- "Every widget has a core. As W', text)
        self.assertIn('…" goes on from "Set theory"\n', text)
        # the span is what a skip needs, and what rule 8's refusal names
        core = self.article.layer.index("The core of W")
        self.assertIn(f'- [{core}, {core + 23}] "The core of W is small.',
                      text.split("no space before")[1])
        self.assertNotIn("second book", text)

    def test_from_cut_rule_5_the_notes_offer_what_rule_4_refused_for_a_missing_space(self):
        page = _page((*self.PAGE, ("p", "References", "~A third book, out of print now.")))
        article = self.rendered(*page, cut_rule=5)
        self.assertEqual(cut_help.refused_starts(article), [])
        text = cut_help.notes(article)
        self.assertTrue(text.startswith(cut_help.NOTES_STUCK))
        offered = text[len(cut_help.NOTES_STUCK):].split("\n---")[0]
        self.assertEqual(offered, '- "The core of W is small."\n')
        self.assertNotIn(cut_help.NOTES_GLUED, text)
        # rule 4 refuses the same start, and its notes say so instead
        before = cut_help.notes(self.rendered(*page))
        self.assertNotIn(cut_help.NOTES_STUCK, before)
        self.assertIn(cut_help.NOTES_GLUED, before)

    def test_the_starts_offered_at_cut_rule_5_are_those_that_open_a_statement(self):
        layer, blocks = _page((
            ("p", "Widgets", "A widget is hot when"),
            ("blockquote", "Widgets", "~its core is hot and"),
            # the rest of a sentence, which the gate would take and which states nothing
            ("p", "Widgets", "~then there is a gadget with"),
            ("p", "Widgets", "~, as a rule, a round core."),
            ("p", "Widgets", "~More generally, every sprocket is a widget."),
            # an item is a unit of its own, whatever it opens with
            ("li", "Widgets", "~the width of a widget is round;"),
            ("li", "Widgets", "~It is red."),
            ("li", "Widgets", "~One turns.Every other widget is at rest."),
            ("dt", "Widgets", "Autonomous widget"),
            ("dd", "Widgets", "~A widget is autonomous if it turns by itself."),
            ("p", "Widgets", "The width of W is then"),
            ("dd", "Widgets", "w = 2 r.")))
        # the item that holds two paragraphs is offered whole, not as its first two words
        at = layer.index("One turns.")
        blocks.append({**blocks[7], "block": "p", "span": [at, at + len("One turns.")]})
        article = self.rendered(layer, blocks, cut_rule=5)
        text = cut_help.notes(article)
        offered = text.split(cut_help.NOTES_STUCK)[1].split("\n---")[0]
        self.assertEqual(offered.splitlines(), [f'- "{words}"' for words in (
            "its core is hot and", "More generally, every sprocket is a widget.",
            "the width of a widget is round;", "One turns.Every other widget is at rest.",
            "A widget is autonomous if it turns by itself.")])
        self.assertFalse(article.refuses_start(layer.index("then there is")))
        # a definition offered as a start is not also called the display of the term before it
        shown, own = (text.split(head)[1].split("**")[0] for head in
                      (cut_help.NOTES_DISPLAYS, cut_help.NOTES_ENDS))
        self.assertEqual(shown.strip(), '- "The width of W is then" | "w = 2 r."')
        self.assertIn('- "Autonomous widget" | "A widget is autonomous if', own)

    def test_the_notes_name_a_start_after_a_citation_of_any_place_in_a_work(self):
        # each stands so after a citation mark in a real article; the gate reads the number as
        # the sentence's last word, and goes on
        for place in ("23", "9\u201311", "Cor. 1", "p. 94", "pp.179\u201380", "\u00a73.5",
                      "Def. 1.4.13", "Ch. IV \u00a71.9", "Examples 2 and 3", "xv, 28"):
            with self.subTest(place):
                article = self.rendered(*_page((
                    ("p", "Widgets", f"He proved that W is round.[8]: {place} He also proved "
                                     "(Corollary 2) that W is red."),)))
                self.assertEqual([start for start, _ in cut_help.refused_starts(article)],
                                 [article.layer.index("He also")])

    def test_the_check_the_prompt_gives_is_the_gates_own_rule(self):
        for sentence, start, refused in (
                ("As W is finite, its core is round.", "its core", True),
                ("Since W is finite, W is sprocketed.", "W is s", False),
                ("Because W is finite, W is sprocketed.", "W is s", False),
                ("Since W is finite, W is round, it is red.", "it is", True),
                ("If W is finite, then W is round, and it is red.", "it is", True),
                ("W is finite,[3] and it is red.", "it is", True),
                ("W is finite;[3] it is red.", "it is", True),
                ("W is red (since it is hot).", "it is", True),
                ("W is finite, and it is red.", "it is", False),
                ("W is finite; it is red.", "it is", False)):
            blocks = cut_help.lt.Blocks(
                sentence, [{"block": "p", "span": [0, len(sentence)]}], [])
            self.assertEqual(blocks.cuts_a_sentence(sentence.index(start)), refused, sentence)
        # one bullet names the openers that allow a cut, the next those that forbid one
        named = [{word.lower() for word in re.findall('"(\\w+)"', part.split(";")[0])}
                 for part in cut_help.NOTES_CHECK.split("opens with")[1:]]
        self.assertEqual(named, [set(cut_help.lt.REASON_OPENERS),
                                 set(cut_help.lt.HYPOTHESIS_OPENERS)])

    def test_items_stuck_to_each_other_run_on_from_one_start(self):
        article = self.rendered(*_page((
            ("", "", "Kinds of widget"), ("li", "Widgets", "~One is red."),
            ("li", "Widgets", "~One is hot. It is small."),
            ("li", "Widgets", "~None is hot. It is small."))))
        layer, first = article.layer, ("One is red", "One is hot", "None is hot")
        why = cut_help.unnumbered(
            {"passages": [{"quote": {"exact": words}} for words in first]}, article)
        for number, end in enumerate((layer.index("One is hot"), layer.index("None"), len(layer))):
            start, until = re.search('start at "(.*?)" and end with the `until` "(.*?)"',
                                     why[number]).groups()
            self.assertTrue(layer.startswith(start), start)
            # an `until` ends the passage where its words first stand
            self.assertEqual(layer.index(until) + len(until), end, until)
            self.assertEqual(re.findall(r"passages\[(\d)\]", why[number]),
                             [str(joined) for joined in range(number)])

    def test_one_start_given_twice_is_one_passage(self):
        cut = {"passages": [{"quote": {"exact": words}} for words in (
            "The size of W", "A widget is", "A widget is round.", "no such words", "W is")]
            + [{"quote": None}, {}]}
        # the gate says itself which quote is nowhere, in several places or missing
        found = cut_help.unnumbered(cut, self.article)
        self.assertEqual(list(found), [2])
        self.assertIn("the same words as passages[1]", found[2])

    def test_a_missing_space_is_a_reason_under_cut_rule_4_alone(self):
        words = "Every widget is " + "very " * 40 + "round."
        page = _page((("p", "Widgets", words), ("p", "Widgets", "~One widget is at rest."),
                      ("p", "Widgets", f"~{words}")))
        cut = {"passages": [{"quote": {"exact": "Every widget is", "prefix": prefix}}
                            for prefix in ("", "rest.")]
               + [{"quote": {"exact": "One widget is"}}]}
        first = cut["passages"][0]["quote"]
        first["exact"], first["suffix"] = words, "One"
        self.assertEqual({number: "no space between" in why for number, why in
                          cut_help.unnumbered(cut, self.rendered(*page)).items()},
                         {1: True, 2: True})
        # rule 5 numbers both, and what still stops the one is its opening
        found = cut_help.unnumbered(cut, self.rendered(*page, cut_rule=5))
        self.assertEqual(list(found), [1])
        self.assertIn("first 40 words are also the first of passages[0]", found[1])

    def test_a_correction_changes_what_it_names_and_nothing_else(self):
        def cut(exact, **more):
            return {"quote": {"exact": exact, "prefix": "", "suffix": ""}, **more}
        document = {"notes": "n", "skips": [{"span": [0, 1], "reason": "a"}],
                    "passages": [cut("A widget is", item="In-text #aa", span=[0, 18]),
                                 cut("its core is"), cut("The size of W", item="In-text #bb")]}
        got = cut_help.correct(document, {
            "remove": ["passages[1]", "skips[0]"],
            "passages": [cut("As W is finite", item="In-text #cc", span=[1, 2])]}, self.article)
        self.assertEqual(got, {"notes": "n", "skips": [], "passages": [
            document["passages"][0], cut("As W is finite"), document["passages"][2]]})
        for old, new in (("n", "n\nleft out: x"), ("", "left out: x")):
            before = {**document, "notes": old}
            self.assertEqual(cut_help.correct(before, {"notes": "left out: x"}, self.article),
                             {**before, "notes": new})
        for bad in ([], {}, {"remove": ["In-text #dd"]}, {"passages": ["x"]}, {"note": "x"}):
            with self.assertRaises(cut_help.CorrectionProblem):
                cut_help.correct(document, bad, self.article)

    def test_a_correction_can_meet_only_refusals_that_name_an_entry_or_a_paragraph(self):
        named = ("  rule 10: a.json: In-text #1a: x", "  rule 2: a.json: passages[3]: x",
                 "  rule 8: a.json: skips[0] gives no reason", "  export: a.json: In-text #1a: x",
                 "  rule 8: a.json: the math paragraph at [3, 9] is neither covered",
                 "  rule 8: a.json: the model finder's passage at [3, 9] is neither kept")
        header = "  rule 1: a.json: the document names run 'x', not y"
        head = "VALIDATION FAILED: 6 problem(s)\n"
        self.assertTrue(cut_help.correctable(head + "\n".join(named)))
        for refusals in (head + header, head + "\n".join((header, *named)), head, ""):
            self.assertFalse(cut_help.correctable(refusals), refusals)


class InventoryRunnerTests(unittest.TestCase):
    """Shard A's mode: the worker writes quotes, and the runner keys them.

    An ``In-text #<hex>`` is a hash of the passage's first words on the layer and a
    span is a pair of offsets into it. A model cannot compute either, and the gate
    refuses a document that gets one wrong — so ``gate/passage_ids.py`` runs between
    the worker and the gate, and these tests are what say it does.
    """

    #: What the run is planned with beside today's rules.
    PLAN: dict = {}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.ws = run_fixture.Workspace(self.dir / "ws")
        self.root = self.dir / "run"
        self.task = fixture.INV_TASK
        entry = json.loads(self.ws.manifest.read_text(encoding="utf-8").strip())
        import plan as plan_mod  # noqa: PLC0415

        plan_mod.plan(
            run_id=fixture.INV_RUN, mode=vocab.MODE_INVENTORY, out=self.root,
            universe=self.ws.universe, manifest=self.ws.manifest,
            sources=self.ws.sources, entries={fixture.SOURCE: entry},
            index=self.ws.index, render_prompts=True, **self.PLAN,
            task_documents=[{"task_id": self.task, "run_id": fixture.INV_RUN,
                             "mode": vocab.MODE_INVENTORY,
                             "documents": [{"source_id": fixture.SOURCE,
                                            "source_sha": entry["html_sha256"],
                                            "layer_sha256": entry["layer_sha256"],
                                            "renderer": entry["renderer"],
                                            "finders": fixture.FINDERS}]}])
        self.work = self.root / "work" / self.task
        self.findings = workdir_mod.findings_dir(self.root, self.task)

    def command(self, *, keyed: bool) -> str:
        document = fixture.good_inventory_document()
        for passage in document["passages"]:
            if not keyed:
                for key in ("item", "head_words", "span"):
                    passage.pop(key, None)
        script = self.dir / f"stub-inv-{keyed}.py"
        script.write_text(INVENTORY_STUB.format(
            paths=[str(HERE), str(PIPELINE), str(PIPELINE / "gate"), str(REPO / "site")],
            cwd=str(self.work), write_dir=str(self.findings),
            document=json.dumps(document)), encoding="utf-8")
        return f"{sys.executable} {script}"

    def test_the_runner_keys_the_passages_the_worker_only_quoted(self):
        record = task_mod.run_task(root=self.root, task_id=self.task,
                                   sources=self.ws.sources,
                                   candidates=self.ws.candidates,
                                   worker_command=self.command(keyed=False),
                                   reviewer=False, max_attempts=1)
        self.assertEqual(record["attempts"][0]["ids"]["exit"], 0,
                         record["attempts"][0]["ids"]["output"])
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        self.assertEqual(record["promoted"], [f"{fixture.SOURCE}.json"])
        written = json.loads((self.findings / f"{fixture.SOURCE}.json").read_text())
        keyed = {p["item"]: p for p in written["passages"]}
        self.assertEqual(sorted(keyed),
                         sorted(p["item"] for p in fixture.INVENTORY_PASSAGES))
        for item, passage in keyed.items():
            original = next(p for p in fixture.INVENTORY_PASSAGES
                            if p["item"] == item)
            self.assertEqual(passage["span"], list(original["span"]))
            self.assertEqual(passage["head_words"], original["head_words"])

    def test_a_quote_that_is_not_on_the_layer_is_named_and_nothing_is_invented(self):
        import passage_ids  # noqa: PLC0415 — scripts/pipeline/gate/passage_ids.py
        import verify_locate as gate_mod  # noqa: PLC0415

        document = fixture.good_inventory_document()
        for passage in document["passages"]:
            for key in ("item", "head_words", "span"):
                passage.pop(key, None)
        document["passages"][0]["quote"] = {"exact": "no such words on this layer",
                                            "prefix": "", "suffix": ""}
        config = self.root / "gate" / "gate.json"
        cfg = gate_mod.GateConfig(gate_mod.read_json(config, "the gate configuration"),
                                  config)
        got = passage_ids.place(document, gate_mod.Context(cfg).view(fixture.SOURCE),
                                span_end_rule=cfg.span_end_rule)
        self.assertEqual(len(got["unplaced"]), 1)
        self.assertIn("occurs 0 times", got["unplaced"][0]["why"])
        self.assertNotIn("item", document["passages"][0])
        self.assertTrue(got["placed"])

    # -- the retry of a cut --------------------------------------------------------

    def rounds(self, *files: dict) -> tuple[dict, list[str]]:
        """Run the task on calls that write ``files[n]`` (name to JSON value) on call n."""
        prompts: list[str] = []

        def call(**kw):
            for name, value in files[len(prompts)].items():
                (self.findings / name).write_text(
                    value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
            prompts.append(kw["prompt"])
            return {"total_cost_usd": 0.0, "is_error": False}

        with mock.patch.object(task_mod.agent_mod, "call", call):
            record = task_mod.run_task(root=self.root, task_id=self.task,
                                       sources=self.ws.sources, reviewer=False,
                                       max_attempts=len(files))
        return record, prompts

    def refused_cut(self) -> tuple[dict, dict]:
        """A cut whose second passage is scoped expository and not supporting (rule 10),
        and that passage as it should be."""
        document = fixture.good_inventory_document()
        for passage in document["passages"]:
            for key in ("item", "head_words", "span"):
                passage.pop(key, None)
        right = json.loads(json.dumps(document["passages"][1]))
        document["passages"][1].update(scope="expository", prominence="central")
        for key in ("conjuncts", "shape"):
            document["passages"][1].pop(key, None)
        return document, right

    def test_a_retry_writes_only_the_refused_passage(self):
        document, right = self.refused_cut()
        name = f"{fixture.SOURCE}.json"
        record, prompts = self.rounds(
            {name: document},
            {"corrections.json": {"remove": [fixture.INVENTORY_PASSAGES[1]["item"]],
                                  "passages": [right], "notes": "left out: x"}})
        self.assertFalse(record["attempts"][0]["gate"]["ok"])
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        self.assertEqual(record["promoted"], [name])
        written = json.loads((self.findings / name).read_text())
        self.assertEqual([p["item"] for p in written["passages"]],
                         [p["item"] for p in fixture.INVENTORY_PASSAGES])
        self.assertTrue(written["notes"].endswith("left out: x"))
        self.assertIn("Check your draft before you finish", prompts[0])
        # the retry's turn holds the refused passage and no other
        turn = prompts[1][len(prompts[0]):]
        self.assertIn("corrections.json", turn)
        self.assertIn('"notes": "<what to add', turn)
        self.assertIn("except where the notes above allow it for a missing space", turn)
        self.assertIn(json.dumps(right["quote"]["exact"]), turn)
        self.assertNotIn(json.dumps(document["passages"][0]["statement"]), turn)

    def test_corrections_that_do_not_apply_leave_the_document_for_the_next_call(self):
        document, right = self.refused_cut()
        name, item = f"{fixture.SOURCE}.json", fixture.INVENTORY_PASSAGES[1]["item"]
        record, prompts = self.rounds(
            {name: document},
            {name: "{}", "corrections.json": {"remove": ["In-text #0"], "passages": [right]}},
            {"corrections.json": "not json"},
            {"corrections.json": {"remove": [item], "passages": [right]}})
        self.assertIn("the document has no In-text #0", record["attempts"][1]["gate"]["output"])
        self.assertIn("was not applied", record["attempts"][2]["gate"]["output"])
        self.assertIn(f"{item}: a passage scoped", prompts[3])
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        self.assertEqual(record["promoted"], [name])

    def test_unknown_keys_of_a_correction_are_ignored_and_recorded(self):
        document, right = self.refused_cut()
        name, item = f"{fixture.SOURCE}.json", fixture.INVENTORY_PASSAGES[1]["item"]
        record, _prompts = self.rounds(
            {name: document},
            {"corrections.json": {"source_id": "x", "schema": "x", "remove": [item],
                                  "passages": [right]}})
        self.assertEqual(record["attempts"][1]["corrections_ignored"], ["schema", "source_id"])
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        written = json.loads((self.findings / name).read_text())
        self.assertEqual(written["source_id"], fixture.SOURCE)
        self.assertEqual(written["schema"], document["schema"])

    def test_a_refusal_no_correction_can_meet_asks_for_the_whole_document(self):
        document, right = self.refused_cut()
        name = f"{fixture.SOURCE}.json"
        # the article's HTML, which the fixture lacks: a gate may judge an empty cut on it
        (self.ws.sources / fixture.SOURCE / "body.html").write_text("<math></math>",
                                                                    encoding="utf-8")
        whole = {**document, "passages": [document["passages"][0], right,
                                          *document["passages"][2:]]}
        for what, wrong in (("header", {**whole, "run_id": "x"}),
                            ("header and passage", {**document, "run_id": "x"}),
                            ("no passage", {**whole, "passages": [], "skips": []})):
            with self.subTest(what):
                (self.findings / name).unlink(missing_ok=True)
                record, prompts = self.rounds({name: wrong}, {name: whole})
                refusals = record["attempts"][0]["gate"]["output"]
                self.assertIn("VALIDATION FAILED", refusals)
                self.assertEqual(prompts[1][len(prompts[0]):], task_mod.FEEDBACK_HEAD.format(
                    attempt=2, total=2, refusals=refusals))
                self.assertTrue(record["gate"]["ok"], record["gate"]["output"])

    def test_the_whole_document_retry_promises_an_empty_cut_nothing(self):
        text = " ".join(task_mod.FEEDBACK_HEAD.split())
        self.assertIn("a passage honestly left `unresolved` passes the gate", text)
        self.assertIn("A cut with no passage, of an article that shows mathematics, is no such",
                      text)

    def test_a_retry_may_still_write_the_whole_document(self):
        document, right = self.refused_cut()
        name = f"{fixture.SOURCE}.json"
        whole = {**document, "passages": [right if n == 1 else p for n, p in
                                          enumerate(document["passages"])]}
        record, _prompts = self.rounds({name: document}, {name: whole})
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])

    def test_a_refused_start_is_moved_before_the_ids(self):
        document, right = self.refused_cut()
        document["passages"][1] = right
        wrong = json.loads(json.dumps(document))
        wrong["passages"][1]["quote"]["exact"] = "no such words"

        def repair(cut, _article):
            cut["passages"] = document["passages"]
            return 1
        with mock.patch.object(task_mod.cut_help, "repair", repair):
            record, _prompts = self.rounds({f"{fixture.SOURCE}.json": wrong})
        self.assertEqual(record["attempts"][0]["starts_moved"], 1)
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])

    def test_refused_entries_of_any_shape_are_shown(self):
        article = cut_help.Article(self.ws.sources / fixture.SOURCE, cut_rule=5)
        quote = fixture.INVENTORY_PASSAGES[0]["quote"]
        document = {"passages": [{"quote": quote, "span": ["x"]}, "words", {"quote": {"exact": 3}}],
                    "skips": [None]}
        text = cut_help.feedback(
            document, article, "passages[0] passages[1] passages[2] skips[0] In-text #ff",
            attempt=2, total=2, directory="findings/t")
        self.assertIn(json.dumps(quote["exact"], ensure_ascii=False), text)
        self.assertIn('passages[1]: "words"', text)

    def test_passage_ids_does_nothing_to_a_locate_document(self):
        import passage_ids  # noqa: PLC0415

        other = self.dir / "loc"
        run_fixture.Workspace(self.dir / "ws2").plan(other, per_task=8)
        got = passage_ids.run(other / "gate" / "gate.json", [], write=True)
        self.assertEqual(got["mode"], vocab.MODE_LOCATE)
        self.assertIn("only an inventory", got["skipped"])


class UnnumberedCutTests(unittest.TestCase):
    """A cut the numbering step refuses. The gate says only "span None" there, of a passage or
    of all of them; the retry hears the step's own reason, by passage, and what works instead.

    The run is one of statement-cut rule 4, which starts no passage at a paragraph with no
    space before it.
    """

    PLAN = {"statement_cut_rule": 4}

    #: Longer than the 40 words an id may be made of.
    TWICE = "Every widget is " + "very " * 40 + "round."
    PAGE = (
        ("", "", "A widget seen from above."),
        ("p", "Widgets", "~A widget is a round sprocket."),
        ("p", "Widgets", f"{TWICE} Its core is small."),
        ("li", "Gadgets", "Every gadget is red."),
        ("li", "Gadgets", "~Every red gadget is round."),
        ("p", "Gears", "A gear is a gadget."),
        ("p", "Gears", "~Every gear is finite. Every finite gear is red."),
        ("p", "Gears", f"{TWICE} Its core is hot."),
    )
    NAME = f"{fixture.SOURCE}.json"

    rounds = InventoryRunnerTests.rounds

    def setUp(self):
        self.layer, paragraphs = _page(self.PAGE)
        source = mock.patch.multiple(fixture, LAYER=self.layer, FORMULAS=[], FINDERS=[],
                                     PARAGRAPHS=[{**row, "math": True} for row in paragraphs])
        source.start()
        self.addCleanup(source.stop)
        InventoryRunnerTests.setUp(self)
        self.document = {**fixture.good_inventory_document(), "skips": [], "passages": [
            self.passage("A widget is a round sprocket."),
            self.passage("Every widget is very", prefix="sprocket. "),
            self.passage("Its core is small."),
            self.passage("Every gadget is red."),
            self.passage("Every red gadget is round."),
            self.passage("A gear is a gadget."),
            self.passage("Every gear is finite."),
            self.passage("Every finite gear is red.", until="no such words"),
            self.passage("Every widget is very", prefix="red. "),
            self.passage("Its core is hot.", scope="expository", prominence="central")]}

    @staticmethod
    def passage(exact: str, prefix: str = "", **more) -> dict:
        return {"quote": {"exact": exact, "prefix": prefix, "suffix": ""}, "section": [],
                "fragment": None, "passage_kind": "theorem", "prominence": "supporting",
                "scope": "formal_math", "statement": "A restatement.", "concept": None,
                "finder": "model", **more}

    def test_the_retry_hears_why_each_passage_has_no_number_and_what_works(self):
        record, prompts = self.rounds({self.NAME: self.document}, {"corrections.json": {
            # each as the refusal of the passage says
            "remove": [f"passages[{number}]" for number in (0, 3, 4, 6, 7, 8, 9)],
            "passages": [
                self.passage("A widget seen from above.", until="round sprocket."),
                self.passage("Every gadget is red.", until="red gadget is round."),
                self.passage("Every finite gear is red."), self.passage("Its core is hot.")],
            "notes": "left out: every gear is finite"}})
        self.assertIn("share their first 40 words", record["attempts"][0]["ids"]["output"])
        turn = prompts[1][len(prompts[0]):]
        self.assertNotIn("span None", turn)
        gears = self.layer.index("Every gear is finite.")
        for number, *told in (
                (0, 'no space between "A widget seen from above." and "A widget is a round',
                 'start at "A widget seen from above." and end with the `until` '
                 '"is a round sprocket.", and keep the statement'),
                (4, 'no space between', 'start at "Every gadget is red." and end with the `until` ',
                 "takes in passages[3]"),
                (6, 'no space between', "a later sentence of the paragraph at "
                                        f"[{gears}, {gears + 47}]"),
                (7, "`until` 'no such words' is not on the layer"),
                (8, "first 40 words", "passages[1]")):
            line, = re.findall(rf"^  rule 2: .*\.json: passages\[{number}\]: (.*)", turn, re.M)
            for words in told:
                self.assertIn(words, line)
        # what a joined passage ends with is seen where the retry shows the passage
        self.assertIn('its text "Every red gadget is round."\n', turn)
        # the refusal the two equal openings hid names its passage, and comes in the same turn
        self.assertRegex(turn, "In-text #[0-9a-f]+: a passage scoped 'expository' is supporting")
        self.assertIn("corrections.json", turn)
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        self.assertEqual(record["promoted"], [self.NAME])

    def test_a_passage_with_no_number_stays_in_the_document_and_costs_the_others_none(self):
        record, _prompts = self.rounds({self.NAME: self.document})
        written = json.loads((self.findings / self.NAME).read_text())
        self.assertEqual([p["quote"] for p in written["passages"]],
                         [p["quote"] for p in self.document["passages"]])
        self.assertEqual([number for number, passage in enumerate(written["passages"])
                          if not set(cut_help.DERIVED) & set(passage)], [0, 4, 6, 7, 8])
        # the client that calls the model itself builds its retry from this record
        self.assertIn("no space between", record["gate"]["output"])
        self.assertNotIn("span None", record["gate"]["output"])
        self.assertEqual(record["promoted"], [])


class StuckParagraphTests(unittest.TestCase):
    """The page of ``UnnumberedCutTests`` in a run of today's rules: a paragraph with no space
    before it is offered to the worker, numbered, gated and promoted like any other."""

    PLAN: dict = {}
    PAGE, NAME = UnnumberedCutTests.PAGE, UnnumberedCutTests.NAME
    setUp, rounds = UnnumberedCutTests.setUp, InventoryRunnerTests.rounds
    passage = staticmethod(UnnumberedCutTests.passage)

    def test_a_passage_may_start_at_each_and_the_first_prompt_says_so(self):
        # the first cut, without what is wrong with it beside the missing spaces
        passages = self.document["passages"]
        self.document["passages"] = [*passages[:7], self.passage("Every finite gear is red."),
                                     self.passage("Its core is hot.")]
        record, prompts = self.rounds({self.NAME: self.document})
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        self.assertEqual(record["promoted"], [self.NAME])
        starts = [passage["span"][0] for passage in
                  json.loads((self.findings / self.NAME).read_text())["passages"]]
        stuck = [self.layer[at:].split(".")[0] for at in starts
                 if at and not self.layer[at - 1].isspace()]
        self.assertEqual(stuck, ["A widget is a round sprocket", "Every red gadget is round",
                                 "Every gear is finite"])
        self.assertIn("is the start of a word even where `layer.txt` has no space", prompts[0])
        offered = prompts[0].split(cut_help.NOTES_STUCK)[1].split("\n---")[0]
        for words in stuck:
            self.assertIn(f'- "{words}.', offered)


class ChallengeRunnerTests(unittest.TestCase):
    """Stage 9d through the runner, and what the retry cap costs (issue #175).

    Judgment rules 5 refuse a verdict the record it judges does not support, which is
    a refusal a worker can answer only by writing a different verdict. A worker that
    writes the refused one again is called ``--max-attempts`` times and no more, and
    nothing it wrote is promoted: the cost of a rule nobody satisfies is bounded by
    the attempt cap, not by the gate.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.ws = run_fixture.Workspace(self.dir / "ws")
        self.root = self.dir / "run"
        self.task = fixture.CHL_TASK
        entry = json.loads(self.ws.manifest.read_text(encoding="utf-8").strip())
        import plan as plan_mod  # noqa: PLC0415

        plan_mod.plan(
            run_id=fixture.CHL_RUN, mode=vocab.MODE_CHALLENGE, out=self.root,
            universe=self.ws.universe, manifest=self.ws.manifest,
            sources=self.ws.sources, entries={fixture.SOURCE: entry},
            index=self.ws.index, render_prompts=True,
            task_documents=[{"task_id": self.task, "run_id": fixture.CHL_RUN,
                             "mode": vocab.MODE_CHALLENGE,
                             "documents": [{"source_id": fixture.SOURCE,
                                            "source_sha": entry["html_sha256"],
                                            "layer_sha256": entry["layer_sha256"],
                                            "renderer": entry["renderer"],
                                            "records": fixture.challenge_records()}]}])
        self.work = self.root / "work" / self.task
        self.findings = workdir_mod.findings_dir(self.root, self.task)

    def command(self, *, legal: bool) -> str:
        document = fixture.good_challenge_document()
        document["task_id"] = self.task
        if not legal:
            # a confirm that runs none of the three checks: no record supports it, and
            # no second call can make one
            for verdict in document["verdicts"]:
                verdict.pop("checks", None)
        script = self.dir / f"stub-chl-{legal}.py"
        script.write_text(STUB_SOURCE.format(
            paths=[str(HERE), str(PIPELINE), str(PIPELINE / "gate"), str(REPO / "site")],
            cwd=str(self.work), write_dir=str(self.findings),
            document=json.dumps(document)), encoding="utf-8")
        return f"{sys.executable} {script}"

    def test_the_planned_run_gates_at_judgment_rules_five(self):
        config = json.loads((self.root / "gate" / "gate.json").read_text())
        self.assertEqual(config["judgment_rules"], 5)
        self.assertEqual(config["mode"], vocab.MODE_CHALLENGE)

    def test_a_challenge_document_that_answers_the_rules_is_gated_and_promoted(self):
        record = task_mod.run_task(root=self.root, task_id=self.task,
                                   sources=self.ws.sources, worker_command=
                                   self.command(legal=True), reviewer=False)
        self.assertEqual(len(record["attempts"]), 1, record["gate"]["output"])
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        self.assertEqual(record["promoted"], [f"{fixture.SOURCE}.json"])

    def test_the_retry_cap_bounds_a_verdict_nobody_can_write_legally(self):
        for attempts in (1, 2, 3):
            with self.subTest(max_attempts=attempts):
                record = task_mod.run_task(
                    root=self.root, task_id=self.task, sources=self.ws.sources,
                    worker_command=self.command(legal=False), reviewer=False,
                    max_attempts=attempts)
                self.assertEqual(len(record["attempts"]), attempts)
                self.assertEqual(record["gate"]["exit"], task_mod.GATE_REJECTED)
                self.assertIn("runs the three checks", record["gate"]["output"])
                self.assertEqual(record["promoted"], [])
                self.assertFalse(
                    (self.root / workdir_mod.FINDINGS / self.task).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
