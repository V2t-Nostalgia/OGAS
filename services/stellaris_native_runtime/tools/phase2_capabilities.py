"""SDK capabilities on the existing Broker -> client -> game-thread path.

The incremental coordinator uses this provider too. It owns no native queue,
does not load modules, and never calls Execute or retries uncertain Posts.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

from phase2_operations import (
    CaptureWindow,
    correlate_captured_submission,
)
from sdk_recovery.emit_ogas import (
    field_layout,
    population_layout_complete,
    recovered_command_name,
)

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    OBJECT_COUNTRY_TYPES,
    canonical,
    generated_capability,
    typed_constructor_transport,
)
from iag.stellaris.execution.native_runtime import (
    LEGACY_OBJECT_COUNTRY_TYPES,
    NativeCommandValidation,
    NativeProbeBinding,
)


from iag.stellaris.execution.capability_provider import (  # noqa: F401
    PhaseTwoCapabilityProvider, capability_context, owns_frozen_fixture, has_effect_query,
    generic_state_witness, generic_state_delta, reference_query_gaps,
    ownership_and_snapshot, ownership_and_snapshot_after, effect_matches, effect_already_satisfied,
)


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
        for actor in provider.submission_actor_domain(operator)[:1]:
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


def register_candidate(store, sdk, row, result=None, *, world=None, actor_binding="command_parameter",
                       actor_types=LEGACY_OBJECT_COUNTRY_TYPES, persist=True, actor_snapshot=None):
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
    if row.get('construction_source') == 'captured_reader':
        from iag.stellaris.execution.native_reader import reader_origin, captured_reader_capability
        source, writer, _ = reader_origin(row.get('construction_evidence'))
        candidate = captured_reader_capability(source, writer)
        if (candidate.context != store.context or candidate.bindings != bindings
                or candidate.command_name != row['command'] or candidate.class_name != row['class']
                or writer.vtable_rva != meta['vtable'] or writer.object_size != meta['size']):
            raise ValueError('Reader origin differs from this SDK, context or tuple')
        if not persist:
            if result is not None:
                raise ValueError('Native evidence must be persisted, not used as a discovery preview')
            return candidate
        store.generated(candidate)
        if result is not None:
            if result.body_token != meta['token'] or result.deleting_destructor_rva != meta['deleting_destructor']:
                raise ValueError('Reader identity differs from exact SDK metadata')
            store.validated(candidate, result)
        return store.get(candidate.candidate_id)
    construction = row.get('construction_evidence') if row.get('construction_source')=='native_typed_constructor' else None
    if row.get('construction_source')=='native_typed_constructor' and not construction:
        raise ValueError('Typed constructor candidate lacks original semantic evidence')
    transport = typed_constructor_transport(construction,store.context,row['command'],row['class']) if construction else None
    if transport is None and (not meta.get("lifecycle_probe_safe") or not population_layout_complete(
        meta, sdk["platform"]
    )):
        raise ValueError("Incomplete SDK construction/lifecycle evidence")
    fields = ([dict(name=p.field,kind=p.storage_kind,ref=p.native_type) for p in transport.parameters]
              if transport else meta.get("population_fields", meta["fields"]))
    if {b.field for b in bindings} != {f["name"] for f in fields} or len(
        bindings
    ) != len(fields):
        raise ValueError("Candidate is not the complete generated SDK layout")
    for binding in bindings:
        field = next(f for f in fields if f["name"] == binding.field)
        kind, _, _, writable = ((field['kind'],0,0,True) if transport else field_layout(field, sdk["platform"]))
        if (
            not writable
            or kind != binding.storage_kind
            or (kind in {"ref", "reference_array"} and field.get("ref") != binding.reference_type)
            or (kind == "definition_pointer" and binding.reference_type
                and field.get("definition_type") != binding.reference_type)
        ):
            raise ValueError("Candidate field differs from generated SDK type")
    if transport is not None and not transport.matches_bindings(bindings):
        raise ValueError('Candidate fields differ from qualified native constructor map')
    actors = [
        b.field
        for b in bindings
        if b.storage_kind == "ref" and b.reference_type == "CCountry"
    ]
    actor_country_id = None
    recipe = store.recipe(row['command']) if actor_snapshot is not None else None
    role_subject = any(b.reference_type in {'CFleet','CShip'} for b in bindings
                       if b.storage_kind in {'ref','reference_array'})
    recipe_actor = recipe is not None and any(f.role in {'actor','external_target'} for f in recipe.fields
                                            if f.native_type=='CCountry')
    if transport is not None:
        actors = [transport.actor_field]
        if transport.actor_field.startswith('fleet_controller.'):
            if world is None or actor_binding not in {'command_parameter_or_fleet_controller','command_parameter_or_object_country'}:
                raise ValueError('Typed constructor actor requires the current native controller query')
            subject = next(b for b in bindings if b.field==transport.actor_field.split('.',1)[1])
            actor_country_id = world.fleet_controller(subject.value)
    elif actor_snapshot is not None and (role_subject or len(actors)>1 or recipe_actor):
        from iag.stellaris.execution.native_candidates import derive_binding_actor
        frame = actor_snapshot.graph.identity
        if ((frame.build,frame.sdk,frame.world,frame.instance)!=(store.context.build_id,
                store.context.sdk_fingerprint,store.context.world_identity,store.context.instance_id)
                or result is not None and (result.game_date_before!=frame.date or result.game_date_after!=frame.date)):
            raise ValueError('actor_unresolved:current_graph_context_mismatch')
        derived = derive_binding_actor(bindings,actor_snapshot,recipe=recipe)
        if derived.country is None:
            raise ValueError(derived.reason)
        actors,actor_country_id = [derived.field],derived.country
    elif not actors and actor_binding in {"command_parameter_or_fleet_controller", "command_parameter_or_object_country"} and world is not None:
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
        raise ValueError("actor_unresolved:qualified_actor_evidence_required")
    candidate = generated_capability(
        store.context, row["command"], row["class"], bindings, actors[0],
        actor_country_id=actor_country_id,
        construction_evidence=construction,
    )
    # Relationship knowledge labels a candidate; it cannot override the native
    # predicate at admission. Invocation authority is checked by the Provider.
    if not persist:
        if result is not None:
            raise ValueError("Native evidence must be persisted, not used as a discovery preview")
        return candidate
    store.generated(candidate)
    if result is not None:
        if (
            transport is None and result.factory_rva != meta["factory"]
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


from iag.stellaris.execution.native_domain import NativeDomainProvider as ResearchNativeDomainProvider  # noqa: F401


def capability_broker(provider):
    from iag.applications.registry import builtin_application_registry
    from iag.stellaris.execution.broker import (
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
    from iag.stellaris.execution.native_play import compose_native_broker
    return compose_native_broker(provider,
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
