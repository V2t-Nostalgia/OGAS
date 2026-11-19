"""Snapshot-local selector lookup using existing read APIs, never legality proofs."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from iag.stellaris.execution.native_object_state import decode_native_members
from iag.stellaris.execution.native_process import write_new

BUILD = '121ecb516cbc5f1d39917fbcc36620534384e2c2'
ALTERNATIVES_PATH = (0x2dfb, 0x323f)
AREA_TOKENS = {0x40af, 0x409f, 0x409e}
FRAME_FIELDS = ('world_identity', 'instance_id', 'country_id', 'game_date', 'post_invocations', 'paused')


@dataclass(frozen=True)
class SelectorMap:
    command: str
    frame: dict
    rows: tuple[tuple[int, dict], ...]
    source: str
    limitations: tuple[str, ...] = ()

    def indices(self, target, frame):
        self.check_frame(frame)
        return tuple(index for index, values in self.rows if all(target.get(k) == v for k, v in values.items()))

    def semantic(self, index, frame):
        self.check_frame(frame)
        matches = [dict(values) for position, values in self.rows if position == index]
        if len(matches) != 1:
            raise ValueError('Selector index is absent or ambiguous in this snapshot')
        return matches[0]

    def check_frame(self, frame):
        if any(self.frame.get(k) != frame.get(k) for k in FRAME_FIELDS):
            raise ValueError('Selector mapping belongs to another decision frame')


def research_positions(groups, definitions):
    """ResearchCandidate's ordered, pointer-deduplicated 64/area and 16 total domain.

    CTechnologyStatus::WriteMembers @0x20a8b23..0x20a8fb0 writes the
    same three alternatives arrays, in order, as definition key strings.
    Both sides resolve keys in the current definition DB; no saved list is used.
    """
    rows, seen, limitations = [], set(), []
    for group in groups:
        if len(group) > 1024:
            raise ValueError('Research array exceeds the native producer bound')
        if len(group) > 64:
            limitations.append('native_research_per_area_scan_cap_64')
        for key in group[:64]:
            if key not in definitions or not definitions[key]:
                raise ValueError('Serialized research key has no current native definition')
            pointer = definitions[key]
            if pointer in seen:
                continue
            seen.add(pointer)
            rows.append((len(rows), {'technology_id': key}))
            if len(rows) == 16:
                # Native stops here even when later arrays exist. Do not invent
                # an index beyond its unchanged producer's addressable domain.
                limitations.append('native_research_candidate_cap_16')
                return tuple(rows), tuple(dict.fromkeys(limitations))
    return tuple(rows), tuple(dict.fromkeys(limitations))


def _alternatives(state, sdk, frame, actor):
    if (state.native_type != 'CCountry' or state.reference != actor
            or state.actor_country_id != actor or state.world_identity != frame['world_identity']
            or state.instance_id != frame['instance_id']
            or state.game_date_before != frame['game_date'] or state.game_date_after != frame['game_date']
            or state.frozen_date_required is not True or state.submitted is not False
            or state.output_mode != 'paths' or state.truncated or state.missing_paths
            or len(state.selections) != 1 or state.selections[0].path != ALTERNATIVES_PATH):
        raise ValueError('Research selector requires a complete current actor-bound alternatives projection')
    decoded = decode_native_members(state, sdk)
    members = decoded['content'][0]['members']
    if (len(members) != 1 or (members[0]['key'] or {}).get('token') != ALTERNATIVES_PATH[-1]
            or members[0]['value']['kind'] != 'scope'):
        raise ValueError('Research alternatives projection shape changed')
    groups, seen_areas = [], set()
    for entry in members[0]['value']['entries']:
        token = (entry['key'] or {}).get('token')
        if token not in AREA_TOKENS or token in seen_areas or entry['value']['kind'] != 'scope':
            raise ValueError('Research alternatives area structure changed')
        seen_areas.add(token)
        keys = []
        for item in entry['value']['entries']:
            value = item['value']
            if item['key'] is not None or value['kind'] != 'string_bytes' or not value.get('text'):
                raise ValueError('Research alternatives require ordered native definition keys')
            keys.append(value['text'])
        groups.append(keys)
    return groups


def current_selector_map(service, op, frame, action):
    """Build from current state, not candidate history; unsupported sources stay gaps."""
    commands = {'start_research': 'research_technology_command',
                'stop_research': 'cancel_research_technology_command',
                'build_building': 'add_buildable_to_queue_command'}
    if action not in commands:
        return None
    provider, actor = service.provider, service.authority.actor_country_id
    catalog = provider.native_domain_provider._candidate_catalog()
    if catalog.build_id != BUILD or provider.sdk['build_id'] != BUILD:
        raise ValueError('Selector ordering has no evidence for this game build')
    if frame.get('country_id') != actor or frame.get('paused') is not True:
        raise ValueError('Selector mapping requires the current paused actor')
    directory = provider.output / ('semantic-selector-' + uuid.uuid4().hex)
    directory.mkdir(parents=True, exist_ok=False)
    limitations = ()
    if action == 'start_research':
        state = provider.world.native_object_state(service.client, catalog, frame, 'CCountry', actor,
            request_id='selector-' + uuid.uuid4().hex, max_bytes=131072,
            output_mode='paths', paths=(ALTERNATIVES_PATH,), frozen=True, authorization='research')
        write_new(directory / 'native-state.json', state.model_dump(mode='json', by_alias=True))
        groups = _alternatives(state, provider.sdk, frame, actor)
        definitions = provider.world.definitions('CTechnology')
        write_new(directory / 'definition-bindings.json', {key: definitions.get(key) for group in groups for key in group})
        rows, limitations = research_positions(groups, definitions)
        source = 'current_native_country_alternatives_writer_order'
    elif action == 'stop_research':
        state = frame.get('research_state')
        if not isinstance(state, (list, tuple)):
            raise ValueError('Current native research-state list is unavailable')
        groups = [[], [], []]
        last_area = -1
        for row in state:
            area, technology = row.get('area'), row.get('technology')
            if type(area) is not int or not 0 <= area < 3 or area < last_area or not isinstance(technology, str):
                raise ValueError('Native current-research ordering is unqualified')
            groups[area].append(technology)
            last_area = area
        definitions = provider.world.definitions('CTechnology')
        write_new(directory / 'definition-bindings.json', {key: definitions.get(key) for group in groups for key in group})
        rows, limitations = research_positions(groups, definitions)
        write_new(directory / 'native-state.json', frame)
        source = 'current_native_session_research_state_order'
    else:
        positions = provider.world.construction_positions(actor)
        rows = tuple((p['index'], {'colony_id': p['colony'], 'building_id': p['building']}) for p in positions)
        if len({index for index, _ in rows}) != len(rows):
            raise ValueError('Construction selector positions are ambiguous')
        write_new(directory / 'native-positions.json', positions)
        source = 'current_native_construction_positions'
        limitations = ('zone_selected_by_native_producer_and_checked_against_requested_target',)
    mapping = SelectorMap(commands[action], {k: frame.get(k) for k in FRAME_FIELDS}, rows, source, limitations)
    mapping.check_frame(service._frame())
    write_new(directory / 'mapping.json', {'command': mapping.command, 'frame': mapping.frame,
        'source': source, 'rows': rows, 'limitations': limitations, 'legality_proven': False})
    return mapping


def fleet_selector(service, frame, target, coverage):
    """Find an exact fleet/destination in the existing sorted native domain.

    FleetMovementCandidate sorts by full fleet ref, then full destination ref.
    Each probe uses the existing read-only validation API, including its native
    coordinate selector. No coordinate read, saved index or prefix enumeration.
    """
    provider = service.provider
    domain = provider.native_domain_provider
    command = 'fleet_fly_to_coordinates'
    catalog = domain._candidate_catalog()
    if (catalog.build_id != BUILD or provider.sdk['build_id'] != BUILD
            or 'native_domain' not in catalog.semantic_validation_sources):
        raise ValueError('Current fleet selector ordering/identity transport is not qualified')
    actor = service.authority.actor_country_id
    if frame.get('country_id') != actor or frame.get('paused') is not True:
        raise ValueError('Fleet selector requires the current paused actor')
    if set(target) != {'fleet_id', 'destination_system_id'}:
        raise ValueError('Fleet selector requires the complete fleet/destination target')
    wanted = (target['fleet_id'], target['destination_system_id'])
    bound = SelectorMap(command, {k: frame.get(k) for k in FRAME_FIELDS}, (), 'native_sorted_fleet_domain')
    directory = provider.output / ('fleet-selector-' + uuid.uuid4().hex)
    directory.mkdir(parents=True, exist_ok=False)
    if getattr(catalog, 'native_movement_target_version', 0) == 1:
        coverage.update(selector_source='native_semantic_movement_target', scope='requested_tuple_only',
                        selector_probe_budget=1, selector_domain='current_controlled_fleet_native_target')
        coverage['validation_attempts'] += 1
        try:
            validation = domain.validate_movement_target(country_id=actor, target=target)
        finally:
            provider.native_suspended |= domain.native_suspended
        write_new(directory/'direct-validation.json', validation.model_dump(mode='json'))
        bound.check_frame(service._frame())
        if (validation.world_identity != frame['world_identity']
                or validation.game_date_before != frame['game_date']
                or validation.game_date_after != frame['game_date']):
            raise ValueError('Native target validation crossed the frozen world/date')
        coverage['validated'] += int(validation.native_is_valid is not None)
        if validation.native_is_valid is not None:
            country, fleet, _, destination, *_ = domain._native_movement(validation.candidate_identity)
            if country != actor or (fleet, destination) != wanted:
                raise ValueError('Native direct movement resolved a different semantic target')
        if validation.native_is_valid is True:
            return domain.register(validation), None
        return None, {'native_rule_false': validation.native_is_valid is False,
                      'reason': validation.native_reason or validation.reason or 'Native target not validated'}
    coverage.update(selector_source=bound.source, scope='requested_tuple_only',
                    selector_probe_budget=32, selector_domain='current_controlled_fleet_adjacent_hyperlane')
    observed, count = {}, None

    def probe(index):
        nonlocal count
        coverage['validation_attempts'] += 1
        try:
            page = domain.command_candidate_page(command=command, country_id=actor,
                offset=index, budget=1, limit=1, output=directory/str(index))
        finally:
            provider.native_suspended |= domain.native_suspended
        if provider.native_suspended:
            raise RuntimeError('Native validation isolated; fleet lookup cannot continue')
        bound.check_frame(service._frame())
        total = page.get('candidate_count')
        if type(total) is not int or total < 0 or count is not None and total != count:
            raise ValueError('Fleet selector domain size unavailable or changed')
        count = total
        if page.get('evaluated') != 1:
            raise ValueError('Fleet selector probe did not complete')
        coverage['validated'] += 1
        if total == 0:
            raise ValueError('No current fleet selector domain; this does not prove destination unreachable')
        candidates, rejected = page['candidates'], page['rejected']
        if len(candidates) + len(rejected) != 1:
            raise ValueError('Fleet selector probe has no unique identity')
        candidate = candidates[0] if candidates else None
        rejection = rejected[0] if rejected else None
        identity = candidate.native_identity if candidate else rejection.get('candidate_identity', '')
        country, fleet, origin, destination, *_ = domain._native_movement(identity)
        position = candidate.candidate_index if candidate else rejection.get('candidate_index')
        key = (fleet, destination)
        if country != actor or position != index:
            raise ValueError('Fleet selector actor/index differs from the current request')
        if candidate and (candidate.command_name != command or candidate.actor_country_id != actor
                or candidate.tool.action_type != 'move_fleet'
                or candidate.target != {'fleet_id': fleet, 'destination_system_id': destination}):
            raise ValueError('Fleet candidate semantic target differs from its native identity')
        if any((i < index and previous >= key) or (i > index and previous <= key)
               for i, previous in observed.items()):
            raise ValueError('Fleet selector order changed during lookup')
        observed[index] = key
        write_new(directory / f'mapping-{index}.json', {'frame': bound.frame,
            'index': index, 'target': {'fleet_id': fleet, 'destination_system_id': destination},
            'origin': origin, 'native_identity': identity, 'candidate_count': total,
            'native_valid': candidate is not None, 'rejection': rejection})
        return key, candidate, rejection

    key, candidate, rejection = probe(0)
    if key == wanted:
        return candidate, rejection
    upper = min(count, catalog.native_candidate_limit(command)) - 1
    lower = 1 if key < wanted else upper + 1
    while lower <= upper and coverage['validation_attempts'] < 32:
        index = (lower + upper) // 2
        key, candidate, rejection = probe(index)
        if key == wanted:
            return candidate, rejection
        if key < wanted:
            lower = index + 1
        else:
            upper = index - 1
    coverage['selector_addressable_count'] = min(count, catalog.native_candidate_limit(command))
    raise ValueError('Target not located in the current addressable adjacent-hyperlane selector domain; '
                     'other FTL routes and unaddressable candidates remain unknown')
