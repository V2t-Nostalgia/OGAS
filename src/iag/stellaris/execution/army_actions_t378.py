"""Army candidates, exact native selectors and declared queued-army save effect.

Only local recruitment is covered. Saved candidates are probes; the existing
Native command IsValid, actor/session/action authorization and Broker decide
whether a command can execute. No saved or scripted price becomes a quote.
"""
from __future__ import annotations

from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from .army_targets_t378 import CancelArmyRecruitmentTargetT378, RecruitArmyTargetT378
from .blocker_actions import BlockerSaveIndex, _id, _owned_colony, _parse, _refs, _section, _string
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding

RECRUIT = "recruit_army"
CANCEL = "cancel_army_recruitment"
MODELS = {RECRUIT: RecruitArmyTargetT378, CANCEL: CancelArmyRecruitmentTargetT378}
NULL_REF = 0xFFFFFFFF


def _target(action, target):
    if action not in MODELS:
        raise ValueError("Unsupported army action")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def _source(index, owner, colony_id):
    owned = _owned_colony(index, owner, colony_id)
    if owned is None:
        return None
    planet_id, _ = owned
    # Army queues are not the planet's ordinary build_queue. 4.6.x serializes
    # their reverse location as {type=2 id=<carrier PLANET>}, while buildable_army
    # serializes planet=<COLONY>. Keep these identities separate and unmodified.
    queues = []
    for queue_id, raw in index.construction_queues().items():
        if not raw:
            continue
        queue = _parse(raw)
        location = _section(queue, "location")
        if (_id(queue.one("owner")) == owner and _string(queue.one("type")) == "army"
                and location is not None and location.one("type") == "2"
                and _id(location.one("id")) == planet_id):
            queues.append((queue_id, queue))
    if len(queues) != 1:
        return None
    colony = _parse(index.numeric_map("colony")[colony_id])
    species = _refs(colony, "species_refs")
    return planet_id, queues[0][0], queues[0][1], species


def _army_item(raw, item_id, queue_id, owner, colony_id):
    if not raw:
        return None
    item = _parse(raw)
    army = _section(item, "buildable_army")
    if (army is None or _id(item.one("queue")) != queue_id
            or _id(item.one("paying_country")) != owner
            or _id(army.one("planet")) != colony_id
            or army.one("starbase") != str(NULL_REF)):
        return None
    army_type, species = _string(army.one("army_type")), _id(army.one("species"))
    if not isinstance(army_type, str) or species is None:
        return None
    return {"item_id": item_id, "army_type": army_type, "species_id": species,
            "source_colony_id": colony_id}


def measure(action, target, owner, index):
    target = _target(action, target)
    source = _source(index, owner, target["source_colony_id"])
    if source is None:
        return None
    planet, queue_id, queue, species = source
    items = index.construction_items()
    rows = []
    item_ids = _refs(queue, "items")
    for item_id in item_ids:
        row = _army_item(items.get(item_id), item_id, queue_id, owner, target["source_colony_id"])
        if row and row["army_type"] == target["army_type"] and row["species_id"] == target["species_id"]:
            rows.append(row)
    return {"planet_id": planet, "queue_id": queue_id, "queue_items": rows, "queue_item_ids": item_ids,
            "source_species_present": target["species_id"] in species}


def bindings(action, target, owner, index, catalog=None):
    target = _target(action, target)
    before = measure(action, target, owner, index)
    if before is None:
        raise ValueError("Army source is not an exact owned colony with an owned army queue")
    actor = NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner)
    if action == CANCEL:
        if target["item_id"] not in {row["item_id"] for row in before["queue_items"]}:
            raise ValueError("Exact queued recruited army is absent from the owned colony")
        return (actor, NativeProbeBinding(field="item", storage_kind="ref",
                                         reference_type="CConstructionQueueItem", value=target["item_id"]))
    if not before["source_species_present"] or not index.optional_numeric_map("species_db").get(target["species_id"]):
        raise ValueError("Recruitment species is absent from the source colony or species database")
    selector = f"army.{target['source_colony_id']}.{target['species_id']}.{before['queue_id']}.{target['army_type']}"
    return (actor,
            NativeProbeBinding(field="queue", storage_kind="ref", reference_type="CConstructionQueue", value=before["queue_id"]),
            NativeProbeBinding(field="buildable", storage_kind="buildable_producer", reference_type="CBuildable",
                               value=0, text_value=selector))


def _definitions(saved):
    from iag.rules.saved_department_actions import disabled, members

    for source, node in saved.rules.index.effective_roots("armies"):
        if disabled(node) or not members(node, "prerequisites") <= saved.known:
            continue
        if any(child.key == "recruitable" and child.value == "no" for child in node.children or ()):
            continue
        # Validation and canonical selector spelling use the very same model.
        RecruitArmyTargetT378(source_colony_id=0, species_id=0, army_type=node.key)
        yield node.key, {"file": source.relative_path, "line": node.line, "definition": node.key}


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or type(lots) is not int or lots != 1:
        raise ValueError("Unsupported army candidate request")
    if resource_key is not None:
        raise ValueError("Army recruitment has no produced-resource candidate filter")
    wanted = _target(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    if definition_key is not None and (type(definition_key) is not str or not definition_key):
        raise ValueError("Expected an army definition key")
    rows, scanned, truncated = [], 0, False
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        definitions = list(_definitions(saved)) if action == RECRUIT else []
        species_db = index.optional_numeric_map("species_db")
        for colony_id in sorted(index.numeric_map("colony")):
            if wanted is not None and wanted["source_colony_id"] != colony_id:
                continue
            if where and "source_colony_id" in where and where["source_colony_id"] != colony_id:
                continue
            source = _source(index, owner, colony_id)
            if source is None:
                continue
            planet, queue_id, queue, species = source
            probes = []
            if action == RECRUIT:
                probes = (({"source_colony_id": colony_id, "army_type": key, "species_id": sp, "quantity": 1}, evidence)
                          for key, evidence in definitions for sp in species if species_db.get(sp)
                          and (definition_key is None or key == definition_key))
            else:
                items = index.construction_items()
                for item_id in _refs(queue, "items"):
                    item = _army_item(items.get(item_id), item_id, queue_id, owner, colony_id)
                    if item and (definition_key is None or item["army_type"] == definition_key):
                        probes.append((item, {"item_id": item_id}))
            for selected, provenance in probes:
                if (wanted is not None and selected != wanted) or not matches_where(selected, where):
                    continue
                if scanned >= SCAN_ROW_CAP:
                    truncated = True
                    break
                scanned += 1
                rows.append({"parameters": selected, "evidence": {
                    **provenance, "planet_id": planet, "queue_id": queue_id,
                    "ownership": "owned_colony_carrier_planet_army_queue",
                    "price_status": "unknown", "time_status": "unknown",
                    "eligibility": "owned_save_target_requires_current_native_validation"}})
            if truncated:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation", "candidates": rows[:limit],
            "truncated": truncated or len(rows) > limit, "scan_rows": scanned, "scan_truncated": truncated}


def basis(action, target, owner, saved, **proof):
    target = _target(action, target)
    return {"before": measure(action, target, owner, saved.snapshot.index), "target": target,
            "owner": owner, "before_game_date": saved.visible["game_date"],
            "snapshot_id": saved.visible["snapshot_id"]}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches

    target = _target(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, after, read_error = proof.get("before"), None, None
    bound = (before is not None and proof.get("target") == target and proof.get("owner") == owner
             and baseline_date_matches(proof, posted, owner))
    if bound:
        try:
            after = measure(action, target, owner, save.get("index") or BlockerSaveIndex(save["gamestate"]))
        except ValueError as error:
            read_error = str(error)
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verdict, stage, added = None, None, []
    if (bound and after is not None and all(dates) and dates[1] >= dates[0]
            and before["planet_id"] == after["planet_id"] and before["queue_id"] == after["queue_id"]):
        previous = {row["item_id"] for row in before["queue_items"]}
        current = {row["item_id"] for row in after["queue_items"]}
        if action == RECRUIT:
            added = sorted(current - previous)
            if added:
                verdict, stage = True, "order_recorded"
        elif target["item_id"] in previous and target["item_id"] not in after["queue_item_ids"]:
            # The declared effect is removal of this exact queued recruitment.
            # Refunds and completed armies are not claimed by this reader.
            verdict, stage = True, "recruitment_removed"
    result = _evidence(save, posted, target,
                       {"before": before, "after": after, "exact_target_binding": bound,
                        "new_item_ids": added, "read_error": read_error}, verdict,
                       "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if stage:
        result["effect_stage"] = stage
    return result
