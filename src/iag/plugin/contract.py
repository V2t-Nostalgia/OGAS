"""The plugin contract. ``ogas`` marks a plugin class and what it offers the ministers.

    from iag.plugin import ogas, Plugin

    @ogas.register
    class Weather(Plugin):
        @ogas.prompt
        def prompt(self, caller): return "You can ask about the weather."

        @ogas.tool("forecast", "Tomorrow's weather.", {"type": "object", "properties": {}})
        def forecast(self, arguments, caller): return {"sky": "clear"}

        @ogas.state
        def state(self, caller): return "Weather: clear."
"""

from __future__ import annotations

from collections.abc import Callable

from .plugin import Caller

EMPTY = {"type": "object", "properties": {}}


class PluginRegister:
    def __init__(self) -> None:
        self.plugin_registered: list[type] = []

    def register(self, cls):
        """Class decorator: this class is a plugin."""
        if cls not in self.plugin_registered:
            self.plugin_registered.append(cls)
        return cls

    def prompt(self, func):
        """Method ``(self, caller) -> str``: a paragraph added to that minister's instructions."""
        func.__ogas__ = ("prompt", {})
        return func

    def state(self, func):
        """Method ``(self, caller) -> str``: a line added to what the minister sees as "now"."""
        func.__ogas__ = ("state", {})
        return func

    def tool(self, name: str | None = None, description: str = "", parameters: dict | Callable[[Caller], dict] | None = None):
        """Method ``(self, arguments, caller) -> result``: a tool the ministers can call.
        What it returns, or the exception it raises, is what the minister reads."""
        def mark(func):
            func.__ogas__ = ("tool", {"name": name or func.__name__,
                                      "description": description or (func.__doc__ or "").strip(),
                                      "parameters": parameters or EMPTY})
            return func
        return mark


ogas = PluginRegister()
