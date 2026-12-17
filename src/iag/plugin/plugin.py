"""What every plugin is, and who is calling it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from iag.plugin.event import EventMessage


@dataclass(frozen=True)
class Caller:
    """The minister a prompt, state line or tool call is for."""

    country_id: int
    role: str            # supreme_leader | economy | diplomacy | military
    empire: str
    game_date: str | None
    campaign: str        # one id per campaign; key stored data by it so a new game starts clean
    timeline: int = 0


API = 1  # raised when a change would break plugins written for the previous number


class Plugin:
    # What a community plugin says about itself; shown to the player before it is enabled.
    version: str = "0.0.0"
    author: str = ""
    description: str = ""
    api: int = API   # the plugin API this was written for

    def __init__(self) -> None:
        self.name: str = ""          # defaults to the plugin's directory name
        self.enabled: bool = True    # the player's setting overrides this default
        self.data_dir: Path | None = None   # a directory of the plugin's own, set by the host
        self.host = None

    def on_load(self) -> None:
        """Called once after the host has set ``name``, ``data_dir`` and ``host``."""

    def emit(self, country_id: int, role: str, event_name: str, detail: str = "", *,
             urgency: float = 0.5, emergency: bool = False, game_date: str | None = None) -> None:
        """Tell a minister something happened. Urgency adds to that minister's wake score;
        an emergency wakes it at once."""
        self.host.emit(country_id, role, EventMessage(
            event_name=event_name, detail=detail, emergency_level_float=urgency,
            IsEmergency=emergency, game_date=game_date, source=self.name))
