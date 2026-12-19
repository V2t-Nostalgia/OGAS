"""Managed-empire pending-action routes on the existing native transport.

Covers the three managed pending-decision lanes exposed by the Windows native
runtime: diplomatic inbox responses, federation votes and Galactic Community
votes. Each lane follows enumerate → quote → submit:

* ``enumerate`` reads the country's current pending targets (read-only).
* ``quote`` asks the runtime to construct the command and run its own
  ``IsValid``; it never posts (``post_invoked=false``).
* ``submit`` re-queries the pending state, revalidates ``IsValid`` and issues
  exactly one Post. A confirmed Post is awaiting save verification — never
  save-confirmed. Unknown, expired or mismatched targets are rejected without
  any Post.

``submit`` is invoked by the Native operator/Broker route after its own
admission gates; this helper is not a bypass. Unknown transport outcomes
propagate as :class:`NativeRuntimeError`; nothing is retried or reposted and
caller-supplied request identities are never rewritten.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from typing import Any, Final, Literal

from pydantic import Field
from pydantic import ConfigDict

from iag.core.contracts import FrozenContract
from .native_runtime import (
    NativePendingDiplomaticActionState,
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeOutcome,
    NativeRuntimeResponse,
)

RESPOND_DIPLOMATIC_ACTION: Final = "respond_diplomatic_action"
VOTE_FEDERATION_ACTION: Final = "vote_federation_action"
CAST_GALACTIC_VOTE: Final = "cast_galactic_vote"
MANAGED_PENDING_ACTIONS: Final = frozenset(
    {RESPOND_DIPLOMATIC_ACTION, VOTE_FEDERATION_ACTION, CAST_GALACTIC_VOTE}
)

_ENUMERATE_ACTIONS: Final = {
    RESPOND_DIPLOMATIC_ACTION: "inspect_pending_diplomatic_actions",
    VOTE_FEDERATION_ACTION: "inspect_federation_votes",
    CAST_GALACTIC_VOTE: "inspect_galactic_community_votes",
}
_VALIDATE_ACTIONS: Final = {
    RESPOND_DIPLOMATIC_ACTION: "validate_managed_diplomatic_action",
    VOTE_FEDERATION_ACTION: "validate_managed_federation_action",
    CAST_GALACTIC_VOTE: "validate_managed_galactic_vote",
}
_SUBMIT_ACTIONS: Final = {
    RESPOND_DIPLOMATIC_ACTION: "respond_managed_diplomatic_action",
    VOTE_FEDERATION_ACTION: "vote_managed_federation_action",
    CAST_GALACTIC_VOTE: "cast_managed_galactic_vote",
}

_GALACTIC_FLOOR_STANCES: Final = frozenset({"support", "oppose", "abstain"})
_GALACTIC_PROPOSED_STANCES: Final = frozenset(
    {"support_proposed", "oppose_proposed", "abstain_proposed", "withdraw_proposed"}
)
_GALACTIC_STANCES: Final = _GALACTIC_FLOOR_STANCES | _GALACTIC_PROPOSED_STANCES

_REQUEST_ID_RE: Final = re.compile(r"[A-Za-z0-9_.:-]{1,96}")
_TOKEN_RE: Final = re.compile(r"[0-9a-f]{64}")


class NativeFederationVote(FrozenContract):
    """One pending federation proposal awaiting this country's vote."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    pending_action_id: int = Field(ge=1, le=0xFFFFFFFFFFFFFFFF)
    action_tag: str = Field(max_length=512)
    proposer_country_id: int = Field(ge=0, le=0xFFFFFFFF)
    actor_country_id: int = Field(ge=0, le=0xFFFFFFFF)
    recipient_country_id: int = Field(ge=0, le=0xFFFFFFFF)
    proposed_date_raw: int = Field(ge=-(2**31), le=2**31 - 1)
    expire_date_raw: int | None = Field(default=None, ge=-(2**31), le=2**31 - 1)
    vote_state: Literal["yes", "no", "unvoted"]
    vote_state_code: int = Field(ge=0, le=2)
    is_federation_vote: bool
    timeout_semantics: Literal["abstain", "implicit_no"]
    yes_count: int = Field(ge=0, le=512)
    no_count: int = Field(ge=0, le=512)
    unvoted_count: int = Field(ge=0, le=512)


class NativeFederationVoteState(FrozenContract):
    """Read-only federation proposals pending this country's vote."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.federation_vote_state.v1"]
    country_id: int = Field(ge=0, le=0xFFFFFFFF)
    votes: tuple[NativeFederationVote, ...]
    truncated: bool


class NativeGalacticResolution(FrozenContract):
    """One Galactic Community resolution and this country's stance."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    resolution_id: int = Field(ge=0, le=0xFFFFFFFF)
    resolution_type_key: str = Field(max_length=512)
    proposer_country_id: int = Field(ge=0, le=0xFFFFFFFF)
    target_country_id: int = Field(ge=0, le=0xFFFFFFFF)
    supporting_count: int = Field(ge=0, le=0xFFFFFFFF)
    opposing_count: int = Field(ge=0, le=0xFFFFFFFF)
    country_stance: Literal["support", "oppose", "abstain"]
    abstain_is_default: bool


class NativeGalacticCommunityVoteState(FrozenContract):
    """Read-only Galactic Community voting state for one member country."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.galactic_community_vote_state.v1"]
    country_id: int = Field(ge=0, le=0xFFFFFFFF)
    is_member: bool
    is_council: bool
    member_count: int = Field(ge=0, le=0xFFFFFFFF)
    vote_length: int
    days_elapsed: int
    cooldown: int
    abstain_is_default: bool
    voting_resolution: NativeGalacticResolution | None
    proposed_resolutions: tuple[NativeGalacticResolution, ...]
    truncated: bool


class ManagedCommandQuote(FrozenContract):
    """Native IsValid result for a managed pending action; never a Post."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, populate_by_name=True
    )

    schema_: Literal["ogas.managed_command_quote.v1"] = Field(alias="schema")
    command: str = Field(min_length=1, max_length=256)
    country_id: int = Field(ge=0, le=0xFFFFFFFF)
    target: str = Field(min_length=1, max_length=128)
    native_is_valid: bool
    native_reason: str = Field(max_length=4096)
    post_invoked: Literal[False]


class ManagedCommandPost(FrozenContract):
    """Runtime echo of one managed Post; awaiting save verification."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, populate_by_name=True
    )

    schema_: Literal["ogas.managed_command_post.v1"] = Field(alias="schema")
    command: str = Field(min_length=1, max_length=256)
    country_id: int = Field(ge=0, le=0xFFFFFFFF)
    target: str = Field(min_length=1, max_length=128)
    posted: Literal[True]


def _expected_command(action, choice):
    if action == RESPOND_DIPLOMATIC_ACTION:
        return "diplo_action_respond_command"
    if action == VOTE_FEDERATION_ACTION:
        return "diplo_action_vote_command"
    return {"support_proposed": "support_proposed_resolution_command",
            "oppose_proposed": "oppose_proposed_resolution_command",
            "abstain_proposed": "remove_support_for_proposed_resolution_command",
            "withdraw_proposed": "withdraw_proposed_resolution_command"}.get(choice, "cast_vote_command")


_STATE_MODELS: Final = {
    RESPOND_DIPLOMATIC_ACTION: NativePendingDiplomaticActionState,
    VOTE_FEDERATION_ACTION: NativeFederationVoteState,
    CAST_GALACTIC_VOTE: NativeGalacticCommunityVoteState,
}


def _request_id(value: str, *, label: str = "request id") -> str:
    if not isinstance(value, str) or _REQUEST_ID_RE.fullmatch(value) is None:
        raise ValueError(f"Invalid {label} for managed pending route.")
    return value


def _linked_request_id(label: str, request_id: str) -> str:
    digest = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
    return f"m{label}-{digest[:60]}"


class PendingNotPosted(NativeRuntimeError):
    """Failure while reading or validating, before the command entered transport."""


class PendingRoute:
    """enumerate → quote → submit for one bound pending-decision session.

    ``context`` is the caller's already-authorized managed session dict: it
    must carry ``country_id``, ``world_identity``, ``instance_id``, ``token``
    (256-bit hex) and ``execution_scope`` with ``kind == "managed_empire"``.
    The helper keeps the caller's identity gate; it never widens it.
    """
    def __init__(self, client: NativeRuntimeClient, context: Mapping[str, Any], *, local_player=False):
        scope = context.get("execution_scope")
        kind = scope.get("kind") if isinstance(scope, Mapping) else getattr(scope, "kind", None)
        if local_player:
            from .native_windows import is_windows_session
            from .product_actions import WINDOWS_PLAYER_BUILDS

            if (kind not in (None, "local_player") or not is_windows_session(context)
                    or context.get("build_id") not in WINDOWS_PLAYER_BUILDS):
                raise ValueError("Player pending routes require the exact Windows local-player session.")
        elif kind != "managed_empire":
            raise ValueError("Managed pending routes require a managed_empire execution scope.")
        self._local_player = local_player
        self._client = client
        self._context = context
        self._country_id = context.get("country_id")
        self._world_identity = context.get("world_identity")
        self._instance_id = context.get("instance_id")
        self._token = context.get("token", "")
        if type(self._country_id) is not int or not 0 <= self._country_id <= 0xFFFFFFFF:
            raise ValueError("Invalid managed pending-route country.")
        for value in (self._world_identity, self._instance_id):
            if type(value) is not int or not 0 < value <= 0xFFFFFFFFFFFFFFFF:
                raise ValueError("Invalid managed pending-route session identity.")
        if not isinstance(self._token, str) or _TOKEN_RE.fullmatch(self._token) is None:
            raise ValueError("Managed pending-route token must be 256 bits hex.")

    @property
    def country_id(self) -> int:
        return self._country_id

    def _session_fields(self) -> tuple[str, str, str]:
        return (str(self._world_identity), str(self._instance_id), self._token)

    @staticmethod
    def _selectors(action: str, target: Mapping[str, Any]) -> tuple[int, str]:
        if action not in MANAGED_PENDING_ACTIONS:
            raise ValueError("Unknown managed pending action.")
        if not isinstance(target, Mapping):
            raise ValueError("Managed pending target must be a mapping.")
        if action == CAST_GALACTIC_VOTE:
            target_id = target.get("resolution_id")
            stance = target.get("stance")
            if type(target_id) is not int or not 0 <= target_id <= 0xFFFFFFFF:
                raise ValueError("Invalid Galactic Community resolution id.")
            if not isinstance(stance, str) or stance not in _GALACTIC_STANCES:
                raise ValueError("Invalid Galactic Community vote stance.")
            return target_id, stance
        target_id = target.get("pending_action_id")
        flag = target.get("accept" if action == RESPOND_DIPLOMATIC_ACTION else "vote")
        if type(target_id) is not int or not 0 < target_id <= 0xFFFFFFFFFFFFFFFF:
            raise ValueError("Invalid pending action id.")
        if type(flag) is not bool:
            raise ValueError("Managed pending choice must be a boolean.")
        return target_id, "1" if flag else "0"

    def enumerate(
        self,
        action: str,
        *,
        request_id: str | None = None,
    ) -> (
        NativePendingDiplomaticActionState
        | NativeFederationVoteState
        | NativeGalacticCommunityVoteState
    ):
        """Read this country's current pending targets without changing state."""
        if action not in MANAGED_PENDING_ACTIONS:
            raise ValueError("Unknown managed pending action.")
        request_id = _request_id("mpen-" + uuid.uuid4().hex if request_id is None else request_id)
        response = self._client._request(
            request_id=request_id,
            action=_ENUMERATE_ACTIONS[action],
            country_id=self._country_id,
            target_fields=(),
        )
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(
                f"Managed pending enumeration failed: {response.detail}"
            )
        try:
            state = _STATE_MODELS[action].model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError(
                "Native runtime returned invalid managed pending state."
            ) from error
        if state.country_id != self._country_id:
            raise NativeRuntimeError(
                "Managed pending state belongs to a different country."
            )
        return state

    def quote(
        self,
        action: str,
        target: Mapping[str, Any],
        *,
        request_id: str | None = None,
    ) -> ManagedCommandQuote:
        """Construct the command and run native IsValid; never a Post."""
        target_id, choice = self._selectors(action, target)
        if (
            action == RESPOND_DIPLOMATIC_ACTION
            and target_id & 0xFFFFFFFF != self._country_id
        ):
            raise ValueError(
                "Diplomatic pending id low32 does not name the managed recipient."
            )
        request_id = _request_id("mpqt-" + uuid.uuid4().hex if request_id is None else request_id)
        response = self._client._request(
            request_id=request_id,
            action=(_VALIDATE_ACTIONS[action].replace("_managed_", "_player_")
                    if self._local_player else _VALIDATE_ACTIONS[action]),
            country_id=self._country_id,
            target_fields=(*self._session_fields(), str(target_id), choice),
        )
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(
                f"Managed pending validation failed: {response.detail}"
            )
        try:
            quote = ManagedCommandQuote.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError(
                "Native runtime returned an invalid managed command quote."
            ) from error
        if (
            quote.country_id != self._country_id
            or quote.command != _expected_command(action, choice)
            or quote.target != f"{target_id}:{choice}"
        ):
            raise NativeRuntimeError("Managed command quote echo changed.")
        return quote

    def _require_pending(
        self,
        action: str,
        state: object,
        target_id: int,
        choice: str,
    ) -> None:
        if action == RESPOND_DIPLOMATIC_ACTION:
            entry = next(
                (row for row in state.actions if row.pending_action_id == target_id),
                None,
            )
            if (
                entry is None
                or entry.recipient_country_id != self._country_id
                or target_id & 0xFFFFFFFF != self._country_id
            ):
                raise NativeRuntimeError(
                    "Pending diplomatic action is unknown, expired or names "
                    "another recipient."
                )
            if choice == "1" and not entry.can_accept:
                raise NativeRuntimeError("Pending diplomatic action cannot be accepted.")
            if choice == "0" and not entry.can_reject:
                raise NativeRuntimeError("Pending diplomatic action cannot be rejected.")
            return
        if action == VOTE_FEDERATION_ACTION:
            entry = next(
                (row for row in state.votes if row.pending_action_id == target_id),
                None,
            )
            if entry is None:
                raise NativeRuntimeError(
                    "Federation vote is unknown or no longer pending."
                )
            return
        if action == CAST_GALACTIC_VOTE:
            if not state.is_member:
                raise NativeRuntimeError(
                    "Managed country is not a Galactic Community member."
                )
            if choice in _GALACTIC_FLOOR_STANCES:
                resolution = state.voting_resolution
                if resolution is None or resolution.resolution_id != target_id:
                    raise NativeRuntimeError(
                        "No matching resolution is on the Galactic Community floor."
                    )
            elif not any(
                row.resolution_id == target_id for row in state.proposed_resolutions
            ):
                raise NativeRuntimeError(
                    "Proposed resolution is unknown or no longer pending."
                )
            if choice == "withdraw_proposed" and not any(
                row.resolution_id == target_id and row.proposer_country_id == self._country_id
                for row in state.proposed_resolutions
            ):
                raise NativeRuntimeError("The resolution was not proposed by the bound empire.")

    def require_pending(self, action: str, target: Mapping[str, Any]) -> None:
        target_id, choice = self._selectors(action, target)
        self._require_pending(action, self.enumerate(action), target_id, choice)

    def submit(
        self,
        action: str,
        target: Mapping[str, Any],
        *,
        request_id: str,
    ) -> NativeRuntimeResponse:
        """Re-check the pending target, revalidate IsValid, post exactly once.

        Called by the Native operator/Broker route after its own gates.
        Returns the raw runtime response: a confirmed outcome carries
        ``native_posted_awaiting_save_verification`` and is never
        save-confirmed. Rejected outcomes keep the native reason text;
        unknown outcomes propagate as :class:`NativeRuntimeError` with no
        retry and no repost.
        """
        from .native_capabilities import BEFORE_POST
        try:
            request_id = _request_id(request_id)
            target_id, choice = self._selectors(action, target)
            state = self.enumerate(
                action, request_id=_linked_request_id("pre", request_id)
            )
            self._require_pending(action, state, target_id, choice)
            quote = self.quote(
                action, target, request_id=_linked_request_id("val", request_id)
            )
            if quote.native_is_valid is not True:
                raise NativeRuntimeError(
                    "Native IsValid rejected the managed pending action: "
                    + (quote.native_reason or "native_is_valid_false")
                )
            BEFORE_POST.get()()
        except Exception as error:
            raise PendingNotPosted(str(error)) from error
        response = self._client._request(
            request_id=request_id,
            action=(_SUBMIT_ACTIONS[action].replace("_managed_", "_player_")
                    if self._local_player else _SUBMIT_ACTIONS[action]),
            country_id=self._country_id,
            target_fields=(*self._session_fields(), str(target_id), choice),
        )
        if response.outcome == NativeRuntimeOutcome.CONFIRMED:
            try:
                post = ManagedCommandPost.model_validate_json(response.target_echo)
            except (ValueError, TypeError) as error:
                raise NativeRuntimeError(
                    "Native runtime returned an invalid managed command post echo."
                ) from error
            if (
                post.country_id != self._country_id
                or post.command != _expected_command(action, choice)
                or post.target != f"{target_id}:{choice}"
            ):
                raise NativeRuntimeError("Managed command post echo changed.")
        return response

    def respond_diplomatic_action(
        self,
        *,
        pending_action_id: int,
        accept: bool,
        request_id: str,
    ) -> NativeRuntimeResponse:
        """Accept or reject one currently pending diplomatic action."""
        return self.submit(
            RESPOND_DIPLOMATIC_ACTION,
            {"pending_action_id": pending_action_id, "accept": accept},
            request_id=request_id,
        )

    def vote_federation_action(
        self,
        *,
        pending_action_id: int,
        vote: bool,
        request_id: str,
    ) -> NativeRuntimeResponse:
        """Vote yes or no on one pending federation action."""
        return self.submit(
            VOTE_FEDERATION_ACTION,
            {"pending_action_id": pending_action_id, "vote": vote},
            request_id=request_id,
        )

    def cast_galactic_vote(
        self,
        *,
        resolution_id: int,
        stance: str,
        request_id: str,
    ) -> NativeRuntimeResponse:
        """Cast a floor vote or a proposed-resolution position."""
        return self.submit(
            CAST_GALACTIC_VOTE,
            {"resolution_id": resolution_id, "stance": stance},
            request_id=request_id,
        )
