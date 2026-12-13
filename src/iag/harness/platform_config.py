"""Compose configured model endpoints with OGAS product policies."""

from .context_policy import PRODUCT_CONTEXT_DEFAULTS
from .contracts import HarnessConfig
from .governance import PRODUCT_GOVERNANCE_DEFAULTS
from .legacy_governance_prompts import saved_user_instructions


def compose_platform_config(value, *, resolve_endpoint):
    """Read saved assignments and explicit policy overrides without rewriting them."""
    defaults = {**PRODUCT_GOVERNANCE_DEFAULTS, **PRODUCT_CONTEXT_DEFAULTS}
    policy = {name: value.get(name, default) for name, default in defaults.items()}
    roles = {}
    for name, role in value.get("roles", {}).items():
        binding = _role_binding(name, role, resolve_endpoint)
        if binding is not None:
            roles["supreme" if name == "supreme_leader" else name] = binding
    experts = []
    for index, expert in enumerate(value.get("experts", [])):
        binding = _role_binding(f"expert/{index}", expert, resolve_endpoint)
        if binding is not None:
            experts.append({
                **binding,
                "expert_id": expert.get("expert_id", f"expert-{index}"),
                "checkpoint_id": expert.get("checkpoint_id"),
            })
    return HarnessConfig.model_validate({**policy, **roles, "experts": experts})


def _role_binding(name, role, resolve_endpoint):
    endpoint = resolve_endpoint(name, role.get("model", role.get("endpoint", {})))
    if endpoint is None:
        return None
    return {
        "endpoint": endpoint,
        "reasoning_effort": role.get("reasoning_effort", "low"),
        "system_prompt": saved_user_instructions(name, role.get("system_prompt", "")),
        "request_options": role.get("request_options", {}),
    }
