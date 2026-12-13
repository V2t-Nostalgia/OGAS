"""Pure admission over trusted platform facts, not a permission-granting API.

Inputs come from authenticated platform state (including the external/action
grant intersection). This module neither authenticates a bearer nor writes a
platform grant. The explicit actor comes from the prepared server-side action.
The pinned managed dispatch additionally requires its scoped identity country
to equal that actor; controller_country_id is a separate session field.
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from decimal import Decimal

from .ledger import LedgerError

PLACE = "finance.place_order"
CANCEL = "finance.cancel_order"
SETTLE = "finance.settle"


@dataclass(frozen=True)
class Source:
    kind: str = "platform"
    principal_id: str | None = None
    department: str | None = None

    @property
    def key(self):
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    @property
    def principal_key(self):
        return json.dumps((self.kind, self.principal_id), separators=(",", ":"))


@dataclass(frozen=True)
class ScopeBinding:
    campaign_id: str
    actor_country_id: int
    identity_hash: str
    source: Source
    kind: str = "local_player"
    world_generation: int = 0
    claim_sequence: int = 0
    schema_version: str = "ogas.execution_scope.v1"
    connection_country_id: int | None = None

    @classmethod
    def from_execution_scope(cls, scope: dict, *, actor_country_id: int):
        identity = scope["identity"]
        required = (
            "build_id",
            "sdk_fingerprint",
            "process_id",
            "process_start_ticks",
            "world_identity",
            "instance_id",
            "country_id",
        )
        if any(key not in identity for key in required):
            raise LedgerError("scope_identity_missing")
        if identity["country_id"] != actor_country_id:
            raise LedgerError("scope_mismatch")
        digest = hashlib.sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return cls(
            scope["campaign_id"],
            actor_country_id,
            digest,
            Source(**scope["source"]),
            scope["kind"],
            scope["world_generation"],
            scope["claim_sequence"],
            scope["schema_version"],
            identity["country_id"],
        )


@dataclass(frozen=True)
class Budget:
    max_quantity: int
    max_order_cash: Decimal
    max_window_cash: Decimal
    max_position: int
    securities: tuple[str, ...]
    risk: str = "long_only"
    source_window_cash: Decimal | None = None


@dataclass(frozen=True)
class Authority:
    country_id: int
    permission_revision: int
    actions: tuple[str, ...]
    scope: ScopeBinding
    budget: Budget | None = None
    principal_active: bool = True
    country_exists: bool = True
    budget_revision: int = 0
    external_grant_revision: int = 0


@dataclass(frozen=True)
class SettlementBinding:
    """World/window facts for the arithmetic core; contains no empire scope."""

    campaign_id: str
    identity_hash: str
    world_generation: int
    window_id: str
    grant_epoch: int
    subject: str = "finance_system_settlement"


@dataclass(frozen=True)
class SystemAuthority:
    permission_revision: int
    scope: SettlementBinding


@dataclass(frozen=True)
class Window:
    window_id: str
    binding: ScopeBinding
    paused: bool = True
    single_player: bool = True
    sticky_multiplayer_lock: bool = False
    ironman: bool = False
    exact_build: bool = True
    participant_bindings: tuple[ScopeBinding, ...] = ()


@dataclass(frozen=True)
class Request:
    id: str
    market_revision: int
    permission_revision: int
    branch: int = 1


def check_window(window: Window):
    if not window.single_player or window.sticky_multiplayer_lock:
        raise LedgerError("multiplayer_locked")
    if window.ironman:
        raise LedgerError("ironman_unsupported")
    if not window.exact_build:
        raise LedgerError("unknown_build")
    if not window.paused:
        raise LedgerError("game_not_paused")


def check_scope(
    authority: Authority, window: Window, *, country_id: int, permission_revision: int
):
    check_window(window)
    scope = authority.scope
    if (
        scope.schema_version != "ogas.execution_scope.v1"
        or scope.kind not in ("local_player", "managed_empire")
        or not scope.identity_hash
        or authority.country_id != country_id
        or scope.connection_country_id != country_id
        or scope.actor_country_id != country_id
        or scope.campaign_id != window.binding.campaign_id
        or scope not in (window.binding, *window.participant_bindings)
    ):
        raise LedgerError("scope_mismatch")
    if (
        type(scope.actor_country_id) is not int
        or not 0 <= scope.actor_country_id < 0xFFFFFFFF
        or type(scope.world_generation) is not int
        or scope.world_generation < 0
        or type(scope.claim_sequence) is not int
        or scope.claim_sequence < 0
    ):
        raise LedgerError("scope_mismatch")
    if (
        scope.kind == "managed_empire"
        and (scope.world_generation <= 0 or scope.claim_sequence <= 0)
    ) or (scope.kind == "local_player" and scope.claim_sequence != 0):
        raise LedgerError("scope_mismatch")
    if authority.permission_revision != permission_revision:
        raise LedgerError("permission_revision_mismatch")
    if not authority.country_exists:
        raise LedgerError("country_unavailable")
    if not authority.principal_active:
        raise LedgerError("principal_revoked")
    source = scope.source
    if source.kind not in ("platform", "external_token") or (
        source.kind == "external_token" and not source.principal_id
    ):
        raise LedgerError("invalid_source")
    if source.department not in (None, "economy"):
        raise LedgerError("outside_department_scope")


def check_place_order(
    order,
    authority: Authority,
    window: Window,
    request: Request,
    *,
    country_id: int,
    cash_reserved=Decimal(0),
    cash_spent=Decimal(0),
    position_quantity=0,
    buy_reserved=0,
    sell_reserved=0,
    available_cash=Decimal(0),
    source_reserved=Decimal(0),
    source_spent=Decimal(0),
):
    check_scope(
        authority,
        window,
        country_id=country_id,
        permission_revision=request.permission_revision,
    )
    if PLACE not in authority.actions:
        raise LedgerError("order_not_authorized")
    budget = authority.budget
    if budget is None:
        raise LedgerError("budget_missing")
    if (
        type(budget.max_quantity) is not int
        or type(budget.max_position) is not int
        or not isinstance(budget.max_order_cash, Decimal)
        or not budget.max_order_cash.is_finite()
        or not isinstance(budget.max_window_cash, Decimal)
        or not budget.max_window_cash.is_finite()
        or budget.max_quantity < 0
        or budget.max_position < 0
        or budget.max_order_cash < 0
        or budget.max_window_cash < 0
    ):
        raise LedgerError("budget_fields_missing")
    if (
        budget.risk != "long_only"
        or order.venue != "primary"
        or order.time_in_force != "window"
        or order.expires_at is not None
    ):
        raise LedgerError("unsupported_risk_or_duration")
    if (
        type(order.quantity) is not int
        or not isinstance(order.limit_price, Decimal)
        or not order.limit_price.is_finite()
    ):
        raise LedgerError("order_fields_missing")
    if order.security not in budget.securities:
        raise LedgerError("security_not_authorized")
    if (
        order.quantity > budget.max_quantity
        or order.quantity <= 0
        or order.limit_price <= 0
    ):
        raise LedgerError("order_budget_exceeded")
    notional = order.limit_price * order.quantity
    if notional > budget.max_order_cash:
        raise LedgerError("order_budget_exceeded")
    if (
        cash_spent + cash_reserved + (notional if order.side == "buy" else 0)
        > budget.max_window_cash
    ):
        raise LedgerError("window_budget_exceeded")
    if budget.source_window_cash is not None:
        if (
            not isinstance(budget.source_window_cash, Decimal)
            or not budget.source_window_cash.is_finite()
            or budget.source_window_cash < 0
        ):
            raise LedgerError("budget_fields_missing")
        if (
            source_spent + source_reserved + (notional if order.side == "buy" else 0)
            > budget.source_window_cash
        ):
            raise LedgerError("source_window_budget_exceeded")
    if order.side == "buy":
        if position_quantity + buy_reserved + order.quantity > budget.max_position:
            raise LedgerError("position_limit")
        if cash_reserved + notional > available_cash:
            raise LedgerError("insufficient_cash")
    elif order.side == "sell":
        if sell_reserved + order.quantity > position_quantity:
            raise LedgerError("insufficient_position")
    else:
        raise LedgerError("unsupported_order")


def check_cancel_order(
    authority: Authority,
    window: Window,
    request: Request,
    *,
    country_id: int,
    origin: Source,
):
    """Preservation right: no new-placement grant or budget is required."""
    check_scope(
        authority,
        window,
        country_id=country_id,
        permission_revision=request.permission_revision,
    )
    if (
        authority.scope.source.kind == "external_token"
        and authority.scope.source != origin
    ):
        raise LedgerError("order_source_mismatch")


def check_settlement(
    authority: Authority | SystemAuthority,
    window: Window,
    request: Request,
    *,
    system_enabled: bool,
):
    if isinstance(authority, SystemAuthority):
        check_window(window)
        scope = authority.scope
        if (
            not system_enabled
            or scope.subject != "finance_system_settlement"
            or scope.campaign_id != window.binding.campaign_id
            or scope.identity_hash != window.binding.identity_hash
            or scope.world_generation != window.binding.world_generation
            or scope.window_id != window.window_id
            or scope.grant_epoch != authority.permission_revision
            or scope.grant_epoch <= 0
            or request.permission_revision != authority.permission_revision
        ):
            raise LedgerError("settlement_not_authorized")
        return
    check_scope(
        authority,
        window,
        country_id=authority.country_id,
        permission_revision=request.permission_revision,
    )
    if (
        not system_enabled
        or SETTLE not in authority.actions
        or authority.scope.source.kind != "platform"
        or authority.scope.source.principal_id != "finance_system"
    ):
        raise LedgerError("settlement_not_authorized")
