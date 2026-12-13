"""Windows product path for NativePlay: runtime-backed session, world and operator.

Linux reads the game process through /proc (ReadOnlyWorld, ProcessObservation)
and captures Posts with its LD_PRELOAD probe. On Windows the OGAS runtime answers
the same questions in-process over its pipe, and there is no command capture, so
receipts settle from saves (save_reconciliation).
"""
from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import json
import re
import secrets
import uuid
from pathlib import Path

WINDOWS_PLATFORM = "windows-x64"
# Recovered commands the Windows native domain registers (class -> SDK name).
WINDOWS_COMMANDS = (
    {"class": "CResearchTechnologyCommand", "name": "research_technology_command"},
    {"class": "CCancelResearchTechnologyCommand", "name": "cancel_research_technology_command"},
    {"class": "CAddBuildableToQueueCommand", "name": "add_buildable_to_queue_command"},

)


def is_windows_session(context) -> bool:
    return isinstance(context, dict) and context.get("platform") == WINDOWS_PLATFORM


def windows_constraint_actions():
    """Table-backed actions using Windows' exact generated-field transport.

    ``native_domain`` is a product route, not an instruction to use the legacy
    research enumerator. Its saved binding hooks use the same constraint lane
    as department actions; the session, current predicate and Broker still
    authorize every submission.
    """
    from .product_actions import PRODUCT_ACTIONS
    return {action: entry for action, entry in PRODUCT_ACTIONS.items()
            if entry.route in {"windows_department", "native_domain"}}


def windows_sdk(build_id: str) -> dict:
    """Python-side command identities; the recovered SDK itself lives in the runtime."""
    from .product_actions import PRODUCT_ACTIONS, QUEUED_GALACTIC_COMMAND_CLASSES, QUEUED_GALACTIC_STANCE
    commands = {c["name"]: c for c in WINDOWS_COMMANDS}
    for entry in PRODUCT_ACTIONS.values():
        if entry.route not in {"windows_department", "windows_managed_pending", "native_domain"}:
            continue
        if build_id in entry.builds:
            if entry.action_type == QUEUED_GALACTIC_STANCE:
                for name, cls in QUEUED_GALACTIC_COMMAND_CLASSES.items():
                    commands.setdefault(name, {"class": cls, "name": name})
            else:
                for name in entry.native_commands or (entry.command,):
                    commands.setdefault(name, {"class": entry.native_class if name == entry.command else "",
                                               "name": name})
    event = PRODUCT_ACTIONS["select_event_option"]
    if build_id in event.builds:
        commands["select_event_option"] = {"class": event.native_class, "name": "select_event_option"}
    return {"build_id": build_id, "platform": WINDOWS_PLATFORM,
            "commands": [{**c, "token_name": c["name"]} for c in commands.values()]}


def bind_session(client, *, country_id: int, start_ticks: str, game_root: str | Path, path: str | Path,
                 expected_pid: int | None = None, expected_build_id: str | None = None) -> dict:
    """Bind the runtime research session for the local country and write the session file.

    Read-only except for the session grant itself: no pause, validation or Post.
    """
    catalog = client.describe_recovered_commands(request_id="win-session-" + uuid.uuid4().hex)
    identity = client.session_identity(request_id="win-identity-" + uuid.uuid4().hex)
    if (identity["country_id"] != country_id or identity["process_id"] != catalog.process_id
            or expected_pid is not None and catalog.process_id != expected_pid):
        raise ValueError("Runtime session belongs to another country or process")
    if expected_build_id is not None and catalog.build_id != expected_build_id:
        raise ValueError("Runtime build differs from the selected Edition")
    token = secrets.token_hex(32)
    bound = client.research_session(request_id="win-bind-" + uuid.uuid4().hex, operation="bind",
                                    country_id=country_id, world_identity=identity["world_identity"],
                                    instance_id=catalog.instance_id, game_date=identity["game_date"], token=token)
    if bound.outcome.value != "confirmed":
        raise ValueError("Runtime research session bind rejected: " + bound.detail)
    context = {"platform": WINDOWS_PLATFORM, "build_id": catalog.build_id, "pid": catalog.process_id,
               "start_ticks": str(start_ticks), "world_identity": identity["world_identity"],
               "instance_id": catalog.instance_id, "country_id": country_id, "token": token,
               "sdk_fingerprint": catalog.sdk_fingerprint, "game_date": identity["game_date"],
               "world_generation": identity.get("world_generation", 0),
               "game_root": str(game_root)}
    Path(path).write_text(json.dumps(context, indent=1), encoding="utf-8")
    return context


class ResearchStatusRejected(RuntimeError):
    def __init__(self, outcome, detail):
        super().__init__("No current single-player research status: " + detail)
        self.outcome = outcome
        self.detail = detail


def bind_managed_session(client, controller, *, country_id, path, read_only=False):
    """Bind a fresh actor token only after the controller's claim is acknowledged."""
    from .execution_scope import qualify_managed_capabilities
    capabilities = qualify_managed_capabilities(client.describe_managed_empire_control(),
        build_id=controller["build_id"], sdk_fingerprint=controller["sdk_fingerprint"])
    identity = client.session_identity(request_id="managed-bind-frame-" + uuid.uuid4().hex)
    if (identity["process_id"], identity["world_identity"], identity["country_id"]) != (
            controller["pid"], controller["world_identity"], controller["country_id"]):
        raise ValueError("Managed claim controller identity changed")
    fresh = {**controller, "game_date": identity["game_date"]}
    status = client.managed_empire_control(context=fresh, country_id=country_id, operation="status")
    claimed = [row for row in status.get("claimed", ()) if row.get("country_id") == country_id]
    allowed_states = {"active", "decision_paused"} if read_only else {"active"}
    if (len(claimed) != 1 or claimed[0].get("state") not in allowed_states
            or claimed[0].get("generation") != capabilities["world_generation"]):
        raise ValueError("Managed Country has no active acknowledged claim")
    token = secrets.token_hex(32)
    response = client.research_session(request_id="managed-bind-" + uuid.uuid4().hex,
        country_id=country_id, world_identity=identity["world_identity"],
        instance_id=controller["instance_id"], game_date=identity["game_date"], token=token, operation="bind")
    if response.outcome.value != "confirmed":
        raise ValueError("Managed session bind rejected: " + response.detail)
    context = {**fresh, "country_id": country_id, "token": token,
        "controller_country_id": controller["country_id"],
        "execution_scope": {"schema_version": "ogas.execution_scope.v1", "kind": "managed_empire",
            "world_generation": capabilities["world_generation"], "claim_sequence": claimed[0]["claim_sequence"]}}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(context, indent=1), encoding="utf-8")
    return context


def current_session_status(client, context: dict, *, identity: dict | None = None, on_status_request=None) -> dict:
    if identity is None:
        identity = client.session_identity(request_id="win-identity-" + uuid.uuid4().hex)
    if (identity["world_identity"], identity["process_id"], identity["country_id"]) != (
            context["world_identity"], context["pid"], context.get("controller_country_id", context["country_id"])):
        raise RuntimeError("Runtime world, process or local country changed")
    if on_status_request is not None:
        on_status_request()
    response = client.research_session(request_id="win-status-" + uuid.uuid4().hex, operation="status",
                                       game_date=identity["game_date"],
                                       **{key: context[key] for key in ("country_id", "world_identity", "instance_id", "token")})
    if response.outcome.value != "confirmed":
        raise ResearchStatusRejected(response.outcome.value, response.detail)
    status = json.loads(response.target_echo)
    if status["country_id"] != context["country_id"] or any(status[key] != identity[key] for key in ("world_identity", "game_date")) or (
            status["instance_id"] != context["instance_id"]):
        raise RuntimeError("Runtime status belongs to another decision window")
    from .execution_scope import is_managed_session, qualify_managed_capabilities
    if is_managed_session(context):
        capabilities = qualify_managed_capabilities(client.describe_managed_empire_control(),
            build_id=context["build_id"], sdk_fingerprint=context["sdk_fingerprint"])
        scope = context["execution_scope"]
        if (scope["world_generation"] != capabilities["world_generation"]
                or status.get("claim_sequence") != scope["claim_sequence"]):
            raise RuntimeError("Managed execution scope generation changed")
    return status


class RuntimeWorld:
    """The read-only world queries the Windows product path uses."""

    def __init__(self, client, context: dict):
        self.client, self.context = client, dict(context)
        self.game_root = Path(context["game_root"])

    def refresh(self):
        return None

    def invalidate_observations(self):
        return None

    def close(self):
        return None

    def construction_positions(self, country):
        return self.client.construction_positions(request_id="win-pos-" + uuid.uuid4().hex, country_id=country)

    def technology_area(self, technology: str) -> str | None:
        """Research area of a technology from the game's own definitions (read-only, cached)."""
        if not hasattr(self, "_areas"):
            areas = {}
            for path in sorted((self.game_root / "common" / "technology").glob("*.txt")):
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                starts = list(re.finditer(r"(?m)^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{", text))
                for i, match in enumerate(starts):
                    block = text[match.end():starts[i + 1].start() if i + 1 < len(starts) else len(text)]
                    area = re.search(r"(?m)^\s*area\s*=\s*(physics|society|engineering)\b", block)
                    if area:
                        areas[match.group(1)] = area.group(1)
            self._areas = areas
        return self._areas.get(technology)

    def definitions(self, kind):
        """Strategic resource keys from the game's own definition files (read-only)."""
        if kind != "CStrategicResource":
            raise ValueError(f"Windows world has no native definition table for {kind}")
        keys = []
        for path in sorted((self.game_root / "common" / "strategic_resources").glob("*.txt")):
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            keys.extend(re.findall(r"(?m)^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{", text))
        if not keys:
            raise ValueError("No strategic resource definitions under the game root")
        return tuple(dict.fromkeys(keys))


class _NoCapture:
    correlation: dict = {}
    sources = ("windows_capture_unavailable",)

    def finish(self, *_args, **_kwargs):
        return [], False


class WindowsPlayOperator:
    """Session window over the runtime research session.

    There is no Windows pause command binding: a window is usable only while the
    game is already paused (the user's pause or the test-instance controller),
    and that pause is never claimed or released.
    """

    platform = WINDOWS_PLATFORM

    def __init__(self, client, context: dict, sdk: dict, output: Path):
        output.mkdir(parents=True, exist_ok=False)
        self.client, self.context, self.sdk, self.output = client, dict(context), sdk, output
        self.catalog = client.describe_recovered_commands(request_id="win-op-" + uuid.uuid4().hex)
        if (self.catalog.process_id != context["pid"] or self.catalog.instance_id != context["instance_id"]
                or self.catalog.sdk_fingerprint != context["sdk_fingerprint"]
                or self.catalog.build_id != context["build_id"]):
            raise RuntimeError("Runtime identity changed")

    def status(self) -> dict:
        state = current_session_status(self.client, self.context)
        self.context["game_date"] = state["game_date"]
        return state

    def owns_frozen_fixture(self, state) -> bool:
        return bool(state.get("paused") is True and state.get("authorized") is True and player_session(state)
                    and state.get("world_identity") == self.context["world_identity"]
                    and state.get("instance_id") == self.context["instance_id"])

    def pause(self) -> bool:
        return self.owns_frozen_fixture(self.status())

    def resume(self) -> bool:
        return False

    def capture_window(self, _world_identity):
        return _NoCapture()

    def close(self):
        return None
