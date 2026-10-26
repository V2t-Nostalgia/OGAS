"""The single composition root shared by Electron, the scheduler and domain services."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from pathlib import Path

from iag.infrastructure.llm.model_pool import ModelEndpoint
from iag.platform.session_policy import (
    LiveSessionGate,
    SessionEpoch,
    SessionEvidenceProducer,
    SessionWriteDenied,
    WindowsPassivePeerCollector,
)

from .async_runtime import AsyncRuntime
from .diplomacy_war import DiplomacyWarCoordinator
from .execution import PlatformExecutor
from .modules import ModuleManager
from .observation import ObservationSource
from .secrets import SecretStore
from .store import PlatformStore

ROLES = ("supreme_leader", "economy", "diplomacy", "military", "coordinator")
RULE_CONFIG_KEYS = frozenset(
    {
        "rules",
        "game_root",
        "game_version",
        "enabled_mods",
        "read_launcher_order",
        "dlc_load_path",
        "order_source",
        "rules_parser",
        "mod_user_data_dir",
    }
)


class _CountryScopedRuleService:
    """Expose a RuleService while preventing cross-empire candidate reuse."""

    def __init__(self, service, session_id, country_id):
        self._service = service
        self._session_id = str(session_id)
        self._country_id = int(country_id)
        self._candidates = OrderedDict()

    def resolve_candidates(self, capability, **kwargs):
        world = kwargs.get("world")
        if (
            world is None
            or str(world.session_id) != self._session_id
            or int(world.country_id) != self._country_id
        ):
            raise ValueError("Rule candidate resolution is outside this empire scope.")
        result = self._service.resolve_candidates(capability, **kwargs)
        for candidate in result.candidates:
            if (
                str(candidate.session_id) != self._session_id
                or int(candidate.country_id) != self._country_id
            ):
                continue
            self._candidates[candidate.candidate_id] = candidate
            self._candidates.move_to_end(candidate.candidate_id)
        while len(self._candidates) > 128:
            self._candidates.popitem(last=False)
        return result

    def candidate(self, candidate_id):
        candidate = self._candidates.get(str(candidate_id))
        if candidate is None:
            return None
        if (
            str(candidate.session_id) != self._session_id
            or int(candidate.country_id) != self._country_id
        ):
            return None
        self._candidates.move_to_end(candidate.candidate_id)
        return candidate

    def validate_candidate(self, candidate, validator, *, world=None):
        from iag.rules.candidates import ValidatedCandidate

        if (
            str(candidate.session_id) != self._session_id
            or int(candidate.country_id) != self._country_id
        ):
            return ValidatedCandidate(
                candidate,
                None,
                False,
                None,
                ("candidate belongs to another empire scope",),
            )
        return self._service.validate_candidate(candidate, validator, world=world)

    def __getattr__(self, name):
        return getattr(self._service, name)


def _locked(method):
    @wraps(method)
    def invoke(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return invoke


def public_value(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "as_dict"):
        return value.as_dict()
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    if isinstance(value, dict):
        return {str(k): public_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [public_value(v) for v in value]
    return value


class PlatformTools:
    def __init__(self, service):
        self.service = service

    def catalog(self, *, session_id, country_id):
        self.service.require_scope(session_id, country_id)
        result = [
            {
                "name": "observe_empire",
                "description": "Read this empire's current visible game state.",
                "domain": "general",
                "read_only": True,
                "parameters": {
                    "type": "object",
                    "properties": {"domain": {"type": "string"}},
                    "additionalProperties": False,
                },
            },
            {
                "name": "political_context",
                "description": "Read effective formal commitments and fulfillment.",
                "domain": "diplomacy",
                "read_only": True,
            },
            {
                "name": "military_status",
                "description": "Inspect ArmyGroups, operations and observed progress.",
                "domain": "military",
                "read_only": True,
            },
            {
                "name": "military_create_operation",
                "description": "Create a persistent ArmyGroup operation from strategic intent.",
                "domain": "military",
                "read_only": False,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "start_system_id": {"type": "integer"},
                        "endpoint_system_id": {"type": "integer"},
                        "attack_line": {"type": "array", "items": {"type": "integer"}},
                        "required_power": {"type": "number"},
                    },
                    "required": [
                        "name",
                        "start_system_id",
                        "endpoint_system_id",
                        "required_power",
                    ],
                },
            },
            {
                "name": "diplomacy_action",
                "description": "Submit a formal diplomatic business action through Galaxy Meeting.",
                "domain": "diplomacy",
                "read_only": False,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string"},
                        "payload": {"type": "object"},
                    },
                    "required": ["action"],
                },
            },
        ]
        from iag.rules.tools import RULE_TOOL_DEFINITIONS

        for item in RULE_TOOL_DEFINITIONS:
            result.append({**item["function"], "domain": "general", "read_only": True})
        if self.service.native_ports.adapters:
            return result + self.service.native_ports.catalog(session_id, country_id)
        capabilities = self.service.executor.capabilities()
        for tool in capabilities["tools"]:
            spec = self.service.executor.broker.registry.get(
                tool["action_type"], tool["action_version"]
            )
            domain = {
                "economy_governance": "economy",
                "fleet_operations": "military",
                "research_strategy": "research",
            }.get(tool["application_id"], "general")
            result.append(
                {
                    "name": tool["action_type"],
                    "description": tool["description"]
                    + " Verification: "
                    + tool["verification_state"],
                    "parameters": spec.target_model.model_json_schema(),
                    "domain": domain,
                    "tags": [tool["semantic_capability"]],
                    "read_only": False,
                }
            )
        return result

    def invoke(self, *, session_id, country_id, name, arguments):
        self.service.require_scope(session_id, country_id)
        country_id = int(country_id)
        if name == "observe_empire":
            view = self.service.visible(country_id)
            return (
                view["domains"].get(arguments["domain"], {})
                if arguments.get("domain")
                else view
            )
        if name == "political_context":
            return self.service.political_context(country_id)
        if name == "military_status":
            return self.service.military_status(country_id)
        if name.startswith("rules_"):
            return self.service.rule_toolbox(country_id).call(name, arguments)
        if "__" in name and self.service.native_ports.adapters:
            return self.service.native_ports.invoke(session_id, country_id, name, arguments)
        raise ValueError("This tool is not an authorized read-only query.")


class PlatformService:
    def __init__(self, data_dir: Path, *, completion_fn=None, native_adapters=(), native_capability_provider=None):
        from .native_ports import NativePorts
        self.native_ports = NativePorts(native_adapters)
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = PlatformStore(self.data_dir / "platform.sqlite3")
        self.secrets = SecretStore(self.data_dir / "credentials.json")
        self.modules = ModuleManager(self.data_dir / "modules", self.store)
        self.modules.activate()
        self.observations = ObservationSource(self.data_dir / "snapshots")
        self.gate = LiveSessionGate(epoch=SessionEpoch(session_id=self.session_id))
        self.executor = PlatformExecutor(
            self.store,
            self.observations,
            self.gate,
            self.settings,
            self.execution_config,
            native_capability_provider=native_capability_provider,
        )
        self.async_runtime = AsyncRuntime()
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ogas-empire")
        self.tools = PlatformTools(self)
        self.completion_fn = completion_fn
        self.harnesses = {}
        self._harness = None
        self._military = None
        self._diplomacy = None
        self.diplomacy_war = DiplomacyWarCoordinator(self)
        self._rules = None
        self._rules_build_lock = threading.Lock()
        self._rules_generation = 0
        self._rule_scopes = {}
        self._lock = threading.RLock()
        self._tick_lock = threading.Lock()
        self._empire_locks: dict[int, threading.Lock] = {}
        self.jobs: dict[str, dict] = {}
        self.errors: dict[str, str] = {}
        self._stop = threading.Event()
        self._thread = None
        self._session_producer = None
        self._session_producer_key = None

    @property
    def session_id(self):
        return str(
            self.store.get("settings", "global", {}).get("session_id", "default")
        )

    def settings(self):
        return self.store.get("settings", "global", {})

    def save_settings(self, patch):
        allowed = {
            "session_id",
            "observation_epoch",
            "name",
            "save_path",
            "save_directory",
            "game_root",
            "native_endpoint",
            "native_auto_load",
            "native_capabilities",
            "enabled_mods",
            "mod_user_data_dir",
            "rules_parser",
            "rules",
            "diplomacy",
            "read_launcher_order",
            "dlc_load_path",
            "order_source",
            "poll_seconds",
            "autonomy_enabled",
            "game_version",
            "headless_session",
            "passive_network",
        }
        unexpected = set(patch) - allowed
        if unexpected:
            raise ValueError("Unknown setting: " + ", ".join(sorted(unexpected)))
        if "poll_seconds" in patch:
            interval = patch["poll_seconds"]
            if (
                isinstance(interval, bool)
                or not isinstance(interval, (int, float))
                or not math.isfinite(interval)
                or not 1 <= interval <= 60
            ):
                raise ValueError("poll_seconds must be a number between 1 and 60.")
        for field in ("autonomy_enabled", "passive_network", "read_launcher_order"):
            if field in patch and not isinstance(patch[field], bool):
                raise ValueError(field + " must be a boolean.")
        if "rules" in patch and not isinstance(patch["rules"], dict):
            raise ValueError("rules must be a configuration object.")
        if "native_capabilities" in patch and not isinstance(
            patch["native_capabilities"], dict
        ):
            raise ValueError("native_capabilities must be a configuration object.")
        with self._lock:
            old_session = self.session_id
            old_endpoint = self.settings().get("native_endpoint")
            old_observation_epoch = int(self.settings().get("observation_epoch", 0))
            if "observation_epoch" in patch:
                epoch = patch["observation_epoch"]
                if type(epoch) is not int or epoch < 0:
                    raise ValueError(
                        "observation_epoch must be a non-negative integer."
                    )
            settings = {**self.settings(), **copy.deepcopy(patch)}
            if settings.get("session_id", old_session) != old_session and any(
                j["state"] in {"queued", "running"} for j in self.jobs.values()
            ):
                raise RuntimeError(
                    "Wait for active empire work to finish before changing game sessions."
                )
            if not str(settings.get("session_id", "default")).strip():
                raise ValueError("Session ID cannot be empty.")
            diplomacy = settings.get("diplomacy", {})
            if isinstance(diplomacy, dict):
                if diplomacy.get("transport_mode", "local") not in {"local", "offline", "memory", "matrix_http"}:
                    raise ValueError("Only OGAS-owned diplomacy is supported")
                for key in ("matrix_access_token",):
                    if key in diplomacy:
                        self.secrets.set("diplomacy/" + key, str(diplomacy.pop(key)))
            if settings.get("native_endpoint") != old_endpoint:
                self.gate.invalidate("native_endpoint_changed")
            self.store.put("settings", "global", settings)
            if old_session != self.session_id:
                self.gate.invalidate(
                    "game_session_changed",
                    epoch=SessionEpoch(session_id=self.session_id),
                )
                self.observations = ObservationSource(self.data_dir / "snapshots")
                self.executor.observations = self.observations
                self.harnesses.clear()
                self._rule_scopes.clear()
                self.jobs.clear()
                if self._diplomacy:
                    self.async_runtime.run(self._diplomacy.close())
                    self._diplomacy = None
            elif "diplomacy" in patch and self._diplomacy:
                self.async_runtime.run(self._diplomacy.close())
                self._diplomacy = None
            if set(patch) & RULE_CONFIG_KEYS:
                self._rules_generation += 1
                if self._rules:
                    self._rules.close()
                    self._rules = None
                    self._rule_scopes.clear()
            if int(settings.get("observation_epoch", 0)) != old_observation_epoch:
                self.gate.invalidate("observation_epoch_changed")
                self.observations.source_signature = None
        return self.settings()

    def reload_observation(self):
        """Explicitly reload the bound save without rerunning language models."""
        with self._lock:
            epoch = int(self.settings().get("observation_epoch", 0)) + 1
            self.save_settings({"observation_epoch": epoch})
            self.observations.source_signature = None
            job = self.queue_job(
                "reload_observation",
                None,
                lambda: self.tick(run_models=False),
            )
            return {"observation_epoch": epoch, "job": job}

    def empires(self):
        return list(self.store.items("empires/" + self.session_id).values())

    def empire_selection(self):
        available = self.observations.countries()
        value = self.store.get(
            "selection",
            self.session_id,
            {"manage_player": False, "player_country_id": None, "ai_country_ids": []},
        )
        return {
            **value,
            "normal_empire_count": sum(c["normal"] for c in available),
            "max_ai_empires": sum(c["ai_selectable"] for c in available),
        }

    def select_empires(self, payload):
        if self.observations.snapshot is None:
            raise ValueError("Load the current save before selecting managed empires.")
        choices = {c["country_id"]: c for c in self.observations.countries()}
        manage_player = payload.get("manage_player", False)
        if not isinstance(manage_player, bool):
            raise ValueError("manage_player must be a boolean.")  # noqa: TRY004
        player = payload.get("player_country_id")
        player = int(player) if player is not None else None
        if manage_player and player is None:
            players = [
                c["country_id"]
                for c in choices.values()
                if c["normal"] and c["human_player"]
            ]
            if len(players) != 1:
                raise ValueError(
                    "Choose the player's normal empire from the current save."
                )
            player = players[0]
        if manage_player and (
            player not in choices
            or not choices[player]["normal"]
            or not choices[player]["human_player"]
        ):
            raise ValueError(
                "Player governance requires the player's normal empire in this save."
            )
        ai_ids = [int(value) for value in payload.get("ai_country_ids", [])]
        if len(ai_ids) != len(set(ai_ids)):
            raise ValueError("An AI empire can be selected only once.")
        if any(
            key not in choices or not choices[key]["ai_selectable"] for key in ai_ids
        ):
            raise ValueError(
                "Choose only normal AI empires; fallen, awakened and other special countries are excluded."
            )
        selected = set(ai_ids) | ({player} if manage_player else set())
        with self._lock:
            self.store.put(
                "selection",
                self.session_id,
                {
                    "manage_player": manage_player,
                    "player_country_id": player,
                    "ai_country_ids": ai_ids,
                },
            )
            for empire in self.empires():
                self.store.put(
                    "empires/" + self.session_id,
                    str(empire["country_id"]),
                    {**empire, "enabled": empire["country_id"] in selected},
                )
            for key in selected:
                self.register_empire(
                    {"country_id": key, "name": choices[key]["name"], "enabled": True}
                )
        return {"selection": self.empire_selection(), "empires": self.empires()}

    def execution_config(self, country_id):
        config = self.empire_config(country_id)
        return {
            **config,
            "execution_authorized": bool(
                self.empire_enabled(country_id)
                and config.get("execution_authorized", False)
            ),
        }

    def empire_enabled(self, country_id):
        empire = self.store.get("empires/" + self.session_id, str(country_id), {})
        selection = self.store.get("selection", self.session_id)
        active = empire.get("enabled", False)
        if selection is not None:
            allowed = set(selection["ai_country_ids"])
            if selection["manage_player"]:
                allowed.add(selection["player_country_id"])
            active = active and country_id in allowed
        if self.observations.snapshot is not None:
            eligible = next(
                (
                    c
                    for c in self.observations.countries()
                    if c["country_id"] == country_id
                ),
                {},
            )
            active = active and eligible.get("normal", False)
            if eligible.get("human_player"):
                active = active and bool(
                    selection
                    and selection.get("manage_player")
                    and selection.get("player_country_id") == country_id
                )
        return active

    def register_empire(self, value):
        country_id = int(value["country_id"])
        if country_id < 0 or country_id > 0xFFFFFFFF:
            raise ValueError("Country ID is out of range.")
        if self.observations.snapshot is not None:
            choices = {c["country_id"]: c for c in self.observations.countries()}
            if country_id not in choices or not choices[country_id]["normal"]:
                raise ValueError(
                    "Only normal empires in the current save can be managed."
                )
            selection = self.store.get("selection", self.session_id, {})
            if choices[country_id]["human_player"] and not (
                selection.get("manage_player")
                and selection.get("player_country_id") == country_id
            ):
                raise ValueError(
                    "Enable player empire governance before adding the player's empire."
                )
            if selection and value.get("enabled", True):
                allowed = set(selection.get("ai_country_ids", []))
                if selection.get("manage_player"):
                    allowed.add(selection["player_country_id"])
                if country_id not in allowed:
                    raise ValueError(
                        "Add this empire through the managed empire selection."
                    )
        current = self.store.get("empires/" + self.session_id, str(country_id), {})
        empire = {
            **current,
            "country_id": country_id,
            "name": str(value.get("name") or current.get("name") or country_id),
            "enabled": bool(value.get("enabled", current.get("enabled", True))),
        }
        self.store.put("empires/" + self.session_id, str(country_id), empire)
        return empire

    def require_scope(self, session_id, country_id):
        if session_id != self.session_id:
            raise PermissionError("The active game session changed.")
        if not self.store.get("empires/" + session_id, str(country_id)):
            raise ValueError("Empire is not registered in this session.")

    def empire_config(self, country_id):
        self.require_scope(self.session_id, country_id)
        return self.store.get(
            "config/" + self.session_id,
            str(country_id),
            {
                "roles": {},
                "experts": [],
                "execution_authorized": False,
                "allowed_actions": [],
                "permission_revision": 0,
            },
        )

    def save_empire_config(self, country_id, patch):
        with self._lock:
            value = {**self.empire_config(country_id), **copy.deepcopy(patch)}
            secret_updates = {}
            if "roles" in patch:
                value["roles"] = {
                    **self.empire_config(country_id).get("roles", {}),
                    **copy.deepcopy(patch["roles"]),
                }
            for name, role in list(value.get("roles", {}).items()) + [
                ("expert/" + str(i), r) for i, r in enumerate(value.get("experts", []))
            ]:
                model = role.get("model", role.get("endpoint", {}))
                secret_key = f"{self.session_id}/{country_id}/{name}"
                if "api_key" in model:
                    secret_updates[secret_key] = str(model.pop("api_key"))
                model["has_api_key"] = bool(
                    secret_updates.get(secret_key, self.secrets.get(secret_key))
                )
            value["permission_revision"] = int(value.get("permission_revision", 0)) + 1
            self._harness_config(country_id, value)  # validate before publishing
            for secret_key, secret in secret_updates.items():
                self.secrets.set(secret_key, secret)
            self.store.put("config/" + self.session_id, str(country_id), value)
            harness = self.harnesses.get((self.session_id, country_id))
            if harness:
                harness.configure_empire(
                    self.session_id,
                    str(country_id),
                    config=self._harness_config(country_id, value),
                )
            return value

    def _endpoint(self, country_id, name, value):
        model = dict(value)
        model.pop("has_api_key", None)
        provider = model.pop("provider", "chat_completions_compatible")
        provider = {
            "openai": "chat_completions_compatible",
            "anthropic": "anthropic_messages_compatible",
            "responses": "responses_compatible",
        }.get(provider, provider)
        model_name = str(model.get("model") or "")
        if not model_name or not model.get("base_url"):
            return None
        key = self.secrets.get(f"{self.session_id}/{country_id}/{name}")
        transport = model.pop("transport", model.pop("model_transport", "raw_http"))
        defaults = {
            "endpoint_id": name,
            "display_name": name,
            "model_id": model_name,
            "model": model_name,
            "model_transport": transport,
            "provider": provider,
            "base_url": model["base_url"],
            "supports_reasoning": True,
            "model_context_window_tokens": 32768,
            "max_output_tokens": 4096,
            "priority": 0,
            "enabled": True,
            "supports_tools": True,
            "auth_mode": "bearer" if key else "none",
            "api_key": key,
        }
        defaults.update(model)
        if provider == "anthropic_messages_compatible":
            defaults.update(
                api_key_header="x-api-key",
                api_key_prefix="",
                messages_path="/v1/messages",
            )
        return ModelEndpoint.model_validate(defaults)

    def _harness_config(self, country_id, value=None):
        from iag.harness import HarnessConfig

        value = value or self.empire_config(country_id)
        config = {}
        for name, role in value.get("roles", {}).items():
            endpoint = self._endpoint(
                country_id, name, role.get("model", role.get("endpoint", {}))
            )
            if endpoint:
                config["supreme" if name == "supreme_leader" else name] = {
                    "endpoint": endpoint,
                    "reasoning_effort": role.get("reasoning_effort", "low"),
                    "system_prompt": role.get("system_prompt", ""),
                    "request_options": role.get("request_options", {}),
                }
        config["experts"] = []
        for i, expert in enumerate(value.get("experts", [])):
            endpoint = self._endpoint(
                country_id,
                "expert/" + str(i),
                expert.get("model", expert.get("endpoint", {})),
            )
            if endpoint:
                config["experts"].append(
                    {
                        "expert_id": expert.get("expert_id", f"expert-{i}"),
                        "endpoint": endpoint,
                        "reasoning_effort": expert.get("reasoning_effort", "low"),
                        "system_prompt": expert.get("system_prompt", ""),
                        "request_options": expert.get("request_options", {}),
                    }
                )
        config["leader_review_interval_years"] = value.get(
            "leader_review_interval_years", 4
        )
        return HarnessConfig.model_validate(config)

    def harness(self, country_id):
        from iag.harness import AgentHarness

        with self._lock:
            key = (self.session_id, country_id)
            if self._harness is None:
                options = {
                    "tool_provider": self.tools,
                    "submit_callback": self.submit,
                    "verify_callback": self.verify,
                    "dispatch_allowed": self.dispatch_allowed,
                    "application_resolver": self.resolve_application,
                }
                if self.completion_fn:
                    options["completion_fn"] = self.completion_fn
                # Crash recovery belongs to process startup, once for all empires.
                self._harness = AgentHarness(
                    self.data_dir / "harness.sqlite3", **options
                )
            if key not in self.harnesses:
                self._harness.register_empire(
                    self.session_id,
                    str(country_id),
                    metadata={
                        "name": next(
                            e["name"]
                            for e in self.empires()
                            if e["country_id"] == country_id
                        )
                    },
                )
                self._harness.configure_empire(
                    self.session_id,
                    str(country_id),
                    config=self._harness_config(country_id),
                )
                self.harnesses[key] = self._harness
            return self._harness

    def resolve_application(self, session_id, country_id, action_type, role, arguments):
        self.require_scope(session_id, country_id)
        if action_type == "military_create_operation":
            return "fleet_operations"
        if action_type == "diplomacy_action":
            return "etc"
        if self.native_ports.adapters:
            return self.native_ports.owner(session_id, country_id, action_type)
        catalog = self.executor.capabilities()
        owners = {
            tool["application_id"]
            for tool in catalog["tools"]
            if tool["action_type"] == action_type
        }
        if len(owners) == 1:
            return next(iter(owners))
        return None

    def autonomous_domain_allowed(self, country_id, action_type):
        if not self.empire_enabled(int(country_id)):
            return False, "Empire is not enabled for governance."
        config = self.empire_config(int(country_id))
        granted = set(config.get("allowed_actions", []))
        authorized = bool(config.get("execution_authorized", False)) and (
            "*" in granted or action_type in granted
        )
        return authorized, (
            "Autonomous domain action requires an explicit execution grant."
            if not authorized
            else "authorized"
        )

    def dispatch_allowed(self, session_id, country_id, task):
        self.require_scope(session_id, country_id)
        action = task.get("action", {})
        action_type = action.get("action_type") or task.get("action_type")
        if action_type in {"military_create_operation", "diplomacy_action"}:
            allowed, reason = self.autonomous_domain_allowed(country_id, action_type)
            return {"allowed": allowed, "reason": reason}
        if not self.empire_enabled(int(country_id)):
            return {"allowed": False, "reason": "Empire is not enabled for governance."}
        country = int(country_id)
        if self.native_ports.adapters:
            application = self.native_ports.owner(session_id, country_id, action_type)
            allowed, reason = self.autonomous_domain_allowed(country, action_type)
            return {"allowed": bool(application) and allowed, "reason": reason if application else "No current native Application capability"}
        try:
            self.gate.check("game_write", actor_country_id=country)
        except RuntimeError as error:
            return {"allowed": False, "reason": str(error)}
        application = task.get("application_id") or self.resolve_application(
            session_id,
            country_id,
            action_type,
            task.get("role"),
            action.get("arguments", {}),
        )
        if application is None:
            return {
                "allowed": False,
                "reason": "Native capability is not currently registered.",
            }
        authority = self.executor.authority(country, application)
        allowed = (
            authority.execution_authorized
            and action_type in authority.granted_action_types
        )
        return {
            "allowed": allowed,
            "reason": "Player action grant is absent or revoked."
            if not allowed
            else "authorized",
        }

    def visible(self, country_id):
        self.require_scope(self.session_id, country_id)
        root = self.settings().get("game_root")
        return self.observations.visible(country_id, Path(root) if root else None)

    def submit(self, request):
        raw = public_value(request)
        self.require_scope(raw["session_id"], raw["country_id"])
        country = int(raw["country_id"])
        action = raw["action_type"]
        if action not in {"military_create_operation", "diplomacy_action"} and self.native_ports.adapters:
            allowed, reason = self.autonomous_domain_allowed(country, action)
            if not allowed:
                raise SessionWriteDenied(reason)
            return self.native_ports.submit(request)
        if action in {"military_create_operation", "diplomacy_action"}:
            allowed, reason = self.autonomous_domain_allowed(country, action)
            if not allowed:
                raise SessionWriteDenied(reason)
            request_id = (
                "domain-"
                + hashlib.sha256(
                    f"{raw['session_id']}/{country}/{raw['idempotency_key']}".encode()
                ).hexdigest()
            )
            fresh, record = self.store.claim_execution(
                request_id,
                self.session_id,
                country,
                {"action_type": action, "arguments": raw["arguments"]},
            )
            if not fresh:
                if record["result"]:
                    return json.loads(record["result"])
                raise RuntimeError(
                    "Domain dispatch has an uncertain outcome; inspect it before resubmission."
                )
            try:
                allowed, reason = self.autonomous_domain_allowed(country, action)
                if not allowed:
                    raise SessionWriteDenied(reason)
                if action == "military_create_operation":
                    result = self.military_action(
                        country,
                        {
                            **raw["arguments"],
                            "operation": "create_operation",
                            "operation_id": request_id,
                        },
                        plan_only=True,
                    )
                else:
                    arguments = raw["arguments"]
                    payload = {
                        **arguments.get("payload", {}),
                        "action": arguments["action"],
                        "request_id": str(uuid.uuid5(uuid.NAMESPACE_URL, request_id)),
                    }
                    result = self.diplomacy_action(country, payload)
            except Exception as error:
                receipt = {
                    "accepted": False,
                    "verified": False,
                    "run_id": request_id,
                    "error": str(error),
                    "evidence": {"exception": type(error).__name__},
                }
                self.store.finish_execution(request_id, receipt, "uncertain")
                raise
            domain_failed = (
                not isinstance(result, dict)
                or result.get("ok") is False
                or result.get("success") is False
                or result.get("accepted") is False
                or (
                    bool(result.get("error"))
                    and not any(
                        result.get(key) is True for key in ("ok", "success", "accepted")
                    )
                )
            )
            if domain_failed:
                receipt = {
                    "accepted": False,
                    "verified": False,
                    "run_id": request_id,
                    "error": str(
                        (result or {}).get("error")
                        if isinstance(result, dict)
                        else "Domain returned no object."
                    ),
                    "evidence": {"domain_result": result},
                }
                self.store.finish_execution(request_id, receipt, "rejected")
                return receipt
            receipt = {
                "accepted": True,
                "verified": True,
                "run_id": request_id,
                "evidence": {"domain_result": result},
            }
            self.store.finish_execution(request_id, receipt, "confirmed_domain_state")
            return receipt
        result = self.executor.submit(raw)
        if result.get("status") == "uncertain":
            raise RuntimeError(
                result.get("error") or "Native execution outcome is uncertain."
            )
        return {
            key: result[key]
            for key in ("accepted", "verified", "run_id", "error", "evidence")
            if key in result
        }

    def _run_empire(
        self,
        country_id,
        event=None,
        *,
        session_id=None,
        run_models=True,
        process_diplomacy=True,
    ):
        lock = self._empire_locks.setdefault(country_id, threading.Lock())
        with lock:
            self.require_scope(session_id or self.session_id, country_id)
            if not self.empire_enabled(country_id):
                return {"state": "empire_disabled", "country_id": country_id}
            observation = self.visible(country_id)
            harness = self.harness(country_id)
            try:
                political_context = self.political_context(country_id)
            except Exception as error:  # noqa: BLE001 - optional diplomacy must not block tick
                political_context = {
                    "commitments": [],
                    "relations": [],
                    "unavailable": f"{type(error).__name__}: {error}",
                }
            harness.configure_empire(
                self.session_id,
                str(country_id),
                metadata_patch={"political_context": political_context},
            )
            result = harness.tick(
                self.session_id,
                str(country_id),
                observation,
                event=event,
                run_models=run_models,
            )
            result = public_value(result)
            date_synced = self._sync_diplomacy_date() if process_diplomacy else False
            if run_models and self._diplomacy and process_diplomacy and date_synced:
                try:
                    result["diplomacy_triggers"] = self._run_diplomacy_triggers(
                        country_id, harness, observation
                    )
                except Exception as error:  # noqa: BLE001 - preserve completed harness tick
                    result["diplomacy_triggers_error"] = (
                        f"{type(error).__name__}: {error}"
                    )
            if process_diplomacy:
                result["diplomacy_game_actions"] = self._run_diplomacy_game_actions(
                    country_id, date_synced=date_synced
                )
            self.store.event(self.session_id, country_id, "harness_tick", result)
            return result

    def _run_diplomacy_triggers(self, country_id, harness, observation):
        results = []
        triggers = self.async_runtime.run(self._diplomacy.model_invocations(country_id))
        allowed, reason = self.autonomous_domain_allowed(country_id, "diplomacy_action")
        if not allowed:
            return [
                {
                    "trigger_id": trigger.get("trigger_id"),
                    "status": "pending",
                    "error": reason,
                    "grant_required": True,
                }
                for trigger in triggers[:8]
            ]
        for trigger in triggers[:8]:
            trigger_id = trigger["trigger_id"]
            try:
                context = trigger.get("context") or {}
                result = harness.run_diplomacy_trigger(
                    self.session_id,
                    str(country_id),
                    {
                        **trigger,
                        "event_id": trigger_id,
                        "event_kind": trigger.get("kind", "diplomacy_trigger"),
                        "event_chain_id": context.get("event_chain_id", trigger_id),
                        "observation": observation,
                    },
                )
                if not result.get("ok"):
                    results.append(
                        {
                            "trigger_id": trigger_id,
                            "error": result.get("error"),
                            "retryable": bool(result.get("retryable", True)),
                        }
                    )
                    continue
                response = result.get("response", {})
                actions = (
                    response.get("actions") if isinstance(response, dict) else None
                )
                if not isinstance(actions, list) or any(
                    not isinstance(item, dict) for item in actions
                ):
                    evidence = {
                        "trigger_id": trigger_id,
                        "error": "Diplomacy model must return an actions list.",
                        "response": response,
                        "event_chain_id": context.get("event_chain_id", trigger_id),
                    }
                    self.store.event(
                        self.session_id,
                        country_id,
                        "diplomacy_trigger_terminal_failure",
                        evidence,
                    )
                    consumed = self.async_runtime.run(
                        self._diplomacy.finish_trigger(trigger_id, country_id, [])
                    )
                    results.append(
                        {
                            "trigger_id": trigger_id,
                            "status": "failed",
                            "error": evidence["error"],
                            "evidence": evidence,
                            "terminal": consumed,
                        }
                    )
                    continue
                applied = self.async_runtime.run(
                    self._diplomacy.finish_trigger(trigger_id, country_id, actions)
                )
                results.append({"trigger_id": trigger_id, "result": applied})
            except Exception as error:  # noqa: BLE001 - isolate one diplomacy trigger
                evidence = {
                    "trigger_id": trigger_id,
                    "error": f"{type(error).__name__}: {error}",
                }
                self.store.event(
                    self.session_id, country_id, "diplomacy_trigger_error", evidence
                )
                results.append({**evidence, "retryable": True})
        return results

    def queue_job(self, kind, country_id, callback):
        with self._lock:
            completed = [
                key
                for key, value in self.jobs.items()
                if value["state"] in {"completed", "failed"}
            ]
            for key in completed[:-200]:
                self.jobs.pop(key, None)
        job_id = uuid.uuid4().hex
        session = self.session_id
        self.jobs[job_id] = {
            "job_id": job_id,
            "kind": kind,
            "session_id": session,
            "country_id": country_id,
            "state": "queued",
        }

        def run():
            self.jobs[job_id]["state"] = "running"
            try:
                result = callback()
                self.jobs[job_id].update(state="completed", result=public_value(result))
            except Exception as error:  # noqa: BLE001 - job must record failure
                self.jobs[job_id].update(state="failed", error=str(error))
                if country_id is not None:
                    self.store.message(
                        session, country_id, "system", "system", str(error)
                    )

        self.pool.submit(run)
        return dict(self.jobs[job_id])

    def session_producer(self):
        settings = self.settings()
        key = (
            settings.get("headless_session"),
            settings.get("passive_network", False),
            settings.get("native_endpoint"),
        )
        if self._session_producer is None or key != self._session_producer_key:
            if self._session_producer:
                self._session_producer.stop()
            peer = WindowsPassivePeerCollector() if key[1] else None
            self._session_producer = SessionEvidenceProducer(
                self.gate,
                native_status_provider=self.executor.native_status,
                headless_session=key[0],
                peer_collector=peer,
            )
            self._session_producer.start()
            self._session_producer_key = key
        return self._session_producer

    @_locked
    def _poll_session(self):
        # Endpoint changes and native evidence application must be atomic with
        # respect to each other; an old in-flight probe cannot reopen writes.
        return self.session_producer().poll(
            {"session_id": self.session_id, "timeline": self.observations.timeline}
        )

    def connect_game(self):
        result = self.executor.connect()
        self._poll_session()
        return {
            "runtime": result,
            "session": public_value(self.gate.status()),
            "capabilities": self.executor.capabilities(),
        }

    def chat(self, country_id, payload):
        self.require_scope(self.session_id, country_id)
        message = str(payload["message"]).strip()
        role = str(payload.get("role", "supreme_leader"))
        if role not in ROLES or not message or len(message) > 12000:
            raise ValueError("Choose a valid role and a message of 1–12000 characters.")
        self.store.message(self.session_id, country_id, role, "user", message)
        event_id = uuid.uuid4().hex
        event = {
            "event_id": event_id,
            "event_chain_id": event_id,
            "kind": "player_message",
            "payload": {
                "role": "supreme" if role == "supreme_leader" else role,
                "message": message,
            },
        }

        def invoke():
            result = self._run_empire(country_id, event, process_diplomacy=False)
            self.store.message(
                self.session_id,
                country_id,
                role,
                "assistant",
                self._chat_response_text(result, role),
            )
            return result

        return {
            "job": self.queue_job("chat", country_id, invoke),
            "messages": self.store.messages(self.session_id, country_id, role),
        }

    def _ensure_rule_native_validators(self, service=None):
        service = service or self._rules
        if service is None:
            return
        for tool in self.executor.capabilities().get("tools", []):
            if str(tool.get("backend_id")) != "native_runtime":
                continue
            capability = str(tool.get("semantic_capability") or "")
            if not capability or service.native_validator(capability) is not None:
                continue
            service.register_native_validator(
                capability,
                self.validate_native_rule_candidate,
                source="platform.broker.validate_native_action",
            )

    def validate_native_rule_candidate(self, candidate):
        from iag.rules.candidates import NativeCandidateEvidence

        def evidence(native_is_valid, status, detail):
            return NativeCandidateEvidence(
                session_id=candidate.session_id,
                country_id=candidate.country_id,
                snapshot_sha256=candidate.snapshot_sha256,
                world_identity=candidate.world_identity,
                native_game_date=candidate.native_game_date,
                rule_package_fingerprint=candidate.rule_package_fingerprint,
                candidate_id=candidate.candidate_id,
                native_is_valid=native_is_valid,
                status=status,
                detail=detail,
                validator_identity="native-runtime:unknown",
                sdk_fingerprint=None,
            )

        if candidate.world_identity is None or candidate.native_game_date is None:
            return evidence(
                None, "unsupported", "native world identity or game date is unavailable"
            )
        try:
            native = self.executor.native_status()
        except Exception as error:  # noqa: BLE001 - unsupported native runtime fails closed
            return evidence(
                None,
                "unsupported",
                f"native status unavailable: {type(error).__name__}: {error}",
            )
        if native is None:
            return evidence(None, "unsupported", "native runtime is unavailable")
        if (
            native.world_id != candidate.world_identity
            or native.game_date != candidate.native_game_date
        ):
            return evidence(
                False, "stale_context", "native world identity or game date changed"
            )
        try:
            validation = self.executor.validate_native_action(
                request_id=f"rules-{candidate.candidate_id[:48]}",
                action_type=candidate.action_type,
                action_version=candidate.action_version,
                country_id=candidate.country_id,
                world_id=candidate.world_identity,
                game_date=candidate.native_game_date,
                target=dict(candidate.parameters),
            )
        except Exception as error:  # noqa: BLE001 - unsupported platform fails closed
            return evidence(
                None,
                "unsupported",
                f"native validation unavailable: {type(error).__name__}: {error}",
            )
        if (
            bool(getattr(validation, "submitted", False))
            or bool(getattr(validation, "dispatched", False))
            or bool(getattr(validation, "execution_verified", False))
        ):
            return evidence(False, "unsupported", "native validation was not read-only")
        authority_verified = bool(
            validation.actor_authority_verified and validation.target_authority_verified
        )
        native_is_valid = validation.native_is_valid is True and authority_verified
        detail = validation.detail
        if not authority_verified:
            detail = (
                detail + "; " if detail else ""
            ) + "native actor/target authority proof is incomplete; "
            detail += f"actual_native_is_valid={validation.native_is_valid!r}"
        return NativeCandidateEvidence(
            session_id=candidate.session_id,
            country_id=candidate.country_id,
            snapshot_sha256=candidate.snapshot_sha256,
            world_identity=candidate.world_identity,
            native_game_date=candidate.native_game_date,
            rule_package_fingerprint=candidate.rule_package_fingerprint,
            candidate_id=candidate.candidate_id,
            native_is_valid=native_is_valid,
            status=validation.status if authority_verified else "unsupported",
            detail=detail,
            validator_identity=f"native-runtime:{getattr(native, 'build_id', 'unknown')}",
            sdk_fingerprint=None,
        )

    def rule_toolbox(self, country_id):
        from iag.rules.tools import RuleToolbox

        self.require_scope(self.session_id, country_id)
        base = self.rules()
        self._ensure_rule_native_validators(base)
        key = (self.session_id, str(country_id))
        scoped = self._rule_scopes.get(key)
        if scoped is None or scoped._service is not base:
            scoped = _CountryScopedRuleService(base, self.session_id, country_id)
            self._rule_scopes[key] = scoped
        return RuleToolbox(scoped, world_provider=lambda: self.rules_world(country_id))

    @staticmethod
    def _chat_response_text(result, role):
        response_role = "supreme" if role == "supreme_leader" else role
        if isinstance(result, dict):
            for item in result.get("role_responses", []):
                if isinstance(item, dict) and item.get("role") == response_role:
                    message = str(item.get("message") or "").strip()
                    if message:
                        return message
            errors = [str(item) for item in result.get("errors", []) if str(item)]
            if errors:
                return (
                    "The selected department could not complete the request: "
                    + "; ".join(errors)
                )
            if result.get("state") == "empire_disabled":
                return "This empire is not enabled for governance."
        return "The selected department returned no response."

    def rules(self):
        # A real mod collection can take minutes to index. Serialize builds,
        # while allowing status, session gates and other empires to keep working.
        with self._rules_build_lock:
            from iag.rules import RuleService

            with self._lock:
                if self._rules is not None:
                    return self._rules
                generation = self._rules_generation
                settings = self.settings()
            rule_config = settings.get("rules", {})
            if not settings.get("game_root"):
                raise ValueError(
                    "Configure the game installation path before indexing rules."
                )
            explicit_mods = "enabled_mods" in settings
            built = RuleService(
                game_root=settings["game_root"],
                enabled_mods=settings.get("enabled_mods", []),
                read_launcher_order=bool(
                    settings.get(
                        "read_launcher_order",
                        rule_config.get("read_launcher_order", not explicit_mods),
                    )
                ),
                dlc_load_path=settings.get(
                    "dlc_load_path", rule_config.get("dlc_load_path")
                ),
                order_source=str(
                    settings.get(
                        "order_source", rule_config.get("order_source", "configured")
                    )
                ),
                game_version=settings.get("game_version", "unknown"),
                user_data_dir=settings.get("mod_user_data_dir"),
                parser=settings.get("rules_parser"),
                database_path=self.data_dir / "rules.sqlite3",
                capability_registry=self.executor.broker,
            )
            try:
                self._ensure_rule_native_validators(built)
                with self._lock:
                    if generation != self._rules_generation or self._stop.is_set():
                        raise RuntimeError(
                            "Rules configuration changed during indexing; retry the query."
                        )
                    self._rules = built
            except BaseException:
                built.close()
                raise
            return built

    def query_rules(self, payload):
        key = str(payload.get("key") or "").strip()
        query_text = str(payload.get("query") or "").strip()
        if not key and not query_text:
            raise ValueError("Rules query requires a non-empty key or query.")
        service = self.rules()
        rows = (
            service.lookup(key, family=payload.get("kind"))
            if key
            else service.search(
                query_text,
                family=payload.get("kind"),
                limit=int(payload.get("limit", 20)),
            )
        )
        return {
            "results": [public_value(r) for r in rows],
            "package": public_value(service.package),
        }

    def rules_world(self, country_id):
        from iag.rules.candidates import ParameterChoice, ScopedWorldView

        observation = self.visible(country_id)
        try:
            native = self.executor.native_status()
        except Exception:  # noqa: BLE001 - native rules evidence fails closed
            native = None
        world_identity = getattr(native, "world_id", None)
        native_game_date = getattr(native, "game_date", None)
        military = observation["domains"].get("military", {})
        choices = {
            "country_id": (ParameterChoice(country_id, "empire_identity", "country"),)
        }
        objects = {}
        for field, rows, id_field, kind in (
            ("fleet_id", military.get("fleets", []), "fleet_id", "fleet"),
            ("system_id", military.get("systems", []), "system_id", "system"),
        ):
            identifiers = tuple(
                int(r[id_field]) for r in rows if r.get(id_field) is not None
            )
            objects[kind] = frozenset(identifiers)
            choices[field] = tuple(
                ParameterChoice(value, "scoped_save", kind, kind, value)
                for value in identifiers
            )

        def current():
            snapshot = self.observations.snapshot
            if (
                snapshot is None
                or snapshot.identity.sha256 != observation["snapshot_id"]
            ):
                return False
            if self.session_id != observation["session_id"]:
                return False
            if world_identity is None or native_game_date is None:
                return True
            latest = self.executor.native_status()
            return bool(
                latest is not None
                and latest.world_id == world_identity
                and latest.game_date == native_game_date
            )

        return ScopedWorldView.from_observation(
            observation,
            parameter_options=choices,
            objects=objects,
            world_identity=world_identity,
            native_game_date=native_game_date,
            current=current,
        )

    @_locked
    def military(self):
        if self._military is None:
            from iag.military import MilitaryService

            self._military = MilitaryService(self.data_dir / "military.sqlite3")
        return self._military

    def military_authority(self, country_id):
        authority = self.executor.authority(country_id, "fleet_operations")
        try:
            self.gate.check("game_write", actor_country_id=country_id)
        except RuntimeError:
            return authority.model_copy(update={"execution_authorized": False})
        return authority

    def military_status(self, country_id):
        self.require_scope(self.session_id, country_id)
        if not self.empire_enabled(country_id):
            raise PermissionError("Military status is disabled for this empire.")
        status = self.military().status(self.session_id, country_id)
        try:
            galaxy = self.observations.galaxy_map(country_id)
        except (ValueError, RuntimeError):
            galaxy = {"systems": [], "edges": []}
        return {**public_value(status), "map": galaxy}

    def military_action(self, country_id, payload, *, plan_only=False):
        self.require_scope(self.session_id, country_id)
        if not self.empire_enabled(country_id):
            raise PermissionError("Military operations are disabled for this empire.")
        operation = payload.get("operation")
        service = self.military()
        arguments = {
            k: v for k, v in payload.items() if k not in {"operation", "country_id"}
        }
        if operation == "create_group":
            operation_id = arguments.pop("operation_id", None)
            return service.create_group(
                self.session_id,
                country_id,
                arguments,
                operation_id=operation_id,
                world=self.visible(country_id),
            )
        if operation == "create_operation":
            return service.create(
                self.session_id,
                country_id,
                arguments,
                self.visible(country_id),
                authority=self.military_authority(country_id),
                executor=None if plan_only else self.executor.submit_prepared,
            )
        if operation == "edit_operation":
            operation_id = arguments.pop("operation_id")
            return service.edit(
                self.session_id,
                country_id,
                operation_id,
                world=self.visible(country_id),
                **arguments,
            )
        if operation in {"release_task", "release_control"}:
            operation_id = arguments.pop("operation_id", None)
            return service.release(
                self.session_id,
                country_id,
                operation_id,
                scope="task" if operation == "release_task" else "control",
                **arguments,
            )
        raise ValueError("Unknown military operation.")

    @_locked
    def diplomacy(self):
        if self._diplomacy is None:
            from iag.diplomacy import DiplomacyAdapter
            from iag.diplomacy.contracts import SessionConfig

            config = dict(self.settings().get("diplomacy", {}))
            identities = config.pop("countries", [])
            if not identities:
                identities = [
                    {"country_id": str(item["country_id"]),
                     "display_name": item.get("name") or str(item["country_id"]),
                     "mxid": f"@country-{item['country_id']}:ogas.local",
                     "control": "human"}
                    for item in self.empires()
                ]
            claimable_countries = config.pop("claimable_countries", [])
            policies = dict(config.pop("policies", {}) or {})
            start_date = config.pop("start_date", None) or self.observations.game_date
            config = {
                k: v
                for k, v in config.items()
                if k
                in {
                    "transport_mode",
                    "matrix_homeserver",
                    "matrix_user_id",
                }
            }
            for key in ("matrix_access_token",):
                secret = self.secrets.get("diplomacy/" + key)
                if secret:
                    config[key] = secret
            adapter = DiplomacyAdapter(self.data_dir / "diplomacy", **config)
            try:
                self.async_runtime.run(adapter.start())
                restored = getattr(adapter, "_service", None)
                if restored is not None and restored.start_date is not None:
                    start_date = restored.start_date.model_dump()
                if identities and start_date:
                    for identity in identities:
                        key = (
                            str(identity.get("country_id"))
                            if identity.get("country_id") is not None
                            else ""
                        )
                        if not key or key in policies:
                            continue
                        try:
                            prompt = str(
                                self.empire_config(int(key))
                                .get("roles", {})
                                .get("diplomacy", {})
                                .get("system_prompt")
                                or ""
                            ).strip()
                        except (ValueError, KeyError, TypeError):
                            prompt = ""
                        if prompt:
                            policies[key] = prompt
                    self.async_runtime.run(
                        adapter.configure_session(
                            SessionConfig(
                                session_id=self.session_id,
                                start_date=start_date,
                                countries=identities,
                                claimable_countries=claimable_countries,
                                policies=policies,
                            )
                        )
                    )
            except Exception as error:
                try:
                    self.async_runtime.run(adapter.close())
                except Exception as cleanup_error:  # noqa: BLE001 - preserve the original setup error
                    error.add_note(f"Diplomacy cleanup also failed: {cleanup_error}")
                raise
            self._diplomacy = adapter
        return self._diplomacy

    def diplomacy_status(self, country_id):
        self.require_scope(self.session_id, country_id)
        if not self.empire_enabled(country_id):
            raise PermissionError("Diplomacy is disabled for this empire.")
        result = self.async_runtime.run(self.diplomacy().desktop_get(country_id))
        result["game_executions"] = self.diplomacy_war.records(country_id)
        return result

    def diplomacy_action(self, country_id, payload, *, operator=False):
        self.require_scope(self.session_id, country_id)
        if not self.empire_enabled(country_id):
            raise PermissionError("Diplomacy is disabled for this empire.")
        # Stamp formal decisions with the current observation, before evaluating
        # whether a response met its ultimatum deadline.
        date_synced = self._sync_diplomacy_date()
        formal = payload.get("action") == "mail_submit" or (
            payload.get("action") == "mail_send"
            and payload.get("msg_type") in {"ultimatum", "response", "declaration"}
        )
        if formal and not date_synced:
            raise RuntimeError("Synchronize the current game date before sending a formal diplomatic decision.")
        result = self.async_runtime.run(
            self.diplomacy().desktop_post(country_id, payload, **({"operator": True} if operator else {}))
        )
        result["game_actions"] = self._run_diplomacy_game_actions(
            country_id, date_synced=date_synced
        )
        return result

    def verify(self, request, receipt):
        if request.application_id in self.native_ports.adapters:
            return self.native_ports.verify(request, receipt)
        return self.executor.verify(request, receipt)

    def _sync_diplomacy_date(self):
        """Synchronize the diplomacy clock before any pending game write."""

        if not self.observations.game_date:
            return False
        try:
            adapter = self.diplomacy()
            self.async_runtime.run(
                adapter.update_game_date(self.observations.game_date)
            )
            self.errors.pop("diplomacy", None)
            return True
        except Exception as error:  # noqa: BLE001 - optional service cannot stop observation
            self.errors["diplomacy"] = f"{type(error).__name__}: {error}"
            return False

    def _run_diplomacy_game_actions(self, country_id, *, date_synced=False):
        if (
            not date_synced
            or self._diplomacy is None
        ):
            return []
        try:
            result = self.diplomacy_war.tick(country_id)
            self.errors.pop(f"diplomacy_war/{country_id}", None)
            return result
        except Exception as error:  # noqa: BLE001 - preserve accepted mail and other domains
            self.errors[f"diplomacy_war/{country_id}"] = str(error)
            return [{"status": "blocked", "verified": False, "error": str(error)}]

    def political_context(self, country_id):
        try:
            return self.async_runtime.run(
                self.diplomacy().political_context(country_id)
            )
        except (RuntimeError, ValueError) as error:
            return {"commitments": [], "relations": [], "unavailable": str(error)}

    def tick(self, *, run_models=True):
        if not self._tick_lock.acquire(blocking=False):
            return {"state": "tick_running"}
        try:
            previous_timeline = self.observations.timeline
            changed = self.observations.update(self.settings(), self.session_id)
            self.errors.pop("observation", None)
            if previous_timeline != self.observations.timeline:
                self.gate.invalidate("save_timeline_reloaded")
            self._poll_session()
            diplomacy_date_synced = self._sync_diplomacy_date()
            jobs = []
            for empire in self.empires():
                country = empire["country_id"]
                if not self.empire_enabled(country):
                    continue
                self._run_diplomacy_game_actions(
                    country, date_synced=diplomacy_date_synced
                )
                if self._military:
                    try:
                        self.executor.broker.refresh_native_capabilities()
                        self._military.capabilities = self.executor.broker.capabilities()
                        self._military.tick(
                            self.session_id,
                            country,
                            world=self.visible(country),
                            authority=self.military_authority(country),
                            executor=self.executor.submit_prepared,
                        )
                    except (ValueError, RuntimeError) as error:
                        self.errors[f"military/{country}"] = str(error)
                with self._lock:
                    active = any(
                        job["session_id"] == self.session_id
                        and job["country_id"] == country
                        and job["state"] in {"queued", "running"}
                        for job in self.jobs.values()
                    )
                if not active:
                    models = bool(
                        changed
                        and run_models
                        and self.settings().get("autonomy_enabled", False)
                    )
                    session = self.session_id
                    jobs.append(
                        self.queue_job(
                            "governance",
                            country,
                            lambda c=country, s=session, m=models: self._run_empire(
                                c, session_id=s, run_models=m
                            ),
                        )
                    )
            return {
                "changed": changed,
                "game_date": self.observations.game_date,
                "jobs": jobs,
            }
        except (OSError, ValueError, RuntimeError) as error:
            self.errors["observation"] = str(error)
            self.gate.invalidate("observation_unavailable")
            return {"state": "observation_unavailable", "error": str(error)}
        finally:
            self._tick_lock.release()

    def status(self):
        session = public_value(self.gate.status())
        session.update(
            session_id=self.session_id,
            game_date=self.observations.game_date,
            snapshot_id=self.observations.snapshot.identity.sha256
            if self.observations.snapshot
            else None,
        )
        return {
            "version": "0.7.0a1",
            "session": session,
            "empires": self.empires(),
            "available_countries": self.observations.countries(),
            "empire_selection": self.empire_selection(),
            "jobs": [
                job
                for job in list(self.jobs.values())
                if job.get("session_id") == self.session_id
            ][-100:],
            "errors": dict(self.errors),
            "services": {
                "backend": "running",
                "scheduler": "running" if self._thread else "manual",
                "diplomacy": "running" if self._diplomacy else "inactive",
            },
            "modules": self.modules.status()["modules"],
        }

    def start(self):
        def loop():
            while not self._stop.is_set():
                self.tick()
                self._stop.wait(
                    max(1, min(float(self.settings().get("poll_seconds", 3)), 60))
                )

        self._thread = threading.Thread(target=loop, name="ogas-game-date", daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.pool.shutdown(wait=True, cancel_futures=True)
        if self._session_producer:
            self._session_producer.stop()
        if self._diplomacy:
            self.async_runtime.run(self._diplomacy.close())
        if self._rules:
            self._rules.close()
        for harness in self.harnesses.values():
            close = getattr(harness, "close", None)
            if close:
                close()
        self.async_runtime.close()
        self.store.close()
