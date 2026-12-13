"""Prepared narrow tests for parent; W8 does not execute tests in T-378.37."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.governance_observations_t378 import governance_observations
from iag.stellaris.state.governance_observations_t378_catalog import indexed_catalog


def saved_index(text):
    # Synthetic fixtures use compact literals for readability. Actual saves
    # place each block delimiter on its own line, as the indexed reader expects.
    if "planets=" not in text:
        text += "\nplanets={planet={}}\n"
    return WorldStateIndex(text.replace("{", "\n{\n").replace("}", "\n}\n"))


def world():
    return saved_index('''
country={
 0={government={authority="auth_democratic" civics={"civic_a"}
 council_agenda="agenda_a" council_agenda_progress=12.25}
 owned_leaders={16777217} sectors={owned={33554433}}
 tradition_categories={"tree_a"} traditions={"tr_a"}
 edicts={{edict="edict_a" start_date="2200.01.01"}}
 }
 1={government={authority="foreign"} owned_leaders={16777218}}
}
leaders={
 16777217={country=0 class="scientist" level=2 experience=18.25 traits="trait_a"
 recruitment_date="2200.01.01"}
 16777218={country=1 class="scientist" experience=999 traits="foreign_trait"}
 33554435={country=0 class="official" recruitment_date="0.01.01" experience=0}
}
sectors={33554433={owner=0 systems={67108865} local_capital=100663297 auto_expand=yes}}
colony={134217729={carrier={type=planet reference=100663297}}}
planets={planet={
 100663297={owner=0 colony=134217729 coordinate={origin=67108865}}
 100663298={surveyed_by=0 anomaly="own_discovery"}
 100663299={owner=1 surveyed_by=0 anomaly="foreign_secret"}
 100663300={surveyed_by=1 anomaly="unseen_secret"}
}}
galactic_object={67108865={sector=33554433}}
fleet={}
''')


def project(index=None, catalog=None):
    return governance_observations(index or world(), 0, game_date="2200.01.01",
                                   snapshot_id="pinned", catalog=catalog)


def test_selected_actor_refs_typed_colony_join_and_no_foreign_entities():
    result = project()
    rows = result["records"]
    sector = next(r for r in rows if r["kind"] == "sector")
    assert sector["identity"] == "33554433"
    assert sector["details"]["member_colonies"] == [
        {"colony_id": 134217729, "planet_id": 100663297}]
    assert {r["identity"] for r in rows if r["kind"] == "leader"} == {"16777217", "33554435"}
    assert {r["identity"] for r in rows if r["kind"] == "anomaly"} == {"100663298"}
    assert "foreign_trait" not in str(result) and "foreign_secret" not in str(result)
    assert "unseen_secret" not in str(result)
    assert next(r for r in rows if r["kind"] == "government")["details"]["authority_key"] == "auth_democratic"
    assert all(r["country_id"] == "0" for r in rows)


def test_exact_recorded_values_and_unknown_engine_and_trait_options():
    rows = project()["records"]
    leader = next(r for r in rows if r["identity"] == "16777217" and r["kind"] == "leader")
    assert leader["details"]["experience_recorded"] == "18.25"
    assert leader["details"]["available_trait_options"] is None
    assert leader["details"]["trait_keys"] == ["trait_a"]
    agenda = next(r for r in rows if r["kind"] == "agenda")
    assert agenda["details"]["progress_recorded"] == "12.25"
    edict = next(r for r in rows if r["kind"] == "edict_state")
    assert edict["details"]["fund_recorded"] is None
    assert edict["details"]["active"][0]["key"] == "edict_a"
    assert all(r["current_engine"]["cost"] is None
               and r["current_engine"]["time"] is None
               and r["current_engine"]["eligibility"] is None for r in rows)


def test_absence_is_not_empty_or_zero_and_duplicate_government_rejected():
    result = project(saved_index('country={0={name="Observed country"}}'))
    details = {r["kind"]: r["details"] for r in result["records"]}
    assert details["edict_state"]["active"] is None
    assert details["tradition_adoptions"]["adopted_keys"] is None
    with pytest.raises(ValueError):
        project(saved_index("country={0={government={} government={}}}"))


def test_definition_provenance_no_base_prices_or_script_leaks():
    from iag.rules.parser import Node
    source = SimpleNamespace(relative_path="common/edicts/edict.txt",
        sha256="a" * 64, line=1, layer_name="base")
    node = Node("edict_a", children=(Node("cost", value="999"),
                                     Node("allow", children=(Node("secret", value="yes"),))))
    class Index:
        def effective_roots(self, family):
            return [(source, node)] if family == "edicts" else []
    catalog = indexed_catalog(Index())
    before = deepcopy(catalog)
    result = project(catalog=catalog)
    assert catalog == before
    definition = next(r for r in result["records"] if r["kind"] == "edict_definition")
    assert definition["provenance"]["sha256"] == "a" * 64
    assert definition["provenance"]["snapshot_id"] == "pinned"
    assert definition["details"] == {"recorded_selected": True}
    assert "999" not in str(definition) and "secret" not in str(definition)


def test_wrong_country_and_invalid_reference_rejected():
    for actor in (1, True, 0xFFFFFFFF):
        with pytest.raises(ValueError):
            governance_observations(saved_index("country={0={}}"), actor,
                                    game_date="2200.01.01", snapshot_id="pinned")


def test_project_queue_work_and_timeout_are_separate_from_engine_duration():
    index = saved_index('''
country={0={
 events={special_project={id=5 special_project="project_a" days_left=30
 scope={type=planet id=999}}}
 tech_status={physics_queue={{special_project=5 progress=12.5}}}
}}
''')
    result = project(index)
    row = next(r for r in result["records"] if r["kind"] == "special_project")
    assert row["details"]["special_project_id"] == 5
    assert row["details"]["timeout_days_left_recorded"] == 30
    assert row["details"]["estimated_completion_days"] is None
    assert row["details"]["research_queue_progress"][0]["progress_recorded"] == 12.5
    assert row["details"]["research_queue_progress"][0]["progress_unit"] == "raw_saved_progress_not_percentage"
    assert "scope_id" not in row["details"] and "999" not in str(row)
    assert row["current_engine"]["time"] is None
