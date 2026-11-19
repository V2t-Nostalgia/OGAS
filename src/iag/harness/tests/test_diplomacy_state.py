import asyncio
import json
from copy import deepcopy
from uuid import uuid4

import pytest

from iag.diplomacy import CountryIdentity, DiplomacyAdapter, SessionConfig
from iag.harness.context import BaselineResult, ContextAssembler
from iag.harness.contracts import AgentRole, ToolDefinition
from iag.harness.diplomacy_state import (
    QUERY,
    VARIABLES,
    DiplomacyBinding,
    DiplomacyRuntimeProvider,
)
from iag.harness.semantic_presentation import SemanticPresentation
from iag.harness.tests._fixtures import observation
from iag.harness.tools import LazyToolRegistry, ModelToolSession


class Provider:
    granted = True
    def catalog(self, **kwargs):
        return [ToolDefinition(name="political_context", domain="diplomacy", description="Political facts")
                ] if self.granted else []
    def invoke(self, **kwargs):
        raise AssertionError("No live refresh or writes in pinned state queries")


def test_pinned_queries_detail_coverage_and_role_isolation():
    obs = observation(domains={"diplomacy": {"contacts": [{"country_id": 2, "contact": True}]}})
    raw = {"game_session_id": "s", "mail": [{"mail": {"id": str(uuid4()), "content": "long terms " * 100}} for _ in range(20)]}
    binding = DiplomacyBinding(obs, raw)
    raw["mail"][0]["mail"]["content"] = "mutated"
    registry = LazyToolRegistry(Provider())
    provider = DiplomacyRuntimeProvider(registry, binding)
    query = {"binding": binding.ref, "queries": [{"variable": "$DIPLOMATIC_MAIL", "select": ["id", "details"], "window": {"limit": 1}}]}
    result = provider.invoke(session_id="s", country_id="c", name=QUERY, arguments=query)
    assert "long terms" in json.dumps(result) and "mutated" not in json.dumps(result)
    assert binding.view["political_records"]["mail"]["omitted"] == 8
    assert binding.view["political_records"]["mail"]["shown"][0]["summary_truncated"]
    assert not binding.view["political_records"]["commitments"]["source_present"]
    for role in (AgentRole.ECONOMY, AgentRole.MILITARY, AgentRole.SUPREME):
        assert not LazyToolRegistry(provider).scoped_catalog("s", "c", role)
    with pytest.raises(ValueError, match="Binding mismatch"):
        provider.invoke(session_id="s", country_id="c", name=QUERY, arguments={**query, "binding": "S999"})
    with pytest.raises(ValueError):
        provider.invoke(session_id="s", country_id="other", name=QUERY, arguments=query)
    registry.provider.granted = False
    with pytest.raises(ValueError, match="authority"):
        provider.invoke(session_id="s", country_id="c", name=QUERY, arguments=query)


def test_compact_context_does_not_repeat_history_or_cross_department_data():
    obs = observation(domains={"diplomacy": {"contacts": []}, "economy": {"secret": "ECONOMY_ONLY"}})
    raw = {"mail": [{"mail": {"id": str(i), "content": f"OLD_RECORD_{i}"}} for i in range(40)]}
    binding = DiplomacyBinding(obs, raw)
    context = ContextAssembler().build(role=AgentRole.DIPLOMACY, system_prompt="Stable diplomacy",
        observation=obs, baseline=BaselineResult(baseline={"state": deepcopy(obs.state)}),
        directive="Review political obligations", compressed_history="", tools=[],
        metadata={"political_context": raw}, diplomacy_binding=binding)
    text = json.dumps(context.messages)
    assert "OLD_RECORD_0" not in text and "OLD_RECORD_39" in text
    assert "ECONOMY_ONLY" not in text
    assert all(variable in text for variable in VARIABLES)
    assert "independent capability families" in text
    assert "political actions use their business contracts" in text
    assert "Return your own plan using exact observed handles" not in text
    directory = ModelToolSession(LazyToolRegistry(Provider()), session_id="s", country_id="c",
                                 role=AgentRole.DIPLOMACY).capability_directory()
    assert "not Native instances" in directory["policy"]


def test_joint_document_aliases_roundtrip_and_do_not_cross_scope():
    scope = {"session_id": "s", "country_id": "1", "role": "diplomacy", "snapshot_id": "a"}
    p = SemanticPresentation(scope=scope, actions={"diplomacy_action"})
    raw = {"draft_id": str(uuid4()), "document_hash": "a" * 64, "revision": 1, "body": "Complete terms"}
    projected = p.project(raw)
    assert projected["approval_ref"].startswith("I")
    assert "a" * 64 not in json.dumps(projected)
    assert "document_hash" not in projected
    assert p.restore_handles(projected)["approval_ref"] == raw["document_hash"]
    assert p.restore_handles(projected)["draft_id"] == raw["draft_id"]
    other = SemanticPresentation(scope={**scope, "country_id": "2"}, actions={"diplomacy_action"})
    assert other.restore_handles(projected)["approval_ref"] != raw["document_hash"]
    schema = p.project({"type": "string", "format": "uuid", "description": "Reply target"})
    assert "format" not in schema and "opaque I reference" in schema["description"]


def test_real_module_signatures_revision_and_persistent_relations(tmp_path):
    async def run():
        adapter = DiplomacyAdapter(tmp_path / "gm.sqlite", transport_mode="memory")
        countries = [CountryIdentity(country_id=str(i), display_name=f"Country {i}", mxid=f"@c{i}:test", control="llm") for i in (1, 2, 3)]
        await adapter.configure_session(SessionConfig(session_id="s", start_date="2300.01.01", countries=countries))
        draft = await adapter.execute("1", {"action": "joint_draft_create", "publication_type": "joint_statement",
                                           "title": "Consultation", "body": "Exchange observations, no game treaty.", "signatories": ["1", "2"]})
        assert len((await adapter.political_context("1"))["drafts"]) == 1
        assert (await adapter.political_context("3"))["drafts"] == []
        approve = {"action": "joint_draft_approve", "draft_id": draft["draft_id"], "revision": draft["revision"], "document_hash": draft["document_hash"]}
        await adapter.execute("1", approve)
        with pytest.raises(ValueError):
            await adapter.execute("1", {"action": "joint_draft_publish", "draft_id": draft["draft_id"]})
        revised = await adapter.execute("1", {"action": "joint_draft_revise", "draft_id": draft["draft_id"], "title": "Revised", "body": "Revised complete terms"})
        with pytest.raises(ValueError):
            await adapter.execute("2", approve)
        approve.update(revision=revised["revision"], document_hash=revised["document_hash"])
        for actor in ("1", "2"):
            await adapter.execute(actor, approve)
        published = await adapter.execute("2", {"action": "joint_draft_publish", "draft_id": draft["draft_id"]})
        assert published["status"] == "sent"
        relation = await adapter.set_relation("1", to_country_id="2", state="friendly", score=10,
                                             provenance={"kind": "signed_document", "reference": draft["draft_id"]})
        changed = await adapter.set_relation("1", to_country_id="2", state="allied", score=20,
                                            provenance={"kind": "signed_document", "reference": draft["draft_id"]})
        assert relation["relation_id"] == changed["relation_id"]
        await adapter.close()
        reopened = DiplomacyAdapter(tmp_path / "gm.sqlite", transport_mode="memory")
        await reopened.configure_session(SessionConfig(session_id="s", start_date="2300.01.01", countries=countries))
        context = await reopened.political_context("1")
        assert context["relations"][0]["relation_id"] == relation["relation_id"]
        assert context["drafts"][0]["status"] == "published"
        assert context["signed_documents"][0]["signed_by_country_ids"] == ["1", "2"]
        assert context["signed_documents"][0]["native_effect_verified"] is False
        assert "Revised complete terms" in json.dumps(context["signed_documents"])
        assert context["game_actions"] == []
        await reopened.close()
    asyncio.run(run())


def test_typed_political_responses_are_not_limited_to_war(tmp_path):
    async def run():
        adapter = DiplomacyAdapter(tmp_path / "gm.sqlite", transport_mode="memory")
        countries = [CountryIdentity(country_id=str(i), display_name=f"Country {i}", mxid=f"@c{i}:test", control="llm") for i in (1, 2, 3)]
        await adapter.configure_session(SessionConfig(session_id="s", start_date="2300.01.01", countries=countries))
        proposal = await adapter.execute("1", {"action": "mail_send", "recipients": ["2"], "msg_type": "proposal",
            "content": "Consult", "payload": {"proposalType": "custom", "terms": {"exchange": "views"},
                                               "expiresAfter": {"year": 2300, "month": 2, "day": 1}}})
        payload = {"recipients": ["1"], "msg_type": "response", "reply_to": proposal["mail_id"],
                   "payload": {"decision": "accept"}, "content": "Agreed to consult"}
        with pytest.raises(ValueError):
            adapter.prepare_action("2", "mail_send", {k: v for k, v in payload.items() if k != "reply_to"})
        with pytest.raises(ValueError):
            adapter.prepare_action("3", "mail_send", payload)
        validated = adapter.prepare_action("2", "mail_send", payload)
        with pytest.raises(ValueError, match="bilateral"):
            adapter.prepare_action("2", "mail_send", {"recipients": ["1", "3"], "content": "Discuss"})
        assert adapter.prepare_action("2", "mail_send", {"recipients": ["1", "3"], "visibility": "public", "content": "Discuss"})["visibility"] == "public"
        note = adapter._service._build_mail(validated, adapter._service._identity("2")).model_dump(mode="json")
        typed = adapter.prepare_action("2", "mail_submit", {"mail": note})
        assert typed["mail"]["msgType"] == "response"
        assert typed["mail"]["payload"]["decision"] == "accept"
        with pytest.raises(ValueError):
            adapter.prepare_action("2", "mail_submit", {"mail": {k: v for k, v in note.items() if k != "msgType"}})
        sent = await adapter.execute("2", {"action": "mail_submit", **typed})
        assert sent["status"] == "sent"
        triggers = await adapter.model_invocations("1")
        assert len([t for t in triggers if t["kind"] == "diplomatic_mail"]) == 1
        await adapter.finish_trigger(triggers[0]["trigger_id"], "1", [])
        assert await adapter.model_invocations("1") == []
        context = await adapter.political_context("1")
        assert len(context["mail"]) == 2
        assert all(isinstance(item["seq"], int) for item in context["messages"])
        assert (await adapter.political_context("2"))["game_actions"] == []
        assert (await adapter.political_context("3"))["mail"] == []
        await adapter.close()
    asyncio.run(run())


def test_game_query_retains_unknown_agreements_with_no_contacts():
    obs = observation(domains={"diplomacy": {"contacts": [], "active_war_ids": [],
                      "treaty_state": {"status": "unknown", "terms": None}}})
    binding = DiplomacyBinding(obs, {})
    provider = DiplomacyRuntimeProvider(LazyToolRegistry(Provider()), binding)
    result = provider.invoke(session_id="s", country_id="c", name=QUERY,
        arguments={"binding": binding.ref, "queries": [{"variable": "$GAME_DIPLOMACY", "select": ["details"]}]})
    assert '"status": "unknown"' in json.dumps(result)
    assert '"contacts": []' in json.dumps(result)
