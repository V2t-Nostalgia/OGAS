"""Synthetic A2 evidence validation; no native calibration is claimed here."""
import copy
import hashlib
import unittest

from sdk_recovery.typed_constructor_plans import calibrated_static_parameter_map, emit_header
from test_constructor_transport import digest, fixture, result

from iag.stellaris.execution.native_capabilities import generated_capability, typed_constructor_transport
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError


def static_fixture():
    candidate, _, catalog = fixture()
    evidence = copy.deepcopy(candidate.construction_evidence)
    profile = evidence['profile']
    profile['constructor_sha256'] = hashlib.sha256(bytes.fromhex(profile['signature'])).hexdigest()
    static = dict(schema='ogas.static_constructor_field_map.v1', build_id=candidate.context.build_id,
        sdk_fingerprint=candidate.context.sdk_fingerprint, command=profile['command'], class_name=profile['class'],
        constructor_rva=profile['constructor_rva'], constructor_sha256=profile['constructor_sha256'],
        profile_sha256=digest(profile), extractor_sha256='e'*64, complete=True, unresolved=[],
        grants_capability=False, standalone_qualified=False, fields=[])
    for field in evidence['parameter_map']['fields']:
        static['fields'].append({k:field[k] for k in
            ('argument_index','kind','native_type','parameter_type','writer_paths')} |
            dict(composite_member=False, stores=[dict(shape='direct', evidence_rva=1234)]))
    calibration = dict(schema='ogas.static_constructor_calibration.v1', build_id=static['build_id'],
        sdk_fingerprint=static['sdk_fingerprint'], extractor_sha256=static['extractor_sha256'],
        case_count=9, cases=[], comparisons=[], all_equal=True, capability_grants=0,
        original_archive_sha256='f'*64)
    for index in range(3):
        predicted = copy.deepcopy(static)
        predicted['constructor_rva'] += index
        differential = copy.deepcopy(evidence['parameter_map'])
        differential.update(constructor_rva=predicted['constructor_rva'], profile_sha256=predicted['profile_sha256'])
        requests = [f'comparison-{index}-{n}' for n in range(3)]
        calibration['comparisons'].append(dict(constructor_rva=predicted['constructor_rva'],
            command=predicted['command'], profile_sha256=predicted['profile_sha256'], static_map=predicted,
            differential=differential, static_map_sha256=digest(predicted), differential_sha256=digest(differential),
            requests=requests))
        for request in requests:
            calibration['cases'].append(dict(request_id=request, constructor_rva=predicted['constructor_rva'],
                command=predicted['command'], profile_sha256=predicted['profile_sha256'], equivalent=True,
                exact_constructor_abi_equal=True, started_sha256=digest(request), completed_sha256=digest([request]),
                body_sha256='b'*64, member_sha256='c'*64, old_profile_sha256='d'*64,
                field_values=[dict(argument_index=f['argument_index'], writer_paths=f['writer_paths'],
                    input_matches=True, bytes_sha256='a'*64) for f in predicted['fields']]))
    evidence['parameter_map'] = calibrated_static_parameter_map(profile, static, calibration)
    transport = typed_constructor_transport(evidence, candidate.context, candidate.command_name, candidate.class_name)
    candidate = generated_capability(candidate.context, candidate.command_name, candidate.class_name,
        candidate.bindings, transport.actor_field, actor_country_id=candidate.actor_country_id,
        construction_evidence=evidence)
    return candidate, transport, catalog.model_copy(update={'qualified_typed_constructors':(transport,)})


class StaticConstructorTransportTests(unittest.TestCase):
    def test_compiler_and_native_selector_pin_the_same_static_map(self):
        candidate, transport, catalog = static_fixture()
        evidence = candidate.construction_evidence
        mapping = evidence['parameter_map']
        self.assertFalse(mapping['grants_capability'])
        self.assertEqual(mapping['mapping_strategy'], 'calibrated_static')
        self.assertTrue(all('observations' not in field for field in mapping['fields']))
        header = emit_header(dict(build_id=catalog.build_id, sdk_fingerprint=catalog.sdk_fingerprint,
            constructors=[evidence['profile']], qualified_parameter_maps=[dict(parameter_map=mapping,
                actor_rule=evidence['actor_rule'])]))
        self.assertIn(transport.parameter_map_sha256, header)
        encoded = NativeRuntimeClient._constraint_target_fields(catalog=catalog,
            command_name=candidate.command_name, expected_world=20, expected_date=42,
            candidate_identity=candidate.candidate_id, bindings=candidate.bindings, country_id=0,
            constructor=transport)
        self.assertEqual(encoded[3], transport.selector)
        self.assertEqual(result(candidate).parameter_map_sha256, transport.parameter_map_sha256)
        with self.assertRaises(NativeRuntimeError):
            NativeRuntimeClient._constraint_target_fields(catalog=fixture()[2],
                command_name=candidate.command_name, expected_world=20, expected_date=42,
                candidate_identity=candidate.candidate_id, bindings=candidate.bindings, country_id=0,
                constructor=transport)

    def test_missing_or_changed_calibration_never_qualifies_static_fields(self):
        candidate, _, _ = static_fixture()
        changes = (
            lambda m:m['calibration']['cases'].pop(),
            lambda m:m['calibration'].update(all_equal=False),
            lambda m:m['static_map'].update(extractor_sha256='0'*64),
            lambda m:m['calibration']['cases'][0].update(equivalent=False),
            lambda m:m['calibration']['cases'][0].update(request_id=m['calibration']['cases'][1]['request_id']),
            lambda m:m['calibration']['cases'][0]['field_values'][0].update(input_matches=False),
            lambda m:m['calibration']['comparisons'][0]['differential']['fields'][0].update(writer_paths=[[65,999]]),
            lambda m:m['calibration']['comparisons'][0]['requests'].append('unmatched'),
            lambda m:m['static_map']['fields'][0].update(stores=[]),
            lambda m:m['static_map']['fields'][0].update(composite_member=True),
            lambda m:m['fields'][0].update(writer_paths=[[65,999]]),
            lambda m:m['fields'][0].update(observations=[{'pretend':'differential'}]),
            lambda m:m['static_map'].update(complete=False),
            lambda m:m['static_map'].update(profile_sha256='f'*64),
        )
        for change in changes:
            with self.subTest(change=change):
                evidence = copy.deepcopy(candidate.construction_evidence)
                change(evidence['parameter_map'])
                with self.assertRaises((ValueError, KeyError)):
                    typed_constructor_transport(evidence, candidate.context, candidate.command_name, candidate.class_name)

    def test_matching_checksums_do_not_hide_differential_path_disagreement(self):
        candidate, _, _ = static_fixture()
        evidence = copy.deepcopy(candidate.construction_evidence)
        comparison = evidence['parameter_map']['calibration']['comparisons'][0]
        comparison['differential']['fields'][0]['writer_paths'] = [[65,999]]
        comparison['differential_sha256'] = digest(comparison['differential'])
        with self.assertRaisesRegex(ValueError, 'differs from its differential'):
            typed_constructor_transport(evidence, candidate.context, candidate.command_name, candidate.class_name)
