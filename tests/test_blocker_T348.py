"""T-348.6 synthetic lexical, exact-target and current-quote regression tests.

SPDX-FileCopyrightText: 2026 Nostalgia and Imperial Auto Governor contributors
SPDX-License-Identifier: GPL-3.0-only
"""
import json
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import blocker_actions as actions
from iag.stellaris.execution.action_registry import ClearBlockerTarget, builtin_action_registry
from iag.stellaris.execution.tests.test_blocker_actions import Index, Node, saved

TARGET = {"colony_id": 33, "deposit_id": 193}
DATE = "2212.01.01"


def world(*, refs="193 1930", kind="d_active_volcano", swap=None, queued=False,
          item_deposit=193, resources="energy=19.3 minerals=1930", extra="",
          deposit=True, holder=159, planet=159, colony=33, queue=4112, owner=0,
          queue_items=None):
    def block(key, contents):
        return str(key) + "={" + contents + "}"

    swap_field = '' if swap is None else f'swap_type="{swap}"'
    deposits = (block(193, f'type="{kind}" {swap_field} ' + block("deposit_holder", f"type=0 id={holder}"))
                if deposit else '')
    deposits += ' 1930={type="d_mineral_fields" deposit_holder={type=0 id=159}}'
    items = "901" if queued else ""
    if queue_items is not None:
        items = queue_items
    item = (block(901, f'queue={queue} paying_country={owner} progress=0 progress_needed=2.7 '
                  + block("resources", resources) + " "
                  + block("buildable_clear_deposit_blocker", f"planet={colony} deposit={item_deposit}"))
            if queued else '')
    colony_section = block("colony", block(colony, block("carrier", f"type=planet reference={planet}")))
    planets = block("planets", block("planet", block(planet,
        f"owner={owner} colony={colony} build_queue={queue} " + block("deposits", refs))))
    queues = block("queue_mgr", block("queues", block(queue,
        f"owner={owner} type=planet " + block("location", f"id={planet}") + " " + block("items", items))))
    construction = block("construction", queues + " " + block("item_mgr", block("items", item)))
    return "\n".join((extra, colony_section, planets, block("deposit", deposits), construction))


def state(text):
    return SimpleNamespace(snapshot=SimpleNamespace(index=actions.BlockerSaveIndex(text)),
                           visible={"country_id": 0, "game_date": DATE, "snapshot_id": "synthetic"})


def posted(text=None):
    proof = actions.basis(actions.ACTION, TARGET, 0, state(world() if text is None else text))
    return {"game_date": DATE, "department_effect_basis": json.loads(json.dumps(proof))}


def receipt(text, *, post=None, date=DATE):
    return actions.read_effect(actions.ACTION, TARGET, 0,
        {"name": "synthetic.sav", "sha256": "synthetic", "date": date, "gamestate": text},
        posted() if post is None else post)


def test_lexical_save_index_survives_escaped_quotes_comments_and_same_line_objects():
    text = world(queued=True, extra=r'label="escaped \" # } { planet=999" # fake={ 999 }')
    measured = actions.measure(actions.ACTION, TARGET, 0, actions.BlockerSaveIndex(text))
    assert measured["planet_id"] == 159
    assert measured["queue_items"] == [{"item_id": 901, "progress": 0.0, "progress_needed": 2.7,
                                        "resources": {"energy": 19.3, "minerals": 1930.0}}]
    assert receipt(text)["effect_stage"] == "order_recorded"


def test_removed_exact_planet_reference_confirms_even_if_global_deposit_remains():
    result = receipt(world(refs="1930", kind="d_uncovered_resource"))
    assert result["verified"] is True
    assert result["effect_stage"] == "construction_completed"
    after = result["observed"]["after"]
    assert after["deposit_present"] is False
    assert after["global_deposit"]["type"] == "d_uncovered_resource"


@pytest.mark.parametrize("changes", [
    {"refs": "193"},  # Removing the prefix-neighbour is not removing deposit 193.
    {"deposit": False},  # Dangling planet reference is not a completed action.
    {"holder": 160},  # A different holder cannot be treated as absent.
    {"kind": "d_unrelated_type"},
    {"queued": True, "item_deposit": 1930},
    {"queue_items": "901"},  # Missing linked record is not an empty queue.
    {"planet": 160, "holder": 160, "refs": ""},
    {"owner": 1, "refs": ""},
])
def test_non_witnesses_stay_unknown(changes):
    result = receipt(world(**changes))
    assert result["verified"] is None
    assert "effect_stage" not in result


def test_queue_disappearance_only_stays_unknown_and_stages_stay_separate():
    assert receipt(world(), post=posted(world(queued=True)))["verified"] is None
    enqueued = receipt(world(refs="1930", queued=True))
    assert enqueued["effect_stage"] == "order_recorded"
    complete = receipt(world(refs="1930"), post=posted(world(queued=True)))
    assert complete["effect_stage"] == "construction_completed"


def test_declared_swap_is_bound_to_the_exact_deposit():
    result = receipt(world(kind="d_green_hills"), post=posted(world(swap="d_green_hills")))
    assert result["effect_stage"] == "construction_completed"
    assert receipt(world(kind="d_green_hills"))["verified"] is None


@pytest.mark.parametrize("field,value", [
    ("target", {"colony_id": 33, "deposit_id": 1930}), ("owner", 1),
    ("before_game_date", "2211.12.30"),
])
def test_receipt_requires_persisted_exact_target_actor_and_date(field, value):
    post = posted()
    post["department_effect_basis"][field] = value
    assert receipt(world(refs=""), post=post)["verified"] is None


@pytest.mark.parametrize("text", [
    'label="unterminated', 'label={', 'label=}', 'label>=1', 'label=',
    'colony={33={carrier={type=planet reference=159}}} colony={}',
])
def test_malformed_or_ambiguous_save_yields_explained_unknown(text):
    result = receipt(text)
    assert result["verified"] is None
    assert result["observed"]["read_error"]


def test_comments_and_strings_cannot_supply_a_missing_reference():
    text = world(refs='1930 # 193\n')
    assert receipt(text)["effect_stage"] == "construction_completed"
    text = world(refs='1930 "193"')
    result = receipt(text)
    assert result["verified"] is None
    assert "raw object reference" in result["observed"]["read_error"]


def test_binding_uses_exact_raw_ids_and_rejects_existing_queue():
    values = actions.bindings(actions.ACTION, TARGET, 0, actions.BlockerSaveIndex(world()))
    assert [(b.field, b.value, b.text_value) for b in values] == [
        ("country", 0, ""), ("queue", 4112, ""), ("buildable", 0, "clear_blocker.33.193.4112.none")]
    with pytest.raises(ValueError, match="already queued"):
        actions.bindings(actions.ACTION, TARGET, 0, actions.BlockerSaveIndex(world(queued=True)))
    with pytest.raises(ValueError, match="absent"):
        actions.bindings(actions.ACTION, TARGET, 0, actions.BlockerSaveIndex(world(refs="1930")))
    with pytest.raises(ValueError, match="absent"):
        actions.bindings(actions.ACTION, TARGET, 0, actions.BlockerSaveIndex(world(holder=160)))


def test_all_zero_object_references_are_valid():
    text = ('colony={0={carrier={type=planet reference=0}}} '
            'planets={0={owner=0 colony=0 build_queue=0 deposits={0}}} '
            'deposit={0={type="d_active_volcano" deposit_holder={type=0 id=0}}} '
            'construction={queue_mgr={queues={0={owner=0 type=planet location={id=0} items={}}}}}')
    bindings = actions.bindings(actions.ACTION, {"colony_id": 0, "deposit_id": 0}, 0,
                                actions.BlockerSaveIndex(text))
    assert bindings[-1].text_value == "clear_blocker.0.0.0.none"


def test_parent_registered_model_is_the_single_target_contract():
    assert issubclass(ClearBlockerTarget, actions.ClearBlockerTarget)
    spec = builtin_action_registry().get(actions.ACTION)
    assert spec.target_model is ClearBlockerTarget
    assert (spec.target_model.model_json_schema()["properties"]
            == actions.ClearBlockerTarget.model_json_schema()["properties"])
    assert spec.validate_target(TARGET).model_dump(mode="json") == TARGET
    with pytest.raises(ValueError):
        spec.validate_target({"colony_id": True, "deposit_id": 193})


def test_candidate_requires_a_real_blocker_category():
    current = saved()
    source = SimpleNamespace(relative_path="synthetic.txt")
    current.rules.index = SimpleNamespace(effective_roots=lambda _: (
        (source, Node("d_active_volcano", "not_really_a_blocker")),))
    assert actions.candidates(actions.ACTION, current)["candidates"] == []


def test_candidate_requires_resolved_queue_and_holder():
    assert actions.candidates(actions.ACTION, saved(index=Index(missing_queue=True)))["candidates"] == []
    index = Index()
    index.deposits[193] = 'type="d_active_volcano" deposit_holder={type=0 id=999}'
    rows = actions.candidates(actions.ACTION, saved(index=index))["candidates"]
    assert all(row["parameters"]["deposit_id"] != 193 for row in rows)


def test_scan_cap_is_backend_owned_and_reported(monkeypatch):
    monkeypatch.setattr(actions, "SCAN_ROW_CAP", 1)
    result = actions.candidates(actions.ACTION, saved(), limit=1)
    assert result["scan_rows"] == 1
    assert result["scan_truncated"] is True
    assert result["truncated"] is True


@pytest.mark.parametrize("cost,source,timing,price,status", [
    (None, "unknown", None, None, "unknown"),
    ({"energy": 1930000}, "unknown", None, None, "unknown"),
    ({"energy": 1930000}, "current_engine", {"days": 27}, {"energy": 19.3}, "current_engine"),
    ({}, "engine_no_cost", {"days": 0}, {}, "engine_no_cost"),
])
def test_quote_projects_only_engine_values(cost, source, timing, price, status):
    validation = SimpleNamespace(native_cost=cost, native_cost_source=source, native_timing=timing,
                                  build_id="synthetic-build", native_cost_proof_sha256="a" * 64)
    result = actions.quote_data(validation)
    assert result["price"] == price
    assert result["price_status"] == status
    assert result["time"] == timing
    assert result["time_status"] == ("unknown" if timing is None else "current_engine")
    assert result["price_source"]["exact_build"] == "synthetic-build"
    assert result["monthly_resource_impact_status"] == "unknown"
    assert "base_cost" not in result and "base_time_days" not in result


def test_current_client_without_timing_field_keeps_time_unknown():
    validation = SimpleNamespace(native_cost=None, native_cost_source="unknown",
                                  build_id="synthetic-build", native_cost_proof_sha256=None)
    assert actions.quote_data(validation)["time_status"] == "unknown"
