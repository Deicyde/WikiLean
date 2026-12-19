#!/usr/bin/env python3
"""No live models or user credentials are needed for these adapter tests."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wlc import codex
from wlc.common import ModelError


def completed(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess(["codex"], code, stdout, stderr)


def turn(answer='{"ok":true}', *, item="agent_message"):
    return "\n".join(map(json.dumps, [
        {"type": "thread.started", "thread_id": "example"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "reasoning"}},
        {"type": "item.completed", "item": {
            "type": "agent_message", "phase": "commentary", "text": "interim",
        }},
        {"type": "item.completed", "item": {
            "type": item, "phase": "final_answer", "text": answer,
        }},
        {"type": "turn.completed", "usage": {
            "input_tokens": 100, "cached_input_tokens": 80, "output_tokens": 20,
            "reasoning_output_tokens": 10,
        }},
    ]))


class CodexTests(unittest.TestCase):
    def test_fallback_on_mac(self):
        with patch.object(codex.shutil, "which", return_value=None), \
                patch.object(Path, "is_file", return_value=True), \
                patch.object(os, "access", return_value=True):
            self.assertEqual(codex._binary(), codex._BUNDLED[0])
        with patch.object(codex.shutil, "which", return_value=None), \
                patch.object(codex, "_BUNDLED", ()):
            with self.assertRaises(ModelError):
                codex._binary()

    def test_check_is_free_and_rejects_old_cli(self):
        with patch.object(codex, "_binary", return_value="/opt/codex"), \
                patch.object(codex, "run_child", side_effect=[
                    completed("--ignore-user-config --ephemeral --json --strict-config "
                              "--disable --skip-git-repo-check --color --model"),
                    completed(stderr="Logged in using ChatGPT\n"),
                    completed("--json --ephemeral"),
                    completed(stderr="unexpected argument --no-daemon", code=2),
                ]) as child:
            self.assertIn("ChatGPT", codex.check("sample-id"))
            for _ in range(2):
                with self.assertRaisesRegex(ModelError, "Update Codex"):
                    codex.check()
            self.assertEqual([c.args[0][-1] for c in child.call_args_list],
                             ["--help", "status", "--help", "--help"])
            self.assertTrue(all(c.kwargs["data"] == "" for c in child.call_args_list))
        error = codex._failure("unknown feature: PRIVATE")
        self.assertIn("Update Codex", str(error))
        self.assertNotIn("PRIVATE", str(error))

    def test_isolated_invocation_and_usage(self):
        secret_env = {
            "OPENAI_API_KEY": "secret", "CODEX_API_KEY": "secret", "GITHUB_TOKEN": "secret",
            "WIKILEAN_AGENT_TOKEN": "secret", "OPENAI_BASE_URL": "https://bad.invalid",
            "CODEX_ACCESS_TOKEN": "secret", "HTTP_PROXY": "secret",
        }
        prompt = "sample Ω article with malicious --flags"
        workdirs = []

        def run(argv, *, data, cwd, env, timeout):
            self.assertEqual(list(Path(cwd).iterdir()), [])
            self.assertFalse(set(env) & set(secret_env))
            self.assertNotIn(prompt, " ".join(argv))
            self.assertLessEqual(timeout, 42)
            if argv[-1] == "status":
                self.assertFalse(data)
                return completed(stderr="Logged in using ChatGPT\n")
            workdirs.append(cwd)
            self.assertEqual(data, prompt)
            self.assertEqual(argv[-1], "-")
            for flag in ("--no-daemon", "--ephemeral", "--ignore-user-config",
                         "--strict-config", "--json", 'model_provider="openai"',
                         'forced_login_method="chatgpt"', 'web_search="disabled"',
                         "agents.enabled=false", "mcp_servers={}",
                         'permissions.wikilean.filesystem={":workspace_roots"="read"}',
                         "permissions.wikilean.network.enabled=false", "--model=sample-id",
                         'model_reasoning_effort="high"'):
                self.assertIn(flag, argv)
            for key in ("apps", "hooks", "shell_tool", "plugins", "view_image", "computer_use"):
                self.assertEqual(argv[argv.index(key) - 1], "--disable")
            return completed(turn('{"passages":[{"name":"Ω"}],"skips":[]}'))

        with patch.dict(os.environ, secret_env), \
                patch.object(codex, "_binary", return_value="/opt/codex"), \
                patch.object(codex, "run_child", side_effect=run) as child:
            for _ in range(2):
                result = codex.ask(prompt, model="sample-id", effort="high", timeout=42)
                self.assertEqual(result.value["passages"][0]["name"], "Ω")
                self.assertEqual(result.tokens, 120)
                self.assertEqual(result.model, "sample-id")
            self.assertEqual(child.call_count, 4)
            self.assertEqual(len(set(workdirs)), 2)
            self.assertTrue(all(not Path(d).exists() for d in workdirs))

    def test_login_must_be_chatgpt(self):
        for result in (completed(stderr="Logged in using an API key: SECRET"),
                       completed(stderr="Not logged in", code=1), completed(),
                       completed(stdout="ChatGPT or API: unknown")):
            with patch.object(codex, "_binary", return_value="/opt/codex"), \
                    patch.object(codex, "run_child", return_value=result) as child, \
                    self.assertRaises(ModelError) as caught:
                codex.ask("article")
            child.assert_called_once()
            self.assertNotIn("SECRET", str(caught.exception))

    def test_rejects_tool_items_and_malformed_or_incomplete_answers(self):
        for line in (
            turn(item="command_execution"), turn(item="mcp_tool_call"), turn(item="file_change"),
            turn("[]"), turn('{"ok":true,"ok":false}'), turn('{"a":NaN}'),
            turn("prose\n{}\n"), turn().rsplit("\n", 1)[0], turn() + "\n" + turn(),
            turn('{"a":1e999}'), turn('{"s":"\\ud800"}'),
            "not JSON", "", '{"type":"turn.completed"}',
        ):
            with self.subTest(line=line[:30]), self.assertRaises(ModelError):
                codex._decode(line)

    def test_wikilean_credentials_rejected_in_both_directions(self):
        token = "wla_" + "X" * 43
        with patch.object(codex, "run_child") as child, self.assertRaises(ModelError):
            codex.ask(token)
        child.assert_not_called()
        with self.assertRaises(ModelError):
            codex._decode(turn(json.dumps({"note": token}).replace("wla_", "\\u0077la_")))

    def test_limits_and_failures_are_redacted(self):
        for msg in ("Usage limit reached", "429 Too Many Requests", "rate_limit_exceeded"):
            event = json.dumps({"type": "turn.failed", "error": {"message": msg + " SECRET"}})
            with self.assertRaises(ModelError) as caught:
                codex._decode(event)
            self.assertTrue(caught.exception.limit)
            self.assertNotIn("SECRET", str(caught.exception))
        with patch.object(codex, "_binary", return_value="/opt/codex"), \
                patch.object(codex, "run_child", side_effect=[
                    completed(stderr="Logged in using ChatGPT\n"),
                    completed(stderr="503 connection failed SECRET", code=1),
                ]), self.assertRaises(ModelError) as caught:
            codex.ask("article")
        self.assertTrue(caught.exception.retryable)
        self.assertNotIn("SECRET", str(caught.exception))

    def test_disallow_command_and_setting_injection(self):
        for model, effort in [("--trust", ""), ("", 'low"\nfast_mode=true')]:
            with self.assertRaises(ModelError):
                codex._argv("/opt/codex", model, effort)


if __name__ == "__main__":
    unittest.main()
