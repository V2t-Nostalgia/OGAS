"""SDK capabilities on the existing Broker -> client -> game-thread path.

The incremental coordinator uses this provider too. It owns no native queue,
does not load modules, and never calls Execute or retries uncertain Posts.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from incremental_recovered_commands import write_new
from phase2_operations import (
    CaptureWindow,
    PhaseTwoOperator,
    UncertainEffect,
    correlate_captured_submission,
    evidence_levels,
)
from phase2_state import (
    ReadOnlyWorld, SCALAR_EFFECTS, OBJECT_COUNTRY_QUERY_TYPES, REFERENCE_ROLE_QUERY_TYPES,
)
from sdk_recovery.emit_ogas import (
    catalog_fingerprint,
    field_layout,
    population_layout_complete,
    recovered_command_name,
)

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    NativeCapability,
    NativeCapabilityContext,
    NativeCapabilityStore,
    OBJECT_COUNTRY_TYPES,
    actor_binding_supports,
    actor_transport_supports,
    derived_actor_field,
    canonical,
    candidate_identity,
    generated_capability,
)
from iag.stellaris.execution.native_runtime import (
    LEGACY_OBJECT_COUNTRY_TYPES,
    NativeCommandValidation,
    NativeProbeBinding,
    NativeRuntimeOutcome,
    NativeRuntimeParameter,
    NativeRuntimePrePostRejection,
    NativeRuntimeResponse,
    NativeRuntimeTool,
)
from iag.stellaris.state.fleet_profiles import resolve_created_fleet_template


def capability_context(context, sdk):
    if catalog_fingerprint(sdk) != context["sdk_fingerprint"]:
        raise ValueError("SDK fingerprint differs from the authorized session")
    return NativeCapabilityContext(
        build_id=sdk["build_id"],
        sdk_fingerprint=context["sdk_fingerprint"],
        process_id=context["pid"],
        process_start_ticks=str(context["start_ticks"]),
        world_identity=context["world_identity"],
        instance_id=context["instance_id"],
        country_id=context["country_id"],
    )


def owns_frozen_fixture(operator, state):
    if not state.get("paused"):
        return False
    if state.get("pause_owned") is True:
        return True
    checker = getattr(operator, "owns_frozen_fixture", None)
    return callable(checker) and checker(state) is True


def has_effect_query(candidate):
    return candidate.scope in {
        "market_trade",
        "system_restriction",
        "empty_owned_fleet_template",
    } or candidate.command_name in {
        *SCALAR_EFFECTS,
        "toggle_ai_needs_stations_command",
        "set_colony_type_command",
        "country_activate_tradition_command",
        "country_activate_ascension_perk_command",
    }


def generic_state_witness(world, candidate):
    try:
        return world.command_state_witness(candidate)
    except (AttributeError, ValueError, KeyError, OSError) as error:
        return {"effect_attributed":False, "status":"unavailable", "reason":str(error)[:240]}


def generic_state_delta(before, after):
    old = {(r["native_type"],r["reference"]):r for r in before.get("objects",())}
    new = {(r["native_type"],r["reference"]):r for r in after.get("objects",())}
    return {"schema":"ogas.unattributed_command_delta.v1", "effect_attributed":False,
        "before":before, "after":after,
        "changed_objects":[{"native_type":key[0], "reference":key[1]} for key in sorted(old.keys() | new.keys())
                           if old.get(key) != new.get(key)]}


def reference_query_gaps(candidate):
    """Separate native evidence from an implemented invocation-check path."""
    if candidate.construction_source == "native_domain":
        return ()
    supported = OBJECT_COUNTRY_QUERY_TYPES | REFERENCE_ROLE_QUERY_TYPES | {
        "CCountry", "CGalacticObject", "CColony", "CFleetTemplate"
    }
    return tuple(sorted({
        binding.reference_type
        for binding in candidate.bindings
        if binding.storage_kind in {"ref", "reference_array"}
        and binding.reference_type not in supported
    }))


def ownership_and_snapshot(world, candidate):
    """Prove every ref, plus ownership where IsValid alone is insufficient."""
    country = candidate.actor_country_id
    world.refresh()
    fields = {b.field: b for b in candidate.bindings}
    if any(b.reference_type in REFERENCE_ROLE_QUERY_TYPES or b.storage_kind == 'definition_pointer'
           for b in candidate.bindings):
        world.check_reference_parameters(candidate.class_name, candidate.bindings)
    for binding in candidate.bindings:
        if binding.storage_kind not in {"ref", "reference_array"}:
            continue
        refs = binding.reference_ids if binding.storage_kind == "reference_array" else (binding.value,)
        for reference in refs:
            world.object(binding.reference_type, reference)
            if binding.reference_type == "CFleetTemplate":
                if reference not in world.fleet_templates(country):
                    raise ValueError("Fleet template not owned by actor")
                state = world.fleet_template_state(reference)
                if state["design_entries"] or state["marked_for_removal"]:
                    raise ValueError(
                        "Only live empty owned fleet templates have verified scope"
                    )
            elif binding.reference_type == "CColony":
                if reference not in world.country_colonies(country):
                    raise ValueError("Colony not owned by actor")
            elif binding.reference_type == "CFleet":
                if world.fleet_controller(reference) != country:
                    raise ValueError("Fleet not controlled by actor")
            elif binding.reference_type in OBJECT_COUNTRY_QUERY_TYPES:
                if world.object_country(binding.reference_type,reference) != country:
                    raise ValueError("Object not controlled/owned by actor")
            elif binding.reference_type in REFERENCE_ROLE_QUERY_TYPES:
                world.reference_role(binding.reference_type, reference, country)
            elif binding.reference_type not in {"CCountry", "CGalacticObject"}:
                raise ValueError(
                    "Ownership relation not recovered for " + binding.reference_type
                )
    if candidate.scope == "market_trade":
        resource = fields["trade_data.resource"].text_value
        if resource not in world.definitions("CStrategicResource"):
            raise ValueError("Resource definition is stale")
        currency = world.market_currency()
        if resource == currency:
            raise ValueError("Market resource equals currency")
        return {
            "kind": "market_trade",
            "currency": currency,
            "resource": resource,
            "resources": world.resources(country),
        }
    if candidate.scope == "system_restriction":
        return {
            "kind": "system_restriction",
            "refs": list(world.restricted_systems(country)),
        }
    if candidate.scope == "empty_owned_fleet_template":
        ids = world.fleet_templates(country)
        if len(ids) > 128:
            raise ValueError("Template effect query exceeds bounded snapshot budget")
        return {
            "kind": "empty_owned_fleet_template",
            "refs": list(ids),
            "fleet_templates": [world.fleet_template_state(i) for i in ids],
        }
    if candidate.command_name == "toggle_ai_needs_stations_command":
        return {
            "kind": "boolean_toggle",
            "value": world.country_ai_needs_stations(country),
        }
    if candidate.command_name in SCALAR_EFFECTS:
        return world.scalar_effect(candidate)
    if candidate.command_name == "set_colony_type_command":
        state = world.colony_designation(fields["colony"].value)
        if fields["designation"].text_value != state["effective"]:
            raise ValueError(
                "Arbitrary designation still needs its business-rule provider; IsValid is insufficient"
            )
        return {"kind": "designation", **state}
    if candidate.command_name in {
        "country_activate_tradition_command",
        "country_activate_ascension_perk_command",
    }:
        perks = candidate.command_name == "country_activate_ascension_perk_command"
        return {
            "kind": "definition_membership",
            "keys": list(world.country_traditions(country, ascension_perks=perks)),
        }
    return {"kind": "no_effect_query", "reason": "postcondition_query_not_recovered"}


def effect_matches(candidate, before, after):
    if before["kind"] != after["kind"]:
        return False
    kind = before["kind"]
    bindings = {b.field: b for b in candidate.bindings}
    if kind == "market_trade":
        resource, currency = before["resource"], before["currency"]
        if after["currency"] != currency or after["resource"] != resource:
            return False
        direction = 1 if candidate.command_name == "market_buy_resource_command" else -1
        return (
            after["resources"][resource] - before["resources"][resource]
        ) * direction > 0 and (
            after["resources"][currency] - before["resources"][currency]
        ) * direction < 0
    if kind == "system_restriction":
        target = bindings["system"].value
        desired = set(before["refs"])
        if bindings["setting"].value:
            desired.add(target)
        else:
            desired.discard(target)
        return set(after["refs"]) == desired and set(before["refs"]) != desired
    if kind == "empty_owned_fleet_template":
        if candidate.command_name == "destroy_fleet_template_command":
            return set(after["refs"]) == set(before["refs"]) - {
                bindings["template"].value
            } and (
                after["retired_state"].get("marked_for_removal") is True
                or after["retired_state"].get("reference_unresolved") is True
            )
        if not set(before["refs"]).issubset(after["refs"]):
            return False
        try:
            created = resolve_created_fleet_template(
                after, baseline_template_ids=before["refs"]
            )
        except ValueError:
            return False
        return (
            created["design_entries"] == 0
            and created["is_edited_by_human"]
            and not created["marked_for_removal"]
        )
    if kind == "boolean_toggle":
        return after["value"] is not before["value"]
    if kind == "scalar_bit":
        if (before["object_type"],before["object_ref"]) != (after["object_type"],after["object_ref"]):
            return False
        expected = not before["value"] if before["desired"] is None else before["desired"]
        return before["value"] != expected and after["value"] == expected
    if kind == "designation":
        key = bindings["designation"].text_value
        return (
            before.get("manual") != key
            and after.get("manual") == after.get("effective") == key
        )
    if kind == "definition_membership":
        definitions = [
            b.text_value
            for b in candidate.bindings
            if b.storage_kind == "definition_pointer"
        ]
        return (
            len(definitions) == 1
            and definitions[0] not in before["keys"]
            and set(after["keys"]) == set(before["keys"]) | {definitions[0]}
        )
    return None


def effect_already_satisfied(candidate, baseline):
    """Skip purposeless research Posts without weakening callable contracts."""
    fields = {binding.field: binding for binding in candidate.bindings}
    if baseline["kind"] == "scalar_bit":
        return baseline["desired"] is not None and baseline["value"] == baseline["desired"]
    if baseline["kind"] == "system_restriction":
        return (fields["system"].value in baseline["refs"]) == bool(
            fields["setting"].value
        )
    if baseline["kind"] == "designation":
        return baseline.get("manual") == fields["designation"].text_value
    if baseline["kind"] == "definition_membership":
        definitions = [
            b.text_value
            for b in candidate.bindings
            if b.storage_kind == "definition_pointer"
        ]
        return len(definitions) == 1 and definitions[0] in baseline["keys"]
    return False


class PhaseTwoCapabilityProvider:
    """Production Broker adapter using the already loaded generic Builder lane."""

    def __init__(
        self,
        client,
        context,
        sdk,
        store,
        output,
        *,
        world=None,
        operator_factory=PhaseTwoOperator,
    ):
        if store.context != capability_context(context, sdk):
            raise ValueError("Capability store belongs to another session")
        self.client, self.context, self.sdk, self.store = (
            client,
            dict(context),
            sdk,
            store,
        )
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.world = world if world is not None else ReadOnlyWorld(context, sdk)
        self.operator_factory = operator_factory
        self._operator = None
        self.native_suspended = False
        self.activation_gaps = {}
        self.native_domain_provider = None
        self._actor_binding = None
        self._actor_transport = None
        self._probe_revision = None

    def attach_native_domain(self, provider):
        if (provider.store is not self.store or provider.client is not self.client):
            raise ValueError("Native Providers must share the existing store and client")
        self.native_domain_provider = provider

    def manifest(self, compiled):
        # A type/operation contract is generic. Current ownership, technology
        # and parameters are evaluated at invocation, not at registration.
        manifest = self.store.manifest(compiled)
        unavailable = {
            candidate.tool.action_type
            for _, candidate in self.store.contracts()
            if reference_query_gaps(candidate) or self.constraint_codec_gap(candidate)
        }
        return manifest.model_copy(update={"tools": tuple(
            tool.model_copy(update={"execution_available": False})
            if tool.action_type in unavailable else tool
            for tool in manifest.tools
        )})

    def can_submit(self, candidate):
        return self.submission_gap(candidate) is None

    def submission_gap(self, candidate):
        incident = self.store.execution_quarantines().get(self.store.contract_identity(candidate))
        if incident:
            return "Native execution incident quarantines this operation contract: " + incident["reason"]
        gaps = reference_query_gaps(candidate)
        if gaps:
            return "Invocation reference query not recovered for " + ", ".join(gaps)
        gap = self.constraint_codec_gap(candidate)
        if gap:
            return gap
        if (not self.can_submit_actor(candidate.actor_country_id) or
                derived_actor_field(candidate.actor_field) and
                not actor_transport_supports(candidate, self.actor_transport())):
            return "Mapped Runtime requires normal reload for generic actor binding"
        return None

    def constraint_codec_gap(self, candidate):
        if (candidate.construction_source == "native_domain" or not any(
                b["command_class"] == candidate.class_name
                for b in self.sdk.get("scoped_id_bindings", []))):
            return None
        if self._probe_revision is None:
            catalog = self.client.describe_recovered_commands(request_id="capability-codec-" + uuid.uuid4().hex)
            if (catalog.process_id != self.context["pid"] or catalog.instance_id != self.context["instance_id"]
                    or catalog.sdk_fingerprint != self.context["sdk_fingerprint"]):
                raise ValueError("Loaded constraint codec identity differs from the authorized session")
            self._probe_revision = catalog.probe_revision
        return None if self._probe_revision >= 11 else "Mapped Runtime lacks guarded scoped-ID member validation"

    def actor_binding(self):
        if self._actor_binding is None:
            transport = self.actor_transport()
            self._actor_binding = transport.actor_binding if transport else "session_controller"
        return self._actor_binding

    def actor_transport(self):
        if self._actor_binding is None and self._actor_transport is None:
            self._actor_transport = self.client.describe_tools().recovered_capabilities
            if self._actor_transport is None:
                self._actor_binding = "session_controller"
        return self._actor_transport

    def actor_types(self):
        transport = self.actor_transport()
        return transport.object_country_types if transport else ()

    def can_submit_actor(self, country_id):
        if type(country_id) is not int or not 0 <= country_id < 0xFFFFFFFF:
            return False
        # This is immutable loaded-binary metadata. Rebuilding the entire
        # capability manifest for every Country repeatedly reparses the ledger.
        if actor_binding_supports("country",self.actor_binding()):
            return True
        # The already mapped revision predates generic actor authorization.
        # This is a binary activation restriction, never negative type evidence.
        return country_id == self.context["country_id"]

    def submission_actor_domain(self):
        """Invocation domain of the mapped transport, not capability identity."""
        return tuple(
            country
            for country in self.world.references("CCountry", limit=64)
            if self.can_submit_actor(country)
        )

    @contextmanager
    def using_operator(self, operator):
        if self._operator is not None:
            raise ValueError("Nested capability operator")
        self._operator = operator
        try:
            yield self
        finally:
            self._operator = None

    def _response(self, request_id, candidate, outcome, detail):
        return NativeRuntimeResponse(
            request_id=request_id,
            action=candidate.tool.action_type,
            outcome=outcome,
            build_id=candidate.context.build_id,
            country_id=candidate.actor_country_id,
            target_echo=canonical(candidate.target),
            detail=str(detail)[:240],
        )

    def prepare(self, *, action_type, country_id, target, operator=None):
        """Bind caller inputs to a recovered contract and validate the NEW tuple.

        This cannot reuse an old native_valid for different parameters. The
        actor is rebound; proven constructor constants stay SDK-checked.
        """
        if self.native_suspended:
            raise ValueError("Native operations isolated")
        if type(country_id) is not int or not 0 <= country_id < 0xFFFFFFFF:
            raise ValueError("Invalid actor reference")
        templates = [
            c for _, c in self.store.contracts() if c.tool.action_type == action_type
        ]
        if not templates:
            raise ValueError("No recovered contract with native evidence")
        template = templates[0]
        if self.store.contract_identity(template) in self.store.execution_quarantines():
            raise ValueError("Native execution incident quarantines this operation contract")
        gaps = reference_query_gaps(template)
        if gaps:
            raise ValueError("Invocation reference query not recovered for " + ", ".join(gaps))
        gap = self.constraint_codec_gap(template)
        if gap:
            raise ValueError(gap)
        if derived_actor_field(template.actor_field) and not actor_transport_supports(template,self.actor_transport()):
            raise ValueError("Loaded Runtime cannot submit this actor binding")
        if template.construction_source == "native_domain":
            if self.native_domain_provider is None:
                raise ValueError("Native domain Provider is not loaded")
            return self.native_domain_provider.prepare(
                action_type=action_type, country_id=country_id, target=target)
        if set(target) != {p.name for p in template.tool.parameters}:
            raise ValueError("Incomplete or extra semantic parameters")
        changes = {}
        for parameter in template.tool.parameters:
            parameter.encode(target[parameter.name])
            field = template.parameter_fields[parameter.name]
            binding = next(b for b in template.bindings if b.field == field)
            value = target[parameter.name]
            if binding.storage_kind == "definition_pointer":
                update = {"text_value": value, "value": 0}
            elif binding.storage_kind in {"string", "native_text_value"}:
                update = {"text_value": value, "value": 0}
            elif binding.storage_kind == "reference_array":
                update = {"reference_ids": tuple(value), "value": 0}
            else:
                update = {
                    "value": int(value) & 0xFFFFFFFF
                    if binding.storage_kind == "i32"
                    else int(value)
                }
            changes[field] = binding.model_copy(update=update)
        bindings = tuple(
            b.model_copy(update={"value": country_id})
            if b.field == template.actor_field
            else changes.get(b.field, b)
            for b in template.bindings
        )
        candidate = generated_capability(
            self.store.context,
            template.command_name,
            template.class_name,
            bindings,
            template.actor_field,
            actor_country_id=country_id,
        )
        self.store.generated(candidate)
        current = self.store.get(candidate.candidate_id)
        if current.phase in {
            CapabilityPhase.EXECUTION_PENDING,
            CapabilityPhase.ACCEPTED_UNVERIFIED,
            CapabilityPhase.INDETERMINATE,
        }:
            raise ValueError(
                "Unresolved side effect cannot be cleared by preparing another request"
            )
        directory = self.output / ("prepare-" + uuid.uuid4().hex)
        op = operator or self._operator
        owns = op is None
        native_started, native_completed = False, False
        try:
            if owns:
                op = self.operator_factory(
                    self.client, self.context, self.sdk, directory
                )
            else:
                directory.mkdir(mode=0o700, exist_ok=False)
            state = op.status()
            if not state["paused"]:
                if not op.pause():
                    raise ValueError("No owned pause for native candidate preparation")
            elif not owns_frozen_fixture(op, state):
                raise ValueError("User pause is not owned by research")
            state = op.status()
            ownership_and_snapshot(self.world, candidate)
            native_request_id = "capability-prepare-" + uuid.uuid4().hex
            write_new(
                directory / "native-started.json",
                {
                    "request_id": native_request_id,
                    "command": candidate.command_name,
                    "candidate_id": candidate.candidate_id,
                    "world_identity": state["world_identity"],
                    "game_date": state["game_date"],
                    "actor_country_id": country_id,
                    "bindings": [b.model_dump(mode="json") for b in candidate.bindings],
                    "submitted": False,
                },
            )
            native_started = True
            result = self.client.validate_constraint_candidate(
                request_id=native_request_id,
                command_name=candidate.command_name,
                catalog=op.catalog,
                expected_world=candidate.context.world_identity,
                expected_date=state["game_date"],
                candidate_identity=candidate.candidate_id,
                bindings=candidate.bindings,
                country_id=country_id,
            )
            write_new(
                directory / "native-validation.json", result.model_dump(mode="json")
            )
            write_new(
                directory / "native-completed.json",
                {
                    "request_id": native_request_id,
                    "result": result.model_dump(mode="json"),
                },
            )
            native_completed = True
            if result.status == "call_exception":
                self.native_suspended = True
                raise UncertainEffect("Native exception during parameter preparation")
            if result.native_is_valid is not True:
                self.store.mark_gap(
                    candidate.candidate_id,
                    "Current native rules rejected new parameters: " + result.reason,
                )
                raise ValueError(
                    "New parameters rejected by current native rules: " + result.reason
                )
            self.store.validated(candidate, result)
            return self.store.get(candidate.candidate_id)
        except Exception as error:
            if native_started and not native_completed:
                self.native_suspended = True
                write_new(
                    directory / "native-uncertain.json",
                    {
                        "request_id": native_request_id,
                        "error": type(error).__name__,
                        "detail": str(error),
                        "submitted": False,
                        "replay_permitted": False,
                    },
                )
            raise
        finally:
            if owns and op is not None:
                try:
                    if not self.native_suspended:
                        op.resume()
                finally:
                    op.close()

    def execute(self, *, request_id, action_type, country_id, target, candidate_id):
        try:
            candidate = self.store.get(candidate_id)
        except KeyError:
            try:
                candidate = self.prepare(
                    action_type=action_type, country_id=country_id, target=target
                )
            except (ValueError, OSError) as error:
                return NativeRuntimeResponse(
                    request_id=request_id,
                    action=action_type,
                    outcome=NativeRuntimeOutcome.REJECTED,
                    build_id=self.store.context.build_id,
                    country_id=country_id,
                    target_echo=canonical(dict(target)),
                    detail=str(error)[:240],
                )
        if candidate.tool.action_type != action_type:
            raise ValueError("Action differs from candidate contract")
        try:
            recorded = self.store.recorded_response(request_id, candidate, country_id, target)
        except ValueError as error:
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED, str(error))
        if recorded is not None:
            return recorded
        if self.native_suspended:
            return self._response(
                request_id,
                candidate,
                NativeRuntimeOutcome.REJECTED,
                "Native operations isolated after exception",
            )
        if candidate.construction_source == "native_domain":
            if self.native_domain_provider is None:
                return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED,
                                      "Native domain Provider is not loaded")
            return self.native_domain_provider.execute(
                request_id=request_id, action_type=action_type, country_id=country_id,
                target=target, candidate_id=candidate.candidate_id)
        if not self.can_submit(candidate):
            self.activation_gaps[candidate.command_name] = self.submission_gap(candidate)
            return self._response(
                request_id,
                candidate,
                NativeRuntimeOutcome.REJECTED,
                self.activation_gaps[candidate.command_name],
            )
        # Reserve before any possible Post; an existing result never posts again.
        try:
            cached = self.store.reserve(request_id, candidate, country_id, target)
        except ValueError as error:
            return self._response(
                request_id, candidate, NativeRuntimeOutcome.REJECTED, str(error)
            )
        if cached is not None:
            return cached
        op = self._operator
        owned_operator = False
        post_started = False
        directory = self.output / ("request-" + uuid.uuid4().hex)
        try:
            if op is None:
                op = self.operator_factory(
                    self.client, self.context, self.sdk, directory
                )
                owned_operator = True
            else:
                directory.mkdir(mode=0o700, exist_ok=False)
            status = op.status()
            if not status["paused"]:
                if not op.pause():
                    raise ValueError("Unable to acquire a research-owned pause")
            elif not owns_frozen_fixture(op, status):
                raise ValueError("User pause is not controlled by this operator")
            before = op.status()
            baseline = ownership_and_snapshot(self.world, candidate)
            write_new(directory / "before-state.json", baseline)
            generic_before = generic_state_witness(self.world, candidate)
            write_new(directory / "generic-before-state.json", generic_before)
            native_id = "cap-" + hashlib.sha256(request_id.encode()).hexdigest()
            write_new(
                directory / "binding.json",
                {
                    "broker_request_id": request_id,
                    "native_post_request_id": native_id,
                    "candidate_id": candidate.candidate_id,
                    "application_candidate_id": candidate_id,
                    "actor_country_id": candidate.actor_country_id,
                    "context": candidate.context.model_dump(mode="json"),
                    "target": target,
                    "native_request_journal": str(op.output / "requests" / native_id),
                },
            )
            result = self.client.validate_constraint_candidate(
                request_id=native_id + "-valid",
                command_name=candidate.command_name,
                catalog=op.catalog,
                expected_world=candidate.context.world_identity,
                expected_date=before["game_date"],
                candidate_identity=candidate.candidate_id,
                bindings=candidate.bindings,
                country_id=country_id,
            )
            write_new(
                directory / "immediate-validation.json", result.model_dump(mode="json")
            )
            if result.status == "call_exception":
                self.native_suspended = True
                raise UncertainEffect(
                    "Native exception during pre-submission validation"
                )
            if result.native_is_valid is not True:
                return self.store.reject_before_post(
                    request_id,
                    candidate,
                    "Current native rules rejected candidate",
                    {"native_validation": result.model_dump(mode="json")},
                )
            self.store.validated(candidate, result, request_id=request_id)
            # All objects and scope are checked again after the native query.
            if ownership_and_snapshot(self.world, candidate) != baseline:
                raise ValueError("Relevant state changed during validation")
            review = {
                "kind": "source_effect_review",
                "command_name": candidate.command_name,
                "build_id": candidate.context.build_id,
                "sdk_fingerprint": candidate.context.sdk_fingerprint,
                "actor_field": candidate.actor_field,
                "postcondition_contract": "state_delta",
                "native_evidence": {
                    "validation": result.model_dump(mode="json"),
                    "source": "generated SDK and current native objects",
                },
                "parameter_sources": [
                    b.model_dump(mode="json") for b in candidate.bindings
                ],
                "postcondition_query": baseline["kind"],
                "scope": candidate.scope,
                "generated_automatically": True,
            }
            path = directory / "construction-contract.json"
            write_new(path, review)

            def query(previous, current):
                previous["actor_country_id"] = current["actor_country_id"] = (
                    candidate.actor_country_id
                )
                if not has_effect_query(candidate):
                    return None
                observed = ownership_and_snapshot_after(self.world, candidate)
                previous["effect_state"], current["effect_state"] = baseline, observed
                if previous["game_date"] != current["game_date"]:
                    return None
                return effect_matches(candidate, baseline, observed)

            post_started = True
            receipt = op.submit_typed(
                candidate.command_name,
                candidate.candidate_id,
                candidate.bindings,
                candidate.actor_field,
                path,
                candidate.class_name,
                query,
                request_id=native_id,
                before_state=baseline,
                execution_country_id=candidate.actor_country_id,
            )
            receipt["unattributed_state_delta"] = generic_state_delta(
                generic_before, generic_state_witness(self.world, candidate))
            write_new(directory / "execution-receipt.json", receipt)
            if "approval" in receipt:
                return self.store.reject_before_post(
                    request_id,
                    candidate,
                    "Native construction permit rejected",
                    receipt,
                )
            response = receipt.get("response", {}).get("response", {})
            if (
                not (receipt.get("response", {}).get("payload") or {}).get(
                    "post_invoked"
                )
                and response.get("outcome") == "rejected"
            ):
                return self.store.reject_before_post(
                    request_id, candidate, "Native pre-Post gate rejected", receipt
                )
            return self.store.finish(request_id, candidate, receipt)
        except Exception as error:
            if not post_started:
                return self.store.reject_before_post(
                    request_id,
                    candidate,
                    str(error),
                    {"exception": type(error).__name__},
                )
            self.native_suspended = True
            if "executable" in self.context:
                from phase2_research import check_process
                from incremental_recovered_commands import SessionChanged

                try:
                    check_process(self.context)
                except SessionChanged as identity_error:
                    incident_path = directory / "native-session-lost.json"
                    write_new(incident_path, {"request_id":request_id, "candidate_id":candidate.candidate_id,
                        "context":candidate.context.model_dump(mode="json"), "post_completion_unknown":True,
                        "failure":str(error), "identity_failure":str(identity_error), "retry_permitted":False})
                    self.store.quarantine_execution(candidate, reason="Native session lost during Post; incident review required",
                        source=incident_path, sha256=hashlib.sha256(incident_path.read_bytes()).hexdigest())
            return self.store.finish(
                request_id,
                candidate,
                {
                    "submitted": False,
                    "uncertainty": str(error),
                    "request_artifacts": str(directory),
                },
            )
        finally:
            if owned_operator and op is not None:
                try:
                    if not self.native_suspended:
                        op.resume()
                finally:
                    op.close()

    def reconcile(self, operator, pending):
        """Read-only; keep original frozen effect evidence, never make a Post."""
        candidate = self.store.get(pending["candidate_id"])
        receipt = (
            (pending.get("result") or {})
            .get("evidence", {})
            .get("execution_receipt", {})
        )
        if not receipt.get("capture_window") or not receipt.get("response"):
            return None

        def query(before, after):
            if receipt.get("effect_query") is True:
                # Original frozen observation remains the evidence, not the
                # unrelated world's current resource/object totals.
                return True
            if before["game_date"] != after["game_date"]:
                return None
            baseline = before.get("effect_state")
            return (
                effect_matches(
                    candidate,
                    baseline,
                    ownership_and_snapshot_after(self.world, candidate),
                )
                if baseline
                else None
            )

        reconciled = operator.reconcile(receipt, query)
        if receipt.get("effect_query") is True:
            reconciled["after"] = receipt["after"]
            reconciled["effect_observation_source"] = "original_frozen_native_state"
        return self.store.finish(pending["request_id"], candidate, reconciled)


def advance_ready_capabilities(
    broker, provider, operator, *, limit=2, seconds=10, stopped=lambda: False
):
    """One bounded stage in the existing coordinator, before more discovery."""
    import time

    started = time.monotonic()
    results = []
    completed = {c.command_name for grade, c in provider.store.contracts()
                 if grade in {"execution_observed", "live_verified"}}
    for candidate in provider.store.candidates():
        if len(results) >= limit or time.monotonic() - started > seconds or stopped():
            break
        if (
            candidate.phase != CapabilityPhase.NATIVE_VALID
            or candidate.gap
            or candidate.command_name in completed
        ):
            continue
        if not provider.can_submit(candidate):
            provider.activation_gaps[candidate.command_name] = provider.submission_gap(candidate)
            continue
        try:
            baseline = ownership_and_snapshot(provider.world, candidate)
            if effect_already_satisfied(candidate, baseline):
                provider.store.mark_gap(
                    candidate.candidate_id,
                    "Current state already satisfies requested effect; no research Post needed",
                )
                continue
            result = dispatch_via_broker(broker, provider, operator, candidate)
            results.append(
                {
                    "candidate_id": candidate.candidate_id,
                    "command": candidate.command_name,
                    "result": result.model_dump(mode="json"),
                }
            )
            if provider.native_suspended:
                break
        except (ValueError, OSError) as error:
            provider.store.mark_gap(candidate.candidate_id, str(error))
    return results


def prepare_parameterless_contract(provider, operator, *, attempted, cooldown=600):
    """Exercise a generic no-argument tool with fresh ordinary actor inputs.

    Original capture candidates are never rewritten. This is the same public
    preparation path an Application calls, not another Command constructor.
    """
    import time

    completed = {c.command_name for grade, c in provider.store.contracts()
                 if grade in {"execution_observed", "live_verified"}}
    for _, prototype in provider.store.contracts():
        if (
            prototype.command_name in completed
            or prototype.tool.parameters
            or time.time() - attempted.get(prototype.command_name, 0) < cooldown
        ):
            continue
        attempted[prototype.command_name] = time.time()
        for actor in provider.submission_actor_domain()[:1]:
            try:
                return provider.prepare(
                    action_type=prototype.tool.action_type,
                    country_id=actor,
                    target={},
                    operator=operator,
                )
            except (ValueError, OSError):
                continue
        return None
    return None


def ownership_and_snapshot_after(world, candidate):
    # A retired template is intentionally no longer an owned live ref.
    if candidate.command_name == "destroy_fleet_template_command":
        world.refresh()
        identities = world.fleet_templates(candidate.actor_country_id)
        target = next(b.value for b in candidate.bindings if b.field == "template")
        try:
            retired = world.fleet_template_state(target)
        except ValueError as error:
            if str(error) not in {
                "Reference slot unavailable",
                "Reference generation changed",
            }:
                raise
            retired = {"reference_unresolved": True}
        return {
            "kind": "empty_owned_fleet_template",
            "refs": list(identities),
            "fleet_templates": [],
            "retired_state": retired,
        }
    return ownership_and_snapshot(world, candidate)


def register_candidate(store, sdk, row, result=None, *, world=None, actor_binding="command_parameter",
                       actor_types=LEGACY_OBJECT_COUNTRY_TYPES, persist=True):
    bindings = tuple(
        NativeProbeBinding.model_validate_json(canonical(b)) for b in row["bindings"]
    )
    metadata = [
        c
        for i, c in enumerate(sdk["commands"])
        if recovered_command_name(c, i) == row["command"]
    ]
    if len(metadata) != 1 or metadata[0]["class"] != row["class"]:
        raise ValueError("Candidate has no unique SDK metadata")
    meta = metadata[0]
    if not meta.get("lifecycle_probe_safe") or not population_layout_complete(
        meta, sdk["platform"]
    ):
        raise ValueError("Incomplete SDK construction/lifecycle evidence")
    fields = meta.get("population_fields", meta["fields"])
    if {b.field for b in bindings} != {f["name"] for f in fields} or len(
        bindings
    ) != len(fields):
        raise ValueError("Candidate is not the complete generated SDK layout")
    for binding in bindings:
        field = next(f for f in fields if f["name"] == binding.field)
        kind, _, _, writable = field_layout(field, sdk["platform"])
        if (
            not writable
            or kind != binding.storage_kind
            or (kind in {"ref", "reference_array"} and field.get("ref") != binding.reference_type)
            or (kind == "definition_pointer" and binding.reference_type
                and field.get("definition_type") != binding.reference_type)
        ):
            raise ValueError("Candidate field differs from generated SDK type")
    actors = [
        b.field
        for b in bindings
        if b.storage_kind == "ref" and b.reference_type == "CCountry"
    ]
    actor_country_id = None
    if not actors and actor_binding in {"command_parameter_or_fleet_controller", "command_parameter_or_object_country"} and world is not None:
        references = [b for b in bindings if b.storage_kind in {"ref", "reference_array"}]
        if len(references) == 1:
            binding = references[0]
            if binding.storage_kind == "ref" and binding.reference_type == "CFleet":
                actor_country_id = world.fleet_controller(binding.value)
                actors = ["fleet_controller." + binding.field]
            elif (actor_binding == "command_parameter_or_object_country"
                  and binding.reference_type in OBJECT_COUNTRY_TYPES
                  and binding.reference_type in actor_types):
                refs = binding.reference_ids if binding.storage_kind == "reference_array" else (binding.value,)
                countries = {world.object_country(binding.reference_type,ref) for ref in refs}
                if len(countries) != 1:
                    raise ValueError("Derived object actors differ or reference array is empty")
                actor_country_id = countries.pop()
                actors = ["object_country." + binding.field]
    if len(actors) != 1:
        raise ValueError("Loaded generic Post needs one explicit actor field")
    candidate = generated_capability(
        store.context, row["command"], row["class"], bindings, actors[0],
        actor_country_id=actor_country_id,
    )
    if world is not None and any(b.reference_type in REFERENCE_ROLE_QUERY_TYPES or b.storage_kind == 'definition_pointer'
            for b in bindings):
        world.check_reference_parameters(candidate.class_name, bindings)
    if not persist:
        if result is not None:
            raise ValueError("Native evidence must be persisted, not used as a discovery preview")
        return candidate
    store.generated(candidate)
    if result is not None:
        if (
            result.factory_rva != meta["factory"]
            or result.vtable_rva != meta["vtable"]
            or result.object_size != meta["size"]
        ):
            raise ValueError(
                "Native construction evidence differs from exact SDK metadata"
            )
        store.validated(candidate, result)
    return store.get(candidate.candidate_id)


def import_evidence(
    store, sdk, reports, *, validations=(), budget=16 * 1024**2, capture_log=None
):
    """Import immutable existing receipts; never rerun completed experiments.

    A reconciliation may join its original response by the exact request ID.
    No missing validity, dispatch or effect fields are synthesized.
    """
    source_rows = []
    used = 0
    gaps = []
    imports = []
    for source in reports:
        path = Path(source)
        raw = path.read_bytes()
        used += len(raw)
        if used > budget:
            raise ValueError("Evidence import byte budget exhausted")
        report = json.loads(raw)
        rows = report.get("cases", [report.get("case", report)])
        for row in rows:
            if isinstance(row, dict):
                source_rows.append((path, hashlib.sha256(raw).hexdigest(), row))
    posts = {}
    for path, sha, row in source_rows:
        request_id = row.get("response", {}).get("response", {}).get("request_id")
        if request_id:
            if request_id in posts and canonical(
                posts[request_id][2].get("response")
            ) != canonical(row["response"]):
                raise ValueError("Conflicting native response for one request ID")
            posts[request_id] = (path, sha, row)
    for path, sha, row in source_rows:
        if row.get("postcondition_verified") is not True:
            continue
        try:
            joined = dict(row)
            links = [{"path": str(path), "sha256": sha}]
            if not joined.get("response"):
                original = posts.get(row.get("reconciles_request_id"))
                if original is None:
                    raise ValueError(
                        "Original submitted response missing; not inferred"
                    )
                joined["response"] = original[2]["response"]
                if original[2].get("capture_window"):
                    joined["capture_window"] = original[2]["capture_window"]
                links.append({"path": str(original[0]), "sha256": original[1]})
            payload = joined["response"]["payload"]
            candidate = register_candidate(
                store,
                sdk,
                {
                    "command": row["command"],
                    "class": payload["class_name"],
                    "bindings": payload["bindings"],
                },
            )
            metadata = next(
                c for c in sdk["commands"] if c["class"] == candidate.class_name
            )
            if (
                not joined.get("capture_window_complete")
                and capture_log is not None
                and joined.get("capture_window")
            ):
                descriptor = joined["capture_window"]
                window = CaptureWindow(Path(capture_log), store.context.world_identity)
                window.started_ns, window.wall_ns = (
                    descriptor["started_ns"],
                    descriptor["wall_ns"],
                )
                events, complete = window.finish(
                    payload["command_identity"],
                    candidate.class_name,
                    command=metadata,
                    platform=sdk["platform"],
                )
                joined.update(
                    capture=events,
                    capture_window_complete=complete,
                    capture_sources=window.sources,
                    capture_revalidation="SHA-256-verified original capture window; original effect observation unchanged",
                )
            events, correlation = correlate_captured_submission(
                joined["capture"],
                payload["command_identity"],
                metadata,
                sdk["platform"],
            )
            if correlation["kind"] not in {
                "allocation",
                "unique_inline_clone",
                "body_reader_identity",
            }:
                raise ValueError(
                    "Historical submission/dispatch is not uniquely correlated"
                )
            joined["capture"], joined["capture_correlation"], joined["source_links"] = (
                events,
                correlation,
                links,
            )
            store.import_verified(candidate, joined, str(path), sha)
            imports.append(
                {
                    "candidate_id": candidate.candidate_id,
                    "command": candidate.command_name,
                    "sources": links,
                }
            )
        except (ValueError, KeyError, TypeError) as error:
            gaps.append(
                {
                    "source": str(path),
                    "command": row.get("command"),
                    "reason": str(error),
                }
            )
    for source in validations:
        path = Path(source)
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                used += len(line.encode())
                if used > budget:
                    raise ValueError("Evidence import byte budget exhausted")
                row = json.loads(line)
                if (
                    row.get("event") != "completed"
                    or row.get("result", {}).get("native_is_valid") is not True
                ):
                    continue
                try:
                    result = NativeCommandValidation.model_validate_json(
                        canonical(row["result"])
                    )
                    cap = register_candidate(
                        store,
                        sdk,
                        {
                            "command": result.command_name,
                            "class": result.class_name,
                            "bindings": [
                                b.model_dump(mode="json") for b in result.bindings
                            ],
                        },
                        result,
                    )
                    imports.append(
                        {
                            "candidate_id": cap.candidate_id,
                            "command": cap.command_name,
                            "source": str(path),
                            "native_request_id": row.get("request_id"),
                            "source_row_sha256": hashlib.sha256(
                                line.encode()
                            ).hexdigest(),
                        }
                    )
                except (ValueError, KeyError, TypeError) as error:
                    gaps.append(
                        {
                            "source": str(path),
                            "command": row.get("candidate", {}).get("command"),
                            "reason": str(error),
                        }
                    )
    return {
        "imports": imports,
        "gaps": gaps,
        "bytes_read": used,
        "statistics": store.statistics(),
    }


def import_unresolved_evidence(
    store, sdk, reports, definition_key, *, budget=4 * 1024**2
):
    """Carry historical uncertain Posts into the same durable request ledger.

    This grants no capability grade. Missing old parameter/effect evidence is
    retained as a gap, never manufactured from the world's current state.
    """
    from phase2_capture_candidates import decode_candidate

    imports, gaps, used = [], [], 0
    for source in reports:
        path = Path(source)
        raw = path.read_bytes()
        used += len(raw)
        if used > budget:
            raise ValueError("Unresolved evidence import byte budget exhausted")
        sha = hashlib.sha256(raw).hexdigest()
        report = json.loads(raw)
        for row in report.get("cases", [report.get("case", report)]):
            if not isinstance(row, dict):
                continue
            response = row.get("response", {})
            payload = response.get("payload") or {}
            if payload.get("post_invoked") is not True or row.get("executed") is True:
                continue
            request_id = response.get("response", {}).get("request_id")
            try:
                metadata = next(
                    c for c in sdk["commands"] if c["class"] == payload["class_name"]
                )
                if any(
                    payload.get(key) != metadata[name]
                    for key, name in (
                        ("factory_rva", "factory"),
                        ("vtable_rva", "vtable"),
                        ("object_size", "size"),
                    )
                ):
                    raise ValueError("Historical Post differs from the exact SDK")
                bindings = payload.get("bindings")
                if bindings:
                    decoded = {
                        "command": payload["command_name"],
                        "class": payload["class_name"],
                        "bindings": bindings,
                    }
                else:
                    entries = [
                        event
                        for event in row.get("capture", [])
                        if event.get("phase") == "session_post"
                        and event.get("command") == hex(payload["command_identity"])
                        and event.get("world_identity") == store.context.world_identity
                    ]
                    if len(entries) != 1:
                        raise ValueError(
                            "Historical parameters require one exact submitted allocation"
                        )
                    decoded = decode_candidate(
                        sdk, entries[0], definition_key, required_phase="session_post"
                    )
                candidate = register_candidate(store, sdk, decoded)
                store.import_unresolved(candidate, request_id, row, str(path), sha)
                imports.append(
                    {
                        "request_id": request_id,
                        "candidate_id": candidate.candidate_id,
                        "command": candidate.command_name,
                        "source": str(path),
                        "sha256": sha,
                    }
                )
            except (ValueError, KeyError, TypeError, StopIteration) as error:
                gaps.append(
                    {
                        "request_id": request_id,
                        "source": str(path),
                        "reason": str(error),
                    }
                )
    return {
        "imports": imports,
        "gaps": gaps,
        "bytes_read": used,
        "automatic_replay": False,
    }


class ResearchNativeDomainProvider:
    """Bridge native-domain research candidates to the common capability store.

    Discovery, revalidation and submission all use the existing research
    session request path. Effect observation comes from the runtime's own
    read-only status payload; this class never reads game process memory.
    """

    def __init__(self, client, store: NativeCapabilityStore, *, operator=None,
                 state_reader=None, token: str, area_for=None,
                 effect_reader=None, effect_checker=None,
                 effect_timeout_seconds: float = 3.0):
        self.client = client
        self.store = store
        self.operator = operator
        self.state_reader = state_reader or (operator.status if operator is not None else None)
        if self.state_reader is None:
            raise ValueError("Research provider needs an operator or state reader")
        if re.fullmatch(r"[0-9a-f]{64}", token) is None:
            raise ValueError("Research provider requires the bound session token")
        self.token = token
        self.area_for = area_for or self._area_from_evidence
        self._custom_effect_reader = effect_reader is not None
        self.effect_reader = effect_reader or (lambda _candidate: self._state())
        self.effect_checker = effect_checker or self.effect_matches
        self.effect_timeout_seconds = max(0.0, min(float(effect_timeout_seconds), 10.0))
        self.native_suspended = False

    def manifest(self, compiled):
        return self.store.manifest(compiled)

    def validate_action(self, action):
        candidate = self.store.get(action.candidate.candidate_id)
        if (candidate.tool.action_type != action.action_type
                or candidate.actor_country_id != action.authority.actor_country_id
                or canonical(candidate.target) != canonical(action.target.model_dump(mode="json"))):
            raise ValueError("Broker candidate identity or current parameters changed")
        if any(p.get("candidate_id") == candidate.candidate_id for p in self.store.pending()):
            raise ValueError("Candidate has an unresolved execution outcome")
        if candidate.phase not in {CapabilityPhase.NATIVE_VALID, CapabilityPhase.EXECUTION_OBSERVED, CapabilityPhase.LIVE_VERIFIED}:
            raise ValueError("Candidate requires native validation or pending reconciliation")

    def prepare(self, *, action_type, country_id, target):
        """Resolve caller inputs through the same existing native Provider."""
        prototypes = [c for _, c in self.store.contracts()
                      if c.tool.action_type == action_type and c.construction_source == "native_domain"]
        if not prototypes:
            raise ValueError("No native-validated Provider contract for this action")
        command = prototypes[0].command_name
        for index in range(16):
            result = self.client.validate_recovered_command(
                request_id="prepare-domain-" + uuid.uuid4().hex, command_name=command,
                country_id=country_id, candidate_index=index, candidate_source="native_domain")
            if result.status == "call_exception":
                self.native_suspended = True
                raise UncertainEffect("Native Provider validation raised; isolate this engine")
            if result.native_is_valid is True:
                candidate = self.register(result)
                if canonical(candidate.target) == canonical(dict(target)):
                    return candidate
            if index + 1 >= result.candidate_count:
                break
        raise ValueError("Requested arguments have no current legal native Provider candidate")

    @staticmethod
    def _native_technology(identity: str) -> tuple[int, str]:
        match = re.fullmatch(r"country=(\d+);technology=([A-Za-z0-9_.-]+)", identity)
        if match is None:
            raise ValueError("Unexpected native research candidate identity")
        country, technology = int(match.group(1)), match.group(2)
        if country >= 0xFFFFFFFF or not technology:
            raise ValueError("Invalid native research candidate identity")
        return country, technology

    @staticmethod
    def _native_building(identity: str) -> tuple[int, int, int, str]:
        match = re.fullmatch(
            r"country=(\d+);colony=(\d+);zone=(\d+);building=([A-Za-z0-9_.-]+);mode=new",
            identity,
        )
        if match is None:
            raise ValueError("Unexpected native building candidate identity")
        country, colony, zone = (int(match.group(i)) for i in (1, 2, 3))
        if any(value > 0xFFFFFFFF for value in (country, colony, zone)):
            raise ValueError("Native building candidate id exceeds uint32")
        return country, colony, zone, match.group(4)

    @staticmethod
    def _area_from_evidence(technology: str, native_reason: str, _state) -> str:
        del technology
        match = re.search(r"\b(physics|society|engineering)\b", native_reason)
        if match is None:
            raise ValueError("Research candidate area requires a runtime/save mapping")
        return match.group(1)

    def _state(self) -> dict:
        state = self.state_reader()
        if hasattr(state, "model_dump"):
            state = state.model_dump(mode="python", by_alias=True)
        if not isinstance(state, dict):
            raise ValueError("Research state reader must return a mapping")
        return dict(state)

    def _effect_snapshot(self, candidate: NativeCapability, observed_state: dict):
        # The status frame already independently reads the research list on
        # the game thread. Reusing it avoids two duplicate RPCs per execution;
        # the before and after frames still straddle the actual Session Post.
        if (candidate.command_name in {"research_technology_command", "cancel_research_technology_command"}
                and candidate.actor_country_id == observed_state.get("country_id")):
            return dict(observed_state)
        if candidate.actor_country_id != observed_state.get("country_id") and not self._custom_effect_reader:
            raise ValueError("No effect query for the invocation actor; capability remains native_valid")
        snapshot = self.effect_reader(candidate)
        if hasattr(snapshot, "model_dump"):
            snapshot = snapshot.model_dump(mode="python")
        return snapshot

    def _capture_window(self, world_identity: int):
        if self.operator is not None and hasattr(self.operator, "capture_window"):
            return self.operator.capture_window(world_identity)
        log = getattr(self.operator, "log", None)
        if log is None:
            raise ValueError("Research operator does not expose the command capture log")
        return CaptureWindow(Path(log), world_identity)

    def _command_metadata(self, class_name: str):
        if self.operator is not None and hasattr(self.operator, "command_metadata"):
            return self.operator.command_metadata(class_name)
        sdk = getattr(self.operator, "sdk", None)
        if sdk is None:
            return None
        return next((command for command in sdk.get("commands", ())
                     if command.get("class") == class_name), None)

    def _platform(self) -> str:
        if self.operator is not None and hasattr(self.operator, "platform"):
            return str(self.operator.platform)
        sdk = getattr(self.operator, "sdk", None)
        return str((sdk or {}).get("platform", "linux-x86_64"))

    def register(self, validation: NativeCommandValidation, *, area: str | None = None):
        if (validation.status != "native_valid" or validation.native_is_valid is not True
                or validation.validator_kind != "native_predicate"
                or not validation.constructed_from_generated_metadata
                or not validation.destroyed or validation.parameters_populated is not True):
            raise ValueError("Complete native-domain validity evidence is required")
        if validation.command_name in {
            "research_technology_command", "cancel_research_technology_command"
        }:
            action_type, risk, application = {
                "research_technology_command": ("start_research", "state_change", "research_strategy"),
                "cancel_research_technology_command": ("stop_research", "destructive_state_change", "research_strategy"),
            }[validation.command_name]
            country, technology = self._native_technology(validation.candidate_identity)
            if area not in {"physics", "society", "engineering"}:
                area = self.area_for(technology, validation.native_reason, self._state())
            if area not in {"physics", "society", "engineering"}:
                raise ValueError("Research area is not one of the semantic areas")
            bindings = (
                NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry",
                    value=country),
                NativeProbeBinding(field="technology", storage_kind="definition_pointer",
                    reference_type="CTechnology", value=0, text_value=technology),
            )
            target = {"area": area, "technology_id": technology,
                      "expected_current_technology_id": None}
            parameters = (
                NativeRuntimeParameter(name="area", parameter_type="string", required=True,
                    description="Research area.", maximum_length=16),
                NativeRuntimeParameter(name="technology_id", parameter_type="string", required=True,
                    description="Current native research technology key.", maximum_length=160),
            )
            scope = "research_state"
        elif validation.command_name == "add_buildable_to_queue_command":
            action_type, risk, application = "build_building", "state_change", "economy_governance"
            country, colony, zone, building = self._native_building(validation.candidate_identity)
            # Identity-only semantic refs. These are not claims that the native
            # command has a complete flattened owning-payload representation.
            bindings = (
                NativeProbeBinding(field="country_id", storage_kind="ref", reference_type="CCountry",
                    value=country),
                NativeProbeBinding(field="colony_id", storage_kind="ref", reference_type="CColony",
                    value=colony),
                NativeProbeBinding(field="zone_id", storage_kind="ref", reference_type="CZone",
                    value=zone),
                NativeProbeBinding(field="building_id", storage_kind="definition_pointer",
                    reference_type="CBuildingType", value=0, text_value=building),
            )
            target = {"colony_id": colony, "zone_id": zone, "building_id": building}
            parameters = (
                NativeRuntimeParameter(name="colony_id", parameter_type="uint32", required=True,
                    description="Owned colony id.", minimum=0, maximum=0xFFFFFFFF),
                NativeRuntimeParameter(name="zone_id", parameter_type="uint32", required=True,
                    description="Native legal zone id.", minimum=0, maximum=0xFFFFFFFF),
                NativeRuntimeParameter(name="building_id", parameter_type="string", required=True,
                    description="Native building definition key.", maximum_length=160),
            )
            scope = "ordinary_new_building"
        else:
            raise ValueError("Command is not an approved native-domain provider")
        if validation.country_id != country:
            raise ValueError("Native candidate country differs from capability context")
        identity = hashlib.sha256(canonical([
            candidate_identity(self.store.context, validation.command_name, bindings),
            "native_domain", validation.candidate_index, validation.game_date_before,
        ]).encode()).hexdigest()
        tool = NativeRuntimeTool(action_type=action_type, action_version=1,
            application_id=application, risk_class=risk,
            description="Native-domain command; candidate identity and current rules are rechecked before Post.",
            verification_state="native_valid", parameters=parameters, source="sdk_recovered",
            candidate_ids=(identity,), verification_scope=scope,
            candidate_validation_required=True)
        candidate = NativeCapability(candidate_id=identity,
            candidate_index=validation.candidate_index, native_identity=validation.candidate_identity,
            command_name=validation.command_name, class_name=validation.class_name,
            context=self.store.context, actor_field=("country_id" if scope == "ordinary_new_building" else "country"),
            actor_country_id=country, construction_source="native_domain",
            parameter_fields={p.name: p.name for p in parameters}, bindings=bindings, tool=tool,
            target=target, scope=scope)
        self.store.validated(candidate, validation)
        return self.store.get(identity)

    @staticmethod
    def _research_rows(state: dict, technology: str) -> list[dict]:
        rows = state.get("research_state") or ()
        return [dict(row) for row in rows if row.get("technology") == technology]

    @classmethod
    def effect_matches(cls, candidate: NativeCapability, before: dict, after: dict) -> bool:
        technology = str(candidate.target["technology_id"])
        was_active = bool(cls._research_rows(before, technology))
        is_active = bool(cls._research_rows(after, technology))
        if candidate.tool.action_type == "start_research":
            return not was_active and is_active
        if candidate.tool.action_type == "stop_research":
            return was_active and not is_active
        return False

    def _response(self, request_id: str, candidate: NativeCapability, outcome: NativeRuntimeOutcome,
                  detail: str, *, evidence: dict | None = None) -> NativeRuntimeResponse:
        return NativeRuntimeResponse(request_id=request_id, action=candidate.tool.action_type,
            outcome=outcome, build_id=candidate.context.build_id,
            country_id=candidate.actor_country_id, target_echo=canonical(candidate.target),
            detail=str(detail)[:240], evidence=evidence or {})

    def _require_live_fixture(self, state: dict, candidate: NativeCapability) -> None:
        if state.get("paused") is not True:
            raise ValueError("Research submission requires the paused native fixture")
        if (state.get("world_identity") != candidate.context.world_identity
                or state.get("instance_id") != candidate.context.instance_id
                or state.get("country_id") != candidate.context.country_id):
            raise ValueError("Research state changed world/instance/country")

    @staticmethod
    def _same_semantic_state(before: dict, after: dict) -> bool:
        keys = ("world_identity", "instance_id", "country_id", "game_date",
                "paused", "research_state")
        return all(before.get(key) == after.get(key) for key in keys)

    def execute(self, *, request_id, action_type, country_id, target, candidate_id):
        candidate = self.store.get(candidate_id)
        if self.native_suspended:
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED,
                                  "Native operations isolated after exception")
        if candidate.tool.action_type != action_type or candidate.target != dict(target):
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED,
                "Candidate action or public parameters changed")
        if country_id != candidate.actor_country_id:
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED,
                "Candidate authority country changed")
        try:
            cached = self.store.reserve(request_id, candidate, country_id, target)
        except ValueError as error:
            return self._response(request_id, candidate, NativeRuntimeOutcome.REJECTED, str(error))
        if cached is not None:
            return cached

        submission = None
        window = None
        try:
            before = self._state()
            before["actor_country_id"] = country_id
            self._require_live_fixture(before, candidate)
            validation_request = request_id + "-v"
            if len(validation_request) > 96:
                validation_request = "validate-" + hashlib.sha256(request_id.encode()).hexdigest()[:80]
            current = self.client.validate_recovered_command(request_id=validation_request,
                command_name=candidate.command_name, country_id=country_id,
                candidate_index=candidate.candidate_index, candidate_source="native_domain")
            if current.status == "call_exception":
                self.native_suspended = True
                return self.store.reject_before_post(request_id, candidate,
                    "Native validation raised before Post", {"native_validation": current.model_dump(mode="json")})
            if current.native_is_valid is not True:
                return self.store.reject_before_post(request_id, candidate,
                    "Current native rules rejected the candidate", {"native_validation": current.model_dump(mode="json")})
            if current.candidate_identity != candidate.native_identity:
                return self.store.reject_before_post(request_id, candidate,
                    "Native-domain candidate identity changed")
            self.store.validated(candidate, current, request_id=request_id)
            after_validation = self._state()
            if not self._same_semantic_state(before, after_validation):
                return self.store.reject_before_post(request_id, candidate,
                    "Research state changed during native validation")
            before_effect = self._effect_snapshot(candidate, after_validation)
            window = self._capture_window(before["world_identity"])
            submission = self.client.submit_native_domain_candidate(request_id=request_id,
                country_id=country_id, command_name=candidate.command_name,
                candidate_index=candidate.candidate_index,
                world_identity=before["world_identity"], instance_id=before["instance_id"],
                game_date=before["game_date"], token=self.token,
                candidate_identity=candidate.native_identity)
        except NativeRuntimePrePostRejection as error:
            return self.store.reject_before_post(request_id, candidate, str(error))
        except Exception as error:
            return self.store.indeterminate(request_id, candidate,
                "Research submission outcome unknown: " + str(error))
        if submission.validation.post_invoked is not True or not submission.validation.ownership_transferred:
            return self.store.reject_before_post(request_id, candidate,
                "Runtime did not transfer the validated command")

        deadline = time.monotonic() + self.effect_timeout_seconds
        after = self._state()
        after["actor_country_id"] = country_id
        after_effect = self._effect_snapshot(candidate, after)
        effect = bool(self.effect_checker(candidate, before_effect, after_effect))
        while not effect and time.monotonic() < deadline:
            time.sleep(0.05)
            after = self._state()
            after["actor_country_id"] = country_id
            after_effect = self._effect_snapshot(candidate, after)
            effect = bool(self.effect_checker(candidate, before_effect, after_effect))
        payload = submission.validation.model_dump(mode="json")
        events = []
        capture_complete = False
        correlation = {}
        try:
            writer = payload.get("submission_writer") or {}
            proof = ({"request_write_proof": dict(writer,
                sdk_fingerprint=self.store.context.sdk_fingerprint)}
                if writer.get("available") is True else {})
            events, capture_complete = window.finish(submission.validation.command_identity,
                candidate.class_name, command=self._command_metadata(candidate.class_name),
                platform=self._platform(), **proof)
            correlation = dict(getattr(window, "correlation", {}) or {})
        except Exception:
            capture_complete = False
        levels = evidence_levels(events, effect=effect, complete=capture_complete)
        receipt = {"command": candidate.command_name, **levels,
            "session_accepted": "session_accepted" in {e.get("phase") for e in events},
            "execute_sync": "execute_sync" in {e.get("phase") for e in events},
            "effect_observation_source": ("building_native_save"
                if candidate.command_name == "add_buildable_to_queue_command"
                and self._custom_effect_reader else "runtime_status"),
            "effect_state_before": before_effect, "effect_state_after": after_effect,
            "before": before, "after": after,
            "capture": events, "capture_window_complete": capture_complete,
            "capture_correlation": correlation, "capture_sources": getattr(window, "sources", ()),
            "response": {"payload": payload}, "native_request_id": request_id}
        return self.store.finish(request_id, candidate, receipt)


def capability_broker(provider):
    from iag.applications.registry import builtin_application_registry
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.broker import (
        ExecutionBroker,
        NativeRuntimeBackend,
        semantic_target_fingerprint,
    )

    def check_snapshot(snapshot):
        if (
            snapshot.source_kind != "native_state"
            or snapshot.world_identity != provider.store.context.world_identity
            or snapshot.runtime_instance_id != provider.store.context.instance_id
            or snapshot.native_state_sha256 not in provider._fixtures
        ):
            raise ValueError("Unknown native-state Broker fixture")

    def check_candidate(action):
        try:
            candidate = provider.store.get(action.candidate.candidate_id)
        except KeyError:
            return  # New parameters are prepared and natively checked in the backend.
        if canonical(candidate.target) != canonical(
            action.target.model_dump(mode="json")
        ) or action.candidate.target_sha256 != semantic_target_fingerprint(
            action.target
        ):
            raise ValueError("Broker candidate parameters changed")

    provider._fixtures = set()
    backend = NativeRuntimeBackend(
        {"native_runtime_enabled": True},
        client_factory=lambda *a, **k: provider.client,
        capabilities=provider,
    )
    return ExecutionBroker(
        registry=builtin_action_registry(),
        backends=(backend,),
        application_action_types={
            m.application_id: frozenset(m.action_types)
            for m in builtin_application_registry().all()
        },
        snapshot_validator=check_snapshot,
        candidate_validator=check_candidate,
    )


def dispatch_via_broker(broker, provider, operator, candidate, *, request_id=None):
    from iag.stellaris.execution.action_registry import ActionRisk
    from iag.stellaris.execution.broker import (
        CandidateIdentity,
        ExecutionAuthority,
        PreparedAction,
        SourceSnapshot,
    )

    request_id = request_id or "capability-" + uuid.uuid4().hex
    checkpoint = getattr(provider, "test_intent_checkpoint", None)
    if callable(checkpoint) and candidate.tool.risk_class != "state_change":
        checkpoint(candidate, request_id)
    frame = operator.status()
    if not owns_frozen_fixture(operator, frame):
        raise ValueError("Frozen authorized fixture required")
    digest = hashlib.sha256(canonical(frame).encode()).hexdigest()
    provider._fixtures.add(digest)
    try:
        broker.refresh_native_capabilities()
        spec = broker.registry.get(candidate.tool.action_type)
        target = spec.validate_target(candidate.target)
        app = candidate.tool.application_id
        action = PreparedAction(
            request_id=request_id,
            action_intent_id=candidate.candidate_id,
            application_id=app,
            action_type=candidate.tool.action_type,
            target=target,
            candidate=CandidateIdentity.for_target(candidate.candidate_id, target),
            source_snapshot=SourceSnapshot(
                campaign_id="phase2-" + str(candidate.context.world_identity),
                revision=frame["game_date"],
                game_date=str(frame["game_date"]),
                source_kind="native_state",
                native_state_sha256=digest,
                world_identity=candidate.context.world_identity,
                runtime_instance_id=candidate.context.instance_id,
            ),
            authority=ExecutionAuthority(
                application_id=app,
                execution_authorized=True,
                granted_action_types=(candidate.tool.action_type,),
                allowed_risk_classes=(ActionRisk(candidate.tool.risk_class),),
                actor_country_id=candidate.actor_country_id,
            ),
        )
        with provider.using_operator(operator):
            return broker.execute(action)
    finally:
        provider._fixtures.discard(digest)
