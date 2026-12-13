"""S-4c seam against PlatformStore, ExecutionScope and real S-3 month data."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from threading import RLock
from types import SimpleNamespace

import pytest

from iag.finance.authorization import (
    PLACE,
    Budget,
    Request,
    ScopeBinding,
    Source,
    Window,
    check_settlement,
)
from iag.finance.ledger import LedgerError, Order, stable_id
from iag.finance.legacy_adapter import migrate_s3
from iag.finance.market import FillInstruction, Market
from iag.platform.finance import (
    BUYBACK,
    ISSUE,
    RESERVE,
    BatchLimits,
    FinancePlatform,
    SystemScope,
)
from iag.platform.store import PlatformStore
from iag.stellaris.execution.execution_scope import ExecutionScope, ExecutionSource
from iag.stellaris.execution.native_capabilities import NativeCapabilityContext

DATA = json.loads(
    (Path(__file__).parent / "fixtures/finance/s3_real_months.json").read_text(
        encoding="utf-8"
    )
)["cases"][0]


class Rig:
    def __init__(self, tmp):
        self.store = PlatformStore(tmp / "platform.sqlite")
        self.legacy = migrate_s3(
            DATA["campaign"], 1, DATA["after"]["countries"], DATA["catalog"]
        )
        self.market = Market(self.legacy.ledger)
        self.platform = SimpleNamespace(
            session_id=DATA["campaign"],
            store=self.store,
            _lock=RLock(),
            execution_config=lambda c: self.store.get(
                "config/" + DATA["campaign"], str(c), {}
            ),
        )
        self.limits = BatchLimits(20, 20, 200, 100000)
        self.service = FinancePlatform(
            self.platform, self.market, test_instance=True, limits=self.limits
        )
        self.country = 16777218
        self.sid = self.legacy.slot_securities[1]
        self.issuer = self.market.ledger.accounts[
            self.market.ledger.securities[self.sid].issuer_account
        ].country_ref
        self.budget = Budget(
            100, D(100000), D(100000), 1000, tuple(self.legacy.slot_securities.values())
        )
        self.controller = self.scope(0)
        self.actor = self.scope(self.country)
        self.issuer_scope = self.scope(self.issuer)
        for c in self.legacy.country_accounts:
            self.grant(int(c))
            s = self.scope(int(c))
            self.service.configure_budget(
                int(c),
                self.budget,
                source_caps={Source(**s.source.model_dump()).principal_key: D(100000)},
            )
        self.window = self.window_for(self.controller)
        system, win = self.service._engine_system(self.window)
        self.market.activate(
            Request("activate", 0, system.permission_revision), system, win
        )
        self.confirm()
        self.market = self.service.market
        self.service.enable_settlement(True)
        self.service.configure_issuer_terms(
            self.issuer_scope, self.window, self.sid, allow_issue=True
        )

    def scope(self, country, *, source=None, generation=1, world=10):
        return ExecutionScope(
            kind="local_player" if country == 0 else "managed_empire",
            campaign_id=DATA["campaign"],
            identity=NativeCapabilityContext(
                build_id="test-exact",
                sdk_fingerprint="a" * 64,
                process_id=111,
                process_start_ticks="123",
                world_identity=world,
                instance_id=42,
                country_id=country,
            ),
            world_generation=generation,
            claim_sequence=0 if country == 0 else 1,
            source=source
            or ExecutionSource(
                kind="platform",
                principal_id="player" if country == 0 else "economy-" + str(country),
                department=None if country == 0 else "economy",
            ),
        )

    def window_for(self, scope):
        return Window(
            "2200.04.01",
            ScopeBinding.from_execution_scope(
                scope.model_dump(mode="json"),
                actor_country_id=scope.identity.country_id,
            ),
        )

    def confirm(self):
        self.service.confirm_world(
            self.controller,
            self.window,
            source_save_hash=DATA["after"]["sha256"],
            observed_projection=self.service.projection(self.service.market),
        )

    def grant(self, country, *, actions=(PLACE, ISSUE, BUYBACK, RESERVE), revision=1):
        self.store.put(
            "config/" + DATA["campaign"],
            str(country),
            {
                "allowed_actions": list(actions),
                "execution_authorized": True,
                "permission_revision": revision,
            },
        )

    def external(self, token="token-a", country=None):
        c = country or self.country
        scope = self.scope(
            c,
            source=ExecutionSource(
                kind="external_token", principal_id=token, department="economy"
            ),
        )
        self.store.put(
            "byoa_tokens",
            token,
            {
                "session_id": DATA["campaign"],
                "country_id": c,
                "profile": "submit_actions",
                "mode": "department_delegate",
                "department": "economy",
                "revoked_at": None,
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            },
        )
        self.store.put("byoa_action_grants/" + DATA["campaign"], str(c), [PLACE])
        record = self.store.get(self.service.ns, "budget/" + str(c))
        record["source_caps"][Source(**scope.source.model_dump()).principal_key] = (
            "100000"
        )
        self.store.put(self.service.ns, "budget/" + str(c), record)
        return scope

    def place(
        self, name="o1", *, scope=None, side="buy", q=3, price=D(10), reference=D(9)
    ):
        scope = scope or self.actor
        order = Order(
            stable_id(DATA["campaign"], 1, "order", name),
            self.legacy.country_accounts[str(scope.identity.country_id)],
            self.sid,
            side,
            q,
            price,
            self.window.window_id,
            name,
            reference_quote=reference,
        )
        receipt = self.service.register_order(
            name, scope, self.window, order, grant_epoch=self.service.epoch
        )
        self.market = self.service.market
        return order, receipt

    def caps(self):
        return {
            a: D(1000000)
            for a, r in self.service.market.ledger.accounts.items()
            if r.kind == "country"
        }

    def prepare(
        self, order, *, scope=None, name="batch1", q=1, price=D(10), issuers=()
    ):
        return self.service.prepare(
            name,
            self.window,
            instructions=(FillInstruction(order.id, q, price),),
            scopes=(scope or self.actor,),
            issuer_scopes=issuers,
            capacities=self.caps(),
        )

    def publish(self, bid, scope, transport=lambda row: "accepted", **kw):
        return self.service.publish(
            bid,
            scope,
            self.window,
            transport,
            current_projection=self.service.projection(self.service.market),
            capacities=self.caps(),
            **kw,
        )

    def proof(self, bid):
        row = self.service.records[bid]
        return self.service.confirm_by_save(
            bid,
            source_save_hash="b" * 64,
            marker=row["digest"],
            observed_projection=self.service.projection(
                Market.from_record(row["candidate"])
            ),
        )


@pytest.fixture
def rig(tmp_path):
    value = Rig(tmp_path)
    yield value
    value.store.db.close()


def test_default_off_and_test_instance_only(rig):
    order, _ = rig.place()
    rig.service.enable_settlement(False)
    with pytest.raises(LedgerError, match="settlement_not_authorized"):
        rig.prepare(order)
    rig.service.test_instance = False
    with pytest.raises(LedgerError, match="finance_requires_test_instance"):
        rig.prepare(order)


def test_financial_issuer_terms_cannot_be_configured_by_military_department(rig):
    wrong = rig.scope(
        rig.issuer,
        source=ExecutionSource(
            kind="platform", principal_id="military", department="military"
        ),
    )
    with pytest.raises(LedgerError, match="outside_department_scope"):
        rig.service.configure_issuer_terms(wrong, rig.window, rig.sid, allow_issue=True)


def test_independent_scope_cannot_be_forged_or_replaced_by_empire(rig):
    order, _ = rig.place()
    bid, scope = rig.prepare(order)
    assert (
        isinstance(scope, SystemScope) and scope.subject == "finance_system_settlement"
    )
    assert not hasattr(scope, "country_id")
    system, system_window = rig.service._engine_system(rig.window)
    assert system_window == rig.window
    assert not hasattr(system, "country_id") and not isinstance(
        system.scope, ScopeBinding
    )
    for bad in (
        rig.actor,
        replace(scope, signature="0" * 64),
        replace(scope, branch=2),
        replace(scope, world_generation=99),
        replace(scope, window="other"),
    ):
        with pytest.raises(LedgerError, match="invalid_system_scope"):
            rig.publish(bid, bad)
    ext = rig.external()
    with pytest.raises(LedgerError, match="world_confirmation_mismatch"):
        rig.service.confirm_world(
            ext,
            rig.window,
            source_save_hash="hash",
            observed_projection=rig.service.projection(rig.market),
        )


def test_arithmetic_system_binding_checks_subject_world_window_and_epoch(rig):
    system, window = rig.service._engine_system(rig.window)
    request = Request(
        "system-check", rig.service.market.revision, system.permission_revision
    )
    check_settlement(system, window, request, system_enabled=True)
    for field, value in [
        ("subject", "player"),
        ("campaign_id", "other"),
        ("identity_hash", "other"),
        ("world_generation", 99),
        ("window_id", "other"),
        ("grant_epoch", 999),
    ]:
        with pytest.raises(LedgerError, match="settlement_not_authorized"):
            check_settlement(
                replace(system, scope=replace(system.scope, **{field: value})),
                window,
                request,
                system_enabled=True,
            )


def test_prepare_no_mutation_publish_once_and_save_proof_chain(rig):
    order, registered = rig.place()
    before = rig.market.fingerprint()
    bid, scope = rig.prepare(order)
    assert rig.market.fingerprint() == before
    calls = []
    rig.publish(bid, scope, lambda row: calls.append(row) or "accepted")
    assert len(calls) == 1 and rig.service.market.fingerprint() == before
    with pytest.raises(
        LedgerError, match="batch_not_publishable|batch_verification_pending"
    ):
        rig.publish(bid, scope)
    save = rig.proof(bid)
    row = rig.service.records[bid]
    fill = row["receipt"]["fills"][0]
    assert fill["loss_amount"] == "0" and fill["execution_shortfall_amount"] == "1"
    assert fill["save_confirmed"] and fill["save_receipt_id"] == save["id"]
    for key in (
        order.id,
        registered["receipt_key"],
        order.source_request_id,
        fill["fill_id"],
        row["batch_ids"][0],
        bid,
        "batch1",
        save["id"],
        save["sha256"],
    ):
        chain = rig.service.trace(key)
        assert chain["registrations"][0]["order_id"] == order.id
        assert chain["batches"][0]["save_receipt"] == save
    assert rig.service.market.order_observation(order.id)["filled"] == 1


@pytest.mark.parametrize(
    "change", ["revoked", "revision", "budget", "external_revision", "token_revoked"]
)
def test_authority_rechecked_before_publish_without_financial_mutation(rig, change):
    source = (
        rig.external()
        if change in ("external_revision", "token_revoked")
        else rig.actor
    )
    order, _ = rig.place(scope=source)
    bid, scope = rig.prepare(order, scope=source)
    before = rig.service.market.fingerprint()
    if change == "revoked":
        rig.grant(rig.country, actions=())
    if change == "revision":
        rig.grant(rig.country, revision=2)
    if change == "budget":
        rig.service.configure_budget(rig.country, rig.budget, source_caps={})
    if change == "external_revision":
        rig.store.put(
            "byoa_action_grant_revisions/" + DATA["campaign"],
            str(rig.country) + "/" + PLACE,
            2,
        )
    if change == "token_revoked":
        token = rig.store.get("byoa_tokens", "token-a")
        token["revoked_at"] = "now"
        rig.store.put("byoa_tokens", "token-a", token)
    with pytest.raises(LedgerError, match="batch_authority_changed"):
        rig.publish(bid, scope)
    assert rig.service.market.fingerprint() == before


def test_source_caps_and_empire_aggregate_both_apply(rig):
    a = rig.external("a")
    b = rig.external("b")
    rig.service.configure_budget(
        rig.country,
        replace(rig.budget, max_window_cash=D(50)),
        source_caps={
            Source(**a.source.model_dump()).principal_key: D(30),
            Source(**b.source.model_dump()).principal_key: D(30),
        },
    )
    rig.place("a1", scope=a, q=2)
    with pytest.raises(LedgerError, match="source_window_budget_exceeded"):
        rig.place("a2", scope=a, q=2)
    rig.place("b1", scope=b, q=2)
    with pytest.raises(LedgerError, match="window_budget_exceeded"):
        rig.place("b2", scope=b, q=2)


def test_revoked_token_invalidates_only_its_orders_and_releases_logical_reservation(
    rig,
):
    a = rig.external("a")
    b = rig.external("b")
    one, _ = rig.place("a1", scope=a)
    two, _ = rig.place("b1", scope=b)
    token = rig.store.get("byoa_tokens", "a")
    token["revoked_at"] = "now"
    rig.store.put("byoa_tokens", "a", token)
    before = rig.service.market.ledger.fingerprint()
    assert rig.service.order_observation(one.id)["status"] == "logically_invalid"
    assert rig.service.order_observation(two.id)["status"] == "registered"
    assert rig.service.market.ledger.fingerprint() == before
    rig.place("b2", scope=b)
    assert (
        one.id in rig.service.market.invalid_orders
        and two.id not in rig.service.market.invalid_orders
    )


def test_same_empire_different_token_cannot_take_over_request_id(rig):
    a = rig.external("a")
    b = rig.external("b")
    rig.place("shared", scope=a)
    with pytest.raises(LedgerError, match="request_source_mismatch"):
        rig.place("shared", scope=b)


def test_same_request_payload_returns_one_registration_and_conflicting_payload_rejects(
    rig,
):
    order, receipt = rig.place("repeat")
    again = rig.service.register_order(
        "repeat", rig.actor, rig.window, order, grant_epoch=rig.service.epoch
    )
    assert again == receipt and len(rig.service.order_records) == 1
    with pytest.raises(LedgerError, match="idempotency_conflict"):
        rig.service.register_order(
            "repeat",
            rig.actor,
            rig.window,
            replace(order, quantity=4),
            grant_epoch=rig.service.epoch,
        )


def test_existing_byoa_grant_mutator_durably_revisions_revoke_and_reenable(rig):
    from iag.platform.byoa import BYOAService
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

    action = next(iter(PRODUCT_ACTIONS))
    rig.platform.session_id = DATA["campaign"]
    rig.grant(0, actions=(action,))
    byoa = BYOAService(rig.platform)
    byoa._context = lambda: ({"country_id": 0}, None)
    byoa._require_managed = lambda *args: None
    for enabled in (True, False, True):
        byoa.manage_grants(
            "POST", None, {"country_id": 0, "action_type": action, "enabled": enabled}
        )
    assert (
        rig.store.get("byoa_action_grant_revisions/" + DATA["campaign"], "0/" + action)
        == 3
    )


def test_cancel_preservation_right_but_only_original_token_and_system_write(rig):
    a = rig.external("a")
    b = rig.external("b")
    order, _ = rig.place(scope=a)
    rig.grant(rig.country, actions=(), revision=2)
    with pytest.raises(LedgerError, match="order_source_mismatch"):
        rig.service.prepare(
            "wrongcancel",
            rig.window,
            cancel_order=order.id,
            scopes=(b,),
            capacities=rig.caps(),
        )
    bid, scope = rig.service.prepare(
        "cancel", rig.window, cancel_order=order.id, scopes=(a,), capacities=rig.caps()
    )
    rig.publish(bid, scope)
    rig.proof(bid)
    assert rig.service.market.order_observation(order.id)["remaining"] == 0


@pytest.mark.parametrize(
    "case", ["old_save", "new_save", "same_save", "other_branch", "cold_restart"]
)
def test_world_regrant_invalidates_scope_order_instruction_batch(rig, case):
    order, _ = rig.place()
    bid, scope = rig.prepare(order)
    old_epoch = rig.service.epoch
    old_actor = rig.actor
    if case == "cold_restart":
        rig.service = FinancePlatform(
            rig.platform,
            Market.from_record(rig.market.to_record()),
            test_instance=True,
            limits=rig.limits,
        )
    else:
        rig.service.world_changed()
    with pytest.raises(LedgerError, match="world_regrant_required"):
        rig.publish(bid, scope)
    if case == "other_branch":
        rig.service.market = rig.market.fork(2)
        # explicit reconciled checkpoint, no missed-month catch-up or payments
        rig.service.market.state = replace(rig.service.market.state, status="active")
    if case != "cold_restart":
        generation = 1 if case == "other_branch" else 2
        rig.controller = rig.scope(
            0,
            generation=generation,
            world=10 if case in ("same_save", "other_branch") else 11,
        )
    rig.window = rig.window_for(rig.controller)
    rig.confirm()
    with pytest.raises(LedgerError, match="invalid_system_scope|batch_not_publishable"):
        rig.publish(bid, scope)
    with pytest.raises(LedgerError, match="stale_order_scope|stale_order_instruction"):
        rig.service.register_order(
            "old",
            old_actor,
            rig.window,
            replace(order, id="old", source_request_id="old"),
            grant_epoch=old_epoch,
        )
    assert not rig.service.market.ledger.fills
    assert rig.service.epoch > old_epoch


def test_whole_batch_late_failure_and_bounds_zero_mutation(rig):
    first, _ = rig.place()
    second, _ = rig.place("other", q=1)
    before = rig.market.fingerprint()
    with pytest.raises(LedgerError, match="overfill"):
        rig.service.prepare(
            "bad",
            rig.window,
            instructions=(
                FillInstruction(first.id, 1, D(10)),
                FillInstruction(second.id, 2, D(10)),
            ),
            scopes=(rig.actor,),
            capacities=rig.caps(),
        )
    assert rig.market.fingerprint() == before and not rig.service.records
    rig.service.limits = BatchLimits(1, 1, 1, 1)
    with pytest.raises(LedgerError, match="batch_limit_exceeded"):
        rig.prepare(first)
    assert rig.market.fingerprint() == before


def test_new_cash_or_capacity_observation_requires_new_preflight(rig):
    order, _ = rig.place()
    bid, scope = rig.prepare(order)
    state = rig.service.projection(rig.service.market)
    state["cash"] = {**state["cash"], order.account: "1"}
    with pytest.raises(LedgerError, match="stale_financial_observation"):
        rig.service.publish(
            bid,
            scope,
            rig.window,
            lambda row: "accepted",
            current_projection=state,
            capacities=rig.caps(),
        )


@pytest.mark.parametrize(
    "load", ["old_save", "new_save", "same_save", "other_branch", "cold_restart"]
)
def test_real_checkpoint_regrant_then_fresh_batch_without_repaying(rig, load):
    order, _ = rig.place(q=3)
    old_book = Market.from_record(rig.service.market.to_record())
    bid, scope = rig.prepare(order)
    rig.publish(bid, scope)
    rig.proof(bid)
    new_book = Market.from_record(rig.service.market.to_record())
    pending, old_scope = rig.prepare(order, name="next")
    restored = old_book if load == "old_save" else new_book
    if load == "other_branch":
        restored = restored.fork(2)
    rig.service.world_changed()
    if load == "cold_restart":
        rig.service = FinancePlatform(
            rig.platform, restored, test_instance=True, limits=rig.limits
        )
    generation = 1 if load == "other_branch" else 2
    rig.controller = rig.scope(0, generation=generation)
    rig.actor = rig.scope(rig.country, generation=generation)
    rig.window = rig.window_for(rig.controller)
    if load == "other_branch":
        system, win = rig.service._engine_system(rig.window)
        restored.reconnect(
            Request("loaded-branch", restored.revision, system.permission_revision, 2),
            system,
            win,
            observed_financial_state=restored.financial_state(),
            country_cash={
                a.id: restored.ledger.cash.get(a.id)
                for a in restored.ledger.accounts.values()
                if a.kind == "country"
            },
            source_save_hash="branch-save",
        )
    expected = rig.service.projection(restored)
    rig.service.confirm_world(
        rig.controller,
        rig.window,
        source_save_hash=load,
        observed_projection=expected,
        restored_market=restored,
    )
    assert rig.service.projection(rig.service.market) == expected
    before = dict(rig.service.market.ledger.cash)
    with pytest.raises(LedgerError, match="invalid_system_scope|batch_not_publishable"):
        rig.publish(pending, old_scope)
    assert rig.service.market.ledger.cash == before
    next_id, new_scope = rig.prepare(order, name="fresh-after-" + load)
    rig.publish(next_id, new_scope)
    rig.proof(next_id)
    assert rig.service.market.ledger.cash[order.account] == before[order.account] - 10
    assert len(rig.service.market.ledger.fills) == (1 if load == "old_save" else 2)


def test_future_order_history_survives_old_save_without_becoming_current_orders(rig):
    order, _ = rig.place("past")
    old = Market.from_record(rig.service.market.to_record())
    future, _ = rig.place("future")
    rig.service.confirm_world(
        rig.controller,
        rig.window,
        source_save_hash="older",
        restored_market=old,
        observed_projection=rig.service.projection(old),
    )
    assert (
        rig.service.trace("future", viewer=rig.actor)["registrations"][0]["order_id"]
        == future.id
    )
    rig.place("new-after-reload")
    assert future.id not in rig.service.market.ledger.orders
    assert order.id in rig.service.market.ledger.orders


def test_unknown_freezes_no_retry_then_matching_save_resolves(rig):
    order, _ = rig.place()
    bid, scope = rig.prepare(order)
    before = rig.market.fingerprint()

    def lost(row):
        raise OSError("disconnected after dispatch")

    with pytest.raises(OSError):
        rig.publish(bid, scope, lost)
    with pytest.raises(LedgerError, match="unknown_financial_outcome_frozen"):
        rig.publish(bid, scope)
    assert rig.market.fingerprint() == before
    rig.proof(bid)
    assert not rig.service.frozen and len(rig.service.market.ledger.fills) == 1


def test_pending_save_blocks_later_registration_or_second_publication(rig):
    order, _ = rig.place()
    bid, scope = rig.prepare(order)
    second, scope2 = rig.prepare(order, name="parallel-prepared")
    rig.publish(bid, scope)
    with pytest.raises(LedgerError, match="batch_verification_pending"):
        rig.place("must-not-be-lost")
    with pytest.raises(LedgerError, match="batch_verification_pending"):
        rig.publish(second, scope2)
    rig.proof(bid)
    with pytest.raises(LedgerError, match="stale_batch"):
        rig.publish(second, scope2)


def test_s4_whole_energy_trade_rule_does_not_round_observed_stockpiles(rig):
    order, _ = rig.place(side="sell", q=1, price=D("0.5"))
    before = rig.service.market.fingerprint()
    with pytest.raises(LedgerError, match="fractional_market_amount_unsupported"):
        rig.prepare(order, price=D("0.5"), issuers=(rig.issuer_scope,))
    assert rig.service.market.fingerprint() == before


def test_save_mismatch_freezes_without_publishing(rig):
    order, _ = rig.place()
    bid, scope = rig.prepare(order)
    rig.publish(bid, scope)
    before = rig.market.fingerprint()
    with pytest.raises(LedgerError, match="save_proof_mismatch"):
        rig.service.confirm_by_save(
            bid, source_save_hash="hash", marker="wrong", observed_projection={}
        )
    assert rig.service.frozen and rig.service.market.fingerprint() == before


def test_no_terms_no_stockpile_debit_even_when_system_enabled(rig):
    rig.store.put(rig.service.ns, "issuer/" + rig.sid, None)
    order, _ = rig.place(side="sell", q=1, reference=D(10))
    with pytest.raises(LedgerError, match="issuer_terms_missing"):
        rig.prepare(order)
    rig.service.configure_issuer_terms(
        rig.issuer_scope, rig.window, rig.sid, allow_issue=True
    )
    with pytest.raises(LedgerError, match="issuer_buyback_not_authorized"):
        rig.prepare(order)


def test_live_buyback_requires_issuers_own_grant_and_budget(rig):
    order, _ = rig.place(side="sell", q=1)
    bid, scope = rig.prepare(order, issuers=(rig.issuer_scope,))
    cash = rig.market.ledger.cash[
        rig.market.ledger.securities[rig.sid].treasury_account
    ]
    rig.publish(bid, scope)
    rig.proof(bid)
    assert (
        rig.service.market.ledger.cash[
            rig.market.ledger.securities[rig.sid].treasury_account
        ]
        == cash - 10
    )


def test_retained_buyback_leaves_ordinary_issuer_inventory_unchanged(rig):
    system, window = rig.service._engine_system(rig.window)
    rig.market.fund_estate(
        Request("reserve", rig.market.revision, system.permission_revision),
        system,
        window,
        rig.sid,
        D(10),
    )
    rig.service.configure_issuer_terms(
        rig.issuer_scope, rig.window, rig.sid, allow_issue=True, retained_buyback=True
    )
    rig.grant(rig.issuer, actions=())
    order, _ = rig.place(side="sell", q=1)
    treasury = rig.market.ledger.securities[rig.sid].treasury_account
    before = rig.market.ledger.cash[treasury]
    bid, scope = rig.prepare(order)
    rig.publish(bid, scope)
    rig.proof(bid)
    assert rig.service.market.ledger.cash[treasury] == before
    assert rig.service.market.ledger.cash[rig.market.estate_account(rig.sid)] == 0


def test_reserving_estate_requires_issuer_action_and_budget_then_save_proof(rig):
    rig.service.configure_issuer_terms(
        rig.issuer_scope, rig.window, rig.sid, retained_buyback=True
    )
    treasury = rig.market.ledger.securities[rig.sid].treasury_account
    before = rig.market.ledger.cash[treasury]
    rig.grant(rig.issuer, actions=(ISSUE,))
    with pytest.raises(LedgerError, match="issuer_funding_not_authorized"):
        rig.service.prepare(
            "fund",
            rig.window,
            reserve_security=rig.sid,
            reserve_amount=D(10),
            issuer_scopes=(rig.issuer_scope,),
            capacities=rig.caps(),
        )
    rig.grant(rig.issuer, revision=2)
    bid, scope = rig.service.prepare(
        "fund",
        rig.window,
        reserve_security=rig.sid,
        reserve_amount=D(10),
        issuer_scopes=(rig.issuer_scope,),
        capacities=rig.caps(),
    )
    assert rig.market.ledger.cash[treasury] == before
    rig.publish(bid, scope)
    rig.proof(bid)
    assert rig.service.market.ledger.cash[treasury] == before - 10
    assert rig.service.market.ledger.cash[rig.market.estate_account(rig.sid)] == 10


def test_issuer_budget_security_allowlist_covers_terms_and_reserving_cash(rig):
    rig.service.configure_issuer_terms(
        rig.issuer_scope, rig.window, rig.sid, retained_buyback=True
    )
    source = Source(**rig.issuer_scope.source.model_dump())
    rig.service.configure_budget(
        rig.issuer,
        replace(rig.budget, securities=()),
        source_caps={source.principal_key: D(100000)},
    )
    with pytest.raises(LedgerError, match="issuer_terms_not_authorized"):
        rig.service.configure_issuer_terms(
            rig.issuer_scope, rig.window, rig.sid, allow_issue=True
        )
    with pytest.raises(LedgerError, match="issuer_funding_not_authorized"):
        rig.service.prepare(
            "fund",
            rig.window,
            reserve_security=rig.sid,
            reserve_amount=D(10),
            issuer_scopes=(rig.issuer_scope,),
            capacities=rig.caps(),
        )


def test_issuer_funding_and_investment_orders_share_empire_and_source_caps(rig):
    source = Source(**rig.issuer_scope.source.model_dump())
    rig.service.configure_budget(
        rig.issuer,
        replace(rig.budget, max_window_cash=D(30)),
        source_caps={source.principal_key: D(30)},
    )
    rig.service.configure_issuer_terms(
        rig.issuer_scope, rig.window, rig.sid, retained_buyback=True
    )
    order = Order(
        "issuer-investment",
        rig.market.ledger.securities[rig.sid].issuer_account,
        rig.legacy.slot_securities[2],
        "buy",
        2,
        D(10),
        rig.window.window_id,
        "issuer-investment",
    )
    rig.service.register_order(
        "issuer-investment",
        rig.issuer_scope,
        rig.window,
        order,
        grant_epoch=rig.service.epoch,
    )
    with pytest.raises(LedgerError, match="issuer_funding_not_authorized"):
        rig.service.prepare(
            "over-combined-budget",
            rig.window,
            reserve_security=rig.sid,
            reserve_amount=D(20),
            issuer_scopes=(rig.issuer_scope,),
            capacities=rig.caps(),
        )


def test_retained_shortfall_does_not_fall_back_to_national_stockpile(rig):
    rig.service.configure_issuer_terms(
        rig.issuer_scope, rig.window, rig.sid, retained_buyback=True
    )
    order, _ = rig.place(side="sell", q=1)
    with pytest.raises(
        LedgerError, match="account_missing|cash_balance_unknown|negative_cash"
    ):
        rig.prepare(order)


def test_issuer_grant_revocation_after_prepare_prevents_stockpile_debit(rig):
    order, _ = rig.place(side="sell", q=1)
    bid, scope = rig.prepare(order, issuers=(rig.issuer_scope,))
    before = rig.service.market.fingerprint()
    rig.grant(rig.issuer, actions=(PLACE, ISSUE), revision=2)
    with pytest.raises(LedgerError, match="batch_authority_changed"):
        rig.publish(bid, scope)
    assert rig.service.market.fingerprint() == before


def test_issuance_terms_ceiling_checked_before_any_batch_record(rig):
    terms = rig.store.get(rig.service.ns, "issuer/" + rig.sid)
    terms["max_outstanding"] = rig.market.ledger.securities[rig.sid].issued
    rig.store.put(rig.service.ns, "issuer/" + rig.sid, terms)
    order, _ = rig.place()
    with pytest.raises(LedgerError, match="issuance_terms_exceeded"):
        rig.prepare(order)
    assert not rig.service.records


def test_external_projection_does_not_export_other_country_or_source_intent(rig):
    a = rig.external("a")
    b = rig.external("b")
    order, _ = rig.place(scope=a)
    other, _ = rig.place("other-source", scope=b)
    bid, scope = rig.service.prepare(
        "two",
        rig.window,
        instructions=(
            FillInstruction(order.id, 1, D(10)),
            FillInstruction(other.id, 1, D(10)),
        ),
        scopes=(a, b),
        capacities=rig.caps(),
    )
    rig.publish(bid, scope)
    rig.proof(bid)
    result = rig.service.trace(bid, viewer=a)
    assert len(result["batches"][0]["fills"]) == 1
    assert "candidate" not in result["batches"][0] and "scopes" not in json.dumps(
        result
    )
    wrong = rig.scope(0)
    assert rig.service.trace(bid, viewer=wrong) == {"registrations": [], "batches": []}


def test_exit_receipts_each_have_explicit_loss_and_recover_from_store(rig):
    system, window = rig.service._engine_system(rig.window)
    rig.market.fund_estate(
        Request("reserve", rig.market.revision, system.permission_revision),
        system,
        window,
        rig.sid,
        D(5),
    )
    rig.market.security_event(
        Request("annex", rig.market.revision, system.permission_revision),
        system,
        window,
        rig.sid,
        "issuer_annexed",
        source_save_hash="annex-save",
    )
    bid, scope = rig.service.prepare(
        "exit",
        rig.window,
        exit_security=rig.sid,
        reference_price=D(10),
        reference_source="valuation-save",
        capacities=rig.caps(),
    )
    rig.publish(bid, scope)
    rig.proof(bid)
    receipts = rig.service.records[bid]["receipt"]["exit_receipts"]
    assert receipts and sum(D(r["amount"]) for r in receipts) == 5
    for r in receipts:
        assert D(r["loss_amount"]) == D(r["reference_value"]) - D(r["amount"])
    restored = FinancePlatform(
        rig.platform,
        Market.from_record(rig.service.market.to_record()),
        test_instance=True,
        limits=rig.limits,
    )
    assert (
        restored.trace(receipts[0]["corporate_action_id"])["batches"][0]["receipt"][
            "exit_receipts"
        ]
        == receipts
    )


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("paused", False, "game_not_paused"),
        ("sticky_multiplayer_lock", True, "multiplayer_locked"),
        ("ironman", True, "ironman_unsupported"),
    ],
)
def test_negative_window_refuses_even_duplicate_post(rig, field, value, code):
    order, _ = rig.place()
    rig.prepare(order)
    rig.window = replace(rig.window, **{field: value})
    with pytest.raises(LedgerError, match=code):
        rig.prepare(order)
