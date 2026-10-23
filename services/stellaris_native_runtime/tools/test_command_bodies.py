import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from command_bodies import BODY_LIMIT, SCHEMA, index_capture, parse_body_record
from sdk_recovery.emit_ogas import catalog_fingerprint


class CommandBodyCaptureTests(unittest.TestCase):
    def setUp(self):
        self.sdk = {"build_id": "exact-build", "commands": [{"token": 23, "token_name": "example",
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


if __name__ == "__main__":
    unittest.main()
