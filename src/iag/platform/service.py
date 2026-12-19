"""The single composition root shared by Electron, the scheduler and domain services."""

from __future__ import annotations
from iag.core.tool_timing import acquire, batch, phase, timed

from iag.stellaris.execution.session_admission import player_session

import copy
import dataclasses
import hashlib
import io
import json
import math
import re
import sys
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path

from iag.infrastructure.llm.model_pool import ModelEndpoint
from iag.stellaris.execution.broker import ReadOnlyPlanningDenied
from iag.platform.session_policy import (
    LiveSessionGate,
    SessionEpoch,
    SessionEvidenceProducer,
    SessionWriteDenied,
    WindowsPassivePeerCollector,
)

from .agent_history import History, suffix
from .async_runtime import AsyncRuntime
from . import campaign_binding
from .bridge import PLATFORM_VERSION, BridgeService, snapshot_meta
from . import diplomacy_dialogue as dialogue
from . import desktop_managed
from .diplomacy_war import DiplomacyWarCoordinator
from .execution import PlatformExecutor
from .launch import (NORMAL_PIPE_SCHEME, REASONS, LaunchOrchestrator, LaunchPaths,
                     normal_pipe_for_executable, uses_installation_pipe)
from .launch_host import SystemLaunchHost
from .modules import ModuleManager
from .observation import APPLICATION_DOMAINS, ObservationSource
from .secrets import SecretStore
from .store import PlatformStore

ROLES = ("supreme_leader", "economy", "diplomacy", "military")
# Used only when the player set no limit and the endpoint's model list reports none.
MODEL_WINDOW_TOKENS = 200_000
MODEL_OUTPUT_TOKENS = 16_384
RULE_CONFIG_KEYS = frozenset(
    {
        "rules",
        "game_root",
        "game_executable",
        "game_version",
        "enabled_mods",
        "read_launcher_order",
        "dlc_load_path",
        "order_source",
        "rules_parser",
        "mod_user_data_dir",
    }
)
# Features unavailable in read-only planning mode (T-013 semantics), reported by the status API.
READ_ONLY_RESTRICTED_FEATURES = (
    "game_connection", "game_actions", "autonomous_execution", "native_queries",
    "native_rule_validation", "military_operations", "diplomacy_actions", "galaxy_meeting",
)
READ_ONLY_AVAILABLE_FEATURES = ("save_observation", "chat", "advisory_plans", "rules_query", "playsets")
SESSION_LAUNCH_STATES = frozenset({"launched", "launched_plain", "launched_degraded", "uncertain"})
_CHAT_RULES_CONTEXT = ContextVar("chat_rules_context", default=None)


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

    def contextual_catalog(self, session_id, country_id):
        from .automatic_planning import PLANNING

        view = PLANNING.get()
        if view is None:
            return None
        self.service.require_scope(session_id, country_id)
        from .domain_directory import tools
        return [*view.catalog(), *tools(view.department)]

    def catalog(self, *, session_id, country_id, every_action=False, queries_only=False):
        """``every_action`` lists actions whether or not they can run this instant; an agent
        keeps a stable tool set and learns from the call itself why one cannot run now."""
        self.service.require_scope(session_id, country_id)
        result = [
            {
                "name": "observe_empire",
                "description": (
                    "Read this empire's visible state from the current save. Economy includes population "
                    "categories and saved market evidence; Economy and Military include the owned leader roster. "
                    "Market evidence is dated; a current quote comes from Native market inspection."
                ),
                "domain": "general",
                "read_only": True,
                "parameters": {
                    "type": "object",
                    "properties": {"domain": {
                        "type": "string", "enum": ["economy", "research", "military", "diplomacy"],
                        "description": "One domain. Leave it out for all four."}},
                    "additionalProperties": False,
                },
            },
            {
                "name": "political_context",
                "description": (
                    "Read the optional Galaxy Meeting backend's formal commitments and fulfillment. "
                    "This is not the Native Session action catalog or a check of game diplomacy legality."
                ),
                "domain": "diplomacy",
                "read_only": True,
            },
            {
                "name": "military_status",
                "description": "Inspect fleets, fronts, active wars, plan revisions and progress. Use fleet_plan for orders.",
                "domain": "military",
                "read_only": True,
                **({"application_id": "fleet_operations"} if self.service.read_only_planning else {}),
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
        # Discovery must not advertise an uninitialized/failed optional writer.
        # Native diplomatic contracts are supplied separately by NativePorts.
        if self.service._diplomacy is None or self.service.errors.get("diplomacy"):
            result = [tool for tool in result if tool["name"] != "diplomacy_action"]
        elif self.service._political_planning_allowed(country_id)[0]:
            actions = self.service._political_action_contracts(country_id)["actions"]
            writer = next(tool for tool in result if tool["name"] == "diplomacy_action")
            writer["application_id"] = "etc"
            writer["parameters"]["properties"]["action"]["enum"] = list(actions)
            writer["description"] += " Custom politics is independent of Native commands. Discover exact payloads with inspect_diplomacy_actions."
            result.append({"name": "inspect_diplomacy_actions", "domain": "diplomacy", "application_id": "etc",
                           "read_only": True, "tags": ["observation_detail"],
                           "description": "Read Galaxy Meeting business action contracts. No action parameter lists all operations; selecting an action returns its payload schema and actual semantics. Not a Native catalog or execution.",
                           "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": list(actions)}}, "additionalProperties": False}})
        from .domain_directory import tools
        result.extend(tools())
        from iag.rules.tools import RULE_TOOL_DEFINITIONS

        for item in RULE_TOOL_DEFINITIONS:
            function = item["function"]
            name = function["name"]
            if self.service.read_only_planning and name == "rules_validate_candidate":
                continue
            scope = {"domain": "general"}
            if self.service.read_only_planning and name in {
                "rules_catalog", "rules_field", "rules_references", "rules_search", "rules_lookup", "rules_conditions", "rules_source"
            }:
                scope = {"domain": "economy", "application_id": "economy_governance"}
            result.append({**function, **scope, "read_only": True})
        if self.service._in_diplomacy_dialogue(country_id):
            return [tool for tool in result if tool["name"] in dialogue.READ_TOOLS
                    or tool["name"] == "diplomacy_action" and self.service._political_planning_allowed(country_id)[0]]
        if not every_action:
            result = [tool for tool in result if tool.get("read_only", True)
                      or self.service.autonomous_domain_allowed(country_id, tool["name"])[0]]
        if self.service.read_only_planning:
            return [tool for tool in result if tool["read_only"]]
        if self.service.native_ports.adapters:
            if queries_only:
                return result + self.service.native_ports.catalog(session_id, country_id, queries_only=True)
            return result + self.service.native_ports.catalog(session_id, country_id)
        capabilities = self.service.executor.capabilities()
        for tool in capabilities["tools"]:
            if not every_action and not self.service.autonomous_domain_allowed(country_id, tool["action_type"])[0]:
                continue
            spec = self.service.executor.broker.registry.get(
                tool["action_type"], tool["action_version"]
            )
            domain = {
                "economy_governance": "economy",
                "fleet_operations": "military",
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

    @staticmethod
    def domains(name, arguments):
        """The domains a query reads from the running game before it answers; None reads nothing."""
        from .domain_directory import DIRECTORY
        from .observation import APPLICATION_DOMAINS, DOMAINS, action_domains

        if name == "observe_empire":
            domain = str(arguments.get("domain") or "").strip().lower()
            return (DOMAINS | {"research"}) & {domain} if domain else DOMAINS
        if name == "military_status":
            return frozenset({"military"})
        if name == "inspect_domain_situation_log":
            if arguments.get("action") == "set_situation_approach":
                return frozenset({"situations"})
            return frozenset({"economy", "first_contacts", "situations", "own_fleets"})
        if name == "inspect_domain_fleet_orders":
            return frozenset({"ships"})
        if name == "inspect_domain_construction_queues":
            return frozenset({"economy", "shipyards"})
        if name == "inspect_domain_system":
            return frozenset({"military", "economy"})
        if name.startswith("inspect_domain_"):
            entry = DIRECTORY.get(name.removeprefix("inspect_domain_"))
            return frozenset({entry.domain}) if entry else None
        application, _, query = name.partition("__")
        if query in ("inspect_player_topbar", "inspect_fleet_navigation"):
            # The native query reads the current actor and route in its own frame.
            return frozenset()
        if query == "inspect_diplomatic_menu":
            return frozenset({"relations"})
        if query == "search_construction_candidates":
            return frozenset({"economy"})
        if query == "inspect_market_trade":
            return frozenset({"market"})
        if query == "inspect_native_instances" and application in APPLICATION_DOMAINS:
            return action_domains(application, arguments.get("action_type"))
        return APPLICATION_DOMAINS.get(application) if query else None

    def read_for_query(self, session_id, country_id, domains, *, briefing=False):
        # Event and voting menus enumerate their own current native windows.
        if domains == frozenset():
            return
        from .observation import covered_domains
        reads = batch.get()
        if reads is None or not domains:
            self.service.read_now(country_id, domains, share=True)
            return
        scope = (session_id, country_id, self.service.observations.timeline)
        if reads.get("briefing") and not briefing:
            reads.clear()  # A dated report cannot authorize a quote or an order.
        if reads.get("scope") != scope:
            reads.clear()
            reads.update(scope=scope, domains=set(), since=time.monotonic())
            from .office_tasks import ROUTINE_TICK
            tick = ROUTINE_TICK.get()
            if tick:
                ROUTINE_TICK.set(None)  # Only the first batch, never a readback after dispatch.
                if tick[:3] == scope and self.service.observations.live_active():
                    if briefing:
                        # The scheduler sampled each country separately. Its clock
                        # can already be ahead by the time the routine starts.
                        frame = self.service.observations.review_world(country_id)
                        if frame and frame.country_id == country_id:
                            reads.update(world=frame, briefing=True)
                            reads["domains"] = covered_domains(
                                key for key, stamp in frame.domain_timestamps.items()
                                if stamp["game_date"] == frame.game_date)
                            if domains <= reads["domains"]:
                                return frame
                            reads.pop("briefing")
                            reads["domains"].clear()
                    world = self.service.observations.world(country_id)
                    if world and world.game_date >= tick[3] and world.country_id == country_id:
                        reads["world"] = world
                        reads["domains"] = covered_domains(
                            key for key, stamp in world.domain_timestamps.items()
                            if stamp["game_date"] == world.game_date and stamp["status"] == "read")
        missing = domains - reads["domains"]
        if missing:
            source = self.service.observations
            if missing == {"building_queues"}:
                if not reads["domains"] and source.live_active():
                    point = source.building_queues_snapshot(country_id)
                    if point is not None:
                        reads.update(world=point, point_domains=set(missing))
                        reads["domains"].update(missing)
                        return point
                domains = {"economy"}
            if (not reads["domains"] and missing in (
                    {"research"}, {"government"}, {"situations"}, {"market"}, {"shipyards"})
                    and source.live_active()):
                point = (source.shipyards_snapshot(country_id) if "shipyards" in missing
                         else source.situation_snapshot(country_id) if "situations" in missing
                         else source.country_snapshot(country_id, market="market" in missing))
                if point is not None:
                    reads.update(world=point, point_domains=set(missing))
                    reads["domains"].update(missing)
                    return point
            # A private witness is not present in the shared reader's tables.
            reads["domains"].difference_update(reads.pop("point_domains", ()))
            missing = domains - reads["domains"]
            self.service.read_now(country_id, missing, share=True)
            source = self.service.observations
            reads["world"] = source.world(country_id)
            reads["domains"].update(covered_domains(missing))
        return reads["world"]

    def invoke(self, *, session_id, country_id, name, arguments):
        self.service.require_scope(session_id, country_id)
        from .automatic_planning import PLANNING

        if (view := PLANNING.get()) is not None:
            if not view.batch.open():
                raise SessionWriteDenied("automatic_turn_finished")
            if name.startswith("inspect_domain_"):
                from .domain_directory import DIRECTORY
                from .domain_queries import query
                key = name.removeprefix("inspect_domain_")
                if key not in DIRECTORY or view.department and DIRECTORY[key].domain != view.department:
                    raise PermissionError("domain_not_in_department")
                return query(self.service, int(country_id), key, arguments, batch=view.batch)
            if name == "observe_empire":
                return (view.batch.observation["domains"].get(arguments["domain"], {})
                        if arguments.get("domain") else view.batch.observation)
            if any(tool["name"] == name for tool in view.catalog()):
                return view.read(name, arguments)
        country_id = int(country_id)
        if self.service._in_diplomacy_dialogue(country_id) and name not in dialogue.READ_TOOLS:
            raise PermissionError(dialogue.WRITE_DENIED)
        domains = self.domains(name, arguments)
        if name == "economy_governance__search_construction_candidates" and batch.get() is not None:
            domains = {"building_queues"}
        # Only a stand-alone lookup or the first query of a script needs a
        # point refresh. Bulk searches share a single dated map until Post.
        if name == "inspect_domain_situation_log" and arguments.get("action") == "set_situation_approach":
            source = self.service.observations
            if source.live_active():
                from .domain_queries import query
                point = source.situation_snapshot(country_id)
                if point is None:
                    raise ValueError("situation_snapshot_changed")
                return query(self.service, country_id, "situation_log", arguments, point=point)
        if (name == "inspect_domain_system" and str(arguments.get("search", "")).isdecimal()
                and not arguments.get("action") and (batch.get() is None or not batch.get())):
            snapshot = self.service.observations.system_read(country_id, int(arguments["search"]))
            if snapshot is not None:
                from .domain_queries import query
                if batch.get() is not None:
                    batch.get()["point_read"] = True
                return query(self.service, country_id, "system", arguments, point=snapshot)
        if name in ("observe_empire", "military_status") or name.startswith("inspect_domain_") or name.endswith(
                ("__inspect_native_instances", "__inspect_market_trade", "__search_construction_candidates",
                 "__inspect_diplomatic_menu", "__inspect_player_topbar", "__inspect_fleet_navigation")):
            briefing = name in {"military_status", "observe_empire"} or (
                name in {"inspect_domain_situation_log", "inspect_domain_fleet_orders",
                         "inspect_domain_construction_queues"} and not arguments.get("action"))
            self.read_for_query(session_id, country_id, domains, briefing=briefing)
        else:
            self.service.read_now(country_id, domains)
        if name.startswith("inspect_domain_"):
            from .domain_queries import query
            return query(self.service, country_id, name.removeprefix("inspect_domain_"), arguments)
        if name == "observe_empire":
            domain = str(arguments.get("domain") or "").strip().lower()
            view = (self.service.focused_world(country_id, domain)[0]
                    if domain in ("economy", "diplomacy", "military", "research")
                    else self.service.visible(country_id))
            if not domain:
                return view
            if domain in view.get("errors", {}):
                return {"game_date": view["game_date"], "source": view["source"], "read_status": "failed",
                        "errors": view["errors"]}
            if domain not in view["domains"]:
                raise ValueError(f"There is no domain {arguments['domain']!r}. Choose one of {sorted(view['domains'])}.")
            return {"game_date": view["game_date"], "source": view["source"], "errors": view.get("errors", {}),
                    **view["domains"][domain]}
        if name == "political_context":
            return self.service.political_context(country_id)
        if name == "inspect_diplomacy_actions":
            self.service.require_live_game()
            allowed, reason = self.service._political_planning_allowed(country_id)
            if not allowed:
                raise PermissionError(reason)
            return self.service._political_action_contracts(country_id, arguments.get("action"))
        if name == "military_status":
            return self.service.military_status(country_id)
        if name == "rules_validate_candidate":
            self.service.require_live_game()
        if name.startswith("rules_"):
            return self.service.rule_toolbox(country_id).call(name, arguments)
        self.service.require_live_game()
        if "__" in name and self.service.native_ports.adapters:
            from iag.applications.native_discovery import ConcurrentPost
            try:
                return self.service.native_ports.invoke(session_id, country_id, name, arguments)
            except ConcurrentPost:
                if not name.endswith("__inspect_native_instances"):
                    raise
                # Discard the whole quote, including any Python batch pinned
                # before the Post. Only read-only discovery can be repeated.
                self.service.require_scope(session_id, country_id)
                if batch.get() is not None:
                    batch.get().clear()
                self.read_for_query(session_id, country_id, domains)
                with acquire(self.service.native_ports.lock, "quote_wait"):
                    self.service.require_scope(session_id, country_id)
                    return self.service.native_ports.invoke(session_id, country_id, name, arguments)
        raise ValueError("This tool is not an authorized read-only query.")


def _probe_client(pipe):
    from iag.platform.launch_host import pipe_busy, wait_for_pipe
    from iag.stellaris.execution.native_runtime import NativeRuntimeBusy, NativeRuntimeClient

    if not wait_for_pipe(pipe):
        if pipe_busy(pipe):
            raise NativeRuntimeBusy("runtime pipe is serving another request")
        raise RuntimeError("runtime pipe is not listening")
    return NativeRuntimeClient(pipe, timeout_seconds=5, response_seconds=5)


def _probe_runtime_guard(pipe):
    return _probe_client(pipe).inspect_multiplayer_guard()


def _probe_runtime_campaign_identity(pipe):
    return _probe_client(pipe).inspect_campaign_identity()


SESSION_HEARTBEAT_SECONDS = 1.5


class PlatformService:
    _DIPLOMACY_SETTINGS = {"countries", "claimable_countries", "start_date", "policies"}

    def __init__(self, data_dir: Path, *, completion_fn=None, native_adapters=(), native_capability_provider=None,
                 native_play_config=None, developer_mode=False, desktop_preferences=None, read_only_planning=False, launch_host=None,
                 guard_probe=None, campaign_probe=None, windows_desktop=False, automatic_pause=False,
                 pause_transport=None, prewarm_rules=False, prebuilt_rules=None,
                 ai_diplomacy_experiment=False, desktop_qualification=False):
        from .native_composition import ConfiguredNativeServices
        from .native_ports import NativePorts
        from .automatic_turn import AutomaticTurn
        from iag.core.paths import project_root
        self.native_composition = None
        self._operator_read_only = bool(read_only_planning)
        # Set only by the launch path; ``None`` while the session is in its default mode.
        self._degraded: dict | None = None
        self._mode_since = None
        self._native_capability_provider = native_capability_provider
        self.developer_mode = bool(developer_mode)
        self.desktop_preferences = desktop_preferences
        native_adapters = tuple(native_adapters)
        config_path = Path(native_play_config) if native_play_config is not None else Path(data_dir) / "native-play.json"
        if self.read_only_planning:
            native_adapters = ()
        elif config_path.is_file() or native_play_config is not None:
            if native_adapters:
                raise ValueError("Choose caller-owned native adapters or a trusted native-play config")
            self.native_composition = ConfiguredNativeServices.from_path(
                config_path, rules_service_factory=self.rules, queue_source=self._construction_queue_context,
                fleet_source=self._windows_fleet_observation, edition_actions=self._edition_native_actions,
                department_snapshot_source=self._windows_department_snapshot)
            native_adapters = self.native_composition.adapters
        self._desktop_native = windows_desktop and sys.platform == "win32" and self.native_composition is None and not native_adapters
        self.ai_diplomacy_experiment = bool(ai_diplomacy_experiment and self._desktop_native)
        self._desktop_qualification = bool(desktop_qualification)
        self._desktop_binding_key = None
        self._desktop_window = (0.0, None)
        self._desktop_grant_lock = threading.Lock()
        self._byoa_game_date = None
        self.native_ports = NativePorts(native_adapters, edition_actions=self._actor_native_actions)
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = PlatformStore(self.data_dir / "platform.sqlite3")
        self.secrets = SecretStore(self.data_dir / "credentials.json")
        self.modules = ModuleManager(self.data_dir / "modules", self.store)
        self.modules.activate()
        self.agent_history = History(self)
        self.observations = self._new_observation_source()
        self.gate = LiveSessionGate(
            epoch=SessionEpoch(session_id=self.session_id),
            requires_seat_fields=lambda: self._edition_seat_verification() in ("live", "offline"),
        )
        self.executor = self._make_executor()
        from iag.stellaris.mods import PlaysetService

        self.playsets = PlaysetService(self.data_dir / "mods", self._mod_environment)
        self.launch_host = launch_host or SystemLaunchHost()
        self.launcher = LaunchOrchestrator(self.launch_host, self.playsets, self.data_dir / "launch")
        self._live_native_ports = None
        self._session_launch: dict | None = None
        self._windows_native_session: dict | None = None
        # Which campaign the game is playing, verified from the runtime with save fallback (T-058 / T-070).
        self._campaign_binding: dict = campaign_binding.binding_state(None, [], game_started=False)
        self._pending_campaign_mismatch: dict | None = None
        self.gate.hold(campaign_binding.denial_reason(self._campaign_binding))
        # Read-only runtime probes over the pipe; replaced in tests.
        self._guard_probe = guard_probe or _probe_runtime_guard
        self._campaign_probe = campaign_probe or _probe_runtime_campaign_identity
        self._campaign_runtime_cache: tuple[float, tuple[int, str] | None, dict | None] = (0.0, None, None)
        self.async_runtime = AsyncRuntime()
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ogas-empire")
        self.tools = PlatformTools(self)
        self._model_limits = {}
        from .agents import PlatformAgents
        self.agents = PlatformAgents(self)
        self.completion_fn = completion_fn
        self.harnesses = {}
        self._harness = None
        from iag.military.fronts import Fronts
        self.fronts = Fronts(self)
        self._military = None
        self._diplomacy = None
        self.diplomacy_war = DiplomacyWarCoordinator(self)
        self._agreement_execution = None
        self._rules = None
        self._rules_build_lock = threading.Lock()
        self._rules_generation = 0
        self._prewarm_rules = prewarm_rules
        self._prebuilt_rules = Path(prebuilt_rules) if prebuilt_rules is not None else project_root() / "native_runtime"
        self._rules_requested_generation = None
        self._rule_index_status = {"stage": "idle"}
        self._rule_scopes = {}
        self._lock = threading.RLock()
        self._session_idle = threading.Condition(self._lock)
        self._tick_lock = threading.Lock()
        self._empire_locks: dict[int, threading.Lock] = {}
        self.jobs: dict[str, dict] = {}
        self._chat_job_tails: dict[tuple[str, int], Future] = {}
        self.errors: dict[str, str] = {}
        self._stop = threading.Event()
        self._thread = None
        self._session_producer = None
        self._session_producer_key = None
        self.bridge = BridgeService(self)
        from .byoa import BYOAService

        self.byoa = BYOAService(self)
        self.automatic_turn = AutomaticTurn(self, enabled=automatic_pause, **(
            {"transport": pause_transport} if pause_transport is not None else {}))

    @property
    def session_id(self):
        return str(
            self.store.get("settings", "global", {}).get("session_id", "default")
        )

    @property
    def read_only_planning(self):
        return self._operator_read_only or self._degraded is not None

    def _make_executor(self):
        return PlatformExecutor(
            self.store,
            self.observations,
            self.gate,
            self.settings,
            self._executor_config,
            native_capability_provider=self._native_capability_provider,
            read_only_planning=self.read_only_planning,
            edition_actions=self._edition_native_actions,
        )

    def _executor_config(self, country):
        config = self.execution_config(country)
        if self._desktop_native:
            # Only the paused, capability-bound NativePlay port dispatches
            # desktop department writes. The direct Broker remains a read port.
            return {**config, "execution_authorized": False, "allowed_actions": []}
        return config

    def _selected_edition(self):
        preflight = (self._session_launch or {}).get("preflight") or {}
        return (preflight.get("edition_selection") or {}).get("selected")

    def _edition_seat_verification(self):
        # Selected Edition metadata is tied to the installed DLL and loader hashes.
        return (self._selected_edition() or {}).get("seat_guard_verification")

    def _edition_native_actions(self):
        from .native_editions import candidate_actions

        selected = self._selected_edition()
        if selected is None:
            return None
        if self._desktop_native and not self._desktop_qualification:
            actions = candidate_actions(selected)
            return self._release_desktop_actions(selected) if actions is None else actions
        return frozenset(selected["actions"])

    def _actor_native_actions(self, country_id):
        if self._desktop_native and not self._desktop_player_matches(country_id):
            from iag.stellaris.execution.execution_scope import MANAGED_ACTIONS
            return MANAGED_ACTIONS if self._managed_actor_ready(country_id) else frozenset()
        return self._edition_native_actions()

    @staticmethod
    def _release_desktop_actions(selected):
        from .native_editions import WINDOWS_462_BATCH02, WINDOWS_462_BATCH02_ACTIONS, WINDOWS_462_PROFILE, WINDOWS_462_RELEASE
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462

        if (selected.get("desktop_acceptance") == WINDOWS_462_RELEASE
                and selected.get("profile_id") == WINDOWS_462_PROFILE):
            return frozenset(a for a in selected["actions"] if WINDOWS_462 in PRODUCT_ACTIONS[a].builds)
        if (selected.get("desktop_acceptance") == WINDOWS_462_BATCH02
                and selected.get("profile_id") == WINDOWS_462_PROFILE):
            # Formal desktop acceptance supersedes the older provisional quote annotation
            # for this exact scope. An unavailable price stays unknown in the UI.
            return frozenset(a for a in WINDOWS_462_BATCH02_ACTIONS.intersection(
                selected["actions"], selected["desktop_verified_actions"])
                if (entry := PRODUCT_ACTIONS.get(a)) and WINDOWS_462 in entry.builds)
        # Previously authorized baseline actions keep their existing policy (T-082).
        verified = set(selected.get("desktop_verified_actions", ()))
        return frozenset(
            action for action in selected["actions"]
            if (entry := PRODUCT_ACTIONS.get(action)) and entry.builds
            and not entry.desktop_quote_totals_pending
            and (action in verified or entry.desktop_baseline_allowed)
        )

    def planning_mode(self):
        if self._operator_read_only:
            source, code, upgrade = "operator_flag", "operator_requested", "restart_backend_without_flag"
        elif self._degraded is not None:
            source, code, upgrade = "launch", self._degraded["reason_code"], "relaunch_via_ogas"
        else:
            source, code, upgrade = "default", None, None
        read_only = self.read_only_planning
        return {
            "mode": "read_only_planning" if read_only else "native",
            "source": source,
            "reason_code": code,
            "reason": REASONS.get(code) if code else None,
            "detail": (self._degraded or {}).get("detail"),
            "launch_id": (self._degraded or {}).get("launch_id"),
            "since": self._mode_since,
            "restricted_features": list(READ_ONLY_RESTRICTED_FEATURES) if read_only else [],
            "available_features": list(READ_ONLY_AVAILABLE_FEATURES) if read_only else None,
            "upgrade_path": upgrade,
            "plain_launch_available": bool((self._degraded or {}).get("plain_launch_available")),
        }

    def _switch_mode(self, degraded, *, tick_held=False):
        """Rebuild every mode-bound component.  Read-only -> native only follows an OGAS launch.

        ``tick_held`` is set when the caller already runs inside ``tick`` (the tick lock
        is not reentrant)."""
        import contextlib
        import datetime as _dt

        from .native_ports import NativePorts

        with (contextlib.nullcontext() if tick_held else self._tick_lock), self._lock:
            was_read_only = self.read_only_planning
            self._degraded = degraded
            self._mode_since = _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")
            if was_read_only == self.read_only_planning:
                return
            for key, job in self.jobs.items():
                if job.get("state") in {"queued", "running"} and job.get("kind") in {"governance", "chat", "connect_game"}:
                    job.update(state="cancelled", error="session_mode_changed")
            if self.read_only_planning:
                self.native_ports.release_session(self.session_id)
                self._live_native_ports = self.native_ports
                self.native_ports = NativePorts(())
            elif self._live_native_ports is not None:
                self.native_ports, self._live_native_ports = self._live_native_ports, None
            if self._session_producer:
                self._session_producer.stop()
                self._session_producer = None
            if self._diplomacy:
                self.async_runtime.run(self._diplomacy.close())
                self._diplomacy = None
            if self._harness is not None:
                close = getattr(self._harness, "close", None)
                if close:
                    close()
            self._harness = None
            self.harnesses.clear()
            self._invalidate_rules()
            self.gate.invalidate("session_mode_changed")
            self.executor = self._make_executor()

    def _invalidate_rules(self):
        self._rules_generation += 1
        self._rule_index_status = {"stage": "idle"}
        if self._rules:
            self._rules.close()
            self._rules = None
            self._rule_scopes.clear()

    def require_live_game(self):
        if self.read_only_planning:
            raise ReadOnlyPlanningDenied()

    def settings(self):
        settings = {"autonomy_enabled": True, **self.store.get("settings", "global", {})}
        diplomacy = settings.get("diplomacy")
        if isinstance(diplomacy, dict):
            # Old profiles may carry delivery modes and credentials. Rooms are always local.
            settings["diplomacy"] = {k: v for k, v in diplomacy.items() if k in self._DIPLOMACY_SETTINGS}
        if self.native_composition and not self._desktop_native:
            endpoint = self.native_composition.session_endpoints.get(str(settings.get("session_id", "default")))
            if endpoint is not None:
                # The operator's Native composition pins the process for every empire.
                settings["native_endpoint"] = endpoint
        if isinstance(settings.get("web_search"), dict):
            settings["web_search"] = {**settings["web_search"],
                                      "has_api_key": bool(self.secrets.get("web_search/api_key"))}
        return {**settings, "read_only_planning": self.read_only_planning}

    def web_search_config(self):
        """The player's search service with its key, for the ministers' web tools."""
        search = self.store.get("settings", "global", {}).get("web_search")
        if not isinstance(search, dict) or not search.get("provider"):
            return None
        return {**search, "api_key": self.secrets.get("web_search/api_key")}

    SWITCH_WAIT_SECONDS = 45

    def queue_inspection(self, payload):
        job_id = uuid.uuid4().hex
        return self.queue_job("identity_inspect", None,
                              lambda: self.bridge.inspect(payload, job=self.jobs[job_id]), job_id=job_id)

    def _active_empire_jobs(self):
        return sum(j["state"] in {"queued", "running"} and j["kind"] != "identity_inspect"
                   for j in self.jobs.values())

    def _wait_to_switch(self, old_session, job):
        # The condition releases the service lock. Do not take the writer lock until the old work exits.
        deadline = time.monotonic() + self.SWITCH_WAIT_SECONDS
        while count := self._active_empire_jobs():
            remaining = deadline - time.monotonic()
            job["switch_wait"] = {"active_jobs": count, "remaining_seconds": max(0, math.ceil(remaining))}
            if remaining <= 0:
                raise RuntimeError("session_switch_timeout")
            self._session_idle.wait(timeout=min(1, remaining))
            if self.session_id != old_session or job["state"] == "cancelled":
                raise RuntimeError("session_switch_superseded")
        job.pop("switch_wait", None)

    def save_settings(self, patch, *, switch_job=None):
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
            "steam_root",
            "game_executable",
            "native_runtime_dir",
            "player_language",
            "web_search",
            "autonomy",
            "plugins",
        }
        if "plugins" in patch and (not isinstance(patch["plugins"], dict) or any(
                type(value) is not bool for value in patch["plugins"].values())):
            raise ValueError("plugins maps each plugin name to true or false.")
        if "web_search" in patch:
            # {"provider", "base_url"?, "custom"?, "reader_url"?, "api_key"?}; the key goes to the
            # credential store and never into the settings document.
            search = dict(patch["web_search"] or {})
            if "api_key" in search:
                self.secrets.set("web_search/api_key", str(search.pop("api_key") or ""))
            patch = {**patch, "web_search": search}
        if "autonomy" in patch:
            # {"wake_months": {role: months between scheduled wake-ups, 0 turns them off}}
            months = (patch["autonomy"] or {}).get("wake_months", {})
            if not isinstance(months, dict) or any(
                    role not in ROLES or type(value) is not int or not 0 <= value <= 120
                    for role, value in months.items()):
                raise ValueError("autonomy.wake_months maps each role to 0-120 months.")
        unexpected = set(patch) - allowed
        if unexpected:
            raise ValueError("Unknown setting: " + ", ".join(sorted(unexpected)))
        if "player_language" in patch and patch["player_language"] not in (None, "zh-CN", "en"):
            raise ValueError("player_language must be zh-CN, en, or null.")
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
            if patch.get("session_id", old_session) != old_session:
                if switch_job is not None:
                    self._wait_to_switch(old_session, switch_job)
                elif self._active_empire_jobs():
                    raise RuntimeError("Wait for active empire work to finish before changing game sessions.")
            old_endpoint = self.settings().get("native_endpoint")
            old_observation_epoch = int(self.settings().get("observation_epoch", 0))
            if "observation_epoch" in patch:
                epoch = patch["observation_epoch"]
                if type(epoch) is not int or epoch < 0:
                    raise ValueError(
                        "observation_epoch must be a non-negative integer."
                    )
            settings = {**self.settings(), **copy.deepcopy(patch)}
            settings.pop("read_only_planning")
            if self.native_composition and not self._desktop_native:
                endpoint = self.native_composition.session_endpoints.get(str(settings.get("session_id", "default")))
                if endpoint is not None:
                    if "native_endpoint" in patch and patch["native_endpoint"] != endpoint:
                        raise ValueError("Platform and configured Native empires must use the same Runtime endpoint")
                    settings["native_endpoint"] = endpoint
            if not str(settings.get("session_id", "default")).strip():
                raise ValueError("Session ID cannot be empty.")
            diplomacy = settings.get("diplomacy", {})
            if isinstance(diplomacy, dict) and diplomacy.keys() - self._DIPLOMACY_SETTINGS:
                raise ValueError("Unknown diplomacy setting.")
            with self.native_ports.lock:
                if settings.get("session_id", old_session) != old_session:
                    self.native_ports.release_session(old_session,
                        replacement_session=settings["session_id"])
                elif settings.get("native_endpoint") != old_endpoint:
                    self.native_ports.release_session(old_session)
                if settings.get("native_endpoint") != old_endpoint:
                    self.gate.invalidate("native_endpoint_changed")
                self.store.put("settings", "global", settings)
            if old_session != self.session_id:
                self.gate.invalidate(
                    "game_session_changed",
                    epoch=SessionEpoch(session_id=self.session_id),
                )
                self.agent_history = History(self)
                self.observations = self._new_observation_source()
                self.agents.change_branch()
                self._harness = None
                self.executor.observations = self.observations
                self.bridge = BridgeService(self)
                self.harnesses.clear()
                self._rule_scopes.clear()
                # An identity inspection chooses the session; keep its record.
                for key in [k for k, j in self.jobs.items() if j["kind"] != "identity_inspect"]:
                    self.jobs.pop(key, None)
                if self._diplomacy:
                    self.async_runtime.run(self._diplomacy.close())
                    self._diplomacy = None
            elif "diplomacy" in patch and self._diplomacy:
                self.async_runtime.run(self._diplomacy.close())
                self._diplomacy = None
            changed_rules = bool(set(patch) & RULE_CONFIG_KEYS)
            if changed_rules:
                self._invalidate_rules()
            if int(settings.get("observation_epoch", 0)) != old_observation_epoch:
                self.gate.invalidate("observation_epoch_changed")
                self.observations.source_signature = None
        if changed_rules:
            self.warm_rules()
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
            "ai_diplomacy_experiment": self.ai_diplomacy_experiment,
            **({"ai_country_ids": []} if self._desktop_native and not self.ai_diplomacy_experiment
               and not (self._session_launch or {}).get("test_instance") else {}),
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
        if (self._desktop_native and not self.ai_diplomacy_experiment and ai_ids
                and not (self._session_launch or {}).get("test_instance")):
            raise ValueError("AI empire participation is disabled in this desktop build.")
        if len(ai_ids) != len(set(ai_ids)):
            raise ValueError("An AI empire can be selected only once.")
        if any(
            key not in choices or not choices[key]["ai_selectable"] for key in ai_ids
        ):
            raise ValueError(
                "Choose only normal AI empires; fallen, awakened and other special countries are excluded."
            )
        selected = set(ai_ids) | ({player} if manage_player else set())
        with self._lock, self.native_ports.lock:
            # Saving the local player's delegation must not pause or release a different empire.
            if self._desktop_native:
                selected.update(desktop_managed.selected(self) & choices.keys())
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
            for empire in self.empires():
                if empire["country_id"] not in selected:
                    self._release_native_control(empire["country_id"])
        return {"selection": self.empire_selection(), "empires": self.empires()}

    def execution_config(self, country_id):
        supported = self._actor_native_actions(country_id) if self._desktop_native else None
        return self._execution_config_for(country_id, supported)

    def _execution_config_for(self, country_id, supported):
        config = self.empire_config(country_id)
        if self._desktop_native:
            supported = supported or frozenset()
            actions = [action for action in self._desktop_grants(country_id, supported=supported) if action in supported]
            from .player_event_windows import granted_categories
            if "select_event_option" in supported and granted_categories(self, country_id):
                actions.append("select_event_option")
            config = {**config, "allowed_actions": actions, "execution_authorized": bool(actions)}
        return {
            **config,
            "execution_authorized": bool(
                self.empire_enabled(country_id)
                and config.get("execution_authorized", False)
            ),
        }

    def _managed_controller(self, *, release_only=False):
        from .managed_empires import ManagedEmpireController
        from iag.stellaris.execution.native_windows import current_session_status

        ordinary = not (self._session_launch or {}).get("test_instance")
        if self._campaign_binding["state"] != campaign_binding.BOUND:
            raise SessionWriteDenied("campaign_identity_required")
        guard = self._require_own_runtime()
        if ordinary or self._edition_seat_verification() in ("live", "offline"):
            self.gate.observe_native_guard(guard)
        if ordinary:
            if not release_only and self._autonomy_revocation_reason():
                raise SessionWriteDenied("multiplayer_locked")
            player = self.bridge.require_player()
            if not self._desktop_player_matches(player):
                raise SessionWriteDenied("campaign_identity_required")
            reason = self._desktop_execution_reason(player, guard=guard, release_only=release_only)
            if reason and reason != "governance_required":
                raise SessionWriteDenied(reason)
        if self._windows_native_session is None:
            raise SessionWriteDenied("bound_controller_session_required")
        client = self.executor.native_client()
        def current_controller():
            context = self._windows_native_session
            state = current_session_status(client, context)
            return {**context, "game_date": state["game_date"]}
        return ManagedEmpireController(client=client, store=self.store, campaign_id=self.session_id, ordinary_desktop=ordinary,
            controller_context=current_controller, root=self.data_dir / "managed-native" /
                hashlib.sha256(self.session_id.encode()).hexdigest())

    def _managed_actor_ready(self, country_id):
        if self._campaign_binding["state"] != campaign_binding.BOUND or self._windows_native_session is None:
            return False
        row = self.store.get("managed_empires/" + self.session_id, str(country_id), {})
        if not row.get("desired") or country_id in getattr(self.observations, "failed_countries", {}):
            return False
        if not (self._session_launch or {}).get("test_instance") and (
                not row.get("desktop_selected") or self.gate.status().sticky_locked or self._autonomy_revocation_reason()
                or row.get("galaxy_uuid") != self._observed_galaxy_uuid()):
            return False
        return int(country_id) in self._managed_controller().active_countries()

    def managed_empire_status(self, country_id):
        self.require_scope(self.session_id, country_id)
        controller = self._managed_controller()
        return {"country_id": country_id, "capabilities": controller.capabilities(),
            "control": controller.saved().get(str(country_id), {"state": "released", "desired": False}),
            "execution": self.execution_config(country_id)}

    def managed_empire_control(self, payload):
        from .native_composition import desktop_bindings
        from iag.stellaris.execution.execution_scope import MANAGED_ACTIONS

        with self._lock, self.native_ports.lock:
            if payload.get("session_id") != self.session_id:
                raise SessionWriteDenied("campaign_identity_required")
            country = payload.get("country_id")
            self.require_scope(self.session_id, country)
            controller = self._managed_controller(release_only=payload.get("operation") == "release")
            self.gate.observe_native_guard(self._require_own_runtime())
            state = controller.change(country, payload.get("operation"),
                galaxy_uuid=self._observed_galaxy_uuid())
            if state["state"] == "active":
                context, path = controller.bind(country)
                if self.native_composition is None:
                    raise SessionWriteDenied("native_product_composition_required")
                config = desktop_bindings(path.parent, self.session_id, country,
                    self._session_launch["pipe"], MANAGED_ACTIONS)
                self.native_composition.extend(config)
            else:
                for key in tuple(self.native_composition.cache):
                    if key[:2] == (self.session_id, str(country)):
                        self.native_composition.cache.pop(key).provider.world.close()
            self.gate.invalidate("managed_scope_changed")
            return state

    def managed_reload_environment(self, *, test_instance=False):
        """Only carry acknowledged player choices into the ordinary game process."""
        rows = self.store.items("managed_empires/" + self.session_id)
        if test_instance is not True:
            rows = {key: row for key, row in rows.items()
                    if row.get("desktop_selected") and not row.get("pending_operation")}
        if not any(row.get("desired") for row in rows.values()):
            return {}
        from .managed_empires import write_reload_intents
        path = self.data_dir / "managed-native" / hashlib.sha256(self.session_id.encode()).hexdigest() / "claims.txt"
        write_reload_intents(path, rows)
        return {"OGAS_MANAGED_EMPIRE_CLAIMS_FILE": str(path)}

    def _desktop_grants(self, country_id, *, supported=None):
        """The saved choice. Until the player saves one, an empire they govern has every
        action this Edition offers it.

        A grant never substitutes for the session, multiplayer or runtime gates.
        """
        stored = self.store.get("desktop_grants/" + self.session_id, str(country_id), None)
        if stored is not None:
            return stored
        from .native_composition import DESKTOP_ROLES
        if supported is None:
            supported = self._actor_native_actions(country_id)
        return sorted(a for a in (supported or ()) if a in DESKTOP_ROLES)

    def _desktop_role_names(self, country_id, actions):
        from .native_composition import desktop_roles
        from .player_event_windows import granted_categories
        return desktop_roles(actions, granted_categories(self, country_id) if "select_event_option" in actions else ())

    def _desktop_actions_for_role(self, country_id, role, actions):
        from .native_composition import DESKTOP_ROLES
        selected = {action for action in actions if DESKTOP_ROLES.get(action) == role}
        if "select_event_option" in actions and role in self._desktop_role_names(country_id, {"select_event_option"}):
            selected.add("select_event_option")
        return selected

    def _desktop_player_matches(self, country_id):
        identity = self.bridge.identity()
        return bool(identity and identity["verified"] and identity["country_id"] == country_id)

    def _desktop_execution_reason(self, country_id, *, guard=None, release_only=False):
        if not release_only and self._autonomy_revocation_reason():
            return "multiplayer_locked"
        # D-030: desktop admission uses the current native session even for historical multiplayer saves.
        launch = self._session_launch or {}
        if guard is None:
            guard = self._live_multiplayer_guard()
        if self.gate.status().sticky_locked or (guard or {}).get("sticky_locked") is True:
            return "multiplayer_locked"
        if not self._desktop_native or not self._selected_edition():
            return "adapter_required"
        if self.read_only_planning or launch.get("status") != "launched":
            return "read_only"
        actor_matches = self._desktop_player_matches(country_id) or self._managed_actor_ready(country_id)
        player = self.bridge.player_country_id()
        if (not actor_matches
                or (self._campaign_runtime_cache[2] or {}).get("player_country_id") != player
                or (guard and guard.get("live_player_country_id", player) != player)
                or self._campaign_binding["state"] != campaign_binding.BOUND
                or self._campaign_binding["source"] != campaign_binding.SOURCE_RUNTIME):
            return "campaign_identity_required"
        if not guard or guard.get("write_allowed") is not True:
            return "single_player_required"
        if not self.empire_enabled(country_id):
            return "governance_required"
        return None

    def desktop_window_state(self, country_id, *, release_only=False):
        """The two status fields consumed by overview department cards."""
        reason = self._desktop_execution_reason(country_id, release_only=release_only)
        at, paused = self._desktop_window
        if time.monotonic() - at > 5 or reason in {
            "multiplayer_locked", "adapter_required", "read_only",
            "campaign_identity_required", "single_player_required",
        }:
            paused = None
        return reason, paused

    def desktop_execution(self, country_id):
        from .native_editions import candidate_actions
        from iag.stellaris.game_knowledge import normalized_version
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, authorization_catalog, hook

        from .player_event_windows import granted_categories, irreversible_granted

        edition = self._selected_edition()
        granted = self._desktop_grants(country_id)
        supported = set(self._actor_native_actions(country_id) or ())
        if not self._desktop_player_matches(country_id):
            supported &= {key for key, row in PRODUCT_ACTIONS.items() if row.managed_migrated}
        reason, paused = self.desktop_window_state(country_id)
        descriptor = PRODUCT_ACTIONS["select_event_option"]
        selection = ((self._session_launch or {}).get("preflight") or {}).get("edition_selection") or {}
        digest = selection.get("game_sha256") if edition else None
        catalog = authorization_catalog(supported, granted, reason, paused,
                                        self.settings().get("player_language", "en"),
                                        build_id=f"sha256:{digest}" if digest else None,
                                        edition_actions=self._release_desktop_actions(edition) if edition else (),
                                        development_actions=supported if self._desktop_qualification
                                        else (candidate_actions(edition) or ()))
        rules = self._rules
        snapshot = self.observations.snapshot
        observed_version = normalized_version(snapshot_meta(snapshot).get("version")) if snapshot else None
        rules_version = normalized_version(rules.package.game_version) if rules else None
        mismatch = ({"save": observed_version, "rules": rules_version}
                    if observed_version and rules_version and observed_version != rules_version else None)
        return {"session_id": self.session_id, "country_id": country_id, "reason": reason,
                "paused": paused, "granted_actions": granted,
                "automatic_pause": self.automatic_turn.status(country_id, paused=paused),
                "follows_latest": not self.settings().get("save_path"),
                "saved_rules_version_mismatch": mismatch,
                descriptor.authorization_group: hook(descriptor.category_catalog)(
                    granted_categories(self, country_id), self.settings().get("player_language"), descriptor.risk_class),
                "player_event_irreversible": {"granted": irreversible_granted(self, country_id), "default": False}
                    if self._desktop_player_matches(country_id) else None,
                "player_event_selection_supported": descriptor.action_type in supported and bool(descriptor.builds),
                **catalog}

    def _desktop_grant_scope(self):
        settings = self.settings()
        return (self.session_id, self.bridge.player_country_id(), self.gate.epoch,
                settings.get("native_endpoint"), settings.get("save_path"), settings.get("save_directory"),
                self.read_only_planning)

    def _read_grant_evidence(self, payload):
        """Collect fresh evidence without holding either the service or the writer lock."""
        if "grants" in payload:
            if not self._grants_extend(payload):
                return None
        elif payload.get("enabled") is not True:
            return None
        launch = self._session_launch
        scope = self._desktop_grant_scope()
        if payload["session_id"] != scope[0]:
            raise SessionWriteDenied("campaign_identity_required")
        bound = campaign_binding.bound_campaign_dir(self.settings())
        saves = self._saves_since_launch(bound)
        runtime = self._read_campaign_identity(launch, refresh=True)
        binding = campaign_binding.binding_state(
            bound, saves, game_started=bool(launch), runtime_identity=runtime[2] if runtime else None,
            observed_galaxy_uuid=self._observed_galaxy_uuid(),
        )
        grants = payload.get("grants") or {}
        event = ("event_category" in payload or "event_irreversible" in payload
                 or "event_categories" in grants or "event_irreversible" in grants)
        guard = self._require_own_runtime() if event or (self._selected_edition() and not self.read_only_planning) else None
        return launch, scope, (binding, runtime), guard

    def _grants_extend(self, payload):
        """Does a whole-set save enable anything that is currently off?"""
        from .player_event_windows import granted_categories, irreversible_granted

        grants, country = payload["grants"], payload.get("country_id")
        if not isinstance(grants, dict) or type(country) is not int:
            raise ValueError("Choose the actions to authorize.")
        return bool(set(grants.get("actions", ())) - set(self._desktop_grants(country))
                    or set(grants.get("event_categories", ())) - set(granted_categories(self, country))
                    or (grants.get("event_irreversible") is True and not irreversible_granted(self, country)))

    def save_desktop_execution(self, payload):
        if not self._desktop_native:
            raise SessionWriteDenied("adapter_required")
        # Preserve the order of edits without serializing the scheduler, connection
        # and identity endpoints behind filesystem scans and named-pipe reads.
        with self._desktop_grant_lock:
            evidence = self._read_grant_evidence(payload)
            with self._lock, self.native_ports.lock:
                if evidence is not None:
                    launch, scope, prepared, guard = evidence
                    if launch is not self._session_launch or scope != self._desktop_grant_scope():
                        raise SessionWriteDenied("campaign_identity_required")
                    if guard is not None:
                        self.gate.observe_native_guard(guard)
                    self._refresh_campaign_binding(prepared=prepared)
                elif "grants" in payload and self._grants_extend(payload):
                    # The stored set changed between the evidence read and this write.
                    raise SessionWriteDenied("campaign_identity_required")
                self._change_desktop_grant(payload)
        return self.desktop_execution(payload["country_id"])

    def _change_desktop_grant(self, payload):
        from .native_composition import DESKTOP_ROLES

        if not self._desktop_native:
            raise SessionWriteDenied("adapter_required")
        if payload["session_id"] != self.session_id:
            raise SessionWriteDenied("campaign_identity_required")
        player = self.bridge.require_player()
        country = payload.get("country_id")
        managed = self.store.get("managed_empires/" + self.session_id, str(country), {}).get("desired")
        if self._autonomy_revocation_reason():
            raise SessionWriteDenied("multiplayer_locked")
        if type(country) is not int or (country != player and not (managed and (payload.get("enabled") is False or self._managed_actor_ready(country)))):
            raise SessionWriteDenied("campaign_identity_required")
        if "grants" in payload:
            self._replace_desktop_grants(country, player, payload["grants"])
            return
        action, enabled = payload.get("action_type"), payload.get("enabled")
        if "event_irreversible" in payload:
            from .player_event_windows import change_irreversible_grant

            if payload["event_irreversible"] is not True or "action_type" in payload or "event_category" in payload:
                raise ValueError("Choose the separate irreversible event grant.")
            change_irreversible_grant(self, country, enabled)
            return
        if "event_category" in payload:
            from .player_event_windows import change_category

            if "action_type" in payload:
                raise ValueError("Choose either an action or an event category grant.")
            change_category(self, country, payload["event_category"], enabled)
            return
        if (type(enabled) is not bool or (action is None and enabled)
                or (action is not None and (not isinstance(action, str) or action not in DESKTOP_ROLES))):
            raise ValueError("Choose a department action and a boolean grant.")
        current = set(self._desktop_grants(country))
        if enabled:
            reason = self._desktop_execution_reason(country)
            if reason:
                raise SessionWriteDenied(reason)
            if country != player:
                from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
                if not PRODUCT_ACTIONS[action].managed_migrated:
                    raise SessionWriteDenied("managed_action_not_migrated")
            if action not in (self._actor_native_actions(country) or ()):
                raise SessionWriteDenied("edition_action_unavailable")
            current.add(action)
        elif action is None:
            current.clear()
            self.store.put("player_event_categories/" + self.session_id, str(country), [])
            self.store.put("player_event_irreversible/" + self.session_id, str(country), False)
        else:
            current.discard(action)
        self.store.put("desktop_grants/" + self.session_id, str(country), sorted(current))

    def _replace_desktop_grants(self, country, player, grants):
        """Save the whole authorization page at once: one evidence read, one write."""
        from .native_composition import DESKTOP_ROLES
        from .player_event_windows import (CATEGORIES, _require_event_grant_scope, granted_categories,
                                            irreversible_granted)
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

        actions = grants.get("actions")
        categories = grants.get("event_categories")
        irreversible = grants.get("event_irreversible")
        if (set(grants) - {"actions", "event_categories", "event_irreversible"}
                or not isinstance(actions, list) or not all(isinstance(a, str) and a in DESKTOP_ROLES for a in actions)
                or (categories is not None and (not isinstance(categories, list)
                                                or not all(isinstance(c, str) and c in CATEGORIES for c in categories)))
                or (irreversible is not None and type(irreversible) is not bool)):
            raise ValueError("Choose known department actions and event categories.")
        wanted = set(actions)
        added = wanted - set(self._desktop_grants(country))
        more_events = ((categories is not None and set(categories) - set(granted_categories(self, country)))
                       or (irreversible is True and not irreversible_granted(self, country)))
        if added or more_events:
            # Permissions can be chosen before the empire is handed over; they act only afterwards.
            reason = self._desktop_execution_reason(country)
            if reason and reason != "governance_required":
                raise SessionWriteDenied(reason)
        if added:
            if country != player and not all(PRODUCT_ACTIONS[a].managed_migrated for a in added):
                raise SessionWriteDenied("managed_action_not_migrated")
            if not added <= set(self._actor_native_actions(country) or ()):
                raise SessionWriteDenied("edition_action_unavailable")
        if more_events:
            if irreversible is True and not self._desktop_player_matches(country):
                raise SessionWriteDenied("campaign_identity_required")
            _require_event_grant_scope(self, country, before_governance=True)
        self.store.put("desktop_grants/" + self.session_id, str(country), sorted(wanted))
        if categories is not None:
            self.store.put("player_event_categories/" + self.session_id, str(country), sorted(set(categories)))
        if irreversible is not None and self._desktop_player_matches(country):
            self.store.put("player_event_irreversible/" + self.session_id, str(country), irreversible)

    def empire_enabled(self, country_id):
        empire = self.store.get("empires/" + self.session_id, str(country_id), {})
        selection = self.store.get("selection", self.session_id)
        active = empire.get("enabled", False)
        if active and self._desktop_native and self.store.get(
                "managed_empires/" + self.session_id, str(country_id), {}).get("state") == "extinct":
            return False
        if selection is not None:
            allowed = set(selection["ai_country_ids"])
            if active and self._desktop_native and country_id != selection.get("player_country_id"):
                allowed.update(desktop_managed.selected(self))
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
                if self._desktop_native:
                    allowed.update(desktop_managed.selected(self))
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
        with self._lock, self.native_ports.lock:
            self.store.put("empires/" + self.session_id, str(country_id), empire)
            if not empire["enabled"]:
                self._release_native_control(country_id)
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
            if self._desktop_native and not self.bridge.is_player(country_id):
                value.update(execution_authorized=False, allowed_actions=[])
            secret_updates = {}
            if "roles" in patch:
                from .agents import ROLE_OF

                if not isinstance(patch["roles"], dict) or not patch["roles"].keys() <= ROLE_OF.keys():
                    raise ValueError("Unknown empire role")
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
            tool_limit = value.get("max_tool_schemas")
            if tool_limit is None:
                value.pop("max_tool_schemas", None)
            elif type(tool_limit) is not int or not 1 <= tool_limit <= 32:
                raise ValueError("Tool schema limit must be an integer between 1 and 32")
            self._harness_config(country_id, value)  # validate before publishing
            for secret_key, secret in secret_updates.items():
                self.secrets.set(secret_key, secret)
            with self.native_ports.lock:
                self.store.put("config/" + self.session_id, str(country_id), value)
            effective = (self.execution_config(country_id)
                         if self._desktop_native and not self.bridge.is_player(country_id)
                         and (self._session_launch or {}).get("test_instance") else value)
            # The config form never grants game writes to an AI. Editing its model is
            # independent of the player's explicit pause/release control.
            if ((not effective.get("execution_authorized") or not effective.get("allowed_actions"))
                    and not (self._desktop_native and country_id in desktop_managed.selected(self))):
                self._release_native_control(country_id)
            harness = self.harnesses.get((self.session_id, country_id))
            if harness:
                harness.configure_empire(
                    self.session_id,
                    str(country_id),
                    config=self._harness_config(country_id, value),
                )
            return value

    def _release_native_control(self, country_id):
        if self.store.get("managed_empires/" + self.session_id, str(country_id), {}).get("desired"):
            self._managed_controller().change(country_id, "pause", galaxy_uuid=self._observed_galaxy_uuid())
        key = f"native_ai_release/{country_id}"
        try:
            self.native_ports.release_control(self.session_id, country_id)
        except (OSError, RuntimeError, ValueError) as error:
            self.errors[key] = f"Configuration saved; Native AI release pending: {error}"
            raise RuntimeError(self.errors[key]) from error
        self.errors.pop(key, None)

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
            "model_context_window_tokens": MODEL_WINDOW_TOKENS,
            "max_output_tokens": MODEL_OUTPUT_TOKENS,
            "priority": 0,
            "enabled": True,
            "supports_tools": True,
            "auth_mode": "bearer" if key else "none",
            "api_key": key,
        }
        budget_keys = ("model_context_window_tokens", "max_input_tokens", "max_output_tokens")
        for field in budget_keys:
            if model.get(field) is None:
                model.pop(field, None)
            elif type(model[field]) is not int or model[field] < 1:
                raise ValueError(f"{field} must be a positive integer or null")
        defaults.update(model)
        if "model_context_window_tokens" not in model or "max_output_tokens" not in model:
            # The player left a limit blank: use what the endpoint says this model has.
            for field, value in self._reported_model_limits(defaults).items():
                if field not in model:
                    defaults[field] = value
        if "max_output_tokens" not in model:
            defaults["max_output_tokens"] = min(defaults["max_output_tokens"],
                                                max(1, defaults["model_context_window_tokens"] // 2))
        if defaults["max_output_tokens"] >= defaults["model_context_window_tokens"]:
            raise ValueError("Model context window must leave room for input after reserving output")
        if provider == "anthropic_messages_compatible":
            defaults.update(
                api_key_header="x-api-key",
                api_key_prefix="",
                messages_path="/v1/messages",
            )
        return ModelEndpoint.model_validate(defaults)

    def _reported_model_limits(self, document):
        """Context window and output limit the endpoint's model list reports for this model."""
        from iag.infrastructure.llm.endpoint_probe import probe_endpoint

        key = (str(document["base_url"]), document["model"], bool(document.get("api_key")))
        cached = self._model_limits.get(key)
        if cached and time.monotonic() < cached[0]:
            return cached[1]
        limits = {}
        try:
            probe = probe_endpoint(ModelEndpoint.model_validate({**document, "probe_timeout_seconds": 4}))
            reported = probe.selected_model_metadata or {}
            top = reported.get("top_provider") if isinstance(reported.get("top_provider"), dict) else {}
            window = next((v for v in (reported.get("context_length"), reported.get("context_window"),
                                       top.get("context_length")) if type(v) is int and v > 0), None)
            output = next((v for v in (reported.get("max_output_tokens"), top.get("max_completion_tokens"))
                           if type(v) is int and v > 0), None)
            if window:
                limits["model_context_window_tokens"] = window
                limits["max_output_tokens"] = min(output or MODEL_OUTPUT_TOKENS, MODEL_OUTPUT_TOKENS, window // 2)
        except (OSError, ValueError, RuntimeError):
            pass
        # An endpoint that answered is asked again in an hour; one that did not, in five minutes.
        self._model_limits[key] = (time.monotonic() + (3600 if limits else 300), limits)
        return limits

    def _harness_config(self, country_id, value=None):
        from iag.harness.platform_config import compose_platform_config

        value = self.empire_config(country_id) if value is None else value
        return compose_platform_config(
            value, resolve_endpoint=lambda name, model: self._endpoint(country_id, name, model)
        )

    def preflight(self):
        """Local configuration diagnostics only. Never tick, query, bind or Post."""
        return {
            "schema": "ogas.platform.preflight.v1",
            "gameplay_started": False,
            "native": (self.native_composition.preflight() if self.native_composition else
                       {"configured": bool(self.native_ports.adapters), "native_probe_performed": False}),
            "empires": [{"country_id": e["country_id"],
                         "setup_errors": self._harness_config(e["country_id"]).setup_errors(),
                         "expert_provenance": self._harness_config(e["country_id"]).expert_provenance(),
                         "execution_authorized": self.empire_config(e["country_id"]).get("execution_authorized", False)}
                        for e in self.empires()],
        }

    def inspect_developer_empires(self, country_id=None):
        """Read persisted state only; never initialize, tick, bind or query a model."""
        if self.gate.status().sticky_locked:
            raise SessionWriteDenied("multiplayer_locked")
        if self.desktop_preferences is not None:
            return desktop_managed.inspect_persisted(self, country_id)
        if not self.developer_mode:
            raise PermissionError("Developer observation is disabled at backend startup.")
        session = self.session_id
        if country_id is not None:
            self.require_scope(session, country_id)
        empires = [e for e in self.empires()
                   if country_id is None or e["country_id"] == country_id]
        rows = []
        for empire in empires:
            country = empire["country_id"]
            config = self.empire_config(country)
            roles = {}
            for name, role in config.get("roles", {}).items():
                endpoint = role.get("model", role.get("endpoint", {}))
                roles[name] = {"model": endpoint.get("model"),
                               "provider": endpoint.get("provider"),
                               "has_api_key": bool(endpoint.get("has_api_key")),
                               "reasoning_effort": role.get("reasoning_effort", "low")}
            harness = self._harness
            runtime = (harness.inspect_empire(session, str(country), wait=False)
                       if (session, country) in self.harnesses else None)
            rows.append({
                **empire, "enabled": self.empire_enabled(country),
                "configuration": {"roles": roles,
                    "expert_count": len(config.get("experts", [])),
                    "execution_authorized": config.get("execution_authorized", False),
                    "allowed_actions": config.get("allowed_actions", []),
                    "permission_revision": config.get("permission_revision", 0)},
                "runtime": runtime,
                "runtime_initialized": (session, country) in self.harnesses,
                "native_ai_control_last_observation": copy.deepcopy(
                    self.native_ports.control_states.get((session, str(country)))),
                "last_model_observation": self.store.get("model_observation/" + session, str(country)),
                "jobs": [copy.deepcopy(job) for job in list(self.jobs.values())
                         if job.get("session_id") == session and job.get("country_id") == country],
                "receipts": self.store.executions(session, country),
                "issues": {key: value for key, value in self.errors.items()
                           if "/" not in key or key.rsplit("/", 1)[-1] == str(country)},
            })
        return {"schema": "ogas.platform.developer_empires.v1", "read_only": True,
                "session_id": session, "session": public_value(self.gate.status()),
                "observation": {"snapshot_id": self.observations.snapshot.identity.sha256
                                if self.observations.snapshot else None,
                                "revision": self.observations.revision,
                                "timeline": self.observations.timeline,
                                "game_date": self.observations.game_date},
                "empires": rows}

    def _harness_path(self, filename):
        if self.agent_history.timeline:
            return self.data_dir / "branches" / suffix(self.agent_history.scope) / filename
        return self.data_dir / filename

    def harness(self, country_id):
        from iag.harness import AgentHarness

        with self._lock:
            key = (self.session_id, country_id)
            if self._harness is None:
                options = {
                    "tool_provider": self.tools,
                    "submit_callback": self.submit,
                    "verify_callback": self.verify,
                    "reconcile_callback": self.reconcile,
                    "dispatch_allowed": self.dispatch_allowed,
                    "application_resolver": self.resolve_application,
                    "action_preparer": self.prepare_harness_action,
                    "autonomy_allowed": (None if self.read_only_planning else self._harness_autonomy_allowed),
                    "read_only_planning": self.read_only_planning,
                    "rules_provider": self._rules_for_planning,
                    "department_delegate": self.byoa.participants.plan,
                }
                if self.automatic_turn.available or self._desktop_native:
                    options["completion_fn"] = self._window_completion
                elif self.completion_fn:
                    options["completion_fn"] = self.completion_fn
                # Crash recovery belongs to process startup, once for all empires.
                filename = "harness-planning.sqlite3" if self.read_only_planning else "harness.sqlite3"
                self._harness = AgentHarness(self._harness_path(filename), **options)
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

    @timed("prepare")
    def prepare_harness_action(self, session_id, country_id, action):
        self.require_live_game()
        self.require_scope(session_id, country_id)
        from .automatic_planning import PLANNING

        if (view := PLANNING.get()) is not None:
            return view.prepare(action)
        if self._in_diplomacy_dialogue(country_id) and not dialogue.allows(action.action_type, action.arguments):
            return action  # Keep the attempted action for a refusal receipt, without Native preparation.
        if action.action_type == "diplomacy_action":
            payload = self._diplomacy.prepare_action(country_id, action.arguments["action"], action.arguments.get("payload", {}))
            return action.model_copy(update={"arguments": {"action": action.arguments["action"], "payload": payload}})
        if (action.action_type not in {"military_create_operation", "diplomacy_action"}
                and self.native_ports.adapters):
            return self.native_ports.prepare_action(session_id, country_id, action)
        return action

    def resolve_application(self, session_id, country_id, action_type, role, arguments):
        self.require_scope(session_id, country_id)
        from .automatic_planning import PLANNING

        if (view := PLANNING.get()) is not None:
            return next((tool["application_id"] for tool in view.catalog()
                         if tool["name"] == action_type and tool["domain"] == role.value), None)
        if self._in_diplomacy_dialogue(country_id):
            return "etc" if str(getattr(role, "value", role)) == "diplomacy" else None
        if action_type == "military_create_operation":
            return "fleet_operations"
        if action_type == "diplomacy_action":
            if str(getattr(role, "value", role)) != "diplomacy":
                raise ValueError("Political actions belong to the diplomacy department")
            return "etc"
        if self.native_ports.adapters:
            if action_type == "select_event_option":
                from iag.stellaris.execution.windows_player_events import department_for_offer
                owner = self.native_ports.owner(session_id, country_id, action_type)
                adapter = self.native_ports.adapters.get(owner)
                if adapter is None:
                    raise ValueError("A current event quote Application is required")
                service = adapter.service(session_id, country_id)
                if department_for_offer(service, arguments.get("instance_id")) != str(getattr(role, "value", role)):
                    raise ValueError("Event quote is outside the planning department")
                return owner
            from iag.harness.contracts import AgentRole
            from iag.harness.tools import ROLE_DOMAINS
            owner = self.native_ports.owner(session_id, country_id, action_type)
            if owner and self.native_ports.adapters[owner].domain not in ROLE_DOMAINS[AgentRole(role)]:
                raise ValueError("Native action is outside the planning department's role")
            return owner
        catalog = self.executor.capabilities()
        owners = {
            tool["application_id"]
            for tool in catalog["tools"]
            if tool["action_type"] == action_type
        }
        if len(owners) == 1:
            return next(iter(owners))
        return None

    def _autonomy_denial(self, country_id=None):
        # Multiplayer sticky lock takes precedence; report a campaign hold under its own code
        # whenever a session launch or native authority exists (or on explicit mismatch).
        status = self.gate.status()
        if status.sticky_locked:
            return "multiplayer_locked" if self._desktop_native else "multiplayer_autonomy_unavailable: " + status.reason
        held = self.gate.held()
        if held and (
            held.startswith("campaign_mismatch:")
            or getattr(self, "_session_launch", None) is not None
            or self.gate._native_authority()
        ):
            return held
        from .automatic_turn import CURRENT_TURN

        permit = CURRENT_TURN.get()
        if permit is not None and not permit.open():
            return "automatic_turn_finished"
        if self._desktop_native:
            view = self.desktop_execution(self.bridge.player_country_id() if country_id is None else int(country_id))
            if view["reason"]:
                return view["reason"]
            return "decision_window_unavailable"
        return "multiplayer_autonomy_unavailable: " + (held or status.reason)

    def autonomous_domain_allowed(self, country_id, action_type):
        if not self._current_autonomy_allowed(country_id):
            return False, self._autonomy_denial(country_id)
        # _current_autonomy_allowed just confirmed this actor's live claim via
        # _desktop_execution_reason. The broker rechecks the claim at dispatch.
        if self._desktop_native and not self._desktop_player_matches(country_id):
            from iag.stellaris.execution.execution_scope import MANAGED_ACTIONS
            actions = MANAGED_ACTIONS
        else:
            actions = self._actor_native_actions(country_id)
        if self._windows_native_bindings() and int(country_id) != self._windows_native_session["country_id"]:
            from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
            descriptor = PRODUCT_ACTIONS.get(action_type)
            ready = bool(actions) if self._desktop_native else self._managed_actor_ready(country_id)
            if not descriptor or not descriptor.managed_migrated or not ready:
                return False, "Managed empire scope is unavailable for this action."
        if (actions is not None and action_type not in {"military_create_operation", "diplomacy_action"}
                and action_type not in actions):
            return False, "edition_action_unavailable: action is outside the selected adapter's support."
        if not self.empire_enabled(int(country_id)):
            return False, "Empire is not enabled for governance."
        config = (self._execution_config_for(int(country_id), actions) if self._desktop_native
                  else self.execution_config(int(country_id)))
        granted = set(config.get("allowed_actions", []))
        authorized = bool(config.get("execution_authorized", False)) and (
            "*" in granted or action_type in granted
        )
        return authorized, (
            "Autonomous domain action requires an explicit execution grant."
            if not authorized
            else "authorized"
        )

    def _in_diplomacy_dialogue(self, country_id):
        return dialogue.CURRENT_DIALOGUE.get() == (self.session_id, int(country_id))

    def _diplomacy_dialogue_selected(self, country_id):
        return self._diplomacy_ai_connected(country_id) and bool(self.settings().get("autonomy_enabled"))

    def _dialogue_actor(self, country_id):
        # Legacy, correspondence-only peers have no managed binding or Native authority.
        return int(country_id) if int(country_id) in desktop_managed.selected(self) else self.bridge.player_country_id()

    def _diplomacy_ai_connected(self, country_id):
        return self._diplomacy_peer(country_id, require_model=True)

    def _diplomacy_peer(self, country_id, *, require_model=False):
        if self.bridge.is_player(country_id) or self.gate.status().sticky_locked:
            return False
        if desktop_managed.participant(self, country_id):
            if not require_model:
                return True
        elif (not self.ai_diplomacy_experiment or country_id not in self.empire_selection()["ai_country_ids"]
                or not self.empire_enabled(country_id)):
            return False
        model = self._harness_config(country_id).diplomacy
        return model is not None and model.endpoint.enabled

    def _diplomacy_participant(self, country_id):
        country = int(country_id)
        return self.bridge.is_player(country) or self._diplomacy_peer(country)

    def _political_planning_allowed(self, country_id):
        if not self._in_diplomacy_dialogue(country_id):
            return self.autonomous_domain_allowed(country_id, "diplomacy_action")
        if not self._diplomacy_dialogue_selected(int(country_id)):
            return False, "AI empire diplomacy was disabled or its model is unavailable."
        actor = self._dialogue_actor(country_id)
        if not self._current_autonomy_allowed(actor):
            return False, self._autonomy_denial(actor)
        return True, "authorized"

    def _political_action_contracts(self, country_id, action=None):
        if not self._in_diplomacy_dialogue(country_id):
            return self._diplomacy.action_contracts(action)
        if action is None:
            contracts = self._diplomacy.action_contracts()
            return {**contracts, "actions": {
                key: ("Send a message, proposal, response or ultimatum. A delivered document "
                      "does not enact game terms. In-game actions are not yet supported on this build.")
                if key == "mail_send" else description
                for key, description in contracts["actions"].items() if key in dialogue.ACTIONS
            }}
        if action not in dialogue.ACTIONS:
            raise PermissionError(dialogue.WRITE_DENIED)
        if action == "mail_send":
            return self._diplomacy.dialogue_mail_contract()
        return self._diplomacy.action_contracts(action)

    def dispatch_allowed(self, session_id, country_id, task):
        self.require_live_game()
        self.require_scope(session_id, country_id)
        action = task.get("action", {})
        action_type = action.get("action_type") or task.get("action_type")
        if self._in_diplomacy_dialogue(country_id):
            allowed, reason = self._political_planning_allowed(country_id)
            return {"allowed": allowed, "reason": reason}
        batch_id = action.get("arguments", {}).get("automatic_batch")
        if batch_id:
            from .automatic_turn import CURRENT_TURN

            permit = CURRENT_TURN.get()
            if permit is None or batch_id not in permit.batches:
                return {"allowed": False, "reason": "automatic_review_requires_current_window"}
        if action_type in {"military_create_operation", "diplomacy_action"}:
            allowed, reason = self.autonomous_domain_allowed(country_id, action_type)
            return {"allowed": allowed, "reason": reason}
        if not self.empire_enabled(int(country_id)):
            return {"allowed": False, "reason": "Empire is not enabled for governance."}
        country = int(country_id)
        if self.native_ports.adapters:
            application = self.native_ports.owner(session_id, country_id, action_type)
            allowed, reason = self.autonomous_domain_allowed(country, action_type)
            if application and allowed:
                self._prepare_native_control()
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
        edition_actions = self._edition_native_actions()
        if edition_actions is not None and action_type not in edition_actions:
            return {"allowed": False, "reason": "edition_action_unavailable: action is outside the selected adapter's support."}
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

    def _sync_live_reader(self):
        """Attach LiveWorldReader whenever a live native runtime pipe is in-campaign."""
        launch = self._session_launch
        pipe = (launch or {}).get("pipe")
        if (
            not isinstance(launch, dict)
            or launch.get("status") not in {"launched", "launched_degraded"}
            or not pipe
            or not self._pipe_matches_installation(launch)
        ):
            self.observations.detach_live_reader()
            return None
        live = self._live_campaign_identity()
        if not live or not live.get("in_campaign") or not live.get("game_started"):
            self.observations.detach_live_reader()
            return None
        current = getattr(self, "_live_world_reader", None)
        current_pipe = getattr(self, "_live_world_reader_pipe", None)
        if current is None or current_pipe != pipe or current.session_id != self.session_id:
            from iag.stellaris.execution.live_world_reader import LiveWorldReader

            current = LiveWorldReader(pipe, session_id=self.session_id)
            self._live_world_reader = current
            self._live_world_reader_pipe = pipe
        self.observations.attach_live_reader(current)
        return current

    @timed("read_now")
    def read_now(self, country_id, domains, *, share=False):
        """Read these domains of the running game this instant, for the query or order about to use them."""
        self._sync_live_reader()
        if domains is not None and self.observations.live_active():
            self.observations.refresh_live(country_id, only=domains, share=share)
            reads = batch.get()
            if share and reads and reads.get("scope") == (self.session_id, country_id, self.observations.timeline):
                reads["domains"].update(self.observations.program_domains(country_id, reads["since"]))

    def visible(self, country_id):
        return self.visible_world(country_id)[0]

    def visible_world(self, country_id):
        return self.focused_world(country_id, None)

    def focused_world(self, country_id, focus, *, snapshot=None):
        """An empire's view and the reading it was made from."""
        self.require_scope(self.session_id, country_id)
        self._sync_live_reader()
        settings = self.settings()
        root = settings.get("game_root")
        locale = settings.get("player_language")
        reads = batch.get()
        pinned = (reads.get("world") if reads and reads.get("scope") ==
                  (self.session_id, country_id, self.observations.timeline) else None)
        visible, world = self.observations.visible_snapshot(
            country_id, Path(root) if root else None, presentation=(settings, self._session_playset_order()),
            snapshot=snapshot or pinned, focus=focus)
        visible["player_language"] = locale
        domains = visible["domains"]
        if self._rules is not None and domains.get("economy", {}).get("ideology", {}).get("willpower"):
            from iag.stellaris.game_knowledge import normalized_version, SUPPORTED_46_SAVE_RULE_VERSIONS

            with self._lock:
                rules = self._rules.ideology_advocate_rules if self._rules is not None else None
            if (rules and normalized_version(visible.get("game_version")) == normalized_version(rules["game_version"])
                    and normalized_version(rules["game_version"]) in SUPPORTED_46_SAVE_RULE_VERSIONS):
                from iag.stellaris.state.empire_profiles import apply_advocate_rules

                for domain in ("economy", "diplomacy"):
                    willpower = domains.get(domain, {}).get("ideology", {}).get("willpower")
                    if willpower is not None:
                        apply_advocate_rules(willpower, rules)
        if event_state := visible.get("player_events"):
            from iag.stellaris.execution.player_event_choices import saved_event_candidates
            from iag.stellaris.game_knowledge import normalized_version, SUPPORTED_46_SAVE_RULE_VERSIONS

            with self._lock:
                rules = self._rules
                matching = (rules is not None and rules.package.status == "ready"
                            and normalized_version(rules.package.game_version) in SUPPORTED_46_SAVE_RULE_VERSIONS
                            and normalized_version(rules.package.game_version) == normalized_version(visible.get("game_version")))
                event_rules = rules.event_choices if matching else None
                event_state["definitions"] = saved_event_candidates(event_state, event_rules, locale=locale)
                if event_rules:
                    for row in event_state["situations"]["rows"]:
                        row["defined_approaches"] = event_rules.situation(row["key"], locale)
        return visible, world

    @timed("submit")
    def _office_mail_allowed(self, country, branch, raw):
        arguments = raw["arguments"]
        payload = arguments.get("payload", {})
        if (raw["role"] != "diplomacy" or raw["action_type"] != "diplomacy_action"
                or arguments.get("action") != "mail_send"
                or set(payload) - {"recipients", "content", "reply_to"}
                or len(payload.get("recipients", [])) != 1):
            return False, "The foreign office sends private letters only."
        if not self._desktop_native:
            return self.autonomous_domain_allowed(country, "diplomacy_action")
        office = self._harness_config(country).diplomacy
        if not (office and office.endpoint.enabled and self.settings().get("autonomy_enabled")
                and self._current_autonomy_allowed(country) and self._diplomacy_participant(country)
                and self.execution_config(country)["execution_authorized"]
                and branch == self.agent_history.scope):
            return False, "The foreign office has no current mandate."
        return True, "authorized"

    def submit(self, request, *, execution_scope=None, office_branch=None):
        self.require_live_game()
        raw = public_value(request)
        self.require_scope(raw["session_id"], raw["country_id"])
        country = int(raw["country_id"])
        action = raw["action_type"]
        if self._desktop_native and self._autonomy_revocation_reason():
            raise SessionWriteDenied("multiplayer_locked")
        if execution_scope is not None and (
                execution_scope.source.kind != "external_token"
                or execution_scope.campaign_id != raw["session_id"]
                or execution_scope.identity.country_id != country
                or not self.byoa.execution_granted(country, action)
                or (execution_scope.source.department is not None
                    and execution_scope.source.department != raw["role"])
                or action in {"military_create_operation", "diplomacy_action"}
                or raw["application_id"] not in self.native_ports.adapters):
            raise SessionWriteDenied("external_action_not_authorized")
        local_dialogue = self._in_diplomacy_dialogue(country)
        if local_dialogue and (raw["role"] != "diplomacy" or not dialogue.allows(action, raw["arguments"])):
            return {"accepted": False, "verified": False, "error": dialogue.WRITE_DENIED,
                    "evidence": {"effect_scope": "galaxy_meeting", "native_effect_verified": False}}
        if action not in {"military_create_operation", "diplomacy_action"} and self.native_ports.adapters:
            from iag.stellaris.execution.native_capabilities import BEFORE_POST, DEFERRED_READS, RECEIPT_READS
            deferred = {}
            gate = self._desktop_native and getattr(self, "_windows_native_session", None)
            if gate:
                self.automatic_turn.await_write_window()
            with acquire(self.native_ports.lock, "submit_wait"):
                self.require_scope(raw["session_id"], raw["country_id"])
                if self._desktop_native:
                    from .native_composition import DESKTOP_ROLES
                    expected_role = DESKTOP_ROLES.get(action)
                    if action == "select_event_option":
                        from iag.stellaris.execution.windows_player_events import department_for_offer
                        adapter = self.native_ports.adapters.get(raw["application_id"])
                        if adapter is None:
                            raise SessionWriteDenied("Event quote Application is unavailable.")
                        event_service = adapter.service(raw["session_id"], raw["country_id"])
                        try:
                            expected_role = department_for_offer(event_service, raw["arguments"].get("instance_id"))
                        except (ValueError, KeyError, OSError) as error:
                            raise SessionWriteDenied("Event quote does not belong to this Application.") from error
                    if expected_role != raw["role"]:
                        raise SessionWriteDenied("Action is outside the submitting department's authority.")
                allowed, reason = self.autonomous_domain_allowed(country, action)
                if not allowed:
                    raise SessionWriteDenied(reason)
                from iag.core.tool_timing import cancelled
                if cancelled.get()():
                    raise InterruptedError("Cancelled while waiting for submission")
                with self.automatic_turn.submission_pause(country):
                    if execution_scope is not None:
                        return self.native_ports.submit(request, execution_scope=execution_scope)
                    from iag.harness.native import NativeHarnessAdapter
                    adapter = self.native_ports.adapters.get(raw["application_id"])
                    if not isinstance(adapter, NativeHarnessAdapter):
                        return self.native_ports.submit(request)
                    token = DEFERRED_READS.set(deferred)
                    guard = BEFORE_POST.set(self.automatic_turn.await_write_window) if gate else None
                    try:
                        receipt = self.native_ports.submit(request)
                    finally:
                        if guard:
                            BEFORE_POST.reset(guard)
                        DEFERRED_READS.reset(token)
            # The original ticket is durable. Never hold the cross-empire
            # submission lock or pause the game while observing its effect.
            if receipt.accepted and not receipt.verified and receipt.run_id in deferred:
                from iag.core.tool_timing import phase
                token = RECEIPT_READS.set(set())
                try:
                    since = time.monotonic()
                    with phase("post_readback"):
                        settled = adapter.readback(request, receipt, deferred[receipt.run_id])
                    # A later callback can use the very reading that witnessed the Post.
                    # Never seed a new batch from a read that started before the Post.
                    reads = batch.get()
                    if reads is not None:
                        domains = self.observations.program_domains(country, since, after_post=True)
                        if domains:
                            reads.update(scope=(self.session_id, country, self.observations.timeline),
                                         domains=domains, since=since, world=self.observations.world(country))
                    return settled
                finally:
                    RECEIPT_READS.reset(token)
            return receipt
        if action in {"military_create_operation", "diplomacy_action"}:
            def permission():
                if office_branch is not None:
                    return self._office_mail_allowed(country, office_branch, raw)
                if local_dialogue:
                    return self._political_planning_allowed(country)
                return self.autonomous_domain_allowed(country, action)

            allowed, reason = permission()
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
                allowed, reason = permission()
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
                        player_directed=False,
                    )
                else:
                    arguments = raw["arguments"]
                    validated_payload = self._diplomacy.prepare_action(country, arguments["action"], arguments.get("payload", {}))
                    payload = {
                        **validated_payload,
                        "action": arguments["action"],
                        "request_id": str(uuid.uuid5(uuid.NAMESPACE_URL, request_id)),
                    }
                    if local_dialogue or office_branch is not None:
                        with self._lock:
                            allowed, reason = permission()
                            if not allowed:
                                raise SessionWriteDenied(reason)
                            result = self.async_runtime.run(
                                self._diplomacy.execute(country, payload)
                            )
                    else:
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
            if action == "diplomacy_action" and result.get("mail_id") and result.get("status") == "sent":
                received = self.async_runtime.run(self._diplomacy.delivery(result["mail_id"]))
                result = {**result, "received_event_id": received}
                if not received:
                    result["status"] = "pending"
            if action == "diplomacy_action" and result.get("status") in {"uncertain", "sending", "pending", "local"}:
                receipt = {"accepted": True, "verified": False, "run_id": request_id,
                           "error": "Political delivery outcome is unknown; reconcile the existing mail, do not resend.",
                           "evidence": {"domain_result": result, "effect_scope": "galaxy_meeting", "native_effect_verified": False}}
                self.store.finish_execution(request_id, receipt, "uncertain")
                return receipt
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
                "evidence": {"domain_result": result,
                             "effect_scope": "galaxy_meeting" if action == "diplomacy_action" else "military_operation_record",
                             "native_effect_verified": False},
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
        run_political_models=None,
        scheduled_departments=None,
        on_start=None,
    ):
        lock = self._empire_locks.setdefault(country_id, threading.Lock())
        with lock:
            if on_start is not None:
                on_start()
            if self.read_only_planning:
                process_diplomacy = False
            elif not self._current_autonomy_allowed(country_id):
                if self._desktop_native:
                    raise SessionWriteDenied(self._autonomy_denial(country_id))
                return {"state": "autonomy_blocked", "reason": self._autonomy_denial(country_id)}
            self.require_scope(session_id or self.session_id, country_id)
            if self.byoa.participants.owns_empire(self.session_id, country_id):
                return {"state": "external_governor_registered", "country_id": country_id}
            if not self.empire_enabled(country_id):
                return {"state": "empire_disabled", "country_id": country_id}
            if run_models and self._rules_waiting():
                return {"state": "rules_pending", "reason": self._rule_index_status["stage"]}
            if not self.read_only_planning:
                self._prepare_native_control()
            if self._desktop_native and not self.read_only_planning:
                military = (event.get("payload", {}).get("role") == "military" if event is not None
                            else "move_fleet" in self.execution_config(country_id)["allowed_actions"])
                observation = self._synchronize_decision_observation(country_id, military=military)
            else:
                from .decision_observation import dated_decision_facts
                saved = self.visible(country_id)
                observation = dated_decision_facts(saved, saved)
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
                metadata_patch=self._harness_player_context(country_id, political_context),
            )
            scheduled = {}
            if self._desktop_native and not self.read_only_planning and event is None:
                from iag.harness.contracts import AgentRole

                config = self.execution_config(country_id)
                supported = self._edition_native_actions() or frozenset()
                roles = {AgentRole(role) for role in self._desktop_role_names(country_id,
                    [action for action in config["allowed_actions"] if action in supported])}
                if self._harness_config(country_id, config).role(AgentRole.SUPREME) is not None:
                    roles.add(AgentRole.SUPREME)
                if scheduled_departments is not None:
                    roles.intersection_update(scheduled_departments | {AgentRole.SUPREME})
                    scheduled["all_scheduled_departments"] = True
                scheduled["scheduled_roles"] = frozenset(roles)
            try:
                result = harness.tick(
                    self.session_id,
                    str(country_id),
                    observation,
                    event=event,
                    run_models=run_models,
                    **scheduled,
                )
            except Exception:
                if self.store.get("managed_empires/" + self.session_id, str(country_id), {}).get("desired"):
                    self._managed_controller().change(country_id, "pause", galaxy_uuid=self._observed_galaxy_uuid())
                raise
            result = public_value(result)
            if run_models and result.get("errors") and self.store.get(
                    "managed_empires/" + self.session_id, str(country_id), {}).get("desired"):
                self._managed_controller().change(country_id, "pause", galaxy_uuid=self._observed_galaxy_uuid())
            if run_models and event is None:
                self.store.put("model_observation/" + self.session_id, str(country_id), {
                    "snapshot_id": observation.get("snapshot_id"),
                    "timeline": observation.get("timeline"),
                })
            date_synced = self._sync_diplomacy_date() if process_diplomacy else False
            political_models = run_models if run_political_models is None else run_political_models
            if political_models and self._diplomacy and process_diplomacy and date_synced:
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

    def _harness_player_context(self, country_id, political_context):
        settings = self.settings()
        language = settings.get("player_language")
        root = settings.get("game_root")
        if language and not root:
            from iag.stellaris.game_knowledge import detect_game_root
            root = detect_game_root(settings)
        countries = self.observations.countries()
        country = next((item for item in countries if item["country_id"] == country_id), None)
        observed_name = country["name"] if country else None
        if country and not observed_name and country["human_player"] and sum(row["human_player"] for row in countries) == 1:
            # The pinned save's header names the only player empire even without installed localization.
            observed_name = snapshot_meta(self.observations.snapshot)["empire_name"]
        return {
            **({"name": observed_name} if observed_name else {}),
            "political_context": political_context,
            "player_language": language,
            "player_game_root": str(root) if language and root else None,
        }

    def _run_ai_diplomacy(self, session_id, country_id, triggers):
        self.require_scope(session_id, country_id)
        token = dialogue.CURRENT_DIALOGUE.set((session_id, country_id))
        try:
            if not self._political_planning_allowed(country_id)[0]:
                return {"processed": 0}
            triggers = sorted(triggers, key=lambda trigger: trigger["kind"] == "annual_review")
            return {"processed": len(self._run_diplomacy_triggers(
                country_id, self.harness(country_id), self.visible(country_id), triggers=triggers,
            ))}
        finally:
            dialogue.CURRENT_DIALOGUE.reset(token)

    def _run_diplomacy_triggers(self, country_id, harness, observation, *, triggers=None):
        results = []
        self._require_current_autonomy()
        if triggers is None:
            triggers = self.async_runtime.run(self._diplomacy.model_invocations(country_id))
        allowed, reason = self._political_planning_allowed(country_id)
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
        adapter = self._diplomacy
        for trigger in triggers[:8]:
            if adapter is not self._diplomacy:
                break
            if self._in_diplomacy_dialogue(country_id) and not self._political_planning_allowed(country_id)[0]:
                break
            trigger_id = trigger["trigger_id"]
            try:
                harness.configure_empire(self.session_id, str(country_id),
                                        metadata_patch=self._harness_player_context(country_id, self.political_context(country_id)))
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
                        **({"dialogue_only": True} if self._in_diplomacy_dialogue(country_id) else {}),
                    },
                )
                if adapter is not self._diplomacy:
                    break
                if trigger.get("kind") == "diplomatic_mail":
                    planned = result.get("ok") or not result.get("retryable", True)
                    deliveries = self.agents.mail_work(country_id, self.observations.game_date,
                                                       planned=trigger_id if planned else None)
                    proof = (deliveries or {}).get(context["mail"]["id"])
                    if proof:
                        results.append({"trigger_id": trigger_id, "status": "confirmed_delivery", **proof})
                        continue
                    if result.get("ok"):
                        results.append({"trigger_id": trigger_id, "status": "awaiting_delivery",
                                        "planning": result["planning"]})
                        continue
                if not result.get("ok"):
                    if not result.get("retryable", True) and not result.get("already_processed"):
                        self.store.event(self.session_id, country_id, "diplomacy_trigger_planning_hold", result)
                    results.append(
                        {
                            "trigger_id": trigger_id,
                            "status": "held" if not result.get("retryable", True) else "pending",
                            "error": result.get("error"),
                            "retryable": bool(result.get("retryable", True)),
                        }
                    )
                    continue
                # The Harness has already imported and scheduled the department plan.
                # Acknowledge the trigger without a second direct execution path.
                self._require_current_autonomy()
                if self._in_diplomacy_dialogue(country_id) and not self._political_planning_allowed(country_id)[0]:
                    break
                applied = self.async_runtime.run(
                    self._diplomacy.finish_trigger(trigger_id, country_id, [])
                )
                results.append({"trigger_id": trigger_id, "planning": result["planning"], "result": applied})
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

    def queue_job(self, kind, country_id, callback, *, job_id=None, on_accept=None, on_terminal=None):
        if kind in {"governance", "connect_game"}:
            self.require_live_game()
        requires_autonomy = kind in {"governance", "chat"} and not self.read_only_planning
        if requires_autonomy:
            self._require_current_autonomy(country_id)
        with self._lock:
            completed = [
                key
                for key, value in self.jobs.items()
                if value["state"] in {"completed", "failed", "cancelled"}
            ]
            for key in completed[:-200]:
                self.jobs.pop(key, None)
        job_id = job_id or uuid.uuid4().hex
        session = self.session_id
        job = {
            "job_id": job_id,
            "kind": kind,
            "session_id": session,
            "country_id": country_id,
            "state": "queued",
            "created_at": datetime.now(UTC).isoformat(),
        }
        turn_done = Future() if kind == "chat" else None
        chat_key = (session, country_id)
        with self._lock:
            if on_accept is not None:
                job.update(on_accept())
            self.jobs[job_id] = job
            previous = self._chat_job_tails.get(chat_key) if turn_done else None
            if turn_done:
                self._chat_job_tails[chat_key] = turn_done

        def run():
            terminal = {}
            try:
                if job["state"] == "cancelled":
                    return
                if on_accept is None:
                    job.update(state="running", started_at=datetime.now(UTC).isoformat())
                if requires_autonomy and not self._current_autonomy_allowed(country_id):
                    terminal.update(state="cancelled", error=self._autonomy_denial(country_id))
                    return
                result = callback()
                if job["state"] == "cancelled":
                    return
                terminal.update(state="completed", result=public_value(result))
                if kind == "chat" and isinstance(result, dict) and result.get("errors"):
                    terminal.update(state="failed", error="; ".join(map(str, result["errors"])))
            except Exception as error:  # noqa: BLE001 - job must record failure
                if job["state"] == "cancelled":
                    return
                if requires_autonomy and isinstance(error, SessionWriteDenied):
                    terminal.update(state="cancelled", error=str(error))
                    return
                terminal.update(state="failed", error=str(error))
                if country_id is not None and kind != "chat":
                    self.store.message(
                        session, country_id, "system", "system", str(error)
                    )
                self.store.event(
                    session,
                    country_id,
                    "job_failed",
                    {"job_id": job_id, "job_kind": kind, "error": str(error)},
                )
            finally:
                final = {**job, **terminal, "finished_at": datetime.now(UTC).isoformat()}
                try:
                    if on_terminal is not None:
                        on_terminal(final)
                except Exception as error:  # A reply persistence failure must remain visible.
                    final.update(state="failed", error=f"chat_reply_persist_failed: {error}")
                finally:
                    with self._session_idle:
                        job.update(final)
                        self._session_idle.notify_all()
                    if turn_done is not None:
                        with self._lock:
                            if self._chat_job_tails.get(chat_key) is turn_done:
                                del self._chat_job_tails[chat_key]
                        turn_done.set_result(None)

        def schedule(_previous=None):
            if job["state"] == "cancelled":
                run()
            else:
                self.pool.submit(run)

        if previous is not None:
            previous.add_done_callback(schedule)
        else:
            schedule()
        return dict(job)

    def _current_autonomy_allowed(self, country_id=None):
        # Cached status is for display, never a side-effect admission permit.
        from .automatic_turn import CURRENT_TURN

        permit = CURRENT_TURN.get()
        if permit is not None and not permit.open():
            return False
        if self.read_only_planning:
            return False
        if self.gate.process_revocation() or self._autonomy_revocation_reason():
            return False
        if getattr(self, "_session_launch", None) is not None:
            self._refresh_campaign_binding(refresh_runtime=True)
        desktop = getattr(self, "_desktop_native", False)
        actor = self.bridge.player_country_id() if desktop else None
        if desktop and country_id is not None:
            actor = int(country_id)
        elif desktop and permit is not None:
            actors = {batch.country for batch in permit.batches.values()}
            if len(actors) == 1:
                actor = next(iter(actors))
        elif desktop and (dialogue_scope := dialogue.CURRENT_DIALOGUE.get()) is not None:
            if dialogue_scope[0] != self.session_id:
                return False
            actor = self._dialogue_actor(dialogue_scope[1])
        try:
            if getattr(self, "_desktop_native", False) and (
                    not self._windows_native_bindings()
                    or self._desktop_execution_reason(actor) is not None):
                return False
            if desktop and permit is not None and actor != self.bridge.player_country_id():
                # Host pause permission never substitutes for this actor's acknowledged scope.
                if self.automatic_turn.context(actor) is None:
                    return False
                return self.gate.autonomy_allowed() and permit.open()
            windows_composed = sys.platform == "win32" and getattr(self, "native_composition", None) is not None
            status = (self._platform_native_status(include_managed=False) if windows_composed
                      else self.executor.native_status())
            self.gate.observe_native_guard(status.get("multiplayer_guard"))
            if windows_composed and self._windows_native_bindings() and status.get("authorized") is not True:
                return False
        except Exception:
            self.gate.invalidate("Current native guard could not be confirmed")
        return self.gate.autonomy_allowed() and (permit is None or permit.open())

    def _harness_autonomy_allowed(self):
        from .automatic_planning import PLANNING
        from .automatic_turn import binding_identity

        if (scope := dialogue.CURRENT_DIALOGUE.get()) is not None:
            if scope[0] != self.session_id:
                raise SessionWriteDenied("AI empire diplomacy session changed.")
            allowed, reason = self._political_planning_allowed(scope[1])
            if not allowed:
                raise SessionWriteDenied(reason)
            return True

        if (view := PLANNING.get()) is not None:
            batch = view.batch
            if (not batch.open() or self.session_id != batch.session_id
                    or self.observations.timeline != batch.observation["timeline"]
                    or not self.settings().get("autonomy_enabled")
                    or not self.automatic_turn.settings(batch.key)["enabled"]
                    or (context := self.automatic_turn.context(batch.country)) is None
                    or binding_identity(*context) != batch.native_identity):
                raise SessionWriteDenied("automatic_turn_finished")
            return True
        allowed = self._current_autonomy_allowed()
        if not allowed and self._desktop_native:
            raise SessionWriteDenied(self._autonomy_denial())
        return allowed

    def _window_completion(self, *args, **kwargs):
        from iag.infrastructure.llm.model_client import chat_completion_message
        from .automatic_turn import CURRENT_TURN
        from .automatic_planning import PLANNING

        permit = CURRENT_TURN.get()
        view = PLANNING.get()
        if view is not None or dialogue.CURRENT_DIALOGUE.get() is not None:
            self._harness_autonomy_allowed()
        if permit is not None and not permit.open():
            raise SessionWriteDenied("automatic_turn_finished")
        scope = self.agent_history.scope
        result = (self.completion_fn or chat_completion_message)(*args, **kwargs)
        if self.agent_history.scope != scope:
            raise SessionWriteDenied("save_timeline_reloaded")
        if view is not None or dialogue.CURRENT_DIALOGUE.get() is not None:
            self._harness_autonomy_allowed()
        if permit is not None and not permit.open():
            raise SessionWriteDenied("automatic_turn_finished")
        return result

    def _require_current_autonomy(self, country_id=None):
        self.require_live_game()
        if not self._current_autonomy_allowed(country_id):
            raise SessionWriteDenied(self._autonomy_denial(country_id))

    def session_producer(self):
        self.require_live_game()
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
                native_status_provider=self._platform_native_status,
                headless_session=key[0],
                peer_collector=peer,
            )
            self._session_producer.start()
            self._session_producer_key = key
        return self._session_producer

    def _poll_session(self):
        previous = self._windows_native_session
        status = self._poll_bound_session()
        if self._windows_native_session is not None and self._windows_native_session != previous:
            self.automatic_turn.sync_permission()
        return status

    @_locked
    def _poll_bound_session(self):
        # Endpoint changes and native evidence application must be atomic with
        # respect to each other; an old in-flight probe cannot reopen writes.
        self._configure_desktop_native()
        if self._windows_native_bindings():
            try:
                self._ensure_windows_native_session()
            except (OSError, ValueError, RuntimeError) as error:
                from iag.stellaris.execution.native_runtime import NativeRuntimeBusy

                # While another request holds the one-client pipe, the last evidence keeps
                # its own five-second life; a missed refresh is not a changed session.
                if not isinstance(error, NativeRuntimeBusy):
                    self._desktop_window = (0.0, None)
                    self.gate.invalidate(str(error))
                status = self.gate.status()
                self.byoa.poll_window(status)
                return status
        self.session_producer().poll(
            {"session_id": self.session_id, "timeline": self.observations.timeline}
        )
        status = self.gate.status()
        self.byoa.poll_window(status)
        if status.sticky_locked:
            if self._harness is not None:
                self._harness.revoke_autonomy(self.session_id, status.reason)
            for job in self.jobs.values():
                if job.get("session_id") == self.session_id and job.get("state") in {"queued", "running"}:
                    job.update(state="cancelled", error=status.reason)
        return status

    def connect_game(self):
        self.require_live_game()
        self._require_own_runtime()
        result = self.executor.connect()
        if self._windows_native_bindings():
            self._refresh_campaign_binding(refresh_runtime=True)
        self._poll_session()
        self._refresh_campaign_binding(refresh_runtime=True)
        return {
            "runtime": result,
            "session": public_value(self.gate.status()),
            "capabilities": self.executor.capabilities(),
        }

    def connect_windows_test_instance(self, launch, *, loader_started_unix, save_directory):
        """Adopt an explicit isolated loader result through the normal product connection."""
        from iag.stellaris.execution.native_runtime import NativeRuntimeClient

        self.require_live_game()
        if self._session_launch is not None or launch.get("test_instance") is not True or (
                launch.get("status") != "launched" or launch.get("runtime_ready") is not True):
            raise SessionWriteDenied("An isolated, ready test-instance launch is required.")
        pipe, pid, ticks = launch["pipe"], launch["pid"], launch["process_creation_time"]
        if type(pid) is not int or pid <= 0 or not isinstance(ticks, str) or (
                self.launch_host.process_start_ticks(pid) != ticks):
            raise SessionWriteDenied("The test instance process creation time could not be verified.")
        client = NativeRuntimeClient(pipe)
        guard = client.inspect_multiplayer_guard()
        if (guard.get("process_id"), guard.get("process_start_ticks")) != (pid, ticks):
            raise SessionWriteDenied("The test instance pipe does not own the reported process.")
        if client.inspect_windows_test_state().get("test_instance") is not True:
            raise SessionWriteDenied("The runtime is outside test-instance mode.")
        self.save_settings({"native_endpoint": pipe, "save_directory": str(save_directory)})
        preflight = self.launch_preflight() if self._desktop_native else None
        if self._desktop_native and not (preflight.get("edition_selection") or {}).get("selected"):
            raise SessionWriteDenied("The isolated product path requires a matching Edition package.")
        self._session_launch = {"status": "launched", "pipe": pipe, "test_instance": True,
                                "process": {"pid": pid, "process_creation_time": ticks},
                                "loader_started_unix": loader_started_unix,
                                **({"preflight": preflight} if preflight is not None else {})}
        return self.connect_game()

    def _configure_desktop_native(self):
        """Derive the runtime's upper bound from the owned launch and confirmed save."""
        if not self._desktop_native or self.read_only_planning:
            return
        from .native_composition import ConfiguredNativeServices, DESKTOP_ACTION_TYPES, desktop_bindings
        from .native_ports import NativePorts
        from .player_event_windows import execution_event_window, granted_categories, irreversible_granted

        edition, launch = self._selected_edition(), self._session_launch or {}
        identity = self.bridge.identity()
        if (not edition or launch.get("status") != "launched" or not identity or not identity["verified"]
                or self._campaign_binding["state"] != campaign_binding.BOUND
                or self._campaign_binding["source"] != campaign_binding.SOURCE_RUNTIME):
            return
        actions = set(edition["actions"]) & DESKTOP_ACTION_TYPES
        if not actions:
            return
        country = identity["country_id"]
        runtime = self._campaign_runtime_cache[2] or {}
        if runtime.get("player_country_id") != country:
            return
        key = self.session_id, country, edition["profile_id"], launch["pipe"]
        if key == self._desktop_binding_key:
            return
        root = self._desktop_native_root(*key[:3])
        with self.native_ports.lock:
            if self.native_composition is not None:
                self.native_ports.release_session(self._desktop_binding_key[0])
                self.native_composition.close()
            self.native_composition = ConfiguredNativeServices(
                desktop_bindings(root, self.session_id, country, launch["pipe"], actions),
                windows_desktop=True, rules_service_factory=self.rules,
                queue_source=self._construction_queue_context, fleet_source=self._windows_fleet_observation,
                department_snapshot_source=self._windows_department_snapshot,
                event_window_source=lambda country: execution_event_window(self, country),
                event_categories_source=lambda country: granted_categories(self, country),
                event_irreversible_source=lambda country: irreversible_granted(self, country),
                edition_actions=self._edition_native_actions)
            ports = NativePorts(self.native_composition.adapters, edition_actions=self._actor_native_actions)
            self.native_ports.adapters = ports.adapters
            self._windows_native_session = None
            self._desktop_binding_key = key

    def _desktop_native_root(self, session_id, country, profile):
        key = hashlib.sha256(f"{session_id}/{country}/{profile}".encode()).hexdigest()
        return self.data_dir / "desktop-native" / key

    def _windows_native_bindings(self):
        if sys.platform != "win32" or self.native_composition is None:
            return ()
        session = self.session_id
        return tuple(binding for binding in self.native_composition.bindings.values()
                     if binding.session_id == session)

    def _ensure_windows_native_session(self):
        from iag.stellaris.execution.native_windows import bind_session, is_windows_session

        if (self._campaign_binding["state"] != campaign_binding.BOUND
                or self._campaign_binding["source"] != campaign_binding.SOURCE_RUNTIME
                or not self._session_launch):
            return
        guard = self._require_own_runtime()
        self.gate.observe_native_guard(guard)
        client = self.executor.native_client()
        if not self.gate.autonomy_allowed():
            return
        identity = client.session_identity(request_id="platform-win-" + uuid.uuid4().hex)
        process = self._session_launch["process"]
        country = identity["country_id"]
        if self._desktop_native:
            if not self._desktop_player_matches(country) or guard.get("live_player_country_id", country) != country:
                return
            self._desktop_window = (time.monotonic(), identity.get("paused"))
        bindings = [b for b in self._windows_native_bindings() if b.country_id == country]
        if not bindings or identity["process_id"] != process["pid"]:
            return
        paths = {Path(b.config["native_capability_session_path"]).resolve() for b in bindings}
        if len(paths) != 1:
            raise ValueError("Windows Applications for the local actor must share one session file.")
        path = paths.pop()
        ticks = process["process_creation_time"]
        previous = self._windows_native_session
        if previous is None and path.is_file():
            previous = json.loads(path.read_text(encoding="utf-8"))
        expected_build = ("sha256:" + self._session_launch["preflight"]["edition_selection"]["game_sha256"]
                          if self._desktop_native else None)
        if self._desktop_native and expected_build:
            from .single_player import launch_binding
            _, operator = launch_binding(self, identity)
            if operator and operator['build_id'] == expected_build:
                previous = operator
        if not (is_windows_session(previous) and (expected_build is None or previous["build_id"] == expected_build)
                and previous["pid"] == process["pid"]
                and previous["start_ticks"] == ticks and previous["country_id"] == country
                and previous["world_identity"] == identity["world_identity"]
                and previous.get("world_generation", 0) == identity.get("world_generation", 0)):
            previous = bind_session(
                client, country_id=country, start_ticks=ticks,
                game_root=self._session_launch.get("game_root") or self.settings()["game_root"],
                path=None, expected_pid=process["pid"], expected_build_id=expected_build)
        # Catalog readers construct and cache operators from this file under the same lock.
        with self.native_composition.lock:
            if previous != self._windows_native_session:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(previous, indent=1), encoding="utf-8")
                self.native_composition.close()
                self._windows_native_session = previous

    def _platform_native_status(self, *, include_managed=True):
        self._byoa_game_date = None
        status = self.executor.native_status()
        if not self._windows_native_bindings():
            return status
        from iag.stellaris.execution.native_windows import current_session_status

        context = self._windows_native_session
        launch = self._session_launch or {}
        process = launch.get("process") or {}
        guard = status.get("multiplayer_guard") or {}
        if (guard.get("process_id"), guard.get("process_start_ticks")) != (
                process.get("pid"), process.get("process_creation_time")):
            return {"multiplayer_guard": None}
        if context is None or guard.get("write_allowed") is not True:
            return {"multiplayer_guard": guard}
        if self._desktop_native and (
                self._desktop_execution_reason(context["country_id"], guard=guard) not in {None, "governance_required"}):
            return {"multiplayer_guard": guard}
        state = current_session_status(self.executor.native_client(), context)
        self._desktop_window = (time.monotonic(), state.get("paused"))
        if not player_session(state) or state.get("authorized") is not True:
            return {"multiplayer_guard": guard, "paused": state.get("paused")}
        # ResearchSession reports the engine's raw date; use the verified
        # campaign identity's displayed date for external observations.
        self._byoa_game_date = (self._campaign_runtime_cache[2] or {}).get("date")
        countries = [context["country_id"]]
        if include_managed and state.get("single_player") is True:
            countries.extend(self.byoa.active_managed_countries())
        return {**state, "multiplayer_guard": guard, "authorized_country_ids": countries}

    def _require_own_runtime(self):
        """On Windows, connect only to the runtime of the game this OGAS launched.

        A game can outlive the OGAS that launched it, so even an installation-specific
        pipe may be served by a game another OGAS (e.g. the other release channel, with its own
        data directory and launch record) launched.  The pipe must be the one recorded for this
        backend's launch and must report that launch's process (PID and creation time).
        """
        if sys.platform != "win32":
            return
        launch = self._session_launch or {}
        process = launch.get("process") or {}
        pipe = launch.get("pipe")
        if (launch.get("status") != "launched" or not pipe or self.settings().get("native_endpoint") != pipe
                or not self._pipe_matches_installation(launch)):
            raise SessionWriteDenied("native_runtime_not_owned: OGAS connects only to the runtime of a game it "
                                     "launched itself; launch Stellaris from OGAS.")
        guard = self._guard_probe(pipe)
        if (guard.get("process_id"), guard.get("process_start_ticks")) != (process.get("pid"),
                                                                           process.get("process_creation_time")):
            raise SessionWriteDenied("native_runtime_not_owned: the runtime pipe is served by a different process "
                                     "than the game this OGAS launched.")
        return guard

    def _pipe_matches_installation(self, launch):
        if launch.get("test_instance"):
            return True
        pipe = launch.get("pipe")
        scheme = launch.get("normal_pipe_scheme")
        result = launch.get("loader_result") or {}
        if scheme is None and result.get("pipe_scheme") is None and not uses_installation_pipe(pipe):
            return True  # Earlier packages report the original endpoint.
        if (scheme != NORMAL_PIPE_SCHEME or result.get("pipe_scheme") != scheme
                or result.get("pipe") != pipe):
            return False
        try:
            return pipe == normal_pipe_for_executable(self.launch_paths().game_exe)
        except (OSError, ValueError):
            return False

    # -- playsets and launch (T-033) ------------------------------------------
    def _mod_environment(self):
        from iag.stellaris.game_knowledge import detect_game_root
        from iag.stellaris.mods import steam_libraries
        from iag.stellaris.mods.service import ModEnvironment

        settings = self.settings()
        user_dir = settings.get("mod_user_data_dir") or self.launch_host.default_user_dir()
        if not user_dir:
            raise ValueError("Configure mod_user_data_dir (the Stellaris user directory).")
        steam_root = settings.get("steam_root") or self.launch_host.steam_root()
        libraries = list(steam_libraries(Path(steam_root)) if steam_root else ())
        game_root = detect_game_root(settings)
        if game_root is not None:
            parts = [part.lower() for part in Path(game_root).parts]
            if len(parts) >= 3 and parts[-3:-1] == ["steamapps", "common"]:
                libraries.append(Path(game_root).parents[2])
        version = settings.get("game_version")
        return ModEnvironment(Path(user_dir), tuple(dict.fromkeys(libraries)),
                              None if version in (None, "", "unknown") else str(version))

    def launch_paths(self):
        from iag.core.paths import project_root
        from iag.stellaris.game_knowledge import detect_game_root

        settings = self.settings()
        executable = settings.get("game_executable")
        if not executable:
            root = detect_game_root(settings)
            if root is None:
                raise ValueError("Configure game_root (the Stellaris installation directory).")
            executable = Path(root) / "stellaris.exe"
        runtime = settings.get("native_runtime_dir") or project_root() / "native_runtime"
        return LaunchPaths(Path(executable), Path(runtime))

    def launch_preflight(self):
        return self.launcher.preflight(self.launch_paths())

    def empire_designs(self, payload=None, *, locale=None):
        if payload is not None and self._autonomy_revocation_reason():
            raise SessionWriteDenied("multiplayer_locked")
        from iag.platform.game_names import game_names, name_sources
        from iag.stellaris.empires.user_designs import UserDesigns
        from iag.stellaris.game_knowledge import detect_game_root

        store = UserDesigns(self._mod_environment().user_dir)
        settings = self.settings()
        root = detect_game_root(settings)
        catalog = {}
        if root and (store.path.is_file() or store.backup.is_file()):
            # The login terminal can change languages before any save or identity exists.
            sources = name_sources(root.resolve(), settings, ())
            catalog = game_names(sources, locale or settings.get("player_language"))
        return self.launcher.empire_designs(store, catalog, payload, game_exe=self.launch_paths().game_exe)

    def launch_path_report(self):
        """Each path the launch uses: value, whether it was set or detected, and whether it exists."""
        from iag.core.paths import project_root
        from iag.stellaris.game_knowledge import detect_game_root

        settings = self.settings()

        def executable():
            root = detect_game_root(settings)
            return str(Path(root) / "stellaris.exe") if root else None

        # Detection (Steam libraries, registry, known folders) runs only for unset keys.
        detect = {
            "game_executable": executable,
            "native_runtime_dir": lambda: str(project_root() / "native_runtime"),
            "steam_root": lambda: str(self.launch_host.steam_root() or "") or None,
            "mod_user_data_dir": lambda: str(self.launch_host.default_user_dir() or "") or None,
        }
        report = {}
        for key, fallback in detect.items():
            value = settings.get(key) or fallback()
            report[key] = {"value": value, "source": "setting" if settings.get(key) else ("detected" if value else "missing"),
                           "exists": bool(value) and Path(value).exists()}
        return report

    def _live_multiplayer_guard(self, *, refresh=False, uncached=False):
        """Read the bound OGAS-launched game; uncached admission requires a fresh pipe reply."""
        launch = self._session_launch
        if not isinstance(launch, dict) or launch.get("status") not in {"launched", "launched_degraded"}:
            return None if uncached else self.gate.native_guard_snapshot()
        if not self._pipe_matches_installation(launch):
            return None
        process = launch.get("process") or {}
        pid, ticks = process.get("pid"), process.get("process_creation_time")
        pipe = launch.get("pipe")
        current = self.gate.native_guard_snapshot()
        age = self.gate.native_guard_age()
        matches_bound = (
            isinstance(current, dict)
            and current.get("process_id") == pid
            and current.get("process_start_ticks") == ticks
        )
        if (refresh or uncached) and pipe and type(pid) is int and isinstance(ticks, str):
            if uncached or not (matches_bound and age is not None and age <= 2.5):
                try:
                    guard = self._guard_probe(pipe)
                    if (
                        isinstance(guard, dict)
                        and guard.get("process_id") == pid
                        and guard.get("process_start_ticks") == ticks
                    ):
                        try:
                            self.gate.observe_native_guard(guard)
                        except SessionWriteDenied:
                            pass
                        return self.gate.native_guard_snapshot()
                    return current if (matches_bound and current.get("sticky_locked") is True) else None
                except Exception:  # noqa: BLE001 - unreachable pipe never keeps stale allowed state
                    if matches_bound and current.get("sticky_locked") is True:
                        return current
                    return None
        return current if matches_bound and not uncached else None

    def _read_campaign_identity(self, launch, *, refresh):
        """Read the bound game without publishing a result while a grant is in flight."""
        if not isinstance(launch, dict) or launch.get("status") not in {"launched", "launched_degraded"}:
            return None
        if not self._pipe_matches_installation(launch):
            return None
        process = launch.get("process") or {}
        pid, ticks = process.get("pid"), process.get("process_creation_time")
        pipe = launch.get("pipe")
        if not pipe or type(pid) is not int or not isinstance(ticks, str):
            return None
        identity_key = (pid, ticks)
        cached_at, cached_key, cached_payload = self._campaign_runtime_cache
        if not refresh and cached_key == identity_key and cached_payload is not None and (time.monotonic() - cached_at) <= 2.5:
            return cached_at, cached_key, dict(cached_payload)
        try:
            payload = self._campaign_probe(pipe)
        except Exception:  # noqa: BLE001 - unreachable runtime falls back to save-based or unverified
            return None
        if (
            not isinstance(payload, dict)
            or payload.get("schema") != campaign_binding.RUNTIME_SCHEMA
            or payload.get("process_id") != pid
            or payload.get("process_start_ticks") != ticks
        ):
            return None
        return time.monotonic(), identity_key, dict(payload)

    def _live_campaign_identity(self, *, refresh=False):
        runtime = self._read_campaign_identity(self._session_launch, refresh=refresh)
        self._campaign_runtime_cache = runtime or (0.0, None, None)
        return dict(runtime[2]) if runtime else None

    def live_clock(self):
        """Date and pause state of the running game, read from the game itself.
        None while no game is linked; a save's date is never offered in its place."""
        live = self._live_campaign_identity()
        if not live or not live.get("date"):
            return None
        at, paused = self._desktop_window
        return {"game_date": str(live["date"]), "source": "running_game",
                "paused": paused if time.monotonic() - at <= 5 else None}

    def _autonomy_revocation_reason(self):
        # Persistent veto only. A clear result never substitutes for the live guard.
        from iag.harness.storage import HarnessStore

        reason = getattr(self._harness, "autonomy_revocation_reason", None)
        if isinstance(reason, str) and reason:
            return reason
        filename = "harness-planning.sqlite3" if self.read_only_planning else "harness.sqlite3"
        reason = HarnessStore.pending_multiplayer_revocation(self._harness_path(filename), self.session_id)
        if not reason and self.agent_history.timeline:
            return HarnessStore.pending_multiplayer_revocation(self.data_dir / filename, self.session_id)
        return reason

    def launch_status(self):
        return {"planning_mode": self.planning_mode(), "paths": self.launch_path_report(),
                "session_launch": public_value(self._session_launch),
                "last_launch": self.store.get("launch", "last"),
                "current_playset_id": self.playsets.store.current_playset_id,
                "autonomy_revocation_reason": self._autonomy_revocation_reason(),
                "multiplayer_guard": self._live_multiplayer_guard(refresh=True)}

    def launch_game(self, payload):
        unknown = set(payload) - {"playset_id", "plain", "continue_last_save"}
        if unknown:
            raise ValueError("Unknown launch field: " + ", ".join(sorted(unknown)))
        plain = payload.get("plain", False)
        resume = payload.get("continue_last_save", False)
        if resume is True and self._autonomy_revocation_reason():
            raise SessionWriteDenied("multiplayer_locked")
        if not isinstance(plain, bool) or not isinstance(resume, bool):
            raise ValueError("plain and continue_last_save must be booleans.")
        if self._operator_read_only:
            raise ValueError("The backend was started with --read-only-planning; restart it without the flag "
                             "to launch Stellaris from OGAS.")
        playset_id = payload.get("playset_id", self.playsets.store.current_playset_id)
        if playset_id is not None:
            self.playsets.store.get(playset_id)
        paths = self.launch_paths()
        game_args = self._game_arguments(paths) + (("--continuelastsave",) if resume else ())
        return {"job": self.queue_job("launch_game", None,
                                      lambda: self._run_launch(paths, playset_id, plain, game_args))}

    @staticmethod
    def _game_arguments(paths):
        """``exeArgs`` from the game's own launcher-settings.json, as the Paradox Launcher passes them."""
        settings_file = paths.game_exe.parent / "launcher-settings.json"
        if not settings_file.is_file():
            return ()
        try:
            values = json.loads(settings_file.read_text(encoding="utf-8-sig")).get("exeArgs", [])
        except (OSError, ValueError, AttributeError) as error:
            raise ValueError(f"Cannot read {settings_file}: {error}") from error
        if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
            raise ValueError(f"{settings_file} exeArgs must be a list of strings.")
        return tuple(values)

    def _run_launch(self, paths, playset_id, plain, game_args, *, single=None):
        reload_env = self.managed_reload_environment() if self._desktop_native and not plain else {}
        outcome = self.launcher.launch(paths, playset_id=playset_id, plain=plain, game_args=game_args,
                                       **({"single": single} if single else {}),
                                       **({"claims_file": reload_env["OGAS_MANAGED_EMPIRE_CLAIMS_FILE"]} if reload_env else {}))
        status = outcome["status"]
        if status in SESSION_LAUNCH_STATES and outcome.get("materialization"):
            outcome["mod_consistency"] = {"status": "unverified", "reason": "no save written by this game observed yet",
                                          "order_evidence": "dlc_load_sha256_verified_before_process_creation"}
            outcome["game_root"] = str(paths.game_exe.resolve().parent)
            with self._lock:
                self._session_launch = outcome
                self._invalidate_rules()
        if status == "launched":
            self._switch_mode(None)
            try:
                if outcome.get("pipe"):
                    from .launch_host import wait_for_pipe

                    self.save_settings({"native_endpoint": outcome["pipe"],
                                        **({"game_root": outcome["game_root"]} if self._desktop_native else {})})
                    # The loader's handshake used the first pipe instance; wait for the next one.
                    wait_for_pipe(outcome["pipe"])
                outcome["connection"] = public_value(self.connect_game())
            except Exception as error:  # noqa: BLE001 - connection failure degrades, never retries attach
                outcome.update(status="launched_degraded", reason_code="runtime_unreachable",
                               reason=REASONS["runtime_unreachable"], detail=str(error))
            else:
                if self.gate.status().sticky_locked:
                    outcome.update(status="launched_degraded", reason_code="multiplayer_latched",
                                   reason=REASONS["multiplayer_latched"], detail=self.gate.status().reason)
        if outcome["status"] in SESSION_LAUNCH_STATES:
            self._refresh_campaign_binding(refresh_runtime=True)
        if outcome["status"] != "launched" and status != "blocked":
            self._switch_mode({"reason_code": outcome["reason_code"], "detail": outcome.get("detail"),
                               "launch_id": outcome["launch_id"],
                               "plain_launch_available": bool(outcome.get("plain_launch_available"))})
        outcome["planning_mode"] = self.planning_mode()
        stored = public_value(outcome)
        self.store.put("launch", "last", stored)
        self.store.event(self.session_id, None, "game_launch", {
            "launch_id": outcome["launch_id"], "status": outcome["status"], "reason_code": outcome["reason_code"],
            "mode": outcome["planning_mode"]["mode"]})
        self.warm_rules()
        return stored

    def resume_launched_session(self):
        """After OGAS restarts, re-bind the game it launched, or explain why it cannot.

        The persisted launch is resumed only when its process is still alive with the
        recorded creation time.  A native session additionally requires the runtime pipe to
        report that same process; anything else degrades to read-only planning.  OGAS never
        attaches to, or loads anything into, a process; it only reconnects to the pipe the
        early-loaded runtime already serves.
        """
        last = self.store.get("launch", "last")
        if self._operator_read_only or not isinstance(last, dict) or last.get("status") not in SESSION_LAUNCH_STATES:
            return {"state": "nothing_to_resume"}
        process = last.get("process") or {}
        pid, ticks = process.get("pid"), process.get("process_creation_time")
        if type(pid) is not int or not isinstance(ticks, str) or self.launch_host.process_start_ticks(pid) != ticks:
            return {"state": "game_exited", "launch_id": last.get("launch_id")}
        with self._lock:
            self._session_launch = last
            self._invalidate_rules()
        degraded = None
        if last["status"] == "launched":
            try:
                if not self._pipe_matches_installation(last):
                    raise SessionWriteDenied("The configured installation differs from the recorded launch.")
                guard = self._guard_probe(last.get("pipe"))
                same = guard.get("process_id") == pid and guard.get("process_start_ticks") == ticks
            except Exception as error:  # noqa: BLE001 - an unreachable pipe degrades
                same, guard = False, {"error": str(error)}
            if same:
                if last.get("pipe"):
                    self.save_settings({"native_endpoint": last["pipe"]})
                self._switch_mode(None)
                try:
                    self.gate.observe_native_guard(guard)
                except SessionWriteDenied as error:
                    degraded = {"reason_code": "guard_not_installed", "detail": str(error)}
                else:
                    if guard.get("sticky_locked") is True or self.gate.status().sticky_locked:
                        degraded = {"reason_code": "multiplayer_latched",
                                    "detail": guard.get("reason") or self.gate.status().reason}
                    else:
                        self._check_saves_since_launch()
                        if self._desktop_native:
                            self._settle_native_receipts()
                        return {"state": "resumed_native", "launch_id": last["launch_id"], "pid": pid}
            else:
                degraded = {"reason_code": "runtime_unreachable", "detail": "OGAS restarted and could not verify the runtime "
                            "of the game it launched; it does not reconnect to an unverified process."}
        else:
            degraded = {"reason_code": last.get("reason_code") or "loader_failed", "detail": last.get("detail")}
        self._switch_mode({**degraded, "launch_id": last["launch_id"],
                           "plain_launch_available": bool(last.get("plain_launch_available"))})
        return {"state": "resumed_read_only", "launch_id": last["launch_id"], "pid": pid,
                "reason_code": degraded["reason_code"]}

    def _new_observation_source(self):
        return ObservationSource(
            self.data_dir / "snapshots",
            name_settings=lambda: (self.settings(), self._session_playset_order()),
            history=self.agent_history,
        )

    def _session_playset_order(self):
        from iag.rules.load_order import PlaysetOrder

        record = (self._session_launch or {}).get("materialization")
        if not record:
            return None
        return PlaysetOrder(playset_id=record["playset_id"], revision=record["playset_revision"],
                            dlc_load_sha256=record["dlc_load_sha256"], user_data_dir=record["user_dir"],
                            entries=tuple(item["registry_path"] for item in record["enabled"]))

    def _check_mod_consistency(self, saves):
        """Evidence: the first save the launched game wrote, in any campaign (``saves`` oldest first)."""
        import zipfile

        from iag.stellaris.mods import compare_loaded_mods, meta_mods

        launch = self._session_launch
        if not launch or (launch.get("mod_consistency") or {}).get("status") != "unverified":
            return
        for save in saves:
            try:
                data = save.read_bytes()
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    meta = archive.read("meta").decode("utf-8-sig", errors="replace")
            except (OSError, KeyError, zipfile.BadZipFile):
                return  # still being written; the next tick reads it
            names = meta_mods(meta)
            if names is not None:
                break
        else:
            return
        date = re.search(r'(?m)^date="([^"]+)"', meta)
        report = compare_loaded_mods(launch["materialization"], names, evidence={
            "kind": "save_meta_mods", "snapshot_sha256": hashlib.sha256(data).hexdigest(),
            "game_date": date.group(1) if date else None, "save_name": save.name, "campaign": save.parent.name})
        launch["mod_consistency"] = report
        if report["status"] != "consistent":
            # R-T-033 ruling 2: rules knowledge would not match the game, so a native
            # session degrades.  An existing read-only reason is kept; the report says why.
            if not self.read_only_planning:
                self._switch_mode({"reason_code": "mod_set_mismatch", "launch_id": launch["launch_id"],
                                   "detail": "not loaded: " + (", ".join(report["not_loaded"]) or "-")
                                   + "; unexpected: " + (", ".join(report["unexpected"]) or "-"),
                                   "plain_launch_available": False}, tick_held=True)
                launch["status"] = "launched_degraded"
                launch["reason_code"] = "mod_set_mismatch"
                launch["reason"] = REASONS["mod_set_mismatch"]
            launch["planning_mode"] = self.planning_mode()
            self.store.event(self.session_id, None, "mod_load_mismatch", {
                "launch_id": launch["launch_id"], "not_loaded": report["not_loaded"],
                "unexpected": report["unexpected"], "mode": launch["planning_mode"]["mode"]})
        self.store.put("launch", "last", public_value(launch))

    def chat(self, country_id, payload):
        self.require_scope(self.session_id, country_id)
        message = str(payload["message"]).strip()
        role = str(payload.get("role", "supreme_leader"))
        if role not in ROLES or not message or len(message) > 12000:
            raise ValueError("Choose a valid role and a message of 1–12000 characters.")
        # A message is an input to that minister's conversation. It needs no pause, no game
        # link and no governance cycle; what the minister can do about it is up to its tools.
        return self.agents.send(country_id, role, message)

    def chat_history(self, country_id, role=None):
        return self.agents.transcript(country_id, role or "supreme_leader")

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
        self.require_live_game()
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

    def _rules_for_planning(self, observation):
        from .automatic_planning import PLANNING

        if (view := PLANNING.get()) is not None:
            return view.batch.rules
        self.require_scope(observation.session_id, observation.country_id)
        if observation.state.get("game_version") and self.settings().get("game_root"):
            return self._ready_rules(chat_context=_CHAT_RULES_CONTEXT.get())
        return None

    def _ready_rules(self, *, chat_context=None):
        """Planning may request indexing, but never wait for a cold parser build."""
        self.warm_rules(force=True)
        with self._lock:
            if self._rules is None and chat_context is not None:
                status = self._rule_index_status
                chat_context.update(stage=status["stage"])
                if status.get("error_code"):
                    chat_context["error_code"] = status["error_code"]
            return self._rules

    def warm_rules(self, *, force=False):
        """Start one background build for the current launch/configuration."""
        if not (self._prewarm_rules or force):
            return
        with self._lock:
            generation = self._rules_generation
            if (self._stop.is_set() or self._rules is not None or not self.settings().get("game_root")
                    or self._rules_requested_generation == generation):
                return
            self._rules_requested_generation = generation
            self._rule_index_status = {"stage": "queued"}
            self.pool.submit(self._warm_rules_job, generation)

    def _warm_rules_job(self, generation):
        try:
            self.rules(expected_generation=generation)
        except Exception:
            # rules() publishes the failure to the current generation's status.
            pass

    def _rules_waiting(self):
        if not self._prewarm_rules or not self.settings().get("game_root"):
            return False
        self.warm_rules()
        return self._rules is None

    def diplomacy_federation_laws(self):
        from iag.stellaris.game_knowledge import normalized_version

        with self._lock:
            rules = self._rules
            if (rules is None or rules.package.status != "ready"
                    or normalized_version(rules.package.game_version) != "4.6.2"):
                return None
            return rules.federation_law_keys

    def diplomacy_war_goals(self):
        from iag.stellaris.game_knowledge import normalized_version

        with self._lock:
            rules = self._rules
            if (rules is None or rules.package.status != "ready"
                    or normalized_version(rules.package.game_version) != "4.6.2"):
                return None
            return rules.war_goal_keys

    def diplomacy_resolution_definitions(self):
        """Use the effective rules for this session without waiting for indexing."""
        from iag.stellaris.game_knowledge import normalized_version

        with self._lock:
            rules = self._rules
            if (rules is None or rules.package.status != "ready"
                    or normalized_version(rules.package.game_version) != "4.6.2"):
                return None
            return rules.untargeted_resolution_keys

    def diplomacy_targeted_definitions(self):
        """Read explicitly typed candidates from the currently loaded rules."""
        from iag.stellaris.game_knowledge import normalized_version

        with self._lock:
            rules = self._rules
            if (rules is None or rules.package.status != "ready"
                    or normalized_version(rules.package.game_version) != "4.6.2"):
                return {}
            return rules.targeted_resolution_keys

    def rules(self, *, expected_generation=None):
        from iag.rules.load_order import ContentPathOutsideLayerError
        from iag.rules.parser import ParserUnavailableError

        # A real mod collection can take minutes to index. Serialize builds,
        # while allowing status, session gates and other empires to keep working.
        with self._rules_build_lock:
            with self._lock:
                generation = self._rules_generation
                if expected_generation is not None and expected_generation != generation:
                    raise RuntimeError("Rules configuration changed during indexing; retry the query.")
                if self._rules is not None:
                    return self._rules
                settings = self.settings()
                playset = self._session_playset_order()
            try:
                return self._build_rules(generation, settings, playset)
            except Exception as error:
                with self._lock:
                    if generation == self._rules_generation and not self._stop.is_set():
                        self._rule_index_status = {"stage": "failed", "error": str(error)}
                        if isinstance(error, ContentPathOutsideLayerError):
                            self._rule_index_status["error_code"] = "content_path_outside_layer"
                        elif isinstance(error, ParserUnavailableError):
                            self._rule_index_status["error_code"] = error.code
                raise

    def _build_rules(self, generation, settings, playset):
        from iag.rules import RuleService

        def progress(stage, processed, total, eta):
            with self._lock:
                if generation != self._rules_generation or self._stop.is_set():
                    raise RuntimeError("Rules configuration changed during indexing; retry the query.")
                self._rule_index_status = {"stage": stage, "processed_files": processed,
                                           "total_files": total, "eta_seconds": eta}

        progress("scanning", None, None, None)
        rule_config = settings.get("rules", {})
        if not settings.get("game_root"):
            raise ValueError("Configure the game installation path before indexing rules.")
        explicit_mods = "enabled_mods" in settings
        game_root = Path(settings["game_root"])
        game_version = settings.get("game_version", "unknown")
        if game_version == "unknown" and (game_root / "launcher-settings.json").is_file():
            from iag.stellaris.game_knowledge import install_identity

            game_version = install_identity(game_root)["normalized_version"] or "unknown"
        built = RuleService(
            game_root=game_root,
            enabled_mods=settings.get("enabled_mods", []),
            read_launcher_order=bool(settings.get("read_launcher_order", rule_config.get("read_launcher_order", not explicit_mods))),
            dlc_load_path=settings.get("dlc_load_path", rule_config.get("dlc_load_path")),
            order_source=str(settings.get("order_source", rule_config.get("order_source", "configured"))),
            game_version=game_version,
            user_data_dir=settings.get("mod_user_data_dir"),
            playset=playset,
            parser=settings.get("rules_parser"),
            database_path=self.data_dir / "rules.sqlite3",
            cache_directory=(rule_config.get("cache_directory", self.data_dir / "rules-cache")
                             if sys.platform == "win32" else None),
            game_executable=settings.get("game_executable") or game_root / "stellaris.exe",
            capability_registry=self.executor.broker,
            prebuilt_directory=self._prebuilt_rules,
            progress=progress,
        )
        try:
            self._ensure_rule_native_validators(built)
            if self._desktop_native and game_version == "4.6.2":
                # Both countries share the installed definitions. Populate the existing
                # rule caches once before simultaneous first observations.
                from iag.stellaris.game_knowledge import ship_component_catalog
                from iag.stellaris.state.governance_observations_t378_catalog import installed_catalog
                from iag.stellaris.state.species_mega_observations_t378_catalog import installed_catalog as species_catalog
                ship_component_catalog(game_root)
                installed_catalog(game_root)
                species_catalog(game_root)
                built.warm_construction_facts()
            package = public_value(built.package)
            with self._lock:
                if generation != self._rules_generation or self._stop.is_set():
                    raise RuntimeError("Rules configuration changed during indexing; retry the query.")
                self._rules = built
                self._rule_index_status = {"stage": package["status"], "source": built.index_source,
                                           "processed_files": package["files"], "total_files": package["files"],
                                           "eta_seconds": 0}
        except BaseException:
            built.close()
            raise
        return built

    def query_rules(self, payload, *, background=False):
        key = str(payload.get("key") or "").strip()
        query_text = str(payload.get("query") or "").strip()
        if not key and not query_text:
            raise ValueError("Rules query requires a non-empty key or query.")
        if background:
            return {"job": self.queue_job("rules_query", None, lambda: self.query_rules(payload))}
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
        result = {
            "results": [public_value(r) for r in rows],
            "package": public_value(service.package),
        }
        if key and payload.get("kind") == "events":
            result["event_choices"] = service.event_choices.event(key, self.settings().get("player_language"))
        return result

    def rules_world(self, country_id):
        from iag.rules.candidates import ParameterChoice, ScopedWorldView

        observation = self.visible(country_id)
        native = None
        if not self.read_only_planning:
            try:
                native = self.executor.native_status()
            except Exception:  # noqa: BLE001 - native rules evidence fails closed
                pass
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
            snapshot = self.observations.world(country_id)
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

    def _synchronize_military_observation(self, country_id):
        return self._synchronize_decision_observation(country_id, military=True)

    def _synchronize_decision_observation(self, country_id, *, military=False):
        from .decision_observation import dated_decision_facts
        from .military_window import paused_military_window
        from .runtime_military_observation import observe_runtime_military, read_native_fleets

        self._sync_live_reader()
        if self.observations.live_active():
            live = self.focused_world(country_id, "military")[0] if military else self.visible(country_id)
            if live["session_id"] != self.session_id or int(live["country_id"]) != country_id:
                raise SessionWriteDenied("military_runtime_actor_or_snapshot_mismatch")
            return live

        with self.native_ports.lock:
            endpoint, session, transport = paused_military_window(self, country_id, require_pause=False)
            frame = transport(endpoint, session, "status")[2]["runtime_frame"]
            saved = self.visible(country_id)
            if saved["session_id"] != self.session_id or int(saved["country_id"]) != country_id:
                raise SessionWriteDenied("military_runtime_actor_or_snapshot_mismatch")
            adapter = self.native_ports.adapters.get("fleet_operations") if military else None
            play = None
            if adapter is not None:
                try:
                    play = adapter.service(self.session_id, country_id)
                except KeyError:  # This actor has no configured Native application.
                    pass
            reader = None
            if play is not None and getattr(play.provider, "sdk", None) is not None:
                def reader(ids):
                    catalog = play.client.describe_recovered_commands(request_id="military-catalog-" + uuid.uuid4().hex)
                    serialization_sdk = None
                    if play.provider.sdk.get("platform") == "windows-x64":
                        # The provider's Windows SDK is a small command identity table.
                        # Fleet decoding uses the fingerprinted token registry from this launch.
                        selected = ((self._session_launch or {}).get("preflight", {})
                                    .get("edition_selection", {}).get("selected") or {})
                        profile = selected.get("profile_id")
                        if not profile:
                            raise ValueError("runtime_military_serialization_sdk_missing")
                        serialization_sdk = self.launch_paths().runtime_dir / profile / "sdk" / "windows_sdk.json"
                    return read_native_fleets(play.client, catalog=catalog, context=session,
                                              frame=frame, fleet_ids=ids, sdk=play.provider.sdk,
                                              serialization_sdk=serialization_sdk)
            def persist(record):
                record["observation"] = dated_decision_facts(record["observation"], saved, military=military)
                self.store.event(self.session_id, country_id,
                                 "runtime_military_observation" if military else "runtime_decision_observation", record)
            result = observe_runtime_military(saved, frame=frame, read_fleets=reader, sink=persist)
            after_frame = transport(endpoint, session, "status")[2]["runtime_frame"]
            if frame.get("paused") is True and after_frame != frame:
                raise SessionWriteDenied("military_runtime_frame_changed")
            return dated_decision_facts(result, saved, military=military)

    def _military_world(self, country_id):
        if self._desktop_native and not self.read_only_planning:
            return self._synchronize_military_observation(country_id)
        return self.visible(country_id)

    def _military_movement_port(self, country_id):
        from iag.military.model import MilitaryWorldView
        from .military_execution import native_movement_port
        from .military_window import paused_military_window

        def check_window():
            paused_military_window(self, country_id)

        return native_movement_port(self.native_ports,
            current_world=lambda country: MilitaryWorldView.from_observation(self._military_world(country)),
            current_authority=self.military_authority, check_window=check_window)

    def _tick_military(self, country_id):
        world = self._military_world(country_id)
        self.executor.broker.refresh_native_capabilities()
        self._military.capabilities = self.executor.broker.capabilities()
        self._require_current_autonomy()
        return self._military.tick(self.session_id, country_id, world=world,
            authority=self.military_authority(country_id), executor=self.executor.submit_prepared,
            movement_port=self._military_movement_port(country_id))

    def military_authority(self, country_id):
        authority = self.executor.authority(country_id, "fleet_operations")
        adapter = self.native_ports.adapters.get("fleet_operations")
        if self.read_only_planning or adapter is None:
            return authority.model_copy(update={"execution_authorized": False, "granted_action_types": ()})
        try:
            native = adapter.service(self.session_id, country_id).authority
        except KeyError:
            return authority.model_copy(update={"execution_authorized": False, "granted_action_types": ()})
        config = self.execution_config(country_id)
        try:
            self._require_current_autonomy()
            self.gate.check("game_write", actor_country_id=country_id)
        except RuntimeError:
            return authority.model_copy(update={"execution_authorized": False, "granted_action_types": ()})
        if native.actor_country_id != country_id or native.application_id != "fleet_operations":
            return authority.model_copy(update={"execution_authorized": False, "granted_action_types": ()})
        granted = tuple(action for action in config["allowed_actions"] if action in native.granted_action_types)
        return authority.model_copy(update={
            "execution_authorized": bool(config["execution_authorized"] and native.execution_authorized and granted),
            "granted_action_types": granted, "allowed_risk_classes": native.allowed_risk_classes,
            "permission_revision": config.get("permission_revision", 0)})

    def military_status(self, country_id):
        self.require_scope(self.session_id, country_id)
        if not self.empire_enabled(country_id) and not self.bridge.is_player(country_id):
            raise PermissionError("Military status is disabled for this empire.")
        world = None
        if self.observations.snapshot is not None:
            try:
                world = self._military_world(country_id)
            except SessionWriteDenied as error:
                world = self.visible(country_id)
                world["domains"]["military"]["runtime_observation"] = {
                    "status": "unavailable", "reason": str(error),
                    "saved_source": {"source": "save", "snapshot_id": world["snapshot_id"],
                                     "game_date": world["game_date"]}}
        status = self.military().status(self.session_id, country_id, world=world,
            authority=self.military_authority(country_id), movement_port=self._military_movement_port(country_id))
        reads = batch.get() or {}
        frame = (reads.get("world") if reads.get("scope") ==
                 (self.session_id, country_id, self.observations.timeline) else None)
        try:
            galaxy = self.observations.galaxy_map(country_id, snapshot=frame)
        except (ValueError, RuntimeError):
            galaxy = {"systems": [], "edges": []}
        from iag.military.fronts import war_details
        wars = (world or {}).get("domains",{}).get("military",{}).get("active_war_ids",[])
        details = war_details(frame or self.observations.world(country_id), country_id, wars) if wars else []
        return {**public_value(status), "fronts": self.fronts.status(country_id), "map": galaxy,
                "game_date": (world or {}).get("game_date"),
                "wars": wars, "war_details": details, "ship_names": self.observations.ship_names(country_id, snapshot=frame),
                "runtime_observation": (world or {}).get("domains", {}).get("military", {}).get("runtime_observation"),
                "fact_sources": (world or {}).get("domains", {}).get("military", {}).get("fact_sources")}

    def military_action(self, country_id, payload, *, plan_only=False, player_directed=True):
        self.require_live_game()
        self.require_scope(self.session_id, country_id)
        self._require_current_autonomy()
        if not self.empire_enabled(country_id) and not self.bridge.is_player(country_id):
            raise PermissionError("Military operations are disabled for this empire.")
        operation = payload.get("operation")
        if operation == "front":
            return self.fronts.change(country_id, payload, "player" if player_directed else "military")
        if self._desktop_native:
            raise ValueError("在星图的旧行动记录中导入为草案")
        service = self.military()
        arguments = {
            k: v for k, v in payload.items() if k not in {"operation", "country_id"}
        }
        if operation == "create_group":
            operation_id = arguments.pop("operation_id", None)
            world = self.visible(country_id)
            self._require_current_autonomy()
            return service.create_group(
                self.session_id,
                country_id,
                arguments,
                operation_id=operation_id,
                world=world,
            )
        if operation == "create_operation":
            arguments["player_directed"] = player_directed
            world = self._military_world(country_id)
            authority = self.military_authority(country_id)
            self._require_current_autonomy()
            return service.create(
                self.session_id,
                country_id,
                arguments,
                world,
                authority=authority,
                executor=None if plan_only else self.executor.submit_prepared,
                movement_port=self._military_movement_port(country_id),
            )
        if operation == "edit_operation":
            operation_id = arguments.pop("operation_id")
            world = self.visible(country_id)
            self._require_current_autonomy()
            return service.edit(
                self.session_id,
                country_id,
                operation_id,
                world=world,
                **arguments,
            )
        if operation in {"release_task", "release_control"}:
            operation_id = arguments.pop("operation_id", None)
            self._require_current_autonomy()
            return service.release(
                self.session_id,
                country_id,
                operation_id,
                scope="task" if operation == "release_task" else "control",
                **arguments,
            )
        raise ValueError("Unknown military operation.")

    def _diplomacy_countries(self):
        # The confirmed player remains a human participant without an AI model.
        player = self.bridge.player_country_id()
        if self._desktop_native:
            entries = [
                item for item in self.observations.countries()
                if self._diplomacy_participant(item["country_id"])
            ]
        else:
            entries = [item for item in self.empires()
                       if item["country_id"] == player or self.empire_enabled(item["country_id"])]
        return [
            {"country_id": str(country), "display_name": item["name"],
             "mxid": f"@country-{country}:ogas.local",
             "control": "human" if player in (None, country) else "llm",
             **({} if player in (None, country) else {"model_role": "diplomacy"})}
            for item in entries if (country := item["country_id"]) is not None
        ]

    @_locked
    def diplomacy(self):
        self.require_live_game()
        if self._diplomacy is None:
            from iag.diplomacy import DiplomacyAdapter
            from iag.diplomacy.contracts import SessionConfig

            config = dict(self.settings().get("diplomacy", {}))
            identities = config.get("countries", []) if not self._desktop_native else []
            if not identities:
                identities = self._diplomacy_countries()
            claimable_countries = config.get("claimable_countries", [])
            policies = dict(config.get("policies", {}) or {})
            start_date = config.get("start_date") or self.observations.game_date
            adapter = DiplomacyAdapter(
                self.data_dir / "diplomacy" / suffix(self.agent_history.scope),
                write_allowed=self._current_autonomy_allowed,
                participant_allowed=self._diplomacy_participant if self._desktop_native else None,
                game_effects=not self._desktop_native,
            )
            try:
                self.async_runtime.run(adapter.start())
                if ancestors := self.agent_history.mail_ancestors():
                    self.async_runtime.run(adapter.inherit_mail(self.session_id, ancestors))
                restored = getattr(adapter, "_service", None)
                if restored is not None and restored.start_date is not None and self._desktop_native:
                    known = {item["country_id"]: item for item in identities}
                    known.update((country, identity.model_dump(mode="json"))
                                 for country, identity in restored.identities.items())
                    identities = list(known.values())
                if restored is not None and restored.start_date is not None:
                    start_date = restored.start_date.model_dump()
                if identities and start_date and (not self._desktop_native or len(identities) >= 2):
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
            self.modules.loaded.setdefault("galaxy_meeting", {"entrypoint": adapter.module_entrypoint})
        return self._diplomacy

    def diplomacy_status(self, country_id):
        self.require_scope(self.session_id, country_id)
        if not self.empire_enabled(country_id) and not self.bridge.is_player(country_id):
            raise PermissionError("Diplomacy is disabled for this empire.")
        if self.read_only_planning:
            return {
                "available": False, "reason": str(ReadOnlyPlanningDenied()),
                "source": "save", "game_diplomacy": self.visible(country_id)["domains"].get("diplomacy", {}),
                "game_executions": [],
            }
        adapter = self.diplomacy()
        if self._desktop_native and not adapter.session_configured:
            result = {"available": False, "identities": []}
        else:
            result = self.async_runtime.run(adapter.desktop_get(country_id))
        names = {str(row["country_id"]): row for row in self.observations.countries()}
        for identity in result.get("identities", []):
            if current := names.get(str(identity["country_id"])):
                identity.update(display_name=current["name"], saved_name=current["saved_name"])
        result["game_executions"] = self.diplomacy_war.records(country_id)
        if self._desktop_native:
            result["participant_country_ids"] = [
                row["country_id"] for row in self._diplomacy_countries()
            ]
            result["game_effects_supported"] = False
        return result

    def diplomacy_action(self, country_id, payload, *, operator=False):
        self.require_live_game()
        self.require_scope(self.session_id, country_id)
        self._require_current_autonomy()
        if not self.empire_enabled(country_id) and not self.bridge.is_player(country_id):
            raise PermissionError("Diplomacy is disabled for this empire.")
        if self._desktop_native:
            if not self._diplomacy_participant(country_id):
                raise PermissionError(dialogue.PARTICIPANT_REQUIRED)
            action = payload.get("action")
            if action in {"mail_submit", "mail_send"} and (
                payload.get("msg_type") == "declaration"
                or (payload.get("mail") or {}).get("msgType") == "declaration"
            ):
                raise PermissionError(dialogue.WRITE_DENIED)
            if action in {
                "declare_war", "grant_diplomatic_dispute_cb", "make_peace", "ceasefire",
                "enact_treaty", "transfer_reparations", "cede_territory", "create_vassal",
            }:
                raise PermissionError(dialogue.WRITE_DENIED)
            for field in ("recipients", "recipient_country_ids", "signatories",
                          "counterparty_ids", "to_country_id"):
                targets = payload.get(field, [])
                if isinstance(targets, (int, str)):
                    targets = [targets]
                if any(not self._diplomacy_participant(target) for target in targets):
                    raise PermissionError(dialogue.PARTICIPANT_REQUIRED)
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
        if self._desktop_native:
            result["game_effect_status"] = "not_executed"
        return result

    def verify(self, request, receipt):
        self.require_live_game()
        if request.action_type == "diplomacy_action":
            result = self.reconcile(request)
            return {"verified": bool(result and result["verified"]),
                    "state": "verified" if result and result["verified"] else "pending",
                    "evidence": result["evidence"] if result else {}}
        if request.application_id in self.native_ports.adapters:
            return self.native_ports.verify(request, receipt)
        return self.executor.verify(request, receipt)

    def reconcile(self, request):
        self.require_live_game()
        self.require_scope(request.session_id, request.country_id)
        if request.action_type == "diplomacy_action":
            request_id = "domain-" + hashlib.sha256(
                f"{request.session_id}/{int(request.country_id)}/{request.idempotency_key}".encode()
            ).hexdigest()
            record = self.store.execution(request_id)
            if record is None:
                return None
            if (record["session_id"] != request.session_id or record["country_id"] != int(request.country_id)
                    or record["payload"] != {"action_type": request.action_type, "arguments": request.arguments}):
                raise ValueError("Political execution identity differs from the recorded request")
            result = record["result"]
            if result and record["state"] == "uncertain":
                if not self._current_autonomy_allowed():
                    return result
                mail_id = result.get("evidence", {}).get("domain_result", {}).get("mail_id")
                if mail_id:
                    delivery = self.async_runtime.run(self.diplomacy().execute(
                        str(request.country_id), {"action": "mail_retry", "mail_id": mail_id}))
                    received = self.async_runtime.run(self._diplomacy.delivery(mail_id))
                    if delivery["status"] == "sent" and received:
                        delivery["received_event_id"] = received
                        result = {**result, "accepted": True, "verified": True, "error": None,
                                  "evidence": {"domain_result": delivery, "effect_scope": "galaxy_meeting",
                                               "native_effect_verified": False}}
                        self.store.finish_execution(request_id, result, "confirmed_domain_state")
            return result
        if request.application_id in self.native_ports.adapters:
            return self.native_ports.reconcile(request)
        return None

    def _sync_meeting_participants(self):
        """Open the mailbox and update its roster without scheduling a department or a game write."""
        adapter = self.diplomacy()
        if not self._desktop_native:
            return adapter
        countries = self._diplomacy_countries()
        if adapter.session_configured:
            self.async_runtime.run(adapter.add_countries(countries))
        elif len(countries) >= 2:
            from iag.diplomacy.contracts import SessionConfig

            self.async_runtime.run(adapter.configure_session(SessionConfig(
                session_id=self.session_id, start_date=self.observations.game_date, countries=countries,
            )))
        else:
            return None
        return adapter

    def _sync_diplomacy_date(self, country_id=None):
        """Synchronize the diplomacy clock before any pending game write."""

        if not self.observations.game_date:
            return False
        try:
            self._require_current_autonomy(country_id)
            adapter = self._sync_meeting_participants()
            if adapter is None:
                return False
            self.async_runtime.run(
                adapter.update_game_date(self.observations.game_date)
            )
            self.errors.pop("diplomacy", None)
            return True
        except Exception as error:  # noqa: BLE001 - optional service cannot stop observation
            self.errors["diplomacy"] = f"{type(error).__name__}: {error}"
            return False

    def install_experimental_agreement_execution(self, native=None, *, enabled=False):
        """Trusted laboratory composition only; no HTTP/config/Edition route."""
        if not enabled:
            raise PermissionError('agreement_experiment_disabled')
        if self.read_only_planning:
            raise ReadOnlyPlanningDenied()
        if self._agreement_execution is not None:
            raise ValueError('agreement_experiment_already_installed')
        self.require_live_game()
        from .agreement_execution import AgreementExecution, FixedAgreementBackend, install_experimental_backend
        adapter = self.diplomacy()
        if native is None:
            from .fixed_agreement_native import FixedAgreementNative
            from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

            def play(country, action):
                app = PRODUCT_ACTIONS[action].application
                return self.native_ports.adapters[app].service(self.session_id, country)

            native = FixedAgreementNative(
                self.executor.native_client(), self.observations, lambda country: self._windows_native_session,
                lambda: self.observations.refresh_live(self.bridge.player_country_id(),
                                                       only=APPLICATION_DOMAINS["etc"]), play)
        backend = FixedAgreementBackend(self, native, enabled=True)
        install_experimental_backend(self.executor, backend)
        self._agreement_execution = AgreementExecution(
            self, adapter._ensure_service(), backend, enabled=True)
        return {'enabled': True, 'experimental': True, 'release_registered': False}

    def _run_diplomacy_game_actions(self, country_id, *, date_synced=False):
        if (
            not date_synced
            or self._diplomacy is None
            or (self._desktop_native and self._agreement_execution is None)
        ):
            return []
        try:
            self._require_current_autonomy()
            result = self._agreement_execution.tick(country_id) if self._agreement_execution is not None else []
            if not self._desktop_native:
                result += self.diplomacy_war.tick(country_id)
            self.errors.pop(f"diplomacy_war/{country_id}", None)
            return result
        except Exception as error:  # noqa: BLE001 - preserve accepted mail and other domains
            self.errors[f"diplomacy_war/{country_id}"] = str(error)
            return [{"status": "blocked", "verified": False, "error": str(error)}]

    def political_context(self, country_id):
        if self.read_only_planning:
            return {"status": "unavailable", "source": "galaxy_meeting",
                    "unavailable": str(ReadOnlyPlanningDenied()), "observation_complete": False}
        try:
            return self.async_runtime.run(
                self.diplomacy().political_context(country_id)
            )
        except (RuntimeError, ValueError) as error:
            return {
                "commitments": [], "relations": [], "unavailable": str(error),
                "status": "unavailable", "source": "galaxy_meeting",
                "observation_complete": False,
                "availability_scope": "optional_formal_commitments_backend_only",
                "meaning": (
                    "These empty lists are compatibility placeholders, not observed empty game relations. "
                    "This backend error does not establish whether Native Session diplomacy actions "
                    "are available or legal. Discover native capability and instance queries separately; "
                    "their current grants, parameter sources and native checks remain authoritative."
                ),
            }

    def _prepare_native_control(self, country_id=None):
        self.require_live_game()
        if not self.native_ports.adapters:
            return {}
        with self.native_ports.lock:
            self._require_current_autonomy(country_id)
            countries = [empire["country_id"] for empire in self.empires()
                         if self.empire_enabled(empire["country_id"])
                         and self.execution_config(empire["country_id"]).get("execution_authorized")
                         and self.execution_config(empire["country_id"]).get("allowed_actions")]
            # Caller-owned bindings retain actor authority; the shared gate
            # supplies the current process-wide multiplayer decision.
            result = self.native_ports.synchronize_control(self.session_id, countries)
            for empire in self.empires():
                country = empire["country_id"]
                if (self.session_id, str(country)) not in self.native_ports.controlled:
                    self.errors.pop(f"native_ai_release/{country}", None)
            return result

    def _monthly_autosave_ready(self, save_date):
        identity = self._live_campaign_identity()
        live_date = identity.get("date") if identity and identity.get("in_campaign") else None
        return bool(live_date and live_date > save_date)

    def confirm_save(self, path):
        """The native save receipt identifies the file even if another write follows immediately."""
        with self._tick_lock:
            self.save_settings({"save_directory": str(path.parent), "save_path": ""})
            settings = {**self.settings(), "save_path": str(path)}
            self.observations.update(settings, self.session_id)
            self.sync_agent_history()

    def follow_loaded_save(self, path):
        with self._tick_lock, self._lock:
            self._follow_loaded_save(path)

    def _follow_loaded_save(self, path):
        """Rebuild bindings only after a confirmed exact-file load, even within one galaxy."""
        self.gate.invalidate("save_timeline_reloaded")
        self._windows_native_session = None
        self._desktop_window = (0.0, None)
        self._campaign_runtime_cache = (0.0, None, None)
        self.save_settings({"save_directory": str(path.parent), "save_path": "",
                            "observation_epoch": self.settings().get("observation_epoch", 0) + 1})
        self.observations.follow_loaded_save(path)
        self.observe()
        if not self.read_only_planning:
            self._poll_session()

    def observe(self) -> bool:
        """Read live running-game memory when connected, or fall back to bound save."""
        previous_date = self.observations.game_date
        self._sync_live_reader()
        changed = False
        save_changed = False
        if self.observations.live_active():
            live_snap = self.observations.renew_live()
            if live_snap is not None:
                self._check_managed_roster(live_snap)
            changed = live_snap is not None and (
                live_snap.game_date != previous_date or previous_date is None
            )
            # Still observe disk save updates if present strictly for execution receipt settlement.
            settings = self.settings()
            if settings.get("save_path") or settings.get("save_directory"):
                try:
                    binding = self._campaign_binding
                    monthly_ready = self._monthly_autosave_ready if (
                        self._desktop_native and binding["state"] == campaign_binding.BOUND
                        and binding.get("source") == "runtime"
                    ) else None
                    save_changed = self.observations.update(settings, self.session_id, monthly_ready=monthly_ready)
                except (FileNotFoundError, OSError, RuntimeError, ValueError):
                    save_changed = False
        else:
            binding = self._campaign_binding
            monthly_ready = self._monthly_autosave_ready if (
                self._desktop_native and binding["state"] == campaign_binding.BOUND and binding.get("source") == "runtime"
            ) else None
            save_changed = self.observations.update(self.settings(), self.session_id, monthly_ready=monthly_ready)
            changed = save_changed
        self.sync_agent_history()
        self.errors.pop("observation", None)
        self.bridge._mark_observed(changed=changed)
        if changed:
            self.store.event(
                self.session_id,
                None,
                "observation_changed",
                {"game_date": self.observations.game_date,
                 "source": "running_game" if self.observations.live_active() else "save"},
            )
        self._check_saves_since_launch()
        if save_changed and (self._desktop_native or not self._windows_native_bindings()
                             or self._campaign_binding["state"] == campaign_binding.BOUND):
            frames = getattr(self.observations, "receipt_frames", ())
            if frames:
                for timeline, identity, signature in frames:
                    if timeline == self.observations.timeline:
                        self._settle_native_receipts((identity, signature))
            else:
                self._settle_native_receipts()
        return changed

    def _check_managed_roster(self, player):
        failures = getattr(self.observations, "failed_countries", {})
        for country, error in list(failures.items()):
            if error != "absent_from_roster":
                self.store.event(self.session_id, country, "managed_observation_failed", {"error": error})
        roster = getattr(player, "country_refs", ())
        if not self._desktop_native or player.country_id not in roster:
            return
        namespace = "managed_empires/" + self.session_id
        for key, row in self.store.items(namespace).items():
            country = int(key)
            if (not row.get("desired") or country in roster or row.get("pending_operation")
                    or row.get("world_generation") != player.world_generation
                    or not player.galaxy_uuid or row.get("galaxy_uuid") != player.galaxy_uuid):
                continue
            self.store.put(namespace, key, {**row, "state": "extinct", "desired": False,
                                            "ended_at": player.game_date, "ended_branch": self.observations.timeline})
            self.native_ports.forget_extinct(self.session_id, country)
            self.agents.retire_country(country)
            failures.pop(country, None)
            self.store.event(self.session_id, country, "managed_empire_extinct",
                             {"game_date": player.game_date, "generation": player.world_generation})
            from .managed_empires import write_reload_intents
            path = self.data_dir / "managed-native" / hashlib.sha256(self.session_id.encode()).hexdigest()
            try:
                write_reload_intents(path / "claims.txt", self.store.items(namespace))
            except OSError as error:
                self.store.event(self.session_id, country, "claim_persistence_failed", {"error": str(error)})

    def sync_agent_history(self):
        if self.agents.active_scope != self.agent_history.scope:
            self.gate.invalidate("save_timeline_reloaded")
            self.agents.change_branch()
            for job in tuple(self.jobs.values()):
                if job["kind"] in {"governance", "chat", "ai_diplomacy"} and job["state"] in {"queued", "running"}:
                    job.update(state="cancelled", error="save_timeline_reloaded")
            self._harness = None
            self.harnesses.clear()
            if self._diplomacy:
                self.async_runtime.run(self._diplomacy.close())
                self._diplomacy = None

    def _windows_fleet_observation(self, country_id):
        from iag.stellaris.state.fleet_profiles import known_system_ids

        self.require_scope(self.session_id, country_id)
        self._sync_live_reader()
        live_active = self.observations.live_active()
        if not live_active and self._campaign_binding["state"] != campaign_binding.BOUND:
            return None
        refusal = None
        if live_active:
            visible, snapshot = self.focused_world(country_id, "fleet_move")
        elif getattr(self, "_desktop_native", False) and not self.read_only_planning:
            try:
                visible = self._military_world(country_id)
            except SessionWriteDenied as error:
                # Automatic review builds dated, tentative route inputs before
                # acquiring a decision pause. This is not a current quote.
                visible = self.visible(country_id)
                refusal = {"status": "unavailable", "reason": str(error),
                           "saved_source": {"source": "save", "snapshot_id": visible["snapshot_id"],
                                            "game_date": visible["game_date"]}}
        else:
            visible = self.visible(country_id)
        if not live_active:
            snapshot = self.observations.world(country_id)
        if snapshot is None:
            return None
        profiles = visible["domains"].get("military")
        if profiles is None or visible["snapshot_id"] != snapshot.identity.sha256:
            return None
        index = snapshot.index
        known = known_system_ids(index.numeric_map("country").get(country_id) or "",
                                 owner=country_id, systems=index.numeric_map("galactic_object"))
        known.update(system["system_id"] for system in profiles["systems"])
        origins = {fleet["movement"].get("current_system_id") for fleet in profiles["fleets"]}
        # The player's map can reveal a route before a fleet visits the destination.
        # Supply only IDs and the saved edge here. The Bridge's object projection is unchanged.
        routes = [
            {"system_id": system["system_id"],
             "hyperlane_neighbors": [neighbor for neighbor in system["hyperlane_neighbors"] if neighbor in known]}
            for system in snapshot.fleet_profile(owner=country_id)["systems"]
            if system["system_id"] in origins and system["system_id"] in known
        ]
        if visible.get("source") == "runtime_military_observation":
            from .runtime_military_observation import fleet_quote_source

            result = fleet_quote_source(visible)
            edges = {row["system_id"]: row["hyperlane_neighbors"] for row in routes}
            result["profiles"]["systems"] = [
                {"system_id": system, "hyperlane_neighbors": edges.get(system, [])}
                for system in sorted(known)]
            return result
        return {"game_date": visible["game_date"], "save_sha256": visible["snapshot_id"],
                "source": visible.get("source", "save"),
                "profiles": {"fleets": profiles["fleets"], "systems": routes},
                **({"live_world": snapshot} if live_active else {}),
                **({"runtime_observation": refusal} if refusal is not None else {})}

    def _construction_queue_context(self, country_id):
        """Construction queue counts from live memory when connected, or observed save."""
        from iag.stellaris.execution.live_world_reader import LiveWorldSnapshot
        from iag.stellaris.state.construction_queues import (
            live_construction_queue_context,
            save_construction_queue_context,
        )

        self._sync_live_reader()
        if self.observations.live_active():
            reads = batch.get() or {}
            if (reads.get("scope") == (self.session_id, country_id, self.observations.timeline)
                    and "building_queues" in reads.get("domains", ())):
                snap = reads["world"]
            else:
                snap = self.observations.live_world(country_id)
            if isinstance(snap, LiveWorldSnapshot):
                return live_construction_queue_context(
                    snap.index, country_id, game_date=snap.game_date
                )
        save = self.observations.original
        if save is None:
            return None
        key = (str(save), self.observations.source_signature, country_id)
        if getattr(self, "_queue_context_key", None) != key:
            self._queue_context_key, self._queue_context = key, save_construction_queue_context(save, country_id)
        return self._queue_context

    def _windows_department_snapshot(self, country_id, *, fresh=None, station_order=False, yard=None, colony=None, market=False, government=False, leader=None, recipient=None):
        self.require_scope(self.session_id, country_id)
        self._sync_live_reader()
        live_active = self.observations.live_active()
        if fresh and live_active:  # the readback after an order: that department's domains as they are now
            from types import SimpleNamespace
            from .observation import AGENDA_ORDERS, RESEARCH_ORDERS, action_domains
            from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
            if recipient is not None:
                return SimpleNamespace(snapshot=self.observations.proposal_snapshot(country_id, recipient))
            if leader is not None:
                return SimpleNamespace(snapshot=self.observations.leader_snapshot(country_id, leader))
            if fresh == "set_situation_approach":
                return SimpleNamespace(snapshot=self.observations.situation_snapshot(country_id))
            if colony is not None:
                return SimpleNamespace(snapshot=self.observations.colony_queue_snapshot(
                    country_id, colony, army=fresh != "build_building"))
            if yard is not None:
                return SimpleNamespace(snapshot=self.observations.shipyard_snapshot(country_id, yard))
            if fresh == "select_event_option":
                return SimpleNamespace(snapshot=self.observations.event_snapshot(country_id))
            if fresh in {"market_buy_resource", "market_sell_resource", "set_monthly_trade"}:
                return SimpleNamespace(snapshot=self.observations.country_snapshot(country_id, market=True))
            if fresh in RESEARCH_ORDERS or fresh in AGENDA_ORDERS or fresh == "activate_tradition":
                return SimpleNamespace(snapshot=self.observations.country_snapshot(country_id, market=False))
            if station_order:
                return SimpleNamespace(snapshot=self.observations.station_snapshot(country_id, station_order["system_id"]))
            domains = action_domains(PRODUCT_ACTIONS[fresh].application, fresh)
            if fresh in {"move_fleet_to_coordinate", "orbit_planet", "follow_fleet"}:
                domains = frozenset({"own_fleets"})
            world = self.observations.refresh_live(country_id, only=domains)
            return SimpleNamespace(snapshot=world)
        if not live_active and self._campaign_binding["state"] != campaign_binding.BOUND:
            return None
        settings = self.settings()
        root = settings.get("game_root")
        if not root:
            return None
        rules = self._ready_rules()
        if rules is None or rules.package.status != "ready":
            return None
        presentation = (settings, self._session_playset_order())
        if live_active:
            from .observation import DepartmentView
            reads = batch.get() or {}
            if reads.get("scope") != (self.session_id, country_id, self.observations.timeline):
                reads = {}
            if leader is not None:
                snapshot = self.observations.leader_snapshot(country_id, leader)
                if snapshot is None:
                    return None
            elif market or government:
                snapshot = self.observations.country_snapshot(country_id, market=market)
                if snapshot is None:
                    return None
            elif yard is not None:
                snapshot = self.observations.shipyard_snapshot(country_id, yard)
                if snapshot is None:
                    return None
            elif station_order:
                snapshot = self.observations.station_snapshot(country_id, station_order["system_id"])
                if snapshot is None:
                    return None
            else:
                snapshot = reads.get("world") or self.observations.world(country_id)
            if ("bound", id(snapshot), country_id) in reads:
                return reads["bound", id(snapshot), country_id]
            visible = DepartmentView(snapshot, country_id, lambda: self.observations.visible_snapshot(
                country_id, Path(root), presentation=presentation, snapshot=snapshot)[0])
        else:
            visible, snapshot = self.observations.visible_snapshot(country_id, Path(root), presentation=presentation)
        bound = rules.saved_department_actions.bind(snapshot, visible, Path(root), rules.package.game_version)
        if live_active and reads.get("world") is snapshot:
            reads["bound", id(snapshot), country_id] = bound
        return bound

    def _settle_native_receipts(self, frame=None):
        """A new save is the evidence for native requests without command capture
        (Windows): settle each bound service's pending rows from it, never a final one."""
        from iag.stellaris.execution.save_reconciliation import reconcile_observed_save

        save = Path(frame[1][0]) if frame else self.observations.original
        if save is None:
            return
        if getattr(self, "_desktop_native", False):
            if self._campaign_binding["state"] != campaign_binding.BOUND:
                return
            from .receipt_history import receipt_stores
            stores = receipt_stores(self, self._desktop_receipt_stores())
        else:
            stores = ((key, service.store, service.provider.output)
                      for key, service in list(self.native_composition.cache.items())) if self.native_composition else ()
        from functools import cache
        observed = cache((lambda: self.observations.receipt_save(frame)) if frame else self.observations.receipt_save)
        for key, store, output in stores:
            try:
                options = {"observed": observed}
                if getattr(self, "_desktop_native", False):
                    from .receipt_history import eligible_receipts
                    options["eligible"] = eligible_receipts(self, int(key[1]))
                    options["expected_sha256"] = (frame[0] if frame else self.observations._save_snapshot.identity).sha256
                settled = reconcile_observed_save(store, save, output / "save-reconciliation.json", **options)
            except Exception as error:  # noqa: BLE001 - recorded per service; observation continues
                self.store.event(self.session_id, None, "native_receipt_settlement_failed",
                                 {"binding": list(key), "save": str(save), "error": str(error)[:500]})
                continue
            for response in settled:
                if response is not None and getattr(response, "evidence", None):
                    from .minister_work import proposal_witness
                    proposal_witness(self, int(key[1]), response)
                if response is not None and response.outcome.value in {"confirmed", "failed"}:
                    self.store.settle_agent_save(key[0], int(key[1]), response.request_id,
                                                 response.outcome.value == "confirmed")
                    if response.outcome.value == "confirmed" and getattr(response, "evidence", None):
                        self.agents.settle_saved_vote_or_reply(key[0], int(key[1]), response)
                    self.byoa.native_settled(response.request_id, store.path)
                    self.store.event(self.session_id, None, "native_receipt_settled_by_save",
                                     {"binding": list(key), "request_id": response.request_id,
                                      "outcome": response.outcome.value, "save": str(save)})

    def desktop_receipt_evidence(self, country, requests):
        from .receipt_history import saved_receipts

        edition = self._selected_edition()
        if not self._desktop_native or not edition:
            return {}
        if self._campaign_binding["state"] != campaign_binding.BOUND:
            return {}
        return saved_receipts(self, country, requests, self._desktop_receipt_stores())

    def _desktop_receipt_stores(self):
        from iag.stellaris.execution.capability_provider import capability_context
        from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
        from iag.stellaris.execution.native_windows import windows_sdk

        if self.native_composition is None or not self._selected_edition() or self._windows_native_session is None:
            return
        launch_process = (self._session_launch or {}).get("process") or {}
        current = self._windows_native_session
        for key, binding in self.native_composition.bindings.items():
            if key[0] != self.session_id:
                continue
            path = Path(binding.config["native_capability_session_path"])
            ledger = Path(binding.config["native_capability_ledger_path"])
            if not path.is_file() or not ledger.is_file():
                continue
            context = json.loads(path.read_text(encoding="utf-8"))
            generation = (context.get("execution_scope") or {}).get("world_generation", context.get("world_generation", 0))
            if ((context["pid"], context["start_ticks"], context["world_identity"]) != (
                    launch_process.get("pid"), launch_process.get("process_creation_time"), current["world_identity"])
                    or generation != current.get("world_generation", 0)
                    or context["country_id"] != binding.country_id):
                continue
            native_context = capability_context(context, windows_sdk(context["build_id"]))
            yield key, NativeCapabilityStore(ledger, native_context), Path(binding.config["native_capability_evidence_path"])

    def _observed_galaxy_uuid(self):
        snap = self.observations.snapshot
        if snap is not None and getattr(snap, "galaxy_uuid", None):
            return snap.galaxy_uuid
        original = self.observations.original
        if original is not None and original.is_file():
            return campaign_binding.read_save_galaxy_uuid(original)
        save_path = self.settings().get("save_path")
        if save_path:
            candidate = Path(save_path).expanduser()
            if candidate.is_file():
                return campaign_binding.read_save_galaxy_uuid(candidate)
        return None

    def _saves_since_launch(self, bound):
        launch = self._session_launch
        if launch and bound is not None and bound.parent.is_dir():
            return campaign_binding.saves_written_since(bound.parent, launch["loader_started_unix"])
        return []

    def _refresh_campaign_binding(self, *, saves=None, refresh_runtime=True, prepared=None):
        if prepared is not None:
            binding, runtime = prepared
            self._campaign_runtime_cache = runtime or (0.0, None, None)
            self._update_campaign_binding(binding)
            return binding
        launch = self._session_launch
        bound = campaign_binding.bound_campaign_dir(self.settings())
        if saves is None:
            saves = self._saves_since_launch(bound)
        runtime_identity = self._live_campaign_identity(refresh=refresh_runtime) if launch else None
        binding = campaign_binding.binding_state(
            bound,
            saves,
            game_started=bool(launch),
            runtime_identity=runtime_identity,
            observed_galaxy_uuid=self._observed_galaxy_uuid(),
        )
        self._update_campaign_binding(binding)
        return binding

    def _check_saves_since_launch(self):
        """Saves the OGAS-launched game wrote, in every campaign directory under the save root:
        the first one is the mod-set evidence; campaign identity queries the runtime first and
        falls back to saves only when the runtime is unavailable or returns ``unknown``."""
        bound = campaign_binding.bound_campaign_dir(self.settings())
        saves = self._saves_since_launch(bound)
        self._check_mod_consistency(saves)
        self._refresh_campaign_binding(saves=saves, refresh_runtime=True)

    def _update_campaign_binding(self, binding):
        self._campaign_binding = binding
        # Affirmative execution gate (T-070): ONLY state == "bound" releases the hold.
        self.gate.hold(campaign_binding.denial_reason(binding))
        mismatch = binding["state"] == campaign_binding.MISMATCH
        pending = self._pending_campaign_mismatch
        if mismatch:
            self._pending_campaign_mismatch = binding

        def _mismatch_key(item):
            actual = item.get("actual") or {}
            return (
                item.get("source"),
                item.get("reason"),
                actual.get("campaign"),
                actual.get("galaxy_uuid"),
                actual.get("save_path"),
            )

        if mismatch and (pending is None or _mismatch_key(pending) != _mismatch_key(binding)):
            self.store.event(
                self.session_id,
                None,
                "campaign_mismatch",
                {
                    "source": binding.get("source"),
                    "reason": binding.get("reason"),
                    "bound": binding["bound"],
                    "actual": binding["actual"],
                },
            )
        elif binding["state"] == campaign_binding.BOUND and self._pending_campaign_mismatch:
            mismatch_evidence = self._pending_campaign_mismatch
            self._pending_campaign_mismatch = None
            self.store.event(
                self.session_id,
                None,
                "campaign_binding_restored",
                {
                    "source": binding.get("source"),
                    "previous_bound": mismatch_evidence["bound"],
                    "bound": binding["bound"],
                    "actual": binding["actual"],
                },
            )
        elif binding.get("reason") == "no_game_launched_by_ogas":
            self._pending_campaign_mismatch = None

    def observe_at_startup(self) -> dict:
        """Observe before the backend announces readiness, so a persisted identity is
        verifiable on the first GET identity instead of racing the scheduler's first tick."""
        with self._tick_lock:
            try:
                return {"state": "observed", "changed": self.observe(), "game_date": self.observations.game_date}
            except (OSError, ValueError, RuntimeError) as error:
                self.errors["observation"] = str(error)
                self.gate.invalidate("observation_unavailable")
                return {"state": "observation_unavailable", "error": str(error)}

    def tick(self, *, run_models=True):
        if not self._tick_lock.acquire(blocking=False):
            return {"state": "tick_running"}
        try:
            self.automatic_turn.release_submission()
            from iag.core.tool_timing import measure
            with measure(uuid.uuid4().hex, "observe") as sample:
                changed = self.observe()
            if sample.get("observations"):
                self.last_poll = (self.session_id, self.observations.timeline, sample)
            if sample.get("observations") and sample["elapsed_ms"] >= 1000:
                self.store.event(self.session_id, None, "observation_timing", sample)
            if run_models and not self.read_only_planning:
                self.agents.wake_due()
            if self.read_only_planning:
                return {"state": "read_only_planning", "changed": changed,
                        "game_date": self.observations.game_date, "jobs": []}
            policy = self._poll_session()
            if self._rules_waiting():
                return {"state": "rules_pending", "reason": self._rule_index_status["stage"],
                        "changed": changed, "jobs": []}
            actor = None
            if self._desktop_native and not self.empire_enabled(self.bridge.player_country_id()):
                actor = next((c for c in desktop_managed.selected(self) if desktop_managed.participant(self, c)), None)
            if not self._current_autonomy_allowed(actor):
                return {"state": "autonomy_blocked",
                        "reason": self._autonomy_denial(actor) if self._desktop_native else policy.reason,
                        "changed": changed, "jobs": []}
            self._prepare_native_control(actor)
            diplomacy_date_synced = self._sync_diplomacy_date(actor)
            jobs = []
            for empire in self.empires():
                country = empire["country_id"]
                if not self.empire_enabled(country) or country in getattr(self.observations, "failed_countries", {}):
                    continue
                if self.byoa.participants.owns_empire(self.session_id, country):
                    continue
                if self._current_autonomy_allowed(country) and self.execution_config(country)["execution_authorized"]:
                    self.fronts.tick(country)
                if self._desktop_native and not self.bridge.is_player(country):
                    if (run_models and diplomacy_date_synced and self._diplomacy_dialogue_selected(country)
                            and self._current_autonomy_allowed(self._dialogue_actor(country))
                            and not any(job["kind"] == "ai_diplomacy" and job["session_id"] == self.session_id
                                        and job["country_id"] == country and job["state"] in {"queued", "running"}
                                        for job in list(self.jobs.values()))):
                        pending = self.async_runtime.run(self._diplomacy.model_invocations(country))
                        if pending:
                            session = self.session_id
                            self.queue_job("ai_diplomacy", country,
                                           lambda c=country, s=session, triggers=pending:
                                           self._run_ai_diplomacy(s, c, triggers))
                    continue
                if not self._current_autonomy_allowed(country):
                    continue
                if self._desktop_native and not self.execution_config(country)["execution_authorized"]:
                    continue
                self._run_diplomacy_game_actions(
                    country, date_synced=diplomacy_date_synced
                )
                if self._military and not self._desktop_native:
                    try:
                        self._tick_military(country)
                    except (ValueError, RuntimeError) as error:
                        self.errors[f"military/{country}"] = str(error)
            return {
                "changed": changed,
                "game_date": self.observations.game_date,
                "jobs": jobs,
            }
        except SessionWriteDenied as error:
            return {"state": "autonomy_blocked", "reason": str(error), "jobs": []}
        except (OSError, ValueError, RuntimeError) as error:
            self.errors["observation"] = str(error)
            self.gate.invalidate("observation_unavailable")
            return {"state": "observation_unavailable", "error": str(error)}
        finally:
            self._tick_lock.release()

    @staticmethod
    def _automatic_task(batch, item):
        return item["action"]["arguments"].get("automatic_batch") == batch.id

    def prepare_shutdown(self):
        self._stop.set()
        test_instance = (self._session_launch or {}).get("test_instance")
        if test_instance or (self._desktop_native and self._session_launch):
            countries = [int(key) for key, row in self.store.items("managed_empires/" + self.session_id).items()
                         if row.get("desired") and row.get("state") == "active" and not row.get("pending_operation")
                         and (test_instance or row.get("desktop_selected"))]
            if countries:
                try:
                    controller = self._managed_controller()
                    active = controller.active_countries()
                    for country in countries:
                        if country in active:
                            controller.change(country, "pause", galaxy_uuid=self._observed_galaxy_uuid())
                except (PermissionError, ValueError, RuntimeError, OSError) as error:
                    self.errors["managed_shutdown"] = str(error)
        return {"automatic_pause_cleanup_finished": self.automatic_turn.shutdown(55)}

    def scheduler_state(self):
        if self._thread is None:
            return "manual"
        return "running" if self._thread.is_alive() else "inactive"

    def status(self):
        session = public_value(self.gate.status())
        if self.read_only_planning:
            session.update(reason=str(ReadOnlyPlanningDenied()))
        player = self.bridge.player_country_id()
        session.update(
            desktop_execution=self.desktop_execution(player) if self._desktop_native and player is not None else None,
            read_only_planning=self.read_only_planning,
            planning_mode=self.planning_mode(),
            mod_consistency=(self._session_launch or {}).get("mod_consistency"),
            campaign_binding=self._campaign_binding,
            autonomy_revocation_reason=self._autonomy_revocation_reason(),
            multiplayer_guard=self._live_multiplayer_guard(refresh=False),
            session_id=self.session_id,
            game_date=self.observations.game_date,
            save_name=self.observations.original.name if self.observations.original else None,
            save_path=str(self.observations.original) if self.observations.original else None,
            snapshot_id=self.observations.snapshot.identity.sha256
            if self.observations.snapshot
            else None,
        )
        countries = self.observations.countries()
        names = {c["country_id"]: c for c in countries}
        return {
            "version": PLATFORM_VERSION,
            "rules_index": dict(self._rule_index_status),
            "session": session,
            "empires": [
                {**empire, "name": names[empire["country_id"]]["name"]}
                if empire["country_id"] in names else empire
                for empire in self.empires()
            ],
            "available_countries": countries,
            "empire_selection": self.empire_selection(),
            "jobs": [
                job
                for job in list(self.jobs.values())
                if job.get("session_id") == self.session_id and job["kind"] != "ai_diplomacy"
            ][-100:],
            "errors": {**self.errors, **({"game_names": self.observations.name_error} if self.observations.name_error else {})},
            "services": {
                "backend": "running",
                "scheduler": self.scheduler_state(),
                "diplomacy": "running" if self._diplomacy else "inactive",
            },
            "modules": self.modules.status()["modules"],
        }

    def start(self):
        # Each native slice wakes an I/O worker. Long parsing bursts otherwise
        # cost it a full interpreter quantum per pipe transfer per busy office.
        if self._desktop_native and sys.platform == "win32":
            self._previous_quantum = sys.getswitchinterval()
            sys.setswitchinterval(min(self._previous_quantum, 0.001))
        self.warm_rules()

        def loop():
            while not self._stop.is_set():
                self.tick()
                interval = max(1, min(float(self.settings().get("poll_seconds", 3)), 60))
                self._stop.wait(interval)

        def heartbeat():
            # The scheduler tick also reads saves and runs departments, so one slow tick
            # used to outlast the five-second life of the session evidence. Refresh the
            # evidence on its own clock while an OGAS-launched game is running.
            while not self._stop.wait(SESSION_HEARTBEAT_SECONDS):
                launch = self._session_launch
                if (self.read_only_planning or not self._desktop_native
                        or not isinstance(launch, dict) or launch.get("status") != "launched"):
                    continue
                try:
                    self._poll_session()
                except Exception:  # noqa: BLE001 - the gate already recorded what it could not confirm
                    pass

        def collect_saves():
            while not self._stop.wait(1):
                if self.observations.live_active():
                    try:
                        self.observations.capture_writes(self.settings(), self.session_id)
                    except (OSError, RuntimeError) as error:
                        self.errors["save_capture"] = str(error)
                    else:
                        self.errors.pop("save_capture", None)

        if self._desktop_native and not self.read_only_planning:
            self._save_collector = threading.Thread(target=collect_saves, name="ogas-saves", daemon=True)
            self._save_collector.start()
        self._thread = threading.Thread(target=loop, name="ogas-game-date", daemon=True)
        self._thread.start()
        self._heartbeat = threading.Thread(target=heartbeat, name="ogas-session-heartbeat", daemon=True)
        self._heartbeat.start()

    def close(self):
        self.prepare_shutdown()
        if self._thread:
            self._thread.join()
        if getattr(self, "_heartbeat", None):
            self._heartbeat.join()
        if getattr(self, "_save_collector", None):
            self._save_collector.join()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.agents.close()
        if hasattr(self, "_previous_quantum"):
            sys.setswitchinterval(self._previous_quantum)
        self.native_ports.close()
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
        if self.native_composition:
            self.native_composition.close()
        self.store.close()
