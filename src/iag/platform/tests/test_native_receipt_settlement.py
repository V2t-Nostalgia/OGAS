"""T-073: the platform settles pending native receipts when it observes a new save."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from iag.platform.service import PlatformService
from iag.stellaris.execution.native_runtime import NativeRuntimeOutcome


class Events:
    def __init__(self):
        self.rows = []
        self.settle_agent_save = Mock()

    def event(self, session_id, country_id, kind, payload):
        self.rows.append((kind, payload))


def response(outcome):
    return SimpleNamespace(request_id="play-1", outcome=NativeRuntimeOutcome(outcome))


class SettleNativeReceiptsTests(unittest.TestCase):
    def platform(self, save):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        service = SimpleNamespace(store=SimpleNamespace(path=root / "native.sqlite3"),
                                  provider=SimpleNamespace(output=root))
        return SimpleNamespace(observations=SimpleNamespace(original=save, receipt_save=Mock()), session_id="s1", store=Events(),
                               byoa=SimpleNamespace(native_settled=Mock()),
                               native_composition=SimpleNamespace(cache={("s1", "0", "economy"): service})), service

    def test_each_bound_service_is_settled_from_the_observed_save(self):
        platform, service = self.platform(Path("x.sav"))
        with patch("iag.stellaris.execution.save_reconciliation.reconcile_observed_save",
                   return_value=[response("confirmed"), response("pending")]) as settle:
            PlatformService._settle_native_receipts(platform)
        settle.assert_called_once_with(service.store, Path("x.sav"), service.provider.output / "save-reconciliation.json", observed=unittest.mock.ANY)
        platform.byoa.native_settled.assert_called_once_with("play-1", service.store.path)
        platform.store.settle_agent_save.assert_called_once_with("s1", 0, "play-1", True)
        self.assertEqual([kind for kind, _ in platform.store.rows], ["native_receipt_settled_by_save"])
        self.assertEqual(platform.store.rows[0][1]["outcome"], "confirmed")

    def test_failures_are_recorded_and_no_composition_means_no_work(self):
        platform, _service = self.platform(Path("x.sav"))
        with patch("iag.stellaris.execution.save_reconciliation.reconcile_observed_save",
                   side_effect=ValueError("bad save")):
            PlatformService._settle_native_receipts(platform)
        self.assertEqual(platform.store.rows[0][0], "native_receipt_settlement_failed")
        self.assertIn("bad save", platform.store.rows[0][1]["error"])
        platform.byoa.native_settled.assert_not_called()
        platform.native_composition = None
        with patch("iag.stellaris.execution.save_reconciliation.reconcile_observed_save") as settle:
            PlatformService._settle_native_receipts(platform)
        settle.assert_not_called()


if __name__ == "__main__":
    unittest.main()
