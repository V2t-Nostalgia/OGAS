"""Persist labeled synthetic UI records before the test-owned backend starts.

No model, game, adapter submission or Native endpoint is invoked. These are
display fixtures, not execution evidence, and never enter the user's data dir.
"""
import sys
from pathlib import Path

from iag.harness import AgentRole, HarnessAction, PlanBook, PlanTask, StructuredPlan
from iag.platform.service import PlatformService


def seed(data_dir: Path, saves: Path, world: Path) -> None:
    service = PlatformService(data_dir)
    try:
        # Every game/Steam/user path points into the synthetic world, so neither this seed
        # nor the backend under test detects or reads the real installation.
        service.save_settings({"game_root": str(world / "game"), "game_executable": str(world / "game" / "stellaris.exe"),
                               "steam_root": str(world / "steam"), "mod_user_data_dir": str(world / "user"),
                               "native_runtime_dir": str(world / "runtime")})
        save = next(saves.glob("*/*.sav"))
        result = service.bridge.inspect({"save_path": str(save), "follow_latest": False})
        session = result["session_id"]
        service.bridge.confirm({"country_id": 0})
        service.bridge.clear()
        harness = service.harness(0)
        PlanBook(harness.store).persist(session, "0", StructuredPlan(
            plan_id="synthetic-diplomacy-plan", role=AgentRole.DIPLOMACY,
            title="SYNTHETIC: scheduled diplomatic discussion", objective="UI fixture only; never execute",
            tasks=[PlanTask(node_id="future-discussion", title="SYNTHETIC: next-month discussion",
                            objective="UI fixture only", due="2231.05.01", action=HarnessAction(
                                action_type="diplomacy_action", arguments={"action": "meeting_request", "payload": {
                                    "recipients": ["1"], "content": "Synthetic display fixture"}}))],
        ), current_date="2231.04.12")
        service.store.event(session, 0, "diplomacy_trigger_planning_hold", {
            "trigger_id": "synthetic-trigger", "error": "SYNTHETIC: invalid plan; no dispatch occurred", "retryable": False,
        })
        for suffix, state in [("political", "confirmed_domain_state"), ("uncertain", "uncertain"), ("failed", "failed")]:
            request_id = f"domain-synthetic-ui-{suffix}"
            service.store.claim_execution(request_id, session, 0, {"action_type": "diplomacy_action", "arguments": {"fixture": True}})
            service.store.finish_execution(request_id, {
                "status": "SYNTHETIC display fixture; no real operation",
                "error": "SYNTHETIC failure" if state == "failed" else None,
                "evidence": {"fixture": True, "effect_scope": "galaxy_meeting", "native_effect_verified": False},
            }, state)
    finally:
        service.close()


if __name__ == "__main__":
    seed(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
