import importlib.util
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research"))
spec = importlib.util.spec_from_file_location(
    "null_hazards",
    Path(__file__).resolve().parents[1] / "research/null_object_hazards.py",
)
hazards = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hazards)


class NullObjectHazardTests(unittest.TestCase):
    def test_same_null_getter_nonnull_validation_and_write_is_a_candidate_not_a_gate(
        self,
    ):
        branch = lambda pc, target: b"\xe8" + struct.pack("<i", target - pc - 5)
        raw = {
            0x1000: branch(0x1000, 0x2000)
            + b"\x48\x89\xc7"
            + branch(0x1008, 0x3000)
            + b"\xc3",
            0x2000: b"\x48\x8b\x05"
            + struct.pack("<i", 0x5000 - 0x2007)
            + b"\x48\x8d\x80\xa8\x00\x00\x00\xc3",
            0x3000: bytes.fromhex("40887720c3"),
            0x4000: branch(0x4000, 0x2000) + bytes.fromhex("4885c00f95c0c3"),
        }
        decoder = Cs(CS_ARCH_X86, CS_MODE_64)
        decoder.detail = True
        image = SimpleNamespace(
            by_address={
                pc: {"rva": pc, "type": "STT_FUNC", "size": len(data)}
                for pc, data in raw.items()
            },
            instructions=lambda symbol, limit: list(
                decoder.disasm(raw[symbol["rva"]], symbol["rva"])
            ),
            target_name=lambda rva: (
                "TPdxNullObject<CFederation>::_pInstance"
                if rva == 0x5000
                else f"CNative::{rva:x}()"
            ),
        )
        flow = hazards.NullFlow(image)
        execute, valid = flow.trace(0x1000), flow.trace(0x4000)
        row = hazards.classify(execute, valid)
        self.assertTrue(row["hazard_candidate"])
        self.assertFalse(row["guarded"])
        self.assertFalse(row["unknown"])
        self.assertEqual(row["matched_write_witnesses"][0]["offset"], 0xC8)
        self.assertEqual(row["is_valid_nonnull_only_witnesses"][0]["offset"], 0xA8)

    def test_unrelated_guard_missing_decode_or_budget_does_not_imply_safety(self):
        execute = {
            "writes": [{"null_symbol": "TPdxNullObject<CFederation>::_pInstance"}],
            "gaps": [],
        }
        valid = {
            "nonnull_only": [
                {
                    "null_symbol": "TPdxNullObject<CCountry>::_pInstance",
                    "suffix_reaches_return": True,
                }
            ],
            "gaps": [],
        }
        row = hazards.classify(execute, valid)
        self.assertTrue(row["unknown"])
        self.assertFalse(row["guarded"])
        self.assertFalse(row["hazard_candidate"])
        self.assertTrue(
            hazards.classify(execute, valid, constant_true=True)["hazard_candidate"]
        )

    def test_read_only_memory_operand_is_not_a_write(self):
        raw = {0x1000: bytes.fromhex("488b05f90f0000ff30c3")}
        decoder = Cs(CS_ARCH_X86, CS_MODE_64)
        decoder.detail = True
        image = SimpleNamespace(
            by_address={
                0x1000: {"rva": 0x1000, "type": "STT_FUNC", "size": len(raw[0x1000])}
            },
            instructions=lambda symbol, limit: list(
                decoder.disasm(raw[symbol["rva"]], symbol["rva"])
            ),
            target_name=lambda rva: "TPdxNullObject<CFederation>::_pInstance",
        )
        self.assertEqual(hazards.NullFlow(image).trace(0x1000)["writes"], [])


if __name__ == "__main__":
    unittest.main()
