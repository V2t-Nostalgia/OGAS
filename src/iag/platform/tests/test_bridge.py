"""Bridge projection routes over the authenticated loopback API.

The save is the SYNTHETIC fixture from apps/desktop/tools/make_fixture_save.py;
it exercises the real parsers but is not a real campaign. Optional real-save
validation runs when OGAS_REAL_SAVES names a directory of genuine saves.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from apps.platform_backend.__main__ import make_server
from iag.platform.bridge import BridgeService, scan_saves
from iag.platform.observation import _map_survey_status
from iag.platform.service import PlatformService
from iag.platform.tests._guard_fixture import install_guard_provider

ROOT = Path(__file__).resolve().parents[4]
_spec = importlib.util.spec_from_file_location(
    "make_fixture_save", ROOT / "apps" / "desktop" / "tools" / "make_fixture_save.py"
)
fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixture)


def write_fixture(directory: Path, date="2231.04.12", war=True) -> Path:
    import zipfile

    meta, gamestate = fixture.build(date, war)
    campaign = directory / fixture.CAMPAIGN
    campaign.mkdir(parents=True, exist_ok=True)
    path = campaign / f"autosave_{date}.sav"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("meta", meta)
        archive.writestr("gamestate", gamestate)
    return path


class SaveStageTests(unittest.TestCase):
    def test_only_orders_with_an_outstanding_declared_effect_are_pending(self):
        stage = {"verified": True, "effect_stage": "order_recorded"}
        for action in ("build_district", "build_zone", "colonize_with_existing_ship", "survey_system"):
            with self.subTest(action=action):
                self.assertEqual(BridgeService._save_state("accepted", stage, action), "provisional_pending_save")
        self.assertEqual(BridgeService._save_state("accepted", stage, "repair_fleet"), "confirmed_by_save")
        for progress, expected in (("construction_in_progress", "provisional_pending_save"),
                                   ("construction_completed", "confirmed_by_save")):
            self.assertEqual(BridgeService._save_state("accepted", {**stage, "effect_stage": progress},
                                                       "build_zone"), expected)
        self.assertEqual(BridgeService._save_state("accepted", {**stage, "verified": False},
                                                   "build_zone"), "effect_refuted_by_save")


class MapSurveyTests(unittest.TestCase):
    def test_country_ledger_and_full_surveyor_references(self):
        planets = {1: "surveyed_by=0", 2: "surveyed_by=16777221", 3: ""}
        self.assertEqual(_map_survey_status([1, 2, 3], {2, 3}, planets, 0), "surveyed")
        self.assertEqual(_map_survey_status([1, 2], set(), planets, 0), "partial")
        self.assertEqual(_map_survey_status([2], set(), planets, 0), "unknown")
        self.assertEqual(_map_survey_status([2], set(), planets, 16777221), "surveyed")
        self.assertEqual(_map_survey_status([], set(), planets, 0), "unknown")


class BridgeRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.saves = self.root / "saves"
        self.save = write_fixture(self.saves)
        self.env = patch.dict(os.environ, {"OGAS_SAVE_ROOTS": str(self.saves)})
        self.env.start()
        # Discovery includes the user's Documents by design. This test owns only
        # its synthetic save root, regardless of saves present on the host.
        self.save_roots = patch("iag.platform.bridge.default_save_roots", return_value=[self.saves])
        self.save_roots.start()
        self.service = PlatformService(self.root / "data")
        self.server, self.token = make_server(self.service)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.service.close()
        self.save_roots.stop()
        self.env.stop()
        self.temp.cleanup()

    def call(self, path, body=None, *, expect=200):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}/api/platform/{path}",
            data=None if body is None else json.dumps(body).encode(),
            method="GET" if body is None else "POST",
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                status, payload = response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            status, payload = error.code, json.loads(error.read())
        self.assertEqual(status, expect, payload)
        return payload

    def wait_job(self, job):
        for _ in range(600):
            current = self.call("jobs/" + job["job_id"])
            if current["state"] in {"completed", "failed"}:
                return current
            time.sleep(0.05)
        self.fail("job did not finish")

    def establish(self):
        job = self.wait_job(self.call("identity/inspect", {"save_path": str(self.save)})["job"])
        self.assertEqual(job["state"], "completed", job)
        return job["result"]

    def test_player_diagnostics_work_and_live_confirmation(self):
        from types import SimpleNamespace as NS
        from iag.platform.office_tasks import scope
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        service = self.service
        branch = (service.session_id, service.observations.timeline)
        service.last_poll = (*branch, {"elapsed_ms": 17, "observations": [
            {"country": 0, "metrics": {"fetched_by_type": {"planet": 5}}}, {"country": 1}]})
        service.last_notification_coverage = (*branch, 0, {"unclassified": 2})
        service.agents.events.emit(service.agents.key(0, "economy"), "tool.timing", {
            "name": "run_python", "elapsed_ms": 8, "phases": {"save_wait": {"ms": 4}}, "arguments": "private"})
        data = self.call("bridge/diagnostics")
        self.assertEqual([r["country"] for r in data["observation_timing"]["observations"]], [0])
        self.assertEqual(data["notification_coverage"]["unclassified"], 2)
        sample = data["tool_timing"]["economy"]
        self.assertEqual(sample["phases"]["save_wait"]["ms"], 4)
        self.assertNotIn("arguments", sample)
        service.last_poll = (branch[0], "other", service.last_poll[2])
        self.assertNotIn("observation_timing", self.call("bridge/diagnostics"))
        service.store.put(scope(service, 0, "routines"), "economy", {
            "survey": {"revision": 2, "timeouts": 2, "code": "secret",
                       "last": {"game_date": "2231.04.01", "orders": [{"run_id": "r1"}]}}})
        service.agents._published_work[service.agent_history.scope, 0, "economy"] = (
            NS(event_id="a", event_name="occupied_colony", game_date="2231.04.01", detail="{}"),)
        depts = service.bridge._departments(0, {}, True)
        work = next(x for x in depts if x["role"] == "economy")["work"]
        self.assertEqual([w["name"] for w in work], ["occupied_colony", "paused_routine"])
        self.assertNotIn("secret", str(work))
        self.assertIn("r1", str(work))
        request = NS(action_type="move_fleet", arguments={}, application_id="nav", plan_id=None, node_id=None)
        result = {"run_id": "r1", "verified": True, "evidence": {"native_result": {"evidence": {
            "backend_evidence": {"raw_state": "confirmed_by_live_read"}}}}}
        service.store.record_agent_receipt(branch[0], 0, "economy", request, result, timeline=branch[1])
        event = next(e for e in service.bridge.events()["events"] if e["kind"] == "execution_finished")
        entry = service.bridge.executions()["executions"][0]
        self.assertEqual(event["refs"]["request_id"], entry["request_id"])
        self.assertEqual(event["verification_tier"], "live_read")
        self.assertEqual(entry["verification_tier"], "live_read")

    def test_switch_waits_for_prior_work_and_resumes_the_same_job(self):
        previous = self.service.session_id
        release = threading.Event()
        self.service.queue_job("department", None, lambda: release.wait(10))
        try:
            job = self.call("identity/inspect", {"save_path": str(self.save)})["job"]
            end = time.monotonic() + 5
            while "switch_wait" not in job and time.monotonic() < end:
                job = self.call("jobs/" + job["job_id"])
                time.sleep(.02)
            self.assertEqual(job["switch_wait"]["active_jobs"], 1)
            self.assertTrue(0 < job["switch_wait"]["remaining_seconds"] <= 45)
            self.assertEqual(previous, self.service.session_id)
            self.assertTrue(self.service._lock.acquire(timeout=1))
            self.service._lock.release()
        finally:
            release.set()
        done = self.wait_job(job)
        self.assertEqual(done["state"], "completed", done)
        self.assertNotIn("switch_wait", done)
        self.assertNotEqual(previous, self.service.session_id)
        self.assertEqual(done["result"]["save"]["path"], str(self.save))
        self.assertEqual(sum(j["kind"] == "identity_inspect" for j in self.service.jobs.values()), 1)

    def test_switch_timeout_keeps_previous_campaign_and_never_retries_later(self):
        previous = self.service.session_id
        self.service.SWITCH_WAIT_SECONDS = .05
        release = threading.Event()
        work = self.service.queue_job("department", None, lambda: release.wait(10))
        try:
            job = self.wait_job(self.call("identity/inspect", {"save_path": str(self.save)})["job"])
            self.assertEqual(job["error"], "session_switch_timeout")
            self.assertEqual(job["switch_wait"]["remaining_seconds"], 0)
        finally:
            release.set()
        self.wait_job(work)
        self.assertEqual(previous, self.service.session_id)

    def test_model_budget_round_trip_and_per_role_endpoint_defaults(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        model = {"model": "same-model", "base_url": "https://example.invalid"}
        explicit = {**model, "model_context_window_tokens": 16384, "max_input_tokens": 14000,
                    "max_output_tokens": 1024}
        # The endpoint reports no limits for this model, so the stated fallback applies.
        defaults = {"model_context_window_tokens": 200_000, "max_input_tokens": 183_616,
                    "max_output_tokens": 16_384}
        self.call("empires/0/config", {"roles": {
            "economy": {"model": explicit}, "military": {"model": model},
        }, "max_tool_schemas": 4})
        config = self.call("empires/0/config")
        self.assertEqual(config["roles"]["economy"]["model"]["model_context_window_tokens"], 16384)
        self.assertEqual(config["max_tool_schemas"], 4)
        health = self.call("empires/0/health")
        self.assertEqual(health["roles"]["economy"]["model_budget"],
                         {k: v for k, v in explicit.items() if k in defaults})
        self.assertEqual(health["roles"]["military"]["model_budget"], defaults)
        self.assertEqual(health["max_tool_schemas"], 4)
        oversized = {"model": {**model, "model_context_window_tokens": 1024, "max_output_tokens": 1024}}
        self.call("empires/0/config", {"roles": {"economy": oversized}}, expect=400)
        self.assertEqual(self.call("empires/0/health")["roles"]["economy"]["model_budget"],
                         health["roles"]["economy"]["model_budget"])
        self.call("empires/0/config", {"roles": {"economy": {"model": {
            **model, **dict.fromkeys(defaults),
        }}}, "max_tool_schemas": None})
        health = self.call("empires/0/health")
        self.assertEqual(health["roles"]["economy"]["model_budget"], defaults)
        self.assertEqual(health["max_tool_schemas"], 8)

    def test_in_game_diplomacy_keeps_edition_gates_and_works_without_galaxy_meeting(self):
        self.call("bridge/game-diplomacy", expect=400)
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        view = self.call("bridge/game-diplomacy?locale=zh-CN")
        self.assertEqual(view["schema"], "ogas.desktop.game_diplomacy.v1")
        self.assertEqual(view["country_id"], 0)
        self.assertFalse(view["write_allowed"])
        self.assertFalse(view["pending"]["available"])
        self.assertEqual(len(view["actions"]), 14)
        self.assertTrue(all(row["authorization"] == "unavailable" for row in view["actions"]))
        scope = {"session_id": view["session_id"], "country_id": 0, "operation_id": "embassy"}
        self.call("bridge/game-diplomacy/quote", {**scope, "country_id": 1, "target": {}}, expect=400)
        self.call("bridge/game-diplomacy/quote", {**scope,
                  "target": {"proposal": "embassy", "target_country_id": 1}}, expect=403)
        self.call("bridge/game-diplomacy/submit", {**scope, "instance_id": "missing",
                  "request_id": "without-quote"}, expect=400)
        self.assertEqual(self.service.store.executions(view["session_id"], 0, limit=10), [])

    def test_error_localization_metadata_preserves_http_validation_and_raw_text(self):
        reply = self.call("identity/confirm", {"country_id": 0}, expect=400)
        self.assertEqual(reply["error"], "Inspect a save before confirming the player's empire.")
        self.assertEqual(reply["error_message"], {"key": "platform.error.inspect_first", "params": {}})
        self.assertIsNone(self.call("identity")["identity"])

    def test_player_language_uses_existing_settings_channel(self):
        self.assertNotIn("player_language", self.call("settings"))
        for language in ("zh-CN", "en", None):
            self.call("settings", {"player_language": language})
            self.assertEqual(self.call("settings")["player_language"], language)
        self.assertEqual(self.service._harness_player_context(0, {})["player_language"], language)
        self.call("settings", {"player_language": "fr"}, expect=400)
        self.assertIsNone(self.call("settings")["player_language"])

    def test_save_discovery_reads_real_metadata(self):
        saves = self.call("saves")["saves"]
        self.assertEqual(len(saves), 1)
        self.assertEqual(saves[0]["empire_name"], "Synthetic Fixture Concord")
        self.assertEqual(saves[0]["game_date"], "2231.04.12")
        self.assertTrue(saves[0]["synthetic_fixture"])

    def test_save_roots_resolving_to_one_folder_are_scanned_once(self):
        # e.g. "My Documents" is a junction to "Documents" on Windows
        alias = self.saves / "campaign_alias" / ".."
        found = scan_saves([str(alias), str(self.saves)])
        fixture = [s for s in found["saves"] if s["empire_name"] == "Synthetic Fixture Concord"]
        self.assertEqual(len(fixture), 1)

    def test_save_discovery_after_return_from_presets_does_not_repeat_campaign(self):
        self.establish()
        campaign = self.save.parent
        self.assertEqual(Path(self.service.settings()["save_directory"]), campaign)
        for n in range(4):
            (campaign / f"month-{n}.sav").write_bytes(self.save.read_bytes())
        refreshed = self.call("saves")
        self.assertEqual(len(refreshed["saves"]), 5)
        self.assertEqual([root["path"] for root in refreshed["roots"]], [str(self.saves)])
        # A sibling with a matching base name is a distinct file. A parent may be selected last.
        sibling = self.saves / "another"
        sibling.mkdir()
        (sibling / self.save.name).write_bytes(self.save.read_bytes())
        with patch("iag.platform.bridge.default_save_roots", return_value=[campaign]):
            refreshed = scan_saves([self.saves, sibling, campaign / ".."], limit=6)
        self.assertEqual([root["path"] for root in refreshed["roots"]], [str(self.saves)])
        self.assertEqual(len({s["path"] for s in refreshed["saves"]}), 6)

    def test_identity_requires_the_human_player_and_reverifies(self):
        self.assertIsNone(self.call("identity")["identity"])
        result = self.establish()
        self.assertTrue(result["session_id"].startswith("stellaris:ogas_synthetic_fixture:"))
        self.assertEqual([c["country_id"] for c in result["player_candidates"]], [0])
        self.call("identity/confirm", {"country_id": 1}, expect=400)
        identity = self.call("identity/confirm", {"country_id": 0})["identity"]
        self.assertTrue(identity["verified"])
        self.assertTrue(identity["follow_latest"])
        # A later save of the same campaign is followed and still verifies.
        write_fixture(self.saves, date="2231.05.01")
        self.service.tick(run_models=False)
        self.assertEqual(self.service.observations.game_date, "2231.05.01")
        self.assertTrue(self.call("identity")["identity"]["verified"])
        overview = self.call("bridge/overview")
        self.assertEqual(overview["observation"]["save_name"], "autosave_2231.05.01.sav")
        self.assertTrue(overview["observation"]["source"].endswith("autosave_2231.05.01.sav"))
        status = self.call("status")
        self.assertEqual(status["session"]["save_name"], "autosave_2231.05.01.sav")
        self.assertTrue(status["session"]["save_path"].endswith("autosave_2231.05.01.sav"))

    def test_overview_lists_only_scoped_saved_events_and_localizes_on_each_request(self):
        import zipfile

        meta, game = fixture.build("2231.04.12", True)
        records = ('\nplayer_event={ id=51 event=first_contact.5 date="2231.05.01" country=0 }\n'
                   'player_event={ id=52 event=unlocalized.3 country=0 }\n'
                   'player_event={ id=53 event=secret.3 date="2231.05.01" country=1 }\n')
        with zipfile.ZipFile(self.save, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("meta", meta.replace("Fixture v0.0.0", "4.6.0"))
            archive.writestr("gamestate", game.replace("Fixture v0.0.0", "4.6.0") + records)
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        fallback = self.call("bridge/overview?locale=en")["player_events"]
        assert [row["title"] for row in fallback["items"]] == ["first_contact.5", "unlocalized.3"]

        def labels(key, locale):
            if key == "first_contact.5":
                return "first_contact_event", f"{locale}-title", [
                    {"definition_ordinal": 0, "labels": [{"key": "accept", "text": f"{locale}-accept"}],
                     "available": None},
                ]
            return None, None, []

        rules = SimpleNamespace(package=SimpleNamespace(status="ready", game_version="4.6.0"),
                                event_choices=SimpleNamespace(event_labels=labels))
        with patch.object(self.service, "_rules", rules):
            for locale in ("en", "zh-CN"):
                inbox = self.call(f"bridge/overview?locale={locale}")["player_events"]
                assert inbox["game_date"] == "2231.04.12"
                dated, uncertain = inbox["items"]
                assert (dated["title"], dated["source"], dated["status"], dated["date"]) == (
                    f"{locale}-title", "save", "readiness_unknown", "2231.05.01",
                )
                assert dated["options"][0]["labels"][0]["text"] == f"{locale}-accept"
                assert dated["options"][0]["available"] is None
                assert uncertain["status"] == "readiness_unknown"
                assert uncertain["title"] == uncertain["event_key"] == "unlocalized.3"

    def test_restarted_backend_verifies_the_persisted_identity_before_its_first_tick(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        self.service.close()
        # A backend restart: same data directory, no scheduler tick has run yet.
        self.service = PlatformService(self.root / "data")
        self.assertFalse(self.service.bridge.identity()["verified"])  # nothing observed yet
        self.assertEqual(self.service.observe_at_startup()["state"], "observed")
        identity = self.service.bridge.identity()
        self.assertTrue(identity["verified"])
        self.assertEqual(identity["country_id"], 0)

    def test_startup_observation_failure_is_reported_not_raised(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        self.service.close()
        self.save.unlink()
        self.service = PlatformService(self.root / "data")
        self.assertEqual(self.service.observe_at_startup()["state"], "observation_unavailable")
        self.assertIn("observation", self.service.errors)
        self.assertFalse(self.service.bridge.identity()["verified"])

    def test_action_denied_by_native_authority_reports_forbidden(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        with patch.object(self.service.executor, "native_status", side_effect=RuntimeError("No native")):
            reply = self.call("military/0", {"operation": "create_operation"}, expect=403)
        self.assertEqual(reply["type"], "SessionWriteDenied")
        self.assertIn("multiplayer_autonomy_unavailable", reply["error"])
        self.assertEqual(self.call("execution?country_id=0")["executions"], [])

    def test_department_cards_read_window_state_without_building_the_full_catalog(self):
        service = self.service
        config = {"roles": {"economy": {"model": {"base_url": "fixture", "model": "test"}}}}
        with (patch.object(service, "_desktop_native", True),
              patch.object(service, "desktop_execution") as catalog,
              patch.object(service, "_desktop_execution_reason") as reason,
              patch.object(service, "_desktop_window", (time.monotonic(), False))):
            for value, expected in [(None, "idle"), ("multiplayer_locked", "write_locked")]:
                reason.return_value = value
                cards = service.bridge._departments(0, config, True)
                self.assertEqual(next(c["state"] for c in cards if c["role"] == "economy"), expected)
            reason.return_value = None
            with patch.object(service.agents.runtime, "busy", side_effect=lambda key: key.startswith("economy-")):
                cards = service.bridge._departments(0, config, True)
                self.assertEqual(next(c["state"] for c in cards if c["role"] == "economy"), "working")
            catalog.assert_not_called()

    def test_startup_with_a_delegated_save_keeps_game_date_thread_alive(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        self.call("empire_selection", {"manage_player": True, "player_country_id": 0})
        service = self.service
        self.assertEqual(service.scheduler_state(), "manual")
        self.assertTrue(service.observations.game_date)
        self.assertEqual(service.observations.world(0).game_date, service.observations.game_date)
        service.start()
        marks = "agent_wake/" + service.session_id
        end = time.monotonic() + 8
        while service._thread.is_alive() and not service.store.get(marks, "0/clock") and time.monotonic() < end:
            time.sleep(.02)
        self.assertEqual(service.store.get(marks, "0/clock"), service.observations.game_date)
        self.assertEqual(service.status()["services"]["scheduler"], "running")
        service.prepare_shutdown()
        service._thread.join(5)
        self.assertEqual(service.status()["services"]["scheduler"], "inactive")

    def test_overview_and_galaxy_are_viewpoint_projections(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        overview = self.call("bridge/overview")
        self.assertEqual(overview["posture"], "war")
        self.assertEqual(overview["wars"][0]["opponents"][0]["name"], "Korrath Hegemony (fixture)")
        self.assertTrue(overview["economy"]["available"])
        self.assertIn("energy", {r["key"] for r in overview["economy"]["resources"]})
        self.assertEqual(overview["military"]["fleet_count"], 5)
        self.assertEqual({d["state"] for d in overview["departments"]}, {"disabled"})
        self.assertNotIn("research", {d["role"] for d in overview["departments"]})
        self.assertIn("research", overview)  # Science remains game data, not a department.
        self.assertFalse(overview["diplomacy"]["available"])
        # This deliberately sparse fixture has ownership but no colony/queue
        # records for economic profiles. Missing detail must not mean no colonies.
        raw = self.service.observations.visible(0)
        self.assertEqual(raw["domains"]["economy"]["planet_count"], 0)
        self.assertEqual(raw["domains"]["economy"]["planets"], [])
        self.assertEqual(overview["economy"]["colonies"], 6)
        self.assertEqual(overview["territory"]["colonies"], 6)
        self.assertIsNone(overview["economy"]["pops"])

        galaxy = self.call("bridge/galaxy")
        systems = galaxy["geometry"]["systems"]
        surveys = {row["id"]: row["surveyed"] for row in galaxy["dynamic"]["systems"]}
        self.assertEqual(overview["territory"]["systems_surveyed"], sum(surveys.values()))
        known = {s["system_id"] for s in self.service.visible(0)["domains"]["military"]["systems"]}
        self.assertEqual(surveys, {row["id"]: row["survey_status"] == "surveyed"
                                   for row in self.service.observations.galaxy_map(0)["systems"]
                                   if row["id"] in known})
        self.assertEqual({s["id"] for s in systems}, known)
        self.assertLess(len(systems), 140)  # undiscovered systems never leave the backend
        lanes = galaxy["geometry"]["hyperlanes"]
        self.assertTrue(all(a in known and b in known for a, b in lanes))
        observed = {s["system_id"]: s for s in raw["domains"]["military"]["systems"]}
        owners = {s["id"]: s["owner_country_id"] for s in galaxy["dynamic"]["systems"]}
        self.assertIn(0, owners.values())
        self.assertEqual(owners, {system: 0 if row.get("owned_by_owner") else row.get("owner_country_id")
                                 for system, row in observed.items()})
        # The fixture has legacy station/Fleet handles. Its raw queues cannot
        # supply foreign ownership absent from the typed, scoped observation.
        self.assertEqual(set(owners.values()), {0, None})
        again = self.call("bridge/galaxy?since=" + galaxy["geometry_key"])
        self.assertIsNone(again["geometry"])

    def test_colony_totals_use_ownership_not_economic_profile_coverage(self):
        self.establish()
        original = self.service.observations.visible(0)
        for profile_count in (0, 1, 6):
            with self.subTest(profile_count=profile_count):
                view = copy.deepcopy(original)
                view["domains"]["economy"]["planet_count"] = profile_count
                view["domains"]["economy"]["planets"] = [
                    {"planet_id": i} for i in range(profile_count)
                ]
                # Repeated ownership references across systems must not double count.
                owned_system = next(s for s in view["domains"]["military"]["systems"] if s["owned_planet_ids"])
                view["domains"]["military"]["systems"].append(copy.deepcopy(owned_system))
                with patch.object(self.service.observations, "visible", return_value=view):
                    result = self.service.bridge._observed_sections(0)
                self.assertEqual(result["economy"]["colonies"], 6)
                self.assertEqual(result["territory"]["colonies"], 6)

    def test_colony_totals_distinguish_empty_and_unavailable_ownership(self):
        self.establish()
        original = self.service.observations.visible(0)
        cases = [
            ({"systems": []}, {}, 0),
            ({}, {}, None),
            ({"systems": [{"system_id": 1}]}, {}, None),
            ({"systems": []}, {"military": "extraction failed"}, None),
        ]
        for military, errors, expected in cases:
            with self.subTest(military=military, errors=errors):
                view = {**original, "domains": {**original["domains"], "military": military}, "errors": errors}
                with patch.object(self.service.observations, "visible", return_value=view):
                    result = self.service.bridge._observed_sections(0)
                self.assertEqual(result["economy"]["colonies"], expected)
                self.assertEqual(result["territory"]["colonies"], expected)

    def test_private_routes_are_limited_to_the_player(self):
        self.establish()
        self.call("empire_selection", {"manage_player": False, "ai_country_ids": [1]})
        self.call("identity/confirm", {"country_id": 0})
        self.call("empires/1/state", expect=400)
        self.call("empires/1/chat", expect=400)
        self.call("diplomacy/1", expect=400)
        self.call("military/1", expect=400)
        health = self.call("empires/1/health")
        self.assertTrue(health["governed"])
        self.assertIn("model_not_configured:supreme", health["config_setup_errors"])
        self.assertEqual(self.call("empires/0/state")["country_id"], 0)

    def test_player_diplomacy_and_events(self):
        install_guard_provider(self.service)
        self.establish()
        self.call("empire_selection", {"manage_player": False, "ai_country_ids": [1, 2]})
        self.call("identity/confirm", {"country_id": 0})
        self.assertTrue(self.call("bridge/overview")["diplomacy"]["available"])
        view = self.call("diplomacy/0")
        controls = {i["country_id"]: i["control"] for i in view["identities"]}
        self.assertEqual(controls, {"0": "human", "1": "llm", "2": "llm"})
        sent = self.call(
            "diplomacy/0",
            {"action": "mail_send", "recipients": ["1"], "msg_type": "message", "visibility": "private",
             "content": "Greetings from the fixture.", "payload": {"subject": "Hello"},
             "request_id": "8b8a1d0e-6a4b-4b1e-9a43-6a1d2c3e4f50"},
        )
        self.assertIn(sent["status"], {"sent", "local"})
        self.call(
            "diplomacy/0",
            {"action": "mail_send", "recipients": ["1", "2"], "msg_type": "message", "visibility": "private",
             "content": "Two recipients", "payload": {}},
            expect=400,
        )
        events = self.call("events")
        kinds = [e["kind"] for e in events["events"]]
        self.assertIn("connection", kinds)
        seq = events["events"][0]["seq"]
        self.call("events/read", {"seqs": [seq]})
        refreshed = {e["seq"]: e for e in self.call("events")["events"]}
        self.assertTrue(refreshed[seq]["read"])
        self.assertFalse(refreshed[seq]["acknowledged"])

    def test_legacy_diplomacy_settings_use_local_without_blocking_other_preferences(self):
        install_guard_provider(self.service)
        self.establish()
        self.call("empire_selection", {"manage_player": False, "ai_country_ids": [1]})
        self.call("identity/confirm", {"country_id": 0})
        persisted = self.service.settings()
        persisted.pop("read_only_planning")
        kept = {"start_date": "2200.01.01", "policies": {"1": "Keep the peace"}}
        for mode in ("matrix_http", "lightweight-matrix", "astrbot_service", "astrbot_bridge", "offline", "memory"):
            with self.subTest(mode=mode):
                persisted["diplomacy"] = {
                    **kept, "transport_mode": mode, "matrix_homeserver": "https://matrix.invalid",
                    "matrix_user_id": "@legacy:example.invalid", "matrix_access_token": "test-only",
                    "astrbot_url": "https://legacy.invalid",
                }
                self.service.store.put("settings", "global", persisted)
                self.assertEqual(self.call("settings")["diplomacy"], kept)
                self.call("settings", {"diplomacy": {"transport_mode": mode}}, expect=400)
        view = self.call("diplomacy/0")
        self.assertEqual(view["mode"], "local")
        self.assertNotIn("transport_identity", view)
        self.call("settings", {"player_language": "zh-CN"})
        self.assertEqual(self.call("settings")["player_language"], "zh-CN")
        self.assertEqual(self.service.store.get("settings", "global")["diplomacy"], kept)
        self.call("settings", {"diplomacy": {"matrix_homeserver": "https://matrix.invalid"}}, expect=400)

    def test_execution_phases_and_startup(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        store, session = self.service.store, self.service.session_id
        for request_id, state in (("a", "provisional_pending_save"), ("b", "uncertain"), ("domain-c", "confirmed_domain_state")):
            store.claim_execution(request_id, session, 0, {"action_type": "move_fleet", "arguments": {}})
            store.finish_execution(request_id, {"accepted": state != "uncertain"}, state)
        phases = {e["request_id"]: (e["phase"], e["verification_tier"]) for e in self.call("bridge/executions")["executions"]}
        self.assertEqual(phases["a"], ("accepted", None))
        self.assertEqual(phases["b"], ("uncertain", None))
        self.assertEqual(phases["domain-c"], ("verified", "domain_state"))
        events = [e for e in self.call("events")["events"] if e["category"] == "execution"]
        self.assertTrue(any(e["kind"] == "execution_uncertain" and e["requires_attention"] for e in events))
        with patch.object(self.service.executor, "native_status", side_effect=RuntimeError("No native fixture")):
            startup = self.call("bridge/startup")
        states = {s["id"]: s["state"] for s in startup["steps"]}
        self.assertTrue(startup["ready"])
        self.assertEqual(states["identity"], "ok")
        self.assertEqual(states["native"], "unavailable")

    def test_latest_four_role_contract_rejects_retired_configuration_and_chat(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        expected = {"supreme_leader", "economy", "military", "diplomacy"}
        self.assertEqual({d["role"] for d in self.call("bridge/overview")["departments"]}, expected)
        self.assertEqual(set(self.call("empires/0/health")["roles"]), expected)
        for retired in ("coordinator", "research"):
            before = copy.deepcopy(self.service.jobs)
            self.call("empires/0/config", {"roles": {retired: {"model": {"model": "retired"}}}}, expect=400)
            self.call("empires/0/chat", {"role": retired, "message": "must not be redirected"}, expect=400)
            self.call(f"empires/0/chat?role={retired}", expect=400)
            self.assertEqual(before, self.service.jobs)

    def test_research_semantics_and_game_diplomacy_are_preserved(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        raw = self.service.observations.visible(0)
        raw["domains"]["research"] = {"fields": {
            "physics": {"slot_status": "selected", "progress_quality": "observed", "current": {"technology_id": "tech_x", "progress": 0, "queue_date_raw": "2200.01.01"}, "selection_started_at": None, "stored_research_points": 42},
            "society": {"slot_status": "empty", "progress_quality": "unknown", "current": None},
            "engineering": {"slot_status": "unknown", "progress_quality": "unknown", "current": None},
        }}
        with patch.object(self.service.observations, "visible", return_value=raw):
            observed = self.service.bridge._observed_sections(0)
        fields = {f["area"]: f for f in observed["research"]["fields"]}
        self.assertEqual(fields["physics"]["current"]["progress_points"], 0)
        self.assertIsNone(fields["physics"]["selection_started_at"])
        self.assertEqual(fields["physics"]["stored_research_points"], 42)
        self.assertEqual(fields["society"]["slot_status"], "empty")
        self.assertEqual(fields["engineering"]["slot_status"], "unknown")
        self.assertEqual(observed["game_diplomacy"]["treaty_state"]["status"], "unknown")

    def test_political_records_permissions_seq_and_independent_approval(self):
        install_guard_provider(self.service)
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        self.call("empire_selection", {"manage_player": False, "ai_country_ids": [1, 2]})
        self.call("diplomacy/0")
        source = {"kind": "operator_record", "reference": "bridge-contract-test"}
        commitment = self.call("diplomacy/0", {"action": "commitment_record", "counterparty_ids": ["1"], "text": "Discuss supply", "provenance": source})
        updated = self.call("diplomacy/0", {"action": "commitment_update", "commitment_id": commitment["commitment_id"], "state": "fulfilled", "evidence": source})
        self.assertEqual(updated["fulfillment"][0]["reference"], "bridge-contract-test")
        self.call("diplomacy/0", {"action": "relation_set", "to_country_id": "1", "state": "friendly", "score": 12, "provenance": source})
        self.call("diplomacy/0", {"action": "send_text", "room_id": "!unauthorized", "content": "forbidden"}, expect=400)
        draft = self.call("diplomacy/0", {"action": "joint_draft_create", "publication_type": "joint_statement", "title": "Bridge statement", "body": "Political intent only", "signatories": ["0", "1"]})
        approval = {"action": "joint_draft_approve", "draft_id": draft["draft_id"], "revision": draft["revision"], "document_hash": draft["document_hash"]}
        self.call("diplomacy/0", approval)
        self.call("diplomacy/0", {"action": "joint_draft_publish", "draft_id": draft["draft_id"]}, expect=400)
        # A separate authenticated peer acts through its actual adapter identity.
        self.service.async_runtime.run(self.service.diplomacy().execute(1, approval))
        self.call("diplomacy/0", {"action": "joint_draft_publish", "draft_id": draft["draft_id"]})
        view = self.call("diplomacy/0")
        doc = view["signed_documents"][0]
        self.assertEqual(doc["verification_kind"], "authenticated_independent_revision_approvals")
        self.assertFalse(doc["native_effect_verified"])
        self.assertEqual(set(doc["signed_by_country_ids"]), {"0", "1"})
        seqs = [m["seq"] for m in view["political_context"]["messages"]]
        self.assertEqual(seqs, sorted(set(seqs)))
        private = self.service.async_runtime.run(self.service.diplomacy().view_async(2))
        self.assertNotIn(commitment["commitment_id"], {c["commitment_id"] for c in private["commitments"]})

    def test_planning_hold_and_political_receipt_keep_their_meaning(self):
        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        self.service.store.event(self.service.session_id, 0, "diplomacy_trigger_planning_hold", {"trigger_id": "event-17", "error": "Invalid plan", "retryable": False})
        event = next(e for e in self.call("events")["events"] if e["kind"] == "diplomacy_trigger_planning_hold")
        self.assertTrue(event["requires_attention"])
        self.assertEqual(event["refs"]["trigger_id"], "event-17")
        self.assertFalse(event["planning"]["retryable"])
        self.service.store.claim_execution("domain-politics", self.service.session_id, 0, {"action_type": "diplomacy_action"})
        self.service.store.finish_execution("domain-politics", {"evidence": {"effect_scope": "galaxy_meeting", "native_effect_verified": False}}, "confirmed_domain_state")
        row = self.call("bridge/executions")["executions"][0]
        self.assertEqual(row["effect_scope"], "galaxy_meeting")
        self.assertFalse(row["native_effect_verified"])

    def test_all_nineteen_frontend_builders_match_actual_political_contracts(self):
        install_guard_provider(self.service)
        from ogas_galaxy_meeting.action_contracts import CONTRACTS, validate

        self.establish()
        self.call("identity/confirm", {"country_id": 0})
        self.call("empire_selection", {"manage_player": False, "ai_country_ids": [1]})
        self.call("diplomacy/0", {"action": "mail_send", "recipients": ["1"], "msg_type": "message", "visibility": "private", "content": "Contract fixture", "payload": {}})
        view = self.call("diplomacy/0")
        built = subprocess.run(["node", str(ROOT / "apps/desktop/tests/fixtures/diplomacy-contracts.mjs")],
                               input=json.dumps({"mail": view["notes"][0]["mail"], "me": view["country"]}),
                               capture_output=True, text=True, check=True)
        payloads = json.loads(built.stdout)
        self.assertEqual({p["action"] for p in payloads}, set(CONTRACTS))
        self.assertEqual(len(payloads), 19)
        for payload in payloads:
            action = payload.pop("action")
            with self.subTest(action=action):
                validate(action, payload)


@unittest.skipUnless(os.environ.get("OGAS_REAL_SAVES"), "set OGAS_REAL_SAVES to a directory of genuine saves")
class RealSaveTests(unittest.TestCase):
    def test_real_saves_parse_without_errors(self):
        # The caller selects the supported-version evidence corpus explicitly.
        # Do not silently add unrelated campaigns from the operator's Documents.
        with patch("iag.platform.bridge.default_save_roots", return_value=[]):
            found = scan_saves([os.environ["OGAS_REAL_SAVES"]])["saves"]
        self.assertTrue(found)
        with TemporaryDirectory() as temp:
            service = PlatformService(Path(temp))
            try:
                for save in found:
                    result = service.bridge.inspect({"save_path": save["path"], "follow_latest": False})
                    self.assertTrue(result["player_candidates"], save["path"])
                    player = result["player_candidates"][0]["country_id"]
                    service.bridge.confirm({"country_id": player})
                    overview = service.bridge.overview()
                    for section in ("economy", "research", "military"):
                        self.assertTrue(overview[section]["available"], (save["file"], section, overview[section]["error"]))
                    galaxy = service.bridge.galaxy()
                    self.assertTrue(galaxy["geometry"]["systems"])
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
