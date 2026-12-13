import io
import json

from iag.harness import model_preflight
from iag.infrastructure.llm.deployment_endpoints import load_deployment_endpoints


def test_preflight_uses_each_alias_endpoint_and_consumes_tool_results(monkeypatch):
    roles = load_deployment_endpoints('local_multi_instance')['roles']
    urls = {row['model']['model']: f'http://127.0.0.1:{12400+i}/v1'
            for i, row in enumerate(roles.values(), 1)}
    reads = []
    calls = []

    def inventory(url, **kwargs):
        reads.append(url)
        alias = next(alias for alias, base in urls.items() if url == base+'/models')
        return io.BytesIO(json.dumps({'data': [{'id': alias}]}).encode())

    def complete(endpoint, messages, **kwargs):
        calls.append((endpoint.model, str(endpoint.base_url)))
        assert str(endpoint.base_url) == urls[endpoint.model]
        if messages[-1]['role'] == 'tool':
            return {'content': messages[-1]['content']}
        return {'content': None, 'tool_calls': [{'id': 'fixture-id', 'type': 'function',
                 'function': {'name': 'read_fixture', 'arguments': '{"key":"fixture"}'}}]}

    monkeypatch.setattr(model_preflight.urllib.request, 'urlopen', inventory)
    monkeypatch.setattr(model_preflight, 'chat_completion_message', complete)
    result = model_preflight.qualify('http://unused/v1', instance_urls=urls)
    assert result['passed'] and result['game_actions'] == 0
    assert len(reads) == 4 and len(calls) == 8
    assert set(result['endpoint_models']) == set(urls.values())
    assert not result['context_capacity_benchmarked']


def test_preflight_inventory_failure_is_recorded_per_endpoint(monkeypatch):
    def unavailable(*args, **kwargs):
        raise TimeoutError('synthetic timeout')

    monkeypatch.setattr(model_preflight.urllib.request, 'urlopen', unavailable)
    result = model_preflight.qualify('http://unavailable/v1')
    assert not result['passed'] and len(result['instances']) == 4
    assert all('synthetic timeout' in row['error'] for row in result['instances'])
