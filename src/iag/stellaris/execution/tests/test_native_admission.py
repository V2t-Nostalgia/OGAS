import ast
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase, NativeCapabilityStore, admit_native_valid, canonical,
)
from iag.stellaris.execution.tests.test_native_capabilities import candidate, context, validation


class AdmissionTests(unittest.TestCase):
    def test_generated_input_cannot_write_a_verified_phase(self):
        with tempfile.TemporaryDirectory() as folder:
            store = NativeCapabilityStore(Path(folder)/'ledger.sqlite',context())
            cap = candidate().model_copy(update={'phase':CapabilityPhase.NATIVE_VALID,
                'validation':{'native_is_valid':True}})
            store.generated(cap)
            self.assertEqual(store.get(cap.candidate_id).phase,CapabilityPhase.CANDIDATE_GENERATED)
            self.assertFalse(store.get(cap.candidate_id).validation)
            self.assertFalse(store.command_contracts())

    def test_exactly_six_conditions_and_proof_effect_are_not_gates(self):
        cap = candidate()
        good = validation(cap)
        evidence = {'context':context().model_dump(mode='json')}
        accepted = admit_native_valid(cap, good, evidence)
        self.assertTrue(accepted.admitted)
        self.assertEqual(len(accepted.conditions), 6)
        for diagnostic in ({'relationship_proof':False}, {'effect_query':False}, {'lifecycle_probe_safe':False}):
            self.assertEqual(accepted, admit_native_valid(cap, good, {**evidence, **diagnostic}))
        for update, failure in (
                ({'sdk_fingerprint':'b'*64}, 'exact_context'),
                ({'instance_id':31}, 'exact_context'),
                ({'world_identity':21}, 'exact_context'),
                ({'class_name':'Other'}, 'candidate_bound'),
                ({'country_id':17}, 'candidate_bound'),
                ({'bindings':()}, 'candidate_bound'),
                ({'native_is_valid':False}, 'native_predicate'),
                ({'validator_kind':'context_free_constant'}, 'native_predicate'),
                ({'parameters_populated':False}, 'construction_complete'),
                ({'destroyed':False}, 'lifecycle_closed')):
            with self.subTest(update=update):
                decision = admit_native_valid(cap, good.model_copy(update=update), evidence)
                self.assertFalse(decision.admitted)
                self.assertFalse(decision.conditions[failure])
                self.assertEqual(decision.labels, accepted.labels)
        self.assertFalse(admit_native_valid(cap, good, {**evidence,'unresolved_request':True}).admitted)

    def test_reserved_fresh_check_is_not_a_second_admission(self):
        cap = candidate()
        with tempfile.TemporaryDirectory() as folder:
            store = NativeCapabilityStore(Path(folder)/'ledger.sqlite', context())
            store.validated(cap, validation(cap))
            store.reserve('original',cap,0,cap.target)
            store.validated(cap,validation(cap),request_id='original')
            self.assertEqual(store.get(cap.candidate_id).phase, CapabilityPhase.EXECUTION_PENDING)
            with closing(sqlite3.connect(store.path)) as db, db:
                events = [json.loads(row[0]) for row in db.execute(
                    "SELECT evidence FROM native_capability_events WHERE event='native_admission' ORDER BY sequence")]
            self.assertEqual([e['admitted'] for e in events],[True,False])
            self.assertEqual(events[1]['reasons'],['no_unresolved_request'])
            with self.assertRaisesRegex(ValueError,'Pending execution'):
                store.validated(cap,validation(cap),request_id='another')

    def test_contract_writers_are_explicitly_audited(self):
        # Historical migration and already attributed receipt upgrades retain
        # their own evidence, not a fabricated fresh native-valid observation.
        source = Path(__file__).parents[1]/'native_capabilities.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        writers = set()
        for function in ast.walk(tree):
            if not isinstance(function,(ast.FunctionDef,ast.AsyncFunctionDef)):
                continue
            if any(isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
                   and node.func.attr == '_record_contract' for node in ast.walk(function)):
                writers.add(function.name)
        self.assertEqual(writers, {'_migrate_contracts','validated','register_windows_event','register_windows_pending','finish','import_verified'})
        validated = next(node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name=='validated')
        self.assertTrue(any(isinstance(node,ast.Call) and isinstance(node.func,ast.Name)
                            and node.func.id=='admit_native_valid' for node in ast.walk(validated)))

    def test_no_other_module_can_persist_a_contract_directly(self):
        root = Path(__file__).resolve().parents[5]
        expected = root/'src/iag/stellaris/execution/native_capabilities.py'
        writers = []
        for directory in ('src/iag/stellaris/execution','services/stellaris_native_runtime/tools'):
            for source in (root/directory).rglob('*.py'):
                if source.name.startswith('test_') or 'tests' in source.parts:
                    continue
                tree = ast.parse(source.read_text(encoding='utf-8'))
                for node in ast.walk(tree):
                    call = (isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
                            and node.func.attr == '_record_contract')
                    sql = (isinstance(node,ast.Constant) and isinstance(node.value,str)
                           and 'native_capability_contracts' in node.value.lower()
                           and node.value.lstrip().upper().startswith(('INSERT ','UPDATE ','REPLACE ')))
                    if call or sql:
                        writers.append(source)
        self.assertTrue(writers)
        self.assertEqual(set(writers),{expected})


class ContractMigrationTests(unittest.TestCase):
    def test_exact_legacy_rows_grades_and_incidents_survive_idempotent_merge(self):
        first = candidate()
        second = first.model_copy(update={'scope':'other_evidenced_scope'})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'ledger.sqlite'
            store = NativeCapabilityStore(path,context())
            originals = []
            with closing(sqlite3.connect(path)) as db, db:
                for cap,grade in ((first,'native_valid'),(second,'live_verified')):
                    row = (store.variant_identity(cap),context().build_id,context().sdk_fingerprint,grade,cap.model_dump_json())
                    originals.append(row)
                    db.execute('INSERT INTO native_capability_contracts VALUES(?,?,?,?,?)',row)
                store._event(db,first.candidate_id,'native_execution_incident',{
                    'contract_id':store.variant_identity(first),'context':context().model_dump(mode='json'),
                    'reason':'original incident','source':'old','sha256':'c'*64})
            migrated = NativeCapabilityStore(path,context())
            self.assertEqual(len(migrated.command_contracts()),1)
            self.assertEqual({grade for grade,_ in migrated.contracts()},{'native_valid','live_verified'})
            self.assertEqual(set(migrated.execution_quarantines()),{store.variant_identity(first)})
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(set(db.execute('SELECT * FROM native_capability_contract_archive')),set(originals))
                self.assertEqual(db.execute('SELECT grade FROM native_capability_contracts').fetchone()[0],'live_verified')
            before = canonical(migrated.command_contracts())
            reopened = NativeCapabilityStore(path,context())
            self.assertEqual(canonical(reopened.command_contracts()),before)
            self.assertEqual(store.contract_identity(first),store.contract_identity(second))
            self.assertNotEqual(store.variant_identity(first),store.variant_identity(second))
