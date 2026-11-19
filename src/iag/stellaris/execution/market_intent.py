"""Immediate-trade intent semantics, backed by exact-build native read proofs."""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from decimal import Decimal

BUILD = '121ecb516cbc5f1d39917fbcc36620534384e2c2'
AMOUNT_RVA = 0x1d4c890
AMOUNT_SIGNATURE = bytes.fromhex('488b4e084863c2480faf8158010000c3')
ACTIONS = {'buy': 'market_buy_resource', 'sell': 'market_sell_resource'}


def market_action(direction, resource, lots):
    if not isinstance(direction, str) or direction not in ACTIONS:
        raise ValueError('direction must be buy or sell; monthly orders are a separate operation')
    if not isinstance(resource, str) or not resource or len(resource) > 256:
        raise ValueError('resource must be a current native resource key')
    if type(lots) is not int or not 1 <= lots <= 0x7fffffff:
        raise ValueError('lots must be a positive signed-32-bit integer, not resource units or a price')
    return ACTIONS[direction]


def amount_terms(resource, lots, raw_per_lot, currency):
    market_action('buy', resource, lots)
    if type(raw_per_lot) is not int or raw_per_lot <= 0:
        raise ValueError('Resource has no positive native immediate-trade unit')
    raw_amount = raw_per_lot * lots
    if raw_amount > 0x7fffffffffffffff:
        raise ValueError('Requested trade amount overflows native fixed-point arithmetic')
    # CFixedPoint scale from the same build; decimal strings preserve exact units.
    units = lambda raw: format(Decimal(raw) / Decimal(100000), 'f')
    return {'resource': resource, 'lots': lots, 'units_per_lot': units(raw_per_lot),
            'resource_amount': units(raw_amount), 'currency': currency,
            'total_price': None, 'fee': None, 'price_quality': 'unknown',
            'quantity_source': 'current_native_resource_definition',
            'trade_kind': 'immediate', 'limitations': [
                'Price and fee require a current native quote; quantity is not price.',
                'Native legality is rechecked at execution; this is not a monthly order.']}


def intent_snapshot(candidate, recipe, snapshot, world):
    """Prove a supplied integer input without treating Producer samples as an enum.

    Only the recovered immediate-trade multiplier is widened. Resource, actor,
    direction, relations and all native validation remain on the shared path.
    """
    from .native_candidates import NativeValueDomain

    action = candidate.tool.action_type
    if action not in ACTIONS.values():
        return snapshot
    direction = next(k for k, v in ACTIONS.items() if v == action)
    target = candidate.target
    layout = world.layout
    if (candidate.context.build_id != layout.build_id or recipe.build != layout.build_id
            or candidate.command_name != f'market_{direction}_resource_command'
            or candidate.scope != 'market_trade'
            or candidate.parameter_fields != {'resource_key': 'trade_data.resource', 'lots': 'multiplier'}):
        raise ValueError('Immediate market intent does not match the recovered contract')
    market_action(direction, target['resource_key'], target['lots'])
    fields = {f.name: f for f in recipe.fields}
    multiplier = fields.get('multiplier')
    if multiplier is None or multiplier.storage_kind != 'i32' or multiplier.source != 'sdk_value':
        raise ValueError('Immediate market multiplier recipe differs from the recovered ABI')
    # Signature checking and the effective native definition are repeated on
    # preparation AND execution, including date changes and Mod overrides.
    terms = world.market_trade_terms(target['resource_key'], target['lots'])
    amount_rva, amount_signature = layout.signature(AMOUNT_RVA, AMOUNT_SIGNATURE)
    proof = {'build': layout.build_id, 'function_rva': amount_rva,
             'signature': amount_signature.hex(), 'terms': terms, 'input': target}
    domain = NativeValueDomain(snapshot.graph.identity, (target['lots'],), False,
        'explicit_immediate_trade_integer',
        hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest())
    return replace(snapshot, domains={**snapshot.domains, 'multiplier': domain})
