"""Synthetic blocker tests adapted from OGAS actions-player@ce35867.

SPDX-FileCopyrightText: 2026 Nostalgia and Imperial Auto Governor contributors
SPDX-License-Identifier: GPL-3.0-only
No historical 4.6.1 quote is asserted to be a current 4.6.2 quote.
"""
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import blocker_actions as actions


def _deposit(deposit_type, planet_id, swap=None):
    lines = [f'type="{deposit_type}"']
    if swap:
        lines.append(f'swap_type="{swap}"')
    lines.append("deposit_holder=\n{\ntype=0\nid=" + str(planet_id) + "\n}")
    return "\n".join(lines)


def _planet(colony_id, owner, queue, refs):
    refs_text = " ".join(str(ref) for ref in refs) + " "
    return f"owner={owner}\ncolony={colony_id}\nbuild_queue={queue}\ndeposits=\n{{\n{refs_text}\n}}"


def _queue(owner, planet_id, items=()):
    items_text = " ".join(str(item) for item in items)
    return f"owner={owner}\ntype=planet\nlocation={{id={planet_id}}}\nitems={{{items_text}}}"


def _clear_item(queue, payer, colony_id, deposit_id, progress=0, needed=270, energy=1000):
    return (f"queue={queue}\npaying_country={payer}\nprogress={progress}\nprogress_needed={needed}\n"
            f"resources=\n{{\nenergy={energy}\n}}\n"
            f"buildable_clear_deposit_blocker=\n{{\nplanet={colony_id}\ndeposit={deposit_id}\n}}")


class Index:
    def __init__(self, *, owner=0, queue_owner=0, payer=0, queued=False, volcano=True,
                 volcano_type="d_active_volcano", kelp=True, missing_queue=False,
                 wrong_planet_item=False):
        self.owner, self.queue_owner, self.payer = owner, queue_owner, payer
        deposits = {193: _deposit(volcano_type, 159) if volcano else _deposit("d_fertile_lands", 159),
                    380: _deposit("d_dangerous_wildlife_blocker", 285),
                    381: _deposit("d_mineral_fields", 285),
                    383: _deposit("d_toxic_kelp", 285, swap="d_green_hills")}
        if not kelp:
            deposits[383] = _deposit("d_green_hills", 285)
        if not volcano:
            deposits.pop(193)
        self.deposits = deposits
        self.volcano = volcano
        self.queued = queued
        self.missing_queue = missing_queue
        self.wrong_planet_item = wrong_planet_item

    def numeric_map(self, name):
        return {"colony": {33: "carrier={type=planet reference=159}",
                           39: "carrier={type=planet reference=285}"},
                "deposit": self.deposits}.get(name, {})

    def optional_numeric_map(self, name):
        return self.numeric_map(name)

    def planets(self):
        return {159: _planet(33, self.owner, 4112, [193] if self.volcano else []),
                285: _planet(39, self.owner, 4121, [380, 381, 383])}

    def construction_queues(self):
        if self.missing_queue:
            return {}
        return {4112: _queue(self.queue_owner, 159, [901] if self.queued else []),
                4121: _queue(self.queue_owner, 285)}

    def construction_items(self):
        if not self.queued:
            return {}
        colony, deposit = (33, 194) if self.wrong_planet_item else (33, 193)
        return {901: _clear_item(4112, self.payer, colony, deposit)}


class Node:
    def __init__(self, key, category, *, cost=None, time=None, prerequisites=(), clearable=True):
        self.key = key
        self.line = 1
        self._values = {"category": category, "time": time}
        self._cost = cost
        self._prerequisites = list(prerequisites)
        self._clearable = clearable

    def scalar(self, key):
        return self._values.get(key)

    def all(self, key):
        if key == "resources" and self._cost:
            rows = [SimpleNamespace(key=resource, value=str(amount), children=None)
                    for resource, amount in self._cost.items()]
            cost = SimpleNamespace(children=tuple(rows))
            resources = SimpleNamespace(
                children=None,
                scalar=lambda name: "deposit_blockers" if name == "category" else None,
                all=lambda name: (cost,) if name == "cost" else ())
            return (resources,)
        if key == "prerequisites" and self._prerequisites:
            entries = [SimpleNamespace(key=None, value=value) for value in self._prerequisites]
            return (SimpleNamespace(children=tuple(entries)),)
        if key == "can_be_cleared" and not self._clearable:
            block = SimpleNamespace(scalar=lambda name: "no" if name == "always" else None)
            return (block,)
        return ()

    def one(self, key):
        rows = self.all(key)
        return rows[0] if rows else None


class RulesIndex:
    def effective_roots(self, family):
        assert family == "deposits"
        source = SimpleNamespace(relative_path="common/deposits/01_blocker_deposits.txt")
        return tuple((source, node) for node in (
            Node("d_active_volcano", "deposit_cat_blockers_natural",
                 cost={"energy": 1000}, time="270", prerequisites=("tech_volcano",)),
            Node("d_dangerous_wildlife_blocker", "deposit_cat_blockers_natural",
                 cost={"energy": 500}, time="270", prerequisites=("tech_dangerous_wildlife",)),
            Node("d_toxic_kelp", "deposit_cat_blockers_natural",
                 cost={"energy": 500}, time="180", prerequisites=("tech_toxic_kelp",)),
            Node("d_mineral_fields", "deposit_cat_minerals", cost={"energy": 500}, time="180"),
            Node("d_mothballed_facilities", "deposit_cat_blockers", clearable=False),
        ))


def saved(*, same_version=True, known=("tech_volcano", "tech_toxic_kelp"), index=None):
    index = index or Index()
    return SimpleNamespace(
        same_version=same_version,
        visible={"country_id": 0, "snapshot_id": "snap", "game_date": "2212.01.01"},
        snapshot=SimpleNamespace(index=index),
        rules=SimpleNamespace(index=RulesIndex()),
        known=set(known),
    )


def volcano_target(**changes):
    return {"colony_id": 33, "deposit_id": 193, **changes}


def test_target_model_is_strict_frozen_and_bounded():
    target = actions.ClearBlockerTarget.model_validate(volcano_target())
    assert target.model_dump(mode="json") == volcano_target()
    invalid_rows = ({"colony_id": 33},
                    {"colony_id": 33, "deposit_id": 193, "extra": 1},
                    {"colony_id": 0xFFFFFFFF, "deposit_id": 0},
                    {"colony_id": 33, "deposit_id": -1},
                    {"colony_id": "33", "deposit_id": 193})
    for invalid in invalid_rows:
        with pytest.raises(Exception):
            actions.ClearBlockerTarget.model_validate(invalid)
    with pytest.raises(Exception):
        target.colony_id = 1


def test_candidates_require_known_prerequisites_and_skip_non_blockers():
    result = actions.candidates("clear_blocker", saved())
    assert result["schema"] == "saved_department_candidates.v1"
    assert result["status"] == "observed"
    keys = [(row["parameters"]["colony_id"], row["parameters"]["deposit_id"])
            for row in result["candidates"]]
    assert keys == [(33, 193), (39, 383)]
    evidence = {row["parameters"]["deposit_id"]: row["evidence"] for row in result["candidates"]}
    assert evidence[193]["blocker_type"] == "d_active_volcano"
    assert evidence[193]["price_status"] == "unknown"
    assert evidence[193]["time_status"] == "unknown"
    assert evidence[193]["monthly_resource_impact_status"] == "unknown"
    assert "base_cost" not in evidence[193] and "base_time_days" not in evidence[193]
    assert evidence[193]["prerequisites"] == ["tech_volcano"]
    assert evidence[193]["planet_id"] == 159


def test_candidates_empty_when_technology_missing():
    assert actions.candidates("clear_blocker", saved(known=()))["candidates"] == []
    result = actions.candidates("clear_blocker", saved(known=("tech_toxic_kelp",)))
    assert [row["parameters"]["deposit_id"] for row in result["candidates"]] == [383]


def test_candidates_exclude_already_queued_and_unowned():
    result = actions.candidates("clear_blocker", saved(index=Index(queued=True)))
    keys = [(row["parameters"]["colony_id"], row["parameters"]["deposit_id"])
            for row in result["candidates"]]
    assert (33, 193) not in keys
    assert (39, 383) in keys
    assert actions.candidates("clear_blocker", saved(index=Index(owner=1)))["candidates"] == []


def test_candidates_target_and_where_narrowing():
    result = actions.candidates("clear_blocker", saved(), target=volcano_target())
    assert [row["parameters"] for row in result["candidates"]] == [volcano_target()]
    result = actions.candidates("clear_blocker", saved(), where={"colony_id": 39})
    assert [row["parameters"]["colony_id"] for row in result["candidates"]] == [39]
    with pytest.raises(ValueError):
        actions.candidates("clear_blocker", saved(), where={"planet_id": 159})
    with pytest.raises(ValueError):
        actions.candidates("clear_blocker", saved(), definition_key="d_toxic_kelp")
    assert actions.candidates("clear_blocker", saved(same_version=False))["status"] == "rules_version_mismatch"


def test_measure_reads_membership_queue_and_item_fields():
    measured = actions.measure("clear_blocker", volcano_target(), 0, Index(queued=True))
    assert measured["planet_id"] == 159
    assert measured["queue"] == 4112
    assert measured["deposit_present"] is True
    assert measured["deposit_type"] == "d_active_volcano"
    assert measured["queue_items"] == [{"item_id": 901, "progress": 0.0, "progress_needed": 270.0,
                                        "resources": {"energy": 1000.0}}]
    assert measured["pending_target_items"] == [901]
    empty = actions.measure("clear_blocker", volcano_target(), 0, Index())
    assert empty["queue_items"] == [] and empty["deposit_present"] is True
    assert actions.measure("clear_blocker", volcano_target(), 0, Index(owner=1)) is None
    assert actions.measure("clear_blocker", volcano_target(), 0, Index(queue_owner=1)) is None
    assert actions.measure("clear_blocker", volcano_target(), 0, Index(missing_queue=True)) is None


def _posted(index):
    return {"game_date": "2212.01.01",
            "department_effect_basis": {"before": actions.measure("clear_blocker", volcano_target(), 0, index),
                                        "target": volcano_target(), "owner": 0,
                                        "before_game_date": "2212.01.01"}}


def _save(date="2212.02.01"):
    return {"name": "after.sav", "sha256": "test", "date": date, "gamestate": ""}


def test_order_recorded_requires_new_owned_item(monkeypatch):
    posted = _posted(Index())
    monkeypatch.setattr(actions, "BlockerSaveIndex", lambda _: Index(queued=True))
    result = actions.read_effect("clear_blocker", volcano_target(), 0, _save(), posted)
    assert result["verified"] is True
    assert result["effect_stage"] == "order_recorded"
    reposted = _posted(Index(queued=True))
    assert actions.read_effect("clear_blocker", volcano_target(), 0, _save(), reposted)["verified"] is None
    assert actions.read_effect("clear_blocker", volcano_target(), 0, _save("2211.01.01"), posted)["verified"] is None


def test_negative_items_never_confirm(monkeypatch):
    posted = _posted(Index())
    rows = (Index(queued=True, payer=1), Index(queued=True, queue_owner=1),
            Index(queued=True, wrong_planet_item=True), Index(owner=1, queued=True))
    for index in rows:
        monkeypatch.setattr(actions, "BlockerSaveIndex", lambda _, index=index: index)
        assert actions.read_effect("clear_blocker", volcano_target(), 0, _save(), posted)["verified"] is None


def test_completion_requires_planet_side_blocker_change(monkeypatch):
    posted = _posted(Index())
    monkeypatch.setattr(actions, "BlockerSaveIndex", lambda _: Index(volcano=False))
    result = actions.read_effect("clear_blocker", volcano_target(), 0, _save(), posted)
    assert result["verified"] is True
    assert result["effect_stage"] == "construction_completed"
    monkeypatch.setattr(actions, "BlockerSaveIndex", lambda _: Index())
    assert actions.read_effect("clear_blocker", volcano_target(), 0, _save(), posted)["verified"] is None
    # An order appearing while the blocker vanished records the order but
    # cannot count as its completion in the same comparison.
    monkeypatch.setattr(actions, "BlockerSaveIndex", lambda _: Index(volcano=False, queued=True))
    result = actions.read_effect("clear_blocker", volcano_target(), 0, _save(), posted)
    assert result["effect_stage"] == "order_recorded"
    # Deposit unchanged with the item merely removed is cancellation, not completion.
    monkeypatch.setattr(actions, "BlockerSaveIndex", lambda _: Index())
    reposted = _posted(Index(queued=True))
    assert actions.read_effect("clear_blocker", volcano_target(), 0, _save(), reposted)["verified"] is None
    monkeypatch.setattr(actions, "BlockerSaveIndex", lambda _: Index(volcano_type="d_green_hills"))
    result = actions.read_effect("clear_blocker", volcano_target(), 0, _save(), posted)
    assert result["verified"] is None  # An unrelated type change is not the declared clear result.
    posted["department_effect_basis"]["before"]["swap_type"]="d_green_hills"
    result = actions.read_effect("clear_blocker", volcano_target(), 0, _save(), posted)
    assert result["verified"] is True
    assert result["effect_stage"] == "construction_completed"


def test_effect_without_basis_is_unconfirmed():
    result = actions.read_effect("clear_blocker", volcano_target(), 0, _save(),
                                 {"game_date": "2212.01.01"})
    assert result["verified"] is None


def test_bindings_reject_foreign_or_absent_deposits():
    with pytest.raises(ValueError):
        actions.bindings("clear_blocker", volcano_target(), 0, Index(owner=1))
    with pytest.raises(ValueError):
        actions.bindings("clear_blocker", {"colony_id": 33, "deposit_id": 999}, 0, Index())
    with pytest.raises(ValueError):
        actions.bindings("clear_blocker", {"colony_id": 39, "deposit_id": 193}, 0, Index())





def test_changing_country_records_do_not_displace_small_objects_or_retain_old_epochs():
    def country(day):
        return f"day={day} ledger={{" + " income=1" * 1000 + "}"

    deposit = actions._parse("type=minerals")
    first = actions._parse(country(0))
    assert actions._parse(country(0)) is first
    for day in range(1, 12):
        assert actions._parse(country(day)).one("day") == str(day)
    assert actions._parse("type=minerals") is deposit
    assert actions._parse(country(0)) is not first
    assert first.one("day") == "0"
