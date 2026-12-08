#!/usr/bin/env python3
"""Hermetic tests for wiki/scripts/backup-d1.sh, with stub wrangler (via npx) and age.

The script must refuse to export when age or the backup recipients are missing or
invalid, and no run, failed or successful, may leave a plaintext dump or a
.partial file behind, or print the presigned URL wrangler logs for the dump. Run
in a terminal, it must ask before exporting. The stubs make no network calls;
PATH holds only them and the system tools the script needs, so a real age or
wrangler is never reached.
"""
from __future__ import annotations

import hashlib
import json
import locale
import os
import pty
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "wiki" / "scripts" / "backup-d1.sh"
BASH = shutil.which("bash") or "/bin/bash"
TOOLS = ("cat", "cut", "date", "du", "mkdir", "mktemp", "mv", "rm", "sed")
PLAINTEXT = "-- wikilean plaintext marker\nCREATE TABLE articles (slug TEXT);\n"
RECIPIENT = "age1" + "q" * 58
# The npx stub exits with this status when wrangler fails; the script must exit with it too.
WRANGLER_FAILURE = 7
# Presigned-looking URLs, one for each of wrangler's streams. The signature is what
# grants access, so neither a URL nor its signature may reach the script's output.
SIGNATURES = {stream: hashlib.sha256(stream.encode("ascii")).hexdigest() for stream in ("stdout", "stderr")}
URLS = {
    stream: f"https://d1-export-{stream}.stub.invalid/wikilean.sql?X-Amz-Algorithm=AWS4-HMAC-SHA256"
    "&X-Amz-Credential=STUB%2F20261120%2Fauto%2Fs3%2Faws4_request&X-Amz-Date=20261120T000000Z"
    f"&X-Amz-Expires=3600&X-Amz-SignedHeaders=host&X-Amz-Signature={signature}"
    for stream, signature in SIGNATURES.items()
}
# The rest of the stderr URL, after a byte that is not UTF-8 (run_script's invalid_byte).
URL_TAIL = "&X-Amz-Tail=" + hashlib.sha256(b"tail").hexdigest()
REDACTED_WARNING = "stub wrangler warning: export ready at [URL redacted]\n"
CALLER_STDIN = "caller stdin that age must not read\n"
# What the script shows in a terminal before it exports, in place of wrangler's own question.
QUESTION = (
    "The export may take some time, during which the wikilean D1 database will be unavailable to serve queries.\n"
    "Ok to proceed? (Y/n) "
)

# Each stub appends its argv (and what it read) to $STUB_LOG as one JSON line.
NPX_STUB = r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    env = {name: os.environ.get(name) for name in ("WRANGLER_LOG", "WRANGLER_WRITE_LOGS")}
    log.write(json.dumps({"tool": "npx", "argv": args, "env": env}) + "\n")
outputs = [arg for arg in args if arg.startswith("--output=")]
if args[:5] != ["wrangler", "d1", "export", "wikilean", "--remote"] or len(args) != 6 or len(outputs) != 1:
    sys.exit("npx stub: unexpected arguments %r" % (args,))
# Wrangler 4.151.3 logs the presigned URL on stdout unless WRANGLER_LOG hides it. The
# stub prints one on each stream whatever the settings, as a later wrangler might in a
# warning or an error.
url = os.environ["STUB_STDOUT_URL"]
print("stub wrangler: the export can also be downloaded for one hour from " + url, flush=True)
warning = b"stub wrangler warning: export ready at " + os.environ["STUB_STDERR_URL"].encode("ascii")
if "STUB_URL_TAIL" in os.environ:
    warning += b"\xff" + os.environ["STUB_URL_TAIL"].encode("ascii")
sys.stderr.buffer.write(warning + b"\n")
sys.stderr.buffer.flush()
mode = os.environ.get("STUB_EXPORT", "ok")
if mode != "fail":
    with open(outputs[0].split("=", 1)[1], "w") as dump:
        if mode != "empty":
            dump.write(os.environ["STUB_PLAINTEXT"])
if mode in ("fail", "fail-after-write"):
    print("stub wrangler: export failed", file=sys.stderr)
    sys.exit(int(os.environ["STUB_FAILURE"]))
'''

AGE_STUB = r'''
import hashlib, json, os, sys
args = sys.argv[1:]
if len(args) < 4 or args[0] != "-R" or args[2] != "-o":
    sys.exit("age stub: unexpected arguments %r" % (args,))
recipients = [line for line in open(args[1]).read().splitlines() if line.strip()]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps({"tool": "age", "argv": args, "recipients": recipients}) + "\n")
for line in recipients:
    if line.startswith("ecdsa-sha2-"):
        # Real age warns about SSH key types it cannot use and skips them.
        print("age: warning: ignoring unsupported SSH key of type ecdsa-sha2-nistp256", file=sys.stderr)
    elif not line.startswith("age1"):
        sys.exit("age: error: unknown recipient type: %r" % line)
if args[3] == "/dev/null" and len(args) == 4:
    # Real age reads the plaintext from stdin here, so the check must redirect it.
    if sys.stdin.read():
        sys.exit("age stub: the recipient check read the caller's stdin")
    sys.exit(0)
if len(args) != 5:
    sys.exit("age stub: unexpected arguments %r" % (args,))
with open(args[4], "rb") as source:
    digest = hashlib.sha256(source.read()).hexdigest()
with open(args[3], "w") as encrypted:
    encrypted.write("age-encryption.org/v1\n")
    if os.environ.get("STUB_ENCRYPT") == "fail-after-write":
        sys.exit("age: error: write failed")
    encrypted.write("stub ciphertext " + digest + "\n")
'''


def utf8_locale() -> str | None:
    """A UTF-8 locale this host has (macOS has no C.UTF-8), or None."""
    saved = locale.setlocale(locale.LC_CTYPE)
    try:
        for name in ("C.UTF-8", "en_US.UTF-8"):
            try:
                locale.setlocale(locale.LC_CTYPE, name)
            except locale.Error:
                continue
            return name
        return None
    finally:
        locale.setlocale(locale.LC_CTYPE, saved)


def read_available(fd: int) -> bytes:
    """Everything that can be read from `fd` now, without waiting."""
    os.set_blocking(fd, False)
    data = b""
    while True:
        try:
            chunk = os.read(fd, 4096)
        except BlockingIOError:
            return data
        if not chunk:
            return data
        data += chunk


def terminal_text(data: bytes) -> str:
    """Decode a stream, undoing the terminal's \\r\\n for each \\n."""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


class BackupScriptTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = Path(tempfile.mkdtemp(prefix="backup-d1-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.sandbox)
        self.tools = self.sandbox / "tools"
        self.stubs = self.sandbox / "stubs"
        self.stubs_without_age = self.sandbox / "stubs-without-age"
        for directory in (self.tools, self.stubs, self.stubs_without_age):
            directory.mkdir()
        for name in TOOLS:
            found = shutil.which(name)
            self.assertIsNotNone(found, f"{name} is required to run backup-d1.sh")
            (self.tools / name).symlink_to(found)
        for directory, name, body in (
            (self.stubs, "npx", NPX_STUB),
            (self.stubs, "age", AGE_STUB),
            (self.stubs_without_age, "npx", NPX_STUB),
        ):
            stub = directory / name
            stub.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
            stub.chmod(0o755)
        self.tmp = self.sandbox / "tmp"
        self.cwd = self.sandbox / "cwd"
        self.tmp.mkdir()
        self.cwd.mkdir()
        self.out = self.sandbox / "out"
        self.log = self.sandbox / "stub-log.jsonl"
        self.log.touch()

    def run_script(
        self,
        *,
        recipients: str | None = RECIPIENT,
        export: str = "ok",
        encrypt: str = "ok",
        with_age: bool = True,
        caller_env: dict[str, str] | None = None,
        invalid_byte: bool = False,
        terminal: tuple[str, ...] = (),
        answer: bytes = b"",
    ) -> subprocess.CompletedProcess[str]:
        """Run the script with pipes, or with a terminal for the streams `terminal` names
        ("stdin", "stdout"). With both, wait for the question and type `answer`."""
        stubs = self.stubs if with_age else self.stubs_without_age
        env = {
            **(caller_env or {}),
            "PATH": f"{stubs}{os.pathsep}{self.tools}",
            "HOME": str(self.sandbox),
            "TMPDIR": str(self.tmp),
            "STUB_LOG": str(self.log),
            "STUB_EXPORT": export,
            "STUB_ENCRYPT": encrypt,
            "STUB_PLAINTEXT": PLAINTEXT,
            "STUB_FAILURE": str(WRANGLER_FAILURE),
            "STUB_STDOUT_URL": URLS["stdout"],
            "STUB_STDERR_URL": URLS["stderr"],
        }
        if invalid_byte:
            env["STUB_URL_TAIL"] = URL_TAIL
        if recipients is not None:
            env["BACKUP_AGE_RECIPIENTS"] = recipients
        argv = [BASH, str(SCRIPT), str(self.out)]
        if terminal:
            result = self.run_in_terminal(argv, env, set(terminal), answer)
        else:
            result = subprocess.run(
                argv,
                cwd=self.cwd,
                env=env,
                input=CALLER_STDIN,
                capture_output=True,
                # A leaked byte that is not UTF-8 must fail an assertion below, not the decoding.
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
        output = result.stdout + result.stderr
        self.assertNotIn(PLAINTEXT, output, "the dump must never be printed")
        for secret in (*URLS.values(), *SIGNATURES.values(), URL_TAIL):
            self.assertNotIn(secret, output, "a presigned URL must never be printed")
        return result

    def run_in_terminal(
        self, argv: list[str], env: dict[str, str], streams: set[str], answer: bytes
    ) -> subprocess.CompletedProcess[str]:
        master, slave = pty.openpty()
        process = None
        try:
            process = subprocess.Popen(
                argv,
                cwd=self.cwd,
                env=env,
                stdin=slave if "stdin" in streams else subprocess.PIPE,
                stdout=slave if "stdout" in streams else subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            screen = b""
            if streams == {"stdin", "stdout"}:
                # Answer once the question is on the screen, as a person would.
                screen = self.read_terminal_until(master, QUESTION, process)
                os.write(master, answer)
            elif "stdin" in streams:
                # Typed ahead: a script that asked here would read it and stop.
                os.write(master, b"n\n")
            stdout, stderr = process.communicate(
                None if "stdin" in streams else CALLER_STDIN.encode("utf-8"), timeout=60
            )
            if "stdout" in streams:
                # This process still holds the terminal open, so what the script wrote to it can
                # still be read: macOS drops it once the last copy is closed.
                stdout = screen + read_available(master)
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            os.close(slave)
            os.close(master)
        return subprocess.CompletedProcess(argv, process.returncode, terminal_text(stdout), terminal_text(stderr))

    def read_terminal_until(self, master: int, text: str, process: subprocess.Popen) -> bytes:
        """Read what the script writes to the terminal until it shows `text`."""
        screen = b""
        deadline = time.monotonic() + 30
        while text not in terminal_text(screen):
            if select.select([master], [], [], 0.1)[0]:
                screen += os.read(master, 4096)
            elif process.poll() is not None or time.monotonic() > deadline:
                self.fail(f"the script did not ask; the terminal shows {screen!r}")
        return screen

    def calls(self, tool: str) -> list[dict]:
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        return [row for row in rows if row["tool"] == tool]

    def assert_no_plaintext_or_partial(self) -> None:
        marker = PLAINTEXT.encode("utf-8")
        for path in self.sandbox.rglob("*"):
            if path.is_symlink() or not path.is_file() or path.parent in (self.stubs, self.stubs_without_age):
                continue
            with self.subTest(path=str(path.relative_to(self.sandbox))):
                self.assertFalse(path.name.endswith(".partial"))
                self.assertFalse(path.name.endswith(".sql"))
                self.assertNotIn(marker, path.read_bytes())
        self.assertEqual(list(self.tmp.iterdir()), [], "the private work directory must be removed")

    def assert_refused_before_export(self, result: subprocess.CompletedProcess[str], message: str) -> None:
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertEqual(self.calls("npx"), [], "nothing may be exported")
        self.assertFalse(self.out.exists(), "the destination must not be created")
        self.assert_no_plaintext_or_partial()

    def assert_failed_without_backup(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.calls("npx")), 1)
        self.assertEqual(list(self.out.iterdir()), [], "a failed run must leave no backup file")
        self.assert_no_plaintext_or_partial()

    def test_missing_age_refuses_before_export(self):
        result = self.run_script(with_age=False)
        self.assert_refused_before_export(result, "age not found")

    def test_unset_recipients_refuse_before_export(self):
        result = self.run_script(recipients=None)
        self.assert_refused_before_export(result, "BACKUP_AGE_RECIPIENTS is empty")
        self.assertEqual(self.calls("age"), [])

    def test_blank_recipients_refuse_before_export(self):
        for recipients in ("", " \n\t\n "):
            with self.subTest(recipients=recipients):
                result = self.run_script(recipients=recipients)
                self.assert_refused_before_export(result, "BACKUP_AGE_RECIPIENTS is empty")
                self.assertEqual(self.calls("age"), [])

    def test_invalid_recipients_refuse_before_export(self):
        for recipients in ("not-a-key", f"{RECIPIENT}\nAGE-SECRET-KEY-1QQQQ"):
            with self.subTest(recipients=recipients):
                result = self.run_script(recipients=recipients)
                self.assert_refused_before_export(result, "not a valid age recipient list")

    def test_recipient_age_would_skip_refuses_before_export(self):
        result = self.run_script(recipients=f"{RECIPIENT}\necdsa-sha2-nistp256 AAAAE2VjZHNh spare")
        self.assert_refused_before_export(result, "refusing to export")
        self.assertIn("unsupported SSH key", result.stderr)

    def test_export_failure_leaves_nothing(self):
        for export in ("fail", "fail-after-write"):
            with self.subTest(export=export):
                self.log.write_text("", encoding="utf-8")
                result = self.run_script(export=export)
                self.assert_failed_without_backup(result)
                # pipefail: the redactor at the end of the pipe must not replace wrangler's status,
                # and wrangler's errors still reach the caller, redacted.
                self.assertEqual(result.returncode, WRANGLER_FAILURE)
                self.assertIn("stub wrangler: export failed\n", result.stderr)
                self.assertIn(REDACTED_WARNING, result.stderr)
                self.assertEqual(len(self.calls("age")), 1, "only the recipient check may run")

    def test_wrangler_stdout_is_dropped_and_its_stderr_redacted(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(REDACTED_WARNING, result.stderr)
        self.assertNotIn("the export can also be downloaded", result.stdout + result.stderr)

    def test_wrangler_gets_the_quiet_log_settings(self):
        # They win over a caller's own, which would print the URL or write it to the debug log.
        for caller_env in ({}, {"WRANGLER_LOG": "debug", "WRANGLER_WRITE_LOGS": "true"}):
            with self.subTest(caller_env=caller_env):
                self.log.write_text("", encoding="utf-8")
                result = self.run_script(caller_env=caller_env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                (export,) = self.calls("npx")
                self.assertEqual(export["env"], {"WRANGLER_LOG": "warn", "WRANGLER_WRITE_LOGS": "false"})

    def test_redaction_takes_any_byte_in_a_utf8_locale(self):
        # In a UTF-8 locale macOS sed stops at a byte that is not UTF-8, which would fail a
        # good backup, so the script runs it in the C locale.
        name = utf8_locale()
        if name is None:
            self.skipTest("no UTF-8 locale on this host")
        result = self.run_script(caller_env={"LC_ALL": name}, invalid_byte=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(REDACTED_WARNING, result.stderr)
        self.assert_no_plaintext_or_partial()

    def test_terminal_run_asks_and_a_no_exports_nothing(self):
        # Wrangler asks before a remote export only when its stdin and stdout are a terminal,
        # and the script discards its stdout, so the script asks in its place.
        for answer in (b"n\n", b"no\n", b"later\n", b"\x04"):  # \x04 is end of input (Ctrl-D)
            with self.subTest(answer=answer):
                self.log.write_text("", encoding="utf-8")
                result = self.run_script(terminal=("stdin", "stdout"), answer=answer)
                self.assertIn(QUESTION, result.stdout)
                self.assert_refused_before_export(result, "Not exporting.")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(len(self.calls("age")), 1, "the recipients are checked before the question")

    def test_terminal_run_asks_and_a_yes_exports(self):
        for answer in (b"\n", b"y\n", b"Yes\n"):  # an empty answer is yes, as in wrangler
            with self.subTest(answer=answer):
                self.log.write_text("", encoding="utf-8")
                shutil.rmtree(self.out, ignore_errors=True)
                result = self.run_script(terminal=("stdin", "stdout"), answer=answer)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(QUESTION, result.stdout)
                (export,) = self.calls("npx")
                self.assertEqual(export["env"], {"WRANGLER_LOG": "warn", "WRANGLER_WRITE_LOGS": "false"})
                self.assertEqual(len(list(self.out.glob("wikilean-*.sql.age"))), 1)
                self.assert_no_plaintext_or_partial()

    def test_no_question_unless_stdin_and_stdout_are_a_terminal(self):
        # Where wrangler would go ahead without asking, as in a cron run, so does the script.
        for terminal in (("stdin",), ("stdout",)):
            with self.subTest(terminal=terminal):
                self.log.write_text("", encoding="utf-8")
                shutil.rmtree(self.out, ignore_errors=True)
                result = self.run_script(terminal=terminal)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn("Ok to proceed?", result.stdout + result.stderr)
                self.assertEqual(len(self.calls("npx")), 1)
                self.assertEqual(len(list(self.out.glob("wikilean-*.sql.age"))), 1)

    def test_empty_export_is_not_encrypted(self):
        result = self.run_script(export="empty")
        self.assert_failed_without_backup(result)
        self.assertIn("empty export", result.stderr)
        self.assertEqual(len(self.calls("age")), 1, "only the recipient check may run")

    def test_encryption_failure_leaves_no_partial(self):
        result = self.run_script(encrypt="fail-after-write")
        self.assert_failed_without_backup(result)
        self.assertEqual(len(self.calls("age")), 2)

    def test_success_keeps_only_the_encrypted_backup(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (export,) = self.calls("npx")
        dump = Path(export["argv"][5].split("=", 1)[1])
        self.assertTrue(dump.is_relative_to(self.tmp), "the plaintext must stay in the private temp dir")
        check, encrypt = self.calls("age")
        self.assertEqual(check["argv"][2:], ["-o", "/dev/null"])
        self.assertEqual(encrypt["recipients"], [RECIPIENT])
        self.assertEqual(encrypt["argv"][4], str(dump))
        (backup,) = self.out.iterdir()
        self.assertRegex(backup.name, r"^wikilean-\d{8}T\d{6}Z\.sql\.age$")
        self.assertEqual(encrypt["argv"][3], f"{backup}.partial")
        self.assertTrue(backup.read_text(encoding="utf-8").startswith("age-encryption.org/v1\n"))
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode) & 0o077, 0, "no group or other access")
        self.assertIn(f"wrote {backup}", result.stdout)
        self.assert_no_plaintext_or_partial()


if __name__ == "__main__":
    unittest.main()
