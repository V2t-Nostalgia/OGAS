"""Role-scoped lazy tool discovery and bounded Monty read-only queries."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.contracts import AgentRole, ToolDefinition, ToolProvider


class ToolRegistryError(RuntimeError):
    pass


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
    AgentRole.SUPREME: {"general", "economy", "diplomacy", "military", "research"},
    AgentRole.ECONOMY: {"general", "economy", "research"},
    AgentRole.DIPLOMACY: {"general", "diplomacy"},
    AgentRole.MILITARY: {"general", "military"},
    AgentRole.RESEARCH: {"general", "research"},
    AgentRole.COORDINATOR: {"general", "economy", "diplomacy", "military", "research"},
}

CORE_TOOLS = (
    ToolDefinition(
        name="search_tools",
        description="Search discoverable capabilities for this role and domain.",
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
        description="Load exact read-only tool schemas after discovery.",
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
            "The program must assign its JSON-serializable output to result."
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
        return not tool.domain or tool.domain in ROLE_DOMAINS[role]

    def initial(self, role: AgentRole) -> list[ToolDefinition]:
        return [tool for tool in CORE_TOOLS if role in ROLE_DOMAINS]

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
    ) -> list[ToolDefinition]:
        by_name = {tool.name: tool for tool in self.catalog(session_id, country_id)}
        resolved: list[ToolDefinition] = []
        for name in names:
            tool = by_name.get(name)
            if tool is None:
                raise ToolRegistryError(f"Unknown tool: {name}")
            if not self._allowed(role, tool):
                raise ToolRegistryError(
                    f"Tool {name!r} is outside the {role.value} role scope"
                )
            if not tool.read_only:
                raise ToolRegistryError(
                    f"Monty queries may only call read-only tools; {name!r} is writable"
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
        name: str,
        arguments: dict[str, Any],
    ) -> Mapping[str, Any]:
        if self.provider is None:
            raise ToolRegistryError("No tool provider is configured")
        value = self.provider.invoke(
            session_id=session_id,
            country_id=country_id,
            name=name,
            arguments=arguments,
        )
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
        query_timeout_seconds: float = 1.0,
        query_memory_bytes: int = 32_000_000,
        query_max_suspensions: int = 32,
        query_max_output_chars: int = 16_000,
    ) -> None:
        self.registry = registry
        self.session_id = session_id
        self.country_id = country_id
        self.role = role
        self.loaded: dict[str, ToolDefinition] = {
            tool.name: tool for tool in registry.initial(role)
        }
        self.sandbox = MontyReadOnlySandbox(
            registry,
            timeout_seconds=query_timeout_seconds,
            memory_bytes=query_memory_bytes,
            max_suspensions=query_max_suspensions,
            max_output_chars=query_max_output_chars,
        )
        self.query_tools_used: list[str] = []

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self.loaded.values()]

    def handle(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        values = dict(arguments)
        if name == "search_tools":
            query = str(values.get("query") or "")
            found = self.registry.search(
                session_id=self.session_id,
                country_id=self.country_id,
                role=self.role,
                query=query,
                limit=int(values.get("limit", 8) or 8),
                read_only_only=True,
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
                    }
                    for tool in found
                ],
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
            )
            for tool in tools:
                self.loaded[tool.name] = tool
            return {
                "success": True,
                "loaded": [tool.name for tool in tools],
                "schemas": [tool.schema() for tool in tools],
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
                raise ToolRegistryError(
                    "Tools must be loaded before query use: "
                    + ", ".join(sorted(unloaded))
                )
            raw_inputs = values.get("inputs", {})
            if not isinstance(raw_inputs, dict):
                raise ToolRegistryError("run_readonly_query.inputs must be an object")
            result = self.sandbox.execute(
                session_id=self.session_id,
                country_id=self.country_id,
                role=self.role,
                code=str(values.get("code") or ""),
                tool_names=[str(item) for item in raw_tools],
                inputs=raw_inputs,
            )
            self.query_tools_used.extend(result.tools_used)
            return {
                "success": True,
                "result": result.result,
                "stdout": result.stdout,
                "tools_used": result.tools_used,
            }
        tool = self.loaded.get(name)
        if tool is None:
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
            name=name,
            arguments=values,
        )
        return {"success": True, "result": dict(result)}


class MontyReadOnlySandbox:
    """Execute model-authored queries inside Monty, never host eval or exec."""

    def __init__(
        self,
        registry: LazyToolRegistry,
        *,
        timeout_seconds: float = 1.0,
        memory_bytes: int = 32_000_000,
        max_suspensions: int = 32,
        max_output_chars: int = 16_000,
    ) -> None:
        self.registry = registry
        self.timeout_seconds = float(timeout_seconds)
        self.memory_bytes = int(memory_bytes)
        self.max_suspensions = int(max_suspensions)
        self.max_output_chars = int(max_output_chars)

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
                name=tool.name,
                arguments=json.loads(encoded),
            )
            rendered = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
            if len(rendered) > 512_000:
                raise ValueError("Read-only tool response exceeds 512000 characters")
            tools_used.append(tool.name)
            return json.loads(rendered)

        external: dict[str, Any] = {"call_tool": checked_call}
        for tool in loaded:
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tool.name):
                external[tool.name] = (
                    lambda arguments=None, _name=tool.name: checked_call(_name, arguments)
                )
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
