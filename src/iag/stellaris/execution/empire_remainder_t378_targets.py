"""Lightweight immutable semantic targets; no domain/registry imports."""
from typing import Annotated, Literal
import re
from pydantic import ConfigDict, Field, field_validator
from iag.core.contracts import FrozenContract

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")]


def civic_wire(value):
    if (type(value) not in (tuple, list) or len(value) > 16
            or any(type(k) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", k) for k in value)
            or len(set(value)) != len(value)):
        raise ValueError("civic_keys_requires_complete_distinct_definition_keys")
    # This narrowly typed complete array uses the existing text binding.
    # Unlike reference arrays an empty civic set is representable.
    wire = "civ1|" + ",".join(value)
    if len(wire.encode("ascii")) > 512:
        raise ValueError("complete_civic_array_exceeds_existing_native_text_binding")
    return wire


class EmpireRemainderTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class SetAutopickLeaderTraitsTargetT378(EmpireRemainderTargetT378):
    """Toggle the country's current setting; Native has no desired-bool field."""
    country_id: Ref


class EmergencyElectionTargetT378(EmpireRemainderTargetT378):
    country_id: Ref


class ElectRulerTargetT378(EmpireRemainderTargetT378):
    leader_id: Ref


class SupportElectionCandidateTargetT378(EmpireRemainderTargetT378):
    leader_id: Ref


class FactionActionTargetT378(EmpireRemainderTargetT378):
    faction_id: Ref
    action_key: Key


class ChangeCivicsTargetT378(EmpireRemainderTargetT378):
    authority_key: Key
    civic_keys: tuple[Key, ...] = Field(max_length=16)

    @field_validator("civic_keys", mode="before")
    @classmethod
    def complete_immutable_civics(cls, value):
        civic_wire(value)
        return tuple(value)


class HireAndAssignLeaderTargetT378(EmpireRemainderTargetT378):
    leader_id: Ref
    # `colony` is a CColony ref, serialized by CLeaderLocation as `planet`.
    destination_type: Literal["ship", "colony", "council_position"]
    destination_id: Ref
    reset_cooldown: bool = True


def location_wire(target):
    target = HireAndAssignLeaderTargetT378.model_validate(target)
    return f"loc1|{target.destination_type}|{target.destination_id}|none|0"
