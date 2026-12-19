"""Remaining fleet-manager offline slices using own engine value producers."""
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import (
    anonymous_sections, integer_scalar, integer_values, optional_section,
)
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .save_reconciliation import _evidence
from .fleet_manager_t378_state import state, quotas, composition, identity_digest
from .fleet_manager_t378_actions import _actor
from .fleet_composition_t378_targets import TARGET_MODELS
from .fleet_composition_t378_profile import PLATFORM_SHIP_CLASS

COMMANDS = {
    'add_fleet_template_ship':'add_design_to_fleet_template_command',
    'remove_fleet_template_ship':'remove_design_from_fleet_template_command',
    'retrofit_template_design':'retrofit_design_from_fleet_template',
    'split_fleet_template':'split_fleet_template_command',
    'upgrade_defense_platforms':'defensive_platforms_upgrade_design',
}
BASIS_SCHEMA='ogas.fleet_composition_basis.t378.v1'

def target_for(action,target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode='json')

def _template_id(target):
    # Quantity intents use fleet_template_id; Native calls it fleet_template.
    return target['fleet_template_id'] if 'fleet_template_id' in target else target['template_id']

def measure(owner,index):
    result=state(index,owner)
    if result is None:
        return None
    raw=index.optional_numeric_map('country')[owner]
    catalog=optional_section(raw,'ship_design_collection')
    design_ids=integer_values(catalog,'ship_design')
    designs=index.optional_numeric_map('ship_design')
    result['design_stages']={str(i):len(anonymous_sections(optional_section(designs.get(i) or '', 'growth_stages')))
                             for i in design_ids if designs.get(i) is not None}
    result['platforms']={str(ship):{'starbase_id':f['orbit_starbase_id'],'fleet_id':int(fleet_id)}
                         for fleet_id,f in result['fleets'].items()
                         if f['ship_class']==PLATFORM_SHIP_CLASS and
                         str(f['orbit_starbase_id']) in result['starbases']
                         for ship in f['ships'] if result['ship_memberships'].get(str(ship))==[int(fleet_id)]}
    result['platform_upgrade_items']=platform_upgrade_items(owner,index)
    result['seen_construction_item_hashes']=sorted(identity_digest('construction_item',i) for i in index.construction_items())
    return result

def platform_upgrade_items(owner,index):
    """The declared item only: owned upgrade item, exact orbitable/ship/design."""
    rows={}
    queues=index.construction_queues()
    for identity,block in index.construction_items().items():
        if block is None or integer_scalar(block,'paying_country')!=owner:
            continue
        child=optional_section(block,'buildable_ship_upgrade')
        if not child:
            continue
        queue_id=integer_scalar(block,'queue')
        queue=queues.get(queue_id)
        if queue is None or integer_scalar(queue,'owner')!=owner or identity not in integer_values(queue,'items'):
            continue
        rows[str(identity)]={'ship_id':integer_scalar(child,'ship'),
                             'design_id':integer_scalar(child,'ship_design'),
                             'starbase_id':integer_scalar(optional_section(child,'orbitable'),'starbase')}
    return rows

def _has_design(observed,design,stage):
    return 0 <= stage < observed['design_stages'].get(str(design),0)

def eligible(action,target,observed):
    if observed is None:
        return False
    if action=='upgrade_defense_platforms':
        return str(target['starbase_id']) in observed['starbases']
    template=observed['templates'].get(str(_template_id(target)))
    counts=quotas(template) if template is not None else None
    if counts is None:
        return False
    if action=='split_fleet_template':
        return bool(surplus(observed,_template_id(target)))
    if action=='retrofit_template_design':
        # The selected owned template can still refer to an obsolete design
        # retired from the country's current design catalog. Its exact row
        # identifies the source; the destination must be in the current catalog.
        return (counts.get((target['from_design_id'],target['from_growth_stage']),0)>0
                and _has_design(observed,target['to_design_id'],target['to_growth_stage']))
    if action=='remove_fleet_template_ship':
        return counts.get((target['design_id'],target['growth_stage']),0)>=target['count']
    if not _has_design(observed,target['design_id'],target['growth_stage']):
        return False
    return action=='add_fleet_template_ship'

def surplus(observed,template_id):
    template=observed['templates'].get(str(template_id))
    if template is None:
        return None
    fleet=observed['fleets'].get(str(template['fleet_id']))
    requested=quotas(template)
    actual=composition(fleet) if fleet else None
    if requested is None or actual is None:
        return None
    # Native split iterates template rows and moves only matching excess ships.
    return {key:actual.get(key,0)-count for key,count in requested.items()
            if actual.get(key,0)>count}

def candidates(action,saved,*,limit=16,target=None,lots=1,definition_key=None,where=None,resource_key=None):
    if action not in COMMANDS or type(limit) is not int or not 1<=limit<=SCAN_ROW_CAP or lots!=1:
        raise ValueError('fleet_composition_candidate_request_unsupported')
    if definition_key is not None or resource_key is not None:
        raise ValueError('fleet_composition_candidate_filter_unsupported')
    selected=target_for(action,target) if target is not None else None
    where=validate_where(SimpleNamespace(target_model=TARGET_MODELS[action]),where)
    rows=[]
    if saved.same_version:
        _actor(saved,saved.actor)
        observed=measure(saved.actor,saved.snapshot.index)
        probes=[selected] if selected is not None else []
        if observed is not None and selected is None:
            if action=='split_fleet_template':
                probes=[{'template_id':int(i)} for i in observed['templates']]
            elif action=='upgrade_defense_platforms':
                probes=[{'starbase_id':int(i)} for i in observed['starbases']]
            elif action=='remove_fleet_template_ship':
                probes=[target_for(action,{'fleet_template_id':int(i),'design_id':r['design_id'],
                                          'growth_stage':r['growth_stage'],'count':1})
                        for i,t in observed['templates'].items() for r in t['designs']
                        if type(r['count']) is int and r['count']>0]
        for probe in probes:
            if matches_where(probe,where) and eligible(action,probe,observed):
                rows.append({'parameters':probe,'evidence':{'source':'actor_owned_save_fleet_composition',
                    'one_time_cost_status':'unknown',
                    'cost_unknown_reason':'current_native_quote_required'}})
            if len(rows)>limit:break
    return {'schema':'saved_department_candidates.v1','action_type':action,
            'status':'observed' if saved.same_version else 'rules_version_mismatch',
            'snapshot_id':saved.visible['snapshot_id'],'game_date':saved.visible['game_date'],
            'authority':'saved_candidate_requires_current_native_validation',
            'candidates':rows[:limit],'truncated':len(rows)>limit,'already_in_effect':[]}

def bindings(action,target,owner,index,catalog=None):
    t=target_for(action,target)
    if not eligible(action,t,measure(owner,index)):
        raise ValueError('fleet_composition_target_not_owned_or_unobserved')
    def value(field,kind,number,cls=''):
        return NativeProbeBinding(field=field,storage_kind=kind,reference_type=cls,value=number)
    if action=='upgrade_defense_platforms':
        return (value('country','ref',owner,'CCountry'),value('starbase','ref',t['starbase_id'],'CStarbase'))
    result=[value('fleet_template','ref',_template_id(t),'CFleetTemplate')]
    if action=='split_fleet_template':
        return (value('country','ref',owner,'CCountry'),*result)
    if action=='add_fleet_template_ship':
        result.append(value('country','ref',owner,'CCountry'))
    result.append(value('is_human_request','bool',1))
    if action=='retrofit_template_design':
        for prefix,field in (('from_','from_design'),('to_','to_design')):
            result.extend((value(field+'.design','ref',t[prefix+'design_id'],'CShipDesign'),
                           value(field+'.growth_stage','u32',t[prefix+'growth_stage'])))
    else:
        result.extend((value('ship_design.design','ref',t['design_id'],'CShipDesign'),
                       value('ship_design.growth_stage','u32',t['growth_stage']),
                       value('token_0xc','i32',t['count'])))
    return tuple(result)

def parameters(action):
    # Only the quota contract adds an optional stage. Retrofit keeps its
    # existing explicit source/destination stages in the ordered tool API.
    return tuple(NativeRuntimeParameter(name=name,description='Exact fleet composition '+name,
                 type='uint32',required=not (action in {'add_fleet_template_ship','remove_fleet_template_ship'}
                                           and name=='growth_stage'),minimum=1 if name=='count' else 0,
                 maximum=0x7FFFFFFF if name=='count' or name.endswith('growth_stage') else 0xFFFFFFFE)
                 for name in TARGET_MODELS[action].model_fields)

def basis(action,target,owner,saved,**proof):
    t=target_for(action,target);_actor(saved,owner)
    before=measure(owner,saved.snapshot.index)
    if not eligible(action,t,before):
        raise ValueError('fleet_composition_target_not_owned_or_unobserved')
    return {**proof,'schema':BASIS_SCHEMA,'action_type':action,'owner':owner,'target':t,'before':before,
            'snapshot_id':saved.visible['snapshot_id'],'game_date':saved.visible['game_date']}

def split_effect(target,before,after):
    template_id=_template_id(target)
    excess=surplus(before,template_id)
    template=before['templates'][str(template_id)]
    source_id=template['fleet_id']
    source=after['fleets'].get(str(source_id))
    if not excess or source is None:
        return None
    requested=quotas(template)
    actual_after=composition(source)
    if actual_after is None:
        return None
    original=before['fleets'][str(source_id)]
    for key,amount in excess.items():
        if actual_after.get(key,0)!=requested[key]:
            return None
        moved=0
        for ship_id,row in original['ships'].items():
            if (row['design_id'],row['growth_stage'])!=key:
                continue
            memberships=after['ship_memberships'].get(ship_id,())
            if memberships==[source_id]:
                continue
            if len(memberships)!=1 or identity_digest('fleet',memberships[0]) in before['seen_fleet_id_hashes']:
                return None
            moved+=1
        if moved!=amount:
            return None
    return True

def transition(action,target,before,after):
    if after is None:
        return None
    if action=='split_fleet_template':
        return split_effect(target,before,after)
    if action=='upgrade_defense_platforms':
        target_starbase=target['starbase_id']
        for identity,item in after['platform_upgrade_items'].items():
            old=before['platforms'].get(str(item['ship_id']))
            if (identity_digest('construction_item',int(identity)) not in before['seen_construction_item_hashes'] and old is not None
                    and old['starbase_id']==target_starbase and item['starbase_id']==target_starbase
                    and item['design_id'] is not None):
                return True
        return None
    template_id=str(_template_id(target))
    old=before['templates'][template_id]
    new=after['templates'].get(template_id)
    old_counts,new_counts=quotas(old),quotas(new) if new else None
    if old_counts is None or new_counts is None:
        return None
    if action=='retrofit_template_design':
        source=(target['from_design_id'],target['from_growth_stage'])
        destination=(target['to_design_id'],target['to_growth_stage'])
        return (new_counts.get(source,0)==0 and
                new_counts.get(destination,0)==old_counts[source]+old_counts.get(destination,0))
    key=(target['design_id'],target['growth_stage'])
    delta=target['count']*(1 if action=='add_fleet_template_ship' else -1)
    return new_counts.get(key,0)==old_counts.get(key,0)+delta

def read_effect(action,target,owner,save,posted):
    t=target_for(action,target);p=posted.get('department_effect_basis') or {}
    before=p.get('before')
    post_date,save_date=game_date_parts(posted['game_date']),game_date_parts(save['date'])
    valid=(p.get('schema')==BASIS_SCHEMA and p.get('action_type')==action and p.get('target')==t
           and p.get('owner')==owner and p.get('snapshot_id') and p.get('game_date')==posted['game_date']
           and post_date and save_date and save_date>=post_date)
    after=measure(owner,save.get("index") or WorldStateIndex(save["gamestate"])) if valid else None
    matched=transition(action,t,before,after) if valid and eligible(action,t,before) else None
    verified=True if matched is True else None
    return _evidence(save,posted,t,{'before':before,'after':after},verified,
        'declared_fleet_composition_effect_observed' if verified else 'fleet_composition_effect_unconfirmed')
