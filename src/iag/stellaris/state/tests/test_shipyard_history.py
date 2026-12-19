from types import SimpleNamespace

from iag.stellaris.state import shipyard_history as log


def test_identical_designs_resolve_only_across_distinct_observations(monkeypatch):
    items = [dict(item_id=i, design_id=10, queue_id=3, kind="ship", progress=0) for i in (1, 2)]
    monkeypatch.setattr(log, "owned_queue_items", lambda *_: items)
    raw = "fleet=55\nship_design_implementation={ design=10 }"
    tables = {"ship_design": {}, "ships": {9: raw, 10: raw}}
    queue = {3: "type=ships\nowner=0"}
    index = SimpleNamespace(optional_numeric_map=tables.get, construction_queues=lambda: queue)
    start = log.observe_shipyards(index, 0, "2200.01.01", {8})
    items.pop(0)
    first = log.observe_shipyards(index, 0, "2200.01.02", {8, 9}, start)
    items.clear()
    second = log.observe_shipyards(index, 0, "2200.01.03", {8, 9, 10}, first)
    assert [(x["item_id"], x["ship_id"]) for x in second.departures] == [(2, 10), (1, 9)]
    skipped = log.observe_shipyards(index, 0, "2200.01.03", {8, 9, 10}, start)
    assert all(x["stage"] == "ambiguous" and "ship_id" not in x for x in skipped.departures)
    assert not log.observe_shipyards(index, 0, "2200.01.01", {8}, second).departures
    queue.clear()
    assert not log.observe_shipyards(index, 0, "2200.01.02", {8, 9}, start).departures
