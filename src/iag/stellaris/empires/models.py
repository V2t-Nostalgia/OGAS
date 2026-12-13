"""Declarative Phase 1 models for configured Stellaris empires.

The models carry empire designs and galaxy setup only. Model routing, secrets
and governance bindings belong to Phase 2. Every field here is one that the
T-015 Headless 4.5.4 experiments wrote into ``user_empire_designs_v3.4.txt``
and observed in the generated save; fields that were never exercised are not
modelled.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CAMPAIGN_SCHEMA_VERSION = "ogas.configured_campaign.v1"
DESIGN_KEY_PREFIX = "ogas_cfg_"

SPEC_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,47}$")
DESIGN_KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_.]+$")
SEED_RE = re.compile(r"^\d+:\d+$")


def _literal_text(value: str, field: str) -> str:
    # The engine's escape handling inside quoted strings is untested and the
    # save reader counts braces per line; reject these characters instead of
    # guessing an escape syntax.
    if not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be non-empty without surrounding whitespace")
    if any(ord(ch) < 32 or ch in '"\\{}\x7f' for ch in value):
        raise ValueError(
            f"{field} must not contain quotes, backslashes, braces or control characters"
        )
    return value


def _identifier(value: str, field: str) -> str:
    if not IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"{field} is not a script identifier: {value!r}")
    return value


def _unique_identifiers(values: tuple[str, ...], field: str) -> tuple[str, ...]:
    if not values:
        raise ValueError(f"{field} must not be empty")
    for value in values:
        _identifier(value, field)
    if len(set(values)) != len(values):
        raise ValueError(f"{field} must not contain duplicates")
    return values


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SpeciesDesignSpec(_Frozen):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    species_class: str = Field(alias="class")
    portrait: str
    name: str
    plural: str
    adjective: str
    name_list: str
    gender: Literal["not_set", "male", "female", "indeterminable"] = "not_set"
    traits: tuple[str, ...]

    @field_validator("species_class", "portrait", "name_list")
    @classmethod
    def _ids(cls, value: str, info: Any) -> str:
        return _identifier(value, f"species.{info.field_name}")

    @field_validator("name", "plural", "adjective")
    @classmethod
    def _names(cls, value: str, info: Any) -> str:
        return _literal_text(value, f"species.{info.field_name}")

    @field_validator("traits")
    @classmethod
    def _traits(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique_identifiers(value, "species.traits")


class FlagTextureSpec(_Frozen):
    category: str
    file: str

    @field_validator("category", "file")
    @classmethod
    def _ids(cls, value: str, info: Any) -> str:
        return _identifier(value, f"empire_flag.{info.field_name}")


class EmpireFlagSpec(_Frozen):
    icon: FlagTextureSpec
    background: FlagTextureSpec
    colors: tuple[str, str, str, str]

    @field_validator("colors")
    @classmethod
    def _colors(cls, value: tuple[str, str, str, str]) -> tuple[str, str, str, str]:
        for color in value:
            _identifier(color, "empire_flag.colors")
        return value


class RulerDesignSpec(_Frozen):
    name: str
    gender: Literal["male", "female", "indeterminable"]
    portrait: str
    texture: int = Field(ge=0)
    evolution_mask: int = Field(ge=0)
    attachment: int = Field(ge=0)
    clothes: int = Field(ge=0)
    trait: str
    leader_class: Literal["official", "commander", "scientist"]

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _literal_text(value, "ruler.name")

    @field_validator("portrait", "trait")
    @classmethod
    def _ids(cls, value: str, info: Any) -> str:
        return _identifier(value, f"ruler.{info.field_name}")


class ConfiguredEmpireSpec(_Frozen):
    """One configured empire. Every configured empire is required to spawn."""

    spec_id: str
    design_key: str | None = None
    name: str
    adjective: str
    ship_prefix: str
    species: SpeciesDesignSpec
    authority: str
    government: str
    ethics: tuple[str, ...]
    civics: tuple[str, ...]
    origin: str
    planet_name: str
    planet_class: str
    system_name: str
    initializer: str = ""
    graphical_culture: str
    city_graphical_culture: str
    empire_flag: EmpireFlagSpec
    ruler: RulerDesignSpec
    room: str

    @field_validator("spec_id")
    @classmethod
    def _spec_id(cls, value: str) -> str:
        if not SPEC_ID_RE.fullmatch(value):
            raise ValueError(f"spec_id must match {SPEC_ID_RE.pattern}: {value!r}")
        return value

    @field_validator("design_key")
    @classmethod
    def _design_key(cls, value: str | None) -> str | None:
        if value is not None and not DESIGN_KEY_RE.fullmatch(value):
            raise ValueError(f"design_key must match {DESIGN_KEY_RE.pattern}: {value!r}")
        return value

    @field_validator("name", "adjective", "ship_prefix", "planet_name", "system_name")
    @classmethod
    def _names(cls, value: str, info: Any) -> str:
        return _literal_text(value, info.field_name)

    @field_validator(
        "authority", "government", "origin", "planet_class",
        "graphical_culture", "city_graphical_culture", "room",
    )
    @classmethod
    def _ids(cls, value: str, info: Any) -> str:
        return _identifier(value, info.field_name)

    @field_validator("initializer")
    @classmethod
    def _initializer(cls, value: str) -> str:
        return value if value == "" else _identifier(value, "initializer")

    @field_validator("ethics")
    @classmethod
    def _ethics(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique_identifiers(value, "ethics")

    @field_validator("civics")
    @classmethod
    def _civics(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _unique_identifiers(value, "civics")

    @property
    def key(self) -> str:
        """Design key written to the file and passed to HEADLESS_NG_EMPIRE."""
        return self.design_key if self.design_key is not None else DESIGN_KEY_PREFIX + self.spec_id


class GalaxySetupSpec(_Frozen):
    """``galaxy_config_sp`` in ``settings.txt``; ``num_empires`` counts AI slots."""

    template: str = "tiny"
    shape: str = "elliptical"
    num_empires: int = Field(ge=0)
    num_advanced_empires: int = Field(default=0, ge=0)
    num_fallen_empires: int = Field(default=0, ge=0)
    num_marauder_empires: int = Field(default=0, ge=0)
    random_seed: str = "0:0"

    @field_validator("template", "shape")
    @classmethod
    def _ids(cls, value: str, info: Any) -> str:
        return _identifier(value, f"galaxy.{info.field_name}")

    @field_validator("random_seed")
    @classmethod
    def _seed(cls, value: str) -> str:
        if not SEED_RE.fullmatch(value):
            raise ValueError(f"galaxy.random_seed must be '<uint>:<uint>': {value!r}")
        return value


class ConfiguredCampaignSpec(_Frozen):
    """A batch of configured empires, the optional player slot and galaxy setup.

    ``player_spec_id`` places that design in the Headless player slot through
    ``HEADLESS_NG_EMPIRE``; the others are AI empires forced with
    ``spawn_enabled=always``. Without a player spec the player slot uses the
    prescripted ``default_player_empire`` and every configured empire is AI.
    """

    schema_version: Literal["ogas.configured_campaign.v1"] = CAMPAIGN_SCHEMA_VERSION
    campaign_id: str
    player_spec_id: str | None = None
    default_player_empire: str = "humans1_1"
    galaxy: GalaxySetupSpec
    empires: tuple[ConfiguredEmpireSpec, ...]

    @field_validator("campaign_id")
    @classmethod
    def _campaign_id(cls, value: str) -> str:
        if not SPEC_ID_RE.fullmatch(value):
            raise ValueError(f"campaign_id must match {SPEC_ID_RE.pattern}: {value!r}")
        return value

    @field_validator("default_player_empire")
    @classmethod
    def _default_player(cls, value: str) -> str:
        if not DESIGN_KEY_RE.fullmatch(value):
            raise ValueError(f"default_player_empire is not a design key: {value!r}")
        return value

    @model_validator(mode="after")
    def _consistency(self) -> ConfiguredCampaignSpec:
        if not self.empires:
            raise ValueError("empires must contain at least one configured empire")
        ids = [empire.spec_id for empire in self.empires]
        if len(set(ids)) != len(ids):
            raise ValueError("empires must have unique spec_id values")
        keys = [empire.key for empire in self.empires]
        if len(set(keys)) != len(keys):
            raise ValueError("empires must have unique design keys")
        if self.player_spec_id is not None and self.player_spec_id not in ids:
            raise ValueError(f"player_spec_id {self.player_spec_id!r} is not an empire spec_id")
        if self.player_spec_id is None and self.default_player_empire in keys:
            raise ValueError("default_player_empire must not be a configured design key")
        return self

    def slot_role(self, spec_id: str) -> Literal["player", "ai"]:
        return "player" if spec_id == self.player_spec_id else "ai"

    def ai_empires(self) -> tuple[ConfiguredEmpireSpec, ...]:
        return tuple(e for e in self.empires if e.spec_id != self.player_spec_id)

    def player_empire(self) -> ConfiguredEmpireSpec | None:
        return next((e for e in self.empires if e.spec_id == self.player_spec_id), None)

    def headless_player_key(self) -> str:
        player = self.player_empire()
        return player.key if player is not None else self.default_player_empire

    def canonical_json(self) -> str:
        return json.dumps(
            self.model_dump(mode="json", by_alias=True),
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )

    def sha256(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def load_campaign_spec(path: str | Path) -> ConfiguredCampaignSpec:
    return ConfiguredCampaignSpec.model_validate_json(Path(path).read_text(encoding="utf-8"))
