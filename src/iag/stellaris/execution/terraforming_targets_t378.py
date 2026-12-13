"""Semantic terraforming targets, independent of shared registry import order."""
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract


class TerraformingTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    planet_id: int = Field(ge=0, lt=0xFFFFFFFF)


class StartTerraformingTarget(TerraformingTarget):
    terraform_link_index: int = Field(ge=0, lt=0x80000000)
    target_class: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")


class CancelTerraformingTarget(TerraformingTarget):
    expected_target_class: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")


class NativeTerraformLink(FrozenContract):
    """Current engine CTerraformDatabase row; eligibility stays with IsValid."""
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    index: int = Field(ge=0, lt=0x80000000)
    from_class: str = Field(min_length=1, max_length=160)
    to_class: str = Field(min_length=1, max_length=160)


TARGET_MODELS = {"start_terraforming": StartTerraformingTarget,
                 "cancel_terraforming": CancelTerraformingTarget}
