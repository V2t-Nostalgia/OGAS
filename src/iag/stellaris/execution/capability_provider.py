"""SDK capabilities on the existing Broker -> client -> game-thread path.

The incremental coordinator uses this provider too. It owns no native queue,
does not load modules, and never calls Execute or retries uncertain Posts.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from contextlib import contextmanager
from pathlib import Path

from .native_process import write_new
from .native_operations import (
    PhaseTwoOperator,
    UncertainEffect,
)
from .native_world import (
    ReadOnlyWorld, SCALAR_EFFECTS, OBJECT_COUNTRY_QUERY_TYPES, REFERENCE_ROLE_QUERY_TYPES,
)
from .native_sdk import (
    catalog_fingerprint,
)

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    NativeCapabilityContext,
    actor_binding_supports,
    actor_transport_supports,
    derived_actor_field,
    canonical,
    generated_capability,
)
from iag.stellaris.execution.native_runtime import (
    NativeValidationNotStarted,
    NativeRuntimeOutcome,
    NativeRuntimeResponse,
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


def verify_invocation_witness(candidate, recipe, snapshot, witness):
    from .native_candidates import native_candidate_bindings

    context, identity = candidate.context, snapshot.graph.identity
    if (candidate.command_name != witness.command or candidate.actor_country_id != witness.actor.reference
            or (context.build_id,context.sdk_fingerprint,context.world_identity,context.instance_id) !=
               (identity.build,identity.sdk,identity.world,identity.instance)):
        raise ValueError('Invocation witness belongs to another actor or native context')
    caller = {f.name:witness.values[f.name] for f in recipe.fields if f.source=='caller'}
    verified = native_candidate_bindings(witness,recipe,snapshot,caller_values=caller)

    def signature(binding):
        return (binding.field,binding.storage_kind,binding.value,binding.text_value,tuple(binding.reference_ids),
            binding.reference_type if binding.storage_kind in {'ref','reference_array'} else '')

    if sorted(map(signature,verified)) != sorted(map(signature,candidate.bindings)):
        raise ValueError('Invocation parameters differ from the exact relation witness')


def ownership_and_snapshot(world, candidate, *, parameter_witness=None):
    """Prove every ref, plus ownership where IsValid alone is insufficient."""
    country = candidate.actor_country_id
    world.refresh()
    fields = {b.field: b for b in candidate.bindings}
    if parameter_witness is not None:
        verify_invocation_witness(candidate,*parameter_witness)
        if any(b.reference_type in REFERENCE_ROLE_QUERY_TYPES or b.storage_kind=='definition_pointer'
               for b in candidate.bindings):
            world.check_reference_parameters(candidate.class_name,candidate.bindings,parameter_witness=parameter_witness)
    elif any(b.reference_type in REFERENCE_ROLE_QUERY_TYPES or b.storage_kind == 'definition_pointer'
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
        return (world.scalar_effect(candidate,parameter_witness=parameter_witness)
                if parameter_witness is not None else world.scalar_effect(candidate))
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


class NativeRuleRejected(ValueError):
    """A current tuple reached the native predicate and returned false."""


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
        self._native_read_grants = {}

    def attach_native_domain(self, provider):
        if (provider.store is not self.store or provider.client is not self.client):
            raise ValueError("Native Providers must share the existing store and client")
        self.native_domain_provider = provider

    def _read_grant(self, actor, operator, frame, directory):
        """Reuse only the read capability, never a cached state or IsValid result."""
        catalog = operator.catalog
        if (frame.get('world_identity') != self.context['world_identity']
                or frame.get('instance_id') != self.context['instance_id']
                or catalog.instance_id != self.context['instance_id']
                or catalog.build_id != self.sdk['build_id']
                or catalog.sdk_fingerprint != self.context['sdk_fingerprint']):
            raise ValueError('Read grant context differs from the current invocation')
        key = (self.context['pid'],self.context['start_ticks'],self.context['world_identity'],
               self.context['instance_id'],self.context['country_id'],actor,
               catalog.build_id,catalog.sdk_fingerprint)
        if key in self._native_read_grants:
            token, source = self._native_read_grants[key]
            write_new(directory/'grant-reused.json',{'source':source,'actor':actor,
                'world':frame['world_identity'],'instance':frame['instance_id'],
                'date':frame['game_date'],'read_only':True,'state_reused':False})
            return token
        token = secrets.token_hex(32)
        request = 'candidate-read-'+uuid.uuid4().hex
        write_new(directory/'grant-started.json',dict(request_id=request,actor=actor,frame=frame))
        result = self.client.bind_native_read(request_id=request,country_id=actor,
            controller_country_id=self.context['country_id'],catalog=catalog,
            expected_world=frame['world_identity'],expected_date=frame['game_date'],token=token)
        completed = directory/'grant-completed.json'
        write_new(completed,result)
        self._native_read_grants[key] = (token,str(completed))
        return token

    def candidate_snapshot(self, command, actor, operator, frame):
        """Read the recipe's native closure in one final game-thread snapshot.

        Prior graph batches supply selectors only. No historical candidate, raw
        object scan or process-offset membership query supplies this domain.
        """
        from .native_candidates import CandidateSnapshot, sdk_value_domains
        from .native_instances import InstanceSourceGap, witness_document
        from .native_object_state import NativeMemberDecoder
        from .native_relation_graph import capture_native_relation_graph

        recipe = self.store.recipe(command)
        if recipe is None:
            raise InstanceSourceGap('instantiation_gap:recipe_missing')
        if recipe.unresolved:
            raise InstanceSourceGap('instantiation_gap:recipe_unresolved:' + ';'.join(recipe.unresolved))
        schema = self.store.relation_schema(recipe.relation_schema_sha256)
        if schema is None:
            raise InstanceSourceGap('instantiation_gap:relation_schema_missing')
        if not owns_frozen_fixture(operator,frame):
            raise ValueError('Candidate graph requires the authorized frozen window')
        directory = self.output / ('candidate-snapshot-' + uuid.uuid4().hex)
        directory.mkdir(exist_ok=False)
        token = self._read_grant(actor,operator,frame,directory)
        paths = {}
        for field in recipe.fields:
            for constraint in field.constraints:
                for hop in constraint.hops:
                    paths.setdefault(hop.owner_class,set()).add(hop.token_path)
        if 'CCountry' not in paths:
            paths['CCountry'] = {d.token_path for d in schema.definitions if d.owner_class == 'CCountry'}
        if not paths['CCountry']:
            raise InstanceSourceGap('instantiation_gap:actor_serializer_missing')

        def request_id():
            request = 'candidate-graph-' + uuid.uuid4().hex
            write_new(directory/(request+'-started.json'),{'request_id':request,'actor':actor})
            return request

        def observed(request,batch):
            write_new(directory/(request+'-completed.json'),batch.model_dump(mode='json',by_alias=True))

        capture_revision = self._capture_revision()
        captured = capture_native_relation_graph(self.client,operator.catalog,schema,
            NativeMemberDecoder.from_sdk(self.sdk),actor=actor,world=frame['world_identity'],
            date=frame['game_date'],token=token,request_id=request_id,observe=observed,
            paths_by_type={kind:tuple(sorted(values)) for kind,values in paths.items()})
        write_new(directory/'snapshot.json',{'snapshot':witness_document(captured.graph.identity),
            'status':captured.status,'requests':captured.requests,'recipe_sha256':recipe.sha256,
            'unresolved_nodes':witness_document(captured.unresolved_nodes)})
        from .native_sdk import recovered_command_metadata
        metadata = recovered_command_metadata(self.sdk,command)
        after = operator.status()
        if self._frozen_frame(frame) != self._frozen_frame(after) or self._capture_revision() != capture_revision:
            raise ValueError('Candidate snapshot crossed a frozen state or capture boundary')
        return CandidateSnapshot(captured.graph,sdk_value_domains(recipe,metadata,captured.graph.identity,
            controls=self.world.reference_parameter_controls(metadata)),frozen_frame=self._frozen_frame(after),
            capture_revision=capture_revision,evidence_reference=str(directory/'snapshot.json'))

    @staticmethod
    def _frozen_frame(frame):
        return tuple(frame.get(k) for k in ('world_identity','instance_id','game_date','post_invocations','paused'))

    def _capture_revision(self):
        path = self.context.get('command_log')
        if not path:
            return None
        try:
            stat = Path(path).stat()
            return stat.st_ino,stat.st_size,stat.st_mtime_ns
        except OSError:
            return None

    def _check_parameter_witness(self, candidate, supplied, operator, state, directory):
        if supplied is None:
            return None
        from .native_instances import witness_document
        witness, snapshot = supplied
        recipe = self.store.recipe(candidate.command_name)
        if recipe is None:
            raise ValueError('instantiation_gap:recipe_missing')
        if (not owns_frozen_fixture(operator,state) or (snapshot.graph.identity.world,snapshot.graph.identity.instance,
                snapshot.graph.identity.date) != (state['world_identity'],state['instance_id'],state['game_date'])
                or snapshot.frozen_frame is not None and snapshot.frozen_frame != self._frozen_frame(state)
                or snapshot.capture_revision is not None and snapshot.capture_revision != self._capture_revision()):
            raise ValueError('Invocation snapshot is stale; regenerate the complete candidate')
        verify_invocation_witness(candidate,recipe,snapshot,witness)
        proof = (recipe,snapshot,witness)
        write_new(directory/'parameter-witness.json',{'candidate_id':candidate.candidate_id,
            'witness':witness_document(witness),'snapshot_source':snapshot.evidence_reference,
            'frame':state,'native_validity_reused':False})
        return proof

    def _current_parameter_witness(self, candidate, operator, state, directory):
        from .native_candidates import NativeCandidateService
        recipe = self.store.recipe(candidate.command_name)
        if recipe is None or recipe.unresolved:
            return None
        snapshot = self.candidate_snapshot(candidate.command_name,candidate.actor_country_id,operator,state)
        witness = NativeCandidateService(self.store.recipe).witness_for_bindings(
            candidate.command_name,candidate.actor_country_id,snapshot,candidate.bindings)
        return self._check_parameter_witness(candidate,(witness,snapshot),operator,operator.status(),directory)

    def research_parameter_sources(self, command, actor, operator, frame, *, cache=None):
        """Current native DB inputs for the service's explicit research fallback.

        This does not grant a recipe, relation, actor authority, or a legal
        candidate. Source responses are immutable and keep their individual ticks.
        """
        from .native_relation_graph import GraphIdentity
        if not owns_frozen_fixture(operator,frame):
            raise ValueError('Research parameter reads require an authorized frozen window')
        schema = self.store.relation_schema()
        if schema is None:
            raise ValueError('instantiation_gap:relation_schema_missing')
        from .native_sdk import recovered_command_metadata
        metadata = recovered_command_metadata(self.sdk,command)
        kinds = {'CCountry'} | {f['ref'] for f in metadata.get('population_fields',metadata['fields'])
                               if f['kind'] in {'ref','reference_array'} and f.get('ref')}
        directory = self.output/('research-domains-'+uuid.uuid4().hex)
        directory.mkdir(exist_ok=False)
        token = self._read_grant(actor,operator,frame,directory)
        cache = {} if cache is None else cache
        scope = tuple(frame.get(k) for k in ('world_identity','instance_id','game_date','post_invocations','paused'))
        results = {}
        for kind in sorted(kinds):
            if kind not in operator.catalog.native_reference_query_types:
                continue
            key = ('research_native_domain',self.sdk['build_id'],self.context['sdk_fingerprint'],actor,scope,kind)
            if key in cache:
                value, evidence = cache[key]
                write_new(directory/(kind+'-reused.json'),{'source':evidence,'scope':scope,'actor':actor})
            else:
                request = 'research-domain-'+uuid.uuid4().hex
                write_new(directory/(kind+'-started.json'),{'request_id':request,'frame':frame,'actor':actor})
                value = self.client.enumerate_native_references(request_id=request,country_id=actor,
                    catalog=operator.catalog,expected_world=frame['world_identity'],
                    expected_date=frame['game_date'],token=token,native_type=kind,
                    frozen=True,authorization='read_only')
                evidence = str(directory/(kind+'-completed.json'))
                write_new(Path(evidence),value.model_dump(mode='json',by_alias=True))
                cache[key] = value,evidence
            results[kind] = value
        scoped = {}
        from .native_sdk import field_layout
        for field in metadata.get('population_fields',metadata['fields']):
            bindings = [b for b in self.sdk.get('scoped_id_bindings',())
                if b['command_class']==metadata['class']
                and b['field_offset']==field_layout(field,self.sdk['platform'])[1]]
            if not bindings:
                continue
            if len(bindings)!=1:
                raise ValueError('Scoped parameter has ambiguous generated membership recipes')
            if not getattr(operator.catalog,'native_scoped_parameter_queries',False):
                continue
            name = field['name']
            key = ('research_scoped_domain',self.context['sdk_fingerprint'],actor,scope,command,name)
            if key in cache:
                value,evidence = cache[key]
                write_new(directory/(name+'-scoped-reused.json'),{'source':evidence,'scope':scope,'actor':actor})
            else:
                request = 'scoped-domain-'+uuid.uuid4().hex
                write_new(directory/(name+'-scoped-started.json'),{'request_id':request,'frame':frame,'actor':actor})
                value = self.client.scoped_native_parameters(request_id=request,country_id=actor,
                    catalog=operator.catalog,expected_world=frame['world_identity'],
                    expected_date=frame['game_date'],token=token,command=command,field=name)
                evidence = str(directory/(name+'-scoped-completed.json'))
                write_new(Path(evidence),value.model_dump(mode='json',by_alias=True))
                cache[key] = value,evidence
            scoped[name] = value
        after = operator.status()
        if scope != tuple(after.get(k) for k in ('world_identity','instance_id','game_date','post_invocations','paused')):
            raise ValueError('Research parameter reads crossed a frozen world/date/Post boundary')
        countries = results.get('CCountry')
        if countries is None or actor not in countries.references:
            raise ValueError('Research actor is absent from the current typed Country database')
        identity = GraphIdentity(frame['world_identity'],frame['instance_id'],frame['game_date'],countries.tick,
            self.sdk['build_id'],self.context['sdk_fingerprint'],schema.sha256)
        write_new(directory/'sources.json',{'command':command,'actor':actor,'frame':frame,'after':after,
            'source_files':[str(path) for path in sorted(directory.glob('*-completed.json'))],
            'semantics':'independent current DB inputs; relation_unknown; not an NRG or execution permit'})
        return identity,results,self.world.reference_parameter_controls(metadata),scoped

    def learn_candidate_recipe(self, candidate, validation, operator, evidence_reference, *, cache=None):
        """Consume native-positive tuples as generic relation evidence, never replay them."""
        from .native_candidates import RelationExample, project_relation_example, recipe_inference_paths
        from .native_instances import witness_document
        from .native_object_state import NativeMemberDecoder
        from .native_relation_graph import NativeNode, capture_native_relation_graph

        schema = self.store.relation_schema()
        if schema is None:
            return {'status':'recipe_missing','reason':'relation_schema_missing'}
        if (candidate.context != self.store.context or validation.native_is_valid is not True
                or validation.world_identity != self.context['world_identity']
                or validation.instance_id != self.context['instance_id']
                or validation.sdk_fingerprint != self.context['sdk_fingerprint']
                or validation.command_name != candidate.command_name
                or validation.country_id != candidate.actor_country_id
                or validation.bindings != candidate.bindings or validation.fixture_paused is not True):
            raise ValueError('Recipe learning requires the exact current positive tuple')
        frame = operator.status()
        if (not owns_frozen_fixture(operator,frame) or frame['game_date'] != validation.game_date_before
                or frame['game_date'] != validation.game_date_after):
            raise ValueError('Recipe learning observation crossed the validation window')
        from .native_sdk import recovered_command_metadata
        command = recovered_command_metadata(self.sdk,candidate.command_name)
        fields = command.get('population_fields',command['fields'])
        if {f['name'] for f in fields} != {b.field for b in candidate.bindings}:
            return {'status':'recipe_unresolved','reason':'positive_parameters_do_not_match_sdk_fields'}
        paths = recipe_inference_paths(schema,{b.reference_type for b in candidate.bindings
            if b.storage_kind in {'ref','reference_array'}})
        if not paths:
            return {'status':'recipe_unresolved','reason':'native_actor_paths_not_recovered'}
        directory = self.output/('recipe-observation-'+uuid.uuid4().hex)
        directory.mkdir(exist_ok=False)
        token = self._read_grant(candidate.actor_country_id,operator,frame,directory)

        def request_id():
            request = 'recipe-graph-'+uuid.uuid4().hex
            write_new(directory/(request+'-started.json'),{'request_id':request,'actor':candidate.actor_country_id})
            return request

        def observed(request,batch):
            write_new(directory/(request+'-completed.json'),batch.model_dump(mode='json',by_alias=True))

        def capture_revision():
            path = self.context.get('command_log')
            if not path:
                return None
            try:
                stat = Path(path).stat()
                return stat.st_ino,stat.st_size,stat.st_mtime_ns
            except OSError:
                return None

        before_capture = capture_revision()
        key = (self.context['pid'],self.context['start_ticks'],candidate.actor_country_id,
            self.sdk['build_id'],self.context['sdk_fingerprint'],schema.sha256,
            tuple(frame.get(k) for k in ('world_identity','instance_id','game_date','post_invocations','paused')),
            before_capture,tuple(sorted((kind,tuple(values)) for kind,values in paths.items())))
        snapshots = cache.setdefault('recipe_graph_snapshots',{}) if cache is not None and before_capture is not None else {}
        reused = key in snapshots
        if reused:
            captured, source_directory = snapshots[key]
            write_new(directory/'graph-reused.json',{'source':source_directory,
                'snapshot':witness_document(captured.graph.identity),'frozen_frame':frame,
                'capture_revision':before_capture,'native_validity_reused':False})
        else:
            captured = capture_native_relation_graph(self.client,operator.catalog,schema,
                NativeMemberDecoder.from_sdk(self.sdk),actor=candidate.actor_country_id,
                world=frame['world_identity'],date=frame['game_date'],token=token,
                request_id=request_id,observe=observed,paths_by_type=paths)
            source_directory = str(directory)
        after = operator.status()
        if (any(frame.get(k) != after.get(k) for k in ('world_identity','instance_id','game_date','post_invocations','paused'))
                or before_capture is not None and capture_revision() != before_capture):
            raise ValueError('Recipe evidence changed world/date/Post boundary')
        if not reused and cache is not None and before_capture is not None:
            snapshots[key] = captured,source_directory
            while len(snapshots) > 8:
                snapshots.pop(next(iter(snapshots)))
        values = {}
        for binding in candidate.bindings:
            values[binding.field] = (NativeNode(binding.reference_type,binding.value) if binding.storage_kind=='ref'
                else tuple(NativeNode(binding.reference_type,r) for r in binding.reference_ids)
                if binding.storage_kind=='reference_array' else binding.text_value if binding.storage_kind in
                {'string','native_text_value','definition_pointer'} else bool(binding.value)
                if binding.storage_kind=='bool' else binding.value)
        observation = {'candidate_id':candidate.candidate_id,'positive_evidence':str(evidence_reference),
            'validation':validation.model_dump(mode='json'),'snapshot':witness_document(captured.graph.identity),
            'requests':captured.requests,'capture_status':captured.status,'before':frame,'after':after,
            'values':witness_document(values),'native_validity_reused_for_execution':False,
            'graph_reused':reused,'graph_source':source_directory,'capture_revision':before_capture}
        write_new(directory/'observation.json',observation)
        digest = hashlib.sha256(canonical(observation).encode()).hexdigest()
        example = RelationExample(command=candidate.command_name,graph=captured.graph,
            observation_snapshot=captured.graph.identity,values=values,
            evidence_reference=str(directory/'observation.json'),evidence_sha256=digest,source='native_true')
        projection = project_relation_example(command,schema,example,
            actor_field=None if derived_actor_field(candidate.actor_field) else candidate.actor_field)
        write_new(directory/'path-observation.json',projection.model_dump(mode='json'))
        recipe = self.store.record_recipe_observation(projection,command,schema)
        write_new(directory/'recipe.json',recipe.model_dump(mode='json'))
        return {'status':'recipe_unresolved' if recipe.unresolved else 'recipe_recovered',
            'template_id':recipe.template_id,'version':recipe.version,'sha256':recipe.sha256,
            'unresolved':list(recipe.unresolved),'source':str(directory/'observation.json')}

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
        incident = self.store.execution_quarantines().get(self.store.variant_identity(candidate))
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
        if candidate.construction_source not in {'layout_population', 'native_domain'}:
            return 'Mapped Runtime has no production transport for construction strategy: ' + candidate.construction_source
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

    def submission_actor_domain(self, operator=None):
        """Complete current native Country domain, never a Python prefix scan."""
        operator = operator or self._operator
        if operator is None:
            raise ValueError('Actor enumeration requires the current invocation operator')
        frame = operator.status()
        if not owns_frozen_fixture(operator, frame):
            raise ValueError('Actor enumeration requires the authorized frozen window')
        directory = self.output / ('actor-domain-' + uuid.uuid4().hex)
        directory.mkdir(exist_ok=False)
        actor = self.context['country_id']
        token = self._read_grant(actor,operator,frame,directory)
        request = 'actor-domain-' + uuid.uuid4().hex
        write_new(directory/'scan-started.json',dict(request_id=request,actor=actor,frame=frame))
        domain = self.client.enumerate_native_references(request_id=request,country_id=actor,catalog=operator.catalog,
            expected_world=frame['world_identity'],expected_date=frame['game_date'],token=token,
            native_type='CCountry',time_budget_us=2_000_000)
        write_new(directory/'scan-completed.json',domain.model_dump(mode='json',by_alias=True))
        if not domain.complete:
            raise ValueError('instantiation_gap:domain_incomplete:'+domain.stop_reason)
        return tuple(country for country in domain.references if self.can_submit_actor(country))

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

    def _bind_target(self, *, action_type, country_id, target):
        """Bind inputs and retain all admission gates, without a native call."""
        if self.native_suspended:
            raise ValueError("Native operations isolated")
        if type(country_id) is not int or not 0 <= country_id < 0xFFFFFFFF:
            raise ValueError("Invalid actor reference")
        templates = [
            c for _, c in self.store.contracts() if c.tool.action_type == action_type
        ]
        if not templates:
            raise ValueError("No recovered contract with native evidence")
        failures = []
        for template in sorted(templates, key=self.store.variant_order):
            try:
                return self._bind_variant(template, country_id=country_id, target=target)
            except ValueError as error:
                failures.append(str(error))
        raise ValueError("No recovered variant covers this tuple: " + "; ".join(dict.fromkeys(failures)))

    def _bind_variant(self, template, *, country_id, target):
        if self.store.variant_identity(template) in self.store.execution_quarantines():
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
            return None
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
        # Binding an existing variant must not re-infer an alias from today's
        # parameter values. Hidden fields stay fixed; exposed fields were
        # checked against this variant's schema above.
        candidate = candidate.model_copy(update={
            "tool": template.tool, "scope": template.scope,
            "parameter_fields": template.parameter_fields, "target": dict(target),
        })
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
        return candidate

    def _accept_preparation(self, candidate, result):
        try:
            self.store.validated(candidate, result)
        except ValueError:
            if result.status == "call_exception":
                self.native_suspended = True
                raise UncertainEffect("Native exception during parameter preparation") from None
            if result.native_is_valid is not False:
                raise
            self.store.mark_gap(candidate.candidate_id,
                "Current native rules rejected new parameters: " + result.reason)
            raise NativeRuleRejected("New parameters rejected by current native rules: " +
                (result.native_reason or result.reason)) from None
        return self.store.get(candidate.candidate_id)

    def prepare_many(self, *, action_type, country_id, targets, operator, parameter_witnesses=None):
        """One frozen page, with native validations pipelined but never Posts.

        Local parameter binding, relation reads, Store changes and evidence
        writes remain sequential. Only independent native queries overlap.
        """
        if not 1 <= len(targets) <= 16:
            raise ValueError("Invalid candidate page size")
        if parameter_witnesses is not None and len(parameter_witnesses) != len(targets):
            raise ValueError('Witness count differs from the candidate page')
        state = operator.status()
        if not state['paused'] or not owns_frozen_fixture(operator, state):
            raise ValueError("Candidate page requires an owned frozen window")
        rows, results, requests = [], [None] * len(targets), []
        for index, target in enumerate(targets):
            try:
                candidate = self._bind_target(action_type=action_type, country_id=country_id, target=target)
                if candidate is None:
                    results[index] = self.prepare(action_type=action_type, country_id=country_id,
                        target=target, operator=operator)
                    continue
                directory = self.output / ('prepare-' + uuid.uuid4().hex)
                directory.mkdir(mode=0o700, exist_ok=False)
                proof = self._check_parameter_witness(candidate,
                    parameter_witnesses[index] if parameter_witnesses is not None else None,
                    operator,state,directory)
                ownership_and_snapshot(self.world,candidate,parameter_witness=proof)
                request = dict(request_id='capability-prepare-' + uuid.uuid4().hex,
                    command_name=candidate.command_name, expected_world=candidate.context.world_identity,
                    expected_date=state['game_date'], candidate_identity=candidate.candidate_id,
                    bindings=candidate.bindings, country_id=country_id)
                write_new(directory / 'native-started.json', {
                    'request_id': request['request_id'], 'command': candidate.command_name,
                    'candidate_id': candidate.candidate_id, 'world_identity': state['world_identity'],
                    'game_date': state['game_date'], 'actor_country_id': country_id,
                    'bindings': [b.model_dump(mode='json') for b in candidate.bindings], 'submitted': False})
                requests.append(request)
                rows.append((index, candidate, directory))
            except ValueError as error:
                results[index] = error
        if requests:
            try:
                answers = self.client.validate_constraint_candidates(catalog=operator.catalog, requests=tuple(requests))
            except Exception as error:
                # Preflight failures prove no send. Other failures do not let
                # us infer which requests reached the Runtime.
                answers = (error,) * len(requests)
            for (index, candidate, directory), request, answer in zip(rows, requests, answers, strict=True):
                if isinstance(answer, NativeValidationNotStarted):
                    write_new(directory / 'native-completed.json', {'request_id': request['request_id'],
                        'result': {'status': 'not_started', 'reason': str(answer), 'native_is_valid': None},
                        'submitted': False, 'native_request_sent': answer.request_sent,
                        'native_non_execution_evidence': answer.evidence})
                    results[index] = answer
                    continue
                if isinstance(answer, Exception):
                    self.native_suspended = True
                    write_new(directory / 'native-uncertain.json', {'request_id': request['request_id'],
                        'detail': str(answer), 'submitted': False, 'replay_permitted': False})
                    results[index] = answer
                    continue
                payload = answer.model_dump(mode='json')
                write_new(directory / 'native-validation.json', payload)
                write_new(directory / 'native-completed.json', {'request_id': request['request_id'], 'result': payload})
                try:
                    results[index] = self._accept_preparation(candidate, answer)
                except (ValueError, UncertainEffect) as error:
                    results[index] = error
        return results

    def prepare(self, *, action_type, country_id, target, operator=None, parameter_witness=None):
        """Bind and validate the NEW tuple, never reuse historical legality."""
        candidate = self._bind_target(action_type=action_type, country_id=country_id, target=target)
        if candidate is None:
            return self.native_domain_provider.prepare(action_type=action_type, country_id=country_id, target=target)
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
            proof = self._check_parameter_witness(candidate,parameter_witness,op,state,directory)
            ownership_and_snapshot(self.world,candidate,parameter_witness=proof)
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
            return self._accept_preparation(candidate, result)
        except NativeValidationNotStarted as error:
            if native_started:
                write_new(directory / 'native-completed.json', {'request_id': native_request_id,
                    'result': {'status':'not_started','reason':str(error),'native_is_valid':None},
                    'native_request_sent':error.request_sent,'native_non_execution_evidence':error.evidence})
            raise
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
            parameter_proof = self._current_parameter_witness(candidate,op,before,directory)
            baseline = ownership_and_snapshot(self.world,candidate,parameter_witness=parameter_proof)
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
            if parameter_proof is not None:
                recipe,snapshot,witness = parameter_proof
                current = op.status()
                if (snapshot.frozen_frame is not None and self._frozen_frame(current) != snapshot.frozen_frame
                        or snapshot.capture_revision is not None and self._capture_revision() != snapshot.capture_revision):
                    raise ValueError('Invocation snapshot changed during native validation; regenerate before Post')
                verify_invocation_witness(candidate,recipe,snapshot,witness)
            if ownership_and_snapshot(self.world,candidate,parameter_witness=parameter_proof) != baseline:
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
                "parameter_witness": str(directory/'parameter-witness.json') if parameter_proof is not None else None,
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
                from .native_process import check_process
                from .native_process import SessionChanged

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
        if 'executable' in self.context:
            from .native_process import check_process, SessionChanged
            try:
                check_process(self.context)
            except SessionChanged as error:
                self.native_suspended = True
                self._quarantine_lost_dispatch(candidate, pending['request_id'], error)
                return None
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

        try:
            reconciled = operator.reconcile(receipt, query)
        except Exception as error:
            self.native_suspended = True
            self._quarantine_lost_dispatch(candidate, pending['request_id'], error)
            raise
        if receipt.get("effect_query") is True:
            reconciled["after"] = receipt["after"]
            reconciled["effect_observation_source"] = "original_frozen_native_state"
        return self.store.finish(pending["request_id"], candidate, reconciled)

    def _quarantine_lost_dispatch(self, candidate, request_id, error):
        """Cover Post return through the first dispatcher pass, not only Post."""
        from .native_process import check_process, SessionChanged

        if 'executable' not in self.context:
            return
        if self.store.variant_identity(candidate) in self.store.execution_quarantines():
            return
        try:
            check_process(self.context)
        except SessionChanged as identity_error:
            path = self.output / ('lost-dispatch-' + uuid.uuid4().hex + '.json')
            write_new(path, {'request_id': request_id, 'candidate_id': candidate.candidate_id,
                'context': candidate.context.model_dump(mode='json'), 'failure': str(error),
                'identity_failure': str(identity_error), 'window': 'Post_through_first_dispatch_pass',
                'retry_permitted': False})
            self.store.quarantine_execution(candidate,
                reason='Native session lost between Post and first verified dispatch; incident review required',
                source=path, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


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
