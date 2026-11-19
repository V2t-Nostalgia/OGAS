import struct
import unittest
from types import SimpleNamespace

from phase2_state import (
    ReadOnlyWorld, SCALAR_EFFECTS, OBJECT_COUNTRY_QUERIES, COLONY_CARRIER_QUERY,
    REFERENCE_ROLE_QUERIES, REFERENCE_PARAMETER_CONTROLS,
    REFERENCE_MEMBERSHIP_QUERIES, REFERENCE_MEMBERSHIP_DEFINITIONS,
    DEFINITION_CONTEXT_QUERIES,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding as B


class PhaseTwoStateTests(unittest.TestCase):
    def test_unattributed_state_witness_only_reads_sdk_proven_bounded_prefixes(self):
        from unittest.mock import Mock
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.refresh = Mock()
        reader.context = {"world_identity":20}
        reader.sdk = {"build_id":"exact", "object_databases":[
            {"class":"CCountry", "id_offset":8}, {"class":"CLeader", "id_offset":8}]}
        reader.object = Mock(return_value=0x1000)
        reader.read = Mock(return_value=b'\x00'*12)
        candidate = SimpleNamespace(actor_country_id=1, bindings=(
            B(field='country',storage_kind='ref',reference_type='CCountry',value=1),
            B(field='leaders',storage_kind='reference_array',reference_type='CLeader',value=0,
              reference_ids=tuple(range(100,116)))))
        value = reader.command_state_witness(candidate)
        self.assertEqual(len(value['objects']),16)
        self.assertTrue(value['truncated'])
        self.assertFalse(value['effect_attributed'])
        self.assertEqual(value['bytes_read'],16*12)
        self.assertEqual({call.args[1] for call in reader.read.call_args_list},{12})
        reader.object.side_effect = ValueError('Reference generation changed')
        value = reader.command_state_witness(candidate)
        self.assertEqual(value['bytes_read'],0)
        self.assertTrue(all(row['status']=='unavailable' for row in value['objects']))
    def definition_context_fixture(self):
        reader, memory, objects, refs = self.membership_fixture()
        actor, _, colony = refs[:3]
        jobs = (0x02000011, 0x03000012)
        objects.update({('CPopJob', jobs[0]): 0x12000, ('CPopJob', jobs[1]): 0x13000})
        memory.update({q['rva']: bytes.fromhex(q['signature'])
                       for q in DEFINITION_CONTEXT_QUERIES['CJobType']['signatures']})
        memory.update({0x2038: struct.pack('<Q', 0x14000), 0x2044: struct.pack('<i', 2),
            0x14000: struct.pack('<II', *jobs), 0x12018: struct.pack('<Q', 0x15000),
            0x13018: struct.pack('<Q', 0x16000), 0x121b0: struct.pack('<I', colony),
            0x131b0: struct.pack('<I', colony)})
        definitions = {'absent_definition': 0x17000, 'member_a': 0x15000, 'member_b': 0x16000}
        reader.definitions = lambda _: dict(definitions)
        reader.sdk['commands'][0]['fields'] = [{'name': 'c', 'definition_type': 'CJobType'}]
        return reader, memory, objects, definitions, (actor, colony, *jobs)

    def test_definition_context_uses_current_typed_members_and_rechecks_invocation(self):
        reader, memory, _, _, refs = self.definition_context_fixture()
        actor, colony, first, _ = refs
        values = reader.definition_context_candidates('CJobType', colony)
        self.assertEqual(set(values), {'member_a', 'member_b'})
        self.assertEqual(values['member_a'], {'kind': 'current_native_member_definition',
            'definition_type': 'CJobType', 'definition_key': 'member_a', 'context_type': 'CColony',
            'context_reference': colony, 'member_type': 'CPopJob', 'member_reference': first,
            'query_rva': 42386176})
        bindings = (B(field='a', storage_kind='ref', reference_type='CCountry', value=actor),
                    B(field='b', storage_kind='ref', reference_type='CColony', value=colony),
                    B(field='c', storage_kind='definition_pointer', reference_type='CJobType',
                      value=0, text_value='member_a'))
        reader.check_reference_parameters('CFixture', bindings)
        reader.check_reference_parameters('CFixture', (*bindings[:2], bindings[2].model_copy(
            update={'reference_type': ''})))
        with self.assertRaisesRegex(ValueError, 'SDK type'):
            reader.check_reference_parameters('CFixture', (*bindings[:2], bindings[2].model_copy(
                update={'reference_type': 'CUnrelatedDefinition'})))
        with self.assertRaisesRegex(ValueError, 'one recovered native context'):
            reader.check_reference_parameters('CFixture', (bindings[0], bindings[2]))
        with self.assertRaisesRegex(ValueError, 'not a current member'):
            reader.check_reference_parameters('CFixture', (*bindings[:2], bindings[2].model_copy(
                update={'text_value': 'absent_definition'})))
        memory[0x2044] = struct.pack('<i', 0)
        self.assertFalse(reader.definition_context_candidates('CJobType', colony))
        with self.assertRaisesRegex(ValueError, 'not a current member'):
            reader.check_reference_parameters('CFixture', bindings)

    def test_definition_membership_refuses_ambiguity_stale_refs_bounds_and_broken_backlinks(self):
        for address, changed, message in (
            (0x14000, struct.pack('<II', 0x02000011, 0x02000011), 'Duplicate'),
            (0x14000, struct.pack('<II', 0x04000011, 0x03000012), 'generation'),
            (0x2044, struct.pack('<i', -1), 'query budget'),
            (0x2044, struct.pack('<i', 1025), 'query budget'),
            (0x12018, struct.pack('<Q', 0), 'current native database'),
            (0x13018, struct.pack('<Q', 0x15000), 'Ambiguous definition'),
            (0x121b0, struct.pack('<I', 0x02000003), 'another context'),
        ):
            reader, memory, _, _, refs = self.definition_context_fixture()
            memory[address] = changed
            with self.subTest(address=address, message=message), self.assertRaisesRegex(ValueError, message):
                reader.definition_context_candidates('CJobType', refs[1])
        for query in DEFINITION_CONTEXT_QUERIES['CJobType']['signatures']:
            reader, memory, _, _, refs = self.definition_context_fixture()
            memory[query['rva']] = bytes(len(memory[query['rva']]))
            with self.subTest(rva=query['rva']), self.assertRaisesRegex(ValueError, 'signature'):
                reader.definition_context_candidates('CJobType', refs[1])

    def test_definition_context_rejects_pointer_collection_key_and_backlink_races(self):
        for address, changed in ((0x14000, struct.pack('<II', 0x03000012, 0x02000011)),
                                  (0x12018, struct.pack('<Q', 0x16000)),
                                  (0x121b0, struct.pack('<I', 0x02000003))):
            reader, _, _, _, refs = self.definition_context_fixture()
            read, count = reader.read, 0
            def changing(addr, size):
                nonlocal count
                if addr == address:
                    count += 1
                    if count >= 2:
                        return changed[:size]
                return read(addr, size)
            reader.read = changing
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, 'changed during query'):
                reader.definition_context_candidates('CJobType', refs[1])
        reader, _, _, definitions, refs = self.definition_context_fixture()
        count = 0
        def changing_definitions(_):
            nonlocal count
            count += 1
            return dict(definitions) if count == 1 else {**definitions, 'member_a': 0x17000}
        reader.definitions = changing_definitions
        with self.assertRaisesRegex(ValueError, 'changed during query'):
            reader.definition_context_candidates('CJobType', refs[1])

    def membership_fixture(self):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base = 0
        reader.refresh = lambda: None
        actor, other, colony, district, zone, building, external, design, shared = range(0x01000001, 0x0100000a)
        objects = {('CCountry', actor): 0x1000, ('CCountry', other): 0x11000,
            ('CColony', colony): 0x2000, ('CDistrict', district): 0x3000, ('CZone', zone): 0x4000,
            ('CBuilding', building): 0x5000, ('CBuilding', external): 0x6000,
            ('CShipDesign', design): 0x7000, ('CShipDesign', shared): 0x8000}
        def lookup(kind, ref):
            if (kind, ref) not in objects:
                raise ValueError('Reference generation changed')
            return objects[kind, ref]
        reader.object = lookup
        memory = {q['rva']: bytes.fromhex(q['signature'])
                  for queries in REFERENCE_MEMBERSHIP_QUERIES.values() for q in queries}
        for parent, data_offset, count_offset, data, refs in (
            (0x1000, 0x19d0, 0x19dc, 0x9000, (design, shared)),
            (0x11000, 0x19d0, 0x19dc, 0x9100, ()),
            (0x2000, 0x88, 0x94, 0xa000, (district,)),
            (0x3000, 0x30, 0x3c, 0xa100, (zone,)),
            (0x4000, 0x1a8, 0x1b4, 0xa200, (building, external)),
        ):
            memory[parent+data_offset] = struct.pack('<Q', data)
            memory[parent+count_offset] = struct.pack('<i', len(refs))
            memory[data] = b''.join(struct.pack('<I', ref) for ref in refs)
        db = REFERENCE_MEMBERSHIP_DEFINITIONS['CBuildingType']
        memory.update({db['database_rva']: struct.pack('<Q', 0xb000),
            db['rva']: bytes.fromhex(db['signature']),
            0xb050: struct.pack('<Q', 0xb100), 0xb05c: struct.pack('<i', 2),
            0xb100: struct.pack('<QQ', 0xd000, 0xf000),
            0x5020: struct.pack('<Q', 0xd000), 0x6020: struct.pack('<Q', 0xf000),
            0xe8a0: struct.pack('<i', 0), 0x108a0: struct.pack('<i', 1),
            0x712c: struct.pack('<i', 0), 0x812c: struct.pack('<i', 1)})
        reader.sdk = {'definition_databases': [],
            'commands': [{'class': 'CFixture', 'is_valid': 1, 'fields': []}]}
        reader.read = lambda address, size: memory[address][:size]
        reader.u64 = lambda address: struct.unpack('<Q', reader.read(address, 8))[0]
        reader.i32 = lambda address: struct.unpack('<i', reader.read(address, 4))[0]
        reader.colony_owner = lambda identity: actor if identity == colony else other
        reader.country_colonies = lambda country: (colony,) if country == actor else ()
        return reader, memory, objects, (actor, other, colony, district, zone, building, external, design, shared)

    def test_current_building_context_and_exact_design_collection_are_reusable_roles(self):
        reader, _, objects, refs = self.membership_fixture()
        actor, other, colony, district, zone, building, external, design, shared = refs
        buildings = reader.reference_role_candidates('CBuilding', actor)
        self.assertEqual(set(buildings), {building})
        self.assertEqual(buildings[building], {'role': 'owned_colony_zone_building', 'country': actor,
            'reference': building, 'colony': colony, 'district': district, 'zone': zone, 'owner_type': 0})
        self.assertEqual(reader.reference_role('CBuilding', building, actor), buildings[building])
        self.assertEqual(set(reader.reference_role_candidates('CShipDesign', actor)), {design})
        self.assertEqual(reader.reference_role('CShipDesign', design, actor)['role'], 'country_design_collection_member')
        # A DB object or a name-equivalent design is not an exact collection member.
        objects['CShipDesign', design+0x01000000] = 0x7000
        for typ, ref, country in (('CShipDesign', design+0x01000000, actor),
                                  ('CShipDesign', shared, actor), ('CBuilding', external, actor),
                                  ('CBuilding', building, other)):
            with self.subTest(kind=typ, ref=ref, country=country), self.assertRaisesRegex(ValueError, 'collection member'):
                reader.reference_role(typ, ref, country)
        bindings = (B(field='actor', storage_kind='ref', reference_type='CCountry', value=actor),
                    B(field='host', storage_kind='ref', reference_type='CColony', value=colony),
                    B(field='target', storage_kind='ref', reference_type='CBuilding', value=building))
        reader.check_reference_parameters('CFixture', bindings)
        with self.assertRaisesRegex(ValueError, 'supplied Colony context'):
            reader.check_reference_parameters('CFixture', (bindings[0], bindings[1].model_copy(update={'value': colony+1}), bindings[2]))
        with self.assertRaisesRegex(ValueError, 'one recovered Country and Colony'):
            reader.check_reference_parameters('CFixture', (bindings[0], bindings[2]))
        array = B(field='targets', storage_kind='reference_array', reference_type='CBuilding',
                  value=0, reference_ids=(building,))
        reader.check_reference_parameters('CFixture', (*bindings[:2], array))
        for refs in ((building, external), ()):
            with self.subTest(refs=refs), self.assertRaisesRegex(ValueError, 'supplied Colony context'):
                reader.check_reference_parameters('CFixture', (*bindings[:2], array.model_copy(
                    update={'reference_ids': refs})))

    def test_membership_lists_signatures_full_refs_and_budgets_are_enforced(self):
        for kind, queries in REFERENCE_MEMBERSHIP_QUERIES.items():
            for query in queries:
                reader, memory, _, refs = self.membership_fixture()
                memory[query['rva']] = bytes(len(memory[query['rva']]))
                with self.subTest(kind=kind, rva=query['rva']), self.assertRaisesRegex(ValueError, 'signature'):
                    reader.reference_role_candidates(kind, refs[0])
        for address, changed, message in (
            (0xa200, struct.pack('<II', 0x01000006, 0x01000006), 'Duplicate'),
            (0xa200, struct.pack('<II', 0x02000006, 0x01000007), 'generation'),
            (0xa100, struct.pack('<I', 0x02000005), 'generation'),
            (0xa000, struct.pack('<I', 0x02000004), 'generation'),
            (0x41b4, struct.pack('<i', 129), 'query budget'),
            (0x2094, struct.pack('<i', -1), 'query budget'),
            (0x5020, struct.pack('<Q', 0x12345678), 'current native database'),
        ):
            reader, memory, _, refs = self.membership_fixture()
            memory[address] = changed
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, message):
                reader.reference_role_candidates('CBuilding', refs[0])
        reader, memory, _, refs = self.membership_fixture()
        memory[0x29dc] = struct.pack('<i', 1025)
        with self.assertRaisesRegex(ValueError, 'query budget'):
            reader.reference_role_candidates('CShipDesign', refs[0])
        reader.country_colonies = lambda _: tuple(range(129))
        with self.assertRaisesRegex(ValueError, 'colony budget'):
            reader.reference_role_candidates('CBuilding', refs[0])

    def test_membership_projection_rejects_parent_list_and_field_races(self):
        for address, new_value in ((0xa200, struct.pack('<II', 0x01000007, 0x01000006)),
                                    (0x5020, struct.pack('<Q', 0xf000)),
                                    (0xe8a0, struct.pack('<i', 1)),
                                    (0x712c, struct.pack('<i', 1))):
            reader, _, _, refs = self.membership_fixture()
            read, count = reader.read, 0
            def changing(addr, size):
                nonlocal count
                if addr == address:
                    count += 1
                    if count >= 2:
                        return new_value[:size]
                return read(addr, size)
            reader.read = changing
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, 'changed during query'):
                reader.reference_role_candidates('CShipDesign' if address == 0x712c else 'CBuilding', refs[0])
        reader, _, _, refs = self.membership_fixture()
        count = 0
        def colonies(_):
            nonlocal count
            count += 1
            return (refs[2],) if count == 1 else ()
        reader.country_colonies = colonies
        with self.assertRaisesRegex(ValueError, 'Colony list changed'):
            reader.reference_role_candidates('CBuilding', refs[0])

    def test_native_provider_definition_database_and_vacant_zone_slots_are_reused(self):
        reader, memory, _, refs = self.membership_fixture()
        # CDistrict::RemoveZone writes the null full-ref sentinel, not a live ID.
        memory[0x303c] = struct.pack('<i', 3)
        memory[0xa100] = struct.pack('<III', 0xffffffff, refs[4], 0xffffffff)
        self.assertEqual(set(reader.reference_role_candidates('CBuilding', refs[0])), {refs[5]})
        self.assertFalse(reader.sdk['definition_databases'])
        for address, changed in ((0xb05c, struct.pack('<i', 4097)),
                                 (REFERENCE_MEMBERSHIP_DEFINITIONS['CBuildingType']['rva'], bytes(11))):
            original = memory[address]
            memory[address] = changed
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, 'budget|signature'):
                reader.reference_role_candidates('CBuilding', refs[0])
            memory[address] = original

    def role_fixture(self):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base = 0
        reader.refresh = lambda: None
        reader.context = {'world_identity': 0x9000}
        actor, other, mission, resolution = 0x01000001, 0x02000002, 0x03000003, 0x04000004
        objects = {('CCountry', actor): 0x1000, ('CCountry', other): 0x2000,
                   ('CMission', mission): 0x3000, ('CResolution', resolution): 0x4000}
        def lookup(kind, ref):
            if (kind, ref) not in objects:
                raise ValueError('Reference generation changed')
            return objects[kind, ref]
        reader.object = lookup
        signatures = {q['rva']: bytes.fromhex(q['signature']) for q in REFERENCE_ROLE_QUERIES.values()}
        signatures.update({q['rva']: bytes.fromhex(q['signature']) for q in REFERENCE_PARAMETER_CONTROLS})
        memory = {0x3190: struct.pack('<II', 0xFFFFFFFF, other),
                  0x8000: struct.pack('<I', actor)}
        qwords = {0x9748: 0x7000, 0x7188: 0x8000}
        dwords = {0x7194: 1}
        reader.read = lambda address, size: (signatures[address] if address in signatures else memory[address])[:size]
        reader.u64 = lambda address: qwords[address]
        reader.i32 = lambda address: dwords[address]
        return reader, memory, qwords, dwords, objects, signatures, (actor, other, mission, resolution)

    def test_reference_roles_are_not_owner_or_proposer_relations(self):
        reader, memory, _, _, _, _, refs = self.role_fixture()
        actor, other, mission, resolution = refs
        self.assertEqual(reader.reference_role('CMission', mission, actor)['role'], 'unassigned_operator_candidate')
        memory[0x3190] = struct.pack('<II', actor, other)
        self.assertEqual(reader.reference_role('CMission', mission, actor)['role'], 'operator')
        memory[0x3190] = struct.pack('<II', other, actor)
        self.assertEqual(reader.reference_role('CMission', mission, actor)['role'], 'issuer')
        memory[0x3190] = struct.pack('<II', other, 0xFFFFFFFF)
        with self.assertRaisesRegex(ValueError, 'no current Mission participation'):
            reader.reference_role('CMission', mission, actor)
        self.assertEqual(reader.reference_role('CResolution', resolution, actor)['role'], 'community_member')
        with self.assertRaisesRegex(ValueError, 'not a current Community member'):
            reader.reference_role('CResolution', resolution, other)
        with self.assertRaisesRegex(ValueError, 'not recovered'):
            reader.reference_role('CUnrecoveredFixture', mission, actor)

    def test_role_queries_reject_stale_generation_bounds_duplicates_and_races(self):
        reader, memory, _, dwords, objects, signatures, refs = self.role_fixture()
        actor, other, mission, resolution = refs
        memory[0x3190] = struct.pack('<II', other + 0x01000000, actor)
        with self.assertRaisesRegex(ValueError, 'generation'):
            reader.reference_role('CMission', mission, actor)
        memory[0x3190] = struct.pack('<II', 0xFFFFFFFF, other)
        read = reader.read
        count = 0
        def changing(address, size):
            nonlocal count
            if address == 0x3190:
                count += 1
                if count == 2:
                    return struct.pack('<II', actor, other)
            return read(address, size)
        reader.read = changing
        with self.assertRaisesRegex(ValueError, 'roles changed'):
            reader.reference_role('CMission', mission, actor)
        reader.read = read
        dwords[0x7194] = 4097
        with self.assertRaisesRegex(ValueError, 'query budget'):
            reader.community_members()
        dwords[0x7194] = 2
        memory[0x8000] = struct.pack('<II', actor, actor)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            reader.community_members()
        dwords[0x7194] = 1
        memory[0x8000] = struct.pack('<I', actor + 0x01000000)
        with self.assertRaisesRegex(ValueError, 'generation'):
            reader.community_members()
        objects['CCountry', actor + 0x01000000] = 0x5000
        with self.assertRaisesRegex(ValueError, 'not a current Community member'):
            reader.reference_role('CResolution', resolution, actor)
        memory[0x8000] = struct.pack('<I', actor)
        count = 0
        def membership_changes(address, size):
            nonlocal count
            if address == 0x8000:
                count += 1
                if count == 2:
                    return struct.pack('<I', other)
            return read(address, size)
        reader.read = membership_changes
        with self.assertRaisesRegex(ValueError, 'membership changed'):
            reader.community_members()
        reader.read = read
        for query in REFERENCE_ROLE_QUERIES.values():
            original = signatures[query['rva']]
            signatures[query['rva']] = bytes(len(original))
            with self.assertRaisesRegex(ValueError, 'signature'):
                if 'operator_offset' in query:
                    reader.reference_role('CMission', mission, actor)
                else:
                    reader.community_members()
            signatures[query['rva']] = original

    def test_native_validation_bypass_constraint_uses_sdk_offset_not_field_name(self):
        reader, _, _, _, _, signatures, _ = self.role_fixture()
        control = REFERENCE_PARAMETER_CONTROLS[0]
        command = {'class': 'CFixture', 'is_valid': control['validator_rva'],
                   'fields': [{'name': 'neutral_field', 'kind': 'bool', 'linux_off': 40}]}
        reader.sdk = {'commands': [command]}
        self.assertEqual(reader.reference_parameter_controls(command)['neutral_field']['value'], 0)
        binding = B(field='neutral_field', storage_kind='bool', reference_type='', value=0)
        reader.check_reference_parameters('CFixture', (binding,))
        with self.assertRaisesRegex(ValueError, 'bypass is outside'):
            reader.check_reference_parameters('CFixture', (binding.model_copy(update={'value': 1}),))
        with self.assertRaisesRegex(ValueError, 'bypass is outside'):
            reader.check_reference_parameters('CFixture', ())
        command['fields'][0]['linux_off'] = 41
        with self.assertRaisesRegex(ValueError, 'differs from SDK'):
            reader.reference_parameter_controls(command)
        command['fields'][0]['linux_off'] = 40
        signatures[control['rva']] = bytes(len(signatures[control['rva']]))
        with self.assertRaisesRegex(ValueError, 'branch signature'):
            reader.reference_parameter_controls(command)
        self.assertEqual(reader.reference_parameter_controls({'is_valid': 1}), {})

    def test_object_country_queries_preserve_generation_and_reject_changes(self):
        from unittest.mock import Mock
        for kind,query in OBJECT_COUNTRY_QUERIES.items():
            if query.get('through_queue') or query.get('through_object'):
                continue
            with self.subTest(kind=kind):
                reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
                from iag.stellaris.execution.native_world_layout import LAYOUT_452
                reader.layout = LAYOUT_452
                reader.base=0;reader.refresh=lambda:None
                signature=bytes.fromhex(query['signature'])
                reader.read=lambda address,size:signature
                reader.object=Mock(return_value=0x1000)
                reader.u32=Mock(side_effect=[0x02000004,0x02000004])
                reader.fleet_controller=Mock(return_value=0x03000005)
                expected=0x03000005 if kind=='CShip' else 0x02000004
                self.assertEqual(reader.object_country(kind,0x04000006),expected)
                reader.object.assert_any_call(kind,0x04000006)
                reader.object.assert_any_call('CCountry',expected)
                if kind=='CShip':reader.fleet_controller.assert_called_once_with(0x02000004)
                reader.u32=Mock(side_effect=[0x02000004,0x03000004])
                with self.assertRaisesRegex(ValueError,'changed during query'):
                    reader.object_country(kind,0x04000006)
                reader.read=lambda address,size:bytes(size)
                with self.assertRaisesRegex(ValueError,'signature'):
                    reader.object_country(kind,0x04000006)
        with self.assertRaisesRegex(ValueError,'not recovered'):
            reader.object_country('CArchaeologicalSite',1)

    def colony_carrier_fixture(self, tag):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base = 0
        reader.refresh = lambda: None
        colony, carrier, owner, fleet, controller = (0x01000001, 0x02000002, 0x03000003,
                                                    0x04000004, 0x05000005)
        variant = COLONY_CARRIER_QUERY['variants'][tag]
        objects = {('CColony', colony): 0x1000, (variant['type'], carrier): 0x2000,
                   ('CCountry', owner): 0x3000, ('CFleet', fleet): 0x4000,
                   ('CCountry', controller): 0x5000}
        def lookup(kind, ref):
            if (kind, ref) not in objects:
                raise ValueError('Reference generation changed')
            return objects[kind, ref]
        reader.object = lookup
        interface = 0x2000 + variant['interface_offset']
        qwords = {interface: variant['vptr_rva'], variant['vptr_rva'] + 0x60: variant['owner_rva'],
                  86424056 + 8 * tag: variant['visitor_rva'], 0x2000: 0x8000,
                  0x8000 + 0xb0: 44875760}
        dwords = {interface + 0xb0: owner, 0x2000 + 0x9c0: fleet,
                  0x4000 + 0x44c: owner, 0x4000 + 0x448: controller,
                  0x2000 + 0x4a8: controller}
        memory = {0x1000 + 0xf70: struct.pack('<IB3s', carrier, tag, b'pad')}
        signatures = {q['rva']: bytes.fromhex(q['signature']) for q in OBJECT_COUNTRY_QUERIES.values()}
        for key in ('getter', 'lookup'):
            q = COLONY_CARRIER_QUERY[key]
            signatures[q['rva']] = bytes.fromhex(q['signature'])
        for stem in ('visitor', 'owner'):
            signatures[variant[stem + '_rva']] = bytes.fromhex(variant[stem + '_signature'])
        signatures[0x2917940] = bytes.fromhex('8b874c040000c3')
        signatures[0x2916560] = bytes.fromhex('8b8748040000c3')
        reader.read = lambda address, size: signatures[address] if address in signatures else memory[address]
        reader.u32 = lambda address: dwords[address]
        reader.u64 = lambda address: qwords[address]
        reader.country_colonies = lambda country: (colony,) if country == owner else ()
        return reader, memory, qwords, dwords, objects, (colony, carrier, owner, fleet, controller)

    def test_colony_carrier_owner_preserves_planet_ship_and_owner_controller_roles(self):
        for tag in (0, 1):
            with self.subTest(tag=tag):
                reader, memory, qwords, dwords, objects, refs = self.colony_carrier_fixture(tag)
                colony, _, owner, _, controller = refs
                self.assertNotEqual(owner, controller)
                self.assertEqual(reader.colony_owner(colony), owner)
                for kind in ('CPopJob', 'CPopGroup'):
                    query = OBJECT_COUNTRY_QUERIES[kind]
                    objects[kind, 0x06000006] = 0x6000
                    dwords[0x6000 + query['offset']] = colony
                    self.assertEqual(reader.object_country(kind, 0x06000006), owner)
                    dwords[0x6000 + query['offset']] = colony + 0x01000000
                    with self.assertRaisesRegex(ValueError, 'generation'):
                        reader.object_country(kind, 0x06000006)
                reader.country_colonies = lambda _: ()
                with self.assertRaisesRegex(ValueError, 'does not list'):
                    reader.colony_owner(colony)

    def test_colony_carrier_rejects_unknown_variant_virtual_target_signature_and_races(self):
        reader, memory, qwords, _, _, refs = self.colony_carrier_fixture(1)
        colony, carrier, _, _, _ = refs
        original = memory[0x1f70]
        memory[0x1f70] = struct.pack('<IB3s', carrier, 2, b'pad')
        with self.assertRaisesRegex(ValueError, 'variant is not recovered'):
            reader.colony_owner(colony)
        memory[0x1f70] = original
        variant = COLONY_CARRIER_QUERY['variants'][1]
        qwords[variant['vptr_rva'] + 0x60] += 1
        with self.assertRaisesRegex(ValueError, 'virtual implementation'):
            reader.colony_owner(colony)
        qwords[variant['vptr_rva'] + 0x60] -= 1
        qwords[86424056 + 8] += 1
        with self.assertRaisesRegex(ValueError, 'dispatch changed'):
            reader.colony_owner(colony)
        qwords[86424056 + 8] -= 1
        read = reader.read
        calls = 0
        def racing(address, size):
            nonlocal calls
            if address == 0x1f70:
                calls += 1
                if calls == 2:
                    return bytes(8)
            return read(address, size)
        reader.read = racing
        with self.assertRaisesRegex(ValueError, 'changed during query'):
            reader.colony_owner(colony)
        reader.read = lambda address, size: bytes(size)
        with self.assertRaisesRegex(ValueError, 'signature'):
            reader.colony_owner(colony)

    def test_starbase_uses_station_controller_not_colony_or_fleet_owner(self):
        reader, _, qwords, dwords, objects, refs = self.colony_carrier_fixture(1)
        _, carrier, owner, _, controller = refs
        objects['CStarbase', 0x06000006] = 0x6000
        dwords[0x6000 + 0x98] = carrier
        self.assertEqual(reader.object_country('CStarbase', 0x06000006), controller)
        self.assertNotEqual(controller, owner)
        qwords[0x8000 + 0xb0] += 1
        with self.assertRaisesRegex(ValueError, 'virtual query implementation'):
            reader.object_country('CStarbase', 0x06000006)

    def queue_fixture(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0;reader.refresh=lambda:None
        country,queue,item=0x04000003,0x03000002,0x02000001
        objects={('CCountry',country):0x4000,('CConstructionQueue',queue):0x2000,
                 ('CConstructionQueueItem',item):0x1000}
        def lookup(kind,ref):
            if (kind,ref) not in objects:
                raise ValueError('Reference generation changed')
            return objects[kind,ref]
        reader.object=lookup
        values={0x1020:queue,0x1024:0x05000006,0x2030:country}
        reader.u32=lambda address:values[address]
        reader.u64=lambda address:0x3000
        reader.i32=lambda address:1
        signatures={query['rva']:bytes.fromhex(query['signature'])
                    for query in OBJECT_COUNTRY_QUERIES.values()}
        signatures[35093344]=bytes.fromhex('8b4f2cb8ffffffff85c97e22488b7f208b760831d2662e0f1f84000000000090393497740a4883c2014839d175f2c389d0c3')
        memory={0x3000:struct.pack('<I',item)}
        reader.read=lambda address,size:signatures[address] if address in signatures else memory[address]
        return reader,values,memory,objects,(country,queue,item)

    def test_queue_country_uses_current_membership_not_paying_country(self):
        reader,values,_,_,(country,queue,item)=self.queue_fixture()
        self.assertNotEqual(values[0x1024],country)
        self.assertEqual(reader.object_country('CConstructionQueueItem',item),country)
        self.assertEqual(reader.queue_items(queue),(item,))
        values[0x1020]=0x04000002
        with self.assertRaisesRegex(ValueError,'generation'):
            reader.object_country('CConstructionQueueItem',item)

    def test_queue_member_backlink_duplicates_and_budget_are_checked(self):
        reader,values,memory,objects,(_,queue,item)=self.queue_fixture()
        values[0x1020]=0x04000002
        with self.assertRaisesRegex(ValueError,'backlink'):
            reader.queue_items(queue)
        values[0x1020]=queue
        reader.i32=lambda address:2
        memory[0x3000]=struct.pack('<II',item,item)
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            reader.queue_items(queue)
        reader.i32=lambda address:1025
        with self.assertRaisesRegex(ValueError,'budget'):
            reader.queue_items(queue)
        reader.i32=lambda address:1
        other=0x02000004
        objects['CConstructionQueueItem',other]=0x5000
        values[0x5020]=queue
        memory[0x3000]=struct.pack('<I',other)
        with self.assertRaisesRegex(ValueError,'not a current member'):
            reader.object_country('CConstructionQueueItem',item)

    def test_queue_members_reject_changed_native_signature_or_array(self):
        reader,_,memory,_,(_,queue,item)=self.queue_fixture()
        original=reader.read
        reads=0
        def changed(address,size):
            nonlocal reads
            if address==0x3000:
                reads+=1
                if reads==2:
                    return struct.pack('<I',item+1)
            return original(address,size)
        reader.read=changed
        with self.assertRaisesRegex(ValueError,'changed during query'):
            reader.queue_items(queue)
        reader.read=lambda address,size:bytes(size)
        with self.assertRaisesRegex(ValueError,'signature'):
            reader.queue_items(queue)

    def test_fleet_controller_is_signature_generation_and_stability_checked(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0;reader.refresh=lambda:None
        reader.read=lambda address,size:bytes.fromhex("8b8748040000c3")
        calls=[]
        def lookup(kind, ref):
            calls.append((kind,ref))
            if ref == 0xffffffff:
                raise ValueError("No unique recovered object database/reference")
            return 0x1000 if kind == "CFleet" else 0x2000
        reader.object=lookup
        reader.u32=lambda address:0x03000004
        self.assertEqual(reader.fleet_controller(0x02000005),0x03000004)
        self.assertIn(("CFleet",0x02000005),calls)
        self.assertIn(("CCountry",0x03000004),calls)
        from unittest.mock import Mock
        reader.u32=Mock(side_effect=[0x03000004,0x04000004])
        with self.assertRaisesRegex(ValueError,"changed during query"):
            reader.fleet_controller(0x02000005)
        reader.u32=lambda address:0xffffffff
        with self.assertRaisesRegex(ValueError,"reference"):
            reader.fleet_controller(0x02000005)
        reader.read=lambda address,size:bytes(size)
        with self.assertRaisesRegex(ValueError,"signature"):
            reader.fleet_controller(0x02000005)

    def test_human_ai_read_is_signature_bound_stable_and_separate_from_country(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0;reader.refresh=lambda:None
        getter=bytes.fromhex("488d05a905d403c3")
        execute=bytes.fromhex("5553504889fb408a6f1ce831d9d2ff408868798a5b1ce825d9d2ff8858734883c4085b5dc3")
        memory={0x19eb310:getter,0x1cbd9d0:execute,0x572b933:b'\x01\0\0\0\0\0\x01'}
        reader.read=lambda address,size:memory[address]
        self.assertEqual(reader.human_ai_state()['enabled'],True)
        self.assertEqual(reader.human_ai_state()['forced'],True)
        memory[0x572b933]=b'\x00\0\0\0\0\0\x00'
        self.assertFalse(reader.human_ai_state()['enabled'])
        memory[0x19eb310]=bytes(8)
        with self.assertRaisesRegex(ValueError,'signature'):
            reader.human_ai_state()

    def test_scalar_effects_share_masked_generation_checked_reader(self):
        from unittest.mock import Mock
        for command, spec in SCALAR_EFFECTS.items():
            with self.subTest(command=command):
                reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
                from iag.stellaris.execution.native_world_layout import LAYOUT_452
                reader.layout = LAYOUT_452
                reader.base=0;reader.refresh=lambda:None
                reader.object=lambda kind, identity:0x1000
                reader.country_colonies=lambda actor:(0x01000001,)
                reader.check_reference_parameters=Mock()
                identity=0 if spec['object_type']=='CCountry' else 0x01000001
                bindings=[B(field=spec['object_field'],storage_kind='ref',
                            reference_type=spec['object_type'],value=identity)]
                if spec['source_field']:
                    bindings.append(B(field=spec['source_field'],storage_kind='bool',reference_type='',value=1))
                candidate=SimpleNamespace(command_name=command,class_name='CFixture',actor_country_id=0,bindings=bindings)
                signatures={s['rva']:bytes.fromhex(s['hex']) for s in spec['signatures']}
                reader.u64=lambda address:0x5265348 if address==0x2000 else 0x2000
                reader.read=lambda address,size:signatures.get(address,spec['mask'].to_bytes(spec['width'],'little'))
                self.assertTrue(reader.scalar_effect(candidate)['value'])
                if spec['object_type']=='CBuilding':
                    reader.check_reference_parameters.assert_called_once_with(
                        'CFixture', bindings, parameter_witness=None)
                    reader.check_reference_parameters.reset_mock()
                    witness = object()
                    self.assertTrue(reader.scalar_effect(candidate, parameter_witness=witness)['value'])
                    reader.check_reference_parameters.assert_called_once_with(
                        'CFixture', bindings, parameter_witness=witness)
                if spec['object_type']=='CColony':
                    reader.country_colonies=lambda actor:()
                    with self.assertRaisesRegex(ValueError,'not owned'):
                        reader.scalar_effect(candidate)
                reader.read=lambda address,size:bytes(size)
                with self.assertRaisesRegex(ValueError,'signature'):
                    reader.scalar_effect(candidate)

    def test_building_effect_projection_uses_exact_execute_and_current_colony_context(self):
        reader, memory, _, refs = self.membership_fixture()
        actor, _, colony, _, _, building = refs[:6]
        spec = SCALAR_EFFECTS['toggle_building_enabled_command']
        for signature in spec['signatures']:
            memory[signature['rva']] = bytes.fromhex(signature['hex'])
        bindings = (B(field='country', storage_kind='ref', reference_type='CCountry', value=actor),
                    B(field='colony', storage_kind='ref', reference_type='CColony', value=colony),
                    B(field='building', storage_kind='ref', reference_type='CBuilding', value=building))
        candidate = SimpleNamespace(command_name='toggle_building_enabled_command', class_name='CFixture',
                                    actor_country_id=actor, bindings=bindings)
        for flags, disabled in ((0, False), (1, False), (2, True), (3, True)):
            memory[0x51a8] = struct.pack('<I', flags)
            self.assertEqual(reader.scalar_effect(candidate), {'kind': 'scalar_bit', 'value': disabled,
                'desired': None, 'object_type': 'CBuilding', 'object_ref': building})
        candidate.bindings = (bindings[0], bindings[1].model_copy(update={'value': colony+1}), bindings[2])
        with self.assertRaisesRegex(ValueError, 'supplied Colony context'):
            reader.scalar_effect(candidate)

    def test_ai_toggle_uses_proven_bit_and_rejects_other_ai_modules(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0;reader.refresh=lambda:None
        reader.object=lambda kind,identity:0x1000
        memory={0x1000+0x1ad8:0x2000,0x2000:0x5265338+16}
        reader.u64=lambda address:memory[address]
        signatures={0x26f8a90:bytes.fromhex("8b874805000083e0fd8d0470898748050000c3"),
                    0x22ad90a:bytes.fromhex("488bb9d81a0000")}
        flags=2
        reader.read=lambda address,size:signatures[address] if address in signatures else struct.pack("<I",flags)
        self.assertTrue(reader.country_ai_needs_stations(0))
        flags=4
        self.assertFalse(reader.country_ai_needs_stations(0))
        memory[0x2000]=0x9999
        with self.assertRaisesRegex(ValueError,"implementation"):reader.country_ai_needs_stations(0)
    def test_market_currency_comes_from_loaded_defines_not_energy_assumption(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0x1000
        reader.read=lambda address,size:bytes.fromhex("488d056985a003488b38488d35978ea203e9baa93200")
        expected=reader.base+0x1d4bd3a+7+0x3a28e97
        reader.cstring=lambda address:"trade" if address==expected else "wrong"
        reader.definitions=lambda kind:{"energy":0x5000,"trade":0x6000}
        self.assertEqual(reader.market_currency(),"trade")

    def test_resource_readback_preserves_signed_raw_values(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0x1000
        reader.refresh=lambda:None
        reader.object=lambda kind,identity:0x2000
        values={0x2000+0x2a50:0x5000,0x5000:reader.base+86313576+16,0x5010:0x2000,
            reader.base+86313576+16+0x98:reader.base+0x24f04c0,0x5028:0x6000,0x6000:0x7000}
        reader.u64=lambda address:values[address]
        reader.i32=lambda address:{0x600c:2,0x8018:0,0x9018:1}[address]
        reader.definitions=lambda kind:{"first":0x8000,"second":0x9000}
        raw=struct.pack("<qq",-(1<<63),(1<<63)-1)
        reader.read=lambda address,size:raw if (address,size)==(0x7000,16) else b""
        self.assertEqual(reader.resources(0),{"first":-(1<<63),"second":(1<<63)-1})
        values[0x5000]=123
        with self.assertRaisesRegex(ValueError,"Unsupported economy"):
            reader.resources(0)

    def test_object_reference_rejects_same_slot_different_generation(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0x1000
        reader.sdk={"object_databases":[{"class":"CFixture","database_rva":8,"null_rva":16,"id_offset":32}]}
        reader.u64=lambda address:{0x1008:0x2000,0x1010:0x9999,0x2018:0x3000,0x3018:0x4000}[address]
        reader.u32=lambda address:{0x2020:2,0x4020:0x01000001}[address]
        self.assertEqual(reader.object("CFixture",0x01000001),0x4000)
        with self.assertRaisesRegex(ValueError,"generation"):
            reader.object("CFixture",0x02000001)

    def test_country_colonies_reuses_full_generation_references(self):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.refresh = lambda: None
        seen = []
        def lookup(kind, identity):
            seen.append((kind, identity))
            return 0x2000
        reader.object = lookup
        reader.i32 = lambda address: 2
        reader.u64 = lambda address: 0x3000
        reader.read = lambda address, size: struct.pack("<II", 0x01000001, 0x02000002)
        self.assertEqual(reader.country_colonies(0), (0x01000001, 0x02000002))
        self.assertIn(("CColony", 0x01000001), seen)
        reader.i32 = lambda address: 4097
        with self.assertRaisesRegex(ValueError, "budget"):
            reader.country_colonies(0)

    def test_colony_designation_maps_effective_and_manual_definitions(self):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base = 0x1000
        reader.sdk = {"definition_databases": [{"class": "CColonyType", "null_rva": 16}]}
        reader.refresh = lambda: None
        reader.object = lambda kind, identity: 0x2000
        reader.u64 = lambda address: 0x9999
        reader.definitions = lambda kind: {"col_mining": 0x8000, "col_research": 0x9000}
        designation = struct.pack("<QQ", 0x8000, 0x9999)
        def read(address, size):
            return (bytes.fromhex("4156534883ec384889fb4889b708010000")
                    if address == reader.base+0x287ad10 else designation)
        reader.read = read
        self.assertEqual(reader.colony_designation(0x01000002),
                         {"colony": 0x01000002, "effective": "col_mining", "manual": None})
        designation = struct.pack("<QQ", 0x9000, 0x9000)
        self.assertEqual(reader.colony_designation(2)["manual"], "col_research")
        designation = struct.pack("<QQ", 0x1234, 0x9000)
        with self.assertRaisesRegex(ValueError, "current native definition"):
            reader.colony_designation(2)

    def test_colony_query_rejects_changed_signature_and_identity(self):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base = 0
        reader.refresh = lambda: None
        reader.read = lambda address, size: b"\0"*size
        with self.assertRaisesRegex(ValueError, "signature"):
            reader.colony_designation(0)

    def test_restricted_systems_uses_same_generation_checked_reference_query(self):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base = 0x1000
        reader.read = lambda address, size: bytes.fromhex("504989f08bb72c27000085f67e29488b9720270000")
        seen = []
        def references(*args):
            seen.append(args)
            return (0x01000001,)
        reader._country_references = references
        self.assertEqual(reader.restricted_systems(0), (0x01000001,))
        self.assertEqual(seen, [(0, "CGalacticObject", 0x2720, 0x272c)])
        reader.read = lambda address, size: b"\0"*size
        with self.assertRaisesRegex(ValueError, "signature"):
            reader.restricted_systems(0)

    def test_country_reference_query_rejects_duplicate_or_changing_lists(self):
        reader = ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.refresh = lambda: None
        reader.object = lambda kind, identity: 0x2000
        reader.i32 = lambda address: 2
        reader.u64 = lambda address: 0x3000
        reader.read = lambda address, size: struct.pack("<II", 1, 1)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            reader.country_colonies(0)
        values = iter([struct.pack("<II", 1, 2), struct.pack("<II", 1, 3)])
        reader.read = lambda address, size: next(values)
        with self.assertRaisesRegex(ValueError, "changed"):
            reader.country_colonies(0)

    def test_fleet_template_membership_uses_native_country_manager(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0x1000
        signatures={0x4323f3a:bytes.fromhex("480558250000"),0x2a1b0b0:bytes.fromhex("55535089f54889fb")}
        reader.read=lambda address,size:signatures[address-reader.base]
        seen=[]
        def references(*args):
            seen.append(args)
            return (0x02000003,)
        reader._country_references=references
        self.assertEqual(reader.fleet_templates(0),(0x02000003,))
        self.assertEqual(seen,[(0,"CFleetTemplate",0x2568,0x2574)])

    def test_template_retirement_is_not_claimed_as_physical_destruction(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0x1000;reader.refresh=lambda:None
        reader.object=lambda kind,identity:0x2000
        reader.u64=lambda address:reader.base+86457936+16
        reader.i32=lambda address:0
        flags=0
        signatures={0x2a183d0:bytes.fromhex("48635734b0014885d2"),
            0x2a1b6b0:bytes.fromhex("804a1802"),0x2a18510:bytes.fromhex("4088b798000000c3")}
        def read(address,size):
            if address==0x2018:return bytes([flags])
            if address==0x2098:return b"\1"
            return signatures[address-reader.base]
        reader.read=read
        self.assertFalse(reader.fleet_template_state(0x02000003)["marked_for_removal"])
        flags=2
        state=reader.fleet_template_state(0x02000003)
        self.assertEqual(state["fleet_template_id"],0x02000003)
        self.assertTrue(state["marked_for_removal"])
        self.assertEqual(state["design_entries"],0)
        self.assertNotIn("destroyed",state)
        reader.u64=lambda address:123
        with self.assertRaisesRegex(ValueError,"vtable"):
            reader.fleet_template_state(0x02000003)

    def definition_fixture(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0x1000
        reader.sdk={"definition_databases":[
            {"class":"CFixture","database_rva":8,"null_rva":24,"count_offset":12,"data_offset":0,"key_offset":16},
            {"class":"CFixture","database_rva":16,"null_rva":24,"count_offset":12,"data_offset":0,"key_offset":16}]}
        pointers={0x1008:0x2000,0x1010:0x2100,0x1018:0xffff,
            0x2000:0x3000,0x2100:0x3100,0x3000:0x4000,0x3100:0x4100}
        reader.u64=lambda address:pointers[address]
        reader.i32=lambda address:1
        reader.cstring=lambda address:{0x4010:"first",0x4110:"second"}[address]
        return reader,pointers

    def test_definition_domains_match_builder_alias_and_key_resolution(self):
        reader,pointers=self.definition_fixture()
        self.assertEqual(reader.definitions("CFixture"),{"first":0x4000,"second":0x4100})
        self.assertEqual(reader.definitions("CFixture",database_rva=16),{"second":0x4100})
        pointers[0x3100]=0x4000
        self.assertEqual(reader.definitions("CFixture"),{"first":0x4000})
        with self.assertRaisesRegex(ValueError,"database/domain"):
            reader.definitions("CFixture",database_rva=999)

    def test_definition_domain_selector_cannot_hide_cross_domain_ambiguity(self):
        reader,_=self.definition_fixture()
        reader.cstring=lambda address:"same"
        with self.assertRaisesRegex(ValueError,"Ambiguous"):
            reader.definitions("CFixture",database_rva=8)

    def test_definition_domain_budget_and_live_header_stability(self):
        reader,_=self.definition_fixture()
        reader.i32=lambda address:4097
        with self.assertRaisesRegex(ValueError,"budget"):
            reader.definitions("CFixture")
        reader,pointers=self.definition_fixture()
        reader.i32=lambda address:2200
        reader.u64=lambda address:pointers.get(address,0)
        with self.assertRaisesRegex(ValueError,"budget"):
            reader.definitions("CFixture")
        reader,pointers=self.definition_fixture()
        def key(address):
            pointers[0x2000]=0x3200
            return "first"
        reader.cstring=key
        with self.assertRaisesRegex(ValueError,"changed during"):
            reader.definitions("CFixture")

    def test_country_traditions_and_perks_use_separate_native_arrays(self):
        reader=ReadOnlyWorld.__new__(ReadOnlyWorld)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        reader.layout = LAYOUT_452
        reader.base=0x1000;reader.refresh=lambda:None
        reader.object=lambda kind,identity:0x2000
        reader.i32=lambda address:1
        reader.u64=lambda address:{0x2000+0x2fd0:0x3000,0x2000+0x2fe8:0x3100}[address]
        reader.definitions=lambda kind:{"tradition":0x4000,"perk":0x4100}
        signatures={reader.base+0x22af946:bytes.fromhex("498db7c82f0000"),
            reader.base+0x23b0143:bytes.fromhex("488db7e02f0000")}
        def read(address,size):
            if address in signatures:return signatures[address]
            return struct.pack("<Q",0x4000 if address==0x3000 else 0x4100)
        reader.read=read
        self.assertEqual(reader.country_traditions(0),("tradition",))
        self.assertEqual(reader.country_traditions(0,ascension_perks=True),("perk",))
        reader.definitions=lambda kind:{"tradition":0x4000}
        with self.assertRaisesRegex(ValueError,"unresolved"):
            reader.country_traditions(0,ascension_perks=True)
        signatures[reader.base+0x22af946]=b"\0"*7
        with self.assertRaisesRegex(ValueError,"signature"):
            reader.country_traditions(0)


if __name__ == "__main__":
    unittest.main()
