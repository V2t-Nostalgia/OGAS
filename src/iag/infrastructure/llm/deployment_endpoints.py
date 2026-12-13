"""Role routing for experiment deployments described in a records file.

The records are experiment inputs kept outside the installed package. The product never reads
them: a player's models come from the model pools in the runtime configuration.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


RECORDS_ENV = "OGAS_EXPERIMENT_DEPLOYMENTS"
# Present in a source checkout only.
_CHECKOUT_RECORDS = Path(__file__).resolve().parents[4] / "scripts" / "benchmarks" / "recorded_deployments.json"


def recorded_deployments(path=None):
    """Read the deployment records from ``path``, ``OGAS_EXPERIMENT_DEPLOYMENTS`` or a source checkout."""
    source = Path(path or os.environ.get(RECORDS_ENV) or _CHECKOUT_RECORDS)
    try:
        return json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise FileNotFoundError(
            f"No experiment deployment records at {source}. Pass a records file or set {RECORDS_ENV}.") from error


def load_deployment_endpoints(preset_name, *, base_url=None, instance_urls=None, records=None):
    """Resolve preset routes, preserving stable endpoint IDs and caller URLs."""
    preset = deepcopy((records or recorded_deployments())["deployments"][preset_name])
    aliases = {route["model"] for route in preset["roles"].values() if "model" in route}
    endpoint = preset["endpoint"]
    if base_url is not None:
        endpoint["base_url"] = base_url
    urls = dict.fromkeys(aliases, endpoint["base_url"])
    if instance_urls is not None:
        if not aliases or not isinstance(instance_urls, dict) or set(instance_urls) != aliases:
            raise ValueError(f"instance_urls must specify exactly {len(aliases)} preset instance aliases")
        for alias, url in instance_urls.items():
            if not isinstance(url, str):
                raise TypeError(f"Invalid API base URL for {alias}")
            parsed = urlsplit(url)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                    or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise ValueError(f"Invalid API base URL for {alias}")
            urls[alias] = url.rstrip("/")
        endpoint.update(preset["explicit_instance_endpoint_overrides"])

    def binding(route):
        model = endpoint | route
        if model["model"] in urls:
            model["base_url"] = urls[model["model"]]
        return {
            "model": model,
            "reasoning_effort": preset["reasoning_effort"],
            "request_options": deepcopy(preset["request_options"]),
        }

    return {
        "roles": {role: binding(route) for role, route in preset["roles"].items()},
        "experts": [
            {
                **binding(preset["roles"][expert["role"]] if "role" in expert else expert["endpoint"]),
                "expert_id": expert["expert_id"],
                "checkpoint_id": endpoint["model_id"],
            }
            for expert in preset["experts"]
        ],
    }
