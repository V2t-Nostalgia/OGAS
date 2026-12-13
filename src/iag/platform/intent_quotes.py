"""Authenticated desktop market previews over durable, server-authored frames.

The default composition borrows an open permit and binds a readonly Windows
operator wrapper when needed. It never changes pause, claims or grants.
Startup orphan recovery belongs to the process owner, not this request facade.
"""

from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import hashlib
import json
import re
import time
import uuid
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import UTC, datetime

from iag.harness.intent_ledger import IntentConflict, IntentLedger
from iag.stellaris.execution.intent_contract import (
    FIXED_SCALE,
    IntentError,
    freeze_intent,
)
from iag.stellaris.execution.intent_execution import IntentExecutor
from iag.stellaris.execution.intent_market import make_native_market_port
from iag.stellaris.execution.intent_ports import ProductionClosedPort

_ACTIONS = {"market_buy_resource", "market_sell_resource"}
_BODY = {
    "frame_id",
    "client_message_id",
    "action_type",
    "resource_key",
    "lots",
    "limit",
}
_BINDING = (
    "campaign_id",
    "timeline_id",
    "actor_country_id",
    "controller_country_id",
    "scope_id",
    "scope_generation",
)
_HEADER = (
    "world_identity",
    "instance_id",
    "country_id",
    "game_date",
    "single_player",
    "authorized",
    "paused",
    "post_invocations",
)


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _money(value):
    return isinstance(value, dict) and all(
        _text(k) and type(v) is int and v >= 0 for k, v in value.items()
    )


def _wire_money(value):
    return {k: str(v) for k, v in value.items()} if _money(value) else None


def _binding_equal(left, right):
    return all(
        type(left.get(k)) is type(right.get(k)) and left.get(k) == right.get(k)
        for k in (*_BINDING, "build_id", "sdk_fingerprint")
    )


class _BorrowedMarketPort(ProductionClosedPort):
    """Return serialization ownership even when Native rejects during open()."""

    def __init__(self, delegate, borrow):
        self.delegate, self.borrow = delegate, borrow
        self.borrowed = None
        self.binding = None

    def open(self, value):
        binding = ExitStack()
        try:
            binding.enter_context(self.borrow())
            window = self.delegate.open(value)
        except Exception:
            binding.close()
            raise
        self.binding = binding
        self.borrowed = window["window_id"]
        return window

    def quote(self, value, window, **options):
        return self.delegate.quote(value, window, **options)

    def check(self, value, window, quote):
        return self.delegate.check(value, window, quote)

    def server_mapping(self, quote_id):
        return self.delegate.server_mapping(quote_id)

    def close(self, window):
        if self.borrowed != window.get("window_id"):
            return
        try:
            self.delegate.close(window)
        finally:
            self.borrowed = None
            self.binding.close()
            self.binding = None


class NativeMarketPreviewSource:
    """Concrete existing NativePorts/NativePlay composition, with writes closed.

    An existing trusted paused permit is required. A missing Windows operator
    is composed using the provider's existing readonly factory/using_operator;
    this is a local wrapper, not a new time-control window. A host with a
    different existing window lifecycle may supply all three server callbacks:
    open_window(intent_dict), check_window(intent_dict, window), close_window(window).
    Their contract is make_native_market_port's contract; none may pause/claim.
    Only wrappers created here are closed; existing operators are borrowed.
    """

    def __init__(
        self, service, *, open_window=None, check_window=None, close_window=None
    ):
        self.service = service
        callbacks = (open_window, check_window, close_window)
        if any(c is not None for c in callbacks) and not all(
            callable(c) for c in callbacks
        ):
            raise ValueError("Supply all existing window callbacks together")
        self.callbacks = callbacks if open_window is not None else None

    def _play(self, country):
        ports = self.service.native_ports
        owners = {
            ports.owner(self.service.session_id, country, action) for action in _ACTIONS
        }
        owners.discard(None)
        if len(owners) != 1:
            raise IntentError("quote_unavailable", "native_market_owner_unavailable")
        app = next(iter(owners))
        return ports.adapters[app].service(self.service.session_id, country)

    def _permit(self, country, expected=None):
        from .automatic_turn import CURRENT_TURN

        permit = CURRENT_TURN.get() or self.service.automatic_turn.external_permit
        if permit is None:
            raise IntentError("window_unavailable", "existing_decision_permit_required")
        if expected is not None and permit is not expected:
            raise IntentError("window_unavailable", "existing_decision_permit_changed")
        if not permit.open():
            raise IntentError("window_unavailable", "existing_decision_permit_expired")
        batches = [
            b
            for b in permit.batches.values()
            if b.session_id == self.service.session_id
            and b.country == country
            and b.observation["timeline"] == self.service.observations.timeline
        ]
        if not batches:
            raise IntentError(
                "scope_denied", "existing_permit_actor_or_timeline_changed"
            )
        if permit.pause_state().get("paused") is not True or not permit.open():
            raise IntentError("window_unavailable", "existing_permit_pause_unavailable")
        return permit, batches[0].id

    @contextmanager
    def _borrow(self, country, play=None, permit=None):
        with self.service.native_ports.lock:
            play = play if play is not None else self._play(country)
            held, _ = self._permit(country, permit)
            gate = self.service.gate.status()
            if gate.sticky_locked:
                raise IntentError("multiplayer_locked", "multiplayer_locked")
            if self.service.gate.held():
                raise IntentError("scope_denied", "session_gate_held")
            provider = play.provider
            with provider.invocation_lock, ExitStack() as binding:
                self._permit(country, held)
                if provider._operator is None:
                    from iag.stellaris.execution.native_windows import (
                        is_windows_session,
                    )

                    if not is_windows_session(provider.context):
                        raise IntentError(
                            "window_unavailable", "existing_native_window_required"
                        )
                    wrapper = provider.operator_factory(
                        play.client,
                        provider.context,
                        provider.sdk,
                        provider.output / ("intent-preview-" + uuid.uuid4().hex),
                    )
                    binding.callback(wrapper.close)
                    binding.enter_context(provider.using_operator(wrapper))
                self._permit(country, held)
                yield play, held

    def _header(self, country, play):
        service = self.service
        if play.provider._operator is None:
            raise IntentError("window_unavailable", "existing_native_window_required")
        gate = service.gate.status()
        if gate.sticky_locked:
            raise IntentError("multiplayer_locked", "multiplayer_locked")
        if service.gate.held():
            raise IntentError("scope_denied", "session_gate_held")
        frame = play._frame()
        if not player_session(frame):
            raise IntentError("multiplayer_locked", "current_session_not_single_player")
        if frame.get("paused") is not True:
            raise IntentError("window_unavailable", "game_not_paused")
        context = play.store.context
        if (
            frame.get("authorized") is not True
            or frame.get("country_id") != country
            or context.country_id != country
            or play.authority.actor_country_id != country
            or frame.get("world_identity") != context.world_identity
            or frame.get("instance_id") != context.instance_id
            or play.campaign_id != service.session_id
        ):
            raise IntentError("scope_denied", "current_native_identity_changed")
        live = play.client.inspect_campaign_identity()
        controller = play.provider.context.get(
            "controller_country_id", context.country_id
        )
        if live.get("player_country_id") != controller:
            raise IntentError("scope_denied", "current_controller_changed")
        if (
            type(frame.get("game_date")) is not int
            or type(live.get("raw_date")) is not int
            or frame["game_date"] != live["raw_date"]
            or not _text(live.get("date"))
        ):
            raise IntentError(
                "window_unavailable", "current_game_day_mapping_unavailable"
            )
        from iag.harness.calendar import GameDate

        try:
            if str(GameDate.parse(live["date"])) != live["date"]:
                raise ValueError("noncanonical date")
        except ValueError as error:
            raise IntentError(
                "invalid_decision_date", "current_game_day_invalid"
            ) from error
        timeline = service.observations.timeline
        if type(timeline) is not int or timeline < 0:
            raise IntentError("scope_denied", "current_timeline_unavailable")
        if not _text(context.build_id) or not _text(context.sdk_fingerprint):
            raise IntentError("build_unqualified", "current_build_or_sdk_unavailable")
        scope = play.execution_scope
        if scope is None:
            from iag.stellaris.execution.execution_scope import session_scope

            scope = session_scope(play.provider.context, play.campaign_id)
        if scope.identity != context or scope.campaign_id != play.campaign_id:
            raise IntentError("scope_denied", "current_execution_scope_changed")
        after = play._frame()
        if any(after.get(k) != frame.get(k) for k in _HEADER):
            raise IntentError(
                "window_unavailable", "native_header_changed_during_capture"
            )
        return {
            "campaign_id": play.campaign_id,
            "timeline_id": timeline,
            "actor_country_id": country,
            "controller_country_id": controller,
            "scope_id": scope.key,
            "scope_generation": scope.world_generation,
            "department": "economy",
            "application_id": play.authority.application_id,
            "build_id": context.build_id,
            "sdk_fingerprint": context.sdk_fingerprint,
            "decision_game_day": live["date"],
        }, {k: frame[k] for k in _HEADER if k in frame}

    def capture(self, country):
        with self._borrow(country) as (play, permit):
            context, header = self._header(country, play)
            rules = self.service.rules()
            if rules is None or rules.package.status != "ready":
                raise IntentError("quote_unavailable", "bound_market_rules_unavailable")
            definitions = rules.saved_department_actions.market_counter_definitions
            resources = []
            for key, definition in definitions.items():
                # A bound rule identity is a decision identity, not a runtime witness.
                generation = int(
                    _digest(
                        {
                            "resource": key,
                            "definition": definition,
                            "build": context["build_id"],
                            "sdk": context["sdk_fingerprint"],
                        }
                    )[:13],
                    16,
                )
                resources.append(
                    {
                        "key": key,
                        "generation": generation,
                        "quantity_per_lot_fixed": definition["units_per_lot"]
                        * FIXED_SCALE,
                        "quantity_source": "rules",
                        "currency_key": None,
                    }
                )
            if not resources:
                raise IntentError(
                    "quote_unavailable", "bound_market_lot_catalog_unavailable"
                )
            frame_id = "intent-frame-" + uuid.uuid4().hex
            context.update(
                decision_id=frame_id,
                plan_id=None,
                task_id=frame_id,
                source_kind="player_explicit",
                source_id=frame_id,
            )
            frame = {
                "frame_id": frame_id,
                "game_day": context["decision_game_day"],
                "quotes": [],
            }
            frame["sha256"] = _digest(
                {
                    "context": context,
                    "header": header,
                    "resources": resources,
                    "frame": frame,
                }
            )
            self._permit(country, permit)
            return {
                "context": context,
                "decision_frame": frame,
                "resources": resources,
                "header": header,
            }

    def port(self, intent, country):
        """Borrow only; the host remains responsible for its operator and permit."""
        play = self._play(country)
        if self.callbacks is not None:
            opened, checked, closed = self.callbacks
            return make_native_market_port(
                play, open_window=opened, check_window=checked, close_window=closed
            )

        held_permit, _ = self._permit(country)

        def current(value, window=None):
            _, permit_id = self._permit(country, held_permit)
            context, _ = self._header(country, play)
            if not _binding_equal(context, value["origin"]):
                raise IntentError("scope_denied", "execution_scope_or_timeline_changed")
            config = self.service.execution_config(country)
            if config.get("execution_authorized") is not True or not (
                {"*", value["action_type"]} & set(config.get("allowed_actions", []))
            ):
                raise IntentError("scope_denied", "action_authority_revoked")
            return context, permit_id

        def opened(value):
            context, permit_id = current(value)
            return {
                "window_id": "intent-window-" + uuid.uuid4().hex,
                "permit_id": permit_id,
                "game_day": context["decision_game_day"],
                "scope_binding": {k: context[k] for k in _BINDING},
                "build_id": context["build_id"],
                "sdk_fingerprint": context["sdk_fingerprint"],
                "deadline_monotonic": min(time.monotonic() + 2, held_permit.deadline),
            }

        def checked(value, window):
            try:
                _, permit_id = current(value, window)
                if window["permit_id"] != permit_id:
                    raise IntentError("scope_denied", "existing_permit_changed")
                # Preserve windows_department's same-date snapshot dependency.
                from iag.stellaris.execution.windows_department import _saved

                _saved(play, play._frame())
            except IntentError as error:
                return {
                    "status": error.reason,
                    "reason": error.detail or error.reason,
                    "post_invoked": False,
                }
            except ValueError:
                return {
                    "status": "quote_unavailable",
                    "reason": "same_date_same_country_supported_department_snapshot_required",
                    "post_invoked": False,
                }
            return None

        def closed(window):
            # The operator/permit belongs to the host; no Native close or resume.
            pass

        return _BorrowedMarketPort(
            make_native_market_port(
                play, open_window=opened, check_window=checked, close_window=closed
            ),
            lambda: self._borrow(country, play, held_permit),
        )


class IntentQuotePreview:
    """Public body is untrusted; only Python composition can supply a source."""

    def __init__(self, service, source=None):
        self.service = service
        self.source = (
            source if source is not None else NativeMarketPreviewSource(service)
        )

    def _guard(self, country):
        if type(country) is not int or country < 0:
            raise IntentError("scope_denied", "invalid_country")
        self.service.bridge.guard_private(country)
        self.service.require_scope(self.service.session_id, country)

    def _namespace(self, kind, country):
        return (
            "intent_preview/"
            + kind
            + "/"
            + self.service.session_id
            + "/"
            + str(country)
        )

    def _audit(self, country, body, frame, reason):
        body = body if isinstance(body, dict) else {}
        key = body.get("client_message_id")
        source_key = _digest(key) if isinstance(key, str) else None
        self.service.store.event(
            self.service.session_id,
            country,
            "intent_preview_rejected",
            {
                "frame_id": frame["decision_frame"]["frame_id"] if frame else None,
                "frame_sha256": frame["decision_frame"]["sha256"] if frame else None,
                "source_key": source_key,
                "reason": reason,
            },
        )

    def _frame(self, country, frame_id):
        if not _text(frame_id):
            raise IntentError("invalid_intent", "invalid_frame_id")
        store = self.service.store
        event_id = store.get(self._namespace("frames", country), frame_id)
        with store._lock:
            row = store.db.execute(
                "SELECT payload FROM events WHERE id=? AND session_id=? "
                "AND country_id=? AND kind='intent_preview_frame'",
                (event_id, self.service.session_id, country),
            ).fetchone()
        if row is None:
            raise IntentError("scope_denied", "server_frame_not_found")
        return json.loads(row[0])

    def _current_frame(self, country, frame):
        context = frame["context"]
        if (
            frame["session_id"] != self.service.session_id
            or frame["country_id"] != country
            or context["actor_country_id"] != country
            or type(context["timeline_id"])
            is not type(self.service.observations.timeline)
            or context["timeline_id"] != self.service.observations.timeline
        ):
            raise IntentError(
                "scope_denied", "server_frame_session_actor_or_timeline_changed"
            )

    def _save_frame(self, country, frame):
        store = self.service.store
        frame_id = frame["decision_frame"]["frame_id"]
        namespace = self._namespace("frames", country)
        with store._lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            if store.db.execute(
                "SELECT 1 FROM settings WHERE namespace=? AND key=?",
                (namespace, frame_id),
            ).fetchone():
                raise IntentError("quote_unavailable", "source_reused_frame_id")
            event = store.db.execute(
                "INSERT INTO events(session_id,country_id,kind,payload,created_at) VALUES(?,?,?,?,?)",
                (
                    self.service.session_id,
                    country,
                    "intent_preview_frame",
                    json.dumps(frame, ensure_ascii=False, allow_nan=False),
                    datetime.now(UTC).isoformat(),
                ),
            )
            store.db.execute(
                "INSERT INTO settings(namespace,key,value) VALUES(?,?,?)",
                (namespace, frame_id, json.dumps(event.lastrowid)),
            )

    def view(self, country):
        self._guard(country)
        unavailable = {
            "schema": "iag.intent_quote_view.v1",
            "mode": "quote_only",
            "write_enabled": False,
            "frame_id": None,
            "decision_game_day": None,
            "resources": [],
            "money_scale": FIXED_SCALE,
        }
        try:
            captured = deepcopy(self.source.capture(country))
            frame = {
                **captured,
                "session_id": self.service.session_id,
                "country_id": country,
            }
            self._current_frame(country, frame)
            resources = frame["resources"]
            if not isinstance(resources, list) or not resources:
                raise IntentError("quote_unavailable", "market_lot_catalog_unavailable")
            if len({r["key"] for r in resources}) != len(resources):
                raise IntentError("quote_unavailable", "duplicate_market_resource")
            for resource in resources:
                if resource.get("quantity_source") not in {"rules", "runtime"} or (
                    resource.get("currency_key") is not None
                    and not _text(resource["currency_key"])
                ):
                    raise IntentError("quote_unavailable", "invalid_market_resource")
                # Validate source context/date/references using the shared normalizer.
                try:
                    freeze_intent(
                        self._proposal(
                            {
                                "client_message_id": "capture-validation",
                                "action_type": "market_buy_resource",
                                "resource_key": resource["key"],
                                "lots": 1,
                                "limit": None,
                            },
                            resource,
                        ),
                        context=frame["context"],
                        decision_frame=frame["decision_frame"],
                    )
                except IntentError as error:
                    # A new catalog need not contain a previously presented quote.
                    if error.reason != "missing_decision_bound":
                        raise
            self._save_frame(country, frame)
        except (
            IntentError,
            KeyError,
            TypeError,
            ValueError,
            OSError,
            RuntimeError,
        ) as error:
            status = (
                error.reason if isinstance(error, IntentError) else "quote_unavailable"
            )
            reason = (
                (error.detail or error.reason)
                if isinstance(error, IntentError)
                else "trusted_capture_unavailable"
            )
            self._audit(country, {}, None, status)
            return {
                **unavailable,
                "availability": {
                    "available": False,
                    "status": status,
                    "reason": reason,
                },
            }
        return {
            **unavailable,
            "availability": {"available": True, "status": "available", "reason": None},
            "frame_id": frame["decision_frame"]["frame_id"],
            "decision_game_day": frame["decision_frame"]["game_day"],
            "resources": [
                {
                    **{
                        k: r[k]
                        for k in (
                            "key",
                            "generation",
                            "quantity_source",
                            "currency_key",
                        )
                    },
                    **({"label": r["label"]} if "label" in r else {}),
                    "quantity_per_lot_fixed": str(r["quantity_per_lot_fixed"]),
                }
                for r in resources
            ],
        }

    @staticmethod
    def _body(body):
        if not isinstance(body, dict) or set(body) != _BODY:
            raise IntentError("invalid_intent", "preview_body_fields")
        for key in ("frame_id", "client_message_id", "resource_key"):
            if not _text(body[key]):
                raise IntentError("invalid_intent", "preview_text_field")
        if (
            not isinstance(body["action_type"], str)
            or body["action_type"] not in _ACTIONS
        ):
            raise IntentError("invalid_intent", "preview_action_type")
        if type(body["lots"]) is not int or body["lots"] <= 0:
            raise IntentError("invalid_intent", "preview_lots")
        limit = body["limit"]
        if limit is not None:
            if (
                not isinstance(limit, dict)
                or set(limit) != {"currency_key", "amount_fixed", "scale"}
                or not _text(limit["currency_key"])
                or type(limit["scale"]) is not int
                or limit["scale"] != FIXED_SCALE
                or not isinstance(limit["amount_fixed"], str)
                or not re.fullmatch(r"0|[1-9][0-9]*", limit["amount_fixed"])
            ):
                raise IntentError(
                    "invalid_intent", "preview_limit_decimal_string_required"
                )
            try:
                int(limit["amount_fixed"])
            except ValueError as error:
                raise IntentError(
                    "invalid_intent", "preview_limit_out_of_range"
                ) from error

    @staticmethod
    def _proposal(body, resource):
        bound = (
            "max_debits"
            if body["action_type"] == "market_buy_resource"
            else "min_credits"
        )
        limit = body["limit"]
        return {
            "logical_key": body["client_message_id"],
            "action_type": body["action_type"],
            "action_version": 1,
            "targets": [
                {
                    "kind": "resource",
                    "id": resource["key"],
                    "generation": resource["generation"],
                }
            ],
            "amount": {
                "lots": body["lots"],
                "quantity_fixed": body["lots"] * resource["quantity_per_lot_fixed"],
                "quantity_per_lot_fixed": resource["quantity_per_lot_fixed"],
                "scale": FIXED_SCALE,
                "unit": resource["key"],
            },
            "bounds": {bound: {limit["currency_key"]: int(limit["amount_fixed"])}}
            if limit
            else {},
        }

    def _bind_request(self, country, key, signature, intent, frame_id):
        """Use SQLite ownership across handles/processes, before ledger registration.

        Only settings index IO is inside this transaction; Native and harness IO
        remain outside. Existing request indices retain their original binding.
        """
        store = self.service.store
        namespace = self._namespace("requests", country)
        with store._lock, store.db:
            store.db.execute("BEGIN IMMEDIATE")
            prior = store.db.execute(
                "SELECT value FROM settings WHERE namespace=? AND key=?",
                (namespace, key),
            ).fetchone()
            if prior is not None:
                binding = json.loads(prior[0])
                if (
                    binding["signature"] != signature
                    or binding["intent_id"] != intent.intent_id
                ):
                    raise IntentConflict(
                        "client_message_id already bound to another proposal/frame"
                    )
                return
            store.db.executemany(
                "INSERT INTO settings(namespace,key,value) VALUES(?,?,?)",
                (
                    (
                        namespace,
                        key,
                        json.dumps(
                            {"signature": signature, "intent_id": intent.intent_id}
                        ),
                    ),
                    (
                        self._namespace("records", country),
                        intent.intent_id,
                        json.dumps(frame_id),
                    ),
                ),
            )

    def preview(self, country, body):
        self._guard(country)
        frame = None
        try:
            # Resolve the original frame even for malformed bodies so rejects are scoped.
            if isinstance(body, dict) and _text(body.get("frame_id")):
                frame = self._frame(country, body["frame_id"])
                self._current_frame(country, frame)
            self._body(body)
            if frame is None:
                raise IntentError("scope_denied", "server_frame_not_found")
            key = _digest(body["client_message_id"])
            signature = _digest(body)
            store = self.service.store
            prior = store.get(self._namespace("requests", country), key)
            if prior is not None and prior["signature"] != signature:
                raise IntentConflict(
                    "client_message_id already bound to another proposal/frame"
                )
            resource = next(
                (r for r in frame["resources"] if r["key"] == body["resource_key"]),
                None,
            )
            if resource is None:
                raise IntentError("target_gone", "resource_not_in_server_frame")
            context = {
                **frame["context"],
                "source_id": "player-message-" + key,
                "task_id": "player-message-" + key,
            }
            intent = freeze_intent(
                self._proposal(body, resource),
                context=context,
                decision_frame=frame["decision_frame"],
            )
            self._bind_request(
                country, key, signature, intent, frame["decision_frame"]["frame_id"]
            )
            ledger = IntentLedger(self.service.harness(country).store)
            registered = ledger.register(intent.to_dict())
            if registered["record"]["state"] != "received":
                return self.record(country, intent.intent_id)
            try:
                port = self.source.port(intent, country)
                if (
                    not isinstance(port, ProductionClosedPort)
                    or port.write_enabled is not False
                ):
                    raise IntentError(
                        "build_unqualified", "production_closed_port_required"
                    )
            except (IntentError, ValueError, OSError, RuntimeError) as error:
                owner = uuid.uuid4().hex
                if ledger.claim(intent.intent_id, owner):
                    ledger.finish(
                        intent.intent_id,
                        owner,
                        error.reason
                        if isinstance(error, IntentError)
                        else "quote_unavailable",
                        (error.detail or error.reason)
                        if isinstance(error, IntentError)
                        else "native_port_unavailable",
                    )
                return self.record(country, intent.intent_id)
            IntentExecutor(ledger, port).execute(intent)
            return self.record(country, intent.intent_id)
        except (IntentError, IntentConflict) as error:
            self._audit(
                country,
                body,
                frame,
                error.reason if isinstance(error, IntentError) else "intent_conflict",
            )
            raise

    def record(self, country, intent_id):
        self._guard(country)
        if not _text(intent_id):
            raise IntentError("scope_denied", "intent_record_not_found")
        frame_id = self.service.store.get(
            self._namespace("records", country), intent_id
        )
        if frame_id is None:
            raise IntentError("scope_denied", "intent_record_not_found")
        frame = self._frame(country, frame_id)
        self._current_frame(country, frame)
        record = IntentLedger(self.service.harness(country).store).get(intent_id)
        origin = record["intent"]["origin"]
        if (
            not _binding_equal(origin, frame["context"])
            or record["intent"]["decision_frame_id"] != frame_id
        ):
            raise IntentError("scope_denied", "intent_record_binding_changed")
        return _project(record)


def _project(record):
    """Allowlist projection: never returns audit, mappings, PreparedAction or tokens."""
    intent = record["intent"]
    quote = record.get("final_quote")
    if quote is None:
        for event in reversed(record["audit"]):
            if event["event"] == "quote_result":
                reply = event["payload"]["result"]
                if isinstance(reply.get("quote"), dict):
                    quote = reply["quote"]
                    break
    checks, within, public_quote = [], None, None
    extra_debit = False
    if quote is not None:
        evidence = quote.get("evidence", {})
        debits = quote.get("debits_fixed")
        if debits is None:
            debits = evidence.get("price_native_fixed")
        credits = quote.get("credits_fixed")
        if (
            intent["action_type"] == "market_sell_resource"
            and "price_proceeds_credit_native_fixed" in evidence
        ):
            credits = evidence["price_proceeds_credit_native_fixed"]
        buying = intent["action_type"] == "market_buy_resource"
        known = _money(debits if buying else credits)
        public_quote = {
            k: quote.get(k)
            for k in (
                "quote_id",
                "observed_at",
                "game_day",
                "source",
                "money_scale",
                "cost_status",
            )
        }
        public_quote.update(
            debits_fixed=_wire_money(quote.get("debits_fixed")),
            credits_fixed=_wire_money(quote.get("credits_fixed")),
            monthly_upkeep_fixed=_wire_money(quote.get("monthly_upkeep_fixed")),
            immediate_price_status="current_engine" if known else "unknown",
            immediate_debits_fixed=_wire_money(debits),
            immediate_credits_fixed=_wire_money(credits),
        )
        actual = debits if buying else credits
        bounds = intent["bounds"]["max_debits" if buying else "min_credits"]
        for key, bound in bounds.items():
            amount = actual.get(key) if _money(actual) else None
            matches = (
                (amount <= bound if buying else amount >= bound)
                if amount is not None
                else None
            )
            checks.append(
                {
                    "currency_key": key,
                    "actual_fixed": str(amount) if amount is not None else None,
                    "bound_fixed": str(bound),
                    "operator": "<=" if buying else ">=",
                    "within": matches,
                }
            )
        within = (
            False
            if any(c["within"] is False for c in checks)
            else True
            if checks and all(c["within"] is True for c in checks)
            else None
        )
        extra_debit = (
            buying
            and _money(actual)
            and any(key not in bounds and amount > 0 for key, amount in actual.items())
        )
        if extra_debit:
            within = False
    status, reason = record["status"], record["reason"]
    if within is False:
        status = "price_out_of_bounds"
        reason = (
            "whole_order_debit_currency_unbounded"
            if extra_debit
            else "whole_order_max_debit_exceeded"
            if intent["action_type"] == "market_buy_resource"
            else "whole_order_min_credit_not_met"
        )
    amount = intent["amount"]
    return {
        "schema": "iag.intent_quote_result.v1",
        "intent_id": intent["intent_id"],
        "request_id": intent["request_id"],
        "mode": "quote_only",
        "write_enabled": False,
        "phase": record["state"],
        "status": status,
        "reason": reason,
        "decision_frame_id": intent["decision_frame_id"],
        "decision_game_day": intent["origin"]["decision_game_day"],
        "current_game_day": quote.get("game_day") if quote else None,
        "action_type": intent["action_type"],
        "target": {
            "resource_key": intent["targets"][0]["id"],
            "lots": amount["lots"],
            "quantity_fixed": str(amount["quantity_fixed"]),
            "quantity_per_lot_fixed": str(amount["quantity_per_lot_fixed"]),
            "unit": amount["unit"],
        },
        "bounds": {
            k: _wire_money(intent["bounds"][k]) for k in ("max_debits", "min_credits")
        },
        "quote": public_quote,
        "comparison": {
            "within_price_bound": within,
            "checks": checks,
            "full_eligibility": False
            if record["status"]
            in {
                "target_gone",
                "ownership_changed",
                "scope_denied",
                "multiplayer_locked",
                "intent_expired",
            }
            else None,
            "budget_status": "not_reserved_display_only"
            if quote and quote.get("balances_fixed") is not None
            else "unknown",
            "reason": reason,
        },
        "quote_count": record["quote_count"],
        "send_right_reserved": False,
        "receipt_stage": None,
    }
