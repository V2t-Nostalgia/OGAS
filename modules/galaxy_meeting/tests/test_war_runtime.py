"""Durable formal-war protocol tests; no Matrix or game writes are performed."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

MODULE_ROOT = Path(__file__).resolve().parents[1]
PROJECT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(MODULE_ROOT))
sys.path.insert(0, str(PROJECT / "src"))

from ogas_galaxy_meeting.context import (
    CountryIdentity,
    IdentityControl,
    MeetingSettings,
)
from ogas_galaxy_meeting.mail.base import PoliticalEntityRef, RoomSession
from ogas_galaxy_meeting.mail.diplomacy.DiplomaticNote import (
    DeclarationNote,
    DeclarationPayload,
    DeclarationType,
    ResponseDecision,
    ResponseNote,
    ResponsePayload,
    UltimatumNote,
    UltimatumPayload,
    VisibilityRange,
)
from ogas_galaxy_meeting.mail.types import mail_adaptor
from ogas_galaxy_meeting.service import SessionConfig, create_service
from ogas_galaxy_meeting.system.gameDate import GameDate
from ogas_galaxy_meeting.system.systemAction import (
    DISPUTE_CB_DURATION_DAYS,
    ENFORCE_DEMANDS_WAR_GOAL_ID,
    GameActionConflict,
    NoteDeliveryState,
)
from ogas_galaxy_meeting.transport import MemoryMatrixTransport, TransportAuthError
from iag.diplomacy import DiplomacyAdapter



TOKEN = "war-runtime-token-0123456789"
COUNTRIES = [
    CountryIdentity(country_id="1", display_name="Alpha", mxid="@a:test", control=IdentityControl.LLM),
    CountryIdentity(country_id="2", display_name="Beta", mxid="@b:test", control=IdentityControl.LLM),
]


def uid(value: int) -> str:
    return f"00000000-0000-0000-0000-{value:012d}"


def grant_evidence():
    return {
        "status": "confirmed_by_save",
        "verified": True,
        "evidence": {
            "action_type": "grant_diplomatic_dispute_cb",
            "verification": "later_save_exact_postcondition",
            "observed": {
                "casus_belli": [
                    {"type": "cb_ogas_diplomatic_dispute", "owner": "1", "country": "2"}
                ]
            },
        },
    }


def war_evidence():
    return {
        "status": "confirmed_by_save",
        "verified": True,
        "evidence": {
            "action_type": "declare_war",
            "verification": "later_save_exact_postcondition",
            "observed": {
                "wars": [
                    {
                        "war_id": 7,
                        "actor": "1",
                        "target": "2",
                        "war_goal_id": ENFORCE_DEMANDS_WAR_GOAL_ID,
                    }
                ]
            },
        },
    }


class LocalWarTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "war.sqlite3"
        self.transport = MemoryMatrixTransport()
        self.service = create_service(self.db_path, transport=self.transport)
        self.service.configure_session(
            SessionConfig(
                session_id="war-session",
                start_date=GameDate(year=2300, month=1, day=1),
                countries=COUNTRIES,
            )
        )
        await self.service.ensure_lobby()

    async def asyncTearDown(self):
        try:
            self.service.close()
        except Exception:
            pass
        self.temp.cleanup()

    async def ultimatum(
        self,
        mail_id: str,
        *,
        deadline: GameDate | None = None,
    ) -> dict:
        return await self.service.execute_action(
            "1",
            {
                "action": "mail_send",
                "recipients": ["2"],
                "content": "Withdraw from the corridor.",
                "msg_type": "ultimatum",
                "request_id": mail_id,
                "payload": {
                    "demands": ["Withdraw all claims from the corridor"],
                    "deadline": (deadline or GameDate(year=2300, month=2, day=1)).model_dump(),
                    "consequenceSequence": ["A dispute casus belli will be granted."],
                },
            },
        )

    async def response(self, mail_id: str, ultimatum_id: str, decision: str) -> dict:
        return await self.service.execute_action(
            "2",
            {
                "action": "mail_send",
                "recipients": ["1"],
                "content": f"Formal {decision}.",
                "msg_type": "response",
                "reply_to": ultimatum_id,
                "request_id": mail_id,
                "payload": {"decision": decision},
            },
        )

    async def declaration(
        self,
        mail_id: str,
        ultimatum_id: str | None,
        *,
        effective_at: GameDate | None = None,
    ) -> dict:
        parameters = {}
        if ultimatum_id is not None:
            parameters["ultimatum_id"] = ultimatum_id
            parameters["war_goal_id"] = ENFORCE_DEMANDS_WAR_GOAL_ID
        payload = {"declarationType": "war", "parameters": parameters}
        if effective_at is not None:
            payload["effectiveAt"] = effective_at.model_dump()
        return await self.service.execute_action(
            "1",
            {
                "action": "mail_send",
                "recipients": ["2"],
                "content": "The demands remain unmet.",
                "msg_type": "declaration",
                "request_id": mail_id,
                "payload": payload,
            },
        )

    async def test_reject_grants_cb_and_war_waits_for_confirmed_save(self):
        ultimatum_id = uid(101)
        await self.ultimatum(ultimatum_id)
        rejected = await self.response(uid(102), ultimatum_id, "reject")
        self.assertEqual(rejected["game_action"]["status"], "accepted")

        actions = self.service.pending_game_actions("1")
        self.assertEqual([item["system_action_type"] for item in actions], ["grant_diplomatic_dispute_cb"])
        grant = actions[0]
        self.assertEqual(grant["actor_country_id"], "1")
        self.assertEqual(grant["target_country_id"], "2")
        self.assertEqual(grant["source_mail_id"], uid(102))
        self.assertEqual(grant["effective"], "immediately")
        self.assertEqual(grant["parameters"], {"duration_days": DISPUTE_CB_DURATION_DAYS})

        declaration_id = uid(103)
        await self.declaration(declaration_id, ultimatum_id)
        actions = self.service.pending_game_actions("1")
        by_type = {item["system_action_type"]: item for item in actions}
        declare = by_type["declare_war"]
        self.assertEqual(declare["status"], "blocked")
        self.assertEqual(declare["dependency_id"], grant["id"])
        self.assertEqual(declare["parameters"], {"war_goal_id": ENFORCE_DEMANDS_WAR_GOAL_ID})

        acknowledged = self.service.record_game_action_result("1", grant["id"], {"ok": True})
        self.assertEqual(acknowledged["status"], "provisional_pending_save")
        self.assertIn("confirmation_error", acknowledged["result"])
        self.assertIn("grant_diplomatic_dispute_cb", [item["system_action_type"] for item in self.service.pending_game_actions("1")])

        scheduled = self.service.record_game_action_result(
            "1", grant["id"], {"status": "scheduled", "verified": False}
        )
        self.assertEqual(scheduled["status"], "scheduled")
        uncertain = self.service.record_game_action_result(
            "1", grant["id"], {"status": "uncertain", "verified": False}
        )
        self.assertEqual(uncertain["status"], "uncertain")
        self.assertIn("grant_diplomatic_dispute_cb", [item["system_action_type"] for item in self.service.pending_game_actions("1")])

        weak = self.service.record_game_action_result(
            "1",
            grant["id"],
            {"status": "confirmed_by_save", "verified": False, "evidence": grant_evidence()["evidence"]},
        )
        self.assertEqual(weak["status"], "provisional_pending_save")
        self.assertNotEqual(weak["status"], "confirmed_by_save")

        confirmed = self.service.record_game_action_result("1", grant["id"], grant_evidence())
        self.assertEqual(confirmed["status"], "confirmed_by_save")
        remaining = self.service.pending_game_actions("1")
        self.assertEqual([item["system_action_type"] for item in remaining], ["declare_war"])
        self.assertEqual(remaining[0]["status"], "pending")

        replay = self.service.record_game_action_result("1", grant["id"], grant_evidence())
        self.assertEqual(replay["status"], "confirmed_by_save")
        war = self.service.record_game_action_result("1", declare["id"], war_evidence())
        self.assertEqual(war["status"], "confirmed_by_save")
        self.assertEqual(self.service.pending_game_actions("1"), [])
        self.assertTrue(self.service.game_actions.has_action("war-session", "1", grant["id"]))
        self.assertEqual(
            self.service.game_actions._action(grant["id"])["status"],
            "confirmed_by_save",
        )

        self.service.close()
        self.service = create_service(self.db_path, transport=MemoryMatrixTransport())
        self.assertEqual(self.service.pending_game_actions("1"), [])
        self.assertEqual(
            self.service.game_actions._action(grant["id"])["status"],
            "confirmed_by_save",
        )

    async def test_accept_on_deadline_is_timely_and_prevents_escalation(self):
        ultimatum_id = uid(111)
        await self.ultimatum(ultimatum_id)
        await self.service.update_game_date(GameDate(year=2300, month=2, day=1))
        accepted = await self.response(uid(112), ultimatum_id, "accept")
        self.assertEqual(accepted["game_action"]["status"], "accepted")
        self.assertEqual(self.service.pending_game_actions("1"), [])
        await self.service.update_game_date(GameDate(year=2300, month=2, day=2))
        self.assertEqual(self.service.pending_game_actions("1"), [])
        count = self.service.db.execute("SELECT COUNT(*) FROM ogas_game_actions").fetchone()[0]
        self.assertEqual(count, 0)

    async def test_deadline_equality_then_expiry_and_late_accept(self):
        ultimatum_id = uid(121)
        deadline = GameDate(year=2300, month=2, day=1)
        await self.ultimatum(ultimatum_id, deadline=deadline)
        await self.service.update_game_date(deadline)
        self.assertEqual(self.service.pending_game_actions("1"), [])
        await self.service.update_game_date(GameDate(year=2300, month=2, day=2))
        actions = self.service.pending_game_actions("1")
        self.assertEqual(len(actions), 1)
        grant = actions[0]
        self.assertEqual(grant["system_action_type"], "grant_diplomatic_dispute_cb")
        self.assertEqual(grant["effective"], "scheduled")
        self.assertEqual(grant["effectiveAfter"], {"year": 2300, "month": 2, "day": 2})
        self.assertEqual(grant["parameters"]["duration_days"], 360)

        late = await self.response(uid(122), ultimatum_id, "accept")
        self.assertEqual(late["game_action"]["status"], "late")
        actions = self.service.pending_game_actions("1")
        self.assertEqual([item["id"] for item in actions], [grant["id"]])

        self.service.close()
        self.service = create_service(self.db_path, transport=MemoryMatrixTransport())
        restored = self.service.pending_game_actions("1")
        self.assertEqual(restored[0]["id"], grant["id"])
        self.assertEqual(restored[0]["effectiveAfter"], grant["effectiveAfter"])

    async def test_uncertain_ultimatum_send_is_not_treated_as_delivered(self):
        class FailingUltimatumTransport:
            def __init__(self, inner):
                self.inner = inner
                self.identity = inner.identity

            def __getattr__(self, name):
                return getattr(self.inner, name)

            async def send_message(self, room_id, content, txn_id):
                mail = content.get("org.galaxymeeting.mail", {})
                if mail.get("msgType") == "ultimatum":
                    raise RuntimeError("simulated uncertain delivery")
                return await self.inner.send_message(room_id, content, txn_id)

        self.service.transport = FailingUltimatumTransport(self.transport)
        ultimatum_id = uid(131)
        result = await self.ultimatum(ultimatum_id)
        self.assertEqual(result["status"], "uncertain")
        await self.service.update_game_date(GameDate(year=2300, month=3, day=1))
        self.assertEqual(self.service.pending_game_actions("1"), [])
        row = self.service.db.execute(
            "SELECT delivery_state FROM ogas_war_sources WHERE session_id=? AND mail_id=?",
            ("war-session", ultimatum_id),
        ).fetchone()
        self.assertEqual(row["delivery_state"], "uncertain")

    async def test_uncertain_response_does_not_materialize_cb(self):
        class FailingResponseTransport:
            def __init__(self, inner):
                self.inner = inner
                self.identity = inner.identity

            def __getattr__(self, name):
                return getattr(self.inner, name)

            async def send_message(self, room_id, content, txn_id):
                mail = content.get("org.galaxymeeting.mail", {})
                if mail.get("msgType") == "response":
                    raise RuntimeError("simulated uncertain response")
                return await self.inner.send_message(room_id, content, txn_id)

        ultimatum_id = uid(135)
        await self.ultimatum(ultimatum_id)
        self.service.transport = FailingResponseTransport(self.transport)
        result = await self.response(uid(136), ultimatum_id, "reject")
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(self.service.pending_game_actions("1"), [])
        self.service.game_actions.mark_delivered(
            "war-session", uid(136), self.service.current_date
        )
        actions = self.service.pending_game_actions("1")
        self.assertEqual([item["system_action_type"] for item in actions], ["grant_diplomatic_dispute_cb"])

    async def test_identical_mail_retry_normalizes_only_selected_room(self):
        ultimatum_id = uid(171)
        first = await self.ultimatum(ultimatum_id)
        self.assertEqual(first["status"], "sent")
        repeated = await self.ultimatum(ultimatum_id)
        self.assertEqual(repeated["mail_id"], ultimatum_id)
        self.assertEqual(repeated["status"], "sent")
        self.assertEqual(list(self.service.outbox).count(ultimatum_id), 1)
        with self.assertRaises(ValueError):
            await self.service.execute_action(
                "1",
                {
                    "action": "mail_send",
                    "recipients": ["2"],
                    "content": "Different content under the same mail id.",
                    "msg_type": "ultimatum",
                    "request_id": ultimatum_id,
                    "payload": {
                        "demands": ["Withdraw all claims from the corridor"],
                        "deadline": {"year": 2300, "month": 2, "day": 1},
                        "consequenceSequence": ["A dispute casus belli will be granted."],
                    },
                },
            )

    async def test_offline_mode_has_explicit_local_acceptance_room(self):
        offline = create_service(Path(self.temp.name) / "offline.sqlite3")
        try:
            offline.configure_session(
                SessionConfig(
                    session_id="offline-war",
                    start_date=GameDate(year=2300, month=1, day=1),
                    countries=COUNTRIES,
                )
            )
            ultimatum_id = uid(181)
            sent = await offline.execute_action(
                "1",
                {
                    "action": "mail_send",
                    "recipients": ["2"],
                    "content": "Demands.",
                    "msg_type": "ultimatum",
                    "request_id": ultimatum_id,
                    "payload": {
                        "demands": ["Withdraw"],
                        "deadline": {"year": 2300, "month": 2, "day": 1},
                        "consequenceSequence": ["Dispute CB"],
                    },
                },
            )
            self.assertEqual(sent["status"], "local")
            self.assertTrue(offline.outbox[ultimatum_id]["room_id"].startswith("offline:offline-war:private:"))
            rejected = await offline.execute_action(
                "2",
                {
                    "action": "mail_send",
                    "recipients": ["1"],
                    "content": "Rejected.",
                    "msg_type": "response",
                    "reply_to": ultimatum_id,
                    "request_id": uid(182),
                    "payload": {"decision": "reject"},
                },
            )
            self.assertEqual(rejected["status"], "local")
            self.assertEqual(rejected["game_action"]["status"], "accepted")
            self.assertEqual(
                [item["system_action_type"] for item in offline.pending_game_actions("1")],
                ["grant_diplomatic_dispute_cb"],
            )
        finally:
            offline.close()

    async def test_forged_response_target_full_refs_and_contradiction(self):
        ultimatum_id = uid(141)
        await self.ultimatum(ultimatum_id)
        with self.assertRaises(ValueError):
            await self.service.execute_action(
                "1",
                {
                    "action": "mail_send",
                    "recipients": ["2"],
                    "content": "A sender cannot answer its own ultimatum.",
                    "msg_type": "response",
                    "reply_to": ultimatum_id,
                    "request_id": uid(142),
                    "payload": {"decision": "reject"},
                },
            )

        alpha = self.service.identities["1"].political_ref()
        beta = self.service.identities["2"].political_ref()
        forged_recipient = alpha.model_copy(update={"name": "Impostor"})
        forged = ResponseNote(
            id=UUID(uid(143)),
            fromPoliticalEntityRef=[beta],
            toPoliticalEntityRef=[forged_recipient],
            selectedRoom=RoomSession(room="pending"),
            content="Formal accept.",
            visibility=VisibilityRange.PRIVATE,
            replyTo=UUID(ultimatum_id),
            payload=ResponsePayload(decision=ResponseDecision.ACCEPT),
        )
        with self.assertRaises(PermissionError):
            await self.service.execute_action(
                "2", {"action": "mail_submit", "mail": forged.model_dump(mode="json")}
            )

        accepted = await self.response(uid(144), ultimatum_id, "accept")
        self.assertEqual(accepted["game_action"]["status"], "accepted")
        with self.assertRaises(ValueError):
            await self.response(uid(145), ultimatum_id, "reject")
        self.assertEqual(self.service.pending_game_actions("1"), [])

    async def test_immutable_source_and_session_scope(self):
        ultimatum_id = uid(151)
        await self.ultimatum(ultimatum_id)
        stored = mail_adaptor.validate_python(self.service.outbox[ultimatum_id]["mail"])
        changed = stored.model_copy(deep=True)
        changed.payload.deadline = GameDate(year=2300, month=3, day=1)
        with self.assertRaises(GameActionConflict):
            self.service.game_actions.ingest_note(
                "war-session",
                changed,
                self.service._game_action_identities(),
                delivery_state=NoteDeliveryState.DELIVERED,
                current_date=self.service.current_date,
                strict=True,
            )

        await self.response(uid(152), ultimatum_id, "reject")
        grant = self.service.pending_game_actions("1")[0]
        self.assertEqual(self.service.pending_game_actions("2"), [])
        with self.assertRaises(PermissionError):
            self.service.record_game_action_result("2", grant["id"], {"status": "uncertain"})
        self.assertEqual(self.service.game_actions.list_actions("other-session", "1"), [])
        self.assertEqual(len(self.service.game_actions.list_actions("war-session", "1")), 1)

    async def test_war_declaration_without_ultimatum_is_visible_and_inert(self):
        result = await self.declaration(uid(161), None)
        self.assertEqual(result["game_action"]["status"], "ignored")
        self.assertIn("ultimatum", result["game_action"]["reason"])
        self.assertEqual(self.service.pending_game_actions("1"), [])

    async def test_model_output_contract_contains_formal_war_examples(self):
        self.service._add_trigger("schema:1", "1", "annual_review", {})
        adapter = DiplomacyAdapter(
            self.db_path,
            transport_mode="memory",
        )
        adapter._service = self.service
        invocations = await adapter.model_invocations("1")
        self.assertIn("PlanBook", invocations[0]["planning_contract"])
        contract = adapter.action_contracts("mail_send")
        json.dumps(contract)
        examples = contract["formal_war_protocol"]
        self.assertEqual(examples["ultimatum"]["msg_type"], "ultimatum")
        self.assertIn("deadline", examples["ultimatum"]["payload"])
        self.assertEqual(examples["response"]["reply_to"], "<existing ultimatum UUID>")
        self.assertEqual(examples["response"]["payload"]["decision"], "accept|reject")
        self.assertEqual(
            examples["war_declaration"]["payload"]["parameters"]["war_goal_id"],
            ENFORCE_DEMANDS_WAR_GOAL_ID,
        )
        self.assertTrue(any("never declares war automatically" in rule for rule in examples["rules"]))

    async def test_game_action_result_is_not_a_player_action(self):
        with self.assertRaises(PermissionError):
            await self.service.execute_action(
                "1",
                {
                    "action": "game_actions.result",
                    "action_id": uid(190),
                    "result": {"status": "confirmed_by_save"},
                },
            )
