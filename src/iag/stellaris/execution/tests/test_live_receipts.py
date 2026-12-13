"""Protocol-edge simulations are Python verification, never live Native evidence."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from iag.stellaris.execution.live_receipts import LiveReceiptReader, market_effect
from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase, NativeCapabilityStore, NativeCapabilityContext, generated_capability,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding, NativeRuntimeResponse, NativeRuntimeOutcome


def candidate(direction="buy"):
    context = NativeCapabilityContext(build_id="test-build", sdk_fingerprint="a" * 64,
        process_id=10, process_start_ticks="100", world_identity=20, instance_id=30, country_id=0)
    return generated_capability(
        context, f"market_{direction}_resource_command", f"CMarket{direction.title()}ResourceCommand",
        (NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=0),
         NativeProbeBinding(field="trade_data.resource", storage_kind="definition_pointer",
                            reference_type="CStrategicResource", value=123, text_value="minerals"),
         NativeProbeBinding(field="trade_data.trade_type", storage_kind="i32",
                            reference_type="", value=0 if direction == "buy" else 1),
         NativeProbeBinding(field="multiplier", storage_kind="i32", reference_type="", value=1)),
        "country").model_copy(update={"phase": CapabilityPhase.NATIVE_VALID})


def observation(cap, *, after=False):
    return {"request_id": "broker-1",
        "scope": {"context": cap.context.model_dump(mode="json"), "actor_country_id": 0,
                  "room_state": "controlled", "room_route": "direct", "room_generation": 2, "room_sequence": 3},
        "resources_fixed": {"minerals": 20000000 if after else 10000000,
                            "energy": 48000000 if after else 50000000,
                            "food": -999 if after else 100}}


def quote(direction="buy"):
    return {"resource_key": "minerals", "currency_key": "energy", "direction": direction,
            "lots": 1, "quantity_fixed": 10000000, "total_fixed": 2000000,
            "credit_fixed": 1900000 if direction == "sell" else None, "ui_price": 20, "scale": 100000}


class Client:
    def __init__(self, cap):
        self.cap, self.queries = cap, []
        self.known = True
        self.outcome = NativeRuntimeOutcome.CONFIRMED
        self.guard = {"schema": "ogas.multiplayer_guard.v1", "installed": True, "write_allowed": True,
            "sticky_locked": False, "process_id": 10, "process_start_ticks": "100",
            "live_player_country_id": 0, "room_state": "controlled", "room_route": "direct",
            "room_generation": 2, "room_sequence": 3}

    def inspect_multiplayer_guard(self):
        return deepcopy(self.guard)

    def session_identity(self, **kwargs):
        return {"process_id": 10, "country_id": 0, "world_identity": 20, "game_date": 22000101}

    def describe_recovered_commands(self, **kwargs):
        return SimpleNamespace(build_id="test-build", sdk_fingerprint="a" * 64, process_id=10,
                               instance_id=30, native_object_query_types=("CFleet",))

    def reconcile_request(self, **kwargs):
        self.queries.append(kwargs)
        if not self.known:
            return None
        return NativeRuntimeResponse(request_id=kwargs["request_id"], action=kwargs["action"],
            country_id=0, build_id="test-build", outcome=self.outcome, target_echo="{}", detail="")


class ObservedReader(LiveReceiptReader):
    """Replace only the blocked stockpile capture edge; real reconciliation runs."""
    def __init__(self, client, cap):
        super().__init__(client, {}, {})
        self.before = observation(cap)
        self.after = observation(cap, after=True)
        self.calls = 0

    def capture(self, cap, request_id):
        self.calls += 1
        return deepcopy(self.before if self.calls == 1 else self.after)


def receipt():
    return {"submitted": True, "correlated_post": True,
        "native_reply": {"payload": {"post_invoked": True},
                         "response": {"request_id": "original-post-1", "action": "post_constraint_candidate"}},
        "validated_price": {"market_quote": quote()}}


def test_known_pending_native_ticket_settles_only_when_declared_effect_matches():
    cap = candidate()
    client = Client(cap)
    client.outcome = NativeRuntimeOutcome.PENDING
    reader = ObservedReader(client, cap)
    before = reader.capture(cap, "broker-1")
    verified = reader.reconcile(cap, "broker-1", before, receipt())
    assert verified["raw_state"] == "confirmed_by_live_read"
    assert client.queries[0]["request_id"] == "original-post-1"
    reader.after["resources_fixed"]["minerals"] -= 1
    assert reader.reconcile(cap, "broker-1", before, receipt()) is None


def test_real_post_envelope_uses_its_immutable_native_market_quote():
    cap = candidate()
    client = Client(cap)
    client.outcome = NativeRuntimeOutcome.PENDING
    reader = ObservedReader(client, cap)
    before = reader.capture(cap, "broker-1")
    actual = receipt()
    actual["native_reply"]["payload"]["native_market_quote"] = actual.pop("validated_price")["market_quote"]
    assert reader.reconcile(cap, "broker-1", before, actual)["phase"] == "verified"
    actual["native_reply"]["payload"].pop("native_market_quote")
    assert reader.reconcile(cap, "broker-1", before, actual) is None


@pytest.mark.parametrize("direction", ["buy", "sell"])
def test_exact_declared_market_effect_ignores_unrelated_resources(direction):
    cap = candidate(direction)
    before, after = observation(cap), observation(cap, after=True)
    if direction == "sell":
        after["resources_fixed"].update(minerals=0, energy=51900000)
    verified = market_effect(cap, before, after, quote(direction))
    assert verified["phase"] == "verified"
    assert verified["raw_state"] == "confirmed_by_live_read"
    assert verified["verification_tier"] == "live_read"
    assert set(verified["declared_deltas_fixed"]) == {"minerals", "energy"}


@pytest.mark.parametrize("change", ["actor", "world", "room", "generation", "missing", "unreadable", "wrong_cost"])
def test_wrong_identity_or_incomplete_declared_fact_never_verifies(change):
    cap = candidate()
    before, after = observation(cap), observation(cap, after=True)
    if change == "actor":
        after["scope"]["actor_country_id"] = 1
    elif change == "world":
        after["scope"]["context"]["world_identity"] = 21
    elif change == "room":
        after["scope"]["room_route"] = "host"
    elif change == "generation":
        after["scope"]["room_generation"] += 1
    elif change == "missing":
        del after["resources_fixed"]["energy"]
    elif change == "unreadable":
        after["gap"] = "truncated"
    else:
        after["resources_fixed"]["energy"] += 1
    assert market_effect(cap, before, after, quote()) is None


@pytest.mark.parametrize("route", ["host", "unknown"])
def test_actual_guard_host_or_unknown_has_no_live_baseline(route):
    cap = candidate()
    client = Client(cap)
    client.guard["room_route"] = route
    assert LiveReceiptReader(client, {}, {}).capture(cap, "broker-1") is None


def test_missing_native_market_quote_does_not_invent_a_stockpile_read():
    cap = candidate()
    client = Client(cap)
    value = LiveReceiptReader(client, {}, {}).capture(cap, "broker-1")
    assert value is None
    assert not client.queries


@pytest.mark.parametrize("wrong", ["actor", "world", "instance", "room_generation"])
def test_capture_uses_runtime_identity_instead_of_caller_flags(wrong):
    cap = candidate()
    client = Client(cap)
    if wrong == "actor":
        client.guard["live_player_country_id"] = 1
    elif wrong in {"world", "instance"}:
        cap = cap.model_copy(update={"context": cap.context.model_copy(update={
            "world_identity" if wrong == "world" else "instance_id": 99})})
    else:
        client.guard["room_generation"] = 0
    assert LiveReceiptReader(client, {}, {}).capture(cap, "broker-1") is None


@pytest.mark.parametrize("known", [True, False])
def test_durable_restart_and_idempotency_query_original_never_post(tmp_path, known):
    cap = candidate()
    client = Client(cap)
    client.known = known
    store = NativeCapabilityStore(tmp_path / "ledger.sqlite", cap.context)
    store.generated(cap)
    # Existing eligible candidate fixture, no real Native qualification asserted.
    with store._connect() as db:
        store._put(db, cap)
    reader = ObservedReader(client, cap)
    store.live_receipts = reader
    assert store.reserve("broker-1", cap, 0, cap.target) is None
    store.finish("broker-1", cap, receipt())
    restarted = NativeCapabilityStore(store.path, cap.context)
    restarted.live_receipts = reader
    value = restarted.native_request_receipt("broker-1")
    if known:
        assert value["phase"] == "verified"
        assert value["response"].evidence["raw_state"] == "confirmed_by_live_read"
        assert restarted.get(cap.candidate_id).phase == CapabilityPhase.NATIVE_VALID
        count = len(client.queries)
        assert restarted.reserve("broker-1", cap, 0, cap.target).evidence["verification_tier"] == "live_read"
        assert restarted.native_request_receipt("broker-1")["phase"] == "verified"
        assert len(client.queries) == count
    else:
        assert value["phase"] == "accepted_unverified"
        assert value["response"].outcome == "pending"
    assert all(row["request_id"] == "original-post-1" for row in client.queries)
    assert not hasattr(client, "execute")  # No write method exists at this test edge.


def test_host_store_acknowledgement_stays_pending_for_save(tmp_path):
    cap = candidate()
    client = Client(cap)
    client.guard["room_route"] = "host"
    store = NativeCapabilityStore(tmp_path / "host.sqlite", cap.context)
    with store._connect() as db:
        store._put(db, cap)
    store.live_receipts = LiveReceiptReader(client, {}, {})
    store.reserve("broker-1", cap, 0, cap.target)
    store.finish("broker-1", cap, receipt())
    assert store.native_request_receipt("broker-1")["phase"] == "accepted_unverified"
    assert not client.queries


def test_old_world_pending_row_stays_readable_without_querying_new_world(tmp_path):
    cap = candidate()
    client = Client(cap)
    client.known = False
    store = NativeCapabilityStore(tmp_path / "old-world.sqlite", cap.context)
    with store._connect() as db:
        store._put(db, cap)
    reader = ObservedReader(client, cap)
    store.live_receipts = reader
    store.reserve("broker-1", cap, 0, cap.target)
    store.finish("broker-1", cap, receipt())
    query_count = len(client.queries)
    current = NativeCapabilityStore(store.path, cap.context.model_copy(update={"world_identity": 99}))
    current.live_receipts = reader
    assert current.native_request_receipt("broker-1")["phase"] == "accepted_unverified"
    assert len(client.queries) == query_count


def test_missing_sell_credit_and_unreadable_original_ticket_stay_pending():
    cap = candidate("sell")
    before, after = observation(cap), observation(cap, after=True)
    after["resources_fixed"].update(minerals=0, energy=51900000)
    missing = quote("sell")
    missing["credit_fixed"] = None
    assert market_effect(cap, before, after, missing) is None
    cap = candidate()
    client = Client(cap)
    client.reconcile_request = lambda **kwargs: (_ for _ in ()).throw(OSError("unreadable"))
    assert ObservedReader(client, cap).reconcile(cap, "broker-1", observation(cap), receipt()) is None


@pytest.mark.parametrize("state", ["confirmed_by_save", "confirmed_by_packet"])
def test_platform_presentation_and_restart_preserve_receipt_source(tmp_path, state):
    from unittest.mock import PropertyMock, patch
    from iag.platform.execution import PlatformExecutor
    from iag.platform.store import PlatformStore
    from iag.platform.tests.test_execution_recovery import (
        FakeObservations, FakeSnapshot, FakeGate, FakeResult, research_action,
    )
    fields = {"phase": "verified", "raw_state": "confirmed_by_live_read", "verification_tier": "live_read"}

    class Broker:
        calls = 0

        def execute(self, action):
            self.calls += 1
            evidence = {"backend_evidence": {"native_runtime_result": {"evidence": fields}}} if state != "confirmed_by_save" else {}
            return FakeResult(state, evidence)

    store = PlatformStore(tmp_path / "platform.sqlite")
    observations = FakeObservations(FakeSnapshot("a" * 64), revision=1)
    configuration = lambda country: {"execution_authorized": True, "allowed_actions": ["start_research"]}
    broker = Broker()
    action = research_action()
    with patch.object(PlatformExecutor, "broker", new_callable=PropertyMock, return_value=broker):
        executor = PlatformExecutor(store, observations, FakeGate(), dict, configuration)
        result = executor.submit_prepared(action)
        restarted = PlatformExecutor(store, observations, FakeGate(), dict, configuration)
        assert restarted.submit_prepared(action) == result
        request = SimpleNamespace(session_id="session-1", country_id=0, idempotency_key=action.request_id)
        verified = restarted.verify(request, SimpleNamespace(run_id=action.request_id))
    assert broker.calls == 1
    if state == "confirmed_by_save":
        assert result["status"] == "confirmed_by_save"
        assert result["verification_tier"] == "save"
        # Existing historical save verification return contract is unchanged.
        assert verified == {"verified": True, "evidence": {}, "error": None}
    else:
        assert result["status"] == "confirmed_by_live_read"
        assert all(verified[key] == value for key, value in fields.items())
    store.close()
