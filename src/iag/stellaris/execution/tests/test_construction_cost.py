from copy import deepcopy
from types import SimpleNamespace
import pytest

from iag.stellaris.execution.construction_cost import annotate_construction_cost, cost_context
from iag.stellaris.execution.construction_search import present_search


def branch(predicate, expected, cost, *, scope="from"):
    return {"when": [["trigger", "=", [[scope, "?=", [[predicate, "=", expected]]]]]],
            "base_cost": cost, "final_charge": "unknown"}


def result(*branches):
    return {"instances": [{"building": "mine", "effects": [], "conditional_cost_vectors": list(branches)}]}


def context():
    return {"date": "2200.01.01", "facts": {"is_nomadic": {"value": False, "source": "saved capital"}},
            "stock": {"minerals": 217.4}}


def test_cost_branch_resolution_and_stock_gap():
    page = result(branch("is_nomadic", "yes", {"gas": 40}), branch("is_nomadic", "no", {"minerals": 400}))
    before = deepcopy(page)
    annotate_construction_cost(page, context())
    shown = present_search(page, "test")
    costs = shown["instances"][0]["cost_assessment"]
    assert costs["definition_cost"] == {"minerals": 400}
    assert costs["saved_stock_comparison"] == "insufficient"
    assert costs["shortfall"] == {"minerals": 182.6}
    assert costs["excluded_branches"] == 1
    assert shown["cost_assessment"]["predicate_evidence"]["is_nomadic"]["source"] == "saved capital"
    assert "conditional_cost_vectors" not in shown["instances"][0]
    assert page["instances"][0]["conditional_cost_vectors"] == before["instances"][0]["conditional_cost_vectors"]


def test_cost_unknown_trigger_and_missing_stock_do_not_become_unaffordable():
    page = result(branch("is_nomadic", "no", {"minerals": 200}), branch("custom_mod_predicate", "yes", {"gas": 40}))
    annotate_construction_cost(page, context())
    costs = page["instances"][0]["cost_assessment"]
    assert costs["definition_cost"] is None and costs["saved_stock_comparison"] == "unknown"
    assert costs["remaining_branches"][1]["applicability"] == "undetermined"
    page = result(branch("is_nomadic", "no", {"gas": 40}))
    annotate_construction_cost(page, context())
    costs = page["instances"][0]["cost_assessment"]
    assert costs["saved_stock_comparison"] == "unknown" and costs["unobserved_stock_resources"] == ["gas"]
    assert costs["shortfall"] == {}


def test_explicit_nomadic_flag_controls_the_scope_even_with_default_origin():
    country = 'type=default is_nomadic=yes government={origin=origin_default authority=auth_democratic}'
    index = SimpleNamespace(numeric_map=lambda _name: {8: country})
    load = SimpleNamespace(game_version="4.6.0", layers=[SimpleNamespace(descriptor_path=None)])
    visible = {"game_version": "4.6.0", "game_date": "2200.01.01", "domains": {
        "economy": {"country": {"stockpile": {"gas": 80}}}}}
    page = result(branch("is_nomadic", "yes", {"gas": 40}), branch("is_nomadic", "no", {"minerals": 400}))
    observed = cost_context(index, 8, visible, load)
    assert observed["facts"]["is_nomadic"] == {"value": True, "source": "country/8/is_nomadic=yes"}
    annotate_construction_cost(page, observed)
    assert page["instances"][0]["cost_assessment"]["definition_cost"] == {"gas": 40}
    assert page["instances"][0]["cost_assessment"]["saved_stock_comparison"] == "covered"


def test_omitted_resource_is_zero_only_for_an_observed_complete_stockpile():
    page = result(branch("is_nomadic", "no", {"sr_zro": 20}))
    annotate_construction_cost(page, {**context(), "complete_stock": True})
    costs = page["instances"][0]["cost_assessment"]
    assert costs["saved_stock_comparison"] == "insufficient"
    assert costs["shortfall"] == {"sr_zro": 20}
    incomplete = result(branch("is_nomadic", "no", {"sr_zro": 20}))
    annotate_construction_cost(incomplete, context())
    assert incomplete["instances"][0]["cost_assessment"]["saved_stock_comparison"] == "unknown"


@pytest.mark.parametrize('version', ('4.6.1', '4.6.2'))
def test_patch_cost_context_requires_the_same_supported_save_and_rule_version(version):
    index = SimpleNamespace(numeric_map=lambda _: {8:'type=default is_nomadic=yes government={origin=origin_default}'})
    visible = {'game_version':version,'game_date':'2200.01.01','domains':{}}
    load = SimpleNamespace(game_version=version,layers=[SimpleNamespace(descriptor_path=None)])
    assert cost_context(index,8,visible,load)['date']=='2200.01.01'
    load.game_version='4.6.0'
    assert cost_context(index,8,visible,load) is None
    load.game_version='4.6.3'
    assert cost_context(index,8,{**visible,'game_version':'4.6.3'},load) is None
