"""`wikilean start`: from a fresh install to "ready", one question at a time.

Four steps, in order, each of which says what it is doing and why in one line,
and each of which is safe to run again: a step that is already done says so and
moves on, so `wikilean start` resumes wherever it stopped and is also how the
pipeline is brought up to date.

1. **Claude Code** — installed and logged in (doctor.py's checks). If not, it
   prints the exact step and stops: every round runs on the contributor's own
   Claude plan.
2. **The account** — a WikiLean agent token, with no copy and paste. The CLI
   listens on ``127.0.0.1`` on a port the system picks, opens
   ``/agents/connect?port=<p>&state=<s>`` in the browser, and the page, once
   the person presses Connect, mints a token through the same route as
   ``/agents`` and POSTs it back to ``http://127.0.0.1:<p>/callback`` with the
   ``state``. The CLI keeps it only if the ``state`` is the one it made, stores
   it exactly as ``wikilean login`` does (secrets.py), and closes the listener.
   ``--paste`` is the old hidden prompt, for a machine with no browser.
3. **The pipeline** — the code a round runs, set up in the data directory: a
   CPython 3.12 of its own through uv, a clone of ``main``, a venv with
   ``requirements-ci.txt``, and the config fields the locate unit reads
   (``locate_enabled``, ``locate_checkout``, ``locate_workdir`` and
   ``locate_python``, the venv's interpreter, so no venv is ever activated), and
   ``extract_consent``, the yes to extraction rounds that a config from before
   the extract unit is asked for once (extract.py).
4. **The check** — ``doctor`` and the extract and locate units' dry runs, all
   free. Then "Ready", what a round is, and an offer to start one.

Nothing here spends model usage or writes to WikiLean, except the token the
person mints by pressing Connect, and the round they agree to at the end.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets as _random
import shutil
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Callable

from . import journal, model
from .config import Config, config_path, config_problem, data_dir, ensure_dir, write_private
from .secrets import TokenError, fingerprint, load_token, read_token_from, store_token, valid_token
from .site import Site, SiteError

# What `start` clones. A test (and only a test) points it at a local repository.
REPO_URL = "https://github.com/Deicyde/WikiLean"
REPO_ENV = "WIKILEAN_START_REPO"
# The interpreter --stage results accepts (scripts/articles/build_store.py
# interpreter_problem), as a uv request: uv installs the newest 3.12 that fits.
PYTHON_REQUEST = "cpython>=3.12.13,<3.13"
# How long the account step waits for the browser before it gives up.
CONNECT_TIMEOUT = 600.0
# The callback's body is two short fields; anything longer is not ours.
MAX_CALLBACK_BYTES = 4096
# Measured in a clean Debian container, from the one line to "Ready": the checkout 650 MB,
# the venv 360 MB, uv's Python 110 MB, and uv's cache 370 MB that is nearly all hard links
# into the venv (install.sh keeps no copy of the repository it installs this command from):
# 1.2 GB for the whole home directory. An extraction package (the work a round takes first)
# is its articles' renderings and the cut, a few MB in a claim directory of its own; a locate
# package, which runs only once locate is turned on, brings its declaration index
# (docs/START-CONTRIBUTING.md section 3 says about 2 GB), and nothing deletes either.
DISK_NOTE = ("about 1.2 GB; each extraction package adds a few MB, and each locate package "
             "(only if you turn locate on) about 2 GB")
# What a round may cost once the pipeline is set up, said again where the round is offered.
# Measured: a four-article, 49 KB package took 16 min 50 s and $4.60 at API prices, so a
# full one (60,000 characters) is about 20-25 minutes and $5–6.
PACKAGE_COST = ("it may cut a whole extraction package: usually under half an hour, and about "
                "$5–6 of usage at API prices for a full package")
INSTALL_CLAUDE = "curl -fsSL https://claude.ai/install.sh | bash"
INSTALL_UV = "curl -LsSf https://astral.sh/uv/install.sh | sh"

# What a round is, in one sentence. Kept here, apart from the code, so the next
# kind of work only has to change these words.
ROUND_TEXT = ("A round does one piece of open work with your Claude. When an extraction package "
              "is open, your Claude cuts a few articles into their statements, in its own words; "
              "WikiLean's gate checks every cut, and the round seals the set and submits it "
              "(usually under half an hour). Otherwise it re-checks or tags a link.")


@dataclass
class World:
    """Everything `start` reaches outside the process, so a test can stand in for it."""

    ask: Callable[[str], str] = input
    # Flushed, so a line comes out before the output of the command it announces.
    say: Callable[[str], None] = lambda line: print(line, flush=True)
    open_browser: Callable[[str], bool] = webbrowser.open
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run
    which: Callable[[str], str | None] = shutil.which
    site_factory: Callable[..., Site] = Site
    platform: str = sys.platform
    connect_timeout: float = CONNECT_TIMEOUT
    read_secret: Callable[[], str] = field(
        default=lambda: read_token_from(sys.stdin, prompt="  Paste the token (hidden): "))


def pipeline_paths() -> tuple[Path, Path, Path]:
    """The checkout, its venv and the work directory, all in the data directory."""
    root = data_dir()
    return root / "WikiLean", root / "venv", root / "work"


def venv_python(venv: Path) -> Path:
    return venv / "bin" / "python"


def yes(world: World, question: str, *, default: bool) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    try:
        answer = world.ask(f"{question} {hint} ").strip().lower()
    except EOFError:
        world.say("")
        return default
    if not answer:
        return default
    return answer in ("y", "yes")


# ---- 1. Claude Code ------------------------------------------------------------


def step_claude(world: World) -> bool:
    from .doctor import claude_logged_in

    world.say("1. Claude Code: checking it is installed and logged in, because every round runs "
              "on your own Claude plan.")
    binary = model.installed()
    if binary is None:
        world.say("   Claude Code is not installed. Install it, run `claude` once to log in, then "
                  "run `wikilean start` again:")
        world.say(f"     {INSTALL_CLAUDE}")
        world.say("   (other ways: https://docs.claude.com/en/docs/claude-code/setup)")
        return False
    logged_in, where = claude_logged_in()
    if not logged_in:
        world.say(f"   Claude Code is installed ({binary}) but not logged in. Run `claude`, log in, "
                  "then run `wikilean start` again.")
        return False
    world.say(f"   ok: {binary}, logged in")
    return True


# ---- 2. The account --------------------------------------------------------------


class _Callback(BaseHTTPRequestHandler):
    """The one request the listener answers: POST /callback with the token and the state."""

    server: _Listener
    # Seconds a connection may sit silent (a browser's speculative preconnect) before it is dropped.
    timeout = 10

    def do_POST(self) -> None:  # noqa: N802 (http.server's spelling)
        listener = self.server
        if self.headers.get("Host", "") != f"127.0.0.1:{listener.port}":
            # A name that resolves here (DNS rebinding) is not the page we opened.
            return self._answer(400, "Wrong host.")
        if urllib.parse.urlsplit(self.path).path != "/callback":
            return self._answer(404, "Not found.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._answer(411, "Length required.")
        if not 0 < length <= MAX_CALLBACK_BYTES:
            return self._answer(413, "Too large.")
        fields = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace"),
                                       max_num_fields=4)
        state = (fields.get("state") or [""])[0]
        token = (fields.get("token") or [""])[0]
        if not hmac.compare_digest(state.encode("utf-8"), listener.state.encode("utf-8")):
            listener.refused += 1
            return self._answer(403, "This is not the connection wikilean is waiting for. "
                                     "Go back to your terminal and run `wikilean start` again.")
        if not valid_token(token):
            listener.refused += 1
            return self._answer(400, "That is not a WikiLean agent token.")
        listener.token = token
        # Back to the site's own page, which says what to do next; the token is in no URL.
        self.send_response(303)
        self.send_header("Location", f"{listener.base_url}/agents/connect/done")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        self._answer(404, "wikilean is waiting for the WikiLean site; go back to that tab.")

    def _answer(self, status: int, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # http.server logs every request to stderr; nothing of this one belongs on screen.
        pass


class _Listener(HTTPServer):
    def __init__(self, base_url: str):
        super().__init__(("127.0.0.1", 0), _Callback)
        self.base_url = base_url
        self.port = self.server_address[1]
        self.state = _random.token_urlsafe(32)
        self.token: str | None = None
        self.refused = 0
        self.timeout = 0.5


def connect_url(base_url: str, port: int, state: str) -> str:
    return f"{base_url}/agents/connect?" + urllib.parse.urlencode({"port": port, "state": state})


def receive_token(world: World, base_url: str) -> str | None:
    """Open the connect page and wait for its POST; the token, or None (timed out)."""
    listener = _Listener(base_url)
    try:
        url = connect_url(base_url, listener.port, listener.state)
        world.say("   Opening your browser. Sign in if it asks, then press Connect. If no browser "
                  "opens, open this address yourself:")
        world.say(f"     {url}")
        try:
            world.open_browser(url)
        except Exception:  # a missing or broken browser is what the printed URL is for
            pass
        deadline = time.monotonic() + world.connect_timeout
        while listener.token is None and time.monotonic() < deadline:
            listener.handle_request()
        return listener.token
    finally:
        listener.server_close()


def step_account(world: World, config: Config, *, paste: bool) -> bool:
    world.say("2. Your WikiLean account: connecting this computer, so your rounds are sent "
              "under your name.")
    stored = load_token()
    if stored is not None:
        try:
            user = world.site_factory(config.base_url, stored.token).me()
        except SiteError as exc:
            if exc.code != "bad_token" and exc.status not in (401, 403):
                world.say(f"   cannot reach {config.base_url} to check your token: {exc}")
                return False
            user = None
        if user and user.get("role") == "agent":
            world.say(f"   ok: already connected as {user.get('name')}, owner {user.get('ownerId') or 'none'}")
            return True
        if stored.source == "environment":
            world.say("   WIKILEAN_AGENT_TOKEN is set in this shell and the site does not accept it. "
                      "Unset it and run `wikilean start` again.")
            return False
        world.say("   The token stored here no longer works (revoked?), so this connects again.")
    if paste:
        world.say(f"   Mint a token at {config.base_url}/agents and paste it here.")
        token = world.read_secret()
    else:
        token = receive_token(world, config.base_url)
        if token is None:
            world.say(f"   No answer from the browser in {world.connect_timeout / 60:.0f} minutes, so "
                      "nothing was stored. Run `wikilean start` again, or `wikilean start --paste`.")
            journal.write("start", step="account", ok=False, result="timeout")
            return False
    if not token or not valid_token(token):
        world.say("   That is not a WikiLean agent token (it starts 'wla_'); nothing was stored.")
        return False
    try:
        where = store_token(token)
    except TokenError as exc:
        world.say(f"   could not store the token: {exc}")
        return False
    journal.write("login", store=where, fingerprint=fingerprint(token), via="start")
    try:
        user = world.site_factory(config.base_url, token).me()
    except SiteError as exc:
        world.say(f"   stored in the {where}, but the site did not accept it: {exc}")
        return False
    # The owner is the account the token works for: it should be yours.
    world.say(f"   ok: connected as {user.get('name')}, owner {user.get('ownerId') or 'none'} "
              f"(stored in the {where})")
    return True


# ---- 3. The pipeline -------------------------------------------------------------


def pipeline_problem(config: Config) -> str | None:
    """Why the pipeline `start` sets up is not ready to run, or None."""
    from .locate import CLAIMS, RUN_PACKAGE, interpreter_problem, python_of

    if not (config.locate_enabled and config.locate_checkout and config.locate_workdir):
        return "not set up yet"
    checkout = Path(config.locate_checkout).expanduser()
    for script in (RUN_PACKAGE, CLAIMS):
        if not (checkout / script).is_file():
            return f"{checkout / script} is missing"
    if config.locate_python and not os.access(python_of(config), os.X_OK):
        return f"{config.locate_python} is missing"
    return interpreter_problem(str(checkout), python_of(config))


def _quiet_git_env() -> dict[str, str]:
    environment = dict(os.environ)
    environment["GIT_TERMINAL_PROMPT"] = "0"
    return environment


def _do(world: World, why: str, argv: list[str], *, quiet: bool = False, **kwargs) -> bool:
    """Run one set-up command. ``quiet`` keeps its output back unless it fails (git's
    progress meters, which a partial clone prints even when told --quiet)."""
    world.say(f"   - {why}")
    if quiet:
        kwargs.update(capture_output=True, text=True)
    try:
        done = world.run(argv, **kwargs)
    except OSError as exc:
        world.say(f"     could not run {argv[0]}: {exc.strerror or exc}")
        return False
    if done.returncode != 0:
        world.say(f"     failed (exit {done.returncode}): {' '.join(argv)}")
        for line in (getattr(done, "stderr", "") or "").strip().splitlines()[-5:]:
            world.say(f"     {line}")
        return False
    return True


def _git_out(world: World, checkout: Path, *argv: str) -> str | None:
    done = world.run(["git", "-C", str(checkout), *argv], capture_output=True, text=True,
                     env=_quiet_git_env())
    return done.stdout.strip() if done.returncode == 0 else None


def _unborn(world: World, checkout: Path) -> bool:
    """A clone with no commits: one stopped hard (kill -9, power loss) before it finished."""
    return _git_out(world, checkout, "rev-parse", "--verify", "--quiet", "HEAD") is None


def _update_checkout(world: World, checkout: Path) -> bool:
    """Bring an existing clone up to date, if that cannot lose anything; say so either way."""
    branch = _git_out(world, checkout, "rev-parse", "--abbrev-ref", "HEAD")
    dirty = _git_out(world, checkout, "status", "--porcelain")
    if branch != "main" or dirty:
        world.say(f"   - {checkout} has changes or is not on main, so it is left as it is")
        return True
    return _do(world, "updating the WikiLean code (git pull)",
               ["git", "-C", str(checkout), "pull", "--quiet", "--ff-only", "origin", "main"],
               quiet=True, env=_quiet_git_env())


def save_fields(**fields) -> bool:
    """Set these fields in config.json and leave every other one as the file has it.

    Not Config.save, which writes every field at its loaded value: that would copy a
    WIKILEAN_BASE_URL from the environment into the file, and drop a field this version
    does not know.
    """
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    if not isinstance(raw, dict):  # config_problem refused this file before we got here
        raise ValueError(f"{path} is not a JSON object")
    if all(raw.get(name) == value for name, value in fields.items()):
        return False
    raw.update(fields)
    write_private(path, json.dumps(raw, indent=2, sort_keys=True) + "\n")
    return True


def _xcode_tools(world: World) -> bool:
    """On a Mac, git is real only once Apple's command-line tools are installed;
    before that /usr/bin/git is a stub that offers to install them."""
    try:
        return world.run(["xcode-select", "-p"], capture_output=True, text=True).returncode == 0
    except OSError:
        return False


def set_up_pipeline(world: World, *, new: bool = False) -> Config | None:
    """Do the set-up; the saved config, or None when a step failed (already said).

    ``new`` is a set-up the person just agreed to, after a list that says extraction rounds
    come with it, so it records ``extract_consent`` (never over an answer already given);
    bringing an older set-up up to date leaves that to the extract unit's own question.
    """
    from .locate import interpreter_problem

    checkout, venv, workdir = pipeline_paths()
    python = venv_python(venv)
    uv = world.which("uv")
    if uv is None:
        world.say(f"   This needs uv, which installs Python for it. Install it with\n     {INSTALL_UV}\n"
                  "   then run `wikilean start` again.")
        return None
    if world.which("git") is None or (world.platform == "darwin" and not _xcode_tools(world)):
        world.say("   This needs git. " + ("Run `xcode-select --install`, " if world.platform == "darwin"
                                            else "Install it with your package manager, ")
                  + "then run `wikilean start` again.")
        return None
    ensure_dir(data_dir())
    if not _do(world, "getting a Python 3.12 for the pipeline (uv python install)",
               [uv, "python", "install", "--no-bin", PYTHON_REQUEST]):
        return None
    # The clone is made beside the checkout and renamed into place once it is whole, so one
    # stopped part-way (kill -9, power loss, a closed lid) is only ever this directory.
    partial = checkout.with_name(checkout.name + ".partial")
    if partial.exists():
        world.say(f"   - removing {partial}, a clone that was stopped before it finished")
        shutil.rmtree(partial)
    if (checkout / ".git").exists() and _unborn(world, checkout):
        world.say(f"   - {checkout} is a clone that never finished (it has no commits); removing it")
        shutil.rmtree(checkout)
    if (checkout / ".git").exists():
        if not _update_checkout(world, checkout):
            return None
    elif checkout.exists():
        world.say(f"   {checkout} is there and is not a git clone; move it away and run "
                  "`wikilean start` again.")
        return None
    elif _do(world, "downloading the WikiLean code (git clone)",
             ["git", "clone", "--quiet", "--filter=blob:none", "--branch", "main",
              os.environ.get(REPO_ENV) or REPO_URL, str(partial)], quiet=True, env=_quiet_git_env()):
        partial.rename(checkout)
    else:
        shutil.rmtree(partial, ignore_errors=True)
        world.say("     Check your network connection (it needs github.com), then run `wikilean start` again.")
        return None
    if not (python.exists() and interpreter_problem(str(checkout), str(python)) is None):
        if not _do(world, "making its virtual environment (uv venv)",
                   [uv, "venv", "--quiet", "--clear", "--python", PYTHON_REQUEST, str(venv)]):
            return None
    if not _do(world, "installing its packages (uv pip install -r requirements-ci.txt)",
               [uv, "pip", "install", "--quiet", "--python", str(python),
                "-r", str(checkout / "requirements-ci.txt")]):
        return None
    problem = interpreter_problem(str(checkout), str(python))
    if problem:
        world.say(f"   the new Python is not one the pipeline accepts: {problem}")
        return None
    workdir.mkdir(parents=True, exist_ok=True)
    fields = dict(locate_enabled=True, locate_checkout=str(checkout), locate_workdir=str(workdir),
                  locate_python=str(python))
    if new and not Config.load().extract_consent:
        fields["extract_consent"] = "yes"
    changed = save_fields(**fields)
    config = Config.load()
    world.say(f"   - wrote {', '.join(list(fields)[:-1])} and {list(fields)[-1]} to "
              f"{config_path()}" if changed else f"   - {config_path()} already says so")
    journal.write("start", step="pipeline", ok=True, checkout=str(checkout))
    return config


def step_pipeline(world: World, config: Config) -> tuple[bool, bool]:
    """(carry on, the pipeline is ready)."""
    world.say(f"3. The pipeline: setting up the code a round runs ({DISK_NOTE}).")
    if world.platform not in ("darwin", "linux"):
        world.say("   Not offered on this system; macOS and Linux only.")
        return True, False
    problem = config_problem()
    if problem:
        world.say(f"   {problem}. Fix or remove that file and run `wikilean start` again.")
        return False, False
    ours = config.locate_checkout == str(pipeline_paths()[0])
    if pipeline_problem(config) is None:
        if not ours:
            world.say(f"   ok: already set up, with your own checkout ({config.locate_checkout}); "
                      "left as it is")
            return True, True
        world.say(f"   already set up in {data_dir()}; bringing it up to date")
        return (True, True) if set_up_pipeline(world) else (False, False)
    if config.locate_checkout and not ours:
        world.say(f"   Your config names your own checkout ({config.locate_checkout}), and "
                  f"{pipeline_problem(config)}. Fix it by hand (docs/START-CONTRIBUTING.md section 3), "
                  "or clear locate_checkout in config.json and run `wikilean start` again.")
        return True, False
    checkout, venv, workdir = pipeline_paths()
    world.say(f"   It goes in {data_dir()}; outside it, only config.json changes, and uv keeps its "
              "Python and its download cache in its own directories:")
    world.say("     - a Python 3.12 just for the pipeline (uv python install)")
    world.say(f"     - a copy of the WikiLean code, from main ({checkout})")
    world.say(f"     - its Python packages, in a virtual environment of its own ({venv})")
    world.say(f"     - a work directory for packages ({workdir})")
    world.say("     - extraction rounds turned on: when an extraction package is open, `wikilean work` "
              "cuts it first")
    if not yes(world, "   Set it up now?", default=True):
        world.say("   Skipped. Run `wikilean start` again whenever you want it.")
        return True, False
    return (True, True) if set_up_pipeline(world, new=True) else (False, False)


# ---- 4. The check ------------------------------------------------------------------


def step_check(world: World, config: Config, *, pipeline: bool) -> bool:
    from .doctor import report, run_checks
    from .extract import run_extract
    from .locate import run_locate
    from .work import EX_OK, Options

    world.say("4. Checking everything: free, nothing is claimed or sent.")
    checks = run_checks(config, site_factory=world.site_factory)
    failed = report(checks, log=lambda line: world.say(f"   {line}" if line else ""))
    if failed:
        world.say("Not ready yet: fix what failed above, then run `wikilean start` again.")
        return False
    if pipeline:
        for unit, dry_run, command in (
                ("extract", lambda lines: run_extract(config, Options(unit="extract", dry_run=True),
                                                      log=lines.append),
                 "wikilean work --unit extract --dry-run"),
                ("locate", lambda lines: run_locate(config, Options(unit="locate", dry_run=True,
                                                                    enable_locate=True),
                                                    log=lines.append),
                 "wikilean work --unit locate --enable-locate --dry-run")):
            lines: list[str] = []
            outcome = dry_run(lines)
            if outcome.code != EX_OK:
                for line in lines:
                    world.say(f"   {line}")
                world.say(f"   the pipeline's dry run of the {unit} unit failed: {outcome.summary}")
                return False
            world.say(f"   ok: the pipeline's dry run of the {unit} unit ({outcome.summary}; "
                      f"`{command}` prints them)")
    return True


# ---- the whole thing ---------------------------------------------------------------


def pipeline_lock():
    """The lock file, held for the pipeline step; None when another `wikilean start` holds it.
    Two set-ups at once would each clear the venv the other is filling."""
    import fcntl

    handle = open(ensure_dir(data_dir()) / "start.lock", "a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def run_start(config: Config, *, paste: bool = False, world: World | None = None) -> int:
    world = world or World()
    if world.platform.startswith(("win", "cygwin", "msys")):
        world.say("wikilean runs on macOS and Linux. On Windows, use WSL "
                  "(https://learn.microsoft.com/windows/wsl/install) and run this there.")
        return 2
    world.say(f"Setting up wikilean to contribute to {config.base_url}. You can stop at any "
              "point (Ctrl-C) and run `wikilean start` again; finished steps are skipped.\n")
    if not step_claude(world):
        return 1
    if not step_account(world, config, paste=paste):
        return 1
    lock = pipeline_lock()
    if lock is None:
        world.say("3. The pipeline: another `wikilean start` is running. Let it finish, then run "
                  "`wikilean start` again.")
        return 1
    with lock:
        carry_on, pipeline = step_pipeline(world, config)
    if not carry_on:
        return 1
    base_url, config = config.base_url, Config.load()
    config.base_url = base_url  # a --base-url given on the command line still holds
    if not step_check(world, config, pipeline=pipeline):
        return 1
    world.say("")
    if not pipeline and config.locate_checkout and pipeline_problem(config):
        world.say("Ready for link work; the pipeline needs the fix above.")
    else:
        world.say("Ready.")
    world.say(f"  {ROUND_TEXT}")
    world.say("  It uses your Claude plan's usage; WikiLean bills nothing, and the round tells you "
              "what its calls would have cost at API prices. Stop it any time with Ctrl-C; the "
              "next round carries on.")
    if pipeline:
        world.say(f"  With the pipeline set up, {PACKAGE_COST}.")
    journal.write("start", ok=True, pipeline=pipeline)
    # Bare `work`: extraction first when a package is open, then link work. Locate, with its
    # 2 GB index, stays an opt-in of its own (--enable-locate).
    argv = ["work"]
    if not yes(world, "Start your first round now?", default=False):
        world.say(f"When you are ready: wikilean {' '.join(argv)}"
                  + (f"  ({PACKAGE_COST})" if pipeline else ""))
        return 0
    world.say(f"\n  running: wikilean {' '.join(argv)}\n")
    from .cli import main

    return main(["--base-url", config.base_url, *argv])
