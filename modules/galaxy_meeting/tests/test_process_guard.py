import asyncio
import copy
import unittest
from unittest.mock import AsyncMock, Mock

from ogas_galaxy_meeting.service import SessionConfig, create_service
from ogas_galaxy_meeting.system.gameDate import GameDate
from ogas_galaxy_meeting.transport import MemoryMatrixTransport


class ProcessGuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.allowed = True
        self.transport = MemoryMatrixTransport()
        self.service = create_service(transport=self.transport, write_allowed=lambda: self.allowed)
        self.service.configure_session(SessionConfig(session_id="fixture",
            start_date=GameDate(year=2200, month=1, day=1), countries=[
                {"country_id": str(i), "display_name": str(i), "mxid": f"@c{i}:test", "control": "llm"}
                for i in (0, 1)]))
        await self.service.ensure_lobby()

    async def asyncTearDown(self):
        await self.service.stop_polling()
        self.service.close()

    async def test_lock_during_async_lock_wait_blocks_action_and_clock(self):
        await self.service._lock.acquire()
        task = asyncio.create_task(self.service.execute_action("0", {
            "action": "mail_send", "recipients": ["1"], "content": "denied"}))
        clock = asyncio.create_task(self.service.update_game_date(GameDate(year=2200, month=2, day=1)))
        await asyncio.sleep(0)
        self.allowed = False
        self.service._lock.release()
        for pending in (task, clock):
            with self.assertRaises(PermissionError):
                await pending
        self.assertEqual(self.service.outbox, {})
        self.assertEqual(self.service.current_date.month, 1)

    async def test_sync_result_is_not_ingested_after_latch(self):
        async def sync(*args, **kwargs):
            self.allowed = False
            return {"events": [{"event_id": "new"}], "next_batch": "advance"}
        self.transport.sync = AsyncMock(side_effect=sync)
        self.service.record_matrix_message = AsyncMock()
        cursor = self.service.sync_cursor
        with self.assertRaises(PermissionError):
            await self.service.poll_transport_once()
        self.service.record_matrix_message.assert_not_called()
        self.assertEqual(self.service.sync_cursor, cursor)

    async def test_reconciliation_does_not_publish_after_network_wait(self):
        result = await self.service.execute_action("0", {
            "action": "mail_send", "recipients": ["1"], "content": "sent once"})
        entry = self.service.outbox[result["mail_id"]]
        entry.update(status="uncertain", event_id=None)
        before = copy.deepcopy(entry)
        async def find(*args):
            self.allowed = False
            return "$already-delivered"
        self.transport.find_delivery = AsyncMock(side_effect=find)
        self.service.game_actions.mark_delivered = Mock()
        with self.assertRaises(PermissionError):
            await self.service.reconcile_delivery("0", result["mail_id"])
        self.assertEqual(entry, before)
        self.service.game_actions.mark_delivered.assert_not_called()

    async def test_inflight_send_retains_uncertain_identity_without_followup(self):
        original = self.transport.send_message
        async def send(*args, **kwargs):
            event = await original(*args, **kwargs)
            self.allowed = False
            return event
        self.transport.send_message = AsyncMock(side_effect=send)
        self.service.game_actions.mark_delivered = Mock()
        result = await self.service.execute_action("0", {
            "action": "mail_send", "recipients": ["1"], "content": "in flight"})
        self.assertEqual(result["status"], "uncertain")
        self.assertTrue(result["event_id"])
        self.assertIn(result["mail_id"], self.service.outbox)
        self.transport.send_message.assert_awaited_once()
        self.service.game_actions.mark_delivered.assert_not_called()

    async def test_recovery_and_background_poll_are_gated(self):
        self.allowed = False
        self.transport.sync = AsyncMock()
        with self.assertRaises(PermissionError):
            await self.service.recover()
        with self.assertRaises(PermissionError):
            await self.service.start_polling()
        self.assertIsNone(self.service._poll_task)
        self.allowed = True
        await self.service.start_polling(interval_seconds=0.01)
        self.allowed = False
        await asyncio.wait_for(self.service._poll_task, 1)
        self.transport.sync.assert_not_called()

    async def test_guard_failure_is_closed(self):
        self.service._write_allowed = Mock(side_effect=TimeoutError("fixture"))
        with self.assertRaises(PermissionError):
            self.service.set_settings()

    async def test_trigger_wait_does_not_acknowledge_after_latch(self):
        trigger = {"country_id": "0", "kind": "annual_review", "status": "pending",
                   "context": {"through_seq": 0}, "results": {}}
        self.service.triggers["t"] = trigger
        await self.service._lock.acquire()
        task = asyncio.create_task(self.service.finish_trigger("t", "0", []))
        await asyncio.sleep(0)
        self.allowed = False
        self.service._lock.release()
        with self.assertRaises(PermissionError):
            await task
        self.assertNotIn("actions", trigger)
        self.assertEqual(trigger["status"], "pending")

    async def test_recovery_read_cannot_commit_after_latch(self):
        result = await self.service.execute_action("0", {
            "action": "mail_send", "recipients": ["1"], "content": "recover"})
        entry = self.service.outbox[result["mail_id"]]
        entry.update(status="pending", event_id=None)
        before = copy.deepcopy(entry)
        async def find(*args):
            self.allowed = False
            return "$existing"
        self.transport.find_delivery = AsyncMock(side_effect=find)
        with self.assertRaises(PermissionError):
            await self.service.recover()
        self.assertEqual(entry, before)
