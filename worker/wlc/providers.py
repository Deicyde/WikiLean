"""Choose one agent once. A failure never transfers a task to another provider."""
from __future__ import annotations

import http.client
import re
import shlex
import sys
import time
from dataclasses import dataclass
from typing import Callable

from .common import Answer, ModelError


def check(agent, command="", model=""):
    if agent == "ollama":
        from .ollama import check_local
        try:
            check_local(model)
        except SystemExit:
            raise ModelError("Ollama reported a usage limit.", limit=True) from None
        except (OSError, ValueError, http.client.HTTPException):
            raise ModelError("Start Ollama on loopback port 11434 and specify --model with an installed local tag.") from None
        return f"Local Ollama model {model}"
    if agent == "command":
        from .other import check_command
        return check_command(command, model)
    if agent == "codex":
        from .codex import check as check_codex
        return check_codex(model)
    if agent == "claude":
        from .other import check_claude
        return check_claude(model)
    raise ModelError("Choose auto, codex, claude, ollama or command.")


def choose(agent, command="", model=""):
    if agent != "auto":
        return agent, check(agent, command, model)
    errors = []
    for name in ("codex", "claude"):
        try:
            return name, check(name, model=model)
        except ModelError as exc:
            errors.append(f"{name} ({exc})")
    raise ModelError("No subscription agent is ready. " + " / ".join(errors))


class BudgetReached(Exception):
    pass


@dataclass
class Driver:
    agent: str
    requested: str = ""
    command: str = ""
    timeout: float = 300
    max_calls: int | None = None
    calls: int = 0
    tokens: int = 0
    reported: int = 0
    deadline: float | None = None
    progress: Callable[[str], None] | None = None

    @property
    def model(self):
        return self.requested or (self.agent + "-default")

    def exhausted(self):
        return ((self.max_calls is not None and self.calls >= self.max_calls)
                or (self.deadline is not None and time.monotonic() >= self.deadline))

    def __call__(self, prompt: str) -> Answer:
        if self.exhausted():
            raise BudgetReached("Local call or time limit reached. Resume with the same work command.")
        if not isinstance(prompt, str) or re.search(r"wla_[\w-]{43}", prompt):
            raise ModelError("Refusing input that may contain a WikiLean token.")
        self.calls += 1
        if self.progress:
            self.progress(f"Model call {self.calls} · {self.model}")
        kwargs = {"model": self.requested, "timeout": self.timeout}
        if self.agent == "codex":
            from .codex import ask
        elif self.agent == "claude":
            from .other import ask_claude as ask
        elif self.agent in ("command", "ollama"):
            from .other import ask_command as ask
            kwargs["command"] = self.command
            if self.agent == "ollama":
                from . import ollama
                kwargs["command"] = shlex.join([sys.executable, "-IB", ollama.__file__])
        else:
            raise ModelError("No model adapter selected.")
        answer = ask(prompt, **kwargs)
        if not isinstance(answer.value, dict):
            raise ModelError("The model must return one JSON object.")
        if answer.tokens is not None:
            self.tokens += answer.tokens
            self.reported += 1
        return answer
