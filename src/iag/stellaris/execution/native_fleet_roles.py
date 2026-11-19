"""Qualified Fleet roles from intact native manager records and same-Idle getters.

The cross-manager join is not a synthetic Writer edge. Its membership witnesses
retain the actual owning Country's record and the independent native getters.
"""
from dataclasses import asdict, dataclass, replace
import hashlib
import json
from types import MappingProxyType

from .native_relation_graph import NativeNode, NativeRoleDomain, NativeRoleMember

MANAGER = (0x419d, 0x3156)
FLEETS = (*MANAGER, 0x2c56)
SHIPS = (0x2c15,)
SHIP_FLEET = (0x2c56,)
BUILD = '121ecb516cbc5f1d39917fbcc36620534384e2c2'
RULING_SHA = '16064ed7806ed9782b3a9f67ff953ea4fb12f6d509981f96a08b85b4b494a6f0'
GETTERS = {'owner_ref':0x2917940, 'controller_ref':0x2916560}


@dataclass(frozen=True)
class FleetRoleProfile:
    build: str
    ruling_sha256: str
    ruling_reference: str
    getter_rvas: tuple[tuple[str, int], ...]
    qualification_references: tuple[str, ...]
    delegated_status_tokens: tuple[int, ...] = (0x41c6,)


FLEET_ROLE_PROFILES = MappingProxyType({
    BUILD: FleetRoleProfile(
        BUILD, RULING_SHA, 'RULING-20261025-fleet-control-domain.md#sha256='+RULING_SHA,
        tuple(GETTERS.items()),
        ('fleet-186-foreign-owner-audit-01.json#sha256=a24d7ed75b0d545c599e5f154ac24b59e7c3f099cdab00111f550b6773b43219',
         'fleet-187-ruling-raw-01.tar.gz#sha256=8e31aa5f8c4de082de2e0f647eec3f2d79970810c22068983d2c9a4c848d38cc'),
    ),
    'd949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46': FleetRoleProfile(
        'd949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46',
        'b59cf2963c58c32aae8fcff38d2ea0c99170831a0d68cd38cd24ee6ac641397f',
        'FLEET_ROLE_RULING_4_5_4_20261115.md#sha256=b59cf2963c58c32aae8fcff38d2ea0c99170831a0d68cd38cd24ee6ac641397f',
        (('owner_ref', 0x17f7060), ('controller_ref', 0x17f5c80)),
        ('fleet22/summary.json#sha256=a643c3d24f684180874e69fbb7414ce5fb46efbeebd6eeb8fb6887ccc2817eb6',),
        (0x41c6, 0x41a1),
    ),
})


def fleet_role_profile(build):
    """A role ruling belongs to one exact build, not a compatible-looking ABI."""
    return FLEET_ROLE_PROFILES.get(build)


def record_fields(record, *, delegated_status_tokens=(0x41c6,)):
    fields = {}
    for member in record.members():
        key = member['key']
        if key is not None and key['kind'] == 'token':
            fields.setdefault(key['token'], []).append(member['value'])

    def value(token, kind, default=None):
        values = fields.get(token, ())
        if not values:
            return default
        if len(values) != 1 or values[0]['kind'] != kind:
            raise ValueError('fleet_record_ambiguous_attribute')
        if kind == 'integer_bits':
            if values[0]['width'] != 32:
                raise ValueError('fleet_record_reference_width')
            return values[0]['value_uint']
        return values[0]['token']

    fleet = NativeNode('CFleet', value(0x2c56, 'integer_bits'))
    kind_token = value(0x419e, 'token')
    kind = 0 if kind_token is None else 2 if kind_token in delegated_status_tokens else None
    controller = value(0x41a0, 'integer_bits')
    return fleet, kind, controller, kind_token


def fleet_selector_hints(graph, countries):
    """Selectors only, never authority; used before the final closure is acquired."""
    result = set()
    for country in countries:
        owner = NativeNode('CCountry', country)
        for record in graph.records.get((owner, MANAGER), ()):
            try:
                fleet, _, controller, _ = record_fields(record)
            except ValueError:
                continue
            if owner == graph.actor or controller == graph.actor.reference:
                result.add(fleet)
    return result


def qualify_fleet_domains(graph, before, after):
    """Both DB scans surround one paths batch; reached bounds cannot prove empty."""
    actor, identity = graph.actor, graph.identity
    global_gaps = set()
    for scan in (before, after):
        if scan is None:
            global_gaps.add('country_database_not_enumerated')
            continue
        if ((scan.world_identity,scan.instance_id,scan.game_date_before,scan.game_date_after,
             scan.sdk_fingerprint,scan.actor_country_id,scan.native_type) !=
                (identity.world,identity.instance,identity.date,identity.date,identity.sdk,actor.reference,'CCountry')
                or not scan.frozen_date_required):
            raise ValueError('fleet_country_enumeration_frame_changed')
        if not scan.complete:
            global_gaps.add('country_database_incomplete:' + scan.stop_reason)
    countries = before.references if before is not None else ()
    if before is not None and after is not None and (
            after.references != countries or after.slot_count != before.slot_count):
        global_gaps.add('country_database_changed')
    if actor.reference not in countries:
        global_gaps.add('actor_absent_from_country_database')
    profile = fleet_role_profile(identity.build)
    if profile is None:
        global_gaps.add('fleet_role_build_unqualified')

    owned, controlled, owned_gaps, controlled_gaps = [], [], set(), set(global_gaps)
    record_digest, seen = [], {}
    for country in countries:
        owner = NativeNode('CCountry', country)
        collection = graph.neighbors(owner, FLEETS)
        if not collection.complete:
            controlled_gaps.add('manager_incomplete:' + str(country))
            if owner == actor:
                owned_gaps.update(collection.gaps)
        records = graph.records.get((owner, MANAGER), ())
        record_digest.append((country,graph.objects.get(owner),collection.complete,collection.gaps))
        for record in records:
            try:
                fleet, kind, entry_country, kind_token = record_fields(record,
                    delegated_status_tokens=profile.delegated_status_tokens if profile else ())
            except ValueError:
                controlled_gaps.add('manager_record_malformed:' + str(country) + ':' + str(record.ordinal))
                if owner == actor:
                    owned_gaps.add('owned_record_malformed')
                continue
            if fleet in seen:
                controlled_gaps.add('fleet_in_multiple_owned_records:' + str(fleet.reference))
                if owner == actor or seen[fleet] == actor:
                    owned_gaps.add('duplicate_owned_fleet')
            seen[fleet] = owner
            if kind is None and (owner == actor or entry_country == actor.reference
                                 or entry_country is None or entry_country == 0xffffffff):
                controlled_gaps.add('unqualified_fleet_kind:' + str(country) + ':' + str(record.ordinal)
                                    + ':' + str(kind_token))
            if owner != actor and not (kind == 2 and entry_country == actor.reference):
                continue
            getters = {value.accessor:value for value in graph.qualified_accessors.get(fleet, ())}
            getter_ok = profile is not None and all(
                name in getters and getters[name].function_rva == rva
                for name,rva in profile.getter_rvas)
            expected_controller = country if kind == 0 else entry_country if kind == 2 else None
            owner_ok = getter_ok and getters['owner_ref'].value == country
            controller_ok = (getter_ok and kind in (0,2) and expected_controller in countries
                             and getters['controller_ref'].value == expected_controller)
            edges = [edge for edge in collection.edges
                     if edge.target == fleet and edge.record_ordinal == record.ordinal]
            if len(edges) != 1 or fleet not in graph.objects:
                owner_ok = controller_ok = False
            member = NativeRoleMember(fleet,tuple(edges),record,owner,
                NativeNode('CCountry',expected_controller) if expected_controller in countries else None,
                tuple((name,value.value,value.function_rva) for name,value in sorted(getters.items())),
                owner_ok and controller_ok)
            if owner == actor:
                owned.append(member)
                if not owner_ok or kind == 0 and not controller_ok:
                    owned_gaps.add('owned_getter_mismatch:' + str(fleet.reference))
            if kind in (0,2) and expected_controller == actor.reference:
                controlled.append(member)
                if not owner_ok or not controller_ok:
                    controlled_gaps.add('controlled_getter_mismatch:' + str(fleet.reference))
    if actor.reference not in countries or profile is None:
        owned_gaps.update(global_gaps)
    domains = dict(graph.role_domains)
    base = [asdict(identity),profile.ruling_sha256 if profile is not None else None,record_digest,
            before.model_dump(mode='json',by_alias=True) if before is not None else None,
            after.model_dump(mode='json',by_alias=True) if after is not None else None]
    for role,members,gaps in (('owned',owned,owned_gaps),('controlled',controlled,controlled_gaps)):
        members = tuple(sorted(members,key=lambda member:member.node))
        digest = hashlib.sha256(json.dumps([base,role,[asdict(m) for m in members],sorted(gaps)],
            sort_keys=True,separators=(',',':')).encode()).hexdigest()
        domains['CFleet',role] = NativeRoleDomain(actor,'CFleet',role,members,not gaps,tuple(sorted(gaps)),digest)
        ships, ship_gaps = [], set(gaps)
        for member in members:
            collection = graph.neighbors(member.node,SHIPS)
            if not collection.complete:
                ship_gaps.add('fleet_ship_collection_incomplete:' + str(member.node.reference))
            for edge in collection.edges:
                back = graph.neighbors(edge.target,SHIP_FLEET)
                if not back.complete or back.references != (member.node.reference,) or edge.target not in graph.objects:
                    ship_gaps.add('ship_fleet_backlink_mismatch:' + str(edge.target.reference))
                    continue
                ships.append(replace(member,node=edge.target,paths=(*member.paths,edge)))
        if len({member.node for member in ships}) != len(ships):
            ship_gaps.add('ship_in_multiple_fleet_collections')
        ship_digest = hashlib.sha256(json.dumps([digest,[asdict(m) for m in ships],sorted(ship_gaps)],
            sort_keys=True,separators=(',',':')).encode()).hexdigest()
        domains['CShip',role] = NativeRoleDomain(actor,'CShip',role,tuple(ships),not ship_gaps,
                                               tuple(sorted(ship_gaps)),ship_digest)
    return replace(graph,role_domains=MappingProxyType(domains))
