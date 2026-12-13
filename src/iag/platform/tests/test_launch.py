"""Launch orchestration, automatic read-only degradation and playset HTTP contract.

A fake host replaces process probes and the loader; no game or loader is run.
"""

from __future__ import annotations

import json
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from iag.platform.launch import LaunchInProgress, LaunchOrchestrator, LaunchPaths
from iag.platform.native_editions import EDITION_RECORD, LOADER_EXE, PE_MANIFEST, RUNTIME_DLL
from iag.platform.tests._edition_fixture import write_edition
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_bridge import write_fixture
from iag.platform.tests.test_read_only_planning import platform_api, wait_job
from iag.stellaris.mods import PlaysetService
from iag.stellaris.mods.service import ModEnvironment
from iag.stellaris.mods.tests.mods_fixtures import ModWorld

STEAM = {"pid": 11, "name": "steam.exe", "exe": "C:/Steam/steam.exe"}
def game_process(paths):
    return {"pid": 4242, "name": "stellaris.exe", "exe": str(paths.game_exe)}


GUARD = {"schema": "ogas.multiplayer_guard.v1", "installed": True, "sticky_locked": False, "write_allowed": True,
         "reason": "single_player_main_menu", "process_id": 4242, "process_start_ticks": "133900000000000000"}


def result_doc(exit_code, **fields):
    status = fields.pop("status", "launched" if exit_code == 0 else "failed")
    return {"schema": "ogas.game_launch_result.v1", "status": status, "reason": None, "detail": None,
            "exit_code": exit_code, "pid": None, "process_created": False, "process_terminated": False,
            "runtime_ready": False, "multiplayer_guard": None, **fields}


SUCCESS = dict(pid=4242, process_creation_time="133900000000000000", process_created=True, runtime_ready=True,
               pipe=r"\\.\pipe\iag-stellaris-native-4242", multiplayer_guard=GUARD)


class FakeHost:
    def __init__(self, world, processes=(STEAM,), loader=None):
        self.world, self.procs, self.loader, self.calls = world, list(processes), loader, []
        self.job, self.breakaway = None, []

    def processes(self):
        return list(self.procs)

    def default_user_dir(self):
        return self.world.user

    def steam_root(self):
        return self.world.steam

    alive = {}  # pid -> process creation ticks

    def process_start_ticks(self, pid):
        return self.alive.get(pid)

    def job_limits(self):
        return self.job

    def run_loader(self, argv, *, timeout, breakaway=True):
        self.breakaway.append(breakaway)
        if self.loader == "oserror":
            raise PermissionError(5, "Access is denied")
        self.calls.append(argv)
        assert timeout > 0
        exit_code, doc = self.loader(argv)
        if doc is not None:
            Path(argv[argv.index("--result") + 1]).write_text(json.dumps(doc), encoding="utf-8")
        if exit_code == "timeout":
            raise subprocess.TimeoutExpired(argv, timeout)
        return exit_code


def answer(exit_code, **fields):
    return lambda argv: (exit_code, result_doc(exit_code, **fields))


@pytest.fixture
def install(tmp_path, monkeypatch):
    from iag.platform import session_policy

    # Each fake installation uses the same PID and creation time. Isolate its
    # process-wide revocation table while retaining the latch within a test.
    monkeypatch.setattr(session_policy, "_PROCESS_REVOCATIONS", {})
    world = ModWorld(tmp_path)
    world.local_mod("a", "A")
    world.workshop_mod("200", "Generated", registry=False)
    game = tmp_path / "game"
    game.mkdir()
    exe = game / "stellaris.exe"
    exe.write_bytes(b"MZ fake stellaris build")
    (game / "launcher-settings.json").write_text(json.dumps({"exePath": "./stellaris.exe",
                                                             "exeArgs": ["-gdpr-compliant"]}), encoding="utf-8")
    runtime = tmp_path / "native_runtime"
    write_edition(runtime, exe)
    return world, LaunchPaths(exe, runtime)


def orchestrator(world, tmp_path, host):
    playsets = PlaysetService(tmp_path / "data" / "mods", lambda: ModEnvironment(world.user, world.libraries, "4.5.4"))
    playset = playsets.create({"name": "P", "mods": ["local:a.mod", "steam:200"]})
    return LaunchOrchestrator(host, playsets, tmp_path / "data" / "launch"), playsets, playset["playset_id"]


def launch_with(install, tmp_path, *, processes=(STEAM,), loader=None, plain=False, mutate=None, job=None):
    world, paths = install
    host = FakeHost(world, processes, loader or answer(0, **SUCCESS))
    host.job = job
    orch, playsets, pid = orchestrator(world, tmp_path, host)
    if mutate:
        mutate(world, paths, playsets)
    return orch.launch(paths, playset_id=pid, plain=plain, game_args=("-gdpr-compliant",)), host, world


# -- preflight and loader outcomes ---------------------------------------------------

@pytest.mark.parametrize(("path", "digest"), [
    (r"D:\OGAS\instances\desktop1\game\stellaris.exe", "878168402658e13dfc622624f5156f014e6b28f4218937ed71842f9dec47da19"),
    (r"D:\OGAS\instances\desktop2\game\stellaris.exe", "e786737cc27c5e7d83083a77d6326cfe71d9a2c99fee2018fab239641d6b193e"),
    ("D:/OGAS/instances/desktop1/game/../game/STELLARIS.EXE", "878168402658e13dfc622624f5156f014e6b28f4218937ed71842f9dec47da19"),
    (r"C:\Program Files (x86)\Steam\steamapps\common\Stellaris\stellaris.exe",
     "13d0713439b6c978229108e5a44a7385dfa06bc88a7689099d9947c39a6225e0"),
])
def test_normal_pipe_vectors(path, digest):
    from iag.platform.launch import normal_pipe_for_executable
    assert normal_pipe_for_executable(path) == r"\\.\pipe\iag-stellaris-native-" + digest


def test_pipe_preserves_unicode_and_lexical_installation():
    from iag.platform.launch import normal_pipe_for_executable as pipe
    assert pipe(r"\\?\D:\游戏\Ä\stellaris.exe") == pipe("d:/游戏/Ä/STELLARIS.exe")
    assert pipe(r"\\?\UNC\server\share\游戏\Stellaris.exe") == pipe("//SERVER/share/游戏/stellaris.exe")
    assert pipe("d:/游戏/Ä/stellaris.exe") != pipe("d:/游戏/ä/stellaris.exe")


def register_pipe_scheme(install):
    from iag.platform.launch import NORMAL_PIPE_SCHEME
    record = next(install[1].runtime_dir.glob("*/edition.json"))
    record.write_text(json.dumps({**json.loads(record.read_bytes()), "normal_pipe_scheme": NORMAL_PIPE_SCHEME}),
                      encoding="utf-8")


@pytest.mark.parametrize("case", ["match", "different", "default", "unregistered", "missing", "wrong-scheme"])
def test_normal_pipe_never_falls_back_to_another_installation(install, tmp_path, case):
    from iag.platform.launch import NORMAL_PIPE_SCHEME, normal_pipe_for_executable
    exe = install[1].game_exe
    if case != "unregistered":
        register_pipe_scheme(install)
    expected = normal_pipe_for_executable(exe)
    reported = {"match": expected, "different": normal_pipe_for_executable(exe.parent / "other" / exe.name),
                "default": r"\\.\pipe\iag-stellaris-native"}.get(case, expected)
    scheme = {"missing": None, "wrong-scheme": "ogas.test_pipe.explicit.v1"}.get(case, NORMAL_PIPE_SCHEME)
    outcome, _, _ = launch_with(install, tmp_path, loader=answer(0, **dict(SUCCESS, pipe=reported, pipe_scheme=scheme)))
    if case == "match":
        assert outcome["pipe"] == expected
        assert outcome["normal_pipe_scheme"] == NORMAL_PIPE_SCHEME
    else:
        assert outcome["status"] == "uncertain" and not outcome.get("pipe")


def test_successful_launch_materializes_then_calls_loader_contract_v1(install, tmp_path):
    outcome, host, world = launch_with(install, tmp_path)
    _, paths = install
    assert (outcome["status"], outcome["reason_code"]) == ("launched", None)
    assert outcome["process"]["pid"] == 4242 and outcome["pipe"].endswith("4242")
    argv = host.calls[0]
    assert argv[:2] == [str(paths.runtime_dir / 'test-profile' / LOADER_EXE), "launch"]
    assert argv[argv.index("--game") + 1] == str(paths.game_exe)
    assert argv[argv.index("--runtime") + 1] == str(paths.runtime_dir / 'test-profile' / RUNTIME_DLL)
    assert argv[argv.index("--manifest") + 1] == str(paths.runtime_dir / 'test-profile' / PE_MANIFEST)
    assert argv[argv.index("--cwd") + 1] == str(paths.game_exe.parent)
    assert argv[argv.index("--arg") + 1] == "-gdpr-compliant" and "--plain" not in argv
    written = json.loads((world.user / "dlc_load.json").read_text(encoding="utf-8"))
    assert written["enabled_mods"] == ["mod/a.mod", "mod/ogas_ugc_200.mod"]
    assert outcome["dlc_load_intact_after_launch"] is True


@pytest.mark.parametrize("code", ["game_already_running", "steam_not_running"])
def test_preflight_failures_do_not_launch_or_materialize(install, tmp_path, code):
    processes = (STEAM, game_process(install[1])) if code == "game_already_running" else ()
    outcome, host, world = launch_with(install, tmp_path, processes=processes)
    assert (outcome["status"], outcome["reason_code"]) == ("not_launched", code)
    assert host.calls == [] and not (world.user / "dlc_load.json").exists()


def test_only_the_configured_installation_counts_as_running(install, tmp_path):
    world, paths = install
    other = {"pid": 986, "name": "stellaris.exe", "exe": str(tmp_path / "other" / "stellaris.exe")}
    outcome, host, _ = launch_with(install, tmp_path, processes=(STEAM, other))
    assert outcome["status"] == "launched"
    assert host.calls[0][host.calls[0].index("--game") + 1] == str(paths.game_exe)
    host.procs.append({**game_process(paths), "exe": str(paths.game_exe.parent / ".." / "game" / "stellaris.exe")})
    preflight = LaunchOrchestrator(host, None, tmp_path).preflight(paths)
    assert preflight["reason_code"] == "game_already_running"
    check = next(c for c in preflight["checks"] if c["id"] == "game_not_running")
    assert check["detail"] == [{"pid": 4242}]


def test_missing_runtime_degrades_without_plain_launch(install, tmp_path):
    outcome, host, _ = launch_with(install, tmp_path, mutate=lambda w, p, s: (p.runtime_dir / 'test-profile' / RUNTIME_DLL).unlink())
    assert (outcome["status"], outcome["reason_code"], outcome["plain_launch_available"]) == (
        "not_launched", "runtime_missing", False)
    assert host.calls == []


def test_unsupported_version_offers_plain_launch_with_the_same_playset(install, tmp_path):
    def unsupported(world, paths, playsets):
        paths.game_exe.write_bytes(b"MZ another build!!!!!!")
    outcome, host, _ = launch_with(install, tmp_path, mutate=unsupported)
    assert (outcome["status"], outcome["reason_code"], outcome["plain_launch_available"]) == (
        "not_launched", "unsupported_game_version", True)
    plain, host, world = launch_with(install, tmp_path / "plain", mutate=unsupported, plain=True,
                                     loader=answer(0, status="launched_plain", pid=77, process_created=True))
    argv = host.calls[0]
    assert (plain["status"], plain["reason_code"]) == ("launched_plain", "unsupported_game_version")
    assert "--plain" in argv and "--runtime" not in argv and "--manifest" not in argv
    assert json.loads((world.user / "dlc_load.json").read_text())["enabled_mods"] == ["mod/a.mod", "mod/ogas_ugc_200.mod"]


def test_two_adapters_select_exact_size_and_hash(install, tmp_path):
    world, paths = install
    other = tmp_path / "other"
    other.write_bytes(b"x" * paths.game_exe.stat().st_size)
    moved = write_edition(paths.runtime_dir, other, "test-second", version="fixture-second")
    host = FakeHost(world, loader=answer(0, **SUCCESS))
    launcher, _, playset = orchestrator(world, tmp_path, host)
    check = launcher.preflight(paths)
    assert check["edition_selection"]["selected"]["profile_id"] == "test-profile"
    assert {row["profile_id"] for row in check["edition_selection"]["installed"]} == {"test-profile", "test-second"}
    paths.game_exe.write_bytes(other.read_bytes())
    outcome = launcher.launch(paths, playset_id=playset)
    assert outcome["preflight"]["edition_selection"]["selected"]["game_version"] == "fixture-second"
    argv = host.calls[0]
    assert argv[0] == str(moved / LOADER_EXE)
    assert argv[argv.index("--runtime") + 1] == str(moved / RUNTIME_DLL)
    assert argv[argv.index("--manifest") + 1] == str(moved / PE_MANIFEST)


def test_test_build_quote_notice_does_not_change_supported_actions(install, tmp_path):
    world, paths = install
    launcher, _, _ = orchestrator(world, tmp_path, FakeHost(world))
    selected = launcher.preflight(paths)["edition_selection"]["selected"]
    assert "testing_unpriced_actions" not in selected
    path = paths.runtime_dir / "test-profile" / EDITION_RECORD
    record = json.loads(path.read_bytes())
    record["testing_unpriced_actions"] = ["move_fleet", "build_outpost"]
    path.write_text(json.dumps(record), encoding="utf-8")
    test_build = launcher.preflight(paths)["edition_selection"]["selected"]
    assert test_build["actions"] == selected["actions"]
    assert test_build["testing_unpriced_actions"] == ["move_fleet"]
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

    assert test_build["action_labels"] == {
        action: {"en": PRODUCT_ACTIONS[action].name_en, "zh-CN": PRODUCT_ACTIONS[action].name_zh}
        for action in selected["actions"]
    }


def test_no_adapter_reports_size_sha_and_installed_versions_and_degrades(install, tmp_path):
    world, paths = install
    host = FakeHost(world, loader=answer(0, **SUCCESS))
    service = platform(tmp_path, install, host)
    try:
        # Even the same SHA is insufficient when the manifest size differs.
        second = write_edition(paths.runtime_dir, paths.game_exe, "test-wrong-size", version="fixture-second",
                               size=paths.game_exe.stat().st_size + 1)
        (paths.runtime_dir / "test-profile" / RUNTIME_DLL).write_bytes(b"corrupt DLL")
        out = service._run_launch(paths, None, False, ())
        assert out["planning_mode"]["mode"] == "read_only_planning"
        selection = out["preflight"]["edition_selection"]
        assert selection["status"] == "no_match" and selection["selected"] is None
        assert selection["game_size"] == paths.game_exe.stat().st_size
        from iag.platform.native_editions import sha256
        assert selection["game_sha256"] == sha256(paths.game_exe)
        assert selection["installed"][0]["profile_id"] == second.name
        assert selection["invalid"][0]["profile_id"] == "test-profile"
        assert not host.calls
    finally:
        service.close()


def test_baseline_actions_preserve_player_authority_and_limit_new_dispatch(install, tmp_path, monkeypatch):
    world, paths = install
    host = FakeHost(world)
    service = platform(tmp_path, install, host)
    try:
        service._session_launch = {"preflight": service.launcher.preflight(paths)}
        monkeypatch.setattr(service, "_current_autonomy_allowed", lambda country_id: country_id == 0)
        monkeypatch.setattr(service, "empire_enabled", lambda country: True)
        grant = {"execution_authorized": True, "allowed_actions": ["*"]}
        monkeypatch.setattr(service, "empire_config", lambda country: grant)

        assert service.autonomous_domain_allowed(0, "move_fleet") == (True, "authorized")
        allowed, reason = service.autonomous_domain_allowed(0, "attack_fleet")
        assert not allowed and reason.startswith("edition_action_unavailable:")
        grant["execution_authorized"] = False
        assert not service.autonomous_domain_allowed(0, "move_fleet")[0]
    finally:
        service.close()


def test_profile_mismatch_refuses_the_package_even_with_exact_game_hash(install, tmp_path):
    from iag.platform.tests._edition_fixture import seal_edition

    world, paths = install
    package = paths.runtime_dir / "test-profile"
    manifest = package / PE_MANIFEST
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["profile_id"] = "wrong-profile"
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    seal_edition(package)
    launcher, _, _ = orchestrator(world, tmp_path, FakeHost(world))
    preflight = launcher.preflight(paths)
    assert not preflight["ok"] and preflight["reason_code"] == "runtime_missing"
    assert "profile_id disagree" in preflight["edition_selection"]["invalid"][0]["reason"]


def test_plain_launch_is_refused_for_a_supported_version(install, tmp_path):
    with pytest.raises(ValueError):
        launch_with(install, tmp_path, plain=True)


@pytest.mark.parametrize("loader, status, code", [
    (answer(10, reason="unsupported_game_version", detail="sha256_mismatch"), "not_launched", "unsupported_game_version"),
    (answer(20, reason="early_load_failed", detail="handshake", process_created=True, process_terminated=True),
     "not_launched", "early_load_failed"),
    (answer(20, reason="early_load_failed", process_created=True, process_terminated=False), "uncertain", "loader_failed"),
    (answer(30, reason="launch_failed"), "not_launched", "launch_failed"),
    (answer(2, reason="runtime_missing"), "not_launched", "runtime_missing"),
    (answer(2, reason="invalid_arguments"), "not_launched", "loader_failed"),
    (answer(7), "uncertain", "loader_failed"),
    (lambda argv: (0, None), "uncertain", "loader_failed"),
    (lambda argv: (0, {"schema": "other"}), "uncertain", "loader_failed"),
    (lambda argv: (0, result_doc(20)), "uncertain", "loader_failed"),
    (lambda argv: ("timeout", None), "uncertain", "loader_failed"),
    (answer(0, **{**SUCCESS, "runtime_ready": False}), "uncertain", "loader_failed"),
    (answer(0, **{**SUCCESS, "pid": None}), "uncertain", "loader_failed"),
    (answer(0, **{**SUCCESS, "multiplayer_guard": {**GUARD, "installed": False}}), "launched_degraded",
     "guard_not_installed"),
    (answer(0, **{**SUCCESS, "multiplayer_guard": None}), "launched_degraded", "guard_not_installed"),
    (answer(0, **{**SUCCESS, "multiplayer_guard": {**GUARD, "sticky_locked": True}}), "launched_degraded",
     "multiplayer_latched"),
])
def test_loader_exit_codes_and_results_map_to_reason_codes(install, tmp_path, loader, status, code):
    outcome, host, _ = launch_with(install, tmp_path, loader=loader)
    assert (outcome["status"], outcome["reason_code"]) == (status, code)
    assert len(host.calls) == 1
    if status == "uncertain":
        assert "game_processes" in outcome


def test_unresolved_playset_blocks_before_any_process(install, tmp_path):
    outcome, host, world = launch_with(install, tmp_path, mutate=lambda w, p, s: (w.user / "mod" / "a.mod").unlink())
    assert (outcome["status"], outcome["reason_code"]) == ("blocked", "playset_unresolved")
    assert outcome["problems"][0]["mod_id"] == "local:a.mod"
    assert host.calls == [] and not (world.user / "dlc_load.json").exists()


def test_hash_recheck_failure_blocks_before_the_loader(install, tmp_path):
    def tamper(world, paths, playsets):
        original = playsets.materialize

        def materialize(playset_id):
            record = original(playset_id)
            (world.user / "dlc_load.json").write_text('{"disabled_dlcs":[],"enabled_mods":[]}', encoding="utf-8")
            return record
        playsets.materialize = materialize
    outcome, host, _ = launch_with(install, tmp_path, mutate=tamper)
    assert (outcome["status"], outcome["reason_code"]) == ("blocked", "materialization_verification_failed")
    assert host.calls == [] and outcome["mismatches"]


def test_launch_requires_a_playset_and_is_exclusive(install, tmp_path):
    world, paths = install
    orch, _, _ = orchestrator(world, tmp_path, FakeHost(world, loader=answer(0, **SUCCESS)))
    assert orch.launch(paths, playset_id=None)["reason_code"] == "playset_required"
    orch._lock.acquire()
    try:
        with pytest.raises(LaunchInProgress):
            orch.launch(paths, playset_id=None)
    finally:
        orch._lock.release()


# -- Platform: automatic degradation, promotion, rules and consistency -----------------

def platform(tmp_path, install, host, **kwargs):
    world, paths = install
    service = PlatformService(tmp_path / "platform", launch_host=host, **kwargs)
    service.save_settings({"mod_user_data_dir": str(world.user), "game_executable": str(paths.game_exe),
                           "native_runtime_dir": str(paths.runtime_dir), "game_version": "4.5.4",
                           "game_root": str(paths.game_exe.parent)})
    return service


def test_empire_designs_before_login_localized_edit_and_restore(install, tmp_path):
    from iag.stellaris.empires.user_designs import UserDesigns

    world, paths = install
    host = FakeHost(world)
    host.procs.append({"pid": 11, "name": "stellaris.exe", "exe": str(tmp_path / "other" / "stellaris.exe")})
    store = UserDesigns(world.user)
    for language, label in (("english", "Commonwealth"), ("simp_chinese", "星海联邦")):
        folder = paths.game_exe.parent / "localisation" / language
        folder.mkdir(parents=True)
        (folder / f"design_l_{language}.yml").write_text(
            f'l_{language}:\n NAME_Test:0 "{label}"\n', encoding="utf-8-sig")
    api = "launch/empire-designs"
    update = {"key": "design", "spawn_enabled": "always"}
    original = b'"design"={ name={key="NAME_Test"} spawn_enabled=yes }\r\n'
    with platform_api(platform(tmp_path, install, host)) as call:
        assert call(api) == {"file_exists": False, "game_running": False,
                             "backup_available": False, "designs": []}
        assert call(api, update, status=409)["code"] == "designs_missing"
        assert not store.path.exists()
        store.path.write_bytes(original)
        assert call(api + "?locale=zh-CN")["designs"] == [
            {"key": "design", "name": "星海联邦", "spawn_enabled": "yes"}]
        assert call(api + "?locale=en")["designs"][0]["name"] == "Commonwealth"
        call(api, {"restore": False}, status=400)
        call(api, {**update, "spawn_enabled": "sometimes"}, status=400)
        assert not store.backup.exists()
        result = call(api + "?locale=zh-CN", update)
        assert result["backup_available"] and result["designs"][0] == {
            "key": "design", "name": "星海联邦", "spawn_enabled": "always"}
        assert store.backup.read_bytes() == original
        running = game_process(install[1])
        host.procs.append(running)
        assert call(api)["game_running"]
        for body in ({"restore": True}, {**update, "spawn_enabled": "no"}):
            assert call(api, body, status=409)["code"] == "game_already_running"
        assert store.path.read_bytes() == original.replace(b"=yes", b"=always")
        host.procs.remove(running)
        assert call(api, {"restore": True})["designs"][0]["spawn_enabled"] == "yes"
        assert store.path.read_bytes() == original
        assert not host.calls


def test_preflight_failure_enters_read_only_and_only_a_launch_restores_native(install, tmp_path, monkeypatch):
    world, _ = install
    host = FakeHost(world, (STEAM, game_process(install[1])), answer(0, **SUCCESS))
    service = platform(tmp_path, install, host)
    with platform_api(service) as call:
        playset = call("playsets", {"name": "Main", "mods": [{"mod_id": "local:a.mod"}], "make_current": True})
        assert call("launch")["planning_mode"]["mode"] == "native"
        outcome = wait_job(call, call("launch", {}))
        assert (outcome["status"], outcome["reason_code"]) == ("not_launched", "game_already_running")
        mode = call("status")["session"]["planning_mode"]
        assert mode["mode"] == "read_only_planning" and mode["reason_code"] == "game_already_running"
        assert mode["source"] == "launch" and mode["upgrade_path"] == "relaunch_via_ogas"
        assert "game_actions" in mode["restricted_features"] and "chat" in mode["available_features"]
        assert call("session")["read_only_planning"] is True
        assert call("capabilities")["tools"] == []
        denied = call("connect", {}, status=403)
        assert denied["code"] == "read_only_planning"
        assert host.calls == []
        host.procs = [STEAM]
        connected = []
        monkeypatch.setattr(service, "connect_game", lambda: connected.append(True) or {"runtime": "ok"})
        outcome = wait_job(call, call("launch", {"playset_id": playset["playset_id"]}))
        assert outcome["status"] == "launched" and connected == [True]
        assert call("status")["session"]["planning_mode"]["mode"] == "native"
        assert call("settings")["native_endpoint"] == SUCCESS["pipe"]
        assert service.executor._read_only_planning is False


def test_runtime_connection_failure_degrades_without_retry(install, tmp_path, monkeypatch):
    world, _ = install
    service = platform(tmp_path, install, FakeHost(world, loader=answer(0, **SUCCESS)))
    attempts = []

    def fail():
        attempts.append(1)
        raise RuntimeError("pipe closed")
    monkeypatch.setattr(service, "connect_game", fail)
    playset = service.playsets.create({"name": "P", "mods": ["local:a.mod"]})
    try:
        outcome = service._run_launch(service.launch_paths(), playset["playset_id"], False, ())
        assert (outcome["status"], outcome["reason_code"]) == ("launched_degraded", "runtime_unreachable")
        assert attempts == [1] and service.read_only_planning
        assert not service.native_ports.adapters
    finally:
        service.close()


def test_operator_flag_cannot_be_lifted_by_launch(install, tmp_path):
    world, _ = install
    host = FakeHost(world, loader=answer(0, **SUCCESS))
    service = platform(tmp_path, install, host, read_only_planning=True)
    with platform_api(service) as call:
        mode = call("launch")["planning_mode"]
        assert (mode["source"], mode["reason_code"], mode["upgrade_path"]) == (
            "operator_flag", "operator_requested", "restart_backend_without_flag")
        call("launch", {}, status=400)
    assert host.calls == []


def test_rules_use_the_launched_playset_order(install, tmp_path, monkeypatch):
    world, _ = install
    service = platform(tmp_path, install, FakeHost(world, loader=answer(0, status="launched_plain", pid=5,
                                                                        process_created=True)))
    captured = {}

    class Recorder:
        package = {"status": "ready", "files": 0}
        index_source = "built"

        def __init__(self, **kwargs):
            captured.update(kwargs)

        def close(self):
            pass
    import iag.rules
    monkeypatch.setattr(iag.rules, "RuleService", Recorder)
    monkeypatch.setattr(service, "_ensure_rule_native_validators", lambda built: None)
    (Path(service.launch_paths().game_exe)).write_bytes(b"MZ unsupported")
    playset = service.playsets.create({"name": "P", "mods": ["steam:200", "local:a.mod"]})
    try:
        service.rules()
        assert captured["playset"] is None
        outcome = service._run_launch(service.launch_paths(), playset["playset_id"], True, ())
        assert outcome["status"] == "launched_plain"
        service.rules()
        order = captured["playset"]
        assert order.entries == ("mod/ogas_ugc_200.mod", "mod/a.mod")
        assert order.dlc_load_sha256 == outcome["materialization"]["dlc_load_sha256"]
    finally:
        service.close()


def save_with_mods(directory, names):
    path = write_fixture(directory)
    with zipfile.ZipFile(path) as archive:
        meta, gamestate = archive.read("meta").decode(), archive.read("gamestate")
    block = "mods=\n{\n" + "".join(f'\t"{name}"\n' for name in names) + "}\n"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("meta", block + meta)
        archive.writestr("gamestate", gamestate)
    return path


@pytest.mark.parametrize("names, status", [(("A", "Generated"), "consistent"), (("A",), "inconsistent")])
def test_first_save_after_launch_checks_the_loaded_mod_set(install, tmp_path, names, status):
    world, paths = install
    paths.game_exe.write_bytes(b"MZ unsupported")
    service = platform(tmp_path, install, FakeHost(world, loader=answer(0, status="launched_plain", pid=5,
                                                                        process_created=True)))
    playset = service.playsets.create({"name": "P", "mods": ["local:a.mod", "steam:200"]})
    try:
        service._run_launch(service.launch_paths(), playset["playset_id"], True, ())
        assert service.status()["session"]["mod_consistency"]["status"] == "unverified"
        time.sleep(0.01)
        save = save_with_mods(tmp_path / "saves", names)
        service.save_settings({"save_path": str(save)})
        service.tick(run_models=False)
        report = service.status()["session"]["mod_consistency"]
        assert report["status"] == status
        assert report["set_evidence"]["kind"] == "save_meta_mods"
        kinds = [event["kind"] for event in service.store.events_after(service.session_id, ())]
        assert ("mod_load_mismatch" in kinds) is (status == "inconsistent")
    finally:
        service.close()


# -- HTTP contract for playsets -----------------------------------------------------------

def test_playset_http_contract(install, tmp_path):
    world, _ = install
    world.launcher_db(mods=[("m1", None, "mod/a.mod", "A", "local")],
                      playsets=[("lp", "From Launcher", True, [("m1", True, 0)])])
    service = platform(tmp_path, install, FakeHost(world))
    with platform_api(service) as call:
        mods = {m["mod_id"]: m for m in call("mods")["mods"]}
        assert mods["steam:200"]["descriptor_kind"] == "pending_generation"
        created = call("playsets", {"name": "Main", "mods": ["local:a.mod"]})
        pid = created["playset_id"]
        assert created["summary"]["launchable"] is True
        renamed = call(f"playsets/{pid}/rename", {"name": "Main 2", "expected_revision": 1})
        call(f"playsets/{pid}/rename", {"name": "x", "expected_revision": 1}, status=409)
        edited = call(f"playsets/{pid}/mods", {"expected_revision": renamed["revision"], "operations": [
            {"op": "add", "mod_id": "steam:200", "index": 0}]})
        assert [e["mod_id"] for e in edited["entries"]] == ["steam:200", "local:a.mod"]
        copy = call(f"playsets/{pid}/copy", {"name": "Copy"})
        assert call("playsets/current", {"playset_id": copy["playset_id"]})["current_playset_id"] == copy["playset_id"]
        assert [p["is_current"] for p in call("playsets")["playsets"]] == [False, True]
        preview = call("playsets/launcher")
        assert preview["playsets"][0]["name"] == "From Launcher"
        imported = call("playsets/launcher", {"launcher_playset_ids": ["lp"]})["imported"][0]
        assert imported["entries"][0]["mod_id"] == "local:a.mod"
        call("playsets/launcher", {"launcher_playset_ids": ["nope"]}, status=400)
        call(f"playsets/{copy['playset_id']}/delete", {})
        call(f"playsets/{copy['playset_id']}", status=404)
        assert call("playsets/dlc_load")["last_materialization"] is None
        call("playsets/dlc_load/restore", {}, status=409)
        preflight = call("launch/preflight")
        assert preflight["ok"] is True
        assert [c["id"] for c in preflight["checks"]][:2] == ["game_not_running", "steam_running"]


@pytest.mark.parametrize("status, code", [
    ("not_launched", "game_already_running"), ("not_launched", "steam_not_running"),
    ("not_launched", "runtime_missing"), ("not_launched", "unsupported_game_version"),
    ("not_launched", "early_load_failed"), ("not_launched", "launch_failed"), ("uncertain", "loader_failed"),
    ("not_launched", "loader_not_started"), ("not_launched", "ogas_job_blocks_launch"),
    ("launched_plain", "unsupported_game_version"), ("launched_degraded", "guard_not_installed"),
    ("launched_degraded", "multiplayer_latched"), ("blocked", "playset_unresolved"),
])
def test_every_outcome_selects_the_session_mode(install, tmp_path, monkeypatch, status, code):
    world, _ = install
    service = platform(tmp_path, install, FakeHost(world))
    monkeypatch.setattr(service.launcher, "launch", lambda *a, **k: {
        "schema": "ogas.launch_outcome.v1", "launch_id": "L1", "status": status, "reason_code": code,
        "detail": "fixture", "plain_launch_available": code == "unsupported_game_version"})
    try:
        outcome = service._run_launch(service.launch_paths(), None, False, ())
        mode = service.status()["session"]["planning_mode"]
        if status == "blocked":
            assert mode["mode"] == "native" and mode["reason_code"] is None
        else:
            assert (mode["mode"], mode["source"], mode["reason_code"]) == ("read_only_planning", "launch", code)
            assert mode["plain_launch_available"] is (code == "unsupported_game_version")
            assert service.executor._read_only_planning is True and service.status()["session"]["read_only_planning"]
        assert outcome["planning_mode"] == mode
        assert service.store.get("launch", "last")["launch_id"] == "L1"
    finally:
        service.close()


@pytest.mark.parametrize("names, mode", [(("A", "Generated"), "native"), (("A", "Other"), "read_only_planning")])
def test_mod_set_mismatch_degrades_a_native_session(install, tmp_path, monkeypatch, names, mode):
    world, _ = install
    service = platform(tmp_path, install, FakeHost(world, loader=answer(0, **SUCCESS)))
    monkeypatch.setattr(service, "connect_game", lambda: {"runtime": "ok"})
    playset = service.playsets.create({"name": "P", "mods": ["local:a.mod", "steam:200"]})
    try:
        assert service._run_launch(service.launch_paths(), playset["playset_id"], False, ())["status"] == "launched"
        time.sleep(0.01)
        service.save_settings({"save_path": str(save_with_mods(tmp_path / "saves", names))})
        service.observations.update(service.settings(), service.session_id)
        service._check_saves_since_launch()
        planning = service.planning_mode()
        assert planning["mode"] == mode
        last = service.store.get("launch", "last")
        if mode == "native":
            assert last["mod_consistency"]["status"] == "consistent" and last["status"] == "launched"
        else:
            assert (planning["reason_code"], planning["source"]) == ("mod_set_mismatch", "launch")
            assert "Generated" in planning["detail"] and "Other" in planning["detail"]
            assert (last["status"], last["reason_code"]) == ("launched_degraded", "mod_set_mismatch")
            assert last["planning_mode"]["reason_code"] == "mod_set_mismatch"
            assert service.executor._read_only_planning is True
            events = service.store.events_after(service.session_id, ())
            assert any(e["kind"] == "mod_load_mismatch" and e["payload"]["mode"] == "read_only_planning" for e in events)
    finally:
        service.close()



def test_loader_that_cannot_start_launches_nothing(install, tmp_path):
    outcome, host, _ = launch_with(install, tmp_path, loader="oserror")
    assert (outcome["status"], outcome["reason_code"]) == ("not_launched", "loader_not_started")
    assert "Access is denied" in outcome["detail"]


def job(flags):
    return {"in_job": True, "queried": True, "limit_flags": flags, "breakaway_ok": bool(flags & 0x800),
            "silent_breakaway_ok": bool(flags & 0x1000), "kill_on_job_close": bool(flags & 0x2000)}


@pytest.mark.parametrize("limits, breakaway", [
    (None, False),                 # not in a job: nothing to leave
    (job(0x2000 | 0x800), True),   # Electron/libuv: kill on close, breakaway allowed -> leave it
    (job(0x2000 | 0x1000), False), # silent breakaway: children are outside the job anyway
    (job(0), False),               # a job that does not kill on close: the game survives OGAS
])
def test_loader_is_started_so_the_game_outlives_ogas(install, tmp_path, limits, breakaway):
    outcome, host, _ = launch_with(install, tmp_path, job=limits)
    assert outcome["status"] == "launched"
    assert host.breakaway == [breakaway]


def test_job_that_kills_the_game_and_forbids_breakaway_refuses_before_the_loader(install, tmp_path):
    outcome, host, _ = launch_with(install, tmp_path, job=job(0x2000))
    assert (outcome["status"], outcome["reason_code"]) == ("not_launched", "ogas_job_blocks_launch")
    assert host.calls == []


def test_build_without_a_guard_profile_is_unsupported_not_a_transient_failure(install, tmp_path):
    # Windows 4.5.2: the runtime has no multiplayer guard profile, so early load is refused.
    outcome, _, _ = launch_with(install, tmp_path, loader=answer(
        20, reason="early_load_failed", process_created=True, process_terminated=True,
        detail="multiplayer_guard_failed:multiplayer_guard_exact_profile_required"))
    assert (outcome["status"], outcome["reason_code"], outcome["plain_launch_available"]) == (
        "not_launched", "unsupported_game_version", True)


def restarted(tmp_path, install, launched_status, *, alive_ticks, guard):
    """Launch through one PlatformService, then open a second one on the same data (OGAS restart)."""
    world, paths = install
    loader = answer(0, **SUCCESS) if launched_status == "launched" else answer(0, status="launched_plain", pid=4242,
                                                                               process_created=True,
                                                                               process_creation_time=SUCCESS["process_creation_time"])
    if launched_status == "launched_plain":
        paths.game_exe.write_bytes(b"MZ unsupported")
    first = platform(tmp_path, install, FakeHost(world, loader=loader))
    first.connect_game = lambda: {"runtime": "ok"}
    playset = first.playsets.create({"name": "P", "mods": ["local:a.mod"]})
    try:
        assert first._run_launch(first.launch_paths(), playset["playset_id"], launched_status == "launched_plain", ())["status"] == launched_status
    finally:
        first.close()
    host = FakeHost(world)
    host.alive = {4242: alive_ticks} if alive_ticks else {}
    probes = []
    second = PlatformService(tmp_path / "platform", launch_host=host,
                             guard_probe=lambda pipe: probes.append(pipe) or guard())
    return second, probes


@pytest.mark.parametrize("changed", [False, "installation", "scheme", "pipe"])
def test_restart_matches_configured_install_before_probing(install, tmp_path, monkeypatch, changed):
    from iag.platform.launch import NORMAL_PIPE_SCHEME, normal_pipe_for_executable
    register_pipe_scheme(install)
    pipe = normal_pipe_for_executable(install[1].game_exe)
    monkeypatch.setitem(SUCCESS, "pipe", pipe)
    monkeypatch.setitem(SUCCESS, "pipe_scheme", NORMAL_PIPE_SCHEME)
    service, probes = restarted(tmp_path, install, "launched", alive_ticks=SUCCESS["process_creation_time"], guard=lambda: GUARD)
    try:
        if changed == "installation":
            service.save_settings({"game_executable": str(tmp_path / "other" / "stellaris.exe")})
        elif changed:
            last = service.store.get("launch", "last")
            last["loader_result"]["pipe_scheme" if changed == "scheme" else "pipe"] = None
            service.store.put("launch", "last", last)
        outcome = service.resume_launched_session()
        assert outcome["state"] == ("resumed_read_only" if changed else "resumed_native")
        if changed:
            service._campaign_probe = lambda _: pytest.fail("other installation was probed")
            assert service._live_multiplayer_guard(uncached=True) is None
            assert service._live_campaign_identity(refresh=True) is None
        assert probes == ([] if changed else [pipe])
    finally:
        service.close()


def test_restart_rebinds_the_game_ogas_launched_after_verifying_it(install, tmp_path):
    service, probes = restarted(tmp_path, install, "launched", alive_ticks=SUCCESS["process_creation_time"], guard=lambda: GUARD)
    try:
        assert service.resume_launched_session()["state"] == "resumed_native"
        assert probes == [SUCCESS["pipe"]]
        assert service.planning_mode()["mode"] == "native" and service.settings()["native_endpoint"] == SUCCESS["pipe"]
        assert service._session_playset_order().entries == ("mod/a.mod",)
    finally:
        service.close()


@pytest.mark.parametrize("guard", [
    lambda: {**GUARD, "process_start_ticks": "133900000000000001"},
    lambda: {**GUARD, "process_id": 1},
    lambda: (_ for _ in ()).throw(RuntimeError("pipe busy")),
])
def test_restart_degrades_when_the_runtime_cannot_be_verified(install, tmp_path, guard):
    service, _ = restarted(tmp_path, install, "launched", alive_ticks=SUCCESS["process_creation_time"], guard=guard)
    try:
        assert service.resume_launched_session()["reason_code"] == "runtime_unreachable"
        mode = service.planning_mode()
        assert (mode["mode"], mode["reason_code"], mode["upgrade_path"]) == ("read_only_planning", "runtime_unreachable", "relaunch_via_ogas")
        assert service.settings().get("native_endpoint") != SUCCESS["pipe"] or service.read_only_planning
    finally:
        service.close()


@pytest.mark.parametrize("ticks", [None, "133900000000000999"])
def test_restart_ignores_a_game_that_exited_or_a_reused_pid(install, tmp_path, ticks):
    probes_called = []
    service, probes = restarted(tmp_path, install, "launched", alive_ticks=ticks, guard=lambda: probes_called.append(1) or GUARD)
    try:
        assert service.resume_launched_session()["state"] == "game_exited"
        assert probes == [] and service.planning_mode()["mode"] == "native" and service._session_launch is None
    finally:
        service.close()


def test_restart_keeps_a_plain_game_read_only(install, tmp_path):
    service, probes = restarted(tmp_path, install, "launched_plain", alive_ticks=SUCCESS["process_creation_time"], guard=lambda: GUARD)
    try:
        assert service.resume_launched_session()["reason_code"] == "unsupported_game_version"
        assert probes == [] and service.read_only_planning
    finally:
        service.close()


def test_launch_status_reports_each_path_and_where_it_came_from(install, tmp_path):
    world, paths = install
    service = platform(tmp_path, install, FakeHost(world))
    try:
        report = service.launch_status()["paths"]
        assert report["game_executable"] == {"value": str(paths.game_exe), "source": "setting", "exists": True}
        assert report["mod_user_data_dir"]["source"] == "setting" and report["steam_root"]["source"] == "detected"
        assert report["steam_root"]["value"] == str(world.steam)
        service.save_settings({"game_executable": ""})
        assert service.launch_status()["paths"]["game_executable"]["source"] == "detected"
    finally:
        service.close()


# -- the runtime pipe must belong to the game this OGAS launched (T-039) -------------

def connectable(service, monkeypatch):
    monkeypatch.setattr("iag.platform.service.sys.platform", "win32")
    monkeypatch.setattr(service, "require_live_game", lambda: None)
    monkeypatch.setattr(service, "_poll_session", lambda: None)
    connected = []
    monkeypatch.setattr(service.executor, "connect", lambda: connected.append(True) or "ok")
    return connected


def test_connect_without_an_own_launch_never_reaches_a_pipe(install, tmp_path, monkeypatch):
    world, _ = install
    probes = []
    service = platform(tmp_path, install, FakeHost(world), guard_probe=lambda pipe: probes.append(pipe) or GUARD)
    try:
        connected = connectable(service, monkeypatch)
        with pytest.raises(SessionWriteDenied, match="native_runtime_not_owned"):
            service.connect_game()
        assert connected == [] and probes == []
    finally:
        service.close()


def test_connect_reaches_only_the_verified_runtime_of_the_own_launch(install, tmp_path, monkeypatch):
    service, probes = restarted(tmp_path, install, "launched", alive_ticks=SUCCESS["process_creation_time"], guard=lambda: GUARD)
    try:
        assert service.resume_launched_session()["state"] == "resumed_native"
        connected = connectable(service, monkeypatch)
        assert service.connect_game()["runtime"] == "ok" and connected == [True]
        # Another process now serves the pipe (the own game exited, another OGAS launched one).
        service._guard_probe = lambda pipe: {**GUARD, "process_id": 5151}
        with pytest.raises(SessionWriteDenied, match="different process"):
            service.connect_game()
        # An endpoint that is not the one recorded for the own launch.
        service._guard_probe = lambda pipe: GUARD
        service.save_settings({"native_endpoint": r"\.\pipe\iag-stellaris-native"})
        with pytest.raises(SessionWriteDenied, match="native_runtime_not_owned"):
            service.connect_game()
        assert connected == [True]
    finally:
        service.close()


def test_rebind_and_launch_status_refresh_live_multiplayer_guard_states(install, tmp_path):
    state = {"guard": {**GUARD, "write_allowed": False, "reason": "single_player_confirmation_required"}}
    service, _ = restarted(
        tmp_path, install, "launched", alive_ticks=SUCCESS["process_creation_time"],
        guard=lambda: dict(state["guard"]),
    )
    try:
        assert service.resume_launched_session()["state"] == "resumed_native"
        # Immediately after rebind, live guard is populated on status and launch_status (main menu).
        st = service.status()["session"]["multiplayer_guard"]
        assert (st["installed"], st["sticky_locked"], st["write_allowed"]) == (True, False, False)
        assert service.launch_status()["multiplayer_guard"]["reason"] == "single_player_confirmation_required"
        # Player enters single-player; once cache ages, launch_status refreshes live guard to allowed.
        state["guard"] = {**GUARD, "write_allowed": True, "reason": "single_player_confirmed"}
        service.gate._guard_observed_at -= 10.0
        refreshed = service.launch_status()["multiplayer_guard"]
        assert (refreshed["installed"], refreshed["sticky_locked"], refreshed["write_allowed"]) == (True, False, True)
        assert service.status()["session"]["multiplayer_guard"]["write_allowed"] is True
        # Player enters multiplayer; guard latches permanently and cannot unlock.
        state["guard"] = {**GUARD, "sticky_locked": True, "write_allowed": False, "reason": "multiplayer_host_attempt"}
        service.gate._guard_observed_at -= 10.0
        locked = service.launch_status()["multiplayer_guard"]
        assert (locked["sticky_locked"], locked["write_allowed"], locked["reason"]) == (True, False, "multiplayer_host_attempt")
        assert service.status()["session"]["sticky_locked"] is True
    finally:
        service.close()


def test_restart_rebind_degrades_immediately_when_running_game_is_multiplayer_locked(install, tmp_path):
    # Use a distinct process_start_ticks so _PROCESS_REVOCATIONS does not collide with other tests.
    world, _ = install
    distinct = {**SUCCESS, "pid": 4243, "process_creation_time": "133900000000004243",
                "multiplayer_guard": {**GUARD, "process_id": 4243, "process_start_ticks": "133900000000004243"}}
    locked = {**distinct["multiplayer_guard"], "sticky_locked": True, "write_allowed": False, "reason": "multiplayer_host_attempt"}
    first = platform(tmp_path, install, FakeHost(world, loader=answer(0, **distinct)))
    first.connect_game = lambda: {"runtime": "ok"}
    playset = first.playsets.create({"name": "P", "mods": ["local:a.mod"]})
    try:
        assert first._run_launch(first.launch_paths(), playset["playset_id"], False, ())["status"] == "launched"
    finally:
        first.close()
    host = FakeHost(world)
    host.alive = {4243: distinct["process_creation_time"]}
    second = PlatformService(tmp_path / "platform", launch_host=host, guard_probe=lambda _pipe: dict(locked))
    try:
        resumed = second.resume_launched_session()
        assert (resumed["state"], resumed["reason_code"]) == ("resumed_read_only", "multiplayer_latched")
        assert second.read_only_planning is True
        assert second.status()["session"]["sticky_locked"] is True
        assert second.launch_status()["multiplayer_guard"]["sticky_locked"] is True
    finally:
        second.close()


def test_relaunching_from_launch_read_only_mode_returns_to_native_session(install, tmp_path):
    world, _ = install
    host = FakeHost(world, processes=[STEAM, game_process(install[1])], loader=answer(0, **SUCCESS))
    service = platform(tmp_path, install, host)
    service.connect_game = lambda: {"runtime": "ok"}
    playset = service.playsets.create({"name": "P", "mods": ["local:a.mod"]})
    try:
        # First click "Continue in read-only planning" while external Stellaris is open -> not_launched.
        first = service._run_launch(service.launch_paths(), playset["playset_id"], False, ())
        assert (first["status"], first["reason_code"]) == ("not_launched", "game_already_running")
        assert service.planning_mode()["mode"] == "read_only_planning"
        # Close external Stellaris and launch via OGAS -> returns to native session.
        host.procs = [STEAM]
        second = service._run_launch(service.launch_paths(), playset["playset_id"], False, ())
        assert second["status"] == "launched"
        assert service.planning_mode()["mode"] == "native"
    finally:
        service.close()
