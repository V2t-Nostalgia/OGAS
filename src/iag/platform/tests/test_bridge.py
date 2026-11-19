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
from unittest.mock import patch

from apps.platform_backend.__main__ import make_server
from iag.platform.bridge import scan_saves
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

    def test_error_localization_metadata_preserves_http_validation_and_raw_text(self):
        reply = self.call("identity/confirm", {"country_id": 0}, expect=400)
        self.assertEqual(reply["error"], "Inspect a save before confirming the player's empire.")
        self.assertEqual(reply["error_message"], {"key": "platform.error.inspect_first", "params": {}})
        self.assertIsNone(self.call("identity")["identity"])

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
        known = {s["system_id"] for s in self.service.visible(0)["domains"]["military"]["systems"]}
        self.assertEqual({s["id"] for s in systems}, known)
        self.assertLess(len(systems), 140)  # undiscovered systems never leave the backend
        lanes = galaxy["geometry"]["hyperlanes"]
        self.assertTrue(all(a in known and b in known for a, b in lanes))
        owners = {s["owner_country_id"] for s in galaxy["dynamic"]["systems"]}
        self.assertIn(0, owners)
        self.assertTrue(owners - {0, None}, "neighbouring empires' borders resolve from starbases")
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
                owned_system = next(s for s in view["domains"]["military"]["systems"] if s["owned_colony_ids"])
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
