"""Offline securities ledger; no Native calls, pricing, AI policy or matching.

The issuance control account is a securities contra account, never a source of
cash. Orders express intent, fills express actual transfers, and only corporate
actions change issued supply. A failed batch publishes no state or records.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from typing import Literal

CASH = "energy"
ZERO = Decimal(0)
SCHEMA = "ogas.finance.ledger.v2"
LEGACY_SCHEMA = "ogas.finance.ledger.v1"
SECURITY_EDGES = {
    "active": {"halted", "closing"}, "halted": {"active", "closing", "halted"},
    "closing": {"closing", "defaulted", "delisted"}, "defaulted": {"delisted"}, "delisted": set(),
}


class LedgerError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def stable_id(campaign: str, origin_branch: int, kind: str, sequence: str | int) -> str:
    """Creation branch is immutable; restoring a save does not rename assets."""
    return f"{campaign}/{origin_branch}/{kind}/{sequence}"


@dataclass(frozen=True)
class Account:
    id: str
    country_ref: int | None
    kind: Literal["country", "issuance_control", "estate", "escrow"] = "country"
    # Reserved contracts are representable but not executable in this phase.
    borrowed_cash: Decimal = ZERO
    collateral_cash: Decimal = ZERO
    margin: Decimal = ZERO
    accrued_interest: Decimal = ZERO


@dataclass(frozen=True)
class Security:
    id: str
    issuer_account: str
    treasury_account: str
    issued: int
    industry: str
    legacy_slot: int | None = None
    status: str = "active"
    status_reason: str = "initial"
    status_version: int = 0
    asset_pool_version: int = 0
    issuer_alive: bool = True


@dataclass(frozen=True)
class Position:
    custody: int = 0
    reserved: int = 0
    loan_receivable: int = 0
    loan_payable: int = 0
    short_quantity: int = 0
    collateral_quantity: int = 0

    @property
    def net(self) -> int:
        return self.custody + self.loan_receivable - self.loan_payable


@dataclass(frozen=True)
class Order:
    id: str
    account: str
    security: str
    side: Literal["buy", "sell"]
    quantity: int
    limit_price: Decimal
    window: str
    source_request_id: str
    venue: str = "primary"
    reference_quote: Decimal | None = None
    provenance: str = "registered"
    borrowed_cash: Decimal = ZERO
    short_quantity: int = 0
    collateral: Decimal = ZERO
    time_in_force: str = "window"
    expires_at: str | None = None


@dataclass(frozen=True)
class Fill:
    id: str
    order_id: str
    buyer: str
    seller: str
    security: str
    quantity: int
    price: Decimal
    window: str
    batch_id: str


@dataclass(frozen=True)
class CorporateAction:
    id: str
    kind: Literal["issue", "burn", "dividend", "liquidation"]
    security: str
    account: str
    quantity: int
    amount: Decimal
    window: str
    batch_id: str
    beneficiary: str | None = None
    funding_account: str | None = None
    credit_account: str | None = None
    reference_value: Decimal = ZERO
    loss_amount: Decimal = ZERO
    reference_source: str | None = None


@dataclass(frozen=True)
class Cancellation:
    id: str
    order_id: str
    quantity: int
    reason: str
    window: str
    batch_id: str


@dataclass(frozen=True)
class SecurityTransition:
    id: str
    security: str
    expected_version: int
    status: str
    reason: str
    window: str
    batch_id: str
    asset_pool_version: int | None = None
    issuer_alive: bool | None = None


@dataclass(frozen=True)
class CashTransfer:
    id: str
    source: str
    target: str
    amount: Decimal
    purpose: str
    security: str
    window: str
    batch_id: str


@dataclass(frozen=True)
class ResourceObservation:
    account: str
    cash: Decimal
    source_save_hash: str
    window: str


@dataclass(frozen=True)
class Entry:
    account: str
    asset: str
    delta: Decimal


@dataclass(frozen=True)
class Batch:
    id: str
    expected_revision: int
    entries: tuple[Entry, ...] = ()
    orders: tuple[Order, ...] = ()
    fills: tuple[Fill, ...] = ()
    corporate_actions: tuple[CorporateAction, ...] = ()
    source_request_id: str | None = None
    source_wire: tuple[int, ...] = ()
    source_window: str | None = None
    provisions: tuple[Account, ...] = ()
    cancellations: tuple[Cancellation, ...] = ()
    transitions: tuple[SecurityTransition, ...] = ()
    transfers: tuple[CashTransfer, ...] = ()
    observations: tuple[ResourceObservation, ...] = ()
    cash_caps: tuple[tuple[str, Decimal], ...] = ()


def _integer(value, *, positive=False):
    if type(value) is not int or (positive and value <= 0):
        raise LedgerError("invalid_quantity")


def _money(value):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise LedgerError("invalid_money")


def _supported(account_or_order):
    for name in ("borrowed_cash", "collateral_cash", "margin", "accrued_interest",
                 "short_quantity", "collateral"):
        if getattr(account_or_order, name, 0) != 0:
            raise LedgerError("unsupported_financing")


def _position_supported(position):
    for value in asdict(position).values():
        _integer(value)
    if any((position.loan_receivable, position.loan_payable,
            position.short_quantity, position.collateral_quantity)):
        raise LedgerError("unsupported_financing")
    if position.net < 0 or position.custody < 0:
        raise LedgerError("negative_position_not_supported")
    if not 0 <= position.reserved <= position.custody:
        raise LedgerError("invalid_reservation")


def net_entries(entries):
    result = defaultdict(lambda: ZERO)
    for entry in entries:
        _money(entry.delta)
        result[entry.account, entry.asset] += entry.delta
    return {key: value for key, value in result.items() if value}


class Ledger:
    """An offline state machine. Python atomic publication is not engine rollback."""

    def __init__(self, campaign: str, origin_branch: int, accounts: tuple[Account, ...],
                 securities: tuple[Security, ...], cash: dict[str, Decimal],
                 positions: dict[tuple[str, str], Position], *, caps=None, active_branch=None):
        self.campaign = campaign
        self.origin_branch = origin_branch
        self.active_branch = origin_branch if active_branch is None else active_branch
        self.accounts = {account.id: account for account in accounts}
        self.securities = {security.id: security for security in securities}
        if len(self.accounts) != len(accounts) or len(self.securities) != len(securities):
            raise LedgerError("duplicate_identity")
        controls = [a.id for a in accounts if a.kind == "issuance_control"]
        if len(controls) != 1:
            raise LedgerError("issuance_control_required")
        self.control = controls[0]
        self.cash = dict(cash)
        self.positions = dict(positions)
        self.caps = dict(caps or {})
        self.orders: dict[str, Order] = {}
        self.fills: dict[str, Fill] = {}
        self.corporate_actions: dict[str, CorporateAction] = {}
        self.batches: dict[str, Batch] = {}
        self.cancellations: dict[str, Cancellation] = {}
        self.transitions: dict[str, SecurityTransition] = {}
        self.transfers: dict[str, CashTransfer] = {}
        self.revision = 0
        self._validate(self.cash, self.positions, self.securities)
        self._initial = deepcopy({"accounts": accounts, "securities": securities,
                                  "cash": cash, "positions": positions, "caps": self.caps})

    def _validate(self, cash, positions, securities, accounts=None, caps=None):
        accounts = self.accounts if accounts is None else accounts
        caps = self.caps if caps is None else caps
        for account in accounts.values():
            _supported(account)
        for security in securities.values():
            if security.id == CASH:
                raise LedgerError("reserved_asset_identity")
            _integer(security.issued)
            if security.issued < 0:
                raise LedgerError("negative_issuance")
            if security.status not in SECURITY_EDGES or not security.status_reason:
                raise LedgerError("invalid_security_state")
            if any(a not in accounts or a == self.control for a in
                   (security.issuer_account, security.treasury_account)):
                raise LedgerError("security_mapping_missing")
        for account, value in cash.items():
            _money(value)
            if account not in accounts:
                raise LedgerError("account_missing")
            if account == self.control:
                raise LedgerError("control_cannot_fund_cash")
            if value < 0:
                raise LedgerError("insufficient_cash")
            if account in caps and value > caps[account]:
                raise LedgerError("receive_cap")
        for (account, security), position in positions.items():
            if account not in accounts or security not in securities:
                raise LedgerError("position_mapping_missing")
            if account == self.control:
                if any(v for k, v in asdict(position).items() if k != "custody"):
                    raise LedgerError("unsupported_financing")
                _integer(position.custody)
            else:
                _position_supported(position)
        for security in securities.values():
            custody = sum(p.custody for (a, s), p in positions.items()
                          if s == security.id and a != self.control)
            net = sum(p.net for (a, s), p in positions.items()
                      if s == security.id and a != self.control)
            control = positions.get((self.control, security.id), Position()).custody
            if custody != security.issued or net != security.issued or control != -security.issued:
                raise LedgerError("issuance_mismatch")

    def commit(self, batch: Batch) -> bool:
        previous = self.batches.get(batch.id)
        if previous is not None:
            if previous != batch:
                raise LedgerError("idempotency_conflict")
            return False
        if batch.expected_revision != self.revision:
            raise LedgerError("stale_revision")
        windows = {record.window for record in (*batch.orders, *batch.fills, *batch.corporate_actions,
                   *batch.cancellations, *batch.transitions, *batch.transfers, *batch.observations)}
        if len(windows) > 1 or (windows and batch.source_window is not None and batch.source_window not in windows):
            raise LedgerError("batch_window_mismatch")
        accounts, cash = dict(self.accounts), dict(self.cash)
        for account in batch.provisions:
            if account.id in accounts or account.kind not in ("estate", "escrow"):
                raise LedgerError("invalid_account_provision")
            _supported(account)
            accounts[account.id] = account
            cash[account.id] = ZERO
        if batch.observations and (batch.entries or batch.fills or batch.corporate_actions or batch.transfers):
            raise LedgerError("observation_mixed_with_payment")
        for observation in batch.observations:
            _money(observation.cash)
            if (observation.account not in accounts or accounts[observation.account].kind != "country"
                    or observation.cash < 0 or not observation.source_save_hash):
                raise LedgerError("invalid_resource_observation")
            cash[observation.account] = observation.cash
        totals = defaultdict(lambda: ZERO)
        for entry in batch.entries:
            _money(entry.delta)
            if entry.account not in accounts:
                raise LedgerError("account_missing")
            if entry.asset == CASH and entry.account == self.control:
                raise LedgerError("control_cannot_fund_cash")
            if entry.asset == CASH and entry.account not in cash:
                raise LedgerError("cash_balance_unknown")
            if entry.asset != CASH and entry.asset not in self.securities:
                raise LedgerError("security_mapping_missing")
            totals[entry.asset] += entry.delta
        if any(totals.values()):
            raise LedgerError("unbalanced_entries")

        orders = dict(self.orders)
        for order in batch.orders:
            _supported(order)
            _integer(order.quantity, positive=True)
            _money(order.limit_price)
            if order.account not in self.accounts or order.account == self.control:
                raise LedgerError("account_missing")
            if order.security not in self.securities:
                raise LedgerError("security_mapping_missing")
            if order.id in orders:
                raise LedgerError("duplicate_order")
            if order.side not in ("buy", "sell") or order.venue != "primary" or order.limit_price < 0:
                raise LedgerError("unsupported_order")
            if order.time_in_force != "window" or order.expires_at is not None:
                raise LedgerError("unsupported_order_duration")
            orders[order.id] = order

        expected: list[Entry] = []
        fills = dict(self.fills)
        actions = dict(self.corporate_actions)
        securities = dict(self.securities)
        cancellations = dict(self.cancellations)
        transitions = dict(self.transitions)
        transfers = dict(self.transfers)
        filled = Counter()
        cancelled = Counter()
        for cancellation in cancellations.values():
            cancelled[cancellation.order_id] += cancellation.quantity
        for fill in fills.values():
            filled[fill.order_id] += fill.quantity
        for fill in batch.fills:
            _integer(fill.quantity, positive=True)
            _money(fill.price)
            order = orders.get(fill.order_id)
            security = securities.get(fill.security)
            if (order is None or security is None or fill.batch_id != batch.id
                    or fill.id in fills or fill.security != order.security
                    or fill.window != order.window or fill.price < 0):
                raise LedgerError("invalid_fill")
            expected_side = (order.account, security.treasury_account) if order.side == "buy" else (security.treasury_account, order.account)
            if (fill.buyer, fill.seller) != expected_side or fill.buyer == fill.seller:
                raise LedgerError("unsupported_counterparty")
            if ((order.side == "buy" and fill.price > order.limit_price)
                    or (order.side == "sell" and fill.price < order.limit_price)):
                raise LedgerError("limit_price_exceeded")
            filled[order.id] += fill.quantity
            if filled[order.id] + cancelled[order.id] > order.quantity:
                raise LedgerError("overfill")
            amount = fill.price * fill.quantity
            expected.extend((Entry(fill.buyer, CASH, -amount), Entry(fill.seller, CASH, amount),
                             Entry(fill.buyer, fill.security, Decimal(fill.quantity)),
                             Entry(fill.seller, fill.security, Decimal(-fill.quantity))))
            fills[fill.id] = fill

        for cancellation in batch.cancellations:
            _integer(cancellation.quantity, positive=True)
            order = orders.get(cancellation.order_id)
            if (order is None or cancellation.id in cancellations or cancellation.batch_id != batch.id
                    or not cancellation.reason):
                raise LedgerError("invalid_cancellation")
            cancelled[order.id] += cancellation.quantity
            if filled[order.id] + cancelled[order.id] > order.quantity:
                raise LedgerError("overcancel")
            cancellations[cancellation.id] = cancellation

        for transfer in batch.transfers:
            _money(transfer.amount)
            security = securities.get(transfer.security)
            if (transfer.id in transfers or transfer.batch_id != batch.id or security is None
                    or transfer.source not in accounts or transfer.target not in accounts
                    or transfer.source == transfer.target or transfer.amount <= 0):
                raise LedgerError("invalid_cash_transfer")
            source, target = accounts[transfer.source], accounts[transfer.target]
            if transfer.purpose == "estate_funding":
                if (transfer.source != security.treasury_account or target.kind != "estate"
                        or target.country_ref != source.country_ref or not security.issuer_alive
                        or transfer.amount != transfer.amount.to_integral_value()):
                    raise LedgerError("invalid_estate_funding")
            elif transfer.purpose == "exit_withdrawal":
                if source.kind != "escrow" or target.kind != "country" or source.country_ref != target.country_ref:
                    raise LedgerError("invalid_exit_withdrawal")
            elif transfer.purpose == "buyback_funding":
                if (source.kind != "estate" or transfer.target != security.treasury_account
                        or source.country_ref != accounts[security.issuer_account].country_ref
                        or not security.issuer_alive):
                    raise LedgerError("invalid_buyback_funding")
            else:
                raise LedgerError("unsupported_cash_transfer")
            expected.extend((Entry(transfer.source, CASH, -transfer.amount), Entry(transfer.target, CASH, transfer.amount)))
            transfers[transfer.id] = transfer

        for action in batch.corporate_actions:
            _integer(action.quantity, positive=True)
            _money(action.amount)
            security = securities.get(action.security)
            if (security is None or action.batch_id != batch.id or action.id in actions
                    or action.account != security.treasury_account):
                raise LedgerError("invalid_corporate_action")
            if action.kind != "liquidation" and any((action.funding_account, action.credit_account,
                    action.reference_value, action.loss_amount, action.reference_source)):
                raise LedgerError("invalid_corporate_action")
            if action.kind in ("issue", "burn"):
                if action.amount != 0 or action.beneficiary is not None:
                    raise LedgerError("invalid_corporate_action")
                sign = 1 if action.kind == "issue" else -1
                quantity = sign * action.quantity
                expected.extend((Entry(action.account, action.security, Decimal(quantity)),
                                 Entry(self.control, action.security, Decimal(-quantity))))
                securities[action.security] = replace(security, issued=security.issued + quantity)
            elif action.kind == "dividend":
                if action.beneficiary not in self.accounts or action.beneficiary == self.control or action.amount < 0:
                    raise LedgerError("invalid_corporate_action")
                holding = self.positions.get((action.beneficiary, action.security), Position()).custody
                if holding != action.quantity:
                    raise LedgerError("dividend_entitlement_mismatch")
                expected.extend((Entry(action.account, CASH, -action.amount),
                                 Entry(action.beneficiary, CASH, action.amount)))
            elif action.kind == "liquidation":
                credit = accounts.get(action.credit_account)
                holder = accounts.get(action.beneficiary)
                estate = accounts.get(action.funding_account)
                for value in (action.reference_value, action.loss_amount):
                    _money(value)
                if (holder is None or holder.kind != "country" or estate is None or estate.kind != "estate"
                        or credit is None or credit.kind != "escrow" or credit.country_ref != holder.country_ref
                        or estate.country_ref != accounts[security.issuer_account].country_ref
                        or security.status != "closing" or action.amount < 0 or action.reference_value < 0
                        or action.loss_amount != max(action.reference_value - action.amount, ZERO)
                        or not action.reference_source):
                    raise LedgerError("invalid_liquidation")
                held = self.positions.get((action.beneficiary, action.security), Position()).custody
                if held != action.quantity:
                    raise LedgerError("liquidation_entitlement_mismatch")
                expected.extend((Entry(action.funding_account, CASH, -action.amount),
                                 Entry(action.credit_account, CASH, action.amount),
                                 Entry(action.beneficiary, action.security, Decimal(-action.quantity)),
                                 Entry(self.control, action.security, Decimal(action.quantity))))
                securities[action.security] = replace(security, issued=security.issued - action.quantity)
            else:
                raise LedgerError("unsupported_corporate_action")
            actions[action.id] = action
        for transition in batch.transitions:
            security = securities.get(transition.security)
            if (security is None or transition.id in transitions or transition.batch_id != batch.id
                    or transition.expected_version != security.status_version or not transition.reason
                    or transition.status not in SECURITY_EDGES[security.status]):
                raise LedgerError("invalid_security_transition")
            asset_version = security.asset_pool_version if transition.asset_pool_version is None else transition.asset_pool_version
            if asset_version < security.asset_pool_version:
                raise LedgerError("stale_asset_pool")
            securities[security.id] = replace(security, status=transition.status,
                status_reason=transition.reason, status_version=security.status_version + 1,
                asset_pool_version=asset_version,
                issuer_alive=security.issuer_alive if transition.issuer_alive is None else transition.issuer_alive)
            transitions[transition.id] = transition
        if net_entries(expected) != net_entries(batch.entries):
            raise LedgerError("record_entry_mismatch")

        positions = dict(self.positions)
        for (account, asset), delta in net_entries(batch.entries).items():
            if asset == CASH:
                cash[account] = cash.get(account, ZERO) + delta
            else:
                if delta != delta.to_integral_value():
                    raise LedgerError("fractional_security")
                old = positions.get((account, asset), Position())
                positions[account, asset] = replace(old, custody=old.custody + int(delta))
        caps = dict(self.caps)
        if len(dict(batch.cash_caps)) != len(batch.cash_caps):
            raise LedgerError("duplicate_capacity")
        for account, capacity in batch.cash_caps:
            _money(capacity)
            if account not in accounts or capacity < 0:
                raise LedgerError("invalid_capacity")
            caps[account] = capacity
        net_cash = {a: v for (a, asset), v in net_entries(batch.entries).items() if asset == CASH}
        self._validate(cash, positions, securities, accounts,
                       {a: v for a, v in caps.items() if net_cash.get(a, ZERO) > 0})
        # Publish only after every record, leg and resulting balance passes.
        self.cash, self.positions, self.securities = cash, positions, securities
        self.orders, self.fills, self.corporate_actions = orders, fills, actions
        self.accounts, self.cancellations, self.transitions, self.transfers = accounts, cancellations, transitions, transfers
        self.batches = {**self.batches, batch.id: batch}
        self.revision += 1
        return True

    def order_state(self, order_id: str) -> dict:
        order = self.orders[order_id]
        fills = [f for f in self.fills.values() if f.order_id == order_id]
        quantity = sum(f.quantity for f in fills)
        amount = sum((f.quantity * f.price for f in fills), ZERO)
        cancelled = sum(c.quantity for c in self.cancellations.values() if c.order_id == order_id)
        return {"order_id": order_id, "filled": quantity, "cancelled": cancelled,
                "remaining": order.quantity - quantity - cancelled,
                "amount": amount, "average_numerator": amount, "average_denominator": quantity,
                "fill_ids": tuple(f.id for f in fills)}

    def order_counts(self) -> dict[tuple[str, str], int]:
        return dict(Counter((o.account, o.window) for o in self.orders.values()))

    def fork(self, branch: int) -> Ledger:
        """Copy a restored checkpoint into a new history, without renaming assets."""
        if type(branch) is not int or branch <= 0 or branch == self.active_branch:
            raise LedgerError("invalid_branch")
        result = deepcopy(self)
        result.active_branch = branch
        return result

    def to_record(self) -> dict:
        """Complete internal JSON-compatible journal; no player visibility projection."""
        def encode(value):
            if isinstance(value, Decimal):
                return str(value)
            if isinstance(value, dict):
                return {str(k): encode(v) for k, v in value.items()}
            if isinstance(value, (tuple, list)):
                return [encode(v) for v in value]
            return value
        initial = self._initial
        return {"schema": SCHEMA, "campaign": self.campaign, "origin_branch": self.origin_branch,
                "active_branch": self.active_branch,
                "initial": {"accounts": [encode(asdict(a)) for a in initial["accounts"]],
                            "securities": [encode(asdict(s)) for s in initial["securities"]],
                            "cash": encode(initial["cash"]), "caps": encode(initial["caps"]),
                            "positions": [{"account": a, "security": s, **encode(asdict(p))}
                                          for (a, s), p in initial["positions"].items()]},
                "revision": self.revision, "accounts": [encode(asdict(a)) for a in self.accounts.values()],
                "securities": [encode(asdict(s)) for s in self.securities.values()],
                "cash": encode(self.cash), "positions": [{"account": a, "security": s, **encode(asdict(p)), "net": p.net}
                    for (a, s), p in self.positions.items()],
                "orders": [encode(asdict(o)) for o in self.orders.values()],
                "fills": [encode(asdict(f)) for f in self.fills.values()],
                "corporate_actions": [encode(asdict(a)) for a in self.corporate_actions.values()],
                "cancellations": [encode(asdict(c)) for c in self.cancellations.values()],
                "transitions": [encode(asdict(t)) for t in self.transitions.values()],
                "transfers": [encode(asdict(t)) for t in self.transfers.values()],
                "batches": [encode(asdict(b)) for b in self.batches.values()]}

    @staticmethod
    def v1_projection(record: dict) -> dict:
        """The exact supported S-4a format, only when v2 extensions are absent."""
        result = deepcopy(record)
        result["schema"] = LEGACY_SCHEMA
        for key in ("cancellations", "transitions", "transfers"):
            if result.pop(key):
                raise LedgerError("v2_state_has_no_v1_projection")
        def security_fields(security):
            for key in ("status_reason", "status_version", "asset_pool_version", "issuer_alive"):
                security.pop(key)
        def action_fields(action):
            for key in ("funding_account", "credit_account", "reference_value", "loss_amount", "reference_source"):
                action.pop(key)
        for security in (*result["securities"], *result["initial"]["securities"]):
            security_fields(security)
        for action in result["corporate_actions"]:
            action_fields(action)
        for order in result["orders"]:
            order.pop("time_in_force")
            order.pop("expires_at")
        for batch in result["batches"]:
            for key in ("provisions", "cancellations", "transitions", "transfers", "observations", "cash_caps"):
                if batch.pop(key):
                    raise LedgerError("v2_state_has_no_v1_projection")
            for action in batch["corporate_actions"]:
                action_fields(action)
            for order in batch["orders"]:
                order.pop("time_in_force")
                order.pop("expires_at")
        return result

    @classmethod
    def from_record(cls, record: dict) -> Ledger:
        """Restore by replaying complete records, then compare the final snapshot."""
        if record.get("schema") not in (SCHEMA, LEGACY_SCHEMA):
            raise LedgerError("unsupported_ledger_schema")
        def money_fields(row, names):
            return {**row, **{key: Decimal(row[key]) if row[key] is not None else None
                             for key in names if key in row}}
        initial = record["initial"]
        accounts = tuple(Account(**money_fields(a, ("borrowed_cash", "collateral_cash", "margin", "accrued_interest")))
                         for a in initial["accounts"])
        positions = {(p["account"], p["security"]): Position(**{k: v for k, v in p.items()
                     if k not in ("account", "security")}) for p in initial["positions"]}
        ledger = cls(record["campaign"], record["origin_branch"], accounts,
                     tuple(Security(**s) for s in initial["securities"]),
                     {a: Decimal(v) for a, v in initial["cash"].items()}, positions,
                     caps={a: Decimal(v) for a, v in initial["caps"].items()}, active_branch=record["active_branch"])
        for row in record["batches"]:
            ledger.commit(Batch(row["id"], row["expected_revision"],
                tuple(Entry(**money_fields(e, ("delta",))) for e in row["entries"]),
                tuple(Order(**money_fields(o, ("limit_price", "reference_quote", "borrowed_cash", "collateral"))) for o in row["orders"]),
                tuple(Fill(**money_fields(f, ("price",))) for f in row["fills"]),
                tuple(CorporateAction(**money_fields(a, ("amount", "reference_value", "loss_amount"))) for a in row["corporate_actions"]),
                row["source_request_id"], tuple(row["source_wire"]), row["source_window"],
                tuple(Account(**money_fields(a, ("borrowed_cash", "collateral_cash", "margin", "accrued_interest"))) for a in row.get("provisions", ())),
                tuple(Cancellation(**c) for c in row.get("cancellations", ())),
                tuple(SecurityTransition(**t) for t in row.get("transitions", ())),
                tuple(CashTransfer(**money_fields(t, ("amount",))) for t in row.get("transfers", ())),
                tuple(ResourceObservation(**money_fields(o, ("cash",))) for o in row.get("observations", ())),
                tuple((a, Decimal(v)) for a, v in row.get("cash_caps", ()))))
        restored = ledger.to_record() if record["schema"] == SCHEMA else cls.v1_projection(ledger.to_record())
        if restored != record:
            raise LedgerError("ledger_snapshot_mismatch")
        return ledger

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(self.to_record(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
