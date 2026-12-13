from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import subject_relationship as subject
from iag.stellaris.execution.native_runtime import NativeDiplomaticAcceptance
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
from iag.stellaris.state.state_index import WorldStateIndex


def state(*, overlord="0", status="active", pending="", agreement=True, agreement_target=8):
    link = f"overlord={overlord}" if overlord is not None else ""
    record = f"""44=
{{
owner=0
target={agreement_target}
active_status={status}
term_data={{can_subject_be_integrated=no}}
}}
""" if agreement else ""
    return f"""country=
{{
0=
{{
name="Overlord"
incoming_actions={{{pending}}}
}}
8=
{{
name="Subject"
{link}
}}
9=
{{
name="Other"
}}
}}
agreements=
{{
agreements=
{{
{record}
}}
}}
"""


def target(operation="release_subject", **changes):
    return {"operation": operation, "target_country_id": 8, "agreement_id": 44, **changes}


def saved(text, owner=0):
    return S(snapshot=S(index=WorldStateIndex(text)), actor=owner)


def receipt(before, after, parameters=None, owner=0, basis_changes=None):
    parameters = parameters or target()
    basis = subject.effect_basis(subject.ACTION, parameters, owner, saved(before, owner))
    basis.update(basis_changes or {})
    posted = {"game_date": "2262.02.14", "department_effect_basis": basis}
    return PRODUCT_ACTIONS[subject.ACTION].read_effect(
        parameters, owner, {"gamestate": after, "name": "after.sav", "sha256": "after",
                            "date": "2262.02.14"}, posted)


def test_descriptor_and_exact_schema_preserve_normal_authorization_path():
    entry = PRODUCT_ACTIONS[subject.ACTION]
    assert entry.builds == (WINDOWS_462,)
    assert entry.default_enabled is False and entry.presets == ()
    assert entry.route == "windows_department" and entry.actor_field == "diplomatic_proposal"
    assert entry.declared_risk == "destructive_state_change"
    assert entry.native_resource_quote
    assert entry.spec.validate_target(target()).model_dump(mode="json") == target()
    for invalid in (target(agreement_id=-1), target(target_country_id=0xFFFFFFFF),
                    target("integrate_subject"), target(extra=True)):
        with pytest.raises(ValidationError):
            entry.spec.validate_target(invalid)


def test_saved_agreement_candidates_belong_only_to_the_two_parties():
    assert subject.candidates(subject.ACTION, saved(state()), limit=5)["candidates"][0]["parameters"] == target()
    ask = target("ask_to_be_released_subject", target_country_id=0)
    rows = subject.candidates(subject.ACTION, saved(state(), 8), limit=5)
    assert [r["parameters"] for r in rows["candidates"]] == [ask]
    assert not subject.candidates(subject.ACTION, saved(state(), 9), limit=5)["candidates"]
    assert not subject.candidates(subject.ACTION, saved(state()), limit=5,
                                  where={"operation": "ask_to_be_released_subject"})["candidates"]
    assert subject.candidates(subject.ACTION, saved(state()), limit=0)["truncated"]


@pytest.mark.parametrize("text,parameters,owner", [
    (state(), target(target_country_id=0), 0),
    (state(), target(agreement_id=45), 0),
    (state(), target(target_country_id=9), 0),
    (state(status="inactive"), target(), 0),
    (state(overlord="9"), target(), 0),
    (state(agreement=False), target(), 0),
    (state(), target(), 9),
])
def test_unrelated_stale_or_inactive_agreements_never_reach_native(text, parameters, owner):
    assert not subject.candidates(subject.ACTION, saved(text, owner), limit=1,
                                  target=parameters)["candidates"]
    with pytest.raises(ValueError, match="exact active subject agreement"):
        subject.bindings(subject.ACTION, parameters, owner, WorldStateIndex(text))


@pytest.mark.parametrize("operation,owner,counterpart", [
    ("release_subject", 0, 8), ("ask_to_be_released_subject", 8, 0),
])
def test_binding_uses_engine_factory_selector_and_implicit_bound_actor(operation, owner, counterpart):
    parameters = target(operation, target_country_id=counterpart)
    binding, = subject.bindings(subject.ACTION, parameters, owner, WorldStateIndex(state()))
    assert (binding.field, binding.storage_kind, binding.text_value) == (
        "action", "diplomatic_proposal", f"action_{operation}.{counterpart}")


def test_release_receipt_uses_only_the_declared_independence_effect():
    assert receipt(state(), state(overlord=None))["effect_stage"] == "subject_released"
    assert receipt(state(), state(overlord="4294967295", agreement=False))["verified"]
    assert receipt(state(), state(overlord=None, agreement=False))["verified"]
    assert receipt(state(), state())["verified"] is None
    # Agreement deletion, transfer to another overlord and prior independence do
    # not prove a release by this scoped action.
    assert receipt(state(), state(agreement=False))["verified"] is None
    assert receipt(state(), state(overlord="9"))["verified"] is None
    assert receipt(state(overlord=None), state(overlord=None))["verified"] is None
    assert receipt(state(), state(overlord=None, agreement_target=9))["verified"] is None


def test_release_request_is_separate_from_effective_independence():
    parameters = target("ask_to_be_released_subject", target_country_id=0)
    incoming = "12={action_ask_to_be_released_subject={id=12 actor=8 recipient=0 timeout=2263.01.01}}"
    pending = receipt(state(), state(pending=incoming), parameters, 8)
    assert pending["effect_stage"] == "release_request_observed"
    assert pending["observed"]["after"]["current_overlord"] == 0
    assert receipt(state(pending=incoming), state(pending=incoming), parameters, 8)["verified"] is None
    assert receipt(state(), state(overlord=None), parameters, 8)["effect_stage"] == "subject_released"
    wrong = incoming.replace("actor=8", "actor=9")
    assert receipt(state(), state(pending=wrong), parameters, 8)["verified"] is None
    # A unilateral release cannot claim success from a queued request.
    assert receipt(state(), state(pending=incoming))["verified"] is None


@pytest.mark.parametrize("changes", [{"owner": 9}, {"target": target(agreement_id=45)}, {"before": None}])
def test_receipt_requires_matching_pre_submit_provenance(changes):
    assert receipt(state(), state(overlord=None), basis_changes=changes)["verified"] is None


def test_native_quote_keeps_eligibility_acceptance_and_resource_unknown_separate():
    validation = S(native_is_valid=False, native_reason="Must be at peace", reason="native_predicate",
                   native_diplomatic_acceptance=NativeDiplomaticAcceptance(total=1000, factors="Trust: +20\n"))
    quote = subject.quote(target("ask_to_be_released_subject"), validation)
    assert quote == {"eligible": False, "eligibility_reason": "Must be at peace",
                     "acceptance": {"status": "current_engine", "total": 1000, "factors": ["Trust: +20"]}}
    assert subject.quote(target(), validation)["acceptance"]["status"] == "not_applicable"
    validation.native_diplomatic_acceptance = None
    assert subject.quote(target("ask_to_be_released_subject"), validation)["acceptance"]["status"] == "unknown"


@pytest.mark.parametrize("operation,actor,other", [
    ("demand_subjugation", 0, 8), ("ask_to_become_subjugated", 8, 0),
])
def test_subject_offer_direction_and_distinct_receipt_stages(operation, actor, other):
    party = 'name="Overlord"' if actor == 0 else 'name="Subject"'
    text = state(overlord=None, agreement=False).replace(
        party, party + f"\nrelations_manager={{relation={{country={other} contact=yes}}}}")
    target = {"operation": operation, "target_country_id": other}
    action = subject.PROPOSE
    entry = PRODUCT_ACTIONS[action]
    assert not entry.default_enabled and not entry.presets
    assert subject.candidates(action, saved(text, actor), limit=1, target=target)["candidates"]
    assert not subject.candidates(action, saved(state(), actor), limit=1, target=target)["candidates"]
    binding, = subject.bindings(action, target, actor, WorldStateIndex(text))
    assert binding.text_value == f"action_{operation}.{other}"
    with pytest.raises(ValueError, match="authorized action"):
        subject.bindings(subject.ACTION, target, actor, WorldStateIndex(text))
    basis = subject.effect_basis(action, target, actor, saved(text, actor))
    posted = {"game_date": "2262.02.14", "department_effect_basis": basis}

    def check(after):
        return entry.read_effect(target, actor, {"gamestate": after, "name": "after.sav",
            "sha256": "after", "date": "2262.02.14"}, posted)

    pending = f"action_{operation}={{id=18 actor={actor} recipient={other}}}"
    after = text.replace('incoming_actions={}', '') if other == 0 else text
    after = after.replace('name="Subject"' if other == 8 else 'name="Overlord"',
                          f"incoming_actions={{{pending}}}")
    assert check(after)["effect_stage"] == "subject_proposal_observed"
    assert check(state())["effect_stage"] == "subject_agreement_active"
    assert check(after.replace("actor=", "other="))["verified"] is None
    assert check(state(overlord="9"))["verified"] is None
    assert check(text)["verified"] is None


@pytest.mark.parametrize("operation,actor,other", [
    ("demand_subjugation", 0, 8), ("ask_to_become_subjugated", 8, 0),
])
def test_accepting_subject_offer_requires_a_new_active_agreement_in_right_direction(operation, actor, other):
    from iag.stellaris.execution import managed_pending_product as pending

    def game(text, offer=""):
        for name, country, counterpart in (("Subject", 8, 0), ("Overlord", 0, 8)):
            link = f"relations_manager={{relation={{country={counterpart} contact=yes}}}}"
            if country == other:
                link += f"\nincoming_actions={{{offer}}}"
            text = text.replace('incoming_actions={}', '').replace(f'name="{name}"', link)
        return text

    op = "respond_to_diplomatic_action"
    parameters = {"pending_action_id": 42, "accept": True}
    offer = f"{{action_{operation}={{id=42 actor={actor} recipient={other}}}}}"
    basis = pending.effect_basis(op, parameters, other, saved(game(state(agreement=False), offer), other))
    for after, verified in ((state(), True), (state(status="inactive"), None), (state(agreement_target=9), None)):
        result = pending.read_effect(op, parameters, other, {
            "gamestate": game(after), "name": "test", "sha256": "synthetic", "date": "2262.02.14"},
            {"game_date": "2262.02.14", "department_effect_basis": basis})
        assert result["verified"] is verified
