"""A catalog refresh can read the previous session while the runtime is binding."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as NS

from iag.platform import campaign_binding
from iag.platform.native_composition import ConfiguredNativeServices, DESKTOP_ACTION_TYPES, desktop_bindings
from iag.platform.service import PlatformService
from iag.stellaris.execution.native_windows import WindowsPlayOperator


def test_catalog_during_runtime_handshake(tmp_path, monkeypatch):
    path = tmp_path / "session.json"
    path.write_text(json.dumps(dict(platform="windows-x64", country_id=0, build_id="sha256:abc",
                                    pid=1001, start_ticks="11", world_identity=1, instance_id=11,
                                    sdk_fingerprint="sdk")))
    release, busy = threading.Event(), threading.Event()
    catalog = NS(process_id=1002, instance_id=12, sdk_fingerprint="sdk", build_id="sha256:abc")

    def handshake(**kwargs):
        busy.set()
        assert release.wait(6)
        return NS(outcome=NS(value="confirmed"))

    client = NS(describe_recovered_commands=lambda **k: catalog, research_session=handshake,
                session_identity=lambda **k: dict(process_id=1002, country_id=0, world_identity=2,
                                                  world_generation=3, game_date=7))

    def factory(config, app, perm):
        ctx = json.loads(Path(config["native_capability_session_path"]).read_bytes())
        return NS(provider=NS(context=ctx, world=NS(close=lambda: None), native_domain_provider=NS()),
                  store=NS(live_receipts=NS()), windows_save_basis=None)

    services = ConfiguredNativeServices(desktop_bindings(tmp_path, "s", 0, "offline", DESKTOP_ACTION_TYPES),
                                        windows_desktop=True, service_factory=factory)
    launch = dict(game_root=str(tmp_path), process={"pid": 1002, "process_creation_time": "22"},
                  preflight={"edition_selection": {"game_sha256": "abc"}})
    svc = NS(_campaign_binding=dict(state=campaign_binding.BOUND, source=campaign_binding.SOURCE_RUNTIME),
             _session_launch=launch, _require_own_runtime=lambda: {"live_player_country_id": 0},
             gate=NS(observe_native_guard=lambda g: None, autonomy_allowed=lambda: True),
             executor=NS(native_client=lambda: client), _desktop_native=True, _desktop_player_matches=lambda c: True,
             _windows_native_bindings=lambda: list(services.bindings.values()), _windows_native_session=None,
             native_composition=services)
    monkeypatch.setattr("iag.platform.single_player.launch_binding", lambda *args: (None, None))
    with ThreadPoolExecutor(max_workers=1) as worker:
        done = worker.submit(PlatformService._ensure_windows_native_session, svc)
        assert busy.wait(5)
        assert services["s", "0", "etc"].provider.context["pid"] == 1001
        release.set()
        done.result()
    for app in ("etc", "economy_governance", "fleet_operations", "event_choices"):
        context = services["s", "0", app].provider.context
        assert context["pid"] == 1002
        WindowsPlayOperator(client, context, {}, tmp_path / app)
