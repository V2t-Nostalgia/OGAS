"""Frozen model-only military R1/R2 comparison. No game or Native client exists here."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tarfile
import threading
import time
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from iag.harness.context import BaselineResult
from iag.harness.contracts import (
    AgentRole,
    EmpireObservation,
    HarnessConfig,
    ToolDefinition,
)
from iag.harness.planner import HimaPlanningService
from iag.harness.storage import HarnessStore
from iag.harness.tools import LazyToolRegistry
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.platform.observation import ObservationSource
from iag.stellaris.state.fleet_profiles import extract_fleet_profiles
from iag.stellaris.state.planet_profiles import load_gamestate
from iag.stellaris.state.state_index import WorldStateIndex

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / ".runtime-evidence/military-runtime-r1r2-20261113"
ARCHIVE = (
    ROOT
    / ".runtime-evidence/phase2-4.5.2-20261021-01/ftl-20261111/ftl-strategy-20261113-03-public.tar.gz"
)
SAVE = ROOT / ".runtime-evidence/starbase-identity-20261113/source.sav"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def key(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def prepare():
    with tarfile.open(ARCHIVE) as archive:
        names = archive.getnames()

        def read(suffix):
            return json.load(
                archive.extractfile(next(n for n in names if n.endswith(suffix)))
            )

        profile = read("/ready.json")["model_profile"]
        directive = read("/exercise-directive.json")["text"]
        calls = [
            read(n)
            for n in names
            if n.endswith("/started.json") and "/model-calls/" in n
        ]
        calls.sort(key=lambda d: d["utc"])
    schemas = {
        t["function"]["name"]: t["function"]
        for c in calls
        for t in c["options"].get("tools", [])
    }
    functions, records, seen = {}, [], set()
    for call in calls:
        for message in call["messages"]:
            for tc in message.get("tool_calls", []):
                functions[tc["id"]] = tc["function"]
            if (
                message.get("role") != "tool"
                or message.get("tool_call_id") not in functions
            ):
                continue
            function = functions[message["tool_call_id"]]
            if not function["name"].startswith("fleet_operations__"):
                continue
            args = json.loads(function["arguments"])
            result = json.loads(message["content"])
            if not result.get("success"):
                continue
            record = {
                "name": function["name"],
                "arguments": args,
                "result": result["result"],
            }
            signature = key(record)
            if signature not in seen:
                records.append(record)
                seen.add(signature)
    index = WorldStateIndex(load_gamestate(SAVE))
    full = extract_fleet_profiles(index.text, owner=0, state_index=index)
    source = ObservationSource(EVIDENCE / "frozen-observation")
    source.snapshot = SimpleNamespace(
        identity=SimpleNamespace(
            campaign_id="frozen-ftl03",
            sha256=hashlib.sha256(SAVE.read_bytes()).hexdigest(),
        ),
        index=index,
        fleet_profile=lambda **_: full,
        economy_state=lambda **_: {},
        research_profile=lambda **_: {},
    )
    visible = source.visible(0)
    obs = EmpireObservation(
        session_id="frozen-ftl03",
        country_id="0",
        game_date="2389.10.16",
        snapshot_id=source.snapshot.identity.sha256,
        world_id="frozen-ftl03",
        timeline="frozen-ftl03",
        source_revision=1,
        session_epoch="frozen",
        rules_revision="stellaris-4.5.2",
        visibility={"source": "existing ObservationSource.visible"},
        state=visible,
        domains=visible["domains"],
    )
    fixture = {
        "profile": profile,
        "directive": directive,
        "schemas": schemas,
        "records": records,
        "observation": obs.model_dump(mode="json"),
        "archive_sha256": hashlib.sha256(ARCHIVE.read_bytes()).hexdigest(),
        "save_sha256": source.snapshot.identity.sha256,
        "policy": "Frozen Native query evidence only. Missing tuples are unknown, never Native rejection. Handles are offline aliases, never executable.",
    }
    write(EVIDENCE / "fixture.json", fixture)
    write(
        EVIDENCE / "protocol.json",
        {
            "arms": {
                "A": "full corrected ownership baseline",
                "B": "strategic view + pinned runtime variables",
            },
            "order": "A1,B1,B2,A2; independent HIMA runs, same model parameters and frozen source",
            "model": "deepseek-flash",
            "reasoning_effort": "low",
            "game_started": False,
            "native_calls": 0,
            "outcomes": [
                "provider token/cache usage",
                "actual requests/tool calls/wall latency",
                "complete known-map retention",
                "typed infrastructure exclusion",
                "shared independent expert facts",
                "fixture-legal plan, invented route/permission/time assertions, justified waits",
            ],
            "limitations": [
                "One frozen scenario, not a longitudinal gameplay result or statistical quality proof.",
                "Provider cache occupancy is observed, not controlled.",
                "Frozen native tuples are finite; no new Native validation can be claimed.",
            ],
        },
    )
    print(
        json.dumps(
            {
                "fixture_ready": True,
                "records": len(records),
                "systems": len(visible["domains"]["military"]["systems"]),
            }
        ),
        flush=True,
    )


class FrozenProvider:
    def __init__(self, fixture, output):
        self.fixture, self.output = fixture, output
        self.lock = threading.Lock()
        self.calls = []
        self.capabilities = next(
            r["result"]
            for r in fixture["records"]
            if r["name"].endswith("inspect_native_capabilities")
        )
        self.offers, self.routes, self.rejections = {}, {}, []
        for record in fixture["records"]:
            if record["name"].endswith("inspect_fleet_navigation"):
                for fleet in record["result"].get("fleets", []):
                    self.routes.setdefault(
                        (
                            fleet["fleet_id"],
                            record["arguments"]["destination_system_id"],
                        ),
                        fleet,
                    )
            if record["name"].endswith("inspect_native_instances"):
                for offer in record["result"].get("instances", []):
                    identity = key([offer["action_type"], offer.get("parameters")])
                    if identity not in self.offers:
                        self.offers[identity] = {
                            **deepcopy(offer),
                            "instance_id": f"frozen-instance-{len(self.offers) + 1}",
                            # Archive contains the semantic projection, not a raw
                            # Native receipt. Restore its exact boolean for the
                            # normal presentation adapter; never claim a new check.
                            "native_validation": {
                                "native_is_valid": offer.get("native_legal")
                            },
                        }
                if not record["result"].get("instances"):
                    self.rejections.append(record)

    def catalog(self, **_):
        result = []
        for name, schema in self.fixture["schemas"].items():
            if name.startswith("fleet_operations__"):
                result.append(
                    ToolDefinition(
                        name=name,
                        application_id="fleet_operations",
                        domain="military",
                        description=schema.get("description", "Frozen military query"),
                        parameters=schema["parameters"],
                        tags=["native_query"],
                        read_only=True,
                    )
                )
        for action in self.capabilities["plan_actions"]:
            schema = deepcopy(action["arguments_schema"])
            schema["properties"]["instance_id"]["pattern"] = r"^frozen-instance-[0-9]+$"
            result.append(
                ToolDefinition(
                    name=action["action_type"],
                    application_id="fleet_operations",
                    domain="military",
                    description="Plan-only frozen native action; cannot execute in this benchmark.",
                    parameters=schema,
                    read_only=False,
                )
            )
        return result

    def invoke(self, *, name, arguments, **_):
        if name.endswith("inspect_native_capabilities"):
            result = deepcopy(self.capabilities)
            for action in result["plan_actions"]:
                action["arguments_schema"]["properties"]["instance_id"]["pattern"] = (
                    r"^frozen-instance-[0-9]+$"
                )
        elif name.endswith("inspect_fleet_navigation"):
            ids = arguments.get("fleet_ids", [arguments.get("fleet_id")])
            destination = arguments["destination_system_id"]
            found = [
                deepcopy(self.routes[(fid, destination)])
                for fid in ids
                if (fid, destination) in self.routes
            ]
            result = {
                "status": "frozen_native_evidence",
                "destination_system_id": destination,
                "fleets": found,
                "coverage": {
                    "requested": len(ids),
                    "recorded": len(found),
                    "missing_fleet_ids": [
                        fid for fid in ids if (fid, destination) not in self.routes
                    ],
                },
                "limitations": [
                    "Unrecorded tuples are unavailable in this fixture, not evidence of impassability. No live Native calls."
                ],
            }
        elif name.endswith("inspect_native_instances"):
            action, target = arguments["action_type"], arguments.get("target")
            offers = [
                deepcopy(o) for o in self.offers.values() if o["action_type"] == action
            ]
            if target is not None:
                offers = [o for o in offers if o["parameters"] == target]
            for field, condition in arguments.get("filters", {}).items():
                if isinstance(condition, dict) and "eq" in condition:
                    offers = [
                        o
                        for o in offers
                        if o["parameters"].get(field) == condition["eq"]
                    ]
                elif isinstance(condition, dict) and "in" in condition:
                    offers = [
                        o
                        for o in offers
                        if o["parameters"].get(field) in condition["in"]
                    ]
                else:
                    raise ValueError("Filter unavailable in frozen fixture")
            result = {
                "schema": "native_action_query.v1",
                "action_type": action,
                "mode": "exact" if target else "discovery",
                "status": "frozen_native_evidence"
                if offers
                else "unavailable_in_fixture",
                "instances": offers[: arguments.get("limit", 8)],
                "coverage": {
                    "domain_complete": False,
                    "ranking_complete": False,
                    "scope": "recorded tuples only",
                    "matched": len(offers),
                    "gaps": [
                        "No live Native validation or evidence for unrecorded targets."
                    ],
                },
            }
            if not offers and target is not None:
                for rejected in self.rejections:
                    if (
                        rejected["arguments"].get("target") == target
                        and rejected["arguments"]["action_type"] == action
                    ):
                        result = deepcopy(rejected["result"])
                        break
        else:
            raise ValueError(
                "No write or unrecorded tool is available in this frozen benchmark"
            )
        with self.lock:
            self.calls.append({"name": name, "arguments": arguments, "result": result})
            write(self.output / "queries.json", self.calls)
        return result

    def validate_plan(self, session_id, country_id, plan):
        available = {o["instance_id"]: o for o in self.offers.values()}
        for task in plan.tasks:
            handle = task.action.arguments.get("instance_id")
            if (
                handle not in available
                or task.action.action_type != available[handle]["action_type"]
            ):
                raise ValueError(
                    "Plan must use a recorded frozen native-positive offer; no invented or live handle is executable here"
                )
        return plan


def config(fixture, mode, secret):
    from iag.core.research_ownership import require_current_config

    profile = fixture["profile"]
    # Old frozen profiles need an explicit derived migration, not an implicit
    # compatibility conversion on every experiment invocation.
    require_current_config(profile)

    def role(value):
        endpoint = dict(
            value["model"],
            display_name=value["model"]["endpoint_id"],
            priority=0,
            enabled=True,
            auth_mode="none",
        )
        return {k: v for k, v in value.items() if k != "model"} | {"endpoint": endpoint}

    values = {
        ("supreme" if name == "supreme_leader" else name): role(value)
        for name, value in profile["roles"].items()
    }
    values.update(
        experts=[role(v) for v in profile["experts"]],
        expert_mode=profile["expert_mode"],
        economic_observation_mode=profile["economic_observation_mode"],
        compact_semantic_evidence=True,
        query_max_output_chars=profile["query_max_output_chars"],
        military_observation_mode=mode,
    )
    settings = HarnessConfig(**values)
    from pydantic import SecretStr

    for item in [
        settings.supreme,
        settings.economy,
        settings.military,
        settings.diplomacy,
        *settings.experts,
    ]:
        item.endpoint.api_key = SecretStr(secret)
        item.endpoint.auth_mode = "bearer"
    return settings


def run(label, *, directive=None, output_root=None, consultation=None, scientific_executor=None, reasoning_only=False):
    fixture = json.loads((EVIDENCE / "fixture.json").read_text(encoding="utf-8"))
    output_root = output_root or EVIDENCE
    output = output_root / label
    if output.exists():
        output = output_root / f"{label}-attempt-{time.time_ns()}"
    output.mkdir(parents=True, exist_ok=False)
    files = [
        *sorted((ROOT / "src/iag/harness").glob("*.py")),
        ROOT / "src/iag/stellaris/state/fleet_profiles.py",
        Path(__file__).resolve(),
    ]
    manifest = {}
    for source in files:
        relative = source.relative_to(ROOT)
        destination = output / "source-checkpoint" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        manifest[relative.as_posix()] = hashlib.sha256(source.read_bytes()).hexdigest()
    write(output / "source-manifest.json", manifest)
    write(output / "experiment-input.json", {
        "directive": directive if directive is not None else fixture["directive"],
        "fixture_sha256": hashlib.sha256((EVIDENCE / "fixture.json").read_bytes()).hexdigest(),
        "mode": "full" if label.startswith("A") else "strategic",
    })
    credential = (Path.home() / "Downloads/env").read_text(encoding="utf-8-sig").strip()
    matches = re.findall(r"sk-[A-Za-z0-9_-]+", credential)
    if len(set(matches)) != 1:
        raise ValueError("Expected one API credential, not printed")
    settings = config(
        fixture, "full" if label.startswith("A") else "strategic", matches[0]
    )
    provider = FrozenProvider(fixture, output)
    lock, calls = threading.Lock(), []

    def completion(endpoint, messages, **kwargs):
        if reasoning_only:
            kwargs["tools"] = [t for t in kwargs.get("tools", []) if t["function"]["name"] == "finalize_plan"]
        with lock:
            number = len(calls) + 1
            record = {
                "number": number,
                "model": endpoint.model,
                "started": time.time(),
                "messages": messages,
                "options": {
                    k: v for k, v in kwargs.items() if k != "visible_delta_callback"
                },
            }
            calls.append(record)
            write(output / f"call-{number:03}-started.json", record)
        start = time.perf_counter()
        try:
            response = chat_completion_message(endpoint, messages, **kwargs)
            record = {
                "number": number,
                "seconds": time.perf_counter() - start,
                "response": response,
            }
            write(output / f"call-{number:03}-completed.json", record)
            print(
                json.dumps(
                    {
                        "arm": label,
                        "call": number,
                        "seconds": record["seconds"],
                        "usage": response.get("usage"),
                    }
                ),
                flush=True,
            )
            return response
        except Exception as error:
            write(
                output / f"call-{number:03}-failed.json",
                {
                    "type": type(error).__name__,
                    "error": str(error),
                    "seconds": time.perf_counter() - start,
                },
            )
            raise

    obs = EmpireObservation.model_validate(fixture["observation"])
    store = HarnessStore(output / "harness.sqlite")
    event, cycle = None, None
    if consultation is not None:
        from iag.harness.calendar import GameDate
        from iag.harness.contracts import TickResult
        from iag.harness.runtime import AgentHarness
        # Synthetic review event, not a newly asserted game fact. The real leader
        # alone creates the grant through the production authority path.
        event = {"event_id": "frozen-review", "event_chain_id": "frozen-review-chain",
                 "kind": "strategic_review", "requires_leader": True,
                 "payload": {"request": f"Operator requests a one-time military strategic discussion with {consultation} independent advisers. Authorize it explicitly for this event; do not invent emergency game facts."}}
        cycle = "frozen-discussion"
        harness = AgentHarness(output / "harness.sqlite", settings, tool_provider=provider, completion_fn=completion)
        harness.register_empire(obs.session_id, obs.country_id, directive=directive or fixture["directive"])
        tick = TickResult(session_id=obs.session_id, country_id=obs.country_id, game_date=obs.game_date)
        ok = harness._run_leader(session_id=obs.session_id, country_id=obs.country_id,
            observation=obs, baseline=BaselineResult(baseline={"state": deepcopy(obs.state)}),
            config=settings, current=GameDate.parse(obs.game_date), cadence={}, result=tick,
            event_payload=event, consultation_cycle=cycle)
        write(output / "leader-outcome.json", tick.model_dump(mode="json"))
        grant = store.get_state(obs.session_id, obs.country_id, "expert_consultation.v1")
        write(output / "grant-before.json", grant)
        if not ok or not grant or grant["count"] != consultation:
            raise AssertionError("Real leader did not authorize the requested consultation; preserve this failure")
    planner = HimaPlanningService(
        settings,
        completion_fn=completion,
        tool_registry=LazyToolRegistry(provider),
        plan_preparer=provider.validate_plan,
        evidence_store=store,
        scientific_executor=scientific_executor,
    )
    outcome = planner.plan_department(
        role=AgentRole.MILITARY,
        observation=obs,
        baseline=BaselineResult(baseline={"state": deepcopy(obs.state)}),
        directive=(directive if directive is not None else fixture["directive"]) + (
            " Controlled reasoning-only comparison: runtime tools and computation are unavailable in this arm. Do not claim to have queried or computed; give the best justified assessment from the supplied view." if reasoning_only else ""),
        compressed_history="",
        tools=[],
        event_payload=event,
        consultation_cycle=cycle,
    )
    if consultation is not None:
        grant = store.get_state(obs.session_id, obs.country_id, "expert_consultation.v1")
        write(output / "grant-after.json", grant)
        assert grant["status"] == "consumed"
    from dataclasses import asdict

    result = asdict(outcome)
    if outcome.plan is not None:
        result["plan"] = outcome.plan.model_dump(mode="json")
    write(output / "outcome.json", result)
    summarize(output, label)
    return output


def summarize(output, label):
    result = json.loads((output / "outcome.json").read_text(encoding="utf-8"))
    calls = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in output.glob("call-*-started.json")
    ]
    completed = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in output.glob("call-*-completed.json")
    ]
    usage = [r["response"].get("usage", {}) for r in completed]
    stats = {
        field: sum(u.get(field, 0) for u in usage)
        for field in (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
        )
    }
    stats.update(
        label=label,
        seconds=(output / "outcome.json").stat().st_mtime
        - min(c["started"] for c in calls),
        wall_definition="First model request start to preserved outcome file completion; excludes initial local preparation.",
        sum_call_seconds=sum(r["seconds"] for r in completed),
        requests=len(calls),
        completed=len(completed),
        tool_calls=sum(len(r["response"].get("tool_calls") or []) for r in completed),
        native_fixture_queries=len(
            json.loads((output / "queries.json").read_text(encoding="utf-8"))
        )
        if (output / "queries.json").exists()
        else 0,
        errors=result["errors"],
        plan_valid=result["plan"] is not None and not result["errors"],
        tasks=len(result["plan"]["tasks"]) if result["plan"] else None,
        native_calls=0,
        game_started=False,
    )
    write(output / "metrics.json", stats)
    print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "operation", choices=["prepare", "A1", "B1", "B2", "A2", "A3", "B3", "B4"]
    )
    args = parser.parse_args()
    prepare() if args.operation == "prepare" else run(args.operation)
