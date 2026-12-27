#!/usr/bin/env python3
"""Publish accepted statement sets to the live articles store, a few sets a pass, and the tools around it.

New code (docs/ARTICLES.md section 6, "Automatic publishing"; site/ops/intake-container/README.md).
The intake container runs ``auto_publish.py pass`` every few minutes while the switch is on. One
pass, in order:

  1. If the switch (WIKILEAN_AUTO_PUBLISH, exactly "on") is off it does nothing and logs one line;
     if a credential is missing it logs one line and exits 78 (the Worker records misconfigured).
  2. It reads the bucket: the live current.json and manifest.json, the journal's state and any
     unfinished publish (pending.json), which it finishes or undoes first, and nothing else.
  3. It reads the enrolled runs (auto-publish/runs/<wave>.json) and asks the claims API which of
     those it has not yet published, refused or found in conflict are done: LOOKUPS at a time, for
     at most LOOKUP_SHARE of its time, until it has found as many as it may handle. A pass that
     runs out of that time records where it got to, and the next one asks from there.
  4. It handles those sets one after another, each a version of its own, at most SETS_PER_PASS and
     only while there is time to write: fetched and verified exactly as collect_statement_sets.py
     does (collect_one: the set accepted for that package, on a claim released done, its bytes
     held to their sha256, verify_statements.verify accepting it again against the package), its
     package's universe held to the store's, then added to the live store (add_to_store.add),
     checked (every base object held to the live manifest by sha256, and add_to_store.check_add),
     published and journaled. The base objects are read back READERS at a time, but for those this
     pass or an earlier one has read already (verified.json): an object is not read again while
     its ETag is still the MD5 of the bytes read and its manifest entry still their sha256. So a
     pass reads what changed since the last one, and RECHECKED of the others in turn, however
     large the store is. One that has not the time to read all it must keeps what it has checked,
     exits 3, and the next pass goes on from there.

Publishing keeps upload_store.py's order (objects first, then index shards and manifest.json,
current.json last). Writes that do not need each other are made WRITERS at a time (write_together):
the journal's files, then the new articles, then the index shards. Each of these groups is begun
only once every write of the one before is answered, and nothing is written meanwhile but the
renewed lease (pending.json, from the Mac only). Every write of a publish is conditional, which R2
evaluates atomically with the write:
a new key must not exist (If-None-Match), a replaced one must still be the object read
(If-Match), and current.json must still be the one the pass started from. Just before current.json
it lists the store again and refuses if anything is not as planned. A second pass is held off by
pending.json, written If-None-Match. upload_store.py refuses to start while pending.json exists and
writes its current.json If-Match the one it listed; an upload_store.py run already under way when
a pass starts can still write its objects between the pass's check and its current.json, so the
operator turns the switch off and waits for the running pass to end before a manual publish
(UPLOAD.md), and recover --abandon clears what that leaves.

The journal, under auto-publish/ in the same bucket (outside articles/v1/, where only
upload_store.py and this module's publishes, rollbacks and drops delete), keeps every version so it
can be restored:

    auto-publish/state.json                    the versions, and each run published, refused, in
                                               conflict or dropped
    auto-publish/pending.json                  a publish under way: written before the store is
                                               touched, removed when it is done
    auto-publish/verified.json                 what passes have read back of the live store: a cache,
                                               which may be deleted at any time
    auto-publish/runs/<wave>.json              the runs the operator enrolled
    auto-publish/versions/<n>/version.json     what version n replaced and wrote, by sha256
    auto-publish/versions/<n>/replaced/<key>   every object it replaced, as it was
    auto-publish/versions/<n>/written/<key>    every object it wrote (current.json and manifest.json
                                               always)
    auto-publish/versions/<n>/set/...          the published set's sealed files, and universe.json
                                               (a statement set's: the one its package names)
    auto-publish/versions/<n>/skim.md          the set's statements, as collect_statement_sets.py
                                               writes them
    auto-publish/versions/<n>/reader-html.json a reader version's side file, less the pages in written/

pending.json carries a lease (lease_until, about LEASE_SECONDS ahead), which its publisher renews
while it writes, If-Match the pending.json it last wrote, and checks against its own clock before
every write; a renewal refused, or a lease passed, stops it at once. A publisher that stops ends
its lease, once every write it sent is answered. A crash at any step leaves
the old current.json live. Once the lease has passed, the next pass (or `recover` from the Mac)
takes the lease over and, when current.json is still the old one, puts back every object the
publish replaced and deletes every object it added; the next publish takes the same version number
and first clears the attempt's journal files, which stay until then for a rollback's copies. When
current.json is the new one, it finishes the publish. While the lease is current every tool refuses
to act on pending.json (the operator's take --force for a lease known to be dead; the pass never
does, and exits 5).

The container never publishes the first set onto a store with none, which stamps every existing
article checked: the pass refuses it before writing, settles nothing and exits 4, and that first
publish runs from the Mac (`publish`). It also refuses (exit 6) a publish that replaces more than
WIKILEAN_PUBLISH_MAX_REPLACED (12) existing objects. A run whose fetch fails is counted in
state.json and the pass goes on to the next; so is one whose publish was undone (it ran out of
time while writing, or was killed), by the pass that undoes it. Done runs are tried in order of
that count, so neither holds up the others.

The operator's tools run from the Mac with upload_store.py's credential rules, each a dry run
until --execute: status, plan (a whole pass against the live bucket and site that writes
nothing), publish (one pass, of one set, with no container clock or replace limit), recover [--abandon],
rollback --to <version>, drop --run <run>, locate, unlocate, reader, rebuild-inputs, enroll, enrollment
and forget.

locate --record-set <dir> puts a sealed record set in place of the live statement set its locate run
was planned from (add_to_store.Located): the articles' "not checked" statements get their results.
Only the operator runs it; the pass never does. It is a version of its own in the journal, under the
statement set's run, and that statement set's sealed files stay in the journal, so unlocate --run
<run> can put it back without touching what was published since. An unlocate and a drop build the
store again, so the pages that hold no statement, which the builder makes no more, go with either,
whichever run they are of, and so does a statement set left with no page: the dry run names each.

reader --reader-html <file> gives live articles their marked revisions, so that their pages show the
whole article (add_to_store.attach; the file is the builder's own --reader-html side file). Neither a
pass nor a locate brings one, so this comes after an article's locate. Each file is a version of its
own, which keeps what the file says of each page beside it (reader-html.json, without the pages
themselves) for rebuild-inputs. A drop or an unlocate keeps every page whose article it leaves as it was.

Exit codes: 0 done (or nothing to do, or the dry run printed); 1 the bucket did not match after
writing began, or the publisher lost its lease; 2 refused before writing (the store is not as
expected, a concurrent writer, a lease that is current); 3 a request failed, or an internal error;
4 the first publish, which runs from the Mac; 5 (the pass) a publish holds its lease; 6 (the pass)
over the replace limit; 78 misconfigured (a credential or a setting missing).
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import math
import os
import queue
import re
import shlex
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
from typing import Callable, ContextManager, Iterable, Iterator, Mapping, Sequence, TextIO

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import add_to_store  # noqa: E402
import build_store as bs  # noqa: E402
import upload_store as us  # noqa: E402

PREFIX = us.PREFIX
CURRENT_KEY, MANIFEST_KEY = us.CURRENT_KEY, us.MANIFEST_KEY
JOURNAL = "auto-publish/"
STATE_KEY = JOURNAL + "state.json"
PENDING_KEY = JOURNAL + "pending.json"
VERIFIED_KEY = JOURNAL + "verified.json"
RUNS_PREFIX = JOURNAL + "runs/"
VERSIONS_PREFIX = JOURNAL + "versions/"

STATE_SCHEMA = "wikilean.auto-publish.state/1"
PENDING_SCHEMA = "wikilean.auto-publish.pending/1"
RUNS_SCHEMA = "wikilean.auto-publish.runs/1"
VERSION_SCHEMA = "wikilean.auto-publish.version/1"
VERIFIED_SCHEMA = "wikilean.auto-publish.verified/1"

SWITCH_VAR = "WIKILEAN_AUTO_PUBLISH"
TOKEN_VAR = "PIPELINE_TOKEN"
BASE_URL_VAR = "WIKILEAN_BASE_URL"
ACCOUNT_VAR = "WIKILEAN_ARTICLES_ACCOUNT_ID"
BUCKET_VAR = "WIKILEAN_ARTICLES_BUCKET"
BUDGET_VAR = "WIKILEAN_PUBLISH_SECONDS"
MAX_REPLACED_VAR = "WIKILEAN_PUBLISH_MAX_REPLACED"
DEFAULT_BUCKET = "wikilean-articles"
DEFAULT_BUDGET = 100
# Writes start only with this much of the budget left; a pass that has spent more stops before
# publishing anything, and the next pass goes on from what it read back (verified.json).
WRITE_RESERVE_SECONDS = 40
# Once writing, a pass with less than this left stops before current.json; the next pass undoes it.
WRITE_STOP_SECONDS = 10
# The most existing store objects a publish in the container may replace. A steady-state add
# replaces current.json, manifest.json and the index shard(s) its titles land in (5 for the real
# ext-w1-017 added after ext-r1-001); the first set onto a store with none stamps every article
# and shard (65 objects of the live tierA-b1 store), and runs from the Mac (`auto_publish.py
# publish`), never in the container.
DEFAULT_MAX_REPLACED = 12
MAX_RUNS = 1000
# Reads made at a time, each thread with a connection of its own: the base objects of the bucket, and
# the claims API's (the site's own Worker and D1, so few).
READERS = 8
LOOKUPS = 6
# Writes made at a time, those of a publish whose order does not matter (write_version).
WRITERS = 8
# How many of the objects earlier passes read back (verified.json) a pass reads again all the same,
# those read longest ago first: so every object is still read again from time to time.
RECHECKED = 64
# The most of its budget a pass spends asking which runs are done; the rest is for publishing.
LOOKUP_SHARE = 0.3
# How long a pass that has stopped asking waits for the answers still on their way.
LOOKUP_GRACE_SECONDS = 5
# The most sets one pass in the container handles (each a version of its own); its clock usually
# stops it sooner. The Mac's publish handles one: the set its dry run named.
SETS_PER_PASS = 5
# The Mac's publish has no container kill; this only bounds a pass that hangs.
MAC_BUDGET = 3600
# The lease on a publish (pending.json's lease_until, on the publisher's clock). The publisher
# renews it about every LEASE_RENEW_SECONDS while it writes, If-Match the pending.json it last
# wrote, and checks it before every attempt of every write; every other tool leaves pending.json
# alone until it has passed (or is given --force). A renewal leaves at least LEASE_SECONDS -
# LEASE_RENEW_SECONDS (150 s) before the next is due, more than one bucket request needs unless
# it hangs. In the container the lease never outlasts the pass: it ends at most
# LEASE_SLACK_SECONDS after the pass's own budget (140 s, pass.ts), inside the container's kill
# (165 s) and the publish lock's deadline (180 s), so the next pass finds it passed.
LEASE_SECONDS = 180
LEASE_RENEW_SECONDS = 30
LEASE_SLACK_SECONDS = 10
# No publisher stamps a lease_until more than LEASE_SECONDS ahead of its own clock. One further
# ahead than that and this margin, on the reader's clock, was stamped by a wrong clock (a day
# ahead, say) and is not a live lease: recover, and the container pass, may act on it. The margin
# allows for a reader's clock this far behind a live publisher's.
LEASE_AHEAD_MARGIN_SECONDS = 60

EXIT_OK, EXIT_MISMATCH, EXIT_REFUSED, EXIT_FAILED, EXIT_FIRST_PUBLISH, EXIT_MISCONFIGURED = 0, 1, 2, 3, 4, 78
# The container's: a publish whose lease is current (another may still be writing), and a
# steady-state publish over the replace limit. Each written nothing.
EXIT_PUBLISH_RUNNING, EXIT_REPLACE_LIMIT = 5, 6

RUN_RE = re.compile(rf"^{bs.RUN_ID}\Z")
WAVE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
MD5_RE = re.compile(r"^[0-9a-f]{32}\Z")


class Refused(Exception):
    """Stopped before anything was written (exit 2)."""


class Misconfigured(Exception):
    """A credential or setting is missing (exit 78)."""


class Transient(Exception):
    """The site or the bucket failed this time; the next pass tries again (exit 3)."""


class OutOfTime(Transient):
    """Too little of the pass's budget is left to start writing; nothing of this set was written."""


class FirstPublish(Exception):
    """The first set onto a store with none, which stamps every existing article (exit 4). It runs
    from the Mac; the pass writes nothing and settles nothing."""


class ReplaceLimit(Exception):
    """A publish that replaces more existing objects than the container may (exit 6); the pass
    writes nothing and settles nothing."""


class Leased(Refused):
    """pending.json's lease is current: its publisher may still be writing (exit 2; 5 in the container)."""


class LeaseLost(Exception):
    """The publisher no longer holds its publish's lease (exit 1): it stopped, writing nothing more."""


# The lease's clock (wall time, unlike the pass's budget); tests replace it.
wall = time.time


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def md5_hex(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_at(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(value: object) -> bytes:
    return bs.canonical(value)


def parse(data: bytes | None, what: str) -> dict | None:
    if data is None:
        return None
    try:
        value = bs.strict_json(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise Refused(f"{what} is not UTF-8 JSON ({exc})") from None
    if not isinstance(value, dict):
        raise Refused(f"{what} is not an object")
    return value


# ---- reads made at the same time -----------------------------------------------------------


def in_parallel(items: Iterable, client: Callable[[], ContextManager[Callable]], workers: int, *,
                more: Callable[[], bool] = lambda: True, grace: float = 0.0) -> Iterator[tuple]:
    """(item, answer, error) for each of ``items`` as it is answered, by up to ``workers`` threads.

    For reads; writes go through write_together, which waits for every answer. Each thread enters
    its own ``client()`` and calls what it gives with one item at a time; items are handed out in
    order. ``more`` is asked in this thread, at least twice a second: once it is false nothing more
    is handed out, and the answers still on their way are waited for ``grace`` seconds; if it
    raises, the reading stops there. The threads are daemons, so a read that hangs holds up neither
    the caller nor the process's exit."""
    waiting, lock, stopped = iter(items), threading.Lock(), threading.Event()
    answers: queue.SimpleQueue = queue.SimpleQueue()
    ended = object()

    def read() -> None:
        try:
            with client() as ask:
                while True:
                    with lock:
                        item = ended if stopped.is_set() else next(waiting, ended)
                    if item is ended:
                        return
                    try:
                        answer = (item, ask(item), None)
                    except Exception as exc:  # noqa: BLE001 - the caller's to judge
                        answer = (item, None, exc)
                    answers.put(answer)
        finally:
            answers.put(ended)

    alive, until = workers, None
    try:
        for _ in range(workers):
            threading.Thread(target=read, daemon=True).start()
        while alive:
            if until is None and not more():
                with lock:
                    stopped.set()
                until = time.monotonic() + grace
            wait = 0.5 if until is None else until - time.monotonic()
            if wait <= 0 and answers.empty():
                return
            try:
                got = answers.get(timeout=max(0.0, min(wait, 0.5)))
            except queue.Empty:
                continue
            if got is ended:
                alive -= 1
            else:
                yield got
    finally:
        stopped.set()


# ---- the bucket ----------------------------------------------------------------------------


class Store:
    """upload_store.Bucket with the publisher's writes: each conditional, each checked by ETag."""

    def __init__(self, bucket: us.Bucket, console: us.Console):
        self.bucket, self.console = bucket, console
        self.writes = 0
        self._counting = threading.Lock()

    def get(self, key: str) -> bytes | None:
        return self.bucket.get(key)

    def list(self, prefix: str) -> dict[str, us.RemoteObject]:
        return self.bucket.list(prefix)

    @contextmanager
    def reading(self) -> Iterator[Callable[[str], bytes | None]]:
        """``get`` over a connection of its own, for one thread of in_parallel."""
        reader = self.bucket.reader()
        try:
            yield reader.get
        finally:
            reader.close()

    @contextmanager
    def writing(self, check: Callable[[], None]) -> Iterator["Store"]:
        """This store over a connection of its own, for one thread of write_together: ``check`` is
        called before every attempt of each write, and its writes are counted here once it ends."""
        bucket = self.bucket.reader()
        bucket.before_write = check
        own = Store(bucket, self.console)
        try:
            yield own
        finally:
            bucket.close()
            with self._counting:
                self.writes += own.writes

    def put(self, key: str, data: bytes, *, expect: str | None) -> None:
        """Write ``key``: ``expect`` None means it must not exist, else its ETag must be ``expect``.

        A write found already done (the condition fails because these very bytes are there, as
        after a retried request whose first answer was lost) counts as done.
        """
        self.writes += 1
        try:
            etag = (self.bucket.put(key, data, if_none_match=True) if expect is None
                    else self.bucket.put(key, data, if_match=expect))
        except us.PreconditionFailed:
            if self.bucket.get(key) == data:
                return
            raise Refused(f"{key} changed under this publish (another writer?); it stopped there") from None
        if etag != md5_hex(data):
            raise us.Mismatch(f"PUT {key}: the bucket answered ETag {etag or '(none)'}, not the MD5 of the bytes")

    def delete(self, key: str) -> None:
        self.writes += 1
        self.bucket.delete(key)


# ---- the lease on a publish ----------------------------------------------------------------


def lease_end(pending: Mapping) -> float | None:
    """When pending.json's lease ends, by its lease_until; None for an intent without one."""
    try:
        return datetime.strptime(str(pending["lease_until"]), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
    except (KeyError, ValueError):
        return None


def far_ahead(end: float | None, now: float) -> bool:
    """A lease_until too far ahead of ``now`` to be a live lease (LEASE_AHEAD_MARGIN_SECONDS)."""
    return end is not None and end - now > LEASE_SECONDS + LEASE_AHEAD_MARGIN_SECONDS


def refuse_leased(pending: Mapping, force: bool, console: us.Console | None = None) -> None:
    """Refused while pending.json's lease is current, unless ``force`` (a lease known to be dead).
    A lease far ahead of this clock (far_ahead) is not current; ``console`` is told so."""
    end = lease_end(pending)
    now = wall()
    if end is None or now >= end or force:
        return
    if far_ahead(end, now):
        if console is not None:
            holder = pending.get("lease_holder", "its publisher")
            console.say(f"lease     version {pending.get('version')}'s lease ({holder}) "
                        f"runs until {iso_at(end)}, {end - now:.0f} s from now by this clock: more than any publisher "
                        f"takes ({LEASE_SECONDS} s), so the clock that stamped it was wrong. It is not taken as a "
                        "live lease")
        return
    raise Leased(f"version {pending.get('version')}'s publish may still be running: "
                 f"{pending.get('lease_holder', 'its publisher')} holds its lease until {iso_at(end)} "
                 f"({end - now:.0f} s from now) and renews it while it writes. Nothing was written; run this "
                 "again after that, or add --force only if you know that publish is dead")


class Lease:
    """This publisher's lease on journal.pending: taken with the intent (or over a passed one), renewed
    while it writes, checked before every attempt of every write, and released when it stops.

    Only the publisher's own thread takes, renews and releases it. The threads write_together
    writes with ask ``held`` instead, which goes by the last lease_until known to be in the bucket."""

    def __init__(self, holder: str, cap: float | None = None):
        self.holder, self.cap = holder, cap
        self.until = self.renewed = 0.0
        self.held_until = 0.0              # the lease_until the bucket holds: set once its write is answered
        self.unanswered = False            # write_together's writes may still be on their way
        self.store: Store | None = None
        self.journal: Journal | None = None
        self._writing = False

    def stamped(self, pending: dict, until: float | None = None) -> dict:
        now = wall()
        if until is None:
            until = now + LEASE_SECONDS if self.cap is None else min(now + LEASE_SECONDS, self.cap)
        self.until, self.renewed = float(int(until)), now
        return {**pending, "lease_until": iso_at(self.until), "lease_holder": self.holder}

    def take(self, store: Store, journal: Journal, pending: dict, *, new: bool) -> None:
        """Write ``pending`` under this lease: a new intent (it must not exist), or a take-over of
        the one read (If-Match it: a second taker, or a publisher still renewing, is refused)."""
        data = canonical(self.stamped(pending))
        try:
            store.put(PENDING_KEY, data, expect=None if new else journal.pending_etag)
        except Refused:
            raise Refused(f"{PENDING_KEY} changed as this tool took it over (another tool, or its publisher "
                          "renewing its lease); nothing was written") from None
        journal.pending, journal.pending_etag = json.loads(data), md5_hex(data)
        self.held_until = self.until
        self.store, self.journal = store, journal
        store.bucket.before_write = self.check

    def check(self) -> None:
        """Before each write: stop if the lease has passed on this clock; renew it when due."""
        if self._writing or self.store is None:
            return
        now = wall()
        if now >= self.until:
            raise self._ended(self.until)
        if now - self.renewed >= LEASE_RENEW_SECONDS and (self.cap is None or self.until < self.cap):
            self._write(self.stamped(self.journal.pending), "renewing")

    def held(self) -> None:
        """Before each attempt of a write made beside the publisher's thread: stop if the lease was
        lost or released, or has passed. It never renews it (write_together's caller does)."""
        if self.store is None:
            raise LeaseLost("this publish no longer holds its lease; it stopped, and wrote nothing more")
        if wall() >= self.held_until:
            raise self._ended(self.held_until)

    @staticmethod
    def _ended(until: float) -> LeaseLost:
        return LeaseLost(f"this publish's lease ended at {iso_at(until)} (by this computer's clock: did it "
                         "sleep?) before its next write; it stopped, and wrote nothing more. Read `auto_publish.py "
                         "status`")

    def _write(self, pending: dict, what: str) -> None:
        data = canonical(pending)
        self._writing = True
        try:
            self.store.writes += 1
            try:
                self.store.bucket.put(PENDING_KEY, data, if_match=self.journal.pending_etag)
            except us.PreconditionFailed:
                if self.store.bucket.get(PENDING_KEY) != data:
                    self.store.bucket.before_write, self.store = None, None
                    raise LeaseLost(f"{PENDING_KEY} is not the one this publish last wrote ({what} its lease was "
                                    "refused): another tool took the publish over. This one stopped, and wrote "
                                    "nothing more") from None
        finally:
            self._writing = False
        self.journal.pending, self.journal.pending_etag = pending, md5_hex(data)
        self.held_until = self.until

    def release(self, *, end: bool = True) -> None:
        """Stop holding it. ``end``: first write lease_until as now, so that recovery need not wait
        (best effort: a publisher that cannot write leaves its lease to pass). Never while a write
        may still be on its way (a Ctrl-C among several): it could land after the recovery."""
        store, self.store = self.store, None
        if store is None:
            return
        store.bucket.before_write = None
        if end and not self.unanswered and self.journal is not None and self.journal.pending is not None:
            self.store = store
            try:
                self._write(self.stamped(self.journal.pending, until=wall()), "ending")
            except Exception:  # noqa: BLE001 - the lease then passes on its own
                pass
            finally:
                self.store = None
                store.bucket.before_write = None


def write_together(store: Store, lease: Lease, check: Callable[[], None],
                   writes: Sequence[tuple[str, bytes | None, str | None]],
                   done: Callable[[str], None] = lambda key: None) -> None:
    """Make every one of ``writes`` ((key, bytes, ``expect`` as Store.put's), or (key, None, None) to
    delete), WRITERS at a time, in no order: only for writes none of which needs another's.

    ``check`` is called before each is begun, and the lease checked before every attempt of each and
    renewed here. The first that fails, or a ``check`` that raises, begins no more, and no further
    attempt of those begun; the attempts already sent are waited for, so that nothing of this publish lands after its caller has stopped (and
    ended the lease), and then that error is raised. ``done`` is told each key written."""
    if min(WRITERS, len(writes)) <= 1:      # one after another, by this thread
        for key, data, expect in writes:
            check()
            store.delete(key) if data is None else store.put(key, data, expect=expect)
            done(key)
        return
    failed: list[Exception] = []

    def in_turn() -> Iterator[tuple]:
        for write in writes:
            try:
                if not failed:
                    check()
            except Exception as exc:  # noqa: BLE001 - raised below, by the publisher's thread
                failed.append(exc)
            if failed:
                return
            yield write

    def attempt() -> None:
        """Before every attempt of every write, by its thread: stop if another write failed, for nobody
        renews the lease after that. A lease that is renewed (from the Mac) is waited for while it has
        less left than one attempt may take, so that no write lands after it has ended."""
        while (not failed and lease.cap is None and lease.store is not None
               and lease.held_until - us.TIMEOUT_SECONDS <= wall() < lease.held_until):
            time.sleep(0.05)
        if failed:
            raise Transient("another write of this publish failed, so this one was not tried again")
        lease.held()

    @contextmanager
    def writer() -> Iterator[Callable[[tuple], None]]:
        with store.writing(attempt) as own:
            def write(item: tuple) -> None:
                key, data, expect = item
                try:
                    own.delete(key) if data is None else own.put(key, data, expect=expect)
                except Exception as exc:
                    failed.append(exc)
                    raise
            yield write

    def going_on() -> bool:
        try:
            if not failed:
                lease.check()
        except Exception as exc:  # noqa: BLE001 - raised below, once every write sent is answered
            failed.append(exc)
        return not failed
    written = 0
    lease.unanswered = True
    for (key, _data, _expect), _answer, error in in_parallel(in_turn(), writer, min(WRITERS, len(writes)),
                                                             more=going_on, grace=math.inf):
        if error is None:
            written += 1
            done(key)
    lease.unanswered = False
    if failed:
        raise next((exc for exc in failed if isinstance(exc, LeaseLost)), failed[0])
    if written != len(writes):              # never taken as written without its answer
        raise Transient(f"{len(writes) - written} of {len(writes)} writes were not made")


# ---- the journal ---------------------------------------------------------------------------


OVERTAKEN = ("another publisher published after this one read the journal and the store, so this one stopped: "
             "run it again")


def version_dir(n: int) -> str:
    return f"{VERSIONS_PREFIX}{n}/"


def empty_state() -> dict:
    return {"schema": STATE_SCHEMA, "version": None, "next_version": 0, "base_version": None,
            "current_sha256": None, "versions": [], "runs": {}}


@dataclass
class Journal:
    """state.json as read (with its ETag, for the conditional write), and pending.json."""
    state: dict
    state_etag: str | None
    pending: dict | None
    pending_etag: str | None

    @classmethod
    def read(cls, store: Store) -> "Journal":
        raw = store.get(STATE_KEY)
        state = parse(raw, STATE_KEY) or empty_state()
        if state.get("schema") != STATE_SCHEMA:
            raise Refused(f"{STATE_KEY} is not {STATE_SCHEMA}")
        pending_raw = store.get(PENDING_KEY)
        pending = parse(pending_raw, PENDING_KEY)
        if pending is not None and pending.get("schema") != PENDING_SCHEMA:
            raise Refused(f"{PENDING_KEY} is not {PENDING_SCHEMA}")
        return cls(state, md5_hex(raw) if raw is not None else None, pending,
                   md5_hex(pending_raw) if pending_raw is not None else None)

    def save(self, store: Store) -> None:
        data = canonical(self.state)
        store.put(STATE_KEY, data, expect=self.state_etag)
        self.state_etag = md5_hex(data)

    def catch_up(self, store: Store, runs: Iterable[str] = ()) -> None:
        """Take state.json as it is now. A pass may save a failed fetch or a settled run at any time;
        Refused if a version was published, or one of ``runs`` changed, since this was read."""
        raw = store.get(STATE_KEY)
        if (md5_hex(raw) if raw is not None else None) == self.state_etag:
            return
        fresh = parse(raw, STATE_KEY) or empty_state()
        if any(fresh.get(key) != self.state.get(key) for key in empty_state() if key != "runs") or any(
                fresh["runs"].get(run) != self.state["runs"].get(run) for run in runs):
            raise Refused(OVERTAKEN)
        self.state.clear()                  # in place: a pass holds this dict
        self.state.update(fresh)
        self.state_etag = md5_hex(raw)


def version_records(store: Store) -> dict[int, dict]:
    """Every journaled version's version.json, by number."""
    number = {key: int(match[1]) for key in store.list(VERSIONS_PREFIX)
              if (match := re.fullmatch(re.escape(VERSIONS_PREFIX) + r"([0-9]+)/version\.json", key))}
    records = {number[key]: parse(data, key) for key, data in read_each(store, number)}
    return {n: record for n, record in sorted(records.items())
            if record is not None and record.get("schema") == VERSION_SCHEMA}


class Objects:
    """Bytes of any store object any version held, by (key, sha256): live, or from the journal."""

    def __init__(self, store: Store, records: Mapping[int, dict]):
        self.store = store
        self.where: dict[tuple[str, str], str] = {}
        for n, record in sorted(records.items()):
            # A deleted object's old bytes are kept beside the replaced ones (publish).
            for side, folder in (("replaced", "replaced"), ("deleted", "replaced"), ("written", "written")):
                for key, sha in (record.get(side) or {}).items():
                    self.where.setdefault((key, sha), f"{version_dir(n)}{folder}/{key}")

    def get(self, key: str, sha: str) -> bytes:
        return self.read({key: sha})[key]

    def read(self, wanted: Mapping[str, str]) -> dict[str, bytes]:
        """The bytes of every key of ``wanted`` at the sha256 it gives, READERS at a time."""
        found = {key: data for key, data in read_each(self.store, wanted)
                 if data is not None and sha256_hex(data) == wanted[key]}
        old = {self.where.get((key, sha)): key for key, sha in wanted.items() if key not in found}
        found.update((old[where], data) for where, data in read_each(self.store, filter(None, old))
                     if data is not None and sha256_hex(data) == wanted[old[where]])
        for key, sha in wanted.items():
            if key not in found:
                raise Refused(f"{key} at sha256 {sha} is neither live nor in the journal")
        return {key: found[key] for key in wanted}


# ---- the live store ------------------------------------------------------------------------


@dataclass
class Live:
    store: Store
    listing: dict[str, us.RemoteObject]
    current: bytes
    manifest: bytes

    @property
    def current_sha(self) -> str:
        return sha256_hex(self.current)

    def etag(self, key: str) -> str:
        return self.listing[key].etag

    def base(self, read: Mapping[str, bytes | None] = {}) -> add_to_store.Base:
        """The live store as an add's base: every object read on demand, unless ``read`` has it already, and
        held to the manifest."""
        fixed = {**read, CURRENT_KEY: self.current, MANIFEST_KEY: self.manifest}
        return add_to_store.Base(lambda key: fixed[key] if key in fixed else self.store.get(key))


def read_live(store: Store) -> Live:
    listing = store.list(PREFIX)
    us.refuse_foreign(listing)
    current, manifest = store.get(CURRENT_KEY), store.get(MANIFEST_KEY)
    if current is None or manifest is None:
        raise Refused("the bucket has no published store (current.json or manifest.json is missing)")
    return Live(store, listing, current, manifest)


def consistent(live: Live) -> bool:
    """Whether the live manifest lists the live current.json: one build's pair."""
    try:
        files = json.loads(live.manifest)["files"]
        return files[CURRENT_KEY] == {"bytes": len(live.current), "sha256": live.current_sha}
    except (ValueError, KeyError, TypeError):
        return False


def base_problems(live: Live, base: add_to_store.Base, deadline: Callable[[], None] | None = None,
                  verified: dict[str, tuple[str, str]] | None = None) -> list[str]:
    """Every base object the live manifest lists, read back and held to it by sha256; and nothing
    else under articles/v1/. An empty list means the live store is exactly its manifest.

    The objects are read READERS at a time and not kept. ``deadline`` is called throughout, and
    raises to stop. ``verified``: what this pass and those before it (remembered) have read back,
    key -> (ETag, sha256), the one read longest ago first, filled here with each object whose ETag
    is the MD5 of the bytes read. One listed under that ETag still, and in this manifest under that
    sha256, holds those bytes and is not read again."""
    verified = {} if verified is None else verified
    wrong: dict[str, str] = {}
    unread = []
    held = base.held()                  # read by the add, and held to the manifest then
    for key, entry in sorted(base.files.items()):
        found = live.listing.get(key)
        if found is None:
            wrong[key] = f"missing: {key}"
        elif found.size != entry.get("bytes"):
            wrong[key] = f"size: {key} is {found.size} bytes, the manifest says {entry.get('bytes')}"
        elif key not in held and verified.get(key) != (found.etag, entry.get("sha256")):
            verified.pop(key, None)
            unread.append(key)

    @contextmanager
    def checking() -> Iterator[Callable[[str], str]]:
        with live.store.reading() as get:
            yield lambda key: md5_hex(base.check(key, get(key)))

    def in_time() -> bool:
        if deadline is not None:
            deadline()
        return True
    answered = set()
    for key, md5, error in in_parallel(unread, checking, min(READERS, len(unread)), more=in_time):
        answered.add(key)
        if isinstance(error, add_to_store.Refused):
            wrong[key] = f"sha256: {error}"
        elif error is not None:
            raise error
        elif md5 == live.etag(key):
            verified[key] = (md5, base.files[key]["sha256"])
    if answered != set(unread):         # never taken as verified without having been read
        raise Transient(f"{len(set(unread) - answered)} base objects were not read back")
    problems = [wrong[key] for key in sorted(wrong)]
    for key in sorted(set(live.listing) - set(base.files) - {MANIFEST_KEY}):
        problems.append(f"unexpected: {key} is under {PREFIX} and not in the live manifest")
    return problems


# What passes have read back, kept for the next ones in verified.json. An entry says that the bytes
# with this MD5 have this sha256, as base_problems found by reading them: true of those bytes for
# good, whichever pass, store or version of this code wrote it down. It is used only while the
# bucket lists the object under that ETag. For an object uploaded in one part the ETag is the MD5
# of its bytes, so the object still holds the bytes that were read, or its ETag would have changed.
# A multipart upload's ETag is no MD5 of its bytes (it ends in "-<parts>"): it never equals the MD5
# of what was read, so such an object is never entered and is read by every pass. What an entry
# cannot show is bytes that rot in the bucket under an unchanged ETag: RECHECKED is for those.


def remembered(store: Store, console: us.Console) -> dict[str, tuple[str, str]]:
    """base_problems' ``verified`` as the last pass left it, less the RECHECKED entries read longest ago.

    It is a cache: when it is missing, damaged, of another schema or cannot be read, it is empty and
    the store is read again. Its sha256 is what tells a damaged one."""
    try:
        data = store.get(VERIFIED_KEY)
        if data is None:
            return {}
        doc = json.loads(data)
        if doc["schema"] != VERIFIED_SCHEMA or doc["sha256"] != sha256_hex(canonical(doc["objects"])):
            raise ValueError("another schema, or not the objects its sha256 names")
        verified = {key: (etag, sha) for key, etag, sha in doc["objects"] if MD5_RE.match(etag)}
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with it, the store is read instead
        console.say(f"verified  {VERIFIED_KEY} is not used, and the store is read again: "
                    f"{us.shown(f'{type(exc).__name__}: {exc}')}")
        return {}
    for key in list(verified)[:RECHECKED]:
        del verified[key]
    return verified


def remember(store: Store, verified: Mapping[str, tuple[str, str]], base: add_to_store.Base,
             console: us.Console) -> None:
    """Keep ``verified`` for the next pass. No condition on the write, since what any pass writes is
    true; a failure is said, and costs the next pass time."""
    objects = [[key, *known] for key, known in verified.items() if key in base.files]
    try:
        store.writes += 1
        store.bucket.put(VERIFIED_KEY, canonical({"schema": VERIFIED_SCHEMA, "objects": objects,
                                                  "sha256": sha256_hex(canonical(objects))}))
    except Exception as exc:  # noqa: BLE001 - never in the way of the publish
        console.say(f"verified  not kept for the next pass: {us.shown(f'{type(exc).__name__}: {exc}')}")
        return
    console.say(f"verified  {len(objects)} of the store's {len(base.files)} objects are read back and kept in "
                f"{VERIFIED_KEY}")


def read_each(store: Store, keys: Iterable[str], check: Callable[[], None] = lambda: None
              ) -> Iterator[tuple[str, bytes | None]]:
    """Each of ``keys`` and its bytes, in the order they come, READERS at a time; whoever uses them checks
    them. ``check`` is called throughout, and raises to stop."""
    def going_on() -> bool:
        check()
        return True
    keys, read = list(dict.fromkeys(keys)), 0
    for key, data, error in in_parallel(keys, store.reading, min(READERS, len(keys)), more=going_on):
        if error is not None:
            raise error
        read += 1
        yield key, data
    if read != len(keys):
        raise Transient(f"{len(keys) - read} objects were not read")


def read_all(store: Store, keys: Iterable[str]) -> dict[str, bytes | None]:
    """read_each's, all of them at once."""
    return dict(read_each(store, keys))


# ---- publishing a version ------------------------------------------------------------------


@dataclass
class Version:
    """One version to publish: what it writes and deletes, its journal files, and the state update."""
    kind: str
    writes: dict[str, bytes]           # every object written, current.json and manifest.json included
    deletes: list[str]                 # objects under articles/v1/ the new manifest no longer lists
    files: dict[str, bytes]            # extra journal files (set/..., skim.md), relative to the version
    record: dict                       # extra fields of version.json
    runs: dict[str, dict] = field(default_factory=dict)  # state.runs entries this version sets


def replaced_keys(live: Live, version: Version) -> list[str]:
    """The existing store objects ``version`` overwrites."""
    return sorted(key for key in version.writes if key in live.listing)


def publish(store: Store, journal: Journal, live: Live, version: Version, console: us.Console, *,
            held: Mapping[str, bytes] | None = None, deadline: Callable[[], None] | None = None,
            lease: Lease | None = None) -> dict:
    """Publish ``version`` over ``live``, journal first and current.json last; returns its record.

    ``held``: bytes of store objects already read (the add's base), not read again. ``deadline``:
    called before each write after the intent, by any thread; it raises to stop before
    current.json. ``lease``: taken with the intent and checked before every write after it (a
    default one if None)."""
    lease = lease or Lease("a publish")
    journal.catch_up(store, version.runs)           # while there is still no intent to take back
    state = journal.state
    n = state["next_version"]
    replaced = {key: live.etag(key) for key in replaced_keys(live, version)}
    held = {**(held or {}), CURRENT_KEY: live.current, MANIFEST_KEY: live.manifest}
    old = [*replaced, *version.deletes]
    read = read_all(store, (key for key in old if key not in held))
    old_bytes = {key: held[key] if key in held else read[key] for key in old}
    for key, data in old_bytes.items():
        if data is None or md5_hex(data) != live.etag(key):
            raise Refused(f"{key} changed while this publish read it")
    new_current = version.writes[CURRENT_KEY]
    record = {"schema": VERSION_SCHEMA, "version": n, "kind": version.kind, "at": now_iso(),
              "previous": state.get("version"), "previous_current_sha256": live.current_sha,
              "current_sha256": sha256_hex(new_current),
              "manifest_sha256": sha256_hex(version.writes[MANIFEST_KEY]),
              "replaced": {key: sha256_hex(old_bytes[key]) for key in sorted(replaced)},
              "written": {key: sha256_hex(data) for key, data in sorted(version.writes.items())},
              "deleted": {key: sha256_hex(old_bytes[key]) for key in sorted(version.deletes)},
              **version.record}
    pending = {"schema": PENDING_SCHEMA, "version": n, "record": record, "runs": version.runs,
               "base_current_sha256": live.current_sha, "new_current_sha256": record["current_sha256"],
               "writes": {key: {"old_md5": replaced.get(key), "new_md5": md5_hex(data)}
                          for key, data in sorted(version.writes.items())},
               "deletes": {key: live.etag(key) for key in sorted(version.deletes)}}
    # 1. The intent, which also holds off a second publisher: it must not exist. Its lease is held
    #    from here to the end.
    lease.take(store, journal, pending, new=True)
    # It holds off every other publisher from now on, and one that finished just before it may have
    # taken this version number: looked at again, before anything of that number is touched.
    try:
        journal.catch_up(store, version.runs)
        if store.get(CURRENT_KEY) != live.current:
            raise Refused(OVERTAKEN)
    except BaseException:
        # Deleted while the lease is still looked at: once it has passed, pending.json may be another's.
        try:
            store.delete(PENDING_KEY)
            journal.pending = None
        finally:
            lease.release(end=False)
        raise
    try:
        # A publisher that began and ended since this one read the journal may have published this very
        # version number: looked at before any file of that number is touched.
        raw = store.get(STATE_KEY)
        if (None if raw is None else md5_hex(raw)) != journal.state_etag:
            store.delete(PENDING_KEY)
            journal.pending = None
            raise Refused(f"{STATE_KEY} changed after this publish read it (another publisher?); this one stopped "
                          "before it wrote anything: run it again")
        return write_version(store, journal, live, version, console, n, record, old_bytes, replaced,
                             deadline or (lambda: None), lease)
    except LeaseLost:
        lease.release(end=False)
        raise
    except BaseException:
        lease.release()
        raise


def write_version(store: Store, journal: Journal, live: Live, version: Version, console: us.Console, n: int,
                  record: dict, old_bytes: Mapping[str, bytes], replaced: Mapping[str, str],
                  check: Callable[[], None], lease: Lease) -> dict:
    """publish(), after the intent."""
    prefix = version_dir(n)
    # What an earlier attempt at this number left (recover keeps an undone attempt's journal files
    # until now, for a rollback's copies): cleared first, version.json first and alone.
    leftovers = sorted(store.list(prefix), key=lambda key: (key != prefix + "version.json", key))
    for some in (leftovers[:1], leftovers[1:]):
        write_together(store, lease, check, [(key, None, None) for key in some])
    if leftovers:
        console.say(f"journal   cleared the {len(leftovers)} files an undone attempt at version {n} left")
    # 2. The journal, before the store is touched: whatever happens next can be undone from it.
    #    No reader or tool looks at these files until version.json, last, says they are there.
    journal_files = ([(f"{prefix}replaced/{key}", data, None) for key, data in sorted(old_bytes.items())]
                     + [(f"{prefix}written/{key}", data, None) for key, data in sorted(version.writes.items())]
                     + [(prefix + rel, data, None) for rel, data in sorted(version.files.items())])
    write_together(store, lease, check, journal_files)
    said = [(prefix + "version.json", canonical(record), None)]
    # A marked revision given again, or a rollback past one, can leave current.json as it is and still write
    # objects. The container's older pass then takes version.json alone as proof that they are there too
    # (reached_current), so it comes after them.
    last = (version.writes[CURRENT_KEY] == live.current
            and version.writes.keys() > {CURRENT_KEY, MANIFEST_KEY})
    if not last:
        write_together(store, lease, check, said)
    console.say(f"journal   version {n} at {prefix}")
    # 3. The store, upload_store's order: nothing before what it refers to, current.json last. Those
    #    of one rank (the articles, then the index shards, then manifest.json) do not refer to each
    #    other, and are written together.
    for _rank, keys in groupby(sorted((k for k in version.writes if k != CURRENT_KEY), key=us.upload_rank),
                               key=lambda key: us.upload_rank(key)[0]):
        write_together(store, lease, check, [(key, version.writes[key], replaced.get(key)) for key in keys],
                       lambda key: console.say(f"put       {key}  ok"))
    if last:
        write_together(store, lease, check, said)
    # 4. Nothing else moved: the store is exactly the plan but for current.json.
    listing = store.list(PREFIX)
    target = set(json.loads(version.writes[MANIFEST_KEY])["files"]) | {MANIFEST_KEY}
    wrong = []
    for key in sorted(target | set(listing)):
        if key == CURRENT_KEY or key in version.deletes:
            want = live.etag(key)             # not written yet: still the object read
        elif key in version.writes:
            want = md5_hex(version.writes[key])
        elif key in target and key in live.listing:
            want = live.etag(key)             # untouched
        else:
            want = None                       # in the listing and in no plan: another writer's
        have = listing.get(key)
        if want is None or have is None or have.etag != want:
            wrong.append(key)
    if wrong:
        raise Refused(f"the store changed under this publish before current.json ({', '.join(wrong[:5])}); "
                      "current.json was not written and " + what_undoes(store, journal))
    # 5. current.json, only if it is still the one this publish started from.
    check()
    store.put(CURRENT_KEY, version.writes[CURRENT_KEY], expect=live.etag(CURRENT_KEY))
    console.say(f"put       {CURRENT_KEY}  ok: version {n} is published")
    return finish(store, journal, console, lease)


def what_undoes(store: Store, journal: Journal) -> str:
    """For a publish stopped by its check before current.json: what undoes what it wrote. Its own
    intent, if pending.json is still the one it last wrote; if not, another tool took it over (its
    lease was broken: recover --force, clocks apart, a request landing late) and no pass will."""
    data = store.get(PENDING_KEY)
    if data is not None and md5_hex(data) == journal.pending_etag:
        return "the next pass undoes this one"
    latest = Journal.read(store).state.get("version")
    latest = "<the live version>" if latest is None else latest
    whose = "gone" if data is None else "no longer this publish's"
    return (f"{PENDING_KEY} is {whose}: another tool took this "
            "publish over, and no pass undoes what it wrote after that. Every pass refuses until the store is "
            f"repaired: auto_publish.py rollback --to {latest} --execute (the live version)")


def repair_hint(journal: Journal, live: Live) -> str:
    """The repair for objects a publish whose lease was broken left under the live current.json."""
    state = journal.state
    n = state.get("version") if state.get("current_sha256") == live.current_sha else None
    n = "<the live version>" if n is None else n
    return (f". If no upload is under way, a publish whose lease was broken may have left objects behind: "
            f"auto_publish.py rollback --to {n} --execute repairs that")


def finish(store: Store, journal: Journal, console: us.Console, lease: Lease) -> dict:
    """After current.json: read back, delete, record, and remove the intent. Safe to run again.
    ``lease`` is held, and checked between reads too (a stamping publish reads back every article)."""
    pending = journal.pending
    assert pending is not None
    record = pending["record"]
    for key, data in read_each(store, record["written"], lease.check):
        if data is None or sha256_hex(data) != record["written"][key]:
            raise us.Mismatch(f"{key} does not read back as version {record['version']} wrote it (another writer "
                              "wrote over it: read `auto_publish.py status`, then `recover --abandon`)")
    # What a finish before this one deleted is gone already: one stopped again and again still gets there.
    left = sorted(record["deleted"].keys() & store.list(PREFIX).keys(), key=us.delete_rank) if record["deleted"] else []
    for _rank, keys in groupby(left, key=lambda key: us.delete_rank(key)[0]):
        write_together(store, lease, lambda: None, [(key, None, None) for key in keys],
                       lambda key: console.say(f"delete    {key}  ok"))
    target = set(json.loads(store.get(MANIFEST_KEY) or b'{"files":{}}')["files"]) | {MANIFEST_KEY}
    extra = sorted(set(store.list(PREFIX)) - target)
    if extra:
        raise us.Mismatch(f"version {record['version']} is published, but {PREFIX} holds objects its manifest "
                          f"does not list: {', '.join(extra[:5])}")
    journal.catch_up(store)
    state = journal.state
    state["version"] = record["version"]
    state["next_version"] = max(state["next_version"], record["version"] + 1)
    state["current_sha256"] = record["current_sha256"]
    # Listed once, though a publisher was killed after it saved this and before it deleted the intent.
    state["versions"] = [v for v in state["versions"] if v["version"] != record["version"]]
    state["versions"].append({key: record[key] for key in ("version", "kind", "at", "current_sha256",
                                                           "manifest_sha256") }
                             | {key: record[key] for key in ("run", "set_id", "restores") if key in record})
    state["base_version"] = lineage(state["versions"])[0]["version"]       # a rollback may go back past a base
    for run, entry in pending.get("runs", {}).items():
        state["runs"][run] = entry
        state.get("failures", {}).pop(run, None)
    journal.save(store)
    store.delete(PENDING_KEY)
    journal.pending = None
    lease.release(end=False)
    return record


def reached_current(store: Store, live: Live, pending: Mapping) -> bool:
    """Whether the publish of ``pending`` got as far as its current.json. One that leaves current.json as it is
    (a rollback to the live version, a marked revision given again) finds it there from the start: that one
    counts once its version.json and every object it writes are there."""
    if live.current_sha != pending["new_current_sha256"]:
        return False
    return (pending["new_current_sha256"] != pending["base_current_sha256"]
            or (all(key in live.listing and live.etag(key) == write["new_md5"]
                    for key, write in pending["writes"].items())
                and store.get(version_dir(pending["version"]) + "version.json") == canonical(pending["record"])))


def recover(store: Store, journal: Journal, live: Live, console: us.Console, lease: Lease, *,
            force: bool = False) -> str:
    """An unfinished publish: finished when its current.json is live, undone when the old one is.

    Refused (Leased) while its lease is current, unless ``force``; otherwise this takes the lease
    over first, so that its publisher, if it still runs, stops at its next renewal."""
    assert journal.pending is not None
    refuse_leased(journal.pending, force, console)
    lease.take(store, journal, journal.pending, new=False)
    try:
        how = recover_held(store, journal, live, console, lease)
    except LeaseLost:
        lease.release(end=False)
        raise
    except BaseException:
        lease.release()
        raise
    lease.release(end=False)
    return how


def wrote_nothing(journal: Journal, live: Live) -> bool:
    """Whether pending.json is an intent publish() backed out of (OVERTAKEN) and could not delete:
    another publisher's version has its number and is live, and no object of the store is its own."""
    pending = journal.pending
    return (any(v["version"] == pending["version"] for v in journal.state["versions"])
            and journal.state["current_sha256"] == live.current_sha
            and not any(key in live.listing and live.etag(key) == write["new_md5"] != write["old_md5"]
                        for key, write in pending["writes"].items()))


def recover_held(store: Store, journal: Journal, live: Live, console: us.Console, lease: Lease) -> str:
    pending = journal.pending
    assert pending is not None
    n = pending["version"]
    if reached_current(store, live, pending):
        finish(store, journal, console, lease)
        console.say(f"recover   version {n}'s current.json was live: the publish is finished")
        return "finished"
    if wrote_nothing(journal, live):
        store.delete(PENDING_KEY)
        journal.pending = None
        console.say(f"recover   another publisher published version {n} first, and this one wrote nothing: "
                    f"{PENDING_KEY} deleted")
        return "undone"
    if live.current_sha != pending["base_current_sha256"]:
        raise Refused(f"{PENDING_KEY} names version {n}, and current.json is neither the version it replaced nor "
                      "the one it wrote: another writer published. Read `auto_publish.py status` and decide by hand")
    record = pending["record"]
    for key, write in sorted(pending["writes"].items(), key=lambda item: us.delete_rank(item[0])):
        if key == CURRENT_KEY:
            continue
        have = live.listing.get(key)
        if have is None or have.etag == write["old_md5"]:
            continue
        if have.etag != write["new_md5"]:
            raise Refused(f"{key} is neither what version {n} found nor what it wrote: another writer. "
                          "Decide by hand")
        if write["old_md5"] is None:
            store.delete(key)
            console.say(f"undo      delete {key}")
        else:
            data = store.get(f"{version_dir(n)}replaced/{key}")
            if data is None or sha256_hex(data) != record["replaced"][key]:
                raise Refused(f"the journal has no copy of {key} as version {n} found it")
            store.put(key, data, expect=write["new_md5"])
            console.say(f"undo      put back {key}")
    # Its number is the next publish's again. Its journal files stay until that publish clears
    # them first, so a rollback can still find every copy it replaced.
    if any(v["version"] == n for v in journal.state["versions"]):
        raise Refused(f"version {n} is both unfinished and published in {STATE_KEY}; decide by hand")
    left = store.list(version_dir(n))
    journal.state["next_version"] = max(journal.state["next_version"], n)
    if record.get("kind") == "add":           # so that the next pass tries the other done runs first
        for run in pending.get("runs", {}):
            count_failure(journal, run, f"its publish, as version {n}, stopped before current.json and was undone "
                          "(the pass ran out of time, or was killed: its log says)", unpublished=True)
    journal.save(store)
    store.delete(PENDING_KEY)
    journal.pending = None
    console.say(f"recover   version {n} never reached current.json: every object it wrote is undone; its "
                f"{len(left)} journal files stay until the next publish takes number {n}")
    return "undone"


def adopt(store: Store, journal: Journal, live: Live, console: us.Console) -> dict:
    """The live store as a new base version: the first pass's, or after someone else published."""
    # The journal is read before the store, so a publish that ran between the two looks like someone
    # else's store. pending.json is looked at first: a publisher saves state.json before deleting it.
    if store.get(PENDING_KEY) is not None:
        raise Refused(OVERTAKEN)
    journal.catch_up(store)
    data = {CURRENT_KEY: live.current, MANIFEST_KEY: live.manifest}
    version = Version("base", writes=data, deletes=[], files={}, record={})
    n = journal.state["next_version"]
    prefix = version_dir(n)
    earlier = parse(store.get(prefix + "version.json"), prefix + "version.json")
    if earlier is not None and earlier.get("kind") == "base" and earlier.get("current_sha256") == live.current_sha:
        # A base whose journal landed and whose state did not (a pass stopped between the two).
        finish_base(store, journal, earlier)
        return earlier
    # Otherwise what is there is no version (the state's next number is never a published one):
    # an undone attempt's files, or a base adopted over another store; cleared, version.json first.
    for key in sorted(store.list(prefix), key=lambda key: (not key.endswith("/version.json"), key)):
        store.delete(key)
    record = {"schema": VERSION_SCHEMA, "version": n, "kind": "base", "at": now_iso(),
              "previous": journal.state.get("version"), "previous_current_sha256": journal.state.get("current_sha256"),
              "current_sha256": live.current_sha, "manifest_sha256": sha256_hex(live.manifest),
              "replaced": {}, "written": {key: sha256_hex(value) for key, value in sorted(data.items())},
              "deleted": {}, "campaign": (parse(live.current, CURRENT_KEY) or {}).get("campaign")}
    for key, value in sorted(version.writes.items()):
        store.put(f"{prefix}written/{key}", value, expect=None)
    store.put(prefix + "version.json", canonical(record), expect=None)
    finish_base(store, journal, record)
    console.say(f"base      version {n}: the live store ({record['campaign']}, current.json {live.current_sha[:12]}) "
                "is the base later versions add to")
    return record


def finish_base(store: Store, journal: Journal, record: dict) -> None:
    state = journal.state
    state["version"] = state["base_version"] = record["version"]
    state["next_version"] = record["version"] + 1
    state["current_sha256"] = record["current_sha256"]
    state["versions"].append({key: record[key] for key in ("version", "kind", "at", "current_sha256",
                                                           "manifest_sha256")})
    journal.save(store)
    journal.pending = None


# ---- enrolled runs, and one set ------------------------------------------------------------


def enrolled(store: Store) -> dict[str, str]:
    """Every enrolled run and the wave that enrolled it."""
    out: dict[str, str] = {}
    for key in sorted(store.list(RUNS_PREFIX)):
        doc = parse(store.get(key), key)
        if not doc or doc.get("schema") != RUNS_SCHEMA or not WAVE_RE.match(str(doc.get("wave"))) \
                or key != f"{RUNS_PREFIX}{doc['wave']}.json" or not isinstance(doc.get("runs"), list):
            raise Refused(f"{key} is not a {RUNS_SCHEMA} enrollment named for its wave")
        for run in doc["runs"]:
            if not isinstance(run, str) or not RUN_RE.match(run):
                raise Refused(f"{key} names {str(run)[:80]!r}, which is not a run id")
            out.setdefault(run, doc["wave"])
        if len(out) > MAX_RUNS:
            raise Refused(f"more than {MAX_RUNS} runs are enrolled")
    return out


def enrollment(wave: str, runs: Sequence[str]) -> bytes:
    if not WAVE_RE.match(wave):
        raise Refused(f"--wave-id {wave!r} is not a wave id (letters, digits and ._-, at most 64)")
    bad = [run for run in runs if not RUN_RE.match(run)]
    if bad or not runs:
        raise Refused(f"not run ids: {', '.join(bad[:5])}" if bad else "no run to enroll")
    return canonical({"schema": RUNS_SCHEMA, "wave": wave, "runs": sorted(set(runs))})


def grows(existing: bytes | None, data: bytes, where: str) -> None:
    """An enrollment only grows: the wave's existing one (None: there is none) names no run ``data`` leaves out."""
    if existing is None:
        return
    old, new = parse(existing, where), json.loads(data)
    if not old or old.get("schema") != RUNS_SCHEMA or old.get("wave") != new["wave"] \
            or not isinstance(old.get("runs"), list):
        raise Refused(f"{where} is not this wave's {RUNS_SCHEMA} enrollment")
    left_out = sorted(set(map(str, old["runs"])) - set(new["runs"]))
    if left_out:
        raise Refused(f"{where} enrolls runs this command leaves out ({', '.join(left_out[:5])}); an enrollment "
                      "only grows")


def look_up(settings: Settings, journal: Journal, todo: Sequence[str], clock: Clock, *,
            enough: int | None) -> tuple[list[str], list[str], list[str]]:
    """Which runs of ``todo`` are worth fetching: (to fetch, not done, not answered for).

    Asks the claims API about LOOKUPS runs at a time, and only leaves out a run whose package is an
    extraction package not done yet: whatever else it answers, an error included, fetch_candidate
    then judges as it always has. It stops at ``enough`` done runs that did not fail last pass, or
    when LOOKUP_SHARE of the pass's time is spent. Runs are asked about in order of run id, from
    the one after ``looked_to`` in state.json (where the last pass that ran out of time got to), so
    each is reached however many are waiting. To fetch: in order of failed passes, those the API
    answered for first, then run id."""
    import contrib_transport  # noqa: PLC0415

    failures = journal.state.get("failures", {})
    after = journal.state.get("looked_to") or ""
    asked: list[str] = []
    done: list[str] = []
    not_done: list[str] = []
    unclear: list[str] = []

    def in_time() -> bool:                # half as long once there is a set to publish
        share = LOOKUP_SHARE / 2 if any(run not in failures for run in list(done)) else LOOKUP_SHARE
        return clock.spent() < share * clock.budget

    def in_turn() -> Iterator[str]:
        for run in sorted(todo, key=lambda run: (run <= after, run)):
            if not in_time():
                return
            asked.append(run)
            yield run

    def ask(run: str) -> bool:
        view = contrib_transport.call(settings.base_url, f"/api/packages/{run}/claims", settings.token)
        package = view.get("package") if isinstance(view.get("package"), dict) else {}
        return package.get("mode") != "extract" or package.get("state") == "done"

    def more() -> bool:
        return in_time() and (enough is None or sum(run not in failures for run in done) < enough)
    for run, is_done, error in in_parallel(in_turn(), lambda: nullcontext(ask), min(LOOKUPS, len(todo)),
                                           more=more, grace=LOOKUP_GRACE_SECONDS):
        (unclear if error is not None else done if is_done else not_done).append(run)
    fetch = sorted(done + unclear, key=lambda run: (failures.get(run, {}).get("count", 0), run in unclear, run))
    left = sorted(set(todo) - set(fetch) - set(not_done))
    # Where the next pass goes on from, when time, not enough done runs, stopped this one: after the
    # last run asked about or, so that a done run this pass has no time to publish is the next
    # one's first question, just before the first done run found.
    if left and asked and not in_time():
        found = [n for n, run in enumerate(asked) if run in done and run not in failures]
        if not found or found[0] > 0:
            journal.state["looked_to"] = asked[found[0] - 1 if found else -1]
    return fetch, sorted(not_done), left


@dataclass
class Candidate:
    run: str
    record: dict                 # collect_one's record (skim popped)
    set_dir: Path
    universe: bytes              # the package's universe.json, as it is
    skim: str


def fetch_candidate(base_url: str, token: str, run: str, scratch: Path) -> Candidate | None:
    """The run's set as collect_statement_sets.collect_one fetches and verifies it; None if not done.

    Raises collect.Refused for a package whose set will never be published as it stands, and
    Transient for anything the network did."""
    import collect_statement_sets as collect  # noqa: PLC0415
    import contrib_transport  # noqa: PLC0415
    import submission_transport as transport  # noqa: PLC0415

    universes: list[bytes] = []
    try:
        record = collect.collect_one(base_url, token, run, scratch, None, {},
                                     on_package=lambda d: universes.append((d / "universe.json").read_bytes()))
    except contrib_transport.Refusal as exc:
        if exc.status in (404, 422):
            raise collect.Refused(f"the claims API: {exc}") from None
        raise Transient(f"the claims API: {exc}") from None
    except (transport.TransportError, contrib_transport.TransportError, OSError) as exc:
        raise Transient(f"{type(exc).__name__}: {exc}") from None
    if record is None:
        return None
    skim = collect.skim_document([record.pop("skim")])
    return Candidate(run, record, scratch / record["set_dir"], universes[0], skim)


def universe_problem(candidate: Candidate, base: add_to_store.Base) -> str | None:
    """Why the set's package names another universe than the store's, or None."""
    with tempfile.TemporaryDirectory(prefix="wikilean-universe-") as scratch:
        path = Path(scratch) / "universe.json"
        path.write_bytes(candidate.universe)
        try:
            universe, _ = bs.read_tagging_universe(path)
        except bs.ArticlesError as exc:
            return f"its package's universe.json is not one: {exc}"
    live = base.current["universe"]["sha256"]
    if universe["sha256"] != live:
        return f"its package names universe {universe['sha256']}, and the store's is {live}"
    if canonical(universe) != base.get(f"{PREFIX}universes/{live}.json"):
        return f"its package's universe.json is not the store's universe {live}, though it names its sha256"
    return None


def set_files(set_dir: Path) -> dict[str, bytes]:
    return {p.relative_to(set_dir).as_posix(): p.read_bytes() for p in sorted(set_dir.rglob("*")) if p.is_file()}


def add_version(live: Live, base: add_to_store.Base, candidate: Candidate) -> Version:
    """The version adding one candidate's set: built, checked, and its journal files."""
    added = add_to_store.add(base, [candidate.set_dir])
    if not added.sets[0]["pageids"]:        # the store would list a set no page of it names
        raise add_to_store.Refused("no article of it has a formal_math statement: there is no page to publish")
    problems = add_to_store.check_add(base, [candidate.set_dir], added.objects)
    if problems:
        raise Refused("the add does not check: " + "; ".join(problems[:5]))
    record = candidate.record
    files = {f"set/{rel}": data for rel, data in set_files(candidate.set_dir).items()}
    files["set/universe.json"] = candidate.universe
    files["skim.md"] = candidate.skim.encode("utf-8")
    described = added.sets[0]
    fields = {"run": candidate.run, "set_id": record["set_id"], "seal_sha256": record["seal_sha256"],
              "submission_id": record["submission_id"], "body_sha256": record["body_sha256"],
              "claim_id": record["claim_id"], "agent_id": record["agent_id"], "owner_id": record["owner_id"],
              "statements": record["statements"], "pageids": described["pageids"], "titles": described["titles"],
              "stamped": len(added.stamped)}
    runs = {candidate.run: {"state": "published", "set_id": record["set_id"], "submission_id": record["submission_id"],
                            "at": now_iso(), "pageids": described["pageids"]}}
    return Version("add", writes=added.objects, deletes=[], files=files, record=fields, runs=runs)


# ---- the pass ------------------------------------------------------------------------------


@dataclass
class Settings:
    token: str
    base_url: str
    bucket: str
    endpoint: us.Endpoint
    credentials: us.Credentials
    budget: float
    # The most existing objects a publish may replace (the container's); None for no limit (the Mac's).
    max_replaced: int | None = None
    # The most sets one pass handles.
    sets: int = 1


def settings_from(environ: Mapping[str, str], endpoint: str | None) -> Settings:
    """The container's settings, from its environment; Misconfigured naming what is missing."""
    missing = [name for name in (TOKEN_VAR, BASE_URL_VAR, *us.CREDENTIAL_VARS) if not environ.get(name, "").strip()]
    if endpoint is None and not environ.get(ACCOUNT_VAR, "").strip():
        missing.append(ACCOUNT_VAR)
    if missing:
        raise Misconfigured(f"{', '.join(missing)} not set")
    try:
        credentials = us.load_credentials(None, environ)
        where = us.loopback_endpoint(endpoint) if endpoint else us.r2_endpoint(environ[ACCOUNT_VAR].strip())
    except us.Refused as exc:
        raise Misconfigured(str(exc)) from None
    bucket = environ.get(BUCKET_VAR, "").strip() or DEFAULT_BUCKET
    if not us.BUCKET_RE.match(bucket):
        raise Misconfigured(f"{BUCKET_VAR} is not a bucket name")
    budget = environ.get(BUDGET_VAR, "").strip() or str(DEFAULT_BUDGET)
    if not budget.isdigit() or not 60 <= int(budget) <= 140:
        raise Misconfigured(f"{BUDGET_VAR} must be a whole number of seconds from 60 to 140")
    max_replaced = environ.get(MAX_REPLACED_VAR, "").strip() or str(DEFAULT_MAX_REPLACED)
    if not max_replaced.isdigit() or not 1 <= int(max_replaced) <= 99:
        raise Misconfigured(f"{MAX_REPLACED_VAR} must be a whole number from 1 to 99")
    return Settings(environ[TOKEN_VAR].strip(), environ[BASE_URL_VAR].strip(), bucket, where, credentials,
                    float(budget), int(max_replaced), SETS_PER_PASS)


class Clock:
    def __init__(self, budget: float, monotonic: Callable[[], float] = time.monotonic):
        self.monotonic, self.started, self.budget = monotonic, monotonic(), budget

    def spent(self) -> float:
        return self.monotonic() - self.started

    def left(self) -> float:
        return self.budget - self.spent()

    def check(self) -> None:
        if self.left() < WRITE_RESERVE_SECONDS:
            raise OutOfTime(f"the pass has spent its time budget ({self.budget:.0f} s) before writing; "
                            "nothing was published, and the next pass goes on from what this one checked")

    def check_writing(self) -> None:
        """Between writes: too little time left stops the publish before current.json."""
        if self.left() < WRITE_STOP_SECONDS:
            raise Transient(f"the pass is short of time ({self.left():.0f} s of {self.budget:.0f} s left) while "
                            "writing; it stopped before current.json, and the next pass undoes what it wrote")


def run_pass(store: Store, settings: Settings, console: us.Console, clock: Clock, *,
             execute: bool = True, every: bool = False, lease: Lease | None = None, force: bool = False,
             only: str | None = None) -> dict:
    """One pass (the module docstring). With execute False it writes nothing and, with every,
    judges every done run against the live store rather than stopping at the first (plan).

    ``lease``: this pass's, for its publish or its recover. An unfinished publish whose lease is
    current is refused (Leased) unless ``force``. ``only``: the one run to try (the Mac's publish
    --run).

    With several runs waiting it first asks which are done (look_up), then handles at most
    ``settings.sets`` of them one after another, each on the store as the one before left it: it
    is listed again and checked again (base_problems) before each. It starts none without the time
    to write it.

    A run whose fetch fails (the claims API or the accepted body answering otherwise than it
    should), or whose publish was undone (recover_held), keeps a count of consecutive failed
    passes in state.json; done runs are tried in order of that count, then run id, so a run that
    keeps failing is tried after the others. A pass in
    which one failed and no set was handled exits 3, naming each."""
    import collect_statement_sets as collect  # noqa: PLC0415

    lease = lease or Lease("a publish pass")
    journal = Journal.read(store)
    live = read_live(store)
    if journal.pending is not None:
        if not execute:
            end = lease_end(journal.pending)
            return {"outcome": "pending", "version": journal.pending["version"],
                    "lease_until": iso_at(end) if end is not None else None}
        return {"outcome": "recovered", "how": recover(store, journal, live, console, lease, force=force)}
    if not consistent(live):
        raise Refused("the live manifest.json does not list the live current.json: a publish is under way "
                      "(upload_store.py?) or stopped half-way; nothing was written" + repair_hint(journal, live))
    state = journal.state
    if state["current_sha256"] != live.current_sha:
        if not execute:
            console.say("base      the live store is not the journal's latest version; a pass would take it as "
                        "a new base first")
        else:
            adopt(store, journal, live, console)
    runs = enrolled(store)
    failures = state.get("failures", {})
    todo = sorted((run for run in runs if run not in state["runs"]),
                  key=lambda run: (failures.get(run, {}).get("count", 0), run))
    console.say(f"runs      {len(runs)} enrolled, {len(todo)} not yet published, refused or in conflict")
    if only is not None:
        if only not in todo:
            raise Refused(f"--run {only} is not an enrolled run the journal has not yet published, refused or "
                          "found in conflict (see `status`)")
        todo = [only]
    results, failed, left = [], [], []
    if len(todo) > 1:
        if execute:
            clock.check()
        before = json.dumps(state, sort_keys=True)
        todo, not_done, left = look_up(settings, journal, todo, clock, enough=settings.sets if execute else None)
        for run in not_done:
            state.get("failures", {}).pop(run, None)
            if not execute:
                console.say(f"not done  {run}")
        console.say(f"asked     {len(not_done)} not done, {len(todo)} to fetch, {len(left)} left for a later pass")
        if execute and json.dumps(state, sort_keys=True) != before:
            journal.save(store)
    failed_before = set(state.get("failures", {}))
    verified: dict[str, tuple[str, str]] | None = None
    stale = False                         # a set was published since ``live`` was read
    for run in todo:
        if execute:
            # A run that failed last pass is not tried once a set is handled: its fetch may hang.
            if len(results) >= settings.sets or (results and run in failed_before):
                break
            try:
                clock.check()
            except OutOfTime as exc:
                if results:
                    break
                if failed:
                    raise Transient(f"{exc}; fetching these runs failed this pass: "
                                    + "; ".join(f"{f['run']} ({f['failures']} in a row)" for f in failed)) from None
                raise
        with tempfile.TemporaryDirectory(prefix="wikilean-autopub-") as scratch:
            try:
                candidate = fetch_candidate(settings.base_url, settings.token, run, Path(scratch))
            except collect.Refused as exc:
                results.append(settle(store, journal, run, "refused", str(exc), console, execute))
                continue
            except Transient as exc:
                failed.append(fail(store, journal, run, str(exc), console, execute))
                continue
            cleared(store, journal, run, execute)
            if candidate is None:
                if not execute:
                    console.say(f"not done  {run}")
                continue
            if stale:
                live = read_live(store)
                if not consistent(live) or state["current_sha256"] != live.current_sha:
                    raise Refused("the live store is no longer the version this pass published: another writer; "
                                  "nothing more was written")
                stale = False
            base = live.base()
            problem = universe_problem(candidate, base)
            if problem:
                results.append(settle(store, journal, run, "refused", problem, console, execute))
                continue
            try:
                version = add_version(live, base, candidate)
            except add_to_store.BaseRefused as exc:
                raise Refused(f"the live store is not as an add needs it: {exc}") from None
            except add_to_store.Conflict as exc:
                results.append(settle(store, journal, run, "conflict", str(exc), console, execute))
                continue
            except add_to_store.Refused as exc:
                results.append(settle(store, journal, run, "refused", str(exc), console, execute))
                continue
            describe(version, console)
            replaces = len(replaced_keys(live, version))
            limit = settings.max_replaced
            # The container (a limit) never publishes the first set onto a store with none, which
            # stamps every existing article, whatever its size; the limit is a second guard.
            if version.record.get("stamped"):
                first = (f"it is the first set onto a store with none, and stamps {version.record['stamped']} existing "
                         f"articles checked ({replaces} existing objects replaced). The first publish runs from the "
                         "Mac: auto_publish.py publish")
                if execute and limit is not None:
                    raise FirstPublish(f"{run}: {first}; nothing was written and the run is not settled")
                console.say(f"first     {run}: {first}")
            elif replaces > (limit if limit is not None else DEFAULT_MAX_REPLACED):
                too_many = (f"it replaces {replaces} existing store objects, more than the container's "
                            f"{limit if limit is not None else DEFAULT_MAX_REPLACED} ({MAX_REPLACED_VAR})")
                if execute and limit is not None:
                    raise ReplaceLimit(f"{run}: {too_many}; nothing was written and the run is not settled. Publish "
                                       f"it from the Mac (auto_publish.py publish --run {run}), or raise the limit")
                console.say(f"limit     {run}: {too_many}; the container would not publish it, the Mac's publish "
                            "would")
            first = verified is None               # of this pass's sets
            if first:
                verified = remembered(store, console)
            try:
                try:
                    problems = base_problems(live, base, clock.check if execute else None, verified)
                finally:
                    # Whatever stopped it, the next pass goes on from here. Only for the first set:
                    # what the later ones read is the few objects the pass itself wrote.
                    if first and execute:
                        remember(store, verified, base, console)
                if execute and not problems:       # a wrong store is said, whatever the time
                    clock.check()
            except OutOfTime:
                if results:
                    break
                raise
            if problems:
                raise Refused("the live store is not its manifest: " + "; ".join(problems[:5])
                              + repair_hint(journal, live))
            if not execute:
                results.append({"outcome": "would_publish", "run": run, "set_id": version.record["set_id"],
                                "pageids": version.record["pageids"], "replaces": replaces})
                if every:
                    continue
                return results[-1]
            started, writes = time.monotonic(), store.writes
            try:
                record = publish(store, journal, live, version, console, held=base.held(),
                                 deadline=clock.check_writing, lease=lease)
            finally:
                console.say(f"written   {store.writes - writes} writes in {time.monotonic() - started:.1f} s")
            stale = True
            results.append({"outcome": "published", "run": run, "set_id": record["set_id"], "version": record["version"],
                            "pageids": record["pageids"], "replaced": replaces,
                            "write_seconds": round(time.monotonic() - started, 1)})
    if not execute and every:
        return {"outcome": "plan", "runs": results, "failed": failed}
    if results:
        published = [result for result in results if result["outcome"] == "published"]
        said = {"failed": failed} if failed or published else {}
        # One set handled is said as it always was; several, as a list.
        return {**results[0], **said} if len(results) == 1 else {
            "outcome": "published" if published else results[-1]["outcome"], "sets": results, **said}
    if failed and execute:
        raise Transient("no set was published, and fetching these runs failed (each is counted, and the next "
                        "pass asks again): " + "; ".join(f"{f['run']} ({f['failures']} in a row)" for f in failed))
    return {"outcome": "idle", **({"failed": failed} if failed else {}), **({"not_asked": len(left)} if left else {})}


def settle(store: Store, journal: Journal, run: str, state: str, reason: str, console: us.Console,
           execute: bool) -> dict:
    """A run that will not be published as it stands: refused, or in conflict for the maintainer."""
    console.say(f"{state:<9} {run}: {us.shown(reason, 600)}")
    if execute:
        journal.state.get("failures", {}).pop(run, None)
        journal.state["runs"][run] = {"state": state, "reason": reason[:2000], "at": now_iso()}
        journal.save(store)
    return {"outcome": state, "run": run, "reason": reason[:500]}


def fail(store: Store, journal: Journal, run: str, reason: str, console: us.Console, execute: bool) -> dict:
    """A run whose fetch failed this pass: its count of consecutive failed passes goes up by one."""
    count = count_failure(journal, run, reason)
    console.say(f"failed    {run}: {us.shown(reason, 600)} ({count} pass(es) in a row; the pass goes on to the next run)")
    if execute:
        journal.save(store)
    return {"run": run, "failures": count, "reason": reason[:500]}


def count_failure(journal: Journal, run: str, reason: str, **more: object) -> int:
    """One more failed pass of ``run`` in the state (not saved here): done runs are tried in order of it."""
    failures = journal.state.setdefault("failures", {})
    before = failures.get(run, {})
    count = before.get("count", 0) + 1
    kept = {"unpublished": True} if before.get("unpublished") else {}    # until it is published (cleared)
    failures[run] = {"count": count, "reason": reason[:2000], "at": now_iso(), **kept, **more}
    return count


def cleared(store: Store, journal: Journal, run: str, execute: bool) -> None:
    """A run fetched without failing: its count of failed passes, if any, is reset. One whose publish
    was undone (``unpublished``) failed after its fetch, and keeps its count until it is published."""
    failure = journal.state.get("failures", {}).get(run)
    if execute and failure is not None and not failure.get("unpublished"):
        del journal.state["failures"][run]
        journal.save(store)


def describe(version: Version, console: us.Console) -> None:
    record = version.record
    new = sorted(key for key in version.writes if key.startswith(PREFIX + "articles/"))
    console.say(f"set       {record.get('run')}: {record.get('set_id')}, {record.get('statements')} statements, "
                f"page(s) {', '.join(map(str, record.get('pageids', [])))} ({'; '.join(record.get('titles', []))})")
    console.say(f"plan      {len(version.writes)} objects written ({len(new)} articles, "
                f"{record.get('stamped', 0)} of them existing articles stamped checked), current.json last")


# ---- the operator's tools ------------------------------------------------------------------


def live_versions(store: Store, journal: Journal) -> dict[int, dict]:
    records = version_records(store)
    return {n: r for n, r in records.items() if any(v["version"] == n for v in journal.state["versions"])}


def sets_of(current: bytes) -> dict[str, str]:
    """The sets a current.json names: set_id -> SEAL.json's sha256 (a store of one names it as record_set)."""
    view = parse(current, CURRENT_KEY)
    return {e["set_id"]: e["seal_sha256"] for e in view.get("record_sets") or [view["record_set"]]}


def newest(versions: Iterable[dict], kind: str, set_ids: Iterable[str]) -> dict[str, dict]:
    """run -> its newest version of ``kind`` ("add" or "locate"), as state.json lists it, among those that
    put in one of ``set_ids``. A set dropped or rolled back, then published again, has several."""
    return {v["run"]: v for v in versions if v["kind"] == kind and v["set_id"] in set_ids}


def lineage(versions: Iterable[dict]) -> list[dict]:
    """What the latest of ``versions`` (state.json's) is made of: its base, then each version since. A
    rollback goes on from the version it restores, so what it took out, a base too, is not in it."""
    line: list[dict] = []
    of: dict[int, list[dict]] = {}
    for v in versions:
        line = [v] if v["kind"] == "base" else of[v["restores"]] if "restores" in v else [*line, v]
        of[v["version"]] = line
    return line


def sets_put_in(versions: Iterable[dict], records: Mapping[int, dict], set_ids: Iterable[str]
                ) -> tuple[dict[str, dict], dict[str, dict]]:
    """Of the sets ``set_ids``, those ``versions`` put in, by run: (the version.json of each record set
    located; each statement set's version as state.json lists it, those the record sets replaced too)."""
    located = {run: records[v["version"]] for run, v in newest(versions, "locate", set_ids).items()
               if "replaces" in records.get(v["version"], {})}
    return located, newest(versions, "add", {*set_ids, *(r["replaces"]["set_id"] for r in located.values())})


def journal_sets(store: Store, wanted: Mapping[Path, dict]) -> None:
    """The sealed set each version of ``wanted`` (folder -> its version.json) put in, copied from the journal to
    that folder. The universe.json beside a statement set is its package's and no file of the set; a record set
    holds its own."""
    if not wanted:
        return
    folder = {version_dir(record["version"]) + "set/": into for into, record in wanted.items()}
    files = {}
    for key in store.list(os.path.commonprefix(list(folder))):      # one version's files, or the journal's
        prefix, found, rel = key.partition("/set/")
        into = folder.get(prefix + found)
        if into is not None and (rel != "universe.json" or wanted[into]["kind"] == "locate"):
            files[key] = into / rel
    for key, data in read_each(store, files):
        files[key].parent.mkdir(parents=True, exist_ok=True)
        files[key].write_bytes(data or b"")
    for into, record in wanted.items():
        seal = into / "SEAL.json"
        if not seal.is_file() or sha256_hex(seal.read_bytes()) != record.get("seal_sha256"):
            raise Refused(f"the journal's copy of version {record['version']}'s set is not the set it published")


def read_pages(record_set: Path) -> tuple[str, set[int]]:
    """The set_id of a sealed record set, and its articles' page ids."""
    try:
        seal, _, files = bs.read_record_set(record_set)
        return seal["set_id"], {json.loads(line)["pageid"] for line in files["sources.jsonl"].splitlines()}
    except (bs.ArticlesError, ValueError, KeyError) as exc:
        raise Refused(f"record set {record_set}: {exc}") from None


def locate_version(store: Store, journal: Journal, live: Live, base: add_to_store.Base, record_set: Path) -> Version:
    """The version putting a sealed record set in place of the live statement set of its articles."""
    set_id, pages = read_pages(record_set)
    set_ids = sets_of(live.current)
    if set_id in set_ids:
        raise Refused(f"{set_id} is live already")
    records = version_records(store)
    located, adds = sets_put_in(journal.state["versions"], records, set_ids)
    for run, record in located.items():
        if pages & set(record["pageids"]):
            raise Refused(f"{run} has its results from {record['set_id']} already. To put {set_id} in its place, "
                          f"first run `unlocate --run {run} --execute`")
    # The live pages say whose they are. A set found by its page ids could be one that cut the same article
    # earlier and published no statement of it.
    keys = [f"{PREFIX}articles/{pageid}.json" for pageid in pages]
    seals = {base.json(key).get("record_set") if key in base.files else None for key in keys}
    added = [records.get(v["version"], {}) for v in adds.values()]
    old = next((record for record in added if seals == {record.get("seal_sha256", "")}), None)
    if old is None:
        raise Refused(f"no live statement set the journal published holds the articles of {set_id} (pages "
                      f"{', '.join(map(str, sorted(pages)))})")
    with tempfile.TemporaryDirectory(prefix="wikilean-locate-") as scratch:
        journal_sets(store, {Path(scratch): old})
        pair = [add_to_store.Located(record_set, Path(scratch))]
        added = add_to_store.add(base, [], pair)
        problems = add_to_store.check_add(base, [], added.objects, pair)
    if problems:
        raise Refused("the located set does not check: " + "; ".join(problems[:5]))
    return Version("locate", writes=added.objects, deletes=[],
                   files={f"set/{rel}": data for rel, data in set_files(record_set).items()},
                   record={"run": old["run"], **added.sets[0],
                           "replaces": {key: old[key] for key in ("version", "set_id", "seal_sha256")}})


def page_keys(pages: Iterable[str]) -> list[str]:
    """An article's three objects, for each page id."""
    return [f"{PREFIX}{where}" for page in pages
            for where in (f"articles/{page}.json", f"records/{page}.jsonl", f"reader/{page}.html")]


def reader_version(store: Store, live: Live, side_file: Path) -> tuple[Version, add_to_store.Base]:
    """The version giving live articles the marked revisions of ``side_file``, and the base it was made on."""
    try:
        entries = bs.read_supplement(side_file, "reader_html")[0].get("articles")
    except bs.ArticlesError as exc:
        raise Refused(str(exc)) from None
    if not isinstance(entries, dict):
        raise Refused(f"{side_file}: articles must be an object of entries keyed by page id")
    base = live.base(read_all(store, (key for key in page_keys(entries) if key in live.listing)))
    added = add_to_store.attach(base, entries)
    said = {page: {key: value for key, value in entry.items() if key != "html"} for page, entry in entries.items()}
    return Version("reader", writes=added.objects, deletes=[], record=added.sets[0],
                   files={"reader-html.json": canonical({"schema": bs.READER_HTML_SCHEMA, "articles": said})}), base


def readers_kept(store: Store, live: Live, target: Mapping[str, bytes]) -> dict[int, tuple[dict, bytes]]:
    """The live marked revisions ``target`` has not, or has with other credits, of each article it holds as the
    live store does but for them (page id -> the article's ``reader`` and the file), for
    add_to_store.with_readers."""
    base = live.base()
    pages = [key[len(PREFIX + "reader/"):-len(".html")] for key in base.files if key.startswith(PREFIX + "reader/")]
    pages = [page for page in pages for key in [f"{PREFIX}articles/{page}.json"]
             if key in target and base.files[key]["sha256"] != sha256_hex(target[key])]
    keys = [f"{PREFIX}{where}" for page in pages for where in (f"articles/{page}.json", f"reader/{page}.html")]
    read = {key: base.check(key, data) for key, data in read_all(store, keys).items()}
    out = {}
    for page in pages:
        key = f"{PREFIX}articles/{page}.json"
        view, built = json.loads(read[key]), json.loads(target[key])
        if {**view, "reader": None} == {**built, "reader": None}:
            out[view["pageid"]] = (view["reader"], read[f"{PREFIX}reader/{page}.html"])
    return out


def target_objects(store: Store, records: Mapping[int, dict], manifest: bytes, current: bytes) -> dict[str, bytes]:
    """Every object of a version, by its manifest: from the live bucket or the journal, each held to its sha."""
    files = json.loads(manifest)["files"]
    read = Objects(store, records).read({key: entry["sha256"] for key, entry in files.items() if key != CURRENT_KEY})
    out = {MANIFEST_KEY: manifest, **{key: current if key == CURRENT_KEY else read[key] for key in files}}
    for key, entry in files.items():
        if len(out[key]) != entry["bytes"]:
            raise Refused(f"{key} is not the size its manifest says")
    return out


def full_version(kind: str, live: Live, target: dict[str, bytes], record: dict, runs: dict) -> Version:
    """A version that makes articles/v1/ exactly ``target``: writes what differs, deletes the rest."""
    writes = {key: data for key, data in target.items()
              if key not in live.listing or live.etag(key) != md5_hex(data)}
    writes[CURRENT_KEY], writes[MANIFEST_KEY] = target[CURRENT_KEY], target[MANIFEST_KEY]
    deletes = sorted((key for key in live.listing if key not in target), key=us.delete_rank)
    return Version(kind, writes=writes, deletes=deletes, files={}, record=record, runs=runs)


def plan_rollback(store: Store, journal: Journal, live: Live, to: int) -> Version:
    records = version_records(store)
    record = records.get(to)
    if record is None or not any(v["version"] == to for v in journal.state["versions"]):
        raise Refused(f"version {to} is not a published version (see `status`)")
    manifest = Objects(store, records).get(MANIFEST_KEY, record["manifest_sha256"])
    current = Objects(store, records).get(CURRENT_KEY, record["current_sha256"])
    target = target_objects(store, records, manifest, current)
    # The check: the restored version is its manifest, object by object.
    bad = [key for key, entry in json.loads(manifest)["files"].items()
           if sha256_hex(target[key]) != entry["sha256"]]
    if bad:
        raise Refused(f"version {to} cannot be restored exactly: {', '.join(bad[:5])}")
    # The runs whose sets it holds are published again, whatever they were since: dropped, forgotten, cut anew.
    runs = {}
    for run, v in sets_put_in(journal.state["versions"], records, sets_of(current))[1].items():
        entry, record = journal.state["runs"].get(run, {}), records.get(v["version"], {})
        if (entry.get("state"), entry.get("set_id")) != ("published", v["set_id"]):
            runs[run] = {"state": "published", "set_id": v["set_id"],
                         **{key: record[key] for key in ("submission_id", "at", "pageids") if key in record}}
    return full_version("rollback", live, target, {"restores": to}, runs)


def without_statement(store: Store, statement_sets: Iterable[Path]) -> set[Path]:
    """Those of these statement sets no live page shows a statement of: every page still naming one holds
    nothing, as a page of a cut with no published statement did. A builder that makes no such page
    (build_store.statement_passages) cannot build the set back in."""
    bare = set(statement_sets)
    of: dict[str, dict[str, Path]] = {}             # an article's key -> the seals of the sets it may name
    for folder in bare:
        seal_sha = sha256_hex((folder / "SEAL.json").read_bytes())
        for line in (folder / "sources.jsonl").read_text(encoding="utf-8").split("\n"):
            if line.strip():
                of.setdefault(f"{PREFIX}articles/{json.loads(line)['pageid']}.json", {})[seal_sha] = folder
    for key, data in read_each(store, of):
        page = parse(data, key) or {}
        if page.get("passages"):
            bare.discard(of[key].get(page.get("record_set")))
    return bare


def plan_drop(store: Store, journal: Journal, live: Live, run: str, *, unlocate: bool = False) -> tuple[Version, int]:
    """The store without ``run``'s set, or (``unlocate``) with its statement set back in place of its
    record set: the base, then every other version still live since it, built again. A page that holds no
    statement goes when the builder makes none any more, and a statement set listed for such pages alone with it."""
    entry = journal.state["runs"].get(run, {})
    if entry.get("state") != "published":
        raise Refused(f"{run} is not a published run")
    versions = lineage(journal.state["versions"])
    base_n = versions[0]["version"]
    records = version_records(store)
    set_ids = sets_of(live.current)
    located, adds = sets_put_in(versions, records, set_ids)
    if unlocate and run not in located:
        raise Refused(f"{run} has no record set the journal put in after version {base_n}, the base it adds to")
    if not unlocate and not any(v["kind"] == "add" and v["run"] == run for v in versions):
        raise Refused(f"{run} was published before version {base_n}, the base the journal adds to (a later "
                      "publish by hand took it in), or was rolled back; if it is live, drop it with a full build "
                      "that leaves it out")
    keep = [v for v in adds.values() if unlocate or v["run"] != run]
    base_record = records[base_n]
    objects = Objects(store, records)
    base_manifest = objects.get(MANIFEST_KEY, base_record["manifest_sha256"])
    target = {MANIFEST_KEY: base_manifest,
              **objects.read({key: entry["sha256"] for key, entry in json.loads(base_manifest)["files"].items()})}
    base = add_to_store.Base(target.get)
    swapped = [r for r in located.values() if r["run"] != run]
    with tempfile.TemporaryDirectory(prefix="wikilean-drop-") as scratch:
        needed = {v["version"] for v in keep} | {n for r in swapped for n in (r["version"], r["replaces"]["version"])}
        at = {n: Path(scratch) / str(n) / records[n]["set_id"] for n in needed}
        journal_sets(store, {folder: records[n] for n, folder in at.items()})
        dirs = [at[v["version"]] for v in keep]
        # A set the builder makes no page of is left out whole: built in, it would be listed with none.
        universe = f"{PREFIX}universes/{base.current['universe']['sha256']}.json"
        bare = {built.seal["set_id"] for built in add_to_store.built_sets(dirs, base.json(universe), base.get(universe))
                if not built.articles}
        dirs = [d for d in dirs if d.name not in bare]
        keep = [v for v in keep if v["set_id"] not in bare]
        pairs = [add_to_store.Located(at[r["version"]], at[r["replaces"]["version"]]) for r in swapped]
        for sets, swaps in ((dirs, []), ([], pairs)):       # every statement set, then the record sets
            if sets or swaps:
                added = add_to_store.add(base, sets, swaps)
                problems = add_to_store.check_add(base, sets, added.objects, swaps)
                if problems:
                    raise Refused(f"the store without it does not check: {'; '.join(problems[:5])}")
                target = added.tree(base)
                base = add_to_store.Base(target.get)
        built = sets_of(target[CURRENT_KEY])
        emptied = bare | {folder.name for folder in without_statement(
            store, [at[r["replaces"]["version"]] for r in swapped if r["replaces"]["set_id"] not in built])}
    record_set, statement_set = located.get(run, {}).get("set_id"), entry["set_id"]
    meant = (set(set_ids) - {record_set, statement_set} - emptied) | ({statement_set} if unlocate else set())
    wrong = sorted(meant ^ set(built))
    if wrong:
        raise Refused(f"this would also take out or put back {', '.join(wrong[:5])}: the journal does not build the "
                      "live store again; nothing was written")
    # What was built has the base's marked revisions alone: those attached since are put back on.
    target.update(add_to_store.with_readers(add_to_store.Base(target.get), readers_kept(store, live, target)).objects)
    version = full_version("unlocate" if unlocate else "drop", live, target,
                           {"run": run, "set_id": record_set if unlocate else statement_set,
                            "keeps": [v["run"] for v in keep]},
                           {} if unlocate else {run: {**entry, "state": "dropped", "at": now_iso()}})
    return version, len(keep)


def also_out(store: Store, journal: Journal, live: Live, version: Version, run: str, *, unlocate: bool) -> list[str]:
    """What plan_drop's ``version`` takes out that nobody asked for, a line each: the pages with no statement
    (another run's, or ``run``'s own in an unlocate), other runs' statement sets left with no page, and, in one
    line, the marked revisions of other runs' articles that stay (readers_kept)."""
    runs = {v["set_id"]: v["run"] for v in journal.state["versions"] if "set_id" in v}
    sets = sets_of(live.current)
    of = {seal_sha: runs.get(set_id) for set_id, seal_sha in sets.items()}
    said = []
    for key in version.deletes:
        page = parse(store.get(key), key) if key.startswith(PREFIX + "articles/") else None
        if page and not page["passages"] and (unlocate or of.get(page["record_set"]) != run):
            said.append(f"page {page['pageid']} ({page['title']}) of {of.get(page['record_set'])}: it holds no "
                        "statement, and the builder makes no such page any more")
    stay = {article for key in version.deletes if key.startswith(PREFIX + "reader/")
            and (article := f"{PREFIX}articles/{Path(key).stem}.json") not in version.deletes}
    lost = sum(of.get((parse(data, key) or {}).get("record_set")) != run for key, data in read_each(store, stay))
    if lost:
        said.append(f"the marked revisions of {lost} articles of other runs: the builder makes these articles "
                    "differently now. Give `reader` their files again afterwards")
    return said + [f"statement set {set_id} of {runs.get(set_id)}: no page of it is left"
                   for set_id in sorted(sets.keys() - sets_of(version.writes[CURRENT_KEY]).keys())
                   if runs.get(set_id) != run]


def reading_line(journal: Journal) -> str:
    """Said before a command that reads the whole journal, whose next line may be some 20 minutes away."""
    return (f"reading   the journal of {len(journal.state['versions'])} versions, before anything else is said "
            "(some 20 minutes with a thousand)")


def rebuild_inputs(store: Store, journal: Journal, live: Live, out: Path, console: us.Console) -> list[str]:
    """Every set the journal put into the live store, sealed, under ``out``; returns the builder's arguments,
    which leave out a statement set the live store shows no statement of."""
    set_ids = sets_of(live.current)
    records = version_records(store)
    args: list[str] = []
    universe = None
    put_in = {kind: {out / "sets" / v["set_id"]: v for v in newest(journal.state["versions"], kind, set_ids).values()}
              for kind in ("add", "locate")}
    for target, v in [*put_in["add"].items(), *put_in["locate"].items()]:
        if target.exists():
            raise Refused(f"{target} exists; give an empty --out")
        if records[v["version"]]["seal_sha256"] != set_ids[v["set_id"]]:
            raise Refused(f"the journal's copy of {v['set_id']} is not the set the live store names")
    journal_sets(store, {target: records[v["version"]] for some in put_in.values() for target, v in some.items()})
    bare = without_statement(store, put_in["add"])
    for kind, flag in (("add", "--statement-set"), ("locate", "--record-set")):
        for target, v in put_in[kind].items():
            if target in bare:
                console.say(f"left out  {v['set_id']} (run {v['run']}, version {v['version']}): no live page shows a "
                            "statement of it, so the build does not need it")
                continue
            if kind == "add":
                data = store.get(version_dir(v["version"]) + "set/universe.json")
                if universe is not None and universe != data:
                    raise Refused("the published sets' packages name different universe.json bytes")
                universe = data
            args += [flag, str(target)]
            console.say(f"set       {v['set_id']} (run {v['run']}, version {v['version']}) -> {target}")
    if universe is not None:
        (out / "tagging-universe.json").write_bytes(universe)
        args += ["--tagging-universe", str(out / "tagging-universe.json")]
    marked = {}
    listed = json.loads(live.manifest)["files"]
    for n, record in sorted(live_versions(store, journal).items()):
        if record["kind"] == "reader":
            given = parse(store.get(version_dir(n) + "reader-html.json"), f"version {n}")["articles"]
            put = {page: key for page in given
                   if (key := f"{PREFIX}articles/{page}.json") in listed and key in record["written"]}
            # An article names its page by sha256 and has the credits, in its ``reader``: all that is compared of
            # one written again since (the first statement set stamps every article).
            again = {page: key for page, key in put.items() if listed[key]["sha256"] != record["written"][key]}
            read = read_all(store, (where + key for key in again.values() for where in ("", version_dir(n) + "written/")))
            now, then = ({page: parse(read[where + key], key).get("reader") for page, key in again.items()}
                         for where in ("", version_dir(n) + "written/"))
            marked.update((page, given[page]) for page in put if now.get(page) == then.get(page))
    if marked:
        base = live.base(read_all(store, (f"{PREFIX}reader/{page}.html" for page in marked)))
        marked = {page: {**entry, "html": base.get(f"{PREFIX}reader/{page}.html").decode("utf-8")}
                  for page, entry in marked.items()}
        out.mkdir(parents=True, exist_ok=True)
        (out / "reader-html.json").write_bytes(canonical({"schema": bs.READER_HTML_SCHEMA, "articles": marked}))
        console.say(f"reader    {len(marked)} marked revisions attached since -> {out / 'reader-html.json'}: give the "
                    "build one --reader-html file with these and the last full build's")
    return args


def status(store: Store, journal: Journal, console: us.Console) -> None:
    state = journal.state
    live = read_live(store)
    current = parse(live.current, CURRENT_KEY) or {}
    live_sets = sets_of(live.current)
    same = state["current_sha256"] == live.current_sha
    console.say(f"live      {us.build_summary(current)}; current.json {live.current_sha}")
    console.say(f"journal   version {state['version']} (base {state['base_version']}); "
                + ("the live store is that version" if same else
                   "the live store is NOT the journal's latest version (published by hand?): the next pass "
                   "takes it as a new base"))
    pending = journal.pending
    publishing: dict[str, str] = {}
    if pending is not None:
        n, end, now = pending["version"], lease_end(pending), wall()
        holder = pending.get("lease_holder", "its publisher")
        if end is not None and now < end and not far_ahead(end, now):
            word = "being published"
            console.say(f"pending   version {n} is being published: {holder} may be writing, and holds its lease until "
                        f"{iso_at(end)} ({end - now:.0f} s from now). Leave it; if status still shows this line "
                        "after that, it says how to clear it")
        else:
            word = "unfinished"
            console.say(f"pending   version {n} is unfinished, and its lease ({holder}) "
                        + (f"runs until {iso_at(end)}, {end - now:.0f} s from now by this clock: more than any publisher "
                   "takes, so the clock that stamped it was wrong and it is not a live lease" if far_ahead(end, now)
                   else f"ended at {iso_at(end)}" if end is not None else "is not recorded")
                        + ". To clear it: turn the switch on until status shows no pending line (a pass finishes or "
                        "undoes it), or run `auto_publish.py recover` from the Mac (a dry run until --execute)")
        publishing = {run: f"{word} (version {n})" for run in pending.get("runs", {})}
    for v in state["versions"]:
        extra = f" {v.get('run')} {v.get('set_id')}" if v.get("run") else f" restores {v['restores']}" if "restores" in v else ""
        console.say(f"version   {v['version']:>4} {v['kind']:<9} {v['at']} current.json {v['current_sha256'][:12]}{extra}")
    runs = enrolled(store)
    located = newest(state["versions"], "locate", live_sets)
    failures = state.get("failures", {})
    for run in sorted(set(runs) | set(state["runs"])):
        entry = state["runs"].get(run)
        if run in publishing:
            console.say(f"run       {run:<16} {publishing[run]}")
            continue
        if entry is None:
            failing = failures.get(run)
            console.say(f"run       {run:<16} pending (wave {runs.get(run)}): " + (
                f"FAILING, {failing['count']} pass(es) in a row: {us.shown(failing.get('reason', ''), 300)}"
                if failing else "not done, or not looked at yet"))
            continue
        word = entry["state"]
        if word == "published" and run in located:
            word = f"published, located by {located[run]['set_id']}"
        elif word == "published" and entry.get("set_id") not in live_sets:
            word = ("published, NOT LIVE (a rollback or a later version left it out; the pass leaves it: "
                    "`forget` lets the next pass publish it again)")
        detail = entry.get("set_id") or us.shown(entry.get("reason", ""), 300)
        console.say(f"run       {run:<16} {word}: {detail}")


# ---- the command ---------------------------------------------------------------------------


prompt_secret = getpass.getpass   # the Mac's publish reads the bearer here; tests replace it


def reopen_command(base_url: str, run: str) -> str:
    return ("printf 'Authorization: Bearer %s\\n' \"$PIPELINE_TOKEN\" | curl -sS -H @- -H 'Content-Type: "
            f"application/json' --data '{{\"state\": \"open\"}}' {shlex.quote(base_url)}/api/packages/{run}/state")


def container_pass(environ: Mapping[str, str], console: us.Console, endpoint: str | None = None,
                   sleep: Callable[[float], None] = time.sleep) -> int:
    if environ.get(SWITCH_VAR, "") != "on":
        console.say(f"auto-publish: off ({SWITCH_VAR} is not \"on\"); nothing read, nothing written")
        return EXIT_OK
    try:
        settings = settings_from(environ, endpoint)
    except Misconfigured as exc:
        console.say(f"auto-publish: misconfigured: {exc}; nothing read, nothing written")
        return EXIT_MISCONFIGURED
    console.hide(settings.token, settings.credentials.access_key_id, settings.credentials.secret_access_key)
    bucket = us.Bucket(settings.endpoint, settings.bucket, settings.credentials, sleep=sleep,
                       tls=us.tls_context()[0] if settings.endpoint.scheme == "https" else None)
    # The pass's lease never outlasts the pass (LEASE_SLACK_SECONDS).
    lease = Lease("the container's publish pass", cap=wall() + settings.budget + LEASE_SLACK_SECONDS)
    try:
        result = run_pass(Store(bucket, console), settings, console, Clock(settings.budget), lease=lease)
        console.say(json.dumps({"ok": True, **result}, sort_keys=True))
        return EXIT_OK
    except FirstPublish as exc:
        # Recorded by the Worker as first_publish_from_mac (pass.ts), not as a failure of the pass.
        console.warn(f"auto-publish pass: the first publish runs from the Mac: {exc}")
        return EXIT_FIRST_PUBLISH
    except ReplaceLimit as exc:
        console.warn(f"auto-publish pass: over the replace limit: {exc}")
        return EXIT_REPLACE_LIMIT
    except Leased as exc:
        # Recorded as publish_running (pass.ts): the container never forces a lease.
        console.warn(f"auto-publish pass: a publish is running: {exc}")
        return EXIT_PUBLISH_RUNNING
    finally:
        bucket.close()


def operator(args: argparse.Namespace, environ: Mapping[str, str], console: us.Console,
             sleep: Callable[[float], None]) -> int:
    if args.command == "enrollment":
        data = enrollment(args.wave_id, list(args.run) + read_envelopes(args.envelopes))
        if args.existing is not None:
            grows(args.existing.read_bytes() if args.existing.is_file() else None, data, str(args.existing))
        sys.stdout.buffer.write(data) if args.out is None else args.out.write_bytes(data)
        return EXIT_OK
    credentials = us.load_credentials(args.credentials_file, environ)
    console.hide(credentials.access_key_id, credentials.secret_access_key, environ.get(TOKEN_VAR, ""))
    if not us.BUCKET_RE.match(args.bucket):
        raise Refused("--bucket must be an R2 bucket name")
    endpoint = us.loopback_endpoint(args.endpoint) if args.endpoint else us.r2_endpoint(args.account_id)
    bucket = us.open_bucket(endpoint, args.bucket, credentials, sleep, console)
    store = Store(bucket, console)
    try:
        journal = Journal.read(store)
        if args.command == "status":
            status(store, journal, console)
            return EXIT_OK
        if args.command == "enroll":
            data = enrollment(args.wave_id, list(args.run) + read_envelopes(args.envelopes))
            key = f"{RUNS_PREFIX}{args.wave_id}.json"
            existing = store.get(key)
            console.say(f"enroll    {key}: {len(json.loads(data)['runs'])} runs"
                        + (" (unchanged)" if existing == data else " (replaces the wave's enrollment)" if existing else ""))
            if existing == data or not args.execute:
                if not args.execute:
                    console.say("dry run   nothing was written; add --execute")
                return EXIT_OK
            grows(existing, data, key)
            store.put(key, data, expect=None if existing is None else md5_hex(existing))
            console.say(f"put       {key}  ok")
            return EXIT_OK
        if args.command == "forget":
            return forget(store, journal, args.run_id, args.execute, args.republish_dropped, console)
        if args.command == "recover":
            return operator_recover(store, journal, args.execute, args.abandon, console, force=args.force)
        live = read_live(store)
        if args.command == "publish":
            # One pass from the Mac, with no container clock and no replace limit: the first,
            # stamping publish (README.md, runbook step 5b). The bearer is read at a hidden prompt.
            token = prompt_secret(f"{TOKEN_VAR} (the pipeline bearer, not echoed): ").strip()
            if not token:
                raise Misconfigured(f"{TOKEN_VAR} is required: the pass reads the claims API as the pipeline bearer")
            console.hide(token)
            settings = Settings(token, args.base_url, args.bucket, endpoint, credentials, MAC_BUDGET, None)
            result = run_pass(store, settings, console, Clock(MAC_BUDGET), execute=args.execute,
                              lease=Lease("the Mac's publish"), force=args.force, only=args.run_id)
            console.say(json.dumps({"ok": True, **result}, sort_keys=True))
            if not args.execute:
                console.say(f"dry run   nothing was written ({store.writes} writes); add --execute to publish it")
            return EXIT_OK
        if args.command == "plan":
            token = environ.get(TOKEN_VAR, "")
            if not token:
                raise Misconfigured(f"{TOKEN_VAR} is required: the plan reads the claims API as the pipeline bearer")
            settings = Settings(token, args.base_url, args.bucket, endpoint, credentials, 10_000)
            started = time.monotonic()
            result = run_pass(store, settings, console, Clock(10_000), execute=False, every=True)
            console.say(json.dumps({"ok": True, **result}, sort_keys=True))
            # A pass in the container has pass.ts's PUBLISH_SECONDS, writes included; this is the reading.
            console.say(f"dry run   nothing was written ({store.writes} writes); the reading took "
                        f"{time.monotonic() - started:.0f} s from here, for every done run")
            return EXIT_OK
        if args.command == "rebuild-inputs":
            console.say(reading_line(journal))
            out_args = rebuild_inputs(store, journal, live, args.out, console)
            console.say("builder   add these to the full build's arguments (build_store.py; upload_store.py after --):")
            console.say("          " + shlex.join(out_args))
            return EXIT_OK
        if journal.pending is not None:
            raise Refused("a publish is unfinished (pending.json): let a pass finish or undo it first, or, when no "
                          "pass does, run `recover --execute` from here")
        if journal.state["current_sha256"] != live.current_sha:
            raise Refused("the live store is not the journal's latest version; let a pass take it as a base first")
        if args.command == "locate":
            return locate(store, journal, live, args.record_set, args.execute, console)
        if args.command == "reader":
            return attach_readers(store, journal, live, args.reader_html, args.execute, console)
        console.say(reading_line(journal))
        if args.command == "rollback":
            version = plan_rollback(store, journal, live, args.to)
        else:
            version, kept = plan_drop(store, journal, live, args.run_id, unlocate=args.command == "unlocate")
        console.say(f"{args.command:<9} {len(version.writes)} objects written, current.json last, then "
                    f"{len(version.deletes)} deleted under {PREFIX}")
        for key in sorted(version.writes, key=us.upload_rank):
            console.say(f"  put     {key}")
        for key in version.deletes:
            console.say(f"  delete  {key}")
        if args.command != "rollback":
            for line in also_out(store, journal, live, version, args.run_id, unlocate=args.command == "unlocate"):
                console.say(f"also out  {line}")
        if not args.execute:
            console.say("dry run   nothing was written; add --execute")
        else:
            record = publish(store, journal, live, version, console, lease=Lease(f"the Mac's {args.command}"))
            console.say(f"done      version {record['version']} is live")
        if args.command == "drop":
            console.say("re-open   to have the package cut again, as the pipeline bearer (not run here):")
            console.say("          " + reopen_command(args.base_url, args.run_id))
        return EXIT_OK
    finally:
        bucket.close()


def locate(store: Store, journal: Journal, live: Live, record_sets: Sequence[Path], execute: bool,
           console: us.Console) -> int:
    """Each record set in place of its statement set, a version each, the whole store checked before each.
    A set that is refused is said, and the next one is tried; but two for one run are refused before any."""
    verified: dict[str, tuple[str, str]] = {}
    refused = 0
    given: dict[int, Path] = {}
    for record_set in record_sets:
        try:
            pages = read_pages(record_set)[1]
        except Refused:
            continue                            # said below, in its turn
        twice = sorted(pages & given.keys())
        if twice:
            raise Refused(f"{given[twice[0]]} and {record_set} hold results for the same articles (pages "
                          f"{', '.join(map(str, twice[:5]))}): give one of them; nothing was written")
        given.update(dict.fromkeys(pages, record_set))
    for record_set in record_sets:
        base = live.base()
        try:
            version = locate_version(store, journal, live, base, record_set)
        except add_to_store.BaseRefused as exc:
            raise Refused(f"the live store is not as an add needs it: {exc}") from None
        except (Refused, add_to_store.Refused) as exc:
            refused += 1
            console.warn(f"refused   {record_set}: {us.shown(str(exc), 1500)}")
            continue
        describe(version, console)
        replaces = version.record["replaces"]
        console.say(f"replaces  {replaces['set_id']} (version {replaces['version']}), by {version.record['campaign']}")
        problems = base_problems(live, base, None, verified)
        if problems:
            raise Refused("the live store is not its manifest: " + "; ".join(problems[:5]) + repair_hint(journal, live))
        if not execute:
            continue
        record = publish(store, journal, live, version, console, held=base.held(), lease=Lease("the Mac's locate"))
        console.say(f"done      version {record['version']}: {record['set_id']} is live")
        live = read_live(store)
        if not consistent(live) or journal.state["current_sha256"] != live.current_sha:
            raise Refused("another publisher published after this version; nothing more was written: run it again")
    if not execute:
        console.say("dry run   nothing was written; add --execute")
    return EXIT_REFUSED if refused else EXIT_OK


def attach_readers(store: Store, journal: Journal, live: Live, side_files: Sequence[Path], execute: bool,
                   console: us.Console) -> int:
    """The marked revisions of each side file on their live articles, a version each, the whole store checked
    before each. A page that does not check refuses its file, and the next one is tried."""
    verified: dict[str, tuple[str, str]] = {}
    refused = 0
    for side_file in side_files:
        try:
            version, base = reader_version(store, live, side_file)
        except add_to_store.BaseRefused as exc:
            raise Refused(f"the live store is not as an add needs it: {exc}") from None
        except (Refused, add_to_store.Refused) as exc:
            refused += 1
            console.warn(f"refused   {side_file}: {us.shown(str(exc), 1500)}")
            continue
        new = sum(key.startswith(PREFIX + "articles/") for key in version.writes)      # the credits are in there
        console.say(f"reader    {side_file}: {len(version.record['pageids'])} articles, {new} of their marked "
                    f"revisions new or changed")
        problems = base_problems(live, base, None, verified)
        if problems:
            raise Refused("the live store is not its manifest: " + "; ".join(problems[:5]) + repair_hint(journal, live))
        if not new:
            console.say("done      nothing to write: every one is live already")
        elif execute:
            record = publish(store, journal, live, version, console, held=base.held(), lease=Lease("the Mac's reader"))
            console.say(f"done      version {record['version']}: {new} marked revisions are live")
            live = read_live(store)
            if not consistent(live) or journal.state["current_sha256"] != live.current_sha:
                raise Refused("another publisher published after this version; nothing more was written: run it again")
    if not execute:
        console.say("dry run   nothing was written; add --execute")
    return EXIT_REFUSED if refused else EXIT_OK


def forget(store: Store, journal: Journal, run: str, execute: bool, republish_dropped: bool,
           console: us.Console) -> int:
    """Let the next pass look at a run again: refused, in conflict, failing, rolled back, or (only
    with --republish-dropped) dropped. A run whose set is live is dropped, never forgotten."""
    state = journal.state
    entry, failing = state["runs"].get(run), state.get("failures", {}).get(run)
    if entry is None and failing is None:
        raise Refused(f"{run} is not in the journal's runs and has no failed pass counted")
    word = entry["state"] if entry else f"{failing['count']} failed pass(es) counted"
    if entry is not None and entry["state"] == "published":
        live_sets = sets_of(read_live(store).current)
        if entry.get("set_id") in live_sets or run in newest(state["versions"], "locate", live_sets):
            raise Refused(f"{run}'s set is live: a published run is dropped (drop), not forgotten")
        word = "published, not live (rolled back)"
    if entry is not None and entry["state"] == "dropped" and not republish_dropped:
        raise Refused(f"{run} was dropped. Forgetting it lets the next pass publish its accepted set again, the same "
                      "set unless the package was cut again since; add --republish-dropped if that is what you want")
    console.say(f"forget    {run}: {word}; the next pass looks again, and publishes its accepted set if it can")
    if not execute:
        console.say("dry run   nothing was written; add --execute")
        return EXIT_OK
    state["runs"].pop(run, None)
    state.get("failures", {}).pop(run, None)
    journal.save(store)
    return EXIT_OK


def operator_recover(store: Store, journal: Journal, execute: bool, abandon: bool, console: us.Console, *,
                     force: bool = False) -> int:
    """An unfinished publish, from the Mac: finished or undone exactly as a pass would, or, with
    --abandon when another writer published over it, its pending.json deleted. Refused while its
    lease is current, unless ``force``."""
    pending = journal.pending
    if pending is None:
        console.say(f"recover   nothing is unfinished ({PENDING_KEY} is absent)")
        return EXIT_OK
    refuse_leased(pending, force, console)
    live = read_live(store)
    n = pending["version"]
    journal_files = sorted(store.list(version_dir(n)), key=lambda key: (not key.endswith("/version.json"), key))
    # Its current.json is live, but another writer wrote over objects it wrote: it cannot be finished.
    reached = reached_current(store, live, pending)
    overwritten = reached and any(
        key != CURRENT_KEY and (key not in live.listing or live.etag(key) != write["new_md5"])
        for key, write in pending["writes"].items())
    # Its current.json never landed, and an object it wrote is neither what it found nor what it
    # wrote (an upload_store.py run stopped before its own current.json): it cannot be undone.
    foreign = [key for key, write in sorted(pending["writes"].items())
               if key != CURRENT_KEY and key in live.listing
               and live.etag(key) not in (write["old_md5"], write["new_md5"])]
    stuck = live.current_sha == pending["base_current_sha256"] and bool(foreign)
    nothing = wrote_nothing(journal, live)
    if nothing or (live.current_sha in (pending["new_current_sha256"], pending["base_current_sha256"])
                   and not overwritten and not stuck):
        if abandon:
            raise Refused("--abandon is only for a publish no tool can finish or undo; this one can be finished or "
                          "undone: run recover without --abandon")
        if nothing:
            console.say(f"recover   another publisher published version {n} first, and this one wrote nothing: recover "
                        f"deletes {PENDING_KEY}")
        elif reached:
            console.say(f"recover   version {n}'s current.json is live: recover finishes it (reads it back, deletes "
                        "what it no longer lists, records it)")
        else:
            undo = [key for key, write in sorted(pending["writes"].items())
                    if key != CURRENT_KEY and key in live.listing and live.etag(key) != write["old_md5"]]
            console.say(f"recover   version {n} never reached current.json: recover undoes the {len(undo)} store "
                        f"object(s) it wrote and keeps its {len(journal_files)} journal files until the next publish "
                        f"takes number {n}")
            for key in undo:
                console.say(f"  undo    {key}")
        if not execute:
            console.say("dry run   nothing was written; add --execute")
            return EXIT_OK
        how = recover(store, journal, live, console, Lease("the Mac's recover"), force=force)
        console.say(f"done      {how}")
        return EXIT_OK
    console.say(f"recover   {PENDING_KEY} names version {n}, and " + (
        "its current.json is live but other objects it wrote are not: another writer wrote over it"
        if overwritten else
        f"current.json is still the one it replaced, but {len(foreign)} object(s) it wrote are neither what it "
        "found nor what it wrote: another writer (an upload_store.py run stopped before its own current.json?) "
        "wrote over it" if stuck else
        f"current.json ({live.current_sha[:12]}) is neither the one it replaced nor the one it wrote: another "
        "writer published over it"))
    if not abandon:
        raise Refused("this publish can be neither finished nor undone. --abandon deletes pending.json and leaves "
                      "the store as the other writer left it (a dry run first, then --execute)")
    listed = set(json.loads(live.manifest).get("files", {})) | {MANIFEST_KEY}
    left = [key for key, write in sorted(pending["writes"].items())
            if key in live.listing and live.etag(key) == write["new_md5"]]
    console.say(f"abandon   deleting {PENDING_KEY} leaves behind:")
    for key in left:
        console.say(f"  left    {key}: version {n}'s bytes"
                    + ("" if key in listed else ", and not in the live manifest (served by key until deleted)"))
    for key in foreign:
        console.say(f"  left    {key}: another writer's bytes, neither version {n}'s nor what it found")
    if not left and not foreign:
        console.say(f"  left    no object of version {n}'s under {PREFIX}")
    console.say(f"  keeps   version {n}'s {len(journal_files)} journal files, never a published version: a rollback "
                f"finds every copy it replaced there. The next publish takes number {n + 1}")
    if stuck:
        console.say("  then    the live store is no one build: finish the other writer's upload (run upload_store.py "
                    "with --execute again) or roll back (`rollback --to <n>`); the next pass takes a finished upload "
                    "as a new base")
    else:
        console.say("  then    the live store is taken as the journal's new base version; `rollback --to <n>` then "
                    "restores any journaled version exactly, deleting what that version does not list")
    if not execute:
        console.say("dry run   nothing was written; add --execute")
        return EXIT_OK
    lease = Lease("the Mac's recover --abandon")
    lease.take(store, journal, pending, new=False)
    try:
        journal.state["next_version"] = max(journal.state["next_version"], n + 1)
        journal.save(store)
        store.delete(PENDING_KEY)
    except LeaseLost:
        lease.release(end=False)
        raise
    except BaseException:
        lease.release()
        raise
    lease.release(end=False)
    journal.pending = None
    if consistent(live):
        adopt(store, journal, live, console)
    else:
        console.say("base      the live manifest.json does not list the live current.json, so it is not taken as a "
                    "base yet: the next pass or tool does that once it is one build's pair")
    console.say(f"done      {PENDING_KEY} deleted")
    return EXIT_OK


def read_envelopes(path: Path | None) -> list[str]:
    """A publish kit's envelopes.tsv: the run id first on each line."""
    if path is None:
        return []
    return [line.split()[0] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="auto_publish.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    pass_ = sub.add_parser("pass", help="one pass, as the intake container runs it (settings from the environment)")
    pass_.add_argument("--endpoint", help="tests only: a loopback S3 server")

    def bucket_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--bucket", required=True, help="the articles bucket (wikilean-articles)")
        where = p.add_mutually_exclusive_group(required=True)
        where.add_argument("--account-id", help="the Cloudflare account id")
        where.add_argument("--endpoint", help="tests only: a loopback S3 server")
        p.add_argument("--credentials-file", type=Path, help="a 0600 file of the R2 token's two lines (UPLOAD.md)")
        p.add_argument("--base-url", default="https://wikilean.jackmccarthy.org")

    for name, text in (("status", "what is published, pending, refused and in conflict, and the live version"),
                       ("plan", "a pass that writes nothing: what it would publish (PIPELINE_TOKEN read)")):
        bucket_args(sub.add_parser(name, help=text))
    force_help = ("act on pending.json though its lease is current: only for a lease known to be dead (its "
                  "publisher killed, its computer off)")
    p = sub.add_parser("publish", help="one pass from the Mac with no container clock or replace limit (the "
                                       "first publish); PIPELINE_TOKEN at a hidden prompt")
    bucket_args(p)
    p.add_argument("--run", dest="run_id", help="publish this enrolled run's set, or none (the first, stamping set "
                                                "the operator skimmed)")
    p.add_argument("--force", action="store_true", help=force_help)
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("recover", help="finish or undo an unfinished publish (pending.json), as a pass would, once "
                                       "its lease has passed")
    bucket_args(p)
    p.add_argument("--abandon", action="store_true",
                   help="delete a pending.json no tool can finish or undo (another writer published over it, or "
                        "wrote over one of its objects), leaving the store as it is")
    p.add_argument("--force", action="store_true", help=force_help)
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("rollback", help="restore an earlier version (the base included)")
    bucket_args(p)
    p.add_argument("--to", type=int, required=True)
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("drop", help="a new version without one run's set")
    bucket_args(p)
    p.add_argument("--run", dest="run_id", required=True)
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("locate", help="put sealed record sets in place of the live statement sets their locate runs "
                                      "were planned from, a version each")
    bucket_args(p)
    p.add_argument("--record-set", type=Path, action="append", required=True,
                   help="a sealed record set directory; repeatable")
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("unlocate", help="a new version with one run's statement set back in place of its record set: "
                                        "its statements not checked again")
    bucket_args(p)
    p.add_argument("--run", dest="run_id", required=True)
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("reader", help="give live articles their marked revisions, so their pages show the whole "
                                      "article: a version for each file")
    bucket_args(p)
    p.add_argument("--reader-html", type=Path, action="append", required=True,
                   help=f"a {bs.READER_HTML_SCHEMA} side file; repeatable")
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("forget", help="let the next pass look again at a refused, conflicting, failing or "
                                      "rolled-back run")
    bucket_args(p)
    p.add_argument("--run", dest="run_id", required=True)
    p.add_argument("--republish-dropped", action="store_true",
                   help="forget a dropped run too: the next pass publishes its accepted set again")
    p.add_argument("--execute", action="store_true")
    p = sub.add_parser("rebuild-inputs", help="the sealed sets the live store holds, for a full build")
    bucket_args(p)
    p.add_argument("--out", type=Path, required=True)
    for name in ("enroll", "enrollment"):
        p = sub.add_parser(name, help="enroll a wave's runs" if name == "enroll"
                           else "write a wave's enrollment object locally (to put with wrangler)")
        if name == "enroll":
            bucket_args(p)
            p.add_argument("--execute", action="store_true")
        else:
            p.add_argument("--out", type=Path)
            p.add_argument("--existing", type=Path, help="the wave's enrollment as the bucket holds it (wrangler r2 "
                                                         "object get); refused if this one leaves out a run of it. "
                                                         "A missing file is no enrollment yet")
        p.add_argument("--wave-id", required=True)
        p.add_argument("--run", action="append", default=[])
        p.add_argument("--envelopes", type=Path, help="a publish kit's envelopes.tsv")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] | None = None,
         stdout: TextIO | None = None, stderr: TextIO | None = None,
         sleep: Callable[[float], None] = time.sleep) -> int:
    console = us.Console(stdout or sys.stdout, stderr or sys.stderr)
    environ = os.environ if environ is None else environ
    try:
        args = parse_arguments(list(sys.argv[1:] if argv is None else argv))
    except SystemExit as exc:
        return EXIT_REFUSED if exc.code else EXIT_OK
    label = f"auto-publish {args.command}"
    try:
        problem = bs.interpreter_problem()
        if problem:
            raise Misconfigured(problem)
        if args.command == "pass":
            return container_pass(environ, console, args.endpoint, sleep)
        return operator(args, environ, console, sleep)
    except Misconfigured as exc:
        console.warn(f"{label}: misconfigured: {exc}")
        return EXIT_MISCONFIGURED
    except (Refused, us.Refused, add_to_store.Refused) as exc:
        console.warn(f"{label}: REFUSED: {exc}")
        return EXIT_REFUSED
    except us.Mismatch as exc:
        console.warn(f"{label}: MISMATCH: {exc}")
        return EXIT_MISMATCH
    except LeaseLost as exc:
        console.warn(f"{label}: STOPPED: {exc}")
        return EXIT_MISMATCH
    except (Transient, us.RemoteError) as exc:
        console.warn(f"{label}: FAILED: {exc}")
        return EXIT_FAILED
    except Exception as exc:  # noqa: BLE001 - never a traceback: it could carry request details
        console.warn(f"{label}: {us.internal_error(exc)}")
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
