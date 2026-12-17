"""Shared, in-process stand-ins for the Windows game and model."""
from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

from apps.desktop.tools import make_fixture_save as fixture
from iag.stellaris.execution.broker import NativeRuntimeBackend
from iag.stellaris.execution.capability_provider import capability_context
from iag.stellaris.execution.native_capabilities import CapabilityPhase, NativeCapability, NativeCapabilityStore
from iag.stellaris.execution.native_play import NativePlayService
from iag.stellaris.execution.native_runtime import NativeRuntimeTool
from iag.stellaris.execution.native_windows import windows_sdk

BOUND = "3_377233607"
OTHER = "_1474567734"
UUID_A = "d9d35d98-6e2d-4782-afe1-8273f1448c82"
GUARD = {"schema": "ogas.multiplayer_guard.v1", "installed": True, "sticky_locked": False,
         "write_allowed": True, "reason": "single_player_main_menu", "process_id": 4242,
         "process_start_ticks": "133900000000000000"}

START = "2231.04.12"
RESEARCH = {"area": "physics", "technology_id": "tech_desktop_fixture"}
BUILD = {"colony_id": 1, "zone_id": 2, "building_id": "building_desktop_fixture"}
MOVE = {"fleet_id": 1, "destination_system_id": 99999}
TARGETS = {"start_research": RESEARCH, "build_building": BUILD, "move_fleet": MOVE}


class SimulatedRuntime:
    def __init__(self, build_id):
        self.build_id = build_id
        self.guard = dict(GUARD)
        self.paused, self.date, self.campaign = False, START, BOUND
        self.binds, self.posts, self.queries = [], [], []
        self.reject = set()

    def available(self):
        return True

    def inspect_multiplayer_guard(self):
        return dict(self.guard)

    def inspect_campaign_identity(self):
        return {"date": self.date}

    def describe_recovered_commands(self, **_):
        return SimpleNamespace(process_id=GUARD["process_id"], instance_id=30,
                               sdk_fingerprint="a" * 64, build_id=self.build_id)

    def session_identity(self, **_):
        return {"country_id": 0, "process_id": GUARD["process_id"], "world_identity": 20,
                "game_date": 42, "paused": self.paused}

    def research_session(self, *, operation, token, **_):
        if operation == "bind":
            if not self.paused or not self.guard["write_allowed"] or self.binds:
                raise ValueError("The simulated runtime requires a fresh paused, single-player binding.")
            self.binds.append(token)
        if self.binds != [token]:
            raise ValueError("The simulated session token differs.")
        data = {**self.session_identity(), "instance_id": 30, "single_player": self.guard["write_allowed"],
                "authorized": self.paused and self.guard["write_allowed"]}
        return SimpleNamespace(outcome=SimpleNamespace(value="confirmed"), target_echo=json.dumps(data))


class SimulatedApplication:
    """Simulate native validation/Post behind the real NativeHarnessAdapter and receipt store."""

    windows_save_basis = NativePlayService.windows_save_basis

    def __init__(self, runtime, config, app, permissions):
        self.client = self.runtime = runtime
        self.campaign_id = config["native_capability_campaign_id"]
        self.authority = SimpleNamespace(application_id=app, actor_country_id=permissions["country_id"],
                                         execution_authorized=permissions["execution_authorized"])
        self.actions = permissions["action_types"]
        context = json.loads(Path(config["native_capability_session_path"]).read_text(encoding="utf-8"))
        if runtime.binds != [context["token"]]:
            raise ValueError("The simulated runtime is outside the bound session.")
        sdk = windows_sdk(context["build_id"])
        self.store = NativeCapabilityStore(config["native_capability_ledger_path"], capability_context(context, sdk))
        output = Path(config["native_capability_evidence_path"])
        output.mkdir(exist_ok=True, parents=True)
        self.provider = SimpleNamespace(output=output, context=context, world=SimpleNamespace(close=lambda: None),
                                        native_domain_provider=SimpleNamespace())
        self.offers = {}

    def capabilities(self):
        return [{"action_type": action, "description": action} for action in self.actions]

    def query(self, action, **_):
        if not self.runtime.paused or action not in self.actions:
            raise ValueError("The fixture action is unavailable in this decision window.")
        self.runtime.queries.append(action)
        target = TARGETS[action]
        handle = hashlib.md5(f"{action}/{len(self.runtime.queries)}".encode()).hexdigest()
        app = self.authority.application_id
        tool = NativeRuntimeTool(action_type=action, action_version=1, application_id=app,
                                 description=action, risk_class="state_change", parameters=(),
                                 verification_state="build_validation_pending")
        candidate = NativeCapability(candidate_id=hashlib.sha256(handle.encode()).hexdigest(),
            context=self.store.context, actor_field="country_id", actor_country_id=0,
            command_name=action, class_name="FixtureCommand", bindings=(), tool=tool, target=target,
            scope="fixture", phase=CapabilityPhase.NATIVE_VALID)
        self.offers[handle] = candidate
        if action == "build_building":
            return {"schema": "construction_search.v2", "status": "native_valid", "instances": [
                {"instance_id": handle, "building": target["building_id"], "colony": target["colony_id"],
                 "construction_cost": {"minerals": 100}}]}
        return {"schema": "native_action_query.v1", "status": "native_valid", "instances": [
            {"instance_id": handle, "parameters": target,
             "parameter_sources": {"source": "observed_save_hyperlane", "origin_system_id": 1,
                                   "game_date": self.runtime.date, "save_sha256": "e" * 64}}]}

    def search_construction_candidates(self, **kwargs):
        return self.query("build_building", **kwargs)

    def _offer_action(self, handle, _request_id=None):
        return SimpleNamespace(action_type=self.offers[handle].tool.action_type,
                               target=SimpleNamespace(model_dump=lambda **_: self.offers[handle].target))

    def execute_instance(self, handle, *, request_id):
        if not self.runtime.paused or not self.runtime.guard["write_allowed"]:
            raise ValueError("The simulated runtime blocked Post.")
        candidate = self.offers[handle]
        action = candidate.tool.action_type
        if action in self.runtime.reject:
            normalized = SimpleNamespace(status="rejected", evidence={"outcome_tier": "rejected_before_post"},
                                         error="Fixture Native IsValid rejected the current target")
        else:
            # The runtime fixture supplies one validated candidate and records
            # actual durable reservations/results for the save reconciler.
            with self.store._connect() as db:
                self.store._put(db, candidate)
            fingerprint = "f" * 64
            self.store.reserve_broker(request_id, fingerprint)
            if self.store.reserve(request_id, candidate, 0, candidate.target) is not None:
                raise ValueError("The fixture reused a native reservation.")
            self.runtime.posts.append(action)
            response = self.store.finish(request_id, candidate, {
                "submitted": True, **self.windows_save_basis(candidate),
            })
            from datetime import UTC, datetime
            self.store.finish_broker(request_id, fingerprint, {"created_at": datetime.now(UTC).isoformat(),
                                                             "status": "provisional_pending_save"})
            normalized = NativeRuntimeBackend._normalize(response)
        return self._result(request_id, normalized)

    @staticmethod
    def _result(request_id, normalized):
        evidence = {"backend_evidence": normalized.evidence, "error": normalized.error}
        result = {"status": normalized.status, "evidence": evidence}
        return SimpleNamespace(outcome_tier=normalized.evidence["outcome_tier"],
                               run_id=request_id, evidence=evidence, model_dump=lambda **_: result)

    def execute_recorded_instance(self, _handle, *, request_id):
        receipt = self.store.native_request_receipt(request_id)
        if not receipt["response"]:
            raise ValueError("No execution reservation for this offer")
        return self._result(request_id, NativeRuntimeBackend._normalize(receipt["response"]))

    def verify_movement_instance(self, *_args, **_kwargs):
        return None

    def control_native_ai(self):
        return {"active": False, "method": "windows_local_player_rule"}

    def retire_native_ai(self, *_args, **_kwargs):
        return None


class Model:
    def __init__(self):
        self.calls = 0

    def __call__(self, endpoint, messages, **_):
        self.calls += 1
        military = endpoint.model_id == "fixture-military"
        text = "\n".join(str(row.get("content", "")) for row in messages)
        if "Form a concise department brief" in text:
            return {"content": json.dumps({"domain": "military" if military else "economy", "brief": "Review fixture",
                                            "priorities": [], "constraints": []})}
        if "You are the responsible department." not in text:
            return {"content": json.dumps({"strategy_summary": "Fixture strategy", "objectives": [],
                                            "department_requests": {}, "event_chain_direction": ""})}
        tools = [row for row in messages if row["role"] == "tool"]
        queries = (
            [("move_fleet", "fleet_operations__inspect_native_instances", {"action_type": "move_fleet"})] if military else
            [("start_research", "economy_governance__inspect_native_instances", {"action_type": "start_research"}),
             ("build_building", "economy_governance__search_construction_candidates",
              {"resource": "minerals", "objective": "balanced", "limit": 1})])
        if not tools:
            return {"tool_calls": [{"id": action, "type": "function", "function": {"name": tool,
                         "arguments": json.dumps(args)}} for action, tool, args in queries]}
        responses = [json.loads(row["content"])["result"] for row in tools]
        assert all(row.get("instances") for row in responses), responses
        offers = [row["instances"][0]["instance_id"] for row in responses]
        return {"content": json.dumps({"title": "Fixture orders", "objective": "Exercise saved effects", "tasks": [
            {"node_id": action, "title": action, "objective": "Apply current offer", "due": "immediate",
             "action": {"action_type": action, "arguments": {"instance_id": handle}, "target_id": handle}}
            for (action, _, _), handle in zip(queries, offers, strict=True)]})}


def save(root, name, date=START, *, research=False, build=False, after=None):
    meta, text = fixture.build(date, False)
    text += f'galaxy={{ name="{UUID_A}" template="medium" }}\n'
    if research:
        text = text.replace('technology="tech_shields_2"', f'technology="{RESEARCH["technology_id"]}"', 1)
    if build:
        item = (
            '\n\t\t\t10=\n\t\t\t{\n\t\t\t\tpaying_country=0\n'
            '\t\t\t\tbuildable_planet_building={\n'
            f'\t\t\t\t\tbuilding="{BUILD["building_id"]}" planet={BUILD["colony_id"]}\n'
            '\t\t\t\t}\n\t\t\t}\n'
        )
        text = text.replace("items=\n  {", "items=\n  {" + item, 1)
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("meta", "mods={}\n" + meta)
        archive.writestr("gamestate", text)
    if after is not None:
        os.utime(path, (after, after))
    return path
