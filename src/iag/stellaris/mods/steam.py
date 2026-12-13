"""Read-only Steam library discovery for Stellaris Workshop content."""

from __future__ import annotations

import re
from pathlib import Path

STELLARIS_APP_ID = "281990"
_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|//[^\n]*')


class SteamLibraryError(ValueError):
    """``libraryfolders.vdf`` is present but cannot be read as a VDF document."""


def parse_vdf(text: str) -> dict:
    stack: list[dict] = [{}]
    pending: str | None = None
    for match in _VDF_TOKEN.finditer(text):
        if match.group(0).startswith("//"):
            continue
        if match.group(2) == "{":
            if pending is None:
                raise SteamLibraryError("VDF block without a key")
            child: dict = {}
            stack[-1][pending] = child
            stack.append(child)
            pending = None
        elif match.group(2) == "}":
            if len(stack) == 1 or pending is not None:
                raise SteamLibraryError("Unbalanced VDF block")
            stack.pop()
        else:
            value = match.group(1).replace("\\\\", "\\").replace('\\"', '"')
            if pending is None:
                pending = value
            else:
                stack[-1][pending] = value
                pending = None
    if len(stack) != 1 or pending is not None:
        raise SteamLibraryError("Truncated VDF document")
    return stack[0]


def steam_libraries(steam_root: Path | None) -> tuple[Path, ...]:
    """Steam root plus every library listed in ``steamapps/libraryfolders.vdf``."""

    if steam_root is None:
        return ()
    libraries = [Path(steam_root)]
    manifest = Path(steam_root) / "steamapps" / "libraryfolders.vdf"
    if manifest.is_file():
        try:
            document = parse_vdf(manifest.read_text(encoding="utf-8", errors="strict"))
        except UnicodeDecodeError as error:
            raise SteamLibraryError(f"{manifest} is not UTF-8") from error
        folders = document.get("libraryfolders") or document.get("LibraryFolders") or {}
        for key, value in folders.items():
            path = value.get("path") if isinstance(value, dict) else (value if key.isdecimal() else None)
            if isinstance(path, str) and path.strip():
                libraries.append(Path(path))
    unique: dict[str, Path] = {}
    for library in libraries:
        unique.setdefault(str(library).replace("\\", "/").rstrip("/").lower(), library)
    return tuple(unique.values())


def workshop_roots(libraries: tuple[Path, ...]) -> tuple[Path, ...]:
    roots = (library / "steamapps" / "workshop" / "content" / STELLARIS_APP_ID for library in libraries)
    return tuple(root for root in roots if root.is_dir())


def workshop_item_id(content_path: str | Path) -> str | None:
    """Workshop ID when a path is ``…/workshop/content/281990/<id>``, else ``None``."""

    parts = [part.lower() for part in re.split(r"[\\/]+", str(content_path).rstrip("\\/"))]
    if len(parts) >= 4 and parts[-4:-1] == ["workshop", "content", STELLARIS_APP_ID] and parts[-1].isdecimal():
        return parts[-1]
    return None
