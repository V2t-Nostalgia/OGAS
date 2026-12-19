from iag.stellaris.execution.construction_search import declared_target_amount, validation_order


def _info(*effects):
    return {"effects": list(effects)}


def test_budget_reaches_every_related_definition_before_repeating_one():
    """T-036: 128 attempts went to capitals/shelters in native order; a new research building was never validated."""
    definitions = {
        "building_capital": _info({"resource": "physics_research", "kind": "job_potential", "capacity_operand": 4, "job_output_operand": 2}),
        "building_colony_shelter": _info({"resource": "physics_research", "kind": "job_potential", "capacity_operand": 1, "job_output_operand": 2}),
        "building_test_lab": _info({"resource": "physics_research", "kind": "direct", "declared_amount": 50000}),
    }
    related = [{"building": "building_capital", "colony": c} for c in range(40)]
    related += [{"building": "building_colony_shelter", "colony": c} for c in range(40)]
    related += [{"building": "building_test_lab", "colony": c} for c in range(3)]
    ordered = validation_order(related, definitions, "physics_research")
    assert sorted(map(id, ordered)) == sorted(map(id, related))
    assert [r["building"] for r in ordered[:3]] == ["building_test_lab", "building_capital", "building_colony_shelter"]
    assert [r["colony"] for r in ordered if r["building"] == "building_capital"] == list(range(40))
    assert {r["building"] for r in ordered[:9]} == set(definitions)


def test_declared_amount_ignores_other_resources_and_missing_operands():
    info = _info({"resource": "energy", "kind": "direct", "declared_amount": 999},
                 {"resource": "physics_research", "kind": "job_potential", "capacity_operand": None, "job_output_operand": 3},
                 {"resource": "physics_research", "kind": "direct", "declared_amount": None})
    assert declared_target_amount(info, "physics_research") == 0
    assert declared_target_amount(info, "energy") == 999


def test_equal_definition_operands_use_stable_definition_and_site_keys():
    definitions = {key: _info() for key in {"building_zeta", "building_alpha"}}
    positions = [{"building": key, "colony": colony, "zone": zone}
                 for key in definitions for colony, zone in ((9, 1), (2, 7), (2, 3))]
    expected = [(key, colony, zone) for colony, zone in ((2, 3), (2, 7), (9, 1))
                for key in ("building_alpha", "building_zeta")]
    for rows in (positions, list(reversed(positions))):
        assert [(r["building"], r["colony"], r["zone"])
                for r in validation_order(rows, definitions, "physics_research")] == expected


def _fake_rules():
    class FakeRules:
        def definition_facts(self, building, family, **_):
            amount = 50000 if building == "building_fast" else 10
            return {
                "binding": {"resolution": "resolved", "correspondence": "exact"},
                "facts": [
                    {"metric": "base_produces.physics_research", "value": amount,
                     "condition": "definition declaration", "quality": "known",
                     "definition": {"source_path": f"{building}/produces"}},
                    {"metric": "base_cost.minerals", "value": 10,
                     "condition": "definition declaration", "quality": "known",
                     "definition": {"source_path": f"{building}/cost"}},
                ],
                "resource_blocks": [
                    {"category": "cost", "path": f"{building}/cost", "literal_shape": True,
                     "conditions": [], "operands": ["minerals"]},
                ],
                "unresolved": [],
            }
    return FakeRules()


def test_large_definition_set_expands_legal_buildings_across_colonies():
    """T-040: >128 related definitions starved all non-colony-0 positions when colony 0 had a long queue."""
    from iag.stellaris.execution.construction_search import search_candidates

    colonies = [0, 64, 87, 90, 115, 118]
    buildings = ["building_fast"] + [f"building_other_{i:03d}" for i in range(155)]
    positions = [
        {"index": bi * len(colonies) + ci, "building": b, "colony": col}
        for bi, b in enumerate(buildings)
        for ci, col in enumerate(colonies)
    ]

    def validate(pos):
        if pos["building"] == "building_fast":
            return {"instances": [{
                "instance_id": f"{pos['index']:032x}",
                "parameters": {"building_id": pos["building"], "colony_id": pos["colony"], "zone_id": 2},
                "native_validation": {"native_is_valid": True},
            }]}
        return {"rejected": [{"native_rule_false": True}]}

    res = search_candidates(
        resource="physics_research", objective="max_output", limit=8,
        resources={"physics_research", "minerals"}, positions=positions,
        rules=_fake_rules(), validate=validate,
    )
    assert res["coverage"]["validation_attempts"] == 128
    fast_colonies = [r["colony"] for r in res["instances"] if r["building"] == "building_fast"]
    assert 0 in fast_colonies and any(c != 0 for c in fast_colonies)
    assert len(fast_colonies) >= 5


def test_saturated_first_colony_probes_other_colonies():
    """T-040: when colony 0 rejects every definition, expansion probes subsequent colonies instead of returning zero offers."""
    from iag.stellaris.execution.construction_search import search_candidates

    colonies = [0, 64, 90]
    buildings = ["building_fast"] + [f"building_other_{i:03d}" for i in range(155)]
    positions = [
        {"index": bi * len(colonies) + ci, "building": b, "colony": col}
        for bi, b in enumerate(buildings)
        for ci, col in enumerate(colonies)
    ]

    def validate(pos):
        if pos["building"] == "building_fast" and pos["colony"] != 0:
            return {"instances": [{
                "instance_id": f"{pos['index']:032x}",
                "parameters": {"building_id": pos["building"], "colony_id": pos["colony"], "zone_id": 2},
                "native_validation": {"native_is_valid": True},
            }]}
        return {"rejected": [{"native_rule_false": True}]}

    res = search_candidates(
        resource="physics_research", objective="max_output", limit=8,
        resources={"physics_research", "minerals"}, positions=positions,
        rules=_fake_rules(), validate=validate,
    )
    assert res["coverage"]["validation_attempts"] == 128
    fast_colonies = [r["colony"] for r in res["instances"] if r["building"] == "building_fast"]
    assert fast_colonies == [64] or 64 in fast_colonies


def test_slot_batch_excludes_only_native_denials_then_validates_every_survivor():
    from iag.stellaris.execution.construction_search import validate_selected_positions
    checked = []
    def available(action, indices, **kwargs):
        checked.extend(indices)
        assert action == "build_building" and len(indices)<=16
        return {"instances":[],"rejected":[{"candidate_index":i,"reason":"price"} for i in indices]}
    pages = validate_selected_positions([{"index":i} for i in range(100)],available,
                                        unavailable=lambda ids:{i for i in ids if i%3})
    assert len(pages)==100 and checked == list(range(0,100,3))
    assert pages[1]["rejected"][0]["reason"] == "native_building_slot_unavailable"
    assert pages[3]["rejected"][0]["reason"] == "price"


def test_search_record_stores_one_copy_per_batch_without_changing_offers():
    from iag.stellaris.execution.construction_search import search_record
    page = {"instances": [{"instance_id": "a"}, {"instance_id": "b"}]}
    result = {"instances": page["instances"],
              "audit": [{"position": i, "page": {"batch_evidence": page, "instances": [offer]}}
                        for i, offer in enumerate(page["instances"])]}
    record = search_record({"campaign": "A"}, result)
    assert record["batches"] == [page]
    assert [x["page"]["batch_index"] for x in record["result"]["audit"]] == [0, 0]
    assert record["result"]["instances"] == result["instances"]
    assert result["audit"][0]["page"]["batch_evidence"] is page
    assert search_record({}, {"instances": []})["batches"] == []


def test_resource_change_reuses_only_proved_misses_for_identical_native_positions():
    from iag.stellaris.execution.construction_search import validate_building_batch
    attempts = []
    def available(action, *, indices, **kwargs):
        attempts.append(indices)
        return {"instances": [{"parameter_sources": {"candidate_index": 2}}],
                "rejected": [{"candidate_index": i, "native_rule_false": i == 1} for i in indices if i != 2]}

    positions = [dict(index=i, colony=76, building=f"b{i}") for i in (1, 2, 3)]
    prior = {}
    validate_building_batch(positions, available, None, {}, prior, 52)
    rows = validate_building_batch(positions, available, None, prior, {}, 56)
    assert rows[1]["observed_at"] == 52 and rows[2]["instances"]
    positions[0]["colony"] = 63
    validate_building_batch(positions, available, None, prior, {}, 56)
    assert attempts == [(1, 2, 3), (2, 3), (1, 2, 3)]


def test_no_building_offer_exposes_actual_shortfalls_without_assuming_one_cause():
    from iag.stellaris.execution.construction_search import native_shortfalls
    reasons = ["\x13trigger_no\x13\xa0\x11RLacking\x11! \x11R\x13minerals|1 559 \x13rare_crystals|1 2\x11!",
               "native_building_slot_unavailable", "缺少 \x13minerals|1 24.5", "\x13energy|1 10"]
    rows = [{"position": {"colony": 76, "building": f"b{i}"},
             "page": {"rejected": [{"native_rule_false": True, "reason": r}]}}
            for i, r in enumerate(reasons)]
    assert native_shortfalls(rows) == [
        {"colony": 76, "building": "b0", "missing": {"minerals": 559, "rare_crystals": 2}},
        {"colony": 76, "building": "b2", "missing": {"minerals": 24.5}}]
