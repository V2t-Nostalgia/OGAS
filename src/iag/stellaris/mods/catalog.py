"""Read-only discovery of installed Stellaris mods (local and Steam Workshop).

Discovery never writes.  Workshop items without a registry descriptor are
reported with ``descriptor_kind="pending_generation"``; the materializer creates
the ``mod/ogas_ugc_<id>.mod`` file only when a playset using it is launched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .descriptor import GENERATED_PREFIX, Descriptor, DescriptorError, parse_descriptor, version_matches
from .steam import workshop_item_id, workshop_roots

MAX_DESCRIPTOR_BYTES = 256 * 1024
_UGC_NAME = re.compile(r"^(?:ogas_)?ugc_(\d+)\.mod$", re.IGNORECASE)

# Mod availability, reported on every catalog read.
OK = "ok"
DESCRIPTOR_INVALID = "descriptor_invalid"
CONTENT_MISSING = "content_missing"
MISSING = "missing"  # used for playset entries absent from the catalog


@dataclass(frozen=True)
class ModInfo:
    mod_id: str
    source: str  # "steam" | "local"
    name: str
    registry_path: str  # relative to the user directory, as written to dlc_load.json
    descriptor_kind: str  # "user" | "ogas_generated" | "pending_generation"
    status: str
    steam_id: str | None = None
    descriptor_path: Path | None = None
    descriptor_sha256: str | None = None
    content_path: Path | None = None
    version: str | None = None
    supported_version: str | None = None
    version_status: str = "unknown"  # "match" | "mismatch" | "unknown"
    dependencies: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    embedded: Descriptor | None = field(default=None, compare=False, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "mod_id": self.mod_id,
            "source": self.source,
            "steam_id": self.steam_id,
            "name": self.name,
            "registry_path": self.registry_path,
            "descriptor_kind": self.descriptor_kind,
            "descriptor_path": str(self.descriptor_path) if self.descriptor_path else None,
            "content_path": str(self.content_path) if self.content_path else None,
            "version": self.version,
            "supported_version": self.supported_version,
            "version_status": self.version_status,
            "dependencies": list(self.dependencies),
            "status": self.status,
            "problems": list(self.problems),
        }


@dataclass(frozen=True)
class ModCatalog:
    user_dir: Path
    game_version: str | None
    mods: dict[str, ModInfo]
    warnings: tuple[str, ...] = ()

    def get(self, mod_id: str) -> ModInfo | None:
        return self.mods.get(mod_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_dir": str(self.user_dir),
            "game_version": self.game_version,
            "mods": [mod.as_dict() for mod in sorted(self.mods.values(), key=lambda m: (m.name.lower(), m.mod_id))],
            "warnings": list(self.warnings),
        }


def steam_mod_id(steam_id: str) -> str:
    return f"steam:{steam_id}"


def local_mod_id(registry_path: str) -> str:
    return f"local:{Path(registry_path).name}"


def _read_descriptor(path: Path) -> Descriptor:
    size = path.stat().st_size
    if size > MAX_DESCRIPTOR_BYTES:
        raise DescriptorError(f"Descriptor is larger than {MAX_DESCRIPTOR_BYTES} bytes")
    return parse_descriptor(path.read_bytes())


def _version_status(supported: str | None, game_version: str | None) -> str:
    matched = version_matches(supported, game_version)
    return "unknown" if matched is None else ("match" if matched else "mismatch")


def _registry_descriptor(path: Path, user_dir: Path, game_version: str | None) -> ModInfo:
    registry = f"mod/{path.name}"
    kind = "ogas_generated" if path.name.lower().startswith(GENERATED_PREFIX) else "user"
    ugc = _UGC_NAME.match(path.name)
    try:
        descriptor = _read_descriptor(path)
    except (OSError, DescriptorError) as error:
        steam_id = ugc.group(1) if ugc else None
        return ModInfo(
            mod_id=steam_mod_id(steam_id) if steam_id else local_mod_id(registry),
            source="steam" if steam_id else "local", steam_id=steam_id, name=path.stem,
            registry_path=registry, descriptor_kind=kind, status=DESCRIPTOR_INVALID,
            descriptor_path=path, problems=(f"descriptor_unreadable: {error}",),
        )
    problems: list[str] = []
    content: Path | None = None
    if not descriptor.path:
        problems.append("descriptor_has_no_path")
    else:
        content = Path(descriptor.path)
        if not content.is_absolute():
            content = user_dir / content
    steam_id = workshop_item_id(descriptor.path) if descriptor.path else None
    if steam_id is None and ugc and not descriptor.path:
        steam_id = ugc.group(1)
    status = DESCRIPTOR_INVALID if problems else OK
    if content is not None and not content.exists():
        status = CONTENT_MISSING
        problems.append("content_path_missing")
    embedded = None
    if content is not None and content.is_dir() and (content / "descriptor.mod").is_file():
        try:
            embedded = _read_descriptor(content / "descriptor.mod")
        except (OSError, DescriptorError):
            embedded = None
    return ModInfo(
        mod_id=steam_mod_id(steam_id) if steam_id else local_mod_id(registry),
        source="steam" if steam_id else "local", steam_id=steam_id,
        name=descriptor.name or path.stem, registry_path=registry, descriptor_kind=kind,
        status=status, descriptor_path=path, descriptor_sha256=descriptor.sha256,
        content_path=content, version=descriptor.version,
        supported_version=descriptor.supported_version,
        version_status=_version_status(descriptor.supported_version, game_version),
        dependencies=descriptor.dependencies, problems=tuple(problems), embedded=embedded,
    )


def _workshop_item(item: Path, game_version: str | None) -> ModInfo:
    steam_id = item.name
    registry = f"mod/{GENERATED_PREFIX}ugc_{steam_id}.mod"
    embedded_path = item / "descriptor.mod"
    try:
        embedded = _read_descriptor(embedded_path)
    except FileNotFoundError:
        return ModInfo(mod_id=steam_mod_id(steam_id), source="steam", steam_id=steam_id,
                       name=f"Workshop {steam_id}", registry_path=registry,
                       descriptor_kind="pending_generation", status=DESCRIPTOR_INVALID,
                       content_path=item, problems=("workshop_item_has_no_descriptor",))
    except (OSError, DescriptorError) as error:
        return ModInfo(mod_id=steam_mod_id(steam_id), source="steam", steam_id=steam_id,
                       name=f"Workshop {steam_id}", registry_path=registry,
                       descriptor_kind="pending_generation", status=DESCRIPTOR_INVALID,
                       content_path=item, problems=(f"workshop_descriptor_unreadable: {error}",))
    return ModInfo(
        mod_id=steam_mod_id(steam_id), source="steam", steam_id=steam_id,
        name=embedded.name or f"Workshop {steam_id}", registry_path=registry,
        descriptor_kind="pending_generation", status=OK, content_path=item,
        version=embedded.version, supported_version=embedded.supported_version,
        version_status=_version_status(embedded.supported_version, game_version),
        dependencies=embedded.dependencies, embedded=embedded,
    )


_KIND_PRIORITY = {"user": 0, "ogas_generated": 1, "pending_generation": 2}


def discover_mods(user_dir: Path, *, steam_libraries: tuple[Path, ...] = (),
                  game_version: str | None = None) -> ModCatalog:
    """Scan ``<user_dir>/mod/*.mod`` and Workshop content; never writes."""

    user_dir = Path(user_dir)
    warnings: list[str] = []
    found: dict[str, list[ModInfo]] = {}
    mod_dir = user_dir / "mod"
    if mod_dir.is_dir():
        for path in sorted(mod_dir.glob("*.mod"), key=lambda p: p.name.lower()):
            if path.is_file():
                info = _registry_descriptor(path, user_dir, game_version)
                found.setdefault(info.mod_id, []).append(info)
    for root in workshop_roots(tuple(steam_libraries)):
        for item in sorted(root.iterdir(), key=lambda p: p.name):
            if item.is_dir() and item.name.isdecimal():
                info = _workshop_item(item, game_version)
                found.setdefault(info.mod_id, []).append(info)
    mods: dict[str, ModInfo] = {}
    for mod_id, candidates in found.items():
        candidates.sort(key=lambda m: (_KIND_PRIORITY[m.descriptor_kind], m.status != OK, m.registry_path.lower()))
        chosen = candidates[0]
        if chosen.status == CONTENT_MISSING:
            # A registry descriptor can outlive its Workshop path; the item may now live in
            # another library.  Never edit the stale file: generate an OGAS descriptor instead.
            relocated = next((c for c in candidates if c.descriptor_kind == "pending_generation" and c.status == OK), None)
            if relocated is not None:
                chosen = replace(relocated, problems=(f"stale_descriptor_ignored: {chosen.registry_path}",))
        duplicates = [c.registry_path for c in candidates[1:] if c.descriptor_kind == "user"]
        if duplicates and chosen.descriptor_kind == "user":
            chosen = replace(chosen, problems=chosen.problems + tuple(f"duplicate_descriptor: {d}" for d in duplicates))
            warnings.append(f"{mod_id} has more than one user descriptor; using {chosen.registry_path}")
        mods[mod_id] = chosen
    return ModCatalog(user_dir=user_dir, game_version=game_version, mods=mods, warnings=tuple(warnings))
