"""Prepared real-fixture binding coverage; no worker test execution."""
import json
import os
from pathlib import Path
import zipfile
import pytest
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution import navigation_actions_t378 as nav
from iag.stellaris.execution.navigation_actions_t378_targets import command_for


def test_retained_groups_match_every_recovered_binding_field_and_variant():
    output = os.environ.get("IAG_NAVIGATION_EVIDENCE_DIR")
    if not output:
        pytest.skip("parent supplies the retained evidence directory")
    root = Path(output)
    groups = json.loads((root/"GROUPS.json").read_text(encoding="utf8"))
    projections = json.loads((root/"SDK_PROJECTIONS.json").read_text(encoding="utf8"))["commands"]
    with zipfile.ZipFile(groups["save"]) as archive:
        index = WorldStateIndex(archive.read("gamestate").decode("utf-8-sig"))
    actor = groups["actor_country_id"]
    requests = [(g["action_type"], g["target"]) for g in groups["groups"]]
    first = requests[0][1]["fleet_id"]
    # Explicitly synthetic configuration values, used for field coverage only.
    requests.extend([
        ("switch_fleet_mission", {"fleet_id": first, "mission": "synthetic_mission"}),
        ("set_fleet_automation", {"automation_group": 0, "keys": []}),
        ("cancel_fleet_orders", {"fleet_id": first, "order_id": None}),
        ("fleet_mia", {"fleet_id": first, "mode": "combat_emergency"}),
    ])
    covered = set()
    for action, target in requests:
        command = command_for(action, target)
        fields = {f["name"]: f for f in projections[command]["fields"]}
        bindings = nav.bindings(action, target, actor, index)
        assert {b.field for b in bindings} == set(fields)
        for b in bindings:
            own = fields[b.field]
            assert b.storage_kind == own["storage_kind"]
            assert b.reference_type == own["reference_type"]
        covered.add(command)
    assert covered == set(projections)
