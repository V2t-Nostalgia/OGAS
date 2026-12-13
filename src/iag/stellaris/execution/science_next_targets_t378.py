"""Registry-independent strict archive targets and current Native producer rows."""
from typing import Literal
from pydantic import ConfigDict,Field
from iag.core.contracts import FrozenContract


class SpecimenTarget(FrozenContract):
    model_config=ConfigDict(strict=True,frozen=True,extra="forbid")
    exhibit_id:int=Field(ge=0,lt=0xFFFFFFFF)
    expected_specimen_key:str=Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9_.-]+$")


class UnlockExhibitTarget(SpecimenTarget):
    pass


class ToggleExhibitTarget(SpecimenTarget):
    enabled:bool


class SellSpecimenTarget(SpecimenTarget):
    pass


class StoreSpecimenTarget(SpecimenTarget):
    pass


class DisplaySpecimenTarget(SpecimenTarget):
    pass


class ScienceNextArchiveRow(FrozenContract):
    model_config=ConfigDict(strict=True,frozen=True,extra="forbid")
    exhibit_id:int=Field(ge=0,lt=0xFFFFFFFF)
    owner:int=Field(ge=0,lt=0xFFFFFFFF)
    location:Literal["displayed","storage"]
    exhibition_index:int|None=Field(default=None,ge=0,le=0x7FFFFFFF)
    exhibit_index:int|None=Field(default=None,ge=0,le=0x7FFFFFFF)
    unlocked:bool
    active:bool


class ScienceNextArchive(FrozenContract):
    model_config=ConfigDict(strict=True,frozen=True,extra="forbid")
    schema_version:Literal["ogas.science_next_archive.v1"]
    owner:int=Field(ge=0,lt=0xFFFFFFFF)
    rows:list[ScienceNextArchiveRow]=Field(max_length=4096)
    truncated:bool=False


TARGET_MODELS={
    "unlock_exhibit":UnlockExhibitTarget,
    "toggle_exhibit":ToggleExhibitTarget,
    "sell_specimen":SellSpecimenTarget,
    "store_specimen":StoreSpecimenTarget,
    "display_specimen":DisplaySpecimenTarget,
}
