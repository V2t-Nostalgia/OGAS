"""Durable political context shared by the existing-AstrBot bridge."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from .context import (
    Commitment,
    CommitmentState,
    PoliticalRelation,
    RelationState,
    SourceRef,
)
from .system.gameDate import GameDate
from .system.systemAction import WarActionOutbox


class CompanionContextStore:
    """A disk-backed overlay for domain state absent from legacy AstrBot."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(self.path) == ":memory:":
            raise ValueError("companion political context must use durable storage")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS commitments (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL, country_id TEXT NOT NULL,
              data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS relations (
              session_id TEXT NOT NULL, from_country_id TEXT NOT NULL,
              to_country_id TEXT NOT NULL, data TEXT NOT NULL,
              PRIMARY KEY(session_id, from_country_id, to_country_id));
            CREATE TABLE IF NOT EXISTS signed_documents (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL, data TEXT NOT NULL);
            """
        )
        self.game_actions = WarActionOutbox(self.db)
        self.db.commit()

    def close(self) -> None:
        with self._lock:
            self.db.close()

    @staticmethod
    def _provenance(value: dict, purpose: str) -> SourceRef:
        provenance = SourceRef.model_validate(value)
        if provenance.kind == "casual_chat":
            raise ValueError(f"casual chat cannot establish {purpose}")
        return provenance

    def record_commitment(
        self,
        session_id: str,
        country_id: str,
        payload: dict,
        current_date: GameDate,
        known_countries: set[str],
    ) -> dict:
        counterparties = [str(item) for item in payload.get("counterparty_ids", [])]
        if not counterparties:
            raise ValueError("a commitment requires a counterparty")
        if country_id in counterparties or not set(counterparties).issubset(known_countries):
            raise ValueError("commitment counterparties are invalid")
        provenance = self._provenance(payload.get("provenance") or {}, "a political commitment")
        commitment_id = UUID(str(payload["request_id"])) if payload.get("request_id") else uuid4()
        commitment = Commitment(
            commitment_id=commitment_id,
            country_id=country_id,
            counterparty_ids=counterparties,
            text=str(payload["text"]),
            due_game_date=GameDate.model_validate(payload["due_game_date"]) if payload.get("due_game_date") else None,
            provenance=provenance,
            created_game_date=current_date,
        )
        encoded = json.dumps(commitment.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
        with self._lock, self.db:
            row = self.db.execute("SELECT session_id,country_id,data FROM commitments WHERE id=?", (str(commitment_id),)).fetchone()
            if row:
                if row["session_id"] != session_id or row["country_id"] != country_id or row["data"] != encoded:
                    raise ValueError("commitment request id already identifies different content")
                return commitment.model_dump(mode="json")
            self.db.execute(
                "INSERT INTO commitments VALUES (?,?,?,?)",
                (str(commitment_id), session_id, country_id, encoded),
            )
        return commitment.model_dump(mode="json")

    def update_commitment(
        self,
        session_id: str,
        country_id: str,
        payload: dict,
    ) -> dict:
        commitment_id = str(payload["commitment_id"])
        with self._lock:
            row = self.db.execute(
                "SELECT data FROM commitments WHERE id=? AND session_id=?",
                (commitment_id, session_id),
            ).fetchone()
            if row is None:
                raise ValueError("commitment does not exist in this session")
            commitment = Commitment.model_validate_json(row["data"])
            if country_id not in {commitment.country_id, *commitment.counterparty_ids}:
                raise PermissionError("commitment is outside this country's political context")
            if commitment.state != CommitmentState.ACTIVE:
                raise ValueError("only active commitments can change state")
            commitment.state = CommitmentState(payload["state"])
            commitment.fulfillment.append(
                self._provenance(payload.get("evidence") or {}, "commitment evidence")
            )
            commitment.updated_at = datetime.now(UTC)
            with self.db:
                self.db.execute(
                    "UPDATE commitments SET data=? WHERE id=?",
                    (json.dumps(commitment.model_dump(mode="json"), ensure_ascii=False), commitment_id),
                )
        return commitment.model_dump(mode="json")

    def list_commitments(self, session_id: str, country_id: str) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT data FROM commitments WHERE session_id=? ORDER BY rowid", (session_id,)
            )
            result = []
            for row in rows:
                commitment = Commitment.model_validate_json(row["data"])
                if country_id in {commitment.country_id, *commitment.counterparty_ids}:
                    result.append(commitment.model_dump(mode="json"))
            return result

    def set_relation(
        self,
        session_id: str,
        country_id: str,
        payload: dict,
        known_countries: set[str],
    ) -> dict:
        other = str(payload["to_country_id"])
        if other not in known_countries:
            raise ValueError("relation peer is unknown")
        relation = PoliticalRelation(
            from_country_id=country_id,
            to_country_id=other,
            state=RelationState(payload["state"]),
            score=int(payload.get("score", 0)),
            provenance=self._provenance(payload.get("provenance") or {}, "a political relation"),
        )
        with self._lock, self.db:
            existing = self.db.execute(
                "SELECT data FROM relations WHERE session_id=? AND from_country_id=? AND to_country_id=?",
                (session_id, country_id, other),
            ).fetchone()
            if existing:
                relation.relation_id = UUID(json.loads(existing["data"])["relation_id"])
            self.db.execute(
                "INSERT OR REPLACE INTO relations VALUES (?,?,?,?)",
                (
                    session_id,
                    country_id,
                    other,
                    json.dumps(relation.model_dump(mode="json"), ensure_ascii=False),
                ),
            )
        return relation.model_dump(mode="json")

    def list_relations(self, session_id: str, country_id: str) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT data FROM relations WHERE session_id=? AND (from_country_id=? OR to_country_id=?)",
                (session_id, country_id, country_id),
            )
            return [json.loads(row["data"]) for row in rows]

    def ingest_signed_documents(
        self,
        session_id: str,
        country_id: str,
        documents: list[dict],
        known_countries: set[str],
    ) -> dict:
        imported = []
        with self._lock, self.db:
            for raw in documents:
                document_id = str(raw["document_id"])
                signers = [str(item) for item in raw.get("signed_by_country_ids", [])]
                recipients = [str(item) for item in raw.get("recipient_country_ids", [])]
                if not signers or not set(signers + recipients).issubset(known_countries):
                    raise ValueError("signed document scope is invalid")
                if country_id not in signers + recipients:
                    raise PermissionError("signed document is outside this country's context")
                if not raw.get("signature"):
                    raise ValueError("signed document requires a signature reference")
                digest = hashlib.sha256(
                    json.dumps(
                        {
                            "document": raw.get("document"),
                            "signers": sorted(signers),
                            "recipients": sorted(recipients),
                            "signature": str(raw["signature"]),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()
                existing = self.db.execute(
                    "SELECT session_id,data FROM signed_documents WHERE id=?", (document_id,)
                ).fetchone()
                if existing:
                    old = json.loads(existing["data"])
                    if existing["session_id"] != session_id or old["document_sha256"] != digest:
                        raise ValueError("signed document id already identifies different content")
                    continue
                item = {
                    "document_id": document_id,
                    "document_sha256": digest,
                    "document": raw.get("document"),
                    "signed_by_country_ids": signers,
                    "recipient_country_ids": recipients,
                    "signature": str(raw["signature"]),
                    "signature_verified": bool(raw.get("signature_verified", False)),
                    "provenance": self._provenance(raw.get("provenance") or {}, "a signed document").model_dump(mode="json"),
                }
                self.db.execute(
                    "INSERT INTO signed_documents VALUES (?,?,?)",
                    (document_id, session_id, json.dumps(item, ensure_ascii=False)),
                )
                imported.append(document_id)
        return {"imported": imported, "count": len(imported)}

    def list_signed_documents(self, session_id: str, country_id: str) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT data FROM signed_documents WHERE session_id=? ORDER BY rowid", (session_id,)
            )
            result = []
            for row in rows:
                item = json.loads(row["data"])
                if country_id in {*item["signed_by_country_ids"], *item.get("recipient_country_ids", [])}:
                    result.append(item)
            return result


def companion_context_path(plugin, supplied: str | Path | None) -> Path:
    if supplied:
        path = Path(supplied)
        return path if path.suffix.lower() in {".db", ".sqlite", ".sqlite3"} else path / "companion-context.sqlite3"
    state_path = getattr(plugin, "state_path", None)
    if state_path:
        return Path(state_path).with_name("galaxy-meeting-context.sqlite3")
    raise ValueError("supply storage_path; the plugin exposes no runtime data path")
