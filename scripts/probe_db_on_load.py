"""Does loading a track write anything to the rekordbox database?

History is the only DB source BLITZ PULSE uses, and it records a track once it has
been *played*, not when it is loaded — a track loaded at 04:12 was still absent
at 04:14. That is the lag being complained about. Before accepting it, this
checks the rest of the database rather than assuming: 48 tables, fingerprinted
before and after a load, and diffed.

A fingerprint is per table: the row count, and the newest ``updated_at`` where
the table has one. That is enough to see a row appear, a row change, or a
counter move, without dumping anyone's library to disk.

Usage:

    python scripts/probe_db_on_load.py --output before.json
    ... load a different track on a deck in rekordbox ...
    python scripts/probe_db_on_load.py --output after.json --compare before.json

No administrator rights needed; this reads the database, not the process.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from sqlalchemy import text  # noqa: E402

from server.detection.rekordbox_history import _import_pyrekordbox  # noqa: E402


def fingerprint() -> dict:
    db_class, _models = _import_pyrekordbox()
    db = db_class()
    names = [
        row[0]
        for row in db.session.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        ).fetchall()
    ]
    tables: dict[str, dict] = {}
    for name in names:
        columns = [
            row[1] for row in db.session.execute(text(f"PRAGMA table_info({name})")).fetchall()
        ]
        entry: dict[str, object] = {}
        try:
            entry["rows"] = db.session.execute(
                text(f"SELECT COUNT(*) FROM {name}")
            ).scalar()
        except Exception as error:  # noqa: BLE001 - a table we cannot read is still worth naming
            entry["error"] = type(error).__name__
            tables[name] = entry
            continue
        for column in ("updated_at", "created_at"):
            if column in columns:
                entry[f"max_{column}"] = db.session.execute(
                    text(f"SELECT MAX({column}) FROM {name}")
                ).scalar()
        if "rb_local_usn" in columns:
            entry["max_usn"] = db.session.execute(
                text(f"SELECT MAX(rb_local_usn) FROM {name}")
            ).scalar()
        tables[name] = entry

    registry = {
        row[0]: row[1]
        for row in db.session.execute(
            text("SELECT registry_id, int_1 FROM agentRegistry")
        ).fetchall()
    }
    return {"tables": tables, "agent_registry_counters": registry}


def compare(before: dict, after: dict) -> list[dict]:
    changes = []
    names = sorted(set(before["tables"]) | set(after["tables"]))
    for name in names:
        old = before["tables"].get(name, {})
        new = after["tables"].get(name, {})
        if old != new:
            changes.append({"table": name, "before": old, "after": new})
    for key in sorted(set(before["agent_registry_counters"]) | set(after["agent_registry_counters"])):
        old = before["agent_registry_counters"].get(key)
        new = after["agent_registry_counters"].get(key)
        if old != new:
            changes.append({"agent_registry": key, "before": old, "after": new})
    return changes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()

    current = fingerprint()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(current['tables'])} テーブルを記録しました -> {args.output}")

    if args.compare:
        before = json.loads(args.compare.read_text(encoding="utf-8"))
        changes = compare(before, current)
        print(f"\n差分: {len(changes)} 件")
        for change in changes:
            label = change.get("table") or f"agentRegistry.{change['agent_registry']}"
            print(f"  {label}")
            print(f"      before: {change['before']}")
            print(f"      after : {change['after']}")
        if not changes:
            print("  ロードによるDBへの書き込みは観測されませんでした。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
