"""T-378.20 author tests, prepared for parent serial execution; not acceptance."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import empire_governance_t378 as a
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.state_index import WorldStateIndex

COLONY = 3221225472
SITUATION = 0x02000004
DATE = "2215.01.01"


def fixture(*, agenda="agenda_old", tier=0, approach="approach_old", cooldown="",
            colony_owner=0, situation_owner=0, kind="situation_example", extra=""):
    gov = f'council_agenda="{agenda}"' if agenda else ""
    return f'''date="{DATE}"
country={{
  0={{government={{{gov} council_agenda_progress=999 {cooldown}}} {extra}}}
  7={{government={{council_agenda="agenda_foreign"}}}}
}}
colony={{
 {COLONY}={{carrier={{type=planet reference=3}} ascension_tier={tier}}}
 5={{carrier={{type=planet reference=6}} ascension_tier=2}}
}}
planets={{planet={{
 3={{owner={colony_owner} colony={COLONY}}}
 6={{owner=7 colony=5}}
}}}}
situations={{situations={{
 {SITUATION}={{country={situation_owner} type="{kind}" approach="{approach}" progress=999}}
 4={{country=7 type="{kind}" approach="approach_foreign"}}
}}}}
'''.replace("{", "\n{\n").replace("}", "\n}\n")


def saved(text):
    return SimpleNamespace(same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id": 0, "snapshot_id": "s1", "game_date": DATE})


def receipt(action, target, before, after, *, changes=None, date=DATE):
    proof = a.basis(action, target, 0, saved(before))
    proof.update(changes or {})
    return a.read_effect(action, target, 0, {
        "name": "after.sav", "sha256": "fixture", "date": date, "gamestate": after,
    }, {"game_date": DATE, "department_effect_basis": proof})


def test_agenda_offers_use_effective_definitions_even_without_history():
    state = saved(fixture(agenda=None))
    state.rules = SimpleNamespace(agenda_keys_for=lambda index, owner: ("agenda_alpha", "agenda_beta"))
    offers = a.candidates(a.SELECT, state)["candidates"]
    assert [row["parameters"]["agenda_key"] for row in offers] == ["agenda_alpha", "agenda_beta"]
    assert all(row["evidence"]["key_source"] == "effective_council_agendas" for row in offers)


def test_agenda_ethics_respect_fanatic_variants_and_leave_alternatives_for_native_validation():
    from iag.rules.parser import Node
    from iag.rules.saved_department_actions import SavedDepartmentRules

    def agenda(key, trigger):
        return Node(key=key, children=(Node(key="allow", children=(trigger,)),))

    faith = Node(key="is_spiritualist", value="yes")
    military = Node(key="is_militarist", value="yes")
    definitions = [agenda("faith", Node(key="custom_tooltip", children=(faith,))),
                   agenda("war", military), agenda("choice", Node(key="OR", children=(faith, military)))]
    source = SimpleNamespace(relative_path="common/council_agendas/fixture.txt")
    rules = SavedDepartmentRules(SimpleNamespace(effective_roots=lambda _: [(source, d) for d in definitions]))
    state = saved(fixture(agenda=None, extra='ethos={ethics={"ethic_fanatic_militarist"}}'))
    assert rules.agenda_keys_for(state.snapshot.index, 0) == ("war", "choice")


def test_select_country_string_and_actual_selected_agenda():
    target = {"agenda_key": "agenda_next"}
    bindings = a.bindings(a.SELECT, target, 0, WorldStateIndex(fixture()))
    assert [(b.field, b.storage_kind, b.reference_type, b.value) for b in bindings] == [
        ("country", "ref", "CCountry", 0), ("name", "string", "", 0)]
    assert bindings[1].text_value == "agenda_next"
    assert receipt(a.SELECT, target, fixture(), fixture(agenda="agenda_next"))["verified"] is True
    assert receipt(a.SELECT, target, fixture(), fixture())["verified"] is None


@pytest.mark.parametrize("action,command", [(a.LAUNCH, "finish_agenda_command"),
                                           (a.EARLY, "early_finish_agenda_command")])
def test_launch_variants_keep_identity_and_use_actual_cooldown(action, command):
    assert a.COMMANDS[action] == command
    target = {"agenda_key": "agenda_old"}
    assert [b.field for b in a.bindings(action, target, 0, WorldStateIndex(fixture()))] == ["country"]
    cooldown = 'council_agenda_cooldowns={council_agenda="agenda_old" start_date="2225.01.01"}'
    assert receipt(action, target, fixture(), fixture(agenda=None, cooldown=cooldown))["verified"] is True
    assert receipt(action, target, fixture(), fixture(agenda=None))["verified"] is None
    assert receipt(action, target, fixture(cooldown=cooldown),
                   fixture(agenda=None, cooldown=cooldown))["verified"] is None
    opposite = a.EARLY if action == a.LAUNCH else a.LAUNCH
    assert receipt(action, target, fixture(), fixture(agenda=None, cooldown=cooldown),
                   changes={"action_type": opposite})["verified"] is None
    with pytest.raises(ValueError):
        a.bindings(action, {"agenda_key": "agenda_other"}, 0, WorldStateIndex(fixture()))


def test_ascend_uses_colony_fullref_and_one_actual_tier():
    target = {"colony_id": COLONY}
    b, = a.bindings(a.ASCEND, target, 0, WorldStateIndex(fixture()))
    assert (b.field, b.reference_type, b.value) == ("colony", "CColony", COLONY)
    assert receipt(a.ASCEND, target, fixture(), fixture(tier=1))["verified"] is True
    assert receipt(a.ASCEND, target, fixture(), fixture())["verified"] is None
    assert receipt(a.ASCEND, target, fixture(), fixture(tier=2))["verified"] is None
    assert receipt(a.ASCEND, target, fixture(), fixture(tier=1, colony_owner=7))["verified"] is None
    for ref in (3, 5, COLONY ^ 0x01000000):
        with pytest.raises(ValueError):
            a.bindings(a.ASCEND, {"colony_id": ref}, 0, WorldStateIndex(fixture()))


def test_situation_exact_owned_ref_and_selected_approach():
    target = {"situation_id": SITUATION, "approach_key": "approach_next"}
    rows = a.bindings(a.APPROACH, target, 0, WorldStateIndex(fixture()))
    assert [(b.field, b.reference_type) for b in rows] == [("situation", "CSituation"), ("key", "")]
    assert rows[1].text_value == "approach_next"
    assert receipt(a.APPROACH, target, fixture(), fixture(approach="approach_next"))["verified"] is True
    assert receipt(a.APPROACH, target, fixture(), fixture())["verified"] is None
    for changes in ({"situation_owner": 7}, {"kind": "other_type"}):
        assert receipt(a.APPROACH, target, fixture(), fixture(approach="approach_next", **changes))["verified"] is None
    for ref in (4, SITUATION ^ 0x01000000):
        with pytest.raises(ValueError):
            a.bindings(a.APPROACH, dict(target, situation_id=ref), 0, WorldStateIndex(fixture()))


@pytest.mark.parametrize("action,target", [
    (a.SELECT, {"agenda_key": "agenda_old"}),
    (a.APPROACH, {"situation_id": SITUATION, "approach_key": "approach_old"}),
])
def test_noop_not_offered(action, target):
    assert not a.candidates(action, saved(fixture()), target=target)["candidates"]


@pytest.mark.parametrize("action,target", [
    (a.SELECT, {"agenda_key": True}), (a.SELECT, {"agenda_key": "a\nx"}),
    (a.SELECT, {"agenda_key": "x", "country_id": 7}),
    (a.ASCEND, {"colony_id": "3221225472"}), (a.ASCEND, {"colony_id": True}),
    (a.ASCEND, {"colony_id": 0xFFFFFFFF}), (a.ASCEND, {"colony_id": -1}),
    (a.APPROACH, {"situation_id": 4, "approach_key": ""}),
])
def test_strict_targets(action, target):
    with pytest.raises(ValidationError):
        a.target_for(action, target)


def test_current_actor_candidates_and_explicit_key_probe():
    state = saved(fixture())
    assert [r["parameters"] for r in a.candidates(a.ASCEND, state)["candidates"]] == [{"colony_id": COLONY}]
    assert not a.candidates(a.APPROACH, state)["candidates"]  # no invented alternative catalog
    rows = a.candidates(a.APPROACH, state, where={"approach_key": "approach_next"})["candidates"]
    assert [r["parameters"] for r in rows] == [{"situation_id": SITUATION, "approach_key": "approach_next"}]
    assert rows[0]["evidence"]["price_status"] == "unknown"
    assert a.candidates(a.LAUNCH, state)["candidates"][0]["parameters"] == {"agenda_key": "agenda_old"}
    assert a.candidates(a.SELECT, state, where={"agenda_key": "agenda_new"})["candidates"]


def test_saved_history_is_actor_local_probe_never_current_eligibility():
    cooldown = 'council_agenda_cooldowns={council_agenda="agenda_history" start_date="2225.01.01"}'
    rows = a.candidates(a.SELECT, saved(fixture(cooldown=cooldown)))["candidates"]
    assert [r["parameters"] for r in rows] == [{"agenda_key": "agenda_history"}]
    assert rows[0]["evidence"]["eligibility"] == "saved_candidate_requires_current_native_validation"


@pytest.mark.parametrize("change", [{"owner": 7}, {"target": {"agenda_key": "different"}},
                                  {"before_game_date": "2214.01.01"}, {"action_type": a.EARLY}])
def test_basis_identity_changes_remain_unknown(change):
    assert receipt(a.SELECT, {"agenda_key": "agenda_next"}, fixture(), fixture(agenda="agenda_next"),
                   changes=change)["verified"] is None


def test_old_save_and_unrelated_changes():
    target = {"agenda_key": "agenda_next"}
    assert receipt(a.SELECT, target, fixture(), fixture(agenda="agenda_next"), date="2214.01.01")["verified"] is None
    assert receipt(a.SELECT, target, fixture(), fixture(agenda="agenda_next", tier=8,
                   approach="unrelated", extra="resources={energy=7}"))["verified"] is True


def test_version_filter_and_bounds():
    state = saved(fixture())
    state.same_version = False
    assert not a.candidates(a.LAUNCH, state)["candidates"]
    for kwargs in ({"limit": 0}, {"lots": 2}, {"where": {"country_id": 7}}):
        with pytest.raises(ValueError):
            a.candidates(a.ASCEND, saved(fixture()), **kwargs)


def test_parameter_order_and_missing_quote_is_not_zero():
    assert [p.name for p in a.parameters(a.APPROACH)] == ["situation_id", "approach_key"]
    assert [p.name for p in a.parameters(a.LAUNCH)] == ["agenda_key"]
    assert a.parameters(a.ASCEND)[0].maximum == 0xFFFFFFFE
    row = a.candidates(a.ASCEND, saved(fixture()))["candidates"][0]
    assert "cost" not in row and row["evidence"]["price_status"] == "unknown"


@pytest.mark.parametrize("filename", ["t373_before_1.sav", "t373_after_1.sav"])
def test_retained_real_462_government_colony_and_situation_layout(filename):
    root = Path(__file__).resolve().parents[5]
    # Worker is under ROOT/.ogas-team/worktrees/<name>.
    root = root.parents[2] if root.parent.name == "worktrees" else root
    path = root/".ogas-team/theaters/actions/S-11/windows-evidence/t373b15/out"/filename
    save = read_save(path)
    assert 'version="Corona Borealis v4.6.2"' in save["gamestate"][:160]
    index = WorldStateIndex(save["gamestate"])
    assert a.measure(a.ASCEND, {"colony_id": COLONY}, 0, index) == {"planet_id": 3, "ascension_tier": 0}
    agenda = a.measure(a.LAUNCH, {"agenda_key": "agenda_give_and_take"}, 0, index)
    assert agenda["agenda_key"] == "agenda_give_and_take"
    assert {c["agenda_key"] for c in agenda["cooldowns"]} == {"agenda_infinite_opportunities", "agenda_unlock_slot"}
    assert a._situations(index)
    # The first real situation belongs to country 9; it is never actor 0's.
    assert a._situation(index, 0, 0) is None


def test_live_post_across_ticks_uses_the_object_index_and_bound_actor():
    target = {"agenda_key": "agenda_new"}
    proof = a.basis(a.SELECT, target, 0, saved(fixture()))
    native = dict(country_id=0, post_invoked=True, ownership_transferred=True, native_is_valid=True,
                  game_date_before=1234, game_date_after=1234, status="post_invoked")
    post = dict(game_date="2215.01.02", submitted=True, correlated_post=True,
                observation_source="running_game", native_reply={"payload": native},
                department_effect_basis=proof)
    live = dict(name="live", sha256="s2", date="2215.01.02", gamestate='date="2215.01.02"',
                index=WorldStateIndex(fixture(agenda="agenda_new")))
    def check(record):
        return a.read_effect(a.SELECT, target, 0, live, record)["verified"]

    assert check(post) is True
    for changed in (dict(submitted=False), dict(correlated_post=False), dict(observation_source="save"),
                    dict(game_date="2214.12.30"), dict(native_reply={"payload": dict(native, country_id=7)})):
        assert check({**post, **changed}) is None
