"""Stable public input models independent of the optional module installer."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CountryIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    mxid: str | None = None
    control: Literal["human", "llm", "admin"] = "human"
    model_role: str | None = None
    entity_uuid: UUID | None = None

    @field_validator("country_id", mode="before")
    @classmethod
    def normalize_country_id(cls, value):
        return str(value)

    @field_validator("mxid")
    @classmethod
    def validate_mxid(cls, value):
        if value is not None and not value.startswith("@"):
            raise ValueError("Matrix identities must be full MXIDs")
        return value

    @model_validator(mode="after")
    def require_interactive_mxid(self):
        if self.control in {"human", "llm"} and not self.mxid:
            raise ValueError("interactive diplomacy countries require an MXID")
        return self


class ClaimableCountry(BaseModel):
    """A human seat the companion setup route may bind to an OpenID account."""

    model_config = ConfigDict(extra="forbid")

    country_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    entity_uuid: UUID | None = None

    @field_validator("country_id", mode="before")
    @classmethod
    def normalize_country_id(cls, value):
        return str(value)


class SessionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    start_date: str
    countries: list[CountryIdentity] = Field(min_length=2)
    claimable_countries: list[ClaimableCountry] = Field(default_factory=list)
    settings: dict = Field(default_factory=dict)
    policies: dict[str, str] = Field(default_factory=dict)

    @field_validator("start_date", mode="before")
    @classmethod
    def normalize_date(cls, value):
        if isinstance(value, str):
            return value.strip().replace("-", ".").replace("/", ".")
        if isinstance(value, dict):
            return f"{int(value['year']):04d}.{int(value['month']):02d}.{int(value['day']):02d}"
        if all(hasattr(value, field) for field in ("year", "month", "day")):
            return f"{value.year:04d}.{value.month:02d}.{value.day:02d}"
        raise ValueError("game date must be YYYY.MM.DD")

    @model_validator(mode="after")
    def unique_countries(self):
        ids = [country.country_id for country in self.countries]
        mxids = [country.mxid for country in self.countries if country.mxid]
        if len(ids) != len(set(ids)):
            raise ValueError("country ids must be unique")
        if len(mxids) != len(set(mxids)):
            raise ValueError("Matrix identities must be unique")
        return self


class SourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1)
    reference: str = Field(min_length=1)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    detail: str | None = None
