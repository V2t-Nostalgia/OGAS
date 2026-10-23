#!/usr/bin/env python3
"""Session-bound Phase II research over the existing Native Runtime transport.

No injection, game launch, save loading, speed changes or default submission.
Preparation binds a paused fixture and tests construction without posting.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import signal
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from incremental_recovered_commands import (
    ProcessObservation,
    SaveEvidence,
    SessionChanged,
    Settings,
    append,
    write_new,
)

from iag.stellaris.execution.native_runtime import NativeRuntimeClient

REVIEWED = (
    "research_technology_command",
    "cancel_research_technology_command",
    "add_buildable_to_queue_command",
)


def fields_for(context: dict, operation: str, *, command=None, index=0, identity="") -> tuple[str, ...]:
    for key in ("world_identity", "instance_id", "game_date", "country_id"):
        maximum = 0xFFFFFFFF if key in {"country_id", "game_date"} else 0xFFFFFFFFFFFFFFFF
        if type(context.get(key)) is not int or not 0 <= context[key] <= maximum:
            raise ValueError(f"Missing typed session field: {key}")
    if not context["world_identity"] or not context["instance_id"] or context["country_id"] == 0xFFFFFFFF:
        raise ValueError("Unbound session identity")
    token = context.get("token", "")
    if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
        raise ValueError("Session token must be 256 bits")
    if operation == "submit":
        if command not in REVIEWED or type(index) is not int or not 0 <= index < 16:
            raise ValueError("Unreviewed command or out-of-bounds selector")
        if not identity or len(identity) > 512 or any(c in identity for c in "\t\r\n\0"):
            raise ValueError("Missing bounded, correlated native candidate identity")
        prefix = (command, str(index))
    else:
        if operation not in {"bind", "status", "check_pause_constructor", "pause", "resume", "capture_stop", "capture_resume"}:
            raise ValueError("Unknown research operation")
        prefix = (operation,)
    suffix = tuple(str(context[k]) for k in ("world_identity", "instance_id", "game_date")) + (token,)
    return prefix + suffix + ((identity,) if operation == "submit" else ())


def request(client, context: dict, output: Path, operation: str, *, request_id=None, refresh_context=None, **kwargs) -> dict:
    """Reserve an immutable ID before transport; uncertain effects are never retried."""
    fields = fields_for(context, operation, **kwargs)
    if refresh_context is not None and operation not in {"status", "pause", "resume"}:
        raise ValueError("Late date refresh is restricted to time-control/status, never gameplay payloads")
    request_id = request_id or "phase2-" + uuid.uuid4().hex
    action = "submit_recovered_command" if operation == "submit" else "research_session"
    return journaled_request(client, context, output, request_id, action, fields, operation, kwargs,
        refresh_context=refresh_context)


def journaled_request(client, context, output, request_id, action, fields, operation, selector, artifacts=None,
                      refresh_context=None):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", request_id):
        raise ValueError("Invalid research request identity")
    directory = output / "requests" / request_id
    directory.mkdir(parents=True, exist_ok=False)
    write_new(directory / "started.json", {"operation": operation, "request_id": request_id,
        "action": action, "context": {k:v for k,v in context.items() if k != "token"},
        "selector": selector, "monotonic_ns": time.monotonic_ns()})
    for name, value in (artifacts or {}).items():
        write_new(directory/name, value)
    dispatch_attempted = False
    try:
        if refresh_context is not None:
            reserved_identity = {k:v for k,v in context.items() if k != "game_date"}
            fresh = refresh_context()
            if ({k:v for k,v in fresh.items() if k != "game_date"}
                    != reserved_identity):
                raise ValueError("Late control refresh changed authority/world identity")
            fields = fields_for(fresh,operation)
            # The immutable reservation is durable before refreshing. Persist
            # the actual date before transport without another disk barrier
            # that could itself make a fast-running simulation's date stale.
            with (directory/"dispatch.json").open("x",encoding="utf-8") as stream:
                json.dump({"context":{k:v for k,v in fresh.items() if k != "token"},
                    "date_source":"live_after_durable_reservation","reservation_fsynced":True},stream)
                stream.flush()
            context = fresh
        dispatch_attempted = True
        response = client._request(request_id=request_id, action=action,
            country_id=context["country_id"], target_fields=fields)
        raw = response.model_dump(mode="json")
        result = {"response": raw, "payload": json.loads(response.target_echo) if response.target_echo.startswith("{") else None}
        write_new(directory / "completed.json", result)
        return result
    except Exception as error:
        write_new(directory / "uncertain.json", {"error": type(error).__name__, "detail": str(error),
            "replay_permitted": False,"native_dispatch_attempted":dispatch_attempted})
        raise


def constraint_request(client, context, output, *, catalog, command_name,
                       candidate_identity, bindings, actor_field, proof: Path, post=False, request_id=None,
                       execution_country_id=None):
    """Candidate-bound construction contract, then a distinct single-use Post.

    A pipeline may produce this artifact from SDK, native validation and state
    queries. It is not human approval and does not itself prove an effect.
    """
    fields_for(context, "status")  # common strict identity/token bounds
    actor=context["country_id"] if execution_country_id is None else execution_country_id
    if type(actor) is not int or not 0<=actor<0xffffffff:raise ValueError("Invalid execution Country reference")
    if catalog.instance_id != context["instance_id"] or catalog.sdk_fingerprint != context["sdk_fingerprint"]:
        raise ValueError("Review belongs to another runtime/SDK")
    review = json.loads(proof.read_text(encoding="utf-8"))
    if (review.get("kind") != "source_effect_review" or review.get("command_name") != command_name
            or review.get("build_id") != catalog.build_id or review.get("sdk_fingerprint") != catalog.sdk_fingerprint
            or review.get("actor_field") != actor_field or not review.get("native_evidence")
            or not review.get("parameter_sources") or not review.get("postcondition_query")):
        raise ValueError("Missing exact-build actor/parameter/effect review")
    contract = review.get("postcondition_contract")
    if contract not in {"research_state", "fleet_order", "state_delta", "object_lifecycle"}:
        raise ValueError("Missing observable postcondition contract")
    fields = client._constraint_target_fields(command_name=command_name, catalog=catalog,
        expected_world=context["world_identity"], expected_date=context["game_date"],
        candidate_identity=candidate_identity, bindings=bindings, country_id=actor)
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", actor_field):
        raise ValueError("Invalid reviewed actor field")
    sha = hashlib.sha256(proof.read_bytes()).hexdigest()
    fields += (context["token"], actor_field, contract, sha)
    action = "post_recovered_candidate" if post else "approve_recovered_candidate"
    execution_context=dict(context,country_id=actor,control_country_id=context["country_id"])
    return journaled_request(client, execution_context, output, request_id or "phase2-"+uuid.uuid4().hex, action,
        fields, "post_candidate" if post else "approve_candidate",
        {"command":command_name, "candidate_identity":candidate_identity, "review_sha256":sha},
        {"source-effect-review.json":review})


def check_process(context: dict) -> None:
    process = Path("/proc") / str(context["pid"])
    # The parenthesized comm can contain spaces; start ticks is field 22.
    try:
        fields = (process / "stat").read_text().rsplit(")", 1)[1].split()
        executable = (process / "exe").resolve(strict=True)
    except FileNotFoundError as error:
        raise SessionChanged("Bound game process exited") from error
    if fields[19] != str(context["start_ticks"]):
        raise SessionChanged("PID start identity changed; native operations stopped")
    if str(executable) != context["executable"]:
        raise SessionChanged("Mapped executable changed")


def prepare(client, context: dict, output: Path) -> dict:
    """Bounded preparation only. First time control is agreed in conversation."""
    output.mkdir(parents=True, exist_ok=False)
    os.chmod(output, 0o700)
    check_process(context)
    catalog = client.describe_recovered_commands(request_id="phase2-catalog-" + uuid.uuid4().hex)
    if catalog.process_id != context["pid"] or catalog.sdk_fingerprint != context["sdk_fingerprint"]:
        raise RuntimeError("Current runtime/SDK fingerprint mismatch")
    context = dict(context, instance_id=catalog.instance_id, token=secrets.token_hex(32))
    write_new(output / "session.json", context)
    os.chmod(output / "session.json", 0o600)
    bound = request(client, context, output, "bind")
    if bound["payload"] is None or bound["payload"].get("single_player") is not True:
        raise RuntimeError("Native single-player/player-country gate did not bind")
    pause_test = request(client, context, output, "check_pause_constructor")
    if pause_test["payload"] is None or pause_test["payload"].get("paused") is not True:
        raise RuntimeError("Non-submitting pause constructor check failed")
    results = []
    for command in REVIEWED:
        if command not in catalog.native_candidate_commands:
            results.append({"command": command, "reason": "native_provider_unavailable"})
            continue
        for index in range(4):
            check_process(context)
            rid = "phase2-prep-" + uuid.uuid4().hex
            append(output / "validation.jsonl", {"event":"started", "request_id":rid, "command":command, "index":index})
            result = client.validate_recovered_command(request_id=rid, command_name=command,
                country_id=context["country_id"], candidate_index=index, candidate_source="native_domain")
            row = {"request_id":rid, "command":command, "index":index, "result":result.model_dump(mode="json")}
            results.append(row)
            append(output / "validation.jsonl", {"event":"completed", **row})
            if result.status == "call_exception" or result.fixture_paused is not True:
                raise RuntimeError("Native exception or paused fixture lost; stop")
            if result.native_is_valid is True or result.status != "native_invalid":
                break
            time.sleep(0.2)
    report = {"schema":"ogas.phase2.preparation.v1", "context":{k:v for k,v in context.items() if k != "token"},
        "bound":bound, "pause_constructor":pause_test, "validations":results,
        "post_invocations":0, "mode":"preparation_only", "production_promotions":0}
    write_new(output / "report.json", report)
    return report


def watch(client, context, output: Path, sdk_path: Path, *, hours=24.0, poll=30.0):
    """Low-cost, read-only state/capture/save observation, no implicit experiments."""
    if not 0 < hours <= 72 or not 10 <= poll <= 300:
        raise ValueError("Unbounded observation policy")
    output.mkdir(parents=True, exist_ok=False)
    os.chmod(output, 0o700)
    settings = Settings(pid=context["pid"], process_start_ticks=str(context["start_ticks"]),
        world_identity=context["world_identity"], binary_sha256=context["binary_sha256"],
        world_global_rva=0x5733568, date_offset=0xc0, layout_source=context["sdk_fingerprint"],
        baseline="", sdk=str(sdk_path), save_root=context["save_root"], started_ns=0)
    observation = ProcessObservation(settings, json.loads(sdk_path.read_text()))
    saves = SaveEvidence(settings, output)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"research"))
    from long_run_capture import CaptureConfig, LongRunCapture
    from observe_dashboard.process_monitor import ProcessMonitor
    capture = LongRunCapture(CaptureConfig(commands=Path(context["command_log"]),
        payloads=output/"payload_probe_not_attached", states=output/"state_probe_not_attached",
        save_root=output/"save_archival_managed_by_existing_SaveEvidence", output=output/"capture",
        game_pid=context["pid"], read_budget_bytes=2*1024**2, health_seconds=poll,
        save_scan_seconds=poll, poll_seconds=poll, include_existing_newest=False))
    monitor = ProcessMonitor(context["pid"])
    stop = False
    def stopped(*_):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGTERM, stopped)
    signal.signal(signal.SIGINT, stopped)
    deadline = time.monotonic() + hours*3600
    sequence = 0
    native_suspended = False
    native_failures = 0
    next_native_check = 0.0
    native_request_uncertain = False
    stop_reason = "stop_requested_or_deadline"
    relevant = {"CCountry", "CFleet", "CShip", "CPlanet", "CColony", "CConstruction",
                "CCosmicStorm", "CWar", "CLeader", "CSituation"}
    try:
        while not stop and not (output/"STOP").exists() and time.monotonic() < deadline:
            errors = []
            snapshot = None
            try:
                check_process(context)
                snapshot = observation.snapshot(relevant)
            except SessionChanged as error:
                stop_reason = str(error)
                native_suspended = True
                break
            except OSError as error:
                errors.append({"component":"process_observation", "error":str(error)})
            if snapshot is not None and not native_suspended and time.monotonic() >= next_native_check:
                rid = "phase2-health-"+uuid.uuid4().hex
                try:
                    current = client.describe_recovered_commands(request_id=rid)
                    if (current.process_id != context["pid"] or current.instance_id != context["instance_id"]
                            or current.sdk_fingerprint != context["sdk_fingerprint"]):
                        native_suspended = True
                        errors.append({"component":"runtime", "error":"runtime_identity_changed"})
                    native_failures = 0
                    native_request_uncertain = False
                    next_native_check = time.monotonic() + poll
                except (OSError, RuntimeError, ValueError) as error:
                    native_failures += 1
                    native_request_uncertain = True
                    next_native_check = time.monotonic() + min(600, poll * 2**min(native_failures, 5))
                    errors.append({"component":"runtime", "request_id":rid,
                                   "error":str(error), "read_only":True, "replay_permitted":False})
            try:
                capture.poll_once()
            except OSError as error:
                errors.append({"component":"capture", "error":str(error)})
            resources, saved = None, []
            try:
                resources = monitor.snapshot()
            except OSError as error:
                errors.append({"component":"process_monitor", "error":str(error)})
            try:
                saved = saves.scan(time.monotonic())
            except (OSError, ValueError) as error:
                errors.append({"component":"save_archival", "error":str(error)})
            record = {"sequence":sequence,"wall_time_ns":time.time_ns(),"snapshot":snapshot,
                "resources":resources, "saves":saved, "errors":errors,
                "native_suspended":native_suspended, "mode":"read_only_watch",
                "post_invocations":0, "payload_probe_attached":False, "state_probe_attached":False}
            write_new(output/"checkpoints"/f"{sequence:06d}-{uuid.uuid4().hex}.json", record)
            append(output/"activity.jsonl", {"sequence":sequence,"raw_game_date":snapshot["raw_game_date"] if snapshot else None,
                "saved_at_ns":record["wall_time_ns"],"native_suspended":native_suspended})
            sequence += 1
            for _ in range(int(poll*2)):
                if stop or (output/"STOP").exists(): break
                time.sleep(0.5)
    finally:
        capture.write_health()
        write_new(output/"stopped.json", {"sequence":sequence,"stopped_ns":time.time_ns(),
            "native_requests_pending":None if native_request_uncertain else False,
            "stop_reason":stop_reason,"post_invocations":0,"mode":"read_only_watch"})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--endpoint")
    parser.add_argument("--mode", choices=["prepare", "watch"], default="prepare")
    parser.add_argument("--sdk", type=Path)
    parser.add_argument("--hours", type=float, default=24)
    args = parser.parse_args()
    context = json.loads(args.context.read_text())
    if args.mode == "watch":
        if args.sdk is None: parser.error("watch requires the exact recovered SDK JSON")
        watch(NativeRuntimeClient(args.endpoint), context, args.output, args.sdk, hours=args.hours)
        return 0
    report = prepare(NativeRuntimeClient(args.endpoint), context, args.output)
    print(json.dumps({"output":str(args.output), "validations":len(report["validations"]),
                     "post_invocations":0, "mode":"preparation_only"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
