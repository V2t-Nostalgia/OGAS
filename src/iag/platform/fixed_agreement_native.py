"""Accepted bilateral terms mapped to the local player's synchronized commands."""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from uuid import uuid4

from .war_observation import child, fields, scalar, war_state
from .finance_462_identity import BUILD, SDK
from iag.applications.native_discovery import query_native_actions
from iag.stellaris.execution.live_world_reader import LiveWorldSnapshot

OPS = {'declare_dispute_war': 'declare_war', 'ceasefire': 'offer_status_quo_peace',
       'compensation': 'offer_trade_deal', 'grant_dispute_cb': 'grant_dispute_cb'}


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
    def __init__(self, client, observations, bindings, capture, play):
        self.client, self.observations = client, observations
        self.bindings, self.capture, self.play = bindings, capture, play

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
                or not guard['write_allowed'] or guard['sticky_locked']
                or any(type(frame.get(k)) is not int or frame[k] <= 0 for k in
                       ('process_id','world_identity','world_generation'))):
            raise PermissionError('agreement_session_unavailable')
        return {**frame, 'instance_id': catalog.instance_id}

    @staticmethod
    def same_world(left, right):
        return all(left.get(k) == right.get(k) for k in
                   ('process_id','world_identity','world_generation','instance_id'))

    def quote(self, terms, commitment_id):
        current = self.frame()
        actor, other = terms.actor_country_id, terms.target_country_id
        if actor != current['country_id']:
            raise PermissionError('agreement_requires_local_actor')
        snapshot = self.capture()
        target = {'target_country_id': other}
        cost = {'amount': 0}
        if terms.kind == 'compensation':
            target.update(resource=terms.resource, amount=terms.amount, years=0)
            cost = {'resource': terms.resource, 'amount': terms.amount}
        elif terms.kind == 'declare_dispute_war':
            target['war_goal_type_key'] = terms.war_goal_id
        peace = None
        if terms.kind == 'ceasefire':
            wars = war_state(snapshot, actor, other)['wars']
            if len(wars) != 1:
                raise ValueError('agreement_peace_requires_one_matching_dispute_war')
            target['war_id'] = wars[0]['war_id']
            # A subject can be the primary defender while its overlord negotiates peace.
            war = snapshot.index.numeric_map('war')[target['war_id']]
            target['target_country_id'] = int(scalar(child(war, 'attacker_war_goal'), 'target'))
            peace = target['war_id']
        action = OPS[terms.kind]
        instance = None
        if terms.kind != 'grant_dispute_cb':
            result = query_native_actions(self.play(actor, action), action_type=action,
                                          target=target, limit=1, allow_pause=False)
            if not result['instances']:
                raise ValueError(result.get('reason') or result['status'])
            instance = result['instances'][0]['instance_id']
        elif war_state(snapshot, actor, other)['casus_belli']:
            raise ValueError('agreement_dispute_cb_already_active')
        # Discovery can refresh the shared observation used by the Broker.
        snapshot = self.observations.snapshot
        live = isinstance(snapshot, LiveWorldSnapshot)
        source = {'campaign_id': snapshot.identity.campaign_id, 'revision': self.observations.revision,
                  'game_date': self.observations.game_date, 'world_identity': current['world_identity'],
                  'runtime_instance_id': current['instance_id'], 'source_kind': 'native_state' if live else 'save',
                  'native_state_sha256': snapshot.identity.sha256 if live else None,
                  'save_sha256': None if live else snapshot.identity.sha256}
        identifier = hashlib.sha256((commitment_id + ':' + uuid4().hex).encode()).hexdigest()
        return {'quote_id': identifier, 'source': source, 'frame': current, 'instance_id': instance,
                'peace': peace, 'cost': cost, 'before': {str(cid): {terms.resource:
                    country_state(snapshot,cid)['stocks'].get(terms.resource,'0')}
                    for cid in (actor, other)} if terms.kind == 'compensation' else {}}

    def dispatch(self, terms, offer, request_id):
        frame = self.frame()
        if not self.same_world(offer['frame'], frame):
            raise ValueError('agreement_quote_world_or_generation_changed')
        actor, action = terms.actor_country_id, OPS[terms.kind]
        if terms.kind == 'grant_dispute_cb':
            reply = self.client._request(request_id=request_id, action='research_session', country_id=actor,
                target_fields=(action, str(frame['world_identity']), str(frame['instance_id']),
                               str(frame['game_date']), self.bindings(actor)['token'], str(terms.target_country_id)))
            if reply.outcome.value == 'rejected':
                return {'status': 'rejected', 'reason': reply.detail}
            if reply.outcome.value != 'pending':
                raise RuntimeError('agreement_native_outcome_unknown_no_retry')
        else:
            result = self.play(actor, action).execute_instance(offer['instance_id'], request_id=request_id)
            if result.outcome_tier == 'indeterminate':
                raise RuntimeError('agreement_native_outcome_unknown_no_retry')
            if result.status in {'rejected', 'failed', 'cancelled'}:
                return {'status': 'rejected', 'reason': result.summary_zh}
        return {'status': 'provisional_pending_save', 'native_request_id': request_id,
                'action': action, 'save_verified': False}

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
        observed = False
        if terms.kind == 'compensation':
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
                observed = any(int(cb.get('days_left',0)) in range(1, 361) for cb in state['casus_belli'])
            elif terms.kind == 'declare_dispute_war':
                observed = len(state['wars']) == 1
            elif terms.kind == 'ceasefire':
                war = snapshot.index.optional_numeric_map('war').get(offer['peace'])
                observed = not war or not (child(war,'attackers') or child(war,'defenders'))
                truces = snapshot.index.optional_numeric_map('truce')
                countries = snapshot.index.numeric_map('country')
                actor, other = terms.actor_country_id, terms.target_country_id
                for owner, peer in ((actor, other), (other, actor)):
                    relations = child(countries[owner], 'relations_manager')
                    links = [scalar(value,'truce') for key,value,block in fields(relations)
                             if key == 'relation' and block and scalar(value,'country') == str(peer)]
                    if not any(link and scalar(truces.get(int(link),'') or '', 'truce_type') == 'war'
                               for link in links):
                        observed = False
        if not observed:
            return {**unknown, 'reason':'agreement_saved_effect_mismatch'}
        live = isinstance(snapshot, LiveWorldSnapshot)
        return {'status': 'confirmed_by_live_read' if live else 'confirmed_by_save',
                'verified': True, 'effect_observed': True, 'run_id': request_id,
                ('native_state_sha256' if live else 'save_sha256'): snapshot.identity.sha256,
                'quote_id': offer['quote_id']}
