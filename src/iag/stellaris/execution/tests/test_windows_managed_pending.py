from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from iag.stellaris.execution.native_runtime import (
    WINDOWS_NATIVE_RUNTIME_BUILD_ID,
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeOutcome,
)
from iag.stellaris.execution.windows_managed_pending import (
    CAST_GALACTIC_VOTE,
    RESPOND_DIPLOMATIC_ACTION,
    VOTE_FEDERATION_ACTION,
    PendingRoute,
)

CONTEXT = {
    "country_id": 9,
    "world_identity": 42,
    "instance_id": 7,
    "token": "b" * 64,
    "execution_scope": {"kind": "managed_empire"},
}

# Low32 bits name the managed recipient country (9).
DIPLO_PENDING_ID = 0x100000000 + 9
FOREIGN_PENDING_ID = 0x100000000 + 8
FED_PENDING_ID = 77
RESOLUTION_ID = 88


def _diplo_state(*, country=9, entries=None):
    if entries is None:
        entries = [
            {
                "pending_action_id": DIPLO_PENDING_ID,
                "action_tag": "impose_sanctions",
                "actor_country_id": 4,
                "recipient_country_id": 9,
                "can_accept": True,
                "can_reject": True,
            }
        ]
    return json.dumps(
        {
            "schema_version": "iag.pending_diplomatic_action_state.v1",
            "country_id": country,
            "truncated": False,
            "actions": entries,
        },
        separators=(",", ":"),
    )


def _federation_state(*, country=9, entries=None):
    if entries is None:
        entries = [
            {
                "pending_action_id": FED_PENDING_ID,
                "action_tag": "federation_law_change",
                "proposer_country_id": 4,
                "actor_country_id": 4,
                "recipient_country_id": 0,
                "proposed_date_raw": 123456,
                "expire_date_raw": 223456,
                "vote_state": "unvoted",
                "vote_state_code": 2,
                "is_federation_vote": True,
                "timeout_semantics": "abstain",
                "yes_count": 1,
                "no_count": 0,
                "unvoted_count": 2,
            }
        ]
    return json.dumps(
        {
            "schema_version": "iag.federation_vote_state.v1",
            "country_id": country,
            "votes": entries,
            "truncated": False,
        },
        separators=(",", ":"),
    )


def _galactic_resolution(resolution_id, *, stance="abstain"):
    return {
        "resolution_id": resolution_id,
        "resolution_type_key": "resolution_galacticstudies",
        "proposer_country_id": 4,
        "target_country_id": 0,
        "supporting_count": 3,
        "opposing_count": 1,
        "country_stance": stance,
        "abstain_is_default": True,
    }


def _galactic_state(*, country=9, voting=RESOLUTION_ID, proposed=(66,)):
    return json.dumps(
        {
            "schema_version": "iag.galactic_community_vote_state.v1",
            "country_id": country,
            "is_member": True,
            "is_council": False,
            "member_count": 30,
            "vote_length": 7200,
            "days_elapsed": 100,
            "cooldown": 0,
            "abstain_is_default": True,
            "voting_resolution": (
                _galactic_resolution(voting) if voting is not None else None
            ),
            "proposed_resolutions": [
                _galactic_resolution(pid) for pid in proposed
            ],
            "truncated": False,
        },
        separators=(",", ":"),
    )


def _quote_payload(*, command, country=9, target, valid=True, reason=""):
    return json.dumps(
        {
            "schema": "ogas.managed_command_quote.v1",
            "command": command,
            "country_id": country,
            "target": target,
            "native_is_valid": valid,
            "native_reason": reason,
            "post_invoked": False,
        },
        separators=(",", ":"),
    )


def _post_payload(*, command, country=9, target):
    return json.dumps(
        {
            "schema": "ogas.managed_command_post.v1",
            "command": command,
            "country_id": country,
            "target": target,
            "posted": True,
        },
        separators=(",", ":"),
    )


class _Runtime:
    """Fake wire transport mapping request actions to scripted outcomes."""

    def __init__(self):
        self.requests: list[list[str]] = []
        self.handlers: dict[str, object] = {}
        self.failures: dict[str, Exception] = {}

    def exchange(self, request: bytes) -> str:
        fields = request.decode("ascii").strip().split("\t")
        self.requests.append(fields)
        request_id, action, country = fields[1], fields[2], fields[3]
        if action in self.failures:
            raise self.failures[action]
        handler = self.handlers[action]
        outcome, echo, detail = handler(fields)
        return (
            f"IAG1\t{request_id}\t{action}\t{outcome}\t"
            f"{WINDOWS_NATIVE_RUNTIME_BUILD_ID}\t{country}\t{echo}\t{detail}"
        )

    def actions(self) -> list[str]:
        return [fields[2] for fields in self.requests]


def _wire(runtime, client):
    return patch.object(client, "_exchange", side_effect=runtime.exchange)


def _route(client, context=CONTEXT):
    return PendingRoute(client, context)


class PendingRouteTests(unittest.TestCase):
    def test_explicit_empty_id_is_rejected_before_a_read_or_quote(self):
        runtime = _Runtime()
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client):
            route = _route(client)
            for call in (lambda: route.enumerate(CAST_GALACTIC_VOTE, request_id=""),
                         lambda: route.quote(CAST_GALACTIC_VOTE,
                             {"resolution_id": RESOLUTION_ID, "stance": "support"}, request_id="")):
                with self.assertRaisesRegex(ValueError, "request id"):
                    call()
        self.assertEqual(runtime.requests, [])

    def test_malformed_stance_has_a_field_error_before_transport(self):
        client = NativeRuntimeClient("ignored")
        runtime = _Runtime()
        with _wire(runtime, client):
            for stance in ([], {}, None, 1, "unknown"):
                with self.subTest(stance=stance), self.assertRaisesRegex(ValueError, "stance"):
                    _route(client).quote(CAST_GALACTIC_VOTE, {"resolution_id": RESOLUTION_ID, "stance": stance})
        self.assertEqual(runtime.requests, [])

    def test_route_requires_managed_empire_scope_and_session(self):
        client = NativeRuntimeClient("ignored")
        local = dict(CONTEXT, execution_scope={"kind": "local_player"})
        with self.assertRaisesRegex(ValueError, "managed_empire"):
            _route(client, local)
        with self.assertRaisesRegex(ValueError, "token"):
            _route(client, dict(CONTEXT, token="short"))
        with self.assertRaisesRegex(ValueError, "country"):
            _route(client, dict(CONTEXT, country_id="9"))
        with self.assertRaisesRegex(ValueError, "session identity"):
            _route(client, dict(CONTEXT, world_identity=0))

    def test_enumerate_sends_empty_target_fields_and_parses_state(self):
        cases = (
            (RESPOND_DIPLOMATIC_ACTION, "inspect_pending_diplomatic_actions",
             _diplo_state(), "actions"),
            (VOTE_FEDERATION_ACTION, "inspect_federation_votes",
             _federation_state(), "votes"),
            (CAST_GALACTIC_VOTE, "inspect_galactic_community_votes",
             _galactic_state(), "proposed_resolutions"),
        )
        for action, wire_action, payload, attr in cases:
            with self.subTest(action=action):
                runtime = _Runtime()
                runtime.handlers[wire_action] = lambda fields, p=payload: (
                    "confirmed", p, "state_current")
                client = NativeRuntimeClient("ignored")
                with _wire(runtime, client):
                    state = _route(client).enumerate(
                        action, request_id="enum-1")
                self.assertEqual(
                    runtime.requests,
                    [["IAG1", "enum-1", wire_action, "9"]],
                )
                self.assertEqual(state.country_id, 9)
                self.assertTrue(getattr(state, attr))

    def test_enumerate_rejects_foreign_country_state(self):
        runtime = _Runtime()
        runtime.handlers["inspect_pending_diplomatic_actions"] = (
            lambda fields: ("confirmed", _diplo_state(country=8), "state_current"))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                NativeRuntimeError, "different country"):
            _route(client).enumerate(
                RESPOND_DIPLOMATIC_ACTION, request_id="enum-x")

    def test_quote_sends_session_fields_and_never_posts(self):
        runtime = _Runtime()
        runtime.handlers["validate_managed_diplomatic_action"] = (
            lambda fields: (
                "confirmed",
                _quote_payload(
                    command="diplo_action_respond_command",
                    target=f"{DIPLO_PENDING_ID}:1"),
                "native_quote_without_post"))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client):
            quote = _route(client).quote(
                RESPOND_DIPLOMATIC_ACTION,
                {"pending_action_id": DIPLO_PENDING_ID, "accept": True},
                request_id="quote-1")
        self.assertEqual(
            runtime.requests,
            [["IAG1", "quote-1", "validate_managed_diplomatic_action", "9",
              "42", "7", "b" * 64, str(DIPLO_PENDING_ID), "1"]],
        )
        self.assertTrue(quote.native_is_valid)
        self.assertFalse(quote.post_invoked)

    def test_quote_rejects_low32_recipient_mismatch_before_wire(self):
        runtime = _Runtime()
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                ValueError, "low32"):
            _route(client).quote(
                RESPOND_DIPLOMATIC_ACTION,
                {"pending_action_id": FOREIGN_PENDING_ID, "accept": True},
                request_id="quote-x")
        self.assertEqual(runtime.requests, [])

    def _scripted_diplo_runtime(self, *, state_payload=None,
                                valid=True, post_outcome="confirmed",
                                post_detail="native_posted_awaiting_save_verification"):
        runtime = _Runtime()
        runtime.handlers["inspect_pending_diplomatic_actions"] = (
            lambda fields: (
                "confirmed",
                state_payload if state_payload is not None else _diplo_state(),
                "pending_diplomatic_action_state_current"))
        runtime.handlers["validate_managed_diplomatic_action"] = (
            lambda fields: (
                "confirmed",
                _quote_payload(
                    command="diplo_action_respond_command",
                    target=fields[7] + ":" + fields[8],
                    valid=valid,
                    reason="" if valid else "war_exhaustion_too_low"),
                "native_quote_without_post"))
        runtime.handlers["respond_managed_diplomatic_action"] = (
            lambda fields: (
                post_outcome,
                _post_payload(
                    command="diplo_action_respond_command",
                    target=fields[7] + ":" + fields[8])
                if post_outcome == "confirmed" else "-",
                post_detail))
        return runtime

    def test_submit_revalidates_then_posts_exactly_once(self):
        runtime = self._scripted_diplo_runtime()
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client):
            response = _route(client).respond_diplomatic_action(
                pending_action_id=DIPLO_PENDING_ID,
                accept=False,
                request_id="submit-1")
        self.assertEqual(
            runtime.actions(),
            ["inspect_pending_diplomatic_actions",
             "validate_managed_diplomatic_action",
             "respond_managed_diplomatic_action"],
        )
        post = runtime.requests[2]
        self.assertEqual(post[1], "submit-1")
        self.assertEqual(
            post[4:],
            ["42", "7", "b" * 64, str(DIPLO_PENDING_ID), "0"],
        )
        self.assertEqual(response.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(
            response.detail, "native_posted_awaiting_save_verification")

    def test_saving_after_quote_blocks_post_and_keeps_the_pending_request(self):
        from iag.stellaris.execution.native_capabilities import BEFORE_POST
        from iag.stellaris.execution.windows_managed_pending import PendingNotPosted
        runtime = self._scripted_diplo_runtime()
        client = NativeRuntimeClient("ignored")

        def saving():
            raise RuntimeError("save_in_progress")

        guard = BEFORE_POST.set(saving)
        try:
            with _wire(runtime, client), self.assertRaisesRegex(PendingNotPosted, "save_in_progress"):
                _route(client).respond_diplomatic_action(
                    pending_action_id=DIPLO_PENDING_ID, accept=False, request_id="block-save")
        finally:
            BEFORE_POST.reset(guard)
        self.assertEqual(runtime.actions(), ["inspect_pending_diplomatic_actions",
                                             "validate_managed_diplomatic_action"])

    def test_submit_rejects_expired_target_without_post(self):
        runtime = self._scripted_diplo_runtime(
            state_payload=_diplo_state(entries=[]))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                NativeRuntimeError, "unknown, expired"):
            _route(client).respond_diplomatic_action(
                pending_action_id=DIPLO_PENDING_ID,
                accept=True,
                request_id="submit-expired")
        self.assertNotIn(
            "respond_managed_diplomatic_action", runtime.actions())

    def test_submit_rejects_cross_country_recipient_without_post(self):
        foreign = _diplo_state(entries=[{
            "pending_action_id": FOREIGN_PENDING_ID,
            "action_tag": "impose_sanctions",
            "actor_country_id": 4,
            "recipient_country_id": 8,
            "can_accept": True,
            "can_reject": True,
        }])
        runtime = _Runtime()
        runtime.handlers["inspect_pending_diplomatic_actions"] = (
            lambda fields: ("confirmed", foreign, "state_current"))
        runtime.handlers["validate_managed_diplomatic_action"] = (
            lambda fields: (
                "confirmed",
                _quote_payload(
                    command="diplo_action_respond_command",
                    target=fields[7] + ":" + fields[8]),
                "native_quote_without_post"))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                NativeRuntimeError, "another recipient"):
            _route(client).respond_diplomatic_action(
                pending_action_id=FOREIGN_PENDING_ID,
                accept=True,
                request_id="submit-cross")
        self.assertNotIn(
            "respond_managed_diplomatic_action", runtime.actions())

    def test_submit_rejects_native_invalid_without_post(self):
        runtime = self._scripted_diplo_runtime(valid=False)
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                NativeRuntimeError, "war_exhaustion_too_low"):
            _route(client).respond_diplomatic_action(
                pending_action_id=DIPLO_PENDING_ID,
                accept=True,
                request_id="submit-invalid")
        self.assertNotIn(
            "respond_managed_diplomatic_action", runtime.actions())

    def test_submit_returns_native_rejection_rawtext(self):
        runtime = self._scripted_diplo_runtime(
            post_outcome="rejected",
            post_detail="native_is_valid_false:empire_sprawl_too_low")
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client):
            response = _route(client).respond_diplomatic_action(
                pending_action_id=DIPLO_PENDING_ID,
                accept=True,
                request_id="submit-reject")
        self.assertEqual(response.outcome, NativeRuntimeOutcome.REJECTED)
        self.assertEqual(
            response.detail, "native_is_valid_false:empire_sprawl_too_low")
        self.assertEqual(
            runtime.actions().count("respond_managed_diplomatic_action"), 1)

    def test_submit_unknown_transport_outcome_posts_only_once(self):
        runtime = self._scripted_diplo_runtime()
        runtime.failures["respond_managed_diplomatic_action"] = (
            NativeRuntimeError("connection_lost"))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                NativeRuntimeError, "connection_lost"):
            _route(client).respond_diplomatic_action(
                pending_action_id=DIPLO_PENDING_ID,
                accept=True,
                request_id="submit-unknown")
        self.assertEqual(
            runtime.actions().count("respond_managed_diplomatic_action"), 1)

    def test_federation_vote_submits_with_exact_choice(self):
        runtime = _Runtime()
        runtime.handlers["inspect_federation_votes"] = (
            lambda fields: ("confirmed", _federation_state(), "state_current"))
        runtime.handlers["validate_managed_federation_action"] = (
            lambda fields: (
                "confirmed",
                _quote_payload(
                    command="diplo_action_vote_command",
                    target=fields[7] + ":" + fields[8]),
                "native_quote_without_post"))
        runtime.handlers["vote_managed_federation_action"] = (
            lambda fields: (
                "confirmed",
                _post_payload(
                    command="diplo_action_vote_command",
                    target=fields[7] + ":" + fields[8]),
                "native_posted_awaiting_save_verification"))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client):
            response = _route(client).vote_federation_action(
                pending_action_id=FED_PENDING_ID,
                vote=False,
                request_id="fed-1")
        self.assertEqual(
            runtime.actions(),
            ["inspect_federation_votes",
             "validate_managed_federation_action",
             "vote_managed_federation_action"],
        )
        self.assertEqual(
            runtime.requests[2][4:],
            ["42", "7", "b" * 64, str(FED_PENDING_ID), "0"],
        )
        self.assertEqual(response.outcome, NativeRuntimeOutcome.CONFIRMED)

    def test_federation_vote_rejects_expired_without_post(self):
        runtime = _Runtime()
        runtime.handlers["inspect_federation_votes"] = (
            lambda fields: (
                "confirmed", _federation_state(entries=[]), "state_current"))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                NativeRuntimeError, "no longer pending"):
            _route(client).vote_federation_action(
                pending_action_id=FED_PENDING_ID,
                vote=True,
                request_id="fed-expired")
        self.assertNotIn(
            "vote_managed_federation_action", runtime.actions())

    def test_galactic_floor_and_proposed_votes(self):
        for stance, target_id in (
            ("oppose", RESOLUTION_ID),
            ("abstain", RESOLUTION_ID),
            ("support_proposed", 66),
        ):
            with self.subTest(stance=stance):
                runtime = _Runtime()
                runtime.handlers["inspect_galactic_community_votes"] = (
                    lambda fields: (
                        "confirmed", _galactic_state(), "state_current"))
                runtime.handlers["validate_managed_galactic_vote"] = (
                    lambda fields: (
                        "confirmed",
                        _quote_payload(
                            command=("support_proposed_resolution_command" if fields[8] == "support_proposed" else "cast_vote_command"),
                            target=fields[7] + ":" + fields[8]),
                        "native_quote_without_post"))
                runtime.handlers["cast_managed_galactic_vote"] = (
                    lambda fields: (
                        "confirmed",
                        _post_payload(
                            command=("support_proposed_resolution_command" if fields[8] == "support_proposed" else "cast_vote_command"),
                            target=fields[7] + ":" + fields[8]),
                        "native_posted_awaiting_save_verification"))
                client = NativeRuntimeClient("ignored")
                with _wire(runtime, client):
                    response = _route(client).cast_galactic_vote(
                        resolution_id=target_id,
                        stance=stance,
                        request_id="gc-1")
                self.assertEqual(
                    runtime.requests[2][4:],
                    ["42", "7", "b" * 64, str(target_id), stance],
                )
                self.assertEqual(
                    response.outcome, NativeRuntimeOutcome.CONFIRMED)

    def test_galactic_vote_rejects_targets_not_pending(self):
        for resolution_id, stance in (
            (RESOLUTION_ID, "support_proposed"),
            (66, "support"),
        ):
            with self.subTest(stance=stance, resolution_id=resolution_id):
                runtime = _Runtime()
                runtime.handlers["inspect_galactic_community_votes"] = (
                    lambda fields: (
                        "confirmed", _galactic_state(), "state_current"))
                client = NativeRuntimeClient("ignored")
                with _wire(runtime, client), self.assertRaises(
                        NativeRuntimeError):
                    _route(client).cast_galactic_vote(
                        resolution_id=resolution_id,
                        stance=stance,
                        request_id="gc-stale")
                self.assertNotIn(
                    "cast_managed_galactic_vote", runtime.actions())

    def test_quote_rejects_foreign_country_echo(self):
        runtime = _Runtime()
        runtime.handlers["validate_managed_diplomatic_action"] = (
            lambda fields: (
                "confirmed",
                _quote_payload(
                    command="diplo_action_respond_command",
                    country=8,
                    target=fields[7] + ":" + fields[8]),
                "native_quote_without_post"))
        client = NativeRuntimeClient("ignored")
        with _wire(runtime, client), self.assertRaisesRegex(
                NativeRuntimeError, "echo changed"):
            _route(client).quote(
                RESPOND_DIPLOMATIC_ACTION,
                {"pending_action_id": DIPLO_PENDING_ID, "accept": True},
                request_id="quote-foreign")


if __name__ == "__main__":
    unittest.main()
