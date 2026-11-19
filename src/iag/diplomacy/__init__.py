"""OGAS-owned diplomacy application boundary."""

from .adapter import DiplomacyAdapter, DiplomacyUnavailable
from .contracts import CountryIdentity, SessionConfig, SourceRef

__all__ = [
    "CountryIdentity",
    "DiplomacyAdapter",
    "DiplomacyUnavailable",
    "SessionConfig",
    "SourceRef",
]
