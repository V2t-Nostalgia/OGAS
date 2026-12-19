import json
from threading import RLock
from types import SimpleNamespace as S

import pytest

from iag.harness.native import NativeHarnessAdapter
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError
from iag.stellaris.execution.product_actions import WINDOWS_462


@pytest.fixture
def menu():
    client = NativeRuntimeClient()
    session = dict(platform='windows-x64', country_id=1, build_id=WINDOWS_462,
                   world_identity=41, instance_id=17, token='a'*64)
    frame = dict(world_identity=41, instance_id=17, game_date=101, paused=True, country_id=1)
    observed = dict(game_date='2230.01.01', snapshot_id='s1')
    countries = {1: 'relations_manager={ relation={ country=0 contact=yes communications=yes } }',
                 0: '', 3: ''}
    index = S(optional_numeric_map=lambda key: countries)
    saved = S(snapshot=S(index=index), same_version=True, visible=observed)
    provider = S(context=session, _operator=S(), world=S(context={}, invalidate_observations=lambda: None))
    service = S(authority=S(actor_country_id=1, application_id='etc'), campaign_id='session',
                provider=provider, _lock=RLock(), _frame=lambda: dict(frame), client=client,
                capabilities=lambda: [], department_snapshot_source=lambda _: saved)
    client.inspect_campaign_identity = lambda: dict(player_country_id=1, date='2230.01.01')
    adapter = NativeHarnessAdapter({('session','1','etc'):service}, application_id='etc', domain='diplomacy')
    requests = []
    response = dict(schema='ogas.diplomatic_menu.v1', country_id=1, target_country_id=0, can_open=True,
        reason_text='', items=[dict(action_key='action_embassy', possible=True, enabled=True, reason_text=''),
        dict(action_key='action_unregistered', possible=True, enabled=False, reason_text='Already active.'),
        dict(action_key='action_visible_unavailable', possible=False, enabled=False, reason_text='')])

    def exchange(payload):
        parts = payload.decode().strip().split('\t')
        requests.append(parts)
        assert parts[2:] == ['inspect_diplomatic_menu','1','41','17','a'*64,'101','0']
        return '\t'.join([*parts[:3], 'confirmed', WINDOWS_462, '1', json.dumps(response), 'diplomatic_menu_current'])

    client._exchange = exchange
    def query(target=0):
        return adapter.invoke(session_id='session', country_id='1', name='inspect_diplomatic_menu',
                              arguments={'target_country_id':target})
    def tools():
        return [q for q in adapter.catalog(session_id='session',country_id='1') if q.name=='inspect_diplomatic_menu']
    return S(**locals())


@pytest.fixture
def bar(menu):
    payload = dict(schema="ogas.player_topbar.v1", country_id=1, alerts=["alert_negative_income"],
                   notifications=[dict(type_key="EVENT_MESSAGE_TYPE", widget_attached=attached)
                                  for attached in (True, False)])

    def exchange(request):
        parts = request.decode().strip().split('\t')
        menu.requests.append(parts)
        assert parts[2:] == ["inspect_player_topbar", "1", "41", "17", "a"*64, "101"]
        return '\t'.join([*parts[:3], "confirmed", WINDOWS_462, "1", json.dumps(payload), "player_topbar_current"])

    def query(**args):
        return menu.adapter.invoke(session_id="session", country_id="1", name="inspect_player_topbar",
                                   arguments=args)
    menu.client._exchange = exchange
    return S(**locals())


def test_topbar_reads_controller_icons_without_actions(menu, bar):
    tool, = (q for q in menu.adapter.catalog(session_id="session", country_id="1")
             if q.name == "inspect_player_topbar")
    assert tool.read_only and not tool.parameters["properties"]
    assert bar.query() == dict(**bar.payload, **menu.observed)
    assert len(menu.requests) == 1


def test_topbar_has_no_actor_selector(menu, bar):
    with pytest.raises(ValueError):
        bar.query(country_id=2)
    menu.session["execution_scope"] = {"kind": "managed_empire"}
    with pytest.raises(ValueError):
        bar.query()
    assert not menu.requests


@pytest.mark.parametrize("initially_paused", [True, False])
def test_running_topbar_takes_the_native_observation_date(menu, bar, initially_paused):
    menu.frame["paused"] = initially_paused
    menu.client.inspect_campaign_identity = lambda: dict(player_country_id=1, live_topbar=True)
    def live(request):
        parts = request.decode().strip().split("\t")
        assert parts[-1] == "live"
        menu.frame["paused"] = False
        menu.frame["game_date"] += 1
        response = json.dumps(dict(bar=bar.payload, date="2230.01.02"))
        return "\t".join([*parts[:3], "confirmed", WINDOWS_462, "1", response, "player_topbar_current"])
    menu.client._exchange = live
    result = bar.query()
    assert result["game_date"] == "2230.01.02" and result["snapshot_id"] is None


def test_topbar_frame_cannot_cross_date(menu, bar):
    def crossed(request):
        menu.frame["game_date"] += 1
        return bar.exchange(request)
    menu.client._exchange = crossed
    with pytest.raises(ValueError, match="boundary"):
        bar.query()


@pytest.mark.parametrize("invalid", [dict(country_id=0), dict(alerts=["wrong"]),
                                     dict(notifications=[dict(type_key="event", widget_attached=1)]),
                                     dict(notifications=[dict(type_key="event", widget_attached=True, receiver=2)])])
def test_topbar_rejects_foreign_or_malformed_response(bar, invalid):
    bar.payload.update(invalid)
    with pytest.raises(NativeRuntimeError):
        bar.query()


def test_reads_unregistered_and_disabled_without_authorizing(menu):
    tool, = menu.tools()
    assert tool.read_only and tool.domain == 'diplomacy'
    result = menu.query()
    assert result['items'] == menu.response['items']
    assert result['ignores_cost'] and result['snapshot_id'] == 's1'
    assert len(menu.requests) == 1


@pytest.mark.parametrize('target', [1, 3, False, '0', 17])
def test_out_of_scope_does_not_query(menu, target):
    with pytest.raises(ValueError):
        menu.query(target)
    assert not menu.requests


def test_reject_changed_frame(menu):
    original = menu.client._exchange
    def crossed(payload):
        menu.frame['game_date'] += 1
        return original(payload)
    menu.client._exchange = crossed
    with pytest.raises(ValueError, match='boundary'):
        menu.query()


def test_reject_other_build(menu):
    menu.session['build_id'] = 'different'
    assert menu.tools() == []
    with pytest.raises(ValueError):
        menu.query()
    assert not menu.requests


def test_managed_menu_requires_controller_binding(menu):
    menu.session["execution_scope"] = {"kind": "managed_empire"}
    assert menu.tools() == []
    with pytest.raises(ValueError):
        menu.query()
    assert not menu.requests


def test_managed_menu_uses_claimed_empire_and_its_contacts(menu):
    menu.session.update(execution_scope={"kind": "managed_empire"}, controller_country_id=2)
    menu.client.inspect_campaign_identity = lambda: dict(player_country_id=2, date='2230.01.01')
    assert len(menu.tools()) == 1
    assert menu.query()["country_id"] == 1
    menu.client.inspect_campaign_identity = lambda: dict(player_country_id=4, date='2230.01.01')
    with pytest.raises(ValueError):
        menu.query()
    assert len(menu.requests) == 1


def test_managed_notifications_reject_controller_icons(menu, bar):
    menu.session.update(execution_scope={"kind": "managed_empire"}, controller_country_id=2)
    menu.client.inspect_campaign_identity = lambda: dict(player_country_id=2, date='2230.01.01')
    with pytest.raises(NativeRuntimeError):
        bar.query()
    bar.payload["alerts"] = None
    with pytest.raises(NativeRuntimeError):
        bar.query()
    for note in bar.payload["notifications"]:
        note["widget_attached"] = None
    assert bar.query() == dict(**bar.payload, **menu.observed)
    bar.payload["alerts"] = ["alert_unlock_tradition", "alert_unspent_leader_trait_points",
                             "alert_council_agenda_ready_for_activation", "alert_assign_advocate",
                             "alert_capped_resources", "alert_resource_shortage", "alert_low_stability",
                             "alert_physics_research", "alert_society_research", "alert_engineering_research",
                             "alert_unlock_ascension_perk", "alert_unassigned_leader",
                             "alert_first_contact_stage_done", "alert_available_council_agenda"]
    assert bar.query()["alerts"] == bar.payload["alerts"]
    bar.payload["alerts"] = []
    assert bar.query()["alerts"] == []
    from iag.stellaris.execution.topbar_alerts import ALERT_DEPARTMENTS
    bar.payload["alerts"] = list(ALERT_DEPARTMENTS)
    assert len(bar.payload["alerts"]) == 74
    assert bar.query()["alerts"] == bar.payload["alerts"]
    bar.payload["alerts"] = ["alert_unknown"]
    with pytest.raises(NativeRuntimeError):
        bar.query()


def test_no_communication_preserves_reason(menu):
    menu.response.update(can_open=False, items=[], reason_text="Communications required")
    blocked = menu.query()
    assert not blocked["can_open"] and blocked["items"] == []
    assert blocked["reason_text"] == "Communications required"


@pytest.mark.parametrize('invalid', [dict(country_id=3), dict(target_country_id=2),
                                     dict(can_open=False), dict(items=[dict(enabled=1)])])
def test_reject_wrong_identity_or_malformed(menu, invalid):
    menu.response.update(invalid)
    with pytest.raises(NativeRuntimeError):
        menu.query()
