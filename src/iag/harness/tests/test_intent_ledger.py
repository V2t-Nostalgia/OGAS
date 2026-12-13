"""Real SQLite tests; no game, Native, model or instance dependencies."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest

from iag.harness.intent_ledger import IntentConflict, IntentLedger, IntentLedgerError
from iag.harness.storage import HarnessStore, utc_now


def intent(key="a", *, scope="actor-0", department="economy"):
    return {
        "intent_id": f"intent-{key}",
        "request_id": f"request-{key}",
        "logical_key": f"source-{key}",
        "scope_key": scope,
        "fingerprint": f"fingerprint-{key}",
        "semantic_fingerprint": "buy-minerals-1",
        "origin": {
            "timeline_id": "timeline-1",
            "campaign_id": "campaign-1",
            "department": department,
            "decision_game_day": "2201.01.01",
        },
        "action_type": "market_buy_resource",
        "action_version": 1,
        "targets": [{"kind": "resource", "id": "minerals", "generation": 0}],
        "amount": {
            "lots": 1,
            "quantity_fixed": 1000000,
            "quantity_per_lot_fixed": 1000000,
            "scale": 100000,
            "unit": "minerals",
        },
        "bounds": {"max_debits": {"energy": 8000000}},
    }


def quote():
    return {
        "quote_id": "q-1",
        "game_day": "2201.01.02",
        "window_id": "w-1",
        "candidate": {"native_offer_id": "offer-original"},
        "debits_fixed": {"energy": 6000000},
    }


def conditions(data):
    return {
        "intent_id": data["intent_id"],
        "request_id": data["request_id"],
        "bounds": data["bounds"],
        "quote_id": "q-1",
        "window_id": "w-1",
    }


def proof(data, *, save=False):
    result = {
        "source": "save" if save else "runtime",
        "request_id": data["request_id"],
        "timeline_id": "timeline-1",
        "effect": {
            key: copy.deepcopy(data[key])
            for key in ("action_type", "semantic_fingerprint", "targets", "amount")
        },
    }
    result["after_game_day" if save else "observed_game_day"] = "2201.01.03"
    if save:
        result["save_sha256"] = "ab" * 32
        result["save_captured_at"] = utc_now()
    return result


@pytest.fixture
def store():
    # Python 3.13 on this managed Windows host makes mode=0700 pytest temp
    # directories unreadable. Ordinary mkdir uses inherited workspace ACLs.
    root = Path(os.environ.get("W7_LEDGER_TEST_ROOT", tempfile.gettempdir()))
    directory = root / ("intent-ledger-" + uuid.uuid4().hex)
    directory.mkdir(parents=True)
    return HarnessStore(directory / "harness.sqlite")


@pytest.fixture
def ledger(store):
    return IntentLedger(store)


def claimed(ledger, key="a", *, department="economy", scope="actor-0"):
    data = intent(key, scope=scope, department=department)
    ledger.register(data)
    assert ledger.claim(data["intent_id"], key)
    return data


def dispatched(ledger):
    data = claimed(ledger)
    assert ledger.begin_quote(data["intent_id"], "a", "attempt-1", 1.0) == 1
    ledger.record_quote(data["intent_id"], "a", "attempt-1", {"quote": quote()})
    assert ledger.reserve_budget(
        data["intent_id"], "a", {"energy": 6000000}, {"energy": 9000000}
    )
    assert ledger.reserve_dispatch(data["intent_id"], "a", quote(), conditions(data))
    return data


def test_registration_immutable_duplicate_and_fresh_copy(ledger):
    data = intent()
    assert ledger.register(data)["created"] is True
    data["amount"]["lots"] = 900
    duplicate = ledger.register(intent())
    assert duplicate["created"] is False
    assert duplicate["record"]["intent"]["amount"]["lots"] == 1
    duplicate["record"]["intent"]["origin"]["department"] = "edited"
    assert ledger.get("intent-a")["intent"] == intent()
    assert len(ledger.get("intent-a")["audit"]) == 1


def test_changed_payload_with_incorrectly_reused_fingerprint_conflicts(ledger):
    ledger.register(intent())
    changed = intent()
    changed["amount"]["lots"] = 2
    with pytest.raises(IntentConflict):
        ledger.register(changed)


@pytest.mark.parametrize("collision", ["intent_id", "request_id", "logical_key", "all"])
def test_collisions_never_overwrite(ledger, collision):
    original = intent()
    ledger.register(original)
    changed = intent("b")
    if collision == "all":
        changed = copy.deepcopy(original)
        changed["fingerprint"] = "changed"
    else:
        changed[collision] = original[collision]
    changed["amount"]["lots"] = 2
    with pytest.raises(IntentConflict):
        ledger.register(changed)
    assert ledger.get("intent-a")["intent"] == original


def test_independent_equal_trades_and_scope_namespace(ledger):
    one, two = intent(), intent("b")
    assert one["semantic_fingerprint"] == two["semantic_fingerprint"]
    ledger.register(one)
    ledger.register(two)
    other = intent("c", scope="other")
    other["logical_key"] = one["logical_key"]
    assert ledger.register(other)["created"]


def test_concurrent_duplicate_registration_claim_and_dispatch(store):
    IntentLedger(store)
    barrier = threading.Barrier(8)

    def worker(index):
        local = IntentLedger(HarnessStore(store.path))
        barrier.wait(timeout=10)
        registered = local.register(intent())
        token = f"worker-{index}"
        won = local.claim("intent-a", token)
        sent = False
        if won:
            local.begin_quote("intent-a", token, "q-start", 1)
            sent = local.reserve_dispatch(
                "intent-a", token, quote(), conditions(intent())
            )
        return registered["created"], won, sent

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(8)))
    assert tuple(map(sum, zip(*results))) == (1, 1, 1)
    record = IntentLedger(store).get("intent-a")
    assert record["quote_count"] == 1
    assert sum(row["event"] == "send_right_reserved" for row in record["audit"]) == 1


def test_owner_enforced_and_two_quote_limit_persisted(ledger, store):
    claimed(ledger)
    with pytest.raises(IntentLedgerError, match="owner_token"):
        ledger.begin_quote("intent-a", "intruder", "first", 1)
    assert ledger.begin_quote("intent-a", "a", "first", 1) == 1
    with pytest.raises(IntentLedgerError, match="already started"):
        ledger.begin_quote("intent-a", "a", "first", 1)
    reopened = IntentLedger(HarnessStore(store.path))
    assert reopened.begin_quote("intent-a", "a", "second", 2) == 2
    with pytest.raises(IntentLedgerError, match="quote_refresh_exhausted"):
        reopened.begin_quote("intent-a", "a", "third", 3)
    assert reopened.get("intent-a")["quote_count"] == 2


def test_no_lock_held_while_quote_io_waits(ledger, store):
    claimed(ledger)
    ledger.begin_quote("intent-a", "a", "first", 1)
    claimed(ledger, "b")
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(
            IntentLedger(HarnessStore(store.path)).reserve_budget,
            "intent-b",
            "b",
            {"energy": 2},
            {"energy": 3},
        )
        assert result.result(timeout=3)
    ledger.record_quote("intent-a", "a", "first", {"exception": "timed out"})
    assert (
        ledger.get("intent-a")["audit"][-1]["payload"]["result"]["exception"]
        == "timed out"
    )


@pytest.mark.parametrize("bad", [-1, 1.0, True, False, "1", None])
@pytest.mark.parametrize("field", ["requirements", "balances", "minimum_stocks"])
def test_fixed_integer_validation_no_coercion(ledger, bad, field):
    claimed(ledger)
    kwargs = {
        "requirements": {"energy": 1},
        "balances": {"energy": 3},
        "minimum_stocks": {"energy": 0},
    }
    kwargs[field] = {"energy": bad}
    with pytest.raises(ValueError, match="nonnegative integer"):
        ledger.reserve_budget("intent-a", "a", **kwargs)
    assert ledger.get("intent-a")["reservations"] == {}


def test_budget_missing_balances_floor_replace_and_failure_release(ledger):
    claimed(ledger)
    assert not ledger.reserve_budget("intent-a", "a", {"energy": 1}, None)
    assert not ledger.reserve_budget("intent-a", "a", {}, None)
    assert not ledger.reserve_budget("intent-a", "a", {"energy": 1}, {})
    assert not ledger.reserve_budget("intent-a", "a", {}, {}, {"minerals": 1})
    assert ledger.reserve_budget(
        "intent-a", "a", {"energy": 7}, {"energy": 10}, {"energy": 3}
    )
    assert ledger.reserve_budget(
        "intent-a", "a", {"energy": 6}, {"energy": 10}, {"energy": 4}
    )
    assert ledger.get("intent-a")["reservations"] == {"energy": 6}
    assert not ledger.reserve_budget(
        "intent-a", "a", {"energy": 7}, {"energy": 10}, {"energy": 4}
    )
    assert ledger.get("intent-a")["reservations"] == {}


def test_other_reservations_floors_and_multi_currency(ledger):
    claimed(ledger)
    claimed(ledger, "b", department="military")
    assert ledger.reserve_budget(
        "intent-a", "a", {"energy": 6}, {"energy": 10}, {"energy": 3}
    )
    assert not ledger.reserve_budget("intent-b", "b", {"energy": 2}, {"energy": 10})
    assert ledger.reserve_budget(
        "intent-b", "b", {"energy": 1, "minerals": 2}, {"energy": 10, "minerals": 2}
    )
    ledger.release_budget("intent-a", "a")
    assert ledger.get("intent-a")["reservations"] == {}


def test_budget_competition_separate_stores_and_departments(ledger, store):
    claimed(ledger)
    claimed(ledger, "b", department="military")
    barrier = threading.Barrier(2)

    def reserve(key):
        local = IntentLedger(HarnessStore(store.path))
        barrier.wait(timeout=10)
        return local.reserve_budget(f"intent-{key}", key, {"energy": 6}, {"energy": 10})

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve, ("a", "b"))) == [False, True]
    assert (
        sum(
            ledger.get(f"intent-{key}")["reservations"].get("energy", 0)
            for key in ("a", "b")
        )
        == 6
    )


def test_independent_scope_and_large_integers(ledger):
    claimed(ledger)
    claimed(ledger, "b", scope="other-actor")
    for key in ("a", "b"):
        assert ledger.reserve_budget(
            f"intent-{key}", key, {"energy": 10**25}, {"energy": 10**25}
        )


def test_dispatch_committed_before_callback_and_never_reset(ledger, store):
    data = dispatched(ledger)
    external = IntentLedger(HarnessStore(store.path)).get("intent-a")
    assert external["state"] == "dispatch_unknown"
    assert external["send_right_reserved"] is True
    assert external["final_quote"] == quote()
    assert external["conditions"] == conditions(data)
    assert external["intent"] == data
    assert external["request_id"] == data["request_id"]
    assert not ledger.reserve_dispatch("intent-a", "a", quote(), conditions(data))
    assert not ledger.claim("intent-a", "new-owner")
    with pytest.raises(IntentLedgerError):
        ledger.release_budget("intent-a", "a")
    with pytest.raises(IntentLedgerError):
        ledger.begin_quote("intent-a", "a", "retry", 2)


def test_mismatched_dispatch_ids_do_not_cross_boundary(ledger):
    data = claimed(ledger)
    changed = conditions(data)
    changed["request_id"] = "new-request"
    with pytest.raises(IntentConflict):
        ledger.reserve_dispatch("intent-a", "a", quote(), changed)
    assert not ledger.get("intent-a")["send_right_reserved"]


@pytest.mark.parametrize(
    "status", ["dispatch_unknown", "posted_pending_observation", "failed"]
)
def test_pending_and_unproven_exception_hold_budget(ledger, status):
    dispatched(ledger)
    result = ledger.finish("intent-a", "a", status, "exception_after_boundary")
    assert result["state"] == (status if status != "failed" else "dispatch_unknown")
    assert result["reservations"] == {"energy": 6000000}
    assert result["send_right_reserved"]


def test_known_zero_post_rejection_releases_but_never_resends(ledger):
    data = dispatched(ledger)
    result = ledger.finish(
        "intent-a",
        "a",
        "price_out_of_bounds",
        "conditional_rejection",
        evidence={"request_id": data["request_id"], "post_invoked": False},
    )
    assert result["reservations"] == {}
    assert result["state"] == "price_out_of_bounds"
    assert result["send_right_reserved"]
    assert not ledger.reserve_dispatch("intent-a", "a", quote(), conditions(data))
    with pytest.raises(IntentLedgerError):
        ledger.settle(
            "intent-a", receipt_stage="save_confirmed", evidence=proof(data, save=True)
        )


def test_unrelated_zero_post_not_proof(ledger):
    dispatched(ledger)
    result = ledger.finish(
        "intent-a",
        "a",
        "failed",
        "rejected",
        evidence={"request_id": "unrelated", "post_invoked": False},
    )
    assert result["state"] == "dispatch_unknown"
    assert result["reservations"]


def test_preview_and_preboundary_failure_release(ledger):
    claimed(ledger)
    ledger.reserve_budget("intent-a", "a", {"energy": 1}, {"energy": 2})
    result = ledger.finish(
        "intent-a",
        "a",
        "quoted",
        "quote_only",
        evidence={"mode": "quote_only", "quote": quote()},
    )
    assert result["reservations"] == {}
    assert not result["send_right_reserved"]
    assert not ledger.claim("intent-a", "a")


def test_recovery_is_explicit_skips_active_and_audits_late_response(ledger, store):
    claimed(ledger)
    ledger.begin_quote("intent-a", "a", "q", 1)
    ledger.reserve_budget("intent-a", "a", {"energy": 1}, {"energy": 2})
    reopened = IntentLedger(HarnessStore(store.path))
    assert reopened.get("intent-a")["state"] == "quoting"
    assert reopened.recover_inflight(active_owner_tokens=("a",)) == []
    assert reopened.recover_inflight() == ["intent-a"]
    record = reopened.get("intent-a")
    assert record["state"] == "window_unavailable"
    assert record["reason"] == "interrupted_before_dispatch"
    assert record["reservations"] == {}
    ledger.record_quote("intent-a", "a", "q", {"quote": quote()})
    assert ledger.get("intent-a")["audit"][-1]["payload"]["late"] is True
    assert not ledger.claim("intent-a", "a")


def test_postboundary_recovery_holds_reservation(ledger):
    dispatched(ledger)
    assert ledger.recover_inflight(active_owner_tokens=("a",)) == []
    assert ledger.recover_inflight() == ["intent-a"]
    assert ledger.get("intent-a")["state"] == "dispatch_unknown"
    assert ledger.get("intent-a")["reservations"]


def test_runtime_then_save_idempotency_and_no_regression(ledger):
    data = dispatched(ledger)
    runtime = proof(data)
    result = ledger.settle(
        "intent-a", receipt_stage="observed_pending_save", evidence=runtime
    )
    assert result["receipt_stage"] == "observed_pending_save"
    assert result["state"] != "save_confirmed"
    assert result["reservations"]
    count = len(result["audit"])
    assert (
        len(
            ledger.settle(
                "intent-a", receipt_stage="observed_pending_save", evidence=runtime
            )["audit"]
        )
        == count
    )
    assert (
        ledger.finish("intent-a", "a", "dispatch_unknown", "late exception")[
            "receipt_stage"
        ]
        == "observed_pending_save"
    )
    assert ledger.recover_inflight() == []
    saved = proof(data, save=True)
    result = ledger.settle("intent-a", receipt_stage="save_confirmed", evidence=saved)
    assert result["state"] == "save_confirmed"
    assert result["reservations"] == {}
    assert result["runtime_evidence"] == runtime
    count = len(result["audit"])
    assert (
        len(
            ledger.settle("intent-a", receipt_stage="save_confirmed", evidence=saved)[
                "audit"
            ]
        )
        == count
    )
    with pytest.raises(IntentConflict):
        ledger.settle(
            "intent-a", receipt_stage="observed_pending_save", evidence=runtime
        )
    assert not ledger.claim("intent-a", "a")


@pytest.mark.parametrize("stage", ["observed_pending_save", "save_confirmed"])
@pytest.mark.parametrize(
    "mismatch",
    [
        "request",
        "timeline",
        "effect",
        "generation",
        "amount",
        "day",
        "source",
        "verified_only",
        "name_only",
    ],
)
def test_correlated_receipt_rejects_wrong_proof(ledger, stage, mismatch):
    data = dispatched(ledger)
    evidence = proof(data, save=stage == "save_confirmed")
    if mismatch == "request":
        evidence["request_id"] = "other-request"
    elif mismatch == "timeline":
        evidence["timeline_id"] = "rolled-back-timeline"
    elif mismatch == "effect":
        evidence["effect"]["semantic_fingerprint"] = "other-action"
    elif mismatch == "generation":
        evidence["effect"]["targets"][0]["generation"] = 1
    elif mismatch == "amount":
        evidence["effect"]["amount"]["lots"] = True
    elif mismatch == "day":
        evidence[
            "after_game_day" if stage == "save_confirmed" else "observed_game_day"
        ] = "2201.01.01"
    elif mismatch == "source":
        evidence["source"] = "runtime" if stage == "save_confirmed" else "save"
    elif mismatch == "verified_only":
        evidence = {"verified": True}
    elif mismatch == "name_only":
        evidence["effect"] = {"fleet_name": "1st Fleet", "verified": True}
    with pytest.raises(ValueError):
        ledger.settle("intent-a", receipt_stage=stage, evidence=evidence)
    assert ledger.get("intent-a")["receipt_stage"] is None
    assert ledger.get("intent-a")["reservations"]


def test_save_sha_and_save_must_follow_runtime_observation(ledger):
    data = dispatched(ledger)
    evidence = proof(data, save=True)
    evidence["save_sha256"] = "not-a-digest"
    with pytest.raises(ValueError, match="save_sha256"):
        ledger.settle("intent-a", receipt_stage="save_confirmed", evidence=evidence)
    ledger.settle(
        "intent-a", receipt_stage="observed_pending_save", evidence=proof(data)
    )
    evidence = proof(data, save=True)
    evidence["after_game_day"] = "2201.01.02"
    with pytest.raises(ValueError, match="predates runtime"):
        ledger.settle("intent-a", receipt_stage="save_confirmed", evidence=evidence)


def test_save_on_same_paused_game_day_must_be_captured_after_dispatch(ledger):
    data = dispatched(ledger)
    evidence = proof(data, save=True)
    evidence["after_game_day"] = quote()["game_day"]
    evidence["save_captured_at"] = "2000-01-01T00:00:00+00:00"
    with pytest.raises(ValueError, match="predates dispatch"):
        ledger.settle("intent-a", receipt_stage="save_confirmed", evidence=evidence)
    assert ledger.get("intent-a")["reservations"]


@pytest.mark.parametrize("captured_at", [None, "bad-timestamp", "2201-01-01T00:00:00"])
def test_save_capture_time_is_required_and_timezone_aware(ledger, captured_at):
    data = dispatched(ledger)
    evidence = proof(data, save=True)
    evidence["save_captured_at"] = captured_at
    with pytest.raises((ValueError, TypeError)):
        ledger.settle("intent-a", receipt_stage="save_confirmed", evidence=evidence)
    assert ledger.get("intent-a")["receipt_stage"] is None
    assert ledger.get("intent-a")["reservations"]


def test_finish_cannot_forge_save_or_reopen_state(ledger):
    dispatched(ledger)
    for status in ("received", "quoting"):
        with pytest.raises(IntentLedgerError):
            ledger.finish("intent-a", "a", status, "retry")
    with pytest.raises(IntentLedgerError, match="settle"):
        ledger.finish(
            "intent-a",
            "a",
            "save_confirmed",
            "verified",
            receipt_stage="save_confirmed",
        )
    with pytest.raises(IntentLedgerError, match="settle"):
        ledger.finish("intent-a", "a", "save_confirmed", "verified")
    assert ledger.get("intent-a")["reservations"]


class RollbackStore:
    """Inject an error after statements execute but before actual SQLite commit."""

    def __init__(self, store):
        self.store = store
        self.fail = False

    @contextmanager
    def connect(self, *, immediate=False):
        with self.store.connect(immediate=immediate) as db:
            yield db
            if self.fail and immediate:
                raise RuntimeError("injected before commit")


@pytest.mark.parametrize(
    "phase", ["register", "claim", "quote", "budget", "dispatch", "finish", "settle"]
)
def test_real_sqlite_rollback_is_atomic(store, phase):
    fault = RollbackStore(store)
    ledger = IntentLedger(fault)
    data = intent()
    if phase != "register":
        ledger.register(data)
    if phase not in {"register", "claim"}:
        ledger.claim("intent-a", "a")
    if phase in {"dispatch", "finish", "settle"}:
        ledger.reserve_budget("intent-a", "a", {"energy": 6}, {"energy": 10})
    if phase in {"finish", "settle"}:
        ledger.reserve_dispatch("intent-a", "a", quote(), conditions(data))
    before = None if phase == "register" else ledger.get("intent-a")
    fault.fail = True
    operations = {
        "register": lambda: ledger.register(data),
        "claim": lambda: ledger.claim("intent-a", "a"),
        "quote": lambda: ledger.begin_quote("intent-a", "a", "q", 1),
        "budget": lambda: ledger.reserve_budget(
            "intent-a", "a", {"energy": 1}, {"energy": 2}
        ),
        "dispatch": lambda: ledger.reserve_dispatch(
            "intent-a", "a", quote(), conditions(data)
        ),
        "finish": lambda: ledger.finish(
            "intent-a",
            "a",
            "failed",
            "zero_post",
            evidence={"request_id": data["request_id"], "post_invoked": False},
        ),
        "settle": lambda: ledger.settle(
            "intent-a", receipt_stage="save_confirmed", evidence=proof(data, save=True)
        ),
    }
    with pytest.raises(RuntimeError, match="injected before commit"):
        operations[phase]()
    check = IntentLedger(store)
    if phase == "register":
        with pytest.raises(KeyError):
            check.get("intent-a")
    else:
        assert check.get("intent-a") == before


def test_old_harness_tables_unchanged(store):
    with store.connect() as db:
        before = [
            tuple(row)
            for row in db.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='table'"
            )
        ]
    ledger = IntentLedger(store)
    dispatched(ledger)
    with store.connect() as db:
        after = dict(
            db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'")
        )
        for name, sql in before:
            assert after[name] == sql
        assert db.execute("SELECT count(*) FROM intents").fetchone()[0] == 0


def run_child(code, *args):
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


@pytest.mark.parametrize("phase", ["quote", "budget", "dispatch", "post_lost_reply"])
def test_process_crash_phases(store, phase):
    data = intent()
    ledger = IntentLedger(store)
    ledger.register(data)
    script = """
import json, os, sys
from iag.harness.storage import HarnessStore
from iag.harness.intent_ledger import IntentLedger
ledger = IntentLedger(HarnessStore(sys.argv[1]))
ledger.claim('intent-a', 'dead-owner')
ledger.begin_quote('intent-a', 'dead-owner', 'q-1', 1)
if sys.argv[2] != 'quote':
    ledger.reserve_budget('intent-a', 'dead-owner', {'energy': 6}, {'energy': 10})
if sys.argv[2] in ('dispatch', 'post_lost_reply'):
    ledger.reserve_dispatch('intent-a', 'dead-owner', json.loads(sys.argv[3]), json.loads(sys.argv[4]))
if sys.argv[2] == 'post_lost_reply':
    with open(sys.argv[5], 'w', encoding='utf8') as marker:
        marker.write('one simulated post')
os._exit(23)
"""
    marker = store.path.parent / "post-marker.txt"
    result = run_child(
        script,
        store.path,
        phase,
        json.dumps(quote()),
        json.dumps(conditions(data)),
        marker,
    )
    assert result.returncode == 23, result.stderr
    assert marker.exists() == (phase == "post_lost_reply")
    reopened = IntentLedger(HarnessStore(store.path))
    assert reopened.get("intent-a")["state"] == (
        "dispatch_unknown" if phase in {"dispatch", "post_lost_reply"} else "quoting"
    )
    reopened.recover_inflight()
    record = reopened.get("intent-a")
    assert not reopened.claim("intent-a", "new-owner")
    if phase in {"dispatch", "post_lost_reply"}:
        assert record["state"] == "dispatch_unknown"
        assert record["reservations"] == {"energy": 6}
        assert not reopened.reserve_dispatch(
            "intent-a", "dead-owner", quote(), conditions(data)
        )
    else:
        assert record["state"] == "window_unavailable"
        assert record["reservations"] == {}


def test_budget_process_connections_compete(ledger, store):
    claimed(ledger)
    claimed(ledger, "b", department="military")
    script = """
import sys
from iag.harness.storage import HarnessStore
from iag.harness.intent_ledger import IntentLedger
l = IntentLedger(HarnessStore(sys.argv[1]))
key = sys.argv[2]
print(int(l.reserve_budget('intent-' + key, key, {'energy': 6}, {'energy': 10})))
"""
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda key: run_child(script, store.path, key), ("a", "b"))
        )
    assert [result.returncode for result in results] == [0, 0], [
        result.stderr for result in results
    ]
    assert sorted(result.stdout.strip() for result in results) == ["0", "1"]


def test_process_crash_before_dispatch_commit_rolls_back_send_boundary(ledger, store):
    data = claimed(ledger)
    ledger.reserve_budget("intent-a", "a", {"energy": 6}, {"energy": 10})
    before = ledger.get("intent-a")
    script = """
import json, os, sys
from contextlib import contextmanager
from iag.harness.storage import HarnessStore
from iag.harness.intent_ledger import IntentLedger
store = HarnessStore(sys.argv[1])
class CrashStore:
    fail = False
    @contextmanager
    def connect(self, *, immediate=False):
        with store.connect(immediate=immediate) as db:
            yield db
            if self.fail and immediate:
                os._exit(24)
fault = CrashStore()
ledger = IntentLedger(fault)
fault.fail = True
ledger.reserve_dispatch('intent-a', 'a', json.loads(sys.argv[2]), json.loads(sys.argv[3]))
raise AssertionError('cannot reach callback before commit')
"""
    result = run_child(
        script, store.path, json.dumps(quote()), json.dumps(conditions(data))
    )
    assert result.returncode == 24, result.stderr
    reopened = IntentLedger(HarnessStore(store.path))
    assert reopened.get("intent-a") == before
    assert reopened.recover_inflight() == ["intent-a"]
    assert reopened.get("intent-a")["reservations"] == {}
