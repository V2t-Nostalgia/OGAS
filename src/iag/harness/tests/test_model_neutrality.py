"""Keep model brands out of governance, planning and execution code (D-021)."""
import os
from pathlib import Path
import re

from iag.infrastructure.llm.model_templates import load_model_templates


ROOT = Path(__file__).resolve().parents[4]
SOURCE_DIRS = ("src", "apps", "services", "modules", "scripts", "content_packs")
SOURCE_SUFFIXES = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".cpp", ".cc", ".cxx", ".h",
    ".hpp", ".c", ".rs", ".json", ".toml", ".yaml", ".yml", ".html", ".css", ".ps1", ".sh", ".spec",
}
BRAND = re.compile(
    r"(?:deepseek|qwopus|qwen|claude|gemini|magpie|moonshot|hermes|"
    r"openai|anthropic|kimi|swe[-_ ]?2|(?<![a-z0-9])gpt(?![a-z]))",
    re.IGNORECASE,
)
PROTOCOL_TERM = re.compile(
    r"(?<![\w-])(?:openai_sdk|anthropic_sdk|anthropic_messages_compatible|anthropic_content)(?![\w-])",
    re.IGNORECASE,
)
SKIP_DIRS = {"__pycache__", "node_modules", "dist", "build", ".venv", ".pytest_cache", "tests"}

# Provider contracts and adapters legitimately name their external protocols.
PROVIDER_LAYER = "src/iag/infrastructure/llm/"

# These exceptions cover existing external interfaces or frozen experiment sources.
# Line exceptions are limited to an identified token's line, excluding unrelated terms.
LINE_EXCEPTIONS = {
    "scripts/benchmarks/decision_bench/v2/gate.py": (
        ('default=["devin/swe-2-1"]',
         "D-034 benchmark CLI endpoint routing; does not select governance policy or budgets."),
    ),
    "src/iag/platform/service.py": (
        ('"openai": "chat_completions_compatible"', "Persisted provider protocol alias."),
        ('"anthropic": "anthropic_messages_compatible"', "Persisted provider protocol alias."),
    ),
    "services/stellaris_native_runtime/tools/multi_empire_acceptance.py": (
        ("deepseek-empire-", "Stable endpoint IDs in existing run stores and evidence."),
        ("Referenced DeepSeek credential", "Recorded hosted credential diagnostic."),
    ),
}
PROTOCOL_FILES = {
    "apps/desktop/bridge/js/locales/en.js": "Provider protocol labels presented to users.",
    "apps/desktop/bridge/js/locales/zh-CN.js": "Provider protocol labels presented to users.",
    "apps/desktop/src/settings-store.js": "Existing serialized provider protocol aliases.",
    "apps/control_center/agent_config.linux.example.json": "Provider connection example.",
    "apps/control_center/agent_config.windows.example.json": "Provider connection example.",
    "apps/control_center/web/app_v2.js": "Model endpoint controls and compatible protocol labels.",
    "apps/control_center/web/index.html": "Model endpoint controls and compatible protocol labels.",
    "apps/control_center/web_console.py": "Existing provider protocol and transport selectors.",
    "scripts/migration/generate_code_map.py": "Describes provider protocols in the generated file map.",
    "scripts/migration/migrate_runtime_config_v2.py": "Serialized provider-template ID from older settings.",
    "scripts/release/build_release.py": "Bundles provider SDK dependencies.",
    "scripts/release/iag_platform_backend.spec": "Bundles provider SDK dependencies.",
}
FROZEN_MODEL_FILES = {
    "scripts/benchmarks/recorded_deployments.json": "Recorded acceptance deployments: experiment input, never a product default.",
    "scripts/benchmarks/military_runtime_ab.py": "Model identity in frozen experiment metadata.",
    "scripts/benchmarks/military_runtime_inquiry.py": "Model identity in frozen experiment metadata.",
    "services/stellaris_native_runtime/tools/market_intent_replay.py": "Frozen provider-specific replay.",
}


def test_formal_sources_keep_model_brands_at_provider_boundary():
    violations = []
    for directory in SOURCE_DIRS:
        for folder, subdirs, filenames in os.walk(ROOT / directory):
            parent = Path(folder)
            subdirs[:] = [name for name in subdirs if name not in SKIP_DIRS
                          and (parent / name).relative_to(ROOT).as_posix() + "/" != PROVIDER_LAYER]
            for filename in filenames:
                file = parent / filename
                path = file.relative_to(ROOT).as_posix()
                if (file.suffix not in SOURCE_SUFFIXES or filename.startswith("test_")
                        or filename.endswith("-lock.json") or path in FROZEN_MODEL_FILES):
                    continue
                for number, line in enumerate(file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    for fragment, _ in LINE_EXCEPTIONS.get(path, ()):
                        line = line.replace(fragment, "")
                    names = {name.lower() for name in BRAND.findall(PROTOCOL_TERM.sub("", line))}
                    if path in PROTOCOL_FILES:
                        names -= {"openai", "anthropic"}
                    if names:
                        violations.append(f"{path}:{number}: {', '.join(sorted(names))}")
    assert not violations, "Unexpected model brand references (D-021):\n" + "\n".join(sorted(violations))


def test_installed_package_carries_no_recorded_experiment_deployment():
    """Deployments once used for acceptance runs are experiment records, not shipped defaults."""
    recorded = re.compile(r"qwopus|deepseek|r730", re.IGNORECASE)
    shipped = [file for file in (ROOT / "src" / "iag").rglob("*.json") if "tests" not in file.parts]
    assert shipped
    offenders = [file.relative_to(ROOT).as_posix() for file in shipped
                 if recorded.search(file.read_text(encoding="utf-8", errors="replace"))]
    assert not offenders, offenders
    assert not any(recorded.search(str(template)) for template in load_model_templates())
    assert all(template["config"]["model"] == "" for template in load_model_templates())
