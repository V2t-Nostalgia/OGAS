"""Adapt the existing Harness to production NativePlay, without another writer."""
from __future__ import annotations

import hashlib

from iag.applications.native_tools import INSPECT, INSTANCES, RECEIPT, receipt_payload
from iag.harness.contracts import SubmissionReceipt, ToolDefinition, VerificationResult


class NativeHarnessAdapter:
    """Caller-owned (session, country, Application) services retain all authority."""

    def __init__(self, services, *, application_id, domain):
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
        queries = [ToolDefinition(**schema['function'], domain=self.domain,
            application_id=self.application_id) for schema in (INSPECT, INSTANCES, RECEIPT)]
        actions = [ToolDefinition(name=tool['action_type'], description=tool['description'],
            parameters={'type': 'object', 'properties': {'instance_id': {'type': 'string'}},
                        'required': ['instance_id'], 'additionalProperties': False},
            domain=self.domain, application_id=self.application_id, read_only=False,
            tags=['native_session_post', 'select_current_server_issued_instance'])
            for tool in service.capabilities()]
        return queries+actions

    def invoke(self, *, session_id, country_id, name, arguments):
        service = self.service(session_id, country_id)
        if name == 'inspect_native_capabilities' and not arguments:
            return {'capabilities': service.capabilities()}
        if name == 'inspect_native_instances' and not set(arguments)-{'action_type', 'caller_values', 'offset'}:
            return service.available_instances(**arguments)
        if name == 'inspect_native_receipt' and not set(arguments)-{'instance_id', 'request_id'}:
            return receipt_payload(service.inspect_receipt(**arguments))
        raise ValueError('Harness query path cannot execute native writes or change grants')

    def submit(self, request):
        service = self.service(request.session_id, request.country_id)
        if request.application_id != self.application_id or set(request.arguments) != {'instance_id'}:
            raise ValueError('Native Harness actions require one resolved offer and the assigned Application')
        handle = request.arguments['instance_id']
        request_id = 'harness-'+hashlib.sha256(request.idempotency_key.encode()).hexdigest()
        action = service._offer_action(handle, request_id)
        if action.action_type != request.action_type:
            raise ValueError('Harness action type does not match the current offer')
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

    def verify(self, request, receipt):
        service = self.service(request.session_id, request.country_id)
        outcome = service.execute_recorded_instance(receipt.evidence['instance_id'], request_id=receipt.run_id)
        return VerificationResult(verified=outcome.outcome_tier == 'effect_verified',
            state='verified' if outcome.outcome_tier == 'effect_verified' else
                  'failed' if outcome.outcome_tier == 'rejected_before_post' else 'pending',
            evidence={'outcome_tier': outcome.outcome_tier, 'native_result': outcome.model_dump(mode='json')})
