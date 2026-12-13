"""First science-governance batch; registry-independent strict targets."""
from typing import Literal

from pydantic import ConfigDict, Field

from iag.core.contracts import FrozenContract


class ScienceSettingTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    enabled: bool


class AutoResearchTarget(ScienceSettingTarget):
    area: Literal["physics", "society", "engineering"]


class ConfigureAutoBuyTarget(ScienceSettingTarget):
    pass


class ConfigureAutoCullingTarget(ScienceSettingTarget):
    ship_category_key: str = Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9_.-]+$")


class CancelSpecialProjectTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    special_project_id: int = Field(ge=0,lt=0xFFFFFFFF)
    expected_project_key: str = Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9_.-]+$")


class LeaveArchaeologicalSiteTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    archaeological_site_id: int = Field(ge=0,lt=0xFFFFFFFF)


TARGET_MODELS = {
    "auto_research": AutoResearchTarget,
    "cancel_special_project": CancelSpecialProjectTarget,
    "leave_archaeological_site": LeaveArchaeologicalSiteTarget,
    "configure_auto_buy": ConfigureAutoBuyTarget,
    "configure_auto_culling": ConfigureAutoCullingTarget,
}
