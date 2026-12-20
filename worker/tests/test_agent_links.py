#!/usr/bin/env python3
"""Offline integration of the worker, official judge, HTTP client and SQLite state."""
from __future__ import annotations

import http.client
import io
import json
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wikilean.config import Config
from wikilean.site import Limited, Site, SiteError
from wikilean.store import pair_key
from wlc import evidence, links
from wlc.common import Answer, ModelError
from wlc.state import State


REPO = "https://github.com/leanprover-community/mathlib4"
DECL = "Example.add_zero"
MODULE = "Mathlib.Example"
PASSAGE = "b" * 64
PAIR = pair_key(PASSAGE, REPO, DECL)
SHA = "c" * 64
LIB = {"id": "mathlib", "repo": REPO, "commit": "d" * 40, "roots": ["Mathlib"]}
NOTE = "Adding zero on the right leaves each natural number unchanged."
TARGET = "Every natural number equals itself plus zero."
TAG = {"skip": False, "library": "mathlib", "declaration": DECL,
       "relation": "exactMatch", "note": NOTE}
YES = {"approve": True, "reason": "The same identity holds for all natural numbers."}
LOCATION = {"challenge": "downgraded", "declaration": DECL, "library": "mathlib",
            "module": MODULE, "pair_key": PAIR, "relation": "closeMatch", "note": NOTE,
            "signature": {"text": "∀ n : ℕ, n + 0 = n", "elided": False}}
ROW = {"passage_key": PASSAGE, "pair_key": PAIR, "version": 1,
       "state": "live", "actor_type": "human"}


def model(*answers):
    return Mock(side_effect=[Answer(a, "fixture", 1, 42) if isinstance(a, dict) else a
                             for a in answers])


def article(pageid=11, review=False):
    passage = {"passage_key": PASSAGE, "item": "1", "kind": "theorem",
               "quote": {"exact": TARGET}, "text": {"layer": TARGET},
               "outcome": "located" if review else "absent",
               "locations": [dict(LOCATION)] if review else []}
    return {"pageid": pageid, "title": "Addition", "revision": 222,
            "records_sha256": "a" * 64, "campaign": "article-campaign",
            "universe": {"sha256": SHA}, "passages": [passage]}


class TransportTest(unittest.TestCase):
    def test_interrupted_response_is_sanitized_and_retryable(self):
        failure = http.client.IncompleteRead(b"private-fragment")
        response = io.BytesIO()
        response.read = Mock(side_effect=failure)
        with self.assertRaises(SiteError) as raised:
            Site(opener=Mock(return_value=response)).current()
        self.assertEqual(raised.exception.status, 0)
        self.assertNotIn("private-fragment", str(raised.exception))
        with patch("urllib.request.build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.side_effect = failure
            with self.assertRaises(evidence.SourceUnavailable):
                evidence._source("https://example.invalid/lean-source")


class LinksTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = State(self.root)
        self.addCleanup(self.state.close)
        self.articles = {11: article()}
        self.rows = []
        self.posts = []
        self.gets = []
        self.declaration = {"ok": True, "decl": DECL, "module": MODULE}
        self.receipt = {"ok": True, "pair_key": PAIR, "state": "live", "version": 1}
        self.status = 200
        self.site = Site("https://example.invalid", "fixture-token", opener=self.open)
        src = patch("wlc.evidence._source", return_value="namespace Example\n"
                    "theorem add_zero (n : ℕ) : n + 0 = n := Nat.add_zero n\nend Example")
        self.source = src.start()
        self.addCleanup(src.stop)
        guard = patch("socket.getaddrinfo", side_effect=AssertionError("No network allowed"))
        guard.start()
        self.addCleanup(guard.stop)

    def open(self, request, timeout):
        """Intercept wikilean.site's opener so even write serialization is exercised."""
        route = request.selector
        authorization = request.get_header("Authorization")
        status = 200
        if request.get_method() == "POST":
            self.assertEqual(route, "/api/articles/tag")
            self.assertEqual(authorization, "Bearer fixture-token")
            self.assertEqual(request.get_header("Content-type"), "application/json")
            self.assertEqual(next(self.state.recent())["outcome"], "dispatching")
            self.posts.append(json.loads(request.data))
            if self.status == 0:
                raise TimeoutError("connection lost after dispatch")
            status, data = self.status, self.receipt
        else:
            self.assertEqual(request.get_method(), "GET")
            self.assertIsNone(authorization)
            self.gets.append(route)
            if route == "/api/articles/current":
                data = {"index": {"shards": ["0a"]}, "campaign": "index-campaign"}
            elif route == "/api/articles/index/0a":
                data = {"fields": ["pageid", "not_formalized"],
                        "articles": [[pid, 2 if pid == 11 else 1] for pid in self.articles]}
            elif route.startswith("/api/articles/article/"):
                data = self.articles[int(route.rsplit("/", 1)[1])]
            elif route.startswith("/api/articles/overlay/"):
                data = {"ok": True, "tags": self.rows}
            elif route == "/api/articles/universe/" + SHA:
                data = {"libraries": [LIB]}
            elif route == "/decl/" + DECL:
                data = self.declaration
            else:
                self.fail(f"Unexpected request {route}")
        response = io.BytesIO(json.dumps(data).encode())
        response.status = status
        response.headers = {"Retry-After": "33"}
        return response

    def find(self, units=("tag", "review"), pageid=11):
        return links.find(self.site, self.state, units, Config(), pageid=pageid)

    def test_live_tag_contract_and_resumption(self):
        job = self.find(pageid=None)
        ask = model(TAG, YES)
        report = links.execute(self.site, self.state, job, ask)
        self.assertTrue(report["published"])
        self.assertEqual(report["pair"], PAIR)
        self.assertEqual(report["version"], 1)
        self.assertEqual(self.posts, [{
            "pageid": 11, "passage_key": PASSAGE, "campaign": "article-campaign",
            "declaration": DECL, "library": "mathlib", "relation": "exactMatch",
            "base_version": 0, "note": NOTE, "model": "fixture", "run_id": report["run_id"],
        }])
        self.assertEqual(self.gets.count("/api/articles/overlay/11"), 2)
        self.assertEqual(ask.call_count, 2)
        self.assertIn("theorem add_zero", ask.call_args.args[0])
        self.source.assert_called_once_with("https://raw.githubusercontent.com/"
            "leanprover-community/mathlib4/" + LIB["commit"] + "/Mathlib/Example.lean")
        self.assertNotIn("fixture-token", str(ask.call_args_list) + str(list(self.state.recent())))
        reopened = State(self.root)
        self.addCleanup(reopened.close)
        self.assertIsNone(links.find(self.site, reopened, ("tag",), Config()))
        self.assertEqual(self.gets.count("/api/articles/current"), 1)

    def test_review_precedes_tag_and_confirms_original_note(self):
        self.articles[22] = article(22, review=True)
        job = self.find(pageid=None)
        self.assertEqual((job.candidate.pageid, job.candidate.unit), (22, "review"))
        ask = model({"verdict": "agree", "reason": "An alternate reason."}, YES)
        self.source.return_value = ""  # The sealed signature is still available.
        self.assertTrue(links.execute(self.site, self.state, job, ask)["published"])
        self.assertEqual(self.posts[0]["note"], NOTE)
        self.assertEqual(self.posts[0]["relation"], "closeMatch")
        self.assertNotIn("/decl/" + DECL, self.gets)
        self.assertEqual(self.find(units=("tag",), pageid=None).candidate.pageid, 11)

    def test_challenged_absence_can_be_repaired(self):
        self.articles[11]["passages"][0]["absence"] = {"challenge": "survived"}
        job = self.find()
        self.assertEqual(job.candidate.reason, "absence")
        proposal = {"verdict": "missed", "library": "mathlib", "declaration": DECL,
                    "relation": "exactMatch", "reason": NOTE}
        report = links.execute(self.site, self.state, job, model(proposal, YES))
        self.assertEqual(report["outcome"], "submitted")
        self.assertEqual(self.posts[0]["base_version"], 0)

    def test_survey_and_preview_do_not_submit_or_settle(self):
        job = self.find()
        ask = model(TAG, YES)
        self.assertEqual(links.execute(self.site, self.state, job, ask,
                                       dry_run=True)["outcome"], "dry-run")
        ask.assert_not_called()
        self.source.assert_not_called()
        report = links.execute(self.site, self.state, job, ask, preview=True)
        self.assertEqual(report["outcome"], "preview")
        self.assertEqual(report["body"]["declaration"], DECL)
        self.assertFalse(self.state.seen(job.key))
        self.assertFalse(self.posts)

    def test_never_select_existing_human_or_agent_rows(self):
        for review in (True, False):
            self.articles[11] = article(review=review)
            for actor in ("human", "agent"):
                for state in ("live", "removed"):
                    self.rows = [dict(ROW, actor_type=actor, state=state)]
                    self.assertIsNone(self.find())
        self.assertFalse(self.posts)

    def test_human_or_agent_arriving_after_pick_wins(self):
        job = self.find()
        for actor in ("human", "agent"):
            self.rows = [dict(ROW, actor_type=actor)]
            result = links.execute(self.site, self.state, job, model(TAG, YES))
            self.assertEqual(result["outcome"], "stale")
        self.assertFalse(self.posts)

    def test_article_changed_after_pick(self):
        job = self.find()
        for field, value in (("campaign", "different"), ("revision", 333), ("passages", []),
                             ("records_sha256", "e" * 64), ("universe", {"sha256": "a" * 64})):
            self.articles[11] = {**article(), field: value}
            report = links.execute(self.site, self.state, job, model(TAG, YES))
            self.assertEqual(report["outcome"], "stale")
        self.assertFalse(self.posts)

    def test_block_removal_unknown_or_wrong_library_and_unsafe_notes(self):
        job = self.find()
        for proposal in (dict(TAG, library="unlisted"), dict(TAG, note="https://bad.invalid"),
                         dict(TAG, note=""), dict(TAG, relation="invented"), dict(TAG, skip="false")):
            result = links.execute(self.site, self.state, job, model(proposal))
            self.assertEqual(result["outcome"], "declined")
        for decl in (None, {"ok": True, "decl": DECL, "module": "Init.Prelude"}):
            self.declaration = decl
            result = links.execute(self.site, self.state, job, model(TAG))
            self.assertEqual(result["outcome"], "declined")
        self.articles[11] = article(review=True)
        delete = model({"verdict": "wrong_link", "reason": "Remove this."})
        result = links.execute(self.site, self.state, self.find(), delete)
        self.assertEqual(result["outcome"], "declined")
        self.assertFalse(self.posts)

    def test_missing_or_ambiguous_source_cannot_pass(self):
        job = self.find()
        for source in ("", "lemma add_zero : A\nlemma add_zero : B"):
            self.source.return_value = source
            result = links.execute(self.site, self.state, job, model(TAG))
            self.assertEqual(result["outcome"], "declined")
        self.assertFalse(self.posts)

    def test_honest_skip_and_negative_or_invalid_second_verdict(self):
        job = self.find()
        outcome = links.execute(self.site, self.state, job, model({"skip": True}))
        self.assertEqual(outcome["outcome"], "skipped")
        for check in (dict(YES, approve=False), dict(YES, approve=1), dict(YES, reason=" ")):
            outcome = links.execute(self.site, self.state, job, model(TAG, check))
            self.assertEqual(outcome["outcome"], "declined")
        self.assertFalse(self.posts)

    def test_model_failure_before_write_can_resume(self):
        job = self.find()
        with self.assertRaises(ModelError):
            links.execute(self.site, self.state, job, model(TAG, ModelError("limit", limit=True)))
        self.assertFalse(self.state.seen(job.key))
        self.assertFalse(self.posts)

    def test_conflict_is_not_retried(self):
        self.status = 409
        result = links.execute(self.site, self.state, self.find(), model(TAG, YES))
        self.assertEqual(result["outcome"], "conflict")
        self.assertIsNone(self.find())
        self.assertEqual(len(self.posts), 1)

    def test_definitive_refusal_and_limits_allow_later_work(self):
        job = self.find()
        for status in (401, 403, 429, 503):
            self.status = status
            with self.assertRaises(SiteError) as error:
                links.execute(self.site, self.state, job, model(TAG, YES))
            self.assertEqual(error.exception.status, status)
            if status in (429, 503):
                self.assertIsInstance(error.exception, Limited)
                self.assertEqual(error.exception.retry_after, 33)
            self.assertFalse(self.state.seen(job.key))

    def test_ambiguous_network_failure_prevents_blind_replay(self):
        self.status = 0
        with self.assertRaises(SiteError):
            links.execute(self.site, self.state, self.find(), model(TAG, YES))
        self.assertIsNone(self.find())
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(next(self.state.recent())["outcome"], "dispatching")

    def test_unexpected_receipts_prevent_blind_replay(self):
        job = self.find()
        good = self.receipt
        for receipt in (None, dict(good, ok=False), dict(good, pair_key="e" * 64),
                        dict(good, state="removed"), dict(good, version=True),
                        dict(good, version=0), {"ok": True, "pair_key": PAIR}):
            self.receipt = receipt
            self.state.unmark(job.key)
            with self.subTest(receipt=receipt), self.assertRaises(RuntimeError):
                links.execute(self.site, self.state, job, model(TAG, YES))
            self.assertTrue(self.state.seen(job.key))
            self.assertIsNone(self.find())


if __name__ == "__main__":
    unittest.main()
