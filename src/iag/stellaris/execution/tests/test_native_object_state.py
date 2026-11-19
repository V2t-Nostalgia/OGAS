import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from iag.stellaris.execution.native_runtime import (
    NATIVE_RUNTIME_BUILD_ID,
    NativeRecoveredCommandCatalog,
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeOutcome,
    NativeRuntimeResponse,
)
from iag.stellaris.execution.native_world import ReadOnlyWorld


class NativeObjectQueryTests(unittest.TestCase):
    def fixture(self):
        catalog = NativeRecoveredCommandCatalog(
            schema_version="iag.recovered_command_catalog.v1", build_id=NATIVE_RUNTIME_BUILD_ID,
            process_id=5, instance_id=6, probe_revision=19, commands=(), sdk_fingerprint="a" * 64,
            native_object_query_types=("CFleet", "CPlanet", "CColony", "CCountry"),
            native_object_query_max_bytes=24576)
        body = bytes((1, 2, 3, 4))
        payload = {"schema": "ogas.native_object.v1", "native_type": "CFleet", "reference": 0x04000001,
                   "operation": "serialize", "accessor": "-", "sdk_fingerprint": "a" * 64,
                   "world_identity": 7, "instance_id": 6, "game_date_before": 8, "game_date_after": 8,
                   "resolved": True, "submitted": False, "elapsed_ns": 20, "function_rva": 123,
                   "encoding": "cbinwriter_members", "total_bytes": 4, "returned_bytes": 4,
                   "max_bytes": 8192, "truncated": False, "sha256": hashlib.sha256(body).hexdigest(),
                   "prefix_sha256": hashlib.sha256(body).hexdigest(), "data_hex": body.hex()}
        response = NativeRuntimeResponse(
            request_id="object-test", action="inspect_native_object", outcome=NativeRuntimeOutcome.CONFIRMED,
            build_id=NATIVE_RUNTIME_BUILD_ID, country_id=9, target_echo=json.dumps(payload), detail="read_only")
        args = {"request_id": "object-test", "country_id": 9, "catalog": catalog, "expected_world": 7,
                "expected_date": 8, "token": "b" * 64, "native_type": "CFleet", "reference": 0x04000001}
        return response, payload, args

    def test_existing_lane_preserves_full_reference_and_context(self):
        response, _, args = self.fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        with patch.object(client, "_request", return_value=response) as call:
            result = client.inspect_native_object(**args)
        self.assertEqual(call.call_args.kwargs["action"], "inspect_native_object")
        self.assertEqual(call.call_args.kwargs["target_fields"],
                         ("CFleet", "7", "6", "8", "b" * 64, "a" * 64, "67108865", "serialize", "-", "8192"))
        self.assertFalse(result.submitted)
        self.assertFalse(result.truncated)

    def test_unqualified_context_never_reaches_native(self):
        _, _, args = self.fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        cases = [{"reference": value} for value in (True, -1, 0xFFFFFFFF, 1 << 32)]
        cases += [{"max_bytes": value} for value in (0, 24577, True)]
        cases += [{"catalog": args["catalog"].model_copy(update={"probe_revision": 18})},
                  {"native_type": "CShip"}, {"token": "wrong"}, {"expected_world": 0},
                  {"operation": "execute"}, {"accessor": "0x2916560"},
                  {"operation": "accessor", "accessor": "controller_ref"}]
        for change in cases:
            with self.subTest(change=change), patch.object(client, "_request") as call:
                with self.assertRaises(NativeRuntimeError):
                    client.inspect_native_object(**(args | change))
                call.assert_not_called()

    def test_stale_or_forged_response_is_rejected(self):
        response, payload, args = self.fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        changes = [{field: value} for field, value in (
            ("world_identity", 77), ("instance_id", 66), ("game_date_after", 9),
            ("reference", 1), ("native_type", "CCountry"), ("sdk_fingerprint", "c" * 64),
            ("submitted", True), ("truncated", True), ("sha256", "0" * 64),
            ("prefix_sha256", "0" * 64), ("returned_bytes", 3), ("max_bytes", 8000),
            ("data_hex", "010203"), ("value", 0))]
        for change in changes:
            with self.subTest(change=change), patch.object(client, "_request", return_value=response.model_copy(
                    update={"target_echo": json.dumps(payload | change)})), self.assertRaises(NativeRuntimeError):
                client.inspect_native_object(**args)

    def test_truncation_retains_full_hash_but_never_claims_full_content(self):
        response, payload, args = self.fixture()
        payload.update(returned_bytes=2, max_bytes=2, truncated=True, data_hex="0102",
                       prefix_sha256=hashlib.sha256(bytes((1, 2))).hexdigest())
        client = NativeRuntimeClient(Path("unused.sock"))
        with patch.object(client, "_request", return_value=response.model_copy(update={"target_echo": json.dumps(payload)})):
            result = client.inspect_native_object(**(args | {"max_bytes": 2}))
        self.assertTrue(result.truncated)
        self.assertNotEqual(result.sha256, result.prefix_sha256)

    def test_accessor_and_resolve_do_not_masquerade_as_serialized_state(self):
        response, payload, args = self.fixture()
        for key in ("encoding", "total_bytes", "returned_bytes", "max_bytes", "truncated",
                    "sha256", "prefix_sha256", "data_hex", "function_rva"):
            payload.pop(key)
        client = NativeRuntimeClient(Path("unused.sock"))
        for operation in ("resolve", "accessor"):
            current = payload | {"operation": operation}
            extra = {"operation": operation, "max_bytes": 0}
            if operation == "accessor":
                current.update(accessor="controller_ref", value=0x05000002, value_type="CCountry_ref", function_rva=123)
                extra["accessor"] = "controller_ref"
            with patch.object(client, "_request", return_value=response.model_copy(update={"target_echo": json.dumps(current)})):
                result = client.inspect_native_object(**(args | extra))
            self.assertIsNone(result.data_hex)

    def test_native_world_consumer_checks_process_and_frozen_frame(self):
        response, _, args = self.fixture()
        world = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        world.layout = LAYOUT_452
        world.sdk = {"build_id": NATIVE_RUNTIME_BUILD_ID}
        world.context = {"pid": 5, "instance_id": 6, "world_identity": 7,
                         "sdk_fingerprint": "a" * 64, "country_id": 9, "token": "b" * 64}
        frame = {"world_identity": 7, "instance_id": 6, "game_date": 8,
                 "paused": True, "single_player": True, "authorized": True}
        client = NativeRuntimeClient(Path("unused.sock"))
        with patch("iag.stellaris.execution.native_world.check_process") as check, patch.object(
                client, "_request", return_value=response):
            result = world.native_object_state(client, args["catalog"], frame, "CFleet", 0x04000001,
                                                request_id="object-test")
        self.assertEqual(result.reference, 0x04000001)
        self.assertEqual(check.call_count, 2)
        for change in ({"world_identity": 70}, {"paused": False}, {"instance_id": 60}, {"authorized": False}):
            with patch("iag.stellaris.execution.native_world.check_process"), patch.object(client, "_request") as call:
                with self.assertRaises(ValueError):
                    world.native_object_state(client, args["catalog"], frame | change, "CFleet", 0x04000001,
                                              request_id="object-test")
                call.assert_not_called()

    def batch_fixture(self):
        response, payload, args = self.fixture()
        catalog = args["catalog"].model_copy(update={"probe_revision": 20, "native_object_query_batch_max_objects": 8})
        payload["max_bytes"] = 4096
        batch = {"schema": "ogas.native_objects.v1", "submitted": False,
                 "objects": [payload, payload | {"native_type": "CPlanet", "reference": 2}]}
        args.pop("native_type")
        args.pop("reference")
        args.update(catalog=catalog, objects=(("CFleet", 0x04000001), ("CPlanet", 2)))
        response = response.model_copy(update={"action": "inspect_native_objects", "target_echo": json.dumps(batch)})
        return response, batch, args

    def test_batch_uses_one_request_and_retains_order_and_full_refs(self):
        response, _, args = self.batch_fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        with patch.object(client, "_request", return_value=response) as call:
            result = client.inspect_native_objects(**args)
        call.assert_called_once()
        self.assertEqual(call.call_args.kwargs["target_fields"],
                         ("batch", "7", "6", "8", "b" * 64, "a" * 64,
                          "CFleet:67108865,CPlanet:2", "serialize", "-", "4096"))
        self.assertEqual(tuple((obj.native_type, obj.reference) for obj in result.objects), args["objects"])

    def test_batch_invalid_inputs_never_reach_native(self):
        _, _, args = self.batch_fixture()
        changes = [{"objects": value} for value in ((), [], (("CFleet", 1), ("CFleet", 1)),
                   (("CFleet", True),), (("CShip", 1),), (("CFleet", 1, 2),), (([], 1),),
                   tuple(("CFleet", ref) for ref in range(9)))]
        changes += [{"max_bytes_per_object": value} for value in (0, 12289, True)]
        changes += [{"catalog": args["catalog"].model_copy(update={"probe_revision": 19})},
                    {"catalog": args["catalog"].model_copy(update={"native_object_query_batch_max_objects": 0})}]
        client = NativeRuntimeClient(Path("unused.sock"))
        for change in changes:
            with self.subTest(change=change), patch.object(client, "_request") as call:
                with self.assertRaises(NativeRuntimeError):
                    client.inspect_native_objects(**(args | change))
                call.assert_not_called()

    def test_batch_rejects_partial_reordered_or_mixed_context_results(self):
        response, payload, args = self.batch_fixture()
        first, second = payload["objects"]
        variants = [[], [first], [second, first], [first, first],
                    [first, second | {"world_identity": 70}], [first, second | {"reference": 3}],
                    [first, second | {"max_bytes": 8192}],
                    [item | {"sdk_fingerprint": "c" * 64} for item in (first, second)],
                    [item | {"game_date_before": 9, "game_date_after": 9} for item in (first, second)]]
        client = NativeRuntimeClient(Path("unused.sock"))
        for objects in variants:
            with self.subTest(objects=objects), patch.object(client, "_request", return_value=response.model_copy(
                    update={"target_echo": json.dumps(payload | {"objects": objects})})), self.assertRaises(NativeRuntimeError):
                client.inspect_native_objects(**args)

    def test_batch_world_consumer_keeps_current_context_checks(self):
        response, _, args = self.batch_fixture()
        world = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        world.layout = LAYOUT_452
        world.sdk = {"build_id": NATIVE_RUNTIME_BUILD_ID}
        world.context = {"pid": 5, "instance_id": 6, "world_identity": 7,
                         "sdk_fingerprint": "a" * 64, "country_id": 9, "token": "b" * 64}
        frame = {"world_identity": 7, "instance_id": 6, "game_date": 8,
                 "paused": True, "single_player": True, "authorized": True}
        client = NativeRuntimeClient(Path("unused.sock"))
        with patch("iag.stellaris.execution.native_world.check_process") as check, patch.object(
                client, "_request", return_value=response) as request:
            result = world.native_object_states(client, args["catalog"], frame, args["objects"], request_id="batch")
        self.assertEqual(len(result.objects), 2)
        self.assertEqual(check.call_count, 2)
        request.assert_called_once()
        with patch("iag.stellaris.execution.native_world.check_process"), patch.object(client, "_request") as request:
            with self.assertRaises(ValueError):
                world.native_object_states(client, args["catalog"], frame | {"single_player": False},
                                           args["objects"], request_id="batch")
            request.assert_not_called()
