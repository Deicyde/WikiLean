"""The WikiLean pipeline's local --worker-command. No network or model calls.

The official runner starts this file in root/work/<task>/ with Python -I.
It copies a saved, already answered inventory into that task's findings.
The model cannot choose the destination, source identity or revision.
"""
import json
import re
from pathlib import Path


def relay() -> None:
    cwd = Path.cwd()
    task = json.loads((cwd / "task.json").read_text(encoding="utf-8"))
    (source,) = task["documents"]
    sid = source["source_id"]
    if (not re.fullmatch(r"enwiki-\d+-\d+", sid) or cwd.name != "inv-" + sid
            or task["task_id"] != cwd.name or task["mode"] != "locate-inventory"):
        raise ValueError("Expected one pinned WikiLean inventory.")
    dest = cwd / "findings" / cwd.name
    if dest.resolve() != dest:
        raise ValueError("The findings directory must not be a symlink.")
    target = dest / (sid + ".json")
    target.unlink(missing_ok=True)
    reply = cwd.parents[2] / "answers" / (cwd.name + ".json")
    if not reply.is_file():
        return  # Still waiting for an answer. This task cannot pass the gate.
    record = json.loads(reply.read_text(encoding="utf-8"))
    value = record["value"]
    if (record["layer_sha256"] != source["layer_sha256"] or not isinstance(value, dict)
            or not isinstance(value.get("passages"), list) or not value["passages"]
            or not all(isinstance(p, dict) for p in value["passages"])
            or not isinstance(value.get("skips", []), list)
            or not all(isinstance(p, dict) for p in value.get("skips", []))):
        return
    document = {
        "schema": "cf-locate/1", "mode": "locate-inventory",
        "task_id": cwd.name, "run_id": task["run_id"],
        **{key: source[key] for key in ("source_id", "source_sha", "layer_sha256", "renderer")},
        "passages": value["passages"], "skips": value.get("skips", []),
        "notes": "WikiLean agent extraction with " + str(record["model"])[:100],
    }
    target.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    relay()
