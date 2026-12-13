import copy
import json
import tempfile
from pathlib import Path

import pytest

from iag.harness.context import ContextAssembler, ObservationContextEngine
from iag.harness.contracts import AgentRole, HarnessConfig
from iag.harness.economic_observation import economic_projection
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import observation


def state(value=10):
    return {"domains": {
        "economy": {"country": {"stockpile": {"minerals": value},
                                 "monthly_balance": {"minerals": -9}},
                    "known_technologies": ["HISTORY_SECRET"],
                    "planet_count": 1,
                    "planets": [{"planet_id": 7, "name": "Colony",
                                 "zones": ["DETAIL_SECRET"],
                                 "metrics": {"stability": 20, "crime": 60,
                                             "free_housing_raw": -1, "free_amenities_raw": -2,
                                             "unemployed_raw": 300,
                                             "resource_profit": {"minerals": -4}},
                                 "construction": {"queue_depth": 1, "pending_items": [
                                     {"resources": {"minerals": 400}}]}}]},
        "research": {"known_technologies": ["HISTORY_SECRET"],
                     "fields": {"physics": {"current": {"technology_id": "active",
                                                          "progress": 102.8}}}},
        "military": {"secret": "MILITARY_SECRET"},
    }}


@pytest.mark.parametrize("days,date,label", [(30, "2200.02.01", "month_over_month"),
                                           (360, "2201.01.01", "year_over_year"),
                                           (60, "2200.03.01", "observation_interval")])
def test_trend_intervals_and_no_mutation(days, date, label):
    raw = state(20)
    before = copy.deepcopy(raw)
    result = economic_projection(raw, baseline={"state": state(), "game_date": "2200.01.01"}, game_date=date)
    economy = result["domains"]["economy"]
    assert economy["trends"]["elapsed_days"] == days
    assert economy["trends"]["comparison"] == label
    assert economy["trends"]["metrics"]["stockpile"]["minerals"]["absolute_change"] == 10
    assert economy["trends"]["metrics"]["monthly_balance"]["minerals"]["percent_change"] is None
    assert raw == before
    assert len(economy["anomalous_planets"][0]["signals"]) == 6
    assert economy["construction_queues"][0]["remaining_cost"] is None
    assert economy["resources"]["stockpile"]["minerals"]["value"] == 20
    assert "HISTORY_SECRET" not in json.dumps(result)
    assert "DETAIL_SECRET" not in json.dumps(result)


@pytest.mark.parametrize("base,current", [(0, 1), (-10, -5), (-1, 1), (1, -1), (None, 1), (1, float('nan'))])
def test_percentage_not_misleading(base, current):
    result = economic_projection(state(current), baseline={"state": state(base), "game_date": "2200.01.01"}, game_date="2200.02.01")
    assert result["domains"]["economy"]["trends"]["metrics"]["stockpile"]["minerals"]["percent_change"] is None


def test_missing_and_invalidated():
    result = economic_projection({"domains": {"economy": {}, "research": {}}}, baseline={}, game_date="bad")
    assert result["domains"]["economy"]["quality_gaps"]
    assert result["domains"]["research"]["slots"]["physics"]["quality"] == "unknown"
    result = economic_projection(state(20), baseline={"state": state(), "game_date": "2200.01.01"}, game_date="2200.02.01", invalidated=True)
    assert result["domains"]["economy"]["trends"]["metrics"]["stockpile"]["minerals"]["absolute_change"] is None


def test_all_anomalies_scanned_without_top_n_loss():
    raw = state()
    raw["domains"]["economy"]["planets"] *= 100
    result = economic_projection(raw, baseline={}, game_date="2200.01.01")
    assert len(result["domains"]["economy"]["anomalous_planets"]) == 100
    assert "planet_count_mismatch" in result["domains"]["economy"]["quality_gaps"]


@pytest.mark.parametrize("role", [AgentRole.ECONOMY, AgentRole.MILITARY, AgentRole.SUPREME])
def test_assembled_projection_retains_original_store_and_isolation(role):
    with tempfile.TemporaryDirectory() as directory:
        store = HarnessStore(Path(directory) / "state.db")
        engine = ObservationContextEngine(store)
        first = observation(game_date="2200.01.01", domains=state()["domains"])
        engine.observe(first)
        latest = observation(game_date="2200.02.01", revision=2, domains=state(20)["domains"])
        baseline = engine.observe(latest)
        kwargs = {"role": role, "system_prompt": "test", "observation": latest,
                  "baseline": baseline, "directive": "", "compressed_history": "", "tools": []}
        full = ContextAssembler().build(**kwargs)
        summary = ContextAssembler().build(**kwargs, economic_observation_mode="summary")
        content = json.loads(summary.layers[-1].content)
        assert store.baseline("s", "c")["state"] == first.state
        assert store.get_state("s", "c", engine.LAST_KEY)["state"] == latest.state
        if role == AgentRole.SUPREME:
            assert full.messages == summary.messages
            assert "HISTORY_SECRET" not in summary.layers[-1].content
            assert "MILITARY_SECRET" not in summary.layers[-1].content
            assert content["current_state"]["endpoint_changes"]["differences"]["stockpile"] == {"minerals": 10}
            assert not content["recent_changes"] and not content["changes_since_baseline"]
            return
        from iag.harness.economic_observation import (
            population_projection,
            research_projection,
        )
        assert json.loads(full.layers[-1].content)["current_state"] == research_projection(population_projection(ContextAssembler.responsibility_state(latest.state, role)))
        assert "HISTORY_SECRET" not in summary.layers[-1].content
        if role == AgentRole.ECONOMY:
            assert "MILITARY_SECRET" not in summary.layers[-1].content
        if role == AgentRole.MILITARY:
            assert "economy" not in content["current_state"]["domains"]
        assert not any(ContextAssembler._economic_delta(row["path"]) for row in content["recent_changes"])


def test_config_validation():
    assert HarnessConfig().economic_observation_mode == "evidence_summary"
    assert HarnessConfig(economic_observation_mode="summary").economic_observation_mode == "summary"
    with pytest.raises(ValueError):
        HarnessConfig(economic_observation_mode="anything")


@pytest.mark.parametrize("progress,quality", [(None, "unknown"), (0, "observed"), (12.5, "observed")])
def test_research_summary_separates_selection_amount_and_time(progress, quality):
    from iag.harness.economic_observation import research_projection
    raw = state()
    field = raw["domains"]["research"]["fields"]["physics"]
    field["current"].update(progress=progress, queue_date_raw="2200.01.01")
    field["stored_research_points"] = 25
    original = copy.deepcopy(raw)
    full = research_projection(raw)["domains"]["research"]["fields"]["physics"]
    summary = economic_projection(raw, baseline={}, game_date="2200.01.01")["domains"]["research"]["slots"]["physics"]
    for view in (full, summary):
        assert view["slot_status"] == "selected"
        assert view["progress_quality"] == quality
        assert view["selection_started_at"] is None
        assert view["current"]["progress"] == progress
        assert view["stored_research_points"] == 25
    assert full["current"]["queue_date_raw"] == "2200.01.01"
    assert "queue_date_raw" not in summary["current"]
    assert raw == original
