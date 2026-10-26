"""Candidate parameter resolution against one current scoped world.

Script conditions may rank or reject an exactly known candidate.  They never
make it dispatchable: every request must be checked by the native ``IsValid``
path for the same session, country, world and rule-package fingerprint.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .constraints import Truth, World
from .store import ConditionView, DefinitionView, RulePackage


class CandidateError(RuntimeError):
    """Candidate construction or validation violated an explicit contract."""


class NativeValidationUnavailable(CandidateError):
    """The exact native validation context is missing."""


@dataclass(frozen=True)
class ParameterChoice:
    """One source-backed value; incomplete values stay visibly incomplete."""

    value: str | int | bool
    source: str
    scope: str
    object_type: str | None = None
    object_id: int | None = None
    complete: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "source": self.source,
            "scope": self.scope,
            "object_type": self.object_type,
            "object_id": self.object_id,
            "complete": self.complete,
        }


@dataclass(frozen=True)
class ScopedWorldView:
    """Current observation plus only explicitly provided option domains."""

    session_id: str
    country_id: int
    snapshot_sha256: str
    game_date: str | int | None
    parameter_options: Mapping[str, tuple[ParameterChoice, ...]] = field(
        default_factory=dict
    )
    objects: Mapping[str, frozenset[int]] = field(default_factory=dict)
    constraint_world: World = field(default_factory=World)
    world_identity: int | None = None
    native_game_date: int | None = None
    revision: int | None = None
    timeline: str | None = None
    domains: Mapping[str, Any] = field(default_factory=dict)
    visibility: Mapping[str, Any] = field(default_factory=dict)
    errors: tuple[str, ...] = ()
    current: Any = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not self.session_id:
            raise ValueError("Scoped world requires session_id")
        if not self.snapshot_sha256:
            raise ValueError("Scoped world requires snapshot_sha256/snapshot_id")
        if type(self.country_id) is not int or self.country_id < 0:
            raise ValueError("Scoped world requires a non-negative country_id")

    @property
    def is_current(self) -> bool:
        if self.current is None:
            return True
        try:
            return bool(self.current())
        except Exception:  # noqa: BLE001 - any provider failure fails closed
            return False

    @classmethod
    def from_observation(
        cls,
        observation: Mapping[str, Any] | Any,
        *,
        parameter_options: Mapping[str, tuple[ParameterChoice, ...]],
        objects: Mapping[str, frozenset[int]] | None = None,
        constraint_world: World | None = None,
        world_identity: int | None = None,
        native_game_date: int | None = None,
        current: Any = None,
    ) -> ScopedWorldView:
        """Adapt ``ObservationSource.visible`` without inventing native identity."""

        def read(name: str) -> Any:
            if isinstance(observation, Mapping):
                return observation.get(name)
            return getattr(observation, name, None)

        errors = read("errors") or ()
        if isinstance(errors, Mapping):
            errors = tuple(f"{key}: {value}" for key, value in errors.items())
        elif isinstance(errors, str):
            errors = (errors,)
        return cls(
            session_id=str(read("session_id") or ""),
            country_id=read("country_id"),
            snapshot_sha256=str(read("snapshot_id") or ""),
            game_date=read("game_date"),
            parameter_options=parameter_options,
            objects=objects or {},
            constraint_world=constraint_world or World(),
            world_identity=world_identity,
            native_game_date=native_game_date,
            revision=read("revision"),
            timeline=read("timeline"),
            domains=read("domains") or {},
            visibility=read("visibility") or {},
            errors=tuple(str(item) for item in errors),
            current=current,
        )


@dataclass(frozen=True)
class ConditionEvidence:
    rule_key: str
    family: str | None
    definition: DefinitionView | None
    truth: Truth
    sections: tuple[ConditionView, ...]
    evaluations: tuple[dict[str, Any], ...]
    unknown: tuple[str, ...]
    failures: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule_key": self.rule_key,
            "family": self.family,
            "definition": self.definition.as_dict() if self.definition else None,
            "truth": self.truth.value,
            "sections": [section.as_dict() for section in self.sections],
            "evaluations": list(self.evaluations),
            "unknown": list(self.unknown),
            "failures": list(self.failures),
        }


@dataclass(frozen=True)
class RuleCandidateRequest:
    """A deterministic, not-yet-dispatchable semantic candidate."""

    schema_version: str
    candidate_id: str
    capability: str
    action_type: str
    action_version: int
    parameters: Mapping[str, Any]
    parameter_provenance: Mapping[str, tuple[ParameterChoice, ...]]
    session_id: str
    country_id: int
    snapshot_sha256: str
    observation_revision: int | None
    timeline: str | None
    game_date: str | int | None
    world_identity: int | None
    native_game_date: int | None
    rule_package_fingerprint: str
    ast_fingerprint: str
    condition_truth: Truth
    conditions: tuple[ConditionEvidence, ...]
    source_rules: tuple[DefinitionView, ...]
    uncertainties: tuple[str, ...]
    native_validation_required: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "capability": self.capability,
            "action_type": self.action_type,
            "action_version": self.action_version,
            "parameters": dict(self.parameters),
            "parameter_provenance": {
                key: [choice.as_dict() for choice in choices]
                for key, choices in self.parameter_provenance.items()
            },
            "session_id": self.session_id,
            "country_id": self.country_id,
            "snapshot_sha256": self.snapshot_sha256,
            "observation_revision": self.observation_revision,
            "timeline": self.timeline,
            "game_date": self.game_date,
            "world_identity": self.world_identity,
            "native_game_date": self.native_game_date,
            "rule_package_fingerprint": self.rule_package_fingerprint,
            "ast_fingerprint": self.ast_fingerprint,
            "condition_truth": self.condition_truth.value,
            "conditions": [condition.as_dict() for condition in self.conditions],
            "source_rules": [rule.as_dict() for rule in self.source_rules],
            "uncertainties": list(self.uncertainties),
            "native_validation_required": self.native_validation_required,
            "dispatch_eligible": False,
        }


@dataclass(frozen=True)
class CandidateResolution:
    capability: str
    available: bool
    candidates: tuple[RuleCandidateRequest, ...]
    rejected: tuple[dict[str, Any], ...]
    unresolved: tuple[str, ...]
    world_session_id: str
    world_country_id: int
    world_current: bool
    package_fingerprint: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "available": self.available,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "rejected": list(self.rejected),
            "unresolved": list(self.unresolved),
            "world_session_id": self.world_session_id,
            "world_country_id": self.world_country_id,
            "world_current": self.world_current,
            "package_fingerprint": self.package_fingerprint,
            "native_validation_required": True,
        }


@dataclass(frozen=True)
class NativeCandidateEvidence:
    session_id: str
    country_id: int
    snapshot_sha256: str
    world_identity: int | None
    native_game_date: int | None
    rule_package_fingerprint: str
    candidate_id: str
    native_is_valid: bool | None
    status: str
    detail: str
    validator_identity: str
    sdk_fingerprint: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class ValidatedCandidate:
    candidate: RuleCandidateRequest
    native_is_valid: bool | None
    dispatch_eligible: bool
    evidence: NativeCandidateEvidence | None
    errors: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.dispatch_eligible and (self.native_is_valid is not True or self.errors):
            raise ValueError(
                "Dispatch eligibility requires true native IsValid evidence without errors"
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate.as_dict(),
            "native_is_valid": self.native_is_valid,
            "dispatch_eligible": self.dispatch_eligible,
            "evidence": self.evidence.as_dict() if self.evidence else None,
            "errors": list(self.errors),
        }


@runtime_checkable
class NativeValidator(Protocol):
    def validate(self, candidate: RuleCandidateRequest) -> NativeCandidateEvidence: ...


NativeValidatorCallback = Callable[[RuleCandidateRequest], NativeCandidateEvidence]


@dataclass(frozen=True)
class _Capability:
    capability: str
    action_type: str
    action_version: int
    required: tuple[str, ...]
    optional: tuple[str, ...]
    spec: Any = None


def _walk_capability_mappings(value: Any, path: tuple[str, ...] = ()):
    if isinstance(value, Mapping):
        yield path, value
        for key, child in value.items():
            if isinstance(child, (Mapping, list, tuple)):
                yield from _walk_capability_mappings(child, path + (str(key),))


class CapabilityCatalog:
    """Adapter for ActionRegistry or the existing capabilities mapping."""

    def __init__(self, registry: Any) -> None:
        self.registry = registry

    def resolve(self, capability: str) -> _Capability | None:
        registry = self.registry
        if registry is None:
            return None
        if hasattr(registry, "registry") and not hasattr(registry, "all"):
            registry = registry.registry
        specs: list[Any] = []
        if hasattr(registry, "all"):
            specs = list(registry.all())
        elif isinstance(registry, Mapping):
            return self._from_mapping(capability, registry)
        else:
            try:
                specs = list(registry)
            except TypeError:
                return None
        for spec in specs:
            action_type = str(getattr(spec, "action_type", ""))
            action_version = int(getattr(spec, "action_version", 1))
            semantic = str(
                getattr(spec, "semantic_capability", "")
                or f"stellaris.action.{action_type}.v{action_version}"
            )
            if capability not in {
                action_type,
                semantic,
                f"{action_type}.v{action_version}",
            }:
                continue
            model = getattr(spec, "target_model", None)
            fields = getattr(model, "model_fields", {}) if model is not None else {}
            required = tuple(
                name
                for name, item in fields.items()
                if bool(getattr(item, "is_required", lambda: True)())
            )
            optional = tuple(name for name in fields if name not in required)
            return _Capability(
                capability=semantic,
                action_type=action_type,
                action_version=action_version,
                required=required,
                optional=optional,
                spec=spec,
            )
        return None

    def _from_mapping(
        self, capability: str, registry: Mapping[str, Any]
    ) -> _Capability | None:
        matches: list[tuple[tuple[str, ...], Mapping[str, Any]]] = []
        for path, value in _walk_capability_mappings(registry):
            if capability in {
                path[-1] if path else "",
                value.get("capability"),
                value.get("semantic_capability"),
            }:
                matches.append((path, value))
        if len(matches) != 1:
            return None
        path, value = matches[0]
        action_type = str(value.get("action_type") or path[-1])
        action_version = int(value.get("action_version") or 1)
        parameters = value.get("parameters")
        if not isinstance(parameters, Mapping):
            required: tuple[str, ...] = ()
            optional: tuple[str, ...] = ()
        else:
            required = tuple(
                str(name)
                for name, item in parameters.items()
                if isinstance(item, Mapping) and bool(item.get("required", True))
            )
            optional = tuple(name for name in parameters if name not in required)
        return _Capability(
            capability=str(
                value.get("semantic_capability")
                or f"stellaris.action.{action_type}.v{action_version}"
            ),
            action_type=action_type,
            action_version=action_version,
            required=required,
            optional=optional,
            spec=None,
        )


def _digest(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _object_choice_issue(choice: ParameterChoice, world: ScopedWorldView) -> str | None:
    if choice.object_type is None and choice.object_id is None:
        return None
    if choice.object_type is None or choice.object_id is None:
        return "object_choice_missing_type_or_id"
    scoped = world.objects.get(choice.object_type)
    if scoped is None:
        return f"object_type_not_scoped:{choice.object_type}"
    if choice.object_id not in scoped:
        return f"object_not_in_current_world:{choice.object_type}:{choice.object_id}"
    return None


def resolve_parameters(
    capability: _Capability,
    world: ScopedWorldView,
    *,
    parameters: Mapping[str, object] | None = None,
    limit: int = 8,
) -> tuple[tuple[dict[str, Any], dict[str, tuple[ParameterChoice, ...]]], ...]:
    """Resolve observed options without inventing scalar, enum or object IDs."""

    if not 1 <= limit <= 32:
        raise ValueError("limit must be between 1 and 32")
    if parameters is not None:
        unknown = set(parameters) - set(capability.required) - set(capability.optional)
        if unknown:
            raise CandidateError(f"Unknown capability parameters: {sorted(unknown)}")
        missing = set(capability.required) - set(parameters)
        if missing:
            raise CandidateError(f"Missing capability parameters: {sorted(missing)}")
        provenance: dict[str, tuple[ParameterChoice, ...]] = {}
        values: dict[str, Any] = {}
        for name, value in parameters.items():
            if isinstance(value, ParameterChoice):
                choice = value
            else:
                choice = ParameterChoice(value=value, source="caller", scope="explicit")
            issue = _object_choice_issue(choice, world)
            if issue:
                raise CandidateError(issue)
            provenance[name] = (choice,)
            values[name] = choice.value
        return ((values, provenance),)

    domains: list[tuple[str, tuple[ParameterChoice, ...]]] = []
    missing: list[str] = []
    for name in capability.required:
        options = tuple(world.parameter_options.get(name, ())) or tuple(
            world.parameter_options.get(f"{capability.capability}:{name}", ())
        )
        if not options:
            missing.append(name)
            continue
        valid = tuple(
            choice
            for choice in options
            if choice.complete and _object_choice_issue(choice, world) is None
        )
        if not valid:
            missing.append(name)
            continue
        domains.append((name, valid))
    if missing:
        raise CandidateError("No complete scoped options for: " + ", ".join(missing))
    combinations = itertools.islice(
        itertools.product(*(options for _, options in domains)), limit
    )
    results = []
    for combination in combinations:
        values = {name: choice.value for (name, _), choice in zip(domains, combination)}
        provenance = {
            name: (choice,) for (name, _), choice in zip(domains, combination)
        }
        results.append((values, provenance))
    return tuple(results)


def validate_native_candidate(
    candidate: RuleCandidateRequest,
    validator: NativeValidator | NativeValidatorCallback,
    *,
    package: RulePackage,
) -> ValidatedCandidate:
    """Permit dispatch only when native evidence matches the entire identity."""

    if candidate.rule_package_fingerprint != package.fingerprint:
        return ValidatedCandidate(
            candidate,
            None,
            False,
            None,
            ("rule package changed after candidate construction",),
        )
    if candidate.world_identity is None or candidate.native_game_date is None:
        return ValidatedCandidate(
            candidate,
            None,
            False,
            None,
            ("native world identity or native game date is unavailable",),
        )
    raw_evidence = (
        validator(candidate) if callable(validator) else validator.validate(candidate)
    )
    evidence = (
        NativeCandidateEvidence(**dict(raw_evidence))
        if isinstance(raw_evidence, Mapping)
        else raw_evidence
    )
    if not isinstance(evidence, NativeCandidateEvidence):
        raise TypeError(
            "Native validator must return NativeCandidateEvidence or a mapping"
        )
    errors: list[str] = []
    expected = {
        "session_id": candidate.session_id,
        "country_id": candidate.country_id,
        "snapshot_sha256": candidate.snapshot_sha256,
        "world_identity": candidate.world_identity,
        "native_game_date": candidate.native_game_date,
        "rule_package_fingerprint": candidate.rule_package_fingerprint,
        "candidate_id": candidate.candidate_id,
    }
    for field_name, expected_value in expected.items():
        actual = getattr(evidence, field_name, None)
        if actual != expected_value:
            errors.append(
                f"native validation {field_name} mismatch: {actual!r} != {expected_value!r}"
            )
    if evidence.status != "native_valid" and evidence.native_is_valid is not False:
        errors.append("native validation did not return a terminal legality result")
    if evidence.native_is_valid is not True:
        errors.append("native IsValid did not return true")
    eligible = not errors and evidence.native_is_valid is True
    return ValidatedCandidate(
        candidate=candidate,
        native_is_valid=evidence.native_is_valid,
        dispatch_eligible=eligible,
        evidence=evidence,
        errors=tuple(errors),
    )


class NativeConstraintValidator:
    """Bridge the existing revision-gated runtime constraint probe to rules.

    The caller supplies the recovered command name and a factory for typed
    native bindings.  No offset, pointer or guessed binding is manufactured
    here.  The client call rechecks catalog, SDK, instance, world and date.
    """

    def __init__(
        self,
        client: Any,
        catalog: Any,
        *,
        command_name: str,
        bindings_factory: Any,
        request_prefix: str = "rules",
    ) -> None:
        self.client = client
        self.catalog = catalog
        self.command_name = command_name
        self.bindings_factory = bindings_factory
        self.request_prefix = request_prefix

    def validate(self, candidate: RuleCandidateRequest) -> NativeCandidateEvidence:
        if candidate.world_identity is None or candidate.native_game_date is None:
            raise NativeValidationUnavailable(
                "Native validation requires exact world identity and game date"
            )
        bindings = tuple(self.bindings_factory(candidate))
        if not bindings:
            raise NativeValidationUnavailable("No typed native bindings were supplied")
        request_id = f"{self.request_prefix}-{candidate.candidate_id[:48]}"
        result = self.client.validate_constraint_candidate(
            request_id=request_id,
            command_name=self.command_name,
            catalog=self.catalog,
            expected_world=candidate.world_identity,
            expected_date=candidate.native_game_date,
            candidate_identity=candidate.candidate_id,
            bindings=bindings,
            country_id=candidate.country_id,
        )
        return NativeCandidateEvidence(
            session_id=candidate.session_id,
            country_id=candidate.country_id,
            snapshot_sha256=candidate.snapshot_sha256,
            world_identity=candidate.world_identity,
            native_game_date=candidate.native_game_date,
            rule_package_fingerprint=candidate.rule_package_fingerprint,
            candidate_id=candidate.candidate_id,
            native_is_valid=result.native_is_valid,
            status=result.status,
            detail=result.native_reason or result.reason,
            validator_identity=(
                f"native-runtime:{getattr(result, 'build_id', 'unknown')}"
            ),
            sdk_fingerprint=getattr(self.catalog, "sdk_fingerprint", None),
        )
