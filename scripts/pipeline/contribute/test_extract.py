#!/usr/bin/env python3
"""Tests for extraction packages: plan, package, the runner's export check, seal, intake.

New code, on a synthetic sourceset of two short articles whose raw ``action=parse``
bytes are rendered by the frozen renderer, so every sha the package pins is real. A
stub worker (``--worker-command``) writes each article's cut, as a model would, and the
runner keys it, gates it, holds it to the export's rule set and harvests it. Then:

* the set is sealed on the "contributor's" side and checked by
  ``scripts/articles/verify_statements.py``, the function the intake validator runs,
  which accepts it and refuses each kind of tampering by its own code;
* the whole round against the real Worker on loopback is
  ``scripts/articles/test_extract_loopback.py``, which uses these fixtures (this
  directory is held to naming no network module at all, ``test_wikinet.py``).

No network, no model call.

Run: python3 scripts/pipeline/contribute/test_extract.py
"""
from __future__ import annotations

import dataclasses
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
ROOT = PIPELINE.parents[1]
for _path in (str(HERE), str(PIPELINE), str(PIPELINE / "gate"), str(PIPELINE / "run"),
              str(ROOT / "scripts" / "articles"), str(ROOT / "site")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import claims as claims_mod  # noqa: E402
import envelope as envelope_mod  # noqa: E402
import extract as extract_mod  # noqa: E402
import keys  # noqa: E402
import package as package_mod  # noqa: E402
import publish_package  # noqa: E402
import render_web  # noqa: E402
import run_package  # noqa: E402
import sourceset as sourceset_mod  # noqa: E402
import sources as sources_mod  # noqa: E402
import stage as stage_mod  # noqa: E402
import task as task_mod  # noqa: E402
import verify_statements  # noqa: E402
import vocab  # noqa: E402

GIT_IDENTITY = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
CREATED = "2026-12-10T00:00:00Z"
TOKEN = "wla_" + "T" * 43

#: Two short articles, each a lead, a section and a paragraph of history.
ARTICLES = {
    (11, 22): ('<div class="mw-parser-output">\n<p>A <b>sprocket</b> is a gadget that turns a '
               'widget.</p>\n<h2><span class="mw-headline" id="Properties">Properties</span></h2>\n'
               '<p>Every sprocket is finite. Every finite gadget with a hub is a sprocket.</p>\n'
               '<p>The sprocket was named in 1901 by a committee of engineers.</p>\n</div>'),
    (33, 44): ('<div class="mw-parser-output">\n<p>A <b>flange</b> is a rim that holds a '
               'sprocket in place.</p>\n<h2><span class="mw-headline" id="Uses">Uses</span></h2>\n'
               '<p>Every flange fits exactly one sprocket.</p>\n</div>'),
}


def sid(pageid: int, revision: int) -> str:
    return f"enwiki-{pageid}-{revision}"


def raw_of(body: str, revision: int) -> bytes:
    return json.dumps({"parse": {"revid": revision, "text": {"*": body}}},
                      sort_keys=True).encode("utf-8")


#: Each article's cut, as a worker writes it: quotes, never items or spans.
CUTS = {
    sid(11, 22): [
        {"quote": {"exact": "A sprocket is a gadget", "prefix": "", "suffix": ""},
         "section": [], "fragment": None, "passage_kind": "definition", "prominence": "subject",
         "scope": "formal_math", "statement": "Sprockets are the gadgets that turn widgets.",
         "concept": None, "finder": "bold_definition"},
        {"quote": {"exact": "Every sprocket is finite.", "prefix": "", "suffix": ""},
         "section": ["Properties"], "fragment": "Properties", "passage_kind": "theorem",
         "prominence": "central", "scope": "formal_math",
         "statement": "Each sprocket has finitely many parts.", "concept": None, "finder": "model"},
        {"quote": {"exact": "Every finite gadget with a hub", "prefix": "", "suffix": ""},
         "section": ["Properties"], "fragment": "Properties", "passage_kind": "theorem",
         "prominence": "supporting", "scope": "formal_math",
         "statement": "A finite gadget that has a hub turns out to be a sprocket.",
         "concept": None, "finder": "model"},
        {"quote": {"exact": "The sprocket was named in 1901", "prefix": "", "suffix": ""},
         "section": ["Properties"], "fragment": "Properties", "passage_kind": "other",
         "prominence": "supporting", "scope": "expository", "statement": "",
         "concept": None, "finder": "model"},
    ],
    sid(33, 44): [
        {"quote": {"exact": "A flange is a rim", "prefix": "", "suffix": ""},
         "section": [], "fragment": None, "passage_kind": "definition", "prominence": "subject",
         "scope": "formal_math", "statement": "Flanges are rims holding sprockets.",
         "concept": None, "finder": "bold_definition"},
        {"quote": {"exact": "Every flange fits exactly one sprocket.", "prefix": "", "suffix": ""},
         "section": ["Uses"], "fragment": "Uses", "passage_kind": "theorem",
         "prominence": "central", "scope": "formal_math",
         "statement": "Each flange holds one and only one sprocket.", "concept": None,
         "finder": "model"},
    ],
}

#: The stub worker. It writes the cut ``CUTS`` names for its task's source; given
#: ``first``, its first attempt writes that as the second passage's restatement (the
#: article copied verbatim, 13 words, which the gate passes and the export refuses, or
#: text that is not plain text), and its second is the cut.
STUB = """\
import json, pathlib, sys
cuts = json.loads({cuts!r})
first = {first!r}
manifest = json.loads(pathlib.Path("task.json").read_text(encoding="utf-8"))
document = manifest["documents"][0]
source_id = document["source_id"]
target = pathlib.Path("findings") / manifest["task_id"] / (source_id + ".json")
passages = [dict(p) for p in cuts[source_id]]
if first is not None and not target.exists():
    passages[1]["statement"] = first
target.write_text(json.dumps({{
    "schema": {schema!r}, "mode": "locate-inventory", "run_id": manifest["run_id"],
    "task_id": manifest["task_id"], "source_id": source_id,
    "source_sha": document["source_sha"], "layer_sha256": document["layer_sha256"],
    "renderer": document["renderer"], "passages": passages,
    "skips": [] if passages else [{{"span": f["span"], "reason": "no mathematics"}}
                                  for f in document["finders"]],
    **({{}} if passages else {{"unresolved": {{"reason": "no mathematics", "by": "worker"}}}}),
    "notes": "a stub worker"}}, sort_keys=True), encoding="utf-8")
"""


def quiet(call, *args, **kwargs):
    with io.StringIO() as sink, redirect_stdout(sink):
        return call(*args, **kwargs)


class ExtractCase(unittest.TestCase):
    """A synthetic sourceset, a universe, an index bundle's manifest and a gate checkout."""

    def setUp(self):
        self.environ = dict(os.environ)
        os.environ.update(GIT_IDENTITY)
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(self._cleanup)
        self.sourceset = self.tmp / "ss" / "wpm-test"
        ss = sourceset_mod.Sourceset.create(self.sourceset, "wpm-test", "enwiki", created=CREATED)
        entries = {}
        for (pageid, revision), body in ARTICLES.items():
            source = sid(pageid, revision)
            raw = raw_of(body, revision)
            directory = ss.source_dir(source)
            directory.mkdir(parents=True)
            (directory / package_mod.RAW_FILE).write_bytes(raw)
            rendering = render_web.render(render_web.canonical_body(raw))
            render_web.write_rendering(directory, rendering)
            entries[source] = {
                "assessment": {"class": "C", "importance": "high"}, "family": "enwiki",
                "fetch": None, "flags": {"biography": False, "disambiguation": False,
                                         "list": False, "redirect": False},
                "html_sha256": rendering.html_sha256, "layer_sha256": rendering.layer_sha256,
                "licence_class": "open_share_alike", "origin": "enumerated", "pageid": pageid,
                "raw_sha256": keys.sha256_bytes(raw), "renderer": render_web.RENDERER,
                "revision": revision, "source_id": source, "title": f"Article {pageid}",
                "wikidata": f"Q{pageid}"}
        ss.write_version(entries, created=CREATED)
        self.sources = sorted(entries)
        self.universe = self.tmp / "universe.json"
        self.universe.write_text(json.dumps({
            "id": "u-test", "universe_sha256": "a" * 64, "frozen": "2026-01-01",
            "libraries": [{"id": "testlib", "brain_lib": "testlib",
                           "repo": "https://example.invalid/testlib", "commit": "b" * 40,
                           "toolchain": "leanprover/lean4:v4.0.0", "roots": ["Testlib"],
                           "licence": {"spdx": "Apache-2.0"}}],
            "excluded": []}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        self.bundle = self.tmp / "bundle"
        self.bundle.mkdir()
        (self.bundle / "MANIFEST.json").write_text(json.dumps(
            {"schema": "wikilean.pipeline.index-bundle/2", "bundle": "u-test/v1",
             "universe": {"id": "u-test", "universe_sha256": "a" * 64},
             "index": {"path": "index/decl-index.jsonl", "sha256": "c" * 64},
             "files": {"index/decl-index.jsonl": {"sha256": "c" * 64, "bytes": 10}}},
            indent=1, sort_keys=True) + "\n", encoding="utf-8")
        self.checkout, self.commit = self.gate_checkout()

    def _cleanup(self):
        os.environ.clear()
        os.environ.update(self.environ)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def gate_checkout(self) -> tuple[Path, str]:
        """A git repository holding today's gate files at their paths, on its origin/main."""
        checkout = self.tmp / "wikilean"
        for source, _name in stage_mod.GATE_FILES:
            target = checkout / source.relative_to(stage_mod.ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        for argv in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "gate"],
                     ["update-ref", "refs/remotes/origin/main", "HEAD"]):
            subprocess.run(["git", "-C", str(checkout), *argv], check=True, capture_output=True)
        commit = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True,
                                capture_output=True, text=True).stdout.strip()
        return checkout, commit

    def envelope(self, run_id: str = "ext-t-1", sources: list[str] | None = None) -> Path:
        out = self.tmp / "out" / f"{run_id}.json"
        quiet(publish_package.publish_extract, run_id=run_id, sourceset_dir=self.sourceset,
              source_ids=sources or self.sources, universe=self.universe, bundle_dir=self.bundle,
              producer_commit=self.commit, out=out, max_cost=12.0, created=CREATED)
        return out

    def stub(self, copy_first: bool = False, first: str | None = None) -> str:
        if copy_first:
            first = "Every sprocket is finite. Every finite gadget with a hub is a sprocket. So it says."
        script = self.tmp / f"stub-{keys.sha256_bytes(str(first).encode())[:12]}.py"
        script.write_text(STUB.format(cuts=json.dumps(CUTS), first=first,
                                      schema=vocab.DOCUMENT_SCHEMA), encoding="utf-8")
        return f"{sys.executable} {script}"


class PlanTests(ExtractCase):
    def test_an_extraction_package_ships_the_bytes_and_nothing_a_cut_does_not_read(self):
        path = self.envelope()
        data = path.read_bytes()
        run_id, files = envelope_mod.decode(data)
        manifest = json.loads(files["package.json"])
        self.assertEqual((run_id, manifest["mode"]), ("ext-t-1", "extract"))
        self.assertEqual(sorted(manifest["tasks"]), sorted(f"inv-{s}" for s in self.sources))
        for source in self.sources:
            self.assertIn(package_mod.raw_path(source), files)
        self.assertFalse([rel for rel in files if rel.startswith(("candidates/", "inputs/",
                                                                    "index/"))])
        gate = json.loads(files["gate/gate.json"])
        self.assertEqual((gate["mode"], gate["statement_cut_rule"], gate["span_end_rule"]),
                         (vocab.MODE_INVENTORY, 5, 3))
        self.assertNotIn("index", gate)
        self.assertIsNone(gate["candidates_dir"])
        self.assertTrue(json.loads(files["run.json"])["work"]["export_check"])
        ss_sha = keys.sha256_file(self.sourceset / "manifest-2.jsonl")
        self.assertEqual(manifest["seal"], {
            "campaign": "run:ext-t-1",
            "statement_set": {"schema": vocab.STATEMENT_SET_SCHEMA,
                              "sourceset": {"id": "wpm-test", "manifest_sha256": ss_sha},
                              "cut_rules": {"span_end_rule": 3, "statement_cut_rule": 5}}})
        # the prompts send the worker to nothing a cut does not stage
        system = files["prompts/worker-system.md"].decode("utf-8")
        self.assertIn("no candidates: this run hands out none", system)
        self.assertIn("no declaration search", system)
        self.assertNotIn("declarations.tsv", system)

    def test_the_claims_api_gets_an_extract_package_naming_the_bundle_and_no_index(self):
        data = self.envelope().read_bytes()
        body = publish_package.registration(data)
        bundle = keys.sha256_file(self.bundle / "MANIFEST.json")
        self.assertEqual((body["mode"], body["campaign"], body["index_sha256"],
                          body["bundle_sha256"], body["tasks"], body["sources"]),
                         ("extract", "run:ext-t-1", None, bundle, 2, 2))

    def test_the_same_inputs_write_the_same_envelope(self):
        first = self.envelope().read_bytes()
        self.assertEqual(self.envelope().read_bytes(), first)

    def test_every_offline_check_passes_and_the_contributor_preflight_is_clean(self):
        path = self.envelope()
        lines: list[str] = []
        problems = publish_package.check_envelope(path, bundle_dir=self.bundle,
                                                  checkout=self.checkout, log=lines.append)
        self.assertEqual(problems, [])
        self.assertTrue(any("preflight" in line and "every prompt path" in line
                            for line in lines), lines)

    def test_a_package_naming_another_bundle_or_code_is_named_by_the_check(self):
        path = self.envelope()
        other = self.tmp / "other-bundle"
        other.mkdir()
        manifest = json.loads((self.bundle / "MANIFEST.json").read_text(encoding="utf-8"))
        manifest["bundle"] = "u-test/v2"
        (other / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
        problems = publish_package.check_envelope(path, bundle_dir=other,
                                                  checkout=self.checkout, log=lambda _l: None)
        self.assertTrue(any("another index bundle" in line for line in problems), problems)
        subprocess.run(["git", "-C", str(self.checkout), "update-ref",
                        "refs/remotes/origin/main", "HEAD~0^{tree}"], capture_output=True)
        (self.checkout / "scripts/pipeline/gate/verify_locate.py").write_text("# moved\n")
        subprocess.run(["git", "-C", str(self.checkout), "commit", "-qam", "move"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.checkout), "update-ref", "refs/remotes/origin/main",
                        "HEAD"], check=True, capture_output=True)
        # the package still names the first commit, which is still on main: still clean
        self.assertEqual(publish_package.check_envelope(path, checkout=self.checkout,
                                                        log=lambda _l: None), [])

    def test_a_source_the_cut_would_skip_refuses_the_plan(self):
        ss = sourceset_mod.Sourceset.open(self.sourceset)
        entries = dict(ss.latest().entries)
        unrendered = {**entries[self.sources[0]], "pageid": 55, "revision": 66,
                      "source_id": sid(55, 66), "html_sha256": None, "layer_sha256": None,
                      "raw_sha256": None, "renderer": None, "title": "Article 55"}
        entries[unrendered["source_id"]] = unrendered
        ss.write_version(entries, created=CREATED)
        with self.assertRaises(extract_mod.ExtractProblem) as caught:
            extract_mod.plan(run_id="ext-t-2", out=self.tmp / "plan2",
                             sourceset_dir=self.sourceset,
                             source_ids=[*self.sources, sid(55, 66)], universe=self.universe)
        self.assertIn("cannot be cut", str(caught.exception))
        self.assertIn(sid(55, 66), str(caught.exception))

    def test_a_locate_shaped_package_is_no_extraction_package(self):
        path = self.envelope()
        with tempfile.TemporaryDirectory() as scratch:
            target, manifest = envelope_mod.unpack(path.read_bytes(), Path(scratch))
            gate = json.loads((target / "gate" / "gate.json").read_text(encoding="utf-8"))
            gate["index"] = {"path": "../index/decls.jsonl", "sha256": "c" * 64}
            gate["statement_cut_rule"] = 3
            (target / "gate" / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
            problems = extract_mod.problems(target, {**manifest, "seal": {"campaign": "run:x"}})
        joined = "; ".join(problems)
        for words in ("declaration index", "statement-cut rule 4 or 5", "campaign"):
            self.assertIn(words, joined)
        self.assertEqual(extract_mod.problems(target, {**manifest, "mode": "locate"}),
                         ["the package is a 'locate' package, not 'extract'"])


class ExportCheckTests(ExtractCase):
    """The runner holds a gated cut to the statement set's rules before promoting it."""

    def root(self) -> Path:
        built = extract_mod.plan(run_id="ext-t-1", out=self.tmp / "root",
                                 sourceset_dir=self.sourceset, source_ids=[self.sources[0]],
                                 universe=self.universe)
        self.assertEqual(len(built["tasks"]), 1)
        # where a package's root holds them: the plan names ../sources from its gate
        shutil.copytree(self.sourceset / "sources", self.tmp / "root" / "sources")
        return self.tmp / "root"

    def test_a_restatement_that_copies_the_article_goes_back_to_the_worker(self):
        root = self.root()
        record = task_mod.run_task(root=root, task_id=f"inv-{self.sources[0]}",
                                   sources=self.sourceset / "sources",
                                   worker_command=self.stub(copy_first=True), reviewer=False)
        first, second = record["attempts"]
        self.assertTrue(first["gate"]["ok"] is False and first["export"]["refused"] == 1, first)
        self.assertIn("13+ words of the source verbatim", first["gate"]["output"])
        self.assertTrue(second["gate"]["ok"], second)
        self.assertEqual(record["promoted"], [f"{self.sources[0]}.json"])

    def test_a_restatement_that_is_not_plain_text_goes_back_to_the_worker(self):
        """The content rule intake runs is the export's, so a cut is told during the run,
        and a refusal is never first met at the seal, after the cut was paid for."""
        for text, why in (("Each sprocket has finite parts; see https://spam.example/x.",
                           "holds a URL"),
                          ("Each sprocket is <b>finite</b>.", "holds markup"),
                          ("Each sprocket has \u202efinitely many parts.", "U+202E")):
            with self.subTest(why=why):
                root = self.root()
                record = task_mod.run_task(root=root, task_id=f"inv-{self.sources[0]}",
                                           sources=self.sourceset / "sources",
                                           worker_command=self.stub(first=text), reviewer=False)
                first, second = record["attempts"]
                self.assertEqual(first["export"]["refused"], 1, first)
                self.assertIn(why, first["gate"]["output"])
                self.assertIn("write it as plain text", first["gate"]["output"])
                self.assertTrue(second["gate"]["ok"], second)
                shutil.rmtree(root)

    def test_mathematical_notation_passes_and_the_invisible_operators_are_taken_out(self):
        import export_statements  # noqa: PLC0415

        text = "Each sprocket <a> of data: order p has sin\u2061x and A\u2062B, Lambert \u2060W\u2060, soft\xadly."
        root = self.root()
        record = task_mod.run_task(root=root, task_id=f"inv-{self.sources[0]}",
                                   sources=self.sourceset / "sources",
                                   worker_command=self.stub(first=text), reviewer=False)
        self.assertEqual(len(record["attempts"]), 1, record["attempts"])
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        document = json.loads((root / "findings" / f"inv-{self.sources[0]}"
                               / f"{self.sources[0]}.json").read_text(encoding="utf-8"))
        layer = (self.sourceset / "sources" / self.sources[0] / "layer.txt").read_text(
            encoding="utf-8")
        kept, refused = export_statements.source_statements(
            {"source_id": self.sources[0], "pageid": 11}, document["passages"], layer)
        self.assertEqual(refused, [])
        self.assertIn("Each sprocket <a> of data: order p has sin x and AB, Lambert W, softly.",
                      [row["statement"] for row in kept])

    def test_a_conjunct_that_is_not_plain_text_goes_back_to_the_worker_too(self):
        """X24: the export holds each conjunct to the plain-text rule, as intake does, so a
        conjunct with a URL is handed back during the cut and never first refused after it."""
        import export_statements  # noqa: PLC0415

        root = self.root()
        record = task_mod.run_task(root=root, task_id=f"inv-{self.sources[0]}",
                                   sources=self.sourceset / "sources",
                                   worker_command=self.stub(), reviewer=False)
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])
        document = json.loads((root / "findings" / f"inv-{self.sources[0]}"
                               / f"{self.sources[0]}.json").read_text(encoding="utf-8"))
        layer = (self.sourceset / "sources" / self.sources[0] / "layer.txt").read_text(
            encoding="utf-8")
        row = next(r for r in document["passages"] if r.get("scope") == "formal_math"
                   and r.get("prominence") != "subject")
        row["shape"] = "conclusions"
        row["conjuncts"] = [{"id": "a", "text": "Each sprocket has finitely many parts."},
                            {"id": "b", "text": "See https://spam.example/x for the rest."}]
        kept, refused = export_statements.source_statements(
            {"source_id": self.sources[0], "pageid": 11}, document["passages"], layer)
        said = json.dumps(refused)
        self.assertIn("its conjunct b holds a URL", said)
        self.assertIn("write it as plain text", said)
        self.assertNotIn(row["item"], [statement["item"] for statement in kept])

    def test_without_the_check_a_plan_promotes_what_the_gate_passed(self):
        root = self.root()
        run = json.loads((root / "run.json").read_text(encoding="utf-8"))
        del run["work"]["export_check"]
        (root / "run.json").write_text(json.dumps(run), encoding="utf-8")
        record = task_mod.run_task(root=root, task_id=f"inv-{self.sources[0]}",
                                   sources=self.sourceset / "sources",
                                   worker_command=self.stub(copy_first=True), reviewer=False)
        self.assertEqual(len(record["attempts"]), 1)
        self.assertNotIn("export", record["attempts"][0])
        self.assertTrue(record["gate"]["ok"], record["gate"]["output"])

    def test_the_check_is_an_inventory_plans_alone(self):
        import plan as plan_mod  # noqa: PLC0415

        with self.assertRaises(plan_mod.PlanProblem):
            plan_mod.plan(run_id="loc-1", mode=vocab.MODE_LOCATE, out=self.tmp / "loc",
                          universe=self.universe, manifest=self.sourceset / "manifest-2.jsonl",
                          sources=self.sourceset / "sources", inventory_passages={},
                          export_check=True)


class FakeApi:
    """The claims API of one extraction package, as wiki/src/claims.ts answers."""

    BASE_URL = "https://wikilean.example"

    class Refusal(ValueError):
        def __init__(self, status, code, message):
            super().__init__(f"{status} {code}: {message}")
            self.status, self.code = status, code

    def __init__(self, data: bytes):
        self.data = data
        self.run_id, files = envelope_mod.decode(data)
        self.manifest = json.loads(files["package.json"])
        self.calls: list[tuple[str, dict | None]] = []
        self.claim = None

    def origin(self, base):
        return base.rstrip("/")

    def describe(self, state="live"):
        return {"id": "clm-" + "1" * 32, "run_id": self.run_id, "agent_id": "agt-1",
                "state": state, "claimed_at": 1, "lease_until": 10 ** 15,
                "expires_at": 10 ** 15, "ended_at": None, "end_reason": None,
                "package": {"envelope_sha256": keys.sha256_bytes(self.data),
                            "bytes": len(self.data), "bundle_sha256": "b" * 64,
                            "campaign": f"run:{self.run_id}", "index_sha256": None},
                "package_url": f"/api/claims/clm-{'1' * 32}/package",
                "bundle_url": "/api/index/bundles/" + "b" * 64}

    def call(self, base, path, token, payload=None):
        self.calls.append((path, payload))
        if path == "/api/packages":
            return {"ok": True, "packages": [{"run_id": self.run_id, "mode": "extract",
                                              "available": self.claim is None, "tasks": 2,
                                              "sources": 2, "bytes": len(self.data)}]}
        if path == "/api/claims":
            if payload.get("mode") not in (None, "extract"):
                return {"ok": True, "claim": None}
            self.claim = self.describe()
            return {"ok": True, "claim": self.claim}
        if path.endswith("/renew"):
            return {"ok": True, "claim": self.describe()}
        raise self.Refusal(404, "not_found", path)

    def download(self, base, path, token, dest, *, size, sha256):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(self.data)

    def fetch_bundle(self, *args, **kwargs):
        raise AssertionError("an extraction package downloads no index bundle")


class ClaimedCase(ExtractCase):
    """An extraction package published to a stand-in claims API (``FakeApi``)."""

    def setUp(self):
        super().setUp()
        self.path = self.envelope()
        self.api = FakeApi(self.path.read_bytes())
        self.workdir = self.tmp / "w"
        for patcher in (patch.object(claims_mod, "transport", lambda: self.api),
                        patch.object(claims_mod, "CHECKOUT", self.checkout)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        os.environ[claims_mod.TOKEN_ENV] = TOKEN
        with redirect_stdout(out), redirect_stderr(err):
            code = run_package.main(["--claims", "--workdir", str(self.workdir), *argv])
        return code, out.getvalue(), err.getvalue()

    def cut(self, stub: str | None = None) -> None:
        code, out, err = self.main("--stage", "claim", "--mode", "extract", "--execute")
        self.assertEqual(code, 0, err)
        self.assertIn("an extraction package", out)
        self.assertEqual(self.api.calls[-2][1]["mode"] if len(self.api.calls) > 1
                         else self.api.calls[-1][1]["mode"], "extract")
        code, out, err = self.main("--stage", "index", "--execute")
        self.assertEqual(code, 0, err)
        self.assertIn("nothing to download", out)
        code, out, err = self.main("--stage", "run", "--worker-command", stub or self.stub())
        self.assertEqual(code, 0, out + err)

    def seal(self) -> tuple[int, str, str]:
        return self.main("--stage", "seal", "--set-id", "ext-t-1.20261210T000000Z", "--created", CREATED,
                         "--producer-commit", self.commit)


class SealTests(ClaimedCase):
    """The contributor's side, through run_package.py --claims: claim, run, seal."""

    def test_a_cut_seals_whole_and_passes_the_intake_check_here(self):
        self.cut()
        code, out, err = self.seal()
        self.assertEqual(code, 0, out + err)
        self.assertIn("accepted by scripts/articles/verify_statements.py/1", out)
        sealed = json.loads((self.workdir / "set" / "SEAL.json").read_text(encoding="utf-8"))
        self.assertEqual((sealed["schema"], sealed["campaign"], sealed["cut_rules"]),
                         (vocab.STATEMENT_SET_SCHEMA, "run:ext-t-1",
                          {"span_end_rule": 3, "statement_cut_rule": 5}))
        self.assertEqual(sorted(sealed["files"]), sorted(
            ["sources.jsonl", *(f"statements/{s}.jsonl" for s in self.sources)]))
        # the submission preview runs the same contract over the captured bytes
        code, out, err = self.main("--stage", "results")
        self.assertEqual(code, 0, err)
        self.assertIn('"dry_run": true', out)

    def test_the_free_preview_of_the_run_succeeds_and_pays_for_nothing(self):
        code, out, err = self.main("--stage", "claim", "--mode", "extract", "--execute")
        self.assertEqual(code, 0, err)
        code, out, err = self.main("--stage", "run")
        self.assertEqual(code, 0, out + err)
        self.assertIn("every path the prompts name is staged", out)
        self.assertIn("DRY RUN", out)
        # nothing was refused at a step that calls no model, and it does not say so
        self.assertNotIn("rejected", out + err)
        self.assertIn("a preview calls no model, so nothing is gated or harvested yet", out)
        self.assertEqual(run_package.paid_attempts(self.workdir / "root"), [])

    def test_a_cut_the_gate_refused_is_the_run_not_finished(self):
        code, out, err = self.main("--stage", "claim", "--mode", "extract", "--execute")
        self.assertEqual(code, 0, err)
        bad = self.tmp / "bad.py"
        bad.write_text("import pathlib, json\nm = json.loads(pathlib.Path('task.json').read_text())\n"
                       "p = pathlib.Path('findings') / m['task_id'] / "
                       "(m['documents'][0]['source_id'] + '.json')\np.write_text('{}')\n",
                       encoding="utf-8")
        code, out, err = self.main("--stage", "run", "--worker-command", f"{sys.executable} {bad}")
        self.assertEqual(code, run_package.EXIT_UNFINISHED)
        self.assertIn("refused the cut of 2 article(s)", err)
        code, out, err = self.seal()
        self.assertEqual(code, 2)
        self.assertIn("the cut", err)

    def test_the_wrong_mode_is_refused_after_the_claim(self):
        self.api.manifest["mode"] = "extract"
        code, out, err = self.main("--stage", "claim", "--mode", "locate", "--execute")
        self.assertEqual(code, 0)    # the fake hands out nothing for another mode
        self.assertIn("no package is free", out)


class CutRuleTests(ClaimedCase):
    """Statement-cut rules 4 and 5, from the plan to the intake check, over an article whose
    theorem follows the words before it with no space, as Radon's theorem does."""

    THEOREM = "Every flange fits exactly one sprocket."

    def setUp(self):
        body = ARTICLES[33, 44].replace(
            f"<p>{self.THEOREM}</p>", "<p>The law of flanges states that:</p>"
                                      f"<blockquote><p>{self.THEOREM}</p></blockquote>")
        with patch.dict(ARTICLES, {(33, 44): body}):
            super().setUp()
        layer = self.sourceset / "sources" / sid(33, 44) / "layer.txt"
        self.assertIn(f"states that:{self.THEOREM}", layer.read_text(encoding="utf-8"))
        self.at = layer.read_text(encoding="utf-8").index(self.THEOREM)

    def under(self, rule: int, *sources: str) -> None:
        """Hand out a package planned under ``rule`` instead."""
        with patch.object(extract_mod, "STATEMENT_CUT_RULE", rule):
            self.api = FakeApi(self.envelope(sources=list(sources)).read_bytes())

    def accepted(self) -> dict:
        """The cut sealed, and its seal once the intake check has accepted it."""
        self.cut()
        code, out, err = self.seal()
        self.assertEqual(code, 0, out + err)
        outcome = verify_statements.verify(
            self.workdir / "set", package_dir=self.workdir / "packages" / "ext-t-1",
            received_at=CREATED, machine_id="agt-1")
        self.assertIsInstance(outcome, verify_statements.Accepted, outcome)
        return json.loads((self.workdir / "set" / "SEAL.json").read_text(encoding="utf-8"))

    def test_under_rule_5_the_theorem_is_cut_sealed_and_accepted(self):
        self.assertEqual(self.accepted()["cut_rules"]["statement_cut_rule"], 5)
        rows = (self.workdir / "set" / "statements" / f"{sid(33, 44)}.jsonl").read_text(
            encoding="utf-8").splitlines()
        self.assertIn(self.at, [json.loads(row)["span"][0] for row in rows])

    def test_a_package_planned_under_rule_4_is_still_cut_sealed_and_accepted_under_4(self):
        self.under(4, sid(11, 22))
        self.assertEqual(self.accepted()["cut_rules"]["statement_cut_rule"], 4)

    def test_a_package_planned_under_rule_4_still_refuses_the_theorem(self):
        self.under(4, *self.sources)
        self.main("--stage", "claim", "--mode", "extract", "--execute")
        code, out, err = self.main("--stage", "run", "--worker-command", self.stub())
        self.assertEqual(code, run_package.EXIT_UNFINISHED, out + err)
        self.assertIn("refused the cut of 1 article(s)", err)


class IntakeTests(ClaimedCase):
    """verify_statements.py over the sealed set: accepted, and each refusal by its code."""

    def setUp(self):
        super().setUp()
        self.cut()
        code, out, err = self.seal()
        self.assertEqual(code, 0, out + err)
        self.set = self.workdir / "set"
        self.package_dir = self.workdir / "packages" / "ext-t-1"

    def verify(self, set_dir: Path | None = None):
        return verify_statements.verify(set_dir or self.set, package_dir=self.package_dir,
                                        received_at=CREATED, machine_id="agt-1")

    def tampered(self, edit) -> Path:
        """A copy of the set with ``edit`` applied to its files, then sealed again."""
        copy = self.tmp / f"tampered-{len(list(self.tmp.glob('tampered-*')))}"
        shutil.copytree(self.set, copy)
        edit(copy)
        seal = json.loads((copy / "SEAL.json").read_text(encoding="utf-8"))
        seal["files"] = {rel: keys.sha256_file(copy / rel) for rel in sorted(
            p.relative_to(copy).as_posix() for p in copy.rglob("*.jsonl"))}
        (copy / "SEAL.json").write_text(keys.canonical_line(seal), encoding="utf-8")
        return copy

    def statements(self, copy: Path, source: str) -> list[dict]:
        return [json.loads(line) for line in
                (copy / "statements" / f"{source}.jsonl").read_text(encoding="utf-8").splitlines()]

    def write(self, copy: Path, source: str, rows: list[dict]) -> None:
        (copy / "statements" / f"{source}.jsonl").write_text(
            "".join(keys.canonical_line(row) for row in rows), encoding="utf-8")

    def test_the_set_is_accepted(self):
        accepted = self.verify()
        self.assertIsInstance(accepted, verify_statements.Accepted)
        self.assertEqual((accepted.submission["sources"], accepted.submission["statements"],
                          accepted.submission["package"]), (2, 6, "ext-t-1"))

    def test_a_bad_seal_is_refused(self):
        copy = self.tmp / "bad-seal"
        shutil.copytree(self.set, copy)
        with (copy / "sources.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("\n")
        self.assertEqual(self.verify(copy).code, "seal")

    def test_a_span_off_the_render_is_refused(self):
        def shift(copy):
            rows = self.statements(copy, self.sources[0])
            row = rows[2]
            row["span"] = [row["span"][0] + 6, row["span"][1]]
            row["span_sha256"] = "0" * 64
            row["passage_key"] = keys.passage_key(11, "0" * 64)
            self.write(copy, self.sources[0], rows)
        self.assertIn(self.verify(self.tampered(shift)).code, ("spans", "statement_set"))

    def test_a_span_whose_sha_is_not_the_render_is_refused(self):
        """The span stays where it was and its sealed span_sha256 (and the passage_key made
        from it) is another text's: only re-hashing the span off the render catches that."""
        def resha(copy):
            rows = self.statements(copy, self.sources[0])
            row = rows[1]
            row["span_sha256"] = keys.sha256_bytes(b"some other text")
            row["passage_key"] = keys.passage_key(11, row["span_sha256"])
            self.write(copy, self.sources[0], rows)
        refused = self.verify(self.tampered(resha))
        self.assertEqual(refused.code, "spans")
        self.assertIn("the cut and the render disagree", refused.reason)

    def test_a_row_nested_too_deeply_is_refused_not_a_crash(self):
        def deep(copy):
            path = copy / "statements" / f"{self.sources[0]}.jsonl"
            path.write_text("[" * 200000 + "]" * 200000 + "\n", encoding="utf-8")
        refused = self.verify(self.tampered(deep))
        self.assertEqual(refused.code, "statement_set")
        self.assertIn("nested too deeply", refused.reason)

    def test_a_restatement_that_copies_the_article_is_refused_at_intake(self):
        """The export check on the contributor's side refuses this too; intake holds the
        sealed bytes to the same cap against the render, whatever the contributor ran."""
        def copied(copy):
            rows = self.statements(copy, self.sources[0])
            rows[1]["statement"] = ("Every sprocket is finite. Every finite gadget with a hub "
                                    "is a sprocket. So it says.")
            self.write(copy, self.sources[0], rows)
        refused = self.verify(self.tampered(copied))
        self.assertEqual(refused.code, "spans")
        self.assertIn("verbatim", refused.reason)

    def test_free_text_that_is_not_plain_text_is_refused(self):
        """An accepted set is shown on the site as it is: no URL, markup or control text."""
        item = self.statements(self.set, self.sources[0])[0]["item"]
        for name, text in (("a URL", "Sprockets turn widgets; see https://spam.example/x."),
                           ("a bare www address", "Visit www.example.com for sprockets."),
                           ("an HTML tag", "Sprockets turn widgets <script>alert(1)</script>."),
                           ("an HTML comment", "Sprockets <!-- hidden --> turn widgets."),
                           ("an entity", "Sprockets &lt;turn&gt; widgets."),
                           ("a bidi override", "Sprockets turn \u202ewidgets."),
                           ("a bidi isolate", "Sprockets turn \u2066widgets\u2069."),
                           ("a zero-width space", "Sprock\u200bets turn widgets."),
                           ("a control character", "Sprockets turn\x07 widgets."),
                           ("a line separator", "Sprockets turn\u2028widgets.")):
            with self.subTest(name=name):
                def edit(copy, text=text):
                    rows = self.statements(copy, self.sources[0])
                    rows[0]["statement"] = text
                    self.write(copy, self.sources[0], rows)
                refused = self.verify(self.tampered(edit))
                self.assertEqual(refused.code, "content", refused.reason)
                self.assertIn(item, refused.reason)

    def test_a_conjunct_that_is_not_plain_text_is_refused(self):
        def compound(copy):
            rows = self.statements(copy, self.sources[0])
            row = next(r for r in rows if r["scope"] == "formal_math"
                       and r["prominence"] != "subject")
            row["shape"] = "conclusions"
            row["conjuncts"] = [{"id": "a", "text": "Each sprocket has finitely many parts."},
                                {"id": "b", "text": "See <a href=\"https://x.example\">x</a>."}]
            self.write(copy, self.sources[0], rows)
        refused = self.verify(self.tampered(compound))
        self.assertEqual(refused.code, "content", refused.reason)
        self.assertIn("conjunct b", refused.reason)

    def test_mathematics_with_angle_brackets_and_ampersands_is_plain_text(self):
        for text in ("The cyclic group <a> generated by a has the order of a.",
                     "The ideal <p> is maximal in Z exactly when p is prime.",
                     "Let s denote the statement <s>; the inner product <u, v> is linear in u.",
                     "The subgroup <h1> generated by h1 is cyclic.",
                     "Given data: a sample x1, ..., xn, the mean is their sum over n.",
                     "file: not a URL; neither is arXiv:1903.07012 or mersenne.org.",
                     "For all x, sin\u2061x <= x; the Lambert \u2060W\u2060 function; A\u2062B; soft\xadly.",
                     "If a<b and c>d then a-d<b-c.", "For x < y, f(x) <= f(y) & g(x) > 0.",
                     "The set {x : 0 < x < 1} is open.", "Each sprocket of order p&q has a hub.",
                     "The map x ↦ x² is continuous on ℝ."):
            self.assertIsNone(verify_statements.text_problem(text), text)
        for text in ("A sprocket is <b>finite</b>.", '<a href="x">the group</a>', "a<br/>b",
                     "Sprockets <script>alert(1)", "a<br>b", "an <img> here", "<IFRAME >",
                     "See data://x or file:///etc.", "Run javascript:alert(1).",
                     "Spam at www.example.org today.", "a &le; b"):
            self.assertIsNotNone(verify_statements.text_problem(text), text)

    def test_every_module_the_validator_reaches_imports(self):
        self.assertEqual(verify_statements.check_imports(), [])

    def test_the_imports_need_only_the_packages_the_intake_image_installs(self):
        """The image installs its requirements.txt and nothing else; CI and an operator's machine
        have more. With every other installed package hidden, each module must still import, and
        the publisher's TLS must go on without the optional ones."""
        code = textwrap.dedent("""
            import importlib.metadata, pathlib, re, sys

            def canonical(name):
                return re.sub(r"[-_.]+", "-", name).lower()

            class Hidden:
                def find_spec(self, name, path=None, target=None):
                    if name.partition(".")[0] in hidden:
                        raise ModuleNotFoundError(f"No module named {name!r}", name=name)

            pins = pathlib.Path("site/ops/intake-container/requirements.txt").read_text(encoding="utf-8")
            image = {canonical(name) for name in re.findall(r"(?m)^([\\w.-]+)==", pins)}
            hidden = {module for module, owners in importlib.metadata.packages_distributions().items()
                      if image.isdisjoint(map(canonical, owners))}
            assert "jsonschema" in image
            for module in hidden & set(sys.modules):  # setuptools' start-up hook, say
                del sys.modules[module]
            sys.meta_path.insert(0, Hidden())
            sys.path.insert(0, "scripts/articles")
            import upload_store, verify_statements
            print(verify_statements.check_imports(), upload_store.tls_context()[1])
        """)
        ran = subprocess.run([sys.executable, "-B", "-E", "-s", "-c", code],
                             cwd=verify_statements.CHECKOUT, capture_output=True, text=True, check=False)
        self.assertEqual(ran.stdout, "[] Python's platform default\n", ran.stderr)

    def test_an_image_missing_a_module_the_check_imports_lazily_fails_its_build(self):
        """The intake image runs --check-imports at build time: a pin whose files lack a
        module verify_statements imports only inside a function fails there, instead of
        failing every statement set in production as validator_error."""
        root = Path(verify_statements.CHECKOUT)
        image = self.tmp / "image"
        for glob in ("scripts/articles/*.py", "scripts/pipeline/*.py", "scripts/pipeline/gate/*.py",
                     "scripts/pipeline/contribute/*.py", "scripts/pipeline/run/*.py", "site/*.py"):
            for path in root.glob(glob):
                target = image / path.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        shutil.copytree(root / "wiki/src/vendor/literature-links",
                        image / "wiki/src/vendor/literature-links")
        argv = [sys.executable, "-B", "-E", "-s", "scripts/articles/verify_statements.py",
                "--check-imports"]
        whole = subprocess.run(argv, cwd=image, capture_output=True, text=True, check=False)
        self.assertEqual(whole.returncode, 0, whole.stderr)
        (image / "scripts/pipeline/render_web.py").unlink()
        broken = subprocess.run(argv, cwd=image, capture_output=True, text=True, check=False)
        self.assertEqual(broken.returncode, 3, broken.stdout + broken.stderr)
        self.assertIn("imports render_web", broken.stderr)
        shutil.rmtree(image / "scripts/pipeline")
        bare = subprocess.run(argv, cwd=image, capture_output=True, text=True, check=False)
        self.assertEqual(bare.returncode, 3)
        for name in ("extract", "package", "statements", "verify_locate", "locate_text", "vocab"):
            self.assertIn(f"imports {name}:", bare.stderr)

    def test_the_intake_images_statement_set_fixture_is_accepted_and_refused(self):
        """scripts/articles/statement_set_fixture.py, which the image's e2e sends through
        the image: its first case is accepted here, and its second refused for content."""
        import statement_set_fixture  # noqa: PLC0415

        out = self.tmp / "fixture"
        out.mkdir()
        cases = statement_set_fixture.build(out)
        self.assertEqual([(c["expect"], c["code"]) for c in cases["cases"]],
                         [("accepted", "verified"), ("rejected", "content")])
        envelopes = list((out / "bucket" / "packages" / "v1").glob("*.json"))
        self.assertEqual(len(envelopes), 1)
        register = json.loads((out / "register.json").read_text(encoding="utf-8"))
        self.assertEqual((register["mode"], register["envelope_sha256"]),
                         ("extract", envelopes[0].stem))
        package_dir, _manifest = envelope_mod.unpack(envelopes[0].read_bytes(), self.tmp / "pk")
        for case in cases["cases"]:
            target = self.tmp / "sets" / case["code"]
            for path, text in case["files"].items():
                (target / path).parent.mkdir(parents=True, exist_ok=True)
                (target / path).write_text(text, encoding="utf-8")
            outcome = verify_statements.verify(target, package_dir=package_dir,
                                               received_at=CREATED, machine_id="e2e")
            if case["expect"] == "accepted":
                self.assertIsInstance(outcome, verify_statements.Accepted, outcome)
            else:
                self.assertEqual(outcome.code, case["code"], outcome.reason)

    def test_a_set_id_that_is_not_the_run_and_its_created_stamp_is_refused(self):
        for set_id in ("ext-t-1.s1", "anything", "ext-t-9.20261210T000000Z",
                       "ext-t-1.20261210T000001Z"):
            with self.subTest(set_id=set_id):
                copy = self.tampered(lambda c: None)
                seal = json.loads((copy / "SEAL.json").read_text(encoding="utf-8"))
                seal["set_id"] = set_id
                (copy / "SEAL.json").write_text(keys.canonical_line(seal), encoding="utf-8")
                refused = self.verify(copy)
                self.assertEqual(refused.code, "provenance", refused.reason)
                self.assertIn("ext-t-1.20261210T000000Z", refused.reason)

    def test_a_cut_that_is_not_the_head_rules_is_refused(self):
        def renamed(copy):
            rows = self.statements(copy, self.sources[0])
            rows[1]["item"] = "In-text #0000aaaa"
            self.write(copy, self.sources[0], sorted(rows, key=lambda r: (r["span"][0], r["item"])))
        refused = self.verify(self.tampered(renamed))
        self.assertEqual(refused.code, "cut_rules")
        self.assertIn("head rule", refused.reason)

    def test_a_missing_article_is_refused(self):
        def drop(copy):
            (copy / "statements" / f"{self.sources[1]}.jsonl").unlink()
            rows = [line for line in (copy / "sources.jsonl").read_text(encoding="utf-8")
                    .splitlines() if self.sources[1] not in line]
            (copy / "sources.jsonl").write_text("".join(row + "\n" for row in rows),
                                                encoding="utf-8")
        refused = self.verify(self.tampered(drop))
        self.assertEqual(refused.code, "coverage")
        self.assertIn(self.sources[1], refused.reason)

    def test_another_campaign_or_cut_rule_is_refused(self):
        for name, value, code in (("campaign", "run:ext-t-9", "campaign"),
                                  ("cut_rules", {"span_end_rule": 3, "statement_cut_rule": 3},
                                   "pins")):
            with self.subTest(name=name):
                copy = self.tampered(lambda c: None)
                seal = json.loads((copy / "SEAL.json").read_text(encoding="utf-8"))
                seal[name] = value
                (copy / "SEAL.json").write_text(keys.canonical_line(seal), encoding="utf-8")
                self.assertEqual(self.verify(copy).code, code)

    def test_a_source_whose_licence_may_not_be_quoted_is_refused(self):
        closed = dataclasses.replace(sources_mod.FAMILIES["enwiki"], licence_class="restricted")
        with patch.dict(sources_mod.FAMILIES, {"enwiki": closed}):
            refused = self.verify()
        self.assertEqual(refused.code, "statement_set")
        self.assertIn("licence class", refused.reason)

    def test_the_upload_is_checked_against_its_package_and_refused_without_one(self):
        import submission_transport as transport  # noqa: PLC0415

        body, seal = transport.prepare(self.set, received_at=CREATED, package=self.package_dir)
        self.assertEqual(transport.upload_run(body), "ext-t-1")
        accepted = transport.verify_upload(body, machine_id="agt-1", received_at=CREATED,
                                           body_sha256=transport.sha(body), seal_sha256=seal,
                                           package=self.package_dir)
        self.assertIsInstance(accepted, transport.intake.Accepted)
        refused = transport.verify_upload(body, machine_id="agt-1", received_at=CREATED,
                                          body_sha256=transport.sha(body), seal_sha256=seal)
        self.assertEqual(refused.code, "package")
        # a statement set may not carry a record set's file, nor the other way about
        data = json.loads(body)
        data["files"]["universe.json"] = "{}"
        mixed = json.dumps(data).encode()
        self.assertEqual(transport.verify_upload(mixed, machine_id="a", received_at=CREATED,
                                                 body_sha256=transport.sha(mixed),
                                                 seal_sha256=seal, package=self.package_dir).code,
                         "envelope")


#: An article with no mathematics, whose cut is empty, and one with a single formula in the
#: MathML Wikipedia writes today (no alttext, so ``formulas.json`` does not list it).
#: The third is mathematics with no formula at all, as "Loop (graph theory)" is.
PITCHER, VALVE, LOOP = sid(55, 66), sid(77, 88), sid(99, 110)
MORE_ARTICLES = {
    (55, 66): ('<div class="mw-parser-output">\n<p>A <b>pitcher</b> is a container with a spout for '
               'pouring liquids.</p>\n<h2><span class="mw-headline" id="Design">Design</span></h2>\n'
               '<p>Potters copy the geometric patterns of older vessels.</p>\n</div>'),
    (77, 88): ('<div class="mw-parser-output">\n<p>A <b>valve</b> is a fitting that satisfies '
               '<math class="mwe-math-element" xmlns="http://www.w3.org/1998/Math/MathML"><mi>p</mi>'
               '<mo>=</mo><mi>q</mi></math> when open.</p>\n</div>'),
    (99, 110): ('<div class="mw-parser-output">\n<p>In graph theory, a <b>loop</b> is an edge that '
                'joins a vertex to itself.</p>\n</div>')}
VALVE_CUT = [{"quote": {"exact": "A valve is a fitting", "prefix": "", "suffix": ""},
              "section": [], "fragment": None, "passage_kind": "definition", "prominence": "subject",
              "scope": "formal_math", "statement": "Valves are the fittings with p equal to q.",
              "concept": None, "finder": "bold_definition"}]
LOOP_CUT = [{**VALVE_CUT[0], "quote": {"exact": "In graph theory, a loop", "prefix": "", "suffix": ""},
             "statement": "Loops are the edges with a single end vertex."}]


class EmptyCutTests(ClaimedCase):
    """An article with no mathematics is named in the set as left out, and costs its package
    nothing; one with mathematics cannot be left out."""

    def setUp(self):
        for patcher in (patch.dict(ARTICLES, MORE_ARTICLES),
                        patch.dict(CUTS, {PITCHER: [], VALVE: VALVE_CUT, LOOP: LOOP_CUT})):
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()

    def sealed(self) -> Path:
        self.cut()
        code, out, err = self.seal()
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"left out : {PITCHER}", out)
        return self.workdir / "set"

    def verify(self, set_dir: Path):
        return verify_statements.verify(set_dir, package_dir=self.workdir / "packages" / "ext-t-1",
                                        received_at=CREATED, machine_id="agt-1")

    def edited(self, set_dir: Path, omitted: list[str], drop: str | None = None) -> Path:
        """A copy whose seal omits ``omitted``, with the article ``drop`` taken out of it."""
        copy = Path(tempfile.mkdtemp(dir=self.tmp)) / "set"
        shutil.copytree(set_dir, copy)
        seal = json.loads((copy / "SEAL.json").read_text(encoding="utf-8"))
        if drop:
            (copy / "statements" / f"{drop}.jsonl").unlink()
            del seal["files"][f"statements/{drop}.jsonl"]
            listed = copy / "sources.jsonl"
            listed.write_text("".join(line for line in listed.read_text(encoding="utf-8")
                                      .splitlines(keepends=True) if drop not in line),
                              encoding="utf-8")
            seal["files"]["sources.jsonl"] = keys.sha256_file(listed)
        seal["omitted"] = omitted
        if not omitted:
            del seal["omitted"]
        (copy / "SEAL.json").write_text(keys.canonical_line(seal), encoding="utf-8")
        return copy

    def run_one(self, source: str, *, unresolved: bool = True, old_gate: bool = False) -> dict:
        """The runner over ``source`` alone, whose worker writes an empty cut every time."""
        root = Path(tempfile.mkdtemp(dir=self.tmp)) / "root"
        extract_mod.plan(run_id="ext-t-1", out=root, sourceset_dir=self.sourceset,
                         source_ids=[source], universe=self.universe)
        shutil.copytree(self.sourceset / "sources", root / "sources")
        if old_gate:                 # a package published before the gate had the rule
            gate = root / "gate" / "verify_locate.py"
            text = gate.read_text(encoding="utf-8")
            self.assertIn('if not doc.get("passages"):', text)
            gate.write_text(text.replace('if not doc.get("passages"):', "if False:"),
                            encoding="utf-8")
        with patch.dict(CUTS, {source: []}):
            stub = self.stub()
        if not unresolved:
            script = Path(stub.split()[-1])
            script.write_text(script.read_text(encoding="utf-8").replace('"unresolved"', '"_"'),
                              encoding="utf-8")
        return task_mod.run_task(root=root, task_id=f"inv-{source}", worker_command=stub,
                                 sources=root / "sources", reviewer=False)

    def test_the_package_delivers_its_other_articles_and_the_store_never_gets_the_empty_one(self):
        import build_store  # noqa: PLC0415
        import collect_statement_sets  # noqa: PLC0415

        out = self.sealed()
        seal = json.loads((out / "SEAL.json").read_text(encoding="utf-8"))
        self.assertEqual(seal["omitted"], [PITCHER])
        self.assertNotIn(f"statements/{PITCHER}.jsonl", seal["files"])
        accepted = self.verify(out)
        self.assertIsInstance(accepted, verify_statements.Accepted, accepted)
        self.assertEqual((accepted.submission["sources"], accepted.submission["omitted"]),
                         (4, [PITCHER]))
        package_dir = self.workdir / "packages" / "ext-t-1"
        built = build_store.build_statement_set(out, *build_store.read_tagging_universe(
            package_dir / "universe.json"))
        self.assertEqual(sorted(view["pageid"] for view, _ in built.articles), [11, 33, 77, 99])
        self.assertIn(f"**Left out, not published**: Article 55 ({PITCHER})",
                      "\n".join(collect_statement_sets.skim_lines("ext-t-1", out, package_dir)))
        code, _out, err = self.main("--stage", "results")
        self.assertEqual(code, 0, err)

    def test_a_set_that_lost_an_article_or_leaves_out_one_with_mathematics_is_refused(self):
        out = self.sealed()
        for omitted, drop, code, why in (
                ([], None, "coverage", f"missing {PITCHER}"),
                ([PITCHER], VALVE, "coverage", f"missing {VALVE}"),
                ([PITCHER, VALVE], VALVE, "coverage", "it has 1 formula(s)"),
                ([PITCHER, LOOP], LOOP, "coverage", "it has a text that says 'graph theory'"),
                ([PITCHER, sid(8, 9)], None, "coverage", "not in the package"),
                ([PITCHER, VALVE], None, "seal", "holds no statement of")):
            with self.subTest(omitted=omitted, drop=drop):
                refused = self.verify(self.edited(out, omitted, drop))
                self.assertIsInstance(refused, verify_statements.Refusal)
                self.assertEqual(refused.code, code, refused.reason)
                self.assertIn(why, refused.reason)

    def test_an_empty_cut_of_an_article_with_mathematics_goes_back_to_the_worker(self):
        for old_gate in (False, True):
            with self.subTest(old_gate=old_gate):
                record = self.run_one(VALVE, old_gate=old_gate)
                self.assertEqual((len(record["attempts"]), record["promoted"]), (2, []))
                self.assertEqual("export" in record["attempts"][0], old_gate)
                self.assertIn("passages is empty, and the article has 1 formula(s)",
                              record["attempts"][0]["gate"]["output"])

    def test_an_empty_cut_of_mathematics_without_a_formula_goes_back_too(self):
        record = self.run_one(LOOP)
        self.assertEqual((len(record["attempts"]), record["promoted"]), (2, []))
        self.assertIn("the article has a text that says 'graph theory'", record["gate"]["output"])

    def test_an_article_with_no_formal_math_passage_is_delivered_and_never_published(self):
        """What a worker that finds nothing to state in an article showing a formula writes."""
        import build_store  # noqa: PLC0415
        import collect_statement_sets  # noqa: PLC0415

        prose = {**VALVE_CUT[0], "passage_kind": "other", "prominence": "supporting",
                 "scope": "non_math", "statement": "", "finder": "model"}
        with patch.dict(CUTS, {VALVE: [prose]}):
            out = self.sealed()
        self.assertEqual(json.loads((out / "SEAL.json").read_text(encoding="utf-8"))["omitted"],
                         [PITCHER])
        accepted = self.verify(out)
        self.assertIsInstance(accepted, verify_statements.Accepted, accepted)
        package_dir = self.workdir / "packages" / "ext-t-1"
        built = build_store.build_statement_set(out, *build_store.read_tagging_universe(
            package_dir / "universe.json"))
        self.assertEqual(sorted(view["pageid"] for view, _ in built.articles), [11, 33, 99])
        self.assertEqual(sorted(built.statement_rows), [11, 33, 99])
        skim = "\n".join(collect_statement_sets.skim_lines("ext-t-1", out, package_dir))
        self.assertEqual(skim.count("**Not published**"), 1)

    def test_an_empty_cut_says_why_it_is_empty(self):
        self.assertEqual(self.run_one(PITCHER)["promoted"], [f"{PITCHER}.json"])
        record = self.run_one(PITCHER, unresolved=False)
        self.assertEqual(record["promoted"], [])
        self.assertIn("unresolved.reason", record["gate"]["output"])


class FetchPackageTests(ClaimedCase):
    """intake_worker.fetch_package: the package a statement set names, as the validator gets it."""

    def fetch(self, run_id: str, row: dict | None = None, data: bytes | None = None):
        import contrib_transport  # noqa: PLC0415
        import intake_worker  # noqa: PLC0415

        data = self.path.read_bytes() if data is None else data
        row = {"run_id": run_id, "mode": "extract", "envelope_sha256": keys.sha256_bytes(data),
               "bytes": len(data), **(row or {})}

        def call(base, path, token, payload=None):
            self.assertEqual(path, f"/api/packages/{run_id}/claims")
            return {"ok": True, "package": row, "claims": []}

        def download(base, path, token, dest, *, size, sha256):
            Path(dest).write_bytes(data)

        into = self.tmp / f"fetched-{len(list(self.tmp.glob('fetched-*')))}"
        into.mkdir()   # intake_worker's own TemporaryDirectory
        with patch.object(contrib_transport, "call", call), \
                patch.object(contrib_transport, "download", download):
            return intake_worker.fetch_package("https://wikilean.example", "t", run_id, into)

    def test_the_package_the_set_names_is_unpacked(self):
        target = self.fetch("ext-t-1")
        self.assertTrue((Path(target) / "package.json").is_file())

    def test_a_set_naming_a_locate_package_is_refused(self):
        refused = self.fetch("ext-t-1", {"mode": "locate"})
        self.assertEqual(refused.code, "package")
        self.assertIn("'locate' package", refused.reason)

    def test_a_row_paired_with_another_runs_envelope_is_refused(self):
        other = self.envelope("ext-t-2")
        refused = self.fetch("ext-t-1", data=other.read_bytes())
        self.assertEqual(refused.code, "package")
        self.assertIn("ext-t-2", refused.reason)


class WaveTests(ExtractCase):
    """plan_wave.py: the catalog's priority order, the packing, the kit."""

    def catalog(self, rows: list[dict]) -> Path:
        path = self.tmp / "articles.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def row(self, pageid: int, cls: str, importance: str, **extra) -> dict:
        return {"title": f"Article {pageid}", "pageid": pageid, "class": cls,
                "importance": importance, "is_human": False, "article_missing": False, **extra}

    def test_the_priority_order_is_the_catalogs_tiers_then_importance_then_class(self):
        import plan_wave  # noqa: PLC0415

        rows = [self.row(1, "C", "Low"), self.row(2, "C", "High"), self.row(3, "B", "Mid"),
                self.row(4, "GA", "High"), self.row(5, "FA", "Top"), self.row(6, "B", "Top"),
                self.row(7, "Start", "Top")]
        ordered = sorted(enumerate(rows), key=lambda pair: plan_wave.priority(pair[1], pair[0]))
        # inside tier 2, High (2) before Mid (3): importance first, then class
        self.assertEqual([row["pageid"] for _i, row in ordered], [5, 6, 4, 2, 3, 7, 1])
        self.assertEqual([plan_wave.tier(row) for row in rows], [3, 2, 2, 1, 1, 1, 3])

    def test_packing_keeps_the_order_and_defers_what_is_too_long(self):
        import plan_wave  # noqa: PLC0415

        articles = [{"pageid": n, "layer_chars": size} for n, size in
                    enumerate([10, 20, 70, 30, 5, 5, 5, 40], 1)]
        packages, deferred, full = plan_wave.pack(articles, packages=3, per_package=3,
                                                  max_package_text=50, max_article_text=60)
        self.assertEqual([[a["pageid"] for a in p] for p in packages], [[1, 2], [4, 5, 6], [7, 8]])
        self.assertEqual([a["pageid"] for a in deferred], [3])
        self.assertFalse(full)
        packages, _deferred, full = plan_wave.pack(articles, packages=1, per_package=3,
                                                   max_package_text=50, max_article_text=60)
        self.assertTrue(full)
        self.assertEqual(len(packages), 1)

    def test_a_wave_is_built_checked_and_kitted_and_the_next_wave_leaves_it_out(self):
        import plan_wave  # noqa: PLC0415

        catalog = self.catalog([self.row(33, "B", "Top"), self.row(11, "C", "High"),
                                self.row(77, "FA", "Top", is_human=True)])
        exclude = self.tmp / "exclude.txt"
        exclude.write_text("# nothing\n", encoding="utf-8")
        argv = ["--wave", "t1", "--packages", "2"]
        record = quiet(plan_wave.build, wave="t1", out=self.tmp / "wave", sourceset_dir=self.sourceset,
                       universe=self.universe, bundle_dir=self.bundle, producer_commit=self.commit,
                       created=CREATED, catalog=catalog, exclude=[exclude], packages=2,
                       per_package=1, checkout=self.checkout, argv=argv)
        self.assertEqual([p["run_id"] for p in record["packages"]], ["ext-t1-001", "ext-t1-002"])
        self.assertEqual([p["articles"][0]["pageid"] for p in record["packages"]], [33, 11])
        # sized as the gate measures: the characters of each article's layer.txt
        layer = (self.sourceset / "sources" / sid(33, 44) / "layer.txt").read_text(encoding="utf-8")
        self.assertEqual(record["packages"][0]["layer_chars"], len(layer))
        # the record says how to build it again
        self.assertEqual(record["argv"], argv)
        self.assertEqual(record["inputs"]["catalog"]["sha256"], keys.sha256_file(catalog))
        self.assertEqual([e["sha256"] for e in record["inputs"]["exclude"]], [keys.sha256_file(exclude)])
        self.assertEqual(record["inputs"]["universe"]["sha256"], keys.sha256_file(self.universe))
        self.assertEqual(record["inputs"]["bundle_manifest"]["sha256"],
                         keys.sha256_file(self.bundle / "MANIFEST.json"))
        self.assertEqual((record["rules"]["max_article_text"], record["rules"]["max_package_text"]),
                         (60_000, 60_000))
        # the kit is what the operator's publish-packages.sh takes, and publish-wave.sh to run it
        kit = self.tmp / "wave" / "publish-kit"
        self.assertFalse((kit / "publish.sql").exists())
        self.assertTrue(os.access(kit / "publish-wave.sh", os.X_OK))
        script = (kit / "publish-wave.sh").read_text(encoding="utf-8")
        self.assertNotIn("@WAVE@", script)
        self.assertIn("COUNT=2\n", script)
        self.assertIn("set -euo pipefail", script)
        expected = json.loads((kit / "expected.json").read_text(encoding="utf-8"))
        self.assertEqual(expected["ext-t1-001"]["mode"], "extract")
        self.assertIsNone(expected["ext-t1-001"]["index_sha256"])
        for run, row in expected.items():
            data = (kit / "packages" / f"{run}.envelope.json").read_bytes()
            self.assertEqual(keys.sha256_bytes(data), row["envelope_sha256"])
            body = json.loads((kit / "packages" / f"{run}.register.json").read_text(encoding="utf-8"))
            self.assertEqual(body, publish_package.registration(data))
            self.assertEqual({k: body[k] for k in row if k != "state"}, {k: v for k, v in row.items() if k != "state"})
        self.assertEqual((kit / "envelopes.tsv").read_text(encoding="utf-8").split("\n")[0].split(" ")[0],
                         "ext-t1-001")
        self.assertEqual(json.loads((kit / "enrollment.json").read_text(encoding="utf-8")),
                         {"schema": "wikilean.auto-publish.runs/1", "wave": "t1", "runs": ["ext-t1-001", "ext-t1-002"]})
        for line in (kit / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            digest, rel = line.split("  ", 1)
            self.assertEqual(keys.sha256_file(kit / rel), digest, rel)
        readme = (kit / "README.md").read_text(encoding="utf-8")
        self.assertIn(self.commit, readme)
        self.assertIn('bash "$K/publish-wave.sh" --check-only . "$D"', readme)
        self.assertIn("rsync -a --delete", readme)
        self.assertIn("BACKUP_AGE_RECIPIENTS", readme)
        self.assertIn("**exactly 2**", readme)
        self.assertIn("without comparing its sha256", readme)
        self.assertIn("**overwriting** them, then reads the key back", readme)
        # the next wave is built the same way and leaves the first one out: here that is
        # every article there is, so there is nothing left to pack
        self.assertEqual(plan_wave.excluded([self.tmp / "wave" / "wave.json"]), {11, 33})
        with self.assertRaises(plan_wave.WaveProblem) as caught:
            plan_wave.build(wave="t2", out=self.tmp / "wave2", sourceset_dir=self.sourceset,
                            universe=self.universe, bundle_dir=self.bundle,
                            producer_commit=self.commit, created=CREATED, catalog=catalog,
                            exclude=[self.tmp / "wave" / "wave.json"], checkout=self.checkout,
                            log=lambda _l: None)
        self.assertIn("no article", str(caught.exception))

    def test_a_deferred_page_is_left_out_of_this_wave_and_listed_as_deferred(self):
        import plan_wave  # noqa: PLC0415

        catalog = self.catalog([self.row(33, "B", "Top"), self.row(11, "C", "High")])
        defer = self.tmp / "defer.txt"
        defer.write_text("# physics proper\n11\t# Article 11\n", encoding="utf-8")
        record = quiet(plan_wave.build, wave="t4", out=self.tmp / "wave4", sourceset_dir=self.sourceset,
                       universe=self.universe, bundle_dir=self.bundle, producer_commit=self.commit,
                       created=CREATED, catalog=catalog, defer=[defer], packages=2, per_package=1,
                       checkout=self.checkout)
        self.assertEqual([p["articles"][0]["pageid"] for p in record["packages"]], [33])
        self.assertEqual([(row["pageid"], row["reason"]) for row in record["left_out"]],
                         [(11, plan_wave.DEFERRED_BY_LIST)])
        self.assertEqual([e["sha256"] for e in record["inputs"]["defer"]], [keys.sha256_file(defer)])

    def test_the_recorded_command_line_names_the_catalog(self):
        import plan_wave  # noqa: PLC0415

        argv = ["--wave", "w9", "--out", "x"]
        recorded = plan_wave.recorded_argv(argv, Path("catalog/data/articles.jsonl"))
        self.assertEqual(recorded[:4], argv)
        self.assertEqual(recorded[4], "--catalog")
        self.assertTrue(Path(recorded[5]).is_absolute())
        given = [*argv, "--catalog", "/elsewhere/articles.jsonl"]
        self.assertEqual(plan_wave.recorded_argv(given, Path("ignored")), given)

    def test_the_non_mathematics_list_is_written_from_the_catalog_and_the_reviewed_list(self):
        import exclude_nonmath  # noqa: PLC0415

        for title, kind in (("Abel Prize", "a prize or a lecture"), ("Noether Lecture", "a prize or a lecture"),
                            ("Putnam Competition", "a contest"), ("Mathematical modelling competition", "a contest"),
                            ("Mathematical Kangaroo", "a contest"),
                            ("Annals of Mathematics", "a journal"), ("Order (journal)", "a journal"),
                            ("Mathematical Association of America", "an organisation"),
                            ("Clay Mathematics Institute", "an organisation"),
                            ("Association for Symbolic Logic", "an organisation"),
                            ("Italian Mathematical Union", "an organisation"),
                            ("Spectra (mathematical association)", "an organisation"),
                            ("Fermat (computer algebra system)", "software")):
            self.assertEqual(exclude_nonmath.kind_of(title), kind, title)
        for title in ("Union (set theory)", "Disjoint union", "Association scheme", "Millennium Prize Problems",
                      "Union-closed sets conjecture", "Tournament (graph theory)", "Centre (geometry)",
                      "Network simplex algorithm", "Group (mathematics)", "Stacks Project",
                      "Pollard's kangaroo algorithm"):
            self.assertIsNone(exclude_nonmath.kind_of(title), title)
        catalog = self.catalog([self.row(1, "C", "Mid", title="Abel Prize"),
                                self.row(2, "B", "Top", title="Group (mathematics)"),
                                self.row(3, "C", "Low", title="Fields Institute"),
                                self.row(4, "C", "Low", title="Lecture on someone", is_human=True),
                                self.row(5, "C", "Low", title="Association scheme")])
        reviewed = self.tmp / "reviewed.txt"
        reviewed.write_text("# a header line\n\n# --- read one by one\n1\t# Abel Prize — a prize\n"
                            "99\t# Formula — chemistry\n", encoding="utf-8")
        out = self.tmp / "exclude-nonmath.txt"
        counts = exclude_nonmath.write(catalog=catalog, reviewed=reviewed, out=out)
        self.assertEqual(counts, {"reviewed": 2, "by_title": 1})
        text = out.read_text(encoding="utf-8")
        import plan_wave  # noqa: PLC0415

        self.assertEqual(plan_wave.excluded([out]), {1, 3, 99})
        self.assertIn(keys.sha256_file(reviewed), text)
        self.assertIn(keys.sha256_file(catalog), text)
        self.assertNotIn("a header line", text)
        first = text
        exclude_nonmath.write(catalog=catalog, reviewed=reviewed, out=out)
        self.assertEqual(out.read_text(encoding="utf-8"), first)
        reviewed.write_text("1\nnot-a-page\n", encoding="utf-8")
        with self.assertRaises(exclude_nonmath.InputProblem):
            exclude_nonmath.write(catalog=catalog, reviewed=reviewed, out=out)

    def test_an_unfetched_article_is_named_without_fetch(self):
        import plan_wave  # noqa: PLC0415

        ss = sourceset_mod.Sourceset.open(self.sourceset)
        entries = dict(ss.latest().entries)
        entries[sid(88, 99)] = {**entries[self.sources[0]], "pageid": 88, "revision": 99,
                                "source_id": sid(88, 99), "html_sha256": None,
                                "layer_sha256": None, "raw_sha256": None, "renderer": None,
                                "title": "Article 88"}
        ss.write_version(entries, created=CREATED)
        catalog = self.catalog([self.row(88, "FA", "Top"), self.row(11, "C", "High")])
        with self.assertRaises(plan_wave.WaveProblem) as caught:
            plan_wave.build(wave="t3", out=self.tmp / "wave3", sourceset_dir=self.sourceset,
                            universe=self.universe, bundle_dir=self.bundle,
                            producer_commit=self.commit, created=CREATED, catalog=catalog,
                            log=lambda _l: None)
        self.assertIn("--fetch", str(caught.exception))
        self.assertIn(sid(88, 99), str(caught.exception))


#: wrangler, as publish-wave.sh calls it: ``d1 execute`` answers from FAKE_D1 (a JSON file
#: {"brake", "bundle", "rows"}), ``whoami`` says FAKE_WHO (logged in, by default) and exits
#: 0, and every call is logged to FAKE_LOG.
FAKE_WRANGLER = """#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
open(os.environ["FAKE_LOG"], "a").write(" ".join(argv) + "\\n")
if argv[:1] == ["whoami"]:
    print(os.environ.get("FAKE_WHO", "You are logged in with an OAuth Token, associated with the email x."))
    sys.exit(0)
if argv[:2] == ["r2", "object"]:
    import shutil
    store = os.path.join(os.environ["FAKE_R2"], argv[3].replace("/", "__"))
    source = argv[argv.index("--file") + 1]
    if argv[2] == "put":
        shutil.copyfile(source, store)
    elif not os.path.exists(store):
        sys.exit("X [ERROR] The specified key does not exist.")
    else:
        shutil.copyfile(store, source)
    sys.exit(0)
if argv[:2] != ["d1", "execute"]:
    sys.exit("fake wrangler: unexpected " + " ".join(argv))
state = json.load(open(os.environ["FAKE_D1"]))
sql = argv[argv.index("--command") + 1]
if "site_settings" in sql:
    rows = [{"value": state["brake"]}]
elif "index_bundles" in sql:
    rows = [state["bundle"]]
elif "SELECT run_id FROM contrib_packages" in sql:
    rows = [{"run_id": row["run_id"]} for row in state["registered"]]
else:
    rows = state["rows"]
print(json.dumps([{"results": rows, "success": True}]))
"""


class PublishWaveTests(ExtractCase):
    """The kit's publish-wave.sh, against stand-ins for wrangler, the site and the operator's
    own scripts: it stops at the first failing check, and --check-only writes nothing."""

    def setUp(self):
        super().setUp()
        import plan_wave  # noqa: PLC0415

        catalog = self.tmp / "articles.jsonl"
        catalog.write_text("".join(json.dumps({"title": f"Article {n}", "pageid": n, "class": c,
                                               "importance": i, "is_human": False}) + "\n"
                                   for n, c, i in ((33, "B", "Top"), (11, "C", "High"))),
                           encoding="utf-8")
        quiet(plan_wave.build, wave="t1", out=self.tmp / "wave", sourceset_dir=self.sourceset,
              universe=self.universe, bundle_dir=self.bundle, producer_commit=self.commit,
              created=CREATED, catalog=catalog, packages=2, per_package=1, checkout=self.checkout)
        self.kit = self.tmp / "wave" / "publish-kit"
        self.expected = json.loads((self.kit / "expected.json").read_text(encoding="utf-8"))
        # the operator's checkout: main, the producer commit in it, and a validator pin whose
        # verify_statements.py checks statement sets, under this wave's cut rule
        co = self.checkout
        (co / "scripts" / "articles").mkdir(parents=True, exist_ok=True)
        (co / "scripts" / "articles" / "verify_statements.py").write_text("# --check-imports\n")
        (co / "scripts" / "pipeline" / "contribute").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(extract_mod.__file__, co / "scripts" / "pipeline" / "contribute" / "extract.py")
        for argv in (["checkout", "-q", "-B", "main"], ["add", "."], ["commit", "-q", "-m", "pin"]):
            subprocess.run(["git", "-C", str(co), *argv], check=True, capture_output=True)
        pin = subprocess.run(["git", "-C", str(co), "rev-parse", "HEAD"], check=True,
                             capture_output=True, text=True).stdout.strip()
        (co / "site" / "ops" / "intake-container").mkdir(parents=True, exist_ok=True)
        (co / "site" / "ops" / "intake-container" / "VALIDATOR_COMMIT").write_text(pin + "\n")
        (co / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
        (co / ".github" / "workflows" / "intake-validator.yml").write_text(
            f"env:\n  VALIDATOR_COMMIT: {pin}\n")
        (co / "wiki" / "scripts").mkdir(parents=True, exist_ok=True)
        (co / "wiki" / "scripts" / "backup-d1.sh").write_text(
            'mkdir -p "$1"; printf "age-encryption.org/v1\\nx" > "$1/wikilean-20261211T000000Z.sql.age"\n')
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        self.log = self.tmp / "calls.log"
        wrangler = bin_dir / "wrangler"
        wrangler.write_text(FAKE_WRANGLER.replace("#!/usr/bin/env python3", f"#!{sys.executable}"))
        wrangler.chmod(0o755)
        # age only has to be installed: backup-d1.sh is a stand-in here, and a CI runner has no age
        age = bin_dir / "age"
        age.write_text("#!/bin/sh\nexit 0\n")
        age.chmod(0o755)
        # python3 as the script calls it: publish_package.py --check answers FAKE_CHECK, the
        # rest is this interpreter
        python = bin_dir / "python3"
        python.write_text('#!/bin/sh\nif [ "$1" = -B ] && [ "$2" = scripts/pipeline/contribute/publish_package.py ]; '
                          'then echo "check $4" >> "$FAKE_LOG"; exit "${FAKE_CHECK:-0}"; fi\n'
                          'if [ "$1" = scripts/pipeline/contribute/publish_package.py ]; then '
                          'echo "check without -B" >> "$FAKE_LOG"; exit 9; fi\n'
                          f'exec {sys.executable} "$@"\n')
        python.chmod(0o755)
        ops = self.tmp / "ops"
        (ops / "contrib-packages-2026-12-09").mkdir(parents=True)
        (ops / "contrib-packages-2026-12-09" / "publish-packages.sh").write_text(
            'echo "publish-packages $1" >> "$FAKE_LOG"\n')
        (ops / "contrib-golive-2026-12-08" / "bundle-u1b").mkdir(parents=True)
        (ops / "contrib-golive-2026-12-08" / "register-sql.mjs").write_text("// stand-in\n")
        shutil.copyfile(self.bundle / "MANIFEST.json",
                        ops / "contrib-golive-2026-12-08" / "bundle-u1b" / "MANIFEST.json")
        self.d1 = self.tmp / "d1.json"
        self.d1_state(registered=[], rows=[])
        self.status = 404
        self.seen: list[str] = []
        self.server = self.site()
        self.env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_LOG": str(self.log),
                    "FAKE_D1": str(self.d1), "WRANGLER": str(wrangler), "PYTHON": str(python),
                    "WIKILEAN_OPERATOR_DIR": str(ops), "BACKUP_AGE_RECIPIENTS": "age1example",
                    "WIKILEAN_AGENT_TOKEN": TOKEN, "FAKE_R2": str(self.tmp),
                    "WIKILEAN_BASE_URL": f"http://127.0.0.1:{self.server.server_address[1]}"}
        self.out = self.tmp / "publish"

    def d1_state(self, *, registered, rows, brake="open"):
        bundle = {"state": "live", "universe_sha256": self.expected["ext-t1-001"]["universe_sha256"]}
        self.d1.write_text(json.dumps({"brake": brake, "bundle": bundle, "registered": registered,
                                       "rows": rows}), encoding="utf-8")

    def site(self):
        import http.server  # noqa: PLC0415
        import threading  # noqa: PLC0415

        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                test.seen.append(f"{self.path} {self.headers.get('Authorization')} {body}")
                self.send_response(test.status)
                self.end_headers()
                self.wfile.write(b'{"ok": true, "claim": null}')

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return server

    def publish(self, *flags: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(self.kit / "publish-wave.sh"), *flags, str(self.checkout),
                               str(self.out)], env=self.env, capture_output=True, text=True,
                              timeout=120)

    def calls(self) -> str:
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def test_check_only_runs_every_check_and_publishes_nothing(self):
        done = self.publish("--check-only")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        # S1: the pre-flight's claim request makes the route's housekeeping writes, so it says
        # what was not written, and creates no claim
        self.assertIn("every check passed, and nothing was published", done.stdout)
        self.assertIn("no claim", done.stdout)
        self.assertIn("housekeeping writes", done.stdout)
        self.assertNotIn("without -B", self.calls(), "python runs with -B: no __pycache__")
        self.assertEqual(self.calls().count("check "), 2)
        self.assertNotIn("publish-packages", self.calls())
        self.assertNotIn("r2 ", self.calls())
        self.assertNotIn("--file", self.calls())
        self.assertFalse(self.out.exists())
        # the pre-flight named the extract mode and this wave's unregistered first run, so it
        # could never take a package; the token went in a header only
        self.assertEqual(len(self.seen), 1)
        self.assertIn('"run_id":"ext-t1-001","mode":"extract"', self.seen[0])
        self.assertIn(f"Bearer {TOKEN}", self.seen[0])

    def test_it_publishes_and_reads_back_exactly_the_kits_rows(self):
        rows = [{"run_id": run, **want} for run, want in sorted(self.expected.items())]
        self.d1_state(registered=[], rows=rows)
        done = self.publish()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("2 package(s) published and open", done.stdout)
        # and enrolled for the publish pass, read back byte for byte
        self.assertIn("r2 object put wikilean-articles/auto-publish/runs/t1.json", self.calls())
        enrolled = json.loads((self.tmp / "wikilean-articles__auto-publish__runs__t1.json").read_text())
        self.assertEqual((enrolled["wave"], enrolled["runs"]), ("t1", ["ext-t1-001", "ext-t1-002"]))
        self.assertIn("2 run(s) enrolled", done.stdout)
        self.assertIn(f"publish-packages {self.out}", self.calls())
        self.assertEqual(sorted(p.name for p in self.out.glob("*.envelope.json")),
                         ["ext-t1-001.envelope.json", "ext-t1-002.envelope.json"])
        # a later kit of the same wave never shrinks its enrollment
        (self.tmp / "wikilean-articles__auto-publish__runs__t1.json").write_text(
            json.dumps({**enrolled, "runs": ["ext-t1-001", "ext-t1-002", "ext-t1-003"]}))
        self.out = self.tmp / "publish-shrink"
        done = self.publish()
        self.assertEqual(done.returncode, 1)
        self.assertIn("names runs this kit leaves out (ext-t1-003)", done.stderr)
        self.assertIn("ext-t1-003", (self.tmp / "wikilean-articles__auto-publish__runs__t1.json").read_text())
        # one row short is a stop, not a pass
        self.out = self.tmp / "publish-2"
        self.d1_state(registered=[], rows=rows[:1])
        done = self.publish()
        self.assertEqual(done.returncode, 1)
        self.assertIn("1 row(s), 2 expected", done.stderr)

    def test_every_failing_check_stops_it_before_any_write(self):
        cases = []

        def nonempty():
            self.out.mkdir()
            (self.out / "old.envelope.json").write_text("{}")
        cases.append(("not empty", nonempty, "is not empty (it holds old.envelope.json"))
        cases.append(("wrangler logged out, exit 0",
                      lambda: self.env.update(FAKE_WHO="You are not authenticated. Please run `wrangler login`."),
                      "wrangler is not logged in"))
        cases.append(("wrangler says nothing", lambda: self.env.update(FAKE_WHO=""),
                      "did not say it is logged in"))

        def stale():
            (self.kit / "packages" / "ext-t1-009.envelope.json").write_text("{}")
        cases.append(("a stale file", stale, "files SHA256SUMS does not list"))

        def tampered():
            path = self.kit / "packages" / "ext-t1-002.envelope.json"
            path.write_bytes(path.read_bytes() + b" ")
        cases.append(("a changed envelope", tampered, "not as SHA256SUMS says"))
        cases.append(("an envelope the check refuses", lambda: self.env.update(FAKE_CHECK="1"),
                      "does not pass publish_package.py --check"))
        cases.append(("an old Worker", lambda: setattr(self, "status", 422), "predates extraction packages"))
        cases.append(("claims closed", lambda: setattr(self, "status", 503), "claims are closed"))
        cases.append(("a claim taken", lambda: setattr(self, "status", 201), "answered HTTP 201"))
        cases.append(("rows already there", lambda: self.d1_state(registered=[{"run_id": "ext-t1-001"}],
                                                                  rows=[]), "already registered"))
        cases.append(("the brake", lambda: self.d1_state(registered=[], rows=[], brake="locked"),
                      "write brake is not open"))
        cases.append(("no backup key", lambda: self.env.update(BACKUP_AGE_RECIPIENTS=" "),
                      "BACKUP_AGE_RECIPIENTS"))
        cases.append(("no agent token", lambda: self.env.pop("WIKILEAN_AGENT_TOKEN"),
                      "WIKILEAN_AGENT_TOKEN"))

        def other_pin():
            path = self.checkout / "site" / "ops" / "intake-container" / "VALIDATOR_COMMIT"
            path.write_text(self.commit + "\n")
        cases.append(("pins that differ", other_pin, "is not the workflow's"))

        def backup_not_age():
            (self.checkout / "wiki" / "scripts" / "backup-d1.sh").write_text(
                'mkdir -p "$1"; printf "plain sql" > "$1/wikilean-20261211T000000Z.sql.age"\n')
        cases.append(("a backup that is not an age file", backup_not_age, "is not an age file"))

        def backup_stale():
            backups = Path(self.env["WIKILEAN_OPERATOR_DIR"]) / "backups"
            backups.mkdir(parents=True, exist_ok=True)
            old = backups / "wikilean-20261201T000000Z.sql.age"
            old.write_text("age-encryption.org/v1\nx")
            os.utime(old, (time.time() - 3600, time.time() - 3600))
            (self.checkout / "wiki" / "scripts" / "backup-d1.sh").write_text("exit 0\n")
        cases.append(("a backup from an hour ago", backup_stale, "is not from the last ten minutes"))

        def pinned(statements, extract):
            """Both pins at a commit of main whose two files read so."""
            def move():
                co = self.checkout
                for name, text in (("scripts/articles/verify_statements.py", statements),
                                   ("scripts/pipeline/contribute/extract.py", extract)):
                    (co / name).write_text(text)
                for argv in (["add", "scripts"], ["commit", "-q", "-m", "old pin"]):
                    subprocess.run(["git", "-C", str(co), *argv], check=True, capture_output=True)
                old = subprocess.run(["git", "-C", str(co), "rev-parse", "HEAD"], check=True,
                                     capture_output=True, text=True).stdout.strip()
                (co / "site" / "ops" / "intake-container" / "VALIDATOR_COMMIT").write_text(old + "\n")
                (co / ".github" / "workflows" / "intake-validator.yml").write_text(
                    f"env:\n  VALIDATOR_COMMIT: {old}\n")
            return move
        rule_4 = "SPAN_END_RULE = 3\nSTATEMENT_CUT_RULE = 4\n"
        cases.append(("a pin that does not check statement sets",
                      pinned("# record sets only\n", rule_4), "does not check statement sets"))
        cases.append(("a pin from before this wave's cut rule", pinned("# --check-imports\n", rule_4),
                      "takes packages of statement-cut rule 4 and this wave's run under rule 5"))
        cases.append(("a pin that names no cut rule", pinned("# --check-imports\n", "# 5\n"),
                      "takes packages of statement-cut rule (none) and this wave's"))
        for name, breaks, said in cases:
            with self.subTest(name=name):
                saved = (dict(self.env), self.status, self.d1.read_text(), self.kit)
                fresh = self.tmp / f"kit-{len(self.seen)}-{name.replace(' ', '-')}"
                shutil.copytree(self.kit, fresh)
                self.kit = fresh
                pin_file = self.checkout / "site" / "ops" / "intake-container" / "VALIDATOR_COMMIT"
                pin = pin_file.read_text()
                flow_file = self.checkout / ".github" / "workflows" / "intake-validator.yml"
                flow = flow_file.read_text()
                backup_file = self.checkout / "wiki" / "scripts" / "backup-d1.sh"
                backup = backup_file.read_text()
                self.log.unlink(missing_ok=True)
                try:
                    breaks()
                    done = self.publish()
                    self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                    self.assertIn(said, done.stderr)
                    self.assertNotIn("publish-packages", self.calls())
                finally:
                    self.env, self.status, _d1, self.kit = saved
                    self.d1.write_text(_d1)
                    pin_file.write_text(pin)
                    flow_file.write_text(flow)
                    backup_file.write_text(backup)
                    shutil.rmtree(Path(self.env["WIKILEAN_OPERATOR_DIR"]) / "backups", ignore_errors=True)
                    shutil.rmtree(self.out, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
