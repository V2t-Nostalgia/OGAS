"""Synthetic wire/memory-edge observations, never gameplay evidence."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from iag.stellaris.execution.live_receipts import LiveReceiptReader
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore, generated_capability
from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient, NativeRuntimeError, NativeRuntimeOutcome, NativeRuntimeResponse,
    WINDOWS_462_NATIVE_RUNTIME_BUILD_ID as BUILD,
)
from iag.stellaris.execution.tests.test_live_receipts import candidate, quote, receipt


def session():
    return dict(build_id=BUILD, country_id=0, world_identity=20, instance_id=30, token="a" * 64)


def facts():
    return dict(schema="ogas.player_resources.v1", country_id=0, world_identity=20, instance_id=30,
                game_date=22000101, scale=100000, source="protected_stockpile_t413",
                rule_sha256="b" * 64, resources_fixed={"minerals": -1234567, "energy": 0})


@pytest.fixture
def wire():
    client = NativeRuntimeClient("unused")
    calls = []
    payload = facts()

    def exchange(data):
        fields = data.decode("ascii").strip().split("\t")
        calls.append(fields)
        assert fields[2:] == ["inspect_player_resources", "0", "20", "30", "a" * 64,
                              "22000101", "minerals,energy"]
        return "\t".join([*fields[:3], "confirmed", BUILD, "0", json.dumps(payload), "player_resources_current"])

    client._exchange = exchange
    return SimpleNamespace(client=client, payload=payload, calls=calls,
        query=lambda: client.inspect_player_resources(country_id=0, session=session(),
            game_date=22000101, resource_keys=("minerals", "energy")))


def test_selected_signed_fixed_values_and_explicit_zero(wire):
    assert wire.query()["resources_fixed"] == {"minerals": -1234567, "energy": 0}
    wire.payload["resources_fixed"]["minerals"] = -(1 << 63)
    assert wire.query()["resources_fixed"]["minerals"] == -(1 << 63)
    assert all(call[2] == "inspect_player_resources" for call in wire.calls)


@pytest.mark.parametrize("outcome", ["rejected", "pending", "busy"])
def test_unconfirmed_stockpile_query_is_not_resent(wire, outcome):
    def unavailable(data):
        fields = data.decode("ascii").strip().split("\t")
        wire.calls.append(fields)
        return "\t".join([*fields[:3], outcome, BUILD, "0", "player-resources", "stockpile_unavailable"])
    wire.client._exchange = unavailable
    with pytest.raises(NativeRuntimeError):
        wire.query()
    assert len(wire.calls) == 1
    assert wire.calls[0][2] == "inspect_player_resources"


@pytest.mark.parametrize("field,value", [
    ("country_id", 16777216), ("world_identity", 21), ("instance_id", 31), ("game_date", 22000102),
    ("scale", 1000), ("source", "save"), ("rule_sha256", ""), ("resources_fixed", {"minerals": 0}),
    ("resources_fixed", {"minerals": 0, "energy": 0, "food": 99}),
    ("resources_fixed", {"minerals": "0", "energy": 0}),
    ("resources_fixed", {"minerals": True, "energy": 0}),
    ("resources_fixed", {"minerals": 1 << 63, "energy": 0}),
])
def test_wrong_binding_missing_extra_or_unreadable_values_are_rejected(wire, field, value):
    wire.payload[field] = value
    with pytest.raises(NativeRuntimeError):
        wire.query()
    assert len(wire.calls) == 1


@pytest.mark.parametrize("change", ["managed", "actor", "build", "key", "duplicate", "date"])
def test_invalid_scope_never_sends_a_query(wire, change):
    bound, country, keys, date = session(), 0, ("minerals", "energy"), 22000101
    if change == "managed":
        bound["execution_scope"] = {"kind": "managed_empire"}
    elif change == "actor":
        country = 1
    elif change == "build":
        bound["build_id"] = "unknown"
    elif change == "key":
        keys = ("minerals\tpost", "energy")
    elif change == "duplicate":
        keys = ("energy", "energy")
    else:
        date = True
    with pytest.raises(NativeRuntimeError):
        wire.client.inspect_player_resources(country_id=country, session=bound, game_date=date, resource_keys=keys)
    assert not wire.calls


class RuntimeClient(NativeRuntimeClient):
    """Real query codec and LiveReceiptReader with simulated Native transport."""
    def __init__(self, cap):
        super().__init__("unused")
        self.cap, self.calls, self.tickets = cap, [], []
        self.after = False
        self.known = True
        self.mutate = lambda value: None
        self.guard = dict(schema="ogas.multiplayer_guard.v1", installed=True, write_allowed=True,
            sticky_locked=False, process_id=10, process_start_ticks="100", live_player_country_id=0,
            room_state="controlled", room_route="direct", room_generation=2, room_sequence=3)

    def inspect_multiplayer_guard(self):
        return deepcopy(self.guard)

    def session_identity(self, **_):
        return dict(process_id=10, country_id=0, world_identity=20, game_date=22000101)

    def describe_recovered_commands(self, **_):
        return SimpleNamespace(build_id=BUILD, sdk_fingerprint="a" * 64, process_id=10, instance_id=30)

    def reconcile_request(self, **kwargs):
        self.tickets.append(kwargs)
        self.after = True
        if not self.known:
            return None
        return NativeRuntimeResponse(request_id=kwargs["request_id"], action=kwargs["action"], country_id=0,
            build_id=BUILD, outcome=NativeRuntimeOutcome.CONFIRMED, target_echo="{}", detail="")

    def _exchange(self, data):
        fields = data.decode("ascii").strip().split("\t")
        self.calls.append(fields)
        assert fields[2] == "inspect_player_resources"  # no Post/resend available at this edge
        value = facts()
        currency = quote(self.direction)["currency_key"]
        value["resources_fixed"] = {"minerals": 10000000, currency: 50000000}
        if self.after:
            value["resources_fixed"].update(
                minerals=20000000 if self.direction == "buy" else 0,
                **{currency: 48000000 if self.direction == "buy" else 51900000})
        self.mutate(value)
        return "\t".join([*fields[:3], "confirmed", BUILD, "0", json.dumps(value), "player_resources_current"])


def setup(direction="buy", currency=None):
    old = candidate(direction)
    context = old.context.model_copy(update={"build_id": BUILD})
    price = quote(direction)
    if currency:
        price["currency_key"] = currency
    cap = generated_capability(context, old.command_name, old.class_name, old.bindings, old.actor_field)
    cap = cap.model_copy(update={"phase": old.phase, "validation": {"native_market_quote": price}})
    client = RuntimeClient(cap)
    client.direction = direction
    # Choose the currency from the actual quote, never from an assumed slot/key.
    exchange = client._exchange
    if currency:
        def translated(data):
            text = exchange(data)
            return text.replace('"energy"', json.dumps(currency))
        client._exchange = translated
    return cap, client, LiveReceiptReader(client, session(), {}), price


@pytest.mark.parametrize("direction", ["buy", "sell"])
@pytest.mark.parametrize("currency", ["energy", "trade", "mod_currency"])
def test_real_capture_codec_reconciles_only_selected_market_facts(direction, currency):
    cap, client, reader, price = setup(direction, currency)
    baseline = reader.capture(cap, "broker-1")
    assert set(baseline["resources_fixed"]) == {"minerals", currency}
    submitted = receipt()
    submitted["validated_price"]["market_quote"] = price
    verified = reader.reconcile(cap, "broker-1", baseline, submitted)
    assert verified["raw_state"] == "confirmed_by_live_read"
    assert verified["verification_tier"] == "live_read"
    assert all(row[2] == "inspect_player_resources" for row in client.calls)
    assert all(row["request_id"] == "original-post-1" for row in client.tickets)


@pytest.mark.parametrize("change", ["actor", "world", "instance", "date", "missing", "read_error",
                                  "room_generation", "host", "unknown_request"])
def test_capture_or_reconciliation_failure_stays_pending(change):
    cap, client, reader, _ = setup()
    before = reader.capture(cap, "broker-1")
    if change in {"actor", "world", "instance", "date"}:
        field = {"actor": "country_id", "world": "world_identity", "instance": "instance_id", "date": "game_date"}[change]
        client.mutate = lambda value: value.update({field: value[field] + 1})
    elif change == "missing":
        client.mutate = lambda value: value["resources_fixed"].pop("energy")
    elif change == "read_error":
        client._exchange = lambda _: (_ for _ in ()).throw(OSError("stockpile unreadable"))
    elif change == "room_generation":
        client.guard["room_generation"] += 1
    elif change == "host":
        client.guard["room_route"] = "host"
    else:
        client.known = False
    assert reader.reconcile(cap, "broker-1", before, receipt()) is None
    assert all(row[2] == "inspect_player_resources" for row in client.calls)


def test_room_changes_during_capture_are_rejected():
    cap, client, reader, _ = setup()
    client.mutate = lambda _: client.guard.update(room_generation=99)
    assert reader.capture(cap, "broker-1") is None


def test_durable_store_uses_real_capture_projection_once_and_preserves_original_ticket(tmp_path):
    cap, client, reader, _ = setup()
    store = NativeCapabilityStore(tmp_path / "stockpile.sqlite", cap.context)
    with store._connect() as db:
        store._put(db, cap)
    store.live_receipts = reader
    assert store.reserve("broker-1", cap, 0, cap.target) is None
    store.finish("broker-1", cap, receipt())
    restarted = NativeCapabilityStore(store.path, cap.context)
    restarted.live_receipts = reader
    result = restarted.native_request_receipt("broker-1")
    assert result["phase"] == "verified"
    assert result["response"].evidence["verification_tier"] == "live_read"
    count = (len(client.calls), len(client.tickets))
    assert restarted.reserve("broker-1", cap, 0, cap.target).evidence["raw_state"] == "confirmed_by_live_read"
    restarted.native_request_receipt("broker-1")
    assert (len(client.calls), len(client.tickets)) == count
    assert all(row["request_id"] == "original-post-1" for row in client.tickets)
