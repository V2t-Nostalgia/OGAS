"""Read-only execution ports; production conditional dispatch is unqualified."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol, TypedDict, runtime_checkable

PRODUCTION_PROOF_REGISTRY = MappingProxyType({})


class SubmitConditions(TypedDict):
    """Conditions for a future game-thread atomic comparison, never proof flags."""

    intent_id: str
    request_id: str
    action_type: str
    action_version: int
    targets: list[dict]
    amount: dict
    bounds: dict
    valid_through_game_day: str
    semantic_fingerprint: str
    move: dict | None
    quote_id: str
    window_id: str
    permit_id: str
    execution_frame_id: str
    build_id: str
    sdk_fingerprint: str
    scope_binding: dict
    authorization_scope: dict
    game_day: str
    deadline_monotonic: float
    debits_fixed: dict[str, int]
    credits_fixed: dict[str, int]
    monthly_upkeep_fixed: dict[str, int]


@runtime_checkable
class ExecutionPort(Protocol):
    @property
    def write_enabled(self) -> bool: ...

    def open(self, intent_dict: Mapping) -> dict: ...

    def quote(
        self, intent_dict: Mapping, window: Mapping, *, attempt_id: str, deadline: float
    ) -> dict: ...

    def check(self, intent_dict: Mapping, window: Mapping, quote: Mapping) -> dict: ...

    def server_mapping(self, quote_id: str) -> dict: ...

    def submit_if(self, conditions: SubmitConditions) -> dict: ...

    def close(self, window: Mapping) -> None: ...


@dataclass(frozen=True)
class ReadOnlyQuote:
    """Trusted callback output. server_mapping never enters the public quote."""

    quote: Mapping
    server_mapping: Mapping


def rejection(status: str, reason: str, **fields) -> dict:
    return {**fields, "status": status, "reason": reason, "post_invoked": False}


def _canonical(value) -> str:
    # Unlike Python ==, canonical JSON distinguishes True from 1.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _reply(result: Mapping) -> dict:
    result = deepcopy(dict(result))
    if result.get("status") == "refreshable" and (
        result.get("reason") != "quote_expired"
        or result.get("post_invoked") is not False
    ):
        return rejection("quote_unavailable", "unproved_refreshable_quote")
    return result


class ProductionClosedPort:
    """Borrow a window and remember exact server quotes; never dispatch.

    The parent owns retry counts, deadlines, durable rights and budget comparisons.
    Callbacks are application composition, not data supplied by a client/model.
    """

    __slots__ = (
        "_check_current",
        "_close_window",
        "_open_window",
        "_quote_current",
        "_quotes",
        "_windows",
    )

    def __init__(
        self,
        *,
        open_window: Callable,
        quote_current: Callable,
        check_current: Callable,
        close_window: Callable,
    ):
        self._open_window = open_window
        self._quote_current = quote_current
        self._check_current = check_current
        self._close_window = close_window
        self._windows = {}
        self._quotes = {}

    @property
    def write_enabled(self) -> bool:
        return False

    @property
    def proof_registry(self) -> Mapping:
        return PRODUCTION_PROOF_REGISTRY

    def open(self, intent_dict: Mapping) -> dict:
        intent = deepcopy(dict(intent_dict))
        window = deepcopy(dict(self._open_window(deepcopy(intent))))
        window_id = window["window_id"]
        if window_id in self._windows:
            from .intent_contract import IntentError

            raise IntentError("window_unavailable", "window_already_open")
        self._windows[window_id] = (intent, window)
        return deepcopy(window)

    def _bound(self, intent: Mapping, window: Mapping) -> bool:
        stored = self._windows.get(window.get("window_id"))
        return (
            stored is not None
            and _canonical(stored[0]) == _canonical(intent)
            and _canonical(stored[1]) == _canonical(window)
        )

    def quote(
        self, intent_dict: Mapping, window: Mapping, *, attempt_id: str, deadline: float
    ) -> dict:
        if not self._bound(intent_dict, window):
            return rejection("scope_denied", "window_intent_binding_changed")
        result = self._quote_current(
            deepcopy(dict(intent_dict)),
            deepcopy(dict(window)),
            attempt_id=attempt_id,
            deadline=deadline,
        )
        if not isinstance(result, ReadOnlyQuote):
            return _reply(result)
        quote = deepcopy(dict(result.quote))
        quote_id = quote["quote_id"]
        if quote.get("window_id") != window["window_id"] or quote_id in self._quotes:
            return rejection("quote_unavailable", "quote_window_or_identity_changed")
        self._quotes[quote_id] = (
            window["window_id"],
            ReadOnlyQuote(quote, deepcopy(dict(result.server_mapping))),
        )
        return {"status": "quoted", "quote": deepcopy(quote)}

    def check(self, intent_dict: Mapping, window: Mapping, quote: Mapping) -> dict:
        if not self._bound(intent_dict, window):
            return rejection("scope_denied", "window_intent_binding_changed")
        saved = self._quotes.get(quote.get("quote_id"))
        if (
            saved is None
            or saved[0] != window["window_id"]
            or _canonical(saved[1].quote) != _canonical(quote)
        ):
            return rejection("quote_unavailable", "quote_not_server_issued")
        result = _reply(
            self._check_current(
                deepcopy(dict(intent_dict)),
                deepcopy(dict(window)),
                deepcopy(dict(saved[1].quote)),
            )
        )
        if result.get("status") == "quoted" and _canonical(
            result.get("quote")
        ) != _canonical(saved[1].quote):
            return rejection("quote_unavailable", "check_replaced_quote")
        return result

    def server_mapping(self, quote_id: str) -> dict:
        """Copy for the parent's durable audit, before closing this window."""
        return deepcopy(dict(self._quotes[quote_id][1].server_mapping))

    def submit_if(self, conditions: SubmitConditions) -> dict:
        # Independently closed even when the caller bypasses the engine, replaces
        # properties, or supplies purported proof/enable flags. No legacy callable
        # is retained here: qualifying an action requires execution-team changes.
        return rejection("build_unqualified", "conditional_submit_unqualified")

    def close(self, window: Mapping) -> None:
        stored = self._windows.get(window.get("window_id"))
        if stored is None or _canonical(stored[1]) != _canonical(window):
            return
        del self._windows[window["window_id"]]
        self._quotes = {
            key: value
            for key, value in self._quotes.items()
            if value[0] != window["window_id"]
        }
        self._close_window(deepcopy(stored[1]))


def make_production_closed_port(
    *,
    open_window: Callable,
    quote_current: Callable,
    check_current: Callable,
    close_window: Callable,
) -> ProductionClosedPort:
    return ProductionClosedPort(
        open_window=open_window,
        quote_current=quote_current,
        check_current=check_current,
        close_window=close_window,
    )
