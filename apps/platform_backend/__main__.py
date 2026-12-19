"""Launch the authenticated local OGAS platform backend."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from iag.harness.intent_ledger import IntentConflict
from iag.platform import bridge as bridge_module
from iag.platform import byoa
from iag.platform.launch import EmpireDesignConflict, LaunchInProgress
from iag.platform.service import ROLES, PlatformService, public_value
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.ui_messages import error_message, tagged
from iag.stellaris.execution.broker import ReadOnlyPlanningDenied
from iag.stellaris.execution.intent_contract import IntentError
from iag.stellaris.mods import (
    LauncherImportError,
    MaterializationError,
    PlaysetConflict,
    PlaysetNotFound,
)


def make_server(service: PlatformService, *, port: int = 0, token: str | None = None, desktop_build: str | None = None):
    from iag.platform.game_diplomacy import GameDiplomacy
    from iag.platform.intent_quotes import IntentQuotePreview

    game_diplomacy = GameDiplomacy(service.bridge)
    intent_quotes = IntentQuotePreview(service)
    access_token = token or secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        server_version = "OGAS"
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            # Request paths can contain private game context; desktop retains structured jobs instead.
            pass

        def _send(self, status, value, *, max_bytes=None):
            if status >= 400 and isinstance(value, dict) and isinstance(value.get("error"), str):
                descriptor = error_message(value["error"])
                if descriptor:
                    value = {**value, "error_message": descriptor}
            body = json.dumps(
                public_value(value), ensure_ascii=False, allow_nan=False
            ).encode("utf-8")
            if max_bytes is not None and len(body) > max_bytes:
                status, body = 413, b'{"error":"response_too_large","code":"response_too_large"}'
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _byoa(self, method, url, authorization, *, management):
            # The namespace never falls through to application routes, even on an auth error.
            self.close_connection = True
            self.connection.settimeout(5)

            def payload():
                if self.headers.get("Transfer-Encoding") is not None:
                    raise byoa.BYOADenied(400, "invalid_body")
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 <= size <= byoa.MAX_BODY_BYTES:
                        raise byoa.BYOADenied(413, "request_too_large")
                    value = json.loads(self.rfile.read(size)) if size else {}
                except (ValueError, TimeoutError, RecursionError):
                    raise byoa.BYOADenied(400, "invalid_body") from None
                if not isinstance(value, dict):
                    raise byoa.BYOADenied(400, "invalid_body")
                return value

            try:
                if management:
                    if url.query:
                        raise byoa.BYOADenied(400, "unexpected_query_parameters")
                    root = next(route for route in (byoa.MANAGEMENT, byoa.REGISTRATION_API, byoa.GRANTS_API, byoa.RECEIPTS_API)
                                if url.path == route or url.path.startswith(route + "/"))
                    record_id = url.path.removeprefix(root).removeprefix("/") or None
                    body = payload() if method == "POST" else {}
                    if root == byoa.MANAGEMENT:
                        result = service.byoa.manage(method, record_id, body)
                    elif root == byoa.GRANTS_API:
                        result = service.byoa.manage_grants(method, record_id, body)
                    elif root == byoa.RECEIPTS_API:
                        result = service.byoa.manage_receipt(method, record_id)
                    else:
                        with service._lock, service.observations._lock:
                            result = service.byoa.participants.manage(method, record_id, body)
                    status = 201 if method == "POST" else 200
                else:
                    query = parse_qs(url.query, keep_blank_values=True, max_num_fields=8)
                    if any(len(values) != 1 for values in query.values()):
                        raise byoa.BYOADenied(400, "duplicate_query_parameter")
                    delegate = url.path.startswith(byoa.DELEGATE_API)
                    root = byoa.DELEGATE_API if delegate else byoa.API
                    result = service.byoa.external(method, url.path.removeprefix(root), authorization,
                                                   {key: values[0] for key, values in query.items()}, payload,
                                                   delegate=delegate)
                    status = 202 if not delegate and method == "POST" and url.path == byoa.API + "actions" else 200
                self._send(status, result, max_bytes=byoa.MAX_RESPONSE_BYTES)
            except byoa.BYOADenied as error:
                self._send(error.status, {"error": error.code, "code": error.code})
            except (ValueError, TypeError):
                self._send(400, {"error": "invalid_request", "code": "invalid_request"})
            except Exception:  # Authenticated external API never discloses backend internals.
                self._send(503, {"error": "external_service_unavailable", "code": "external_service_unavailable"})

        def _handle(self, method):
            authorization = self.headers.get("Authorization", "")
            url = urlsplit(self.path)
            if url.path.startswith((byoa.API, byoa.DELEGATE_API)):
                self._byoa(method, url, authorization, management=False)
                return
            if not hmac.compare_digest(authorization.encode("latin-1"), ("Bearer " + access_token).encode()):
                self.close_connection = True
                self._send(401, {"error": "Authentication required."})
                return
            if any(url.path == route or url.path.startswith(route + "/")
                   for route in (byoa.MANAGEMENT, byoa.REGISTRATION_API, byoa.GRANTS_API, byoa.RECEIPTS_API)):
                self._byoa(method, url, authorization, management=True)
                return
            if method not in {"GET", "POST"}:
                self.close_connection = True
                self._send(405, {"error": "Method not allowed."})
                return
            if method == "POST" and url.path == "/internal/prepare-shutdown":
                self._send(200, service.prepare_shutdown())
                return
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
            except PlaysetNotFound as error:
                self._send(404, {"error": str(error), "type": type(error).__name__, "code": "playset_not_found"})
            except PlaysetConflict as error:
                self._send(409, {"error": str(error), "type": type(error).__name__, "code": "playset_revision_conflict"})
            except (LauncherImportError, MaterializationError) as error:
                self._send(409, {"error": str(error), "type": type(error).__name__, "code": error.code,
                                 "problems": getattr(error, "problems", [])})
            except LaunchInProgress as error:
                self._send(409, {"error": str(error), "type": type(error).__name__, "code": "launch_in_progress"})
            except EmpireDesignConflict as error:
                self._send(409, {"error": str(error), "code": error.code})
            except IntentConflict:
                self._send(409, {"error": "intent_conflict", "code": "intent_conflict"})
            except IntentError as error:
                self._send(400, {"error": error.reason, "code": error.reason, "reason": error.reason,
                                 "detail": error.detail})
            except ReadOnlyPlanningDenied as error:
                self._send(403, {"error": str(error), "type": type(error).__name__, "code": error.code})
            except SessionWriteDenied as error:
                self._send(403, {"error": str(error), "type": type(error).__name__})
            except (ValueError, TypeError, PermissionError) as error:
                self._send(400, {"error": str(error)})
            except Exception as error:  # noqa: BLE001 - authenticated API error boundary
                self._send(503, {"error": str(error), "type": type(error).__name__})

        def route(self, method, parts, query, body):
            route = parts[0]
            bridge = service.bridge
            if method == "GET" and route in {"status", "health"}:
                return {**service.status(), **({"desktop_build": desktop_build} if desktop_build else {})}
            if parts == ["launch", "single-player"] and method == "POST":
                from iag.platform.single_player import dispatch
                return dispatch(service, body)
            if parts == ["launch", "empire-designs"] and method in {"GET", "POST"}:
                return service.empire_designs(body if method == "POST" else None,
                                              locale=query.get("locale", [None])[0])
            if route in {"mods", "playsets", "launch"}:
                return self.route_playsets(method, parts, body)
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
                    return {"job": service.queue_inspection(payload)}
                if method == "POST" and action == "confirm":
                    return bridge.confirm(body)
                if method == "POST" and action == "clear":
                    return bridge.clear()
            if parts == ["bridge", "domain-queries"] and method in {"GET", "POST"}:
                from iag.platform.domain_queries import desktop
                return desktop(service, body if method == "POST" else None)
            if parts[:2] == ["bridge", "intent-quotes"]:
                if query or len(parts) < 3:
                    raise IntentError("invalid_intent", "invalid_preview_route")
                country = int(parts[2])
                if len(parts) == 3 and method == "GET":
                    return intent_quotes.view(country)
                if len(parts) == 4 and parts[3] == "preview" and method == "POST":
                    return intent_quotes.preview(country, body)
                if len(parts) == 5 and parts[3] == "records" and method == "GET":
                    return intent_quotes.record(country, parts[4])
                raise IntentError("invalid_intent", "invalid_preview_route")
            if route == "bridge" and method == "GET" and len(parts) > 1:
                if parts[1] == "overview":
                    return bridge.overview(query.get("locale", [None])[0])
                if parts[1] == "diagnostics":
                    return bridge.diagnostics()
                if parts[1] == "galaxy":
                    return bridge.galaxy(query.get("since", [None])[0])
                if parts[1] == "executions":
                    return bridge.executions(int(query.get("limit", ["50"])[0]))
                if parts[1] == "startup":
                    return bridge.startup()
            if parts == ["bridge", "execution-grants"] and method == "POST":
                from iag.platform import desktop_managed
                result = service.save_desktop_execution(body)
                return desktop_managed.settings_response(service, body["country_id"], result)
            if parts == ["bridge", "managed-empires"] and method in {"GET", "POST"}:
                from iag.platform import desktop_managed
                return desktop_managed.view(service) if method == "GET" else desktop_managed.change(service, body)
            if parts == ["bridge", "game-diplomacy"] and method == "GET":
                return game_diplomacy.view(query.get("locale", [None])[0], query.get("commitment_id", [None])[0])
            if parts == ["bridge", "game-diplomacy", "quote"] and method == "POST":
                return game_diplomacy.quote(body)
            if parts == ["bridge", "game-diplomacy", "submit"] and method == "POST":
                return game_diplomacy.submit(body)
            if parts == ["bridge", "automatic-pause"] and method == "POST":
                from iag.platform import desktop_managed
                result = service.automatic_turn.configure(body)
                return desktop_managed.settings_response(service, body["country_id"], result, pause_only=True)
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
            if route == "plugins" and method == "GET":
                return service.agents.plugins.status()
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
                        else service.chat_history(country, role_filter)
                    )
                if sub == "agent" and len(parts) > 3:
                    if parts[3] == "events" and method == "GET":
                        return service.agents.tail(
                            country, int(query.get("after", ["0"])[0]),
                            epoch=query.get("epoch", [None])[0],
                            wait=min(25.0, max(0.0, float(query.get("wait", ["0"])[0]))))
                    if parts[3] == "interrupt" and method == "POST":
                        return service.agents.interrupt(country, str(body.get("role", "")))
                    if parts[3] == "send-now" and method == "POST":
                        return service.agents.send_now(country, str(body.get("role", "")), str(body.get("input_id", "")))
                if sub == "plans":
                    if method == "POST":
                        raise ValueError(
                            "Plans are submitted through the selected department's Harness."
                        )
                    inspection = service.harness(country).inspect_empire(
                        service.session_id, str(country)
                    )
                    # The roster shows how often each minister reviews on its own.
                    inspection["config"]["effective_review_months"] = service.agents.review_months()
                    return inspection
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
                    return service.query_rules(body, background=True)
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
                if method == "POST":
                    return service.diplomacy_action(country, body, operator=True)
                result = service.diplomacy_status(country)
                result["native_commitment_receipts"] = game_diplomacy.commitment_receipts(
                    country, result.get("commitments", ()),
                )
                return result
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
                if country is None and service._desktop_native:
                    country = bridge.player_country_id()
                    if country is None:
                        return {"executions": []}
                if country is not None:
                    service.require_scope(service.session_id, int(country))
                return {
                    "executions": service.store.executions(
                        service.session_id, int(country) if country is not None else None
                    )
                }
            if route == "jobs" and len(parts) > 1:
                job = service.jobs.get(parts[1])
                if job is None or job.get("kind") == "ai_diplomacy" or (
                    job.get("session_id") != service.session_id
                    and job.get("kind") != "identity_inspect"
                ):
                    raise ValueError("Job is not present in the active game session.")
                detail = error_message(str(job.get("error") or ""))
                return tagged(job, error=detail) if detail else job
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

        def route_playsets(self, method, parts, body):
            playsets = service.playsets
            route, rest = parts[0], parts[1:]
            if route == "mods" and method == "GET" and not rest:
                return playsets.mods()
            if route == "launch":
                if method == "GET" and not rest:
                    return service.launch_status()
                if method == "GET" and rest == ["preflight"]:
                    return service.launch_preflight()
                if method == "POST" and not rest:
                    return service.launch_game(body)
                raise ValueError("Unknown launch operation.")
            if not rest:
                return playsets.create(body) if method == "POST" else playsets.list()
            head = rest[0]
            if head == "current" and method == "POST" and len(rest) == 1:
                return playsets.set_current(body["playset_id"])
            if head == "launcher" and len(rest) == 1:
                if method == "GET":
                    return playsets.launcher_playsets()
                return playsets.import_launcher(body)
            if head == "dlc_load":
                if method == "GET" and len(rest) == 1:
                    return playsets.dlc_load_status()
                if method == "POST" and rest[1:] == ["restore"]:
                    return playsets.restore(body)
                raise ValueError("Unknown dlc_load operation.")
            action = rest[1] if len(rest) == 2 else None
            if len(rest) == 1 and method == "GET":
                return playsets.get(head)
            if method == "POST" and action == "rename":
                return playsets.rename(head, body)
            if method == "POST" and action == "copy":
                return playsets.copy(head, body)
            if method == "POST" and action == "delete":
                return playsets.delete(head)
            if method == "POST" and action == "mods":
                return playsets.modify_mods(head, body)
            raise ValueError("Unknown playset operation.")

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_DELETE(self):
            self._handle("DELETE")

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
    parser.add_argument("--read-only-planning", action="store_true",
                        help="Plan from saves without connecting to the game or dispatching actions")
    parser.add_argument("--native-play-config", type=Path)
    parser.add_argument("--desktop-preferences", type=Path, help="Desktop-owned Bridge preferences, read at inspection time.")
    parser.add_argument("--developer-mode", action="store_true",
                        help="Enable authenticated read-only observation of all managed empires")
    parser.add_argument("--automatic-pause", action="store_true",
                        help="Expose the opt-in desktop automatic pause controls")
    parser.add_argument("--desktop-build", help="Packaged desktop candidate identifier for diagnostics")
    parser.add_argument("--ai-diplomacy-experiment", action="store_true",
                        help="Expose experimental Galaxy Meeting participation for managed AI empires")
    if not getattr(sys, "frozen", False):
        parser.add_argument("--desktop-qualification-root", type=Path,
                            help="Isolated source-desktop qualification profile")
    parser.add_argument("--preflight", action="store_true",
                        help="Check configuration without binding a game or starting the scheduler")
    args = parser.parse_args()
    if args.desktop_build and not re.fullmatch(r"git-[0-9a-f]{12}|rc[1-9][0-9]*(?:-stellaris-[0-9]+\.[0-9]+\.[0-9]+)?", args.desktop_build):
        parser.error("Invalid desktop build identifier.")
    qualification_root = getattr(args, "desktop_qualification_root", None)
    if qualification_root is not None:
        qualification_root = qualification_root.resolve()
        data_dir = args.data_dir.resolve()
        marker = qualification_root / ".ogas-desktop-qualification"
        if (not data_dir.is_relative_to(qualification_root)
                or not marker.is_file()
                or marker.read_text(encoding="utf-8").strip() != "isolated ordinary desktop qualification"):
            parser.error("Desktop qualification requires a marked isolated profile.")
    service = PlatformService(args.data_dir, native_play_config=args.native_play_config,
                              developer_mode=args.developer_mode, desktop_preferences=args.desktop_preferences,
                              read_only_planning=args.read_only_planning,
                              windows_desktop=True, prewarm_rules=True, automatic_pause=args.automatic_pause,
                              ai_diplomacy_experiment=args.ai_diplomacy_experiment,
                              desktop_qualification=qualification_root is not None)
    if args.preflight:
        try:
            print(json.dumps(service.preflight()), flush=True)
        finally:
            service.close()
        return 0
    print(json.dumps({"event": "initial_observation", **service.observe_at_startup()}), file=sys.stderr, flush=True)
    # A game OGAS launched before it was closed keeps running; re-bind it or explain why not.
    print(json.dumps({"event": "resume", **service.resume_launched_session()}), file=sys.stderr, flush=True)
    service.warm_rules()
    server, token = make_server(service, port=args.port, desktop_build=args.desktop_build)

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
                **({"desktop_build": args.desktop_build} if args.desktop_build else {}),
                "automatic_pause_cleanup": service.automatic_turn.available,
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
