#!/usr/bin/env python3
"""Plan and build a wave of extraction packages, and the kit that publishes it.

The coordinator's tool for ``extract.py``'s packages, a wave at a time:

1. **Which articles.** The WikiProject Mathematics list the repository keeps,
   ``catalog/data/articles.jsonl``, in its own priority order (``catalog/README.md``):
   tier 1 is the pilot slice, class FA, A, GA or B at Top or High importance; tier 2 is
   B at Mid and C at Top or High; then everything else. Inside a tier, Top before High
   before Mid before Low, then FA before A, GA, B, C, Start and Stub, then the
   catalog's own order. Biographies, missing articles and pages a flag marks as no
   concept article are left out, and so is every page ``--exclude`` names (a file of
   page ids or source ids, one a line, or an earlier wave's ``wave.json``): the
   earlier batches, earlier waves, and the list of WikiProject Mathematics pages that are
   not mathematics proper (prizes, lectures, contests, journals, organisations, software,
   and a few pages read one by one), which ``exclude_nonmath.py`` writes from the catalog
   and ``waves/nonmath-reviewed.txt`` into the wave's inputs as ``exclude-nonmath.txt``.
   ``--defer`` takes the same kind of file for pages left out of this wave only, not
   excluded (``waves/deferred.txt``: the single integers, physics proper); ``wave.json``
   lists them as deferred, for a later wave to decide. Each article is cut at the revision
   the sourceset pins for it (``Manifest.preferred``).
2. **Fetch and render** what the sourceset does not hold yet, through
   ``fetch_sources.py --execute`` — the one command of this pipeline that may fetch,
   with its own pace and retries — in batches, and only with ``--fetch``.
3. **Pack** by size, in priority order: at most ``--articles`` articles (6) and
   ``--max-package-text`` characters (60,000) a package, an article measured as the gate
   measures it, in characters of its ``layer.txt`` (``layer_chars``: every span the gate
   checks is an offset into it). Measured on WikiLean's own machine, a package of 49,000 characters
   took 16 min 50 s and $4.60 at API prices, so a full one is usually under half an
   hour. An article longer than ``--max-article-text`` (60,000) is deferred to a wave
   planned for it, and listed.
4. **Build and check** each package (``publish_package.publish_extract`` and
   ``check_envelope``: every offline check, the contributor's free first step included).
5. **The kit** (``<out>/publish-kit/``): what the operator's own publishing script takes
   as it is, ``packages/<run>.envelope.json`` and ``packages/<run>.register.json`` (the
   body ``POST /api/packages`` reads, from which that script builds the Worker's own
   INSERT, write brake included), with ``envelopes.tsv``, ``expected.json`` (what each
   row must read once published), ``SHA256SUMS``, the bundle's MANIFEST.json and a
   README giving the exact sequence. Nothing here uploads or publishes anything.
6. **The record** (``<out>/wave.json``): the packages and their articles, the deferred
   and the left-out articles in full, and the argv and the sha256 of every input, so the
   wave can be built again from it.

    python3 scripts/pipeline/contribute/plan_wave.py --wave w1 --out <dir> \\
        --sourceset <dir> --universe <file> --bundle-dir <dir> \\
        --producer-commit <40 hex> --created <ISO 8601 Z> [--exclude <file> ...] \\
        [--defer <file> ...] [--catalog catalog/data/articles.jsonl] \\
        [--packages 20] [--articles 6] [--max-package-text 60000] \
        [--max-article-text 60000] [--fetch]

Exit codes: 0 built (or, without --fetch, nothing left to fetch), 2 refused, 3 failed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
CHECKOUT = PIPELINE.parents[1]
for _path in (str(HERE), str(PIPELINE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import extract as extract_mod  # noqa: E402
import package as package_mod  # noqa: E402

WAVE_SCHEMA = "wikilean.contribute.extract-wave/1"
CATALOG = CHECKOUT / "catalog" / "data" / "articles.jsonl"
FETCH = PIPELINE / "fetch_sources.py"
IMPORTANCE = ("Top", "High", "Mid", "Low")
CLASSES = ("FA", "A", "GA", "B", "C", "Start", "Stub")
TIER_1 = (frozenset({"FA", "A", "GA", "B"}), frozenset({"Top", "High"}))
TIER_2 = frozenset({("B", "Mid"), ("C", "Top"), ("C", "High")})
#: How many articles one fetch call asks for: one sourceset version each.
FETCH_BATCH = 40


class WaveProblem(ValueError):
    """An input a wave cannot be planned from, named."""


def tier(row: dict) -> int:
    """The catalog's priority tier of an article (``catalog/README.md``): 1, 2 or 3."""
    if row.get("class") in TIER_1[0] and row.get("importance") in TIER_1[1]:
        return 1
    if (row.get("class"), row.get("importance")) in TIER_2:
        return 2
    return 3


def priority(row: dict, position: int) -> tuple:
    rank = lambda value, order: order.index(value) if value in order else len(order)  # noqa: E731
    return (tier(row), rank(row.get("importance"), IMPORTANCE), rank(row.get("class"), CLASSES),
            position)


def excluded(paths: list[Path]) -> set[int]:
    """The page ids ``--exclude`` names: page ids, source ids, or an earlier wave.json."""
    out: set[int] = set()
    for path in paths:
        text = Path(path).read_text(encoding="utf-8")
        if text.lstrip().startswith("{"):
            wave = json.loads(text)
            out.update(int(row["pageid"]) for pkg in wave.get("packages") or []
                       for row in pkg.get("articles") or [])
            continue
        for line in text.splitlines():
            token = line.split("#", 1)[0].strip().split("\t")[0]
            if not token:
                continue
            if token.isdigit():
                out.add(int(token))
            elif token.count("-") >= 2 and token.rsplit("-", 2)[1].isdigit():
                out.add(int(token.rsplit("-", 2)[1]))
            else:
                raise WaveProblem(f"{path}: {token!r} is neither a page id nor a source id")
    return out


#: The reason wave.json gives a page ``--defer`` named.
DEFERRED_BY_LIST = "deferred (--defer): a later wave decides"


def candidates(catalog: list[dict], manifest, skip: set[int],
               defer: set[int] | frozenset = frozenset()) -> tuple[list[dict], list[dict]]:
    """``(articles in priority order, the ones left out with a reason)``.

    Each article is ``{pageid, title, class, importance, tier, source_id}``, its source the
    revision the sourceset prefers for the page.
    """
    import sourceset as sourceset_mod  # noqa: PLC0415

    preferred = manifest.preferred()
    picked, dropped = [], []
    ordered = sorted(enumerate(catalog), key=lambda pair: priority(pair[1], pair[0]))
    for _position, row in ordered:
        pageid = row.get("pageid")
        base = {"pageid": pageid, "title": row.get("title"), "class": row.get("class"),
                "importance": row.get("importance"), "tier": tier(row)}
        why = None
        if not isinstance(pageid, int):
            why = "no page id"
        elif pageid in skip:
            why = "excluded"
        elif pageid in defer:
            why = DEFERRED_BY_LIST
        elif row.get("is_human"):
            why = "a biography"
        elif row.get("article_missing"):
            why = "the article is missing"
        elif pageid not in preferred:
            why = "the sourceset pins no revision of it"
        else:
            entry = manifest.get(preferred[pageid])
            if not sourceset_mod.is_concept_article(entry):
                why = "a flag marks it as no concept article"
        if why:
            if why != "excluded" or tier(row) < 3:
                dropped.append({**base, "reason": why})
            continue
        picked.append({**base, "source_id": preferred[pageid]})
    return picked, dropped


def layer_chars(sourceset_dir: Path, source_id: str) -> int | None:
    """An article's size as the gate sees it: the characters (not bytes) of its layer.txt."""
    path = Path(sourceset_dir) / "sources" / source_id / "layer.txt"
    return len(path.read_text(encoding="utf-8")) if path.is_file() else None


def _fetch_call(sourceset_dir: Path, source_ids: list[str]) -> subprocess.CompletedProcess:
    argv = [sys.executable, str(FETCH), "--dir", str(sourceset_dir), "--execute"]
    for source in source_ids:
        argv += ["--source", source]
    return subprocess.run(argv, capture_output=True, text=True)


def fetch(sourceset_dir: Path, source_ids: list[str], *, log=print) -> dict[str, str]:
    """Fetch and render ``source_ids`` through fetch_sources.py --execute, a batch a call.

    A batch that fails is fetched again one article at a time (what was fetched before
    the failure is on disk and is not asked for again), so one revision Wikipedia will
    not serve leaves only itself out. Returns ``{source id: why}`` of those.
    """
    failed: dict[str, str] = {}
    for at in range(0, len(source_ids), FETCH_BATCH):
        batch = source_ids[at:at + FETCH_BATCH]
        log(f"  fetch    : {len(batch)} article(s) through fetch_sources.py --execute")
        done = _fetch_call(sourceset_dir, batch)
        if done.returncode == 0:
            log("  " + done.stdout.strip()[-300:])
            continue
        log(f"  fetch    : the batch stopped ({done.stderr.strip()[-200:]}); one at a time")
        for source in batch:
            one = _fetch_call(sourceset_dir, [source])
            if one.returncode != 0:
                failed[source] = (one.stderr.strip() or one.stdout.strip())[-300:]
                log(f"  left out : {source}: {failed[source][:160]}")
    return failed


def pack(articles: list[dict], *, packages: int, per_package: int, max_package_text: int,
         max_article_text: int) -> tuple[list[list[dict]], list[dict], bool]:
    """``(packages, deferred, full)``: articles packed in priority order, none reordered.

    A package closes when the next article would take it past ``per_package`` articles
    or ``max_package_text`` characters (``layer_chars``); an article over
    ``max_article_text`` is deferred.
    ``full`` is whether ``packages`` packages were closed with articles still to spare,
    so that more articles would change nothing.
    """
    out: list[list[dict]] = []
    deferred: list[dict] = []
    current: list[dict] = []
    for article in articles:
        size = article["layer_chars"]
        if size > max_article_text:
            deferred.append({**article, "reason": f"{size} characters of layer, over "
                                                  f"{max_article_text} for one round"})
            continue
        if current and (len(current) >= per_package
                        or sum(a["layer_chars"] for a in current) + size > max_package_text):
            out.append(current)
            current = []
            if len(out) >= packages:
                return out, deferred, True
        current.append(article)
    if current and len(out) < packages:
        out.append(current)
    return out, deferred, False


def run_id(wave: str, number: int) -> str:
    return f"ext-{wave}-{number:03d}"


def kit(out: Path, wave: str, built: list[dict], bundle_dir: Path) -> Path:
    """Write ``<out>/publish-kit/``, laid out for the operator's publish-packages.sh."""
    target = Path(out) / "publish-kit"
    if target.exists():
        shutil.rmtree(target)
    (target / "packages").mkdir(parents=True)
    (target / "bundle").mkdir()
    shutil.copyfile(Path(bundle_dir) / "MANIFEST.json", target / "bundle" / "MANIFEST.json")
    rows, expected = [], {}
    for item in built:
        body = item["registration"]
        run = body["run_id"]
        shutil.copyfile(item["envelope"], target / "packages" / f"{run}.envelope.json")
        (target / "packages" / f"{run}.register.json").write_text(
            json.dumps(body, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        rows.append(f"{run} {body['envelope_sha256']} {body['bytes']}\n")
        expected[run] = {**{key: body[key] for key in (
            "envelope_sha256", "bytes", "bundle_sha256", "universe_sha256", "index_sha256",
            "campaign", "mode", "tasks", "sources", "max_cost")}, "state": "open"}
    (target / "envelopes.tsv").write_text("".join(rows), encoding="utf-8")
    # The wave's runs for the intake container's publish pass, which publishes each accepted set
    # of them (scripts/articles/auto_publish.py); publish-wave.sh puts it in the articles bucket.
    (target / "enrollment.json").write_bytes(enrollment(wave, [item["registration"]["run_id"] for item in built]))
    (target / "expected.json").write_text(json.dumps(expected, indent=1, sort_keys=True) + "\n",
                                          encoding="utf-8")
    first = built[0]["registration"]
    script = KIT_SCRIPT
    for token, value in (("WAVE", wave), ("COUNT", str(len(built))),
                         ("BUNDLE", first["bundle_sha256"]),
                         ("UNIVERSE", first["universe_sha256"]),
                         ("COMMIT", built[0]["commit"]), ("FIRST", built[0]["run_id"]),
                         ("LAST", built[-1]["run_id"]),
                         ("CUT_RULE", str(extract_mod.STATEMENT_CUT_RULE))):
        script = script.replace(f"@{token}@", value)
    (target / "publish-wave.sh").write_text(script, encoding="utf-8")
    (target / "publish-wave.sh").chmod(0o755)
    (target / "README.md").write_text(KIT_README.format(
        wave=wave, count=len(built), bundle=first["bundle_sha256"],
        universe=first["universe_sha256"], commit=built[0]["commit"],
        first=built[0]["run_id"], last=built[-1]["run_id"],
        cut_rule=extract_mod.STATEMENT_CUT_RULE), encoding="utf-8")
    sums = sorted(p for p in target.rglob("*") if p.is_file())
    (target / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(target).as_posix()}\n"
        for p in sums), encoding="utf-8")
    return target


def enrollment(wave: str, runs: list[str]) -> bytes:
    """auto-publish/runs/<wave>.json, as auto_publish.enrollment writes it."""
    import sys  # noqa: PLC0415

    articles = str(HERE.parents[1] / "articles")
    if articles not in sys.path:
        sys.path.insert(0, articles)
    import auto_publish  # noqa: PLC0415

    return auto_publish.enrollment(wave, runs)


#: The kit's README (``str.format``) and publish-wave.sh (``@NAME@`` tokens), beside this file.
KIT_README = (HERE / "kit" / "README.md.in").read_text(encoding="utf-8")
KIT_SCRIPT = (HERE / "kit" / "publish-wave.sh.in").read_text(encoding="utf-8")


def build(*, wave: str, out: Path, sourceset_dir: Path, universe: Path, bundle_dir: Path,
          producer_commit: str, created: str, catalog: Path = CATALOG,
          exclude: list[Path] | None = None, defer: list[Path] | None = None,
          packages: int = 20, per_package: int = 6,
          max_package_text: int = 60_000, max_article_text: int = 60_000,
          max_cost: float | None = 40.0, do_fetch: bool = False,
          checkout: Path | None = None, argv: list[str] | None = None, log=print) -> dict:
    """Plan, fetch (with ``do_fetch``), pack, build, check, and write the kit; ``wave.json``.

    ``argv`` is the command line the wave was built with, recorded in ``wave.json`` with
    the sha256 of every input it read.
    """
    import publish_package  # noqa: PLC0415

    if not package_mod.SEGMENT.fullmatch(wave) or "-" in wave:
        raise WaveProblem(f"a wave is named by letters and digits, not {wave!r}")
    rows = [json.loads(line) for line in Path(catalog).read_text(encoding="utf-8").splitlines()
            if line.strip()]
    pin, manifest = extract_mod.sourceset_pin(sourceset_dir)
    ordered, dropped = candidates(rows, manifest, excluded(list(exclude or [])),
                                  excluded(list(defer or [])))
    log(f"wave {wave}: {len(ordered)} candidate article(s) in priority order "
        f"(sourceset {pin['id']}, version {manifest.version})")
    chosen: list[list[dict]] = []
    deferred: list[dict] = []
    unfetched: dict[str, str] = {}
    for _round in range(64):
        ordered = [a for a in ordered if a["source_id"] not in unfetched]
        sized = []
        for article in ordered:
            size = layer_chars(sourceset_dir, article["source_id"])
            if size is None:
                break
            sized.append({**article, "layer_chars": size})
        chosen, deferred, full = pack(sized, packages=packages, per_package=per_package,
                                      max_package_text=max_package_text,
                                      max_article_text=max_article_text)
        if full or len(sized) == len(ordered):
            break
        missing = [a["source_id"] for a in ordered[len(sized):len(sized) + FETCH_BATCH]]
        if not do_fetch:
            raise WaveProblem(f"{len(missing)}+ article(s) in priority order are not fetched yet "
                              f"(the first: {', '.join(missing[:3])}); run again with --fetch")
        unfetched.update(fetch(sourceset_dir, missing, log=log))
        pin, manifest = extract_mod.sourceset_pin(sourceset_dir)
    if not chosen:
        raise WaveProblem("no article to pack")
    out = Path(out)
    (out / "envelopes").mkdir(parents=True, exist_ok=True)
    built = []
    for number, group in enumerate(chosen, 1):
        run = run_id(wave, number)
        envelope = out / "envelopes" / f"{run}.json"
        plan_dir = out / "plans" / run
        if plan_dir.exists():
            shutil.rmtree(plan_dir)
        manifest_out = publish_package.publish_extract(
            run_id=run, sourceset_dir=sourceset_dir,
            source_ids=[a["source_id"] for a in group], universe=universe,
            bundle_dir=bundle_dir, producer_commit=producer_commit, out=envelope,
            plan_dir=plan_dir, max_cost=max_cost, created=created)
        problems = publish_package.check_envelope(envelope, bundle_dir=bundle_dir,
                                                  checkout=checkout, log=lambda _line: None)
        if problems:
            raise WaveProblem(f"{run} does not pass its own checks: " + "; ".join(problems[:5]))
        data = envelope.read_bytes()
        built.append({"run_id": run, "envelope": str(envelope), "commit": producer_commit,
                      "registration": publish_package.registration(data),
                      "articles": group,
                      "layer_chars": sum(a["layer_chars"] for a in group),
                      "sourceset": manifest_out["seal"]["statement_set"]["sourceset"]})
        log(f"  {run}: {len(group)} article(s), {built[-1]['layer_chars']} characters, "
            f"{len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()[:12]} — checked")
    kit_dir = kit(out, wave, built, bundle_dir)
    def sha_of(path: Path) -> str:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    record = {"schema": WAVE_SCHEMA, "wave": wave, "created": created,
              "producer_commit": producer_commit, "sourceset": pin,
              "argv": list(argv) if argv is not None else None,
              "inputs": {"catalog": {"path": str(catalog), "sha256": sha_of(catalog)},
                         "exclude": [{"path": str(path), "sha256": sha_of(path)}
                                     for path in exclude or []],
                         "defer": [{"path": str(path), "sha256": sha_of(path)}
                                   for path in defer or []],
                         "universe": {"path": str(universe), "sha256": sha_of(universe)},
                         "bundle_manifest": {"path": str(Path(bundle_dir) / "MANIFEST.json"),
                                             "sha256": sha_of(Path(bundle_dir) / "MANIFEST.json")},
                         "sourceset": pin},
              "bundle_sha256": built[0]["registration"]["bundle_sha256"],
              "universe_sha256": built[0]["registration"]["universe_sha256"],
              "rules": {"articles": per_package, "max_package_text": max_package_text,
                        "max_article_text": max_article_text, "packages": packages},
              "packages": [{"run_id": item["run_id"], "envelope_sha256":
                            item["registration"]["envelope_sha256"],
                            "bytes": item["registration"]["bytes"],
                            "layer_chars": item["layer_chars"], "articles": item["articles"]}
                           for item in built],
              "deferred": deferred,
              "unfetched": [{"source_id": source, "reason": why}
                            for source, why in sorted(unfetched.items())],
              "left_out": [row for row in dropped if row["reason"] != "excluded"]}
    (out / "wave.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n",
                                   encoding="utf-8")
    with (out / "articles.tsv").open("w", encoding="utf-8") as handle:
        handle.write("package\tsource_id\ttitle\tclass\timportance\ttier\tlayer_chars\n")
        for item in built:
            for a in item["articles"]:
                handle.write(f"{item['run_id']}\t{a['source_id']}\t{a['title']}\t{a['class']}\t"
                             f"{a['importance']}\t{a['tier']}\t{a['layer_chars']}\n")
    log(f"wave {wave}: {len(built)} package(s), "
        f"{sum(len(i['articles']) for i in built)} article(s); kit in {kit_dir}")
    return record


def recorded_argv(argv: list[str], catalog: Path) -> list[str]:
    """The command line wave.json records: as given, with ``--catalog`` named when it was
    the default, so a rebuild from the record reads the same catalog, not the checkout's."""
    if "--catalog" in argv or any(arg.startswith("--catalog=") for arg in argv):
        return list(argv)
    return [*argv, "--catalog", str(Path(catalog).resolve())]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wave", required=True, help="the wave's name, e.g. w1 (run ids ext-w1-001…)")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sourceset", required=True, type=Path,
                        help="a sourceset directory that pins every WikiProject Mathematics page "
                             "(wpm3), which --fetch extends")
    parser.add_argument("--universe", required=True, type=Path)
    parser.add_argument("--bundle-dir", required=True, type=Path,
                        help="a directory holding the live index bundle's MANIFEST.json")
    parser.add_argument("--producer-commit", required=True)
    parser.add_argument("--created", required=True, help="ISO 8601 UTC ending in Z")
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument("--exclude", type=Path, action="append", default=[],
                        help="page ids or source ids to leave out, one a line, or an earlier "
                             "wave's wave.json (repeatable)")
    parser.add_argument("--defer", type=Path, action="append", default=[],
                        help="page ids or source ids to leave out of this wave only, listed in "
                             "wave.json as deferred (repeatable)")
    parser.add_argument("--packages", type=int, default=20)
    parser.add_argument("--articles", type=int, default=extract_mod.DEFAULT_ARTICLES,
                        help="at most this many articles a package (K)")
    parser.add_argument("--max-package-text", type=int, default=60_000,
                        help="at most this many characters of layer a package")
    parser.add_argument("--max-article-text", type=int, default=60_000,
                        help="an article with more characters of layer than this is deferred")
    parser.add_argument("--max-cost", type=float, default=40.0)
    parser.add_argument("--fetch", action="store_true",
                        help="fetch and render what the sourceset lacks (fetch_sources.py --execute)")
    args = parser.parse_args(argv)
    try:
        build(wave=args.wave, out=args.out, sourceset_dir=args.sourceset, universe=args.universe,
              bundle_dir=args.bundle_dir, producer_commit=args.producer_commit,
              created=args.created, catalog=args.catalog, exclude=args.exclude, defer=args.defer,
              packages=args.packages, per_package=args.articles,
              max_package_text=args.max_package_text, max_article_text=args.max_article_text,
              max_cost=args.max_cost, do_fetch=args.fetch,
              argv=recorded_argv(sys.argv[1:] if argv is None else list(argv), args.catalog))
    except (WaveProblem, extract_mod.ExtractProblem, package_mod.PackageProblem) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"the wave failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
