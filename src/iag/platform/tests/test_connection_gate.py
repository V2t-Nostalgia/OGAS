"""Switching a native endpoint must revoke its old execution authority."""

from __future__ import annotations

import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from iag.platform.service import PlatformService
from iag.platform.session_policy import (
    LiveSessionGate,
    SessionEvidence,
    SessionEvidenceKind,
    SessionMode,
)


class ConnectionGateTests(unittest.TestCase):
    def test_endpoint_change_waits_out_old_probe_then_revokes_its_authority(self):
        with TemporaryDirectory() as temporary:
            service = PlatformService(Path(temporary) / "data")
            service.gate = LiveSessionGate(
                epoch=service.gate.epoch, lease_dir=Path(temporary) / "leases"
            )
            service.executor.gate = service.gate
            service.save_settings({"native_endpoint": "old-pipe"})
            entered, release, changed = (
                threading.Event(),
                threading.Event(),
                threading.Event(),
            )
            errors = []

            def observe_old(_):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("Old probe was not released")
                service.gate.observe(
                    SessionEvidence(
                        epoch=service.gate.epoch,
                        mode=SessionMode.SINGLE_PLAYER,
                        kind=SessionEvidenceKind.NATIVE_SESSION_STATE,
                        source="stellaris_runtime",
                        reason="Fixture old endpoint",
                        authorized_country_ids=(0,),
                    )
                )

            def poll():
                try:
                    service._poll_session()
                except Exception as error:  # noqa: BLE001 - propagate worker failures to assertion
                    errors.append(error)

            def switch():
                try:
                    service.save_settings({"native_endpoint": "new-pipe"})
                    changed.set()
                except Exception as error:  # noqa: BLE001 - propagate worker failures to assertion
                    errors.append(error)

            first = threading.Thread(target=poll)
            second = threading.Thread(target=switch)
            try:
                with patch.object(
                    service,
                    "session_producer",
                    return_value=SimpleNamespace(poll=observe_old),
                ):
                    first.start()
                    self.assertTrue(entered.wait(2))
                    second.start()
                    self.assertFalse(changed.wait(0.05))
                    release.set()
                    first.join(timeout=3)
                    second.join(timeout=3)
                    self.assertTrue(changed.is_set())
                    self.assertEqual(errors, [])
                    self.assertFalse(service.gate.status().write_allowed)
                    self.assertEqual(service.settings()["native_endpoint"], "new-pipe")
            finally:
                release.set()
                if first.ident is not None:
                    first.join(timeout=5)
                if second.ident is not None:
                    second.join(timeout=5)
                service.close()


if __name__ == "__main__":
    unittest.main()
