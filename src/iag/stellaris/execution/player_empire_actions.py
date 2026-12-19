"""Player empire action hooks: edicts, empire policies and ascension perks (T-223.1).

Self-contained candidate, binding, basis and effect hooks for the declarative
ProductAction rows that Sol wires in `product_actions.py`. This module owns no
shared tables: edict and policy candidate enumeration delegates to the reviewed
`saved.query` path, while disable-edict and ascension-perk enumeration extend
the same authorized snapshot object without inventing new snapshot APIs.

Native shapes come from the exact-build recovered SDK entry for 4.6.0 Windows
(`stellaris_4_6_0_windows_sdk.hpp`): edict commands bind `country` (CCountry
ref) plus `name` (CString), `add_policy_command` binds `policy`
(definition_pointer) plus `option` (definition_member of `policy`), and
`activate_ascension_perk_command` binds `country` plus `object`
(definition_pointer). No hardcoded native addresses appear here.
"""
from __future__ import annotations

from functools import cached_property

from iag.core.campaign_strategy import game_date_parts
from iag.rules.saved_department_actions import disabled, members
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.department_save_effects import department_transition, measure_department_effect
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.save_reconciliation import _evidence
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import country_actions
from iag.stellaris.state.state_index import WorldStateIndex

EMPIRE_ACTIONS = ("enable_edict", "disable_edict", "set_empire_policy", "activate_ascension_perk")
SHARED_MEASURE_ACTIONS = ("enable_edict", "set_empire_policy")
# A conservative count derived from the effective rule text only: one slot per
# completed tradition tree plus one for tech_ascension_theory. Engine-side
# modifiers (civics, AP bonuses) are not visible in this derivation, so slot
# availability is evidence, never authority; native IsValid decides.
ASCENSION_TECHNOLOGY = "tech_ascension_theory"
# Directly evaluable whitelisted triggers inside a perk `potential` block. Any
# other scripted content excludes the perk instead of guessing.
PERK_FACT_TRIGGERS = {"has_technology": "technology", "has_ascension_perk": "perk", "has_tradition": "tradition"}


def validate_empire_target(action, target):
    """Validate against the registered semantic contract of the action.

    All four operations have registered ActionSpecs once their ProductAction
    rows exist; no model-shape fallback is accepted here.
    """
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")


def ascension_perk_keys(raw_country):
    """Parse the country's saved ascension perk list."""
    data = dict(parse_clausewitz(raw_country))
    return {value for key, value in data.get("ascension_perks", []) if key == "__value__"}


def _completed_trees(saved):
    government = saved.government
    opened = government["tradition_categories"]
    adopted = government["traditions"]
    completed = set()
    for tree in opened:
        row = saved.rules.families["tradition_categories"].get(tree)
        if row is None:
            continue
        node = row[1]
        adoption = node.scalar("adoption_bonus")
        members_of_tree = members(node, "traditions")
        if adoption and members_of_tree and (members_of_tree | {adoption}) <= adopted:
            completed.add(tree)
    return completed


def _perk_facts(saved):
    return {
        "technology": set(saved.known),
        "perk": ascension_perk_keys(saved.snapshot.index.numeric_map("country")[saved.actor]),
        "tradition": set(saved.government["traditions"]),
    }


def _simple_trigger_evaluable(child, facts):
    """Evaluate one whitelisted scalar trigger row; return True/False/None (unknown)."""
    if child.key in PERK_FACT_TRIGGERS and child.value is not None and child.children is None:
        return child.value in facts[PERK_FACT_TRIGGERS[child.key]]
    if child.key == "NOT" and child.children is not None:
        rows = [row for row in child.children if row.key is not None]
        if len(rows) == 1 and rows[0].key in PERK_FACT_TRIGGERS and rows[0].value is not None \
                and rows[0].children is None:
            return rows[0].value not in facts[PERK_FACT_TRIGGERS[rows[0].key]]
    return None


def perk_potential_status(node, facts):
    """'pass' when every potential block is whitelisted-evaluable and true, 'fail'
    when whitelisted and false, 'unevaluated' when any scripted content is unknown."""
    worst = "pass"
    for block in node.all("potential"):
        statuses = []
        for child in block.children or ():
            if child.key in set(PERK_FACT_TRIGGERS) | {"NOT"}:
                statuses.append(_simple_trigger_evaluable(child, facts))
            else:
                statuses.append(None)
        if not statuses or any(status is None for status in statuses):
            worst = "unevaluated"
        elif not all(statuses):
            if worst == "pass":
                worst = "fail"
    return worst


class AscensionPerkRules:
    """Effective ascension perk definitions from the same rules index and load plan."""

    def __init__(self, index):
        self.index = index

    @cached_property
    def perks(self):
        return {node.key: (source, node) for source, node in self.index.effective_roots("ascension_perks")}


def _perk_rows(saved):
    """Enumerate selectable ascension perks from the authorized snapshot.

    Slots are computed as completed tradition trees plus tech_ascension_theory.
    Perks with unevaluated scripted potential are excluded, never guessed.
    """
    if saved.rules is None or not hasattr(saved.rules.index, "effective_roots"):
        return
    raw_country = saved.snapshot.index.numeric_map("country")[saved.actor]
    owned = ascension_perk_keys(raw_country)
    completed = _completed_trees(saved)
    slots = len(completed) + int(ASCENSION_TECHNOLOGY in saved.known)
    if len(owned) >= slots:
        return
    facts = _perk_facts(saved)
    definitions = AscensionPerkRules(saved.rules.index).perks
    for key in sorted(definitions):
        if key in owned:
            continue
        source, node = definitions[key]
        if disabled(node):
            continue
        if perk_potential_status(node, facts) != "pass":
            continue
        required = members(node, "prerequisites")
        if not required <= set(saved.known):
            continue
        yield {"definition_key": key}, {
            "rule": f"{source.relative_path}:{node.line}",
            "owned_ascension_perk_count": len(owned),
            "computed_ascension_perk_slots": slots,
            "completed_tradition_trees": sorted(completed),
            "ascension_theory_researched": ASCENSION_TECHNOLOGY in saved.known,
            "prerequisites": sorted(required),
            "rule_load_fingerprint": saved.rules.index.load_plan.fingerprint,
            "runtime_checks": ["native_isvalid_full_scripted_triggers", "engine_slot_modifiers"],
        }


def _disable_edict_rows(saved):
    """Active edicts are the disable candidates. Scripted removal restrictions are
    not part of the effective rule text surface evaluated here; the native IsValid
    validation remains the exact gate."""
    government = saved.government
    definitions = saved.rules.families["edicts"] if saved.rules is not None else {}
    for key in sorted(government["edicts"]):
        row = definitions.get(key)
        yield {"definition_key": key}, {
            "rule": f"{row[0].relative_path}:{row[1].line}" if row else None,
            "edict_rule_present": row is not None,
            "active_since": government["edicts"][key],
            "runtime_checks": ["native_isvalid_removal_conditions"],
        }


def empire_candidates(action, saved, *, limit=8, target=None, lots=1, definition_key=None):
    """candidate_source hook for the four player empire actions.

    `enable_edict` and `set_empire_policy` delegate to the reviewed shared
    enumeration. `disable_edict` and `activate_ascension_perk` extend the same
    authorized snapshot. An edict definition_key filter is translated into an
    exact target before querying, so a requested definition outside the first
    truncated window is still found; truncation reflects the filtered enumeration.
    """
    if action not in EMPIRE_ACTIONS:
        raise ValueError("Unsupported empire candidate request")
    if type(limit) is not int or not 1 <= limit <= 16:
        raise ValueError("Unsupported department candidate request")
    if definition_key is not None and action not in {"enable_edict", "disable_edict"}:
        raise ValueError("Definition filtering is restricted to edicts in this family")
    if action in ("enable_edict", "set_empire_policy"):
        exact = target
        if definition_key is not None:
            filtered_target = validate_empire_target(action, {"definition_key": definition_key})
            if target is not None and validate_empire_target(action, target) != filtered_target:
                # Target/filter mismatch: the intersection is empty by construction,
                # reported truthfully instead of querying a synthetic key.
                return {"schema": "saved_department_candidates.v1", "action_type": action,
                        "status": "observed" if saved.same_version else "rules_version_mismatch",
                        "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
                        "authority": "saved_candidate_requires_current_native_validation",
                        "truncated": False, "candidates": []}
            else:
                exact = filtered_target
        rows = saved.query(action, limit=limit, target=exact, lots=lots)
        return rows
    validated_target = validate_empire_target(action, target) if target is not None else None
    rows_out = []
    reader = _disable_edict_rows if action == "disable_edict" else _perk_rows
    if saved.same_version:
        for candidate, proof in reader(saved):
            if definition_key is not None and candidate["definition_key"] != definition_key:
                continue
            if validated_target is not None and candidate != validated_target:
                continue
            rows_out.append({"parameters": validate_empire_target(action, candidate), "evidence": proof})
            if len(rows_out) > limit:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "truncated": len(rows_out) > limit, "candidates": rows_out[:limit]}


def edict_bindings(action, target, country, index, catalog=None):
    """CAddEdictCommand/CRemoveEdictCommand: CCountry ref plus CString edict name."""
    order = validate_empire_target(action, target)
    return (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=country),
        NativeProbeBinding(field="name", storage_kind="string", reference_type="", value=0,
                           text_value=order["definition_key"]),
    )


def policy_bindings(action, target, country, index, catalog=None):
    """CSetPolicyCommand: CCountry ref, definition_pointer policy group and the
    definition_member option index. The index must already be validated against
    the effective rules by the candidate window: candidate enumeration regenerates
    it from the current rule order, so a caller-supplied ordinal that disagrees
    never survives candidate matching. Missing or absent ordinals are rejected."""
    validated = validate_empire_target(action, target)
    ordinal = validated.get("policy_option_index")
    if type(ordinal) is not int:
        raise ValueError("Empire policy bindings require the rules-derived option index")
    return (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=country),
        NativeProbeBinding(field="policy", storage_kind="definition_pointer", reference_type="", value=0,
                           text_value=validated["policy_group_key"]),
        NativeProbeBinding(field="option", storage_kind="definition_member", reference_type="policy", value=ordinal),
    )


def ascension_perk_bindings(action, target, country, index, catalog=None):
    """activate_ascension_perk_command: CCountry ref plus object definition_pointer."""
    order = validate_empire_target(action, target)
    return (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=country),
        NativeProbeBinding(field="object", storage_kind="definition_pointer", reference_type="", value=0,
                           text_value=order["definition_key"]),
    )


def empire_effect_proof(action, target, saved):
    """Freeze rule-backed attribution inputs for the effect comparison."""
    if action == "set_empire_policy":
        # Regenerate the option ordinal from the current ordered effective rules
        # in this exact saved context. A caller ordinal that survives candidate
        # matching but no longer matches the rule order of the pre-Post window
        # is a stale submission and is rejected here, before any native write.
        resolved = saved.policy_target(target["policy_group_key"], target["policy_option_key"])
        supplied = target.get("policy_option_index")
        if supplied is not None and supplied != resolved["policy_option_index"]:
            raise ValueError("Policy option index differs from the effective rules for this window.")
        shared = saved.effect_proof(action, target)
        return {**shared, "resolved_policy_option_index": resolved["policy_option_index"]}
    if action == "activate_ascension_perk":
        raw_country = saved.snapshot.index.numeric_map("country")[saved.actor]
        completed = _completed_trees(saved)
        return {
            "owned_ascension_perks_before": sorted(ascension_perk_keys(raw_country)),
            "completed_tradition_trees": sorted(completed),
            "computed_ascension_perk_slots": len(completed) + int(ASCENSION_TECHNOLOGY in saved.known),
        }
    if action == "disable_edict":
        return {"active_since": saved.government["edicts"].get(target["definition_key"])}
    return saved.effect_proof(action, target)


def measure_empire_effect(action, target, owner, index, basis):
    """Save-side observation for the four actions; enable_edict and
    set_empire_policy reuse the reviewed shared measurement exactly."""
    if action in SHARED_MEASURE_ACTIONS:
        return measure_department_effect(action, target, owner, index, basis)
    raw = index.numeric_map("country").get(owner)
    if raw is None:
        return None
    if action == "disable_edict":
        edicts = country_actions(raw)["edicts"]
        return {"active": target["definition_key"] in edicts, "started": edicts.get(target["definition_key"])}
    if action == "activate_ascension_perk":
        perks = ascension_perk_keys(raw)
        return {"owned": target["definition_key"] in perks, "perk_count": len(perks)}
    return None


def empire_basis(action, target, owner, saved, **proof):
    """effect_basis hook: pre-Post baseline with attributable before state."""
    proof.update(empire_effect_proof(action, target, saved))
    return {**proof, "before": measure_empire_effect(action, target, owner, saved.snapshot.index, proof)}


def empire_transition(action, target, owner, before, after, basis, post_date):
    if action in SHARED_MEASURE_ACTIONS:
        return department_transition(action, target, owner, before, after, basis, post_date)
    if action == "disable_edict":
        if not before["active"]:
            return None
        return None if after["active"] else True
    if action == "activate_ascension_perk":
        if before["owned"]:
            return None
        if after["owned"]:
            prior = basis.get("owned_ascension_perks_before")
            return True if prior is None or target["definition_key"] not in prior else None
        return False
    return None


def read_empire_effect(action, target, owner, save, posted):
    """effect_reader hook following the reviewed save_evidence protocol."""
    basis = dict(posted.get("department_effect_basis") or {})
    before = basis.get("before")
    after = measure_empire_effect(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]), basis) \
        if before is not None else None
    expected = dict(target)
    observed = {"before": before, "after": after}
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    if before is None or after is None or not post_date or not save_date:
        return _evidence(save, posted, expected, observed, None, "department_effect_evidence_incomplete")
    verdict = empire_transition(action, target, owner, before, after, basis, post_date)
    if verdict is False and save_date <= post_date:
        verdict = None
    reason = {True: "department_effect_observed", False: "later_save_refutes_department_effect",
              None: "department_effect_remains_unconfirmed"}[verdict]
    return _evidence(save, posted, expected, observed, verdict, reason)
