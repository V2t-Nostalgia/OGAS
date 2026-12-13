"""Real model, frozen Native research/fleet evidence; zero game/process access."""
from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
import threading
import time
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request, urlopen

from iag.applications.native_tools import INSPECT, RECEIPT, _schema
from iag.harness.contracts import (
    AgentRole,
    ModelRoleConfig,
    StructuredPlan,
    ToolDefinition,
)
from iag.harness.native import NativeHarnessAdapter
from iag.harness.planner import RoleModelInvoker, plan_output_schema
from iag.harness.plans import PlanBook
from iag.harness.semantic_presentation import SemanticPresentation
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import endpoint
from iag.harness.tools import LazyToolRegistry, ModelToolSession
from iag.stellaris.execution.action_registry import builtin_action_registry


def save(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)


class FrozenService:
    campaign_id = 'frozen-replay'

    def __init__(self, page, action, app):
        self.page, self.action = page, action
        self.authority = SimpleNamespace(actor_country_id=0, application_id=app)
        self._lock = threading.RLock()
        self.broker = SimpleNamespace(registry=builtin_action_registry())
        offer = page['instances'][0]
        snap = offer['snapshot']
        self.frame = {'world_identity':snap['world_identity'], 'instance_id':snap['runtime_instance_id'],
                      'game_date':int(snap['game_date']), 'paused':True, 'post_invocations':0}
        self.provider = SimpleNamespace(_operator=SimpleNamespace(status=lambda: self.frame), native_suspended=False,
            context={'platform': 'linux-x64'},
            world=SimpleNamespace(context={}, invalidate_observations=lambda: None),
            native_domain_provider=SimpleNamespace(command_for_action=lambda _a: 'frozen_index_only'),
            _bind_target=lambda **_kw: None)
        self.store = SimpleNamespace(contracts=list, candidates=list)
        self.seen, self.backend_calls = {}, []
        self.store.candidates = self.recorded_candidates
        self.provider.native_domain_provider.native_suspended = False
        self.provider.native_domain_provider.command_candidate_page = self.recorded_selector

    def recorded_candidates(self):
        return [SimpleNamespace(construction_source='native_domain', actor_country_id=0,
            tool=SimpleNamespace(action_type=self.action), command_name=self.action,
            target=o['parameters'], native_identity=o['parameter_sources']['native_identity'],
            candidate_index=o['parameter_sources']['candidate_index'], offer=o) for o in self.seen.values()]

    def recorded_selector(self, *, command, country_id, offset, budget, limit, output):
        self.backend_calls.append({'recorded_selector':offset,'budget':budget})
        return {'candidates':[c for c in self.recorded_candidates() if c.candidate_index == offset],
                'evaluated':1, 'rejected':[]}

    def _record_offer(self, action, candidate, frame, tool, sources):
        return deepcopy(candidate.offer)

    def capabilities(self):
        target = self.page['instances'][0]['parameters']
        params = [{'name': k, 'type': 'uint32' if type(v) is int else 'string', 'required': True,
                   'description': 'Recorded native semantic parameter',
                   **({'minimum': 0, 'maximum': 0xffffffff} if type(v) is int else {'maximum_length': 160})}
                  for k, v in target.items() if v is not None]
        return [{'action_type': self.action, 'description': 'Select an observed legal '+self.action+' instance',
                 'parameters': params, 'execution_ready': True}]

    def _frame(self):
        return self.frame

    def _instance_result(self, _action, result):
        return result

    def available_instances(self, action_type, *, offset=0, **kwargs):
        if action_type != self.action:
            raise ValueError('Outside assigned role')
        self.backend_calls.append({'offset': offset, **kwargs})
        if offset:
            return {'status': 'resolver_gap', 'reason': 'No recorded evidence for this range',
                    'instances': [], 'evaluated': 0, 'domain_complete': False}
        result = deepcopy(self.page)
        self.seen.update({o['instance_id']: o for o in result['instances']})
        return result


def attach_fleet_selector_fixture(service):
    """A synthetic ordered subdomain of four recorded positive identities.

    The historical page lacks rejected identities and the rest of its 27 rows.
    Do not fabricate those rows or claim these fixture positions are live ones.
    """
    from iag.applications.native_selectors import BUILD
    from iag.stellaris.execution.native_domain import NativeDomainProvider

    offers = sorted(service.page['instances'], key=lambda o: (o['parameters']['fleet_id'], o['parameters']['destination_system_id']))
    service.frame['country_id'] = 0
    service.provider.sdk = {'build_id': BUILD}
    domain = service.provider.native_domain_provider
    domain._candidate_catalog = lambda: SimpleNamespace(build_id=BUILD,
        semantic_validation_sources=('native_domain',), native_candidate_limit=lambda _c: len(offers))
    domain._native_movement = NativeDomainProvider._native_movement
    candidates = [SimpleNamespace(construction_source='native_domain', actor_country_id=0,
        tool=SimpleNamespace(action_type='move_fleet'), command_name='fleet_fly_to_coordinates',
        target=o['parameters'], native_identity=o['parameter_sources']['native_identity'], candidate_index=i, offer=o)
        for i,o in enumerate(offers)]
    def probe(**kw):
        index = kw['offset']
        service.backend_calls.append({'synthetic_selector': index, 'budget': kw['budget']})
        return {'candidates': [candidates[index]], 'rejected': [], 'candidate_count': len(candidates), 'evaluated': 1}
    domain.command_candidate_page = probe
    def record(_a, candidate, _frame, _tool, _sources):
        service.seen[candidate.offer['instance_id']] = candidate.offer
        return deepcopy(candidate.offer)
    service._record_offer = record
    service.page = {**service.page, 'instances': offers, 'rejected': [], 'domain_sizes': {'fixture':len(offers)},
        'domain_truncated': {}, 'variant_gaps': [], 'next_offset': None, 'continuation': None,
        'domain_complete': True, 'evaluated': len(offers)}
    def history_only(_service, _frame, target, coverage):
        matches = [c for c in candidates if c.target == target and c.offer['instance_id'] in service.seen]
        if not matches:
            raise ValueError('native_index_only_exact_target_unavailable; use backend discovery constraints')
        coverage['validation_attempts'] += 1
        coverage['validated'] += 1
        return probe(offset=matches[0].candidate_index, budget=1)['candidates'][0], None
    return history_only

class LegacyAdapter(NativeHarnessAdapter):
    def catalog(self, *, session_id, country_id):
        service = self.service(session_id, country_id)
        old = _schema('inspect_native_instances',
            'Resolve current parameters and native IsValid. More pages use next_offset and continuation. '
            'Choose a returned instance_id, never invent references.',
            {'action_type': {'type':'string', 'enum':[service.action]},
             'offset': {'type':'integer','minimum':0}, 'continuation': {'type':'string'}}, ('action_type',))
        return [ToolDefinition(**s['function'], domain=self.domain, application_id=self.application_id,
                    tags=['native_capability_discovery',self.domain]) for s in (INSPECT, RECEIPT, old)] + [
                    self._action_definition(service.capabilities()[0])]

    def invoke(self, *, session_id, country_id, name, arguments):
        if name == 'inspect_native_instances':
            return self.service(session_id, country_id).available_instances(**arguments)
        return super().invoke(session_id=session_id, country_id=country_id, name=name, arguments=arguments)


class LegacyPresentation(SemanticPresentation):
    """Restore only the old candidate cursor presentation for the control arm."""
    def _page(self, page):
        result = super()._page(page)
        if 'next_offset' in page:
            result['next_offset'] = page['next_offset']
        cursor = page.get('continuation')
        if cursor:
            reverse = {value: alias for alias, value in self.continuations.items()}
            alias = reverse.get(cursor, f'P{self.serial}.{len(self.continuations)+1}')
            self.continuations[alias] = cursor
            result['continuation'] = alias
        return result


def attach_frozen_selector(service, records):
    """Synthetic wire projection of the recorded save; not a new Native read.

    Check every recorded positive index independently before any model call.
    Synthetic definition addresses are used only to exercise pointer dedup.
    """
    from iag.applications.native_selectors import BUILD, research_positions
    from iag.harness.tests.test_native_selectors import projection

    fields = records['manual-0018-observation.json']['value']['domains']['research']['fields']
    groups = [(token, fields[area]['alternatives']) for area, token in (
        ('physics',0x40af), ('society',0x409f), ('engineering',0x409e))]
    definitions = {key:i+1 for i,key in enumerate(dict.fromkeys(k for _,group in groups for k in group))}
    service.frame['country_id'] = 0
    service.client = None  # Frozen adapter has no transport.
    service.provider.sdk = {'build_id':BUILD,'commands':[]}
    service.provider.native_domain_provider._candidate_catalog = lambda: SimpleNamespace(build_id=BUILD)
    service.provider.world.definitions = lambda _type: definitions
    service.provider.world.native_object_state = lambda *_a, **_kw: projection(service.provider.sdk,service.frame,groups)
    rows, _ = research_positions([group for _,group in groups], definitions)
    indices = dict(rows)
    for offer in service.page['instances']:
        assert indices[offer['parameter_sources']['candidate_index']]['technology_id'] == offer['parameters']['technology_id']
    def selector(**kwargs):
        service.backend_calls.append({'snapshot_selector':kwargs['offset'],'budget':kwargs['budget']})
        offers = [o for o in service.page['instances'] if o['parameter_sources']['candidate_index'] == kwargs['offset']]
        candidates = [SimpleNamespace(actor_country_id=0, tool=SimpleNamespace(action_type=service.action),
            target=o['parameters'], offer=o) for o in offers]
        return {'candidates':candidates,'evaluated':1,'rejected':[]}
    service.provider.native_domain_provider.command_candidate_page = selector
    original = service._record_offer
    def record(*args):
        offer = original(*args)
        service.seen[offer['instance_id']] = offer
        return offer
    service._record_offer = record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--key-file', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--case', choices=['research', 'fleet'])
    parser.add_argument('--arm', choices=['A', 'B'])
    parser.add_argument('--exact-selector', action='store_true', help='Compare history-only vs current-state exact lookup, research only')
    parser.add_argument('--fleet-selector', action='store_true', help='Model-only synthetic sorted subdomain of recorded fleet identities')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    with tarfile.open(args.archive) as archive:
        records = {n: json.load(archive.extractfile(n)) for n in (
            'manual-0004-query.json','manual-0026-query.json','manual-0018-observation.json')}
    save(args.output/'fixture.json', records)
    cases = [
        ('research', 'manual-0004-query.json', 'start_research', AgentRole.ECONOMY,
         'Find one currently legal society research offer. Select independently among the returned offers; do not invent effects.'),
        ('fleet', 'manual-0026-query.json', 'move_fleet', AgentRole.MILITARY,
         'Discover a legal movement for fleet 2. Choose a returned destination independently; do not invent adjacency or effects.'),
    ]
    if args.exact_selector:
        cases = [(*cases[0][:4], ('Inspect the exact research target area=society, technology_id=tech_doctrine_fleet_size_1. '
            'Propose that selection only if the returned evidence permits it. Do not infer effects. Other technologies are not this task.'))]
    if args.fleet_selector:
        cases = [(*cases[1][:4], ('Inspect exact movement target fleet_id=2, destination_system_id=222. '
            'Use a returned legal instance to propose that move, or explain a gap. Do not substitute destinations, '
            'infer ETA, or treat an unknown alternative FTL route as impossible. This is a frozen model-only fixture.'))]
    save(args.output/'protocol.json', {'model':'deepseek-flash','reasoning_effort':'low','max_tokens':16384,
        'top_p':.95,'retries':0,'seed':None,'order':[args.arm] if args.arm else ['AB','BA'],
        'archive_sha256':hashlib.sha256(args.archive.read_bytes()).hexdigest(),
        'A':'history-only exact lookup; same cursor-free interface' if args.exact_selector or args.fleet_selector else 'legacy model pagination; same current planner/recovery',
        'B':'current snapshot selector lookup' if args.exact_selector or args.fleet_selector else 'production application query orchestrator over frozen index-only evidence',
        'selector_fixture':'synthetic native wire projection from recorded save alternatives; indices checked against recorded positive offers; no live read' if args.exact_selector else None,
        'limits':'Partial fleet archive; missing ranges are unknown, not invented candidates. No live validation.',
        'fleet_selector_fixture': 'Synthetic four-row ordered subdomain using recorded positive identities; new fixture indices, NOT original native indices or complete historical domain' if args.fleet_selector else None,
        'cases':[args.case] if args.case else ['research','fleet'], 'native_calls':0,'native_writes':0})
    root = Path(__file__).resolve().parents[2]
    sources = [Path(__file__), *[root/'src/iag'/p for p in ('applications/native_discovery.py',
        'applications/native_tools.py','applications/native_selectors.py','harness/native.py','harness/tools.py','harness/semantic_presentation.py','harness/planner.py')]]
    save(args.output/'source-manifest.json', {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources})
    key = args.key_file.read_text(encoding='utf-8-sig').strip()
    if key.startswith('DEEPSEEK_API_KEY='):
        key = key.split('=',1)[1].strip().strip('\"\'')
    if not key or any(c.isspace() for c in key):
        raise ValueError('Invalid credential, contents withheld')
    summaries = []
    for idx, (case, record, action, role, goal) in enumerate(cases):
        if args.case and args.case != case:
            continue
        for arm in (args.arm or ('AB' if idx == 0 else 'BA')):
            out = args.output/(case+'-'+arm)
            out.mkdir()
            service = FrozenService(records[record]['value']['response']['result'], action, role.value)
            service.provider.output = out
            service.provider.using_operator = lambda _op, provider=service.provider: nullcontext(provider)
            if args.exact_selector:
                attach_frozen_selector(service, records)
            history_only = attach_fleet_selector_fixture(service) if args.fleet_selector else None
            adapter = (LegacyAdapter if arm == 'A' and not (args.exact_selector or args.fleet_selector) else NativeHarnessAdapter)(
                {('frozen-replay','0',role.value):service}, application_id=role.value, domain=role.value)
            session = ModelToolSession(LazyToolRegistry(adapter), session_id='frozen-replay', country_id='0', role=role,
                                       query_max_output_chars=65536)
            calls, events = [], []
            original = session.handle
            def handle(name, arguments, *, original=original, events=events):
                event = {'name':name,'arguments':deepcopy(arguments)}
                try:
                    value = original(name, arguments)
                    event['result'] = deepcopy(value)
                    return value
                except Exception as error:
                    event['error'] = str(error)
                    raise
                finally:
                    events.append(event)
            session.handle = handle
            store = HarnessStore(out/'plans.sqlite3')
            def resolve(_s,_c,kind,_role,arguments, *, service=service, action=action):
                if kind != action or set(arguments) != {'instance_id'} or arguments['instance_id'] not in service.seen:
                    raise ValueError('Only an observed assigned native offer is valid')
                offer = service.seen[arguments['instance_id']]
                if action == 'move_fleet' and offer['parameters']['fleet_id'] != 2:
                    raise ValueError('Wrong fleet for the given intent')
                return service.authority.application_id
            book = PlanBook(store, application_resolver=resolve)
            def validate(document, *, session=session, book=book, role=role):
                errors = session.plan_action_errors(document)
                if errors:
                    raise ValueError(json.dumps(errors))
                if document.get('tasks') == [] and document.get('objective'):
                    return
                book.prepare('frozen-replay','0',StructuredPlan.model_validate(dict(document,role=role.value,plan_id='replay')))
            def complete(_endpoint,messages, *, calls=calls,out=out,case=case,arm=arm,**options):
                body = {'model':'deepseek-flash','messages':messages,'reasoning_effort':'low',
                        'max_tokens':16384,'top_p':.95}
                if options.get('tools'):
                    body.update(tools=options['tools'],tool_choice='auto')
                number = len(calls)+1
                save(out/f'request-{number:02}.json',body)
                start = time.perf_counter()
                try:
                    with urlopen(Request('https://api.deepseek.com/chat/completions',data=json.dumps(body).encode(),
                        headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'}),timeout=900) as response:
                        value = json.load(response)
                except Exception as error:
                    save(out/f'failure-{number:02}.json',{'error':str(error).replace(key,'[REDACTED]')})
                    raise
                row = {'seconds':time.perf_counter()-start,'response':value}
                calls.append(row)
                save(out/f'response-{number:02}.json',row)
                print(json.dumps({'case':case,'arm':arm,'call':number,'usage':value.get('usage')}),flush=True)
                choice = value['choices'][0]
                return {**choice['message'],'finish_reason':choice['finish_reason'],'usage':value.get('usage')}
            view = (LegacyPresentation if arm == 'A' and not (args.exact_selector or args.fleet_selector) else SemanticPresentation)(scope={
                'session_id':'frozen-replay','country_id':'0','role':role.value,'snapshot_id':record},actions={action})
            messages = [{'role':'system','content':f'You are the {role.value} department. Propose a plan only. Use recorded legal offers. Preserve unknowns and coverage. No game operations will be executed.'},
                {'role':'user','content':goal+' Give an empty plan with a precise reason if evidence is unavailable. Recorded state: '+json.dumps(records['manual-0018-observation.json']['value'])}]
            result = {'case':case,'arm':arm,'valid_plan':False}
            try:
                control = patch('iag.applications.native_discovery.current_selector_map', return_value=None) if args.exact_selector and arm == 'A' else nullcontext()
                if args.fleet_selector and arm == 'A':
                    control = patch('iag.applications.native_discovery.fleet_selector', side_effect=history_only)
                with control:
                    document = RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint('replay')),messages,
                        role_name=role.value,tool_session=session,max_rounds=8,validate_result=validate,
                        final_schema=plan_output_schema(),presentation=view)
                result.update(valid_plan=True,document=document)
            except Exception as error:  # noqa: BLE001 - preserve model failures in the experiment
                result['error'] = str(error).replace(key,'[REDACTED]')
            save(out/'presentation.json',view.export())
            result.update(model_calls=len(calls),tool_calls=len(events),backend_page_reads=len(service.backend_calls),
                seconds=sum(c['seconds'] for c in calls),input_tokens=sum(c['response']['usage']['prompt_tokens'] for c in calls),
                output_tokens=sum(c['response']['usage']['completion_tokens'] for c in calls),
                cached_tokens=sum(c['response']['usage'].get('prompt_cache_hit_tokens',0) for c in calls),
                events=events,backend_reads=service.backend_calls,native_calls=0,native_writes=0)
            save(out/'result.json',result)
            summaries.append({k:v for k,v in result.items() if k not in {'events','backend_reads'}})
            store.close() if hasattr(store,'close') else None
    save(args.output/'summary.json',summaries)


if __name__ == '__main__':
    main()
