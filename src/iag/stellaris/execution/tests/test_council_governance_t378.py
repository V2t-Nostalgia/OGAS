"""Prepared T-378.22 author tests. Parent runs serially; not gameplay acceptance."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from pydantic import ValidationError

from iag.stellaris.execution import council_governance_t378 as a
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.state_index import WorldStateIndex

DATE = "2215.01.01"


def fixture(*, seat_leader=51, leader_country=0, seat_country=0, add_seat=False,
            new_country=0, traits=("leader_trait_old",), extra="", membership=True):
    extra_seat = '35={country=%d type="councilor_beacon_of_liberty"}' % new_country if add_seat else ""
    refs = "21"+(" 35" if add_seat else "") if membership else ""
    raw = f'''date="{DATE}"
country={{
 0={{government={{council_positions={{{refs}}} picked_council_types={{"councilor_research"}}}} {extra}}}
 7={{government={{council_positions={{41}}}}}}
}}
council_positions={{council_positions={{
 21={{country={seat_country} type="councilor_research" leader={seat_leader}}}
 41={{country=7 type="councilor_defense" leader=61}}
 {extra_seat}
}}}}
leaders={{
 51={{country=0 class="scientist" available_trait="leader_trait_new" traits="leader_trait_old"}}
 52={{country={leader_country} class="scientist" available_trait="leader_trait_new" {" ".join('traits="'+t+'"' for t in traits)}}}
 61={{country=7 class="scientist" traits="leader_trait_foreign"}}
}}
'''.replace("{", "\n{\n").replace("}", "\n}\n")
    # Match real save indentation: nested government membership is not a root
    # council_positions database. WorldStateIndex indexes actual root sections.
    lines, depth = [], 0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line == "}":
            depth -= 1
        lines.append("\t" * depth + line)
        if line == "{":
            depth += 1
    return "\n".join(lines) + "\n"



def saved(text):
    return SimpleNamespace(same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id": 0, "snapshot_id": "s1", "game_date": DATE})


def test_add_fallback_actor_where_and_exact_target():
    state = saved(fixture())
    target = {"council_position_id": 21, "leader_id": 52}
    page = a.candidates(a.ADD, state, where={"leader_id": 52})
    assert [r["parameters"] for r in page["candidates"]] == [target]
    assert not page["truncated"] and not page["scan_truncated"]
    assert page["authority"] == "saved_candidate_requires_current_native_validation"
    assert a.candidates(a.ADD, state, target=target)["candidates"][0]["parameters"] == target
    for foreign in ({"leader_id": 61}, {"council_position_id": 41}):
        assert a.candidates(a.ADD, state, where=foreign)["candidates"] == []
    assert a.candidates(a.ADD, state, target={"council_position_id": 41, "leader_id": 52})["candidates"] == []


@pytest.mark.parametrize("count,truncated", [(64, False), (65, True)])
def test_add_fallback_retains_search_frontier(count, truncated):
    leaders = "\n".join(f'\t{ref}={{country=0 class="scientist"}}' for ref in range(100, 100+count))
    text = ('country={\n\t0={government={council_positions={21}}}\n}\n'
            'council_positions={\n\tcouncil_positions={21={country=0 type="councilor_research"}}\n}\n'
            'leaders={\n' + leaders + '\n}\n')
    page = a.candidates(a.ADD, saved(text), limit=64)
    assert len(page["candidates"]) == page["scan_rows"] == 64
    assert page["truncated"] is truncated
    assert page["scan_truncated"] is truncated
    # A filtered-out page still reports the unsearched frontier.
    empty = a.candidates(a.ADD, saved(text), where={"council_position_id": 999}, limit=64)
    assert empty["candidates"] == [] and empty["scan_rows"] == 0


def receipt(action, target, before, after, *, changes=None, date=DATE):
    proof = a.basis(action, target, 0, saved(before))
    proof.update(changes or {})
    return a.read_effect(action, target, 0,
        {"name": "after.sav", "sha256": "fixture", "date": date, "gamestate": after},
        {"game_date": DATE, "department_effect_basis": proof})


def test_unlock_uses_current_definition_pointer_and_actual_new_owned_seat():
    target = {"council_position_type": "councilor_beacon_of_liberty"}
    rows = a.bindings(a.UNLOCK, target, 0, WorldStateIndex(fixture()))
    assert [(r.field, r.storage_kind, r.reference_type) for r in rows] == [
        ("country", "ref", "CCountry"),
        ("council_position", "definition_pointer", "CGovernmentCouncilorType")]
    assert rows[1].text_value == target["council_position_type"]
    assert receipt(a.UNLOCK, target, fixture(), fixture(add_seat=True))["verified"] is True
    assert receipt(a.UNLOCK, target, fixture(), fixture())["verified"] is None
    assert receipt(a.UNLOCK, target, fixture(), fixture(add_seat=True, new_country=7))["verified"] is None
    # A name in a history/picked list or a command record is not a new seat.
    assert receipt(a.UNLOCK, target, fixture(), fixture(extra='last_command="unlock_council_position"'))["verified"] is None


def test_unlock_existing_type_and_old_identity_do_not_reconfirm():
    target = {"council_position_type": "councilor_beacon_of_liberty"}
    assert not a.candidates(a.UNLOCK, saved(fixture(add_seat=True)), target=target)["candidates"]
    with pytest.raises(ValueError):
        a.bindings(a.UNLOCK, target, 0, WorldStateIndex(fixture(add_seat=True)))


def test_add_is_flat_seat_and_leader_command_with_direct_effect():
    target = {"council_position_id": 21, "leader_id": 52}
    assert a.COMMANDS[a.ADD] == "add_to_council_command"
    rows = a.bindings(a.ADD, target, 0, WorldStateIndex(fixture()))
    assert [(r.field, r.value, r.reference_type) for r in rows] == [
        ("council_position", 21, "CCouncilPosition"), ("leader", 52, "CLeader")]
    assert receipt(a.ADD, target, fixture(), fixture(seat_leader=52))["verified"] is True
    assert receipt(a.ADD, target, fixture(), fixture())["verified"] is None
    assert receipt(a.ADD, target, fixture(), fixture(seat_leader=52, seat_country=7))["verified"] is None
    assert receipt(a.ADD, target, fixture(), fixture(seat_leader=52, leader_country=7))["verified"] is None


@pytest.mark.parametrize("target", [
    {"council_position_id": 41, "leader_id": 52},
    {"council_position_id": 21, "leader_id": 61},
    {"council_position_id": 0x01000015, "leader_id": 52},
    {"council_position_id": 21, "leader_id": 0x01000034},
])
def test_add_never_masks_full_refs_or_uses_foreign_targets(target):
    with pytest.raises(ValueError):
        a.bindings(a.ADD, target, 0, WorldStateIndex(fixture()))


def test_seat_membership_is_current_actor_government_join():
    target = {"council_position_id": 21, "leader_id": 52}
    assert a.measure(a.ADD, target, 0, WorldStateIndex(fixture(membership=False))) is None


def test_trait_binds_cstring_and_reads_only_current_traits():
    target = {"leader_id": 52, "trait_key": "leader_trait_new"}
    rows = a.bindings(a.TRAIT, target, 0, WorldStateIndex(fixture()))
    assert [(r.field, r.storage_kind) for r in rows] == [
        ("country", "ref"), ("leader", "ref"), ("trait", "string")]
    assert rows[-1].text_value == "leader_trait_new"
    assert receipt(a.TRAIT, target, fixture(), fixture(traits=("leader_trait_new",)))["verified"] is True
    assert receipt(a.TRAIT, target, fixture(), fixture(extra='trait="leader_trait_new"'))["verified"] is None
    assert receipt(a.TRAIT, target, fixture(), fixture(traits=("leader_trait_new",), leader_country=7))["verified"] is None


def test_key_probes_use_saved_choice_pool_before_current_native():
    state = saved(fixture())
    assert not a.candidates(a.UNLOCK, state)["candidates"]
    assert {row["parameters"]["trait_key"] for row in a.candidates(a.TRAIT, state)["candidates"]} == {"leader_trait_new"}
    assert a.candidates(a.UNLOCK, state, where={"council_position_type": "councilor_new"})["candidates"]
    rows = a.candidates(a.TRAIT, state, where={"trait_key": "leader_trait_new"})["candidates"]
    assert {r["parameters"]["leader_id"] for r in rows} == {51, 52}
    assert all(r["evidence"]["price_status"] == "unknown" for r in rows)
    assert not a.candidates(a.TRAIT, state, where={"trait_key": "leader_trait_not_offered"})["candidates"]
    with pytest.raises(ValueError, match="choice_pool"):
        a.bindings(a.TRAIT, {"leader_id": 52, "trait_key": "leader_trait_not_offered"}, 0, state.snapshot.index)


def test_actual_a77_envoy_has_no_choice_but_official_has_saved_choices():
    worktree = Path(__file__).resolve().parents[5]
    root = worktree.parents[2] if worktree.parent.name == "worktrees" else worktree
    path = root / ".ogas-team/theaters/actions/S-12/windows-evidence/t378a77/out/t378_before_2.sav"
    source = read_save(path)
    state = saved(source["gamestate"])
    target = {"leader_id": 402653186, "trait_key": "leader_trait_principled"}
    assert a.available_traits(a._leader(state.snapshot.index, 0, target["leader_id"])) == []
    assert a.candidates(a.TRAIT, state, target=target)["candidates"] == []
    with pytest.raises(ValueError, match="choice_pool"):
        a.bindings(a.TRAIT, target, 0, state.snapshot.index)
    official = a._leader(state.snapshot.index, 0, 1761607680)
    choices = a.available_traits(official)
    assert "subclass_official_economy_councilor" in choices
    selected = {"leader_id": 1761607680, "trait_key": choices[0]}
    assert a.candidates(a.TRAIT, state, target=selected)["candidates"][0]["parameters"] == selected
    assert a.bindings(a.TRAIT, selected, 0, state.snapshot.index)[-1].text_value == choices[0]


@pytest.mark.parametrize("action,target", [
    (a.UNLOCK, {"council_position_type": True}),
    (a.UNLOCK, {"council_position_type": "x", "country_id": 7}),
    (a.ADD, {"council_position_id": "21", "leader_id": 52}),
    (a.ADD, {"council_position_id": 21, "leader_id": True}),
    (a.ADD, {"council_position_id": 0xFFFFFFFF, "leader_id": 52}),
    (a.TRAIT, {"leader_id": 52, "trait_key": ""}),
    (a.TRAIT, {"leader_id": 52, "trait_key": "x\ninjected"}),
])
def test_strict_targets(action, target):
    with pytest.raises(ValidationError):
        a.target_for(action, target)


@pytest.mark.parametrize("change", [
    {"action_type": a.TRAIT}, {"owner": 7}, {"before_game_date": "2214.01.01"},
    {"target": {"council_position_id": 21, "leader_id": 51}},
])
def test_basis_identity_mismatch_is_unknown(change):
    target = {"council_position_id": 21, "leader_id": 52}
    assert receipt(a.ADD, target, fixture(), fixture(seat_leader=52), changes=change)["verified"] is None


def test_only_declared_effect_is_compared_and_old_save_unknown():
    target = {"leader_id": 52, "trait_key": "leader_trait_new"}
    assert receipt(a.TRAIT, target, fixture(), fixture(traits=("leader_trait_new",),
        extra="resources={energy=1 minerals=99}"), date="2215.02.01")["verified"] is True
    assert receipt(a.TRAIT, target, fixture(), fixture(traits=("leader_trait_new",)),
                   date="2214.01.01")["verified"] is None


def test_parameter_contracts_and_mismatch_candidates():
    assert [p.name for p in a.parameters(a.ADD)] == ["council_position_id", "leader_id"]
    assert [p.name for p in a.parameters(a.TRAIT)] == ["leader_id", "trait_key"]
    state = saved(fixture())
    state.same_version = False
    assert not a.candidates(a.ADD, state)["candidates"]
    for bad in ({"limit": 0}, {"lots": 2}, {"where": {"country_id": 7}}):
        with pytest.raises(ValueError):
            a.candidates(a.ADD, saved(fixture()), **bad)


@pytest.mark.parametrize("batch", ["t373b15", "t373a03"])
def test_retained_462_actual_council_and_owned_leader_scopes(batch):
    worktree = Path(__file__).resolve().parents[5]
    root = worktree.parents[2] if worktree.parent.name == "worktrees" else worktree
    path = root/(".ogas-team/theaters/actions/S-11/windows-evidence/"+batch+"/out/t373_before_1.sav")
    save = read_save(path)
    assert 'version="Corona Borealis v4.6.2"' in save["gamestate"][:160]
    index = WorldStateIndex(save["gamestate"])
    seats = a._owned_positions(index, 0)
    assert set(seats) == {21, 22, 23, 35}
    assert seats[35] == {"type": "councilor_idealistic_foundation", "leader_id": None}
    assert a._leader(index, 0, 1761607680) is not None
    assert a._leader(index, 7, 1761607680) is None
