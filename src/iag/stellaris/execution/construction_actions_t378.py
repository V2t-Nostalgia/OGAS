"""T378 construction family: owned candidates, exact bindings and save effects.

Saved candidates never grant permission or establish Native validity. Refunds
are independent of upfront cost; an unavailable refund stays unknown.
"""
from __future__ import annotations
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import owned_colony_planet, owned_queue_items, marked_killed, saved_stockpile
from iag.stellaris.state.fleet_profiles import integer_scalar, integer_values, optional_section, quoted_value, direct_bare_scalar
from iag.stellaris.state.state_index import WorldStateIndex
from .construction_targets_t378 import target_models, target_data, COMMANDS, PRIORITY_COMMANDS, descriptor_rows
from .native_runtime import NativeProbeBinding
from .candidate_filters import SCAN_ROW_CAP, ENUMERATION_BUDGET, validate_where

def command_for(action, target):
    data=target_data(action,target)
    return PRIORITY_COMMANDS[data['priority']] if action=='reorder_construction' else COMMANDS[action]

def parameters(action):
    from .native_runtime import NativeRuntimeParameter
    result=[]
    for name,schema in target_models()[action].model_json_schema()['properties'].items():
        if schema['type']=='string':
            details={'type':'string','maximum_length':schema.get('maxLength',max(map(len,schema.get('enum',['']))))}
        elif schema['type']=='boolean':details={'type':'boolean'}
        else:details={'type':'uint32','minimum':schema.get('minimum',0),
                      'maximum':schema.get('maximum',schema.get('exclusiveMaximum',0x100000000)-1)}
        result.append(NativeRuntimeParameter(name=name,description=name,required=True,**details))
    return tuple(result)

def owned_buildings(index,owner):
    from .building_removal_actions import owned_buildings as read
    return read(index,owner)

def _building(index, owner, target):
    found=next((row for colony,row in owned_buildings(index,owner)
                if colony==target['colony_id'] and row['object_id']==target['building_object_id']),None)
    if found is None:return None
    raw=index.optional_numeric_map('buildings')[target['building_object_id']]
    disabled=direct_bare_scalar(raw,'disabled')
    # The save omits the default false disabled flag; an explicit unknown
    # token is not silently interpreted as a boolean.
    enabled=True if disabled is None or disabled=='no' else False if disabled=='yes' else None
    return {**found,'enabled':enabled}

def _district(index,owner,target):
    if owned_colony_planet(index,owner,target['colony_id']) is None:return None
    colony=index.numeric_map('colony')[target['colony_id']]
    rows=index.numeric_map('districts');levels=[];ids=[]
    for ref in integer_values(colony,'districts'):
        raw=rows.get(ref)
        if raw and not marked_killed(raw) and quoted_value(raw,'type')==target['district_type']:
            level=integer_scalar(raw,'level')
            if level is None:return None
            levels.append(level);ids.append(ref)
    return {'district_type':target['district_type'],'level':sum(levels),'district_ids':ids}

def _queue(index,owner,target):
    queue=target['queue_id'];item=target['queue_item_id']
    rows=owned_queue_items(index,owner,queue)
    if rows is None:return None
    selected=next((row for row in rows if row['item_id']==item),None)
    ids=integer_values(index.construction_queues()[queue],'items')
    raw=index.construction_items().get(item)
    if selected is None or not raw or marked_killed(raw):return None
    return {'item':selected,'order':ids,'ordinal':ids.index(item),'raw_item':raw}

def _starbase(index,owner,starbase):
    if index.starbase_identities().get(starbase,{}).get('owner_country_id')!=owner:return None
    raw=index.starbases().get(starbase)
    if not raw or marked_killed(raw):return None
    def slots(key):
        return {int(k):v for k,v in parse_clausewitz(optional_section(raw,key)) if k.isdecimal() and isinstance(v,str)}
    return {'level':quoted_value(raw,'level'),'modules':slots('modules'),'buildings':slots('buildings')}

def state(action,target,owner,index):
    if action in {'cancel_construction','reorder_construction'}:return _queue(index,owner,target)
    if action=='demolish_district':return _district(index,owner,target)
    if action in {'toggle_building_enabled','downgrade_building','replace_building'}:return _building(index,owner,target)
    base=_starbase(index,owner,target['starbase_id'])
    if base is not None and action=='dismantle_starbase_component':
        return {**base,'component':base[target['component_type']+'s'].get(target['slot_index'])}
    return base

def _definitions(saved,family):
    rules=getattr(getattr(saved,'rules',None),'index',None)
    return list(rules.effective_roots(family)) if rules is not None else []

def _predecessors(saved,family,key):
    from iag.rules.saved_department_actions import members
    return sorted({node.key for _,node in _definitions(saved,family)
                   if key in members(node,'upgrades') or node.scalar('upgrade_to')==key
                   or family=='starbase_levels' and node.scalar('next_level')==key})

def _downgrade_types(saved, family, key):
    lower = set(_predecessors(saved, family, key))
    if family == 'starbase_levels':
        # A starbase downgrade can remove several levels. The target has no
        # requested tier: accept only an ancestor in its actual rule chain.
        pending = list(lower)
        while pending:
            for predecessor in _predecessors(saved, family, pending.pop()):
                if predecessor != key and predecessor not in lower:
                    lower.add(predecessor)
                    pending.append(predecessor)
    return sorted(lower - {key})

def candidates(action,saved,*,limit=16,target=None,lots=1,where=None,definition_key=None,resource_key=None,**query):
    if action not in target_models() or type(limit) is not int or not 1<=limit<=SCAN_ROW_CAP or type(lots) is not int or lots!=1:
        raise ValueError('Unsupported construction query')
    if resource_key is not None:raise ValueError('Construction state edits have no saved resource-production selector')
    wanted=target_data(action,target) if target is not None else None
    from types import SimpleNamespace
    where=validate_where(SimpleNamespace(target_model=target_models()[action]),where) or {}
    rows=[];scanned=0;truncated=False
    def add(selected):
        nonlocal scanned,truncated
        if wanted is not None and selected!=wanted:return
        if any(selected.get(k)!=v for k,v in where.items()):return
        if definition_key is not None and definition_key not in [selected.get(k) for k in ('district_type','building_type','target_building_type','target_level')]:return
        if scanned>=ENUMERATION_BUDGET:
            truncated=True
            return
        scanned+=1
        if len(rows)>=limit:truncated=True;return
        current=state(action,selected,saved.actor,saved.snapshot.index)
        if current is not None:rows.append({'parameters':selected,'evidence':{'ownership':'current_saved_actor_object_links','before':current,'price':None,'refund_status':'unknown' if action=='cancel_construction' else 'not_quoted'}})
    if saved.same_version:
        index=saved.snapshot.index;owner=saved.actor
        if wanted is not None:
            current=state(action,wanted,owner,index)
            if current is not None and _applicable(action,wanted,current):add(wanted)
        elif action in {'cancel_construction','reorder_construction'}:
            for q in index.construction_queues():
                for row in owned_queue_items(index,owner,q) or []:
                    selected={'queue_id':q,'queue_item_id':row['item_id']}
                    for p in (PRIORITY_COMMANDS if action=='reorder_construction' else [None]):
                        t={**selected,**({'priority':p} if p else {})}
                        current=state(action,t,owner,index)
                        if current is not None and _applicable(action,t,current):add(t)
        elif action=='demolish_district':
            for colony,raw in index.numeric_map('colony').items():
                if owned_colony_planet(index,owner,colony) is None:continue
                keys={quoted_value(index.numeric_map('districts').get(ref,''),'type') for ref in integer_values(raw,'districts')}
                for key in sorted(keys-{None}):
                    t={'colony_id':colony,'district_type':key};current=state(action,t,owner,index)
                    if current and current['level']>0:add(t)
        elif action in {'toggle_building_enabled','downgrade_building','replace_building'}:
            for colony,building in owned_buildings(index,owner):
                t={'colony_id':colony,'building_object_id':building['object_id']}
                if action=='toggle_building_enabled':
                    current=_building(index,owner,t)
                    if current['enabled'] is not None:add({**t,'enabled':not current['enabled']})
                elif action=='downgrade_building':
                    add(t)
                else:
                    for _,node in _definitions(saved,'buildings'):
                        if node.key!=building['type']:add({**t,'building_type':node.key})
        else:
            for ref in index.starbases():
                base=_starbase(index,owner,ref)
                if base is None:continue
                t={'starbase_id':ref}
                if action=='dismantle_starbase':add(t)
                elif action=='downgrade_starbase':
                    add(t)
                else:
                    for kind in ('module','building'):
                        for slot,key in base[kind+'s'].items():
                            if key and key!='none':add({**t,'component_type':kind,'slot_index':slot})
    return {'schema':'saved_department_candidates.v1','action_type':action,'status':'observed' if saved.same_version else 'rules_version_mismatch',
            'snapshot_id':saved.visible['snapshot_id'],'game_date':saved.visible['game_date'],
            'authority':'saved_candidate_requires_current_native_validation','candidates':rows,
            'truncated':truncated,'scan_rows':scanned,'scan_truncated':truncated}

def _applicable(action,target,current):
    if action=='toggle_building_enabled':return current['enabled'] is not None and current['enabled']!=target['enabled']
    if action=='demolish_district':return current['level']>0
    if action=='reorder_construction':
        return current['ordinal']>0 if target['priority'].startswith('raise') else current['ordinal']<len(current['order'])-1
    if action=='dismantle_starbase_component':return current['component'] not in (None,'none')
    if action=='replace_building':return current['type']!=target['building_type']
    return True

def bindings(action,target,owner,index,catalog=None):
    t=target_data(action,target);current=state(action,t,owner,index)
    if current is None or not _applicable(action,t,current):raise ValueError('Exact owned construction target is unavailable or already in desired state')
    def ref(field,kind,value):return NativeProbeBinding(field=field,storage_kind='ref',reference_type=kind,value=value)
    def definition(field,key):return NativeProbeBinding(field=field,storage_kind='definition_pointer',reference_type='',value=0,text_value=key)
    if action in {'cancel_construction','reorder_construction'}:
        return (ref('country','CCountry',owner),ref('item','CConstructionQueueItem',t['queue_item_id']))
    if action=='demolish_district':return (ref('colony','CColony',t['colony_id']),definition('district',t['district_type']))
    if action in {'toggle_building_enabled','downgrade_building'}:
        actor='country' if action=='toggle_building_enabled' else 'building_owner'
        return (ref('colony','CColony',t['colony_id']),ref('building','CBuilding',t['building_object_id']),ref(actor,'CCountry',owner))
    if action in {'dismantle_starbase','downgrade_starbase'}:
        return (ref('starbase','CStarbase',t['starbase_id']),ref('actor','CCountry',owner))
    if action=='dismantle_starbase_component':
        from .construction_bindings_profile_t378 import BUILD_ID, COMPONENT_TYPES
        if catalog is None or catalog.build_id!=BUILD_ID:
            raise ValueError('Current PE construction component enum requires its matching catalog')
        return (ref('starbase','CStarbase',t['starbase_id']),NativeProbeBinding(field='type',storage_kind='i32',reference_type='',value=COMPONENT_TYPES[t['component_type']]),NativeProbeBinding(field='slot',storage_kind='i32',reference_type='',value=t['slot_index']))
    from iag.stellaris.state.department_action_facts import owned_colony_construction_queue
    queue=owned_colony_construction_queue(index,owner,t['colony_id'])
    if queue is None:raise ValueError('Owned colony queue is unavailable')
    selector=f"building_replace.{t['colony_id']}.{current['zone_id']}.{t['building_object_id']}.{t['building_type']}"
    return (ref('country','CCountry',owner),ref('queue','CConstructionQueue',queue),NativeProbeBinding(field='buildable',storage_kind='buildable_producer',reference_type='CBuildable',value=0,text_value=selector))

def basis(action,target,owner,saved,**proof):
    t=target_data(action,target)
    before=state(action,t,owner,saved.snapshot.index)
    result={'schema':'ogas.construction_effect_basis.t378.v1','action':action,'owner':owner,'target':t,
            'before':before,'resources_before':_resources(saved.snapshot.index,owner),
            'save_sha256':proof.get('save_sha256',saved.visible['snapshot_id'])}
    if before and action in {'downgrade_building','downgrade_starbase'}:
        lower=_downgrade_types(saved,'buildings' if action=='downgrade_building' else 'starbase_levels',
                            before['type'] if action=='downgrade_building' else before['level'])
        result['declared_downgrade_type']=lower[0] if len(lower)==1 else None
        result['declared_downgrade_types']=lower
    return result

def _resources(index,owner):
    stockpile=saved_stockpile(index.numeric_map('country').get(owner,''))
    return None if stockpile is None else {key:str(amount) for key,amount in stockpile.items()}

def read_effect(action,target,owner,save,posted):
    from .save_reconciliation import _evidence
    t=target_data(action,target);proof=posted.get('department_effect_basis') or {};before=proof.get('before')
    index=save.get("index") or WorldStateIndex(save["gamestate"]);after=state(action,t,owner,index);verified=None
    dates=game_date_parts(posted['game_date']),game_date_parts(save['date'])
    valid=before is not None and proof.get('schema')=='ogas.construction_effect_basis.t378.v1' and proof.get('action')==action and proof.get('owner')==owner and proof.get('target')==t and all(dates) and dates[1]>=dates[0]
    if valid:
        if action=='cancel_construction':
            q=index.construction_queues().get(t['queue_id'])
            if q and integer_scalar(q,'owner')==owner and t['queue_item_id'] not in integer_values(q,'items'):
                verified=True
        elif action=='reorder_construction' and after:
            # Only the selected item's relation to its pre-action neighbour or
            # queue endpoint is declared; unrelated items may finish meanwhile.
            p=t['priority'];order=after['order'];old=before['order'];pos=before['ordinal']
            if p=='raise_max':verified=True if order[0]==t['queue_item_id'] else None
            elif p=='lower_max':verified=True if order[-1]==t['queue_item_id'] else None
            else:
                neighbour=old[pos-1] if p=='raise_once' else old[pos+1]
                if neighbour in order:
                    good=order.index(t['queue_item_id'])<order.index(neighbour) if p=='raise_once' else order.index(t['queue_item_id'])>order.index(neighbour)
                    verified=True if good else None
        elif action=='toggle_building_enabled' and after:verified=True if after['enabled']==t['enabled'] and before['enabled']!=t['enabled'] else None
        elif action=='demolish_district' and after:verified=True if after['level']==before['level']-1 else None
        elif action=='dismantle_starbase':
            raw=index.starbases().get(t['starbase_id']);verified=True if not raw or marked_killed(raw) else None
        elif action=='downgrade_starbase' and after:
            lower=proof.get('declared_downgrade_types', [proof.get('declared_downgrade_type')])
            verified=True if after['level'] in lower and before['level']!=after['level'] else None
        elif action=='dismantle_starbase_component' and after:verified=True if after['component'] in (None,'none') and before['component'] not in (None,'none') else None
        elif action in {'downgrade_building','replace_building'}:
            wanted=proof.get('declared_downgrade_types', [proof.get('declared_downgrade_type')]) if action=='downgrade_building' else [t['building_type']]
            # Building replacement may allocate a new object in the same saved
            # zone/position; preserve the source object and its exact location.
            for colony,row in owned_buildings(index,owner):
                if colony==t['colony_id'] and row['zone_id']==before['zone_id'] and row['position']==before['position'] and row['type'] in wanted and before['type']!=row['type']:
                    after=row;verified=True;break
    return _evidence(save,posted,t,{'before':before,'after':after,
        'resources_before':proof.get('resources_before'),'resources_after':_resources(index,owner)},
        verified,'declared_construction_effect_present' if verified else 'construction_effect_unconfirmed')

def quote_data(validation,*,action):
    fixed=validation.native_cost
    result={'price_native_fixed':fixed,'price':None if fixed is None else {k:v/100000 for k,v in fixed.items()},
            'price_scale':100000,'price_status':'unknown' if fixed is None else validation.native_cost_source,
            'price_source':{'kind':validation.native_cost_source,'exact_build':validation.build_id,'static_proof_sha256':validation.native_cost_proof_sha256}}
    if action=='cancel_construction':
        cost_state=validation.native_cost_state or {}
        refund=cost_state.get('refund_native_fixed') if cost_state.get('schema')=='ogas.construction_quote.t378.v1' else None
        result.update(refund_native_fixed=refund,refund=None if refund is None else {k:v/100000 for k,v in refund.items()},
                      refund_scale=100000,refund_status='unknown' if refund is None else 'current_engine')
    return result
