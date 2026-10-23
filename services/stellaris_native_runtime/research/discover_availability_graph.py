"""Bounded exact-ELF predicate/producer/Command map, not an execution gate.

Roots are native IsValid entries and verified Session/AI-post xrefs, never a
seed list of predicate names. Decision-result use is retained as evidence;
reachability is not control dependence, purity, or a necessary precondition.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import deque
from pathlib import Path

sys.path[:0] = [
    str(Path(__file__).resolve().parents[1] / "tools"),
    str(Path(__file__).resolve().parents[1] / "tools/sdk_recovery"),
]
from discover_command_producers import function_evidence
from sdk_recovery.callsite_arguments import recover_callsites
from sdk_recovery.emit_ogas import catalog_fingerprint, recovered_command_name
from sdk_recovery.linux_elf import ElfImage


def conditional_return_use(instructions, call_rva):
    """Positive evidence of result consumption, not a guessed bool signature."""
    index = next(
        (n for n, row in enumerate(instructions) if row["rva"] == call_rva), None
    )
    if index is None:
        return None
    for row in instructions[index + 1 : index + 4]:
        if row["mnemonic"] == "test" and row["operands"] in (
            "al, al",
            "eax, eax",
            "rax, rax",
        ):
            return {
                "rva": row["rva"],
                "bytes": row["bytes"],
                "operation": row["operands"],
                "return_kind": "byte_condition"
                if row["operands"] == "al, al"
                else "nonzero_value_condition",
            }
        if row["mnemonic"] in ("call", "jmp", "ret") or row["mnemonic"].startswith("j"):
            break
    return None


def bounded_paths(root, lookup, *, depth=3, limit=80, cutoff=None):
    queue, seen, functions, edges, gaps = deque([(root, ())]), set(), [], [], []
    while queue and len(seen) < limit:
        rva, path = queue.popleft()
        if rva in seen:
            continue
        seen.add(rva)
        node = lookup(rva)
        functions.append(rva)
        route = (*path, rva)
        if node.get("truncated"):
            gaps.append({"rva": rva, "reason": "bounded_function_decode_incomplete"})
        for call in node.get("calls", []):
            if cutoff is not None and rva == root and call["call_rva"] >= cutoff:
                continue
            target = call.get("target_rva")
            evidence = dict(call, caller_rva=rva, path=list(route))
            evidence["return_use"] = conditional_return_use(
                node.get("instructions", []), call["call_rva"]
            )
            edges.append(evidence)
            if target is None:
                gaps.append(
                    {"rva": call["call_rva"], "reason": "unresolved_indirect_call"}
                )
                continue
            name = call.get("target", "")
            # Native C*/N* logic only. Excluded/library edges stay in the graph.
            if (
                len(route) <= depth
                and name.startswith(("C", "N", "non-virtual thunk for C"))
                and "ctor}" not in name
            ):
                queue.append((target, route))
    if queue:
        gaps.append({"rva": root, "reason": "root_function_budget_exhausted"})
    return {
        "root_rva": root,
        "functions": functions,
        "edges": edges,
        "gaps": gaps,
        "depth": depth,
        "function_limit": limit,
    }


def build_map(sdk, roots, walks, constructor_classes, method_classes):
    commands = {
        command["class"]: {
            "command": recovered_command_name(command, index),
            "class": command["class"],
            "is_valid_rva": command.get("is_valid"),
            "producer_routes": [],
            "predicate_edges": [],
            "mapping_status": "unresolved_not_no_player_affordance",
        }
        for index, command in enumerate(sdk["commands"])
    }
    predicates = {}
    for root in roots:
        walk = walks[root["key"]]
        classes = set(root.get("command_classes", []))
        for edge in walk["edges"]:
            classes.update(constructor_classes.get(edge.get("target_rva"), ()))
            classes.update(method_classes.get(edge.get("target_rva"), ()))
        decision_edges = [
            edge
            for edge in walk["edges"]
            if edge["return_use"] is not None
            and edge.get("target_rva")
            and not any(
                word in edge.get("target", "")
                for word in ("View::", "Button::", "Entry::")
            )
        ]
        for edge in decision_edges:
            item = predicates.setdefault(
                edge["target_rva"],
                {
                    "rva": edge["target_rva"],
                    "name": edge["target"],
                    "classification": "non_gui_decision_candidate",
                    "runtime_purity": "unmeasured",
                    "incoming": [],
                },
            )
            item["incoming"].append(
                {
                    "root_kind": root["kind"],
                    "root_rva": root["rva"],
                    "command_classes": sorted(classes),
                    "call_rva": edge["call_rva"],
                    "path": edge["path"],
                    "return_use": edge["return_use"],
                    "necessity": "UNKNOWN",
                }
            )
        for cls in classes & commands.keys():
            item = commands[cls]
            item["producer_routes"].append(
                {
                    "kind": root["kind"],
                    "rva": root["rva"],
                    "name": root["name"],
                    "submit_rva": root.get("submit_rva"),
                    "gaps": walk["gaps"],
                }
            )
            item["predicate_edges"].extend(
                {
                    "predicate_rva": edge["target_rva"],
                    "name": edge["target"],
                    "root_rva": root["rva"],
                    "call_rva": edge["call_rva"],
                    "path": edge["path"],
                    "root_kind": root["kind"],
                    "necessity": "UNKNOWN",
                }
                for edge in decision_edges
            )
            if item["predicate_edges"]:
                item["mapping_status"] = "bounded_decision_call_evidence"
    return list(commands.values()), list(predicates.values())


def producer_attestations(sdk, roots):
    kinds = {}
    for root in roots:
        kinds.setdefault(root["rva"], set()).add(root["kind"])
    rows = []
    for command in sdk["commands"]:
        for field in command.get("population_fields", []):
            if not field.get("enum_type"):
                continue
            evidence = {}
            for item in field.get("callsite_parameter_evidence", []):
                if item.get("dereferenced"):
                    continue
                key = (item["caller_rva"], item["call_rva"], item["parameter_register"])
                evidence[key] = dict(
                    item, root_kinds=sorted(kinds.get(item["caller_rva"], ()))
                )
            values = list(evidence.values())
            rows.append(
                {
                    "command_class": command["class"],
                    "field": field["name"],
                    "token_path": [0x41, field["token"]],
                    "enum_type": field["enum_type"],
                    "literal_values": sorted(
                        {
                            item["literal"]["value"]
                            for item in values
                            if item.get("literal") is not None
                        }
                    ),
                    "evidence": values,
                    "dynamic_sources": [
                        item for item in values if item.get("literal") is None
                    ],
                    "purpose": "attested_first_ordering_only_not_an_admission_gate",
                }
            )
    return rows


def collection_loop_candidates(functions):
    """Retain loop/typed-DB evidence, not a callable enumerator ABI claim."""
    rows = []
    for function in functions:
        instructions = function.get("instructions", [])
        for branch in instructions:
            target = branch.get("target_rva")
            if not (
                branch["mnemonic"].startswith("j")
                and isinstance(target, int)
                and target < branch["rva"]
            ):
                continue
            region = [
                row for row in instructions if target <= row["rva"] <= branch["rva"]
            ]
            decisions = [
                call
                for call in function.get("calls", [])
                if target <= call["call_rva"] <= branch["rva"]
                and conditional_return_use(instructions, call["call_rva"]) is not None
            ]
            databases = [
                {"instruction_rva": row["rva"], **ref}
                for row in region
                for ref in row.get("rip_references", [])
                if "TPdxRef<" in ref["symbol"] and "::_pDatabase" in ref["symbol"]
            ]
            if decisions and databases:
                rows.append(
                    {
                        "function_rva": function["rva"],
                        "function": function["name"],
                        "loop_begin": target,
                        "loop_end": branch["rva"],
                        "typed_databases": databases,
                        "decision_calls": decisions,
                        "classification": "typed_collection_loop_candidate",
                        "binding_status": "enumerator_ABI_lifecycle_and_target_join_not_qualified",
                    }
                )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--gap-classes", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--depth", type=int, default=3)
    parser.add_argument("--per-root-functions", type=int, default=80)
    args = parser.parse_args()
    if not 1 <= args.depth <= 5 or not 8 <= args.per_root_functions <= 160:
        raise ValueError("Invalid bounded graph budget")
    image = ElfImage(args.binary)
    sdk = json.loads(args.sdk.read_text())
    if (
        image.build_id != sdk["build_id"]
        or hashlib.sha256(image.data).hexdigest() != sdk["sha256"]
    ):
        raise ValueError("SDK and exact ELF identity mismatch")
    args.output.mkdir(parents=True, exist_ok=False)
    cache = {}

    def function(rva):
        if rva not in cache:
            symbol = image.by_address.get(rva)
            cache[rva] = (
                function_evidence(image, symbol, limit=16384)
                if symbol and symbol["type"] == "STT_FUNC"
                else {"rva": rva, "calls": [], "instructions": [], "complete": False}
            )
            cache[rva]["truncated"] = not cache[rva].get(
                "complete_linear_decode", False
            )
        return cache[rva]

    post_targets = {
        entry["rva"]
        for name, entry in sdk["functions"].items()
        if name.startswith("PostCommandToSession(")
    }
    ai_targets = {
        s["rva"]
        for s in image.symbols
        if s["type"] == "STT_FUNC" and "AddAICommandForPosting" in s["raw"]
    }
    xrefs = recover_callsites(image, post_targets | ai_targets, include_tail_calls=True)
    constructor_classes = {}
    method_classes = {}
    for call in sdk.get("constructor_callsites", []):
        if not call.get("instruction_verified") or not call.get("constructor_rva"):
            continue
        name = image.target_name(call["constructor_rva"])
        cls = name.split("::{", 1)[0]
        if any(command["class"] == cls for command in sdk["commands"]):
            constructor_classes.setdefault(call["constructor_rva"], set()).add(cls)
    for command in sdk["commands"]:
        method_classes.setdefault(command.get("is_valid"), set()).add(command["class"])
    roots = []
    for command in sdk["commands"]:
        if command.get("is_valid"):
            roots.append(
                {
                    "key": f"validator:{command['class']}",
                    "kind": "command_is_valid",
                    "rva": command["is_valid"],
                    "name": image.target_name(command["is_valid"]),
                    "command_classes": [command["class"]],
                }
            )
    for call in xrefs:
        if call.get("instruction_verified"):
            roots.append(
                {
                    "key": f"producer:{call['call_rva']}",
                    "kind": "ai_post_producer"
                    if call["constructor_rva"] in ai_targets
                    else "session_post_producer",
                    "rva": call["caller_rva"],
                    "name": call["caller"],
                    "submit_rva": call["call_rva"],
                    "edge_kind": call.get("edge_kind"),
                }
            )
    walks = {
        root["key"]: bounded_paths(
            root["rva"],
            function,
            depth=args.depth,
            limit=args.per_root_functions,
            cutoff=root.get("submit_rva"),
        )
        for root in roots
    }
    commands, predicates = build_map(
        sdk, roots, walks, constructor_classes, method_classes
    )
    attested = producer_attestations(sdk, roots)
    enumerators = collection_loop_candidates(cache.values())
    gaps = json.loads(args.gap_classes.read_text())
    gameplay = set(gaps["gameplay"])
    outscope = set(gaps["session"]) | set(gaps["script"])
    eligible = [item for item in commands if item["command"] not in outscope]
    gap_rows = [item for item in commands if item["command"] in gameplay]
    summary = {
        "schema": "ogas.native_affordance.call_graph.v1",
        "build_id": image.build_id,
        "sdk_fingerprint": catalog_fingerprint(sdk),
        "elf_sha256": sdk["sha256"],
        "seed_table_used": False,
        "max_depth": args.depth,
        "per_root_functions": args.per_root_functions,
        "roots": len(roots),
        "verified_post_producer_sites": sum(
            root["kind"] != "command_is_valid" for root in roots
        ),
        "decoded_functions": len(cache),
        "decision_candidates": len(predicates),
        "command_types": len(commands),
        "mapped_types": sum(bool(item["predicate_edges"]) for item in commands),
        "scope_eligible_types": len(eligible),
        "scope_eligible_mapped": sum(
            bool(item["predicate_edges"]) for item in eligible
        ),
        "architect_gameplay_gap_types": len(gap_rows),
        "architect_gameplay_gap_mapped": sum(
            bool(item["predicate_edges"]) for item in gap_rows
        ),
        "enumerator_loop_candidates": len(enumerators),
        "native_calls": 0,
        "promotions": 0,
        "limits": [
            "Reachability is not necessity or a proved boolean predicate",
            "Session-post roots include GUI and non-GUI producers; unknown classes remain unresolved",
            "No purity or runtime-call ABI qualification",
            "Unresolved indirect edges and depth/function budgets retained",
            "Missing map is not no_player_affordance; no negative classification from absence",
        ],
    }
    for name, value in (
        ("summary.json", summary),
        ("roots.json", roots),
        ("walks.json", walks),
        ("functions.json", list(cache.values())),
        ("command-map.json", commands),
        ("predicates.json", predicates),
        ("producer-attestation.json", attested),
        ("enumerator-candidates.json", enumerators),
        ("post-xrefs.json", xrefs),
    ):
        with (args.output / name).open("x") as stream:
            json.dump(value, stream, indent=2)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
