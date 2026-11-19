"""Index bounded native Writer captures for research, never authorize replay.

These are CBin bodies at the exact DummyServer/CreateCommand boundary, not
network frames or the probe's inline memory snapshots. Provenance validation
does not establish current legality, Reader safety, ownership, or effects.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from incremental_recovered_commands import write_new
from sdk_recovery.emit_ogas import catalog_fingerprint, recovered_command_name

from iag.stellaris.execution.native_command_evidence import (  # noqa: F401
    CLONE_CHAIN,
    correlate_body_reader,
    native_capture_callers,
)

SCHEMA = "iag.stellaris.command_probe.v4"
BODY_LIMIT = 2560
_EVENT_SCHEMA = "iag.stellaris.command_probe.v4"


def parse_body_record(event, header, sdk, *, world_identity):
    return _parse_body_record(event, header, sdk, world_identity, catalog_fingerprint(sdk))


def _parse_body_record(event, header, sdk, world_identity, fingerprint):
    callers = native_capture_callers(sdk['build_id'])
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
            or event.get("caller") != callers['body']):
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
    producer = ("ai" if sdk['build_id'] == '121ecb516cbc5f1d39917fbcc36620534384e2c2'
                and "stellaris+0x26fddc5" in frames else "unknown")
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
