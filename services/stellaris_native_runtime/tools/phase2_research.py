#!/usr/bin/env python3
"""Session-bound Phase II research over the existing Native Runtime transport.

No injection, game launch, save loading, speed changes or default submission.
Preparation binds a paused fixture and tests construction without posting.
"""
from __future__ import annotations

import argparse
import json
import os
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

from iag.stellaris.execution.native_process import check_process  # noqa: F401
from iag.stellaris.execution.native_session import (  # noqa: F401
    REVIEWED, fields_for, request, journaled_request, constraint_request,
)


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
    from iag.stellaris.execution.native_world_layout import live_state_layout
    sdk = json.loads(sdk_path.read_text())
    layout = live_state_layout(sdk['build_id'], context['binary_sha256'])
    output.mkdir(parents=True, exist_ok=False)
    os.chmod(output, 0o700)
    settings = Settings(pid=context["pid"], process_start_ticks=str(context["start_ticks"]),
        world_identity=context["world_identity"], binary_sha256=context["binary_sha256"],
        world_global_rva=layout.address(0x5733568), date_offset=0xc0, layout_source=context["sdk_fingerprint"],
        baseline="", sdk=str(sdk_path), save_root=context["save_root"], started_ns=0)
    observation = ProcessObservation(settings, sdk)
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
