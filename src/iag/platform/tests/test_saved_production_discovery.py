from types import SimpleNamespace

from iag.harness.contracts import AgentRole
from iag.platform.automatic_planning import SavedTargets, automatic_review_instruction, target_key
from iag.rules.economic_discovery import district_investment_funded, established_districts, shortage_resources


def test_deficit_preference_uses_runway_and_idle_established_capacity():
    economy = {"country": {"monthly_balance": {"energy": -5, "minerals": -10, "food": 4},
                           "stockpile": {"energy": 10, "minerals": 100}}}
    assert shortage_resources(economy) == ["energy", "minerals"]
    assert not district_investment_funded(economy)
    economy["country"]["stockpile"]["minerals"] = 500
    assert district_investment_funded(economy)
    colony = {"colony_id": 1, "planet_size": 5, "construction": {"queue_depth": 0},
              "districts": [{"type": "district_generator", "level": 4}]}
    economy["planets"] = [colony, {**colony, "colony_id": 2, "planet_size": 4},
                          {**colony, "colony_id": 3, "construction": {"queue_depth": 1}}]
    assert list(established_districts(economy, "district_generator")) == [1]


def test_scoped_lead_requires_issued_save_candidate_without_a_prior_rejection(monkeypatch):
    batch = SimpleNamespace(observation={"domains": {"economy": {
        "country": {"monthly_balance": {"energy": -2}}}}}, trigger_actions=None, triggers={},
        refill_for=None, rejections={})
    target = {"definition_key": "capacity_subsidies"}
    view = SavedTargets(batch, frozenset({"enable_edict"}), object(), department="economy")
    monkeypatch.setattr(view, "targets", lambda action, **filters: [target] if filters == target else [])
    assert view.shortage_queries() == [{"action_type": "enable_edict", **target}]
    assert "capacity_subsidies" in automatic_review_instruction(batch, AgentRole.ECONOMY, saved_targets=view)
    batch.rejections[target_key("enable_edict", target)] = {}
    assert not view.shortage_queries()
    batch.rejections.clear()
    batch.trigger_actions = frozenset({"start_research"})
    assert not view.shortage_queries()
