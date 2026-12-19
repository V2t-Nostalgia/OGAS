"""Adapt the existing Harness to production NativePlay, without another writer."""
from __future__ import annotations

import hashlib
from contextvars import ContextVar

# Set only by the Harness tool registry after its department visibility check.
EVENT_QUERY_DEPARTMENT = ContextVar("event_query_department", default=None)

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
from iag.stellaris.execution.department_actions import DEPARTMENT_ACTIONS


class TargetNotOffered(ValueError):
    """No candidate was available to submit for this target."""
    order_status = "not_offered"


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

    def agent_queries(self, *, session_id, country_id):
        """Only model-facing schemas are stable for the lifetime of this Windows binding."""
        service = self.service(session_id, country_id)
        from iag.stellaris.execution.native_play import NativePlayService
        if not isinstance(service, NativePlayService) or service.provider.context.get("platform") != "windows-x64":
            return self.catalog(session_id=session_id, country_id=country_id)
        categories = (frozenset(service.event_categories_source(int(country_id)))
                      if self.application_id == "event_choices" else None)
        edition = service.edition_actions() if service.edition_actions else None
        scope = (service.authority, categories, frozenset(edition) if edition is not None else None)
        cached = getattr(service, "_agent_queries", None)
        if cached and cached[0] == scope:
            return cached[1]
        rows = self.catalog(session_id=session_id, country_id=country_id)
        queries = tuple(t for t in rows if t.read_only)
        if any(t.name == "inspect_native_instances" for t in queries):
            service._agent_queries = (scope, queries)
        return queries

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
        if self.application_id == 'event_choices':
            from iag.stellaris.execution.event_product import event_departments
            categories = service.event_categories_source(int(country_id))
            departments = sorted(event_departments(categories))
            queries = [tool.model_copy(update={'tags': [*tool.tags, *('event_department:'+role for role in departments)]})
                       for tool in queries]
            actions = [tool.model_copy(update={'tags': [*tool.tags, *('event_department:'+role for role in departments)]})
                       for tool in actions]
        saved_actions = self._saved_actions(service, capabilities)
        if saved_actions:
            queries.append(ToolDefinition(name="inspect_saved_action_candidates", domain=self.domain,
                application_id=self.application_id, tags=[self.domain, "native_capability_discovery"],
                description="Read a bounded list of same-version saved targets when a specific fact about a target is needed. These rows carry no offer handles. Use the current Native query to obtain an offer.",
                parameters={"type": "object", "additionalProperties": False, "required": ["action_type"],
                            "properties": {"action_type": {"type": "string", "enum": saved_actions},
                                           "limit": {"type": "integer", "minimum": 1, "maximum": 16},
                                           "target": {"type": "object", "description": "Optional exact semantic target; filter the saved domain before the limit."},
                                           "definition_key": {"type": "string", "minLength": 1, "maxLength": 160,
                                               "description": "Optional exact tradition or planet-decision key; filters before the bounded result limit."}}}))
        if self.application_id == "etc" and self.domain == "diplomacy":
            from iag.stellaris.execution.diplomatic_menu import supported
            if supported(service):
                queries.append(ToolDefinition(name="inspect_player_topbar", domain=self.domain,
                    application_id=self.application_id, tags=[self.domain, "observation_detail"], read_only=True,
                    description="Read this empire's notifications and alerts. Managed alerts cover traditions, "
                                "capped resources, leader traits, agenda readiness and advocate vacancies. "
                                "Widget flags are local only. Null means the runtime lacks that field.",
                    parameters={"type": "object", "additionalProperties": False, "properties": {}}))
                queries.append(ToolDefinition(name="inspect_diplomatic_menu", domain=self.domain,
                    application_id=self.application_id, tags=[self.domain, "observation_detail"], read_only=True,
                    description="Read the paused game's diplomacy menu for one observed contact, including disabled "
                                "choices and original reasons. Menu eligibility ignores cost. An enabled choice "
                                "still needs its own parameters, authorization and live quote before submission.",
                    parameters={"type": "object", "additionalProperties": False, "required": ["target_country_id"],
                                "properties": {"target_country_id": {"type": "integer", "minimum": 0,
                                                                       "maximum": 4294967294}}}))
        return queries+actions

    def _saved_actions(self, service, capabilities):
        if not getattr(service, "department_snapshot_source", None):
            return []
        return [name for tool in capabilities if (name := tool["action_type"]) in DEPARTMENT_ACTIONS
                and DEPARTMENT_ACTIONS[name].role == self.domain]

    def _action_definition(self, tool):
        return ToolDefinition(name=tool['action_type'], description=tool['description'],
            parameters=native_action_parameters(tool['action_type']),
            native_target_fields={p['name']: p.get('parameter_type', p.get('type', 'unknown'))
                                  for p in tool.get('parameters') or ()},
            domain=self.domain, application_id=self.application_id, read_only=False,
            tags=['native_session_post', 'select_current_server_issued_instance'])

    def invoke(self, *, session_id, country_id, name, arguments):
        service = self.service(session_id, country_id)
        if self.application_id == "etc" and self.domain == "diplomacy" and name == "inspect_player_topbar":
            if arguments != {}:
                raise ValueError("Player top bar takes no arguments")
            from iag.stellaris.execution.diplomatic_menu import observe_topbar
            return observe_topbar(service)
        if (self.application_id == "etc" and self.domain == "diplomacy" and name == "inspect_diplomatic_menu"
                and set(arguments) == {"target_country_id"}):
            from iag.stellaris.execution.diplomatic_menu import observe
            return observe(service, **arguments)
        if name == "inspect_saved_action_candidates" and not set(arguments) - {"action_type", "limit", "definition_key", "target"}:
            action = arguments.get("action_type")
            if action not in self._saved_actions(service, service.capabilities()):
                raise ValueError("Action outside this department's application")
            saved = service.department_snapshot_source(int(country_id))
            if saved is None:
                return {"schema": "saved_department_candidates.v1", "action_type": action,
                        "status": "synchronized_save_unavailable", "candidates": []}
            from iag.stellaris.execution.product_actions import department_actions, hook
            entries = department_actions()
            kwargs = {"limit": arguments.get("limit", 8),
                      **({"target": arguments["target"]} if "target" in arguments else {}),
                      **({"definition_key": arguments["definition_key"]} if "definition_key" in arguments else {})}
            return (hook(entries[action].candidate_source)(action, saved, **kwargs) if action in entries
                    else saved.query(action, **kwargs))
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
            exact_build = (arguments.get("action_type") == "build_building" and
                           set(arguments.get("target") or {}) == {"building_id","zone_id","colony_id"})
            colony_build = (arguments.get("action_type") == "build_building" and not arguments.get("target")
                            and "colony_id" in (arguments.get("filters") or {}))
            if query != 'inspect_native_instances' and not exact_build and not colony_build:
                raise ValueError(f'This action uses {query}; paging is unavailable')
            from iag.applications.native_discovery import query_native_actions
            result = query_native_actions(service, **arguments)
            from iag.core.tool_timing import batch
            reads = batch.get()
            if reads and arguments.get("action_type") == "start_research":
                # A program often copies the technology and area from the
                # preceding quote. Keep its immutable offer for this batch only.
                reads["research_offers"] = (service, reads.get("world"), tuple(
                    (dict(row["parameters"]), row["instance_id"]) for row in result.get("instances", ())))
            return result
        if name == 'inspect_market_trade' and set(arguments) == {'direction', 'resource', 'lots'}:
            return service.inspect_market_trade(**arguments)
        if name == 'inspect_fleet_navigation' and set(arguments) in (
                {'fleet_id', 'destination_system_id'}, {'fleet_ids', 'destination_system_id'}):
            from iag.applications.native_discovery import query_fleet_navigation
            return query_fleet_navigation(service, **arguments)
        if name == 'search_construction_candidates' and not set(arguments)-{'resource','objective','limit','colony_id'}:
            return service.search_construction_candidates(**arguments)
        if name == 'inspect_native_receipt' and not set(arguments)-{'instance_id', 'request_id'}:
            return receipt_payload(service.inspect_receipt(**arguments))
        raise ValueError('Harness query path cannot execute native writes or change grants')

    def submit(self, request, *, execution_scope=None):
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
        outcome = (service.execute_instance(handle, request_id=request_id, execution_scope=execution_scope)
                   if execution_scope is not None else service.execute_instance(handle, request_id=request_id))
        return self._receipt(action, handle, outcome, execution_scope)

    def readback(self, request, receipt, store):
        """Project the original request again after the serialized Post has returned."""
        if not store.reconcile_live_request(receipt.run_id):
            return receipt
        service = self.service(request.session_id, request.country_id)
        if service.store is not store:
            return receipt
        handle = receipt.evidence['instance_id']
        action = service._offer_action(handle, receipt.run_id)
        outcome = service.broker._native_receipt(action, store, None)
        return self._receipt(action, handle, outcome, None)

    @staticmethod
    def _receipt(action, handle, outcome, execution_scope):
        tier = outcome.outcome_tier
        if tier == 'indeterminate' and execution_scope is None:
            # The existing Harness marks ambiguous submissions uncertain and
            # never resends them. Native request truth stays in the same Store.
            raise RuntimeError('Native result indeterminate; inspect play-'+handle+' without replay')
        parameters = getattr(action, "target", None)
        if hasattr(parameters, "model_dump"):
            parameters = parameters.model_dump(mode="json")
        return SubmissionReceipt(accepted=tier in {'accepted_unverified', 'dispatched', 'consumption_verified', 'effect_verified'},
            verified=tier == 'effect_verified', run_id=outcome.run_id,
            error=outcome.evidence.get('error') if tier == 'rejected_before_post' else None,
            evidence={'outcome_tier': tier, 'instance_id': handle, 'native_result': outcome.model_dump(mode='json'),
                      **({"offered_parameters": dict(parameters)} if isinstance(parameters, dict) else {})})

    def prepare_action(self, session_id, country_id, action, *, resolve_construction_zone=False):
        """Compile a semantic plan input to an offer before persisting its intent.

        This preserves Economy's semantic research targets through plan compilation.
        The query is bounded, never invents parameters, and performs no Post.
        Once persisted, this handle is immutable across recovery and retries.
        """
        service = self.service(session_id, country_id)
        if resolve_construction_zone:
            from iag.applications.native_discovery import quote_automatic_construction
            from iag.stellaris.execution.capability_provider import NativeRuleRejected

            if action.action_type != 'build_building':
                raise ValueError('Only automatic construction can select a live zone')
            result = quote_automatic_construction(service, action.arguments)
            if result['status'] == 'rule_not_satisfied':
                raise NativeRuleRejected(result['reason'])
            if result['status'] != 'native_valid':
                raise ValueError('Automatic construction not offered: ' + result['reason'])
            offer, = result['instances']
            current = service._offer_action(offer['instance_id'])
            if (current.action_type != action.action_type
                    or current.target.model_dump(mode='json') != offer['parameters']):
                raise ValueError('Automatic construction offer differs from the live target')
            return action.model_copy(update={'arguments': {'instance_id': offer['instance_id']}})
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
        from iag.core.tool_timing import batch
        from iag.stellaris.execution.expansion_contracts import EXPANSION_ACTIONS
        reads = batch.get()
        if reads and action.action_type == "start_research" and "research_offers" in reads:
            owner, world, offers = reads["research_offers"]
            if owner is service and world is not None and world is reads.get("world"):
                matches = [handle for parameters, handle in offers if parameters == target]
                if len(matches) == 1:
                    current = service._offer_action(matches[0])
                    if current.action_type != action.action_type or current.target.model_dump(mode='json') != target:
                        raise ValueError('Research offer differs from requested technology')
                    return action.model_copy(update={"arguments": {"instance_id": matches[0]}})
        if (reads and action.action_type in EXPANSION_ACTIONS and set(target) == {"fleet_id", "system_id"}
                and service.provider.context.get("platform") == "windows-x64"):
            # A routine can scan dozens of systems against this same observation.
            # Eliminate impossible pairs before opening a Native decision window.
            saved = service.department_snapshot_source(int(country_id))
            if saved and saved.same_version and saved.snapshot is reads.get("world"):
                reason = saved.expansion_orders.exclusion(action.action_type, target)
                if reason:
                    raise TargetNotOffered("Exact action not offered: " + reason)
        if action.action_type in {'market_buy_resource', 'market_sell_resource'}:
            result = service.inspect_market_trade(
                direction='buy' if action.action_type == 'market_buy_resource' else 'sell',
                resource=target['resource_key'], lots=target['lots'])
            if result.get('status') != 'native_valid' or len(result.get('instances', ())) != 1:
                from iag.stellaris.execution.capability_provider import NativeRuleRejected
                for rejected in result.get('rejected', ()):
                    if rejected.get('target') == target and rejected.get('native_rule_false') is True:
                        raise NativeRuleRejected(rejected['reason'])
                if target["resource_key"] == "trade":
                    raise TargetNotOffered("Trade is the market currency. Buy a commodity to spend it.")
                raise TargetNotOffered("Market intent not offered: " + str(result.get("reason", result.get("status"))))
            handle = result['instances'][0]['instance_id']
            current = service._offer_action(handle)
            if (current.action_type != action.action_type
                    or current.target.model_dump(mode='json') != target):
                raise ValueError('Market offer differs from requested intent')
            return action.model_copy(update={'arguments': {'instance_id': handle}})
        from iag.applications.native_discovery import query_native_actions
        result = query_native_actions(service, action_type=action.action_type, target=target)
        if result.get('status') != 'native_valid' or len(result.get('instances', ())) != 1:
            from iag.stellaris.execution.capability_provider import NativeRuleRejected

            for rejected in result.get('rejected', ()):
                if rejected.get('target') == target and rejected.get('native_rule_false') is True:
                    reason = rejected["reason"]
                    if rejected.get("observation"):
                        reason = f"{reason} {rejected['observation']}"
                    raise NativeRuleRejected(reason)
                if action.action_type == "move_fleet" and rejected.get("target") == target:
                    raise ValueError(rejected["reason"])
            if result.get("alternative_actions"):
                raise ValueError(f"{result['reason']} ({result['ship_class']}). Use {', '.join(result['alternative_actions'])}")
            raise TargetNotOffered('Exact action not offered: '+str(result.get('reason', result.get('status'))))
        offer = result['instances'][0]
        handle = offer['instance_id']
        current = service._offer_action(handle)
        # A unique existing order adds its ID to the exact resource/direction quote.
        if action.action_type == "set_monthly_trade" and "trade_id" not in target:
            quoted = offer["parameters"]
            if "trade_id" in quoted and quoted == {**target, "trade_id": quoted["trade_id"]}:
                target = quoted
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
        if outcome.outcome_tier == 'consumption_verified':
            # Terminal consumption, never an effect claim: the original offer,
            # tier and save evidence pass through; verification adds nothing.
            return VerificationResult(verified=False, state='consumed',
                evidence={'outcome_tier': 'consumption_verified',
                          'native_result': outcome.model_dump(mode='json')})
        failed = (outcome.outcome_tier == 'rejected_before_post'
                  or outcome.evidence.get('backend_evidence', {}).get('execution_outcome') == 'effect_refuted_by_save')
        return VerificationResult(verified=outcome.outcome_tier == 'effect_verified',
            state='verified' if outcome.outcome_tier == 'effect_verified' else 'failed' if failed else 'pending',
            error=outcome.evidence.get('error') if failed else None,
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
            if outcome.evidence.get('backend_evidence', {}).get('execution_outcome') == 'effect_refuted_by_save':
                # Let verification record the failed effect, distinct from a rejected Post.
                return SubmissionReceipt(accepted=True, verified=False, run_id=outcome.run_id,
                    evidence={'outcome_tier': 'accepted_unverified', 'instance_id': handle,
                              'native_result': outcome.model_dump(mode='json'), 'reconciled_read_only': True})
            if tier == 'indeterminate':
                return None
            return SubmissionReceipt(accepted=tier in {'accepted_unverified', 'dispatched', 'consumption_verified', 'effect_verified'},
                verified=tier == 'effect_verified', run_id=outcome.run_id,
                error=outcome.evidence.get('error') if tier == 'rejected_before_post' else None,
                evidence={'outcome_tier': tier, 'instance_id': handle,
                          'native_result': outcome.model_dump(mode='json'), 'reconciled_read_only': True})
        return None
