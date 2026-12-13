import pytest
from iag.stellaris.execution import managed_pending_product as pending
from iag.stellaris.execution.pending_message_facts import messages
from iag.stellaris.execution.tests.test_save_consumption import world
from iag.stellaris.state.state_index import WorldStateIndex

ORIGIN = {"tag": "action_form_commercial_pact", "actor": "0", "recipient": "9", "id": "100"}
TARGET = {"pending_action_id": 100, "accept": False}


def message(*, id=100, actor=0, recipient=9, response="decline", expiry=False):
    wrapper = "diplomatic_action_3rd_party" if expiry else "diplomatic_response"
    localization = "ACTION_FORM_COMMERCIAL_PACT_PROPOSAL_FAILED_ACTOR" if expiry else "TITLE"
    return ('\nmessage={\n type=DIPLO_ACTION_FORM_COMMERCIAL_PACT\n localization=' + localization +
            '\n date="2255.07.01"\n ' + wrapper +
            '={action_form_commercial_pact={type=' + response + ' actor=' + str(actor) +
            ' recipient=' + str(recipient) + ' id=' + str(id) + '}}\n}\n')


@pytest.mark.parametrize("changes,matched", [({}, True), ({"id":101}, False),
    ({"actor":1}, False), ({"recipient":10}, False)])
def test_engine_message_join_requires_full_nonce_and_both_countries(changes, matched):
    found = messages(WorldStateIndex(message(**changes)), TARGET, 9, ORIGIN)
    assert bool(found) is matched
    if matched:
        assert found[0]["response"] == "decline"


@pytest.mark.parametrize("expiry,prior,expected", [(False, False, True), (False, True, None), (True, False, False)])
def test_new_refusal_message_is_effect_but_expiry_and_old_messages_are_not(expiry, prior, expected):
    incoming = '{action_form_commercial_pact={id=100 actor=0 recipient=9 timeout="2255.08.01"}}'
    left = world(incoming) + (message(expiry=expiry) if prior else "")
    right = world() + message(expiry=expiry)
    before = pending.measure("respond_to_diplomatic_action", TARGET, 9, WorldStateIndex(left))
    evidence = pending.read_effect("respond_to_diplomatic_action", TARGET, 9,
        {"gamestate": right, "date":"2255.07.01", "name":"after.sav", "sha256":"after"},
        {"game_date":"2255.06.01", "department_effect_basis":{"before":before}})
    assert evidence["verified"] is expected
    if expiry:
        assert evidence["reason"] == "managed_pending_expired_without_answer"
