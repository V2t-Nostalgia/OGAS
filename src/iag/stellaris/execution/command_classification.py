"""Architect-frozen scope labels, never a substitute for native legality."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def frozen_classification():
    document = json.loads(Path(__file__).with_name('gameplay_classification.json').read_text())
    categories = document['categories']
    mapping = {}
    for domain, names in categories.items():
        if domain not in {'gameplay', 'session', 'script'}:
            raise ValueError('Unknown frozen operation domain')
        for name in names:
            if name in mapping:
                raise ValueError('Duplicate frozen Command classification')
            mapping[name] = domain
    return mapping


def operation_domain(command_name):
    # The frozen census is partial. Absence is not evidence for either class.
    return frozen_classification().get(command_name, 'unclassified')


def gameplay_funnel(rows):
    gameplay = [row for row in rows if operation_domain(row['command_name']) == 'gameplay']
    return {'classification_source': 'ARCH-20261023-recovery-evidence/gap_classes.json',
        'classification_complete': all(operation_domain(row['command_name']) != 'unclassified' for row in rows),
        'sdk_types': len(rows), 'known_gameplay_types': len(gameplay),
        'known_non_gameplay_types': sum(operation_domain(row['command_name']) in {'session', 'script'} for row in rows),
        'unclassified_types': sum(operation_domain(row['command_name']) == 'unclassified' for row in rows),
        'gameplay_registered': sum(bool(row['contract_count']) for row in gameplay),
        'gameplay_state_waiting': sum(row['primary_gap'] == 'state_waiting' for row in gameplay),
        'gameplay_technical_blocked': sum(not row['contract_count'] and row['primary_gap'] != 'state_waiting' for row in gameplay),
        'definition': 'Only explicitly frozen gameplay labels enter this denominator; unclassified is reported separately.'}
