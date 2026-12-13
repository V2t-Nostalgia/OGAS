"""Stellaris ``.mod`` descriptors: strict reading and OGAS-owned generation."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|#[^\n]*|([{}=])|([^\s{}=#"]+)')
_LIST_KEYS = frozenset({"tags", "dependencies"})
_REPEATABLE = frozenset({"replace_path"})
GENERATED_PREFIX = "ogas_"


class DescriptorError(ValueError):
    """A descriptor is unreadable or structurally invalid."""


@dataclass(frozen=True)
class Descriptor:
    name: str | None
    path: str | None
    version: str | None
    supported_version: str | None
    remote_file_id: str | None
    tags: tuple[str, ...]
    dependencies: tuple[str, ...]
    replace_paths: tuple[str, ...]
    sha256: str


def _tokens(text: str):
    for match in _TOKEN.finditer(text):
        if match.group(0).startswith("#"):
            continue
        if match.group(1) is not None:
            yield "str", match.group(1).replace('\\"', '"').replace("\\\\", "\\")
        elif match.group(2) is not None:
            yield "op", match.group(2)
        else:
            yield "str", match.group(3)


def parse_descriptor(raw: bytes) -> Descriptor:
    """Parse the flat descriptor grammar; nested blocks other than lists are rejected."""

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise DescriptorError(f"Descriptor is not UTF-8: {error}") from error
    tokens = list(_tokens(text))
    scalars: dict[str, str] = {}
    lists: dict[str, list[str]] = {key: [] for key in _LIST_KEYS}
    repeated: dict[str, list[str]] = {key: [] for key in _REPEATABLE}
    index = 0
    while index < len(tokens):
        kind, key = tokens[index]
        if kind != "str" or index + 2 > len(tokens) or tokens[index + 1] != ("op", "="):
            raise DescriptorError(f"Expected key = value near token {index}")
        index += 2
        if index >= len(tokens):
            raise DescriptorError(f"Missing value for {key}")
        kind, value = tokens[index]
        if (kind, value) == ("op", "{"):
            items: list[str] = []
            index += 1
            while index < len(tokens) and tokens[index] != ("op", "}"):
                if tokens[index][0] != "str":
                    raise DescriptorError(f"Nested block in {key} is not supported")
                items.append(tokens[index][1])
                index += 1
            if index >= len(tokens):
                raise DescriptorError(f"Unterminated block for {key}")
            lists.setdefault(key, []).extend(items)
        elif kind == "str":
            if key in _REPEATABLE:
                repeated[key].append(value)
            elif key in scalars:
                raise DescriptorError(f"Duplicate descriptor key: {key}")
            else:
                scalars[key] = value
        else:
            raise DescriptorError(f"Unexpected {value!r} after {key} =")
        index += 1
    return Descriptor(
        name=scalars.get("name"),
        path=scalars.get("path") or scalars.get("archive"),
        version=scalars.get("version"),
        supported_version=scalars.get("supported_version"),
        remote_file_id=scalars.get("remote_file_id"),
        tags=tuple(lists.get("tags", ())),
        dependencies=tuple(lists.get("dependencies", ())),
        replace_paths=tuple(repeated["replace_path"]),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def _quote(value: str) -> str:
    if any(ch in value for ch in '\r\n'):
        raise DescriptorError("Descriptor values cannot contain line breaks")
    return '"' + value.replace("\\", "/").replace('"', '\\"') + '"'


def render_generated_descriptor(*, embedded: Descriptor | None, content_path: str,
                                steam_id: str, fallback_name: str) -> bytes:
    """Build an OGAS-owned registry descriptor for a Workshop item without one.

    The item's own ``descriptor.mod`` supplies name, version, tags and dependencies;
    only ``path`` and ``remote_file_id`` are added.  Paths use forward slashes, as the
    Paradox Launcher writes them.
    """

    if not steam_id.isdecimal():
        raise DescriptorError("Workshop item IDs are decimal")
    lines = []
    if embedded is not None and embedded.version:
        lines.append(f"version={_quote(embedded.version)}")
    if embedded is not None and embedded.tags:
        lines.append("tags={\n" + "".join(f"\t{_quote(tag)}\n" for tag in embedded.tags) + "}")
    lines.append(f"name={_quote((embedded.name if embedded else None) or fallback_name)}")
    if embedded is not None and embedded.supported_version:
        lines.append(f"supported_version={_quote(embedded.supported_version)}")
    if embedded is not None and embedded.dependencies:
        lines.append("dependencies={\n" + "".join(f"\t{_quote(d)}\n" for d in embedded.dependencies) + "}")
    for replacement in embedded.replace_paths if embedded is not None else ():
        lines.append(f"replace_path={_quote(replacement)}")
    lines.append(f"path={_quote(content_path)}")
    lines.append(f"remote_file_id={_quote(steam_id)}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def version_matches(supported_version: str | None, game_version: str | None) -> bool | None:
    """Compare ``supported_version`` (``4.5.*`` / ``v4.5.*``) with a numeric game version.

    Returns ``None`` when either side is unknown so callers report ``unknown``
    rather than inventing compatibility.
    """

    if not supported_version or not game_version:
        return None
    numeric = re.search(r"\d+(?:\.\d+)*", game_version)
    if numeric is None:
        return None
    pattern = supported_version.strip().lstrip("vV")
    if not re.fullmatch(r"[\d*]+(?:\.[\d*]+)*", pattern):
        return None
    version_parts = numeric.group(0).split(".")
    pattern_parts = pattern.split(".")
    for index, part in enumerate(pattern_parts):
        if part == "*":
            return True
        if index >= len(version_parts) or not fnmatchcase(version_parts[index], part):
            return False
    return len(pattern_parts) >= len(version_parts) or pattern_parts[-1] == "*"
