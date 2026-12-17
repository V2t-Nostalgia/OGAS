"""Per-colony construction queue facts from a synchronized save (read-only).

Source is the save's ``construction.item_mgr`` items paid by the country; an item's
``buildable_planet_building.planet`` is the colony id (4.5.4). Only counts are reported:
the save holds no reliable start date for queued items, so none is estimated.
"""

from __future__ import annotations

import re
import zipfile
from collections import Counter
from pathlib import Path

from iag.stellaris.state.extract_game_state import construction_item_profile
from iag.stellaris.state.planet_profiles import scalar
from iag.stellaris.state.state_index import WorldStateIndex


def construction_queue_context_from_index(index: WorldStateIndex, country_id: int) -> dict[int, dict]:
    """Return ordinary building counts from any WorldStateIndex (live or save)."""
    colonies: dict[int, Counter] = {}
    for item_id, block in index.construction_items().items():
        if not block or scalar(block, "paying_country") != country_id:
            continue
        item = construction_item_profile(item_id, block, state_index=index)
        if item["kind"] != "building":
            continue
        colony, building = item["colony_id"], item["building_id"]
        if colony is None or building is None:
            raise ValueError("Queued building item lacks its building or colony")
        colonies.setdefault(colony, Counter())[building] += 1
    return {colony: {"queued_items": sum(counts.values()), "queued_by_building": dict(counts)}
            for colony, counts in colonies.items()}


def construction_queue_context(gamestate: str, country_id: int) -> dict[int, dict]:
    """Return ordinary building counts from the shared construction item projection."""
    index = WorldStateIndex(gamestate)
    index.section("construction")
    return construction_queue_context_from_index(index, country_id)


def live_construction_queue_context(
    index: WorldStateIndex, country_id: int, *, game_date: str | None = None
) -> dict:
    return {
        "source": "running_game_construction_item_mgr",
        "save_path": None,
        "observed_game_date": game_date,
        "colonies": construction_queue_context_from_index(index, country_id),
    }


def save_construction_queue_context(save: str | Path, country_id: int) -> dict:
    with zipfile.ZipFile(save) as archive:
        gamestate = archive.read("gamestate").decode("utf-8", "replace")
    date = re.search(r'(?m)^date="([^"]+)"', gamestate)
    return {"source": "synchronized_save_construction_item_mgr", "save_path": str(save),
            "observed_game_date": date.group(1) if date else None,
            "colonies": construction_queue_context(gamestate, country_id)}
