"""Mode-neutral read access for explicitly paired external agents."""
from __future__ import annotations

from collections import deque
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
import json
import re
from secrets import token_urlsafe
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.context import normalize_observation
from iag.harness.context_policy import PRODUCT_CONTEXT_DEFAULTS
from iag.harness.economic_evidence import evidence_projection
from iag.harness.military_state import strategic_view
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
from iag.stellaris.execution.execution_scope import ExecutionSource, MANAGED_ACTIONS

from .bridge import read_save_meta
from .byoa_contract import (ACTION_TYPE, API, DELEGATE_API, MAX_BODY_BYTES, MAX_RESPONSE_BYTES,
                            PARTICIPANT_TOOLS, REQUEST_ID, SECTIONS, TOOLS)
from .byoa_window import WindowFeed
from .campaign_binding import BOUND, SOURCE_RUNTIME, read_save_galaxy_uuid
from .session_policy import SessionMode, SessionWriteDenied, native_seats_confirm_single_player

MANAGEMENT = "/api/platform/byoa/tokens"
REGISTRATION_API = "/api/platform/byoa/registrations"
GRANTS_API = "/api/platform/byoa/action-grants"
RECEIPTS_API = "/api/platform/byoa/action-receipts"
NAMESPACE = "byoa_tokens"
TOKEN_PATTERN = re.compile(r"Bearer ogas_ext_([0-9a-f]{32})\.([A-Za-z0-9_-]{43})")
DEPARTMENTS = ("economy", "military", "diplomacy")
READ_RATE = 30
QUOTE_RATE = 6


class BYOADenied(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class IssueToken(Payload):
    country_id: int = Field(ge=0, le=2**32 - 1)
    profile: Literal["empire_read", "omniscient_read", "submit_actions"]
    mode: Literal["department_delegate", "empire_governor"]
    department: Literal["economy", "military", "diplomacy"] | None = None
    label: str = Field(min_length=1, max_length=80)
    expires_in_seconds: int = Field(default=86_400, ge=60, le=2_592_000)


class QuoteRequest(Payload):
    action_type: str = Field(min_length=2, max_length=120, pattern=ACTION_TYPE)
    target: dict = Field(max_length=24)


class ActionRequest(Payload):
    request_id: str = Field(pattern=REQUEST_ID)
    action_type: str = Field(min_length=2, max_length=120, pattern=ACTION_TYPE)
    instance_id: str = Field(min_length=1, max_length=96)


class ActionGrant(Payload):
    country_id: int = Field(ge=0, le=2**32 - 1)
    action_type: str = Field(min_length=2, max_length=120, pattern=ACTION_TYPE)
    enabled: bool


def _public(record):
    return {key: record[key] for key in (
        "token_id", "label", "session_id", "country_id", "profile", "mode",
        "department", "created_at", "expires_at", "revoked_at",
    )}


def _digest(bearer):
    return sha256(bearer.encode("ascii")).hexdigest()


def _window(query):
    try:
        offset, limit = int(query.get("offset", "0")), int(query.get("limit", "40"))
    except ValueError:
        raise BYOADenied(400, "invalid_window") from None
    if offset < 0 or not 1 <= limit <= 100:
        raise BYOADenied(400, "invalid_window")
    return offset, limit


def _page(rows, query):
    offset, limit = _window(query)
    end = min(len(rows), offset + limit)
    return {"items": rows[offset:end], "total": len(rows), "offset": offset,
            "next_offset": end if end < len(rows) else None}


class BYOAService:
    def __init__(self, service):
        from .byoa_participants import Participants

        self.service = service
        self._rates = {}
        self.windows = WindowFeed(service.store)
        self.participants = Participants(service)

    def department_responsibilities(self, role, country):
        from iag.harness.governance import ROLE_RESPONSIBILITIES

        identity = self.service.bridge.identity_record()
        return ROLE_RESPONSIBILITIES[role.value].replace("{empire_name}", identity.get("name") or str(country))

    def live_window_key(self, country=None):
        service = self.service
        session = service._windows_native_session
        campaign = service._campaign_binding
        if (not session or campaign["state"] != BOUND or campaign["source"] != SOURCE_RUNTIME
                or not (galaxy := (campaign.get("actual") or {}).get("galaxy_uuid"))):
            return None
        country = session["country_id"] if country is None else country
        scope = (service.session_id, country, galaxy)
        binding = tuple(session[key] for key in ("pid", "start_ticks", "world_identity", "instance_id"))
        return scope, binding

    def poll_window(self, status):
        service = self.service
        if service.automatic_turn.active is not None:
            return
        live = self.live_window_key()
        date = service._byoa_paused_date
        if live and status.write_allowed and date:
            self.windows.retain({(live[0][0], country, live[0][2]) for country in status.authorized_country_ids})
            for country in status.authorized_country_ids:
                self._observe_player_window(*self.live_window_key(country), date)
        else:
            self.windows.close()
            self.participants.end_player_windows()

    def _observe_player_window(self, scope, binding, date):
        sequence = self.windows.observe(scope, binding, date, source="player")
        service = self.service
        automatic = service.automatic_turn
        if scope[1] == service.bridge.player_country_id() and (
            not automatic.available or not automatic.settings(automatic.scope(scope[1]))["enabled"]
        ):
            self.participants.observe_player_window(scope[0], scope[1], sequence)
        return sequence

    def _window_status(self, scope, record=None):
        service = self.service
        active = self.windows.current(scope)
        identity = service._live_campaign_identity(refresh=True) if service._session_launch else None
        date = (identity or {}).get("date") or service.observations.game_date
        if active and not service.read_only_planning and service._windows_native_session:
            binding, window = active
            try:
                state = service._platform_native_status()
            except (OSError, RuntimeError, ValueError):
                state = {}
            if (state.get("paused") is True and scope[1] in state.get("authorized_country_ids", ())
                    and identity and date == window["game_date"]
                    and identity.get("galaxy_uuid") == scope[2]
                    and self.live_window_key(scope[1]) == (scope, binding) and self.windows.current(scope) == active):
                return {"open": True, "window_seq": window["window_seq"], "game_date": window["game_date"],
                        "source": window["source"], "submission_enabled": self._write_profile(record)}
        return {"open": False, "window_seq": None, "game_date": date,
                "source": None, "submission_enabled": False}

    def _events(self, scope, query, token_id):
        if set(query) - {"after", "limit"}:
            raise BYOADenied(400, "unexpected_query_parameters")
        try:
            after, limit = int(query.get("after", "0")), int(query.get("limit", "50"))
        except ValueError:
            raise BYOADenied(400, "invalid_event_cursor") from None
        if not 0 <= after < 2**63 or not 1 <= limit <= 100:
            raise BYOADenied(400, "invalid_event_cursor")
        return self.service.store.window_events_after(scope, after, limit, token_id=token_id)

    def _context(self, *, omniscient=False):
        """One confirmed local single-player save, plus current guard for any live binding."""
        service = self.service
        observations = service.observations
        guard = service.gate.status()
        if guard.sticky_locked or guard.mode == SessionMode.MULTIPLAYER:
            raise BYOADenied(403, "multiplayer_locked")
        snapshot = observations.snapshot
        if snapshot is None or snapshot.identity.campaign_id != service.session_id:
            raise BYOADenied(409, "observation_required")
        players = snapshot.index.player_slots()
        meta = read_save_meta(snapshot.path)
        countries = set(players)
        # D-030: historical multiplayer saves remain outside external Agent admission.
        if meta["multiplayer"] or len(countries) > 1:
            raise BYOADenied(403, "multiplayer_locked")
        duplicate_seats = len(players) > 1
        if duplicate_seats and not service._session_launch:
            raise BYOADenied(403, "multiplayer_locked")
        identity = service.bridge.identity()
        if not identity or not identity["verified"] or countries != {identity["country_id"]}:
            raise BYOADenied(403, "confirmed_player_required")
        if service._session_launch or service.settings().get("native_endpoint") or service.native_ports.adapters:
            if duplicate_seats:
                live = service._live_multiplayer_guard(uncached=True)
            elif service._session_launch:
                live = service._live_multiplayer_guard(refresh=True)
            else:
                live = service.gate.native_guard_snapshot() if service.gate.autonomy_allowed() else None
            if (live or {}).get("sticky_locked") is True:
                raise BYOADenied(403, "multiplayer_locked")
            if not live or live.get("write_allowed") is not True:
                raise BYOADenied(403, "multiplayer_locked" if duplicate_seats else "single_player_unconfirmed")
            if duplicate_seats and (
                    live.get("sticky_locked") is not False
                    or live.get("reason") != "single_player_confirmed"
                    or live.get("live_verified") is not True
                    or service._edition_seat_verification() == "offline"
                    or not native_seats_confirm_single_player(live)
                    or live["live_player_country_id"] != identity["country_id"]):
                raise BYOADenied(403, "multiplayer_locked")
            runtime = (service._live_campaign_identity(refresh=True) if duplicate_seats
                       else service._live_campaign_identity())
            saved_galaxy = read_save_galaxy_uuid(snapshot.path)
            if (not runtime or service._campaign_binding["state"] != BOUND
                    or service._campaign_binding["source"] != SOURCE_RUNTIME
                    or runtime.get("state") != "in_campaign"
                    or runtime.get("player_country_id") != identity["country_id"]
                    or not saved_galaxy or runtime.get("galaxy_uuid") != saved_galaxy):
                raise BYOADenied(403, "campaign_identity_unconfirmed")
            if omniscient and runtime.get("ironman") is not False:
                raise BYOADenied(403, "omniscient_unavailable_in_ironman")
        if omniscient and meta["ironman"]:
            raise BYOADenied(403, "omniscient_unavailable_in_ironman")
        return identity, snapshot

    def manage(self, method, token_id, payload):
        service = self.service
        with service._lock, service.observations._lock:
            if method == "GET" and token_id is None:
                return {"tokens": [_public(record) for record in service.store.items(NAMESPACE).values()]}
            if method == "DELETE" and token_id is not None:
                record = service.store.get(NAMESPACE, token_id)
                if record is None:
                    raise BYOADenied(404, "token_not_found")
                if record["revoked_at"] is None:
                    record["revoked_at"] = datetime.now(UTC).isoformat()
                    service.store.put(NAMESPACE, token_id, record)
                    self.participants.notify()
                self._rates.pop(token_id, None)
                return {"token": _public(record)}
            if method != "POST" or token_id is not None:
                raise BYOADenied(405, "method_not_allowed")
            request = IssueToken.model_validate(payload)
            if request.department is not None and request.mode != "department_delegate":
                raise BYOADenied(400, "department_requires_delegate_mode")
            if request.profile == "submit_actions" and request.mode == "department_delegate" and not request.department:
                raise BYOADenied(400, "department_required")
            identity, snapshot = self._context(omniscient=request.profile == "omniscient_read")
            if request.country_id != identity["country_id"]:
                if request.profile != "submit_actions" or request.mode != "empire_governor":
                    raise BYOADenied(403, "country_outside_binding")
                self._require_managed(request.country_id, identity["country_id"])
            now = datetime.now(UTC)
            token_id = uuid4().hex
            bearer = "ogas_ext_" + token_id + "." + token_urlsafe(32)
            record = {
                **request.model_dump(exclude={"expires_in_seconds"}),
                "token_id": token_id,
                "session_id": identity["session_id"],
                "confirmed_snapshot_id": identity["confirmed_snapshot_id"],
                "galaxy_uuid": read_save_galaxy_uuid(snapshot.path),
                "created_at": now.isoformat(),
                "expires_at": (now + timedelta(seconds=request.expires_in_seconds)).isoformat(),
                "revoked_at": None, "digest": _digest(bearer),
            }
            if request.country_id != identity["country_id"]:
                record["controller_country_id"] = identity["country_id"]
            service.store.put(NAMESPACE, token_id, record)
            return {"token": _public(record), "bearer": bearer}

    @staticmethod
    def _write_profile(record):
        return bool(record and record["profile"] == "submit_actions")

    def _require_managed(self, country, player, *, read_only=False):
        service = self.service
        if country == player:
            return
        if not service.empire_enabled(country):
            raise BYOADenied(403, "managed_empire_control_unavailable")
        try:
            if read_only:
                service._managed_controller().bind(country, read_only=True)
                active = True
            else:
                active = service._managed_actor_ready(country)
        except (OSError, RuntimeError, ValueError, KeyError):
            active = False
        if not active:
            raise BYOADenied(403, "managed_empire_control_unavailable")

    def active_managed_countries(self):
        service = self.service
        if not any(
                row.get("desired") for row in service.store.items("managed_empires/" + service.session_id).values()):
            return ()
        try:
            return service._managed_controller().active_countries()
        except (OSError, RuntimeError, ValueError, KeyError):
            return ()

    def _grants(self, country):
        return self.service.store.get("byoa_action_grants/" + self.service.session_id, str(country), [])

    def execution_granted(self, country, action):
        return action in self._grants(country)

    def manage_grants(self, method, record_id, body):
        service = self.service
        if record_id is not None or method not in {"GET", "POST"}:
            raise BYOADenied(405, "method_not_allowed")
        with service._lock:
            namespace = "byoa_action_grants/" + service.session_id
            if method == "GET":
                return {"grants": service.store.items(namespace)}
            grant = ActionGrant.model_validate(body)
            identity, _ = self._context()
            country, action = grant.country_id, grant.action_type
            if action not in PRODUCT_ACTIONS:
                raise BYOADenied(403, "action_unavailable")
            actions = set(self._grants(country))
            if grant.enabled:
                self._require_managed(country, identity["country_id"])
                if country != identity["country_id"] and action not in MANAGED_ACTIONS:
                    raise BYOADenied(403, "action_unavailable")
                if action not in service.execution_config(country)["allowed_actions"]:
                    raise BYOADenied(403, "action_not_authorized")
                actions.add(action)
            else:
                actions.discard(action)
            revisions_ns = "byoa_action_grant_revisions/" + service.session_id
            revision_key = str(country) + "/" + action
            revision = service.store.get(revisions_ns, revision_key, 0) + 1
            service.store.put_many(((namespace, str(country), sorted(actions)),
                                   (revisions_ns, revision_key, revision)))
            return {"country_id": country, "action_types": sorted(actions)}

    def _authenticate(self, authorization):
        match = TOKEN_PATTERN.fullmatch(authorization)
        record = self.service.store.get(NAMESPACE, match[1]) if match is not None else None
        if (record is None or not compare_digest(record["digest"], _digest(authorization[7:]))
                or record["revoked_at"] is not None
                or datetime.fromisoformat(record["expires_at"]) <= datetime.now(UTC)):
            raise BYOADenied(401, "invalid_external_token")
        return record

    def _admit_rate(self, token_id, quote):
        now = monotonic()
        # Track only the current minute. Idle histories expire even without a revoke call.
        for key, history in tuple(self._rates.items()):
            while history and now - history[0][0] >= 60:
                history.popleft()
            if not history:
                del self._rates[key]
        history = self._rates.setdefault(token_id, deque())
        if len(history) >= READ_RATE or (quote and sum(row[1] for row in history) >= QUOTE_RATE):
            raise BYOADenied(429, "external_rate_limited")
        history.append((now, quote))

    def _check_binding(self, record, *, pending_read=False):
        if record["session_id"] != self.service.session_id:
            raise BYOADenied(403, "campaign_outside_binding")
        identity, snapshot = self._context(omniscient=record["profile"] == "omniscient_read")
        if (record.get("controller_country_id", record["country_id"]) != identity["country_id"]
                or record["confirmed_snapshot_id"] != identity["confirmed_snapshot_id"]
                or record["galaxy_uuid"] != read_save_galaxy_uuid(snapshot.path)):
            raise BYOADenied(403, "campaign_outside_binding")
        if record["country_id"] != identity["country_id"]:
            if not self._write_profile(record) or record["mode"] != "empire_governor":
                raise BYOADenied(403, "country_outside_binding")
            if pending_read:
                self._require_managed(record["country_id"], identity["country_id"], read_only=True)
            else:
                self._require_managed(record["country_id"], identity["country_id"])
        return identity, snapshot

    def external(self, method, endpoint, authorization, query, read_payload, *, delegate=False):
        service = self.service
        payload = {}
        pending_observation = method == "GET" and endpoint == "observation" and query.get("section") == "pending"
        if method == "POST" and (delegate or endpoint in {"quote", "actions"} or endpoint.startswith("windows/")):
            self._authenticate(authorization)
            payload = read_payload()
        with service._lock, service.observations._lock:
            record = self._authenticate(authorization)
            self._admit_rate(record["token_id"], endpoint == "quote")
            identity, snapshot = (self._check_binding(record, pending_read=True) if pending_observation
                                  else self._check_binding(record))
            if delegate:
                if method == "GET" and endpoint == "reviews" and not query:
                    return self.participants.offers(record)
                if not re.fullmatch(r"reviews/[a-f0-9]{32}(?:/(?:targets|result))?", endpoint):
                    raise BYOADenied(404, "unknown_external_route")
            if query and not delegate and (endpoint not in {"observation", "events"} or method != "GET"):
                raise BYOADenied(400, "unexpected_query_parameters")
            if method == "GET" and endpoint == "identity":
                name = identity["name"]
                if record["country_id"] != identity["country_id"]:
                    name = next(row["name"] for row in service.observations.countries()
                                if row["country_id"] == record["country_id"])
                return {**_public(record), "name": name, "submission_enabled": self._write_profile(record)}
            if method == "GET" and endpoint == "observation" and not pending_observation:
                value = self._observe(record, snapshot, query)
                self._check_binding(record)
                return value
            scope = (record["session_id"], record["country_id"], record["galaxy_uuid"] or "")
            if method == "GET" and endpoint == "events":
                return self._events(scope, query, record["token_id"])
        # Native queries acquire their own lock and can read the observation source.
        # Never hold the observation lock across that call.
        if pending_observation:
            value = self._pending_observation(record, query)
        elif delegate:
            if record["mode"] != "department_delegate":
                raise BYOADenied(403, "department_delegate_required")
            parts = endpoint.split("/")
            review_id = parts[1]
            if method == "GET" and len(parts) == 2 and not query:
                value = self.participants.status(record, review_id)
            elif method == "GET" and parts[2:] == ["targets"]:
                value = self.participants.targets(record, review_id, query)
            elif method == "POST" and parts[2:] == ["result"] and not query:
                value = self.participants.reply(record, review_id, payload)
            else:
                raise BYOADenied(405, "method_not_allowed")
        elif method == "GET" and endpoint == "tools":
            value = self._catalog(record)
        elif method == "POST" and endpoint == "quote":
            value = self._quote(record, QuoteRequest.model_validate(payload))
        elif method == "GET" and endpoint == "window":
            value = {**self._window_status(scope, record), **self.participants.window_view(record)}
            if value.get("participant_state") == "complete":
                value["submission_enabled"] = False
        elif method == "POST" and (match := re.fullmatch(r"windows/([1-9][0-9]{0,18})/complete", endpoint)):
            if payload:
                raise BYOADenied(400, "unexpected_body")
            sequence = int(match[1])
            with service._lock, service.native_ports.lock:
                self._authenticate(authorization)
                if self._window_status(scope)["window_seq"] != sequence:
                    raise BYOADenied(409, "governor_window_not_open")
                value = self.participants.complete(record, sequence)
        elif method == "GET" and endpoint.startswith("receipts/"):
            if not re.fullmatch(REQUEST_ID, endpoint.removeprefix("receipts/")):
                raise BYOADenied(400, "invalid_request_id")
            request_id = endpoint.removeprefix("receipts/")
            value = self._action_receipt(record, request_id) or self.participants.receipt(record, request_id)
        elif method == "POST" and endpoint == "actions":
            if {"country", "country_id", "actor_country_id", "session_id", "application_id"} & payload.keys():
                raise BYOADenied(403, "action_actor_supplied")
            return self._submit_action(authorization, ActionRequest.model_validate(payload))
        elif endpoint in {"identity", "observation", "tools", "quote", "actions", "window", "events"} or endpoint.startswith("receipts/"):
            raise BYOADenied(405, "method_not_allowed")
        else:
            raise BYOADenied(404, "unknown_external_route")
        with service._lock, service.observations._lock:
            fresh = self._authenticate(authorization)
            if pending_observation:
                self._check_binding(fresh, pending_read=True)
            else:
                self._check_binding(fresh)
        return value

    def _pending_observation(self, record, query):
        if set(query) != {"section"}:
            raise BYOADenied(400, "unexpected_query_parameters")
        if record["mode"] != "empire_governor" or "controller_country_id" not in record:
            raise BYOADenied(403, "managed_empire_governor_required")
        service = self.service
        self._require_managed(record["country_id"], record["controller_country_id"], read_only=True)
        context, _ = service._managed_controller().bind(record["country_id"], read_only=True)
        client = service.executor.native_client()
        from iag.stellaris.execution.managed_pending_product import descriptions
        from iag.stellaris.execution.windows_managed_pending import PendingRoute
        route = PendingRoute(client, context)
        data = {action: route.enumerate(entry.operation).model_dump(mode="json")
                for action, entry in descriptions(inbox_only=True).items()}
        data["select_event_option"] = client.player_events(request_id="external-events-" + uuid4().hex,
            **{key: context[key] for key in ("country_id", "world_identity", "instance_id", "token")})
        return {"country_id": record["country_id"], "section": "pending",
                "source": "bound_managed_runtime", "data": data}

    def _observe(self, record, snapshot, query):
        service = self.service
        if set(query) - {"section", "country_id", "offset", "limit"}:
            raise BYOADenied(400, "unexpected_query_parameters")
        section = query.get("section", "overview")
        own = country = record["country_id"]
        omniscient = record["profile"] == "omniscient_read"
        if "country_id" in query:
            try:
                country = int(query["country_id"])
            except ValueError:
                raise BYOADenied(400, "invalid_country_id") from None
            if country != own and not omniscient:
                raise BYOADenied(403, "country_outside_binding")
        if section not in SECTIONS:
            raise BYOADenied(400, "unknown_observation_section")
        if set(query) & {"offset", "limit"} and section not in {"countries", "systems"}:
            raise BYOADenied(400, "section_has_no_window")
        department = record["department"]
        if department and section not in {
            "overview", department, *({"research"} if department == "economy" else ()),
            *({"systems"} if department == "military" else ()),
        }:
            raise BYOADenied(403, "outside_department_scope")
        if section == "countries":
            if not omniscient:
                raise BYOADenied(403, "omniscient_profile_required")
            content = _page([{key: row[key] for key in ("country_id", "name", "country_type")}
                             for row in service.observations.countries()], query)
        elif section == "systems" and omniscient:
            systems = snapshot.fleet_profile(owner=country)["systems"]
            fields = ("system_id", "name_key", "owner_country_id", "planet_ids", "hyperlane_neighbors")
            content = _page([{key: row[key] for key in fields if key in row} for row in systems], query)
        else:
            if country not in snapshot.index.numeric_map("country"):
                raise BYOADenied(404, "country_not_in_observation")
            state = service.visible(country) if country == own else service.observations.visible(country)
            domains = state["domains"]
            if section == "overview":
                allowed = {"economy", "research", "diplomacy", "military"} if not department else {
                    department, *({"research"} if department == "economy" else ()),
                }
                projected_domains = {key: value for key, value in domains.items() if key in allowed}
                if "economy" in projected_domains:
                    observation = normalize_observation(state, country_id=str(country))
                    projected = evidence_projection({**state, "domains": projected_domains},
                                                    observation=observation, baseline={})
                    projected_domains = projected["domains"]
                if "military" in projected_domains:
                    fleets = domains["military"]
                    projected_domains["military"] = {"owned_fleet_count": len(fleets.get("fleets", [])),
                                                      "known_system_count": len(fleets.get("systems", []))}
                content = projected_domains
            elif section == "systems":
                content = _page(domains.get("military", {}).get("systems", []), query)
            elif section == "military" and section in domains:
                content = strategic_view(domains[section], str(country))
            else:
                content = domains.get(section)
        return {"snapshot_id": snapshot.identity.sha256, "game_date": service.observations.game_date,
                "country_id": country, "section": section,
                "visibility": "omniscient" if omniscient else "owned_country_and_observed_contacts",
                "policy": {"economic_overview": PRODUCT_CONTEXT_DEFAULTS["economic_observation_mode"],
                           "compact_semantic_evidence": PRODUCT_CONTEXT_DEFAULTS["compact_semantic_evidence"]},
                "data": content}

    def _native_actions(self, record):
        rows = self.service.native_ports.catalog(record["session_id"], record["country_id"])
        owners = {}
        for row in rows:
            if row["read_only"]:
                continue
            owners.setdefault(row["name"], []).append(row)
        return {name: matches[0] for name, matches in owners.items() if len(matches) == 1
                and (not record["department"] or matches[0]["domain"] == record["department"])}

    def _catalog(self, record):
        native = self._native_actions(record)
        tools = {name: {"name": name, "method": method, "path": API + path,
                        "read_only": method == "GET" or name == "quote",
                        "description": description, "parameters": schema}
                 for name, (method, path, description, schema) in TOOLS.items()
                 if name != "submit_action" or self._write_profile(record)}
        tools["observation"]["query_parameters"] = {
            "section": list(SECTIONS), "country_id": "omniscient profile only",
            "offset": "systems and countries only", "limit": "systems and countries only",
        }
        tools["quote"]["parameters"] = QuoteRequest.model_json_schema()
        tools.update({name: {"name": name, "method": method, "path": path, "read_only": method == "GET",
                             "description": description, "parameters": schema}
                      for name, (method, path, description, schema) in PARTICIPANT_TOOLS.items()
                      if (path.startswith(DELEGATE_API)) == (record["mode"] == "department_delegate")})
        return {
            "tools": list(tools.values()),
            "actions": [
                {"action_type": name, "domain": entry.role, "description": entry.description_en,
                 "quote_target_schema": entry.parameter_schema, "quote_available": name in native,
                 "submission_enabled": name in native and self._write_profile(record)
                                       and self.execution_granted(record["country_id"], name)}
                for name, entry in PRODUCT_ACTIONS.items()
                if not record["department"] or record["department"] == entry.role
            ] + [
                {"action_type": name, "domain": row["domain"], "description": row["description"],
                 "quote_available": True, "submission_enabled": False}
                for name, row in native.items() if name not in PRODUCT_ACTIONS
            ],
        }

    def _quote(self, record, quote):
        if {"country", "country_id", "owner", "actor_country_id", "session_id", "application_id"} & quote.target.keys():
            raise BYOADenied(403, "quote_actor_supplied")
        native = self._native_actions(record)
        entry = PRODUCT_ACTIONS.get(quote.action_type)
        if record["department"] and entry and record["department"] != entry.role:
            raise BYOADenied(403, "outside_department_scope")
        if quote.action_type not in native:
            return {"status": "unavailable", "reason": "current_native_quote_unavailable",
                    "action_type": quote.action_type, "instances": []}
        row = native[quote.action_type]
        service = self.service
        with service._lock, service.native_ports.lock:
            window = self._action_window(record) if self._write_profile(record) else None
            result = service.native_ports.external_quote(
                record["session_id"], record["country_id"], row["application_id"],
                quote.action_type, quote.target,
            )
            if window and result["instances"]:
                if self._action_window(record) != window:
                    raise BYOADenied(409, "quote_expired")
                for instance in result["instances"]:
                    handle = instance["instance_id"]
                    scope, action, fingerprint, _ = self._offer(record, row["application_id"], handle)
                    if action.action_type != quote.action_type:
                        raise BYOADenied(409, "quote_expired")
                    service.store.put("byoa_quotes", record["token_id"] + "/" + handle, {
                        "scope_key": scope.key, "fingerprint": fingerprint, "window": window,
                    })
            return result

    @staticmethod
    def _scope(record):
        return record["session_id"], record["country_id"], record["galaxy_uuid"] or ""

    def _offer(self, record, application, handle):
        return self.service.native_ports.external_offer(
            record["session_id"], record["country_id"], application, handle,
            ExecutionSource(kind="external_token", principal_id=record["token_id"],
                            department=record["department"]),
        )

    def _action_window(self, record):
        service = self.service
        if service.read_only_planning or not service._desktop_native:
            raise BYOADenied(403, "execution_unavailable")
        if not service._windows_native_session:
            identity = service._live_campaign_identity(refresh=True)
            if identity and identity.get("paused") is False:
                self.windows.close()
                raise BYOADenied(409, "game_not_paused")
            raise BYOADenied(403, "execution_unavailable")
        try:
            state = service._platform_native_status()
        except (OSError, RuntimeError, ValueError, KeyError):
            identity = service._live_campaign_identity(refresh=True)
            if identity and identity.get("paused") is False:
                self.windows.close()
                self.participants.end_player_windows()
                raise BYOADenied(409, "game_not_paused") from None
            raise BYOADenied(403, "execution_unavailable") from None
        if (state.get("multiplayer_guard") or {}).get("sticky_locked") is True:
            raise BYOADenied(403, "multiplayer_locked")
        if state.get("paused") is False:
            self.windows.close()
            self.participants.end_player_windows()
            raise BYOADenied(409, "game_not_paused")
        if (state.get("paused") is not True or state.get("authorized") is not True
                or record["country_id"] not in state.get("authorized_country_ids", ())):
            raise BYOADenied(403, "execution_unavailable")
        live = self.live_window_key(record["country_id"])
        date = service._byoa_paused_date
        if not live or live[0] != self._scope(record) or not date:
            raise BYOADenied(409, "decision_window_unavailable")
        if service.automatic_turn.active is None:
            sequence = self._observe_player_window(*live, date)
            if self.participants.player_window_completed(record, sequence):
                raise BYOADenied(409, "governor_window_not_open")
        else:
            active = self.windows.current(live[0])
            permit = service.automatic_turn.external_permit
            if not active or active[0] != live[1] or active[1]["game_date"] != date or not permit or not permit.open():
                raise BYOADenied(409, "decision_window_unavailable")
            sequence = active[1]["window_seq"]
            if record["mode"] == "empire_governor" and not self.participants.can_submit(record, sequence):
                raise BYOADenied(409, "governor_window_not_open")
        return {"seq": sequence, "game_date": date}

    @staticmethod
    def _request_key(record, request_id):
        key = json.dumps([*BYOAService._scope(record), request_id], separators=(",", ":"))
        return "byoa-" + sha256(key.encode()).hexdigest()

    def _action_receipt(self, record, request_id):
        key = self._request_key(record, request_id)
        with self.service._lock:
            row = self.service.store.execution(key)
            if row is None or row["payload"]["token_id"] != record["token_id"]:
                return None
            return self._public_receipt(row)

    def manage_receipt(self, method, record_id):
        if method != "GET":
            raise BYOADenied(405, "method_not_allowed")
        country, separator, request_id = (record_id or "").partition("/")
        if not re.fullmatch(r"[0-9]{1,10}", country) or (separator and not re.fullmatch(REQUEST_ID, request_id)):
            raise BYOADenied(400, "invalid_request_id")
        service = self.service
        with service._lock, service.observations._lock:
            snapshot = service.observations.snapshot
            if snapshot is None or snapshot.identity.campaign_id != service.session_id:
                raise BYOADenied(409, "observation_required")
            scope = {"session_id": service.session_id, "country_id": int(country),
                     "galaxy_uuid": read_save_galaxy_uuid(snapshot.path)}
            if not separator:
                identity = service.bridge.identity()
                if not identity or not identity["verified"] or identity["country_id"] != scope["country_id"]:
                    raise BYOADenied(403, "country_outside_binding")
                rows = service.store.executions(service.session_id, scope["country_id"], limit=50,
                                                byoa_galaxy_uuid=scope["galaxy_uuid"] or "")
                return {"receipts": [self._public_receipt(row) for row in rows]}
            row = service.store.execution(self._request_key(scope, request_id))
            if row is None:
                raise BYOADenied(404, "receipt_not_found")
            return self._public_receipt(row)

    def _public_receipt(self, row):
        from pathlib import Path
        from iag.stellaris.execution.native_capabilities import NativeCapabilityStore

        payload = row["payload"]
        native_id = payload["native_id"]
        native = NativeCapabilityStore.saved_receipts(Path(payload["ledger"]), [native_id]).get(native_id)
        save = (native or {}).get("evidence", {}).get("save_evidence") or {}
        consumed = save.get("verified") is True and save.get("settlement_tier") == "consumption_verified"
        confirmed = save.get("verified") is True and not consumed
        refuted = save.get("verified") is False
        result = row["result"] or {}
        tier = result.get("outcome_tier", "indeterminate")
        state = {"effect_verified": "verified", "dispatched": "accepted", "accepted_unverified": "accepted",
                 "rejected_before_post": "rejected"}.get(tier, "indeterminate")
        if consumed:
            tier, state = "consumption_verified", "consumed"
        elif confirmed or refuted:
            tier, state = ("effect_verified", "verified") if confirmed else ("effect_refuted_by_save", "failed")
        return {"request_id": payload["request_id"], "action_type": payload["action_type"], "state": state,
                "outcome_tier": tier, "confirmed_by_save": confirmed, "effect_refuted_by_save": refuted,
                "consumption_confirmed_by_save": consumed,
                "settlement_summary": save.get("settlement_summary") if consumed else None,
                "selected_parameters": save.get("expected") if consumed else None,
                "automatic_retry_permitted": False, "checked_snapshot_id": save.get("save_sha256"),
                "error_code": result.get("error_code"),
                "receipt_url": API + "receipts/" + payload["request_id"]}

    def native_settled(self, native_id, ledger):
        store = self.service.store
        for key in store.byoa_execution_keys(native_id, ledger):
            row = store.execution(key)
            receipt = self._public_receipt(row)
            self._receipt_event(row, receipt["state"])

    def _receipt_event(self, row, state):
        payload = row["payload"]
        self.service.store.action_event((row["session_id"], row["country_id"], payload["galaxy_uuid"]),
                                        payload["token_id"], payload["request_id"], state, payload["game_date"])

    def _submit_action(self, authorization, request):
        from iag.harness.contracts import SubmissionRequest
        from .automatic_turn import CURRENT_TURN

        service = self.service
        with service._lock, service.native_ports.lock:
            record = self._authenticate(authorization)
            self._check_binding(record)
            if not self._write_profile(record):
                raise BYOADenied(403, "submit_actions_profile_required")
            action = request.action_type
            country = record["country_id"]
            entry = PRODUCT_ACTIONS.get(action)
            if not entry:
                raise BYOADenied(403, "action_unavailable")
            department = record["department"]
            if department and entry.role != department:
                raise BYOADenied(403, "outside_department_scope")
            key = self._request_key(record, request.request_id)
            if existing := service.store.execution(key):
                previous = existing["payload"]
                if (previous["token_id"] != record["token_id"]
                        or any(previous[k] != v for k, v in request.model_dump().items())):
                    raise BYOADenied(409, "request_id_conflict")
                receipt = self._public_receipt(existing)
                if receipt["error_code"] in {"game_not_paused", "quote_expired", "external_action_not_authorized"}:
                    raise BYOADenied(403 if receipt["error_code"] == "external_action_not_authorized" else 409,
                                     receipt["error_code"])
                return receipt
            window = self._action_window(record)
            if not self.execution_granted(country, action) or action not in service.execution_config(country)["allowed_actions"]:
                raise BYOADenied(403, "action_not_authorized")
            row = self._native_actions(record).get(action)
            if not row or ("controller_country_id" in record and action not in MANAGED_ACTIONS):
                raise BYOADenied(403, "action_unavailable")
            quote = service.store.get("byoa_quotes", record["token_id"] + "/" + request.instance_id)
            if not quote or quote["window"] != window:
                raise BYOADenied(409, "quote_expired")
            try:
                scope, offered, fingerprint, ledger = self._offer(
                    {**record, "department": department}, row["application_id"], request.instance_id)
            except (ValueError, KeyError, FileNotFoundError):
                raise BYOADenied(409, "quote_expired") from None
            if offered.action_type != action or scope.key != quote["scope_key"] or fingerprint != quote["fingerprint"]:
                raise BYOADenied(409, "quote_expired")
            submission = SubmissionRequest(intent_id=key, idempotency_key=key,
                session_id=record["session_id"], country_id=str(country), application_id=row["application_id"],
                role=entry.role, plan_id="", node_id="", action_type=action,
                arguments={"instance_id": request.instance_id})
            payload = {**request.model_dump(), "token_id": record["token_id"], "native_id": offered.request_id,
                       "galaxy_uuid": record["galaxy_uuid"],
                       "ledger": str(ledger), "execution_scope": scope.model_dump(mode="json"),
                       "quote_fingerprint": fingerprint, "game_date": window["game_date"]}
            service.store.claim_execution(key, record["session_id"], country, payload)
            current = CURRENT_TURN.set(service.automatic_turn.external_permit)
            try:
                accepted = service.submit(submission, execution_scope=scope)
                result = {"outcome_tier": accepted.evidence.get("outcome_tier", "indeterminate")}
                if accepted.error in {"game_not_paused", "quote_expired"}:
                    result["error_code"] = accepted.error
                elif result["outcome_tier"] == "rejected_before_post":
                    result["error_code"] = "native_action_rejected"
            except SessionWriteDenied as error:
                reason = str(error)
                result = {"outcome_tier": "rejected_before_post",
                          "error_code": "game_not_paused" if reason == "game_not_paused"
                          else "external_action_not_authorized"}
            except (OSError, RuntimeError, ValueError):
                result = {"outcome_tier": "indeterminate", "error_code": "native_result_unknown"}
            finally:
                CURRENT_TURN.reset(current)
            service.store.finish_execution(key, result, result["outcome_tier"])
            if result.get("error_code") in {"game_not_paused", "quote_expired", "external_action_not_authorized"}:
                raise BYOADenied(403 if result["error_code"] == "external_action_not_authorized" else 409,
                                 result["error_code"])
            finished = service.store.execution(key)
            receipt = self._public_receipt(finished)
            self._receipt_event(finished, receipt["state"])
            return receipt
