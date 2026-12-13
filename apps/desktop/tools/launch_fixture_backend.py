"""Platform backend over a SYNTHETIC Stellaris world with a fake launch host.

For Bridge development and screenshots of the launch and playset screens. Every
input is synthetic: a user folder with made-up mods, a Steam library, a Paradox
Launcher database, a fake ``stellaris.exe`` and runtime package. HOME/USERPROFILE
point into the fixture, save discovery and Steam/game detection are pinned to it,
and the "loader" only writes a result file — no game or loader process exists.

    OGAS_LAUNCH_FIXTURE=<dir> python apps/desktop/tools/launch_fixture_backend.py --data-dir D --port 0
    OGAS_LAUNCH_FIXTURE=<dir> python apps/desktop/tools/launch_fixture_backend.py scenario <name>

Scenarios: ready, game_running, steam_off, unsupported, early_load_failed, uncertain.
OGAS_FIXTURE_READ_ONLY=1 starts the backend with --read-only-planning.
``bridge-dev-server.mjs --backend-script`` starts the first form.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("OGAS_LAUNCH_FIXTURE", "")).resolve() if os.environ.get("OGAS_LAUNCH_FIXTURE") else None
if ROOT is None:
    sys.exit("Set OGAS_LAUNCH_FIXTURE to an empty or existing fixture directory.")
HOME = ROOT / "home"
HOME.mkdir(parents=True, exist_ok=True)
# Isolate every home-relative lookup (Documents, Steam, saves) before anything is imported.
for name in ("HOME", "USERPROFILE"):
    os.environ[name] = str(HOME)
os.environ.pop("IAG_STELLARIS_USER_DATA", None)

PROJECT = Path(__file__).resolve().parents[3]
for entry in [*(p for p in os.environ.get("OGAS_FIXTURE_PYTHONPATH", "").split(os.pathsep) if p),
              str(PROJECT), str(PROJECT / "src"), str(PROJECT / "modules" / "galaxy_meeting")]:
    if entry not in sys.path:
        sys.path.insert(0, entry)

WORLD = ROOT / "world"
SCENARIO = ROOT / "scenario.json"
GAME_PID = 4242
FOREIGN_PID = 5151  # a Stellaris started outside OGAS
GUARD = {"schema": "ogas.multiplayer_guard.v1", "installed": True, "sticky_locked": False, "write_allowed": True,
         "reason": "single_player_main_menu", "process_id": GAME_PID, "process_start_ticks": "133900000000000000"}
SCENARIOS = {
    "ready": {"game": False, "steam": True, "supported": True,
              "loader": {"exit_code": 0, "result": {"status": "launched", "pid": GAME_PID, "process_created": True,
                         "process_creation_time": "133900000000000000", "runtime_ready": True,
                         "pipe": r"\\.\pipe\ogas-fixture-not-a-game", "multiplayer_guard": GUARD}}},
    "game_running": {"game": True, "steam": True, "supported": True},
    "steam_off": {"game": False, "steam": False, "supported": True},
    "unsupported": {"game": False, "steam": True, "supported": False,
                    "loader": {"exit_code": 0, "result": {"status": "launched_plain", "pid": GAME_PID, "process_created": True}}},
    "early_load_failed": {"game": False, "steam": True, "supported": True,
                          "loader": {"exit_code": 20, "result": {"status": "failed", "reason": "early_load_failed",
                                     "detail": "synthetic fixture: handshake timed out", "process_created": True,
                                     "process_terminated": True, "early_load_stage": "handshake"}}},
    "uncertain": {"game": False, "steam": True, "supported": True, "loader": {"exit_code": 7, "result": None}, "leaves_game": True},
}


def game_dir() -> Path:
    return WORLD / "steam" / "steamapps" / "common" / "Stellaris"


def build_world() -> None:
    if (WORLD / ".built").is_file():
        return
    from iag.stellaris.mods.tests.mods_fixtures import ModWorld

    world = ModWorld(WORLD)
    world.local_mod("fixture_local_tweaks", "Fixture Local Tweaks")
    world.local_mod("fixture_removed_mod", "Fixture Removed Mod")
    import shutil
    shutil.rmtree(world.user / "mod" / "fixture_removed_mod")
    (world.user / "mod" / "fixture_broken.mod").write_text('name="Fixture Broken Descriptor"\nname="twice"\n', encoding="utf-8")
    world.workshop_mod("2900000001", "Fixture Starship Expansion")
    world.workshop_mod("2900000002", "Fixture Interface Overhaul", supported="3.*")
    world.workshop_mod("2900000003", "Fixture Planet Diversity", library=world.library2, registry=False)
    world.workshop_mod("2900000004", "Fixture Music Pack")
    world.launcher_db(
        mods=[("m1", "2900000001", "mod/ugc_2900000001.mod", "Fixture Starship Expansion", "steam"),
              ("m2", None, "mod/fixture_local_tweaks.mod", "Fixture Local Tweaks", "local"),
              ("m3", "2900000002", "mod/ugc_2900000002.mod", "Fixture Interface Overhaul", "steam"),
              ("m4", "2900000009", "mod/ugc_2900000009.mod", "Fixture Unsubscribed Mod", "steam")],
        playsets=[("lp1", "Fixture Launcher Main", True, [("m1", True, 0), ("m2", True, 1), ("m3", True, 2), ("m4", False, 3)]),
                  ("lp2", "Fixture Launcher Lite", False, [("m1", True, 0)])])
    (world.user / "dlc_load.json").write_text('{"disabled_dlcs":[],"enabled_mods":["mod/ugc_2900000001.mod"]}', encoding="utf-8")
    game = game_dir()
    game.mkdir(parents=True)
    (game / "stellaris.exe").write_bytes(b"MZ synthetic fixture executable - not a game")
    (game / "launcher-settings.json").write_text(json.dumps({"exePath": "./stellaris.exe", "exeArgs": ["-gdpr-compliant"],
                                                             "version": "fixture", "rawVersion": "fixture"}), encoding="utf-8")
    runtime = WORLD / "native_runtime" / "synthetic-fixture-profile"
    runtime.mkdir(parents=True)
    (runtime / "iag_stellaris_native_runtime.dll").write_bytes(b"synthetic fixture runtime")
    (runtime / "iag_stellaris_native_runtime_loader.exe").write_bytes(b"synthetic fixture loader - never executed")
    write_manifest(True)
    (WORLD / ".built").write_text("synthetic\n", encoding="utf-8")


def write_manifest(supported: bool) -> None:
    exe = game_dir() / "stellaris.exe"
    digest = hashlib.sha256(exe.read_bytes()).hexdigest() if supported else "0" * 64
    from iag.platform.tests._edition_fixture import seal_edition

    package = WORLD / "native_runtime" / "synthetic-fixture-profile"
    (package / "native_pe_manifest.json").write_text(json.dumps({
        "schema_version": 1, "profile_id": "synthetic-fixture-profile", "platform": "windows-x64",
        "game_version": "Stellaris (synthetic fixture)", "binary": {"sha256": digest, "size": exe.stat().st_size}}), encoding="utf-8")
    seal_edition(package)


def set_scenario(name: str) -> None:
    if name not in SCENARIOS:
        sys.exit(f"Unknown scenario {name!r}; choose one of {', '.join(SCENARIOS)}")
    build_world()
    write_manifest(SCENARIOS[name]["supported"])
    SCENARIO.write_text(json.dumps({"name": name, "launched": False}), encoding="utf-8")


def scenario() -> dict:
    state = json.loads(SCENARIO.read_text(encoding="utf-8")) if SCENARIO.is_file() else {"name": "ready", "launched": False}
    return {**SCENARIOS[state["name"]], **state}


class FixtureLaunchHost:
    """Processes and loader of the synthetic world. Nothing here starts a process."""

    def processes(self) -> list[dict]:
        s = scenario()
        rows = [{"pid": 11, "name": "steam.exe", "exe": str(WORLD / "steam" / "steam.exe")}] if s["steam"] else []
        if s["game"]:
            rows.append({"pid": FOREIGN_PID, "name": "stellaris.exe", "exe": str(game_dir() / "stellaris.exe")})
        if s["launched"]:
            rows.append({"pid": GAME_PID, "name": "stellaris.exe", "exe": str(game_dir() / "stellaris.exe")})
        return rows

    def default_user_dir(self) -> Path:
        return WORLD / "user"

    def steam_root(self) -> Path:
        return WORLD / "steam"

    def job_limits(self) -> dict | None:
        return scenario().get("job")

    def run_loader(self, argv: list[str], *, timeout: float, breakaway: bool = True) -> int:
        s = scenario()
        loader = s.get("loader")
        if loader is None:
            raise RuntimeError("synthetic fixture: this scenario never reaches the loader")
        result = loader["result"]
        if result is not None:
            plain = "--plain" in argv
            doc = {"schema": "ogas.game_launch_result.v1", "reason": None, "detail": None, "exit_code": loader["exit_code"],
                   "mode": "plain" if plain else "early_load", "process_terminated": False, "runtime_ready": False,
                   "multiplayer_guard": None, "pid": None, **result}
            Path(argv[argv.index("--result") + 1]).write_text(json.dumps(doc), encoding="utf-8")
        if loader["exit_code"] == 0 or s.get("leaves_game"):
            SCENARIO.write_text(json.dumps({"name": s["name"], "launched": True}), encoding="utf-8")
        return loader["exit_code"]


def main() -> int:
    build_world()
    if not SCENARIO.is_file():
        set_scenario("ready")
    import apps.platform_backend.__main__ as backend
    import iag.platform.bridge as bridge
    import iag.rules.load_order as load_order
    import iag.stellaris.game_knowledge as knowledge
    from iag.platform.service import PlatformService

    saves = [Path(p) for p in os.environ.get("OGAS_SAVE_ROOTS", "").split(os.pathsep) if p.strip()]
    bridge.default_save_roots = lambda: list(saves)
    knowledge._steam_library_roots = lambda: [WORLD / "steam"]
    load_order._default_user_data_dirs = lambda: (WORLD / "user",)

    class FixturePlatformService(PlatformService):
        def __init__(self, data_dir, **kwargs):
            super().__init__(data_dir, launch_host=FixtureLaunchHost(), **kwargs)
            defaults = {"mod_user_data_dir": str(WORLD / "user"), "steam_root": str(WORLD / "steam"),
                        "game_root": str(game_dir()), "game_executable": str(game_dir() / "stellaris.exe"),
                        "native_runtime_dir": str(WORLD / "native_runtime"), "game_version": "4.5.4"}
            current = self.settings()
            missing = {k: v for k, v in defaults.items() if not current.get(k)}
            if missing:
                self.save_settings(missing)

        def connect_game(self):
            # No runtime exists in the fixture: report the connection honestly as synthetic.
            self.require_live_game()
            return {"runtime": "synthetic fixture: no native runtime is attached", "session": None, "capabilities": None}

    backend.PlatformService = FixturePlatformService
    if os.environ.get("OGAS_FIXTURE_READ_ONLY") == "1" and "--read-only-planning" not in sys.argv:
        sys.argv.append("--read-only-planning")
    return backend.main()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "scenario":
        set_scenario(sys.argv[2])
        print(json.dumps({"scenario": sys.argv[2], "fixture": str(ROOT)}))
    else:
        sys.exit(main())
