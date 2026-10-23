"""Bounded null-object write witnesses. Informational only, never admission.

A hazard candidate needs both a traced null-object write in Execute and a
same-null-object non-null-only return in IsValid (or an exact constant true).
Unmodelled instructions, indirect calls, and exhausted bounds remain unknown.
No absence-of-evidence result is promoted to a safety guarantee.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from capstone import CS_AC_WRITE
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG

sys.path[:0] = [
    str(Path(__file__).resolve().parents[1] / "tools"),
    str(Path(__file__).resolve().parents[1] / "tools/sdk_recovery"),
]
from discover_command_producers import function_evidence
from sdk_recovery.emit_ogas import catalog_fingerprint, recovered_command_name
from sdk_recovery.linux_elf import ElfImage, register


class NullFlow:
    """Small may-flow interpreter; not a general C++ verifier."""

    def __init__(self, image, *, depth=3, states=192, functions=64):
        self.image, self.depth, self.states, self.function_limit = (
            image,
            depth,
            states,
            functions,
        )
        self.cache = {}

    def decode(self, rva):
        if rva not in self.cache:
            symbol = self.image.by_address.get(rva)
            if (
                not symbol
                or symbol["type"] != "STT_FUNC"
                or not 0 < symbol["size"] <= 8192
            ):
                self.cache[rva] = (None, [], {})
            else:
                instructions = self.image.instructions(symbol, 8192)
                self.cache[rva] = (
                    symbol,
                    instructions,
                    {i.address: n for n, i in enumerate(instructions)},
                )
        return self.cache[rva]

    def trace(self, rva, seeds=None, *, remaining=None, path=(), budget=None):
        remaining = self.depth if remaining is None else remaining
        budget = {"functions": set(), "gaps": []} if budget is None else budget
        result = {
            "returns": set(),
            "writes": [],
            "nonnull_only": [],
            "gaps": budget["gaps"],
        }
        if (
            remaining < 0
            or rva in path
            or len(budget["functions"]) >= self.function_limit
        ):
            budget["gaps"].append(
                {"rva": rva, "reason": "depth_recursion_or_function_budget"}
            )
            return result
        budget["functions"].add(rva)
        symbol, code, index = self.decode(rva)
        if symbol is None or not code or sum(i.size for i in code) != symbol["size"]:
            budget["gaps"].append({"rva": rva, "reason": "missing_or_bounded_function"})
            return result
        queue = [(0, dict(seeds or {}))]
        seen = set()
        count = 0
        route = (*path, rva)
        while queue and count < self.states:
            position, regs = queue.pop()
            if position >= len(code):
                continue
            key = (position, tuple(sorted(regs.items())))
            if key in seen:
                continue
            seen.add(key)
            count += 1
            i = code[position]
            ops = i.operands
            next_position = position + 1
            reg = lambda operand: register(i.reg_name(operand.reg))
            value = None
            if i.mnemonic == "ret":
                if regs.get("rax"):
                    result["returns"].add(regs["rax"])
                continue
            if i.mnemonic in ("call", "jmp"):
                target = ops[0].imm if ops and ops[0].type == X86_OP_IMM else None
                if i.mnemonic == "jmp" and target in index:
                    queue.append((index[target], dict(regs)))
                    continue
                if target is None:
                    budget["gaps"].append(
                        {"rva": i.address, "reason": "indirect_call_or_jump"}
                    )
                    summary = {"returns": set(), "writes": []}
                else:
                    summary = self.trace(
                        target,
                        {
                            r: v
                            for r, v in regs.items()
                            if r in {"rdi", "rsi", "rdx", "rcx", "r8", "r9"}
                        },
                        remaining=remaining - 1,
                        path=route,
                        budget=budget,
                    )
                result["writes"].extend(summary["writes"])
                if i.mnemonic == "jmp":
                    result["returns"].update(summary["returns"])
                    continue
                # An exact pointer-nonzero -> setne -> return suffix is a
                # positive witness that this returned null object is accepted.
                suffix = code[position + 1 : position + 9]
                if (
                    len(suffix) >= 3
                    and suffix[0].mnemonic == "test"
                    and suffix[0].op_str == "rax, rax"
                    and suffix[1].mnemonic == "setne"
                    and suffix[1].op_str == "al"
                ):
                    for pointer in summary["returns"]:
                        if pointer[0] == "null":
                            result["nonnull_only"].append(
                                {
                                    "getter_rva": target,
                                    "call_rva": i.address,
                                    "null_symbol": pointer[1],
                                    "offset": pointer[2],
                                    "test_rva": suffix[0].address,
                                    "setne_rva": suffix[1].address,
                                    "suffix_reaches_return": all(
                                        x.mnemonic not in {"call", "jmp"}
                                        and not x.mnemonic.startswith("j")
                                        for x in suffix[
                                            : next(
                                                (
                                                    n + 1
                                                    for n, x in enumerate(suffix)
                                                    if x.mnemonic == "ret"
                                                ),
                                                0,
                                            )
                                        ]
                                    )
                                    and any(x.mnemonic == "ret" for x in suffix),
                                }
                            )
                preserved = {
                    r: v
                    for r, v in regs.items()
                    if r in {"rbx", "rbp", "r12", "r13", "r14", "r15"}
                }
                alternatives = summary["returns"] or {None}
                for returned in alternatives:
                    after = dict(preserved)
                    if returned is not None:
                        after["rax"] = returned
                    queue.append((next_position, after))
                continue
            if i.mnemonic.startswith("j"):
                if ops and ops[0].type == X86_OP_IMM and ops[0].imm in index:
                    queue.append((index[ops[0].imm], dict(regs)))
                else:
                    budget["gaps"].append(
                        {"rva": i.address, "reason": "unresolved_conditional_target"}
                    )
                queue.append((next_position, dict(regs)))
                continue
            if (
                ops
                and ops[0].type == X86_OP_MEM
                and ops[0].access & CS_AC_WRITE
            ):
                memory = ops[0].mem
                base = register(i.reg_name(memory.base))
                pointer = regs.get(base)
                if pointer and pointer[0] == "null" and not memory.index:
                    result["writes"].append(
                        {
                            "null_symbol": pointer[1],
                            "offset": pointer[2] + memory.disp,
                            "rva": i.address,
                            "function_rva": rva,
                            "path": list(route),
                            "bytes": i.bytes.hex(),
                            "instruction": i.mnemonic + " " + i.op_str,
                            "confidence": "bounded_may_flow_write_witness",
                        }
                    )
            if (
                ops
                and ops[0].type == X86_OP_REG
                and i.mnemonic not in {"cmp", "test", "push", "nop"}
            ):
                dst = reg(ops[0])
                if len(ops) == 2 and i.mnemonic in {"mov", "lea"}:
                    src = ops[1]
                    if src.type == X86_OP_REG and i.mnemonic == "mov":
                        value = regs.get(reg(src))
                    elif src.type == X86_OP_MEM:
                        memory = src.mem
                        base = register(i.reg_name(memory.base))
                        if base == "rip" and i.mnemonic == "mov":
                            address = i.address + i.size + memory.disp
                            name = self.image.target_name(address)
                            if name.startswith("TPdxNullObject<") and name.endswith(
                                "::_pInstance"
                            ):
                                value = ("null", name, 0)
                        elif (
                            i.mnemonic == "lea" and not memory.index and regs.get(base)
                        ):
                            pointer = regs[base]
                            value = (pointer[0], pointer[1], pointer[2] + memory.disp)
                elif (
                    len(ops) == 2
                    and i.mnemonic in {"add", "sub"}
                    and ops[1].type == X86_OP_IMM
                    and regs.get(dst)
                ):
                    pointer = regs[dst]
                    value = (
                        pointer[0],
                        pointer[1],
                        pointer[2] + ops[1].imm * (1 if i.mnemonic == "add" else -1),
                    )
                if value is None:
                    regs.pop(dst, None)
                else:
                    regs[dst] = value
            queue.append((next_position, dict(regs)))
        if queue:
            budget["gaps"].append({"rva": rva, "reason": "path_state_budget"})
        return result


def classify(execute, validator, *, constant_true=False):
    accepted = {
        row["null_symbol"]
        for row in validator["nonnull_only"]
        if row["suffix_reaches_return"]
    }
    witnesses = [
        row
        for row in execute["writes"]
        if constant_true or row["null_symbol"] in accepted
    ]
    return {
        "hazard_candidate": bool(witnesses),
        "guarded": False,
        "unknown": not bool(witnesses),
        "execute_write_witnesses": execute["writes"],
        "is_valid_nonnull_only_witnesses": validator["nonnull_only"],
        "is_valid_exact_constant_true": constant_true,
        "matched_write_witnesses": witnesses,
        "gaps": execute["gaps"] + validator["gaps"],
        "interpretation": "potential hazard, not a proved trigger or an admission decision"
        if witnesses
        else "no complete paired witness within bounds; not a safety finding",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--gap-classes", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    image = ElfImage(args.binary)
    sdk = json.loads(args.sdk.read_text())
    assert (
        image.build_id == sdk["build_id"]
        and hashlib.sha256(image.data).hexdigest() == sdk["sha256"]
    )
    groups = json.loads(args.gap_classes.read_text())
    excluded = set(groups["session"]) | set(groups["script"])
    engine = NullFlow(image)
    rows = []
    used = set()
    executes = {
        image.name(s).split("::Execute(", 1)[0]: s["rva"]
        for s in image.symbols
        if s["type"] == "STT_FUNC" and s["raw"].endswith("7ExecuteEv")
    }
    for n, command in enumerate(sdk["commands"]):
        name = recovered_command_name(command, n)
        if name in excluded:
            continue
        execute = executes.get(command["class"])
        validator = command.get("is_valid")
        e = (
            engine.trace(execute)
            if execute
            else {"writes": [], "gaps": [{"reason": "execute_symbol_not_resolved"}]}
        )
        v = (
            engine.trace(validator)
            if validator
            else {"nonnull_only": [], "gaps": [{"reason": "validator_not_resolved"}]}
        )
        constant = False
        if validator:
            symbol, code, _ = engine.decode(validator)
            constant = bool(
                symbol
                and bytes.fromhex("b001c3") == image.read(validator, symbol["size"])
            )
        result = classify(e, v, constant_true=constant)
        rows.append(
            {
                "command": name,
                "class": command["class"],
                "execute_rva": execute,
                "is_valid_rva": validator,
                **result,
            }
        )
        used.update(r["function_rva"] for r in e["writes"])
    known = next(
        row for row in rows if row["class"] == "CAutoGenerateShipDesignCommand"
    )
    assert known["hazard_candidate"], known
    args.output.mkdir(parents=True, exist_ok=False)
    report = {
        "schema": "ogas.null_object_hazard_census.v1",
        "build_id": image.build_id,
        "elf_sha256": sdk["sha256"],
        "sdk_fingerprint": catalog_fingerprint(sdk),
        "native_calls": 0,
        "admission_policy_changed": False,
        "bounds": {
            "depth": engine.depth,
            "states_per_function": engine.states,
            "functions_per_root": engine.function_limit,
            "bytes_per_function": 8192,
        },
        "statistics": {
            key: sum(row[key] for row in rows)
            for key in ("hazard_candidate", "guarded", "unknown")
        },
        "gameplay_types": len(rows),
        "known_case": "auto_ship_design",
        "known_case_validated": True,
        "limitations": [
            "May-flow, not path feasibility; pointer aliases through memory and indirect dispatch remain unknown",
            "Only direct same-null-object write plus terminal non-null acceptance, or constant true, qualifies",
            "No guarded finding from absence of a witness; no runtime gate imports this tool",
        ],
        "rows": rows,
    }
    with (args.output / "census.json").open("x") as stream:
        json.dump(report, stream, indent=2)
    with (args.output / "functions.json").open("x") as stream:
        json.dump(
            [
                function_evidence(image, engine.cache[r][0], limit=8192)
                for r in sorted(engine.cache)
                if engine.cache[r][0]
            ],
            stream,
        )
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}))


if __name__ == "__main__":
    main()
