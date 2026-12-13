"""Paused native quotes are independent of eligibility and AI acceptance."""
from types import SimpleNamespace as S

import pytest

from iag.stellaris.execution import windows_department as dept
from iag.stellaris.execution.product_actions import WINDOWS_462
from iag.stellaris.execution.tests.test_native_capabilities import validation
from iag.stellaris.execution.tests.test_windows_department import provider
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.mark.parametrize(("action", "operation", "amount"), [
    ("join_galactic_community", None, 100),
    ("leave_galactic_community", None, 108),
    ("leave_galactic_community", None, 173.5),
    ("propose_subject_agreement", "demand_subjugation", 50),
    ("propose_subject_agreement", "ask_to_become_subjugated", 50),
    ("join_galactic_community", None, None),
    ("propose_subject_agreement", "demand_subjugation", None),
])
def test_paused_diplomatic_price(tmp_path, action, operation, amount):
    p = provider(tmp_path, WINDOWS_462)
    frame = dict(world_identity=20, instance_id=30, country_id=0, game_date=42, paused=True, post_invocations=0)
    members = "0 8" if action == "leave_galactic_community" else "8"
    index = WorldStateIndex(
        "country=\n{\n0=\n{\nname=X\nrelations_manager={relation={country=8 contact=yes}}\n}\n"
        "8=\n{\ntype=default\n}\n}\n"
        "galactic_community={\nmembers={ " + members + " }\n}\n")
    saved = S(actor=0, same_version=True, visible={"game_date": "2262.02.14", "snapshot_id": "a"*64},
              snapshot=S(index=index))
    target = {"operation": operation, "target_country_id": 8} if operation else {}
    cost = None if amount is None else {"influence": int(amount * 100000)}

    def validate(**kwargs):
        cap = S(command_name=kwargs["command_name"], class_name="", context=p.store.context,
                candidate_id=kwargs["candidate_identity"], bindings=kwargs["bindings"])
        return validation(cap).model_copy(update={
            "native_cost": cost, "native_cost_source": "current_engine" if cost else "unknown"})

    p.client = S(inspect_campaign_identity=lambda: {"date": "2262.02.14", "player_country_id": 0},
                 describe_recovered_commands=lambda **kw: S(commands=tuple(dept.COMMANDS.values())),
                 validate_constraint_candidate=validate)
    service = S(provider=p, client=p.client, store=p.store, authority=S(actor_country_id=0),
                department_snapshot_source=lambda country: saved, _frame=lambda: frame,
                _record_offer=lambda *args: args[-1])
    result = dict(instances=[], rejected=[], coverage=dict(validation_attempts=0, validated=0),
                  ranking=dict(order_by=[]))
    offer, = dept.query(service, frame, {"action_type": action}, target, {}, {}, 1, result)["instances"]
    assert offer["price_status"] == ("current_engine" if cost else "unknown")
    assert offer["price_native_fixed"] == cost
    assert offer["price"] == ({"influence": amount} if cost else None)
    if operation:
        assert offer["diplomatic_quote"]["acceptance"]["status"] == "unknown"
