"""Durable derived pipeline projection and gap-class selection policy.

The Store and native receipts remain authoritative evidence. This projection
neither grants capabilities nor queues execution, and does not migrate its
input checkpoints. The existing frontier asks it which types need work.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path

from .native_capabilities import canonical
from .native_sdk import catalog_fingerprint, population_layout_complete, recovered_command_name


STAGES = {'construction': 0, 'parameters': 1, 'native_valid': 2, 'submitted': 3,
          'execution_observed': 4, 'live_verified': 5}
CLASSES = {'state_waiting', 'knowledge_gap', 'construction_gap', 'transport_gap', 'authority_gap', 'executable'}


def dependency_versions(sdk, catalog):
    """Function/query-granularity identities, not hashes of five whole files."""
    import ast
    import inspect
    import textwrap
    from . import native_world
    from .capability_provider import PhaseTwoCapabilityProvider

    def digest(value):
        return hashlib.sha256(canonical(value).encode()).hexdigest()
    def function(method):
        return ast.dump(ast.parse(textwrap.dedent(inspect.getsource(method))), include_attributes=False)

    world = native_world.ReadOnlyWorld
    catalog = _plain(catalog) or {}
    result = {'transport': digest({k: catalog.get(k) for k in (
        'probe_revision', 'constraint_codec_version', 'constraint_storage_kinds')}),
        'provider': digest([function(PhaseTwoCapabilityProvider.prepare), function(PhaseTwoCapabilityProvider.execute)])}
    kinds = {f.get('ref') for c in sdk['commands'] for f in c.get('population_fields', c['fields']) if f.get('ref')}
    for kind in kinds:
        methods = [world.object, world.references]
        data = native_world.OBJECT_COUNTRY_QUERIES.get(kind)
        if kind in native_world.OBJECT_COUNTRY_QUERY_TYPES:
            methods.append(world.object_country)
        if kind in native_world.REFERENCE_ROLE_QUERY_TYPES:
            methods += [world.reference_role, world.reference_role_candidates]
        if kind == 'CColony' or kind in {'CPopJob', 'CPopGroup', 'CBuilding'}:
            methods.append(world.country_colonies)
            data = [data, native_world.COLONY_CARRIER_QUERY]
        result['object:' + kind] = digest([data, [function(method) for method in methods]])
    for definition in sdk.get('definition_databases', ()):
        kind = definition['class']
        result['definition:' + kind] = digest([definition, native_world.DEFINITION_CONTEXT_QUERIES.get(kind),
            function(world.definitions), function(world.definition_context_candidates)])
    return result


def _plain(value):
    return value.model_dump(mode='json') if hasattr(value, 'model_dump') else value


def primary_gap(command, *, contract=None, assessment=None, quarantine=None):
    """Deterministic precedence: safety > contract > construction > specific gap."""
    assessment = assessment or {}
    status = assessment.get('status', '')
    reason = assessment.get('reason', '')
    if quarantine:
        return 'authority_gap', 'execution_quarantine', str(quarantine.get('reason', 'native incident'))
    if contract:
        return 'executable', 'promoted_contract', 'Current tuple still requires parameter resolution and IsValid'
    if (not command.get('lifecycle_probe_safe') or not population_layout_complete(command, 'linux-x86_64')):
        return 'construction_gap', 'sdk_layout_or_lifecycle:' + command['class'], 'Recovered construction is incomplete'
    blockers = assessment.get('blockers', ())
    if blockers:
        blocker = sorted(blockers, key=canonical)[0]
        if not isinstance(blocker, dict):
            blocker = {'kind': str(blocker)}
        field = next((f for f in command.get('population_fields', command['fields'])
                      if f.get('name') == blocker.get('field')), {})
        native_type = blocker.get('native_type') or field.get('ref') or field.get('definition_type') or field.get('kind', 'unknown')
        return 'knowledge_gap', str(blocker.get('kind', 'parameter_query_missing')) + ':' + str(native_type), canonical(blocker)
    if status == 'native_valid':
        return 'knowledge_gap', 'unregistered_native_true', reason or 'No promoted contract proves parameter provenance'
    if 'actor' in reason or 'transport' in reason or 'probe_revision' in reason:
        return 'transport_gap', 'actor_or_codec_transport', reason
    if 'ownership' in reason or 'authority' in reason or 'role' in reason:
        return 'authority_gap', 'current_reference_role', reason
    if status == 'native_invalid' and assessment.get('parameter_relationships_understood') is not True:
        return 'knowledge_gap', 'parameter_relationship_unproven', reason
    if status in {'rule_not_satisfied', 'native_invalid'}:
        return 'state_waiting', 'current_native_rules', reason
    if status == 'parameter_resolvable':
        return 'state_waiting', 'native_validation_required', reason
    if status == 'construction_gap':
        return 'construction_gap', 'native_construction:' + command['class'], reason
    if status == 'resolver_gap' or reason:
        return 'knowledge_gap', reason.split(':', 1)[0] or 'parameter_source_missing', reason
    fields = command.get('population_fields', command['fields'])
    absent = next((f for f in fields if f.get('kind') not in {'ref', 'bool', 'game_date32'}
                   and not f.get('scalar_candidates')), None)
    if absent:
        return 'knowledge_gap', 'candidate_domain_missing:' + str(absent.get('kind')) + '/' + str(
            absent.get('ref') or absent.get('definition_type') or 'unknown'), absent.get('name', 'unknown')
    return 'knowledge_gap', 'parameter_source_unobserved', 'No current resolver observation; inspect once before waiting'


class CapabilityGapLedger:
    def __init__(self, path, sdk):
        self.path, self.sdk = Path(path), sdk
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.identity = canonical([sdk['build_id'], catalog_fingerprint(sdk)])
        self.commands = {recovered_command_name(c, i): c for i, c in enumerate(sdk['commands'])}
        with self._db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS identity (id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS gaps (command TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS observations (seq INTEGER PRIMARY KEY, command TEXT, body TEXT, utc_ns INTEGER);
                CREATE TABLE IF NOT EXISTS evaluations (command TEXT PRIMARY KEY, inputs TEXT, state TEXT, utc_ns INTEGER);''')
            row = db.execute('SELECT id FROM identity').fetchone()
            if row and row[0] != self.identity:
                raise ValueError('Gap projection belongs to another Build/SDK')
            db.execute('INSERT OR IGNORE INTO identity VALUES(?)', (self.identity,))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.execute('PRAGMA busy_timeout=15000')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def refresh(self, *, contracts=(), assessments=None, quarantines=None, provenance=None):
        assessments, quarantines = assessments or {}, quarantines or {}
        grouped = defaultdict(list)
        for value in contracts:
            grade, candidate = (value['grade'], value['capability']) if isinstance(value, dict) else value
            candidate = _plain(candidate)
            if canonical([candidate['context']['build_id'], candidate['context']['sdk_fingerprint']]) != self.identity:
                continue
            grouped[candidate['command_name']].append((grade, candidate))
        with self._db() as db:
            for name, command in self.commands.items():
                old = db.execute('SELECT body FROM gaps WHERE command=?', (name,)).fetchone()
                previous = json.loads(old[0]) if old else {}
                entries = grouped.get(name, ())
                grade = max((grade for grade, _ in entries), key=lambda g: STAGES[g], default='construction')
                assessment = assessments.get(name, previous.get('assessment', {}))
                category, root, detail = primary_gap(command, contract=entries,
                    assessment=assessment, quarantine=quarantines.get(name))
                stage = grade if entries else ('parameters' if assessment.get('status') in {
                    'parameter_resolvable', 'native_invalid', 'rule_not_satisfied'} else 'construction')
                row = {'command_name': name, 'class_name': command['class'], 'furthest_stage': stage,
                    'primary_gap': category, 'gap_root': root, 'detail': detail,
                    'provenance': provenance or previous.get('provenance', {}), 'contract_count': len(entries),
                    'assessment': assessment,
                    'definition': 'executable is a contract/path tier, not current-tuple legality'}
                body = canonical(row)
                if old is None or old[0] != body:
                    db.execute('INSERT INTO observations(command,body,utc_ns) VALUES(?,?,?)', (name, body, time.time_ns()))
                    db.execute('INSERT INTO gaps VALUES(?,?) ON CONFLICT(command) DO UPDATE SET body=excluded.body',
                               (name, body))
        return self.snapshot()

    def snapshot(self):
        with self._db() as db:
            rows = [json.loads(row[0]) for row in db.execute('SELECT body FROM gaps ORDER BY command')]
        if len(rows) != len(self.commands) or {r['command_name'] for r in rows} != set(self.commands):
            raise ValueError('Gap projection must cover the complete SDK exactly once')
        backlog = defaultdict(list)
        for row in rows:
            if row['primary_gap'] in {'knowledge_gap', 'transport_gap', 'authority_gap'}:
                backlog[row['gap_root']].append(row['command_name'])
        return {'schema': 'iag.capability_gap_funnel.v1', 'build_sdk_identity': self.identity, 'commands': rows,
            'funnel': {'types': len(rows), 'primary_gaps': dict(Counter(r['primary_gap'] for r in rows)),
                       'stages': dict(Counter(r['furthest_stage'] for r in rows))},
            'ranked_backlog': sorted(({'root': root, 'fan_out': len(names), 'types': sorted(names)}
                for root, names in backlog.items()), key=lambda row: (-row['fan_out'], row['root']))}

    def relevant_inputs(self, name, versions):
        command = self.commands[name]
        fields = command.get('population_fields', command['fields'])
        keys = {'transport', 'provider'} | {'object:' + f['ref'] for f in fields if f.get('ref')} | {
            'definition:' + f['definition_type'] for f in fields if f.get('definition_type')}
        return canonical({'sdk_command': hashlib.sha256(canonical(command).encode()).hexdigest(),
                          'dependencies': {key: versions.get(key, 'unmeasured') for key in sorted(keys)}})

    def decision(self, name, *, versions, state):
        inputs = self.relevant_inputs(name, versions)
        with self._db() as db:
            row = db.execute('SELECT body FROM gaps WHERE command=?', (name,)).fetchone()
            previous = db.execute('SELECT inputs,state FROM evaluations WHERE command=?', (name,)).fetchone()
        if row is None:
            return True, 'initial_observation'
        gap = json.loads(row[0])
        if gap['gap_root'] == 'execution_quarantine':
            return False, 'native_incident_requires_review'
        if gap['primary_gap'] == 'executable':
            return False, 'promoted_type_leaves_structure_search'
        if previous is None:
            if gap['primary_gap'] == 'construction_gap':
                return False, 'static_construction_gap'
            return True, 'initial_observation'
        if previous[0] != inputs:
            return True, 'relevant_input_changed'
        if gap['primary_gap'] == 'state_waiting' and previous[1] != state:
            return True, 'native_state_changed'
        return False, 'code_gap_unchanged' if gap['primary_gap'] != 'state_waiting' else 'state_unchanged'

    def evaluated(self, name, *, versions, state):
        with self._db() as db:
            db.execute('INSERT INTO evaluations VALUES(?,?,?,?) ON CONFLICT(command) DO UPDATE SET '
                'inputs=excluded.inputs,state=excluded.state,utc_ns=excluded.utc_ns',
                (name, self.relevant_inputs(name, versions), state, time.time_ns()))
