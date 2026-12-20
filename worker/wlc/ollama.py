#!/usr/bin/env python3
"""WikiLean command adapter for an installed local Ollama model.

Choose this file as the executable and pass the tag shown by "ollama list"
to the worker with --model. The daemon must be trusted, listen on loopback
port 11434, and have enough context for the full prompt. For strict local
operation, disable cloud features on the Ollama daemon as well.
"""
from __future__ import annotations

import http.client
import json
import re
import sys


def request(path: str, body: dict | None = None) -> dict:
    # HTTPConnection uses no ambient proxy and never follows a redirect.
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=600)
    try:
        if body is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status == 429:
            raise SystemExit(75)
        if response.status != 200:
            raise ValueError(f"Ollama returned HTTP {response.status}.")
        raw = response.read(8_388_609)
        if len(raw) > 8_388_608:
            raise ValueError("Oversize Ollama response.")
        decoded = json.loads(raw)
        if not isinstance(decoded, dict) or decoded.get("error"):
            raise ValueError("Invalid Ollama response.")
        return decoded
    finally:
        conn.close()


def local(info: dict) -> bool:
    return not info.get("remote_model") and not info.get("remote_host")


def check_local(model: str) -> None:
    if (not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*(:[\w.-]+)?", model)
            or "cloud" in model.lower()):
        raise ValueError("Choose an installed local model.")
    names = {model} if ":" in model else {model, model + ":latest"}
    entries = request("/api/tags").get("models")
    if not isinstance(entries, list) or not any(
        isinstance(row, dict) and row.get("name", row.get("model")) in names and local(row)
        for row in entries
    ):
        raise ValueError("No installed local model with that name.")
    if not local(request("/api/show", {"model": model})):
        raise ValueError("Remote models are disabled.")


def generate(model: str, prompt: str) -> str:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Provide a prompt.")
    check_local(model)
    result = request("/api/generate", {
        "model": model, "prompt": prompt, "stream": False, "format": "json",
        "options": {"temperature": 0}, "truncate": False, "shift": False,
    })
    answer = result.get("response")
    if (not local(result) or result.get("done") is not True or result.get("done_reason") != "stop"
            or not isinstance(answer, str) or not isinstance(json.loads(answer), dict)):
        raise ValueError("Expected one complete JSON object.")
    return answer.strip()


def main() -> int:
    try:
        task = json.load(sys.stdin)
        if not isinstance(task, dict):
            raise ValueError
        print(generate(task.get("model"), task.get("prompt")))
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        print("Check the local Ollama service, installed model, context size and JSON response.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
