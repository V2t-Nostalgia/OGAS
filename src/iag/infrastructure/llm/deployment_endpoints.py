"""Endpoint data and routing for reproducible model deployments."""
from copy import deepcopy
import json
from pathlib import Path
from urllib.parse import urlsplit


def load_deployment_endpoints(preset_name, *, base_url=None, instance_urls=None):
    """Resolve preset routes, preserving stable endpoint IDs and caller URLs."""
    preset = json.loads(Path(__file__).with_name("deployment_endpoints.json").read_text(encoding="utf-8"))[preset_name]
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
