"""Economy is the only research decision owner, including durable restart paths."""

import json
import sqlite3
from contextlib import closing
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from iag.applications.registry import builtin_application_registry
from iag.core.conversation_store import ConversationStore
from iag.core.research_ownership import require_current_config
from iag.harness import (
    AgentHarness,
    AgentRole,
    GameDate,
    HarnessAction,
    PlanTask,
    StructuredPlan,
)
from iag.harness.contracts import HarnessConfig, HarnessEvent, SubmissionReceipt
from iag.harness.planner import PlanningOutcome
from iag.harness.plans import PlanBook
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import full_config, observation
from scripts.migration.research_ownership import (
    config_document,
    import_research_history,
    migrate_database,
    permissions,
    research_application_plan,
)


def research_plan():
    return StructuredPlan(
        plan_id="research-project",
        title="Economy research",
        objective="Model selected research",
        role=AgentRole.ECONOMY,
        tasks=[
            PlanTask(
                node_id="select-tech",
                title="Research",
                due="2200.02.01",
                action=HarnessAction(
                    action_type="start_research",
                    arguments={"area": "physics", "technology_id": "tech_shields_2"},
                ),
            )
        ],
    )


def test_no_role_mode_or_deterministic_selector():
    assert "research" not in {r.value for r in AgentRole}
    assert not hasattr(AgentHarness, "_run_research")
    for key, value in [
        ("research_decision_mode", "model"),
        ("research_priorities", []),
    ]:
        with pytest.raises(ValidationError):
            HarnessConfig(**{key: value})
        with pytest.raises(ValueError, match="migration"):
            require_current_config({key: value})
    with pytest.raises(ValueError):
        require_current_config({"roles": {"research": {}}})


def test_single_owner_registry():
    registry = builtin_application_registry()
    manifests = registry.all()
    owners = {m.application_id for m in manifests if "start_research" in m.action_types}
    assert owners == {"economy_governance"}
    assert all(m.application_id != "research_strategy" for m in manifests)


def test_both_economy_entrypoints_describe_sole_research_ownership():
    from iag.core.paths import economy_governance_root
    from iag.harness.governance import ROLE_RESPONSIBILITIES

    assert (
        "Economy alone owns all technology routes" in ROLE_RESPONSIBILITIES["economy"]
    )
    prompt = (
        economy_governance_root() / "prompts" / "grey_tempest_conversation_zh.md"
    ).read_text(encoding="utf-8")
    assert "没有独立科研部门或科研模型" in prompt
    assert "包括服务于军事或外交目标的科技" in prompt


@pytest.mark.parametrize(
    "kind",
    [
        "research_completed",
        "technology_available",
        "research_rejected",
        "research_conditions_changed",
    ],
)
def test_research_event_runs_only_economy(tmp_path, kind):
    h = AgentHarness(tmp_path / "h.sqlite", full_config())
    planner = Mock()
    planner.plan_department.return_value = PlanningOutcome(
        no_action_reason="Economy re-evaluated"
    )
    h.store.set_state(
        "s",
        "c",
        h.CADENCE_KEY,
        {
            "leader_next": "2204.01.01",
            "economy_next": "2201.01.01",
            "military_next": "2201.01.01",
            "diplomacy_next": "2201.01.01",
        },
    )
    event = HarnessEvent(event_id=kind, event_chain_id=kind, kind=kind)
    with patch.object(h, "_planner", return_value=planner):
        result = h.tick("s", "c", observation(), event=event)
    assert result.planned_roles == [AgentRole.ECONOMY]
    assert planner.plan_department.call_args.kwargs["role"] == AgentRole.ECONOMY
    planner.plan_leader.assert_not_called()


def test_restart_due_date_and_failed_research_correction_owned_by_economy(tmp_path):
    path = tmp_path / "h.sqlite"
    store = HarnessStore(path)
    PlanBook(store).persist("s", "c", research_plan(), current_date="2200.01.01")
    reopened = HarnessStore(path)
    assert reopened.claim_next_task("s", "c", GameDate.parse("2200.01.30")) is None
    request = reopened.claim_next_task("s", "c", GameDate.parse("2200.02.01"))[
        "request"
    ]
    assert (
        request["role"] == "economy"
        and request["application_id"] == "economy_governance"
    )
    reopened.finish_accepted(
        request, SubmissionReceipt(accepted=False, error="native condition changed")
    )
    again = HarnessStore(path)
    assert again.corrections("s", "c", pending_only=True)[0]["role"] == "economy"
    assert again.claim_next_task("s", "c", GameDate.parse("2200.02.02")) is None


def old_harness(path):
    store = HarnessStore(path)
    PlanBook(store).persist("s", "c", research_plan(), current_date="2200.01.01")
    with store.connect() as db:
        plan = json.loads(
            db.execute("SELECT plan_json FROM current_plans").fetchone()[0]
        )
        plan["role"] = "research"
        plan["tasks"][0]["action"]["application_id"] = "research_strategy"
        db.execute(
            "UPDATE current_plans SET role='research',plan_json=?", (json.dumps(plan),)
        )
        action = plan["tasks"][0]["action"]
        db.execute(
            "UPDATE schedule SET role='research',action_json=?", (json.dumps(action),)
        )
    return store


def test_explicit_migration_preserves_identity_and_restarts_once(tmp_path):
    path = tmp_path / "old.sqlite"
    old_harness(path)
    with pytest.raises(ValueError, match="migration"):
        HarnessStore(path)
    outcome = migrate_database(path)
    assert outcome["replayed_operations"] == 0 and outcome["changed_rows"] == 2
    store = HarnessStore(path)
    plan = store.current_plans("s", "c")[0]
    assert plan["role"] == "economy" and plan["plan_id"] == "research-project"
    request = store.claim_next_task("s", "c", GameDate.parse("2200.02.01"))["request"]
    assert request["application_id"] == "economy_governance"
    assert (
        request["plan_id"] == "research-project" and request["node_id"] == "select-tech"
    )
    assert migrate_database(path) == {"already_migrated": True}
    with sqlite3.connect(path) as db:
        archive = json.loads(
            db.execute("SELECT originals_json FROM ownership_migrations").fetchone()[0]
        )
    assert archive[0]["row"]["role"] == "research"


def test_migration_refuses_two_current_plans_without_mutation(tmp_path):
    path = tmp_path / "old.sqlite"
    store = old_harness(path)
    PlanBook(store).persist(
        "s",
        "c",
        research_plan().model_copy(update={"plan_id": "economy-other"}),
        current_date="2200.01.01",
    )
    with pytest.raises(ValueError, match="silently merged"):
        migrate_database(path)
    with sqlite3.connect(path) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM current_plans WHERE role='research'"
            ).fetchone()[0]
            == 1
        )


def test_config_migration_archives_in_caller_not_hidden_routes():
    old = {
        "research_decision_mode": "model",
        "research_priorities": [],
        "roles": {"economy": {"system_prompt": "keep"}, "research": {}},
        "application_model_profiles": [
            {"application_id": "research_strategy", "profile_id": "r"},
            {"application_id": "economy_governance", "profile_id": "e"},
        ],
        "application_model_bindings": {
            "research_strategy": "r",
            "economy_governance": "e",
        },
    }
    new = config_document(old)
    require_current_config(new)
    assert new["roles"] == {"economy": {"system_prompt": "keep"}}
    assert old["research_decision_mode"] == "model"
    with pytest.raises(ValueError, match="priorities"):
        config_document({"research_priorities": ["military"]})


def test_permission_union_is_scope_checked():
    grant = {
        "country_id": 0,
        "revision": 7,
        "execution_authorized": True,
        "risk_classes": ["state_change"],
    }
    result = permissions(
        {
            "research_strategy": {**grant, "action_types": ["start_research"]},
            "economy_governance": {**grant, "action_types": ["build_building"]},
        }
    )
    assert set(result) == {"economy_governance"}
    assert set(result["economy_governance"]["action_types"]) == {
        "start_research",
        "build_building",
    }
    with pytest.raises(ValueError, match="scope conflict"):
        permissions(
            {
                "research_strategy": {**grant, "country_id": 1},
                "economy_governance": grant,
            }
        )


def test_uncertain_submission_migration_never_replays(tmp_path):
    path = tmp_path / "old.sqlite"
    store = HarnessStore(path)
    PlanBook(store).persist("s", "c", research_plan(), current_date="2200.01.01")
    request = store.claim_next_task("s", "c", GameDate.parse("2200.02.01"))["request"]
    with store.connect() as db:
        db.execute("UPDATE intents SET role='research'")
        before = db.execute("SELECT request_json FROM intents").fetchone()[0]
    with pytest.raises(ValueError, match="Unsettled"):
        migrate_database(path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT request_json FROM intents").fetchone()[0] == before
        assert (
            db.execute("SELECT intent_id FROM intents").fetchone()[0]
            == request["intent_id"]
        )
    assert not path.with_name(path.name + ".research_to_economy_20261114.bak").exists()


def history_pair(tmp_path):
    source = tmp_path / "research.sqlite"
    target = tmp_path / "economy.sqlite"
    for path in (source, target):
        ConversationStore(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE conversations SET campaign_id='0123456789abcdef'")
    grant = {"country_id": 0, "revision": 7, "execution_authorized": True}
    for path, owner, action in (
        (source, "research_strategy", "start_research"),
        (target, "economy_governance", "build_building"),
    ):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "INSERT INTO state VALUES(?,?,?,?)",
                (
                    "campaign",
                    "native_capability_permissions",
                    json.dumps({owner: {**grant, "action_types": [action]}}),
                    "test",
                ),
            )
    with closing(sqlite3.connect(source)) as db, db:
        db.execute(
            "INSERT INTO messages(conversation_id,created_at,role,content) VALUES('campaign','test','assistant','Original research opinion')"
        )
        db.execute(
            "INSERT INTO state VALUES(?,?,?,?)",
            (
                "campaign",
                "application_plan:research_strategy",
                json.dumps(
                    {"application_id": "research_strategy", "plan_id": "same-plan"}
                ),
                "test",
            ),
        )
    return source, target


def test_history_import_keeps_audit_not_an_independent_conversation(tmp_path):
    source, target = history_pair(tmp_path)
    before = source.read_bytes()
    result = import_research_history(source, target)
    assert result == {
        "archived_messages": 1,
        "transferred_state": 2,
        "replayed_operations": 0,
    }
    assert source.read_bytes() == before
    assert import_research_history(source, target) == {"already_imported": True}
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
        plan = json.loads(
            db.execute(
                "SELECT value_json FROM state WHERE key='application_plan:economy_governance'"
            ).fetchone()[0]
        )
        assert plan == {"application_id": "economy_governance", "plan_id": "same-plan"}
        grants = json.loads(
            db.execute(
                "SELECT value_json FROM state WHERE key='native_capability_permissions'"
            ).fetchone()[0]
        )
        assert grants["economy_governance"]["action_types"] == [
            "build_building",
            "start_research",
        ]
        audit = json.loads(
            db.execute("SELECT originals_json FROM ownership_migrations").fetchone()[0]
        )
        assert audit["source"]["messages"][0]["content"] == "Original research opinion"
        assert len(audit["destination_originals"]) == 1


def test_history_import_refuses_permission_collision_atomically(tmp_path):
    source, target = history_pair(tmp_path)
    with sqlite3.connect(source) as db:
        db.execute(
            "UPDATE state SET value_json=? WHERE key='native_capability_permissions'",
            (json.dumps({"economy_governance": {"country_id": 999}}),),
        )
    with pytest.raises(ValueError, match="Conflicting permission"):
        import_research_history(source, target)
    with sqlite3.connect(target) as db:
        assert db.execute("SELECT count(*) FROM state").fetchone()[0] == 1


def test_application_plan_fact_namespace_is_migrated_not_aliased():
    old = {
        "application_id": "research_strategy",
        "nodes": [
            {
                "activation_conditions": [
                    {
                        "fact": "/fields/physics/current/technology_id",
                        "operator": "eq",
                        "value": "tech_physics_1",
                    }
                ]
            }
        ],
        "runtime": {
            "nodes": {
                "done": {"result": {"run_id": "keep", "state": "confirmed_by_packet"}}
            },
            "last_facts": {"/fields/physics/current/technology_id": "old"},
            "evaluated_at": "old",
        },
    }
    new = research_application_plan(old)
    assert (
        new["nodes"][0]["activation_conditions"][0]["fact"]
        == "/research/fields/physics/current/technology_id"
    )
    assert new["runtime"]["nodes"] == old["runtime"]["nodes"]
    assert "last_facts" not in new["runtime"]
    assert old["application_id"] == "research_strategy"
    old["runtime"]["nodes"]["done"]["provisional"] = True
    with pytest.raises(ValueError, match="Unsettled"):
        research_application_plan(old)


def test_retired_conversation_authority_requires_explicit_migration(tmp_path):
    source, target = history_pair(tmp_path)
    with pytest.raises(ValueError, match="migration"):
        ConversationStore(source)
    import_research_history(source, target)
    ConversationStore(target)
