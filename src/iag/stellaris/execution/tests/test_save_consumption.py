"""R-36: a consumed pending item is not a verified positive effect."""
from pathlib import Path
from unittest.mock import Mock
import os
import pytest

from iag.stellaris.execution import managed_pending_product as pending
from iag.stellaris.execution.save_consumption import first_automatic_save
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore, CapabilityPhase
from iag.stellaris.execution.broker import NativeRuntimeBackend
from iag.stellaris.execution.tests.test_native_capabilities import candidate, context, receipt, validation
from iag.stellaris.state.state_index import WorldStateIndex


def test_first_engine_autosave_is_selected_even_if_observed_late(tmp_path):
    first, later, manual = [tmp_path / name for name in ("autosave_1.sav", "autosave_2.sav", "manual.sav")]
    for n, path in enumerate((first, later, manual), 10):
        path.touch()
        os.utime(path, (n, n))
    assert first_automatic_save({"path": first, "sha256": "first"}, 9) == "first"
    assert first_automatic_save({"path": later, "sha256": "later"}, 9) is None
    assert first_automatic_save({"path": manual, "sha256": "manual"}, 9) is None


def world(incoming="", agreement="no"):
    from textwrap import indent
    def country(other, inbox=""):
        return ("incoming_actions={\n" + indent(inbox, "\t") + "\n}\n"
                "relations_manager={\n\trelation={\n\t\tcountry=" + str(other) +
                "\n\t\tcommercial_pact=" + agreement + "\n\t}\n}\n")
    return ("country=\n{\n\t9=\n\t{\n" + indent(country(0, incoming), "\t\t") +
            "\t}\n\t0=\n\t{\n" + indent(country(9), "\t\t") + "\t}\n}")


@pytest.mark.parametrize("change,expected", [
    ({}, True), ({"first_automatic_save_sha256": "other"}, None),
    ({"native_post": {"request_id": "one", "count": 2, "known_reply": True}}, None),
    ({"native_post": {"request_id": "one", "count": 1, "known_reply": False}}, None),
    ({"date": "2255.08.01"}, None), ({"agreement": "yes"}, None),
])
def test_refusal_requires_unexpired_origin_first_auto_and_one_known_post(change, expected):
    target = {"pending_action_id": 100, "accept": False}
    incoming = '{\naction_form_commercial_pact={\nid=100\nactor=0\nrecipient=9\ntimeout="2255.08.01"\n}\n}'
    before = pending.measure("respond_to_diplomatic_action", target, 9, WorldStateIndex(world(incoming)))
    assert before is not None
    save = {"gamestate": world(agreement=change.get("agreement", "no")), "name": "autosave.sav",
            "sha256": "first", "date": change.get("date", "2255.07.01")}
    posted = {"game_date": "2255.06.02", "department_effect_basis": {"before": before},
              "first_automatic_save_sha256": "first",
              "native_post": {"request_id": "one", "count": 1, "known_reply": True},
              **{k: v for k, v in change.items() if k not in {"date", "agreement"}}}
    evidence = pending.read_effect("respond_to_diplomatic_action", target, 9, save, posted)
    assert evidence["verified"] is expected
    if expected:
        assert evidence["settlement_tier"] == "consumption_verified"
        assert evidence["expected"] == target


def test_federation_law_change_without_saved_own_vote_does_not_prove_this_vote(monkeypatch):
    target = {"pending_action_id": 100, "support": True}
    before = {"federation_id": 1, "own_vote": "neutral", "proposal_present": True,
              "origin": {"tag": "action_vote_for_federation_law", "law": "new"},
              "laws": {"category": "old"}}
    after = {**before, "own_vote": None, "proposal_present": False, "laws": {"category": "new"}}
    monkeypatch.setattr(pending, "measure", lambda *a: after)
    evidence = pending.read_effect("vote_on_diplomatic_action", target, 9,
        {"gamestate": "", "name": "after.sav", "sha256": "x", "date": "2255.07.01"},
        {"game_date": "2255.06.02", "department_effect_basis": {"before": before}})
    assert evidence["verified"] is None


def test_lower_tier_closes_request_without_promoting_contract_and_survives_public_projection(tmp_path):
    cap = candidate()
    cap = cap.model_copy(update={"target": {"open_event_id": 17, "option_index": 0},
                                "tool": cap.tool.model_copy(update={"action_type": "select_event_option"})})
    ledger = tmp_path / "ledger.sqlite3"
    store = NativeCapabilityStore(ledger, context())
    store.validated(cap, validation(cap))
    store.reserve("one", cap, 0, cap.target)
    posted = receipt(cap)
    posted.update(executed=False, postcondition_verified=False, effect_query=False,
                  execution_dispatch_observed=False)
    store.finish("one", cap, posted)
    save = {"verified": True, "settlement_tier": "consumption_verified",
            "expected": cap.target, "save_sha256": "first", "settlement_summary": "存档只能确认提议已被消费"}
    result = store.finish_from_save("one", cap, save)
    assert store.pending() == ()
    assert store.get(cap.candidate_id).phase == CapabilityPhase.NATIVE_VALID
    assert result.evidence["capability_phase"] == "consumption_verified"
    normalized = NativeRuntimeBackend._normalize(result)
    assert normalized.status == "consumed_by_save"
    assert normalized.evidence["outcome_tier"] == "consumption_verified"
    from iag.platform.byoa import BYOAService
    saved = NativeCapabilityStore.saved_receipts(ledger, ("one", "unknown"))
    assert tuple(saved) == ("one",)
    assert saved["one"]["evidence"]["capability_phase"] == "consumption_verified"
    public = BYOAService(Mock())._public_receipt({"payload": {"native_id": "one", "ledger": str(ledger),
        "request_id": "public", "action_type": cap.tool.action_type}, "result": None})
    assert public["outcome_tier"] == "consumption_verified" and public["state"] == "consumed"
    assert public["confirmed_by_save"] is False and public["consumption_confirmed_by_save"] is True


@pytest.mark.parametrize("known,first,expected", [(True, True, True), (False, True, None), (True, False, None)])
def test_managed_event_without_visible_effect_retains_exact_saved_selection(known, first, expected):
    from iag.stellaris.execution.department_save_effects import read_department_effect
    from iag.stellaris.execution.event_save_effects import measure_event_choice
    before = WorldStateIndex('country={9={name="x"}}\nplayer_event={id=17 event="colony.5" country=9 scope={type=country id=9}}')
    after = ('country={9={name="x"}}\nopen_player_event_selection_history={selected={{player_event=17 human=-1 option=0}}}')
    target = {"open_event_id": 17, "option_index": 0}
    proof = {"event_key": "colony.5", "human_id": -1, "managed_empire": True}
    basis = {**proof, "before": measure_event_choice(target, 9, before, before.numeric_map("country")[9], proof)}
    evidence = read_department_effect("select_event_option", target, 9,
        {"gamestate": after, "name": "autosave.sav", "sha256": "first", "date": "2255.07.01"},
        {"game_date": "2255.06.02", "department_effect_basis": basis,
         "first_automatic_save_sha256": "first" if first else "other",
         "native_post": {"request_id": "event-post-one", "count": 1, "known_reply": known}})
    assert evidence["verified"] is expected
    if expected:
        assert evidence["settlement_tier"] == "consumption_verified"
        assert evidence["expected"] == target
