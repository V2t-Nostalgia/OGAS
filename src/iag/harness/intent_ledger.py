"""Durable intent ownership, shared budgets and an irreversible send boundary.

This module stores normalized JSON; canonicalization belongs to intent_contract.
No callback or external IO runs inside any of its SQLite transactions.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import datetime

from iag.harness.calendar import GameDate
from iag.harness.storage import utc_now


class IntentConflict(ValueError):
    """A frozen identity was reused with different content or identities."""


class IntentLedgerError(RuntimeError):
    """An owner or transition is incompatible with the durable record."""


def _json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value


def _money(value, field):
    if not isinstance(value, dict):
        raise TypeError(f"{field} must be a currency/fixed-integer dict")
    for currency, amount in value.items():
        _text(currency, field)
        if type(amount) is not int or amount < 0:
            raise ValueError(f"{field}.{currency} must be a nonnegative integer")
    return dict(value)


def _day(value):
    if not isinstance(value, str):
        raise TypeError("game day must be canonical YYYY.MM.DD")
    parsed = GameDate.parse(value)
    if str(parsed) != value:
        raise ValueError("game day must be canonical YYYY.MM.DD")
    return parsed


def _timestamp(value):
    if not isinstance(value, str):
        raise TypeError("save_captured_at must be a timezone-aware ISO timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("save_captured_at must include timezone")
    return parsed


class IntentLedger:
    """All execution state resides in the supplied HarnessStore database."""

    def __init__(self, harness_store):
        self.store = harness_store
        # Individual DDL statements preserve the store's IMMEDIATE transaction;
        # executescript would implicitly commit it before executing the script.
        with self.store.connect(immediate=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS execution_intents (
                intent_id TEXT PRIMARY KEY,
                request_id TEXT NOT NULL UNIQUE,
                scope_key TEXT NOT NULL,
                logical_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                intent_json TEXT NOT NULL,
                record_json TEXT NOT NULL,
                UNIQUE(scope_key, logical_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS execution_intent_audit (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                intent_id TEXT NOT NULL REFERENCES execution_intents(intent_id),
                owner_token TEXT,
                event TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL)""")
            db.execute("""CREATE INDEX IF NOT EXISTS execution_intent_audit_order
                ON execution_intent_audit(intent_id, sequence)""")
            db.execute("""CREATE TABLE IF NOT EXISTS execution_intent_reservations (
                intent_id TEXT PRIMARY KEY REFERENCES execution_intents(intent_id),
                scope_key TEXT NOT NULL,
                requirements_json TEXT NOT NULL,
                minimum_stocks_json TEXT NOT NULL)""")
            db.execute("""CREATE INDEX IF NOT EXISTS execution_intent_budget_scope
                ON execution_intent_reservations(scope_key)""")

    @staticmethod
    def _load(db, intent_id):
        row = db.execute(
            "SELECT * FROM execution_intents WHERE intent_id=?", (intent_id,)
        ).fetchone()
        if row is None:
            raise KeyError(intent_id)
        record = json.loads(row["record_json"])
        record["intent"] = json.loads(row["intent_json"])
        return record

    @staticmethod
    def _owned(db, intent_id, owner_token, *, quoting=False):
        _text(owner_token, "owner_token")
        record = IntentLedger._load(db, intent_id)
        if record["owner_token"] != owner_token:
            raise IntentLedgerError("owner_token mismatch")
        if quoting and (record["state"] != "quoting" or record["send_right_reserved"]):
            raise IntentLedgerError("intent is not quoting before dispatch")
        return record

    @staticmethod
    def _save(db, record):
        data = {
            key: value
            for key, value in record.items()
            if key not in {"intent", "audit", "reservations"}
        }
        db.execute(
            "UPDATE execution_intents SET record_json=? WHERE intent_id=?",
            (_json(data), record["intent_id"]),
        )

    @staticmethod
    def _append(db, record, event, payload, owner_token=None):
        db.execute(
            """INSERT INTO execution_intent_audit
            (intent_id,owner_token,event,payload_json,created_at) VALUES(?,?,?,?,?)""",
            (record["intent_id"], owner_token, event, _json(payload), utc_now()),
        )

    @staticmethod
    def _release(db, record):
        db.execute(
            "DELETE FROM execution_intent_reservations WHERE intent_id=?",
            (record["intent_id"],),
        )

    @staticmethod
    def _view(db, record):
        row = db.execute(
            """SELECT requirements_json FROM
            execution_intent_reservations WHERE intent_id=?""",
            (record["intent_id"],),
        ).fetchone()
        record["reservations"] = json.loads(row[0]) if row else {}
        record["audit"] = [
            {
                "sequence": row["sequence"],
                "event": row["event"],
                "owner_token": row["owner_token"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
            }
            for row in db.execute(
                """SELECT * FROM execution_intent_audit
                WHERE intent_id=? ORDER BY sequence""",
                (record["intent_id"],),
            )
        ]
        return record

    def register(self, intent_dict):
        if not isinstance(intent_dict, Mapping):
            raise TypeError("intent must be a normalized mapping")
        intent = json.loads(_json(dict(intent_dict)))
        for key in (
            "intent_id",
            "request_id",
            "scope_key",
            "logical_key",
            "fingerprint",
        ):
            _text(intent.get(key), key)
        with self.store.connect(immediate=True) as db:
            rows = db.execute(
                """SELECT * FROM execution_intents WHERE intent_id=?
                OR request_id=? OR (scope_key=? AND logical_key=?)""",
                tuple(
                    intent[key]
                    for key in ("intent_id", "request_id", "scope_key", "logical_key")
                ),
            )
            matches = rows.fetchall()
            if matches:
                old = matches[0]
                if (
                    len(matches) != 1
                    or any(
                        old[key] != intent[key]
                        for key in (
                            "intent_id",
                            "request_id",
                            "scope_key",
                            "logical_key",
                            "fingerprint",
                        )
                    )
                    or old["intent_json"] != _json(intent)
                ):
                    raise IntentConflict("intent identity/key/fingerprint collision")
                return {
                    "created": False,
                    "record": self._view(db, self._load(db, old["intent_id"])),
                }
            record = {
                "intent_id": intent["intent_id"],
                "request_id": intent["request_id"],
                "owner_token": None,
                "state": "received",
                "status": "received",
                "reason": "",
                "quote_count": 0,
                "quote_attempts": {},
                "send_right_reserved": False,
                "dispatch_reserved_at": None,
                "final_quote": None,
                "conditions": None,
                "receipt_stage": None,
                "evidence": None,
            }
            db.execute(
                "INSERT INTO execution_intents VALUES(?,?,?,?,?,?,?)",
                tuple(
                    intent[key]
                    for key in (
                        "intent_id",
                        "request_id",
                        "scope_key",
                        "logical_key",
                        "fingerprint",
                    )
                )
                + (_json(intent), _json(record)),
            )
            self._append(
                db, record, "registered", {"fingerprint": intent["fingerprint"]}
            )
            return {
                "created": True,
                "record": self._view(db, self._load(db, intent["intent_id"])),
            }

    def get(self, intent_id):
        with self.store.connect() as db:
            # A consistent record/reservation/audit snapshot even during another writer.
            if not db.in_transaction:
                db.execute("BEGIN")
            return self._view(db, self._load(db, intent_id))

    def claim(self, intent_id, owner_token):
        _text(owner_token, "owner_token")
        with self.store.connect(immediate=True) as db:
            record = self._load(db, intent_id)
            if record["state"] != "received":
                return False
            record.update(state="quoting", status="quoting", owner_token=owner_token)
            self._save(db, record)
            self._append(db, record, "claimed", {}, owner_token)
            return True

    def begin_quote(self, intent_id, owner_token, attempt_id, started_at):
        _text(attempt_id, "attempt_id")
        with self.store.connect(immediate=True) as db:
            record = self._owned(db, intent_id, owner_token, quoting=True)
            if attempt_id in record["quote_attempts"]:
                raise IntentLedgerError("quote attempt already started")
            if record["quote_count"] >= 2:
                raise IntentLedgerError("quote_refresh_exhausted")
            record["quote_count"] += 1
            record["quote_attempts"][attempt_id] = {"started_at": started_at}
            self._save(db, record)
            self._append(
                db,
                record,
                "quote_started",
                {
                    "attempt_id": attempt_id,
                    "started_at": started_at,
                    "quote_count": record["quote_count"],
                },
                owner_token,
            )
            return record["quote_count"]

    def record_quote(self, intent_id, owner_token, attempt_id, result_dict):
        if not isinstance(result_dict, dict):
            raise TypeError("quote result must be a dict")
        with self.store.connect(immediate=True) as db:
            record = self._owned(db, intent_id, owner_token)
            if attempt_id not in record["quote_attempts"]:
                raise IntentLedgerError("quote attempt was not started")
            self._append(
                db,
                record,
                "quote_result",
                {
                    "attempt_id": attempt_id,
                    "result": result_dict,
                    "late": record["state"] != "quoting",
                },
                owner_token,
            )

    def audit(self, intent_id, owner_token, event, payload):
        _text(event, "event")
        with self.store.connect(immediate=True) as db:
            record = self._owned(db, intent_id, owner_token)
            self._append(db, record, event, payload, owner_token)

    def reserve_budget(
        self, intent_id, owner_token, requirements, balances, minimum_stocks=None
    ):
        requirements = _money(requirements, "requirements")
        floors = _money(
            {} if minimum_stocks is None else minimum_stocks, "minimum_stocks"
        )
        balances = None if balances is None else _money(balances, "balances")
        with self.store.connect(immediate=True) as db:
            record = self._owned(db, intent_id, owner_token, quoting=True)
            others, combined_floors = {}, dict(floors)
            for row in db.execute(
                """SELECT requirements_json, minimum_stocks_json
                    FROM execution_intent_reservations WHERE scope_key=? AND intent_id<>?""",
                (record["intent"]["scope_key"], intent_id),
            ):
                for currency, value in json.loads(row[0]).items():
                    others[currency] = others.get(currency, 0) + value
                for currency, value in json.loads(row[1]).items():
                    combined_floors[currency] = max(
                        combined_floors.get(currency, 0), value
                    )
            currencies = requirements.keys() | others.keys() | combined_floors.keys()
            missing = sorted(
                currency
                for currency in currencies
                if balances is None or currency not in balances
            )
            ok = (
                balances is not None
                and not missing
                and all(
                    balances[currency]
                    >= (
                        requirements.get(currency, 0)
                        + others.get(currency, 0)
                        + combined_floors.get(currency, 0)
                    )
                    for currency in currencies
                )
            )
            self._release(db, record)
            if ok:
                db.execute(
                    "INSERT INTO execution_intent_reservations VALUES(?,?,?,?)",
                    (
                        intent_id,
                        record["intent"]["scope_key"],
                        _json(requirements),
                        _json(floors),
                    ),
                )
            self._append(
                db,
                record,
                "budget_reserved" if ok else "budget_rejected",
                {
                    "requirements": requirements,
                    "balances": balances,
                    "minimum_stocks": floors,
                    "other_reservations": others,
                    "missing_balances": missing,
                },
                owner_token,
            )
            return ok

    def release_budget(self, intent_id, owner_token):
        with self.store.connect(immediate=True) as db:
            record = self._owned(db, intent_id, owner_token)
            if record["send_right_reserved"]:
                raise IntentLedgerError(
                    "post-boundary budget requires definitive settlement"
                )
            self._release(db, record)
            self._append(db, record, "budget_released", {}, owner_token)

    def reserve_dispatch(self, intent_id, owner_token, quote, conditions):
        if not isinstance(quote, dict) or not isinstance(conditions, dict):
            raise TypeError("quote and conditions must be dicts")
        with self.store.connect(immediate=True) as db:
            record = self._owned(db, intent_id, owner_token)
            if record["state"] != "quoting" or record["send_right_reserved"]:
                return False
            if conditions.get("request_id") != record["request_id"]:
                raise IntentConflict("dispatch conditions must use frozen request_id")
            if conditions.get("intent_id") != intent_id:
                raise IntentConflict("dispatch conditions must use frozen intent_id")
            record.update(
                state="dispatch_unknown",
                status="dispatch_unknown",
                reason="send_right_reserved",
                send_right_reserved=True,
                dispatch_reserved_at=utc_now(),
                final_quote=quote,
                conditions=conditions,
            )
            self._save(db, record)
            self._append(
                db,
                record,
                "send_right_reserved",
                {
                    "request_id": record["request_id"],
                    "dispatch_reserved_at": record["dispatch_reserved_at"],
                    "final_quote": quote,
                    "conditions": conditions,
                },
                owner_token,
            )
            return True

    def finish(
        self,
        intent_id,
        owner_token,
        status,
        reason,
        *,
        evidence=None,
        receipt_stage=None,
        release_budget=True,
    ):
        _text(status, "status")
        if status in {"received", "quoting"}:
            raise IntentLedgerError("finish cannot reopen an intent")
        if receipt_stage in {"observed_pending_save", "save_confirmed"} or status in {
            "observed_pending_save",
            "save_confirmed",
        }:
            raise IntentLedgerError("receipt proof must use settle")
        with self.store.connect(immediate=True) as db:
            record = self._owned(db, intent_id, owner_token)
            pending = {"dispatch_unknown", "posted_pending_observation"}
            if record["state"] not in {"quoting", *pending}:
                return self._view(db, record)
            if record["receipt_stage"] == "observed_pending_save":
                return self._view(db, record)
            if record["send_right_reserved"]:
                zero_post = (
                    isinstance(evidence, dict)
                    and evidence.get("request_id") == record["request_id"]
                    and evidence.get("post_invoked") is False
                )
                if status not in pending and not zero_post:
                    status = "dispatch_unknown"
                release_budget = release_budget and status not in pending and zero_post
            elif status in pending:
                raise IntentLedgerError(
                    "pending dispatch requires a reserved send right"
                )
            record.update(
                state=status,
                status=status,
                reason=reason,
                evidence=evidence,
                receipt_stage=receipt_stage,
            )
            if release_budget:
                self._release(db, record)
            self._save(db, record)
            self._append(
                db,
                record,
                "finished",
                {
                    "status": status,
                    "reason": reason,
                    "evidence": evidence,
                    "receipt_stage": receipt_stage,
                    "release_budget": release_budget,
                },
                owner_token,
            )
            return self._view(db, record)

    def recover_inflight(self, *, active_owner_tokens=()):
        """Caller guarantees that every omitted owner is dead; never called implicitly."""
        active = set(active_owner_tokens)
        recovered = []
        with self.store.connect(immediate=True) as db:
            ids = [
                row[0] for row in db.execute("SELECT intent_id FROM execution_intents")
            ]
            for intent_id in ids:
                record = self._load(db, intent_id)
                if record["owner_token"] in active:
                    continue
                if record["state"] not in {
                    "quoting",
                    "dispatch_unknown",
                    "posted_pending_observation",
                }:
                    continue
                if record["receipt_stage"] == "observed_pending_save":
                    continue
                if record["send_right_reserved"]:
                    record.update(
                        state="dispatch_unknown",
                        status="dispatch_unknown",
                        reason="interrupted_after_dispatch_boundary",
                    )
                else:
                    record.update(
                        state="window_unavailable",
                        status="window_unavailable",
                        reason="interrupted_before_dispatch",
                    )
                    self._release(db, record)
                self._save(db, record)
                self._append(
                    db,
                    record,
                    "recovered",
                    {"status": record["status"], "reason": record["reason"]},
                )
                recovered.append(intent_id)
        return recovered

    @staticmethod
    def _proof(record, receipt_stage, evidence):
        if receipt_stage not in {"observed_pending_save", "save_confirmed"}:
            raise ValueError("unsupported receipt_stage")
        if not isinstance(evidence, dict):
            raise TypeError("evidence must be a proof dict")
        if evidence.get("request_id") != record["request_id"]:
            raise ValueError("receipt request_id mismatch")
        timeline = record["intent"]["origin"]["timeline_id"]
        if "timeline_id" not in evidence or _json(evidence["timeline_id"]) != _json(
            timeline
        ):
            raise ValueError("receipt timeline mismatch")
        effect = evidence.get("effect")
        keys = ("action_type", "semantic_fingerprint", "targets", "amount")
        if not isinstance(effect, dict) or any(
            key not in effect or _json(effect[key]) != _json(record["intent"][key])
            for key in keys
        ):
            raise ValueError("receipt effect does not match immutable intent")
        source = "save" if receipt_stage == "save_confirmed" else "runtime"
        if evidence.get("source") != source:
            raise ValueError("receipt source mismatch")
        field = "after_game_day" if source == "save" else "observed_game_day"
        day = _day(evidence.get(field))
        if day < _day(record["final_quote"]["game_day"]):
            raise ValueError("receipt predates dispatch quote")
        if source == "save":
            if _timestamp(evidence.get("save_captured_at")) < _timestamp(
                record["dispatch_reserved_at"]
            ):
                raise ValueError("save capture predates dispatch boundary")
            digest = evidence.get("save_sha256")
            if (
                not isinstance(digest, str)
                or re.fullmatch(r"[0-9a-fA-F]{64}", digest) is None
            ):
                raise ValueError("save_sha256 must be a SHA-256 hex digest")
            previous = record.get("runtime_evidence")
            if previous and day < _day(previous["observed_game_day"]):
                raise ValueError("save predates runtime effect observation")

    def settle(self, intent_id, *, receipt_stage, evidence):
        with self.store.connect(immediate=True) as db:
            record = self._load(db, intent_id)
            if not record["send_right_reserved"]:
                raise IntentLedgerError(
                    "cannot settle an intent that never crossed send boundary"
                )
            self._proof(record, receipt_stage, evidence)
            if record["receipt_stage"] == "save_confirmed":
                if receipt_stage != "save_confirmed" or _json(
                    record["evidence"]
                ) != _json(evidence):
                    raise IntentConflict("confirmed save proof is immutable")
                return self._view(db, record)
            if record["state"] not in {
                "dispatch_unknown",
                "posted_pending_observation",
            }:
                raise IntentLedgerError(
                    "cannot settle a definitive zero-Post rejection"
                )
            if record["receipt_stage"] == receipt_stage:
                if _json(record["evidence"]) != _json(evidence):
                    raise IntentConflict("receipt stage already has different proof")
                return self._view(db, record)
            record.update(
                receipt_stage=receipt_stage, evidence=evidence, reason=receipt_stage
            )
            if receipt_stage == "observed_pending_save":
                record.update(
                    state="posted_pending_observation",
                    status="posted_pending_observation",
                    runtime_evidence=evidence,
                )
            else:
                record.update(state="save_confirmed", status="save_confirmed")
                self._release(db, record)
            self._save(db, record)
            self._append(
                db,
                record,
                "settled",
                {"receipt_stage": receipt_stage, "evidence": evidence},
            )
            return self._view(db, record)
