"""Strict read-only wire projection of the T413 local-player stockpile."""
from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from iag.core.contracts import FrozenContract

ResourceKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_]{1,128}$")]
FixedValue = Annotated[int, Field(ge=-(1 << 63), lt=1 << 63)]


class PlayerResources(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal["ogas.player_resources.v1"] = Field(alias="schema")
    country_id: Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
    world_identity: Annotated[int, Field(gt=0)]
    instance_id: Annotated[int, Field(gt=0)]
    game_date: Annotated[int, Field(ge=0, le=0xFFFFFFFF)]
    scale: Literal[100000]
    source: Literal["protected_stockpile_t413"]
    rule_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    resources_fixed: dict[ResourceKey, FixedValue]
