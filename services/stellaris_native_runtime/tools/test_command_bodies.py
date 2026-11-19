import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from command_bodies import (
    BODY_LIMIT,
    SCHEMA,
    correlate_body_reader,
    index_capture,
    parse_body_record,
)
from sdk_recovery.emit_ogas import catalog_fingerprint
from serialized_command_scope import member_scope


class CommandBodyCaptureTests(unittest.TestCase):
    def setUp(self):
        self.sdk = {"build_id": "121ecb516cbc5f1d39917fbcc36620534384e2c2", "commands": [{"token": 23, "token_name": "example",
            "class": "CExampleCommand", "vtable": 4096, "fields": [
                {"kind": "ref", "ref": "CCountry", "name": "actor", "linux_off": 28}]}]}
        self.fingerprint = catalog_fingerprint(self.sdk)
        self.header = {"kind": "probe_started", "schema": SCHEMA, "pid": 19,
            "build_id": self.sdk["build_id"], "sdk_fingerprint": self.fingerprint,
            "serialized_body_capture_enabled": True}
        self.event = {"kind": "command", "schema": SCHEMA, "phase": "serialized_body",
            "serialized_body_sdk_fingerprint": self.fingerprint, "world_identity": 91,
            "serialized_body_token": 23, "command_type": "CExampleCommand", "vtable": "stellaris+0x1000",
            "serialized_body_size": 4, "serialized_body_hex": "17000304", "serialized_body_complete": True,
            "serialized_source_command": "0x123", "command": "0x123", "caller": "stellaris+0x3d525c2",
            "sequence": 2, "monotonic_ns": 3, "thread_id": 4, "game_date": 5,
            "known_command_hex": (b"\0"*28+(16777219).to_bytes(4, "little")).hex(),
            "first_seen_stack": ["stellaris+0x26fddc5"], "dropped_before": 0, "writer_dropped_before": 0}

    def parse(self, event=None, header=None, world=91):
        return parse_body_record(event or self.event, header or self.header, self.sdk, world_identity=world)

    def test_exact_writer_body_and_full_actor_are_evidence_not_authority(self):
        result = self.parse()
        self.assertEqual(result["body_sha256"], hashlib.sha256(bytes((23, 0, 3, 4))).hexdigest())
        self.assertEqual(result["country_references"][0]["full_reference"], 16777219)
        self.assertEqual(result["producer"], "ai")
        self.assertFalse(result["replay_authorized"])
        self.assertIsNone(result["native_is_valid"])

    def test_454_index_requires_current_boundary_and_never_reuses_old_ai_identity(self):
        self.sdk['build_id'] = 'd949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46'
        fingerprint = catalog_fingerprint(self.sdk)
        self.header.update(build_id=self.sdk['build_id'], sdk_fingerprint=fingerprint)
        self.event['serialized_body_sdk_fingerprint'] = fingerprint
        with self.assertRaisesRegex(ValueError, 'native_dummy_server_boundary'):
            self.parse()
        self.event['caller'] = 'stellaris+0x2c32a62'
        result = self.parse()
        self.assertEqual(result['producer'], 'unknown')
        self.assertEqual(result['build_id'], self.sdk['build_id'])
        self.assertFalse(result['replay_authorized'])
        self.sdk['build_id'] = 'unreviewed'
        with self.assertRaisesRegex(ValueError, 'build identity'):
            self.parse()

    def test_foreign_build_sdk_pid_token_type_vtable_and_world_fail_closed(self):
        for key, value in (("build_id", "other"), ("sdk_fingerprint", "other"), ("pid", 0),
                           ("serialized_body_capture_enabled", False)):
            with self.subTest(header=key), self.assertRaises(ValueError):
                self.parse(header=self.header | {key: value})
        for key, value in (("serialized_body_token", 24), ("command_type", "COtherCommand"),
                           ("vtable", "stellaris+0x2000"), ("world_identity", 92),
                           ("serialized_body_sdk_fingerprint", "other"), ("phase", "session_post"),
                           ("serialized_source_command", "0x124"), ("caller", "stellaris+0x123")):
            with self.subTest(event=key), self.assertRaises(ValueError):
                self.parse(event=self.event | {key: value})

    def test_inline_payload_or_truncated_hex_cannot_masquerade_as_body(self):
        for patch in ({"serialized_body_hex": ""}, {"serialized_body_hex": "gg000000"},
                      {"serialized_body_hex": "010203"}, {"serialized_body_complete": False},
                      {"serialized_body_size": BODY_LIMIT+1}, {"serialized_body_size": True}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.parse(event=self.event | patch)

    def test_wire_token_must_match_metadata_even_when_the_capture_claims_completeness(self):
        for patch in ({"serialized_body_hex": "18000304"},
                      {"serialized_body_hex": "17", "serialized_body_size": 1},
                      {"serialized_body_token": True}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.parse(event=self.event | patch)

    def test_missing_actor_is_unknown_and_non_ai_is_not_assumed_ui(self):
        result = self.parse(event=self.event | {"known_command_hex": "", "first_seen_stack": []})
        self.assertEqual(result["country_references"], [])
        self.assertEqual(result["producer"], "unknown")

    def test_bounded_raw_prefix_and_body_hashes_are_inspectable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"commands.jsonl"
            raw = b"".join(json.dumps(e).encode()+b"\n" for e in (self.header, self.event))
            path.write_bytes(raw)
            result = index_capture([path], self.sdk, world_identity=91)
            self.assertTrue(result["scan_complete"])
            self.assertEqual(len(result["records"]), 1)
            self.assertEqual(result["sources"][0]["prefix_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(result["records"][0]["source_offset"], raw.index(b"\n")+1)
            short = index_capture([path], self.sdk, world_identity=91, max_bytes=len(raw)-1)
            self.assertFalse(short["scan_complete"])
            self.assertEqual(short["records"], [])

    def test_foreign_segment_does_not_inherit_previous_header_or_qualification(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder)/"a", Path(folder)/"b"
            a.write_text(json.dumps(self.header)+"\n")
            b.write_text(json.dumps(self.event)+"\n")
            result = index_capture([a, b], self.sdk, world_identity=91)
            self.assertFalse(result["scan_complete"])
            self.assertEqual(result["records"], [])
            self.assertEqual(len(result["gaps"]), 1)

    def test_duplicate_bodies_remain_separate_observations(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"commands"
            second = copy.deepcopy(self.event)
            second["sequence"] += 1
            path.write_text("\n".join(json.dumps(e) for e in (self.header, self.event, second))+"\n")
            result = index_capture([path], self.sdk, world_identity=91)
            self.assertEqual(len(result["records"]), 2)
            coverage = next(iter(result["coverage"].values()))
            self.assertEqual(coverage["body_count"], 2)
            self.assertEqual(coverage["distinct_bodies"], 1)


class BodyReaderCorrelationTests(unittest.TestCase):
    def setUp(self):
        self.body = bytes.fromhex("e80301000300f30101000300040041000100030004000400")
        self.digest = member_scope(self.body)['sha256']
        common = {"schema":SCHEMA,"command_type":"CExampleCommand","vtable":"stellaris+0x1000",
                  "world_identity":91,"game_date":10,"thread_id":7,"command":"0x123"}
        self.events = [dict(common,phase=phase,sequence=10*i,monotonic_ns=1000+10*i)
                       for i,phase in enumerate(("session_post","serialized_body","reader_constructed",
                                                 "session_accepted","update_clone","dispatch_pass_begin",
                                                 "dispatcher_validated","execute_sync"),1)]
        for row in self.events[1:3]:
            row["serialized_source_command"] = "0x123"
        self.events[1].update(caller="stellaris+0x3d525c2",serialized_body_complete=True,
            serialized_body_size=len(self.body),serialized_body_token=1000,serialized_body_sdk_fingerprint="a"*64,
            serialized_body_hex=self.body.hex())
        self.events[2]["command"] = "0x456"
        self.events[4].update(command="0x789",clone_input="0x456",clone_output="0x789",
                              dispatch_pass_id=13,caller="stellaris+0x3d52427")
        self.events[5].update(command="0x0",command_type="",vtable="stellaris+0x0",
                              dispatch_pass_id=13,caller="stellaris+0x3ca8300")
        self.events[6].update(command="0x789",dispatch_pass_id=13,dispatcher_is_valid=True,caller="stellaris+0x3ca841f")
        self.events[7].update(command="0x789",dispatch_pass_id=13,caller="stellaris+0x3ca891d")
        self.context = {"submitted_identity": 0x123, "class_name": "CExampleCommand", "vtable": 4096,
            "token": 1000, "world_identity": 91, "game_date": 10,
            "submitted_write_member_sha256": self.digest, "sdk_fingerprint": "a"*64,
            "build_id": "121ecb516cbc5f1d39917fbcc36620534384e2c2"}

    def test_submission_uses_sdk_bound_dynamic_writer_token_without_metadata_rewrite(self):
        from phase2_operations import correlate_captured_submission

        command = dict(token=None, token_getter=0x2100, vtable=4096,
                       token_evidence=dict(kind="module_global", global_rva=0x3100),
                       **{"class": "CExampleCommand"})
        writer = dict(available=True, scope="command_token_and_complete_0x41_block.v1",
                      command_token=1000, token_source="module_global", token_getter_rva=0x2100,
                      token_global_rva=0x3100, member_sha256=self.digest,
                      sdk_fingerprint="a"*64, build_id=self.context["build_id"])
        for build in (self.context["build_id"], "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46"):
            rows = copy.deepcopy(self.events)
            if build != self.context["build_id"]:
                for index, caller in {1: "2c32a62", 4: "2c328c7", 5: "2b88450",
                                      6: "2b8856f", 7: "2b88a6d"}.items():
                    rows[index]["caller"] = "stellaris+0x" + caller
            proof = dict(writer, build_id=build)
            selected, result = correlate_captured_submission(
                rows, 0x123, command, "linux-x86_64", request_write_proof=proof)
            self.assertEqual(result["kind"], "body_reader_identity")
            self.assertEqual(len(selected), 8)
            self.assertIsNone(command["token"])
            for patch in ({"token_source": "immediate"}, {"token_getter_rva": 0x2101},
                          {"token_global_rva": 0x3101}, {"token_global_rva": True},
                          {"available": False}, {"command_token": 0}, {"command_token": True},
                          {"command_token": 65536}, {"command_token": 1001},
                          {"member_sha256": "b"*64}, {"sdk_fingerprint": "b"*64}):
                with self.subTest(build=build, patch=patch):
                    selected, result = correlate_captured_submission(
                        rows, 0x123, command, "linux-x86_64", request_write_proof=proof | patch)
                    self.assertNotEqual(result["kind"], "body_reader_identity")
                    self.assertNotIn("execute_sync", [event["phase"] for event in selected])
            for patch in ({"token": 0}, {"token": 999}, {"token_evidence": {}},
                          {"token_getter": 0}, {"token_evidence": dict(kind="unresolved")}):
                with self.subTest(build=build, metadata=patch):
                    selected, result = correlate_captured_submission(
                        rows, 0x123, command | patch, "linux-x86_64", request_write_proof=proof)
                    self.assertNotIn("execute_sync", [event["phase"] for event in selected])

    def test_454_callers_require_the_matching_verified_build(self):
        rows = [dict(event) for event in self.events]
        for index, caller in {1: "2c32a62", 4: "2c328c7", 5: "2b88450",
                              6: "2b8856f", 7: "2b88a6d"}.items():
            rows[index]["caller"] = "stellaris+0x" + caller
        context = dict(self.context, build_id="d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46")
        selected, proof = correlate_body_reader(rows, **context)
        self.assertEqual(len(selected), 8)
        self.assertEqual(proof["kind"], "body_reader_identity")
        for events, binding in ((rows, self.context), (self.events, context)):
            selected, proof = correlate_body_reader(events, **binding)
            self.assertFalse(selected)
            self.assertEqual(proof["reason"], "writer_body_identity_incomplete")
        for identity in (None, "", "other"):
            with self.assertRaisesRegex(ValueError, "build identity"):
                correlate_body_reader(rows, **dict(context, build_id=identity))

    def test_independent_digest_and_observed_reader_clone_first_dispatch_chain(self):
        events, proof = correlate_body_reader(self.events,**self.context)
        self.assertEqual(len(events),8)
        self.assertEqual(proof["kind"],"body_reader_identity")
        self.assertEqual(proof["body_sha256"],hashlib.sha256(self.body).hexdigest())
        self.assertEqual(proof["submitted_write_member_sha256"],self.digest)
        self.assertEqual(proof["creator_return_allocation"],"0x456")
        self.assertEqual(proof["clone_input_allocation"],"0x456")
        self.assertEqual(proof["clone_output_allocation"],"0x789")
        self.assertEqual(proof["execution_allocation"],"0x789")
        self.assertEqual(proof["dispatch_pass_id"],13)
        self.assertTrue(proof["dispatcher_is_valid"])
        self.assertNotEqual(proof["submitted_allocation"],proof["execution_allocation"])

    def test_missing_request_digest_never_self_attests_from_creator_capture(self):
        for value in (None,"","x"*64):
            context = dict(self.context,submitted_write_member_sha256=value)
            with self.assertRaises(ValueError):
                correlate_body_reader(self.events,**context)
        for key in ("submitted_write_member_sha256","sdk_fingerprint"):
            rows, proof = correlate_body_reader(self.events,**dict(self.context,**{key:"b"*64}))
            self.assertFalse(rows)
            self.assertEqual(proof["reason"],"request_writer_digest_or_sdk_mismatch")

    def test_foreign_stale_partial_duplicate_or_reused_allocation_is_not_proof(self):
        for index,key,value in ((1,"serialized_body_complete",False),(1,"caller","other"),
                (1,"serialized_source_command","0x124"),(1,"serialized_body_token",24),
                (1,"serialized_body_hex","170003"),(2,"world_identity",92),
                (2,"thread_id",8),(2,"game_date",11),(2,"vtable","stellaris+0x2000"),
                (7,"command","0x457"),(7,"monotonic_ns",40_000_000_000),
                (7,"sequence",25),(3,"phase","session_rejected"),
                (4,"clone_input","0x888"),(4,"clone_output","0x888"),
                (4,"world_identity",92),(4,"caller","other"),(4,"sequence",25),
                (5,"dispatch_pass_id",14),(5,"thread_id",8),
                (5,"dispatch_pass_id",True),(7,"dispatch_pass_id",True),
                (7,"dispatch_pass_id",14),(7,"game_date",11)):
            rows = copy.deepcopy(self.events)
            rows[index][key] = value
            selected, proof = correlate_body_reader(rows,**self.context)
            self.assertFalse(selected,(index,key,value,proof))
        for index in (0,1,2,3,4,5,7):
            selected, _ = correlate_body_reader(self.events+[dict(self.events[index])],**self.context)
            self.assertFalse(selected,index)

    def test_submitted_pointer_reuse_without_clone_chain_is_never_evidence(self):
        rows = copy.deepcopy(self.events)
        rows.pop(4)
        rows[-1]["command"] = "0x123"
        selected, proof = correlate_body_reader(rows, **self.context)
        self.assertFalse(selected)
        self.assertEqual(proof["reason"], "reader_clone_not_unique")
        rows[-1]["command"] = "0x456"
        selected, proof = correlate_body_reader(rows, **self.context)
        self.assertFalse(selected)

    def test_native_clone_can_incidentally_reuse_submitted_slot_but_not_a_link_identity(self):
        rows = copy.deepcopy(self.events)
        for index in (4,6,7):
            rows[index]['command'] = '0x123'
        rows[4]['clone_output'] = '0x123'
        selected, proof = correlate_body_reader(rows, **self.context)
        self.assertTrue(selected)
        self.assertEqual(proof['submitted_allocation'],proof['execution_allocation'])
        for phase,field,allocation,sequence in (("reader_constructed","command","0x456",35),
                                               ("update_clone","clone_output","0x789",65)):
            other = dict(self.events[4],phase=phase,command_type="COther",vtable="stellaris+0x2000",
                         sequence=sequence,monotonic_ns=1000+sequence,**{field:allocation})
            selected, proof = correlate_body_reader([*self.events,other], **self.context)
            self.assertFalse(selected,proof)
            self.assertIn('identity_reused',proof['reason'])

    def test_multiple_dummyserver_chains_or_later_dispatch_pass_remain_ambiguous(self):
        second = dict(self.events[4],sequence=55,monotonic_ns=1055,command="0x888",clone_output="0x888")
        selected, proof = correlate_body_reader([*self.events,second],**self.context)
        self.assertFalse(selected)
        self.assertEqual(proof['matching_clones'],2)
        rows = copy.deepcopy(self.events)
        rows[-1]['dispatch_pass_id'] = 14
        selected, proof = correlate_body_reader(rows,**self.context)
        self.assertFalse(selected)
        self.assertEqual(proof['reason'],'execution_not_in_first_dispatch_pass')

    def test_dispatcher_validity_is_an_optional_diagnostic_not_an_admission_gate(self):
        rows = copy.deepcopy(self.events)
        rows[6]['dispatcher_is_valid'] = False
        selected, proof = correlate_body_reader(rows,**self.context)
        self.assertTrue(selected)
        self.assertFalse(proof['dispatcher_is_valid'])
        rows.pop(6)
        selected, proof = correlate_body_reader(rows,**self.context)
        self.assertTrue(selected)
        self.assertIsNone(proof['dispatcher_is_valid'])


if __name__ == "__main__":
    unittest.main()
