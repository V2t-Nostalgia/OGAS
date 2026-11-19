"""Own one Headless game and compose the existing Platform Harness synchronously.

No strategy, candidate solver, Registry or execution queue lives here. A failure
holds the paused game and its parent for Supervisor inspection; it is not a retry.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import socket
import time
import traceback
import uuid
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import headless_experiment as headless
from headless_validation import Validator

from iag.harness.context import normalize_observation
from iag.harness.calendar import GameDate
from iag.harness.native import NativeHarnessAdapter
from iag.harness.profiles import deepseek_platform_profile, qwopus_platform_profile
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.platform.observation import ObservationSource
from iag.platform.service import PlatformService
from iag.stellaris.execution.broker import ActionRisk, ExecutionAuthority
from iag.stellaris.execution.command_classification import operation_domain
from iag.stellaris.execution.candidate_evidence import CandidateEvidenceEnricher
from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
from iag.stellaris.execution.native_process import write_new


def stamp():
    return datetime.now(UTC).isoformat()


def resources(path):
    memory = {
        line.split(":")[0]: int(line.split()[1]) * 1024
        for line in Path("/proc/meminfo").read_text().splitlines()
        if ":" in line
    }
    return {
        "utc": stamp(),
        "available_memory_bytes": memory["MemAvailable"],
        "disk_free_bytes": shutil.disk_usage(path).free,
        "vmstat": Path("/proc/vmstat").read_text(),
        "parent_status": Path("/proc/self/status").read_text(),
    }


def require_reserve(sample, *, startup=False, startup_gib=12, runtime_gib=4):
    if not 2 <= runtime_gib <= 12 or not runtime_gib + 7 <= startup_gib <= 24:
        raise ValueError('Reserve must allow a 7 GiB game plus at least 2 GiB runtime headroom')
    if sample["available_memory_bytes"] < (startup_gib if startup else runtime_gib) * 1024**3:
        raise RuntimeError("Memory reserve reached; Supervisor inspection required")
    if sample["disk_free_bytes"] < 12 * 1024**3:
        raise RuntimeError(
            "Evidence disk reserve reached; do not delete historical data"
        )


def current_player(observations):
    players = [c for c in observations.countries() if c["human_player"] and c["normal"]]
    if len(players) != 1:
        raise ValueError("Exactly one current human normal empire is required")
    return players[0]


def safe_to_advance(result, *, uncertain, native_pending, suspended):
    if uncertain or native_pending or suspended:
        raise RuntimeError("Unresolved native outcome; no further Post or Step")
    if result.get("errors"):
        raise RuntimeError(
            "Harness reported an engineering/planning error; inspect before advancing"
        )


def restore_platform(config, destination):
    """Copy a stopped controller's state; never replay or attach to its game."""
    prior = config.get("continuation_output")
    if not prior:
        return False
    prior = Path(prior)
    stopped = json.loads((prior / "controller-stopped.json").read_text())
    save = json.loads((prior / "stopped-save.json").read_text())
    original = json.loads((prior / "input.json").read_text())
    if (stopped.get("gameplay_complete") is not False
            or original["config"]["campaign_id"] != config["campaign_id"]
            or Path(save["path"]).resolve() != Path(config["save"]).resolve()
            or save["sha256"] != config["save_sha256"]
            or headless.sha256(config["save"]) != save["sha256"]):
        raise ValueError("Continuation does not match the exact stopped campaign save")
    shutil.copytree(prior / "platform", destination)
    return True


def gameplay_tool_allowed(tool, domains, compiled_actions):
    if not tool.execution_available or domains & {"session", "script"}:
        return False
    # Compiled production descriptors already define ordinary semantic actions;
    # a partial research census cannot remove their reviewed production scope.
    return tool.action_type in compiled_actions or domains == {"gameplay"}


def autonomy_prompt_suffix(role_name):
    """Clarify delegated autonomy without expanding the leader's prompt boundaries."""
    return (
        " The user has delegated a complete autonomous game to this empire. "
        + (
            "Choose your own long-term strategic objectives, macro resource priorities and "
            "genuine empire-wide strategic constraints. Specific actions, targets, execution "
            "timing, sequences and operational dependencies remain for each responsible "
            "department to decide. This delegation does not expand the Supreme Leader's "
            "strict operational boundaries. "
            if role_name == "supreme_leader" else
            "Choose your own strategy, goals, targets and timing. "
        )
        + "Do not request approval for ordinary authorized gameplay. "
        "Missing tools or engineering failures should be reported honestly. "
        "The Supervisor does not choose your strategy. Never use debug or session-management actions."
    )


class SupervisedGame:
    def __init__(self, config):
        self.config = config
        self.output = Path(config["output"])
        self.output.mkdir(parents=True, exist_ok=False, mode=0o700)
        self.run = Path(config["run_dir"])
        self.platform = self.validator = self.provider = None
        self.stop = self.output / "STOP"
        self.campaign = config["campaign_id"]
        self.resume_event = None
        self.step_days = config.get("decision_step_days", 1)
        if type(self.step_days) is not int or not 1 <= self.step_days <= 360:
            raise ValueError("decision_step_days must be between 1 and 360")
        self.end_date = GameDate.parse(config['end_game_date']) if config.get('end_game_date') else None
        self.reserve = dict(startup_gib=config.get('startup_memory_gib', 12),
                            runtime_gib=config.get('runtime_memory_gib', 4))
        self.operator_directive = config.get("operator_directive")
        if self.operator_directive is not None and (
            not isinstance(self.operator_directive, str)
            or not self.operator_directive.strip()
            or len(self.operator_directive) > 4096
        ):
            raise ValueError("operator_directive must be a nonempty string of at most 4096 characters")

    def apply_operator_directive(self):
        if self.operator_directive is None:
            return
        self.platform.harness(self.country).configure_empire(
            self.campaign, str(self.country), directive=self.operator_directive)
        write_new(self.output / "operator-directive.json", {
            "utc": stamp(), "source": "human_operator", "country_id": self.country,
            "directive": self.operator_directive, "native_operations": 0,
        })

    def completion(self, endpoint, messages, **kwargs):
        before = resources(self.output)
        require_reserve(before, **self.reserve)
        directory = self.output / "model-calls" / uuid.uuid4().hex
        directory.mkdir(parents=True)
        write_new(
            directory / "started.json",
            {
                "utc": stamp(),
                "model": endpoint.model,
                "base_url": str(endpoint.base_url),
                "resources": before,
                "messages": messages,
                "options": kwargs,
            },
        )
        start = time.monotonic()
        try:
            response = chat_completion_message(endpoint, messages, **kwargs)
        except Exception as error:
            write_new(
                directory / "failed.json",
                {"utc": stamp(), "error": str(error), "automatic_retry": False},
            )
            raise
        after = resources(self.output)
        write_new(
            directory / "completed.json",
            {"utc": stamp(), "seconds": time.monotonic() - start, "response": response,
             "resources": after},
        )
        require_reserve(after, **self.reserve)
        return response

    def start(self):
        c = self.config
        hosted = c.get('model_profile') == 'deepseek'
        secret = os.environ.pop('OGAS_EXPERIMENT_API_KEY', '').strip() if hosted else None
        if hosted and not secret:
            raise ValueError('Missing experiment API key')
        if c.get('model_profile', 'qwopus') not in ('deepseek', 'qwopus'):
            raise ValueError('Unknown model profile')
        profile = (deepseek_platform_profile() if hosted else qwopus_platform_profile(
            c["model_base_url"], instance_urls=c.get("model_instance_urls")))
        if self.step_days > 1 and not hosted:
            profile.update(leader_review_interval_months=2,
                           diplomacy_interval_months=1,
                           department_review_interval_months=1,
                           max_department_reviews_per_tick=3)
        require_reserve(resources(self.output), startup=True, **self.reserve)
        for name in (
            "save",
            "runtime_library",
            "probe_library",
            "headless_library",
            "sdk",
        ):
            if headless.sha256(c[name]) != c[name + "_sha256"]:
                raise ValueError("Frozen input hash mismatch: " + name)
        restored = restore_platform(c, self.output / "platform")
        preview = ObservationSource(self.output / "input-observation")
        preview.update({"save_path": c["save"]}, self.campaign)
        player = current_player(preview)
        if self.end_date and GameDate.parse(preview.game_date).days_until(self.end_date) <= 0:
            raise ValueError('Experiment end must be later than the initial save')
        write_new(
            self.output / "input.json",
            {
                "utc": stamp(),
                "player": player,
                "date": preview.game_date,
                "save_sha256": c["save_sha256"],
                "config": c,
                "resources": resources(self.output),
            },
        )
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        with redirect_stdout(io.StringIO()):
            headless.start(
                SimpleNamespace(
                    game=Path(c["game"]),
                    run_dir=self.run,
                    headless_library=Path(c["headless_library"]),
                    runtime_library=Path(c["runtime_library"]),
                    probe_library=Path(c["probe_library"]),
                    save=Path(c["save"]),
                    port=port,
                    timeout=60 * 60 * 24 * 30,
                    capture_command_bodies=True,
                    serialized_body_research=False,
                )
            )
        self.validator = v = Validator(
            SimpleNamespace(
                run_dir=self.run,
                output=self.output / "binding",
                sdk=Path(c["sdk"]),
                rule_knowledge=Path(c["rule_knowledge"]),
                seed_ledger=Path(c["seed_ledger"]),
                mode="discover",
                launch_game=Path(c["game"]),
                session=None,
                country=player["country_id"],
                generic_rounds=0,
                catalog_rounds=1,
                step_days=[],
                scenario_save=[],
                restore_save=None,
                no_human_ai=True,
                stop_root=self.output,
            )
        )
        before = v.status()
        if not before["single_player"] or not before["paused"]:
            raise RuntimeError("A frozen single-player session is required")
        human_ai = v.provider.world.human_ai_state()
        write_new(self.output / "human-ai.json", human_ai)
        if human_ai["enabled"] or human_ai["forced"]:
            raise RuntimeError(
                "Human AI is enabled; do not let it choose player actions"
            )
        self.provider = provider = NativePlayProvider(
            v.client, v.context, v.sdk, v.store, self.output / "native"
        )
        # Reuse the qualified native-save building verifier as well as research.
        provider.enable_native_domain(area_for=v.area_for,
            effect_reader=v.effect_snapshot, effect_checker=v.effect_check)
        classes = defaultdict(set)
        for _, candidate in v.store.contracts():
            classes[candidate.tool.action_type].add(
                operation_domain(candidate.command_name)
            )
        groups = defaultdict(list)
        excluded = []
        compiled = v.client.describe_tools()
        compiled_actions = {tool.action_type for tool in compiled.tools}
        for tool in provider.manifest(compiled).tools:
            # A research-native contract is not by itself proof of player-facing
            # authority. Leave unclassified internal commands out of gameplay.
            if not gameplay_tool_allowed(tool, classes[tool.action_type], compiled_actions):
                excluded.append(tool.model_dump(mode="json"))
                continue
            groups[tool.application_id].append(tool)
        if not groups:
            raise RuntimeError("No production-native contract can be assigned")
        services, adapters = {}, []
        for app, tools in groups.items():
            authority = ExecutionAuthority(
                application_id=app,
                execution_authorized=True,
                granted_action_types=tuple(t.action_type for t in tools),
                actor_country_id=player["country_id"],
                allowed_risk_classes=tuple({ActionRisk(t.risk_class) for t in tools}),
            )
            services[(self.campaign, str(player["country_id"]), app)] = (
                NativePlayService(provider, authority, campaign_id=self.campaign)
            )
            domain = {
                "economy_governance": "economy",
                "fleet_operations": "military",
            }.get(app, "general")
            adapters.append(
                NativeHarnessAdapter(services, application_id=app, domain=domain)
            )
        self.platform = p = PlatformService(
            self.output / "platform",
            native_adapters=adapters,
            completion_fn=self.completion,
        )
        p.save_settings(
            {
                "session_id": self.campaign,
                "game_root": c["game"],
                "autonomy_enabled": True,
                "save_path": str(v.engine.snapshot("initial-player-observation")),
                "observation_epoch": int(p.settings().get("observation_epoch", 0)) + int(restored),
                **c.get('rule_settings', {}),
            }
        )
        if hosted:
            # Use the Platform's single RuleService for both query and candidate evidence.
            for service in services.values():
                service.construction_rules = p.rules
                service.evidence_enricher = CandidateEvidenceEnricher(p.rules)
        p.observations.update(p.settings(), self.campaign)
        if current_player(p.observations)["country_id"] != player["country_id"]:
            raise ValueError("Loaded player differs from the source save")
        p.select_empires(
            {
                "manage_player": True,
                "player_country_id": player["country_id"],
                "ai_country_ids": [],
            }
        )
        self.country = player["country_id"]
        profile.update(
            execution_authorized=True,
            allowed_actions=[t.action_type for ts in groups.values() for t in ts],
        )
        for name, role in profile["roles"].items():
            role["system_prompt"] += autonomy_prompt_suffix(name)
        if hosted:
            # Secrets go through the existing local secret store, never the profile evidence.
            for name in profile['roles']:
                p.secrets.set(f'{self.campaign}/{self.country}/{name}', secret)
            for i in range(len(profile['experts'])):
                p.secrets.set(f'{self.campaign}/{self.country}/expert/{i}', secret)
            del secret
        p.save_empire_config(self.country, profile)
        self.apply_operator_directive()
        if restored:
            harness = p.harness(self.country)
            if harness.store.uncertain_submissions(self.campaign, str(self.country)):
                raise RuntimeError("Retained uncertain intent requires reconciliation before continuation")
            # A cold load invalidates executable handles, not historical receipts
            # or the model's strategic memory. The model must obtain new offers.
            harness.plan_book.cancel(self.campaign, str(self.country), reason="native_world_rebound")
            boundary = harness.contexts.observe(normalize_observation(
                p.visible(self.country), session_id=self.campaign, country_id=str(self.country)))
            write_new(self.output / "continuation.json", {
                "previous_output": c["continuation_output"], "save_sha256": c["save_sha256"],
                "timeline": p.observations.timeline, "context_boundary": str(boundary),
                "old_scheduled_handles_cancelled": True, "receipts_and_model_history_retained": True,
                "old_requests_replayed": False,
            })
            event_id = "runtime-rebound-" + uuid.uuid4().hex
            self.resume_event = {
                "event_id": event_id, "event_chain_id": event_id,
                "kind": "runtime_rebound", "requires_leader": True,
                "payload": {
                    "reason": "The exact saved campaign continued in a new native instance. "
                    "Recheck visible facts and current tools before planning; previous executable "
                    "handles are invalid. Historical receipts and strategic memory are retained. "
                    "Research choices now belong only to model plans, not the legacy automatic selector.",
                },
            }
            write_new(self.output / "resume-event.json", self.resume_event)
        write_new(
            self.output / "ready.json",
            {
                "utc": stamp(),
                "parent": headless.identity(os.getpid()),
                "game": v.engine.manifest["game"],
                "context": {k: val for k, val in v.context.items() if k != "token"},
                "player": player,
                "assigned_actions": profile["allowed_actions"],
                "excluded": excluded,
                "model_profile": profile,
                "human_ai": human_ai,
                "preflight": p.preflight(),
            },
        )

    def day(self, index):
        v, p = self.validator, self.platform
        directory = self.output / "days" / f"{index:08d}"
        directory.mkdir(parents=True, exist_ok=False)
        require_reserve(resources(self.output), **self.reserve)
        before = v.engine.control("state")
        if before.get("screen") != "game" or not before["clock"]["paused"]:
            raise RuntimeError(
                "Unexpected game screen/clock; inspect terminal state without guessing victory"
            )
        at_end = self.end_date is not None and GameDate.parse(before['date']) >= self.end_date
        save = v.engine.snapshot("day-" + str(index))
        p.save_settings({"save_path": str(save)})
        p.observations.update(p.settings(), self.campaign)
        if not p.empire_enabled(self.country):
            raise RuntimeError(
                "Managed empire is no longer eligible; inspect possible elimination"
            )
        write_new(
            directory / "started.json",
            {
                "utc": stamp(),
                "before": before,
                "save": str(save),
                "resources": resources(self.output),
            },
        )
        start = time.monotonic()
        result = p._run_empire(self.country, event=self.resume_event,
                              run_models=True, process_diplomacy=False)
        self.resume_event = None
        elapsed = time.monotonic() - start
        after = v.engine.control("state")
        write_new(
            directory / "evaluated.json",
            {
                "utc": stamp(),
                "seconds": elapsed,
                "result": result,
                "after": after,
                "native_pending": v.store.pending(),
                "resources": v.engine.resources(),
            },
        )
        if after["date"] != before["date"] or not after["clock"]["paused"]:
            raise RuntimeError("Date changed during model/Submission Phase")
        safe_to_advance(
            result,
            uncertain=p.harness(self.country).store.uncertain_submissions(
                self.campaign, str(self.country)
            ),
            native_pending=v.store.pending(),
            suspended=self.provider.native_suspended,
        )
        if at_end:
            write_new(self.output / 'milestone.json', {
                'utc': stamp(), 'date': before['date'], 'target': str(self.end_date),
                'boundary_observation_and_due_work_processed': True, 'gameplay_complete': False,
            })
            return False
        if self.stop.exists():
            return False
        days = p.harness(self.country).next_wakeup_days(
            self.campaign, str(self.country), before["date"], self.step_days)
        if self.end_date:
            days = min(days, GameDate.parse(before['date']).days_until(self.end_date))
        require_reserve(resources(self.output), **self.reserve)
        write_new(directory / "pacing.json", {
            "utc": stamp(), "current_date": before["date"],
            "configured_maximum_days": self.step_days, "advance_days": days,
            "reason": "bounded_by_current_review_schedule_and_unfinished_intents",
        })
        step = v.engine.advance(days, persist=False)
        checkpoint = v.engine.snapshot("confirmed-day-" + str(index))
        write_new(
            directory / "completed.json",
            {
                "utc": stamp(),
                "step": step,
                "checkpoint": str(checkpoint),
                "checkpoint_sha256": headless.sha256(checkpoint),
                "gameplay_complete": False,
            },
        )
        print(
            json.dumps(
                {
                    "day": index,
                    "advanced_days": days,
                    "date": step["after"]["date"],
                    "model_calls": result.get("model_calls"),
                    "submissions": len(result.get("submitted", [])),
                    "seconds": elapsed,
                }
            ),
            flush=True,
        )
        return True

    def run_forever(self):
        try:
            self.start()
            index = 0
            while not self.stop.exists():
                if not self.day(index):
                    break
                index += 1
        except Exception as error:  # noqa: BLE001 - stop all gameplay until Supervisor inspection
            write_new(
                self.output / ("needs-supervisor-" + uuid.uuid4().hex + ".json"),
                {
                    "utc": stamp(),
                    "error": type(error).__name__ + ": " + str(error),
                    "traceback": traceback.format_exc(),
                    "automatic_replay": False,
                    "gameplay_complete": False,
                },
            )
            print("SUPERVISOR_REQUIRED: " + str(error), flush=True)
            # Preserve Yama parentage and the frozen live world for diagnosis.
            while not self.stop.exists():
                time.sleep(5)
        finally:
            if self.validator is not None:
                try:
                    snapshot = self.validator.engine.snapshot("supervisor-stop")
                    write_new(
                        self.output / "stopped-save.json",
                        {"path": str(snapshot), "sha256": headless.sha256(snapshot)},
                    )
                except Exception as error:  # noqa: BLE001 - retain unconfirmed final save
                    write_new(
                        self.output / "stopped-save-unconfirmed.json",
                        {"error": str(error), "automatic_replay": False},
                    )
            if self.platform is not None:
                self.platform.close()
            if self.provider is not None:
                self.provider.world.close()
            if self.validator is not None:
                self.validator.provider.world.close()
            if (self.run / "session.json").exists():
                headless.stop(SimpleNamespace(run_dir=self.run))
            write_new(
                self.output / "controller-stopped.json",
                {"utc": stamp(), "gameplay_complete": False},
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    SupervisedGame(json.loads(args.config.read_text())).run_forever()


if __name__ == "__main__":
    main()
