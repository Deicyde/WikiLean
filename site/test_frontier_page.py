#!/usr/bin/env python3
"""Contract checks for the generated Frontier queue UI."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BRAIN = ROOT / "brain"
if str(BRAIN) not in sys.path:
    sys.path.insert(0, str(BRAIN))
BUILDER = HERE / "build_brain_page.py"
PAGE = HERE / "out" / "brain.html"

import build_brain_page  # noqa: E402
import build_context  # noqa: E402
import stage_io  # noqa: E402
from test_build_context import _document  # noqa: E402


class FrontierPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run([sys.executable, str(BUILDER)], cwd=ROOT, check=True,
                       capture_output=True, text=True)
        cls.html = PAGE.read_text(encoding="utf-8")

    def test_candidate_first_sort_is_primary_in_every_mode(self):
        self.assertIn("const bySuitability = (a, b)", self.html)
        self.assertRegex(
            self.html,
            r'if \(flSort === "az"\)\s+rows\.sort\(\(a, b\) => bySuitability\(a, b\) \|\|',
        )
        self.assertRegex(
            self.html,
            r'else if \(flSort === "evidence"\)\s+rows\.sort\(\(a, b\) => bySuitability\(a, b\) \|\|',
        )
        self.assertRegex(
            self.html,
            r'else\s+rows\.sort\(\(a, b\) => bySuitability\(a, b\) \|\|',
        )

    def test_plan_chrome_and_the_plan_filter_need_a_release_with_plans(self):
        # every piece of plan chrome starts hidden; ensureLabels shows it only for a
        # release whose labels.json holds a plan cell (facet bit 16)
        chrome = re.findall(r'<[a-z]+ class="[^"]*\bplan-ui\b[^"]*"([^>]*)>', self.html)
        self.assertEqual(len(chrome), 4)
        for attrs in chrome:
            self.assertIn('style="display:none"', attrs)
        self.assertIn("hasPlans = labels.some(r2 => ((r2.f || 0) & PLAN_BIT) !== 0);", self.html)
        self.assertIn('el.style.display = hasPlans ? "" : "none"', self.html)
        # an f=65536 link on a release without plans must not leave an empty map behind a
        # hidden chip: both places that read the hash's mask drop the plan bit then
        reads = [m.start() for m in re.finditer(r"filterMask = h\.f;", self.html)]
        self.assertEqual(len(reads), 2)
        for at in reads:
            nxt = self.html[at:at + 400]
            self.assertRegex(nxt, r"if \((labels && )?!hasPlans\) filterMask &= ~PLAN_BIT;")
        self.assertIn("filterMask = h.f;\n  if (!hasPlans) filterMask &= ~PLAN_BIT;", self.html)
        self.assertIn("filterMask = h.f;\n  // a plan-bit link", self.html)

    def test_the_human_provenance_title_names_roadmaps_only_on_plan_bonds(self):
        self.assertIn(
            'human: "human-curated (Wikidata property/claim or a source attribute in Mathlib)"',
            self.html)
        self.assertIn('t.kind && t.kind.startsWith("plan-")\n      ? "human-curated (a line a '
                      'Tau Ceti roadmap states', self.html)

    def test_a_roadmap_form_offers_no_xref_and_no_formalizes(self):
        # the API refuses both on a plan (wiki/src/brain-edits.ts), so the form hides them
        self.assertIn("const planPanel = isPlanRow(labelById && labelById.get(panelId)) ||", self.html)
        self.assertIn('/^path:Plans(\\/|$)/.test(panelId || "")', self.html)
        self.assertIn('COMMUNITY_KINDS_UI.filter(([k]) => !["xref", "matches", "formalizes"].includes(k))',
                      self.html)
        self.assertIn('kindsUi.map(([k, l]) => `<option value="${k}">', self.html)
        self.assertNotIn('COMMUNITY_KINDS_UI.map(([k, l]) => `<option', self.html)

    def test_the_connection_picker_names_a_roadmap_as_one(self):
        self.assertIn('type: h.plan ? "Tau Ceti plan" : h.type}))', self.html)

    def test_a_card_lists_every_roadmap_after_every_library_partner(self):
        # the order is the partner's id, as the API's planRank reads it: a roadmap card's
        # library partners carry plan-* kinds and still come first
        start = self.html.index("const isPlanId = id =>")
        end = self.html.index("\n", self.html.index("const libraryFirst = "))
        harness = self.html[start:end] + """
const lib = {id: "cell:Q1", w: 2, kinds: {"plan-mentions": 2}};
const road = {id: "cell:tauceti:TauCetiRoadmap/B", w: 9, kinds: {"plan-depends": 9}};
const folder = {id: "path:Plans/TauCeti", w: 8, kinds: {"plan-xref": 8}};
const other = {id: "path:PlansLib", w: 1, kinds: {relates: 1}};
const own = [road, lib].sort(libraryFirst).map(s => s.id);
const card = [folder, road, lib, other].sort(libraryFirst).map(s => s.id);
const plain = [{id: "cell:Q3"}, {id: "cell:Q2"}, {id: "cell:Q4"}].sort(libraryFirst).map(s => s.id);
console.log(JSON.stringify({own, card, plain, bad: isPlanId(undefined)}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(harness)
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(["node", str(script_path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "own": ["cell:Q1", "cell:tauceti:TauCetiRoadmap/B"],
            "card": ["cell:Q1", "path:PlansLib", "path:Plans/TauCeti", "cell:tauceti:TauCetiRoadmap/B"],
            "plain": ["cell:Q3", "cell:Q2", "cell:Q4"],
            "bad": False,
        })
        # every view that lists or seats partners sorts by it before it cuts
        self.assertEqual(self.html.count(".sort(libraryFirst);"), 2)
        self.assertIn(".sort((x, y) => libraryFirst({id: x.b}, {id: y.b}));\n"
                      "  const skipped = Math.max(0, shown.length - EGO_CAP);", self.html)
        self.assertNotIn("planSyn", self.html)

    def test_assessment_is_visible_and_deprioritized_rows_are_not_filtered(self):
        self.assertIn(">assessment</span>", self.html)
        self.assertIn("candidates · ${reviewN.toLocaleString()} review needed", self.html)
        self.assertIn("Every structural frontier cell remains searchable", self.html)
        self.assertIn('class="flsuit ${row.suitability.candidate ?', self.html)
        self.assertNotIn("if (!suitability.candidate) continue", self.html)

    def test_library_rescoring_does_not_mutate_suitability(self):
        score_cells = self.html.index("function scoreCells(")
        active_prox = self.html.index("function activeProxFor(")
        suitability = self.html.index("const SUITABILITY_LABELS")
        self.assertNotIn("suitability", self.html[score_cells:active_prox])
        self.assertGreater(suitability, active_prox)

    def test_release_selector_pins_one_immutable_page_session(self):
        self.assertIn('const RELEASE_SELECTOR_URL = "/assets/brain/current.json"', self.html)
        self.assertIn('fetch(RELEASE_SELECTOR_URL, {cache: "no-cache"})', self.html)
        self.assertEqual(self.html.count("await selectRelease()"), 1)
        self.assertIn('const namespace = v2 ? selector.manifest_sha256 : match[1]', self.html)
        self.assertIn('const releaseBase = "/assets/brain/releases/" + namespace + "/"', self.html)
        self.assertIn('await sha256Hex(manifestBytes) !== selector.manifest_sha256', self.html)
        self.assertIn('RELEASE_ARTIFACTS = artifacts', self.html)
        self.assertIn('bytes.byteLength !== expected.bytes', self.html)
        self.assertIn('await sha256Hex(bytes) !== expected.sha256', self.html)
        self.assertIn('"wikilean.release.v1", releaseManifest, ["release_id", "attestations", "created_at"]', self.html)
        self.assertIn('crypto.subtle.digest("SHA-256", bytes)', self.html)
        self.assertIn('"wikilean\\0" + domain + "\\0canonical-json-v1\\0"', self.html)
        self.assertNotIn('"wikilean\\\\0" + domain', self.html)
        self.assertIn('releaseJson("cells/manifest.json")', self.html)
        self.assertIn('releaseJson("sources.json")', self.html)
        self.assertIn('...(v2 ? ["manifest_sha256"] : []), "manifest"]', self.html)
        self.assertIn('Object.keys(selector).some(key => !allowed.has(key))', self.html)
        self.assertIn('selector.previous_manifest_sha256 === selector.manifest_sha256', self.html)
        self.assertIn('"audited_at" in selector', self.html)
        self.assertIn('...(v2 ? ["previous_manifest_sha256"] : []), "previous_manifest"]', self.html)
        self.assertIn('releaseManifest.release_id !== selector.release_id', self.html)
        self.assertIn('releaseEl.textContent = `release ${RELEASE_HEX.slice(0, 12)}`', self.html)
        self.assertIn("releaseEl.title = RELEASE_ID", self.html)
        self.assertNotIn('const BASE = "/assets/brain/cells/"', self.html)
        self.assertNotIn('const SOURCES_URL = "/assets/brain/sources.json"', self.html)
        self.assertNotIn("selector_id", self.html)
        self.assertNotIn('"updated_at" in selector', self.html)
        self.assertNotIn("await fetchManifest(); } catch { return null; }", self.html)

    def test_release_json_rejects_tampered_declared_asset(self):
        start = self.html.index('const RELEASE_SELECTOR_URL = "/assets/brain/current.json"')
        end = self.html.index('const ROOTS_ID = "__libs__"')
        harness = self.html[start:end] + """
RELEASE_BASE = "https://example.test/assets/brain/releases/exact/";
RELEASE_ARTIFACTS = new Map([["cells/labels.json", {
  bytes: 2,
  sha256: "0000000000000000000000000000000000000000000000000000000000000000"
}]]);
globalThis.fetch = async () => new Response("[]", {status: 200});
(async () => {
  try {
    await releaseJson("cells/labels.json");
    process.exitCode = 2;
  } catch (error) {
    if (!String(error).includes("does not match the release manifest")) {
      console.error(error);
      process.exitCode = 3;
    }
  }
})();
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(harness)
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(
            ["node", str(script_path)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_generated_inline_script_parses(self):
        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", self.html,
                             flags=re.DOTALL)
        self.assertGreaterEqual(len(scripts), 2)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            for script in scripts:
                fh.write(script)
                fh.write("\n")
            script_path = Path(fh.name)
        self.addCleanup(script_path.unlink, missing_ok=True)
        result = subprocess.run(["node", "--check", str(script_path)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_context_mode_writes_only_the_owned_output(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            context_path = base / "build-context.json"
            document = _document(base)
            context_path.write_bytes(build_context.canonical_json_bytes(document))
            for root in ("code", "input", "output", "scratch"):
                (base / root).mkdir()

            previous_umask = os.umask(0o777)
            try:
                self.assertEqual(
                    build_brain_page._cli(
                        [
                            "--build-context",
                            str(context_path),
                            "--stage-id",
                            "brain-page",
                        ]
                    ),
                    0,
                )
            finally:
                os.umask(previous_umask)
            output = base / "output/site/out/brain.html"
            self.assertEqual(output.read_text(encoding="utf-8"), build_brain_page.HTML)
            self.assertEqual(output.stat().st_mode & 0o777, 0o644)
            self.assertEqual((base / "output/site").stat().st_mode & 0o777, 0o700)
            self.assertEqual(
                (base / "scratch/brain-page").stat().st_mode & 0o777,
                0o700,
            )
            self.assertFalse((base / "scratch/brain-page/publish").exists())

            output.write_text("competitor", encoding="utf-8")
            with self.assertRaisesRegex(FileExistsError, "already exists"):
                build_brain_page._cli(
                    [
                        "--build-context",
                        str(context_path),
                        "--stage-id",
                        "brain-page",
                    ]
                )
            self.assertEqual(output.read_text(encoding="utf-8"), "competitor")

    def test_context_mode_rejects_stage_contract_drift(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            document = copy.deepcopy(_document(base))
            stage = next(item for item in document["stages"] if item["id"] == "brain-page")
            stage["program"] = "site/not-the-page-builder.py"
            document["generation_id"] = build_context.generation_identity(document)
            context_path = base / "build-context.json"
            context_path.write_bytes(build_context.canonical_json_bytes(document))
            for root in ("code", "input", "output", "scratch"):
                (base / root).mkdir()

            with self.assertRaisesRegex(build_context.BuildContextError, "program is"):
                build_brain_page._cli(
                    [
                        "--build-context",
                        str(context_path),
                        "--stage-id",
                        "brain-page",
                    ]
                )

    def test_context_mode_rolls_back_when_directory_sync_fails(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            context_path = base / "build-context.json"
            context_path.write_bytes(
                build_context.canonical_json_bytes(_document(base))
            )
            for root in ("code", "input", "output", "scratch"):
                (base / root).mkdir()
            output = base / "output/site/out/brain.html"
            real_fsync_directory = stage_io.fsync_directory
            failed = False

            def fail_after_publish(path: Path) -> None:
                nonlocal failed
                if (
                    not failed
                    and Path(path).resolve() == output.parent.resolve()
                    and output.exists()
                ):
                    failed = True
                    raise OSError("injected output directory fsync failure")
                real_fsync_directory(path)

            with mock.patch.object(
                stage_io, "fsync_directory", side_effect=fail_after_publish
            ), self.assertRaisesRegex(OSError, "injected output"):
                build_brain_page._cli(
                    [
                        "--build-context",
                        str(context_path),
                        "--stage-id",
                        "brain-page",
                    ]
                )

            self.assertTrue(failed)
            self.assertFalse(output.exists())
            self.assertFalse((base / "scratch/brain-page/publish").exists())


if __name__ == "__main__":
    unittest.main()
