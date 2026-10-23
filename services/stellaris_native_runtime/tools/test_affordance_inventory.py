import unittest

from sdk_recovery.affordance_inventory import compile_inventory, split_arguments


class AffordanceInventoryTests(unittest.TestCase):
    def compile(self, raw):
        return compile_inventory(raw,build_id="build",sdk_fingerprint="sdk",source="fixture.tsv")

    def test_signature_families_share_types_not_country_or_definition_identity(self):
        result = self.compile(b"CDefinitionA\tIsAllowed\tCEventScope&, CString*\nCDefinitionB\tIsAllowed\tCEventScope&, CString*\n")
        self.assertEqual(result['statistics']['predicates'],2)
        self.assertEqual(result['statistics']['signature_families'],1)
        self.assertEqual(result['statistics']['reason_output_predicates'],2)
        family = next(iter(result['families'].values()))
        self.assertEqual(family['purity'],'unmeasured')
        self.assertTrue(all(not item['native_callable'] for item in family['predicates']))
        self.assertEqual(family['requirements'][0]['binding_status'],'native_scope_construction_required')
        self.assertEqual(result['production_promotions'],0)

    def test_nested_templates_functions_and_reference_parameters_are_not_split(self):
        self.assertEqual(split_arguments("std::variant<TPdxRef<CFleet>, TPdxRef<CPlanet> >, void (*)(int, bool), CString*"),
            ("std::variant<TPdxRef<CFleet>, TPdxRef<CPlanet> >","void (*)(int, bool)","CString*"))
        self.assertEqual(split_arguments(""),())
        for value in ("CArray<int, bool", "int>", "int,", "int,,bool", "CArray<int)]"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                split_arguments(value)

    def test_unbound_sources_and_gui_hybrids_never_invent_an_owner_or_authorize_a_call(self):
        result = self.compile(b"CFleetOrderButton\tIsPossible\tCCountry const*, CFleet const*, CString*\n")
        self.assertEqual(result['statistics']['gui_hybrid_predicates'],1)
        self.assertEqual(result['statistics']['explicit_country_predicates'],1)
        family = next(iter(result['families'].values()))
        self.assertEqual(family['requirements'][1]['binding_status'],'native_object_or_value_source_required')
        self.assertEqual(family['predicates'][0]['command_mapping_status'],'not_recovered')

    def test_invalid_duplicate_unbound_or_oversized_inventory_is_rejected(self):
        for raw in (b"",b"Class\tMethod",b"\tMethod\tint",b"Class\tMethod\tint\textra",
                b"Class\tMethod\tint\nClass\tMethod\tint\n",b"x"*(1024**2+1)):
            with self.subTest(raw=raw[:30]), self.assertRaises(ValueError):
                self.compile(raw)
        with self.assertRaises(ValueError):
            compile_inventory(b"Class\tMethod\tint",build_id="",sdk_fingerprint="sdk",source="fixture")

    def test_architect_regex_lambda_artifact_is_dropped_not_normalized(self):
        result = self.compile(b"Class\tMethod\tint\nClass\tIsPotential\tint) const::$_7::operator()(CString*\n")
        self.assertEqual(result['statistics']['input_rows'],2)
        self.assertEqual(result['statistics']['predicates'],1)
        self.assertEqual(result['statistics']['rejected_rows'],0)
        self.assertEqual(result['statistics']['dropped_seed_artifacts'],1)
        self.assertEqual(result['dropped_rows'][0]['source_line'],2)
        self.assertEqual(result['input_role'],'historical_name_regex_seed_sample_not_predicate_inventory')


if __name__ == "__main__":
    unittest.main()
