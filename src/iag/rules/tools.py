"""Dynamic read-only tool facade for lazy agent tool discovery."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .candidates import NativeValidator, ScopedWorldView
from .service import RuleService


def _tool(
    name: str, description: str, properties: dict[str, Any], required: list[str]
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": properties,
                "required": required,
            },
        },
    }


RULE_TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    _tool(
        "rules_catalog",
        "Browse active families or one family's keys by literal prefix. Pass next as after.",
        {"family": {"type": "string"}, "prefix": {"type": "string"}, "after": {"type": "string"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, [],
    ),
    _tool(
        "rules_field",
        "Read one field of an active definition. Omit path to list its fields. "
        "Use path ['resources','upkeep','energy'] or a child's index for repeated keys. Pass next as offset.",
        {
            "key": {"type": "string", "minLength": 1},
            "family": {"type": "string"},
            "path": {"type": "array", "items": {"type": ["string", "integer"]}},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 32},
        },
        ["key"],
    ),
    _tool(
        "rules_references",
        "Find active rules by exact field (e.g. job_physicist_add), value (e.g. a tech key) or both. "
        "Pass next as after.",
        {
            "family": {"type": "string"},
            "field": {"type": "string", "minLength": 1},
            "value": {"type": "string", "minLength": 1},
            "after": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 32},
        },
        [],
    ),
    _tool(
        "rules_search",
        "Rank configured rule definitions by exact text and key evidence.",
        {
            "text": {"type": "string", "minLength": 1, "maxLength": 512},
            "family": {"type": ["string", "null"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        },
        ["text"],
    ),
    _tool(
        "rules_lookup",
        "Look up an exact effective definition key and its source provenance.",
        {
            "key": {"type": "string", "minLength": 1, "maxLength": 256},
            "family": {"type": ["string", "null"]},
            "include_shadowed": {"type": "boolean"},
        },
        ["key"],
    ),
    _tool(
        "rules_conditions",
        "Read all condition trees. Use rules_field for one condition.",
        {
            "key": {"type": "string", "minLength": 1, "maxLength": 256},
            "family": {"type": ["string", "null"]},
        },
        ["key"],
    ),
    _tool(
        "rules_source",
        "Read full source and AST with hash verification. Use rules_field for one value.",
        {
            "key": {"type": "string", "minLength": 1, "maxLength": 256},
            "family": {"type": ["string", "null"]},
            "context_lines": {"type": "integer", "minimum": 0, "maximum": 40},
        },
        ["key"],
    ),
    _tool(
        "rules_resolve_candidates",
        "Resolve source-backed parameter candidates for the current scoped world. "
        "Results remain ineligible until native IsValid verification.",
        {
            "capability": {"type": "string", "minLength": 1, "maxLength": 200},
            "rule_keys": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 8,
            },
            "parameters": {
                "type": ["object", "null"],
                "additionalProperties": True,
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 32},
        },
        ["capability"],
    ),
    _tool(
        "rules_validate_candidate",
        "Run the registered read-only native IsValid adapter for a candidate "
        "returned by rules_resolve_candidates. Unsupported capabilities return "
        "an explicit unsupported status and are never dispatch eligible.",
        {
            "candidate_id": {
                "type": "string",
                "minLength": 64,
                "maxLength": 64,
                "pattern": "^[0-9a-f]{64}$",
            }
        },
        ["candidate_id"],
    ),
)


class RuleToolbox:
    """Small tool surface that shares one indexed RuleService."""

    def __init__(
        self,
        service: RuleService,
        *,
        world_provider: Callable[[], ScopedWorldView | None] | None = None,
        validator: NativeValidator | None = None,
    ) -> None:
        self.service = service
        self.world_provider = world_provider
        self.validator = validator

    def schemas(self) -> list[dict[str, Any]]:
        return [dict(item) for item in RULE_TOOL_DEFINITIONS]

    def call(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        try:
            if name == "rules_catalog":
                return {"ok": True, "result": self.service.catalog(**arguments)}
            if name == "rules_field":
                return {"ok": True, "result": self.service.field(**arguments)}
            if name == "rules_references":
                return {"ok": True, "result": self.service.references(**arguments)}
            if name == "rules_search":
                hits = self.service.search(
                    str(arguments["text"]),
                    family=arguments.get("family"),
                    limit=int(arguments.get("limit", 5)),
                )
                return {"ok": True, "result": [item.as_dict() for item in hits]}
            if name == "rules_lookup":
                rows = self.service.lookup(
                    str(arguments["key"]),
                    family=arguments.get("family"),
                    include_shadowed=bool(arguments.get("include_shadowed", False)),
                )
                return {"ok": True, "result": [item.as_dict() for item in rows]}
            if name == "rules_conditions":
                sections = self.service.conditions(
                    str(arguments["key"]), family=arguments.get("family")
                )
                return {
                    "ok": True,
                    "result": [item.as_dict() for item in sections],
                    "uncertain": not sections,
                    "reason": None if sections else "no_known_condition_section",
                }
            if name == "rules_source":
                return {
                    "ok": True,
                    "result": self.service.source(
                        str(arguments["key"]),
                        family=arguments.get("family"),
                        context_lines=int(arguments.get("context_lines", 0)),
                    ),
                }
            if name == "rules_resolve_candidates":
                if self.world_provider is None:
                    return {
                        "ok": False,
                        "error": "No scoped world provider is configured.",
                    }
                world = self.world_provider()
                if world is None:
                    return {
                        "ok": False,
                        "error": "No current scoped world is available.",
                    }
                resolution = self.service.resolve_candidates(
                    str(arguments["capability"]),
                    world=world,
                    parameters=arguments.get("parameters"),
                    rule_keys=tuple(arguments.get("rule_keys") or ()),
                    limit=int(arguments.get("limit", 8)),
                )
                return {"ok": True, "result": resolution.as_dict()}
            if name == "rules_validate_candidate":
                candidate_id = str(arguments["candidate_id"])
                candidate = self.service.candidate(candidate_id)
                if candidate is None:
                    return {
                        "ok": True,
                        "status": "unknown",
                        "dispatch_eligible": False,
                        "native_validation_required": True,
                        "error": "Candidate is not in the current bounded cache; resolve it again.",
                    }
                validator = self.validator or self.service.native_validator(
                    candidate.capability
                )
                if validator is None:
                    return {
                        "ok": True,
                        "status": "unsupported",
                        "dispatch_eligible": False,
                        "native_validation_required": True,
                        "reason": "no_registered_native_isvalid_adapter",
                        "candidate_id": candidate.candidate_id,
                    }
                if self.world_provider is None:
                    return {
                        "ok": True,
                        "status": "unknown",
                        "dispatch_eligible": False,
                        "native_validation_required": True,
                        "reason": "no_current_scoped_world_provider",
                        "candidate_id": candidate.candidate_id,
                    }
                world = self.world_provider()
                if world is None:
                    return {
                        "ok": True,
                        "status": "unknown",
                        "dispatch_eligible": False,
                        "native_validation_required": True,
                        "reason": "no_current_scoped_world",
                        "candidate_id": candidate.candidate_id,
                    }
                checked = self.service.validate_candidate(
                    candidate, validator, world=world
                )
                status = (
                    "native_valid"
                    if checked.dispatch_eligible
                    else "native_invalid"
                    if checked.native_is_valid is False
                    else "unknown"
                )
                return {
                    "ok": True,
                    "status": status,
                    "dispatch_eligible": checked.dispatch_eligible,
                    "native_validation_required": True,
                    "validator_source": (
                        "toolbox.validator"
                        if self.validator is not None
                        else self.service.native_validator_source(candidate.capability)
                    ),
                    "errors": list(checked.errors),
                    "evidence": checked.evidence.as_dict()
                    if checked.evidence is not None
                    else None,
                }
            return {"ok": False, "error": f"Unknown rule tool: {name}"}
        except Exception as error:  # noqa: BLE001 - tools must fail closed
            return {"ok": False, "error": str(error)}


def build_rule_toolbox(
    service: RuleService,
    *,
    world_provider: Callable[[], ScopedWorldView | None] | None = None,
    validator: NativeValidator | None = None,
) -> RuleToolbox:
    return RuleToolbox(service, world_provider=world_provider, validator=validator)
