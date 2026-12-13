"""S-4a ledger invariants and migration; fixtures are real S-3 month projections."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal as D
import json
from pathlib import Path
import unittest

from iag.finance.ledger import (Batch, CASH, Entry, Ledger, LedgerError, Position, stable_id)
from iag.finance.legacy_adapter import migrate_s3
from iag.finance.legacy_replay import flatten, replay_s3
from iag.finance.lifecycle_policy import LifecyclePolicy

FIXTURES = json.loads((Path(__file__).parent / "fixtures/finance/s3_real_months.json").read_text(encoding="utf-8"))["cases"]


def month(run="nativeon04", number=1):
    return deepcopy(next(case for case in FIXTURES if case["run"] == run and case["month"] == number))


def imported(case=None):
    case = case or month()
    return migrate_s3(case["campaign"], 1, case["before"]["countries"], case["catalog"])


class MigrationTests(unittest.TestCase):
    def test_every_real_fixture_before_and_after_roundtrip_without_resources(self):
        for case in FIXTURES:
            for key in ("before", "after"):
                with self.subTest(run=case["run"], month=case["month"], snapshot=key):
                    original = deepcopy(case[key]["countries"])
                    state = migrate_s3(case["campaign"], 1, original, case["catalog"])
                    self.assertEqual(flatten(state.project()), flatten(original))
                    self.assertEqual(original, case[key]["countries"])
                    self.assertEqual(state.ledger.revision, 0)
                    self.assertEqual(state.ledger.to_record()["batches"], [])

    def test_issuance_mismatch_refuses_without_filling_difference(self):
        case = month()
        issuer = str(case["catalog"][0]["issuer"])
        case["before"]["countries"][issuer]["variables"]["ogas_gal_issued1"] = "1"
        original = deepcopy(case)
        with self.assertRaisesRegex(LedgerError, "issuance_mismatch"):
            imported(case)
        self.assertEqual(original, case)

    def test_missing_security_mapping_refuses(self):
        case = month()
        case["catalog"] = case["catalog"][:2]
        with self.assertRaisesRegex(LedgerError, "security_mapping_missing"):
            imported(case)

    def test_missing_issuer_mapping_refuses(self):
        case = month()
        case["catalog"][0]["issuer"] = 999999
        with self.assertRaisesRegex(LedgerError, "security_mapping_missing"):
            imported(case)

    def test_missing_position_is_not_zero(self):
        case = month()
        del case["before"]["countries"]["1"]["variables"]["ogas_gal_qty1"]
        with self.assertRaisesRegex(LedgerError, "legacy_position_missing"):
            imported(case)

    def test_issued_quantity_on_wrong_country_is_not_silently_kept(self):
        case = month()
        case["before"]["countries"]["0"]["variables"]["ogas_gal_issued1"] = "1"
        with self.assertRaisesRegex(LedgerError, "issuer_mapping_mismatch"):
            imported(case)

    def test_unknown_schema_is_not_reinterpreted_as_s3(self):
        case = month()
        case["before"]["countries"]["1"]["variables"]["ogas_gal_schema"] = "4"
        with self.assertRaisesRegex(LedgerError, "unsupported_legacy_schema"):
            imported(case)

    def test_stable_identity_across_months_and_restore(self):
        a, b = imported(month("willon03", 13)), imported(month("willon03", 37))
        self.assertEqual(a.slot_securities, b.slot_securities)
        for country in a.country_accounts.keys() & b.country_accounts.keys():
            self.assertEqual(a.country_accounts[country], b.country_accounts[country])
        restored = Ledger.from_record(a.ledger.to_record())
        self.assertEqual(restored.to_record(), a.ledger.to_record())
        self.assertNotEqual(stable_id("campaign", 1, "country", 1), stable_id("campaign", 1, "country", 16777217))

    def test_fork_preserves_existing_assets_and_changes_new_event_namespace(self):
        state = imported(month("willon03", 13))
        old = state.ledger.to_record()
        fork = state.ledger.fork(2)
        self.assertEqual(fork.securities, state.ledger.securities)
        self.assertEqual(fork.accounts, state.ledger.accounts)
        self.assertEqual(fork.cash, state.ledger.cash)
        self.assertEqual(fork.positions, state.ledger.positions)
        self.assertEqual(state.ledger.to_record(), old)
        self.assertEqual(Ledger.from_record(fork.to_record()).active_branch, 2)
        self.assertNotEqual(stable_id(fork.campaign, fork.active_branch, "batch", "request"),
                            stable_id(state.ledger.campaign, state.ledger.active_branch, "batch", "request"))


class RecordAndNegativeTests(unittest.TestCase):
    def setUp(self):
        self.case = month()
        self.state = imported(self.case)
        self.state.publish(self.case["quote_publication"]["wire"])
        self.tx = self.case["transactions"][0]

    def batch(self):
        return self.state.prepare(self.tx["request_id"], self.tx["wire"], self.case["date"])

    def reject_unchanged(self, batch, code):
        before = self.state.ledger.fingerprint()
        with self.assertRaisesRegex(LedgerError, code):
            self.state.ledger.commit(batch)
        self.assertEqual(before, self.state.ledger.fingerprint())

    def test_unbalanced_entries(self):
        batch = self.batch()
        self.reject_unchanged(replace(batch, entries=batch.entries[:-1]), "unbalanced_entries")

    def test_fill_quantity_tamper_detected_by_records_and_entries(self):
        batch = self.batch()
        altered = replace(batch.fills[0], quantity=batch.fills[0].quantity - 1)
        self.reject_unchanged(replace(batch, fills=(altered,)), "record_entry_mismatch")

    def test_fill_price_tamper_detected_by_records_and_entries(self):
        batch = self.batch()
        altered = replace(batch.fills[0], price=batch.fills[0].price - 1)
        self.reject_unchanged(replace(batch, fills=(altered,)), "record_entry_mismatch")

    def test_missing_price_is_typed_rejection_without_metadata_writes(self):
        del self.state.variables["1"]["ogas_gal_price2"]
        before = (self.state.ledger.fingerprint(), deepcopy(self.state.variables))
        with self.assertRaisesRegex(LedgerError, "legacy_price_missing"):
            self.state.apply(self.tx["request_id"], self.tx["wire"], self.case["date"])
        self.assertEqual(before, (self.state.ledger.fingerprint(), self.state.variables))

    def test_execution_window_metadata_cannot_contradict_records(self):
        batch = self.batch()
        self.reject_unchanged(replace(batch, source_window="different-window"), "batch_window_mismatch")
        self.reject_unchanged(replace(batch, corporate_actions=(replace(batch.corporate_actions[0], window="different-window"),)), "batch_window_mismatch")

    def test_security_cannot_alias_cash_asset_identity(self):
        ledger = self.state.ledger
        old_id = next(iter(ledger.securities))
        securities = tuple(replace(s, id=CASH) if s.id == old_id else s for s in ledger.securities.values())
        positions = {(a, CASH if s == old_id else s): p for (a, s), p in ledger.positions.items()}
        before = ledger.fingerprint()
        with self.assertRaisesRegex(LedgerError, "reserved_asset_identity"):
            Ledger(ledger.campaign, 1, tuple(ledger.accounts.values()), securities, ledger.cash, positions)
        self.assertEqual(before, ledger.fingerprint())

    def test_control_cannot_pay_cash(self):
        ledger = self.state.ledger
        recipient = self.state.country_accounts["1"]
        batch = Batch("bad-control", 0, (Entry(ledger.control, CASH, D(-1)), Entry(recipient, CASH, D(1))))
        self.reject_unchanged(batch, "control_cannot_fund_cash")

    def test_current_policy_rejects_negative_position(self):
        batch = self.batch()
        # Burn 1 unit from the issuer's empty treasury, without an offsetting
        # buyback. The batch is balanced, but its resulting holding is negative.
        action = replace(batch.corporate_actions[0], kind="burn", quantity=1)
        security = self.state.ledger.securities[action.security]
        # Use a security with enough outstanding supply in the real after snapshot.
        end = migrate_s3(self.case["campaign"], 1, self.case["after"]["countries"], self.case["catalog"])
        security = end.ledger.securities[self.state.slot_securities[1]]
        action = replace(action, security=security.id, account=security.treasury_account)
        bad = Batch(batch.id, 0, (Entry(security.treasury_account, security.id, D(-1)),
                    Entry(end.ledger.control, security.id, D(1))), corporate_actions=(action,))
        before = end.ledger.fingerprint()
        with self.assertRaisesRegex(LedgerError, "negative_position_not_supported"):
            end.ledger.commit(bad)
        self.assertEqual(end.ledger.fingerprint(), before)

    def test_reserved_financing_on_orders_is_explicitly_unsupported(self):
        batch = self.batch()
        for field in ("borrowed_cash", "short_quantity", "collateral"):
            with self.subTest(field=field):
                value = 1 if field == "short_quantity" else D(1)
                self.reject_unchanged(replace(batch, orders=(replace(batch.orders[0], **{field: value}),)), "unsupported_financing")

    def test_debt_collateral_interest_on_accounts_are_unsupported(self):
        ledger = self.state.ledger
        original = ledger.fingerprint()
        for field in ("borrowed_cash", "collateral_cash", "margin", "accrued_interest"):
            with self.subTest(field=field):
                accounts = tuple(replace(a, **{field: D(1)}) if a.id == self.state.country_accounts["1"] else a for a in ledger.accounts.values())
                with self.assertRaisesRegex(LedgerError, "unsupported_financing"):
                    Ledger(ledger.campaign, 1, accounts, tuple(ledger.securities.values()), ledger.cash, ledger.positions)
                self.assertEqual(original, ledger.fingerprint())

    def test_signed_net_representation_and_unsupported_loans(self):
        self.assertEqual(Position(custody=0, loan_payable=5).net, -5)
        ledger = self.state.ledger
        for field in ("loan_receivable", "loan_payable", "short_quantity", "collateral_quantity"):
            with self.subTest(field=field):
                positions = dict(ledger.positions)
                positions[self.state.country_accounts["1"], self.state.slot_securities[1]] = Position(**{field: 1})
                with self.assertRaisesRegex(LedgerError, "unsupported_financing"):
                    Ledger(ledger.campaign, 1, tuple(ledger.accounts.values()), tuple(ledger.securities.values()), ledger.cash, positions)

    def test_idempotent_and_changed_request(self):
        batch = self.batch()
        self.assertTrue(self.state.ledger.commit(batch))
        fingerprint = self.state.ledger.fingerprint()
        self.assertFalse(self.state.ledger.commit(batch))
        self.assertEqual(fingerprint, self.state.ledger.fingerprint())
        self.reject_unchanged(replace(batch, entries=batch.entries[:-1]), "idempotency_conflict")

    def test_adapter_retry_does_not_replay_old_echo_or_records(self):
        self.state.apply(self.tx["request_id"], self.tx["wire"], self.case["date"])
        tx2 = self.case["transactions"][1]
        self.state.apply(tx2["request_id"], tx2["wire"], self.case["date"])
        before = (self.state.ledger.fingerprint(), deepcopy(self.state.variables))
        self.state.apply(self.tx["request_id"], self.tx["wire"], self.case["date"])
        self.assertEqual(before, (self.state.ledger.fingerprint(), self.state.variables))
        forged = list(self.tx["wire"])
        forged[4] += 1
        with self.assertRaisesRegex(LedgerError, "idempotency_conflict"):
            self.state.apply(self.tx["request_id"], forged, self.case["date"])
        self.assertEqual(before, (self.state.ledger.fingerprint(), self.state.variables))

    def test_short_cash_rejects_without_adapter_metadata(self):
        case = month()
        case["before"]["countries"]["1"]["energy"] = "1"
        state = imported(case)
        state.publish(case["quote_publication"]["wire"])
        before = (state.ledger.fingerprint(), deepcopy(state.variables))
        with self.assertRaisesRegex(LedgerError, "insufficient_cash"):
            state.apply(self.tx["request_id"], self.tx["wire"], case["date"])
        self.assertEqual(before, (state.ledger.fingerprint(), state.variables))

    def test_unknown_cash_is_preserved_and_cannot_fund_or_receive(self):
        case = month()
        case["before"]["countries"]["1"]["energy"] = None
        state = imported(case)
        self.assertIsNone(state.project()["1"]["energy"])
        state.publish(case["quote_publication"]["wire"])
        before = (state.ledger.fingerprint(), deepcopy(state.variables))
        with self.assertRaisesRegex(LedgerError, "legacy_cash_unknown"):
            state.apply(self.tx["request_id"], self.tx["wire"], case["date"])
        self.assertEqual(before, (state.ledger.fingerprint(), state.variables))

    def test_receive_capacity_rejects_the_whole_batch(self):
        old = self.state.ledger
        target = self.batch().fills[0].seller
        self.state.ledger = Ledger(old.campaign, 1, tuple(old.accounts.values()),
                                   tuple(old.securities.values()), old.cash, old.positions,
                                   caps={target: old.cash[target] + 1})
        self.reject_unchanged(self.batch(), "receive_cap")

    def test_legacy_dividend_cannot_be_repriced_as_an_extra_endowment(self):
        for tx in self.case["transactions"]:
            if tx["wire"][0] == 33:
                bad = list(tx["wire"])
                bad[4] += 1
                before = (self.state.ledger.fingerprint(), deepcopy(self.state.variables))
                with self.assertRaisesRegex(LedgerError, "legacy_dividend_amount_mismatch"):
                    self.state.apply(tx["request_id"], bad, self.case["date"])
                self.assertEqual(before, (self.state.ledger.fingerprint(), self.state.variables))
                break
            self.state.apply(tx["request_id"], tx["wire"], self.case["date"])

    def test_snapshot_roundtrip_and_tampered_flat_record(self):
        self.state.ledger.commit(self.batch())
        record = json.loads(json.dumps(self.state.ledger.to_record()))
        restored = Ledger.from_record(record)
        self.assertEqual(restored.to_record(), record)
        record["fills"][0]["quantity"] += 1
        with self.assertRaisesRegex(LedgerError, "ledger_snapshot_mismatch"):
            Ledger.from_record(record)

    def test_partial_primary_fills_have_their_own_actual_prices(self):
        original = self.batch()
        order = original.orders[0]
        first_fill = replace(original.fills[0], quantity=2)
        first_action = replace(original.corporate_actions[0], quantity=2)
        buyer, seller, security = first_fill.buyer, first_fill.seller, first_fill.security
        def entries(quantity, price):
            amount = D(quantity) * price
            return (Entry(buyer, CASH, -amount), Entry(seller, CASH, amount),
                    Entry(buyer, security, D(quantity)), Entry(seller, security, D(-quantity)),
                    Entry(seller, security, D(quantity)), Entry(self.state.ledger.control, security, D(-quantity)))
        self.state.ledger.commit(replace(original, entries=entries(2, D(63)),
                                 fills=(first_fill,), corporate_actions=(first_action,)))
        self.assertEqual(self.state.ledger.order_state(order.id)["remaining"], 1)
        second_id = original.id + "/part2"
        self.state.ledger.commit(Batch(second_id, 1, entries(1, D(62)), fills=(
            replace(first_fill, id=first_fill.id + "/part2", batch_id=second_id, quantity=1, price=D(62)),),
            corporate_actions=(replace(first_action, id=first_action.id + "/part2", batch_id=second_id, quantity=1),)))
        state = self.state.ledger.order_state(order.id)
        self.assertEqual((state["filled"], state["remaining"], state["amount"]), (3, 0, D(188)))
        self.assertEqual(state["average_denominator"], 3)
        self.assertEqual(len(state["fill_ids"]), 2)
        self.assertEqual(len(self.state.ledger.orders), 1)


class RealMonthTests(unittest.TestCase):
    def replay(self, case):
        return replay_s3({"campaign": case["campaign"], "catalog": case["catalog"], "months": [case]})

    def test_first_month_initial_allotment_and_dividend_are_separate_real_flows(self):
        case = month()
        result = self.replay(case)
        self.assertTrue(result["pass"], result["failures"])
        records = result["journals"][0]["ledger"]
        self.assertEqual(len(records["orders"]), 10)
        self.assertEqual(len(records["fills"]), 10)
        actions = records["corporate_actions"]
        self.assertEqual(sum(a["kind"] == "issue" for a in actions), 10)
        dividends = [a for a in actions if a["kind"] == "dividend"]
        self.assertEqual(len(dividends), 7)
        self.assertEqual(sum(D(a["amount"]) for a in dividends), 7)
        # R-14's first-month attribution is covered from actual wires, without
        # adding a second, inferred "endowment" cash flow to the frozen state.
        cid = "16777218"
        change = D(case["after"]["countries"][cid]["energy"]) - D(case["before"]["countries"][cid]["energy"])
        self.assertEqual(change, D(-190) + 1)
        self.assertEqual(D(case["after"]["countries"]["1"]["energy"]) - D(case["before"]["countries"]["1"]["energy"]), D(1710 - 189 - 7))
        will = self.replay(month("willon03", 1))
        self.assertTrue(will["pass"])
        self.assertEqual(will["counts"]["dividends"], 0)

    def test_execution_price_is_not_reference_quote_real_months(self):
        for number in (13, 37, 51):
            with self.subTest(month=number):
                case = month("willon03", number)
                result = self.replay(case)
                self.assertTrue(result["pass"], result["failures"])
                record = result["journals"][0]["ledger"]
                order = next(o for o in record["orders"] if o["account"].endswith("/country/37"))
                fill = next(f for f in record["fills"] if f["order_id"] == order["id"])
                self.assertEqual(fill["quantity"], 3)
                self.assertEqual(D(fill["price"]), 69)
                self.assertEqual(D(fill["price"]) * fill["quantity"], 207)
                if number == 13:
                    self.assertEqual(D(order["reference_quote"]), 70)

    def test_every_order_fill_and_action_survives_last_echo(self):
        result = self.replay(month())
        record = result["journals"][0]["ledger"]
        self.assertEqual(len(record["batches"]), 17)
        self.assertEqual(len({o["id"] for o in record["orders"]}), 10)
        self.assertEqual(len({f["id"] for f in record["fills"]}), 10)
        self.assertEqual(len({a["id"] for a in record["corporate_actions"]}), 17)
        restored = Ledger.from_record(record)
        self.assertTrue(all(value == 1 for value in restored.order_counts().values()))
        actor = next(o["account"] for o in record["orders"] if o["account"].endswith("/country/16777218"))
        self.assertEqual(len([o for o in record["orders"] if o["account"] == actor]), 1)
        self.assertEqual(len([a for a in record["corporate_actions"] if a["beneficiary"] == actor]), 1)
        self.assertEqual(restored.order_state(next(o["id"] for o in record["orders"] if o["account"] == actor))["filled"], 1)


class LifecyclePolicyTests(unittest.TestCase):
    def test_r15_defaults_are_original_estate_and_dormant(self):
        policy = LifecyclePolicy()
        self.assertEqual(policy.on_annexation("s", "issuer", "successor").operation, "liquidate_original_estate")
        self.assertEqual(policy.on_shutdown("s", "issuer").operation, "retain_dormant")

    def test_preexisting_replacement_point_does_not_execute(self):
        policy = LifecyclePolicy("successor_follows_assets", "best_effort_buyback_once")
        self.assertEqual(policy.on_annexation("s", "issuer", "successor").responsible_account, "successor")
        self.assertEqual(policy.on_shutdown("s", "issuer").settlement_constraint, "available_funds_only_then_dormant")


if __name__ == "__main__":
    unittest.main()
