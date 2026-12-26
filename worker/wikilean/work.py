"""One round: find one unit of work, judge it, and send at most one write.

The shape, and the three promises it keeps:

* **Exactly one unit per round.** The units are tried in the order
  ``extract`` → ``review`` → ``tag`` → ``locate``; the first that has a
  candidate is the round, and the round ends when its write is sent or
  refused. Nothing loops inside a round, and ``--only`` pins the unit.
  ``extract`` (extract.py) has a
  candidate when the site has an extraction package open, or this machine
  holds one claimed, and the checkout it runs from is configured.
* **Nothing is sent that was not validated here.** The model's answer passes
  through judge.py's vocabulary checks and, for any declaration it proposed,
  the site's own existence oracle, before a request body exists at all. A
  refusal is journalled and the round ends with no write.
* **``--dry-run`` sends nothing and consumes nothing.** It builds the same
  request, prints it, and stops. The one code path that can reach the network
  for a write is the ``if not options.dry_run`` branch below, and no outcome of
  a dry run writes the candidate off — whatever the model answered, the first
  real round still gets the passage the dry run showed.

Back-off: a 429 or a 503 from the site sets a pause in state.py, which
``--loop`` honours and the next round refuses to start inside. One write per
round means a refused write is never retried behind the contributor's back.
``--loop`` waits while nothing is open, and stops only on a cap or a limit
(run_loop says which).
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Callable

from . import journal, state
from .config import MIN_INTERVAL, UNITS, Config
from .judge import (Action, Rejected, Unverifiable, check_exists, plan_review,
                    plan_tag, read_review, read_tag, review_prompt, tag_prompt)
from .model import ModelError, ask
from .site import Limited, Site, SiteError
from .store import (Candidate, Overlay, article_order, has_checked_passages,
                    index_entries, libraries_of, library_roots,
                    review_candidates, tag_candidates, vouched_declarations)

# How many articles one round will open looking for a candidate. Each is two
# small public reads; a higher number makes a round slower, not better.
MAX_ARTICLES_PER_ROUND = 8

# What the site answers when the same request would always be refused
# (articles.ts): a body it will not parse, an owner who has not accepted CC0,
# an unknown pageid or passage key, a /1 record set with no passage keys.
# Spending another model call on that candidate buys nothing, so it is written
# off. 409 is deliberately absent: it is the compare-and-set losing, or the
# campaign having moved, and the next round re-reads and gets it right.
PERMANENT_WRITE_STATUSES = frozenset({400, 403, 404, 422})
# The existence oracle (GET /decl/<name>) divides the same way, and for the
# same reason: a name the route will not parse (400, decl.ts NAME_RE), one too
# long for the URL (414) or a body it rejects (422) is the same answer every
# round, so the candidate is written off rather than re-judged with another
# paid model call. 404 is deliberately absent: it is a clean "no such
# declaration" and Site.declaration already turns it into None.
PERMANENT_ORACLE_STATUSES = frozenset({400, 414, 422})
# Of those, the ones that are about the ACCOUNT and not about this candidate:
# every later round would buy a model call and be refused the same way, so
# `--loop` stops instead of backing off.
ACCOUNT_REFUSAL_STATUSES = frozenset({401, 403})
# ...except this one, which is about the row (articles.ts
# AGENT_HUMAN_ROW_REFUSED): a person wrote it between our read and our write.
HUMAN_ROW_REFUSAL = "agents may not change or remove an editor's tag"

# cli_main maps these; `work --loop` reads them to decide how to settle.
EX_OK = 0
EX_FAILED = 1
EX_USAGE = 2
EX_NOTHING = 75       # no eligible work anywhere we looked
EX_WAIT = 76          # the site asked us to wait (429, or the write brake)

# `work --loop` with nothing open: it looks again after the interval (at least this long),
# then twice as long each time, up to about a quarter of an hour.
NOTHING_WAIT_MIN = 60.0
NOTHING_WAIT_MAX = 900.0


@dataclass
class Options:
    unit: str | None = None
    dry_run: bool = False
    enable_locate: bool = False
    verbose: bool = True
    # `work --no-web` turns the web tools off for this run whatever the config says.
    web: bool = True
    # How to put a yes/no question to the person at the terminal; None when nobody is
    # there to answer (`--loop`, a pipe, a cron job). Only extract.consent asks one.
    prompt: Callable[[str], str] | None = None


@dataclass
class Outcome:
    code: int
    unit: str | None = None
    summary: str = ""
    wrote: bool = False
    candidate: Candidate | None = None
    wait: float = 0.0
    details: dict = field(default_factory=dict)


def units_wanted(options: Options, config: Config) -> list[str]:
    if options.unit:
        return [options.unit]
    wanted = ["extract", "review", "tag"]
    if config.locate_enabled and options.enable_locate:
        wanted.append("locate")
    return wanted


def _seen_key(candidate: Candidate) -> str:
    return f"{candidate.pageid}:{candidate.passage_key}:{candidate.reason}:{candidate.pair_key or '-'}"


@dataclass
class Found:
    candidate: Candidate
    libraries: dict[str, str]
    overlay: Overlay
    # The article's universe roots, and the (library, declaration) pairs its
    # own records already carry: between them they are how a proposed
    # declaration is checked against the library the model named.
    roots: dict[str, tuple[str, ...]] = field(default_factory=dict)
    vouched: dict[str, set[str]] = field(default_factory=dict)


@dataclass
class StillLooking:
    """A round that met no downgraded link, with articles left that were never looked at."""

    looked: int
    left: int


def find_candidate(site: Site, config: Config, wanted: list[str], *, dry_run: bool = False,
                   log=lambda _m: None) -> Found | StillLooking | None:
    """Walk the article index from the cursor and return one candidate.

    The order is global, not per article: a downgraded link in any article beats
    every checked absence, and a review candidate beats a tag candidate. A
    downgraded link's verdict can be sent, while an absence that holds up sends
    nothing. So review first visits the articles never looked at for one (state.py
    remembers those that held none), and offers an absence only when none of them
    is left. When this round's articles run out before that, it says how many are
    left, and the next round goes on from there. The articles last looked at more
    than a day ago come next, the oldest look first, but an absence need not wait
    for them: at a few rounds a day they would never all be recent.

    A dry run that shows a candidate remembers no article as looked at: the next
    real round would start with others and offer another passage.
    """
    entries = state.cached_index()
    if entries is None:
        current = site.current()
        shards = [s for s in (current.get("index") or {}).get("shards", []) if isinstance(s, str)]
        entries = index_entries(site.index_shard(shard) for shard in shards)
        state.cache_index(entries, campaign=str(current.get("campaign") or ""))
    ordered = article_order(filter(has_checked_passages, entries), skip=config.skip_pageids)
    if not ordered:
        return None
    seen = state.seen_keys()
    start = state.cursor() % len(ordered)
    walk = [(start + step) % len(ordered) for step in range(len(ordered))]
    never = due = 0   # articles never looked at for a downgraded link, and last looked at too long ago
    if "review" in wanted:
        without, day_ago = state.without_downgraded(), time.time() - state.WITHOUT_DOWNGRADED_TTL
        last = [without.get(int(entry["pageid"]), 0) for entry in ordered]
        walk.sort(key=lambda position: min(last[position], day_ago))   # stable
        never, due = last.count(0), sum(0 < when <= day_ago for when in last)
    looked = 0
    unmarked: list[int] = []
    fallback: dict[str, tuple[int, Candidate, dict, Overlay]] = {}
    for step, position in enumerate(walk[:MAX_ARTICLES_PER_ROUND], start=1):
        entry = ordered[position]
        pageid = int(entry["pageid"])
        log(f"  looking at {entry.get('title')} ({pageid})")
        try:
            article = site.article(pageid)
            overlay = Overlay.of(site.overlay(pageid))
        except SiteError as exc:
            if isinstance(exc, Limited):
                raise
            log(f"  skipping {pageid}: {exc}")
        else:
            looked += 1
            for unit, finder in (("review", review_candidates), ("tag", tag_candidates)):
                if unit not in wanted:
                    continue
                first = next((c for c in finder(article, overlay) if _seen_key(c) not in seen), None)
                if first is not None and first.reason == "downgraded":
                    state.set_cursor(position)
                    return _found(site, first, article, overlay)
                if first is not None:
                    fallback.setdefault(unit, (position, first, article, overlay))
            if "review" in wanted and dry_run:
                unmarked.append(pageid)
            elif "review" in wanted:
                state.mark_without_downgraded(pageid)
        # Move the cursor past it so the next round starts further on.
        state.set_cursor(position + 1)
        if step >= never + due and "review" in fallback:
            break
    if never > MAX_ARTICLES_PER_ROUND and looked:
        for pageid in unmarked:     # nothing was shown, and the next dry run must get further
            state.mark_without_downgraded(pageid)
        return StillLooking(looked, never - looked)
    chosen = fallback.get("review") or fallback.get("tag")
    if chosen is None:
        return None
    position, candidate, article, overlay = chosen
    state.set_cursor(position)
    return _found(site, candidate, article, overlay)


def _found(site: Site, candidate: Candidate, article: dict, overlay: Overlay) -> Found:
    universe = site.universe(str((article.get("universe") or {}).get("sha256") or ""))
    return Found(candidate, libraries_of(universe), overlay,
                 roots=library_roots(universe), vouched=vouched_declarations(article))


def run_round(site: Site, config: Config, options: Options, *, log=print) -> Outcome:
    """One round, start to finish."""
    waiting = state.pause_until() - time.time()
    if waiting > 0 and not options.dry_run:
        return Outcome(EX_WAIT, summary=f"the site asked us to wait {waiting:.0f}s more", wait=waiting)

    wanted = units_wanted(options, config)
    if wanted == ["locate"] or (options.unit == "locate"):
        from .locate import run_locate

        return run_locate(config, options, log=log)
    if options.unit == "extract":
        from .extract import consent, run_extract
        from .start import pipeline_problem

        held = _held(config, options)
        if held is not None:
            return held
        problem = None if options.dry_run else pipeline_problem(config, flag=False)
        if problem is not None:
            # the real reason, before any question about taking packages it cannot cut
            return Outcome(EX_FAILED, unit="extract", details={"setup": True},
                           summary=f"this computer cannot cut an extraction package yet "
                                   f"({problem.plain})")
        if not consent(config, options, log=log):
            return Outcome(EX_FAILED, unit="extract", details={"setup": True},
                           summary="extraction rounds are not turned on on this computer")
        outcome = run_extract(config, options, log=log)
        _hold(outcome)
        return outcome
    if "extract" in wanted:
        outcome = _try_extract(site, config, options, log=log)
        if outcome is not None:
            return outcome

    run_id = "wikilean-cli-" + uuid.uuid4().hex[:12]
    try:
        found = find_candidate(site, config, wanted, dry_run=options.dry_run,
                               log=lambda m: log(m) if options.verbose else None)
    except Limited as limited:
        journal.write("round", ok=False, stage="find", status=limited.status,
                      retry_after=limited.retry_after, error=str(limited), run_id=run_id)
        return _limited(limited, "finding work")
    except SiteError as exc:
        journal.write("round", ok=False, stage="find", status=exc.status, error=str(exc), run_id=run_id)
        return Outcome(EX_FAILED, summary=str(exc), details={"status": exc.status})

    if found is None:
        if "locate" in wanted:
            from .locate import run_locate

            return run_locate(config, options, log=log)
        journal.write("round", ok=True, unit=None, result="no eligible work")
        return Outcome(EX_NOTHING, summary="no eligible review or tag work in the articles looked at")

    if isinstance(found, StillLooking):
        summary = (f"no downgraded link in the {found.looked} article(s) looked at; the next round "
                   f"goes on with the {found.left} left, before any checked absence")
        journal.write("round", ok=True, unit="review", result=summary, sent=False, run_id=run_id)
        return Outcome(EX_OK, unit="review", summary=summary)

    candidate, libraries = found.candidate, found.libraries
    web = config.web and options.web
    log(f"\n{candidate.unit}: {candidate.label()}")
    journal.write("round-start", unit=candidate.unit, reason=candidate.reason, pageid=candidate.pageid,
                  passage=candidate.passage.get("item"), pair_key=candidate.pair_key, run_id=run_id,
                  dry_run=options.dry_run, web=web)

    prompt = (review_prompt(candidate, web=web) if candidate.unit == "review"
              else tag_prompt(candidate, libraries, web=web))
    try:
        answer = ask(prompt, model=config.model, timeout=config.model_timeout, web=web)
    except ModelError as exc:
        journal.write("round", ok=False, unit=candidate.unit, stage="model", error=str(exc), run_id=run_id,
                      usage_limit=exc.limit)
        if exc.limit is not None:
            # The plan's limit, not the passage's: no round runs until it resets.
            resume = "once it resets" + (f", at {exc.limit}" if exc.limit else "")
            return Outcome(EX_WAIT, unit=candidate.unit, candidate=candidate,
                           summary=f"Claude says your plan's usage limit is reached; run again {resume}",
                           details={"stop": "Claude says your plan's usage limit is reached",
                                    "resume": resume})
        log(f"  the model call failed: {exc}")
        # A passage that never gets a usable answer (a planted instruction that
        # keeps the model searching until the timeout, say) must not take every
        # round. A missing or logged-out `claude` is not the passage's fault.
        if exc.passage and not options.dry_run and \
                state.note_failure(_seen_key(candidate)) >= state.MAX_MODEL_FAILURES:
            state.mark_seen(_seen_key(candidate))
            log(f"  set aside: it got no usable answer {state.MAX_MODEL_FAILURES} times")
        return Outcome(EX_FAILED, unit=candidate.unit, summary=f"model call failed: {exc}", candidate=candidate)

    try:
        action = _decide(candidate, answer.value, libraries, site, found.overlay,
                         model=answer.model, run_id=run_id, roots=found.roots, vouched=found.vouched)
    except Limited as limited:
        # Checking the declaration is a read, and the site can rate-limit it or
        # pause. That ends the round like any other wait, with the pause
        # recorded, rather than escaping run_round and killing `--loop`.
        journal.write("round", ok=False, unit=candidate.unit, stage="validate", status=limited.status,
                      retry_after=limited.retry_after, error=str(limited), run_id=run_id)
        return _limited(limited, "checking the declaration")
    except SiteError as exc:
        permanent = exc.status in PERMANENT_ORACLE_STATUSES
        journal.write("round", ok=False, unit=candidate.unit, stage="validate", status=exc.status,
                      error=str(exc), permanent=permanent, run_id=run_id)
        if permanent and not options.dry_run:
            # Asking again buys the same refusal and another model call.
            state.mark_seen(_seen_key(candidate))
        log(f"  the declaration could not be checked: {exc}")
        return Outcome(EX_FAILED, unit=candidate.unit, candidate=candidate,
                       summary=f"could not check the declaration: {exc}", details={"status": exc.status})
    except Rejected as exc:
        # Out of vocabulary, out of the universe, a name in another library, or
        # one nothing public can confirm: skipped and written down, never sent.
        unverifiable = isinstance(exc, Unverifiable)
        journal.write("round", ok=True, unit=candidate.unit, stage="validate", rejected=str(exc),
                      unverifiable=unverifiable, pageid=candidate.pageid, run_id=run_id, sent=False,
                      answer=answer.value)
        # A dry run leaves nothing behind but the journal entry that is the
        # point of it: writing the candidate off here would quietly hand the
        # first REAL round a different passage from the one just looked at.
        if not options.dry_run:
            state.mark_seen(_seen_key(candidate))
        if unverifiable:
            log(f"  nothing is written: {exc}")
            return Outcome(EX_OK, unit=candidate.unit, summary=f"not checkable here: {exc}",
                           candidate=candidate)
        log(f"  the model's answer was refused: {exc}")
        return Outcome(EX_OK, unit=candidate.unit, summary=f"answer refused: {exc}", candidate=candidate)

    if not action.writes:
        journal.write("round", ok=True, unit=candidate.unit, pageid=candidate.pageid, run_id=run_id,
                      sent=False, result=action.summary)
        if not options.dry_run:          # as above: a dry run consumes nothing
            state.mark_seen(_seen_key(candidate))
        log(f"  {action.summary}")
        return Outcome(EX_OK, unit=candidate.unit, summary=action.summary, candidate=candidate)

    plan = site.plan(action.method, action.path, action.body)
    if options.dry_run:
        log("\n--- would send -------------------------------------------------")
        log(plan.render())
        log("--- and nothing else -------------------------------------------\n")
        journal.write("round", ok=True, unit=candidate.unit, pageid=candidate.pageid, run_id=run_id,
                      dry_run=True, sent=False, method=action.method, path=action.path, body=action.body,
                      result=action.summary)
        return Outcome(EX_OK, unit=candidate.unit, summary=f"dry run: {action.summary}", candidate=candidate)

    journal.write("request", unit=candidate.unit, method=action.method, path=action.path,
                  body=action.body, run_id=run_id)
    try:
        response = site.write(plan)
    except Limited as limited:
        journal.write("round", ok=False, unit=candidate.unit, stage="write", status=limited.status,
                      retry_after=limited.retry_after, error=str(limited), run_id=run_id)
        return _limited(limited, action.summary)
    except SiteError as exc:
        permanent = exc.status in PERMANENT_WRITE_STATUSES
        journal.write("round", ok=False, unit=candidate.unit, stage="write", status=exc.status,
                      error=str(exc), permanent=permanent, run_id=run_id)
        if permanent:
            # Nothing a later round changes, so this candidate is written off:
            # otherwise `--loop` re-judges the same passage every round and
            # buys another model call for every refusal.
            state.mark_seen(_seen_key(candidate))
        log(f"  the site refused the write: {exc}")
        return Outcome(EX_FAILED, unit=candidate.unit, summary=f"refused: {exc}", candidate=candidate,
                       details={"write_refused": True, "status": exc.status, "error": str(exc)})

    state.mark_seen(_seen_key(candidate))
    journal.write("round", ok=True, unit=candidate.unit, pageid=candidate.pageid, run_id=run_id,
                  sent=True, status=response.status, result=action.summary, response=response.data)
    log(f"  sent: {action.summary}")
    return Outcome(EX_OK, unit=candidate.unit, summary=action.summary, wrote=True, candidate=candidate)


def _try_extract(site: Site, config: Config, options: Options, *, log=print) -> Outcome | None:
    """The extract unit's round, when it has one; None hands the round to review and tag.

    It has one when this machine holds an extraction claim (carried on with first) or
    the site lists a free extraction package, and the checkout and work directory it
    runs from are configured. A package another contributor took first is no failure.
    """
    from .extract import (cannot_cut, consent, in_progress, open_package, preconditions,
                          run_extract, say_once)
    from .start import pipeline_problem

    if preconditions(config, sdk=False):
        return None
    held = state.held_until("extract")
    if held > time.time() and not in_progress(config):
        return None   # the site's daily claim cap, or a failed cut: said when it was met
    if not (in_progress(config) or open_package(site, skip=state.gave_up(), log=log)):
        return None
    problem = pipeline_problem(config, flag=False)
    if problem is not None:
        # the pipeline the config names cannot run (start's own test): said once, and no
        # question about taking packages this machine cannot cut
        say_once(log, cannot_cut(problem.plain))
        return None
    if not consent(config, options, log=log):
        return None
    gaps = preconditions(config)
    if gaps:
        # a package is open and this machine cannot cut it yet: say so once, and leave
        # the round to review and tag (`--only extract` refuses loudly)
        say_once(log, cannot_cut("; ".join(f"{gap.what}: {gap.detail}" for gap in gaps)))
        return None
    outcome = run_extract(config, options, log=log)
    if _hold(outcome):
        # No extraction claim until then; link work goes on meanwhile.
        log(f"  {outcome.summary}")
        log("  until then, rounds do review and tag work")
        return None
    return None if outcome.code == EX_NOTHING else outcome


def _hold(outcome: Outcome) -> bool:
    """Hold extraction when an extract round says until when (the site's daily claim cap, a
    cut that failed); whether it did."""
    if not outcome.details.get("cap"):
        return False
    state.held_until("extract", outcome.details["until"], why=str(outcome.details["cap"]))
    journal.write("extract-held", until=outcome.details["until"], why=outcome.details["cap"])
    return True


def _held(config: Config, options: Options) -> Outcome | None:
    """`--only extract` while extraction is held and no claim is in progress: the outcome
    that says until when, which the loop stops on as it does when the hold is set."""
    from .extract import HELD_WHY, in_progress, resume_time

    until = state.held_until("extract")
    if options.dry_run or until <= time.time() or in_progress(config):
        return None
    why = HELD_WHY.get(state.held_why("extract"), "")
    return Outcome(EX_WAIT, unit="extract", wait=until - time.time(),
                   summary=f"extraction waits until {resume_time(until)}"
                           + (f", because {why}" if why else ""),
                   details={"cap": state.held_why("extract") or "held", "until": until})


def _decide(candidate: Candidate, answer: dict, libraries: dict[str, str], site: Site,
            overlay: Overlay, *, model: str, run_id: str,
            roots: dict[str, tuple[str, ...]] | None = None,
            vouched: dict[str, set[str]] | None = None) -> Action:
    if candidate.unit == "review":
        review = read_review(answer, candidate, libraries)
        if review.verdict == "missed":
            check_exists(str(review.declaration), str(review.library), libraries, site.declaration,
                         roots=roots, vouched=vouched)
        return plan_review(review, candidate, libraries, model=model, run_id=run_id, overlay=overlay)
    tag = read_tag(answer, libraries)
    if not tag.skip:
        check_exists(str(tag.declaration), str(tag.library), libraries, site.declaration,
                     roots=roots, vouched=vouched)
    return plan_tag(tag, candidate, libraries, model=model, run_id=run_id, overlay=overlay)


def _is_account_refusal(outcome: Outcome) -> bool:
    """Did the site refuse the WRITE because of who is writing, not what?

    Only a write: a read that happened to answer 403 says nothing about the
    account, and the loop must not stop for it.
    """
    if not outcome.details.get("write_refused"):
        return False
    if outcome.details.get("status") not in ACCOUNT_REFUSAL_STATUSES:
        return False
    return HUMAN_ROW_REFUSAL not in str(outcome.details.get("error") or "")


def _limited(limited: Limited, what: str) -> Outcome:
    state.pause_until(time.time() + limited.retry_after)
    reason = "editing is paused site-wide" if limited.paused else "rate limited"
    return Outcome(EX_WAIT, summary=f"{reason} while {what}: waiting {limited.retry_after:.0f}s",
                   wait=limited.retry_after)


# ---- the loop ----------------------------------------------------------------


def run_loop(site: Site, config: Config, options: Options, *, log=print,
             sleep=time.sleep, rounds: int | None = None) -> int:
    """Round after round, settling between them, until Ctrl-C.

    It never ends because nothing is open: it says so in one line and looks again, backing
    off to NOTHING_WAIT_MAX. It ends on its own only when going round again cannot help:
    the site refuses this agent's writes, a cap or limit says no round can run before a
    given time (said, with how to start again), or a unit pinned with ``--only`` cannot
    run on this machine as it is set up.
    """
    completed = 0
    failures = 0
    idle = 0
    while rounds is None or completed < rounds:
        try:
            # After a round that found nothing, the walk is not narrated again: one line a round.
            outcome = run_round(site, config, replace(options, verbose=options.verbose and not idle),
                                log=log)
        except KeyboardInterrupt:
            log("\nstopped.")
            return 130
        completed += 1
        again = "wikilean work --loop" + (f" --only {options.unit}" if options.unit else "")
        stop = outcome.details.get("stop")
        if stop is None and options.unit and outcome.details.get("cap"):
            stop = outcome.summary
            outcome.details["resume"] = _resume(outcome.details.get("until"))
        if stop is not None:
            log(f"[{outcome.unit or 'round'}] stopped: {stop}. Run `{again}` again "
                f"{outcome.details.get('resume') or 'later'}.")
            journal.write("loop-stopped", why=stop, rounds=completed)
            return EX_WAIT
        if options.unit and outcome.details.get("setup") and outcome.code != EX_OK:
            log(f"[{outcome.unit}] {outcome.summary}")
            log(f"  stopped: `--only {options.unit}` cannot run on this computer as it is set up; "
                "`wikilean doctor` says why, and `wikilean start` sets it up.")
            return EX_FAILED
        if outcome.code == EX_NOTHING:
            # Nothing to do is not a failure: wait, longer each time, and look again.
            idle += 1
            delay = min(max(config.interval, NOTHING_WAIT_MIN) * 2 ** (idle - 1), NOTHING_WAIT_MAX)
            if rounds is not None and completed >= rounds:
                break
            log(f"[{outcome.unit or options.unit or 'round'}] nothing is open right now; looking again in "
                f"{_duration(delay)} (Ctrl-C to stop)")
            try:
                sleep(delay)
            except KeyboardInterrupt:
                log("\nstopped.")
                return 130
            continue
        idle = 0
        if outcome.summary:
            log(f"[{outcome.unit or 'round'}] {outcome.summary}")
        if outcome.code == EX_WAIT:
            delay = max(outcome.wait, 1.0)
        elif outcome.code == EX_FAILED:
            if _is_account_refusal(outcome):
                # Backing off from this would be four paid model calls an hour
                # for ever, every one of them refused in the same way.
                log("  the site refuses this agent's writes, so there is no point going round again:")
                log(f"    {outcome.summary}")
                log("  the person who minted this agent may need to accept the CC0 terms at "
                    "/agents, or the token may have been revoked. `wikilean doctor` says more.")
                return EX_FAILED
            failures += 1
            delay = min(max(config.interval, MIN_INTERVAL) * (2 ** min(failures, 5)), 900.0)
        else:
            failures = 0
            # A floor, so a "interval": 0 in config.json cannot spin a round
            # (and a paid model call) straight into the account's write budget.
            delay = max(config.interval, MIN_INTERVAL)
        if rounds is not None and completed >= rounds:
            break
        log(f"  next round in {delay:.0f}s (Ctrl-C to stop)")
        try:
            sleep(delay)
        except KeyboardInterrupt:
            log("\nstopped.")
            return 130
    return EX_OK


def _duration(seconds: float) -> str:
    return f"{seconds:.0f}s" if seconds < 120 else f"{seconds / 60:.0f} min"


def _resume(moment) -> str:
    from .extract import resume_time

    return "after " + resume_time(float(moment)) if isinstance(moment, (int, float)) else ""


def available_units(config: Config, options: Options) -> list[str]:
    return [unit for unit in UNITS if unit in units_wanted(options, config)]
