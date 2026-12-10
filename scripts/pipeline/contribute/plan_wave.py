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
   page ids or source ids, one a line, or an earlier wave's ``wave.json``). Each
   article is cut at the revision the sourceset pins for it (``Manifest.preferred``).
2. **Fetch and render** what the sourceset does not hold yet, through
   ``fetch_sources.py --execute`` — the one command of this pipeline that may fetch,
   with its own pace and retries — in batches, and only with ``--fetch``.
3. **Pack** in priority order: at most ``--articles`` articles (6) and
   ``--max-package-text`` characters of reading copy (60,000, about an hour of a Pro or
   Max plan at batch 2's pace) a package; an article longer than
   ``--max-article-text`` (45,000) is deferred to a wave planned for it, and listed.
4. **Build and check** each package (``publish_package.publish_extract`` and
   ``check_envelope``: every offline check, the contributor's free first step included).
5. **The kit** (``<out>/publish-kit/``): the envelopes, the bundle's MANIFEST.json, the
   SQL that publishes them, what the rows must read afterwards and ``publish.sh``, which
   the operator runs from a WikiLean checkout on their own machine. Nothing here
   publishes anything.

    python3 scripts/pipeline/contribute/plan_wave.py --wave w1 --out <dir> \\
        --sourceset <dir> --universe <file> --bundle-dir <dir> \\
        --producer-commit <40 hex> --created <ISO 8601 Z> [--exclude <file> ...] \\
        [--packages 20] [--articles 6] [--fetch]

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


def candidates(catalog: list[dict], manifest, skip: set[int]) -> tuple[list[dict], list[dict]]:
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


def text_bytes(sourceset_dir: Path, source_id: str) -> int | None:
    path = Path(sourceset_dir) / "sources" / source_id / "text.txt"
    return path.stat().st_size if path.is_file() else None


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
    or ``max_package_text`` characters; an article over ``max_article_text`` is deferred.
    ``full`` is whether ``packages`` packages were closed with articles still to spare,
    so that more articles would change nothing.
    """
    out: list[list[dict]] = []
    deferred: list[dict] = []
    current: list[dict] = []
    for article in articles:
        size = article["text_bytes"]
        if size > max_article_text:
            deferred.append({**article, "reason": f"{size} characters of reading copy, over "
                                                  f"{max_article_text} for one round"})
            continue
        if current and (len(current) >= per_package
                        or sum(a["text_bytes"] for a in current) + size > max_package_text):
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


PUBLISH_SH = r"""#!/usr/bin/env bash
# Publish wave {wave}'s {count} extraction packages. Run it from the top of a WikiLean
# checkout on the operator's machine, never from the machine that built them:
#
#   bash <this kit>/publish.sh --account-id <32 hex> [--credentials-file <0600 file>] \
#        [--backups wiki/backups] [--execute]
#
# Without --execute it checks everything and changes nothing. With it, in order:
#  1. a D1 backup younger than an hour is required (wiki/scripts/backup-d1.sh writes one);
#  2. every envelope is checked offline by this checkout (publish_package.py --check:
#     the bucket's reader, the contributor's, the Worker's registration rules, the gate
#     code held to its producer commit on origin/main, the contributor's free first step);
#  3. each envelope is uploaded to wikilean-contrib (upload_contrib.py package, which reads
#     the object back by size and ETag) and read back once more by a dry run;
#  4. publish.sql INSERTs the packages, each only while its bundle is live (wrangler d1);
#  5. the rows are read back and held to expected.json.
# The claims lever is not touched: new claims start only once it is open.
set -euo pipefail
KIT="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
ACCOUNT="" CREDS=() BACKUPS="wiki/backups" EXECUTE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --account-id) ACCOUNT="$2"; shift 2 ;;
    --credentials-file) CREDS=(--credentials-file "$2"); shift 2 ;;
    --backups) BACKUPS="$2"; shift 2 ;;
    --execute) EXECUTE=1; shift ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
[[ "$ACCOUNT" =~ ^[0-9a-f]{{32}}$ ]] || {{ echo "--account-id <32 hex> is required" >&2; exit 2; }}
[ -f scripts/pipeline/contribute/publish_package.py ] && [ -d wiki ] || {{
  echo "run this from the top of a WikiLean checkout" >&2; exit 2; }}
grep -q -- '--check' scripts/pipeline/contribute/publish_package.py || {{
  echo "this checkout predates extraction packages: pull main first" >&2; exit 2; }}
git fetch -q origin main || echo "warning: git fetch failed; checking against the last fetch"

echo "== 1. a D1 backup younger than an hour"
newest=$(ls -t "$BACKUPS"/wikilean-*.sql.age 2>/dev/null | head -1 || true)
[ -n "$newest" ] || {{ echo "no backup in $BACKUPS: cd wiki && npm run backup:d1" >&2; exit 2; }}
age=$(( $(date +%s) - $(python3 -c 'import os,sys; print(int(os.path.getmtime(sys.argv[1])))' "$newest") ))
[ "$age" -lt 3600 ] || {{ echo "the newest backup, $newest, is ${{age}}s old: back up first" >&2; exit 2; }}
echo "   $newest (${{age}}s old)"

echo "== 2. every envelope, offline"
while read -r run sha bytes; do
  env="$KIT/envelopes/$run.json"
  got=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$env")
  [ "$got" = "$sha" ] || {{ echo "$env is not the envelope the kit names" >&2; exit 2; }}
  python3 scripts/pipeline/contribute/publish_package.py --check "$env" --bundle-dir "$KIT/bundle" >/dev/null || {{
    echo "$run: publish_package.py --check refused it (run it by hand to read why)" >&2; exit 2; }}
  echo "   $run ok"
done < "$KIT/envelopes.tsv"

if [ "$EXECUTE" != 1 ]; then echo "== checks passed; nothing was uploaded or inserted (add --execute)"; exit 0; fi

echo "== 3. upload, with read-back"
while read -r run sha bytes; do
  python3 scripts/articles/upload_contrib.py package "$KIT/envelopes/$run.json" --bucket wikilean-contrib \
    --account-id "$ACCOUNT" "${{CREDS[@]}}" --execute
  python3 scripts/articles/upload_contrib.py package "$KIT/envelopes/$run.json" --bucket wikilean-contrib \
    --account-id "$ACCOUNT" "${{CREDS[@]}}" | grep -q "already holds" || {{
    echo "$run: the bucket does not read back the bytes just uploaded" >&2; exit 1; }}
done < "$KIT/envelopes.tsv"

echo "== 4. the rows"
(cd wiki && npx wrangler d1 execute wikilean --remote --file="$KIT/publish.sql")

echo "== 5. the rows read back"
(cd wiki && npx wrangler d1 execute wikilean --remote --json --command \
  "SELECT run_id, envelope_sha256, bytes, bundle_sha256, universe_sha256, index_sha256, campaign, mode, tasks, sources, max_cost, state FROM contrib_packages WHERE run_id LIKE 'ext-{wave}-%' ORDER BY run_id") \
  > "$KIT/rows.json"
python3 - "$KIT/rows.json" "$KIT/expected.json" <<'PY'
import json, sys
answer = json.load(open(sys.argv[1]))
rows = answer[0]["results"] if isinstance(answer, list) else answer["results"]
expected = json.load(open(sys.argv[2]))
got = {{row["run_id"]: row for row in rows}}
bad = [run for run, want in expected.items()
       if {{k: got.get(run, {{}}).get(k) for k in want}} != want]
if bad:
    sys.exit("rows that do not read as expected: " + ", ".join(bad))
print(f"   {{len(expected)}} package(s) published and open")
PY
"""


def kit(out: Path, wave: str, built: list[dict], bundle_dir: Path) -> Path:
    """Write ``<out>/publish-kit/``: envelopes, bundle manifest, SQL, expectations, script."""
    target = Path(out) / "publish-kit"
    if target.exists():
        shutil.rmtree(target)
    (target / "envelopes").mkdir(parents=True)
    (target / "bundle").mkdir()
    shutil.copyfile(Path(bundle_dir) / "MANIFEST.json", target / "bundle" / "MANIFEST.json")
    rows, sql, expected = [], [], {}
    for item in built:
        body = item["registration"]
        shutil.copyfile(item["envelope"], target / "envelopes" / f"{body['run_id']}.json")
        rows.append(f"{body['run_id']}\t{body['envelope_sha256']}\t{body['bytes']}\n")
        expected[body["run_id"]] = {**{key: body[key] for key in (
            "envelope_sha256", "bytes", "bundle_sha256", "universe_sha256", "index_sha256",
            "campaign", "mode", "tasks", "sources", "max_cost")}, "state": "open"}
        cost = "NULL" if body["max_cost"] is None else repr(float(body["max_cost"]))
        sql.append(
            "INSERT INTO contrib_packages (run_id,envelope_sha256,bytes,bundle_sha256,universe_sha256,"
            "index_sha256,campaign,mode,tasks,sources,max_cost,state,published_at,updated_at) "
            f"SELECT '{body['run_id']}','{body['envelope_sha256']}',{body['bytes']},"
            f"'{body['bundle_sha256']}','{body['universe_sha256']}',NULL,'{body['campaign']}',"
            f"'{body['mode']}',{body['tasks']},{body['sources']},{cost},'open',"
            "CAST(strftime('%s','now') AS INTEGER)*1000,CAST(strftime('%s','now') AS INTEGER)*1000 "
            "WHERE EXISTS (SELECT 1 FROM index_bundles WHERE "
            f"manifest_sha256='{body['bundle_sha256']}' AND state='live' AND "
            f"universe_sha256='{body['universe_sha256']}') ON CONFLICT DO NOTHING;\n")
    (target / "envelopes.tsv").write_text("".join(rows).replace("\t", " "), encoding="utf-8")
    (target / "publish.sql").write_text(
        f"-- wave {wave}: {len(built)} extraction package(s). Published once, never replaced: a\n"
        "-- run id already published is left as it is (ON CONFLICT DO NOTHING), and a package\n"
        "-- is inserted only while the index bundle it names is live, as POST /api/packages\n"
        "-- checks (wiki/src/claims.ts). Run by publish.sh after its uploads.\n" + "".join(sql),
        encoding="utf-8")
    (target / "expected.json").write_text(json.dumps(expected, indent=1, sort_keys=True) + "\n",
                                          encoding="utf-8")
    script = target / "publish.sh"
    script.write_text(PUBLISH_SH.format(wave=wave, count=len(built)), encoding="utf-8")
    script.chmod(0o755)
    (target / "README.md").write_text(KIT_README.format(
        wave=wave, count=len(built), bundle=built[0]["registration"]["bundle_sha256"],
        universe=built[0]["registration"]["universe_sha256"],
        runs=", ".join(item["run_id"] for item in built[:3]) + (", …" if len(built) > 3 else ""),
        commit=built[0]["commit"]), encoding="utf-8")
    return target


KIT_README = """# Publish kit: wave {wave}, {count} extraction package(s)

Built by `scripts/pipeline/contribute/plan_wave.py`. Nothing here has been uploaded or
published. Run it from the top of a WikiLean checkout **on the operator's machine**:

```sh
bash <this kit>/publish.sh --account-id <32 hex>             # every check, changes nothing
bash <this kit>/publish.sh --account-id <32 hex> --execute   # back-up check, upload, rows
```

Before `--execute`:

- the checkout is on a `main` that has extraction packages (`publish_package.py
  --check`), and its `origin/main` holds the packages' producer commit `{commit}`;
- the intake validators all run a pin that has `scripts/articles/verify_statements.py`
  (docs/INTAKE.md, "Validator operations"): an older one rejects a statement set;
- a D1 backup younger than an hour is in `wiki/backups/` (`cd wiki && npm run backup:d1`);
- the contributor bucket's R2 credentials are in `WIKILEAN_CONTRIB_R2_ACCESS_KEY_ID` and
  `WIKILEAN_CONTRIB_R2_SECRET_ACCESS_KEY` or a 0600 `--credentials-file`, and wrangler is
  logged in to the account that holds the `wikilean` D1 database.

What `--execute` does, in order: refuses without that backup; checks every envelope
offline (`publish_package.py --check`, which also holds the gate code to its commit and
runs a contributor's free first step); uploads each envelope to `wikilean-contrib` at
`packages/v1/<sha256>.json` (`upload_contrib.py package`, which reads the object back by
size and ETag) and reads it back once more; runs `publish.sql` (one INSERT a package,
each only while index bundle `{bundle}` of universe `{universe}` is live, and never over
a run id already published); and reads the rows back against `expected.json`.

It does not open the `claims` lever. Packages ({runs}) are handed out oldest first, then
by run id, so the wave goes out in priority order once claims are open.

| file | what |
|---|---|
| `envelopes/` | the envelopes, named by run id; `envelopes.tsv` gives each one's sha256 and size |
| `bundle/MANIFEST.json` | the live bundle the packages name (never downloaded by a contributor) |
| `publish.sql` | the INSERTs |
| `expected.json` | what each row must read once published |
| `publish.sh` | the steps above |
"""


def build(*, wave: str, out: Path, sourceset_dir: Path, universe: Path, bundle_dir: Path,
          producer_commit: str, created: str, catalog: Path = CATALOG,
          exclude: list[Path] | None = None, packages: int = 20, per_package: int = 6,
          max_package_text: int = 60_000, max_article_text: int = 45_000,
          max_cost: float | None = 40.0, do_fetch: bool = False,
          checkout: Path | None = None, log=print) -> dict:
    """Plan, fetch (with ``do_fetch``), pack, build, check, and write the kit; ``wave.json``."""
    import publish_package  # noqa: PLC0415

    if not package_mod.SEGMENT.fullmatch(wave) or "-" in wave:
        raise WaveProblem(f"a wave is named by letters and digits, not {wave!r}")
    rows = [json.loads(line) for line in Path(catalog).read_text(encoding="utf-8").splitlines()
            if line.strip()]
    pin, manifest = extract_mod.sourceset_pin(sourceset_dir)
    ordered, dropped = candidates(rows, manifest, excluded(list(exclude or [])))
    log(f"wave {wave}: {len(ordered)} candidate article(s) in priority order "
        f"(sourceset {pin['id']}, version {manifest.version})")
    chosen: list[list[dict]] = []
    deferred: list[dict] = []
    unfetched: dict[str, str] = {}
    for _round in range(64):
        ordered = [a for a in ordered if a["source_id"] not in unfetched]
        sized = []
        for article in ordered:
            size = text_bytes(sourceset_dir, article["source_id"])
            if size is None:
                break
            sized.append({**article, "text_bytes": size})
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
                      "text_bytes": sum(a["text_bytes"] for a in group),
                      "sourceset": manifest_out["seal"]["statement_set"]["sourceset"]})
        log(f"  {run}: {len(group)} article(s), {built[-1]['text_bytes']} characters, "
            f"{len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()[:12]} — checked")
    kit_dir = kit(out, wave, built, bundle_dir)
    record = {"schema": WAVE_SCHEMA, "wave": wave, "created": created,
              "producer_commit": producer_commit, "sourceset": pin,
              "bundle_sha256": built[0]["registration"]["bundle_sha256"],
              "universe_sha256": built[0]["registration"]["universe_sha256"],
              "rules": {"articles": per_package, "max_package_text": max_package_text,
                        "max_article_text": max_article_text, "packages": packages},
              "packages": [{"run_id": item["run_id"], "envelope_sha256":
                            item["registration"]["envelope_sha256"],
                            "bytes": item["registration"]["bytes"],
                            "text_bytes": item["text_bytes"], "articles": item["articles"]}
                           for item in built],
              "deferred": deferred,
              "unfetched": [{"source_id": source, "reason": why}
                            for source, why in sorted(unfetched.items())],
              "left_out": [row for row in dropped if row["reason"] != "excluded"][:200]}
    (out / "wave.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n",
                                   encoding="utf-8")
    with (out / "articles.tsv").open("w", encoding="utf-8") as handle:
        handle.write("package\tsource_id\ttitle\tclass\timportance\ttier\ttext_bytes\n")
        for item in built:
            for a in item["articles"]:
                handle.write(f"{item['run_id']}\t{a['source_id']}\t{a['title']}\t{a['class']}\t"
                             f"{a['importance']}\t{a['tier']}\t{a['text_bytes']}\n")
    log(f"wave {wave}: {len(built)} package(s), "
        f"{sum(len(i['articles']) for i in built)} article(s); kit in {kit_dir}")
    return record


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
    parser.add_argument("--packages", type=int, default=20)
    parser.add_argument("--articles", type=int, default=extract_mod.DEFAULT_ARTICLES,
                        help="at most this many articles a package (K)")
    parser.add_argument("--max-package-text", type=int, default=60_000)
    parser.add_argument("--max-article-text", type=int, default=45_000)
    parser.add_argument("--max-cost", type=float, default=40.0)
    parser.add_argument("--fetch", action="store_true",
                        help="fetch and render what the sourceset lacks (fetch_sources.py --execute)")
    args = parser.parse_args(argv)
    try:
        build(wave=args.wave, out=args.out, sourceset_dir=args.sourceset, universe=args.universe,
              bundle_dir=args.bundle_dir, producer_commit=args.producer_commit,
              created=args.created, catalog=args.catalog, exclude=args.exclude,
              packages=args.packages, per_package=args.articles,
              max_package_text=args.max_package_text, max_article_text=args.max_article_text,
              max_cost=args.max_cost, do_fetch=args.fetch)
    except (WaveProblem, extract_mod.ExtractProblem, package_mod.PackageProblem) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"the wave failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
