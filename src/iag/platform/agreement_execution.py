"""Optional laboratory composition of accepted agreements and the shared Broker.

Nothing imports or enables this from a release composition root. Political
acceptance, local execution grants, a current quotation and saved effects
are distinct records. Native transport is supplied by FixedAgreementNative.
"""
from __future__ import annotations

import hashlib
from threading import RLock

from pydantic import Field

from iag.stellaris.execution.action_registry import (
    ActionRegistry, ActionRisk, ActionSpec, BackendId, BackendVerification,
    SemanticTarget, VerificationState,
)
from iag.stellaris.execution.broker import (
    BackendExecutionResult, CandidateIdentity, PreparedAction, SourceSnapshot,
)

ACTION_TYPES = {
    'compensation': 'agreement_compensation',
    'ceasefire': 'agreement_ceasefire',
    'grant_dispute_cb': 'agreement_grant_dispute_cb',
    'declare_dispute_war': 'agreement_declare_dispute_war',
}


class AgreementTarget(SemanticTarget):
    commitment_id: str = Field(min_length=1, max_length=36)
    terms_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    quote_id: str = Field(pattern=r'^[0-9a-f]{64}$')
    target_country_id: int = Field(ge=0, lt=0xFFFFFFFF)


def specifications():
    return tuple(ActionSpec(
        action_type=action, target_model=AgreementTarget,
        semantic_capability=f'stellaris.action.{action}.v1',
        risk_class=ActionRisk.IRREVERSIBLE_STATE_CHANGE,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        verification_state=VerificationState.BUILD_VALIDATION_PENDING,
        backend_verification=(BackendVerification(backend_id=BackendId.NATIVE_RUNTIME,
            verification_state=VerificationState.BUILD_VALIDATION_PENDING),),
        migration_note='T-302 optional experiment; no release/Edition qualification.',
    ) for action in ACTION_TYPES.values())


class FixedAgreementBackend:
    backend_id = BackendId.NATIVE_RUNTIME

    def __init__(self, service, native, *, enabled=False):
        self.service, self.native, self.enabled = service, native, enabled
        self.offers = {}
        self._lock = RLock()

    def capabilities(self):
        return ('ogas.experimental.fixed_agreement.v1',) if self.enabled else ()

    def supports(self, spec):
        return self.enabled and spec.action_type in ACTION_TYPES.values()

    def authorize(self, terms, expected=None):
        if not self.enabled:
            raise PermissionError('agreement_experiment_disabled')
        action = ACTION_TYPES[terms.kind]
        country = terms.actor_country_id
        if not self.service._diplomacy_participant(country):
            raise PermissionError('agreement_party_not_managed_or_player')
        allowed, reason = self.service.autonomous_domain_allowed(country, action)
        if not allowed:
            raise PermissionError(reason)
        self.service.gate.check('game_write', actor_country_id=country)
        authority = self.service.executor.authority(country, 'etc')
        if (not authority.execution_authorized or action not in authority.granted_action_types
                or ActionRisk.IRREVERSIBLE_STATE_CHANGE not in authority.allowed_risk_classes):
            raise PermissionError('agreement_party_action_not_authorized')
        revisions = {str(country): authority.permission_revision}
        if expected is not None and revisions != expected:
            raise PermissionError('agreement_permission_revision_changed')
        return revisions

    def quote(self, commitment):
        from ogas_galaxy_meeting.system.agreementExecution import ExecutionTerms
        from pydantic import TypeAdapter
        terms = TypeAdapter(ExecutionTerms).validate_python(commitment['execution'])
        with self._lock:
            revisions = self.authorize(terms)  # Before any diagnostic Native call.
            offer = self.native.quote(terms, commitment['commitment_id'])
            self.authorize(terms, revisions)
            offer.update(terms=terms.model_dump(mode='json'), revisions=revisions,
                         commitment_id=commitment['commitment_id'])
            self.offers[offer['quote_id']] = offer
            return offer

    def execute(self, action):
        from ogas_galaxy_meeting.system.agreementExecution import ExecutionTerms
        from pydantic import TypeAdapter
        with self._lock:
            try:
                offer = self.offers[action.target.quote_id]
                terms = TypeAdapter(ExecutionTerms).validate_python(offer['terms'])
                if (action.action_type != ACTION_TYPES[terms.kind]
                        or action.authority.actor_country_id != terms.actor_country_id
                        or action.target.target_country_id != terms.target_country_id
                        or action.target.commitment_id != offer['commitment_id']
                        or action.target.terms_sha256 != terms.digest()
                        or action.source_snapshot.model_dump(mode='json') != offer['source']):
                    raise ValueError('agreement_quote_binding_changed')
                self.authorize(terms, offer['revisions'])
                reply = self.native.dispatch(terms, offer, action.request_id)
            except (KeyError, ValueError, PermissionError) as error:
                # All these failures precede the transport's business call.
                # Transport/runtime errors remain indeterminate in the Broker.
                return BackendExecutionResult(backend_id=self.backend_id, status='rejected',
                    error=str(error), evidence={'outcome_tier':'rejected_before_post'})
            if reply['status'] == 'rejected':
                return BackendExecutionResult(backend_id=self.backend_id, status='rejected',
                    error=reply['reason'], evidence={'outcome_tier': 'rejected_before_post'})
            return BackendExecutionResult(backend_id=self.backend_id,
                status='provisional_pending_save', evidence=reply)

    def execute_ordered_sequence(self, sequence):
        raise ValueError('agreement effects are individual saved transactions, not ordered sequences')


def install_experimental_backend(executor, backend):
    """Trusted lab-only call; grants/defaults/Edition are never changed here."""
    if not backend.enabled:
        raise PermissionError('agreement_experiment_disabled')
    broker = executor.broker
    additions = specifications()
    if any(s.action_type in ACTION_TYPES.values() for s in broker.registry.all()):
        raise ValueError('agreement_backend_already_installed')
    broker.registry = ActionRegistry(broker.registry.all() + additions)
    broker.backends += (backend,)
    broker.application_action_types['etc'] = (
        broker.application_action_types.get('etc', frozenset()) | frozenset(ACTION_TYPES.values()))


class AgreementExecution:
    def __init__(self, service, diplomacy, backend, *, enabled=False):
        self.service, self.diplomacy, self.backend = service, diplomacy, backend
        self.enabled = enabled
        self._lock = RLock()

    def tick(self, country_id):
        if not self.enabled:
            return []
        with self._lock:
            return [self._advance(row) for row in
                    self.diplomacy._accepted_execution_commitments(str(country_id))
                    if row['commitment']['country_id'] == str(country_id)]

    def _advance(self, accepted):
        from ogas_galaxy_meeting.system.agreementExecution import ConfirmedAgreementEffect
        row = accepted['commitment']
        terms = row['execution']
        actor = terms['actor_country_id']
        namespace = 'agreement_execution/' + self.service.session_id
        request_id = 'agreement-' + hashlib.sha256((self.service.session_id + ':' +
            row['commitment_id']).encode()).hexdigest()[:56]
        saved = self.service.store.get(namespace, row['commitment_id'])
        timeline = self.service.observations.timeline
        if saved is not None and saved['timeline'] != timeline:
            result = {'status': 'blocked', 'reason': 'agreement_save_timeline_changed'}
        elif terms['kind'] == 'vanilla_proposal':
            result = {'status': 'delegated', 'reason': 'use_existing_game_diplomacy_port',
                      'related_commitment': row['commitment_id']}
        else:
            try:
                recorded = self.service.store.execution(request_id)
                if recorded is None:
                    for other in self.service.store.items(namespace).values():
                        if other.get('request_id') == request_id:
                            continue
                        other_terms = other.get('offer', {}).get('terms', {})
                        if other_terms.get('actor_country_id') != actor:
                            continue
                        pending = self.service.store.execution(other['request_id'])
                        if pending and pending['state'] not in {
                                'confirmed_by_save', 'confirmed_by_live_read', 'rejected', 'failed', 'cancelled'}:
                            raise RuntimeError('agreement_actor_has_unresolved_effect:'+other['request_id'])
                    offer = self.backend.quote(row)
                    target = AgreementTarget(commitment_id=row['commitment_id'],
                        terms_sha256=self.backend.native.terms_digest(terms),
                        quote_id=offer['quote_id'], target_country_id=terms['target_country_id'])
                    prepared = PreparedAction(request_id=request_id,
                        action_intent_id='agreement:' + row['commitment_id'], application_id='etc',
                        action_type=ACTION_TYPES[terms['kind']], target=target,
                        candidate=CandidateIdentity.for_target(offer['quote_id'], target),
                        source_snapshot=SourceSnapshot.model_validate(offer['source']),
                        authority=self.service.executor.authority(actor, 'etc'))
                    saved = {'timeline': timeline, 'offer': offer, 'acceptance': accepted['acceptance'],
                             'request_id': request_id, 'commitment_id': row['commitment_id']}
                    self.service.store.put(namespace, row['commitment_id'], saved)
                    result = self.service.executor.submit_prepared(prepared)
                else:
                    # Includes dispatching/unknown: never re-quote or resend.
                    result = recorded['result'] or {'status': 'uncertain', 'verified': False}
                if result.get('status') in {'provisional_pending_save', 'uncertain'}:
                    result = self.backend.native.verify(terms, saved['offer'], request_id)
                    self.service.store.finish_execution(request_id, result, result['status'])
                if result.get('status') in {'confirmed_by_save', 'confirmed_by_live_read'}:
                    ack = ConfirmedAgreementEffect(commitment_id=row['commitment_id'],
                        session_id=self.service.session_id, request_id=request_id, execution=terms,
                        status=result['status'], verified=result.get('verified'),
                        effect_observed=result.get('effect_observed'),
                        observation_sha256=result.get('native_state_sha256') or result['save_sha256'])
                    self.diplomacy._confirm_commitment_effect(ack)
            except (KeyError, ValueError, PermissionError, RuntimeError) as error:
                result = {'status': 'blocked', 'verified': False, 'reason': str(error)}
        saved = saved or {'timeline': timeline, 'request_id': request_id,
                          'commitment_id': row['commitment_id'], 'acceptance': accepted['acceptance']}
        saved['result'] = result
        self.service.store.put(namespace, row['commitment_id'], saved)
        return {'related_commitment': row['commitment_id'], 'request_id': request_id, **result}
