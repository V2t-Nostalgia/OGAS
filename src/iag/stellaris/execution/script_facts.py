"""Shared script-state facts. Unknown data never implies native legality."""
from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal

@dataclass(frozen=True, order=True)
class ObjectRef:
    native_type: str
    object_id: int


@dataclass(frozen=True)
class Fact:
    value: str | bool | int | Decimal | frozenset[str]
    source: str
    complete: bool = True
    trusted: bool = True


@dataclass
class World:
    facts: dict[ObjectRef, dict[str, Fact]] = field(default_factory=dict)
    links: dict[tuple[ObjectRef, str], ObjectRef] = field(default_factory=dict)
    collections: dict[tuple[ObjectRef, str], tuple[tuple[ObjectRef, ...], bool]] = field(default_factory=dict)

    def objects(self, native_type: str) -> tuple[ObjectRef, ...]:
        return tuple(sorted(ref for ref in self.facts if ref.native_type == native_type))
