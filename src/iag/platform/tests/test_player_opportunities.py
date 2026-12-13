from iag.harness.contracts import AgentRole
from iag.platform.automatic_planning import PlanningBatch, SavedTargets, target_key
from iag.platform.player_opportunities import PlayerOpportunities


def test_backoff_reentry_and_rolling_limit():
    policy = PlayerOpportunities()
    target = target_key("survey_system", {"fleet_id": 1, "system_id": 3})
    key = ("survey_system", target)
    policy.observe("a", {key: 0})
    assert policy.due(10, 6, 2) == {"survey_system": {target}}
    policy.admitted(10, {"economy"}, None, True, "first")
    assert policy.due(15, 6, 2) == {}
    assert policy.due(16, 6, 2)
    policy.observe("b", {})
    policy.observe("c", {key: 0})
    assert policy.due(15, 6, 2)  # A newly idle fleet with the same destination.
    policy.admitted(15, {"economy"}, None, True, "second")
    policy.observe("d", {key: 1})
    assert policy.due(21, 6, 2) == {}
    assert policy.due(22, 6, 2) == {"survey_system": {target}}
    assert policy.due(22, 6, 0) == {}


def test_annual_review_only_covers_the_admitted_department():
    policy = PlayerOpportunities()
    ship = "build_ship", target_key("build_ship", {"queue": 3})
    science = "survey_system", target_key("survey_system", {"fleet_id": 1, "system_id": 6})
    policy.observe("first", {ship: 0, science: 0})
    policy.admitted(10, {"military"}, None, False, "annual")
    assert policy.due(10, 6, 2) == {science[0]: {science[1]}}
    policy.admitted(10, {"economy"}, {science[0]: {science[1]}}, True, "trigger")
    policy.observe("next", {ship: 1, science: 0})
    assert not policy.due(10, 6, 2)  # Same month, another save.
    assert policy.due(11, 6, 2) == {ship[0]: {ship[1]}}


def test_saved_offer_matches_full_target_parameters():
    target = {"fleet_id": 1, "system_id": 6}
    action = "survey_system"
    batch = PlanningBatch("a", "b", "c", 0, {}, None, 0, (), (),
                          trigger_actions={action}, triggers={action: {target_key(action, target)}})
    saved = SavedTargets(batch, {action})
    assert saved._matches_trigger(action, target)
    assert not saved._matches_trigger(action, {**target, "system_id": 7})
    assert not saved._matches_trigger(action, {**target, "fleet_id": 4})


def test_expiry_reopens_unfinished_role_on_next_save_only():
    policy = PlayerOpportunities()
    ship = "build_ship", target_key("build_ship", {"queue": 3})
    survey = "survey_system", target_key("survey_system", {"fleet_id": 1, "system_id": 6})
    evidence = {ship: 1, survey: 0}
    batch = PlanningBatch("first", "scope", "session", 0, {"snapshot_id": "jan"}, None, 0, (), (),
                          plans={AgentRole.MILITARY: object()})
    policy.observe(("jan", frozenset()), evidence)
    policy.admitted(10, {"economy", "military"}, None, False, batch.id)
    policy.expired(batch)
    assert not policy.due(10, 6, 2)
    policy.observe(("feb", frozenset()), evidence)
    assert policy.due(11, 6, 2) == {survey[0]: {survey[1]}}
