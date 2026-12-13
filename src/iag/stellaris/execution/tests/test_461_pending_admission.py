"""Exact-build transport admission is separate from live evidence and grants."""
from types import SimpleNamespace as S
import pytest
from iag.stellaris.execution import product_actions as actions
from iag.stellaris.execution import managed_pending_product as pending
from iag.stellaris.execution import windows_player_events as events
from iag.stellaris.execution.windows_managed_pending import PendingRoute

@pytest.mark.parametrize('build,allowed',[(actions.WINDOWS_461,True),('sha256:unknown',False)])
def test_new_pending_transports_accept_only_declared_exact_builds(build,allowed):
    provider=S(context={'platform':'windows-x64','build_id':build},store=S(context=S(build_id=build)))
    assert events.supported(provider)is allowed
    assert pending.supported(provider)is allowed
    context={**provider.context,'country_id':0,'world_identity':2,'instance_id':3,'token':'a'*64}
    if allowed:PendingRoute(S(),context,local_player=True)
    else:
        with pytest.raises(ValueError,match='exact Windows'):PendingRoute(S(),context,local_player=True)

def test_patch_merge_does_not_promote_execution_or_quote_qualification():
    names=('upgrade_fleet','repair_fleet','reinforce_selected_fleet','return_fleet_to_base',
           'research_anomaly','excavate_archaeological_site','start_special_project','assign_special_project')
    for name in names:
        row=actions.PRODUCT_ACTIONS[name]
        assert row.desktop_qualification_for(actions.WINDOWS_461)=='qualification_pending'
        assert row.quote_totals_pending_for(actions.WINDOWS_461)
        assert not row.default_enabled
    for name in ('select_event_option','respond_to_diplomatic_action','vote_on_diplomatic_action','cast_galactic_vote'):
        row=actions.PRODUCT_ACTIONS[name]
        assert row.desktop_qualification_for(actions.WINDOWS_461)=='qualification_pending'
        assert not row.default_enabled
