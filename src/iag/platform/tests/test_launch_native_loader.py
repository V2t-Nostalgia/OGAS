"""Launch orchestration against the real MSVC loader and the repository's stand-in game.

Runs only on Windows when ``OGAS_EARLY_LOAD_BUILD`` names a native build directory
(``iag_stellaris_native_runtime_loader.exe``, ``iag_early_load_target.exe``,
``iag_early_load_test_runtime.dll``). The target is the CTest stand-in process, never
Stellaris; materialization goes to a temporary user directory.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from iag.platform.launch import LaunchOrchestrator, LaunchPaths
from iag.platform.native_editions import LOADER_EXE, PE_MANIFEST, RUNTIME_DLL
from iag.platform.tests._edition_fixture import seal_edition
from iag.platform.launch_host import SystemLaunchHost, wait_for_pipe
from iag.platform.service import PlatformService
from iag.stellaris.mods import PlaysetService
from iag.stellaris.mods.service import ModEnvironment
from iag.stellaris.mods.tests.mods_fixtures import ModWorld

BUILD = Path(os.environ.get("OGAS_EARLY_LOAD_BUILD", "")) if os.environ.get("OGAS_EARLY_LOAD_BUILD") else None
REQUIRED = ("iag_stellaris_native_runtime_loader.exe", "iag_early_load_target.exe", "iag_early_load_target_mt.exe",
            "iag_early_load_target_mt_tp.exe", "iag_early_load_tp_peer.dll",
            "iag_early_load_test_runtime.dll", "iag_early_load_failing_dll.dll", "iag_stellaris_native_runtime.dll")
pytestmark = pytest.mark.skipif(
    os.name != "nt" or BUILD is None or not all((BUILD / name).is_file() for name in REQUIRED),
    reason="needs Windows and OGAS_EARLY_LOAD_BUILD with the MSVC loader, stand-in target and test runtime")
TEST_PIPE = r"\\.\pipe\iag-stellaris-native-early-load-test"
TEST_LOG_FILENAME = "iag-stellaris-native-early-load-test.log"
PROD_LOG_FILENAME = "iag-stellaris-native.log"
REAL_USER_TEMP = Path(os.environ.get("TEMP") or os.environ.get("TMP") or ".")
STEAM = {"pid": 11, "name": "steam.exe", "exe": "C:/Steam/steam.exe"}


class StandInHost(SystemLaunchHost):
    """Real loader and process identity; Steam is reported present (the stand-in does not need it)."""

    def processes(self):
        # The fixture owns a different executable. A concurrent real game must
        # neither mask the stand-in nor be inspected by the simulated session.
        processes = [row for row in super().processes()
                     if str(row.get("name") or "").casefold() != "stellaris.exe"]
        return [*processes, STEAM]


def raw_guard(pipe: str) -> dict:
    """inspect_multiplayer_guard without the production client's Stellaris build-identity check
    (the stand-in runtime reports its test build, which the client rightly refuses)."""
    assert wait_for_pipe(pipe)
    with open(pipe, "r+b", buffering=0) as handle:
        handle.write("IAG1|stand-in|inspect_multiplayer_guard|0".replace("|", chr(9)).encode() + bytes([10]))
        line = handle.read(65536).decode("utf-8")
    return json.loads(line[line.index("{"):line.rindex("}") + 1])


def read_report(path: Path, timeout: float = 10.0) -> str:
    """The stand-in holds its report open exclusively until it exits."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return path.read_text()
        except (FileNotFoundError, PermissionError):
            assert time.monotonic() < deadline, f"report not released: {path}"
            time.sleep(0.1)


def pe_identity(path: Path) -> tuple[str, str]:
    data = path.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    timestamp = struct.unpack_from("<I", data, pe + 8)[0]
    image_size = struct.unpack_from("<I", data, pe + 24 + 56)[0]
    return f"{timestamp:#x}", f"{image_size:#x}"


PROFILE = "test-early-load-target"


def write_manifest(path: Path, exe: Path, *, sha=None, timestamp=None):
    stamp, image = pe_identity(exe)
    path.write_text(json.dumps({"schema_version": 1, "profile_id": "test-early-load-target", "platform": "windows-x64",
                                "game_version": "stand-in", "binary": {
                                    "sha256": sha or hashlib.sha256(exe.read_bytes()).hexdigest(),
                                    "size": exe.stat().st_size, "pe_timestamp": timestamp or stamp, "image_size": image},
                                "anchors": [{"name": "x", "rva": "0x1000", "prefix_hex": "00"}]}), encoding="utf-8")
    seal_edition(path.parent)


def terminate(pid):
    """Stop a stand-in this test launched (identified by its image path)."""
    import psutil

    try:
        process = psutil.Process(pid)
        if Path(process.exe()).name in {"iag_early_load_target.exe", "iag_early_load_target_mt.exe",
                                        "iag_early_load_target_mt_tp.exe"}:
            process.kill()
            process.wait(10)
    except psutil.NoSuchProcess:
        pass


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    # Isolate TEMP/TMP per test so neither the stand-in test runtime nor the
    # production-runtime rejection test can ever write to the user's real %TEMP%.
    test_temp = tmp_path / "temp"
    test_temp.mkdir()
    monkeypatch.setenv("TEMP", str(test_temp))
    monkeypatch.setenv("TMP", str(test_temp))
    world = ModWorld(tmp_path / "world")
    world.local_mod("a", "A")
    game = tmp_path / "game"
    game.mkdir()
    exe = game / "iag_early_load_target.exe"
    shutil.copy2(BUILD / "iag_early_load_target.exe", exe)
    runtime = tmp_path / "runtime" / PROFILE
    runtime.mkdir(parents=True)
    shutil.copy2(BUILD / "iag_stellaris_native_runtime_loader.exe", runtime / "iag_stellaris_native_runtime_loader.exe")
    shutil.copy2(BUILD / "iag_early_load_test_runtime.dll", runtime / "iag_stellaris_native_runtime.dll")
    write_manifest(runtime / "native_pe_manifest.json", exe)
    playsets = PlaysetService(tmp_path / "data" / "mods", lambda: ModEnvironment(world.user, (), "4.5.4"))
    playset = playsets.create({"name": "P", "mods": ["local:a.mod"]})
    launched = []
    yield {"world": world, "paths": LaunchPaths(exe, runtime.parent), "playsets": playsets, "playset_id": playset["playset_id"],
           "orchestrator": LaunchOrchestrator(StandInHost(), playsets, tmp_path / "data" / "launch"),
           "report": tmp_path / "target-report.txt", "launched": launched, "tmp": tmp_path, "temp": test_temp}
    for pid in launched:
        terminate(pid)


def run(s, *, plain=False, mode="normal"):
    seal_edition(s["paths"].runtime_dir / PROFILE)
    outcome = s["orchestrator"].launch(s["paths"], playset_id=s["playset_id"], plain=plain,
                                       game_args=("--mode", mode, "--report", str(s["report"])))
    if outcome.get("process", {}).get("pid"):
        s["launched"].append(outcome["process"]["pid"])
    return outcome


def test_real_early_load_reaches_a_native_session_with_a_verified_pipe(stand_in):
    outcome = run(stand_in)
    assert (outcome["status"], outcome["reason_code"]) == ("launched", None), outcome
    result = outcome["loader_result"]
    assert result["runtime_ready"] is True and result["early_load_stage"] == "ready"
    pid, ticks = outcome["process"]["pid"], outcome["process"]["process_creation_time"]
    assert outcome["pipe"] == TEST_PIPE
    guard = raw_guard(TEST_PIPE)
    assert (guard["process_id"], guard["process_start_ticks"], guard["installed"], guard["sticky_locked"]) == (pid, ticks, True, False)
    assert StandInHost().process_start_ticks(pid) == ticks
    written = json.loads((stand_in["world"].user / "dlc_load.json").read_text(encoding="utf-8"))
    assert written["enabled_mods"] == ["mod/a.mod"] and outcome["dlc_load_intact_after_launch"] is True
    terminate(pid)
    report = read_report(stand_in["report"])
    assert "entry runtime_loaded=1 runtime_status=ready" in report and "status={" in report


def test_identity_mismatch_found_by_the_loader_creates_no_process(stand_in):
    write_manifest(stand_in["paths"].runtime_dir / PROFILE / PE_MANIFEST, stand_in["paths"].game_exe, timestamp="0x1")  # size and SHA still match
    outcome = run(stand_in)
    assert (outcome["status"], outcome["reason_code"], outcome["loader_exit_code"]) == ("not_launched", "unsupported_game_version", 10)
    assert outcome["loader_result"]["process_created"] is False and not stand_in["report"].exists()


def test_production_runtime_on_the_stand_in_fails_early_load_and_is_terminated(stand_in):
    shutil.copy2(BUILD / "iag_stellaris_native_runtime.dll", stand_in["paths"].runtime_dir / PROFILE / RUNTIME_DLL)
    outcome = run(stand_in)
    assert (outcome["status"], outcome["reason_code"], outcome["loader_exit_code"]) == ("not_launched", "early_load_failed", 20)
    assert outcome["loader_result"]["process_terminated"] is True and not stand_in["report"].exists()
    assert "unsupported_windows_stellaris_build" in outcome["detail"]


def test_runtime_without_bootstrap_export_is_runtime_missing(stand_in):
    shutil.copy2(BUILD / "iag_early_load_test_peer.dll", stand_in["paths"].runtime_dir / PROFILE / RUNTIME_DLL)
    outcome = run(stand_in)
    assert (outcome["status"], outcome["reason_code"], outcome["loader_exit_code"]) == ("not_launched", "runtime_missing", 2)
    assert outcome["detail"] == "runtime_bootstrap_export_missing"


def test_plain_launch_of_an_unsupported_build_runs_without_the_runtime(stand_in):
    write_manifest(stand_in["paths"].runtime_dir / PROFILE / PE_MANIFEST, stand_in["paths"].game_exe, sha="0" * 64)
    outcome = run(stand_in, plain=True, mode="plain")
    assert (outcome["status"], outcome["reason_code"]) == ("launched_plain", "unsupported_game_version"), outcome
    report = read_report(stand_in["report"])
    assert "done" in report and "runtime_loaded=0" in report


def test_process_creation_failure_is_launch_failed(stand_in):
    bogus = stand_in["paths"].game_exe.with_name("not_a_program.exe")
    bogus.write_bytes(b"this is not a PE image")
    paths = LaunchPaths(bogus, stand_in["paths"].runtime_dir)
    outcome = stand_in["orchestrator"].launch(paths, playset_id=stand_in["playset_id"], plain=True)
    assert (outcome["status"], outcome["reason_code"], outcome["loader_exit_code"]) == ("not_launched", "launch_failed", 30)
    assert outcome["detail"].startswith("create_process_failed:")


HELPER = r"""
import ctypes, json, subprocess, sys
from ctypes import wintypes
from iag.platform.launch import lifetime_plan
from iag.platform.launch_host import SystemLaunchHost
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateJobObjectW.restype = wintypes.HANDLE
k.CreateJobObjectW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
k.GetCurrentProcess.restype = wintypes.HANDLE
k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
job = k.CreateJobObjectW(None, None)
class BASIC(ctypes.Structure):
    _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t),
                ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]
class EXTENDED(ctypes.Structure):
    _fields_ = [("basic", BASIC), ("io", ctypes.c_uint64 * 6), ("p1", ctypes.c_size_t), ("p2", ctypes.c_size_t),
                ("p3", ctypes.c_size_t), ("p4", ctypes.c_size_t)]
info = EXTENDED()
info.basic.LimitFlags = int(sys.argv[3])
assert k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)), ctypes.get_last_error()
assert k.AssignProcessToJobObject(job, k.GetCurrentProcess()), ctypes.get_last_error()
argv = json.loads(sys.argv[1])
if sys.argv[2] == "ogas":  # the production decision, made inside the job
    plan = lifetime_plan(SystemLaunchHost())
    print(json.dumps(plan))
    if plan["ok"]:
        SystemLaunchHost().run_loader(argv, timeout=120, breakaway=plan["breakaway"])
else:  # the same window flag as OGAS, but no breakaway: the loader stays in the job
    subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, creationflags=0x08000000)
"""


KILL, BREAKAWAY, SILENT = 0x2000, 0x800, 0x1000


@pytest.mark.parametrize("flags, way, survives", [
    (KILL | BREAKAWAY, "ogas", True),         # Electron/libuv
    (KILL | SILENT, "ogas", True),
    (0, "ogas", True),                        # a job that does not kill on close
    (KILL | BREAKAWAY, "inherit_job", False), # control: staying in the job ends the game with OGAS
])
def test_game_survives_ogas_exit_from_a_kill_on_close_job(stand_in, flags, way, survives):
    paths, result = stand_in["paths"], stand_in["tmp"] / f"{way}-{flags}.json"
    argv = [str(paths.runtime_dir / PROFILE / LOADER_EXE), "launch", "--game", str(paths.game_exe), "--runtime", str(paths.runtime_dir / PROFILE / RUNTIME_DLL),
            "--manifest", str(paths.runtime_dir / PROFILE / PE_MANIFEST), "--result", str(result), "--arg", "--mode", "--arg", "normal",
            "--arg", "--report", "--arg", str(stand_in["report"])]
    helper = run_helper(argv, way, flags)
    launched = json.loads(result.read_text(encoding="utf-8"))
    assert launched["status"] == "launched"
    stand_in["launched"].append(launched["pid"])
    time.sleep(1.0)  # the helper (the "backend") has exited and its job handle is closed
    alive = StandInHost().process_start_ticks(launched["pid"]) == launched["process_creation_time"]
    assert alive is survives


def run_helper(argv, way, flags):
    helper = subprocess.run([sys.executable, "-c", HELPER, json.dumps(argv), way, str(flags)], capture_output=True,
                            text=True, timeout=180, env=os.environ.copy())
    assert helper.returncode == 0, helper.stderr
    return helper


def test_job_that_would_end_the_game_and_forbids_breakaway_starts_no_loader(stand_in):
    # The job Fable's shell runs in: CREATE_BREAKAWAY_FROM_JOB is refused there (WinError 5),
    # and launching inside it would end the game with OGAS.  OGAS refuses before the loader.
    paths, result = stand_in["paths"], stand_in["tmp"] / "refused.json"
    argv = [str(paths.runtime_dir / PROFILE / LOADER_EXE), "launch", "--game", str(paths.game_exe), "--runtime", str(paths.runtime_dir / PROFILE / RUNTIME_DLL),
            "--manifest", str(paths.runtime_dir / PROFILE / PE_MANIFEST), "--result", str(result)]
    plan = json.loads(run_helper(argv, "ogas", KILL).stdout.strip().splitlines()[-1])
    assert plan["ok"] is False and plan["job"]["kill_on_job_close"] and not plan["job"]["breakaway_ok"]
    assert not result.exists()


def test_restarted_ogas_rebinds_only_the_live_early_loaded_stand_in(stand_in, tmp_path):
    world, paths = stand_in["world"], stand_in["paths"]
    data = tmp_path / "platform"

    def service():
        s = PlatformService(data, launch_host=StandInHost(), guard_probe=raw_guard)
        s.save_settings({"mod_user_data_dir": str(world.user), "game_executable": str(paths.game_exe),
                         "native_runtime_dir": str(paths.runtime_dir), "game_version": "4.5.4"})
        return s

    first = service()
    first.connect_game = lambda: {"runtime": "stand-in"}
    first._game_arguments = lambda _paths: ("--mode", "normal", "--report", str(stand_in["report"]))
    playset = first.playsets.create({"name": "P", "mods": ["local:a.mod"]})
    try:
        outcome = first._run_launch(first.launch_paths(), playset["playset_id"], False, first._game_arguments(None))
        stand_in["launched"].append(outcome["process"]["pid"])
        assert outcome["status"] == "launched", outcome
    finally:
        first.close()
    second = service()
    try:
        assert second.resume_launched_session()["state"] == "resumed_native"
        assert second.planning_mode()["mode"] == "native" and second.settings()["native_endpoint"] == TEST_PIPE
    finally:
        second.close()
    terminate(outcome["process"]["pid"])
    third = service()
    try:
        assert third.resume_launched_session()["state"] == "game_exited"
        assert third.planning_mode()["mode"] == "native" and third._session_launch is None
    finally:
        third.close()


def test_early_load_succeeds_with_spaces_and_non_ascii_paths(stand_in, tmp_path):
    game_dir = tmp_path / "Program Files (x86)" / "测试 游戏"
    rt_dir = tmp_path / "Program Files" / "OGAS Alpha 测试 αβγ" / "native runtime"
    game_dir.mkdir(parents=True)
    rt_dir /= PROFILE
    rt_dir.mkdir(parents=True)
    exe = game_dir / "iag_early_load_target.exe"
    shutil.copy2(BUILD / "iag_early_load_target.exe", exe)
    shutil.copy2(BUILD / "iag_stellaris_native_runtime_loader.exe", rt_dir / "iag_stellaris_native_runtime_loader.exe")
    shutil.copy2(BUILD / "iag_early_load_test_runtime.dll", rt_dir / "iag_stellaris_native_runtime.dll")
    write_manifest(rt_dir / "native_pe_manifest.json", exe)
    report = tmp_path / "unicode report 测试.txt"
    outcome = stand_in["orchestrator"].launch(
        LaunchPaths(exe, rt_dir.parent),
        playset_id=stand_in["playset_id"],
        game_args=("--mode", "normal", "--report", str(report)),
    )
    assert (outcome["status"], outcome["reason_code"]) == ("launched", None), outcome
    pid, ticks = outcome["process"]["pid"], outcome["process"]["process_creation_time"]
    stand_in["launched"].append(pid)
    guard = raw_guard(TEST_PIPE)
    assert (guard["process_id"], guard["process_start_ticks"], guard["installed"], guard["sticky_locked"]) == (pid, ticks, True, False)
    terminate(pid)
    text = read_report(report)
    assert "entry runtime_loaded=1 runtime_status=ready" in text


def test_early_load_succeeds_on_static_crt_dynamic_tls_target_and_clears_dll_dir(stand_in, tmp_path):
    # Mirrors stellaris.exe 4.5.4 (/MT static CRT + .CRT$XLD dynamic thread_local)
    # launched from a PyInstaller backend that set SetDllDirectoryW(_internal).
    game_dir = tmp_path / "Program Files (x86)" / "Static CRT Game"
    game_dir.mkdir(parents=True)
    exe = game_dir / "iag_early_load_target_mt.exe"
    shutil.copy2(BUILD / "iag_early_load_target_mt.exe", exe)
    rt_dir = tmp_path / "Program Files" / "OGAS Alpha" / "native_runtime"
    rt_dir /= PROFILE
    rt_dir.mkdir(parents=True)
    shutil.copy2(BUILD / "iag_stellaris_native_runtime_loader.exe", rt_dir / "iag_stellaris_native_runtime_loader.exe")
    shutil.copy2(BUILD / "iag_early_load_test_runtime.dll", rt_dir / "iag_stellaris_native_runtime.dll")
    write_manifest(rt_dir / "native_pe_manifest.json", exe)
    report = tmp_path / "mt-report.txt"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetDllDirectoryW.argtypes = (ctypes.c_wchar_p,)
    assert kernel32.SetDllDirectoryW(str(tmp_path)) != 0
    try:
        outcome = stand_in["orchestrator"].launch(
            LaunchPaths(exe, rt_dir.parent),
            playset_id=stand_in["playset_id"],
            game_args=("--mode", "normal", "--report", str(report)),
        )
    finally:
        kernel32.SetDllDirectoryW(None)
    assert (outcome["status"], outcome["reason_code"]) == ("launched", None), outcome
    pid, ticks = outcome["process"]["pid"], outcome["process"]["process_creation_time"]
    stand_in["launched"].append(pid)
    guard = raw_guard(TEST_PIPE)
    assert (guard["process_id"], guard["process_start_ticks"], guard["installed"], guard["sticky_locked"]) == (pid, ticks, True, False)
    terminate(pid)
    text = read_report(report)
    assert "entry runtime_loaded=1 runtime_status=ready" in text
    assert "dll_dir []" in text
    assert "mt_tls main=63 worker=63" in text


def test_remote_load_library_failure_reports_target_last_error(stand_in):
    shutil.copy2(BUILD / "iag_early_load_failing_dll.dll", stand_in["paths"].runtime_dir / PROFILE / RUNTIME_DLL)
    outcome = run(stand_in)
    assert (outcome["status"], outcome["reason_code"], outcome["loader_exit_code"]) == ("not_launched", "early_load_failed", 20)
    assert outcome["loader_result"]["process_terminated"] is True and not stand_in["report"].exists()
    assert outcome["detail"] == "runtime_load_failed:load_library_failed:1114"


def test_early_load_mt_with_threadpool_peer_has_zero_faults(stand_in, tmp_path):
    # Regression for T-045: /MT + dynamic thread_local target importing a DLL that arms a
    # 5 ms TppPoolpGlobalPool timer in DllMain(DLL_PROCESS_ATTACH). Post-CRT-init parking
    # eliminates the ntdll!RtlpWaitOnCriticalSection 0xC0000005 fault during early load.
    game_dir = tmp_path / "tp-peer-game"
    game_dir.mkdir(parents=True)
    exe = game_dir / "iag_early_load_target_mt_tp.exe"
    shutil.copy2(BUILD / "iag_early_load_target_mt_tp.exe", exe)
    shutil.copy2(BUILD / "iag_early_load_tp_peer.dll", game_dir / "iag_early_load_tp_peer.dll")
    rt_dir = tmp_path / "tp-peer-runtime"
    rt_dir /= PROFILE
    rt_dir.mkdir(parents=True)
    shutil.copy2(BUILD / "iag_stellaris_native_runtime_loader.exe", rt_dir / "iag_stellaris_native_runtime_loader.exe")
    shutil.copy2(BUILD / "iag_early_load_test_runtime.dll", rt_dir / "iag_stellaris_native_runtime.dll")
    write_manifest(rt_dir / "native_pe_manifest.json", exe)
    report = tmp_path / "mt-tp-report.txt"
    outcome = stand_in["orchestrator"].launch(
        LaunchPaths(exe, rt_dir.parent),
        playset_id=stand_in["playset_id"],
        game_args=("--mode", "normal", "--report", str(report)),
    )
    assert (outcome["status"], outcome["reason_code"]) == ("launched", None), outcome
    loader_result = outcome["loader_result"]
    assert loader_result["early_load_park_mode"] == "post_crt_init"
    assert loader_result["early_load_faults"] == 0
    assert loader_result["early_load_fault_detail"] is None
    pid, ticks = outcome["process"]["pid"], outcome["process"]["process_creation_time"]
    stand_in["launched"].append(pid)
    guard = raw_guard(TEST_PIPE)
    assert (guard["process_id"], guard["process_start_ticks"], guard["installed"], guard["sticky_locked"]) == (pid, ticks, True, False)
    terminate(pid)
    text = read_report(report)
    assert "entry runtime_loaded=1 runtime_status=ready" in text
    assert "mt_tls main=63 worker=63" in text
    assert "tp_peer fired=1 " in text


def test_stand_in_runtime_logs_separately_and_never_touches_production_log(stand_in):
    real_prod_log = REAL_USER_TEMP / PROD_LOG_FILENAME
    before_stat = (real_prod_log.stat().st_mtime_ns, real_prod_log.stat().st_size) if real_prod_log.exists() else None
    outcome = run(stand_in)
    assert (outcome["status"], outcome["reason_code"]) == ("launched", None), outcome
    terminate(outcome["process"]["pid"])
    test_log = stand_in["temp"] / TEST_LOG_FILENAME
    assert test_log.is_file()
    assert "runtime ready" in test_log.read_text(encoding="utf-8", errors="replace")
    assert not (stand_in["temp"] / PROD_LOG_FILENAME).exists()
    after_stat = (real_prod_log.stat().st_mtime_ns, real_prod_log.stat().st_size) if real_prod_log.exists() else None
    assert after_stat == before_stat
