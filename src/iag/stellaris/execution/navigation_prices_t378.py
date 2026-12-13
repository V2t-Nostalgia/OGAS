"""Project current navigation fee evidence through the existing quote contract.

No new target, binding, permission or request identity is introduced. Timing
remains unknown: a no-direct-charge proof is not a duration measurement.
"""
from .navigation_actions_t378_targets import COMMANDS
from .t378_costs import quote_data as _current_native_quote

ACTIONS = frozenset((*COMMANDS, "embark_armies", "disband_army"))


def quote_data(validation):
    return _current_native_quote(validation)
