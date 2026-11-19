"""Launch the authenticated local OGAS platform backend."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from iag.platform import bridge as bridge_module
from iag.platform.service import ROLES, PlatformService, public_value
from iag.platform.ui_messages import error_message


def make_server(service: PlatformService, *, port: int = 0, token: str | None = None):
    access_token = token or secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        server_version = "OGAS"
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            # Request paths can contain private game context; desktop retains structured jobs instead.
            pass

        def _send(self, status, value):
            if status >= 400 and isinstance(value, dict) and isinstance(value.get("error"), str):
                descriptor = error_message(value["error"])
                if descriptor:
                    value = {**value, "error_message": descriptor}
            body = json.dumps(
                public_value(value), ensure_ascii=False, allow_nan=False
            ).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _handle(self, method):
            authorization = self.headers.get("Authorization", "")
            if not hmac.compare_digest(authorization, "Bearer " + access_token):
                self._send(401, {"error": "Authentication required."})
                return
            url = urlsplit(self.path)
            if not url.path.startswith("/api/platform/"):
                self._send(404, {"error": "Unknown route."})
                return
            parts = url.path.removeprefix("/api/platform/").strip("/").split("/")
            query = parse_qs(url.query)
            try:
                body = {}
                if method == "POST":
                    size = int(self.headers.get("Content-Length", "0"))
                    if size < 0 or size > 2 * 1024 * 1024:
                        self._send(413, {"error": "Request body is too large."})
                        return
                    body = json.loads(self.rfile.read(size)) if size else {}
                    if not isinstance(body, dict):
                        raise ValueError("Request must be a JSON object.")
                result = self.route(method, parts, query, body)
                self._send(200, result)
            except KeyError as error:
                self._send(400, {"error": "Missing or unknown field: " + str(error)})
            except (ValueError, TypeError, PermissionError) as error:
                self._send(400, {"error": str(error)})
            except Exception as error:  # noqa: BLE001 - authenticated API error boundary
                self._send(503, {"error": str(error), "type": type(error).__name__})

        def route(self, method, parts, query, body):
            route = parts[0]
            bridge = service.bridge
            if method == "GET" and route in {"status", "health"}:
                return service.status()
            if route == "developer":
                if method != "GET" or len(parts) not in {2, 3} or parts[1] != "empires":
                    raise ValueError("Developer observation supports GET empires only.")
                return service.inspect_developer_empires(int(parts[2]) if len(parts) == 3 else None)
            if route == "saves" and method == "GET":
                extra = [service.settings().get("save_directory") or ""]
                extra += query.get("directory", [])
                return bridge_module.scan_saves(extra)
            if route == "identity":
                action = parts[1] if len(parts) > 1 else ""
                if method == "GET" and not action:
                    return {"identity": bridge.identity()}
                if method == "POST" and action == "inspect":
                    payload = dict(body)
                    return {"job": service.queue_job("identity_inspect", None, lambda: service.bridge.inspect(payload))}
                if method == "POST" and action == "confirm":
                    return bridge.confirm(body)
                if method == "POST" and action == "clear":
                    return bridge.clear()
            if route == "bridge" and method == "GET" and len(parts) > 1:
                if parts[1] == "overview":
                    return bridge.overview()
                if parts[1] == "galaxy":
                    return bridge.galaxy(query.get("since", [None])[0])
                if parts[1] == "executions":
                    return bridge.executions(int(query.get("limit", ["50"])[0]))
                if parts[1] == "startup":
                    return bridge.startup()
            if route == "events":
                if method == "GET" and len(parts) == 1:
                    return bridge.events(
                        int(query.get("after", ["0"])[0]),
                        int(query.get("limit", ["100"])[0]),
                    )
                if method == "POST" and len(parts) > 1 and parts[1] in {"read", "ack"}:
                    return bridge.mark(body, "read_at" if parts[1] == "read" else "acknowledged_at")
            # Private empire state is served only for the player's own empire.
            if route == "empires" and len(parts) > 2 and parts[2] in bridge_module.PRIVATE_ROUTES:
                bridge.guard_private(int(parts[1]))
            if route in {"military", "diplomacy"} and len(parts) > 1:
                bridge.guard_private(int(parts[1]))
            if route == "execution" and query.get("country_id"):
                bridge.guard_private(int(query["country_id"][0]))
            if route == "empires" and len(parts) > 2 and parts[2] == "health" and method == "GET":
                return bridge.health(int(parts[1]))
            if route in {"settings", "session"}:
                if method == "POST":
                    return service.save_settings(body)
                return (
                    service.settings()
                    if route == "settings"
                    else service.status()["session"]
                )
            if route == "empires":
                if len(parts) == 1:
                    return (
                        service.register_empire(body)
                        if method == "POST"
                        else {"empires": service.empires()}
                    )
                country = int(parts[1])
                service.require_scope(service.session_id, country)
                sub = parts[2] if len(parts) > 2 else "config"
                if sub == "config":
                    return (
                        service.save_empire_config(country, body)
                        if method == "POST"
                        else service.empire_config(country)
                    )
                if sub == "chat":
                    role_filter = query.get("role", [None])[0]
                    if role_filter is not None and role_filter not in ROLES:
                        raise ValueError(f"Unknown model role: {role_filter}.")
                    return (
                        service.chat(country, body)
                        if method == "POST"
                        else {
                            "messages": service.store.messages(
                                service.session_id,
                                country,
                                role_filter,
                            )
                        }
                    )
                if sub == "plans":
                    if method == "POST":
                        raise ValueError(
                            "Plans are submitted through the selected department's Harness."
                        )
                    return service.harness(country).inspect_empire(
                        service.session_id, str(country)
                    )
                if sub == "state":
                    return service.visible(country)
            if route == "empire_selection":
                return (
                    service.select_empires(body)
                    if method == "POST"
                    else service.empire_selection()
                )
            if route == "capabilities" and method == "GET":
                return service.executor.capabilities()
            if route == "rules" and len(parts) > 1 and parts[1] == "query":
                if method == "POST" and body.get("background") is True:
                    payload = {
                        key: value for key, value in body.items() if key != "background"
                    }
                    return {
                        "job": service.queue_job(
                            "rules_query", None, lambda: service.query_rules(payload)
                        )
                    }
                return service.query_rules(
                    body if method == "POST" else {k: v[0] for k, v in query.items()}
                )
            if route == "military" and len(parts) > 1:
                country = int(parts[1])
                return (
                    service.military_action(country, body)
                    if method == "POST"
                    else service.military_status(country)
                )
            if route == "diplomacy" and len(parts) > 1:
                country = int(parts[1])
                return (
                    service.diplomacy_action(country, body, operator=True)
                    if method == "POST"
                    else service.diplomacy_status(country)
                )
            if route == "modules":
                if method == "GET":
                    return service.modules.status()
                action = body.get("action", "install")
                if action == "install":
                    return {
                        "job": service.queue_job(
                            "module_install",
                            None,
                            lambda: service.modules.install(
                                body["module_id"], body["url"], body["sha256"]
                            ),
                        )
                    }
                if action in {"enable", "disable"}:
                    return service.modules.enable(body["module_id"], action == "enable")
                raise ValueError("Unknown module action.")
            if route == "execution" and method == "GET":
                country = query.get("country_id", [None])[0]
                if country is not None:
                    service.require_scope(service.session_id, int(country))
                return {
                    "executions": service.store.executions(
                        service.session_id, int(country) if country else None
                    )
                }
            if route == "jobs" and len(parts) > 1:
                job = service.jobs.get(parts[1])
                if job is None or (
                    job.get("session_id") != service.session_id
                    and job.get("kind") != "identity_inspect"
                ):
                    raise ValueError("Job is not present in the active game session.")
                return job
            if route == "tick" and method == "POST":
                return service.tick(run_models=bool(body.get("run_models", True)))
            if route == "reload" and method == "POST":
                return service.reload_observation()
            if route == "connect" and method == "POST":
                return {
                    "job": service.queue_job("connect_game", None, service.connect_game)
                }
            if route == "shutdown" and method == "POST":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return {"ok": True}
            raise ValueError("Unknown platform operation.")

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, access_token


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OGAS",
    )
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-scheduler", action="store_true")
    parser.add_argument("--native-play-config", type=Path)
    parser.add_argument("--developer-mode", action="store_true",
                        help="Enable authenticated read-only observation of all managed empires")
    parser.add_argument("--preflight", action="store_true",
                        help="Check configuration without binding a game or starting the scheduler")
    args = parser.parse_args()
    service = PlatformService(args.data_dir, native_play_config=args.native_play_config,
                              developer_mode=args.developer_mode)
    if args.preflight:
        try:
            print(json.dumps(service.preflight()), flush=True)
        finally:
            service.close()
        return 0
    server, token = make_server(service, port=args.port)

    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop)
    if not args.no_scheduler:
        service.start()
    print(
        json.dumps(
            {
                "event": "ready",
                "host": "127.0.0.1",
                "port": server.server_port,
                "token": token,
            }
        ),
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
