from threading import RLock
from types import SimpleNamespace

import pytest

from iag.platform.bridge import BridgeService
from iag.platform.native_refusal import present_native_refusal, raw_native_refusal
from iag.rules.event_choices import EventChoiceRules


MISSING_TECH = "\x13trigger_no\x13\xa0\x13society|1 Genetic Healthcare"
NOT_ENOUGH = "\x13trigger_no\x13\xa0\x11RLacking\x11! \x11R\x13minerals|1 370\x11!"


@pytest.fixture
def labels(tmp_path):
    for locale, text in (
        ("english", 'tech_frontier_health:1 "Genetic Healthcare"\nminerals:0 "Minerals"\n'
                    'BUILDING_CONSTRUCTION_UNBUILDABLE_BUILDING:0 "Unconstructable Building"\n'
                    'first:0 "Ambiguous"\nsecond:0 "Ambiguous"'),
        ("simp_chinese", 'tech_frontier_health:1 "基因健康保障"\nminerals:0 "矿物"\n'
                         'BUILDING_CONSTRUCTION_UNBUILDABLE_BUILDING:0 "无法建造建筑"\n'
                         'first:0 "甲"\nsecond:0 "乙"'),
    ):
        root = tmp_path / "localisation" / locale
        root.mkdir(parents=True)
        (root / f"text_l_{locale}.yml").write_text(text, encoding="utf8")
    layer = SimpleNamespace(root=tmp_path.resolve(), ordinal=0, replace_paths=())
    return EventChoiceRules(SimpleNamespace(load_plan=SimpleNamespace(layers=[layer])))


@pytest.mark.parametrize(("sample", "zh", "en"), [
    (MISSING_TECH, "需要研究基因健康保障。", "Requires the technology Genetic Healthcare."),
    (NOT_ENOUGH, "资源不足（矿物 370）。", "Insufficient resources (370 Minerals)."),
    ("\x11RUnconstructable Building\x11!", "无法建造建筑。", "Unconstructable Building."),
    ("\x13trigger_yes\x13\xa0\x13society|1 Genetic Healthcare",
     "科技条件已满足（基因健康保障）。", "Technology requirement met (Genetic Healthcare)."),
    ("\x11RAmbiguous\x11!", "游戏原文「Ambiguous」。", "Ambiguous."),
])
def test_native_refusal_is_printable_bilingual_and_explicit(sample, zh, en, labels):
    assert present_native_refusal(sample, "zh-CN", labels)["text"] == zh
    assert present_native_refusal(sample, "en", labels)["text"] == en


def test_native_refusal_preserves_nested_alternatives_and_unknown_terms(labels):
    source = "\x13trigger_no\x13One must be true\n  " + MISSING_TECH + "\n  \x13trigger_yes\x13Exists"
    expected = "游戏原文「One must be true」（需要研究基因健康保障、已满足（游戏原文「Exists」））。"
    result = present_native_refusal(source, "zh-CN", labels)
    assert result == {"text": expected, "source": "game", "contains_game_text": True}


def test_bridge_execution_uses_localized_error_without_changing_native_receipt(labels):
    raw = {"error": "native_is_valid_false_unclassified",
           "evidence": {"execution_receipt": {"native_validation": {"native_reason": MISSING_TECH}}}}
    store = SimpleNamespace(executions=lambda *a, **k: [
        {"request_id": "play-fixture", "created_at": "now", "state": "rejected", "result": raw}])
    service = SimpleNamespace(store=store, session_id="world", _desktop_native=False, _lock=RLock(),
                              _rules=SimpleNamespace(package=SimpleNamespace(status="ready"), event_choices=labels),
                              settings=lambda: {"player_language": "zh-CN"})
    bridge = BridgeService(service)
    bridge.require_player = lambda: 0
    row, = bridge.executions()["executions"]
    assert row["error"] == row["native_refusal"]["text"] == "需要研究基因健康保障。"
    assert raw_native_refusal(row["receipt"]) == MISSING_TECH
    assert raw_native_refusal({"error": "native_is_valid_false_unclassified"}) is None
    assert bridge._execution_refusal("failed", raw) == {}
    assert raw["error"] == "native_is_valid_false_unclassified"

