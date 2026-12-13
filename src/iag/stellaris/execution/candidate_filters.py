"""Reusable scan-time pushdown filters for saved candidate providers.

Lower execution layer only: these helpers inspect rule-definition syntax and
validated semantic parameter fields. They never import applications or
native_discovery and never choose between gameplay alternatives; equality
narrowing is a pure restriction of the scan domain.
"""
from __future__ import annotations

import re
from typing import Annotated

from pydantic import ConfigDict, ValidationError, create_model

from .action_registry import RESOURCE_KEY_RE

# Per-probe save-side scan budget and internal scan row cap shared by the
# construction and removal candidate providers. These bound the backend scan
# of ONE call; model-facing output slicing stays owned by the caller's limit.
ENUMERATION_BUDGET = 256
SCAN_ROW_CAP = 64

_JOB_MODIFIER_RE = re.compile(r"^job_([A-Za-z0-9_]+)_(?:add|mult)$")
_PRODUCES_MODIFIER_RE = re.compile(r"^([a-z0-9_]+)_produces_(?:add|mult)$")

_MODIFIER_SCOPES = {"modifier", "planet_modifier", "country_modifier",
                    "triggered_planet_modifier", "triggered_country_modifier",
                    "triggered_district_planet_modifier"}
_BRANCH_SCOPES = {"if", "else_if", "else", "technology_swap", "custom_tooltip"}


def validate_where(spec, where):
    """Validate a partial semantic-target filter against the action's target model.

    Every key must be a declared target field; every value must satisfy the
    field's own constrained annotation. Validation happens per-field so no
    full target is ever fabricated for partial input.
    """
    if where is None:
        return None
    if type(where) is not dict or not all(type(key) is str for key in where):
        raise ValueError("Semantic target filters require a string-keyed object")
    model = spec.target_model
    fields = model.model_fields
    unknown = sorted(set(where) - set(fields))
    if unknown:
        raise ValueError(f"Unknown semantic target fields: {', '.join(unknown)}")
    validated = {}
    for key, value in where.items():
        annotation = Annotated[fields[key].annotation, *fields[key].metadata] \
            if fields[key].metadata else fields[key].annotation
        partial = create_model(
            f"_WhereField_{model.__name__}_{key}",
            __config__=ConfigDict(extra="forbid", strict=model.model_config.get("strict", False)),
            **{key: (annotation, ...)},
        )
        try:
            validated[key] = getattr(partial.model_validate({key: value}), key)
        except ValidationError as error:
            raise ValueError(f"Invalid semantic target filter for {key!r}") from error
    return validated


def validate_resource_key(resource_key):
    if resource_key is None:
        return None
    if type(resource_key) is not str or not 1 <= len(resource_key) <= 160 \
            or not RESOURCE_KEY_RE.fullmatch(resource_key):
        raise ValueError("Expected a resource key")
    return resource_key


def matches_where(selected, where):
    """Exact partial equality; pure narrowing, never a fabricated target."""
    return where is None or all(selected.get(key) == value for key, value in where.items())


def _modifier_resource(interior, resource_key):
    # Only modifier names carry scope prefixes. Literal produces operands are already exact.
    if resource_key and interior.endswith("_" + resource_key):
        return resource_key
    return interior


def _leaf_operands(node):
    return {child.key for child in node.children or ()
            if child.key and child.children is None and child.operator == "="}


def _direct_produced_resources(node, resource_key=None):
    """Literal production purpose from one already-inlined definition node.

    Evidence is restricted to declared `resources { produces = ... }` operands
    and modifier keys of the `<scope>_<resource>_produces_add|mult` script form
    inside modifier scopes, retaining the full interior for boundary-checked
    membership. Cost/upkeep consumption never counts as production, and
    definition keys are never inspected.
    """
    produced = set()

    def walk(current, in_modifier):
        for child in current.children or ():
            if child.key == "resources":
                for block in child.all("produces"):
                    produced.update(_leaf_operands(block))
                walk(child, False)
            elif child.key in _MODIFIER_SCOPES:
                for operand in _leaf_operands(child):
                    match = _PRODUCES_MODIFIER_RE.fullmatch(operand)
                    if match:
                        produced.add(_modifier_resource(match.group(1), resource_key))
                walk(child, True)
            elif child.key in _BRANCH_SCOPES or child.children is not None:
                walk(child, in_modifier)
            elif in_modifier and child.key:
                match = _PRODUCES_MODIFIER_RE.fullmatch(child.key)
                if match:
                    produced.add(_modifier_resource(match.group(1), resource_key))

    walk(node, False)
    return produced


def _job_references(node):
    references = set()

    def walk(current):
        for child in current.children or ():
            if child.key and child.children is None:
                match = _JOB_MODIFIER_RE.fullmatch(child.key)
                if match:
                    references.add(match.group(1))
            if child.children is not None:
                walk(child)

    walk(node)
    return references


def produced_resources(node, rules_index=None, _seen=frozenset(), *, resource_key=None):
    """Effective production-purpose keys for one expanded definition node.

    Direct literal evidence comes first; `job_<key>_add|mult` modifiers are
    then resolved through the effective `pop_jobs` family of the same rules
    index when available, following each job's own produces/modifier chain.
    Ambiguous or unexpanded paths contribute nothing rather than a guess.
    """
    produced = set(_direct_produced_resources(node, resource_key))
    if rules_index is None:
        return produced
    for job in sorted(_job_references(node) - set(_seen)):
        from iag.rules.inline_facts import expand_definition
        roots = tuple(expand_definition(rules_index, root, source)[0]
                      for source, root in rules_index.effective_roots("pop_jobs") if root.key == job)
        if len(roots) != 1:
            continue
        produced.update(produced_resources(roots[0], rules_index, _seen | {job}, resource_key=resource_key))
    return produced


def definition_produces(rules_index, family, definition_key, node=None, *, resource_key=None):
    """Production-purpose keys for one effective definition of `family`.

    The caller's already-scanned node is preferred so inline-script expansion
    state matches the scan; a rules-index lookup is the fallback. Missing or
    ambiguous definitions yield an empty set: a resource filter then matches
    nothing instead of pretending the purpose is unknown-but-matching.
    """
    if rules_index is None:
        return produced_resources(node, resource_key=resource_key) if node is not None else frozenset()
    from iag.rules.inline_facts import expand_definition
    roots = tuple(expand_definition(rules_index, node if node is not None else root, source)[0]
                  for source, root in rules_index.effective_roots(family) if root.key == definition_key)
    if len(roots) != 1:
        return frozenset()
    return frozenset(produced_resources(roots[0], rules_index, resource_key=resource_key))
