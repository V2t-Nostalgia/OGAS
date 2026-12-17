"""Read an existing authorized military pause; never pause or submit a command."""

from iag.stellaris.execution.session_admission import player_session

from .automatic_turn import CURRENT_TURN, binding_identity
from .session_policy import SessionWriteDenied


def paused_military_window(service, country, *, require_pause: bool = True):
    """Bind runtime observation to the existing actor/process admission."""
    service.require_live_game()
    service.require_scope(service.session_id, country)
    service._require_current_autonomy()
    session_id = service.session_id
    bound = service._windows_native_session
    endpoint = (service._session_launch or {}).get("pipe")
    if not bound or not endpoint:
        raise SessionWriteDenied("military_bound_native_session_required")
    controller = bound["country_id"]
    managed = country != controller

    def actor_context():
        context = service.automatic_turn.context(country)
        if context is None:
            return None
        actor, _ = service._managed_controller().bind(country, read_only=True)
        scope = actor.get("execution_scope", {})
        identity = [country, scope.get("world_generation"), scope.get("claim_sequence")]
        if (
            context[0] != endpoint
            or scope.get("kind") != "managed_empire"
            or context[1].get("decision_actor_identity") != identity
            or actor.get("country_id") != country
            or actor.get("controller_country_id") != controller
        ):
            return None
        return {**actor, "decision_actor_identity": identity}

    if managed:
        bound = actor_context()
        if bound is None:
            raise SessionWriteDenied("military_runtime_actor_mismatch")
    bound = dict(bound)
    actor = (bound.get("decision_actor_identity") or [bound["country_id"]])[0]
    if actor != country:
        raise SessionWriteDenied("military_runtime_actor_mismatch")
    identity = binding_identity(endpoint, bound)
    permit = CURRENT_TURN.get() or service.automatic_turn.external_permit

    def status(_endpoint, _session, operation):
        if operation != "status":
            raise ValueError(
                "Military observation synchronization only reads pause status"
            )
        service.require_scope(session_id, country)
        if permit is not None and not permit.open():
            raise SessionWriteDenied("automatic_turn_finished")
        service._require_current_autonomy()
        current = service._windows_native_session
        if managed:
            current = actor_context()
        if current is None or binding_identity(endpoint, current) != identity:
            raise SessionWriteDenied("military_native_session_changed")
        native = service._platform_native_status()
        if (
            native.get("authorized") is not True
            or type(native.get("paused")) is not bool
            or (require_pause and native.get("paused") is not True)
            or country not in native.get("authorized_country_ids", ())
            or not player_session(native)
            or native.get("country_id") != controller
            or native.get("world_identity") != bound["world_identity"]
            or native.get("instance_id") != bound["instance_id"]
        ):
            raise SessionWriteDenied("military_runtime_actor_or_window_mismatch")
        live = service._live_campaign_identity(refresh=True)
        if not live or live.get("player_country_id") != controller:
            raise SessionWriteDenied("military_runtime_actor_mismatch")
        date = live.get("date")
        if not date:
            raise SessionWriteDenied("military_current_date_unavailable")
        if managed:
            from iag.stellaris.execution.native_windows import current_session_status

            native = current_session_status(service.executor.native_client(), bound)
        frame = {
            key: bound.get(key)
            for key in ("build_id", "sdk_fingerprint", "world_identity", "instance_id")
        }
        frame.update(
            country_id=country,
            player_country_id=controller,
            game_date=date,
            native_game_date=native.get("game_date"),
            paused=native.get("paused"),
            authorized=native.get("authorized"),
            single_player=native.get("single_player"),
        )
        if any(value is None for value in frame.values()):
            raise SessionWriteDenied("runtime_military_frame_incomplete")
        if frame["authorized"] is not True or (require_pause and frame["paused"] is not True):
            raise SessionWriteDenied("military_runtime_actor_or_window_mismatch")
        if not frame["single_player"]:
            frame["multiplayer_guard"] = native["multiplayer_guard"]
        return "confirmed", "", {"game_date": date, "runtime_frame": frame}

    status(endpoint, bound, "status")
    return endpoint, bound, status
