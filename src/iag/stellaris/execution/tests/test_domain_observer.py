from types import SimpleNamespace

import pytest

from iag.stellaris.execution import domain_observer as observer
from iag.stellaris.execution.native_runtime import NativeMarketQuote


@pytest.mark.parametrize("direction,gross", [("buy", 13000000), ("sell", 7000000)])
def test_order_fee_keeps_fixed_precision_and_handles_older_runtime(direction, gross):
    quote = NativeMarketQuote(resource_key="food", direction=direction, lots=1,
                              quantity_fixed=10000000, currency_key="trade",
                              total_fixed=gross, ui_price=gross // 100000,
                              credit_fixed=gross if direction == "sell" else None, scale=100000)
    result = SimpleNamespace(native_market_quote=quote)
    action = f"market_{direction}_resource"
    assert "fee_fixed" not in observer._price(action, result)
    result.native_market_quote = quote.model_copy(update={"before_fee_fixed": 10000000})
    price = observer._price(action, result)
    assert price["fee_fixed"] == 3000000
    assert price["effective_fee_percent"] == 30
    assert price["market_quote"]["total_fixed"] == gross


def test_observer_only_validates_in_same_actor_and_date(monkeypatch):
    frame = {"country_id": 7, "paused": True, "world_identity": "world", "game_date": 22}
    saved = SimpleNamespace(same_version=True, actor=7, snapshot=SimpleNamespace(index=None),
                            visible={"game_date": "2200.01.01", "snapshot_id": "bound"})
    calls = []

    class Client:
        def session_identity(self, **kwargs):
            return frame

        def inspect_campaign_identity(self):
            return {"date": "2200.01.01", "player_country_id": 7}

        def describe_recovered_commands(self, **kwargs):
            return {}

        def validate_constraint_candidate(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(native_is_valid=False, native_reason="insufficient", reason="denied", game_date_before=22)

    target = {"colony_id": 7, "deposit_id": 4}
    monkeypatch.setattr(observer, "_candidates", lambda *_: ([target], False))
    monkeypatch.setattr(observer, "bindings_for", lambda *args, **kwargs: [])
    rows, partial = observer.observe(Client(), saved, "clear_blocker", {"deposit_id": 4}, 3)
    assert not partial
    assert rows[0]["details"] == {"target": target, "eligible": False, "reason": "insufficient", "native_game_date": 22}
    assert calls[0]["expected_world"] == "world" and calls[0]["country_id"] == 7
    class Running(Client):
        def __init__(self, **end):
            self.frames = iter([frame, {**frame, "paused": False, **end}])
        def session_identity(self, **kwargs):
            return next(self.frames)

    rows, _ = observer.observe(Running(game_date=23), saved, "clear_blocker", {}, 3)
    assert rows[0]["details"]["native_game_date"] == 22
    for change in (dict(game_date=21), dict(world_generation=2), dict(country_id=0), dict(world_identity="old")):
        with pytest.raises(ValueError, match="observation_frame_changed"):
            observer.observe(Running(**change), saved, "clear_blocker", {}, 3)
    assert len(calls) == 6


def test_read_prices_include_nonstandard_lots():
    saved = SimpleNamespace(rules=SimpleNamespace(market_counter_definitions={
        "energy": {"units_per_lot": 100}, "alloys": {"units_per_lot": 25},
    }))
    rows, partial = observer._candidates("market_buy_resource", saved, {"lots": 2})
    assert not partial
    assert list(rows) == [{"resource_key": "energy", "lots": 2}, {"resource_key": "alloys", "lots": 2}]


@pytest.mark.parametrize("message,expected", [
    ("clear_blocker_native_can_build_denied", False),
    ("clear_blocker_native_can_add_denied", False),
    ("clear_blocker_eligibility_unreadable", None),
])
def test_blocker_rejection_is_distinct_from_read_failure(monkeypatch, message, expected):
    target = {"colony_id": 33, "deposit_id": 193}
    monkeypatch.setattr(observer, "_candidates", lambda *_: ([target], False))
    monkeypatch.setattr(observer, "bindings_for", lambda *args, **kwargs: [])

    def fail(**kwargs):
        raise ValueError(message)

    client = SimpleNamespace(
        session_identity=lambda **_: dict(paused=True, country_id=0, world_identity="world", game_date=22),
        inspect_campaign_identity=lambda: dict(date="2220.10.01", player_country_id=0),
        describe_recovered_commands=lambda **_: {}, validate_constraint_candidate=fail)
    saved = SimpleNamespace(same_version=True, actor=0, snapshot=SimpleNamespace(index=None),
                            visible={"game_date": "2220.10.01", "snapshot_id": "bound"})
    rows, _ = observer.observe(client, saved, "clear_blocker", {}, 1)
    assert rows[0]["details"]["eligible"] is expected


def test_planet_preview_uses_the_planet_order_without_changing_source_coordinates():
    from iag.stellaris.execution.native_runtime import NativeProbeBinding, NativeRuntimeClient, NativeRuntimeError

    command = "build_megastructure_command"
    catalog = SimpleNamespace(commands=(command,), instance_id=1, probe_revision=7, sdk_fingerprint="a" * 64,
                              build_id="sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38")
    bindings = (
        NativeProbeBinding(field="planet", reference_type="CPlanet", storage_kind="ref", value=1),
        NativeProbeBinding(field="coordinate_origin", reference_type="CGalacticObject", storage_kind="ref", value=9),
        NativeProbeBinding(field="coordinate_x", storage_kind="i64", reference_type="", value=-3849680),
        NativeProbeBinding(field="coordinate_y", storage_kind="i64", reference_type="", value=-1102640),
    )
    preview = observer._planet_preview(bindings)
    assert [b.value for b in preview] == [1, 0xFFFFFFFF, 0, 0]
    assert [b.value for b in bindings] == [1, 9, -3849680, -1102640]
    request = dict(command_name=command, catalog=catalog, expected_world=42, expected_date=7,
                   candidate_identity="b" * 64, bindings=preview)
    assert NativeRuntimeClient._constraint_target_fields(**request, validation_only=True)
    with pytest.raises(NativeRuntimeError, match="Invalid constraint-plan field value"):
        NativeRuntimeClient._constraint_target_fields(**request)
