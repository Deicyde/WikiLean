"""Provider-neutral model protocol and cancellable process runner."""
from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Answer:
    value: dict
    model: str
    duration_ms: int
    tokens: int | None = None


class ModelError(Exception):
    def __init__(self, message: str, *, limit: bool = False, retryable: bool = False):
        super().__init__(message)
        self.limit = limit
        self.retryable = retryable


def run_child(argv: list[str], *, data: str, cwd: str, env: dict[str, str],
              timeout: float) -> subprocess.CompletedProcess[str]:
    """Keep one process group per request, including adapter grandchildren."""
    try:
        process = subprocess.Popen(
            argv, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", close_fds=True,
        )
    except OSError as exc:
        raise ModelError(f"Cannot launch the model command ({type(exc).__name__}).") from None
    try:
        out, err = process.communicate(data, timeout=timeout)
    except BaseException as exc:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=1.5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream:
                    stream.close()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise ModelError(f"Model timed out after {timeout:g}s.", retryable=True) from None
        if isinstance(exc, OSError):
            raise ModelError("Model communication failed.", retryable=True) from None
        raise
    return subprocess.CompletedProcess(argv, process.returncode, out, err)
