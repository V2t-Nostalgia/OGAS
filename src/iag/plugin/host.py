"""Finds plugins, loads them, and hands what they offer to the ministers."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path

from iag.agent.tools import Tool
from iag.plugin.contract import ogas
from iag.plugin.event import EventMessage
from iag.plugin.plugin import API, Caller, Plugin


class PluginHost:
    """A plugin is a directory with a ``main.py`` that registers one or more Plugin classes.
    ``enabled(name, default)`` is the player's choice; ``emit`` delivers a plugin's events."""

    def __init__(self, directories: list[Path], *, data_dir: Path,
                 emit: Callable[[int, str, EventMessage], None],
                 enabled: Callable[[str, bool], bool] = lambda name, default: default) -> None:
        self.directories, self.data_dir, self.emit, self._enabled = directories, data_dir, emit, enabled
        self.loaded: list[Plugin] = []
        self.errors: dict[str, str] = {}

    def load(self) -> None:
        for directory in self.directories:
            for main in sorted(directory.glob("*/main.py")) if directory.is_dir() else ():
                name = main.parent.name
                if any(plugin.name == name for plugin in self.loaded):
                    continue
                known = len(ogas.plugin_registered)
                try:
                    spec = importlib.util.spec_from_file_location(f"ogas_plugin_{name}", main)
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[spec.name] = module
                    spec.loader.exec_module(module)
                    for cls in ogas.plugin_registered[known:]:
                        if cls.api != API:
                            raise RuntimeError(f"written for plugin API {cls.api}; this OGAS provides API {API}")
                        plugin = cls()
                        plugin.name = plugin.name or name
                        plugin.data_dir, plugin.host = self.data_dir / plugin.name, self
                        plugin.data_dir.mkdir(parents=True, exist_ok=True)
                        plugin.on_load()
                        self.loaded.append(plugin)
                except Exception as error:  # one broken plugin is reported; the others still load
                    del ogas.plugin_registered[known:]
                    self.errors[name] = f"{type(error).__name__}: {error}"

    def active(self) -> list[Plugin]:
        return [plugin for plugin in self.loaded if self._enabled(plugin.name, plugin.enabled)]

    def _offers(self, kind: str, plugins: list[Plugin] | None = None):
        for plugin in self.active() if plugins is None else plugins:
            for attribute in dir(type(plugin)):
                marked = getattr(getattr(type(plugin), attribute), "__ogas__", None)
                if marked and marked[0] == kind:
                    yield plugin, getattr(plugin, attribute), marked[1]

    def prompts(self, caller: Caller) -> list[str]:
        return [text for _, method, _ in self._offers("prompt") if (text := method(caller))]

    def states(self, caller: Caller) -> list[str]:
        return [text for _, method, _ in self._offers("state") if (text := method(caller))]

    def tools(self, caller: Caller) -> list[Tool]:
        result = []
        for _, method, spec in self._offers("tool"):
            parameters = spec["parameters"]
            result.append(Tool(spec["name"], spec["description"],
                               parameters(caller) if callable(parameters) else parameters,
                               lambda arguments, call, method=method: method(arguments, caller)))
        return result

    def status(self) -> dict:
        active = {plugin.name for plugin in self.active()}
        return {"api": API,
                "plugins": [{"name": plugin.name, "enabled": plugin.name in active,
                             "version": plugin.version, "author": plugin.author,
                             "description": plugin.description,
                             "tools": [spec["name"] for _, _, spec in self._offers("tool", [plugin])]}
                            for plugin in self.loaded],
                "errors": self.errors, "directories": [str(path) for path in self.directories]}
