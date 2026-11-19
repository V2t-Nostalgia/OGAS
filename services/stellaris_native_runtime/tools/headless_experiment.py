#!/usr/bin/env python3
"""Launch/control one isolated exact-build Stellar Headless experiment.

This is process/evidence plumbing. Native commands use OGAS's existing client,
providers, Builder and game-thread queue; no command implementation lives here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import socket
import subprocess
import time
import zipfile

SHA256 = "1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b"
BUILD_ID = "121ecb516cbc5f1d39917fbcc36620534384e2c2"
EXACT_BUILDS = {
    "4.5.2": (SHA256, BUILD_ID),
    "4.5.4": (
        "a34b6c817c70214462180498aef9be0276740b8600c8114229db6e52368e1068",
        "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46",
    ),
}


def verify_game_identity(binary, version):
    expected_sha, expected_build = EXACT_BUILDS[version]
    actual = sha256(binary)
    notes = subprocess.check_output(["readelf", "-n", str(binary)], text=True)
    if actual != expected_sha or f"Build ID: {expected_build}" not in notes:
        raise RuntimeError(f"Exact Stellaris {version} binary identity mismatch")
    return actual, expected_build


def manifest_game_version(manifest):
    identity = (manifest["game_sha256"], manifest["build_id"])
    matches = [version for version, expected in EXACT_BUILDS.items() if identity == expected]
    if len(matches) != 1 or manifest.get("game_version", matches[0]) != matches[0]:
        raise ValueError("Session manifest does not identify one supported exact ELF")
    return matches[0]


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identity(pid):
    stat = Path(f"/proc/{pid}/stat").read_text()
    return {"pid": pid, "start_ticks": int(stat[stat.rfind(")") + 2:].split()[19]),
            "exe": str(Path(f"/proc/{pid}/exe").resolve(strict=True))}


def check_process(expected):
    if identity(expected["pid"]) != expected:
        raise RuntimeError("PID identity changed; refusing to operate")


def write_new(path, value):
    serialized = json.dumps(value, indent=2) + "\n"
    with Path(path).open("x", encoding="utf-8") as out:
        out.write(serialized)


def start(args, *, game_version="4.5.2"):
    if getattr(args, "capture_command_bodies", False) and not getattr(args, "probe_library", None):
        raise ValueError("Command body capture requires an explicit exact-build probe library")
    if getattr(args, "serialized_body_research", False) and not args.runtime_library:
        raise ValueError("Serialized body research requires an explicit Runtime library")
    if not 1 <= args.port <= 65535:
        raise ValueError("A fixed TCP port between 1 and 65535 is required")
    game = args.game.resolve(strict=True)
    binary = game / "stellaris"
    version = game_version
    actual, build_id = verify_game_identity(binary, version)
    # Check availability before starting a process; Headless binds this on loopback.
    with socket.socket() as port_check:
        # Match the real listener: a stopped scenario can leave TIME_WAIT
        # connections, which must not look like another active engine.
        port_check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        port_check.bind(("127.0.0.1", args.port))
    run = args.run_dir.resolve()
    run.mkdir(parents=True, exist_ok=False)
    home = run / "home"
    steam_client = getattr(args, "steam_client_library", None)
    support_libraries = {}
    if steam_client is not None:
        # Only the redistributable library, never account/login data or services.
        target = home / ".steam/sdk64/steamclient.so"
        target.parent.mkdir(parents=True)
        shutil.copy2(steam_client.resolve(strict=True), target)
        support_libraries[str(target)] = sha256(target)
    userdir = home / ".local/share/Paradox Interactive/Stellaris"
    (userdir / "save games/headless").mkdir(parents=True)
    for name in ("config", "cache", "xdg-runtime", "libraries", "saves"):
        (run / name).mkdir(mode=0o700)
    settings = '''language="l_english"
autosave=0
graphics={size={x=800 y=600} fullScreen=no borderless=no renderer=2 vsync=no multi_sampling=0}
galaxy_config_sp={template="tiny" shape="elliptical" num_empires=3 num_advanced_empires=0 num_fallen_empires=0 num_marauder_empires=0}
'''
    (userdir / "settings.txt").write_text(settings)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "HOME": str(home), "XDG_CONFIG_HOME": str(run / "config"),
           "XDG_DATA_HOME": str(home / ".local/share"), "XDG_CACHE_HOME": str(run / "cache"),
           "XDG_RUNTIME_DIR": str(run / "xdg-runtime"), "LIBGL_ALWAYS_SOFTWARE": "1",
           "LP_NUM_THREADS": "2", "SDL_AUDIODRIVER": "dummy",
           "MESA_SHADER_CACHE_DIR": str(run / "cache/mesa"),
           "HEADLESS_MODE": "view", "HEADLESS_TIMEOUT": str(args.timeout),
           "HEADLESS_LISTEN": f"127.0.0.1:{args.port}",
           "HEADLESS_LOG": str(run / "headless.log"),
           "IAG_NATIVE_RUNTIME_SOCKET": str(run / "runtime.sock"),
           "IAG_NATIVE_RUNTIME_LOG": str(run / "runtime.log")}
    if getattr(args, "serialized_body_research", False):
        env["IAG_NATIVE_RUNTIME_BODY_RESEARCH"] = "1"
    if len(env["IAG_NATIVE_RUNTIME_SOCKET"].encode()) >= 108:
        raise ValueError("Run directory is too long for the Unix socket")
    if getattr(args, "probe_library", None):
        env["IAG_COMMAND_PROBE_LOG"] = str(run / "commands.jsonl")
        env["IAG_COMMAND_PROBE_ROTATE_BYTES"] = str(16 * 1024 * 1024)
        env["IAG_COMMAND_PROBE_ROTATE_SECONDS"] = "300"
        if getattr(args, "capture_command_bodies", False):
            env["IAG_COMMAND_PROBE_CAPTURE_BODIES"] = "1"
    libraries = []
    for source, name in ((args.headless_library, "headless.so"),
                         (args.runtime_library, "ogas.so"),
                         (getattr(args, "probe_library", None), "command-probe.so")):
        if source is not None:
            target = run / "libraries" / name
            shutil.copy2(source.resolve(strict=True), target)
            libraries.append(str(target))
    env["LD_PRELOAD"] = ":".join(libraries)
    if args.save:
        with zipfile.ZipFile(args.save) as archive:
            meta = archive.read("meta").decode("utf-8-sig")
        match = re.search(r"required_dlcs\s*=\s*\{(.*?)\}", meta, re.S)
        env["HEADLESS_DLCS"] = ";".join(re.findall(r'"([^"\n]+)"', match[1])) if match else ""
        shutil.copy2(args.save, userdir / "save games/headless/input.sav")
        env["HEADLESS_SAVE"] = "save games/headless/input.sav"
        save_hash = sha256(args.save)
    elif not getattr(args, "menu_only", False):
        env.update(HEADLESS_NEWGAME="1", HEADLESS_NG_EMPIRE="humans1_1",
                   HEADLESS_NG_RANDOM="0:0", HEADLESS_NG_DAY0="day0.gamestate")
        save_hash = None
    else:
        save_hash = None
    begin = time.time()
    read_fd, write_fd = os.pipe()
    xvfb = process = None
    try:
        with (run / "xvfb.log").open("xb") as log:
            xvfb = subprocess.Popen(["Xvfb", "-displayfd", str(write_fd), "-screen", "0",
                                     "800x600x24", "+extension", "GLX", "-nolisten", "tcp"],
                                    pass_fds=(write_fd,), stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT,
                                    env={key: env[key] for key in
                                         ("PATH", "LANG", "HOME", "XDG_RUNTIME_DIR")},
                                    start_new_session=True)
        os.close(write_fd)
        write_fd = None
        if not select.select([read_fd], [], [], 15)[0]:
            raise RuntimeError("Xvfb did not allocate a display")
        display = os.read(read_fd, 64).decode().strip()
        if not display.isdecimal():
            raise RuntimeError("Xvfb did not return a display number")
        env["DISPLAY"] = ":" + display
        argv = [str(binary), "-loadrandomseed", "-threads=1"]
        with (run / "game.log").open("xb") as log:
            process = subprocess.Popen(argv, cwd=game, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT,
                                       # This standalone launcher has no threads. Set niceness
                                       # before exec without preloading the libraries into nice.
                                       preexec_fn=lambda: os.nice(10),
                                       start_new_session=True)
        # Record only the actual game executable identity.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Game exited during startup: {process.returncode}")
            if Path(f"/proc/{process.pid}/exe").resolve() == binary:
                break
            time.sleep(.02)
        process_identity = identity(process.pid)
        if process_identity["exe"] != str(binary):
            raise RuntimeError("Game exec was not observed")
        manifest = {"game": process_identity, "xvfb": identity(xvfb.pid),
                    "started_unix": begin, "game_sha256": actual, "build_id": build_id,
                    "game_version": version,
                    "save_sha256": save_hash, "port": args.port, "argv": argv, "nice_increment": 10,
                    "environment": env, "libraries": {p: sha256(p) for p in libraries},
                    "support_libraries": support_libraries}
        write_new(run / "session.json", manifest)
        print(json.dumps(manifest, indent=2))
    except BaseException:
        for child in (process, xvfb):
            if child is not None:
                if child.poll() is None:
                    child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
        raise
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


def command(args):
    session = json.loads((args.run_dir / "session.json").read_text())
    check_process(session["game"])
    if "\n" in args.command or "\r" in args.command:
        raise ValueError("One protocol command per invocation")
    payload = (args.command + "\n").encode()
    if not args.command or len(payload) > 1023:
        raise ValueError("Command must fit Headless's 1024-byte line buffer")
    started = time.time()
    receipt = {"pid": session["game"]["pid"], "command": args.command,
               "started_unix": started}
    try:
        with socket.create_connection(("127.0.0.1", session["port"]), timeout=args.timeout) as sock:
            sock.sendall(payload)
            with sock.makefile("rb") as stream:
                response = stream.readline(65536)
        if len(response) >= 65536:
            raise RuntimeError("Headless response exceeded the size limit")
        if not response.endswith(b"\n"):
            raise RuntimeError("Headless returned an incomplete response")
        receipt["reply"] = response.decode().rstrip("\r\n")
    except Exception as error:
        receipt["transport_error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        receipt["elapsed_seconds"] = time.time() - started
        write_new(args.run_dir / f"control-{time.time_ns()}.json", receipt)
    print(json.dumps(receipt, indent=2))
    if receipt["reply"] != "ok" and not receipt["reply"].startswith("ok "):
        raise RuntimeError("Headless command did not succeed; receipt preserved")
    return receipt


def stop(args):
    session = json.loads((args.run_dir / "session.json").read_text())
    live = []
    for name in ("game", "xvfb"):
        expected = session[name]
        try:
            check_process(expected)
        except FileNotFoundError:
            continue
        live.append(expected)
    for expected in live:
        check_process(expected)
        # Only the exact owned process; no process-name or process-group lookup.
        os.kill(expected["pid"], signal.SIGTERM)
    print("SIGTERM sent to verified experiment PIDs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="operation", required=True)
    launch = subs.add_parser("start")
    launch.add_argument("--game", type=Path, required=True)
    launch.add_argument("--game-version", choices=tuple(EXACT_BUILDS), default="4.5.2",
                        help="Select the exact ELF identity; libraries must match this build")
    launch.add_argument("--headless-library", type=Path, required=True)
    launch.add_argument("--runtime-library", type=Path)
    launch.add_argument("--steam-client-library", type=Path,
                        help="Optional existing redistributable library; copies no account data")
    launch.add_argument("--probe-library", type=Path, help="Exact-build passive Session/Execute capture")
    launch.add_argument("--capture-command-bodies", action="store_true",
                        help="Opt in to bounded native Writer-body capture in a supporting probe")
    launch.add_argument("--serialized-body-research", action="store_true",
                        help="Arm a supporting Runtime's non-submitting Reader research endpoint")
    launch.add_argument("--save", type=Path, help="Omit to create a tiny vanilla galaxy")
    launch.add_argument("--menu-only", action="store_true", help="Disposable multiplayer fixture: do not start or load a world")
    launch.add_argument("--port", type=int, required=True)
    launch.add_argument("--timeout", type=int, default=3600)
    launch.set_defaults(func=lambda args: start(args, game_version=args.game_version))
    control = subs.add_parser("command")
    control.add_argument("command")
    control.add_argument("--timeout", type=float, default=60)
    control.set_defaults(func=command)
    halt = subs.add_parser("stop")
    halt.set_defaults(func=stop)
    for sub in (launch, control, halt):
        sub.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
