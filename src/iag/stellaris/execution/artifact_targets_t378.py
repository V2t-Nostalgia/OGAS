"""Independent targets for own relic/artifact/astral/patron command families."""
from typing import Literal
from pydantic import ConfigDict,Field
from iag.core.contracts import FrozenContract


class ArtifactTarget(FrozenContract):
    model_config=ConfigDict(strict=True,frozen=True,extra="forbid")


class ActivateRelicTarget(ArtifactTarget):
    relic_key:str=Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9_.-]+$")


class ArtifactActionTarget(ArtifactTarget):
    action_key:str=Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9_.-]+$")


class ActivateAstralActionTarget(ArtifactActionTarget):
    system_id:int=Field(ge=0,lt=0xFFFFFFFF)


class ActivateAccordTarget(ArtifactTarget):
    relation_id:int=Field(ge=0,lt=0xFFFFFFFF)
    patron_key:str=Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9_.-]+$")
    accord_key:str=Field(min_length=1,max_length=128,pattern=r"^[A-Za-z0-9_.-]+$")


class ArtifactAccordRow(ArtifactTarget):
    relation_id:int=Field(ge=0,lt=0xFFFFFFFF)
    owner:int=Field(ge=0,lt=0xFFFFFFFF)
    patron_key:str=Field(min_length=1,max_length=128)
    accord_key:str=Field(min_length=1,max_length=128)
    native_index:int=Field(ge=0,le=0x7FFFFFFF)


class ArtifactCurrentValues(ArtifactTarget):
    schema_version:Literal["ogas.artifact_current_values.v1"]
    owner:int=Field(ge=0,lt=0xFFFFFFFF)
    accords:list[ArtifactAccordRow]=Field(max_length=4096)
    truncated:bool=False


TARGET_MODELS={"activate_relic":ActivateRelicTarget,"artifact_action":ArtifactActionTarget,
               "activate_astral_action":ActivateAstralActionTarget,"activate_accord":ActivateAccordTarget}
