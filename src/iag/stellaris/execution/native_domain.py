"""Shared native-domain enumeration and execution; no research-tool imports."""
from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import hashlib
import json
import re
import time
import uuid
from pathlib import Path

from .native_capabilities import (
    CapabilityPhase,
    NativeCapability,
    NativeCapabilityStore,
    candidate_identity,
    canonical,
)
from .native_operations import (
    CaptureWindow,
    UncertainEffect,
    evidence_levels,
    native_provider_page,
)
from .native_runtime import (
    NativeCommandValidation,
    NativeProbeBinding,
    NativeRecoveredCommandCatalog,
    NativeRuntimeOutcome,
    NativeRuntimeParameter,
    NativeRuntimePrePostRejection,
    NativeRuntimeResponse,
    NativeRuntimeTool,
    NativeValidationNotStarted,
)


def active_order_parameters():
    return tuple(NativeRuntimeParameter(name=name, parameter_type='uint32', required=True,
        description=description, minimum=0, maximum=0xFFFFFFFE) for name, description in (
            ('fleet_id', 'Current controlled fleet full reference.'),
            ('destination_system_id', 'Requested target system. Catapult landing is not guaranteed in this system.'))) + (
        NativeRuntimeParameter(name='movement_mode', parameter_type='string', required=True,
            maximum_length=8, description='Explicit active movement: jump or catapult. Replaces current orders; native readiness, target and queue validity are rechecked.'),)


def building_parameters():
    return (
        NativeRuntimeParameter(name="colony_id", parameter_type="uint32", required=True,
            description="Owned colony id.", minimum=0, maximum=0xFFFFFFFF),
        NativeRuntimeParameter(name="zone_id", parameter_type="uint32", required=True,
            description="Native legal zone id.", minimum=0, maximum=0xFFFFFFFF),
        NativeRuntimeParameter(name="building_id", parameter_type="string", required=True,
            description="Native building definition key.", maximum_length=160),
    )


def research_parameters():
    return (
        NativeRuntimeParameter(name="area", parameter_type="string", required=True,
            description="Research area.", maximum_length=16),
        NativeRuntimeParameter(name="technology_id", parameter_type="string", required=True,
            description="Current native research technology key.", maximum_length=160),
    )


class NativeDomainProvider:
    """Bridge native-domain research candidates to the common capability store.

    Discovery, revalidation and submission all use the existing research
    session request path. Effect observation comes from the runtime's own
    read-only status payload; this class never reads game process memory.
    """

    def __init__(self, client, store: NativeCapabilityStore, *, operator=None,
                 state_reader=None, token: str, area_for=None,
                 effect_reader=None, effect_checker=None,
                 effect_timeout_seconds: float = 3.0):
        self.client = client
        self.store = store
        self.operator = operator
        self.binding_catalog = None
        self.state_reader = state_reader or (operator.status if operator is not None else None)
        if self.state_reader is None:
            raise ValueError("Research provider needs an operator or state reader")
        if re.fullmatch(r"[0-9a-f]{64}", token) is None:
            raise ValueError("Research provider requires the bound session token")
        self.token = token
        self.area_for = area_for or self._area_from_evidence
        self._custom_effect_reader = effect_reader is not None
        self.effect_reader = effect_reader or (lambda candidate: self._state(candidate.actor_country_id))
        self.effect_checker = effect_checker or self.effect_matches
        self.effect_timeout_seconds = max(0.0, min(float(effect_timeout_seconds), 10.0))
        self.native_suspended = False
        self.windows_save_basis = None
        self.live_research_source = None

    def manifest(self, compiled):
        return self.store.manifest(compiled)

    def add_discovery_tools(self, manifest):
        """Advertise reviewed queries independently of transient legal instances."""
        present = {t.action_type for t in manifest.tools}
        catalog = self._candidate_catalog()
        tools = list(manifest.tools)
        if ('build_building' not in present and
                'add_buildable_to_queue_command' in catalog.native_candidate_commands):
            tools.append(NativeRuntimeTool(action_type='build_building', action_version=1,
                application_id='economy_governance', risk_class='state_change',
                description='Search for an ordinary building. An executable offer requires a fresh native-valid target.',
                verification_state='build_validation_pending', parameters=building_parameters(),
                source='sdk_recovered', execution_available=False,
                verification_scope='ordinary_new_building', candidate_validation_required=True))
        if ('start_research' not in present and
                'research_technology_command' in catalog.native_candidate_commands):
            tools.append(NativeRuntimeTool(action_type='start_research', action_version=1,
                application_id='economy_governance', risk_class='state_change',
                description='Search for a technology to research. An executable offer requires a fresh native-valid target.',
                verification_state='build_validation_pending', parameters=research_parameters(),
                source='sdk_recovered', execution_available=False,
                verification_scope='research_state', candidate_validation_required=True))
        if 'native_queue_fleet_order_command' not in present and catalog.native_fleet_order_target_version == 1:
            tools.append(NativeRuntimeTool(action_type='native_queue_fleet_order_command', action_version=1,
                application_id='fleet_operations', risk_class='state_change',
                description='Query an explicit jump or catapult target. Current native validation is required before execution.',
                verification_state='build_validation_pending', parameters=active_order_parameters(),
                source='sdk_recovered', execution_available=False,
                verification_scope='controlled_fleet_owned_active_order', candidate_validation_required=True))
        return manifest.model_copy(update={'tools':tuple(tools)})

    def validate_action(self, action):
        candidate = self.store.get(action.candidate.candidate_id)
        if (candidate.tool.action_type != action.action_type
                or candidate.actor_country_id != action.authority.actor_country_id
                or canonical(candidate.target) != canonical(action.target.model_dump(mode="json"))):
            raise ValueError("Broker candidate identity or current parameters changed")
        if any(p.get("candidate_id") == candidate.candidate_id for p in self.store.pending()):
            raise ValueError("Candidate has an unresolved execution outcome")
        if candidate.phase not in {CapabilityPhase.NATIVE_VALID, CapabilityPhase.EXECUTION_OBSERVED, CapabilityPhase.LIVE_VERIFIED}:
            raise ValueError("Candidate requires native validation or pending reconciliation")

    def prepare(self, *, action_type, country_id, target):
        """Resolve caller inputs through the same existing native Provider."""
        if action_type == 'native_queue_fleet_order_command':
            validation = self.validate_fleet_order_target(country_id=country_id, target=target)
            if validation.native_is_valid is not True:
                raise ValueError(validation.native_reason or validation.reason or 'Native active order not validated')
            return self.register(validation)
        if action_type == 'move_fleet' and self._candidate_catalog().native_movement_target_version == 1:
            validation = self.validate_movement_target(country_id=country_id, target=target)
            if validation.native_is_valid is not True:
                raise ValueError(validation.native_reason or validation.reason or 'Native movement not validated')
            return self.register(validation)
        if (action_type == 'build_building'
                and getattr(self._candidate_catalog(), 'native_building_target_version', 0) == 1
                and set(target) == {'colony_id', 'zone_id', 'building_id'}):
            # A plan carrying an exact zone is validated in that zone. The engine's
            # auto placement remains the fallback only when this exact entry is
            # unavailable, and its zone can then differ from the requested one.
            validation = self.validate_building_target(country_id=country_id, target=target)
            if validation.native_is_valid is not True:
                raise ValueError(validation.native_reason or validation.reason or 'Native building not validated')
            return self.register(validation)
        prototypes = [c for _, c in self.store.contracts()
                      if c.tool.action_type == action_type and c.construction_source == "native_domain"]
        if not prototypes:
            raise ValueError("No native-validated Provider contract for this action")
        command = prototypes[0].command_name
        catalog = self._candidate_catalog()
        if 'native_domain' in catalog.semantic_validation_sources:
            # Reuse only a search position from this invocation, never its old
            # legality. The new native row must still match the entire target.
            previous = [c for c in self.store.candidates()
                if c.construction_source == 'native_domain' and c.command_name == command
                and c.actor_country_id == country_id and canonical(c.target) == canonical(dict(target))]
            positions = sorted({c.candidate_index for c in previous})
            reasons, unevaluated = [], False
            for index in positions:
                page = self._semantic_candidate_page(catalog, command, country_id, index, 1, 1,
                    Path(self.store.path).parent/('prepare-domain-'+uuid.uuid4().hex))
                for candidate in page['candidates']:
                    if canonical(candidate.target) == canonical(dict(target)):
                        return candidate
                identities = {c.native_identity for c in previous if c.candidate_index == index and c.native_identity}
                for row in page['rejected']:
                    unevaluated |= row['status'] == 'not_started'
                    if (row.get('native_rule_false') is True
                            and row.get('candidate_identity') in identities and row.get('reason')):
                        reasons.append(row['reason'])
            if positions:
                if reasons:
                    raise ValueError('Requested native target is no longer legal. Native rejection: '
                                     + '; '.join(dict.fromkeys(reasons)))
                if unevaluated:
                    raise ValueError('Provider decision budget exhausted; requested target remains unevaluated')
                raise ValueError('Requested native target changed or is no longer legal; rediscover it')
            page = self._semantic_candidate_page(catalog, command, country_id, 0, 16, 16,
                Path(self.store.path).parent/('prepare-domain-'+uuid.uuid4().hex))
            for candidate in page['candidates']:
                if canonical(candidate.target) == canonical(dict(target)):
                    return candidate
            if any(row['status'] == 'not_started' for row in page['rejected']):
                raise ValueError('Provider decision budget exhausted; requested target remains unevaluated')
            raise ValueError('Requested arguments have no current legal native Provider candidate')
        for index in range(16):
            result = self.client.validate_recovered_command(
                request_id="prepare-domain-" + uuid.uuid4().hex, command_name=command,
                country_id=country_id, candidate_index=index, candidate_source="native_domain")
            if result.status == "call_exception":
                self.native_suspended = True
                raise UncertainEffect("Native Provider validation raised; isolate this engine")
            if result.native_is_valid is True:
                candidate = self.register(result)
                if canonical(candidate.target) == canonical(dict(target)):
                    return candidate
            if index + 1 >= result.candidate_count:
                break
        raise ValueError("Requested arguments have no current legal native Provider candidate")

    def _candidate_catalog(self):
        catalog = getattr(self.operator, 'catalog', None)
        if isinstance(catalog, NativeRecoveredCommandCatalog):
            return catalog
        if self.binding_catalog is not None:
            return self.binding_catalog
        return self.client.describe_recovered_commands(request_id='domain-page-'+uuid.uuid4().hex)

    def validate_movement_target(self, *, country_id, target, request_id=None):
        if self.native_suspended:
            raise ValueError('Native operations isolated')
        if set(target) != {'fleet_id', 'destination_system_id'}:
            raise ValueError('Exact native movement needs fleet and destination full references')
        result = self.client.validate_recovered_command(
            request_id=request_id or 'movement-target-'+uuid.uuid4().hex,
            command_name='fleet_fly_to_coordinates', country_id=country_id,
            candidate_index=0, candidate_source='native_domain',
            movement_target=(target['fleet_id'], target['destination_system_id']))
        if result.status == 'call_exception':
            self.native_suspended = True
            raise UncertainEffect('Native movement validation raised; isolate this engine')
        return result

    def validate_building_target(self, *, country_id, target, request_id=None):
        """Read-only current-time validation of a player-selected exact zone.

        The zone is never replaced by the engine's FindBestBuildingSlot choice;
        owned colony/district/zone generation relationships are resolved natively
        and native IsValid decides legality on the same shared producer lane.
        """
        if self.native_suspended:
            raise ValueError('Native operations isolated')
        if set(target) != {'colony_id', 'zone_id', 'building_id'}:
            raise ValueError('Exact native building needs colony, zone and building references')
        result = self.client.validate_recovered_command(
            request_id=request_id or 'building-target-'+uuid.uuid4().hex,
            command_name='add_buildable_to_queue_command', country_id=country_id,
            candidate_index=0, candidate_source='native_domain',
            building_target=(target['colony_id'], target['zone_id'], target['building_id']))
        if result.status == 'call_exception':
            self.native_suspended = True
            raise UncertainEffect('Native building validation raised; isolate this engine')
        return result

    def _uses_exact_building_revalidation(self, candidate) -> bool:
        """Exact-zone registered candidates revalidate through the same exact entry.

        Unprefixed enumeration candidates keep their legacy index-based revalidation;
        the submission then re-checks the identical current identity either way.
        """
        return (candidate.scope == 'ordinary_new_building'
                and candidate.native_identity.startswith('native_building.')
                and getattr(self._candidate_catalog(), 'native_building_target_version', 0) == 1)
    def command_for_action(self, action_type):
        """Select an implemented semantic decoder only if this Runtime advertises it.

        Enumeration does not require a historical positive contract. Registration
        still happens exclusively after the current native predicate succeeds.
        """
        command = {
            'start_research': 'research_technology_command',
            'stop_research': 'cancel_research_technology_command',
            'build_building': 'add_buildable_to_queue_command',
            'move_fleet': 'fleet_fly_to_coordinates',
        }.get(action_type)
        if command is None:
            return None
        return command if command in self._candidate_catalog().native_candidate_commands else None

    def validate_fleet_order_target(self, *, country_id, target, request_id=None):
        if self.native_suspended:
            raise ValueError('Native operations isolated')
        if set(target) != {'fleet_id', 'destination_system_id', 'movement_mode'}:
            raise ValueError('Exact active order needs movement_mode, fleet and destination full references')
        result = self.client.validate_recovered_command(
            request_id=request_id or 'fleet-order-'+uuid.uuid4().hex,
            command_name='queue_fleet_order_command', country_id=country_id,
            candidate_index=0, candidate_source='native_domain',
            fleet_order_target=(target['movement_mode'], target['fleet_id'], target['destination_system_id']))
        if result.status == 'call_exception':
            self.native_suspended = True
            raise UncertainEffect('Native active order validation raised; isolate this engine')
        return result

    def candidate_page(self, *, action_type, country_id, offset, budget, limit, output):
        """Expose the existing native enumerator, not an SDK-field Cartesian domain."""
        commands = {c.command_name for _, c in self.store.contracts()
                    if c.tool.action_type == action_type and c.construction_source == "native_domain"}
        if len(commands) != 1:
            raise ValueError("Native-domain action does not identify one recovered command")
        return self.command_candidate_page(command=next(iter(commands)), country_id=country_id,
            offset=offset, budget=budget, limit=limit, output=output)

    def command_candidate_page(self, *, command, country_id, offset, budget, limit, output, indices=None):
        """Watch and discovery can query the same source before a contract exists.

        ``indices`` (optional) names an explicit, non-adjacent set of up to 16 positions
        validated in one Provider frame, instead of the contiguous offset/budget range.
        """
        from iag.stellaris.execution.native_process import write_new

        if type(offset) is not int or offset < 0 or not 1 <= budget <= 256 or not 1 <= limit <= 16:
            raise ValueError("Invalid native-domain page bounds")
        if indices is not None and (type(indices) is not tuple or not 1 <= len(indices) <= 16
                or len(set(indices)) != len(indices) or any(type(i) is not int or i < 0 for i in indices)):
            raise ValueError("Explicit native-domain indices must be 1-16 unique non-negative integers")
        if self.native_suspended:
            raise ValueError("Native operations isolated")
        catalog = self._candidate_catalog()
        if command not in catalog.native_candidate_commands:
            raise ValueError('Loaded runtime has no native enumerator for this command')
        if 'native_domain' in catalog.semantic_validation_sources:
            return self._semantic_candidate_page(catalog, command, country_id, offset, budget, limit, output, indices)
        # Explicit positions (construction search) are validated one by one here;
        # runtimes with the semantic Provider page batch them in one frame instead.
        positions = list(indices) if indices is not None else None
        candidates, sources, rejected = [], [], []
        index, total, cursor = offset, None, 0
        while (cursor < len(positions) if positions is not None
               else index < offset + budget and len(candidates) < limit):
            if positions is not None:
                index, cursor = positions[cursor], cursor + 1
            request_id = "instances-domain-" + uuid.uuid4().hex
            directory = Path(output)/request_id
            directory.mkdir(parents=True, exist_ok=False)
            write_new(directory/'started.json', {'request_id':request_id, 'command_name':command,
                'country_id':country_id, 'candidate_index':index, 'candidate_source':'native_domain'})
            try:
                result = self.client.validate_recovered_command(request_id=request_id, command_name=command,
                    country_id=country_id, candidate_index=index, candidate_source="native_domain",
                    **({"bound_catalog": catalog} if getattr(catalog, "native_domain_identity", False) else {}))
            except Exception as error:
                self.native_suspended = True
                write_new(directory/'uncertain.json', {'error':type(error).__name__, 'detail':str(error),
                    'request_id':request_id, 'submitted':False, 'retry':False})
                raise
            write_new(directory/'completed.json', result.model_dump(mode='json'))
            if result.status == "call_exception":
                self.native_suspended = True
                raise UncertainEffect("Native Provider validation raised; isolate this engine")
            total = result.candidate_count
            if result.native_is_valid is True:
                try:
                    candidate = self.register(result)
                except (ValueError, KeyError, OSError) as error:
                    gap = {"candidate_index": index, "status": 'resolver_gap', "reason": str(error),
                        "native_rule_false": False, "native_is_valid": True, "candidate_identity": result.candidate_identity}
                    write_new(directory/'registration-gap.json', gap)
                    rejected.append(gap)
                    index += 1
                    if positions is None and index >= total:
                        break
                    continue
                candidates.append(candidate)
                sources.append({'strategy':'native_domain', 'candidate_index':index,
                    'native_identity':result.candidate_identity, 'request_id':request_id,
                    'semantic_projection':candidate.scope,
                    'validation_evidence':str(directory/'completed.json')})
            else:
                rejected.append({'candidate_index':index, 'status':result.status,
                    'candidate_identity':result.candidate_identity, 'native_rule_false':result.native_is_valid is False,
                    'reason':result.native_reason or result.reason})
            index += 1
            if positions is None and index >= total:
                break
        if positions is not None:
            return {'candidates':candidates, 'sources':sources, 'rejected':rejected,
                'evaluated':cursor, 'next_offset':None, 'candidate_count':total}
        return {'candidates':candidates, 'sources':sources, 'rejected':rejected,
            'evaluated':index-offset, 'next_offset':index if total is not None and index < total else None,
            'candidate_count':total}

    def _semantic_candidate_page(self, catalog, command, country_id, offset, budget, limit, output, explicit=None):
        state = self._state(country_id)
        if state.get('country_id') != country_id:
            raise ValueError('Provider page actor differs from the invocation')
        index_limit = getattr(catalog, 'native_candidate_limit', lambda _: 16)(command)
        if explicit is not None:
            if len(explicit) > catalog.semantic_validation_batch_limit or max(explicit) >= index_limit:
                raise ValueError('Explicit indices exceed the Provider batch or candidate domain')
            indices = tuple(sorted(explicit))
        else:
            indices = tuple(range(offset, min(index_limit, offset+budget, offset+catalog.semantic_validation_batch_limit)))
        if not indices:
            return {"candidates": [], "sources": [], "rejected": [], "evaluated": 0, "next_offset": None, "candidate_count": index_limit}
        Path(output).mkdir(parents=True, exist_ok=True)
        try:
            page = native_provider_page(self.client, catalog, state, command, indices, output)
        except UncertainEffect:
            self.native_suspended = True
            raise
        candidates, sources, rejected = [], [], []
        total, next_offset, evaluated = None, None, 0
        for row, result in page:
            index = row['candidate_index']
            if isinstance(result, NativeValidationNotStarted):
                if next_offset is None:
                    next_offset = index
                rejected.append({"candidate_index": index, "status": 'not_started', "reason": str(result), "native_rule_false": False})
                continue
            evaluated += 1
            total = result.candidate_count
            if result.native_is_valid is True:
                try:
                    candidate = self.register(result)
                except (ValueError, KeyError, OSError) as error:
                    from iag.stellaris.execution.native_process import write_new
                    gap = {"candidate_index": index, "status": 'resolver_gap', "reason": str(error),
                        "native_rule_false": False, "native_is_valid": True, "candidate_identity": result.candidate_identity}
                    write_new(Path(output)/(row['request_id']+'-registration-gap.json'), gap)
                    rejected.append(gap)
                    continue
                if len(candidates) < limit:
                    candidates.append(candidate)
                    sources.append({"strategy": 'native_domain', "candidate_index": index,
                        "native_identity": result.candidate_identity, "request_id": row['request_id'],
                        "semantic_projection": candidate.scope, "decision_frame": result.decision_frame.model_dump(mode='json'),
                        "validation_evidence": str(Path(output)/(row['request_id']+'-completed.json'))})
                elif next_offset is None:
                    next_offset = index
            else:
                rejected.append({"candidate_index": index, "status": result.status,
                    "candidate_identity": result.candidate_identity,
                    "native_rule_false": result.native_is_valid is False, "reason": result.native_reason or result.reason})
        if next_offset is None and total is not None and indices[-1]+1 < total:
            next_offset = indices[-1]+1
        if explicit is not None:
            next_offset = None  # an explicit set has no continuation; not_started rows are reported as such
        result = {"candidates": candidates, "sources": sources, "rejected": rejected, "evaluated": evaluated,
                      "next_offset": next_offset, "candidate_count": total}
        return self._candidate_service_page(command, country_id, page, result)

    def _candidate_service_page(self, command, country_id, observations, result):
        """Adapt one native Provider frame without decomposing its correlated rows."""
        from types import MappingProxyType

        from iag.stellaris.execution.native_candidates import (
            CandidateSnapshot,
            CommandRecipe,
            NativeCandidateService,
            NativeTupleDomain,
            RecipeEvidence,
            RecipeField,
            verify_candidate_witness,
        )
        from iag.stellaris.execution.native_instances import witness_document
        from iag.stellaris.execution.native_relation_graph import (
            GraphIdentity,
            NativeNode,
            NativeRelationGraph,
        )

        schema = self.store.relation_schema()
        observed = [value for _, value in observations if not isinstance(value, Exception)]
        if schema is None or not observed or any(value.decision_frame is None for value in observed):
            reason = 'relation_schema_missing' if schema is None else 'native_tuple_snapshot_missing'
            return dict(result, candidates=[], sources=[], domain_status='instantiation_gap:'+reason,
                        domain_complete=False, service_gap=reason)
        first = observed[0]
        frame = first.decision_frame
        context = self.store.context
        # Generation identifies each request, not the batch's physical Idle frame.
        for request, value in observations:
            if isinstance(value, Exception):
                continue
            decision = value.decision_frame
            if (value.command_name != command or value.candidate_source != 'native_domain'
                    or decision.request_id != request['request_id']
                    or value.candidate_index != request['candidate_index']
                    or value.country_id not in (None, country_id)
                    or (value.build_id, value.sdk_fingerprint, value.instance_id) !=
                       (context.build_id, context.sdk_fingerprint, context.instance_id)
                    or (decision.batch_id, decision.idle_sequence,
                        decision.world_identity, decision.game_date) !=
                       (frame.batch_id, frame.idle_sequence,
                        context.world_identity, frame.game_date)):
                raise ValueError('Native enumerator rows crossed their exact invocation frame')
        prototypes = [candidate for _, candidate in self.store.contracts()
                      if candidate.command_name == command and candidate.construction_source == 'native_domain']
        if not prototypes:
            return dict(result, candidates=[], sources=[], domain_status='instantiation_gap:recipe_missing',
                        domain_complete=False, service_gap='native_provider_semantic_contract_missing')
        prototype = prototypes[0]
        source = 'native_producer:'+command+':'+prototype.scope
        evidence = RecipeEvidence(source='producer_attestation', references=(source,
            'native_domain:'+context.build_id+':'+context.sdk_fingerprint+':'+prototype.class_name))
        roles = {'ordinary_new_building': {'colony_id':'owned', 'zone_id':'member_of'}}.get(prototype.scope, {})
        fields = tuple(RecipeField(name=b.field, native_type=b.reference_type or None, storage_kind=b.storage_kind,
            role='actor' if b.field == prototype.actor_field else roles.get(b.field, 'unconstrained'),
            source='actor' if b.field == prototype.actor_field else 'native_enumerator',
            evidence=() if b.field == prototype.actor_field else (evidence,)) for b in prototype.bindings)
        previous = self.store.recipe(command)
        recipe = CommandRecipe(command=command, build=schema.build, sdk=schema.sdk,
            relation_schema_sha256=schema.sha256, version=previous.version if previous else 1,
            fields=fields, native_tuple_source=source)
        if previous is None or previous.sha256 != recipe.sha256:
            if previous is not None:
                recipe = recipe.model_copy(update={'version':previous.version+1})
            self.store.put_recipe(recipe)
        identity = GraphIdentity(context.world_identity, context.instance_id, frame.game_date,
                                 frame.idle_sequence, schema.build, schema.sdk, schema.sha256)
        actor = NativeNode('CCountry', country_id)
        # No graph edges are fabricated for a semantic native enumerator. Its
        # complete row is the witness; ordinary relation consumers still need D2.
        graph = NativeRelationGraph(identity, actor, MappingProxyType({}), MappingProxyType({}), (), (actor,))
        names = tuple(f.name for f in fields)
        rows, by_row = [], {}
        for candidate, provenance in zip(result['candidates'], result['sources'], strict=True):
            if candidate.actor_country_id != country_id:
                raise ValueError('Native tuple actor differs from the requested actor')
            bindings = {b.field:b for b in candidate.bindings}
            if set(bindings) != set(names):
                raise ValueError('Native tuple fields differ from the semantic contract')
            row = tuple(NativeNode(bindings[name].reference_type, bindings[name].value)
                        if bindings[name].storage_kind == 'ref' else
                        bindings[name].text_value if bindings[name].storage_kind in {'definition_pointer','string','native_text_value'}
                        else bool(bindings[name].value) if bindings[name].storage_kind == 'bool'
                        else bindings[name].value for name in names)
            if row not in by_row:
                rows.append(row)
                by_row[row] = (candidate, provenance)
        total = result['candidate_count']
        indices = {row['candidate_index'] for row, value in observations if not isinstance(value, Exception)}
        complete = (type(total) is int and len([i for i in indices if i < total]) == total
                    and not any(value.candidate_scan_truncated for value in observed)
                    and result['next_offset'] is None and len(observed) == len(observations)
                    and not any(row['status'] in {'resolver_gap', 'not_started'} for row in result['rejected']))
        domain = NativeTupleDomain(identity, names, tuple(rows), complete, source,
            hashlib.sha256(canonical([value.model_dump(mode='json') for value in observed]).encode()).hexdigest())
        snapshot = CandidateSnapshot(graph, native_tuples=domain)
        service = NativeCandidateService(self.store.recipe)
        page = service.candidates(command, country_id, snapshot, budget=16)
        candidates, sources = [], []
        for candidate in page.candidates:
            if not verify_candidate_witness(candidate, recipe, snapshot):
                raise ValueError('Native tuple Candidate Service witness changed')
            original, provenance = by_row[tuple(candidate.values[name] for name in names)]
            candidates.append(original)
            sources.append(dict(provenance, candidate_witness=witness_document(candidate),
                template_id=recipe.template_id, template_version=recipe.version,
                recipe_sha256=recipe.sha256, candidate_service='NativeCandidateService'))
        return dict(result, candidates=candidates, sources=sources, domain_status=page.status,
                    domain_complete=complete, service_gap=','.join(page.gaps))

    @staticmethod
    def _native_technology(identity: str) -> tuple[int, str]:
        match = re.fullmatch(r"country=(\d+);technology=([A-Za-z0-9_.-]+)", identity)
        if match is None:
            raise ValueError("Unexpected native research candidate identity")
        country, technology = int(match.group(1)), match.group(2)
        if country >= 0xFFFFFFFF or not technology:
            raise ValueError("Invalid native research candidate identity")
        return country, technology

    @staticmethod
    def _native_building(identity: str) -> tuple[int, int, int, str]:
        selector = None
        if identity.startswith('native_building.'):
            prefix, separator, identity = identity.partition(';')
            selector = re.fullmatch(
                r'native_building\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.([A-Za-z0-9_]{1,160})', prefix)
            if not separator or selector is None:
                raise ValueError('Invalid native building semantic selector')
        match = re.fullmatch(
            r"country=(\d+);colony=(\d+);zone=(\d+);building=([A-Za-z0-9_.-]+);mode=new",
            identity,
        )
        if match is None:
            raise ValueError("Unexpected native building candidate identity")
        country, colony, zone = (int(match.group(i)) for i in (1, 2, 3))
        if any(value > 0xFFFFFFFF for value in (country, colony, zone)):
            raise ValueError("Native building candidate id exceeds uint32")
        if selector and (int(selector[1]), int(selector[2]), selector[3]) != (colony, zone, match.group(4)):
            raise ValueError('Native building selector differs from resolved target')
        return country, colony, zone, match.group(4)

    @staticmethod
    def _native_movement(identity: str) -> tuple[int, ...]:
        selector = None
        if identity.startswith('native_movement.'):
            prefix, separator, identity = identity.partition(';')
            selector = re.fullmatch(r'native_movement\.(0|[1-9]\d*)\.(0|[1-9]\d*)', prefix)
            if not separator or selector is None:
                raise ValueError('Invalid native movement semantic selector')
        match = re.fullmatch(r'country=(\d+);fleet=(\d+);origin=(\d+);destination=(\d+);'
                             r'x=(-?\d+);y=(-?\d+);height=(-?\d+);randomized=([01])', identity)
        if match is None:
            raise ValueError('Unexpected native movement candidate identity')
        values = tuple(int(value) for value in match.groups())
        if (any(not 0 <= value < 0xFFFFFFFF for value in values[:4])
                or any(not -(1 << 63) <= value < (1 << 63) for value in values[4:7])
                or values[2] == values[3]):
            raise ValueError('Invalid native movement references or coordinates')
        if selector and (int(selector[1]), int(selector[2])) != (values[1], values[3]):
            raise ValueError('Native movement selector differs from resolved target')
        return values

    @staticmethod
    def _area_from_evidence(technology: str, native_reason: str, _state) -> str:
        del technology
        match = re.search(r"\b(physics|society|engineering)\b", native_reason)
        if match is None:
            raise ValueError("Research candidate area requires a runtime/save mapping")
        return match.group(1)

    def _state(self, country_id=None, *, actor_operation="actor_status", force_actor=False) -> dict:
        state = self.state_reader()
        if hasattr(state, "model_dump"):
            state = state.model_dump(mode="python", by_alias=True)
        if not isinstance(state, dict):
            raise ValueError("Research state reader must return a mapping")  # noqa: TRY004 - existing provider API
        state = dict(state)
        if country_id is None or (country_id == state.get("country_id") and not force_actor):
            return state
        from .native_process import write_new

        request_id = "actor-state-" + uuid.uuid4().hex
        output = Path(self.store.path).parent / "actor-state" / request_id
        request = dict(request_id=request_id, operation=actor_operation, country_id=country_id,
            world_identity=state["world_identity"], instance_id=state["instance_id"],
            game_date=state["game_date"])
        write_new(output / "started.json", {**request, "controller_country_id": state["country_id"]})
        response = self.client.research_session(**request, token=self.token)
        write_new(output / "completed.json", response.model_dump(mode="json"))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise ValueError("Native actor state rejected: " + response.detail)
        actor = json.loads(response.target_echo)
        if not isinstance(actor, dict):
            raise ValueError("Native actor state must be an object")
        guard = actor.get("multiplayer_guard") or {}
        context = self.store.context
        if (response.country_id != country_id
                or actor.get("schema") != "ogas.phase2.actor_state.v1"
                or actor.get("country_id") != country_id
                or actor.get("controller_country_id") != state["country_id"]
                or any(actor.get(key) != state.get(key) for key in
                    ("world_identity", "instance_id", "post_invocations"))
                or (state.get("paused") and not state.get("world_generation") and
                    (actor.get("game_date"), actor.get("paused")) != (state.get("game_date"), True))
                or not player_session(actor) or actor.get("authorized") is not True
                or actor.get("submitted") is not False
                or guard.get("schema") != "ogas.multiplayer_guard.v1"
                or guard.get("process_id") != context.process_id
                or guard.get("process_start_ticks") != context.process_start_ticks
                or guard.get("installed") is not True or guard.get("write_allowed") is not True
                or guard.get("sticky_locked") is not False):
            raise ValueError("Native actor state did not confirm the requested actor/controller frame")
        return actor

    def actor_control(self, country_id, *, operation="actor_status"):
        """Trusted backend lifecycle only; never advertised as a model tool."""
        if operation not in {"actor_status", "actor_claim", "actor_release"}:
            raise ValueError("Unsupported actor control operation")
        state = self._state(country_id, actor_operation=operation, force_actor=True)
        control = state.get("native_ai_control")
        context = self.store.context
        if (not isinstance(control, dict) or control.get("schema") != "ogas.native_ai_control.v1"
                or control.get("method") != "country_ai_dispatch_guard"
                or control.get("process_id") != context.process_id
                or control.get("process_start_ticks") != context.process_start_ticks
                or any(control.get(key) != state.get(key) for key in
                       ("country_id", "world_identity", "instance_id"))
                or type(control.get("world_generation")) is not int
                or control["world_generation"] < 1 or control.get("submitted") is not False):
            raise ValueError("Native AI control identity is unconfirmed")
        if operation == "actor_release":
            if control.get("registered") is not False or control.get("active") is not False:
                raise ValueError("Native AI control release is unconfirmed")
        elif (control.get("registered") is not True or control.get("active") is not True
              or control.get("pending_native_commands") != 0):
            raise ValueError("Native AI control is not active with an empty queue")
        return control

    def _effect_snapshot(self, candidate: NativeCapability, observed_state: dict):
        # The status frame already independently reads the research list on
        # the game thread. Reusing it avoids two duplicate RPCs per execution;
        # the before and after frames still straddle the actual Session Post.
        if (candidate.command_name in {"research_technology_command", "cancel_research_technology_command"}
                and candidate.actor_country_id == observed_state.get("country_id")):
            return dict(observed_state)
        if candidate.actor_country_id != observed_state.get("country_id") and not self._custom_effect_reader:
            raise ValueError("No effect query for the invocation actor; capability remains native_valid")
        snapshot = self.effect_reader(candidate)
        if hasattr(snapshot, "model_dump"):
            snapshot = snapshot.model_dump(mode="python")
        return snapshot

    def _capture_window(self, world_identity: int):
        if self.operator is not None and hasattr(self.operator, "capture_window"):
            return self.operator.capture_window(world_identity)
        log = getattr(self.operator, "log", None)
        if log is None:
            raise ValueError("Research operator does not expose the command capture log")
        return CaptureWindow(Path(log), world_identity)

    def _command_metadata(self, class_name: str):
        if self.operator is not None and hasattr(self.operator, "command_metadata"):
            return self.operator.command_metadata(class_name)
        sdk = getattr(self.operator, "sdk", None)
        if sdk is None:
            return None
        return next((command for command in sdk.get("commands", ())
                     if command.get("class") == class_name), None)

    def _platform(self) -> str:
        if self.operator is not None and hasattr(self.operator, "platform"):
            return str(self.operator.platform)
        sdk = getattr(self.operator, "sdk", None)
        return str((sdk or {}).get("platform", "linux-x86_64"))

    def register(self, validation: NativeCommandValidation, *, area: str | None = None):
        if (validation.status != "native_valid" or validation.native_is_valid is not True
                or validation.validator_kind != "native_predicate"
                or not validation.constructed_from_generated_metadata
                or not validation.destroyed or validation.parameters_populated is not True):
            raise ValueError("Complete native-domain validity evidence is required")
        if validation.command_name in {
            "research_technology_command", "cancel_research_technology_command"
        }:
            action_type, risk, application = {
                "research_technology_command": ("start_research", "state_change", "economy_governance"),
                "cancel_research_technology_command": ("stop_research", "destructive_state_change", "economy_governance"),
            }[validation.command_name]
            country, technology = self._native_technology(validation.candidate_identity)
            if area not in {"physics", "society", "engineering"}:
                area = self.area_for(technology, validation.native_reason, self._state(country))
            if area not in {"physics", "society", "engineering"}:
                raise ValueError("Research area is not one of the semantic areas")
            bindings = (
                NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry",
                    value=country),
                NativeProbeBinding(field="technology", storage_kind="definition_pointer",
                    reference_type="CTechnology", value=0, text_value=technology),
            )
            target = {"area": area, "technology_id": technology,
                      "expected_current_technology_id": None}
            parameters = research_parameters()
            scope = "research_state"
        elif validation.command_name == "add_buildable_to_queue_command":
            action_type, risk, application = "build_building", "state_change", "economy_governance"
            country, colony, zone, building = self._native_building(validation.candidate_identity)
            direct = validation.parameter_source == 'player_selected_exact_building_zone'
            if (direct != validation.candidate_identity.startswith('native_building.')
                    or direct and validation.candidate_index != 0):
                raise ValueError('Native building construction source mismatch')
            # Identity-only semantic refs. These are not claims that the native
            # command has a complete flattened owning-payload representation.
            bindings = (
                NativeProbeBinding(field="country_id", storage_kind="ref", reference_type="CCountry",
                    value=country),
                NativeProbeBinding(field="colony_id", storage_kind="ref", reference_type="CColony",
                    value=colony),
                NativeProbeBinding(field="zone_id", storage_kind="ref", reference_type="CZone",
                    value=zone),
                NativeProbeBinding(field="building_id", storage_kind="definition_pointer",
                    reference_type="CBuildingType", value=0, text_value=building),
            )
            target = {"colony_id": colony, "zone_id": zone, "building_id": building}
            parameters = building_parameters()
            scope = "ordinary_new_building"
        elif validation.command_name == 'fleet_fly_to_coordinates':
            country, fleet, origin, destination, x, y, height, randomized = self._native_movement(validation.candidate_identity)
            action_type, risk, application = 'move_fleet', 'state_change', 'fleet_operations'
            bindings = tuple(NativeProbeBinding(field=name, storage_kind='ref', reference_type=kind, value=value)
                for name, kind, value in (('country_id','CCountry',country), ('fleet_id','CFleet',fleet),
                    ('origin_id','CGalacticObject',origin), ('destination_system_id','CGalacticObject',destination)))
            bindings += tuple(NativeProbeBinding(field=name, storage_kind='i64', reference_type='', value=value)
                              for name, value in (('x',x),('y',y),('height',height)))
            bindings += (NativeProbeBinding(field='randomized',storage_kind='bool',reference_type='',value=randomized),)
            target = {'fleet_id':fleet,'destination_system_id':destination}
            direct = validation.parameter_source == 'controlled_fleet_semantic_target_native_point'
            if direct != validation.candidate_identity.startswith('native_movement.') or direct and validation.candidate_index != 0:
                raise ValueError('Native movement construction source mismatch')
            parameters = tuple(NativeRuntimeParameter(name=name,parameter_type='uint32',required=True,
                description=description,minimum=0,maximum=0xFFFFFFFE) for name,description in (
                    ('fleet_id','Current controlled fleet full reference.'),
                    ('destination_system_id', ('Current target system selected through native movement point construction; '
                     if direct else 'Current adjacent system; ') + 'IsValid rechecked before Post.')))
            scope = 'controlled_fleet_semantic_target' if direct else 'controlled_fleet_adjacent_system'
        elif validation.command_name == 'queue_fleet_order_command':
            match = re.fullmatch(r'native_fleet_order\.(jump|catapult)\.(\d+)\.(\d+);country=(\d+);origin=(\d+);source=(\d+);queue=2',
                                 validation.candidate_identity)
            if (not match or validation.parameter_source != 'controlled_fleet_typed_active_order'
                    or validation.native_rule_valid is not True or validation.candidate_index != 0):
                raise ValueError('Qualified native owned-order identity required')
            mode = match[1]
            fleet, destination, country, origin, source = map(int, match.groups()[1:])
            if any(value >= 0xFFFFFFFF for value in (fleet, destination, country, origin)) or source > 0xFFFFFFFF:
                raise ValueError('Active order reference outside full-reference domain')
            if (mode == 'jump') != (source == 0xFFFFFFFF):
                raise ValueError('Active order source identity mismatch')
            action_type, risk, application = 'native_queue_fleet_order_command', 'state_change', 'fleet_operations'
            bindings = tuple(NativeProbeBinding(field=name, storage_kind='ref', reference_type=kind, value=value)
                for name, kind, value in (('country_id','CCountry',country), ('fleet_id','CFleet',fleet),
                    ('origin_id','CGalacticObject',origin), ('destination_system_id','CGalacticObject',destination)))
            bindings += (NativeProbeBinding(field='movement_mode',storage_kind='string',reference_type='',value=0,text_value=mode),
                         NativeProbeBinding(field='source_megastructure_id',storage_kind='u32',reference_type='',value=source))
            target = {'fleet_id':fleet, 'destination_system_id':destination, 'movement_mode':mode}
            parameters = active_order_parameters()
            scope = 'controlled_fleet_owned_active_order'
        else:
            raise ValueError("Command is not an approved native-domain provider")
        if validation.country_id != country:
            raise ValueError("Native candidate country differs from capability context")
        identity = hashlib.sha256(canonical([
            candidate_identity(self.store.context, validation.command_name, bindings),
            "native_domain", validation.candidate_index, validation.game_date_before,
        ]).encode()).hexdigest()
        tool = NativeRuntimeTool(action_type=action_type, action_version=1,
            application_id=application, risk_class=risk,
            description="Native-domain command; candidate identity and current rules are rechecked before Post.",
            verification_state="native_valid", parameters=parameters, source="sdk_recovered",
            candidate_ids=(identity,), verification_scope=scope,
            candidate_validation_required=True)
        candidate = NativeCapability(candidate_id=identity,
            candidate_index=validation.candidate_index, native_identity=validation.candidate_identity,
            command_name=validation.command_name, class_name=validation.class_name,
            context=self.store.context, actor_field=("country" if scope == "research_state" else "country_id"),
            actor_country_id=country, construction_source="native_domain",
            parameter_fields={p.name: p.name for p in parameters}, bindings=bindings, tool=tool,
            target=target, scope=scope)
        self.store.validated(candidate, validation)
        return self.store.get(identity)

    @staticmethod
    def _research_rows(state: dict, technology: str) -> list[dict] | None:
        rows = state.get("research_state")
        if not isinstance(rows, (list, tuple)) or any(not isinstance(row, dict) for row in rows):
            return None
        for row in rows:
            if type(row.get('area')) is not int or row['area'] not in (0, 1, 2):
                return None
            if 'technology' in row:
                if (not isinstance(row['technology'], str) or not row['technology'] or
                        'special_project_id' in row):
                    return None
            elif (type(row.get('special_project_id')) is not int or
                  not 0 <= row['special_project_id'] < 0xffffffff):
                return None
        return [dict(row) for row in rows if row.get("technology") == technology]

    @classmethod
    def effect_matches(cls, candidate: NativeCapability, before: dict, after: dict) -> bool | None:
        if candidate.scope != 'research_state':
            return None
        technology = str(candidate.target["technology_id"])
        previous = cls._research_rows(before, technology)
        current = cls._research_rows(after, technology)
        if previous is None or current is None:
            return None
        was_active = bool(previous)
        is_active = bool(current)
        if candidate.tool.action_type == "start_research":
            return not was_active and is_active
        if candidate.tool.action_type == "stop_research":
            return was_active and not is_active
        return False

    def _response(self, request_id: str, candidate: NativeCapability, outcome: NativeRuntimeOutcome,
                  detail: str, *, evidence: dict | None = None) -> NativeRuntimeResponse:
        return NativeRuntimeResponse(request_id=request_id, action=candidate.tool.action_type,
            outcome=outcome, build_id=candidate.context.build_id,
            country_id=candidate.actor_country_id, target_echo=canonical(candidate.target),
            detail=str(detail)[:240], evidence=evidence or {})

    def reconcile_movement(self, request_id):
        """Observe a dispatched order across dates, without validation or another Post."""
        from .movement_effect import MOVEMENT_SCOPES, movement_outcome
        if self.native_suspended:
            return None
        recorded = self.store.native_request_receipt(request_id)
        if not recorded or recorded['phase'] not in {'execution_observed', 'live_verified'}:
            return None
        candidate = self.store.get(recorded['candidate_id'])
        if candidate.scope not in MOVEMENT_SCOPES or not self._custom_effect_reader:
            return None
        receipt = recorded['response'].evidence.get('execution_receipt', {})
        if not self.store._execution_observed(candidate, receipt):
            return None
        if recorded['phase'] == 'live_verified':
            completion = receipt.get('movement_completion')
            return completion['result'] | {'evidence': completion} if completion else None
        baseline, installed = receipt.get('effect_state_before', {}), receipt.get('effect_state_after', {})
        if any(row.get('kind') != 'saved_fleet_movement' for row in (baseline, installed)):
            return None
        before = self._state(candidate.actor_country_id)
        self._require_live_fixture(before, candidate)
        if before['game_date'] < receipt['after']['game_date']:
            raise ValueError('Movement reconciliation cannot rewind the native timeline')
        current = self._effect_snapshot(candidate, before)
        after = self._state(candidate.actor_country_id)
        keys = ('world_identity', 'instance_id', 'country_id', 'game_date', 'post_invocations', 'paused')
        if any(before.get(k) != after.get(k) for k in keys):
            raise ValueError('Movement effect query crossed a frozen state boundary')
        if current.get('kind') != 'saved_fleet_movement':
            return None
        result = movement_outcome(candidate.target, baseline['fleet'], installed['fleet'], current['fleet'])
        result['fleet_id'] = candidate.target['fleet_id']
        evidence = {'request_id': request_id, 'observation': current, 'frame': after, 'result': result}
        if self.operator is not None:
            from .native_process import write_new
            write_new(self.operator.output / ('movement-effect-' + uuid.uuid4().hex + '.json'), evidence)
        if result['verified']:
            # The initial dispatch/effect states remain intact in the event history.
            self.store.finish(request_id, candidate, {**receipt,
                'effect_query': True, 'postcondition_verified': True,
                'movement_completion': evidence,
                'effect_observation_source': 'subsequent_frozen_native_save'})
        return result | {'evidence': evidence}

    def _command_state(self, candidate):
        country = candidate.actor_country_id
        if candidate.scope == "research_state":
            return self.research_frame(country)
        return self._state(country)

    def research_frame(self, country):
        """Read the actor's queue for both exact offers and command validation."""
        state = self._state(country)
        if state.get("research_state") is not None or self.live_research_source is None:
            return state
        # The native summary cannot represent every mixed project/technology queue.
        # Read the same actor's serialized CCountry from the running session.
        world = self.live_research_source(country, fresh="start_research").snapshot
        if (world is None or world.country_id != country or world.world_identity != state["world_identity"]
                or world.native_game_date < state["game_date"]
                or world.domain_timestamps["research"]["status"] != "read"):
            return state
        if world.native_game_date > state["game_date"]:
            # The daily tick ran while the country read waited. Bind the queue to its
            # own frame after verifying continuity across the read.
            end = self._state(country)
            if (world.native_game_date > end["game_date"] or any(
                    state.get(k) != end.get(k) for k in
                    ("world_identity", "instance_id", "country_id", "controller_country_id"))):
                return state
            if end.get("research_state") is not None:
                return end
            state = {**state, "game_date": world.native_game_date}
        fields = world.research_profile(owner=country, game_root=None)["fields"]
        rows = []
        for area, name in enumerate(("physics", "society", "engineering")):
            field = fields[name]
            if field["queue"] is None or (field["queue_observation"] == "unparsed" and not field["queue"]):
                return state
            for item in field["queue"]:
                technology = item.get("technology_id")
                project = item.get("special_project_id")
                if (technology is None) == (project is None):
                    return state
                rows.append({"area": area, "technology": technology} if technology else
                            {"area": area, "special_project_id": project})
        return {**state, "research_state": rows, "research_state_source": "live_country_tech_status"}

    def _require_live_fixture(self, state: dict, candidate: NativeCapability) -> None:
        if (candidate.scope == 'research_state' and
                self._research_rows(state, str(candidate.target['technology_id'])) is None):
            raise ValueError('Complete Native research state required before submission')
        if (state.get("world_identity") != candidate.context.world_identity
                or state.get("instance_id") != candidate.context.instance_id
                or state.get("country_id") != candidate.actor_country_id
                or state.get("controller_country_id", state.get("country_id")) != candidate.context.country_id):
            raise ValueError("Research state changed world/instance/country")

    @staticmethod
    def _same_semantic_state(before: dict, after: dict) -> bool:
        keys = ("world_identity", "instance_id", "country_id", "controller_country_id", "research_state")
        return all(before.get(key) == after.get(key) for key in keys)

    def execute(self, *, request_id, action_type, country_id, target, candidate_id):
        candidate = self.store.get(candidate_id)
        if self.native_suspended:
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED,
                                  "Native operations isolated after exception")
        if candidate.tool.action_type != action_type or candidate.target != dict(target):
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED,
                "Candidate action or public parameters changed")
        if country_id != candidate.actor_country_id:
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED,
                "Candidate authority country changed")
        try:
            cached = self.store.reserve(request_id, candidate, country_id, target)
        except ValueError as error:
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED, str(error))
        if cached is not None:
            return cached

        submission = None
        submission_started = False
        window = None
        try:
            before = self._command_state(candidate)
            before["actor_country_id"] = country_id
            self._require_live_fixture(before, candidate)
            validation_request = request_id + "-v"
            if len(validation_request) > 96:
                validation_request = "validate-" + hashlib.sha256(request_id.encode()).hexdigest()[:80]
            current = (self.validate_fleet_order_target(country_id=country_id, target=target, request_id=validation_request)
                if candidate.scope == 'controlled_fleet_owned_active_order' else
                self.validate_movement_target(country_id=country_id, target=target, request_id=validation_request)
                if candidate.scope == 'controlled_fleet_semantic_target' else
                self.validate_building_target(country_id=country_id, target=target, request_id=validation_request)
                if self._uses_exact_building_revalidation(candidate) else
                self.client.validate_recovered_command(request_id=validation_request,
                    command_name=candidate.command_name, country_id=country_id,
                    candidate_index=candidate.candidate_index, candidate_source="native_domain"))
            if current.status == "call_exception":
                self.native_suspended = True
                return self.store.reject_before_post(request_id, candidate,
                    "Native validation raised before Post", {"native_validation": current.model_dump(mode="json")})
            if current.candidate_identity != candidate.native_identity:
                return self.store.reject_before_post(request_id, candidate,
                    "Native-domain candidate identity changed")
            if current.native_is_valid is not True:
                reason = current.native_reason if current.native_is_valid is False else ''
                detail = ('Native rules rejected this target: ' + (reason or 'predicate returned false; reason not supplied')
                          if current.native_is_valid is False else 'Native validity was not established; no Post')
                return self.store.reject_before_post(request_id, candidate, detail, {
                    'native_validation': current.model_dump(mode='json'),
                    'native_rejection': {'native_is_valid': current.native_is_valid,
                                         'reason': reason or None,
                                         'reason_source': 'native_predicate' if reason else 'not_supplied'}})
            self.store.validated(candidate, current, request_id=request_id)
            after_validation = self._command_state(candidate)
            if not self._same_semantic_state(before, after_validation):
                return self.store.reject_before_post(request_id, candidate,
                    "Research state changed during native validation")
            before_effect = self._effect_snapshot(candidate, after_validation)
            save_basis = self.windows_save_basis(candidate) if self.windows_save_basis else {}
            window = self._capture_window(before["world_identity"])
            from .native_capabilities import BEFORE_POST
            BEFORE_POST.get()()
            submission_started = True
            submission = self.client.submit_native_domain_candidate(request_id=request_id,
                country_id=country_id, command_name=candidate.command_name,
                candidate_index=candidate.candidate_index,
                world_identity=before["world_identity"], instance_id=before["instance_id"],
                game_date=before["game_date"], token=self.token,
                candidate_identity=candidate.native_identity)
        except NativeRuntimePrePostRejection as error:
            return self.store.reject_before_post(request_id, candidate, str(error))
        except Exception as error:  # noqa: BLE001 - never retry an unknown submission
            if not submission_started:
                return self.store.reject_before_post(request_id, candidate,
                    "Native submission preflight failed before Post: " + str(error))
            return self.store.indeterminate(request_id, candidate,
                "Research submission outcome unknown: " + str(error))
        if submission.validation.post_invoked is not True or not submission.validation.ownership_transferred:
            return self.store.reject_before_post(request_id, candidate,
                "Runtime did not transfer the validated command")

        deadline = time.monotonic() + self.effect_timeout_seconds
        after = self._command_state(candidate)
        after["actor_country_id"] = country_id
        after_effect = self._effect_snapshot(candidate, after)
        effect = self.effect_checker(candidate, before_effect, after_effect)
        while effect is False and time.monotonic() < deadline:
            time.sleep(0.05)
            after = self._command_state(candidate)
            after["actor_country_id"] = country_id
            after_effect = self._effect_snapshot(candidate, after)
            effect = self.effect_checker(candidate, before_effect, after_effect)
        payload = submission.validation.model_dump(mode="json")
        if (basis := payload.get("construction_baseline")) is not None:
            save_basis["construction_baseline"] = basis
        events = []
        capture_complete = False
        correlation = {}
        try:
            writer = payload.get("submission_writer") or {}
            proof = ({"request_write_proof": dict(writer,
                sdk_fingerprint=self.store.context.sdk_fingerprint,
                build_id=self.store.context.build_id)}
                if writer.get("available") is True else {})
            events, capture_complete = window.finish(submission.validation.command_identity,
                candidate.class_name, command=self._command_metadata(candidate.class_name),
                platform=self._platform(), **proof)
            correlation = dict(getattr(window, "correlation", {}) or {})
        except Exception:  # noqa: BLE001 - failed capture cannot establish effect evidence
            capture_complete = False
        from .movement_effect import MOVEMENT_SCOPES
        if candidate.scope in MOVEMENT_SCOPES and capture_complete and any(
                e.get('phase') == 'execute_sync' for e in events):
            # Session dispatch may occur after the first immediate post-call read.
            # Observe the installed owning order only after the capture establishes it.
            try:
                after = self._command_state(candidate)
                after['actor_country_id'] = country_id
                self._require_live_fixture(after, candidate)
                after_effect = self._effect_snapshot(candidate, after)
            except Exception as error:  # noqa: BLE001 - retain dispatch, never retry Post
                after_effect = {'kind': 'movement_observation_unavailable', 'reason': str(error)}
        levels = evidence_levels(events, effect=effect, complete=capture_complete)
        # The validated Windows transfer is accepted even without Linux capture.
        if self._platform() == "windows-x64":
            levels["submitted"] = True
        receipt = {"command": candidate.command_name, **levels, **save_basis,
            "effect_query_available": effect is not None,
            "session_accepted": "session_accepted" in {e.get("phase") for e in events},
            "execute_sync": "execute_sync" in {e.get("phase") for e in events},
            "effect_observation_source": ("building_native_save"
                if candidate.command_name == "add_buildable_to_queue_command"
                and self._custom_effect_reader else "runtime_status"),
            "effect_state_before": before_effect, "effect_state_after": after_effect,
            "before": before, "after": after,
            "capture": events, "capture_window_complete": capture_complete,
            "capture_correlation": correlation, "capture_sources": getattr(window, "sources", ()),
            "response": {"payload": payload}, "native_request_id": request_id}
        return self.store.finish(request_id, candidate, receipt)

