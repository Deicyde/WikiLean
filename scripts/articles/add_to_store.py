#!/usr/bin/env python3
"""Add sealed statement sets to a published articles store, or put the sealed record set made from one
in its place, without the store's builder inputs.

New code (docs/ARTICLES.md, section 6, "Adding statement sets"). build_store.py builds a store
from every input at once; a statement set accepted later would otherwise need those inputs (the
record sets and the side files) to publish. This module needs only the store itself: its
current.json and manifest.json, its universe, its index shards and, the first time a statement
set is added, its article views. It writes the objects the new version adds or changes.

The property, held by test_add_to_store.py: for record sets R, side files F and statement sets S,

    add(build(R, F), S) == build(R + S, F)      byte for byte, under build(R)'s campaign and built_at,

and add(add(B, S1), S2) == add(B, S1 + S2). Every object the add does not touch keeps its
manifest entry byte for byte. (F describes R: a side file with an entry for one of S's
articles would give the full build something an add cannot know. The automatic path adds sets
with no side files.)

What an add changes, exactly as the builder would:

  - each article of S, new, at articles/<pageid>.json (no records file, no reader page);
  - the index shard(s) the new titles land in, the rows merged and sorted as the builder sorts;
  - current.json: the counts, the index, record_set (the first set by set_id) and record_sets;
  - manifest.json;
  - and only when the store held no statement set before, the one change the builder makes to
    every other article of a build that holds one: `checked: true` and a `not_checked` count of
    0 in each by-status map, and a `not_checked` column of 0 on every index row. check_add proves
    each such article is its old bytes plus exactly that, and nothing else.

The policy: an article already in the store, by page id or by title, is never replaced, with one
exception. A set naming one is a Conflict, never published. The exception (``Located``): the
articles of ONE statement set of the store are replaced, all of them together, by the sealed record
set a locate run over that statement set produced. The statement set given must be the one the store
names (its SEAL.json's sha256), each article must still be byte for byte what that set built, and the
record set must state the same pages, revisions and passages (span, key, quote, kind, section, order),
every one of them and no other. A passage's prominence must be the same too, unless the record set was
challenged (its campaign is run:<run>+<challenge run>): a challenge may correct one. An article whose
cut published no statement has nothing to locate, so no record set holds it. The builder makes no page
of one; where an older build did, the page stays as it is and its statement set stays listed. For any
other statement set S and the record set L made from it,

    add(build(R + S, F), L in place of S) == build(R + L, F)

when F is empty. The live store's is not: its provenance and audit summary must describe every record set
of a build, so build(R + L, F) is refused until they describe L, and its signatures would give L's links
Lean types that an add does not. The tagging universe is the store's own, read from
its universe object by the sha256 current.json names and manifest.json records. A store whose
campaign is its one seal's (a single-set build) takes no add: a combined build has its own
campaign id, never a run token.

``attach`` gives articles of the store their marked revisions, the pages the reader shows
(build_store.py's --reader-html side file), which neither kind of add brings. Each is held to the
builder's own check (build_store.reader_entry) against the article and the records the store holds.
An article gains ``reader`` and nothing else of it changes. With H one side file for all of them,

    attach(build(R + L, F), H) == build(R + L, F + H)

but for the sha256 the articles and current.json give their side file (``supplements.reader_html``): it
stays the last full build's, and current.json's counts beside it are of every marked revision. An
article whose statements nothing has searched takes none: a record set replaces it only while it is
byte for byte what its statement set built.

    python3 scripts/articles/add_to_store.py --base <store dir> --statement-set <dir> ... --out <dir>
    python3 scripts/articles/add_to_store.py --base <store dir> --statement-set <dir> ... --out <dir> --check
    python3 scripts/articles/add_to_store.py --base <store dir> --located <record set> <statement set> --out <dir>

--out receives the whole new store (the base's untouched files copied, byte for byte).
Exit codes: 0 done, 1 --check found differences, 2 refused (the base or a set), 4 a conflict
(an article already in the store), 3 an internal error.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import build_store as bs  # noqa: E402

PREFIX = bs.STORE_PREFIX + "/"
CURRENT_KEY = PREFIX + "current.json"
MANIFEST_KEY = PREFIX + "manifest.json"

# The counts each side file adds to current.json's supplements entry (apply_supplements): the
# rest of the entry is the side file's identity, which every article of the build carries.
SUPPLEMENT_COUNTS = {"reader_html": ("articles", "passages", "marks"),
                     "passage_text": ("passages", "shown"),
                     "signatures": ("locations", "declarations")}


class Refused(ValueError):
    """The base store or a set cannot take part in an add; nothing was built."""


class Conflict(Refused):
    """A set names an article the store already holds. It is never published."""


class BaseRefused(Refused):
    """The base store itself is not as an add needs it (an object not its manifest, a shard of
    another schema): a problem of the store, never of the set being added."""


# ---- the base store ------------------------------------------------------------------------


class Base:
    """A built store's objects, each read on demand and held to its manifest.json by sha256.

    ``read(key)`` returns an object's bytes, or None when there is none. Every object read is
    checked against the manifest's entry (bytes and sha256), and current.json against the
    manifest's entry for it, so an add is only ever made on objects of one consistent version.
    """

    def __init__(self, read: Callable[[str], bytes | None]):
        self._read = read
        self._cache: dict[str, bytes] = {}
        data = read(MANIFEST_KEY)
        if data is None:
            raise BaseRefused(f"the base store has no {MANIFEST_KEY}")
        self.manifest_bytes = data
        self.manifest = _strict(data, MANIFEST_KEY)
        if self.manifest.get("schema") != bs.MANIFEST_SCHEMA or not isinstance(self.manifest.get("files"), dict):
            raise BaseRefused(f"{MANIFEST_KEY} is not a {bs.MANIFEST_SCHEMA} manifest")
        self.files: dict[str, dict] = self.manifest["files"]
        if bs.canonical(self.manifest) != data:
            raise BaseRefused(f"{MANIFEST_KEY} is not in the store's canonical encoding")
        self.current_bytes = self.get(CURRENT_KEY)
        self.current = _strict(self.current_bytes, CURRENT_KEY)
        if self.current.get("schema") != bs.CURRENT_SCHEMA:
            raise BaseRefused(f"{CURRENT_KEY} is not {bs.CURRENT_SCHEMA}")

    @classmethod
    def from_dir(cls, root: Path) -> "Base":
        root = Path(root)

        def read(key: str) -> bytes | None:
            path = root / key
            return path.read_bytes() if path.is_file() and not path.is_symlink() else None
        return cls(read)

    def get(self, key: str) -> bytes:
        if key in self._cache:
            return self._cache[key]
        entry = self.files.get(key)
        if not isinstance(entry, dict):
            raise BaseRefused(f"{key} is not listed in the base's {MANIFEST_KEY}")
        data = self.check(key, self._read(key))
        self._cache[key] = data
        return data

    def check(self, key: str, data: bytes | None) -> bytes:
        """``data``, read as ``key``, held to the manifest's entry for it (bytes and sha256). Reads
        ``files`` and nothing else of this object, so several threads may call it."""
        entry = self.files[key]
        if data is None:
            raise BaseRefused(f"{key} is listed in the base's {MANIFEST_KEY} but missing")
        if len(data) != entry.get("bytes") or bs.sha256_hex(data) != entry.get("sha256"):
            raise BaseRefused(f"{key} is not the object the base's {MANIFEST_KEY} lists (bytes or sha256 differ)")
        return data

    def held(self) -> dict[str, bytes]:
        """Every object read so far, each already held to the manifest."""
        return dict(self._cache)

    def json(self, key: str) -> dict:
        value = _strict(self.get(key), key)
        if bs.canonical(value) != self.get(key):
            raise BaseRefused(f"{key} is not in the store's canonical encoding")
        return value

    def article_keys(self) -> list[str]:
        return sorted(key for key in self.files if key.startswith(PREFIX + "articles/"))

    def shard_keys(self) -> list[str]:
        return [f"{PREFIX}index/{shard}.json" for shard in self.current.get("index", {}).get("shards", [])]


def _strict(data: bytes, what: str) -> dict:
    try:
        value = bs.strict_json(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BaseRefused(f"{what} is not UTF-8 JSON ({exc})") from None
    if not isinstance(value, dict):
        raise BaseRefused(f"{what} is not an object")
    return value


# ---- the add -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Located:
    """A sealed record set, and the statement set of the store its locate run was planned from."""
    record_set: Path
    statement_set: Path


@dataclass
class Added:
    """What an add writes: every new or changed object, current.json and manifest.json included."""
    objects: dict[str, bytes]
    new: list[str]                       # keys the base does not hold
    changed: list[str]                   # keys the base holds, with other bytes
    stamped: list[str] = field(default_factory=list)   # articles given checked/not_checked
    sets: list[dict] = field(default_factory=list)     # {set_id, seal_sha256, pageids, titles}
    replaced: list[str] = field(default_factory=list)  # articles a record set took the place of

    def tree(self, base: Base) -> dict[str, bytes]:
        """The whole new store, for a full comparison: the base's objects with these applied."""
        out = {key: base.get(key) for key in base.files}
        out[MANIFEST_KEY] = base.manifest_bytes
        out.update(self.objects)
        return out


def stamp_article(data: bytes) -> bytes:
    """A record-set article as the builder writes it in a build that holds a statement set."""
    view = json.loads(data)
    if "checked" in view:
        raise BaseRefused(f"article {view.get('pageid')} already says checked, in a store with no statement set")
    view["checked"] = True
    summary = view["summary"]
    _add_status(summary["by_status"])
    for bucket in summary["by_prominence"].values():
        _add_status(bucket["by_status"])
    return bs.canonical(view)


def unstamp_article(data: bytes) -> bytes:
    """The inverse of stamp_article, for the check: refuses anything but a stamped article."""
    view = json.loads(data)
    if view.get("checked") is not True:
        raise Refused(f"article {view.get('pageid')} is not stamped checked")
    del view["checked"]
    summary = view["summary"]
    for counts in [summary["by_status"], *(b["by_status"] for b in summary["by_prominence"].values())]:
        if counts.pop(bs.NOT_CHECKED, None) != 0:
            raise Refused(f"article {view.get('pageid')} has a not_checked count that is not 0")
    return bs.canonical(view)


def _add_status(counts: dict) -> None:
    if bs.NOT_CHECKED in counts:
        raise BaseRefused("a by-status map already counts not_checked, in a store with no statement set")
    counts[bs.NOT_CHECKED] = 0


def _set_entries(current: dict, manifest: dict) -> list[tuple[dict, str]]:
    """The base's sets: (current.json's record_sets entry, seal sha256), as the builder lists them."""
    entries = current.get("record_sets")
    shas = manifest.get("record_sets")
    if entries is None:
        entry = current.get("record_set")
        if not isinstance(entry, dict):
            raise BaseRefused(f"{CURRENT_KEY} names no record_set")
        entries, shas = [{**entry, "campaign": current.get("campaign")}], [manifest.get("record_set")]
    if (not isinstance(entries, list) or not isinstance(shas, list) or len(entries) != len(shas)
            or any(not isinstance(e, dict) or e.get("seal_sha256") != sha for e, sha in zip(entries, shas))):
        raise BaseRefused("current.json's record_sets and manifest.json's do not name the same sets")
    return list(zip(entries, shas))


def supplement_identity(current: dict) -> dict | None:
    """What every article of the base names as merged (apply_supplements), or None for no side file."""
    supplements = current.get("supplements")
    if supplements is None:
        return None
    if not isinstance(supplements, dict):
        raise BaseRefused("current.json's supplements is not an object")
    return {kind: {k: v for k, v in entry.items() if k not in SUPPLEMENT_COUNTS.get(kind, ())}
            for kind, entry in supplements.items()}


def built_sets(sets: list[Path], universe: dict, universe_bytes: bytes) -> list[bs.BuiltSet]:
    built = []
    for directory in sets:
        try:
            built.append(bs.build_statement_set(Path(directory), universe, universe_bytes))
        except bs.ArticlesError as exc:
            raise Refused(f"statement set {directory}:\n{exc}") from None
    return built


# What a record set's article, and each of its passages, must state as the statement article did.
# built_located holds the rest: a passage's prominence, which a challenge may correct, and its span,
# which only the records carry.
ARTICLE_IDENTITY = ("schema", "pageid", "title", "revision", "source_id", "wikidata", "assessment", "source",
                    "universe", "licence")
PASSAGE_IDENTITY = ("passage_key", "id", "item", "kind", "section", "quote", "quote_capped",
                    "passage_ends_in_suffix", "subject_uri")


def located_problems(old: dict, new: dict) -> list[str]:
    """Every way ``new`` is not the statement article ``old`` with the same passages, now searched."""
    where = f"page {old.get('pageid')} ({old.get('title')})"
    if old.get("checked") is not False or any(p["outcome"] != bs.OUTCOME_UNCHECKED for p in old["passages"]):
        return [f"{where}: the store's article is not an unsearched statement article"]
    out = [f"{where}: {key} differs from the store's" for key in ARTICLE_IDENTITY if old.get(key) != new.get(key)]
    if new.get("checked") is not True or any(p["outcome"] == bs.OUTCOME_UNCHECKED for p in new["passages"]):
        out.append(f"{where}: the new article still holds unsearched passages")
    before = {p["passage_key"]: p for p in old["passages"]}
    after = {p["passage_key"]: p for p in new["passages"]}
    missing = [p["item"] for key, p in before.items() if key not in after]
    if missing:
        out.append(f"{where}: {len(missing)} of its {len(before)} passages are not in the record set "
                   f"({', '.join(missing[:3])})")
    extra = [p["item"] for key, p in after.items() if key not in before]
    if extra:
        out.append(f"{where}: the record set holds {len(extra)} passages the store's article does not "
                   f"({', '.join(extra[:3])})")
    for key, p in before.items():
        wrong = [name for name in PASSAGE_IDENTITY if key in after and p.get(name) != after[key].get(name)]
        if wrong:
            out.append(f"{where}: {p['item']}: {', '.join(wrong)} differ")
    if not missing and not extra and list(before) != [p["passage_key"] for p in new["passages"]]:
        out.append(f"{where}: the passages are in another order, or one is there twice")
    return out


def built_located(base: Base, pair: Located, universe: dict, universe_bytes: bytes, identity: dict | None,
                  entries: list[tuple[dict, str]]) -> tuple[bs.BuiltSet, bs.BuiltSet]:
    """(the statement set, cut down to the articles replaced; the record set that replaces them), each
    rule of the module docstring checked."""
    [old] = built_sets([pair.statement_set], universe, universe_bytes)
    old_id = old.seal["set_id"]
    if old.seal_sha not in {sha for _, sha in entries}:
        raise Conflict(f"statement set {old_id} (seal {old.seal_sha[:12]}) is not in the store: it was replaced or "
                       "dropped already, or is another cut")
    validate, schema_error, _ = bs.schema_validator()
    try:
        new = bs.build_set(Path(pair.record_set), validate, schema_error, statements=True)
    except bs.ArticlesError as exc:
        raise Refused(f"record set {pair.record_set}:\n{exc}") from None
    problems = []
    if bs.canonical(new.universe) != universe_bytes:
        problems.append("its universe.json is not the store's universe")
    for entry, _ in entries:                    # combined_sets' rule: one schema and one status rule
        if entry.get("schema") != bs.STATEMENT_SET_SCHEMA and any(
                entry.get(key) != new.seal.get(key) for key in ("schema", "status_rule")):
            problems.append(f"its schema and status_rule are not {entry.get('set_id')}'s")
    news = {view["pageid"]: (view, records) for view, records in new.articles}
    pages = {view["pageid"] for view, _ in old.articles}
    needed = {view["pageid"] for view, _ in old.articles if view["passages"]}
    if not needed <= set(news) <= pages:
        problems.append(f"it covers pages {sorted(news)} and the statement set is of {sorted(pages)}: "
                        "a record set replaces every article of one statement set, and no other")
    old.articles = [(view, records) for view, records in old.articles if view["pageid"] in news]
    challenged = "+" in new.seal["campaign"]
    for view, _ in old.articles:
        pageid = view["pageid"]
        after, records = news[pageid]
        if identity is not None:
            view["supplements"] = {kind: dict(value) for kind, value in identity.items()}
        if base.get(f"{PREFIX}articles/{pageid}.json") != bs.canonical(view):
            problems.append(f"page {pageid}: the store's article is not what statement set {old_id} built")
        problems += located_problems(view, after)
        if not challenged:
            prominence = {p["passage_key"]: p["prominence"] for p in view["passages"]}
            problems += [f"page {pageid}: {p['item']}: prominence differs, and no challenge judged this record set"
                         for p in after["passages"] if prominence.get(p["passage_key"]) not in (None, p["prominence"])]
        span = {row["passage_key"]: row["span"] for row in old.statement_rows[pageid]}
        problems += [f"page {pageid}: {row['id']}: its span is not the statement's"
                     for row in bs.record_rows(records) if span.get(row["passage_key"]) not in (None, row["span"])]
    if problems:
        raise Refused(f"record set {new.seal['set_id']} does not replace statement set {old_id}:\n  "
                      + "\n  ".join(problems[:20]))
    return old, new


def pages_left(base: Base, pair: Located, seal_sha: str, replaced: set[int]) -> list[int]:
    """The articles of the pair's statement set that the store still holds once ``replaced`` are out. The store
    is asked, not the builder: it can hold a page of a cut with no published statement, where a later builder
    makes none."""
    left = []
    for line in (Path(pair.statement_set) / "sources.jsonl").read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        pageid = json.loads(line)["pageid"]
        key = f"{PREFIX}articles/{pageid}.json"
        if pageid not in replaced and key in base.files and base.json(key).get("record_set") == seal_sha:
            left.append(pageid)
    return left


def add(base: Base, sets: list[Path], located: Sequence[Located] = ()) -> Added:
    """The objects of base + ``sets``, or of base with each of ``located`` in place of its statement set
    (see the module docstring); Refused or Conflict when it cannot be."""
    if bool(sets) == bool(located):
        raise Refused("give statement sets to add, or record sets to put in place of theirs: one kind at a time")
    current, manifest = base.current, base.manifest
    campaign = current.get("campaign")
    entries = _set_entries(current, manifest)
    if (not isinstance(campaign, str) or not bs.CAMPAIGN_RE.match(campaign) or campaign.startswith("run:")):
        raise BaseRefused(f"the base store's campaign {str(campaign)[:80]!r} is one run's: a store built from one "
                      "set takes its seal's campaign, and a store of several needs a campaign id of its own. "
                      "Publish a combined build first")
    universe_key = f"{PREFIX}universes/{current.get('universe', {}).get('sha256')}.json"
    universe_bytes = base.get(universe_key)
    universe = base.json(universe_key)
    if universe.get("sha256") != current["universe"]["sha256"]:
        raise BaseRefused(f"{universe_key} is not the universe current.json names")

    shard_keys = base.shard_keys()
    shards = {key: base.json(key) for key in shard_keys}
    statements_before = None
    base_pages: dict[int, str] = {}
    base_titles: dict[str, str] = {}
    for key, shard in shards.items():
        fields = shard.get("fields")
        if shard.get("schema") != bs.INDEX_SCHEMA or fields not in (bs.INDEX_FIELDS, bs.STATEMENT_INDEX_FIELDS):
            raise BaseRefused(f"{key} is not a v1 index shard this builder writes")
        has = fields == bs.STATEMENT_INDEX_FIELDS
        if statements_before not in (None, has):
            raise BaseRefused("the base's index shards disagree on whether the store holds a statement set")
        statements_before = has
        for row in shard["articles"]:
            base_pages[row[1]] = row[0]
            base_titles[bs.title_key(row[0])] = row[0]
    if statements_before is None:
        raise BaseRefused("the base store lists no index shard")
    if len(base_pages) != current.get("index", {}).get("entries"):
        raise BaseRefused("the base's index shards do not list current.json's entries")

    identity = supplement_identity(current)
    built = built_sets(sets, universe, universe_bytes)
    swaps = [built_located(base, pair, universe, universe_bytes, identity, entries) for pair in located]
    if len({old.seal_sha for old, _ in swaps}) != len(swaps):
        raise Refused("two record sets for one statement set")
    built += [new for _, new in swaps]
    replaced = {view["pageid"] for old, _ in swaps for view, _ in old.articles}
    # A statement set leaves the store with the last of its articles.
    gone = {old.seal_sha for pair, (old, _) in zip(located, swaps)
            if not pages_left(base, pair, old.seal_sha, replaced)}
    entries = [(entry, sha) for entry, sha in entries if sha not in gone]
    # The same conflicts the builder refuses (combined_sets), and an article already in the store.
    ids = {entry.get("set_id") for entry, _ in entries}
    shas = {sha for _, sha in entries}
    seen_pages: dict[int, str] = {}
    seen_titles: dict[str, str] = {}
    conflicts, problems = [], []
    for item in built:
        set_id = item.seal["set_id"]
        if set_id in ids:
            problems.append(f"set {set_id}: set_id is already in the store")
        if item.seal_sha in shas:
            problems.append(f"set {set_id}: its SEAL.json is already in the store")
        ids.add(set_id)
        shas.add(item.seal_sha)
        for view, _ in item.articles:
            pageid, title = view["pageid"], view["title"]
            if pageid in replaced:
                continue                        # the same page and title, which built_located checked
            if pageid in base_pages or f"{PREFIX}articles/{pageid}.json" in base.files:
                conflicts.append(f"statement set {set_id}: page {pageid} ({title}) is already in the store")
            elif bs.title_key(title) in base_titles:
                conflicts.append(f"statement set {set_id}: title {title!r} is already in the store "
                                 f"(as {base_titles[bs.title_key(title)]!r})")
            other = seen_pages.setdefault(pageid, set_id)
            if other != set_id:
                problems.append(f"statement set {set_id}: page {pageid} is also in {other}")
            other = seen_titles.setdefault(bs.title_key(title), set_id)
            if other != set_id:
                problems.append(f"statement set {set_id}: title {title!r} has a title key also in {other}")
    if conflicts:
        raise Conflict("an article already in the store is never replaced:\n  " + "\n  ".join(conflicts))
    if problems:
        raise Refused("\n".join(problems))

    objects: dict[str, bytes] = {}
    stamped: list[str] = []
    if not statements_before:
        for key in base.article_keys():
            objects[key] = stamp_article(base.get(key))
            stamped.append(key)
        for shard in shards.values():
            shard["fields"] = list(bs.STATEMENT_INDEX_FIELDS)
            for row in shard["articles"]:
                row.append(0)
    touched = set(shard_keys) if not statements_before else set()

    counts = json.loads(json.dumps(current["counts"]))
    if not statements_before:
        _add_status(counts["by_status"])
        for bucket in counts["by_prominence"].values():
            _add_status(bucket["by_status"])
        for bucket in counts["by_importance"].values():
            _add_status(bucket["by_status"])
    for shard in shards.values():               # a replaced article's row and counts go, then come back anew
        shard["articles"] = [row for row in shard["articles"] if row[1] not in replaced]
    for old, _ in swaps:
        for view, _ in old.articles:
            _count(counts, view["summary"], (view["assessment"] or {}).get("importance"), sign=-1)
    new_entries = []
    for item in built:
        new_entries.append(({**bs.record_set_entry(item.seal, item.seal_sha), "campaign": item.seal["campaign"]},
                            item.seal_sha))
        for view, records in item.articles:
            if identity is not None:
                view["supplements"] = {kind: dict(value) for kind, value in identity.items()}
            pageid = view["pageid"]
            objects[f"{PREFIX}articles/{pageid}.json"] = bs.canonical(view)
            if records is not None:
                objects[f"{PREFIX}records/{pageid}.jsonl"] = records
            summary = view["summary"]
            importance = (view["assessment"] or {}).get("importance")
            located_in = [lib["id"] for lib in universe["libraries"]
                          if summary["by_library"].get(lib["id"], {}).get("passages")]
            key = f"{PREFIX}index/{bs.title_shard(view['title'])}.json"
            shard = shards.setdefault(key, {"schema": bs.INDEX_SCHEMA, "shard": bs.title_shard(view["title"]),
                                            "fields": list(bs.STATEMENT_INDEX_FIELDS), "articles": []})
            shard["articles"].append(
                [view["title"], pageid, view["revision"], summary["passages"],
                 *[summary["by_status"][s] for s in bs.SUMMARY_STATUSES], importance, located_in,
                 summary["by_status"][bs.NOT_CHECKED]])
            touched.add(key)
            _count(counts, summary, importance)
    for key in sorted(touched):
        shard = shards[key]
        shard["articles"].sort(key=lambda row: (bs.title_key(row[0]), row[1]))
        data = bs.canonical({"schema": bs.INDEX_SCHEMA, "shard": shard["shard"], "fields": shard["fields"],
                             "articles": shard["articles"]})
        if len(data) > bs.MAX_INDEX_SHARD_BYTES:
            raise Refused(f"index shard {shard['shard']} would be {len(data)} bytes; the v1 store caps a shard at "
                          f"{bs.MAX_INDEX_SHARD_BYTES}")
        objects[key] = data

    ordered = sorted(entries + new_entries, key=lambda pair: pair[0]["set_id"])
    new_current = dict(current)
    new_current["counts"] = counts
    new_current["index"] = {"hex": bs.INDEX_HEX,
                            "shards": sorted(key[len(PREFIX + "index/"):-len(".json")] for key in shards),
                            "entries": len(base_pages) - len(replaced) + sum(len(item.articles) for item in built)}
    first = dict(ordered[0][0])
    del first["campaign"]
    new_current["record_set"] = first
    new_current["record_sets"] = [entry for entry, _ in ordered]
    objects[CURRENT_KEY] = bs.canonical(new_current)

    objects[MANIFEST_KEY] = _manifest(base, objects, record_set=ordered[0][1],
                                      record_sets=[sha for _, sha in ordered])

    new = sorted(key for key in objects if key not in base.files and key != MANIFEST_KEY)
    changed = sorted(key for key in objects if key in base.files or key == MANIFEST_KEY)
    described = [{"set_id": item.seal["set_id"], "seal_sha256": item.seal_sha, "campaign": item.seal["campaign"],
                  "pageids": [view["pageid"] for view, _ in item.articles],
                  "titles": [view["title"] for view, _ in item.articles],
                  "statements": sum(view["summary"]["passages"] for view, _ in item.articles)}
                 for item in built]
    return Added(objects=objects, new=new, changed=changed, stamped=stamped, sets=described,
                 replaced=sorted(f"{PREFIX}articles/{pageid}.json" for pageid in replaced))


def _manifest(base: Base, objects: Mapping[str, bytes], **changes: object) -> bytes:
    """The base's manifest.json with ``objects`` listed as they are now, and ``changes`` to its other fields."""
    files = base.files | {key: {"bytes": len(data), "sha256": bs.sha256_hex(data)} for key, data in objects.items()}
    return bs.canonical({**base.manifest, **changes, "files": dict(sorted(files.items()))})


def _count(totals: dict, summary: dict, importance: str | None, sign: int = 1) -> None:
    """One article's summary into current.json's counts, as build_store.build counts it. ``sign`` -1
    takes a statement article's out again (nothing was found for it, so it counts in no library)."""
    totals["articles"] += sign
    totals["passages"] += sign * summary["passages"]
    totals["locations"] += sign * summary["locations"]
    totals["related"] += sign * summary["related"]
    for status, count in summary["by_status"].items():
        totals["by_status"][status] += sign * count
    for prominence, counts in summary["by_prominence"].items():
        totals["by_prominence"][prominence]["passages"] += sign * counts["passages"]
        for status, count in counts["by_status"].items():
            totals["by_prominence"][prominence]["by_status"][status] += sign * count
    for lib, counts in summary["by_library"].items():
        entry = totals["by_library"].setdefault(lib, {"articles": 0, "passages": 0, "locations": 0,
                                                      "complete": 0, "incomplete": 0, "related": 0})
        entry["articles"] += 1 if counts["passages"] else 0
        for key in ("passages", "locations", "complete", "incomplete", "related"):
            entry[key] += counts[key]
    bucket = totals["by_importance"].setdefault(
        importance or "unknown", {"articles": 0, "passages": 0, "by_status": bs._status_counts(True)})
    bucket["articles"] += sign
    bucket["passages"] += sign * summary["passages"]
    for status, count in summary["by_status"].items():
        bucket["by_status"][status] += sign * count


# ---- the marked revisions ------------------------------------------------------------------


def attach(base: Base, entries: Mapping[str, object]) -> Added:
    """The objects of base with the marked revision ``entries`` (a --reader-html side file's ``articles``)
    gives each article (see the module docstring); Refused, naming the first 20 problems, when one does not check."""
    readers: dict[int, tuple[dict, bytes]] = {}
    problems = [] if entries else ["the side file names no article"]
    for name, entry in sorted(entries.items()):
        key = f"{PREFIX}articles/{name}.json"
        if key not in base.files:
            problems.append(f"page {name}: not in the store")
            continue
        view = base.json(key)
        where = f"page {name} ({view['title']})"
        if view.get("checked") is False:
            problems.append(f"{where}: nothing has searched for its statements. Put its record set in first (locate)")
            continue
        rows = bs.record_rows(base.get(f"{PREFIX}records/{name}.jsonl"))
        reader, data, _, found = bs.reader_entry(entry, view, rows)
        problems += [f"{where}: {message}" for message in found]
        if reader is not None:
            readers[view["pageid"]] = (reader, data)
    if problems:
        more = [f"and {len(problems) - 20} more"] if len(problems) > 20 else []
        raise Refused("the marked revisions do not check out:\n  " + "\n  ".join(problems[:20] + more))
    return with_readers(base, readers)


def with_readers(base: Base, readers: Mapping[int, tuple[dict, bytes]]) -> Added:
    """The objects of base with each article of ``readers`` (page id -> its ``reader`` and the file it names,
    both checked already) given them: only what differs, with current.json and manifest.json."""
    objects: dict[str, bytes] = {}
    current = json.loads(base.current_bytes)
    counts = (current.get("supplements") or {}).get("reader_html")
    described = {"pageids": [], "titles": []}
    for pageid, (reader, data) in sorted(readers.items()):
        key = f"{PREFIX}articles/{pageid}.json"
        view = base.json(key)
        before = view.get("reader")
        if counts is not None:
            counts["articles"] += before is None
            for count in ("passages", "marks"):
                counts[count] += reader[count] - (before[count] if before else 0)
        described["pageids"].append(pageid)
        described["titles"].append(view["title"])
        for name, value in ((key, bs.canonical({**view, "reader": reader})), (f"{PREFIX}reader/{pageid}.html", data)):
            if base.files.get(name) != {"bytes": len(value), "sha256": bs.sha256_hex(value)}:
                objects[name] = value
    objects[CURRENT_KEY] = bs.canonical(current)
    objects[MANIFEST_KEY] = _manifest(base, objects)
    return Added(objects=objects, new=sorted(key for key in objects if key not in base.files and key != MANIFEST_KEY),
                 changed=sorted(key for key in objects if key in base.files or key == MANIFEST_KEY), sets=[described])


# ---- the check -----------------------------------------------------------------------------


def check_add(base: Base, sets: list[Path], objects: dict[str, bytes],
              located: Sequence[Located] = ()) -> list[str]:
    """Every way ``objects`` is not exactly what add gives; an empty list means it is.

    It rebuilds the add from the base's objects and the sets and compares byte for byte, and
    holds the result to the policy on its own terms: no object of the base is dropped, every
    changed object is one the base holds and every new one is not, every manifest entry of an
    object the add did not write is the base's own, and an existing article changed only by the
    stamp (checked: true and zero not_checked counts) and nothing else, or, when a record set
    takes its statement set's place, is the same passages, now searched (located_problems).
    """
    problems: list[str] = []
    try:
        again = add(base, sets, located)
    except Refused as exc:
        return [f"the add does not rebuild: {exc}"]
    for key in sorted(set(again.objects) | set(objects)):
        if key not in objects:
            problems.append(f"missing: {key}")
        elif key not in again.objects:
            problems.append(f"unexpected: {key}")
        elif objects[key] != again.objects[key]:
            problems.append(f"differs: {key}")
    manifest = objects.get(MANIFEST_KEY)
    if manifest is None:
        return problems + [f"missing: {MANIFEST_KEY}"]
    files = json.loads(manifest)["files"]
    for key, entry in base.files.items():
        if key not in files:
            problems.append(f"dropped: {key} is in the base and not in the new manifest")
        elif key not in objects and files[key] != entry:
            problems.append(f"changed entry: {key}'s manifest entry is not the base's, and the add did not write it")
    for key, data in objects.items():
        if key.startswith(PREFIX + "articles/") and key in base.files:
            try:
                if key in again.replaced:
                    problems += [f"replaced: {key}: {p}" for p in located_problems(base.json(key), json.loads(data))]
                elif unstamp_article(data) != base.get(key):
                    problems.append(f"replaced: {key} changes more than checked and not_checked")
            except (Refused, KeyError, ValueError, TypeError) as exc:
                problems.append(f"replaced: {key} is an existing article changed ({exc})")
        if key != MANIFEST_KEY and files.get(key) != {"bytes": len(data), "sha256": bs.sha256_hex(data)}:
            problems.append(f"manifest: {key} is not listed with its bytes and sha256")
    return problems


# ---- the command ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    problem = bs.interpreter_problem()
    if problem:
        print(f"add_to_store: {problem}; nothing was written", file=sys.stderr)
        return 3
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", type=Path, required=True, help="the built store directory (holds articles/v1/)")
    parser.add_argument("--statement-set", type=Path, action="append", default=[],
                        help="a sealed statement set directory; repeatable")
    parser.add_argument("--located", type=Path, nargs=2, action="append", default=[],
                        metavar=("RECORD_SET", "STATEMENT_SET"),
                        help="a sealed record set and the statement set of the store it was made from, which it "
                             "replaces; repeatable")
    parser.add_argument("--out", type=Path, required=True, help="where the new store is written (or checked)")
    parser.add_argument("--check", action="store_true", help="compare --out with the add; write nothing")
    args = parser.parse_args(argv)
    try:
        base = Base.from_dir(args.base)
        added = add(base, args.statement_set, [Located(*pair) for pair in args.located])
        tree = added.tree(base)
        if args.check:
            differences = bs.check_tree(args.out, tree)
            for line in differences:
                print(f"add_to_store --check: {line}", file=sys.stderr)
            if differences:
                return 1
            print(f"add_to_store --check: {args.out} matches ({len(tree)} files)")
            return 0
        bs.write_tree(args.out, tree, replace=False)
    except Conflict as exc:
        print(f"add_to_store: CONFLICT, nothing was written: {exc}", file=sys.stderr)
        return 4
    except (Refused, bs.ArticlesError) as exc:
        print(f"add_to_store: refused, nothing was written: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"add_to_store: internal error, nothing was written ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 3
    print(f"add_to_store: wrote {len(tree)} files under {args.out / bs.STORE_PREFIX} "
          f"({len(added.new)} new, {len(added.changed)} changed, {len(added.stamped)} stamped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
