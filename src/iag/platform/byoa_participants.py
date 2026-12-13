"""Player-declared external planners and participants in existing decision windows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from threading import Condition
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import Field

from iag.harness.calendar import DueSpec, GameDate
from iag.harness.contracts import AgentRole, PlanReference, StructuredPlan
from iag.harness.grounding import TurnGrounding
from iag.harness.legacy_governance_prompts import saved_user_instructions
from iag.harness.planner import PlanningOutcome, validate_construction_limit
from .automatic_planning import PLANNING, PlanningBatch, SavedTargets
from .byoa import BYOADenied, NAMESPACE, Payload
from .byoa_contract import REQUEST_ID
from .campaign_binding import read_save_galaxy_uuid

REGISTRATIONS = "byoa_registrations"
REVIEWS = "byoa_reviews"
REPLIES = "byoa_replies"


class Register(Payload):
    country_id: int
    token_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    department: Literal["economy", "military", "diplomacy"] | None = None


class ReviewReply(Payload):
    request_id: str = Field(pattern=REQUEST_ID)
    snapshot_id: str
    outcome: Literal["plan", "no_change"]
    plan: dict | None = None
    evidence_refs: list[PlanReference] = Field(default_factory=list, max_length=32)


@dataclass
class Review:
    offer: dict
    registration: dict
    observation: object
    targets: SavedTargets
    deadline: float
    config: object
    automatic: bool
    reply: ReviewReply | None = None
    plan: StructuredPlan | None = None


@dataclass
class DelegateOutcome:
    outcome: PlanningOutcome
    persist: object
    fail: object = None


class Participants:
    def __init__(self, service):
        self.service = service
        self.changed = Condition()
        self.reviews = {}
        self.windows = {}

    @property
    def store(self):
        return self.service.store

    def _token_live(self, token_id):
        token = self.store.get(NAMESPACE, token_id)
        return (token and token["revoked_at"] is None
                and datetime.fromisoformat(token["expires_at"]) > datetime.now(UTC))

    @staticmethod
    def _key(session, country, department):
        return json.dumps([session, int(country), department])

    def _registration(self, session, country, department=None):
        return self.store.get(REGISTRATIONS, self._key(session, country, department))

    def manage(self, method, registration_id, body):
        with self.changed:
            if method == "GET" and registration_id is None:
                return {"registrations": [self._registration_view(row) for row in self.store.items(REGISTRATIONS).values()
                                          if row]}
            if method == "DELETE" and registration_id is not None:
                for key, row in self.store.items(REGISTRATIONS).items():
                    if row and row["registration_id"] == registration_id:
                        self.store.put(REGISTRATIONS, key, None)
                        self.changed.notify_all()
                        return {"registration_id": registration_id, "state": "revoked"}
                raise BYOADenied(404, "registration_not_found")
            if method != "POST" or registration_id is not None:
                raise BYOADenied(405, "method_not_allowed")
            request = Register.model_validate(body)
            token = self.store.get(NAMESPACE, request.token_id)
            if not token or not self._token_live(request.token_id):
                raise BYOADenied(404, "token_not_found")
            self.service.byoa._check_binding(token)
            if token["country_id"] != request.country_id or token["profile"] not in {"empire_read", "submit_actions"}:
                raise BYOADenied(403, "registration_outside_binding")
            department = request.department
            scope = token["session_id"], token["country_id"]
            if token["mode"] == "department_delegate":
                if not department or token["department"] not in (None, department):
                    raise BYOADenied(403, "department_outside_binding")
                if self._registration(*scope):
                    raise BYOADenied(409, "governor_owns_empire")
            elif department is not None or any(self._registration(*scope, role.value) for role in (
                AgentRole.ECONOMY, AgentRole.MILITARY, AgentRole.DIPLOMACY,
            )):
                raise BYOADenied(409, "department_delegation_active")
            key = self._key(*scope, department)
            row = {"registration_id": uuid4().hex, "token_id": request.token_id,
                   "country_id": request.country_id, "session_id": token["session_id"],
                   "galaxy_uuid": token["galaxy_uuid"], "confirmed_snapshot_id": token["confirmed_snapshot_id"],
                   "timeline": self.service.observations.timeline,
                   "mode": token["mode"], "department": department, "state": "ready", "reason": None}
            if "controller_country_id" in token:
                row["controller_country_id"] = token["controller_country_id"]
            previous = self.store.items(REGISTRATIONS)
            if any(current and current["token_id"] == row["token_id"] and other != key
                   for other, current in previous.items()):
                raise BYOADenied(409, "token_already_registered")
            self.store.put(REGISTRATIONS, key, row)
            self.changed.notify_all()
            return {"registration": self._registration_view(row)}

    def _registration_view(self, row):
        visible = {key: value for key, value in row.items()
                   if key not in {"confirmed_snapshot_id", "controller_country_id"}}
        window = self.windows.get(row["country_id"])
        if window and window["registration"]["registration_id"] == row["registration_id"]:
            visible["participation"] = {key: window[key] for key in ("window_seq", "state", "deadline_at")}
        return visible

    def _matches(self, registration):
        row = self._registration(registration["session_id"], registration["country_id"], registration["department"])
        if not row or row["registration_id"] != registration["registration_id"] or not self._token_live(row["token_id"]):
            return False
        identity = self.service.bridge.identity_record()
        snapshot = self.service.observations.snapshot
        return bool(identity and identity["confirmed_snapshot_id"] == row["confirmed_snapshot_id"]
                    and identity["country_id"] == row.get("controller_country_id", row["country_id"])
                    and self.service.session_id == row["session_id"]
                    and self.service.observations.timeline == row["timeline"]
                    and snapshot and read_save_galaxy_uuid(snapshot.path) == row["galaxy_uuid"])

    def owns_empire(self, session, country):
        return bool(self._registration(session, country))

    def delegated_roles(self, session, country):
        return {role for role in (AgentRole.ECONOMY, AgentRole.MILITARY, AgentRole.DIPLOMACY)
                if self._registration(session, country, role.value)}

    def notify(self):
        with self.changed:
            self.changed.notify_all()

    def plan(self, *, role, observation, config, directive, guidance, user_message, event_payload, harness):
        """Only a registered department waits. The existing runner persists the returned plan."""
        service = self.service
        session, country = observation.session_id, int(observation.country_id)
        registration = self._registration(session, country, role.value)
        if not registration:
            return None
        absent = DelegateOutcome(PlanningOutcome(no_action_reason="external_delegate_absent"), None)
        if not self._matches(registration):
            self.store.event(session, country, "external_delegate_absent", {"department": role.value, "reason": "token_unavailable"})
            return absent

        from .native_composition import DESKTOP_ROLES
        from iag.stellaris.execution.windows_department import COMMANDS

        targets = PLANNING.get()
        automatic = targets is not None
        if targets is None:
            actions = frozenset(action for action in service.execution_config(country)["allowed_actions"]
                                if DESKTOP_ROLES.get(action) == role.value)
            timeout = service.automatic_turn.settings(service.automatic_turn.scope(country))["planning_timeout_seconds"]
            batch = PlanningBatch(uuid4().hex, "", session, country, observation.state, service._rules_for_planning(observation),
                                  monotonic() + timeout, (), ())
            saved = service._windows_department_snapshot(country) if actions & COMMANDS.keys() else None
            targets = SavedTargets(batch, actions, saved)
        batch = targets.batch
        review_id = uuid4().hex
        assignment = service.empire_config(country)["roles"].get(role.value, {})
        role_instructions = saved_user_instructions(role.value, assignment.get("system_prompt", ""))
        player_directive = "\n\n".join(text for text in (directive, role_instructions) if text.strip())
        strategy = {key: guidance[key] for key in ("strategy_summary", "objectives", "event_chain_direction")
                    if key in guidance}
        requests = guidance.get("department_requests")
        if isinstance(requests, dict) and role.value in requests:
            strategy["department_requests"] = {role.value: requests[role.value]}
        with self.changed:
            if not self._matches(registration):
                return absent
            offer = {"review_id": review_id, "snapshot_id": observation.snapshot_id,
                     "timeline": observation.timeline, "game_date": observation.game_date,
                     "department": role.value, "trigger": "refill" if batch.refill_for else
                     "event" if event_payload else "triggered" if batch.trigger_actions else "periodic",
                     "deadline_at": (datetime.now(UTC) + timedelta(seconds=max(0, batch.deadline - monotonic()))).isoformat(),
                     "guidance": strategy, "player_directive": player_directive, "player_message": user_message,
                     "department_instructions": service.byoa.department_responsibilities(role, country),
                     "actions": sorted(targets.actions),
                     "current_plan": next(({k: r[k] for k in ("plan_id", "status")} for r in harness.store.current_plans(
                         session, str(country)) if r["role"] == role.value), None),
                     "prior_receipts": [{"plan_id": item["plan_id"], "node_id": item["node_id"],
                                         "state": item["state"], "action_type": item["request"].get("action_type")}
                                        for item in harness.store.intents(session, str(country))
                                        if item["role"] == role.value][:5]}
            review = Review(offer, registration, observation, targets, batch.deadline, config, automatic)
            self.reviews[review_id] = review
            self._record(review, "offered")
            try:
                while review.reply is None and batch.open() and self._matches(registration) and not service._stop.is_set():
                    self.changed.wait(timeout=min(.25, max(0, review.deadline - monotonic())))
                if not review.reply or not self._matches(registration) or not batch.open() or service._stop.is_set():
                    self._record(review, "absent")
                    self.store.event(session, country, "external_delegate_absent",
                                     {"review_id": review_id, "department": role.value})
                    return absent
            finally:
                self.reviews.pop(review_id, None)

            def persist(callback):
                with self.changed:
                    if (not self._matches(registration) or not batch.open() or service._stop.is_set()
                            or offer["timeline"] != str(service.observations.timeline or "default")):
                        self._record(review, "absent")
                        raise ValueError("external_review_no_longer_current")
                    try:
                        callback()
                    except Exception:
                        self._record(review, "failed")
                        raise
                    self._record(review, "planned")

            if review.plan is None:
                self._record(review, "no_change")

            def fail():
                with self.changed:
                    if self._owned_review({"token_id": registration["token_id"]}, review_id)["state"] == "received":
                        self._record(review, "failed")

            return DelegateOutcome(PlanningOutcome(plan=review.plan,
                no_action_reason="external_delegate_no_change" if review.plan is None else None), persist, fail)

    @staticmethod
    def _review_row(review, state):
        return {
            "review_id": review.offer["review_id"], "state": state, "department": review.offer["department"],
            "token_id": review.registration["token_id"], "session_id": review.registration["session_id"],
            "country_id": review.registration["country_id"], "game_date": review.offer["game_date"],
            "plan_id": review.plan.plan_id if review.plan is not None else None,
            "request_id": review.reply.request_id if review.reply is not None else None}

    def _record(self, review, state):
        self.store.put(REVIEWS, review.offer["review_id"], self._review_row(review, state))

    def _owned_review(self, record, review_id):
        row = self.store.get(REVIEWS, review_id)
        if not row or row["token_id"] != record["token_id"]:
            raise BYOADenied(404, "review_not_found")
        return row

    def _active_review(self, auth, review_id):
        self._owned_review(auth, review_id)
        review = self.reviews.get(review_id)
        if not review or not review.targets.batch.open() or not self._matches(review.registration):
            raise BYOADenied(409, "review_not_open")
        if review.offer["timeline"] != str(self.service.observations.timeline or "default"):
            raise BYOADenied(409, "review_snapshot_changed")
        return review

    def offers(self, record):
        if record["mode"] != "department_delegate":
            raise BYOADenied(403, "department_delegate_required")
        with self.changed:
            return {"reviews": [review.offer for review in self.reviews.values()
                                if review.registration["token_id"] == record["token_id"] and not review.reply
                                and review.targets.batch.open() and self._matches(review.registration)]}

    def targets(self, record, review_id, query):
        if set(query) != {"action_type"}:
            raise BYOADenied(400, "action_type_required")
        with self.changed:
            review = self._active_review(record, review_id)
            if review.reply:
                raise BYOADenied(409, "review_not_open")
            action = query["action_type"]
            for tool in review.targets.catalog():
                if action in tool.get("parameters", {}).get("properties", {}).get("action_type", {}).get("enum", []):
                    return review.targets.read(tool["name"], query)
            raise BYOADenied(403, "action_outside_department")

    @staticmethod
    def _draft(review, reply):
        if reply.snapshot_id != review.offer["snapshot_id"]:
            raise BYOADenied(409, "review_snapshot_changed")
        if reply.outcome == "no_change" and reply.plan is not None or reply.outcome == "plan" and not reply.plan:
            raise BYOADenied(400, "invalid_review_outcome")
        role = AgentRole(review.offer["department"])
        grounding = TurnGrounding(review.observation, role, lambda _: review.targets.batch.rules, read_only=False)
        if any(grounding._reference_error(ref.kind, ref.value) for ref in reply.evidence_refs):
            raise BYOADenied(422, "ungrounded_evidence")
        if reply.plan is None:
            return None
        document = reply.plan
        if set(document) - {"title", "objective", "tasks", "strategy_summary"}:
            raise BYOADenied(400, "non_editable_plan_fields")
        daily = GameDate.parse(review.offer["game_date"])
        tasks = []
        for task in document.get("tasks", []):
            if (not isinstance(task, dict) or set(task) - {"node_id", "title", "objective", "action", "due",
                                                          "depends_on", "references", "claims"}):
                raise BYOADenied(400, "non_editable_plan_fields")
            action = task.get("action")
            if not isinstance(action, dict) or set(action) - {"action_type", "arguments", "priority"}:
                raise BYOADenied(400, "non_editable_action_fields")
            name = action.get("action_type")
            if not isinstance(name, str) or name not in review.targets.actions:
                raise BYOADenied(403, "action_outside_department")
            args = action.get("arguments")
            handle = args.get("instance_id") if isinstance(args, dict) else None
            candidate = review.targets.batch.offers.get(handle) if isinstance(handle, str) else None
            if not candidate or set(args) != {"instance_id"} or candidate[0] != name:
                raise BYOADenied(422, "review_target_not_issued")
            if review.automatic and DueSpec.parse(task.get("due")).resolve(daily) != daily:
                raise BYOADenied(422, "automatic_review_requires_current_date")
            tasks.append({**task, "action": {**action, "arguments": candidate[1]}})

        if role == AgentRole.ECONOMY:
            validate_construction_limit({"tasks": tasks}, review.config.max_construction_tasks_per_plan)
        if grounding.task_errors({"tasks": tasks}):
            raise BYOADenied(422, "ungrounded_evidence")
        return StructuredPlan.model_validate({**document, "plan_id": review.offer["review_id"], "role": role,
            **({} if review.automatic else {"tasks": tasks})})

    def reply(self, record, review_id, payload):
        reply = ReviewReply.model_validate(payload)
        key = record["token_id"] + "/" + reply.request_id
        document = reply.model_dump(mode="json")
        with self.changed:
            row = self._owned_review(record, review_id)
            previous = self.store.get(REPLIES, key)
            if previous:
                if previous != {"review_id": review_id, "reply": document}:
                    raise BYOADenied(409, "request_id_conflict")
                return self._public_review(row)
            review = self._active_review(record, review_id)
            if review.reply:
                raise BYOADenied(409, "review_already_answered")
        plan = self._draft(review, reply)
        with self.changed:
            previous = self.store.get(REPLIES, key)
            if previous:
                if previous != {"review_id": review_id, "reply": document}:
                    raise BYOADenied(409, "request_id_conflict")
                return self._public_review(self._owned_review(record, review_id))
            review = self._active_review(record, review_id)
            if review.reply:
                raise BYOADenied(409, "review_already_answered")
            review.reply, review.plan = reply, plan
            try:
                self.store.put_many(((REVIEWS, review_id, self._review_row(review, "received")),
                                     (REPLIES, key, {"review_id": review_id, "reply": document})))
            except Exception:
                review.reply = review.plan = None
                raise
            self.changed.notify_all()
            return self._public_review(self._owned_review(record, review_id))

    @staticmethod
    def _public_review(row):
        return {key: row[key] for key in ("review_id", "state", "department", "game_date", "plan_id", "request_id")}

    def status(self, record, review_id):
        return self._public_review(self._owned_review(record, review_id))

    def receipt(self, record, request_id):
        reply = self.store.get(REPLIES, record["token_id"] + "/" + request_id)
        if not reply:
            raise BYOADenied(404, "receipt_not_found")
        row = self._owned_review(record, reply["review_id"])
        executions = (self.service.bridge._desktop_executions(row["country_id"], plan_id=row["plan_id"])
                      if row["plan_id"] else [])
        receipts = []
        for item in executions:
            save = item.get("save_evidence") or {}
            raw = item["raw_state"]
            state = {"confirmed_by_save": "verified", "effect_refuted_by_save": "failed",
                     "provisional_pending_save": "accepted"}.get(raw, raw)
            receipts.append({"node_id": item["node_id"], "intent_id": item["request_id"],
                             "state": state, "action_type": item["action_type"], "native_state": raw,
                             "receipt": {"run_id": item["native_request_id"],
                                         "accepted": item["receipt"].get("accepted", False),
                                         "verified": item["native_effect_verified"],
                                         "save_sha256": save.get("save_sha256")}})
        return {**self._public_review(row), "receipts": receipts}

    def governor(self, session, country):
        with self.changed:
            row = self._registration(session, country)
            if not row or row["state"] == "paused":
                return None
            if not self._matches(row):
                self._pause(row, "token_unavailable")
                return None
            return row

    def begin_window(self, registration, seq, deadline):
        with self.changed:
            if registration and self._matches(registration):
                self.windows[registration["country_id"]] = {"registration": registration, "window_seq": seq, "state": "waiting",
                               "deadline": deadline, "deadline_at": (datetime.now(UTC) +
                                   timedelta(seconds=max(0, deadline - monotonic()))).isoformat()}

    def observe_player_window(self, session, country, sequence):
        with self.changed:
            row = self._registration(session, country)
            active = self.windows.get(country)
            if (active and row and active["deadline"] is None and active["window_seq"] == sequence
                    and active["registration"]["registration_id"] == row["registration_id"]
                    and self._token_live(row["token_id"])):
                return
            self.windows.pop(country, None)
            if row and row["state"] != "paused" and self._matches(row):
                token = self.store.get(NAMESPACE, row["token_id"])
                if token["profile"] == "submit_actions":
                    self.windows[country] = {"registration": row, "window_seq": sequence, "state": "waiting",
                                             "deadline": None, "deadline_at": None}

    def end_player_windows(self):
        with self.changed:
            for country, active in tuple(self.windows.items()):
                if active["deadline"] is None:
                    del self.windows[country]

    def player_window_completed(self, record, sequence):
        with self.changed:
            active = self.windows.get(record["country_id"])
            return bool(active and active["deadline"] is None and active["state"] == "complete"
                        and active["window_seq"] == sequence
                        and active["registration"]["token_id"] == record["token_id"])

    def window_view(self, record):
        with self.changed:
            row = self._registration(record["session_id"], record["country_id"])
            if not row or row["token_id"] != record["token_id"]:
                return {}
            participant = self.windows.get(record["country_id"])
            active = participant and participant["registration"]["registration_id"] == row["registration_id"]
            return {"participant_state": participant["state"] if active else row["state"],
                    "participant_window_seq": participant["window_seq"] if active else None,
                    "deadline_at": participant["deadline_at"] if active else None,
                    "participant_reason": row["reason"]}

    def can_submit(self, record, sequence):
        with self.changed:
            active = self.windows.get(record["country_id"])
            return bool(active and active["registration"]["token_id"] == record["token_id"]
                        and active["window_seq"] == sequence and active["state"] == "waiting"
                        and active["deadline"] is not None and monotonic() < active["deadline"]
                        and self._matches(active["registration"]))

    def complete(self, record, sequence):
        with self.changed:
            active = self.windows.get(record["country_id"])
            if (not active or active["registration"]["token_id"] != record["token_id"]
                    or active["window_seq"] != sequence or not self._matches(active["registration"])
                    or active["deadline"] is not None and monotonic() >= active["deadline"]):
                raise BYOADenied(409, "governor_window_not_open")
            active["state"] = "complete"
            self.changed.notify_all()
            return {"window_seq": sequence, "participant_state": "complete"}

    def waiting(self):
        with self.changed:
            waiting = False
            for active in self.windows.values():
                if active["state"] != "waiting" or active["deadline"] is None:
                    continue
                if not self._matches(active["registration"]):
                    self._pause(active["registration"], "token_unavailable")
                    active["state"] = "disconnected"
                else:
                    waiting = True
            return waiting

    def wait(self, seconds):
        with self.changed:
            self.changed.wait(seconds)

    def _pause(self, row, reason):
        key = self._key(row["session_id"], row["country_id"], None)
        current = self.store.get(REGISTRATIONS, key)
        if current and current["registration_id"] == row["registration_id"]:
            self.store.put(REGISTRATIONS, key, {**row, "state": "paused", "reason": reason})

    def end_window(self, reason):
        with self.changed:
            for active in self.windows.values():
                if active["state"] == "waiting" and active["deadline"] is not None:
                    self._pause(active["registration"], "timed_out" if reason == "deadline" else reason)
            self.windows.clear()
