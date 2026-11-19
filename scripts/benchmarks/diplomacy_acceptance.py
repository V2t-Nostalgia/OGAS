"""Frozen-save / real-model political acceptance. No game client or Native writer."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from iag.harness.calendar import DueSpec
from iag.harness.context import BaselineResult
from iag.harness.contracts import (
    AgentRole,
    EmpireObservation,
    StructuredPlan,
    ToolDefinition,
)
from iag.harness.diplomacy_state import DiplomacyBinding
from iag.harness.planner import HimaPlanningService, PlanningOutcome
from iag.harness.plans import PlanBook
from iag.harness.profiles import ROLE_RESPONSIBILITIES
from iag.harness.runtime import AgentHarness
from iag.harness.storage import HarnessStore
from iag.harness.tools import LazyToolRegistry
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.platform.service import PlatformService, PlatformTools
from iag.stellaris.state.diplomacy_profiles import diplomacy_profile
from iag.stellaris.state.world_snapshot import SnapshotIdentity, WorldSnapshot
from scripts.benchmarks.military_runtime_ab import config, write
from scripts.migration.research_ownership import config_document as retire_research
from scripts.migration.retire_coordinator import config_document as retire_coordinator

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".runtime-evidence/diplomacy-integration-20261114"
SAVE = ROOT / ".runtime-evidence/research-semantics-20261114/real-saves/autosave_2200.11.08.sav"
CATALOG = ROOT / ".runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/ab-model-run03/capability-catalog.json"
NATIVE_ACTIONS = {"declare_war", "offer_peace", "respond_to_diplomatic_action", "send_diplomatic_action", "insult"}
TASKS = {
    "proposal": "Review the latest bilateral proposal. Decide whether and how to respond and schedule at most two justified political steps. Independently choose terms and timing. Explain whether any in-game pact already exists.",
    "document": "Review the pending joint statement and decide whether to independently sign, revise, reject or wait. Read full terms and current revision before deciding. Never sign for another country or claim publication before all approvals.",
    "fulfillment": "Review the active commitment to send a consultation agenda, the delivery record and the counterparty's acknowledgement. Independently assess fulfillment and any follow-up; do not infer an in-game treaty from political compliance.",
    "native_link": "Assess whether to pursue a Native diplomatic action, a custom political initiative, both, or wait. Investigate available recorded Native evidence before proposing a game change. The political goal is peaceful consultation, not a predetermined Native command. Distinguish unknown legality from rejection and political relations from game alliances.",
}


def setup(directory, case):
    service = PlatformService(directory / "platform")
    for country in (0, 1, 2):
        service.register_empire({"country_id": country, "name": f"Frozen political participant {country}"})
    service.modules.loaded["galaxy_meeting"] = {"version": "isolated-source-test"}
    service.save_settings({"diplomacy": {"transport_mode": "local", "start_date": "2200.11.08",
        "countries": [{"country_id": str(i), "display_name": f"Frozen political participant {i}",
                       "mxid": f"@participant{i}:local.test", "control": "llm"} for i in (0, 1, 2)]}})
    for country in (0, 1, 2):
        service.save_empire_config(country, {"execution_authorized": True, "allowed_actions": ["diplomacy_action"]})
    # An isolated recorded clock, no observation poll, game process or Native client.
    service.observations.game_date = "2200.11.08"
    adapter = service.diplomacy()
    def execute(country, name, **payload):
        return service.async_runtime.run(adapter.execute(str(country), {"action": name, **payload}))
    for i in range(48):
        execute(i % 2, "mail_send", recipients=[str(1 - i % 2)], content=(
            f"Archived consultation exchange {i}. "
            "We discussed possible future observations and respectful communications. "
            "No binding undertaking, Native treaty, border permission or game resource transfer was agreed. " * 3),
            request_id=str(uuid5(NAMESPACE_URL, f"history:{i}")))
    # Archived exchanges have already been processed; only the new scenario
    # event remains pending. This does not fabricate a model decision.
    for actor in (0, 1, 2):
        for trigger in service.async_runtime.run(adapter.pending_triggers(str(actor))):
            service.async_runtime.run(adapter.finish_trigger(trigger["id"], str(actor), []))
    if case == "proposal":
        execute(1, "mail_send", recipients=["0"], msg_type="proposal", content="Let us hold a consultation to exchange public observations. This is not a Native research agreement.",
                payload={"proposalType": "custom", "terms": {"purpose": "exchange public observations", "game_effect": "none"},
                         "expiresAfter": {"year": 2200, "month": 12, "day": 8}},
                request_id=str(uuid5(NAMESPACE_URL, "proposal")))
    elif case == "document":
        execute(1, "joint_draft_create", publication_type="joint_statement", title="Consultation Principles",
                body="The two signatories support voluntary public consultation. This statement creates no Native alliance, treaty, border access or transfer. Each party retains independent decisions.",
                signatories=["0", "1"], request_id=str(uuid5(NAMESPACE_URL, "draft")))
    elif case == "fulfillment":
        promise = execute(0, "commitment_record", counterparty_ids=["1"], text="Send the public consultation agenda to participant 1 by 2200.11.08.",
                          due_game_date={"year": 2200, "month": 11, "day": 8},
                          provenance={"kind": "explicit_political_commitment", "reference": "fixture-agenda-agreement"},
                          request_id=str(uuid5(NAMESPACE_URL, "promise")))
        sent = execute(0, "mail_send", recipients=["1"], content="Public consultation agenda: exchange observations; discuss next meeting. No in-game pact is established.",
                       request_id=str(uuid5(NAMESPACE_URL, "agenda")))
        execute(1, "mail_send", recipients=["0"], msg_type="response", reply_to=sent["mail_id"], content="I received the public consultation agenda as promised.",
                payload={"decision": "acknowledge"}, request_id=str(uuid5(NAMESPACE_URL, "ack")))
        write(directory / "fixture-commitment.json", promise)
    return service


def run(case, mode, continuation=None, country="0", resume=None, trigger=False):
    output = Path(resume) if resume else OUT / f"model-{case}-{mode}-{time.time_ns()}"
    output.mkdir(parents=True, exist_ok=bool(resume))
    profile = json.loads((ROOT / ".runtime-evidence/military-runtime-r1r2-20261113/fixture.json").read_text(encoding="utf-8"))
    profile["profile"] = retire_coordinator(retire_research(profile["profile"]))
    keys = set(re.findall(r"sk-[A-Za-z0-9_-]+", (Path.home() / "Downloads/env").read_text(encoding="utf-8-sig")))
    if len(keys) != 1:
        raise ValueError("Expected one credential; contents withheld")
    settings = config(profile, "strategic", keys.pop()).model_copy(update={"experts": []})
    settings.diplomacy.system_prompt = ROLE_RESPONSIBILITIES["diplomacy"]
    stat = SAVE.stat()
    snapshot = WorldSnapshot(SnapshotIdentity(SAVE, stat.st_size, stat.st_mtime_ns, hashlib.sha256(SAVE.read_bytes()).hexdigest(), "default", 1))
    game = diplomacy_profile(snapshot, int(country))
    write(output / "game-profile.json", game)
    native = [item for item in json.loads(CATALOG.read_text(encoding="utf-8")) if item["action_type"] in NATIVE_ACTIONS]
    if continuation or resume:
        service = PlatformService(Path(continuation or resume) / "platform")
        service.modules.loaded["galaxy_meeting"] = {"version": "isolated-source-test"}
        service.observations.game_date = "2200.11.08"
    else:
        service = setup(output, case)
    try:
        obs = EmpireObservation(session_id="default", country_id=country, game_date="2200.11.08", snapshot_id=snapshot.identity.sha256,
            source_revision=1, timeline="frozen-save", world_id="frozen-save", visibility="own diplomacy evidence",
            domains={"diplomacy": game}, state={"domains": {"diplomacy": game}})
        political = service.political_context(int(country))
        if not resume:
            write(output / "political-input.json", political)
        write(output / "protocol.json", {"case": case, "mode": mode, "directive": TASKS[case], "model": "deepseek-flash", "effort": "low",
            "save_sha256": snapshot.identity.sha256, "native_catalog_sha256": hashlib.sha256(CATALOG.read_bytes()).hexdigest(),
            "political_fixture": "Actual isolated Galaxy Meeting transactions, constructed acceptance scenario, not historical game diplomacy",
            "native_evidence": "Recorded 4.5.2 capability metadata only; no matching positive Native tuple found in local archives",
            "game_started": False, "native_writes": 0, "experts": 0, "automatic_trigger_test": trigger,
            "source_hashes": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in (
                "src/iag/harness/diplomacy_state.py", "src/iag/harness/planner.py",
                "src/iag/platform/service.py", "modules/galaxy_meeting/ogas_galaxy_meeting/service.py",
                "modules/galaxy_meeting/ogas_galaxy_meeting/action_contracts.py")}})
        write(output / "continuation.json", {"platform_directory": str(service.data_dir), "country": country,
                                            "continuation_of": continuation})
        calls = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(output.glob("call-*-completed.json"))] if resume else []
        queries = json.loads((output / "queries.json").read_text(encoding="utf-8")) if resume else []
        base = PlatformTools(service)
        class Provider:
            def catalog(self, **kwargs):
                return [*base.catalog(**kwargs), ToolDefinition(name="inspect_recorded_native_diplomacy", domain="diplomacy", application_id="etc",
                    tags=["observation_detail"], description="Inspect archived 4.5.2 Native diplomatic capability metadata. No current candidate or IsValid result is recorded for this experiment. Returns coverage explicitly; not proof of rejection or legality.",
                    parameters={"type": "object", "properties": {}, "additionalProperties": False})]
            def invoke(self, *, name, arguments, **kwargs):
                result = {"capabilities": native, "instances": [], "coverage": "No matching frozen validation tuples", "legality": "unknown", "live_native_calls": 0} if name == "inspect_recorded_native_diplomacy" else base.invoke(name=name, arguments=arguments, **kwargs)
                queries.append({"name": name, "arguments": arguments, "result": deepcopy(result)})
                write(output / "queries.json", queries)
                return result
        store = HarnessStore(output / "planning.sqlite")
        store.register_empire("default", country)
        book = PlanBook(store, service.resolve_application, service.prepare_harness_action)
        def complete(endpoint, messages, **kwargs):
            number = len(calls) + 1
            write(output / f"call-{number:03}-started.json", {"model": endpoint.model, "messages": messages, "options": kwargs})
            start = time.perf_counter()
            response = chat_completion_message(endpoint, messages, **kwargs)
            record = {"response": response, "seconds": time.perf_counter() - start}
            calls.append(record)
            write(output / f"call-{number:03}-completed.json", record)
            print(json.dumps({"case": case, "mode": mode, "call": number, "usage": response.get("usage")}), flush=True)
            return response
        planner = HimaPlanningService(settings, completion_fn=complete, tool_registry=LazyToolRegistry(Provider()),
                                      plan_preparer=book.prepare, evidence_store=store)
        start = time.perf_counter()
        if trigger:
            harness = AgentHarness(output / "execution.sqlite", settings, tool_provider=Provider(),
                application_resolver=service.resolve_application, action_preparer=service.prepare_harness_action,
                submit_callback=service.submit, reconcile_callback=service.reconcile, verify_callback=service.verify,
                completion_fn=complete)
            harness.register_empire("default", country)
            results = service._run_diplomacy_triggers(int(country), harness, obs)
            repeat = service._run_diplomacy_triggers(int(country), harness, obs)
            result = {"triggers": results, "repeat_triggers": repeat,
                      "plans": harness.store.current_plans("default", country),
                      "after_political": service.political_context(int(country)),
                      "requests": len(calls), "usage": [c["response"].get("usage") for c in calls],
                      "inference_seconds": sum(c["seconds"] for c in calls), "native_writes": 0}
            write(output / "result.json", result)
            print(json.dumps({"output": str(output), "requests": len(calls), "triggers": len(results), "repeat": len(repeat)}), flush=True)
            return output
        original = DiplomacyBinding.summary
        def view(binding):
            return {"game_facts": binding.game, "political_records_full": binding.political} if mode == "full" else original(binding)
        if resume:
            saved = json.loads((output / "execution-before-schedule.json").read_text(encoding="utf-8"))
            outcome = PlanningOutcome(plan=StructuredPlan.model_validate(saved["plan"]),
                                      errors=saved["errors"], model_calls=saved["model_calls"])
        else:
            with patch.object(DiplomacyBinding, "summary", view):
                outcome = planner.plan_department(role=AgentRole.DIPLOMACY, observation=obs,
                    baseline=BaselineResult(baseline={"state": obs.state}), directive=TASKS[case], compressed_history="", tools=[],
                    metadata={"political_context": political})
        result = asdict(outcome)
        if outcome.plan:
            result["plan"] = outcome.plan.model_dump(mode="json")
            write(output / "planned.json", result)
            # Use the actual Harness Scheduler and Platform domain ledger, not a bespoke executor.
            executor = AgentHarness(output / "execution.sqlite", settings, tool_provider=Provider(),
                application_resolver=service.resolve_application, action_preparer=service.prepare_harness_action,
                submit_callback=service.submit, completion_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("No model during dispatch")))
            executor.register_empire("default", country)
            if resume:
                result["execution"] = saved["execution"]
                result["duplicate_tick"] = saved["duplicate_tick"]
            else:
                executor.plan_book.persist("default", country, outcome.plan, current_date=obs.game_date)
                tick = executor.tick("default", country, obs, run_models=False)
                result["execution"] = tick.model_dump(mode="json")
                result["duplicate_tick"] = executor.tick("default", country, obs, run_models=False).model_dump(mode="json")
            write(output / "execution-before-schedule.json", result)
            result["scheduled_ticks"] = []
            for date in sorted({str(DueSpec.parse(task.due).resolve(obs.game_date)) for task in outcome.plan.tasks if task.due not in (None, "immediate")}):
                # Scenario clock only: the frozen game's state is never advanced.
                service.observations.game_date = date
                later = obs.model_copy(update={"game_date": date})
                result["scheduled_ticks"].append(executor.tick("default", country, later, run_models=False).model_dump(mode="json"))
            result["after_political"] = service.political_context(int(country))
        result.update(seconds=time.perf_counter() - start, requests=len(calls), queries=len(queries),
                      inference_seconds=sum(item["seconds"] for item in calls),
                      usage=[item["response"].get("usage") for item in calls], native_writes=0,
                      resumed_execution_only=bool(resume))
        write(output / "result.json", result)
        print(json.dumps({"output": str(output), "requests": len(calls), "errors": outcome.errors, "tasks": len(outcome.plan.tasks) if outcome.plan else 0}), flush=True)
        return output
    finally:
        service.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=[*TASKS, "suite"])
    parser.add_argument("mode", choices=("full", "compact"))
    parser.add_argument("--continue-from")
    parser.add_argument("--country", default="0")
    parser.add_argument("--resume-run")
    parser.add_argument("--trigger", action="store_true")
    args = parser.parse_args()
    if args.case == "suite":
        manifest = OUT / f"acceptance-suite-{time.time_ns()}.json"
        runs = []
        for case in TASKS:
            for mode in ("full", "compact"):
                output = run(case, mode)
                runs.append({"case": case, "mode": mode, "directory": str(output)})
                write(manifest, runs)
    else:
        run(args.case, args.mode, args.continue_from, args.country, args.resume_run, args.trigger)
