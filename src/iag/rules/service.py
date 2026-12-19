"""Public rule knowledge service for agents and the platform composition root."""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from functools import cached_property, lru_cache, partial
from pathlib import Path
from typing import Any, Self

from .candidates import (
    CandidateError,
    CandidateResolution,
    CapabilityCatalog,
    ConditionEvidence,
    NativeValidator,
    NativeValidatorCallback,
    RuleCandidateRequest,
    ScopedWorldView,
    ValidatedCandidate,
    _digest,
    resolve_parameters,
    validate_native_candidate,
)
from .constraints import Evaluator, ObjectRef, Scope, Truth, conjunction
from .load_order import (
    LoadOrderError,
    LoadPlan,
    PlaysetOrder,
    build_load_plan,
    plan_from_config,
)
from .parser import ScriptParser, make_parser
from .store import (
    ConditionView,
    DefinitionView,
    NodeMatch,
    RuleIndex,
    RulePackage,
    SearchHit,
    condition_sections,
)


class RuleServiceError(RuntimeError):
    """The service cannot answer a query under its current evidence state."""


class RuleService:
    """Index configured content and answer exact and ranked rule queries."""

    def __init__(
        self,
        *,
        game_root: str | Path,
        enabled_mods: Sequence[str | Path | Mapping[str, Any]] = (),
        game_version: str = "unknown",
        order_source: str = "configured",
        user_data_dir: str | Path | None = None,
        dlc_load_path: str | Path | None = None,
        read_launcher_order: bool = True,
        playset: PlaysetOrder | None = None,
        parser: ScriptParser | Path | str | None = None,
        database_path: str | Path | None = None,
        cache_directory: str | Path | None = None,
        game_executable: str | Path | None = None,
        prebuilt_directory: str | Path | None = None,
        parser_workers: int = 3,
        progress=None,
        capability_registry: Any = None,
        native_validators: Mapping[str, NativeValidator | NativeValidatorCallback]
        | None = None,
    ) -> None:
        if progress:
            progress("scanning", None, None, None)
        selected_parser = make_parser(parser)
        owns_parser = selected_parser is not parser
        try:
            load_plan = build_load_plan(
                game_root,
                selected_parser,
                enabled_mods=enabled_mods,
                game_version=game_version,
                order_source=order_source,
                user_data_dir=user_data_dir,
                dlc_load_path=dlc_load_path,
                read_launcher_order=read_launcher_order,
                playset=playset,
            )
            self._load_plan = load_plan
            self._index = RuleIndex(
                load_plan=load_plan,
                parser=selected_parser,
                database_path=database_path, cache_directory=cache_directory, game_executable=game_executable,
                prebuilt_directory=prebuilt_directory, parser_workers=parser_workers, progress=progress,
            )
        finally:
            if owns_parser:
                selected_parser.close()
        self._capabilities = CapabilityCatalog(capability_registry)
        self._native_validators: dict[
            str, NativeValidator | NativeValidatorCallback
        ] = {}
        self._native_validator_sources: dict[str, str] = {}
        self._validator_lock = threading.RLock()
        for key, validator in (native_validators or {}).items():
            selected = self._capabilities.resolve(key)
            normalized = selected.capability if selected is not None else key
            self._native_validators[normalized] = validator
            self._native_validator_sources[normalized] = "config.native_validators"
        self._candidate_lock = threading.RLock()
        self._candidate_cache: OrderedDict[str, RuleCandidateRequest] = OrderedDict()

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> RuleService:
        """Build from platform config using an explicit launcher order."""

        section = config.get("rules", config)
        if not isinstance(section, Mapping):
            raise LoadOrderError("rules config must be a mapping")
        parser_value = section.get("parser") or section.get("parser_bridge")
        selected_parser = make_parser(parser_value)
        owns_parser = selected_parser is not parser_value
        try:
            load_plan = plan_from_config(config, selected_parser)
            index = RuleIndex(
                load_plan=load_plan,
                parser=selected_parser,
                database_path=section.get("database_path")
                or section.get("rules_database_path"),
            )
        finally:
            if owns_parser:
                selected_parser.close()
        service = cls.__new__(cls)
        service._load_plan = load_plan
        service._index = index
        service._capabilities = CapabilityCatalog(
            section.get("capability_registry") or config.get("capability_registry")
        )
        service._native_validators = {}
        service._native_validator_sources = {}
        service._validator_lock = threading.RLock()
        for key, validator in (section.get("native_validators") or {}).items():
            selected = service._capabilities.resolve(key)
            normalized = selected.capability if selected is not None else key
            service._native_validators[normalized] = validator
            service._native_validator_sources[normalized] = "config.native_validators"
        service._candidate_lock = threading.RLock()
        service._candidate_cache = OrderedDict()
        return service

    @property
    def index_cache(self) -> dict:
        return {"key": self._index.cache_key, "hit": self._index.cache_hit}

    @property
    def index_source(self) -> str:
        return self._index.cache_source

    def close(self) -> None:
        self._index.close()
        with self._candidate_lock:
            self._candidate_cache.clear()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @property
    def package(self) -> RulePackage:
        return self._index.package

    @property
    def load_plan(self) -> LoadPlan:
        return self._load_plan

    def definition_facts(self, key, family, **binding):
        """Presentation facts from this service's existing immutable index."""
        return deepcopy(self._definition_facts(key, family, **binding))

    @cached_property
    def _definition_facts(self):
        from .semantic_facts import compile_definition_facts

        return lru_cache(maxsize=2048)(partial(compile_definition_facts, self._index))

    @cached_property
    def _construction_definitions(self):
        from iag.stellaris.execution.construction_search import classify_building

        @lru_cache(maxsize=2048)
        def classify(key, resources, package, version):
            return classify_building(self, key, resources, facts_for=self._definition_facts, recorded_binding={
                "rule_package_fingerprint": package, "game_version": version,
            })

        return classify

    def warm_construction_facts(self):
        """Share static operands across empires. Live prices and slots stay per request."""
        after = None
        for family in ("buildings", "pop_jobs"):
            while True:
                page = self._index.catalog(family=family, after=after, limit=100)
                for key in page["keys"]:
                    self._definition_facts(key, family, recorded_package=None, recorded_game_version=None)
                after = page["next"]
                if after is None:
                    break

    def construction_definition(self, key, resources, binding):
        """Shared definition-only evidence. Search must copy any rows it publishes."""
        binding = binding or {}
        return self._construction_definitions(key, resources, binding.get("rule_package_fingerprint"), binding.get("game_version"))

    def definition_nodes(self, key, family):
        """Effective parsed nodes for deterministic definition consumers."""
        definitions = self._index.lookup(key, family=family)
        if len(definitions) != 1:
            return ()
        return self._index.definition_nodes(definitions[0].definition_id)

    @cached_property
    def saved_construction(self):
        from .saved_construction import SavedConstruction

        return SavedConstruction(self._index)

    @cached_property
    def saved_department_actions(self):
        from .saved_department_actions import SavedDepartmentRules

        return SavedDepartmentRules(self._index)

    @cached_property
    def event_choices(self):
        from .event_choices import EventChoiceRules

        return EventChoiceRules(self._index)

    @cached_property
    def war_goal_keys(self):
        return tuple(sorted({node.key for _, node in self._index.effective_roots("war_goals")
                             if node.key and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", node.key)}))

    @cached_property
    def federation_law_keys(self):
        return tuple(sorted({node.key for _, node in self._index.effective_roots("federation_laws")
                             if node.key and re.fullmatch(r"[A-Za-z0-9_]{1,64}", node.key)}))

    @cached_property
    def untargeted_resolution_keys(self):
        """Only definitions that explicitly declare a targetless resolution."""
        return tuple(sorted({
            node.key for _, node in self._index.effective_roots("resolutions")
            if node.key and re.fullmatch(r"resolution_[A-Za-z0-9_]{1,53}", node.key)
            and node.scalar("target") == "no"
            and not (node.all("valid_target") or node.all("valid_ideology_target"))
        }))

    @cached_property
    def targeted_resolution_keys(self):
        """Definitions that explicitly declare one kind of target in effective rules."""
        choices = {"country": [], "ideology": []}
        for _, node in self._index.effective_roots("resolutions"):
            if not node.key or not re.fullmatch(r"resolution_[A-Za-z0-9_]{1,53}", node.key) or node.scalar("target") != "yes":
                continue
            # In 4.6.2 both kinds use valid_target. The top-level flag selects the union tag.
            flag = node.scalar("is_target_ideology")
            if node.all("is_target_ideology") and flag not in ("yes", "no"):
                continue
            generic = bool(node.all("valid_target"))
            explicit = bool(node.all("valid_ideology_target"))
            if generic and not explicit:
                choices["ideology" if flag == "yes" else "country"].append(node.key)
            elif explicit and not generic and flag != "no":
                choices["ideology"].append(node.key)
        return {kind: tuple(sorted(set(keys))) for kind, keys in choices.items()}

    @cached_property
    def ideology_advocate_rules(self):
        """Expose literal role flags from this effective rule order."""
        classes = {}
        for source, node in self._index.effective_roots("leader_classes"):
            allows = {"yes": True, "no": False}.get(node.scalar("can_be_ideology_advocate"))
            if allows is not None:
                classes[node.key] = {"allows": allows, "source": f"{source.relative_path}:{node.line}"}
        ruler = None
        for definition in self.lookup("ruler_can_be_ideology_advocate", family="game_rules"):
            nodes = self._index.definition_nodes(definition.definition_id)
            if len(nodes) == 1 and len(nodes[0].children or ()) == 1 and nodes[0].scalar("always") == "no":
                ruler = {"allows": False, "source": f"{definition.source.relative_path}:{definition.source.line}"}
        return {"game_version": self._load_plan.game_version, "classes": classes, "ruler": ruler}

    def catalog(self, *, family=None, prefix="", after=None, limit=16):
        return {"version": self.package.game_version, "load_plan": self.load_plan.fingerprint,
                **self._index.catalog(family=family, prefix=prefix, after=after, limit=limit)}

    def references(self, **filters):
        return {"version": self.package.game_version, **self._index.references(**filters)}

    def field(self, key, *, family=None, path=(), offset=0, limit=12):
        """Follow a single path. Numeric steps select a child by its position in the parent."""
        if not 1 <= limit <= 32 or offset < 0:
            raise ValueError("Use a nonnegative offset and a limit from 1 to 32")
        definitions = self.lookup(key, family=family)
        if not definitions:
            raise KeyError(f"No active definition for {key!r} in {family!r}")
        if len(definitions) > 1:
            raise ValueError(f"Choose a family for {key!r}: {sorted({d.family for d in definitions})}")
        definition, = definitions
        source = definition.source
        node, = self._index.definition_nodes(definition.definition_id)
        for step in path:
            children = node.children or ()
            if type(step) is int and 0 <= step < len(children):
                node = children[step]
                continue
            matches = node.all(step)
            if not matches:
                raise KeyError(f"No child {step!r} at line {node.line}")
            if len(matches) > 1:
                raise ValueError(f"Repeated field {step!r} at line {node.line}. Select its child index.")
            node, = matches

        def describe(item):
            entry = {"field": item.key, "operator": item.operator, "line": item.line}
            if item.children is not None:
                return {**entry, "count": len(item.children)}
            entry["value"] = item.value
            if isinstance(item.value, str) and item.value.startswith("@"):
                declarations = self._index.variable_declarations(source, item.value)
                if len(declarations) == 1:
                    file, token = declarations[0]
                    entry["declaration"] = {"value": token.value, "file": file.relative_path, "line": token.line}
            return entry

        result = {"version": self.package.game_version, "family": definition.family, "key": key,
                  "file": source.relative_path, "layer": source.layer_name, **describe(node)}
        if node.children is not None:
            end = offset + limit
            result["children"] = [{"index": i, **describe(item)}
                                  for i, item in enumerate(node.children[offset:end], offset)]
            result["next"] = end if end < len(node.children) else None
        return result

    def lookup(
        self,
        key: str,
        *,
        family: str | None = None,
        include_shadowed: bool = False,
    ) -> tuple[DefinitionView, ...]:
        return self._index.lookup(key, family=family, include_shadowed=include_shadowed)

    def search(
        self, text: str, *, family: str | None = None, limit: int = 20
    ) -> tuple[SearchHit, ...]:
        return self._index.search(text, family=family, limit=limit)

    def query_nodes(
        self,
        *,
        key: str | None = None,
        definition_key: str | None = None,
        family: str | None = None,
        value: str | None = None,
        operator: str | None = None,
        path_contains: str | None = None,
        limit: int = 100,
        include_shadowed: bool = False,
    ) -> tuple[NodeMatch, ...]:
        return self._index.query_nodes(
            key=key,
            definition_key=definition_key,
            family=family,
            value=value,
            operator=operator,
            path_contains=path_contains,
            limit=limit,
            include_shadowed=include_shadowed,
        )

    def conditions(
        self, key: str, *, family: str | None = None
    ) -> tuple[ConditionView, ...]:
        return self._index.conditions(key, family=family)

    def source(
        self,
        key: str,
        *,
        family: str | None = None,
        context_lines: int = 0,
    ) -> dict[str, Any]:
        return self._index.source_excerpt(
            key, family=family, context_lines=context_lines
        )

    def overrides(
        self, key: str | None = None, *, family: str | None = None
    ) -> tuple[dict[str, Any], ...]:
        return self._index.overrides(key, family=family)

    def register_native_validator(
        self,
        capability: str,
        validator: NativeValidator | NativeValidatorCallback,
        *,
        source: str,
    ) -> None:
        """Register an explicit read-only native validator for one capability."""

        if not capability or not source:
            raise ValueError(
                "Native validator registration requires capability and source"
            )
        if not (callable(validator) or hasattr(validator, "validate")):
            raise TypeError(
                "Native validator must be callable or expose validate(candidate)"
            )
        selected = self._capabilities.resolve(capability)
        key = selected.capability if selected is not None else capability
        with self._validator_lock:
            self._native_validators[key] = validator
            self._native_validator_sources[key] = source

    def native_validator(
        self, capability: str
    ) -> NativeValidator | NativeValidatorCallback | None:
        selected = self._capabilities.resolve(capability)
        key = selected.capability if selected is not None else capability
        with self._validator_lock:
            return self._native_validators.get(key)

    def native_validator_source(self, capability: str) -> str | None:
        selected = self._capabilities.resolve(capability)
        key = selected.capability if selected is not None else capability
        with self._validator_lock:
            return self._native_validator_sources.get(key)

    def _remember_candidates(self, candidates: Sequence[RuleCandidateRequest]) -> None:
        with self._candidate_lock:
            for candidate in candidates:
                self._candidate_cache[candidate.candidate_id] = candidate
                self._candidate_cache.move_to_end(candidate.candidate_id)
            while len(self._candidate_cache) > 128:
                self._candidate_cache.popitem(last=False)

    def candidate(self, candidate_id: str) -> RuleCandidateRequest | None:
        with self._candidate_lock:
            candidate = self._candidate_cache.get(candidate_id)
            if candidate is not None:
                self._candidate_cache.move_to_end(candidate_id)
            return candidate

    def _evaluate_rule(
        self, rule_key: str, *, family: str | None, world: ScopedWorldView
    ) -> ConditionEvidence:
        definitions = self._index.lookup(rule_key, family=family)
        if len(definitions) != 1:
            reason = (
                f"rule_key_not_unique:{rule_key}:{len(definitions)}"
                if definitions
                else f"rule_key_not_found:{rule_key}"
            )
            return ConditionEvidence(
                rule_key,
                family,
                None,
                Truth.UNKNOWN,
                (),
                (),
                (reason,),
                (),
            )
        definition = definitions[0]
        nodes = self._index.definition_nodes(definition.definition_id)
        sections = condition_sections(nodes[0]) if nodes else ()
        if definition.override_certainty == "identity_unresolved":
            return ConditionEvidence(
                rule_key,
                definition.family,
                definition,
                Truth.UNKNOWN,
                sections,
                (),
                ("rule_identity_unresolved",),
                (),
            )
        if not sections:
            return ConditionEvidence(
                rule_key,
                definition.family,
                definition,
                Truth.UNKNOWN,
                (),
                (),
                ("no_known_condition_section",),
                (),
            )
        country = ObjectRef("Country", world.country_id)
        scope = Scope(country, root=country)
        evaluator = Evaluator(world.constraint_world)
        evaluations: list[dict[str, Any]] = []
        truths: list[Truth] = []
        unknown: list[str] = []
        failures: list[str] = []
        for section in sections:
            result = evaluator.evaluate(section.nodes, scope)
            truths.append(result.truth)
            unknown.extend(result.unknown)
            failures.extend(result.failures)
            evaluations.append({"section": section.name, **result.as_dict()})
        return ConditionEvidence(
            rule_key=rule_key,
            family=definition.family,
            definition=definition,
            truth=conjunction(truths),
            sections=sections,
            evaluations=tuple(evaluations),
            unknown=tuple(dict.fromkeys(unknown)),
            failures=tuple(dict.fromkeys(failures)),
        )

    def resolve_candidates(
        self,
        capability: str,
        *,
        world: ScopedWorldView,
        parameters: Mapping[str, object] | None = None,
        rule_keys: tuple[str, ...] = (),
        limit: int = 8,
    ) -> CandidateResolution:
        """Resolve only current-session, source-backed capability parameters."""

        package = self.package
        if not world.is_current:
            return CandidateResolution(
                capability,
                False,
                (),
                (),
                ("world snapshot is stale",),
                world.session_id,
                world.country_id,
                False,
                package.fingerprint,
            )
        selected = self._capabilities.resolve(capability)
        if selected is None:
            return CandidateResolution(
                capability,
                False,
                (),
                (),
                ("capability is not registered",),
                world.session_id,
                world.country_id,
                True,
                package.fingerprint,
            )
        try:
            parameter_sets = resolve_parameters(
                selected, world, parameters=parameters, limit=limit
            )
        except CandidateError as error:
            return CandidateResolution(
                selected.capability,
                True,
                (),
                (),
                (str(error),),
                world.session_id,
                world.country_id,
                True,
                package.fingerprint,
            )

        condition_evidence = tuple(
            self._evaluate_rule(rule_key, family=None, world=world)
            for rule_key in rule_keys
        )
        if condition_evidence:
            condition_truth = conjunction(item.truth for item in condition_evidence)
            condition_unknown = tuple(
                dict.fromkeys(
                    reason for item in condition_evidence for reason in item.unknown
                )
            )
        else:
            condition_truth = Truth.UNKNOWN
            condition_unknown = ("rule_key_mapping_not_configured",)

        candidates: list[RuleCandidateRequest] = []
        rejected: list[dict[str, Any]] = []
        for values, provenance in parameter_sets:
            if condition_truth is Truth.FALSE:
                rejected.append(
                    {
                        "parameters": values,
                        "reason": "script conditions are known false",
                        "conditions": [item.as_dict() for item in condition_evidence],
                    }
                )
                continue
            if selected.spec is not None:
                try:
                    selected.spec.validate_target(values)
                except (TypeError, ValueError) as error:
                    rejected.append(
                        {
                            "parameters": values,
                            "reason": f"semantic target validation failed: {error}",
                        }
                    )
                    continue
            uncertainties = list(condition_unknown)
            if not world.errors:
                pass
            else:
                uncertainties.extend(f"observation:{item}" for item in world.errors)
            if world.world_identity is None:
                uncertainties.append("native_world_identity_unavailable")
            if world.native_game_date is None:
                uncertainties.append("native_game_date_unavailable")
            source_rules = tuple(
                item.definition
                for item in condition_evidence
                if item.definition is not None
            )
            payload = {
                "schema_version": "iag.rules.candidate.v1",
                "capability": selected.capability,
                "action_type": selected.action_type,
                "action_version": selected.action_version,
                "parameters": values,
                "session_id": world.session_id,
                "country_id": world.country_id,
                "snapshot_sha256": world.snapshot_sha256,
                "observation_revision": world.revision,
                "timeline": world.timeline,
                "game_date": world.game_date,
                "world_identity": world.world_identity,
                "native_game_date": world.native_game_date,
                "rule_package_fingerprint": package.fingerprint,
                "ast_fingerprint": package.ast_fingerprint,
                "condition_truth": condition_truth.value,
                "conditions": [item.as_dict() for item in condition_evidence],
                "source_rules": [item.as_dict() for item in source_rules],
                "uncertainties": uncertainties,
            }
            candidates.append(
                RuleCandidateRequest(
                    schema_version="iag.rules.candidate.v1",
                    candidate_id=_digest(payload),
                    capability=selected.capability,
                    action_type=selected.action_type,
                    action_version=selected.action_version,
                    parameters=values,
                    parameter_provenance=provenance,
                    session_id=world.session_id,
                    country_id=world.country_id,
                    snapshot_sha256=world.snapshot_sha256,
                    observation_revision=world.revision,
                    timeline=world.timeline,
                    game_date=world.game_date,
                    world_identity=world.world_identity,
                    native_game_date=world.native_game_date,
                    rule_package_fingerprint=package.fingerprint,
                    ast_fingerprint=package.ast_fingerprint,
                    condition_truth=condition_truth,
                    conditions=condition_evidence,
                    source_rules=source_rules,
                    uncertainties=tuple(dict.fromkeys(uncertainties)),
                )
            )
        unresolved: list[str] = []
        if condition_truth is Truth.UNKNOWN:
            unresolved.append(
                "script conditions are not proven; native validation remains required"
            )
        if not candidates and not rejected:
            unresolved.append("no complete parameter combination was resolved")
        resolution = CandidateResolution(
            capability=selected.capability,
            available=True,
            candidates=tuple(candidates[:limit]),
            rejected=tuple(rejected),
            unresolved=tuple(unresolved),
            world_session_id=world.session_id,
            world_country_id=world.country_id,
            world_current=True,
            package_fingerprint=package.fingerprint,
        )
        self._remember_candidates(resolution.candidates)
        return resolution

    def validate_candidate(
        self,
        candidate: RuleCandidateRequest,
        validator: NativeValidator | NativeValidatorCallback,
        *,
        world: ScopedWorldView | None = None,
    ) -> ValidatedCandidate:
        if world is not None:
            errors: list[str] = []
            if not world.is_current:
                errors.append("world snapshot changed before native validation")
            if world.session_id != candidate.session_id:
                errors.append("current session differs from candidate")
            if world.country_id != candidate.country_id:
                errors.append("current country differs from candidate")
            if world.snapshot_sha256 != candidate.snapshot_sha256:
                errors.append("current snapshot differs from candidate")
            if (
                world.revision is not None
                and candidate.observation_revision is not None
                and world.revision != candidate.observation_revision
            ):
                errors.append("current observation revision differs from candidate")
            if (
                world.timeline is not None
                and candidate.timeline is not None
                and world.timeline != candidate.timeline
            ):
                errors.append("current timeline differs from candidate")
            if errors:
                return ValidatedCandidate(
                    candidate=candidate,
                    native_is_valid=None,
                    dispatch_eligible=False,
                    evidence=None,
                    errors=tuple(errors),
                )
        return validate_native_candidate(candidate, validator, package=self.package)
