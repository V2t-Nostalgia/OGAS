"""Strict complete design DTO and canonical codec; registry bootstrap stays acyclic."""
from __future__ import annotations
import struct
from typing import Annotated
from pydantic import Field, model_validator
from .ship_design_targets_t378 import (BlueprintComponent, BlueprintSection, BlueprintGrowthStage,
                                      ObjectId, ShipDesignTarget, ShipDesignBlueprint)

COMMAND = "create_or_update_ship_design"
CREATE = "create_ship_design_value"
UPDATE = "update_ship_design_value"
MAXIMUM_BINDING_DOCUMENT = 8192

def encode_ship_design_value(blueprint):
    # Reuse W7's adopted canonical producer after registry construction. Its
    # models import domain hooks, so importing it during DTO bootstrap cycles.
    from .ship_design_value_codec_t378 import encode_ship_design_value as encode
    return encode(blueprint)


class CompleteSectionT378(BlueprintSection):
    components: tuple[BlueprintComponent, ...] = Field(..., strict=False)


class CompleteStageT378(BlueprintGrowthStage):
    parent: int = Field(..., ge=0, le=0xFFFFFFFF)
    sections: tuple[CompleteSectionT378, ...] = Field(min_length=1, strict=False)
    required_components: tuple[Annotated[str, Field(min_length=1, max_length=160)], ...] = Field(..., strict=False)


class CompleteBlueprintT378(ShipDesignBlueprint):
    """All declared fields are present, frozen and strictly typed."""
    entity: str = Field(..., max_length=160)
    role: str = Field(..., max_length=160)
    fleet_specialization_tag: str = Field(..., max_length=160)
    upgrade_components_automatically: bool = Field(...)
    growth_stages: tuple[CompleteStageT378, ...] = Field(min_length=1, strict=False)

    @model_validator(mode="after")
    def supported_complete_value(self):
        if self.entity:
            raise ValueError("ship_design_entity_override_not_serialized")
        for stage in self.growth_stages:
            if stage.parent != 0xFFFFFFFF:
                raise ValueError("ship_design_numeric_stage_parent_not_serialized")
        # Encoding also checks embedded NUL and UTF-8. It is not capped to text's
        # 512 bytes; the final six-field request retains its existing 8192 cap.
        encode_ship_design_value(self)
        return self


class CreateDesignValueTargetT378(ShipDesignTarget):
    blueprint: CompleteBlueprintT378


class UpdateDesignValueTargetT378(ShipDesignTarget):
    design_id: ObjectId
    blueprint: CompleteBlueprintT378


TARGET_MODELS = {CREATE: CreateDesignValueTargetT378, UPDATE: UpdateDesignValueTargetT378}


def object_schema():
    return CompleteBlueprintT378.model_json_schema()


def encode_blueprint(value):
    """Object parameter encoding; never accept a wire string as a public target."""
    blueprint = CompleteBlueprintT378.model_validate(value)
    return encode_ship_design_value(blueprint)


def decode_value(wire):
    """Strict canonical sdv1 consumer for binding/operation identity."""
    if (not isinstance(wire, str) or not wire.startswith("sdv1:")
            or len(wire) > MAXIMUM_BINDING_DOCUMENT or (len(wire) - 5) % 2
            or any(c not in "0123456789abcdef" for c in wire[5:])):
        raise ValueError("ship_design_complete_value_encoding_invalid")
    raw = bytes.fromhex(wire[5:])
    at = 0

    def take(size):
        nonlocal at
        if size > len(raw) - at:
            raise ValueError("ship_design_complete_value_truncated")
        value = raw[at:at + size]
        at += size
        return value

    def number():
        return struct.unpack("<I", take(4))[0]

    def count():
        size = number()
        if size > (len(raw) - at) // 4:
            raise ValueError("ship_design_complete_value_count_invalid")
        return size

    def text():
        value = take(number()).decode("utf-8", errors="strict")
        if "\0" in value:
            raise ValueError("ship_design_embedded_nul")
        return value

    if take(4) != b"SDV1":
        raise ValueError("ship_design_complete_value_header_invalid")
    result = dict(zip(("name", "entity", "graphical_culture", "role", "fleet_specialization_tag"),
                      (text() for _ in range(5))))
    upgrade = take(1)[0]
    if upgrade > 1:
        raise ValueError("ship_design_complete_value_bool_invalid")
    result["upgrade_components_automatically"] = bool(upgrade)
    stages = []
    for _ in range(count()):
        stage = {"ship_size": text(), "parent": number()}
        sections = []
        for _ in range(count()):
            section = {"slot": text(), "template": text()}
            section["components"] = [{"slot": text(), "component_id": text()} for _ in range(count())]
            sections.append(section)
        stage["sections"] = sections
        stage["required_components"] = [text() for _ in range(count())]
        stages.append(stage)
    result["growth_stages"] = stages
    if at != len(raw):
        raise ValueError("ship_design_complete_value_trailing_bytes")
    blueprint = CompleteBlueprintT378.model_validate(result)
    if encode_ship_design_value(blueprint) != wire:
        raise ValueError("ship_design_complete_value_not_canonical")
    return blueprint
