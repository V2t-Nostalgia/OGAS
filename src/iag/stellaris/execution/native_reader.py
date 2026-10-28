"""Hash-bound native Writer origins for the existing non-submitting Reader lane.

An origin proves where bytes came from, not current legality or permission to
replay. This first consumer accepts existing native validation/Writer receipts;
natural-capture origins still require their own boundary and actor correlation.
"""
from __future__ import annotations

import hashlib
import json

SCHEMA = 'ogas.captured_reader_construction.v1'


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    ensure_ascii=False).encode()).hexdigest()


def reader_origin(evidence):
    """Validate the original receipt, without requiring its old predicate true."""
    from .native_capabilities import NativeCapability
    from .native_runtime import NativeCommandValidation

    if not isinstance(evidence, dict) or evidence.get('schema') != SCHEMA:
        raise ValueError('Reader requires the original native Writer evidence')
    source = NativeCapability.model_validate_json(json.dumps(evidence['source_candidate']))
    receipt = NativeCommandValidation.model_validate_json(json.dumps(evidence['writer_receipt']))
    context = source.context.model_dump(mode='json')
    if (source.construction_source == 'captured_reader'
            or evidence.get('writer_receipt_sha256') != _digest(evidence['writer_receipt'])
            or any(getattr(receipt, key) != context[key]
                   for key in ('build_id', 'sdk_fingerprint', 'world_identity', 'instance_id'))
            or receipt.command_name != source.command_name or receipt.class_name != source.class_name
            or receipt.country_id != source.actor_country_id
            or receipt.candidate_identity != (source.native_identity or source.candidate_id)
            or receipt.bindings != source.bindings
            or not receipt.structure_checked or not receipt.constructed_from_generated_metadata
            or receipt.parameters_populated is not True or not receipt.destroyed
            or receipt.post_invoked or receipt.ownership_transferred
            or receipt.fixture_paused is not True or receipt.game_date_before is None
            or receipt.game_date_before != receipt.game_date_after):
        raise ValueError('Reader Writer origin is not a closed, exact non-submitting receipt')
    comparison = receipt.serialization_comparison
    if (comparison is None or comparison.status != 'roundtrip_complete'
            or not comparison.decoded_type_matches or not comparison.destroyed):
        raise ValueError('Reader origin lacks a native Writer body and type check')
    body_hex = comparison.native_writer_body_hex
    try:
        body = bytes.fromhex(body_hex)
    except ValueError as error:
        raise ValueError('Invalid native Writer body') from error
    if (not 2 <= len(body) <= 2560 or body.hex() != body_hex
            or evidence.get('body_sha256') != hashlib.sha256(body).hexdigest()):
        raise ValueError('Reader origin body is incomplete or its hash changed')
    return source, receipt, body


def captured_reader_capability(source, writer_receipt):
    """Create a fresh body-bound variant, never an execution authorization."""
    from .native_capabilities import CapabilityPhase

    receipt = writer_receipt.model_dump(mode='json')
    comparison = receipt.get('serialization_comparison') or {}
    body = bytes.fromhex(comparison.get('native_writer_body_hex', ''))
    evidence = {'schema': SCHEMA, 'source_candidate': source.model_dump(mode='json'),
                'writer_receipt': receipt, 'writer_receipt_sha256': _digest(receipt),
                'body_sha256': hashlib.sha256(body).hexdigest()}
    reader_origin(evidence)
    identity = _digest([SCHEMA, source.candidate_id, evidence['body_sha256']])
    return source.model_copy(update={'candidate_id': identity, 'construction_source': 'captured_reader',
        'construction_evidence': evidence, 'phase': CapabilityPhase.CANDIDATE_GENERATED,
        'validation': {}, 'execution_evidence': {}, 'effect_evidence': {}, 'gap': None,
        'tool': source.tool.model_copy(update={'candidate_ids': (identity,), 'execution_available': False})})


def qualify_reader_candidate(candidate):
    """Bind every semantic field and actor to the original Writer invocation."""
    from .native_capabilities import NativeCapability

    current = candidate if isinstance(candidate, NativeCapability) else NativeCapability.model_validate_json(
        json.dumps(candidate))
    source, receipt, body = reader_origin(current.construction_evidence)
    expected = captured_reader_capability(source, receipt)
    keys = ('candidate_id', 'command_name', 'class_name', 'context', 'actor_field',
            'actor_country_id', 'bindings', 'parameter_fields', 'target', 'scope', 'construction_source')
    if any(getattr(current, key) != getattr(expected, key) for key in keys):
        raise ValueError('Reader candidate differs from its native Writer inputs or actor rule')
    return source, receipt, body


def reader_admission_evidence(candidate, result):
    """Return construction/binding checks, consumed by the one admission rule."""
    source, origin, body = qualify_reader_candidate(candidate)
    bound = (result.get('input_body_hex') == body.hex()
             and result.get('body_sha256') == hashlib.sha256(body).hexdigest()
             and result.get('provenance_sha256') == hashlib.sha256(body).hexdigest()
             and result.get('body_provenance') == 'captured_native_writer')
    construction = (result.get('status') == 'reader_probe_complete'
        and result.get('construction_source') == 'captured_reader'
        and result.get('construction_attestation_revision') == 1
        and result.get('validated_object') == 'native_reader'
        and result.get('structure_checked') is True and result.get('constructed') is True
        and result.get('is_valid_first') is True
        and result.get('body_token') == int.from_bytes(body[:2], 'little')
        and result.get('vtable_rva') == origin.vtable_rva and result.get('object_size') == origin.object_size
        and type(result.get('deleting_destructor_rva')) is int and result['deleting_destructor_rva'] > 0
        and result.get('game_date_before') is not None
        and result.get('game_date_before') == result.get('game_date_after'))
    return bound, construction, source.candidate_id
