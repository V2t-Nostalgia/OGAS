from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import system_claims as claims
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
from iag.stellaris.state.state_index import WorldStateIndex


def state(level=0, other=8):
    records = f"{{ owner=0 claims={level} date=2200.01.01 }}" if level else ""
    return WorldStateIndex(f"""
country={{
0={{type=default}}
1={{type=default}}
}}
galactic_object={{ 4={{ claims={{ {records} {{ owner=1 claims={other} date=2200.01.01 }} }} }} }}
""")


def save(index):
    return {"gamestate": index.text, "name": "test", "sha256": "synthetic", "date": "2200.01.01"}


@pytest.mark.parametrize("action", ["add_system_claim", "remove_system_claim"])
def test_exact_claim_contract_and_authority(action):
    entry = PRODUCT_ACTIONS[action]
    target = entry.spec.validate_target({"system_id": 4, "claim_count": 2}).model_dump(mode="json")
    binding, = claims.bindings(action, target, 0, state(3))
    assert binding.text_value == f"{'claim_add' if action == claims.ADD else 'claim_remove'}.4.2"
    assert claims.claim_level(state(3), 4, 0) == 3
    assert claims.claim_level(state(3), 4, 1) == 8
    assert not entry.default_enabled and not entry.presets
    assert entry.builds == (WINDOWS_462,)
    assert entry.desktop_qualification_for(WINDOWS_462) == "qualification_pending"
    for change in ({"claim_count": 0}, {"claim_count": -1}, {"claim_count": True},
                   {"system_id": 0xFFFFFFFF}, {"country_id": 1}):
        with pytest.raises(ValidationError):
            entry.spec.validate_target({**target, **change})
    with pytest.raises(ValueError):
        claims.bindings(action, target, 9, state(3))


@pytest.mark.parametrize(("action", "start", "end"), [
    ("add_system_claim", 0, 2), ("remove_system_claim", 3, 1), ("remove_system_claim", 2, 0),
])
def test_only_the_declared_actor_system_and_delta_confirm(action, start, end):
    target = {"system_id": 4, "claim_count": 2}
    basis = claims.effect_basis(action, target, 0, NS(snapshot=NS(index=state(start))))
    posted = {"game_date": "2200.01.01", "department_effect_basis": basis}
    assert claims.read_effect(action, target, 0, save(state(end, other=19)), posted)["verified"] is True
    assert claims.read_effect(action, target, 0, save(state(start, other=19)), posted)["verified"] is None
    assert claims.read_effect(action, {**target, "system_id": 7}, 0, save(state(end)), posted)["verified"] is None
    assert claims.read_effect(action, target, 1, save(state(end)), posted)["verified"] is None


def test_remove_requires_enough_current_claims_and_unknown_system_is_not_zero():
    target = {"system_id": 4, "claim_count": 2}
    with pytest.raises(ValueError):
        claims.bindings("remove_system_claim", target, 0, state(1))
    assert claims.claim_level(state(), 7, 0) is None
