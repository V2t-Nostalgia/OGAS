"""Production composition of the shared Store, Provider and ExecutionBroker.

No research-tool import, game launcher, registry, or extra execution queue.
Offers are current tuples, not promoted historical examples or replay permits.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from contextlib import nullcontext
from functools import wraps
from pathlib import Path

from .action_registry import ActionRisk, builtin_action_registry
from .broker import (
    CandidateIdentity, ExecutionAuthority, ExecutionBroker, NativeRuntimeBackend,
    PreparedAction, SourceSnapshot,
)
from .capability_provider import PhaseTwoCapabilityProvider
from .native_capabilities import canonical, NativeCapabilityStore
from .native_instances import current_targets, InstanceSourceGap
from .native_operations import NativePlayOperator
from .native_process import write_new


def _serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return call


def compose_native_broker(provider, *, application_action_types, snapshot_validator, candidate_validator):
    """Shared platform composition; research callers only supply their policy."""
    backend = NativeRuntimeBackend({'native_runtime_enabled': True},
        client_factory=lambda *args, **kwargs: provider.client, capabilities=provider)
    return ExecutionBroker(registry=builtin_action_registry(), backends=(backend,),
        application_action_types=application_action_types, snapshot_validator=snapshot_validator,
        candidate_validator=candidate_validator)


class NativePlayProvider(PhaseTwoCapabilityProvider):
    def __init__(self, *args, assignments=None, **kwargs):
        kwargs.setdefault('operator_factory', NativePlayOperator)
        super().__init__(*args, **kwargs)
        self.assignments = dict(assignments or {})

    def manifest(self, compiled):
        manifest = super().manifest(compiled)
        missing_domains = {candidate.tool.action_type for _, candidate in self.store.contracts()
                           if candidate.construction_source == 'native_domain'
                           and self.native_domain_provider is None}
        return manifest.model_copy(update={'tools': tuple(
            tool.model_copy(update={
                'application_id': self.assignments.get(tool.action_type, tool.application_id),
                'execution_available': tool.execution_available and tool.action_type not in missing_domains})
            for tool in manifest.tools)})


class NativePlayService:
    """One authorized Application/session, with lazy available-instance queries."""

    def __init__(self, provider, authority: ExecutionAuthority, *, campaign_id):
        if authority.actor_country_id is None:
            raise ValueError('Native play requires a trusted invocation Country')
        self.provider, self.authority, self.campaign_id = provider, authority, campaign_id
        self.client, self.store = provider.client, provider.store
        self._lock = threading.RLock()
        self.offers = provider.output / 'offers'
        self.offers.mkdir(exist_ok=True)
        self.broker = compose_native_broker(provider,
            application_action_types={authority.application_id: frozenset(authority.granted_action_types)},
            snapshot_validator=self._validate_snapshot, candidate_validator=self._validate_candidate)

    def _frame(self):
        operator = self.provider._operator
        if operator is None:
            raise ValueError('A native session window must be held')
        frame = operator.status()
        context = self.store.context
        if (frame.get('single_player') is not True or frame.get('authorized') is not True
                or frame.get('world_identity') != context.world_identity
                or frame.get('instance_id') != context.instance_id):
            raise ValueError('Current native session authority/identity changed')
        return frame

    def _snapshot(self, frame):
        context = self.store.context
        identity = dict(context.model_dump(mode='json'), game_date=frame['game_date'])
        return SourceSnapshot(campaign_id=self.campaign_id, revision=frame['game_date'],
            game_date=str(frame['game_date']), source_kind='native_state',
            native_state_sha256=hashlib.sha256(canonical(identity).encode()).hexdigest(),
            world_identity=context.world_identity, runtime_instance_id=context.instance_id)

    def _validate_snapshot(self, snapshot):
        if snapshot != self._snapshot(self._frame()):
            raise ValueError('Native invocation snapshot is stale or belongs to another session')

    def _validate_candidate(self, action):
        candidate = self.store.get(action.candidate.candidate_id)
        if (candidate.actor_country_id != self.authority.actor_country_id
                or candidate.tool.action_type != action.action_type
                or canonical(candidate.target) != canonical(action.target.model_dump(mode='json'))):
            raise ValueError('Native candidate authority/target changed')

    @_serialized
    def capabilities(self):
        self.broker.refresh_native_capabilities()
        return [tool.model_dump(mode='json') for tool in self.broker.capabilities().tools
                if tool.application_id == self.authority.application_id
                and tool.action_type in self.authority.granted_action_types
                and tool.risk_class in self.authority.allowed_risk_classes]

    @_serialized
    def available_instances(self, action_type, *, caller_values=None, offset=0, limit=4, budget=32):
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError('Invalid available-instance limit')
        tools = {row['action_type']: row for row in self.capabilities()}
        if action_type not in tools:
            raise ValueError('Action is outside Application assignment/risk/authority')
        if not tools[action_type]['execution_ready']:
            return {'status': 'resolver_gap', 'instances': [], 'reason': 'invocation_path_unavailable'}
        prototypes = [c for _, c in self.store.contracts() if c.tool.action_type == action_type]
        if len(prototypes) != 1:
            return {'status': 'resolver_gap', 'instances': [], 'reason': 'unique_promoted_contract_required'}
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output / ('query-' + uuid.uuid4().hex))
        manager = self.provider.using_operator(op) if owns else nullcontext(self.provider)
        try:
            with manager:
                frame = self._frame()
                if not frame['paused'] and not op.pause():
                    raise ValueError('Unable to freeze authorized invocation window')
                frame = self._frame()
                self.provider.world.context['game_date'] = frame['game_date']
                self.provider.world.invalidate_observations()
                try:
                    page = current_targets(self.provider.world, self.provider.sdk, prototypes[0],
                        self.authority.actor_country_id, caller_values=caller_values, offset=offset, budget=budget)
                except InstanceSourceGap as error:
                    return {'status': 'resolver_gap', 'reason': str(error), 'instances': []}
                instances, rejected = [], []
                scanned = 0
                for target in page['targets']:
                    scanned += 1
                    try:
                        candidate = self.provider.prepare(action_type=action_type,
                            country_id=self.authority.actor_country_id, target=target, operator=op)
                    except ValueError as error:
                        rejected.append({'target': target, 'reason': str(error)[:500]})
                        continue
                    offer_id = uuid.uuid4().hex
                    value = {'instance_id': offer_id, 'candidate_id': candidate.candidate_id,
                        'action_type': action_type, 'parameters': candidate.target,
                        'parameter_sources': page['parameter_sources'],
                        'actor_country_id': candidate.actor_country_id,
                        'snapshot': self._snapshot(self._frame()).model_dump(mode='json'),
                        'native_validation': candidate.validation,
                        'evidence_tier': ('live_verified' if tools[action_type]['verification_state'] == 'live_verified'
                            else 'execution_observed' if tools[action_type]['execution_observed'] else 'native_valid')}
                    write_new(self.offers / (offer_id + '.json'), value)
                    public = {key: item for key, item in value.items() if key != 'native_validation'}
                    public['native_validation'] = {key: candidate.validation.get(key) for key in (
                        'status', 'native_is_valid', 'world_identity', 'country_id',
                        'game_date_before', 'game_date_after', 'native_reason')}
                    public['validation_evidence_id'] = candidate.candidate_id
                    instances.append(public)
                    if len(instances) == limit:
                        break
                next_offset = offset + scanned
                return {'status': 'native_valid' if instances else 'rule_not_satisfied',
                    'instances': instances, 'rejected': rejected, 'domain_sizes': page['domain_sizes'],
                    'next_offset': next_offset if next_offset < page['total_combinations'] else None,
                    'evaluated': scanned, 'native_is_valid_is_final_authority': True}
        finally:
            if owns:
                try:
                    if not self.provider.native_suspended:
                        op.resume()
                finally:
                    op.close()

    @_serialized
    def execute_instance(self, instance_id, *, request_id=None):
        if not isinstance(instance_id, str) or re.fullmatch('[0-9a-f]{32}', instance_id) is None:
            raise ValueError('Invalid server-issued instance handle')
        offer = json.loads((self.offers / (instance_id + '.json')).read_text(encoding='utf-8'))
        self.broker.refresh_native_capabilities()
        spec = self.broker.registry.get(offer['action_type'])
        target = spec.validate_target(offer['parameters'])
        action = PreparedAction(request_id=request_id or ('play-' + instance_id), action_intent_id=instance_id,
            application_id=self.authority.application_id, action_type=offer['action_type'], target=target,
            candidate=CandidateIdentity.for_target(offer['candidate_id'], target),
            source_snapshot=SourceSnapshot.model_validate_json(json.dumps(offer['snapshot'])), authority=self.authority)
        # Durable truth is checked by the Broker before any live snapshot query.
        recorded, _ = self.store.broker_result(action.request_id, self.broker._fingerprint(action))
        if recorded:
            return self.broker.execute(action)
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output / ('play-' + uuid.uuid4().hex))
        manager = self.provider.using_operator(op) if owns else nullcontext(self.provider)
        try:
            with manager:
                self.provider.world.invalidate_observations()
                return self.broker.execute(action)
        finally:
            self.provider.world.invalidate_observations()
            if owns:
                try:
                    if not self.provider.native_suspended:
                        op.resume()
                finally:
                    op.close()


def build_native_play_service(config, application_id, permissions):
    """Platform-owned configuration, never model-supplied authority or paths."""
    from .native_runtime import NativeRuntimeClient
    from .capability_provider import capability_context

    context = json.loads(Path(config['native_capability_session_path']).read_text(encoding='utf-8'))
    sdk = json.loads(Path(config['native_capability_sdk_path']).read_text(encoding='utf-8'))
    store = NativeCapabilityStore(config['native_capability_ledger_path'], capability_context(context, sdk))
    client = NativeRuntimeClient(config.get('native_runtime_endpoint'),
        timeout_seconds=float(config.get('native_runtime_timeout_seconds', 20)))
    provider = NativePlayProvider(client, context, sdk, store, config['native_capability_evidence_path'],
        assignments=config.get('native_capability_assignments', {}))
    tools = provider.manifest(client.describe_tools()).tools
    granted = permissions.get('action_types', ())
    actions = tuple(tool.action_type for tool in tools if tool.application_id == application_id
                    and ('*' in granted or tool.action_type in granted))
    authority = ExecutionAuthority(application_id=application_id,
        execution_authorized=permissions.get('execution_authorized') is True,
        granted_action_types=actions, actor_country_id=permissions['country_id'],
        allowed_risk_classes=tuple(ActionRisk(risk) for risk in permissions.get('risk_classes', ())),
        permission_revision=int(permissions.get('revision', 0)))
    return NativePlayService(provider, authority, campaign_id=config['native_capability_campaign_id'])
