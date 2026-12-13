"""Injected quote sequences and durable 0/1 Post assertions, never a real game."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event

import pytest

from iag.harness.intent_ledger import IntentConflict, IntentLedger
from iag.harness.storage import HarnessStore
from iag.stellaris.execution.intent_contract import IntentError
from iag.stellaris.execution.intent_execution import IntentExecutor
from iag.stellaris.execution.tests.intent_fixtures import (
    Clock,
    CountingPort,
    market_intent,
)
from iag.stellaris.execution.tests.test_intent_contract import freeze, proposal

EXPIRED = {"status": "refreshable", "reason": "quote_expired", "post_invoked": False}


@pytest.fixture
def ledger(tmp_path):
    return IntentLedger(HarnessStore(tmp_path / "harness.sqlite"))


def run(ledger, intent=None, **options):
    intent = intent or market_intent()
    port = CountingPort(intent, **options)
    result = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    return result, port


@pytest.mark.parametrize(
    "price,status",
    [(12_100_000, "posted_pending_observation"), (12_400_000, "price_out_of_bounds")],
)
@pytest.mark.parametrize("refresh", [False, True])
def test_whole_order_requote_never_changes_original_bound(
    ledger, price, status, refresh
):
    sequence = ([EXPIRED] if refresh else []) + [{"debits_fixed": {"energy": price}}]
    result, port = run(ledger, quotes=sequence)
    accepted = status == "posted_pending_observation"
    assert result["status"] == status
    assert result["quote_count"] == port.quote_calls == (2 if refresh else 1)
    assert port.submit_calls == port.posts == int(accepted)
    assert result["send_right_reserved"] is accepted
    assert bool(result["reservations"]) is accepted
    assert port.closes == 1
    if accepted:
        assert result["conditions"]["bounds"]["max_debits"] == {"energy": 12_300_000}
        assert result["final_quote"]["server_mapping"]["candidate_id"]


@pytest.mark.parametrize(
    "actual,status",
    [(8_899_999, "price_out_of_bounds"), (8_900_000, "posted_pending_observation")],
)
def test_seller_compares_actual_credited_floor_not_pretruncation_price(
    ledger, actual, status
):
    intent = market_intent(action="market_sell_resource")
    result, port = run(
        ledger,
        intent,
        quotes=[
            {
                "credits_fixed": {"energy": actual},
                "evidence": {
                    "witness_id": "seller",
                    "exact_pretruncation_fixed": 8_999_999,
                },
            }
        ],
    )
    accepted = status == "posted_pending_observation"
    assert result["status"] == status
    assert result["quote_count"] == port.quote_calls == 1
    assert port.submit_calls == port.posts == int(accepted)
    assert bool(result["reservations"]) is accepted


@pytest.mark.parametrize(
    "change",
    [
        {"debits_fixed": {"trade": 12_100_000}},
        {
            "amount": {
                "lots": 3,
                "quantity_fixed": 3_000_000,
                "quantity_per_lot_fixed": 1_000_000,
                "scale": 100_000,
                "unit": "minerals",
            }
        },
        {"money_scale": 1_000},
        {"cost_status": "unknown", "debits_fixed": None},
        {"targets": [{"kind": "resource", "id": "minerals", "generation": 99}]},
    ],
)
def test_changed_currency_quantity_generation_or_missing_price_never_submits(
    ledger, change
):
    result, port = run(ledger, quotes=[change])
    assert result["status"] == "quote_unavailable"
    assert result["quote_count"] == port.quote_calls == 1
    assert port.submit_calls == port.posts == 0
    assert result["reservations"] == {} and not result["send_right_reserved"]


@pytest.mark.parametrize(
    "sequence,expected",
    [
        ([EXPIRED, EXPIRED], 2),
        ([{"status": "refreshable", "reason": "quote_expired"}], 1),
    ],
)
def test_limit_or_unproved_refresh_never_buys_another_window(
    ledger, sequence, expected
):
    intent = market_intent()
    result, port = run(ledger, intent, quotes=sequence)
    status = "quote_refresh_exhausted" if expected == 2 else "quote_unavailable"
    assert result["status"] == status
    assert result["quote_count"] == port.quote_calls == expected
    again = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert again["status"] == status and port.quote_calls == expected
    assert port.submit_calls == port.posts == 0 and result["reservations"] == {}


@pytest.mark.parametrize(
    "where", ["quote", "check", "reserved_check", "after_reserve_right"]
)
def test_monotonic_deadline_discards_late_result_and_never_posts(
    ledger, where, monkeypatch
):
    clock = Clock()

    def late(q):
        clock.now = 2.01
        return {}

    options = {"clock": clock}
    if where == "quote":
        options["quotes"] = [late]
    if where in {"check", "reserved_check"}:
        options["checks"] = ([None] if where == "reserved_check" else []) + [late]
    if where == "after_reserve_right":
        original = ledger.reserve_dispatch

        def reserve(*args):
            result = original(*args)
            clock.now = 2.01
            return result

        monkeypatch.setattr(ledger, "reserve_dispatch", reserve)
    result, port = run(ledger, **options)
    assert result["status"] == "quote_refresh_exhausted"
    assert result["quote_count"] == port.quote_calls == 1
    assert port.submit_calls == port.posts == 0 and result["reservations"] == {}


@pytest.mark.parametrize(
    "status",
    [
        "scope_denied",
        "multiplayer_locked",
        "build_unqualified",
        "target_gone",
        "ownership_changed",
        "route_invalid",
        "existing_order_conflict",
        "window_unavailable",
    ],
)
def test_current_gate_or_target_denial_is_terminal_without_refresh(ledger, status):
    result, port = run(ledger, quotes=[{"status": status, "reason": status}])
    assert result["status"] == result["reason"] == status
    assert result["quote_count"] == port.quote_calls == 1
    assert port.submit_calls == port.posts == 0 and result["reservations"] == {}


@pytest.mark.parametrize(
    "final,status,posts",
    [
        ("price_changed", "price_out_of_bounds", 0),
        ("revoked", "scope_denied", 0),
        ("lost_reply", "dispatch_unknown", 1),
    ],
)
def test_one_conditional_call_consumes_right_even_if_zero_post_or_reply_lost(
    ledger, final, status, posts
):
    intent = market_intent()
    result, port = run(ledger, intent, final=final)
    assert result["status"] == status and result["send_right_reserved"]
    assert result["quote_count"] == port.quote_calls == 1
    assert port.submit_calls == 1 and port.posts == posts
    assert bool(result["reservations"]) is bool(posts)
    repeated = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert repeated["status"] == status and port.submit_calls == 1


@pytest.mark.parametrize(
    "phase",
    [
        "claimed_before_window",
        "before_quote",
        "budget_reserved_before_dispatch",
        "send_right_persisted_before_submit",
        "submit_returned_before_finish",
    ],
)
def test_crash_recovery_never_requotes_or_resends_after_send_boundary(ledger, phase):
    intent = market_intent()
    port = CountingPort(intent)

    def crash(point):
        if phase == point:
            raise SystemExit("injected process crash")

    with pytest.raises(SystemExit):
        IntentExecutor(ledger, port, monotonic=port.clock, fault=crash).execute(intent)
    before = (port.quote_calls, port.submit_calls, port.posts)
    ledger.recover_inflight()
    result = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    after_boundary = phase in {
        "send_right_persisted_before_submit",
        "submit_returned_before_finish",
    }
    assert result["status"] == (
        "dispatch_unknown" if after_boundary else "window_unavailable"
    )
    assert (port.quote_calls, port.submit_calls, port.posts) == before
    assert bool(result["reservations"]) is after_boundary


def test_shared_budget_prevents_two_intents_from_spending_same_balance(ledger):
    first, a = run(
        ledger,
        market_intent(key="a"),
        quotes=[{"balances_fixed": {"energy": 20_000_000}}],
    )
    second, b = run(
        ledger,
        market_intent(key="b"),
        quotes=[{"balances_fixed": {"energy": 20_000_000}}],
    )
    assert first["status"] == "posted_pending_observation"
    assert second["status"] == "budget_exceeded" and second["reservations"] == {}
    assert (a.quote_calls, a.submit_calls, a.posts) == (1, 1, 1)
    assert (b.quote_calls, b.submit_calls, b.posts) == (1, 0, 0)


def test_two_independent_identical_trades_have_different_frozen_request_ids(ledger):
    one, a = run(ledger, market_intent(key="a"))
    two, b = run(ledger, market_intent(key="b"))
    assert one["request_id"] != two["request_id"]
    assert (a.quote_calls, a.submit_calls, a.posts) == (1, 1, 1)
    assert (b.quote_calls, b.submit_calls, b.posts) == (1, 1, 1)
    assert one["reservations"] == two["reservations"] == {"energy": 12_100_000}


def test_concurrent_same_intent_call_is_one_execution_and_conflicting_text_is_rejected(
    ledger,
):
    intent = market_intent()
    entered, release = Event(), Event()

    def blocked(q):
        entered.set()
        assert release.wait(5)
        return {}

    port = CountingPort(intent, quotes=[blocked])
    engine = IntentExecutor(ledger, port, monotonic=port.clock)
    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(engine.execute, intent)
        assert entered.wait(5)
        try:
            repeat = pool.submit(engine.execute, intent).result(timeout=5)
            assert repeat["state"] == "quoting" and not repeat["send_right_reserved"]
            changed = market_intent(bounds={"max_debits": {"energy": 13_000_000}})
            with pytest.raises(IntentConflict):
                engine.execute(changed)
        finally:
            release.set()
        result = future.result(timeout=5)
    assert result["status"] == "posted_pending_observation"
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 1, 1)


@pytest.mark.parametrize(
    "change,status",
    [
        ({"game_day": "2201.02.01"}, "intent_expired"),
        ({"game_day": "2201.01.29"}, "scope_denied"),
        ({"scope_binding": {"timeline_id": 1}}, "scope_denied"),
        ({"build_id": "other"}, "build_unqualified"),
    ],
)
def test_expiry_readback_and_scope_change_fail_before_first_quote(
    ledger, change, status
):
    intent = market_intent()
    port = CountingPort(intent)
    port.window.update(change)
    result = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert result["status"] == status
    assert (port.quote_calls, port.submit_calls, port.posts) == (0, 0, 0)
    assert result["reservations"] == {}


def test_preview_shows_current_quote_and_comparisons_without_budget_or_send_right(
    ledger,
):
    result, port = run(ledger, write_enabled=False, quotes=[{"balances_fixed": None}])
    assert result["status"] == "quoted" and result["mode"] == "quote_only"
    assert result["evidence"]["comparison"]["ok"]
    assert result["evidence"]["quote"]["debits_fixed"] == {"energy": 12_100_000}
    assert not result["send_right_reserved"] and result["reservations"] == {}
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 0, 0)


def test_already_moving_requires_exact_current_order_proof_and_never_submits(ledger):
    intent = freeze(proposal("move_fleet"))
    result, port = run(
        ledger,
        intent,
        quotes=[
            {
                "status": "already_in_effect",
                "reason": "already_en_route",
                "evidence": {
                    "source": "native_runtime",
                    "witness_id": "order-0",
                    "current_order": {
                        "state": "moving",
                        "targets": intent.to_dict()["targets"],
                        "amount": intent.to_dict()["amount"],
                    },
                },
            }
        ],
    )
    assert result["status"] == "already_in_effect"
    assert result["quote_count"] == port.quote_calls == 1
    assert port.submit_calls == port.posts == 0 and result["reservations"] == {}


def test_revoked_at_window_open_is_zero_quotes_zero_send_calls(ledger):
    intent = market_intent()
    port = CountingPort(intent)

    def denied(_):
        raise IntentError("scope_denied", "action_grant_revoked")

    port.open = denied
    result = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert (port.quote_calls, port.submit_calls, port.posts) == (0, 0, 0)
    assert (
        result["status"] == "scope_denied"
        and result["reason"] == "action_grant_revoked"
    )
    assert result["reservations"] == {}


def test_readonly_exception_is_audited_and_cannot_become_a_retry(ledger):
    intent = market_intent()
    result, port = run(ledger, intent, quotes=[OSError("injected read failure")])
    assert result["status"] == "quote_unavailable"
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 0, 0)
    responses = [row for row in result["audit"] if row["event"] == "quote_result"]
    assert responses and "readonly_quote_exception" in str(responses)
    assert result["reservations"] == {}
    IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert port.quote_calls == 1


def test_unknown_current_balance_is_not_zero_or_old_save_spending(ledger):
    result, port = run(ledger, quotes=[{"balances_fixed": None}])
    assert (
        result["status"] == "quote_unavailable"
        and result["reason"] == "current_budget_unknown"
    )
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 0, 0)
    assert result["reservations"] == {}


def test_target_disappears_during_one_allowed_refresh(ledger):
    result, port = run(
        ledger,
        quotes=[
            EXPIRED,
            {"status": "target_gone", "reason": "fleet_generation_missing"},
        ],
    )
    assert result["status"] == "target_gone"
    assert (port.quote_calls, port.submit_calls, port.posts) == (2, 0, 0)
    assert result["reservations"] == {}


@pytest.mark.parametrize("detail", ["quote_replaced", "target_generation_changed"])
def test_atomic_condition_refusal_zero_post_is_not_requoted_even_when_recoverable(
    ledger, detail
):
    def changed(_):
        return {"status": "quote_unavailable", "reason": detail, "post_invoked": False}

    intent = market_intent()
    result, port = run(ledger, intent, final=changed)
    assert result["status"] == "quote_unavailable" and result["reason"] == detail
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 1, 0)
    assert result["send_right_reserved"] and result["reservations"] == {}
    IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert port.submit_calls == 1 and port.quote_calls == 1


def test_release_exception_after_post_is_unknown_and_keeps_original_claim(ledger):
    intent = market_intent()
    port = CountingPort(intent)

    def broken(_):
        raise RuntimeError("injected window release failure")

    port.close = broken
    result = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert result["status"] == "dispatch_unknown"
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 1, 1)
    assert result["reservations"] and result["send_right_reserved"]
    closed = CountingPort(intent, write_enabled=False)
    result = IntentExecutor(ledger, closed, monotonic=closed.clock).execute(intent)
    assert (
        result["status"] == "dispatch_unknown"
        and result["mode"] == "conditional_execution"
    )
    assert (closed.quote_calls, closed.submit_calls, closed.posts) == (0, 0, 0)


def final_existing_order(intent):
    value = intent.to_dict()
    return {
        "status": "already_in_effect",
        "reason": "already_en_route",
        "post_invoked": False,
        "evidence": {
            "request_id": intent.request_id,
            "source": "native_runtime",
            "witness_id": "final-order-0",
            "current_order": {
                "state": "moving",
                "targets": value["targets"],
                "amount": value["amount"],
            },
        },
    }


def test_final_already_in_effect_is_neutral_releases_floor_and_never_reopens(ledger):
    # W6-CORE-01: a held 90M floor wrongly blocked an independent 12.1M buy
    # against 100M current stock after Native had explicitly proved zero Post.
    value = proposal("move_fleet")
    value["bounds"] = {"minimum_stocks": {"energy": 90_000_000}}
    intent = freeze(value)
    result, port = run(ledger, intent, final=lambda _: final_existing_order(intent))
    repeated = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert result["status"] == repeated["status"] == "already_in_effect"
    assert (
        result["reason"] == "already_en_route"
        and result["receipt"]["phase"] == "response"
    )
    assert result["send_right_reserved"] and result["reservations"] == {}
    with ledger.store.connect() as db:
        assert (
            db.execute("SELECT COUNT(*) FROM execution_intent_reservations").fetchone()[
                0
            ]
            == 0
        )
    assert result["evidence"]["post_invoked"] is False
    assert result["request_id"] == result["evidence"]["request_id"] == intent.request_id
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 1, 0)
    reopened = IntentLedger(HarnessStore(ledger.store.path))
    reopened.recover_inflight()
    again, fresh_port = run(reopened, intent)
    assert again["status"] == "already_in_effect" and again["send_right_reserved"]
    assert (fresh_port.quote_calls, fresh_port.submit_calls, fresh_port.posts) == (
        0,
        0,
        0,
    )
    trade, other = run(reopened, market_intent(key="independent-after-zero-post"))
    assert trade["status"] == "posted_pending_observation"
    assert (other.quote_calls, other.submit_calls, other.posts) == (1, 1, 1)


@pytest.mark.parametrize(
    "mutation",
    [
        "post_missing",
        "post_true",
        "wrong_reason",
        "no_evidence",
        "no_order",
        "no_witness",
        "wrong_source",
        "wrong_request",
        "missing_request",
        "wrong_target",
        "missing_generation",
        "wrong_generation",
        "wrong_owner",
        "bool_id",
        "different_quantity",
        "different_unit",
        "idle_order",
        "market_action",
    ],
)
def test_incomplete_or_mismatched_final_existing_order_remains_unknown(
    ledger, mutation
):
    intent = (
        market_intent()
        if mutation == "market_action"
        else freeze(proposal("move_fleet"))
    )
    reply = final_existing_order(intent)
    if mutation == "post_missing":
        reply.pop("post_invoked")
    elif mutation == "post_true":
        reply["post_invoked"] = True
    elif mutation == "wrong_reason":
        reply["reason"] = "different_order"
    elif mutation == "no_evidence":
        reply["evidence"] = {}
    elif mutation == "no_order":
        reply["evidence"].pop("current_order")
    elif mutation == "no_witness":
        reply["evidence"].pop("witness_id")
    elif mutation == "wrong_source":
        reply["evidence"]["source"] = "save"
    elif mutation == "wrong_request":
        reply["evidence"]["request_id"] = "unrelated-request"
    elif mutation == "missing_request":
        reply["evidence"].pop("request_id")
    elif mutation == "wrong_target":
        reply["evidence"]["current_order"]["targets"][1]["id"] += 1
    elif mutation == "missing_generation":
        reply["evidence"]["current_order"]["targets"][0].pop("generation")
    elif mutation == "wrong_generation":
        reply["evidence"]["current_order"]["targets"][0]["generation"] += 1
    elif mutation == "wrong_owner":
        reply["evidence"]["current_order"]["targets"][0]["owner_country_id"] += 1
    elif mutation == "bool_id":
        reply["evidence"]["current_order"]["targets"][1]["id"] = False
    elif mutation == "different_quantity":
        reply["evidence"]["current_order"]["amount"]["quantity_fixed"] += 1
    elif mutation == "different_unit":
        reply["evidence"]["current_order"]["amount"]["unit"] = "ships"
    elif mutation == "idle_order":
        reply["evidence"]["current_order"]["state"] = "idle"
    result, port = run(ledger, intent, final=lambda _: deepcopy(reply))
    repeated = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert result["status"] == repeated["status"] == "dispatch_unknown"
    assert result["reason"] == "submit_result_not_attributable"
    assert result["send_right_reserved"]
    assert result["reservations"] == (
        {"energy": 12_100_000} if mutation == "market_action" else {}
    )
    # Moves reserve even a zero-cost row until a definitive outcome. Markets
    # have actual monetary reservations, so retain those too.
    with ledger.store.connect() as db:
        assert (
            db.execute("SELECT COUNT(*) FROM execution_intent_reservations").fetchone()[
                0
            ]
            == 1
        )
    assert (port.quote_calls, port.submit_calls, port.posts) == (1, 1, 0)
