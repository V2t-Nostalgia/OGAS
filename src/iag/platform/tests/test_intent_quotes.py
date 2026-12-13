"""Offline preview facade and concrete Native composition; no runtime evidence."""

import json
import threading
import time
from copy import deepcopy
from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest

from iag.harness.intent_ledger import IntentConflict, IntentLedger
from iag.harness.storage import HarnessStore
from iag.platform.intent_quotes import IntentQuotePreview
from iag.platform.store import PlatformStore
from iag.stellaris.execution.intent_contract import IntentError, freeze_intent
from iag.stellaris.execution.intent_ports import ProductionClosedPort, ReadOnlyQuote


class Source:
    def __init__(self, service):
        self.service = service
        self.captures = self.queries = self.ports = self.closes = 0
        self.price = 9000001
        self.credit = 5300000
        self.known = True
        self.generation_known = True
        self.currency = "currency-from-runtime"
        self.quote_changes = {}
        self.frame_changes = {}

    def capture(self, country):
        self.captures += 1
        frame_id = f"server-frame-{self.captures}"
        context = {
            "campaign_id": self.service.session_id,
            "timeline_id": self.service.observations.timeline,
            "actor_country_id": country,
            "controller_country_id": country,
            "scope_id": "qualified-scope",
            "scope_generation": 3,
            "department": "economy",
            "application_id": "economy_governance",
            "decision_id": frame_id,
            "plan_id": None,
            "task_id": frame_id,
            "source_kind": "player_explicit",
            "source_id": frame_id,
            "decision_game_day": "2260.01.02",
            "build_id": "fixture-build",
            "sdk_fingerprint": "fixture-sdk",
        }
        value = {
            "context": context,
            "decision_frame": {
                "frame_id": frame_id,
                "sha256": "a" * 64,
                "game_day": "2260.01.02",
                "quotes": [],
            },
            "resources": [
                {
                    "key": "alloys",
                    "generation": 6,
                    "quantity_per_lot_fixed": 2500000,
                    "quantity_source": "rules",
                    "currency_key": None,
                }
            ],
        }
        for key, changes in self.frame_changes.items():
            value[key].update(changes)
        return value

    def port(self, intent, country):
        self.ports += 1
        value = intent.to_dict()
        window = {
            "window_id": "readonly-window",
            "game_day": "2260.01.02",
            "deadline_monotonic": time.monotonic() + 2,
            "scope_binding": deepcopy(value["origin"]),
            "build_id": "fixture-build",
            "sdk_fingerprint": "fixture-sdk",
            "permit_id": "already-held-permit",
        }

        def quote_current(value, window, **kwargs):
            self.queries += 1
            if hasattr(self, "on_quote"):
                self.on_quote()
            buy = value["action_type"] == "market_buy_resource"
            debits = (
                {self.currency: self.price}
                if buy
                else {"alloys": value["amount"]["quantity_fixed"]}
            )
            credits = (
                {"alloys": value["amount"]["quantity_fixed"]}
                if buy
                else {self.currency: self.credit}
            )
            quote = {
                "quote_id": "readonly-quote",
                "execution_frame_id": "native-frame",
                "window_id": window["window_id"],
                "game_day": window["game_day"],
                "build_id": window["build_id"],
                "sdk_fingerprint": window["sdk_fingerprint"],
                "source": "fixture-current-native",
                "observed_at": "2026-12-09T12:00:00Z",
                "action_type": value["action_type"],
                "semantic_fingerprint": value["semantic_fingerprint"],
                "targets": deepcopy(value["targets"]),
                "amount": deepcopy(value["amount"]),
                "money_scale": 100000,
                "debits_fixed": debits,
                "credits_fixed": credits,
                "monthly_upkeep_fixed": {} if self.known else None,
                "balances_fixed": {self.currency: 10**25} if self.known else None,
                "cost_status": "current_engine" if self.known else "unknown",
                "evidence": {
                    "witness_id": "native-fixture-witness",
                    "token": "private-token",
                    "price_native_fixed": debits,
                    "price_proceeds_exact_native_fixed": {
                        self.currency: self.credit + 99999
                    },
                    **(
                        {"price_proceeds_credit_native_fixed": credits}
                        if not buy
                        else {}
                    ),
                },
            }
            if not self.generation_known:
                quote["targets"][0]["generation"] = None
            quote.update(deepcopy(self.quote_changes))
            return ReadOnlyQuote(
                quote, {"PreparedAction": "private-action", "token": "private-token"}
            )

        def closed(_):
            self.closes += 1

        return ProductionClosedPort(
            open_window=lambda _: window,
            quote_current=quote_current,
            check_current=lambda _, __, q: {"status": "quoted", "quote": q},
            close_window=closed,
        )


@pytest.fixture
def env(tmp_path):
    store = PlatformStore(tmp_path / "platform.sqlite3")
    harness = S(store=HarnessStore(tmp_path / "existing-harness.sqlite3"))
    service = S(
        store=store,
        session_id="campaign",
        observations=S(timeline=4),
        harness=lambda _: harness,
    )
    service.bridge = S(
        guard_private=Mock(
            side_effect=lambda c: (
                None
                if c == 0
                else (_ for _ in ()).throw(PermissionError("private country"))
            )
        )
    )
    service.require_scope = Mock()
    for key in (
        "submit",
        "pause",
        "resume",
        "save_empire_config",
        "capture_save",
        "claim",
    ):
        setattr(
            service,
            key,
            Mock(side_effect=AssertionError(key + " must never be called")),
        )
    source = Source(service)
    api = IntentQuotePreview(service, source)
    yield S(service=service, source=source, api=api, harness=harness)
    for key in (
        "submit",
        "pause",
        "resume",
        "save_empire_config",
        "capture_save",
        "claim",
    ):
        getattr(service, key).assert_not_called()
    store.close()


def body(frame, **changes):
    value = {
        "frame_id": frame["frame_id"],
        "client_message_id": "message-one",
        "action_type": "market_buy_resource",
        "resource_key": "alloys",
        "lots": 3,
        "limit": {
            "currency_key": "currency-from-runtime",
            "amount_fixed": "10000000",
            "scale": 100000,
        },
    }
    value.update(changes)
    return value


def test_view_persists_frame_as_existing_event_and_crops_source(env):
    view = env.api.view(0)
    assert view["availability"]["available"] is True
    assert view["resources"][0] == {
        "key": "alloys",
        "generation": 6,
        "quantity_per_lot_fixed": "2500000",
        "quantity_source": "rules",
        "currency_key": None,
    }
    assert view["write_enabled"] is False
    rows = env.service.store.events_after("campaign", (0,))
    frame = rows[-1]["payload"]
    assert frame["context"]["timeline_id"] == 4
    assert "context" not in view
    assert "decision_frame" not in view
    assert rows[-1]["kind"] == "intent_preview_frame"
    # A new Python facade reads exactly the existing persisted frame.
    api = IntentQuotePreview(env.service, env.source)
    result = api.preview(0, body(view))
    assert result["status"] == "quoted"


@pytest.mark.parametrize(
    "change",
    [
        {"origin": {}},
        {"source": {}},
        {"context": {}},
        {"proof": "enabled"},
        {"write_enabled": True},
        {"server_mapping": {}},
        {"grants": ["*"]},
        {"lots": True},
        {"lots": 0},
        {"lots": -1},
        {"lots": "3"},
        {"lots": 3.0},
        {"resource_key": ""},
        {"client_message_id": None},
        {"action_type": "move_fleet"},
        {"action_type": []},
    ],
)
def test_malformed_and_spoofed_body_zero_query_scoped_audit(env, change):
    frame = env.api.view(0)
    with pytest.raises(IntentError):
        env.api.preview(0, body(frame, **change))
    assert env.source.queries == env.source.ports == 0
    audit = env.service.store.events_after("campaign", (0,))[-1]["payload"]
    assert audit["frame_id"] == frame["frame_id"]
    if change.get("client_message_id", "message-one") is not None:
        assert audit["source_key"]
    assert "origin" not in audit


@pytest.mark.parametrize(
    "amount", [1, True, 1.0, "01", "-1", "+1", "1e5", "1.0", " 1", "", "NaN", None]
)
def test_only_canonical_decimal_strings_accepted(env, amount):
    frame = env.api.view(0)
    request = body(frame)
    request["limit"]["amount_fixed"] = amount
    with pytest.raises(IntentError, match="decimal_string_required"):
        env.api.preview(0, request)
    assert env.source.queries == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"currency_key": ""},
        {"currency_key": None},
        {"currency_key": True},
        {"scale": True},
        {"scale": 100000.0},
        {"scale": 100},
        {"write_enabled": True},
    ],
)
def test_limit_currency_scale_and_fields_are_strict(env, changes):
    request = body(env.api.view(0))
    request["limit"].update(changes)
    with pytest.raises(IntentError):
        env.api.preview(0, request)
    assert env.source.queries == env.source.ports == 0


@pytest.mark.parametrize("payload", [None, [], {}, {"lots": 1}])
def test_missing_shape_is_audited(env, payload):
    with pytest.raises(IntentError):
        env.api.preview(0, payload)
    assert env.source.queries == env.source.captures == 0
    assert (
        env.service.store.events_after("campaign", (0,))[-1]["kind"]
        == "intent_preview_rejected"
    )


def test_missing_bound_never_queries_for_reference(env):
    frame = env.api.view(0)
    with pytest.raises(IntentError, match="missing_decision_bound"):
        env.api.preview(0, body(frame, limit=None))
    assert env.source.queries == env.source.ports == 0
    assert (
        env.service.store.events_after("campaign", (0,))[-1]["payload"]["reason"]
        == "missing_decision_bound"
    )


@pytest.mark.parametrize(
    "price,within,status",
    [
        (9000001, True, "quoted"),
        (10000000, True, "quoted"),
        (10000001, False, "price_out_of_bounds"),
    ],
)
def test_whole_order_current_price_comparison(env, price, within, status):
    env.source.price = price
    result = env.api.preview(0, body(env.api.view(0)))
    assert result["status"] == status
    assert result["comparison"]["within_price_bound"] is within
    assert result["quote"]["immediate_debits_fixed"] == {
        "currency-from-runtime": str(price)
    }
    assert result["quote_count"] == 1
    assert result["send_right_reserved"] is False
    assert result["receipt_stage"] is None
    assert env.source.closes == 1


@pytest.mark.parametrize("price,within", [(9000001, True), (10000001, False)])
def test_known_price_remains_visible_with_unknown_eligibility(env, price, within):
    env.source.known = env.source.generation_known = False
    env.source.price = price
    result = env.api.preview(0, body(env.api.view(0)))
    assert result["comparison"]["within_price_bound"] is within
    assert result["comparison"]["full_eligibility"] is None
    assert result["comparison"]["budget_status"] == "unknown"
    assert result["quote"]["immediate_debits_fixed"] == {
        "currency-from-runtime": str(price)
    }
    assert result["quote"]["monthly_upkeep_fixed"] is None
    assert result["quote"]["cost_status"] == "unknown"


def test_unknown_price_is_not_zero(env):
    env.source.known = False
    env.source.quote_changes = {
        "debits_fixed": None,
        "credits_fixed": None,
        "evidence": {"witness_id": "unknown"},
    }
    result = env.api.preview(0, body(env.api.view(0)))
    assert result["comparison"]["within_price_bound"] is None
    assert result["comparison"]["checks"][0]["actual_fixed"] is None
    assert result["quote"]["immediate_debits_fixed"] is None


def test_known_immediate_debit_is_independent_of_unknown_credit(env):
    env.source.known = False
    env.source.quote_changes = {"credits_fixed": None}
    result = env.api.preview(0, body(env.api.view(0)))
    assert result["quote"]["immediate_price_status"] == "current_engine"
    assert result["comparison"]["within_price_bound"] is True
    assert result["comparison"]["full_eligibility"] is None


def test_only_witnessed_matching_reference_can_supply_default_bound(env):
    capture = env.source.capture

    def witnessed(country):
        frame = capture(country)
        request = body({"frame_id": frame["decision_frame"]["frame_id"]})
        intent = freeze_intent(
            env.api._proposal(request, frame["resources"][0]),
            context=frame["context"],
            decision_frame=frame["decision_frame"],
        )
        port = env.source.port(intent, country)
        window = port.open(intent.to_dict())
        quote = port.quote(
            intent.to_dict(),
            window,
            attempt_id="presented",
            deadline=time.monotonic() + 2,
        )["quote"]
        port.close(window)
        quote["execution_frame_id"] = frame["decision_frame"]["frame_id"]
        quote["evidence"]["frame_sha256"] = frame["decision_frame"]["sha256"]
        frame["decision_frame"]["quotes"] = [quote]
        return frame

    env.source.capture = witnessed
    frame = env.api.view(0)
    before = env.source.queries
    result = env.api.preview(0, body(frame, limit=None))
    assert result["bounds"]["max_debits"] == {
        env.source.currency: str(env.source.price)
    }
    assert result["comparison"]["within_price_bound"] is True
    assert env.source.queries == before + 1
    internal = IntentLedger(env.harness.store).get(result["intent_id"])
    assert internal["intent"]["bound_source"] == "decision_quote"


def test_large_integer_and_actual_seller_credit(env):
    env.source.credit = 900719925474099312345
    env.source.known = False
    frame = env.api.view(0)
    request = body(
        frame,
        action_type="market_sell_resource",
        limit={
            "currency_key": env.source.currency,
            "amount_fixed": str(env.source.credit + 1),
            "scale": 100000,
        },
    )
    result = env.api.preview(0, request)
    assert result["comparison"]["within_price_bound"] is False
    assert result["comparison"]["checks"][0]["actual_fixed"] == str(env.source.credit)
    assert result["quote"]["immediate_credits_fixed"][env.source.currency] == str(
        env.source.credit
    )
    internal = IntentLedger(env.harness.store).get(result["intent_id"])
    assert type(internal["intent"]["bounds"]["min_credits"][env.source.currency]) is int


def test_seller_never_uses_exact_pretruncation_when_credit_unknown(env):
    env.source.known = False
    env.source.quote_changes = {
        "credits_fixed": None,
        "evidence": {
            "witness_id": "w",
            "price_proceeds_exact_native_fixed": {env.source.currency: 999999999999},
            "price_proceeds_credit_native_fixed": None,
        },
    }
    result = env.api.preview(
        0, body(env.api.view(0), action_type="market_sell_resource")
    )
    assert result["comparison"]["within_price_bound"] is None
    assert result["quote"]["immediate_credits_fixed"] is None


def test_same_message_id_returns_original_and_record_never_requotes(env):
    request = body(env.api.view(0))
    first = env.api.preview(0, request)
    env.source.price = 1
    assert env.api.preview(0, request) == first
    assert env.api.record(0, first["intent_id"]) == first
    assert (
        IntentQuotePreview(env.service, env.source).record(0, first["intent_id"])
        == first
    )
    assert env.source.queries == env.source.ports == env.source.captures == 1


def test_concurrent_duplicate_observes_same_record_with_one_query(env):
    from concurrent.futures import ThreadPoolExecutor

    started, release = threading.Event(), threading.Event()

    def quote_wait():
        started.set()
        assert release.wait(1)

    env.source.on_quote = quote_wait
    request = body(env.api.view(0))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(env.api.preview, 0, request)
        assert started.wait(1)
        duplicate = pool.submit(env.api.preview, 0, request).result(timeout=1)
        release.set()
        original = first.result(timeout=2)
    assert duplicate["intent_id"] == original["intent_id"]
    assert env.api.record(0, original["intent_id"]) == original
    assert env.source.queries == env.source.ports == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"lots": 4},
        {"resource_key": "minerals"},
        {
            "limit": {
                "currency_key": "currency-from-runtime",
                "amount_fixed": "10000001",
                "scale": 100000,
            }
        },
    ],
)
def test_same_key_changed_semantics_conflicts(env, changes):
    request = body(env.api.view(0))
    env.api.preview(0, request)
    with pytest.raises(IntentConflict):
        env.api.preview(0, {**request, **changes})
    assert env.source.queries == 1


def test_two_independent_equal_orders_have_distinct_identity(env):
    request = body(env.api.view(0))
    first = env.api.preview(0, request)
    second = env.api.preview(0, {**request, "client_message_id": "message-two"})
    assert first["intent_id"] != second["intent_id"]
    assert first["target"] == second["target"]
    assert env.source.queries == 2


def test_refresh_cannot_rebind_original_message(env):
    first_frame = env.api.view(0)
    env.api.preview(0, body(first_frame))
    next_frame = env.api.view(0)
    with pytest.raises(IntentConflict):
        env.api.preview(0, body(next_frame))
    assert env.source.queries == 1


def test_stale_timeline_refuses_read_and_preview_but_preserves_original_audit(env):
    request = body(env.api.view(0))
    first = env.api.preview(0, request)
    env.service.observations.timeline += 1
    for operation in (
        lambda: env.api.record(0, first["intent_id"]),
        lambda: env.api.preview(0, request),
    ):
        with pytest.raises(IntentError, match="timeline_changed"):
            operation()
    assert env.source.queries == 1
    audit = env.service.store.events_after("campaign", (0,))[-1]["payload"]
    assert audit["frame_id"] == request["frame_id"]


def test_old_session_records_cannot_be_read(env):
    result = env.api.preview(0, body(env.api.view(0)))
    env.service.session_id = "new-session"
    with pytest.raises(IntentError, match="record_not_found"):
        env.api.record(0, result["intent_id"])
    assert env.source.queries == 1


def test_private_country_is_guarded_on_all_entrypoints(env):
    for operation in (
        lambda: env.api.view(1),
        lambda: env.api.preview(1, {}),
        lambda: env.api.record(1, "id"),
    ):
        with pytest.raises(PermissionError):
            operation()
    assert env.source.captures == env.source.queries == 0


def test_public_projection_has_no_internal_mappings_or_tokens(env):
    result = env.api.preview(0, body(env.api.view(0)))
    wire = json.dumps(result)
    for private in (
        "private-token",
        "private-action",
        "server_mapping",
        "PreparedAction",
        "owner_token",
        "audit",
        "semantic_fingerprint",
    ):
        assert private not in wire
    internal = IntentLedger(env.harness.store).get(result["intent_id"])
    assert "private-token" in json.dumps(internal)
    assert result["mode"] == "quote_only" and result["write_enabled"] is False
    assert not internal["reservations"]


@pytest.mark.parametrize(
    "changes",
    [
        {"context": {"decision_game_day": ""}},
        {"decision_frame": {"game_day": "2260.99.99"}},
        {"context": {"timeline_id": None}},
    ],
)
def test_missing_trusted_date_or_timeline_produces_unavailable_not_fake_frame(
    env, changes
):
    env.source.frame_changes = changes
    result = env.api.view(0)
    assert result["availability"]["available"] is False
    assert result["frame_id"] is result["decision_game_day"] is None
    assert result["resources"] == []


def test_bad_python_port_cannot_enable_production_writes(env):
    env.source.port = lambda *_: S(write_enabled=True)
    result = env.api.preview(0, body(env.api.view(0)))
    assert result["status"] == "build_unqualified"
    assert result["reason"] == "production_closed_port_required"
    assert result["quote_count"] == 0
    assert result["write_enabled"] is False


def test_default_source_is_concrete_and_does_not_fallback(env):
    env.service.native_ports = S(lock=threading.RLock(), owner=lambda *_: None)
    result = IntentQuotePreview(env.service).view(0)
    assert result["availability"] == {
        "available": False,
        "status": "quote_unavailable",
        "reason": "native_market_owner_unavailable",
    }
    assert env.source.captures == 0


def native_env(env, tmp_path):
    # Reuse existing synthetic NativePlay client fixture, never a live process.
    from iag.stellaris.execution.tests.test_intent_market import case

    fixture = case(tmp_path)
    fixture.port.close(fixture.window)
    play, state = fixture.service, fixture.state
    env.service.session_id = play.campaign_id
    env.service.observations.timeline = 1
    env.service.native_ports = S(
        lock=threading.RLock(),
        owner=lambda *_: play.authority.application_id,
        adapters={play.authority.application_id: S(service=lambda *_: play)},
    )
    env.service.gate = S(status=lambda: S(sticky_locked=False), held=lambda: None)
    env.service.rules = lambda: S(
        package=S(status="ready"),
        saved_department_actions=S(
            market_counter_definitions={
                "alloys": {
                    "units_per_lot": 25,
                    "resource_counter_ordinal": 0,
                    "resource_rule_source": "fixture:1",
                }
            }
        ),
    )
    env.service.execution_config = lambda _: {
        "execution_authorized": True,
        "allowed_actions": ["*"],
    }
    permit = S(
        open=lambda: True,
        pause_state=lambda: {"paused": True},
        deadline=time.monotonic() + 60,
        batches={
            "batch": S(
                id="batch",
                session_id=play.campaign_id,
                country=0,
                observation={"timeline": 1},
            )
        },
    )
    env.service.automatic_turn = S(external_permit=permit)
    return play, state


def test_concrete_default_native_composition_keeps_current_price_without_runtime_generation(
    env, tmp_path
):
    play, _state = native_env(env, tmp_path)
    api = IntentQuotePreview(env.service)
    view = api.view(0)
    assert view["availability"]["available"] is True
    request = body(
        view,
        limit={"currency_key": "trade", "amount_fixed": "50000000", "scale": 100000},
    )
    result = api.preview(0, request)
    assert result["quote"]["immediate_debits_fixed"] == {"trade": "39780001"}
    assert result["comparison"]["within_price_bound"] is True
    assert result["comparison"]["full_eligibility"] is None
    assert result["comparison"]["budget_status"] == "unknown"
    play.provider._operator.pause.assert_not_called()
    play.provider._operator.resume.assert_not_called()
    play.provider._operator.close.assert_not_called()
    play.provider.operator_factory.assert_not_called()
    play.execute_instance.assert_not_called()
    play.broker.execute.assert_not_called()


def test_concrete_source_checks_permit_before_constructing_operator(env, tmp_path):
    play, _state = native_env(env, tmp_path)
    play.provider._operator = None
    env.service.automatic_turn.external_permit = None
    view = IntentQuotePreview(env.service).view(0)
    assert view["availability"]["reason"] == "existing_decision_permit_required"
    play.provider.operator_factory.assert_not_called()


def test_concrete_missing_same_day_snapshot_precise_reason_and_zero_quote(
    env, tmp_path
):
    play, _state = native_env(env, tmp_path)
    api = IntentQuotePreview(env.service)
    view = api.view(0)
    play.department_snapshot_source = lambda _: None
    result = api.preview(
        0,
        body(
            view,
            limit={
                "currency_key": "trade",
                "amount_fixed": "50000000",
                "scale": 100000,
            },
        ),
    )
    assert (
        result["reason"]
        == "same_date_same_country_supported_department_snapshot_required"
    )
    assert result["quote_count"] == 0
    play.client.validate_constraint_candidate.assert_not_called()
    # Borrow failure releases the serialization lock for the next caller.
    acquired = []

    def other_thread():
        with env.service.native_ports.lock:
            acquired.append(True)

    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join(1)
    assert acquired == [True]


def test_concrete_existing_permit_missing_zero_native_validation(env, tmp_path):
    play, _state = native_env(env, tmp_path)
    api = IntentQuotePreview(env.service)
    view = api.view(0)
    env.service.automatic_turn.external_permit = None
    result = api.preview(0, body(view))
    assert result["reason"] == "existing_decision_permit_required"
    assert result["quote_count"] == 0
    play.client.validate_constraint_candidate.assert_not_called()


@pytest.mark.parametrize(
    "fail_at,status", [(3, "quote_unavailable"), (6, "scope_denied")]
)
def test_native_failure_after_borrow_returns_serialization_without_closing_host_operator(
    env, tmp_path, fail_at, status
):
    play, state = native_env(env, tmp_path)
    api = IntentQuotePreview(env.service)
    view = api.view(0)
    count = 0

    def changed_status():
        nonlocal count
        count += 1
        if count == fail_at:
            raise RuntimeError("injected Native read failure")
        return deepcopy(state.frame)

    operator = play.provider._operator
    operator.status = changed_status
    result = api.preview(0, body(view))
    assert result["status"] == status
    acquired = []

    def lock_again():
        with env.service.native_ports.lock:
            acquired.append(True)

    thread = threading.Thread(target=lock_again, daemon=True)
    thread.start()
    thread.join(1)
    assert acquired == [True]
    operator.close.assert_not_called()
    operator.pause.assert_not_called()
    operator.resume.assert_not_called()


@pytest.mark.parametrize(
    "variant", ["different_frames", "different_bodies", "same_body"]
)
def test_separate_platform_handles_bind_one_message_atomically(
    env, monkeypatch, variant
):
    from concurrent.futures import ThreadPoolExecutor

    second_store = PlatformStore(env.service.store.path)
    second_service = S(**vars(env.service))
    second_service.store = second_store
    second_source = Source(second_service)
    second_source.captures = 100
    second_api = IntentQuotePreview(second_service, second_source)
    first_frame = env.api.view(0)
    other_frame = second_api.view(0) if variant == "different_frames" else first_frame
    first_body = body(first_frame, client_message_id="race-key")
    other_body = body(
        other_frame,
        client_message_id="race-key",
        lots=4 if variant == "different_bodies" else 3,
    )
    barrier = threading.Barrier(2)
    proposal = IntentQuotePreview._proposal

    def simultaneous_proposal(payload, resource):
        if payload["client_message_id"] == "race-key":
            barrier.wait(timeout=3)
        return proposal(payload, resource)

    monkeypatch.setattr(
        IntentQuotePreview, "_proposal", staticmethod(simultaneous_proposal)
    )

    def invoke(api, payload):
        try:
            return api.preview(0, payload)
        except IntentConflict:
            return "conflict"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(invoke, env.api, first_body)
            second = pool.submit(invoke, second_api, other_body)
            results = [first.result(timeout=6), second.result(timeout=6)]
        if variant == "same_body":
            assert results[0]["intent_id"] == results[1]["intent_id"]
        else:
            assert results.count("conflict") == 1, results
        with env.harness.store.connect() as db:
            assert (
                db.execute("SELECT COUNT(*) FROM execution_intents").fetchone()[0] == 1
            )
        assert env.source.queries + second_source.queries == 1
    finally:
        second_store.close()


def windows_wrapper_env(env, tmp_path, monkeypatch):
    """Actual WindowsPlayOperator/current_session_status with a synthetic client."""
    from iag.stellaris.execution.native_windows import WindowsPlayOperator

    play, state = native_env(env, tmp_path)
    provider = play.provider
    provider._operator = None
    provider.context["token"] = "synthetic-readonly-session"
    catalog = play.client.describe_recovered_commands.return_value
    catalog.process_id = provider.context["pid"]
    play.client.session_identity.side_effect = lambda **_: {
        "world_identity": provider.context["world_identity"],
        "process_id": provider.context["pid"],
        "country_id": 0,
        "game_date": state.frame["game_date"],
    }

    def status_only(**arguments):
        assert arguments["operation"] == "status", (
            "only existing session status is permitted"
        )
        return S(outcome=S(value="confirmed"), target_echo=json.dumps(state.frame))

    play.client.research_session.side_effect = status_only
    provider.operator_factory = Mock(wraps=WindowsPlayOperator)
    forbidden = Mock(
        side_effect=AssertionError("operator control must never be called")
    )
    monkeypatch.setattr(WindowsPlayOperator, "pause", forbidden)
    monkeypatch.setattr(WindowsPlayOperator, "resume", forbidden)
    closed = []

    def local_close(operator):
        assert provider._operator is not operator, (
            "unbind before disposing the owned wrapper"
        )
        closed.append(operator)

    monkeypatch.setattr(WindowsPlayOperator, "close", local_close)
    return S(
        play=play,
        state=state,
        provider=provider,
        factory=provider.operator_factory,
        controls=forbidden,
        closed=closed,
    )


def assert_wrapper_released(native, env):
    assert native.provider._operator is None
    assert native.controls.call_count == 0
    assert len(native.closed) == native.factory.call_count
    assert all(
        c.kwargs["operation"] == "status"
        for c in native.play.client.research_session.call_args_list
    )
    native.play.execute_instance.assert_not_called()
    native.play.broker.execute.assert_not_called()
    # Probe both serialization scopes from a different thread.
    released = []

    def acquire_again():
        with env.service.native_ports.lock, native.provider.invocation_lock:
            released.append(True)

    thread = threading.Thread(target=acquire_again, daemon=True)
    thread.start()
    thread.join(2)
    assert released == [True]


def test_http_shape_without_operator_uses_actual_windows_factory_for_capture_and_preview(
    env, tmp_path, monkeypatch
):
    native = windows_wrapper_env(env, tmp_path, monkeypatch)
    api = IntentQuotePreview(env.service)
    assert native.provider._operator is None
    view = api.view(0)
    assert view["availability"]["available"] is True
    assert native.factory.call_count == 1
    assert_wrapper_released(native, env)
    result = api.preview(
        0,
        body(
            view,
            limit={
                "currency_key": "trade",
                "amount_fixed": "50000000",
                "scale": 100000,
            },
        ),
    )
    assert result["quote"]["immediate_debits_fixed"] == {"trade": "39780001"}
    assert result["comparison"]["within_price_bound"] is True
    assert result["write_enabled"] is result["send_right_reserved"] is False
    assert native.factory.call_count == 2
    assert_wrapper_released(native, env)
    assert api.record(0, result["intent_id"]) == result
    assert native.factory.call_count == 2


def test_owned_binding_spans_quote_and_check_then_returns_both_locks(
    env, tmp_path, monkeypatch
):
    from iag.stellaris.execution.intent_contract import load_intent
    from iag.stellaris.execution.native_windows import WindowsPlayOperator

    native = windows_wrapper_env(env, tmp_path, monkeypatch)
    api = IntentQuotePreview(env.service)
    result = api.preview(
        0,
        body(
            api.view(0),
            limit={
                "currency_key": "trade",
                "amount_fixed": "50000000",
                "scale": 100000,
            },
        ),
    )
    intent = load_intent(
        IntentLedger(env.harness.store).get(result["intent_id"])["intent"]
    )
    port = api.source.port(intent, 0)
    window = port.open(intent.to_dict())
    operator = native.provider._operator
    assert isinstance(operator, WindowsPlayOperator)
    try:
        quote = port.quote(
            intent.to_dict(),
            window,
            attempt_id="direct-readonly-check",
            deadline=time.monotonic() + 2,
        )
        assert quote["status"] == "quoted"
        assert native.provider._operator is operator
        assert (
            port.check(intent.to_dict(), window, quote["quote"])["status"] == "quoted"
        )
        assert native.provider._operator is operator
        assert operator not in native.closed
        assert port.submit_if({})["post_invoked"] is False
    finally:
        port.close(window)
    assert_wrapper_released(native, env)


@pytest.mark.parametrize(
    "condition,reason",
    [
        ("missing", "existing_decision_permit_required"),
        ("expired", "existing_decision_permit_expired"),
        ("unpaused", "existing_permit_pause_unavailable"),
        ("wrong_actor", "existing_permit_actor_or_timeline_changed"),
    ],
)
def test_bad_permit_does_not_construct_windows_wrapper(
    env, tmp_path, monkeypatch, condition, reason
):
    native = windows_wrapper_env(env, tmp_path, monkeypatch)
    permit = env.service.automatic_turn.external_permit
    if condition == "missing":
        env.service.automatic_turn.external_permit = None
    elif condition == "expired":
        permit.open = lambda: False
    elif condition == "unpaused":
        permit.pause_state = lambda: {"paused": False}
    else:
        permit.batches["batch"].country = 1
    view = IntentQuotePreview(env.service).view(0)
    assert view["availability"]["reason"] == reason
    assert view["frame_id"] is None
    native.factory.assert_not_called()
    assert_wrapper_released(native, env)


@pytest.mark.parametrize(
    "failure", ["capture_header", "quote", "permit_changed", "snapshot"]
)
def test_owned_wrapper_exception_and_denial_cleanup(
    env, tmp_path, monkeypatch, failure
):
    native = windows_wrapper_env(env, tmp_path, monkeypatch)
    api = IntentQuotePreview(env.service)
    if failure == "capture_header":
        native.play.client.inspect_campaign_identity.side_effect = RuntimeError(
            "injected header failure"
        )
        result = api.view(0)
        assert result["availability"]["available"] is False
    else:
        view = api.view(0)
        if failure == "quote":
            native.play.client.validate_constraint_candidate.side_effect = RuntimeError(
                "injected readonly quote failure"
            )
        elif failure == "snapshot":
            native.play.department_snapshot_source = lambda _: None
        else:

            def expired_during_factory(*args, **kwargs):
                from iag.stellaris.execution.native_windows import WindowsPlayOperator

                operator = WindowsPlayOperator(*args, **kwargs)
                env.service.automatic_turn.external_permit = None
                return operator

            native.factory.side_effect = expired_during_factory
        result = api.preview(
            0,
            body(
                view,
                limit={
                    "currency_key": "trade",
                    "amount_fixed": "50000000",
                    "scale": 100000,
                },
            ),
        )
        assert result["quote"] is None
    assert_wrapper_released(native, env)


def test_existing_operator_is_reused_and_never_disposed(env, tmp_path, monkeypatch):
    native = windows_wrapper_env(env, tmp_path, monkeypatch)
    from iag.stellaris.execution.native_windows import WindowsPlayOperator

    existing = WindowsPlayOperator(
        native.play.client,
        native.provider.context,
        native.provider.sdk,
        native.provider.output / "host-existing-wrapper",
    )
    api = IntentQuotePreview(env.service)
    with native.provider.using_operator(existing):
        view = api.view(0)
        assert native.provider._operator is existing
        result = api.preview(
            0,
            body(
                view,
                limit={
                    "currency_key": "trade",
                    "amount_fixed": "50000000",
                    "scale": 100000,
                },
            ),
        )
        assert result["quote"]["immediate_debits_fixed"] == {"trade": "39780001"}
        assert native.provider._operator is existing
    native.factory.assert_not_called()
    assert native.closed == []
    assert_wrapper_released(native, env)
