"""Synthetic full contracts, with optional separately recorded real-save seeds.

No game process or Native call is made. These tests do not establish 4.6.2
runtime command semantics, free prices, or player-click equivalence.
"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.player_legacy_actions import (
    ACTIONS, COMMANDS, basis, bindings, candidates, measure, read_effect, target_for,
)
from iag.stellaris.state.state_index import WorldStateIndex

DATE = "2260.01.01"
TARGETS = {
    "stop_research": {"area": "physics", "technology_id": "tech_test"},
    "set_system_restriction": {"system_id": 0, "restricted": True},
    "create_fleet_template": {},
    "copy_fleet_template": {"fleet_template_id": 0},
    "destroy_fleet_template": {"fleet_template_id": 0},
}


def section(key, body):
    indented = "\n".join("\t" + line for line in body.splitlines())
    return f"{key}=\n{{\n{indented}\n}}\n"


def state(*, queue=("tech_test",), society=("tech_society",), owned=(0,),
          objects=None, restricted=(), known=(), foreign=(), fleet="", visible=(0, 1),
          tech_status=True, template_table=True, system_table=True):
    def queue_text(area, items):
        return section(area + "_queue", "\n".join(
            section("", "").removeprefix("=\n") if item is None else
            "{\n" + (f"special_project={item[1:]}" if item.startswith("#") else f'technology="{item}"')
            + '\nprogress=2\ndate="2259.01.01"\n}' for item in items))
    research = section("tech_status", "\n".join(f'technology="{tech}"\nlevel={level}' for tech, level in known) + "\n"
                       + queue_text("physics", queue) + queue_text("society", society)
                       + queue_text("engineering", ())) if tech_status else ""
    manager = section("fleet_template_manager", section("fleet_template", " ".join(map(str, owned))))
    c0 = research + manager + section("restricted_systems", " ".join(map(str, restricted)))
    c0 += section("terra_incognita", section("systems", " ".join(map(str, visible))))
    c1 = section("fleet_template_manager", section("fleet_template", " ".join(map(str, foreign))))
    countries = section("country", section("0", c0) + section("1", c1))
    systems = section("galactic_object", section("0", section("discovery", "0")) + section("1", "")) if system_table else ""
    if objects is None:
        objects = {0: 'name={ key="EMPTY" }\nis_edited_by_human=yes'}
    templates = section("fleet_template", "".join(
        f"{reference}=none\n" if text is None else section(str(reference), text)
        for reference, text in objects.items())) if template_table else ""
    return '\ndate="' + DATE + '"\n' + countries + systems + templates + section("fleet", fleet)


def saved(text=None):
    return SimpleNamespace(actor=0, same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text or state())),
                           visible={"country_id": 0, "snapshot_id": "a" * 64, "game_date": DATE})


def receipt(action, before, after, *, target=None, date=DATE, mutate=None):
    target = TARGETS[action] if target is None else target
    proof = basis(action, target, 0, saved(before))
    if mutate:
        mutate(proof)
    return read_effect(action, target, 0, {"gamestate": after, "date": date,
                       "name": "synthetic.sav", "sha256": "b" * 64},
                       {"department_effect_basis": proof, "game_date": DATE})


@pytest.mark.parametrize("action", ACTIONS)
def test_exact_contract_candidate_binding_and_basis(action):
    snap = saved()
    rows = candidates(action, snap, target=TARGETS[action])
    assert rows["candidates"][0]["parameters"] == target_for(action, TARGETS[action])
    assert rows["candidates"][0]["evidence"]["one_time_cost_status"] == "unknown"
    built = bindings(action, TARGETS[action], 0, snap.snapshot.index)
    assert built[0].field == "country" and built[0].value == 0
    baseline = basis(action, TARGETS[action], 0, snap, request_id="request-test")
    assert baseline["owner"] == 0 and baseline["snapshot_id"] == "a" * 64
    assert baseline["request_id"] == "request-test" and baseline["target"] == rows["candidates"][0]["parameters"]
    assert builtin_action_registry().get(action).validate_target(TARGETS[action])


@pytest.mark.parametrize("action", ACTIONS)
def test_no_change_is_unknown_on_same_day_and_later(action):
    for date in (DATE, "2260.02.01"):
        assert receipt(action, state(), state(), date=date)["verified"] is None


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("defect", ("missing", "actor", "target", "date", "schema", "snapshot", "action"))
def test_basis_cannot_be_reused_for_another_contract(action, defect):
    def change(proof):
        if defect == "missing":
            proof.clear()
        else:
            key, value = {"actor": ("owner", 1), "target": ("target", {"wrong": 1}),
                          "date": ("game_date", "2259.12.30"), "schema": ("schema", "wrong"),
                          "snapshot": ("snapshot_id", ""), "action": ("action_type", "other")}[defect]
            proof[key] = value
    assert receipt(action, state(), state(), mutate=change)["verified"] is None


@pytest.mark.parametrize("action", ACTIONS)
def test_rollback_unknown_and_version_or_actor_mismatch_has_no_candidates(action):
    assert receipt(action, state(), state(), date="2259.12.30")["verified"] is None
    snap = saved()
    snap.same_version = False
    assert candidates(action, snap)["candidates"] == []
    snap.same_version = True
    snap.visible["country_id"] = 1
    with pytest.raises(ValueError, match="actor"):
        candidates(action, snap)


def test_research_exact_head_binding_and_success_with_tail_promoted():
    before = state(queue=("tech_test", "tech_next"))
    built = bindings("stop_research", TARGETS["stop_research"], 0, saved(before).snapshot.index)
    assert built[1].field == "technology" and built[1].text_value == "tech_test"
    assert built[1].storage_kind == "definition_pointer"
    for date in (DATE, "2260.02.01"):
        assert receipt("stop_research", before, state(queue=("tech_next",)), date=date)["verified"] is True


@pytest.mark.parametrize("queue", (("tech_other", "tech_test"), ("#3", "tech_test"), ()))
def test_research_never_cancels_another_queue_or_project(queue):
    snap = saved(state(queue=queue))
    assert candidates("stop_research", snap, target=TARGETS["stop_research"])["candidates"] == []
    with pytest.raises(ValueError, match="eligible"):
        bindings("stop_research", TARGETS["stop_research"], 0, snap.snapshot.index)


@pytest.mark.parametrize("after", (state(queue=(), known=(("tech_test", 1),)),
                                 state(queue=(), society=()), state(queue=("tech_other",)),
                                 state(queue=("tech_next", "tech_test")), state(tech_status=False)))
def test_research_completed_unrelated_changed_still_queued_and_missing_are_unknown(after):
    assert receipt("stop_research", state(), after)["verified"] is None


def test_repeatable_research_level_increase_is_not_cancellation():
    before = state(known=(("tech_test", 2),))
    assert receipt("stop_research", before, state(queue=(), known=(("tech_test", 3),)))["verified"] is None
    assert receipt("stop_research", before, state(queue=(), known=(("tech_test", 2),)))["verified"] is True


def test_research_guard_and_catalog_must_express_the_requested_technology():
    target = {**TARGETS["stop_research"], "expected_current_technology_id": "tech_other"}
    assert candidates("stop_research", saved(), target=target)["candidates"] == []
    with pytest.raises(ValueError, match="unexpressible"):
        bindings("stop_research", TARGETS["stop_research"], 0, saved().snapshot.index,
                 SimpleNamespace(commands=("other",)))
    assert bindings("stop_research", TARGETS["stop_research"], 0, saved().snapshot.index,
                    SimpleNamespace(commands=(COMMANDS["stop_research"],)))[1].text_value == "tech_test"


@pytest.mark.parametrize("desired", (False, True))
def test_restriction_is_explicit_membership_including_system_zero(desired):
    target = {"system_id": 0, "restricted": desired}
    before = state(restricted=() if desired else (0,))
    after = state(restricted=(0,) if desired else ())
    assert receipt("set_system_restriction", before, after, target=target)["verified"] is True
    built = bindings("set_system_restriction", target, 0, saved(before).snapshot.index)
    assert built[1].value == 0 and built[2].value == int(desired)
    rows = candidates("set_system_restriction", saved(after), target=target)
    assert rows["candidates"] == [] and rows["already_in_effect"][0]["write_offer"] is False
    with pytest.raises(ValueError, match="eligible"):
        bindings("set_system_restriction", target, 0, saved(after).snapshot.index)


def test_restriction_unrelated_system_and_visibility_negative_controls():
    assert receipt("set_system_restriction", state(), state(restricted=(1,)))["verified"] is None
    assert receipt("set_system_restriction", state(), state(restricted=(0, 1)))["verified"] is None
    assert candidates("set_system_restriction", saved(state(visible=())),
                      target={"system_id": 1, "restricted": True})["candidates"] == []
    assert receipt("set_system_restriction", state(), state(system_table=False))["verified"] is None


@pytest.mark.parametrize("action", ("copy_fleet_template", "destroy_fleet_template"))
@pytest.mark.parametrize("text", ('fleet_template_design={ { malformed=yes } }', 'all_queued={ 9 }',
                                'fleet_size=1', 'fleet=0', 'killed=yes', 'properties={ killed=yes }'))
def test_populated_retired_or_attached_template_is_never_offered(action, text):
    snap = saved(state(objects={0: text}))
    assert candidates(action, snap, target=TARGETS[action])["candidates"] == []
    with pytest.raises(ValueError, match="eligible"):
        bindings(action, TARGETS[action], 0, snap.snapshot.index)


def test_foreign_and_live_fleet_link_are_not_empty_owned_templates():
    snap = saved(state(foreign=(0,)))
    assert candidates("copy_fleet_template", snap)["candidates"] == []


def test_empty_associated_fleet_does_not_make_an_empty_template_populated():
    snap = saved(state(objects={0: 'fleet=0'}, fleet=section("0", "fleet_template=0\n" + section("ships", ""))))
    assert len(candidates("copy_fleet_template", snap)["candidates"]) == 1
    snap = saved(state(fleet=section("0", "fleet_template=0\n" + section("ships", "0"))))
    assert candidates("copy_fleet_template", snap)["candidates"] == []


@pytest.mark.parametrize("action", ("create_fleet_template", "copy_fleet_template"))
def test_one_new_template_is_uniquely_attributed(action):
    objects = {0: 'name={ key="EMPTY" }\nis_edited_by_human=yes',
               1: 'name={ key="NEW" }\nis_edited_by_human=yes'}
    effect = receipt(action, state(), state(owned=(0, 1), objects=objects))
    assert effect["verified"] is True
    assert effect["observed"]["after"]["owned"] == [0, 1]


@pytest.mark.parametrize("action", ("create_fleet_template", "copy_fleet_template"))
@pytest.mark.parametrize("defect", ("two_new", "reused", "foreign_before", "populated", "source_changed", "not_human", "lost_source", "foreign_after"))
def test_creation_ambiguity_reuse_populated_and_ownership_negative_controls(action, defect):
    base = {0: 'name={ key="EMPTY" }\nis_edited_by_human=yes'}
    before_objects = deepcopy(base)
    after_objects = {**base, 1: 'name={ key="NEW" }\nis_edited_by_human=yes'}
    before_foreign, after_foreign, owned = (), (), (0, 1)
    if defect == "two_new":
        after_objects[2] = after_objects[1]
        owned = (0, 1, 2)
    elif defect == "reused":
        before_objects[1] = None
    elif defect == "foreign_before":
        before_objects[1] = after_objects[1]
        before_foreign = (1,)
    elif defect == "foreign_after":
        after_foreign = (1,)
    elif defect == "populated":
        after_objects[1] += '\nfleet_template_design={ { ship_design_implementation={ design=2 } } }'
    elif defect == "source_changed":
        after_objects[0] += '\nname_override="different"'
    elif defect == "not_human":
        after_objects[1] = 'name={ key="NEW" }'
    elif defect == "lost_source":
        owned = (1,)
    assert receipt(action, state(objects=before_objects, foreign=before_foreign),
                   state(owned=owned, objects=after_objects, foreign=after_foreign))["verified"] is None


@pytest.mark.parametrize("retired", ('name={ key="EMPTY" }\nis_edited_by_human=yes\nkilled=yes',
                                  'name={ key="EMPTY" }\nis_edited_by_human=yes\nproperties={ killed=yes }', None))
def test_destroy_requires_logical_retirement_or_explicit_tombstone(retired):
    effect = receipt("destroy_fleet_template", state(), state(owned=(), objects={0: retired}))
    assert effect["verified"] is True
    assert effect["reason"] == "owned_empty_template_logically_retired"


@pytest.mark.parametrize("after", (state(owned=(), objects={}), state(owned=(), foreign=(0,)),
                                 state(owned=(), objects={0: 'name={ key="OTHER" }\nkilled=yes'}),
                                 state(owned=(), template_table=False)))
def test_destroy_absence_transfer_reused_id_and_missing_table_remain_unknown(after):
    assert receipt("destroy_fleet_template", state(), after)["verified"] is None


def test_create_empty_target_empty_inventory_and_unknown_cost():
    snap = saved(state(owned=(), objects={}))
    assert candidates("create_fleet_template", snap)["candidates"][0]["parameters"] == {}
    assert bindings("create_fleet_template", {}, 0, snap.snapshot.index)[1].value == 1
    for target in ({"fleet_template_id": 0}, {"is_human_request": False}):
        with pytest.raises(ValueError):
            target_for("create_fleet_template", target)


def test_filters_limits_and_snapshot_isolation():
    rows = candidates("stop_research", saved(), where={"area": "society"})
    assert len(rows["candidates"]) == 1 and rows["candidates"][0]["parameters"]["area"] == "society"
    rows = candidates("set_system_restriction", saved(), limit=1)
    assert len(rows["candidates"]) == 1 and rows["truncated"] is True
    for kwargs in ({"limit": 0}, {"lots": 2}, {"where": {"secret": 1}}, {"resource_key": "alloys"}):
        with pytest.raises(ValueError):
            candidates("create_fleet_template", saved(), **kwargs)


def test_quoted_braces_do_not_make_a_populated_template_empty():
    snap = saved(state(objects={0: 'name={ key="brace } \\" quote" }\nfleet_template_design={ { unknown=yes } }'}))
    assert measure("copy_fleet_template", 0, snap.snapshot.index)["objects"]["0"]["design_entries"] == 1
    assert candidates("copy_fleet_template", snap)["candidates"] == []


def test_hidden_template_content_and_global_identity_inventory_are_not_in_receipts():
    before = state(objects={0: 'name={ key="EMPTY" }\nis_edited_by_human=yes',
                            99: 'name={ key="HIDDEN" }\nis_edited_by_human=yes'}, foreign=(99,))
    snap = saved(before)
    baseline = basis("create_fleet_template", {}, 0, snap)
    assert "99" not in baseline["before"]["objects"]
    assert "99" not in baseline["before"]["owners"]
    effect = receipt("create_fleet_template", before, before)
    assert "seen_reference_hashes" not in effect["observed"]["before"]
    assert "owners" not in effect["observed"]["before"]
    restricted = measure("set_system_restriction", 0, saved(state(visible=())).snapshot.index)
    assert restricted["known_systems"] == restricted["live_systems"] == [0]
