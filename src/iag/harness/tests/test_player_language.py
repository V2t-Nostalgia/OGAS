import pytest

from iag.harness.player_language import PlayerLanguage


@pytest.mark.parametrize(("locale", "directory", "name", "system", "action"), [
    ("zh-CN", "simp_chinese", "力场调制", "天大将军一", "调动舰队"),
    ("en", "english", "Power Plant II", "Alamak", "move a fleet"),
])
def test_prose_uses_localized_names_and_keeps_machine_fields(locale, directory, name, system, action, tmp_path):
    catalog = tmp_path / "localisation" / directory
    catalog.mkdir(parents=True)
    (catalog / f"names_l_{directory}.yml").write_text(
        f'tech_power_plant_2:0 "{name}"\nAlamak:0 "{system}"\n', encoding="utf-8",
    )
    state = {"domains": {"military": {"systems": [{"name_key": "Alamak"}]}}}
    display = PlayerLanguage({"player_language": locale, "player_game_root": str(tmp_path)}, state=state)
    token = "a" * 32
    display.use_diagnostics([{"result": {"reason": "adapter_binding_stale"}}])
    document = {
        "title": "tech_power_plant_2 / Alamak / tech_unavailable_name",
        "objective": f"move_fleet / inspect_native_instances / native_is_valid_false / adapter_binding_stale / {token}",
        "action": {"action_type": "move_fleet", "arguments": {"instance_id": token}},
        "grounding_errors": ["native_is_valid_false"],
    }
    display.fields(document, "title", "objective")
    expected_name = f"{name} (tech_power_plant_2)"
    assert document["title"] == f"{expected_name} / {system} (Alamak) / tech_unavailable_name"
    assert display.prose(expected_name) == expected_name
    assert action in document["objective"]
    assert all(value not in document["objective"] for value in (
        "inspect_native_instances", "native_is_valid_false", "adapter_binding_stale", token))
    assert document["action"] == {"action_type": "move_fleet", "arguments": {"instance_id": token}}
    assert document["grounding_errors"] == ["native_is_valid_false"]
    assert not PlayerLanguage({}).instruction()
    assert PlayerLanguage({}).prose("move_fleet") == "move_fleet"


@pytest.mark.parametrize(("locale", "objective", "empty", "valid", "unknown"), [
    ("zh-CN", "研究槽状态=empty", "该研究领域尚未选题", "游戏已确认该选项当时可执行", "尚未观测到该研究领域是否有项目"),
    ("en", "research slot status: empty", "this research field has no active project",
     "the game validated this option at the time", "the research field's current project status is unknown"),
])
def test_slot_and_validation_prose_is_localized_without_changing_evidence(locale, objective, empty, valid, unknown):
    display = PlayerLanguage({"player_language": locale})
    document = {"objective": objective, "reply": "native_valid / slot_status=unknown",
                "evidence": {"slot_status": "empty", "status": "native_valid"}}
    display.fields(document, "objective", "reply")
    assert document == {"objective": empty, "reply": f"{valid} / {unknown}",
                        "evidence": {"slot_status": "empty", "status": "native_valid"}}
    assert display.prose("An empty stockpile.") == "An empty stockpile."
