from iag.harness.contracts import AgentRole, ToolDefinition
from iag.harness.planner import _desktop_observations
from iag.harness.tests._fixtures import observation
from iag.harness.tools import LazyToolRegistry, ModelToolSession


def test_topbar_preserves_duplicate_notifications_and_reports_failed_read():
    name = "etc__inspect_player_topbar"
    class Provider:
        def catalog(self, **kwargs):
            return [ToolDefinition(name=name, application_id="etc", description="Read top bar",
                                   domain="diplomacy", read_only=True)]
        def invoke(self, **kwargs):
            return {"schema": "ogas.player_topbar.v1", "country_id": 0,
                    "notifications": [{"type_key": "A", "widget_attached": flag} for flag in [False, True]],
                    "alerts": ["alert_negative_income"]}
    session = ModelToolSession(LazyToolRegistry(Provider()), session_id="s", country_id="0",
                               role=AgentRole.DIPLOMACY)
    session.handle("load_tools", {"names": [name]})
    session.handle(name, {})
    session.query_error_feedback(name, {}, ValueError("not paused"))
    obs = observation(country_id="0")
    records = _desktop_observations(session.evidence(), obs, AgentRole.DIPLOMACY)
    assert [n["widget_attached"] for n in records[0]["notifications"]] == [False, True]
    assert records[1]["status"] == "unavailable" and "alerts" not in records[1]
    assert _desktop_observations(session.evidence()[:1], observation(country_id="1"), AgentRole.DIPLOMACY) == []


def test_menu_retains_reasons_and_no_handle():
    item = {"action_key": "form_federation", "possible": True, "enabled": False, "reason_text": "No envoy"}
    query = {"tool": "etc__inspect_diplomatic_menu", "result": {"schema": "ogas.diplomatic_menu.v1",
             "country_id": 3, "target_country_id": 0, "can_open": True, "reason_text": "", "items": [item],
             "ignores_cost": True, "instance_id": "not-an-offer"}}
    [result] = _desktop_observations([query], observation(country_id="3"), AgentRole.DIPLOMACY)
    assert result["target_country_id"] == 0 and result["items"] == [item] and result["ignores_cost"]
    assert "instance_id" not in result
    assert _desktop_observations([query], observation(country_id="3"), AgentRole.ECONOMY) == []


def test_query_preserves_selected_columns_only_and_binds_sources():
    for role, schema, dataset in [(AgentRole.MILITARY, "military_runtime_query.v1", "military.logistics"),
                                   (AgentRole.ECONOMY, "economic_query.v1", "governance"),
                                   (AgentRole.ECONOMY, "economic_query.v1", "species_megastructures")]:
        table = {"dataset": dataset, "columns": ["details"], "rows": [[{"key": None}]], "row_sources": ["save"]}
        [record] = _desktop_observations([{"tool": "read", "result": {"schema": schema, "results": [
            table, {"dataset": "other"}]}}], observation(), role)
        assert table.items() <= record.items()
        assert record["snapshot_id"] == "snapshot-1" and record["game_date"] == "2200.01.01"
