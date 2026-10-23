"""Strict expanded SDK contracts without a game or a native memory writer."""
import unittest

from iag.stellaris.execution.broker import _runtime_target_model
from iag.stellaris.execution.native_capabilities import generated_capability
from iag.stellaris.execution.native_runtime import (
    NATIVE_RUNTIME_BUILD_ID, NativeProbeBinding as Binding,
    NativeRecoveredCommandCatalog, NativeRuntimeClient, NativeRuntimeError,
    NativeRuntimeParameter,
)
from iag.stellaris.execution.tests.test_native_capabilities import context


def catalog():
    return NativeRecoveredCommandCatalog(schema_version="iag.recovered_command_catalog.v1",
        build_id=NATIVE_RUNTIME_BUILD_ID, process_id=10, instance_id=30, probe_revision=8,
        constraint_codec_version=2,
        constraint_storage_kinds=("ref", "string", "native_text_value", "reference_array", "game_date32"),
        commands=("expanded_fixture",), sdk_fingerprint="a" * 64)


def bindings(text=""):
    return (
        Binding(field="country", storage_kind="ref", reference_type="CCountry", value=3),
        Binding(field="name", storage_kind="string", reference_type="", value=0, text_value=text),
        Binding(field="queues", storage_kind="reference_array", reference_type="CConstructionQueue",
                value=0, reference_ids=(117440519, 134217736)),
        Binding(field="date", storage_kind="game_date32", reference_type="", value=42),
    )


class ExpandedCodecTests(unittest.TestCase):
    def encode(self, rows=None, directory=None, date=42):
        return NativeRuntimeClient._constraint_target_fields(command_name="expanded_fixture",
            catalog=directory or catalog(), expected_world=20, expected_date=date,
            candidate_identity="b" * 64, bindings=rows or bindings(), country_id=3)

    def test_text_is_utf8_hex_and_array_is_generation_complete(self):
        for text in ("", "a|b~c\t\n\r\"", "\u540d\u5b57", "a" * 512):
            with self.subTest(text=text[:10]):
                document = self.encode(bindings(text))[8]
                self.assertIn("name~string~hex:" + text.encode().hex(), document)
                self.assertIn("queues~reference_array~117440519,134217736", document)
                self.assertIn("date~game_date32~42", document)
                self.assertNotIn("\n", document)

    def test_expanded_codec_requires_actual_loaded_advertisement(self):
        for change in ({"probe_revision":7}, {"constraint_codec_version":1}, {"constraint_storage_kinds":()}):
            with self.subTest(change=change), self.assertRaises(NativeRuntimeError):
                self.encode(directory=catalog().model_copy(update=change))

    def test_reject_lossy_text_null_duplicate_and_stale_date(self):
        for text in ("\x00", "\ud800", "\u540d" * 171):
            with self.subTest(text=repr(text)), self.assertRaises((NativeRuntimeError, ValueError)):
                self.encode(bindings(text))
        for refs in ((117440519,117440519), (0xFFFFFFFF,), (), (True,), tuple(range(17))):
            rows = list(bindings())
            rows[2] = rows[2].model_copy(update={"reference_ids":refs, "value":0})
            with self.subTest(refs=refs), self.assertRaises(NativeRuntimeError):
                self.encode(tuple(rows))
        with self.assertRaises(NativeRuntimeError):
            self.encode(date=43)

    def test_public_contracts_keep_text_and_arrays_typed(self):
        capability = generated_capability(context(), "expanded_fixture", "CFixture", bindings(""), "country")
        self.assertEqual([p.parameter_type for p in capability.tool.parameters],
                         ["native_text", "uint32_array", "uint32"])
        target = _runtime_target_model(capability.tool)
        value = target.model_validate(capability.target)
        self.assertEqual(value.model_dump(), capability.target)
        for refs in ([True], [-1], [0xFFFFFFFF], ["117440519"], []):
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                target.model_validate({**capability.target, "field_queues":refs})
        parameter = capability.tool.parameters[1]
        with self.assertRaises(NativeRuntimeError):
            parameter.encode([117440519,117440519])

    def test_compiled_string_rules_are_not_relaxed(self):
        parameter = NativeRuntimeParameter(name="legacy_name", parameter_type="string", required=True,
            maximum_length=128, description="Existing compiled string")
        for value in ("", "a\tb", "a\nb"):
            with self.assertRaises(NativeRuntimeError):
                parameter.encode(value)


if __name__ == "__main__":
    unittest.main()
