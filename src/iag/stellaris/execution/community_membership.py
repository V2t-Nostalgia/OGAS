"""Scoped candidates and saved effects for the player's community membership."""
from iag.stellaris.state.state_index import WorldStateIndex

from .product_hooks import native_bindings
from .queued_galactic_stance import _community, _refs
from .save_reconciliation import _evidence


JOIN = 'join_galactic_community'


def _member(index, owner):
    return owner in _refs(_community(index), 'members')


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    index, owner = saved.snapshot.index, saved.actor
    if not _community(index) or _member(index, owner) == (action == JOIN):
        return {'candidates': [], 'truncated': False}
    return {'candidates': [{'parameters': {}, 'evidence': {'basis': 'saved_community_membership'}}],
            'truncated': False}


def bindings(action, target, owner, index, catalog=None):
    community = _community(index)
    if not community or _member(index, owner) == (action == JOIN):
        raise ValueError('The requested membership change does not match the current player state.')
    values = {'country': owner}
    if action == JOIN:
        values['has_galactic_emperor'] = community.get('empire') == 'yes'
    return native_bindings(action, values)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, 'owner': owner, 'action': action, 'before': _member(saved.snapshot.index, owner)}


def read_effect(action, target, owner, save, posted):
    basis = posted.get('department_effect_basis') or {}
    before = basis.get('before') if (basis.get('owner'), basis.get('action')) == (owner, action) else None
    after = _member(save.get("index") or WorldStateIndex(save["gamestate"]), owner)
    verified = before is not None and before != after == (action == JOIN)
    return _evidence(save, posted, target, {'member_before': before, 'member_after': after},
                     True if verified else None,
                     'community_membership_changed' if verified else 'community_membership_unconfirmed')
