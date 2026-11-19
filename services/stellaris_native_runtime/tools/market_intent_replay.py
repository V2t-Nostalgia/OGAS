"""DeepSeek model-only interface comparison over immutable recorded market pages.

No Runtime client, process reader, execution adapter, or SSH connection is created.
The replay grants only the captured market-buy capability. A retains paging with
working cursor presentation; B selects the exact same recorded Native offer.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
import time
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from iag.applications.native_tools import INSPECT, INSTANCES, RECEIPT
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


def save(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)


class ReplayService:
    campaign_id = 'market-replay'
    authority = SimpleNamespace(actor_country_id=0, application_id='economy_governance')

    def __init__(self, pages, seen):
        self.pages, self.seen = pages, seen

    def capabilities(self):
        return [{'action_type': 'market_buy_resource', 'description': 'Buy a validated number of lots of one market resource.'}]

    def available_instances(self, action_type, *, offset=0, continuation=None, caller_values=None):
        if action_type != 'market_buy_resource' or caller_values:
            raise ValueError('No recorded market parameters for this query')
        if offset and continuation != self.pages[0]['continuation']:
            raise ValueError('snapshot_bound_cursor_required')
        result = deepcopy(self.pages.get(offset, {'status': 'not_recorded', 'instances': [],
            'reason': 'This replay contains no observation for that range; unknown, not illegal.'}))
        self.seen.update({o['instance_id']: o for o in result['instances']})
        return result

    def inspect_market_trade(self, *, direction, resource, lots):
        if direction != 'buy' or type(lots) is not int:
            raise ValueError('Only integer-lot buys are recorded in this fixture')
        result = {'schema': 'market_intent.v1', 'direction': direction, 'resource': resource,
                  'lots': lots, 'instances': [], 'coverage': 'exact_requested_trade_only',
                  'trade': {'resource': resource, 'lots': lots, 'units_per_lot': None,
                      'resource_amount': None, 'currency': 'trade', 'total_price': None, 'fee': None,
                      'quantity_source': 'not_recorded_in_frozen_fixture', 'price_quality': 'unknown',
                      'trade_kind': 'immediate'}}
        target = {'resource_key': resource, 'lots': lots}
        for page in self.pages.values():
            for offer in page['instances']:
                if offer['parameters'] == target:
                    self.seen[offer['instance_id']] = deepcopy(offer)
                    return {**result, 'status': 'native_valid', 'evaluated': 1,
                            'instances': [deepcopy(offer)]}
            for rejection in page['rejected']:
                if rejection['target'] == target:
                    return {**result, 'status': 'rule_not_satisfied' if rejection['native_rule_false'] else 'resolver_gap',
                            'evaluated': int(rejection['native_rule_false']), 'reason': rejection['reason']}
        return {**result, 'status': 'not_recorded', 'evaluated': 0,
                'reason': 'No historical native evidence for this exact tuple; not evidence of illegality.'}


class PagedAdapter(NativeHarnessAdapter):
    """Pre-change market tool surface, with the SAME current planner/recovery."""
    def catalog(self, *, session_id, country_id):
        service = self.service(session_id, country_id)
        instances = deepcopy(INSTANCES)
        instances['function']['parameters']['properties']['action_type']['enum'] = ['market_buy_resource']
        return [ToolDefinition(**s['function'], domain='economy', application_id=self.application_id,
                    tags=['native_capability_discovery', 'economy']) for s in (INSPECT, RECEIPT, instances)] + [
                self._action_definition(t) for t in service.capabilities()]

    def invoke(self, *, session_id, country_id, name, arguments):
        if name == 'inspect_native_instances':
            return self.service(session_id, country_id).available_instances(**arguments)
        result = super().invoke(session_id=session_id, country_id=country_id, name=name, arguments=arguments)
        for action in result.get('plan_actions', []):
            action['parameter_source'] = 'inspect_native_instances'
        return result


class PagedSession(ModelToolSession):
    def capability_directory(self):
        value = super().capability_directory()
        for action in value['actions']:
            action['instance_queries'] = ['inspect_native_instances']
        return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--key-file', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False, parents=True)
    with tarfile.open(args.archive) as archive:
        records = {name: json.load(archive.extractfile(name)) for name in (
            'manual-0018-observation.json', 'manual-0019-query.json', 'manual-0020-query.json')}
    pages = {r['value']['arguments'].get('offset', 0): r['value']['response']['result']
             for name, r in records.items() if name.endswith('query.json')}
    save(args.output/'fixture.json', records)
    root = Path(__file__).resolve().parents[3]
    source_files = [Path(__file__), *[root/'src/iag'/p for p in (
        'harness/native.py', 'harness/tools.py', 'harness/planner.py', 'harness/semantic_presentation.py',
        'applications/native_tools.py', 'stellaris/execution/native_play.py',
        'stellaris/execution/market_intent.py', 'stellaris/execution/native_world.py',
        'stellaris/execution/capability_provider.py')]]
    save(args.output/'source-manifest.json', {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                                            for p in source_files})
    save(args.output/'protocol.json', {'model': 'deepseek-flash', 'reasoning_effort': 'low',
        'top_p': .95, 'max_tokens': 16384, 'seed': None, 'retries': 0,
        'archive_sha256': hashlib.sha256(args.archive.read_bytes()).hexdigest(),
        'scope': 'Recorded native-offer interface comparison; not live validation or a campaign.',
        'fixture_limit': 'Raw per-lot memory values were not recorded. Quantity and price remain unknown in BOTH arms.',
        'arms': {'A': 'Pre-change paged market interface, functional cursors, current planner and recovery',
                 'B': 'Exact intent selection from the same immutable recorded native offers'},
        'cases': ['minerals:1', 'alloys:1', 'unity:1'], 'order': ['AB', 'BA', 'AB'],
        'native_calls': 0, 'native_writes': 0, 'game_started': False})
    if args.dry_run:
        return
    key = args.key_file.read_text(encoding='utf-8-sig').strip()
    if key.startswith('DEEPSEEK_API_KEY='):
        key = key.split('=', 1)[1].strip().strip('\"\'')
    if not key or any(c.isspace() for c in key):
        raise ValueError('Invalid credential file; contents withheld')
    summaries = []
    for index, resource in enumerate(('minerals', 'alloys', 'unity')):
        for arm in ('AB' if index % 2 == 0 else 'BA'):
            out = args.output/f'{resource}-{arm}'
            out.mkdir()
            seen, events, calls = {}, [], []
            service = ReplayService(pages, seen)
            adapter = (PagedAdapter if arm == 'A' else NativeHarnessAdapter)(
                {('market-replay', '0', 'economy_governance'): service}, application_id='economy_governance', domain='economy')
            session = (PagedSession if arm == 'A' else ModelToolSession)(LazyToolRegistry(adapter),
                session_id='market-replay', country_id='0', role=AgentRole.ECONOMY, query_max_output_chars=65536)
            original = session.handle
            def handle(name, arguments, *, original=original, events=events):
                event = {'name': name, 'arguments': deepcopy(arguments)}
                try:
                    result = original(name, arguments)
                    event['result'] = deepcopy(result)
                    return result
                except Exception as error:
                    event['error'] = str(error)
                    raise
                finally:
                    events.append(event)
            session.handle = handle
            store = HarnessStore(out/'plans.sqlite3')
            def resolve(_s, _c, action, _role, arguments, *, seen=seen, resource=resource):
                if action != 'market_buy_resource' or set(arguments) != {'instance_id'}:
                    raise ValueError('Only an authorized recorded offer can be planned')
                offer = seen.get(arguments['instance_id'])
                if not offer or offer['parameters'] != {'resource_key': resource, 'lots': 1}:
                    raise ValueError('Plan must use the requested exact tuple from observed evidence')
                return 'economy_governance'
            book = PlanBook(store, application_resolver=resolve)
            def validate(document, *, session=session, resource=resource, arm=arm, book=book):
                errors = session.plan_action_errors(document)
                if errors:
                    raise ValueError(json.dumps(errors))
                if document.get('tasks') == [] and document.get('objective'):
                    return
                plan = StructuredPlan.model_validate(dict(document, role='economy', plan_id=f'{resource}-{arm}'))
                book.prepare('market-replay', '0', plan)
            def complete(endpoint, messages, *, calls=calls, out=out, resource=resource, arm=arm, key=key, **options):
                request = {'model': 'deepseek-flash', 'messages': messages, 'reasoning_effort': 'low',
                           'top_p': .95, 'max_tokens': 16384}
                if options.get('tools'):
                    request.update(tools=options['tools'], tool_choice='auto')
                number = len(calls)+1
                save(out/f'request-{number:02}.json', request)
                start = time.perf_counter()
                try:
                    with urlopen(Request('https://api.deepseek.com/chat/completions',
                        data=json.dumps(request).encode(), headers={'Authorization': 'Bearer '+key,
                        'Content-Type': 'application/json'}), timeout=900) as response:
                        response = json.load(response)
                except HTTPError as error:
                    save(out/f'failure-{number:02}.json', {'status': error.code,
                        'detail': error.read().decode(errors='replace').replace(key, '[REDACTED]')})
                    raise RuntimeError(f'Model HTTP {error.code}') from None
                record = {'seconds': time.perf_counter()-start, 'response': response}
                calls.append(record)
                save(out/f'response-{number:02}.json', record)
                choice = response['choices'][0]
                print(json.dumps({'case': resource, 'arm': arm, 'call': number,
                    'seconds': record['seconds'], 'usage': response.get('usage')}), flush=True)
                return {**choice['message'], 'finish_reason': choice['finish_reason'], 'usage': response.get('usage')}
            presentation = SemanticPresentation(scope={'session_id': 'market-replay', 'country_id': '0',
                'role': 'economy', 'snapshot_id': 'frozen-market-observation'}, actions={'market_buy_resource'})
            # Same fixed intent, role and observation across arms. This isolates
            # acquisition friction, not whether the model should choose a trade.
            messages = [{'role': 'system', 'content': 'You are the economic department. Return a structured plan, not an execution. '
                         'Preserve evidence uncertainty. Use only observed legal handles. Never invent prices, quantities or prerequisites.'},
                        {'role': 'user', 'content': f'Investigate purchasing exactly one immediate-market lot of {resource} for the inherited development goal. '
                         'Propose that transaction if a native-positive offer is returned. If it is rejected or evidence is unavailable, give an empty plan with the reason. '
                         'No actual transaction will be executed. Recorded state: '+json.dumps(records['manual-0018-observation.json']['value'])}]
            result = {'valid_plan': False}
            try:
                document = RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint('replay')),
                    messages, role_name='economy', tool_session=session, max_rounds=8,
                    validate_result=validate, final_schema=plan_output_schema(), presentation=presentation)
                result.update(valid_plan=True, document=document)
            except Exception as error:  # noqa: BLE001 - retain every model/validation failure
                result['error'] = str(error).replace(key, '[REDACTED]')
            save(out/'presentation.json', presentation.export())
            result.update(resource=resource, arm=arm, model_calls=len(calls), tool_calls=len(events),
                seconds=sum(c['seconds'] for c in calls),
                input_tokens=sum(c['response']['usage']['prompt_tokens'] for c in calls),
                output_tokens=sum(c['response']['usage']['completion_tokens'] for c in calls),
                cached_tokens=sum(c['response']['usage'].get('prompt_cache_hit_tokens', 0) for c in calls),
                offered_handles=len(seen), events=events, native_calls=0, native_writes=0)
            save(out/'result.json', result)
            summaries.append({k: v for k, v in result.items() if k != 'events'})
    save(args.output/'summary.json', summaries)
    del key


if __name__ == '__main__':
    main()
