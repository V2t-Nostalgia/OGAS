from types import SimpleNamespace as S

import pytest
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution import subject_pacts as pacts


def fixture(support="", pledge="", integration="", lord=6):
    return f"""country=
{{
0=
{{
 relations_manager={{
  relation={{ owner=0 country=8 contact=yes {support} }}
 }}
}}
8=
{{
 overlord={lord}
 relations_manager={{
  relation={{ owner=8 country=0 contact=yes {pledge} }}
  relation={{ owner=8 country=6 contact=yes }}
 }}
}}
6=
{{
 relations_manager={{
  relation={{ owner=6 country=8 contact=yes }}
 }}
 {integration}
}}
}}
"""


def read(action, actor, target, before, after):
    old = S(actor=actor, snapshot=S(index=WorldStateIndex(before)))
    basis = pacts.effect_basis(action, target, actor, old)
    return pacts.read_effect(action, target, actor,
        dict(name="new", date="2262.02.14", sha256="b"*64, gamestate=after),
        dict(game_date="2262.02.14", department_effect_basis=basis))


@pytest.mark.parametrize("action,owner,other,start,end,active", [
    (pacts.SUPPORT, 0, 8, "support_independence", "break_support", fixture(support="support_independence=yes")),
    (pacts.FEALTY, 8, 0, "pledge_secret_fealty", "break_secret_fealty", fixture(pledge="secret_fealty=yes")),
    (pacts.FEALTY, 0, 8, "propose_secret_fealty", "propose_to_break_secret_fealty", fixture(pledge="secret_fealty=yes")),
])
def test_only_a_transition_on_the_scoped_subject_counts(action, owner, other, start, end, active):
    for op, before, after in [(start, fixture(), active), (end, active, fixture())]:
        target = dict(operation=op, target_country_id=other)
        binding, = pacts.bindings(action, target, owner, WorldStateIndex(before))
        assert binding.text_value == f"action_{op}.{other}"
        assert read(action, owner, target, before, after)["verified"]
        assert not read(action, owner, target, before, before)["verified"]
        with pytest.raises(ValueError):
            pacts.bindings(action, target, owner, WorldStateIndex(after))


def test_integration_is_an_anonymous_list_of_subject_references():
    started = fixture(integration="""expenses={
 subject_integration={ influence=5 }
}
subject_integration={ { subject=8 } }""")
    other = fixture(integration="subject_integration={ { subject=18 } }")
    start = dict(operation="integrate_subject", target_country_id=8)
    cancel = dict(operation="cancel_subject_integration", target_country_id=8)
    assert read(pacts.INTEGRATE, 6, start, fixture(), started)["verified"]
    assert not read(pacts.INTEGRATE, 6, start, fixture(), other)["verified"]
    assert read(pacts.INTEGRATE, 6, cancel, started, fixture())["verified"]


def test_third_country_cannot_integrate_and_overlord_cannot_support_independence():
    world = WorldStateIndex(fixture())
    with pytest.raises(ValueError):
        pacts.bindings(pacts.INTEGRATE, dict(operation="integrate_subject",target_country_id=8), 0, world)
    with pytest.raises(ValueError):
        pacts.bindings(pacts.SUPPORT, dict(operation="support_independence",target_country_id=8), 6, world)


def ideologies(rival="", custodian=8, adopted=5):
    return f"""ideologies=
{{
ideologies=
{{
0={{ custodian=0 }}
5={{ custodian={custodian} }}
}}
}}
country=
{{
0=
{{
modules={{ standard_ideology_module={{ adopted_ideology=0 }} }}
relations_manager={{ relation={{ owner=0 country=8 contact=yes {rival} }} }}
}}
8=
{{
modules={{ standard_ideology_module={{ adopted_ideology={adopted} }} }}
}}
}}
"""


def test_rivalry_requires_distinct_current_custodians():
    target = dict(operation="declare_ideological_rival", target_country_id=8)
    rival = ideologies("is_ideological_rival=yes")
    assert read(pacts.RIVAL, 0, target, ideologies(), rival)["verified"]
    assert not read(pacts.RIVAL, 0, target, ideologies(), ideologies("is_rival=yes"))["verified"]
    for invalid in (ideologies(custodian=6), ideologies(adopted=0)):
        with pytest.raises(ValueError):
            pacts.bindings(pacts.RIVAL, target, 0, WorldStateIndex(invalid))
    target["operation"] = "end_ideological_rivalry"
    assert read(pacts.RIVAL, 0, target, rival, ideologies())["verified"]


def test_invitation_requires_new_adoption_or_matched_proposal():
    target = dict(operation="invite_adopt_ideology", target_country_id=8)
    assert read(pacts.INVITE, 0, target, ideologies(), ideologies(adopted=0))["verified"]
    assert not read(pacts.INVITE, 0, target, ideologies(), ideologies(adopted=7))["verified"]


def observed(awareness=67, flags="", station=825, trade="", actor_flags=""):
    return f"""country=
{{
0=
{{
fleets_manager={{ owned_fleets={{ {{ fleet=825 }} }} }}
flags={{ {actor_flags} }}
relations_manager={{ relation={{ owner=0 country=8 contact=yes }} }}
}}
8=
{{
type="primitive"
awareness={awareness}
flags={{ {flags} }}
}}
}}
fleet=
{{
825={{ ship_class=shipclass_observation_station planet=29 {trade} }}
}}
planets=
{{
planet=
{{
29={{ owner=8 shipclass_orbital_station={station} }}
}}
}}
"""


@pytest.mark.parametrize("action,op,after", [
    ("reveal_presence", "reveal_presence", observed(67, "first_contact_completed0=14", actor_flags="first_contact_completed8=14")),
    ("change_pre_ftl_trade", "pre_ftl_trade", observed(100, trade='modifier={ modifier="preftl_action_trade_pact" }')),
    ("change_pre_ftl_enlightenment", "societal_enlightenment", observed(100, "preftl_societal_enlightenment_pact=10")),
    ("change_pre_ftl_enlightenment", "open_technological_enlightenment",
     observed(100, "open_technological_enlightenment_pact=10")),
])
def test_observed_country_requires_owned_post_and_specific_transition(action, op, after):
    params = dict(operation=op, target_country_id=8)
    before = observed(67 if op == "reveal_presence" else 100)
    assert read(action, 0, params, before, after)["verified"]
    assert not read(action, 0, params, before, before)["verified"]
    with pytest.raises(ValueError):
        pacts.bindings(action, params, 0, WorldStateIndex(observed(station=4825)))
    if op != "reveal_presence":
        params["operation"] = "stop_" + op
        assert read(action, 0, params, after, before)["verified"]


def test_waystation_candidate_requires_a_real_network():
    target = dict(operation="form_waystation_pact", target_country_id=8)
    empty = fixture().replace("overlord=6", "waystation_networks_manager={ }")
    with pytest.raises(ValueError):
        pacts.bindings(pacts.WAYSTATION, target, 0, WorldStateIndex(empty))
    started = empty.replace("waystation_networks_manager={ }", "waystation_networks_manager={ waystation_networks={ 0 } }")
    assert pacts.bindings(pacts.WAYSTATION, target, 0, WorldStateIndex(started))


def test_release_request_requires_own_current_president():
    raw = fixture() + """federation=
{
0=
{
 members={ 0 8 }
 leader=8
}
}
"""
    target = dict(operation=pacts.RELEASE, target_country_id=8)
    assert pacts.bindings(pacts.RELEASE, target, 0, WorldStateIndex(raw))
    for changed in (raw.replace("leader=8", "leader=0"), raw.replace("0 8", "8")):
        with pytest.raises(ValueError):
            pacts.bindings(pacts.RELEASE, target, 0, WorldStateIndex(changed))
    assert not read(pacts.RELEASE, 0, target, raw, raw)["verified"]


def empire(members="0 8", seats="", emperor=0):
    return fixture().replace("overlord=6", "") + f"""galactic_community=
{{
 members={{ {members} }}
 council={{ {seats} }}
 empire=yes
 leader={emperor}
}}
"""


def test_only_the_emperor_can_change_a_member_seat():
    target = dict(operation="add_imperial_council_member", target_country_id=8)
    assert read(pacts.COUNCIL, 0, target, empire(), empire(seats="8"))["verified"]
    for old in (empire(emperor=6), empire(members="0"), empire().replace("empire=yes", "")):
        with pytest.raises(ValueError):
            pacts.bindings(pacts.COUNCIL, target, 0, WorldStateIndex(old))
    target["operation"] = "remove_imperial_council_member"
    assert read(pacts.COUNCIL, 0, target, empire(seats="8"), empire())["verified"]


def test_membership_requires_the_actual_emperor_as_recipient():
    target = dict(operation="ask_to_join_galactic_empire", target_country_id=0)
    assert read(pacts.ADMISSION, 8, target, empire(members="0"), empire())["verified"]
    with pytest.raises(ValueError):
        pacts.bindings(pacts.ADMISSION, target, 8, WorldStateIndex(empire(emperor=6, members="0")))
