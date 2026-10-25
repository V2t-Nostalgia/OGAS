import gzip
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from phase2_operations import (
    CaptureWindow,
    PhaseTwoOperator,
    correlate_captured_submission,
    evidence_levels,
    inline_payload_identity,
)


class PhaseTwoOperationsTests(unittest.TestCase):
    def test_provider_page_keeps_every_result_and_never_reissues_uncertain_members(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from phase2_operations import native_provider_page, UncertainEffect
        from iag.stellaris.execution.native_runtime import NativeValidationNotStarted
        state=dict(paused=True,single_player=True,authorized=True,instance_id=12,
            world_identity=11,game_date=42,country_id=3)
        client=Mock()
        result=Mock(status='native_invalid')
        result.model_dump.return_value={'status':'native_invalid'}
        client.validate_native_candidates.return_value=(result,NativeValidationNotStarted('budget',request_sent=True))
        with tempfile.TemporaryDirectory() as folder:
            rows=native_provider_page(client,SimpleNamespace(instance_id=12),state,'fixture',(0,1),folder)
            self.assertEqual(len(rows),2)
            self.assertEqual(len(list(Path(folder).glob('*-completed.json'))),2)
            self.assertEqual(client.validate_native_candidates.call_count,1)
            self.assertEqual(client._validation_target_fields.call_count,2)
            client.validate_native_candidates.side_effect=TimeoutError('unknown result')
            with self.assertRaises(UncertainEffect):
                native_provider_page(client,SimpleNamespace(instance_id=12),state,'fixture',(2,3),folder)
            self.assertEqual(len(list(Path(folder).glob('*-uncertain.json'))),2)
            self.assertEqual(client.validate_native_candidates.call_count,2)
            self.assertFalse(client.validate_recovered_command.called)
            self.assertFalse(client.submit_native_domain_candidate.called)

    def test_optional_effect_projection_failure_preserves_post_execute_evidence(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        operator = PhaseTwoOperator.__new__(PhaseTwoOperator)
        operator.status = Mock(return_value={"capture":{"dropped":0}})
        operator.sdk = {"commands":[{"class":"CFixture"}], "platform":"linux-x86_64"}
        window = SimpleNamespace(started_ns=1, wall_ns=2, correlation={"kind":"unique_inline_clone"}, sources=[],
            finish=Mock(return_value=([{"phase":"session_accepted"},{"phase":"execute_sync"}], True)))
        with tempfile.TemporaryDirectory() as folder, patch('phase2_operations.time.sleep'):
            operator.output = Path(folder)
            row = operator._finish("fixture", "CFixture", {"capture":{"dropped":0}}, window,
                {"payload":{"post_invoked":True,"command_identity":42}},
                Mock(side_effect=ValueError("Object intentionally retired")))
            self.assertTrue(row["executed"])
            self.assertIsNone(row["effect_query"])
            self.assertFalse(row["postcondition_verified"])
            self.assertEqual(row["effect_query_error"]["type"], "ValueError")
            window.finish.assert_called_once()
    def test_provider_observation_reuse_keeps_each_native_validation_and_rejects_changed_context(self):
        from unittest.mock import Mock
        operator=PhaseTwoOperator.__new__(PhaseTwoOperator)
        operator.context={"world_identity":11,"instance_id":12,"game_date":42,"country_id":3}
        state=dict(operator.context,paused=True,single_player=True,authorized=True)
        operator.status=Mock(return_value=state);operator.client=Mock()
        operator.catalog=Mock(sdk_fingerprint='a'*64,instance_id=12)
        result=operator.client.validate_recovered_command.return_value
        result.status="native_invalid";result.world_identity=11;result.country_id=3
        result.fixture_paused=True;result.game_date_before=result.game_date_after=42
        result.model_dump.return_value={"status":"native_invalid"}
        result.model_copy.return_value=result
        with tempfile.TemporaryDirectory() as folder:
            operator.output=Path(folder)
            for index in range(4):operator.probe_provider("command",index,before_state=state)
            operator.status.assert_not_called()
            self.assertEqual(operator.client.validate_recovered_command.call_count,4)
            for changed in (dict(state,world_identity=19),dict(state,single_player=False),dict(state,authorized=False)):
                with self.assertRaisesRegex(RuntimeError,"another invocation"):
                    operator.probe_provider("command",0,before_state=changed)
            self.assertEqual(operator.client.validate_recovered_command.call_count,4)
            result.game_date_after=43
            with self.assertRaisesRegex(RuntimeError,"changed within"):
                operator.probe_provider("command",0,before_state=state)
    def test_dispatch_does_not_mean_completed_effect(self):
        events=[{"phase":"session_accepted"},{"phase":"execute_sync"}]
        result=evidence_levels(events,effect=None,complete=True)
        self.assertTrue(result["submitted"])
        self.assertTrue(result["execution_dispatch_observed"])
        self.assertTrue(result["executed"])
        self.assertFalse(result["postcondition_verified"])
        self.assertTrue(evidence_levels(events,effect=True,complete=True)["executed"])
        self.assertFalse(evidence_levels(events,effect=True,complete=False)["postcondition_verified"])

    def clone_fixture(self):
        command = {"class":"CFixture", "vtable":0x400, "size":40, "fields":[
            {"name":"country","kind":"ref","ref":"CCountry","linux_off":28,"width":4,"confidence":"direct_dataflow"},
            {"name":"target","kind":"ref","ref":"CGalacticObject","linux_off":32,"width":4,"confidence":"direct_dataflow"},
            {"name":"setting","kind":"bool","linux_off":36,"width":1,"confidence":"direct_dataflow"}],
            "lifecycle_probe_safe":True}
        raw = bytearray(40)
        raw[32:36] = (0x01000002).to_bytes(4,"little")
        raw[36] = 1
        base = {"schema":"iag.stellaris.command_probe.v4","command_type":"CFixture",
                "vtable":"stellaris+0x400","world_identity":123,"game_date":42,
                "command":"0x42","known_command_hex":raw.hex(),"monotonic_ns":100,"sequence":1}
        rows = [dict(base,phase="session_post"),dict(base,phase="session_accepted",sequence=2,monotonic_ns=101),
                dict(base,phase="execute_sync",sequence=3,monotonic_ns=102,command="0x99")]
        return command, rows

    def test_clone_requires_complete_fields_unique_post_date_and_world(self):
        command, rows = self.clone_fixture()
        events, proof = correlate_captured_submission(rows,0x42,command,"linux-x86_64")
        self.assertEqual(proof["kind"],"unique_inline_clone")
        self.assertEqual(proof["execution_allocation"],"0x99")
        self.assertTrue(evidence_levels(events,effect=True,complete=True)["executed"])
        for changed in [dict(rows[-1],world_identity=456),dict(rows[-1],game_date=43),
                        dict(rows[-1],monotonic_ns=31_000_000_101)]:
            events, _ = correlate_captured_submission(rows[:2]+[changed],0x42,command,"linux-x86_64")
            self.assertFalse(evidence_levels(events,effect=True,complete=True)["executed"])
        duplicate = dict(rows[0],sequence=4,monotonic_ns=103,command="0x88")
        events, proof = correlate_captured_submission(rows+[duplicate],0x42,command,"linux-x86_64")
        self.assertEqual(proof["reason"],"payload_match_not_unique")
        self.assertFalse(evidence_levels(events,effect=True,complete=True)["executed"])
        events, proof = correlate_captured_submission(rows+[dict(rows[-1],sequence=5)],0x42,command,"linux-x86_64")
        self.assertEqual(proof["matching_executions"],2)
        self.assertFalse(evidence_levels(events,effect=True,complete=True)["executed"])

    def test_clone_does_not_compare_partial_owning_or_changed_generation_payload(self):
        command, rows = self.clone_fixture()
        self.assertIsNotNone(inline_payload_identity(rows[0],command,"linux-x86_64"))
        self.assertIsNone(inline_payload_identity(dict(rows[0],known_command_hex="00"),command,"linux-x86_64"))
        raw = bytearray.fromhex(rows[-1]["known_command_hex"])
        raw[32:36] = (0x02000002).to_bytes(4,"little")
        rows[-1]["known_command_hex"] = raw.hex()
        events, _ = correlate_captured_submission(rows,0x42,command,"linux-x86_64")
        self.assertFalse(evidence_levels(events,effect=True,complete=True)["executed"])
        command["fields"][0].update(kind="string",width=32)
        self.assertIsNone(inline_payload_identity(rows[0],command,"linux-x86_64"))

    def test_submitted_pointer_equality_cannot_replace_a_missing_body_clone_link(self):
        command, rows = self.clone_fixture()
        rows[-1]['command'] = rows[0]['command']
        rows.append(dict(rows[0],phase='reader_constructed',serialized_source_command='0x42',command='0x88',sequence=4))
        events, proof = correlate_captured_submission(rows,0x42,command,'linux-x86_64')
        self.assertFalse(evidence_levels(events,effect=None,complete=True)['executed'])
        self.assertEqual(proof['reason'],'independent_request_writer_proof_missing')

    def test_capture_retains_cross_type_identity_reuse_and_dispatch_pass_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'commands.jsonl'
            window = CaptureWindow(path,123)
            command, rows = self.clone_fixture()
            for row in rows:
                row['monotonic_ns'] += window.started_ns
            other = dict(rows[0],command_type='COther',phase='update_clone',sequence=4,
                         clone_output='0x99',command='0x99')
            control = dict(rows[0],command_type='',phase='dispatch_pass_begin',sequence=5,command='0x0')
            path.write_text(''.join(json.dumps(row)+'\n' for row in [*rows,other,control]))
            with patch('phase2_operations.correlate_captured_submission',side_effect=lambda events,*args,**kw:(events,{})):
                captured, complete = window.finish(0x42,'CFixture',command=command)
            self.assertTrue(complete)
            self.assertEqual([event['sequence'] for event in captured],[1,2,3,4,5])

    def test_reconcile_reads_existing_archive_and_deduplicates_rotation_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root/"commands/commands.jsonl"
            path.parent.mkdir()
            window = CaptureWindow(path,123)
            command, rows = self.clone_fixture()
            for row in rows:
                row["monotonic_ns"] += window.started_ns
            archived = root/"watch-01/capture/segments/commands/window.gz"
            archived.parent.mkdir(parents=True)
            with gzip.open(archived,"wt") as stream:
                stream.write("".join(json.dumps(row)+"\n" for row in rows))
            index = archived.parents[2]/"segment_index.jsonl"
            index.write_text(json.dumps({"stream":"commands","archive":str(archived),
                "archive_sha256":hashlib.sha256(archived.read_bytes()).hexdigest(),
                "min_realtime_ns":window.wall_ns,"max_realtime_ns":window.wall_ns+1000})+"\n")
            path.write_text(json.dumps(rows[0])+"\n")
            events, complete = window.finish(0x42,"CFixture",command=command)
            self.assertTrue(complete)
            self.assertEqual([e["sequence"] for e in events],[1,2,3])
            self.assertEqual(window.correlation["kind"],"unique_inline_clone")
            with archived.open("ab") as stream:
                stream.write(b"corrupted")
            events, complete = window.finish(0x42,"CFixture",command=command)
            self.assertFalse(complete)
            self.assertFalse(evidence_levels(events,effect=True,complete=complete)["executed"])

    def test_capture_uses_world_time_type_and_allocation_across_rotation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"commands.jsonl"
            window=CaptureWindow(path,123)
            base={"world_identity":123,"monotonic_ns":time.monotonic_ns(),"command_type":"CFixture",
                "command":"0x42","sequence":1,"phase":"session_post"}
            old=path.with_name(path.name+".1.ready")
            old.write_text(json.dumps(base)+"\n")
            rows=[dict(base,sequence=2,phase="session_accepted"),dict(base,world_identity=999),
                  dict(base,monotonic_ns=window.started_ns-1),dict(base,command_type="COther"),
                  dict(base,command="0x43")]
            path.write_text("".join(json.dumps(row)+"\n" for row in rows))
            events,complete=window.finish(0x42,"CFixture")
            self.assertTrue(complete)
            self.assertEqual([e["phase"] for e in events],["session_post","session_accepted"])

    def test_old_reconciliation_skips_new_raw_segments_before_scanning(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"commands.jsonl"
            window=CaptureWindow(path,123)
            window.started_ns -= 60_000_000_000
            window.wall_ns -= 60_000_000_000
            row={"world_identity":123,"monotonic_ns":time.monotonic_ns(),
                 "command_type":"CFixture","sequence":1,"phase":"session_post","command":"0x42"}
            path.write_text(json.dumps(row)+"\n")
            path.with_name(path.name+".new.ready").write_text(json.dumps(row)+"\n")
            events, complete=window.finish(0x42,"CFixture")
            self.assertEqual(events,[])
            self.assertTrue(complete)
            self.assertEqual(window.sources,[])

    def test_user_pause_is_not_adopted_or_resumed(self):
        operator=PhaseTwoOperator.__new__(PhaseTwoOperator)
        operator.status=lambda:{"paused":True,"pause_owned":False}
        with patch("phase2_operations.request") as transport:
            self.assertFalse(operator.pause())
            self.assertFalse(operator.resume())
        transport.assert_not_called()

    def test_readonly_stale_date_can_refresh_without_retrying_an_effect(self):
        operator=PhaseTwoOperator.__new__(PhaseTwoOperator)
        operator.client=None;operator.context={};operator.output=Path("unused")
        class Observation:
            def snapshot(self,_):return {"raw_game_date":42}
            def close(self):pass
        operator.observation=Observation()
        with patch("phase2_operations.check_process"), patch("phase2_operations.request") as transport:
            transport.side_effect=[{"payload":{},"response":{"detail":"research_stale_identity_or_date"}},
                {"payload":{"single_player":True},"response":{"detail":"ok"}}]
            self.assertTrue(operator.status()["single_player"])
            self.assertEqual(transport.call_count,2)
            self.assertTrue(all(call.args[-1]=="status" for call in transport.call_args_list))

    def test_readonly_response_timeout_has_bounded_status_only_retry(self):
        operator=PhaseTwoOperator.__new__(PhaseTwoOperator)
        operator.client=None;operator.context={};operator.output=Path("unused")
        from unittest.mock import Mock
        operator.observation=Mock()
        operator.observation.snapshot.return_value={"raw_game_date":42}
        timeout={"payload":None,"response":{"detail":"runtime_response_timeout"}}
        with patch("phase2_operations.check_process"), patch("phase2_operations.request") as transport:
            transport.side_effect=[timeout,{"payload":{"single_player":True},"response":{"detail":"ok"}}]
            self.assertTrue(operator.status()["single_player"])
            self.assertEqual(transport.call_count,2)
            self.assertTrue(all(call.args[-1]=="status" for call in transport.call_args_list))
            transport.reset_mock(side_effect=True)
            transport.return_value=timeout
            with self.assertRaisesRegex(RuntimeError,"runtime_response_timeout"):
                operator.status()
            self.assertEqual(transport.call_count,3)

    def test_readonly_busy_after_timeout_stays_bounded_and_never_posts(self):
        from unittest.mock import Mock
        operator=PhaseTwoOperator.__new__(PhaseTwoOperator)
        operator.client=None;operator.context={};operator.output=Path("unused")
        operator.observation=Mock();operator.observation.snapshot.return_value={"raw_game_date":42}
        with patch("phase2_operations.check_process"),patch("phase2_operations.request") as transport:
            transport.side_effect=[{"payload":None,"response":{"detail":detail}} for detail in
                ("runtime_response_timeout","runtime_request_active","runtime_request_active")]
            with self.assertRaisesRegex(RuntimeError,"runtime_request_active"):
                operator.status()
            self.assertEqual(transport.call_count,3)
            self.assertTrue(all(call.args[-1]=="status" for call in transport.call_args_list))


if __name__ == "__main__":
    unittest.main()
