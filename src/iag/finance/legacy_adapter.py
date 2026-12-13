"""S-3 migration and old-wire projection using the new offline ledger only.

Legacy scratch/echo fields remain an adapter concern, not a trade history. The
old implementation, scripts and verifiers are neither imported nor modified.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
import re

from .ledger import (Account, Batch, CASH, CorporateAction, Entry, Fill, Ledger,
                     LedgerError, Order, Position, Security, stable_id)

D = Decimal


def integer(value):
    number = D(value)
    if not number.is_finite() or number != number.to_integral_value():
        raise LedgerError("invalid_legacy_integer")
    return int(number)


@dataclass
class LegacyState:
    ledger: Ledger
    variables: dict[str, dict[str, Decimal]]
    country_accounts: dict[str, str]
    slot_securities: dict[int, str]
    had_energy: frozenset[str]

    def project(self) -> dict:
        variables = deepcopy(self.variables)
        for country, account in self.country_accounts.items():
            vv = variables[country]
            for slot, security_id in self.slot_securities.items():
                key = f"ogas_gal_qty{slot}"
                if key in vv:
                    vv[key] = D(self.ledger.positions.get((account, security_id), Position()).custody)
                security = self.ledger.securities[security_id]
                key = f"ogas_gal_issued{slot}"
                if key in vv and security.issuer_account == account:
                    vv[key] = D(security.issued)
        return {country: {"energy": self.ledger.cash[account] if country in self.had_energy else None,
                          "variables": variables[country]}
                for country, account in self.country_accounts.items()}

    def _metadata(self, variables, wire):
        op, actor, target, kind, amount, quantity, sequence, branch, quote = wire
        vv = variables[str(actor)]
        for name, value in zip(("op", "actor", "target", "kind", "amount", "quantity",
                                "attempt_seq", "attempt_branch", "attempt_quote"), wire):
            vv["ogas_gal_" + name] = D(value)
        vv["ogas_gal_result"] = D(0)
        if vv.get("ogas_gal_initialized") == 1:
            vv["ogas_gal_next"] = vv["ogas_gal_seq"] + 1
        return vv

    def publish(self, wire) -> None:
        if len(wire) != 9 or wire[0] != 50 or wire[1] != wire[2]:
            raise LedgerError("invalid_legacy_publication")
        variables = deepcopy(self.variables)
        self._metadata(variables, wire)
        for vv in variables.values():
            if vv.get("ogas_gal_initialized") == 1 and vv.get("ogas_gal_system_enabled") == 1:
                for slot, price in enumerate(wire[3:6], 1):
                    vv[f"ogas_gal_price{slot}"] = D(price)
                vv["ogas_gal_seq"] += 1
                vv["ogas_gal_quote"] += 1
                vv["ogas_gal_publication_seq"] = D(wire[6])
        self.variables = variables

    def prepare(self, request_id: str, wire, window: str, *, reference_quote=None) -> Batch:
        if len(wire) != 9 or wire[0] not in (31, 32, 33):
            raise LedgerError("invalid_legacy_wire")
        op, actor, target, slot, amount, quantity, sequence, branch, quote = wire
        batch_id = stable_id(self.ledger.campaign, self.ledger.active_branch, "batch", request_id)
        previous = self.ledger.batches.get(batch_id)
        if previous is not None:
            if (previous.source_wire != tuple(wire) or previous.source_window != window
                    or previous.source_request_id != request_id):
                raise LedgerError("idempotency_conflict")
            return previous
        try:
            account, issuer = self.country_accounts[str(actor)], self.country_accounts[str(target)]
            security_id = self.slot_securities[slot]
        except KeyError as exc:
            raise LedgerError("security_mapping_missing") from exc
        security = self.ledger.securities[security_id]
        if str(actor) not in self.had_energy or str(target) not in self.had_energy:
            raise LedgerError("legacy_cash_unknown")
        if issuer != security.issuer_account or account == issuer:
            raise LedgerError("issuer_mapping_mismatch")
        vv = self.variables[str(actor)]
        if (vv.get("ogas_gal_seq", -1) + 1 != sequence or vv.get("ogas_gal_branch") != branch
                or vv.get("ogas_gal_quote") != quote):
            raise LedgerError("legacy_checkpoint_mismatch")
        if type(amount) is not int or type(quantity) is not int or amount <= 0 or quantity <= 0:
            raise LedgerError("invalid_legacy_wire")
        source = {"source_request_id": request_id, "source_wire": tuple(wire), "source_window": window}
        if op == 33:
            if amount != quantity:
                raise LedgerError("legacy_dividend_amount_mismatch")
            action = CorporateAction(batch_id + "/dividend", "dividend", security_id, issuer,
                                     quantity, D(amount), window, batch_id, account)
            return Batch(batch_id, self.ledger.revision,
                         (Entry(issuer, CASH, D(-amount)), Entry(account, CASH, D(amount))),
                         corporate_actions=(action,), **source)
        side = "buy" if op == 31 else "sell"
        price = D(amount) / quantity
        # Wire amounts are actual execution amounts. A reference quote can be
        # stale; it is recorded independently and never substituted for price.
        legacy_price = vv.get(f"ogas_gal_price{slot}")
        if legacy_price is None:
            raise LedgerError("legacy_price_missing")
        if D(amount) != quantity * legacy_price:
            raise LedgerError("legacy_execution_price_mismatch")
        order = Order(batch_id + "/order", account, security_id, side, quantity,
                      price, window, request_id, reference_quote=reference_quote,
                      provenance="legacy_wire_reconstruction")
        buyer, seller = (account, issuer) if side == "buy" else (issuer, account)
        fill = Fill(batch_id + "/fill", order.id, buyer, seller, security_id, quantity,
                    price, window, batch_id)
        sign = 1 if side == "buy" else -1
        action = CorporateAction(batch_id + "/" + ("issue" if sign == 1 else "burn"),
                                 "issue" if sign == 1 else "burn", security_id, issuer,
                                 quantity, D(0), window, batch_id)
        entries = (Entry(buyer, CASH, -D(amount)), Entry(seller, CASH, D(amount)),
                   Entry(buyer, security_id, D(quantity)), Entry(seller, security_id, D(-quantity)),
                   Entry(issuer, security_id, D(sign * quantity)),
                   Entry(self.ledger.control, security_id, D(-sign * quantity)))
        return Batch(batch_id, self.ledger.revision, entries, (order,), (fill,), (action,), **source)

    def apply(self, request_id: str, wire, window: str, *, reference_quote=None) -> Batch:
        batch = self.prepare(request_id, wire, window, reference_quote=reference_quote)
        if batch.id in self.ledger.batches:
            self.ledger.commit(batch)
            return batch
        variables = deepcopy(self.variables)
        vv = self._metadata(variables, wire)
        op, actor, target, slot, amount, quantity, sequence, branch, quote = wire
        security_id = self.slot_securities[slot]
        account = self.country_accounts[str(actor)]
        holding = self.ledger.positions.get((account, security_id), Position()).custody
        vv["ogas_gal_cost"] = D(amount)
        vv["ogas_gal_after_qty"] = D(holding + (quantity if op == 31 else -quantity if op == 32 else 0))
        vv["ogas_gal_room"] = D(10000 - amount)
        vv["ogas_gal_seq"] = D(sequence)
        # Ledger failure cannot publish metadata either.
        self.ledger.commit(batch)
        self.variables = variables
        return batch


def migrate_s3(campaign: str, origin_branch: int, countries: dict, catalog: list[dict]) -> LegacyState:
    """Import a confirmed S-3 snapshot, without trades or any resource delta."""
    accounts = {str(cid): stable_id(campaign, origin_branch, "country", str(cid)) for cid in countries}
    control = stable_id(campaign, origin_branch, "control", "issuance")
    definitions = [Account(a, int(c)) for c, a in accounts.items()] + [Account(control, None, "issuance_control")]
    variables = {str(cid): {k: D(v) for k, v in state["variables"].items()} for cid, state in countries.items()}
    if any(vv.get("ogas_gal_initialized") == 1 and vv.get("ogas_gal_schema") != 3 for vv in variables.values()):
        raise LedgerError("unsupported_legacy_schema")
    slots, securities, positions = {}, [], {}
    for item in catalog:
        slot, issuer = item["security"], str(item["issuer"])
        if type(slot) is not int or slot <= 0 or slot in slots or issuer not in accounts:
            raise LedgerError("security_mapping_missing")
        key = f"ogas_gal_issued{slot}"
        if key not in variables[issuer]:
            raise LedgerError("security_mapping_missing")
        security_id = stable_id(campaign, origin_branch, "security", slot)
        slots[slot] = security_id
        quantity = integer(variables[issuer][key])
        securities.append(Security(security_id, accounts[issuer], accounts[issuer], quantity,
                                   item["industry"], slot))
        positions[control, security_id] = Position(-quantity)
        for country, account in accounts.items():
            vv = variables[country]
            qty_key = f"ogas_gal_qty{slot}"
            if vv.get("ogas_gal_initialized") == 1 and qty_key not in vv:
                raise LedgerError("legacy_position_missing")
            positions[account, security_id] = Position(integer(vv.get(qty_key, 0)))
    for country, vv in variables.items():
        for key, value in vv.items():
            match = re.fullmatch(r"ogas_gal_(?:qty|issued)(\d+)", key)
            if match and int(match[1]) not in slots:
                raise LedgerError("security_mapping_missing")
            if match and key.startswith("ogas_gal_issued") and value != 0:
                security = next(s for s in securities if s.id == slots[int(match[1])])
                if security.issuer_account != accounts[country]:
                    raise LedgerError("issuer_mapping_mismatch")
    cash = {accounts[str(cid)]: D(state["energy"]) for cid, state in countries.items() if state.get("energy") is not None}
    ledger = Ledger(campaign, origin_branch, tuple(definitions), tuple(securities), cash, positions)
    return LegacyState(ledger, variables, accounts, slots,
                       frozenset(str(c) for c, state in countries.items() if state.get("energy") is not None))
