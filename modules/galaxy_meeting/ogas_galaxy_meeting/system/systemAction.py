"""War-only formal-note protocol and durable outbound game-action records.

The protocol is intentionally narrower than the diplomacy mailbox.  It accepts
only bilateral ultimata, responses to them, and war declarations that cite an
ultimatum.  Formal notes remain in their existing mailbox; this module records
the immutable source content and derives game actions from it.

Deadline semantics: the ultimatum deadline is the last day on which a response
is timely.  An ACCEPT received on the deadline prevents escalation.  The
deadline-expiry action is materialised only once the current GameDate is
strictly after the deadline, with ``effectiveAfter`` set to the first day after
the deadline.  A REJECT produces an immediately effective action.

Result statuses belong to the execution broker.  They are stored verbatim so a
pending acknowledgement is never turned into a terminal one.  Terminal action
rows remain in the database for dependency checks and audit, while recovery
polls only return rows whose status is still nonterminal.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import UTC, datetime
from enum import Enum
from typing import Mapping
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..context import CountryIdentity
from ..mail.base import entity_refs
from ..mail.diplomacy.DiplomaticNote import (
    DeclarationNote,
    DeclarationType,
    DiplomaticNote,
    ResponseDecision,
    ResponseNote,
    UltimatumNote,
)
from ..mail.types import mail_adaptor
from .gameDate import GameDate


DISPUTE_CB_DURATION_DAYS = 360
ENFORCE_DEMANDS_WAR_GOAL_ID = "wg_ogas_enforce_demands"


class GameActionError(ValueError):
    pass


class GameActionConflict(GameActionError):
    pass


class GameActionPermissionError(PermissionError):
    pass


class SystemActionType(str, Enum):
    GRANT_DIPLOMATIC_DISPUTE_CB = "grant_diplomatic_dispute_cb"
    DECLARE_WAR = "declare_war"


class EffectiveType(str, Enum):
    IMMEDIATELY = "immediately"
    SCHEDULED = "scheduled"


class ActionStatus(str, Enum):
    PENDING = "pending"
    BLOCKED = "blocked"
    SCHEDULED = "scheduled"
    WAITING_FOR_CB = "waiting_for_cb"
    PROVISIONAL_PENDING_SAVE = "provisional_pending_save"
    PENDING_SAVE = "pending_save"
    UNCERTAIN = "uncertain"
    CONFIRMED_BY_SAVE = "confirmed_by_save"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


RECOVERY_STATUSES = frozenset(
    {
        ActionStatus.PENDING.value,
        ActionStatus.BLOCKED.value,
        ActionStatus.SCHEDULED.value,
        ActionStatus.WAITING_FOR_CB.value,
        ActionStatus.PROVISIONAL_PENDING_SAVE.value,
        ActionStatus.PENDING_SAVE.value,
        ActionStatus.UNCERTAIN.value,
    }
)
TERMINAL_STATUSES = frozenset(
    {
        ActionStatus.CONFIRMED_BY_SAVE.value,
        ActionStatus.FAILED.value,
        ActionStatus.REJECTED.value,
        ActionStatus.CANCELLED.value,
    }
)


class NoteDeliveryState(str, Enum):
    LOCAL = "local"
    UNCERTAIN = "uncertain"
    DELIVERED = "delivered"


class SystemAction(BaseModel):
    """The stable envelope consumed by the execution broker."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    session_id: str
    actor_country_id: str
    target_country_id: str
    system_action_type: SystemActionType
    effective: EffectiveType
    effectiveAfter: GameDate | None = None
    source_mail_id: UUID
    dependency_id: UUID | None = None
    parameters: dict = Field(default_factory=dict)
    status: ActionStatus = ActionStatus.PENDING
    result: dict | None = None

    @model_validator(mode="after")
    def validate_schedule(self):
        if self.effective == EffectiveType.SCHEDULED and self.effectiveAfter is None:
            raise ValueError("a scheduled action requires effectiveAfter")
        return self


def _canonical_note(note: DiplomaticNote) -> str:
    """Canonical source bytes, including nested effectiveAt/effectiveAfter.

    ``selectedRoom`` is transport metadata: the pre-staged outbox copy may name
    a placeholder before the runtime assigns the real room.  Replacing only
    that field keeps the durable source digest stable without discarding any
    formal content.
    """

    payload = note.model_dump(mode="json")
    payload["selectedRoom"] = {"room": "<protocol-canonical>"}
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _at_now() -> str:
    return datetime.now(UTC).isoformat()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _game_date(value: str | None) -> GameDate | None:
    if value is None:
        return None
    return GameDate.model_validate(json.loads(value))


def _single_party(note: DiplomaticNote):
    issuers = entity_refs(note.fromPoliticalEntityRef)
    recipients = entity_refs(note.toPoliticalEntityRef)
    if len(issuers) != 1 or len(recipients) != 1:
        return None
    if issuers[0].mxid == recipients[0].mxid:
        return None
    return issuers[0], recipients[0]


class WarActionOutbox:
    """Durable, session-scoped state machine shared by both runtime modes."""

    def __init__(self, connection: sqlite3.Connection):
        self.db = connection
        self._lock = threading.RLock()
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS ogas_war_sources (
              session_id TEXT NOT NULL,
              mail_id TEXT NOT NULL,
              note_type TEXT NOT NULL,
              actor_country_id TEXT NOT NULL,
              target_country_id TEXT NOT NULL,
              reply_to TEXT,
              digest TEXT NOT NULL,
              content TEXT NOT NULL,
              delivery_state TEXT NOT NULL,
              received_at TEXT NOT NULL,
              created_game_date TEXT NOT NULL,
              PRIMARY KEY(session_id, mail_id)
            );
            CREATE TABLE IF NOT EXISTS ogas_war_ultimata (
              session_id TEXT NOT NULL,
              mail_id TEXT NOT NULL,
              sender_country_id TEXT NOT NULL,
              target_country_id TEXT NOT NULL,
              deadline TEXT NOT NULL,
              demands TEXT NOT NULL,
              delivery_state TEXT NOT NULL,
              status TEXT NOT NULL,
              resolution_mail_id TEXT,
              resolution_game_date TEXT,
              accepted_timely INTEGER,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY(session_id, mail_id)
            );
            CREATE TABLE IF NOT EXISTS ogas_game_actions (
              id TEXT PRIMARY KEY,
              session_id TEXT NOT NULL,
              action_key TEXT NOT NULL,
              actor_country_id TEXT NOT NULL,
              target_country_id TEXT NOT NULL,
              system_action_type TEXT NOT NULL,
              effective TEXT NOT NULL,
              effective_after TEXT,
              source_mail_id TEXT NOT NULL,
              dependency_id TEXT,
              parameters TEXT NOT NULL,
              status TEXT NOT NULL,
              result TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(session_id, action_key)
            );
            CREATE INDEX IF NOT EXISTS ogas_game_actions_actor
              ON ogas_game_actions(session_id, actor_country_id, status);
            """
        )
        self.db.commit()

    @staticmethod
    def _action_id(session_id: str, action_key: str) -> UUID:
        return uuid5(
            NAMESPACE_URL,
            f"ogas-war-action:{session_id}:{action_key}",
        )

    @classmethod
    def grant_action_id(cls, session_id: str, ultimatum_id: str | UUID) -> UUID:
        return cls._action_id(session_id, f"grant:{ultimatum_id}")

    @classmethod
    def declaration_action_id(cls, session_id: str, declaration_id: str | UUID) -> UUID:
        return cls._action_id(session_id, f"declare:{declaration_id}")

    @staticmethod
    def _delivery_rank(value: NoteDeliveryState | str) -> int:
        state = NoteDeliveryState(value)
        return {
            NoteDeliveryState.UNCERTAIN: 0,
            NoteDeliveryState.LOCAL: 1,
            NoteDeliveryState.DELIVERED: 2,
        }[state]

    @staticmethod
    def _resolve(
        mxid: str,
        identities: Mapping[str, CountryIdentity],
    ) -> CountryIdentity:
        try:
            identity = identities[mxid]
        except KeyError:
            raise GameActionPermissionError(
                "formal note actor is not a trusted session identity"
            ) from None
        if not isinstance(identity, CountryIdentity):
            raise GameActionPermissionError(
                "trusted identity mapping must contain full country identities"
            )
        return identity

    @classmethod
    def _party_country(
        cls,
        reference,
        identities: Mapping[str, CountryIdentity],
    ) -> str:
        identity = cls._resolve(reference.mxid, identities)
        if reference != identity.political_ref():
            raise GameActionPermissionError(
                "formal note actor reference does not match the trusted identity"
            )
        return identity.country_id

    def _source(
        self,
        session_id: str,
        note: DiplomaticNote,
        actor: str,
        target: str,
        *,
        note_type: str,
        delivery_state: NoteDeliveryState,
        current_date: GameDate,
    ) -> tuple[dict, bool]:
        content = _canonical_note(note)
        digest = _digest(content)
        mail_id = str(note.id)
        with self._lock, self.db:
            row = self.db.execute(
                "SELECT * FROM ogas_war_sources WHERE session_id=? AND mail_id=?",
                (session_id, mail_id),
            ).fetchone()
            if row:
                if row["digest"] != digest or row["content"] != content:
                    raise GameActionConflict(
                        "a formal note id already identifies different immutable content"
                    )
                if row["note_type"] != note_type or row["actor_country_id"] != actor or row["target_country_id"] != target:
                    raise GameActionConflict(
                        "a formal note id already identifies different protocol parties"
                    )
                old = NoteDeliveryState(row["delivery_state"])
                if self._delivery_rank(delivery_state) > self._delivery_rank(old):
                    self.db.execute(
                        "UPDATE ogas_war_sources SET delivery_state=? WHERE session_id=? AND mail_id=?",
                        (delivery_state.value, session_id, mail_id),
                    )
                return dict(row), False
            self.db.execute(
                """
                INSERT INTO ogas_war_sources(
                  session_id, mail_id, note_type, actor_country_id, target_country_id,
                  reply_to, digest, content, delivery_state, received_at, created_game_date
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    session_id,
                    mail_id,
                    note_type,
                    actor,
                    target,
                    str(note.replyTo) if getattr(note, "replyTo", None) else None,
                    digest,
                    content,
                    delivery_state.value,
                    _at_now(),
                    json.dumps(current_date.model_dump(mode="json"), sort_keys=True),
                ),
            )
        row = self.db.execute(
            "SELECT * FROM ogas_war_sources WHERE session_id=? AND mail_id=?",
            (session_id, mail_id),
        ).fetchone()
        return dict(row), True

    def _upgrade_source_delivery(
        self,
        session_id: str,
        mail_id: str,
        delivery_state: NoteDeliveryState,
    ) -> None:
        with self._lock, self.db:
            row = self.db.execute(
                "SELECT delivery_state FROM ogas_war_sources WHERE session_id=? AND mail_id=?",
                (session_id, mail_id),
            ).fetchone()
            if row and self._delivery_rank(delivery_state) > self._delivery_rank(row["delivery_state"]):
                self.db.execute(
                    "UPDATE ogas_war_sources SET delivery_state=? WHERE session_id=? AND mail_id=?",
                    (delivery_state.value, session_id, mail_id),
                )

    def _insert_ultimatum(
        self,
        session_id: str,
        note: UltimatumNote,
        actor: str,
        target: str,
        delivery_state: NoteDeliveryState,
    ) -> dict:
        deadline = json.dumps(note.payload.deadline.model_dump(mode="json"), sort_keys=True)
        demands = json.dumps(note.payload.demands, ensure_ascii=False, sort_keys=True)
        mail_id = str(note.id)
        now = _at_now()
        with self._lock, self.db:
            row = self.db.execute(
                "SELECT * FROM ogas_war_ultimata WHERE session_id=? AND mail_id=?",
                (session_id, mail_id),
            ).fetchone()
            if row:
                if (
                    row["sender_country_id"] != actor
                    or row["target_country_id"] != target
                    or row["deadline"] != deadline
                    or row["demands"] != demands
                ):
                    raise GameActionConflict(
                        "an ultimatum id already identifies different immutable terms"
                    )
                if self._delivery_rank(delivery_state) > self._delivery_rank(row["delivery_state"]):
                    self.db.execute(
                        "UPDATE ogas_war_ultimata SET delivery_state=?, updated_at=? WHERE session_id=? AND mail_id=?",
                        (delivery_state.value, now, session_id, mail_id),
                    )
            else:
                self.db.execute(
                    """
                    INSERT INTO ogas_war_ultimata(
                      session_id, mail_id, sender_country_id, target_country_id,
                      deadline, demands, delivery_state, status, resolution_mail_id,
                      resolution_game_date, accepted_timely, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,'open',NULL,NULL,NULL,?,?)
                    """,
                    (
                        session_id,
                        mail_id,
                        actor,
                        target,
                        deadline,
                        demands,
                        delivery_state.value,
                        now,
                        now,
                    ),
                )
        return dict(
            self.db.execute(
                "SELECT * FROM ogas_war_ultimata WHERE session_id=? AND mail_id=?",
                (session_id, mail_id),
            ).fetchone()
        )

    def _ultimatum(self, session_id: str, mail_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM ogas_war_ultimata WHERE session_id=? AND mail_id=?",
            (session_id, str(mail_id)),
        ).fetchone()
        return dict(row) if row else None

    def _action(self, action_id: str | UUID) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM ogas_game_actions WHERE id=?", (str(action_id),)
        ).fetchone()
        return dict(row) if row else None

    def _create_action(
        self,
        *,
        session_id: str,
        action_key: str,
        actor: str,
        target: str,
        action_type: SystemActionType,
        effective: EffectiveType,
        effective_after: GameDate | None,
        source_mail_id: str,
        dependency_id: str | None,
        parameters: dict,
        status: ActionStatus,
    ) -> dict:
        action_id = str(self._action_id(session_id, action_key))
        now = _at_now()
        with self._lock, self.db:
            existing = self.db.execute(
                "SELECT * FROM ogas_game_actions WHERE session_id=? AND action_key=?",
                (session_id, action_key),
            ).fetchone()
            if existing:
                expected = (
                    str(existing["actor_country_id"]),
                    str(existing["target_country_id"]),
                    str(existing["system_action_type"]),
                    str(existing["source_mail_id"]),
                    existing["dependency_id"],
                    existing["parameters"],
                    existing["effective"],
                    existing["effective_after"],
                )
                supplied = (
                    actor,
                    target,
                    action_type.value,
                    source_mail_id,
                    dependency_id,
                    json.dumps(parameters, ensure_ascii=False, sort_keys=True),
                    effective.value,
                    json.dumps(effective_after.model_dump(mode="json"), sort_keys=True)
                    if effective_after
                    else None,
                )
                if expected != supplied:
                    raise GameActionConflict(
                        "a derived action id already identifies a different executable envelope"
                    )
                return dict(existing)
            self.db.execute(
                """
                INSERT INTO ogas_game_actions(
                  id, session_id, action_key, actor_country_id, target_country_id,
                  system_action_type, effective, effective_after, source_mail_id,
                  dependency_id, parameters, status, result, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?)
                """,
                (
                    action_id,
                    session_id,
                    action_key,
                    actor,
                    target,
                    action_type.value,
                    effective.value,
                    json.dumps(effective_after.model_dump(mode="json"), sort_keys=True)
                    if effective_after
                    else None,
                    source_mail_id,
                    dependency_id,
                    json.dumps(parameters, ensure_ascii=False, sort_keys=True),
                    status.value,
                    now,
                    now,
                ),
            )
        return dict(self._action(action_id))

    def _grant_for(
        self,
        session_id: str,
        ultimatum: dict,
        *,
        source_mail_id: str,
        effective: EffectiveType,
        effective_after: GameDate | None,
    ) -> dict | None:
        if NoteDeliveryState(ultimatum["delivery_state"]) not in {
            NoteDeliveryState.LOCAL,
            NoteDeliveryState.DELIVERED,
        }:
            return None
        return self._create_action(
            session_id=session_id,
            action_key=f"grant:{ultimatum['mail_id']}",
            actor=ultimatum["sender_country_id"],
            target=ultimatum["target_country_id"],
            action_type=SystemActionType.GRANT_DIPLOMATIC_DISPUTE_CB,
            effective=effective,
            effective_after=effective_after,
            source_mail_id=source_mail_id,
            dependency_id=None,
            parameters={"duration_days": DISPUTE_CB_DURATION_DAYS},
            status=ActionStatus.PENDING,
        )

    def _expire_if_due(self, session_id: str, ultimatum: dict, current_date: GameDate) -> None:
        if ultimatum["status"] != "open":
            return
        if NoteDeliveryState(ultimatum["delivery_state"]) not in {
            NoteDeliveryState.LOCAL,
            NoteDeliveryState.DELIVERED,
        }:
            return
        deadline = _game_date(ultimatum["deadline"])
        assert deadline is not None
        if current_date <= deadline:
            return
        effective_after = deadline.add_days(1)
        now = _at_now()
        with self._lock, self.db:
            self.db.execute(
                "UPDATE ogas_war_ultimata SET status='expired', resolution_game_date=?, updated_at=? "
                "WHERE session_id=? AND mail_id=? AND status='open'",
                (
                    json.dumps(effective_after.model_dump(mode="json"), sort_keys=True),
                    now,
                    session_id,
                    ultimatum["mail_id"],
                ),
            )
        self._grant_for(
            session_id,
            {**ultimatum, "delivery_state": NoteDeliveryState.DELIVERED.value},
            source_mail_id=ultimatum["mail_id"],
            effective=EffectiveType.SCHEDULED,
            effective_after=effective_after,
        )

    def _refresh_dependents(self, session_id: str) -> None:
        with self._lock:
            rows = self.db.execute(
                "SELECT * FROM ogas_game_actions WHERE session_id=? AND system_action_type=?",
                (session_id, SystemActionType.DECLARE_WAR.value),
            ).fetchall()
            for row in rows:
                dependency = row["dependency_id"]
                if not dependency:
                    continue
                prior = self._action(dependency)
                if (
                    row["status"] in {
                        ActionStatus.BLOCKED.value,
                        ActionStatus.WAITING_FOR_CB.value,
                    }
                    and prior
                    and prior["session_id"] == session_id
                    and prior["status"] == ActionStatus.CONFIRMED_BY_SAVE.value
                ):
                    with self.db:
                        self.db.execute(
                            "UPDATE ogas_game_actions SET status=?, updated_at=? WHERE id=?",
                            (ActionStatus.PENDING.value, _at_now(), row["id"]),
                        )

    def sync_due(self, session_id: str, current_date: GameDate) -> None:
        """Materialise deadline expiries and refresh CB-gated declarations."""

        with self._lock:
            rows = self.db.execute(
                "SELECT * FROM ogas_war_ultimata WHERE session_id=? AND status='open'",
                (session_id,),
            ).fetchall()
            for row in rows:
                self._expire_if_due(session_id, dict(row), current_date)
            rejected = self.db.execute(
                "SELECT * FROM ogas_war_ultimata WHERE session_id=? AND status='rejected'",
                (session_id,),
            ).fetchall()
            for row in rejected:
                item = dict(row)
                if NoteDeliveryState(item["delivery_state"]) not in {
                    NoteDeliveryState.LOCAL,
                    NoteDeliveryState.DELIVERED,
                }:
                    continue
                self._grant_for(
                    session_id,
                    item,
                    source_mail_id=item["resolution_mail_id"] or item["mail_id"],
                    effective=EffectiveType.IMMEDIATELY,
                    effective_after=None,
                )
            expired = self.db.execute(
                "SELECT * FROM ogas_war_ultimata WHERE session_id=? AND status='expired'",
                (session_id,),
            ).fetchall()
            for row in expired:
                item = dict(row)
                if NoteDeliveryState(item["delivery_state"]) not in {
                    NoteDeliveryState.LOCAL,
                    NoteDeliveryState.DELIVERED,
                }:
                    continue
                deadline = _game_date(item["deadline"])
                assert deadline is not None
                self._grant_for(
                    session_id,
                    item,
                    source_mail_id=item["mail_id"],
                    effective=EffectiveType.SCHEDULED,
                    effective_after=deadline.add_days(1),
                )
            self._refresh_dependents(session_id)

    def ingest_note(
        self,
        session_id: str,
        note: DiplomaticNote,
        identities: Mapping[str, CountryIdentity],
        *,
        delivery_state: NoteDeliveryState | str,
        current_date: GameDate,
        strict: bool = True,
    ) -> dict:
        """Record one trusted formal note and derive only the war protocol.

        ``strict`` is used for local submissions, where an invalid response or
        declaration must fail before transport.  Inbound/scan paths use
        ``strict=False`` and ignore forged or contradictory protocol notes.
        """

        state = NoteDeliveryState(delivery_state)
        try:
            return self._ingest_note(
                session_id,
                note,
                identities,
                state,
                current_date,
            )
        except (GameActionConflict, GameActionPermissionError, GameActionError, ValueError) as exc:
            if strict:
                raise
            return {"status": "rejected", "reason": str(exc)}

    def _ingest_note(
        self,
        session_id: str,
        note: DiplomaticNote,
        identities: Mapping[str, CountryIdentity],
        state: NoteDeliveryState,
        current_date: GameDate,
    ) -> dict:
        parties = _single_party(note)
        if parties is None:
            return {"status": "ignored", "reason": "war protocol requires one sender and one recipient"}
        issuer, recipient = parties
        actor = self._party_country(issuer, identities)
        target = self._party_country(recipient, identities)

        if isinstance(note, UltimatumNote):
            demands = note.payload.demands
            if not demands or any(not isinstance(item, str) or not item.strip() for item in demands):
                return {"status": "rejected", "reason": "ultimatum demands must be non-empty"}
            _source, created = self._source(
                session_id,
                note,
                actor,
                target,
                note_type="ultimatum",
                delivery_state=state,
                current_date=current_date,
            )
            ultimatum = self._insert_ultimatum(
                session_id, note, actor, target, state
            )
            if not created:
                self.sync_due(session_id, current_date)
                return {"status": "duplicate", "mail_id": str(note.id)}
            self.sync_due(session_id, current_date)
            return {"status": "accepted", "mail_id": str(note.id), "ultimatum": ultimatum}

        if isinstance(note, ResponseNote):
            if note.replyTo is None:
                return {"status": "rejected", "reason": "a response must name its reply target"}
            ultimatum = self._ultimatum(session_id, str(note.replyTo))
            if ultimatum is None:
                return {"status": "rejected", "reason": "response target is not a session ultimatum"}
            if actor != ultimatum["target_country_id"] or target != ultimatum["sender_country_id"]:
                return {"status": "rejected", "reason": "response parties do not match the ultimatum"}
            if ultimatum["status"] in {"accepted", "rejected"}:
                return {"status": "contradictory", "reason": "the ultimatum already has a final response"}
            _source, created = self._source(
                session_id,
                note,
                actor,
                target,
                note_type="response",
                delivery_state=state,
                current_date=current_date,
            )
            if state == NoteDeliveryState.UNCERTAIN:
                return {"status": "pending_delivery", "mail_id": str(note.id)}
            return self._apply_response_effects(
                session_id, note, actor, target, current_date
            )

        if isinstance(note, DeclarationNote):
            payload = note.payload
            if payload.declarationType != DeclarationType.WAR:
                return {"status": "ignored", "reason": "not a war declaration"}
            parameters = dict(payload.parameters or {})
            ultimatum_id = parameters.get("ultimatum_id")
            if not ultimatum_id:
                return {"status": "ignored", "reason": "war declaration does not cite an ultimatum"}
            claimed_goal = parameters.get("war_goal_id")
            if claimed_goal is not None and claimed_goal != ENFORCE_DEMANDS_WAR_GOAL_ID:
                return {"status": "rejected", "reason": "war goal does not match the dispute protocol"}
            ultimatum = self._ultimatum(session_id, str(ultimatum_id))
            if ultimatum is None:
                return {"status": "rejected", "reason": "war declaration target ultimatum is unknown"}
            if actor != ultimatum["sender_country_id"] or target != ultimatum["target_country_id"]:
                return {"status": "rejected", "reason": "war declaration parties do not match the ultimatum"}
            _source, created = self._source(
                session_id,
                note,
                actor,
                target,
                note_type="declaration",
                delivery_state=state,
                current_date=current_date,
            )
            if state == NoteDeliveryState.UNCERTAIN:
                return {"status": "pending_delivery", "mail_id": str(note.id)}
            return self._apply_declaration_effects(
                session_id, note, actor, target
            )

        return {"status": "ignored", "reason": "note is outside the war protocol"}

    def _apply_response_effects(
        self,
        session_id: str,
        note: ResponseNote,
        actor: str,
        target: str,
        response_date: GameDate,
    ) -> dict:
        decision = note.payload.decision
        if decision not in {ResponseDecision.ACCEPT, ResponseDecision.REJECT}:
            return {"status": "ignored", "reason": "only accept/reject changes an ultimatum"}
        ultimatum = self._ultimatum(session_id, str(note.replyTo))
        if ultimatum is None:
            return {"status": "rejected", "reason": "response target is not a session ultimatum"}
        if actor != ultimatum["target_country_id"] or target != ultimatum["sender_country_id"]:
            return {"status": "rejected", "reason": "response parties do not match the ultimatum"}
        deadline = _game_date(ultimatum["deadline"])
        assert deadline is not None
        if ultimatum["status"] == "expired":
            return {"status": "late", "reason": "the deadline had already elapsed"}
        if ultimatum["status"] in {"accepted", "rejected"}:
            return {"status": "contradictory", "reason": "the ultimatum already has a final response"}
        if response_date > deadline:
            self._expire_if_due(session_id, ultimatum, response_date)
            return {"status": "late", "reason": "the deadline had already elapsed"}
        now = _at_now()
        with self._lock, self.db:
            cursor = self.db.execute(
                "UPDATE ogas_war_ultimata SET status=?, resolution_mail_id=?, "
                "resolution_game_date=?, accepted_timely=?, updated_at=? "
                "WHERE session_id=? AND mail_id=? AND status='open'",
                (
                    "accepted" if decision == ResponseDecision.ACCEPT else "rejected",
                    str(note.id),
                    json.dumps(response_date.model_dump(mode="json"), sort_keys=True),
                    1 if decision == ResponseDecision.ACCEPT else 0,
                    now,
                    session_id,
                    ultimatum["mail_id"],
                ),
            )
        if not cursor.rowcount:
            return {"status": "contradictory", "reason": "the ultimatum already has a final response"}
        if decision == ResponseDecision.REJECT:
            self._grant_for(
                session_id,
                ultimatum,
                source_mail_id=str(note.id),
                effective=EffectiveType.IMMEDIATELY,
                effective_after=None,
            )
        return {"status": "accepted", "mail_id": str(note.id)}

    def _apply_declaration_effects(
        self,
        session_id: str,
        note: DeclarationNote,
        actor: str,
        target: str,
    ) -> dict:
        parameters = dict(note.payload.parameters or {})
        ultimatum_id = parameters.get("ultimatum_id")
        if not ultimatum_id:
            return {"status": "ignored", "reason": "war declaration does not cite an ultimatum"}
        claimed_goal = parameters.get("war_goal_id")
        if claimed_goal is not None and claimed_goal != ENFORCE_DEMANDS_WAR_GOAL_ID:
            return {"status": "rejected", "reason": "war goal does not match the dispute protocol"}
        ultimatum = self._ultimatum(session_id, str(ultimatum_id))
        if ultimatum is None:
            return {"status": "rejected", "reason": "war declaration target ultimatum is unknown"}
        if actor != ultimatum["sender_country_id"] or target != ultimatum["target_country_id"]:
            return {"status": "rejected", "reason": "war declaration parties do not match the ultimatum"}
        grant_id = self.grant_action_id(session_id, ultimatum["mail_id"])
        grant = self._action(grant_id)
        status = (
            ActionStatus.PENDING
            if grant and grant["status"] == ActionStatus.CONFIRMED_BY_SAVE.value
            else ActionStatus.BLOCKED
        )
        effective_after = note.payload.effectiveAt
        effective = (
            EffectiveType.SCHEDULED if effective_after is not None else EffectiveType.IMMEDIATELY
        )
        action = self._create_action(
            session_id=session_id,
            action_key=f"declare:{note.id}",
            actor=actor,
            target=target,
            action_type=SystemActionType.DECLARE_WAR,
            effective=effective,
            effective_after=effective_after,
            source_mail_id=str(note.id),
            dependency_id=str(grant_id),
            parameters={"war_goal_id": ENFORCE_DEMANDS_WAR_GOAL_ID},
            status=status,
        )
        return {"status": "accepted", "mail_id": str(note.id), "action_id": action["id"]}

    def mark_delivered(
        self,
        session_id: str,
        mail_id: str | UUID,
        current_date: GameDate,
    ) -> dict | None:
        self._upgrade_source_delivery(session_id, str(mail_id), NoteDeliveryState.DELIVERED)
        with self._lock:
            ultimatum = self._ultimatum(session_id, str(mail_id))
            if ultimatum is not None:
                self._insert_ultimatum_delivery(session_id, str(mail_id), NoteDeliveryState.DELIVERED)
        source = self.db.execute(
            "SELECT * FROM ogas_war_sources WHERE session_id=? AND mail_id=?",
            (session_id, str(mail_id)),
        ).fetchone()
        outcome = None
        if source is not None and source["delivery_state"] == NoteDeliveryState.DELIVERED.value:
            response_date = _game_date(source["created_game_date"]) or current_date
            try:
                note = mail_adaptor.validate_python(json.loads(source["content"]))
            except Exception:  # noqa: BLE001 - immutable source must already be valid.
                note = None
            if isinstance(note, ResponseNote):
                outcome = self._apply_response_effects(
                    session_id,
                    note,
                    source["actor_country_id"],
                    source["target_country_id"],
                    response_date,
                )
            elif isinstance(note, DeclarationNote):
                outcome = self._apply_declaration_effects(
                    session_id,
                    note,
                    source["actor_country_id"],
                    source["target_country_id"],
                )
        self.sync_due(session_id, current_date)
        return outcome

    def mark_uncertain(self, session_id: str, mail_id: str | UUID) -> None:
        """Record an ambiguous send without ever promoting it to delivered."""

        with self._lock, self.db:
            self.db.execute(
                "UPDATE ogas_war_sources SET delivery_state=? "
                "WHERE session_id=? AND mail_id=? AND delivery_state<>?",
                (
                    NoteDeliveryState.UNCERTAIN.value,
                    session_id,
                    str(mail_id),
                    NoteDeliveryState.DELIVERED.value,
                ),
            )
            self.db.execute(
                "UPDATE ogas_war_ultimata SET delivery_state=?, updated_at=? "
                "WHERE session_id=? AND mail_id=? AND delivery_state<>?",
                (
                    NoteDeliveryState.UNCERTAIN.value,
                    _at_now(),
                    session_id,
                    str(mail_id),
                    NoteDeliveryState.DELIVERED.value,
                ),
            )

    def _insert_ultimatum_delivery(
        self,
        session_id: str,
        mail_id: str,
        state: NoteDeliveryState,
    ) -> None:
        with self._lock, self.db:
            row = self.db.execute(
                "SELECT delivery_state FROM ogas_war_ultimata WHERE session_id=? AND mail_id=?",
                (session_id, mail_id),
            ).fetchone()
            if row and self._delivery_rank(state) > self._delivery_rank(row["delivery_state"]):
                self.db.execute(
                    "UPDATE ogas_war_ultimata SET delivery_state=?, updated_at=? "
                    "WHERE session_id=? AND mail_id=?",
                    (state.value, _at_now(), session_id, mail_id),
                )

    def record_result(
        self,
        session_id: str,
        country_id: str,
        action_id: str | UUID,
        result: dict,
    ) -> dict:
        if not isinstance(result, dict):
            raise TypeError("game action result must be an object")
        row = self._action(action_id)
        if row is None or row["session_id"] != session_id:
            raise GameActionError("game action does not exist in this session")
        if row["actor_country_id"] != str(country_id):
            raise GameActionPermissionError("game action is outside this actor's scope")
        status = result.get("status")
        if status is None:
            ok = result.get("ok")
            if not isinstance(ok, bool):
                raise GameActionError("game action result requires an executor status or boolean ok")
            status = ActionStatus.PROVISIONAL_PENDING_SAVE.value
            result = {
                **result,
                "status": status,
                "verified": False,
                "confirmation_error": "broker acknowledgement is not a postcondition",
            }
        status = str(status).strip().lower()
        if status in {"success", "completed", "confirmed", "confirmed_by_packet"}:
            status = ActionStatus.PROVISIONAL_PENDING_SAVE.value
            result = {
                **result,
                "status": status,
                "verified": False,
                "confirmation_error": "packet/broker acceptance is not a save postcondition",
            }
        elif status in {"in_progress", "executing"}:
            status = ActionStatus.PENDING.value
        if status not in {item.value for item in ActionStatus}:
            raise GameActionError(f"unsupported game action result status: {status}")
        if status == ActionStatus.CONFIRMED_BY_SAVE.value:
            confirmed, reason, evidence = self._action_evidence(row, result)
            if not confirmed:
                status = ActionStatus.PROVISIONAL_PENDING_SAVE.value
                result = {
                    **result,
                    "status": status,
                    "verified": False,
                    "requested_status": ActionStatus.CONFIRMED_BY_SAVE.value,
                    "confirmation_error": reason,
                    "evidence": evidence,
                }
        canonical = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self._lock, self.db:
            current = self.db.execute(
                "SELECT status,result FROM ogas_game_actions WHERE id=?", (str(action_id),)
            ).fetchone()
            if current["result"]:
                old = json.loads(current["result"])
                old_canonical = json.dumps(old, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                if old_canonical == canonical:
                    return self._action_dict(str(action_id))
                if current["status"] in TERMINAL_STATUSES:
                    raise GameActionConflict("a terminal game action result cannot be replaced")
            if row["status"] in TERMINAL_STATUSES and status != row["status"]:
                raise GameActionConflict("a terminal game action result cannot be replaced")
            self.db.execute(
                "UPDATE ogas_game_actions SET status=?, result=?, updated_at=? WHERE id=?",
                (status, canonical, _at_now(), str(action_id)),
            )
        self._refresh_dependents(session_id)
        return self._action_dict(str(action_id))

    @staticmethod
    def _action_evidence(
        row: dict,
        result: dict,
    ) -> tuple[bool, str, dict]:
        """Accept only exact later-save evidence for the requested action."""

        evidence = result.get("evidence")
        if not isinstance(evidence, dict):
            return False, "confirmed_by_save requires action-specific evidence", {}
        if result.get("verified") is not True:
            return False, "confirmed_by_save requires verified=true", evidence
        action_type = row["system_action_type"]
        claimed_type = evidence.get("action_type")
        if claimed_type is not None and claimed_type != action_type:
            return False, "evidence belongs to a different action type", evidence
        observed = evidence.get("observed", evidence)
        if not isinstance(observed, dict):
            return False, "evidence has no observed postcondition", evidence
        actor = str(row["actor_country_id"])
        target = str(row["target_country_id"])
        if action_type == SystemActionType.GRANT_DIPLOMATIC_DISPUTE_CB.value:
            grants = observed.get("casus_belli")
            if not isinstance(grants, list) or not grants:
                return False, "grant evidence has no fresh casus belli", evidence
            for item in grants:
                if not isinstance(item, dict):
                    return False, "grant evidence has an invalid casus belli", evidence
                owner = item.get("owner")
                country = item.get("country")
                cb_type = item.get("type")
                if cb_type is not None and cb_type != "cb_ogas_diplomatic_dispute":
                    return False, "evidence grants a different casus belli", evidence
                if owner is None or str(owner) != actor:
                    return False, "casus belli owner does not match the action actor", evidence
                if country is None or str(country) != target:
                    return False, "casus belli country does not match the action target", evidence
            return True, "", evidence
        if action_type == SystemActionType.DECLARE_WAR.value:
            wars = observed.get("wars")
            if not isinstance(wars, list) or not wars:
                return False, "war evidence has no fresh war", evidence
            for item in wars:
                if not isinstance(item, dict):
                    return False, "war evidence has an invalid war", evidence
                if item.get("actor") is None or str(item["actor"]) != actor:
                    return False, "war evidence actor does not match the action actor", evidence
                if item.get("target") is None or str(item["target"]) != target:
                    return False, "war evidence target does not match the action target", evidence
                goal = item.get("war_goal_id")
                if goal != ENFORCE_DEMANDS_WAR_GOAL_ID:
                    return False, "war evidence uses a different war goal", evidence
            return True, "", evidence
        return False, "the action type has no postcondition verifier", evidence

    def _action_dict(self, action_id: str) -> dict:
        row = self._action(action_id)
        if row is None:
            raise GameActionError("game action does not exist")
        return SystemAction(
            id=UUID(row["id"]),
            session_id=row["session_id"],
            actor_country_id=row["actor_country_id"],
            target_country_id=row["target_country_id"],
            system_action_type=SystemActionType(row["system_action_type"]),
            effective=EffectiveType(row["effective"]),
            effectiveAfter=_game_date(row["effective_after"]),
            source_mail_id=UUID(row["source_mail_id"]),
            dependency_id=UUID(row["dependency_id"]) if row["dependency_id"] else None,
            parameters=json.loads(row["parameters"]),
            status=ActionStatus(row["status"]),
            result=json.loads(row["result"]) if row["result"] else None,
        ).model_dump(mode="json")

    def list_actions(
        self,
        session_id: str,
        country_id: str,
        *,
        include_terminal: bool = False,
    ) -> list[dict]:
        """Return recovery records; terminal rows remain durable in SQLite."""

        with self._lock:
            if include_terminal:
                rows = self.db.execute(
                    "SELECT id FROM ogas_game_actions WHERE session_id=? AND actor_country_id=? "
                    "ORDER BY created_at,rowid",
                    (session_id, str(country_id)),
                ).fetchall()
            else:
                placeholders = ",".join("?" for _ in RECOVERY_STATUSES)
                rows = self.db.execute(
                    f"SELECT id FROM ogas_game_actions WHERE session_id=? AND actor_country_id=? "
                    f"AND status IN ({placeholders}) ORDER BY created_at,rowid",
                    (session_id, str(country_id), *sorted(RECOVERY_STATUSES)),
                ).fetchall()
            return [self._action_dict(row["id"]) for row in rows]

    def has_action(self, session_id: str, country_id: str, action_id: str | UUID) -> bool:
        row = self._action(action_id)
        return bool(
            row
            and row["session_id"] == session_id
            and row["actor_country_id"] == str(country_id)
        )
