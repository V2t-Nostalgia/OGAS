"""Live-quote behavior of the automatic review's saved targets.

Covers the new ``SavedTargets`` quote seam: exact native-validated targets
only, price data preserved verbatim (per-lot amounts, exact and rounded
totals), department routing of the general catalog lane, no model-side
pagination, negative quote metadata returned instead of exceptions, and the
pinned ``observe_empire`` data under PLANNING. The window-level integration
test drives the real DecisionWindow with fake read/quote callbacks.
"""
import json
import threading
import time
import uuid
from types import SimpleNamespace

import pytest

from iag.applications import native_discovery
from iag.harness.calendar import GameDate
from iag.platform.automatic_planning import PLANNING, PlanningBatch, SavedTargets
from iag.platform.automatic_turn import CURRENT_TURN
from iag.platform.service import PlatformTools
from iag.platform.tests.test_managed_automatic_turn import (
    MANAGED,
    autosave,
    enable_managed_automatic,
    managed_backend,
    desktop_backend,
    install,
    tick_window,
)

TARGET = {"resource_key": "alloys", "lots": 3}


@pytest.mark.parametrize("saving", [False, True])
def test_status_transport_carries_session_and_current_save_signal(monkeypatch, saving):
    import iag.platform.automatic_turn as turns
    session = {"country_id": 0, "world_identity": 20, "instance_id": 30, "token": "fixture"}
    calls = []
    def status(**kwargs):
        calls.append(kwargs)
        return {"paused": True, "paused_by": "other", "save_in_progress": saving,
                "game_date": "2255.02.01"}
    monkeypatch.setattr(turns, "NativeRuntimeClient", lambda *args, **kwargs: SimpleNamespace(pause_control_status=status))
    outcome, _, value = turns.pause_control("pipe", session, "status")
    assert outcome == "confirmed"
    assert {key: calls[0][key] for key in session} == session
    assert turns.saving_or_month_boundary(value, "2255.02.01") is saving



def batch(observation=None, *, deadline=30):
    return PlanningBatch(uuid.uuid4().hex, "key", "session", MANAGED,
                         observation or {"domains": {}, "snapshot_id": "snap", "timeline": "tl"},
                         None, time.monotonic() + deadline, ("pipe", 1, "2", 20, 30, "t"), ())


def quote_report(target, *, lots=None, instances=None, status="native_valid", **extra):
    parameters = dict(target or TARGET)
    if lots is not None:
        parameters["lots"] = lots
    offer = {"instance_id": "native-offer-1", "parameters": parameters,
             "parameter_sources": {"source": "native_market_quote", "per_lot_amount": 25,
                                   "total_fixed": 39780000, "total_rounded": 397,
                                   "credit_fixed": 39700000, "credit_rounded_down": 397},
             "native_validation": {"is_valid": True, "reason": ""},
             "evidence_tier": "native_valid"}
    return {"schema": "native_action_query.v1", "status": status,
            "instances": [offer] if instances is None else instances,
            **extra}


def test_exact_native_validated_targets_only_and_price_data_preserved():
    calls = []

    def fake_quote(action, target):
        calls.append((action, target))
        # The native runtime validates the whole target including the lot count;
        # a different lot count would be a different offer.
        return quote_report(target)

    view = SavedTargets(batch(), frozenset({"market_buy_resource"}), None, fake_quote, "economy")
    result = view.read("economy_governance__inspect_saved_targets",
                       {"action_type": "market_buy_resource", "target": dict(TARGET)})
    assert calls == [("market_buy_resource", TARGET)]
    offer, = result["instances"]
    assert offer["parameters"] == TARGET
    assert offer["parameters"]["lots"] == 3  # never normalized to the 100-unit default
    quote = offer["current_quote"]
    assert set(quote) == {"parameter_sources", "native_validation", "evidence_tier"}
    # Exact fixed-point totals and their rounded counterparts survive verbatim.
    assert quote["parameter_sources"]["per_lot_amount"] == 25
    assert quote["parameter_sources"]["total_fixed"] == 39780000
    assert quote["parameter_sources"]["total_rounded"] == 397


def test_quote_calls_are_single_exact_targets_without_pagination_arguments():
    calls = []

    def fake_quote(action, target):
        calls.append((action, target))
        return quote_report(target)

    view = SavedTargets(batch(), frozenset({"market_buy_resource"}), None, fake_quote, "economy")
    view.read("economy_governance__inspect_saved_targets",
              {"action_type": "market_buy_resource", "target": dict(TARGET)})
    # One invocation per exact target; the seam's signature carries no
    # offset/page/limit cursor the model could paginate with.
    assert len(calls) == 1
    action, target = calls[0]
    assert target == TARGET and set(target) == {"resource_key", "lots"}


def test_negative_quote_metadata_returned_without_throwing():
    report = {"schema": "native_action_query.v1", "status": "no_valid_offers",
              "reason": "market_price_unavailable", "instances": [],
              "rejected": [{"parameters": TARGET, "reason": "insufficient_energy_credits"}],
              "coverage": {"enumerated": 1, "validated": 0, "matched": 0}}

    view = SavedTargets(batch(), frozenset({"market_buy_resource"}), None,
                        lambda action, target: report, "economy")
    result = view.read("economy_governance__inspect_saved_targets",
                       {"action_type": "market_buy_resource", "target": dict(TARGET)})
    assert result["instances"] == []
    assert result["reason"] == "no_executable_target"
    returned, = result["native_quote_reports"]
    assert returned["status"] == "no_valid_offers"
    assert returned["reason"] == "market_price_unavailable"
    assert returned["rejected"] == report["rejected"]
    assert returned["coverage"] == report["coverage"]


def test_general_lane_catalog_routes_to_the_reviewing_department():
    actions = frozenset({"select_event_option", "start_research"})
    view = SavedTargets(batch(), actions, None, lambda action, target: quote_report(None), "economy")
    catalog = {row["name"]: row for row in view.catalog()}
    general = catalog["event_choices__inspect_saved_targets"]
    assert general["domain"] == "economy"  # routed into the reviewing department
    economy = catalog["economy_governance__inspect_saved_targets"]
    assert economy["domain"] == "economy"
    # The department hint must not relabel other departments' lanes.
    military_view = SavedTargets(batch(), frozenset({"move_fleet"}), None,
                                 lambda action, target: quote_report(None), "economy")
    assert {tool["domain"] for tool in military_view.catalog()} == {"military"}
    # Without a quote seam the target parameter stays hidden.
    plain = SavedTargets(batch(), actions, None, None, "economy")
    for row in plain.catalog():
        assert "target" not in row["parameters"]["properties"]
    # With a quote seam every lane exposes the exact-target argument.
    for row in view.catalog():
        if row["read_only"]:
            assert "target" in row["parameters"]["properties"]


def test_observe_empire_under_planning_returns_pinned_batch_observation_only():
    pinned = {"snapshot_id": "pinned-snapshot", "game_date": "2200.05.01",
              "timeline": "timeline-1",
              "domains": {"economy": {"country": {"stockpile": {"energy": 100}}},
                          "military": {"fleets": []}}}
    view = SavedTargets(batch(pinned), frozenset({"start_research"}), None,
                        lambda action, target: quote_report(None), "economy")

    def explode_visible(country):
        raise AssertionError("live observation must not be consulted under PLANNING")

    service = SimpleNamespace(require_scope=lambda *args: None,
                              _in_diplomacy_dialogue=lambda country: False,
                              visible=explode_visible)
    tools = PlatformTools(service)
    handle = PLANNING.set(view)
    try:
        whole = tools.invoke(session_id="session", country_id=MANAGED,
                             name="observe_empire", arguments={})
        assert whole is pinned or whole == pinned
        assert whole["snapshot_id"] == "pinned-snapshot"
        economy = tools.invoke(session_id="session", country_id=MANAGED,
                               name="observe_empire", arguments={"domain": "economy"})
        assert economy == {"country": {"stockpile": {"energy": 100}}}
        # Unknown domains resolve to empty pinned data, never live data.
        assert tools.invoke(session_id="session", country_id=MANAGED,
                            name="observe_empire", arguments={"domain": "diplomacy"}) == {}
    finally:
        PLANNING.reset(handle)
    # Outside PLANNING the same tool consults the live service as before.
    live = {"snapshot_id": "live-snapshot", "domains": {"economy": {}}}
    service.visible = lambda country: live
    assert tools.invoke(session_id="session", country_id=MANAGED,
                        name="observe_empire", arguments={}) is live


def test_quote_runs_under_real_decision_window_inside_managed_pause(managed_backend, monkeypatch):
    """The full seam: window pause → review → inspect_saved_targets → current quote."""
    mr = managed_backend
    service = mr.service
    enable_managed_automatic(mr, timeout_seconds=120)
    monkeypatch.setattr(service, "rules", lambda: None)

    quote_calls, model_messages = [], []
    entered, release = threading.Event(), threading.Event()

    def capture_quote(service_obj, action_type, **kwargs):
        quote_calls.append({
            "action_type": action_type,
            "kwargs": kwargs,
            "planning": PLANNING.get(),
            "turn": CURRENT_TURN.get(),
            "paused": mr.f.runtime.paused,
        })
        target = kwargs.get("target") or {"area": "physics", "technology_id": "tech_fixture"}
        return {"schema": "native_action_query.v1", "status": "native_valid",
                "instances": [{"instance_id": "q-1", "parameters": dict(target),
                               "parameter_sources": {"source": "fixture"},
                               "native_validation": {"is_valid": True, "reason": ""},
                               "evidence_tier": "native_valid"}]}

    monkeypatch.setattr(native_discovery, "query_native_actions", capture_quote)
    # This desktop fixture has no real adapter package; only the quote transport is replaced.
    monkeypatch.setattr(service.native_ports.adapters["economy_governance"], "service",
                        lambda session_id, country_id: SimpleNamespace(country_id=country_id))
    monkeypatch.setattr(SavedTargets, "targets", lambda self, action: [
        {"area": "physics", "technology_id": "tech_fixture"}])

    tool_name = "economy_governance__inspect_saved_targets"

    def completion(endpoint, messages, **_):
        model_messages.append(messages)
        text = "\n".join(str(row.get("content", "")) for row in messages)
        if "Form a concise department brief" in text:
            return {"content": json.dumps({"domain": "economy", "brief": "Review",
                                           "priorities": [], "constraints": []})}
        reply = next((row for row in reversed(messages)
                      if row["role"] == "tool" and row.get("name") == tool_name), None)
        if reply is None:
            entered.set()
            assert release.wait(15), "test did not release the model"
            return {"tool_calls": [{"id": "saved", "type": "function", "function": {
                "name": tool_name,
                "arguments": json.dumps({"action_type": "start_research"})}}]}
        return {"content": json.dumps({"title": "Empty", "objective": "No action", "tasks": []})}

    monkeypatch.setattr(service, "completion_fn", completion)

    autosave(mr)
    mr.f.runtime.paused = False

    results = {}

    def run():
        results["window"] = tick_window(service)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        assert entered.wait(10), "the review never reached the model"
        assert mr.f.runtime.paused is True, "quote flow must happen inside the pause window"
    finally:
        release.set()
    worker.join(timeout=25)
    assert not worker.is_alive()
    window = results["window"]["window"]
    assert window["phase"] == "resumed"

    assert quote_calls, json.dumps({"window": window, "messages": model_messages}, default=str, indent=2)
    for call in quote_calls:
        assert call["action_type"] == "start_research"
        # exact target, bounded discovery, never a model-driven pagination loop
        assert call["kwargs"].get("limit") == 8
        assert call["kwargs"].get("allow_pause") is False
        # the quote must not see the pinned planning view (it reads live native state)
        assert call["planning"] is None
        # but it still runs inside the window's real decision permit
        assert call["turn"] is not None
        assert call["paused"] is True
    # The quote evidence is persisted on the store for review.
    events = [row for row in service.store.events_after(service.session_id, (MANAGED,))
              if row["kind"] == "automatic_current_quote"]
    assert events, "automatic_current_quote was never recorded"
    assert all(event["payload"]["batch_id"] == window["batch_id"] for event in events)
    assert all(event["payload"]["report"]["status"] == "native_valid" for event in events)
