"""Trusted Stellaris content layers with ``replace_path`` resolution.

When the session's game was started by OGAS, the playset OGAS materialized for
that launch is the authority for which mods are enabled and in which order
(:class:`PlaysetOrder`).  Otherwise the Paradox Launcher's ``dlc_load.json`` (or
an explicit configured list) remains the authority.  This module accepts that
exact order, validates descriptors, and keeps shadowing evidence.  It never sorts
enabled mods into an invented load order.  Order semantics were measured on
Stellaris 4.5.4 (T-033): ``enabled_mods`` order is the load order and a later
layer overrides an earlier one for the same relative path.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .parser import ParseError, ScriptParser

CONTENT_ROOTS = ("common", "events", "decisions", "missions")
TEXT_SUFFIXES = frozenset({".txt"})
# These shipped files contain prose and script examples. Keep indexing any
# other content that happens to use the same relative paths.
VANILLA_SCRIPT_DOCUMENTATION = {
    "common/HOW_TO_MAKE_NEW_SHIPS.txt": "f8d6c798bf207c93fb5a645d557d83cfb50658e70d6cb5613579a1c921170e28",
    "common/edicts/99_README_EDICTS.txt": "fb8472d680331369ab9e1f5847002992989886b7f2a07cf2ec5623634ea7497e",
}


class LoadOrderError(ValueError):
    """The configured load plan is incomplete or internally inconsistent."""


class ContentPathOutsideLayerError(LoadOrderError):
    """A linked rule file resolves outside its configured content layer."""


@dataclass(frozen=True)
class PlaysetOrder:
    """The ordered registry descriptors OGAS wrote to ``dlc_load.json`` for this session."""

    playset_id: str
    revision: int
    dlc_load_sha256: str
    user_data_dir: str | Path
    entries: tuple[str, ...]

    @property
    def order_source(self) -> str:
        return (f"ogas_playset:{self.playset_id}@r{self.revision}"
                f"#dlc_load_sha256={self.dlc_load_sha256}")


@dataclass(frozen=True)
class ContentLayer:
    ordinal: int
    name: str
    root: Path
    descriptor_path: Path | None
    descriptor_sha256: str | None
    replace_paths: tuple[str, ...]
    dependencies: tuple[str, ...]
    source: str
    supported_version: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ordinal": self.ordinal,
            "name": self.name,
            "root": str(self.root),
            "descriptor_path": str(self.descriptor_path)
            if self.descriptor_path is not None
            else None,
            "descriptor_sha256": self.descriptor_sha256,
            "replace_paths": list(self.replace_paths),
            "dependencies": list(self.dependencies),
            "source": self.source,
            "supported_version": self.supported_version,
        }


@dataclass(frozen=True)
class EffectiveFile:
    layer_ordinal: int
    layer_name: str
    relative_path: str
    absolute_path: Path
    sha256: str
    size: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "layer_ordinal": self.layer_ordinal,
            "layer_name": self.layer_name,
            "relative_path": self.relative_path,
            "absolute_path": str(self.absolute_path),
            "sha256": self.sha256,
            "size": self.size,
        }


@dataclass(frozen=True)
class FileShadow:
    shadowed: EffectiveFile
    by_layer_ordinal: int
    by_layer_name: str
    reason: str
    replacement_path: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "shadowed": self.shadowed.as_dict(),
            "by_layer_ordinal": self.by_layer_ordinal,
            "by_layer_name": self.by_layer_name,
            "reason": self.reason,
            "replacement_path": self.replacement_path,
        }


@dataclass(frozen=True)
class LoadPlan:
    game_version: str
    order_source: str
    layers: tuple[ContentLayer, ...]
    files: tuple[EffectiveFile, ...]
    shadows: tuple[FileShadow, ...]
    warnings: tuple[str, ...]
    fingerprint: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "game_version": self.game_version,
            "order_source": self.order_source,
            "layers": [layer.as_dict() for layer in self.layers],
            "files": [file.as_dict() for file in self.files],
            "shadows": [shadow.as_dict() for shadow in self.shadows],
            "warnings": list(self.warnings),
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class _Descriptor:
    name: str
    content_path: str | None
    replace_paths: tuple[str, ...]
    dependencies: tuple[str, ...]
    supported_version: str | None
    sha256: str


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_replacement(value: str) -> str:
    normalized = str(PurePosixPath(value.replace("\\", "/"))).strip("/")
    relative = PurePosixPath(normalized)
    if not normalized or relative.is_absolute() or ".." in relative.parts:
        raise LoadOrderError(f"Invalid replace_path: {value!r}")
    return normalized


def _parse_descriptor(parser: ScriptParser, path: Path) -> _Descriptor:
    try:
        raw = path.read_bytes()
        nodes = parser.parse(raw.decode("utf-8-sig"), str(path))
    except (OSError, UnicodeError, ParseError) as error:
        raise LoadOrderError(f"Cannot parse mod descriptor {path}: {error}") from error
    values: dict[str, list[str]] = {}
    for node in nodes:
        if node.key and node.value is not None:
            values.setdefault(node.key, []).append(node.value)
        elif node.key == "dependencies" and node.children:
            values.setdefault("dependencies", []).extend(
                child.value for child in node.children if child.value is not None
            )
    name = (values.get("name") or [path.stem])[-1]
    content_paths = values.get("path") or []
    if len(content_paths) > 1:
        raise LoadOrderError(f"Descriptor has multiple path values: {path}")
    return _Descriptor(
        name=name,
        content_path=content_paths[0] if content_paths else None,
        replace_paths=tuple(
            dict.fromkeys(
                _safe_replacement(value) for value in values.get("replace_path", ())
            )
        ),
        dependencies=tuple(dict.fromkeys(values.get("dependencies", ()))),
        supported_version=(values.get("supported_version") or [None])[-1],
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def _existing(path: str | Path, *, base: Path | None = None) -> Path | None:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() and base is not None:
        candidate = base / candidate
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    return resolved


def _resolve_mod_entry(
    entry: str | Path | Mapping[str, Any],
    parser: ScriptParser,
    *,
    game_root: Path,
    user_data_dir: Path | None,
) -> tuple[Path, Path | None, _Descriptor | None]:
    if isinstance(entry, Mapping):
        value = entry.get("descriptor") or entry.get("path")
        if not value:
            raise LoadOrderError("Mod entry mapping requires descriptor or path")
        entry = str(value)
    bases = [
        base for base in (user_data_dir, game_root, Path.cwd()) if base is not None
    ]
    candidate: Path | None = None
    for base in bases:
        candidate = _existing(entry, base=base)
        if candidate is not None:
            break
    if candidate is None:
        raise LoadOrderError(f"Enabled mod entry does not exist: {entry}")
    if candidate.is_file() and candidate.suffix.lower() == ".mod":
        descriptor = _parse_descriptor(parser, candidate)
        if descriptor.content_path is None:
            raise LoadOrderError(f"Mod descriptor has no path: {candidate}")
        content = Path(descriptor.content_path).expanduser()
        if not content.is_absolute():
            attempts = (candidate.parent / content, candidate.parent.parent / content)
            root = next((item.resolve() for item in attempts if item.is_dir()), None)
        else:
            root = _existing(content)
        if root is None or not root.is_dir():
            raise LoadOrderError(
                f"Mod content path is missing for {candidate}: {descriptor.content_path}"
            )
        return root, candidate, descriptor
    if not candidate.is_dir():
        raise LoadOrderError(
            f"Mod entry is neither a descriptor nor directory: {candidate}"
        )
    embedded = candidate / "descriptor.mod"
    descriptor = _parse_descriptor(parser, embedded) if embedded.is_file() else None
    return candidate, embedded if embedded.is_file() else None, descriptor


def _configured_entries(config: Mapping[str, Any]) -> tuple[Sequence[Any] | None, str]:
    for key in ("mod_load_order", "enabled_mods"):
        value = config.get(key)
        if value is not None:
            if not isinstance(value, (list, tuple)):
                raise LoadOrderError(f"{key} must be an ordered list")
            return value, key
    value = config.get("mods")
    if isinstance(value, (list, tuple)):
        return value, "mods"
    if isinstance(value, Mapping):
        ordered = value.get("load_order")
        if not isinstance(ordered, (list, tuple)):
            raise LoadOrderError("mods mapping requires an ordered load_order list")
        return ordered, "mods.load_order"
    return None, "base_game_only"


def _default_user_data_dirs() -> tuple[Path, ...]:
    configured = os.environ.get("IAG_STELLARIS_USER_DATA", "").strip()
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured).expanduser())
    home = Path.home()
    candidates.extend(
        (
            home / "Documents" / "Paradox Interactive" / "Stellaris",
            home / "OneDrive" / "Documents" / "Paradox Interactive" / "Stellaris",
            home / ".local" / "share" / "Paradox Interactive" / "Stellaris",
        )
    )
    return tuple(dict.fromkeys(path for path in candidates if path.is_dir()))


def _discover_launcher_order(
    *,
    dlc_load_path: str | Path | None,
    user_data_dir: str | Path | None,
) -> tuple[Sequence[Any], Path] | None:
    candidates: list[Path] = []
    if dlc_load_path is not None:
        candidates.append(Path(dlc_load_path).expanduser())
    if user_data_dir is not None:
        candidates.append(Path(user_data_dir).expanduser() / "dlc_load.json")
    else:
        candidates.extend(path / "dlc_load.json" for path in _default_user_data_dirs())
    seen: set[Path] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        try:
            raw = resolved.read_bytes()
            document = json.loads(raw.decode("utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise LoadOrderError(
                f"Cannot read launcher load order {resolved}: {error}"
            ) from error
        enabled = document.get("enabled_mods")
        if not isinstance(enabled, list):
            raise LoadOrderError(f"Launcher file has no enabled_mods list: {resolved}")
        if any(not isinstance(item, str) or not item.strip() for item in enabled):
            raise LoadOrderError(
                f"Launcher enabled_mods must contain non-empty strings: {resolved}"
            )
        return enabled, resolved
    return None


def _layer_files(root: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    files: list[tuple[str, Path]] = []
    warnings: list[str] = []
    for top in CONTENT_ROOTS:
        directory = root / top
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            try:
                resolved = path.resolve(strict=True)
            except OSError:
                warnings.append(f"Skipped unreadable content file: {path}")
                continue
            if not resolved.is_relative_to(root):
                raise ContentPathOutsideLayerError(f"Content symlink escapes layer root: {path}")
            relative = resolved.relative_to(root).as_posix()
            files.append((relative, resolved))
    return files, warnings


def build_load_plan(
    game_root: str | Path,
    parser: ScriptParser,
    *,
    enabled_mods: Sequence[Any] = (),
    game_version: str = "unknown",
    order_source: str = "configured",
    user_data_dir: str | Path | None = None,
    dlc_load_path: str | Path | None = None,
    read_launcher_order: bool = True,
    playset: PlaysetOrder | None = None,
) -> LoadPlan:
    """Validate and fingerprint the exact ordered content layers."""

    if playset is not None:
        if enabled_mods and list(enabled_mods) != list(playset.entries):
            raise LoadOrderError(
                "Configured enabled_mods disagree with the session's OGAS playset"
            )
        enabled_mods = playset.entries
        order_source = playset.order_source
        user_data_dir = playset.user_data_dir
        read_launcher_order = False

    base_root = Path(game_root).expanduser().resolve(strict=True)
    if not base_root.is_dir():
        raise LoadOrderError(f"Game root is not a directory: {base_root}")
    user_root = (
        Path(user_data_dir).expanduser().resolve(strict=True)
        if user_data_dir is not None
        else None
    )
    layers: list[ContentLayer] = [
        ContentLayer(
            ordinal=0,
            name=base_root.name or "base_game",
            root=base_root,
            descriptor_path=None,
            descriptor_sha256=None,
            replace_paths=(),
            dependencies=(),
            source="game_root",
        )
    ]
    warnings: list[str] = []
    if not enabled_mods and read_launcher_order:
        launcher = _discover_launcher_order(
            dlc_load_path=dlc_load_path,
            user_data_dir=user_data_dir,
        )
        if launcher is not None:
            enabled_mods, launcher_path = launcher
            if user_root is None:
                user_root = launcher_path.parent.resolve(strict=True)
            launcher_sha256 = _sha256_file(launcher_path)
            order_source = f"dlc_load.json:{launcher_path}#sha256={launcher_sha256}"
            warnings.append(
                "Enabled mod order was read from the launcher's dlc_load.json "
                "enabled_mods list; entries and dependencies were validated."
            )
    if playset is not None:
        warnings.append(
            "Enabled mod order is the OGAS playset materialized for this game launch."
        )
    if not enabled_mods:
        if order_source == "configured":
            order_source = "base_game_only"
        warnings.append("No enabled mods were supplied; only the game root is indexed.")
    seen_roots = {base_root}
    for index, entry in enumerate(enabled_mods, start=1):
        root, descriptor_path, descriptor = _resolve_mod_entry(
            entry, parser, game_root=base_root, user_data_dir=user_root
        )
        if root in seen_roots:
            raise LoadOrderError(f"Content root appears more than once: {root}")
        seen_roots.add(root)
        name = descriptor.name if descriptor is not None else root.name
        layers.append(
            ContentLayer(
                ordinal=index,
                name=name,
                root=root,
                descriptor_path=descriptor_path,
                descriptor_sha256=descriptor.sha256 if descriptor is not None else None,
                replace_paths=descriptor.replace_paths
                if descriptor is not None
                else (),
                dependencies=descriptor.dependencies if descriptor is not None else (),
                source="enabled_mod_order",
                supported_version=descriptor.supported_version
                if descriptor is not None
                else None,
            )
        )

    names_to_ordinal: dict[str, int] = {}
    for layer in layers[1:]:
        if layer.name in names_to_ordinal:
            warnings.append(f"Duplicate mod display name in load order: {layer.name}")
        names_to_ordinal.setdefault(layer.name, layer.ordinal)
    for layer in layers[1:]:
        for dependency in layer.dependencies:
            required = names_to_ordinal.get(dependency)
            if required is not None and required >= layer.ordinal:
                raise LoadOrderError(
                    f"Mod {layer.name!r} depends on {dependency!r}, which is not loaded before it"
                )
            if required is None:
                warnings.append(
                    f"Dependency {dependency!r} of {layer.name!r} is not a loaded local mod"
                )

    selected: dict[str, EffectiveFile] = {}
    shadows: list[FileShadow] = []
    for layer in layers:
        for replacement in layer.replace_paths:
            prefix = replacement.rstrip("/") + "/"
            for relative, existing in tuple(selected.items()):
                if relative.startswith(prefix):
                    shadows.append(
                        FileShadow(
                            shadowed=existing,
                            by_layer_ordinal=layer.ordinal,
                            by_layer_name=layer.name,
                            reason="replace_path",
                            replacement_path=replacement,
                        )
                    )
                    selected.pop(relative)
        files, layer_warnings = _layer_files(layer.root)
        warnings.extend(layer_warnings)
        for relative, path in files:
            raw = path.read_bytes()
            sha256 = hashlib.sha256(raw).hexdigest()
            if layer.ordinal == 0 and VANILLA_SCRIPT_DOCUMENTATION.get(relative) == sha256:
                continue
            previous = selected.get(relative)
            if previous is not None:
                shadows.append(
                    FileShadow(
                        shadowed=previous,
                        by_layer_ordinal=layer.ordinal,
                        by_layer_name=layer.name,
                        reason="same_relative_path",
                    )
                )
            selected[relative] = EffectiveFile(
                layer_ordinal=layer.ordinal,
                layer_name=layer.name,
                relative_path=relative,
                absolute_path=path,
                sha256=sha256,
                size=len(raw),
            )
    if not selected:
        warnings.append("No supported .txt content files were found.")

    files_sorted = tuple(sorted(selected.values(), key=lambda item: item.relative_path))
    fingerprint_payload = {
        "schema": "iag.rules.load_plan.v1",
        "game_version": game_version,
        "order_source": order_source,
        "layers": [layer.as_dict() for layer in layers],
        "files": [
            {
                "layer_ordinal": file.layer_ordinal,
                "relative_path": file.relative_path,
                "sha256": file.sha256,
            }
            for file in files_sorted
        ],
    }
    fingerprint = hashlib.sha256(
        json.dumps(
            fingerprint_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return LoadPlan(
        game_version=game_version,
        order_source=order_source,
        layers=tuple(layers),
        files=files_sorted,
        shadows=tuple(shadows),
        warnings=tuple(dict.fromkeys(warnings)),
        fingerprint=fingerprint,
    )


def plan_from_config(config: Mapping[str, Any], parser: ScriptParser) -> LoadPlan:
    """Resolve a game root and launcher-authoritative mod order from config."""

    section = config.get("rules", config)
    if not isinstance(section, Mapping):
        raise LoadOrderError("rules config must be a mapping")
    game_root = (
        section.get("game_root")
        or section.get("stellaris_game_path")
        or section.get("game_path")
    )
    if not game_root:
        raise LoadOrderError("rules config requires game_root or stellaris_game_path")
    entries, source_key = _configured_entries(section)
    order_source = str(section.get("load_order_source") or source_key)
    if entries is None:
        entries = ()
    return build_load_plan(
        str(game_root),
        parser,
        enabled_mods=entries,
        game_version=str(section.get("game_version") or "unknown"),
        order_source=order_source,
        user_data_dir=section.get("user_data_dir")
        or section.get("stellaris_user_data_dir"),
        dlc_load_path=section.get("dlc_load_path"),
        read_launcher_order=bool(section.get("read_launcher_order", True)),
    )
