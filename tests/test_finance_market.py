"""Offline S-4b scenarios on a real S-3 month-end; no game or Native client."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal as D
import json
from pathlib import Path
import unittest

from iag.finance.authorization import (Authority, Budget, CANCEL, PLACE, SETTLE,
    Request, ScopeBinding, Source, Window, check_cancel_order, check_place_order, check_settlement)
from iag.finance.ledger import Ledger, LedgerError, Order, stable_id
from iag.finance.legacy_adapter import migrate_s3
from iag.finance.market import FillInstruction, Market, allocate_estate, digest

FIXTURE = json.loads((Path(__file__).parent / "fixtures/finance/s3_real_months.json").read_text(encoding="utf-8"))["cases"][0]
SYSTEM = Source("platform", "finance_system", None)
PLAYER = Source("platform", "player", None)


class Scenario(unittest.TestCase):
    def setUp(self):
        self.case = deepcopy(FIXTURE)
        legacy = migrate_s3(self.case["campaign"], 1, self.case["after"]["countries"], self.case["catalog"])
        self.market = Market(legacy.ledger)
        self.accounts = legacy.country_accounts
        self.securities = legacy.slot_securities
        self.owner = self.accounts["16777218"]
        self.sid = self.securities[1]
        self.system = self.authority(0, SYSTEM, actions=(SETTLE,))
        self.actor = self.authority(16777218)
        self.peers = [self.system.scope, self.actor.scope]
        self.window_id = "2200.04.01"
        self.market.activate(self.req("activate"), self.system, self.window())

    def authority(self, country, source=None, *, actions=(PLACE,), revision=1, budget=True):
        source = source or Source("platform", "economy-" + str(country), "economy")
        scope = ScopeBinding(self.case["campaign"], country, digest(("identity", country)), source,
                             "local_player" if country == 0 else "managed_empire", 1, 0 if country == 0 else 1,
                             connection_country_id=country)
        limits = Budget(100, D(100000), D(100000), 1000, tuple(self.securities.values())) if budget else None
        return Authority(country, revision, actions, scope, limits)

    def req(self, name, authority=None, *, market=None):
        market = market or self.market
        return Request(name, market.revision, (authority or self.system).permission_revision, market.ledger.active_branch)

    def window(self, authority=None, *, paused=True, window_id=None, peers=()):
        authority = authority or self.system
        return Window(window_id or self.window_id, authority.scope, paused=paused,
                      participant_bindings=tuple(dict.fromkeys((*self.peers, *peers))))

    def order(self, name, *, authority=None, side="buy", quantity=3, price=D(10), security=None):
        authority = authority or self.actor
        account = self.accounts[str(authority.country_id)]
        return Order(stable_id(self.case["campaign"], self.market.ledger.active_branch, "order",
                              authority.scope.source.principal_id + "/" + name), account, security or self.sid,
                     side, quantity, price, self.window_id, name)

    def place(self, name="order", *, authority=None, side="buy", quantity=3, price=D(10), security=None):
        authority = authority or self.actor
        order = self.order(name, authority=authority, side=side, quantity=quantity, price=price, security=security)
        request = self.req(name, authority)
        receipt = self.market.register_order(request, authority, self.window(authority), order)
        return order, receipt

    def capacities(self):
        return {a: D(1000000) for a, account in self.market.ledger.accounts.items() if account.kind == "country"}

    def fill(self, order, quantity, price=D(10), *, name="settle", authorities=None, capacities=None):
        authorities = authorities or (self.actor,)
        return self.market.settle(self.req(name), self.system, self.window(peers=tuple(a.scope for a in authorities)),
            (FillInstruction(order.id, quantity, price),), authorities=authorities,
            capacities=self.capacities() if capacities is None else capacities)

    def reject(self, function, code):
        before = self.market.fingerprint()
        with self.assertRaisesRegex(LedgerError, code):
            function()
        self.assertEqual(before, self.market.fingerprint())

    def event(self, trigger, *, security=None, **fields):
        return self.market.security_event(self.req(trigger + str(self.market.revision)), self.system, self.window(),
            security or self.sid, trigger, source_save_hash=self.case["after"]["sha256"], **fields)


class OrderReceiptTests(Scenario):
    def test_accepted_v1_real_journal_upcasts_without_resource_changes(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/finance/s4a_v1_journal.json").read_text(encoding="utf-8"))
        record = fixture["segment"]["ledger"]
        restored = Ledger.from_record(record)
        self.assertEqual(Ledger.v1_projection(restored.to_record()), record)
        self.assertEqual(restored.cash, {a: D(v) for a, v in record["cash"].items()})

    def test_reservations_and_missing_order_fields_reject_without_publish(self):
        self.place("reserved", quantity=2, price=D(100))
        order = self.order("overbudget", quantity=1, price=D(100))
        limited = replace(self.actor, budget=replace(self.actor.budget, max_window_cash=D(250)))
        self.reject(lambda: self.market.register_order(self.req("overbudget", limited), limited,
            self.window(limited), order), "window_budget_exceeded")
        bad = self.order("missingprice", price=None)
        self.reject(lambda: self.market.register_order(self.req("missingprice", self.actor), self.actor,
            self.window(self.actor), bad), "order_fields_missing")

    def test_register_only_then_two_actual_partial_fills(self):
        cash = dict(self.market.ledger.cash)
        positions = dict(self.market.ledger.positions)
        order, registered = self.place()
        self.assertEqual(registered["kind"], "order_registered")
        self.assertFalse(registered["save_confirmed"])
        self.assertEqual(cash, self.market.ledger.cash)
        self.assertEqual(positions, self.market.ledger.positions)
        self.assertEqual(self.market.order_observation(order.id)["status"], "registered")
        first = self.fill(order, 2, D(9))
        self.assertEqual(first["fills"][0]["kind"], "fill_recorded")
        self.assertEqual(first["fills"][0]["request_id"], "settle")
        self.assertEqual(first["fills"][0]["order_request_id"], "order")
        self.assertEqual(registered["request_id"], "order")
        self.assertFalse(first["fills"][0]["save_confirmed"])
        self.assertEqual(self.market.fill_receipt(first["fills"][0]["fill_id"]), first["fills"][0])
        self.assertEqual(self.market.order_observation(order.id)["status"], "partially_filled")
        self.fill(order, 1, D(10), name="settle2")
        observed = self.market.order_observation(order.id)
        self.assertEqual((observed["filled"], observed["remaining"], observed["average_numerator"], observed["average_denominator"]), (3, 0, D(28), 3))
        self.assertEqual(self.market.receipt(registered["receipt_key"]), registered)

    def test_cancel_remainder_preserves_filled_part(self):
        order, _ = self.place()
        self.fill(order, 1)
        changed = replace(self.actor, actions=(), permission_revision=2, budget=None)
        window = self.window(changed, peers=(changed.scope,))
        result = self.market.cancel_order(self.req("cancel", changed), changed, self.system, window, order.id)
        self.assertEqual(result["cancelled_quantity"], 2)
        observation = self.market.order_observation(order.id)
        self.assertEqual((observation["filled"], observation["cancelled"], observation["remaining"]), (1, 2, 0))
        self.reject(lambda: self.fill(order, 1, name="fill_cancelled"), "overfill")

    def test_window_expiry_does_not_fill(self):
        order, _ = self.place()
        money = dict(self.market.ledger.cash)
        new = self.window(window_id="2200.05.01")
        self.market.open_window(self.req("next"), self.system, new)
        self.assertEqual(self.market.order_observation(order.id)["status"], "expired")
        self.assertEqual(money, self.market.ledger.cash)

    def test_gtc_is_reserved_not_implemented(self):
        order = replace(self.order("gtc"), time_in_force="gtc", expires_at="2201.01.01")
        self.reject(lambda: self.market.register_order(self.req("gtc", self.actor), self.actor, self.window(self.actor), order), "unsupported_risk_or_duration")

    def test_unpaused_submit_including_duplicate_does_not_queue(self):
        order = self.order("pause")
        request = self.req("pause", self.actor)
        bad = self.window(self.actor, paused=False)
        self.reject(lambda: self.market.register_order(request, self.actor, bad, order), "game_not_paused")
        receipt = self.market.register_order(request, self.actor, self.window(self.actor), order)
        self.reject(lambda: self.market.register_order(request, self.actor, bad, order), "game_not_paused")
        self.assertEqual(self.market.receipt(receipt["receipt_key"]), receipt)

    def test_receipt_reload_retry_and_conflict_do_not_pay_twice(self):
        order, _ = self.place()
        request = self.req("lost_ack")
        window = self.window()
        instructions = (FillInstruction(order.id, 1, D(10)),)
        authorities, caps = (self.actor,), self.capacities()
        result = self.market.settle(request, self.system, window, instructions, authorities=authorities, capacities=caps)
        restored = Market.from_record(json.loads(json.dumps(self.market.to_record())))
        before = restored.fingerprint()
        self.assertEqual(restored.receipt(result["receipt_key"]), result)
        self.assertEqual(restored.settle(request, self.system, window, instructions, authorities=authorities, capacities=caps), result)
        self.assertEqual(before, restored.fingerprint())
        with self.assertRaisesRegex(LedgerError, "idempotency_conflict"):
            restored.settle(request, self.system, window, (FillInstruction(order.id, 2, D(10)),), authorities=authorities, capacities=caps)
        self.assertEqual(before, restored.fingerprint())


class AuthorizationTests(Scenario):
    def test_three_pure_checks_and_managed_identity_matches_prepared_actor(self):
        order = self.order("checks", quantity=1)
        before = self.market.fingerprint()
        check_place_order(order, self.actor, self.window(self.actor), self.req("checks", self.actor),
            country_id=16777218, available_cash=self.market.ledger.cash[self.owner])
        revoked_placement = replace(self.actor, actions=(), budget=None)
        check_cancel_order(revoked_placement, self.window(self.actor), self.req("cancel", revoked_placement),
            country_id=16777218, origin=self.actor.scope.source)
        check_settlement(self.system, self.window(), self.req("system"), system_enabled=True)
        self.assertEqual(before, self.market.fingerprint())
        self.assertEqual(CANCEL, "finance.cancel_order")
        raw = {"schema_version": "ogas.execution_scope.v1", "kind": "managed_empire", "campaign_id": self.case["campaign"],
               "world_generation": 1, "claim_sequence": 1,
               "source": {"kind": "external_token", "principal_id": "token", "department": "economy"},
               "identity": {"build_id": "build", "sdk_fingerprint": "a" * 64, "process_id": 5,
                    "process_start_ticks": "1", "world_identity": 2, "instance_id": 3, "country_id": 0}}
        with self.assertRaisesRegex(LedgerError, "scope_mismatch"):
            ScopeBinding.from_execution_scope(raw, actor_country_id=16777218)
        raw["identity"]["country_id"] = 16777218
        binding = ScopeBinding.from_execution_scope(raw, actor_country_id=16777218)
        self.assertEqual(binding.actor_country_id, 16777218)
        self.assertEqual(binding.connection_country_id, 16777218)

    def test_revocation_is_immediate_and_cancel_needs_system_grant(self):
        order, _ = self.place()
        ledger = self.market.ledger.fingerprint()
        self.market.revoke(self.req("revoke"), PLAYER, country_id=self.actor.country_id, permission_revision=2)
        self.assertEqual(ledger, self.market.ledger.fingerprint())
        self.assertEqual(self.market.order_observation(order.id)["status"], "logically_invalid")
        self.reject(lambda: self.fill(order, 1), "order_logically_invalid")
        system_off = replace(self.system, actions=())
        owner = replace(self.actor, permission_revision=2, actions=(), budget=None)
        self.reject(lambda: self.market.cancel_order(self.req("cancel_off", owner), owner, system_off,
                    self.window(owner), order.id), "settlement_not_authorized")
        result = self.market.cancel_order(self.req("cancel_on", owner), owner, self.system, self.window(owner), order.id)
        self.assertEqual(result["cancelled_quantity"], 3)

    def test_external_token_revocation_only_its_origin(self):
        token_a = self.authority(16777218, Source("external_token", "token_a", "economy"))
        token_b = self.authority(16777218, Source("external_token", "token_b", None))
        self.peers.extend((token_a.scope, token_b.scope))
        a, _ = self.place("a", authority=token_a, quantity=1)
        b, _ = self.place("b", authority=token_b, quantity=1)
        self.market.revoke(self.req("revoke_a"), PLAYER, country_id=16777218,
                           principal=Source("external_token", "token_a", None))
        self.assertEqual(self.market.order_observation(a.id)["status"], "logically_invalid")
        self.assertEqual(self.market.order_observation(b.id)["status"], "registered")
        self.reject(lambda: self.fill(a, 1, authorities=(token_a,)), "order_logically_invalid")
        self.fill(b, 1, name="b_fill", authorities=(token_b,))
        self.market.flush_invalidated(self.req("flush"), self.system, self.window())
        self.assertEqual(self.market.order_observation(a.id)["status"], "cancelled")

    def test_wrong_empire_scope_source_or_permission(self):
        order = self.order("scope")
        wrong = replace(self.actor, country_id=1)
        self.reject(lambda: self.market.register_order(self.req("scope", wrong), wrong, self.window(wrong), order), "scope_mismatch")
        stale = replace(self.req("scope", self.actor), permission_revision=0)
        self.reject(lambda: self.market.register_order(stale, self.actor, self.window(self.actor), order), "permission_revision_mismatch")
        military = self.authority(16777218, Source("external_token", "mil", "military"))
        self.reject(lambda: self.market.register_order(self.req("scope", military), military, self.window(military), order), "outside_department_scope")
        invalid_claim = replace(self.actor, scope=replace(self.actor.scope, claim_sequence=0))
        self.reject(lambda: self.market.register_order(self.req("scope", invalid_claim), invalid_claim, self.window(invalid_claim), order), "scope_mismatch")

    def test_missing_budget_and_nonlong_risk_are_rejected(self):
        order = self.order("missing")
        missing = replace(self.actor, budget=None)
        self.reject(lambda: self.market.register_order(self.req("missing", missing), missing, self.window(missing), order), "budget_missing")
        risk = replace(self.actor, budget=replace(self.actor.budget, risk="short"))
        self.reject(lambda: self.market.register_order(self.req("missing", risk), risk, self.window(risk), order), "unsupported_risk_or_duration")

    def test_stale_sequence_and_changed_authority_have_no_effect(self):
        order, _ = self.place()
        old = replace(self.req("old"), market_revision=0)
        self.reject(lambda: self.market.settle(old, self.system, self.window(), (FillInstruction(order.id, 1, D(10)),),
                    authorities=(self.actor,), capacities=self.capacities()), "stale_revision")
        changed = replace(self.actor, permission_revision=2)
        self.reject(lambda: self.fill(order, 1, authorities=(changed,)), "order_authority_changed")

    def test_system_source_cannot_be_an_external_token(self):
        fake = self.authority(0, Source("external_token", "system_token", None), actions=(SETTLE,))
        self.reject(lambda: self.market.flush_invalidated(self.req("external_system", fake), fake,
                    self.window(fake)), "settlement_not_authorized")

    def test_multiplayer_ironman_and_build_gates(self):
        order = self.order("gates")
        for field, value, error in (("single_player", False, "multiplayer_locked"),
                ("sticky_multiplayer_lock", True, "multiplayer_locked"), ("ironman", True, "ironman_unsupported"),
                ("exact_build", False, "unknown_build")):
            with self.subTest(field=field):
                context = replace(self.window(self.actor), **{field: value})
                self.reject(lambda: self.market.register_order(self.req("gates", self.actor), self.actor, context, order), error)


class LifecycleTests(Scenario):
    def test_issuer_disappearance_closes_all_its_securities(self):
        countries = self.case["before"]["countries"]
        catalog = deepcopy(self.case["catalog"])
        catalog[2]["issuer"] = catalog[0]["issuer"]
        ledger = migrate_s3(self.case["campaign"], 1, countries, catalog).ledger
        self.market = Market(ledger)
        self.market.activate(self.req("other_initial"), self.system, self.window())
        result = self.event("issuer_extinct")
        self.assertEqual(set(result["affected_securities"]), {self.securities[1], self.securities[3]})
        self.assertTrue(all(self.market.ledger.securities[s].status == "closing" for s in result["affected_securities"]))

    def test_halt_keeps_positions_and_open_order_can_resume(self):
        order, _ = self.place()
        positions = dict(self.market.ledger.positions)
        self.event("data_missing")
        self.assertEqual(self.market.order_observation(order.id)["status"], "suspended")
        self.assertEqual(self.market.ledger.positions, positions)
        self.reject(lambda: self.fill(order, 1), "security_not_active")
        self.reject(lambda: self.market.resume_security(self.req("bad_resume"), self.system, self.window(), self.sid,
            data_available=True, quote_fresh=False, mapping_confirmed=True, issuer_exists=True, source_save_hash="save"), "resumption_conditions_missing")
        self.market.resume_security(self.req("resume"), self.system, self.window(), self.sid,
            data_available=True, quote_fresh=True, mapping_confirmed=True, issuer_exists=True, source_save_hash="save")
        self.assertEqual(self.market.ledger.securities[self.sid].status_version, 2)
        self.fill(order, 1)

    def test_ownership_change_updates_pool_not_issuer_or_assets(self):
        security = self.market.ledger.securities[self.sid]
        cash, positions = dict(self.market.ledger.cash), dict(self.market.ledger.positions)
        self.event("ownership_changed", asset_pool_version=1)
        current = self.market.ledger.securities[self.sid]
        self.assertEqual((current.issuer_account, current.asset_pool_version, current.status), (security.issuer_account, 1, "halted"))
        self.assertEqual(cash, self.market.ledger.cash)
        self.assertEqual(positions, self.market.ledger.positions)

    def test_missing_industry_is_not_confirmed_disappearance(self):
        self.event("industry_unknown")
        self.assertEqual(self.market.ledger.securities[self.sid].status, "halted")
        self.reject(lambda: self.event("industry_disappeared"), "industry_absence_unconfirmed")
        self.event("industry_disappeared", confirmed_absent=True)
        self.assertEqual(self.market.ledger.securities[self.sid].status, "closing")
        self.assertTrue(self.market.ledger.securities[self.sid].issuer_alive)

    def test_annexation_and_extinction_cancel_orders_keep_holdings(self):
        for trigger in ("issuer_annexed", "issuer_extinct"):
            with self.subTest(trigger=trigger):
                self.setUp()
                order, _ = self.place()
                positions = dict(self.market.ledger.positions)
                self.event(trigger)
                self.assertEqual(self.market.ledger.securities[self.sid].status, "closing")
                self.assertEqual(self.market.order_observation(order.id)["remaining"], 0)
                self.assertEqual(self.market.ledger.positions, positions)
                self.reject(lambda: self.market.fund_estate(self.req("postdeath"), self.system, self.window(), self.sid, D(10)), "estate_funding_closed")

    def test_drain_then_off_preserves_unsold_positions(self):
        order, _ = self.place()
        positions, cash = dict(self.market.ledger.positions), dict(self.market.ledger.cash)
        self.market.begin_drain(self.req("drain"), self.system, self.window())
        self.assertEqual(self.market.state.status, "draining")
        self.assertEqual(self.market.order_observation(order.id)["status"], "cancelled")
        self.reject(lambda: self.place("while_draining"), "market_not_active")
        self.market.finish_drain(self.req("finish"), self.system, self.window())
        self.assertEqual(self.market.state.status, "off")
        self.assertEqual(positions, self.market.ledger.positions)
        self.assertEqual(cash, self.market.ledger.cash)

    def test_hard_off_does_not_write_cancellation_or_cash(self):
        order, _ = self.place()
        ledger = self.market.ledger.fingerprint()
        self.market.hard_off(self.req("hard"), PLAYER)
        self.assertEqual(self.market.state.status, "off")
        self.assertEqual(ledger, self.market.ledger.fingerprint())
        self.assertEqual(self.market.order_observation(order.id)["status"], "logically_invalid")
        self.reject(lambda: self.market.flush_invalidated(self.req("off_flush"), self.system, self.window()), "settlement_not_authorized")


class ExitTests(Scenario):
    def close(self, *, funds=D(5), trigger="issuer_annexed"):
        if funds:
            self.market.fund_estate(self.req("fund"), self.system, self.window(), self.sid, funds)
        self.event(trigger)
        return self.market.settle_exit(self.req("exit"), self.system, self.window(), self.sid,
            reference_price=D(10), reference_source=self.case["after"]["sha256"])

    def test_funded_proportional_exit_is_conserved_and_annexer_untouched(self):
        annexer = self.accounts["16777219"]
        untouched = self.market.ledger.cash[annexer]
        total = sum(self.market.ledger.cash.values())
        result = self.close()
        self.assertEqual(sum(result["allocations"].values()), 5)
        self.assertEqual(result["allocations"], allocate_estate({a: 1 for a in result["allocations"]}, 5))
        self.assertEqual(total, sum(self.market.ledger.cash.values()))
        self.assertEqual(self.market.ledger.cash[annexer], untouched)
        self.assertEqual(self.market.ledger.cash[self.market.estate_account(self.sid)], 0)
        self.assertEqual(self.market.ledger.securities[self.sid].issued, 0)
        self.assertEqual(result["status"], "defaulted")
        self.assertEqual(sum(D(v) for v in result["losses"].values()), 85)
        self.assertFalse(result["save_confirmed"])

    def test_zero_estate_extinction_records_loss_without_phantom_payments(self):
        money = sum(self.market.ledger.cash.values())
        result = self.close(funds=D(0), trigger="issuer_extinct")
        self.assertEqual(result["distributed"], "0")
        self.assertEqual(sum(self.market.ledger.cash.values()), money)
        self.assertEqual(sum(D(v) for v in result["losses"].values()), 90)

    def test_enough_funds_delists_and_withdrawal_has_capacity_gate(self):
        self.close(funds=D(90))
        self.assertEqual(self.market.ledger.securities[self.sid].status, "delisted")
        holder = self.owner
        balance = self.market.ledger.cash[holder]
        self.reject(lambda: self.market.withdraw_exit_credit(self.req("full"), self.system, self.window(), self.sid, holder,
                    capacities={holder: balance}), "receive_cap")
        self.reject(lambda: self.market.withdraw_exit_credit(self.req("missing_cap"), self.system, self.window(), self.sid, holder,
                    capacities={}), "capacity_missing")
        self.market.withdraw_exit_credit(self.req("withdraw"), self.system, self.window(), self.sid, holder,
                    capacities={holder: balance + 10})
        self.assertEqual(self.market.ledger.cash[holder], balance + 10)

    def test_loss_finalization_is_terminal_and_cannot_reopen_old_security(self):
        self.close()
        self.event("finalize_default")
        self.assertEqual(self.market.ledger.securities[self.sid].status, "delisted")
        self.reject(lambda: self.market.resume_security(self.req("resurrect"), self.system, self.window(), self.sid,
            data_available=True, quote_fresh=True, mapping_confirmed=True, issuer_exists=True, source_save_hash="save"), "resumption_conditions_missing")

    def test_exit_requires_known_valuation_no_silent_zero(self):
        self.event("issuer_annexed")
        self.reject(lambda: self.market.settle_exit(self.req("missing_price"), self.system, self.window(), self.sid,
                    reference_price=None, reference_source=None), "exit_valuation_missing")

    def test_largest_remainder_and_integer_rules(self):
        self.assertEqual(allocate_estate({"c": 1, "a": 1, "b": 1}, 2), {"c": 0, "a": 1, "b": 1})
        allocation = allocate_estate({"a": 2, "b": 3, "c": 5}, 17)
        self.assertEqual(sum(allocation.values()), 17)
        with self.assertRaisesRegex(LedgerError, "invalid_estate_allocation"):
            allocate_estate({"a": 1}, -1)


class RecoveryTests(Scenario):
    def test_same_window_reconnect_rebinds_current_scope_not_old_submit(self):
        order, _ = self.place()
        self.market.begin_recovery(self.req("disconnect"), SYSTEM)
        self.market.reconnect(self.req("reconnect"), self.system, self.window(),
            observed_financial_state=self.market.financial_state(), country_cash=self.cash_observation(), source_save_hash="save")
        current_actor = replace(self.actor, scope=replace(self.actor.scope, identity_hash=digest("new_native_world"), world_generation=2, claim_sequence=2))
        self.peers.append(current_actor.scope)
        self.fill(order, 1, name="fresh_fill", authorities=(current_actor,))
        self.assertEqual(self.market.order_observation(order.id)["filled"], 1)

    def test_old_branch_request_is_rejected_after_explicit_reconciliation(self):
        order, _ = self.place()
        old_request = self.req("old")
        fork = self.market.fork(2)
        req = self.req("fork_reconcile", market=fork)
        fork.reconnect(req, self.system, self.window(), observed_financial_state=fork.financial_state(),
            country_cash={a.id: fork.ledger.cash.get(a.id) for a in fork.ledger.accounts.values() if a.kind == "country"}, source_save_hash="restored_save")
        before = fork.fingerprint()
        with self.assertRaisesRegex(LedgerError, "stale_branch"):
            fork.settle(old_request, self.system, self.window(), (FillInstruction(order.id, 1, D(10)),),
                authorities=(self.actor,), capacities=self.capacities())
        self.assertEqual(before, fork.fingerprint())

    def cash_observation(self):
        return {a.id: self.market.ledger.cash.get(a.id) for a in self.market.ledger.accounts.values() if a.kind == "country"}

    def test_offline_days_expire_orders_and_refresh_cash_without_catchup(self):
        order, _ = self.place()
        self.market.begin_recovery(self.req("offline"), SYSTEM)
        observed = self.market.financial_state()
        cash = self.cash_observation()
        cash[self.owner] += D(7)
        count = len(self.market.ledger.corporate_actions)
        result = self.market.reconnect(self.req("reconnect"), self.system, self.window(window_id="2201.04.01"),
            observed_financial_state=observed, country_cash=cash, source_save_hash="confirmed_save")
        self.assertEqual(result["catchup_months"], 0)
        self.assertEqual(self.market.order_observation(order.id)["status"], "expired")
        self.assertEqual(len(self.market.ledger.corporate_actions), count)
        self.assertEqual(self.market.ledger.cash[self.owner], cash[self.owner])

    def test_reconciliation_missing_fields_or_changed_rights_rejects(self):
        self.market.begin_recovery(self.req("offline"), SYSTEM)
        observed, cash = self.market.financial_state(), self.cash_observation()
        bad = deepcopy(observed)
        bad["issued"][self.sid] += 1
        self.reject(lambda: self.market.reconnect(self.req("wrong"), self.system, self.window(),
            observed_financial_state=bad, country_cash=cash, source_save_hash="save"), "reconciliation_mismatch")
        del cash[self.owner]
        self.reject(lambda: self.market.reconnect(self.req("missing"), self.system, self.window(),
            observed_financial_state=observed, country_cash=cash, source_save_hash="save"), "reconciliation_fields_missing")

    def test_hard_off_reopen_requires_explicit_flag_and_retains_holdings(self):
        positions = dict(self.market.ledger.positions)
        self.market.hard_off(self.req("hard"), PLAYER)
        self.reject(lambda: self.market.activate(self.req("shortcut"), self.system, self.window()), "recovery_required")
        self.reject(lambda: self.market.reconnect(self.req("read"), self.system, self.window(),
            observed_financial_state=self.market.financial_state(), country_cash=self.cash_observation(), source_save_hash="save"), "explicit_reopen_required")
        self.market.reconnect(self.req("reopen"), self.system, self.window(),
            observed_financial_state=self.market.financial_state(), country_cash=self.cash_observation(), source_save_hash="save", reopen=True)
        self.assertEqual(self.market.state.status, "active")
        self.assertEqual(self.market.ledger.positions, positions)

    def test_restored_save_fork_rejects_old_request_and_no_repayment(self):
        order, _ = self.place()
        old = self.req("old_fill")
        before_payment = Market.from_record(json.loads(json.dumps(self.market.to_record())))
        self.fill(order, 1)
        fork = before_payment.fork(2)
        cash = dict(fork.ledger.cash)
        with self.assertRaises(LedgerError):
            fork.settle(old, self.system, self.window(), (FillInstruction(order.id, 1, D(10)),),
                        authorities=(self.actor,), capacities=self.capacities())
        self.assertEqual(fork.ledger.cash, cash)
        self.assertEqual(fork.ledger.securities, before_payment.ledger.securities)


class NetBatchTests(Scenario):
    def test_late_leg_failure_rejects_earlier_valid_fill_and_all_receipts(self):
        order, _ = self.place()
        self.reject(lambda: self.market.settle(self.req("late_failure"), self.system, self.window(),
            (FillInstruction(order.id, 1, D(10)), FillInstruction(order.id, 3, D(10))),
            authorities=(self.actor,), capacities=self.capacities()), "overfill")
        self.assertEqual(self.market.order_observation(order.id)["filled"], 0)

    def test_exit_ack_loss_retry_and_new_request_cannot_double_distribute(self):
        self.market.fund_estate(self.req("fund"), self.system, self.window(), self.sid, D(5))
        self.event("issuer_annexed")
        request = self.req("exit")
        receipt = self.market.settle_exit(request, self.system, self.window(), self.sid,
            reference_price=D(10), reference_source="save")
        self.market = Market.from_record(json.loads(json.dumps(self.market.to_record())))
        fingerprint = self.market.fingerprint()
        self.assertEqual(self.market.settle_exit(request, self.system, self.window(), self.sid,
            reference_price=D(10), reference_source="save"), receipt)
        self.assertEqual(self.market.fingerprint(), fingerprint)
        self.reject(lambda: self.market.settle_exit(self.req("exit2"), self.system, self.window(), self.sid,
            reference_price=D(10), reference_source="save"), "security_not_closing")

    def test_net_zero_at_capacity_does_not_check_intermediate_gross_credit(self):
        # Two manually supplied primary fills, not a matcher or secondary market.
        issuer = self.market.ledger.securities[self.sid].treasury_account
        old = self.market.ledger
        capped = Ledger(old.campaign, old.origin_branch, tuple(old.accounts.values()), tuple(old.securities.values()),
                        old.cash, old.positions, caps={issuer: old.cash[issuer]})
        self.market = Market(capped)
        self.market.activate(self.req("activate2"), self.system, self.window())
        buy, _ = self.place("buy", quantity=1, price=D(100))
        sell, _ = self.place("sell", quantity=1, price=D(100), side="sell")
        before = dict(self.market.ledger.cash)
        self.market.settle(self.req("net"), self.system, self.window(),
            (FillInstruction(buy.id, 1, D(100)), FillInstruction(sell.id, 1, D(100))),
            authorities=(self.actor,), capacities={issuer: before[issuer], self.owner: before[self.owner]})
        self.assertEqual(before, self.market.ledger.cash)

    def test_cash_shortage_on_buyback_rejects_all_fills(self):
        sell, _ = self.place("sell", side="sell", quantity=1, price=D(3000))
        self.reject(lambda: self.fill(sell, 1, D(3000)), "insufficient_cash")

    def test_cap_missing_or_full_rejects_entire_batch(self):
        order, _ = self.place()
        issuer = self.market.ledger.securities[self.sid].treasury_account
        self.reject(lambda: self.fill(order, 1, capacities={}), "capacity_missing")
        self.reject(lambda: self.fill(order, 1, capacities={issuer: self.market.ledger.cash[issuer]}), "receive_cap")

    def test_full_rule_envelope_restores_after_exit(self):
        self.market.fund_estate(self.req("fund"), self.system, self.window(), self.sid, D(5))
        self.event("issuer_extinct")
        self.market.settle_exit(self.req("exit"), self.system, self.window(), self.sid,
            reference_price=D(10), reference_source="save")
        record = json.loads(json.dumps(self.market.to_record()))
        self.assertEqual(Market.from_record(record).to_record(), record)
        self.assertEqual(record["events"][0]["market_state"]["status"], "active")
        self.assertTrue(all("reason" in row["market_state"] and "version" in row["market_state"]
                            for row in record["events"]))


if __name__ == "__main__":
    unittest.main()
