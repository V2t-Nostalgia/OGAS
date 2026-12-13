"""Offline lifecycle/admission and receipts over the arithmetic ledger.

There is no execution queue, Native transport, price calculation or matching.
Every financial command works on a copy and publishes once after admission and
ledger validation. Local disable/revocation only invalidate orders; cancellation
records still require the independently enabled system-settlement authority.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import asdict, dataclass, is_dataclass, replace
from decimal import Decimal

from .authorization import (
    PLACE,
    Authority,
    Budget,
    Request,
    ScopeBinding,
    Source,
    SystemAuthority,
    Window,
    check_cancel_order,
    check_place_order,
    check_scope,
    check_settlement,
)
from .ledger import (
    CASH,
    ZERO,
    Account,
    Batch,
    Cancellation,
    CashTransfer,
    CorporateAction,
    Entry,
    Fill,
    Ledger,
    LedgerError,
    Order,
    Position,
    ResourceObservation,
    SecurityTransition,
    net_entries,
    stable_id,
)

D = Decimal
MARKET_SCHEMA = "ogas.finance.market.v1"
MARKET_EDGES = {"off": {"active", "recovery_required"},
                "active": {"off", "draining", "recovery_required"},
                "draining": {"off", "recovery_required"},
                "recovery_required": {"off", "active", "draining"}}


def encode(value):
    if is_dataclass(value):
        return encode(asdict(value))
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): encode(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [encode(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(encode(v) for v in value)
    return value


def digest(value):
    return hashlib.sha256(json.dumps(encode(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def allocate_estate(holdings: dict[str, int], funds: int) -> dict[str, int]:
    """Largest remainder, stable account-ID tie break, no floating point."""
    if type(funds) is not int or funds < 0 or any(type(q) is not int or q <= 0 for q in holdings.values()):
        raise LedgerError("invalid_estate_allocation")
    total = sum(holdings.values())
    if not total:
        if funds:
            raise LedgerError("estate_without_beneficiaries")
        return {}
    result = {a: funds * q // total for a, q in holdings.items()}
    priority = sorted(holdings, key=lambda a: (-(funds * holdings[a] % total), a))
    for account in priority[:funds - sum(result.values())]:
        result[account] += 1
    return result


@dataclass(frozen=True)
class MarketState:
    status: str = "off"
    reason: str = "default_disabled"
    version: int = 0
    window: str | None = None
    resume_status: str | None = None


@dataclass(frozen=True)
class FillInstruction:
    order_id: str
    quantity: int
    price: Decimal


class Market:
    def __init__(self, ledger: Ledger):
        self.ledger = deepcopy(ledger)
        self.state = MarketState()
        self.revision = 0
        self.admissions: dict[str, Authority] = {}
        self.invalid_orders: dict[str, str] = {}
        self.revoked_sources: set[str] = set()
        self.unavailable_countries: set[int] = set()
        self.events: list[dict] = []
        self.commands: dict[str, dict] = {}
        self.cash_unknown: set[str] = set()
        self.needs_reconciliation = False

    def _check_campaign(self, window):
        if self.ledger.campaign != window.binding.campaign_id:
            raise LedgerError("campaign_mismatch")

    @staticmethod
    def _control(source):
        if source.kind != "platform" or source.principal_id not in ("player", "finance_system"):
            raise LedgerError("control_not_authorized")

    @staticmethod
    def _source_key(country, source):
        return str(country) + "/" + source.principal_key

    def _key(self, request, namespace):
        return stable_id(self.ledger.campaign, self.ledger.active_branch, "command", digest(namespace) + "/" + request.id)

    def _execute(self, request, namespace, payload, operation):
        if request.branch != self.ledger.active_branch:
            raise LedgerError("stale_branch")
        key = self._key(request, namespace)
        fingerprint = digest({"request": request, "payload": payload})
        if key in self.commands:
            if self.commands[key]["fingerprint"] != fingerprint:
                raise LedgerError("idempotency_conflict")
            return deepcopy(self.commands[key]["result"])
        if request.market_revision != self.revision:
            raise LedgerError("stale_revision")
        candidate = deepcopy(self)
        result = operation(candidate, key)
        candidate.revision += 1
        result = {**encode(result), "request_id": request.id, "branch": candidate.ledger.active_branch,
                  "receipt_key": key, "market_revision": candidate.revision,
                  "ledger_revision": candidate.ledger.revision, "save_confirmed": False,
                  "evidence_level": "offline_ledger"}
        if result["kind"] in ("order_registered", "order_cancelled"):
            result["schema_version"] = "ogas.finance.order_receipt.v1"
        if "fills" in result:
            result["fills"] = [{**fill, "request_id": request.id,
                                "order_request_id": candidate.ledger.orders[fill["order_id"]].source_request_id,
                                "save_confirmed": False, "evidence_level": "offline_ledger",
                                "schema_version": "ogas.finance.fill_receipt.v1",
                                "ledger_revision": candidate.ledger.revision,
                                "market_revision": candidate.revision} for fill in result["fills"]]
        candidate.commands[key] = {"fingerprint": fingerprint, "result": result}
        candidate.events.append({"key": key, "payload_hash": fingerprint, "revision": candidate.revision,
                                 "kind": result["kind"], "market_state": encode(candidate.state)})
        self.__dict__ = candidate.__dict__
        return deepcopy(result)

    def receipt(self, receipt_key):
        """Internal read only; a platform/BYOA endpoint must apply its visibility filter."""
        row = self.commands.get(receipt_key)
        return None if row is None else deepcopy(row["result"])

    def _system(self, authority, window, request, *, activating=False):
        self._check_campaign(window)
        enabled = self.state.status in ("active", "draining") or activating
        check_settlement(authority, window, request, system_enabled=enabled)
        if self.state.status == "recovery_required" and not activating:
            raise LedgerError("recovery_required")

    def _state(self, status, reason, *, window=None, resume_status=None):
        if status not in MARKET_EDGES[self.state.status] or not reason:
            raise LedgerError("invalid_market_transition")
        self.state = MarketState(status, reason, self.state.version + 1,
                                 self.state.window if window is None else window, resume_status)

    def _batch(self, key, window, **fields):
        return Batch(key, self.ledger.revision, source_request_id=key,
                     source_window=window, **fields)

    def _cancel_records(self, key, window, order_ids, reason):
        return tuple(Cancellation(key + "/cancel/" + oid, oid,
                     self.ledger.order_state(oid)["remaining"], reason, window, key)
                     for oid in order_ids if self.ledger.order_state(oid)["remaining"] > 0)

    def _open_orders(self, *, security=None):
        return [oid for oid, order in self.ledger.orders.items()
                if self.ledger.order_state(oid)["remaining"] > 0 and (security is None or order.security == security)]

    def activate(self, request: Request, authority: Authority | SystemAuthority, window: Window):
        self._system(authority, window, request, activating=True)
        def apply(book, key):
            if book.state.status != "off":
                raise LedgerError("market_not_off")
            if book.needs_reconciliation:
                raise LedgerError("recovery_required")
            expired = [oid for oid in book._open_orders() if oid in book.invalid_orders or book.ledger.orders[oid].window != window.window_id]
            if expired:
                book.ledger.commit(book._batch(key, window.window_id,
                    cancellations=book._cancel_records(key, window.window_id, expired, "expired_or_disabled")))
            book._state("active", "explicitly_enabled", window=window.window_id)
            return {"kind": "market_activated"}
        return self._execute(request, authority.scope, ("activate", authority, window), apply)

    def open_window(self, request, authority, window):
        self._system(authority, window, request)
        def apply(book, key):
            if window.window_id == book.state.window:
                raise LedgerError("window_already_open")
            cancelled = book._cancel_records(key, window.window_id, book._open_orders(), "expired")
            book.ledger.commit(book._batch(key, window.window_id, cancellations=cancelled))
            book.state = replace(book.state, window=window.window_id, version=book.state.version + 1, reason="new_window")
            return {"kind": "window_opened", "expired": len(cancelled)}
        return self._execute(request, authority.scope, ("open_window", authority, window), apply)

    def hard_off(self, request, source: Source):
        self._control(source)
        def apply(book, key):
            if book.state.status != "off":
                book._state("off", "hard_off")
            else:
                book.state = replace(book.state, reason="hard_off", version=book.state.version + 1)
            book.needs_reconciliation = True
            for oid in book._open_orders():
                book.invalid_orders[oid] = "system_off"
            return {"kind": "market_disabled", "mode": "hard_off"}
        return self._execute(request, source, ("hard_off", source), apply)

    def revoke(self, request, source: Source, *, country_id: int, permission_revision: int | None = None,
               principal: Source | None = None):
        self._control(source)
        def apply(book, key):
            if principal is not None and permission_revision is None:
                book.revoked_sources.add(book._source_key(country_id, principal))
            affected = []
            for oid in book._open_orders():
                origin = book.admissions.get(oid)
                if (origin and origin.country_id == country_id
                        and (principal is None or origin.scope.source.principal_key == principal.principal_key)
                        and (permission_revision is None or origin.permission_revision < permission_revision)):
                    book.invalid_orders[oid] = "principal_revoked" if permission_revision is None else "placement_revoked"
                    affected.append(oid)
            return {"kind": "orders_logically_invalidated", "orders": affected}
        return self._execute(request, source, ("revoke", source, country_id, permission_revision, principal), apply)

    def _tradable(self, order, window):
        if self.state.status != "active":
            raise LedgerError("market_not_active")
        if self.state.window != window.window_id or order.window != window.window_id:
            raise LedgerError("order_expired")
        security = self.ledger.securities.get(order.security)
        if security is None:
            raise LedgerError("security_mapping_missing")
        if security.status != "active":
            raise LedgerError("security_not_active")
        if not security.issuer_alive or self.ledger.accounts[security.issuer_account].country_ref in self.unavailable_countries:
            raise LedgerError("issuer_unavailable")

    def _reservations(self, account, window, security, *, source=None):
        cash, buy, sell = D(0), 0, 0
        for oid in self._open_orders():
            order = self.ledger.orders[oid]
            if oid in self.invalid_orders or order.account != account or order.window != window:
                continue
            if source is not None and self.admissions[oid].scope.source.principal_key != source.principal_key:
                continue
            remaining = self.ledger.order_state(oid)["remaining"]
            if order.side == "buy":
                cash += order.limit_price * remaining
                if order.security == security:
                    buy += remaining
            elif order.security == security:
                sell += remaining
        spent = sum((f.price * f.quantity for f in self.ledger.fills.values()
                     if f.window == window and self.ledger.orders[f.order_id].account == account
                     and self.ledger.orders[f.order_id].side == "buy"
                     and (source is None or self.admissions[f.order_id].scope.source.principal_key == source.principal_key)), D(0))
        return cash, buy, sell, spent

    def register_order(self, request, authority, window, order: Order, *, extra_cash_spent=ZERO, extra_source_spent=ZERO):
        self._check_campaign(window)
        if order.account not in self.ledger.accounts:
            raise LedgerError("account_missing")
        country = self.ledger.accounts[order.account].country_ref
        # Admission is always checked before cache lookup; unpaused POST never queues.
        check_scope(authority, window, country_id=country, permission_revision=request.permission_revision)
        def apply(book, key):
            book._tradable(order, window)
            if country in book.unavailable_countries or book._source_key(country, authority.scope.source) in book.revoked_sources:
                raise LedgerError("principal_or_country_unavailable")
            if order.source_request_id != request.id:
                raise LedgerError("order_request_mismatch")
            cash, buy, sell, spent = book._reservations(order.account, window.window_id, order.security)
            source_cash, _, _, source_spent = book._reservations(order.account, window.window_id, order.security,
                                                                source=authority.scope.source)
            check_place_order(order, authority, window, request, country_id=country,
                cash_reserved=cash, cash_spent=spent+extra_cash_spent, position_quantity=book.ledger.positions.get((order.account, order.security), Position()).custody,
                buy_reserved=buy, sell_reserved=sell, available_cash=book.ledger.cash.get(order.account, D(0)),
                source_reserved=source_cash, source_spent=source_spent+extra_source_spent)
            if order.account not in book.ledger.cash or order.account in book.cash_unknown:
                raise LedgerError("cash_balance_unknown")
            book.ledger.commit(book._batch(key, window.window_id, orders=(order,)))
            book.admissions[order.id] = authority
            return {"kind": "order_registered", "request_id": request.id, "order_id": order.id,
                    "registered_quantity": order.quantity, "does_not_confirm_fill": True}
        return self._execute(request, authority.scope, ("register", authority, window, order, extra_cash_spent, extra_source_spent), apply)

    def cancel_order(self, request, authority, system_authority, window, order_id):
        order = self.ledger.orders[order_id]
        origin = self.admissions[order_id]
        check_cancel_order(authority, window, request, country_id=self.ledger.accounts[order.account].country_ref,
                           origin=origin.scope.source)
        self._system(system_authority, window, replace(request, permission_revision=system_authority.permission_revision))
        def apply(book, key):
            records = book._cancel_records(key, window.window_id, (order_id,), "cancelled")
            book.ledger.commit(book._batch(key, window.window_id, cancellations=records))
            return {"kind": "order_cancelled", "order_id": order_id,
                    "cancelled_quantity": sum(c.quantity for c in records)}
        return self._execute(request, authority.scope, ("cancel", authority, system_authority, window, order_id), apply)

    def flush_invalidated(self, request, authority, window):
        self._system(authority, window, request)
        def apply(book, key):
            records = book._cancel_records(key, window.window_id,
                [oid for oid in book._open_orders() if oid in book.invalid_orders], "authorization_invalidated")
            book.ledger.commit(book._batch(key, window.window_id, cancellations=records))
            return {"kind": "orders_cancelled", "count": len(records)}
        return self._execute(request, authority.scope, ("flush_invalidated", authority, window), apply)

    def order_observation(self, order_id):
        order = self.ledger.orders[order_id]
        state = self.ledger.order_state(order_id)
        reasons = [c.reason for c in self.ledger.cancellations.values() if c.order_id == order_id]
        invalid = self.invalid_orders.get(order_id)
        status = ("expired" if reasons and reasons[-1] in ("expired", "expired_or_disabled") else "cancelled") if state["cancelled"] else (
            "filled" if not state["remaining"] else "partially_filled" if state["filled"] else "registered")
        if invalid and state["remaining"]:
            status = "logically_invalid"
        security = self.ledger.securities[order.security]
        if not invalid and state["remaining"] and security.status == "halted":
            status = "suspended"
        if not invalid and state["remaining"] and self.state.status == "recovery_required":
            status = "suspended"
        return {**state, "schema_version": "ogas.finance.order_observation.v1",
                "status": status, "invalid_reason": invalid,
                "reason": reasons[-1] if state["cancelled"] else invalid or (
                    self.state.reason if self.state.status == "recovery_required" else security.status_reason),
                "version": self.revision,
                "reserved_cash": str(order.limit_price * state["remaining"] if order.side == "buy" and not invalid else 0),
                "reserved_shares": state["remaining"] if order.side == "sell" and not invalid else 0}

    def _with_caps(self, batch, capacities):
        caps = []
        accounts = {**self.ledger.accounts, **{a.id: a for a in batch.provisions}}
        for (account, asset), value in net_entries(batch.entries).items():
            if asset == CASH and value > 0 and accounts[account].kind == "country":
                capacity = capacities.get(account)
                if not isinstance(capacity, Decimal) or not capacity.is_finite() or capacity < 0:
                    raise LedgerError("capacity_missing")
                caps.append((account, capacity))
        return replace(batch, cash_caps=tuple(caps))

    def settle(self, request, authority, window, instructions: tuple[FillInstruction, ...], *, authorities: tuple[Authority, ...], capacities: dict,
               retained_funding: dict[str, str] | None = None):
        self._system(authority, window, request)
        def apply(book, key):
            entries, fills, actions, transfers = [], [], [], []
            current = {(a.country_id, a.scope.source.key): a for a in authorities}
            receipts = []
            for index, instruction in enumerate(instructions):
                order = book.ledger.orders.get(instruction.order_id)
                origin = book.admissions.get(instruction.order_id)
                if order is None or origin is None:
                    raise LedgerError("order_authority_missing")
                book._tradable(order, window)
                if (order.id in book.invalid_orders or book._source_key(origin.country_id, origin.scope.source) in book.revoked_sources
                        or origin.country_id in book.unavailable_countries):
                    raise LedgerError("order_logically_invalid")
                now = current.get((origin.country_id, origin.scope.source.key))
                # A registered order is saved market state, not a suspended old
                # Native submission. Rebind execution identity on every fill,
                # while retaining principal, grants and risk terms unchanged.
                contract = lambda a: (a.country_id, a.permission_revision, a.budget_revision, a.external_grant_revision,
                                      frozenset(a.actions), a.budget,
                                      a.scope.campaign_id, a.scope.actor_country_id, a.scope.source)
                if now is None or contract(now) != contract(origin) or PLACE not in now.actions:
                    raise LedgerError("order_authority_changed")
                check_scope(now, window, country_id=origin.country_id, permission_revision=origin.permission_revision)
                if (type(instruction.quantity) is not int or not isinstance(instruction.price, Decimal)
                        or not instruction.price.is_finite() or instruction.quantity <= 0 or instruction.price <= 0):
                    raise LedgerError("invalid_fill")
                security = book.ledger.securities[order.security]
                buyer, seller = (order.account, security.treasury_account) if order.side == "buy" else (security.treasury_account, order.account)
                if buyer in book.cash_unknown or seller in book.cash_unknown:
                    raise LedgerError("cash_balance_unknown")
                fid = key + f"/fill/{index}"
                fill = Fill(fid, order.id, buyer, seller, order.security, instruction.quantity,
                            instruction.price, window.window_id, key)
                amount = instruction.quantity * instruction.price
                if order.side == "sell" and retained_funding and order.security in retained_funding:
                    fund = retained_funding[order.security]
                    transfers.append(CashTransfer(key + f"/buyback_funding/{index}", fund, buyer, amount,
                                     "buyback_funding", order.security, window.window_id, key))
                    entries.extend((Entry(fund, CASH, -amount), Entry(buyer, CASH, amount)))
                q = instruction.quantity
                sign = 1 if order.side == "buy" else -1
                entries.extend((Entry(buyer, CASH, -amount), Entry(seller, CASH, amount),
                    Entry(buyer, order.security, D(q)), Entry(seller, order.security, D(-q)),
                    Entry(security.treasury_account, order.security, D(sign*q)),
                    Entry(book.ledger.control, order.security, D(-sign*q))))
                fills.append(fill)
                actions.append(CorporateAction(key + f"/ca/{index}", "issue" if sign==1 else "burn",
                    order.security, security.treasury_account, q, D(0), window.window_id, key))
                receipts.append({"kind": "fill_recorded", "fill_id": fid, "order_id": order.id,
                    "buyer": buyer, "seller": seller, "quantity": q, "price": str(instruction.price),
                    "amount": str(amount), "batch_id": key,
                    "loss_amount": "0", "loss_basis": "contractual_cash_settled_in_full",
                    "execution_shortfall_amount": None if order.reference_quote is None else str(max(D(0),
                        (instruction.price-order.reference_quote)*q*(1 if order.side=="buy" else -1))),
                    "execution_shortfall_basis": "reference_quote_unavailable" if order.reference_quote is None else "reference_quote",
                    "reference_quote": None if order.reference_quote is None else str(order.reference_quote)})
            batch = book._batch(key, window.window_id, entries=tuple(entries), fills=tuple(fills), corporate_actions=tuple(actions), transfers=tuple(transfers))
            book.ledger.commit(book._with_caps(batch, capacities))
            return {"kind": "fills_recorded", "fills": receipts}
        return self._execute(request, authority.scope, ("settle", authority, window, instructions, authorities, capacities, retained_funding), apply)

    def fill_receipt(self, fill_id):
        for row in self.commands.values():
            for fill in row["result"].get("fills", ()):
                if fill["fill_id"] == fill_id:
                    return deepcopy(fill)
        return None

    def security_event(self, request, authority, window, security_id, trigger, *, source_save_hash,
                       asset_pool_version=None, confirmed_absent=False):
        self._system(authority, window, request)
        def apply(book, key):
            security = book.ledger.securities[security_id]
            if not source_save_hash:
                raise LedgerError("evidence_missing")
            alive = None
            if trigger in ("issuer_extinct", "issuer_annexed"):
                target, alive = "closing", False
            elif trigger == "industry_disappeared":
                if not confirmed_absent:
                    raise LedgerError("industry_absence_unconfirmed")
                target = "closing"
            elif trigger in ("data_missing", "quote_stale", "player_halt", "industry_unknown"):
                target = "halted"
            elif trigger == "ownership_changed":
                if asset_pool_version is None or asset_pool_version <= security.asset_pool_version:
                    raise LedgerError("stale_asset_pool")
                target = "halted"
            elif trigger == "finalize_default":
                if security.status != "defaulted" or security.issued != 0:
                    raise LedgerError("exit_not_settled")
                target = "delisted"
            else:
                raise LedgerError("unsupported_security_event")
            cancel_ids = set(book._open_orders(security=security_id)) if target == "closing" else set()
            if alive is False:
                country = book.ledger.accounts[security.issuer_account].country_ref
                book.unavailable_countries.add(country)
                cancel_ids.update(oid for oid in book._open_orders()
                                  if book.ledger.accounts[book.ledger.orders[oid].account].country_ref == country)
            related = [security]
            if alive is False:
                related = [s for s in book.ledger.securities.values()
                           if s.issuer_account == security.issuer_account and s.status in ("active", "halted", "closing")]
                for other in related:
                    cancel_ids.update(book._open_orders(security=other.id))
            transitions = tuple(SecurityTransition(key + f"/state/{index}", s.id, s.status_version,
                target, trigger, window.window_id, key, asset_pool_version if s.id == security_id else None, alive)
                for index, s in enumerate(related))
            book.ledger.commit(book._batch(key, window.window_id, transitions=transitions,
                cancellations=book._cancel_records(key, window.window_id, sorted(cancel_ids), trigger)))
            return {"kind": "security_state_changed", "security_id": security_id,
                    "status": book.ledger.securities[security_id].status, "reason": trigger, "source_save_hash": source_save_hash,
                    "affected_securities": [s.id for s in related],
                    "version": book.ledger.securities[security_id].status_version}
        return self._execute(request, authority.scope, ("security_event", authority, window, security_id,
            trigger, source_save_hash, asset_pool_version, confirmed_absent), apply)

    def resume_security(self, request, authority, window, security_id, *, data_available,
                        quote_fresh, mapping_confirmed, issuer_exists, source_save_hash):
        self._system(authority, window, request)
        def apply(book, key):
            security = book.ledger.securities[security_id]
            if (security.status != "halted" or not security.issuer_alive or not all(
                    (data_available, quote_fresh, mapping_confirmed, issuer_exists, source_save_hash))):
                raise LedgerError("resumption_conditions_missing")
            transition = SecurityTransition(key + "/resume", security_id, security.status_version,
                "active", "inputs_revalidated", window.window_id, key)
            book.ledger.commit(book._batch(key, window.window_id, transitions=(transition,)))
            return {"kind": "security_resumed", "security_id": security_id, "source_save_hash": source_save_hash}
        return self._execute(request, authority.scope, ("resume", authority, window, security_id,
            data_available, quote_fresh, mapping_confirmed, issuer_exists, source_save_hash), apply)

    def begin_drain(self, request, authority, window):
        self._system(authority, window, request)
        def apply(book, key):
            book._state("draining", "player_drain")
            book.ledger.commit(book._batch(key, window.window_id,
                cancellations=book._cancel_records(key, window.window_id, book._open_orders(), "draining")))
            return {"kind": "market_draining", "holdings_policy": "retain_dormant"}
        return self._execute(request, authority.scope, ("begin_drain", authority, window), apply)

    def finish_drain(self, request, authority, window):
        self._system(authority, window, request)
        def apply(book, key):
            if book.state.status != "draining" or book._open_orders():
                raise LedgerError("drain_incomplete")
            book._state("off", "drained")
            book.needs_reconciliation = True
            return {"kind": "market_disabled", "mode": "drain", "holdings_policy": "retain_dormant"}
        return self._execute(request, authority.scope, ("finish_drain", authority, window), apply)

    def estate_account(self, security_id):
        return stable_id(self.ledger.campaign, self.ledger.origin_branch, "estate", security_id)

    def credit_account(self, security_id, holder):
        return stable_id(self.ledger.campaign, self.ledger.origin_branch, "exit_credit", security_id + "/" + holder)

    def fund_estate(self, request, authority, window, security_id, amount):
        self._system(authority, window, request)
        def apply(book, key):
            security = book.ledger.securities[security_id]
            if (not security.issuer_alive or security.status in ("defaulted", "delisted")
                    or book.ledger.accounts[security.issuer_account].country_ref in book.unavailable_countries
                    or security.treasury_account in book.cash_unknown):
                raise LedgerError("estate_funding_closed")
            estate = book.estate_account(security_id)
            country = book.ledger.accounts[security.issuer_account].country_ref
            provisions = () if estate in book.ledger.accounts else (Account(estate, country, "estate"),)
            transfer = CashTransfer(key + "/fund", security.treasury_account, estate, amount,
                                    "estate_funding", security_id, window.window_id, key)
            entries = (Entry(security.treasury_account, CASH, -amount), Entry(estate, CASH, amount))
            book.ledger.commit(book._batch(key, window.window_id, entries=entries,
                                           provisions=provisions, transfers=(transfer,)))
            return {"kind": "estate_funded", "estate": estate, "amount": str(amount)}
        return self._execute(request, authority.scope, ("fund_estate", authority, window, security_id, amount), apply)

    def settle_exit(self, request, authority, window, security_id, *, reference_price, reference_source):
        self._system(authority, window, request)
        def apply(book, key):
            security = book.ledger.securities[security_id]
            if security.status != "closing":
                raise LedgerError("security_not_closing")
            if not isinstance(reference_price, Decimal) or not reference_price.is_finite() or reference_price < 0 or not reference_source:
                raise LedgerError("exit_valuation_missing")
            estate = book.estate_account(security_id)
            country = book.ledger.accounts[security.issuer_account].country_ref
            provisions = [] if estate in book.ledger.accounts else [Account(estate, country, "estate")]
            funds = book.ledger.cash.get(estate, D(0))
            if funds != funds.to_integral_value():
                raise LedgerError("fractional_estate")
            holders = {account: position.custody for (account, sec), position in book.ledger.positions.items()
                       if sec == security_id and account not in (book.ledger.control, security.treasury_account)
                       and position.custody > 0}
            allocations = allocate_estate(holders, int(funds))
            entries, actions, losses = [], [], {}
            for index, holder in enumerate(sorted(holders)):
                credit = book.credit_account(security_id, holder)
                if credit not in book.ledger.accounts:
                    provisions.append(Account(credit, book.ledger.accounts[holder].country_ref, "escrow"))
                quantity, payout = holders[holder], D(allocations[holder])
                value = reference_price * quantity
                losses[holder] = max(value - payout, D(0))
                actions.append(CorporateAction(key + f"/liquidation/{index}", "liquidation", security_id,
                    security.treasury_account, quantity, payout, window.window_id, key, holder,
                    estate, credit, value, losses[holder], reference_source))
                entries.extend((Entry(estate, CASH, -payout), Entry(credit, CASH, payout),
                                Entry(holder, security_id, D(-quantity)), Entry(book.ledger.control, security_id, D(quantity))))
            treasury_quantity = book.ledger.positions.get((security.treasury_account, security_id), Position()).custody
            if treasury_quantity:
                actions.append(CorporateAction(key + "/retire_treasury", "burn", security_id,
                    security.treasury_account, treasury_quantity, D(0), window.window_id, key))
                entries.extend((Entry(security.treasury_account, security_id, D(-treasury_quantity)),
                                Entry(book.ledger.control, security_id, D(treasury_quantity))))
            status = "defaulted" if any(losses.values()) else "delisted"
            transition = SecurityTransition(key + "/settled", security_id, security.status_version,
                status, "insufficient_estate" if status == "defaulted" else "estate_distributed", window.window_id, key)
            book.ledger.commit(book._batch(key, window.window_id, entries=tuple(entries),
                corporate_actions=tuple(actions), provisions=tuple(provisions), transitions=(transition,)))
            return {"kind": "exit_settled", "security_id": security_id, "status": status,
                    "distributed": str(funds), "allocations": allocations, "losses": encode(losses),
                    "exit_receipts": [{"corporate_action_id": a.id, "batch_id": key,
                        "holder": a.beneficiary, "quantity": a.quantity, "amount": str(a.amount),
                        "reference_value": str(a.reference_value), "loss_amount": str(a.loss_amount),
                        "reference_source": a.reference_source} for a in actions if a.kind == "liquidation"],
                    "cash_location": "beneficiary_escrow", "reference_source": reference_source}
        return self._execute(request, authority.scope, ("settle_exit", authority, window, security_id,
            reference_price, reference_source), apply)

    def withdraw_exit_credit(self, request, authority, window, security_id, holder, *, capacities, amount=None):
        self._system(authority, window, request)
        def apply(book, key):
            if book.ledger.accounts[holder].country_ref in book.unavailable_countries or holder in book.cash_unknown:
                raise LedgerError("recipient_unavailable")
            credit = book.credit_account(security_id, holder)
            value = book.ledger.cash.get(credit, D(0)) if amount is None else amount
            transfer = CashTransfer(key + "/withdraw", credit, holder, value, "exit_withdrawal",
                                    security_id, window.window_id, key)
            batch = book._batch(key, window.window_id,
                entries=(Entry(credit, CASH, -value), Entry(holder, CASH, value)), transfers=(transfer,))
            book.ledger.commit(book._with_caps(batch, capacities))
            return {"kind": "exit_credit_withdrawn", "holder": holder, "amount": str(value)}
        return self._execute(request, authority.scope, ("withdraw_exit_credit", authority, window, security_id,
            holder, capacities, amount), apply)

    def begin_recovery(self, request, source: Source, reason="disconnected"):
        self._control(source)
        def apply(book, key):
            previous = book.state.status
            book._state("recovery_required", reason, resume_status=previous)
            book.needs_reconciliation = True
            return {"kind": "recovery_required", "reason": reason}
        return self._execute(request, source, ("begin_recovery", source, reason), apply)

    def financial_state(self):
        return {"ledger_revision": self.ledger.revision,
                "positions": [{"account": a, "security": s, "quantity": p.custody}
                              for (a, s), p in sorted(self.ledger.positions.items())],
                "issued": {s.id: s.issued for s in self.ledger.securities.values()},
                "protected_cash": {a: str(v) for a, v in self.ledger.cash.items()
                                   if self.ledger.accounts[a].kind != "country"}}

    def reconnect(self, request, authority, window, *, observed_financial_state, country_cash,
                  source_save_hash, reopen=False):
        self._system(authority, window, request, activating=True)
        def apply(book, key):
            if book.state.status not in ("off", "recovery_required") or not book.needs_reconciliation:
                raise LedgerError("recovery_not_required")
            if observed_financial_state != book.financial_state():
                raise LedgerError("reconciliation_mismatch")
            required = {a.id for a in book.ledger.accounts.values() if a.kind == "country"}
            if set(country_cash) != required or not source_save_hash:
                raise LedgerError("reconciliation_fields_missing")
            target = book.state.resume_status if book.state.status == "recovery_required" else "off"
            if target == "off":
                if not reopen:
                    raise LedgerError("explicit_reopen_required")
                target = "active"
            observations = []
            book.cash_unknown = {a for a, value in country_cash.items() if value is None}
            for account, value in country_cash.items():
                if value is not None:
                    observations.append(ResourceObservation(account, value, source_save_hash, window.window_id))
            expired = [oid for oid in book._open_orders()
                       if book.ledger.orders[oid].window != window.window_id or oid in book.invalid_orders]
            book.ledger.commit(book._batch(key, window.window_id, observations=tuple(observations),
                cancellations=book._cancel_records(key, window.window_id, expired, "expired")))
            book._state(target, "reconciled_without_catchup", window=window.window_id)
            book.needs_reconciliation = False
            return {"kind": "reconnected", "expired_orders": len(expired), "catchup_months": 0,
                    "source_save_hash": source_save_hash}
        return self._execute(request, authority.scope, ("reconnect", authority, window, observed_financial_state,
            country_cash, source_save_hash, reopen), apply)

    def to_record(self):
        return {"schema": MARKET_SCHEMA, "ledger": self.ledger.to_record(), "state": encode(self.state),
                "revision": self.revision, "admissions": {oid: encode(a) for oid, a in self.admissions.items()},
                "invalid_orders": dict(self.invalid_orders), "revoked_sources": sorted(self.revoked_sources),
                "unavailable_countries": sorted(self.unavailable_countries),
                "cash_unknown": sorted(self.cash_unknown), "needs_reconciliation": self.needs_reconciliation,
                "events": deepcopy(self.events), "commands": deepcopy(self.commands)}

    @classmethod
    def from_record(cls, record):
        if record.get("schema") != MARKET_SCHEMA:
            raise LedgerError("unsupported_market_schema")
        result = cls(Ledger.from_record(record["ledger"]))
        result.state = MarketState(**record["state"])
        if result.state.status not in MARKET_EDGES:
            raise LedgerError("invalid_market_state")
        result.revision = record["revision"]
        for oid, row in record["admissions"].items():
            scope = {**row["scope"], "source": Source(**row["scope"]["source"])}
            budget = row["budget"]
            if budget is not None:
                budget = Budget(**{**budget, "securities": tuple(budget["securities"]),
                    "max_order_cash": D(budget["max_order_cash"]), "max_window_cash": D(budget["max_window_cash"]),
                    "source_window_cash": None if budget.get("source_window_cash") is None else D(budget["source_window_cash"])})
            result.admissions[oid] = Authority(row["country_id"], row["permission_revision"], tuple(row["actions"]),
                ScopeBinding(**scope), budget, row["principal_active"], row["country_exists"],
                row.get("budget_revision", 0), row.get("external_grant_revision", 0))
            if oid not in result.ledger.orders:
                raise LedgerError("order_authority_missing")
        result.invalid_orders = dict(record["invalid_orders"])
        result.revoked_sources = set(record["revoked_sources"])
        result.unavailable_countries = set(record["unavailable_countries"])
        result.cash_unknown = set(record["cash_unknown"])
        result.needs_reconciliation = record["needs_reconciliation"]
        result.events = deepcopy(record["events"])
        result.commands = deepcopy(record["commands"])
        canonical = deepcopy(record)
        for row in canonical["admissions"].values():
            row.setdefault("budget_revision", 0)
            row.setdefault("external_grant_revision", 0)
            if row["budget"] is not None:
                row["budget"].setdefault("source_window_cash", None)
        if result.to_record() != canonical:
            raise LedgerError("market_snapshot_mismatch")
        return result

    def fingerprint(self):
        return digest(self.to_record())

    def fork(self, branch):
        result = deepcopy(self)
        result.ledger = self.ledger.fork(branch)
        result.revision += 1
        result.state = MarketState("recovery_required", "restored_save_branch", self.state.version + 1,
                                   self.state.window, self.state.status)
        result.needs_reconciliation = True
        result.events.append({"kind": "branch_fork", "from_branch": self.ledger.active_branch,
                              "to_branch": branch, "revision": result.revision,
                              "market_state": encode(result.state)})
        return result
