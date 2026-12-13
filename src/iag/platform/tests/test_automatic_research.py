from types import SimpleNamespace

from iag.harness.calendar import GameDate
from iag.harness.contracts import AgentRole
from iag.platform.automatic_planning import SavedTargets, automatic_review_instruction
from iag.platform.automatic_research import observe_research_slots, read_research_sample, refill_forecast


def test_live_special_project_keeps_a_slot_occupied_and_unknown_is_not_empty():
    assert observe_research_slots({}) is None
    assert observe_research_slots({"research_state": [{"area": 3, "technology": "outside"}]}) is None
    assert observe_research_slots({"research_state": [
        {"area": 0, "technology": "tech_current"}, {"area": 1, "special_project_id": 28},
    ]}) == {"physics": ("tech_current",), "society": (None,), "engineering": ()}


def test_forecast_uses_observed_progress_rate_and_elapsed_live_days():
    rules = SimpleNamespace(definition_facts=lambda *_: {"facts": [
        {"metric": "base_research_cost", "value": 1000, "condition": "definition declaration", "quality": "known"},
    ]})
    snapshot = {"game_date": "2200.03.01", "domains": {"economy": {
        "country": {"monthly_balance": {"physics_research": 60}},
    }}}
    sample = {"physics": ("tech_current", 720)}
    prior = (GameDate.parse("2200.02.01"), {"physics": ("tech_current", 600)})
    date = GameDate.parse("2200.03.11")
    assert refill_forecast(rules, snapshot, sample, prior, "physics", date) == 60
    assert refill_forecast(rules, snapshot, sample, None, "physics", date) == 130


def test_rejected_runtime_sample_records_that_the_bound_request_was_sent():
    identity = {"world_identity": "world", "process_id": 17, "country_id": 1, "game_date": 22300101}
    context = {**identity, "pid": 17, "instance_id": "instance", "token": "token"}
    client = SimpleNamespace(
        session_identity=lambda **_: identity,
        research_session=lambda **_: SimpleNamespace(outcome=SimpleNamespace(value="rejected"),
                                                     detail="research_stale_identity_or_date"),
    )

    slots, sample = read_research_sample(client, context)

    assert slots is None
    assert (sample["sent"], sample["outcome"], sample["reason"]) == (
        True, "rejected", "research_stale_identity_or_date")
    assert sample["elapsed_seconds"] >= 0


def test_lookahead_prompt_and_offers_describe_a_successor_after_an_occupied_slot():
    batch = SimpleNamespace(
        observation={"domains": {"research": {"fields": {"physics": {
            "slot_status": "occupied",
            "legal_candidate_ids": ["tech_now", "tech_draw", "tech_stable"],
            "always_available": ["tech_stable", "tech_already_known"],
        }}}}},
        trigger_actions=frozenset({"start_research"}), triggers={"start_research": {"physics"}},
        refill_for=("physics", "tech_now"), discarded_research=None, rejections={}, offers={}, revalidation_feedback=[],
    )
    prompt = automatic_review_instruction(batch, AgentRole.ECONOMY)
    assert "working on tech_now" in prompt and "expected to be occupied" in prompt
    assert "Choose its successor for after it finishes" in prompt and "Newly empty fields" not in prompt
    offers = SavedTargets(batch, batch.trigger_actions).read(
        "economy_governance__inspect_saved_targets", {"action_type": "start_research"})["instances"]
    assert [(row["parameters"]["technology_id"], row["always_available_in_save"]) for row in offers] == [
        ("tech_stable", True), ("tech_draw", False),
    ]
    batch.refill_for = ("physics", None)
    assert "has just become empty" in automatic_review_instruction(batch, AgentRole.ECONOMY)
