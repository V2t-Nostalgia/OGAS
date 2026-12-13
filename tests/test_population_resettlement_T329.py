"""T-329.3: bind receipts to submitted object, colonies, amount and counter month."""
import json

import pytest

from test_population_resettlement_actions import (
    GROUP, SPECIES, TARGET, _group_block, resettle, saved, world,
)

DATE = "2215.01.02"
DEST = TARGET["target_colony_id"]
OTHER = 234881032


def block(gid, counter=0, *, colony=33, category="worker", size=200, **kwargs):
    return _group_block(gid, planet=colony, category=category, size=size,
                        current=f'key="GROWTH_CAT_RESETTLE" value={counter}', **kwargs)


def baseline():
    return world(groups={GROUP: block(GROUP), OTHER: block(OTHER, category="specialist"),
                         163: block(163, colony=DEST)})


def proof_for(before=None):
    state = saved(before or baseline())
    state.visible["game_date"] = DATE
    # Round-trip the persisted basis: no reliance on in-process integer dict keys.
    return json.loads(json.dumps(resettle.basis(resettle.ACTION, TARGET, 0, state)))


def receipt(groups, *, proof=None, date=DATE, target=None, colonies=None, owner=0):
    after = world(groups=groups, colonies=colonies, owner=owner)
    return resettle.read_effect(resettle.ACTION, target or TARGET, 0,
        {"name": "T329.sav", "sha256": "T329", "date": date, "gamestate": after},
        {"game_date": DATE, "department_effect_basis": proof if proof is not None else proof_for()})


def moved_groups(amount=100):
    return {GROUP: block(GROUP, -amount, size=200-amount),
            OTHER: block(OTHER, category="specialist"),
            163: block(163, amount, colony=DEST, size=200+amount)}


@pytest.mark.parametrize("category", ["worker", "specialist"])
@pytest.mark.parametrize("date,section", [(DATE, "current"), ("2215.02.01", "last")])
def test_T329_other_group_movement_never_confirms_unchanged_requested_group(category, date, section):
    before = world(groups={GROUP: block(GROUP), OTHER: block(OTHER, category=category),
                           163: block(163, colony=DEST, category=category)})
    groups = {GROUP: block(GROUP), OTHER: block(OTHER, -100, category=category, size=100),
              163: block(163, 100, colony=DEST, category=category, size=300)}
    if section == "last":
        groups = {gid: raw.replace("current_month_growth_details", "last_month_growth_details")
                  for gid, raw in groups.items()}
    result = receipt(groups, proof=proof_for(before), date=date)
    assert result["verified"] is None
    assert result["observed"]["counter_deltas"] == {"source": -100, "target": 100}
    assert result["observed"]["source_group_after"]["size"] == 200


def test_T329_exact_requested_group_and_receiver_confirm_after_basis_serialization():
    result = receipt(moved_groups())
    assert result["verified"] is True
    assert result["observed"]["exact_group_binding"] is True
    assert result["observed"]["group_counter_deltas"] == {"source": {GROUP: -100}, "target": {163: 100}}


@pytest.mark.parametrize("amount", [1, 50, 99, 101, 200])
def test_T329_partial_or_excess_amount_is_unknown(amount):
    assert receipt(moved_groups(amount))["verified"] is None


@pytest.mark.parametrize("side", ["source", "target"])
def test_T329_counter_borrowing_cannot_hide_behind_equal_species_totals(side):
    groups = moved_groups()
    if side == "source":
        # Requested group lost 50, another group supplied the missing 50.
        groups[GROUP] = block(GROUP, -50, size=150)
        groups[OTHER] = block(OTHER, -50, size=150, category="specialist")
    else:
        # A +200 receiver and a -100 group cannot stand for a +100 transfer.
        groups[163] = block(163, 200, colony=DEST, size=400)
        groups[164] = block(164, -100, colony=DEST, size=100)
    colonies = {33: [GROUP, OTHER], DEST: [163, 164] if side == "target" else [163]}
    result = receipt(groups, colonies=colonies)
    assert result["observed"]["counter_deltas"] == {"source": -100, "target": 100}
    assert result["verified"] is None


@pytest.mark.parametrize("change", ["source_category", "source_species", "source_colony",
    "source_missing", "source_killed", "source_membership", "target_category",
    "target_species", "target_colony", "target_missing", "target_killed", "target_membership", "owner"])
def test_T329_changed_identity_lifecycle_membership_or_ownership_is_unknown(change):
    groups = moved_groups()
    colonies = {33: [GROUP, OTHER], DEST: [163]}
    owner = 0
    gid = GROUP if change.startswith("source") else 163
    if change.endswith("category"):
        groups[gid] = groups[gid].replace('category="worker"', 'category="specialist"')
    elif change.endswith("species"):
        groups[gid] = groups[gid].replace(f'species={SPECIES}', 'species=999')
    elif change.endswith("colony"):
        colony = DEST if gid == GROUP else 33
        groups[gid] = block(gid, -100 if gid == GROUP else 100, colony=colony)
    elif change.endswith("missing"):
        del groups[gid]
    elif change.endswith("killed"):
        groups[gid] = groups[gid].replace('size=100' if gid == GROUP else 'size=300', 'size=0\n\t\tkilled=yes')
    elif change.endswith("membership"):
        colonies[33 if gid == GROUP else DEST].remove(gid)
    else:
        owner = 1
    assert receipt(groups, colonies=colonies, owner=owner)["verified"] is None


@pytest.mark.parametrize("side", ["source", "target"])
def test_T329_reclaimed_identity_baseline_cannot_be_borrowed_by_replacement(side):
    before_groups = {GROUP: block(GROUP), OTHER: block(OTHER, category="specialist"),
                     163: block(163, colony=DEST)}
    gid, colony, amount = (OTHER, 33, -100) if side == "source" else (163, DEST, 100)
    before_groups[gid] = block(gid, amount, colony=colony,
                              category="specialist" if gid == OTHER else "worker")
    groups = moved_groups()
    del groups[gid]
    groups[999] = block(999, amount, colony=colony,
                        category="specialist" if gid == OTHER else "worker")
    colonies = {33: [GROUP, OTHER], DEST: [163]}
    colonies[colony] = [999 if ref == gid else ref for ref in colonies[colony]]
    assert receipt(groups, proof=proof_for(world(groups=before_groups)), colonies=colonies)["verified"] is None


def test_T329_same_id_revived_group_cannot_lend_its_dead_counter_baseline():
    before = world(groups={GROUP: block(GROUP), OTHER: block(OTHER, category="specialist"),
                           163: block(163, 100, colony=DEST, size=0, killed=True)})
    groups = moved_groups()
    groups[163] = block(163, 200, colony=DEST, size=300)
    result = receipt(groups, proof=proof_for(before))
    assert result["observed"]["counter_deltas"] == {"source": -100, "target": 100}
    assert result["verified"] is None


def test_T329_full_population_key_change_under_same_id_cannot_confirm():
    before = baseline().replace('category="worker"', 'category="worker" faction=5')
    groups = {gid: raw.replace('category="worker"', 'category="worker" faction=6')
              for gid, raw in moved_groups().items()}
    assert receipt(groups, proof=proof_for(before))["verified"] is None


def test_T329_different_source_and_destination_transfers_cannot_be_paired():
    """Requested source goes to colony 3; colony 4 supplies the requested target.

    The requested source/target alone have opposite 100 counters, but the
    other two same-key witnesses make the source-to-destination pairing unknown.
    """
    def four_colonies(groups):
        text = world(groups=groups)
        planets = ''.join(f'\n\t\t{pid}=\n\t\t{{\n\t\t\towner=0\n\t\t\tcolony={cid}\n\t\t}}'
                          for cid, pid in ((3, 14), (4, 15)))
        colonies = ''.join(f'\n\t{cid}=\n\t{{\n\t\tcarrier={{type=planet reference={pid}}}\n'
                           f'\t\tpop_groups={{ {gid} }}\n\t}}'
                           for cid, pid, gid in ((3, 14, 301), (4, 15, 401)))
        return text.replace('planet=\n\t{', 'planet=\n\t{' + planets, 1).replace(
            'colony=\n{', 'colony=\n{' + colonies, 1)
    before_groups = {GROUP: block(GROUP), OTHER: block(OTHER, category="specialist"),
                     163: block(163, colony=DEST), 301: block(301, colony=3), 401: block(401, colony=4)}
    after_groups = moved_groups()
    after_groups.update({301: block(301, 100, colony=3, size=300),
                         401: block(401, -100, colony=4, size=100)})
    before, after = four_colonies(before_groups), four_colonies(after_groups)
    result = resettle.read_effect(resettle.ACTION, TARGET, 0,
        {"name": "T329-other-route", "sha256": "T329", "date": DATE, "gamestate": after},
        {"game_date": DATE, "department_effect_basis": proof_for(before)})
    assert result["observed"]["counter_deltas"] == {"source": -100, "target": 100}
    assert result["observed"]["other_colony_group_counter_deltas"] == {301: 100, 401: -100}
    assert result["verified"] is None


@pytest.mark.parametrize("date", ["2214.12.31", "2215.03.01"])
def test_T329_counters_outside_attribution_month_remain_unknown(date):
    assert receipt(moved_groups(), date=date)["verified"] is None


def test_T329_next_month_current_counters_do_not_count_as_previous_month_move():
    assert receipt(moved_groups(), date="2215.02.01")["verified"] is None


def test_T329_prior_counter_is_subtracted_from_exact_group_in_next_month():
    before = world(groups={GROUP: block(GROUP, -100), OTHER: block(OTHER, category="specialist"),
                           163: block(163, 100, colony=DEST)})
    groups = {GROUP: block(GROUP, -200, size=100), OTHER: block(OTHER, category="specialist"),
              163: block(163, 200, colony=DEST, size=300)}
    groups = {gid: raw.replace("current_month_growth_details", "last_month_growth_details")
              for gid, raw in groups.items()}
    assert receipt(groups, proof=proof_for(before), date="2215.02.01")["verified"] is True


@pytest.mark.parametrize("change", ["old_basis", "baseline_month", "amount", "source", "destination", "group"])
def test_T329_incomplete_or_rebound_basis_stays_unknown(change):
    proof = proof_for()
    if change == "old_basis":
        for side in ("source", "target"):
            del proof["counter_sums_before"][side]["groups"]
    elif change == "baseline_month":
        proof["before_game_date"] = "2214.12.02"
    elif change == "amount":
        proof["expected_amount"] = 50
    elif change == "source":
        proof["before"]["colony_id"] = DEST
    elif change == "destination":
        proof["target"]["target_colony_id"] = 3
    else:
        proof["before"]["group_id"] = OTHER
    assert receipt(moved_groups(), proof=proof)["verified"] is None
