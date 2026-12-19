"""Link an observed queue departure to a newly observed owned ship."""
from collections import defaultdict
from dataclasses import dataclass

from .department_action_facts import owned_queue_items
from .fleet_profiles import describe_ship_order, integer_scalar, optional_section


@dataclass(frozen=True)
class ShipyardHistory:
    date: str
    orders: dict
    hulls: frozenset[int]
    departures: tuple


def observe_shipyards(index, owner, date, hulls, previous=None):
    if previous and previous.date > date:
        previous = None
    orders = {}
    observed = set()
    for queue_id, raw in index.construction_queues().items():
        if not raw or "ships" not in raw or integer_scalar(raw, "owner") != owner:
            continue
        items = owned_queue_items(index, owner, queue_id)
        if items is None:
            continue
        observed.add(queue_id)
        for item in items:
            if item["kind"] not in ("ship", "colony_ship", "ship_reinforcement"):
                continue
            describe_ship_order(item, index.optional_numeric_map("ship_design"))
            orders[item["item_id"]] = item
    hulls = frozenset(hulls)
    if not previous:
        return ShipyardHistory(date, orders, hulls, ())

    departures = defaultdict(list)
    for item_id, item in previous.orders.items():
        if item["queue_id"] in observed and item_id not in orders:
            departures[item["design_id"]].append(item)
    if not departures:
        return ShipyardHistory(date, orders, hulls, previous.departures)

    arrivals = defaultdict(list)
    ships = index.optional_numeric_map("ships")
    for ship_id in sorted(hulls - previous.hulls):
        ship = ships.get(ship_id)
        if not ship:
            continue
        design = integer_scalar(optional_section(ship, "ship_design_implementation"), "design")
        fleet = integer_scalar(ship, "fleet")
        if design is not None and fleet not in (None, 0xFFFFFFFF):
            arrivals[design].append({"ship_id": ship_id, "fleet_id": fleet})
    recent = []
    for design, items in departures.items():
        matches = arrivals[design]
        for item in items:
            row = {k: item[k] for k in ("queue_id", "item_id", "kind", "design_id", "ship_size",
                                         "fleet_template_id", "destination_starbase_object") if k in item}
            row.update(last_queued_on=previous.date, observed_on=date, stage="left_queue")
            if len(items) == len(matches) == 1:
                row.update(matches[0], stage="launch_observed", basis="unique_new_owned_ship_of_design")
            elif matches:
                row.update(stage="ambiguous", new_ship_ids=[x["ship_id"] for x in matches])
            recent.append(row)
    return ShipyardHistory(date, orders, hulls, (tuple(recent) + previous.departures)[:64])
