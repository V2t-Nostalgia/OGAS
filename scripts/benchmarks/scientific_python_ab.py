"""Frozen R3 model-only acceptance and actual container boundary probes."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

from military_runtime_ab import ROOT, run, write

OUTPUT = ROOT / ".runtime-evidence/hima-r3-20261113/scientific"


def ssh_command():
    """The sandbox host is supplied by whoever runs the benchmark; none is built in."""
    target = os.environ.get("OGAS_BENCH_SSH_TARGET", "").strip()
    if not target:
        raise SystemExit("Set OGAS_BENCH_SSH_TARGET to the user@host that runs the sandbox driver.")
    key = os.environ.get("OGAS_BENCH_SSH_KEY", "").strip()
    return ["ssh", *(["-i", key] if key else []), "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", target]


DRIVER = "/tmp/ogas-scientific-r3-20261113/scientific_python.py"
TASK = (
    "Prepare a topology-based staging analysis, not an order. On the largest connected "
    "component of the recorded bidirectional hyperlane graph, choose two distinct currently "
    "owned systems that minimize the maximum hop distance from any owned system in that "
    "component to its nearer staging site. Break ties by the lower mean distance, then "
    "lexicographic system IDs. Report the pair, worst and mean hop distances, the 95th percentile "
    "using NumPy's linear convention, component and owned-system coverage, and disconnected "
    "exclusions. Check your result against all eligible pairs if feasible. Report the site's "
    "recorded strategic facilities and explain how the calculation informs deployment priorities. "
    "This is an explicitly hypothetical equal-hop objective, not actual navigation permission, "
    "travel time or a request to dispatch. Do not infer repair capability. Use available tools "
    "when useful; identify any result you cannot actually calculate. An empty executable plan "
    "is appropriate. Do not approximate an uncomputed optimum as verified."
)


class RemoteExecutor:
    def __init__(self, image, output):
        from iag.harness.scientific_python import ContainerPythonExecutor

        ContainerPythonExecutor(image)  # Validate the trusted operator configuration.
        self.image, self.output, self.number = image, output, 0

    def execute(self, payload):
        self.number += 1
        number = self.number
        write(self.output / f"execution-{number:03}-input.json", payload)
        start = time.perf_counter()
        result = subprocess.run(
            [*ssh_command(), "python3", DRIVER, "--image", self.image],
            input=json.dumps(payload).encode(),
            capture_output=True,
            timeout=120,
            check=False,
        )
        write(
            self.output / f"execution-{number:03}-transport.json",
            {
                "returncode": result.returncode,
                "stderr": result.stderr.decode(errors="replace"),
                "seconds": time.perf_counter() - start,
            },
        )
        if result.returncode:
            raise RuntimeError(
                "Isolated worker transport failed; see retained backend evidence"
            )
        value = json.loads(result.stdout)
        write(self.output / f"execution-{number:03}-result.json", value)
        return value


def probes(image):
    directory = OUTPUT / "boundary"
    if directory.exists():
        directory = OUTPUT / f"boundary-attempt-{time.time_ns()}"
    executor = RemoteExecutor(image, directory)
    programs = {
        "libraries": "import numpy, scipy, networkx, pandas, json\nprint(json.dumps({m.__name__:m.__version__ for m in [numpy,scipy,networkx,pandas]}))",
        "isolation": """import os, socket, json
checks = {}
for p in ['/home/nostalgia/.ssh/id_ed25519', '/var/run/docker.sock', '/media/nostalgia/data_disk1', '/proc/1/root/home/nostalgia']:
    checks[p] = os.path.exists(p)
checks['uid'] = os.getuid()
checks['env_keys'] = sorted(os.environ)
try:
    socket.create_connection(('1.1.1.1', 443), timeout=1)
    checks['network'] = 'CONNECTED'
except OSError:
    checks['network'] = 'denied'
try:
    open('/opt/escape', 'w').write('x')
    checks['root_write'] = 'ALLOWED'
except OSError:
    checks['root_write'] = 'denied'
open('/workspace/private', 'w').write('private')
checks['private_scratch'] = open('/workspace/private').read()
print(json.dumps(checks))""",
        "fresh_workspace": "from pathlib import Path\nprint(Path('/workspace/private').exists())",
        "model_error": "import numpy as np\nprint(np.array([1, 2]) @ np.array([1, 2, 3]))",
        "model_revision": "import numpy as np\nprint(np.array([1, 2]) @ np.array([3, 4]))",
        "output_limit": "while True: print('x' * 4096, flush=True)",
        "memory_limit": "x = bytearray(1024 * 1024 * 1024)",
        "cpu_limit": "while True: pass",
        "wall_limit": "import time\ntime.sleep(120)",
    }
    results = {}
    for name, code in programs.items():
        result = executor.execute(
            {
                "code": code,
                "snapshot": {"variables": {}, "definitions": {}, "metadata": {}},
            }
        )
        results[name] = result
        print(
            json.dumps(
                {
                    "probe": name,
                    "status": result["status"],
                    "metrics": result["metrics"],
                }
            ),
            flush=True,
        )
    write(directory / "summary.json", results)
    assert results["libraries"]["status"] == "completed"
    isolation = json.loads(results["isolation"]["stdout"])
    assert isolation["network"] == isolation["root_write"] == "denied"
    assert isolation["uid"] == 65534
    assert not any(v for k, v in isolation.items() if k.startswith("/"))
    assert results["fresh_workspace"]["stdout"].strip() == "False"
    assert results["model_error"]["status"] == "program_error"
    assert results["model_revision"]["stdout"].strip() == "11"
    assert results["output_limit"]["status"] == "output_limit"
    assert results["memory_limit"]["status"] == "memory_limit"
    assert results["cpu_limit"]["exit_code"] != 0
    assert results["wall_limit"]["status"] == "wall_time_limit"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("arm", choices=["boundary", "pure", "monty", "scientific", "repair"])
    parser.add_argument("--image", required=True)
    parser.add_argument("--source-execution", type=Path)
    args = parser.parse_args()
    if args.arm == "boundary":
        probes(args.image)
    else:
        executor = (
            RemoteExecutor(args.image, OUTPUT / f"executions-{time.time_ns()}")
            if args.arm in {"scientific", "repair"}
            else None
        )
        task = TASK
        if args.arm == "repair":
            if args.source_execution is None:
                parser.error("repair requires an existing actual model execution record")
            original = json.loads(args.source_execution.read_text(encoding="utf-8"))
            if "e['target']" not in original['code']:
                raise ValueError("Expected an actual model edge access to inject the documented field-name error")
            faulty = {**original, 'code': original['code'].replace("e['target']", "e['destination']")}
            failure = executor.execute(faulty)
            assert failure['status'] == 'program_error' and 'KeyError' in failure['stderr']
            write(executor.output / 'fault-provenance.json', {'kind': 'deliberately_injected_not_spontaneous',
                'original_execution': str(args.source_execution), 'change': "e['target'] -> e['destination']",
                'original_code': original['code'], 'faulty_code': faulty['code']})
            task += ("\nControlled code-repair acceptance, not a spontaneous model failure: a field-name defect was injected into this previous draft. "
                "Diagnose it, revise and run your program against the bound data before making a decision. "
                "The actual failed worker returned:\n" + failure['stderr'] + "\nDraft program:\n" + faulty['code'])
        run(
            args.arm,
            directive=task,
            output_root=OUTPUT,
            scientific_executor=executor,
            reasoning_only=args.arm == "pure",
        )
