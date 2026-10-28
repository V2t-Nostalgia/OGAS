import tempfile
import struct
import unittest
from pathlib import Path

from phase2_capabilities import (
    PhaseTwoCapabilityProvider,
    capability_context,
    effect_matches,
    effect_already_satisfied,
    prepare_parameterless_contract,
    ownership_and_snapshot,
    reference_query_gaps,
    register_candidate,
)
from sdk_recovery.emit_ogas import catalog_fingerprint

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    NativeCapabilityStore,
    generated_capability,
)
from iag.stellaris.execution.native_runtime import (
    NativeProbeBinding as B,
    NativeRuntimeOutcome,
)
from iag.stellaris.execution.tests.test_native_capabilities import (
    manifest,
    receipt,
    validation,
)


class World:
    flag = False
    owned = (0x01000001,)
    entries = 0

    def refresh(self):
        pass

    def object(self, kind, identity):
        return identity + 1000

    def country_ai_needs_stations(self, country):
        return self.flag

    def fleet_templates(self, country):
        return self.owned

    def fleet_template_state(self, identity):
        return {
            "fleet_template_id": identity,
            "design_entries": self.entries,
            "is_edited_by_human": True,
            "marked_for_removal": False,
        }


class PhaseTwoCapabilityTests(unittest.TestCase):
    def test_variant_binding_preserves_schema_when_values_match_an_alias(self):
        generic = self.make("create_new_fleet_template_command", extra=(
            B(field="is_human_request", storage_kind="bool", reference_type="", value=0),))
        self.assertEqual(generic.tool.action_type, "native_create_new_fleet_template_command")
        current = self.provider._bind_target(action_type=generic.tool.action_type,
            country_id=0, target={"field_is_human_request": True})
        self.assertEqual(current.tool, generic.tool)
        self.assertEqual(current.scope, generic.scope)
        self.assertEqual(current.parameter_fields, generic.parameter_fields)
        self.assertEqual(current.target, {"field_is_human_request": True})
        self.assertEqual(next(b.value for b in current.bindings if b.field == "is_human_request"), 1)

    def test_registration_checks_sdk_type_but_does_not_override_native_predicate_with_relation_query(self):
        from unittest.mock import Mock
        command = {'class': 'CFixture', 'token_name': 'fixture_definition', 'factory': 100,
            'vtable': 200, 'size': 48, 'lifecycle_probe_safe': True, 'fields': [
                {'name': 'country', 'kind': 'ref', 'ref': 'CCountry', 'linux_off': 28, 'confidence': 'direct_dataflow'},
                {'name': 'context', 'kind': 'ref', 'ref': 'CColony', 'linux_off': 32, 'confidence': 'direct_dataflow'},
                {'name': 'key', 'kind': 'definition_pointer', 'definition_type': 'CJobType',
                 'linux_off': 40, 'confidence': 'direct_dataflow'}]}
        bindings = (B(field='country', storage_kind='ref', reference_type='CCountry', value=0),
                    B(field='context', storage_kind='ref', reference_type='CColony', value=7),
                    B(field='key', storage_kind='definition_pointer', reference_type='CJobType',
                      value=0, text_value='member'))
        world = Mock()
        world.check_reference_parameters.side_effect = ValueError('not a current member')
        row = {'command': 'fixture_definition', 'class': 'CFixture',
               'bindings': [b.model_dump(mode='json') for b in bindings]}
        before = len(self.store.contracts())
        candidate = register_candidate(self.store, {**self.sdk, 'commands': [command]}, row, world=world)
        self.assertEqual(candidate.phase, CapabilityPhase.CANDIDATE_GENERATED)
        self.assertEqual(len(self.store.contracts()), before)
        result = validation(candidate).model_copy(update={'factory_rva':100,'vtable_rva':200,'object_size':48})
        candidate = register_candidate(self.store, {**self.sdk, 'commands': [command]}, row, result, world=world)
        self.assertEqual(candidate.phase, CapabilityPhase.NATIVE_VALID)
        world.check_reference_parameters.assert_not_called()
        self.assertEqual(len(self.store.contracts()), before+1)
        row['bindings'][2]['reference_type'] = 'CUnrelatedDefinition'
        with self.assertRaisesRegex(ValueError, 'generated SDK type'):
            register_candidate(self.store, {**self.sdk, 'commands': [command]}, row, world=world)
        world.check_reference_parameters.assert_not_called()
        self.assertEqual(len(self.store.contracts()), before+1)

    def test_definition_context_is_rechecked_before_broker_native_validation(self):
        from test_phase2_state import PhaseTwoStateTests
        from unittest.mock import Mock

        world, memory, _, _, refs = PhaseTwoStateTests().definition_context_fixture()
        world.sdk['commands'][0]['fields'][0]['name'] = 'choice'
        actor, colony, *_ = refs
        bindings = (B(field='country', storage_kind='ref', reference_type='CCountry', value=actor),
                    B(field='target', storage_kind='ref', reference_type='CColony', value=colony),
                    B(field='choice', storage_kind='definition_pointer', reference_type='CJobType',
                      value=0, text_value='member_a'))
        bindings = (*bindings[:2], bindings[2].model_copy(update={'reference_type': ''}))
        candidate = generated_capability(self.store.context, 'definition_fixture', 'CFixture', bindings, 'country')
        self.store.validated(candidate, validation(candidate).model_copy(update={'country_id': actor}))
        self.assertEqual(ownership_and_snapshot(world, candidate)['kind'], 'no_effect_query')
        self.cap, self.provider.world = candidate, world
        self.client.validate_constraint_candidate = Mock(return_value=validation(candidate).model_copy(
            update={'country_id': actor}))
        self.provider.prepare(action_type=candidate.tool.action_type, country_id=actor,
                              target=candidate.target, operator=self.op)
        self.client.validate_constraint_candidate.assert_called_once()
        # Removal after a prior native_valid observation cannot authorize a
        # future invocation, even if its definition key is still in the DB.
        memory[0x2044] = struct.pack('<i', 0)
        with self.assertRaisesRegex(ValueError, 'not a current member'):
            self.provider.prepare(action_type=candidate.tool.action_type, country_id=actor,
                                  target=candidate.target, operator=self.op)
        self.client.validate_constraint_candidate.assert_called_once()

    def test_scoped_contract_needs_loaded_guarded_lookup_not_just_native_valid(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        self.sdk["scoped_id_bindings"] = [{"command_class": "CFixture", "field_offset": 32,
                                           "country_field_offset": 28}]
        self.context["sdk_fingerprint"] = catalog_fingerprint(self.sdk)
        self.store = NativeCapabilityStore(Path(self.temp.name) / "scoped.sqlite",
            capability_context(self.context, self.sdk))
        cap = self.make("scoped_fixture", extra=(B(field="member", storage_kind="u32", reference_type="", value=7),))
        catalog = SimpleNamespace(process_id=10, instance_id=30,
            sdk_fingerprint=self.context["sdk_fingerprint"], probe_revision=10)
        self.client.describe_recovered_commands = Mock(return_value=catalog)
        provider = PhaseTwoCapabilityProvider(self.client, self.context, self.sdk, self.store,
            Path(self.temp.name) / "scoped-requests", world=self.world)
        for _ in range(2):
            tool = provider.manifest(manifest()).get(cap.tool.action_type)
            self.assertEqual(tool.verification_state, "native_valid")
            self.assertFalse(tool.execution_available)
            self.assertFalse(provider.can_submit(cap))
        with self.assertRaisesRegex(ValueError, "guarded scoped-ID"):
            provider.prepare(action_type=cap.tool.action_type, country_id=0, target=cap.target, operator=self.op)
        self.client.describe_recovered_commands.assert_called_once()
        self.assertEqual(self.client.calls, 0)
        self.assertEqual(self.op.calls, 0)
        self.assertEqual(self.store.get(cap.candidate_id).phase, CapabilityPhase.NATIVE_VALID)
        catalog.probe_revision = 11
        fresh = PhaseTwoCapabilityProvider(self.client, self.context, self.sdk, self.store,
            Path(self.temp.name) / "scoped-new-load", world=self.world)
        self.assertTrue(fresh.manifest(manifest()).get(cap.tool.action_type).execution_available)
        self.assertTrue(fresh.can_submit(cap))
        # This advertises a code path, not a new current native legality result.
        self.assertEqual(self.client.calls, 0)
        catalog.instance_id += 1
        foreign = PhaseTwoCapabilityProvider(self.client, self.context, self.sdk, self.store,
            Path(self.temp.name) / "scoped-wrong-load", world=self.world)
        with self.assertRaisesRegex(ValueError, "codec identity"):
            foreign.can_submit(cap)

    def test_missing_invocation_query_preserves_evidence_but_not_callable_claim(self):
        from unittest.mock import patch

        for kind in ("CUnrecoveredRelationFixture",):
            for array in (False, True):
                with self.subTest(kind=kind, array=array):
                    binding = B(field="target", reference_type=kind,
                        storage_kind="reference_array" if array else "ref",
                        value=0 if array else 0x02000003,
                        reference_ids=(0x02000003,) if array else ())
                    cap = self.make("fixture_" + kind.lower() + ("_array" if array else ""),
                        extra=(binding,))
                    tool = self.provider.manifest(manifest()).get(cap.tool.action_type)
                    self.assertEqual(tool.verification_state, "native_valid")
                    self.assertFalse(tool.execution_available)
                    self.assertEqual(reference_query_gaps(cap), (kind,))
                    self.assertFalse(self.provider.can_submit(cap))
                    self.assertEqual(self.store.get(cap.candidate_id).phase, CapabilityPhase.NATIVE_VALID)
                    with self.assertRaisesRegex(ValueError, "Invocation reference query"):
                        self.provider.prepare(action_type=cap.tool.action_type,
                            country_id=0, target=cap.target, operator=self.op)
                    self.assertEqual(self.client.calls, 0)
                    self.assertEqual(self.op.calls, 0)
                    with patch("iag.stellaris.execution.capability_provider.OBJECT_COUNTRY_QUERY_TYPES", {kind}):
                        self.assertFalse(reference_query_gaps(cap))
                        self.assertTrue(self.provider.manifest(manifest()).get(
                            cap.tool.action_type).execution_available)
                        self.assertTrue(self.provider.can_submit(cap))

    def test_supported_invocation_query_does_not_require_effect_evidence(self):
        for kind in ("CSector", "CPopJob", "CStarbase", "CPopGroup", "CMission", "CResolution",
                     "CBuilding", "CShipDesign"):
            with self.subTest(kind=kind):
                cap = self.make("fixture_" + kind.lower(), extra=(B(field="target", storage_kind="ref",
                    reference_type=kind, value=0x02000003),))
                self.assertFalse(reference_query_gaps(cap))
                tool = self.provider.manifest(manifest()).get(cap.tool.action_type)
                self.assertEqual(tool.verification_state, "native_valid")
                self.assertTrue(tool.execution_available)
                self.assertTrue(self.provider.can_submit(cap))

    def test_participation_roles_rechecked_without_inventing_ownership(self):
        from unittest.mock import Mock
        for kind in ('CMission', 'CResolution', 'CBuilding', 'CShipDesign'):
            for array in (False, True):
                with self.subTest(kind=kind, array=array):
                    cap = self.make('fixture_' + kind.lower() + str(int(array)), extra=(
                        B(field='target', reference_type=kind,
                          storage_kind='reference_array' if array else 'ref',
                          value=0 if array else 0x02000003,
                          reference_ids=(0x02000003, 0x03000004) if array else ()),))
                    world = Mock()
                    self.assertEqual(ownership_and_snapshot(world, cap)['kind'], 'no_effect_query')
                    world.check_reference_parameters.assert_called_once_with(cap.class_name, cap.bindings)
                    self.assertEqual(world.reference_role.call_count, 2 if array else 1)
                    world.reference_role.assert_any_call(kind, 0x02000003, 0)
                    world.object_country.assert_not_called()
                    world.reference_role.side_effect = ValueError('role no longer legal')
                    with self.assertRaisesRegex(ValueError, 'role no longer legal'):
                        ownership_and_snapshot(world, cap)
                    world.check_reference_parameters.side_effect = ValueError('validation bypass')
                    world.reference_role.reset_mock()
                    with self.assertRaisesRegex(ValueError, 'validation bypass'):
                        ownership_and_snapshot(world, cap)
                    world.reference_role.assert_not_called()

    def test_current_building_context_and_design_membership_rechecked_before_native_call(self):
        from test_phase2_state import PhaseTwoStateTests
        from unittest.mock import Mock

        for kind, index in (('CBuilding', 5), ('CShipDesign', 7)):
            with self.subTest(kind=kind):
                world, memory, _, refs = PhaseTwoStateTests().membership_fixture()
                actor, _, colony = refs[:3]
                bindings = [B(field='country', storage_kind='ref', reference_type='CCountry', value=actor),
                            B(field='target', storage_kind='ref', reference_type=kind, value=refs[index])]
                if kind == 'CBuilding':
                    bindings.append(B(field='colony', storage_kind='ref', reference_type='CColony', value=colony))
                cap = generated_capability(self.store.context, 'fixture_' + kind.lower(), 'CFixture',
                                           tuple(bindings), 'country')
                self.store.validated(cap, validation(cap).model_copy(update={'country_id': actor}))
                self.cap, self.provider.world = cap, world
                self.client.validate_constraint_candidate = Mock(return_value=validation(cap).model_copy(
                    update={'country_id': actor}))
                self.provider.prepare(action_type=cap.tool.action_type, country_id=actor,
                                      target=cap.target, operator=self.op)
                self.client.validate_constraint_candidate.assert_called_once()
                if kind == 'CBuilding':
                    # A still-live Building ref cannot be moved to another Colony input.
                    target = {**cap.target, 'field_colony': colony+1}
                else:
                    # A still-live design removed from the collection is no longer eligible.
                    memory[0x29dc] = (0).to_bytes(4, 'little')
                    target = cap.target
                with self.assertRaisesRegex(ValueError, 'Colony context|collection member'):
                    self.provider.prepare(action_type=cap.tool.action_type, country_id=actor,
                                          target=target, operator=self.op)
                self.client.validate_constraint_candidate.assert_called_once()

    def test_role_controls_reject_preparation_before_native_validation_or_post(self):
        from unittest.mock import Mock
        self.cap = self.make('role_fixture', extra=(
            B(field='target', storage_kind='ref', reference_type='CResolution', value=0x02000003),
            B(field='control', storage_kind='bool', reference_type='', value=0)))
        world = Mock()
        world.check_reference_parameters.side_effect = ValueError('Native validation bypass is outside scope')
        self.provider.world = world
        target = {**self.cap.target, 'field_control': True}
        with self.assertRaisesRegex(ValueError, 'bypass is outside'):
            self.provider.prepare(action_type=self.cap.tool.action_type, country_id=0,
                target=target, operator=self.op)
        self.assertEqual(self.client.calls, 0)
        self.assertEqual(self.op.calls, 0)
        world.reference_role.assert_not_called()

    def test_unvalidated_capture_never_grants_native_valid_or_invocation_authority(self):
        from unittest.mock import Mock
        command = {'class': 'CFixture', 'token_name': 'fixture_role', 'factory': 100,
            'vtable': 200, 'size': 40, 'lifecycle_probe_safe': True, 'fields': [
                {'name': 'country', 'kind': 'ref', 'ref': 'CCountry', 'linux_off': 28, 'confidence': 'direct_dataflow'},
                {'name': 'target', 'kind': 'ref', 'ref': 'CResolution', 'linux_off': 32, 'confidence': 'direct_dataflow'}]}
        row = {'command': 'fixture_role', 'class': 'CFixture', 'bindings': [
            B(field='country', storage_kind='ref', reference_type='CCountry', value=0).model_dump(mode='json'),
            B(field='target', storage_kind='ref', reference_type='CResolution', value=7).model_dump(mode='json')]}
        world = Mock()
        world.check_reference_parameters.side_effect = ValueError('Native validation bypass')
        before = len(self.store.contracts())
        candidate = register_candidate(self.store, {**self.sdk, 'commands': [command]}, row, world=world)
        self.assertEqual(candidate.phase, CapabilityPhase.CANDIDATE_GENERATED)
        world.check_reference_parameters.assert_not_called()
        self.assertEqual(len(self.store.contracts()), before)

    def test_explicit_actor_owner_queries_do_not_extend_native_derived_actor_support(self):
        from unittest.mock import Mock
        from iag.stellaris.execution.native_capabilities import OBJECT_COUNTRY_TYPES
        for kind in ('CSector','CSituation','CConstructionQueue','CConstructionQueueItem'):
            with self.subTest(kind=kind):
                self.assertNotIn(kind,OBJECT_COUNTRY_TYPES)
                cap=self.make('fixture_'+kind.lower(),extra=(B(field='target',storage_kind='ref',
                    reference_type=kind,value=0x02000003),))
                world=Mock();world.object_country.return_value=0
                self.assertEqual(ownership_and_snapshot(world,cap)['kind'],'no_effect_query')
                world.object_country.assert_called_once_with(kind,0x02000003)
                world.object_country.return_value=0x03000004
                with self.assertRaisesRegex(ValueError,'not controlled/owned'):
                    ownership_and_snapshot(world,cap)
                command={'class':'CFixture','token_name':'fixture','factory':100,'vtable':200,
                         'size':32,'lifecycle_probe_safe':True,'fields':[
                             {'name':'target','kind':'ref','ref':kind,'linux_off':28,'confidence':'direct_dataflow'}]}
                row={'command':'fixture','class':'CFixture','bindings':[
                    B(field='target',storage_kind='ref',reference_type=kind,value=0x02000003).model_dump(mode='json')]}
                with self.assertRaisesRegex(ValueError,'actor_unresolved'):
                    register_candidate(self.store,{**self.sdk,'commands':[command]},row,
                        world=world,actor_binding='command_parameter_or_object_country')

    def test_object_array_actor_registration_checks_all_members_and_transport(self):
        from unittest.mock import Mock
        field={'name':'leaders','kind':'reference_array','ref':'CLeader','linux_off':32,
               'assignment_rva':144,'native_size':24,'confidence':'direct_dataflow'}
        command={'class':'CFixture','token_name':'fixture','factory':100,'vtable':200,'size':56,
                 'lifecycle_probe_safe':True,'fields':[field]}
        sdk={**self.sdk,'commands':[command]}
        context={**self.context,'sdk_fingerprint':catalog_fingerprint(sdk)}
        store=NativeCapabilityStore(Path(self.temp.name)/'objects.sqlite',capability_context(context,sdk))
        row={'command':'fixture','class':'CFixture','bindings':[
            B(field='leaders',storage_kind='reference_array',reference_type='CLeader',value=0,
              reference_ids=(0x01000001,0x02000002)).model_dump(mode='json')]}
        world=Mock();world.object_country.return_value=0x03000004
        with self.assertRaisesRegex(ValueError,'actor_unresolved'):
            register_candidate(store,sdk,row,world=world,actor_binding='command_parameter_or_fleet_controller')
        candidate=register_candidate(store,sdk,row,world=world,actor_binding='command_parameter_or_object_country')
        self.assertEqual(candidate.actor_field,'object_country.leaders')
        self.assertEqual(candidate.actor_country_id,0x03000004)
        ownership_and_snapshot(world,candidate)
        world.object_country.side_effect=[0x03000004,0x04000004]
        with self.assertRaisesRegex(ValueError,'actors differ'):
            register_candidate(store,sdk,row,world=world,actor_binding='command_parameter_or_object_country')
        world.object_country.side_effect=[0x03000004,0x04000004]
        with self.assertRaisesRegex(ValueError,'not controlled/owned'):
            ownership_and_snapshot(world,candidate)

    def test_colony_and_starbase_registration_require_explicit_compiled_support(self):
        from unittest.mock import Mock
        from iag.stellaris.execution.native_runtime import LEGACY_OBJECT_COUNTRY_TYPES

        for kind in ("CColony", "CStarbase"):
            with self.subTest(kind=kind):
                command = {"class": "CFixture", "token_name": "fixture", "factory": 100, "vtable": 200,
                    "size": 32, "lifecycle_probe_safe": True, "fields": [{"name": "target", "kind": "ref",
                        "ref": kind, "linux_off": 28, "confidence": "direct_dataflow"}]}
                sdk = {**self.sdk, "commands": [command]}
                context = {**self.context, "sdk_fingerprint": catalog_fingerprint(sdk)}
                store = NativeCapabilityStore(Path(self.temp.name)/(kind + ".sqlite"), capability_context(context,sdk))
                row = {"command": "fixture", "class": "CFixture", "bindings": [B(field="target", storage_kind="ref",
                    reference_type=kind, value=0x02000003).model_dump(mode="json")]}
                world = Mock(); world.object_country.return_value = 0x03000004
                with self.assertRaisesRegex(ValueError,"actor_unresolved"):
                    register_candidate(store,sdk,row,world=world,actor_binding="command_parameter_or_object_country")
                world.object_country.assert_not_called()
                cap = register_candidate(store,sdk,row,world=world,actor_binding="command_parameter_or_object_country",
                    actor_types=(*LEGACY_OBJECT_COUNTRY_TYPES,kind))
                self.assertEqual(cap.actor_field,"object_country.target")
                self.assertEqual(cap.actor_country_id,0x03000004)

    def test_new_actor_transport_is_checked_before_prepare_and_native_calls(self):
        from unittest.mock import Mock
        from iag.stellaris.execution.native_runtime import LEGACY_OBJECT_COUNTRY_TYPES, NativeRecoveredCapabilityTransport

        for kind in ("CColony", "CStarbase"):
            with self.subTest(kind=kind):
                cap = generated_capability(self.store.context,"fixture_"+kind.lower(),"CFixture",
                    (B(field="target",storage_kind="ref",reference_type=kind,value=0x02000003),),
                    "object_country.target",actor_country_id=0x03000004)
                self.store.validated(cap,validation(cap).model_copy(update={"country_id":cap.actor_country_id}))
                transport = NativeRecoveredCapabilityTransport(sdk_fingerprint=self.store.context.sdk_fingerprint,
                    command_count=1,validation_action="validate_recovered_command",submission_action="post_recovered_candidate",
                    game_thread="CGameIdler",candidate_bound=True,single_player_only=True,
                    actor_binding="command_parameter_or_object_country")
                self.client.describe_tools=Mock(return_value=manifest().model_copy(update={"recovered_capabilities":transport}))
                provider = PhaseTwoCapabilityProvider(self.client,self.context,self.sdk,self.store,
                    Path(self.temp.name)/(kind+"-old"),world=self.world)
                self.assertFalse(provider.can_submit(cap))
                with self.assertRaisesRegex(ValueError,"cannot submit this actor"):
                    provider.prepare(action_type=cap.tool.action_type,country_id=cap.actor_country_id,target=cap.target,operator=self.op)
                self.assertEqual(self.client.calls,0)
                self.assertEqual(self.op.calls,0)
                self.assertEqual(provider.actor_types(),LEGACY_OBJECT_COUNTRY_TYPES)
                self.client.describe_tools.assert_called_once()
                transport=transport.model_copy(update={"object_country_types":(*LEGACY_OBJECT_COUNTRY_TYPES,kind)})
                self.client.describe_tools=Mock(return_value=manifest().model_copy(update={"recovered_capabilities":transport}))
                fresh = PhaseTwoCapabilityProvider(self.client,self.context,self.sdk,self.store,
                    Path(self.temp.name)/(kind+"-new"),world=self.world)
                self.assertTrue(fresh.can_submit(cap))
                self.world.country_colonies=Mock(return_value=(0x02000003,))
                self.world.object_country=Mock(return_value=cap.actor_country_id)
                self.client.validate_constraint_candidate=Mock(return_value=validation(cap).model_copy(
                    update={"country_id":cap.actor_country_id}))
                prepared=fresh.prepare(action_type=cap.tool.action_type,country_id=cap.actor_country_id,
                    target=cap.target,operator=self.op)
                self.assertEqual(prepared.actor_country_id,cap.actor_country_id)
                if kind=="CColony":
                    self.world.country_colonies.return_value=()
                else:
                    self.world.object_country.return_value=0x04000004
                with self.assertRaisesRegex(ValueError,"not owned|not controlled/owned"):
                    fresh.prepare(action_type=cap.tool.action_type,country_id=cap.actor_country_id,target=cap.target,operator=self.op)
                self.client.validate_constraint_candidate.assert_called_once()

    def test_broker_object_actor_prepare_rechecks_current_country_for_each_member(self):
        from unittest.mock import Mock
        from iag.stellaris.execution.native_runtime import NativeRecoveredCapabilityTransport
        cap=generated_capability(self.store.context,'fixture_objects_command','CFixture',
            (B(field='leaders',storage_kind='reference_array',reference_type='CLeader',value=0,
               reference_ids=(0x01000001,0x02000002)),),'object_country.leaders',actor_country_id=0x03000004)
        self.store.validated(cap,validation(cap).model_copy(update={'country_id':cap.actor_country_id}))
        transport=NativeRecoveredCapabilityTransport(sdk_fingerprint=self.store.context.sdk_fingerprint,
            command_count=1,validation_action='validate_recovered_command',submission_action='post_recovered_candidate',
            game_thread='CGameIdler',candidate_bound=True,single_player_only=True,actor_binding='command_parameter_or_object_country')
        self.client.describe_tools=lambda:manifest().model_copy(update={'recovered_capabilities':transport})
        self.world.object_country=Mock(return_value=0x03000004)
        def validate(**args):
            candidate=generated_capability(self.store.context,cap.command_name,cap.class_name,args['bindings'],
                cap.actor_field,actor_country_id=args['country_id'])
            return validation(candidate).model_copy(update={'country_id':args['country_id']})
        self.client.validate_constraint_candidate=Mock(side_effect=validate)
        prepared=self.provider.prepare(action_type=cap.tool.action_type,country_id=cap.actor_country_id,
            target=cap.target,operator=self.op)
        self.assertEqual(prepared.actor_country_id,0x03000004)
        self.world.object_country.side_effect=[0x03000004,0x04000004]
        with self.assertRaisesRegex(ValueError,'not controlled/owned'):
            self.provider.prepare(action_type=cap.tool.action_type,country_id=cap.actor_country_id,
                target=cap.target,operator=self.op)
        self.assertEqual(self.client.validate_constraint_candidate.call_count,1)

    def test_array_ownership_checks_each_current_full_reference(self):
        from unittest.mock import Mock
        cap=self.make('fleet_fixture_command',extra=(B(field='fleets',storage_kind='reference_array',
            reference_type='CFleet',value=0,reference_ids=(0x01000001,0x02000002)),))
        self.world.fleet_controller=Mock(side_effect=[0,0x01000004])
        with self.assertRaisesRegex(ValueError,'not controlled'):
            ownership_and_snapshot(self.world,cap)
        self.assertEqual([c.args[0] for c in self.world.fleet_controller.call_args_list],[0x01000001,0x02000002])

    def test_derived_broker_prepare_rebinds_inputs_and_revalidates_current_fleet_owner(self):
        from unittest.mock import Mock
        from iag.stellaris.execution.native_runtime import NativeRecoveredCapabilityTransport
        cap=generated_capability(self.store.context,"fixture_fleet_command","CFixture",
            (B(field="fleet",storage_kind="ref",reference_type="CFleet",value=0x02000003),),
            "fleet_controller.fleet",actor_country_id=0x03000004)
        self.store.validated(cap,validation(cap).model_copy(update={"country_id":cap.actor_country_id}))
        transport=NativeRecoveredCapabilityTransport(sdk_fingerprint=self.store.context.sdk_fingerprint,
            command_count=1,validation_action="validate_recovered_command",
            submission_action="post_recovered_candidate",game_thread="CGameIdler",
            candidate_bound=True,single_player_only=True,actor_binding="command_parameter_or_fleet_controller")
        self.client.describe_tools=lambda:manifest().model_copy(update={"recovered_capabilities":transport})
        self.world.fleet_controller=Mock(return_value=0x03000004)
        def validate(**args):
            candidate=generated_capability(self.store.context,cap.command_name,cap.class_name,args["bindings"],
                cap.actor_field,actor_country_id=args["country_id"])
            return validation(candidate).model_copy(update={"country_id":args["country_id"]})
        self.client.validate_constraint_candidate=Mock(side_effect=validate)
        prepared=self.provider.prepare(action_type=cap.tool.action_type,country_id=0x03000004,
                                       target=cap.target,operator=self.op)
        self.assertEqual(prepared.actor_country_id,0x03000004)
        self.world.fleet_controller.return_value=0x04000004
        with self.assertRaisesRegex(ValueError,"not controlled"):
            self.provider.prepare(action_type=cap.tool.action_type,country_id=0x03000004,
                                  target=cap.target,operator=self.op)
        self.assertEqual(self.client.validate_constraint_candidate.call_count,1)
        another=self.provider.prepare(action_type=cap.tool.action_type,country_id=0x04000004,
                                     target={"field_fleet":0x03000003},operator=self.op)
        self.assertNotEqual(another.candidate_id,prepared.candidate_id)
        self.assertEqual(self.client.validate_constraint_candidate.call_count,2)

    def test_derived_fleet_registration_requires_transport_and_rechecks_current_controller(self):
        from unittest.mock import Mock
        field={"name":"fleet","kind":"ref","ref":"CFleet","linux_off":28,"confidence":"direct_dataflow"}
        command={"class":"CFixture","token_name":"fixture","factory":100,"vtable":200,"size":32,
                 "lifecycle_probe_safe":True,"fields":[field]}
        sdk={**self.sdk,"commands":[command]}
        context={**self.context,"sdk_fingerprint":catalog_fingerprint(sdk)}
        store=NativeCapabilityStore(Path(self.temp.name)/"fleet.sqlite",capability_context(context,sdk))
        row={"command":"fixture","class":"CFixture","bindings":[
            B(field="fleet",storage_kind="ref",reference_type="CFleet",value=0x02000003).model_dump(mode="json")]}
        world=Mock();world.fleet_controller.return_value=0x03000004
        with self.assertRaisesRegex(ValueError,"actor_unresolved"):
            register_candidate(store,sdk,row,world=world)
        candidate=register_candidate(store,sdk,row,world=world,
                                     actor_binding="command_parameter_or_fleet_controller")
        self.assertEqual(candidate.actor_country_id,0x03000004)
        ownership_and_snapshot(world,candidate)
        world.fleet_controller.return_value=0x04000004
        with self.assertRaisesRegex(ValueError,"not controlled"):
            ownership_and_snapshot(world,candidate)
        field["ref"]="CColony"
        row["bindings"][0]["reference_type"]="CColony"
        with self.assertRaisesRegex(ValueError,"actor_unresolved"):
            register_candidate(store,sdk,row,world=world,
                               actor_binding="command_parameter_or_fleet_controller")

    def test_country_domain_reads_immutable_transport_once_not_whole_manifest_per_country(self):
        from unittest.mock import Mock
        description=self.client.describe_tools()
        self.client.describe_tools=Mock(return_value=description)
        self.world.references=Mock(side_effect=AssertionError('retired Python prefix scan'))
        self.client.bind_native_read=Mock(return_value={'read_only':True})
        domain=Mock(complete=True,references=tuple(range(600)))
        domain.model_dump.return_value={'complete':True,'references':list(range(600))}
        self.client.enumerate_native_references=Mock(return_value=domain)
        operator=Mock()
        operator.status.return_value={'paused':True,'pause_owned':True,'world_identity':20,'instance_id':30,'game_date':30}
        operator.catalog.instance_id=30
        operator.catalog.build_id=self.sdk['build_id']
        operator.catalog.sdk_fingerprint=self.context['sdk_fingerprint']
        first=self.provider.submission_actor_domain(operator)
        second=self.provider.submission_actor_domain(operator)
        self.assertEqual(first,second)
        self.assertEqual(first,(0,))  # This fixture's older transport authorizes only its controller.
        self.assertEqual(len(domain.references),600)
        self.client.describe_tools.assert_called_once()
        self.client.bind_native_read.assert_called_once()
        self.assertEqual(self.client.enumerate_native_references.call_count,2)
        self.provider._actor_binding='command_parameter'
        self.assertEqual(len(self.provider.submission_actor_domain(operator)),600)
        self.assertFalse(self.provider.can_submit_actor(True))
        self.assertFalse(self.provider.can_submit_actor(-1))
        domain.complete=False
        domain.stop_reason='time_budget'
        with self.assertRaisesRegex(ValueError,'domain_incomplete'):
            self.provider.submission_actor_domain(operator)

    def test_read_grant_survives_many_fresh_reads_but_not_identity_changes(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        self.client.bind_native_read=Mock(return_value={'read_only':True})
        operator=SimpleNamespace(catalog=SimpleNamespace(instance_id=30,build_id=self.sdk['build_id'],
            sdk_fingerprint=self.context['sdk_fingerprint']))
        tokens=[]
        for day in range(140):
            directory=Path(self.temp.name)/('fresh-read-'+str(day))
            directory.mkdir()
            frame={'world_identity':20,'instance_id':30,'game_date':day}
            tokens.append(self.provider._read_grant(42,operator,frame,directory))
        self.assertEqual(len(set(tokens)),1)
        self.client.bind_native_read.assert_called_once()
        directory=Path(self.temp.name)/'new-actor'
        directory.mkdir()
        other=self.provider._read_grant(43,operator,frame,directory)
        self.assertNotEqual(other,tokens[0])
        self.assertEqual(self.client.bind_native_read.call_count,2)
        with self.assertRaisesRegex(ValueError,'context differs'):
            self.provider._read_grant(42,operator,dict(frame,world_identity=21),directory)
        self.assertEqual(self.client.bind_native_read.call_count,2)

    def test_research_domains_reuse_only_same_frozen_boundary_and_keep_full_native_ids(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from iag.stellaris.execution.native_relation_graph import GraphIdentity
        from iag.stellaris.execution.tests.test_native_candidates import research_domain
        metadata={'token_name':'research_fixture','fields':[
            {'name':'country','kind':'ref','ref':'CCountry'},
            {'name':'colony','kind':'ref','ref':'CColony'}]}
        self.sdk['commands'].append(metadata)
        identity=GraphIdentity(20,30,42,1,self.sdk['build_id'],self.context['sdk_fingerprint'],'a'*64)
        countries=research_domain(identity,'CCountry',(0,))
        colonies=research_domain(identity,'CColony',tuple(0x1000000+i for i in range(300)),tick=2)
        self.client.bind_native_read=Mock(return_value={'read_only':True})
        self.client.enumerate_native_references=Mock(side_effect=lambda **kw:
            countries if kw['native_type']=='CCountry' else colonies)
        self.world.reference_parameter_controls=Mock(return_value={})
        frame={'world_identity':20,'instance_id':30,'game_date':42,'post_invocations':0,'paused':True,'pause_owned':True}
        op=SimpleNamespace(catalog=SimpleNamespace(instance_id=30,build_id=self.sdk['build_id'],
            sdk_fingerprint=self.context['sdk_fingerprint'],native_reference_query_types=('CCountry','CColony')),
            status=Mock(return_value=frame))
        cache={}
        with patch.object(self.store,'relation_schema',return_value=SimpleNamespace(sha256='a'*64)):
            first=self.provider.research_parameter_sources('research_fixture',0,op,frame,cache=cache)
            second=self.provider.research_parameter_sources('research_fixture',0,op,frame,cache=cache)
            self.assertEqual(first,second)
            self.assertEqual(len(first[1]['CColony'].references),300)
            self.assertEqual(first[1]['CColony'].references[-1],0x1000000+299)
            self.assertEqual(self.client.enumerate_native_references.call_count,2)
            changed=dict(frame,post_invocations=1)
            op.status.return_value=changed
            self.provider.research_parameter_sources('research_fixture',0,op,changed,cache=cache)
            self.assertEqual(self.client.enumerate_native_references.call_count,4)
            with self.assertRaisesRegex(ValueError,'world/date/Post boundary'):
                self.provider.research_parameter_sources('research_fixture',0,op,frame,cache=cache)
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sdk = {
            "platform": "linux-x86_64",
            "build_id": "121ecb516cbc5f1d39917fbcc36620534384e2c2",
            "commands": [],
        }
        self.context = {
            "pid": 10,
            "start_ticks": "100",
            "world_identity": 20,
            "instance_id": 30,
            "country_id": 0,
            "sdk_fingerprint": catalog_fingerprint(self.sdk),
        }
        self.store = NativeCapabilityStore(
            Path(self.temp.name) / "capabilities.sqlite3",
            capability_context(self.context, self.sdk),
        )
        self.cap = self.make("toggle_ai_needs_stations_command")
        self.world = World()
        self.world.flag = False
        outer = self

        class Client:
            calls = 0
            result = None

            def describe_tools(self):
                return manifest()

            def bind_native_read(self, **kwargs):
                return {'read_only':True}

            def enumerate_native_references(self, **kwargs):
                from unittest.mock import Mock
                result=Mock(complete=True,references=(0,42))
                result.model_dump.return_value={'complete':True,'references':[0,42]}
                return result

            def validate_constraint_candidate(self, **kwargs):
                self.calls += 1
                cap = generated_capability(
                    outer.store.context,
                    outer.cap.command_name,
                    outer.cap.class_name,
                    kwargs["bindings"],
                    outer.cap.actor_field,
                )
                return self.result or validation(cap).model_copy(update={'country_id':cap.actor_country_id})

        class Operator:
            from types import SimpleNamespace
            catalog = SimpleNamespace(instance_id=30,build_id=outer.sdk['build_id'],
                sdk_fingerprint=outer.context['sdk_fingerprint'])
            output = Path(outer.temp.name) / "operator"
            calls = 0
            fail = False
            paused = True

            def status(self):
                return {
                    "world_identity": 20,
                    "instance_id": 30,
                    "country_id": 0,
                    "game_date": 42,
                    "paused": self.paused,
                    "pause_owned": True,
                }

            def submit_typed(
                self, command, identity, bindings, actor, proof, cls, query, **kwargs
            ):
                self.calls += 1
                if self.fail:
                    raise OSError("timeout after possible Post")
                before = self.status()
                outer.world.flag = not outer.world.flag
                after = self.status()
                row = receipt(outer.cap)
                row["effect_query"] = query(before, after)
                row["before"], row["after"] = before, after
                return row

        self.client, self.op = Client(), Operator()
        self.provider = PhaseTwoCapabilityProvider(
            self.client,
            self.context,
            self.sdk,
            self.store,
            Path(self.temp.name) / "requests",
            world=self.world,
        )

    def make(self, command, extra=()):
        cap = generated_capability(
            self.store.context,
            command,
            "CFixture",
            (
                B(
                    field="country",
                    storage_kind="ref",
                    reference_type="CCountry",
                    value=0,
                ),
                *extra,
            ),
            "country",
        )
        self.store.validated(cap, validation(cap))
        return cap

    def execute(self, rid="request", target=None, country=0):
        with self.provider.using_operator(self.op):
            return self.provider.execute(
                request_id=rid,
                action_type=self.cap.tool.action_type,
                country_id=country,
                target=self.cap.target if target is None else target,
                candidate_id=self.cap.candidate_id,
            )

    def test_first_native_valid_dispatch_rechecks_and_automatically_promotes(self):
        result = self.execute()
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(self.client.calls, 1)
        self.assertEqual(self.op.calls, 1)
        self.assertEqual(
            self.store.get(self.cap.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED
        )
        self.assertEqual(self.execute().outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(self.op.calls, 1)

    def test_without_effect_query_fresh_validation_post_and_terminal_execution_still_work(self):
        self.cap = self.make("example_without_effect_query")
        result = self.execute()
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(result.evidence["capability_phase"], "execution_observed")
        self.assertEqual(self.client.calls, 1)
        self.assertEqual(self.op.calls, 1)
        row = result.evidence["execution_receipt"]
        self.assertIsNone(row["effect_query"])
        self.assertFalse(row["unattributed_state_delta"]["effect_attributed"])
        self.assertFalse(self.store.get(self.cap.candidate_id).effect_evidence)
        self.assertFalse(self.store.pending())
        self.execute()
        self.assertEqual(self.op.calls, 1)

    def test_current_native_rejection_never_posts(self):
        self.client.result = validation(self.cap).model_copy(
            update={"status": "native_invalid", "native_is_valid": False}
        )
        result = self.execute()
        self.assertEqual(result.outcome, NativeRuntimeOutcome.REJECTED)
        self.assertEqual(self.op.calls, 0)
        self.assertFalse(self.store.pending())

    def test_different_target_and_actor_do_not_reuse_native_valid(self):
        for kwargs in ({"target": {"different": 1}}, {"country": 1}):
            self.assertEqual(
                self.execute(**kwargs).outcome, NativeRuntimeOutcome.REJECTED
            )
        self.assertEqual(self.client.calls, 0)
        self.assertEqual(self.op.calls, 0)

    def test_uncertain_post_blocks_new_request_id_and_restart(self):
        self.op.fail = True
        self.assertEqual(self.execute().outcome, NativeRuntimeOutcome.PENDING)
        self.assertEqual(self.execute("new-id").outcome, NativeRuntimeOutcome.REJECTED)
        self.assertEqual(self.execute().outcome, NativeRuntimeOutcome.PENDING)
        self.assertEqual(self.op.calls, 1)
        reopened = NativeCapabilityStore(self.store.path, self.store.context)
        self.assertEqual(len(reopened.pending()), 1)

    def test_native_exception_is_isolated_and_not_posted(self):
        self.client.result = validation(self.cap).model_copy(
            update={"status": "call_exception", "native_is_valid": None}
        )
        self.assertEqual(self.execute().outcome, NativeRuntimeOutcome.REJECTED)
        self.assertTrue(self.provider.native_suspended)
        self.assertEqual(self.op.calls, 0)

    def test_template_ownership_and_empty_scope_not_implied_by_isvalid(self):
        self.cap = self.make(
            "copy_fleet_template_command",
            (
                B(
                    field="template",
                    storage_kind="ref",
                    reference_type="CFleetTemplate",
                    value=0x01000001,
                ),
            ),
        )
        self.world.owned = ()
        self.assertEqual(self.execute("foreign").outcome, NativeRuntimeOutcome.REJECTED)
        self.assertEqual(self.client.calls, 0)
        self.assertEqual(self.op.calls, 0)
        self.world.owned = (0x01000001,)
        self.world.entries = 2
        self.store.validated(self.cap, validation(self.cap))
        self.assertEqual(
            self.execute("populated").outcome, NativeRuntimeOutcome.REJECTED
        )
        self.assertEqual(self.op.calls, 0)

    def test_effect_requires_actual_change_and_retirement_not_just_absence(self):
        cap = self.make(
            "toggle_restricted_system_command",
            (
                B(
                    field="system",
                    storage_kind="ref",
                    reference_type="CGalacticObject",
                    value=1,
                ),
                B(field="setting", storage_kind="bool", reference_type="", value=1),
            ),
        )
        self.assertFalse(
            effect_matches(
                cap,
                {"kind": "system_restriction", "refs": [1]},
                {"kind": "system_restriction", "refs": [1]},
            )
        )
        self.assertTrue(
            effect_already_satisfied(cap, {"kind": "system_restriction", "refs": [1]})
        )
        self.assertFalse(
            effect_already_satisfied(cap, {"kind": "system_restriction", "refs": []})
        )
        cap = self.make(
            "destroy_fleet_template_command",
            (
                B(
                    field="template",
                    storage_kind="ref",
                    reference_type="CFleetTemplate",
                    value=1,
                ),
            ),
        )
        before = {"kind": "empty_owned_fleet_template", "refs": [1, 2]}
        after = {"kind": "empty_owned_fleet_template", "refs": [2], "retired_state": {}}
        self.assertFalse(effect_matches(cap, before, after))
        after["retired_state"] = {"marked_for_removal": True}
        self.assertTrue(effect_matches(cap, before, after))

    def test_new_public_parameters_need_their_own_native_validation(self):
        self.cap = self.make(
            "toggle_restricted_system_command",
            (
                B(
                    field="system",
                    storage_kind="ref",
                    reference_type="CGalacticObject",
                    value=1,
                ),
                B(field="setting", storage_kind="bool", reference_type="", value=1),
            ),
        )
        self.world.restricted_systems = lambda country: ()
        prepared = self.provider.prepare(
            action_type="set_system_restriction",
            country_id=0,
            target={"system_id": 0x01000002, "restricted": False},
            operator=self.op,
        )
        self.assertNotEqual(prepared.candidate_id, self.cap.candidate_id)
        self.assertEqual(self.client.calls, 1)
        self.assertEqual(self.op.calls, 0)
        self.assertEqual(prepared.phase, CapabilityPhase.NATIVE_VALID)
        self.assertEqual(
            prepared.target, {"system_id": 0x01000002, "restricted": False}
        )

    def test_same_contract_prepares_another_actor_without_a_country_adapter(self):
        prepared = self.provider.prepare(
            action_type=self.cap.tool.action_type,
            country_id=0x01000002,
            target={},
            operator=self.op,
        )
        self.assertEqual(prepared.actor_country_id, 0x01000002)
        self.assertEqual(
            self.store.contract_identity(self.cap),
            self.store.contract_identity(prepared),
        )
        self.assertEqual(len(self.store.contracts()), 1)
        self.assertEqual(self.client.calls, 1)
        self.assertEqual(self.op.calls, 0)

    def test_automatic_invocation_reuses_a_generic_contract_from_another_actor(self):
        self.store = NativeCapabilityStore(
            Path(self.temp.name) / "generic-only.sqlite3", self.store.context
        )
        self.provider.store = self.store
        original = generated_capability(
            self.store.context,
            self.cap.command_name,
            self.cap.class_name,
            (self.cap.bindings[0].model_copy(update={"value": 42}),),
            "country",
        )
        self.store.validated(original, validation(original).model_copy(update={'country_id':original.actor_country_id}))
        self.world.references = lambda kind, limit: (0, 42)
        attempts = {}
        prepared = prepare_parameterless_contract(
            self.provider, self.op, attempted=attempts
        )
        self.assertEqual(prepared.actor_country_id, 0)
        self.assertEqual(self.store.get(original.candidate_id).actor_country_id, 42)
        self.assertEqual(len(self.store.contracts()), 1)
        self.assertEqual(self.client.calls, 1)
        self.assertIsNone(
            prepare_parameterless_contract(self.provider, self.op, attempted=attempts)
        )

    def test_uncertain_preparation_isolated_without_post(self):
        def uncertain(**kwargs):
            raise OSError("validation transport disconnected")

        self.client.validate_constraint_candidate = uncertain
        with self.assertRaises(OSError):
            self.provider.prepare(
                action_type=self.cap.tool.action_type,
                country_id=0,
                target={},
                operator=self.op,
            )
        self.assertTrue(self.provider.native_suspended)
        self.assertEqual(self.op.calls, 0)


if __name__ == "__main__":
    unittest.main()
