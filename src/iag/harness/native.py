"""Adapt the existing Harness to production NativePlay, without another writer."""
from __future__ import annotations

import hashlib

from iag.applications.native_tools import (
    INSPECT,
    RECEIPT,
    construction_schema,
    instance_query_name,
    market_schema,
    native_action_parameters,
    native_instance_schema,
    navigation_schema,
    receipt_payload,
)
from iag.harness.contracts import (
    SubmissionReceipt,
    ToolDefinition,
    VerificationResult,
)


class NativeHarnessAdapter:
    """Caller-owned (session, country, Application) services retain all authority."""

    def __init__(self, services, *, application_id, domain):
        from iag.core.research_ownership import require_current_application

        require_current_application(application_id)
        self.services = services
        self.application_id, self.domain = application_id, domain

    def service(self, session_id, country_id):
        service = self.services[(str(session_id), str(country_id), self.application_id)]
        if (service.campaign_id != str(session_id)
                or str(service.authority.actor_country_id) != str(country_id)
                or service.authority.application_id != self.application_id):
            raise ValueError('Harness/native authority scope differs')
        return service

    def catalog(self, *, session_id, country_id):
        service = self.service(session_id, country_id)
        capabilities = service.capabilities()
        instances = native_instance_schema(capabilities)
        construction = construction_schema(capabilities)
        market = market_schema(capabilities)
        navigation = navigation_schema(capabilities)
        # Unclassified Applications are not cross-department discovery gateways.
        query_domains = [self.domain] if self.domain != 'general' else []
        queries = [ToolDefinition(**schema['function'], domain=self.domain,
            application_id=self.application_id,
            tags=(['native_capability_discovery', *query_domains]
                  if schema is not RECEIPT else ['native_receipt']))
            for schema in (INSPECT, RECEIPT, *([instances] if instances else []),
                           *([construction] if construction else []), *([market] if market else []),
                           *([navigation] if navigation else []))]
        actions = [self._action_definition(tool) for tool in capabilities]
        return queries+actions

    def _action_definition(self, tool):
        return ToolDefinition(name=tool['action_type'], description=tool['description'],
            parameters=native_action_parameters(tool['action_type']),
            domain=self.domain, application_id=self.application_id, read_only=False,
            tags=['native_session_post', 'select_current_server_issued_instance'])

    def invoke(self, *, session_id, country_id, name, arguments):
        service = self.service(session_id, country_id)
        if name == 'inspect_native_capabilities' and not arguments:
            capabilities = service.capabilities()
            return {'capabilities': capabilities, 'plan_actions': [
                {'action_type': tool['action_type'],
                 'arguments_schema': self._action_definition(tool).parameters,
                 'parameter_source': instance_query_name(tool['action_type']),
                 'use': 'structured_plan_only'} for tool in capabilities],
                'planning_policy': 'Capability parameters describe game semantics, not plan arguments. '
                    'Resolve current instances, then copy the exact action_type and returned instance_id '
                    'into a structured plan. Historical candidates are not executable handles.'}
        if name == 'inspect_native_instances' and not set(arguments)-{'action_type', 'target', 'filters', 'order_by', 'limit', 'caller_values'}:
            query = instance_query_name(arguments.get('action_type'))
            if query != 'inspect_native_instances':
                raise ValueError(f'This action uses {query}; paging is unavailable')
            from iag.applications.native_discovery import query_native_actions
            return query_native_actions(service, **arguments)
        if name == 'inspect_market_trade' and set(arguments) == {'direction', 'resource', 'lots'}:
            return service.inspect_market_trade(**arguments)
        if name == 'inspect_fleet_navigation' and set(arguments) in (
                {'fleet_id', 'destination_system_id'}, {'fleet_ids', 'destination_system_id'}):
            from iag.applications.native_discovery import query_fleet_navigation
            return query_fleet_navigation(service, **arguments)
        if name == 'search_construction_candidates' and not set(arguments)-{'resource','objective','limit'}:
            return service.search_construction_candidates(**arguments)
        if name == 'inspect_native_receipt' and not set(arguments)-{'instance_id', 'request_id'}:
            return receipt_payload(service.inspect_receipt(**arguments))
        raise ValueError('Harness query path cannot execute native writes or change grants')

    def submit(self, request):
        service = self.service(request.session_id, request.country_id)
        if request.application_id != self.application_id or set(request.arguments) != {'instance_id'}:
            raise ValueError('Native Harness actions require one resolved offer and the assigned Application')
        handle = request.arguments['instance_id']
        if isinstance(handle, str) and handle.startswith('B'):
            try:
                handle = service.resolve_instance_reference(handle)
            except (ValueError, KeyError, FileNotFoundError) as error:
                return SubmissionReceipt(accepted=False, verified=False, error=str(error),
                    evidence={'outcome_tier': 'rejected_before_post'})
        if not isinstance(handle, str) or not handle:
            return SubmissionReceipt(accepted=False, verified=False, error='Invalid offer handle',
                evidence={'outcome_tier': 'rejected_before_post'})
        # One offer denotes one intent, even if a later plan references it again.
        # Use the same durable namespace as the Application receipt query.
        request_id = 'play-'+handle
        try:
            action = service._offer_action(handle, request_id)
        except (ValueError, KeyError, FileNotFoundError) as error:
            return SubmissionReceipt(accepted=False, verified=False, run_id=request_id,
                error=str(error), evidence={'outcome_tier': 'rejected_before_post'})
        if action.action_type != request.action_type:
            return SubmissionReceipt(accepted=False, verified=False, run_id=request_id,
                error='Harness action type does not match the current offer',
                evidence={'outcome_tier': 'rejected_before_post'})
        outcome = service.execute_instance(handle, request_id=request_id)
        tier = outcome.outcome_tier
        if tier == 'indeterminate':
            # The existing Harness marks ambiguous submissions uncertain and
            # never resends them. Native request truth stays in the same Store.
            raise RuntimeError('Native result indeterminate; inspect '+request_id+' without replay')
        return SubmissionReceipt(accepted=tier in {'accepted_unverified', 'dispatched', 'effect_verified'},
            verified=tier == 'effect_verified', run_id=outcome.run_id,
            error=outcome.evidence.get('error') if tier == 'rejected_before_post' else None,
            evidence={'outcome_tier': tier, 'instance_id': handle, 'native_result': outcome.model_dump(mode='json')})

    def prepare_action(self, session_id, country_id, action):
        """Compile a semantic plan input to an offer before persisting its intent.

        This preserves Economy's semantic research targets through plan compilation.
        The query is bounded, never invents parameters, and performs no Post.
        Once persisted, this handle is immutable across recovery and retries.
        """
        service = self.service(session_id, country_id)
        if set(action.arguments) == {'instance_id'}:
            handle = action.arguments['instance_id']
            if isinstance(handle,str) and handle.startswith('B'):
                handle = service.resolve_instance_reference(handle)
            current = service._offer_action(handle)
            if current.action_type != action.action_type:
                raise ValueError('Plan instance handle belongs to another action')
            return action.model_copy(update={'arguments':{'instance_id':handle}})
        if not action.arguments and action.target_id:
            # Existing structured plans may place a handle in target_id. Accept
            # only an actual offer in this service, never a guessed object ref.
            handle = action.target_id
            if handle.startswith('B'):
                handle = service.resolve_instance_reference(handle)
            current = service._offer_action(handle)
            if current.action_type != action.action_type:
                raise ValueError('Plan target handle belongs to another action')
            return action.model_copy(update={'arguments': {'instance_id': handle}})
        spec = service.broker.registry.get(action.action_type)
        target = spec.validate_target(action.arguments).model_dump(mode='json')
        if action.action_type in {'market_buy_resource', 'market_sell_resource'}:
            result = service.inspect_market_trade(
                direction='buy' if action.action_type == 'market_buy_resource' else 'sell',
                resource=target['resource_key'], lots=target['lots'])
            if result.get('status') != 'native_valid' or len(result.get('instances', ())) != 1:
                raise ValueError('Market intent not offered: '+str(result.get('reason', result.get('status'))))
            handle = result['instances'][0]['instance_id']
            current = service._offer_action(handle)
            if (current.action_type != action.action_type
                    or current.target.model_dump(mode='json') != target):
                raise ValueError('Market offer differs from requested intent')
            return action.model_copy(update={'arguments': {'instance_id': handle}})
        from iag.applications.native_discovery import query_native_actions
        result = query_native_actions(service, action_type=action.action_type, target=target)
        if result.get('status') != 'native_valid' or len(result.get('instances', ())) != 1:
            raise ValueError('Exact action not offered: '+str(result.get('reason', result.get('status'))))
        handle = result['instances'][0]['instance_id']
        current = service._offer_action(handle)
        if current.action_type != action.action_type or current.target.model_dump(mode='json') != target:
            raise ValueError('Exact offer differs from requested semantic target')
        return action.model_copy(update={'arguments': {'instance_id': handle}})

    def verify(self, request, receipt):
        service = self.service(request.session_id, request.country_id)
        native = receipt.evidence.get('native_result', {})
        backend = native.get('evidence', {}).get('backend_evidence', {})
        recorded = backend.get('execution_receipt', {}).get('before', {})
        current = getattr(service.provider, 'context', None)
        # A confirmed dispatch survives a cold load; its old offer does not.
        # Retain pending effect status without querying/replaying that stale handle.
        if (isinstance(current, dict) and receipt.accepted and not receipt.verified
                and native.get('outcome_tier') == backend.get('outcome_tier') == 'dispatched'
                and native.get('run_id') == receipt.run_id
                and native.get('campaign_id') == request.session_id
                and native.get('application_id') == request.application_id
                and native.get('evidence', {}).get('action_type') == request.action_type
                and str(recorded.get('country_id')) == str(request.country_id)
                and all(type(recorded.get(k)) is int and recorded[k] > 0
                        and type(current.get(k)) is int and current[k] > 0
                        for k in ('world_identity', 'instance_id'))
                and any(recorded[k] != current[k] for k in ('world_identity', 'instance_id'))):
            return VerificationResult(verified=False, state='pending', evidence={
                'outcome_tier': 'dispatched', 'verification_scope': 'previous_native_instance',
                'automatic_retry_permitted': False})
        if request.action_type in {'move_fleet', 'native_queue_fleet_order_command'}:
            movement = service.verify_movement_instance(receipt.evidence['instance_id'], request_id=receipt.run_id)
            if movement is not None:
                if movement['verified'] and movement.get('requested_destination_reached') is False:
                    return VerificationResult(verified=False, state='failed',
                        error='Movement completed at a scattered destination; rendezvous target not reached. Reassess from current state.',
                        evidence={'movement': movement, 'outcome_tier': 'effect_verified',
                                  'strategic_target_reached': False})
                return VerificationResult(verified=movement['verified'], state=movement['state'],
                    error=movement['reason'] if movement['state'] == 'failed' else None,
                    evidence={'movement': movement, 'outcome_tier':
                              'effect_verified' if movement['verified'] else 'dispatched'})
        outcome = service.execute_recorded_instance(receipt.evidence['instance_id'], request_id=receipt.run_id)
        return VerificationResult(verified=outcome.outcome_tier == 'effect_verified',
            state='verified' if outcome.outcome_tier == 'effect_verified' else
                  'failed' if outcome.outcome_tier == 'rejected_before_post' else 'pending',
            evidence={'outcome_tier': outcome.outcome_tier, 'native_result': outcome.model_dump(mode='json')})

    def reconcile(self, request):
        """Read durable reservations after an interrupted call. Never Post."""
        service = self.service(request.session_id, request.country_id)
        handle = request.arguments.get('instance_id')
        if (request.application_id != self.application_id or set(request.arguments) != {'instance_id'}
                or not isinstance(handle, str) or not handle):
            return None
        # Retain compatibility with already recorded, pre-offer-key Harness intents.
        ids = ('harness-'+hashlib.sha256(request.idempotency_key.encode()).hexdigest(), 'play-'+handle)
        for request_id in ids:
            try:
                action = service._offer_action(handle, request_id)
                if action.action_type != request.action_type:
                    raise ValueError('Receipt action differs from the persisted intent')
                outcome = service.execute_recorded_instance(handle, request_id=request_id)
            except ValueError as error:
                if str(error) == 'No execution reservation for this offer':
                    continue
                raise
            tier = outcome.outcome_tier
            if tier == 'indeterminate':
                return None
            return SubmissionReceipt(accepted=tier in {'accepted_unverified', 'dispatched', 'effect_verified'},
                verified=tier == 'effect_verified', run_id=outcome.run_id,
                error=outcome.evidence.get('error') if tier == 'rejected_before_post' else None,
                evidence={'outcome_tier': tier, 'instance_id': handle,
                          'native_result': outcome.model_dump(mode='json'), 'reconciled_read_only': True})
        return None
