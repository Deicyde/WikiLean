"""`wikilean` — the command line.

``main`` parses, ``_dispatch`` is a flat chain of branches, and every branch is
a few lines over a module that does the work. Bare ``wikilean`` is the
dashboard: on a terminal it offers the launcher and hands the terminal to the
command you pick; piped, it prints the same survey and exits, so a script can
read it.

Exit codes, because ``work --loop`` and any wrapper around it read them:

    0   the round did its one unit (or there was nothing to send)
    1   something failed
    2   the command was used wrongly
    75  no eligible work in the articles it looked at
    76  the site asked us to wait (rate limit, or the site-wide write brake), or
        `work --loop` stopped on a cap or limit (it says when to start it again)
    130 interrupted
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import VERSION, journal
from .config import UNITS, Config, config_problem
from .secrets import (ENV_TOKEN, TokenError, delete_token, fingerprint,
                      load_token, read_token_from, store_token, valid_token)
from .site import Site, SiteError
from .work import EX_FAILED, EX_OK, EX_USAGE, Options, run_loop, run_round


# Printed by every `work` that has the web tools (Jack, 2026-11-12: "Keep fetch
# open, warn"): fetch refuses localhost, names without a dot and plain HTTP, but
# not an HTTPS page an office network or VPN can reach.
WEB_NOTICE = ("web: your Claude may search the web and fetch pages. On an office network or a VPN, "
              "run with --no-web (worker/README.md, Safety).")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wikilean",
        description="Contribute to WikiLean from your own computer, with your own Claude.",
        epilog="Run `wikilean` with no command for the dashboard.",
    )
    parser.add_argument("--version", action="version", version=f"wikilean {VERSION}")
    parser.add_argument("--base-url", default="", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command")

    start = sub.add_parser("start", help="set everything up, step by step; safe to run again")
    start.add_argument("--paste", action="store_true",
                       help="paste a token minted at /agents instead of connecting through the browser")

    login = sub.add_parser("login", help="store your WikiLean agent token (minted at /agents)")
    login.add_argument("--stdin", action="store_true", help="read the token from standard input")
    login.add_argument("--store", choices=("auto", "keychain", "file"), default="auto",
                       help="where to keep it (default: the macOS Keychain, else a 0600 file)")
    sub.add_parser("logout", help="remove the stored token")

    doctor = sub.add_parser("doctor", help="check this computer; spends nothing")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--verbose", action="store_true",
                        help="with each check that is not ready, its precise reason")

    status = sub.add_parser("status", help="what is open, what your budget is, what you last did")
    status.add_argument("--json", action="store_true")

    work = sub.add_parser("work", help="do one round of work, or keep going (--loop) until Ctrl-C")
    work.add_argument("--loop", action="store_true",
                      help="round after round, the most useful open work each time, until Ctrl-C")
    work.add_argument("--only", choices=UNITS, dest="unit",
                      help="only this kind of work (extract, review, tag or locate)")
    # The flag's first name, kept so that whatever still uses it goes on working.
    work.add_argument("--unit", choices=UNITS, dest="unit", help=argparse.SUPPRESS)
    work.add_argument("--dry-run", action="store_true",
                      help="print exactly what would be sent, send nothing to WikiLean "
                           "(your Claude may still search and fetch, unless --no-web)")
    work.add_argument("--enable-locate", action="store_true",
                      help="allow the locate unit (also needs \"locate_enabled\" in the config)")
    work.add_argument("--no-web", action="store_true",
                      help="judge without web search or fetch: the model gets no tools at all")
    work.add_argument("--rounds", type=int, default=None, help=argparse.SUPPRESS)

    journal_command = sub.add_parser("journal", help="the local record of every round and request")
    journal_command.add_argument("-n", type=int, default=20)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = Config.load()
    if args.base_url:
        config.base_url = args.base_url.rstrip("/")
    try:
        return _dispatch(args, config, parser)
    except KeyboardInterrupt:
        print("\nstopped.", file=sys.stderr)
        return 130
    except SiteError as exc:
        print(f"wikilean: {exc}", file=sys.stderr)
        return EX_FAILED
    except TokenError as exc:
        print(f"wikilean: {exc}", file=sys.stderr)
        return EX_USAGE


def _dispatch(args, config: Config, parser: argparse.ArgumentParser) -> int:
    if args.command is None:
        return _dashboard(config)
    if args.command == "start":
        from .start import run_start

        return run_start(config, paste=args.paste)
    if args.command == "login":
        return _login(args)
    if args.command == "logout":
        return _logout()
    if args.command == "doctor":
        return _doctor(args, config)
    if args.command == "status":
        return _status(args, config)
    if args.command == "work":
        return _work(args, config)
    if args.command == "journal":
        for entry in journal.read(max(1, args.n)):
            print(json.dumps(entry, sort_keys=True))
        return EX_OK
    parser.print_help()
    return EX_USAGE


# ---- commands ----------------------------------------------------------------


def _login(args) -> int:
    stream = sys.stdin
    token = read_token_from(stream) if not args.stdin else stream.readline().strip()
    if not token:
        print("wikilean: no token given", file=sys.stderr)
        return EX_USAGE
    if not valid_token(token):
        # Never echo what was typed, even to say it is wrong.
        print("wikilean: that is not a WikiLean agent token. Mint one at "
              "https://wikilean.jackmccarthy.org/agents — it starts 'wla_'.", file=sys.stderr)
        return EX_USAGE
    where = store_token(token, prefer=args.store)
    journal.write("login", store=where, fingerprint=fingerprint(token))
    print(f"stored in the {where}. `wikilean doctor` will check it.")
    return EX_OK


def _logout() -> int:
    removed = delete_token()
    journal.write("logout", removed=removed)
    if not removed:
        print("no stored token to remove.")
        if os.environ.get(ENV_TOKEN):
            print(f"note: ${ENV_TOKEN} is set in this shell, and that is what would be used.")
        return EX_OK
    print("removed from the " + " and the ".join(removed) + ".")
    return EX_OK


def _doctor(args, config: Config) -> int:
    from .doctor import as_json, report, run_checks

    checks = run_checks(config)
    if args.json:
        print(as_json(checks))
        return 0 if all(check.ok or not check.fatal for check in checks) else 1
    return report(checks, verbose=args.verbose)


def _status(args, config: Config) -> int:
    from .dashboard import as_dict, render, survey

    found = survey(config)
    if args.json:
        print(json.dumps(as_dict(found), indent=2, sort_keys=True))
    else:
        render(found)
    return EX_OK if found.reachable else EX_FAILED


def _work(args, config: Config) -> int:
    terminal = sys.stdin.isatty() and sys.stdout.isatty()
    problem = config_problem()
    if problem:
        print(f"wikilean: {problem}", file=sys.stderr)
    if not args.dry_run:
        # What is missing (the account; the pipeline, when an extraction package is open) is
        # done here first, as `wikilean start` does it, so `work --loop` is a first command too.
        from .start import World, before_work

        world = World(say=lambda line: print(line, flush=True)) if terminal else \
            World(say=lambda line: print(line, file=sys.stderr, flush=True))
        stop, config = before_work(config, interactive=terminal, unit=args.unit, world=world)
        if stop is not None:
            return stop
        if args.base_url:
            config.base_url = args.base_url.rstrip("/")
    # Inside a round, a question (extract.consent's) is put only to a person at a terminal,
    # in a single round; before_work has asked the loop's.
    options = Options(unit=args.unit, dry_run=args.dry_run, enable_locate=args.enable_locate,
                      web=not args.no_web, prompt=input if terminal and not args.loop else None)
    if options.web and config.web:
        print(WEB_NOTICE, file=sys.stderr)
    stored = load_token()
    site = Site(config.base_url, stored.token if stored else None)
    if args.loop:
        return run_loop(site, config, options, rounds=args.rounds)
    outcome = run_round(site, config, options)
    if outcome.summary:
        print(f"[{outcome.unit or 'round'}] {outcome.summary}")
    return outcome.code


def _dashboard(config: Config) -> int:
    from .dashboard import MENU, menu, next_command, render, survey

    found = survey(config)
    render(found)
    argv, what = next_command(found)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("  (not a terminal — snapshot only; `wikilean status --json` in scripts)\n")
        print(f"  next: wikilean {' '.join(argv)}   ({what})")
        return EX_OK if found.reachable else EX_FAILED
    menu(found)
    print(f"  next: wikilean {' '.join(argv)}   ({what})")
    try:
        choice = input("  > ").strip().lower()
    except EOFError:
        return EX_OK
    for key, _label, argv in MENU:
        if choice == key:
            print(f"\n  running: wikilean {' '.join(argv)}\n")
            # Hand the terminal to the command, exactly as it would have been
            # typed: what runs is what the menu printed.
            return main(argv)
    return EX_OK


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
