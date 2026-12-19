"""Evidence-based construction selection; no writer, model, or alternate Provider."""
from __future__ import annotations

import json
import re
from copy import deepcopy

OBJECTIVES = ("max_output", "balanced", "min_input")
DEFAULT_OFFER_LIMIT = 4
VALIDATION_BUDGET = 128
DEFINITION_BUDGET = 2048


def classify_building(rules, building, resources, *, recorded_binding=None, facts_for=None):
    """Missing scripts/definitions never mean zero production or zero costs."""
    binding = recorded_binding or {}
    facts_for = facts_for or rules.definition_facts
    bundle = dict(facts_for(building, "buildings",
        recorded_package=binding.get('rule_package_fingerprint'), recorded_game_version=binding.get('game_version')))
    result = {"building": building, "effects": [], "construction_cost": None,
              "monthly_upkeep": None, "declared_cost": [], "declared_upkeep": [],
              "conditional_cost_vectors": [],
              "source_correspondence": bundle['binding']['correspondence'],
              "limitations": [], "evidence": bundle}
    if bundle["binding"]["resolution"] != "resolved" or bundle["binding"]["correspondence"] == "conflict":
        result["limitations"].append("building_definition_unresolved")
        return result
    facts = bundle["facts"]
    for category in ('cost', 'upkeep'):
        result['declared_'+category] = [
            {'resource': f['metric'].split('.', 1)[1], 'amount': f['value'], 'condition': f['condition']}
            for f in facts if f['metric'].startswith('base_'+category+'.')]
    for block in bundle.get('resource_blocks', ()):
        if block['category'] != 'cost':
            continue
        operands = [f for f in facts if f['definition']['source_path'].startswith(block['path']+'/')
                    and f['metric'].startswith('base_cost.')]
        multipliers = [f for f in facts if f['definition']['source_path'].startswith(block['path']+'/')
                       and f['metric'] == 'base_cost_multiplier']
        known = (all(f['quality'] == 'known' and f['value'] >= 0 for f in operands + multipliers)
                 and len(multipliers) <= 1 and len({f['metric'] for f in operands}) == len(operands)
                 and len(operands) == len([k for k in block['operands'] if k not in {'trigger','potential','mult'}])
                 and set(block['operands']) <= resources | {'trigger', 'potential', 'mult'})
        factor = multipliers[0]['value'] if multipliers and known else 1
        result['conditional_cost_vectors'].append({'when': [c for c in block['conditions'] if c[0] != 'mult'],
            'base_cost': {f['metric'].split('.',1)[1]: f['value']*factor for f in operands} if known else None,
            **({"unresolved_operands": block["operands"]} if not known else {}),
            'declared_multiplier': factor if known else None,
            'includes_declared_multiplier': bool(multipliers), 'final_charge': 'unknown'})
    for fact in facts:
        metric = fact["metric"]
        if metric.startswith("base_produces."):
            resource = metric.removeprefix("base_produces.")
            if resource in resources:
                result["effects"].append({"resource": resource, "kind": "direct",
                    "declared_amount": fact["value"], "condition": fact["condition"],
                    "quality": fact["quality"], "fact": fact})
        match = re.fullmatch(r"modifier.job_(.+)_add", metric)
        if metric.startswith("modifier.") and not match:
            result["limitations"].append("modifier_resource_effect_unresolved")
        if match:
            job = facts_for(match[1], "pop_jobs",
                recorded_package=binding.get('rule_package_fingerprint'), recorded_game_version=binding.get('game_version'))
            result['evidence'].setdefault('job_definitions', {})[match[1]] = job
            if job.get('unit_basis'):
                result['job_unit_basis'] = {k: deepcopy(v) for k,v in job['unit_basis'].items() if k != 'evidence'}
            if job["binding"]["resolution"] != "resolved" or job["binding"]["correspondence"] == "conflict":
                result["limitations"].append("job_definition_unresolved")
                continue
            if job["unresolved"]:
                result["limitations"].append("job_definition_unresolved")
            for output in job["facts"]:
                if output["metric"].startswith("base_produces."):
                    resource = output["metric"].removeprefix("base_produces.")
                    if resource in resources:
                        result["effects"].append({"resource": resource, "kind": "job_potential",
                            "job": match[1],
                            "capacity_operand": fact["value"], "job_output_operand": output["value"],
                            "declared_amount": None, "quality": "unknown",
                            "condition": [fact["condition"], output["condition"], "job_units_staffing_and_modifiers_unknown"],
                            "facts": [fact, output]})
            result.setdefault('job_inputs', []).extend({'job': match[1],
                'resource': f['metric'].split('.', 1)[1], 'amount': f['value'],
                'condition': [fact['condition'], f['condition']]}
                for f in job['facts'] if f['metric'].startswith('base_upkeep.'))
            result["limitations"].append("job_staffing_and_actual_output_unknown")
    # An explicit literal block is a closed resource vector. An absent block is unknown.
    for category, target in (("cost", "construction_cost"), ("upkeep", "monthly_upkeep")):
        blocks = [b for b in bundle.get('resource_blocks', ()) if b['category'] == category]
        rows = [f for f in facts if f["metric"].startswith("base_" + category + ".")]
        if (len(blocks) == 1 and blocks[0]['literal_shape'] and not blocks[0]['conditions']
                and all(k in resources for k in blocks[0]['operands'])
                and len(rows) == len(blocks[0]['operands'])
                and all(f["quality"] == "known" and f["condition"] == "definition declaration" and f["value"] >= 0 for f in rows)
                and not any('/resources' in u['path'] and u['reason'] == 'parameterized_inline_script' for u in bundle['unresolved'])):
            result[target] = {f["metric"].split(".", 1)[1]: f["value"] for f in rows}
    if bundle["unresolved"]:
        result["limitations"].append("scripted_or_conditional_mechanisms_unresolved")
    if not result["effects"]:
        result["limitations"].append("resource_effect_unresolved")
    result["limitations"].append("actual_empire_increment_and_final_charge_unknown")
    result['limitations'] = list(dict.fromkeys(result['limitations']))
    return result


def comparable_output(row, resource):
    effects = [e for e in row["effects"] if e["resource"] == resource]
    if (not effects or any(e["kind"] != "direct" or e["quality"] != "known"
            or e["condition"] != "definition declaration" for e in effects)
            or any(x in row["limitations"] for x in (
                "scripted_or_conditional_mechanisms_unresolved", "modifier_resource_effect_unresolved",
                "job_definition_unresolved"))):
        return None
    return sum(e["declared_amount"] for e in effects)


def dominates(a, b, objective):
    """Pareto comparison, never a sum/exchange rate between distinct resources."""
    def vector(left, right):
        keys = left.keys() | right.keys()
        return [(left.get(k, 0), right.get(k, 0)) for k in keys]
    if objective == "max_output":
        return a["ranking_output"] > b["ranking_output"]
    pairs = vector(a["construction_cost"], b["construction_cost"])
    if objective == "min_input":
        if all(x <= y for x, y in pairs) and any(x < y for x, y in pairs):
            return True
        if any(x != y for x, y in pairs):
            return False
        pairs = vector(a["monthly_upkeep"], b["monthly_upkeep"])
    else:
        pairs += vector(a["monthly_upkeep"], b["monthly_upkeep"])
        pairs.append((-a["ranking_output"], -b["ranking_output"]))
    return all(x <= y for x, y in pairs) and any(x < y for x, y in pairs)


def _site_key(row):
    if "colony" not in row:
        # Definition-only rankings retain the caller's definition order.
        return (-1, -1, "", -1)
    zone = row.get("zone")
    return (row["colony"], zone if zone is not None else -1, row["building"], row.get("index", -1))


def _native_position_key(row):
    return (row.get("index", -1), _site_key(row))


def rank_candidates(rows, resource, objective, limit):
    comparable, unknown = [], []
    for source in sorted(rows, key=_site_key):
        row = dict(source)
        row["ranking_output"] = comparable_output(row, resource)
        row["expected_output_delta"] = None
        row["effect_confidence"] = "definition_only" if row["ranking_output"] is not None else "unknown"
        valid = row["ranking_output"] is not None and row["ranking_output"] > 0
        if objective != "max_output":
            valid = valid and row["construction_cost"] is not None and row["monthly_upkeep"] is not None
        (comparable if valid else unknown).append(row)
    ordered, level = [], 1
    while comparable:
        front = [a for a in comparable if not any(dominates(b, a, objective) for b in comparable)]
        for row in front:
            row.update(rank_group=level, comparability="definition_comparable")
        ordered.extend(front)
        comparable = [a for a in comparable if a not in front]
        level += 1
    conditional_groups = {}
    for row in unknown:
        row.update(rank_group=None, comparability="incomparable")
        effects = [e for e in row['effects'] if e['resource'] == resource]
        # Compare like-for-like declared capacity only. Unknown staffing, script
        # predicates and unit conversion do not become an expected income score.
        if not effects or any(e['kind'] != 'job_potential' or e.get('capacity_operand') is None
                              or e.get('job_output_operand') is None for e in effects):
            continue
        if (any(e['capacity_operand'] < 0 for e in effects)
                or not any(e['job_output_operand'] > 0 and e['capacity_operand'] > 0 for e in effects)):
            continue
        signature = json.dumps([{k:v for k,v in e.items() if k not in
            {'facts', 'capacity_operand'}} for e in effects], sort_keys=True)
        costs = row.get('conditional_cost_vectors', [])
        if objective != 'max_output' and (row['monthly_upkeep'] is None or not costs
                                          or any(c['base_cost'] is None for c in costs)):
            continue
        signature += json.dumps([c['when'] for c in costs], sort_keys=True)
        conditional_groups.setdefault(signature, []).append(row)
    for group_id, group in enumerate(conditional_groups.values(), 1):
        def conditional_dominates(a, b):
            output = [(y['capacity_operand'], x['capacity_operand']) for x,y in zip(
                [e for e in a['effects'] if e['resource'] == resource],
                [e for e in b['effects'] if e['resource'] == resource])]
            if objective == 'max_output':
                pairs = output
            else:
                pairs = [(ca['base_cost'].get(k,0), cb['base_cost'].get(k,0))
                    for ca,cb in zip(a['conditional_cost_vectors'], b['conditional_cost_vectors'])
                    for k in ca['base_cost'].keys() | cb['base_cost'].keys()]
                if objective == 'min_input':
                    if all(x <= y for x,y in pairs) and any(x < y for x,y in pairs):
                        return True
                    if any(x != y for x,y in pairs):
                        return False
                pairs += [(a['monthly_upkeep'].get(k,0), b['monthly_upkeep'].get(k,0))
                    for k in a['monthly_upkeep'].keys() | b['monthly_upkeep'].keys()]
                if objective == 'balanced':
                    pairs += output
                    # More capacity also carries potentially greater job inputs.
                    # Without a proven total-input vector, capacity growth is a
                    # tradeoff, not a free-output dominance claim.
                    pairs += [(y,x) for x,y in output]
            return all(x <= y for x,y in pairs) and any(x < y for x,y in pairs)
        pending, tier = list(group), 1
        while pending:
            front = [a for a in pending if not any(conditional_dominates(b,a) for b in pending)]
            for row in front:
                row.update(comparability='conditional_definition_comparable', conditional_group=group_id,
                           conditional_rank=tier, effect_confidence='conditional_definition')
            pending = [a for a in pending if a not in front]
            tier += 1
    unknown.sort(key=lambda r: (r.get('conditional_group', len(conditional_groups)+1),
                                r.get('conditional_rank', 0), _site_key(r)))
    # Unknown candidates are a separate lane, not assigned a fictitious economic rank.
    reserve = min(len(unknown), max(1, limit // 2)) if unknown else 0
    selected = ordered[:limit-reserve] + unknown[:reserve]
    remaining = limit-len(selected)
    if remaining:
        selected += (ordered[limit-reserve:] + unknown[reserve:])[:remaining]
    return selected, {"comparable": len(ordered), "incomparable": sum(r['comparability']=='incomparable' for r in unknown),
                      "actual_output_unknown": len(rows),
                      "conditional_comparison_groups": len(conditional_groups),
                      "conditional_comparable": sum(r['comparability']=='conditional_definition_comparable' for r in unknown),
                      "omitted_legal": len(rows)-len(selected)}


def declared_target_amount(info, resource):
    """Largest base-definition operand for the target: direct amount, or job capacity x output."""
    amounts = [e.get('declared_amount') if e['kind'] == 'direct'
               else (e.get('capacity_operand') or 0) * (e.get('job_output_operand') or 0)
               for e in info['effects'] if e['resource'] == resource]
    return max([a for a in amounts if isinstance(a, (int, float))] or [0])


def validation_order(related, definitions, resource):
    """Spend the validation budget across definitions, largest declared target first.

    Native array order put many copies of the same definitions first (T-036: 128
    attempts all on capitals and shelters out of 3,432 related positions). One
    position per definition per round. Native positions retain their frozen array
    index; the building/site keys also provide stable ties for saved-only input.
    Declared amounts are definition operands, not proven income.
    """
    groups = {}
    for row in sorted(related, key=_native_position_key):
        groups.setdefault(row['building'], []).append(row)
    ranked = sorted(groups, key=lambda key: (-declared_target_amount(definitions[key], resource),
                                             groups[key][0].get("index", -1), key))
    ordered, depth = [], 0
    while len(ordered) < len(related):
        ordered += [groups[key][depth] for key in ranked if depth < len(groups[key])]
        depth += 1
    return ordered


def colony_positions(positions, colony_id):
    if colony_id is None:
        return positions
    if type(colony_id) is not int or not 0 <= colony_id < 0xffffffff:
        raise ValueError("Use a current colony_id from colony_work()")
    return [row for row in positions if row["colony"] == colony_id]


def search_candidates(*, resource, objective, limit, resources, positions, rules,
                      validate, budget=VALIDATION_BUDGET, validate_many=None, recorded_binding=None):
    if objective not in OBJECTIVES or type(limit) is not int or not 1 <= limit <= 16:
        raise ValueError("Invalid construction objective or limit (1..16)")
    if type(budget) is not int or not 1 <= budget <= VALIDATION_BUDGET:
        raise ValueError("Invalid construction validation budget")
    if resource not in resources:
        return {"status": "unknown_resource", "resources": sorted(resources), "instances": [],
                "coverage": {"search_complete": False, "ranking_complete": False, "validation_attempts": 0}}
    definitions = {}
    classify = getattr(rules, "construction_definition", None)
    resource_keys = frozenset(resources)
    for row in positions:
        key = row["building"]
        if key not in definitions and len(definitions) < DEFINITION_BUDGET:
            definitions[key] = (classify(key, resource_keys, recorded_binding) if classify is not None
                                else classify_building(rules, key, resources, recorded_binding=recorded_binding))
    related, unresolved, other = [], [], []
    for row in positions:
        info = definitions.get(row["building"])
        if info is None:
            unresolved.append(row)
        elif any(e["resource"] == resource for e in info["effects"]):
            related.append(row)
        elif any(x in info["limitations"] for x in ("resource_effect_unresolved", "building_definition_unresolved",
                 "job_definition_unresolved", "modifier_resource_effect_unresolved", "scripted_or_conditional_mechanisms_unresolved")):
            unresolved.append(row)
        else:
            other.append(row)
    # Prioritize positive resource evidence before unknowns, not the native array prefix.
    related_ordered = validation_order(related, definitions, resource)
    pool = related_ordered + sorted(unresolved, key=_native_position_key)
    distinct_defs = len({row["building"] for row in related})
    distinct_colonies = len({row["colony"] for row in related})
    expand_reserve = (
        min(32, budget // 4)
        if distinct_colonies > 1 and budget >= 16 and distinct_defs > budget - min(32, budget // 4)
        else 0
    )
    selected = pool[:budget - expand_reserve]
    legal, rejected, missing, raw = [], 0, 0, []

    def _consume(batch):
        nonlocal rejected, missing
        pages = validate_many(batch) if validate_many is not None else None
        for position in batch:
            page = pages[position['index']] if pages is not None else validate(position)
            raw.append({"position": position, "page": page})
            offers = page.get("instances", [])
            if not offers:
                if any(r.get("native_rule_false") is True for r in page.get("rejected", [])):
                    rejected += 1
                else:
                    missing += 1
            for offer in offers:
                params = offer["parameters"]
                if params.get("building_id") != position["building"] or params.get("colony_id") != position["colony"]:
                    raise ValueError("Native construction index changed; discard search without execution")
                if offer.get("native_validation", {}).get("native_is_valid") is not True:
                    missing += 1
                    continue
                info = definitions.get(position["building"])
                if info is None:
                    missing += 1
                    continue
                legal.append(dict(info, instance_id=offer["instance_id"], planet=position.get("planet"),
                                  colony=position["colony"], zone=params.get('zone_id'), legality="native_valid",
                                  resource=resource, objective=objective,
                                  target_relation=('declared_effect' if any(e['resource'] == resource for e in info['effects']) else 'unresolved')))

    _consume(selected)
    if expand_reserve:
        seen_indices = {p["index"] for p in selected}
        expansion = []
        legal_defs = sorted(
            {row["building"] for row in legal},
            key=lambda key: (-declared_target_amount(definitions[key], resource), key),
        )
        if legal_defs:
            per_def = max(4, min(8, expand_reserve // len(legal_defs)))
            native_positions = sorted(related, key=_native_position_key)
            for bldg in legal_defs:
                added = 0
                for row in native_positions:
                    if row["building"] == bldg and row["index"] not in seen_indices:
                        expansion.append(row)
                        seen_indices.add(row["index"])
                        added += 1
                        if added >= per_def or len(expansion) >= expand_reserve:
                            break
                if len(expansion) >= expand_reserve:
                    break
        else:
            first_colonies = {p["colony"] for p in selected}
            for row in related_ordered:
                if row["index"] not in seen_indices and row["colony"] not in first_colonies:
                    expansion.append(row)
                    seen_indices.add(row["index"])
                    if len(expansion) >= expand_reserve:
                        break
        if len(expansion) < expand_reserve:
            for row in pool:
                if row["index"] not in seen_indices:
                    expansion.append(row)
                    seen_indices.add(row["index"])
                    if len(expansion) >= expand_reserve:
                        break
        if expansion:
            _consume(expansion)
            selected = selected + expansion
    ranked, counts = rank_candidates(legal, resource, objective, limit)
    alternatives = {name: rank_candidates(legal, resource, name, limit) for name in OBJECTIVES if name != objective}
    selected_ids = {r['instance_id'] for r in ranked}
    objective_evidence = {objective: counts, **{name: value[1] for name,value in alternatives.items()}}
    return {"status": "observed", "instances": deepcopy(ranked), "coverage": {
        "native_positions": len(positions), "resource_related_positions": len(related),
        "validation_order": ("declared_target_amount_then_one_position_per_definition_per_round_with_colony_expansion" if expand_reserve else "declared_target_amount_then_one_position_per_definition_per_round"),
        "unresolved_effect_positions": len(unresolved), "other_declared_resources": len(other),
        "validation_attempts": len(selected), "validation_budget": budget,
        "native_rejections": rejected, "validation_missing": missing, "legal_discovered": len(legal),
        "unvalidated_positions": len(positions)-len(selected),
        "budget_exhausted": len(related)+len(unresolved) > budget,
        "definition_budget_exhausted": len({p['building'] for p in positions}) > len(definitions),
        "search_complete": len(selected) == len(positions) and not missing,
        "ranking_complete": False, **counts},
        "objective_comparison": {
            "same_selected_candidates_across_objectives": all({r['instance_id'] for r in rows} == selected_ids for rows,_ in alternatives.values()),
            "comparable_candidates": {name: {'unconditional':c['comparable'], 'conditional':c['conditional_comparable']} for name,c in objective_evidence.items()},
            "scope": "Same bounded verified set; changing objective adds no effect facts or validation coverage."},
        "target_evidence": {"declared_positive_channel_candidates": sum(any(
            e['resource'] == resource and (e.get('declared_amount') or e.get('job_output_operand') or 0) > 0
            and (e['kind'] != 'job_potential' or (e.get('capacity_operand') or 0) > 0)
            for e in r['effects']) for r in legal), "actual_increment_proven": False},
        "ranking_basis": "Unconditional base-definition output; actual increments unknown. Pareto resource vectors for costs/upkeep; equal groups are unordered.",
        "audit": raw}


QUEUE_CONTEXT_SEMANTICS = (
    'target_colony_queue: construction items already queued on the candidate colony and paid by this country, '
    'and how many of them are this same building, read from the synchronized save named in its source fields '
    '(time basis observed_game_date, the save taken at the start of this evaluation; items submitted later in '
    'the same evaluation are not included). No start date is given: the save holds no reliable queue start time. '
    'Absent field = no queue observation was available.')


def annotate_queue_context(result, context):
    """Add save-backed queue counts per candidate colony; existing fields are unchanged."""
    if not context or not result.get('instances'):
        return result
    colonies = context.get('colonies', {})
    for row in result['instances']:
        queue = colonies.get(row.get('colony'), {'queued_items': 0, 'queued_by_building': {}})
        row['target_colony_queue'] = {
            'queued_items': queue['queued_items'],
            'same_building_queued': queue['queued_by_building'].get(row.get('building'), 0),
            'source': context.get('source'), 'observed_game_date': context.get('observed_game_date'),
            'estimated_start': None}
    result['queue_context'] = {'source': context.get('source'), 'observed_game_date': context.get('observed_game_date'),
                               'semantics': QUEUE_CONTEXT_SEMANTICS}
    return result


def validate_selected_positions(positions, available_instances, *, unavailable=None):
    """Validate the selected positions in Provider frames of up to 16 explicit indices.

    Selection spreads across definitions and colonies, so selected indices are rarely
    adjacent; grouping only adjacent ones degraded to one frame per position (T-040: 128
    frames, ~3.7 s each, mostly per-frame state observation). Explicit index sets keep the
    same per-position validation and evidence with at most ceil(n/16) frames.
    """
    from iag.core.tool_timing import phase
    pages = {}
    if unavailable and positions:
        with phase("building_slots"):
            rejected = unavailable(tuple(p["index"] for p in positions))
        for i in rejected:
            pages[i] = {"instances": [], "rejected": [{"candidate_index": i, "native_rule_false": True,
                        "reason": "native_building_slot_unavailable"}], "batch_evidence": {"selector": "native"}}
    pending = sorted((p for p in positions if p["index"] not in pages), key=lambda p: p['index'])
    while pending:
        group, pending = pending[:16], pending[16:]
        page = available_instances('build_building', offset=group[0]['index'], budget=len(group), limit=16,
                                   indices=tuple(p['index'] for p in group))
        for position in group:
            index = position['index']
            pages[index] = {'instances': [o for o in page.get('instances', ())
                if o.get('parameter_sources', {}).get('candidate_index') == index],
                'rejected': [r for r in page.get('rejected', ()) if r.get('candidate_index') == index],
                'batch_evidence': page}
    return pages


def validate_building_batch(positions, available_instances, unavailable, prior, fresh, date):
    """Changing the resource changes ranking, not the native building selector.

    Reuse only definitive misses in the same read batch. Keep the original
    native date and evidence. Never recycle an offer or an incomplete result.
    """
    pages = {}
    pending = []
    for position in positions:
        key = (position["index"], position["colony"], position["building"])
        if key in prior:
            pages[position["index"]] = prior[key]
        else:
            pending.append(position)
    if not pending:
        return pages
    found = validate_selected_positions(pending, available_instances, unavailable=unavailable)
    for position in pending:
        index = position["index"]
        page = found[index]
        if not page["instances"] and page["rejected"] and all(
                r.get("native_rule_false") for r in page["rejected"]):
            fresh[index, position["colony"], position["building"]] = {**page, "observed_at": date}
    pages.update(found)
    return pages


def search_record(scope, result):
    """Each validation page belongs to a batch. Write it once for all its positions."""
    batches = []
    indices = {}
    audit = []
    for row in result.get("audit", ()):
        page = row["page"]
        batch = page.get("batch_evidence")
        if batch is None:
            audit.append(row)
            continue
        if id(batch) not in indices:
            indices[id(batch)] = len(batches)
            batches.append(batch)
        data = {key: value for key, value in page.items() if key != "batch_evidence"}
        audit.append({**row, "page": {**data, "batch_index": indices[id(batch)]}})
    return {"scope": scope, "result": {**result, "audit": audit}, "batches": batches}


def native_shortfalls(audit):
    """Keep each engine-reported shortage with the building it belongs to."""
    examples = []
    for entry in audit:
        position = entry["position"]
        for refusal in entry["page"].get("rejected", ()):
            if not refusal.get("native_rule_false"):
                continue
            for line in (refusal.get("reason") or "").splitlines():
                if "Lacking" not in line and "缺少" not in line:
                    continue
                missing = {k: float(v) for k, v in re.findall(
                    r"\x13([a-z][a-z0-9_]*)\|\d+\s+(\d+(?:\.\d+)?)", line)}
                if missing:
                    examples.append({"colony": position["colony"], "building": position["building"],
                                     "missing": missing})
                    break
    return examples


def present_search(result, query_reference):
    """Compact model projection. The caller durably retains the complete result."""
    public = {k: deepcopy(v) for k, v in result.items() if k not in {'instances', 'audit'}}
    public['schema'] = 'construction_search.v2'
    if not result.get("instances") and (short := native_shortfalls(result.get("audit", ()))):
        public["native_shortfalls"] = {"positions": len(short), "examples": short[:3]}
    public['semantics'] = {
        'legality': 'Native slot selection and IsValid passed for this specific country/colony/zone building instance, not merely a definition unlock. Execution revalidates.',
        'costs': 'construction_cost/monthly_upkeep are complete base-definition vectors, not final charges. declared_cost/upkeep preserve individual sourced operands. Null or empty declarations mean missing proof, never zero.',
        'output': 'resource is the query target. An unresolved target_relation does not establish a benefit. Job operands do not prove staffing or actual income. Ranking uses the stated definition basis only.',
        'conditional_ranking': 'conditional_rank compares only equal job/output/predicate structures within conditional_group. It compares declared capacity and resource-by-resource costs, not predicted income or ranks across groups.',
        'jobs': 'capacity_operand counts declared jobs, not production batches. Output/input amounts are resource-template operands per bulk_workforce units. full_base_capacity_amount is a reference scenario at declared capacity, zero bonus workforce and no modifiers, subject to BOTH building and branch conditions. It is not actual income, a bound, or proved affordability; actual staffing and modifiers remain unknown.',
    }
    if 'queue_context' in result:
        public['semantics']['target_colony_queue'] = QUEUE_CONTEXT_SEMANTICS
    public['instances'] = []
    for index, row in enumerate(result.get('instances', [])):
        alias = f'B{query_reference}.{index+1}'
        candidate = {k: deepcopy(v) for k, v in row.items()
            if k not in {'instance_id', 'evidence', 'effects'}} | {
            'candidate_ref': alias, 'instance_id': alias, 'action_type': 'build_building',
            'execution_arguments': {'instance_id': alias},
            'effects': [{k: deepcopy(v) for k, v in e.items() if k not in {'fact', 'facts'}} for e in row['effects']]}
        candidate['effects'], candidate['job_inputs'] = group_job_effects(candidate['effects'], candidate.get('job_inputs', []))
        basis = candidate.get('job_unit_basis', {})
        divisor = basis.get('bulk_workforce') if basis.get('quality') == 'known' else None
        for effect in candidate['effects']:
            if effect['kind'] != 'job_potential' or 'outputs' not in effect:
                continue
            capacity = effect['capacity_operand']
            effect['capacity_unit'] = 'jobs'
            effect['production_batches_at_base_capacity'] = capacity/divisor if divisor and capacity is not None else None
            for branch in effect['outputs'] + effect['inputs']:
                branch['full_base_capacity_amount'] = (
                    round(branch['amount']*capacity/divisor, 10)
                    if divisor and capacity is not None and branch['amount'] is not None else None)
        candidate['declared_channels'] = {
            'outputs': sorted({e['resource'] for e in row['effects']
                               if (e.get('declared_amount') or e.get('job_output_operand') or 0) > 0}),
            'job_inputs': sorted({e['resource'] for e in row.get('job_inputs', [])
                                  if (e.get('amount') or 0) > 0}),
            'building_upkeep': sorted({e['resource'] for e in row.get('declared_upkeep', [])
                                       if (e.get('amount') or 0) > 0}),
            'meaning': 'Conditional declared flows, not actual net income; missing channels remain unproven.',
        }
        if not candidate['job_inputs']:
            candidate.pop('job_inputs')
        if 'cost_assessment' in candidate:
            # The durable entry keeps the pre-resolution rule evidence.
            for key in ('construction_cost', 'declared_cost', 'conditional_cost_vectors'):
                candidate.pop(key, None)
            candidate['cost_assessment']['applied_conditions'] = [
                condition_text(expr) for expr in candidate['cost_assessment']['applied_conditions']]
        # Complete conditional vectors already preserve the multiplied operands.
        # Keep incomplete operands separately; an unknown vector is not a zero cost.
        if candidate.get('conditional_cost_vectors') and all(c['base_cost'] is not None for c in candidate['conditional_cost_vectors']):
            candidate.pop('declared_cost', None)
        if candidate.get('monthly_upkeep') is not None:
            candidate.pop('declared_upkeep', None)
        public['instances'].append(candidate)
    def compact(value, key=None):
        if key in {'condition', 'when'}:
            return condition_text(value)
        if isinstance(value, dict):
            return {k:compact(v,k) for k,v in value.items()}
        if isinstance(value, list):
            return [compact(v) for v in value]
        return value
    public['instances'] = compact(public['instances'])
    if 'cost_assessment' in public:
        public['semantics']['costs'] = (
            'Use cost_assessment.saved_stock_comparison and shortfall for each returned candidate. '
            'The comparison is for one applicable definition cost against the dated saved stock. '
            'An unknown comparison has no affordability conclusion. Final charges require live pricing.'
        )
    public['search_guidance'] = (
        'Objectives reorder evidence; they do not resolve unknown conditions or expand the validation budget. '
        'Use the declared effects below to choose a justified focus. A different objective is useful only when '
        'a different cost/output tradeoff would change the decision, not to look for missing game mechanics.'
    )
    public['declared_resource_channels'] = sorted({e['resource'] for row in result.get('instances', [])
        for e in row['effects'] if (e.get('declared_amount') or e.get('job_output_operand') or 0) > 0})
    return public


def group_job_effects(effects, inputs):
    """Factor repeated building predicates; preserve every ordered output branch."""
    grouped, jobs, consumed = [], {}, set()
    for effect in effects:
        condition = effect.get('condition')
        if (effect.get('kind') != 'job_potential' or not isinstance(condition, list)
                or len(condition) != 3 or condition[2] != 'job_units_staffing_and_modifiers_unknown'):
            grouped.append(effect)
            continue
        key = json.dumps([effect['job'], effect['capacity_operand'], condition[0]], sort_keys=True)
        if key not in jobs:
            group = {'kind': 'job_potential', 'job': effect['job'], 'capacity_operand': effect['capacity_operand'],
                     'condition': condition[0], 'actual_output_delta': None, 'outputs': [], 'inputs': []}
            for index, item in enumerate(inputs):
                if item['job'] == effect['job'] and item['condition'][0] == condition[0]:
                    group['inputs'].append({'resource': item['resource'], 'amount': item['amount'], 'condition': item['condition'][1]})
                    consumed.add(index)
            jobs[key] = group
            grouped.append(group)
        jobs[key]['outputs'].append({'resource': effect['resource'], 'amount': effect['job_output_operand'],
                                    'condition': condition[1]})
    return grouped, [item for index,item in enumerate(inputs) if index not in consumed]


def condition_text(value):
    """Readable scoped expression retaining operators and nested Boolean structure.

    The original ordered AST stays in the candidate's durable evidence. Conditions
    travel with the candidate so model-authored projections cannot strand C1-style
    references by dropping a separate dictionary.
    """
    if isinstance(value, str):
        if value.startswith('['):
            try:
                return condition_text(json.loads(value))
            except ValueError:
                pass
        return value
    if isinstance(value, list):
        if len(value) == 3 and value[1] in ('=', '?=', '!=', '<', '>', '<=', '>='):
            key, operator, operand = value
            if isinstance(operand, list):
                rendered = '{' + '; '.join(condition_text(v) for v in operand) + '}'
            else:
                rendered = str(operand)
            return f'{key or "item"} {operator} {rendered}'
        return ' AND '.join('(' + condition_text(v) + ')' for v in value) or 'definition declaration'
    return json.dumps(value, sort_keys=True)
