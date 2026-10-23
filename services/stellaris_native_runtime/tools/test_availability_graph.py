import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from sdk_recovery.callsite_arguments import recover_callsites

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research"))
spec = importlib.util.spec_from_file_location(
    "availability_graph",
    Path(__file__).resolve().parents[1] / "research/discover_availability_graph.py",
)
graph = importlib.util.module_from_spec(spec)
spec.loader.exec_module(graph)


def instruction(rva, mnemonic, operands=""):
    return {"rva": rva, "mnemonic": mnemonic, "operands": operands, "bytes": "90"}


def call(rva, target, name):
    return {
        "call_rva": rva,
        "target_rva": target,
        "target": name,
        "kind": "direct_call",
    }


class AvailabilityGraphTests(unittest.TestCase):
    def test_bounded_roots_keep_indirect_and_budget_gaps_without_negative_affordance(
        self,
    ):
        nodes = {
            1: {
                "calls": [
                    call(10, 2, "CRules::Predicate()"),
                    call(20, None, "rax"),
                    call(30, 3, "CUI::AfterPost()"),
                ],
                "instructions": [
                    instruction(10, "call"),
                    instruction(11, "test", "al, al"),
                ],
            },
            2: {"calls": [call(21, 4, "COther::Condition()")], "instructions": []},
            4: {"calls": [], "instructions": []},
        }
        walk = graph.bounded_paths(1, nodes.__getitem__, depth=1, limit=8, cutoff=25)
        self.assertEqual(walk["functions"], [1, 2])
        self.assertTrue(
            any(row["reason"] == "unresolved_indirect_call" for row in walk["gaps"])
        )
        self.assertFalse(any(edge.get("target_rva") == 3 for edge in walk["edges"]))
        self.assertEqual(
            walk["edges"][0]["return_use"]["return_kind"], "byte_condition"
        )
        self.assertIsNone(
            graph.conditional_return_use(
                [
                    instruction(10, "call"),
                    instruction(11, "jmp"),
                    instruction(12, "test", "al, al"),
                ],
                10,
            )
        )

    def test_graph_not_seed_names_associates_constructor_and_predicate(self):
        sdk = {
            "commands": [
                {
                    "class": "CExampleCommand",
                    "token_name": "example_command",
                    "is_valid": 5,
                },
                {
                    "class": "CUnmappedCommand",
                    "token_name": "unmapped_command",
                    "is_valid": 6,
                },
            ]
        }
        roots = [
            {
                "key": "producer",
                "kind": "ai_post_producer",
                "rva": 1,
                "name": "CAI::Produce()",
                "submit_rva": 30,
            }
        ]
        walks = {
            "producer": {
                "edges": [
                    dict(
                        call(10, 20, "CDefinition::ArbitraryConditionName()"),
                        caller_rva=1,
                        path=[1],
                        return_use={"return_kind": "byte_condition"},
                    ),
                    dict(
                        call(15, 50, "CExampleCommand::{ctor}()"),
                        caller_rva=1,
                        path=[1],
                        return_use=None,
                    ),
                ],
                "gaps": [],
            }
        }
        commands, predicates = graph.build_map(
            sdk, roots, walks, {50: {"CExampleCommand"}}, {}
        )
        self.assertEqual(
            commands[0]["mapping_status"], "bounded_decision_call_evidence"
        )
        self.assertEqual(
            commands[1]["mapping_status"], "unresolved_not_no_player_affordance"
        )
        self.assertEqual(predicates[0]["incoming"][0]["root_kind"], "ai_post_producer")
        self.assertEqual(commands[0]["predicate_edges"][0]["necessity"], "UNKNOWN")

    def test_tail_post_is_opt_in_and_instruction_verified(self):
        raw = bytes.fromhex("31f6e9f9000000")
        decoder = Cs(CS_ARCH_X86, CS_MODE_64)
        decoder.detail = True
        symbol = {"type": "STT_FUNC", "rva": 0x1000, "size": len(raw)}
        image = SimpleNamespace(
            symbols=[symbol],
            segments=[(0x1000, 0, len(raw))],
            data=raw,
            name=lambda _: "CUI::Producer()",
            instructions=lambda *_: list(decoder.disasm(raw, 0x1000)),
        )
        self.assertEqual(recover_callsites(image, {0x1100}), [])
        result = recover_callsites(image, {0x1100}, include_tail_calls=True)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["edge_kind"], "tail_jump")
        self.assertTrue(result[0]["instruction_verified"])
        self.assertEqual(result[0]["register_literals"]["rsi"]["value"], 0)

    def test_loop_branch_target_is_not_added_as_a_function_call(self):
        from discover_command_producers import function_evidence

        raw = bytes.fromhex("31c0ffc083f80575f9c3")
        decoder = Cs(CS_ARCH_X86, CS_MODE_64)
        decoder.detail = True
        symbol = {"type": "STT_FUNC", "rva": 0x1000, "size": len(raw), "raw": "fixture"}
        image = SimpleNamespace(
            read=lambda *_: raw,
            name=lambda _: "CFixture::Loop()",
            target_name=lambda rva: hex(rva),
            instructions=lambda *_: list(decoder.disasm(raw, 0x1000)),
        )
        result = function_evidence(image, symbol)
        branch = next(row for row in result["instructions"] if row["mnemonic"] == "jne")
        self.assertEqual(branch["target_rva"], 0x1002)
        self.assertEqual(result["calls"], [])


if __name__ == "__main__":
    unittest.main()
