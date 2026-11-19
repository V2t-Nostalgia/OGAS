"""Evidence contracts for presentation, independent of action authorization."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from iag.rules.constraints import Evaluation


class FactContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MetricDefinition(FactContract):
    definition: str
    unit: str
    value_type: Literal["number", "string", "boolean", "resource_map"]
    scope: Literal["empire", "colony", "queue_item", "research_slot", "definition"]
    time_basis: str = "snapshot game_date"
    source_path: str
    divisor: float = Field(default=1, gt=0)


class EvidenceReference(FactContract):
    source_kind: Literal["snapshot", "rule_definition"]
    source_id: str = Field(min_length=1)
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    path: str


class DecisionFact(FactContract):
    """A measured/derived value with explicit applicability and source identity."""

    metric: str
    subject: str
    definition: MetricDefinition
    value: Any
    origin: Literal["observed", "derived", "literal"]
    quality: Literal["known", "partial", "unknown"]
    applicability: Literal["applies", "unknown", "conflict", "definition_only"]
    condition: str
    evidence: tuple[EvidenceReference, ...]

    @model_validator(mode="after")
    def validate_value(self):
        if not self.evidence:
            raise ValueError("Fact requires source evidence")
        if self.quality == "unknown":
            if self.value is not None:
                raise ValueError("Unknown fact must carry null")
            return self
        if self.value is None:
            raise ValueError("Known/partial fact requires a value")
        kind, value = self.definition.value_type, self.value
        numeric = lambda v: type(v) in (int, float) and math.isfinite(v)
        valid = (
            numeric(value)
            if kind == "number"
            else isinstance(value, str)
            if kind == "string"
            else type(value) is bool
            if kind == "boolean"
            else isinstance(value, dict)
            and all(
                isinstance(k, str) and (numeric(v) or v is None)
                for k, v in value.items()
            )
        )
        if not valid:
            raise ValueError("Fact value does not match metric type")
        if (
            kind == "resource_map"
            and self.quality == "known"
            and any(v is None for v in value.values())
        ):
            raise ValueError("Incomplete resource map requires partial quality")
        return self

    @property
    def fact_id(self) -> str:
        return content_hash(self.model_dump(mode="json"))


def content_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode()
    ).hexdigest()


class RuleSourceBinding(FactContract):
    """Configured source resolution; matching identities do not prove engine load."""

    package_fingerprint: str
    ast_fingerprint: str
    game_version: str
    definition_ids: tuple[int, ...]
    resolution: Literal["resolved", "unknown", "conflict"]
    correspondence: Literal["matched_recorded_identity", "unknown", "conflict"]
    condition: Literal["true", "false", "unknown"] = "unknown"
    evidence: tuple[EvidenceReference, ...]
    overrides: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...]
    parse_errors: tuple[dict[str, Any], ...]
    recorded_package: str | None
    recorded_game_version: str | None
    condition_unknowns: tuple[str, ...]
    condition_failures: tuple[str, ...]

    @classmethod
    def from_index(
        cls,
        index,
        *,
        key: str,
        family: str,
        recorded_package: str | None = None,
        recorded_game_version: str | None = None,
        evaluation: Evaluation | None = None,
    ):
        package = index.package
        definitions = index.lookup(key, family=family)
        overrides = index.overrides(key, family=family)
        uncertain = any(row["certainty"] != "load_order" for row in overrides)
        resolution = "resolved" if len(definitions) == 1 else "unknown"
        if len(definitions) > 1 or uncertain:
            resolution = "conflict"
        # A failed event/edict cannot override a building definition. Failed
        # declarations in its own namespace or shared expansion sources can.
        if index.parse_errors_for_families(family, "inline_scripts", "scripted_variables"):
            resolution = "unknown"
        versions_known = all(
            v and v != "unknown"
            for v in (
                recorded_game_version,
                package.game_version,
            )
        )
        correspondence = "unknown"
        if (recorded_package and recorded_package != package.fingerprint) or (
            versions_known and recorded_game_version != package.game_version
        ):
            correspondence = "conflict"
        elif recorded_package == package.fingerprint and versions_known:
            correspondence = "matched_recorded_identity"
        return cls(
            package_fingerprint=package.fingerprint,
            ast_fingerprint=package.ast_fingerprint,
            game_version=package.game_version,
            definition_ids=tuple(d.definition_id for d in definitions),
            resolution=resolution,
            correspondence=correspondence,
            condition=evaluation.truth.value if evaluation else "unknown",
            evidence=tuple(
                EvidenceReference(
                    source_kind="rule_definition",
                    source_id=str(d.definition_id),
                    source_sha256=d.source.sha256,
                    path=f"{d.source.relative_path}:{d.source.line}",
                )
                for d in definitions
            ),
            overrides=overrides,
            warnings=package.warnings,
            parse_errors=package.parse_errors,
            recorded_package=recorded_package,
            recorded_game_version=recorded_game_version,
            condition_unknowns=evaluation.unknown if evaluation else (),
            condition_failures=evaluation.failures if evaluation else (),
        )
