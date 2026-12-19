#!/usr/bin/env python3
"""Run the Ollama adapter entirely offline."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wlc import ollama as adapter


def fake_response(data, status=200):
    return MagicMock(status=status, read=MagicMock(return_value=json.dumps(data).encode()))


class OllamaTest(unittest.TestCase):
    @patch.object(adapter.http.client, "HTTPConnection")
    def test_json_round_uses_only_loopback(self, connection):
        conn = connection.return_value
        conn.getresponse.side_effect = [
            fake_response({"models": [{"name": "local:latest"}]}),
            fake_response({"details": {"format": "gguf"}}),
            fake_response({"response": '{"skip": true}', "done": True, "done_reason": "stop"}),
        ]
        with patch("sys.stdin", io.StringIO('{"model":"local","prompt":"unicode ∀"}')), \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(adapter.main(), 0)
            self.assertEqual(json.loads(output.getvalue()), {"skip": True})
        self.assertEqual(connection.call_args_list, [call("127.0.0.1", 11434, timeout=600)] * 3)
        self.assertEqual([r.args[:2] for r in conn.request.call_args_list], [
            ("GET", "/api/tags"), ("POST", "/api/show"), ("POST", "/api/generate")])
        payload = json.loads(conn.request.call_args.args[2])
        self.assertEqual(payload["model"], "local")
        self.assertEqual(payload["prompt"], "unicode ∀")
        self.assertEqual(payload["format"], "json")
        self.assertFalse(payload["stream"] or payload["truncate"] or payload["shift"])
        self.assertEqual(conn.close.call_count, 3)

    @patch.object(adapter.http.client, "HTTPConnection")
    def test_refuses_redirect_and_rate_limit(self, connection):
        conn = connection.return_value
        conn.getresponse.return_value = fake_response({}, 302)
        with self.assertRaises(ValueError):
            adapter.generate("local", "sample")
        self.assertEqual(connection.call_count, 1)
        conn.getresponse.return_value = fake_response({}, 429)
        with self.assertRaises(SystemExit) as status:
            adapter.generate("local", "sample")
        self.assertEqual(status.exception.code, 75)

    def test_rejects_cloud_and_missing_models_before_sending_prompt(self):
        for model, replies in [
            ("", []), ("anything:cloud", []), ("abc-cloud:latest", []),
            ("local", [{"models": []}]),
            ("alias", [{"models": [{"name": "alias", "remote_host": "https://ollama.com"}]}]),
            ("alias", [{"models": [{"name": "alias"}]}, {"remote_model": "remote"}]),
        ]:
            with self.subTest(model=model), patch.object(adapter, "request", side_effect=replies) as ask:
                with self.assertRaises(ValueError):
                    adapter.generate(model, "sample")
                self.assertTrue(all(r.args[0] != "/api/generate" for r in ask.call_args_list))

    def test_refuses_incomplete_and_malformed_responses(self):
        for result in ({"done": True, "done_reason": "length", "response": "{}"},
                       {"done": True, "done_reason": "stop", "response": "[]"},
                       {"done": False, "response": "{}"}):
            with self.subTest(result=result), patch.object(
                adapter, "request", side_effect=[{"models": [{"name": "test:3b"}]}, {}, result]
            ):
                with self.assertRaises(ValueError):
                    adapter.generate("test:3b", "sample")


if __name__ == "__main__":
    unittest.main()
