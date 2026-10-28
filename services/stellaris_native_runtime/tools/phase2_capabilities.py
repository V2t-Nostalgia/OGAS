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
from pathlib import Path

from phase2_operations import (
    CaptureWindow,
    UncertainEffect,
    correlate_captured_submission,
    evidence_levels,
    native_provider_page,
)
from sdk_recovery.emit_ogas import (
    field_layout,
    population_layout_complete,
    recovered_command_name,
)

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    NativeCapability,
    NativeCapabilityStore,
    OBJECT_COUNTRY_TYPES,
    canonical,
    candidate_identity,
    generated_capability,
    typed_constructor_transport,
)
from iag.stellaris.execution.native_runtime import (
    LEGACY_OBJECT_COUNTRY_TYPES,
    NativeCommandValidation,
    NativeRecoveredCommandCatalog,
    NativeProbeBinding,
    NativeRuntimeOutcome,
    NativeRuntimeParameter,
    NativeRuntimePrePostRejection,
    NativeRuntimeResponse,
    NativeRuntimeTool,
    NativeValidationNotStarted,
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
        catalog = self._candidate_catalog()
        if 'native_domain' in catalog.semantic_validation_sources:
            page = self._semantic_candidate_page(catalog, command, country_id, 0, 16, 16,
                Path(self.store.path).parent/('prepare-domain-'+uuid.uuid4().hex))
            for candidate in page['candidates']:
                if canonical(candidate.target) == canonical(dict(target)):
                    return candidate
            if any(row['status'] == 'not_started' for row in page['rejected']):
                raise ValueError('Provider decision budget exhausted; requested target remains unevaluated')
            raise ValueError('Requested arguments have no current legal native Provider candidate')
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

    def _candidate_catalog(self):
        catalog = getattr(self.operator, 'catalog', None)
        if isinstance(catalog, NativeRecoveredCommandCatalog):
            return catalog
        return self.client.describe_recovered_commands(request_id='domain-page-'+uuid.uuid4().hex)

    def candidate_page(self, *, action_type, country_id, offset, budget, limit, output):
        """Expose the existing native enumerator, not an SDK-field Cartesian domain."""
        commands = {c.command_name for _, c in self.store.contracts()
                    if c.tool.action_type == action_type and c.construction_source == "native_domain"}
        if len(commands) != 1:
            raise ValueError("Native-domain action does not identify one recovered command")
        return self.command_candidate_page(command=next(iter(commands)), country_id=country_id,
            offset=offset, budget=budget, limit=limit, output=output)

    def command_candidate_page(self, *, command, country_id, offset, budget, limit, output):
        """Watch and discovery can query the same source before a contract exists."""
        from iag.stellaris.execution.native_process import write_new

        if type(offset) is not int or offset < 0 or not 1 <= budget <= 256 or not 1 <= limit <= 16:
            raise ValueError("Invalid native-domain page bounds")
        if self.native_suspended:
            raise ValueError("Native operations isolated")
        catalog = self._candidate_catalog()
        if command not in catalog.native_candidate_commands:
            raise ValueError('Loaded runtime has no native enumerator for this command')
        if 'native_domain' in catalog.semantic_validation_sources:
            return self._semantic_candidate_page(catalog, command, country_id, offset, budget, limit, output)
        candidates, sources, rejected = [], [], []
        index, total = offset, None
        while index < offset + budget and len(candidates) < limit:
            request_id = "instances-domain-" + uuid.uuid4().hex
            directory = Path(output)/request_id
            directory.mkdir(parents=True, exist_ok=False)
            write_new(directory/'started.json', {'request_id':request_id, 'command_name':command,
                'country_id':country_id, 'candidate_index':index, 'candidate_source':'native_domain'})
            try:
                result = self.client.validate_recovered_command(request_id=request_id, command_name=command,
                    country_id=country_id, candidate_index=index, candidate_source="native_domain")
            except Exception as error:
                self.native_suspended = True
                write_new(directory/'uncertain.json', {'error':type(error).__name__, 'detail':str(error),
                    'request_id':request_id, 'submitted':False, 'retry':False})
                raise
            write_new(directory/'completed.json', result.model_dump(mode='json'))
            if result.status == "call_exception":
                self.native_suspended = True
                raise UncertainEffect("Native Provider validation raised; isolate this engine")
            total = result.candidate_count
            if result.native_is_valid is True:
                try:
                    candidate = self.register(result)
                except (ValueError, KeyError, OSError) as error:
                    gap = dict(candidate_index=index, status='resolver_gap', reason=str(error),
                        native_rule_false=False, native_is_valid=True, candidate_identity=result.candidate_identity)
                    write_new(directory/'registration-gap.json', gap)
                    rejected.append(gap)
                    index += 1
                    if index >= total:
                        break
                    continue
                candidates.append(candidate)
                sources.append({'strategy':'native_domain', 'candidate_index':index,
                    'native_identity':result.candidate_identity, 'request_id':request_id,
                    'semantic_projection':candidate.scope,
                    'validation_evidence':str(directory/'completed.json')})
            else:
                rejected.append({'candidate_index':index, 'status':result.status,
                    'native_rule_false':result.native_is_valid is False,
                    'reason':result.native_reason or result.reason})
            index += 1
            if index >= total:
                break
        return {'candidates':candidates, 'sources':sources, 'rejected':rejected,
            'evaluated':index-offset, 'next_offset':index if total is not None and index < total else None,
            'candidate_count':total}

    def _semantic_candidate_page(self, catalog, command, country_id, offset, budget, limit, output):
        state = self._state()
        if state.get('country_id') != country_id:
            raise ValueError('Provider page actor differs from the invocation')
        indices = tuple(range(offset, min(16, offset+budget, offset+catalog.semantic_validation_batch_limit)))
        if not indices:
            return dict(candidates=[], sources=[], rejected=[], evaluated=0, next_offset=None, candidate_count=16)
        Path(output).mkdir(parents=True, exist_ok=True)
        try:
            page = native_provider_page(self.client, catalog, state, command, indices, output)
        except UncertainEffect:
            self.native_suspended = True
            raise
        candidates, sources, rejected = [], [], []
        total, next_offset, evaluated = None, None, 0
        for row, result in page:
            index = row['candidate_index']
            if isinstance(result, NativeValidationNotStarted):
                if next_offset is None:
                    next_offset = index
                rejected.append(dict(candidate_index=index, status='not_started', reason=str(result), native_rule_false=False))
                continue
            evaluated += 1
            total = result.candidate_count
            if result.native_is_valid is True:
                try:
                    candidate = self.register(result)
                except (ValueError, KeyError, OSError) as error:
                    from iag.stellaris.execution.native_process import write_new
                    gap = dict(candidate_index=index, status='resolver_gap', reason=str(error),
                        native_rule_false=False, native_is_valid=True, candidate_identity=result.candidate_identity)
                    write_new(Path(output)/(row['request_id']+'-registration-gap.json'), gap)
                    rejected.append(gap)
                    continue
                if len(candidates) < limit:
                    candidates.append(candidate)
                    sources.append(dict(strategy='native_domain', candidate_index=index,
                        native_identity=result.candidate_identity, request_id=row['request_id'],
                        semantic_projection=candidate.scope, decision_frame=result.decision_frame.model_dump(mode='json'),
                        validation_evidence=str(Path(output)/(row['request_id']+'-completed.json'))))
                elif next_offset is None:
                    next_offset = index
            else:
                rejected.append(dict(candidate_index=index, status=result.status,
                    native_rule_false=result.native_is_valid is False, reason=result.native_reason or result.reason))
        if next_offset is None and total is not None and indices[-1]+1 < total:
            next_offset = indices[-1]+1
        result = dict(candidates=candidates, sources=sources, rejected=rejected, evaluated=evaluated,
                      next_offset=next_offset, candidate_count=total)
        return self._candidate_service_page(command, country_id, page, result)

    def _candidate_service_page(self, command, country_id, observations, result):
        """Adapt one native Provider frame without decomposing its correlated rows."""
        from types import MappingProxyType

        from iag.stellaris.execution.native_candidates import (
            CandidateSnapshot, CommandRecipe, NativeCandidateService, NativeTupleDomain,
            RecipeEvidence, RecipeField, verify_candidate_witness,
        )
        from iag.stellaris.execution.native_instances import witness_document
        from iag.stellaris.execution.native_relation_graph import GraphIdentity, NativeNode, NativeRelationGraph

        schema = self.store.relation_schema()
        observed = [value for _, value in observations if not isinstance(value, Exception)]
        if schema is None or not observed or any(value.decision_frame is None for value in observed):
            reason = 'relation_schema_missing' if schema is None else 'native_tuple_snapshot_missing'
            return dict(result, candidates=[], sources=[], domain_status='instantiation_gap:'+reason,
                        domain_complete=False, service_gap=reason)
        first = observed[0]
        frame = first.decision_frame
        context = self.store.context
        # Generation identifies each request, not the batch's physical Idle frame.
        for request, value in observations:
            if isinstance(value, Exception):
                continue
            decision = value.decision_frame
            if (value.command_name != command or value.candidate_source != 'native_domain'
                    or decision.request_id != request['request_id']
                    or value.candidate_index != request['candidate_index']
                    or value.country_id not in (None, country_id)
                    or (value.build_id, value.sdk_fingerprint, value.instance_id) !=
                       (context.build_id, context.sdk_fingerprint, context.instance_id)
                    or (decision.batch_id, decision.idle_sequence,
                        decision.world_identity, decision.game_date) !=
                       (frame.batch_id, frame.idle_sequence,
                        context.world_identity, frame.game_date)):
                raise ValueError('Native enumerator rows crossed their exact invocation frame')
        prototypes = [candidate for _, candidate in self.store.contracts()
                      if candidate.command_name == command and candidate.construction_source == 'native_domain']
        if not prototypes:
            return dict(result, candidates=[], sources=[], domain_status='instantiation_gap:recipe_missing',
                        domain_complete=False, service_gap='native_provider_semantic_contract_missing')
        prototype = prototypes[0]
        source = 'native_producer:'+command+':'+prototype.scope
        evidence = RecipeEvidence(source='producer_attestation', references=(source,
            'native_domain:'+context.build_id+':'+context.sdk_fingerprint+':'+prototype.class_name))
        roles = {'ordinary_new_building': {'colony_id':'owned', 'zone_id':'member_of'}}.get(prototype.scope, {})
        fields = tuple(RecipeField(name=b.field, native_type=b.reference_type or None, storage_kind=b.storage_kind,
            role='actor' if b.field == prototype.actor_field else roles.get(b.field, 'unconstrained'),
            source='actor' if b.field == prototype.actor_field else 'native_enumerator',
            evidence=() if b.field == prototype.actor_field else (evidence,)) for b in prototype.bindings)
        previous = self.store.recipe(command)
        recipe = CommandRecipe(command=command, build=schema.build, sdk=schema.sdk,
            relation_schema_sha256=schema.sha256, version=previous.version if previous else 1,
            fields=fields, native_tuple_source=source)
        if previous is None or previous.sha256 != recipe.sha256:
            if previous is not None:
                recipe = recipe.model_copy(update={'version':previous.version+1})
            self.store.put_recipe(recipe)
        identity = GraphIdentity(context.world_identity, context.instance_id, frame.game_date,
                                 frame.idle_sequence, schema.build, schema.sdk, schema.sha256)
        actor = NativeNode('CCountry', country_id)
        # No graph edges are fabricated for a semantic native enumerator. Its
        # complete row is the witness; ordinary relation consumers still need D2.
        graph = NativeRelationGraph(identity, actor, MappingProxyType({}), MappingProxyType({}), (), (actor,))
        names = tuple(f.name for f in fields)
        rows, by_row = [], {}
        for candidate, provenance in zip(result['candidates'], result['sources'], strict=True):
            if candidate.actor_country_id != country_id:
                raise ValueError('Native tuple actor differs from the requested actor')
            bindings = {b.field:b for b in candidate.bindings}
            if set(bindings) != set(names):
                raise ValueError('Native tuple fields differ from the semantic contract')
            row = tuple(NativeNode(bindings[name].reference_type, bindings[name].value)
                        if bindings[name].storage_kind == 'ref' else bindings[name].text_value for name in names)
            if row not in by_row:
                rows.append(row)
                by_row[row] = (candidate, provenance)
        total = result['candidate_count']
        indices = {row['candidate_index'] for row, value in observations if not isinstance(value, Exception)}
        complete = (type(total) is int and indices >= set(range(total))
                    and not any(value.candidate_scan_truncated for value in observed)
                    and result['next_offset'] is None and len(observed) == len(observations)
                    and not any(row['status'] in {'resolver_gap', 'not_started'} for row in result['rejected']))
        domain = NativeTupleDomain(identity, names, tuple(rows), complete, source,
            hashlib.sha256(canonical([value.model_dump(mode='json') for value in observed]).encode()).hexdigest())
        snapshot = CandidateSnapshot(graph, native_tuples=domain)
        service = NativeCandidateService(self.store.recipe)
        page = service.candidates(command, country_id, snapshot, budget=16)
        candidates, sources = [], []
        for candidate in page.candidates:
            if not verify_candidate_witness(candidate, recipe, snapshot):
                raise ValueError('Native tuple Candidate Service witness changed')
            original, provenance = by_row[tuple(candidate.values[name] for name in names)]
            candidates.append(original)
            sources.append(dict(provenance, candidate_witness=witness_document(candidate),
                template_id=recipe.template_id, template_version=recipe.version,
                recipe_sha256=recipe.sha256, candidate_service='NativeCandidateService'))
        return dict(result, candidates=candidates, sources=sources, domain_status=page.status,
                    domain_complete=complete, service_gap=','.join(page.gaps))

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
