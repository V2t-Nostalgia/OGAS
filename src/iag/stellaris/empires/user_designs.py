"""Edit a single spawn preference without serializing the player's designs."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
import re

from iag.stellaris.game_knowledge import strip_clausewitz_comments
from iag.stellaris.mods.store import atomic_write_bytes
from iag.stellaris.state.saved_names import name_projection, saved_object_name

from .serializer import USER_EMPIRE_DESIGNS_FILENAME


SPAWN_VALUES = ("yes", "no", "always")
_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|#[^\r\n]*|[{}=]|[^\s{}=#"]+|"')


def _unescape(value: str) -> str:
    return re.sub(r'\\(["\\])', r'\1', value)


def _fields(text: str, start: int, end: int) -> Iterator[tuple[str, int, int]]:
    """Yield immediate keys and original value spans, skipping whole child blocks."""
    tokens = (m for m in _TOKEN.finditer(text, start, end) if not m[0].startswith("#"))
    for key in tokens:
        equals = next(tokens, None)
        value = next(tokens, None)
        if not equals or equals[0] != "=" or not value or value[0] in ('"', "}", "="):
            raise ValueError(f"Invalid empire design near character {key.start()}.")
        last = value
        if value[0] == "{":
            depth = 1
            for last in tokens:
                depth += (last[0] == "{") - (last[0] == "}")
                if not depth:
                    break
            else:
                raise ValueError(f"Unclosed empire design block at character {value.start()}.")
        label = _unescape(key[0][1:-1]) if key[0].startswith('"') else key[0]
        yield label, value.start(), last.end()


@dataclass(frozen=True)
class Design:
    key: str
    name: dict | None
    spawn_enabled: str
    start: int
    end: int


def _designs(text: str) -> Iterator[Design]:
    # Keep the BOM and original line endings in the text used for slicing.
    for key, left, right in _fields(text, int(text.startswith("\ufeff")), len(text)):
        if text[left] != "{":
            continue
        name = spawn = None
        for field, start, end in _fields(text, left + 1, right - 1):
            if field == "name":
                name = saved_object_name("name=" + strip_clausewitz_comments(text[start:end]))
                if name and name.get("literal"):
                    name["key"] = _unescape(name["key"])
            elif field == "spawn_enabled":
                if spawn is not None:
                    raise ValueError(f"Duplicate spawn_enabled in {key}.")
                quoted = int(text[start] == '"')
                spawn = (start + quoted, end - quoted)
        if spawn is None or text[slice(*spawn)] not in SPAWN_VALUES:
            raise ValueError(f"Missing or invalid spawn_enabled in {key}.")
        yield Design(key, name, text[slice(*spawn)], *spawn)


class UserDesigns:
    def __init__(self, user_dir: Path):
        self.path = user_dir / USER_EMPIRE_DESIGNS_FILENAME
        self.backup = user_dir / (USER_EMPIRE_DESIGNS_FILENAME + ".ogas.bak")

    def list_designs(self, catalog: Mapping[str, str]) -> list[dict]:
        text = self.path.read_bytes().decode("utf-8")
        return [
            {"key": d.key, "name": name_projection(d.name, catalog, d.key)["name"],
             "spawn_enabled": d.spawn_enabled}
            for d in _designs(text)
        ]

    def set_spawn(self, key: str, spawn_enabled: str) -> None:
        if spawn_enabled not in SPAWN_VALUES:
            raise ValueError("spawn_enabled must be yes, no or always.")
        original = self.path.read_bytes()
        text = original.decode("utf-8")
        matches = [d for d in _designs(text) if d.key == key]
        if len(matches) != 1:
            raise ValueError("Choose a unique existing empire design.")
        design = matches[0]
        if design.spawn_enabled == spawn_enabled:
            return
        updated = text[:design.start] + spawn_enabled + text[design.end:]
        if not self.backup.exists():
            atomic_write_bytes(self.backup, original)
        atomic_write_bytes(self.path, updated.encode("utf-8"))

    def restore(self) -> None:
        if not self.backup.is_file():
            raise ValueError("No original empire designs backup exists.")
        atomic_write_bytes(self.path, self.backup.read_bytes())
