"""Settle pending native requests from a save written after their Post.

Windows has no command capture, so its native receipts stay pending after Post.
A save the game writes afterwards is the evidence instead: each action type has
an effect reader that compares the save with the request's target. Linux's
capture-based confirmation is unchanged.
"""
from __future__ import annotations

import hashlib
import io
import zipfile
from functools import partial
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.construction_queues import construction_queue_context_from_index
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.fleet_profiles import extract_fleet_profiles
from iag.stellaris.state.research_profiles import extract_research_profile
from .department_actions import DEPARTMENT_ACTIONS
from .department_save_effects import read_department_effect
from .product_actions import PRODUCT_ACTIONS
from .expansion_contracts import EXPANSION_ACTIONS


def read_save(path: Path) -> dict[str, Any]:
    mtime = path.stat().st_mtime_ns
    raw = path.read_bytes()
    if path.stat().st_mtime_ns != mtime:
        raise RuntimeError("Save changed during receipt verification")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        meta = archive.read("meta").decode("utf-8", "replace")
        gamestate = archive.read("gamestate").decode("utf-8", "replace")
    date = next((line.split("=", 1)[1].strip().strip('"') for line in meta.splitlines()
                 if line.strip().startswith("date=")), None)
    return {"path": path, "name": path.name, "sha256": hashlib.sha256(raw).hexdigest(),
            "mtime": mtime / 1_000_000_000, "date": date, "gamestate": gamestate}


def baseline_date_matches(proof, posted, owner):
    """Live observation and validation can straddle a game tick."""
    before = game_date_parts(proof.get("before_game_date"))
    sent = game_date_parts(posted.get("game_date"))
    if not before or not sent:
        return False
    if before == sent:
        return True
    native = (posted.get("native_reply") or {}).get("payload") or {}
    return (before < sent and posted.get("observation_source") == "running_game"
            and posted.get("submitted") is True and posted.get("correlated_post") is True
            and bool(proof.get("snapshot_id")) and native.get("country_id") == owner
            and native.get("status") == "post_invoked" and native.get("post_invoked") is True
            and native.get("ownership_transferred") is True and native.get("native_is_valid") is True
            and native.get("game_date_before") is not None
            and native["game_date_before"] == native.get("game_date_after"))


def _evidence(save: Mapping, posted: Mapping, expected: dict, observed: dict, verified: bool | None,
              reason: str) -> dict[str, Any]:
    return {"source": "save", "save_name": save["name"], "save_sha256": save["sha256"],
            "save_date": save["date"], "posted_game_date": posted["game_date"],
            "expected": expected, "observed": observed, "verified": verified, "reason": reason}


def research_effect(target: Mapping, country_id: int, save: Mapping, posted: Mapping) -> dict[str, Any]:
    """The area's saved queue holds the chosen technology."""
    area, technology = target["area"], target["technology_id"]
    expected = {"area": area, "technology_id": technology}
    profile = extract_research_profile(save["gamestate"], country_id, state_index=save.get("index"))
    slot = profile["fields"][area]
    current = (slot.get("current") or {}).get("technology_id")
    queue = [item.get("technology_id") for item in slot.get("queue") or []]
    observed = {"area": area, "current_technology_id": current, "queue": queue,
                "queue_observation": slot.get("queue_observation")}
    if technology == current or technology in queue:
        return _evidence(save, posted, expected, observed, True, "chosen_technology_in_saved_queue")
    if technology in profile.get("known_technologies", ()):
        observed["known_level"] = profile["known_technology_levels"][technology]
        level = posted.get("known_level_before")
        if level is not None and observed["known_level"] > level:
            observed["previous_level"] = level
            return _evidence(save, posted, expected, observed, True, "chosen_technology_level_increased")
        return _evidence(save, posted, expected, observed, None, "already_researched_before_queue_readback")
    if game_date_parts(save["date"]) > game_date_parts(posted["game_date"]):
        return _evidence(save, posted, expected, observed, False, "saved_queue_lacks_chosen_technology")
    # Same game day as the Post: the command may not have executed before this save.
    return _evidence(save, posted, expected, observed, None, "save_same_day_without_effect")


def move_fleet_effect(target: Mapping, country_id: int, save: Mapping, posted: Mapping) -> dict[str, Any]:
    """The fleet's saved movement targets the destination, or it is already there."""
    fleet_id, destination = int(target["fleet_id"]), int(target["destination_system_id"])
    expected = {"fleet_id": fleet_id, "destination_system_id": destination}
    fleets = extract_fleet_profiles(save["gamestate"], country_id, state_index=save.get("index"))["fleets"]
    fleet = next((item for item in fleets if item.get("fleet_id") == fleet_id), None)
    if fleet is None:
        return _evidence(save, posted, expected, {"fleet_id": fleet_id, "owned_fleet_in_save": False}, False,
                         "fleet_not_owned_in_save")
    movement = fleet.get("movement") or {}
    observed = {"fleet_id": fleet_id, "state": movement.get("state"),
                "current_system_id": movement.get("current_system_id"),
                "target_system_id": movement.get("target_system_id")}
    if destination in (observed["target_system_id"], observed["current_system_id"]):
        return _evidence(save, posted, expected, observed, True, "fleet_moving_to_or_at_destination")
    if game_date_parts(save["date"]) > game_date_parts(posted["game_date"]):
        return _evidence(save, posted, expected, observed, False, "saved_fleet_not_bound_for_destination")
    return _evidence(save, posted, expected, observed, None, "save_same_day_without_effect")


def _live_construction_effect(target, country_id, save, posted, basis):
    from iag.stellaris.state.department_action_facts import owned_queue_items
    from iag.stellaris.state.planet_profiles import extract_profiles

    colony, zone, building = (target[field] for field in ("colony_id", "zone_id", "building_id"))
    if (basis["colony_id"], basis["zone_id"]) != (colony, zone):
        return _evidence(save, posted, dict(target), {}, None, "construction_baseline_target_mismatch")
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    items = owned_queue_items(index, country_id, basis["queue_id"]) or ()
    pre_queue = set(basis["queued_item_ids"])
    new_items = [item["item_id"] for item in items
                 if item["item_id"] not in pre_queue and item["kind"] == "building"
                 and (item["colony_id"], item["zone_id"], item["building_id"]) == (colony, zone, building)]
    observed = {"queue_id": basis["queue_id"], "construction_baseline": basis, "new_queue_item_ids": new_items}
    if new_items:
        return _evidence(save, posted, dict(target), observed, True, "building_added_to_saved_queue")
    from .live_world_reader import LiveWorldStateIndex
    if isinstance(index, LiveWorldStateIndex):
        # A queue witness contains no fresh district/building tree.
        return _evidence(save, posted, dict(target), observed, None, "awaiting_construction_save")
    pre_buildings = set(basis["existing_building_ids"])
    planets = extract_profiles(save["gamestate"], country_id, state_index=index)["planets"]
    new_buildings = [row["object_id"] for planet in planets if planet["colony_id"] == colony
                     for district in planet["districts"] for slot in district["zones"] if slot["zone_id"] == zone
                     for row in slot["buildings"] if row["type"] == building and row["object_id"] not in pre_buildings]
    observed["new_building_ids"] = new_buildings
    return _evidence(save, posted, dict(target), observed, True if new_buildings else None,
                     "building_completed_in_saved_zone" if new_buildings else "save_without_new_construction_effect")


def build_building_effect(target: Mapping, country_id: int, save: Mapping, posted: Mapping) -> dict[str, Any]:
    """The colony's saved construction queue holds one more of the chosen building.

    ``posted["baseline_queued"]`` is that count before the Post (default 0). A save
    without the extra item cannot refute the order: it may already be built.
    """
    if basis := posted.get("construction_baseline"):
        return _live_construction_effect(target, country_id, save, posted, basis)
    colony, building = int(target["colony_id"]), str(target["building_id"])
    expected = {"colony_id": colony, "building_id": building}
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    queued = construction_queue_context_from_index(index, country_id).get(colony, {})
    count = int((queued.get("queued_by_building") or {}).get(building, 0))
    baseline = posted.get("baseline_queued", 0)
    if baseline is None:
        return _evidence(save, posted, expected, {"queued_of_building": count}, None,
                         "no_synchronized_pre_post_queue")
    observed = {"colony_id": colony, "queued_items": queued.get("queued_items", 0),
                "queued_of_building": count, "baseline_queued": baseline}
    if count > baseline:
        return _evidence(save, posted, expected, observed, True, "building_added_to_saved_queue")
    return _evidence(save, posted, expected, observed, None, "saved_queue_without_new_item")


EFFECT_READERS: dict[str, Callable[[Mapping, int, Mapping, Mapping], dict[str, Any]]] = {
    "start_research": research_effect,
    "move_fleet": move_fleet_effect,
    "build_building": build_building_effect,
    **{action: partial(read_department_effect, action) for action in DEPARTMENT_ACTIONS},
    **{action: entry.read_effect for action, entry in PRODUCT_ACTIONS.items()},
}


def reconcile_observed_save(store, save_path: Path, ledger_path: Path, *, expected_sha256=None, observed=None, eligible=None) -> list:
    """Settle the store's pending requests from a save the platform just observed.

    A request is considered only once its dispatch-time Broker result exists and
    the save was written after it. Read the live campaign date captured before
    Post. For older receipts without it, keep the first suitable date in the
    ledger so the first save cannot refute the command. Final rows stay final.
    """
    import json

    pending = store.pending()
    if eligible is not None:
        pending = [row for row in pending if eligible(row["request_id"])]
    if not pending:
        return []
    save = observed() if observed else read_save(Path(save_path))
    if not game_date_parts(save["date"]) or (expected_sha256 is not None and save["sha256"] != expected_sha256):
        return []
    mtime, date = save["mtime"], save["date"]
    ledger = Path(ledger_path)
    seen = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else {}
    posted = {}
    for row in pending:
        created = store.broker_created_unix(row["request_id"])
        if created is None or mtime <= created:
            continue
        receipt = (row["result"] or {}).get("evidence", {}).get("execution_receipt") or {}
        post_date = receipt.get("posted_save_game_date")
        info = {"game_date": post_date if game_date_parts(post_date) else seen.setdefault(row["request_id"], date),
                "unix": created}
        if "known_level_before" in receipt:
            info["known_level_before"] = receipt["known_level_before"]
        if "baseline_queued" in receipt:
            info["baseline_queued"] = receipt["baseline_queued"]
        elif expected_sha256 is not None:
            info["baseline_queued"] = None
        if "department_effect_basis" in receipt:
            info["department_effect_basis"] = receipt["department_effect_basis"]
        if "construction_baseline" in receipt:
            info["construction_baseline"] = receipt["construction_baseline"]
        for field in ("native_post", "submitted", "correlated_post", "observation_source", "native_reply"):
            info[field] = receipt.get(field)
        from .save_consumption import first_automatic_save
        first = first_automatic_save(save, created)
        first_key = "first_automatic_save/" + row["request_id"]
        if first:
            seen.setdefault(first_key, first)
        info["first_automatic_save_sha256"] = seen.get(first_key)
        posted[row["request_id"]] = info
    ledger.write_text(json.dumps(seen, indent=1, sort_keys=True), encoding="utf-8")
    return _reconcile(store, save, posted, pending)


def reconcile_pending_with_save(store, save_path: Path, posted: Mapping[str, Mapping]) -> list:
    """Settle each pending request listed in ``posted`` from one save.

    ``posted[request_id]`` = ``{"game_date": "YYYY.MM.DD", "unix": <time of Post>}``.
    The caller supplies a save of the same campaign; a save not written after the
    Post never settles anything.
    """
    return _reconcile(store, read_save(save_path), posted)


def _reconcile(store, save, posted, rows=None):
    responses = []
    for pending in store.pending() if rows is None else rows:
        request_id = pending["request_id"]
        if request_id not in posted:
            continue
        candidate = store.get(pending["candidate_id"])
        action = candidate.tool.action_type
        reader = EFFECT_READERS.get(action)
        if reader is None:
            continue
        info = posted[request_id]
        target = candidate.target
        if save["mtime"] <= float(info["unix"]):
            evidence = _evidence(save, info, dict(target), {}, None, "save_predates_post")
        elif not game_date_parts(save["date"]) or game_date_parts(save["date"]) < game_date_parts(info["game_date"]):
            evidence = _evidence(save, info, dict(target), {}, None, "save_before_post_game_date")
        else:
            if action in {"colonize_with_existing_ship", "vote_on_diplomatic_action", "propose_diplomatic_action"} or action in EXPANSION_ACTIONS:
                previous = (pending.get("result") or {}).get("evidence", {}).get("save_evidence")
                if previous:
                    info = {**info, "previous_save_effect": previous}
            evidence = reader(target, candidate.actor_country_id, save, info)
        responses.append(store.finish_from_save(request_id, candidate, evidence))
    return responses
