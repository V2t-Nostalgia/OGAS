"""Production composition of the shared Store, Provider and ExecutionBroker.

No research-tool import, game launcher, registry, or extra execution queue.
Offers are current tuples, not promoted historical examples or replay permits.
"""
from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import hashlib
import json
import re
import secrets
import sys
import threading
import uuid
from contextlib import ExitStack, contextmanager, nullcontext
from functools import wraps
from pathlib import Path

from .action_registry import ActionRisk, builtin_action_registry
from .broker import (
    CandidateIdentity, ExecutionAuthority, ExecutionBroker, NativeRuntimeBackend,
    PreparedAction, SourceSnapshot, ExecutionBrokerError,
    _runtime_target_model,
)
from .capability_provider import PhaseTwoCapabilityProvider, NativeRuleRejected
from .construction_search import DEFAULT_OFFER_LIMIT
from .native_capabilities import canonical, NativeCapabilityStore
from .native_instances import current_variant_targets, InstanceSourceGap
from .native_candidates import NativeCandidateService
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
        from iag.core.research_ownership import require_current_config

        require_current_config({'native_capability_assignments': assignments or {}})
        kwargs.setdefault('operator_factory', NativePlayOperator)
        super().__init__(*args, **kwargs)
        self.invocation_lock = threading.RLock()
        self.assignments = dict(assignments or {})
        self._managed_native_domain = False
        from .live_receipts import LiveReceiptReader
        self.store.live_receipts = LiveReceiptReader(self.client, self.context, self.sdk)

    def enable_native_domain(self, *, area_for=None, effect_reader=None, effect_checker=None):
        from .native_domain import NativeDomainProvider

        domain = NativeDomainProvider(self.client, self.store, token=self.context['token'],
            state_reader=lambda: self._operator.status(),
            area_for=area_for, effect_reader=effect_reader, effect_checker=effect_checker)
        self.attach_native_domain(domain)
        self._managed_native_domain = True

    @contextmanager
    def using_operator(self, operator):
        # Reuse the caller's exact frozen window and capture log, not a second
        # operator or a permanent reference to a closed invocation window.
        with self.invocation_lock, super().using_operator(operator):
            if self._managed_native_domain:
                self.native_domain_provider.operator = operator
            try:
                yield self
            finally:
                if self._managed_native_domain:
                    self.native_domain_provider.operator = None

    def execute_compiled_candidate(self, action):
        from .native_windows import is_windows_session
        from .windows_fleet import execute_move

        if is_windows_session(self.context) and action.action_type == 'move_fleet':
            return execute_move(self, action)
        from .windows_player_events import SOURCE as EVENT_SOURCE, execute as execute_event
        if action.action_type == "select_event_option" and self.store.get(action.candidate.candidate_id).construction_source == EVENT_SOURCE:
            return execute_event(self.department_service, action)
        from .managed_pending_product import SOURCE as PENDING_SOURCE, execute as execute_pending
        if self.store.get(action.candidate.candidate_id).construction_source == PENDING_SOURCE:
            return execute_pending(self.department_service, action)
        from .windows_department import COMMANDS, supported
        from .product_actions import PRODUCT_ACTIONS, hook
        if supported(self) and action.action_type in COMMANDS:
            entry = PRODUCT_ACTIONS[action.action_type]
            if entry.route == "native_domain":
                from .windows_department import execute as exact_execute
                return exact_execute(self.department_service, action)
            return hook(entry.runtime_entry)(self.department_service, action)
        return None

    def manifest(self, compiled):
        manifest = super().manifest(compiled)
        if self.native_domain_provider is not None:
            manifest = self.native_domain_provider.add_discovery_tools(manifest)
        from .windows_department import tools
        from .windows_player_events import tools as event_tools
        from .managed_pending_product import tools as pending_tools
        department_tools = tools(self) + event_tools(self) + pending_tools(self)
        department_actions = {tool.action_type for tool in department_tools}
        manifest = manifest.model_copy(update={'tools': tuple(
            tool for tool in manifest.tools if tool.action_type not in department_actions) + department_tools})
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

    def __init__(self, provider, authority: ExecutionAuthority, *, campaign_id, evidence_enricher=None):
        from iag.core.research_ownership import require_current_application

        require_current_application(authority.application_id)
        if authority.actor_country_id is None:
            raise ValueError('Native play requires a trusted invocation Country')
        self.provider, self.authority, self.campaign_id = provider, authority, campaign_id
        provider.department_service = self
        self.client, self.store = provider.client, provider.store
        self.evidence_enricher = evidence_enricher
        self.construction_rules = None
        self.construction_rules_config = None
        self.construction_binding = {}
        # Optional callable(country_id) -> save-backed construction queue context.
        self.construction_queue_source = None
        self.windows_fleet_source = None
        self.edition_actions = None
        self.event_window_source = None
        self.event_categories_source = None
        self._lock = provider.invocation_lock
        self.offers = provider.output / 'offers'
        self.offers.mkdir(exist_ok=True)
        self.instance_pages = provider.output / 'instance-pages'
        self.instance_pages.mkdir(exist_ok=True)
        from .execution_scope import is_managed_session, session_scope
        self.execution_scope = session_scope(provider.context, campaign_id) if is_managed_session(provider.context) else None
        self.broker = compose_native_broker(provider,
            application_action_types={authority.application_id: frozenset(authority.granted_action_types)},
            snapshot_validator=self._validate_snapshot, candidate_validator=self._validate_candidate)
        self.broker.execution_scope = self.execution_scope

    def _frame(self, *, allow_unauthorized_running=False):
        operator = self.provider._operator
        if operator is None:
            raise ValueError('A native session window must be held')
        frame = operator.status()
        context = self.store.context
        if (not player_session(frame)
                or (frame.get('authorized') is not True
                    and not (allow_unauthorized_running and frame.get('paused') is False))
                or frame.get('world_identity') != context.world_identity
                or frame.get('instance_id') != context.instance_id):
            raise ValueError('Current native session authority/identity changed')
        return frame

    def _snapshot(self, frame):
        context = self.store.context
        identity = context.model_dump(mode='json')
        if self.execution_scope is not None:
            identity["execution_scope"] = self.execution_scope.model_dump(mode="json")
        return SourceSnapshot(campaign_id=self.campaign_id, revision=frame['game_date'],
            game_date=str(frame['game_date']), source_kind='native_state',
            native_state_sha256=hashlib.sha256(canonical(identity).encode()).hexdigest(),
            world_identity=context.world_identity, runtime_instance_id=context.instance_id)

    def _validate_snapshot(self, snapshot):
        current = self._snapshot(self._frame())
        if snapshot.model_dump(exclude={'revision', 'game_date'}) != current.model_dump(exclude={'revision', 'game_date'}):
            raise ValueError('Native invocation snapshot is stale or belongs to another session')

    def _validate_candidate(self, action):
        candidate = self.store.get(action.candidate.candidate_id)
        if (candidate.actor_country_id != self.authority.actor_country_id
                or candidate.tool.action_type != action.action_type
                or canonical(candidate.target) != canonical(action.target.model_dump(mode='json'))):
            raise ValueError('Native candidate authority/target changed')
        if action.action_type == 'select_event_option':
            from .windows_player_events import authorize
            authorize(self, action, candidate)

    @_serialized
    def capabilities(self):
        actions = self.edition_actions() if self.edition_actions is not None else None
        return [tool.model_dump(mode='json') for tool in self.broker.capabilities().tools
                if (actions is None or tool.action_type in actions)
                and tool.application_id == self.authority.application_id
                and tool.action_type in self.authority.granted_action_types
                and tool.risk_class in self.authority.allowed_risk_classes]

    def _managed_control(self, *, pause=False, require_active=True):
        from .execution_scope import qualify_managed_capabilities
        context = self.provider.context
        capabilities = qualify_managed_capabilities(self.client.describe_managed_empire_control(),
            build_id=context["build_id"], sdk_fingerprint=context["sdk_fingerprint"])
        if (capabilities["control"].get("process_id"), capabilities["control"].get("world_ptr")) != (
                self.execution_scope.identity.process_id, self.execution_scope.identity.world_identity):
            raise ValueError("Managed claim process or world changed")
        rows = [row for row in capabilities["control"]["claimed"]
                if row["country_id"] == self.authority.actor_country_id]
        if (len(rows) != 1 or rows[0]["generation"] != self.execution_scope.world_generation
                or rows[0]["claim_sequence"] != self.execution_scope.claim_sequence):
            raise ValueError("Managed claim identity changed")
        if pause and rows[0]["state"] != "decision_paused":
            state = self.client.managed_empire_control(context=context,
                country_id=self.authority.actor_country_id, operation="pause")
            rows = [row for row in state["claimed"] if row["country_id"] == self.authority.actor_country_id]
            if ((state.get("process_id"), state.get("world_ptr"), state.get("world_generation")) != (
                    self.execution_scope.identity.process_id, self.execution_scope.identity.world_identity,
                    self.execution_scope.world_generation) or len(rows) != 1
                    or rows[0]["generation"] != self.execution_scope.world_generation
                    or rows[0]["claim_sequence"] != self.execution_scope.claim_sequence
                    or rows[0]["state"] != "decision_paused"):
                raise ValueError("Managed pause acknowledgement changed scope or state")
        if require_active and not pause and rows[0]["state"] != "active":
            raise ValueError("Managed empire decisions are paused")
        return {**rows[0], "registered": True, "active": rows[0]["state"] == "active",
                "world_generation": capabilities["world_generation"],
                "event_auto_answer_covered": False}

    @_serialized
    def control_native_ai(self, *, release=False):
        from .native_windows import is_windows_session

        if not release and not self.authority.execution_authorized:
            raise ValueError('Native AI management requires explicit execution authority')
        if getattr(self, "execution_scope", None) is not None:
            return self._managed_control(pause=release)
        if is_windows_session(getattr(self.provider, 'context', None)):
            # Windows has no native-AI dispatch guard to claim. The runtime admits a
            # submission only for the local human player's own country, which the
            # native AI does not drive (accepted rule, R-T-063); nothing to toggle here.
            return {'schema': 'ogas.native_ai_control.v1', 'method': 'windows_local_player_rule',
                    'active': False, 'registered': False, 'enforced_by': 'runtime_submission_gate'}
        domain = self.provider.native_domain_provider
        if domain is None:
            raise ValueError('Native AI management requires the actor-status provider')
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output / ('actor-control-' + uuid.uuid4().hex))
        paused_here = False
        try:
            with self.provider.using_operator(op) if owns else nullcontext(self.provider):
                if self._frame().get('paused') is not True:
                    if not release:
                        raise ValueError('Native AI management requires an already paused session')
                    if not op.pause():
                        raise ValueError('Unable to freeze Native AI management')
                    paused_here = True
                if self._frame().get('paused') is not True:
                    raise ValueError('Native AI management pause is unconfirmed')
                return domain.actor_control(self.authority.actor_country_id,
                    operation='actor_release' if release else 'actor_claim')
        finally:
            try:
                if paused_here and not self.provider.native_suspended:
                    op.resume()
            finally:
                if owns:
                    op.close()

    @_serialized
    def observe_native_ai(self):
        """Fresh authenticated actor identity, including an unclaimed generation."""
        from .native_windows import is_windows_session

        if getattr(self, "execution_scope", None) is not None:
            return self._managed_control(require_active=False)
        if is_windows_session(self.provider.context):
            return self.control_native_ai(release=True)
        domain = self.provider.native_domain_provider
        if domain is None:
            raise ValueError('Native AI management requires the actor-status provider')
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output / ('actor-observe-' + uuid.uuid4().hex))
        try:
            with self.provider.using_operator(op) if owns else nullcontext(self.provider):
                self._frame()
                state = domain._state(self.authority.actor_country_id, force_actor=True)
                control = state.get('native_ai_control')
                context = self.store.context
                if (not isinstance(control, dict) or control.get('schema') != 'ogas.native_ai_control.v1'
                        or control.get('method') != 'country_ai_dispatch_guard'
                        or control.get('process_id') != context.process_id
                        or control.get('process_start_ticks') != context.process_start_ticks
                        or any(control.get(key) != state.get(key) for key in
                               ('country_id', 'world_identity', 'instance_id'))
                        or type(control.get('world_generation')) is not int
                        or control['world_generation'] < 1 or control.get('submitted') is not False):
                    raise ValueError('Native AI control identity is unconfirmed')
                return control
        finally:
            if owns:
                op.close()

    @_serialized
    def retire_native_ai(self, previous, *, replacements=()):
        """Release a live claim, or record positive evidence that it cannot act."""
        from .native_windows import is_windows_session

        if getattr(self, "execution_scope", None) is not None:
            capability = self.client.describe_managed_empire_control()
            control = capability.get("control") or {}
            current = next((r for r in control.get("claimed", ())
                if r["country_id"] == self.authority.actor_country_id), None)
            if (control.get("process_id") != self.execution_scope.identity.process_id
                    or control.get("world_ptr") != self.execution_scope.identity.world_identity
                    or current is None or current["generation"] != self.execution_scope.world_generation
                    or current["claim_sequence"] != self.execution_scope.claim_sequence):
                return {"registered": False, "active": False, "reason": "scope_incarnation_retired"}
            return self._managed_control(pause=True)
        if is_windows_session(self.provider.context):
            return None
        proof = None
        if sys.platform == 'linux':
            # NativePlay already requires local /proc memory. Distinguish a gone
            # PID from an unavailable procfs; transport errors prove neither.
            Path('/proc/self/stat').stat()
            try:
                fields = (Path('/proc') / str(previous['process_id']) / 'stat').read_text().rsplit(')', 1)[1].split()
            except FileNotFoundError:
                proof = {'reason': 'process_exited', 'process_id': previous['process_id']}
            else:
                if fields[19] != previous['process_start_ticks']:
                    proof = {'reason': 'process_replaced', 'process_id': previous['process_id'],
                             'process_start_ticks': fields[19]}
        for current in replacements:
            if (proof is None and all(current[key] == previous[key] for key in
                    ('process_id', 'process_start_ticks', 'instance_id'))
                    and current['world_generation'] > previous['world_generation']):
                proof = {'reason': 'world_generation_changed', 'observation': current}
        if proof is None:
            guard = self.client.inspect_multiplayer_guard()
            if (guard.get('process_id') != previous['process_id']
                    or guard.get('process_start_ticks') != previous['process_start_ticks']
                    or guard.get('schema') != 'ogas.multiplayer_guard.v1'
                    or guard.get('installed') is not True):
                raise ValueError('Native AI retirement guard identity is unconfirmed')
            if guard.get('sticky_locked') is True and guard.get('write_allowed') is False:
                proof = {'reason': 'multiplayer_sticky_passthrough', 'observation': guard}
        if proof is None:
            return self.control_native_ai(release=True)
        write_new(self.provider.output / ('actor-retired-' + uuid.uuid4().hex + '.json'),
                  {'previous_control': previous, 'retirement': proof, 'native_write_performed': False})
        return None

    @_serialized
    def inspect_market_trade(self, *, direction, resource, lots, allow_pause=True):
        from iag.applications.native_discovery import PauseRequired
        from .market_intent import market_action
        from .windows_department import supported

        action = market_action(direction, resource, lots)
        if supported(self.provider):
            from iag.applications.native_discovery import query_native_actions
            return query_native_actions(self, action_type=action,
                target={'resource_key': resource, 'lots': lots}, allow_pause=allow_pause)
        tools = {row['action_type']: row for row in self.capabilities()}
        if action not in tools:
            raise ValueError('Market direction is outside Application assignment/risk/authority')
        result = {'schema': 'market_intent.v1', 'direction': direction, 'resource': resource,
                  'lots': lots, 'instances': [], 'evaluated': 0,
                  'coverage': 'exact_requested_trade_only'}
        if not tools[action]['execution_ready']:
            return {**result, 'status': 'resolver_gap', 'reason': 'invocation_path_unavailable'}
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output/('market-intent-'+uuid.uuid4().hex))
        try:
            with self.provider.using_operator(op) if owns else nullcontext(self.provider):
                frame = self._frame()
                if not frame['paused']:
                    if not allow_pause:
                        raise PauseRequired('game_not_paused')
                    if not op.pause():
                        raise ValueError('Unable to freeze authorized market query')
                frame = self._frame()
                if not allow_pause and not frame['paused']:
                    raise PauseRequired('game_not_paused')
                self.provider.world.invalidate_observations()
                self.provider.world.context['game_date'] = frame['game_date']
                try:
                    terms = self.provider.world.market_trade_terms(resource, lots)
                except ValueError as error:
                    return {**result, 'status': 'parameter_unavailable', 'reason': str(error)}
                result['trade'] = terms
                try:
                    candidate = self.provider.prepare(action_type=action,
                        country_id=self.authority.actor_country_id,
                        target={'resource_key': resource, 'lots': lots}, operator=op)
                except NativeRuleRejected as error:
                    return {**result, 'status': 'rule_not_satisfied', 'evaluated': 1,
                            'native_is_valid': False, 'reason': str(error)}
                except ValueError as error:
                    return {**result, 'status': 'resolver_gap', 'native_is_valid': None,
                            'reason': str(error)}
                after = self._frame()
                if not allow_pause and not after['paused']:
                    raise PauseRequired('game_not_paused')
                if self._snapshot(after) != self._snapshot(frame):
                    raise ValueError('Market intent crossed a state boundary; no offer issued')
                offer = self._record_offer(action, candidate, frame, tools[action],
                    {'source': 'explicit_market_intent', 'trade': terms})
                return {**result, 'status': 'native_valid', 'native_is_valid': True,
                        'evaluated': 1, 'instances': [offer]}
        finally:
            if owns:
                try:
                    if allow_pause and not self.provider.native_suspended:
                        op.resume()
                finally:
                    op.close()

    def _record_offer(self, action_type, candidate, frame, tool, sources):
        offer_id = uuid.uuid4().hex
        value = {'instance_id': offer_id, 'candidate_id': candidate.candidate_id,
            'application_id': self.authority.application_id, 'action_type': action_type,
            'parameters': candidate.target, 'parameter_sources': sources,
            'actor_country_id': candidate.actor_country_id,
            'snapshot': self._snapshot(frame).model_dump(mode='json'),
            'native_validation': candidate.validation,
            'evidence_tier': ('live_verified' if tool['verification_state'] == 'live_verified'
                else 'execution_observed' if tool['execution_observed'] else 'native_valid')}
        write_new(self.offers/(offer_id+'.json'), value)
        public = {key: item for key, item in value.items() if key != 'native_validation'}
        if action_type in {'start_research', 'stop_research'} and sources.get('strategy') == 'native_domain':
            public['parameter_semantics'] = {
                'decision_owner': 'Economy Department',
                'technology_id': 'Proposed action target, not the observed current selection',
                'expected_current_technology_id': 'Save-backed executor guard, unpopulated on this Native-domain offer; current selection comes from research state',
            }
        public['native_validation'] = {key: candidate.validation.get(key) for key in (
            'status', 'native_is_valid', 'world_identity', 'country_id',
            'game_date_before', 'game_date_after', 'native_reason', 'decision_frame')}
        public['validation_evidence_id'] = candidate.candidate_id
        return public

    @_serialized
    def search_construction_candidates(self, *, resource, objective='balanced', limit=DEFAULT_OFFER_LIMIT):
        from .construction_search import (
            present_search,
            search_candidates,
            validate_selected_positions,
        )

        if 'build_building' not in {r['action_type'] for r in self.capabilities()}:
            raise ValueError('Construction is outside Application assignment/risk/authority')
        if self.construction_rules is None and self.construction_rules_config is None:
            return {'schema':'construction_search.v1', 'status':'rule_source_unavailable', 'instances':[],
                    'coverage':{'ranking_complete':False, 'search_complete':False}}
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output/('construction-'+uuid.uuid4().hex))
        manager = self.provider.using_operator(op) if owns else nullcontext(self.provider)
        try:
            with manager, ExitStack() as stack:
                if self.construction_rules is None:
                    from iag.rules.service import RuleService
                    rules = stack.enter_context(RuleService.from_config(self.construction_rules_config))
                else:
                    rules = self.construction_rules() if callable(self.construction_rules) else self.construction_rules
                frame = self._frame()
                domain = self.provider.native_domain_provider
                if domain is None or domain.command_for_action('build_building') != 'add_buildable_to_queue_command':
                    return {'schema':'construction_search.v1', 'status':'native_selector_unavailable',
                            'instances':[], 'coverage':{'search_complete':False, 'ranking_complete':False,
                                                       'validation_attempts':0}}
                if not frame['paused'] and not op.pause():
                    raise ValueError('Cannot freeze construction search')
                frame = self._frame()
                world = self.provider.world
                world.invalidate_observations()
                resources = set(world.definitions('CStrategicResource'))
                positions = world.construction_positions(self.authority.actor_country_id)
                result = search_candidates(resource=resource, objective=objective, limit=limit,
                    resources=resources, positions=positions, rules=rules,
                    validate=None, recorded_binding=self.construction_binding,
                    validate_many=lambda selected:validate_selected_positions(selected, self.available_instances))
                if (self._snapshot(self._frame()) != self._snapshot(frame)
                        or world.construction_positions(self.authority.actor_country_id) != positions):
                    raise ValueError('Construction search crossed a state boundary; no result offered')
                if self.construction_queue_source is not None:
                    from .construction_search import annotate_queue_context
                    annotate_queue_context(result, self.construction_queue_source(self.authority.actor_country_id))
                if getattr(self, "department_snapshot_source", None) is not None:
                    from .construction_cost import annotate_construction_cost, cost_context

                    actor = self.authority.actor_country_id
                    saved = self.department_snapshot_source(actor)
                    if saved and saved.same_version:
                        annotate_construction_cost(result, cost_context(
                            saved.snapshot.index, actor, saved.visible, rules.load_plan))
                scope = {'snapshot':self._snapshot(frame).model_dump(mode='json'),
                         'authority':self.authority.model_dump(mode='json'), 'campaign':self.campaign_id}
                record = {'scope':scope, 'result':result}
                while True:
                    # Random query namespace, not a hash or a counter reused by another session.
                    sequence = secrets.token_urlsafe(12)
                    try:
                        write_new(self.instance_pages/f'construction-{sequence}.json',record)
                        break
                    except FileExistsError:
                        continue
                return present_search(result, sequence)
        finally:
            if owns:
                try:
                    if not self.provider.native_suspended:
                        op.resume()
                finally:
                    op.close()

    @_serialized
    def resolve_instance_reference(self, reference, *, receipt_only=False):
        if not isinstance(reference, str) or not reference.startswith('B'):
            return reference
        match = re.fullmatch(r'B([A-Za-z0-9_-]{16})\.([1-9][0-9]*)', reference)
        if not match:
            raise ValueError('Invalid construction reference')
        record = json.loads((self.instance_pages/f'construction-{match[1]}.json').read_text(encoding='utf-8'))
        scope = record['scope']
        if scope['campaign'] != self.campaign_id or scope['authority'] != self.authority.model_dump(mode='json'):
            raise ValueError('Construction reference authority scope changed')
        try:
            handle = record['result']['instances'][int(match[2])-1]['instance_id']
        except IndexError as error:
            raise ValueError('Unknown construction reference') from error
        if receipt_only:
            return handle
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client,self.provider.context,
            self.provider.sdk,self.provider.output/('construction-reference-'+uuid.uuid4().hex))
        try:
            with self.provider.using_operator(op) if owns else nullcontext(self.provider):
                if scope['snapshot'] != self._snapshot(self._frame()).model_dump(mode='json'):
                    raise ValueError('Construction reference belongs to another snapshot/world')
        finally:
            if owns:
                op.close()
        return handle

    @_serialized
    def available_instances(self, action_type, *, caller_values=None, offset=0, limit=4, budget=32,
                            continuation=None, indices=None, allow_pause=True):
        if (type(limit) is not int or not 1 <= limit <= 16 or type(offset) is not int or offset < 0
                or type(budget) is not int or not 1 <= budget <= 256):
            raise ValueError('Invalid available-instance limit')
        tools = {row['action_type']: row for row in self.capabilities()}
        if not isinstance(action_type, str) or action_type not in tools:
            raise ValueError('Action is outside Application assignment/risk/authority. '
                'Call inspect_native_capabilities for this Application and use an exact action_type, '
                'not a workflow or query name. Current assigned action_type values: '
                + json.dumps(sorted(tools)) + '. Assignment is not current native legality; '
                'query instances before planning a submission.')
        if action_type == 'move_fleet' and self.windows_fleet_source is not None:
            from .native_windows import is_windows_session
            if is_windows_session(self.provider.context):
                from iag.applications.native_discovery import query_native_actions
                return query_native_actions(self, action_type=action_type, caller_values=caller_values, limit=limit)
        domain = self.provider.native_domain_provider
        native_command = (domain.command_for_action(action_type)
            if callable(getattr(domain, 'command_for_action', None)) else None)
        if not tools[action_type]['execution_ready'] and native_command is None:
            return self._instance_result(action_type, {'status': 'resolver_gap', 'instances': [], 'reason': 'invocation_path_unavailable'})
        prototypes = [c for _, c in self.store.contracts() if c.tool.action_type == action_type]
        if not prototypes and native_command is None:
            return self._instance_result(action_type, {'status': 'resolver_gap', 'instances': [], 'reason': 'promoted_contract_missing'})
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output / ('query-' + uuid.uuid4().hex))
        manager = self.provider.using_operator(op) if owns else nullcontext(self.provider)
        try:
            with manager:
                frame = self._frame()
                if not frame['paused']:
                    if not allow_pause:
                        raise ValueError('The authorized invocation window is no longer paused')
                    if not op.pause():
                        raise ValueError('Unable to freeze authorized invocation window')
                frame = self._frame()
                if not allow_pause and not frame['paused']:
                    raise ValueError('The authorized invocation window is no longer paused')
                self.provider.world.context['game_date'] = frame['game_date']
                self.provider.world.invalidate_observations()
                native_page = None
                try:
                    if native_command is not None or all(c.construction_source == 'native_domain' for c in prototypes):
                        domain = self.provider.native_domain_provider
                        if domain is None or not callable(getattr(domain, 'candidate_page', None)):
                            raise InstanceSourceGap('native_domain_candidate_enumerator_unavailable')
                        if caller_values:
                            raise ValueError('Native-domain pages derive their semantic inputs from the native enumerator')
                        try:
                            arguments = {'country_id':self.authority.actor_country_id, 'offset':offset, 'budget':budget,
                                'limit':limit, 'output':self.provider.output/'native-domain-pages'}
                            if indices is not None and native_command is None:
                                raise ValueError('Explicit indices require a Runtime native-domain enumerator')
                            native_page = (domain.command_candidate_page(command=native_command, **arguments,
                                    **({'indices': tuple(indices)} if indices is not None else {}))
                                if native_command is not None else domain.candidate_page(action_type=action_type, **arguments))
                        finally:
                            self.provider.native_suspended |= domain.native_suspended
                        page = {'targets':[c.target for c in native_page['candidates']],
                            'target_sources':native_page['sources'],
                            'variant_gaps':([native_page['service_gap']] if native_page.get('service_gap') else []),
                            'domain_sizes':{'native_domain':native_page['candidate_count']},
                            'domain_truncated':{'native_domain':native_page['next_offset'] is not None},
                            'total_combinations':native_page['candidate_count'],
                            'domain_status':native_page.get('domain_status'),
                            'domain_complete':native_page.get('domain_complete', False)}
                    else:
                        query_scope = {'action_type':action_type,'caller_values':caller_values or {},
                            'authority':self.authority.model_dump(mode='json'),'campaign_id':self.campaign_id,
                            'variants':[{'id':self.store.variant_identity(c),'tool':c.tool.model_dump(mode='json'),
                                'fixed':[b.model_dump(mode='json') for b in c.bindings
                                    if b.field != c.actor_field and b.field not in c.parameter_fields.values()]}
                                for c in sorted(prototypes,key=self.store.variant_order)]}
                        query_scope = json.loads(canonical(query_scope))
                        domain = None
                        if continuation is not None:
                            if not isinstance(continuation,str) or not re.fullmatch('[0-9a-f]{32}',continuation):
                                raise ValueError('Invalid instance-query continuation')
                            try:
                                previous = json.loads((self.instance_pages/(continuation+'.json')).read_text(encoding='utf-8'))
                            except FileNotFoundError as error:
                                raise InstanceSourceGap('instance_query_continuation_not_found') from error
                            if previous['scope'] != query_scope or previous['next_offset'] != offset:
                                raise ValueError('Instance-query continuation scope or position differs')
                            domain = previous['domain_sha256']
                        snapshot = self.provider.candidate_snapshot(prototypes[0].command_name,
                            self.authority.actor_country_id,op,frame)
                        page = current_variant_targets(NativeCandidateService(self.store.recipe),snapshot,prototypes,
                            self.authority.actor_country_id, caller_values=caller_values, offset=offset, budget=budget,
                            continuation_domain=domain)
                except InstanceSourceGap as error:
                    return self._instance_result(action_type, {'status': 'resolver_gap', 'reason': str(error), 'instances': []})
                instances, rejected = [], []
                scanned = 0
                def prepared_targets():
                    if native_page is not None:
                        yield from zip(page['targets'],native_page['candidates'],strict=True)
                        return
                    targets = page['targets']
                    batching = (callable(getattr(self.provider, 'prepare_many', None))
                        and getattr(op.catalog, 'request_pipeline_limit', 1) > 1)
                    semantic_limit = getattr(op.catalog, 'semantic_validation_batch_limit', 0) if batching else 0
                    width = min(semantic_limit, len(targets), 16) if semantic_limit else min(limit, 8) if batching else 1
                    if not targets:
                        return
                    for start in range(0, len(targets), width):
                        selected = targets[start:start + width]
                        if batching:
                            results = self.provider.prepare_many(action_type=action_type,
                                country_id=self.authority.actor_country_id, targets=selected, operator=op,
                                parameter_witnesses=[(row,snapshot) for row in page['candidate_tuples'][start:start+width]])
                        else:
                            try:
                                results = [self.provider.prepare(action_type=action_type,
                                    country_id=self.authority.actor_country_id, target=selected[0], operator=op,
                                    parameter_witness=(page['candidate_tuples'][start],snapshot))]
                            except ValueError as error:
                                results = [error]
                        yield from zip(selected, results, strict=True)
                        if self.provider.native_suspended:
                            break

                for target, candidate in prepared_targets():
                    scanned += 1
                    if isinstance(candidate, Exception):
                        rejected.append({'target': target, 'reason': str(candidate)[:500],
                                         'native_rule_false': isinstance(candidate, NativeRuleRejected)})
                        continue
                    instances.append(self._record_offer(action_type, candidate, frame,
                        tools[action_type], page['target_sources'][scanned-1]))
                    if len(instances) == limit:
                        break
                next_offset, next_continuation = None, None
                if native_page is not None:
                    rejected.extend(native_page['rejected'])
                    scanned = native_page['evaluated']
                    next_offset = native_page['next_offset']
                else:
                    # Advance over exactly the consumed generated tuples, not
                    # the whole page when the offer limit stopped preparation.
                    next_offset = (page['target_positions'][scanned-1]+1
                        if scanned and scanned < len(page['targets']) else page['next_offset'])
                    if next_offset is not None and page['continuation_domain'] is not None:
                        next_continuation = uuid.uuid4().hex
                        write_new(self.instance_pages/(next_continuation+'.json'), {
                            'scope':query_scope,'next_offset':next_offset,
                            'domain_sha256':page['continuation_domain'],
                            'origin_snapshot':snapshot.graph.snapshot_identity().__dict__,
                            'semantics':'enumeration_position_only; fresh graph and native validation required'})
                technical = (bool(page['variant_gaps']) or any(not r['native_rule_false'] for r in rejected)
                             or native_page is None and not instances and not page.get('domain_complete'))
                return self._instance_result(action_type, {'status': 'native_valid' if instances else
                    'resolver_gap' if technical else 'rule_not_satisfied',
                    'reason': 'native_preparation_gap' if technical and not instances else '',
                    'instances': instances, 'rejected': rejected, 'domain_sizes': page['domain_sizes'],
                    'domain_truncated': page.get('domain_truncated', {}),
                    'variant_gaps':page['variant_gaps'],
                    'next_offset':next_offset, 'continuation':next_continuation,
                    'domain_status':page.get('domain_status'),
                    'domain_complete':page.get('domain_complete'),
                    'evaluated': scanned, 'native_is_valid_is_final_authority': True})
        finally:
            if owns:
                try:
                    if allow_pause and not self.provider.native_suspended:
                        op.resume()
                finally:
                    op.close()

    def _instance_result(self, action_type, result):
        from .capability_gaps import CapabilityGapLedger
        from .native_sdk import catalog_fingerprint
        path = self.store.path.with_name(self.store.path.stem+'.gaps-'+catalog_fingerprint(self.provider.sdk)+'.sqlite')
        ledger = CapabilityGapLedger(path, self.provider.sdk)
        assessment = {'origin': 'play_root', 'status': result['status'],
            'reason': result.get('reason', ''), 'actor_country_id': self.authority.actor_country_id,
            'world_identity': self.store.context.world_identity,
            'game_date': self.provider.world.context.get('game_date'),
            'application_id': self.authority.application_id, 'assigned': True,
            'current_native_valid_instances': len(result.get('instances', ())),
            'action_type': action_type}
        for _, prototype in self.store.contracts():
            if prototype.tool.action_type == action_type:
                ledger.observe(prototype.command_name, assessment, provenance={
                    'source': 'play-root/'+self.campaign_id+'/'+action_type,
                    'sha256': hashlib.sha256(canonical(result).encode()).hexdigest()})
        ledger.refresh(contracts=self.store.contracts(), quarantines=self.store.command_quarantines())
        if self.evidence_enricher is None:
            return result
        return self.evidence_enricher(result)

    @_serialized
    def inspect_receipt(self, *, instance_id=None, request_id=None):
        if (instance_id is None) == (request_id is None):
            raise ValueError('Select one instance handle or request ID')
        if instance_id is None:
            if not isinstance(request_id, str) or re.fullmatch('play-([0-9a-f]{32})', request_id) is None:
                raise ValueError('Receipt is outside this Application offer namespace')
            instance_id = request_id[5:]
        elif isinstance(instance_id, str) and instance_id.startswith('B'):
            instance_id = self.resolve_instance_reference(instance_id, receipt_only=True)
        return self.execute_recorded_instance(instance_id)

    def current_policy_target(self, target):
        """Resolve the policy member from the effective rules for this decision window."""
        date = self.client.inspect_campaign_identity().get("date")
        source = getattr(self, "department_snapshot_source", None)
        saved = source(self.authority.actor_country_id) if source and date else None
        if saved is None or saved.visible["game_date"] != date:
            raise ValueError("Policy quotation requires a current scoped save and its effective rules.")
        resolved = saved.policy_target(target["policy_group_key"], target["policy_option_key"])
        if "policy_option_index" in target and target["policy_option_index"] != resolved["policy_option_index"]:
            raise ValueError("Policy option index differs from the effective rules for this window.")
        return resolved

    def windows_save_basis(self, candidate):
        """Record pre-Post save evidence while the operator holds the decision window."""
        import zipfile

        date = self.client.inspect_campaign_identity().get("date")
        basis = {"posted_save_game_date": date}
        from .department_actions import DEPARTMENT_ACTIONS
        action = candidate.tool.action_type
        from .product_actions import department_actions, hook
        descriptions = department_actions()
        from .product_actions import PRODUCT_ACTIONS
        description = PRODUCT_ACTIONS.get(action)
        if description and description.route in {"windows_managed_pending", "native_domain"}:
            source = getattr(self, "department_snapshot_source", None)
            saved = source(candidate.actor_country_id) if source and date else None
            if saved and saved.same_version and saved.visible["game_date"] == date:
                basis["department_effect_basis"] = hook(description.effect_basis)(
                    action, candidate.target, candidate.actor_country_id, saved,
                    save_sha256=saved.visible["snapshot_id"])
            return basis
        if action in DEPARTMENT_ACTIONS:
            from .department_save_effects import capture_department_effect_basis
            source = getattr(self, "department_snapshot_source", None)
            saved = source(candidate.actor_country_id) if source and date else None
            if saved and saved.same_version and saved.visible["game_date"] == date:
                proof = {"save_sha256": saved.visible["snapshot_id"]}
                if action == "activate_accord":
                    proof["native_bindings"] = [b.model_dump(mode="json") for b in candidate.bindings]
                if action == "sell_specimen":
                    state = candidate.validation.get("native_cost_state") or {}
                    if state.get("schema") == "ogas.science_next_sale_credit.v1":
                        proof["quoted_credit_native_fixed"] = state.get("credit_native_fixed")
                if action == "dismantle_megastructure_module":
                    state = candidate.validation.get("native_cost_state") or {}
                    if state.get("schema") == "ogas.megastructure_refund.v1":
                        proof["quoted_refund_native_fixed"] = state.get("refund_native_fixed")
                if action == "select_event_option":
                    proof.update(candidate.construction_evidence.get("event_choice", {}))
                    if candidate.construction_source == "windows_player_event":
                        proof["human_id"] = candidate.validation["event_quote"]["native_validation"]["human"]
                        proof["managed_empire"] = candidate.validation["event_quote"]["native_validation"].get("managed_empire") is True
                if action in descriptions:
                    basis["department_effect_basis"] = hook(descriptions[action].effect_basis)(
                        action, candidate.target, candidate.actor_country_id, saved, **proof)
                else:
                    basis["department_effect_basis"] = capture_department_effect_basis(
                        action, candidate.target, candidate.actor_country_id, saved.snapshot.index, **proof)
            return basis
        if candidate.tool.action_type != "build_building":
            return basis
        try:
            queue = self.construction_queue_source(candidate.actor_country_id)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            queue = None
        baseline = None
        if date and queue and queue["observed_game_date"] == date:
            colony = queue["colonies"].get(candidate.target["colony_id"], {})
            baseline = colony.get("queued_by_building", {}).get(candidate.target["building_id"], 0)
        return {**basis, "baseline_queued": baseline}

    def execute_recorded_instance(self, instance_id, *, request_id=None):
        """Durable Broker projection; interrupted Posts may inspect their original ticket."""
        action = self._offer_action(instance_id, request_id)
        found, saved = self.store.broker_result(action.request_id, self.broker._execution_fingerprint(action))
        if not found:
            raise ValueError('No execution reservation for this offer')
        from .windows_department import COMMANDS, supported
        if action.action_type in COMMANDS and supported(self.provider):
            from .windows_dispatch_recovery import recover
            if recover(self, action, saved):
                _, saved = self.store.broker_result(action.request_id, self.broker._execution_fingerprint(action))
        return self.broker._native_receipt(action, self.store, saved)

    @_serialized
    def verify_movement_instance(self, instance_id, *, request_id=None):
        """Read a current arrival observation only for this Application's dispatched intent."""
        from iag.applications.native_discovery import _window
        from .native_windows import is_windows_session
        if is_windows_session(self.provider.context):
            return None  # The Windows compiled move settles from a later save.
        action = self._offer_action(instance_id, request_id)
        outcome = self.execute_recorded_instance(instance_id, request_id=action.request_id)
        if outcome.outcome_tier not in {'dispatched', 'effect_verified'} or action.action_type not in {
                'move_fleet', 'native_queue_fleet_order_command'}:
            return None
        domain = self.provider.native_domain_provider
        if domain is None:
            return None
        with _window(self):
            return domain.reconcile_movement(action.request_id)

    def _offer_action(self, instance_id, request_id=None):
        if not isinstance(instance_id, str) or re.fullmatch('[0-9a-f]{32}', instance_id) is None:
            raise ValueError('Invalid server-issued instance handle')
        offer = json.loads((self.offers/(instance_id+'.json')).read_text(encoding='utf-8'))
        # Rebuild only the typed action, not parameters or live legality.
        candidate = self.store.get(offer['candidate_id'])
        try:
            spec = self.broker.registry.get(candidate.tool.action_type, candidate.tool.action_version)
        except KeyError:
            target = _runtime_target_model(candidate.tool).model_validate(offer['parameters'])
        else:
            # The Broker preserves reviewed semantic models when overlaying a
            # recovered tool. Reuse that model, including optional guard fields.
            target = spec.validate_target(offer['parameters'])
        return PreparedAction(request_id=request_id or ('play-'+instance_id), action_intent_id=instance_id,
            application_id=self.authority.application_id, action_type=offer['action_type'], target=target,
            candidate=CandidateIdentity.for_target(offer['candidate_id'], target),
            source_snapshot=SourceSnapshot.model_validate_json(json.dumps(offer['snapshot'])), authority=self.authority)

    @_serialized
    def execute_instance(self, instance_id, *, request_id=None, execution_scope=None):
        if execution_scope is not None:
            from .execution_scope import session_scope

            current = session_scope(self.provider.context, self.campaign_id)
            if (execution_scope.source.kind != "external_token"
                    or execution_scope.model_copy(update={"source": current.source}) != current):
                raise ValueError("External execution scope changed")
        construction_reference = instance_id if isinstance(instance_id, str) and instance_id.startswith('B') else None
        if construction_reference:
            instance_id = self.resolve_instance_reference(construction_reference, receipt_only=True)
        action = self._offer_action(instance_id, request_id)
        if execution_scope is not None and execution_scope.kind == "local_player":
            from .managed_pending_product import descriptions as pending_descriptions

            if action.action_type in pending_descriptions():
                return self.broker._result(action, "rejected", error="desktop_action_requires_platform",
                    evidence={"outcome_tier": "rejected_before_post"})
        offer = json.loads((self.offers / (instance_id + '.json')).read_text(encoding='utf-8'))
        # Durable truth is checked by the Broker before any live snapshot query.
        recorded, _ = self.store.broker_result(action.request_id, self.broker._execution_fingerprint(action))
        if recorded:
            return self.broker.execute(action)
        if construction_reference:
            self.resolve_instance_reference(construction_reference)
        owns = self.provider._operator is None
        op = self.provider._operator or self.provider.operator_factory(self.client, self.provider.context,
            self.provider.sdk, self.provider.output / ('play-' + uuid.uuid4().hex))
        manager = self.provider.using_operator(op) if owns else nullcontext(self.provider)
        try:
            with manager:
                self.provider.world.invalidate_observations()
                frame = (self._frame(allow_unauthorized_running=True) if execution_scope is not None
                         else self._frame())
                if execution_scope is not None and frame.get("paused") is not True:
                    return self.broker._result(action, "rejected", error="game_not_paused",
                        evidence={"outcome_tier": "rejected_before_post"})
                try:
                    self.broker._validate_action(action)
                except (ValueError, ExecutionBrokerError) as error:
                    return self.broker._result(action, 'rejected', error=str(error),
                        evidence={'outcome_tier': 'rejected_before_post'})
                if not frame['paused'] and not op.pause():
                    raise ValueError('Unable to freeze execution window')
                if action.action_type == "set_empire_policy" and "policy_option_index" in offer["parameters"]:
                    try:
                        self.current_policy_target(offer["parameters"])
                    except ValueError as error:
                        return self.broker._result(action, "rejected", error=str(error),
                            evidence={"outcome_tier": "rejected_before_post"})
                if str(frame['game_date']) != action.source_snapshot.game_date:
                    if execution_scope is not None:
                        return self.broker._result(action, "rejected", error="quote_expired",
                            evidence={"outcome_tier": "rejected_before_post"})
                    if (self.store.get(action.candidate.candidate_id).construction_source in {'windows_compiled_move', 'windows_player_event', 'windows_managed_pending'}
                            or self.store.get(action.candidate.candidate_id).scope == 'windows_department_exact'
                            or self.store.get(action.candidate.candidate_id).scope.startswith('windows_department_exact:')):
                        return self.broker._result(action, 'rejected', error='Fleet offer is from an earlier decision window.',
                            evidence={'outcome_tier': 'rejected_before_post'})
                    self.provider.world.context['game_date'] = self._frame()['game_date']
                    try:
                        self.provider.prepare(action_type=action.action_type,
                            country_id=self.authority.actor_country_id, target=offer['parameters'], operator=op)
                    except ValueError as error:
                        return self.broker._result(action, 'rejected', error=str(error),
                            evidence={'outcome_tier': 'rejected_before_post', 'date_reprepared': True})
                if (action.action_type == "build_building"
                        and getattr(self.provider.native_domain_provider, "windows_save_basis", None)):
                    target = offer["parameters"]
                    for row in self.store.pending():
                        prior = self.store.get(row["candidate_id"])
                        if (prior.tool.action_type == "build_building"
                                and all(prior.target[key] == target[key] for key in ("colony_id", "building_id"))):
                            return self.broker._result(action, "rejected",
                                error="A matching construction order is still awaiting save evidence.",
                                evidence={"outcome_tier": "rejected_before_post"})
                self.control_native_ai()
                return self.broker.execute(action)
        finally:
            self.provider.world.invalidate_observations()
            if owns:
                try:
                    if execution_scope is None and not self.provider.native_suspended:
                        op.resume()
                finally:
                    op.close()


def build_native_play_service(config, application_id, permissions):
    """Platform-owned configuration, never model-supplied authority or paths."""
    from .native_runtime import NativeRuntimeClient
    from .capability_provider import capability_context

    from .native_windows import RuntimeWorld, WindowsPlayOperator, is_windows_session, windows_sdk

    context = json.loads(Path(config['native_capability_session_path']).read_text(encoding='utf-8'))
    windows = is_windows_session(context)
    # Windows: the runtime holds the SDK; the session file names its build.
    sdk = (windows_sdk(context['build_id']) if windows else
           json.loads(Path(config['native_capability_sdk_path']).read_text(encoding='utf-8')))
    store = NativeCapabilityStore(config['native_capability_ledger_path'], capability_context(context, sdk))
    client = NativeRuntimeClient(config.get('native_runtime_endpoint'),
        timeout_seconds=float(config.get('native_runtime_timeout_seconds', 20)))
    platform = ({'world': RuntimeWorld(client, context), 'operator_factory': WindowsPlayOperator}
                if windows else {})
    provider = NativePlayProvider(client, context, sdk, store, config['native_capability_evidence_path'],
        assignments=config.get('native_capability_assignments', {}), **platform)
    # Windows has no process view to map a technology to its area; the game's
    # definitions do. Linux keeps its evidence-based mapping.
    provider.enable_native_domain(**({'area_for': lambda technology, *_: platform['world'].technology_area(technology)}
                                     if windows else {}))
    tools = provider.manifest(client.describe_tools()).tools
    granted = permissions.get('action_types', ())
    actions = tuple(tool.action_type for tool in tools if tool.application_id == application_id
                    and ('*' in granted or tool.action_type in granted))
    authority = ExecutionAuthority(application_id=application_id,
        execution_authorized=permissions.get('execution_authorized') is True,
        granted_action_types=actions, actor_country_id=permissions['country_id'],
        allowed_risk_classes=tuple(ActionRisk(risk) for risk in permissions.get('risk_classes', ())),
        permission_revision=int(permissions.get('revision', 0)))
    service = NativePlayService(provider, authority, campaign_id=config['native_capability_campaign_id'])
    if config.get('rules'):
        service.construction_rules_config = config
    service.construction_binding = dict(config.get('candidate_evidence_binding') or {})
    return service
