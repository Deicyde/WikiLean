#!/usr/bin/env python3
"""No real inference, credentials or network are needed by these tests."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wlc import other
from wlc.common import ModelError


def completed(value, rc=0, stderr=""):
    return subprocess.CompletedProcess([], rc, json.dumps(value), stderr)


AUTH = dict(loggedIn=True, authMethod="claude.ai", subscriptionType="max", apiProvider="firstParty")
FAKE_TOKEN = "wla_" + ("x" * 43)
SENSITIVE = {"WIKILEAN_AGENT_TOKEN": FAKE_TOKEN, "ANTHROPIC_API_KEY": "irrelevant",
             "ANTHROPIC_AUTH_TOKEN": "irrelevant", "CLAUDE_CODE_OAUTH_TOKEN": "irrelevant",
             "CLAUDE_CODE_USE_BEDROCK": "1", "OPENAI_API_KEY": "irrelevant",
             "ANTHROPIC_BASE_URL": "https://example.invalid", "GITHUB_TOKEN": "irrelevant"}


@patch.object(other, "_resolve", return_value="/bin/claude")
class ClaudeTest(unittest.TestCase):
    def test_check_requires_print_isolation_before_login(self, _):
        flags = ("--safe-mode --setting-sources --strict-mcp-config --disable-slash-commands "
                 "--no-chrome --output-format --tools --no-session-persistence --permission-mode "
                 "--permission-prompts --model")
        with patch.object(other, "run_child", side_effect=[
            subprocess.CompletedProcess([], 0, flags, ""),
            completed(AUTH),
            subprocess.CompletedProcess([], 0, flags.replace("--permission-prompts", ""), ""),
            completed({}, 2, "unknown option --safe-mode"),
        ]) as child:
            self.assertIn("Claude subscription", other.check_claude("sonnet[1m]"))
            for _ in range(2):
                with self.assertRaisesRegex(ModelError, "Update Claude Code"):
                    other.check_claude()
            self.assertEqual([c.args[0][-1] for c in child.call_args_list],
                             ["--help", "--json", "--help", "--help"])
            self.assertTrue(all(c.kwargs["data"] == "" for c in child.call_args_list))

    def test_checks_auth_then_sends_prompt_via_stdin_with_no_tools(self, _):
        def run(argv, *, data, cwd, env, timeout):
            self.assertFalse(set(env).intersection(SENSITIVE))
            self.assertEqual(list(Path(cwd).iterdir()), [])
            for flag in ("--safe-mode", "--disable-slash-commands", "--strict-mcp-config", "--no-chrome"):
                self.assertIn(flag, argv)
            self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
            if "auth" in argv:
                self.assertEqual(data, "")
                return completed(AUTH)
            self.assertNotIn("request", argv)
            self.assertEqual(data, "request")
            self.assertEqual(argv[argv.index("--tools") + 1], "")
            self.assertIn("--no-session-persistence", argv)
            self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
            self.assertEqual(timeout, 44)
            return completed({"is_error": False, "subtype": "success",
                              "result": '```json\n{"skip":true}\n```',
                              "modelUsage": {"claude-sonnet-test": {}},
                              "usage": {"input_tokens": 2, "output_tokens": 3, "cache_read_input_tokens": 5}})
        with patch.dict(os.environ, SENSITIVE), patch.object(other, "run_child", side_effect=run) as child:
            answer = other.ask_claude("request", model="sonnet", timeout=44)
            self.assertEqual(answer.value, {"skip": True})
            self.assertEqual(answer.model, "claude-sonnet-test")
            self.assertEqual(answer.tokens, 10)
            self.assertEqual(child.call_count, 2)

    def test_accepts_only_subscriptions(self, _):
        for fields in (dict(authMethod="apiKey"), dict(apiProvider="bedrock"), dict(loggedIn=False),
                       dict(subscriptionType=None), dict(apiKeySource="/login managed key")):
            with self.subTest(fields=fields), patch.object(other, "run_child",
                                                          return_value=completed(AUTH | fields)) as child:
                with self.assertRaises(ModelError):
                    other.ask_claude("test", model="", timeout=5)
                self.assertEqual(child.call_count, 1)

    def test_quota_exits_and_bad_envelopes(self, _):
        for envelope, limit in ((completed({"is_error": True, "result": "Usage limit reached"}), True),
                                (completed({}, 1, "rate_limit_error"), True), (completed({}), False),
                                (completed({"result": "no JSON"}), False)):
            with self.subTest(envelope=envelope), patch.object(other, "run_child",
                                                               side_effect=[completed(AUTH), envelope]):
                with self.assertRaises(ModelError) as error:
                    other.ask_claude("test", model="", timeout=7)
                self.assertEqual(error.exception.limit, limit)

    def test_refuses_option_like_model_name(self, _):
        with patch.object(other, "run_child") as child, self.assertRaises(ModelError):
            other.ask_claude("test", model="--tools", timeout=5)
        child.assert_not_called()


class CommandTest(unittest.TestCase):
    def test_shell_free_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "adapter with spaces.py"
            script.write_text("""import json, os, sys
from pathlib import Path
assert 'WIKILEAN_AGENT_TOKEN' not in os.environ
assert 'ANTHROPIC_API_KEY' not in os.environ and 'OPENAI_API_KEY' not in os.environ
assert Path.cwd() == Path.home().resolve()
assert not list(Path.cwd().iterdir())
assert sys.argv[1:] == ['$HOME; false']
data = json.load(sys.stdin)
assert data == {'prompt': 'example α', 'model': 'test'}
print(json.dumps({'skip': True}))
""", encoding="utf-8")
            cmd = shlex.join([sys.executable, str(script), "$HOME; false"])
            with patch.dict(os.environ, SENSITIVE):
                self.assertTrue(other.check_command(cmd))
                answer = other.ask_command("example α", command=cmd, model="test", timeout=10)
                self.assertEqual(answer.value, {"skip": True})
                self.assertEqual(answer.model, "test")

    def test_malformed_commands_or_output(self):
        for cmd in ["", "''", '"bad', "does-not-exist-bin-00000", "x\0x", f"echo {FAKE_TOKEN}"]:
            with self.subTest(cmd=cmd), self.assertRaises(ModelError):
                other.check_command(cmd)
        for body in ("", "null", "[]", "no", '{"a":1} trailing', '{"a":1}{}',
                     '{"a":NaN}', '{"a":1e999}', '{"a":1,"a":2}', json.dumps({"token": FAKE_TOKEN})):
            with self.subTest(body=body), patch.object(other, "run_child",
                                                      return_value=subprocess.CompletedProcess([], 0, body, "")):
                with self.assertRaises(ModelError) as error:
                    other.ask_command("test", model="", command=shlex.quote(sys.executable), timeout=10)
                self.assertNotIn(FAKE_TOKEN, str(error.exception))

    def test_diagnostics_do_not_disclose_commands_or_errors(self):
        for status in (2, 75):
            with patch.object(other, "run_child", return_value=completed({}, status, FAKE_TOKEN)):
                with self.assertRaises(ModelError) as error:
                    other.ask_command("test", model="", command=shlex.join([sys.executable, "private"]), timeout=10)
                self.assertNotIn(FAKE_TOKEN, str(error.exception))
                self.assertNotIn("private", str(error.exception))
                self.assertEqual(error.exception.limit, status == 75)

    def test_does_not_send_tokens(self):
        with patch.object(other, "run_child") as child:
            with self.assertRaises(ModelError):
                other.ask_command(FAKE_TOKEN, model="", command=shlex.quote(sys.executable), timeout=10)
            child.assert_not_called()


if __name__ == "__main__":
    unittest.main()
