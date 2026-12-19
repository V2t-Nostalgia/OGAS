"""Real tool/runtime boundaries and the hand-off from mail delivery to a minister."""
import asyncio
import hashlib
import threading
import zipfile
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock

import pytest

from iag.agent.python_tool import PythonJobs, python_tool
from iag.agent.tools import ToolCall, Tool
from iag.diplomacy.adapter import DiplomacyAdapter
from iag.platform.agents import PlatformAgents
from iag.platform.minister_work import research_work
from iag.platform.observation import ObservationSource
from iag.platform.store import PlatformStore
from iag.plugin import Caller
from iag.plugin.event import EventRouter
from iag.stellaris.execution.live_world_reader import LiveWorldReader, _ReadMetrics
from iag.stellaris.execution.native_runtime import NativeRuntimeError
from plugins.llm_bulletin_board.main import LLmBulletinBoard


def test_timeout_includes_external_call():
    release, started = threading.Event(), threading.Event()
    calls = []
    def block(args, call):
        calls.append(call.call_id)
        started.set()
        release.wait(5)
    tool = python_tool(lambda: [Tool("block", "", {}, block)], seconds=1)
    try:
        with pytest.raises(TimeoutError, match="active tool: block"):
            tool.handler({"code": "block()\nblock()"}, ToolCall("s", "t", "c", "run_python", lambda: False))
        assert started.is_set() and len(calls) == 1
    finally:
        release.set()


@pytest.mark.parametrize("op", ["cancel", "resume"])
def test_job_control(op):
    started, release, jobs = threading.Event(), threading.Event(), PythonJobs()
    calls = []
    def block(args, call):
        calls.append(call.call_id)
        started.set()
        release.wait(5)
        return 7
    tool = python_tool(lambda: [Tool("block", "", {}, block)], jobs=jobs)
    task = tool.handler({"code": "block()\nresult = block()", "background": True},
                        ToolCall("s", "t", "c", "run_python", lambda: False))
    job = jobs.jobs[task["job_id"]]
    assert started.wait(4)
    def control(name):
        return jobs.control({"operation": name, "job_id": job.id}, None)
    assert control("pause")["active_tool"] == "block"
    release.set()
    assert not job.done.wait(.1)
    control(op)
    assert job.done.wait(3)
    assert calls == (["c-1"] if op == "cancel" else ["c-1", "c-2"])
    if op == "resume":
        assert control("inspect")["output"]["result"] == 7
    else:
        assert control("inspect")["state"] == "cancelled"


def test_persistent_work_survives_delivery_busy_and_partial():
    wakes = []
    router = EventRouter(("economy",), lambda role, batch: wakes.append(batch) or len(wakes) > 1)
    items = research_work({k: {"slot_status": "empty", "stored_research_points": 80}
                           for k in ("physics", "society", "engineering")})
    router.observe("game", items, "2245.09.01")
    assert router.check() == []
    assert router.check() == ["economy"]
    saved = router.buckets["economy"].dump()
    router.buckets["economy"].load(saved)
    router.observe("game", [], "2245.10.01", complete=False)
    assert router.check() == []
    router.observe("game", items[1:], "2245.10.01")
    router.wake("economy")
    assert len(wakes[-1]) == 2
    router.observe("game", [], "2245.11.01")
    assert not router.buckets["economy"].bucket


def test_notice_needs_a_result_and_both_signatures(tmp_path):
    board = LLmBulletinBoard()
    board.host, board.data_dir = Mock(), tmp_path
    a = Caller(0, "economy", "a", "2200.01.01", "s")
    b = replace(a, role="military", game_date="2200.02.01")
    board.post_notice({"to": "military", "text": "Escort"}, a)
    assert {r for r, *_ in board.pending_work(b)} == {"economy", "military"}
    confirm = {"id": 1, "operation": "confirm"}
    with pytest.raises(ValueError):
        board.settle_notice(confirm, a)
    board.settle_notice({"id": 1, "operation": "report", "result": "ship 34 arrived"}, b)
    board.settle_notice(confirm, a)
    assert board.read_board({}, b)["notices"]
    board.settle_notice(confirm, b)
    assert not board.read_board({}, b)["notices"]
    assert board.read_board({"all": True}, a)["notices"][0]["closed"]
    assert not list(board.pending_work(b))


def test_paused_event_roots_and_failed_object():
    client = Mock()
    reader = LiveWorldReader(client)
    metrics = _ReadMetrics()
    args = dict(catalog=NS(native_world_root_query_types=["COpenPlayerEvents"],
                           native_object_query_types=["CLeader"], native_object_time_budget_us=4000,
                           native_object_query_max_bytes=8192, native_object_response_budget=4096),
                country_id=0, world_identity=1, native_date=7, token="tok", metrics=metrics)
    for value in ["{}", "{event=9}"]:
        client.inspect_native_object.return_value = NS(elapsed_ns=1000, data_hex=value.encode().hex(), game_date_after=7)
        assert reader._fetch_world_roots(**args)["player_events"] == value
    client.inspect_native_objects.side_effect = NativeRuntimeError("missing leader")
    assert reader._fetch_objects(**args, requests=[("CLeader", 73)]) == {}
    assert metrics.missing == [("CLeader", 73)]


def test_catalog_does_not_hold_the_submission_lock():
    from concurrent.futures import ThreadPoolExecutor
    from iag.platform.native_ports import NativePorts

    entered, release = threading.Event(), threading.Event()

    def catalog(**scope):
        entered.set()
        assert release.wait(5)
        return []

    ports = NativePorts([NS(application_id="economy", catalog=catalog)])
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(ports.catalog, "s", 0)
        try:
            assert entered.wait(5)
            assert ports.lock.acquire(timeout=1)
            ports.lock.release()
        finally:
            release.set()
        assert result.result(timeout=5) == []


def test_rotated_archive(tmp_path):
    source = ObservationSource(tmp_path)
    assert source.ship_names(0) == []
    original = tmp_path / "autosave_2224.10.01.sav"
    with zipfile.ZipFile(original, "w") as z:
        z.writestr("meta", 'date="2224.10.01"')
        z.writestr("gamestate", "country={0={}}")
    source.source_signature = (str(original), original.stat().st_size, original.stat().st_mtime_ns, "s", 0)
    archived = original.rename(tmp_path / "archive.sav")
    digest = hashlib.sha256(archived.read_bytes()).hexdigest()
    source._save_snapshot = NS(identity=NS(path=archived, sha256=digest))
    evidence = source.receipt_save()
    assert evidence["index"].text is evidence["gamestate"]
    assert evidence["date"] == "2224.10.01" and evidence["path"] == original and evidence["sha256"] == digest


def test_inbound_human_and_llm_reconcile_by_reply(tmp_path):
    def note(key, a, b, reply=None):
        return dict(status="sent", event_id="$" + key, mail=dict(id=key, fromPoliticalEntityRef=[dict(mxid=a)],
                    toPoliticalEntityRef=[dict(mxid=b)], replyTo=reply))
    trigger = {"status": "pending"}
    async def finish(*args):
        trigger["status"] = "complete"
    gm = NS(identities={"0": NS(mxid="a", control="human"), "15": NS(mxid="b", control="llm")},
            notes=[], outbox={"1": note("1", "a", "b"), "2": note("2", "b", "a", "1")},
            triggers={"mail:1:15": trigger}, finish_trigger=AsyncMock(side_effect=finish))
    gm.notes = [dict(mail=o["mail"], received_event_id=o["event_id"]) for o in gm.outbox.values()]
    adapter = DiplomacyAdapter(tmp_path)
    adapter._service, adapter._session_id = gm, "s"
    store = PlatformStore(tmp_path / "s.db")
    office = NS(endpoint=NS(enabled=True))
    service = NS(_diplomacy=adapter, _harness_config=lambda c: NS(diplomacy=office),
                 _diplomacy_participant=lambda c: True, async_runtime=NS(run=asyncio.run),
                 session_id="s", agent_history=NS(scope="s"), store=store)
    agent = PlatformAgents.__new__(PlatformAgents)
    agent._published_work = {}
    agent.service, agent._routers, agent._work_lock = service, {}, threading.RLock()
    for _ in range(2):
        store.event("s", 0, "diplomacy_inbound", {"mail_id": "2"})
        for country in (0, 15):
            agent.mail_work(country, "2201.08.19")
    assert len(store.events_after("s", (0,))) == 1
    assert gm.identities["0"].control == "human"
    gm.finish_trigger.assert_awaited_once_with("mail:1:15", "15", [])
    assert not agent._router(15).buckets["diplomacy"].bucket
    agent._routers.clear()
    router = agent._router(0)
    router.on_wake = Mock(return_value=True)
    assert router.check() == ["diplomacy"]
    assert router.check() == []
    gm.outbox["3"] = note("3", "a", "b", "2")
    gm.outbox["3"]["status"] = "uncertain"
    agent.mail_work(0, "2201.08.20")
    assert [e.event_id for e in router.buckets["diplomacy"].bucket] == ["mail/2"]
    gm.outbox["3"]["status"] = "sent"
    agent.mail_work(0, "2201.08.21")
    assert router.buckets["diplomacy"].bucket
    gm.notes.append(dict(mail=gm.outbox["3"]["mail"], received_event_id="$wrong"))
    agent.mail_work(0, "2201.08.21")
    assert router.buckets["diplomacy"].bucket
    gm.notes[-1]["received_event_id"] = "$3"
    agent.mail_work(0, "2201.08.21")
    assert not router.buckets["diplomacy"].bucket
    gm.outbox["4"] = note("4", "a", "b")
    gm.notes.append(dict(mail=gm.outbox["4"]["mail"], received_event_id="$4"))
    gm.triggers["mail:4:15"] = {"status": "pending"}
    async def archive(*args):
        gm.triggers["mail:4:15"]["status"] = "complete"
    gm.finish_trigger = AsyncMock(side_effect=archive)
    agent.mail_work(15, "2201.08.22")
    store.put("mail_reports/s", "15", {"4": {"archive": False, "decision": "Filed"}})
    for _ in range(2):
        agent.mail_work(15, "2201.08.22")
    leader = agent._router(15).buckets["supreme_leader"]
    assert [e.event_id for e in leader.bucket] == ["report/mail/4"]
    store.put("mail_reports/s", "15", {"4": {"archive": True, "decision": "Filed"}})
    for _ in range(2):
        proof = agent.mail_work(15, "2201.08.22")
        assert proof["4"] == {"archived": True}
        assert not any(e.event_id == "mail/4" for e in agent._router(15).buckets["diplomacy"].bucket)
    assert not leader.bucket
    gm.finish_trigger.assert_awaited_once_with("mail:4:15", "15", [])
    store.db.close()


def test_missing_proposal_must_be_accounted_for():
    from iag.platform.minister_work import reconcile_choices
    router = EventRouter(("diplomacy",), lambda *a: True)
    rows = [("diplomacy", "trade/41", "proposal", "41")]
    reconcile_choices(router, "game/trade", rows, "2201.01.01", complete=True)
    assert router.check() == ["diplomacy"]
    reconcile_choices(router, "game/trade", [], "2201.01.02", complete=False)
    assert router.buckets["diplomacy"].bucket[0].event_name == "proposal"
    reconcile_choices(router, "game/trade", [], "2201.01.03", complete=True)
    assert router.buckets["diplomacy"].bucket[0].event_name == "verify_outcome"
    assert router.check() == ["diplomacy"]


def test_raw_order_does_not_project_the_galaxy():
    from iag.platform.observation import DepartmentView
    from iag.rules.saved_department_actions import SavedDepartmentCandidates
    world = NS(game_date="2201.01.02", game_version="4.6.2", identity=NS(sha256="pinned"))
    view = Mock(return_value={"domains": {"economy": {"country": {"stockpile": {"energy": 70}}}}})
    world.economy_state = Mock(return_value=view.return_value["domains"]["economy"])
    saved = SavedDepartmentCandidates(None, world, DepartmentView(world, 15, view), None, "4.6.2")
    assert saved.visible["country_id"] == 15 and saved.visible["snapshot_id"] == "pinned"
    view.assert_not_called()
    assert saved.stock["energy"] == 70
    world.economy_state.assert_called_once_with(owner=15)
    view.assert_not_called()
    assert saved.domains
    view.assert_called_once()


def test_verified_choice_only_closes_matching_identity():
    agent = PlatformAgents.__new__(PlatformAgents)
    agent._published_work = {}
    agent.service = NS(session_id="s", agent_history=NS(scope="s"), store=Mock())
    agent._routers, agent._work_lock = {}, threading.RLock()
    agent.service.store.get.return_value = {}
    router = agent._router(0)
    router.observe("game/events", [("economy", "event/682/ancrel.9050", "select_event_option", "682"),
                                   ("economy", "event/679/paragon.40200", "select_event_option", "679")],
                   "2262.02.14")
    receipt = {"run_id": "play-1", "evidence": {"offered_parameters": {"open_event_id": 682}}}
    agent._settle_choice("s", 0, "economy", "select_event_option", receipt, {})
    assert [i.event_id for i in router.buckets["economy"].bucket] == ["event/679/paragon.40200"]
    agent.service.store.event.assert_called_once()


def test_notice_update_signatures_and_information_delivery(tmp_path):
    board = LLmBulletinBoard()
    board.host, board.data_dir = Mock(), tmp_path
    a = Caller(0, "economy", "a", "2200.01.01", "s")
    b = replace(a, role="military")
    board.post_notice({"to":"military","text":"Escort"},a)
    assert board.post_notice({"to":"military","text":"Escort"},a)["posted"] == 1
    assert len(board.read_board({}, b)["notices"]) == 1
    assert board.read_board({},b)["notices"][0]["next_step"] == "confirm with result"
    signature = {"id":1,"operation":"confirm"}
    with pytest.raises(ValueError, match="result"):
        board.settle_notice(signature,b)
    signed = board.settle_notice(dict(signature,result="Fleet 40 arrived"),b)
    assert signed["confirmed"] == ["military"] and not signed.get("closed")
    pending = list(board.pending_work(a))
    assert len(pending) == 1 and pending[0][0] == "economy" and "Fleet 40 arrived" in pending[0][3]
    assert board.read_board({},a)["notices"][0]["next_step"] == "confirm"
    assert board.settle_notice(signature,a)["closed"]
    board.post_notice({"to":"military","text":"Location","kind":"news"},a)
    assert board.read_board({},b)["notices"][0]["closed"]
    assert not list(board.pending_work(a))


def test_government_uses_each_empire_frame_not_clock_of_last_reader():
    from iag.platform.minister_work import observe_work
    from types import SimpleNamespace as NS
    w = NS(game_date="2201.01.15",domain_timestamps={"research":{"status":"read","game_date":"2201.01.15"}},
           research_profile=lambda **kw:{"fields":{"physics":{"slot_status":"empty","stored_research_points":0}}})
    router = Mock()
    observe_work(NS(observations=NS(world=lambda _:w,live_active=lambda:False)),1,router,"2201.01.20")
    assert router.observe.call_args.args[2] == w.game_date
    router.reset_mock()
    w.domain_timestamps["research"]["status"] = "partial"
    observe_work(NS(observations=NS(world=lambda _:w,live_active=lambda:False)),1,router,"2201.01.20")
    router.observe.assert_not_called()


def test_foreign_cache_keeps_only_unrequested_objects():
    client = Mock()
    reader = LiveWorldReader(client)
    catalog = NS(native_object_query_types=["CFleet"], native_object_time_budget_us=4000,
                 native_object_query_max_bytes=8192, native_object_response_budget=4096)
    reader._cache = {("CFleet", ref):NS(text="old") for ref in (5, 6)}
    client.inspect_native_objects.return_value = NS(elapsed_ns=100, objects=[], next_index=None)
    result = reader._fetch_objects(catalog=catalog, country_id=0, world_identity=1, native_date=7, token="tok",
                                   metrics=_ReadMetrics(), requests=[("CFleet",n) for n in (5,6,7)], refresh_refs={6})
    assert result == {("CFleet",5):"old"}
    assert client.inspect_native_objects.call_args.kwargs["objects"] == (("CFleet",6),("CFleet",7))


def test_submission_release_persists_over_a_save_and_respects_player_pause():
    from iag.platform.automatic_turn import AutomaticTurn
    service = Mock()
    service.native_ports.lock = threading.RLock()
    turn = AutomaticTurn(service)
    turn.scope = lambda country: "key"
    turn.context = lambda country: ("endpoint", {"token":"a"})
    turn.settings = lambda key: {"pause_on_submit":True}
    turn._sync_permission = Mock(return_value={"paused":False})
    turn.transport = Mock(return_value=("confirmed","paused",dict(paused=True,paused_by="ogas",ogas_pause_owned=True)))
    turn._resume = Mock(side_effect=[("not_resumed","saving",False),("player_paused","player_owns_pause",True)])
    with turn.submission_pause(0):
        pass
    assert turn.submission_release
    turn.release_submission()
    turn.release_submission()
    assert turn.submission_release is None and turn._resume.call_count==2
