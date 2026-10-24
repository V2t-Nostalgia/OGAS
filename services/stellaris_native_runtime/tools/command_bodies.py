"""Index bounded native Writer captures for research, never authorize replay.

These are CBin bodies at the exact DummyServer/CreateCommand boundary, not
network frames or the probe's inline memory snapshots. Provenance validation
does not establish current legality, Reader safety, ownership, or effects.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

from incremental_recovered_commands import write_new
from sdk_recovery.emit_ogas import catalog_fingerprint, recovered_command_name
from serialized_command_scope import SCOPE, member_scope

SCHEMA = "iag.stellaris.command_probe.v4"
BODY_LIMIT = 2560
_NATIVE_DUMMY_SERVER_CREATE_CALLER = "stellaris+0x3d525c2"
_EVENT_SCHEMA = "iag.stellaris.command_probe.v4"
CLONE_CHAIN = "reader_update_clone_first_dispatch.v1"


def parse_body_record(event, header, sdk, *, world_identity):
    return _parse_body_record(event, header, sdk, world_identity, catalog_fingerprint(sdk))


def _pointer(value):
    if not isinstance(value, str) or re.fullmatch(r"0x[0-9a-f]+", value) is None:
        return None
    number = int(value, 16)
    return number if number > 0 else None


def _ordered_event(event, class_name, vtable, world_identity, game_date, thread_id):
    return (
        event.get("schema") == _EVENT_SCHEMA
        and event.get("command_type") == class_name
        and event.get("vtable") == f"stellaris+0x{vtable:x}"
        and event.get("world_identity") == world_identity
        and event.get("game_date") == game_date
        and event.get("thread_id") == thread_id
        and type(event.get("sequence")) is int
        and event["sequence"] > 0
        and type(event.get("monotonic_ns")) is int
        and event["monotonic_ns"] >= 0
    )


def correlate_body_reader(
    events,
    *,
    submitted_identity,
    class_name,
    vtable,
    token,
    world_identity,
    game_date,
    submitted_write_member_sha256,
    sdk_fingerprint,
    max_window_ns=30_000_000_000,
):
    """Correlate one submitted object through Writer, Reader, Clone and Execute.

    The request's Writer digest must be obtained independently of these capture
    events. Inferring both digests from the same Creator record proves nothing
    about the submitted request. This is never replay authorization. A successful
    result proves only that the native DummyServer Writer emitted the bounded
    body, the Reader result became a native Update Clone, and that Clone reached
    Execute in the first dispatcher pass after cloning. The overall bound is
    30 seconds by default; submitted-pointer equality is never a link.
    """
    if (
        type(submitted_identity) is not int
        or submitted_identity <= 0
        or not isinstance(class_name, str)
        or not class_name
        or type(vtable) is not int
        or vtable <= 0
        or type(token) is not int
        or not 0 <= token <= 0xFFFF
        or type(world_identity) is not int
        or world_identity <= 0
        or type(game_date) is not int
        or game_date < 0
        or type(max_window_ns) is not int
        or not 0 < max_window_ns <= 60_000_000_000
        or not isinstance(submitted_write_member_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", submitted_write_member_sha256) is None
        or not isinstance(sdk_fingerprint, str)
        or re.fullmatch(r"[0-9a-f]{64}", sdk_fingerprint) is None
    ):
        raise ValueError("Invalid body/Reader correlation context")

    submitted = hex(submitted_identity)
    metadata = {
        "kind": "unresolved",
        "submitted_allocation": submitted,
        "capture_present": False,
    }
    entries = [
        event
        for event in events
        if event.get("phase") == "session_post"
        and _pointer(event.get("command")) == submitted_identity
    ]
    if len(entries) != 1:
        return [], dict(metadata, reason="entry_not_unique")
    entry = entries[0]
    thread_id = entry.get("thread_id")
    if (
        not _ordered_event(
            entry,
            class_name,
            vtable,
            world_identity,
            game_date,
            thread_id,
        )
        or type(thread_id) is not int
        or thread_id <= 0
    ):
        return [], dict(metadata, reason="entry_identity_incomplete")

    window_end_ns = entry["monotonic_ns"] + max_window_ns

    def same_source(event):
        return (
            _ordered_event(
                event,
                class_name,
                vtable,
                world_identity,
                game_date,
                thread_id,
            )
            and entry["sequence"] < event["sequence"]
            and entry["monotonic_ns"] <= event["monotonic_ns"] <= window_end_ns
            and _pointer(event.get("serialized_source_command"))
            == submitted_identity
        )

    body_like = [
        event
        for event in events
        if event.get("phase") in {"serialized_body", "reader_constructed"}
        and _pointer(event.get("serialized_source_command")) == submitted_identity
    ]
    if not body_like:
        return [], dict(metadata, reason="body_reader_capture_absent")
    metadata["capture_present"] = True

    bodies = [
        event
        for event in events
        if event.get("phase") == "serialized_body" and same_source(event)
    ]
    if len(bodies) != 1:
        return [], dict(metadata, reason="writer_body_not_unique", matching_bodies=len(bodies))
    body = bodies[0]
    if (
        _pointer(body.get("command")) != submitted_identity
        or body.get("caller") != _NATIVE_DUMMY_SERVER_CREATE_CALLER
        or body.get("serialized_body_complete") is not True
        or type(body.get("serialized_body_size")) is not int
        or not 2 <= body["serialized_body_size"] <= BODY_LIMIT
        or body.get("serialized_body_token") != token
        or not isinstance(body.get("serialized_body_sdk_fingerprint"), str)
        or re.fullmatch(
            r"[0-9a-f]{64}", body.get("serialized_body_sdk_fingerprint", "")
        )
        is None
    ):
        return [], dict(metadata, reason="writer_body_identity_incomplete")
    encoded = body.get("serialized_body_hex")
    if (
        not isinstance(encoded, str)
        or re.fullmatch(r"[0-9a-f]+", encoded) is None
        or len(encoded) != 2 * body["serialized_body_size"]
    ):
        return [], dict(metadata, reason="writer_body_hex_invalid")
    raw = bytes.fromhex(encoded)
    if int.from_bytes(raw[:2], "little") != token:
        return [], dict(metadata, reason="writer_body_token_mismatch")
    body_sha256 = hashlib.sha256(raw).hexdigest()
    try:
        scoped = member_scope(raw)
    except ValueError:
        return [], dict(metadata, reason="creator_member_scope_incomplete")
    if (scoped['sha256'] != submitted_write_member_sha256
            or body["serialized_body_sdk_fingerprint"] != sdk_fingerprint):
        return [], dict(metadata, reason="request_writer_digest_or_sdk_mismatch")
    if (body.get('serialized_member_scope',SCOPE) != SCOPE
            or body.get('serialized_member_sha256',scoped['sha256']) != scoped['sha256']):
        return [], dict(metadata, reason="probe_member_digest_mismatch")

    readers = [
        event
        for event in events
        if event.get("phase") == "reader_constructed"
        and same_source(event)
        and event["sequence"] > body["sequence"]
        and event["monotonic_ns"] >= body["monotonic_ns"]
    ]
    if len(readers) != 1:
        return [], dict(
            metadata,
            reason="reader_return_not_unique",
            matching_readers=len(readers),
        )
    reader = readers[0]
    reader_allocation = _pointer(reader.get("command"))
    if reader_allocation is None or reader.get("vtable") != body.get("vtable"):
        return [], dict(metadata, reason="reader_return_identity_incomplete")

    rejected = [
        event
        for event in events
        if event.get("phase") == "session_rejected"
        and _pointer(event.get("command")) == submitted_identity
        and entry["sequence"] < event["sequence"]
        and entry["monotonic_ns"] <= event["monotonic_ns"] <= window_end_ns
    ]
    accepted = [
        event
        for event in events
        if event.get("phase") == "session_accepted"
        and _pointer(event.get("command")) == submitted_identity
        and _ordered_event(
            event,
            class_name,
            vtable,
            world_identity,
            game_date,
            thread_id,
        )
        and entry["sequence"] < event["sequence"]
        and entry["monotonic_ns"] <= event["monotonic_ns"] <= window_end_ns
    ]
    if rejected or len(accepted) != 1:
        return [], dict(
            metadata,
            reason="session_result_not_unique_accepted",
            rejected=len(rejected),
            accepted=len(accepted),
        )
    accepted_event = accepted[0]

    if not (entry["sequence"] < body["sequence"] < reader["sequence"] < accepted_event["sequence"]
            and entry["monotonic_ns"] <= body["monotonic_ns"] <= reader["monotonic_ns"]
            <= accepted_event["monotonic_ns"] <= window_end_ns):
        return [], dict(metadata, reason="post_reader_acceptance_order_changed")

    def in_context(event):
        return (_ordered_event(event,class_name,vtable,world_identity,game_date,thread_id)
                and entry["monotonic_ns"] <= event["monotonic_ns"] <= window_end_ns)

    clones = [event for event in events if event.get("phase") == "update_clone" and in_context(event)
              and event.get("caller") == "stellaris+0x3d52427"
              and _pointer(event.get("clone_input")) == reader_allocation
              and _pointer(event.get("clone_output")) == _pointer(event.get("command"))
              and _pointer(event.get("clone_output")) is not None
              and accepted_event["sequence"] < event["sequence"]
              and accepted_event["monotonic_ns"] <= event["monotonic_ns"]]
    if len(clones) != 1:
        return [], dict(metadata,reason="reader_clone_not_unique",matching_clones=len(clones))
    clone = clones[0]
    clone_allocation = _pointer(clone["clone_output"])
    pass_id = clone.get("dispatch_pass_id")
    if type(pass_id) is not int or pass_id <= 0:
        return [], dict(metadata,reason="clone_next_dispatch_pass_missing")

    def reused(phase, field, allocation, first, last):
        # Check all types, not just this Command. An address reused for another
        # class is still reuse. Incomplete ordering cannot prove the absence.
        return any(event.get("phase") == phase
                   and _pointer(event.get(field)) == allocation
                   and (type(event.get("sequence")) is not int
                        or first < event["sequence"] < last) for event in events)

    if reused("reader_constructed","command",reader_allocation,reader["sequence"],clone["sequence"]):
        return [], dict(metadata,reason="reader_identity_reused_before_clone")
    passes = [event for event in events if event.get("phase") == "dispatch_pass_begin"
              and event.get("schema") == _EVENT_SCHEMA
              and event.get("world_identity") == world_identity and event.get("game_date") == game_date
              and event.get("thread_id") == thread_id and event.get("dispatch_pass_id") == pass_id
              and type(event.get("dispatch_pass_id")) is int
              and event.get("caller") == "stellaris+0x3ca8300"
              and type(event.get("sequence")) is int and event["sequence"] > clone["sequence"]
              and type(event.get("monotonic_ns")) is int
              and clone["monotonic_ns"] <= event["monotonic_ns"] <= window_end_ns]
    if len(passes) != 1:
        return [], dict(metadata,reason="first_dispatch_pass_not_unique",matching_passes=len(passes))
    dispatch_pass = passes[0]
    executions = [event for event in events if event.get("phase") == "execute_sync" and in_context(event)
                  and _pointer(event.get("command")) == clone_allocation
                  and event.get("caller") == "stellaris+0x3ca891d"
                  and dispatch_pass["sequence"] < event["sequence"]
                  and dispatch_pass["monotonic_ns"] <= event["monotonic_ns"]]
    if len(executions) != 1:
        return [], dict(metadata,reason="clone_execution_not_unique",matching_executions=len(executions))
    execution = executions[0]
    if type(execution.get("dispatch_pass_id")) is not int or execution.get("dispatch_pass_id") != pass_id:
        return [], dict(metadata,reason="execution_not_in_first_dispatch_pass")
    if reused("update_clone","clone_output",clone_allocation,clone["sequence"],execution["sequence"]):
        return [], dict(metadata,reason="clone_identity_reused_before_execution")
    validations = [event for event in events if event.get("phase") == "dispatcher_validated" and in_context(event)
                   and _pointer(event.get("command")) == clone_allocation
                   and event.get("dispatch_pass_id") == pass_id
                   and event.get("caller") == "stellaris+0x3ca841f"
                   and dispatch_pass["sequence"] < event["sequence"] < execution["sequence"]
                   and dispatch_pass["monotonic_ns"] <= event["monotonic_ns"] <= execution["monotonic_ns"]
                   and type(event.get("dispatcher_is_valid")) is bool]

    correlation = {
        "kind": "body_reader_identity",
        "chain_revision": CLONE_CHAIN,
        "capture_present": True,
        "capture_provenance": "native_dummy_server_writer",
        "session_outcome": "accepted",
        "submitted_allocation": submitted,
        "scope": SCOPE,
        "submitted_write_member_sha256": submitted_write_member_sha256,
        "creator_member_sha256": scoped['sha256'],
        "body_sha256": body_sha256,
        "body_size": body["serialized_body_size"],
        "body_token": token,
        "body_sdk_fingerprint": body["serialized_body_sdk_fingerprint"],
        "class_name": class_name,
        "creator_return_allocation": hex(reader_allocation),
        "creator_return_vtable": reader["vtable"],
        "clone_input_allocation": hex(reader_allocation),
        "clone_output_allocation": hex(clone_allocation),
        "execution_allocation": hex(clone_allocation),
        "dispatch_pass_id": pass_id,
        "first_pass_after_clone": True,
        "no_reuse_inside_links": True,
        "dispatcher_is_valid": validations[0]["dispatcher_is_valid"] if len(validations) == 1 else None,
        "dispatcher_validation_records": len(validations),
        "thread_id": thread_id,
        "world_identity": world_identity,
        "game_date": game_date,
        "entry_sequence": entry["sequence"],
        "body_sequence": body["sequence"],
        "reader_sequence": reader["sequence"],
        "clone_sequence": clone["sequence"],
        "pass_begin_sequence": dispatch_pass["sequence"],
        "execution_sequence": execution["sequence"],
        "accepted_sequence": accepted_event["sequence"],
        "entry_monotonic_ns": entry["monotonic_ns"],
        "body_monotonic_ns": body["monotonic_ns"],
        "reader_monotonic_ns": reader["monotonic_ns"],
        "clone_monotonic_ns": clone["monotonic_ns"],
        "pass_begin_monotonic_ns": dispatch_pass["monotonic_ns"],
        "execution_monotonic_ns": execution["monotonic_ns"],
        "accepted_monotonic_ns": accepted_event["monotonic_ns"],
        "post_window_ns": execution["monotonic_ns"] - entry["monotonic_ns"],
    }
    selected = sorted(
        (entry, body, reader, accepted_event, clone, dispatch_pass, *validations, execution),
        key=lambda event: event["sequence"],
    )
    return selected, correlation


def _parse_body_record(event, header, sdk, world_identity, fingerprint):
    if (header.get("kind") != "probe_started" or header.get("schema") != SCHEMA
            or header.get("build_id") != sdk["build_id"]
            or header.get("sdk_fingerprint") != fingerprint
            or header.get("serialized_body_capture_enabled") is not True
            or type(header.get("pid")) is not int or header["pid"] <= 0):
        raise ValueError("body_capture_header_identity_mismatch")
    if (event.get("schema") != SCHEMA or event.get("kind") != "command"
            or event.get("phase") != "serialized_body"
            or type(world_identity) is not int or world_identity <= 0
            or event.get("world_identity") != world_identity
            or event.get("serialized_body_sdk_fingerprint") != fingerprint):
        raise ValueError("body_capture_world_or_sdk_mismatch")
    matches = [(i, c) for i, c in enumerate(sdk["commands"]) if type(event.get("serialized_body_token")) is int
               and c["token"] == event["serialized_body_token"]
               and c["class"] == event.get("command_type")
               and event.get("vtable") == f"stellaris+0x{c['vtable']:x}"]
    if len(matches) != 1:
        raise ValueError("body_capture_token_type_or_vtable_mismatch")
    index, command = matches[0]
    size, encoded = event.get("serialized_body_size"), event.get("serialized_body_hex")
    if (type(size) is not int or not 2 <= size <= BODY_LIMIT
            or event.get("serialized_body_complete") is not True
            or not isinstance(encoded, str) or not re.fullmatch(r"[0-9a-f]+", encoded)
            or len(encoded) != 2*size):
        raise ValueError("body_capture_incomplete_or_outside_budget")
    source = event.get("serialized_source_command")
    if (not isinstance(source, str) or not re.fullmatch(r"0x[0-9a-f]+", source)
            or int(source, 16) == 0 or source != event.get("command")
            or event.get("caller") != "stellaris+0x3d525c2"):
        raise ValueError("body_capture_not_native_dummy_server_boundary")
    for field in ("sequence", "monotonic_ns", "thread_id", "game_date"):
        if type(event.get(field)) is not int or event[field] < 0:
            raise ValueError("body_capture_invalid_"+field)
    raw = bytes.fromhex(encoded)
    if int.from_bytes(raw[:2], "little") != command["token"]:
        raise ValueError("body_capture_wire_token_mismatch")
    inline = bytes.fromhex(event.get("known_command_hex", ""))
    countries = []
    # Report explicit Country references, without inventing an actor for
    # actorless or multi-country Commands. No country ID is special here.
    for field in command.get("population_fields", command.get("fields", [])):
        offset = field.get("linux_off")
        if (field.get("kind") == "ref" and field.get("ref") == "CCountry"
                and type(offset) is int and offset >= 28 and offset+4 <= len(inline)):
            reference = int.from_bytes(inline[offset:offset+4], "little")
            if reference != 0xFFFFFFFF:
                countries.append({"field": field["name"], "full_reference": reference,
                                  "source": "exact_sdk_inline_country_field"})
    frames = event.get("first_seen_stack", [])
    # Only positively identify the recovered AI posting callsite. Other
    # callers are unknown, not automatically UI or authorized user intent.
    producer = "ai" if "stellaris+0x26fddc5" in frames else "unknown"
    return {"schema": "ogas.native_command_body.capture.v1", "build_id": sdk["build_id"],
            "sdk_fingerprint": fingerprint, "process_id": header["pid"],
            "world_identity": world_identity, "game_date": event["game_date"],
            "sequence": event["sequence"], "monotonic_ns": event["monotonic_ns"],
            "thread_id": event["thread_id"], "source_command": source,
            "command_name": recovered_command_name(command, index), "class_name": command["class"],
            "token": command["token"], "body_size": size, "body_hex": encoded,
            "body_sha256": hashlib.sha256(raw).hexdigest(), "producer": producer,
            "country_references": countries, "producer_stack": frames,
            "native_is_valid": None, "replay_authorized": False,
            "dropped_before": event.get("dropped_before"),
            "writer_dropped_before": event.get("writer_dropped_before")}


def index_capture(paths, sdk, *, world_identity, max_bytes=32*1024**2):
    """Hash each consumed raw prefix; partial scans never claim full coverage."""
    if not 0 < max_bytes <= 128*1024**2:
        raise ValueError("Body index read budget outside bounds")
    records, gaps, sources = [], [], []
    fingerprint = catalog_fingerprint(sdk)
    remaining, complete = max_bytes, True
    for path in sorted(set(map(Path, paths))):
        header, consumed, digest = None, 0, hashlib.sha256()
        with path.open("rb") as stream:
            while remaining:
                offset = consumed
                line = stream.readline(min(65536, remaining))
                if not line:
                    break
                consumed += len(line)
                remaining -= len(line)
                digest.update(line)
                if not line.endswith(b"\n"):
                    complete = False
                    continue
                try:
                    event = json.loads(line)
                    if event.get("kind") == "probe_started":
                        header = event
                    elif event.get("phase") == "serialized_body":
                        record = _parse_body_record(event, header or {}, sdk, world_identity, fingerprint)
                        records.append(record | {"source_path": str(path), "source_offset": offset,
                                                "source_line_sha256": hashlib.sha256(line).hexdigest()})
                except (ValueError, TypeError, KeyError, AttributeError) as error:
                    complete = False
                    gaps.append({"path": str(path), "offset": offset, "reason": str(error),
                                 "line_sha256": hashlib.sha256(line).hexdigest()})
            if stream.read(1):
                complete = False
        sources.append({"path": str(path), "bytes_read": consumed, "prefix_sha256": digest.hexdigest()})
        if not remaining:
            break
    coverage = {}
    for record in records:
        coverage.setdefault(record["command_name"], {"body_count": 0, "distinct_bodies": set(), "sources": {}})
        entry = coverage[record["command_name"]]
        entry["body_count"] += 1
        entry["distinct_bodies"].add(record["body_sha256"])
        entry["sources"][record["producer"]] = entry["sources"].get(record["producer"], 0)+1
    for entry in coverage.values():
        entry["distinct_bodies"] = len(entry["distinct_bodies"])
    return {"schema": "ogas.native_command_body.index.v1", "records": records, "gaps": gaps,
            "sources": sources, "coverage": coverage, "scan_complete": complete,
            "native_calls": 0, "replay_authorized": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--capture", type=Path, action="append", required=True)
    parser.add_argument("--world", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-bytes", type=int, default=32*1024**2)
    args = parser.parse_args()
    sdk = json.loads(args.sdk.read_text())
    result = index_capture(args.capture, sdk, world_identity=args.world, max_bytes=args.max_bytes)
    write_new(args.output, result)
    print(json.dumps({"output": str(args.output), "types": len(result["coverage"]),
                      "bodies": len(result["records"]), "gaps": len(result["gaps"]),
                      "scan_complete": result["scan_complete"]}))


if __name__ == "__main__":
    main()
