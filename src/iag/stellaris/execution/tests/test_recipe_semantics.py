"""Architect review 2026-10-25: alternatives, support and independence evidence."""
from dataclasses import replace
import hashlib
import json

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, CommandRecipe, NativeCandidateService, RecipeConstraint,
    RecipeEvidence, RecipeField, RecipeHop, RecipePath, RelationExample,
    candidate_domain_fingerprint, infer_reference_recipe, verify_candidate_witness,
)
from iag.stellaris.execution.native_relation_graph import NativeNode, RelationSchema
from iag.stellaris.execution.tests.test_native_relation_graph import batch, collection, field, graph, schema, unsigned


def alternative_fixture(*, missing_alternative=False, extra=False):
    evidence = schema(('CColony', [103], 'CDistrict', 'list'))
    recovered = RelationSchema.from_evidence(evidence)
    members = collection(101, [0x01000001, 0x02000002]) + field(102, unsigned(0))
    if not missing_alternative:
        members += collection(103, [0x01000001, 0x03000003] + ([0x04000004] if extra else []))
    current = graph(batch([
        ('CCountry', 0, collection(100, [0x05000005]), {}),
        ('CColony', 0x05000005, members, {}),
    ]), evidence=evidence)
    command = dict(token_name='alternative_command', fields=[
        dict(name='country', kind='ref', ref='CCountry'),
        dict(name='colony', kind='ref', ref='CColony'),
        dict(name='district', kind='ref', ref='CDistrict'),
    ])
    example = RelationExample(command=command['token_name'], graph=current,
        observation_snapshot=current.identity, values=dict(country=current.actor,
            colony=NativeNode('CColony', 0x05000005), district=NativeNode('CDistrict', 0x01000001)),
        evidence_reference='native-positive/one.json', evidence_sha256='a'*64, source='native_true')
    recipe = infer_reference_recipe(command, recovered, [example], actor_field='country')
    return current, recovered, command, example, recipe


def test_shortest_common_paths_are_union_not_arbitrary_selection_or_intersection():
    current, _, _, _, recipe = alternative_fixture()
    rule = next(f for f in recipe.fields if f.name == 'district').constraints[0]
    assert {p.hops[0].token_path for p in rule.paths()} == {(101,), (103,)}
    assert rule.inference_support == 'low_support' and rule.observed_support == 1
    service = NativeCandidateService(lambda _: recipe)
    snapshot = CandidateSnapshot(current)
    page = service.candidates(recipe.command, 0, snapshot)
    assert {c.values['district'].reference for c in page.candidates} == {0x01000001, 0x02000002, 0x03000003}
    assert len(page.candidates) == 3 and not page.gaps
    for candidate in page.candidates:
        assert verify_candidate_witness(candidate, recipe, snapshot)
    alternative = next(c for c in page.candidates if c.values['district'].reference == 0x03000003)
    assert alternative.witnesses['district'].paths[0][0].token_path == (103,)
    assert alternative.witnesses['district'].constraint_support == ((1, 'low_support'),)
    # Dropping the recorded alternative must not accept its witness as the first path.
    fields = tuple(f.model_copy(update={'constraints': (rule.model_copy(update={'alternatives': ()}),)})
        if f.name == 'district' else f for f in recipe.fields)
    first_only = recipe.model_copy(update={'fields': fields})
    forged = replace(alternative, recipe_sha256=first_only.sha256)
    assert not verify_candidate_witness(forged, first_only, snapshot)
    assert CommandRecipe.model_validate_json(recipe.model_dump_json()) == recipe


def test_incomplete_alternative_does_not_prove_empty_and_alternative_changes_expire_cursor():
    current, _, _, _, recipe = alternative_fixture()
    partial, *_ = alternative_fixture(missing_alternative=True)
    service = NativeCandidateService(lambda _: recipe)
    page = service.candidates(recipe.command, 0, CandidateSnapshot(partial))
    assert page.gaps and page.status != 'domain_empty'
    assert candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(partial)) is None
    first = candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(current))
    expanded, *_ = alternative_fixture(extra=True)
    second = candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(expanded))
    assert first and second and first != second
    with pytest.raises(ValueError, match='changed or is incomplete'):
        service.continuation_cursor(recipe.command, 0, CandidateSnapshot(expanded), offset=1, domain_sha256=first)


def test_support_is_labelled_without_becoming_an_admission_threshold():
    current, recovered, command, sample, low = alternative_fixture()
    samples = [sample, replace(sample, evidence_reference='native-positive/two.json', evidence_sha256='b'*64),
               replace(sample, evidence_reference='native-positive/three.json', evidence_sha256='c'*64)]
    supported = infer_reference_recipe(command, recovered, samples, actor_field='country', version=2)
    assert {c.inference_support for f in supported.fields for c in f.constraints} == {'supported'}
    for recipe in (low, supported):
        assert not recipe.unresolved
        assert len(NativeCandidateService(lambda _: recipe).candidates(recipe.command, 0, CandidateSnapshot(current)).candidates) == 3
    rule = next(f for f in low.fields if f.constraints).constraints[0]
    with pytest.raises(ValueError, match='support label'):
        RecipeConstraint.model_validate(rule.model_dump() | {'inference_support': 'supported'})


def test_old_single_path_recipe_serialization_keeps_its_identity():
    body = dict(anchor='$actor', hops=[dict(owner_class='CCountry', token_path=[100], element_class='CColony')],
                evidence=[dict(source='isvalid_static', references=['assembly:fixture'], support=0)])
    constraint = RecipeConstraint.model_validate_json(json.dumps(body))
    assert constraint.model_dump(mode='json') == body
    assert constraint.alternatives == () and constraint.inference_support is None
    assert hashlib.sha256(json.dumps(constraint.model_dump(mode='json'), sort_keys=True).encode()).digest() == \
        hashlib.sha256(json.dumps(body, sort_keys=True).encode()).digest()


def independence_recipe(evidence, *, roles=('member_of', 'member_of'), declaration=True):
    current, _, _, _, base = alternative_fixture()
    proof = RecipeEvidence(source='producer_attestation', references=('producer:enumerator',))
    fields = tuple(RecipeField(name=name, storage_kind='ref', native_type='CColony',
        role=role, source='native_enumerator', evidence=(proof,)) for name, role in zip(('left', 'right'), roles))
    body = base.model_dump() | {'fields': fields, 'mutually_unconstrained': (('left', 'right', evidence),) if declaration else ()}
    return CommandRecipe.model_validate(body), current


@pytest.mark.parametrize('source', ['isvalid_static', 'producer_attestation'])
def test_independence_requires_native_static_or_producer_evidence(source):
    proof = RecipeEvidence(source=source, references=('exact-build/predicate-or-producer.asm#10',))
    recipe, _ = independence_recipe(proof)
    assert recipe.mutually_unconstrained[0] == ('left', 'right', proof)
    assert CommandRecipe.model_validate_json(recipe.model_dump_json()) == recipe


@pytest.mark.parametrize('source', ['positive_examples', 'oracle_table'])
def test_positive_examples_or_oracle_rows_cannot_assert_independence(source):
    with pytest.raises(ValueError, match='mutually unconstrained'):
        independence_recipe(RecipeEvidence(source=source, references=('not-proof-of-independence',)))


def test_role_names_and_bare_pairs_do_not_bypass_independence_evidence():
    proof = RecipeEvidence(source='producer_attestation', references=('fixture:source',))
    with pytest.raises(ValueError, match='Unrelated object fields'):
        independence_recipe(proof, roles=('unconstrained', 'unconstrained'), declaration=False)
    recipe, _ = independence_recipe(proof)
    with pytest.raises(ValueError):
        CommandRecipe.model_validate(recipe.model_dump() | {'mutually_unconstrained': (('left', 'right'),)})


def test_alternative_anchor_cannot_fake_a_required_field_to_field_relation():
    current, _, _, _, recipe = alternative_fixture()
    rule = next(f for f in recipe.fields if f.name == 'district').constraints[0]
    direct = RecipePath(anchor='$actor', hops=(RecipeHop(owner_class='CCountry', token_path=(109,), element_class='CDistrict'),))
    changed = rule.model_copy(update={'alternatives': (*rule.alternatives, direct)})
    fields = tuple(f.model_copy(update={'constraints': (changed,)}) if f.name == 'district' else f for f in recipe.fields)
    with pytest.raises(ValueError, match='Unrelated object fields'):
        CommandRecipe.model_validate(recipe.model_dump() | {'fields': fields})


def test_legacy_unevidenced_pair_is_preserved_with_an_append_only_gap(tmp_path):
    import sqlite3
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext, NativeCapabilityStore, canonical
    proof = RecipeEvidence(source='producer_attestation', references=('fixture:source',))
    recipe, current = independence_recipe(proof)
    context = NativeCapabilityContext(build_id=recipe.build, sdk_fingerprint=recipe.sdk,
        process_id=7, process_start_ticks='8', world_identity=current.identity.world,
        instance_id=current.identity.instance, country_id=0)
    path = tmp_path/'legacy.sqlite'
    NativeCapabilityStore(path, context)
    body = recipe.model_dump(mode='json') | {'mutually_unconstrained': [['left', 'right']]}
    raw = canonical(body)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    with sqlite3.connect(path) as db:
        db.execute('INSERT INTO native_command_recipes VALUES(?,?,?,?,?,?,?,?)',
            (recipe.contract_id, 1, recipe.build, recipe.sdk, recipe.command, 1, digest, raw))
    for _ in range(2):
        store = NativeCapabilityStore(path, context)
        latest = store.recipe(recipe.command)
        assert latest.version == 2 and not latest.fields
        assert 'independence_evidence_missing:left:right' in latest.unresolved
        assert 'supersedes_unevidenced_recipe_sha256:' + digest in latest.unresolved
        assert not store.contracts()
    with sqlite3.connect(path) as db:
        rows = db.execute('SELECT version,sha256,body FROM native_command_recipes ORDER BY version').fetchall()
    assert len(rows) == 2 and rows[0] == (1, digest, raw)
