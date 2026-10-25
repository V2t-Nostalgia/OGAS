"""Incremental SDK/capture candidates -> validation -> Broker -> effect evidence.

Captured bytes are never replayed. Current semantic objects, shared Builder and
native rules are checked again; uncertain side effects are never resubmitted.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import signal
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from incremental_recovered_commands import SessionChanged, append, write_new
from phase2_operations import PhaseTwoOperator, UncertainEffect
from phase2_state import ReadOnlyWorld
from phase2_capabilities import (
    PhaseTwoCapabilityProvider,
    capability_broker,
    capability_context,
    import_evidence,
    ownership_and_snapshot,
    register_candidate,
    import_unresolved_evidence,
    advance_ready_capabilities,
    prepare_parameterless_contract,
)
from sdk_recovery.emit_ogas import (
    catalog_fingerprint,
    field_layout,
    population_layout_complete,
    recovered_command_name,
)

from iag.stellaris.execution.native_runtime import (
    NativeProbeBinding,
    NativeRuntimeClient,
)
from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    NativeCapabilityStore,
    canonical,
)


def sdk_candidates(
    sdk,
    world,
    context,
    *,
    start=0,
    limit=16,
    priority=(),
    exclude=(),
    actor_country_id=None,
    candidate_service=None,
    snapshot_provider=None,
    search_state=None,
):
    """Thin acquisition adapter over the same snapshot/recipe service as play.

    Only enumeration positions survive calls. References and witnesses are
    obtained again; a missing service or recipe is never a legacy product.
    """
    from iag.stellaris.execution.native_candidates import candidate_domain_fingerprint, native_candidate_bindings
    from iag.stellaris.execution.native_instances import witness_document
    if candidate_service is None or snapshot_provider is None:
        return [], start, {'candidate_service':'instantiation_gap:candidate_service_missing'}
    if type(actor_country_id) is not int or not 0 <= actor_country_id < 0xffffffff:
        return [], start, {'actor':'instantiation_gap:actor_unresolved'}
    fingerprint = catalog_fingerprint(sdk)
    search_state = {} if search_state is None else search_state
    rows = []
    gaps = {}
    considered = 0
    commands = sdk["commands"]
    order = sorted(
        (
            i
            for i, c in enumerate(commands)
            if recovered_command_name(c, i) not in exclude
        ),
        key=lambda i: (recovered_command_name(commands[i], i) not in priority, i),
    )
    if not order:
        return [], 0, {}
    position = start
    while considered < min(64, len(order)) and len(rows) < limit:
        index = order[position % len(order)]
        command = commands[index]
        name = recovered_command_name(command,index)
        position += 1
        considered += 1
        fields = command.get("population_fields", command["fields"])
        if (
            not command.get("lifecycle_probe_safe")
            or not population_layout_complete(command, sdk["platform"])
            or command.get("context_free_validator")
        ):
            gaps[name] = 'construction_gap:layout_population_unavailable'
            continue
        try:
            recipe = candidate_service.recipe_for(name)
            if recipe is None:
                gaps[name] = 'instantiation_gap:recipe_missing'
                continue
            snapshot = snapshot_provider(name,actor_country_id)
            identity = snapshot.graph.identity
            if (identity.world != context['world_identity'] or identity.instance != context['instance_id']
                    or identity.date != context['game_date'] or identity.sdk != fingerprint):
                raise ValueError('Acquisition snapshot differs from current invocation')
            state_key = str(actor_country_id)+':'+name
            previous = search_state.get(state_key,{})
            domain = candidate_domain_fingerprint(recipe,actor_country_id,snapshot)
            cursor = None
            if domain and domain == previous.get('domain') and previous.get('offset'):
                cursor = candidate_service.continuation_cursor(name,actor_country_id,snapshot,
                    offset=previous['offset'],domain_sha256=domain)
            page = candidate_service.candidates(name,actor_country_id,snapshot,cursor=cursor,budget=min(2,limit-len(rows)))
            search_state[state_key] = {'offset':page.next_cursor.offset if page.next_cursor else 0,'domain':domain}
            if page.gaps or not page.candidates:
                gaps[name] = {'status':page.status,'gaps':list(page.gaps),'exhausted':page.exhausted}
            for candidate in page.candidates:
                bindings = native_candidate_bindings(candidate,recipe,snapshot)
                encoded = [b.model_dump(mode='json') for b in bindings]
                if {b.field for b in bindings} != {f['name'] for f in fields}:
                    raise ValueError('Recipe does not cover the current SDK fields')
                rows.append(
                    {
                        "command": name,
                        "class": command['class'],
                        "identity": hashlib.sha256(canonical([fingerprint,witness_document(identity),name,encoded]).encode()).hexdigest(),
                        "bindings": encoded,
                        "source": "sdk_current_native_domains",
                        "state_fingerprint": hashlib.sha256(canonical(witness_document(identity)).encode()).hexdigest(),
                        "candidate_witness": witness_document(candidate),
                        "parameter_provenance": witness_document(candidate.provenance),
                        "submitted": False,
                        "paired_capture": False,
                    }
                )
        except (ValueError, KeyError, OSError) as error:
            gaps[name] = str(error)
    return rows, position % len(order), gaps


def decode_candidate(
    sdk: dict,
    event: dict,
    definition_key,
    *,
    sdk_fingerprint=None,
    required_phase="execute_sync",
) -> dict:
    if (
        event.get("schema") != "iag.stellaris.command_probe.v4"
        or event.get("phase") != required_phase
    ):
        raise ValueError("not_current_build_execution_capture")
    matches = [
        (i, c)
        for i, c in enumerate(sdk["commands"])
        if c["class"] == event.get("command_type")
    ]
    if len(matches) != 1:
        raise ValueError("command_not_in_unique_generated_catalog")
    index, command = matches[0]
    if (
        not command.get("lifecycle_probe_safe")
        or not population_layout_complete(command, sdk["platform"])
        or event.get("vtable") != f"stellaris+0x{command['vtable']:x}"
    ):
        raise ValueError("layout_lifecycle_or_vtable_not_proven")
    raw = bytes.fromhex(event.get("known_command_hex", ""))
    bindings = []
    for field in command.get("population_fields", command["fields"]):
        kind, offset, width, writable = field_layout(field, sdk["platform"])
        if not writable or offset < 28 or offset + width > len(raw):
            raise ValueError(
                "field_outside_recovered_inline_capture:" + str(field.get("name"))
            )
        if kind not in {"ref", "i32", "u32", "i64", "bool", "definition_pointer"}:
            raise ValueError("loaded_constraint_codec_unsupported:" + kind)
        value = int.from_bytes(
            raw[offset : offset + width], "little", signed=kind in {"i32", "i64"}
        )
        text = ""
        if kind == "definition_pointer":
            text = definition_key(field["definition_type"], value)
            if not text:
                raise ValueError("captured_definition_not_in_current_native_database")
            value = 0
        elif kind == "ref" and value == 0xFFFFFFFF:
            raise ValueError("null_reference_not_supported_by_loaded_builder")
        elif kind == "bool":
            mask = field.get("bit_mask", 0)
            value = int(bool(value & mask)) if mask else value
            if value not in (0, 1):
                raise ValueError("noncanonical_captured_boolean")
        elif kind in {"i32", "u32"} and value not in {
            v["value"] for v in field.get("scalar_candidates", [])
        }:
            raise ValueError(
                "captured_scalar_needs_future_sdk_domain_evidence:" + field["name"]
            )
        if kind == "i32" and value < 0:
            value &= 0xFFFFFFFF
        bindings.append(
            NativeProbeBinding(
                field=field["name"],
                storage_kind=kind,
                reference_type=field.get("ref") or "" if kind == "ref" else "",
                value=value,
                text_value=text,
            )
        )
    if not bindings:
        raise ValueError("empty_payload_not_supported_by_loaded_constraint_codec")
    encoded = [binding.model_dump(mode="json") for binding in bindings]
    identity = hashlib.sha256(
        json.dumps(
            [
                sdk_fingerprint or catalog_fingerprint(sdk),
                event["world_identity"],
                command["class"],
                encoded,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return {
        "command": recovered_command_name(command, index),
        "class": command["class"],
        "identity": identity,
        "bindings": encoded,
        "source_event": event,
        "submitted": False,
        "paired_capture": False,
    }


class SourceCursor:
    def __init__(self):
        self.offsets = {}

    def poll(self, paths, callback, budget=8 * 1024**2):
        consumed = 0

        def modified(path):
            try:
                return path.stat().st_mtime_ns
            except FileNotFoundError:
                return 0

        for path in sorted(paths, key=modified):
            try:
                stat = path.stat()
                key = str(path)
                previous = self.offsets.get(key, {"inode": stat.st_ino, "offset": 0})
                if (
                    previous.get("complete")
                    and previous.get("size") == stat.st_size
                    and previous.get("mtime_ns") == stat.st_mtime_ns
                ):
                    continue
                offset = previous["offset"] if previous["inode"] == stat.st_ino else 0
                opener = gzip.open if path.suffix == ".gz" else open
                complete = False
                with opener(path, "rb") as stream:
                    stream.seek(offset)
                    while consumed < budget:
                        line = stream.readline(65536)
                        if not line:
                            complete = True
                            break
                        if not line.endswith(b"\n"):
                            break
                        offset += len(line)
                        consumed += len(line)
                        try:
                            callback(json.loads(line))
                        except (ValueError, UnicodeError):
                            pass
                self.offsets[key] = {
                    "inode": stat.st_ino,
                    "offset": offset,
                    "complete": complete,
                    "size": stat.st_size,
                    "mtime_ns": stat.st_mtime_ns,
                }
                if consumed >= budget:
                    break
            except FileNotFoundError:
                continue
        return consumed


def select_validation_batch(candidates, *, priority=(), cursor=0, limit=8):
    """Bounded fair type selection, not eight variants of a high-rate type."""
    groups = {}
    for candidate in candidates:
        groups.setdefault(candidate["command"], []).append(candidate)
    names = sorted(groups)
    if not names:
        return [], cursor
    position = cursor % len(names)
    order = names[position:] + names[:position]
    priority_names = [name for name in order if name in priority]
    regular = [name for name in order if name not in priority]
    # Leave capacity for ordinary discovery even with many effect-ready types.
    chosen = priority_names[: max(1, limit // 2)]
    chosen += regular[: limit - len(chosen)]
    chosen += [name for name in order if name not in chosen][: limit - len(chosen)]
    rows = []
    for name in chosen:
        group = groups[name]
        rows.append(
            next(
                (
                    row
                    for row in group
                    if row.get("source") == "sdk_current_native_domains"
                ),
                group[0],
            )
        )
    return rows, (position + max(1, len(chosen))) % len(names)


def run(
    client,
    context: dict,
    sdk: dict,
    evidence: Path,
    output: Path,
    *,
    hours=24,
    poll=60,
    cooldown=600,
    resume_checkpoint: Path | None = None,
    reports=(),
    validation_logs=(),
    unresolved_reports=(),
    execute=True,
):
    if not 0 < hours <= 72 or not 30 <= poll <= 300 or not 120 <= cooldown <= 7200:
        raise ValueError("Unbounded incremental research policy")
    output.mkdir(parents=True, exist_ok=False)
    output.chmod(0o700)
    cursor, candidates, state, gaps = SourceCursor(), {}, {}, {}
    candidate_states = {}
    pending_checks = {}
    sdk_position = 0
    sdk_search_state = {}
    actor_cursor = 0
    validation_cursor = 0
    contract_attempts = {}
    prior = None
    world = ReadOnlyWorld(context, sdk)
    definitions = {}
    fingerprint = catalog_fingerprint(sdk)
    if resume_checkpoint is not None:
        prior = json.loads(resume_checkpoint.read_text())
        if (
            prior.get("world_identity") != context["world_identity"]
            or prior.get("sdk_fingerprint") != fingerprint
            or prior.get("native_suspended")
            or prior.get("pending_native_ids")
        ):
            raise ValueError("Cannot resume unsafe or different research checkpoint")
        state, gaps = prior["states"], prior.get("gaps", {})
        actor_cursor = prior.get("actor_cursor", 0)
        validation_cursor = prior.get("validation_cursor", 0)
        contract_attempts = prior.get("contract_attempts", {})
        candidates = prior.get("candidates", {})
        cursor.offsets = prior.get("source_offsets", {})
        candidate_states = prior.get("candidate_states", {})
        sdk_position = prior.get("sdk_position", 0)
        sdk_search_state = prior.get('sdk_candidate_positions',{})
        pending_checks = prior.get("pending_checks", {})
    store_path = output / "native-capabilities.sqlite3"
    if prior and prior.get("capability_store"):
        import sqlite3

        source = Path(prior["capability_store"])
        with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as old:
            with sqlite3.connect(store_path) as fresh:
                old.backup(fresh)
    store = NativeCapabilityStore(store_path, capability_context(context, sdk))
    imported = import_evidence(
        store,
        sdk,
        reports,
        validations=validation_logs,
        capture_log=context["command_log"],
    )
    write_new(output / "prior-evidence-import.json", imported)
    provider = PhaseTwoCapabilityProvider(
        client, context, sdk, store, output / "broker", world=world
    )
    broker = capability_broker(provider)
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def key_for(kind, pointer):
        if kind not in definitions:
            definitions[kind] = {v: k for k, v in world.definitions(kind).items()}
        return definitions[kind].get(pointer, "")

    write_new(
        output / "prior-unresolved-import.json",
        import_unresolved_evidence(store, sdk, unresolved_reports, key_for),
    )

    def observe(event):
        if (
            event.get("world_identity") != context["world_identity"]
            or event.get("phase") != "execute_sync"
        ):
            return
        try:
            candidate = decode_candidate(
                sdk, event, key_for, sdk_fingerprint=fingerprint
            )
        except (ValueError, KeyError, OSError) as error:
            gaps[event.get("command_type", "unknown")] = str(error)
            return
        remember(candidate)

    def work_id(candidate):
        return hashlib.sha256(
            canonical(
                [
                    candidate["command"],
                    sorted(candidate["bindings"], key=lambda b: b["field"]),
                ]
            ).encode()
        ).hexdigest()

    def remember(candidate):
        previous = candidates.setdefault(candidate["command"], [])
        if work_id(candidate) not in {work_id(c) for c in previous}:
            previous.append(candidate)
            # SDK discovery and natural traffic are complementary. A burst of
            # captured Commands must not evict every untested SDK candidate.
            synthesized = [
                row
                for row in previous
                if row.get("source") == "sdk_current_native_domains"
            ][-2:]
            natural = [
                row
                for row in previous
                if row.get("source") != "sdk_current_native_domains"
            ]
            previous[:] = synthesized + natural[-(3 - len(synthesized)) :]

    deadline = time.monotonic() + hours * 3600
    sequence, suspended = 0, False
    pending_native_id = None
    last_source_date = None
    try:
        while (
            not stopped
            and not (output / "STOP").exists()
            and time.monotonic() < deadline
        ):
            try:
                world.refresh()
            except (OSError, RuntimeError) as error:
                suspended = True
                append(
                    output / "activity.jsonl",
                    {"event": "identity_or_state_unavailable", "error": str(error)},
                )
            paths = list((evidence / "watch-01/capture/segments/commands").glob("*.gz"))
            paths += [Path(context["command_log"])]
            read = cursor.poll(paths, observe)
            if not suspended:
                context["game_date"] = world.u32(context["world_identity"] + 0xC0)
            needs_sdk_generation = not suspended and context['game_date'] != last_source_date
            eligible = []
            for rows in candidates.values():
                for candidate in reversed(rows):
                    info = candidate_states.get(work_id(candidate), {})
                    if info.get("native_valid") or info.get("terminal_gap"):
                        continue
                    if context.get("game_date") == info.get(
                        "date"
                    ) or time.time() - info.get("last_attempt", 0) < min(
                        7200, cooldown * 2 ** min(info.get("failures", 0), 3)
                    ):
                        continue
                    eligible.append(candidate)
            completed = {c.command_name for grade, c in store.contracts()
                         if grade in {"execution_observed", "live_verified"}}
            eligible, validation_cursor = select_validation_batch(
                eligible,
                cursor=validation_cursor,
                priority={
                    c.command_name
                    for _, c in store.contracts()
                    if c.command_name not in completed
                },
            )
            ready = [
                c
                for c in store.candidates()
                if c.phase == CapabilityPhase.NATIVE_VALID
                and not c.gap
                and c.command_name not in completed
                and provider.can_submit(c)
            ]
            reconcilable = [
                p
                for p in store.pending()
                if (p.get("result") or {})
                .get("evidence", {})
                .get("execution_receipt", {})
                .get("capture_window")
                and time.time() - pending_checks.get(p["request_id"], 0) >= cooldown
            ]
            contract_work = execute and any(
                c.command_name not in completed
                and not c.tool.parameters
                and time.time() - contract_attempts.get(c.command_name, 0) >= cooldown
                for _, c in store.contracts()
            )
            if (
                eligible or needs_sdk_generation or (execute and ready) or contract_work or reconcilable
            ) and not suspended:
                op = None
                try:
                    op = PhaseTwoOperator(
                        client, context, sdk, output / ("round-" + uuid.uuid4().hex)
                    )
                    if op.pause():
                        frozen = op.status()
                        context['game_date'] = frozen['game_date']
                        if needs_sdk_generation:
                            from iag.stellaris.execution.native_candidates import NativeCandidateService
                            countries = provider.submission_actor_domain(op)
                            if countries:
                                previous_position = sdk_position
                                generated,sdk_position,new_gaps = sdk_candidates(sdk,world,context,
                                    start=sdk_position,priority={k for k,v in state.items() if v.get('native_valid')},
                                    exclude={c.command_name for c in store.candidates() if c.effect_evidence},
                                    actor_country_id=countries[actor_cursor % len(countries)],
                                    candidate_service=NativeCandidateService(store.recipe),
                                    snapshot_provider=lambda name,actor:provider.candidate_snapshot(name,actor,op,op.status()),
                                    search_state=sdk_search_state)
                                if sdk_position <= previous_position:
                                    actor_cursor += 1
                                for candidate in generated:
                                    remember(candidate)
                                gaps.update(new_gaps)
                                eligible,validation_cursor = select_validation_batch([*generated,*eligible],
                                    cursor=validation_cursor,limit=8)
                            last_source_date = context['game_date']
                        round_start = time.monotonic()
                        if execute:
                            prepare_parameterless_contract(
                                provider,
                                op,
                                attempted=contract_attempts,
                                cooldown=cooldown,
                            )
                            for row in advance_ready_capabilities(
                                broker, provider, op, stopped=lambda: stopped
                            ):
                                append(output / "broker-results.jsonl", row)
                            if provider.native_suspended:
                                raise UncertainEffect(
                                    "Native preparation/submission isolated"
                                )
                        # Do not let discovery consume the effect stage's
                        # budget. Already valid capabilities progress first.
                        validation_start = time.monotonic()
                        for candidate in eligible[:8]:
                            if (
                                stopped
                                or time.monotonic() - validation_start > 8
                                or time.monotonic() - round_start > 15
                            ):
                                break
                            name = candidate["command"]
                            wid = work_id(candidate)
                            try:
                                cap = register_candidate(store, sdk, candidate)
                            except ValueError as error:
                                candidate_states[wid] = {
                                    "terminal_gap": str(error),
                                    "last_attempt": time.time(),
                                }
                                gaps[name] = str(error)
                                continue
                            if cap.phase in {
                                CapabilityPhase.LIVE_VERIFIED,
                                CapabilityPhase.NATIVE_VALID,
                                CapabilityPhase.EXECUTION_OBSERVED,
                                CapabilityPhase.EXECUTION_PENDING,
                                CapabilityPhase.ACCEPTED_UNVERIFIED,
                                CapabilityPhase.INDETERMINATE,
                            }:
                                candidate_states[wid] = {
                                    "native_valid": True,
                                    "candidate_id": cap.candidate_id,
                                }
                                continue
                            bindings = restore_bindings(candidate)
                            rid = "phase2-captured-" + uuid.uuid4().hex
                            row = {
                                "request_id": rid,
                                "candidate": candidate,
                                "validation_world": op.context["world_identity"],
                                "validation_date": op.context["game_date"],
                                "source_capture_is_not_same_state": True,
                                "submitted": False,
                                "paired_capture": False,
                            }
                            append(
                                output / "requests.jsonl", {"event": "started", **row}
                            )
                            pending_native_id = rid
                            result = client.validate_constraint_candidate(
                                request_id=rid,
                                command_name=name,
                                catalog=op.catalog,
                                expected_world=op.context["world_identity"],
                                expected_date=op.context["game_date"],
                                candidate_identity=candidate["identity"],
                                bindings=bindings,
                                country_id=cap.actor_country_id,
                            )
                            append(
                                output / "requests.jsonl",
                                {
                                    "event": "completed",
                                    **row,
                                    "result": result.model_dump(mode="json"),
                                },
                            )
                            pending_native_id = None
                            failures = state.get(name, {}).get("failures", 0)
                            state[name] = {
                                "native_valid": result.native_is_valid is True,
                                "status": result.status,
                                "reason": result.reason,
                                "last_attempt": time.time(),
                                "date": frozen["game_date"],
                                "validator_kind": result.validator_kind,
                                "native_predicate_true": result.native_is_valid is True
                                and result.validator_kind == "native_predicate",
                                "failures": 0
                                if result.native_is_valid
                                else failures + 1,
                            }
                            candidate_states[wid] = dict(
                                state[name], candidate_id=cap.candidate_id
                            )
                            if (
                                result.native_is_valid is True
                                and result.validator_kind == "native_predicate"
                            ):
                                cap = register_candidate(store, sdk, candidate, result)
                                try:
                                    ownership_and_snapshot(world, cap)
                                except (ValueError, OSError) as error:
                                    store.mark_gap(cap.candidate_id, str(error))
                            if result.status == "call_exception":
                                suspended = True
                                provider.native_suspended = True
                                raise UncertainEffect(
                                    "Native exception; further probes suspended"
                                )
                        for pending in reconcilable[:2]:
                            if time.monotonic() - round_start > 15:
                                break
                            provider.reconcile(op, pending)
                            pending_checks[pending["request_id"]] = time.time()
                except (OSError, ValueError, RuntimeError) as error:
                    if (
                        isinstance(error, SessionChanged)
                        or pending_native_id is not None
                        or provider.native_suspended
                    ):
                        suspended = True
                    append(
                        output / "activity.jsonl",
                        {
                            "event": "deferred",
                            "error": str(error),
                            "suspended": suspended,
                        },
                    )
                finally:
                    if op is not None:
                        try:
                            if not provider.native_suspended:
                                op.resume()
                        except (OSError, ValueError, RuntimeError) as error:
                            suspended = True
                            append(
                                output / "activity.jsonl",
                                {
                                    "event": "control_uncertain_stop_native",
                                    "error": str(error),
                                },
                            )
                        finally:
                            op.close()
            write_new(
                output / "checkpoints" / f"{sequence:06d}-{uuid.uuid4().hex}.json",
                {
                    "wall_ns": time.time_ns(),
                    "states": state,
                    "gaps": gaps,
                    "candidate_types": len(candidates),
                    "schema": "ogas.phase2.capture_candidates.checkpoint.v1",
                    "world_identity": context["world_identity"],
                    "sdk_fingerprint": fingerprint,
                    "pending_native_ids": [pending_native_id]
                    if pending_native_id
                    else [],
                    "candidates": candidates,
                    "candidate_states": candidate_states,
                    "sdk_position": sdk_position,
                    "sdk_candidate_positions": sdk_search_state,
                    "actor_cursor": actor_cursor,
                    "validation_cursor": validation_cursor,
                    "contract_attempts": contract_attempts,
                    "pending_checks": pending_checks,
                    "capability_store": str(store_path),
                    "capabilities": store.statistics(),
                    "activation_gaps": provider.activation_gaps,
                    "source_offsets": cursor.offsets,
                    "bytes_read": read,
                    "native_suspended": suspended,
                    "capability_requests_pending": store.pending(),
                    "automatic_execution_enabled": execute,
                },
            )
            sequence += 1
            for _ in range(int(poll * 2)):
                if stopped or (output / "STOP").exists():
                    break
                time.sleep(0.5)
    finally:
        write_new(
            output / "stopped.json",
            {
                "sequence": sequence,
                "native_suspended": suspended,
                "capabilities": store.statistics(),
                "capability_store": str(store_path),
                "capability_requests_pending": store.pending(),
                "uncertain_requests_replayed": False,
                "states": state,
                "pending_native_ids": [pending_native_id] if pending_native_id else [],
            },
        )


def restore_bindings(candidate):
    # JSON arrays are the correct wire form for strict tuple-valued contracts;
    # validating their Python list representation is deliberately rejected.
    return tuple(
        NativeProbeBinding.model_validate_json(json.dumps(row))
        for row in candidate["bindings"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("context", "sdk", "evidence", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--resume-checkpoint", type=Path)
    parser.add_argument("--evidence-report", type=Path, action="append", default=[])
    parser.add_argument("--validation-log", type=Path, action="append", default=[])
    parser.add_argument("--unresolved-report", type=Path, action="append", default=[])
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()
    run(
        NativeRuntimeClient(args.endpoint),
        json.loads(args.context.read_text()),
        json.loads(args.sdk.read_text()),
        args.evidence,
        args.output,
        hours=args.hours,
        resume_checkpoint=args.resume_checkpoint,
        reports=args.evidence_report,
        validation_logs=args.validation_log,
        unresolved_reports=args.unresolved_report,
        execute=not args.validate_only,
    )


if __name__ == "__main__":
    main()
