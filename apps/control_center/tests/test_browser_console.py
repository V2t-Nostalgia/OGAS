#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Imperial Auto Governor contributors
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in Chromium regressions; every HTTP request is fulfilled by local fixtures.

Run: IAG_BROWSER_TESTS=1 python scripts/validation/run_tests.py \
    --path apps/control_center/tests/test_browser_console.py
IAG_BROWSER_WEB_ROOT can point at an extracted revision for before/after evidence.
Install requirements-browser.txt and Chromium (or `python -m playwright install
chromium`). IAG_CHROMIUM selects a browser executable; IAG_BROWSER_EVIDENCE selects
the screenshot folder. These tests use synthetic data and Playwright's clock;
all requests, including mutations, are intercepted and never reach a service.
"""

from __future__ import annotations

import asyncio
import copy
import json
import mimetypes
import os
import shutil
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse


WEB_ROOT = Path(os.environ.get(
    "IAG_BROWSER_WEB_ROOT", Path(__file__).resolve().parents[1] / "web"
))
EVIDENCE = Path(os.environ.get("IAG_BROWSER_EVIDENCE", "/tmp/iag-browser-evidence"))
ECONOMY = "economy_governance"
FLEET = "fleet_operations"


def entry(number: int, content: str, **values: object) -> dict:
    return {
        "id": number, "role": "assistant", "kind": "message",
        "content": content, "created_at": "2026-10-13T10:00:00Z",
        "metadata": {}, **values,
    }


@unittest.skipUnless(os.environ.get("IAG_BROWSER_TESTS") == "1",
                     "Opt in with IAG_BROWSER_TESTS=1 (Playwright + Chromium).")
class BrowserConsoleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        from playwright.async_api import async_playwright

        self.playwright = await async_playwright().start()
        executable = os.environ.get("IAG_CHROMIUM") or shutil.which("chromium")
        self.browser = await self.playwright.chromium.launch(
            executable_path=executable, headless=True, args=["--no-sandbox"]
        )
        self.page = await self.browser.new_page(viewport={"width": 1440, "height": 1000})
        self.page.set_default_timeout(4000)
        self.errors: list[str] = []
        self.unhandled: list[str] = []
        self.posts: list[tuple[str, dict]] = []
        self.delays: list[dict] = []
        self.active = "alpha"
        self.status_count = 0
        self.running = False
        self.stop = False
        self.autonomy_mode = "paused"
        self.proxy_running = True
        self.execution_settings = {
            "execution_mode": "session_proxy", "fixed_click_guard_enabled": False,
            "require_fresh_save_seconds": 900, "maximum_constructions_per_turn": 3,
        }
        self.archived_beta = False
        self.bound = "alpha"
        self.campaign_titles = {"alpha": "ALPHA", "beta": "BETA"}
        self.history = {
            (campaign, application): [entry(1, campaign + ":" + application)]
            for campaign in ("alpha", "beta") for application in (ECONOMY, FLEET)
        }
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        await self.page.route("**/*", self.route)
        await self.page.clock.install()
        await self.page.goto("http://console.test/")
        await self.page.wait_for_function("initialized && loadedConversationId !== null")

    async def asyncTearDown(self) -> None:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        if self._testMethodName == "test_responsive_layout_and_runtime_state":
            await self.page.screenshot(path=str(EVIDENCE / "console-final.png"), full_page=True)
        await self.browser.close()
        await self.playwright.stop()
        self.assertEqual(self.unhandled, [], "Unexpected request escaped fixture contract")
        self.assertEqual(self.errors, [], "Uncaught browser error")

    def catalog(self) -> dict:
        return {
            "active_conversation_id": self.active,
            "binding": {"state": "ready", "current_bound_conversation_id": self.bound,
                        "current_campaign_label": "测试战役", "execution_allowed": True},
            "conversations": [
                {"conversation_id": name, "title": self.campaign_titles[name], "active": self.active == name,
                 "archived": name == "beta" and self.archived_beta,
                 "campaign_label": "测试战役", "stored_messages": self.status_count,
                 "last_game_date": "2200.01.01"}
                for name in ("alpha", "beta")
            ],
        }

    def contacts(self) -> list[dict]:
        return [
            {"application_id": app, "display_name": name, "tools_enabled": True,
             "conversation_supported": True, "running": self.running,
             "last_message_id": max(item["id"] for item in self.history[(self.active, app)]),
             "last_message_preview": f"运行记录 {self.status_count}", "message_count": 1}
            for app, name in ((ECONOMY, "帝国经济总管"), (FLEET, "舰队指挥官"))
        ]

    def status(self) -> dict:
        self.status_count += 1
        return {
            "conversations": self.catalog(), "conversation": {"conversation_id": self.active},
            "campaign_binding": {"execution_allowed": True},
            "job": {"state": "running" if self.running else "idle", "kind": "测试任务"},
            "emergency_stop_requested": self.stop,
            "network": {"confidence": "offline"},
            "autonomy": {"mode": self.autonomy_mode},
            "execution_settings": self.execution_settings,
            "latest_run": {"manifest": {"action": {"type": "build_building"}}},
            "save_ingest": {"review_interval_months": 1},
            "model": self.model(),
            "strategy": {"game_date": "2200.01.01", "decade": {"current": {
                "text": "现有计划", "plan_id": "plan-alpha", "start_year": 2200, "end_year": 2209}},
                "emergency": {"active": True, "title": "原始事件", "directive": "原始指令"}},
            "session_proxy": {"running": self.proxy_running, "flow_candidates": [{
                "candidate_id": "candidate-one", "local_ip": "127.0.0.1", "local_port": 10001,
                "host_ip": "127.0.0.2", "host_port": 10002, "reliable_observed": True,
                "outbound_packets": self.status_count, "inbound_packets": self.status_count}]},
            "fleet_state": {"available": True, "fleets": [{
                "fleet_id": 7, "display_name_hint": "第一舰队", "military_power": self.status_count,
                "d32c_move_verified_family": True, "permission": {"allow_move": False}}]},
        }

    def model(self) -> dict:
        return {
            "application_agents": self.contacts(), "active_application_id": ECONOMY,
            "applications": [{"application_id": ECONOMY, "display_name_zh": "帝国经济总管"}],
            "model_pools": [{"pool_id": "pool-one", "display_name": "测试模型池", "endpoints": [{
                "endpoint_id": "endpoint-one", "model_id": "fixture-model", "model": "fixture-model",
                "display_name": "测试端点", "enabled": True, "base_url": "http://model.invalid",
                "provider": "chat_completions_compatible", "priority": 1}]}],
            "application_model_profiles": [{"profile_id": "profile-one", "application_id": ECONOMY,
                "display_name": "测试配置", "pool_id": "pool-one", "model_id": "fixture-model"}],
            "application_model_bindings": {ECONOMY: "profile-one"},
            "model_pool_health_catalog": {"pool-one": {"endpoints": [{"endpoint_id": "endpoint-one",
                "status": "available" if self.status_count % 2 else "unknown"}]}},
        }

    async def route(self, route) -> None:
        url = urlparse(route.request.url)
        path = url.path
        if url.netloc != "console.test":
            self.unhandled.append(route.request.url)
            await route.abort()
            return
        delay = next((item for item in self.delays if path == item["path"]), None)
        if delay:
            self.delays.remove(delay)
        code = 200
        if path == "/api/status":
            payload = self.status()
        elif path == "/api/prompt":
            payload = {"text": "测试战略提示词", "versions": []}
        elif path == "/api/conversations":
            payload = self.catalog()
        elif path == "/api/conversation":
            query = parse_qs(url.query)
            app = query.get("application_id", [ECONOMY])[0]
            after = int(query.get("after_id", [0])[0])
            payload = {"conversation_id": self.active, "application_id": app,
                       "application_display_name": app, "applications": self.contacts(),
                       "messages": [item for item in self.history[(self.active, app)]
                                    if item["id"] > after]}
        elif route.request.method == "POST":
            body = route.request.post_data_json
            self.posts.append((path, body))
            if path == "/api/conversations/switch":
                self.active = body["conversation_id"]
                payload = self.catalog()
            elif path == "/api/conversations/create":
                self.active = "beta"
                self.campaign_titles["beta"] = body["title"]
                payload = self.catalog()
            elif path == "/api/conversations/rename":
                self.campaign_titles[body["conversation_id"]] = body["title"]
                payload = self.catalog()
            elif path == "/api/conversations/bind-current":
                self.bound = body["conversation_id"]
                payload = self.catalog()
            elif path == "/api/conversation/message":
                payload = {"state": "running"}
            elif path == "/api/emergency-stop":
                self.stop = True
                payload = {"success": True}
            elif path == "/api/fleet-permission":
                payload = {"success": True}
            elif path == "/api/execution-settings":
                if not delay or delay.get("code", 200) == 200:
                    self.execution_settings.update(body)
                payload = {"saved": True, **self.execution_settings}
            elif path == "/api/autonomy":
                self.autonomy_mode = body["mode"]
                payload = {"saved": True}
            else:
                # No execution endpoint is permitted by this test fixture.
                self.unhandled.append(path)
                payload = {"error": "Unexpected mutation"}
                code = 400
        else:
            file = WEB_ROOT / (path.lstrip("/") or "index.html")
            if file.is_file() and file.parent == WEB_ROOT:
                await route.fulfill(body=file.read_bytes(),
                                    content_type=mimetypes.guess_type(file.name)[0] or "text/plain")
                return
            self.unhandled.append(path)
            await route.abort()
            return
        payload = copy.deepcopy(payload)
        if delay:
            delay["started"].set()
            await delay["release"].wait()
            payload = delay.get("payload", payload)
            code = delay.get("code", code)
        await route.fulfill(status=code, body=json.dumps(payload), content_type="application/json")

    def delay(self, path: str, **values: object) -> dict:
        item = {"path": path, "started": asyncio.Event(), "release": asyncio.Event(), **values}
        self.delays.append(item)
        return item

    async def poll(self) -> None:
        await self.page.evaluate("Promise.all([refresh(), loadConversation()])")

    async def load_legacy_configuration(self) -> None:
        self.execution_settings["execution_mode"] = "carrier_click"
        await self.page.reload()
        await self.page.wait_for_function("initialized && loadedConversationId !== null")

    async def test_retired_click_ui_is_absent_and_old_mode_remains_explicit(self) -> None:
        await self.load_legacy_configuration()
        self.assertEqual(await self.page.locator(
            "#execution-mode option"
        ).evaluate_all("nodes => nodes.map(node => node.value)"), ["", "session_proxy"])
        self.assertEqual(await self.page.locator(
            "#carrier-calibration, #capture-screen, #commit-calibration, "
            "#test-calibration, #calibration-image, #fixed-click-guard-enabled"
        ).count(), 0)
        self.assertTrue(await self.page.is_visible("#legacy-execution-notice"))
        self.assertIn("尚未迁移", await self.page.inner_text("#legacy-execution-title"))
        self.assertEqual(await self.page.input_value("#execution-mode"), "")
        await self.page.fill("#chat-input", "旧模式中的未发送草稿")
        for _ in range(3):
            await self.poll()
        self.assertEqual(await self.page.input_value("#chat-input"), "旧模式中的未发送草稿")
        self.assertTrue(await self.page.is_disabled("#execute-button"))
        self.assertTrue(await self.page.is_disabled("#send-message"))
        self.assertTrue(await self.page.locator(
            '#autonomy-mode option[value="execute"]'
        ).evaluate("node => node.disabled"))
        self.assertFalse(await self.page.is_disabled("#plan-button"))
        self.assertFalse(await self.page.is_disabled("#review-button"))
        self.assertFalse(await self.page.is_disabled("#stop-button"))
        # Existing live proxy state stays visible even under a legacy setting.
        self.assertTrue(await self.page.is_visible("#session-proxy-settings"))
        self.assertFalse(await self.page.is_disabled("#stop-session-proxy"))
        await self.page.locator(f'[data-application-id="{FLEET}"]').click()
        self.assertFalse(await self.page.is_disabled("#send-message"))
        self.assertEqual(self.posts, [])
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        await self.page.screenshot(path=str(EVIDENCE / "retired-click-desktop.png"))
        await self.page.set_viewport_size({"width": 390, "height": 900})
        self.assertLessEqual(await self.page.evaluate("document.documentElement.scrollWidth"), 391)
        await self.page.screenshot(path=str(EVIDENCE / "retired-click-mobile.png"))

    async def test_legacy_other_settings_save_does_not_select_an_execution_mode(self) -> None:
        await self.load_legacy_configuration()
        await self.page.fill("#fresh-save-seconds", "600")
        await self.page.select_option("#maximum-constructions", "2")
        for _ in range(3):
            await self.poll()
        await self.page.click("#save-execution-settings")
        await self.page.wait_for_function("!executionSettingsSavePending")
        self.assertEqual(len(self.posts), 1)
        path, body = self.posts[0]
        self.assertEqual(path, "/api/execution-settings")
        self.assertNotIn("execution_mode", body)
        self.assertNotIn("fixed_click_guard_enabled", body)
        self.assertEqual(body["require_fresh_save_seconds"], 600)
        self.assertEqual(body["maximum_constructions_per_turn"], 2)
        self.assertEqual(self.execution_settings["execution_mode"], "carrier_click")
        self.assertFalse(self.execution_settings["fixed_click_guard_enabled"])
        self.assertTrue(await self.page.is_visible("#legacy-execution-notice"))

    async def test_explicit_proxy_selection_survives_polls_and_requires_save(self) -> None:
        self.proxy_running = False
        await self.load_legacy_configuration()
        self.assertFalse(await self.page.is_visible("#session-proxy-settings"))
        await self.page.select_option("#execution-mode", "session_proxy")
        for _ in range(3):
            await self.poll()
        self.assertEqual(await self.page.input_value("#execution-mode"), "session_proxy")
        self.assertIn("尚未保存", await self.page.inner_text("#execution-mode-status"))
        self.assertTrue(await self.page.is_disabled("#execute-button"))
        self.assertTrue(await self.page.is_disabled("#start-session-proxy"))
        self.assertTrue(await self.page.is_disabled("#send-message"))
        self.assertEqual(self.posts, [])
        await self.page.click("#save-execution-settings")
        await self.page.wait_for_function("webExecutionModeAvailable()")
        self.assertEqual([path for path, _ in self.posts], ["/api/execution-settings"])
        self.assertEqual(self.posts[0][1]["execution_mode"], "session_proxy")
        self.assertNotIn("fixed_click_guard_enabled", self.posts[0][1])
        self.assertFalse(await self.page.is_visible("#legacy-execution-notice"))
        self.assertFalse(await self.page.is_disabled("#send-message"))
        self.assertFalse(await self.page.is_disabled("#execute-button"))
        self.assertFalse(await self.page.is_disabled("#start-session-proxy"))
        self.assertFalse(self.proxy_running)
        self.assertEqual(self.autonomy_mode, "paused")

    async def test_failed_mode_save_preserves_selection_without_activating_it(self) -> None:
        await self.load_legacy_configuration()
        await self.page.select_option("#execution-mode", "session_proxy")
        delay = self.delay("/api/execution-settings", code=503,
                           payload={"error": "执行设置保存失败"})
        await self.page.click("#save-execution-settings")
        await asyncio.wait_for(delay["started"].wait(), 3)
        for _ in range(3):
            await self.poll()
        self.assertTrue(await self.page.is_disabled("#save-execution-settings"))
        delay["release"].set()
        await self.page.wait_for_function("!executionSettingsSavePending")
        self.assertEqual(await self.page.input_value("#execution-mode"), "session_proxy")
        self.assertTrue(await self.page.is_disabled("#send-message"))
        self.assertIn("尚未保存", await self.page.inner_text("#execution-mode-status"))
        self.assertEqual(self.execution_settings["execution_mode"], "carrier_click")
        self.assertEqual(len(self.posts), 1)

    async def test_server_mode_change_preserves_other_drafts_and_unknown_mode_is_explicit(self) -> None:
        await self.page.fill("#fresh-save-seconds", "660")
        self.execution_settings["execution_mode"] = "carrier_click"
        await self.poll()
        self.assertEqual(await self.page.input_value("#execution-mode"), "")
        self.assertTrue(await self.page.is_disabled("#send-message"))
        self.execution_settings["execution_mode"] = "unknown_future_mode"
        for _ in range(3):
            await self.poll()
        self.assertEqual(await self.page.input_value("#execution-mode"), "")
        self.assertIn("不受本页面支持", await self.page.inner_text("#execution-mode-status"))
        self.assertEqual(await self.page.input_value("#fresh-save-seconds"), "660")
        self.assertEqual(self.posts, [])

    async def test_legacy_autonomy_stays_visible_and_can_pause_or_emergency_stop(self) -> None:
        self.autonomy_mode = "execute"
        await self.load_legacy_configuration()
        self.assertIn("自主建设已启用", await self.page.inner_text("#autonomy-state"))
        self.assertTrue(await self.page.is_disabled("#review-button"))
        self.assertTrue(await self.page.is_disabled("#save-autonomy"))
        self.assertEqual(self.posts, [])
        await self.page.click("#stop-button")
        await self.page.wait_for_function("document.querySelector('#stop-button').disabled")
        self.assertTrue(self.stop)
        self.assertTrue(await self.page.is_disabled("#clear-stop-button"))
        await self.page.select_option("#autonomy-mode", "paused")
        await self.page.click("#save-autonomy")
        await self.page.wait_for_function("latestStatus.autonomy.mode === 'paused'")
        self.assertEqual(self.autonomy_mode, "paused")
        self.assertEqual([path for path, _ in self.posts], ["/api/emergency-stop", "/api/autonomy"])
        self.assertEqual(self.execution_settings["execution_mode"], "carrier_click")

    async def test_three_polls_preserve_blurred_drafts_and_node_identity(self) -> None:
        await self.page.select_option("#campaign-binding-target", "beta")
        await self.page.select_option("#autonomy-mode", "advisory")
        await self.page.select_option("#save-review-interval", "3")
        await self.page.locator("#strategy-console").evaluate("node => node.open = true")
        await self.page.fill("#strategic-emergency-title", "新事件草稿")
        await self.page.fill("#decade-plan", "尚未保存的十年计划")
        await self.page.fill("#chat-input", "聊天草稿")
        await self.page.locator("#chat-input").blur()
        await self.page.evaluate("window.savedContact = document.querySelector('[data-application-id=\"fleet_operations\"]')")
        before = self.status_count
        await self.page.clock.run_for(6100)
        await self.page.wait_for_function("Number(document.querySelector('.campaign-card-meta').textContent.match(/(\\d+) 条/)[1]) >= " + str(before + 3))
        self.assertGreaterEqual(self.status_count - before, 3)
        self.assertEqual(await self.page.input_value("#campaign-binding-target"), "beta")
        self.assertEqual(await self.page.input_value("#autonomy-mode"), "advisory")
        self.assertEqual(await self.page.input_value("#save-review-interval"), "3")
        self.assertEqual(await self.page.input_value("#strategic-emergency-title"), "新事件草稿")
        self.assertEqual(await self.page.input_value("#decade-plan"), "尚未保存的十年计划")
        self.assertEqual(await self.page.input_value("#chat-input"), "聊天草稿")
        self.assertTrue(await self.page.evaluate("window.savedContact === document.querySelector('[data-application-id=\"fleet_operations\"]')"))

    async def test_model_drafts_and_endpoint_pointer_survive_live_health_updates(self) -> None:
        await self.page.fill("#application-profile-name", "未保存配置名称")
        await self.page.click("#open-model-catalog")
        await self.page.fill("#catalog-pool-name", "未保存模型池名称")
        target = self.page.locator(".catalog-endpoint-card").first
        bounds = await target.bounding_box()
        assert bounds is not None
        await self.page.mouse.move(bounds["x"] + 20, bounds["y"] + 20)
        await self.page.mouse.down()
        for _ in range(3):
            await self.poll()
        self.assertEqual(await self.page.input_value("#catalog-pool-name"), "未保存模型池名称")
        await self.page.mouse.up()
        await self.page.wait_for_function("!document.querySelector('#model-endpoint-editor').hidden")
        await self.page.fill("#base-url", "https://draft.invalid/v1")
        await self.page.locator("#base-url").blur()
        for _ in range(3):
            await self.poll()
        self.assertEqual(await self.page.input_value("#base-url"), "https://draft.invalid/v1")
        self.assertEqual(await self.page.input_value("#application-profile-name"), "未保存配置名称")
        self.assertEqual(self.posts, [])

    async def test_pointer_click_survives_changing_poll(self) -> None:
        target = self.page.locator(f'[data-application-id="{FLEET}"]')
        await target.scroll_into_view_if_needed()
        bounds = await target.bounding_box()
        assert bounds is not None
        await self.page.mouse.move(bounds["x"] + 20, bounds["y"] + 20)
        await self.page.mouse.down()
        await self.poll()
        await self.page.mouse.up()
        await self.page.wait_for_function(f'selectedConversationApplicationId === "{FLEET}"')

    async def test_late_campaign_response_cannot_replace_new_thread(self) -> None:
        self.history[("alpha", ECONOMY)].append(entry(2, "OLD CAMPAIGN LATE"))
        delay = self.delay("/api/conversation")
        old_request = asyncio.create_task(self.page.evaluate("loadConversation(true)"))
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.locator('[data-conversation-id="beta"] .campaign-card-title').click()
        await self.page.wait_for_function("loadedConversationId === 'beta'")
        delay["release"].set()
        await old_request
        self.assertNotIn("OLD CAMPAIGN LATE", await self.page.inner_text("#conversation-log"))
        self.assertIn("beta:", await self.page.inner_text("#conversation-log"))

    async def test_application_switch_and_reversed_responses(self) -> None:
        delay = self.delay("/api/conversation")
        old_request = asyncio.create_task(self.page.evaluate("loadConversation()"))
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.locator(f'[data-application-id="{FLEET}"]').click()
        await self.page.wait_for_function(f'loadedConversationApplicationId === "{FLEET}"')
        delay["release"].set()
        await old_request
        self.assertNotIn(ECONOMY, await self.page.inner_text("#conversation-log"))
        self.assertIn(FLEET, await self.page.inner_text("#conversation-log"))

    async def test_same_thread_reversed_responses_keep_newest_contact_and_messages(self) -> None:
        self.history[("alpha", ECONOMY)].append(entry(2, "SECOND"))
        delay = self.delay("/api/conversation")
        old_request = asyncio.create_task(self.page.evaluate("loadConversation()"))
        await asyncio.wait_for(delay["started"].wait(), 3)
        self.status_count += 20
        self.history[("alpha", ECONOMY)].append(entry(3, "THIRD"))
        await self.page.evaluate("loadConversation()")
        preview = await self.page.locator(f'[data-application-id="{ECONOMY}"] .application-contact-preview').inner_text()
        delay["release"].set()
        await old_request
        self.assertEqual(await self.page.locator(f'[data-application-id="{ECONOMY}"] .application-contact-preview').inner_text(), preview)
        self.assertEqual(await self.page.locator(".conversation-message").evaluate_all("nodes => nodes.map(node => node.dataset.messageId)"), ["1", "2", "3"])

    async def test_delayed_status_cannot_revert_campaign_switch(self) -> None:
        delay = self.delay("/api/status")
        old_request = asyncio.create_task(self.page.evaluate("refresh()"))
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.locator('[data-conversation-id="beta"]').click()
        await self.page.wait_for_function("loadedConversationId === 'beta'")
        delay["release"].set()
        await old_request
        self.assertEqual(await self.page.evaluate("activeConversationId"), "beta")
        self.assertIn("beta:", await self.page.inner_text("#conversation-log"))

    async def test_campaign_create_rename_and_binding_ignore_older_status(self) -> None:
        delay = self.delay("/api/status")
        old_request = asyncio.create_task(self.page.evaluate("refresh()"))
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.click("#new-campaign")
        await self.page.fill("#campaign-title-input", "NEW CAMPAIGN")
        await self.page.click("#campaign-editor-save")
        await self.page.wait_for_function("loadedConversationId === 'beta'")
        delay["release"].set()
        await old_request
        self.assertEqual(await self.page.evaluate("activeConversationId"), "beta")
        delay = self.delay("/api/status")
        old_request = asyncio.create_task(self.page.evaluate("refresh()"))
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.locator('[data-conversation-id="beta"] .campaign-card-actions button').first.click()
        await self.page.fill("#campaign-title-input", "RENAMED CAMPAIGN")
        await self.page.click("#campaign-editor-save")
        await self.page.wait_for_function("document.querySelector('#conversation-title').textContent.includes('RENAMED')")
        delay["release"].set()
        await old_request
        self.assertIn("RENAMED", await self.page.inner_text("#conversation-title"))
        delay = self.delay("/api/status")
        old_request = asyncio.create_task(self.page.evaluate("refresh()"))
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.select_option("#campaign-binding-target", "beta")
        self.page.once("dialog", lambda dialog: dialog.accept())
        await self.page.click("#apply-campaign-binding")
        await self.page.wait_for_function("campaignCatalog.binding.current_bound_conversation_id === 'beta'")
        delay["release"].set()
        await old_request
        self.assertEqual(await self.page.evaluate("campaignCatalog.binding.current_bound_conversation_id"), "beta")

    async def test_drafts_roundtrip_between_campaigns_and_applications(self) -> None:
        await self.page.fill("#chat-input", "ALPHA ECONOMY DRAFT")
        await self.page.locator(f'[data-application-id="{FLEET}"]').click()
        await self.page.fill("#chat-input", "ALPHA FLEET DRAFT")
        await self.page.locator(f'[data-application-id="{ECONOMY}"]').click()
        self.assertEqual(await self.page.input_value("#chat-input"), "ALPHA ECONOMY DRAFT")
        await self.page.locator('[data-conversation-id="beta"]').click()
        await self.page.wait_for_function("loadedConversationId === 'beta'")
        self.assertEqual(await self.page.input_value("#chat-input"), "")
        await self.page.fill("#chat-input", "BETA ECONOMY DRAFT")
        await self.page.locator('[data-conversation-id="alpha"]').click()
        await self.page.wait_for_function("loadedConversationId === 'alpha'")
        self.assertEqual(await self.page.input_value("#chat-input"), "ALPHA ECONOMY DRAFT")
        await self.page.locator(f'[data-application-id="{FLEET}"]').click()
        self.assertEqual(await self.page.input_value("#chat-input"), "ALPHA FLEET DRAFT")

    async def test_pending_send_switch_application_preserves_both_drafts(self) -> None:
        delay = self.delay("/api/conversation/message")
        await self.page.fill("#chat-input", "ECONOMY REQUEST")
        await self.page.click("#send-message")
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.fill("#chat-input", "ECONOMY NEXT DRAFT")
        await self.page.locator(f'[data-application-id="{FLEET}"]').click()
        await self.page.fill("#chat-input", "FLEET DRAFT")
        # The active campaign is implicit in the API; do not switch it while
        # an acknowledgement is outstanding. Application identity is explicit.
        await self.page.locator('[data-conversation-id="beta"]').dispatch_event("click")
        self.assertEqual(await self.page.evaluate("activeConversationId"), "alpha")
        delay["release"].set()
        await self.page.wait_for_function("!document.querySelector('#send-message').disabled")
        self.assertEqual(await self.page.input_value("#chat-input"), "FLEET DRAFT")
        await self.page.locator(f'[data-application-id="{ECONOMY}"]').click()
        self.assertEqual(await self.page.input_value("#chat-input"), "ECONOMY NEXT DRAFT")
        self.assertEqual(self.posts[0][1]["application_id"], ECONOMY)
        self.assertEqual(self.posts[0][1]["expected_conversation_id"], "alpha")

    async def test_send_preserves_new_draft_and_prevents_duplicate_submission(self) -> None:
        delay = self.delay("/api/conversation/message")
        await self.page.fill("#chat-input", "原始请求")
        await self.page.click("#send-message")
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.fill("#chat-input", "等待期间的新草稿")
        await self.page.press("#chat-input", "Enter")
        await self.poll()
        delay["release"].set()
        await self.page.wait_for_function("!document.querySelector('#send-message').disabled")
        await self.page.wait_for_timeout(50)
        self.assertEqual(await self.page.input_value("#chat-input"), "等待期间的新草稿")
        self.assertEqual(len([path for path, _ in self.posts if path.endswith("/message")]), 1)

    async def test_ime_enter_does_not_send(self) -> None:
        await self.page.fill("#chat-input", "输入中文")
        await self.page.locator("#chat-input").dispatch_event(
            "keydown", {"key": "Enter", "isComposing": True, "keyCode": 229}
        )
        await self.page.wait_for_timeout(30)
        self.assertEqual(self.posts, [])
        await self.page.locator("#chat-input").dispatch_event("compositionstart")
        await self.page.press("#chat-input", "Enter")
        await self.page.locator("#chat-input").dispatch_event("compositionend")
        self.assertEqual(self.posts, [])
        await self.page.fill("#chat-input", "第一行")
        await self.page.press("#chat-input", "Shift+Enter")
        await self.page.type("#chat-input", "第二行")
        self.assertEqual(await self.page.input_value("#chat-input"), "第一行\n第二行")
        self.assertEqual(self.posts, [])

    async def test_failure_restores_original_without_automatic_retry(self) -> None:
        delay = self.delay("/api/conversation/message", code=503,
                           payload={"error": "测试连接中断"})
        await self.page.fill("#chat-input", "需要保留的请求")
        await self.page.click("#send-message")
        await asyncio.wait_for(delay["started"].wait(), 3)
        delay["release"].set()
        await self.page.wait_for_function("document.querySelector('#composer-status')?.dataset.state === 'error'")
        self.assertEqual(await self.page.input_value("#chat-input"), "需要保留的请求")
        self.assertIn("测试连接中断", await self.page.inner_text("#composer-status"))
        await self.poll()
        self.assertEqual(len(self.posts), 1)

    async def test_send_failure_keeps_new_draft_and_original_is_recoverable(self) -> None:
        delay = self.delay("/api/conversation/message", code=503,
                           payload={"error": "连接断开"})
        await self.page.fill("#chat-input", "ORIGINAL REQUEST")
        await self.page.click("#send-message")
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.fill("#chat-input", "NEW DRAFT")
        delay["release"].set()
        await self.page.wait_for_function("document.querySelector('#composer-status')?.dataset.state === 'error'")
        self.assertEqual(await self.page.input_value("#chat-input"), "NEW DRAFT")
        await self.page.locator("#failed-message-recovery summary").click()
        self.assertEqual(await self.page.inner_text("#failed-message-text"), "ORIGINAL REQUEST")
        self.assertEqual(len(self.posts), 1)
        # Explicitly sending the newer draft must not discard the failed text.
        await self.page.click("#send-message")
        await self.page.wait_for_function("document.querySelector('#composer-status').dataset.state === 'sent'")
        self.assertEqual(await self.page.inner_text("#failed-message-text"), "ORIGINAL REQUEST")
        await self.page.fill("#chat-input", "NEXT DRAFT")
        await self.page.click("#restore-failed-message")
        self.assertEqual(await self.page.input_value("#chat-input"), "NEXT DRAFT\n\nORIGINAL REQUEST")
        self.assertEqual([body["text"] for path, body in self.posts], ["ORIGINAL REQUEST", "NEW DRAFT"])

    async def test_pending_permission_survives_poll_and_failure_restores_confirmed_state(self) -> None:
        delay = self.delay("/api/fleet-permission", code=503,
                           payload={"error": "权限保存未确认"})
        checkbox = self.page.locator('[data-permission="allow_move"]')
        await checkbox.check()
        await asyncio.wait_for(delay["started"].wait(), 3)
        await self.page.evaluate("window.savedCheckbox = document.querySelector('[data-permission=allow_move]')")
        for _ in range(3):
            await self.poll()
        self.assertTrue(await checkbox.is_checked())
        self.assertTrue(await checkbox.is_disabled())
        self.assertTrue(await self.page.evaluate("window.savedCheckbox === document.querySelector('[data-permission=allow_move]')"))
        failed_refresh = self.delay("/api/status", code=503, payload={"error": "状态读取失败"})
        failed_refresh["release"].set()
        delay["release"].set()
        await self.page.wait_for_function("document.querySelector('#status-sync-state').dataset.state === 'error'")
        self.assertFalse(await checkbox.is_checked())
        self.assertFalse(await checkbox.is_disabled())
        self.assertEqual(len(self.posts), 1)

    async def test_removed_binding_draft_is_not_silently_changed_to_unbind(self) -> None:
        await self.page.select_option("#campaign-binding-target", "beta")
        self.archived_beta = True
        await self.poll()
        self.assertEqual(await self.page.input_value("#campaign-binding-target"), "beta")
        self.assertTrue(await self.page.is_disabled("#apply-campaign-binding"))
        self.assertIn("不可用", await self.page.inner_text("#campaign-binding-message"))
        await self.page.select_option("#campaign-binding-target", "alpha")
        self.assertEqual(await self.page.input_value("#campaign-binding-target"), "alpha")

    async def test_conversation_error_is_visible_and_retry_only_reads(self) -> None:
        delay = self.delay("/api/conversation", code=503, payload={"error": "会话服务离线"})
        delay["release"].set()
        await self.poll()
        self.assertIn("会话服务离线", await self.page.inner_text("#conversation-sync-state"))
        self.assertIn("alpha:", await self.page.inner_text("#conversation-log"))
        await self.page.click("#retry-conversation")
        await self.page.wait_for_function("document.querySelector('#conversation-sync-state').dataset.state === 'ready'")
        self.assertEqual(self.posts, [])

    async def test_invalid_status_keeps_true_runtime_snapshot_and_reports_error(self) -> None:
        initial = self.delay("/api/status")
        await self.page.reload()
        await asyncio.wait_for(initial["started"].wait(), 3)
        await self.page.fill("#chat-input", "状态尚未返回时的草稿")
        await self.page.press("#chat-input", "Enter")
        self.assertTrue(await self.page.is_disabled("#send-message"))
        self.assertFalse(await self.page.is_disabled("#stop-button"))
        self.assertEqual(self.posts, [])
        initial["release"].set()
        await self.page.wait_for_function("initialized && loadedConversationId !== null")
        self.assertEqual(await self.page.input_value("#chat-input"), "状态尚未返回时的草稿")
        self.running = True
        await self.poll()
        delay = self.delay("/api/status", payload={"unexpected": "shape"})
        delay["release"].set()
        await self.page.evaluate("refresh()")
        self.assertIn("运行中", await self.page.inner_text("#job-state"))
        self.assertTrue(await self.page.is_disabled("#send-message"))
        self.assertIn("上次快照", await self.page.inner_text("#status-sync-state"))
        self.assertFalse(await self.page.is_disabled("#stop-button"))

    async def test_protocol_command_pointer_survives_fixture_refresh(self) -> None:
        payload = {
            "state": {"live_active": True, "phase": "waiting_for_room"},
            "actions": {"can_edit_plan": False},
            "plan": {"game_version": "fixture", "scenarios": [
                {"id": "one", "action": "fixture_one", "enabled": True},
                {"id": "two", "action": "fixture_two", "enabled": True},
            ]},
            "catalog": {"commands": []},
        }
        await self.page.evaluate("payload => {renderProtocolSuite(payload); document.querySelector('#protocol-suite-dialog').showModal();}", payload)
        target = self.page.locator(".protocol-command-item").nth(1)
        bounds = await target.bounding_box()
        assert bounds is not None
        await self.page.mouse.move(bounds["x"] + 20, bounds["y"] + 20)
        await self.page.mouse.down()
        payload["state"]["workflow_message"] = "fixture refresh"
        await self.page.evaluate("payload => renderProtocolSuite(payload)", payload)
        await self.page.mouse.up()
        self.assertEqual(await self.page.evaluate("selectedProtocolScenarioId"), "two")
        self.assertEqual(self.posts, [])

    async def test_long_history_keeps_reader_position_and_audit_details(self) -> None:
        self.history[("alpha", ECONOMY)] = [entry(i, (f"第 {i} 条记录。" * 25)) for i in range(1, 65)]
        self.history[("alpha", ECONOMY)].append(entry(
            65, "动作等待房主确认。", role="tool", kind="tool_result", tool_name="build_building",
            metadata={"success": False, "run_id": "fixture-run-65", "application_id": ECONOMY}
        ))
        await self.page.evaluate("loadConversation(true)")
        await self.page.locator("#conversation-log").evaluate("node => node.scrollTop = 300")
        before = await self.page.locator("#conversation-log").evaluate("node => node.scrollTop")
        self.history[("alpha", ECONOMY)].append(entry(66, "新的消息"))
        await self.poll()
        self.assertAlmostEqual(await self.page.locator("#conversation-log").evaluate("node => node.scrollTop"), before, delta=2)
        await self.page.locator('[data-message-id="65"] summary').click()
        self.assertIn("fixture-run-65", await self.page.locator('[data-message-id="65"]').inner_text())
        await self.poll()
        self.assertTrue(await self.page.locator('[data-message-id="65"] details').evaluate("node => node.open"))
        self.assertEqual(await self.page.locator('[data-message-id="66"]').count(), 1)

    async def test_responsive_layout_and_runtime_state(self) -> None:
        self.running = True
        await self.poll()
        self.assertIn("运行中", await self.page.inner_text("#job-state"))
        self.assertTrue(await self.page.is_disabled("#send-message"))
        self.assertFalse(await self.page.is_disabled("#stop-button"))
        await self.page.click("#stop-button")
        await self.page.wait_for_function("document.querySelector('#stop-button').disabled")
        self.assertIn("锁定", await self.page.inner_text("#execution-interlock-state"))
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        await self.page.screenshot(path=str(EVIDENCE / "console-desktop.png"), full_page=True)
        await self.page.screenshot(path=str(EVIDENCE / "console-desktop-viewport.png"))
        for width in (1280, 768, 390):
            await self.page.set_viewport_size({"width": width, "height": 900})
            self.assertLessEqual(await self.page.evaluate("document.documentElement.scrollWidth"), width + 1)
            await self.page.screenshot(path=str(EVIDENCE / f"console-{width}.png"), full_page=True)
        await self.page.evaluate("window.scrollTo(0, 0)")
        await self.page.screenshot(path=str(EVIDENCE / "console-mobile-viewport.png"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
