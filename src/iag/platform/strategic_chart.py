"""The exploration layer of the galaxy, scoped to a single saved country."""

from iag.stellaris.state.fleet_profiles import float_scalar, hyperlane_neighbors, integer_values, optional_section
from iag.stellaris.state.saved_names import saved_object_name


def charted_geometry(index, country_id, observed_systems, observed_lanes, *, display_name=None):
    country = index.numeric_map("country").get(country_id) or ""
    charted = set(integer_values(optional_section(country, "terra_incognita"), "systems"))
    visited = set(integer_values(country, "visited_objects"))
    raw = index.optional_numeric_map("galactic_object")
    systems = {item["id"]: item for item in observed_systems}
    for system_id in sorted(charted - systems.keys()):
        block = raw.get(system_id) or ""
        coordinate = optional_section(block, "coordinate")
        x, y = float_scalar(coordinate, "x"), float_scalar(coordinate, "y")
        if x is not None and y is not None:
            system = {"id": system_id, "x": x, "y": y, "charted_only": True}
            if display_name and system_id in visited and (tree := saved_object_name(block)):
                system["name"] = display_name(tree)
            systems[system_id] = system
    lanes = set(observed_lanes)
    for system_id in charted & systems.keys():
        lanes.update(tuple(sorted((system_id, other)))
                     for other in hyperlane_neighbors(raw.get(system_id) or "") if other in systems and other != system_id)
    xs, ys = [row["x"] for row in systems.values()], [row["y"] for row in systems.values()]
    return {"systems": list(systems.values()), "hyperlanes": [list(pair) for pair in sorted(lanes)],
            "bounds": {"min_x": min(xs, default=0), "max_x": max(xs, default=0),
                       "min_y": min(ys, default=0), "max_y": max(ys, default=0)}}
