"""Compile signature families from a historical seed sample, not an inventory.

The input is the Architect's three-column TSV (receiver, method, arguments).
Grouping signatures is not an ABI recovery, purity verdict or Command mapping.
Unbound argument sources remain explicit gaps instead of invented ownership.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from collections import Counter


def split_arguments(value: str) -> tuple[str, ...]:
    """Split C++ types without splitting nested template/function arguments."""
    if not value.strip():
        return ()
    stack, result, start = [], [], 0
    pairs = {">":"<", ")":"(", "]":"["}
    for index, char in enumerate(value):
        if char in "<([":
            stack.append(char)
        elif char in pairs:
            if not stack or stack.pop() != pairs[char]:
                raise ValueError("Unbalanced C++ argument type")
        elif char == "," and not stack:
            result.append(value[start:index].strip())
            start = index+1
    if stack:
        raise ValueError("Unbalanced C++ argument type")
    result.append(value[start:].strip())
    if any(not item for item in result):
        raise ValueError("Empty C++ argument type")
    return tuple(" ".join(item.split()) for item in result)


def argument_requirement(argument: str) -> dict:
    """Describe the declared type, not an unproved runtime acquisition recipe."""
    if argument == "CString*":
        return {"role":"native_reason_output", "binding_status":"native_lifecycle_unverified"}
    if argument in {"CCountry const*", "CCountry*", "CCountry const&", "CCountry&", "TPdxRef<CCountry>"}:
        return {"role":"explicit_country_input", "binding_status":"country_role_and_reference_binding_required"}
    if argument in {"CEventScope&", "CEventScope const&"}:
        return {"role":"native_scope_input", "binding_status":"native_scope_construction_required"}
    if argument in {"bool", "int", "unsigned int"}:
        return {"role":"scalar_input", "binding_status":"producer_or_native_semantics_required"}
    return {"role":"typed_input", "binding_status":"native_object_or_value_source_required"}


def compile_inventory(raw: bytes, *, build_id: str, sdk_fingerprint: str, source: str) -> dict:
    if not build_id or not sdk_fingerprint:
        raise ValueError("Static inventory requires exact build and SDK identity")
    if len(raw) > 1024**2:
        raise ValueError("Predicate inventory exceeds one MiB")
    families, entries, seen, rejected, dropped = {}, [], set(), [], []
    for line, row in enumerate(csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter="\t"),1):
        if len(row) != 3 or not row[0].strip() or not row[1].strip():
            raise ValueError(f"Invalid predicate TSV row {line}")
        receiver, method = row[0].strip(), row[1].strip()
        if "::$_" in row[2] or "::operator()" in row[2]:
            dropped.append({"source_line":line,"input":row,
                "reason":"architect_seed_regex_artifact_dropped_not_normalized"})
            continue
        try:
            arguments = split_arguments(row[2])
        except ValueError as error:
            rejected.append({"source_line":line,"input":row,"reason":str(error),"native_callable":False})
            continue
        signature = f"{receiver}::{method}({', '.join(arguments)})"
        if signature in seen:
            raise ValueError(f"Duplicate predicate signature at row {line}")
        seen.add(signature)
        key = f"{method}({', '.join(arguments)})"
        family = families.setdefault(key, {"method":method,"arguments":list(arguments),
            "requirements":[argument_requirement(value) for value in arguments],"predicates":[],
            "binding_status":"static_only_unverified", "purity":"unmeasured"})
        hybrid = "FleetOrderButton" in receiver
        entry = {"receiver":receiver,"method":method,"arguments":list(arguments),
            "signature":signature,"source_line":line,"gui_hybrid":hybrid,
            "command_mapping_status":"not_recovered", "native_callable":False}
        family["predicates"].append(entry)
        entries.append(entry)
    if not entries:
        raise ValueError("Empty predicate inventory")
    return {"schema":"ogas.native_affordance.static_inventory.v1",
        "build_id":build_id,"sdk_fingerprint":sdk_fingerprint,
        "input":{"path":source,"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)},
        "input_role":"historical_name_regex_seed_sample_not_predicate_inventory",
        "statistics":{"input_rows":len(entries)+len(rejected)+len(dropped),"predicates":len(entries),
            "dropped_seed_artifacts":len(dropped),
            "rejected_rows":len(rejected),"receivers":len({item['receiver'] for item in entries}),
            "signature_families":len(families),
            "reason_output_predicates":sum("CString*" in item['arguments'] for item in entries),
            "explicit_country_predicates":sum(any(argument_requirement(arg)['role'] == 'explicit_country_input'
                for arg in item['arguments']) for item in entries),
            "gui_hybrid_predicates":sum(item['gui_hybrid'] for item in entries),
            "methods":dict(sorted(Counter(item['method'] for item in entries).items()))},
        "families":dict(sorted(families.items())),"rejected_rows":rejected,"dropped_rows":dropped,
        "native_calls":0,"production_promotions":0,
        "unresolved":["ELF signature/RVA verification", "object source and argument-role recovery",
            "predicate-to-producer-to-Command edges", "producer value attestation and token-path mapping",
            "enumerator lifecycle and side effects", "per-family native purity and cost",
            "no_player_affordance classification (absence of a mapping is not evidence)"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predicates",type=Path,required=True)
    parser.add_argument("--build-id",required=True)
    parser.add_argument("--sdk-fingerprint",required=True)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    result = compile_inventory(args.predicates.read_bytes(),build_id=args.build_id,
        sdk_fingerprint=args.sdk_fingerprint,source=str(args.predicates))
    with args.output.open("x",encoding="utf-8") as stream:
        json.dump(result,stream,indent=2)
    print(json.dumps(result['statistics']))


if __name__ == "__main__":
    main()
