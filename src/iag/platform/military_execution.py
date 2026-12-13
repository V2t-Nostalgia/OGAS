"""ArmyGroup movement through current internal NativePlay offers.

The caller supplies its existing authorized paused window. This module never
pauses, captures a save, creates authority, or uses the generic raw executor.
"""

from __future__ import annotations

from collections.abc import Callable

from iag.applications.native_discovery import query_native_actions
from iag.military.broker import (
    CurrentMoveOffer,
    MovementPort,
    MoveQualification,
    NativeBrokerAdapter,
)
from iag.military.errors import AuthorityError, MilitaryError
from iag.military.model import MilitaryWorldView
from iag.platform.session_policy import SessionWriteDenied
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import ExecutionAuthority


def native_movement_port(
    native_ports,
    *,
    current_world: Callable[[int], MilitaryWorldView],
    current_authority: Callable[[int], ExecutionAuthority],
    check_window: Callable[[], None],
) -> MovementPort:
    """Compose exact quote/submit callbacks; public cropped quotes are not proof."""

    def current(observation, authority):
        check_window()
        country = authority.actor_country_id
        view = current_world(country)
        if view.session_id != observation.campaign_id:
            raise AuthorityError("military_campaign_changed")
        if (
            NativeBrokerAdapter.source_snapshot(view) != observation
            and view.source != "runtime_military_observation"
        ):
            raise AuthorityError("military_observation_changed")
        grant = current_authority(country)
        NativeBrokerAdapter._authority(
            grant,
            action_type="move_fleet",
            risk=ActionRisk.STATE_CHANGE,
            world=view,
        )
        if grant != authority:
            raise AuthorityError("military_authority_changed")
        return view

    def service_for(observation, authority):
        adapter = native_ports.adapters.get("fleet_operations")
        if adapter is None:
            raise MilitaryError("current_move_offer_provider_unavailable")
        service = adapter.service(observation.campaign_id, authority.actor_country_id)
        if (
            service.campaign_id != observation.campaign_id
            or service.authority.actor_country_id != authority.actor_country_id
            or service.authority.application_id != "fleet_operations"
            or not service.authority.execution_authorized
            or "move_fleet" not in service.authority.granted_action_types
            or ActionRisk.STATE_CHANGE not in service.authority.allowed_risk_classes
        ):
            raise AuthorityError("military_native_service_authority_mismatch")
        return service

    def quote(world, *, fleet_id, destination_system_id, authority):
        observation = NativeBrokerAdapter.source_snapshot(world)
        target = {"fleet_id": fleet_id, "destination_system_id": destination_system_id}
        with native_ports.lock:
            try:
                view = current(observation, authority)
                fleet = view.fleet(fleet_id)
                eligibility = fleet.combat_group_eligibility
                if not eligibility.planning_allowed:
                    return MoveQualification(
                        "unavailable", ", ".join(eligibility.reasons)
                    )
                service = service_for(observation, authority)
                report = query_native_actions(
                    service,
                    action_type="move_fleet",
                    target=target,
                    allow_pause=False,
                )
                if (
                    report.get("status") != "native_valid"
                    or len(report.get("instances", ())) != 1
                ):
                    rejected = next(
                        (
                            r
                            for r in report.get("rejected", ())
                            if r.get("target") == target
                        ),
                        {},
                    )
                    status = (
                        "rejected"
                        if rejected.get("native_rule_false") is True
                        else "unavailable"
                    )
                    return MoveQualification(
                        status,
                        str(
                            rejected.get("reason")
                            or report.get("reason")
                            or report.get("status")
                        ),
                    )
                instance = report["instances"][0]["instance_id"]
                action = service._offer_action(instance)
                candidate = service.store.get(action.candidate.candidate_id)
                proof = dict(candidate.validation)
                runtime = proof.get("runtime_evidence")
                if runtime is not None:
                    source_bound = (
                        runtime.get("source") == "native_runtime"
                        and runtime.get("build_id") == candidate.context.build_id
                        and runtime.get("sdk_fingerprint")
                        == candidate.context.sdk_fingerprint
                        and runtime.get("world_identity")
                        == candidate.context.world_identity
                        and runtime.get("instance_id") == candidate.context.instance_id
                        and runtime.get("country_id") == world.country_id
                        and runtime.get("fleet_id") == fleet_id
                        and runtime.get("destination_system_id")
                        == destination_system_id
                        and str(runtime.get("native_game_date"))
                        == action.source_snapshot.game_date
                        and all(
                            runtime.get(key) is True
                            for key in ("paused", "single_player", "authorized")
                        )
                    )
                else:
                    source_bound = (
                        proof.get("save_evidence", {}).get("save_sha256")
                        == observation.save_sha256
                    )
                if (
                    action.application_id != "fleet_operations"
                    or action.action_type != "move_fleet"
                    or action.target.model_dump(mode="json") != target
                    or action.authority != service.authority
                    or candidate.actor_country_id != world.country_id
                    or action.source_snapshot.campaign_id != world.session_id
                    or action.source_snapshot.source_kind != "native_state"
                    or action.source_snapshot.world_identity
                    != candidate.context.world_identity
                    or action.source_snapshot.runtime_instance_id
                    != candidate.context.instance_id
                    or proof.get("native_is_valid") is not True
                    or proof.get("submitted") is not False
                    or candidate.context != service.store.context
                    or not source_bound
                ):
                    return MoveQualification(
                        "unavailable", "current_move_offer_binding_mismatch"
                    )
                current(observation, authority)
                return MoveQualification(
                    "qualified",
                    "native_valid",
                    CurrentMoveOffer(
                        instance,
                        observation,
                        action,
                        authority,
                        proof,
                    ),
                )
            except (ValueError, KeyError, OSError, RuntimeError) as error:
                return MoveQualification("unavailable", str(error))

    def submit(offer, *, request_id, intent_id):
        with native_ports.lock:
            try:
                service = service_for(offer.observation, offer.authority)
                action = service._offer_action(offer.instance_id, request_id)
                if action != offer.action.model_copy(update={"request_id": request_id}):
                    raise AuthorityError("military_native_offer_changed")
                fingerprint = service.broker._execution_fingerprint(action)
                recorded, _ = service.store.broker_result(request_id, fingerprint)
                if recorded:
                    return service.execute_recorded_instance(
                        offer.instance_id, request_id=request_id
                    )
                candidate = service.store.get(action.candidate.candidate_id)
                if candidate.context != service.store.context:
                    raise AuthorityError("military_native_build_or_frame_changed")
                current(offer.observation, offer.authority)
            except (ValueError, RuntimeError, KeyError, OSError) as error:
                raise SessionWriteDenied(str(error)) from error
            # NativePlay rechecks its Native frame/candidate and owns the durable
            # Broker ledger, Post and receipt. The ArmyGroup request ID is kept.
            return service.execute_instance(offer.instance_id, request_id=request_id)

    return MovementPort(quote, submit)
