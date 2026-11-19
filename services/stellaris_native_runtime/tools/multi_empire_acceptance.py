"""Bounded real-model, two-empire acceptance on one owned paused Linux game.

This driver composes existing production services, not a second decision loop.
Optional bounded date observations stop on unknown outcomes or movement divergence.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import ExitStack, redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
import urllib.error
import urllib.request
import uuid

import headless_experiment as headless
from headless_validation import START, Validator
from supervised_gameplay import (
    autonomy_prompt_suffix, current_player, gameplay_tool_allowed, require_reserve,
    resources, safe_to_advance, stamp,
)
from apps.platform_backend.__main__ import make_server
from iag.harness.native import NativeHarnessAdapter
from iag.harness.profiles import deepseek_platform_profile
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.platform.observation import ObservationSource
from iag.platform.secrets import SecretStore
from iag.platform.service import PlatformService, public_value
from iag.stellaris.execution.broker import ActionRisk, ExecutionAuthority
from iag.stellaris.execution.candidate_evidence import CandidateEvidenceEnricher
from iag.stellaris.execution.command_classification import operation_domain
from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
from iag.stellaris.execution.native_process import write_new
from iag.stellaris.execution.movement_effect import MOVEMENT_SCOPES, fleet_observation, movement_outcome
from iag.stellaris.state.planet_profiles import load_gamestate
from iag.stellaris.state.state_index import WorldStateIndex


FROZEN_FILES = ("save", "runtime_library", "headless_library", "probe_library", "sdk", "relation_schema")


def profile_for(country):
    profile = deepseek_platform_profile()
    profile["experts"] = []
    for name, role in profile["roles"].items():
        role["model"]["endpoint_id"] = f"deepseek-empire-{country}-{name}"
        role["system_prompt"] += autonomy_prompt_suffix(name)
    return profile


def execution_coverage(countries, results):
    coverage = {}
    for country in countries:
        submissions = results.get(str(country), {}).get("submitted", [])
        coverage[str(country)] = {
            "accepted": sum(row.get("accepted") is True for row in submissions),
            "verified": sum(row.get("verified") is True for row in submissions),
        }
    return {"native_effects_by_country": coverage,
        "full_multi_empire_execution_verified": all(row["verified"] > 0 for row in coverage.values()),
        "incomplete_reasons": ["no_verified_execution_for_country_" + country
            for country, row in coverage.items() if not row["verified"]]}


def verify_owned_planet_projection(visible):
    expected = {p["planet_id"] for p in visible["domains"]["economy"]["planets"]}
    projected = {p for system in visible["domains"]["military"]["systems"]
        for p in system["owned_colony_ids"]}
    if expected != projected:
        raise ValueError("Economy and military owned Planet identities disagree")
    return sorted(expected)


def validate_frozen(config):
    if sys.platform != "linux":
        raise RuntimeError("This acceptance is Linux-only")
    for name in FROZEN_FILES:
        if headless.sha256(config[name]) != config[name + "_sha256"]:
            raise ValueError("Frozen input changed: " + name)
    if len(config["countries"]) != 2 or len(set(config["countries"])) != 2:
        raise ValueError("Exactly two distinct empires are required")
    if not 19600 <= config["control_port"] <= 19619 or not 19600 <= config["http_port"] <= 19619:
        raise ValueError("Ports must stay in the assigned B range")
    if config["control_port"] == config["http_port"]:
        raise ValueError("Control and HTTP ports must differ")
    if type(config.get("observation_days", 0)) is not int or not 0 <= config.get("observation_days", 0) <= 360:
        raise ValueError("Observation horizon must be between zero and 360 days")
    if type(config.get("step_days", 7)) is not int or not 1 <= config.get("step_days", 7) <= 30:
        raise ValueError("Observation step must be between one and 30 days")


def prepare(inputs, output):
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    config = json.loads(inputs.read_text())
    # Only credential references, never a credential value, enter frozen inputs.
    allowed = set(FROZEN_FILES) | {"game", "run_dir", "output", "campaign_id", "control_port",
        "http_port", "credential_store", "credential_key", "rule_settings",
        "observation_days", "step_days"}
    if set(config) - allowed:
        raise ValueError("Unknown acceptance input fields")
    for name in FROZEN_FILES:
        config[name + "_sha256"] = headless.sha256(config[name])
    source = ObservationSource(output / "preview")
    source.update({"save_path": config["save"]}, config["campaign_id"])
    player = current_player(source)
    other = next(c for c in source.countries() if c["normal"] and not c["human_player"])
    config["countries"] = [player["country_id"], other["country_id"]]
    config["profiles"] = {str(c): profile_for(c) for c in config["countries"]}
    validate_frozen(config)
    require_reserve(resources(output), startup=True)
    if not SecretStore(Path(config["credential_store"])).get(config["credential_key"]):
        raise ValueError("Referenced DeepSeek credential is unavailable")
    for port in (config["control_port"], config["http_port"]):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    write_new(output / "frozen.json", config)
    write_new(output / "prepared.json", {"utc": stamp(), "empires": [player, other],
        "game_date": source.game_date, "resources": resources(output), "credential_available": True,
        "simulation_steps": 0, "game_started": False, "model_calls": 0,
        "frozen_sha256": headless.sha256(output / "frozen.json")})
    print(json.dumps({"prepared": str(output), "countries": config["countries"]}), flush=True)


class Acceptance:
    def __init__(self, config):
        self.config = config
        self.output = Path(config["output"])
        self.output.mkdir(parents=True, exist_ok=False, mode=0o700)
        self.run = Path(config["run_dir"])
        self.platform = self.validator = self.provider = self.server = None
        self.secret = ""
        self.calls = defaultdict(int)
        self.active_country = None

    def record(self, name, value):
        encoded = json.dumps(public_value(value), ensure_ascii=False, allow_nan=False)
        if self.secret and self.secret in encoded:
            raise RuntimeError("Credential unexpectedly present in evidence; refused to write")
        write_new(self.output / name, public_value(value))

    def completion(self, endpoint, messages, **kwargs):
        require_reserve(resources(self.output))
        directory = "model-calls/" + uuid.uuid4().hex
        country = self.active_country
        self.calls[country] += 1
        self.record(directory + "/started.json", {"utc": stamp(), "country_id": country,
            "model": endpoint.model, "messages": messages, "options": kwargs})
        started = time.monotonic()
        try:
            response = chat_completion_message(endpoint, messages, **kwargs)
        except Exception as error:
            self.record(directory + "/failed.json", {"type": type(error).__name__, "retry": False})
            raise
        self.record(directory + "/completed.json", {"country_id": country,
            "seconds": time.monotonic() - started, "response": response})
        require_reserve(resources(self.output))
        return response

    def start(self):
        c = self.config
        validate_frozen(c)
        require_reserve(resources(self.output), startup=True)
        self.secret = SecretStore(Path(c["credential_store"])).get(c["credential_key"])
        if not self.secret:
            raise ValueError("Referenced credential unavailable")
        self.record("input.json", c)
        self.record("resources-before.json", resources(self.output))
        with redirect_stdout(io.StringIO()):
            headless.start(SimpleNamespace(game=Path(c["game"]), run_dir=self.run,
                headless_library=Path(c["headless_library"]), runtime_library=Path(c["runtime_library"]),
                probe_library=Path(c["probe_library"]), save=Path(c["save"]), port=c["control_port"],
                timeout=60 * 60 * 4, capture_command_bodies=True, serialized_body_research=False),
                game_version="4.5.4")
        self.validator = v = Validator(SimpleNamespace(run_dir=self.run, output=self.output / "binding",
            sdk=Path(c["sdk"]), relation_schema=Path(c["relation_schema"]), mode="discover",
            launch_game=Path(c["game"]), session=None, country=c["countries"][0], generic_rounds=0,
            catalog_rounds=1, step_days=[], scenario_save=[], restore_save=None, no_human_ai=True,
            stop_root=self.output))
        state = v.status()
        if not state["single_player"] or not state["paused"]:
            raise RuntimeError("Owned session must be paused single-player")
        controls = {str(country): v.domain_provider.actor_control(country, operation="actor_claim")
                    for country in c["countries"]}
        self.initial_controls = controls
        self.control_started_ns = time.monotonic_ns()
        self.record("actor-control-claimed.json", controls)
        actor_states = {str(country): v.domain_provider._state(country) for country in c["countries"]}
        if v.status()["post_invocations"] != state["post_invocations"]:
            raise RuntimeError("Read-only actor status unexpectedly invoked Post")
        self.record("actor-states.json", {"controller": state, "actors": actor_states,
            "post_invocations_unchanged": True})
        # A fresh ledger has no recovered gameplay contracts. Reuse the
        # existing read-only native enumerator to qualify them before exposing
        # the model catalog. No candidate is chosen for execution here.
        qualification = []
        for command in v.catalog.native_candidate_commands:
            offset = 0
            while True:
                page = v.domain_provider.command_candidate_page(command=command,
                    country_id=c["countries"][0], offset=offset, budget=16, limit=16,
                    output=self.output / "qualification" / command / str(offset))
                qualification.append({"command": command, "offset": offset,
                    "candidate_count": len(page["candidates"]), "rejected": page["rejected"],
                    "next_offset": page["next_offset"]})
                next_offset = page["next_offset"]
                if next_offset is None:
                    break
                if next_offset <= offset:
                    raise RuntimeError("Native qualification cursor did not advance")
                offset = next_offset
        if v.status()["post_invocations"] != state["post_invocations"]:
            raise RuntimeError("Read-only qualification unexpectedly invoked Post")
        self.record("qualification.json", {"pages": qualification, "post_invocations": 0,
            "contracts": [{"grade": grade, "action": candidate.tool.action_type,
                "command": candidate.command_name} for grade, candidate in v.store.contracts()]})
        self.provider = provider = NativePlayProvider(v.client, v.context, v.sdk, v.store, self.output / "native")
        provider.enable_native_domain(area_for=v.area_for, effect_reader=v.effect_snapshot,
                                      effect_checker=v.effect_check)
        human_ai = provider.world.human_ai_state()
        if human_ai["enabled"] or human_ai["forced"]:
            raise RuntimeError("Human AI must be disabled")
        self.record("human-ai.json", human_ai)
        classes, groups = defaultdict(set), defaultdict(list)
        for _, candidate in v.store.contracts():
            classes[candidate.tool.action_type].add(operation_domain(candidate.command_name))
        compiled = v.client.describe_tools()
        compiled_actions = {tool.action_type for tool in compiled.tools}
        for tool in provider.manifest(compiled).tools:
            if gameplay_tool_allowed(tool, classes[tool.action_type], compiled_actions):
                groups[tool.application_id].append(tool)
        if not groups:
            raise RuntimeError("No reviewed Native gameplay tools")
        services, adapters = {}, []
        for app, tools in groups.items():
            for country in c["countries"]:
                if not provider.can_submit_actor(country):
                    raise RuntimeError("Runtime lacks explicit actor binding for " + str(country))
                authority = ExecutionAuthority(application_id=app, execution_authorized=True,
                    granted_action_types=tuple(t.action_type for t in tools), actor_country_id=country,
                    allowed_risk_classes=tuple({ActionRisk(t.risk_class) for t in tools}))
                services[(c["campaign_id"], str(country), app)] = NativePlayService(
                    provider, authority, campaign_id=c["campaign_id"])
            adapters.append(NativeHarnessAdapter(services, application_id=app,
                domain={"economy_governance": "economy", "fleet_operations": "military"}.get(app, "general")))
        self.platform = p = PlatformService(self.output / "platform", native_adapters=adapters,
            completion_fn=self.completion, developer_mode=True)
        p.save_settings({"session_id": c["campaign_id"], "game_root": c["game"],
            "autonomy_enabled": True, "native_endpoint": str(self.run / "runtime.sock"),
            "save_path": str(v.engine.snapshot("initial-two-empires")), **c.get("rule_settings", {})})
        p.observations.update(p.settings(), c["campaign_id"])
        visibility = {str(country): p.observations.visible(country) for country in c["countries"]}
        owned = {country: verify_owned_planet_projection(row) for country, row in visibility.items()}
        if set(owned[str(c["countries"][0])]) & set(owned[str(c["countries"][1])]):
            raise ValueError("Distinct empires share projected owned Planets")
        self.record("visibility.json", {"owned_planets": owned, "observations": visibility})
        p.select_empires({"manage_player": True, "player_country_id": c["countries"][0],
                          "ai_country_ids": [c["countries"][1]]})
        for service in services.values():
            service.construction_rules = p.rules
            service.evidence_enricher = CandidateEvidenceEnricher(p.rules)
        for country in c["countries"]:
            profile = deepcopy(c["profiles"][str(country)])
            profile.update(execution_authorized=True,
                allowed_actions=[t.action_type for group in groups.values() for t in group])
            for role in profile["roles"]:
                p.secrets.set(f'{c["campaign_id"]}/{country}/{role}', self.secret)
            p.save_empire_config(country, profile)
        # This refresh precedes any epoch use; country authority remains in the
        # trusted NativePlayService bindings, not invented session evidence.
        if not p._current_autonomy_allowed():
            raise RuntimeError("Current Native guard did not authorize autonomy")
        p._prepare_native_control()
        self.native_ai_observation("native-ai-initial.json")
        self.record("ready.json", {"utc": stamp(), "countries": c["countries"],
            "process": v.engine.manifest["game"], "guard": v.client.inspect_multiplayer_guard(),
            "world_identity": v.context["world_identity"], "date": p.observations.game_date,
            "vanilla_ai_suppression_verified": False, "simulation_steps": 0})
        self.server, token = make_server(p, port=c["http_port"])
        self.http_token = token
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def native_ai_observation(self, name):
        actors = [row["country_id"] for row in self.platform.observations.countries() if row["normal"]]
        states = {str(country): self.validator.domain_provider._state(country, force_actor=True)["native_ai_control"]
                  for country in actors}
        for country in self.config["countries"]:
            state = states[str(country)]
            if (state["registered"] is not True or state["active"] is not True
                    or state["pending_native_commands"] != 0
                    or state["native_updates_passed"] != self.initial_controls[str(country)]["native_updates_passed"]
                    or state["native_flushes_passed"] != self.initial_controls[str(country)]["native_flushes_passed"]):
                raise RuntimeError("Managed Native AI isolation changed for country " + str(country))
        unmanaged = [country for country in actors if country not in self.config["countries"]]
        value = {"managed": self.config["countries"], "states": states,
            "unmanaged_normal_countries": unmanaged,
            "unmanaged_native_updates_observed": any(states[str(country)]["native_updates_passed"] > 0 for country in unmanaged),
            "managed_native_updates_suppressed": all(states[str(country)]["suppressed_updates"] > 0 for country in self.config["countries"]),
            "native_queue_objects_discarded": 0, "capture_start_monotonic_ns": self.control_started_ns}
        self.record(name, value)
        return value

    def http(self, suffix="", *, method="GET", authenticated=True):
        headers = {"Authorization": "Bearer " + self.http_token} if authenticated else {}
        request = urllib.request.Request(
            f'http://127.0.0.1:{self.server.server_port}/api/platform/developer/empires{suffix}',
            headers=headers, method=method, data=b"{}" if method == "POST" else None)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def exercise(self):
        p, v = self.platform, self.validator
        countries = self.config["countries"]
        before = v.engine.control("state")
        status, initial = self.http()
        assert status == 200 and initial["read_only"] is True
        assert {row["country_id"] for row in initial["empires"]} == set(countries)
        assert self.http(authenticated=False)[0] == 401
        assert self.http(method="POST")[0] == 400
        self.record("http-initial.json", initial)
        results = {}
        for country in countries:
            require_reserve(resources(self.output))
            self.active_country = country
            job = p.queue_job("governance", country,
                lambda country=country: p._run_empire(country, process_diplomacy=False))
            busy_recorded = False
            while p.jobs[job["job_id"]]["state"] in {"queued", "running"}:
                started = time.monotonic()
                code, observed = self.http("/" + str(country))
                assert code == 200
                row = observed["empires"][0]
                assert all(j["country_id"] == country for j in row["jobs"])
                if row["runtime"] and row["runtime"].get("runtime_busy") and not busy_recorded:
                    self.record(f"http-busy-{country}.json", {"seconds": time.monotonic() - started,
                        "response": observed})
                    busy_recorded = True
                time.sleep(2)
            completed = deepcopy(p.jobs[job["job_id"]])
            self.record(f"job-{country}.json", completed)
            results[str(country)] = completed.get("result", completed)
            self.record(f"tick-{country}.json", results[str(country)])
            self.record(f"http-{country}.json", self.http("/" + str(country)))
        self.active_country = None
        changes = p.store.db.total_changes
        self.record("http-final.json", self.http())
        assert changes == p.store.db.total_changes, "Developer GET mutated Platform state"
        counts = dict(self.calls)

        def intent_keys():
            return {(country, row["intent_id"]) for country in countries
                for row in p.harness(country).store.intents(self.config["campaign_id"], str(country))}

        intents_before_scheduler = intent_keys()
        posts_before_scheduler = v.status()["post_invocations"]
        for country in countries:
            self.record(f"scheduler-only-{country}.json",
                p._run_empire(country, run_models=False, process_diplomacy=False))
        assert counts == dict(self.calls), "Scheduler-only tick invoked a model"
        posts_after_scheduler = v.status()["post_invocations"]
        new_intents = intent_keys() - intents_before_scheduler
        assert 0 <= posts_after_scheduler - posts_before_scheduler <= len(new_intents), (
            "Scheduler Posts exceed newly admitted intents")
        after = v.engine.control("state")
        assert before["date"] == after["date"] and after["clock"]["paused"]
        self.record("acceptance.json", {"utc": stamp(), "countries": countries,
            "model_calls": counts, "http_authenticated_read_only": True,
            "both_empires_called_real_model": all(counts.get(c, 0) > 0 for c in countries),
            "results": results, "before": before, "after": after, "simulation_steps": 0,
            "native_pending": v.store.pending(), "vanilla_ai_suppression_verified": False,
            "continuous_gameplay_verified": False,
            "posts_before_scheduler": posts_before_scheduler,
            "posts_after_scheduler": posts_after_scheduler,
            "new_scheduler_intents": len(new_intents),
            **execution_coverage(countries, results)})
        return results

    def refresh_native_date(self):
        v = self.validator
        sample = v.probe(START)
        if (sample.world_identity != v.context["world_identity"]
                or sample.instance_id != v.context["instance_id"]
                or sample.country_id != v.context["country_id"]
                or sample.post_invoked or sample.fixture_paused is not True
                or type(sample.game_date_before) is not int
                or sample.game_date_before < v.context["game_date"]
                or sample.game_date_after != sample.game_date_before):
            raise RuntimeError("Date refresh did not confirm the original frozen Native identity")
        v.context["game_date"] = sample.game_date_before
        self.provider.context["game_date"] = sample.game_date_before
        return {"world_identity": sample.world_identity, "instance_id": sample.instance_id,
            "controller_country_id": sample.country_id, "game_date": sample.game_date_before,
            "post_invoked": False}

    def observe_dates(self, results):
        horizon = self.config.get("observation_days", 0)
        if not horizon:
            return
        p, v = self.platform, self.validator
        countries = self.config["countries"]
        cohort = []
        for country in countries:
            for intent in p.harness(country).store.intents(self.config["campaign_id"], str(country)):
                if intent["request"]["action_type"] != "move_fleet":
                    continue
                receipt = intent["receipt"]["evidence"]["native_result"]["evidence"]["backend_evidence"]["execution_receipt"]
                native = v.store.native_request_receipt(receipt["native_request_id"])
                candidate = v.store.get(native["candidate_id"])
                if candidate.scope not in MOVEMENT_SCOPES or candidate.actor_country_id != country:
                    raise ValueError("Movement cohort is not actor-bound")
                if any(receipt[key].get("kind") != "saved_fleet_movement"
                       for key in ("effect_state_before", "effect_state_after")):
                    raise ValueError("Movement cohort lacks captured saved-state baseline")
                cohort.append({"country_id": country, "intent_id": intent["intent_id"],
                    "native_request_id": receipt["native_request_id"], "target": candidate.target,
                    "before": receipt["effect_state_before"]["fleet"],
                    "installed": receipt["effect_state_after"]["fleet"]})
        self.record("movement-cohort.json", cohort)
        calls = dict(self.calls)
        advanced, outcomes = 0, []
        for iteration in range(horizon):
            for country in countries:
                safe_to_advance(results[str(country)],
                    uncertain=p.harness(country).store.uncertain_submissions(self.config["campaign_id"], str(country)),
                    native_pending=v.store.pending(), suspended=self.provider.native_suspended)
            require_reserve(resources(self.output))
            before = v.engine.control("state")
            days = min(horizon - advanced, self.config.get("step_days", 7),
                *(p.harness(country).next_wakeup_days(self.config["campaign_id"], str(country),
                    before["date"], self.config.get("step_days", 7)) for country in countries))
            prefix = "dates/" + str(iteration).zfill(4)
            log_offset = v.log.stat().st_size
            self.record(prefix + "/started.json", {"before": before, "days": days,
                "native_post_invocations": v.status()["post_invocations"],
                "capture_log": str(v.log), "capture_start_offset": log_offset})
            step = v.engine.advance(days, persist=False)
            self.record(prefix + "/native-date.json", self.refresh_native_date())
            advanced += days
            save = v.engine.snapshot("two-empire-date-" + str(iteration))
            p.save_settings({"save_path": str(save)})
            p.observations.update(p.settings(), self.config["campaign_id"])
            posts_before_scheduler = v.status()["post_invocations"]
            results = {str(country): p._run_empire(country, run_models=False, process_diplomacy=False)
                       for country in countries}
            assert dict(self.calls) == calls, "Date observation invoked a model"
            posts_after_scheduler = v.status()["post_invocations"]
            for country in countries:
                safe_to_advance(results[str(country)],
                    uncertain=p.harness(country).store.uncertain_submissions(self.config["campaign_id"], str(country)),
                    native_pending=v.store.pending(), suspended=self.provider.native_suspended)
            if posts_after_scheduler != posts_before_scheduler:
                save = v.engine.snapshot("two-empire-scheduler-" + str(iteration))
                p.save_settings({"save_path": str(save)})
                p.observations.update(p.settings(), self.config["campaign_id"])
            index = WorldStateIndex(load_gamestate(save))
            outcomes = [{"country_id": row["country_id"], "intent_id": row["intent_id"],
                "native_request_id": row["native_request_id"],
                **movement_outcome(row["target"], row["before"], row["installed"],
                    fleet_observation(row["target"]["fleet_id"],
                                      index.numeric_map("fleet").get(row["target"]["fleet_id"]))) }
                for row in cohort]
            self.record(prefix + "/completed.json", {"step": step, "advanced_days": advanced,
                "save": str(save), "save_sha256": headless.sha256(save), "results": results,
                "posts_before_scheduler": posts_before_scheduler,
                "posts_after_scheduler": posts_after_scheduler,
                "movement": outcomes, "human_ai": self.provider.world.human_ai_state(),
                "native_pending": v.store.pending(), "capture_end_offset": v.log.stat().st_size,
                "observations": {str(country): p.observations.visible(country) for country in countries}})
            self.record(prefix + "/developer.json", self.http())
            isolation = self.native_ai_observation(prefix + "/native-ai.json")
            if any(row["state"] == "failed" for row in outcomes) or advanced >= horizon:
                break
        self.record("date-observation.json", {"advanced_days": advanced, "movement": outcomes,
            "model_calls_unchanged": dict(self.calls) == calls, "native_pending": v.store.pending(),
            "vanilla_ai_suppression_verified": isolation["managed_native_updates_suppressed"],
            "unmanaged_native_updates_observed": isolation["unmanaged_native_updates_observed"],
            "all_dispatched_movements_arrived": bool(outcomes) and all(row["verified"] for row in outcomes)})

    def close(self):
        # Every cleanup runs even if the final save or another close fails.
        with ExitStack() as cleanup:
            cleanup.callback(self.stop_owned_game)
            if self.validator and hasattr(self.validator.provider, "world"):
                cleanup.callback(self.validator.provider.world.close)
            if self.provider:
                cleanup.callback(self.provider.world.close)
            if self.platform:
                cleanup.callback(self.platform.close)
            if self.server:
                self.server.shutdown()
                self.server.server_close()
            if self.validator:
                save = self.validator.engine.snapshot("acceptance-final")
                self.record("final-save.json", {"path": str(save), "sha256": headless.sha256(save)})

    def stop_owned_game(self):
        if (self.run / "session.json").exists():
            manifest = json.loads((self.run / "session.json").read_text())
            with redirect_stdout(io.StringIO()):
                headless.stop(SimpleNamespace(run_dir=self.run))
            deadline = time.monotonic() + 60
            pending = [manifest[name]["pid"] for name in ("game", "xvfb")]
            while pending and time.monotonic() < deadline:
                for pid in tuple(pending):
                    try:
                        os.waitpid(pid, os.WNOHANG)
                    except ChildProcessError:
                        pass
                    if not Path(f"/proc/{pid}").exists():
                        pending.remove(pid)
                if pending:
                    time.sleep(0.5)
            self.record("stopped.json", {"utc": stamp(), "game": manifest["game"],
                "remaining_pids": pending})
            if pending:
                raise RuntimeError("Owned processes have not exited after SIGTERM")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run"))
    parser.add_argument("config", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare(args.config, args.output)
        return
    acceptance = Acceptance(json.loads(args.config.read_text()))
    try:
        acceptance.start()
        results = acceptance.exercise()
        acceptance.observe_dates(results)
    except Exception as error:
        # Error strings can contain provider response data; never persist credentials.
        message = str(error).replace(acceptance.secret, "[redacted]") if acceptance.secret else str(error)
        acceptance.record("failure.json", {"utc": stamp(), "type": type(error).__name__, "message": message})
        raise SystemExit(1) from None
    finally:
        acceptance.close()
    acceptance.record("run-result.json", {"status": "finished", "output": str(acceptance.output)})


if __name__ == "__main__":
    main()
