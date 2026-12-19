"""Observe the current vanilla diplomacy menu without creating executable offers."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .execution_scope import is_managed_session
from .native_windows import is_windows_session
from .product_actions import WINDOWS_462
from .topbar_alerts import ALERT_DEPARTMENTS


class Entry(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action_key: str = Field(min_length=1)
    possible: bool
    enabled: bool
    reason_text: str


class Menu(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal["ogas.diplomatic_menu.v1"] = Field(alias="schema")
    country_id: int
    target_country_id: int
    can_open: bool
    reason_text: str
    items: list[Entry]


class Notification(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    type_key: str | None = Field(min_length=1)
    widget_attached: bool


class Topbar(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal["ogas.player_topbar.v1"] = Field(alias="schema")
    country_id: int
    notifications: list[Notification]
    alerts: list[str]


class ManagedNotification(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    type_key: str | None = Field(min_length=1)
    widget_attached: None


class ManagedTopbar(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal["ogas.player_topbar.v1"] = Field(alias="schema")
    country_id: int
    notifications: list[ManagedNotification]
    alerts: list[Literal[*ALERT_DEPARTMENTS]] | None


def supported(service):
    session = getattr(getattr(service, "provider", None), "context", None)
    return (is_windows_session(session) and session.get("build_id") == WINDOWS_462
            and (not is_managed_session(session) or (
                type(session.get("controller_country_id")) is int
                and session["controller_country_id"] != session.get("country_id")))
            and service.authority.application_id == "etc"
            and service.authority.actor_country_id == session.get("country_id"))


def observe_topbar(service):
    from iag.applications.native_discovery import _same_frame, _window
    from .windows_department import _saved

    with service._lock:
        if not supported(service):
            raise ValueError("Bound 4.6.2 empire required")
        with _window(service, allow_pause=False) as (_, frame):
            if service.client.inspect_campaign_identity().get("live_topbar"):
                # A paused frame may resume before the read. Use the date stamped
                # together with the actor's alerts on the game thread.
                result = service.client.inspect_player_topbar(country_id=service.authority.actor_country_id,
                    session=service.provider.context, game_date=None)
                _same_frame(service, frame)
                return {**result, "snapshot_id": None, "game_date": result["observed_date"]}
            saved = _saved(service, frame)
            result = service.client.inspect_player_topbar(country_id=service.authority.actor_country_id,
                session=service.provider.context, game_date=frame["game_date"])
            _same_frame(service, frame, same_date=True)
            return {**result, "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"]}


def current_menu(service, target_country_id):
    from .native_runtime import NativeRuntimeError
    from .windows_department import _scope_actor_matches

    # The runtime admits an exact day. Stamp immediately before the call,
    # after contact discovery, and keep the day the game actually admitted.
    live = service.client.inspect_campaign_identity()
    for attempt in range(2):
        if not _scope_actor_matches(service, live):
            raise ValueError("Diplomacy actor changed")
        try:
            menu = service.client.inspect_diplomatic_menu(
                country_id=service.authority.actor_country_id, target_country_id=target_country_id,
                session=service.provider.context, game_date=live["raw_date"])
        except NativeRuntimeError as error:
            if attempt or "observation_unavailable" not in str(error):
                raise
            newer = service.client.inspect_campaign_identity()
            if newer["raw_date"] <= live["raw_date"]:
                raise
            live = newer
        else:
            return menu, live["date"]


def observe(service, *, target_country_id):
    from iag.applications.native_discovery import _same_frame, _window
    from iag.stellaris.state.fleet_profiles import direct_bare_scalar
    from .player_diplomacy_receipts import relation
    from .windows_department import _saved

    with service._lock:
        if not supported(service) or type(target_country_id) is not int:
            raise ValueError("Bound 4.6.2 diplomacy with an exact contact is required")
        with _window(service, allow_pause=False) as (_, frame):
            country = service.authority.actor_country_id
            saved = _saved(service, frame)
            countries = saved.snapshot.index.optional_numeric_map("country")
            if (country == target_country_id or target_country_id not in countries
                    or direct_bare_scalar(relation(countries[country], target_country_id) or "", "contact") != "yes"):
                raise ValueError("Diplomatic target is outside the observed contacts")
            from .live_world_reader import LiveWorldSnapshot
            if isinstance(saved.snapshot, LiveWorldSnapshot):
                menu, date = current_menu(service, target_country_id)
                _same_frame(service, frame)
            else:
                date = saved.visible["game_date"]
                menu = service.client.inspect_diplomatic_menu(country_id=country, target_country_id=target_country_id,
                    session=service.provider.context, game_date=frame["game_date"])
                _same_frame(service, frame, same_date=True)
            return {**menu, "snapshot_id": saved.visible["snapshot_id"] if saved.visible["game_date"] == date else None,
                    "game_date": date, "ignores_cost": True}
