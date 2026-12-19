"""T-073: Windows product path pieces (session binding, runtime world, operator, composition branches)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from iag.stellaris.execution.capability_provider import capability_context
from iag.stellaris.execution.native_windows import (
    RuntimeWorld,
    WindowsPlayOperator,
    bind_session,
    is_windows_session,
    windows_sdk,
)

BUILD = "sha256:" + "1" * 64
FINGERPRINT = "f" * 64


def test_managed_status_is_one_consistent_generation_and_claim():
    from unittest.mock import Mock
    import pytest
    from iag.stellaris.execution.native_windows import current_session_status

    scope = dict(kind="managed_empire", world_generation=4, claim_sequence=2)
    session = dict(pid=15, world_identity=9, instance_id=8, token="token", country_id=12,
                   controller_country_id=0, execution_scope=scope)
    identity = dict(process_id=15, country_id=0, world_identity=9, game_date=1)
    client = Mock(spec=["research_session"])
    reply = client.research_session.return_value
    reply.outcome.value = "confirmed"
    valid = dict(country_id=12, instance_id=8, world_identity=9, world_generation=4, claim_sequence=2)
    reply.target_echo = json.dumps(valid)
    assert current_session_status(client, session, identity=identity) == valid
    client.research_session.assert_called_once()
    for field in ("claim_sequence", "world_generation"):
        reply.target_echo = json.dumps({**valid, field: valid[field]+1})
        with pytest.raises(RuntimeError, match="generation changed"):
            current_session_status(client, session, identity=identity)


class Outcome:
    def __init__(self, value):
        self.value = value


class FakeClient:
    def __init__(self, *, world=20, date=42, country=0, process=10, status=None):
        self.identity = {"world_identity": world, "game_date": date, "country_id": country, "process_id": process}
        self.status_state = status or {"paused": True, "authorized": True, "single_player": True,
                                       "world_identity": world, "instance_id": 30, "country_id": country}
        self.calls = []

    def describe_recovered_commands(self, **_):
        return SimpleNamespace(process_id=10, instance_id=30, sdk_fingerprint=FINGERPRINT, build_id=BUILD)

    def session_identity(self, **_):
        return dict(self.identity)

    def research_session(self, *, operation, **kwargs):
        self.calls.append((operation, kwargs))
        return SimpleNamespace(outcome=Outcome("confirmed"), detail="ok",
                               target_echo=json.dumps({**self.status_state, "game_date": self.identity["game_date"]}))

    def construction_positions(self, *, request_id, country_id):
        return [{"index": 0, "building": "building_a", "colony": country_id}]


class WindowsSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_bind_session_writes_the_runtime_identity_and_binds_the_grant(self):
        client = FakeClient()
        context = bind_session(client, country_id=0, start_ticks="99", game_root=self.root, path=self.root / "s.json")
        self.assertTrue(is_windows_session(context))
        self.assertEqual(json.loads((self.root / "s.json").read_text()), context)
        self.assertEqual((context["world_identity"], context["instance_id"], context["sdk_fingerprint"]),
                         (20, 30, FINGERPRINT))
        operation, arguments = client.calls[0]
        self.assertEqual((operation, arguments["game_date"], arguments["token"]), ("bind", 42, context["token"]))
        with self.assertRaises(ValueError):
            bind_session(FakeClient(country=3), country_id=0, start_ticks="99", game_root=self.root,
                         path=self.root / "other.json")

    def test_capability_context_uses_the_runtime_fingerprint_for_windows_only(self):
        context = {"platform": "windows-x64", "build_id": BUILD, "pid": 10, "start_ticks": "99",
                   "world_identity": 20, "instance_id": 30, "country_id": 0, "sdk_fingerprint": FINGERPRINT}
        value = capability_context(context, windows_sdk(BUILD))
        self.assertEqual((value.sdk_fingerprint, value.build_id), (FINGERPRINT, BUILD))
        with self.assertRaises(ValueError):
            capability_context(context, windows_sdk("sha256:" + "2" * 64))
        with self.assertRaises(ValueError):
            capability_context({**context, "platform": "linux-x86_64"}, windows_sdk(BUILD))
        self.assertTrue(all(c["token_name"] == c["name"] for c in windows_sdk(BUILD)["commands"]))

    def test_runtime_world_reads_resources_and_research_areas_from_game_files(self):
        (self.root / "common" / "strategic_resources").mkdir(parents=True)
        (self.root / "common" / "strategic_resources" / "00.txt").write_text(
            "energy = {\n\ttradable = yes\n}\nminerals = {\n}\n", encoding="utf-8")
        (self.root / "common" / "technology").mkdir(parents=True)
        (self.root / "common" / "technology" / "00.txt").write_text(
            "tech_a = {\n\tcost = 1\n\tarea = physics\n}\ntech_b = {\n\tarea = society\n\tweight = { factor = 1 }\n}\n",
            encoding="utf-8")
        world = RuntimeWorld(FakeClient(), {"game_root": str(self.root)})
        self.assertEqual(world.definitions("CStrategicResource"), ("energy", "minerals"))
        self.assertEqual((world.technology_area("tech_a"), world.technology_area("tech_b"),
                          world.technology_area("tech_c")), ("physics", "society", None))
        self.assertEqual(world.construction_positions(0)[0]["building"], "building_a")
        with self.assertRaises(ValueError):
            world.definitions("CPlanet")

    def test_operator_refreshes_the_date_and_never_claims_or_toggles_a_pause(self):
        client = FakeClient(date=77)
        context = {"pid": 10, "instance_id": 30, "sdk_fingerprint": FINGERPRINT, "build_id": BUILD,
                   "world_identity": 20, "country_id": 0, "token": "a" * 64, "game_date": 42}
        operator = WindowsPlayOperator(client, context, windows_sdk(BUILD), self.root / "op")
        self.assertTrue(operator.status()["paused"])
        self.assertEqual(client.calls[-1][1]["game_date"], 77)
        self.assertTrue(operator.pause())
        self.assertFalse(operator.resume())
        client.status_state["paused"] = False
        self.assertFalse(operator.pause())
        self.assertEqual(operator.capture_window(20).finish(None, "C"), ([], False))
        client.identity["world_identity"] = 21
        with self.assertRaises(RuntimeError):
            operator.status()
        with self.assertRaises(RuntimeError):
            WindowsPlayOperator(client, {**context, "instance_id": 31}, windows_sdk(BUILD), self.root / "op2")


class WindowsActorControlTests(unittest.TestCase):
    def test_windows_sessions_have_no_native_ai_claim_and_still_require_authority(self):
        from iag.stellaris.execution.native_play import NativePlayService

        import threading

        service = SimpleNamespace(authority=SimpleNamespace(execution_authorized=True), _lock=threading.RLock(),
                                  provider=SimpleNamespace(context={"platform": "windows-x64"}))
        control = NativePlayService.control_native_ai(service)
        self.assertEqual((control["method"], control["active"]), ("windows_local_player_rule", False))
        service.authority.execution_authorized = False
        with self.assertRaisesRegex(ValueError, "explicit execution authority"):
            NativePlayService.control_native_ai(service)


if __name__ == "__main__":
    unittest.main()
