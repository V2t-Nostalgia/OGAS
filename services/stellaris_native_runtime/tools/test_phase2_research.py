import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from phase2_research import constraint_request, fields_for, request, watch

from iag.stellaris.execution.native_runtime import (
    NativeProbeBinding,
    NativeRecoveredCommandCatalog,
    NativeRuntimeClient,
)


class PhaseTwoResearchTests(unittest.TestCase):
    def setUp(self):
        self.context = {"world_identity":123, "instance_id":456, "country_id":0,
                        "game_date":62808000, "token":"a"*64}

    def test_exact_control_wire(self):
        self.assertEqual(fields_for(self.context, "status"),
            ("status", "123", "456", "62808000", "a"*64))

    def test_late_control_date_refresh_cannot_change_authority_or_gameplay_payload(self):
        class Response:
            target_echo="{}"
            def model_dump(self,**_):return {}
        class Client:
            def __init__(self):self.calls=[]
            def _request(self,**kwargs):self.calls.append(kwargs);return Response()
        client=Client()
        with tempfile.TemporaryDirectory() as temporary:
            out=Path(temporary)
            request(client,self.context,out,"pause",request_id="fresh-control",
                refresh_context=lambda:dict(self.context,game_date=99))
            self.assertEqual(client.calls[0]["target_fields"][-2],"99")
            self.assertTrue((out/"requests/fresh-control/dispatch.json").exists())
            with self.assertRaisesRegex(ValueError,"authority"):
                request(client,self.context,out,"pause",request_id="bad-identity",
                    refresh_context=lambda:dict(self.context,world_identity=999))
            self.assertEqual(len(client.calls),1)
            with self.assertRaisesRegex(ValueError,"never gameplay"):
                request(client,self.context,out,"submit",command="research_technology_command",identity="fixture",
                    refresh_context=lambda:self.context)

    def test_only_reviewed_native_providers(self):
        for name in ["pausegame", "spawn_cosmic_storm_command", "quit_game", "human_ai_command"]:
            with self.assertRaises(ValueError):
                fields_for(self.context, "submit", command=name, identity="country=0")
        self.assertEqual(fields_for(self.context, "submit", command="research_technology_command",
            identity="country=0;technology=tech_fixture")[0], "research_technology_command")

    def test_identity_and_type_gates(self):
        for key, value in [("world_identity",0), ("instance_id",0), ("country_id",0xffffffff),
                           ("game_date",True), ("token","short")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                fields_for(dict(self.context, **{key:value}), "status")
        with self.assertRaises(ValueError):
            fields_for(self.context, "submit", command="research_technology_command", identity="country=0\n")

    def test_uncertain_request_is_reserved_and_never_replayed(self):
        class Client:
            calls = 0
            def _request(self, **kwargs):
                self.calls += 1
                raise TimeoutError("transport uncertain")
        client = Client()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(TimeoutError):
                request(client, self.context, root, "pause", request_id="one")
            with self.assertRaises(FileExistsError):
                request(client, self.context, root, "pause", request_id="one")
            self.assertEqual(client.calls, 1)
            row=json.loads((root/"requests/one/uncertain.json").read_text())
            self.assertFalse(row["replay_permitted"])
            self.assertNotIn("token", json.loads((root/"requests/one/started.json").read_text())["context"])

    def test_no_path_escape_or_native_call_for_invalid_id(self):
        with tempfile.TemporaryDirectory() as temporary, self.assertRaises(ValueError):
            request(None, self.context, Path(temporary), "pause", request_id="../outside")

    def test_exact_candidate_review_uses_shared_i64_codec_and_preserves_proof(self):
        class Response:
            target_echo = "{}"
            def model_dump(self, **_): return {"outcome":"confirmed"}
        class Client:
            def __init__(self): self.calls=[]
            _constraint_target_fields=staticmethod(NativeRuntimeClient._constraint_target_fields)
            def _request(self, **kwargs):
                self.calls.append(kwargs)
                return Response()
        catalog=NativeRecoveredCommandCatalog(schema_version="iag.recovered_command_catalog.v1",
            build_id="exact-build",process_id=1,instance_id=456,probe_revision=7,
            commands=("fixture",),sdk_fingerprint="b"*64)
        context=dict(self.context,sdk_fingerprint="b"*64)
        bindings=(NativeProbeBinding(field="country",storage_kind="ref",reference_type="CCountry",value=0),
            NativeProbeBinding(field="point.x",storage_kind="i64",reference_type="",value=-(1<<63)))
        proof={"kind":"source_effect_review","command_name":"fixture","build_id":"exact-build",
            "sdk_fingerprint":"b"*64,"actor_field":"country","native_evidence":["exact-ELF-fixture"],
            "parameter_sources":{"country":"live-generation-ref"},"postcondition_query":"fixture-state-read",
            "postcondition_contract":"fleet_order"}
        client=Client()
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            file=root/"proof.json"; file.write_text(json.dumps(proof))
            for post in (False,True):
                constraint_request(client,context,root,catalog=catalog,command_name="fixture",
                    candidate_identity="c"*64,bindings=bindings,actor_field="country",proof=file,post=post)
            self.assertEqual([c["action"] for c in client.calls], ["approve_recovered_candidate","post_recovered_candidate"])
            self.assertIn("point.x~i64~-9223372036854775808",client.calls[0]["target_fields"][8])
            self.assertEqual(len(list((root/"requests").glob("*/source-effect-review.json"))),2)

    def test_watch_continues_after_transient_reads_and_transport_failure(self):
        class Capture:
            def __init__(self, config): self.root=config.output.parent; self.polls=0
            def poll_once(self):
                self.polls += 1
                if self.polls == 3: (self.root/"STOP").touch()
            def write_health(self): pass
        class Client:
            def describe_recovered_commands(self, **_): raise TimeoutError("temporary")
        capture_module=types.SimpleNamespace(CaptureConfig=lambda **kwargs:types.SimpleNamespace(**kwargs),
                                             LongRunCapture=Capture)
        monitor_module=types.SimpleNamespace(ProcessMonitor=lambda _:types.SimpleNamespace(snapshot=dict))
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            from iag.stellaris.execution.native_world_layout import LAYOUT_452
            sdk=root/"sdk.json"; sdk.write_text(json.dumps({'build_id':LAYOUT_452.build_id}))
            context=dict(self.context, pid=1,start_ticks="2",binary_sha256=LAYOUT_452.binary_sha256,
                sdk_fingerprint="b"*64,save_root=str(root/"saves"),command_log=str(root/"commands"))
            with patch.dict(sys.modules,{"long_run_capture":capture_module,
                    "observe_dashboard.process_monitor":monitor_module}), patch("phase2_research.check_process"), \
                    patch("phase2_research.ProcessObservation") as observation, \
                    patch("phase2_research.SaveEvidence") as saves, patch("phase2_research.time.sleep"):
                observation.return_value.snapshot.side_effect=[OSError("date advanced"),
                    {"raw_game_date":1},{"raw_game_date":2}]
                saves.return_value.scan.return_value=[]
                watch(Client(),context,root/"watch",sdk,hours=1,poll=10)
            records=[json.loads(p.read_text()) for p in sorted((root/"watch/checkpoints").glob("*.json"))]
            self.assertEqual(len(records),3)
            self.assertIsNone(records[0]["snapshot"])
            self.assertEqual(records[1]["errors"][0]["component"],"runtime")
            self.assertFalse(records[2]["native_suspended"])
            self.assertIsNone(json.loads((root/"watch/stopped.json").read_text())["native_requests_pending"])


if __name__ == "__main__":
    unittest.main()
