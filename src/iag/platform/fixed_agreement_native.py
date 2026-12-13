"""Exact-4.6.2 optional fixed effects; no caller-supplied scripts or scopes."""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from uuid import uuid4

from .war_observation import child, fields, scalar, war_state
from .finance_462_identity import BUILD, SDK
from iag.stellaris.execution.execution_scope import session_scope

KINDS = {'energy':1, 'minerals':2, 'alloys':3, 'consumer_goods':4, 'food':5, 'rare_crystals':6}
OPS = {'grant_dispute_cb':4, 'declare_dispute_war':1, 'ceasefire':2, 'compensation':8}


def country_state(snapshot, country):
    block = snapshot.index.numeric_map('country').get(country)
    if block is None or scalar(block, 'type') != 'default':
        raise ValueError('agreement_country_absent_or_not_default')
    stocks = child(child(child(block, 'modules'), 'standard_economy_module'), 'resources')
    variables = child(block, 'variables')
    # Country variables in native saves are direct numeric keys; also accept
    # the explicit variables block in structured test fixtures.
    values = {k: Decimal(v) for k,v,b in fields(variables or block)
              if k and not b and re.fullmatch(r'-?\d+(?:\.\d+)?', v)}
    return {'stocks': {k:str(Decimal(v)) for k,v,b in fields(stocks) if k and not b},
            'variables': {k:str(v) for k,v in values.items() if k.startswith('ogas_')}}


class FixedAgreementNative:
    """`bindings` and `capture` are private, trusted application composition.

    bindings(country) returns the existing NativePlayProvider.context; it never
    creates a grant. capture() completes a normal observation save, ingests it
    into ObservationSource, and returns that WorldSnapshot. Tests can substitute
    these two boundaries; there is no alternate direct business writer.
    """
    def __init__(self, client, observations, bindings, capture):
        self.client, self.observations = client, observations
        self.bindings, self.capture = bindings, capture

    @staticmethod
    def terms_digest(terms):
        from ogas_galaxy_meeting.system.agreementExecution import ExecutionTerms
        from pydantic import TypeAdapter
        return TypeAdapter(ExecutionTerms).validate_python(terms).digest()

    def frame(self):
        catalog = self.client.describe_recovered_commands(request_id='agreement-cat-'+uuid4().hex)
        frame = self.client.session_identity(request_id='agreement-frame-'+uuid4().hex)
        guard = self.client.inspect_multiplayer_guard()
        if (catalog.build_id != BUILD or catalog.sdk_fingerprint != SDK
                or frame.get('paused') is not True or not guard.get('write_allowed')
                or guard.get('sticky_locked') is not False
                or any(type(frame.get(k)) is not int or frame[k] <= 0 for k in
                       ('process_id','world_identity','world_generation'))):
            raise PermissionError('agreement_exact_paused_single_player_required')
        return {**frame, 'instance_id': catalog.instance_id}

    def call(self, terms, frame, operation, sequence, request_id):
        actor, target = terms.actor_country_id, terms.target_country_id
        owner, peer = self.bindings(actor), self.bindings(target)
        for country, bound in ((actor, owner), (target, peer)):
            if (bound['country_id'] != country or bound['world_identity'] != frame['world_identity']
                    or bound['instance_id'] != frame['instance_id']):
                raise PermissionError('agreement_native_binding_changed')
        wire = (operation, actor, target, KINDS[terms.resource] if terms.kind == 'compensation'
                else 1 if terms.kind in {'grant_dispute_cb','declare_dispute_war'} else 0,
                terms.amount if terms.kind == 'compensation' else 0, 0, sequence, 0, 0)
        return self.client._request(request_id=request_id, action='research_session', country_id=actor,
            target_fields=('agreement_fixed_effect', str(frame['world_identity']), str(frame['instance_id']),
                          str(frame['game_date']), owner['token'], peer['token'], *(str(x) for x in wire)))

    def scopes(self, terms, frame, campaign):
        result = {}
        for country in (terms.actor_country_id, terms.target_country_id):
            bound = dict(self.bindings(country))
            # Legacy local-player contexts acquire the observed generation;
            # managed claim acknowledgement must already be explicit.
            if country == frame['country_id']:
                bound.setdefault('world_generation',frame['world_generation'])
            scope = session_scope(bound,campaign)
            identity = scope.identity
            expected_kind = 'local_player' if country == frame['country_id'] else 'managed_empire'
            if (scope.kind != expected_kind or scope.world_generation != frame['world_generation']
                    or identity.country_id != country or identity.process_id != frame['process_id']
                    or identity.world_identity != frame['world_identity']
                    or identity.instance_id != frame['instance_id'] or identity.build_id != BUILD
                    or identity.sdk_fingerprint != SDK):
                raise PermissionError('agreement_execution_scope_mismatch')
            result[str(country)] = scope.model_dump(mode='json')
        if len({s['identity']['process_start_ticks'] for s in result.values()}) != 1:
            raise PermissionError('agreement_parties_have_different_process_identity')
        return result

    @staticmethod
    def same_world(left, right):
        return all(left.get(k) == right.get(k) for k in
                   ('process_id','world_identity','world_generation','instance_id','game_date'))

    def quote(self, terms, commitment_id):
        before = self.frame()
        snapshot = self.capture()
        scopes = self.scopes(terms,before,snapshot.identity.campaign_id)
        actor = country_state(snapshot, terms.actor_country_id)
        sequence = int(Decimal(actor['variables'].get('ogas_modfx_seq', '0'))) + 1
        if sequence > 1000000:
            raise ValueError('agreement_sequence_capacity_exhausted')
        if terms.kind == 'compensation':
            response = self.call(terms, before, 7, sequence, 'agreement-quote-'+uuid4().hex)
            if response.outcome.value != 'pending':
                raise RuntimeError('agreement_quote_native_refused:'+response.detail)
            snapshot = self.capture()  # This is before the business transfer.
            actor = country_state(snapshot, terms.actor_country_id)
            values = actor['variables']
            for key, expected in {'ogas_modfx_result':0, 'ogas_agreement_quote_nonce':sequence,
                    'ogas_agreement_quote_target':terms.target_country_id,
                    'ogas_agreement_quote_kind':KINDS[terms.resource],
                    'ogas_agreement_quote_amount':terms.amount}.items():
                if Decimal(values[key]) != expected:
                    raise ValueError('agreement_script_quote_not_confirmed')
            payer, receiver, cap = (Decimal(values[k]) for k in ('ogas_agreement_payer_quoted',
                'ogas_agreement_receiver_quoted', 'ogas_agreement_cap_quoted'))
            if payer < terms.amount or receiver + terms.amount > cap:
                raise ValueError('agreement_insufficient_payer_or_receiver_capacity')
            if (Decimal(actor['stocks'].get(terms.resource, '0')) != payer
                    or Decimal(country_state(snapshot, terms.target_country_id)['stocks'].get(
                        terms.resource, '0')) != receiver):
                raise ValueError('agreement_export_and_saved_inventory_disagree')
            cost = {'resource':terms.resource, 'amount':terms.amount, 'payer_sufficient':True,
                    'receiver_capacity_sufficient':True, 'payer_before':str(payer),
                    'receiver_before':str(receiver), 'receiver_cap':str(cap)}
        else:
            cost = {'amount':0}
        current = self.frame()
        if not self.same_world(before, current):
            raise ValueError('agreement_world_changed_while_quoting')
        source = {'campaign_id':snapshot.identity.campaign_id, 'revision':self.observations.revision,
                  'save_sha256':snapshot.identity.sha256, 'game_date':self.observations.game_date,
                  'source_kind':'save', 'native_state_sha256':None, 'world_identity':current['world_identity'],
                  'runtime_instance_id':current['instance_id']}
        identifier = hashlib.sha256((commitment_id+':'+uuid4().hex).encode()).hexdigest()
        countries = snapshot.index.numeric_map('country')
        peace = None
        if terms.kind == 'ceasefire':
            wars = war_state(snapshot,terms.actor_country_id,terms.target_country_id)['wars']
            if len(wars) != 1:
                raise ValueError('agreement_peace_requires_one_matching_dispute_war')
            wid = wars[0]['war_id']
            war = snapshot.index.optional_numeric_map('war')[wid]
            sides = [[int(scalar(value,'country')) for key,value,block in fields(child(war,side))
                      if key is None and block] for side in ('attackers','defenders')]
            peace = {'war_id':wid, 'pairs':[(a,b) for a in sides[0] for b in sides[1]]}
        return {'quote_id':identifier, 'source':source, 'frame':current, 'sequence':sequence,
                'peace':peace, 'execution_scopes':scopes,
                'cost':cost, 'before':{str(cid):{terms.resource:
                    country_state(snapshot,cid)['stocks'].get(terms.resource,'0')}
                    for cid in (terms.actor_country_id,terms.target_country_id)}
                    if terms.kind == 'compensation' else {}}

    def dispatch(self, terms, offer, request_id):
        if not self.same_world(offer['frame'], self.frame()):
            raise ValueError('agreement_quote_world_or_generation_changed')
        if self.observations.snapshot.identity.sha256 != offer['source']['save_sha256']:
            raise ValueError('agreement_quote_snapshot_changed')
        if self.scopes(terms,offer['frame'],offer['source']['campaign_id']) != offer['execution_scopes']:
            raise PermissionError('agreement_execution_scope_changed_after_quote')
        reply = self.call(terms, offer['frame'], OPS[terms.kind], offer['sequence'], request_id)
        if reply.outcome.value == 'rejected':
            return {'status':'rejected', 'reason':reply.detail}
        if reply.outcome.value != 'pending':
            raise RuntimeError('agreement_native_outcome_unknown_no_retry')
        return {'status':'provisional_pending_save', 'native_request_id':request_id,
                'native_reply':reply.model_dump(mode='json'), 'save_verified':False}

    def verify(self, raw_terms, offer, request_id):
        from ogas_galaxy_meeting.system.agreementExecution import ExecutionTerms
        from pydantic import TypeAdapter
        terms = TypeAdapter(ExecutionTerms).validate_python(raw_terms)
        unknown = {'status':'uncertain', 'verified':False, 'effect_observed':False,
                   'run_id':request_id, 'automatic_retry_permitted':False}
        if not self.same_world(offer['frame'], self.frame()):
            return {**unknown, 'reason':'agreement_confirmation_world_changed'}
        snapshot = self.capture()
        if (not self.same_world(offer['frame'], self.frame())
                or snapshot.identity.campaign_id != offer['source']['campaign_id']):
            return {**unknown, 'reason':'agreement_confirmation_changed_during_capture'}
        actor = country_state(snapshot,terms.actor_country_id)
        values = actor['variables']
        expected = {'ogas_modfx_seq':offer['sequence'], 'ogas_modfx_result':0,
                    'ogas_modfx_request_actor':terms.actor_country_id,
                    'ogas_modfx_request_target':terms.target_country_id,
                    'ogas_modfx_op':OPS[terms.kind]}
        if any(Decimal(values.get(k,'-1')) != v for k,v in expected.items()):
            return {**unknown, 'reason':'agreement_effect_sequence_or_parties_unconfirmed'}
        observed = False
        if terms.kind == 'compensation':
            if (Decimal(values.get('ogas_modfx_request_kind','-1')) != KINDS[terms.resource]
                    or Decimal(values.get('ogas_modfx_request_amount','-1')) != terms.amount):
                return {**unknown, 'reason':'agreement_saved_resource_or_amount_mismatch'}
            observed = True
            for country, delta in ((terms.actor_country_id,-terms.amount),
                                   (terms.target_country_id,terms.amount)):
                before = Decimal(offer['before'][str(country)][terms.resource])
                after = Decimal(country_state(snapshot,country)['stocks'].get(terms.resource,'0'))
                if after-before != delta:
                    observed = False
        else:
            state = war_state(snapshot,terms.actor_country_id,terms.target_country_id)
            if terms.kind == 'grant_dispute_cb':
                observed = any(int(cb.get('days_left',0)) == 360 for cb in state['casus_belli'])
            elif terms.kind == 'declare_dispute_war':
                observed = len(state['wars']) == 1
            elif terms.kind == 'ceasefire':
                peace = offer['peace']
                war = snapshot.index.optional_numeric_map('war').get(peace['war_id'])
                observed = not war or not (child(war,'attackers') or child(war,'defenders'))
                truces = snapshot.index.optional_numeric_map('truce')
                countries = snapshot.index.numeric_map('country')
                for actor,target in peace['pairs']:
                    for owner,other in ((actor,target),(target,actor)):
                        relations = child(countries[owner],'relations_manager')
                        links = [scalar(value,'truce') for key,value,block in fields(relations)
                            if key == 'relation' and block and scalar(value,'country') == str(other)]
                        if not any(link and scalar(truces.get(int(link),''),'truce_type') == 'war'
                                   for link in links):
                            observed = False
        if not observed:
            return {**unknown, 'reason':'agreement_saved_effect_mismatch'}
        return {'status':'confirmed_by_save', 'verified':True, 'effect_observed':True,
                'run_id':request_id, 'save_sha256':snapshot.identity.sha256,
                'before_save_sha256':offer['source']['save_sha256'], 'quote_id':offer['quote_id']}
