"""Single-reference inequalities retain a positive domain and current witness."""
from dataclasses import replace

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot,
    CommandRecipe,
    NativeCandidateService,
    RecipeConstraint,
    RecipeEvidence,
    RecipeField,
    RecipeHop,
    RecipePath,
    candidate_domain_fingerprint,
    native_candidate_bindings,
    verify_candidate_witness,
)
from iag.stellaris.execution.native_relation_graph import NativeNode
from iag.stellaris.execution.tests.test_native_relation_graph import (
    batch,
    collection,
    field,
    graph,
    schema,
    unsigned,
)

EVIDENCE = RecipeEvidence(source='isvalid_static', references=('fixture:native-reference-comparison',))
A, B, X, Y = 0x1000001, 0x2000001, 0x3000001, 0x4000001


def fixture(*, current=A, cardinality='single', absent=False):
    evidence = schema(('CDistrict', [104], 'CColony', cardinality))
    origin = b'' if absent else (field(104, unsigned(current)) if cardinality == 'single'
                                else collection(104, [current]))
    g = graph(batch([
        ('CCountry', 0, collection(100, [A, B]), {}),
        ('CColony', A, collection(101, [X]) + field(102, unsigned(0)), {}),
        ('CColony', B, collection(101, [Y]) + field(102, unsigned(0)), {}),
        ('CDistrict', X, origin, {}),
        ('CDistrict', Y, field(104, unsigned(B)) if cardinality == 'single' else collection(104, [B]), {}),
    ]), evidence=evidence)
    countries = RecipeHop(owner_class='CCountry', token_path=(100,), element_class='CColony')
    members = RecipeHop(owner_class='CColony', token_path=(101,), element_class='CDistrict')
    backlink = RecipeHop(owner_class='CDistrict', token_path=(104,), element_class='CColony')
    recipe = CommandRecipe(command='move_member', build=g.identity.build, sdk=g.identity.sdk,
        relation_schema_sha256=g.identity.schema_sha256, version=1, fields=(
            RecipeField(name='country', native_type='CCountry', storage_kind='ref', role='actor', source='actor'),
            RecipeField(name='member', native_type='CDistrict', storage_kind='ref', role='member_of', source='relation',
                constraints=(RecipeConstraint(anchor='$actor', hops=(countries, members), evidence=(EVIDENCE,)),)),
            RecipeField(name='target', native_type='CColony', storage_kind='ref', role='member_of', source='relation',
                constraints=(RecipeConstraint(anchor='$actor', hops=(countries,), evidence=(EVIDENCE,)),
                    RecipeConstraint(anchor='member', hops=(backlink,), evidence=(EVIDENCE,), comparison='not_equal'))),
        ))
    return g, recipe


def test_relation_inequality_removes_self_without_independent_product_or_retraversal(monkeypatch):
    g, recipe = fixture()
    snapshot = CandidateSnapshot(g)
    service = NativeCandidateService(lambda _: recipe)
    first = service.candidates(recipe.command, 0, snapshot, budget=1)
    second = service.candidates(recipe.command, 0, snapshot, cursor=first.next_cursor, budget=1)
    assert second.exhausted and not first.gaps and not second.gaps
    rows = (*first.candidates, *second.candidates)
    assert {(c.values['member'].reference, c.values['target'].reference) for c in rows} == {(X, B), (Y, A)}
    # Submission verifies the recorded paths, not another domain search.
    monkeypatch.setattr(type(g), 'neighbors', lambda *args: pytest.fail('witness re-traversed relations'))
    for candidate in rows:
        assert verify_candidate_witness(candidate, recipe, snapshot)
        assert native_candidate_bindings(candidate, recipe, snapshot)
        assert candidate.witnesses['target'].paths[-1][-1].target != candidate.values['target']
    assert CommandRecipe.model_validate_json(recipe.model_dump_json()) == recipe


@pytest.mark.parametrize('mutation', ['absent', 'null', 'incomplete', 'list', 'wrong_type'])
def test_unproven_or_non_single_comparison_never_proves_inequality(mutation):
    g, recipe = fixture(absent=mutation == 'absent', current=0xffffffff if mutation == 'null' else A,
                        cardinality='list' if mutation == 'list' else 'single')
    if mutation in {'incomplete', 'wrong_type'}:
        key = NativeNode('CDistrict', X), (104,)
        changed = replace(g.members[key], **({'complete':False} if mutation == 'incomplete'
                                            else {'element_class':'CCountry'}))
        g = replace(g, members=dict(g.members) | {key:changed})
    page = NativeCandidateService(lambda _: recipe).candidates(recipe.command, 0, CandidateSnapshot(g))
    assert page.gaps and page.status != 'domain_empty'
    assert all(c.values['member'].reference != X for c in page.candidates)


def test_forged_self_target_or_comparison_path_cannot_pass_witness_check():
    g, recipe = fixture()
    snapshot = CandidateSnapshot(g)
    row = NativeCandidateService(lambda _: recipe).candidates(recipe.command, 0, snapshot).candidates[0]
    forged = replace(row, values=dict(row.values) | {'target':NativeNode('CColony', A)})
    assert not verify_candidate_witness(forged, recipe, snapshot)
    wrong = replace(row.witnesses['target'], paths=(row.witnesses['target'].paths[0], ()))
    assert not verify_candidate_witness(replace(row, witnesses=dict(row.witnesses) | {'target':wrong}), recipe, snapshot)
    assert not verify_candidate_witness(row, recipe, CandidateSnapshot(replace(g, identity=replace(g.identity, tick=13))))


def test_changed_comparison_dependency_invalidates_search_and_rechecks_full_generation():
    g, recipe = fixture()
    changed, _ = fixture(current=B)
    service = NativeCandidateService(lambda _: recipe)
    snapshot = CandidateSnapshot(g)
    page = service.candidates(recipe.command, 0, snapshot, budget=1)
    fingerprint = candidate_domain_fingerprint(recipe, 0, snapshot)
    assert fingerprint != candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(changed))
    with pytest.raises(ValueError, match='changed or is incomplete'):
        service.continuation_cursor(recipe.command, 0, CandidateSnapshot(changed), offset=1, domain_sha256=fingerprint)
    rows = service.candidates(recipe.command, 0, CandidateSnapshot(changed)).candidates
    assert {(c.values['member'].reference, c.values['target'].reference) for c in rows} == {(X, A), (Y, A)}
    assert page.candidates[0].values['target'].reference == B


@pytest.mark.parametrize('source', ['positive_examples', 'oracle_table'])
def test_negative_relation_cannot_be_inferred_from_absence_in_observed_samples(source):
    _, recipe = fixture()
    body = recipe.fields[-1].constraints[-1].model_dump()
    body['evidence'] = (RecipeEvidence(source=source, references=('sample:one',)),)
    with pytest.raises(ValueError, match='statically evidenced'):
        RecipeConstraint.model_validate(body)


def test_negative_relation_cannot_supply_a_global_complement_domain_or_ambiguous_alternative():
    _, recipe = fixture()
    last = recipe.fields[-1]
    exclusion = last.constraints[-1]
    with pytest.raises(ValueError, match='typed path'):
        CommandRecipe.model_validate(recipe.model_dump() | {'fields':(
            *recipe.fields[:-1], last.model_copy(update={'constraints':(exclusion,)}))})
    other = RecipePath(anchor='$actor', hops=last.constraints[0].hops)
    with pytest.raises(ValueError, match='single statically'):
        RecipeConstraint.model_validate(exclusion.model_dump() | {'alternatives':(other,)})
