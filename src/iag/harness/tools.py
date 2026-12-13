"""Role-scoped lazy tool discovery and bounded Monty read-only queries."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from time import perf_counter
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.context_policy import PRODUCT_CONTEXT_DEFAULTS
from iag.harness.contracts import AgentRole, ToolDefinition, ToolProvider
from iag.harness.query_output import ECONOMIC_CATALOG, bound_named_query


class ToolRegistryError(RuntimeError):
    pass


TOOL_LATENCY_BUDGET_SECONDS = 2.0


@dataclass(frozen=True)
class CurrentNativeOffer:
    application_id: str
    deduplication_key: str
    parameters: dict[str, Any] | None


class MontyUnavailableError(RuntimeError):
    pass


class SandboxQueryError(RuntimeError):
    pass


class SandboxQueryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result: Any
    stdout: str = ""
    tools_used: list[str] = Field(default_factory=list)


ROLE_DOMAINS: dict[AgentRole, set[str]] = {
    AgentRole.SUPREME: set(),
    AgentRole.ECONOMY: {"economy", "research"},
    AgentRole.DIPLOMACY: {"diplomacy"},
    AgentRole.MILITARY: {"military"},
}

CORE_TOOLS = (
    ToolDefinition(
        name="search_tools",
        description=(
            "Search role-scoped read-only tools and plan-only action contracts. "
            "Writable contracts describe structured-plan actions, not callable functions."
        ),
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        domain="general",
        tags=["tool_discovery"],
    ),
    ToolDefinition(
        name="load_tools",
        description=(
            "Load exact read-only tool schemas after discovery. Writable names return "
            "plan-only argument contracts and never become callable functions."
        ),
        parameters={
            "type": "object",
            "properties": {
                "names": {"type": "array", "items": {"type": "string"}}
            },
            "required": ["names"],
        },
        domain="general",
        tags=["tool_discovery", "load"],
    ),
    ToolDefinition(
        name="run_readonly_query",
        description=(
            "Run a bounded Monty Python read-only query over loaded tool data. "
            "Use exact loaded names, including Application prefixes: "
            "result = call_tool('exact_loaded_name', {argument_name: value}). "
            "The program must assign its JSON-serializable output to result. "
            "Loaded tools may also be called directly through their function schemas."
        ),
        parameters={
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "tools": {"type": "array", "items": {"type": "string"}},
                "inputs": {"type": "object"},
            },
            "required": ["code"],
        },
        domain="general",
        tags=["query", "monty"],
    ),
)


def _definition(value: ToolDefinition | Mapping[str, Any]) -> ToolDefinition:
    if isinstance(value, ToolDefinition):
        return value
    if not isinstance(value, Mapping):
        raise ToolRegistryError("Tool provider entries must be objects")
    document = dict(value)
    if "parameters" not in document and "input_schema" in document:
        document["parameters"] = document.pop("input_schema")
    return ToolDefinition.model_validate(document)


class LazyToolRegistry:
    """Discover schemas on demand and retain the loaded set for one turn."""

    def __init__(self, provider: ToolProvider | None) -> None:
        self.provider = provider
        self._catalog: dict[tuple[str, str], tuple[ToolDefinition, ...]] = {}
        self._lock = threading.RLock()

    def catalog(self, session_id: str, country_id: str) -> tuple[ToolDefinition, ...]:
        key = (session_id, country_id)
        scoped = getattr(type(self.provider), "contextual_catalog", None)
        if scoped is not None and (raw := scoped(self.provider, session_id, country_id)) is not None:
            return tuple(_definition(item) for item in raw)
        with self._lock:
            if key in self._catalog:
                return self._catalog[key]
            if self.provider is None:
                values: tuple[ToolDefinition, ...] = ()
            else:
                raw = self.provider.catalog(
                    session_id=session_id,
                    country_id=country_id,
                )
                values = tuple(_definition(item) for item in raw)
                names = [item.name for item in values]
                if len(names) != len(set(names)):
                    raise ToolRegistryError("Tool provider returned duplicate names")
            self._catalog[key] = values
            return values

    def invalidate_catalog(
        self,
        session_id: str | None = None,
        country_id: str | None = None,
    ) -> None:
        """Refresh provider capabilities without rebuilding the harness."""
        with self._lock:
            if session_id is None and country_id is None:
                self._catalog.clear()
                return
            self._catalog = {
                key: value
                for key, value in self._catalog.items()
                if not (
                    (session_id is None or key[0] == session_id)
                    and (country_id is None or key[1] == country_id)
                )
            }

    @staticmethod
    def _allowed(role: AgentRole, tool: ToolDefinition) -> bool:
        return tool.domain in ROLE_DOMAINS[role] or (
            tool.application_id == "event_choices" and role != AgentRole.SUPREME
            and "event_department:"+role.value in tool.tags)

    def initial(self, role: AgentRole) -> list[ToolDefinition]:
        return list(CORE_TOOLS) if ROLE_DOMAINS[role] else []

    def scoped_catalog(self, session_id: str, country_id: str, role: AgentRole) -> tuple[ToolDefinition, ...]:
        return tuple(tool for tool in self.catalog(session_id, country_id) if self._allowed(role, tool))

    def search(
        self,
        *,
        session_id: str,
        country_id: str,
        role: AgentRole,
        query: str,
        limit: int = 8,
        read_only_only: bool = False,
    ) -> list[ToolDefinition]:
        words = [item for item in re.split(r"[^\w.-]+", query.lower()) if item]
        candidates: list[tuple[float, ToolDefinition]] = []
        for tool in self.catalog(session_id, country_id):
            if not self._allowed(role, tool):
                continue
            if read_only_only and not tool.read_only:
                continue
            haystack = " ".join(
                [tool.name, tool.description, tool.domain, *tool.tags]
            ).lower()
            score = sum(
                4.0 if word == tool.name.lower() else 2.0 if word in tool.name.lower() else 1.0
                for word in words
                if word in haystack
            )
            if not words and self._allowed(role, tool):
                score = 0.1
            if score > 0:
                candidates.append((score, tool))
        candidates.sort(key=lambda item: (-item[0], item[1].name))
        return [tool for _, tool in candidates[: max(1, min(limit, 32))]]

    def resolve(
        self,
        *,
        session_id: str,
        country_id: str,
        role: AgentRole,
        names: list[str],
        include_plan_actions: bool = False,
    ) -> list[ToolDefinition]:
        by_name = {tool.name: tool for tool in self.catalog(session_id, country_id)}
        resolved: list[ToolDefinition] = []
        for name in names:
            tool = by_name.get(name)
            if tool is None or not self._allowed(role, tool):
                raise ToolRegistryError("Tool is unavailable in this responsibility scope")
            if not tool.read_only and not include_plan_actions:
                raise ToolRegistryError(
                    f"Planning queries may only call read-only tools; {name!r} is a writable, "
                    "structured-plan-only action. Loading it returns metadata, not callable access. "
                    "Use search_tools to discover its read-only parameter query and pass the action "
                    "name as a query argument, not as the function to call. Put the exact action "
                    "and current parameter evidence into your final structured plan."
                )
            resolved.append(tool)
        return resolved

    def application_owner(
        self,
        *,
        session_id: str,
        country_id: str,
        name: str,
    ) -> str | None:
        for tool in self.catalog(session_id, country_id):
            if tool.name == name:
                return tool.application_id
        return None

    def invoke(
        self,
        *,
        session_id: str,
        country_id: str,
        role: AgentRole,
        name: str,
        arguments: dict[str, Any],
    ) -> Mapping[str, Any]:
        tool, = self.resolve(session_id=session_id, country_id=country_id, role=role, names=[name])
        action_domain = tool.parameters.get('properties', {}).get('action_type', {}).get('enum')
        if action_domain is not None and arguments.get('action_type') not in action_domain:
            raise ToolRegistryError("Action is unavailable in this responsibility scope")
        if self.provider is None:
            raise ToolRegistryError("No tool provider is configured")
        from .native import EVENT_QUERY_DEPARTMENT
        token = EVENT_QUERY_DEPARTMENT.set(role.value if tool.application_id == "event_choices" else None)
        try:
            value = self.provider.invoke(
                session_id=session_id,
                country_id=country_id,
                name=name,
                arguments=arguments,
            )
        finally:
            EVENT_QUERY_DEPARTMENT.reset(token)
        if not isinstance(value, Mapping):
            raise ToolRegistryError(f"Tool {name!r} returned a non-object result")
        return value


class ModelToolSession:
    """Stateful tool surface for one model turn; discovery never grants writes."""

    def __init__(
        self,
        registry: LazyToolRegistry,
        *,
        session_id: str,
        country_id: str,
        role: AgentRole,
        max_tool_schemas: int = PRODUCT_CONTEXT_DEFAULTS["max_tool_schemas"],
        query_timeout_seconds: float = PRODUCT_CONTEXT_DEFAULTS["query_timeout_seconds"],
        query_memory_bytes: int = PRODUCT_CONTEXT_DEFAULTS["query_memory_bytes"],
        query_max_suspensions: int = PRODUCT_CONTEXT_DEFAULTS["query_max_suspensions"],
        query_max_output_chars: int = PRODUCT_CONTEXT_DEFAULTS["query_max_output_chars"],
    ) -> None:
        self.registry = registry
        self.session_id = session_id
        self.country_id = country_id
        self.role = role
        self.max_tool_schemas = max_tool_schemas
        self.loaded: dict[str, ToolDefinition] = {
            tool.name: tool for tool in registry.initial(role)
        }
        self.capabilities = registry.scoped_catalog(session_id, country_id, role)
        self.loaded.update({tool.name: tool for tool in self.capabilities
                            if tool.read_only and {'native_capability_discovery', 'observation_detail'} & set(tool.tags)})
        self.sandbox = MontyReadOnlySandbox(
            registry,
            timeout_seconds=query_timeout_seconds,
            memory_bytes=query_memory_bytes,
            max_suspensions=query_max_suspensions,
            max_output_chars=query_max_output_chars,
            observation_callback=self._record_observation,
        )
        self.query_tools_used: list[str] = []
        self.observations: list[dict[str, Any]] = []
        self.native_offers: dict[tuple[str, str], CurrentNativeOffer] = {}
        self.timings: list[dict[str, Any]] = []

    def evidence(self) -> list[dict[str, Any]]:
        """Bounded factual handoff, separate from a model-authored brief."""
        return json.loads(json.dumps(self.observations[-16:]))

    def _record_observation(self, name: str, arguments: dict[str, Any], result: Mapping[str, Any]) -> None:
        if result.get("schema") == "automatic_saved_targets.v1":
            tool = self.loaded.get(name)
            action = arguments.get("action_type")
            if tool is not None and name.endswith("__inspect_saved_targets"):
                for offer in result["instances"]:
                    if offer["action_type"] == action and offer["application_id"] == tool.application_id:
                        signature = json.dumps(offer["parameters"], sort_keys=True)
                        self.native_offers[(action, offer["instance_id"])] = CurrentNativeOffer(
                            tool.application_id, signature, deepcopy(offer["parameters"]),
                        )
            self.observations.append({"tool": name, "arguments": deepcopy(arguments),
                "evidence_kind": "saved_targets_need_live_validation", "result": deepcopy(dict(result))})
            return
        if result.get('schema') == 'scientific_computation.v1':
            self.observations.append({'tool': name,
                'arguments': {k: deepcopy(arguments[k]) for k in ('binding', 'variables') if k in arguments},
                'evidence_kind': 'model_program_computation_not_game_rule',
                'result': deepcopy(dict(result))})
            return
        if result.get('schema') in {'construction_search.v1', 'construction_search.v2', 'market_intent.v1', 'native_action_query.v1'}:
            tool = self.loaded.get(name)
            construction = result["schema"].startswith("construction_search")
            if tool is not None and tool.application_id and (
                result.get("status") == "native_valid" or construction and result.get("status") == "observed"
            ):
                from iag.applications.native_tools import instance_query_name

                expected = ("build_building" if construction else arguments.get("action_type") or
                            {"buy": "market_buy_resource", "sell": "market_sell_resource"}.get(arguments.get("direction")))
                for action in self.capabilities:
                    if (action.read_only or action.application_id != tool.application_id
                            or action.name != expected or not name.endswith("__" + instance_query_name(action.name))):
                        continue
                    for row in result.get("instances", []):
                        handle = row.get("instance_id")
                        if (isinstance(handle, str) and row.get("action_type", action.name) == action.name
                                and row.get("application_id", tool.application_id) == tool.application_id):
                            parameters = row.get("parameters")
                            if construction and all(k in row for k in ("colony", "zone", "building")):
                                parameters = {"colony_id": row["colony"], "zone_id": row["zone"],
                                              "building_id": row["building"]}
                            identity = ({"open_event_id": parameters["open_event_id"]}
                                        if action.name == "select_event_option" and isinstance(parameters, dict)
                                        and "open_event_id" in parameters else parameters)
                            fingerprint = json.dumps(identity, sort_keys=True) if isinstance(identity, dict) else handle
                            self.native_offers[(action.name, handle)] = CurrentNativeOffer(
                                tool.application_id, fingerprint, deepcopy(parameters) if isinstance(parameters, dict) else None,
                            )
            self.observations.append({'tool':name, 'arguments':deepcopy(arguments),
                'evidence_kind':'actual_read_only_tool_result', 'result':deepcopy(dict(result))})
            return
        if name == ECONOMIC_CATALOG or result.get('schema') in {
            'economic_detail.v1', 'economic_query.v1', 'military_runtime_query.v1',
            'military_known_hyperlane_paths.v1', 'ogas.diplomatic_menu.v1', 'ogas.player_topbar.v1',
        }:
            raw = json.dumps(result, sort_keys=True, separators=(',', ':'))
            self.observations.append({'tool': name, 'arguments': deepcopy(arguments),
                                     'evidence_kind': 'actual_read_only_tool_result',
                                     'result_sha256': hashlib.sha256(raw.encode()).hexdigest(),
                                     'result': json.loads(raw)})
            return
        if not isinstance(result.get("instances"), list):
            return
        raw = json.dumps(result, sort_keys=True, separators=(",", ":"))
        summary = {key: result[key] for key in (
            "status", "reason", "domain_sizes", "domain_complete", "domain_truncated",
            "domain_status", "next_offset", "continuation", "evaluated", "variant_gaps",
        ) if key in result}
        summary["instances"] = [{key: offer[key] for key in (
            "instance_id", "action_type", "application_id", "parameters", "snapshot",
            "validation_evidence_id",
        ) if key in offer} for offer in result["instances"][:16]]
        summary["rejected"] = list(result.get("rejected", []))[:16]
        if "candidate_evidence" in result:
            # Keep sourced presentation facts in the existing expert/department
            # handoff; an authored brief must not replace the underlying evidence.
            summary["candidate_evidence"] = deepcopy(result["candidate_evidence"])
        summary["scope"] = (
            "This is one bounded candidate page. Rejections apply only to tested tuples; "
            "an incomplete/empty page does not establish that the action or all targets are illegal. "
            "Use an exact semantic target or meaningful discovery constraints; do not invent parameters. "
            "An offered instance is not an executed action; fresh validation still occurs at submission."
        )
        self.observations.append({"tool": name, "arguments": arguments,
            "evidence_kind": "actual_read_only_tool_result", "result_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            "result": summary})

    def schemas(self) -> list[dict[str, Any]]:
        discovery = {tool.name for tool in CORE_TOOLS}
        core = [tool for tool in self.loaded.values() if tool.name in discovery]
        optional = [tool for tool in self.loaded.values() if tool.name not in discovery]
        # Prefer queries explicitly loaded most recently. Others remain available
        # through the scoped read-only query tool.
        return [tool.schema() for tool in (*core, *optional[-self.max_tool_schemas:])]

    def _instance_queries(self, tool):
        from iag.applications.native_tools import instance_query_name

        route = instance_query_name(tool.name)
        return [query.name for query in self.capabilities
                if query.read_only and query.application_id == tool.application_id
                and (query.name.endswith(route) or (
                    query.name.endswith("__inspect_saved_targets")
                    and tool.name in query.parameters["properties"]["action_type"]["enum"]))]

    def capability_directory(self) -> dict[str, Any]:
        """A turn-stable projection of the authorized registry, never a second registry."""
        if self.role == AgentRole.SUPREME:
            return {"role": self.role.value, "actions": [], "preloaded_queries": [],
                    "department_responsibilities": {
                        "economy": "Economic development, production and research outcomes",
                        "military": "Readiness, defense and force deployment outcomes",
                        "diplomacy": "Foreign relations and diplomatic outcomes"},
                    "policy": "Set strategic objectives. Departments decide operational means; no operational tools are assigned to this role."}
        return {
            "role": self.role.value,
            "policy": (
                "Native game commands require fresh legal instances. Galaxy Meeting political actions use their "
                "business contracts and current political records, not Native instances. A custom political "
                "agreement can exist without a game counterpart. All writes are structured-plan-only."
                if self.role == AgentRole.DIPLOMACY else
                "Assigned capability is not current legality. Query fresh instances; writes are structured-plan-only. "
                "An empty actions list means no execution grant for this role in this window. Return tasks=[] and explain the wait."
            ),
            "actions": [{"action_type": tool.name, "description": tool.description,
                         "application_id": tool.application_id, "arguments_schema": tool.parameters,
                         "instance_queries": self._instance_queries(tool)}
                        for tool in self.capabilities if not tool.read_only],
            "preloaded_queries": [tool.name for tool in self.loaded.values()
                                  if tool.name not in {item.name for item in CORE_TOOLS}],
        }

    def plan_action_errors(self, document: dict[str, Any]) -> list[dict[str, Any]]:
        """Advisory matches from this role's registry projection; never rewrite intent."""
        actions = [{'action_type': tool.name, 'description': tool.description}
                   for tool in self.registry.scoped_catalog(self.session_id, self.country_id, self.role)
                   if not tool.read_only]
        names = {item['action_type'] for item in actions}
        errors = []
        tasks = document.get('tasks', [])
        if not isinstance(tasks, list):
            return errors  # The existing plan validator reports structural errors.
        for task in tasks:
            if not isinstance(task, dict) or not isinstance(task.get('action'), dict):
                continue
            name = task['action'].get('action_type')
            if not isinstance(name, str) or name in names:
                continue
            issue = {'node_id': task.get('node_id'), 'action_type': name}
            words = set(re.findall(r'[a-z0-9]+', name.lower()))
            if words & {'assess', 'analyze', 'analyse', 'evaluate', 'summarize', 'summarise', 'report', 'record'}:
                issue.update(kind='analysis_step_not_action', guidance=(
                    'Move this analysis into objective/strategy_summary, remove its operational task, '
                    'and explicitly repair depends_on references and the task graph. Do not replace '
                    'analysis with an unrelated executable action.'))
            else:
                ranked = []
                for item in actions:
                    candidate = item['action_type']
                    similarity = SequenceMatcher(None, name.lower(), candidate.lower()).ratio()
                    terms = set(re.findall(r'[a-z0-9]+', (candidate+' '+item['description']).lower()))
                    overlap = len(words & terms) / max(1, len(words))
                    if similarity >= .78 or (len(words & terms) >= 2 and overlap >= .8):
                        ranked.append((max(similarity, overlap*.85), candidate))
                candidates = [name for _, name in sorted(ranked, key=lambda x: (-x[0], x[1]))[:3]]
                issue.update(kind='unknown_or_unavailable_action', candidates=candidates,
                    guidance=('Did you mean one of these authorized actions? These are suggestions, not aliases or proof of legality. '
                              if candidates else 'No reliable authorized action match was found. ')
                    + 'Choose explicitly from the authorized catalog with evidenced parameters, or return an honest wait plan.')
            errors.append(issue)
        return errors

    def current_offer_errors(self, document: dict[str, Any]) -> dict[int, list[str]]:
        """Only accept offers emitted by this role's current read-only tool session."""
        native = {tool.name for tool in self.capabilities if "native_session_post" in tool.tags and not tool.read_only}
        seen, errors = set(), {}
        for index, task in enumerate(document.get("tasks", [])):
            action = task["action"]
            name = action["action_type"]
            if name not in native:
                continue
            handle = action.get("arguments", {}).get("instance_id")
            offer = self.native_offers.get((name, handle)) if isinstance(handle, str) else None
            if offer is None:
                errors[index] = [f"{name}: select an instance_id returned by this role's current Native query"]
                continue
            key = (name, offer.application_id, offer.deduplication_key)
            if key in seen:
                errors[index] = [f"{name}: keep only one option per open event" if name == "select_event_option"
                                 else f"{name}: duplicate target in this plan; keep one task per current offer"]
            seen.add(key)
        return errors

    def query_error_feedback(self, name: str, arguments: Mapping[str, Any], error: Exception) -> dict[str, Any]:
        """Explain a failed read call without exposing foreign schemas or executing a retry."""
        scoped = self.registry.scoped_catalog(self.session_id, self.country_id, self.role)
        reads = {tool.name: tool for tool in (*self.registry.initial(self.role), *scoped) if tool.read_only}
        result = {'success': False, 'error': f'{type(error).__name__}: {error}', 'automatic_retry': False}
        tool = reads.get(name)
        if tool is None:
            ranked = sorted(((SequenceMatcher(None, name, candidate).ratio(), candidate)
                             for candidate in reads), key=lambda item: (-item[0], item[1]))
            candidates = [candidate for score, candidate in ranked
                          if score >= .82 and score >= ranked[0][0] - .08][:3]
            result.update(error_kind='unknown_or_unavailable_query', candidates=candidates,
                          guidance='Use an exact authorized read-only tool name; suggestions are not aliases. Load it first if necessary. No call was retried.')
            return result
        if name in {"etc__inspect_diplomatic_menu", "etc__inspect_player_topbar"}:
            self.observations.append({"tool": name, "arguments": {},
                                      "result": {"schema": "player_interface_unavailable", "status": "unavailable"}})
        properties = tool.parameters.get('properties', {})
        missing = sorted(set(tool.parameters.get('required', [])) - set(arguments))
        unknown = sorted(set(arguments) - set(properties)) if properties else []
        if missing or unknown:
            result.update(error_kind='query_arguments', missing_parameters=missing,
                          unrecognized_parameters=unknown, parameters_schema=tool.parameters,
                          guidance='Correct the argument keys using this authorized schema. This is a query-argument error, not evidence of game illegality. Do not guess parameter values or instance handles.')
        else:
            result.update(error_kind='query_failed', guidance='Inspect the reported failure and current evidence. No automatic retry or permission change was performed.')
        return result

    def handle(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        started = perf_counter()
        completed = False
        try:
            reply = self._handle(name, arguments)
            completed = reply.get("success") is True
            return reply
        finally:
            elapsed = perf_counter() - started
            self.timings.append({"role": self.role.value, "tool": name, "seconds": elapsed,
                                 "budget_seconds": TOOL_LATENCY_BUDGET_SECONDS,
                                 "within_budget": elapsed <= TOOL_LATENCY_BUDGET_SECONDS,
                                 "completed": completed})

    def _action_details(self, tool):
        details = {"action_type": tool.name, "arguments_schema": tool.parameters}
        if "native_session_post" in tool.tags:
            details["instance_queries"] = self._instance_queries(tool)
            if tool.native_target_fields is not None:
                details["target_fields"] = tool.native_target_fields
        return details

    def _handle(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        values = dict(arguments)
        if not ROLE_DOMAINS[self.role]:
            raise ToolRegistryError("This role receives strategic context, not operational tools")
        if name == "search_tools":
            query = str(values.get("query") or "")
            found = self.registry.search(
                session_id=self.session_id,
                country_id=self.country_id,
                role=self.role,
                query=query,
                limit=int(values.get("limit", 8) or 8),
                read_only_only=False,
            )
            return {
                "success": True,
                "count": len(found),
                "tools": [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "domain": tool.domain,
                        "application_id": tool.application_id,
                        "read_only": tool.read_only,
                        "use": "load_and_query" if tool.read_only else "structured_plan_only",
                        **(self._action_details(tool) if not tool.read_only else {}),
                    }
                    for tool in found
                ],
                "write_policy": (
                    "Only read-only tools may be loaded or called here. For a write, "
                    "copy its exact action_type and argument schema into a structured plan; "
                    "the Scheduler/Broker validates and submits it later. A contract is not "
                    "proof of current legality: query current parameter instances first."
                ),
            }
        if name == "load_tools":
            raw_names = values.get("names", [])
            if not isinstance(raw_names, list):
                raise ToolRegistryError("load_tools.names must be an array")
            tools = self.registry.resolve(
                session_id=self.session_id,
                country_id=self.country_id,
                role=self.role,
                names=[str(item) for item in raw_names],
                include_plan_actions=True,
            )
            queries = [tool for tool in tools if tool.read_only]
            for tool in queries:
                self.loaded.pop(tool.name, None)
                self.loaded[tool.name] = tool
            return {
                "success": True,
                "loaded": [tool.name for tool in queries],
                "schemas": [tool.schema() for tool in queries],
                "query_interface": {
                    "calling_convention": (
                        "Use the exact loaded name, including its Application prefix; "
                        "short names are not aliases. For Monty, assign the output to result. "
                        "Set the query's inputs.arguments object using the corresponding "
                        "function schema; it becomes the variable arguments inside Monty. "
                        "When its schema is listed in this request, the function can also be called directly."
                    ),
                    "templates": [
                        {"tools": [tool.name],
                         "code": f"result = call_tool({json.dumps(tool.name)}, arguments)",
                         "required_arguments": tool.parameters.get("required", [])}
                        for tool in queries
                    ],
                },
                "plan_actions": [
                    {**self._action_details(tool), "use": "structured_plan_only"}
                    for tool in tools if not tool.read_only
                ],
            }
        if name == "run_readonly_query":
            raw_tools = values.get("tools", [])
            if not isinstance(raw_tools, list):
                raise ToolRegistryError("run_readonly_query.tools must be an array")
            unloaded = [
                str(item)
                for item in raw_tools
                if str(item) not in self.loaded
            ]
            if unloaded:
                # Distinguish a missing read-tool load from an action that must
                # never become callable, even after load_tools returns its schema.
                self.registry.resolve(session_id=self.session_id, country_id=self.country_id,
                                      role=self.role, names=unloaded)
                raise ToolRegistryError(
                    "Tools must be loaded before query use: "
                    + ", ".join(sorted(unloaded))
                    + ". Call load_tools with these exact names first."
                )
            raw_inputs = values.get("inputs", {})
            if not isinstance(raw_inputs, dict):
                raise ToolRegistryError("run_readonly_query.inputs must be an object")
            observation_start = len(self.observations)
            try:
                result = self.sandbox.execute(
                    session_id=self.session_id,
                    country_id=self.country_id,
                    role=self.role,
                    code=str(values.get("code") or ""),
                    tool_names=[str(item) for item in raw_tools],
                    inputs=raw_inputs,
                )
            except SandboxQueryError as error:
                # A callback can succeed before Monty formatting/output fails.
                # Retain its bounded evidence without rerunning the callback.
                fresh = self.observations[observation_start:]
                evidence = fresh[-16:]
                while evidence and len(json.dumps(evidence).encode()) > self.sandbox.max_output_chars:
                    evidence = evidence[:-1]
                return {
                    "success": False, "error": str(error), "query_completed": False,
                    "automatic_retry": False, "completed_read_evidence": evidence,
                    "evidence_truncated": len(evidence) != len(fresh),
                    "guidance": (
                        "The query program failed; completed_read_evidence contains only actual "
                        "read callback results from this attempt, not a successful whole program "
                        "or executed actions. Use their exact handles and partial-domain scope. "
                        "Do not print large raw responses; project only needed fields into result, "
                        "or call the already loaded read-only function directly."
                    ),
                }
            self.query_tools_used.extend(result.tools_used)
            return {
                "success": True,
                "result": result.result,
                "stdout": result.stdout,
                "tools_used": result.tools_used,
                "provenance": {
                    "kind": "read_only_callbacks" if result.tools_used else "computation_only",
                    "queried_callbacks": result.tools_used,
                    "meaning": (
                        "Callbacks were invoked; use each result's source and freshness metadata."
                        if result.tools_used else
                        "No observation tool was called. This is model-authored computation, "
                        "not fresh game evidence or verification of its input assertions."
                    ),
                },
            }
        tool = self.loaded.get(name)
        if tool is None:
            self.registry.resolve(session_id=self.session_id, country_id=self.country_id,
                                  role=self.role, names=[name])
            raise ToolRegistryError(
                f"Tool {name!r} has not been discovered and loaded in this turn"
            )
        if not tool.read_only:
            raise ToolRegistryError(
                f"Tool {name!r} is writable; use a PlanBook action instead"
            )
        result = self.registry.invoke(
            session_id=self.session_id,
            country_id=self.country_id,
            role=self.role,
            name=name,
            arguments=values,
        )
        result = bound_named_query(name, values, result, self.sandbox.max_output_chars)
        self._record_observation(name, values, result)
        scope = ({"page_scope": self.observations[-1]["result"]["scope"]}
                 if isinstance(result.get("instances"), list)
                 and result.get('schema') not in {'construction_search.v1', 'construction_search.v2', 'market_intent.v1',
                                                  'native_action_query.v1', 'automatic_saved_targets.v1'} else {})
        return {"success": True, **scope, "result": dict(result)}


class MontyReadOnlySandbox:
    """Execute model-authored queries inside Monty, never host eval or exec."""

    def __init__(
        self,
        registry: LazyToolRegistry,
        *,
        timeout_seconds: float = PRODUCT_CONTEXT_DEFAULTS["query_timeout_seconds"],
        memory_bytes: int = PRODUCT_CONTEXT_DEFAULTS["query_memory_bytes"],
        max_suspensions: int = PRODUCT_CONTEXT_DEFAULTS["query_max_suspensions"],
        max_output_chars: int = PRODUCT_CONTEXT_DEFAULTS["query_max_output_chars"],
        observation_callback: Callable | None = None,
    ) -> None:
        self.registry = registry
        self.timeout_seconds = float(timeout_seconds)
        self.memory_bytes = int(memory_bytes)
        self.max_suspensions = int(max_suspensions)
        self.max_output_chars = int(max_output_chars)
        self.observation_callback = observation_callback

    def execute(
        self,
        *,
        session_id: str,
        country_id: str,
        role: AgentRole,
        code: str,
        tool_names: list[str] | None = None,
        inputs: dict[str, Any] | None = None,
    ) -> SandboxQueryResult:
        if not isinstance(code, str) or not code.strip():
            raise SandboxQueryError("Query code must be a non-empty string")
        if len(code) > 24_000:
            raise SandboxQueryError("Query program exceeds 24000 characters")
        try:
            from pydantic_monty import CollectString, Monty
        except ImportError as error:
            raise MontyUnavailableError(
                "pydantic-monty is required for programmatic read-only queries"
            ) from error

        loaded = self.registry.resolve(
            session_id=session_id,
            country_id=country_id,
            role=role,
            names=list(tool_names or []),
        )
        loaded_by_name = {tool.name: tool for tool in loaded}
        tools_used: list[str] = []

        def checked_call(name: str, arguments: Mapping[str, Any] | None = None) -> Any:
            tool = loaded_by_name.get(str(name))
            if tool is None:
                raise PermissionError(f"Tool {name!r} was not loaded for this query")
            if not tool.read_only:
                raise PermissionError(f"Tool {name!r} is writable")
            if len(tools_used) >= self.max_suspensions:
                raise RuntimeError("Read-only tool call budget exhausted")
            values = dict(arguments or {})
            # Round-trip through JSON so only data, not host objects, escapes.
            encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
            if len(encoded) > 64_000:
                raise ValueError("Tool arguments exceed 64000 characters")
            response = self.registry.invoke(
                session_id=session_id,
                country_id=country_id,
                role=role,
                name=tool.name,
                arguments=json.loads(encoded),
            )
            response = bound_named_query(tool.name, values, response, self.max_output_chars)
            rendered = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
            if len(rendered) > 512_000:
                raise ValueError("Read-only tool response exceeds 512000 characters")
            tools_used.append(tool.name)
            if self.observation_callback is not None:
                self.observation_callback(tool.name, json.loads(encoded), json.loads(rendered))
            return json.loads(rendered)

        external: dict[str, Any] = {"call_tool": checked_call}

        def bind_query(name: str) -> Callable[..., Any]:
            def query(arguments: Mapping[str, Any] | None = None, **kwargs: Any) -> Any:
                if arguments is not None and not isinstance(arguments, Mapping):
                    raise TypeError("Use keyword arguments or one argument object")
                values = dict(arguments or {})
                if values.keys() & kwargs.keys():
                    raise TypeError("Duplicate query argument")
                values.update(kwargs)
                return checked_call(name, values)
            return query

        for tool in loaded:
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tool.name):
                external[tool.name] = bind_query(tool.name)
        limits = {
            "max_feed_duration_secs": self.timeout_seconds,
            "max_memory": self.memory_bytes,
            "max_recursion_depth": 100,
            "max_suspensions": self.max_suspensions,
            "max_total_sleep_secs": 0.0,
        }
        source = code.strip()
        stdout = CollectString(max_bytes=self.max_output_chars)
        rendered_output = CollectString(max_bytes=self.max_output_chars)
        try:
            with Monty(max_processes=1) as pool, pool.checkout(
                    script_name="harness_query.py",
                    limits=limits,
                    type_check=False,
                ) as session:
                    session.feed_run(
                        source,
                        inputs={
                            **(inputs or {}),
                            "session_id": session_id,
                            "country_id": country_id,
                        },
                        external_lookup=external,
                        print_callback=stdout,
                    )
                    session.feed_run(
                        "import json\nprint(json.dumps(result, ensure_ascii=False, sort_keys=True))",
                        external_lookup=external,
                        print_callback=rendered_output,
                    )
        except (MontyUnavailableError, SandboxQueryError):
            raise
        except Exception as error:
            raise SandboxQueryError(
                f"Monty read-only query failed: {type(error).__name__}: {error}"
                + "\nExact loaded callback names (do not strip prefixes): "
                + json.dumps(sorted(loaded_by_name))
                + ". Use result = call_tool('exact_loaded_name', {argument_name: value}), "
                "with arguments from that tool's schema, or call the loaded tool directly. "
                "The output variable must be named result. No automatic query retry occurred; "
                f"completed read callbacks before this error: {json.dumps(tools_used)}."
            ) from error
        rendered = rendered_output.output.strip()
        if not rendered:
            raise SandboxQueryError("Monty query produced no result")
        if len(rendered) > self.max_output_chars:
            raise SandboxQueryError("Monty query output exceeded the configured limit")
        try:
            result = json.loads(rendered)
        except json.JSONDecodeError as error:
            raise SandboxQueryError("Monty result was not JSON-serializable") from error
        return SandboxQueryResult(
            result=result,
            stdout=stdout.output[: self.max_output_chars],
            tools_used=tools_used,
        )
