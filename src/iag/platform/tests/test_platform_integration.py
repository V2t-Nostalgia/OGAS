"""Local composition tests; simulated saves/native execution are explicitly fixtures."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

import pytest

from apps.platform_backend.__main__ import make_server
from iag.platform.execution import PlatformExecutor
from iag.platform.observation import ObservationSource
from iag.platform.service import PlatformService
from iag.platform.tests._guard_fixture import install_guard_provider
from iag.platform.session_policy import (
    SessionEvidence,
    SessionEvidenceKind,
    SessionMode,
)
from iag.stellaris.execution.action_registry import (
    ActionRisk,
    BackendId,
    ResearchTarget,
    builtin_action_registry,
)
from iag.stellaris.execution.broker import (
    BackendExecutionResult,
    CandidateIdentity,
    ExecutionAuthority,
    ExecutionBroker,
    PreparedAction,
    SourceSnapshot,
)


def save_fixture(path, date):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("meta", f'date="{date}"\n')
        archive.writestr(
            "gamestate",
            'country=\n{\n0=\n{\nname="First"\n}\n1=\n{\nname="Second"\n}\n}\n',
        )


@pytest.mark.parametrize("damaged_member", [False, True])
def test_bound_desktop_waits_for_complete_monthly_autosave(tmp_path, monkeypatch, damaged_member):
    saves = tmp_path / "campaign"
    saves.mkdir()
    save_fixture(saves / "manual.sav", "2200.01.30")
    monthly = saves / "autosave_2200.02.01.sav"
    service = PlatformService(tmp_path / "platform", windows_desktop=True)
    try:
        service.save_settings({"save_directory": str(saves)})
        assert service.observe()
        service._desktop_native = True
        service._campaign_binding = {"state": "bound", "source": "runtime"}
        live = {"in_campaign": True, "date": "2200.02.01", "paused": False}
        monkeypatch.setattr(service, "_live_campaign_identity", lambda: live)
        monkeypatch.setattr(service, "_check_saves_since_launch", lambda: None)
        monthly.write_bytes(b"PK\x03\x04")
        waiting = service.observe_at_startup()
        assert waiting == {"state": "observed", "changed": False, "game_date": "2200.01.30"}
        assert "observation" not in service.errors
        live["paused"] = True
        assert not service.observe()
        live["date"] = "2200.02.02"
        if damaged_member:
            save_fixture(monthly, "2200.02.01")
            # A ZIP whose central directory and metadata survived but whose gamestate did not.
            monthly.write_bytes(monthly.read_bytes().replace(b'name="First"', b'name="Other"'))
            with zipfile.ZipFile(monthly) as archive:
                assert archive.testzip() == "gamestate"
        failed = service.tick(run_models=False)
        assert failed["state"] == "observation_unavailable"
        assert monthly.name in service.errors["observation"]
        assert service.observations.game_date == "2200.01.30"
        save_fixture(monthly, "2200.02.01")
        assert service.observe_at_startup() == {"state": "observed", "changed": True, "game_date": "2200.02.01"}
        assert "observation" not in service.errors
    finally:
        service.close()


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.service = PlatformService(self.root / "data")
        self.service.register_empire({"country_id": 0, "name": "First"})
        self.service.register_empire({"country_id": 1, "name": "Second"})

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def test_empires_share_runtime_without_repeating_crash_recovery(self):
        from iag.harness.storage import HarnessStore

        with patch.object(HarnessStore, "recover_inflight") as recover:
            first = self.service.harness(0)
            second = self.service.harness(1)
        self.assertIs(first, second)
        recover.assert_called_once()
        first.configure_empire("default", "0", directive="Protect the first empire")
        first.configure_empire("default", "1", directive="Develop the second empire")
        self.assertEqual(
            first.store.empire("default", "0")["directive"], "Protect the first empire"
        )
        self.assertEqual(
            second.store.empire("default", "1")["directive"],
            "Develop the second empire",
        )
        self.service.store.message("default", 0, "military", "user", "Private order")
        self.assertEqual(self.service.store.messages("default", 1), [])

    def test_unbounded_selection_obeys_player_toggle_and_normal_country_types(self):
        blocks = {key: f'name="Empire {key}"\ntype="default"\n' for key in range(7)}
        blocks[7] = 'name="Fallen"\ngovernment={ type=default }\ntype="fallen_empire"'
        blocks[8] = 'name="Awakened"\ntype=awakened_fallen_empire'
        blocks[9] = 'name="Enclave"\ntype=enclave'
        self.service.observations.snapshot = SimpleNamespace(
            index=SimpleNamespace(
                player_countries=lambda: (0,), numeric_map=lambda _: blocks
            )
        )
        selected = self.service.select_empires(
            {"manage_player": True, "ai_country_ids": [1, 2, 3, 4, 5, 6]}
        )
        self.assertEqual(sum(e["enabled"] for e in selected["empires"]), 7)
        self.assertEqual(selected["selection"]["normal_empire_count"], 7)
        self.assertEqual(selected["selection"]["max_ai_empires"], 6)
        for invalid in ([7], [8], [9], [1, 1], [0]):
            with self.assertRaises(ValueError):
                self.service.select_empires(
                    {"manage_player": False, "ai_country_ids": invalid}
                )
        self.service.select_empires(
            {"manage_player": False, "ai_country_ids": [1, 2, 3, 4, 5, 6]}
        )
        self.assertFalse(self.service.empire_enabled(0))
        self.assertTrue(self.service.empire_enabled(6))

    def test_loopback_requires_token_and_preserves_scoped_config(self):
        server, token = make_server(self.service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        endpoint = f"http://127.0.0.1:{server.server_port}/api/platform/"
        try:
            with self.assertRaises(urllib.error.HTTPError) as unauthorized:
                urllib.request.urlopen(endpoint + "status")
            self.assertEqual(unauthorized.exception.code, 401)
            request = urllib.request.Request(
                endpoint + "empires/0/config",
                data=json.dumps(
                    {"execution_authorized": True, "allowed_actions": ["stop_research"]}
                ).encode(),
                headers={
                    "Authorization": "Bearer " + token,
                    "Content-Type": "application/json",
                },
            )
            with urllib.request.urlopen(request) as response:
                value = json.load(response)
            self.assertTrue(value["execution_authorized"])
            self.assertFalse(self.service.empire_config(1)["execution_authorized"])
            self.assertFalse(self.service.status()["session"]["write_allowed"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_delayed_receipt_does_not_rewind_a_running_galaxy(self):
        from iag.platform.tests.test_shared_live_reading import Reader
        source, reader = ObservationSource(self.root / "snapshots"), Reader()
        path = self.root / "autosave.sav"
        settings = {"save_path": str(path)}
        source.attach_live_reader(reader)
        reader.day = 12
        source.renew_live()
        for day in ("03", "10"):
            save_fixture(path, "2200.01." + day)
            self.assertTrue(source.update(settings, "campaign"))
            self.assertEqual(source.game_date, "2200.01.12")
            self.assertEqual(source.timeline, 0)
        reader.day = 4
        source.renew_live()
        self.assertEqual(source.timeline, 1)
        source.update(dict(settings, observation_epoch=1), "campaign")
        self.assertEqual(source.timeline, 2)

    def test_snapshot_hash_and_reload_timeline_survive_restart(self):
        path = self.root / "test.sav"
        save_fixture(path, "2204.01.01")
        source = ObservationSource(self.root / "snapshots")
        source.update({"save_path": str(path)}, "campaign")
        self.assertEqual(
            source.snapshot.identity.sha256,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        save_fixture(path, "2201.01.01")
        restarted = ObservationSource(self.root / "snapshots")
        restarted.update({"save_path": str(path)}, "campaign")
        self.assertEqual(restarted.timeline, 1)
        self.assertGreater(restarted.revision, source.revision)

    def test_local_optional_module_install_is_checksum_verified_and_deferred(self):
        archive = self.root / "module.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr(
                "module.json",
                json.dumps(
                    {
                        "module_id": "galaxy_meeting",
                        "version": "test",
                        "api_version": 1,
                        "entrypoint": "ogas_galaxy_meeting",
                    }
                ),
            )
            package.writestr("ogas_galaxy_meeting/__init__.py", "__version__='test'\n")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.service.modules.install("galaxy_meeting", archive.as_uri(), "0" * 64)
        result = self.service.modules.install(
            "galaxy_meeting", archive.as_uri(), digest
        )
        self.assertTrue(result["restart_required"])
        self.assertNotIn("galaxy_meeting", self.service.modules.loaded)
        installed = Path(result["path"]) / "ogas_galaxy_meeting/__init__.py"
        installed.write_text(
            "raise RuntimeError('must never execute')", encoding="utf-8"
        )
        self.service.modules.activate()
        self.assertIn("changed", self.service.modules.errors["galaxy_meeting"])

    def test_explicit_same_date_reload_advances_timeline_once_across_restart(self):
        path = self.root / "same-date.sav"
        save_fixture(path, "2204.01.01")
        source = ObservationSource(self.root / "snapshots")
        settings = {"save_path": str(path)}
        source.update(settings, "campaign")
        first_hash = source.snapshot.identity.sha256
        self.assertEqual(source.timeline, 0)
        self.assertFalse(source.update(settings, "campaign"))
        settings["observation_epoch"] = 1
        self.assertTrue(source.update(settings, "campaign"))
        self.assertEqual(source.timeline, 1)
        self.assertEqual(source.snapshot.identity.sha256, first_hash)
        self.assertFalse(source.update(settings, "campaign"))
        restarted = ObservationSource(self.root / "snapshots")
        restarted.update(settings, "campaign")
        self.assertEqual(restarted.timeline, 1)
        with self.assertRaises(ValueError):
            restarted.update({**settings, "observation_epoch": True}, "campaign")

    def test_diplomacy_trigger_uses_harness_and_persists_commitment(self):
        install_guard_provider(self.service)
        module = Path(__file__).resolve().parents[4] / "modules" / "galaxy_meeting"
        sys.path.insert(0, str(module))
        calls = []

        def completion(endpoint, messages, **kwargs):
            calls.append(messages)
            return {
                "content": json.dumps(
                    {
                        "title": "Attend consultation",
                        "objective": "Record a political commitment, not a game effect",
                        "strategy_summary": "Consult before escalation",
                        "evidence_basis": [],
                        "tasks": [
                            {
                                "node_id": "commit", "title": "Attendance", "due": "immediate", "depends_on": [],
                                "action": {"action_type": "diplomacy_action", "arguments": {
                                "action": "commitment_record", "payload": {
                                "counterparty_ids": ["0"],
                                "text": "Attend the joint consultation",
                                "provenance": {
                                    "kind": "diplomatic_decision",
                                    "reference": "fixture-invitation",
                                },
                                }}},
                            }
                        ]
                    }
                )
            }

        self.service.completion_fn = completion
        self.service.modules.loaded["galaxy_meeting"] = {"version": "source-test"}
        self.service.save_settings(
            {
                "diplomacy": {
                    "start_date": "2200.01.01",
                    "countries": [
                        {
                            "country_id": str(key),
                            "display_name": f"Empire {key}",
                            "mxid": f"@empire{key}:test.invalid",
                            "control": "llm",
                        }
                        for key in (0, 1)
                    ],
                }
            }
        )
        self.service.save_empire_config(
            1,
            {
                "roles": {
                    "diplomacy": {
                        "model": {"model": "fixture", "base_url": "http://127.0.0.1:1"}
                    }
                },
                "execution_authorized": True,
                "allowed_actions": ["diplomacy_action"],
            },
        )
        self.service.diplomacy_action(
            0,
            {
                "action": "meeting_request",
                "recipients": ["1"],
                "content": "Local component test",
                "urgency": 2,
                "request_id": str(uuid.uuid4()),
            },
        )
        observation = {
            "session_id": "default",
            "country_id": 1,
            "game_date": "2200.01.01",
            "snapshot_id": "a" * 64,
            "revision": 1,
            "timeline": 0,
            "domains": {},
            "errors": {},
        }
        from iag.platform.session_policy import SessionEvidenceProducer
        install_guard_provider(self.service)
        SessionEvidenceProducer(self.service.gate, native_status_provider=lambda: {
            'single_player':True, 'authorized':True, 'authorized_country_ids':[0,1],
            'multiplayer_guard':{'schema':'ogas.multiplayer_guard.v1', 'process_id':67891,
                'process_start_ticks':'67891', 'installed':True, 'sticky_locked':False,
                'write_allowed':True, 'reason':'synthetic_fixture'},
        }).poll({})
        harness = self.service.harness(1)
        result = self.service._run_diplomacy_triggers(1, harness, observation)
        self.assertTrue(result, result)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(result[0]["planning"]["submitted"]), 1)
        commitments = self.service.political_context(1)["commitments"]
        self.assertEqual(commitments[0]["text"], "Attend the joint consultation")
        self.assertEqual(
            self.service.async_runtime.run(
                self.service.diplomacy().pending_triggers(1)
            ),
            [],
        )
        self.assertEqual(
            self.service._run_diplomacy_triggers(1, harness, observation), []
        )
        self.service.async_runtime.run(self.service._diplomacy.close())
        self.service._diplomacy = None
        self.assertEqual(
            self.service.political_context(1)["commitments"][0]["text"],
            commitments[0]["text"],
        )

    @patch("iag.platform.session_policy.time", SimpleNamespace(monotonic=lambda:100.0))
    def test_broker_submission_rechecks_mode_and_deduplicates_across_restart(self):
        # This test checks authority and deduplication, not five-second wall time.
        service = self.service
        source = SourceSnapshot(
            campaign_id="default",
            revision=1,
            save_sha256="a" * 64,
            game_date="2200.01.01",
        )
        service.observations.snapshot = SimpleNamespace(
            identity=SimpleNamespace(sha256="a" * 64, campaign_id="default"),
            index=SimpleNamespace(
                numeric_map=lambda _: {0: "type=default", 1: "type=default"},
                player_countries=lambda: (),
            ),
        )
        service.save_empire_config(
            0, {"execution_authorized": True, "allowed_actions": ["stop_research"]}
        )
        gate = service.gate
        gate.observe_native_guard(install_guard_provider(service)["multiplayer_guard"])
        gate.observe(
            SessionEvidence(
                epoch=gate.epoch,
                mode=SessionMode.SINGLE_PLAYER,
                kind=SessionEvidenceKind.NATIVE_SESSION_STATE,
                source="stellaris_runtime",
                reason="SIMULATED runtime",
                authorized_country_ids=(0,),
            )
        )

        class FixtureBackend:
            backend_id = BackendId.NATIVE_RUNTIME
            calls = 0

            def capabilities(self):
                return ("stellaris.execution.v1",)

            def supports(self, spec):
                return spec.action_type == "stop_research"

            def execute(self, action):
                self.calls += 1
                return BackendExecutionResult(
                    backend_id=self.backend_id,
                    status="confirmed_by_packet",
                    evidence={"test_fixture": True},
                )

        backend = FixtureBackend()
        registry = builtin_action_registry()
        broker = ExecutionBroker(
            registry=registry,
            backends=(backend,),
            application_action_types={
                "economy_governance": frozenset({"stop_research"})
            },
            snapshot_validator=service.executor._validate_source,
            candidate_validator=service.executor._validate_snapshot,
        )
        target = ResearchTarget(technology_id="tech_lasers_1", area="physics")
        request_id = uuid.uuid4().hex
        action = PreparedAction(
            request_id=request_id,
            action_intent_id=request_id,
            application_id="economy_governance",
            action_type="stop_research",
            target=target,
            candidate=CandidateIdentity.for_target(request_id, target),
            source_snapshot=source,
            authority=ExecutionAuthority(
                application_id="economy_governance",
                actor_country_id=0,
                execution_authorized=True,
                granted_action_types=("stop_research",),
                allowed_risk_classes=tuple(ActionRisk),
            ),
        )
        with patch.object(
            PlatformExecutor, "broker", new_callable=PropertyMock, return_value=broker
        ):
            receipt = service.executor.submit_prepared(action)
            self.assertTrue(receipt["accepted"], receipt)
            self.assertEqual(backend.calls, 1)
            gate.observe(
                SessionEvidence(
                    epoch=gate.epoch,
                    mode=SessionMode.MULTIPLAYER,
                    kind=SessionEvidenceKind.REMOTE_PEER,
                    source="fixture",
                    reason="SIMULATED peer",
                )
            )
            # An old receipt can be read while writes are disabled, without another dispatch.
            recovered = PlatformExecutor(
                service.store,
                service.observations,
                gate,
                service.settings,
                service.empire_config,
            )
            self.assertEqual(recovered.submit_prepared(action), receipt)
            next_id = uuid.uuid4().hex
            next_action = action.model_copy(
                update={"request_id": next_id, "action_intent_id": next_id}
            )
            with self.assertRaisesRegex(RuntimeError, "single-player"):
                recovered.submit_prepared(next_action)
            self.assertEqual(backend.calls, 1)


if __name__ == "__main__":
    unittest.main()
