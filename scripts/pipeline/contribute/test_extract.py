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
    "renderer": document["renderer"], "passages": passages, "skips": [],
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
                         (vocab.MODE_INVENTORY, 4, 3))
        self.assertNotIn("index", gate)
        self.assertIsNone(gate["candidates_dir"])
        self.assertTrue(json.loads(files["run.json"])["work"]["export_check"])
        ss_sha = keys.sha256_file(self.sourceset / "manifest-2.jsonl")
        self.assertEqual(manifest["seal"], {
            "campaign": "run:ext-t-1",
            "statement_set": {"schema": vocab.STATEMENT_SET_SCHEMA,
                              "sourceset": {"id": "wpm-test", "manifest_sha256": ss_sha},
                              "cut_rules": {"span_end_rule": 3, "statement_cut_rule": 4}}})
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
        for words in ("declaration index", "statement-cut rule 4", "campaign"):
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
                          {"span_end_rule": 3, "statement_cut_rule": 4}))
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
                     "Given data: a sample x1, ..., xn, the mean is their sum over n.",
                     "file: not a URL; neither is arXiv:1903.07012 or mersenne.org.",
                     "For all x, sin\u2061x <= x; the Lambert \u2060W\u2060 function; A\u2062B; soft\xadly.",
                     "If a<b and c>d then a-d<b-c.", "For x < y, f(x) <= f(y) & g(x) > 0.",
                     "The set {x : 0 < x < 1} is open.", "Each sprocket of order p&q has a hub.",
                     "The map x ↦ x² is continuous on ℝ."):
            self.assertIsNone(verify_statements.text_problem(text), text)
        for text in ("A sprocket is <b>finite</b>.", '<a href="x">the group</a>', "a<br/>b",
                     "See data://x or file:///etc.", "Run javascript:alert(1).",
                     "Spam at www.example.org today.", "a &le; b"):
            self.assertIsNotNone(verify_statements.text_problem(text), text)

    def test_every_module_the_validator_reaches_imports(self):
        self.assertEqual(verify_statements.check_imports(), [])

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
        # the kit is what the operator's publish-packages.sh takes: no SQL or script of its own
        kit = self.tmp / "wave" / "publish-kit"
        self.assertFalse((kit / "publish.sql").exists() or (kit / "publish.sh").exists())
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
        for line in (kit / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            digest, rel = line.split("  ", 1)
            self.assertEqual(keys.sha256_file(kit / rel), digest, rel)
        readme = (kit / "README.md").read_text(encoding="utf-8")
        self.assertIn(self.commit, readme)
        self.assertIn("publish-packages.sh $D", readme)
        self.assertIn("age-encryption.org/v1", readme)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
