#!/usr/bin/env python3
"""`wikilean start`: each step, the loopback hand-off, and a second run that changes nothing.

The browser, uv and git are stand-ins (start.World); the site is the loopback
FakeWikiLean, and `claude` is the fake that calls nothing. The listener is real:
the stand-in browser POSTs to it over 127.0.0.1, as the connect page does.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fakes
from wikilean import extract, locate, model, secrets, start
from wikilean.cli import main
from wikilean.config import Config, config_path

TOKEN = "wla_" + "S" * 43
OTHER = "wla_" + "T" * 43

# A checkout's interpreter rule (scripts/articles/build_store.py interpreter_problem),
# reduced to "this Python is fine": the venv the fake uv makes is this test's own Python.
FAKE_BUILD_STORE = "def interpreter_problem():\n    return None\n"


def post(url: str, fields: dict[str, str], *, host: str | None = None, path: str = "/callback"):
    """What the connect page's form does: a urlencoded POST to the loopback."""
    parts = urllib.parse.urlsplit(url)
    query = dict(urllib.parse.parse_qsl(parts.query))
    connection = http.client.HTTPConnection("127.0.0.1", int(query["port"]), timeout=10)
    body = urllib.parse.urlencode(fields)
    connection.request("POST", path, body=body, headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Host": host or f"127.0.0.1:{query['port']}"})
    answer = connection.getresponse()
    result = (answer.status, answer.getheader("Location"), answer.read().decode())
    connection.close()
    return result


class Browser:
    """Opens nothing: on `open`, it does what a list of steps says, from another thread."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.opened: list[str] = []
        self.answers: list[tuple] = []
        self.threads: list[threading.Thread] = []

    def __call__(self, url: str) -> bool:
        self.opened.append(url)
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]

        def act():
            for step in self.steps:
                self.answers.append(step(url, state))

        thread = threading.Thread(target=act, daemon=True)
        thread.start()
        self.threads.append(thread)
        return True

    def join(self):
        for thread in self.threads:
            thread.join(timeout=10)


def deliver(token=TOKEN):
    return lambda url, state: post(url, {"token": token, "state": state})


def forge(token=OTHER):
    return lambda url, state: post(url, {"token": token, "state": "x" * len(state)})


class Tools:
    """uv and git, faked: each call is recorded and leaves behind what the real one would."""

    def __init__(self, case: StartCase, *, fail: str | None = None):
        self.case, self.fail = case, fail
        self.unborn = False  # the clone has no commits (one killed before it finished)
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kwargs):
        argv = [str(part) for part in argv]
        name = "uv " + argv[1] if argv[0].endswith("uv") else argv[0]
        if argv[0] == "git" and argv[1] == "-C":
            name = "git " + argv[3]
        self.calls.append(argv)
        if self.fail and self.fail == name:
            return subprocess.CompletedProcess(argv, 1, "", "simulated")
        if name == "git":  # git clone
            target = Path(argv[-1])
            for script in (locate.RUN_PACKAGE, locate.CLAIMS, extract.EXTRACT):
                (target / script).parent.mkdir(parents=True, exist_ok=True)
                (target / script).write_text("# stand-in\n", encoding="utf-8")
            (target / "scripts" / "articles").mkdir(parents=True, exist_ok=True)
            (target / "scripts" / "articles" / "build_store.py").write_text(FAKE_BUILD_STORE)
            (target / "requirements-ci.txt").write_text("")
            (target / ".git").mkdir()
        elif name == "uv venv":
            venv = Path(argv[-1])
            (venv / "bin").mkdir(parents=True, exist_ok=True)
            (venv / "pyvenv.cfg").write_text("home = /nowhere\n")
            python = venv / "bin" / "python"
            python.unlink(missing_ok=True)
            python.symlink_to(sys.executable)
        elif name == "git rev-parse":
            if "--verify" in argv and self.unborn:
                return subprocess.CompletedProcess(argv, 1, "", "")
            return subprocess.CompletedProcess(argv, 0, "main\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def names(self) -> list[str]:
        out = []
        for argv in self.calls:
            if argv[0].endswith("uv"):
                out.append("uv " + argv[1])
            elif argv[1] == "-C":
                out.append("git " + argv[3])
            else:
                out.append("git " + argv[1])
        return out


class StartCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name).resolve()
        self.site_server = fakes.FakeWikiLean()
        self.addCleanup(self.site_server.close)
        overrides = fakes.private_home(self.directory)
        overrides[model.CLAUDE_CMD_ENV] = fakes.write_fake_claude(self.directory)
        overrides["XDG_DATA_HOME"] = str(self.directory / "home" / "data")
        self.env = mock.patch.dict(os.environ, overrides, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        os.environ.pop(secrets.ENV_TOKEN, None)
        os.environ.pop("WIKILEAN_BASE_URL", None)
        keychain = mock.patch.object(secrets, "_security", return_value=None)
        keychain.start()
        self.addCleanup(keychain.stop)
        # The fake venv's python is this interpreter behind a pyvenv.cfg that names no real
        # home, so it sees no site-packages; the SDK check itself is test_extract_unit's.
        sdk = mock.patch.object(extract, "SDK_CHECK", "import sys")
        sdk.start()
        self.addCleanup(sdk.stop)
        # The loop never runs here: a test that means it to patches it itself. Without this a
        # question that defaulted to yes would start a real `work --loop` and the test would
        # hang instead of failing.
        loop = mock.patch("wikilean.cli.run_loop", side_effect=AssertionError(
            "`wikilean work --loop` was started: a question this test left unanswered defaulted to yes"))
        loop.start()
        self.addCleanup(loop.stop)
        self.said: list[str] = []
        self.answers: list[str] = []
        self.tools = Tools(self)

    def claude_is_logged_in(self) -> None:
        credentials = Path(os.environ["HOME"]) / ".claude" / ".credentials.json"
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text("{}", encoding="utf-8")

    def ask(self, prompt: str) -> str:
        self.said.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def world(self, *, browser=None, timeout: float = 10.0, secret: str = "") -> start.World:
        return start.World(
            ask=self.ask, say=self.said.append, open_browser=browser or Browser(), run=self.tools,
            which=lambda name: f"/fake/bin/{name}", platform="linux", connect_timeout=timeout,
            read_secret=lambda: secret)

    def config(self) -> Config:
        config = Config.load()
        config.base_url = self.site_server.base_url
        return config

    def text(self) -> str:
        return "\n".join(self.said)


class ClaudeStepTest(StartCase):
    def test_no_claude_prints_the_install_command_and_stops(self):
        os.environ[model.CLAUDE_CMD_ENV] = str(self.directory / "no-such-claude")
        browser = Browser()
        code = start.run_start(self.config(), world=self.world(browser=browser))
        self.assertEqual(code, 1)
        self.assertIn(start.INSTALL_CLAUDE, self.text())
        self.assertEqual(browser.opened, [], "nothing after the first step ran")

    def test_claude_logged_out_says_how_to_log_in_and_stops(self):
        code = start.run_start(self.config(), world=self.world())
        self.assertEqual(code, 1)
        self.assertIn("not logged in. Run `claude`", self.text())


class AccountStepTest(StartCase):
    def setUp(self):
        super().setUp()
        self.claude_is_logged_in()

    def test_the_browser_hands_the_token_over_and_it_is_stored_like_login(self):
        browser = Browser(deliver())
        self.assertTrue(start.step_account(self.world(browser=browser), self.config(), paste=False))
        browser.join()
        self.assertEqual(secrets.load_token().token, TOKEN)
        self.assertEqual(fakes.mode_of(secrets.token_file()), 0o600)
        url = urllib.parse.urlsplit(browser.opened[0])
        query = dict(urllib.parse.parse_qsl(url.query))
        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", f"{self.site_server.base_url}/agents/connect")
        self.assertEqual(sorted(query), ["port", "state"])
        self.assertRegex(query["state"], r"^[A-Za-z0-9_-]{43}$")
        self.assertTrue(1024 <= int(query["port"]) <= 65535)
        # The browser goes on to the site's own page, and the token is in no URL.
        status, location, _ = browser.answers[0]
        self.assertEqual((status, location), (303, f"{self.site_server.base_url}/agents/connect/done"))
        self.assertNotIn(TOKEN, self.text())
        self.assertIn(browser.opened[0], self.text(), "the URL is printed too, for a machine with no browser")
        self.assertIn("connected as Fixture (agent), owner person-1", self.text())

    def test_a_wrong_state_is_refused_and_the_real_one_still_gets_through(self):
        browser = Browser(forge(), deliver())
        self.assertTrue(start.step_account(self.world(browser=browser), self.config(), paste=False))
        browser.join()
        self.assertEqual(browser.answers[0][0], 403)
        self.assertEqual(secrets.load_token().token, TOKEN, "the forged token was never stored")

    def test_a_missing_state_a_bad_token_another_path_and_another_host_are_refused(self):
        def bare(url, state):
            return post(url, {"token": OTHER})

        def junk(url, state):
            return post(url, {"token": "not-a-token", "state": state})

        def elsewhere(url, state):
            return post(url, {"token": OTHER, "state": state}, path="/other")

        def rebound(url, state):
            return post(url, {"token": OTHER, "state": state}, host="evil.example:80")

        browser = Browser(bare, junk, elsewhere, rebound, deliver())
        self.assertTrue(start.step_account(self.world(browser=browser), self.config(), paste=False))
        browser.join()
        self.assertEqual([answer[0] for answer in browser.answers], [403, 400, 404, 400, 303])
        self.assertEqual(secrets.load_token().token, TOKEN)

    def closes(self):
        """Watch the listener's server_close: the port refusing afterwards proves nothing on
        its own, since CPython closes a socket nothing refers to any more."""
        return mock.patch.object(start._Listener, "server_close", autospec=True,
                                 side_effect=start.HTTPServer.server_close)

    def test_no_answer_times_out_stores_nothing_and_closes_the_listener(self):
        browser = Browser()
        with self.closes() as server_close:
            self.assertFalse(start.step_account(self.world(browser=browser, timeout=1.0), self.config(),
                                                paste=False))
        server_close.assert_called_once()
        self.assertIsNone(secrets.load_token())
        self.assertIn("nothing was stored", self.text())
        self.assertIn("wikilean start --paste", self.text())
        port = int(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(browser.opened[0]).query))["port"])
        with self.assertRaises(OSError):
            http.client.HTTPConnection("127.0.0.1", port, timeout=2).request("GET", "/")

    def test_ctrl_c_while_waiting_closes_the_listener_and_stores_nothing(self):
        opened: list[str] = []

        def interrupt(url):
            opened.append(url)
            raise KeyboardInterrupt

        with self.closes() as server_close, self.assertRaises(KeyboardInterrupt):
            start.step_account(self.world(browser=interrupt), self.config(), paste=False)
        server_close.assert_called_once()
        self.assertIsNone(secrets.load_token())
        port = int(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(opened[0]).query))["port"])
        with self.assertRaises(OSError):
            http.client.HTTPConnection("127.0.0.1", port, timeout=2).request("GET", "/")

    def test_ctrl_c_through_the_cli_is_exit_130(self):
        world = self.world(browser=lambda url: (_ for _ in ()).throw(KeyboardInterrupt))
        err = io.StringIO()
        with mock.patch.object(start, "World", return_value=world), mock.patch.object(sys, "stderr", err):
            code = main(["--base-url", self.site_server.base_url, "start"])
        self.assertEqual(code, 130)
        self.assertIsNone(secrets.load_token())

    def test_paste_uses_the_hidden_prompt_and_opens_no_browser(self):
        browser = Browser()
        world = self.world(browser=browser, secret=TOKEN)
        self.assertTrue(start.step_account(world, self.config(), paste=True))
        self.assertEqual(browser.opened, [])
        self.assertEqual(secrets.load_token().token, TOKEN)
        self.assertIn("/agents and paste it here", self.text())

    def test_paste_refuses_what_is_not_a_token(self):
        self.assertFalse(start.step_account(self.world(secret="hello"), self.config(), paste=True))
        self.assertIsNone(secrets.load_token())

    def test_a_working_token_is_kept_and_no_browser_opens(self):
        secrets.store_token(TOKEN, prefer="file")
        browser = Browser()
        self.assertTrue(start.step_account(self.world(browser=browser), self.config(), paste=False))
        self.assertEqual(browser.opened, [])
        self.assertIn("already connected as Fixture (agent)", self.text())

    def test_a_token_the_site_no_longer_takes_is_replaced(self):
        secrets.store_token(OTHER, prefer="file")
        self.site_server.role = "user"
        browser = Browser(deliver())

        def flip(url):
            self.site_server.role = "agent"
            return browser(url)

        self.assertTrue(start.step_account(self.world(browser=flip), self.config(), paste=False))
        browser.join()
        self.assertEqual(secrets.load_token().token, TOKEN)
        self.assertIn("no longer works", self.text())


class PipelineStepTest(StartCase):
    def test_it_says_what_it_will_do_and_does_nothing_on_no(self):
        self.answers = ["n"]
        carry_on, ready = start.step_pipeline(self.world(), self.config())
        self.assertEqual((carry_on, ready), (True, False))
        self.assertEqual(self.tools.calls, [])
        self.assertIn("uv python install", self.text())
        self.assertIn(start.DISK_NOTE, self.text())
        self.assertFalse(config_path().exists())

    def test_yes_installs_python_clones_main_makes_the_venv_and_writes_the_config(self):
        self.answers = ["y"]
        carry_on, ready = start.step_pipeline(self.world(), self.config())
        self.assertEqual((carry_on, ready), (True, True), self.text())
        self.assertEqual(self.tools.names(), ["uv python", "git clone", "uv venv", "uv pip"])
        install, clone, venv, pip = self.tools.calls
        self.assertIn(start.PYTHON_REQUEST, install)
        self.assertIn("--no-bin", install, "no python3.12 link in ~/.local/bin")
        self.assertIn("--filter=blob:none", clone)
        self.assertEqual(clone[clone.index("--branch") + 1], "main")
        self.assertIn(start.REPO_URL, clone)
        self.assertIn(start.PYTHON_REQUEST, venv)
        checkout, venv_dir, workdir = start.pipeline_paths()
        self.assertEqual(pip[-1], str(checkout / "requirements-ci.txt"))
        saved = json.loads(config_path().read_text())
        self.assertEqual(saved, {"locate_enabled": True, "locate_checkout": str(checkout),
                                 "locate_workdir": str(workdir),
                                 "locate_python": str(venv_dir / "bin" / "python"),
                                 "extract_consent": "yes"})
        self.assertIn("extraction rounds turned on", self.text(),
                      "the list the person says yes to names extraction")
        self.assertTrue(workdir.is_dir())
        self.assertIsNone(start.pipeline_problem(Config.load()))

    def test_it_keeps_every_other_field_and_never_copies_the_base_url_from_the_environment(self):
        config_path().parent.mkdir(parents=True, exist_ok=True)
        config_path().write_text(json.dumps({"web": False, "a_later_field": [1]}))
        os.environ["WIKILEAN_BASE_URL"] = "http://127.0.0.1:9"
        self.answers = ["y"]
        start.step_pipeline(self.world(), self.config())
        saved = json.loads(config_path().read_text())
        self.assertEqual(saved["web"], False)
        self.assertEqual(saved["a_later_field"], [1])
        self.assertNotIn("base_url", saved)

    def test_a_failed_step_stops_and_writes_no_config(self):
        self.tools.fail = "uv pip"
        self.answers = ["y"]
        carry_on, ready = start.step_pipeline(self.world(), self.config())
        self.assertEqual((carry_on, ready), (False, False))
        self.assertFalse(config_path().exists())
        self.assertIn("failed (exit 1)", self.text())

    def test_a_clone_with_no_commits_is_removed_and_cloned_again(self):
        checkout = start.pipeline_paths()[0]
        (checkout / ".git").mkdir(parents=True)
        (checkout / "half-written").write_text("")
        self.tools.unborn = True
        self.answers = ["y"]
        carry_on, ready = start.step_pipeline(self.world(), self.config())
        self.assertEqual((carry_on, ready), (True, True), self.text())
        self.assertIn("never finished", self.text())
        self.assertIn("git clone", self.tools.names())
        self.assertFalse((checkout / "half-written").exists())

    def test_the_clone_is_made_beside_the_checkout_and_a_stopped_one_is_cleared(self):
        checkout = start.pipeline_paths()[0]
        partial = checkout.with_name("WikiLean.partial")
        (partial / ".git").mkdir(parents=True)  # what a clone killed part-way leaves
        self.answers = ["y"]
        carry_on, ready = start.step_pipeline(self.world(), self.config())
        self.assertEqual((carry_on, ready), (True, True), self.text())
        self.assertIn("stopped before it finished", self.text())
        clone = next(argv for argv in self.tools.calls if argv[:2] == ["git", "clone"])
        self.assertEqual(clone[-1], str(partial), "cloned beside the checkout")
        self.assertFalse(partial.exists())
        self.assertTrue((checkout / "requirements-ci.txt").is_file(), "renamed into place once whole")

    def test_a_failed_clone_says_what_to_do_next(self):
        self.tools.fail = "git"
        self.answers = ["y"]
        self.assertEqual(start.step_pipeline(self.world(), self.config()), (False, False))
        self.assertIn("Check your network connection", self.text())
        self.assertFalse(start.pipeline_paths()[0].exists())

    def test_a_mac_without_the_command_line_tools_is_told_to_install_them(self):
        real = self.tools.__call__

        def no_tools(argv, **kwargs):
            if argv[0] == "xcode-select":
                return subprocess.CompletedProcess(argv, 2, "", "")
            return real(argv, **kwargs)

        world = self.world()
        world.platform, world.run = "darwin", no_tools
        self.answers = ["y"]
        self.assertEqual(start.step_pipeline(world, self.config()), (False, False))
        self.assertIn("xcode-select --install", self.text())
        self.assertEqual(self.tools.calls, [])

    def test_without_uv_it_says_how_to_get_it(self):
        self.answers = ["y"]
        world = self.world()
        world.which = lambda name: None if name == "uv" else "/fake/bin/" + name
        self.assertEqual(start.step_pipeline(world, self.config()), (False, False))
        self.assertIn(start.INSTALL_UV, self.text())

    def test_a_config_it_cannot_read_is_left_alone(self):
        config_path().parent.mkdir(parents=True, exist_ok=True)
        config_path().write_text("{not json")
        self.assertEqual(start.step_pipeline(self.world(), self.config()), (False, False))
        self.assertEqual(config_path().read_text(), "{not json")

    def test_a_contributors_own_checkout_is_not_replaced(self):
        own = self.directory / "mine"
        Tools(self)(["git", "clone", "x", str(own)])
        config_path().parent.mkdir(parents=True, exist_ok=True)
        config_path().write_text(json.dumps({"locate_enabled": True, "locate_checkout": str(own),
                                             "locate_workdir": str(self.directory / "wd")}))
        carry_on, ready = start.step_pipeline(self.world(), self.config())
        self.assertEqual((carry_on, ready), (True, True))
        self.assertEqual(self.tools.calls, [])
        self.assertIn("your own checkout", self.text())

    def test_other_systems_are_not_offered_it(self):
        world = self.world()
        world.platform = "freebsd14"
        self.assertEqual(start.step_pipeline(world, self.config()), (True, False))
        self.assertEqual(self.tools.calls, [])


class WholeRunTest(StartCase):
    def setUp(self):
        super().setUp()
        self.claude_is_logged_in()

    def test_first_run_ends_at_ready_and_the_offer_and_no_means_no(self):
        self.answers = ["", "n"]   # set it up: the default (yes); first round: no
        with mock.patch("wikilean.cli.main") as cli_main:
            code = start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        self.assertEqual(code, 0, self.text())
        cli_main.assert_not_called()
        text = self.text()
        for words in ("1. ok: Claude Code", "2. Your WikiLean account", "3. The pipeline", "4. ok: everything",
                      "free dry runs of the extract and locate units", "Ready.", start.ROUND_TEXT,
                      "Start contributing now? This runs `wikilean work --loop`: one round after "
                      "another, until you press Ctrl-C. [y/N]"):
            self.assertIn(words, text)
        self.assertEqual(self.said[-1], "Whenever you want to contribute: wikilean work --loop")
        self.assertLess(text.index("Ready."), text.index("Start contributing now?"))
        self.assertLess(text.index(start.PACKAGE_COST), text.index("Start contributing now?"),
                        "the cost is said before the question")
        self.assertEqual(self.site_server.writes, [], "nothing was sent to WikiLean")
        self.assertNotIn(TOKEN, text)

    def test_yes_runs_the_loop_naming_no_unit(self):
        self.answers = ["", "y"]
        with mock.patch("wikilean.cli.main", return_value=0) as cli_main:
            code = start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        self.assertEqual(code, 0)
        argv = cli_main.call_args.args[0]
        self.assertEqual(argv, ["--base-url", self.site_server.base_url, "work", "--loop"],
                         "the loop goes to the site start was given, as bare `work --loop`: "
                         "extraction first when a package is open, and no 2 GB locate download")
        self.assertNotIn("Whenever you want to contribute", self.text(), "the loop is running")

    def test_an_answer_already_given_is_never_changed(self):
        config_path().parent.mkdir(parents=True, exist_ok=True)
        config_path().write_text(json.dumps({"extract_consent": "no"}))
        self.answers = ["", "n"]
        self.assertEqual(start.run_start(self.config(), world=self.world(browser=Browser(deliver()))), 0,
                         self.text())
        self.assertEqual(json.loads(config_path().read_text())["extract_consent"], "no")

    def test_bringing_an_older_set_up_up_to_date_records_no_answer(self):
        self.answers = ["", "n"]
        start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        raw = json.loads(config_path().read_text())
        del raw["extract_consent"]   # as a set-up from before the extract unit wrote it
        config_path().write_text(json.dumps(raw))
        self.answers = ["n"]
        self.assertEqual(start.run_start(self.config(), world=self.world()), 0, self.text())
        self.assertNotIn("extract_consent", json.loads(config_path().read_text()),
                         "the extract unit asks that person itself")

    def test_without_the_pipeline_the_offer_is_plain_work(self):
        self.answers = ["n", "y"]
        with mock.patch("wikilean.cli.main", return_value=0) as cli_main:
            start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        cli_main.assert_called_once_with(["--base-url", self.site_server.base_url, "work", "--loop"])

    def test_a_second_run_skips_what_is_done_and_changes_nothing(self):
        self.answers = ["", "n"]
        start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        before = config_path().read_text()
        self.said.clear()
        self.tools.calls.clear()
        browser = Browser()
        self.answers = ["n"]
        code = start.run_start(self.config(), world=self.world(browser=browser))
        self.assertEqual(code, 0, self.text())
        self.assertEqual(browser.opened, [], "no second connection")
        self.assertIn("already connected", self.text())
        self.assertIn("already set up", self.text())
        self.assertNotIn("git clone", self.tools.names(), "no second clone")
        self.assertIn("git pull", self.tools.names(), "the clone is brought up to date instead")
        self.assertEqual(config_path().read_text(), before)
        self.assertIn("3. ok: the pipeline", self.text())
        self.assertNotIn("Set it up now?", self.text())
        # One line a step: nothing that is already fine is explained.
        self.assertEqual([line[:5] for line in self.said if line[:1].isdigit()],
                         ["1. ok", "2. ok", "3. ok", "4. ok"])
        self.assertNotIn("   - ", self.text(), "the update says nothing when it goes well")

    def test_a_clone_with_changes_is_not_pulled(self):
        self.answers = ["", "n"]
        start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        self.tools.calls.clear()
        real = self.tools.__call__

        def dirty(argv, **kwargs):
            if argv[:1] == ["git"] and "status" in argv:
                self.tools.calls.append([str(a) for a in argv])
                return subprocess.CompletedProcess(argv, 0, " M file\n", "")
            return real(argv, **kwargs)

        world = self.world()
        world.run = dirty
        self.answers = ["n"]
        self.assertEqual(start.run_start(self.config(), world=world), 0, self.text())
        self.assertNotIn("git pull", self.tools.names())
        self.assertIn("left as it is", self.text())

    def test_a_broken_own_checkout_is_not_called_ready(self):
        own = self.directory / "mine"
        own.mkdir()
        config_path().parent.mkdir(parents=True, exist_ok=True)
        config_path().write_text(json.dumps({"locate_enabled": True, "locate_checkout": str(own),
                                             "locate_workdir": str(self.directory / "wd")}))
        self.answers = ["n"]
        self.assertEqual(start.run_start(self.config(), world=self.world(browser=Browser(deliver()))), 0,
                         self.text())
        self.assertIn("Ready for link work; the pipeline needs the fix above.", self.text())
        self.assertNotIn("\nReady.\n", self.text())

    def test_a_second_start_at_once_is_told_to_wait(self):
        import fcntl

        self.answers = ["y"]
        start.data_dir().mkdir(parents=True, exist_ok=True)
        with open(start.data_dir() / "start.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code = start.run_start(self.config(), world=self.world(browser=Browser(deliver())))
        self.assertEqual(code, 1)
        self.assertIn("another `wikilean start` is running", self.text())
        self.assertEqual(self.tools.calls, [], "nothing was set up under the other run")
        # Once the other run has finished, the lock is free again.
        self.said.clear()
        self.answers = ["y", "n"]
        self.assertEqual(start.run_start(self.config(), world=self.world(browser=Browser(deliver()))), 0,
                         self.text())

    def test_windows_is_pointed_at_wsl(self):
        world = self.world()
        world.platform = "win32"
        self.assertEqual(start.run_start(self.config(), world=world), 2)
        self.assertIn("WSL", self.text())

    def test_start_is_a_cli_command_with_paste(self):
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out), self.assertRaises(SystemExit):
            main(["start", "--help"])
        self.assertIn("--paste", out.getvalue())


class LocatePythonTest(StartCase):
    """`locate_python`: the locate unit runs the venv's interpreter, with no activation."""

    def test_the_steps_run_the_configured_interpreter(self):
        config = Config(locate_enabled=True, locate_checkout="/c", locate_workdir="/w",
                        locate_python="/v/bin/python")
        self.assertTrue(all(step.argv[0] == "/v/bin/python" for step in locate.steps(config)))
        self.assertEqual(locate.steps(Config(locate_checkout="/c", locate_workdir="/w"))[0].argv[0], "python3")

    def test_its_venv_comes_first_on_path_as_activation_would(self):
        venv = self.directory / "venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("")
        environment = locate.child_environment(TOKEN, python=str(venv / "bin" / "python"))
        self.assertEqual(environment["PATH"].split(os.pathsep)[0], str(venv / "bin"))
        self.assertEqual(environment["VIRTUAL_ENV"], str(venv))
        # an interpreter that is not a venv's changes nothing
        self.assertEqual(locate.child_environment(None, python="/usr/bin/python3").get("PATH"),
                         os.environ.get("PATH"))

    def test_a_missing_interpreter_is_a_named_gap(self):
        config = Config(locate_enabled=True, locate_python=str(self.directory / "gone"))
        self.assertIn("the pipeline's Python", [gap.what for gap in locate.preconditions(config)])
        problem = locate.interpreter_problem(str(self.directory), str(self.directory / "gone"))
        self.assertIn("could not be run", problem)


if __name__ == "__main__":
    unittest.main()
