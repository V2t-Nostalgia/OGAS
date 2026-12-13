"""Retired identities are rejected, never aliased to another decision maker."""

import json
import sqlite3

import pytest
from pydantic import ValidationError

from iag.core.research_ownership import require_current_config
from iag.harness.contracts import AgentRole, HarnessConfig, HarnessEvent
from iag.harness.experiment_deployments import (
    hosted_single_model_platform_config,
    local_multi_instance_platform_config,
)
from iag.harness.runtime import AgentHarness
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import full_config, observation
from iag.platform.store import PlatformStore
from scripts.migration.retire_coordinator import (
    MARKER,
    config_document,
    migrate_config,
    migrate_database,
)


def test_no_configurable_or_callable_role():
    assert "coordinator" not in {role.value for role in AgentRole}
    assert "coordinator" not in HarnessConfig.model_fields
    for profile in (hosted_single_model_platform_config(), local_multi_instance_platform_config()):
        assert set(profile["roles"]) == {
            "supreme_leader",
            "economy",
            "military",
            "diplomacy",
        }
    with pytest.raises(ValueError):
        AgentRole("coordinator")
    with pytest.raises(ValidationError):
        HarnessConfig(coordinator=None)


@pytest.mark.parametrize(
    "value",
    [
        {"coordinator": None},
        {"roles": {"coordinator": {}}},
        {"roles": {"coordinator": None}},
        {"application_model_bindings": {"coordinator": "model"}},
        {"application_model_profiles": [{"application_id": "coordinator"}]},
        {"native_capability_assignments": {"start_research": "coordinator"}},
    ],
)
def test_retired_config_rejected(value):
    with pytest.raises(ValueError, match="Coordinator"):
        require_current_config(value)


def test_invalid_direct_message_does_not_fall_through_to_cadence(tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("A rejected role must not invoke any model or dispatch work")

    harness = AgentHarness(
        tmp_path / "h.sqlite", full_config(), completion_fn=forbidden
    )
    harness._dispatch_due = forbidden
    result = harness.tick(
        "s",
        "c",
        observation(),
        event=HarnessEvent(
            event_id="invalid",
            event_chain_id="invalid",
            kind="player_message",
            payload={"role": "coordinator", "message": "Plan now"},
        ),
    )
    assert "unknown_player_message_role:coordinator" in result.errors
    assert result.model_calls == 0 and not result.planned_roles


def test_explicit_config_migration_preserves_original_and_other_models(tmp_path):
    old = {
        "roles": {
            "coordinator": {"model": {"model_id": "old"}},
            "economy": {"model": {"model_id": "economy"}},
        },
        "experts": [],
    }
    path = tmp_path / "config.json"
    raw = json.dumps(old).encode()
    path.write_bytes(raw)
    result = migrate_config(path)
    assert result["changed"]
    assert path.with_name(path.name + "." + MARKER + ".bak").read_bytes() == raw
    current = json.loads(path.read_text())
    assert current == {"roles": {"economy": old["roles"]["economy"]}, "experts": []}
    assert config_document(old) == current and "coordinator" in old["roles"]
    assert migrate_config(path) == {"changed": False}


def test_archival_migration_restart_and_single_consumption(tmp_path):
    path = tmp_path / "platform.sqlite"
    store = PlatformStore(path)
    store.put("config/s", "0", {"roles": {"coordinator": {}, "economy": {}}})
    store.message("s", 0, "coordinator", "assistant", "Original strategy")
    store.message("s", 0, "economy", "assistant", "Economy history")
    store.close()
    with pytest.raises(ValueError, match="Coordinator"):
        PlatformStore(path)
    result = migrate_database(path)
    assert result["changed_rows"] == 2 and result["replayed_operations"] == 0
    with sqlite3.connect(result["backup"]) as backup:
        assert (
            backup.execute(
                "SELECT text FROM messages WHERE role='coordinator'"
            ).fetchone()[0]
            == "Original strategy"
        )
    reopened = PlatformStore(path)
    assert reopened.get("config/s", "0") == {"roles": {"economy": {}}}
    assert [m["text"] for m in reopened.messages("s", 0)] == ["Economy history"]
    archive = json.loads(
        reopened.db.execute(
            "SELECT originals_json FROM ownership_migrations"
        ).fetchone()[0]
    )
    assert any(row["row"].get("role") == "coordinator" for row in archive)
    reopened.close()
    assert migrate_database(path) == {"already_migrated": True}


def test_summary_archived_not_reassigned_to_department(tmp_path):
    path = tmp_path / "h.sqlite"
    store = HarnessStore(path)
    old = {"coordinator": {"text": "old opinion"}, "economy": {"text": "own opinion"}}
    store.set_state("s", "c", "context.role_summaries.v2", old)
    with pytest.raises(ValueError, match="Coordinator"):
        HarnessStore(path)
    assert migrate_database(path)["changed_rows"] == 1
    assert HarnessStore(path).get_state("s", "c", "context.role_summaries.v2") == {
        "economy": old["economy"]
    }


@pytest.mark.parametrize(
    "table", ["current_plans", "schedule", "intents", "corrections"]
)
def test_ambiguous_plan_owner_refused_without_partial_migration(tmp_path, table):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute(f"CREATE TABLE {table}(role TEXT)")
        db.execute(f"INSERT INTO {table} VALUES(?)", ("coordinator",))
        db.execute("CREATE TABLE settings(namespace TEXT,key TEXT,value TEXT)")
        db.execute(
            "INSERT INTO settings VALUES(?,?,?)",
            ("config/s", "0", '{"roles":{"coordinator":{}}}'),
        )
    with pytest.raises(ValueError, match="evidenced department owner"):
        migrate_database(path)
    with sqlite3.connect(path) as db:
        assert db.execute(f"SELECT role FROM {table}").fetchone()[0] == "coordinator"
        assert "coordinator" in db.execute("SELECT value FROM settings").fetchone()[0]
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name='ownership_migrations'"
        ).fetchall()
    assert not list(tmp_path.glob("*.bak"))


def test_migration_refuses_inherited_or_assigned_retired_owner():
    for old in [
        {
            "application_model_profiles": [
                {
                    "application_id": "economy_governance",
                    "inherit_model_from_application_id": "coordinator",
                }
            ]
        },
        {"native_capability_assignments": {"start_research": "coordinator"}},
    ]:
        with pytest.raises(ValueError):
            config_document(old)
