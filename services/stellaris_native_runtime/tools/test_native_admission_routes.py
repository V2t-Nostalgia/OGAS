import json
from pathlib import Path
import tempfile
import unittest

from headless_frontier import CatalogFrontier, validation_provenance
from phase2_capabilities import register_candidate
import test_headless_frontier as fixtures
from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.native_capabilities import (
    NativeCapabilityContext, NativeCapabilityStore, admit_native_valid, generated_capability,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding


class AdmissionRouteTests(unittest.TestCase):
    def test_identical_native_evidence_and_labels_across_current_registration_routes(self):
        sdk = fixtures.sdk()
        catalog = fixtures.catalog(sdk)
        context = NativeCapabilityContext(build_id=sdk['build_id'],sdk_fingerprint=catalog.sdk_fingerprint,
            process_id=17,process_start_ticks='100',world_identity=99,instance_id=8,country_id=0)
        bindings = (NativeProbeBinding(field='country',storage_kind='ref',reference_type='CCountry',value=0),)
        candidate = generated_capability(context,'alpha_command','Calpha_command',bindings,'country')
        result = fixtures.result(sdk,status='native_valid',source='constraint_plan',candidate_identity=candidate.candidate_id)
        expected = admit_native_valid(candidate,result,{'context':context.model_dump(mode='json')}).as_dict()
        frontier = CatalogFrontier(sdk,catalog)
        provenance = validation_provenance(frontier.rows[candidate.command_name],result,
            item={'admission_context':context.model_dump(mode='json')})
        self.assertEqual(provenance['admission'],expected)
        self.assertTrue(expected['admitted'])
        for route in ('store','watch','natural_capture','provider'):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as folder:
                store = NativeCapabilityStore(Path(folder)/'ledger.sqlite',context)
                if route == 'store':
                    store.validated(candidate,result)
                elif route == 'provider':
                    provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
                    provider.store=store;provider.native_suspended=False
                    provider._accept_preparation(candidate,result)
                else:
                    register_candidate(store,sdk,{'command':candidate.command_name,'class':candidate.class_name,
                        'bindings':[b.model_dump(mode='json') for b in bindings]},result)
                with store._connect() as db:
                    recorded=json.loads(db.execute("SELECT evidence FROM native_capability_events "
                        "WHERE event='native_admission' ORDER BY sequence DESC LIMIT 1").fetchone()[0])
                self.assertEqual(recorded,expected)
                self.assertEqual(store.get(candidate.candidate_id).validation,result.model_dump(mode='json'))

    def test_negative_native_evidence_has_the_same_decision_and_durable_labels(self):
        sdk = fixtures.sdk()
        catalog = fixtures.catalog(sdk)
        context = NativeCapabilityContext(build_id=sdk['build_id'],sdk_fingerprint=catalog.sdk_fingerprint,
            process_id=17,process_start_ticks='100',world_identity=99,instance_id=8,country_id=0)
        bindings = (NativeProbeBinding(field='country',storage_kind='ref',reference_type='CCountry',value=0),)
        candidate = generated_capability(context,'alpha_command','Calpha_command',bindings,'country')
        good = fixtures.result(sdk,status='native_valid',source='constraint_plan',candidate_identity=candidate.candidate_id)
        frontier = CatalogFrontier(sdk,catalog)
        for update in ({'native_is_valid':False}, {'validator_kind':'context_free_constant'},
                       {'sdk_fingerprint':'b'*64}, {'instance_id':9}, {'destroyed':False},
                       {'parameters_populated':False}, {'country_id':7}):
            result = good.model_copy(update=update)
            expected = admit_native_valid(candidate,result,{'context':context.model_dump(mode='json')}).as_dict()
            self.assertFalse(expected['admitted'])
            actual = validation_provenance(frontier.rows[candidate.command_name],result,
                item={'admission_context':context.model_dump(mode='json')})
            self.assertEqual(actual['admission'],expected)
            for route in ('store','watch','natural_capture','provider'):
                with self.subTest(update=update,route=route), tempfile.TemporaryDirectory() as folder:
                    store = NativeCapabilityStore(Path(folder)/'ledger.sqlite',context)
                    with self.assertRaises(ValueError):
                        if route == 'store':
                            store.validated(candidate,result)
                        elif route == 'provider':
                            provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
                            provider.store=store;provider.native_suspended=False
                            provider._accept_preparation(candidate,result)
                        else:
                            register_candidate(store,sdk,{'command':candidate.command_name,'class':candidate.class_name,
                                'bindings':[b.model_dump(mode='json') for b in bindings]},result)
                    with store._connect() as db:
                        recorded=json.loads(db.execute("SELECT evidence FROM native_capability_events "
                            "WHERE event='native_admission' ORDER BY sequence DESC LIMIT 1").fetchone()[0])
                    self.assertEqual(recorded,expected)
                    self.assertFalse(store.command_contracts())
