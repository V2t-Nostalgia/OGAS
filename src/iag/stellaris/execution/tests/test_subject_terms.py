from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import subject_terms as terms
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
from iag.stellaris.state.state_index import WorldStateIndex

ACTION = "negotiate_subject_agreement"
CURRENT, CHANGE, RESTRICT = terms.VALUES
TARGET = {"agreement_id": 0, "target_country_id": 8, "subject_diplomacy": CHANGE}


def game(*, current=CURRENT, proposed=None, status="active", subject=8, sender=0):
    def record(value):
        return f"""owner=0
target={subject}
active_status={status}
term_data={{discrete_terms={{ {{key=subject_diplomacy value={value}}} }} }}
"""
    offer = "" if not proposed else (
        f"{{ {terms.TAG}={{id=84 actor={sender} recipient=8 agreement={{ {record(proposed)} }} }} }}")
    return f"""country=
{{
0={{ name="Owner" }}
8=
{{
incoming_actions={{ {offer} }}
}}
9={{ name="Other" }}
}}
agreements=
{{
agreements=
{{
0=
{{
{record(current)}
}}
}}
}}
"""


def saved(text, actor=0):
    return S(actor=actor, snapshot=S(index=WorldStateIndex(text)))


def test_only_parties_can_propose_a_real_change_to_their_active_agreement():
    entry = PRODUCT_ACTIONS[ACTION]
    assert not entry.default_enabled and not entry.presets
    for actor, other in [(0, 8), (8, 0)]:
        frame = saved(game(), actor)
        rows = terms.candidates(ACTION, frame, limit=3)["candidates"]
        assert [r["parameters"]["subject_diplomacy"] for r in rows] == [CHANGE, RESTRICT]
        assert all(r["parameters"]["target_country_id"] == other for r in rows)
    with pytest.raises(ValidationError):
        entry.spec.validate_target({**TARGET, "subject_diplomacy": "unknown"})
    binding, = terms.bindings(ACTION, TARGET, 0, saved(game()).snapshot.index)
    assert binding.text_value == f"subject_diplomacy.8.0.{CHANGE}"
    for text in (game(current=CHANGE), game(status="inactive"), game(subject=9), game(proposed=CHANGE)):
        with pytest.raises(ValueError):
            terms.bindings(ACTION, TARGET, 0, saved(text).snapshot.index)
    assert not terms.candidates(ACTION, saved(game(), 9), limit=1)["candidates"]


def test_new_exact_offer_and_active_term_are_distinct():
    basis = terms.effect_basis(ACTION, TARGET, 0, saved(game()))
    def stage(after):
        result = terms.read_effect(ACTION, TARGET, 0, {
            "gamestate": after, "date": "2262.02.14", "name": "test", "sha256": "synthetic"},
            {"game_date": "2262.02.14", "department_effect_basis": basis})
        return result.get("effect_stage")
    assert stage(game(proposed=CHANGE)) == "subject_terms_proposed"
    assert stage(game(current=CHANGE)) == "subject_terms_active"
    assert not stage(game(proposed=CHANGE, sender=9))
    assert not stage(game(proposed=RESTRICT))
    assert not stage(game(current=CHANGE, subject=9))


def test_response_tracks_the_offered_value_and_direction():
    index = saved(game(proposed=CHANGE)).snapshot.index
    origin = next(terms._queue(index.optional_numeric_map("country")[8], "incoming_actions",
                               terms.TAG, 0, 8))[1]
    origin["tag"] = terms.TAG
    assert terms.response_terms(index, origin, 8) == {"current": CURRENT, "requested": CHANGE}
    active = saved(game(current=CHANGE)).snapshot.index
    assert terms.response_terms(active, origin, 8) == {"current": CHANGE, "requested": CHANGE}
    assert terms.response_terms(active, origin, 9) is None
