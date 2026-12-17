from types import SimpleNamespace

import pytest

from iag.platform.automatic_turn import _owns_pause
from iag.platform.bridge_player_events import player_event_cards
from iag.platform.player_event_windows import exact_event_choice, paired_event_state, prepare_event_window
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_desktop_execution import desktop_backend, grant, launch, signed_in
from iag.platform.tests.test_launch import install
from iag.stellaris.execution.event_product import classify_event
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS


def pause(*, paused=True, owned=True, events=True, truncated=False):
    ids = [{"open_event_id": 17, "event_key": "colony.5", "opened_date": "2200.01.01"}] if events else []
    return {"schema": "ogas.pause_control.v1", "paused": paused,
            "paused_by": "ogas" if owned and paused else "other" if paused else "none",
            "ogas_pause_owned": owned and paused, "game_date": "2200.01.02",
            "open_events": {"country_id": 0, "epoch": 7, "process_start_ticks": "37",
                            "events": ids, "truncated": truncated}}


def option(index, key, allowed=True):
    return {"option_index": index, "option_key": "colony.5.option." + key, "allowed": allowed}


def option_wire(*choices):
    return {"schema": "ogas.player_events.v1", "country_id": 0, "truncated": False, "events": [
        {"open_event_id": 17, "event_key": "colony.5", "scope": {"type": "planet", "id": 3}, "chain_key": None,
         "options_truncated": False, "options": list(choices)}]}


def choices():
    fields = {
        0: ("safe", []), 1: ("hidden", []), 4: ("uncertain", ["unknown_effect"]),
        7: ("ban", ["major_irreversible_effect"]),
    }
    effect_lines = {0: ["获得50 矿物。"], 1: [], 4: ["效果未知。"], 7: ["脚本包含杀害或净化人口的动作。"]}
    return SimpleNamespace(
        event=lambda *_: {"event_type": "planet_event", "effective_ast_sha256": "ast",
                          "rule_load_fingerprint": "playset",
                          "options": [{"definition_ordinal": n, "text_keys": [key], "effects": []}
                                      for n, (key, _) in fields.items()]},
        event_presentation=lambda *_: {"title": "紧急会议", "body": "定居者要求听证。", "body_status": "localized",
                                      "options": {n: {"effect_lines": effect_lines[n],
                                                      "effect_audit": [], "hold_reasons": reasons}
                                                  for n, (_, reasons) in fields.items()}},
        event_text=lambda key, _: {"safe": "举行听证", "uncertain": "接受建议", "ban": "驱逐定居者"}.get(key),
    )


def test_open_event_is_quoted_during_running_play_and_rechecked_in_next_ogas_window():
    wire = option_wire(option(0, "safe"), option(1, "hidden", False), option(4, "uncertain"), option(7, "ban"))
    args = {"rules": choices(), "locale": "zh-CN", "country": 0, "categories": ["colony"], "role": "economy"}

    running = pause(paused=False)
    report, offers = prepare_event_window(paired_event_state(running, wire, running), **args)
    assert {target["option_index"] for target, _ in offers} == {0, 4}
    shown, = player_event_cards(None, None, "zh-CN", live=report)["items"]
    assert shown["body"] == "定居者要求听证。"
    assert shown["title"] == "紧急会议"
    assert [row["definition_ordinal"] for row in shown["options"]] == [0, 4, 7]
    assert shown["options"][1]["hold_messages"] == ["效果未知，留给你决定。"]
    assert shown["options"][2]["effect_lines"] == ["脚本包含杀害或净化人口的动作。"]
    assert shown["options"][2]["hold_messages"] == ["这项选择有重大且不可逆的后果，留给你决定。"]

    held = pause()
    merged = paired_event_state(held, wire, held)
    _, offers = prepare_event_window(merged, **args)
    assert {target["option_index"] for target, _ in offers} == {0, 4}
    quote = next(row for row in offers if row[0]["option_index"] == 0)
    assert quote[0] == {"open_event_id": 17, "option_index": 0}
    assert exact_event_choice(merged, **args, quoted=quote) == quote
    for invalid in ({"categories": []}, {"role": "military"}):
        with pytest.raises(SessionWriteDenied):
            exact_event_choice(merged, **{**args, **invalid}, quoted=quote)
    with pytest.raises(SessionWriteDenied):
        exact_event_choice({**held, "open_events": {**wire, "events": []}}, **args, quoted=quote)
    with pytest.raises(ValueError, match="window changed"):
        paired_event_state(held, wire, pause(events=False))

    external = pause(owned=False)
    assert not _owns_pause(external)
    assert _owns_pause(held)
    assert prepare_event_window(paired_event_state(external, wire, external), **args)[1] == offers


def test_option_revalidation_rejects_partial_wrong_actor_or_changed_rule():
    wire = option_wire(option(0, "safe"))
    state = pause()
    args = {"rules": choices(), "locale": "zh-CN", "country": 0, "categories": ["colony"], "role": "economy"}
    combined = paired_event_state(state, wire, state)
    original, = prepare_event_window(combined, **args)[1]

    with pytest.raises(ValueError, match="scoped actor"):
        prepare_event_window({**combined, "open_events": {**wire, "country_id": 5}}, **args)
    assert prepare_event_window({**combined, "open_events": {**wire, "truncated": True}}, **args)[1] == []

    replacement = choices()
    base = replacement.event
    replacement.event = lambda *_: {**base(), "effective_ast_sha256": "different-options"}
    with pytest.raises(SessionWriteDenied):
        exact_event_choice(combined, **{**args, "rules": replacement}, quoted=original)


def test_runtime_projection_preserves_three_event_states_and_the_native_reason():
    reason = "§RNot enough Alloys§!\nRequires 500.00"
    wire = option_wire({**option(1, "hidden", False), "visible": False},
                       {**option(0, "safe", False), "visible": True, "reason_text": reason,
                        "reason_code": "player_event_option_not_allowed_by_game"},
                       {**option(4, "uncertain"), "visible": True})
    state = {**pause(), "open_events": wire}
    args = {"rules": choices(), "locale": "en", "country": 0, "categories": ["colony"], "role": "economy"}
    report, offers = prepare_event_window(state, **args)
    card, = player_event_cards(None, None, "en", live=report)["items"]
    assert [(row["definition_ordinal"], row["available"]) for row in card["options"]] == [(0, False), (4, True)]
    assert card["options"][0]["reason_text"] == reason
    assert [row[0]["option_index"] for row in offers] == [4]
    wire["events"][0]["country_id"] = 8
    report, offers = prepare_event_window(state, **args)
    assert report["events"] == [] and not offers


def test_category_grants_are_default_off_scoped_and_separate_from_action_grants(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    default = f.call("status")["session"]["desktop_execution"]
    assert default["player_event_selection_supported"] is False
    assert len(default["player_event_categories"]) == 7
    assert all(row["granted"] is row["default"] is False for row in default["player_event_categories"])
    grant(f, scope, "select_event_option", status=400)
    update = {**scope, "event_category": "colony", "enabled": True}
    current = f.call("bridge/execution-grants", update)
    assert [row["category"] for row in current["player_event_categories"] if row["granted"]] == ["colony"]
    assert current["granted_actions"] == [] and not f.runtime.posts
    f.call("bridge/execution-grants", {**update, "country_id": 1}, status=403)
    f.call("bridge/execution-grants", {**scope, "action_type": None, "enabled": False})
    assert not any(row["granted"] for row in f.call("status")["session"]["desktop_execution"]["player_event_categories"])
    assert classify_event("anomaly_failure.1", "planet_event").department == "economy"
    assert classify_event("first_contact_critters.1", "first_contact_event").department == "diplomacy"
    assert PRODUCT_ACTIONS["select_event_option"].command == "select_player_event_option"



def test_bridge_overview_queries_bound_player_and_builds_live_cards(desktop_backend, monkeypatch):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    assert f.runtime.binds
    replies = []

    def status(**request):
        replies.append(("status", request))
        return pause()

    def events(**request):
        replies.append(("options", request))
        return option_wire(option(0, "safe"), option(1, "hidden", False), option(7, "ban"))

    monkeypatch.setattr(f.runtime, "pause_control_status", status)
    monkeypatch.setattr(f.runtime, "player_events", events, raising=False)
    monkeypatch.setattr(f.service, "_rules", SimpleNamespace(
        package=SimpleNamespace(status="ready", game_version="4.6.0"), event_choices=choices(), close=lambda: None))
    result = f.call("bridge/overview?locale=zh-CN")["player_events"]
    assert [name for name, _ in replies] == ["status", "options", "status"]
    assert all(req["country_id"] == scope["country_id"] and req["token"] == f.runtime.binds[0]
               for _, req in replies)
    event, = [item for item in result["items"] if item["source"] == "runtime"]
    assert event["body"] == "定居者要求听证。"
    assert event["date"] == "2200.01.02"
    assert [item["definition_ordinal"] for item in event["options"]] == [0, 7]
    assert event["options"][0]["hold_reasons"] == ["category_not_granted"]
    assert event["options"][1]["hold_reasons"] == ["category_not_granted", "major_irreversible_effect"]
    assert not f.runtime.posts

def test_irreversible_grant_is_separate_local_and_included_in_revoke_all(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    assert f.call("status")["session"]["desktop_execution"]["player_event_irreversible"] == {
        "granted": False, "default": False}
    update = {**scope, "event_irreversible": True, "enabled": True}
    f.call("bridge/execution-grants", {**update, "event_category": "colony"}, status=400)
    f.call("bridge/execution-grants", {**update, "country_id": 1}, status=403)
    view = f.call("bridge/execution-grants", update)
    assert view["player_event_irreversible"] == {"granted": True, "default": False}
    assert not any(row["granted"] for row in view["player_event_categories"])
    view = f.call("bridge/execution-grants", {**scope, "action_type": None, "enabled": False})
    assert view["player_event_irreversible"] == {"granted": False, "default": False}
    assert not f.runtime.posts


def test_saved_dated_tutorial_event_remains_visible_without_a_live_selector():
    from iag.platform.bridge_player_events import player_event_cards
    from iag.stellaris.state.player_events import project_player_events
    from iag.stellaris.state.state_index import WorldStateIndex

    state = """country=
{
0={}
}
player_event={
    id=2 event="tutorial.15" date="2205.02.09"
    scope={type=country id=0 from={type=planet id=3}} country=0
}
"""
    saved = project_player_events(WorldStateIndex(state), 0, "2204.05.01")
    row, = saved["other_player_event_records"]["rows"]
    assert row["awaiting_player"] is None
    report = player_event_cards(saved, None, "en", live={"events": [], "truncated": False})
    card, = report["items"]
    assert (card["event_key"], card["date"], card["status"]) == ("tutorial.15", "2205.02.09", "readiness_unknown")
    assert card["from_scope"] == {"type": "planet", "id": 3}
    assert card["availability_notice"] and "open_event_id" not in card
