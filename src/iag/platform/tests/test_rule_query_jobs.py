"""Slow real-style index builds must not monopolize the platform's service lock."""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch

from apps.platform_backend.__main__ import make_server
from iag.platform.execution import PlatformExecutor
from iag.platform.service import PlatformService
from iag.platform.ui_messages import error_message
from iag.rules.load_order import ContentPathOutsideLayerError


class RuleQueryJobTests(unittest.TestCase):
    def test_linked_rule_path_failure_has_specific_status(self):
        with TemporaryDirectory() as temporary:
            service = PlatformService(Path(temporary))
            try:
                message = 'Content symlink escapes layer root: linked/common/achievements.txt'
                with patch.object(service, '_build_rules', side_effect=ContentPathOutsideLayerError(message)):
                    with self.assertRaises(ContentPathOutsideLayerError):
                        service.rules()
                self.assertEqual(service.status()['rules_index'], {
                    'stage': 'failed', 'error': message, 'error_code': 'content_path_outside_layer',
                })
                self.assertEqual(error_message(message)['key'], 'rules.index.recovery_linked')
            finally:
                service.close()

    def exercise_slow_index(self, *, change_configuration):
        with TemporaryDirectory() as temporary:
            service = PlatformService(Path(temporary))
            service.save_settings(
                {"game_root": "fixture-game", "autonomy_enabled": False}
            )
            started, release = threading.Event(), threading.Event()
            closed = []

            class Index:
                package = {"status": "ready", "files": 1}
                index_source = "built"

                def search(self, *args, **kwargs):
                    return [{"key": "slow_rule", "source": "fixture.txt"}]

                def close(self):
                    closed.append(True)

            def build(**kwargs):
                started.set()
                if not release.wait(10):
                    raise RuntimeError("Test did not release the slow index")
                return Index()

            server, token = make_server(service)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def request(route, body=None):
                data = None if body is None else json.dumps(body).encode()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{server.server_port}/api/platform/{route}",
                    data=data,
                    headers={
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/json",
                    },
                )
                with urllib.request.urlopen(req, timeout=2) as response:
                    return json.load(response)

            try:
                with (
                    patch("iag.rules.RuleService", side_effect=build),
                    patch.object(
                        PlatformExecutor,
                        "broker",
                        new_callable=PropertyMock,
                        return_value=object(),
                    ),
                    patch.object(service, "_ensure_rule_native_validators"),
                ):
                    for body in ({"query": " \t ", "background": True},
                                 {"key": "\n", "query": "", "background": True}):
                        with self.assertRaises(urllib.error.HTTPError) as rejected:
                            request("rules/query", body)
                        self.assertEqual(rejected.exception.code, 400)
                        with rejected.exception as response:
                            self.assertEqual(json.load(response)["error_message"]["key"], "platform.error.rules_query")
                    self.assertFalse(started.is_set())
                    self.assertEqual(service.jobs, {})
                    job = request(
                        "rules/query", {"query": "slow_rule", "background": True}
                    )["job"]
                    self.assertTrue(started.wait(2))
                    # These requests finish while the parser is still deliberately
                    # blocked. A synchronous query/global-lock build would time out.
                    self.assertFalse(request("status")["session"]["write_allowed"])
                    request("settings", {"poll_seconds": 2})
                    self.assertEqual(
                        request("jobs/" + job["job_id"])["state"], "running"
                    )
                    if change_configuration:
                        request("settings", {"game_root": "different-game"})
                    release.set()
                    deadline = time.monotonic() + 5
                    while (
                        job["state"] in {"queued", "running"}
                        and time.monotonic() < deadline
                    ):
                        job = request("jobs/" + job["job_id"])
                        time.sleep(0.01)
                    if change_configuration:
                        self.assertEqual(job["state"], "failed")
                        self.assertIn("configuration changed", job["error"])
                        self.assertIsNone(service._rules)
                        self.assertEqual(closed, [True])
                    else:
                        self.assertEqual(job["state"], "completed")
                        self.assertEqual(
                            job["result"]["results"][0]["key"], "slow_rule"
                        )
            finally:
                release.set()
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
                service.close()

    def test_background_query_does_not_block_status_or_settings(self):
        self.exercise_slow_index(change_configuration=False)

    def test_changed_configuration_cannot_publish_an_old_index(self):
        self.exercise_slow_index(change_configuration=True)


if __name__ == "__main__":
    unittest.main()
