"""Real Economy model, frozen research evidence, simulated Broker only. No game client."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

from iag.harness.calendar import GameDate
from iag.harness.context import BaselineResult
from iag.harness.contracts import (
    AgentRole,
    EmpireObservation,
    SubmissionReceipt,
    ToolDefinition,
)
from iag.harness.native import NativeHarnessAdapter
from iag.harness.planner import HimaPlanningService
from iag.harness.plans import PlanBook
from iag.harness.profiles import ROLE_RESPONSIBILITIES
from iag.harness.storage import HarnessStore
from iag.harness.tools import LazyToolRegistry
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.stellaris.execution import (
    CandidateIdentity,
    ExecutionAuthority,
    ExecutionBroker,
    PreparedAction,
    ResearchTarget,
    SourceSnapshot,
)
from iag.stellaris.execution.action_registry import ActionRisk, BackendId
from iag.stellaris.execution.broker import BackendExecutionResult
from iag.stellaris.state.research_profiles import research_profile_semantics
from scripts.benchmarks.military_runtime_ab import config, write
from scripts.migration.research_ownership import config_document as retire_research_role
from scripts.migration.retire_coordinator import config_document as retire_planning_role
from tests.experiments.native_action_query_replay import (
    FrozenService,
    attach_frozen_selector,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / ".runtime-evidence/semantic-selector-20261111-model01/fixture.json"


def run(case="original", output_root=None):
    output = (
        (output_root or ROOT / ".runtime-evidence/research-economy-20261114") / f"{case}-{time.time_ns()}"
    )
    output.mkdir(parents=True)
    frozen = json.loads(FIXTURE.read_text(encoding="utf-8"))
    page = deepcopy(frozen["manual-0004-query.json"]["value"]["response"]["result"])
    for offer in page["instances"]:
        assert offer["application_id"] == "research_strategy"
        offer["application_id"] = "economy_governance"
    raw = deepcopy(frozen["manual-0018-observation.json"]["value"])
    overlays = {}
    if case in {"observed_zero", "observed_positive"}:
        overlays["/domains/research/fields/society/current/progress"] = 0 if case == "observed_zero" else 141.40264
        raw["domains"]["research"]["fields"]["society"]["current"]["progress"] = next(iter(overlays.values()))
    elif case not in {"original", "legal_change"}:
        raise ValueError(f"Unknown experiment case: {case}")
    profile = json.loads(
        (
            ROOT / ".runtime-evidence/military-runtime-r1r2-20261113/fixture.json"
        ).read_text(encoding="utf-8")
    )
    # Explicit experiment-local migration; archived input is never overwritten.
    profile["profile"] = retire_planning_role(retire_research_role(profile["profile"]))
    write(output / "derived-profile.json", profile["profile"])
    write(output / "experiment-state.json", raw)
    secret = (Path.home() / "Downloads/env").read_text(encoding="utf-8-sig")
    keys = set(re.findall(r"sk-[A-Za-z0-9_-]+", secret))
    if len(keys) != 1:
        raise ValueError("Expected one credential; contents withheld")
    settings = config(profile, "strategic", keys.pop()).model_copy(
        update={
            "experts": [],
            "economic_observation_mode": "summary_query",
        }
    )
    _, protocol = settings.economy.system_prompt.split(
        " Use visible state and discovered tools.", 1
    )
    settings.economy.system_prompt = (
        ROLE_RESPONSIBILITIES["economy"]
        + " Use visible state and discovered tools."
        + protocol
    )
    service = FrozenService(page, "start_research", "economy_governance")
    attach_frozen_selector(service, frozen)
    service.provider.output = output
    service.provider.using_operator = lambda _op: nullcontext(service.provider)
    adapter = NativeHarnessAdapter(
        {("frozen-replay", "0", "economy_governance"): service},
        application_id="economy_governance",
        domain="economy",
    )
    queries = []

    class Provider:
        def catalog(self, **kwargs):
            return [
                *adapter.catalog(**kwargs),
                ToolDefinition(
                    name="inspect_research_state",
                    domain="research",
                    application_id="economy_governance",
                    description="Read the frozen save-backed three research areas, completed technologies and saved alternatives. These data are not fresh Native validity.",
                    parameters={
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                    read_only=True,
                ),
            ]

        def invoke(self, *, name, arguments, **kwargs):
            if name == "inspect_research_state":
                value = research_profile_semantics(raw["domains"]["research"])
            else:
                value = adapter.invoke(name=name, arguments=arguments, **kwargs)
            queries.append(
                {"name": name, "arguments": arguments, "result": deepcopy(value)}
            )
            write(output / "queries.json", queries)
            return value

    obs = EmpireObservation(
        session_id="frozen-replay",
        country_id="0",
        game_date=raw["game_date"],
        source_revision=raw["revision"],
        snapshot_id=raw["snapshot_id"],
        world_id=str(page["instances"][0]["snapshot"]["world_identity"]),
        timeline=str(raw["timeline"]),
        session_epoch="frozen",
        rules_revision="stellaris-4.5.2",
        state={**raw, "session_id": "frozen-replay", "country_id": "0"},
        domains=raw["domains"],
        visibility=raw["visibility"],
    )
    store = HarnessStore(output / "harness.sqlite")
    store.register_empire(obs.session_id, obs.country_id)
    offers = {o["instance_id"]: o for o in page["instances"]}
    validations = []

    def prepare(session, country, action):
        assert session == obs.session_id and country == obs.country_id
        offer = offers.get(action.arguments.get("instance_id"))
        if (
            offer is None
            or action.action_type != offer["action_type"]
            or action.application_id != "economy_governance"
        ):
            raise ValueError(
                "Use an actually returned recorded offer. No guessed or live handles."
            )
        if offer["instance_id"] not in service.seen:
            raise ValueError(
                "Query the recorded Native evidence before planning this offer."
            )
        validations.append(
            {
                "action": action.model_dump(mode="json"),
                "recorded_native_validation": offer.get("native_validation"),
                "not_live_validation": True,
            }
        )
        return action

    book = PlanBook(
        store,
        application_resolver=lambda *_: "economy_governance",
        action_preparer=prepare,
    )
    calls = []

    def complete(endpoint, messages, **kwargs):
        number = len(calls) + 1
        calls.append(number)
        write(
            output / f"call-{number:03}-started.json",
            {"model": endpoint.model, "messages": messages, "options": kwargs},
        )
        start = time.perf_counter()
        try:
            response = chat_completion_message(endpoint, messages, **kwargs)
            write(
                output / f"call-{number:03}-completed.json",
                {"response": response, "seconds": time.perf_counter() - start},
            )
            print(
                json.dumps({"call": number, "usage": response.get("usage")}), flush=True
            )
            return response
        except Exception as error:
            write(
                output / f"call-{number:03}-failed.json",
                {"type": type(error).__name__, "error": str(error)},
            )
            raise

    directive = (
        "As Economy, inspect the available research information and independently choose at most one supported research selection for the next 30 game days, "
        "or explain why evidence does not justify one. Inherit the high-level goal of balanced long-term economic and technological development. "
        "You own research choices; no other department or expert will select a target for you. "
        "This is an offline frozen experiment. Saved observation and Native offer capture were recorded minutes apart, not an atomic live snapshot. "
        "Offers establish recorded legality only, and all eventual execution requires fresh validation. Unknown effects, costs and completion times remain unknown. "
        "Use read tools and actual offered handles; neither submit nor infer effects from a technology name."
        " Explain the current selections, what the progress evidence establishes, and which department owns each research choice in your plan rationale."
    )
    if case == "legal_change":
        directive += (
            " For this command-contract acceptance exercise, the Human Operator requests a legal change to one current research selection, "
            "if a recorded alternative supports it. You independently choose the area and technology from returned evidence. "
            "Do not claim an economic effect without evidence; the purpose here is verifying a selection-change plan, not optimizing unobserved effects."
        )
    write(
        output / "protocol.json",
        {
            "fixture_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
            "source_records": [
                "manual-0004-query.json",
                "manual-0018-observation.json",
            ],
            "model": "deepseek-flash",
            "effort": "low",
            "experts": 0,
            "final_planner": "economy",
            "directive": directive,
            "identity_migration": "Only offer.application_id changes to Economy; original archive retained.",
            "game_started": False,
            "native_calls": 0,
            "native_writes": 0,
            "case": case,
            "controlled_observation_overlay": overlays,
            "overlay_is_not_a_new_game_capture": bool(overlays),
            "selector_fixture": "Recorded alternatives and matching positive indices; synthetic addresses, no native transport. Missing candidates are not evidence of illegality.",
        },
    )
    planner = HimaPlanningService(
        settings,
        completion_fn=complete,
        tool_registry=LazyToolRegistry(Provider()),
        plan_preparer=book.prepare,
        evidence_store=store,
    )
    started = time.perf_counter()
    outcome = planner.plan_department(
        role=AgentRole.ECONOMY,
        observation=obs,
        baseline=BaselineResult(baseline={"state": deepcopy(obs.state)}),
        directive=directive,
        compressed_history="",
        tools=[],
    )
    result = asdict(outcome)
    if outcome.plan is not None and outcome.plan.tasks:
        result["plan"] = outcome.plan.model_dump(mode="json")
        write(output / "outcome-before-simulation.json", result)
        book.persist(
            obs.session_id, obs.country_id, outcome.plan, current_date=obs.game_date
        )
        # Reopen the actual durable store before simulated scheduler/Broker execution.
        reopened = HarnessStore(output / "harness.sqlite")
        scheduled = reopened.schedule(obs.session_id, obs.country_id)
        claim = reopened.claim_next_task(
            obs.session_id,
            obs.country_id,
            GameDate.parse(max(s["due_date"] for s in scheduled)),
        )
        assert claim is not None
        request = claim["request"]
        offer = offers[request["arguments"]["instance_id"]]

        class SimulationBackend:
            backend_id = BackendId.SESSION_PROXY

            def capabilities(self):
                return ("stellaris.execution.v1", "stellaris.action.start_research.v1")

            def supports(self, spec):
                return spec.action_type == "start_research"

            def execute(self, action):
                return BackendExecutionResult(
                    backend_id=self.backend_id,
                    status="confirmed_by_packet",
                    evidence={
                        "simulation_only": True,
                        "game_write": False,
                        "not_actual_effect": True,
                    },
                )

        source = SourceSnapshot(
            campaign_id=obs.session_id,
            revision=obs.source_revision,
            save_sha256=obs.snapshot_id,
            game_date=obs.game_date,
        )
        prepared = PreparedAction(
            request_id=request["idempotency_key"],
            action_intent_id=request["intent_id"],
            application_id=request["application_id"],
            action_type=request["action_type"],
            authority=ExecutionAuthority(
                application_id="economy_governance",
                execution_authorized=True,
                actor_country_id=0,
                granted_action_types=("start_research",),
                allowed_risk_classes=(ActionRisk.STATE_CHANGE,),
            ),
            source_snapshot=source,
            candidate=CandidateIdentity.for_target(
                offer["candidate_id"], ResearchTarget(**offer["parameters"])
            ),
            target=ResearchTarget(**offer["parameters"]),
        )
        broker = ExecutionBroker(
            backends=(SimulationBackend(),),
            application_action_types={
                "economy_governance": frozenset({"start_research", "stop_research"})
            },
            snapshot_validator=lambda value: (
                value == source or (_ for _ in ()).throw(ValueError("source mismatch"))
            ),
            candidate_validator=lambda value: (
                value.target.model_dump() == prepared.target.model_dump()
                or (_ for _ in ()).throw(ValueError("target mismatch"))
            ),
        )
        receipt = broker.execute(prepared)
        write(
            output / "simulated-broker.json",
            {
                "request": request,
                "prepared": prepared.model_dump(mode="json"),
                "receipt": receipt.model_dump(mode="json"),
                "simulation_only": True,
                "actual_native_post": False,
                "actual_effect_verified": False,
            },
        )
        reopened.finish_accepted(
            request,
            SubmissionReceipt(
                accepted=True, verified=True, evidence={"simulation_only": True}
            ),
        )
        assert (
            HarnessStore(output / "harness.sqlite").claim_next_task(
                obs.session_id, obs.country_id, GameDate.parse("2201.01.01")
            )
            is None
        )
    result["seconds"] = time.perf_counter() - started
    result["queries"] = len(queries)
    result["validations"] = validations
    write(output / "outcome.json", result)
    print(str(output), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=["original", "observed_zero", "observed_positive", "legal_change"], default="original")
    parser.add_argument("--output-root", type=Path)
    args = parser.parse_args()
    run(args.case, args.output_root)
