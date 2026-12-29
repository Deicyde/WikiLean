#!/usr/bin/env python3
"""Extraction packages: the cut (stage 9b) as the first work a contributor does.

The maintainer, 2026-12-10: "I especially want the first tasks they pick up to be
extractions tasks (literally just going through every article and pulling each of the
statements). The tagging to Lean libraries can come after." So the inventory the
coordinator used to run and pay for before planning a locate package is a package of
its own, ``mode: "extract"``, claimed through the same claims API:

    claim → run (the cut, gated) → seal (a statement set) → results (intake) → release

**What the package carries, and what it does not.** One planned inventory run of a few
articles (``cut.plan_inventory``): its tasks, its prompts, its staged gate with
``statement_cut_rule`` 5 (the sentence check, rule 10, and a start at every paragraph)
and each article's fetched bytes at ``sources/<sid>/source.raw.html``, which the
contributor renders against the pins before anything is staged
(``work.render_sources``). No candidates, no declaration
index, no search corpus and no harvested inventory: a cut searches nothing, so a
contributor downloads no index bundle for one. The claims API still records a bundle
for every package (``contrib_packages.bundle_sha256`` is NOT NULL); an extraction
package names the live bundle of its universe there and the contributor never fetches
it (``run_package.py`` skips ``--stage index`` for this mode).

**What comes back.** A ``wikilean.statement-set/1`` (docs/STATEMENTS.md), sealed on the
contributor's machine by :func:`seal` from the harvested cut, the package's pins and the
contributor's own rendering of the shipped bytes, and checked there by
``scripts/articles/verify_statements.py`` — the function the intake validator runs on
the same set against the same package, so a set refused at intake was refused here
first.

**The runner holds the cut to the statement set's rules.** The plan sets
``work.export_check`` (``run/plan.py``), and ``run/task.py`` runs stage 6b's own rule set
over every gated document before it promotes it: batch 2's cuts lost 2 to 17 passages
a package at export, almost all a restatement that copied 13 words or more of the
article, and in a sealed set a refused passage is a hole nobody can fill without
paying for the article again.

    python3 scripts/pipeline/contribute/publish_package.py --extract --run-id ext-w1-001 \\
        --sourceset <dir> --source <id> ... --universe <file> --bundle-dir <dir> \\
        --producer-commit <40 hex> --envelope <file>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
CHECKOUT = PIPELINE.parents[1]
for _path in (str(HERE), str(PIPELINE), str(PIPELINE / "gate"), str(PIPELINE / "run"),
              str(CHECKOUT / "scripts" / "articles")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import keys  # noqa: E402
import package as package_mod  # noqa: E402
import vocab  # noqa: E402

#: The package mode the claims API records (``contrib_packages.mode``).
MODE = "extract"
#: The rules an extraction package is planned under: its gate's, and its set's seal's.
SPAN_END_RULE = 3
STATEMENT_CUT_RULE = 5
#: The statement-cut rules a package may name. One planned under 4 carries a gate that knows
#: no 5; it is still run, sealed and checked, under 4.
STATEMENT_CUT_RULES = (4, STATEMENT_CUT_RULE)
#: How many articles one package holds at most by default; plan_wave.py also caps a
#: package at 60,000 characters of layer. Measured on WikiLean's own machine: four articles, 49,000
#: characters, took 16 min 50 s and $4.60 at API prices ($0.09 per 1,000 characters), so a
#: full package is usually under half an hour and about $5–6.
DEFAULT_ARTICLES = 6
#: The four prompts a planned root carries (``prompts.PROMPT_FILES``).
PROMPTS = ("worker-system.md", "worker.md", "reviewer-system.md", "reviewer.md")


class ExtractProblem(ValueError):
    """An extraction package, cut or seal this pipeline refuses, named."""


def task_id(source_id: str) -> str:
    """The cut's own task name for a source (``cut.task_id``)."""
    return f"inv-{source_id}"


# ---- the coordinator: plan and pins ------------------------------------------------------


def sourceset_pin(sourceset_dir: Path, sourceset_id: str | None = None) -> tuple[dict, object]:
    """``({id, manifest_sha256}, the newest manifest)`` of a sourceset."""
    import sourceset as sourceset_mod  # noqa: PLC0415

    ss = sourceset_mod.Sourceset.open(Path(sourceset_dir), sourceset_id)
    manifest = ss.latest()
    return ({"id": ss.id, "manifest_sha256": keys.sha256_file(ss.manifest_path(manifest.version))},
            manifest)


def plan(*, run_id: str, out: Path, sourceset_dir: Path, source_ids: list[str], universe: Path,
         sourceset_id: str | None = None, model: str = "", max_cost: float = 0.0) -> dict:
    """Plan one extraction run: an inventory root of ``source_ids``, ready to package.

    Every source is planned or the plan is refused: a package whose articles were
    quietly skipped would be sealed and accepted as covering less than it was planned
    to. The root names its sources ``../sources`` (where the package ships their bytes),
    carries no candidates, index or search corpus, renders the prompts, and asks the
    runner for the export check. Returns ``planned.json`` with ``sourceset`` (the pin)
    and ``entries`` (the sourceset entries, for ``sources.jsonl``) beside it.
    """
    import cut as cut_mod  # noqa: PLC0415

    package_mod.check_run_id(run_id)
    wanted = list(dict.fromkeys(source_ids))
    if not wanted:
        raise ExtractProblem("an extraction package plans at least one article")
    pin, manifest = sourceset_pin(sourceset_dir, sourceset_id)
    planned, skipped = cut_mod.planned_sources(manifest, source_ids=wanted)
    if skipped:
        raise ExtractProblem("these sources cannot be cut: " + "; ".join(
            f"{row['source_id']} ({row['reason']})" for row in skipped))
    built = cut_mod.plan_inventory(
        run_id=run_id, out=Path(out), sourceset_dir=Path(sourceset_dir), universe=Path(universe),
        source_ids=planned, sourceset_id=sourceset_id, render_prompts=True,
        sources_as=f"../{package_mod.SOURCES}", span_end_rule=SPAN_END_RULE,
        statement_cut_rule=STATEMENT_CUT_RULE, export_check=True, model=model,
        max_cost=max_cost)
    built["sourceset"] = pin
    built["entries"] = [dict(manifest.get(sid)) for sid in sorted(planned)]
    return built


def package_seal(run_id: str, sourceset: dict) -> dict:
    """What an extraction package's manifest says its set is sealed under.

    The campaign is ``run:<run id>``: the package's run is the inventory run, and the
    set states nothing about a challenge. The sourceset and the cut rules are what
    ``SEAL.json`` records, and the contributor takes them from here, never from its own
    machine.
    """
    return {"campaign": f"run:{run_id}",
            "statement_set": {"schema": vocab.STATEMENT_SET_SCHEMA,
                              "sourceset": {"id": sourceset["id"],
                                            "manifest_sha256": sourceset["manifest_sha256"]},
                              "cut_rules": {"span_end_rule": SPAN_END_RULE,
                                            "statement_cut_rule": STATEMENT_CUT_RULE}}}


def _json(path: Path) -> dict:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def problems(directory: Path, manifest: dict) -> list[str]:
    """Why an unpacked package is not an extraction package this pipeline runs; ``[]``.

    The publisher runs it before an envelope is written and the contributor after it
    is unpacked, so a package of another shape is refused on both sides by name.
    """
    directory = Path(directory)
    found: list[str] = []
    if manifest.get("mode") != MODE:
        return [f"the package is a {manifest.get('mode')!r} package, not {MODE!r}"]
    run_id = str(manifest.get("run_id") or "")
    run = _json(directory / "run.json")
    gate = _json(directory / "gate" / "gate.json")
    work = run.get("work") if isinstance(run.get("work"), dict) else {}
    if run.get("mode") != vocab.MODE_INVENTORY or gate.get("mode") != vocab.MODE_INVENTORY:
        found.append(f"the plan is not a {vocab.MODE_INVENTORY} run")
    if work.get("export_check") is not True:
        found.append("the plan does not ask the runner for the export check")
    if work.get("candidates") or work.get("search") or gate.get("candidates_dir"):
        found.append("the plan hands out candidates or a search corpus; a cut searches nothing")
    if gate.get("index"):
        found.append("the plan's gate pins a declaration index; a cut reads none")
    if gate.get("sources_dir") != f"../{package_mod.SOURCES}":
        found.append(f"gate.json reads the sources from {gate.get('sources_dir')!r}, not "
                     f"../{package_mod.SOURCES}")
    rules = {"span_end_rule": gate.get("span_end_rule"),
             "statement_cut_rule": gate.get("statement_cut_rule")}
    if rules["span_end_rule"] != SPAN_END_RULE \
            or rules["statement_cut_rule"] not in STATEMENT_CUT_RULES:
        found.append(f"the gate runs under {rules}, and an extraction package's under "
                     f"span-end rule {SPAN_END_RULE} and statement-cut rule "
                     f"{' or '.join(map(str, STATEMENT_CUT_RULES))}")
    files = manifest.get("files") or {}
    sources = [str(pin.get("source_id")) for pin in manifest.get("sources") or []]
    unshipped = [sid for sid in sources if package_mod.raw_path(sid) not in files]
    if unshipped:
        found.append(f"the package ships no fetched bytes for {', '.join(unshipped[:5])}")
    if any(rel.startswith(f"{package_mod.CANDIDATES}/") or rel.startswith(f"{package_mod.INPUTS}/")
           for rel in files):
        found.append("the package carries candidates or inputs, which a cut never reads")
    want_tasks = sorted(task_id(sid) for sid in sources)
    if sorted(manifest.get("tasks") or []) != want_tasks:
        found.append(f"the package's tasks are not one per article ({', '.join(want_tasks[:3])}…)")
    missing = [name for name in PROMPTS if f"prompts/{name}" not in files]
    if missing:
        found.append(f"the package carries no {', '.join(missing)}")
    seal = manifest.get("seal") if isinstance(manifest.get("seal"), dict) else {}
    block = seal.get("statement_set") if isinstance(seal.get("statement_set"), dict) else {}
    if seal.get("campaign") != f"run:{run_id}":
        found.append(f"the package's campaign is {seal.get('campaign')!r}, not run:{run_id}")
    sourceset = block.get("sourceset") if isinstance(block.get("sourceset"), dict) else {}
    if (block.get("schema") != vocab.STATEMENT_SET_SCHEMA
            or not vocab.TOKEN_RE.match(str(sourceset.get("id") or ""))
            or not vocab.HEX64.match(str(sourceset.get("manifest_sha256") or ""))
            or block.get("cut_rules") != rules):
        found.append("the package's seal block names no statement set, sourceset or the "
                     "gate's own cut rules")
    planned = (run.get("locate") or {}).get("sourceset") if isinstance(run.get("locate"), dict) \
        else None
    if isinstance(planned, dict) and planned.get("manifest_sha256") not in (
            None, sourceset.get("manifest_sha256")):
        found.append("the plan was made against another sourceset version than the seal block "
                     "names")
    return found


# ---- the contributor: the seal ----------------------------------------------------------


def seal(*, workdir: Path, package_dir: Path, manifest: dict, out: Path, set_id: str,
         producer_commit: str, created: str, log=print) -> dict:
    """Seal the harvested cut as a statement set, then check it as intake will.

    Every article of the package must have come through the gate (a set that covers
    fewer would be refused at intake, rightly), and every passage through the export:
    the runner's export check makes that the normal case, so a refusal here is a fault
    to read, not a set to send. The pins are the package's: the sourceset and the cut
    rules from its seal block, each source's row from its ``sources.jsonl``, each layer
    from this machine's rendering of the shipped bytes (checked against the pin by the
    run stage and again here).
    """
    import corpus as corpus_mod  # noqa: PLC0415
    import cut as cut_mod  # noqa: PLC0415
    import export_statements  # noqa: PLC0415
    import verify_statements  # noqa: PLC0415 — scripts/articles, the intake's own check

    found = problems(package_dir, manifest)
    if found:
        raise ExtractProblem("; ".join(found))
    run_id = str(manifest["run_id"])
    root = Path(workdir) / "root"
    corpus_dir = Path(workdir) / "corpus" / run_id
    try:
        receipt = corpus_mod.require_gated(corpus_dir, run_id, "the cut")
    except corpus_mod.CorpusProblem as exc:
        raise ExtractProblem(f"{exc}; run --stage run --execute first") from None
    frozen = cut_mod.frozen_inventory(corpus_dir)
    sources = [str(pin["source_id"]) for pin in manifest.get("sources") or []]
    owed = sorted(set(sources) - set(frozen))
    if owed:
        raise ExtractProblem(f"the gate has passed no cut of {', '.join(owed)}, and a statement "
                             "set covers every article of its package: run --stage run "
                             "--execute again, which runs only what is missing")
    stray = sorted(set(frozen) - set(sources))
    if stray:
        raise ExtractProblem(f"the harvested cut holds {', '.join(stray)}, which the package "
                             "does not plan")
    entries = [json.loads(line) for line in
               (Path(package_dir) / package_mod.SOURCES_JSONL).read_text(encoding="utf-8")
               .splitlines() if line.strip()]
    layers = {}
    for sid in sources:
        path = root / package_mod.SOURCES / sid / "layer.txt"
        if path.is_file():
            layers[sid] = path.read_text(encoding="utf-8")
    block = manifest["seal"]["statement_set"]
    rules = block["cut_rules"]
    log(f"package {run_id}: sealing the cut of {len(sources)} article(s) into {out}")
    try:
        report = export_statements.build_set(
            inventory={sid: frozen[sid] for sid in sources}, sources=entries, layers=layers,
            set_id=set_id, campaign=manifest["seal"]["campaign"],
            sourceset=block["sourceset"]["id"],
            sourceset_manifest=block["sourceset"]["manifest_sha256"],
            producer_commit=producer_commit, created=created,
            span_end_rule=rules["span_end_rule"],
            statement_cut_rule=rules["statement_cut_rule"], out=Path(out))
    except (export_statements.StatementExportProblem,
            export_statements.export_records.ExportProblem) as exc:
        raise ExtractProblem(str(exc)) from None
    if report["refused"]:
        lines = [f"{case['source_id']} {case['item'] or ''}: {case['reason']}"
                 for case in report["refused"][:8]]
        raise ExtractProblem(f"the export refused {len(report['refused'])} passage(s) the gate "
                             "passed, so the set would not cover its articles whole (the "
                             "runner's export check should have caught these; read "
                             "root/attempts/): " + "; ".join(lines))
    log(f"  sealed   : {report['exported']['statements']} statement(s) of "
        f"{report['exported']['sources']} article(s), seal {report['seal_sha256'][:12]}")
    for sid in report["omitted"]:
        log(f"  left out : {sid}, which its cut says has no mathematical statement")
    outcome = verify_statements.verify(Path(out), package_dir=Path(package_dir),
                                       received_at=created, machine_id="contributor")
    if isinstance(outcome, verify_statements.Refusal):
        raise ExtractProblem(f"the set does not pass the intake's own check: "
                             f"{outcome.report()}")
    log(f"  intake   : accepted by {outcome.submission['verifier']} — "
        f"{outcome.submission['statements']} statement(s), seal "
        f"{outcome.submission['seal_sha256'][:12]}")
    return {"set_dir": str(out), "report": report, "submission": outcome.submission,
            "harvest": {"harvested_at": receipt.get("harvested_at")}}
