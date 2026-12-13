"""P0 hook for a continuous Windows campaign using the product platform scheduler."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import threading
import time
import uuid

from acceptance_pause import _player, _state
from pydantic import SecretStr

from iag.harness.calendar import GameDate
from iag.harness.experiment_deployments import hosted_single_model_platform_config
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.platform.automatic_planning import PLANNING
from iag.platform.service import PlatformService
from iag.stellaris.execution.native_runtime import NativeRuntimeClient
from iag.stellaris.state.extract_game_state import load_save_metadata


ACTIONS = ("start_research", "build_building", "move_fleet")
ROLES = ("supreme_leader", "economy", "military")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class TestInstancePlatform(PlatformService):
    def connect_game(self):
        # The test-instance adoption path already verifies the process and pipe.
        preflight = self.launch_preflight()
        selection = preflight["edition_selection"]
        if selection["status"] != "matched" or selection["selected"]["game_version"] != "4.6.0":
            raise ValueError("Expected the exact 4.6.0 Edition")
        self._session_launch.update(preflight=preflight, game_root=self.settings()["game_root"])
        return super().connect_game()


def run(ctx):
    config = json.loads(os.environ["OGAS_CONTINUOUS_SETTINGS"])
    game = Path(config["game"])
    years = config["years"]
    control = config["control"]
    destination = ctx.out_dir / "continuous.json"
    journal = ctx.out_dir / "continuous.jsonl"
    report = {"years": years, "control": control, "input_date": ctx.input_date,
              "checkpoints": [], "windows": [], "external_pauses": [],
              "model_calls": [], "department_decisions": [], "tool_calls": []}
    lock = threading.Lock()
    baseline = GameDate.parse(ctx.input_date)
    final_day = baseline.add_days(years * 360)
    expiry = time.monotonic() + config["deadline_unix"] - time.time()
    runtime = NativeRuntimeClient(ctx.pipe_name, timeout_seconds=5)
    country = runtime.inspect_campaign_identity()["player_country_id"]
    save_base = runtime.inspect_campaign_identity()["save_dir"]
    assert type(country) is int and Path(save_base).name == save_base
    save_dir = ctx.userdir / "save games" / save_base
    assert _state(ctx)["test_instance"] is True

    def emit(kind, **details):
        row = {"kind": kind, "time": time.time(), **details}
        with lock, journal.open("a", encoding="utf-8") as log:
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    def persist():
        with lock:
            destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def save(name, target=None):
        output = ctx.save(name)
        sha256 = digest(output)
        isolated_save = save_dir / output.name
        if digest(isolated_save) != sha256:
            raise RuntimeError("The evidence copy differs from the isolated checkpoint")
        # Keep the archived and observed names without keeping two copies of
        # every monthly checkpoint. Both paths are inside this test instance.
        staged = output.with_suffix(".checkpoint-link")
        staged.hardlink_to(isolated_save)
        staged.replace(output)
        date = str(load_save_metadata(output)["date"])
        row = emit("checkpoint", name=name, date=date, scheduled_date=str(target) if target else None,
                   path=str(output), sha256=sha256)
        report["checkpoints"].append(row)
        return row

    def pause_status():
        return runtime.pause_control_status(request_id="t121-status-" + uuid.uuid4().hex)

    profile = hosted_single_model_platform_config()
    roles = {role: profile["roles"][role] for role in ROLES}
    for role in roles.values():
        role["model"]["timeout_seconds"] = 45
    role_names = {value["model"]["endpoint_id"]: role for role, value in roles.items()}
    active_window = None

    def complete(endpoint, messages, **options):
        # Supply the bearer only in memory to the exact provider for this experiment.
        configured = roles[role_names[endpoint.endpoint_id]]["model"]
        assert str(endpoint.base_url).rstrip("/") == configured["base_url"].rstrip("/")
        assert endpoint.model == configured["model"]
        view = PLANNING.get()
        window = view.batch.id if view else active_window
        role = role_names[endpoint.endpoint_id]
        begin = time.monotonic()
        started_at = time.time()
        usage, error, requested_tools = {}, None, []
        emit("model_begin", window=window, role=role)
        try:
            response = chat_completion_message(endpoint.model_copy(update={
                "api_key": SecretStr(os.environ["OGAS_EXPERIMENT_API_KEY"]), "auth_mode": "bearer",
            }), messages, **options)
            usage = response.get("usage") or {}
            requested_tools = [call["function"]["name"] for call in response.get("tool_calls") or ()]
            return response
        except Exception as exc:
            error = {"type": type(exc).__name__, "status": getattr(exc, "status_code", None)}
            raise RuntimeError(f"Model request failed ({error['type']}, {error['status']})") from None
        finally:
            row = emit("model_end", window=window, role=role, started_at=started_at,
                       seconds=round(time.monotonic() - begin, 3), usage=usage, error=error,
                       requested_tools=requested_tools)
            with lock:
                report["model_calls"].append(row)

    def timed(method, role=None):
        def decide(**kwargs):
            view = PLANNING.get()
            begin, window = time.monotonic(), view.batch.id if view else active_window
            completed = False
            try:
                completed = method(**kwargs)
                return completed
            finally:
                row = emit("department_decision", window=window, role=role or kwargs["role"].value,
                           seconds=round(time.monotonic() - begin, 3), finalized=completed)
                with lock:
                    report["department_decisions"].append(row)
        return decide

    def timed_tool(invoke):
        def call(**kwargs):
            view = PLANNING.get()
            begin, window = time.monotonic(), view.batch.id if view else active_window
            result = {}
            signal = {"window": window, "role": kwargs["role"].value, "tool": kwargs["name"],
                      "action_type": kwargs["arguments"].get("action_type")}
            emit("tool_begin", **signal)
            try:
                result = invoke(**kwargs)
                return result
            finally:
                row = emit("tool_end", **signal, seconds=round(time.monotonic() - begin, 3),
                           status=result.get("status"), reason=result.get("reason"),
                           offers=len(result["instances"]) if isinstance(result.get("instances"), list) else None)
                with lock:
                    report["tool_calls"].append(row)
        return call

    platform = None
    setup = save("initial")
    if not control:
        platform = TestInstancePlatform(ctx.out_dir / "platform", windows_desktop=True, automatic_pause=True,
                                        completion_fn=complete)
    try:
        if platform is not None:
            platform.save_settings({
                "game_root": str(game.parent), "game_version": "4.6.0", "game_executable": str(game),
                "native_runtime_dir": config["adapters"], "mod_user_data_dir": str(ctx.userdir),
                "rules_parser": config["parser"], "enabled_mods": [],
                "rules": {"cache_directory": config["cache"], "read_launcher_order": False},
                "player_language": "zh-CN", "autonomy_enabled": False,
            })
            initial = save_dir / Path(setup["path"]).name
            assert digest(initial) == setup["sha256"]
            platform.bridge.inspect({"save_path": str(initial), "follow_latest": True})
            assert platform.bridge.confirm({"country_id": country})["identity"]["verified"]
            platform.select_empires({"manage_player": True, "player_country_id": country})
            platform.save_empire_config(country, {"roles": roles})
            preference = {"country_id": country, "session_id": platform.session_id,
                          "campaign_id": platform.automatic_turn.scope(country)}
            assert preference["campaign_id"]
            platform.automatic_turn.configure({**preference, "enabled": True})
            platform.rules()
            # The input loads paused. Release the load pause to verify first binding is held.
            _player(ctx, False)
            platform.connect_windows_test_instance(ctx.launch, loader_started_unix=ctx.loader_started_unix,
                                                   save_directory=save_dir)
            assert not pause_status()["permitted"]
            _player(ctx, True)
            save("bound")
            platform.observe()
            platform._poll_session()
            assert pause_status()["permitted"]
            for action in ACTIONS:
                platform.save_desktop_execution({"country_id": country, "session_id": platform.session_id,
                                                 "action_type": action, "enabled": True})
            platform.save_settings({"autonomy_enabled": True})
            harness = platform.harness(country)
            harness._run_leader = timed(harness._run_leader, "supreme_leader")
            harness._run_department = timed(harness._run_department)
            harness.registry.invoke = timed_tool(harness.registry.invoke)
            report["preferences"] = platform.automatic_turn.settings(preference["campaign_id"])
            assert report["preferences"] == {"enabled": True, "minimum_game_days": 180, "timeout_seconds": 60,
                                              "planning_timeout_seconds": 240}
            assert set(platform.desktop_execution(country)["granted_actions"]) == set(ACTIONS)

        start = time.monotonic()
        _player(ctx, False)
        emit("campaign_started", date=_state(ctx)["date"], country=country)
        checkpoint = baseline.add_days(30)
        tick_at = 0.0
        paused_at = None
        previous_window = None

        def tick_platform(*, run_models=True):
            nonlocal previous_window
            tick_started = time.time()
            result = platform.tick(run_models=run_models)
            if result["state"] in {"automatic_turn", "pause_rejected", "pause_unconfirmed"}:
                window = platform.automatic_turn.measure(preference["campaign_id"])["window"]
                if window["window_id"] != previous_window:
                    previous_window = window["window_id"]
                    row = emit("automatic_window", **window, model_window=window["batch_id"],
                               tick_started=tick_started, dispatch=result.get("dispatch", {}))
                    report["windows"].append(row)
                    persist()

        while True:
            if time.monotonic() >= expiry:
                raise TimeoutError("Measured campaign exceeded its reserved time")
            state = _state(ctx)
            if state["multiplayer_locked"]:
                raise ValueError("Multiplayer protection locked the instance")
            current = GameDate.parse(state["date"])
            if current >= final_day:
                break
            if state["paused"]:
                paused_at = paused_at if paused_at is not None else time.monotonic()
                if time.monotonic() - paused_at >= 3:
                    status = pause_status()
                    if status["paused_by"] == "ogas":
                        raise ValueError("The platform left an OGAS pause unresolved")
                    view = event_feed = None
                    if platform is not None:
                        tick_platform(run_models=False)
                        view = platform.desktop_execution(country)
                        event_feed = platform.bridge.events()
                    row = emit("external_pause", date=str(current), status=status,
                               desktop_execution=view, bridge_events=event_feed, native_state=state)
                    report["external_pauses"].append(row)
                    _player(ctx, False)
                    paused_at = None
                time.sleep(.25)
                continue
            paused_at = None
            if current >= checkpoint:
                month = baseline.days_until(checkpoint) // 30
                name = f"year_{month // 12:02d}" if month % 12 == 0 else f"month_{month:02d}"
                save(name, checkpoint)
                checkpoint = checkpoint.add_days(30)
            if platform is not None and tick_at <= time.monotonic() < expiry - 67:
                active_window = f"tick-{uuid.uuid4().hex[:12]}"
                tick_platform()
                tick_at = time.monotonic() + 3
            time.sleep(.25)

        final = save(f"year_{years:02d}", final_day)
        report.update(final_date=final["date"], elapsed_seconds=round(time.monotonic() - start, 3))
        if platform is not None:
            platform.observe()
            platform.automatic_turn.configure({**preference, "enabled": False})
            batch = platform.automatic_turn.batch
            if batch:
                from concurrent.futures import wait
                batch.stopped.set()
                wait(batch.futures, timeout=45)
            report["events"] = platform.store.events_after(platform.session_id, (country,), 0, 500)
            report["bridge_events"] = platform.bridge.events(after=0, limit=500)
            report["executions"] = platform.bridge.executions(limit=100)
        report["pass"] = baseline.days_until(GameDate.parse(final["date"])) >= years * 360
        return {"years": years, "final_date": final["date"], "pass": report["pass"]}
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        if platform is not None:
            platform.close()
        persist()
