"""Tool-free Claude Code and a shell-free adapter for a trusted local program.

The program reads {"model": "...", "prompt": "..."} on stdin, prints only
the answer object on stdout and signals exhausted quota with exit status 75.
It is trusted code running as the local user. A fresh HOME and a small environment
prevent accidental credential inheritance, but do not sandbox the executable.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
import time

from .common import Answer, ModelError, run_child

_COMMON_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR")
_CLAUDE_ENV = ("HOME", "USER", "LOGNAME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME",
               "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_STATE_HOME",
               "TMPDIR", "NODE_EXTRA_CA_CERTS")
_CLAUDE_FLAGS = ["--safe-mode", "--setting-sources", "", "--strict-mcp-config",
                 "--disable-slash-commands", "--no-chrome"]
_CLAUDE_PRINT = ["-p", "--output-format", "json", "--tools", "", "--no-session-persistence",
                 "--permission-mode", "dontAsk", "--permission-prompts", "none"]
_LIMIT = re.compile(r"\b429\b|rate[_ -]?limit|usage[_ -]?limit|quota (?:exceeded|exhausted)|"
                    r"(?:hit your|reached your) (?:session |weekly |monthly |usage )?limit|"
                    r"(?:5-hour|session|weekly|monthly) limit reached|out of extra usage", re.I)
_TOKEN = re.compile(r"wla_[A-Za-z0-9_-]{43}")


def _guard(*values: str) -> None:
    if any(_TOKEN.search(v) for v in values):
        raise ModelError("Refusing data containing a WikiLean credential.")


def _object(text: str) -> dict:
    """Never include a provider's output or command arguments in a diagnostic."""
    def unique(pairs):
        obj = dict(pairs)
        if len(pairs) != len(obj):
            raise ValueError
        return obj

    def invalid(_):
        raise ValueError

    try:
        obj = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
        if not isinstance(obj, dict):
            raise ValueError
        # Also check escaped strings, e.g. a token written with a Unicode escape.
        rendered = json.dumps(obj, ensure_ascii=False, allow_nan=False)
        rendered.encode("utf-8")
        _guard(rendered)
        return obj
    except (ValueError, RecursionError):
        raise ModelError("Expected exactly one valid JSON object from the model.") from None


def _resolve(name: str) -> str:
    exe = shutil.which(os.path.expanduser(name))
    if not exe:
        raise ModelError("Model executable unavailable. Check the command and PATH.")
    # Preserve symlinks, including virtual environment Python executables.
    path = os.path.abspath(exe)
    _guard(path)
    return path


def _argv(command: str) -> list[str]:
    _guard(command)
    try:
        parts = shlex.split(command)
    except ValueError:
        raise ModelError("Malformed quoting in the model command.") from None
    if not parts or not parts[0] or "\0" in command:
        raise ModelError("Provide a valid executable for the command adapter.")
    return [_resolve(parts[0]), *parts[1:]]


def _env(names: tuple[str, ...]) -> dict[str, str]:
    result = {k: os.environ[k] for k in (*_COMMON_ENV, *names) if k in os.environ}
    _guard(*result.values())
    return result


def _failure(provider: str, result, *, quota_exit: bool = False) -> ModelError:
    if quota_exit or _LIMIT.search(result.stdout + "\n" + result.stderr):
        return ModelError(f"{provider} reported a usage limit.", limit=True)
    return ModelError(f"{provider} failed (exit {result.returncode}). Check its login and settings.")


def check_command(command: str, model: str = "") -> str:
    _guard(model)
    _argv(command)
    return "Trusted external command found (not run)"


def ask_command(prompt: str, *, model: str, timeout: float, command: str) -> Answer:
    _guard(prompt, model)
    argv = _argv(command)
    data = json.dumps({"model": model, "prompt": prompt}, ensure_ascii=False) + "\n"
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="wl-command-") as empty:
        env = _env(())
        env.update(HOME=empty, TMPDIR=empty)
        result = run_child(argv, data=data, cwd=empty, env=env, timeout=timeout)
    if result.returncode:
        raise _failure("External command", result, quota_exit=result.returncode == 75)
    return Answer(_object(result.stdout), model or "command", int((time.monotonic() - started) * 1000))


def _claude_session(*, check_flags: bool = False) -> tuple[list[str], dict[str, str], str]:
    env = _env(_CLAUDE_ENV)
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    argv = [_resolve("claude"), *_CLAUDE_FLAGS]
    with tempfile.TemporaryDirectory(prefix="wl-claude-status-") as empty:
        if check_flags:
            help_result = run_child([*argv, "--help"], data="", cwd=empty, env=env, timeout=20)
            required = [arg for arg in (*_CLAUDE_FLAGS, *_CLAUDE_PRINT, "--model") if arg.startswith("--")]
            if help_result.returncode or not all(flag in help_result.stdout for flag in required):
                raise ModelError("Update Claude Code to a current version with --permission-prompts "
                                 "(v2.1.259 or later), then run wikilean-agent doctor --agent claude.")
        result = run_child([*argv, "auth", "status", "--json"], data="", cwd=empty,
                           env=env, timeout=20)
    auth = _object(result.stdout) if not result.returncode else {}
    plan = auth.get("subscriptionType")
    if (auth.get("loggedIn") is not True or auth.get("authMethod") != "claude.ai"
            or auth.get("apiProvider") != "firstParty"
            or plan not in ("pro", "max", "team", "enterprise", "ultra")
            or auth.get("apiKeySource") not in (None, "", "none")):
        raise ModelError("No verified Claude subscription. Run 'claude auth login' with a Claude plan.")
    return argv, env, plan


def _validate_claude_model(model: str) -> None:
    _guard(model)
    if model and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}", model):
        raise ModelError("Invalid Claude model name. Use a Claude model name or omit --model.")


def check_claude(model: str = "") -> str:
    _validate_claude_model(model)
    return f"Claude subscription ({_claude_session(check_flags=True)[2]})"


def ask_claude(prompt: str, *, model: str, timeout: float) -> Answer:
    _guard(prompt)
    _validate_claude_model(model)
    argv, env, _ = _claude_session()
    argv += _CLAUDE_PRINT
    if model:
        argv.extend(["--model", model])
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="wl-claude-") as empty:
        result = run_child(argv, data=prompt, cwd=empty, env=env, timeout=timeout)
    if result.returncode:
        raise _failure("Claude Code", result)
    envelope = _object(result.stdout)
    if envelope.get("is_error") or envelope.get("subtype") not in (None, "success"):
        if _LIMIT.search(result.stdout):
            raise ModelError("Claude Code reported a usage limit.", limit=True)
        raise ModelError("Claude Code returned an error response.")
    text = envelope.get("result")
    if not isinstance(text, str):
        raise ModelError("Claude Code returned no result.")
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, re.S | re.I)
    value = _object(fenced.group(1) if fenced else text)
    named = envelope.get("model")
    by_model = envelope.get("modelUsage")
    if not named and isinstance(by_model, dict) and len(by_model) == 1:
        named = next(iter(by_model))
    if not isinstance(named, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}", named):
        named = model or "claude"
    usage = envelope.get("usage")
    total = None
    if isinstance(usage, dict):
        counts = [usage[k] for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                      "cache_read_input_tokens") if k in usage]
        if counts and all(type(n) is int and n >= 0 for n in counts):
            total = sum(counts)
    return Answer(value, named, int((time.monotonic() - started) * 1000), total)
