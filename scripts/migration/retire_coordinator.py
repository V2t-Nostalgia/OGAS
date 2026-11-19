"""Explicit offline removal of the retired HIMA role; never replay game work.

Stop application workers first. Original configuration, summaries and messages
are archived. Ambiguous plan/intent ownership requires evidence-based resolution
and is refused, not inferred from an action's Application or a model's prose.
"""

from __future__ import annotations

import argparse
import copy
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

ROLE = "coordinator"
MARKER = "retire_coordinator_20261114"


def config_document(original):
    value = copy.deepcopy(original)
    value.pop(ROLE, None)
    if "roles" in value:
        value["roles"].pop(ROLE, None)
    if "application_model_bindings" in value:
        value["application_model_bindings"].pop(ROLE, None)
    if "application_model_profiles" in value:
        profiles = value["application_model_profiles"]
        if any(
            p.get("inherit_model_from_application_id") == ROLE
            for p in profiles
            if p.get("application_id") != ROLE
        ):
            raise ValueError(
                "A remaining model inherits the retired Coordinator route; select its model explicitly."
            )
        value["application_model_profiles"] = [
            p for p in profiles if p.get("application_id") != ROLE
        ]
    if ROLE in value.get("native_capability_assignments", {}).values():
        raise ValueError(
            "Coordinator-owned action assignment has no evidenced department owner."
        )
    return value


def _has_retired_owner(value):
    if isinstance(value, dict):
        return (
            value.get("role") == ROLE
            or value.get("application_id") == ROLE
            or any(_has_retired_owner(v) for v in value.values())
        )
    return isinstance(value, list) and any(_has_retired_owner(v) for v in value)


def migrate_config(path: Path):
    raw = path.read_bytes()
    original = json.loads(raw.decode("utf-8-sig"))
    value = config_document(original)
    if value == original:
        return {"changed": False}
    backup = path.with_name(path.name + "." + MARKER + ".bak")
    with backup.open("xb") as handle:
        handle.write(raw)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {"changed": True, "backup": str(backup)}


def migrate_database(path: Path):
    if not path.is_file():
        raise FileNotFoundError(path)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN IMMEDIATE")
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if (
            "ownership_migrations" in tables
            and db.execute(
                "SELECT 1 FROM ownership_migrations WHERE name=?", (MARKER,)
            ).fetchone()
        ):
            db.rollback()
            return {"already_migrated": True}
        for table in ("current_plans", "schedule", "intents", "corrections"):
            if table not in tables:
                continue
            rows = db.execute(f"SELECT * FROM {table} WHERE role=?", (ROLE,)).fetchall()
            if rows:
                raise ValueError(
                    f"{table}: {len(rows)} Coordinator records lack an evidenced department owner; no automatic reassignment or replay."
                )
            for row in db.execute(f"SELECT * FROM {table}"):
                for field in ("plan_json", "action_json", "request_json"):
                    if field in row.keys() and _has_retired_owner(  # noqa: SIM118 - sqlite3.Row membership tests values
                        json.loads(row[field])
                    ):
                        raise ValueError(
                            f"{table}.{field}: resolve inconsistent Coordinator ownership explicitly."
                        )
        if "executions" in tables:
            for row in db.execute("SELECT request_id,payload FROM executions"):
                if _has_retired_owner(json.loads(row["payload"])):
                    raise ValueError(
                        f"Execution {row['request_id']} requires explicit ownership review; receipt remains unchanged."
                    )
        updates = []
        deletions = []
        if "settings" in tables:
            for row in db.execute(
                "SELECT rowid AS migration_rowid,* FROM settings WHERE namespace LIKE 'config/%'"
            ):
                before = json.loads(row["value"])
                after = config_document(before)
                if before != after:
                    updates.append(
                        (
                            "settings",
                            dict(row),
                            {"value": json.dumps(after, ensure_ascii=False)},
                        )
                    )
        if "harness_state" in tables:
            for row in db.execute(
                "SELECT rowid AS migration_rowid,* FROM harness_state"
            ):
                before = json.loads(row["value_json"])
                after = copy.deepcopy(before)
                if row["key"] == "context.role_summaries.v2" and isinstance(
                    after, dict
                ):
                    after.pop(ROLE, None)
                elif isinstance(after, dict) and (
                    ROLE in after or ROLE in after.get("roles", {})
                ):
                    after = config_document(after)
                if before != after:
                    updates.append(
                        (
                            "harness_state",
                            dict(row),
                            {"value_json": json.dumps(after, ensure_ascii=False)},
                        )
                    )
        if "messages" in tables:
            # Preserve original authorship in the archive, not under another
            # department's live conversation or model context.
            deletions.extend(
                ("messages", dict(row))
                for row in db.execute(
                    "SELECT rowid AS migration_rowid,* FROM messages WHERE role=?",
                    (ROLE,),
                )
            )
        if "state" in tables:
            for row in db.execute("SELECT key,value_json FROM state"):
                if row["key"].endswith((":" + ROLE, "." + ROLE)) or (
                    row["key"] == "native_capability_permissions"
                    and ROLE in json.loads(row["value_json"])
                ):
                    raise ValueError(
                        "Coordinator-owned Application state requires explicit ownership review."
                    )
        if not updates and not deletions:
            db.rollback()
            return {"changed_rows": 0, "replayed_operations": 0}
        backup = path.with_name(path.name + "." + MARKER + ".bak")
        with backup.open("xb"):
            pass
        with (
            sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True) as source,
            sqlite3.connect(backup) as target,
        ):
            source.backup(target)
        db.execute(
            "CREATE TABLE IF NOT EXISTS ownership_migrations(name TEXT PRIMARY KEY,completed_at TEXT NOT NULL,originals_json TEXT NOT NULL)"
        )
        for table, before, values in updates:
            db.execute(
                f"UPDATE {table} SET "
                + ",".join(f"{key}=?" for key in values)
                + " WHERE rowid=?",
                (*values.values(), before["migration_rowid"]),
            )
        for table, before in deletions:
            db.execute(
                f"DELETE FROM {table} WHERE rowid=?", (before["migration_rowid"],)
            )
        originals = [{"table": t, "row": r} for t, r, _ in updates] + [
            {"table": t, "row": r} for t, r in deletions
        ]
        db.execute(
            "INSERT INTO ownership_migrations VALUES(?,?,?)",
            (
                MARKER,
                datetime.now(UTC).isoformat(),
                json.dumps(originals, ensure_ascii=False),
            ),
        )
        db.commit()
        return {
            "changed_rows": len(originals),
            "archived_messages": len(deletions),
            "backup": str(backup),
            "replayed_operations": 0,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", default=[])
    parser.add_argument("--database", type=Path, action="append", default=[])
    args = parser.parse_args()
    for path in args.config:
        print(json.dumps({"path": str(path), **migrate_config(path)}))
    for path in args.database:
        print(json.dumps({"path": str(path), **migrate_database(path)}))
