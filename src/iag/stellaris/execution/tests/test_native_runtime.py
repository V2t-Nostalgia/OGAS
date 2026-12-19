from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from iag.stellaris.execution.native_runtime import (
    LINUX_454_NATIVE_RUNTIME_BUILD_ID,
    NATIVE_RUNTIME_BUILD_ID,
    WINDOWS_NATIVE_RUNTIME_BUILD_ID,
    NativeCommandValidation,
    NativeProbeBinding,
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeManifest,
    NativeRuntimeOutcome,
    NativeRuntimeParameter,
)


class NativeRuntimeClientTests(unittest.TestCase):
    def test_manifest_selfcheck_diagnostics_do_not_block_a_guarded_request(self):
        diagnostics = {"state": "complete", "tables": [{"table": "CTechnology", "qualified": True}],
                       "object_tables": []}
        manifest = {"schema_version": "iag.native_tool_manifest.v1", "platform": "windows-x64",
                    "game_version": "4.6.2", "build_id": WINDOWS_NATIVE_RUNTIME_BUILD_ID,
                    "definition_selfcheck": diagnostics, "tools": [{
                        "action_type": "move_fleet", "action_version": 1, "description": "Move one fleet",
                        "risk_class": "state_change", "verification_state": "build_validation_pending",
                        "parameters": [{"name": name, "type": "uint32", "required": True,
                                        "description": name, "minimum": 0, "maximum": 0xFFFFFFFF}
                                       for name in ("fleet_id", "destination_system_id")]}]}
        reply = (f"IAG1\truntime-tool-manifest\tdescribe_tools\tconfirmed\t{WINDOWS_NATIVE_RUNTIME_BUILD_ID}\t0\t"
                 + json.dumps(manifest) + "\tok")
        client = NativeRuntimeClient("ignored")
        rejected = f"IAG1\tguarded-move\tmove_fleet\trejected\t{WINDOWS_NATIVE_RUNTIME_BUILD_ID}\t0\t1:25\tmultiplayer_host_attempt"
        with patch.object(client, "_exchange", side_effect=[reply, rejected]) as exchange:
            response = client.execute(request_id="guarded-move", action_type="move_fleet", action_version=1,
                                      country_id=0, target={"fleet_id": 1, "destination_system_id": 25})
        self.assertEqual(response.outcome, NativeRuntimeOutcome.REJECTED)
        self.assertEqual(response.detail, "multiplayer_host_attempt")
        self.assertEqual(client.describe_tools().definition_selfcheck, diagnostics)
        self.assertEqual(exchange.call_count, 2)
        self.assertEqual(exchange.call_args_list[1].args[0], b"IAG1\tguarded-move\tmove_fleet\t0\t1\t25\n")
        # Adding this named diagnostic field does not accept arbitrary root fields.
        manifest["unreviewed_execution_grant"] = True
        malformed = reply.replace(json.dumps({k: v for k, v in manifest.items() if k != "unreviewed_execution_grant"}),
                                  json.dumps(manifest))
        unknown_client = NativeRuntimeClient("ignored")
        with patch.object(unknown_client, "_exchange", return_value=malformed):
            with self.assertRaises(NativeRuntimeError):
                unknown_client.describe_tools()

    def test_transport_accepts_exact_supported_build_identities(self):
        profile_manifest = (
            Path(__file__).resolve().parents[5] / "services" / "stellaris_native_runtime"
            / "versions" / "manifests" / "stellaris_4_5_4_windows.json"
        )
        windows_454 = "sha256:" + json.loads(
            profile_manifest.read_text(encoding="utf-8")
        )["binary"]["sha256"]
        for identity in (NATIVE_RUNTIME_BUILD_ID, LINUX_454_NATIVE_RUNTIME_BUILD_ID,
                         WINDOWS_NATIVE_RUNTIME_BUILD_ID, windows_454):
            with self.subTest(identity=identity):
                response = NativeRuntimeClient._parse_response(
                    f"IAG1\tr1\tdescribe_tools\tconfirmed\t{identity}\t0\tmanifest\tok",
                    request_id="r1", action="describe_tools", country_id=0,
                    target_echo="manifest")
                self.assertEqual(response.build_id, identity)
        for identity in ("4.5.4", "0" * 40, LINUX_454_NATIVE_RUNTIME_BUILD_ID[:-1] + "0",
                         windows_454[:-1] + "0"):
            with self.subTest(identity=identity), self.assertRaisesRegex(
                    NativeRuntimeError, "Invalid native response contract" if identity == "4.5.4"
                    else "build identity is unsupported"):
                NativeRuntimeClient._parse_response(
                    f"IAG1\tr1\tdescribe_tools\tconfirmed\t{identity}\t0\tmanifest\tok",
                    request_id="r1", action="describe_tools", country_id=0,
                    target_echo="manifest")

    def test_windows_bound_move_validation_and_submission_use_distinct_wire_actions(self):
        client = NativeRuntimeClient("ignored")
        for validate, action, outcome in (
            (True, "validate_move_fleet", "confirmed"),
            (False, "submit_bound_move_fleet", "pending"),
        ):
            with self.subTest(action=action), patch.object(client, "_exchange") as exchange:
                exchange.return_value = (
                    f"IAG1\tr1\t{action}\t{outcome}\t{WINDOWS_NATIVE_RUNTIME_BUILD_ID}\t7\t8:9\twitness"
                )
                result = client.bound_move_fleet(request_id="r1", country_id=7, fleet_id=8,
                    destination_system_id=9, world_identity=10, instance_id=11, game_date=12,
                    token="a" * 64, validate_only=validate)
                exchange.assert_called_once_with(
                    (f"IAG1\tr1\t{action}\t7\t8\t9\t10\t11\t12\t" + "a" * 64 + "\n").encode("ascii"))
                self.assertEqual(result.outcome.value, outcome)

    def test_native_candidate_positions_require_current_advertised_domain(self):
        from iag.stellaris.execution.native_runtime import NativeRecoveredCommandCatalog
        command = 'add_buildable_to_queue_command'
        catalog = NativeRecoveredCommandCatalog(schema_version='iag.recovered_command_catalog.v1',
            build_id=NATIVE_RUNTIME_BUILD_ID, process_id=5, instance_id=6, probe_revision=46,
            commands=(command,), native_candidate_commands=(command,),
            native_candidate_index_limits={command: 16384 * 4096})
        self.assertEqual(catalog.native_candidate_limit(command), 16384 * 4096)
        self.assertEqual(catalog.native_candidate_limit('research_technology_command'), 16)
        for changes in ({'probe_revision':45}, {'native_candidate_commands':()},
                        {'native_candidate_index_limits':{}},
                        {'native_candidate_index_limits':{command:0}},
                        {'native_candidate_index_limits':{command:16384*4096+1}}):
            with self.subTest(changes=changes):
                self.assertEqual(catalog.model_copy(update=changes).native_candidate_limit(command),16)

    def test_native_domain_attests_current_transport_not_historical_context(self):
        from iag.stellaris.execution.native_runtime import NativeRecoveredCommandCatalog, NativeRuntimeResponse
        catalog = NativeRecoveredCommandCatalog(schema_version="iag.recovered_command_catalog.v1",
            build_id=NATIVE_RUNTIME_BUILD_ID, process_id=5, instance_id=6, probe_revision=21,
            commands=("example",), sdk_fingerprint="a"*64)
        payload = dict(schema_version="iag.native_command_validation.v2", command_name="example",
            class_name="CExampleCommand", build_id=NATIVE_RUNTIME_BUILD_ID, status="native_valid",
            reason="", country_id=7, world_identity=8, candidate_index=0, candidate_count=1,
            candidate_source="native_domain", candidate_identity="country=7;current=1",
            candidate_scan_truncated=False, structure_checked=True, constructed_from_generated_metadata=True,
            native_is_valid=True, validator_kind="native_predicate", parameters_populated=True,
            factory_rva=100, vtable_rva=200, object_size=32, submitted=False, execution_verified=False,
            destroyed=True, run_game_update=False, elapsed_us=4, create_us=1, populate_us=1,
            validate_us=1, destroy_us=1, bindings=[], quote_unavailable_reason=None)
        response = NativeRuntimeResponse(request_id="domain-test", action="validate_recovered_command",
            outcome=NativeRuntimeOutcome.CONFIRMED, build_id=NATIVE_RUNTIME_BUILD_ID, country_id=7,
            target_echo=json.dumps(payload), detail="native_validation_only_no_submission")
        client = NativeRuntimeClient("ignored")
        args = dict(request_id="domain-test", command_name="example", country_id=7, candidate_source="native_domain")
        events = []
        def describe(**kwargs):
            events.append(kwargs["request_id"].split("-")[1])
            return catalog
        def validate(**kwargs):
            events.append("validate")
            return response
        with patch.object(client,"describe_recovered_commands",side_effect=describe), patch.object(client,"_request",side_effect=validate):
            result = client.validate_recovered_command(**args)
        self.assertEqual(events,["before","validate","after"])
        self.assertEqual((result.sdk_fingerprint,result.instance_id),("a"*64,6))
        bound = catalog.model_copy(update={"native_domain_identity": True})
        signed = dict(payload, sdk_fingerprint="a"*64, instance_id=6,
                      transport_process_id=5, transport_probe_revision=21)
        with patch.object(client, "describe_recovered_commands") as describe_live, patch.object(client, "_request") as query:
            query.return_value = response.model_copy(update={"target_echo":json.dumps(signed)})
            actual = client.validate_recovered_command(**args, bound_catalog=bound)
            self.assertEqual(actual.instance_id, 6)
            describe_live.assert_not_called()
            for field in ("transport_process_id", "transport_probe_revision", "instance_id", "sdk_fingerprint"):
                wrong = dict(signed, **{field: "b"*64 if field == "sdk_fingerprint" else 13})
                query.return_value = response.model_copy(update={"target_echo":json.dumps(wrong)})
                with self.assertRaisesRegex(NativeRuntimeError, "transport identity"):
                    client.validate_recovered_command(**args, bound_catalog=bound)
        self.assertFalse(result.submitted)
        self.assertIsNone(result.quote_unavailable_reason)
        unavailable = NativeCommandValidation.model_validate_json(json.dumps(
            {**payload, 'quote_unavailable_reason': 'current_engine_cost_unavailable'}))
        self.assertEqual(unavailable.quote_unavailable_reason, 'current_engine_cost_unavailable')
        self.assertEqual(unavailable.native_cost_source, 'unknown')
        self.assertIsNone(unavailable.native_cost)
        with self.assertRaises(ValueError):
            NativeCommandValidation.model_validate_json(json.dumps({**payload, 'unexpected_quote_field': True}))
        for key,value in (("instance_id",9),("process_id",10),("sdk_fingerprint","b"*64),("probe_revision",22)):
            with self.subTest(key=key), patch.object(client,"describe_recovered_commands",side_effect=[catalog,catalog.model_copy(update={key:value})]), patch.object(client,"_request",return_value=response):
                with self.assertRaisesRegex(NativeRuntimeError,"transport identity changed"):
                    client.validate_recovered_command(**args)
        with patch.object(client,"describe_recovered_commands",return_value=catalog.model_copy(update={"sdk_fingerprint":""})), patch.object(client,"_request") as call:
            with self.assertRaisesRegex(NativeRuntimeError,"identity is incomplete"):
                client.validate_recovered_command(**args)
            call.assert_not_called()

    def body_probe_fixture(self):
        from iag.stellaris.execution.native_runtime import NativeRecoveredCommandCatalog, NativeRuntimeResponse
        catalog = NativeRecoveredCommandCatalog(schema_version="iag.recovered_command_catalog.v1",
            build_id=NATIVE_RUNTIME_BUILD_ID, process_id=5, instance_id=6, probe_revision=15,
            commands=("example",), sdk_fingerprint="a"*64, serialized_body_inspection=True)
        payload = {"status": "reader_probe_complete", "validated_object": "native_reader",
            "input_body_hex": "01020304", "reserialized_body_hex": "01020304", "bytes_equal": True,
            "body_token": 513, "native_is_valid": True, "destroyed": True, "submitted": False,
            "effects_verified": False, "world_identity": 7, "instance_id": 6,
            "game_date_before": 8, "game_date_after": 8}
        import hashlib
        payload.update(body_provenance="untrusted", writer_invoked=True,
                       provenance_sha256=hashlib.sha256(bytes.fromhex("01020304")).hexdigest())
        response = NativeRuntimeResponse(request_id="body-test", action="inspect_serialized_command",
            outcome=NativeRuntimeOutcome.CONFIRMED, build_id=NATIVE_RUNTIME_BUILD_ID, country_id=9,
            target_echo=json.dumps(payload), detail="serialized_body_probe_non_submitting")
        args = dict(request_id="body-test", command_name="example", country_id=9, catalog=catalog,
            expected_world=7, expected_date=8, token="b"*64, body_hex="01020304")
        return response, payload, args

    def test_captured_body_inspection_is_non_submitting_and_hash_bound(self):
        import hashlib
        response, _, args = self.body_probe_fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        with patch.object(client, "_request", return_value=response) as call:
            result = client.inspect_serialized_command(**args)
        self.assertEqual(call.call_args.kwargs["action"], "inspect_serialized_command")
        self.assertEqual(call.call_args.kwargs["target_fields"], (
            "example", "7", "6", "8", "b"*64, "a"*64, "01020304", "read_validate", "untrusted", "-"))
        self.assertFalse(result.submitted)
        self.assertFalse(result.effects_verified)
        self.assertEqual(result.body_sha256, hashlib.sha256(bytes((1, 2, 3, 4))).hexdigest())

    def test_body_probe_rejects_old_runtime_and_malformed_input_without_native_call(self):
        _, _, args = self.body_probe_fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        cases = [{"body_hex": value} for value in ("", "abc", "GG000000", "aa"*2561)]
        cases += [{"catalog": args["catalog"].model_copy(update={"probe_revision": 13})},
                  {"catalog": args["catalog"].model_copy(update={"serialized_body_inspection": False})},
                  {"expected_world": 0}, {"country_id": True}, {"token": ""}, {"check_validity": 1},
                  {"check_validity": False}, {"provenance": "captured_native_writer", "capture_sha256": "0"*64}]
        for changes in cases:
            with self.subTest(changes=changes), patch.object(client, "_request") as call:
                with self.assertRaises(NativeRuntimeError):
                    client.inspect_serialized_command(**(args | changes))
                call.assert_not_called()

    def test_reader_construction_attestation_is_native_and_revision_gated(self):
        response, payload, args = self.body_probe_fixture()
        args['catalog'] = args['catalog'].model_copy(update={'probe_revision':43})
        attested = payload | dict(construction_attestation_revision=1, construction_source='captured_reader',
            command_name='example', class_name='CExample', build_id=args['catalog'].build_id,
            sdk_fingerprint='a'*64, country_id=9, vtable_rva=100, object_size=40,
            deleting_destructor_rva=200, structure_checked=True, constructed=True,
            is_valid_first=True, validator_kind='native_predicate')
        client = NativeRuntimeClient(Path('unused.sock'))
        with patch.object(client, '_request', return_value=response.model_copy(update={'target_echo':json.dumps(attested)})):
            result = client.inspect_serialized_command(**args)
        self.assertEqual(result.construction_attestation_revision, 1)
        self.assertFalse(result.submitted)
        for change in ({'construction_attestation_revision':None}, {'command_name':'other'},
                       {'sdk_fingerprint':'b'*64}, {'country_id':8}, {'structure_checked':False},
                       {'is_valid_first':False}, {'deleting_destructor_rva':0}):
            with self.subTest(change=change), patch.object(client, '_request', return_value=response.model_copy(
                    update={'target_echo':json.dumps(attested | change)})):
                with self.assertRaisesRegex(NativeRuntimeError, 'construction attestation'):
                    client.inspect_serialized_command(**args)

    def test_body_probe_cannot_claim_effects_or_change_world_date_or_body(self):
        response, payload, args = self.body_probe_fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        for field, value in (("world_identity", 77), ("instance_id", 66), ("game_date_after", 88),
                             ("input_body_hex", "01020305"), ("submitted", True), ("effects_verified", True),
                             ("destroyed", False), ("body_provenance", "captured_native_writer"),
                             ("provenance_sha256", "0"*64)):
            with self.subTest(field=field), patch.object(client, "_request", return_value=response.model_copy(
                    update={"target_echo": json.dumps(payload | {field: value})})):
                with self.assertRaises(NativeRuntimeError):
                    client.inspect_serialized_command(**args)

    def test_qualified_affordance_uses_existing_reader_lane_and_exact_context(self):
        response, payload, args = self.body_probe_fixture()
        catalog = args["catalog"].model_copy(update={"probe_revision":17,
            "qualified_affordance_families":("economy_can_buy",)})
        observation = dict(status="observed",called=True,family="economy_can_buy",predicate_rva=0x24EDB00,
            country_id=9,subject_key_hex="656e65726779",result=False,native_reason_utf8_hex="6e6f",
            predicate_ns=80,actor_field_offset=52,subject_field_offset=40,
            source="current_reader_fields_and_typed_databases",submitted=False)
        payload = payload | {"affordance_observation":observation,"reader_validate_ns":200}
        client = NativeRuntimeClient(Path("unused.sock"))
        with patch.object(client,"_request",return_value=response.model_copy(update={"target_echo":json.dumps(payload)})) as call:
            result = client.inspect_serialized_command(**(args | {"catalog":catalog,"affordance_family":"economy_can_buy"}))
        self.assertEqual(call.call_args.kwargs["target_fields"][-1],"economy_can_buy")
        self.assertEqual(call.call_args.kwargs["action"],"inspect_serialized_command")
        self.assertFalse(result.affordance_observation.result)
        self.assertTrue(result.native_is_valid)
        self.assertFalse(result.submitted)
        for change in ({"country_id":10},{"family":"tradition_is_possible"},{"called":False},{"submitted":True}):
            changed = payload | {"affordance_observation":observation | change}
            with self.subTest(change=change), patch.object(client,"_request",return_value=response.model_copy(update={"target_echo":json.dumps(changed)})):
                with self.assertRaises(NativeRuntimeError):
                    client.inspect_serialized_command(**(args | {"catalog":catalog,"affordance_family":"economy_can_buy"}))

    def test_qualified_affordance_cannot_invoke_unmapped_or_unchecked_family(self):
        _, _, args = self.body_probe_fixture()
        client = NativeRuntimeClient(Path("unused.sock"))
        mapped = args["catalog"].model_copy(update={"probe_revision":17,"qualified_affordance_families":("economy_can_buy",)})
        for changes in ({"affordance_family":"economy_can_buy"},
                        {"affordance_family":"unknown","catalog":mapped},
                        {"affordance_family":"economy_can_buy","catalog":mapped,"check_validity":False},
                        {"affordance_family":"tradition_is_possible","catalog":mapped}):
            with self.subTest(changes=changes), patch.object(client,"_request") as call:
                with self.assertRaises(NativeRuntimeError):
                    client.inspect_serialized_command(**(args | changes))
                call.assert_not_called()

    def test_serialization_roundtrip_is_not_effect_or_submission_evidence(self) -> None:
        from pydantic import ValidationError
        from iag.stellaris.execution.native_runtime import NativeSerializationComparison

        comparison = NativeSerializationComparison(status="roundtrip_complete", bytes_equal=True,
            decoded_type_matches=True, destroyed=True, native_is_valid=True)
        self.assertFalse(comparison.submitted)
        self.assertFalse(comparison.effects_verified)
        for field in ("submitted", "effects_verified"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                NativeSerializationComparison.model_validate({"status":"roundtrip_complete",field:True})

    def test_byte_enum_codec_requires_advertisement_and_preserves_width(self) -> None:
        from types import SimpleNamespace
        from pydantic import ValidationError

        catalog = SimpleNamespace(probe_revision=46, commands=("enact_decision_planet_command",),
            sdk_fingerprint="a" * 64, instance_id=1, constraint_storage_kinds=("u8",))
        args = dict(command_name="enact_decision_planet_command", catalog=catalog, expected_world=1,
                    expected_date=1, candidate_identity="b" * 64, country_id=0)
        for value in (0, 255):
            binding = NativeProbeBinding(field="carrier_type", storage_kind="u8", reference_type="", value=value)
            fields = NativeRuntimeClient._constraint_target_fields(**args, bindings=(binding,))
            self.assertEqual(fields[8], f"carrier_type~u8~{value}")
        for value in (-1, 256, True):
            with self.assertRaises(ValidationError):
                NativeProbeBinding(field="carrier_type", storage_kind="u8", reference_type="", value=value)
        catalog.constraint_storage_kinds = ()
        with self.assertRaises(NativeRuntimeError):
            NativeRuntimeClient._constraint_target_fields(**args, bindings=(binding,))

    def test_scoped_probe_evidence_is_typed_and_never_execution(self) -> None:
        from pydantic import ValidationError

        binding = NativeProbeBinding(
            field="id", storage_kind="u32", reference_type="", value=0xFFFFFFFF
        )
        self.assertEqual(binding.storage_kind, "u32")
        self.assertEqual(
            NativeCommandValidation.model_fields["scoped_lookup_calls"].default, 0
        )
        with self.assertRaises(ValidationError):
            NativeProbeBinding(
                field="id", storage_kind="u32", reference_type="", value=True
            )

    def test_generated_unregistered_command_probe_is_not_execution_evidence(
        self,
    ) -> None:
        payload = {
            "schema_version": "iag.native_command_validation.v2",
            "command_name": "hire_leader",
            "country_id": 7,
            "class_name": "CHireLeaderCommand",
            "build_id": NATIVE_RUNTIME_BUILD_ID,
            "status": "native_invalid",
            "reason": "native_rules_rejected_candidate",
            "candidate_index": 0,
            "candidate_count": 1,
            "candidate_scan_truncated": False,
            "structure_checked": True,
            "run_game_update": False,
            "elapsed_us": 10,
            "create_us": 1,
            "populate_us": 1,
            "validate_us": 6,
            "destroy_us": 1,
            "bindings": [
                {
                    "field": "leader",
                    "storage_kind": "ref",
                    "reference_type": "CLeader",
                    "value": 42,
                }
            ],
            "constructed_from_generated_metadata": True,
            "native_is_valid": False,
            "factory_rva": 0x6D1FA0,
            "vtable_rva": 0x23949C0,
            "object_size": 0x28,
            "submitted": False,
            "execution_verified": False,
            "destroyed": True,
        }
        client = NativeRuntimeClient("ignored")
        response = (
            "IAG1\tprobe-1\tvalidate_recovered_command\tconfirmed\t"
            f"{NATIVE_RUNTIME_BUILD_ID}\t7\t{json.dumps(payload)}\t"
            "native_validation_only_no_submission"
        )
        with patch.object(client, "_exchange", return_value=response) as exchange:
            result = client.probe_hire_leader(
                request_id="probe-1", country_id=7, leader_id=42
            )
        exchange.assert_called_once_with(
            b"IAG1\tprobe-1\tvalidate_recovered_command\t7\thire_leader\t42\t0\n"
        )
        self.assertFalse(result.native_is_valid)
        self.assertFalse(result.submitted)
        self.assertFalse(result.execution_verified)
        self.assertEqual(result.scoped_lookup_calls, 0)
        future = NativeCommandValidation.model_validate_json(
            json.dumps({**payload, "scoped_lookup_calls": 2})
        )
        self.assertEqual(future.scoped_lookup_calls, 2)
        for count in (-1, 257, True):
            with self.assertRaises(ValueError):
                NativeCommandValidation.model_validate_json(
                    json.dumps({**payload, "scoped_lookup_calls": count})
                )

        with (
            patch.object(
                client,
                "_exchange",
                return_value=response.replace('"value": 42', '"value": 43'),
            ),
            self.assertRaisesRegex(NativeRuntimeError, "target mismatch"),
        ):
            client.probe_hire_leader(request_id="probe-1", country_id=7, leader_id=42)

        payload["submitted"] = True
        with (
            patch.object(
                client,
                "_exchange",
                return_value=response.replace(
                    '"submitted": false', '"submitted": true'
                ),
            ),
            self.assertRaisesRegex(NativeRuntimeError, "Invalid generated command"),
        ):
            client.probe_hire_leader(request_id="probe-1", country_id=7, leader_id=42)

        with patch.object(client, "_exchange") as exchange:
            for value in (True, -1, 0xFFFFFFFF, "7"):
                with self.assertRaises(NativeRuntimeError):
                    client.validate_recovered_command(
                        request_id="probe-1",
                        command_name="hire_leader",
                        country_id=value,
                    )
            with self.assertRaises(NativeRuntimeError):
                client.validate_recovered_command(
                    request_id="probe-1", command_name="hire_leader", candidate_index=16
                )
        exchange.assert_not_called()

    def test_generated_probe_auto_parameters_are_not_raw_protocol_targets(self) -> None:
        client = NativeRuntimeClient("ignored")
        with (
            patch.object(
                client, "_request", side_effect=NativeRuntimeError("fixture")
            ) as request,
            self.assertRaisesRegex(NativeRuntimeError, "fixture"),
        ):
            client.validate_recovered_command(
                request_id="probe-auto", command_name="finish_agenda_command"
            )
        request.assert_called_once_with(
            request_id="probe-auto",
            action="validate_recovered_command",
            country_id=0xFFFFFFFF,
            target_fields=("finish_agenda_command", "auto", "0"),
        )

    def test_parses_correlated_verified_response(self) -> None:
        response = NativeRuntimeClient._parse_response(
            f"IAG1\trequest-1\tstop_research\tconfirmed\t"
            f"{NATIVE_RUNTIME_BUILD_ID}\t7\ttech_shields_2\t"
            "native_postcondition_not_researching",
            request_id="request-1",
            action="stop_research",
            country_id=7,
            target_echo="tech_shields_2",
        )

        self.assertEqual(response.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(response.country_id, 7)
        self.assertEqual(response.technology_id, "tech_shields_2")

    def test_rejects_wrong_build_or_correlation(self) -> None:
        base = "IAG1\trequest-1\tstop_research\tconfirmed\t{}\t7\ttech_shields_2\tok"
        with self.assertRaisesRegex(NativeRuntimeError, "build identity"):
            NativeRuntimeClient._parse_response(
                base.format("0" * 40),
                request_id="request-1",
                action="stop_research",
                country_id=7,
                target_echo="tech_shields_2",
            )
        with self.assertRaisesRegex(NativeRuntimeError, "correlation"):
            NativeRuntimeClient._parse_response(
                base.format(NATIVE_RUNTIME_BUILD_ID),
                request_id="different-request",
                action="stop_research",
                country_id=7,
                target_echo="tech_shields_2",
            )

    def test_parses_correlated_move_response(self) -> None:
        response = NativeRuntimeClient._parse_response(
            f"IAG1\tmove-1\tmove_fleet\tconfirmed\t"
            f"{NATIVE_RUNTIME_BUILD_ID}\t0\t888:47\t"
            "native_postcondition_player_movement_order_present",
            request_id="move-1",
            action="move_fleet",
            country_id=0,
            target_echo="888:47",
        )

        self.assertEqual(response.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(response.target_echo, "888:47")
        self.assertIsNone(response.technology_id)

    def test_parses_correlated_attack_response(self) -> None:
        response = NativeRuntimeClient._parse_response(
            f"IAG1\tattack-1\tattack_fleet\tconfirmed\t"
            f"{NATIVE_RUNTIME_BUILD_ID}\t0\t888:220\t"
            "native_postcondition_attack_order_matches_target",
            request_id="attack-1",
            action="attack_fleet",
            country_id=0,
            target_echo="888:220",
        )

        self.assertEqual(response.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(response.target_echo, "888:220")
        self.assertIsNone(response.technology_id)

    def test_regular_file_is_not_a_runtime_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "runtime.sock"
            path.write_text("not a socket", encoding="utf-8")
            self.assertFalse(NativeRuntimeClient(path).available())

    def test_response_transport_accepts_utf8_event_keys(self) -> None:
        line = NativeRuntimeClient._decode_line(
            "IAG1\tr\tinspect_open_events\tconfirmed\tb\t1\t"
            '{"title_key":"测试事件"}\tok\n'.encode()
        )

        self.assertIn("测试事件", line)

    def test_uint64_parameter_enforces_full_width_bounds(self) -> None:
        parameter = NativeRuntimeParameter.model_validate(
            {
                "name": "pending_action_id",
                "type": "uint64",
                "required": True,
                "description": "Pending action id.",
                "minimum": 1,
                "maximum": 0xFFFFFFFFFFFFFFFF,
            }
        )

        self.assertEqual(parameter.encode(0xFFFFFFFFFFFFFFFF), str(0xFFFFFFFFFFFFFFFF))
        with self.assertRaises(NativeRuntimeError):
            parameter.encode(0x10000000000000000)

    def test_inspect_open_events_returns_typed_stable_candidates(self) -> None:
        payload = json.dumps(
            {
                "schema_version": "iag.open_event_state.v1",
                "country_id": 9,
                "content_mode": "stable_keys_no_rng",
                "truncated": False,
                "events": [
                    {
                        "open_event_id": 41,
                        "event_definition_id": 77,
                        "title_key": "ancrel.1000.name",
                        "description_state": "dynamic_unrendered",
                        "options_truncated": False,
                        "options": [
                            {
                                "option_index": 2,
                                "text_key": "ancrel.1000.a",
                            }
                        ],
                    }
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        requests: list[bytes] = []

        def exchange(request: bytes) -> str:
            requests.append(request)
            return (
                "IAG1\tevent-state-1\tinspect_open_events\tconfirmed\t"
                f"{NATIVE_RUNTIME_BUILD_ID}\t9\t{payload}\t"
                "open_event_state_stable_keys"
            )

        client = NativeRuntimeClient("ignored")
        with patch.object(client, "_exchange", side_effect=exchange):
            state = client.inspect_open_events(
                request_id="event-state-1",
                country_id=9,
            )

        self.assertEqual(
            requests,
            [b"IAG1\tevent-state-1\tinspect_open_events\t9\n"],
        )
        self.assertEqual(state.events[0].open_event_id, 41)
        self.assertEqual(state.events[0].options[0].option_index, 2)

    def test_inspect_pending_diplomatic_actions_returns_typed_candidates(
        self,
    ) -> None:
        payload = json.dumps(
            {
                "schema_version": "iag.pending_diplomatic_action_state.v1",
                "country_id": 9,
                "truncated": False,
                "actions": [
                    {
                        "pending_action_id": 0xFEDCBA9876543210,
                        "action_tag": "declare_war",
                        "actor_country_id": 4,
                        "recipient_country_id": 9,
                        "can_accept": True,
                        "can_reject": True,
                    }
                ],
            },
            separators=(",", ":"),
        )
        requests: list[bytes] = []

        def exchange(request: bytes) -> str:
            requests.append(request)
            return (
                "IAG1\tdiplomacy-state-1\tinspect_pending_diplomatic_actions\t"
                f"confirmed\t{NATIVE_RUNTIME_BUILD_ID}\t9\t{payload}\t"
                "pending_diplomatic_action_state_current_candidates"
            )

        client = NativeRuntimeClient("ignored")
        with patch.object(client, "_exchange", side_effect=exchange):
            state = client.inspect_pending_diplomatic_actions(
                request_id="diplomacy-state-1",
                country_id=9,
            )

        self.assertEqual(
            requests,
            [b"IAG1\tdiplomacy-state-1\tinspect_pending_diplomatic_actions\t9\n"],
        )
        self.assertEqual(
            state.actions[0].pending_action_id,
            0xFEDCBA9876543210,
        )
        self.assertEqual(state.actions[0].action_tag, "declare_war")

    def test_runtime_manifest_drives_generic_argument_order(self) -> None:
        manifest = json.dumps(
            {
                "schema_version": "iag.native_tool_manifest.v1",
                "platform": "windows-x64",
                "game_version": "Stellaris 4.4.6",
                "build_id": WINDOWS_NATIVE_RUNTIME_BUILD_ID,
                "tools": [
                    {
                        "action_type": "move_fleet",
                        "action_version": 1,
                        "application_id": "fleet_operations",
                        "description": "Move one fleet.",
                        "risk_class": "state_change",
                        "verification_state": "live_verified",
                        "parameters": [
                            {
                                "name": "fleet_id",
                                "type": "uint32",
                                "required": True,
                                "description": "Fleet id.",
                                "minimum": 0,
                                "maximum": 0xFFFFFFFF,
                            },
                            {
                                "name": "destination_system_id",
                                "type": "uint32",
                                "required": True,
                                "description": "System id.",
                                "minimum": 0,
                                "maximum": 0xFFFFFFFF,
                            },
                        ],
                    }
                ],
            },
            separators=(",", ":"),
        )
        requests: list[bytes] = []

        def exchange(request: bytes) -> str:
            requests.append(request)
            if b"\tdescribe_tools\t" in request:
                return (
                    "IAG1\truntime-tool-manifest\tdescribe_tools\tconfirmed\t"
                    f"{WINDOWS_NATIVE_RUNTIME_BUILD_ID}\t0\t{manifest}\t"
                    "runtime_tool_manifest"
                )
            return (
                "IAG1\tmove-1\tmove_fleet\tconfirmed\t"
                f"{WINDOWS_NATIVE_RUNTIME_BUILD_ID}\t7\t888:47\t"
                "native_postcondition_move_order_type_present"
            )

        client = NativeRuntimeClient("ignored")
        with patch.object(client, "_exchange", side_effect=exchange):
            catalog = client.describe_tools()
            response = client.execute(
                request_id="move-1",
                action_type="move_fleet",
                action_version=1,
                country_id=7,
                target={"destination_system_id": 47, "fleet_id": 888},
            )

        self.assertEqual(catalog.tools[0].application_id, "fleet_operations")
        self.assertEqual(
            tuple(item.name for item in catalog.tools[0].parameters),
            ("fleet_id", "destination_system_id"),
        )
        self.assertEqual(response.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(
            requests[1],
            b"IAG1\tmove-1\tmove_fleet\t7\t888\t47\n",
        )

    def test_targetless_runtime_action_has_no_placeholder_field(self) -> None:
        manifest = json.dumps(
            {
                "schema_version": "iag.native_tool_manifest.v1",
                "platform": "linux-x86_64",
                "game_version": "Stellaris 4.4.6",
                "build_id": NATIVE_RUNTIME_BUILD_ID,
                "tools": [
                    {
                        "action_type": "join_galactic_community",
                        "action_version": 1,
                        "application_id": "etc",
                        "description": "Join the Galactic Community.",
                        "risk_class": "state_change",
                        "verification_state": "paired_capture",
                        "parameters": [],
                    }
                ],
            },
            separators=(",", ":"),
        )
        requests: list[bytes] = []

        def exchange(request: bytes) -> str:
            requests.append(request)
            if b"\tdescribe_tools\t" in request:
                return (
                    "IAG1\truntime-tool-manifest\tdescribe_tools\tconfirmed\t"
                    f"{NATIVE_RUNTIME_BUILD_ID}\t0\t{manifest}\t"
                    "runtime_tool_manifest"
                )
            return (
                "IAG1\tjoin-1\tjoin_galactic_community\trejected\t"
                f"{NATIVE_RUNTIME_BUILD_ID}\t16777219\t-\t"
                "native_is_valid_false_before_submit"
            )

        client = NativeRuntimeClient("ignored")
        with patch.object(client, "_exchange", side_effect=exchange):
            client.execute(
                request_id="join-1",
                action_type="join_galactic_community",
                action_version=1,
                country_id=16777219,
                target={},
            )

        self.assertEqual(
            requests[1],
            b"IAG1\tjoin-1\tjoin_galactic_community\t16777219\n",
        )

    def test_optional_runtime_parameter_encodes_as_empty_field(self) -> None:
        manifest = json.dumps(
            {
                "schema_version": "iag.native_tool_manifest.v1",
                "platform": "linux-x86_64",
                "game_version": "Stellaris 4.4.6",
                "build_id": NATIVE_RUNTIME_BUILD_ID,
                "tools": [
                    {
                        "action_type": "example_action",
                        "action_version": 1,
                        "application_id": "etc",
                        "description": "Test optional parameter encoding.",
                        "risk_class": "state_change",
                        "verification_state": "live_verified",
                        "parameters": [
                            {
                                "name": "object_id",
                                "type": "uint32",
                                "required": True,
                                "description": "Object id.",
                                "minimum": 0,
                                "maximum": 0xFFFFFFFF,
                            },
                            {
                                "name": "label",
                                "type": "string",
                                "required": False,
                                "description": "Optional label.",
                                "maximum_length": 40,
                            },
                        ],
                    }
                ],
            },
            separators=(",", ":"),
        )
        requests: list[bytes] = []

        def exchange(request: bytes) -> str:
            requests.append(request)
            if b"\tdescribe_tools\t" in request:
                return (
                    "IAG1\truntime-tool-manifest\tdescribe_tools\tconfirmed\t"
                    f"{NATIVE_RUNTIME_BUILD_ID}\t0\t{manifest}\t"
                    "runtime_tool_manifest"
                )
            return (
                "IAG1\toptional-1\texample_action\tconfirmed\t"
                f"{NATIVE_RUNTIME_BUILD_ID}\t4\t9:\tok"
            )

        client = NativeRuntimeClient("ignored")

        with patch.object(client, "_exchange", side_effect=exchange):
            client.execute(
                request_id="optional-1",
                action_type="example_action",
                action_version=1,
                country_id=4,
                target={"object_id": 9, "label": None},
            )

        self.assertEqual(
            requests[1],
            b"IAG1\toptional-1\texample_action\t4\t9\t\n",
        )

    def test_manifest_accepts_bounded_capture_record_parameter(self) -> None:
        manifest = NativeRuntimeManifest.model_validate(
            {
                "schema_version": "iag.native_tool_manifest.v1",
                "platform": "linux-x86_64",
                "game_version": "Stellaris 4.4.6",
                "build_id": NATIVE_RUNTIME_BUILD_ID,
                "tools": (
                    {
                        "action_type": "create_ship_design",
                        "action_version": 1,
                        "application_id": "fleet_operations",
                        "description": "Capture-backed ship design.",
                        "risk_class": "state_change",
                        "verification_state": "paired_capture",
                        "parameters": (
                            {
                                "name": "verified_record_hex",
                                "type": "string",
                                "required": True,
                                "description": "Verified record body.",
                                "maximum_length": 60_000,
                            },
                        ),
                    },
                ),
            }
        )

        self.assertEqual(
            manifest.tools[0].parameters[0].maximum_length,
            60_000,
        )


if __name__ == "__main__":
    unittest.main()
