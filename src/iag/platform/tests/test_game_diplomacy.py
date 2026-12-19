from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest

from iag.platform.game_diplomacy import GameDiplomacy, Operation, PROPOSE, RESPOND, response_status
from iag.platform.bridge import BridgeService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.store import PlatformStore
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.mark.parametrize(("evidence", "state", "phase", "verified"), [
    (None, "provisional_pending_save", "accepted", None),
    ({"verified": None}, "provisional_pending_save", "accepted", None),
    ({"verified": True, "settlement_tier": "consumption_verified"}, "provisional_pending_save", "accepted", None),
    ({"verified": True}, "confirmed_by_save", "verified", True),
    ({"verified": False}, "effect_refuted_by_save", "failed", False),
])
def test_manual_event_evidence_scoped_by_player_run_and_application(evidence, state, phase, verified):
    payload = {"origin": "desktop_game_diplomacy", "application_id": "event_choices",
               "action_type": "select_event_option", "target": {"open_event_id": 676, "option_index": 0}}
    row = {"request_id": "manual", "created_at": "now", "state": "accepted", "payload": payload,
           "result": {"accepted": True, "run_id": "r"}}
    rows = [row, {**row, "request_id": "wrong", "payload": {**payload, "application_id": "etc"}},
            {**row, "request_id": "unresolved", "state": "uncertain"}]
    saves = {} if evidence is None else {"r": {"evidence": {"save_evidence": {
        **evidence, "save_date": "2261.01.05", "save_sha256": "b" * 64, "save_name": "private.sav"}}}}
    service = S(session_id="current", _desktop_native=False, store=S(executions=Mock(return_value=rows)),
                desktop_receipt_evidence=Mock(return_value=saves))
    bridge = BridgeService(service)
    bridge.require_player = lambda: 0
    event, wrong, unresolved = bridge.executions()["executions"]
    service.store.executions.assert_called_once_with("current", 0, limit=50)
    service.desktop_receipt_evidence.assert_called_once_with(0, {"event_choices": ["r"]})
    assert (event["raw_state"], event["phase"], event["native_effect_verified"]) == (state, phase, verified)
    assert event["arguments"]["option_index"] == 0
    assert "save_name" not in event["save_evidence"]
    assert event["receipt"] == row["result"]
    assert "save_evidence" not in wrong and unresolved["phase"] == "uncertain"


def test_notifications_distinguish_a_delivered_reply_from_a_filing_decision():
    from iag.platform.ui_messages import event_messages

    def project(kind, **payload):
        event = BridgeService(None)._project_event(dict(id=4, country_id=0, created_at="now", kind=kind, payload=payload))
        return event_messages(event, payload, kind)

    archive = project("diplomatic_mail_archived", mail_id="a", archived=True)
    incomplete = project("diplomatic_mail_settled", mail_id="b")
    delivered = project("diplomatic_mail_settled", mail_id="c", reply_id="response", received_event_id="event")
    assert archive["_messages"]["title"]["key"] == "obs.diplomatic_mail_archived"
    assert incomplete["_messages"]["title"]["key"] != "obs.replyDelivered"
    assert delivered["_messages"]["title"]["key"] == "obs.replyDelivered"
    assert delivered["refs"]["received_event_id"] == "event"
    for stage in ["sent", "awaiting_reply", "established", "declined", "outcome_unknown", "ended"]:
        event = project("proposal_observed", run_id="run", submitted="2281.04.02", stage=stage,
                        target={"target_country_id": 0, "proposal": "embassy"})
        assert event["_messages"]["title"]["key"] == "obs." + stage
        assert event["_messages"]["detail"]["params"]["id"] == 0


def test_manual_diplomacy_and_local_byoa_share_scoped_save_projection():
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

    rows, saves, requests = [], {}, {}
    for action, extra, status in [
            ("set_galactic_proposal_stance", {}, None), ("withdraw_galactic_proposal", {}, None),
            ("change_diplomatic_relationship", {"effect_stage": "insult_observed"}, None),
            ("gather_spy_network_information", {}, None), ("establish_spy_network", {}, None),
            (PROPOSE, {"effect_stage": "proposal_sent"}, "sent"),
            (PROPOSE, {"effect_stage": "relationship_observed"}, "accepted"),
            (RESPOND, {"settlement_tier": "consumption_verified"}, "consumed")]:
        run = "r-" + str(len(rows))
        app = PRODUCT_ACTIONS[action].application
        requests.setdefault(app, []).append(run)
        payload = {"origin": "desktop_game_diplomacy", "application_id": app, "action_type": action}
        rows.append({"request_id": run, "created_at": "now", "state": "accepted", "payload": payload,
                     "result": {"accepted": True, "run_id": run}, "expected": status})
        saves[run] = {"evidence": {"save_evidence": {"save_date": "2261.04.01", "verified": True, **extra}}}
    external = {"action_type": "change_diplomatic_relationship", "native_id": "other",
                "galaxy_uuid": "ours", "execution_scope": {"kind": "local_player", "campaign_id": "current",
                                                            "identity": {"country_id": 0}}}
    for key, galaxy in [("byoa-current", "ours"), ("byoa-stale", "different")]:
        rows.append({"request_id": key, "created_at": "now", "state": "accepted_unverified",
                     "payload": {**external, "galaxy_uuid": galaxy}, "result": {}})
    requests[PRODUCT_ACTIONS[external["action_type"]].application].append("other")
    saves["other"] = {"evidence": {"save_evidence": {"verified": True}}}
    service = S(session_id="current", _desktop_native=False, store=S(executions=Mock(return_value=rows)),
                desktop_receipt_evidence=Mock(return_value=saves), _observed_galaxy_uuid=lambda: "ours")
    bridge = BridgeService(service)
    bridge.require_player = lambda: 0
    *manual, current, stale = bridge.executions()["executions"]
    service.desktop_receipt_evidence.assert_called_once_with(0, requests)
    for entry, original in zip(manual, rows):
        assert entry["save_evidence"].get("response_status") == original["expected"]
        assert entry["save_evidence"]["save_date"] == "2261.04.01"
        assert entry["phase"] == ("accepted" if original["expected"] == "consumed" else "verified")
    assert current["raw_state"] == "confirmed_by_save"
    assert "save_evidence" not in stale


def test_local_agent_merge_receipt_exposes_survivor_and_ship_counts_only():
    def counts(one, two):
        return {"fleets": {"0": {"ships": one}, "12": {"ships": two}}}

    payload = {"action_type": "merge_fleets", "native_id": "merge", "galaxy_uuid": "ours",
               "execution_scope": {"kind": "local_player", "campaign_id": "current", "identity": {"country_id": 0}}}
    row = {"request_id": "byoa-merge", "created_at": "now", "state": "accepted_unverified",
           "payload": payload, "result": {}}
    evidence = {"verified": True, "expected": {"fleet_id": 0, "other_fleet_id": 12},
                "surviving_fleet_id": 0, "consumed_fleet_ids": [12],
                "observed": {"before": counts([1], [2, 3]), "after": counts([1, 2, 3], [])}}
    service = S(session_id="current", _desktop_native=False, store=S(executions=Mock(return_value=[row])),
                desktop_receipt_evidence=Mock(return_value={"merge": {"evidence": {"save_evidence": evidence}}}),
                _observed_galaxy_uuid=lambda: "ours")
    bridge = BridgeService(service)
    bridge.require_player = lambda: 0
    saved = bridge.executions()["executions"][0]["save_evidence"]
    assert saved["surviving_fleet_id"] == 0 and saved["consumed_fleet_ids"] == [12]
    assert saved["participant_ship_counts"] == {"0": {"before": 1, "after": 3}, "12": {"before": 2, "after": 0}}
    assert "observed" not in saved


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    store = PlatformStore(tmp_path / "platform.sqlite3")
    adapter = Mock()
    service = S(session_id="campaign", store=store, observations=S(game_date="2260.01.01", snapshot=None,
                                                                 display_name=Mock(return_value=None)),
                autonomous_domain_allowed=Mock(return_value=(True, None)), require_scope=Mock(),
                native_ports=S(adapters={"etc": adapter}),
                desktop_receipt_evidence=Mock(return_value={}),
                submit=Mock(return_value={"accepted": True, "run_id": "native-run"}))
    bridge = S(service=service, identity=lambda: {"verified": True, "session_id": "campaign", "country_id": 0})
    game = GameDiplomacy(bridge)
    operation = Operation("embassy", "proposals", PROPOSE, {"proposal": "embassy"},
                          ({"name": "target_country_id"},))
    execution = {"reason": None, "paused": True, "actions": [
        {"action_type": PROPOSE, "supported": True, "granted": True,
         "capability": {"qualification": "edition"}}]}
    monkeypatch.setattr(game, "_state", lambda *_: (execution, {}, {"available": False, "items": []}, [operation]))
    inspect = Mock(return_value={"instances": [{"instance_id": "offer"}], "rejected": []})
    monkeypatch.setattr("iag.platform.game_diplomacy.query_native_actions", inspect)
    yield game, service, inspect
    store.db.close()


def test_diplomacy_view_localizes_pending_titles_and_resolution_choices_without_changing_keys(workspace, monkeypatch):
    game, service, inspect = workspace
    key = "resolution_greatergood_workers_rights"
    service.observations.display_name.side_effect = {
        key: "工人权利",
        "ACTION_OFFER_RESEARCH_AGREEMENT_TITLE": "科研协定提议",
    }.get
    operation = Operation("propose_galactic_resolution", "community", "propose_galactic_resolution",
                          {"target": None}, ({"name": "definition", "type": "choice",
                                             "options": [{"value": key, "label": key}]},))
    execution = {"reason": None, "paused": True, "actions": [
        {"action_type": operation.action, "supported": False, "granted": False, "capability": {}}]}
    pending = {"available": True, "items": [
        {"id": "one", "kind": "response", "title": "action_offer_research_agreement"},
        {"id": "two", "kind": "community", "title": key},
        {"id": "three", "kind": "community", "title": "resolution_untranslated"},
    ]}
    monkeypatch.setattr(game, "_state", lambda *_: (execution, {}, pending, [operation]))
    view = game.view(locale="zh-CN")
    assert [(row["title"], row["title_key"]) for row in view["pending"]["items"]] == [
        ("科研协定提议", "action_offer_research_agreement"), ("工人权利", key), (None, "resolution_untranslated")]
    assert view["actions"][0]["inputs"][0]["options"] == [{"label": "工人权利", "value": key}]
    assert view["actions"][0]["authorization"] == "unavailable"
    inspect.assert_not_called()

def test_consumed_proposal_receipt_keeps_localized_title_after_inbox_empty(workspace, monkeypatch):
    game, service, _ = workspace
    execution, events, pending, _ = game._state(0, None)
    execution["actions"][0]["action_type"] = RESPOND
    proposal = Operation("respond/21/accept", "responses", RESPOND, {"pending_action_id": 21, "accept": True},
                         title="action_offer_research_agreement")
    actions = [proposal]
    monkeypatch.setattr(game, "_state", lambda *_: (execution, events, pending, actions))
    service.observations.display_name.side_effect = {"ACTION_OFFER_RESEARCH_AGREEMENT_TITLE": "科研协定"}.get
    scope = {"session_id": "campaign", "country_id": 0, "operation_id": proposal.id}
    game.quote({**scope, "target": {"pending_action_id": "21", "accept": True}})
    game.submit({**scope, "instance_id": "offer", "request_id": "once"})
    actions.clear()
    receipt = game.view()["receipts"][0]
    assert receipt["target_name"] == "科研协定"
    assert all(receipt["name"][locale]["name"] for locale in ("en", "zh-CN"))
    service.observations.display_name.side_effect = {}.get
    assert "target_name" not in game.view()["receipts"][0]


def test_explicit_quote_and_submit_keep_platform_admission_and_receipt(workspace):
    game, service, inspect = workspace
    scope = {"session_id": "campaign", "country_id": 0, "operation_id": "embassy"}
    selected = {"proposal": "embassy", "target_country_id": 8}
    assert game.view()["actions"][0]["authorization"] == "granted"
    with pytest.raises(PermissionError):
        game.quote({**scope, "country_id": 8, "target": selected})
    with pytest.raises(ValueError):
        game.quote({**scope, "target": {**selected, "proposal": "close_borders"}})
    inspect.assert_not_called()
    result = game.quote({**scope, "target": selected})
    assert result["instances"][0]["instance_id"] == "offer"
    assert inspect.call_args.kwargs == {"action_type": PROPOSE, "target": selected, "limit": 1, "allow_pause": False}
    payload = {**scope, "instance_id": "offer", "request_id": "one"}
    service.autonomous_domain_allowed.return_value = (False, "grant revoked")
    with pytest.raises(SessionWriteDenied, match="grant revoked"):
        game.submit(payload)
    service.submit.assert_not_called()
    service.autonomous_domain_allowed.return_value = (True, None)
    assert game.submit(payload)["receipt"]["status"] == "pending"
    assert game.submit(payload)["receipt"]["request_id"] == "one"
    with pytest.raises(ValueError):
        game.submit({**payload, "operation_id": "close_borders"})
    service.submit.assert_called_once()
    assert service.submit.call_args.args[0].arguments == {"instance_id": "offer"}
    evidence = {"verified": True, "effect_stage": "relationship_observed", "save_date": "2260.02.01",
                "posted_game_date": "2260.02.01", "save_sha256": "a" * 64}
    service.desktop_receipt_evidence.return_value = {"native-run": {"evidence": {
        "save_evidence": {**evidence, "save_name": "internal-observation.sav"}}}}
    receipt = game.view()["receipts"][0]
    assert receipt["status"] == "accepted"
    assert receipt["save_evidence"] == evidence


@pytest.mark.parametrize(("save", "status"), [
    ({"effect_stage": "proposal_sent"}, "sent"),
    ({"effect_stage": "proposal_declined", "verified": True}, "rejected"),
    ({"effect_stage": "proposal_response_unknown"}, "unknown"),
    ({"settlement_tier": "consumption_verified", "verified": True}, "consumed"),
    ({"verified": True}, "confirmed"),
    (None, None),
])
def test_diplomacy_receipts_distinguish_saved_truth(save, status):
    assert response_status(save) == status


def test_unilateral_guarantee_does_not_claim_the_recipient_accepted():
    assert response_status({"effect_stage": "relationship_observed", "verified": True},
                           "guarantee_independence") == "confirmed"


def test_receipt_uses_validated_price_from_matching_run_and_keeps_old_receipts(workspace):
    game, service, _ = workspace
    payload = {"request_id": "one", "action_type": "leave_galactic_community", "target": {},
               "operation_id": "leave_galactic_community", "game_date": "2262.02.14",
               "origin": "desktop_game_diplomacy", "application_id": "app"}
    row = {"state": "accepted", "payload": payload, "result": {"run_id": "our-run"}}
    assert "validated_price" not in game._receipt(row)
    price = {"price_status": "current_engine", "price": {"influence": 108}}
    execution = {"validated_price": {**price, "price_native_fixed": {"influence": 10800000}}}
    row["result"]["evidence"] = {"native_result": {"evidence": {"backend_evidence": {
        "execution_receipt": execution}}}}
    assert game._receipt(row)["validated_price"] == price
    del row["result"]["evidence"]
    service.store.executions = Mock(return_value=[row])
    service.desktop_receipt_evidence = Mock(return_value={
        "another-run": {"evidence": {"execution_receipt": {"validated_price": {"price": {"influence": 1}}}}},
        "our-run": {"evidence": {"save_evidence": {"verified": True, "save_date": "2262.02.14"},
                                 "execution_receipt": execution}}})
    receipt, = game._receipts(0)
    assert receipt["validated_price"] == price
    assert receipt["status"] == "confirmed"


def test_event_receipt_exposes_full_engine_reason(workspace):
    game, _, _ = workspace
    reason = "Original line from the game\n" * 17 + "Alloys stockpile (121.45) must be greater than or equal to 500.00"
    code = "player_event_option_not_allowed_by_game"
    saved = {"state": "rejected", "payload": {"request_id": "one", "action_type": "select_event_option",
             "operation_id": "event/5/0", "target": {"open_event_id": 5, "option_index": 0}, "game_date": "2201.02.09"},
             "result": {"error": reason[:240], "evidence": {"native_result": {"evidence": {"backend_evidence": {
                 "event_option_unavailable": {"reason_code": code, "reason_text": reason}}}}}}}
    receipt = game._receipt(saved)
    assert receipt["status"] == "rejected" and (receipt["reason_code"], receipt["reason"]) == (code, reason)


def test_commitment_link_requires_active_parties_and_a_fresh_authorized_offer(workspace):
    game, service, inspect = workspace
    commitment = {"commitment_id": "manuscript", "state": "active", "text": "Establish an embassy",
                  "country_id": "0", "counterparty_ids": ["8"]}
    service.political_context = Mock(return_value={"game_session_id": "campaign", "commitments": [commitment]})
    service._diplomacy_participant = lambda country: country in (0, 8)
    assert game.view(commitment_id="manuscript")["commitment"]["counterparty_id"] == 8
    quote = {"session_id": "campaign", "country_id": 0, "operation_id": "embassy",
             "target": {"proposal": "embassy", "target_country_id": 8}, "related_commitment": "manuscript"}
    with pytest.raises(PermissionError):
        game.quote({**quote, "target": {**quote["target"], "target_country_id": 9}})
    with pytest.raises(PermissionError):
        game.quote({**quote, "related_commitment": "unrelated"})
    inspect.assert_not_called()
    game.quote(quote)
    assert "related_commitment" not in inspect.call_args.kwargs["target"]
    submit = {"session_id": "campaign", "country_id": 0, "operation_id": "embassy",
              "instance_id": "offer", "request_id": "one", "related_commitment": "manuscript"}
    with pytest.raises(ValueError, match="commitment"):
        game.submit({**submit, "related_commitment": None})
    commitment["state"] = "cancelled"
    with pytest.raises(PermissionError, match="not an active bilateral record"):
        game.submit(submit)
    commitment["state"] = "active"
    service.autonomous_domain_allowed.return_value = (False, "multiplayer_locked")
    with pytest.raises(SessionWriteDenied, match="multiplayer_locked"):
        game.submit(submit)
    service.submit.assert_not_called()
    service.autonomous_domain_allowed.return_value = (True, None)
    assert game.submit(submit)["receipt"]["related_commitment"] == "manuscript"
    assert game.submit(submit)["receipt"]["related_commitment"] == "manuscript"
    service.submit.assert_called_once()
    assert game.view()["receipts"][0]["related_commitment"] == "manuscript"
    assert game.commitment_receipts(0, [commitment])[0]["request_id"] == "one"
    assert game.commitment_receipts(8, [commitment]) == []
    assert game.commitment_receipts(0, [{"commitment_id": "unrelated"}]) == []


@pytest.mark.parametrize("proposal", ["research_agreement", "commercial_pact", "migration_treaty"])
def test_commitment_quote_and_submit_are_bound_to_typed_proposal(workspace, monkeypatch, proposal):
    game, service, inspect = workspace
    commitment = {"commitment_id": "manuscript", "state": "active", "text": "Agreed terms",
                  "country_id": "0", "counterparty_ids": ["8"],
                  "execution": {"kind": "vanilla_proposal", "proposal": proposal,
                                "actor_country_id": 0, "target_country_id": 8}}
    service.political_context = lambda _: {"game_session_id": "campaign", "commitments": [commitment]}
    service._diplomacy_participant = lambda country: country in (0, 8)
    execution, events, pending, _ = game._state(0, None)
    operations = [
        Operation(key, "proposals", PROPOSE, {"proposal": key}, ({"name": "target_country_id"},))
        for key in (proposal, "embassy")
    ]
    monkeypatch.setattr(game, "_state", lambda *_: (execution, events, pending, operations))
    assert [op["id"] for op in game.view(commitment_id="manuscript")["actions"]] == [proposal]
    scope = {"session_id": "campaign", "country_id": 0, "related_commitment": "manuscript"}
    with pytest.raises(PermissionError, match="parties or terms"):
        game.quote({**scope, "operation_id": "embassy", "target": {"proposal": "embassy", "target_country_id": 8}})
    inspect.assert_not_called()
    valid_scope = {**scope, "operation_id": proposal}
    game.quote({**valid_scope, "target": {"proposal": proposal, "target_country_id": 8}})
    submit = {**valid_scope, "instance_id": "offer", "request_id": "one"}
    commitment["execution"]["proposal"] = "embassy"
    with pytest.raises(PermissionError, match="parties or terms"):
        game.submit(submit)
    service.submit.assert_not_called()
    commitment["execution"]["proposal"] = proposal
    assert game.submit(submit)["receipt"]["related_commitment"] == "manuscript"
    assert service.submit.call_count == 1


def test_fixed_effect_commitment_cannot_open_vanilla_workflow(workspace):
    game, service, inspect = workspace
    service.political_context = lambda _: {"game_session_id": "campaign", "commitments": [
        {"commitment_id": "aid", "state": "active", "country_id": "0", "counterparty_ids": ["8"],
         "execution": {"kind": "compensation", "actor_country_id": 0, "target_country_id": 8}}
    ]}
    service._diplomacy_participant = lambda country: country in (0, 8)
    with pytest.raises(PermissionError, match="supported vanilla proposal"):
        game.view(commitment_id="aid")
    inspect.assert_not_called()
    service.submit.assert_not_called()


def test_incoming_commitment_requires_unique_new_saved_pending_id(workspace, monkeypatch):
    game, service, inspect = workspace
    commitment = {"commitment_id": "manuscript", "state": "active", "text": "Research agreement",
                  "country_id": "8", "counterparty_ids": ["0"],
                  "execution": {"kind": "vanilla_proposal", "proposal": "commercial_pact",
                                "actor_country_id": 8, "target_country_id": 0}}
    service.political_context = lambda _: {"game_session_id": "campaign", "commitments": [commitment]}
    service._diplomacy_participant = lambda country: country in (0, 8)
    target = {"proposal": "research_agreement", "target_country_id": 0}
    payload = {"origin": "desktop_game_diplomacy", "game_date": "2260.01.01", "related_commitment": "manuscript",
               "action_type": PROPOSE, "target": target}
    basis = {"owner": 8, "target": target, "save_sha256": "old",
             "before": {"pending": {"77": "2260.03.01"}, "responses": {}, "flags": [False, False]}}
    service.store.claim_execution("sent", "campaign", 8, payload)
    service.store.finish_execution("sent", {"evidence": {"native_result": {"evidence": {
        "backend_evidence": {"execution_receipt": {"department_effect_basis": basis}},
    }}}}, "accepted")
    gamestate = """country=
{
8=
{
relations_manager={
relation={
country=0
}
}
}
0=
{
relations_manager={
relation={
country=8
}
}
incoming_actions={
{action_form_research_agreement={id=77 actor=8 recipient=0 timeout="2260.03.01"}}
{action_form_research_agreement={id=99 actor=8 recipient=0 timeout="2260.03.01"}}
}
}
}
"""
    service.observations.snapshot = S(index=WorldStateIndex(gamestate), identity=S(sha256="saved"))
    service.observations.original = S(name="paused.sav")
    ops = [Operation(f"respond/{id_}/accept", "responses", RESPOND, {"pending_action_id": id_, "accept": True})
           for id_ in (77, 99)]
    execution = {"reason": None, "paused": True,
                 "actions": [{"action_type": RESPOND, "supported": True, "granted": True}]}
    monkeypatch.setattr(game, "_state", lambda *_: (execution, {"items": []}, {"items": []}, ops))
    assert game.view(commitment_id="manuscript")["actions"] == []
    commitment["execution"]["proposal"] = "research_agreement"
    assert [op["id"] for op in game.view(commitment_id="manuscript")["actions"]] == ["respond/99/accept"]
    scope = {"session_id": "campaign", "country_id": 0, "related_commitment": "manuscript"}
    with pytest.raises(PermissionError, match="not uniquely linked"):
        game.quote({**scope, "operation_id": "respond/77/accept",
                    "target": {"pending_action_id": "77", "accept": True}})
    inspect.assert_not_called()
    op_scope = {**scope, "operation_id": "respond/99/accept"}
    game.quote({**op_scope, "target": {"pending_action_id": "99", "accept": True}})
    assert inspect.call_args.kwargs["target"] == {"pending_action_id": 99, "accept": True}
    receipt = game.submit({**op_scope, "instance_id": "offer", "request_id": "answer"})["receipt"]
    assert receipt["related_commitment"] == "manuscript"
    service.submit.assert_called_once()
