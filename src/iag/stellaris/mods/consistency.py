"""Compare what the engine actually loaded with the materialized playset.

Evidence (Stellaris 4.5.4, T-033 Headless runs): a save's ``meta`` ``mods`` block
lists the display ``name`` of every loaded mod as written in its registry
``mod/*.mod`` descriptor, but sorted by name rather than in load order, and it
omits entries the engine skipped.  It is therefore authoritative for the *set*
of loaded mods.  Order is established before process creation by the hash check
of ``dlc_load.json``, whose ``enabled_mods`` order the engine follows.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

_MODS_BLOCK = re.compile(r'(?m)^mods\s*=\s*\{([^{}]*)\}')
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')

CONSISTENT = "consistent"
INCONSISTENT = "inconsistent"
UNVERIFIED = "unverified"


def meta_mods(meta_text: str) -> tuple[str, ...] | None:
    """Mod names from a save ``meta``; ``()`` for a vanilla save, ``None`` if unparsable."""

    match = _MODS_BLOCK.search(meta_text)
    if match is None:
        return None if re.search(r"(?m)^mods\s*=", meta_text) else ()
    return tuple(value.replace('\\"', '"') for value in _STRING.findall(match.group(1)))


def compare_loaded_mods(record: dict, loaded_names: tuple[str, ...], *, evidence: dict[str, Any]) -> dict:
    expected = Counter(item["name"] for item in record["enabled"])
    actual = Counter(loaded_names)
    missing = sorted((expected - actual).elements())
    unexpected = sorted((actual - expected).elements())
    duplicates = sorted(name for name, count in expected.items() if count > 1)
    return {
        "status": INCONSISTENT if missing or unexpected else CONSISTENT,
        "materialization_id": record["materialization_id"],
        "playset_id": record["playset_id"],
        "playset_revision": record["playset_revision"],
        "expected_count": sum(expected.values()),
        "loaded_count": sum(actual.values()),
        "not_loaded": missing,
        "unexpected": unexpected,
        "ambiguous_names": duplicates,
        "order_evidence": "dlc_load_sha256_verified_before_process_creation",
        "set_evidence": evidence,
    }
