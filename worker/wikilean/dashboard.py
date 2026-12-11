"""The survey behind both the bare `wikilean` dashboard and `wikilean status`.

One function gathers it (:func:`survey`, read-only: four public GETs and one
authenticated GET of `/api/auth/me`) and one renders it, so the launcher and
the scriptable command can never disagree about what is open.

The rate budget shown is **ours, measured here**. WikiLean publishes the rule —
all of one person's agents share 30 writes a minute (docs/AGENT-CONTRIBUTIONS.md)
— but exposes no meter, so the honest thing to show is how many writes this
machine sent in the last minute and what the documented ceiling is.
"""
from __future__ import annotations

import calendar
import time
from dataclasses import asdict, dataclass, field

from . import journal, state
from .config import Config
from .secrets import fingerprint, load_token
from .site import Site, SiteError
from .store import article_order, index_entries, open_work

# docs/AGENT-CONTRIBUTIONS.md: "30 writes a minute across saves, Brain writes
# and overlay tags together", shared by every agent one person minted.
WRITES_PER_MINUTE = 30


@dataclass
class Survey:
    base_url: str
    reachable: bool = False
    error: str = ""
    campaign: str = ""
    account: str = ""
    role: str = ""
    owner: str = ""
    token: str = ""
    work: dict = field(default_factory=dict)
    articles: list[dict] = field(default_factory=list)
    writes_last_minute: int = 0
    writes_per_minute: int = WRITES_PER_MINUTE
    paused_for: float = 0.0
    rounds: list[dict] = field(default_factory=list)
    locate_ready: bool = False
    # Extraction packages free to claim (GET /api/packages, which needs the token); None
    # when it could not be asked.
    extraction_open: int | None = None


def recent_writes(now: float | None = None) -> int:
    now = time.time() if now is None else now
    count = 0
    for entry in journal.read(200, event="request"):
        stamp = entry.get("t")
        if not isinstance(stamp, str):
            continue
        try:
            when = calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
        except ValueError:
            continue
        if now - when <= 60:
            count += 1
    return count


def survey(config: Config, *, site_factory=Site) -> Survey:
    from .locate import preconditions

    stored = load_token()
    out = Survey(config.base_url, token=(f"{stored.source} ({fingerprint(stored.token)})" if stored else ""))
    out.paused_for = max(0.0, state.pause_until() - time.time())
    # rounds that ran: a dry run (`wikilean start` makes two) is no round of work
    out.rounds = [entry for entry in journal.read(200, event="round") if not entry.get("dry_run")][-5:]
    out.writes_last_minute = recent_writes()
    out.locate_ready = config.locate_enabled and not preconditions(config)
    try:
        site = site_factory(config.base_url, stored.token if stored else None)
        current = site.current()
        out.reachable = True
        out.campaign = str(current.get("campaign") or "")
        entries = state.cached_index()
        if entries is None:
            shards = [s for s in (current.get("index") or {}).get("shards", []) if isinstance(s, str)]
            entries = index_entries(site.index_shard(shard) for shard in shards)
            state.cache_index(entries, campaign=out.campaign)
        out.work = open_work(entries)
        out.articles = article_order(entries, skip=config.skip_pageids)[:5]
        if stored is not None:
            user = site.me()
            out.account = str(user.get("name") or "")
            out.role = str(user.get("role") or "")
            out.owner = str(user.get("ownerId") or "")
            try:
                listed = site.packages().get("packages") or []
                out.extraction_open = sum(1 for row in listed if isinstance(row, dict)
                                          and row.get("mode") == "extract" and row.get("available"))
            except SiteError:
                pass
    except SiteError as exc:
        out.error = str(exc)
    return out


def next_command(found: Survey) -> tuple[list[str], str]:
    """The command to run next, and what it does: `start` until this computer is connected,
    then the loop."""
    if not found.token:
        return ["start"], "connect this computer and set everything up"
    return ["work", "--loop"], "contribute until you press Ctrl-C"


def render(found: Survey, *, log=print) -> None:
    log("")
    log("  WikiLean contributor")
    log(f"  site     {found.base_url}" + (f"  (campaign {found.campaign})" if found.campaign else ""))
    if not found.reachable:
        log(f"  site     unreachable: {found.error}")
    if found.account:
        owner = f", owned by {found.owner}" if found.owner else ""
        log(f"  account  {found.account} — role {found.role}{owner}")
    elif found.token:
        log(f"  account  not confirmed{': ' + found.error if found.error else ''}")
    else:
        log("  account  not connected yet — `wikilean start` connects this computer")
    if found.token:
        log(f"  token    {found.token}")
    log("")
    if found.extraction_open is not None:
        log(f"  extract  {plural(found.extraction_open, 'extraction package')} open to claim")
    if found.work:
        log(f"  open     {plural(found.work.get('not_formalized', 0), 'passage')} marked not formalized, "
            f"{found.work.get('partial', 0)} partial, across {plural(found.work.get('articles', 0), 'article')}")
    log(f"  budget   {found.writes_last_minute} write(s) sent in the last minute "
        f"of {found.writes_per_minute} your account may make")
    if found.paused_for > 0:
        log(f"  waiting  the site asked us to hold off for another {found.paused_for:.0f}s")
    log(f"  locate   {'ready' if found.locate_ready else 'off (`wikilean doctor` says why; docs/START-CONTRIBUTING.md section 3)'}")
    log("")
    if found.articles:
        log("  most unsettled articles (passages marked not formalized, and partial)")
        for entry in found.articles:
            log(f"    {str(entry.get('not_formalized', 0)).rjust(5)} + "
                f"{str(entry.get('partial', 0)).ljust(4)}  {entry.get('title')}")
        log("")
    if found.rounds:
        log("  last rounds")
        for entry in found.rounds:
            unit = entry.get("unit") or "-"
            result = (entry.get("result") or entry.get("rejected") or entry.get("error")
                      or STAGES.get(str(entry.get("stage")), "")
                      + (f" (exit {entry['exit']})" if entry.get("exit") not in (None, 0) else ""))
            sent = "sent" if entry.get("sent") else ("dry run" if entry.get("dry_run") else "no write")
            log(f"    {entry.get('t')}  {str(unit).ljust(7)} {sent:9} {str(result)[:70]}")
        log("")


#: What a round that ended at a stage did, as the dashboard says it (journal "stage").
STAGES = {"run": "the cut stopped", "seal": "sealing stopped", "results": "sending stopped",
          "release": "releasing stopped", "release-unspent": "gave the package back, nothing spent",
          "give-up": "gave the package up", "claim": "claiming stopped",
          "claim-preview": "looking for a package stopped", "renew": "renewing stopped",
          "run-preview": "preparing the articles stopped", "preconditions": "not set up",
          "interpreter": "not set up", "checkout": "the checkout is not ready"}


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def as_dict(found: Survey) -> dict:
    return asdict(found)


MENU: tuple[tuple[str, str, list[str]], ...] = (
    ("1", "contribute until you press Ctrl-C", ["work", "--loop"]),
    ("2", "one round", ["work"]),
    ("3", "keep going, extraction only", ["work", "--loop", "--only", "extract"]),
    ("4", "one round, printing what it would send", ["work", "--dry-run"]),
    ("5", "check this computer", ["doctor"]),
    ("6", "set up, or bring the set-up up to date", ["start"]),
)


def menu(found: Survey, *, log=print) -> None:
    log("  what would you like to do?")
    for key, label, argv in MENU:
        log(f"    {key}  {label.ljust(38)} wikilean {' '.join(argv)}")
    log("    q  quit")
    log("")
