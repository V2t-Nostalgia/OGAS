"""Exercise the saved-configuration read path, including legacy generated prompts."""
from copy import deepcopy
import json
from pathlib import Path

from iag.harness.context_policy import PRODUCT_CONTEXT_DEFAULTS
from iag.harness.governance import PRODUCT_GOVERNANCE_DEFAULTS, role_planning_prompt
from iag.platform.service import PlatformService


def test_product_config_applies_defaults_and_preserves_saved_bindings_and_authority(tmp_path):
    service = PlatformService(tmp_path, read_only_planning=True)
    try:
        service.save_settings({"session_id": "test"})
        service.register_empire({"country_id": 2, "name": "Test Empire"})
        user_text = "  Preserve my wording and {empire_name} literally.\n "
        fixture = Path(__file__).resolve().parents[2] / "harness/tests/fixtures/deployment_config_before_d021.json"
        old = json.loads(fixture.read_text(encoding="utf-8"))["local_shared_api"]
        exact = old["roles"]["economy"]["system_prompt"]
        overrides = {"context_rebase_max_delta_chars": 1234, "department_review_interval_months": 2}

        def model(role, provider):
            return {"endpoint_id": f"saved-{role}", "model": f"slot-{role}", "model_id": f"id-{role}",
                    "base_url": "http://127.0.0.1:1/custom/", "provider": provider, "has_api_key": False}

        saved = {
            **overrides,
            "execution_authorized": True, "permission_revision": 17, "allowed_actions": ["start_research"],
            "roles": {
                "supreme_leader": {"model": model("leader", "openai"), "system_prompt": user_text},
                "economy": {"model": model("economy", "openai"), "system_prompt": exact},
                "military": {"endpoint": model("military", "anthropic"), "system_prompt": ""},
                "diplomacy": {"model": model("diplomacy", "anthropic"),
                              "system_prompt": old["roles"]["diplomacy"]["system_prompt"] + " "},
            },
        }
        expected = deepcopy(saved)
        service.store.put("config/test", "2", saved)
        config = service._harness_config(2)
        for key, default in (PRODUCT_GOVERNANCE_DEFAULTS | PRODUCT_CONTEXT_DEFAULTS).items():
            assert getattr(config, key) == overrides.get(key, default)
        assert config.supreme.system_prompt == user_text
        assert config.economy.system_prompt == config.military.system_prompt == ""
        assert config.diplomacy.system_prompt == expected["roles"]["diplomacy"]["system_prompt"]
        for name, role in (("supreme_leader", config.supreme), ("economy", config.economy),
                           ("military", config.military), ("diplomacy", config.diplomacy)):
            original = saved["roles"][name]
            original = original.get("model") or original["endpoint"]
            assert str(role.endpoint.base_url) == original["base_url"]
            for key in ("endpoint_id", "model", "model_id"):
                assert getattr(role.endpoint, key) == original[key]
        assert config.military.endpoint.provider == "anthropic_messages_compatible"
        assert config.economy.endpoint.provider == "chat_completions_compatible"
        assert service.empire_config(2) == expected
        leader = role_planning_prompt("supreme_leader", config.expert_mode, config.supreme.system_prompt,
                                      empire_name="Test Empire")
        assert 'Supreme Leader of the "Test Empire"' in leader
        assert leader.endswith(user_text)
        economy = role_planning_prompt("economy", config.expert_mode, config.economy.system_prompt)
        assert economy.count("Economy alone owns all technology routes") == 1
    finally:
        service.close()
