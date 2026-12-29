#!/usr/bin/env python3
"""Verify a contributed statement set against its extraction package, offline.

New code. The statement-set half of docs/INTAKE.md: a ``wikilean.statement-set/1``
(docs/STATEMENTS.md) sealed on a contributor's machine from an extraction package
(``scripts/pipeline/contribute/extract.py``) is held here to everything the package
pins. The contributor runs this before sending (``run_package.py --stage seal``), and the
trusted intake validator runs it again on the uploaded bytes (``intake_worker.py``), with
the package it fetched from the bucket by the sha the claims API recorded: one function,
both sides, so a set refused at intake was refused on the contributor's machine first.

What it checks, in order, each refusal a stable code:

    1. the posted body's sha256 against its Content-Digest, and Idempotency-Key as the
       seal's own sha256 (as for a record set);
    2. ``seal`` — the seal and its file inventory, by the store builder's own reader
       (``build_store.read_statement_set``);
    3. ``package`` — the package is an extraction package this pipeline runs;
    4. ``campaign`` and ``pins`` — the set names the package's campaign, its sourceset
       version and its cut rules; ``provenance`` — its ``set_id`` is
       ``<run>.<created stamp>`` (``ext-w1-001.20261211T002935Z`` for a set created at
       2026-12-11T00:29:35Z), so two sets never share one in the store;
    5. ``statement_set`` — every statement by the producer's reader
       (``statements.read_set``): the keys recomputed, the vocabulary, the quote cap;
       ``content`` — every ``statement`` and conjunct is plain text, since an accepted set
       is shown on the site as it is: no URL (a scheme with ``://``, or ``www.``), no
       real markup (a tag with attributes, a closing tag, a comment or an entity; ``<a>``
       alone is the group it generates), and no control, format (bidi, zero-width),
       private-use or line-separator character, but for the invisible operators of
       Wikipedia's MathML text, which the export takes out (``statements.text_problem``,
       the export's own rule, which the runner hands back to the worker during the cut);
    6. ``coverage`` — exactly the package's articles, each row the package's own
       (``sources.jsonl``), its family's licence among them (``sources.source_record``).
       An article with no statement is named in the seal's ``omitted``, and only where the
       package's own bytes show no mathematics (``verify_locate.mathematics_in``, the
       gate's rule for an empty cut); one that is simply not there is refused;
    7. ``spans`` — every span, quote and key against the package's own bytes, rendered
       here by the frozen renderer (``statements.frozen_inventory``), and the free text
       held to the quote cap against that layer;
    8. ``cut_rules`` — the cut the set records, held to the gate's own rules on the same
       render: each ``In-text`` id and ``head_words`` recomputed by the head rule over
       the whole source, and statement-cut rule 10 (disjoint spans, bounded ends, the
       compound shapes, one subject, and from rule 4 on the sentence check);
    9. ``statement_set`` again — the store builder's own check of the set
       (``build_store.build_statement_set``), so a set the store would refuse is refused
       here.

What it cannot check: gate rule 8, that every mathematical paragraph is covered, needs
the cut's ``skips``, which a statement set does not seal (the contributor's gate ran it);
and whether a statement is true or worth having. The maintainer skims every set before the
store build (``collect_statement_sets.py`` writes the skim file, docs/INTAKE.md).

Usage (CPython 3.12.13 or a later 3.12, as build_store needs)::

    python3 scripts/articles/verify_statements.py --statement-set <dir> --package <dir>

    python3 scripts/articles/verify_statements.py --check-imports

Exit codes: 0 accepted, 2 refused (the code and the reason on stderr), 3 the verifier
failed (or, with ``--check-imports``, a module it reaches does not import). No network,
no D1, no R2: the package is a directory the caller unpacked.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKOUT = HERE.parents[1]
PIPELINE = CHECKOUT / "scripts" / "pipeline"
for _path in (str(HERE), str(PIPELINE), str(PIPELINE / "gate"), str(PIPELINE / "contribute"),
              str(CHECKOUT / "site")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import build_store  # noqa: E402
import verify_submission as intake  # noqa: E402

VERIFIER = "scripts/articles/verify_statements.py/1"
UNPROCESSABLE = intake.UNPROCESSABLE
Refusal = intake.Refusal
Accepted = intake.Accepted


def text_problem(text: str) -> str | None:
    """Why ``text`` is not plain text a statement may be, or None: the export's own rule
    (``statements.text_problem``), so a set the contributor's export sealed passes it."""
    import statements as statements_mod  # noqa: PLC0415

    return statements_mod.text_problem(text)


def content_problems(st) -> list[str]:
    """Each statement and conjunct that is not plain text, named by source and item."""
    found = []
    for sid, rows in sorted(st.statements.items()):
        for row in rows:
            texts = [("statement", row.get("statement"))]
            texts += [(f"conjunct {c.get('id')}", c.get("text")) for c in row.get("conjuncts") or []
                      if isinstance(c, dict)]
            for name, text in texts:
                problem = text_problem(text) if isinstance(text, str) else None
                if problem:
                    found.append(f"{sid} {row.get('item')}: its {name} {problem}")
    return found


def set_id_for(run_id: str, created: str) -> str:
    """The one set_id a set of ``run_id`` created at ``created`` may carry."""
    return f"{run_id}.{created.replace('-', '').replace(':', '')}"


def _refuse(code: str, reason: str) -> Refusal:
    return Refusal(code=code, status=UNPROCESSABLE, retryable=False, reason=reason[:4000])


def is_statement_seal(text: str | bytes | None) -> bool:
    """Whether SEAL.json bytes are a statement set's seal (by its schema, nothing else)."""
    if text is None:
        return False
    try:
        value = json.loads(text)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return False
    return isinstance(value, dict) and value.get("schema") == build_store.STATEMENT_SET_SCHEMA


def run_of(seal_text: str | bytes) -> str | None:
    """The package run a statement set names (``run:<run>``), or None."""
    try:
        value = json.loads(seal_text)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    campaign = value.get("campaign") if isinstance(value, dict) else None
    if isinstance(campaign, str) and campaign.startswith("run:") and "+" not in campaign:
        import package as package_mod  # noqa: PLC0415

        try:
            return package_mod.check_run_id(campaign[len("run:"):])
        except package_mod.PackageProblem:
            return None
    return None


def cut_problems(statement_set, rendered: Path, rules: dict) -> list[str]:
    """The gate's own cut rules over a sealed set, on a render of its sources.

    The head rule's ids and word counts are recomputed over every statement of a
    source at once, exactly as ``gate/passage_ids.py`` keyed them before the gate, and
    rule 10 runs as ``verify_locate.rule10_cut`` runs it on an inventory document. Span
    ends are bounded by rule 10; the exact end rule 2 derives needs the cut's ``until``,
    which is not sealed.
    """
    import locate_text as lt  # noqa: PLC0415 — scripts/pipeline/gate
    import verify_locate as gate  # noqa: PLC0415
    import vocab  # noqa: PLC0415

    found: list[str] = []
    for sid, rows in sorted(statement_set.statements.items()):
        source = statement_set.sources[sid]
        cfg = gate.GateConfig({
            "schema": gate.GATE_SCHEMA, "run_id": "intake", "mode": vocab.MODE_INVENTORY,
            "universe": {"id": None, "libraries": {}},
            "sources": {sid: {"html_sha256": source["html_sha256"],
                              "layer_sha256": source["layer_sha256"],
                              "renderer": source["renderer"], "views": {}}},
            "sources_dir": str(Path(rendered).resolve()),
            "span_end_rule": rules["span_end_rule"],
            "statement_cut_rule": rules["statement_cut_rule"]}, Path(rendered) / "gate.json")
        view = gate.SourceView(cfg, sid)
        heads = []
        try:
            for row in rows:
                heads.append(lt.check_start(view.head_map.head,
                                            view.head_map.to_head(row["span"][0]),
                                            view.paragraph_starts))
            ids = lt.assign_ids(view.head_map.head, heads, view.paragraph_starts)
        except lt.HeadError as exc:
            found.append(f"{sid}: {exc}")
            continue
        for row, (_start, digest, words) in zip(rows, ids):
            if row["item"] != "In-text #" + digest or row["head_words"] != words:
                found.append(f"{sid} {row['item']}: the head rule gives In-text #{digest} over "
                             f"{words} word(s) at {row['span'][0]}, and the set says "
                             f"{row['item']} over {row['head_words']}")
        problems = gate.Problems()
        document = {"passages": [{key: row[key] for key in
                                  ("item", "scope", "prominence", "conjuncts", "shape")
                                  if key in row} for row in rows]}
        gate.rule10_cut(document, sid, cfg, view,
                        {row["item"]: tuple(row["span"]) for row in rows}, problems)
        found.extend(problems.lines())
    return found


def render_package(package_dir: Path, manifest: dict, into: Path) -> list[str]:
    """Render each of the package's shipped sources into ``into``; the problems."""
    import package as package_mod  # noqa: PLC0415
    import render_web  # noqa: PLC0415

    found: list[str] = []
    for pin in manifest.get("sources") or []:
        sid = str(pin.get("source_id"))
        raw = (Path(package_dir) / package_mod.raw_path(sid)).read_bytes()
        rendering, problems = package_mod.render_fetched(sid, raw, pin)
        if problems or rendering is None:
            found.extend(problems or [f"{sid}: the package's bytes do not render"])
            continue
        render_web.write_rendering(Path(into) / sid, rendering)
    return found


def verify(set_dir: Path, *, package_dir: Path, received_at: str, machine_id: str,
           envelope: intake.Envelope | None = None, max_body_bytes: int = 0) -> Accepted | Refusal:
    """Every check of the module docstring over one unpacked set; the rows, or a refusal."""
    import extract as extract_mod  # noqa: PLC0415 — scripts/pipeline/contribute
    import package as package_mod  # noqa: PLC0415
    import statements as statements_mod  # noqa: PLC0415

    set_dir, package_dir = Path(set_dir), Path(package_dir)
    if not build_store.CREATED_RE.match(received_at):
        raise ValueError("received_at must be an ISO 8601 UTC time ending in Z")
    if envelope is not None:
        refusal = intake._envelope_refusal(envelope, intake.KeyScope(
            machine_id=machine_id, max_body_bytes=max_body_bytes))
        if refusal is not None:
            return refusal
    try:
        seal, seal_sha, files = build_store.read_statement_set(set_dir)
    except build_store.ArticlesError as exc:
        return _refuse("seal", str(exc))
    if envelope is not None and envelope.idempotency_key != seal_sha:
        return _refuse("idempotency_key", f"Idempotency-Key must be the seal's own sha256 "
                                          f"{seal_sha}, and it is {envelope.idempotency_key}")
    try:
        manifest = package_mod.read(package_dir)
    except package_mod.PackageProblem as exc:
        return _refuse("package", f"the extraction package cannot be read: {exc}")
    problems = extract_mod.problems(package_dir, manifest)
    if problems:
        return _refuse("package", "not an extraction package this pipeline runs: "
                                  + "; ".join(problems))
    pinned = manifest["seal"]
    if seal["campaign"] != pinned["campaign"]:
        return _refuse("campaign", f"the set names campaign {seal['campaign']!r}, and its package "
                                   f"{manifest['run_id']} is {pinned['campaign']!r}")
    block = pinned["statement_set"]
    for name in ("sourceset", "cut_rules"):
        if seal[name] != block[name]:
            return _refuse("pins", f"the set records {name} {json.dumps(seal[name], sort_keys=True)}, "
                                   f"and its package pins {json.dumps(block[name], sort_keys=True)}")
    wanted = set_id_for(manifest["run_id"], seal["created"])
    if seal["set_id"] != wanted:
        return _refuse("provenance", f"the set's set_id is {str(seal['set_id'])[:140]!r}, and a set of "
                                     f"package {manifest['run_id']} created at {seal['created']} is "
                                     f"{wanted!r} (<run>.<created stamp>)")
    try:
        st = statements_mod.read_set(set_dir)
    except statements_mod.StatementSetProblem as exc:
        return _refuse("statement_set", str(exc))
    problems = content_problems(st)
    if problems:
        return _refuse("content", "a statement is plain text, shown on the site as it is:\n"
                                  + "\n".join(problems[:20]))
    rows = {}
    for line in (package_dir / package_mod.SOURCES_JSONL).read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            rows[str(row.get("source_id"))] = row
    planned = sorted(str(pin.get("source_id")) for pin in manifest.get("sources") or [])
    omitted = seal.get("omitted") or []
    covered = {*st.sources, *omitted}
    if sorted(covered) != planned:
        missing = sorted(set(planned) - covered)
        stray = sorted(covered - set(planned))
        return _refuse("coverage", f"a statement set covers exactly its package's articles"
                                   + (f"; missing {', '.join(missing)}" if missing else "")
                                   + (f"; not in the package {', '.join(stray)}" if stray else ""))
    for sid in sorted(st.sources):
        if st.sources[sid] != rows.get(sid):
            return _refuse("coverage", f"{sid}: the set's sources.jsonl row is not its package's "
                                       "(revision, shas, title, QID or assessment)")
    import verify_locate as gate  # noqa: PLC0415 — scripts/pipeline/gate

    with tempfile.TemporaryDirectory(prefix="wikilean-statements-") as scratch:
        rendered = Path(scratch) / "sources"
        problems = render_package(package_dir, manifest, rendered)
        if problems:
            return _refuse("package", "the package's own bytes do not render to its pins: "
                                      + "; ".join(problems[:5]))
        for sid in omitted:
            signs = gate.mathematics_in(rendered / sid)
            if signs:
                return _refuse("coverage", f"the set leaves {sid} out as an article with no "
                                           f"mathematical statement, and it has {signs}")
        try:
            statements_mod.frozen_inventory(st, rendered)
        except statements_mod.StatementSetProblem as exc:
            return _refuse("spans", str(exc))
        problems = cut_problems(st, rendered, seal["cut_rules"])
        if problems:
            return _refuse("cut_rules", "\n".join(problems))
    try:
        universe, universe_bytes = build_store.read_tagging_universe(
            package_dir / package_mod.UNIVERSE_JSON)
        build_store.build_statement_set(set_dir, universe, universe_bytes)
    except build_store.ArticlesError as exc:
        return _refuse("statement_set", str(exc))
    count = sum(len(rows) for rows in st.statements.values())
    set_bytes = sum(len(data) for data in files.values()) + (set_dir / "SEAL.json").stat().st_size
    submission = {
        "seal_sha256": seal_sha, "set_id": seal["set_id"], "schema": seal["schema"],
        "campaign": seal["campaign"], "package": manifest["run_id"],
        "sourceset": seal["sourceset"]["id"], "cut_rules": seal["cut_rules"],
        "producer_commit": seal["producer_commit"], "machine_id": machine_id,
        "received_at": received_at, "state": "accepted", "sources": len(st.sources),
        "statements": count, **({"omitted": omitted} if omitted else {}),
        "bytes": envelope.body_bytes if envelope is not None else set_bytes,
        "verifier": VERIFIER,
    }
    listed = [{"path": path, "sha256": seal["files"][path], "bytes": len(data)}
              for path, data in sorted(files.items())]
    return Accepted(submission=submission, files=listed, records=[])


#: Where the intake's code is: what ``sys.path`` above names, in that order.
CODE_DIRS = (HERE, PIPELINE, PIPELINE / "gate", PIPELINE / "contribute", CHECKOUT / "site")
#: The files the validator starts from, and the publisher the same image runs (auto_publish.py):
#: every module they import, at the top or inside a function, is loaded by :func:`check_imports`.
ENTRY_POINTS = ("intake_worker.py", "verify_submission.py", "verify_statements.py", "auto_publish.py")
#: The packages that code tries and goes on without (upload_store.tls_context), which the image
#: does not install. Every other module it names must import there.
OPTIONAL_PACKAGES = frozenset({"certifi", "truststore"})


def _imported(path: Path) -> set[str]:
    import ast  # noqa: PLC0415

    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def check_imports() -> list[str]:
    """Import every module the validator can reach, OPTIONAL_PACKAGES aside; return what it could not.

    Many are imported lazily, inside the function that needs them (the package reader, the
    renderer, the gate's rules), and ``intake_worker.judge`` turns a failed import into a
    ``failed / validator_error`` verdict. So an image missing one of their files would pass
    every other build-time check and fail every statement set in production; the image
    build runs this (``--check-imports``) and refuses to finish if anything is missing.
    The modules are found by reading the entry points' source and following each module of
    the intake's own code it names, so a new lazy import is covered without a list to keep.
    """
    import importlib  # noqa: PLC0415

    def local(name: str) -> Path | None:
        return next((d / f"{name}.py" for d in CODE_DIRS if (d / f"{name}.py").is_file()), None)

    todo = [HERE / name for name in ENTRY_POINTS]
    seen: set[str] = set()
    problems: list[str] = []
    while todo:
        path = todo.pop()
        for name in sorted(_imported(path) - OPTIONAL_PACKAGES - seen):
            seen.add(name)
            found = local(name)
            if found is not None:
                todo.append(found)
            try:
                importlib.import_module(name)
            except ImportError as exc:
                problems.append(f"{path.name} imports {name}: {exc}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--statement-set", type=Path, help="the unpacked set")
    parser.add_argument("--package", type=Path,
                        help="the extraction package it was cut from, unpacked")
    parser.add_argument("--machine-id", default="local")
    parser.add_argument("--received-at", default="1970-01-01T00:00:00Z")
    parser.add_argument("--check-imports", action="store_true",
                        help="import every module the validator can reach, and check nothing "
                             "else (the intake image's build runs this)")
    args = parser.parse_args(argv)
    problem = build_store.interpreter_problem()
    if problem is not None:
        print(f"intake: {problem}; nothing was checked", file=sys.stderr)
        return 3
    if args.check_imports:
        problems = check_imports()
        for line in problems:
            print(f"intake: {line}", file=sys.stderr)
        if problems:
            return 3
        print("intake: every module the validator reaches imports")
        return 0
    if args.statement_set is None or args.package is None:
        parser.error("--statement-set and --package are required")
    outcome = verify(args.statement_set, package_dir=args.package,
                     received_at=args.received_at, machine_id=args.machine_id)
    if isinstance(outcome, Refusal):
        print(outcome.report(), file=sys.stderr)
        return 2
    print(json.dumps(outcome.as_dict(), sort_keys=True, indent=2))
    print(f"intake: accepted {outcome.submission['set_id']} ({outcome.submission['statements']} "
          f"statements of {outcome.submission['sources']} article(s)); staged, not live",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
