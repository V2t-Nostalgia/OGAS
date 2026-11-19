"""Independent standard-library oracle for the frozen model staging task."""

import json
from collections import deque
from itertools import combinations

from military_runtime_ab import EVIDENCE, ROOT, write

from iag.harness.military_state import FIELDS, VARIABLES, military_tables, pick


def oracle():
    fixture = json.loads((EVIDENCE / "fixture.json").read_text(encoding="utf-8"))
    tables, _ = military_tables(fixture["observation"]["domains"]["military"], "0")
    systems = tables["military.systems"]
    adjacency = {r["system_id"]: set() for r in systems}
    for edge in tables["military.connections"]:
        if edge["kind"] == "hyperlane" and edge["direction"] == "both":
            a, b = edge["source"], edge["target"]
            adjacency[a].add(b)
            adjacency[b].add(a)

    def distances(start):
        found, queue = {start: 0}, deque([start])
        while queue:
            node = queue.popleft()
            for neighbor in adjacency[node]:
                if neighbor not in found:
                    found[neighbor] = found[node] + 1
                    queue.append(neighbor)
        return found

    remaining, components = set(adjacency), []
    while remaining:
        component = set(distances(min(remaining)))
        components.append(component)
        remaining -= component
    components.sort(key=lambda c: (-len(c), min(c)))
    owned = {r["system_id"] for r in systems if r["ownership"] == "owned"}
    eligible = sorted(owned & components[0])
    d = {n: distances(n) for n in eligible}
    scores = []
    for a, b in combinations(eligible, 2):
        vector = sorted(min(d[a][s], d[b][s]) for s in eligible)
        # Integer sum is an exact tie-break because the demand count is fixed.
        scores.append((max(vector), sum(vector), a, b, vector))
    best = min(scores)
    percentile_index = (len(eligible) - 1) * 0.95
    lower = int(percentile_index)
    v = best[-1]
    result = {
        "systems": len(adjacency),
        "edges": sum(map(len, adjacency.values())) // 2,
        "component_sizes": [len(c) for c in components],
        "owned_total": len(owned),
        "eligible": len(eligible),
        "excluded_owned": sorted(owned - components[0]),
        "pairs": len(scores),
        "best_pair": list(best[2:4]),
        "worst": best[0],
        "mean": best[1] / len(eligible),
        "p95_linear": v[lower]
        + (v[min(lower + 1, len(v) - 1)] - v[lower]) * (percentile_index - lower),
        "selected_assets": [
            r for r in tables["military.assets"] if r["system_id"] in best[2:4]
        ],
        "runner_up": list(sorted(scores)[1][:4]),
    }
    write(
        ROOT / ".runtime-evidence/hima-r3-20261113/scientific/private-oracle.json",
        result,
    )
    print(json.dumps(result, ensure_ascii=False))
    output = ROOT / '.runtime-evidence/hima-r3-20261113/scientific'
    runs = {}
    for name in ('pure', 'monty', 'scientific', 'repair'):
        directory = output / name
        if not (directory / 'metrics.json').exists():
            continue
        metrics = json.loads((directory / 'metrics.json').read_text(encoding='utf-8'))
        results = {}
        for path in directory.glob('call-*-started.json'):
            request = json.loads(path.read_text(encoding='utf-8'))
            for message in request['messages']:
                if message['role'] == 'tool':
                    results[message['tool_call_id']] = (message['name'], json.loads(message['content']))
        monty = [r for tool, r in results.values() if tool == 'run_readonly_query']
        computation = [r['result'] for tool, r in results.values() if tool.endswith('run_scientific_python') and r.get('success')]
        runs[name] = {'metrics': metrics,
            'monty_programs': len(monty), 'monty_successes': sum(r.get('success') is True for r in monty),
            'monty_nested_callbacks': sum(len(r.get('tools_used', [])) for r in monty),
            'scientific_programs': len(computation),
            'scientific_successes': sum(r['status'] == 'completed' for r in computation),
            'scientific_statuses': [r['status'] for r in computation]}
    executions = []
    for directory in output.glob('executions-*'):
        for path in directory.glob('execution-*-input.json'):
            payload = json.loads(path.read_text(encoding='utf-8'))
            for variable, actual in payload['snapshot']['variables'].items():
                expected = [pick(row, FIELDS[VARIABLES[variable]]) for row in tables[VARIABLES[variable]]]
                assert actual == expected, 'Scientific input differs from the authorized frozen table'
            result_path = path.with_name(path.name.replace('-input', '-result'))
            record = json.loads(result_path.read_text(encoding='utf-8'))
            executions.append({'file': str(path.relative_to(output)), 'status': record['status'], 'metrics': record['metrics']})
    write(output / 'quantitative-audit.json', {'runs': runs, 'executions': executions,
        'all_exported_variables_match_authorized_tables': True,
        'oracle': result, 'live_native_calls': 0, 'game_started': False})


if __name__ == "__main__":
    oracle()
