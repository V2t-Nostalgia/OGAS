"""Raw acquisition's Country cannot become an implicit object-command actor."""
from headless_frontier import validation_provenance
from iag.stellaris.execution.native_capabilities import admit_native_valid
from test_actor_registration import actor_fixture
from phase2_capabilities import register_candidate


def test_frontier_uses_qualified_actor_candidate_not_the_query_controller(tmp_path):
    store,sdk,data,snapshot=actor_fixture(tmp_path)
    cap=register_candidate(store,sdk,data,persist=False,actor_snapshot=snapshot)
    meta=sdk['commands'][0]
    row=dict(command_name=cap.command_name,class_name=cap.class_name,context_free_validator=False,
        parameters=[dict(field=b.field,storage_kind=b.storage_kind,native_type=b.reference_type,
            scalar_candidates=[],scoped_id_bindings=[]) for b in cap.bindings],
        construction_metadata=meta,routes={'native_domain':{'available':False}})
    result=dict(command_name=cap.command_name,class_name=cap.class_name,country_id=cap.actor_country_id,
        bindings=[b.model_dump(mode='json') for b in cap.bindings],status='native_valid',native_is_valid=True,
        validator_kind='native_predicate',candidate_source='constraint_plan',factory_rva=meta['factory'],
        vtable_rva=meta['vtable'],object_size=meta['size'],structure_checked=True,
        constructed_from_generated_metadata=True,parameters_populated=True,destroyed=True,
        **{k:v for k,v in store.context.model_dump(mode='json').items()
           if k in {'build_id','sdk_fingerprint','world_identity','instance_id'}})
    context=store.context.model_dump(mode='json')
    unresolved=validation_provenance(row,result,item={'admission_context':context})
    assert not unresolved['can_register']
    assert unresolved['admission']['reasons']==['candidate_bound']
    assert unresolved['needs_bound_validation']
    expected=admit_native_valid(cap,result,{'context':context,'metadata':meta}).as_dict()
    actual=validation_provenance(row,result,item={'admission_context':context,
        'admission_candidate':cap.model_dump(mode='json')})
    assert actual['admission']==expected and actual['can_register']
