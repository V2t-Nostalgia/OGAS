"""Leader-family view of the single product description table.

Command recipes adapted from Yidhar/stellaris-mcp 84374c6,
stellaris_bridge/src/leader_manager.cpp (MIT, Copyright (c) 2026 Yidhar).
The runtime and authority/receipt paths remain OGAS\'s.
"""
from .product_actions import PRODUCT_ACTIONS

ROSTER_ACTIONS = frozenset({"hire_scientist", "hire_commander", "hire_official", "assign_scientist", "assign_council_leader"})

LEADER_ACTIONS = {key: row for key, row in PRODUCT_ACTIONS.items() if row.semantic_family == "leaders"}
