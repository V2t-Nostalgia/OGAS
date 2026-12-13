"""Finance platform seam, intentionally unregistered in HTTP/BYOA/Edition.

The owner supplies authenticated ExecutionScopes and freshly read Native facts.
This module issues an independent server-only settlement capability, persists
commands before dispatch, and publishes the arithmetic book only after save proof.
No engine rollback, production transport or permission catalog is implied.
"""

from __future__ import annotations

import json
import secrets
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal as D
from functools import wraps
from hmac import compare_digest
from hmac import digest as hmac_digest

from iag.finance.authorization import (
    PLACE,
    Authority,
    Budget,
    Request,
    ScopeBinding,
    SettlementBinding,
    Source,
    SystemAuthority,
    Window,
    check_window,
)
from iag.finance.ledger import LedgerError
from iag.finance.market import FillInstruction, Market, digest, encode
from iag.stellaris.execution.execution_scope import ExecutionScope

ISSUE = "finance.issue"
BUYBACK = "finance.buyback"
RESERVE = "finance.reserve_issuer_funds"
SUBJECT = "finance_system_settlement"


def synchronized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self.platform._lock:
            return method(self, *args, **kwargs)

    return call


@dataclass(frozen=True)
class SystemScope:
    campaign_id: str
    world_identity: int
    world_generation: int
    identity_hash: str
    branch: int
    window: str
    grant_epoch: int
    batch_digest: str
    signature: str
    subject: str = SUBJECT
    schema_version: str = "ogas.finance.system_scope.v1"


@dataclass(frozen=True)
class BatchLimits:
    """Explicit offline/configured bounds; no values are qualified live yet."""

    max_orders: int
    max_countries: int
    max_entries: int
    max_bytes: int

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in asdict(self).values()):
            raise LedgerError("batch_limits_missing")


class FinancePlatform:
    def __init__(
        self, platform, market: Market, *, test_instance=False, limits: BatchLimits
    ):
        self.platform, self.store, self.market = platform, platform.store, market
        if platform.session_id != market.ledger.campaign:
            raise LedgerError("campaign_mismatch")
        self.test_instance, self.limits = test_instance, limits
        self.ns = "finance_platform/" + market.ledger.campaign
        self.key = secrets.token_bytes(
            32
        )  # never returned, external tokens cannot mint this scope
        self.epoch = self.store.get(self.ns, "grant_epoch", 0) + 1
        self.binding = None
        self.controller = None
        self.frozen = False
        self.records = self.store.get(self.ns, "records", {})
        self.order_records = self.store.get(self.ns, "orders", {})
        for row in self.records.values():
            if row["status"] in ("publishing", "pending_save", "prepared", "unknown"):
                row["status"] = "stale_world"
        self._persist()

    def _persist(self):
        self.store.put_many(
            (
                (self.ns, "grant_epoch", self.epoch),
                (self.ns, "records", self.records),
                (self.ns, "orders", self.order_records),
            )
        )

    @synchronized
    def enable_settlement(self, enabled: bool):
        """Trusted local server configuration; not an external/empire action."""
        if type(enabled) is not bool:
            raise LedgerError("invalid_settlement_switch")
        self.store.put(self.ns, "settlement_enabled", enabled)

    @synchronized
    def world_changed(self):
        """Call for every Native lifecycle epoch, including same-save reload."""
        self.epoch += 1
        self.binding = self.controller = None
        for row in self.records.values():
            if row["status"] in ("prepared", "publishing", "pending_save", "unknown"):
                row["status"] = "stale_world"
        self._persist()

    @synchronized
    def confirm_world(
        self,
        scope: ExecutionScope,
        window: Window,
        *,
        source_save_hash: str,
        observed_projection: dict,
        restored_market: Market | None = None,
    ):
        check_window(window)
        book = restored_market if restored_market is not None else self.market
        if (
            scope.source.kind != "platform"
            or scope.kind != "local_player"
            or scope.campaign_id != book.ledger.campaign
            or book.ledger.campaign != self.market.ledger.campaign
            or not source_save_hash
            or ScopeBinding.from_execution_scope(
                scope.model_dump(mode="json"),
                actor_country_id=scope.identity.country_id,
            )
            != window.binding
            or observed_projection != self.projection(book)
        ):
            raise LedgerError("world_confirmation_mismatch")
        self.world_changed()  # reconfirming the same file never revives old capabilities
        self.market = deepcopy(book)
        self.controller = scope
        self.binding = {
            "campaign_id": scope.campaign_id,
            "world_identity": scope.identity.world_identity,
            "world_generation": scope.world_generation,
            "identity_hash": digest(scope.identity.model_dump(mode="json")),
            "branch": self.market.ledger.active_branch,
            "window": window.window_id,
            "grant_epoch": self.epoch,
        }
        self.frozen = False
        self.store.put(
            self.ns,
            "last_confirmation",
            {**self.binding, "source_save_hash": source_save_hash},
        )

    def _ready(self, window):
        check_window(window)
        if not self.test_instance:
            raise LedgerError("finance_requires_test_instance")
        if self.binding is None:
            raise LedgerError("world_regrant_required")
        if self.frozen:
            raise LedgerError("unknown_financial_outcome_frozen")
        if any(
            row["binding"] == self.binding
            and row["status"] in ("publishing", "pending_save")
            for row in self.records.values()
        ):
            raise LedgerError("batch_verification_pending")
        current = ScopeBinding.from_execution_scope(
            self.controller.model_dump(mode="json"),
            actor_country_id=self.controller.identity.country_id,
        )
        if (
            window.binding != current
            or window.window_id != self.binding["window"]
            or self.market.ledger.active_branch != self.binding["branch"]
        ):
            raise LedgerError("stale_world")

    @synchronized
    def configure_budget(self, country, budget: Budget, *, source_caps: dict[str, D]):
        revision = (
            self.store.get(self.ns, "budget/" + str(country), {}).get("revision", 0) + 1
        )
        self.store.put(
            self.ns,
            "budget/" + str(country),
            {
                "revision": revision,
                "budget": encode(budget),
                "source_caps": encode(source_caps),
            },
        )

    def authority(self, scope: ExecutionScope, *, action=PLACE):
        """Server adapter: grants/config and token liveness are not request fields."""
        country = scope.identity.country_id
        config = self.platform.execution_config(country)
        actions = (
            set(config.get("allowed_actions", ()))
            if config.get("execution_authorized")
            else set()
        )
        active = True
        ext_revision = 0
        if scope.source.kind == "external_token":
            token = self.store.get("byoa_tokens", scope.source.principal_id)
            active = bool(
                token
                and token["session_id"] == scope.campaign_id
                and token["country_id"] == country
                and token["profile"] == "submit_actions"
                and token["revoked_at"] is None
                and datetime.fromisoformat(token["expires_at"]) > datetime.now(UTC)
                and token.get("department") == scope.source.department
            )
            actions &= set(
                self.store.get(
                    "byoa_action_grants/" + scope.campaign_id, str(country), []
                )
            )
            ext_revision = self.store.get(
                "byoa_action_grant_revisions/" + scope.campaign_id,
                str(country) + "/" + action,
                0,
            )
        binding = ScopeBinding.from_execution_scope(
            scope.model_dump(mode="json"), actor_country_id=country
        )
        record = self.store.get(self.ns, "budget/" + str(country))
        budget = None
        if record:
            fields = record["budget"]
            budget = Budget(
                **{
                    **fields,
                    "securities": tuple(fields["securities"]),
                    "max_order_cash": D(fields["max_order_cash"]),
                    "max_window_cash": D(fields["max_window_cash"]),
                    "source_window_cash": D(
                        record["source_caps"].get(binding.source.principal_key, "0")
                    ),
                }
            )
        return Authority(
            country,
            config.get("permission_revision", 0),
            tuple(sorted(actions)),
            binding,
            budget,
            active,
            True,
            0 if record is None else record["revision"],
            ext_revision,
        )

    def _engine_system(self, window):
        """The arithmetic system actor is independent of every empire's grant."""
        binding = SettlementBinding(
            window.binding.campaign_id,
            window.binding.identity_hash,
            window.binding.world_generation,
            window.window_id,
            self.epoch,
        )
        return SystemAuthority(self.epoch, binding), window

    def _check_actor(self, scope, window):
        self._ready(window)
        if scope.source.department not in (None, "economy"):
            raise LedgerError("outside_department_scope")
        if (
            scope.campaign_id != self.binding["campaign_id"]
            or scope.world_generation != self.binding["world_generation"]
            or scope.identity.world_identity != self.binding["world_identity"]
            or any(
                getattr(scope.identity, k) != getattr(self.controller.identity, k)
                for k in (
                    "build_id",
                    "sdk_fingerprint",
                    "process_id",
                    "process_start_ticks",
                    "instance_id",
                )
            )
        ):
            raise LedgerError("stale_order_scope")

    def _order_live(self, order_id):
        record = self.order_records.get(order_id)
        if record is None or order_id not in self.market.admissions:
            return False
        current = self.authority(ExecutionScope.model_validate(record["scope"]))
        origin = self.market.admissions[order_id]
        return (
            current.principal_active
            and PLACE in current.actions
            and (
                current.permission_revision,
                current.budget_revision,
                current.external_grant_revision,
                current.budget,
                current.scope.source,
            )
            == (
                origin.permission_revision,
                origin.budget_revision,
                origin.external_grant_revision,
                origin.budget,
                origin.scope.source,
            )
        )

    @synchronized
    def order_observation(self, order_id):
        result = self.market.order_observation(order_id)
        if result["remaining"] and not self._order_live(order_id):
            result.update(
                status="logically_invalid",
                invalid_reason="authorization_changed",
                reserved_cash="0",
                reserved_shares=0,
            )
        return result

    @synchronized
    def register_order(self, request_id, scope, window, order, *, grant_epoch: int):
        self._check_actor(scope, window)
        if grant_epoch != self.epoch:
            raise LedgerError("stale_order_instruction")
        authority = self.authority(scope)
        request_key = digest(
            (
                scope.campaign_id,
                self.market.ledger.active_branch,
                authority.country_id,
                request_id,
            )
        )
        for old in self.order_records.values():
            if old["request_key"] == request_key:
                if old["authority"]["scope"]["source"] != encode(
                    authority.scope.source
                ):
                    raise LedgerError("request_source_mismatch")
                if old["grant_epoch"] != grant_epoch:
                    raise LedgerError("stale_order_instruction")
                if old["order"] != encode(order):
                    raise LedgerError("idempotency_conflict")
                if not self._order_live(old["order_id"]):
                    raise LedgerError("order_authority_changed")
                return deepcopy(old["receipt"])
        if (
            order.id in self.order_records
            and self.order_records[order.id]["grant_epoch"] != grant_epoch
        ):
            raise LedgerError("stale_order_instruction")
        request = Request(
            request_id,
            self.market.revision,
            authority.permission_revision,
            self.market.ledger.active_branch,
        )
        candidate = deepcopy(self.market)
        for oid in self.order_records:
            if oid in candidate.ledger.orders and not self._order_live(oid):
                candidate.invalid_orders[oid] = "authorization_changed"
        receipt = candidate.register_order(
            request,
            authority,
            replace(
                window,
                participant_bindings=(*window.participant_bindings, authority.scope),
            ),
            order,
            extra_cash_spent=self._issuer_cash_spent(
                authority.country_id, window.window_id
            ),
            extra_source_spent=self._issuer_cash_spent(
                authority.country_id,
                window.window_id,
                authority.scope.source.principal_key,
            ),
        )
        receipt["origin"] = {
            "country_id": authority.country_id,
            "action": PLACE,
            "source": encode(authority.scope.source),
            "grant_revision": authority.permission_revision,
            "budget_revision": authority.budget_revision,
            "external_grant_revision": authority.external_grant_revision,
            "world_generation": scope.world_generation,
            "grant_epoch": grant_epoch,
        }
        self.order_records[order.id] = {
            "order_id": order.id,
            "request_id": request_id,
            "grant_epoch": grant_epoch,
            "request_key": request_key,
            "order": encode(order),
            "authority": encode(authority),
            "scope": scope.model_dump(mode="json"),
            "action": PLACE,
            "receipt": receipt,
        }
        self.store.put_many(
            (
                (self.ns, "market", candidate.to_record()),
                (self.ns, "orders", self.order_records),
            )
        )
        self.market = candidate
        return receipt

    @synchronized
    def configure_issuer_terms(
        self, scope, window, security_id, *, allow_issue=False, retained_buyback=False
    ):
        self._check_actor(scope, window)
        authority = self.authority(scope, action=ISSUE)
        security = self.market.ledger.securities[security_id]
        if (
            authority.country_id
            != self.market.ledger.accounts[security.issuer_account].country_ref
            or ISSUE not in authority.actions
            or not authority.principal_active
            or authority.budget is None
            or security_id not in authority.budget.securities
        ):
            raise LedgerError("issuer_terms_not_authorized")
        old = self.store.get(self.ns, "issuer/" + security_id)
        terms = {
            "revision": (0 if old is None else old["revision"]) + 1,
            "security": security_id,
            "issuer_country": authority.country_id,
            "allow_issue": allow_issue,
            "retained_buyback": retained_buyback,
            "max_outstanding": security.issued + authority.budget.max_position,
            "consent": encode(authority),
            "scope": scope.model_dump(mode="json"),
            "retained_account": self.market.estate_account(security_id),
        }
        self.store.put(self.ns, "issuer/" + security_id, terms)
        return terms

    def _issuer_cash_spent(self, country, window, source=None):
        return sum(
            (
                D(f["cash"])
                for row in self.records.values()
                if row["status"] == "confirmed_by_save"
                and row["binding"]["window"] == window
                and any(b in self.market.ledger.batches for b in row["batch_ids"])
                for f in row["receipt"].get("issuer_funding", [])
                if f["country"] == country
                and (source is None or f["source_key"] == source)
            ),
            D(0),
        )

    def _funding(self, instructions, issuer_scopes):
        retained = {}
        used = {}
        issued = {}
        funding = []
        for inst in instructions:
            if (
                not isinstance(inst.price, D)
                or not inst.price.is_finite()
                or inst.price <= 0
                or type(inst.quantity) is not int
                or inst.quantity <= 0
            ):
                raise LedgerError("invalid_fill")
            if (inst.price * inst.quantity) != (
                inst.price * inst.quantity
            ).to_integral_value():
                raise LedgerError("fractional_market_amount_unsupported")
            order = self.market.ledger.orders[inst.order_id]
            security = self.market.ledger.securities[order.security]
            terms = self.store.get(self.ns, "issuer/" + order.security)
            if not terms:
                raise LedgerError("issuer_terms_missing")
            if order.side == "buy":
                if not terms["allow_issue"]:
                    raise LedgerError("issuance_not_authorized")
                issuer = self.authority(
                    ExecutionScope.model_validate(terms["scope"]), action=ISSUE
                )
                if (
                    not issuer.principal_active
                    or ISSUE not in issuer.actions
                    or issuer.permission_revision
                    != terms["consent"]["permission_revision"]
                    or issuer.budget_revision != terms["consent"]["budget_revision"]
                    or issuer.external_grant_revision
                    != terms["consent"]["external_grant_revision"]
                ):
                    raise LedgerError("issuance_authority_changed")
                issued[order.security] = issued.get(order.security, 0) + inst.quantity
                if security.issued + issued[order.security] > terms["max_outstanding"]:
                    raise LedgerError("issuance_terms_exceeded")
                continue
            if terms["retained_buyback"]:
                retained[order.security] = terms["retained_account"]
                continue  # full ledger preflight checks actual retained cash, not ordinary stockpiles
            country = self.market.ledger.accounts[security.issuer_account].country_ref
            scope = next(
                (s for s in issuer_scopes if s.identity.country_id == country), None
            )
            if scope is None:
                raise LedgerError("issuer_buyback_not_authorized")
            auth = self.authority(scope, action=BUYBACK)
            budget = auth.budget
            used[country] = used.get(country, D(0)) + inst.price * inst.quantity
            source_key = auth.scope.source.principal_key
            reserved, _, _, spent = self.market._reservations(
                security.issuer_account, order.window, order.security
            )
            source_reserved, _, _, source_spent = self.market._reservations(
                security.issuer_account,
                order.window,
                order.security,
                source=auth.scope.source,
            )
            prior = self._issuer_cash_spent(country, order.window) + reserved + spent
            source_prior = (
                self._issuer_cash_spent(country, order.window, source_key)
                + source_reserved
                + source_spent
            )
            if (
                not auth.principal_active
                or BUYBACK not in auth.actions
                or budget is None
                or used[country] + prior > budget.max_window_cash
                or inst.price * inst.quantity > budget.max_order_cash
                or inst.quantity > budget.max_quantity
                or order.security not in budget.securities
                or budget.source_window_cash is None
                or used[country] + source_prior > budget.source_window_cash
            ):
                raise LedgerError("issuer_buyback_not_authorized")
            funding.append(
                {
                    "country": country,
                    "source_key": source_key,
                    "cash": str(inst.price * inst.quantity),
                    "permission_revision": auth.permission_revision,
                    "budget_revision": auth.budget_revision,
                }
            )
        return retained, funding

    @synchronized
    def prepare(
        self,
        request_id,
        window,
        *,
        instructions=(),
        scopes=(),
        issuer_scopes=(),
        exit_security=None,
        reference_price=None,
        reference_source=None,
        cancel_order=None,
        capacities=None,
        reserve_security=None,
        reserve_amount=None,
    ):
        self._ready(window)
        if not self.store.get(self.ns, "settlement_enabled", False):
            raise LedgerError("settlement_not_authorized")
        payload = {
            "instructions": encode(instructions),
            "scopes": [s.model_dump(mode="json") for s in scopes],
            "issuer_scopes": [s.model_dump(mode="json") for s in issuer_scopes],
            "exit_security": exit_security,
            "reference_price": None
            if reference_price is None
            else str(reference_price),
            "reference_source": reference_source,
            "cancel_order": cancel_order,
            "capacities": encode(capacities or {}),
            "reserve_security": reserve_security,
            "reserve_amount": None if reserve_amount is None else str(reserve_amount),
        }
        if (
            sum(
                (
                    bool(instructions),
                    exit_security is not None,
                    cancel_order is not None,
                    reserve_security is not None,
                )
            )
            != 1
        ):
            raise LedgerError("one_financial_operation_required")
        bid = digest((self.binding, "system", request_id))
        fingerprint = digest(payload)
        if bid in self.records:
            row = self.records[bid]
            if row["payload_hash"] != fingerprint:
                raise LedgerError("idempotency_conflict")
            return bid, self._sign(row["digest"])
        candidate, receipt = self._plan(request_id, window, payload)
        batch_ids = sorted(
            set(candidate.ledger.batches) - set(self.market.ledger.batches)
        )
        entries = [
            encode(e) for b in batch_ids for e in candidate.ledger.batches[b].entries
        ]
        countries = {
            account.country_ref
            for account in candidate.ledger.accounts.values()
            if account.id in {e["account"] for e in entries}
            and account.country_ref is not None
        }
        body = {
            "binding": self.binding,
            "payload": payload,
            "before": self.market.fingerprint(),
            "after": candidate.to_record(),
            "receipt": receipt,
            "grants": self._grant_fingerprint(payload),
        }
        envelope = {
            "batch_id": bid,
            "digest": digest(body),
            "batches": [encode(candidate.ledger.batches[b]) for b in batch_ids],
        }
        wire_bytes = len(
            json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()
        )
        if (
            len(instructions) > self.limits.max_orders
            or len(countries) > self.limits.max_countries
            or len(entries) > self.limits.max_entries
            or wire_bytes > self.limits.max_bytes
        ):
            raise LedgerError("batch_limit_exceeded")
        self.records[bid] = {
            "id": bid,
            "request_id": request_id,
            "payload_hash": fingerprint,
            "digest": digest(body),
            "status": "prepared",
            "binding": deepcopy(self.binding),
            "payload": payload,
            "window": encode(window),
            "before": self.market.fingerprint(),
            "grants": body["grants"],
            "candidate": candidate.to_record(),
            "receipt": receipt,
            "batch_ids": batch_ids,
            "save_receipt": None,
            "wire_bytes": wire_bytes,
            "transport": envelope,
        }
        self._persist()
        return bid, self._sign(self.records[bid]["digest"])

    def _grant_fingerprint(self, payload):
        scopes = [
            ExecutionScope.model_validate(s)
            for s in (*payload["scopes"], *payload["issuer_scopes"])
        ]
        return digest(
            {
                "authorities": [
                    [
                        self.authority(s, action=action)
                        for action in (PLACE, ISSUE, BUYBACK, RESERVE)
                    ]
                    for s in scopes
                ],
                "terms": {
                    sid: self.store.get(self.ns, "issuer/" + sid)
                    for sid in self.market.ledger.securities
                },
                "enabled": self.store.get(self.ns, "settlement_enabled", False),
            }
        )

    def _plan(self, request_id, window, payload):
        book = deepcopy(self.market)
        system, engine_window = self._engine_system(window)
        request = Request(
            request_id,
            book.revision,
            system.permission_revision,
            book.ledger.active_branch,
        )
        if payload["reserve_security"] is not None:
            if len(payload["issuer_scopes"]) != 1:
                raise LedgerError("issuer_funding_source_required")
            scope = ExecutionScope.model_validate(payload["issuer_scopes"][0])
            self._check_actor(scope, window)
            auth = self.authority(scope, action=RESERVE)
            security = book.ledger.securities[payload["reserve_security"]]
            terms = self.store.get(self.ns, "issuer/" + security.id)
            amount = D(payload["reserve_amount"])
            reserved, _, _, spent = book._reservations(
                security.issuer_account, window.window_id, security.id
            )
            source_reserved, _, _, source_spent = book._reservations(
                security.issuer_account,
                window.window_id,
                security.id,
                source=auth.scope.source,
            )
            previous = (
                self._issuer_cash_spent(auth.country_id, window.window_id)
                + reserved
                + spent
            )
            source_previous = (
                self._issuer_cash_spent(
                    auth.country_id, window.window_id, auth.scope.source.principal_key
                )
                + source_reserved
                + source_spent
            )
            if (
                not terms
                or not terms["retained_buyback"]
                or not amount.is_finite()
                or amount <= 0
                or auth.country_id
                != book.ledger.accounts[security.issuer_account].country_ref
                or RESERVE not in auth.actions
                or not auth.principal_active
                or auth.budget is None
                or security.id not in auth.budget.securities
                or amount > auth.budget.max_order_cash
                or previous + amount > auth.budget.max_window_cash
                or auth.budget.source_window_cash is None
                or source_previous + amount > auth.budget.source_window_cash
            ):
                raise LedgerError("issuer_funding_not_authorized")
            receipt = book.fund_estate(
                request, system, engine_window, security.id, amount
            )
            receipt["issuer_funding"] = [
                {
                    "country": auth.country_id,
                    "source_key": auth.scope.source.principal_key,
                    "cash": str(amount),
                    "permission_revision": auth.permission_revision,
                    "budget_revision": auth.budget_revision,
                }
            ]
        elif payload["cancel_order"] is not None:
            if len(payload["scopes"]) != 1:
                raise LedgerError("cancellation_source_required")
            scope = ExecutionScope.model_validate(payload["scopes"][0])
            self._check_actor(scope, window)
            actor = self.authority(scope)
            receipt = book.cancel_order(
                replace(request, permission_revision=actor.permission_revision),
                actor,
                system,
                replace(
                    engine_window,
                    participant_bindings=(
                        *engine_window.participant_bindings,
                        actor.scope,
                    ),
                ),
                payload["cancel_order"],
            )
        elif payload["exit_security"] is not None:
            receipt = book.settle_exit(
                request,
                system,
                engine_window,
                payload["exit_security"],
                reference_price=D(payload["reference_price"]),
                reference_source=payload["reference_source"],
            )
        else:
            scopes = tuple(ExecutionScope.model_validate(s) for s in payload["scopes"])
            issuers = tuple(
                ExecutionScope.model_validate(s) for s in payload["issuer_scopes"]
            )
            for scope in (*scopes, *issuers):
                self._check_actor(scope, window)
            authorities = tuple(self.authority(s) for s in scopes)
            instructions = tuple(
                FillInstruction(r["order_id"], r["quantity"], D(r["price"]))
                for r in payload["instructions"]
            )
            retained, funding = self._funding(instructions, issuers)
            receipt = book.settle(
                request,
                system,
                replace(
                    engine_window,
                    participant_bindings=(
                        *engine_window.participant_bindings,
                        *(a.scope for a in authorities),
                    ),
                ),
                instructions,
                authorities=authorities,
                capacities={k: D(v) for k, v in payload["capacities"].items()},
                retained_funding=retained,
            )
            receipt["issuer_funding"] = funding
        return book, receipt

    def _sign(self, batch_digest):
        fields = {**self.binding, "batch_digest": batch_digest}
        signature = hmac_digest(self.key, digest(fields).encode(), "sha256").hex()
        return SystemScope(**fields, signature=signature)

    @synchronized
    def publish(
        self,
        batch_id,
        scope: SystemScope,
        window,
        transport,
        *,
        current_projection,
        capacities,
    ):
        self._ready(window)
        row = self.records[batch_id]
        if (
            not isinstance(scope, SystemScope)
            or scope.subject != SUBJECT
            or scope.schema_version != "ogas.finance.system_scope.v1"
            or replace(scope, signature="")
            != replace(self._sign(row["digest"]), signature="")
            or not compare_digest(scope.signature, self._sign(row["digest"]).signature)
        ):
            raise LedgerError("invalid_system_scope")
        if row["status"] != "prepared":
            raise LedgerError("batch_not_publishable")
        if row["binding"] != self.binding or row["before"] != self.market.fingerprint():
            raise LedgerError("stale_batch")
        if (
            current_projection != self.projection(self.market)
            or encode(capacities) != row["payload"]["capacities"]
        ):
            raise LedgerError("stale_financial_observation")
        if row["grants"] != self._grant_fingerprint(row["payload"]):
            raise LedgerError("batch_authority_changed")
        candidate, receipt = self._plan(row["request_id"], window, row["payload"])
        if candidate.to_record() != row["candidate"] or receipt != row["receipt"]:
            raise LedgerError("batch_preflight_changed")
        if row["transport"] != {
            "batch_id": batch_id,
            "digest": row["digest"],
            "batches": [encode(candidate.ledger.batches[b]) for b in row["batch_ids"]],
        }:
            raise LedgerError("batch_preflight_changed")
        row["status"] = "publishing"
        self._persist()  # durable claim before the only transport invocation
        try:
            result = transport(deepcopy(row["transport"]))
        except Exception:
            row["status"] = "unknown"
            self.frozen = True
            self._persist()
            raise
        if result not in ("accepted", "rejected"):
            row["status"] = "unknown"
            self.frozen = True
        else:
            row["status"] = "pending_save" if result == "accepted" else "rejected"
        self._persist()
        return {"batch_id": batch_id, "status": row["status"], "save_confirmed": False}

    @staticmethod
    def projection(book):
        return {
            **book.financial_state(),
            "cash": encode(book.ledger.cash),
            "orders": {
                oid: {
                    "order": encode(order),
                    "state": encode(book.ledger.order_state(oid)),
                }
                for oid, order in book.ledger.orders.items()
            },
            "securities": {
                sid: encode(security)
                for sid, security in book.ledger.securities.items()
            },
            "market_state": encode(book.state),
        }

    @synchronized
    def confirm_by_save(
        self, batch_id, *, source_save_hash, marker, observed_projection
    ):
        row = self.records[batch_id]
        if row["binding"] != self.binding or row["status"] not in (
            "pending_save",
            "unknown",
        ):
            raise LedgerError("stale_save_receipt")
        candidate = Market.from_record(row["candidate"])
        if (
            not source_save_hash
            or marker != row["digest"]
            or observed_projection != self.projection(candidate)
        ):
            self.frozen = True
            raise LedgerError("save_proof_mismatch")
        self.market = candidate
        row["status"] = "confirmed_by_save"
        row["save_receipt"] = {
            "id": digest((batch_id, source_save_hash)),
            "sha256": source_save_hash,
            "batch_id": batch_id,
            "marker": marker,
            "system_executor": SUBJECT,
            "world_generation": self.binding["world_generation"],
        }
        row["receipt"].update(
            save_confirmed=True,
            evidence_level="confirmed_by_save",
            save_receipt_id=row["save_receipt"]["id"],
        )
        for fill in row["receipt"].get("fills", []):
            fill.update(
                save_confirmed=True,
                evidence_level="confirmed_by_save",
                save_receipt_id=row["save_receipt"]["id"],
            )
        for exit_row in row["receipt"].get("exit_receipts", []):
            exit_row.update(
                save_confirmed=True, save_receipt_id=row["save_receipt"]["id"]
            )
        self.frozen = False
        self.store.put_many(
            (
                (self.ns, "market", self.market.to_record()),
                (self.ns, "records", self.records),
            )
        )
        return deepcopy(row["save_receipt"])

    @synchronized
    def trace(self, identifier, *, viewer: ExecutionScope | None = None):
        """Internal full chain; external caller gets only bound-country/source records."""
        answer = []
        if viewer is not None and not self.authority(viewer).principal_active:
            raise LedgerError("principal_revoked")
        relevant_orders = {
            oid
            for oid, r in self.order_records.items()
            if identifier in (oid, r["request_id"], r["receipt"]["receipt_key"])
        }
        for row in self.records.values():
            receipt = row["receipt"]
            fills = receipt.get("fills", [])
            exits = receipt.get("exit_receipts", [])
            ids = {row["id"], row["request_id"], *row["batch_ids"]}
            if row["save_receipt"]:
                ids |= {row["save_receipt"]["id"], row["save_receipt"]["sha256"]}
            ids |= {
                value
                for fill in fills
                for value in (
                    fill["fill_id"],
                    fill["order_id"],
                    fill["order_request_id"],
                )
            }
            ids |= {e["corporate_action_id"] for e in exits}
            if receipt.get("order_id"):
                ids.add(receipt["order_id"])
            if identifier not in ids and not (
                relevant_orders & {f["order_id"] for f in fills}
            ):
                continue
            if viewer is None:
                answer.append(deepcopy(row))
                continue
            if viewer.campaign_id != self.market.ledger.campaign:
                raise LedgerError("scope_mismatch")
            allowed = []
            for f in fills:
                origin = self.order_records[f["order_id"]]["authority"]
                if origin["country_id"] == viewer.identity.country_id and (
                    viewer.source.kind != "external_token"
                    or Source(**origin["scope"]["source"]).principal_key
                    == Source(**viewer.source.model_dump()).principal_key
                ):
                    allowed.append(deepcopy(f))
            exit_allowed = [
                deepcopy(e)
                for e in exits
                if self.market.ledger.accounts[e["holder"]].country_ref
                == viewer.identity.country_id
            ]
            cancelled = receipt.get("order_id")
            if cancelled:
                origin = self.order_records[cancelled]["authority"]
                if origin["country_id"] == viewer.identity.country_id and (
                    viewer.source.kind != "external_token"
                    or Source(**origin["scope"]["source"]).principal_key
                    == Source(**viewer.source.model_dump()).principal_key
                ):
                    answer.append(
                        {
                            "batch_id": row["id"],
                            "status": row["status"],
                            "order_id": cancelled,
                            "order_receipt": deepcopy(receipt),
                            "save_receipt": deepcopy(row["save_receipt"]),
                        }
                    )
                    relevant_orders.add(cancelled)
            if allowed or exit_allowed:
                answer.append(
                    {
                        "batch_id": row["id"],
                        "status": row["status"],
                        "fills": allowed,
                        "exit_receipts": exit_allowed,
                        "save_receipt": deepcopy(row["save_receipt"]),
                    }
                )
        registrations = []
        batch_orders = {
            f["order_id"] for r in answer for f in r.get("receipt", r).get("fills", [])
        }
        batch_orders |= {
            r.get("receipt", r)["order_id"]
            for r in answer
            if r.get("receipt", r).get("order_id")
        }
        for oid in relevant_orders | batch_orders:
            record = self.order_records[oid]
            origin = record["authority"]
            if viewer is None or (
                viewer.campaign_id == self.market.ledger.campaign
                and origin["country_id"] == viewer.identity.country_id
                and (
                    viewer.source.kind != "external_token"
                    or Source(**origin["scope"]["source"]).principal_key
                    == Source(**viewer.source.model_dump()).principal_key
                )
            ):
                registrations.append(
                    deepcopy(record) if viewer is None else deepcopy(record["receipt"])
                )
        return {"registrations": registrations, "batches": answer}
