"""Read-only economic projections; never a replacement for stored observations."""

from __future__ import annotations

import math
from copy import deepcopy

from iag.harness.calendar import GameDate
from iag.stellaris.state.research_profiles import (
    RESEARCH_STATE_CONTRACT,
    research_profile_semantics,
    research_slot_semantics,
)

CONTRACT = {
    "version": "economic_metrics.v1",
    "stockpile": "Observed country resources; endpoint change is not income or expenditure.",
    "monthly_balance": "Country budget.current_month.balance aggregation; not a measured full-month cash flow.",
    "resource_profit": "Colony profits only; not empire balance, and not proven additive across colonies.",
    "construction": "Queue resources are recorded item resources, not an outstanding bill. Payment status and future upkeep are unknown here; do not deduct them from stockpile.",
    "research": RESEARCH_STATE_CONTRACT,
    "trend": "Endpoint differences only. MoM requires exactly 30 game days; YoY exactly 360. No interpolation; missing/nonfinite values stay unknown. Percentage requires positive base and nonnegative current value.",
    "alerts": "Descriptive signals, not Native legality or instructions. Low stability (<50) and high crime (>30) are observation heuristics, not game-rule thresholds.",
}

POPULATION_CONTRACT = {
    'population': 'sapient_pops_raw, employable_pops_raw and employed_raw count current-game pops; divisor 1.',
    'unemployed': 'When employable_pops_raw is observed, unemployed_raw = max(employable_pops_raw - employed_raw, 0), in pops. Stellaris 4.6 omits the employable count, so the estimate stays unknown.',
    'categories': 'population_by_category sums saved group sizes. Civilian and maintenance drone categories are distinct from unemployment; potential ideology followers measure eligibility.',
    'workforce': 'workforce_raw and max_workforce_raw measure assigned and maximum workforce; free_workforce_raw is their unfilled difference. Workforce modifiers prevent a universal conversion to employed pops.',
    'job_capacity': 'job_<type>_add declares a number of jobs. Read the rule evidence for any version-specific conversion from workforce to resource-template batches.',
    'source': 'Stellaris save colony/pop_groups/pop_jobs fields and version-scoped rule evidence; raw snapshot retained.',
}


def population_projection(state):
    """Correct legacy model-view estimates without rewriting stored snapshots."""
    result = deepcopy(state)
    economy = mapping(mapping(result.get('domains')).get('economy'))
    if not isinstance(economy.get('planets'), list):
        return result
    economy['population_unit_contract'] = deepcopy(POPULATION_CONTRACT)
    precision = mapping(mapping(economy.get('data_quality')).get('precision'))
    precision.pop('unemployed_pops_estimate', None)
    precision.pop('free_jobs_estimate', None)
    for planet in economy.get('planets', []):
        if not isinstance(planet, dict):
            continue
        metrics = mapping(planet.get('metrics'))
        # Old /100 aliases remain in durable history, never as competing current facts.
        metrics.pop('unemployed_pops_estimate', None)
        metrics.pop('free_jobs_estimate', None)
    return result


def research_projection(state):
    result = deepcopy(state)
    domains = mapping(result.get('domains'))
    if isinstance(domains.get('research'), dict):
        domains['research'] = research_profile_semantics(domains['research'])
    return result


def research_current_summary(field):
    current = field.get("current")
    if not isinstance(current, dict):
        return None
    # Uninterpreted save metadata remains in the full observation and read tool.
    # The summary supplies selection_started_at explicitly as unknown instead.
    return {key: deepcopy(value) for key, value in current.items()
            if key not in {"queue_date_raw", "queue_date_semantics"}}


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def mapping(value):
    return value if isinstance(value, dict) else {}


def metric(value, path):
    return {"value": value if number(value) else None,
            "quality": "observed" if number(value) else "unknown",
            "source_path": path}


def economic_projection(state, *, baseline, game_date, invalidated=False):
    """Project an already role-filtered state without mutating it or expanding access."""
    from iag.harness.economic_detail import definitions, read_metric

    result = deepcopy(state)
    domains = mapping(result.get("domains"))
    old_domains = mapping(mapping(baseline.get("state")).get("domains"))
    try:
        elapsed = GameDate.parse(game_date).ordinal - GameDate.parse(baseline["game_date"]).ordinal
    except (KeyError, TypeError, ValueError):
        elapsed = None
    comparable = not invalidated and elapsed is not None and elapsed > 0
    if "economy" in domains:
        raw = mapping(domains["economy"])
        country = mapping(raw.get("country"))
        old = mapping(mapping(old_domains.get("economy")).get("country"))
        resources = {}
        trends = {}
        for kind in ("stockpile", "monthly_balance"):
            values = mapping(country.get(kind))
            prior = mapping(old.get(kind))
            resources[kind] = {}
            trends[kind] = {}
            for key in sorted(set(values) | set(prior)):
                value, before = values.get(key), prior.get(key)
                resources[kind][key] = {**metric(value, f"/domains/economy/country/{kind}/{key}"),
                                        "scope": "empire", "resource": key,
                                        "unit": "resource_units" if kind == "stockpile" else "saved_monthly_budget_units"}
                valid = comparable and number(value) and number(before)
                trends[kind][key] = {
                    "absolute_change": value - before if valid else None,
                    "percent_change": 100 * (value - before) / before
                    if valid and before > 0 and value >= 0 else None,
                    "quality": "endpoint_comparison" if valid else "insufficient_comparable_evidence",
                }
        anomalies, queues, gaps, colonies = [], [], [], []
        summary_fields = ('stability', 'crime', 'free_housing', 'free_amenities', 'total_population_raw',
                          'employed_population_raw', 'population_by_category', 'unemployed_pops', 'free_jobs', 'resource_profit')
        empire_signals = []
        for resource, value in mapping(country.get("monthly_balance")).items():
            if number(value) and value < 0:
                empire_signals.append({"kind": "negative_budget_balance", "resource": resource,
                                       **metric(value, f"/domains/economy/country/monthly_balance/{resource}")})
        for kind in ("stockpile", "monthly_balance"):
            if not mapping(country.get(kind)):
                gaps.append(f"country/{kind}_unavailable")
        planets = raw.get("planets")
        if not isinstance(planets, list):
            planets = []
            gaps.append("planet_collection_unavailable")
        for index, planet in enumerate(planets):
            if not isinstance(planet, dict):
                gaps.append(f"invalid_planet:{index}")
                continue
            path = f"/domains/economy/planets/{index}"
            identity = {k: planet.get(k) for k in ("planet_id", "colony_id", "name")}
            metrics = mapping(planet.get("metrics"))
            signals = {}
            for key, threshold, below in (
                ("stability", 50, True), ("crime", 30, False),
                ("free_housing_raw", 0, True), ("free_amenities_raw", 0, True),
                ("unemployed_raw", 0, False),
            ):
                value = metrics.get(key)
                if not number(value):
                    gaps.append(f"{path}/metrics/{key}")
                elif (value < threshold if below else value > threshold):
                    if key == 'unemployed_raw':
                        signals['unemployed_pops'] = {**metric(value, f"{path}/metrics/{key}"),
                                                     'quality': 'derived', 'unit': 'pops'}
                    else:
                        signals[key] = metric(value, f"{path}/metrics/{key}")
            if not mapping(metrics.get("resource_profit")):
                gaps.append(f"{path}/metrics/resource_profit_unavailable")
            for resource, value in mapping(metrics.get("resource_profit")).items():
                if number(value) and value < 0:
                    signals[f"colony_profit:{resource}"] = metric(value, f"{path}/metrics/resource_profit/{resource}")
            if signals:
                anomalies.append({**identity, "signals": signals})
            queue = mapping(planet.get("construction"))
            depth = queue.get("queue_depth")
            measures = {key: read_metric(planet, key) for key in summary_fields}
            pending = queue.get('pending_items')
            head = mapping(pending[0]) if isinstance(pending, list) and pending else {}
            opportunities = []
            if number(metrics.get('free_housing_raw')) and metrics['free_housing_raw'] > 0:
                opportunities.append('housing_headroom')
            if number(metrics.get('unemployed_raw')) and metrics['unemployed_raw'] > 0:
                opportunities.append('idle_workforce')
            if depth == 0:
                opportunities.append('construction_queue_empty')
            colonies.append({**identity, 'metrics': {k: v['value'] for k,v in measures.items()},
                             'quality': {k: v['quality'] for k,v in measures.items()},
                             'source_path': path,
                             'development_signals': opportunities,
                             'queue': {'depth': depth, 'quality': 'observed' if number(depth) else 'unknown',
                                       'head': {k: head.get(k) for k in ('kind','building_id','progress','progress_needed')} if head else None,
                                       'details_omitted': isinstance(pending,list) and len(pending)>1,
                                       'remaining_payment': None}})
            if not number(depth):
                gaps.append(f"{path}/construction/queue_depth")
            if number(depth) and depth > 0 or queue.get("has_pending_construction") is True:
                queues.append({**identity, "queue_depth": depth,
                               "source_path": f"{path}/construction",
                               "payment_status": "unknown", "remaining_cost": None})
        if number(raw.get("planet_count")) and raw["planet_count"] != len(planets):
            gaps.append("planet_count_mismatch")
        domains["economy"] = {
            "schema": "economic_summary.v2", "metric_contract": CONTRACT,
            **{key: raw[key] for key in ("leader_roster", "market", "ideology", "employment_evidence") if key in raw},
            "population_unit_contract": POPULATION_CONTRACT,
            "colonies": colonies, "colony_metric_definitions": definitions(summary_fields),
            "queue_definition": {"depth":"Recorded queue item count", "head":"First recorded item; progress in saved construction work units", "time_basis":"snapshot game_date", "source":"planet construction", "remaining_payment_quality":"unknown"},
            "development_signal_semantics": "Observed capacity/opportunity indicators; not recommended actions or proofs of buildability.",
            "resources": resources, "empire_signals": empire_signals, "anomalous_planets": anomalies,
            "construction_queues": queues, "planets_scanned": len(planets),
            "declared_planet_count": raw.get("planet_count"),
            "quality_gaps": gaps,
            "trends": {"from_date": baseline.get("game_date"), "to_date": game_date,
                       "elapsed_days": elapsed,
                       "comparison": "month_over_month" if comparable and elapsed == 30
                       else "year_over_year" if comparable and elapsed == 360 else "observation_interval",
                       "month_over_month_available": comparable and elapsed == 30,
                       "year_over_year_available": comparable and elapsed == 360,
                       "metrics": trends},
        }
    if "research" in domains:
        raw = mapping(domains["research"])
        fields = mapping(raw.get("fields"))
        domains["research"] = {
            "schema": "research_summary.v1", "semantics": CONTRACT["research"],
              "slots": {area: {"current": research_current_summary(mapping(fields.get(area))),
                              **research_slot_semantics(mapping(fields.get(area))),
                              "stored_research_points": mapping(fields.get(area)).get("stored_research_points"),
                             "auto_researching": mapping(fields.get(area)).get("auto_researching"),
                             "source_path": f"/domains/research/fields/{area}",
                             "quality": "observed" if area in fields else "unknown"}
                      for area in ("physics", "society", "engineering")},
        }
    return result
