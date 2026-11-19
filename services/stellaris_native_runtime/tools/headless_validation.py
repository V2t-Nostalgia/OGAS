#!/usr/bin/env python3
"""Bounded real-engine scenarios over the production capability Broker.

No command constructors, registry or native queue live here. The loaded engine
is reused; saves/progression only supply missing candidate preconditions.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import sqlite3
import sys
import time
from types import SimpleNamespace
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import headless_experiment as headless
from incremental_recovered_commands import write_new
from phase2_capabilities import (
    PhaseTwoCapabilityProvider,
    ResearchNativeDomainProvider,
    capability_broker,
    dispatch_via_broker,
    effect_already_satisfied,
    has_effect_query,
    ownership_and_snapshot,
    register_candidate,
)
from phase2_operations import PhaseTwoOperator
from phase2_research import check_process
from phase2_operations import CaptureWindow
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import CandidateIdentity, ExecutionAuthority, PreparedAction, SourceSnapshot
from iag.stellaris.execution.native_capabilities import NativeCapabilityContext, NativeCapabilityStore, canonical, constructor_options
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeValidationNotStarted
from iag.stellaris.state.extract_game_state import construction_item_profile, load_gamestate, load_save_metadata
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.research_profiles import RESEARCH_AREAS, extract_research_profile
from iag.stellaris.state.planet_profiles import integer_list

START = "research_technology_command"
CANCEL = "cancel_research_technology_command"
BUILD = "add_buildable_to_queue_command"


class UncertainHeadlessStep(RuntimeError):
    """A step may have executed; an older save cannot authorize its repetition."""


def watch_graph_recipe_groups(recipes):
    """Keep global record closures out of the actor's ordinary relation closure."""
    local, global_groups = [], {}
    for recipe in recipes:
        queries = [field.record_query for field in recipe.fields if field.record_query is not None]
        if not queries:
            local.append(recipe)
            continue
        key = canonical(sorted(canonical(query.model_dump(mode='json')) for query in queries))
        global_groups.setdefault(key, []).append(recipe)
    return ((False, tuple(local)), *((True, tuple(rows)) for rows in global_groups.values()))


def provider_candidate_window(probe, start, limit):
    """Wrap a shrinking native domain within the existing per-day call budget."""
    if not 0 <= start < 16 or not 1 <= limit <= 4:
        raise ValueError("Invalid bounded Provider cursor")
    visited, index = set(), start
    for _ in range(limit):
        if index in visited:
            break
        visited.add(index)
        result = probe(index)
        count = result.candidate_count
        if not 0 <= count <= 16:
            raise ValueError("Provider domain exceeds native candidate bound")
        yield index, result
        if not count:
            break
        index = 0 if index >= count else (index+1) % count


def recoverable_watch_read_failure(error):
    if isinstance(error, UncertainHeadlessStep):
        return False
    if isinstance(error, TimeoutError):
        return True
    detail = str(error)
    return detail in {
        "No current single-player research status: runtime_response_timeout",
        "No current single-player research status: runtime_request_active",
    }


class Measurements:
    def __init__(self, output):
        self.output, self.rows = output, []

    @contextmanager
    def stage(self, name, **labels):
        start = time.perf_counter()
        cpu = time.process_time()
        row = {"stage": name, **labels}
        try:
            yield row
        except Exception as error:
            row["error"] = type(error).__name__ + ": " + str(error)
            raise
        finally:
            row["seconds"] = time.perf_counter() - start
            row["process_cpu_seconds"] = time.process_time() - cpu
            self.rows.append(row)
            with (self.output / "timings.jsonl").open("a") as stream:
                stream.write(json.dumps(row) + "\n")


class WatchStageTimings:
    """CPU and observed lane waits, without treating missing telemetry as zero."""
    def __init__(self, client):
        self.client, self.seconds, self.details = client, {}, {}

    def start(self):
        diagnostics = getattr(self.client, 'request_diagnostics', ())
        diagnostics = diagnostics if isinstance(diagnostics, (list, tuple)) else ()
        return (time.perf_counter(), time.process_time(),
                {id(row) for row in diagnostics if isinstance(row, dict)})

    def finish(self, name, start):
        wall, cpu = time.perf_counter()-start[0], time.process_time()-start[1]
        lifecycles = {}
        diagnostics = getattr(self.client, 'request_diagnostics', ())
        for row in diagnostics if isinstance(diagnostics, (list, tuple)) else ():
            if id(row) in start[2] or not isinstance(row, dict):
                continue
            lifecycle = row.get('lifecycle') or {}
            enqueued, dequeued = lifecycle.get('enqueued_ns'), lifecycle.get('dequeued_ns')
            if (lifecycle.get('known') and type(enqueued) is int and type(dequeued) is int
                    and 0 < enqueued <= dequeued):
                lifecycles[lifecycle['request_id']] = (enqueued, dequeued)
        intervals, union_ns = sorted(lifecycles.values()), 0
        end = 0
        for begin, stop in intervals:
            union_ns += max(0, stop-max(begin, end))
            end = max(end, stop)
        self.seconds[name] = wall
        self.details[name] = dict(wall_seconds=wall, process_cpu_seconds=cpu,
            non_cpu_wall_seconds=max(0, wall-cpu), lifecycle_request_ids=sorted(lifecycles),
            queue_wait_sum_seconds=sum(b-a for a,b in intervals)/1e9 if intervals else None,
            queue_wait_union_seconds=union_ns/1e9 if intervals else None,
            queue_wait_scope='observed_requests_only' if intervals else 'unavailable')
        return wall


@dataclass
class PlannedWatch:
    command: str
    continuation: object | None
    requests: tuple = ()
    completed: dict | None = None


@dataclass(frozen=True)
class WatchValidationAttempts:
    # Only explicitly cancelled, never-started validations may precede the last result.
    attempts: tuple

    @property
    def result(self):
        return self.attempts[-1][1]


class MeasuredClient(NativeRuntimeClient):
    def __init__(self, endpoint, measurements):
        super().__init__(endpoint, timeout_seconds=30)
        self.measurements = measurements
        self.collect_lifecycle_timings = False

    def _measure_lifecycles(self, response, request):
        """Optional socket-thread telemetry; never enqueue, reconcile or replay work."""
        if not self.collect_lifecycle_timings or request['action'].startswith('inspect_request_'):
            return
        members = [(request['request_id'], request['action'])]
        if request['action'] == 'validate_constraint_candidates':
            payload = json.loads(response.target_echo) if response.target_echo.startswith('{') else {}
            members = [(item['request_id'], 'validate_recovered_command') for item in payload.get('results', ())]
        for original, action in members:
            diagnostic = dict(request_id=original, action=action, replayed=False,
                              classification='timing_observation')
            start = time.perf_counter()
            try:
                query_id = 'timing-' + uuid.uuid4().hex
                wire = f'IAG1\t{query_id}\tinspect_request_lifecycle\t0\t{original}\n'.encode('ascii')
                reply = self._parse_response(self._exchange(wire), request_id=query_id,
                                            action='inspect_request_lifecycle', country_id=0)
                lifecycle = json.loads(reply.target_echo)
                if lifecycle.get('known') and (lifecycle.get('request_id') != original
                                               or lifecycle.get('action') != action):
                    raise ValueError('Timing lifecycle identity mismatch')
                diagnostic['lifecycle'] = lifecycle
            except (ValueError, KeyError, OSError, RuntimeError) as error:
                diagnostic['inspection_error'] = str(error)
            diagnostic['inspection_seconds'] = time.perf_counter()-start
            write_new(self.measurements.output/'lifecycles'/(original+'.json'), diagnostic)
            with self._diagnostic_lock:
                self.request_diagnostics.append(diagnostic)
                del self.request_diagnostics[:-128]

    def _request(self, **kwargs):
        action = kwargs["action"]
        stage = {"validate_recovered_command": "candidate_generation_and_native_validation",
                 "submit_recovered_command": "session_post_with_native_revalidation",
                 "research_session": "state_observation"}.get(action, "runtime_catalog")
        with self.measurements.stage(stage, request_id=kwargs["request_id"]) as timing:
            response = super()._request(**kwargs)
            # Session tokens remain in the private context, not the trace.
            value = response.model_dump(mode="json")
            if response.target_echo.startswith("{"):
                payload = json.loads(response.target_echo)
                timing["native_us"] = {k: payload[k] for k in
                    ("elapsed_us", "create_us", "populate_us", "validate_us", "destroy_us") if k in payload}
                if payload.get('status') == 'call_exception':
                    with self._diagnostic_lock:
                        self.request_diagnostics.append(dict(request_id=kwargs['request_id'],action=action,
                            command_name=payload.get('command_name'),classification='native_call_exception',
                            replayed=False,unix_time=time.time(),response=value))
            write_new(self.measurements.output / "responses" / (kwargs["request_id"] + ".json"), value)
            self._measure_lifecycles(response, kwargs)
            return response

    def validate_constraint_candidates(self, *, catalog, requests, **kwargs):
        try:
            answers = super().validate_constraint_candidates(catalog=catalog,requests=requests,**kwargs)
        except Exception:
            for row in requests:
                self.reconcile_request(request_id=row['request_id'],action='validate_recovered_command',
                    country_id=0xFFFFFFFF if row.get('country_id') is None else row['country_id'],
                    command_name=row['command_name'])
            raise
        for row, answer in zip(requests,answers,strict=True):
            if isinstance(answer,NativeValidationNotStarted):
                continue
            if isinstance(answer,Exception):
                if not any(d['request_id'] == row['request_id'] for d in self.request_diagnostics):
                    self.reconcile_request(request_id=row['request_id'],action='validate_recovered_command',
                        country_id=0xFFFFFFFF if row.get('country_id') is None else row['country_id'],
                        command_name=row['command_name'])
            elif answer.status == 'call_exception':
                with self._diagnostic_lock:
                    self.request_diagnostics.append(dict(request_id=row['request_id'],action='validate_recovered_command',
                        command_name=row['command_name'],classification='native_call_exception',
                        replayed=False,unix_time=time.time(),response=answer.model_dump(mode='json')))
        return answers


class ScenarioPlanner:
    """Only known, bounded legitimate prerequisites; no synthetic state."""
    def __init__(self, steps=(30, 180, 180), saves=()):
        self.steps, self.saves = list(steps), list(saves)

    @staticmethod
    def prerequisite(command, reason):
        return START if command == CANCEL and reason == "no_country_research_candidate" else None

    def next_scenario(self):
        if self.steps:
            return "advance", self.steps.pop(0)
        if self.saves:
            return "load", self.saves.pop(0)
        return None


class Engine:
    def __init__(self, run, output, metrics):
        self.run, self.output, self.metrics = Path(run), output, metrics
        self.reload_count = 0
        self.refresh()

    def refresh(self):
        self.manifest = json.loads((self.run / "session.json").read_text())

    def control(self, command, timeout=60):
        with self.metrics.stage("headless_control", command=command) as row:
            with redirect_stdout(io.StringIO()):
                receipt = headless.command(SimpleNamespace(run_dir=self.run, command=command, timeout=timeout))
            row["reply"] = receipt["reply"]
        return json.loads(receipt["reply"][3:]) if receipt["reply"].startswith("ok {") else receipt["reply"]

    def ready(self):
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            headless.check_process(self.manifest["game"])
            try: log = (self.run / "headless.log").read_text(errors="replace")
            except FileNotFoundError: log = ""  # exec precedes the preload constructor's log open.
            if "view: in game" in log:
                break
            time.sleep(2)
        else:
            raise TimeoutError("Headless did not load within startup budget")
        state = self.control("state", timeout=180)
        if state.get("screen") != "game":
            raise RuntimeError("Engine has not loaded a real world")
        if not state["clock"]["paused"]:
            state = self.set_paused(True)
        if not state["clock"]["paused"]:
            raise RuntimeError("Native pause was not established")
        return self.establish_galaxy_view(state)

    def set_paused(self, paused):
        """One qualified CPauseGame Post, then observation; never a key or retry."""
        reply = self.control("pause on" if paused else "pause off")
        if reply != "ok pause post_returned_verify_state":
            raise RuntimeError(f"Native pause change was not accepted; no retry: {reply}")
        self.control("tick 2")
        state = self.control("state")
        if state.get("screen") != "game" or state.get("clock", {}).get("paused") is not paused:
            raise RuntimeError("Native pause change not confirmed; no retry")
        return state

    def establish_galaxy_view(self, before):
        """Avoid the observed system-view RenderShip loop without native patches."""
        if before.get("view") == "galaxy":
            return before
        if not str(before.get("view", "")).startswith("system ") or not before["clock"]["paused"]:
            raise RuntimeError("Headless render-view setup requires a known frozen game view")
        directory = self.output/("render-view-"+uuid.uuid4().hex)
        directory.mkdir()
        write_new(directory/"started.json", {"before":before,"command":"view galaxy","game":self.manifest["game"]})
        replies = [self.control("view galaxy")]
        after = self.control("state")
        observations = [after]
        def frozen(state):
            return (all(state.get(key)==before.get(key) for key in ("screen","days","date","ticks"))
                    and state.get("clock")==before.get("clock"))
        # Guarded view galaxy aborts restored native focus before LeaveSystem.
        # No asynchronous input fallback can outlive its multiplayer admission.
        if (after.get("view") != "galaxy" or after.get("days") != before.get("days")
                or not frozen(after)):
            write_new(directory/"unconfirmed.json", {"after":after,"observations":observations,
                "replies":replies,"automatic_retry":False})
            raise RuntimeError("Headless render-view change not confirmed without clock changes")
        write_new(directory/"completed.json", {"after":after,"observations":observations,"replies":replies,
            "simulation_steps":0,"runtime_replaced":False})
        return after

    def resources(self):
        headless.check_process(self.manifest["game"])
        values = Path(f"/proc/{self.manifest['game']['pid']}/stat").read_text().rsplit(")",1)[1].split()
        return {"pid":self.manifest["game"]["pid"], "unix_time":time.time(),
            "cpu_seconds":(int(values[11])+int(values[12]))/os.sysconf("SC_CLK_TCK"),
            "rss_bytes":int(values[21])*os.sysconf("SC_PAGE_SIZE")}

    def startup_timings(self):
        markers = {}
        for line in (self.run/"headless.log").read_text(errors="replace").splitlines():
            match = re.match(r"\[headless\s+([0-9.]+)\] (.*)",line)
            if not match: continue
            elapsed,text = float(match[1]),match[2]
            for name,pattern in (("main_menu","main menu after"),("load_enter","LaunchSave("),
                ("load_return","LaunchSave returned"),("in_game","view: in game"),("first_state","state -> ok")):
                if text.startswith(pattern): markers.setdefault(name,elapsed)
        if "load_enter" in markers and "load_return" in markers:
            markers["native_load_seconds"]=markers["load_return"]-markers["load_enter"]
        return markers

    def snapshot(self, label):
        directory = self.run / "saves" / (label + "-" + uuid.uuid4().hex[:8])
        directory.mkdir()
        with self.metrics.stage("save_persistence", label=label):
            self.control("save " + str(directory))
            files = list(directory.glob("*.sav"))
            if len(files) != 1:
                raise RuntimeError("Native save reply did not produce one save")
            meta = load_save_metadata(files[0])
            record = {"path": str(files[0]), "sha256": headless.sha256(files[0]), "metadata": meta}
            write_new(directory / "snapshot.json", record)
        return files[0]

    def advance(self, days, *, persist=True):
        before = self.control("state")
        intent = self.output/("step-"+uuid.uuid4().hex)
        intent.mkdir()
        write_new(intent/"started.json", {"before":before,"days":days,"process":self.manifest["game"],
            "step_retries_allowed":False})
        step_error = None
        try:
            with self.metrics.stage("scenario_preparation", days=days):
                self.control("step " + str(days), timeout=180)
        except (TimeoutError, OSError, RuntimeError) as error:
            step_error = type(error).__name__+": "+str(error)
        observations = []
        after = None
        # Only read-only confirmation is retried. A lost step reply is not
        # evidence that the side effect did not happen.
        for _ in range(3):
            try:
                after = self.control("state",timeout=15)
                observations.append({"state":after})
                break
            except (TimeoutError, OSError, RuntimeError) as error:
                observations.append({"error":type(error).__name__+": "+str(error)})
        if after is None or after["days"]-before["days"] != days or not after["clock"]["paused"]:
            write_new(intent/"uncertain.json", {"step_error":step_error,"observations":observations,
                "classification":"runtime_unresponsive" if after is None else
                    "step_not_observed_no_retry" if after["days"]==before["days"] else "unexpected_progress",
                "step_replayed":False})
            raise UncertainHeadlessStep("Headless step confirmation unavailable; no automatic step replay")
        write_new(intent/"completed.json", {"after":after,"step_error":step_error,
            "confirmation_recovered":step_error is not None or len(observations)>1,
            "observations":observations,"step_replayed":False})
        if persist:
            self.snapshot("after-" + str(days))
        return {"before":before, "after":after,"journal":str(intent),
                "confirmation_recovered":step_error is not None or len(observations)>1}

    def reload(self, save, *, continuation_sha256=None):
        """Pinned upstream supports one load/run. Restart only for an alternate save."""
        try: headless.check_process(self.manifest["game"])
        except FileNotFoundError: pass  # Resume a transition that already stopped its owned PID.
        libraries = {Path(p).name: Path(p) for p in self.manifest["libraries"]}
        self.reload_count += 1
        next_run = self.run.parent / (self.run.name + "-s" + str(self.reload_count))
        with self.metrics.stage("scenario_load_and_startup", save=str(save)):
            headless.stop(SimpleNamespace(run_dir=self.run))
            # Wait only for the exact prior game to exit before another allocation.
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try: headless.check_process(self.manifest["game"])
                except FileNotFoundError: break
                time.sleep(.2)
            else:
                if continuation_sha256 is None or headless.sha256(Path(save)) != continuation_sha256:
                    raise RuntimeError("Old owned engine has not exited; no verified continuation for escalation")
                # Only unattended recovery from an exact persisted checkpoint
                # may retire an unresponsive owned experiment after SIGTERM.
                # Ordinary scenario reloads never acquire this permission.
                headless.check_process(self.manifest["game"])
                write_new(self.output/("unresponsive-retirement-"+uuid.uuid4().hex+".json"), {
                    "game":self.manifest["game"],"save":str(save),"sha256":continuation_sha256,
                    "sigterm_wait_seconds":30,"signal":"SIGKILL","unsaved_progress_restored":False})
                os.kill(self.manifest["game"]["pid"],signal.SIGKILL)
                deadline = time.monotonic()+15
                while time.monotonic()<deadline:
                    try:headless.check_process(self.manifest["game"])
                    except FileNotFoundError:break
                    time.sleep(.2)
                else:raise RuntimeError("Exact unresponsive experiment still present; no replacement")
            # A terminated game's established control connections can outlive
            # its PID. A new isolated scenario does not require the old port.
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                next_port = listener.getsockname()[1]
            with redirect_stdout(io.StringIO()):
                headless.start(SimpleNamespace(game=Path(self.manifest["game"]["exe"]).parent,
                    headless_library=libraries["headless.so"], runtime_library=libraries["ogas.so"],
                    probe_library=libraries["command-probe.so"], save=Path(save), run_dir=next_run,
                    port=next_port, timeout=14400,
                    capture_command_bodies=self.manifest.get("environment", {}).get("IAG_COMMAND_PROBE_CAPTURE_BODIES") == "1",
                    serialized_body_research=self.manifest.get("environment", {}).get("IAG_NATIVE_RUNTIME_BODY_RESEARCH") == "1"),
                    game_version=headless.manifest_game_version(self.manifest))
            self.run = next_run; self.refresh(); self.ready()


def building_effect(before, after, target):
    previous = {row["item_id"] for row in before["items"]}
    added = [row for row in after["items"] if row["item_id"] not in previous]
    return len(added) == 1 and all(str(added[0].get(k)) == str(target[k])
        for k in ("colony_id", "zone_id", "building_id")) and added[0]["queued"]


class MeasuredCaptureWindow(CaptureWindow):
    def __init__(self, log, world, metrics):
        super().__init__(log, world)
        self.metrics = metrics

    def finish(self, *args, **kwargs):
        with self.metrics.stage("execution_dispatch_observation"):
            return super().finish(*args, **kwargs)


class HeadlessDayOperator(PhaseTwoOperator):
    """An owned launch's exact frozen clock, not an override of user pauses."""
    def __init__(self, validator, output):
        super().__init__(validator.client, validator.context, validator.sdk, output)
        self.validator = validator
        self._frozen_read_scope = None

    @staticmethod
    def _read_scope(state):
        return tuple(state.get(key) for key in ('world_identity','instance_id','game_date',
            'post_invocations','paused','single_player','authorized'))

    @contextmanager
    def frozen_read_window(self, state):
        """Reuse clock ownership only inside R1-R4; R5 rechecks both clocks.

        This is not a cached grant for submission. No Post or Step is allowed
        in this window, and no decision escapes before the final frame check.
        """
        if getattr(self,'_frozen_read_scope',None) is not None:
            raise RuntimeError('Nested Headless read window is not supported')
        if not self.owns_frozen_fixture(state):
            raise RuntimeError('Headless read window requires its owned frozen clock')
        scope = self._read_scope(state)
        if None in scope:
            raise RuntimeError('Headless read window frame is incomplete')
        self._frozen_read_scope = scope
        try:
            yield
        finally:
            self._frozen_read_scope = None

    def owns_frozen_fixture(self, state):
        validator = self.validator
        if not getattr(validator.args, "launch_game", None):
            return False
        check_process(self.context)
        manifest = validator.engine.manifest
        if (manifest["game"]["pid"] != self.context["pid"]
                or str(manifest["game"]["start_ticks"]) != str(self.context["start_ticks"])
                or state.get("world_identity") != self.context["world_identity"]
                or state.get("instance_id") != self.context["instance_id"]
                or state.get("single_player") is not True or state.get("paused") is not True):
            return False
        cached = getattr(self,'_frozen_read_scope',None)
        if cached is not None:
            return self._read_scope(state) == cached
        clock = validator.engine.control("state")
        return clock.get("screen") == "game" and clock["clock"]["paused"] is True


class Validator:
    def __init__(self, args):
        checkpoint = getattr(args, "discovery_checkpoint", None)
        history = getattr(args, "frontier_history", None)
        if checkpoint and history:
            raise ValueError("Full discovery checkpoint and search-only history are mutually exclusive")
        from headless_frontier import read_search_history
        self.search_history = read_search_history(history) if history else None
        self.args = args
        self.output = args.output.resolve(); self.output.mkdir(parents=True, exist_ok=False, mode=0o700)
        self.metrics = Measurements(self.output)
        self.engine = Engine(args.run_dir, self.output, self.metrics)
        self.sdk = json.loads(args.sdk.read_text())
        self.log = self.engine.run / "commands.jsonl"
        self.planner = ScenarioPlanner(args.step_days, args.scenario_save)
        self.results, self.gaps, self.areas = [], [], {}
        self.discovery_state = {"sdk_position":0,"source_offsets":{},"attempts":{}}
        self.frontier = None
        if args.restore_save:
            if args.session: raise ValueError("A new loaded world requires a new runtime session")
            self.engine.reload(args.restore_save)
            self.log = self.engine.run / "commands.jsonl"
        self.engine.ready()
        self.knowledge = None
        if getattr(args, "rule_knowledge", None):
            self.load_rule_knowledge()
        self.resources_before = self.engine.resources()
        self.bind(json.loads(args.session.read_text()) if args.session else None)
        self.native_incidents = dict(getattr(args,'native_incidents',None) or {})
        self.recovery_root = Path(getattr(args,'stop_root',self.output))/'incident-recovery'
        from headless_recovery import incident_history
        for record in incident_history(self.recovery_root/'incidents', build_id=self.catalog.build_id,
                                       sdk_fingerprint=self.catalog.sdk_fingerprint):
            self.native_incidents.update({name:record for name in record['command_names']})
        if checkpoint:
            prior = json.loads(checkpoint.read_text())
            if (prior["process_id"] != self.context["pid"]
                    or prior["world_identity"] != self.context["world_identity"]
                    or prior["instance_id"] != self.context["instance_id"]
                    or prior["sdk_fingerprint"] != self.catalog.sdk_fingerprint):
                raise ValueError("Discovery checkpoint belongs to another engine")
            self.discovery_state = prior["discovery"]

    def load_rule_knowledge(self):
        from script_candidates.knowledge import RuleKnowledge
        manifest = self.engine.manifest
        declared = manifest["environment"].get("HEADLESS_DLCS", "").split(";")
        declared = [name for name in declared if name]
        observed = [match[1] for line in (self.engine.run/"headless.log").read_text().splitlines()
                    if (match := re.match(r"^\[headless\s+[0-9.]+\] DLC on  (.+)$", line))]
        config = self.engine.run/"home/.local/share/Paradox Interactive/Stellaris/dlc_load.json"
        if sorted(observed) != sorted(declared) or config.exists():
            raise ValueError("Effective content requires a confirmed launcher/DLC/Mod context")
        context = {"confirmed":True, "enabled_dlcs":sorted(declared), "mods":[]}
        self.knowledge = RuleKnowledge.load(self.args.rule_knowledge, self.sdk,
            binary_sha256=manifest["game_sha256"], load_context=context,
            content_roots=(Path(manifest["game"]["exe"]).parent,))
        write_new(self.output/"rule-knowledge.json", {
            "source":str(self.args.rule_knowledge), "sha256":headless.sha256(self.args.rule_knowledge),
            "effective_content":context, "commands":len(self.knowledge.document["commands"]),
            "content_fingerprint":self.knowledge.content.fingerprint})

    def probe(self, name, index=0):
        return self.client.validate_recovered_command(request_id="probe-" + uuid.uuid4().hex,
            command_name=name, country_id=self.args.country, candidate_index=index, candidate_source="native_domain")

    def verify_capture_identity(self):
        if self.engine.manifest["environment"].get("IAG_COMMAND_PROBE_CAPTURE_BODIES") != "1":
            return
        with self.log.open() as stream:
            header = json.loads(stream.readline())
        expected = dict(schema="iag.stellaris.command_probe.v4", kind="probe_started",
            pid=self.engine.manifest["game"]["pid"], build_id=self.catalog.build_id,
            sdk_fingerprint=self.catalog.sdk_fingerprint,
            serialized_body_capture_enabled=True, update_clone_capture_enabled=True)
        mismatches = {key: dict(expected=value, observed=header.get(key))
            for key, value in expected.items() if header.get(key) != value}
        if mismatches:
            raise ValueError("Command Probe/Runtime identity mismatch before authorization: "
                + json.dumps(mismatches, sort_keys=True))

    def bind(self, context=None):
        old_world = getattr(getattr(self, "provider", None), "world", None)
        if old_world is not None:
            old_world.close()
        self.client = MeasuredClient(self.engine.run / "runtime.sock", self.metrics)
        self.catalog = self.client.describe_recovered_commands(request_id="catalog-" + uuid.uuid4().hex)
        self.verify_capture_identity()
        sample = self.probe(START)
        self.context = context or {"pid": self.engine.manifest["game"]["pid"],
            "start_ticks": str(self.engine.manifest["game"]["start_ticks"]),
            "executable": self.engine.manifest["game"]["exe"], "country_id": self.args.country,
            "world_identity": sample.world_identity, "instance_id": self.catalog.instance_id,
            "game_date": sample.game_date_before, "token": secrets.token_hex(32)}
        if self.context["pid"] != self.catalog.process_id or self.context["world_identity"] != sample.world_identity:
            raise ValueError("Session context does not belong to this Headless PID/world")
        if (str(self.context["start_ticks"]) != str(self.engine.manifest["game"]["start_ticks"])
                or self.context["instance_id"] != self.catalog.instance_id):
            raise ValueError("Session process lifetime or runtime instance changed")
        self.context["game_date"] = sample.game_date_before
        self.context.update(binary_sha256=self.engine.manifest["game_sha256"],
                            sdk_fingerprint=self.catalog.sdk_fingerprint,
                            endpoint=str(self.engine.run / "runtime.sock"),
                            command_log=str(self.log),
                            control_lock_path=str(self.engine.run / "research-control.lock"),
                            save_root=str(self.engine.run / "saves"))
        if (getattr(self.args, "generic_rounds", 0) or getattr(self.args, "catalog_rounds", 0)
                or getattr(self.args, "mode", "discover") == "playable"):
            # Yama permits an ancestor to read its own descendant. Fail before
            # binding a grant if the caller launched this engine separately.
            descriptor = os.open(Path(f"/proc/{self.context['pid']}/mem"), os.O_RDONLY)
            os.close(descriptor)
        if context is None: self.status("bind")
        else: self.status()
        # Persist the grant before any save/provider initialization can fail.
        # A bound Runtime cannot be rebound, and its token must not be lost.
        self.session_path = self.output / ("session-" + uuid.uuid4().hex + ".json")
        write_new(self.session_path, self.context)
        baseline = self.engine.snapshot("scenario-baseline")
        research = extract_research_profile(load_gamestate(baseline), self.args.country)
        for area, details in research["fields"].items():
            for technology in details["legal_candidate_ids"]:
                self.areas[technology] = area
            if details["current"]:
                self.areas[details["current"]["technology_id"]] = area
        self.configure_store()

        if not getattr(self.args,"no_human_ai",False):
            self.ensure_human_ai()

    def ensure_human_ai(self):
        """The existing console producer, never direct Execute or a raw write."""
        from phase2_state import ReadOnlyWorld
        directory = self.output/("human-ai-"+uuid.uuid4().hex)
        directory.mkdir(mode=0o700)
        try:
            world = getattr(self.provider,"world",None) or ReadOnlyWorld(self.context,self.sdk)
            before = world.human_ai_state()
        except (ValueError,RuntimeError,OSError) as error:
            write_new(directory/"unconfirmed.json",{"error":str(error),"native_write_attempted":False})
            self.gaps.append({"reason":"human_ai_state_unavailable","detail":str(error)})
            return
        write_new(directory/"before.json",before)
        if before["enabled"]:
            write_new(directory/"result.json",{"enabled_verified":True,"changed":False,"state":before})
            return
        intent = self.engine.run/"human-ai-activation.json"
        if intent.exists():
            self.gaps.append({"reason":"existing_human_ai_intent_unconfirmed_no_replay","intent":str(intent)})
            return
        operator = PhaseTwoOperator(self.client,self.context,self.sdk,directory/"control")
        try:
            state = self.engine.control("state")
            if not state["clock"]["paused"]:
                raise RuntimeError("Human AI setup requires a frozen dedicated Headless fixture")
            write_new(directory/"started.json",{"command":"console ToggleHumanAI","before":before,
                "world":self.context["world_identity"],"date":self.context["game_date"],
                "uncertain_outcome_replay_allowed":False})
            write_new(intent,{"evidence":str(directory),"world":self.context["world_identity"],
                              "automatic_replay":False})
            reply = self.engine.control("console ToggleHumanAI")
            write_new(directory/"completed.json",{"reply":reply})
            self.engine.control("tick 2")
            after = world.human_ai_state()
            write_new(directory/"result.json",{"enabled_verified":after["enabled"],"changed":True,"state":after,
                "behavior_verified":False})
            if not after["enabled"]:
                self.gaps.append({"reason":"human_ai_console_not_yet_effective_no_automatic_toggle_retry"})
        except (ValueError,RuntimeError,OSError) as error:
            write_new(directory/"unconfirmed.json",{"error":str(error),"automatic_toggle_retry":False})
            self.gaps.append({"reason":"human_ai_setup_unconfirmed","detail":str(error)})
        finally:
            operator.close()

    def configure_store(self):
        context = NativeCapabilityContext(build_id=self.catalog.build_id, sdk_fingerprint=self.catalog.sdk_fingerprint,
            process_id=self.context["pid"], process_start_ticks=str(self.context["start_ticks"]),
            world_identity=self.context["world_identity"], instance_id=self.context["instance_id"],
            country_id=self.args.country)
        # All invocations against this PID share durable unknown-outcome truth.
        # Changing an output/report directory must never create a replay lane.
        ledger = getattr(self.args, "capability_ledger", None) or self.engine.run / "capabilities.sqlite"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        seed = getattr(self.args, "seed_ledger", None)
        if seed is not None and not ledger.exists():
            # Transfer generic contracts/evidence, never replay concrete refs or
            # unresolved requests from the other process/world.
            with sqlite3.connect(f"file:{seed.resolve()}?mode=ro", uri=True) as source:
                with sqlite3.connect(ledger) as target:
                    source.backup(target)
            write_new(self.output / "seed-ledger.json", {"source":str(seed),
                "sha256":headless.sha256(seed), "destination":str(ledger),
                "concrete_candidates_replayed":False})
        self.store = NativeCapabilityStore(ledger, context)
        relation_schema = getattr(self.args,'relation_schema',None)
        if relation_schema is not None:
            schema = self.store.put_relation_schema(json.loads(Path(relation_schema).read_text()))
            write_new(self.output/'relation-knowledge.json',dict(source=str(relation_schema),
                sha256=schema.sha256,build=schema.build,sdk=schema.sdk))
        if self.store.pending():
            self.gaps.append({"reason":"unresolved_effects_retained_validation_only",
                              "request_ids":[p["request_id"] for p in self.store.pending()]})
        self.domain_provider = ResearchNativeDomainProvider(self.client, self.store, operator=self,
            token=self.context["token"], area_for=self.area_for,
            effect_reader=self.effect_snapshot, effect_checker=self.effect_check)
        self.provider = self.domain_provider
        if (getattr(self.args, "generic_rounds", 0) or getattr(self.args, "catalog_rounds", 0)
                or getattr(self.args, "mode", "discover") == "playable"):
            self.provider = PhaseTwoCapabilityProvider(self.client, self.context, self.sdk,
                self.store, self.output / "capability-operations")
            self.provider.attach_native_domain(self.domain_provider)
        self.provider.test_intent_checkpoint = self.checkpoint_test_intent
        self.broker = capability_broker(self.provider)

    def checkpoint_test_intent(self, candidate, request_id):
        """Disposable Headless test policy, not normal Application authority."""
        before = self.status()
        if before.get("paused") is not True:
            raise RuntimeError("Destructive Headless test needs a frozen exact-save checkpoint")
        save = self.engine.snapshot("before-test-"+request_id)
        after = self.status()
        keys = ("world_identity", "instance_id", "country_id", "game_date", "paused", "post_invocations")
        if any(before.get(k) != after.get(k) for k in keys):
            raise RuntimeError("World/date changed while saving destructive test boundary")
        continuation = {}
        if hasattr(self,'watch_tick'):
            continuation = dict(logical_tick=self.watch_tick, post_counter=after['post_invocations'],
                recorded_ns=time.time_ns(), observed_request_ids=[r['request_id'] for r in self.store.request_history()],
                session_identity={k:self.context[k] for k in ('pid','start_ticks','world_identity','instance_id')})
        write_new(self.output/"test-checkpoints"/(request_id+".json"), {
            "request_id":request_id, "candidate_id":candidate.candidate_id,
            "risk_class":candidate.tool.risk_class, "context":candidate.context.model_dump(mode="json"),
            "state":after, "path":str(save), "sha256":headless.sha256(save),
            "purpose":"headless_test_intent_only", "post_invoked":False, **continuation})

    def status(self, operation="status"):
        check_process(self.context)
        response = self.client.research_session(request_id="state-" + uuid.uuid4().hex,
            operation=operation, country_id=self.args.country, world_identity=self.context["world_identity"],
            instance_id=self.context["instance_id"], game_date=self.context["game_date"], token=self.context["token"])
        state = json.loads(response.target_echo)
        if response.outcome != "confirmed" or state.get("authorized") is not True:
            raise RuntimeError("Native session state rejected: " + response.detail)
        return state

    def area_for(self, technology, reason, state):
        sources = []
        if technology in self.areas:
            sources.append({"area":self.areas[technology], "source":"bound_save_or_prior_observation"})
        # IsValid text describes prerequisite technologies too. Its localized
        # icons/words do not identify the candidate technology's research area.
        # The original reason remains in the native response evidence.
        # ResearchSession::ResearchState emits the native area's array index.
        # New technologies can appear long after the initial save was indexed.
        for row in state.get("research_state") or ():
            if row.get("technology") != technology:
                continue
            index = row.get("area")
            if type(index) is not int or not 0 <= index < len(RESEARCH_AREAS):
                raise ValueError("Current native research area is unknown")
            sources.append({"area":RESEARCH_AREAS[index], "source":"current_native_research_state",
                            "native_area_index":index, "game_date":state.get("game_date")})
        knowledge = getattr(self,"knowledge",None)
        if knowledge is not None:
            definition = knowledge.content.family("technology").get(technology)
            if definition is not None:
                area = definition.scalar("area")
                if area not in RESEARCH_AREAS:
                    raise ValueError("Verified technology definition has an ambiguous research area")
                sources.append({"area":area, "source":"verified_effective_script_definition",
                                "content_fingerprint":knowledge.content.fingerprint})
        areas = {source["area"] for source in sources}
        if not areas:
            raise ValueError("No observed research area for technology")
        if len(areas) != 1 or not areas <= set(RESEARCH_AREAS):
            raise ValueError("Research area sources disagree")
        area = next(iter(areas))
        self.areas[technology] = area
        if not hasattr(self,"area_evidence"):
            self.area_evidence = {}
        self.area_evidence[technology] = sources
        return area

    def effect_snapshot(self, candidate):
        from iag.stellaris.execution.movement_effect import MOVEMENT_SCOPES, fleet_observation
        if candidate.scope in MOVEMENT_SCOPES:
            with self.metrics.stage("effect_state_observation", command=candidate.command_name):
                save = self.engine.snapshot("movement-effect")
                index = WorldStateIndex(load_gamestate(save))
                fleet_id = candidate.target['fleet_id']
                return {'kind': 'saved_fleet_movement', 'save': str(save), 'sha256': headless.sha256(save),
                        'fleet': fleet_observation(fleet_id, index.numeric_map('fleet').get(fleet_id))}
        if candidate.command_name != BUILD:
            with self.metrics.stage("effect_state_observation", command=candidate.command_name):
                return self.status()
        with self.metrics.stage("effect_state_observation", command=BUILD):
            save = self.engine.snapshot("building-effect")
            index = WorldStateIndex(load_gamestate(save))
            queues = {qid: set(integer_list(block or "", "items")) for qid, block in index.construction_queues().items()}
            items = []
            for iid, block in index.construction_items().items():
                row = construction_item_profile(iid, block)
                if str(row.get("colony_id")) != str(candidate.target["colony_id"]): continue
                row["queued"] = iid in queues.get(int(row["queue_id"]), set()) if row["queue_id"] is not None else False
                items.append(row)
            return {"save": str(save), "sha256": headless.sha256(save), "items": items}

    def effect_check(self, candidate, before, after):
        with self.metrics.stage("postcondition_verification", command=candidate.command_name):
            if candidate.command_name == BUILD: return building_effect(before, after, candidate.target)
            return ResearchNativeDomainProvider.effect_matches(candidate, before, after)

    def capture_window(self, world_identity):
        return MeasuredCaptureWindow(self.log, world_identity, self.metrics)

    def claim_execution_actor(self, country):
        """Explicit test-driver admission; read-only discovery does not claim AI."""
        control = self.domain_provider.actor_control(country, operation="actor_claim")
        write_new(self.output / "actor-control" / (uuid.uuid4().hex + ".json"), control)
        return control

    def dispatch(self, validation, *, prerequisite=False):
        candidate = self.domain_provider.register(validation)
        previously_verified = bool(candidate.effect_evidence)
        frame = self.status()
        digest = hashlib.sha256(canonical(frame).encode()).hexdigest()
        self.provider._fixtures.add(digest)
        try:
            self.broker.refresh_native_capabilities()
            target = self.broker.registry.get(candidate.tool.action_type).validate_target(candidate.target)
            app = candidate.tool.application_id
            request_id = "headless-" + uuid.uuid4().hex
            prepared = PreparedAction(request_id=request_id, action_intent_id=candidate.candidate_id,
                application_id=app, action_type=candidate.tool.action_type, target=target,
                candidate=CandidateIdentity.for_target(candidate.candidate_id, target),
                source_snapshot=SourceSnapshot(campaign_id="headless-"+str(self.context["world_identity"]),
                    revision=frame["game_date"], game_date=str(frame["game_date"]), source_kind="native_state",
                    native_state_sha256=digest, world_identity=self.context["world_identity"],
                    runtime_instance_id=self.context["instance_id"]),
                authority=ExecutionAuthority(application_id=app, execution_authorized=True,
                    granted_action_types=(candidate.tool.action_type,),
                    allowed_risk_classes=(ActionRisk(candidate.tool.risk_class),), actor_country_id=self.args.country))
            with self.metrics.stage("broker_execution_and_effect", command=validation.command_name):
                self.claim_execution_actor(candidate.actor_country_id)
                result = self.broker.execute(prepared)
            promoted = self.store.get(candidate.candidate_id)
            row = {"command": validation.command_name, "candidate_id": candidate.candidate_id,
                   "native_identity": validation.candidate_identity, "prerequisite": prerequisite,
                   "previously_verified": previously_verified,
                   "phase": promoted.phase.value, "result": result.model_dump(mode="json")}
            self.results.append(row); write_new(self.output/"executions"/(request_id+".json"), row)
            print(json.dumps({k:row[k] for k in ("command","native_identity","phase")}), flush=True)
            return promoted.phase.value == "live_verified"
        finally:
            self.provider._fixtures.discard(digest)

    def valid(self, command, index=0):
        result = self.probe(command, index)
        if result.status == "call_exception": raise RuntimeError("Native call exception; stop affected engine")
        if result.native_is_valid is True: return result
        self.gaps.append({"command":command,"index":index,"reason":result.reason,
            "native_reason":result.native_reason,"date":result.game_date_before})
        return None

    def generic_capabilities(self):
        """Reuse type contracts on current native objects through the Broker.

        The seed's instance refs and pending requests are never submitted.
        Public parameters are rebound and natively checked before each Post.
        """
        rounds = max(getattr(self.args, "generic_rounds", 0), getattr(self.args, "catalog_rounds", 0))
        if not rounds:
            return
        from iag.stellaris.execution.native_candidates import NativeCandidateService
        from iag.stellaris.execution.native_instances import current_variant_targets

        tried = set()
        positions = {}
        service = NativeCandidateService(self.store.recipe)
        completed_types = {c.command_name for grade, c in self.store.contracts()
                           if grade in {"execution_observed", "live_verified"}}
        for round_index in range(rounds):
            stop_root = getattr(self.args,"stop_root",self.output)
            if (stop_root/"STOP").exists():
                break
            if self.provider.native_suspended:
                break
            directory = self.output / ("generic-round-" + str(round_index))
            self.next_scene = None
            with self.metrics.stage("generic_capability_expansion", round=round_index):
                operator = PhaseTwoOperator(self.client, self.context, self.sdk, directory)
                try:
                    state = operator.status()
                    if state["paused"] and not state["pause_owned"]:
                        # This dedicated engine is owned by this experiment.
                        # Its Headless pause is separate from the native named
                        # pause acquired below. No normal game is controlled.
                        self.engine.set_paused(False)
                        sample = self.probe(START)
                        self.context["game_date"] = sample.game_date_before
                        operator.context["game_date"] = sample.game_date_before
                    if not operator.status()["pause_owned"] and not operator.pause():
                        raise RuntimeError("Unable to acquire Headless research pause")
                    self.context["game_date"] = operator.status()["game_date"]
                    world = self.provider.world
                    if getattr(self.args, "catalog_rounds", 0):
                        self.discover_catalog(operator, directory)
                    else:
                        self.discover_generic(operator, directory)
                    # Unknown effects retain their durable reservation. Native
                    # read-only construction can continue, but never replay Post.
                    if self.store.pending():
                        continue
                    for actor in self.provider.submission_actor_domain(operator):
                        for grade, prototype in self.store.contracts():
                            if (prototype.command_name in completed_types
                                    or prototype.construction_source != "layout_population"):
                                continue
                            key = (actor, self.store.variant_identity(prototype), self.context["game_date"])
                            if key in tried:
                                continue
                            tried.add(key)
                            try:
                                frame = operator.status()
                                snapshot = self.provider.candidate_snapshot(prototype.command_name, actor, operator, frame)
                                position_key = actor, self.store.variant_identity(prototype)
                                previous = positions.get(position_key, {})
                                try:
                                    page = current_variant_targets(service, snapshot, (prototype,), actor,
                                        budget=2, offset=previous.get('offset', 0),
                                        continuation_domain=previous.get('domain'))
                                except ValueError:
                                    if not previous:
                                        raise
                                    # Continue a position only in an equal, complete domain.
                                    # Never carry old validity, references or witnesses forward.
                                    page = current_variant_targets(service, snapshot, (prototype,), actor, budget=2)
                                write_new(directory/('candidate-page-'+uuid.uuid4().hex+'.json'), {
                                    'command':prototype.command_name, 'actor':actor,
                                    'page':{k:v for k,v in page.items() if k != 'next_cursor'}})
                                positions[position_key] = {'offset':page['next_offset'] or 0,
                                                           'domain':page['continuation_domain']}
                                if not page['targets']:
                                    self.gaps.append({'command':prototype.command_name,'country':actor,
                                        'reason':page['domain_status'],'details':page['variant_gaps'],
                                        'date':frame['game_date']})
                                for target in page['targets']:
                                    candidate = self.provider.prepare(action_type=prototype.tool.action_type,
                                        country_id=actor, target=target, operator=operator)
                                    before = ownership_and_snapshot(world, candidate)
                                    if effect_already_satisfied(candidate, before):
                                        continue
                                    self.claim_execution_actor(candidate.actor_country_id)
                                    result = dispatch_via_broker(self.broker, self.provider, operator,
                                        candidate, request_id="headless-generic-" + uuid.uuid4().hex)
                                    current = self.store.get(candidate.candidate_id)
                                    row = {"command":candidate.command_name, "candidate_id":candidate.candidate_id,
                                        "native_identity":candidate.candidate_id, "actor_country_id":actor,
                                        "phase":current.phase.value, "result":result.model_dump(mode="json"),
                                        "previously_verified":False, "prerequisite":False}
                                    self.results.append(row)
                                    write_new(self.output/"executions"/(result.run_id+".json"),row)
                                    if self.store.pending():
                                        return
                                    if current.phase.value in {"execution_observed", "live_verified"}:
                                        completed_types.add(candidate.command_name)
                                    # Any Post invalidates the rest of this native snapshot,
                                    # including a rejected or unconfirmed operation.
                                    break
                            except (ValueError, KeyError, OSError) as error:
                                self.gaps.append({"command":prototype.command_name,"country":actor,
                                    "reason":str(error),"date":self.context["game_date"]})
                finally:
                    if not self.provider.native_suspended and operator.status()["pause_owned"]:
                        operator.resume()
                    operator.close()
            # Bounded legitimate progression supplies new state without
            # reloading the fixture or changing its speed setting.
            self.engine.ready()
            if self.next_scene is not None and not self.store.pending():
                self.apply_scene(self.next_scene)
                continue
            if round_index + 1 < rounds and not getattr(self.args, "catalog_rounds", 0):
                self.engine.advance(30)
                sample = self.probe(START)
                self.context["game_date"] = sample.game_date_before

    def apply_scene(self, scene):
        kind,value = scene
        if kind == "advance":
            if not self.planner.steps or value != self.planner.steps[0]:
                raise ValueError("Scene progression is not the pending bounded step")
            self.engine.advance(value)
            self.planner.steps.pop(0)
            scene_state=self.discovery_state.setdefault("scene",{})
            scene_state["advanced_days"]=scene_state.get("advanced_days",0)+value
            scene_state["advanced_steps"]=scene_state.get("advanced_steps",0)+1
            self.context["game_date"]=self.probe(START).game_date_before
        elif kind == "load":
            target=Path(value)
            selected=next((p for p in self.planner.saves if Path(p).resolve()==target.resolve()),None)
            if selected is None:
                raise ValueError("Scene fixture is not in the pending inspected alternatives")
            fixture_hash=headless.sha256(target)
            self.engine.reload(target)
            self.planner.saves.remove(selected)
            self.log=self.engine.run/"commands.jsonl"
            self.frontier=None
            self.bind()
            tried=self.discovery_state.setdefault("scene",{}).setdefault("tried_fixtures",[])
            if fixture_hash not in tried:
                tried.append(fixture_hash)
        else:
            raise ValueError("Unsupported automatic scene transition")

    def ingest_gap_observation(self, path):
        from iag.stellaris.execution.capability_gaps import ObservationBudgetExceeded

        try:
            return self.gap_ledger.ingest(path, expected_sdk=self.catalog.sdk_fingerprint)
        except ObservationBudgetExceeded as error:
            write_new(path.with_name(path.name + '.gap-ingestion-deferred.json'), {
                'status': 'observation_budget_deferred', 'source': str(path),
                'observed_bytes': error.observed_bytes, 'limit_bytes': error.limit_bytes,
                'expected_sdk_fingerprint': self.catalog.sdk_fingerprint,
                'source_sdk_verified': False, 'source_sha256': None,
                'source_bytes_consumed_as_observations': 0,
                'prior_observations_retained': True,
                'native_request_outcome_inferred': False,
                'reason': str(error)})
            return 0

    def discover_catalog(self, operator, directory):
        """Complete SDK traversal using the existing native bounded resolver.

        All native calls and Broker contracts remain in their existing lanes.
        Native-pool truth is retained separately from understood callable input.
        """
        from headless_frontier import CatalogFrontier, plan_constraints, probe_frontier_round, scenario_fingerprint
        from headless_scenarios import ScenePlanner, NativeObservation, Provenance, inspect_fixture

        if self.frontier is None:
            self.frontier = CatalogFrontier(self.sdk, operator.catalog,
                contracts=self.store.contracts(),
                worker_index=getattr(self.args, "worker_index", 0),
                worker_count=getattr(self.args, "worker_count", 1),
                state=self.discovery_state.get("frontier"), history=getattr(self, "search_history", None))
            self.search_history = None
        self.frontier.refresh_coverage(self.store.contracts())
        from iag.stellaris.execution.capability_gaps import CapabilityGapLedger, dependency_versions
        if not hasattr(self, 'gap_ledger'):
            ledger = getattr(self.args, 'capability_ledger', None) or getattr(self.store, 'path', None)
            path = (Path(ledger).with_name(Path(ledger).stem + '.gaps-' + self.frontier.fingerprint + '.sqlite')
                    if ledger else directory / 'capability-gaps.sqlite')
            self.gap_ledger = CapabilityGapLedger(path, self.sdk)
            self.gap_versions = dependency_versions(self.sdk, operator.catalog,
                runtime_sha256=headless.sha256(self.engine.run/'libraries/ogas.so'),
                probe_sha256=headless.sha256(self.engine.run/'libraries/command-probe.so'),
                rule_knowledge_identity=headless.sha256(self.args.rule_knowledge) if self.args.rule_knowledge else None,
                loaded_content_identity=self.knowledge.content.fingerprint if self.knowledge else None)
        quarantines = self.store.execution_quarantines()
        by_name = {}
        for _, candidate in self.store.contracts():
            by_name.setdefault(candidate.command_name, []).append(
                quarantines.get(self.store.variant_identity(candidate)))
        self.frontier.configure_gap_schedule(self.gap_ledger, self.gap_versions,
            tick=self.context['game_date'],
            quarantines={**{name: incidents[0] for name, incidents in by_name.items() if all(incidents)},
                         **getattr(self,'native_incidents',{})})
        snapshot = self.engine.snapshot("frontier-state")
        fixture = inspect_fixture(snapshot, self.sdk)
        actors = self.provider.submission_actor_domain(operator)
        actor_position = self.discovery_state.get("actor_position", 0)
        actor = actors[actor_position % len(actors)] if actors else self.context["country_id"]
        self.discovery_state["actor_position"] = actor_position + 1
        invocation = {**self.context, "country_id":actor}
        # Date-only changes must not reset exhausted parameter searches. The
        # persisted snapshot is evidence, while facts determine the retry key.
        scenario = {"actor_country_id":actor, "facts":{
            item.native_type:{"state":item.state, "count":item.available,
                              "references":list(item.references)} for item in fixture.objects}}
        try:
            scenario["resources"]=self.provider.world.resources(actor)
        except (ValueError,KeyError,OSError):
            pass  # Unsupported economy modules are not fabricated state changes.
        if not scenario["facts"]:
            scenario["fixture_sha256"] = fixture.sha256
        from script_candidates.constraints import World
        plans, domain_cache, script_world = {}, {}, World()
        for name in self.frontier.constraint_plan_names(scenario,limit=16):
            try:
                from iag.stellaris.execution.native_candidates import NativeCandidateService
                recipe = self.store.recipe(name)
                frame = operator.status()
                candidate_snapshot = (self.provider.candidate_snapshot(name,actor,operator,frame)
                    if recipe is not None and not recipe.unresolved else None)
                plans[name] = plan_constraints(self.frontier,name,scenario,invocation,
                    world=self.provider.world,candidate_limit=self.args.candidates,
                    caller_text="OGAS capability probe",domain_cache=domain_cache,
                    knowledge=getattr(self,"knowledge",None),script_world=script_world,
                    candidate_service=NativeCandidateService(self.store.recipe),candidate_snapshot=candidate_snapshot,
                    research_sources=lambda:self.provider.research_parameter_sources(name,actor,operator,frame,
                        cache=domain_cache),search_state=self.discovery_state.setdefault('service_search',{}).setdefault(name,{}))
            except (ValueError,KeyError,OSError) as error:
                plans[name] = {"sdk_fingerprint":self.frontier.fingerprint,
                    "scenario_key":scenario_fingerprint(scenario),"candidates":[],
                    "blockers":["constraint_planning_gap:"+str(error)],"query_gaps":[]}
        write_new(directory/"constraint-plans.json",plans)
        for name, plan in plans.items():
            if not plan.get('candidates') and (plan.get('query_gaps') or plan.get('blockers')):
                gaps = plan.get('query_gaps') or plan['blockers']
                reason = 'constraint_parameter_source_gap'
                self.frontier.record_gap(name, {'status': 'resolver_gap', 'reason': reason,
                    'blockers': [gap if isinstance(gap, dict) else {'kind': str(gap)} for gap in gaps]}, scenario)
        events = []
        actor_registration_cache = {}
        def started(item):
            write_new(directory/(item["request_id"]+"-started.json"),
                      {"selection":item, "context":invocation, "fixture_sha256":fixture.sha256})
        def completed(item, result):
            write_new(directory/(item["request_id"]+"-completed.json"),result.model_dump(mode="json"))
        def integrate(item, result):
            if not (item["provenance"]["can_register"] or item["provenance"].get("needs_bound_validation")):
                return
            try:
                evidence = directory/(item['request_id']+'-completed.json')
                if result.candidate_source == "native_domain":
                    result = result.model_copy(update={"sdk_fingerprint":operator.catalog.sdk_fingerprint,
                        "instance_id":operator.catalog.instance_id})
                    candidate = self.domain_provider.register(result)
                else:
                    row = {"command":result.command_name, "class":result.class_name,
                           "bindings":[b.model_dump(mode="json") for b in result.bindings]}
                    if item.get('construction_evidence') is not None:
                        row.update(construction_source='native_typed_constructor',
                                   construction_evidence=item['construction_evidence'])
                    registration = self.registration_context(operator,row,actor=actor,
                        cache=actor_registration_cache)
                    candidate = register_candidate(self.store, self.sdk, row, **registration)
                    if (result.candidate_source == "legacy_bounded" or result.country_id != candidate.actor_country_id
                            or candidate.construction_source=='native_typed_constructor'
                            and result.candidate_identity!=candidate.candidate_id):
                        # Legacy results do not attest native pause state. Reuse
                        # the same exact typed inputs on the guarded codec lane.
                        request = "frontier-contract-"+uuid.uuid4().hex
                        write_new(directory/(request+"-started.json"),
                                  {"candidate_id":candidate.candidate_id,"source_request":item["request_id"]})
                        result = self.client.validate_constraint_candidate(request_id=request,
                            command_name=candidate.command_name, catalog=operator.catalog,
                            expected_world=self.context["world_identity"], expected_date=self.context["game_date"],
                            candidate_identity=candidate.candidate_id, bindings=candidate.bindings,
                            country_id=candidate.actor_country_id,
                            **constructor_options(candidate))
                        evidence = directory/(request+'-completed.json')
                        write_new(evidence,result.model_dump(mode="json"))
                    candidate = register_candidate(self.store, self.sdk, row, result, **registration)
                event = {"command":candidate.command_name,"candidate_id":candidate.candidate_id,
                         "phase":candidate.phase.value,"broker_registered":True}
                if candidate.construction_source != 'native_domain':
                    event['relation_learning'] = self.learn_validated_recipe(candidate,result,operator,evidence)
                events.append(event)
                self.frontier.refresh_coverage(self.store.contracts())
            except (ValueError, KeyError) as error:
                self.frontier.state["types"][item["command_name"]].pop("coverage",None)
                events.append({"command":item["command_name"],"broker_registered":False,
                               "reason":str(error)})
        report = probe_frontier_round(self.frontier, self.client, invocation, scenario,
            command_limit=16, candidate_limit=self.args.candidates, call_budget=64,
            max_seconds=120, constraint_plans=plans,
            on_result=integrate, on_started=started, on_completed=completed)
        self.discovery_state["frontier"] = self.frontier.checkpoint()
        write_new(directory/"catalog-frontier.json",report)
        self.ingest_gap_observation(directory/"catalog-frontier.json")
        self.gap_ledger.refresh(contracts=self.store.contracts())
        write_new(directory/"capability-registrations.json",events)
        if report["aborted"]:
            self.provider.native_suspended = True
            raise RuntimeError("Catalog native work isolated: "+report["aborted"])
        # Plan missing scenes over real snapshots; plans never fabricate IDs or
        # execute a console effect. The existing scheduler consumes choices.
        fixtures = [inspect_fixture(path,self.sdk) for path in self.planner.saves[:32]]
        scenes = ScenePlanner(self.sdk, fixtures, scenario_planner=self.planner)
        plans = []
        scene_state=self.discovery_state.setdefault("scene",{})
        tried_fixtures=scene_state.setdefault("tried_fixtures",[])
        if fixture.sha256 not in tried_fixtures:
            tried_fixtures.append(fixture.sha256)
        for observation in report["observations"]:
            value = observation["result"]
            if value["status"] in {"native_invalid", "missing_parameters"}:
                native = NativeObservation.from_validation(value,sdk_fingerprint=self.catalog.sdk_fingerprint,
                    fixture_sha256=fixture.sha256,provenance=Provenance("current_native_response",
                    str(directory/(observation["request_id"]+"-completed.json"))))
                plan = scenes.plan(value["command_name"],fixture,observations=[native],
                    available_capabilities=[c.command_name for _,c in self.store.contracts()],
                    advanced_days=scene_state.get("advanced_days",0),
                    advanced_steps=scene_state.get("advanced_steps",0),tried_fixtures=tried_fixtures)
                plans.append(plan.to_dict())
        if not report["selected"]:
            # Exhausting this shard's current inputs is a reason to inspect a
            # new proven scene, not to rerun the same 351 entries.
            for name,entry in self.frontier.state["types"].items():
                last=entry.get("last_result",{})
                if last.get("status") not in {"native_invalid","missing_parameters"}:
                    continue
                plan=scenes.plan(name,fixture,available_capabilities=[c.command_name for _,c in self.store.contracts()],
                    advanced_days=scene_state.get("advanced_days",0),advanced_steps=scene_state.get("advanced_steps",0),
                    tried_fixtures=tried_fixtures)
                plans.append(plan.to_dict())
        if not report["selected"] or not any(o["result"].get("native_is_valid") is True for o in report["observations"]):
            choice=next((a for plan in plans for a in plan["alternatives"]
                         if a["kind"] in {"load","advance"}),None)
            if choice:
                self.next_scene=(choice["kind"],choice["fixture_path"] if choice["kind"]=="load" else choice["days"])
        write_new(directory/"scene-plans.json",plans)
        capture_directory = directory/"natural-candidates"
        capture_directory.mkdir(mode=0o700)
        self.discover_generic(operator,capture_directory,include_sdk=False)

    def discover_generic(self, operator, directory, *, include_sdk=True, excluded_commands=()):
        from phase2_capture_candidates import SourceCursor, decode_candidate, sdk_candidates, select_validation_batch
        world = self.provider.world
        definitions = {}
        def definition_key(kind, pointer):
            if kind not in definitions:
                definitions[kind] = {p:k for k,p in world.definitions(kind).items()}
            if pointer not in definitions[kind]:
                raise ValueError("Captured definition is not in the current native database")
            return definitions[kind][pointer]
        # An isolated native incident must exclude every acquisition route,
        # including natural samples, without granting a capability contract.
        excluded_commands = set(excluded_commands) | set(getattr(self,'native_incidents',{}))
        covered={c.command_name for _,c in self.store.contracts()} | set(excluded_commands)
        rows, position, gaps = [], self.discovery_state['sdk_position'], {}
        learning = self.store.relation_schema() is not None
        natural_observations = []
        if include_sdk:
            from iag.stellaris.execution.native_candidates import NativeCandidateService
            actors = self.provider.submission_actor_domain(operator)
            actor_position = self.discovery_state.get('sdk_actor_position',0)
            if actors:
                actor = actors[actor_position % len(actors)]
                previous = position
                rows, position, gaps = sdk_candidates(self.sdk,world,self.context,start=position,limit=16,exclude=covered,
                    actor_country_id=actor,candidate_service=NativeCandidateService(self.store.recipe),
                    snapshot_provider=lambda name,actor:self.provider.candidate_snapshot(name,actor,operator,operator.status()),
                    search_state=self.discovery_state.setdefault('sdk_candidate_positions',{}))
                if position <= previous:
                    self.discovery_state['sdk_actor_position'] = (actor_position+1) % len(actors)
        self.discovery_state["sdk_position"] = position
        cursor = SourceCursor(); cursor.offsets = self.discovery_state["source_offsets"]
        def observe(event):
            if event.get("world_identity") != self.context["world_identity"]:
                return
            try:
                row = decode_candidate(self.sdk,event,definition_key,sdk_fingerprint=self.catalog.sdk_fingerprint)
                natural_observations.append(row)
                if len(rows) < 48 and row['command'] not in excluded_commands and (
                        row['command'] not in covered or learning):
                    rows.append(row)
            except (KeyError,ValueError,OSError):
                pass
        cursor.poll([self.log,*self.log.parent.glob(self.log.name+".*.ready")],observe,budget=2*1024**2)
        write_new(directory/'natural-relation-observations.json',{'observations':natural_observations,
            'registered_types_excluded_from_recipe_learning':False,'inference_enabled':learning})
        self.discovery_state["source_offsets"] = cursor.offsets
        selected,_ = select_validation_batch(rows,limit=8)
        outcomes = []
        actor_registration_cache = {}
        for row in selected:
            try:
                registration = self.registration_context(operator,row,actor=self.context['country_id'],
                    cache=actor_registration_cache)
                candidate = register_candidate(self.store,self.sdk,row,**registration)
            except (ValueError,KeyError) as error:
                outcomes.append({"command":row["command"],"status":"construction_gap","reason":str(error)})
                continue
            if (candidate.validation or candidate.effect_evidence) and not learning:
                continue
            previous = self.discovery_state["attempts"].get(candidate.candidate_id)
            if previous is not None and self.context["game_date"]-previous < 180*24:
                continue
            self.discovery_state["attempts"][candidate.candidate_id] = self.context["game_date"]
            request_id="headless-discovery-"+uuid.uuid4().hex
            write_new(directory/(request_id+"-started.json"),row)
            result=self.client.validate_constraint_candidate(request_id=request_id,
                command_name=row["command"],catalog=operator.catalog,
                expected_world=self.context["world_identity"],expected_date=self.context["game_date"],
                candidate_identity=candidate.candidate_id,bindings=candidate.bindings,
                country_id=candidate.actor_country_id)
            write_new(directory/(request_id+"-completed.json"),result.model_dump(mode="json"))
            outcomes.append({"command":row["command"],"status":result.status,"reason":result.reason})
            if result.status == "call_exception":
                self.provider.native_suspended=True
                raise RuntimeError("Native discovery raised; isolate this engine")
            if result.native_is_valid is True:
                try:
                    register_candidate(self.store,self.sdk,row,result,**registration)
                except ValueError as error:
                    outcomes.append({"command":row["command"],"status":"evidence_gap","reason":str(error)})
                if learning:
                    outcomes.append({'command':row['command'],'relation_learning':self.learn_validated_recipe(
                        candidate,result,operator,directory/(request_id+'-completed.json'))})
        write_new(directory/"discovery.json",{"outcomes":outcomes,"planner_gaps":gaps,
            "excluded_native_incident_commands":sorted(excluded_commands)})

    def registration_context(self, operator, row, *, actor, cache=None):
        """All acquisition routes use the same qualified current actor graph.

        Cache only within the caller's read-only batch and invalidate it on a
        native Post, date, identity, schema or capture change. No actor ID is
        inferred from the graph's traversal root.
        """
        options = {'world':self.provider.world,'actor_binding':self.provider.actor_binding(),
                   'actor_types':self.provider.actor_types()}
        if row.get('construction_source')=='native_typed_constructor':
            return options
        fields = row['bindings']
        countries = [b for b in fields if b['storage_kind']=='ref' and b['reference_type']=='CCountry']
        recipe = self.store.recipe(row['command'])
        needed = (len(countries)>1 or any(b.get('reference_type') in {'CFleet','CShip'}
            for b in fields if b['storage_kind'] in {'ref','reference_array'})
            or recipe is not None and any(f.native_type=='CCountry' and f.role in {'actor','external_target'}
                                         for f in recipe.fields))
        if not needed or self.store.relation_schema() is None:
            return options
        frame = operator.status()
        revision = self.provider._capture_revision()
        schema = self.store.relation_schema()
        scope = (self.provider._frozen_frame(frame),revision,schema.sha256,actor)
        cache = {} if cache is None else cache
        if scope not in cache:
            snapshot = self.provider.day_candidate_snapshot(actor,operator,frame,(),
                role_types={'CFleet','CShip'})
            after = operator.status()
            if (self.provider._frozen_frame(after)!=scope[0]
                    or self.provider._capture_revision()!=revision):
                raise ValueError('actor_unresolved:actor_graph_frame_changed')
            cache.clear()
            cache[scope] = snapshot
        from iag.stellaris.execution.native_runtime import NativeProbeBinding
        options['actor_snapshot'] = self.provider.binding_actor_snapshot(
            tuple(NativeProbeBinding.model_validate_json(json.dumps(b)) for b in fields),cache[scope],operator,frame,
            recipe=recipe,cache=cache.setdefault('binding_roots',{}))
        return options

    def learn_validated_recipe(self, candidate, validation, operator, evidence, *, snapshot=None, frame=None):
        """All acquisition routes retain native-positive relation observations.

        Learning is not admission and cannot erase native validity when the
        current graph lacks a path. Native transport faults still propagate.
        """
        if validation.native_is_valid is not True:
            raise ValueError('Only current native-positive observations can teach a recipe')
        if self.store.relation_schema() is None:
            return {'status':'recipe_missing','reason':'relation_schema_missing'}
        try:
            cache = getattr(self,'watch_cache',None) if operator is getattr(self,'watch_operator',None) else None
            options = {} if snapshot is None else {'snapshot':snapshot,'frame':frame}
            result = self.provider.learn_candidate_recipe(candidate,validation,operator,evidence,cache=cache,**options)
        except (ValueError,KeyError,OSError) as error:
            result = {'status':'recipe_unresolved','reason':str(error)}
        evidence = Path(evidence)
        write_new(evidence.with_name(evidence.name.replace('-completed.json','-relation-learning.json')),
            {'candidate_id':candidate.candidate_id,'command':candidate.command_name,
             'validation_evidence':str(evidence),'relation_learning':result})
        return result

    def checkpoint_discovery(self):
        write_new(self.output/"discovery-checkpoint.json", {
            "process_id": self.context["pid"], "world_identity": self.context["world_identity"],
            "instance_id": self.context["instance_id"], "sdk_fingerprint": self.catalog.sdk_fingerprint,
            "discovery": self.discovery_state})
        exported = {"available": False, "reason": "catalog_frontier_not_used"}
        if self.frontier is not None:
            if self.frontier.state["suspended"] or self.provider.native_suspended or self.store.pending():
                exported["reason"] = "native_work_suspended_or_effect_pending"
            else:
                history = self.frontier.search_history()
                if len(json.dumps(history, indent=2).encode()) + 1 > 16 * 1024**2:
                    exported["reason"] = "search_history_exceeds_bounded_input_size"
                else:
                    path = self.output/"frontier-search-history.json"
                    write_new(path, history)
                    exported = {"available": True, "path": str(path), "search_only": True}
        return exported

    def watch_static_result(self, watch):
        incident = getattr(self,'native_incidents',{}).get(watch['command_name'])
        if incident is not None:
            return {'assessment':dict(status='resolver_gap',reason='native_incident_requires_review',
                native_is_valid_calls=0,native_incident=incident,retry=False,not_a_gameplay_illegality_result=True)}
        if watch.get('operation_domain') in {'session', 'script'}:
            return {'assessment': {'status': 'not_gameplay', 'reason': 'architect_frozen_non_gameplay_scope',
                'native_is_valid_calls': 0, 'operation_domain': watch['operation_domain'], 'static_plan_reused': True}}
        row = self.watch_frontier.rows[watch["command_name"]]
        if (watch["command_name"] not in {START, CANCEL, BUILD}
                and not row["routes"]["constraint_plan"]["available"]):
            return {"assessment":{"status":"construction_gap",
                "reason":row["routes"]["constraint_plan"]["gap"], "gaps":row["gaps"],
                "native_is_valid_calls":0, "static_plan_reused":True}}
        return None

    def resolve_watch(self, watch, directory, tick):
        static = self.watch_static_result(watch)
        if static is not None:
            return static
        before = dict(self.provider.world.query_metrics)
        start = time.perf_counter()
        from script_candidates.constraints import World
        # Natural AI dispatch can also change a paused world. File growth or
        # rotation conservatively expires the shared dependency-read epoch;
        # no parsing or native hook is needed on this observation path.
        try:
            capture = Path(self.context["command_log"]).stat()
            capture_revision = capture.st_ino,capture.st_size,capture.st_mtime_ns
        except FileNotFoundError:
            capture_revision = None
        epoch = (self.context['pid'],self.context['start_ticks'],self.context['instance_id'],
                 self.context['sdk_fingerprint'],self.context["world_identity"],
                 self.context["game_date"],self.watch_revision,capture_revision)
        if capture_revision is None or getattr(self,'watch_cache_epoch',None) != epoch:
            self.watch_cache.clear()
            self.watch_facts = World()
            self.watch_cache_epoch = epoch
        with self.provider.world.discovery_window(epoch):
            result = self._resolve_watch(watch, directory, tick)
        if capture_revision is None:
            result["execute"] = False
            result["assessment"]["effect_gap"] = "capture_temporarily_unavailable_no_post"
        result["assessment"]["read_only_queries"] = {
            k:v-before[k] for k,v in self.provider.world.query_metrics.items()}
        result["assessment"]["resolve_seconds"] = time.perf_counter()-start
        return result

    def _resolve_watch(self, watch, directory, tick):
        planned = self.plan_watch(watch,directory,tick)
        results, measurements = self.validate_across_types(planned.requests,evidence_directory=directory) if planned.requests else ((),[])
        return self.complete_watch(planned,results,measurements)

    def plan_watch(self, watch, directory, tick, *, inputs=None):
        """Suspend the existing resolver at its validation boundary, before any Post.

        A day supplies all Runtime inputs up front. Keeping one continuation
        retains identical per-result admission and intent semantics in both the
        single-watch adapter and the cross-type read phase.
        """
        continuation = self._watch_evaluation(watch,directory,tick,inputs=inputs)
        try:
            requests = next(continuation)
        except StopIteration as done:
            return PlannedWatch(watch['command_name'],None,completed=done.value)
        return PlannedWatch(watch['command_name'],continuation,requests=requests)

    def complete_watch(self, planned, results, measurements=()):
        if planned.continuation is None:
            if results:
                raise ValueError('Completed Watch cannot consume validation results')
            return planned.completed
        if len(results) != len(planned.requests):
            raise ValueError('Watch completion does not cover its exact prepared requests')
        try:
            planned.continuation.send(results)
        except StopIteration as done:
            result = done.value
        else:
            raise RuntimeError('Watch resolver crossed more than one validation boundary')
        finally:
            planned.continuation.close()
        ids = {row['request_id'] for row in planned.requests}
        allocation = sum(row['wall_seconds']*len(ids.intersection(row.get('logical_request_ids',row['request_ids'])))/len(row['request_ids'])
                         for row in measurements)
        result['assessment'].setdefault('stage_seconds',{}).setdefault('native_validation_and_evidence',0)
        result['assessment']['stage_seconds']['native_validation_and_evidence'] += allocation
        result['assessment']['validation_batch_accounting'] = {
            'attributed_wall_seconds':allocation,'policy':'batch_wall_proportional_to_member_count',
            'batches':[row for row in measurements if ids.intersection(row.get('logical_request_ids',row['request_ids']))]}
        return result

    def validate_across_types(self, requests, *, evidence_directory=None):
        """Deterministic mixed-type batches on the existing serialized Runtime lane."""
        if not requests:
            return (),[]
        pipeline = getattr(self.catalog,'request_pipeline_limit',1)
        limit = (getattr(self.catalog,'semantic_validation_batch_limit',0) or min(8,pipeline)) if pipeline > 1 else 1
        if not 1 <= limit <= 64 or len({r['request_id'] for r in requests}) != len(requests):
            raise ValueError('Invalid cross-type validation batch bounds or IDs')
        answers, metrics = [],[]

        def budget_cancelled(row, result):
            if (not isinstance(result,NativeValidationNotStarted) or not result.request_sent
                    or str(result) != 'semantic_batch_budget_not_started'):
                return False
            proof = result.evidence
            return (isinstance(proof,dict) and proof.get('request_id') == row['request_id']
                and proof.get('world_identity') == row.get('expected_world')
                and proof.get('game_date') == row.get('expected_date')
                and proof.get('frame_stable') is True
                and all(type(proof.get(k)) is int and proof[k] > 0 for k in ('generation','idle_sequence'))
                and bool(proof.get('response_hex')))

        def validate(chunk, logical_ids):
            if self.provider.native_suspended is True:
                return tuple(NativeValidationNotStarted('not_started_after_uncertain_validation') for _ in chunk)
            timing = WatchStageTimings(self.client)
            start = timing.start()
            try:
                if getattr(self.catalog,'request_pipeline_limit',1) > 1:
                    current = self.client.validate_constraint_candidates(catalog=self.catalog,requests=chunk)
                else:
                    current = (self.client.validate_constraint_candidate(catalog=self.catalog,**chunk[0]),)
                if len(current) != len(chunk):
                    raise RuntimeError('Native validation response count changed')
            except Exception as error:
                current = (error,)*len(chunk)
            timing.finish('validation',start)
            metrics.append(dict(timing.details['validation'],request_ids=[r['request_id'] for r in chunk],
                logical_request_ids=list(logical_ids),
                commands=[r['command_name'] for r in chunk]))
            if any(not isinstance(result,NativeValidationNotStarted) and
                   (isinstance(result,Exception) or result.status == 'call_exception') for result in current):
                self.provider.native_suspended = True
            histories = [[(row['request_id'],result)] for row,result in zip(chunk,current,strict=True)]
            deferred = [i for i,(row,result) in enumerate(zip(chunk,current,strict=True)) if budget_cancelled(row,result)]
            metrics[-1]['authenticated_budget_cancellations'] = len(deferred)
            metrics[-1]['all_completed'] = all(not isinstance(result,Exception) and result.status!='call_exception'
                                             for result in current)
            # Halving bounds rescheduling to log2(batch size) attempts. The Runtime
            # already parsed the rejection and authenticated each wire response.
            # Unknown results, isolation and single-member exhaustion never retry.
            if (deferred and len(chunk) > 1 and self.provider.native_suspended is not True
                    and evidence_directory is not None):
                smaller = max(1,len(chunk)//2)
                for offset in range(0,len(deferred),smaller):
                    indices = deferred[offset:offset+smaller]
                    if self.provider.native_suspended is True:
                        break
                    retried = tuple(dict(chunk[i],request_id='watch-valid-'+uuid.uuid4().hex) for i in indices)
                    for i,row in zip(indices,retried,strict=True):
                        directory=Path(evidence_directory)/row['command_name']
                        previous=chunk[i]['request_id']
                        original_start=json.loads((directory/(previous+'-started.json')).read_text())
                        result=current[i]
                        write_new(directory/(previous+'-completed.json'),{'status':'not_started',
                            'reason':str(result),'native_is_valid':None,'native_request_sent':result.request_sent,
                            'native_non_execution_evidence':result.evidence})
                        write_new(directory/(row['request_id']+'-started.json'),dict(original_start,
                            logical_request_id=logical_ids[i],deferred_from=previous,
                            reason='prior_semantic_budget_cancellation_proved_not_started'))
                    results = validate(retried,tuple(logical_ids[i] for i in indices))
                    for i,row,result in zip(indices,retried,results,strict=True):
                        histories[i].extend(result.attempts if isinstance(result,WatchValidationAttempts)
                                            else ((row['request_id'],result),))
            return tuple(WatchValidationAttempts(tuple(history)) if len(history)>1 else history[0][1]
                         for history in histories)

        offset, width, clean_batches = 0, limit, 0
        while offset < len(requests):
            chunk = tuple(requests[offset:offset+width])
            first = len(metrics)
            answers.extend(validate(chunk,tuple(r['request_id'] for r in chunk)))
            observed = metrics[first:]
            if any(row['authenticated_budget_cancellations'] for row in observed):
                width, clean_batches = max(1,width//2), 0
            elif observed and all(row['all_completed'] for row in observed) and len(chunk)==width:
                clean_batches += 1
                if clean_batches == 2:
                    width, clean_batches = min(limit,width+max(1,width//4)), 0
            else:
                clean_batches = 0
            if observed:
                metrics[first]['next_batch_width'] = width
            offset += len(chunk)
        return tuple(answers),metrics

    @staticmethod
    def verify_validation_attempts(directory, request, validation):
        if not isinstance(validation,WatchValidationAttempts):
            return request,validation
        original = request
        for index,(attempt_id,answer) in enumerate(validation.attempts):
            if index:
                start=json.loads((directory/(attempt_id+'-started.json')).read_text())
                if (start.get('logical_request_id')!=original or start.get('deferred_from')!=validation.attempts[index-1][0]):
                    raise RuntimeError('Validation deferral journal identity changed')
            if index < len(validation.attempts)-1:
                done=json.loads((directory/(attempt_id+'-completed.json')).read_text())
                if done.get('status')!='not_started' or done.get('native_non_execution_evidence')!=answer.evidence:
                    raise RuntimeError('Validation deferral cancellation evidence changed')
        return validation.attempts[-1]

    def _watch_evaluation(self, watch, directory, tick, *, inputs=None):
        """Current invocation sources; never old manifest example arguments."""
        from headless_frontier import bindings_fingerprint, plan_constraints
        from script_candidates.planner import Candidate
        from script_candidates.pipeline import native_bindings

        name = watch["command_name"]
        row = self.watch_frontier.rows[name]
        assessment = {"status":"resolver_gap", "reason":"current_parameter_source_not_recovered"}
        directory = directory/name
        directory.mkdir(mode=0o700)
        candidate = None
        candidate_before = None
        calls = 0
        cursor = self.watch_search.setdefault(name, {"search_offset":0,"domain_offset":0,"provider_offset":0})
        timings = WatchStageTimings(getattr(self, 'client', None))
        stage_seconds = timings.seconds
        if name in {START, CANCEL, BUILD} and row["routes"]["native_domain"]["available"]:
            started = timings.start()
            page = inputs['native_page'] if inputs is not None else self.domain_provider.command_candidate_page(command=name, country_id=self.args.country,
                offset=cursor['provider_offset'], budget=min(4, self.args.candidates),
                limit=min(4, self.args.candidates), output=directory/'native-domain')
            timings.finish('native_provider_and_candidate_service', started)
            write_new(directory/'current-provider-page.json', {
                key:[c.model_dump(mode='json') for c in value] if key == 'candidates' else value
                for key,value in page.items()})
            calls = page['evaluated']
            cursor['provider_count'] = max(1, page['candidate_count'] or 1)
            cursor['provider_offset'] = page['next_offset'] if page['next_offset'] is not None else 0
            assessment.update(reason=page.get('service_gap') or 'current_native_provider_domain_incomplete',
                domain_status=page.get('domain_status'), domain_complete=page.get('domain_complete', False),
                rejected=page['rejected'], candidate_sources=page['sources'])
            for current in page['candidates']:
                if self.watch_runner.intent_allowed(current, name) and candidate is None:
                    candidate = current
                assessment.update(status='parameter_resolvable', reason='exact_intent_already_completed_or_pending')
            if (not page['candidates'] and page.get('domain_status') == 'domain_empty'
                    and page.get('domain_complete') is True):
                assessment.update(status='rule_not_satisfied', reason='complete_current_native_provider_domain_empty')
        elif not row["routes"]["constraint_plan"]["available"]:
            assessment = {"status":"construction_gap", "reason":row["routes"]["constraint_plan"]["gap"],
                          "gaps":row["gaps"]}
        else:
            try:
                started = timings.start()
                from iag.stellaris.execution.native_candidates import NativeCandidateService
                recipe = self.store.recipe(name)
                frame = inputs['frame'] if inputs is not None else self.watch_operator.status()
                self.watch_input_frame(frame)
                candidate_snapshot = (inputs['snapshot'] if inputs is not None else
                    self.provider.candidate_snapshot(name,self.args.country,self.watch_operator,frame)
                    if recipe is not None and not recipe.unresolved else None)
                witnesses = {}
                plan = plan_constraints(self.watch_frontier, name,
                    {"actor_country_id":self.args.country, "facts":{"daily_watch":True}}, self.context,
                    world=self.provider.world, candidate_limit=self.args.candidates,
                    caller_text=getattr(self.args,'research_caller_text',None),
                    domain_cache=self.watch_cache, knowledge=self.knowledge, script_world=self.watch_facts,
                    search_state=self.watch_domains.setdefault(name,{}),
                    candidate_service=NativeCandidateService(self.store.recipe),candidate_snapshot=candidate_snapshot,
                    candidate_witnesses=witnesses,
                    research_sources=(lambda:inputs['research_sources']) if inputs is not None else
                        lambda:self.provider.research_parameter_sources(name,self.args.country,
                            self.watch_operator,frame,cache=self.watch_cache))
                timings.finish('parameter_and_rule_planning', started)
                cursor["search_offset"] = plan["next_search_offset"]
                started = timings.start()
                write_new(directory/"current-plan.json", plan)
                timings.finish('plan_evidence_write', started)
                assessment["reason"] = ";".join(plan["blockers"]) or "parameter_relationship_or_current_object_gap"
                assessment["query_gaps"] = plan["query_gaps"]
                # Only the complete current service domain can prove absence.
                # A truncated legacy object scan is not a gameplay prerequisite.
                if (plan.get('domain_status') == 'domain_empty' and plan.get('domain_complete') is True
                        and not plan['query_gaps']):
                    assessment.update(status='rule_not_satisfied',reason='complete_current_domain_empty')
                prepared = []
                for index, value in enumerate(plan["candidates"]):
                    proof = plan["parameter_proofs"].get(str(index))
                    semantic = Candidate.model_validate_json(json.dumps(value))
                    bindings = native_bindings(semantic)
                    constructor = semantic.constructor_transport()
                    proof_matches = bool(proof and proof.get("bindings_sha256") == bindings_fingerprint(bindings)
                        and proof.get('relationships',{}).get('status')=='proven')
                    data = {"command":name, "class":row["class_name"],
                            "bindings":[b.model_dump(mode="json") for b in bindings]}
                    if constructor is not None:
                        data.update(construction_source='native_typed_constructor',
                                    construction_evidence=semantic.construction_evidence)
                    registration = {"world":self.provider.world,"actor_binding":self.provider.actor_binding(),
                                    "actor_types":self.provider.actor_types(),
                                    "actor_snapshot":inputs.get('learning_snapshot') if inputs is not None else candidate_snapshot}
                    from iag.stellaris.execution.native_capabilities import candidate_identity
                    identity = candidate_identity(self.store.context, name, bindings)
                    if constructor is not None:
                        preview = register_candidate(self.store,self.sdk,data,persist=False,**registration)
                        if preview.actor_country_id != self.args.country:
                            raise ValueError('Constructor recipe resolved another invocation actor')
                        identity = preview.candidate_id
                    request = "watch-valid-"+uuid.uuid4().hex
                    write_new(directory/(request+"-started.json"), {"candidate_id":identity,
                        "bindings":data["bindings"],"proof":proof,"parameter_relationships_understood":proof_matches,
                        **({'construction_evidence':semantic.construction_evidence} if constructor is not None else {}),
                        "context":self.context})
                    witness = witnesses.get(index)
                    parameter_proof = (recipe,candidate_snapshot,witness) if witness is not None else None
                    prepared.append((request, identity, data, bindings, constructor, parameter_proof))
                requests = tuple(dict(request_id=request, command_name=name, expected_world=self.context['world_identity'],
                    expected_date=self.context['game_date'], candidate_identity=identity,
                    bindings=bindings, country_id=self.args.country,
                    **({'constructor':constructor} if constructor is not None else {}))
                    for request, identity, data, bindings, constructor, _ in prepared)
                validations = yield requests
                started = timings.start()
                uncertain = []
                registration_gaps, not_started, observations = [], [], []
                resolved_positive = None
                for (request, identity, data, bindings, constructor, parameter_proof), validation in zip(prepared, validations, strict=True):
                    request,validation = self.verify_validation_attempts(directory,request,validation)
                    if isinstance(validation, NativeValidationNotStarted):
                        write_new(directory/(request+'-completed.json'), {'status': 'not_started',
                            'reason': str(validation), 'native_is_valid': None,
                            'native_request_sent': validation.request_sent,
                            'native_non_execution_evidence': validation.evidence})
                        not_started.append({'request_id':request,'candidate_id':identity,'reason':str(validation)})
                        observations.append({'request_id':request,'candidate_id':identity,
                            'status':'not_started','native_is_valid':None})
                        continue
                    calls += 1
                    if isinstance(validation, Exception):
                        self.provider.native_suspended = True
                        write_new(directory/(request+'-uncertain.json'), {
                            'error': type(validation).__name__, 'detail': str(validation), 'submitted': False, 'retry': False})
                        uncertain.append(validation)
                        continue
                    write_new(directory/(request+'-completed.json'), validation.model_dump(mode='json'))
                    observations.append({'request_id':request,'candidate_id':identity,
                        'status':validation.status,'native_is_valid':validation.native_is_valid})
                    if validation.status == 'call_exception':
                        self.provider.native_suspended = True
                        uncertain.append(RuntimeError('Native Watch validation exception'))
                        continue
                    if validation.native_is_valid is True:
                        try:
                            # Learning may use a partial broad graph; admission needs
                            # the same exact role closure as every other acquisition route.
                            registration = self.registration_context(self.watch_operator,data,
                                actor=self.args.country,
                                cache=self.watch_cache.setdefault('actor_registration',{}))
                            current = register_candidate(self.store,self.sdk,data,persist=False,**registration)
                            if current.actor_country_id != self.args.country:
                                raise ValueError("Resolved actor differs from this invocation Country")
                            registered = register_candidate(self.store,self.sdk,data,validation,**registration)
                            assessment['relation_learning'] = ({'status':'recipe_unresolved','reason':'day_graph_unavailable'}
                                if inputs is not None and inputs.get('learning_snapshot') is None else
                                self.learn_validated_recipe(registered,validation,
                                self.watch_operator,directory/(request+'-completed.json'),
                                **({'snapshot':inputs['learning_snapshot'],'frame':frame}
                                   if inputs is not None else {})))
                            # Learning may append a recipe version, but authority
                            # still uses this tuple's original frozen witness.
                            before = ownership_and_snapshot(self.provider.world,registered,
                                **({'parameter_witness':parameter_proof} if parameter_proof is not None else {}))
                            if self.watch_runner.intent_allowed(registered, name) and not effect_already_satisfied(registered,before):
                                if candidate is None or candidate.phase.value == 'candidate_generated':
                                    candidate = registered
                                    candidate_before = before
                            else:
                                resolved_positive = {'status':'parameter_resolvable',
                                    'reason':'exact_intent_completed_pending_or_effect_present','native_is_valid':True}
                        except (ValueError, KeyError, OSError) as error:
                            # Native validity is retained independently of an
                            # unresolved actor or production invocation policy.
                            gap = {'status':'resolver_gap','reason':str(error),'native_is_valid':True}
                            registration_gaps.append(dict(gap,request_id=request,candidate_id=identity))
                            write_new(directory/(request+'-registration-gap.json'),gap)
                    elif candidate is None:
                        assessment = {'status':'rule_not_satisfied' if plan.get('domain_complete') is True
                            and not plan.get('search_truncated') else 'parameter_resolvable',
                            'reason':validation.reason,'domain_status':plan.get('domain_status'),
                            'domain_complete':plan.get('domain_complete',False)}
                timings.finish('native_validation_and_evidence', started)
                if uncertain:
                    raise RuntimeError('Native Watch completion uncertain; isolate engine') from uncertain[0]
                # A later illegal tuple cannot erase an earlier legal tuple's
                # unresolved admission or turn an unstarted check into gameplay evidence.
                if candidate is None:
                    if registration_gaps:
                        assessment.update(status='resolver_gap',reason=registration_gaps[0]['reason'],native_is_valid=True)
                    elif not_started:
                        assessment.update(status='resolver_gap',reason=not_started[0]['reason'])
                    elif resolved_positive is not None:
                        assessment.update(resolved_positive)
                assessment['validation_observations'] = observations
                if registration_gaps:
                    assessment['registration_gaps'] = registration_gaps
                if not_started:
                    assessment['not_started_requests'] = not_started
            except (ValueError, KeyError, OSError) as error:
                assessment = {"status":"resolver_gap", "reason":str(error)}
        assessment["native_is_valid_calls"] = calls
        assessment["stage_seconds"] = stage_seconds
        assessment['stage_timing'] = timings.details
        if candidate is None:
            return {"assessment":assessment}
        if candidate.phase.value == "candidate_generated":
            return {"assessment":assessment, "candidate":candidate, "execute":False}
        assessment.pop("effect_gap",None)
        assessment.update(status="native_valid", reason="current_tuple_native_valid")
        technology = candidate.target.get("technology_id") if candidate.construction_source == "native_domain" else None
        if technology and technology in getattr(self,"area_evidence",{}):
            assessment["research_area_sources"] = self.area_evidence[technology]
        ready = True
        if candidate.construction_source != "native_domain" and not has_effect_query(candidate):
            assessment["effect_gap"] = "current_postcondition_query_not_recovered"
        if candidate.construction_source != "native_domain":
            gap = self.provider.submission_gap(candidate)
            if gap:
                assessment.update(status="resolver_gap",reason=gap)
                ready = False
            elif ready:
                if effect_already_satisfied(candidate,candidate_before):
                    ready = False
                    assessment.update(status="rule_not_satisfied",reason="requested_state_already_present")
        return {"assessment":assessment,"candidate":candidate,"execute":ready,
                "request_id":"watch-"+uuid.uuid4().hex}

    def resolve_watch_day(self, watches, directory, tick):
        """Read/plan/validate all types, verify the frame, then release decisions.

        Only the caller's subsequent mutation phase may Post. A failed frame
        consumes no cursor or intent; its raw native observations stay intact.
        """
        from script_candidates.constraints import World
        from iag.stellaris.execution.native_sdk import recovered_command_metadata
        self.provider.prepare_relation_policy(self.watch_operator.catalog)
        original_search, original_domains = copy.deepcopy(self.watch_search), copy.deepcopy(self.watch_domains)
        for attempt in range(2):
            current = directory/f'read-phase-{attempt}'
            current.mkdir(mode=0o700)
            timing = WatchStageTimings(self.client)
            marker = timing.start()
            frame = self.watch_operator.status()
            if not self.watch_operator.owns_frozen_fixture(frame):
                raise RuntimeError('Read phase lost the authorized frozen world')
            self.watch_input_frame(frame)
            revision = self.provider._capture_revision()
            self.context['game_date'] = frame['game_date']
            timing.finish('frame_before',marker)
            write_new(current/'frame-before.json',{'frame':frame,'capture_revision':revision})
            epoch = (self.context['pid'],self.context['start_ticks'],self.context['instance_id'],
                self.context['sdk_fingerprint'],self.context['world_identity'],frame['game_date'],
                self.watch_revision,revision)
            if getattr(self,'watch_cache_epoch',None) != epoch:
                self.watch_cache.clear()
                self.watch_facts = World()
                self.watch_cache_epoch = epoch
            static = {w['command_name']:self.watch_static_result(w) for w in watches}
            inputs, recipes, inference_types = {},[],set()
            read_metrics = dict(self.provider.world.query_metrics)
            with self.watch_operator.frozen_read_window(frame), self.provider.world.discovery_window(epoch):
                marker = timing.start()
                for watch in watches:
                    name = watch['command_name']
                    if static[name] is not None:
                        continue
                    metadata = recovered_command_metadata(self.sdk,name)
                    inference_types.update(f['ref'] for f in metadata.get('population_fields',metadata['fields'])
                        if f['kind'] in {'ref','reference_array'} and f.get('ref'))
                    inputs[name] = {'frame':frame,'snapshot':None,'research_sources':None,'learning_snapshot':None}
                    row = self.watch_frontier.rows[name]
                    recipe = self.store.recipe(name)
                    if recipe is not None and not recipe.unresolved:
                        recipes.append(recipe)
                    try:
                        if name in {START,CANCEL,BUILD} and row['routes']['native_domain']['available']:
                            cursor = self.watch_search.setdefault(name,dict(search_offset=0,domain_offset=0,provider_offset=0))
                            inputs[name]['native_page'] = self.domain_provider.command_candidate_page(
                                command=name,country_id=self.args.country,offset=cursor['provider_offset'],
                                budget=min(4,self.args.candidates),limit=min(4,self.args.candidates),
                                output=current/('native-input-'+name))
                        elif recipe is None or recipe.unresolved:
                            inputs[name]['research_sources'] = self.provider.research_parameter_sources(
                                name,self.args.country,self.watch_operator,frame,cache=self.watch_cache,recheck_frame=False)
                    except (ValueError,KeyError,OSError) as error:
                        static[name] = {'assessment':dict(status='resolver_gap',reason=str(error),native_is_valid_calls=0)}
                timing.finish('native_input_collection',marker)
                marker = timing.start()
                groups = watch_graph_recipe_groups(recipes)
                global_names = {r.command for global_scope,rows in groups if global_scope for r in rows}
                for index,(global_scope,scope_recipes) in enumerate(groups):
                    names = {r.command for r in scope_recipes} if global_scope else set(inputs)-global_names
                    try:
                        # Separate exact snapshots, never a union of partial frames.
                        # The common frozen-window check below still gates every decision.
                        day_snapshot = self.provider.day_candidate_snapshot(self.args.country,self.watch_operator,
                            frame,scope_recipes,inference_types=() if global_scope else inference_types)
                        for name in names:
                            if static[name] is not None:
                                continue
                            inputs[name]['learning_snapshot'] = day_snapshot
                            recipe = self.store.recipe(name)
                            if recipe is not None and not recipe.unresolved:
                                inputs[name]['snapshot'] = self.provider.snapshot_for_recipe(day_snapshot,recipe)
                    except (ValueError,KeyError,OSError) as error:
                        write_new(current/f'graph-gap-{index}.json',{'reason':str(error),
                            'commands':sorted(names),'global_scope':global_scope,'not_a_complete_empty_domain':True})
                        for recipe in scope_recipes:
                            if 'native_page' not in inputs[recipe.command]:
                                static[recipe.command] = {'assessment':dict(status='resolver_gap',reason=str(error),native_is_valid_calls=0)}
                timing.finish('day_graph',marker)
                marker = timing.start()
                planned = [PlannedWatch(w['command_name'],None,completed=static[w['command_name']])
                    if static[w['command_name']] is not None else self.plan_watch(w,current,tick,inputs=inputs[w['command_name']])
                    for w in watches]
                timing.finish('parameter_and_rule_planning',marker)
                requests = tuple(request for item in planned for request in item.requests)
                marker = timing.start()
                validations, batches = self.validate_across_types(requests,evidence_directory=current)
                timing.finish('cross_type_native_validation',marker)
                results, failures, offset = [],[],0
                marker = timing.start()
                for item in planned:
                    count = len(item.requests)
                    try:
                        result = self.complete_watch(item,validations[offset:offset+count],batches)
                        result['assessment']['decision_frame'] = {'phase':'pre_mutation','frame':frame,
                                                                 'capture_revision':revision}
                        results.append(result)
                    except RuntimeError as error:
                        failures.append(str(error))
                    offset += count
                timing.finish('native_evidence_and_registration',marker)
                if failures:
                    write_new(current/'native-isolation.json',{'failures':failures,'posts':0,'retry':False})
                    raise RuntimeError('Native Watch completion uncertain; isolate engine')
            marker = timing.start()
            after = self.watch_operator.status()
            after_revision = self.provider._capture_revision()
            stable = (self.provider._frozen_frame(frame) == self.provider._frozen_frame(after)
                      and revision is not None and revision == after_revision
                      and self.watch_operator.owns_frozen_fixture(after))
            timing.finish('frame_after',marker)
            write_new(current/'frame-check.json',{'before':frame,'after':after,'capture_before':revision,
                'capture_after':after_revision,'stable':stable,'posts':0,'attempt':attempt,
                'stage_seconds':timing.seconds,'stage_timing':timing.details,'validation_batches':batches,
                'logical_evaluations':len(results),'prepared_requests':len(requests),
                'read_only_queries':{k:v-read_metrics[k] for k,v in self.provider.world.query_metrics.items()}})
            if stable:
                return results
            self.watch_search, self.watch_domains = copy.deepcopy(original_search),copy.deepcopy(original_domains)
            self.watch_cache.clear()
            self.watch_facts = World()
        raise RuntimeError('Watch read phase changed twice; no Post or Step authorized')

    def watch_input_frame(self, frame):
        """An observed Post expires inputs even before asynchronous Probe output arrives."""
        from script_candidates.constraints import World
        scope = tuple(frame.get(key) for key in (
            'world_identity','instance_id','game_date','post_invocations','paused'))
        if None in scope or getattr(self,'watch_native_input_scope',None) != scope:
            self.watch_cache.clear()
            self.watch_facts = World()
        self.watch_native_input_scope = scope

    def dispatch_watch(self, candidate, request_id):
        if getattr(self.watch_operator,'_frozen_read_scope',None) is not None:
            raise RuntimeError('Watch cannot submit inside its read phase')
        self.claim_execution_actor(candidate.actor_country_id)
        result = dispatch_via_broker(self.broker,self.provider,self.watch_operator,candidate,request_id=request_id)
        history = next((r for r in self.store.request_history() if r["request_id"] == request_id), None)
        receipt = ((history or {}).get("result") or {}).get("evidence",{}).get("execution_receipt",{})
        status = "effect_unverified"
        if history and history["phase"] == "live_verified":
            status = "playable_verified"
        elif history and history["phase"] == "execution_observed":
            status = "submission_verified"
        elif history and history["phase"] == "rejected_before_post":
            status = "rule_not_satisfied"
        self.watch_cache.clear()
        self.provider.world.invalidate_observations()
        self.watch_revision += 1
        from script_candidates.constraints import World
        self.watch_facts = World()
        value = {"request_id":request_id,"status":status,"submitted":receipt.get("submitted") is True,
            "execution_dispatch_observed":receipt.get("execution_dispatch_observed") is True,
            "postcondition_verified":receipt.get("postcondition_verified") is True,
            "broker_result":result.model_dump(mode="json")}
        write_new(self.output/"executions"/(request_id+".json"), value)
        if self.provider.native_suspended or self.domain_provider.native_suspended:
            raise RuntimeError("Broker isolated native work; retain receipt and stop this Watch engine")
        return value

    def watch_request_history(self):
        # A successful scenario prerequisite or ordinary Application request is
        # not this Watch's completed intent. Unknown outcomes from every caller
        # still fence the same operation; all original rows stay in the Store.
        return tuple(row for row in self.store.request_history() if
            row["request_id"].startswith("watch-") or row["phase"] in {
                "execution_pending","accepted_unverified","indeterminate","watch_dispatch_intent"})

    def discover_watch_day(self, before, tick):
        """Reuse bounded acquisition on the Watch's existing frozen engine lane."""
        if not getattr(self.args, "daily_discovery", False):
            return
        directory = self.output/"daily-discovery"/f"day-{tick:06d}"
        write_new(directory/"started.json", {"tick": tick, "before": before})
        self.next_scene = None
        self.discover_catalog(self.watch_operator, directory/"catalog")
        self.discover_generic(self.watch_operator, directory/"natural", include_sdk=False)
        after = self.watch_operator.status()
        for key in ("world_identity", "instance_id", "game_date", "country_id", "paused"):
            if before[key] != after[key]:
                raise RuntimeError("Daily acquisition changed the Watch world/date boundary")
        write_new(directory/"discovery-checkpoint.json", {
            "process_id": self.context["pid"], "world_identity": self.context["world_identity"],
            "instance_id": self.context["instance_id"], "sdk_fingerprint": self.catalog.sdk_fingerprint,
            "discovery": self.discovery_state})
        if self.frontier and not self.frontier.state["suspended"] and not self.store.pending():
            write_new(directory/"frontier-search-history.json", self.frontier.search_history())
        write_new(directory/"completed.json", {"tick": tick, "after": after,
            "scenario_suggestion_applied": False, "new_posts": 0})

    def run_continuous_watch(self):
        """Continue safe Watch segments without restarting the game or replaying Step."""
        from headless_watch import read_watch_history
        root = self.output
        segment = 0
        while not (self.args.stop_root/"STOP").exists():
            self.output = root/f"segment-{segment:06d}"
            self.output.mkdir(mode=0o700)
            self.metrics = Measurements(self.output)
            self.engine.output, self.engine.metrics = self.output, self.metrics
            self.client.measurements = self.metrics
            self.run_playable()
            continuation = self.output/"final-continuation"
            if not continuation.exists():
                # A recovery may have moved the final output; use that exact boundary.
                continuation = self.engine.output/"final-continuation"
            saved = json.loads((continuation/"continuation-save.json").read_text())
            self.args.watch_intent_history = read_watch_history(
                continuation/"intent-history.json", headless.sha256(Path(saved["path"])))
            segment += 1
            self.args.watch_days = getattr(self.args, "segment_days", 30)

    def run_playable(self):
        original_output = self.output
        desired = self.args.watch_days
        first_tick = (getattr(self.args,"watch_intent_history",None) or {}).get("next_tick",0)
        recoveries = []
        for attempt in range(4):
            try:
                result = self._run_playable_once()
                if recoveries:
                    write_new(original_output/"recovery-summary.json", {"recoveries":recoveries,
                        "final_output":str(self.output),"result":result,"unknown_operations_replayed":False})
                return result
            except (TimeoutError, OSError, RuntimeError) as error:
                if isinstance(error, UncertainHeadlessStep):
                    raise
                text = str(error)
                runner = getattr(self,"watch_runner",None)
                checkpoint = getattr(runner,"last_checkpoint",None)
                diagnostics = list(getattr(getattr(self,'client',None),'request_diagnostics',()))
                isolated = bool(getattr(getattr(self,'provider',None),'native_suspended',False)
                    or getattr(getattr(self,'domain_provider',None),'native_suspended',False))
                recoverable = recoverable_watch_read_failure(error) or isolated and bool(diagnostics)
                if not recoverable or not checkpoint or attempt == 3:
                    raise
                from headless_recovery import record_incident, select_boundary, suppress_after_boundary
                confirmed_tick = runner.first_tick+runner.total_days
                saved, history, selected_record = select_boundary(self.output,self.context,checkpoint,
                    confirmed_tick=confirmed_tick)
                path = Path(saved["path"])
                digest = headless.sha256(path)
                if digest != saved["sha256"]:
                    raise RuntimeError("Continuation save changed; automatic recovery refused") from error
                dispatch_intents = [json.loads(p.read_text()) for p in self.output.glob('watches/day-*/*-dispatch-intent.json')]
                history, added = suppress_after_boundary(history,saved,self.store.request_history(),dispatch_intents)
                loss, fences, incident_path = record_incident(self.recovery_root/'incidents',
                    build_id=self.catalog.build_id,sdk_fingerprint=self.catalog.sdk_fingerprint,
                    context=self.context,diagnostics=diagnostics,failure=type(error).__name__+': '+text)
                self.native_incidents.update(fences)
                if not loss['continuation_allowed']:
                    raise RuntimeError('Automatic continuation stopped: '+loss['stop_reason']) from error
                directory = original_output/("recovery-"+str(attempt+1))
                directory.mkdir(mode=0o700)
                write_new(directory/"intent-history.json",history)
                record = {"failure":type(error).__name__+": "+text,"old_context":{k:v for k,v in self.context.items() if k!='token'},
                    "checkpoint":str(checkpoint),"save":saved,"step_or_post_replayed":False,
                    "selected_save_record":str(selected_record),"selected_save_sha256":digest,
                    "old_post_invocations_at_save":saved['post_counter'],"next_tick":confirmed_tick,
                    "confirmed_steps":runner.total_days,"conservatively_fenced_after_checkpoint":added,
                    "native_incident_record":str(incident_path),"native_incidents":self.native_incidents,
                    "old_ledger_receipts_changed":False,"old_world_refs_requests_and_coverage_migrated":False,
                    "restored_boundary":"exact_native_save_after_last_confirmed_step"}
                write_new(directory/"started.json",record)
                self.watch_operator.close()
                if any(d.get('classification') == 'in_native_call' for d in diagnostics):
                    from headless_recovery import sample_owned_stack
                    try:
                        record['stack_sample'] = sample_owned_stack(self.engine.manifest['game'],directory/'native-stack')
                    except (RuntimeError,OSError,TimeoutError) as sample_error:
                        record['stack_sample'] = {'unavailable':str(sample_error),'security_settings_changed':False}
                self.engine.reload(path,continuation_sha256=digest)
                self.output = directory/"validation"
                self.output.mkdir(mode=0o700)
                self.metrics = Measurements(self.output)
                self.engine.output, self.engine.metrics = self.output, self.metrics
                self.log = self.engine.run/"commands.jsonl"
                self.args.watch_intent_history = history
                self.args.watch_days = max(1,desired-(history["next_tick"]-first_tick))
                # The failed world's request offsets and suspension remain in
                # its evidence. A new world gets fresh discovery plus the fence.
                write_new(directory/'old-discovery-state.json',getattr(self,'discovery_state',{}))
                self.frontier = None
                self.discovery_state = {'sdk_position':0,'source_offsets':{},'attempts':{}}
                self.search_history = None
                self.load_rule_knowledge()
                self.bind()
                record["new_context"] = {k:v for k,v in self.context.items() if k!='token'}
                write_new(directory/"completed.json",record)
                write_new(directory/'audit.json',record)
                recoveries.append(record)

    def _run_playable_once(self):
        from headless_frontier import CatalogFrontier
        from headless_watch import DailyCommandWatches, compile_watch_plan
        from script_candidates.constraints import World
        if self.knowledge is None or not getattr(self.args,"launch_game",None):
            raise ValueError("Daily gameplay requires confirmed rule knowledge and an owned isolated launch")
        self.watch_frontier = CatalogFrontier(self.sdk,self.catalog)
        self.watch_cache, self.watch_facts = {}, World()
        self.watch_search = dict((getattr(self.args,"watch_intent_history",None) or {}).get("search_cursors",{}))
        self.watch_domains = {}
        self.watch_revision = 0
        self.watch_date = None
        self.watch_operator = HeadlessDayOperator(self,self.output/"watch-control")
        def state():
            value = self.watch_operator.status()
            if not self.watch_operator.owns_frozen_fixture(value):
                raise RuntimeError("Dedicated Headless frozen-fixture ownership no longer matches")
            self.context["game_date"] = value["game_date"]
            self.watch_last_state = value
            if self.watch_date != value["game_date"]:
                self.watch_cache.clear()
                self.watch_facts = World()
                self.watch_date = value["game_date"]
            return value
        def advance():
            # One driver call, exactly one day, no implicit UI ticks or coarse steps.
            result = self.engine.advance(1,persist=False)
            return result
        def checkpoint(*, phase, tick, step=None):
            if phase == 'after_submissions_before_step' and hasattr(self, 'gap_ledger'):
                assessed = self.output/"watches"/f"day-{self.watch_tick:06d}"/"evaluated.json"
                self.ingest_gap_observation(assessed)
                self.gap_ledger.refresh(contracts=self.store.contracts())
            previous = self.watch_last_state
            path = self.engine.snapshot('watch-'+phase)
            # Step has completed and its journal is durable before this save.
            # The serialized controller has issued no Runtime Post since the
            # last status. Human AI uses the game Session, not this grant counter.
            # A lost following status must not discard the confirmed-day save.
            return {"path":str(path), "sha256":headless.sha256(path),
                    "source_date":previous['game_date'] if step is None else None,
                    "native_save_metadata":load_save_metadata(path),
                    "phase":phase,"logical_tick":tick,"recorded_ns":time.time_ns(),
                    "post_counter":previous['post_invocations'],"confirmed_step":step,
                    "post_counter_basis":"last_status_no_runtime_posts_during_serialized_step_and_save",
                    "session_identity":{k:self.context[k] for k in ('pid','start_ticks','world_identity','instance_id')},
                    "observed_request_ids":[r["request_id"] for r in self.store.request_history()]}
        def begin_day(before, tick):
            self.watch_tick = tick
            self.watch_metrics_before = dict(self.provider.world.query_metrics)
            self.discover_watch_day(before, tick)
        def metrics():
            return {k:v-self.watch_metrics_before[k] for k,v in self.provider.world.query_metrics.items()}
        runner = DailyCommandWatches(self.output/"watches",self.context,
            compile_plan=lambda:compile_watch_plan(self.watch_frontier,self.knowledge,self.store.contracts(),
                                                  actor_country_id=self.args.country),
            state=state,resolve=self.resolve_watch,dispatch=self.dispatch_watch,advance=advance,
            request_history=self.watch_request_history,
            intent_history=getattr(self.args,"watch_intent_history",None),
            checkpoint=checkpoint,
            begin_day=begin_day, metrics=metrics, search_cursors=lambda:self.watch_search,
            resolve_day=self.resolve_watch_day,
            stopped=lambda:(self.args.stop_root/"STOP").exists())
        self.watch_runner = runner
        try:
            result = runner.run(self.args.watch_days)
            final = self.engine.snapshot("playable-final")
            continuation = self.output/"final-continuation"
            continuation.mkdir(mode=0o700)
            next_tick = runner.total_days+runner.first_tick
            runner.persist_intents(runner._plan(next_tick),next_tick,continuation,
                {"path":str(final),"sha256":headless.sha256(final),
                 "source_date":self.context["game_date"],"phase":"after_confirmed_final_step",
                 "observed_request_ids":[r["request_id"] for r in self.store.request_history()]})
            write_new(self.output/"summary.json", {"mode":"playable","watch_result":result,
                "final_save":str(final),"statistics_current_state":self.store.statistics(),
                "timings":self.metrics.rows,"resources_after":self.engine.resources()})
            return result
        finally:
            self.watch_operator.close()

    def run(self):
        if getattr(self.args,"mode","discover") == "playable":
            if getattr(self.args, "continuous", False):
                return self.run_continuous_watch()
            return self.run_playable()
        # A missing cancellation candidate triggers a legitimate prerequisite.
        selected = set(self.args.commands) & set(self.catalog.native_candidate_commands)
        if getattr(self.args, "catalog_rounds", 0):
            selected = set()  # Known provider proofs are not the full-catalog search.
        write_new(self.output/"discovery.json", {"sdk_command_types":len(self.catalog.commands),
            "native_provider_commands":list(self.catalog.native_candidate_commands),
            "selected_commands":sorted(selected),
            "unsupported_provider_commands": sorted(set(self.catalog.native_candidate_commands)-{START,CANCEL,BUILD}),
            "sdk_fingerprint":self.catalog.sdk_fingerprint})
        if CANCEL in selected:
            cancel = self.valid(CANCEL)
            if cancel is None and ScenarioPlanner.prerequisite(CANCEL,self.gaps[-1]["reason"]):
                start = self.valid(START)
                if start and self.dispatch(start,prerequisite=True): cancel = self.valid(CANCEL)
            if cancel: self.dispatch(cancel)
        # Reuse the same date and engine for other independent technology keys.
        baseline = self.probe(START)
        for index in range(1 if CANCEL in selected else 0,
                           min(baseline.candidate_count,self.args.candidates) if START in selected else 0):
            if self.store.pending(): break
            start = self.valid(START,index)
            if start and self.dispatch(start):
                for ci in range(3):
                    cancel = self.valid(CANCEL,ci)
                    if cancel and cancel.candidate_identity == start.candidate_identity:
                        self.dispatch(cancel); break
        self.engine.snapshot("research-cycle-complete")
        # Building parameters are sought in the loaded state before paying to
        # advance or select another native save. Known gaps remain explicit.
        while BUILD in selected and not self.store.pending():
            building = None
            for index in range(min(16,self.args.candidates)):
                building = self.valid(BUILD,index)
                if building: break
                if self.gaps[-1]["reason"] in {"candidate_index_exhausted","no_owned_colony_with_bounded_zone_lists"}: break
            if building:
                self.dispatch(building); break
            scenario = self.planner.next_scenario()
            if scenario is None: break
            kind,value = scenario
            if kind == "advance":
                self.engine.advance(value)
                sample=self.probe(START); self.context["game_date"]=sample.game_date_before
                self.configure_store()
            else:
                self.engine.reload(value); self.log=self.engine.run/"commands.jsonl"; self.bind()
        self.generic_capabilities()
        history_export = self.checkpoint_discovery()
        final_save = self.engine.snapshot("final")
        summary = {"schema":"ogas.headless.validation.v1", "sdk_command_types":len(self.catalog.commands),
            "frontier_search_history": history_export,
            "provider_command_types":list(self.catalog.native_candidate_commands),
            "executions":self.results,"gaps":self.gaps,"statistics_current_state":self.store.statistics(),
            "execution_statistics": {"effect_verified_requests":sum(r["phase"]=="live_verified" for r in self.results),
                "previously_verified_candidates":sum(r["previously_verified"] for r in self.results),
                "pending_requests":len(self.store.pending())},
            "unique_effect_verified_commands":sorted({r["command"] for r in self.results if r["phase"]=="live_verified"}),
            "unique_effect_verified_scopes":len({(r["command"],r["native_identity"]) for r in self.results if r["phase"]=="live_verified"}),
            "final_save":str(final_save),"timing_note":"Nested wall-time measurements are not additive; native_us are engine call timings.",
            "timings":self.metrics.rows,"engine_manifest":self.engine.manifest,
            "startup_timings":self.engine.startup_timings(), "resources_before":self.resources_before,
            "resources_after":self.engine.resources(), "capability_ledger":str(self.store.path)}
        write_new(self.output/"summary.json",summary)
        return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir",type=Path,required=True)
    parser.add_argument("--mode",choices=("discover","playable"),default="discover")
    parser.add_argument("--watch-days",type=int,default=30,metavar="DAYS")
    parser.add_argument("--daily-discovery", action="store_true",
                        help="Bounded discovery and natural capture mining in each daily frozen Watch window")
    parser.add_argument("--continuous", action="store_true",
                        help="Continue daily Watch segments until STOP; no engine restart at segment boundaries")
    parser.add_argument("--watch-history",type=Path,
                        help="Exact-save completed/pending intent suppression, never old parameters or qualification")
    parser.add_argument("--rule-knowledge",type=Path,help="Exact-build CWTools/ELF content knowledge artifact")
    parser.add_argument('--relation-schema',type=Path,help='Exact-build typed native Writer relation evidence')
    parser.add_argument("--sdk",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--session",type=Path,help="Continue an already bound session; never invent its token")
    checkpoint_args = parser.add_mutually_exclusive_group()
    checkpoint_args.add_argument("--discovery-checkpoint",type=Path)
    checkpoint_args.add_argument("--frontier-history",type=Path,
        help="SDK-bound search hints only; never old requests, bindings or capture offsets")
    parser.add_argument("--seed-ledger",type=Path,help="Read-only seed of generic contracts and retained evidence")
    parser.add_argument("--generic-rounds",type=int,default=4,choices=range(0,33),
                        help="Bounded current-state expansion using shared generic contracts")
    parser.add_argument("--catalog-rounds",type=int,default=0,choices=range(0,65))
    parser.add_argument("--worker-index",type=int,default=0)
    parser.add_argument("--worker-count",type=int,default=1,choices=range(1,17))
    parser.add_argument("--capability-ledger",type=Path,help="Shared existing capability store for isolated SDK shards")
    parser.add_argument("--no-human-ai",action="store_true",help="Explicitly keep a passive human country fixture")
    parser.add_argument("--country",type=int,default=0)
    parser.add_argument("--candidates",type=int,default=16,choices=range(1,17))
    parser.add_argument("--commands",nargs="+",choices=(START,CANCEL,BUILD),default=[START,CANCEL,BUILD])
    parser.add_argument("--step-days",type=int,nargs="*",default=[30,180,180])
    parser.add_argument("--scenario-save",type=Path,action="append",default=[])
    parser.add_argument("--restore-save",type=Path,help="Restore a snapshot before discovery, including an interrupted load transition")
    parser.add_argument("--research-caller-text",help="Explicit caller text for bounded Watch research; not a recovered gameplay value domain")
    parser.add_argument("--launch-game",type=Path,help="Use the existing launcher in this parent process (Yama-safe native reads)")
    parser.add_argument("--game-version",choices=tuple(headless.EXACT_BUILDS),default="4.5.2")
    parser.add_argument("--headless-library",type=Path)
    parser.add_argument("--runtime-library",type=Path)
    parser.add_argument("--probe-library",type=Path)
    parser.add_argument("--capture-command-bodies",action="store_true",help="Startup-only passive Writer-body capture")
    parser.add_argument("--serialized-body-research",action="store_true",help="Startup-only non-submitting Reader diagnostics")
    parser.add_argument("--input-save",type=Path)
    parser.add_argument("--port",type=int,default=18815)
    parser.add_argument("--timeout",type=int,default=43200)
    parser.add_argument("--cycles",type=int,default=1,choices=range(1,129))
    parser.add_argument("--advance-days",type=int,default=30,choices=range(1,361))
    args=parser.parse_args()
    if (args.capture_command_bodies or args.serialized_body_research) and not args.launch_game:
        parser.error("Body research options require a new owned launch; never arm a live Runtime")
    if not 1 <= args.watch_days <= 3660:
        parser.error("watch-days must be between 1 and 3660")
    if (args.continuous or args.daily_discovery) and args.mode != "playable":
        parser.error("Continuous/daily acquisition requires the existing playable daily clock")
    args.segment_days = args.watch_days
    if args.mode == "playable" and (not args.rule_knowledge or not args.launch_game or args.cycles != 1
            or args.session or args.restore_save or args.discovery_checkpoint or args.frontier_history):
        parser.error("Daily gameplay requires one owned launch, rule knowledge and no old session/checkpoint")
    args.watch_intent_history = None
    if args.watch_history:
        from headless_watch import read_watch_history
        if args.mode != "playable" or not args.input_save:
            parser.error("Watch history requires a dedicated playable continuation save")
        try:
            args.watch_intent_history=read_watch_history(args.watch_history,headless.sha256(args.input_save))
        except (ValueError,OSError) as error:
            parser.error("Invalid Watch intent history: " + str(error))
    if not 0 <= args.worker_index < args.worker_count:
        parser.error("worker-index must identify one isolated worker shard")
    if any(not 1 <= n <= 360 for n in args.step_days) or len(args.step_days)>4:
        parser.error("At most four bounded 1..360-day progressions")
    if args.frontier_history:
        from headless_frontier import CatalogFrontier, read_search_history
        try:
            CatalogFrontier(json.loads(args.sdk.read_text()), worker_index=args.worker_index,
                worker_count=args.worker_count, history=read_search_history(args.frontier_history))
        except (ValueError, OSError) as error:
            parser.error("Invalid frontier search history: " + str(error))
    if args.launch_game:
        if args.session or args.restore_save or not all((args.headless_library,args.runtime_library,args.input_save)):
            parser.error("Owned launch needs input save and libraries, with no existing session or reload")
        headless.start(SimpleNamespace(game=args.launch_game,run_dir=args.run_dir,
            headless_library=args.headless_library,runtime_library=args.runtime_library,
            probe_library=args.probe_library,save=args.input_save,port=args.port,timeout=args.timeout,
            capture_command_bodies=args.capture_command_bodies,serialized_body_research=args.serialized_body_research),
            game_version=args.game_version)
    root_output = args.output
    args.stop_root = root_output
    for cycle in range(args.cycles):
        if (root_output / "STOP").exists():
            break
        args.output = root_output / f"cycle-{cycle:04d}" if args.cycles > 1 else root_output
        try:
            validator=Validator(args)
            validator.run()
        except Exception as error:
            if args.output.exists():
                write_new(args.output/("failure-"+uuid.uuid4().hex+".json"),
                    {"error":type(error).__name__+": "+str(error),
                     "native_operation_retried":False})
            raise
        if cycle + 1 < args.cycles:
            validator.engine.ready()
            validator.engine.advance(args.advance_days)
            args.run_dir = validator.engine.run
            args.session = validator.session_path
            args.discovery_checkpoint = args.output/"discovery-checkpoint.json"
            args.frontier_history = None
            # Provider integration is already proved. Later cycles discover
            # new native/state candidates rather than repeat these three types.
            args.commands = []


if __name__ == "__main__": main()
