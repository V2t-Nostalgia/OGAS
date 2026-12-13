import pytest

from iag.platform.game_diplomacy import END_AGREEMENT, LAW, LEAVE, response_status
from iag.platform.service import PlatformService
from iag.platform.tests.test_game_diplomacy_selectors import STATE, make_workspace
from iag.rules.parser import Node


def workspace(monkeypatch, *, president=2, ready=True):
    state = STATE.replace("type=default\nrelations_manager", "type=default\nfederation=8\nrelations_manager")
    state = state.replace("country=1 contact=yes", "country=1 research_agreement=yes contact=yes")
    state = state.replace("1=\n{\ntype=default", "1=\n{\ntype=default\nrelations_manager={ relation={ "
                          "country=0 research_agreement=yes contact=yes communications=yes } }")
    state = state.replace("leader=2\nmembers={ 2 5 }",
                          f"leader={president}\nmembers={{ 0 2 5 }}\n"
                          "federation_progression={ laws={ succession=succession_term_years_20 } }")
    game, service, index = make_workspace(monkeypatch, state, rules_ready=ready)
    index.effective_roots.side_effect = lambda family: [
        (None, Node(key, children=())) for key in
        ("succession_term_years_20", "succession_term_years_10", "@cooldown")
    ] if family == "federation_laws" else []
    service.diplomacy_federation_laws = lambda: PlatformService.diplomacy_federation_laws(service)
    service.autonomous_domain_allowed = lambda *_: (True, None)
    service.desktop_execution.return_value["actions"] = [
        {"action_type": key, "supported": True, "granted": True,
         "capability": {"qualification": "development_build"}} for key in (END_AGREEMENT, LEAVE, LAW)]
    return game, service, {v["id"]: v for v in game.view()["actions"]}


def test_real_targets_in_one_snapshot(monkeypatch):
    game, service, rows = workspace(monkeypatch)
    end = rows[f"{END_AGREEMENT}/research_agreement"]
    assert end["inputs"][0]["options"] == [{"value": 1, "label": "Open Contact"}]
    assert rows[f"{END_AGREEMENT}/embassy"]["reason_code"] == "no_active_agreement"
    assert rows[f"{LEAVE}/8"]["candidate_context"]["truce_country_ids"] == [2, 5]
    law = rows[f"{LAW}/8"]
    assert [r["value"] for r in law["inputs"][0]["options"]] == ["succession_term_years_10"]
    for op, invalid in ((end, {"target_country_id": 2}), (law, {"law": "succession_term_years_20"})):
        assert op["candidate_source"] == {"session_id": service.session_id,
                                          "snapshot_id": service.observations.snapshot.identity.sha256}
        with pytest.raises(ValueError, match="outside"):
            game.quote({"session_id": service.session_id, "country_id": 0,
                        "operation_id": op["id"], "target": op["target"] | invalid})
    service.submit.assert_not_called()


def test_chair_cannot_depart_and_law_requires_current_rules(monkeypatch):
    _, _, rows = workspace(monkeypatch, president=0, ready=False)
    assert rows[f"{LEAVE}/8"]["reason_code"] == "federation_chair"
    assert rows[f"{LAW}/8"]["reason_code"] == "no_federation_laws"
    assert response_status({"verified": True, "reason": "federation_proposal_observed"}) == "sent"


def test_federation_name_uses_localized_save_tree_or_no_label(monkeypatch):
    game, service, _ = workspace(monkeypatch)
    raw = 'name={ key="%ADJ%" variables={ { key="ADJ" value={ key="FED_NAME" } } } }'
    trees = []
    service.observations.saved_display_name = lambda tree: trees.append(tree) or "Orion League"
    assert game._federation_name(raw) == "Orion League"
    assert trees[0]["key"] == "%ADJ%"
    service.observations.saved_display_name = lambda _: None
    assert game._federation_name(raw) is None
    assert game._federation_name('name="Pact"') == "Pact"
