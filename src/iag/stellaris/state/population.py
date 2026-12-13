"""Population derived from a colony's saved population-group references."""
from collections.abc import Mapping
import re

from iag.stellaris.game_knowledge import parse_clausewitz


def group_population(colony_id: int, colony: str, groups: Mapping[int, str | None]) -> int | None:
    """Return a complete sapient headcount in saved pop units, or no fact."""
    counts = population_by_category(colony_id, colony, groups)
    return sum(size for category, size in counts.items() if category != "pre_sapients") if counts is not None else None


def population_by_category(colony_id: int, colony: str, groups: Mapping[int, str | None]) -> dict[str, int] | None:
    """Count saved group sizes by category after verifying membership and coverage."""
    refs = dict(parse_clausewitz(colony)).get("pop_groups")
    if not isinstance(refs, list):
        return None
    seen = set()
    counts: dict[str, int] = {}
    for key, ref in refs:
        if key != "__value__" or not re.fullmatch(r"[0-9]+", str(ref)):
            return None
        group_id = int(ref)
        group_block = groups.get(group_id)
        if group_id in seen or not group_block:
            return None
        seen.add(group_id)
        group = dict(parse_clausewitz(group_block))
        if group.get("planet") != str(colony_id):
            return None
        size = group.get("size")
        if not re.fullmatch(r"[0-9]+", str(size)):
            return None
        if group.get("killed") == "yes" or int(size) == 0:
            continue
        group_key = group.get("key")
        category = dict(group_key).get("category") if isinstance(group_key, list) else None
        if not isinstance(category, str):
            return None
        counts[category] = counts.get(category, 0) + int(size)
    return counts

