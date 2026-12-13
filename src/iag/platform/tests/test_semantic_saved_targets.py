"""Semantic narrowing precedes Native work; no model pagination or gameplay fallback."""
import time
from types import SimpleNamespace

from iag.platform.automatic_planning import PlanningBatch, SavedTargets
from iag.platform.tests.test_automatic_live_quotes import quote_report


def test_building_definition_filter_is_applied_before_per_zone_slice_and_colony_limit():
    from iag.rules.saved_construction import SavedConstruction
    from iag.stellaris.execution.tests.test_player_construction_review import RulesStub
    # Real SavedConstruction filtering, with the target behind nineteen fillers.
    from iag.rules.parser import Node
    source = SimpleNamespace(relative_path="common/buildings/test.txt", line=1)
    nodes = [(source, Node(key=f"building_{i:02d}", children=(Node(key="can_build",value="yes"),))) for i in range(20)]
    construction = SavedConstruction(RulesStub({"buildings": nodes, "zones": []}))
    # The provider's actual definition predicate is exercised below with a legal zone.
    construction.zones["zone_fixture"] = SimpleNamespace(capacity=2, accepts=lambda b: True, source="fixture")
    economy = {"planets": [{"planet_id":1, "colony_id":25,
        "zones":[{"zone_id":2,"type":"zone_fixture","buildings":[]}]}]}
    rows = construction.candidates(economy, {"known_technologies":[]},
        limit_per_zone=1, definition_keys={"building_19"}, selected_colony=25)
    assert [option["building_key"] for row in rows for option in row["options"]] == ["building_19"]


def test_semantic_filters_are_forwarded_once_and_only_quoted_targets_receive_handles(monkeypatch):
    from iag.stellaris.execution import player_construction_actions
    observation = {"snapshot_id":"snapshot", "game_date":"2255.10.01", "domains":{}}
    batch = PlanningBatch("batch","key","session",16777218,observation,None,time.monotonic()+10,(),())
    saved = SimpleNamespace(visible=observation)
    calls = []
    def candidates(action, actual, **kwargs):
        assert actual is saved
        calls.append(kwargs)
        return {"candidates":[{"parameters":{"colony_id":25,"district_type":"district_generator"}},
                              {"parameters":{"colony_id":67,"district_type":"district_generator"}}]}
    monkeypatch.setattr(player_construction_actions,"candidates",candidates)
    quoted = []
    def quote(action,target):
        quoted.append(target)
        return quote_report(target, instances=[] if target["colony_id"]==25 else None)
    view = SavedTargets(batch,frozenset({"build_district"}),saved,quote,"economy")
    result = view.read("economy_governance__inspect_saved_targets",{
        "action_type":"build_district","where":{"colony_id":67},"resource_key":"energy"})
    assert calls == [{"limit":64,"definition_key":None,"where":{"colony_id":67},"resource_key":"energy"}]
    assert len(quoted)==2 and len(result["instances"])==1
    assert result["instances"][0]["parameters"]["colony_id"]==67
    assert result["coverage"]["checked_colonies"]==[25,67]
