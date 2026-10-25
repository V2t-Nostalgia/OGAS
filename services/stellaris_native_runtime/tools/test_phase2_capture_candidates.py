import tempfile
import unittest
from pathlib import Path

from phase2_capture_candidates import (
    SourceCursor,
    decode_candidate,
    restore_bindings,
    sdk_candidates,
    select_validation_batch,
)


class CaptureCandidateTests(unittest.TestCase):
    def service_fixture(self, sdk, context, actor):
        from iag.stellaris.execution.native_candidates import (
            CandidateSnapshot,CommandRecipe,NativeCandidateService,RecipeEvidence,RecipeField,sdk_value_domains)
        from iag.stellaris.execution.native_relation_graph import GraphIdentity,NativeNode,NativeRelationGraph
        from sdk_recovery.emit_ogas import catalog_fingerprint
        sdk['build_id'] = '1'*40
        context['instance_id'] = 31
        identity = GraphIdentity(context['world_identity'],31,context['game_date'],11,'1'*40,catalog_fingerprint(sdk),'a'*64)
        recipe = CommandRecipe(command='fixture',build=identity.build,sdk=identity.sdk,relation_schema_sha256='a'*64,
            version=1,fields=(RecipeField(name='country',native_type='CCountry',storage_kind='ref',role='actor',source='actor'),
                RecipeField(name='setting',storage_kind='bool',role='unconstrained',source='sdk_value',
                    evidence=(RecipeEvidence(source='producer_attestation',references=('sdk:bool',)),))))
        root = NativeNode('CCountry',actor)
        graph = NativeRelationGraph(identity,root,{root:'b'*64},{},(),())
        snapshot = CandidateSnapshot(graph,sdk_value_domains(recipe,sdk['commands'][0],identity))
        return {'candidate_service':NativeCandidateService(lambda _:recipe),'snapshot_provider':lambda name,actor:snapshot}

    def fixture(self, field):
        country = {
            "name": "country",
            "kind": "ref",
            "ref": "CCountry",
            "linux_off": 28,
            "confidence": "direct_dataflow",
        }
        sdk = {
            "platform": "linux-x86_64",
            "build_id": "exact",
            "commands": [
                {
                    "class": "CFixture",
                    "token_name": "fixture",
                    "lifecycle_probe_safe": True,
                    "vtable": 0x123,
                    "size": 40,
                    "fields": [country, field],
                }
            ],
        }
        event = {
            "schema": "iag.stellaris.command_probe.v4",
            "phase": "execute_sync",
            "command_type": "CFixture",
            "vtable": "stellaris+0x123",
            "world_identity": 99,
            "known_command_hex": bytes(40).hex(),
        }
        return sdk, event

    def test_definition_capture_becomes_key_not_pointer(self):
        sdk, event = self.fixture(
            {
                "name": "resource",
                "kind": "string",
                "indirect": True,
                "definition_type": "CResource",
                "linux_off": 32,
                "confidence": "direct_dataflow",
            }
        )
        raw = bytearray(40)
        raw[32:40] = (0xDEADBEEF).to_bytes(8, "little")
        event["known_command_hex"] = raw.hex()
        candidate = decode_candidate(
            sdk,
            event,
            lambda typ, ptr: (
                "energy" if typ == "CResource" and ptr == 0xDEADBEEF else ""
            ),
        )
        self.assertEqual(candidate["bindings"][1]["text_value"], "energy")
        self.assertEqual(candidate["bindings"][1]["value"], 0)
        self.assertFalse(candidate["paired_capture"])
        restored = restore_bindings(candidate)
        self.assertEqual(restored[1].text_value, "energy")
        self.assertEqual(restored[1].reference_ids, ())

    def test_captured_unknown_scalar_does_not_lower_loaded_domain_gate(self):
        sdk, event = self.fixture(
            {
                "name": "mode",
                "kind": "i32",
                "linux_off": 32,
                "confidence": "direct_dataflow",
            }
        )
        with self.assertRaisesRegex(ValueError, "future_sdk_domain"):
            decode_candidate(sdk, event, None)

    def test_capture_retains_ai_country_full_reference(self):
        sdk, event = self.fixture(
            {"name": "setting", "kind": "bool", "linux_off": 32,
             "confidence": "direct_dataflow"}
        )
        raw = bytearray(40)
        raw[28:32] = (0x02000007).to_bytes(4, "little")
        raw[32] = 1
        event["known_command_hex"] = raw.hex()
        candidate = decode_candidate(sdk, event, None)
        self.assertEqual(candidate["bindings"][0]["value"], 0x02000007)
        self.assertEqual(candidate["bindings"][1]["value"], 1)
        self.assertEqual(candidate["source_event"], event)
        self.assertFalse(candidate["submitted"])

    def test_partial_inline_or_wrong_vtable_rejected(self):
        sdk, event = self.fixture(
            {
                "name": "mode",
                "kind": "i32",
                "linux_off": 32,
                "confidence": "direct_dataflow",
                "scalar_candidates": [{"value": 0}],
            }
        )
        event["known_command_hex"] = bytes(32).hex()
        with self.assertRaisesRegex(ValueError, "inline_capture"):
            decode_candidate(sdk, event, None)
        event["vtable"] = "stellaris+0x124"
        with self.assertRaisesRegex(ValueError, "vtable"):
            decode_candidate(sdk, event, None)

    def test_cursor_keeps_partial_line_and_skips_completed_unchanged_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "commands.jsonl"
            path.write_bytes(b'{"value":1}\n{"value":')
            cursor = SourceCursor()
            rows = []
            cursor.poll([path], rows.append)
            self.assertEqual(rows, [{"value": 1}])
            with path.open("ab") as stream:
                stream.write(b"2}\n")
            cursor.poll([path], rows.append)
            self.assertEqual(rows, [{"value": 1}, {"value": 2}])
            self.assertEqual(cursor.poll([path], rows.append), 0)

    def test_sdk_live_domains_reuse_planner_without_waiting_for_capture(self):
        sdk, _ = self.fixture(
            {
                "name": "setting",
                "kind": "bool",
                "linux_off": 32,
                "confidence": "direct_dataflow",
            }
        )
        sdk["sha256"] = "a" * 64
        sdk["commands"][0].update(factory=100, is_valid=200, deleting_destructor=300)
        context = {"pid": 1, "world_identity": 2, "country_id": 0, "game_date": 42}
        service = self.service_fixture(sdk,context,0)
        rows, _, gaps = sdk_candidates(sdk, object(), context, actor_country_id=0,**service)
        self.assertEqual(gaps, {})
        self.assertEqual(len(rows), 2)
        self.assertTrue(
            all(row["source"] == "sdk_current_native_domains" for row in rows)
        )
        self.assertEqual(
            {tuple(b["value"] for b in r["bindings"]) for r in rows}, {(0, 0), (0, 1)}
        )

    def test_high_rate_type_cannot_starve_sdk_or_other_commands(self):
        rows = [{"command": "busy", "bindings": i} for i in range(30)]
        rows += [
            {"command": "next", "source": "capture"},
            {"command": "next", "source": "sdk_current_native_domains"},
        ]
        rows += [{"command": f"type_{i}"} for i in range(10)]
        batch, cursor = select_validation_batch(rows, priority={"next"}, limit=8)
        self.assertEqual(len({c["command"] for c in batch}), 8)
        self.assertEqual(
            next(c for c in batch if c["command"] == "next")["source"],
            "sdk_current_native_domains",
        )
        second, _ = select_validation_batch(rows, cursor=cursor, limit=8)
        self.assertEqual(
            {c["command"] for c in rows}, {c["command"] for c in batch + second}
        )

    def test_sdk_discovers_other_countries_even_when_player_is_passive(self):
        sdk, _ = self.fixture(
            {"name": "setting", "kind": "bool", "linux_off": 32,
             "confidence": "direct_dataflow"}
        )
        sdk["sha256"] = "a" * 64
        sdk["commands"][0].update(factory=100, is_valid=200, deleting_destructor=300)
        context = {"pid": 1, "world_identity": 2, "country_id": 0, "game_date": 42}

        service = self.service_fixture(sdk,context,0x02000007)
        rows, _, gaps = sdk_candidates(sdk, object(), context, start=1,actor_country_id=0x02000007,**service)
        self.assertEqual(gaps, {})
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["bindings"][0]["value"] == 0x02000007 for row in rows))
        self.assertTrue(all(row['candidate_witness']['actor']['reference'] == 0x02000007 for row in rows))

    def test_service_missing_or_recipe_deleted_is_not_a_product_or_empty_domain(self):
        sdk,_ = self.fixture({'name':'setting','kind':'bool','linux_off':32,'confidence':'direct_dataflow'})
        context = {'pid':1,'world_identity':2,'game_date':42}
        rows,_,gaps = sdk_candidates(sdk,object(),context,actor_country_id=0)
        self.assertFalse(rows)
        self.assertEqual(gaps['candidate_service'],'instantiation_gap:candidate_service_missing')
        service = self.service_fixture(sdk,context,0)
        service['candidate_service'].recipe_for = lambda _:None
        rows,_,gaps = sdk_candidates(sdk,object(),context,actor_country_id=0,**service)
        self.assertFalse(rows)
        self.assertEqual(gaps['fixture'],'instantiation_gap:recipe_missing')


if __name__ == "__main__":
    unittest.main()
