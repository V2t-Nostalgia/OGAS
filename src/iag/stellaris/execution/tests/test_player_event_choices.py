import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.stellaris.execution.department_actions import WINDOWS_EVENT_ACTIONS
from iag.stellaris.execution.department_save_effects import capture_department_effect_basis
from iag.stellaris.execution.player_event_choices import (
    ACTION, department_event_evidence, match_runtime_choices, quote_effect_disclosure,
    runtime_choice_payload, saved_event_candidates,
)
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS, read_save
from iag.stellaris.state.player_events import project_player_events
from iag.stellaris.state.state_index import WorldStateIndex


BEFORE = """
player=
{
    {
        name="human"
        country=0
    }
}
player_event={ id=41 event=first_contact.5 date="2202.01.01" scope={ type=first_contact id=2 } country=0 }
player_event={ id=42 event=first_contact.10 scope={ type=country id=1 } country=1 }
player_event={ id=43 event=narrative.1 scope={ type=country id=0 } country=0 }
country=
{
0=
{
government={ council_agenda=agenda_open_arms council_agenda_progress=37.0 }
events={ special_project={ id=8 special_project=PROJECT_A scope={type=planet id=2} } }
modules={standard_event_module={delayed_event={event=first_contact.51 scope={type=country id=0}}}}
}
1={ }
}
first_contacts=
{
 contacts={
  2={ owner=0 status=in_progress stage=stage_one event={event_id=first_contact.5 player_event=41} }
  3={ owner=1 status=finished stage=stage_two }
 }
}
situations=
{
 situations={
  0={ country=0 type=situation_a approach=peace progress=40 target={type=country id=0} }
  1={ country=1 type=situation_b approach=war progress=60 }
 }
}
archaeological_sites=
{
 sites={
  0={ last_excavator_country=0 type=site_a index=2 excavator_fleet=5 }
  1={ last_excavator_country=1 type=site_b index=1 }
 }
}
"""


class Choices:
    def event(self, key, locale):
        return {"event_type": "first_contact_event", "effective_ast_sha256": "definition",
                "rule_load_fingerprint": "playset", "title": key, "options": [
                    {"definition_ordinal": 0, "text_keys": ["hostile"], "conditions": ["policy = yes"],
                     "effects": [{"kind": "resources", "script": "add_resource = { minerals = 50 }",
                                  "context_path": [], "declared_limits": []}]},
                    {"definition_ordinal": 1, "text_keys": ["peace"], "conditions": [], "effects": []},
                ]}

    def event_presentation(self, key, locale):
        return {"title": "Contact", "body": "A signal.", "body_status": "localized",
                "options": {0: {"hold_reasons": ["major_irreversible_effect"], "effect_lines": [], "effect_audit": []},
                            1: {"hold_reasons": [], "effect_lines": ["Gain 100 energy."], "effect_audit": []}}}

    def event_text(self, key, locale):
        return "Accept" if key == "peace" else None



def test_saved_candidates_expose_scope_without_offer():
    index = WorldStateIndex(BEFORE)
    evidence = project_player_events(index, 0, "2200.01.01")
    assert evidence["scheduled"]["rows"] == []
    assert [(row["saved_event_id"], row["event_key"])
            for row in evidence["other_player_event_records"]["rows"]] == [(41, "first_contact.5"), (43, "narrative.1")]
    assert evidence["awaiting_player"] is None
    assert evidence["first_contacts"]["rows"][0]["saved_event_id"] == 41
    assert evidence["situations"]["rows"][0]["approach"] == "peace"
    assert evidence["archaeology"]["rows"][0]["excavator_fleet_id"] == 5
    assert evidence["agenda"]["key"] == "agenda_open_arms"
    assert evidence["event_log"]["rows"][0]["key"] == "PROJECT_A"
    assert evidence["anomalies"] is None

    evidence["definitions"] = saved_event_candidates(evidence)
    diplom = department_event_evidence(evidence, "diplomacy")
    assert set(diplom["definitions"]) == {"first_contact.5", "first_contact.51", "narrative.1"}
    assert "archaeology" not in diplom
    assert not department_event_evidence(evidence, "economy")["definitions"]
    visible = {"game_version": "4.6.0", "country_id": 0, "domains": {}, "snapshot_id": "test",
               "game_date": "2200.01.01", "player_events": evidence}
    offers = SavedDepartmentRules(None).bind(None, visible, None, "4.6.0").query(ACTION)
    assert offers["candidates"] == []
    assert offers["saved_event_evidence"]["other_player_event_records"]["observed_count"] == 2


def live(id_, event, *options, actor=0):
    return {"open_event_id": id_, "event_key": event, "country_id": actor, "options": options}


def opt(ordinal, key, available=True):
    return {"option_index": ordinal, "option_key": key, "available": available}


def test_advisor_hidden_duplicate_keeps_the_visible_native_ordinal():
    row = live(1, "advisor.1", opt(0, "advisor.1.option.advisor.1.a"), opt(1, "advisor.1.option.advisor.1.b"),
               opt(2, "advisor.1.option.advisor.1.c", False), opt(3, "advisor.1.option.advisor.1.c"))
    inbox, offers = match_runtime_choices([row], country_id=0, rules=None, paused=True)
    assert [item["option_index"] for item in inbox["events"][0]["options"]] == [0, 1, 3]
    assert offers == []


def test_quotes_require_current_available_exact_option_and_category_grant():
    rows = [live(41, "first_contact.5", opt(0, "hostile", False), opt(1, "first_contact.5.option.peace")),
            live(42, "first_contact.10", opt(1, "unknown"))]
    args = {"country_id": 0, "role": "diplomacy", "rules": Choices(), "paused": True}
    data, offers = match_runtime_choices(rows, **args, categories=("first_contact",))
    assert data["events"][0]["options"][0]["label"] == "Accept"
    assert data["events"][0]["options"][0]["option_index"] == 1
    assert data["events"][1]["disposition"] == "blocked"
    assert [runtime_choice_payload(target) for target, _ in offers] == [(41, 1)]
    assert offers[0][1]["option_key"] == "first_contact.5.option.peace"
    assert match_runtime_choices(rows, **args)[1] == []
    moving = match_runtime_choices(rows, **{**args, "paused": False}, categories=("first_contact",))[1]
    assert moving == offers
    for override in ({"role": "supreme_leader"}, {"role": "economy"}, {"truncated": True}):
        assert match_runtime_choices(rows, **{**args, **override}, categories=("first_contact",))[1] == []
    assert match_runtime_choices([live(41, "first_contact.5", opt(0, "peace"))], **args,
                                 categories=("first_contact",))[1] == []
    incomplete, offers = match_runtime_choices([{**rows[0], "options_truncated": True}], **args,
                                               categories=("first_contact",))
    assert not offers
    assert incomplete["events"][0]["hold_reasons"] == ["options_incomplete"]
    mixed = [live(41, "first_contact.5", opt(0, "hostile"), opt(1, "peace"))]
    cards, offers = match_runtime_choices(mixed, **args, categories=("first_contact",))
    assert len(offers) == 1
    assert cards["events"][0]["options"][0]["hold_reasons"] == ["major_irreversible_effect"]
    with pytest.raises(ValueError, match="scoped actor"):
        match_runtime_choices([live(41, "first_contact.5", opt(1, "peace"), actor=1)], **args)
    with pytest.raises(ValidationError):
        runtime_choice_payload({"open_event_id": True, "option_index": 0})
    assert WINDOWS_EVENT_ACTIONS[ACTION].value == "build_validation_pending"



def effect(before, after, *, option=1, after_date="2200.01.02", **proof):
    target = {"open_event_id": 41, "option_index": option}
    basis = capture_department_effect_basis(ACTION, target, 0, WorldStateIndex(before), **proof)
    final = {"gamestate": after, "date": after_date, "name": "after.sav", "sha256": "a" * 64}
    return EFFECT_READERS[ACTION](target, 0, final, {"game_date": "2200.01.01", "department_effect_basis": basis})


def test_no_effect_inferred_from_removed_instance_and_conflicts_wait_until_later_day():
    after = "\n".join(line for line in BEFORE.splitlines() if not line.startswith("player_event={ id=41 "))
    assert effect(BEFORE, after)["verified"] is None
    after += "\nopen_player_event_selection_history={ selected={ { player_event=41 human=1 option=1 } } }\n"
    assert effect(BEFORE, after)["verified"] is None  # R-43: selection alone is not an observed effect.
    assert effect(BEFORE, after, option=0)["verified"] is False
    assert effect(BEFORE, after, option=0, after_date="2200.01.01")["verified"] is None
    assert effect(BEFORE, after.replace('country=0\n    }', 'country=0\n    }\n{ country=1 }'))["verified"] is None
    assert effect(BEFORE, after, event_key="another_event.1")["verified"] is None
    assert effect(BEFORE, after, human_id=1)["verified"] is None
    assert effect(BEFORE, after, human_id=2)["verified"] is None


def test_natural_advisor_selection():
    root = os.environ.get("OGAS_NATURAL_CHECKPOINTS")
    if not root:
        pytest.skip("Private checkpoint corpus unavailable")
    before, after = (read_save(Path(root) / f"{year}.01.01.sav") for year in (2200, 2205))
    target = {"open_event_id": 1, "option_index": 3}
    basis = capture_department_effect_basis(ACTION, target, 0, WorldStateIndex(before["gamestate"]))
    posted = {"game_date": before["date"], "department_effect_basis": basis}
    expected, = basis["before"]["saved_instances"]
    assert expected == {"country_id": 0, "event_key": "advisor.1", "date": "2202.04.01"}
    assert EFFECT_READERS[ACTION](target, 0, before, posted)["verified"] is None
    # The original checkpoint contains the selection, but no quote. A legacy
    # receipt without a disclosure retains its unconfirmed grade.
    assert EFFECT_READERS[ACTION](target, 0, after, posted)["verified"] is None
    # All effects of advisor.1 slot 3 are hidden. Exercise the current quote
    # path with a representative hidden resource and the same save pair.
    disclosure = quote_effect_disclosure({"effect_audit": []}, {"effects": [{
        "kind": "resources", "script": "add_resource = { minerals = 2 }",
        "context_path": ["hidden_effect"],
    }]}, "en")
    assert not disclosure["known_effects"] and disclosure["hidden_or_unparsed"]
    current = {**posted, "department_effect_basis": {**basis, "effect_disclosure": disclosure}}
    final = EFFECT_READERS[ACTION](target, 0, after, current)
    assert final["verified"] is True
    assert final["observed"]["after"]["selection_counts"] == [{"human": 1, "option_index": 3, "count": 1}]


class R36Rules(Choices):
    """Option 0: known + conditional + hidden/unparsed content, still quotable."""

    def event(self, key, locale):
        return {"event_type": "first_contact_event", "effective_ast_sha256": "definition",
                "rule_load_fingerprint": "playset", "title": key, "options": [
                    {"definition_ordinal": 0, "text_keys": ["peace"], "conditions": [], "effects": [
                        {"kind": "resources", "script": "add_resource = { energy = 100 }",
                         "context_path": [], "declared_limits": []},
                        {"kind": "resources", "script": "add_resource = { minerals = 50 }",
                         "context_path": ["if"], "declared_limits": ["has_policy = yes"]},
                        {"kind": "resources", "script": "add_resource = { alloys = 25 }",
                         "context_path": ["hidden_effect"], "declared_limits": []},
                        {"kind": "flag", "script": "set_country_flag = contacted",
                         "context_path": [], "declared_limits": []},
                    ]},
                ]}

    def event_presentation(self, key, locale):
        return {"title": "Contact", "body": "A signal.", "body_status": "localized",
                "options": {0: {"hold_reasons": ["unknown_effect", "followup_effect_unverified"],
                                "effect_lines": ["Gain 100 energy."], "effect_audit": [
                                    {"reason": "unknown_effect", "script": "set_country_flag = contacted",
                                     "path": []},
                                    {"reason": "followup_effect_unverified", "script": "country_event = { id = x }",
                                     "path": ["if"]},
                                ]}}}

    def event_text(self, key, locale):
        return "Accept" if key == "peace" else None


def test_r36_conditional_hidden_and_unparsed_effects_are_disclosed_not_blocking():
    rows = [live(41, "first_contact.5", opt(0, "first_contact.5.option.peace"))]
    args = {"country_id": 0, "role": "diplomacy", "rules": R36Rules(), "paused": True}
    data, offers = match_runtime_choices(rows, **args, categories=("first_contact",))
    option = data["events"][0]["options"][0]
    assert data["events"][0]["disposition"] == "department_review"
    assert option["eligible_for_quote"] is True
    assert option["blocking_hold_reasons"] == []
    assert sorted(option["hold_reasons"]) == ["followup_effect_unverified", "unknown_effect"]
    assert [runtime_choice_payload(target) for target, _ in offers] == [(41, 0)]
    assert offers[0][1]["effect_disclosure"] == option["effect_disclosure"]
    disclosure = option["effect_disclosure"]
    assert disclosure["schema"] == "ogas.event_effect_disclosure.v1"
    assert disclosure["conditions_evaluated"] is False
    assert disclosure["source"] == "rule_matched_facts"
    assert [entry["script"] for entry in disclosure["known_effects"]] == ["add_resource = { energy = 100 }"]
    conditional, unknown_conditional = disclosure["conditional_effects"]
    assert unknown_conditional["conditions_text_unparsed"] is True
    assert conditional["script"] == "add_resource = { minerals = 50 }"
    assert conditional["context_path"] == ["if"]
    assert conditional["unevaluated_conditions"] == ["has_policy = yes"]
    hidden_scripts = [entry["script"] for entry in disclosure["hidden_or_unparsed"]]
    assert hidden_scripts == ["add_resource = { alloys = 25 }", "set_country_flag = contacted",
                              "country_event = { id = x }"]
    wrapper = disclosure["hidden_or_unparsed"][0]
    assert wrapper["hidden_or_unparsed"] is True
    assert [entry["audit_reasons"] for entry in disclosure["hidden_or_unparsed"][1:]] == [
        ["unknown_effect"], ["followup_effect_unverified"]]
    # The audit entry correlates to the declared flag effect; neither is double-listed as known.
    assert not any("set_country_flag" in (entry["script"] or "") for entry in disclosure["known_effects"])


def test_r36_major_category_identity_and_completeness_still_refuse():
    rows = [live(41, "first_contact.5", opt(0, "first_contact.5.option.peace"))]
    args = {"country_id": 0, "role": "diplomacy", "rules": R36Rules(), "paused": True}
    assert match_runtime_choices(rows, **args)[1] == []  # category not granted
    assert match_runtime_choices(rows, **{**args, "truncated": True}, categories=("first_contact",))[1] == []
    assert match_runtime_choices([{**rows[0], "options_truncated": True}], **args,
                                 categories=("first_contact",))[1] == []
    moving = match_runtime_choices(rows, **{**args, "paused": False}, categories=("first_contact",))[1]
    assert [runtime_choice_payload(target) for target, _ in moving] == [(41, 0)]
    assert not match_runtime_choices(rows, **{**args, "paused": False})[1]
    assert match_runtime_choices(rows, **{**args, "role": "economy"}, categories=("first_contact",))[1] == []
    mismatched = [live(41, "first_contact.5", opt(0, "foreign_key"))]
    data, offers = match_runtime_choices(mismatched, **args, categories=("first_contact",))
    assert offers == []
    assert sorted(data["events"][0]["options"][0]["blocking_hold_reasons"]) == ["rule_option_mismatch"]
    assert data["events"][0]["options"][0]["effect_disclosure"]["source"] == "unmatched_option"
    major = SimpleNamespace(**{name: getattr(R36Rules(), name) for name in ("event", "event_text")})
    def major_presentation(key, locale):
        base = R36Rules().event_presentation(key, locale)
        base["options"][0]["hold_reasons"] = ["major_irreversible_effect"]
        base["options"][0]["effect_audit"] = [
            {"reason": "major_irreversible_effect", "script": "destroy_country = yes", "path": []}]
        return base
    major.event_presentation = major_presentation
    data, offers = match_runtime_choices(rows, **{**args, "rules": major}, categories=("first_contact",))
    assert offers == []
    assert data["events"][0]["options"][0]["blocking_hold_reasons"] == ["major_irreversible_effect"]
    known = data["events"][0]["options"][0]["effect_disclosure"]["known_effects"]
    assert any(entry.get("blocking") and entry["script"] == "destroy_country = yes" for entry in known)


@pytest.mark.parametrize(("path", "conditional", "hidden"), [
    ((), False, False),
    (("if",), True, False),
    (("hidden_effect",), False, True),
    (("if", "hidden_effect"), True, True),
])
def test_major_effect_disclosure_preserves_script_context(path, conditional, hidden):
    from iag.rules.event_choices import summarize_effects
    from iag.rules.event_effects import option_facts
    from iag.rules.parser import Node
    from iag.stellaris.execution.player_event_choices import quote_effect_disclosure

    effect = Node("destroy_country", value="yes")
    for wrapper in reversed(path):
        children = (effect,)
        if wrapper == "if":
            children = (Node("limit", children=(Node("has_owner", value="yes"),)), effect)
        effect = Node(wrapper, children=children)
    facts = option_facts((effect,), R36Rules(), "en")
    indexed = {"effects": list(summarize_effects((effect,)))}
    assert "major_irreversible_effect" in facts["hold_reasons"]
    disclosure = quote_effect_disclosure(facts, indexed, "en")
    for group, expected in (("known_effects", not (conditional or hidden)),
                            ("conditional_effects", conditional), ("hidden_or_unparsed", hidden)):
        matching = [row for row in disclosure[group] if row.get("script") == "destroy_country = yes"]
        assert len(matching) == int(expected)
        if matching:
            assert matching[0]["blocking"] and matching[0]["context_path"] == list(path)
            if group == "conditional_effects":
                assert matching[0]["conditions_evaluated"] is False


def test_local_permanent_effects_keep_branch_guards_and_scope():
    from iag.rules.event_effects import permanent_effects
    from iag.rules.parser import Node

    nodes = (
        Node("if", children=(Node("limit", children=(Node("has_owner", value="yes"),)),
                             Node("kill_leader", value="yes"))),
        Node("else", children=(Node("kill_pop_group", children=(Node("amount", value="1"),)),)),
        Node("set_owner", value="root"),
        Node("fleet", children=(Node("set_owner", value="root"),)),
        Node("destroy_country", value="yes"),
        Node("destroy_colony", value="no"),
    )
    actions = permanent_effects(nodes, "planet_event")
    assert [item["kind"] for item in actions] == ["kill_leader", "kill_pop_group", "set_owner"]
    assert [item["declared_limits"] for item in actions] == [
        ["limit = { has_owner = yes }"], ["NOT = { has_owner = yes }"], []]
