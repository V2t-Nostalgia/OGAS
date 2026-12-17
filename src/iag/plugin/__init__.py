"""OGAS plugins: give the ministers new tools, instructions, state and reasons to wake."""

from iag.plugin.contract import ogas
from iag.plugin.event import AttractorConfig, EventMessage, EventRouter
from iag.plugin.plugin import Caller, Plugin

__all__ = ["AttractorConfig", "Caller", "EventMessage", "EventRouter", "Plugin", "ogas"]
