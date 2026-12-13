"""Compose recorded experiment deployments with explicit experiment policies.

For acceptance and benchmark tooling only. The deployments come from a records file outside the
installed package; nothing here chooses a model for a player.
"""
from iag.infrastructure.llm.deployment_endpoints import load_deployment_endpoints, recorded_deployments


LOCAL_MULTI_INSTANCE = "local_multi_instance"
HOSTED_SINGLE_MODEL = "hosted_single_model"


def deployment_kind(config):
    # Selectors and the fallback written into earlier run files are part of the records, not code.
    records = recorded_deployments()
    value = config.get("model_profile", records.get("default_selector"))
    if not isinstance(value, str):
        raise ValueError(f"Unknown model_profile: {value}")
    kind = records.get("selector_aliases", {}).get(value, value)
    if kind not in (LOCAL_MULTI_INSTANCE, HOSTED_SINGLE_MODEL):
        raise ValueError(f"Unknown model_profile: {value}")
    return kind


def _deployment_config(endpoints, expert_mode):
    return {
        **endpoints,
        "expert_mode": expert_mode,
        "execution_authorized": False,
        "allowed_actions": [],
    }


def local_multi_instance_platform_config(base_url=None, *, instance_urls=None):
    return _deployment_config(
        load_deployment_endpoints(LOCAL_MULTI_INSTANCE, base_url=base_url, instance_urls=instance_urls),
        "shared_checkpoint",
    )


def hosted_single_model_platform_config():
    return _deployment_config(load_deployment_endpoints(HOSTED_SINGLE_MODEL), "shared_model")


def experiment_platform_config(config):
    if deployment_kind(config) == HOSTED_SINGLE_MODEL:
        return hosted_single_model_platform_config()
    return local_multi_instance_platform_config(
        config["model_base_url"], instance_urls=config.get("model_instance_urls"))


def main():
    """Write an unprivileged experiment configuration without connecting to endpoints."""
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("--base-url")
    parser.add_argument("--instance-urls", type=Path, help="JSON mapping of all four aliases to API base URLs")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = local_multi_instance_platform_config(
        args.base_url,
        instance_urls=json.loads(args.instance_urls.read_text(encoding="utf-8")) if args.instance_urls else None,
    )
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(config, stream, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
