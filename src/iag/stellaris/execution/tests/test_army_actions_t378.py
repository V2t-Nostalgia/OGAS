"""Army offline preparation; author tests are not gameplay acceptance."""
import os
from pathlib import Path
from string import Template
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import army_actions_t378 as actions
from iag.stellaris.execution.army_targets_t378 import RecruitArmyTargetT378
from iag.stellaris.state.state_index import WorldStateIndex

TARGET = {"source_colony_id": 3221225472, "army_type": "assault_army", "species_id": 1996488705, "quantity": 1}
CANCEL = {key: value for key, value in TARGET.items() if key != "quantity"} | {"item_id": 901}


def fixture(*, items=(), owner=0, queue_owner=0, payer=0, kind="army", location=3,
            colony=3221225472, species=1996488705, army_type="assault_army", starbase=4294967295,
            queue_ref=3221225473, extra="", species_present=True):
    refs = ' '.join(str(n) for n in items)
    source_species = '1996488705' if species_present else '17'
    item_values = locals()
    entries = ' '.join(Template('''${n}={queue=${queue_ref} paying_country=${payer} progress=0 progress_needed=90
       resources={minerals=100} buildable_army={army_type="${army_type}" species=${species}
       planet=${colony} starbase=${starbase}}}''').substitute(n=n, **item_values) for n in items)
    return Template('''date="2215.01.01"
      country={0={} 7={}}
      colony={3221225472={carrier={type=planet reference=3} species_refs={${source_species}}}}
      planets={planet={3={owner=${owner} colony=3221225472 build_queue=3221225472}}}
      species_db={1996488705={name="Human"}}
      construction={queue_mgr={queues={3221225473={owner=${queue_owner} type=${kind}
        location={type=2 id=${location}} items={${refs}}}}}
        item_mgr={items={${entries}}}} ${extra}''').substitute(locals())


def saved(text):
    return SimpleNamespace(snapshot=SimpleNamespace(index=actions.BlockerSaveIndex(text)), same_version=True,
                           visible={"country_id": 0, "snapshot_id": "s1", "game_date": "2215.01.01"})


def receipt(before, after, *, action=actions.RECRUIT, target=TARGET):
    posted = {"game_date": "2215.01.01", "department_effect_basis": actions.basis(action, target, 0, saved(before))}
    save = {"name": "after.sav", "sha256": "test", "date": "2215.01.01", "gamestate": after}
    return actions.read_effect(action, target, 0, save, posted)


def test_exact_local_selector_and_queue_is_not_ordinary_build_queue():
    bindings = actions.bindings(actions.RECRUIT, TARGET, 0, actions.BlockerSaveIndex(fixture()))
    assert [(b.field, b.value) for b in bindings[:2]] == [("country", 0), ("queue", 3221225473)]
    assert bindings[2].text_value == 'army.3221225472.1996488705.3221225473.assault_army'
    assert bindings[2].storage_kind == 'buildable_producer'


@pytest.mark.parametrize("changes", [{"owner":7}, {"queue_owner":7}, {"kind":"planet"},
                                      {"location":3221225472}, {"species_present":False}])
def test_bindings_reject_foreign_wrong_queue_and_species(changes):
    with pytest.raises(ValueError):
        actions.bindings(actions.RECRUIT, TARGET, 0, actions.BlockerSaveIndex(fixture(**changes)))


@pytest.mark.parametrize("changes", [{"quantity":2}, {"quantity":True}, {"species_id":True},
                                      {"source_colony_id":4294967295}, {"army_type":"x.y"},
                                      {"recruitment_starbase_id":0}])
def test_target_contract_exact_single_local_recruitment(changes):
    with pytest.raises(ValidationError):
        RecruitArmyTargetT378.model_validate(TARGET | changes)


def test_new_exact_army_item_is_declared_effect_existing_does_not_count():
    assert receipt(fixture(items=(900,)), fixture(items=(900,)))["verified"] is None
    evidence = receipt(fixture(items=(900,)), fixture(items=(900,901)),)
    assert evidence["verified"] is True
    assert evidence["effect_stage"] == 'order_recorded'
    assert evidence["observed"]["new_item_ids"] == [901]


@pytest.mark.parametrize("changes", [{"payer":7}, {"colony":3}, {"species":6},
                                      {"army_type":"defense_army"}, {"starbase":0}, {"queue_ref":12}])
def test_wrong_declared_item_never_confirms(changes):
    assert receipt(fixture(), fixture(items=(901,), **changes))["verified"] is None


def test_unrelated_changes_do_not_affect_declared_queue_effect():
    evidence = receipt(fixture(), fixture(items=(901,), extra='market={anything=999} research={points=9000}'))
    assert evidence["verified"] is True


def test_missing_or_misbound_basis_does_not_confirm():
    save = {"name":"after.sav","sha256":"t","date":"2215.01.01","gamestate":fixture(items=(901,))}
    posted = {"game_date":"2215.01.01"}
    assert actions.read_effect(actions.RECRUIT, TARGET, 0, save, posted)["verified"] is None
    proof=actions.basis(actions.RECRUIT, TARGET, 0, saved(fixture()))
    for changed in ({"owner":7}, {"target":TARGET | {"species_id":6}}, {"before_game_date":"2214.01.01"}):
        posted['department_effect_basis'] = proof | changed
        assert actions.read_effect(actions.RECRUIT,TARGET,0,save,posted)["verified"] is None


def test_cancellation_uses_same_queue_mechanism_and_exact_item():
    index = actions.BlockerSaveIndex(fixture(items=(901,)))
    bindings = actions.bindings(actions.CANCEL, CANCEL, 0, index)
    assert [(b.field,b.value) for b in bindings] == [('country',0),('item',901)]
    assert bindings[1].reference_type == 'CConstructionQueueItem'
    assert receipt(fixture(items=(901,)),fixture(),action=actions.CANCEL,target=CANCEL)["verified"] is True
    # A same-ID changed buildable is not removal of that queue item.
    assert receipt(fixture(items=(901,)),fixture(items=(901,),army_type='defense_army'),
                   action=actions.CANCEL,target=CANCEL)["verified"] is None
    with pytest.raises(ValueError):
        actions.bindings(actions.CANCEL,CANCEL,0,actions.BlockerSaveIndex(fixture(items=(902,))))


def test_candidates_preserve_definition_provenance_and_version_scope(monkeypatch):
    monkeypatch.setattr(actions,'_definitions',lambda s: iter([('assault_army',{'file':'common/armies/test.txt','line':3})]))
    state=saved(fixture())
    result=actions.candidates(actions.RECRUIT,state,where={'army_type':'assault_army'})
    assert result['candidates'][0]['parameters'] == TARGET
    assert result['candidates'][0]['evidence']['file'] == 'common/armies/test.txt'
    assert result['candidates'][0]['evidence']['price_status'] == 'unknown'
    assert actions.candidates(actions.RECRUIT,state,where={'source_colony_id':1})['candidates']==[]
    state.same_version=False
    assert actions.candidates(actions.RECRUIT,state)['status']=='rules_version_mismatch'
    assert actions.candidates(actions.RECRUIT,state)['candidates']==[]


@pytest.fixture(scope='module', params=['t373_before_1.sav','t373_after_1.sav'])
def real_save(request):
    from iag.stellaris.execution.save_reconciliation import read_save
    requested = os.environ.get('OGAS_ARMY_REAL_SAVE')
    root = next((p for p in Path(__file__).resolve().parents if (p/'.ogas-team/neon/T-357').is_dir()), None)
    path = Path(requested) if requested else root / '.ogas-team/theaters/actions/S-11/windows-evidence/t373b15/out' / request.param if root else None
    if path is None or not path.is_file():
        pytest.skip('Set OGAS_ARMY_REAL_SAVE to retained 4.6.2 t373b15 before save')
    return read_save(path)


def test_retained_real462_owned_queue_identity_and_species(real_save):
    index=WorldStateIndex(real_save['gamestate'])
    value=actions.measure(actions.RECRUIT,TARGET,0,index)
    assert value['planet_id']==3 and value['queue_id']==3221225473
    assert value['source_species_present'] is True
    assert actions.bindings(actions.RECRUIT,TARGET,0,index)[2].text_value.endswith('.assault_army')


def test_retained_real462_actual_queued_army_joins_colony_not_planet(real_save):
    target={'source_colony_id':37,'species_id':6,'army_type':'assault_army','quantity':1}
    index=WorldStateIndex(real_save['gamestate'])
    value=actions.measure(actions.RECRUIT,target,16777219,index)
    assert value['planet_id']==247 and value['queue_id']==4236
    assert value['queue_items']==[{'item_id':301989894,'army_type':'assault_army','species_id':6,'source_colony_id':37}]
    assert actions.measure(actions.RECRUIT,target,0,index) is None


def test_retained_real462_full_effect_reader_is_not_satisfied_by_existing_item(real_save):
    target={'source_colony_id':37,'species_id':6,'army_type':'assault_army','quantity':1}
    state=saved(real_save['gamestate'])
    state.visible['game_date']=real_save['date']
    state.snapshot.index=WorldStateIndex(real_save['gamestate'])
    proof=actions.basis(actions.RECRUIT,target,16777219,state)
    posted={'game_date':real_save['date'],'department_effect_basis':proof}
    assert actions.read_effect(actions.RECRUIT,target,16777219,real_save,posted)['verified'] is None


def test_recruit_across_game_days_requires_bound_transfer_and_new_matching_order():
    basis = actions.basis(actions.RECRUIT, TARGET, 0, saved(fixture(items=(900,))))
    native = dict(country_id=0, status="post_invoked", post_invoked=True, ownership_transferred=True,
                  native_is_valid=True, game_date_before=123, game_date_after=123)
    posted = dict(game_date="2215.02.01", department_effect_basis=basis, observation_source="running_game",
                  submitted=True, correlated_post=True, native_reply={"payload": native})

    def check(data, **changes):
        state = dict(name="next", sha256="test", date="2215.03.01", index=actions.BlockerSaveIndex(data))
        return actions.read_effect(actions.RECRUIT, TARGET, 0, state, {**posted, **changes})["verified"]

    after = fixture(items=(900, 901))
    assert check(after) is True
    assert check(fixture(items=(900,))) is None
    assert check(fixture(items=(901,), payer=7)) is None
    assert check(after, observation_source="save") is None
    assert check(after, game_date="2214.12.01") is None
    assert check(after, correlated_post=False) is None
    assert check(after, department_effect_basis={**basis, "snapshot_id": None}) is None
    for change in (dict(country_id=12), dict(post_invoked=False), dict(game_date_after=124),
                   dict(ownership_transferred=False), dict(native_is_valid=False)):
        assert check(after, native_reply={"payload": {**native, **change}}) is None
