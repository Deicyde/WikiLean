"""Entry point for the provider-neutral WikiLean contribution loop."""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import signal
import sqlite3
import sys
import time
from pathlib import Path

import wikilean
from wikilean.config import BASE_URL, Config
from wikilean.secrets import load_token, valid_token
from wikilean.site import Limited, Site, SiteError

from . import extraction, links, providers
from .evidence import SourceUnavailable
from .common import ModelError
from .providers import BudgetReached, Driver
from .state import State, directory, exclusive

UNITS = ("extract", "review", "tag")
AGENTS = ("auto", "codex", "claude", "ollama", "command")


def _positive(raw):
    n = int(raw)
    if n < 1:
        raise argparse.ArgumentTypeError("Use a positive integer.")
    return n


def _tasks(raw):
    tasks = raw.split(",")
    if not all(t in UNITS for t in tasks):
        raise argparse.ArgumentTypeError("Use extract, review, tag or a comma-separated selection.")
    return tasks


def parser():
    p = argparse.ArgumentParser(prog="wikilean-agent", description="Review, tag or extract WikiLean statements with your choice of agent.")
    p.add_argument("--version", action="version", version=f"%(prog)s {wikilean.VERSION}")
    sub = p.add_subparsers(dest="action")
    start = sub.add_parser("start", help="connect WikiLean and optionally enable statement extraction")
    start.add_argument("--paste", action="store_true", help="enter a token at a hidden prompt instead of opening a browser")
    start.add_argument("--links-only", action="store_true", help="skip extraction setup and keep existing preferences")
    doctor = sub.add_parser("doctor", help="check subscription and WikiLean login without calling a model")
    status = sub.add_parser("status", help="show recent local outcomes and active work")
    status.add_argument("--last", type=_positive, default=8)
    work = sub.add_parser("work", help="run one live round or pass --loop for continuous contributions",
                          description="By default, submit validated contributions under your WikiLean agent identity.")
    for cmd in (doctor, work, status):
        cmd.add_argument("--json", action="store_true", help="print JSON Lines")
    for cmd in (doctor, work):
        cmd.add_argument("--agent", choices=AGENTS, default=os.getenv("WIKILEAN_AGENT", "auto"),
                         help="subscription detected at startup, or select a specific adapter")
        cmd.add_argument("--command", default=None,
                         help="trusted JSON adapter executable, used only with --agent command")
        cmd.add_argument("--model", default=os.getenv("WIKILEAN_MODEL", ""), help="override the selected agent's model")
    work.add_argument("--only", type=_tasks, help="comma list of extract,review,tag")
    work.add_argument("--skip", type=_tasks, default=(), help="remove units from the selection")
    work.add_argument("--pageid", type=_positive, help="limit review and tagging to one article")
    work.add_argument("--loop", action="store_true", help="keep going until Ctrl-C, quota, or a local cap")
    work.add_argument("--interval", type=_positive, help="seconds between rounds (minimum 5, default from WikiLean)")
    work.add_argument("--timeout", type=_positive, help="seconds per model call")
    work.add_argument("--max-rounds", type=_positive, help="maximum iterations including idle rounds")
    work.add_argument("--max-calls", type=_positive, help="maximum model requests in this invocation")
    work.add_argument("--max-submissions", type=_positive, help="stop after this many new submissions")
    work.add_argument("--minutes", type=_positive, help="stop starting new rounds and calls after this many minutes")
    safe = work.add_mutually_exclusive_group()
    safe.add_argument("--dry-run", action="store_true", help="survey once, no inference, claim or submission")
    safe.add_argument("--preview", action="store_true", help="judge a review/tag once, no claim or submission")
    return p


def _clean(value):
    if isinstance(value, str):
        return re.sub(r"wla_[\w-]{43}", "[redacted]", "".join(c if c.isprintable() else " " for c in value))
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(i) for i in value]
    return value


def emit(opts, **row):
    row = _clean(row)
    if getattr(opts, "json", False):
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return
    head = " ".join(str(row[k]) for k in ("time", "unit", "outcome") if row.get(k))
    prefix = f"[{head}] " if head else ""
    if row.get("title") and row.get("outcome") != "dry-run":
        prefix += f"{row['title']} · {row.get('item', '')} — "
    line = row.get("summary") or row.get("declaration", "")
    if row.get("submission"):
        line += f"  receipt {row['submission']}"
    print(prefix + line, flush=True)
    if row.get("body"):
        print(json.dumps(row["body"], ensure_ascii=False, indent=2), flush=True)


def selected(opts, parser_):
    units = [u for u in UNITS if u in (opts.only or UNITS) and u not in opts.skip]
    if opts.pageid or opts.preview:
        if opts.only and "extract" in units:
            parser_.error("Extraction requires a claim. Use --dry-run --only extract without --pageid to survey.")
        units = [u for u in units if u != "extract"]
    if not units:
        parser_.error("The work filters select no tasks.")
    if opts.agent == "command" and not opts.command and not opts.dry_run:
        parser_.error("--agent command requires --command or WIKILEAN_MODEL_COMMAND")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@+\[\]-]{0,99}", opts.model or "default") or "wla_" in opts.model:
        parser_.error("Use a model identifier without secrets or whitespace.")
    if opts.loop and (opts.dry_run or opts.preview):
        parser_.error("--dry-run and --preview perform one round. Remove --loop.")
    if opts.interval is not None and opts.interval < 5:
        parser_.error("The minimum interval is 5 seconds.")
    return units


def connect(*, required=True):
    stored = load_token()
    if not stored:
        if required:
            raise RuntimeError("No WikiLean token. Run wikilean-agent start to connect your account.")
        return Site(BASE_URL), False
    if not valid_token(stored.token):
        raise RuntimeError("Invalid WikiLean token. Check WIKILEAN_AGENT_TOKEN or run wikilean-agent start.")
    site = Site(BASE_URL, stored.token)
    who = site.me()
    if who.get("role") != "agent" or not who.get("ownerId"):
        raise RuntimeError("WikiLean requires an owned agent token. Run wikilean-agent start.")
    return site, True


def extraction_ready(config):
    return bool(config.extract_consent == "yes" and config.locate_checkout
                and (Path(config.locate_checkout).expanduser() / extraction.RUNNER).is_file())


def doctor(opts, config):
    ready = True
    emit(opts, unit="client", summary=f"WikiLean {wikilean.VERSION} · {BASE_URL}")
    try:
        agent, why = providers.choose(opts.agent, opts.command, opts.model)
        emit(opts, unit=agent, outcome="ready", summary=why)
    except ModelError as exc:
        emit(opts, unit=opts.agent, outcome="unavailable", summary=str(exc))
        ready = False
    site, _ = connect()
    emit(opts, unit="account", outcome="ready", summary="WikiLean recognized the stored agent token.")
    current = site.current()
    emit(opts, unit="articles", outcome="ready", summary=f"{current['index']['entries']} indexed articles.")
    if extraction_ready(config):
        problem = extraction.interpreter_problem(config.locate_checkout, extraction.python_of(config))
        if problem:
            emit(opts, unit="extract", outcome="unavailable", summary="Check the WikiLean pipeline interpreter.")
        else:
            try:
                packages = site.packages()
                count = sum(1 for p in packages["packages"] if p.get("mode") == "extract" and p.get("available"))
                emit(opts, unit="extract", outcome="ready", summary=f"{count} currently available packages. No claim made.")
            except SiteError as exc:
                emit(opts, unit="extract", outcome="unavailable", summary=f"Package survey unavailable (HTTP {exc.status}).")
    else:
        emit(opts, unit="extract", outcome="off", summary="Needs WikiLean's extraction checkout and local consent.")
    return 0 if ready else 1


def survey(opts, site, config, state, ask, units):
    if "extract" in units:
        report = extraction.run(site=site, config=config, state_dir=state.root, ask=ask, dry_run=opts.dry_run)
        if report is not None:
            return {"unit": "extract", **report}
    if any(unit in units for unit in ("review", "tag")):
        job = links.find(site, state, units, config, opts.pageid)
        if job:
            if not opts.dry_run:
                emit(opts, unit=job.candidate.unit, outcome="selected", summary=job.candidate.label())
            return links.execute(site, state, job, ask, dry_run=opts.dry_run, preview=opts.preview)
    return {"outcome": "idle", "summary": "No eligible work in this survey.", "published": False}


def drive(opts, site, config, state, ask, units, *, sleep=time.sleep):
    rounds = submitted = idle = errors = 0
    receipts = set()
    interval = max(5, opts.interval or config.interval)
    code = 0
    try:
        while True:
            if ask.exhausted():
                break
            wait = state.get("pause", 0) - time.time()
            if wait > 0:
                if not opts.loop:
                    emit(opts, outcome="paused", summary=f"WikiLean requested a wait of {math.ceil(wait)}s.")
                    return 75
                if ask.deadline is not None and time.monotonic() + wait >= ask.deadline:
                    break
                emit(opts, outcome="paused", summary=f"Waiting {math.ceil(wait)}s for WikiLean.")
                sleep(wait)
            if ask.exhausted():
                break
            rounds += 1
            delay = interval
            try:
                report = survey(opts, site, config, state, ask, units)
                code = errors = 0
                receipt = report.get("submission")
                if report.get("published") and (not receipt or receipt not in receipts):
                    submitted += 1
                    if receipt:
                        receipts.add(receipt)
                if report["outcome"] in ("idle", "pending"):
                    delay = min(max(60, interval) * (2 ** min(idle, 4)), max(900, interval))
                    idle += 1
                else:
                    idle = 0
            except BudgetReached as exc:
                code = 0
                state.record(outcome="budget", summary=str(exc), agent=ask.agent, calls=ask.calls)
                emit(opts, outcome="budget", summary=str(exc))
                break
            except Limited as exc:
                delay = max(interval, exc.retry_after)
                state.put("pause", time.time() + delay)
                code = 75
                report = {"outcome": "paused", "summary": f"WikiLean HTTP {exc.status}. Wait {math.ceil(delay)}s."}
            except ModelError as exc:
                if exc.limit or not exc.retryable:
                    state.record(outcome="limit" if exc.limit else "model-error", agent=ask.agent,
                                 summary="Model stopped. No automatic provider change.")
                    raise
                errors += 1
                delay = max(interval, min(900, 30 * 2 ** min(errors, 5)))
                code = 1
                report = {"outcome": "retry", "summary": str(exc)}
            except SiteError as exc:
                if 400 <= exc.status < 500:
                    raise
                errors += 1
                delay = max(interval, min(900, 30 * 2 ** min(errors, 5)))
                code = 1
                reason = ("Pinned source unavailable. The candidate stays eligible." if isinstance(exc, SourceUnavailable)
                          else f"WikiLean unavailable (HTTP {exc.status or 'unknown'}). Check the journal for any pending write.")
                report = {"outcome": "network", "summary": reason}
            report.update(agent=ask.agent, round=rounds, calls=ask.calls)
            state.record(**{k: v for k, v in report.items() if k not in ("body", "title")})
            emit(opts, **report)
            if (not opts.loop or (opts.max_rounds and rounds >= opts.max_rounds)
                    or (opts.max_submissions and submitted >= opts.max_submissions) or ask.exhausted()):
                break
            if errors >= 3:
                emit(opts, outcome="stopped", summary="Three consecutive failures. Check doctor and status.")
                break
            if ask.deadline is not None and time.monotonic() + delay >= ask.deadline:
                break
            emit(opts, outcome="waiting", summary=f"Next survey in {delay:g}s. Ctrl-C stops the loop.")
            sleep(delay)
    finally:
        usage = (f"{rounds} {'round' if rounds == 1 else 'rounds'}, "
                 f"{ask.calls} model {'call' if ask.calls == 1 else 'calls'}, "
                 f"{submitted} {'submission' if submitted == 1 else 'submissions'}.")
        if ask.reported:
            usage += f" {ask.tokens:,} tokens reported across {ask.reported} call(s)."
        emit(opts, outcome="total", summary=usage, rounds=rounds, calls=ask.calls, submissions=submitted, tokens=ask.tokens if ask.reported else None)
    return code


def work(opts, config, units, root):
    safe = opts.dry_run or opts.preview
    with contextlib.nullcontext() if safe else exclusive(root):
        if opts.preview or (opts.dry_run and "extract" not in units):
            site, signed_in = Site(BASE_URL), False
        else:
            site, signed_in = connect(required=not safe)
        if "extract" in units and (not extraction_ready(config) or not signed_in):
            if units == ["extract"]:
                raise RuntimeError("Extraction needs an owned WikiLean token, an installed pipeline and extract_consent=yes.")
            units = [u for u in units if u != "extract"]
        if opts.dry_run:
            agent, mode = opts.agent, "Survey only. No model calls or submissions."
        else:
            agent, _ = providers.choose(opts.agent, opts.command, opts.model)
            mode = "Preview only. Model usage counts. No submissions." if safe else "LIVE. Validated contributions will be submitted to WikiLean."
        emit(opts, unit=agent, summary=f"{mode} Tasks: {', '.join(units)}.")
        driver = Driver(agent, opts.model, opts.command, opts.timeout or config.model_timeout, opts.max_calls)
        driver.progress = lambda message: emit(opts, unit=agent, outcome="working", summary=message)
        if opts.minutes:
            driver.deadline = time.monotonic() + opts.minutes * 60
        with contextlib.closing(State(root, preview=safe)) as state:
            return drive(opts, site, config, state, driver, units)


def run(argv=None):
    p = parser()
    opts = p.parse_args(argv)
    if not opts.action:
        p.print_help()
        return 0
    root = directory()
    try:
        if opts.action == "status":
            with contextlib.closing(State(root, preview=True)) as state:
                rows = list(state.recent(opts.last))
                if not rows:
                    emit(opts, summary="No live rounds recorded.")
                for record in rows:
                    emit(opts, **record)
                claim = root / "extract/current/claim.json"
                if claim.is_file() and json.loads(claim.read_text()).get("state") == "live":
                    emit(opts, unit="extract", summary="An active local claim will resume on the next extraction round.")
            return 0
        config = Config.load()
        if config.base_url.rstrip("/") != BASE_URL:
            raise RuntimeError("Refusing a nonstandard WikiLean destination. Check WIKILEAN_BASE_URL and config.json.")
        if opts.action == "start":
            from .onboarding import start
            return start(config, paste=opts.paste, links_only=opts.links_only)
        if opts.agent not in AGENTS:
            p.error("Invalid WIKILEAN_AGENT.")
        if opts.agent != "command" and opts.command is not None:
            p.error("Pass --agent command to use --command.")
        if opts.command is None:
            opts.command = os.getenv("WIKILEAN_MODEL_COMMAND", "")
        if opts.agent == "ollama" and not opts.model:
            p.error("Choose an installed local Ollama tag with --model.")
        if not all(math.isfinite(n) and n > 0 for n in (config.model_timeout, config.interval)):
            raise RuntimeError("Invalid interval or timeout in WikiLean configuration.")
        if opts.action == "doctor":
            return doctor(opts, config)
        return work(opts, config, selected(opts, p), root)
    except KeyboardInterrupt:
        emit(opts, outcome="stopped", summary="Stopped. Run the same command to resume.")
        return 130
    except ModelError as exc:
        emit(opts, outcome="limit" if exc.limit else "model-error", summary=str(exc))
        return 75 if exc.limit else 1
    except SiteError as exc:
        detail = " Run wikilean-agent start and check your CC0 acceptance at /agents." if exc.status in (401, 403) else ""
        emit(opts, outcome="site-error", summary=f"WikiLean request failed (HTTP {exc.status or 'unknown'}).{detail}")
        return 75 if isinstance(exc, Limited) else 1
    except (RuntimeError, extraction.ExtractionError) as exc:
        emit(opts, outcome="stopped", summary=str(exc))
        return 1
    except (OSError, ValueError, TypeError, AttributeError, KeyError, sqlite3.Error) as exc:
        emit(opts, outcome="stopped", summary=f"Check local files, service data and client version ({type(exc).__name__}).")
        return 1


def main():
    os.umask(0o077)
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    return run()


if __name__ == "__main__":
    sys.exit(main())
