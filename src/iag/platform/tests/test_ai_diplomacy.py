import json
import time

from iag.harness.contracts import SubmissionRequest
from iag.platform import diplomacy_dialogue
from iag.platform.tests.test_desktop_execution import desktop_backend, launch, signed_in
from iag.platform.tests.test_launch import install


def test_desktop_selected_ai_replies_through_the_scheduler_without_game_authority(desktop_backend):
    f = desktop_backend
    f.service.ai_diplomacy_experiment = True
    launch(f)
    signed_in(f)
    # Only the correspondence model is under test. No scheduled player ministries.
    f.call("empires/0/config", {"roles": {"economy": {}, "military": {}}})
    f.runtime.paused = True
    select = lambda *ids: f.call("empire_selection", {
        "manage_player": True, "player_country_id": 0, "ai_country_ids": list(ids),
    })
    select(1, 2)
    config = {"execution_authorized": True, "allowed_actions": ["*"], "roles": {
        role: {"model": {"model": f"ai-{role}", "base_url": "http://127.0.0.1:1"}}
        for role in ("diplomacy", "military", "supreme_leader")
    }}
    assert not f.call("empires/1/config", config)["execution_authorized"]
    f.call("settings", {"autonomy_enabled": True})
    # The selected but unconfigured country has no mailbox or model job.
    f.call("tick", {"run_models": False})

    calls = []
    tasks = []

    def completion(endpoint, messages, **kwargs):
        calls.append((endpoint.model_id, messages))
        return {"content": json.dumps({
            "title": "Confidential model notes", "objective": "Answer the dispatch", "evidence_basis": [],
            "tasks": [{
                "node_id": f"order{i}", "title": "Follow up", "due": "immediate",
                "depends_on": [], "action": {"action_type": kind, "arguments": arguments},
            } for i, (kind, arguments) in enumerate(tasks)],
        })}

    f.service.completion_fn = completion

    def send(country=1, *, status=200, **details):
        return f.call("diplomacy/0", {"action": "mail_send", "recipients": [str(country)],
                                     "content": "OPERATOR MESSAGE", **details}, status=status)

    def run(expected):
        result = f.call("tick", {})
        assert not result.get("reason"), result
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            jobs = [j for j in list(f.service.jobs.values()) if j["kind"] == "ai_diplomacy"]
            if len(jobs) == expected and all(j["state"] in {"completed", "failed"} for j in jobs):
                assert all(j["state"] == "completed" for j in jobs), jobs
                return jobs
            time.sleep(.05)
        raise AssertionError(list(f.service.jobs.values()))

    def mail(kind="message", **details):
        return ("diplomacy_action", {"action": "mail_send", "payload": {
            "msg_type": kind, "recipients": ["0"], "content": "AI REPLY", **details,
        }})

    assert send(country=2, status=400)["error"] == diplomacy_dialogue.PARTICIPANT_REQUIRED
    assert send(country=3, status=400)["error"] == diplomacy_dialogue.PARTICIPANT_REQUIRED
    assert f.call("diplomacy/0")["participant_country_ids"] == ["0", "1"]
    assert f.call("bridge/overview")["diplomacy"]["counterparts"] == 1
    tasks[:] = [mail()]
    send()
    first, = run(1)
    assert [name for name, _ in calls] == ["ai-diplomacy"]
    assert "AI REPLY" in json.dumps(f.call("diplomacy/0"))
    assert "Confidential model notes" not in json.dumps(f.call("status"))
    f.call("jobs/" + first["job_id"], status=400)
    f.call("empires/1/plans", status=400)
    assert f.call("execution")["executions"] == []
    assert not f.service.execution_config(1)["execution_authorized"]

    proposal = send(msg_type="proposal", payload={"proposalType": "alliance", "terms": {"agenda": "Joint discussion"},
                                                   "expiresAfter": {"year": 2232, "month": 1, "day": 1}})
    assert proposal["game_effect_status"] == "not_executed" and proposal["game_actions"] == []
    tasks[:] = [mail("response", reply_to=proposal["mail_id"], payload={"decision": "accept"})]
    run(2)
    assert any(row["mail"].get("replyTo") == proposal["mail_id"] for row in f.service._diplomacy._service.notes)
    draft = f.call("diplomacy/0", {"action": "joint_draft_create", "publication_type": "joint_statement",
                                    "signatories": ["0", "1"], "title": "Trade agreement",
                                    "body": "Transfer 50 alloys in the game."})
    approval = {"action": "joint_draft_approve", "draft_id": draft["draft_id"],
                "revision": draft["revision"], "document_hash": draft["document_hash"]}
    f.call("diplomacy/0", approval)
    approved = f.service.async_runtime.run(f.service._diplomacy.execute(1, approval))
    assert approved["status"] == "approved"
    published = f.call("diplomacy/0", {"action": "joint_draft_publish", "draft_id": draft["draft_id"]})
    assert published["status"] == "sent" and published["game_effect_status"] == "not_executed"
    status = f.call("diplomacy/0")
    assert status["game_effects_supported"] is False and status["game_executions"] == []
    assert send(msg_type="declaration", payload={"declarationType": "war"}, status=400)["error"] == diplomacy_dialogue.WRITE_DENIED

    tasks[:] = [mail("declaration", payload={"declarationType": "war"})]
    send()
    run(3)
    assert not f.runtime.posts

    harness = f.service.harness(1)
    submissions = harness.store.intents(f.service.session_id, "1")
    assert any(diplomacy_dialogue.WRITE_DENIED in json.dumps(row) for row in submissions)
    assert not f.service._diplomacy._service.game_actions.list_actions(f.service.session_id, "1")
    token = diplomacy_dialogue.CURRENT_DIALOGUE.set((f.service.session_id, 1))
    try:
        denied = f.service.submit(SubmissionRequest(
            session_id=f.service.session_id, country_id="1", application_id="etc", role="diplomacy",
            plan_id="malformed", node_id="native", intent_id="forbidden", idempotency_key="forbidden",
            action_type="start_research", arguments={"technology_id": "tech_fixture"},
        ))
        assert denied["accepted"] is False and denied["error"] == diplomacy_dialogue.WRITE_DENIED
    finally:
        diplomacy_dialogue.CURRENT_DIALOGUE.reset(token)

    select(2)
    assert send(status=400)["error"] == diplomacy_dialogue.PARTICIPANT_REQUIRED
    assert f.call("bridge/overview")["diplomacy"]["counterparts"] == 0
    run(3)
    assert len(calls) == 3
    assert not f.service.async_runtime.run(f.service._diplomacy.pending_triggers(1))
    assert not f.runtime.posts


def test_desktop_default_hides_ai_diplomacy_and_rejects_stale_participation(desktop_backend):
    f = desktop_backend
    launch(f)
    signed_in(f)
    # Only the correspondence model is under test. No scheduled player ministries.
    f.call("empires/0/config", {"roles": {"economy": {}, "military": {}}})
    f.runtime.paused = True
    selection = {"manage_player": True, "player_country_id": 0, "ai_country_ids": [1]}
    assert not f.call("empire_selection")["ai_diplomacy_experiment"]
    assert f.call("empire_selection", selection, status=400)["error"] == (
        "AI empire participation is disabled in this desktop build."
    )
    f.service.store.put("selection", f.service.session_id, selection)
    f.service.register_empire({"country_id": 1, "name": "Previously managed", "enabled": True})
    f.call("empires/1/config", {"roles": {
        "diplomacy": {"model": {"model": "fixture", "base_url": "http://127.0.0.1:1"}},
    }})
    f.call("settings", {"autonomy_enabled": True})
    assert f.call("empire_selection")["ai_country_ids"] == []
    f.call("tick", {"run_models": False})
    assert f.call("diplomacy/0")["participant_country_ids"] == ["0"]
    assert f.call("diplomacy/0", {"action": "mail_send", "recipients": ["1"],
                                 "content": "Fixture note"}, status=400)["error"] == diplomacy_dialogue.PARTICIPANT_REQUIRED
    f.call("tick", {})
    assert not any(j["kind"] == "ai_diplomacy" for j in f.service.jobs.values())
    assert f.completion.calls == 0 and not f.runtime.posts
