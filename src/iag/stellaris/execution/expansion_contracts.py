"""Expansion-family view of the single product description table."""
from .product_actions import PRODUCT_ACTIONS

EXPANSION_ACTIONS = {key: row for key, row in PRODUCT_ACTIONS.items() if row.semantic_family == "expansion"}
