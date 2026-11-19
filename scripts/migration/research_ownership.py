"""Explicit offline research-to-economy migration. No game connections or replay.

Run with --database PATH and/or --config PATH. Backups and original changed rows
are mandatory. Stop application workers first. Conflicting plans and unsettled
research submissions are refused before mutation; resolve them with evidence.
"""

from __future__ import annotations

import argparse
import copy
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

OLD = "research_strategy"
NEW = "economy_governance"
MARKER = "research_to_economy_20261114"


def config_document(original):
    value = copy.deepcopy(original)
    if value.get("research_priorities"):
        raise ValueError(
            "Nonempty deterministic research priorities require an explicit Economy directive; no automatic strategy conversion."
        )
    value.pop("research_priorities", None)
    value.pop("research_decision_mode", None)
    if "native_capability_assignments" in value:
        value["native_capability_assignments"] = {
            action: NEW if owner == OLD else owner
            for action, owner in value["native_capability_assignments"].items()
        }
    if "roles" in value:
        value["roles"].pop("research", None)
    profiles = value.get("application_model_profiles")
    if profiles is not None:
        if any(
            p.get("inherit_model_from_application_id") == OLD
            for p in profiles
            if p.get("application_id") != OLD
        ):
            raise ValueError(
                "Another Application inherits the retired research model. Select its model explicitly first."
            )
        value["application_model_profiles"] = [
            p for p in profiles if p.get("application_id") != OLD
        ]
    if "application_model_bindings" in value:
        value["application_model_bindings"].pop(OLD, None)
    return value


def owned_contract(value):
    """Only typed ownership fields change; handles, hashes and text never do."""
    if isinstance(value, list):
        return [owned_contract(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: owned_contract(item) for key, item in value.items()}
    if result.get("application_id") == OLD:
        result["application_id"] = NEW
    if result.get("role") == "research":
        result["role"] = "economy"
    return result


def permissions(value):
    value = copy.deepcopy(value)
    old = value.pop(OLD, None)
    if old is None:
        return value
    # Authority records carry actor, world and permission revision. Combining
    # conflicting scopes would silently widen privileges.
    if NEW not in value:
        value[NEW] = owned_contract(old)
        return value
    new = value[NEW]
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise TypeError("Permission shape requires explicit review.")
    for key in set(old) | set(new):
        if key in {"application_id", "action_types"}:
            continue
        if old.get(key) != new.get(key):
            raise ValueError(f"Research/economy permission scope conflict: {key}")
    new["action_types"] = sorted(
        set(old.get("action_types", [])) | set(new.get("action_types", []))
    )
    return value


def research_application_plan(value):
    """Rebind the retired plan's typed fact paths, never its original audit."""
    from iag.core.application_plan import _execution_is_provisional

    runtime = value.get("runtime", {})
    for node in runtime.get("nodes", {}).values():
        if node.get("provisional") or _execution_is_provisional(node.get("result", {})):
            raise ValueError(
                "Unsettled research Application plan requires reconciliation."
            )

    def move(item):
        if isinstance(item, list):
            return [move(child) for child in item]
        if not isinstance(item, dict):
            return item
        result = {key: move(child) for key, child in item.items()}
        if isinstance(result.get("fact"), str):
            if not result["fact"].startswith("/"):
                raise ValueError("Research fact path is not a verified JSON pointer.")
            result["fact"] = "/research" + result["fact"]
        return result

    result = move(owned_contract(value))
    if "runtime" in result:
        # Recompute observed facts in the new namespace; retain node execution
        # state, run IDs and receipts so completed work is never re-executed.
        for key in (
            "last_facts",
            "last_fact_presence",
            "evaluated_at",
            "last_anomaly",
            "waivers",
        ):
            result["runtime"].pop(key, None)
    return result


def migrate_database(path: Path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    backup = path.with_name(path.name + f".{MARKER}.bak")
    try:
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
            return {"already_migrated": True}
        db.execute("BEGIN IMMEDIATE")
        if "intents" in tables:
            pending = [
                r
                for r in db.execute(
                    "SELECT intent_id,state,role,request_json FROM intents WHERE state NOT IN ('verified','rejected','failed')"
                )
                if r["role"] == "research"
                or owned_contract(json.loads(r["request_json"]))
                != json.loads(r["request_json"])
            ]
            if pending:
                raise ValueError(
                    f"Unsettled research intents require reconciliation, never replay: {[dict(r) for r in pending]}"
                )
        if "schedule" in tables:
            for row in db.execute(
                "SELECT role,state,action_json FROM schedule WHERE state IN ('claimed','accepted','uncertain')"
            ):
                value = json.loads(row["action_json"])
                if row["role"] == "research" or owned_contract(value) != value:
                    raise ValueError(
                        "Unsettled research schedule requires reconciliation before migration."
                    )
        if "executions" in tables:
            for row in db.execute("SELECT request_id,payload,state FROM executions"):
                payload = json.loads(row["payload"])
                if owned_contract(payload) != payload and row["state"] not in {
                    "verified",
                    "rejected",
                    "failed",
                    "rejected_before_post",
                }:
                    raise ValueError(
                        f"Unsettled execution {row['request_id']} requires reconciliation before migration."
                    )
        if "current_plans" in tables:
            collision = db.execute(
                "SELECT r.session_id,r.country_id FROM current_plans r JOIN current_plans e ON r.session_id=e.session_id AND r.country_id=e.country_id WHERE r.role='research' AND e.role='economy'"
            ).fetchall()
            if collision:
                raise ValueError(
                    f"Two current plans cannot be silently merged: {[dict(r) for r in collision]}"
                )
        changes = []
        for table in ("current_plans", "schedule", "intents", "corrections"):
            if table not in tables:
                continue
            for row in db.execute(
                f"SELECT rowid AS migration_rowid,* FROM {table}"
            ).fetchall():
                before = dict(row)
                updates = {"role": "economy"} if before["role"] == "research" else {}
                # Terminal submitted request/receipt bytes remain immutable audit evidence.
                for field in ("plan_json", "action_json"):
                    if field in before:
                        value = json.loads(before[field])
                        new = owned_contract(value)
                        if value != new:
                            updates[field] = json.dumps(new, ensure_ascii=False)
                if updates:
                    changes.append((table, before, updates))
        if "harness_state" in tables:
            for row in db.execute(
                "SELECT rowid AS migration_rowid,* FROM harness_state"
            ).fetchall():
                value = json.loads(row["value_json"])
                new = copy.deepcopy(value)
                if isinstance(new, dict) and any(
                    k in new for k in ("research_decision_mode", "research_priorities")
                ):
                    new = config_document(new)
                if row["key"] == "context.role_summaries.v2" and isinstance(new, dict):
                    # Preserve old opinions in the archive, never invent a new author.
                    new.pop("research", None)
                if new != value:
                    changes.append(
                        (
                            "harness_state",
                            dict(row),
                            {"value_json": json.dumps(new, ensure_ascii=False)},
                        )
                    )
        if "settings" in tables:
            for row in db.execute(
                "SELECT rowid AS migration_rowid,* FROM settings WHERE namespace LIKE 'config/%'"
            ).fetchall():
                value = json.loads(row["value"])
                new = config_document(value)
                if value != new:
                    changes.append(
                        (
                            "settings",
                            dict(row),
                            {"value": json.dumps(new, ensure_ascii=False)},
                        )
                    )
        if "messages" in tables and "speaker" in {
            r[1] for r in db.execute("PRAGMA table_info(messages)")
        }:
            for row in db.execute(
                "SELECT rowid AS migration_rowid,* FROM messages WHERE role='research'"
            ).fetchall():
                changes.append(("messages", dict(row), {"role": "economy"}))
        if "state" in tables:
            for row in db.execute(
                "SELECT rowid AS migration_rowid,* FROM state"
            ).fetchall():
                value = json.loads(row["value_json"])
                key = row["key"]
                newkey = key
                new = value
                if key == "native_capability_permissions":
                    new = permissions(value)
                if key.endswith(("." + OLD, ":" + OLD)):
                    newkey = key[: -len(OLD)] + NEW
                    if db.execute(
                        "SELECT 1 FROM state WHERE conversation_id=? AND key=?",
                        (row["conversation_id"], newkey),
                    ).fetchone():
                        raise ValueError(
                            f"Existing economy Application plan/history collision: {key}"
                        )
                    new = (
                        research_application_plan(value)
                        if key == "application_plan:" + OLD
                        else owned_contract(value)
                    )
                if new != value or newkey != key:
                    changes.append(
                        (
                            "state",
                            dict(row),
                            {
                                "key": newkey,
                                "value_json": json.dumps(new, ensure_ascii=False),
                            },
                        )
                    )
        # Use another read connection for SQLite's backup API while this writer
        # holds the migration lock. This includes the committed WAL snapshot.
        if backup.exists():
            raise ValueError(
                f"Backup already exists without a completed migration: {backup}"
            )
        with sqlite3.connect(path) as source, sqlite3.connect(backup) as target:
            source.backup(target)
        db.execute(
            "CREATE TABLE IF NOT EXISTS ownership_migrations(name TEXT PRIMARY KEY, completed_at TEXT NOT NULL, originals_json TEXT NOT NULL)"
        )
        for table, before, updates in changes:
            db.execute(
                f"UPDATE {table} SET "
                + ",".join(f"{key}=?" for key in updates)
                + " WHERE rowid=?",
                (*updates.values(), before["migration_rowid"]),
            )
        db.execute(
            "INSERT INTO ownership_migrations VALUES(?,?,?)",
            (
                MARKER,
                datetime.now(UTC).isoformat(),
                json.dumps(
                    [{"table": t, "row": b} for t, b, _ in changes], ensure_ascii=False
                ),
            ),
        )
        db.commit()
        return {
            "changed_rows": len(changes),
            "backup": str(backup),
            "replayed_operations": 0,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def migrate_config(path: Path):
    original = path.read_text(encoding="utf-8-sig")
    old = json.loads(original)
    new = config_document(old)
    if new == old:
        return {"changed": False}
    backup = path.with_name(path.name + f".{MARKER}.bak")
    with backup.open("x", encoding="utf-8") as handle:
        handle.write(original)
    path.write_text(
        json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {"changed": True, "backup": str(backup)}


def import_research_history(source_path: Path, economy_path: Path):
    """Import the retired private store as audit plus transferable research work.

    Messages stay historical evidence, not a second live model conversation. The
    source file is read-only and remains intact. Plans/permissions collide loudly.
    """
    import hashlib

    source = sqlite3.connect(f"{source_path.resolve().as_uri()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    target = sqlite3.connect(economy_path)
    target.row_factory = sqlite3.Row
    try:
        snapshot = {
            table: [dict(r) for r in source.execute(f"SELECT * FROM {table}")]
            for table in ("conversations", "messages", "state", "application_state")
        }
        encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
        marker = MARKER + ":history:" + hashlib.sha256(encoded.encode()).hexdigest()
        target.execute("BEGIN IMMEDIATE")
        target.execute(
            "CREATE TABLE IF NOT EXISTS ownership_migrations(name TEXT PRIMARY KEY, completed_at TEXT NOT NULL, originals_json TEXT NOT NULL)"
        )
        if target.execute(
            "SELECT 1 FROM ownership_migrations WHERE name=?", (marker,)
        ).fetchone():
            target.rollback()
            return {"already_imported": True}
        conversation_map = {}
        for row in snapshot["conversations"]:
            if not row["campaign_id"]:
                continue  # Unbound discussion is retained only in the audit archive.
            dest = target.execute(
                "SELECT conversation_id FROM conversations WHERE campaign_id=?",
                (row["campaign_id"],),
            ).fetchone()
            if not dest:
                raise ValueError(
                    f"No Economy conversation bound to campaign {row['campaign_id']}"
                )
            conversation_map[row["conversation_id"]] = dest[0]
        transfers = []
        destination_originals = []
        for row in snapshot["state"]:
            key = row["key"]
            value = json.loads(row["value_json"])
            if row["conversation_id"] not in conversation_map:
                if key.startswith("application_plan:"):
                    raise ValueError(
                        "Unbound research plan cannot be reassigned without campaign evidence."
                    )
                continue
            dest = conversation_map[row["conversation_id"]]
            if key == "native_capability_permissions":
                prior = target.execute(
                    "SELECT * FROM state WHERE conversation_id=? AND key=?", (dest, key)
                ).fetchone()
                current = json.loads(prior["value_json"]) if prior else {}
                if any(
                    current[owner] != value[owner]
                    for owner in current.keys() & value.keys()
                ):
                    raise ValueError("Conflicting permission records")
                if prior:
                    destination_originals.append(dict(prior))
                value = permissions({**current, **value})
            elif key.startswith("application_plan") and key.endswith(":" + OLD):
                key = key[: -len(OLD)] + NEW
                value = (
                    research_application_plan(value)
                    if row["key"] == "application_plan:" + OLD
                    else owned_contract(value)
                )
                if target.execute(
                    "SELECT 1 FROM state WHERE conversation_id=? AND key=?", (dest, key)
                ).fetchone():
                    raise ValueError(f"Existing Economy plan/history conflict: {key}")
            elif key.startswith("last_research_"):
                if target.execute(
                    "SELECT 1 FROM state WHERE conversation_id=? AND key=?", (dest, key)
                ).fetchone():
                    raise ValueError(
                        f"Existing research execution audit conflict: {key}"
                    )
            else:
                continue
            transfers.append(
                (dest, key, json.dumps(value, ensure_ascii=False), row["updated_at"])
            )
        for row in transfers:
            target.execute(
                "INSERT INTO state VALUES(?,?,?,?) ON CONFLICT(conversation_id,key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                row,
            )
        archive = json.dumps(
            {"source": snapshot, "destination_originals": destination_originals},
            ensure_ascii=False,
        )
        target.execute(
            "INSERT INTO ownership_migrations VALUES(?,?,?)",
            (marker, datetime.now(UTC).isoformat(), archive),
        )
        target.commit()
        return {
            "archived_messages": len(snapshot["messages"]),
            "transferred_state": len(transfers),
            "replayed_operations": 0,
        }
    except Exception:
        target.rollback()
        raise
    finally:
        source.close()
        target.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, action="append", default=[])
    parser.add_argument("--config", type=Path, action="append", default=[])
    parser.add_argument("--research-history", type=Path)
    parser.add_argument("--economy-history", type=Path)
    args = parser.parse_args()
    for path in args.database:
        print(json.dumps({"path": str(path), **migrate_database(path)}))
    for path in args.config:
        print(json.dumps({"path": str(path), **migrate_config(path)}))
    if args.research_history or args.economy_history:
        if not (args.research_history and args.economy_history):
            parser.error("Both history paths are required")
        print(
            json.dumps(
                import_research_history(args.research_history, args.economy_history)
            )
        )
