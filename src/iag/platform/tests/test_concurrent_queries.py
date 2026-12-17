from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from iag.agent.python_tool import python_tool
from iag.agent.tools import Tool, ToolCall
from iag.applications.native_discovery import query_native_actions
from iag.core.tool_timing import batch, cancelled, measure
from iag.platform.observation import ObservationSource
from iag.platform.service import PlatformTools
from iag.platform.tests.test_shared_live_reading import Reader


def test_simultaneous_departments_share_one_read_but_a_later_order_reads_again(tmp_path):
    source = ObservationSource(tmp_path)
    reader = Reader()
    source.attach_live_reader(reader)
    queued = threading.Barrier(3)
    lock = threading.Lock()

    class Gate:
        def acquire(self):
            queued.wait(timeout=5)
            lock.acquire()

        def release(self):
            lock.release()

    source._reading = Gate()
    with ThreadPoolExecutor(3) as pool:
        futures = [pool.submit(source.refresh_live, country, only=frozenset({domain}))
                   for country, domain in [(0, "military"), (0, "economy"), (15, "military")]]
        first, second, foreign = [f.result() for f in futures]
    assert first is second and first is not foreign
    assert sorted(reader.reads) == [(0, "economy", "military"), (15, "military")]
    source._reading = lock
    assert source.refresh_live(0, only=frozenset({"military"})) is not first
    assert reader.reads[-1] == (0, "military")


def test_program_shares_only_read_domains_and_invalidates_on_timeline_or_order():
    service = Mock()
    service._in_diplomacy_dialogue.return_value = False
    service.observations.timeline = 1
    service.native_ports.adapters = {"economy_governance": Mock()}
    service.native_ports.invoke.return_value = {"instances": []}
    tools = PlatformTools(service)
    def inspect(args, call):
        if args.get("reload"):
            service.observations.timeline += 1
        return tools.invoke(session_id="s", country_id=0, name="economy_governance__inspect_native_instances",
                            arguments={})
    def write(args, call):
        assert not batch.get()
        return True
    call = ToolCall("s", "t", "id", "run_python", lambda: False)
    code = "quote()\nquote()\nquote(reload=True)\ndo_action()\nresult=quote()"
    tool = python_tool(lambda: [Tool("quote", "", {}, inspect), Tool("do_action", "", {}, write)])
    with measure("id", "run_python") as trace:
        assert tool.handler({"code": code}, call)["result"] == {"instances": []}
    assert service.read_now.call_count == 3 and service.native_ports.invoke.call_count == 4
    assert len(trace["callbacks"]) == 5 and trace["phases"]["interpreter"]["count"] == 1
    assert batch.get() is None


def test_timed_out_script_does_not_start_quotation_when_lock_released():
    service = NS(_lock=threading.Lock(), capabilities=Mock())
    token = cancelled.set(lambda: True)
    try:
        with pytest.raises(InterruptedError):
            query_native_actions(service, action_type="build_district")
    finally:
        cancelled.reset(token)
    service.capabilities.assert_not_called()
    assert not service._lock.locked()


@pytest.mark.parametrize("tier,can_retry", [
    ("indeterminate", False), ("accepted_unverified", False),
    ("rejected_before_post", False), ("rejected_before_post", True),
    ("effect_verified", False),
])
def test_still_open_event_rechecks_its_receipt_before_another_quote(tmp_path, tier, can_retry):
    from iag.platform.office_tasks import pending_event, scope
    from iag.platform.store import PlatformStore

    port = Mock()
    port.inspect_receipt.return_value = NS(outcome_tier=tier,
        evidence={"automatic_retry_permitted": can_retry})
    service = NS(session_id="s", observations=NS(timeline=1),
                 native_ports=NS(adapters={"event_choices": NS(service=lambda *args: port)}),
                 store=PlatformStore(tmp_path/"tasks"))
    book = scope(service, 0, "event_orders")
    event = NS(event_id="event/123/first_contact.5")
    order = {"run_id":"play-"+"a"*32, "pending":True}
    service.store.put(book, "123", order)
    request = NS(action_type="select_event_option", arguments={"instance_id":"a"*32},
                 application_id="event_choices", plan_id="p", node_id="n")
    for _ in range(2):
        service.store.record_agent_receipt("s", 0, "diplomacy", request,
            dict(accepted=True, verified=False, evidence={"outcome_tier":"accepted_unverified"}, **order))
    result = pending_event(service, 0, event, order, book)
    row, = service.store.executions("s", 0)
    assert row["state"] == {"effect_verified":"confirmed_by_packet",
                            "rejected_before_post":"rejected_before_post"}.get(tier, "provisional_pending_save")
    assert row["result"]["verified"] == (tier == "effect_verified")
    assert ("refresh" in result) == can_retry
    kept = service.store.get(book, "123")
    if tier == "effect_verified":
        assert kept["verified"] and not kept["pending"]
    else:
        assert kept == ({} if can_retry else order)
    port.inspect_receipt.assert_called_once_with(request_id=order["run_id"])
    assert len(port.method_calls) == 1
    service.store.put(book, "123", {"run_id":"other"})
    assert pending_event(service, 0, event, order, book) is None
    assert service.store.get(book, "123") == {"run_id":"other"}


def test_warming_a_snapshot_does_not_hold_the_world_reader(tmp_path):
    reader = Reader()
    source = ObservationSource(tmp_path)
    source.attach_live_reader(reader)
    original = reader.read_world
    started, finish = threading.Event(), threading.Event()
    def warm(owner):
        started.set()
        assert finish.wait(5)
    def read(country, only=None):
        snapshot = original(country, only=only)
        snapshot.fleet_profile = warm
        return snapshot
    reader.read_world = read
    with ThreadPoolExecutor(2) as pool:
        tick = pool.submit(source.refresh_live, 0, warm=True)
        try:
            assert started.wait(5)
            query = pool.submit(source.refresh_live, 15, only=frozenset({"economy"}))
            assert query.result(timeout=2).country_id == 15
        finally:
            finish.set()
        assert tick.result().country_id == 0


def test_resolving_a_build_reads_its_own_authorized_capabilities_only():
    from iag.platform.native_ports import NativePorts

    economy = Mock(application_id="economy_governance", domain="economy")
    fleet = Mock(application_id="fleet_operations", domain="military")
    play = economy.service.return_value
    play.capabilities.return_value = [{"action_type":"build_building"}]
    actions = {"build_building"}
    ports = NativePorts([economy, fleet], edition_actions=lambda country: actions)
    assert ports.owner("s", 0, "build_building") == "economy_governance"
    economy.catalog.assert_not_called()
    fleet.catalog.assert_not_called()
    fleet.service.assert_not_called()
    play.capabilities.return_value = []
    assert ports.owner("s", 0, "build_building") is None
    actions.clear()
    play.capabilities.return_value = [{"action_type":"build_building"}]
    assert ports.owner("s", 0, "build_building") is None
