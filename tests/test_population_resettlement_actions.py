"""Population resettlement hook tests: synthetic probes plus real r02 save pairs.

Real-save evidence comes from ``r730-reference461/resettlement`` (first move),
``resettlement-r02`` (second move on top of a non-zero prior counter, including
the 2215.02.01 monthly roll-over) and ``resettlement-noaction-control``.
The counters, never net population deltas, carry attribution: the receiver
worker group shrank 2000 -> 1800 through promotion in the monthly reference
while receiving 100 resettled pops.
"""
from types import SimpleNamespace as S

import pytest

from iag.stellaris.execution import population_resettlement_actions as resettle
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_461
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.state_index import WorldStateIndex

TARGET = {"source_colony_id": 33, "pop_group_id": 184549382, "target_colony_id": 3221225472}
GROUP = 184549382
SPECIES = "1996488705"

ARTIFACTS = __import__("pathlib").Path(__file__).resolve().parents[3] / "theaters" / "actions" / "S-4" / "r730-reference461"


def _group_block(gid, species=SPECIES, category="worker", planet=33, size=283,
                 killed=None, current="", last=""):
    details = ""
    if current:
        details += "\n\t\tcurrent_month_growth_details=\n\t\t{\n" + current + "\n\t\t}"
    if last:
        details += "\n\t\tlast_month_growth_details=\n\t\t{\n" + last + "\n\t\t}"
    killed_line = "\n\t\tkilled=yes" if killed else ""
    return ('\n\t%s=\n\t{\n\t\tkey=\n\t\t{\n\t\t\tspecies=%s\n\t\t\tcategory="%s"\n\t\t}'
            '\n\t\tplanet=%s\n\t\tsize=%s%s%s\n\t}'
            % (gid, species, category, planet, size, killed_line, details))


def world(owner=0, groups=None, colonies=None):
    """Two owned colonies: 33 (groups 184549382/234881032) and 3221225472 (group 163)."""
    groups = groups if groups is not None else {
        184549382: _group_block(184549382),
        234881032: _group_block(234881032, category="civilian", size=50),
        163: _group_block(163, planet=3221225472, size=1900),
    }
    colonies = colonies if colonies is not None else {
        33: [184549382, 234881032],
        3221225472: [163],
    }
    colony_text = "".join(
        '\n\t%s=\n\t{\n\t\tcarrier={type=planet reference=%s}\n\t\tpop_groups={ %s }\n\t}'
        % (cid, {33: 12, 3221225472: 13}[cid], " ".join(str(ref) for ref in refs))
        for cid, refs in colonies.items())
    planet_text = "".join(
        '\n\t\t%s=\n\t\t{\n\t\t\towner=%s\n\t\t\tcolony=%s\n\t\t}' % (pid, owner, cid)
        for cid, pid in ((33, 12), (3221225472, 13)))
    return ('country=\n{\n\t0=\n\t{\n\t\tcapital=10\n\t}\n}\n'
            'planets=\n{\n\tplanet=\n\t{%s\n\t}\n}\n'
            'colony=\n{%s\n}\n'
            'pop_groups=\n{%s\n}\n') % (planet_text, colony_text, "".join(groups.values()))


def saved(gamestate=None, same_version=True):
    return S(same_version=same_version, snapshot=S(index=WorldStateIndex(gamestate or world())),
             visible={"country_id": 0, "snapshot_id": "before", "game_date": "2215.01.02"})
def test_candidates_only_live_member_groups_of_owned_distinct_colonies():
    result = resettle.candidates(resettle.ACTION, saved(), target=TARGET)
    assert [row["parameters"] for row in result["candidates"]] == [TARGET]
    row = result["candidates"][0]
    assert (row["evidence"]["species"], row["evidence"]["category"], row["evidence"]["size"]) == (SPECIES, "worker", 283)
    impact = row["evidence"]["governance_impact"]
    assert impact["one_time_cost_status"] == impact["time_status"] == impact["monthly_resource_impact_status"] == "unknown"
    assert result["authority"] == "saved_candidate_requires_current_native_validation"
    # Every live source group pairs only with a different colony, never its own.
    rows = resettle.candidates(resettle.ACTION, saved())["candidates"]
    parameters = [row["parameters"] for row in rows]
    assert len(parameters) == 3
    assert all(row["source_colony_id"] != row["target_colony_id"] for row in parameters)
    assert all(row["target_colony_id"] in (33, 3221225472) for row in parameters)


def test_candidates_exclude_killed_empty_and_foreign_membership():
    groups = {
        184549382: _group_block(184549382, killed=True),
        234881032: _group_block(234881032, category="civilian", size=0),
        163: _group_block(163, planet=3221225472, size=1900, killed=True),
    }
    rows = resettle.candidates(resettle.ACTION, saved(world(groups=groups)))
    assert not rows["candidates"]
    assert not resettle.candidates(resettle.ACTION, saved(world(owner=1)))["candidates"]
    assert not resettle.candidates(resettle.ACTION, saved(same_version=False))["candidates"]


def test_candidates_reject_unsupported_filters():
    with pytest.raises(ValueError, match="resource filter"):
        resettle.candidates(resettle.ACTION, saved(), resource_key="energy")
    with pytest.raises(ValueError, match="no rule definition"):
        resettle.candidates(resettle.ACTION, saved(), definition_key="worker")
    with pytest.raises(ValueError):
        resettle.candidates(resettle.ACTION, saved(), target={"source_colony_id": 33,
                                                              "pop_group_id": GROUP, "target_colony_id": 33})
    with pytest.raises(ValueError):
        resettle.candidates(resettle.ACTION, saved(), where={"colony_id": 33})


def test_bindings_follow_resettle_pop_command_layout():
    bindings = {row.field: row for row in resettle.bindings(resettle.ACTION, TARGET, 0, saved().snapshot.index)}
    assert (bindings["pop"].reference_type, bindings["pop"].value) == ("CPopGroup", GROUP)
    assert (bindings["target"].reference_type, bindings["target"].value) == ("CColony", 3221225472)
    assert (bindings["country"].reference_type, bindings["country"].value) == ("CCountry", 0)
    with pytest.raises(ValueError, match="live member"):
        resettle.bindings(resettle.ACTION, {**TARGET, "pop_group_id": 999}, 0, saved().snapshot.index)
    with pytest.raises(ValueError, match="not an owned colony"):
        resettle.bindings(resettle.ACTION, TARGET, 1, saved().snapshot.index)


def test_basis_preserves_exact_species_category_and_counter_membership():
    proof = resettle.basis(resettle.ACTION, TARGET, 0, saved(world(groups={
        184549382: _group_block(184549382,
                                current='\n\t\t\tkey="GROWTH_CAT_RESETTLE"\n\t\t\tvalue=-100'),
        234881032: _group_block(234881032, category="civilian", size=50),
        163: _group_block(163, planet=3221225472, size=1900,
                          current='\n\t\t\tkey="GROWTH_CAT_RESETTLE"\n\t\t\tvalue=100'),
    })))
    assert proof["before"]["species"] == SPECIES and proof["before"]["category"] == "worker"
    assert proof["before"]["size"] == 283
    assert proof["counter_sums_before"]["source"]["total"] == -100
    assert proof["counter_sums_before"]["target"]["total"] == 100
    assert GROUP in proof["counter_sums_before"]["source"]["member_group_ids"]


@pytest.mark.parametrize("killed,size,counter,retained", [
    (True, 0, None, False),
    (True, 0, -100, True),
    (False, 0, None, True),
    (True, 10, None, True),
])
def test_counter_membership_releases_only_empty_dead_noncontributors(killed,size,counter,retained):
    details = '' if counter is None else f'key="GROWTH_CAT_RESETTLE" value={counter}'
    index = WorldStateIndex(world(groups={
        GROUP: _group_block(GROUP),
        33554432: _group_block(33554432, category="civilian", size=size,
                               killed=killed, current=details),
    }))
    result = resettle._resettle_sum(index, 33, SPECIES, "current_month_growth_details")
    assert (33554432 in result["member_group_ids"]) is retained
    assert result["total"] == (counter or 0)


def test_monthly_receipt_survives_reclamation_of_preexisting_empty_dead_group():
    before = world(groups={GROUP: _group_block(GROUP, size=383),
                           33554432: _group_block(33554432, category="civilian", size=0, killed=True),
                           163: _group_block(163, planet=3221225472, size=1900)})
    after = world(groups={GROUP: _group_block(GROUP, size=292,
                           last='key="GROWTH_CAT_RESETTLE" value=-100'),
                          163: _group_block(163, planet=3221225472, size=1900,
                           last='key="GROWTH_CAT_RESETTLE" value=100')})
    result = resettle.read_effect(resettle.ACTION, TARGET, 0,
        {"gamestate":after,"date":"2215.02.01","name":"autosave.sav","sha256":"monthly"},
        {"game_date":"2215.01.02","department_effect_basis":resettle.basis(resettle.ACTION,TARGET,0,saved(before))})
    assert result["verified"] is True
    assert result["observed"]["moved"] == 100
    assert result["observed"]["vanished_member_group_ids"] == {"source":[],"target":[]}
@pytest.fixture(scope="module")
def corpus():
    if not ARTIFACTS.is_dir():
        pytest.skip("r730 4.6.1 resettlement reference saves are unavailable here")
    loads = {}
    for family, names in (("resettlement", ("before.sav", "after.sav")),
                          ("resettlement-r02", ("before.sav", "after.sav", "monthly.sav")),
                          ("resettlement-noaction-control", ("before.sav", "after.sav")),
                          ("resettlement-feb100", ("before.sav", "after.sav")),
                          ("resettlement-partial94", ("before.sav", "after.sav"))):
        for name in names:
            loads[(family, name)] = read_save(ARTIFACTS / family / name)
    return loads


def _proof(gamestate, date="2215.01.02"):
    snapshot = saved(gamestate)
    snapshot.visible["game_date"] = date
    return resettle.basis(resettle.ACTION, TARGET, 0, snapshot)


def test_monthly_second_move_succeeds_despite_contradictory_net_population(corpus):
    """The second move's delta is exactly 100 on top of the first move's prior counter.

    Net population contradicts the move (receiver 2000 -> 1800 promotion loss,
    source 183 -> 194 growth); only the RESETTLE counters attribute the effect.
    """
    monthly = corpus["resettlement-r02", "monthly.sav"]
    assert monthly["sha256"] == "2780d1f737043da27d80827555575c158da59174c1ee0065964435f123149815"
    assert monthly["date"] == "2215.02.01"
    proof = _proof(corpus["resettlement-r02", "before.sav"]["gamestate"])
    assert proof["counter_sums_before"]["source"]["total"] == -100
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, monthly,
                                  {"game_date": "2215.01.02", "department_effect_basis": proof})
    assert result["verified"] is True
    assert result["observed"]["moved"] == 100
    assert result["observed"]["counter_deltas"] == {"source": -100, "target": 100}
    assert result["observed"]["month_window"] == "last_month_growth_details"


def test_same_day_pair_succeeds_from_first_move_corpus(corpus):
    proof = _proof(corpus["resettlement", "before.sav"]["gamestate"])
    assert proof["counter_sums_before"]["source"]["total"] == 0
    after = corpus["resettlement", "after.sav"]
    assert after["date"] == "2215.01.02"
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, after,
                                  {"game_date": "2215.01.02", "department_effect_basis": proof})
    assert result["verified"] is True
    assert result["observed"]["moved"] == 100
    assert result["observed"]["month_window"] == "current_month_growth_details"


def test_second_move_same_day_pair_succeeds_with_prior_counter(corpus):
    """The r02 before-save already carries -100/+100; the delta is the new move only."""
    proof = _proof(corpus["resettlement-r02", "before.sav"]["gamestate"])
    after = corpus["resettlement-r02", "after.sav"]
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, after,
                                  {"game_date": "2215.01.02", "department_effect_basis": proof})
    assert result["verified"] is True
    assert result["observed"]["moved"] == 100
    assert result["observed"]["counter_deltas"] == {"source": -100, "target": 100}


def test_noaction_control_stays_unknown(corpus):
    proof = _proof(corpus["resettlement-noaction-control", "before.sav"]["gamestate"])
    after = corpus["resettlement-noaction-control", "after.sav"]
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, after,
                                  {"game_date": "2215.01.02", "department_effect_basis": proof})
    assert result["verified"] is None
    assert result["observed"]["counter_deltas"] == {"source": 0, "target": 0}


def test_wrong_species_proof_stays_unknown(corpus):
    proof = _proof(corpus["resettlement-r02", "before.sav"]["gamestate"])
    proof = {**proof, "before": {**proof["before"], "species": "9999999999"}}
    monthly = corpus["resettlement-r02", "monthly.sav"]
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, monthly,
                                  {"game_date": "2215.01.02", "department_effect_basis": proof})
    assert result["verified"] is None


def test_wrong_owner_stays_unknown(corpus):
    proof = _proof(corpus["resettlement-r02", "before.sav"]["gamestate"])
    after = corpus["resettlement-r02", "after.sav"]
    result = resettle.read_effect(resettle.ACTION, TARGET, 1, after,
                                  {"game_date": "2215.01.02", "department_effect_basis": proof})
    assert result["verified"] is None
    assert result["observed"]["owned_colonies_retained"] is False


def test_later_month_never_attributes(corpus):
    proof = _proof(corpus["resettlement-r02", "before.sav"]["gamestate"])
    monthly = corpus["resettlement-r02", "monthly.sav"]
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, monthly,
                                  {"game_date": "2214.12.02", "department_effect_basis": proof})
    assert result["verified"] is None
    assert result["observed"]["month_window"] is None


RESETTLE_OUT = '\n\t\t\tkey="GROWTH_CAT_RESETTLE"\n\t\t\tvalue=-100'
RESETTLE_IN = '\n\t\t\tkey="GROWTH_CAT_RESETTLE"\n\t\t\tvalue=100'


def _synthetic_effect(*, post="2215.01.02", save_date="2215.01.02", before_size=283,
                      after_source_current="", after_target_current=""):
    before_world = world(groups={
        184549382: _group_block(184549382, size=before_size),
        234881032: _group_block(234881032, category="civilian", size=50),
        163: _group_block(163, planet=3221225472, size=1900),
    })
    proof = resettle.basis(resettle.ACTION, TARGET, 0, saved(before_world))
    after_world = world(groups={
        184549382: _group_block(184549382, size=before_size - 100, current=after_source_current),
        234881032: _group_block(234881032, category="civilian", size=50),
        163: _group_block(163, planet=3221225472, size=2000, current=after_target_current),
    })
    save = {"name": "after.sav", "sha256": "after", "date": save_date, "gamestate": after_world}
    return resettle.read_effect(resettle.ACTION, TARGET, 0, save,
                                {"game_date": post, "department_effect_basis": proof})


def test_equal_opposite_counters_verify():
    result = _synthetic_effect(after_source_current=RESETTLE_OUT, after_target_current=RESETTLE_IN)
    assert result["verified"] is True
    assert result["observed"]["moved"] == 100


def test_unbalanced_counters_never_verify():
    assert _synthetic_effect(after_source_current=RESETTLE_OUT)["verified"] is None
    assert _synthetic_effect(after_target_current=RESETTLE_IN)["verified"] is None


def test_moved_delta_capped_by_before_source_size():
    result = _synthetic_effect(before_size=50,
                               after_source_current=RESETTLE_OUT, after_target_current=RESETTLE_IN)
    assert result["verified"] is None


def test_vanished_counter_member_never_attributes():
    before_world = world(groups={
        184549382: _group_block(184549382, current=RESETTLE_OUT),
        234881032: _group_block(234881032, category="civilian", size=50),
        163: _group_block(163, planet=3221225472, size=1900, current=RESETTLE_IN),
    })
    proof = resettle.basis(resettle.ACTION, TARGET, 0, saved(before_world))
    after_world = world(groups={
        184549382: _group_block(184549382, size=183, current=RESETTLE_OUT),
        234881032: _group_block(234881032, category="civilian", size=50),
        # group 163 vanished entirely; the target counter is not comparable
    }, colonies={33: [184549382, 234881032], 3221225472: []})
    save = {"name": "after.sav", "sha256": "after", "date": "2215.01.02", "gamestate": after_world}
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, save,
                                  {"game_date": "2215.01.02", "department_effect_basis": proof})
    assert result["verified"] is None


def test_action_is_pending_on_declared_builds_default_off_and_not_migrated():
    row = PRODUCT_ACTIONS[resettle.ACTION]
    from iag.stellaris.execution.product_actions import WINDOWS_462
    assert row.builds == (WINDOWS_461, WINDOWS_462)
    assert not row.default_enabled and not row.managed_migrated and not row.presets
    assert row.desktop_qualification_for(WINDOWS_461) == "qualification_pending"
    assert row.quote_totals_pending_for(WINDOWS_461)
    assert row.desktop_qualification_for(WINDOWS_462) == "qualification_pending"
    assert row.quote_totals_pending_for(WINDOWS_462)
def test_february_first_move_of_new_month_succeeds(corpus):
    """The 2215.02.01 pair moves a fresh 100 with counters starting from zero."""
    proof = _proof(corpus["resettlement-feb100", "before.sav"]["gamestate"], "2215.02.01")
    assert proof["counter_sums_before"]["source"]["total"] == 0
    after = corpus["resettlement-feb100", "after.sav"]
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, after,
                                  {"game_date": "2215.02.01", "department_effect_basis": proof})
    assert result["verified"] is True
    assert result["observed"]["moved"] == 100
    assert result["observed"]["exhausted_group_transfer"] is False


def test_partial_exhausted_group_transfer_with_unexplained_counter_stays_unknown(corpus):
    """Original source -100 -> -294 and receiver +100 -> +194 cannot bind 94.

    The source is killed; neither its zero size nor the species total explains
    its anomalous -194 delta. Preserve UNKNOWN instead of inferring causality.
    """
    before = corpus["resettlement-partial94", "before.sav"]
    after = corpus["resettlement-partial94", "after.sav"]
    assert before["sha256"] == "0caa8011ea4c2cf46cd8240c3ba5d8c8ee0f73d58a538eb5574ce4bca511583f"
    assert after["sha256"] == "2f50350cb2355983d676bf92f44d8408ad9c7c102ccac6c8757b03ebfabfb1fe"
    proof = _proof(before["gamestate"], before["date"])
    assert proof["before"]["size"] == 94
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, after,
                                  {"game_date": "2215.02.01", "department_effect_basis": proof})
    assert result["verified"] is None
    assert result["reason"] == "resettlement_unconfirmed"
    assert result["observed"]["expected_amount"] == 94
    assert result["observed"]["moved"] == 94
    assert result["observed"]["counter_deltas"] == {"source": -194, "target": 94}
    assert result["observed"]["source_group_after"]["killed"] is True


def test_equal_opposite_rule_rejects_exhaustion_when_target_delta_is_wrong(corpus):
    """A killed empty source alone never proves the move: the target delta must
    equal the before size exactly."""
    proof = _proof(corpus["resettlement-partial94", "before.sav"]["gamestate"], "2215.02.01")
    gamestate = corpus["resettlement-partial94", "after.sav"]["gamestate"]
    # Undo the target counter (194 -> 100) so nothing was received at target.
    gamestate = gamestate.replace('key="GROWTH_CAT_RESETTLE"\n\t\t\tvalue=194',
                                  'key="GROWTH_CAT_RESETTLE"\n\t\t\tvalue=100', 1)
    save = {**corpus["resettlement-partial94", "after.sav"], "gamestate": gamestate}
    result = resettle.read_effect(resettle.ACTION, TARGET, 0, save,
                                  {"game_date": "2215.02.01", "department_effect_basis": proof})
    assert result["verified"] is None
