import json
from copy import deepcopy

import pytest

from iag.harness.contracts import AgentRole
from iag.harness.military_state import COMPUTE, MilitaryBinding, MilitaryRuntimeProvider
from iag.harness.scientific_python import ContainerPythonExecutor
from iag.harness.storage import HarnessStore
from iag.harness.tests.test_military_state import Provider
from iag.harness.tests.test_military_state import obs as military_obs
from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError


@pytest.fixture
def obs():
    return military_obs.__wrapped__()


class Executor:
    def __init__(self):
        self.requests = []

    def execute(self, request):
        self.requests.append(deepcopy(request))
        return {
            "status": "completed",
            "exit_code": 0,
            "stdout": "4",
            "stderr": "",
            "metrics": {},
            "image": "sha256:" + "a" * 64,
        }


def test_scientific_scope_binding_and_private_export(tmp_path, obs):
    upstream, executor = Provider(), Executor()
    store = HarnessStore(tmp_path / "h.sqlite")
    binding = MilitaryBinding(obs, None, store)
    source = deepcopy(binding.tables)
    registry = LazyToolRegistry(
        MilitaryRuntimeProvider(LazyToolRegistry(upstream), binding, executor)
    )
    args = {
        "binding": binding.ref,
        "variables": ["$MILITARY_FLEETS", "$GALAXY_GRAPH"],
        "code": "print(len(state('$MILITARY_FLEETS')))",
    }

    def invoke(**overrides):
        return registry.invoke(
            **(
                {
                    "session_id": obs.session_id,
                    "country_id": obs.country_id,
                    "role": AgentRole.MILITARY,
                    "name": COMPUTE,
                    "arguments": args,
                }
                | overrides
            )
        )

    with pytest.raises((ValueError, ToolRegistryError)):
        invoke(role=AgentRole.ECONOMY)
    with pytest.raises((ValueError, ToolRegistryError)):
        invoke(country_id="foreign")
    with pytest.raises((ValueError, ToolRegistryError)):
        invoke(arguments={**args, "binding": "S999"})
    with pytest.raises((ValueError, ToolRegistryError)):
        invoke(arguments={**args, "variables": ["$ECONOMY"]})
    assert not executor.requests
    result = invoke()
    assert result["evidence_class"] == "model_program_derived_result"
    assert "sha256" not in json.dumps(result)
    assert binding.resolve_computation(result["computation_ref"])["request"]["code"] == args["code"]
    with pytest.raises(ValueError):
        binding.resolve_computation("S999/computation/2")
    exported = executor.requests[0]["snapshot"]
    assert set(exported["variables"]) == set(args["variables"])
    assert "PRIVATE_MARKER" not in json.dumps(exported)
    assert "durability_summary" in exported["definitions"]["$MILITARY_FLEETS"]
    assert exported["metadata"]["binding"] == binding.ref
    exported["variables"]["$MILITARY_FLEETS"].clear()
    assert binding.tables == source
    assert not upstream.calls
    upstream.granted = False
    with pytest.raises((ValueError, ToolRegistryError)):
        invoke()
    assert len(executor.requests) == 1


def test_scientific_opt_in_and_monty_retained(obs):
    upstream = LazyToolRegistry(Provider())
    binding = MilitaryBinding(obs)
    disabled = MilitaryRuntimeProvider(upstream, binding)
    assert COMPUTE not in [
        t.name
        for t in disabled.catalog(session_id=obs.session_id, country_id=obs.country_id)
    ]
    enabled = LazyToolRegistry(MilitaryRuntimeProvider(upstream, binding, Executor()))
    session = ModelToolSession(
        enabled,
        session_id=obs.session_id,
        country_id=obs.country_id,
        role=AgentRole.MILITARY,
    )
    assert session.sandbox is not None
    session._record_observation(COMPUTE, {"binding": binding.ref, "variables": ["$GALAXY_GRAPH"], "code": "private analysis"},
        {"schema": "scientific_computation.v1", "status": "program_error", "stdout": "", "stderr": "ValueError"})
    handoff = session.evidence()
    assert handoff[0]["evidence_kind"] == "model_program_computation_not_game_rule"
    assert "private analysis" not in json.dumps(handoff)


def test_revocation_during_scientific_call_does_not_publish(obs):
    upstream = Provider()
    class RevokingExecutor(Executor):
        def execute(self, payload):
            upstream.granted = False
            return super().execute(payload)
    binding = MilitaryBinding(obs)
    provider = MilitaryRuntimeProvider(LazyToolRegistry(upstream), binding, RevokingExecutor())
    with pytest.raises(ValueError, match="during computation"):
        provider.invoke(session_id=obs.session_id, country_id=obs.country_id, name=COMPUTE,
            arguments={"binding": binding.ref, "variables": ["$GALAXY_GRAPH"], "code": "print('private')"})


def test_container_contract_has_no_host_mount_or_privilege():
    executor = ContainerPythonExecutor("sha256:" + "a" * 64)
    args = executor.create_arguments("owned")
    for flag in (
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=32",
        "--memory-swap=512m",
        "--pull=never",
    ):
        assert flag in args
    assert not any(
        a.startswith(("--volume", "--mount", "--privileged", "--device", "--env"))
        for a in args
    )
    with pytest.raises(ValueError):
        ContainerPythonExecutor("python:latest")
    with pytest.raises(ValueError):
        ContainerPythonExecutor("sha256:" + "a" * 64, timeout_seconds=999)
