"""The authenticated desktop transport, real SQLite ledger and injected quotes."""

import json
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from apps.platform_backend.__main__ import make_server
from iag.platform.intent_quotes import IntentQuotePreview, NativeMarketPreviewSource
from iag.platform.store import PlatformStore
from iag.platform.tests import test_intent_quotes as preview_tests


@pytest.fixture
def env(tmp_path):
    yield from preview_tests.env.__wrapped__(tmp_path)


@pytest.fixture
def http(env, monkeypatch):
    monkeypatch.setattr(
        "iag.platform.intent_quotes.IntentQuotePreview", lambda service: env.api
    )
    env.service.bridge.service = env.service
    server, token = make_server(env.service)
    thread = Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()

    def call(path="bridge/intent-quotes/0", *, body=None, bearer=token):
        req = Request(
            f"http://127.0.0.1:{server.server_port}/api/platform/{path}",
            headers={
                "Authorization": "Bearer " + bearer,
                "Content-Type": "application/json",
            },
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    yield call
    server.shutdown()
    server.server_close()
    thread.join(2)


def body(frame, **changes):
    return {
        "frame_id": frame["frame_id"],
        "client_message_id": "player-command-1",
        "action_type": "market_buy_resource",
        "resource_key": "alloys",
        "lots": 1,
        "limit": {
            "currency_key": "currency-from-runtime",
            "amount_fixed": "9000002",
            "scale": 100000,
        },
        **changes,
    }


def test_actual_http_price_bound_quote_and_persistent_record_without_submit(http, env):
    status, frame = http()
    assert (
        status == 200 and frame["mode"] == "quote_only" and not frame["write_enabled"]
    )
    status, result = http("bridge/intent-quotes/0/preview", body=body(frame))
    assert status == 200 and result["status"] == "quoted"
    assert result["comparison"]["within_price_bound"] is True
    assert result["quote"]["immediate_debits_fixed"] == {
        "currency-from-runtime": "9000001"
    }
    assert result["quote_count"] == env.source.queries == 1
    assert not result["send_right_reserved"] and result["receipt_stage"] is None
    assert not result["write_enabled"]
    trace = result["intent_id"]
    status, stored = http("bridge/intent-quotes/0/records/" + trace)
    assert status == 200 and stored == result and env.source.queries == 1
    status, repeated = http("bridge/intent-quotes/0/preview", body=body(frame))
    assert status == 200 and repeated == result and env.source.queries == 1
    public = json.dumps(stored)
    for private in (
        "private-token",
        "server_mapping",
        "candidate_id",
        "audit",
        "final_quote",
    ):
        assert private not in public


def test_http_auth_private_scope_invalid_body_missing_bound_and_same_key_conflict(
    http, env
):
    assert http(bearer="invalid")[0] == 401
    assert env.source.captures == env.source.queries == 0
    assert http("bridge/intent-quotes/1")[0] == 400
    assert env.source.captures == 0
    _, frame = http()
    status, failure = http(
        "bridge/intent-quotes/0/preview", body=body(frame, limit=None)
    )
    assert status == 400 and failure["code"] == "missing_decision_bound"
    assert env.source.queries == env.source.ports == 0
    status, failure = http(
        "bridge/intent-quotes/0/preview", body=body(frame, write_enabled=True)
    )
    assert status == 400 and failure["code"] == "invalid_intent"
    assert env.source.queries == 0
    assert http("bridge/intent-quotes/0/preview", body=body(frame))[0] == 200
    status, failure = http("bridge/intent-quotes/0/preview", body=body(frame, lots=2))
    assert status == 409 and failure["code"] == "intent_conflict"
    assert env.source.queries == 1


def test_http_whole_order_seller_floor_and_unknown_full_eligibility(http, env):
    env.source.known = False
    _, frame = http()
    payload = body(
        frame,
        action_type="market_sell_resource",
        limit={
            "currency_key": "currency-from-runtime",
            "amount_fixed": "5300001",
            "scale": 100000,
        },
    )
    status, result = http("bridge/intent-quotes/0/preview", body=payload)
    assert status == 200 and result["status"] == "price_out_of_bounds"
    assert result["quote"]["immediate_credits_fixed"] == {
        "currency-from-runtime": "5300000"
    }
    assert result["comparison"]["within_price_bound"] is False
    assert result["comparison"]["full_eligibility"] is None
    assert result["comparison"]["budget_status"] == "unknown"
    assert env.source.queries == 1 and not result["send_right_reserved"]


def test_no_submit_route_and_stale_timeline_cannot_rebase_original_intent(http, env):
    _, frame = http()
    assert http("bridge/intent-quotes/0/submit", body=body(frame))[0] == 400
    assert env.source.queries == 0
    _, result = http("bridge/intent-quotes/0/preview", body=body(frame))
    env.service.observations.timeline += 1
    status, failure = http("bridge/intent-quotes/0/records/" + result["intent_id"])
    assert status == 400 and failure["code"] == "scope_denied"
    assert env.source.queries == 1


def test_http_extra_debit_currency_is_not_reported_inside_the_player_bound(http, env):
    env.source.quote_changes = {
        "debits_fixed": {"currency-from-runtime": 9000001, "unbounded": 1}
    }
    _, frame = http()
    status, result = http("bridge/intent-quotes/0/preview", body=body(frame))
    assert status == 200
    assert result["comparison"]["within_price_bound"] is False
    assert result["status"] == "price_out_of_bounds"
    assert result["reason"] == "whole_order_debit_currency_unbounded"
    assert env.source.queries == 1 and not result["send_right_reserved"]


def test_saved_frame_index_cannot_pick_another_handles_latest_event(env, monkeypatch):
    # Reproduce a second handle committing between event() and latest_event_id().
    other_store = PlatformStore(env.service.store.path)
    other_service = SimpleNamespace(**vars(env.service))
    other_service.store = other_store
    other_source = preview_tests.Source(other_service)
    other_source.captures = 100
    other_api = IntentQuotePreview(other_service, other_source)
    event = env.service.store.event

    def interleaved_event(session, country, kind, payload):
        event(session, country, kind, payload)
        if kind == "intent_preview_frame":
            assert other_api.view(0)["availability"]["available"]

    monkeypatch.setattr(env.service.store, "event", interleaved_event)
    try:
        view = env.api.view(0)
        assert view["availability"]["available"]
        saved = env.api._frame(0, view["frame_id"])
        assert saved["decision_frame"]["frame_id"] == view["frame_id"]
        assert saved["context"]["decision_id"] == view["frame_id"]
    finally:
        other_store.close()


def test_real_http_default_source_borrows_readonly_windows_wrapper(
    http, env, tmp_path, monkeypatch
):
    native = preview_tests.windows_wrapper_env(env, tmp_path, monkeypatch)
    env.api.source = NativeMarketPreviewSource(env.service)
    status, frame = http()
    assert status == 200 and frame["availability"]["available"]
    assert native.factory.call_count == 1
    preview_tests.assert_wrapper_released(native, env)
    payload = body(
        frame,
        lots=3,
        limit={"currency_key": "trade", "amount_fixed": "50000000", "scale": 100000},
    )
    status, result = http("bridge/intent-quotes/0/preview", body=payload)
    assert status == 200 and result["quote"]["immediate_debits_fixed"] == {
        "trade": "39780001"
    }
    assert result["comparison"]["within_price_bound"] is True
    assert not result["write_enabled"] and not result["send_right_reserved"]
    assert native.factory.call_count == 2
    preview_tests.assert_wrapper_released(native, env)
    assert http("bridge/intent-quotes/0/records/" + result["intent_id"])[1] == result
    assert http("bridge/intent-quotes/0/preview", body=payload)[1] == result
    assert native.factory.call_count == 2
