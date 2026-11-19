"""Conservative definition facts. No game calls or runtime effect evaluation."""

from __future__ import annotations

import json
import math
from collections import Counter

from .decision_facts import (
    DecisionFact,
    EvidenceReference,
    MetricDefinition,
    RuleSourceBinding,
)
from .inline_facts import expand_definition


def job_unit_basis(index):
    """Resolve the economic batch divisor, never a population/job-count divisor.

    4.5.2 CPopJob::CalcAmountMultiplier and UpdateEconomicResources divide
    workforce by NPop::POP_BULK_UNIT_SIZE before adding economic templates.
    Ambiguous overrides and other engine versions need their own evidence.
    """
    result = {'quality': 'unknown', 'bulk_workforce': None, 'evidence': [],
              'engine_semantics': 'Stellaris 4.5.2 CPopJob::CalcAmountMultiplier / UpdateEconomicResources'}
    if index.package.game_version != '4.5.2' or index.parse_errors_for_families('defines', 'scripted_variables'):
        return result
    declarations = []
    for file, nodes in index._file_nodes.values():
        if not file.relative_path.startswith('common/defines/'):
            continue
        for node in nodes:
            if node.key == 'NPop' and node.children is not None:
                for child in node.children:
                    if child.key == 'POP_BULK_UNIT_SIZE':
                        declarations.append((file, child))
    if len(declarations) != 1:
        return result
    file, node = declarations[0]
    try:
        value = float(node.value) if node.children is None and node.operator == '=' else None
    except (TypeError, ValueError):
        value = None
    if value is None or not math.isfinite(value) or value <= 0:
        return result
    fact = DecisionFact(metric='job_resource_batch_size', subject='defines:NPop',
        definition=MetricDefinition(definition='Workforce units per economic resource-template batch',
            unit='workforce_units', value_type='number', scope='definition',
            time_basis='effective rule package', source_path='NPop/POP_BULK_UNIT_SIZE'),
        value=value, origin='literal', quality='known', applicability='definition_only',
        condition='4.5.2 engine semantics; configured definitions, runtime correspondence checked separately',
        evidence=(EvidenceReference(source_kind='rule_definition', source_id='NPop/POP_BULK_UNIT_SIZE',
            source_sha256=file.sha256, path=f'{file.relative_path}:{node.line}/NPop/POP_BULK_UNIT_SIZE'),))
    result.update(quality='known', bulk_workforce=value, evidence=[fact.model_dump(mode='json')])
    return result


def expression(node):
    """Ordered expression retaining repeated keys, operators and scope."""
    return [
        node.key,
        node.operator,
        node.value
        if node.children is None
        else [expression(child) for child in node.children],
    ]


def compile_definition_facts(
    index, key, family, *, recorded_package=None, recorded_game_version=None
):
    binding = RuleSourceBinding.from_index(
        index,
        key=key,
        family=family,
        recorded_package=recorded_package,
        recorded_game_version=recorded_game_version,
    )
    bundle = {
        "schema": "ogas.definition_facts.v1",
        "subject": f"{family}:{key}",
        "binding": binding.model_dump(mode="json"),
        "facts": [],
        "unresolved": [],
        "resource_blocks": [],
        "contextual_cost": {"quality": "unknown", "value": None},
        "actual_effect": {"quality": "unknown", "value": None},
        "job_capacity": {"quality": "unknown", "value": None},
    }
    if family not in {"buildings", "technology", "pop_jobs"} or binding.resolution != "resolved":
        bundle["unresolved"].append({"path": key, "reason": "definition_resolution"})
        return bundle
    definition = index.lookup(key, family=family)[0]
    (root,) = index.definition_nodes(definition.definition_id)
    root, origins = expand_definition(index, root, definition.source)
    if family == 'pop_jobs':
        bundle['unit_basis'] = job_unit_basis(index)

    def ref(node, path):
        source = origins.get(id(node), (definition.source, ()))[0]
        return EvidenceReference(
            source_kind="rule_definition",
            source_id=str(definition.definition_id),
            source_sha256=source.sha256,
            path=f"{source.relative_path}:{node.line}/{path}",
        )

    def number(token, source):
        evidence = []
        if isinstance(token, str) and token.startswith("@"):
            declarations = index.variable_declarations(source, token)
            if len(declarations) != 1:
                return None, evidence
            file, node = declarations[0]
            evidence.append(
                EvidenceReference(
                    source_kind="rule_definition",
                    source_id=token,
                    source_sha256=file.sha256,
                    path=f"{file.relative_path}:{node.line}/{token}",
                )
            )
            token = (
                node.value if node.operator == "=" and node.children is None else None
            )
        try:
            value = float(token)
        except (TypeError, ValueError):
            return None, evidence
        return (value if math.isfinite(value) else None), evidence

    def add(
        node,
        path,
        metric,
        text,
        unit,
        time,
        conditions,
        *,
        kind="number",
        duplicate=False,
    ):
        evidence = [ref(node, path)]
        source, chain = origins.get(id(node), (definition.source, ()))
        evidence.extend(EvidenceReference(source_kind="rule_definition", source_id="inline_dependency",
            source_sha256=f.sha256, path=f"{f.relative_path}:{n.line}/{n.key}") for f, n in chain)
        if kind == "string":
            value = json.dumps(
                expression(node), ensure_ascii=True, separators=(",", ":")
            )
        else:
            value, extra = number(node.value, source)
            evidence.extend(extra)
        if duplicate or node.operator != "=":
            value = None
        condition = (
            json.dumps(conditions, separators=(",", ":"))
            if conditions
            else "definition declaration"
        )
        fact = DecisionFact(
            metric=metric,
            subject=bundle["subject"],
            definition=MetricDefinition(
                definition=text,
                unit=unit,
                value_type=kind,
                scope="definition",
                time_basis=time,
                source_path=path,
            ),
            value=value,
            origin="literal",
            quality="known" if value is not None else "unknown",
            applicability="conflict"
            if binding.correspondence == "conflict"
            else "definition_only",
            condition=condition,
            evidence=tuple(evidence),
        )
        bundle["facts"].append(fact.model_dump(mode="json"))
        if value is None:
            bundle["unresolved"].append(
                {"path": path, "reason": "ambiguous_or_nonliteral_value"}
            )

    def walk(node, path, conditions=(), category=None):
        children = node.children or ()
        counts = Counter(child.key for child in children)
        for ordinal, child in enumerate(children):
            p = f"{path}/{child.key or '_'}[{ordinal}]"
            name = child.key
            duplicate = counts[name] > 1 and child.children is None
            if name == "inline_script":
                bundle["unresolved"].append(
                    {
                        "path": p,
                        "reason": "parameterized_inline_script",
                        "expression": expression(child),
                    }
                )
            elif name in {
                "prerequisites",
                "potential",
                "allow",
                "destroy_trigger",
                "trigger",
                "limit",
            }:
                add(
                    child,
                    p,
                    "constraint_expression",
                    "Declared scoped rule expression",
                    "ordered Clausewitz expression",
                    "definition applicability",
                    conditions,
                    kind="string",
                )
            elif name in {
                "triggered_planet_modifier",
                "triggered_country_modifier",
                "if",
                "else_if",
                "else",
                "technology_swap",
            }:
                # Preserve the entire branch, including its control predicate. No activation inference.
                branch_expression = expression(child)
                if name.startswith("triggered_"):
                    branch_expression = [name, child.operator, [expression(n)
                        for n in child.children or () if n.key in {"potential", "trigger", "limit"}]]
                branch = (*conditions, branch_expression)
                walk(child, p, branch, "modifier" if name.startswith("triggered_") else category)
            elif name == "resources":
                walk(child, p, conditions, "resources")
            elif category == "resources" and name in {"cost", "upkeep", "produces"}:
                qualifiers = tuple(expression(n) for n in child.children or ()
                    if n.key in {"trigger", "potential", "mult"})
                bundle["resource_blocks"].append({"category": name, "path": p,
                    "conditions": [*conditions, *qualifiers],
                    "operands": [n.key for n in child.children or ()],
                    "literal_shape": all(n.children is None and n.operator == "=" for n in child.children or ())})
                walk(child, p, (*conditions, *qualifiers), name)
            elif category in {"cost", "upkeep", "produces"}:
                if name == "mult":
                    add(child, p, f"base_{category}_multiplier", "Declared resource-block multiplier",
                        "dimensionless", "while the resource block applies", conditions, duplicate=duplicate)
                    continue
                if child.children is not None:
                    bundle["unresolved"].append(
                        {
                            "path": p,
                            "reason": "resource_expression",
                            "expression": expression(child),
                        }
                    )
                else:
                    add(
                        child,
                        p,
                        f"base_{category}.{name}",
                        f"Declared {name} {category} quantity",
                        f"{name} units per POP_BULK_UNIT_SIZE workforce" if family == 'pop_jobs' and category != 'cost' else f"{name} units",
                        "one construction" if category == "cost" else "one game month",
                        conditions,
                        duplicate=duplicate,
                    )
            elif name in {"modifier", "planet_modifier", "country_modifier"}:
                walk(child, p, conditions, "modifier")
            elif category == "modifier":
                if child.children is None:
                    add(
                        child,
                        p,
                        f"modifier.{name}",
                        f"Declared {name} modifier operand",
                        "script modifier operand",
                        "while the declared modifier applies",
                        conditions,
                        duplicate=duplicate,
                    )
                else:
                    bundle["unresolved"].append(
                        {
                            "path": p,
                            "reason": "modifier_expression",
                            "expression": expression(child),
                        }
                    )
            elif name == "cost" and family == "technology":
                add(
                    child,
                    p,
                    "base_research_cost",
                    "Declared technology base research cost",
                    "research points",
                    "one technology level",
                    conditions,
                    duplicate=duplicate,
                )
            elif name == "base_buildtime":
                add(
                    child,
                    p,
                    "base_buildtime",
                    "Declared base construction duration",
                    "game days",
                    "one construction",
                    conditions,
                    duplicate=duplicate,
                )
            elif name in {
                "on_build",
                "on_destroy",
                "on_research_complete",
                "feature_flags",
                "weight_modifier",
            }:
                bundle["unresolved"].append(
                    {
                        "path": p,
                        "reason": "script_or_dynamic_mechanism",
                        "expression": expression(child),
                    }
                )

    walk(root, key)
    bundle["coverage"] = {
        "facts": len(bundle["facts"]),
        "unresolved_paths": len(bundle["unresolved"]),
        "runtime_effects_evaluated": False,
        "definition_present": True,
    }
    return bundle
