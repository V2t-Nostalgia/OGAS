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
from .command_classification import operation_domain, gameplay_funnel


STAGES = {'construction': 0, 'parameters': 1, 'native_valid': 2, 'submitted': 3,
          'execution_observed': 4, 'live_verified': 5}
CLASSES = {'state_waiting', 'knowledge_gap', 'construction_gap', 'transport_gap', 'authority_gap', 'registered', 'instantiation_gap'}
MAX_OBSERVATION_BYTES = 32 * 1024**2


class ObservationBudgetExceeded(ValueError):
    """An unconsumed report is too large, not a failed native operation."""

    def __init__(self, observed_bytes, limit_bytes):
        super().__init__('Observation source exceeds 32 MiB budget')
        self.observed_bytes, self.limit_bytes = observed_bytes, limit_bytes


def dependency_versions(sdk, catalog, *, source_root=None, runtime_sha256=None, probe_sha256=None,
                        rule_knowledge_identity=None, loaded_content_identity=None):
    """Coarse complete inputs; missing evidence never means 'unchanged forever'."""
    root = Path(source_root) if source_root else Path(__file__).resolve().parents[4]
    sources = {}
    for relative in ('src', 'services/stellaris_native_runtime/tools'):
        directory = root/relative
        for path in sorted(directory.rglob('*')):
            if (not path.is_file() or any(p in {'__pycache__', 'bin', 'obj', 'node_modules', '.pytest_cache'}
                                        for p in path.relative_to(directory).parts)):
                continue
            sources[str(path.relative_to(root)).replace('\\', '/')] = hashlib.sha256(path.read_bytes()).hexdigest()
    inputs = dict(source_tree=sources, sdk=catalog_fingerprint(sdk), catalog=_plain(catalog),
                  runtime_sha256=runtime_sha256, probe_sha256=probe_sha256,
                  rule_knowledge_identity=rule_knowledge_identity, loaded_content_identity=loaded_content_identity)
    complete = bool(sources and all((runtime_sha256, probe_sha256, rule_knowledge_identity, loaded_content_identity)))
    return {'complete': complete, 'complete_identity': hashlib.sha256(canonical(inputs).encode()).hexdigest()}


def _plain(value):
    return value.model_dump(mode='json') if hasattr(value, 'model_dump') else value


def rejection_observation(assessment):
    value = dict(assessment)
    if value.get('status') == 'native_invalid':
        text = value.get('native_reason', '')
        value['native_reason_status'] = 'provided' if text else 'not_populated_by_native_predicate'
        value['original_reason'] = value.get('original_reason', value.get('reason', ''))
        value['reason'] = 'native_is_valid_false_with_reason' if text else 'native_is_valid_false_reason_empty'
    return value


def primary_gap(command, *, contract=None, assessment=None, quarantine=None):
    """Deterministic precedence: safety > contract > construction > specific gap."""
    assessment = assessment or {}
    status = assessment.get('status', '')
    reason = assessment.get('reason', '')
    native_reason = assessment.get('native_reason', '')
    rejection = canonical({'reason': reason, 'native_reason': native_reason}) if native_reason else reason
    if quarantine:
        return 'authority_gap', 'execution_quarantine', str(quarantine.get('reason', 'native incident'))
    if contract:
        if assessment.get('origin') == 'play_root' and status in {'resolver_gap', 'construction_gap'}:
            return 'instantiation_gap', reason or 'instance_source_missing', canonical(assessment)
        if assessment.get('origin') == 'play_root' and status == 'rule_not_satisfied':
            return 'state_waiting', 'current_instance_domain_empty', reason
        return 'registered', 'promoted_contract', 'Current tuple still requires parameter resolution and IsValid'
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
        return 'knowledge_gap', 'parameter_relationship_unproven', rejection
    if status in {'rule_not_satisfied', 'native_invalid'}:
        return 'state_waiting', 'current_native_rules', rejection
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
                CREATE TABLE IF NOT EXISTS source_observations (
                    identity TEXT PRIMARY KEY, command TEXT, body TEXT, source TEXT, observed_ns INTEGER);
                CREATE INDEX IF NOT EXISTS source_observation_latest ON source_observations(command,observed_ns DESC);
                CREATE TABLE IF NOT EXISTS evaluations (command TEXT PRIMARY KEY, inputs TEXT, state TEXT, utc_ns INTEGER);''')
            row = db.execute('SELECT id FROM identity').fetchone()
            if row and row[0] != self.identity:
                raise ValueError('Gap projection belongs to another Build/SDK')
            db.execute('INSERT OR IGNORE INTO identity VALUES(?)', (self.identity,))

    def observe(self, name, assessment, *, provenance, observed_ns=None):
        if name not in self.commands or not provenance.get('source') or not provenance.get('sha256'):
            raise ValueError('Observation requires an exact-SDK command and immutable source identity')
        assessment = rejection_observation(assessment)
        body = canonical(assessment)
        identity = hashlib.sha256(canonical([self.identity, name, provenance, assessment]).encode()).hexdigest()
        with self._db() as db:
            db.execute('INSERT OR IGNORE INTO source_observations VALUES(?,?,?,?,?)',
                       (identity, name, body, canonical(provenance), observed_ns or time.time_ns()))
        return identity

    def ingest(self, path, *, expected_sdk=None):
        """Ingest actual Watch/UNE reports, never histories that grant old truth."""
        path = Path(path)
        expected = expected_sdk or catalog_fingerprint(self.sdk)
        if expected != catalog_fingerprint(self.sdk):
            raise ValueError('Observation expected SDK differs')
        size = path.stat().st_size
        if size > MAX_OBSERVATION_BYTES:
            raise ObservationBudgetExceeded(size, MAX_OBSERVATION_BYTES)
        # A producer may append after stat; the allocation stays bounded too.
        with path.open('rb') as stream:
            data = stream.read(MAX_OBSERVATION_BYTES + 1)
        if len(data) > MAX_OBSERVATION_BYTES:
            raise ObservationBudgetExceeded(len(data), MAX_OBSERVATION_BYTES)
        document = json.loads(data)
        declared = document.get('sdk_fingerprint')
        if declared and declared != expected:
            raise ValueError('Observation Build/SDK differs')
        provenance = {'source': str(path), 'sha256': hashlib.sha256(data).hexdigest(),
                      'sdk_fingerprint': expected}
        rows = document.get('assessments', document.get('observations', document.get('outcomes', ())))
        count = 0
        for item in rows:
            value = item.get('result', item)
            if item.get('provenance') and isinstance(value, dict):
                value = {**value, 'parameter_relationships_understood':
                         item['provenance'].get('parameter_relationships_understood') is True}
            name = value.get('command_name', value.get('command', item.get('command_name')))
            if name not in self.commands:
                continue
            self.observe(name, value, provenance=provenance, observed_ns=path.stat().st_mtime_ns)
            count += 1
        return count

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

    def refresh(self, *, contracts=(), assessments=None, quarantines=None, provenance=None, changed=None):
        assessments, quarantines = assessments or {}, quarantines or {}
        grouped = defaultdict(list)
        for value in contracts:
            grade, candidate = (value['grade'], value['capability']) if isinstance(value, dict) else value
            candidate = _plain(candidate)
            if canonical([candidate['context']['build_id'], candidate['context']['sdk_fingerprint']]) != self.identity:
                continue
            grouped[candidate['command_name']].append((grade, candidate))
        with self._db() as db:
            names = self.commands
            if changed is not None and db.execute("SELECT count(*) FROM gaps").fetchone()[0] == len(self.commands):
                names = changed
            for name in names:
                command = self.commands[name]
                old = db.execute('SELECT body FROM gaps WHERE command=?', (name,)).fetchone()
                previous = json.loads(old[0]) if old else {}
                entries = grouped.get(name, ())
                grade = max((grade for grade, _ in entries), key=lambda g: STAGES[g], default='construction')
                observed = db.execute('SELECT body,source FROM source_observations WHERE command=? '
                    'ORDER BY observed_ns DESC,identity DESC LIMIT 1', (name,)).fetchone()
                assessment = rejection_observation(assessments.get(name,
                    json.loads(observed[0]) if observed else previous.get('assessment', {})))
                if assessment.get('origin') == 'play_root':
                    scope = assessment.get('world_identity'), assessment.get('game_date')
                    actors = {}
                    for body, in db.execute('SELECT body FROM source_observations WHERE command=? ORDER BY observed_ns DESC,identity DESC', (name,)):
                        item = json.loads(body)
                        if item.get('origin') != 'play_root' or (item.get('world_identity'), item.get('game_date')) != scope:
                            continue
                        actors.setdefault(item['actor_country_id'], item)
                    passing = next((r for r in actors.values() if r.get('current_native_valid_instances', 0) > 0), None)
                    if passing:
                        assessment = passing
                quarantine = quarantines.get(name) or previous.get('quarantine')
                category, root, detail = primary_gap(command, contract=entries,
                    assessment=assessment, quarantine=quarantine)
                stage = grade if entries else ('parameters' if assessment.get('status') in {
                    'parameter_resolvable', 'native_invalid', 'rule_not_satisfied'} else 'construction')
                row = {'command_name': name, 'class_name': command['class'], 'furthest_stage': stage,
                    'operation_domain': operation_domain(name),
                    'primary_gap': category, 'gap_root': root, 'detail': detail,
                    'provenance': provenance or previous.get('provenance', {}), 'contract_count': len(entries),
                    'assessment': assessment,
                    'quarantine': quarantine,
                    'assessment_basis': 'observed' if observed or name in assessments else 'prior',
                    'observation_source': json.loads(observed[1]) if observed else None,
                    'definition': 'registered is not assigned or current-tuple executable'}
                body = canonical(row)
                if old is None or old[0] != body:
                    db.execute('INSERT INTO observations(command,body,utc_ns) VALUES(?,?,?)', (name, body, time.time_ns()))
                    db.execute('INSERT INTO gaps VALUES(?,?) ON CONFLICT(command) DO UPDATE SET body=excluded.body',
                               (name, body))
        if changed is None:
            return self.snapshot()

    def snapshot(self):
        with self._db() as db:
            rows = [json.loads(row[0]) for row in db.execute('SELECT body FROM gaps ORDER BY command')]
        if len(rows) != len(self.commands) or {r['command_name'] for r in rows} != set(self.commands):
            raise ValueError('Gap projection must cover the complete SDK exactly once')
        backlog = defaultdict(list)
        for row in rows:
            if (operation_domain(row['command_name']) not in {'session', 'script'}
                    and row['primary_gap'] in {'knowledge_gap', 'transport_gap', 'authority_gap', 'instantiation_gap'}):
                backlog[row['gap_root']].append(row['command_name'])
        return {'schema': 'iag.capability_gap_funnel.v1', 'build_sdk_identity': self.identity, 'commands': rows,
            'funnel': {'types': len(rows), 'primary_gaps': dict(Counter(r['primary_gap'] for r in rows)),
                       'primary_gaps_scope': 'all_SDK_inventory_not_gameplay_blocked_denominator',
                       'assessment_basis': dict(Counter(r['assessment_basis'] for r in rows)),
                       'stages': dict(Counter(r['furthest_stage'] for r in rows)),
                       'gameplay': gameplay_funnel(rows)},
            'ranked_backlog': sorted(({'root': root, 'fan_out': len(names), 'types': sorted(names),
                'observed_types': sum(r['assessment_basis'] == 'observed' for r in rows if r['command_name'] in names),
                'prior_types': sum(r['assessment_basis'] == 'prior' for r in rows if r['command_name'] in names),
                'work': 'instance_source' if any(r['primary_gap'] == 'instantiation_gap' for r in rows
                                                if r['command_name'] in names) else 'recovery'}
                for root, names in backlog.items()), key=lambda row: (-row['fan_out'], row['root']))}

    def relevant_inputs(self, name, versions):
        command = self.commands[name]
        return canonical({'sdk_command': hashlib.sha256(canonical(command).encode()).hexdigest(),
                          'dependencies': versions})

    def decision(self, name, *, versions, state):
        if operation_domain(name) in {'session', 'script'}:
            return False, 'frozen_non_gameplay_not_an_acquisition_target'
        inputs = self.relevant_inputs(name, versions)
        with self._db() as db:
            row = db.execute('SELECT body FROM gaps WHERE command=?', (name,)).fetchone()
            previous = db.execute('SELECT inputs,state FROM evaluations WHERE command=?', (name,)).fetchone()
        if row is None:
            return True, 'initial_observation'
        gap = json.loads(row[0])
        if gap['gap_root'] == 'execution_quarantine':
            return False, 'native_incident_requires_review'
        if gap['primary_gap'] in {'registered', 'instantiation_gap'} or gap['contract_count']:
            return False, 'promoted_type_leaves_structure_search'
        if not versions.get('complete'):
            return True, 'dependency_evidence_incomplete_recheck'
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
