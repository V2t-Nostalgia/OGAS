"""Desktop game-date pacing using the existing department decision window."""
from __future__ import annotations

from concurrent.futures import TimeoutError
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import os
import threading
import time
import uuid
from typing import Callable

from iag.harness.calendar import GameDate
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError, classify_pause_source
from . import campaign_binding
from .automatic_planning import (
    PlanningBatch, REJECTION_REVIEW_DAYS, affordable_construction, observable_slots,
    rejection_facts, target_key, transitions,
)
from .automatic_research import ResearchSampleTrace, read_research_sample, refill_forecast, research_samples
from .native_composition import DESKTOP_ROLES
from .player_opportunities import ACTIONS as PLAYER_ACTIONS, PlayerOpportunities, saved_evidence
from .session_policy import SessionWriteDenied


DEFAULTS = {"enabled": False, "pause_on_submit": False, "minimum_game_days": 30, "timeout_seconds": 60, "planning_timeout_seconds": 240,
            "research_lookahead_game_days": 90, "opportunity_backoff_months": 6, "opportunity_refreshes_per_year": 8}
RESEARCH_POLL_SECONDS = 2
OPEN_PHASES = {"requesting", "deciding", "submitting", "resuming"}
CURRENT_TURN: ContextVar[DecisionWindow | None] = ContextVar("automatic_turn", default=None)


@dataclass
class DecisionWindow:
    deadline: float
    stopped: threading.Event
    pause_state: Callable[[], dict]
    batches: dict
    record_rejection: Callable
    rejected_targets: dict
    refill_results: dict
    submitted: int = 0
    discarded: int = 0
    player_pause: bool = False
    submitted_during_player_pause: int = 0

    def note_post(self, state):
        self.submitted += 1
        if state.get("paused_by") == "other":
            self.player_pause = True
            self.submitted_during_player_pause += 1

    def open(self):
        return not self.stopped.is_set() and time.monotonic() < self.deadline


def pause_control(endpoint, session, operation):
    """Adapt the public Native client to the decision window's result tuple."""
    client = NativeRuntimeClient(endpoint, timeout_seconds=12 if operation in {"pause", "resume"} else 3)
    request_id = "auto-pause-" + uuid.uuid4().hex
    selector = {key: session[key] for key in ("country_id", "world_identity", "instance_id", "token")} if session else {}
    if operation == "status":
        return "confirmed", "", client.pause_control_status(request_id=request_id, **selector)
    response = client.pause_control(request_id=request_id, operation=operation, **selector)
    state = {}
    if response.outcome.value == "confirmed":
        state = json.loads(response.target_echo)
        if not isinstance(state, dict) or state.get("schema") != "ogas.pause_control.v1":
            raise NativeRuntimeError("Invalid pause control status")
    return response.outcome.value, response.detail, state


def _owns_pause(state):
    return (state.get("paused") is True and state.get("paused_by") == "ogas"
            and state.get("ogas_pause_owned") is True)


def save_guard(pause, date, cause=None):
    """An unresolved scoped read holds admission. Old runtimes use the calendar."""
    if "save_in_progress" in pause:
        saving = pause["save_in_progress"]
        return {"source": "runtime", "save_in_progress": saving, "waiting": saving is not False}
    waiting = (GameDate.parse(date).day == 1 and pause.get("paused") is True
               and pause.get("paused_by") == "other" and (cause or {}).get("source") != "event_popup")
    return {"source": "month_boundary", "save_in_progress": None, "waiting": waiting}


def saving_or_month_boundary(pause, date, cause=None):
    return save_guard(pause, date, cause)["waiting"]


def binding_identity(endpoint, session):
    legacy = endpoint, session["pid"], session["start_ticks"], session["world_identity"], session["instance_id"], session["token"]
    return legacy + tuple(session["decision_actor_identity"]) if "decision_actor_identity" in session else legacy


class AutomaticTurn:
    def __init__(self, service, *, enabled=False, transport=pause_control):
        self.service = service
        self.available = enabled
        self.transport = transport
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.idle = threading.Event()
        self.idle.set()
        self.grant = None
        self.permission_issue = None
        self.submission_release = None
        self.active = None
        self.external_permit = None
        self.worker = None
        self.batch = None
        self.draining_reviews = ()
        self.external_pause = None
        self.pause_sample = None
        self.save_sample = None
        self.held_window = None
        self.probed_adapter = None
        self.saved_slots = None
        self.opportunities = PlayerOpportunities()
        self.triggered = None
        self.waiting_for_pause = None
        self.research_scope = None
        self.research_read_at = None
        self.research_sample_valid = False
        self.research_observed = None
        self.research_save = None
        self.previous_research_save = None
        self.refills = {}
        self.research_attempts = {}
        self.research_pending = set()
        self.research_discarded = {}
        self.research_trace = ResearchSampleTrace()

    def scope(self, country):
        service = self.service
        folder = campaign_binding.bound_campaign_dir(service.settings())
        galaxy = service._observed_galaxy_uuid()
        if folder and galaxy and country is not None:
            return hashlib.sha256(json.dumps([os.path.normcase(str(folder.resolve())), galaxy, country]).encode()).hexdigest()
        return None

    def measure(self, key):
        return self.service.store.get("automatic_turn", key, {}) if key else {}

    def settings(self, key):
        return {**DEFAULTS, **(self.service.store.get("automatic_turn_settings", key, {}) if key else {})}

    def capability(self):
        edition = self.service._selected_edition()
        if edition is None:
            return {"supported": False, "reason": "adapter_required"}
        if edition["game_version"] == "4.5.4":
            return {"supported": False, "reason": "adapter_without_pause_control"}
        launch = self.service._session_launch or {}
        process = launch.get("process") or {}
        identity = (launch.get("pipe"), process.get("pid"), process.get("process_creation_time"))
        if self.probed_adapter == identity:
            return {"supported": True, "reason": None}
        return {"supported": False, "reason": "pause_control_status_unconfirmed"}

    def status(self, country, *, paused=None):
        key = self.scope(country)
        row = self.measure(key).get("window")
        if row and row["phase"] in OPEN_PHASES and (self.active is None or self.active != row["window_id"]):
            row = {**row, "phase": "interrupted", "reason": "previous_ogas_pause_unresolved"}
        if not self.available and row is None:
            return None
        prefs = self.settings(key)
        issue = self.permission_issue[1] if self.permission_issue and self.permission_issue[0] == key else None
        if self.available and (prefs["enabled"] or prefs["pause_on_submit"]):
            if self.service.gate.status().sticky_locked:
                issue = "multiplayer_locked"
            elif self.service._windows_native_session is None:
                issue = "session_control_requires_bound_session"
        external = self.external_pause
        current_external = (external[2] if paused is True and prefs["enabled"] and issue is None
                            and external and external[:2] == (key, self.service.session_id) else None)
        sample = self.save_sample
        session = self.service._windows_native_session or {}
        current_save = (sample[1] if prefs["enabled"] and issue is None and sample
                        and sample[0] == (key, self.service.session_id, session.get("token")) else None)
        return {"supported": self.available, "campaign_id": key, **prefs, "window": row,
                "capability": self.capability(), "permission_issue": issue,
                "external_pause": current_external,
                "save_guard": current_save,
                "research_sampling": self.research_trace.view(),
                "waiting_for_pause": self.waiting_for_pause[1] if (
                    self.waiting_for_pause and self.waiting_for_pause[0] == key and prefs["enabled"]) else 0,
                "planning": any(batch and batch.key == key and any(not future.done() for future in batch.futures)
                                for batch in (self.batch, *tuple(self.refills.values())))}

    def configure(self, payload):
        if self.service._autonomy_revocation_reason():
            raise SessionWriteDenied("multiplayer_locked")
        if not self.available or not self.service._desktop_native:
            raise SessionWriteDenied("automatic_pause_unavailable")
        player = self.service.bridge.require_player()
        country = payload["country_id"]
        self.service.require_scope(payload["session_id"], country)
        if country != player and (not self.service.empire_enabled(country)
                                  or not self.service._managed_actor_ready(country)):
            raise SessionWriteDenied("managed_empire_control_unavailable")
        key = self.scope(country)
        if (not key or payload["campaign_id"] != key or payload["session_id"] != self.service.session_id
                or type(payload["country_id"]) is not int or payload["country_id"] != country):
            raise SessionWriteDenied("campaign_identity_required")
        update = {k: v for k, v in payload.items() if k in DEFAULTS}
        if (any(type(update[k]) is not bool for k in ("enabled", "pause_on_submit") if k in update)
                or any(type(update[k]) is not int or not bounds[0] <= update[k] <= bounds[1]
                       for k, bounds in {"minimum_game_days": (1, 360), "timeout_seconds": (15, 3600),
                                         "planning_timeout_seconds": (30, 7200),
                                         "research_lookahead_game_days": (1, 360),
                                         "opportunity_backoff_months": (1, 120),
                                         "opportunity_refreshes_per_year": (0, 12)}.items()
                       if k in update)):
            raise ValueError("Invalid automatic pause setting.")
        enabling = update.get("enabled") or update.get("pause_on_submit")
        if enabling and self.service.gate.status().sticky_locked:
            raise SessionWriteDenied("multiplayer_locked")
        if enabling and self.capability()["reason"] == "adapter_without_pause_control":
            raise SessionWriteDenied("adapter_without_pause_control")
        with self.lock:
            self.service.store.put("automatic_turn_settings", key, {**self.settings(key), **update})
        if "enabled" in update or "pause_on_submit" in update:
            self.sync_permission()
        return self.status(country)

    def context(self, country, *, operator=False, read_only=False):
        """Bind control to the current campaign and actor."""
        service = self.service
        session = service._windows_native_session
        launch = service._session_launch or {}
        process = launch.get("process") or {}
        if ((not self.available and not operator) or not service._desktop_native or service.read_only_planning or not session
                or self.capability()["reason"] == "adapter_without_pause_control"
                or (session["pid"], session["start_ticks"]) != (process.get("pid"), process.get("process_creation_time"))):
            return None
        if not (operator and read_only) and (service.gate.process_revocation() or service._autonomy_revocation_reason()):
            return None
        service._refresh_campaign_binding(refresh_runtime=True)
        binding = service._campaign_binding
        if (binding["state"] != campaign_binding.BOUND or binding["source"] != campaign_binding.SOURCE_RUNTIME
                or (service._campaign_runtime_cache[2] or {}).get("player_country_id") != session["country_id"]
                or not service._desktop_player_matches(session["country_id"])):
            return None
        guard = service._require_own_runtime()
        service.gate.observe_native_guard(guard)
        if (service.gate.status().sticky_locked or guard.get("write_allowed") is not True
                or guard.get("live_player_country_id", session["country_id"]) != session["country_id"]):
            return None
        if country != session["country_id"]:
            if not service.empire_enabled(country) or not service._managed_actor_ready(country):
                return None
            try:
                actor, _ = service._managed_controller().bind(country)
            except (OSError, ValueError, RuntimeError):
                return None
            scope = actor["execution_scope"]
            session = {**session, "decision_actor_identity": [country, scope["world_generation"], scope["claim_sequence"]]}
        return launch["pipe"], session

    def _record(self, key, row, *, publish=False):
        self.service.store.put("automatic_turn", key, {**self.measure(key), "window": row})
        if publish:
            self.service.store.event(row["session_id"], row["country_id"], "automatic_turn", row)

    def _sync_permission(self, key, endpoint, session, enabled):
        grant = (key, endpoint, session["token"])
        try:
            outcome, reason, state = self.transport(endpoint, session, "status")
            if outcome == "confirmed":
                self.probed_adapter = (endpoint, session["pid"], session["start_ticks"])
            if outcome == "confirmed" and enabled and (self.grant != grant or state.get("permitted") is not True):
                outcome, reason, state = self.transport(endpoint, session, "grant")
                if outcome == "confirmed":
                    outcome, reason, state = self.transport(endpoint, session, "status")
            elif outcome == "confirmed" and not enabled and state.get("permitted") is True:
                outcome, reason, state = self.transport(endpoint, session, "revoke")
        except (OSError, ValueError, RuntimeError):
            outcome, reason, state = "rejected", "pause_permission_transport_unconfirmed", {}
        if outcome == "confirmed" and state.get("permitted") is enabled:
            self.grant = grant if enabled else None
            self.permission_issue = None
            return state
        self.permission_issue = (key, reason or "pause_control_not_permitted")
        return None

    def enabled_managed_countries(self):
        return tuple(sorted(int(country) for country, row in self.service.store.items(
            "managed_empires/" + self.service.session_id).items()
            if row.get("desired") and row.get("state") == "active"
            and self.service.empire_enabled(int(country))
            and self.settings(self.scope(int(country)))["enabled"]
            and self.service._managed_actor_ready(int(country))))

    def _managed_pending(self, country):
        """Read pending identities, never choose an option or evaluate a model policy."""
        from iag.stellaris.execution.windows_managed_pending import PendingRoute
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
        service = self.service
        context, _ = service._managed_controller().bind(country, read_only=True)
        client = service.executor.native_client()
        fields = {key: context[key] for key in ("country_id", "world_identity", "instance_id", "token")}
        events = client.player_events(request_id="automatic-inbox-" + uuid.uuid4().hex, **fields)
        ids, roles = set(), set()
        grants = set(service.execution_config(country)["allowed_actions"])
        if "select_event_option" in grants:
            event_ids = {row["open_event_id"] for row in events.get("events", ())}
            ids.update("event/" + str(value) for value in event_ids)
            if event_ids:
                roles.update(service._desktop_role_names(country, {"select_event_option"}))
        route = PendingRoute(client, context)
        for action in ("respond_to_diplomatic_action", "vote_on_diplomatic_action", "cast_galactic_vote"):
            if action not in grants:
                continue
            state = route.enumerate(PRODUCT_ACTIONS[action].operation)
            if action == "respond_to_diplomatic_action":
                pending = [str(row.pending_action_id) for row in state.actions]
            elif action == "vote_on_diplomatic_action":
                pending = [str(row.pending_action_id) for row in state.votes if row.is_federation_vote]
            else:
                pending = [str(state.voting_resolution.resolution_id)] if state.is_member and state.voting_resolution else []
            ids.update(action + "/" + value for value in pending)
            if pending:
                roles.add("diplomacy")
        return ids, roles

    def _managed_trigger(self, country):
        service = self.service
        measured = self.measure(self.scope(country))
        path = service.observations.original
        date = GameDate.parse(service.observations.game_date)
        month = f"{date.year:04}.{date.month:02}"
        monthly = bool(path and path.name.lower().startswith("autosave") and
                       measured.get("managed_review_month") != month)
        pending, roles = self._managed_pending(country)
        new_pending = pending - set(measured.get("managed_pending_seen", ()))
        return monthly, new_pending, pending, roles

    def _player_pending_trigger(self, country, key, session, pause):
        from iag.stellaris.execution.event_product import classify_event
        from iag.stellaris.execution.managed_pending_product import descriptions, pending_candidates
        from iag.stellaris.execution.windows_managed_pending import PendingRoute
        from .player_event_windows import granted_categories

        service = self.service
        grants = set(service.execution_config(country)["allowed_actions"])
        ids, roles = set(), set()
        open_events = pause.get("open_events") or {}
        if "select_event_option" in grants and open_events.get("country_id") == country:
            categories = granted_categories(service, country)
            for row in open_events["events"]:
                if not row["event_key"]:
                    continue
                category = classify_event(row["event_key"])
                if category.key in categories:
                    ids.add(f'event/{open_events["epoch"]}/{row["open_event_id"]}')
                    roles.add(category.department)
        inbox = descriptions(inbox_only=True)
        pending = grants & inbox.keys()
        if pending:
            route = PendingRoute(service.executor.native_client(), session, local_player=True)
            for action in sorted(pending):
                entry = inbox[action]
                for candidate in pending_candidates(entry, route.enumerate(entry.operation)):
                    field = "resolution_id" if action == "cast_galactic_vote" else "pending_action_id"
                    ids.add(f"{action}/{candidate[field]}")
                    roles.add(entry.role)
        history = self.measure(key)
        seen = set(history.get("player_pending_attempted", ())) if (
            time.time() - history.get("player_pending_at", 0) < 60) else set()
        return False, ids - seen, ids, roles

    def await_write_window(self):
        """A save owns the game writer. Wait outside the command queue."""
        from iag.core.tool_timing import cancelled, phase
        from .session_policy import SessionWriteDenied

        session = self.service._windows_native_session
        if not session:
            return
        scope = {key: session[key] for key in ("country_id", "world_identity", "instance_id", "token")}
        client = self.service.executor.native_client()
        with phase("save_wait"):
            waited = False
            start = time.monotonic()
            while True:
                status = client.pause_control_status(request_id="write-window-" + uuid.uuid4().hex, **scope)
                if status.get("save_in_progress", False) is False:
                    return waited
                waited = True
                if time.monotonic() - start >= 5:
                    raise SessionWriteDenied("save_in_progress")
                if cancelled.get()() or self.stopping.wait(0.08):
                    raise InterruptedError("Cancelled during save")

    @contextmanager
    def submission_pause(self, country):
        from iag.core.tool_timing import phase
        key = self.scope(country)
        context = self.context(country) if CURRENT_TURN.get() is None and self.settings(key)["pause_on_submit"] else None
        owned = False
        if context:
            state = self._sync_permission(key, *context, True)
            if state and not state["paused"]:
                with phase("pause"):
                    _, _, state = self.transport(*context, "pause")
                owned = _owns_pause(state)
        try:
            yield
        finally:
            if owned:
                with phase("resume"):
                    self.submission_release = (key, *context, country)
                    self.release_submission()

    def release_submission(self):
        """The owner keeps its release request across an overlapping game save."""
        pending = self.submission_release
        if pending is None:
            return
        with self.service.native_ports.lock:
            if self.submission_release is not pending:
                return
            status, reason, external = self._resume(*pending)
            if status == "resumed" or external or reason in ("game_already_running", "pause_session_changed"):
                self.submission_release = None
            else:
                self.service.store.event(self.service.session_id, pending[-1], "submission_resume_pending",
                                         {"reason":reason})

    def sync_permission(self):
        """Apply the campaign preference after binding or a player setting change."""
        if not self.available or self.stopping.is_set():
            return
        country = self.service.bridge.player_country_id()
        key = self.scope(country)
        with self.lock:
            enabled = self.settings(key)["pause_on_submit"]
            # Keep the permit until the active window has released any pause it owns.
            if key and self.active is None:
                context = self.context(country)
                if context is not None:
                    self._sync_permission(key, *context, enabled)

    def _observe_save_guard(self, key, session, country, pause, date, cause):
        state = save_guard(pause, date, cause)
        marker = ((key, self.service.session_id, session["token"]), state)
        if self.save_sample != marker:
            self.save_sample = marker
            self.service.store.event(self.service.session_id, country, "automatic_save_guard",
                                     {**state, "game_date": str(date)})
        return state["waiting"]

    def _external_pause_event(self, key, country, pause, waiting, date, cause):
        if pause.get("paused") is not True or pause.get("paused_by") != "other":
            self.external_pause = None
            self.held_window = None
            return
        payload = {"game_date": str(date),
                   "waiting": waiting, "cause": {"kind": cause["source"], "event_key": cause.get("event_key")}}
        marker = (key, self.service.session_id, payload)
        if self.external_pause == marker:
            return
        self.external_pause = marker
        self.service.store.event(self.service.session_id, country, "automatic_external_pause", payload)

    def _observe_triggers(self, key, visible):
        identity = (key, visible["timeline"], self.service.session_id)
        if self.saved_slots and self.saved_slots[:4] == (*identity, visible["snapshot_id"]):
            return
        current = observable_slots(visible)
        choices = {area: tuple(sorted(slot.get("legal_candidate_ids") or ()))
                   for area, slot in visible["domains"].get("research", {}).get("fields", {}).items()}
        if self.saved_slots is None or self.saved_slots[:3] != identity:
            self.opportunities = PlayerOpportunities()
            self.triggered = {action: set() for action in current}
        else:
            for area, options in choices.items():
                if current["start_research"][area] == "empty" and options and options != self.saved_slots[5].get(area):
                    self.triggered["start_research"].add(area)
            for action, ids in transitions(self.saved_slots[4], current).items():
                self.triggered[action].update(ids)
        self.triggered["start_research"].intersection_update(
            area for area, status in current["start_research"].items() if status == "empty")
        self.triggered["build_building"].intersection_update(
            colony for colony, depth in current["build_building"].items() if depth == 0)
        self.triggered["move_fleet"].intersection_update(
            fleet for fleet, state in current["move_fleet"].items() if state[0])
        self.saved_slots = (*identity, visible["snapshot_id"], current, choices)

    def _observe_opportunities(self, country, grants):
        scope = self.saved_slots[3], frozenset(grants & PLAYER_ACTIONS)
        if self.opportunities.snapshot == scope:
            return
        evidence = {}
        if scope[1]:
            saved = self.service._windows_department_snapshot(country)
            if saved is None or saved.visible["snapshot_id"] != scope[0]:
                # A binding or rule package may become ready on the same save.
                self.opportunities.snapshot = None
                return
            evidence = saved_evidence(saved, self.service.rules(), country, saved.visible, scope[1])
        self.opportunities.observe(scope, evidence)

    def _rejections(self, key, visible, date, rules):
        rows = self.service.store.get("automatic_rejections", key, {})
        return {identity: row for identity, row in rows.items()
                if row["session_id"] == self.service.session_id and row["timeline"] == visible["timeline"]
                and 0 <= GameDate.parse(row["game_date"]).days_until(date) < REJECTION_REVIEW_DAYS
                and row["conditions"] == rejection_facts(visible, row["action_type"], row["target"], rules)}

    def _record_rejection(self, batch, action, target, date, reason):
        visible = self.service.visible(batch.country)
        row = {"action_type": action, "target": target, "game_date": date, "reason": reason,
               "session_id": batch.session_id, "timeline": visible["timeline"],
               "conditions": rejection_facts(visible, action, target, batch.rules)}
        identity = target_key(action, target)
        rows = self._rejections(batch.key, visible, GameDate.parse(date), batch.rules)
        rows[identity] = row
        batch.rejections[identity] = row
        self.opportunities.reviewed.pop((action, identity), None)
        self.service.store.put("automatic_rejections", batch.key, rows)
        self.service.store.event(batch.session_id, batch.country, "automatic_game_rejection", row)

    def _record_planning(self, batch, phase, date):
        self.service.store.event(batch.session_id, batch.country, "automatic_planning", {
            "batch_id": batch.id, "phase": phase, "game_date": str(date),
            **({"observation_date": batch.observation.get("game_date"),
                "snapshot_id": batch.observation.get("snapshot_id")} if batch.observation else {}),
            **({"supersedes": batch.supersedes} if batch.supersedes else {}),
            "trigger": ("research_lookahead" if batch.refill_for and batch.refill_for[1] else
                        "live_research_empty" if batch.refill_for else
                        "annual" if batch.trigger_actions is None else "observed_state_change"),
            "targets": {action: sorted(targets) for action, targets in batch.triggers.items()},
        })

    def _retire_batch(self):
        if self.batch is not None:
            self.batch.stopped.set()
            self.batch = None

    def _reset_research(self, scope=None):
        for batch in self.refills.values():
            batch.stopped.set()
        self.refills.clear()
        self.research_pending.clear()
        self.research_attempts.clear()
        self.research_discarded.clear()
        self.research_scope = scope
        self.research_read_at = self.research_observed = None
        self.research_sample_valid = False
        self.research_save = self.previous_research_save = None

    def note_research_skip(self, reason, *, consumed=False):
        self.research_trace.record(sent=False, outcome="skipped", reason=reason,
                                   elapsed_seconds=0, published=False,
                                   consumed_by="automatic_turn" if consumed else None)

    def _research_tick(self, key, country, endpoint, session, date, prefs, *, run_models):
        from iag.harness.contracts import AgentRole

        service = self.service
        scope = (key, service.session_id, service.observations.timeline, binding_identity(endpoint, session))
        if "start_research" not in service.execution_config(country)["allowed_actions"]:
            self.note_research_skip("research_grant_absent")
            if self.research_scope is not None:
                self._reset_research()
            return ()
        if self.research_scope != scope:
            self._reset_research(scope)
        now = time.monotonic()
        if self.research_read_at is None or now - self.research_read_at >= RESEARCH_POLL_SECONDS:
            self.research_read_at = now
            live, sample = read_research_sample(service.executor.native_client(), session)
            self.research_sample_valid = live is not None
            if live is not None:
                observed = time.time()
                previous = self.research_observed
                self.research_observed = (live, date, observed)
                if previous is not None:
                    for area, queue in live.items():
                        if not queue and previous[0][area]:
                            self.research_pending.add(area)
                            service.store.event(service.session_id, country, "automatic_research_empty", {
                                "area": area, "previous_queue": list(previous[0][area]),
                                "game_date": str(date), "previous_game_date": str(previous[1]),
                                "observed_unix": observed, "previous_unix": previous[2],
                            })
                        elif queue and queue != previous[0][area]:
                            self.research_pending.discard(area)
                            self.research_attempts.pop(area, None)
                            self.research_discarded.pop(area, None)
                            batch = self.refills.pop(area, None)
                            if batch is not None:
                                batch.stopped.set()
            self.research_trace.record(
                **sample, game_date=str(date), published=self.research_sample_valid,
                consumed_by="automatic_turn" if self.research_sample_valid else None,
                slots=live,
            )
            if live is None:
                # A failed sample cannot admit a parked decision. Retry at the next poll.
                return ()
        elif not self.research_sample_valid:
            self.note_research_skip("interval_after_unsuccessful_sample")
            return ()
        else:
            self.note_research_skip("interval_reusing_sample", consumed=True)
            live = self.research_observed[0]
        for area in self.triggered["start_research"].intersection(live):
            if not live[area] and area not in self.refills:
                self.research_pending.add(area)
                self.research_attempts.pop(area, None)
        self.triggered["start_research"].difference_update(live)

        for area, batch in tuple(self.refills.items()):
            if not batch.plans and (not batch.open() or all(future.done() for future in batch.futures)):
                batch.stopped.set()
                del self.refills[area]
        if run_models:
            snapshot = service.observations.snapshot.identity.sha256
            if self.research_save is None or snapshot != self.research_save[0]:
                visible = service.visible(country)
                if self.research_save is not None:
                    self.previous_research_save = self.research_save[1:3]
                self.research_save = (snapshot, GameDate.parse(visible["game_date"]), research_samples(visible), visible)
            _, _, samples, visible = self.research_save
            rules = service.rules()
            if rules is not None:
                for area, queue in live.items():
                    if area in self.refills or len(queue) > 1 or (queue and queue[0] is None):
                        continue
                    predecessor = queue[0] if queue else None
                    if area in self.research_attempts and self.research_attempts[area] == predecessor:
                        continue
                    if predecessor is None:
                        if area not in self.research_pending:
                            continue
                    else:
                        if area not in samples or samples[area][0] != predecessor:
                            continue
                        eta = refill_forecast(rules, visible, samples, self.previous_research_save, area, date)
                        if eta is None or eta > prefs["research_lookahead_game_days"]:
                            continue
                    batch = PlanningBatch(uuid.uuid4().hex, key, service.session_id, country, visible, rules,
                                          now + prefs["planning_timeout_seconds"], scope[-1], (),
                                          rejections=self._rejections(key, visible, date, rules),
                                          trigger_actions=frozenset({"start_research"}),
                                          triggers={"start_research": {area}}, refill_for=(area, predecessor),
                                          discarded_research=self.research_discarded.get(area))
                    self.refills[area] = batch
                    self.research_attempts[area] = predecessor
                    self.research_pending.discard(area)
                    self._record_planning(batch, "started", date)
                    service._start_automatic_reviews(batch, {AgentRole.ECONOMY})
        return tuple(batch for area, batch in self.refills.items() if not live[area] and batch.plans)

    def step(self, *, run_models):
        service = self.service
        if not self.available or not service._desktop_native or self.stopping.is_set():
            return None
        country = service.bridge.player_country_id()
        managed_trigger = None
        for actor in self.enabled_managed_countries():
            if self.context(actor) is None:
                continue
            trigger = self._managed_trigger(actor)
            if trigger[0] or trigger[1]:
                country, managed_trigger = actor, trigger
                break
        key = self.scope(country)
        if not key:
            self.save_sample = None
            self._retire_batch()
            self._reset_research()
            return None
        prefs = self.settings(key)
        if not prefs["enabled"]:
            self.save_sample = None
            self._retire_batch()
            self._reset_research()
            return None
        context = self.context(country)
        if context is None or not service.settings().get("autonomy_enabled"):
            self.save_sample = None
            self.note_research_skip("bound_context_unavailable" if context is None else "autonomy_disabled")
            self._retire_batch()
            self._reset_research()
            return None
        endpoint, session = context
        pause = self._sync_permission(key, endpoint, session, prefs["pause_on_submit"])
        if pause is None:
            self.save_sample = None
            self.note_research_skip(self.permission_issue[1])
            return {"state": "automatic_pause_unavailable", "reason": self.permission_issue[1], "jobs": []}
        if self.worker is not None and not self.worker.done():
            self.note_research_skip("submission_worker_draining")
            return {"state": "automatic_turn_draining", "jobs": []}

        date = GameDate.parse(pause.get("game_date") or service._campaign_runtime_cache[2]["date"])
        sample_key = key, session["token"]
        previous = self.pause_sample
        cause = {"source": "unknown"}
        if previous and previous[0] == sample_key:
            prior, prior_cause = previous[1:]
            cause = (prior_cause if prior.get("paused") is True and prior.get("paused_by") == "other"
                     and pause.get("paused") is True and pause.get("paused_by") == "other"
                     and prior.get("game_date") == pause.get("game_date") else classify_pause_source(prior, pause))
        self.pause_sample = sample_key, pause, cause
        if self._observe_save_guard(key, session, country, pause, date, cause):
            self.external_pause = None
            self.held_window = None
            self.note_research_skip("waiting_for_save_state")
            return {"state": "automatic_waiting_for_save", "jobs": []}
        if managed_trigger is not None:
            return self._pending_step(country, key, endpoint, session, pause, date, prefs,
                                      managed_trigger, run_models=run_models)
        if (run_models and self.batch is None
                and not service.byoa.participants.owns_empire(service.session_id, country)):
            trigger = self._player_pending_trigger(country, key, session, pause)
            if trigger[1]:
                return self._pending_step(country, key, endpoint, session, pause, date, prefs,
                                          trigger, run_models=True, local_player=True)
        if self.saved_slots is None or self.saved_slots[:4] != (
                key, service.observations.timeline, service.session_id, service.observations.snapshot.identity.sha256):
            self._observe_triggers(key, service.visible(country))
        measured = self.measure(key)
        last = measured.get("window")
        if _owns_pause(pause) or (last and last["phase"] in OPEN_PHASES and
                                  pause.get("paused") is not False and pause.get("paused_by") != "other"):
            self.note_research_skip("previous_pause_unresolved")
            if last is None or last["phase"] in OPEN_PHASES | {"pause_unconfirmed"}:
                row = last or {"window_id": uuid.uuid4().hex, "session_id": service.session_id,
                               "country_id": country, "roles": [], "submitted": None,
                               "duration_seconds": None, "game_date": str(date)}
                self._record(key, {**row, "phase": "interrupted", "reason": "previous_ogas_pause_unresolved"}, publish=True)
            return {"state": "automatic_pause_interrupted", "jobs": []}
        if last and last["phase"] in OPEN_PHASES | {"interrupted"} and pause.get("paused") is False:
            self._record(key, {**last, "phase": "interrupted_running", "reason": "game_already_running"}, publish=True)

        batch = self.batch
        if batch is not None and (batch.key != key or batch.session_id != service.session_id
                                  or batch.native_identity != binding_identity(endpoint, session)
                                  or batch.observation["timeline"] != service.observations.timeline):
            self._retire_batch()
            batch = None
        ready = service._automatic_ready(batch) if batch is not None else []
        participants = service.byoa.participants
        external_control = participants.owns_empire(service.session_id, country)
        grants = set()
        if run_models and not external_control:
            config = service.execution_config(country)
            if config["execution_authorized"]:
                grants.update(config["allowed_actions"])
            # Keep the latest opportunity set even while a prior producer owns the batch.
            self._observe_opportunities(country, grants if prefs["opportunity_refreshes_per_year"] else set())
        countries = {country}
        countries.update(service.byoa.active_managed_countries())
        governors = [row for actor in sorted(countries)
                     if (row := participants.governor(service.session_id, actor))]
        refills = () if external_control else self._research_tick(
            key, country, endpoint, session, date, prefs, run_models=run_models and pause.get("paused") is False)
        waiting = len(ready) + len(refills)
        self._external_pause_event(key, country, pause, waiting, date, cause)
        self.waiting_for_pause = (key, waiting) if pause.get("paused") is False else None
        previous_ids = (last or {}).get("governor_registration_ids", [(last or {}).get("governor_registration_id")])
        admitted_governors = [row for row in governors if not last or pause.get("paused") is False
            or self.held_window != (key, binding_identity(endpoint, session))
            or row["registration_id"] not in previous_ids]
        if waiting or admitted_governors:
            active = (batch if batch is not None else refills[0] if refills else
                      PlanningBatch(uuid.uuid4().hex, key, service.session_id, country, {}, None,
                                    time.monotonic(), binding_identity(endpoint, session), ()))
            if pause.get("paused") is True and pause.get("paused_by") == "other":
                return self._window(active, endpoint, session, prefs, date, ready, player_pause=True,
                                    refills=refills, governors=admitted_governors)
            if pause.get("paused") is False and (not prefs["pause_on_submit"] or date.day != 1):
                previous_pause = measured.get("pause_date")
                elapsed = GameDate.parse(previous_pause).days_until(date) if previous_pause else None
                if elapsed is None or elapsed >= prefs["minimum_game_days"]:
                    return self._window(active, endpoint, session, prefs, date, ready, player_pause=False,
                                        refills=refills, governors=admitted_governors)
        replacing = None
        self.draining_reviews = tuple(f for f in self.draining_reviews if not f.done())
        month = GameDate.parse(service.observations.game_date).month_index
        if batch is not None:
            busy = any(not future.done() for future in batch.futures)
            if busy and not batch.open() and not batch.stopped.is_set():
                batch.stopped.set()
                self._record_planning(batch, "deadline", date)
            if busy and not waiting and (run_models and pause.get("paused") is False and not external_control
                    and not batch.review and not self.draining_reviews
                    and GameDate.parse(batch.observation["game_date"]).month_index < month
                    and self.opportunities.can_refresh(month, prefs["opportunity_refreshes_per_year"])):
                replacing = batch
            elif busy or waiting:
                return {"state": "automatic_planning", "ready": waiting, "jobs": []}
        if batch is not None and replacing is None:
            # A producer may publish its final READY between the first queue read and done().
            if final_ready := service._automatic_ready(batch):
                return {"state": "automatic_planning", "ready": len(final_ready), "jobs": []}
            for future in batch.futures:
                if error := future.exception():
                    service.store.event(batch.session_id, batch.country, "automatic_review", {
                        "batch_id": batch.id, "game_date": str(date), "errors": [str(error)],
                    })
            complete = batch.open()
            if not complete:
                self.opportunities.expired(batch)
            self._record_planning(batch, "completed" if complete else "deadline_complete", date)
            self._retire_batch()

        if pause.get("paused") is True:
            return {"state": "automatic_external_pause", "jobs": []}
        if external_control:
            return {"state": "external_governor_waiting", "jobs": []}
        if not run_models:
            return None
        previous = measured.get("review_date")
        reviewed = set(measured.get("review_roles", ("economy", "military"))) if (
            previous and GameDate.parse(previous).year == date.year) else set()
        roles = {role for role in service._automatic_turn_roles(country) if role.value not in reviewed}
        annual = bool(roles)
        occupied = {"state": "automatic_planning", "ready": 0, "jobs": []} if replacing else None
        if any(job["session_id"] == service.session_id and job["country_id"] == country
               and job["state"] in {"queued", "running"} for job in list(service.jobs.values())):
            return occupied
        opportunities = self.opportunities
        fresh = opportunities.due(month, prefs["opportunity_backoff_months"],
                                  prefs["opportunity_refreshes_per_year"], changed_only=replacing is not None)
        if replacing is not None and not fresh and not any(self.triggered.values()):
            return {"state": "automatic_planning", "ready": 0, "jobs": []}
        if not annual and not any(self.triggered.values()) and not fresh:
            return None
        visible = service.visible(country)
        rules = service.rules()
        rejections = self._rejections(key, visible, date, rules)
        triggered = {}
        if not annual or replacing is not None:
            from iag.harness.contracts import AgentRole

            triggered = {action: set(ids) for action, ids in self.triggered.items() if ids and action in grants}
            if "build_building" in triggered:
                triggered["build_building"] = affordable_construction(
                    service._windows_department_snapshot(country), rules, visible, country, triggered["build_building"])
            for action, ids in fresh.items():
                triggered.setdefault(action, set()).update(ids.difference(rejections))
            triggered = {action: ids for action, ids in triggered.items() if ids}
            if replacing is not None and not triggered:
                return {"state": "automatic_planning", "ready": 0, "jobs": []}
            if not annual:
                roles = {AgentRole(DESKTOP_ROLES[action]) for action in triggered}
        if not roles:
            return occupied
        saved_candidates = None
        if not annual and triggered.keys() & PLAYER_ACTIONS:
            saved_candidates = service._windows_department_snapshot(country)
            if saved_candidates is None or saved_candidates.visible["snapshot_id"] != visible["snapshot_id"]:
                return occupied
        fleet_routes = (service._windows_fleet_observation(country) or {}).get("profiles", {}).get("systems", ())
        if replacing is not None:
            # Both partial READY publication and final plan persistence hold this same lock and
            # check batch.open() inside it. An already published READY has first claim on the next pause.
            with service.harness(country)._state_lock:
                if final_ready := service._automatic_ready(replacing):
                    return {"state": "automatic_planning", "ready": len(final_ready), "jobs": []}
                if any(t.depends_on or t.due not in (None, "immediate", replacing.observation["game_date"])
                       for plan in replacing.plans.values() for t in plan.tasks):
                    return {"state": "automatic_planning", "ready": 0, "jobs": []}
                replacing.stopped.set()
                self.draining_reviews = tuple(replacing.futures)
            self._record_planning(replacing, "superseded", date)
        batch = PlanningBatch(uuid.uuid4().hex, key, service.session_id, country, visible,
                              rules, time.monotonic() + prefs["planning_timeout_seconds"],
                              binding_identity(endpoint, session), tuple(fleet_routes),
                              rejections=rejections,
                              trigger_actions=None if annual else frozenset(triggered), triggers={} if annual else triggered,
                              department_candidates=saved_candidates, supersedes=replacing.id if replacing else None)
        self.batch = batch
        if annual:
            service.store.put("automatic_turn", key, {**self.measure(key), "review_date": str(date),
                                                       "review_roles": sorted(reviewed | {role.value for role in roles})})
        reviewed_roles = {r.value for r in roles}
        for action, ids in self.triggered.items():
            if annual and action in grants and DESKTOP_ROLES[action] in reviewed_roles:
                ids.clear()
            else:
                ids.difference_update(triggered.get(action, ()))
        opportunities.admitted(month, reviewed_roles, None if annual else triggered,
                               refresh=replacing is not None or (not annual and bool(triggered.keys() & fresh.keys())),
                               batch_id=batch.id)
        self._record_planning(batch, "started", date)
        service._start_automatic_reviews(batch, roles)
        return {"state": "automatic_planning", "ready": 0, "jobs": []}

    def recover_interrupted(self, country):
        """Supervisor-only test recovery after identity/model checks; never replays a plan."""
        if not (self.service._session_launch or {}).get("test_instance"):
            raise SessionWriteDenied("managed_empire_control_unavailable")
        context = self.context(country)
        if context is None:
            raise SessionWriteDenied("campaign_identity_required")
        key = self.scope(country)
        previous = self.measure(key).get("window")
        if not previous or previous["phase"] not in OPEN_PHASES | {"interrupted"}:
            return {"recovered": False}
        endpoint, session = context
        outcome, _, current = self.transport(endpoint, session, "status")
        if outcome != "confirmed":
            raise SessionWriteDenied("pause_control_status_unconfirmed")
        if _owns_pause(current):
            phase, reason, _ = self._resume(key, endpoint, session, country)
        else:
            phase, reason = self._finish_player_pause(endpoint, session)
        self._record(key, {**previous, "phase": phase, "reason": reason,
                           "decision": "backend_interrupted_queries_only",
                           "replayed": False}, publish=True)
        return {"recovered": True, "phase": phase, "replayed": False}

    def _review_and_dispatch(self, batch, roles, permit):
        """Paused reviews share the existing Harness/PlanBook/Scheduler/Broker dispatch."""
        service = self.service
        service._start_automatic_reviews(batch, roles, permit=permit)
        attempted, reports = set(), []
        while permit.open() and not self.stopping.is_set():
            ready = [item for item in service._automatic_ready(batch) if item["schedule_key"] not in attempted]
            if ready:
                attempted.update(item["schedule_key"] for item in ready)
                reports.append(service._dispatch_automatic_review(batch, ready))
            if all(future.done() for future in batch.futures):
                errors = [str(error) for future in batch.futures if not future.cancelled()
                          and (error := future.exception()) is not None]
                errors.extend(error for report in reports for error in report.get("errors", ()))
                return {"reports": reports, "errors": errors}
            time.sleep(.05)
        return {"reports": reports, "errors": [], "limit": "decision_window_closed"}

    def _pending_step(self, country, key, endpoint, session, pause, date, prefs, trigger, *, run_models,
                      local_player=False):
        from iag.harness.contracts import AgentRole
        service = self.service
        last = self.measure(key).get("window")
        if _owns_pause(pause) or last and last["phase"] in OPEN_PHASES | {"interrupted"}:
            if last:
                self._record(key, {**last, "phase": "interrupted", "reason": "previous_ogas_pause_unresolved"}, publish=True)
            return {"state": "automatic_pause_interrupted", "jobs": []}
        if not run_models:
            return {"state": "automatic_managed_review_waiting", "jobs": []}
        monthly, new_pending, pending, pending_roles = trigger
        grants = set(service.execution_config(country)["allowed_actions"])
        allowed_roles = set(service._desktop_role_names(country, grants))
        roles = {AgentRole(role) for role in pending_roles if role in allowed_roles}
        if monthly and "economy" in allowed_roles:
            roles.add(AgentRole.ECONOMY)
        if not roles:
            scope = "player" if local_player else "managed"
            return {"state": f"automatic_{scope}_no_authorized_department", "jobs": []}
        visible = service.visible(country)
        routes = (service._windows_fleet_observation(country) or {}).get("profiles", {}).get("systems", ())
        batch = PlanningBatch(uuid.uuid4().hex, key, service.session_id, country, visible,
            service.rules(), time.monotonic() + prefs["planning_timeout_seconds"],
            binding_identity(endpoint, session), tuple(routes),
            rejections=self._rejections(key, visible, date, service.rules()),
            review={"kind": ("player_pending" if local_player else
                             "managed_monthly" if monthly else "managed_pending"),
                    "month": f"{date.year:04}.{date.month:02}", "monthly": monthly,
                    "pending_ids": sorted(pending), "new_pending_ids": sorted(new_pending),
                    "snapshot_id": visible["snapshot_id"]})
        self.batch = batch
        self._record_planning(batch, "started", date)
        return self._window(batch, endpoint, session, prefs, date, [],
                            player_pause=pause.get("paused") is True and pause.get("paused_by") == "other",
                            review_roles=roles)

    def _window(self, batch, endpoint, session, prefs, date, ready, *, player_pause, refills=(), governors=(), review_roles=()):
        self.idle.clear()
        self.waiting_for_pause = None
        row = {"phase": "requesting", "window_id": uuid.uuid4().hex, "batch_id": batch.id,
               "session_id": batch.session_id, "country_id": batch.country, "game_date": str(date),
               "roles": sorted({item["role"] for item in ready} | ({"economy"} if refills else set())), "submitted": 0,
               "discarded": 0, "player_pause": player_pause, "submitted_during_player_pause": 0,
               "duration_seconds": None, "reason": batch.review["kind"] if batch.review else "plans_ready"}
        if batch.review:
            row.update(review=batch.review, roles=sorted(role.value for role in review_roles))
        if governors:
            row["governor_registration_ids"] = [governor["registration_id"] for governor in governors]
        if player_pause and self.held_window == (batch.key, batch.native_identity):
            previous = self.measure(batch.key).get("window") or {}
            if previous.get("player_pause") and previous.get("game_date") == str(date):
                row = {**row, "window_id": previous["window_id"], "game_date": previous["game_date"],
                       "roles": sorted(set(row["roles"] + previous["roles"])),
                       "submitted": previous["submitted"], "discarded": previous["discarded"],
                       "submitted_during_player_pause": previous["submitted_during_player_pause"],
                       "duration_seconds": previous["duration_seconds"]}
                previous_ids = previous.get("governor_registration_ids")
                if previous_ids:
                    row["governor_registration_ids"] = list(dict.fromkeys(previous_ids + row.get("governor_registration_ids", [])))
        self.active = row["window_id"]
        try:
            return self._run(batch, endpoint, session, row, ready, prefs, player_pause=player_pause,
                             refills=refills, governors=governors, review_roles=review_roles)
        finally:
            self.active = None
            self.idle.set()

    def _run(self, batch, endpoint, session, row, ready, prefs, *, player_pause, refills=(), governors=(), review_roles=()):
        service = self.service
        key = batch.key
        self._record(key, row)
        owned = False
        admitted = player_pause or not prefs["pause_on_submit"]
        permit = None
        external_windows = []
        decision = "completed"
        started = time.monotonic()
        result = {}
        try:
            if not admitted:
                outcome, reason, state = self.transport(endpoint, session, "pause")
                if outcome == "pending":
                    try:
                        _, _, state = self.transport(endpoint, session, "status")
                    except (OSError, ValueError, RuntimeError):
                        state = {}
                owned = outcome in {"confirmed", "pending"} and _owns_pause(state)
                if not owned and outcome == "rejected":
                    status, _, current = self.transport(endpoint, session, "status")
                    player_pause = (status == "confirmed" and current.get("paused") is True
                                    and current.get("paused_by") == "other"
                                    and not saving_or_month_boundary(current, current.get("game_date") or row["game_date"]))
                admitted = owned or player_pause
                if not admitted:
                    row = {**row, "phase": "pause_unconfirmed" if outcome == "pending" else "pause_rejected", "reason": reason}
                    self._record(key, row, publish=True)
                    return {"state": row["phase"], "reason": reason, "jobs": []}
                if owned:
                    service.store.put("automatic_turn", key, {**self.measure(key), "pause_date": row["game_date"]})
            from .automatic_snapshot import ensure_department_snapshot
            try:
                snapshot = ensure_department_snapshot(service, batch, endpoint, session, self.transport)
            except (OSError, ValueError, RuntimeError) as error:
                decision = "snapshot_unavailable"
                row = {**row, "snapshot_capture": {"state":"failed", "reason":str(error)}}
                self._record(key, row, publish=True)
                return {"state":"automatic_snapshot_unavailable", "reason":str(error), "jobs":[]}
            row = {**row, "snapshot_capture":snapshot}
            if snapshot.get("game_date") and snapshot["game_date"] != row["game_date"]:
                row = {**row, "planned_game_date":row["game_date"], "game_date":snapshot["game_date"]}
            # Newly starting reviews pin the new saved baseline. Already
            # published plans retain their original observation/provenance and
            # obtain a fresh exact quote before Broker dispatch as before.
            if snapshot["state"] == "captured" and not batch.futures and not batch.plans and not batch.offers:
                batch.observation = service.visible(batch.country)
            row = {**row, "phase": "submitting", "player_pause": player_pause,
                   "observation_date": batch.observation.get("game_date"),
                   "decision_date": row["game_date"]}
            started = time.monotonic()
            service._desktop_window = (started, owned or player_pause)
            self._record(key, row, publish=True)
            if batch.review:
                measured = self.measure(key)
                if batch.review["kind"] == "player_pending":
                    measured = {**measured, "player_pending_attempted": batch.review["pending_ids"], "player_pending_at": time.time()}
                else:
                    measured = {**measured,
                        "managed_review_month": batch.review["month"] if batch.review["monthly"] else measured.get("managed_review_month"),
                        "managed_pending_seen": batch.review["pending_ids"]}
                service.store.put("automatic_turn", key, measured)

            def pause_state():
                if not self.settings(key)["enabled"]:
                    return {}
                outcome, _, current = self.transport(endpoint, session, "status")
                live_date = current.get("game_date") or (service._campaign_runtime_cache[2] or {}).get("date") or row["game_date"]
                cause = self.pause_sample[2] if player_pause and str(live_date) == row["game_date"] and self.pause_sample else None
                if outcome != "confirmed" or self._observe_save_guard(key, session, row["country_id"], current, live_date, cause):
                    return {}
                return current

            batches = {candidate.id: candidate for candidate in (batch, *refills)}
            permit = DecisionWindow(started + prefs["timeout_seconds"], threading.Event(), pause_state,
                                    batches, lambda source, action, target, reason: self._record_rejection(
                                        batches[source], action, target, row["game_date"], reason),
                                    {key: rejection for candidate in batches.values()
                                     for key, rejection in candidate.rejections.items()},
                                    {}, player_pause=player_pause)
            self.external_permit = permit
            participants = {governor["country_id"]: governor for governor in governors}
            for country in {batch.country, *participants}:
                live = service.byoa.live_window_key(country)
                if not live or live[0][:2] != (batch.session_id, country):
                    continue
                scope, binding = live
                sequence = service.byoa.windows.observe(
                    scope, binding, row["game_date"], source="ogas" if owned else "player",
                )
                external_windows.append((scope, sequence))
                service.byoa.participants.begin_window(participants.get(country), sequence, permit.deadline)

            def dispatch():
                handle = CURRENT_TURN.set(permit)
                try:
                    if review_roles:
                        return self._review_and_dispatch(batch, review_roles, permit)
                    if refills:
                        return service._dispatch_automatic_review(batch, ready, refills)
                    return service._dispatch_automatic_review(batch, ready)
                finally:
                    CURRENT_TURN.reset(handle)

            self.worker = service.pool.submit(dispatch)
            next_pause_check = time.monotonic()
            while True:
                remaining = permit.deadline - time.monotonic()
                if self.stopping.is_set() or not self.settings(key)["enabled"] or remaining <= 0:
                    decision = ("shutdown" if self.stopping.is_set() else
                                "disabled" if not self.settings(key)["enabled"] else "deadline")
                    break
                try:
                    result = self.worker.result(timeout=min(.1, remaining))
                except TimeoutError:
                    if not self.worker.done():
                        continue
                    result = self.worker.result()
                if service.byoa.participants.waiting():
                    if owned and time.monotonic() >= next_pause_check:
                        if pause_state().get("paused") is not True:
                            decision = "pause_lost"
                            break
                        next_pause_check = time.monotonic() + 1
                    service.byoa.participants.wait(min(.1, max(0, remaining)))
                    continue
                decision = "deadline" if time.monotonic() >= permit.deadline else (
                    "department_error" if result.get("errors") else "completed")
                break
        except Exception:
            decision = "backend_error"
            if not admitted:
                try:
                    _, _, state = self.transport(endpoint, session, "status")
                    admitted = owned = _owns_pause(state)
                except (OSError, ValueError, RuntimeError):
                    pass
                if not owned:
                    row = {**row, "phase": "pause_unconfirmed", "reason": "pause_transport_unconfirmed"}
                    self._record(key, row, publish=True)
        finally:
            with service.native_ports.lock:
                if permit is not None:
                    permit.stopped.set()
                self.external_permit = None
                service.byoa.participants.end_window(decision)
            if permit is not None:
                if self.worker is not None:
                    self.worker.cancel()
                for refill in refills:
                    if refill.id not in permit.refill_results:
                        continue
                    outcome, target, observed = permit.refill_results[refill.id]
                    area, predecessor = refill.refill_for
                    self.refills.pop(area, None)
                    refill.stopped.set()
                    self.research_pending.discard(area)
                    if outcome == "discarded" and predecessor is not None:
                        self.research_pending.add(area)
                        self.research_discarded[area] = target["technology_id"]
                    service.store.event(refill.session_id, refill.country, "automatic_research_refill", {
                        "window_id": row["window_id"], "area": area, "after": predecessor,
                        "technology": target["technology_id"], "outcome": outcome,
                        "game_date": row["game_date"], "observed_unix": observed,
                    })
            if admitted:
                external = player_pause or bool(permit and permit.player_pause)
                external_now = False
                if owned:
                    for scope, sequence in external_windows:
                        service.byoa.windows.close(scope=scope, sequence=sequence)
                    phase, reason, external_now = self._resume(key, endpoint, session, row["country_id"])
                    external |= external_now
                else:
                    phase, reason = self._finish_player_pause(endpoint, session) if external else ("completed", "")
                    if phase != "player_paused":
                        for scope, sequence in external_windows:
                            service.byoa.windows.close(scope=scope, sequence=sequence)
                self.held_window = (key, batch.native_identity) if phase == "player_paused" or external_now else None
                if decision == "deadline" and phase != "player_paused" and not external_now:
                    self._retire_batch()
                row = {**row, "phase": phase, "reason": reason, "decision": decision, "player_pause": external,
                       "submitted": row["submitted"] + (permit.submitted if permit else 0),
                       "discarded": row["discarded"] + (permit.discarded if permit else 0),
                       "submitted_during_player_pause": row["submitted_during_player_pause"] +
                           (permit.submitted_during_player_pause if permit else 0),
                       "duration_seconds": round((row["duration_seconds"] or 0) + time.monotonic() - started, 3)}
                self._record(key, row, publish=True)
                if not self.settings(key)["pause_on_submit"] and self.context(row["country_id"]) == (endpoint, session):
                    self._sync_permission(key, endpoint, session, False)
        return {"state": "automatic_turn", "window": row, "dispatch": result, "jobs": []}

    def _finish_player_pause(self, endpoint, session):
        try:
            outcome, _, current = self.transport(endpoint, session, "status")
            if outcome == "confirmed":
                if current.get("paused") is True:
                    return "player_paused", "player_owns_pause"
                if current.get("paused") is False:
                    self.service._desktop_window = (time.monotonic(), False)
                    return "not_resumed", "game_already_running"
        except (OSError, ValueError, RuntimeError):
            pass
        return "not_resumed", "pause_owner_unconfirmed"

    def _resume(self, key, endpoint, session, country):
        try:
            if self.scope(country) != key or self.context(country) != (endpoint, session):
                return "not_resumed", "pause_session_changed", False
            status, _, current = self.transport(endpoint, session, "status")
            if status != "confirmed":
                return "not_resumed", "resume_transport_unconfirmed", False
            if current.get("paused") is False:
                self.service._desktop_window = (time.monotonic(), False)
                return "not_resumed", "game_already_running", False
            if not _owns_pause(current):
                return ("player_paused", "player_owns_pause", True) if current.get("paused_by") == "other" else (
                    "not_resumed", "pause_owner_unconfirmed", False)
            outcome, reason, state = self.transport(endpoint, session, "resume")
            if outcome == "pending":
                _, _, state = self.transport(endpoint, session, "status")
            if outcome in {"confirmed", "pending"} and state.get("paused") is False:
                self.service._desktop_window = (time.monotonic(), False)
                reason = "game_resumed_by_ogas" if outcome == "confirmed" else "game_running_after_resume_request"
                return "resumed", reason, False
            _, _, current = self.transport(endpoint, session, "status")
            return "not_resumed", reason, current.get("paused_by") == "other"
        except (OSError, ValueError, RuntimeError):
            return "not_resumed", "resume_transport_unconfirmed", False

    def shutdown(self, timeout):
        self.stopping.set()
        self._retire_batch()
        with self.lock:
            idle = self.idle
        return idle.wait(timeout)
