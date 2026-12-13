"""Direct save fields for the actor's fleets, templates and starbases."""
import hashlib
from iag.stellaris.state.department_action_facts import marked_killed
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import (
    anonymous_sections, direct_bare_scalar, integer_scalar, integer_values,
    optional_section, owned_fleet_ids, owned_fleet_template_ids,
)

INVALID = 0xFFFFFFFF

def identity_digest(kind, identity):
    return hashlib.sha256(f'{kind}:{identity}'.encode('ascii')).hexdigest()

def one(rows, key):
    values = [v for k,v in rows if k == key]
    return values[0] if len(values) == 1 else None

def implementation(block):
    rows = parse_clausewitz(optional_section(block, 'ship_design_implementation'))
    # Reader defaults come from the native constructor and are replayed in profile.
    def integer(key, default):
        value = one(rows, key)
        return default if value is None else int(value) if isinstance(value,str) and value.isdecimal() else None
    return {'design_id': integer('design', INVALID), 'upgrade_id': integer('upgrade', INVALID),
            'growth_stage': integer('growth_stage', 0)}

def design_rows(block):
    rows = []
    for entry in anonymous_sections(optional_section(block, 'fleet_template_design')):
        values = [v for k,v in parse_clausewitz(entry) if k=='count']
        count = (1 if not values else int(values[0]) if len(values)==1 and
                 isinstance(values[0],str) and values[0].isdecimal() else None)
        rows.append({**implementation(entry), 'count': count})
    return rows

def state(index, owner):
    countries = index.optional_numeric_map('country')
    raw = countries.get(owner)
    if raw is None:
        return None
    country = parse_clausewitz(raw)
    manager = one(country, 'fleets_manager')
    if not isinstance(manager, list) or not isinstance(one(manager, 'owned_fleets'), list):
        return None
    owned = owned_fleet_ids(raw)
    # Only the actor's own records are exposed, while conflicting ownership is rejected.
    others = {i for c,b in countries.items() if c != owner and b for i in owned_fleet_ids(b)}
    fleets = {}
    killed_owned_fleets = []
    ship_rows = index.optional_numeric_map('ships')
    for identity in owned:
        block = index.optional_numeric_map('fleet').get(identity)
        if identity in others or block is None:
            continue
        if marked_killed(block):
            killed_owned_fleets.append(identity)
            continue
        ids = integer_values(block, 'ships')
        orbit = optional_section(optional_section(optional_section(block,'movement_manager'),'orbit'),'orbitable')
        fleets[str(identity)] = {
            'ship_ids': ids,
            'ship_class': direct_bare_scalar(block,'ship_class'),
            'orbit_starbase_id': integer_scalar(orbit,'starbase'),
            'template_id': integer_scalar(block, 'fleet_template'),
            'ships': {str(i): implementation(ship_rows[i]) for i in ids
                      if ship_rows.get(i) is not None and not marked_killed(ship_rows[i])},
        }
    templates = {}
    template_manager = one(country, 'fleet_template_manager')
    template_ids = owned_fleet_template_ids(raw) if isinstance(template_manager, list) else None
    foreign_templates = {i for c,b in countries.items() if c != owner and b for i in owned_fleet_template_ids(b)}
    for identity in template_ids or ():
        block = index.optional_numeric_map('fleet_template').get(identity)
        if identity in foreign_templates or block is None or direct_bare_scalar(block, 'killed') == 'yes':
            continue
        home = optional_section(optional_section(block, 'home_base'), 'orbitable')
        templates[str(identity)] = {'fleet_id': integer_scalar(block, 'fleet'),
                                    'home_starbase_id': integer_scalar(home, 'starbase'),
                                    'designs': design_rows(block)}
    memberships = {}
    for fleet_id, fleet in fleets.items():
        for ship_id in fleet['ships']:
            memberships.setdefault(ship_id, []).append(int(fleet_id))
    starbases = {}
    for identity, block in index.starbases().items():
        station = integer_scalar(block or '', 'station')
        ship = ship_rows.get(station)
        fleet_id = integer_scalar(ship or '', 'fleet')
        if ship is not None and memberships.get(str(station)) == [fleet_id]:
            starbases[str(identity)] = {'station_ship_id': station, 'fleet_id': fleet_id}
    return {'owned_fleet_ids': sorted(owned),
            'killed_owned_fleet_ids': sorted(killed_owned_fleets),
            'seen_fleet_id_hashes': sorted(identity_digest('fleet',i) for i in index.optional_numeric_map('fleet')),
            'fleets': fleets,
            'owned_template_ids': template_ids, 'templates': templates,
            'ship_memberships': memberships, 'starbases': starbases}

def owned_ship(observed, identity):
    return observed is not None and len(observed['ship_memberships'].get(str(identity), ())) == 1

def composition(fleet):
    if len(fleet['ship_ids']) != len(fleet['ships']):
        return None
    result = {}
    for row in fleet['ships'].values():
        key = (row['design_id'], row['growth_stage'])
        if None in key or key[0] == INVALID:
            return None
        result[key] = result.get(key, 0)+1
    return result

def quotas(template):
    result = {}
    for row in template['designs']:
        key = (row['design_id'], row['growth_stage'])
        if None in key or key[0] == INVALID or key in result or type(row['count']) is not int:
            return None
        result[key] = row['count']
    return result
