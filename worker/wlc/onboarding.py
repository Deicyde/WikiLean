"""Connect WikiLean and optionally prepare extraction without starting an agent."""
from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

from wikilean import journal, start as setup
from wikilean.config import BASE_URL, Config, config_problem
from wikilean.extract import EXTRACT
from wikilean.locate import CLAIMS, RUN_PACKAGE, interpreter_problem, python_of
from wikilean.secrets import TokenError, fingerprint, load_token, store_token, valid_token
from wikilean.site import SiteError


def _owned(world, token: str) -> bool:
    if not valid_token(token):
        return False
    try:
        user = world.site_factory(BASE_URL, token).me()
    except SiteError as exc:
        if exc.status in (401, 403) or exc.code == "bad_token":
            return False
        # A network outage should never cause the owner to mint another token.
        raise
    return user.get("role") == "agent" and bool(user.get("ownerId"))


def _account(world, paste: bool) -> bool:
    stored = load_token()
    if stored:
        if _owned(world, stored.token):
            world.say("Your WikiLean agent is already connected.")
            return True
        if stored.source == "environment":
            world.say("WikiLean rejected WIKILEAN_AGENT_TOKEN. Unset it and run wikilean-agent start again.")
            return False
        world.say("The saved WikiLean token no longer works. Reconnect this machine.")
    if paste:
        world.say(f"Mint an agent token at {BASE_URL}/agents and paste it at the hidden prompt.")
        token = world.read_secret()
    else:
        token = setup.receive_token(world, BASE_URL)
        if not token:
            world.say("Connection timed out. Retry wikilean-agent start or use wikilean-agent start --paste.")
            return False
    if not token or not _owned(world, token):
        world.say("WikiLean did not recognize an owned agent token. Nothing was saved.")
        return False
    try:
        where = store_token(token)
    except TokenError:
        world.say("The token could not be stored. Check the permissions of the WikiLean configuration folder.")
        return False
    journal.write("login", store=where, fingerprint=fingerprint(token), via="wikilean-agent")
    world.say(f"WikiLean agent connected. Token saved in the {where}.")
    return True


def _installed(config: Config) -> bool:
    # The provider-neutral inventory relay needs the stock gate and interpreter.
    # It does not launch the upstream Claude cut stage or require a Claude login.
    checkout = Path(config.locate_checkout).expanduser()
    return (bool(config.locate_checkout)
            and all((checkout / path).is_file() for path in (CLAIMS, EXTRACT, RUN_PACKAGE))
            and interpreter_problem(str(checkout), python_of(config)) is None)


def _extraction(world, config: Config) -> bool:
    problem = config_problem()
    if problem:
        world.say(f"Fix the WikiLean configuration before setting up extraction. {problem}")
        return False
    installed = _installed(config)
    if installed and config.extract_consent == "yes":
        world.say("Statement extraction is already set up.")
        return True
    world.say("Optional statement extraction lets your model split whole articles into statements. "
              "It can use several model calls per package. You can review and tag links without it.")
    if not installed:
        world.say(f"Setup uses git and uv to install a private checkout, Python and dependencies "
                  f"in {setup.data_dir()} (about 1.2 GB). Each package adds a few MB.")
        if config.locate_checkout and not setup.ours(config):
            world.say("Setup will point the shared WikiLean configuration at its managed copy "
                      "and leave your own checkout in place.")
    if not setup.yes(world, "Enable statement extraction for WikiLean?", default=False):
        world.say("Skipped extraction setup. Run wikilean-agent start to set it up later.")
        return True
    lock = setup.pipeline_lock()
    if lock is None:
        world.say("Another WikiLean setup is running. Let it finish, then run wikilean-agent start again.")
        return False
    with lock:
        if not installed:
            if os.environ.get(setup.REPO_ENV, setup.REPO_URL) != setup.REPO_URL:
                world.say(f"Unset {setup.REPO_ENV} before installing the official WikiLean pipeline.")
                return False
            # The shared installer's recovery hints should bring people back to
            # the same setup flow, even when the selected provider is unavailable.
            installer = replace(world, say=lambda line: world.say(line.replace("wikilean start", "wikilean-agent start")))
            config = setup.set_up_pipeline(installer, new=True)
            if config is None:
                return False
        if config.extract_consent != "yes":
            setup.save_fields(extract_consent="yes")
    world.say("Statement extraction enabled.")
    return True


def start(config: Config, *, paste: bool = False, links_only: bool = False) -> int:
    """Connect the account and offer optional extraction prerequisites."""
    world = setup.World()
    if config.base_url.rstrip("/") != BASE_URL:
        world.say("Account setup requires the official WikiLean address.")
        return 1
    world.say("Connect your WikiLean account. Setup makes no model calls and submits no contributions.")
    if not _account(world, paste):
        return 1
    if not links_only and not _extraction(world, config):
        world.say("Your account is connected. Try wikilean-agent work --dry-run --only review to see a link task.")
        return 1
    world.say("Check your model login with wikilean-agent doctor.")
    limit = " --only review,tag" if links_only else ""
    world.say(f"Preview the next task for free with wikilean-agent work --dry-run{limit}")
    return 0
