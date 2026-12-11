#!/usr/bin/env python3
"""An extraction round against the real Worker, its migrations and the real intake validator.

Loopback only (``wiki/test/helpers/contrib-server.ts``): an extraction package built
from scripts/pipeline/contribute/test_extract.py's synthetic articles is published as the
pipeline bearer publishes one, claimed by mode (a client naming no mode is handed none),
cut by a stub worker, sealed, sent, validated by ``intake_worker.py`` — which fetches the
package back by its sha through the pipeline bearer's route — and released done, which
closes the package. No model call.

Run: python3 scripts/articles/test_extract_loopback.py (needs ``cd wiki && npm ci``)
"""
from __future__ import annotations

import io
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "pipeline" / "contribute"))

import test_extract as fixtures  # noqa: E402 — imported whole, so its tests are not run twice

claims_mod, keys, publish_package, run_package = (fixtures.claims_mod, fixtures.keys,
                                                  fixtures.publish_package, fixtures.run_package)
CREATED = fixtures.CREATED
ExtractCase = fixtures.ExtractCase


class LoopbackRoundTests(ExtractCase):
    """The round against the real Worker, its migrations and the real intake validator."""

    def setUp(self):
        super().setUp()
        tsx = ROOT / "wiki" / "node_modules" / ".bin" / "tsx"
        if not tsx.exists():
            self.skipTest("wiki/node_modules is not installed (cd wiki && npm ci)")
        self.path = self.envelope("ext-loop-1")
        self.bucket = self.tmp / "bucket"
        sha = keys.sha256_file(self.path)
        (self.bucket / "packages" / "v1").mkdir(parents=True)
        shutil.copyfile(self.path, self.bucket / "packages" / "v1" / f"{sha}.json")
        self.logs = tempfile.TemporaryFile()
        self.server = subprocess.Popen(
            [str(tsx), str(ROOT / "wiki/test/helpers/contrib-server.ts")], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=self.logs,
            env={**os.environ, "WIKILEAN_CONTRIB_DIR": str(self.bucket),
                 "WIKILEAN_BUNDLE_MANIFEST": str(self.bundle / "MANIFEST.json")})
        self.addCleanup(self._stop)
        ready, _, _ = select.select([self.server.stdout], [], [], 30)
        if not ready:
            self.fail("the loopback Worker did not start")
        self.base = json.loads(self.server.stdout.readline())["origin"]
        request = urllib.request.Request(self.base + "/api/agents", data=b'{"name":"Laptop"}',
                                         headers={"Content-Type": "application/json",
                                                  "Cookie": "wl_dev_user=u-human"})
        with urllib.request.urlopen(request, timeout=10) as response:
            self.token = json.load(response)["token"]
        patcher = patch.object(claims_mod, "CHECKOUT", self.checkout)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _stop(self):
        self.server.terminate()
        try:
            self.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait()
        self.server.stdout.close()
        self.logs.close()

    def stage(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        os.environ[claims_mod.TOKEN_ENV] = self.token
        with redirect_stdout(out), redirect_stderr(err):
            code = run_package.main(["--claims", "--workdir", str(self.tmp / "w"),
                                     "--base-url", self.base, *argv])
        return code, out.getvalue() + err.getvalue()

    def test_claim_cut_seal_send_accept_release(self):
        import intake_worker  # noqa: PLC0415
        import submit  # noqa: PLC0415

        os.environ["PIPELINE_TOKEN"] = "test-pipeline-token"
        answer = publish_package.register(self.path, base=self.base, execute=True,
                                          log=lambda _l: None)
        self.assertEqual(answer["package"]["mode"], "extract")
        # a client that names no mode is handed no extraction package
        self.assertEqual(self.stage("--stage", "claim", "--execute")[0], 0)
        self.assertFalse((self.tmp / "w" / "claim.json").exists())
        code, log = self.stage("--stage", "claim", "--mode", "extract", "--execute")
        self.assertEqual(code, 0, log)
        code, log = self.stage("--stage", "run", "--worker-command", self.stub())
        self.assertEqual(code, 0, log)
        code, log = self.stage("--stage", "seal", "--set-id", "ext-loop-1." + CREATED.replace("-", "").replace(":", ""), "--created",
                               CREATED, "--producer-commit", self.commit)
        self.assertEqual(code, 0, log)
        code, log = self.stage("--stage", "results", "--execute", "--wait", "0")
        self.assertEqual(code, 0, log)
        receipt = json.loads((self.tmp / "w" / "SUBMISSION.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["submission"]["state"], "queued")
        validated = intake_worker.process_one(base_url=self.base, token="test-pipeline-token")
        self.assertEqual(validated["state"], "accepted", validated)
        status = submit.status(receipt["submission"]["id"], base_url=self.base, token=self.token)
        verdict = status["submission"]["verdict"]
        self.assertEqual((verdict["verifier"], verdict["code"], verdict["statements"]),
                         ("scripts/articles/verify_statements.py/1", "verified", 6))
        code, log = self.stage("--stage", "release", "--reason", "done", "--execute")
        self.assertEqual(code, 0, log)
        import contrib_transport  # noqa: PLC0415

        view = contrib_transport.call(self.base, "/api/packages/ext-loop-1/claims",
                                      "test-pipeline-token")
        self.assertEqual(view["package"]["state"], "done")
        self.assertEqual(view["claims"][0]["submissions"][0]["state"], "accepted")


if __name__ == "__main__":
    unittest.main(verbosity=2)
