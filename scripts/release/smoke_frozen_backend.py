#!/usr/bin/env python3
"""Exercise a PyInstaller backend beyond health: military and rule services."""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


class SmokeError(RuntimeError):
    pass


def call(base: str, token: str, path: str, *, method: str = "GET", body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def start_backend(executable: Path, data_dir: Path) -> tuple[subprocess.Popen[str], str, str]:
    environment = os.environ.copy()
    # The frozen smoke must prove the parser is self-contained. Keep only the
    # Windows system directory on PATH so a dotnet executable cannot be found.
    if os.name == "nt":
        environment["PATH"] = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
    else:
        environment["PATH"] = "/usr/bin:/bin"
    environment.pop("IAG_CWTOOLS_BRIDGE", None)
    environment.pop("IAG_PROJECT_ROOT", None)
    process = subprocess.Popen(
        [str(executable), "--data-dir", str(data_dir), "--port", "0", "--no-scheduler"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines: queue.Queue[str] = queue.Queue()

    def read_stdout():
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)

    threading.Thread(target=read_stdout, daemon=True).start()
    deadline = time.monotonic() + 30
    ready = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            stderr = process.stderr.read() if process.stderr else ""
            raise SmokeError(f"Frozen backend exited before readiness: {stderr[-2000:]}")
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if candidate.get("event") == "ready":
            ready = candidate
            break
    if ready is None:
        raise SmokeError("Frozen backend did not emit readiness JSON")
    token = str(ready["token"])
    return process, f"http://127.0.0.1:{int(ready['port'])}", token


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", type=Path, required=True)
    arguments = parser.parse_args()
    backend = arguments.backend.resolve()
    if not backend.is_file():
        raise SmokeError(f"Backend executable is missing: {backend}")
    with tempfile.TemporaryDirectory(prefix="ogas-frozen-smoke-") as temporary:
        root = Path(temporary)
        game = root / "game"
        rules = game / "common" / "game_rules"
        rules.mkdir(parents=True)
        (rules / "base.txt").write_text("alpha={always=no}\nfrozen_smoke={always=yes}\n", encoding="utf-8")
        process, base, token = start_backend(backend, root / "data")
        try:
            status, document = call(base, token, "/api/platform/status")
            if status != 200 or document.get("version") is None:
                raise SmokeError(f"Status failed: {status} {document}")
            status, empire = call(
                base,
                token,
                "/api/platform/empires",
                method="POST",
                body={"country_id": 0, "name": "Frozen Smoke", "enabled": True},
            )
            if status != 200:
                raise SmokeError(f"Empire registration failed: {status} {empire}")
            status, military = call(base, token, "/api/platform/military/0")
            if status != 200 or not isinstance(military.get("operations"), list) or "map" not in military:
                raise SmokeError(f"Military status failed: {status} {military}")
            status, create_error = call(
                base,
                token,
                "/api/platform/military/0",
                method="POST",
                body={
                    "operation": "create_group",
                    "group_id": "frozen-smoke-group",
                    "role": "ASSAULT",
                    "flagship_fleet_id": 1,
                    "member_fleet_ids": [],
                    "formation_level": 2,
                    "anchor_system_id": 1,
                    "allow_emergency_reserve": False,
                },
            )
            message = str(create_error.get("error", create_error))
            if status not in {400, 503}:
                raise SmokeError(f"Military create unexpectedly succeeded without an observation: {status} {create_error}")
            if any(name in message for name in ("ModuleNotFound", "ImportError", "No module named")):
                raise SmokeError(f"Military create failed because of a frozen import error: {message}")
            status, settings = call(
                base,
                token,
                "/api/platform/settings",
                method="POST",
                body={
                    "session_id": "frozen-smoke",
                    "game_root": str(game),
                    "game_version": "4.5.2",
                    "enabled_mods": [],
                    "rules": {"read_launcher_order": False},
                },
            )
            if status != 200:
                raise SmokeError(f"Rules settings failed: {status} {settings}")
            status, query = call(
                base,
                token,
                "/api/platform/rules/query",
                method="POST",
                body={"query": "alpha", "limit": 10},
            )
            if status != 200 or not query.get("results"):
                raise SmokeError(f"CWTools rule query failed: {status} {query}")
            package = query.get("package", {})
            if package.get("status") != "ready":
                raise SmokeError(f"Rules package is not ready: {package}")
            print(
                json.dumps(
                    {
                        "status": "passed",
                        "military_status_operations": len(military["operations"]),
                        "military_create_domain_error": message[:240],
                        "rule_results": len(query["results"]),
                        "rule_parser": package.get("parser_identity") or package.get("parser"),
                        "backend_bytes": backend.stat().st_size,
                    },
                    ensure_ascii=False,
                )
            )
            call(base, token, "/api/platform/shutdown", method="POST", body={})
        finally:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
