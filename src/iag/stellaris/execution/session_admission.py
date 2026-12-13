"""Use the runtime verdict for the local player. This does not grant authority."""


def controlled_player(guard):
    if not isinstance(guard, dict):
        return False
    role = guard.get("session_server_type")
    route = guard.get("room_route")
    country = guard.get("live_player_country_id")
    return (
        guard.get("schema") == "ogas.multiplayer_guard.v1"
        and guard.get("installed") is True and guard.get("sticky_locked") is False
        and guard.get("write_allowed") is True
        and guard.get("room_state") == "controlled" and guard.get("room_reason") == "verified"
        and type(country) is int and 0 <= country < 0xffffffff
        and ((role == "network_host" and route == "host")
             or (role == "network_client" and route in ("list", "direct")))
    )


def player_session(frame):
    guard = frame.get("multiplayer_guard")
    if isinstance(guard, dict) and "room_state" in guard:
        return (frame.get("single_player") is False and controlled_player(guard)
                and frame.get("country_id") == guard["live_player_country_id"])
    return frame.get("single_player") is True
