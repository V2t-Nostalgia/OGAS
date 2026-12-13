"""Actual durable transitions must preserve the two receipt truth tiers."""

from copy import deepcopy
from datetime import UTC, datetime

import pytest

from iag.harness.intent_ledger import IntentLedger
from iag.harness.storage import HarnessStore
from iag.stellaris.execution.intent_execution import IntentExecutor
from iag.stellaris.execution.intent_receipts import project_intent_receipt
from iag.stellaris.execution.tests.intent_fixtures import CountingPort, market_intent


def test_post_then_runtime_then_save_use_sol_i_task_card_tiers_without_releasing_early(
    tmp_path,
):
    ledger = IntentLedger(HarnessStore(tmp_path / "ledger.sqlite"))
    intent = market_intent()
    port = CountingPort(intent)
    result = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert result["receipt"]["phase"] == "submitted"
    assert result["receipt"]["raw_state"] == "dispatching"
    assert result["receipt"]["receipt_stage"] is None
    assert result["receipt"]["verification_tier"] is None
    assert not result["receipt"]["native_effect_verified"]
    assert result["reservations"]
    frozen = intent.to_dict()
    proof = {
        "request_id": intent.request_id,
        "timeline_id": frozen["origin"]["timeline_id"],
        "effect": {
            k: deepcopy(frozen[k])
            for k in ("action_type", "semantic_fingerprint", "targets", "amount")
        },
        "source": "runtime",
        "observed_game_day": result["final_quote"]["game_day"],
    }
    pending = ledger.settle(
        intent.intent_id, receipt_stage="observed_pending_save", evidence=proof
    )
    receipt = project_intent_receipt(pending)
    assert (
        receipt["phase"] == "accepted"
        and receipt["raw_state"] == "provisional_pending_save"
    )
    assert (
        receipt["receipt_stage"] == "observed_pending_save"
        and not receipt["native_effect_verified"]
    )
    assert pending["reservations"]
    assert "effect" not in receipt["evidence_refs"]
    save = {
        **proof,
        "source": "save",
        "after_game_day": proof["observed_game_day"],
        "save_sha256": "f" * 64,
        "save_captured_at": datetime.now(UTC).isoformat(),
    }
    confirmed = ledger.settle(
        intent.intent_id, receipt_stage="save_confirmed", evidence=save
    )
    receipt = project_intent_receipt(confirmed)
    assert (
        receipt["phase"] == "verified" and receipt["raw_state"] == "confirmed_by_save"
    )
    assert (
        receipt["receipt_stage"] == "save_confirmed"
        and receipt["verification_tier"] == "save"
    )
    assert (
        receipt["native_effect_verified"]
        and receipt["evidence_refs"]["save_sha256"] == "f" * 64
    )
    assert not confirmed["reservations"]
    assert receipt["request_id"] == result["receipt"]["request_id"] == intent.request_id
    assert port.posts == port.submit_calls == port.quote_calls == 1


@pytest.mark.parametrize(
    "final,expected", [("lost_reply", "uncertain"), ("post", "submitted")]
)
def test_unknown_and_bare_post_cannot_claim_effect_and_never_resend(
    tmp_path, final, expected
):
    ledger = IntentLedger(HarnessStore(tmp_path / "ledger.sqlite"))
    intent = market_intent()
    port = CountingPort(intent, final=final)
    runner = IntentExecutor(ledger, port, monotonic=port.clock)
    first = runner.execute(intent)
    again = runner.execute(intent)
    assert again["receipt"] == first["receipt"]
    assert first["receipt"]["phase"] == expected
    assert first["receipt"]["receipt_stage"] is None
    assert not first["receipt"]["native_effect_verified"]
    assert (
        first["reservations"]
        and port.posts == port.submit_calls == port.quote_calls == 1
    )


def test_preview_is_neutral_and_not_a_receipt_of_submitted_execution(tmp_path):
    ledger = IntentLedger(HarnessStore(tmp_path / "ledger.sqlite"))
    intent = market_intent()
    port = CountingPort(intent, write_enabled=False)
    result = IntentExecutor(ledger, port, monotonic=port.clock).execute(intent)
    assert result["receipt"]["phase"] == "quoted"
    assert (
        result["receipt"]["receipt_stage"] is None
        and not result["receipt"]["native_effect_verified"]
    )
    assert not result["send_right_reserved"] and not result["reservations"]
    assert port.submit_calls == port.posts == 0
