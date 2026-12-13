"""Complete immutable ideology targets. Lightweight imports for registry boot."""
from typing import Annotated
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract
from .identity_actions_t378_targets import Text

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")]
Tier = Annotated[int, Field(ge=1, le=0x7FFFFFFF)]
Index = Annotated[int, Field(ge=0, le=0x7FFFFFFF)]


class IdeologyTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    ideology_id: Ref


class AdoptIdeologyTargetT378(IdeologyTargetT378):
    pass


class AbandonIdeologyTargetT378(IdeologyTargetT378):
    pass


class SelectIdeologyTenetTargetT378(IdeologyTargetT378):
    tenet_key: Key
    tier: Tier
    index: Index


class RerollIdeologyTenetsTargetT378(IdeologyTargetT378):
    tier: Tier
    index: Index
    amendment: bool = False


class CancelIdeologyActionTargetT378(IdeologyTargetT378):
    action_key: Key


class RenameIdeologyTargetT378(IdeologyTargetT378):
    new_name: Text
