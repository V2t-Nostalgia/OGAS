import json
from types import SimpleNamespace

from iag.harness.context import BaselineResult, compact_building_candidates
from iag.harness.contracts import AgentRole, StructuredPlan
from iag.harness.grounding import TurnGrounding, mark_ungrounded_tasks
from iag.harness.planner import HimaPlanningService
from iag.harness.plans import PlanBook
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import full_config, observation
from iag.rules.parser import Node
from iag.rules.saved_construction import SavedConstruction
from iag.stellaris.state.decision_evidence import project_decision_evidence


def fixture():
    domains = {
        "economy": {"planets": [
            {"planet_id": 3, "colony_id": 536870912,
             "metrics": {"free_workforce_raw": 0, "unemployed_raw": None},
             "zones": [{"zone_id": 343, "type": "zone_research", "buildings": []}]},
            {"planet_id": 5, "colony_id": 77,
             "zones": [{"zone_id": 344, "type": "zone_research", "buildings": [{"type": "building_occupied"}]}],
             "construction": {"pending_items": [{"kind": "building", "building_id": "building_other", "zone_id": "344"}]}},
        ]},
        "research": {"known_technologies": ["tech_known"], "fields": {
            "physics": {"slot_status": "empty", "legal_candidate_ids": ["tech_choice"]},
            "society": {"slot_status": "empty", "legal_candidate_ids": []},
        }},
        "diplomacy": {"contacts": [{"country_id": 9, "contact": True}, {"country_id": 10, "research_agreement": True}]},
        "military": {
            "systems": [{"system_id": 11, "owned_by_owner": True, "hyperlane_neighbors": [90], "owned_planet_ids": [3]},
                        {"system_id": 90, "owner_country_id": 10, "hyperlane_neighbors": [11]},
                        {"system_id": 99, "hyperlane_neighbors": []}],
            "fleets": [{"fleet_id": 3, "movement": {"current_system_id": 11}, "player_controllable": True}],
            "owned_colony_links": [{"colony_id": 536870912, "planet_id": 3}],
        },
    }
    project_decision_evidence(domains)
    obs = observation(domains=domains)
    obs.state["game_version"] = "v4.6.0"
    return obs


def task(name="conditional_review", args=None, **values):
    return {"node_id": "a", "title": "Check the evidence",
            "action": {"action_type": name, "arguments": args if args is not None else {"condition": "Verify it"}},
            **values}


def test_research_roles_typed_ids_and_saved_hyperlanes():
    obs = fixture()
    economy = TurnGrounding(obs, AgentRole.ECONOMY, lambda _: None, read_only=True)
    select = task("recommend_research", {"area": "physics", "selection": "start", "technology_key": "tech_choice"})
    assert economy.task_errors({"tasks": [select]}) == {}
    select["action"]["arguments"]["area"] = "society"
    assert "exact listed candidate" in economy.task_errors({"tasks": [select]})[0][0]
    colony = task(references=[{"kind": "colony", "value": 3}])
    assert "not an observed ID of that kind" in economy.task_errors({"tasks": [colony]})[0][0]
    assert economy.task_errors({"tasks": [task(references=[{"kind": "fleet", "value": 3}])]})

    military = TurnGrounding(obs, AgentRole.MILITARY, lambda _: None, read_only=True)
    route = task("recommend_move", {"fleet_id": 3, "from_system_id": 11, "to_system_id": 90, "condition": "Check passage"},
                 references=[{"kind": "hyperlane", "value": [11, 90]}])
    assert military.task_errors({"tasks": [route]}) == {}
    route["references"].clear()
    route["action"]["arguments"]["to_system_id"] = 99
    assert military.task_errors({"tasks": [route]})[0] == ["11 → 99 is not an observed hyperlane"]


def test_claims_distinguish_unknown_from_false_and_require_matching_provenance():
    obs = fixture()
    evidence = obs.domains["economy"]["employment_evidence"]["536870912"]
    assert evidence["unfilled_workforce_capacity_raw"] == 0
    assert evidence["new_job_staffing"] is None
    ground = TurnGrounding(obs, AgentRole.SUPREME, lambda _: None, read_only=True)
    claims = [
        {"kind": "full_employment", "subject_id": 536870912, "value": True,
         "source": "/domains/economy/employment_evidence/536870912"},
        {"kind": "neighboring_country", "subject_id": 9, "value": True,
         "source": "/domains/diplomacy/contact_evidence/9/adjacency"},
        {"kind": "agreement_presence", "subject_id": 9, "value": False},
        {"kind": "neighboring_country", "subject_id": 10, "value": True,
         "source": "/domains/diplomacy/contact_evidence/10/adjacency"},
        {"kind": "agreement_presence", "subject_id": 10, "value": True,
         "source": "/domains/diplomacy/contact_evidence/10/adjacency"},
    ]
    assert set(ground.claim_errors(claims)) == {0, 1, 2, 4}
    for claim in claims[:3]:
        claim["value"] = None
    claims[2]["source"] = "/domains/diplomacy/contact_evidence/9/agreement"
    claims[4]["source"] = "/domains/diplomacy/contact_evidence/10/agreement"
    assert ground.claim_errors(claims) == {}


def test_saved_building_choices_use_rule_sets_known_tech_and_queued_capacity():
    source = SimpleNamespace(relative_path="common/fixture.txt")
    def members(key, *values):
        return Node(key, children=tuple(Node(None, value=value) for value in values))
    def building(key, sets, technology):
        return Node(key, children=(Node("can_build", value="yes"), members("building_sets", sets),
                                   members("prerequisites", technology)))
    zone = Node("zone_research", children=(Node("max_buildings", value="2"),
                                          members("included_building_sets", "research"),
                                          members("excluded_building_sets", "banned")))
    roots = {
        "zones": [zone],
        "buildings": [building("building_known", "research", "tech_known"),
                      building("building_locked", "research", "tech_locked"),
                      building("building_other", "industrial", "tech_known")],
    }
    rules = SimpleNamespace(package=SimpleNamespace(game_version="4.6.0", status="ready"),
                            saved_construction=SavedConstruction(SimpleNamespace(
                                effective_roots=lambda family: [(source, node) for node in roots.get(family, ())],
                            )),
                            lookup=lambda key, family: True)
    obs = fixture()
    ground = TurnGrounding(obs, AgentRole.ECONOMY, lambda _: rules, read_only=True)
    site, = ground.construction["zones"]
    assert (site["zone_id"], site["occupied"], site["capacity"]) == (343, 0, 2)
    option, = site["options"]
    assert option["building_key"] == "building_known"
    assert option["required_technologies"] == ["tech_known"]
    assert option["prerequisite_status"] == "satisfied_in_save"
    assert option["source"] == "common/fixture.txt:0"
    proposal = task("recommend_building", {"colony_id": 536870912, "planet_id": 3,
                                           "zone_id": 343, "building_key": "building_known"})
    assert ground.task_errors({"tasks": [proposal]}) == {}
    proposal["action"]["arguments"]["building_key"] = "building_locked"
    assert "saved_building_candidates" in ground.task_errors({"tasks": [proposal]})[0][0]


def test_compact_building_evidence_keeps_exact_zone_choices_and_local_limits():
    lab = {"building_key": "building_lab", "source": "common/buildings/base.txt:80",
           "required_technologies": ["tech_lab"], "planet_limit": 3, "empire_remaining": 2,
           "planet_remaining": 1}
    foundry = {**lab, "building_key": "building_foundry", "planet_remaining": None, "planet_limit": None}
    zones = [
        {"colony_id": 10, "planet_id": 3, "zone_id": 5, "capacity": 3, "occupied": 1,
         "queued_reservations": 1, "options": [lab, foundry]},
        {"colony_id": 11, "planet_id": 4, "zone_id": 6, "capacity": 3, "occupied": 0,
         "queued_reservations": 0, "options": [{**lab, "planet_remaining": 3}]},
    ]
    result = compact_building_candidates({"zones": zones, "source": "save", "semantics": "Static evidence."})
    for source, compact in zip(zones, result["zones"], strict=True):
        assert {k: v for k, v in compact.items() if k != "options"} == {
            k: v for k, v in source.items() if k != "options"
        }
        rebuilt = [{**result["building_rules"][option["building_key"]], **option} for option in compact["options"]]
        assert rebuilt == [{k: v for k, v in option.items() if v is not None} for option in source["options"]]
    assert len(result["building_rules"]) == 2
    assert len(result["zones"][1]["options"]) == 1


def test_saved_building_choices_exclude_unproven_required_script_flags():
    source = SimpleNamespace(relative_path="common/buildings/fixture.txt")
    flag = Node("has_country_flag", value="event_unlock")
    owner = Node("owner", children=(flag,))
    zone = Node("zone_research", children=(
        Node("max_buildings", value="2"),
        Node("included_buildings", children=(Node(None, value="all"),)),
    ))
    technology = Node("has_technology", value="tech_fallen")
    fallen = Node("is_fallen_empire", value="yes")
    unlock = Node("potential", children=(Node("owner?", children=(
        Node("OR", children=(fallen, flag, technology)),
    )),))
    build_count = Node("check_variable", children=(Node("which", value="available_builds"),))
    availability = Node("allow", children=(Node("custom_tooltip", children=(
        Node("owner?", children=(Node("OR", children=(build_count, fallen, technology)),)),
    )),))
    roots = {
        "zones": (zone,),
        "buildings": (
            Node("building_event", children=(Node("can_build", value="yes"),
                                            Node("potential", children=(owner,)))),
            Node("building_alternative", children=(Node("can_build", value="yes"),
                Node("allow", children=(Node("owner", children=(
                    Node("OR", children=(flag, Node("has_technology", value="tech_known"))),
                )),)))),
            Node("building_fallen", children=(Node("can_build", value="yes"), unlock, availability)),
        ),
    }
    evidence = SavedConstruction(SimpleNamespace(
        effective_roots=lambda family: [(source, node) for node in roots.get(family, ())],
    ))
    domains = fixture().domains
    offered = evidence.candidates(domains["economy"], domains["research"])
    assert [option["building_key"] for site in offered for option in site["options"]] == ["building_alternative"]
    domains["research"]["known_technologies"].append("tech_fallen")
    offered = evidence.candidates(domains["economy"], domains["research"])
    assert {option["building_key"] for site in offered for option in site["options"]} == {
        "building_alternative", "building_fallen",
    }


def test_saved_building_choices_check_origin_from_effective_inline_rules():
    source = SimpleNamespace(relative_path="common/fixture.txt")
    potential = Node("potential", children=(Node("owner", children=(Node("is_wilderness_empire", value="yes"),)),))
    roots = {
        "zones": (Node("zone_research", children=(Node("max_buildings", value="2"),
                  Node("included_buildings", children=(Node(None, value="all"),)))),),
        "scripted_triggers": (Node("is_wilderness_empire",
                                  children=(Node("has_origin", value="origin_wilderness"),)),),
        "buildings": (Node("building_wilderness", children=(Node("can_build", value="yes"),
                                                            Node("inline_script", value="wilderness"))),),
    }
    construction = SavedConstruction(SimpleNamespace(
        effective_roots=lambda family: [(source, node) for node in roots[family]],
        inline_nodes=lambda script: (source, (potential,)) if script == "wilderness" else None,
    ))
    domains = fixture().domains
    country = domains["economy"]["country"] = {"origin": "origin_default"}
    assert not construction.candidates(domains["economy"], domains["research"])
    country["origin"] = "origin_wilderness"
    offered = construction.candidates(domains["economy"], domains["research"])
    assert [row["building_key"] for site in offered for row in site["options"]] == ["building_wilderness"]
    country["origin"] = None
    assert not construction.candidates(domains["economy"], domains["research"])


def test_invalid_and_dependent_nodes_never_create_schedule_rows(tmp_path):
    ground = TurnGrounding(fixture(), AgentRole.ECONOMY, lambda _: None, read_only=False)
    bad = task("build_building", {"colony_id": 3})
    dependent = task("build_building", {"colony_id": 536870912}, depends_on=["a"])
    dependent["node_id"] = "b"
    good = task("build_building", {"colony_id": 536870912})
    good["node_id"] = "c"
    document = {"plan_id": "plan", "title": "Plan", "objective": "Improve", "role": "economy",
                "tasks": [bad, dependent, good]}
    mark_ungrounded_tasks(document, ground.task_errors(document))
    store = HarnessStore(tmp_path / "plan.sqlite3")
    book = PlanBook(store)
    saved = book.persist("s", "c", StructuredPlan.model_validate(document), current_date="2200.01.01")
    assert [task["node_id"] for task in saved["schedule"]] == ["c"]
    assert json.loads(json.dumps(saved))["plans"][0]["plan"]["tasks"][1]["grounding_errors"] == [
        "dependency a is ungrounded"
    ]


def test_strategic_review_repairs_missing_summary_before_display():
    calls = []

    def complete(endpoint, messages, **options):
        calls.append(messages)
        response = {"objectives": ["Review the save"]}
        if len(calls) == 2:
            response["strategy_summary"] = "Keep options open."
        return {"content": json.dumps(response)}

    planner = HimaPlanningService(full_config(), completion_fn=complete,
                                  rules_provider=lambda _: None, read_only_planning=True)
    result = planner.plan_leader(fixture(), BaselineResult(baseline={}), "", "", [])
    assert result.leader_directive["strategy_summary"] == "Keep options open."
    assert result.model_calls == 2
    assert "strategy_summary is required" in calls[1][-1]["content"]
