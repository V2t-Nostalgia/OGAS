import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from iag.harness.contracts import AgentRole, ModelRoleConfig
from iag.harness.planner import (
    HimaPlanningService,
    RoleModelInvoker,
    plan_output_schema,
)
from iag.harness.semantic_presentation import SemanticPresentation
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import endpoint, full_config, observation
from iag.rules.decision_facts import content_hash

SCOPE = {
    "session_id": "s",
    "country_id": "0",
    "role": "economy",
    "snapshot_id": "a" * 64,
}
HANDLE = "b" * 32
EXPRESSION = [
    "potential",
    "=",
    [
        [
            "OR",
            "=",
            [
                ["NOT", "=", [["is_machine_empire", "=", "yes"]]],
                ["has_civic", "=", "civic_machine_servitor"],
                ["AND", "=", [["has_trait", "=", "x"], ["has_trait", "=", "y"]]],
            ],
        ]
    ],
]


def fixture():
    definition = {
        "definition": "Declared potential",
        "unit": "ordered expression",
        "scope": "definition",
        "time_basis": "definition applicability",
        "value_type": "string",
        "source_path": "file:2/potential",
        "divisor": 1,
    }
    evidence = {
        "source_kind": "rule_definition",
        "source_id": "12",
        "source_sha256": "c" * 64,
        "path": "technology.txt:2",
    }
    fact = {
        "metric": "constraint_expression",
        "subject": "technology:tech_x",
        "definition": definition,
        "value": json.dumps(EXPRESSION),
        "origin": "literal",
        "quality": "known",
        "applicability": "definition_only",
        "condition": "definition declaration",
        "evidence": [evidence],
    }
    f, d, e = content_hash(fact), content_hash(definition), content_hash(evidence)
    compact = {k: v for k, v in fact.items() if k not in {"definition", "evidence"}}
    compact.update(definition_ref=d, evidence_refs=[e])
    bundle = {
        "subject": "technology:tech_x",
        "fact_refs": [f],
        "binding": {"correspondence": "unknown", "resolution": "resolved"},
        "unresolved": [],
        "contextual_cost": {"quality": "unknown", "value": None},
        "actual_effect": {"quality": "unknown", "value": None},
        "job_capacity": {"quality": "unknown", "value": None},
    }
    page = {
        "domain_complete": False,
        "next_offset": 7,
        "evaluated": 7,
        "instances": [
            {
                "instance_id": HANDLE,
                "action_type": "start_research",
                "parameters": {"technology_id": "tech_x", "area": "society"},
                "native_validation": {
                    "native_is_valid": True,
                    "native_reason": "Other Tech",
                },
            }
        ],
        "candidate_evidence": {
            "by_instance": {
                HANDLE: {
                    "definition_ref": "technology:tech_x",
                    "status": "definition_only",
                }
            },
            "definitions": {"technology:tech_x": bundle},
            "fact_dictionary": {f: compact},
            "metric_definitions": {d: definition},
            "sources": {e: evidence},
        },
    }
    return page, fact


def view(store=None):
    return SemanticPresentation(scope=SCOPE, actions={"start_research"}, store=store)


def test_scoped_bidirectional_mapping_and_lossless_conditions():
    page, fact = fixture()
    original = deepcopy(page)
    p = view()
    messages, _ = p.request([{"role": "tool", "content": json.dumps(page)}])
    ref = p.reference(fact)
    assert ref.startswith("E") and len(ref) < 12
    assert p.resolve(ref, scope=SCOPE) == fact
    assert p.records[ref]["view"]["value"] == EXPRESSION
    assert page == original
    assert (
        p.restore_handles(
            json.loads(messages[1]["content"])["instances"][0]["instance_id"]
        )
        == HANDLE
    )
    assert 'next_offset' not in json.loads(messages[1]["content"])
    assert not json.loads(messages[1]["content"])["domain_complete"]
    with pytest.raises(ValueError, match="scope"):
        p.resolve(ref, scope=dict(SCOPE, country_id="1"))
    with pytest.raises(ValueError):
        view().resolve(ref, scope=SCOPE)


def test_dictionary_deduplicates_repeated_pages_and_keeps_meaning_each_round():
    page, fact = fixture()
    p = view()
    messages = [{"role": "tool", "content": json.dumps(page)}] * 3
    first, _ = p.request(messages)
    ref = p.reference(fact)
    assert first[0]["content"].count('"metric":"constraint_expression"') == 1
    second, _ = p.request([{"role": "user", "content": "Use " + ref}])
    assert '"metric":"constraint_expression"' in second[0]["content"]
    assert '"definition":"Declared potential"' in second[0]["content"]
    assert p.reference(fact) == ref


@pytest.mark.parametrize("strategy,guard,visible", [("native_domain", None, False), ("native_domain", "tech_old", True), ("save", None, True)])
def test_research_candidate_guard_is_not_a_slot_observation(strategy, guard, visible):
    page, _ = fixture()
    offer = page["instances"][0]
    offer["parameters"]["expected_current_technology_id"] = guard
    offer["parameter_sources"] = {"strategy": strategy}
    original = deepcopy(page)
    p = view()
    messages, _ = p.request([{"role": "tool", "content": json.dumps(page)}])
    row = json.loads(messages[1]["content"])["instances"][0]
    assert ("expected_current_technology_id" in row["parameters"]) is visible
    assert row["parameters"]["technology_id"] == "tech_x"
    assert p.restore_handles(row["instance_id"]) == HANDLE
    assert page == original
    if strategy == "native_domain":
        assert row["decision_owner"] == "Economy Department"


def test_full_wire_sanitizes_summary_handoff_errors_history_and_provider_blocks():
    p = view()
    page, _ = fixture()
    messages = [
        {"role": "user", "content": "Handoff: " + json.dumps(page)},
        {
            "role": "system",
            "content": 'Summary: {"fingerprint":"base64/something=","value":7}',
        },
        {
            "role": "assistant",
            "content": "history " + "d" * 64,
            "responses_output": [{"text": "e" * 40}],
            "tool_calls": [
                {"id": "f" * 32, "function": {"name": "read", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "f" * 32, "content": "failure: " + "a" * 64},
    ]
    wire, tools = p.request(
        messages, [{"parameters": {"instance_id": {"pattern": "^[0-9a-f]{32}$"}}}]
    )
    serialized = json.dumps({"messages": wire, "tools": tools})
    for text in [
        "a" * 64,
        "c" * 64,
        "d" * 64,
        "e" * 40,
        "f" * 32,
        HANDLE,
        "base64/something=",
    ]:
        assert text not in serialized
    assert wire[3]["tool_calls"][0]["id"] == wire[4]["tool_call_id"]
    assert any("fingerprint" in json.dumps(x) for x in p.export()["originals"].values())


def test_foreign_role_candidates_cannot_be_projected_or_registered():
    page, _ = fixture()
    p = SemanticPresentation(scope=dict(SCOPE, role="military"), actions={"move_fleet"})
    with pytest.raises(ValueError, match="authorized"):
        p.request([{"role": "user", "content": json.dumps(page)}])
    assert not p.records
    assert not p.handles


def test_checked_basis_not_arbitrary_claim_verification():
    page, fact = fixture()
    p = view()
    p.request([{"content": json.dumps(page)}])
    ref = p.reference(fact)
    value = {
        "tasks": [{"action": {"arguments": {"instance_id": next(iter(p.handles))}}}],
        "evidence_basis": [{"ref": ref, "use": "definition"}],
    }
    result = p.validate_result(value, require_basis=True)
    assert result["tasks"][0]["action"]["arguments"]["instance_id"] == HANDLE
    assert "evidence_basis" not in result
    for invalid in (
        {"ref": "E999.1", "use": "definition"},
        {"ref": ref, "use": "observation"},
    ):
        with pytest.raises(ValueError):
            p.validate_result(dict(value, evidence_basis=[invalid]))
    assert p.records[ref]["raw"]["applicability"] == "definition_only"


def test_unknown_fact_requires_hypothesis():
    _, fact = fixture()
    fact.update(quality="unknown", value=None)
    p = view()
    p.request([{"content": json.dumps(fact)}])
    ref = p.reference(fact)
    with pytest.raises(ValueError, match="hypothesis"):
        p.validate_result({"evidence_basis": [{"ref": ref, "use": "definition"}]})
    assert (
        p.validate_result({"evidence_basis": [{"ref": ref, "use": "hypothesis"}]}) == {}
    )


def test_invalid_bundle_citations_identify_all_refs_and_constituent_facts():
    page, fact = fixture()
    p = view()
    p.request([{"content": json.dumps(page)}])
    bundle = next(ref for ref, row in p.records.items() if row["kind"] == "definition")
    unknown = deepcopy(fact)
    unknown.update(quality="unknown", value=None)
    p.request([{"content": json.dumps(page)}, {"content": json.dumps(unknown)}])
    unknown_ref = p.reference(unknown)
    with pytest.raises(ValueError, match="Invalid citations") as caught:
        p.validate_result({"evidence_basis": [
            {"ref": bundle, "use": "definition"},
            {"ref": unknown_ref, "use": "observation"},
        ]})
    message = str(caught.value)
    assert f"{bundle}: kind=definition, requested_use=definition" in message
    assert f"{unknown_ref}: kind=fact, requested_use=observation, quality=unknown" in message
    assert p.reference(fact) in message
    assert "Do not change intended actions" in message
    assert not p.bases
    assert p.validate_result({"evidence_basis": [
        {"ref": p.reference(fact), "use": "definition"},
        {"ref": unknown_ref, "use": "hypothesis"},
    ]}) == {}


def test_existing_store_preserves_scope_and_original_facts(tmp_path):
    store = HarnessStore(tmp_path / "harness.sqlite3")
    p, other = view(store), view(store)
    assert p.serial != other.serial
    page, fact = fixture()
    p.request([{"content": json.dumps(page)}])
    saved = store.get_state("s", "0", f"semantic_evidence.{p.serial}")
    assert saved["records"][p.reference(fact)]["raw"] == fact
    assert saved["scope"] == SCOPE
    restored = SemanticPresentation.from_export(
        saved, scope=SCOPE, actions={"start_research"}, store=store
    )
    ref = restored.reference(fact)
    assert restored.resolve(ref, scope=SCOPE) == fact
    messages, _ = restored.request([{"role": "user", "content": ref}])
    assert "Declared potential" in messages[0]["content"]
    with pytest.raises(ValueError, match="scope"):
        SemanticPresentation.from_export(saved, scope=SCOPE, actions={"move_fleet"})


def test_invoker_restores_handles_before_original_validator_and_keeps_correction_bound():
    page, fact = fixture()
    p = view()
    calls, validated = [], []

    def complete(endpoint, messages, **kwargs):
        calls.append(deepcopy(messages))
        ref = "E999.1" if len(calls) == 1 else p.reference(fact)
        plan = {
            "title": "Research",
            "objective": "Declared evidence",
            "tasks": [
                {
                    "node_id": "one",
                    "title": "Research",
                    "action": {
                        "action_type": "start_research",
                        "arguments": {"instance_id": next(iter(p.handles))},
                    },
                }
            ],
            "evidence_basis": [{"ref": ref, "use": "definition"}],
        }
        return {"content": json.dumps(plan), "finish_reason": "stop"}

    result = RoleModelInvoker(complete).invoke(
        ModelRoleConfig(endpoint=endpoint("m")),
        [{"role": "user", "content": json.dumps(page)}],
        role_name="economy",
        presentation=p,
        final_schema=plan_output_schema(),
        validate_result=lambda x: validated.append(x),
    )
    assert len(calls) == 2 and len(validated) == 1
    assert validated[0] == result
    assert result["tasks"][0]["action"]["arguments"]["instance_id"] == HANDLE
    assert HANDLE not in json.dumps(calls)


def test_production_default_off_and_opt_in_uses_existing_store(tmp_path):
    assert not full_config().compact_semantic_evidence
    config = full_config(compact_semantic_evidence=True)
    store = HarnessStore(tmp_path / "store.db")
    service = HimaPlanningService(config, evidence_store=store)
    session = service._tool_session(observation(), AgentRole.SUPREME)
    assert session.presentation.actions == frozenset()
    assert session.presentation.scope["role"] == "supreme"


def test_default_invoker_is_unchanged():
    complete = Mock(return_value={"content": "{}"})
    RoleModelInvoker(complete).invoke(
        ModelRoleConfig(endpoint=endpoint("m")),
        [{"role": "user", "content": "a" * 64}],
        role_name="economy",
    )
    assert complete.call_args.args[1][0]["content"] == "a" * 64


def test_non_enriched_native_page_still_roundtrips_handles():
    page, _ = fixture()
    del page["candidate_evidence"]
    p = view()
    wire, _ = p.request([{"role": "tool", "content": json.dumps(page)}])
    offer = json.loads(wire[1]["content"])["instances"][0]
    assert p.restore_handles(offer["instance_id"]) == HANDLE
    assert offer["parameters"] == page["instances"][0]["parameters"]


def test_handoff_rebinds_only_same_observation_and_authority(tmp_path):
    store = HarnessStore(tmp_path / "handoff.db")
    source, target = view(store), view(store)
    page, fact = fixture()
    source.request([{"role": "tool", "content": json.dumps(page)}])
    old_ref = source.reference(fact)
    wire, _ = target.request([{"role": "user", "content": "Expert cites " + old_ref}])
    new_ref = target.reference(fact)
    assert new_ref != old_ref
    assert new_ref in wire[1]["content"]
    assert old_ref not in json.dumps(wire)
    assert "Declared potential" in wire[0]["content"]
    assert target.resolve(new_ref, scope=SCOPE) == fact
    foreign = SemanticPresentation(
        scope=dict(SCOPE, role="military"), actions={"move_fleet"}, store=store
    )
    wire, _ = foreign.request([{"role": "user", "content": old_ref}])
    assert "unavailable in this scope" in wire[1]["content"]
    assert "tech_x" not in json.dumps(wire)
    stale = SemanticPresentation(
        scope=dict(SCOPE, snapshot_id="new"), actions={"start_research"}, store=store
    )
    wire, _ = stale.request([{"role": "user", "content": old_ref}])
    assert "tech_x" not in json.dumps(wire)


def test_shared_economic_research_tables_preserve_all_cell_facts():
    from iag.harness.economic_evidence import evidence_projection, expand_facts

    obs = observation(
        country_id="0",
        domains={
            "economy": {
                "planet_count": 1,
                "country": {"stockpile": {"minerals": 123}},
                "planets": [
                    {
                        "planet_id": 5,
                        "owner_id": 0,
                        "metrics": {"stability": 34},
                        "construction": {"queue_depth": 0, "pending_items": []},
                    }
                ],
            },
            "research": {"fields": {"society": {"current": None}}},
        },
    )
    state = evidence_projection(obs.state, observation=obs, baseline={})
    p = SemanticPresentation(
        scope={k: getattr(obs, k) for k in ("session_id", "country_id", "snapshot_id")},
        actions=set(),
    )
    wire, _ = p.request([{"role": "user", "content": json.dumps(state)}])
    rendered = json.loads(wire[1]["content"])
    assert "binding_ref" not in json.dumps(rendered)
    assert rendered["domains"]["research"]["slots"]["observation"].startswith("E")
    tables = [r for r in p.records.values() if r["kind"] == "table"]
    assert len(tables) == 4
    for record in tables:
        raw = record["raw"]
        facts = list(expand_facts(raw["table"], raw["binding"]))
        assert len(facts) == len(raw["table"]["columns"]) * len(raw["table"]["rows"])
        assert (
            record["view"]["rows"][0]["values"] == raw["table"]["rows"][0]["values"]
            if raw["table"]["rows"]
            else True
        )


def test_model_authored_contract_shapes_are_not_registered_as_facts():
    page, fact = fixture()
    for message in (
        {"role": "assistant", "content": json.dumps(page)},
        {
            "role": "user",
            "content": "Expert proposals:\n" + json.dumps({"extra_evidence": page}),
        },
        {"role": "user", "content": json.dumps({"assessment": fact})},
    ):
        p = view()
        p.request([message])
        assert not p.records
        assert not p.handles


def test_historical_candidate_page_hides_cursor_without_destroying_evidence():
    page, _ = fixture()
    cursor = "d" * 32
    page["continuation"] = cursor
    original = deepcopy(page)
    p = view()
    schema = {"type": "object", "properties": {
        "continuation": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
        "instance_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
    }}
    messages, projected_schema = p.request([{"role": "tool", "content": json.dumps(page)}], schema)
    result = json.loads(messages[1]["content"])
    assert 'continuation' not in result and 'next_offset' not in result
    assert result["instances"][0]["instance_id"].startswith("I")
    assert cursor not in json.dumps(messages)
    assert projected_schema["properties"]["continuation"]["pattern"] == r"^P[0-9]+\.[0-9]+$"
    assert projected_schema["properties"]["instance_id"]["pattern"] == r"^I[0-9]+\.[0-9]+$"
    repeated, _ = p.request(messages[1:])
    assert 'continuation' not in json.loads(repeated[1]["content"])
    restored = SemanticPresentation.from_export(p.export(), scope=SCOPE, actions={"start_research"})
    assert not restored.continuations
    assert p.project({'rows': [], 'next_offset': 7}) == {'rows': [], 'next_offset': 7}
    assert page == original


@pytest.mark.parametrize("changed", [{"role": "military"}, {"snapshot_id": "e" * 64}, {"session_id": "other"}])
def test_query_continuation_is_not_restored_outside_presentation_scope(changed):
    p = view()
    # Previously persisted mappings remain scope-bound, not executable cursors.
    p.continuations['P1.1'] = 'd'*32
    alias = next(iter(p.continuations))
    foreign = SemanticPresentation(scope={**SCOPE, **changed}, actions={"start_research"})
    assert foreign.restore_handles(alias) == alias
    with pytest.raises(ValueError, match="scope"):
        SemanticPresentation.from_export(p.export(), scope=foreign.scope, actions={"start_research"})


def test_empty_page_cursor_and_untrusted_cursor_registration():
    page = {"instances": [], "domain_complete": False, "next_offset": 16, "continuation": "d" * 32}
    p = view()
    messages, _ = p.request([{"role": "tool", "content": json.dumps(page)}])
    assert 'continuation' not in json.loads(messages[1]["content"])
    untrusted = view()
    untrusted.request([{"role": "assistant", "content": json.dumps(page)}])
    assert not untrusted.continuations
    old_export = p.export()
    old_export.pop("continuations")
    restored = SemanticPresentation.from_export(old_export, scope=SCOPE, actions={"start_research"})
    assert restored.continuations == {}


def test_action_reference_citation_recovery_explains_reference_kinds():
    page, _ = fixture()
    p = view()
    calls = []
    def complete(endpoint, messages, **kwargs):
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            basis = [{"ref": next(iter(p.handles)), "use": "observation"}]
        else:
            feedback = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "user")
            assert "only E-references" in feedback
            assert "I-references identify action candidates" in feedback
            assert "or []" in feedback
            basis = []
        return {"content": json.dumps({"assessment": "Candidate observed; defer action", "actions": [],
                                       "evidence_basis": basis}), "finish_reason": "stop"}
    result = RoleModelInvoker(complete).invoke(
        ModelRoleConfig(endpoint=endpoint("m")), [{"role": "user", "content": json.dumps(page)}],
        role_name="expert:economy", presentation=p, max_rounds=1,
    )
    assert len(calls) == 2
    assert result == {"assessment": "Candidate observed; defer action", "actions": []}
    assert len(p.bases) == 1
def test_construction_model_projection_keeps_all_exact_offers_and_shared_target_evidence():
    condition = "is_planet_class = pc_continental AND " * 32
    effects = [{"resource": "minerals", "condition": condition, "declared_amount": 4},
               {"resource": "food", "condition": condition, "declared_amount": 2}]
    offers = [{"instance_id": f"{i + 1:032x}", "candidate_ref": f"{i + 1:032x}",
               "action_type": "build_building", "building": "building_mine", "colony": i, "zone": 7,
               "resource": "minerals", "construction_cost": {"minerals": 80}, "effects": effects,
               "declared_channels": {"outputs": ["minerals", "food"]}} for i in range(8)]
    page = {"schema": "construction_search.v2", "status": "observed", "instances": offers}
    payload = json.dumps({"success": True, "result": page})
    original = {"role": "tool", "tool_call_id": "call", "content": payload}
    ctx = SemanticPresentation(scope={"role": "economy"}, actions={"build_building"})
    projected, _ = ctx.request([original])
    wire = json.loads(projected[-1]["content"])["result"]["instances"]
    assert [r["colony"] for r in wire] == list(range(8))
    assert [ctx.restore_handles({"instance_id": r["instance_id"]})["instance_id"] for r in wire] == [
        o["instance_id"] for o in offers]
    definition, = {row["definition"] for row in wire}
    facts = ctx.resolve(definition, scope=ctx.scope)
    assert facts["construction_cost"] == {"minerals": 80}
    assert facts["effects"] == [effects[0]]
    assert facts["declared_channels"] == {"outputs": ["minerals", "food"]}
    assert len(json.dumps(projected)) < len(payload) // 2
    assert page["instances"][0]["effects"] == effects
