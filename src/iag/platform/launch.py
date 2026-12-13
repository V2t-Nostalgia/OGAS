"""Launch orchestration: preflight -> materialize playset -> loader (contract v1) -> outcome.

The orchestrator never attaches to a running game.  Every preflight or launch
failure yields a reason code; Platform turns a degrading code into read-only
planning mode.  The only external effects are the playset materialization
(``dlc_load.json`` plus OGAS descriptors) and running the loader.
"""

from __future__ import annotations

import hashlib
import json
import ntpath
import re
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from iag.stellaris.mods.materialize import MaterializationError

from .launch_host import LaunchHost
from .native_editions import LOADER_EXE, PE_MANIFEST, RUNTIME_DLL, select_edition

NORMAL_PIPE_SCHEME = "ogas.normal_pipe_path.v1"
NORMAL_PIPE_PREFIX = r"\\.\pipe\iag-stellaris-native-"
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def normal_pipe_for_executable(executable: str | Path) -> str:
    """Match the Windows loader's lexical path without following game-view junctions."""
    path = str(executable).replace("/", "\\")
    if path[:8].lower() == "\\\\?\\unc\\":
        path = "\\\\" + path[8:]
    elif path.startswith("\\\\?\\"):
        path = path[4:]
    canonical = ntpath.normpath(ntpath.abspath(path)).replace("\\", "/").translate(_ASCII_LOWER)
    return NORMAL_PIPE_PREFIX + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def uses_installation_pipe(pipe: str | None) -> bool:
    return bool(isinstance(pipe, str) and pipe.startswith(NORMAL_PIPE_PREFIX)
                and re.fullmatch("[0-9a-f]{64}", pipe[len(NORMAL_PIPE_PREFIX):]))


LOADER_TIMEOUT_SECONDS = 180.0
RESULT_SCHEMA = "ogas.game_launch_result.v1"

GAME_PROCESS_NAMES = frozenset({"stellaris.exe", "stellaris"})
STEAM_PROCESS_NAMES = frozenset({"steam.exe", "steam"})

# Reason codes that put the session into read-only planning mode.
REASONS = {
    "operator_requested": "The backend was started with --read-only-planning.",
    "game_already_running": "Stellaris was already running; OGAS never attaches to a running game.",
    "steam_not_running": "The Steam client is not running; direct start needs it.",
    "runtime_missing": "The OGAS native runtime package (DLL, loader or PE manifest) is missing or invalid.",
    "unsupported_game_version": "No installed OGAS adapter package matches this stellaris.exe build.",
    "early_load_failed": "The launch OGAS just started could not load the native runtime; OGAS ended that process before a game window appeared.",
    "guard_not_installed": "The multiplayer guard was not installed in the launched game.",
    "multiplayer_latched": "The multiplayer guard is latched for this game process.",
    "launch_failed": "Windows could not create the game process.",
    "loader_failed": "The loader failed or returned an unusable result; the game state is uncertain.",
    "runtime_unreachable": "The game started with the runtime, but OGAS could not connect to it.",
    "ogas_job_blocks_launch": "OGAS runs inside a Windows job that would close the game together with OGAS and "
                              "does not let the game leave it.",
    "loader_not_started": "The OGAS loader could not be started; no game process was created.",
    "mod_set_mismatch": "The mods the game loaded differ from the selected playset; rules knowledge would not match the game.",
}
PLAIN_ALLOWED = frozenset({"unsupported_game_version"})
# Codes that did not change the game: the launch request was refused before any process was created.
BLOCKING_CODES = frozenset({"playset_required", "playset_unresolved", "user_dir_missing", "dlc_load_invalid",
                            "materialization_verification_failed", "game_not_found", "launch_configuration_invalid"})


def lifetime_plan(host) -> dict:
    """Whether the game can outlive OGAS from this process, and how to start the loader.

    Outside a job, or in a job that does not kill on close, the game survives OGAS as is.
    A kill-on-close job must allow breakaway (Electron/libuv set ``BREAKAWAY_OK``).
    A kill-on-close job without breakaway would end the game with OGAS: refuse.  The desktop
    main process cannot help then, because it sits in the same outer job.
    """
    job = host.job_limits()
    if not job:
        return {"ok": True, "breakaway": False, "job": None}
    if not job.get("queried"):
        return {"ok": True, "breakaway": True, "job": job}  # CreateProcess decides; failure is loader_not_started
    if job["breakaway_ok"] or job["silent_breakaway_ok"]:
        return {"ok": True, "breakaway": job["breakaway_ok"], "job": job}
    return {"ok": not job["kill_on_job_close"], "breakaway": False, "job": job}


class LaunchInProgress(RuntimeError):
    pass


class EmpireDesignConflict(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class LaunchPaths:
    game_exe: Path
    runtime_dir: Path


def _matching(processes: list[dict], names: frozenset[str]) -> list[dict]:
    return [p for p in processes if str(p.get("name") or "").lower() in names
            or Path(str(p.get("exe") or "")).name.lower() in names]


def configured_games(processes: list[dict], game_exe: Path) -> list[dict]:
    """Scope setup, launch and load decisions to this installation, including junctions."""
    configured = game_exe.resolve()
    return [p for p in _matching(processes, GAME_PROCESS_NAMES)
            if p.get("exe") and Path(p["exe"]).resolve() == configured]


class LaunchOrchestrator:
    def __init__(self, host: LaunchHost, playsets, work_dir: Path):
        self.host = host
        self.playsets = playsets
        self.work_dir = Path(work_dir)
        self._lock = threading.Lock()

    def empire_designs(self, store, catalog, payload=None, *, game_exe):
        # Serialize the file operation with OGAS launches. No game session is required.
        with self._lock:
            running = bool(configured_games(self.host.processes(), game_exe))
            if payload is not None:
                if running:
                    raise EmpireDesignConflict("game_already_running")
                if set(payload) == {"restore"} and payload["restore"] is True:
                    store.restore()
                elif set(payload) == {"key", "spawn_enabled"}:
                    if not store.path.is_file():
                        raise EmpireDesignConflict("designs_missing")
                    store.set_spawn(payload["key"], payload["spawn_enabled"])
                else:
                    raise ValueError("Specify key and spawn_enabled, or restore=true.")
            exists = store.path.is_file()
            return {"file_exists": exists, "game_running": running,
                    "backup_available": store.backup.is_file(),
                    "designs": store.list_designs(catalog) if exists else []}

    # -- preflight ----------------------------------------------------------
    def preflight(self, paths: LaunchPaths) -> dict[str, Any]:
        return self._preflight(paths)[0]

    def _preflight(self, paths: LaunchPaths):
        checks: list[dict] = []
        reason = None

        def check(check_id: str, ok: bool, detail: Any = None, code: str | None = None):
            nonlocal reason
            checks.append({"id": check_id, "ok": ok, "detail": detail})
            if not ok and reason is None and code is not None:
                reason = code

        processes = self.host.processes()
        games = configured_games(processes, paths.game_exe)
        check("game_not_running", not games, [{"pid": p["pid"]} for p in games], "game_already_running")
        check("steam_running", bool(_matching(processes, STEAM_PROCESS_NAMES)), None, "steam_not_running")
        if not paths.game_exe.is_file():
            check("game_found", False, str(paths.game_exe), "game_not_found")
            return ({"ok": False, "reason_code": reason, "checks": checks, "plain_launch_available": False},
                    None, None)
        check("game_found", True, str(paths.game_exe))
        package, plain_loader, selection = select_edition(paths.game_exe, paths.runtime_dir)
        available = selection["status"] != "packages_unavailable"
        check("runtime_present", available, str(paths.runtime_dir) if available else selection["invalid"], "runtime_missing")
        if available:
            check("game_version_supported", package is not None,
                  {"profile_id": package.profile_id if package else None,
                   "game_size": selection["game_size"], "game_sha256": selection["game_sha256"]},
                  "unsupported_game_version")
        lifetime = lifetime_plan(self.host)
        check("game_outlives_ogas", lifetime["ok"], lifetime["job"], "ogas_job_blocks_launch")
        return ({"ok": reason is None, "reason_code": reason, "checks": checks, "edition_selection": selection,
                 "plain_launch_available": reason in PLAIN_ALLOWED and plain_loader is not None and lifetime["ok"]},
                package, plain_loader)

    # -- launch -------------------------------------------------------------
    def launch(self, paths: LaunchPaths, *, playset_id: str | None, plain: bool = False,
               game_args: tuple[str, ...] = (), claims_file: str | None = None, single=None) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            raise LaunchInProgress("A launch is already in progress.")
        try:
            return self._launch(paths, playset_id=playset_id, plain=plain, game_args=game_args, claims_file=claims_file, single=single)
        finally:
            self._lock.release()

    def _outcome(self, launch_id: str, status: str, reason_code: str | None, **extra) -> dict[str, Any]:
        return {"schema": "ogas.launch_outcome.v1", "launch_id": launch_id, "status": status,
                "reason_code": reason_code, "reason": REASONS.get(reason_code) if reason_code else None,
                "finished_at": _now(), **extra}

    def _launch(self, paths, *, playset_id, plain, game_args, claims_file=None, single=None):
        launch_id = uuid.uuid4().hex
        started = {"requested_at": _now(), "plain": plain, "playset_id": playset_id}
        preflight, package, plain_loader = self._preflight(paths)
        reason = preflight["reason_code"]
        if reason in BLOCKING_CODES:
            return self._outcome(launch_id, "blocked", reason, preflight=preflight, **started)
        if plain:
            if reason not in PLAIN_ALLOWED or not preflight["plain_launch_available"]:
                raise ValueError("Launching without the OGAS runtime is only offered when this game version is "
                                 "not supported.")
        elif reason is not None:
            selection = preflight.get("edition_selection")
            detail = None
            if reason in {"runtime_missing", "unsupported_game_version"} and selection:
                versions = ", ".join(row["profile_id"] for row in selection["installed"]) or "none"
                detail = (f"Game: {selection['game_size']} bytes, SHA-256 {selection['game_sha256']}. "
                          f"Installed adapters: {versions}.")
            return self._outcome(launch_id, "not_launched", reason, preflight=preflight, detail=detail,
                                 plain_launch_available=preflight["plain_launch_available"], **started)
        if playset_id is None:
            return self._outcome(launch_id, "blocked", "playset_required", preflight=preflight,
                                 detail="Choose a playset; an empty playset starts the game without mods.", **started)
        try:
            record = self.playsets.materialize(playset_id)
        except MaterializationError as error:
            return self._outcome(launch_id, "blocked", error.code, preflight=preflight, detail=str(error),
                                 problems=error.problems, **started)
        mismatches = self.playsets.verify(record)
        if mismatches:
            return self._outcome(launch_id, "blocked", "materialization_verification_failed", preflight=preflight,
                                 materialization=record, mismatches=mismatches, **started)
        if single is not None:
            from .single_player import launch_args
            if plain or game_args or configured_games(self.host.processes(), paths.game_exe):
                raise ValueError("Single-player startup requires the game to be closed")
            user, body = single
            game_args = launch_args(paths.game_exe.parent, user, body, launch_id,
                                    preflight["edition_selection"]["game_sha256"],
                                    default_user_dir=self.host.default_user_dir())
        run_dir = self.work_dir / launch_id
        run_dir.mkdir(parents=True)
        result_path = run_dir / "result.json"
        loader = plain_loader if plain else package.directory / LOADER_EXE
        argv = [str(loader), "launch", "--game", str(paths.game_exe), "--result", str(result_path),
                "--cwd", str(paths.game_exe.parent)]
        if not plain:
            argv[4:4] = ["--runtime", str(package.directory / RUNTIME_DLL),
                         "--manifest", str(package.directory / PE_MANIFEST)]
        for value in game_args:
            argv += ["--arg", value]
        if plain:
            argv.append("--plain")
        loader_started_unix = time.time()
        timed_out = False
        try:
            exit_code = self.host.run_loader(argv, timeout=LOADER_TIMEOUT_SECONDS,
                                             breakaway=lifetime_plan(self.host)["breakaway"],
                                             **({"claims_file": claims_file} if claims_file and not plain else {}))
        except subprocess.TimeoutExpired:
            exit_code, timed_out = None, True
        except OSError as error:
            # The loader itself could not start (e.g. the job object forbids breakaway):
            # no game process exists.
            return self._outcome(launch_id, "not_launched", "loader_not_started", detail=str(error),
                                 **started, preflight=preflight, materialization=record, loader_argv=argv)
        post_launch = self.playsets.verify(record)
        common = {**started, "preflight": preflight, "materialization": record, "loader_argv": argv,
                  "loader_exit_code": exit_code, "loader_started_unix": loader_started_unix,
                  "dlc_load_intact_after_launch": not post_launch}
        result, result_error = self._read_result(result_path)
        common["loader_result"] = result
        if timed_out or result_error is not None or exit_code not in {0, 2, 10, 20, 30}:
            return self._uncertain(paths, launch_id, common, "loader timed out" if timed_out else
                                   result_error or f"unexpected loader exit code {exit_code}")
        if result.get("exit_code") != exit_code:
            return self._uncertain(paths, launch_id, common, "loader exit code disagrees with its result file")
        if exit_code == 0:
            expected = "launched_plain" if plain else "launched"
            pid = result.get("pid")
            if result.get("status") != expected or type(pid) is not int or pid <= 0:
                return self._uncertain(paths, launch_id, common, f"loader reported success without a valid {expected} result")
            process = {"pid": pid, "process_creation_time": result.get("process_creation_time")}
            if plain:
                return self._outcome(launch_id, "launched_plain", "unsupported_game_version", process=process, **common)
            if result.get("runtime_ready") is not True:
                return self._uncertain(paths, launch_id, common, "loader reported launched without runtime_ready")
            guard = result.get("multiplayer_guard")
            if not isinstance(guard, dict) or guard.get("installed") is not True:
                return self._outcome(launch_id, "launched_degraded", "guard_not_installed", process=process, **common)
            if guard.get("sticky_locked") is not False:
                return self._outcome(launch_id, "launched_degraded", "multiplayer_latched", process=process, **common)
            pipe = result.get("pipe")
            scheme = package.record.get("normal_pipe_scheme")
            reported = result.get("pipe_scheme")
            if scheme is not None or reported is not None or uses_installation_pipe(pipe):
                if (scheme != NORMAL_PIPE_SCHEME or reported != scheme
                        or pipe != normal_pipe_for_executable(paths.game_exe)):
                    return self._uncertain(paths, launch_id, common, "runtime pipe does not match the launched installation")
                common["normal_pipe_scheme"] = NORMAL_PIPE_SCHEME
            return self._outcome(launch_id, "launched", None, process=process, pipe=pipe, **common)
        if exit_code == 2:
            code = "runtime_missing" if result.get("reason") == "runtime_missing" else "loader_failed"
            return self._outcome(launch_id, "not_launched", code, detail=result.get("detail"), **common)
        if exit_code == 10:
            return self._outcome(launch_id, "not_launched", "unsupported_game_version", detail=result.get("detail"),
                                 plain_launch_available=loader.is_file(), **common)
        if exit_code == 30:
            return self._outcome(launch_id, "not_launched", "launch_failed", detail=result.get("detail"), **common)
        if result.get("process_created") is True and result.get("process_terminated") is not True:
            return self._uncertain(paths, launch_id, common, "early load failed but the loader did not confirm termination")
        if "multiplayer_guard_exact_profile_required" in str(result.get("detail") or ""):
            # The runtime has no multiplayer guard profile for this build (Windows 4.5.2):
            # native play is unsupported, not a transient early-load failure.
            return self._outcome(launch_id, "not_launched", "unsupported_game_version", detail=result.get("detail"),
                                 plain_launch_available=loader.is_file(), **common)
        return self._outcome(launch_id, "not_launched", "early_load_failed", detail=result.get("detail"),
                             early_load_stage=result.get("early_load_stage"), **common)

    def _uncertain(self, paths: LaunchPaths, launch_id: str, common: dict, detail: str) -> dict[str, Any]:
        games = configured_games(self.host.processes(), paths.game_exe)
        return self._outcome(launch_id, "uncertain", "loader_failed", detail=detail,
                             game_processes=[{"pid": p["pid"]} for p in games], **common)

    @staticmethod
    def _read_result(path: Path) -> tuple[dict, str | None]:
        if not path.is_file():
            return {}, "loader wrote no result file"
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            return {}, f"loader result is not JSON: {error}"
        if not isinstance(result, dict) or result.get("schema") != RESULT_SCHEMA:
            return {}, "loader result has the wrong schema"
        return result, None
