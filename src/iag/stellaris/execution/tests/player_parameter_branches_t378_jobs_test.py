"""Prepared UNRUN checks using retained actual4.6.2 favorite-job records."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import player_parameter_branches_t378 as planets
from iag.stellaris.execution import player_parameter_branches_t378_jobs as jobs
from iag.stellaris.execution.native_runtime import NativeRuntimeTool

TASK = Path(os.environ.get("OGAS_T378_BRANCH_ARTIFACTS",
    Path(__file__).resolve().parents[5] / "../../../.ogas-team/theaters/actions/S-12/W6-player-parameter-branches"))


class ActualFavoriteIndex:
    def __init__(self, data):
        self.tables = {
            "country": {data["actor"]: data["country_raw"]},
            "colony": {row["colony_id"]: row["colony_raw"] for row in data["rows"]},
        }
        self.planet_rows = {row["planet_id"]: row["planet_raw"] for row in data["rows"]}

    def numeric_map(self, name):
        return self.tables[name]

    def planets(self):
        return self.planet_rows


@pytest.fixture
def actual():
    data = json.loads((TASK / "FAVORITE_FIXTURE.json").read_text(encoding="utf-8"))
    saved = SimpleNamespace(actor=data["actor"], same_version=True,
                            snapshot=SimpleNamespace(index=ActualFavoriteIndex(data)))
    return data, saved


def test_omitted_enabled_retains_original_target_and_tool_identity():
    target = {"colony_id": 33, "job_type": "healthcare"}
    assert jobs.target_data(target) == target
    expanded = NativeRuntimeTool(action_type="prioritize_job", action_version=1,
        application_id="economy_governance", description="Original prioritize description",
        risk_class="state_change", verification_state="native_valid",
        parameters=jobs.parameters("prioritize_job"), candidate_validation_required=True,
        verification_scope="windows_department_exact")
    original = expanded.model_copy(update={"parameters": expanded.parameters[:2]})
    assert planets.identity_tool("prioritize_job", target, expanded) == original.model_dump(mode="json")


def test_actual_owned_favorite_is_remove_candidate_and_binds_same_job(actual):
    data, saved = actual
    target = {"colony_id": 33, "job_type": "healthcare", "enabled": False}
    rows = jobs.candidates("prioritize_job", saved, target=target)
    assert rows["candidates"][0]["parameters"] == target
    assert rows["candidates"][0]["evidence"]["planet_id"] == 159
    values = {binding.field: binding for binding in jobs.bindings(
        "prioritize_job", target, data["actor"], saved.snapshot.index)}
    assert values["job"].storage_kind == "definition_pointer"
    assert values["job"].text_value == "healthcare"
    assert values["colony"].value == 33
    assert jobs.candidates("prioritize_job", saved, where={"enabled": False})["candidates"]


def test_remove_requires_the_requested_actual_favorite(actual):
    data, saved = actual
    target = {"colony_id": 33, "job_type": "researcher", "enabled": False}
    assert jobs.candidates("prioritize_job", saved, target=target)["candidates"] == []
    with pytest.raises(ValueError, match="actual_current_favorite"):
        jobs.bindings("prioritize_job", target, data["actor"], saved.snapshot.index)
    with pytest.raises(ValueError):
        jobs.target_data({"colony_id": 33, "job_type": "", "enabled": False})


def test_remove_rejects_wrong_owner_from_actual_colony_planet_links(actual):
    _, saved = actual
    with pytest.raises(ValueError, match="actual_current_favorite"):
        jobs.bindings("prioritize_job",
            {"colony_id": 33, "job_type": "healthcare", "enabled": False},
            0xFFFFFFFE, saved.snapshot.index)


def test_current_player_protocol_is_equal_pointer_toggle_without_empty_key():
    proof = json.loads((TASK / "FAVORITE_PROTOCOL.json").read_text(encoding="utf-8"))
    assert proof["equal_job_removes"]
    assert proof["unequal_job_sets"]
    assert proof["empty_key_or_null_binding"] is False
    # Static CFG evidence is not a gameplay result.
    assert proof["native_calls"] == 0 and proof["tests_executed"] is False
