"""Complete compact economic facts over an existing frozen observation."""

from __future__ import annotations

import re
from copy import deepcopy

from iag.harness.economic_detail import DEFINITIONS
from iag.harness.economic_observation import (
    POPULATION_CONTRACT,
    economic_projection,
    mapping,
    number,
)
from iag.rules.decision_facts import (
    DecisionFact,
    EvidenceReference,
    MetricDefinition,
    content_hash,
)
from iag.stellaris.state.research_profiles import (
    RESEARCH_STATE_CONTRACT,
    research_slot_semantics,
)


def definition(text, unit, path, scope="colony", kind="number", divisor=1):
    return MetricDefinition(
        definition=text,
        unit=unit,
        source_path=path,
        scope=scope,
        value_type=kind,
        divisor=divisor,
    )


COLONY_METRICS = {
    key: definition(
        text,
        unit,
        path,
        kind="resource_map" if key.startswith("resource_") or key == "population_by_category" else "number",
        divisor=divisor,
    )
    for key, (text, unit, path, divisor) in DEFINITIONS.items()
    if key not in {"construction", "active_jobs", "zones", "districts"}
}
COLONY_METRICS.update(
    {
        "queue_depth": definition(
            "Recorded construction queue item count",
            "items",
            "construction.queue_depth",
        ),
    }
)
PLANNER_COLONY_METRICS = {
    key: metric for key, metric in COLONY_METRICS.items()
    if key not in {"resource_production", "resource_upkeep"}
}
COUNTRY_METRICS = {
    "total_population_raw": definition(
        "Saved country total population including non-sapient pops", "pops", "num_pops_raw", "empire",
    ),
    "stockpile": definition(
        "Country resource inventory at observation",
        "resource_units",
        "stockpile",
        "empire",
        "resource_map",
    ),
    "monthly_balance": definition(
        "Saved current-month country budget balance by resource",
        "saved_monthly_budget_units",
        "monthly_balance",
        "empire",
        "resource_map",
    ),
}
QUEUE_METRICS = {
    "item_id": definition(
        "Recorded construction item identifier", "identifier", "item_id", "queue_item"
    ),
    "kind": definition(
        "Recorded construction item category",
        "category",
        "kind",
        "queue_item",
        "string",
    ),
    "building_id": definition(
        "Recorded building definition key",
        "definition_key",
        "building_id",
        "queue_item",
        "string",
    ),
    "zone_type": definition(
        "Recorded zone definition key",
        "definition_key",
        "zone_type",
        "queue_item",
        "string",
    ),
    "district_type": definition(
        "Recorded district definition key",
        "definition_key",
        "district_type",
        "queue_item",
        "string",
    ),
    "progress": definition(
        "Recorded accumulated construction work",
        "saved_construction_work",
        "progress",
        "queue_item",
    ),
    "progress_needed": definition(
        "Recorded required construction work",
        "saved_construction_work",
        "progress_needed",
        "queue_item",
    ),
    "resources": definition(
        "Resource quantities recorded on the queue item",
        "recorded_item_resource_units",
        "resources",
        "queue_item",
        "resource_map",
    ),
}
RESEARCH_METRICS = {
    "technology_id": definition(
        "Technology selected in the recorded research queue, independently of progress amount",
        "definition_key",
        "current.technology_id",
        "research_slot",
        "string",
    ),
    "progress": definition(
        "Recorded research queue progress",
        "raw_saved_research_progress",
        "current.progress",
        "research_slot",
    ),
    "queue_date": definition(
        "Date value recorded on the research queue",
        "saved_date_value",
        "current.queue_date_raw",
        "research_slot",
        "string",
    ),
    "stored_research_points": definition(
        "Recorded research points stored for this area",
        "saved_research_points",
        "stored_research_points",
        "research_slot",
    ),
    "auto_researching": definition(
        "Recorded automatic research setting",
        "boolean",
        "auto_researching",
        "research_slot",
        "boolean",
    ),
}


def _read(raw, metric):
    value = raw
    for part in metric.source_path.split("."):
        value = mapping(value).get(part)
    if metric.value_type == "resource_map":
        if not isinstance(value, dict) or not value:
            return None, "unknown"
        result = {
            k: v if number(v) else None for k, v in value.items() if isinstance(k, str)
        }
        if not result:
            return None, "unknown"
        # Observed entries are complete only for those keys, not every game resource.
        return result, "partial" if any(v is None for v in result.values()) or len(
            result
        ) != len(value) else "known"
    valid = (
        number(value)
        if metric.value_type == "number"
        else isinstance(value, str)
        if metric.value_type == "string"
        else type(value) is bool
    )
    if not valid:
        return None, "unknown"
    return value / metric.divisor if metric.value_type == "number" else value, "known"


def fact_table(rows, metrics, *, snapshot_id, source_sha):
    """Column metadata and source binding are shared; every cell is a DecisionFact."""
    output = []
    for subject, source_path, raw, labels in rows:
        values, qualities = [], {}
        for column, metric in metrics.items():
            value, quality = _read(raw, metric)
            fact = DecisionFact(
                metric=column,
                subject=subject,
                definition=metric,
                value=value,
                quality=quality,
                origin="derived" if metric.divisor != 1 else "observed",
                applicability="applies" if snapshot_id else "unknown",
                condition="source value present with declared type in this observation",
                evidence=(
                    EvidenceReference(
                        source_kind="snapshot",
                        source_id=snapshot_id or source_sha,
                        source_sha256=source_sha,
                        path=source_path + "/" + metric.source_path.replace(".", "/"),
                    ),
                ),
            )
            values.append(fact.value)
            if quality != "known":
                qualities[column] = quality
        output.append(
            {
                "subject": subject,
                "source_path": source_path,
                **labels,
                "values": values,
                "quality": qualities,
            }
        )
    counts = {"known": 0, "partial": 0, "unknown": 0}
    for row in output:
        for key in metrics:
            counts[row["quality"].get(key, "known")] += 1
    defaults = {
        "scope": next(iter(metrics.values())).scope,
        "time_basis": "snapshot game_date",
        "value_type": "number",
        "divisor": 1,
    }
    return {
        "columns": list(metrics),
        "cell_coverage": counts,
        "definition_defaults": defaults,
        "definitions": {
            key: {
                k: v
                for k, v in metric.model_dump(mode="json").items()
                if k not in defaults or defaults[k] != v
            }
            for key, metric in metrics.items()
        },
        "rows": output,
    }


def expand_facts(table, binding):
    """Lossless audit view of the compact contract, without reading live state."""
    for row in table["rows"]:
        for key, value in zip(table["columns"], row["values"], strict=True):
            metric = MetricDefinition.model_validate(
                {
                    **table["definition_defaults"],
                    **table["definitions"][key],
                }
            )
            yield DecisionFact(
                metric=key,
                subject=row["subject"],
                definition=metric,
                value=value,
                quality=row["quality"].get(key, "known"),
                origin="derived" if metric.divisor != 1 else "observed",
                applicability="applies" if binding["snapshot_id"] else "unknown",
                condition="source value present with declared type in this observation",
                evidence=(
                    EvidenceReference(
                        source_kind="snapshot",
                        source_id=binding["snapshot_id"] or binding["source_sha256"],
                        source_sha256=binding["source_sha256"],
                        path=row["source_path"]
                        + "/"
                        + metric.source_path.replace(".", "/"),
                    ),
                ),
            )


def _source_paths(value, indices):
    """Translate legacy projection offsets back to their original evidence paths."""
    if isinstance(value, dict):
        return {k: _source_paths(v, indices) for k, v in value.items()}
    if isinstance(value, list):
        return [_source_paths(v, indices) for v in value]
    if isinstance(value, str):
        return re.sub(
            r"/domains/economy/planets/(\d+)(?=/|$)",
            lambda m: (
                f"/domains/economy/planets/{indices[int(m[1])]}"
                if int(m[1]) < len(indices)
                else m[0]
            ),
            value,
        )
    return value


def evidence_projection(state, *, observation, baseline, invalidated=False, for_planning=False):
    """Caller passes responsibility-filtered state; source state is never mutated."""
    raw_domains = mapping(state.get("domains"))
    owned = deepcopy(state)
    domains = mapping(owned.get("domains"))
    economy = mapping(domains.get("economy"))
    raw_planets = economy.get("planets")
    rows, queue_rows, issues = [], [], []
    indices, retained = [], []
    seen = set()
    for index, planet in enumerate(
        raw_planets if isinstance(raw_planets, list) else []
    ):
        if not isinstance(planet, dict):
            issues.append({"index": index, "reason": "invalid_record"})
            continue
        if (
            planet.get("owner_id") is not None
            and str(planet["owner_id"]) != observation.country_id
        ):
            issues.append({"index": index, "reason": "outside_country_scope"})
            continue
        identity = planet.get("planet_id")
        if identity is None or str(identity) in seen:
            issues.append({"index": index, "reason": "missing_or_duplicate_identity"})
        seen.add(str(identity))
        indices.append(index)
        retained.append(planet)
        path = f"/domains/economy/planets/{index}"
        labels = {
            key: planet.get(key)
            for key in (
                "planet_id",
                "colony_id",
                "name",
                "name_key",
                "display_name_hint",
            )
        }
        rows.append((path, path, planet, labels))
        queue = mapping(planet.get("construction"))
        pending = queue.get("pending_items")
        if not isinstance(pending, list):
            issues.append({"index": index, "reason": "queue_items_unavailable"})
        else:
            if queue.get("queue_depth") != len(pending):
                issues.append({"index": index, "reason": "queue_count_mismatch"})
            for position, item in enumerate(pending):
                item_path = f"{path}/construction/pending_items/{position}"
                if not isinstance(item, dict):
                    issues.append(
                        {
                            "index": index,
                            "item": position,
                            "reason": "invalid_queue_item",
                        }
                    )
                queue_rows.append(
                    (
                        item_path,
                        item_path,
                        mapping(item),
                        {"planet_id": identity, "position": position},
                    )
                )
    if "economy" in domains:
        economy["planets"] = retained
    invalidated = invalidated or any(
        key in baseline and baseline[key] != getattr(observation, key)
        for key in ("session_id", "country_id", "timeline", "rules_revision")
    )
    projected = economic_projection(
        owned,
        baseline=baseline,
        game_date=observation.game_date,
        invalidated=invalidated,
    )
    target = mapping(projected.get("domains"))
    source_sha = content_hash(_json_source(raw_domains))
    binding = {
        "snapshot_id": observation.snapshot_id,
        "source_sha256": source_sha,
        "source_hash_scope": "responsibility-filtered observation domains; nonfinite values encoded as strings",
        "session_id": observation.session_id,
        "country_id": observation.country_id,
        "timeline": observation.timeline,
        "game_date": observation.game_date,
        "world_id": observation.world_id,
        "session_epoch": observation.session_epoch,
        "source_revision": observation.source_revision,
        "rules_revision": observation.rules_revision,
        "rule_correspondence": "unknown",
        "source_errors": deepcopy(observation.errors),
    }
    kwargs = {"snapshot_id": observation.snapshot_id, "source_sha": source_sha}
    if "economy" in target:
        old = target["economy"]
        colony_metrics = PLANNER_COLONY_METRICS if for_planning else COLONY_METRICS
        # Preserve endpoint trends and heuristic signals without repeating full rows.
        target["economy"] = {
            "schema": "economic_evidence.v1",
            "population_unit_contract": POPULATION_CONTRACT,
            **{key: old[key] for key in ("leader_roster", "market", "ideology", "employment_evidence") if key in old},
            "fact_contract": "decision_fact.v1",
            "binding": binding,
            "encoding": {
                "values": "aligned with columns",
                "quality_default": "known",
                "origin": "observed; divisor conversion is derived",
                "source": "row source_path plus definition source_path",
                "resource_map_domain": "recorded keys; unlisted resources have unknown values",
                "condition": "source value present with declared type in this observation",
                "applicability": "applies" if observation.snapshot_id else "unknown",
            },
            "country": fact_table(
                [
                    (
                        "country",
                        "/domains/economy/country",
                        mapping(economy.get("country")),
                        {},
                    )
                ],
                COUNTRY_METRICS,
                **kwargs,
            ),
            "colonies": fact_table(rows, colony_metrics, **kwargs),
            "construction": fact_table(queue_rows, QUEUE_METRICS, **kwargs),
            "trends": old["trends"],
            "empire_signals": old["empire_signals"],
            "trend_definition": {
                "absolute_change": "Current minus baseline value in the source metric unit",
                "percent_change": "100 * (current - baseline) / baseline for positive baseline and nonnegative current",
                "time_basis": "Exact baseline and current game-date endpoints",
                "source": "Persisted baseline and current country resource observations",
            },
            "signal_definition": {
                "kind": "descriptive_heuristic",
                "thresholds": "stability < 50; crime > 30; housing or amenities < 0; unemployed > 0; recorded profit or budget < 0",
                "time_basis": "snapshot game_date",
                "source": "Current economic metrics",
            },
            "anomalies": _source_paths(old["anomalous_planets"], indices),
            "coverage": {
                "source_records": len(raw_planets)
                if isinstance(raw_planets, list)
                else None,
                "returned_colonies": len(rows),
                "declared_colonies": economy.get("planet_count"),
                "colony_domain_complete": isinstance(raw_planets, list)
                and economy.get("planet_count") == len(rows)
                and not any(
                    i["reason"]
                    in {
                        "invalid_record",
                        "outside_country_scope",
                        "missing_or_duplicate_identity",
                    }
                    for i in issues
                ),
                "queue_domain_complete": isinstance(raw_planets, list)
                and economy.get("planet_count") == len(rows)
                and not issues,
                "issues": issues,
            },
            "source_quality_gaps": _source_paths(old["quality_gaps"], indices),
        }
        if for_planning:
            _compact_planner_evidence(target["economy"])
    if "research" in target:
        research = mapping(raw_domains.get("research"))
        fields = mapping(research.get("fields"))
        research_rows = [
            (
                area,
                f"/domains/research/fields/{area}",
                mapping(fields.get(area)),
                {
                    "area": area,
                    **research_slot_semantics(mapping(fields.get(area))),
                },
            )
            for area in ("physics", "society", "engineering")
        ]
        target["research"] = {
            "schema": "research_evidence.v1",
            "semantics": RESEARCH_STATE_CONTRACT,
            **(
                {"binding_ref": "/domains/economy/binding"}
                if "economy" in target
                else {"binding": binding}
            ),
            "slots": fact_table(research_rows, RESEARCH_METRICS, **kwargs),
            "saved_options": {
                "authority": research.get("candidate_authority"),
                "semantics": (
                    "Saved selectable keys, separate from the current queue. Null means the "
                    "list was not observed. Options do not establish live Native validity."
                ),
                "fields": {
                    area: {
                        "source_path": source,
                        **{
                            key: deepcopy(field[key]) if isinstance(field.get(key), list) else None
                            for key in ("alternatives", "always_available", "legal_candidate_ids")
                        },
                    }
                    for area, source, field, _ in research_rows
                },
            },
        }
    return projected


def _compact_planner_evidence(economy):
    """Keep values and provenance once in the default model packet."""
    signal_columns = {"free_housing_raw": "free_housing", "free_amenities_raw": "free_amenities"}
    economy["anomalies"] = [
        {"planet_id": row["planet_id"], "colony_id": row["colony_id"],
         "signals": [signal_columns.get(key, key) for key in row["signals"]]}
        for row in economy["anomalies"]
    ]
    economy["signal_definition"]["values_and_sources"] = (
        "Read the matching column in the colonies table; colony_profit:<resource> uses resource_profit."
    )
    economy["colonies"]["on_demand"] = (
        "Use economic observation tools for per-colony resource_production and resource_upkeep."
    )
    if roster := economy.get("leader_roster"):
        roster["leaders"] = [
            {key: row[key] for key in (
                "leader_id", "name", "class", "tier", "level",
                "bonus_skill_level", "age", "traits", "location", "council_location",
            ) if key in row and row[key] is not None}
            for row in roster.get("leaders", ())
        ]
        if isinstance(ideology := economy.get("ideology"), dict) and "advocate_roster" in ideology:
            ideology["advocate_roster"] = [
                {key: value for key, value in row.items() if key not in {"class", "assignment"}}
                for row in ideology["advocate_roster"]
            ]
    if employment := economy.get("employment_evidence"):
        for row in employment.values():
            # These quantities already appear in the colony fact table.
            row.pop("unemployed_raw", None)
            row.pop("unfilled_workforce_capacity_raw", None)


def _json_source(value):
    if isinstance(value, dict):
        return {str(k): _json_source(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_source(v) for v in value]
    if isinstance(value, float) and not number(value):
        return str(value)
    return value
