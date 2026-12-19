"""Player fleet maintenance hooks: upgrade, repair, reinforcement, return to base (T-231.1).

Save-derived candidates, exact ownership baselines and attributable effects for
``upgrade_fleet``, ``repair_fleet``, ``reinforce_selected_fleet`` and the
``return_fleet_to_base`` semantic action. Targets are validated by the shared
``action_registry.py`` contracts. All four actions are connected through the
product description table and exact-build Native bindings.

Order tokens and field paths come from the read-only real player-click
references ``shared/player-click-reference/fleet-upgrade`` and
``return-to-base`` (before/after/result triples):

- upgrade click: ``fleet.current_order.upgrade_design_at_orbitable_fleet_order``
  with ``orbitable.starbase`` (starbase_mgr index), per-ship anonymous
  ``status`` rows (``ship``, ``upgrade_implementation.design``,
  ``build_queue_item``, ``status=upgrade_upgrading``), ``queue`` (the starbase's
  shipyard queue id) and a unique ``order_id``. The same click adds
  ``buildable_ship_upgrade`` items (``ship_design`` / ``orbitable.starbase`` /
  ``ship``) to that shipyard queue. On completion the ship's
  ``ship_design_implementation.design`` becomes the queued design.
- return click: ``fleet.order.return_fleet_order`` (queued, not current) with
  fields ``exclude_allied`` / ``home_base`` / ``can_reach`` / ``order_id`` /
  ``commissioner`` and NO destination field. The only save-backed return
  destination is the fleet template's ``home_base.orbitable.starbase``; fleets
  without a template remain candidates because the real player click proves
  the engine itself targets the nearest allied starbase when no home base is
  recorded; completion is only confirmable when the home base is save-backed
  (never nearest-station fabrication).
- repair click (real r730 reference, fleet 3): ``fleet.current_order.
  repair_fleet_order`` with the same field shape ``exclude_allied=no /
  home_base=no / can_reach=yes / order_id / commissioner=4294967295`` and NO
  destination field. The repair destination is the engine-chosen nearest
  friendly starbase and is never fabricated. ``repair_fleet_order`` is a
  distinct token from ``return_fleet_order``.

Native bindings use the recovered exact-build SDK catalog:
``fleet_upgrade_design_command`` and ``reinforce_fleet_command`` are flat
commands. Repair and return use ``queue_fleet_order_command`` with the engine's
owned order factory, recovered UI flags and the click-proven replacement queue
mode. Factory objects are destroyed only by their owning command.
"""
from __future__ import annotations

from iag.core.campaign_strategy import game_date_parts
from iag.core.contracts import FrozenContract
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.save_reconciliation import _evidence
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import (
    INVALID_OBJECT_ID,
    actual_design_counts,
    anonymous_sections,
    durability_requires_repair,
    float_scalar,
    fleet_template_profile,
    integer_scalar,
    integer_values,
    movement_profile,
    named_sections,
    optional_section,
    owned_fleet_ids,
    ship_durability_summary,
)
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry

FLEET_ACTIONS = ("upgrade_fleet", "repair_fleet", "reinforce_selected_fleet", "return_fleet_to_base")
MAINTENANCE_ORDER_TOKENS = ("upgrade_design_at_orbitable_fleet_order", "repair_fleet_order", "return_fleet_order")
DURABILITY_LAYERS = ("hull", "armor", "shield")


def validate_fleet_target(action, target):
    """Validate against the registered semantic contract; no local fallback."""
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")


def _owned_fleet(index, owner, fleet_id):
    """Join the fleet object to exact country ownership; no cross-type joins."""
    countries = index.numeric_map("country")
    country = countries.get(owner)
    if not country or fleet_id not in owned_fleet_ids(country):
        return None
    block = index.numeric_map("fleet").get(fleet_id)
    if not block:
        return None
    claimed_elsewhere = any(
        country_id != owner and other and fleet_id in owned_fleet_ids(other)
        for country_id, other in countries.items()
    )
    if claimed_elsewhere:
        return None
    return block


def _fleet_orders(fleet_block):
    """Parse current and queued orders as token/fields/order_id rows.

    ``order_id`` is the unique discriminator the baseline uses so a preexisting
    order never confirms a new request.
    """
    rows = []
    for location, section in (
        ("current", optional_section(fleet_block, "current_order")),
        ("queued", optional_section(fleet_block, "order")),
    ):
        if not section:
            continue
        tokens = {key for key, value in parse_clausewitz(section)
                  if key.endswith("_order") and isinstance(value, list)}
        for key in sorted(tokens):
            for content in named_sections(section, key):
                fields = {name: value for name, value in parse_clausewitz(content)
                          if isinstance(value, str)}
                order_id = fields.get("order_id")
                rows.append({
                    "location": location, "token": key, "fields": fields, "content": content,
                    "order_id": int(order_id) if isinstance(order_id, str) and order_id.isdecimal() else None,
                })
    return rows


def _fleet_templates(index, owner):
    countries = index.numeric_map("country")
    country = countries.get(owner)
    if not country:
        return {}
    manager = optional_section(country, "fleet_template_manager")
    blocks = index.optional_numeric_map("fleet_template")
    output = {}
    for template_id in integer_values(manager, "fleet_template"):
        block = blocks.get(template_id)
        if block is not None:
            output[template_id] = fleet_template_profile(template_id, block)
    return output


def _template_for_fleet(index, owner, fleet_block):
    template_id = integer_scalar(fleet_block, "fleet_template")
    if template_id in (None, INVALID_OBJECT_ID):
        return None
    return _fleet_templates(index, owner).get(int(template_id))


def _home_base(template):
    """The template's save-backed home starbase index, or None when unrecorded."""
    if template is None or template.get("home_starbase_index") in (None, INVALID_OBJECT_ID):
        return None
    return int(template["home_starbase_index"])


def _queued_template_rows(template_block):
    """Reinforcement queue facts parsed from the raw fleet template block.

    The real save serializes ``all_queued`` with a nested
    ``construction_queue_items`` handle list AND an
    ``upgrade_design_implementations`` section whose inner design / upgrade /
    growth_stage integers are metadata, not queue handles. The shared
    ``fleet_template_profile`` contract flattens every integer of
    ``all_queued``, so this action measures the exact structure itself: only
    ``construction_queue_items`` ids are queue handles. The design rows of
    ``fleet_template_design`` also carry an ``items`` list repeating the
    handles queued against that exact design row (observed in the r730 player
    click reference), and the raw block is kept for provenance.
    """
    all_queued_raw = optional_section(template_block, "all_queued") or ""
    handles = integer_values(all_queued_raw, "construction_queue_items")
    upgrade_implementations = []
    for implementation in anonymous_sections(
            optional_section(all_queued_raw, "upgrade_design_implementations")):
        upgrade_implementations.append({
            "design": integer_scalar(implementation, "design"),
            "upgrade": integer_scalar(implementation, "upgrade"),
            "growth_stage": integer_scalar(implementation, "growth_stage"),
        })
    design_row_items = {}
    for entry in anonymous_sections(optional_section(template_block, "fleet_template_design")):
        implementation = optional_section(entry, "ship_design_implementation")
        design_id = integer_scalar(implementation, "design")
        if design_id is not None:
            design_row_items.setdefault(int(design_id), []).extend(integer_values(entry, "items"))
    return {"handles": handles, "design_row_items": design_row_items,
            "upgrade_implementations": upgrade_implementations, "all_queued_raw": all_queued_raw}


def _verified_reinforcement_items(index, owner, template_id, handles, design_targets, design_row_items):
    """Cross-check each queued handle against its exact construction record.

    A handle confirms nothing unless the item exists in the shared item
    manager, is paid by the executing owner, sits inside the owner's own
    ``type=ships`` queue that lists it, references this exact fleet template,
    implements a design row the template actually targets (design / upgrade /
    growth stage), and is repeated in that design row's ``items`` list. A
    foreign-country or foreign-queue item with a colliding number never
    attributes, and the nested design metadata of ``all_queued`` never enters
    the handle list in the first place.
    """
    items = index.construction_items()
    queues = index.construction_queues()
    rows = []
    for handle in handles:
        row = {"handle": handle, "item_recorded": False, "attributed": False,
               "paying_country": None, "queue": None, "queue_owner": None,
               "queue_listed": False, "fleet_template": None, "design": None,
               "upgrade": None, "growth_stage": None, "design_row_listed": False,
               "resources": {}}
        item = items.get(handle)
        if item is None:
            rows.append(row)
            continue
        row["item_recorded"] = True
        row["paying_country"] = integer_scalar(item, "paying_country")
        row["queue"] = integer_scalar(item, "queue")
        resources = optional_section(item, "resources")
        for key, value in parse_clausewitz(resources):
            if isinstance(value, str):
                try:
                    row["resources"][key] = float(value)
                except ValueError:
                    pass
        reinforcement = optional_section(item, "buildable_ship_reinforcement")
        implementation = optional_section(reinforcement, "ship_design_implementation")
        row["fleet_template"] = integer_scalar(reinforcement, "fleet_template")
        row["design"] = integer_scalar(implementation, "design")
        row["upgrade"] = integer_scalar(implementation, "upgrade")
        row["growth_stage"] = integer_scalar(implementation, "growth_stage")
        queue = queues.get(row["queue"]) if row["queue"] is not None else None
        row["queue_owner"] = integer_scalar(queue, "owner") if queue else None
        row["queue_listed"] = bool(queue) and handle in integer_values(queue, "items")
        # The queue type must come from the top-level key; a bare regex match
        # hits the nested ``location.type`` integer first.
        queue_type = next((value for key, value in parse_clausewitz(queue or "")
                           if key == "type" and isinstance(value, str)), None)
        implementation_matches = any(
            int(target_row["design_id"]) == row["design"]
            and target_row.get("upgrade_id") == row["upgrade"]
            and target_row.get("growth_stage") == row["growth_stage"]
            for target_row in design_targets
        )
        design_key = row["design"] if row["design"] is not None else -1
        row["design_row_listed"] = handle in design_row_items.get(design_key, [])
        row["attributed"] = bool(
            reinforcement
            and row["paying_country"] == owner
            and queue
            and row["queue_owner"] == owner
            and row["queue_listed"]
            and queue_type == "ships"
            and row["fleet_template"] == int(template_id)
            and implementation_matches
            and row["design_row_listed"]
        )
        rows.append(row)
    return rows


def _shipyard_starbase(index, owner, starbase_index):
    """Resolve an owned starbase with a verified owned shipyard build queue."""
    identity = index.starbase_identities().get(starbase_index)
    if not identity or identity.get("owner_country_id") != owner:
        return None
    block = index.starbases().get(starbase_index)
    if not block:
        return None
    modules = optional_section(block, "modules")
    if not any(isinstance(value, str) and value == "shipyard"
               for key, value in parse_clausewitz(modules)):
        return None
    queue_id = integer_scalar(block, "shipyard_build_queue")
    if queue_id in (None, INVALID_OBJECT_ID):
        return None
    queue = index.construction_queues().get(int(queue_id))
    if not queue or integer_scalar(queue, "owner") != owner:
        return None
    return {"starbase_index": int(starbase_index), "shipyard_build_queue_id": int(queue_id),
            "system_id": identity.get("system_id")}


def _upgrade_items(index, owner, queue_id):
    """Ship-upgrade items of the owned queue keyed to their target ship."""
    queue = index.construction_queues().get(queue_id)
    if not queue or integer_scalar(queue, "owner") != owner:
        return None
    items = {}
    records = index.construction_items()
    for item_id in integer_values(queue, "items"):
        item = records.get(item_id)
        if item is None:
            return None
        if integer_scalar(item, "paying_country") != owner or integer_scalar(item, "queue") != queue_id:
            continue
        upgrade = optional_section(item, "buildable_ship_upgrade")
        if not upgrade:
            continue
        items[item_id] = {
            "item_id": item_id,
            "ship": integer_scalar(upgrade, "ship"),
            "ship_design": integer_scalar(upgrade, "ship_design"),
            "starbase": integer_scalar(optional_section(upgrade, "orbitable"), "starbase"),
        }
    return items


def _ship_class(fleet_block):
    return next((value for key, value in parse_clausewitz(fleet_block)
                 if key == "ship_class" and isinstance(value, str)), None)


def measure(action, target, owner, index):
    """Exact save-side baseline for one fleet maintenance target.

    Returns None when ownership or structural facts are unverifiable; callers
    never fall back to looser evidence.
    """
    fleets = index.numeric_map("fleet")
    ships = index.optional_numeric_map("ships")
    if action == "reinforce_selected_fleet":
        template = _fleet_templates(index, owner).get(int(target["fleet_template_id"]))
        if template is None:
            return None
        template_block = (index.optional_numeric_map("fleet_template") or {}).get(int(target["fleet_template_id"]))
        if template_block is None:
            return None
        fleet_id = template.get("fleet_id")
        fleet_block = fleets.get(fleet_id) if fleet_id is not None else None
        if not fleet_block or _owned_fleet(index, owner, int(fleet_id)) is None:
            return None
        ship_ids = integer_values(fleet_block, "ships")
        counts = actual_design_counts(ship_ids, ships)
        composition = []
        deficit = 0
        for row in template["design_targets"]:
            design_id = int(row["design_id"])
            current = counts.get(design_id, 0)
            target_count = int(row["target_count"])
            missing = max(0, target_count - current)
            deficit += missing
            composition.append({"design_id": design_id, "target_count": target_count,
                                "current_count": current, "missing_count": missing})
        queued = _queued_template_rows(template_block)
        verified = _verified_reinforcement_items(
            index, owner, int(target["fleet_template_id"]), queued["handles"],
            template["design_targets"], queued["design_row_items"])
        return {"fleet_template_id": int(target["fleet_template_id"]), "fleet_id": int(fleet_id),
                "ship_ids": ship_ids, "composition": composition, "deficit": deficit,
                "queued_item_handles": list(queued["handles"]),
                "queued_items": verified,
                "all_queued_raw": queued["all_queued_raw"],
                "queued_upgrade_implementations": queued["upgrade_implementations"]}
    fleet_id = int(target["fleet_id"])
    fleet_block = _owned_fleet(index, owner, fleet_id)
    if fleet_block is None:
        return None
    ship_ids = integer_values(fleet_block, "ships")
    template = _template_for_fleet(index, owner, fleet_block)
    implementations = []
    for ship_id in ship_ids:
        implementation = optional_section(ships.get(ship_id) or "", "ship_design_implementation")
        implementations.append({
            "ship": ship_id,
            "design": integer_scalar(implementation, "design"),
            "upgrade": integer_scalar(implementation, "upgrade"),
        })
    per_ship_durability = {}
    for ship_id in ship_ids:
        block = ships.get(ship_id) or ""
        hull_max = float_scalar(block, "max_hitpoints")
        armor_max = float_scalar(block, "max_armor_hitpoints")
        per_ship_durability[str(ship_id)] = {
            "hull_ratio": (float_scalar(block, "hitpoints") or 0.0) / hull_max if hull_max and hull_max > 0 else None,
            "armor_ratio": (float_scalar(block, "armor_hitpoints") or 0.0) / armor_max if armor_max and armor_max > 0 else None,
        }
    observed = {
        "fleet_id": fleet_id,
        "ship_ids": ship_ids,
        "ship_count": len(ship_ids),
        "ship_class": _ship_class(fleet_block),
        "movement": movement_profile(fleet_block),
        "orders": _fleet_orders(fleet_block),
        "fleet_template_id": integer_scalar(fleet_block, "fleet_template"),
        "home_starbase_index": _home_base(template),
        "ship_implementations": implementations,
        "upgradeable_ships": [row for row in implementations
                              if row["upgrade"] not in (None, INVALID_OBJECT_ID)],
        "durability": ship_durability_summary(ship_ids, ships),
        "per_ship_durability": per_ship_durability,
    }
    home = observed["home_starbase_index"]
    if home is not None:
        identity = index.starbase_identities().get(home) or {}
        observed["home_system_id"] = identity.get("system_id")
        observed["home_owner_id"] = identity.get("owner_country_id")
    if action == "upgrade_fleet":
        shipyard = _shipyard_starbase(index, owner, int(target["shipyard_starbase_id"]))
        observed["shipyard"] = ({key: shipyard[key] for key in ("starbase_index", "shipyard_build_queue_id", "system_id")}
                                if shipyard else None)
        upgrade_items = (_upgrade_items(index, owner, shipyard["shipyard_build_queue_id"]) or {}) if shipyard else {}
        observed["upgrade_queue_items"] = sorted((dict(item) for item in upgrade_items.values()),
                                                 key=lambda item: item["item_id"])
    return observed


def candidates(action, saved, *, limit=16, target=None, lots=1):
    """saved_department_candidates.v1 hook for the fleet maintenance family.

    Exclusions are evidence-based: wrong or ambiguous owner, empty fleets,
    starbase-class fleets, duplicate maintenance orders, unresolvable targets.
    Eligibility is never decided here — current native IsValid remains the
    authority — but rows without actual damage/upgrade/deficit/home-base
    evidence are not offered because the engine operation would be a no-op.
    """
    if action not in FLEET_ACTIONS or type(limit) is not int or not 1 <= limit <= 16 \
            or type(lots) is not int or lots != 1:
        raise ValueError("Unsupported player fleet maintenance candidate request")
    wanted = validate_fleet_target(action, target) if target is not None else None
    rows = []

    def result(truncated=False):
        return {"schema": "saved_department_candidates.v1", "action_type": action,
                "status": "observed" if saved.same_version else "rules_version_mismatch",
                "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
                "authority": "saved_candidate_requires_current_native_validation",
                "candidates": rows[:limit], "truncated": truncated}

    if not saved.same_version:
        return result()
    index = saved.snapshot.index
    owner = saved.actor
    fleets = index.numeric_map("fleet")
    ships = index.optional_numeric_map("ships")

    def emit(candidate_target, evidence):
        rows.append({"parameters": candidate_target, "evidence": evidence})
        return len(rows) > limit

    if action == "reinforce_selected_fleet":
        templates = _fleet_templates(index, owner)
        for template_id in sorted(templates):
            template = templates[template_id]
            candidate_target = {"fleet_template_id": int(template_id)}
            if wanted is not None and candidate_target != wanted:
                continue
            baseline = measure(action, candidate_target, owner, index)
            if baseline is None or baseline["deficit"] < 1:
                continue
            if baseline["queued_item_handles"]:
                continue  # Reinforcement already queued for this exact template.
            proof = {
                "fleet_id": baseline["fleet_id"],
                "deficit": baseline["deficit"],
                "composition": baseline["composition"],
                "template_home_starbase_index": template.get("home_starbase_index"),
                "eligibility": "owned_save_target_requires_current_native_validation",
            }
            if emit(candidate_target, proof):
                return result(True)
        return result()

    countries = index.numeric_map("country")
    country = countries.get(owner)
    if not country:
        return result()
    owned = owned_fleet_ids(country)
    templates = _fleet_templates(index, owner)
    templates_by_fleet = {item["fleet_id"]: item for item in templates.values()
                          if item.get("fleet_id") is not None}
    shipyards = []
    if action == "upgrade_fleet":
        for starbase_index in sorted(index.starbases()):
            shipyard = _shipyard_starbase(index, owner, starbase_index)
            if shipyard:
                shipyards.append(shipyard)
    from iag.stellaris.state.expansion_order_facts import fleet_unavailable
    for fleet_id in sorted(owned):
        fleet_block = _owned_fleet(index, owner, fleet_id)
        if fleet_block is None or fleet_unavailable(index, fleet_block):
            continue
        ship_ids = integer_values(fleet_block, "ships")
        if not ship_ids:
            continue
        ship_class = _ship_class(fleet_block)
        if ship_class == "shipclass_starbase":
            continue
        orders = _fleet_orders(fleet_block)
        if any(row["token"] in MAINTENANCE_ORDER_TOKENS for row in orders):
            continue  # A duplicate maintenance order is never a candidate.
        movement = movement_profile(fleet_block)
        if action == "upgrade_fleet":
            implementations = []
            for ship_id in ship_ids:
                implementation = optional_section(ships.get(ship_id) or "", "ship_design_implementation")
                upgrade = integer_scalar(implementation, "upgrade")
                if upgrade not in (None, INVALID_OBJECT_ID):
                    implementations.append({"ship": ship_id, "upgrade_design": int(upgrade)})
            if not implementations:
                continue  # No saved design upgrade target: never invented.
            for shipyard in shipyards:
                candidate_target = {"fleet_id": int(fleet_id),
                                    "shipyard_starbase_id": int(shipyard["starbase_index"])}
                if wanted is not None and candidate_target != wanted:
                    continue
                proof = {
                    "ship_class": ship_class,
                    "upgradeable_ships": implementations,
                    "shipyard_build_queue_id": shipyard["shipyard_build_queue_id"],
                    "shipyard_system_id": shipyard["system_id"],
                    "eligibility": "owned_save_target_requires_current_native_validation",
                }
                if emit(candidate_target, proof):
                    return result(True)
        elif action == "repair_fleet":
            candidate_target = {"fleet_id": int(fleet_id)}
            if wanted is not None and candidate_target != wanted:
                continue
            summary = ship_durability_summary(ship_ids, ships)
            if wanted is None and not durability_requires_repair(summary):
                continue  # Discovery favors damaged fleets; explicit orders use Native eligibility.
            proof = {
                "ship_class": ship_class,
                "damaged_layers": [layer for layer in DURABILITY_LAYERS
                                   if (summary.get(layer, {}).get("sample_count") or 0) > 0
                                   and summary[layer].get("mean_percent") is not None
                                   and float(summary[layer]["mean_percent"]) < 100.0],
                "eligibility": "owned_save_target_requires_current_native_validation",
            }
            if emit(candidate_target, proof):
                return result(True)
        elif action == "return_fleet_to_base":
            candidate_target = {"fleet_id": int(fleet_id)}
            if wanted is not None and candidate_target != wanted:
                continue
            template = templates_by_fleet.get(fleet_id)
            home = _home_base(template)
            current_system = movement.get("current_system_id")
            if home is None:
                # Template-less fleets: the real player-click reference proves
                # the engine still executes Return Home (it picks the nearest
                # allied starbase when no home is recorded), so the fleet stays
                # a candidate without any fabricated destination. The at-home
                # exclusion is unverifiable here and final feasibility remains
                # with current native IsValid.
                proof = {
                    "ship_class": ship_class,
                    "home_starbase_index": None,
                    "home_system_id": None,
                    "current_system_id": current_system,
                    "home_base_source": "unresolved_no_save_backed_home_base",
                    "eligibility": "owned_save_target_requires_current_native_validation",
                }
            else:
                identity = index.starbase_identities().get(home) or {}
                home_system = identity.get("system_id")
                if home_system is None:
                    continue
                if current_system is None or movement.get("orbit_starbase_index") == home:
                    continue  # Being in the home system is not being docked at home.
                proof = {
                    "ship_class": ship_class,
                    "home_starbase_index": home,
                    "home_system_id": home_system,
                    "current_system_id": current_system,
                    "home_base_source": "fleet_template.home_base.orbitable.starbase",
                    "eligibility": "owned_save_target_requires_current_native_validation",
                }
            if emit(candidate_target, proof):
                return result(True)
    return result()


def bindings(action, target, owner, index, catalog=None):
    """Native probe bindings for the recovered fleet maintenance commands.

    ``fleet_upgrade_design_command``: country (CCountry), fleet (CFleet),
    construction_queue (CConstructionQueue — the starbase's shipyard queue),
    queue / queue_to_front bools. ``reinforce_fleet_command``: country and
    fleet_template (CFleetTemplate). Repair and return use the complete engine
    order factory owned by CQueueFleetOrderCommand (R-13). The current runtime
    catalog supplies the ordinary click's queue mode.
    """
    validated = validate_fleet_target(action, target)
    if "fleet_id" in validated:
        from iag.stellaris.state.expansion_order_facts import fleet_unavailable
        fleet = _owned_fleet(index, owner, validated["fleet_id"])
        if fleet and fleet_unavailable(index, fleet):
            raise ValueError("Fleet disabled by event")
    if action == "upgrade_fleet":
        fleet_id = int(validated["fleet_id"])
        if _owned_fleet(index, owner, fleet_id) is None:
            raise ValueError("Fleet is absent from the owned fleets")
        shipyard = _shipyard_starbase(index, owner, int(validated["shipyard_starbase_id"]))
        if shipyard is None:
            raise ValueError("Shipyard starbase is absent from the owned verified shipyards")
        # Field names follow the recovered SDK layout exactly; the shared
        # product_hooks:native_bindings helper repurposes "queue" as a
        # CConstructionQueue ref, so these rows are constructed directly.
        return (
            NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
            NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet", value=fleet_id),
            NativeProbeBinding(field="construction_queue", storage_kind="ref", reference_type="CConstructionQueue",
                               value=shipyard["shipyard_build_queue_id"]),
            NativeProbeBinding(field="queue", storage_kind="bool", reference_type="", value=0),
            NativeProbeBinding(field="queue_to_front", storage_kind="bool", reference_type="", value=0),
        )
    if action == "reinforce_selected_fleet":
        template_id = int(validated["fleet_template_id"])
        if template_id not in _fleet_templates(index, owner):
            raise ValueError("Fleet template is absent from the owned fleet templates")
        return (
            NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
            NativeProbeBinding(field="fleet_template", storage_kind="ref", reference_type="CFleetTemplate",
                               value=template_id),
        )
    if action in {"repair_fleet", "return_fleet_to_base"}:
        fleet_id = int(validated["fleet_id"])
        if _owned_fleet(index, owner, fleet_id) is None:
            raise ValueError("Fleet is absent from the owned fleets")
        operation = "repair" if action == "repair_fleet" else "return"
        queue = getattr(catalog, "player_order_queue_defaults", {}).get(operation)
        if type(queue) is not int:
            raise ValueError("Click queue mode is absent from the exact-build runtime catalog")
        return (
            NativeProbeBinding(field="queue", storage_kind="i32", reference_type="", value=queue),
            NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
            NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet", value=fleet_id),
            NativeProbeBinding(field="fleet_order", storage_kind="fleet_order_producer", reference_type="", value=0, text_value=operation),
        )
    raise ValueError("Unsupported player fleet action: " + action)


def basis(action, target, owner, saved, **proof):
    return {"before": measure(action, target, owner, saved.snapshot.index)}


def _new_orders(before, after):
    """Orders in the after state whose order_id was absent from the baseline."""
    before_ids = {row["order_id"] for row in before["orders"] if row["order_id"] is not None}
    return [row for row in after["orders"]
            if row["order_id"] is not None and row["order_id"] not in before_ids]


def _upgrade_transition(target, before, after):
    """Exact ship/design/starbase correspondence; nothing loose confirms.

    Order-recorded requires either a NEW upgrade order whose orbitable is the
    requested starbase and whose per-ship status rows all reference baseline
    member ships with their baseline pending upgrade design, or new shipyard
    queue items whose ship/design/starbase match the baseline exactly.
    """
    starbase_index = (before.get("shipyard") or {}).get("starbase_index")
    baseline_rows = {row["ship"]: row for row in before["ship_implementations"]}
    new_orders = [row for row in _new_orders(before, after)
                  if row["token"] == "upgrade_design_at_orbitable_fleet_order"]
    preexisting = {item["item_id"] for item in (before.get("upgrade_queue_items") or [])}
    new_items = [item for item in (after.get("upgrade_queue_items") or [])
                 if item["item_id"] not in preexisting]
    for order in new_orders:
        if starbase_index is None or integer_scalar(optional_section(order["content"], "orbitable"), "starbase") != starbase_index:
            continue
        status_rows = anonymous_sections(optional_section(order["content"], "status"))
        if not status_rows:
            continue
        exact = all(
            integer_scalar(row, "ship") in baseline_rows
            and integer_scalar(optional_section(row, "upgrade_implementation"), "design")
            == baseline_rows[integer_scalar(row, "ship")]["upgrade"]
            for row in status_rows
        )
        if exact:
            return True, "order_recorded", {"new_order_id": order["order_id"], "new_queue_items": new_items}
    exact_items = [
        item for item in new_items
        if item.get("ship") in baseline_rows
        and item.get("ship_design") == baseline_rows[item["ship"]]["upgrade"]
        and item.get("starbase") == starbase_index
    ]
    if exact_items:
        return True, "order_recorded", {"new_order_id": None, "new_queue_items": exact_items}
    # Completion: every baseline upgradeable member ship must still exist and
    # now implement its baseline pending design. Missing ships never pass.
    after_rows = {row["ship"]: row for row in after["ship_implementations"]}
    upgraded, remaining, missing = 0, 0, 0
    for ship_id, row in baseline_rows.items():
        pending = row["upgrade"]
        if pending in (None, INVALID_OBJECT_ID):
            continue
        now = after_rows.get(ship_id)
        if now is None:
            missing += 1
        elif now["design"] == pending and row["design"] != pending:
            upgraded += 1
        elif now["design"] != pending:
            remaining += 1
    if upgraded and not remaining and not missing:
        return True, "upgrade_completed", {"upgraded_ship_count": upgraded}
    if upgraded or missing:
        return None, "upgrade_partial", {
            "upgraded_ship_count": upgraded, "remaining_ship_count": remaining, "missing_ship_count": missing}
    return None, None, {"new_queue_items": new_items}


def _repair_transition(target, before, after):
    """Per-ship hull/armor evidence; aggregate means never confirm.

    Completion requires every baseline damaged member ship to still exist in
    the fleet with fully restored hull AND armor. Shield-only changes never
    prove a repair because shields recharge on their own. The recorded-order
    token is ``repair_fleet_order``, proven by the real r730 player-click
    reference pair (fleet 3, current order, order_id 62): it is distinct from
    ``return_fleet_order`` and carries no destination field because the engine
    itself chooses the nearest friendly starbase.
    """
    new_orders = [row for row in _new_orders(before, after) if row["token"] == "repair_fleet_order"]
    def damaged_ships(per_ship):
        return {ship_id for ship_id, row in per_ship.items()
                if (row.get("hull_ratio") is not None and row["hull_ratio"] < 1.0)
                or (row.get("armor_ratio") is not None and row["armor_ratio"] < 1.0)}
    before_damaged = damaged_ships(before.get("per_ship_durability") or {})
    after_ships = after.get("per_ship_durability") or {}
    if new_orders:
        return True, "order_recorded", {
            "new_order_ids": [row["order_id"] for row in new_orders]}
    if before_damaged:
        missing = sorted(before_damaged - set(after_ships))
        unrestored = sorted(
            ship_id for ship_id in before_damaged if ship_id in after_ships
            and any(before["per_ship_durability"][ship_id].get(layer) is not None
                    and (after_ships[ship_id].get(layer) is None or after_ships[ship_id][layer] < 1.0)
                    for layer in ("hull_ratio","armor_ratio"))
        )
        if not missing and not unrestored:
            return True, "repair_completed", {"repaired_ship_ids": sorted(before_damaged)}
        return None, None, {"missing_baseline_damaged_ships": missing, "unrestored_ship_ids": unrestored}
    return None, None, {}


def _reinforce_transition(target, before, after):
    """Completion requires unchanged template targets and matching-design growth.

    A player lowering the desired count is not a reinforcement, so the target
    counts of the after state must equal the baseline exactly. Order-recorded
    requires new ``construction_queue_items`` handles whose construction item
    records attribute exactly: paid by the executing owner inside the owner's
    own ship queue, referencing this exact fleet template, implementing one of
    the template's targeted design rows, and repeated in that row's ``items``
    list. Design metadata inside ``all_queued`` never counts as a handle, and
    colliding item numbers of foreign countries or foreign queues never
    confirm.

    Completion additionally requires the reinforcement queue count for this
    template to have decreased: ships that merely join the fleet while every
    ordered reinforcement item is still queued or in progress are manual-merge
    growth, not consumed reinforcement orders, and never complete the effect.
    """
    before_targets = {row["design_id"]: row["target_count"] for row in before["composition"]}
    after_targets = {row["design_id"]: row["target_count"] for row in after["composition"]}
    if before_targets != after_targets:
        return None, None, {"template_targets_changed": True}
    before_handles = set(before["queued_item_handles"])
    after_rows = {row["handle"]: row for row in after.get("queued_items") or []}
    new_handles = sorted(handle for handle in set(after["queued_item_handles"]) - before_handles)
    verified_new = [handle for handle in new_handles if after_rows.get(handle, {}).get("attributed")]
    if verified_new and len(verified_new) == len(new_handles):
        return True, "order_recorded", {"new_queued_item_handles": verified_new}
    queue_consumed = len(after["queued_item_handles"]) < len(before["queued_item_handles"])
    added_by_design = {}
    for row in after["composition"]:
        baseline = next((item for item in before["composition"] if item["design_id"] == row["design_id"]), None)
        before_count = baseline["current_count"] if baseline else 0
        if row["current_count"] > before_count:
            added_by_design[row["design_id"]] = row["current_count"] - before_count
    deficit_before = before["deficit"]
    deficit_after = after["deficit"]
    filled = sum(
        min(row["missing_count"], added_by_design.get(row["design_id"], 0))
        for row in before["composition"] if row["missing_count"] > 0
    )
    if deficit_before > 0 and deficit_after == 0 and filled >= deficit_before and queue_consumed:
        return True, "reinforcement_completed", {"deficit_before": deficit_before, "matching_ships_added": filled}
    if 0 < deficit_after < deficit_before and filled > 0 and queue_consumed:
        return None, "reinforcement_partial", {
            "deficit_before": deficit_before, "deficit_after": deficit_after, "matching_ships_added": filled}
    return None, None, {"unverified_new_queued_item_handles": sorted(set(new_handles) - set(verified_new))}


def _return_transition(target, before, after):
    """Completion requires owned home base and an actual change from non-home.

    A fleet already orbiting its home base in the baseline never confirms a
    return, and the home starbase must still resolve to the executing owner in
    the after state.
    """
    new_orders = [row for row in _new_orders(before, after) if row["token"] == "return_fleet_order"]
    if new_orders:
        return True, "order_recorded", {"new_order_ids": [row["order_id"] for row in new_orders]}
    home = before.get("home_starbase_index")
    orbit = after["movement"].get("orbit_starbase_index")
    had_pending = any(row["token"] == "return_fleet_order" for row in before["orders"])
    was_away = before["movement"].get("orbit_starbase_index") != home
    if (home is not None and orbit == home and not had_pending and was_away
            and after.get("home_owner_id") is not None
            and after.get("home_owner_id") == before.get("home_owner_id")):
        return True, "return_completed", {"orbit_starbase_index": orbit}
    return None, None, {}


TRANSITIONS = {
    "upgrade_fleet": _upgrade_transition,
    "repair_fleet": _repair_transition,
    "reinforce_selected_fleet": _reinforce_transition,
    "return_fleet_to_base": _return_transition,
}


def read_effect(action, target, owner, save, posted):
    """effect_reader hook: distinguish recorded orders from completed effects."""
    validated = validate_fleet_target(action, target)
    before = (posted.get("department_effect_basis") or {}).get("before")
    after = measure(action, validated, owner, save.get("index") or WorldStateIndex(save["gamestate"])) if before is not None else None
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verdict, stage, detail = None, None, {}
    if before is not None and after is not None and post_date and save_date and save_date >= post_date:
        verdict, stage, detail = TRANSITIONS[action](validated, before, after)
        # A later date alone cannot distinguish consumed/completed orders from cancellation.
        # Preserve the transition's explicit three-valued result.
    reason = {True: "department_effect_observed", False: "later_save_refutes_department_effect",
              None: "department_effect_remains_unconfirmed"}[verdict]
    evidence = _evidence(save, posted, validated, {"before": before, "after": after, **detail}, verdict, reason)
    if stage:
        evidence["effect_stage"] = stage
    return evidence
