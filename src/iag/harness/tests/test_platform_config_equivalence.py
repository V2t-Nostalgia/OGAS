"""Endpoint identity and request options survive product-policy composition."""
import json
from pathlib import Path

import pytest

from iag.harness.experiment_deployments import (
    deployment_kind,
    experiment_platform_config,
    hosted_single_model_platform_config,
    local_multi_instance_platform_config,
)


FIXTURE = Path(__file__).with_name("fixtures") / "deployment_config_before_d021.json"
@pytest.mark.parametrize("case", [
    "local_shared_api", "local_custom_api", "local_explicit_instances", "hosted_single_model",
])
def test_deployment_preserves_model_assignments_and_does_not_set_product_defaults(case):
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))[case]
    if case == "hosted_single_model":
        actual = hosted_single_model_platform_config()
    elif case == "local_explicit_instances":
        urls = {row["model"]["model"]: row["model"]["base_url"] + "/"
                for row in expected["roles"].values()}
        actual = local_multi_instance_platform_config(instance_urls=urls)
    elif case == "local_custom_api":
        actual = local_multi_instance_platform_config("http://127.0.0.1:9876/v1")
    else:
        actual = local_multi_instance_platform_config()
    for entry in [*expected["roles"].values(), *expected["experts"]]:
        del entry["system_prompt"]
    assert actual == {key: expected[key] for key in (
        "roles", "experts", "expert_mode", "execution_authorized", "allowed_actions",
    )}


@pytest.mark.parametrize(("legacy", "canonical"), [
    ("qwopus", "local_multi_instance"), ("deepseek", "hosted_single_model"),
])
def test_persisted_selector_reads_as_canonical_without_mutating_input(legacy, canonical):
    saved = {"model_profile": legacy, "model_base_url": "http://127.0.0.1:8008/v1",
             "review_intervals": {"leader_review_interval_months": 3}}
    snapshot = json.loads(json.dumps(saved))
    assert deployment_kind(saved) == canonical
    assert experiment_platform_config(saved) == experiment_platform_config(
        {**saved, "model_profile": canonical})
    assert saved == snapshot
