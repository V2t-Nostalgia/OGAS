"""The game name catalog for the observed save and its active content."""

from functools import lru_cache
import json
from pathlib import Path, PurePosixPath
import zipfile

from iag.rules.load_order import _discover_launcher_order
from iag.stellaris.mods.descriptor import parse_descriptor
from iag.stellaris.state.saved_names import LOC_LINE


LANGUAGES = {"zh-CN": "simp_chinese", "en": "english"}


def _files(root, language):
    for subdirectory in (language, "replace"):
        directory = root / "localisation" / subdirectory
        for path in sorted(directory.rglob(f"*_l_{language}.yml")):
            if path.is_file() and path.resolve().is_relative_to(root):
                yield path.relative_to(root).as_posix(), path, None


def _archive_files(archive, language):
    with zipfile.ZipFile(archive) as contents:
        for member in sorted(contents.namelist()):
            if (member.startswith((f"localisation/{language}/", "localisation/replace/")) and
                    member.endswith(f"_l_{language}.yml")):
                yield member, archive, member


def _mod_layer(entry, game, user):
    if isinstance(entry, dict):
        entry = entry.get("descriptor") or entry.get("path")
    path = Path(entry).expanduser()
    if not path.is_absolute():
        path = next((base / path for base in (user, game) if base and (base / path).exists()), game / path)
    descriptor_path = path / "descriptor.mod" if path.is_dir() else path
    descriptor = parse_descriptor(descriptor_path.read_bytes()) if descriptor_path.is_file() else None
    if path.is_dir():
        root = path
    elif descriptor and descriptor.path:
        relative = Path(descriptor.path).expanduser()
        root = next((base / relative for base in (path.parent, path.parent.parent)
                     if (base / relative).exists()), path.parent / relative)
    else:
        return None, ()
    return root.resolve(), descriptor.replace_paths if descriptor else ()


def name_sources(game, settings, required_dlcs, playset=None):
    rules = settings.get("rules", {})
    user = settings.get("mod_user_data_dir")
    manifest = settings.get("dlc_load_path") or rules.get("dlc_load_path")
    entries = settings.get("enabled_mods", ())
    if playset:
        user, entries = playset.user_data_dir, playset.entries
        manifest = Path(user) / "dlc_load.json"
    elif not entries and settings.get("read_launcher_order", rules.get("read_launcher_order", "enabled_mods" not in settings)):
        order = _discover_launcher_order(dlc_load_path=manifest, user_data_dir=user)
        if order:
            entries, manifest = order
            user = user or manifest.parent
    if not manifest and user:
        manifest = Path(user) / "dlc_load.json"
    disabled = set()
    if manifest and Path(manifest).is_file():
        disabled = set(json.loads(Path(manifest).read_text("utf-8-sig")).get("disabled_dlcs", ()))
    layers = [(game, ())]
    for path in sorted((game / "dlc").glob("*/*.dlc")):
        descriptor = parse_descriptor(path.read_bytes())
        relative = path.relative_to(game).as_posix()
        if descriptor.name not in required_dlcs or relative in disabled or not descriptor.path:
            continue
        archive = (game / descriptor.path).resolve()
        if archive.is_relative_to(game) and archive.is_file():
            layers.append((archive, descriptor.replace_paths))
    for entry in entries:
        layer, replacements = _mod_layer(entry, game, Path(user) if user else None)
        if layer and layer.exists():
            layers.append((layer, replacements))
    return tuple(layers)


@lru_cache(maxsize=8)
def _catalog(layers, language):
    selected = {}
    for ordinal, (root, replacements) in enumerate(layers):
        for replacement in replacements:
            prefix = replacement.strip("/").replace("\\", "/") + "/"
            selected = {key: value for key, value in selected.items() if not key.startswith(prefix)}
        files = _files(root, language) if root.is_dir() else _archive_files(root, language)
        for relative, path, member in files:
            selected[relative] = (ordinal, path, member)
    names = {}
    # Entries in a later content layer win; a layer's replace folder loads last.
    for relative, (_, path, member) in sorted(selected.items(), key=lambda item: (
        item[1][0], "replace" in PurePosixPath(item[0]).parts, item[0]
    )):
        if member:
            with zipfile.ZipFile(path) as contents:
                text = contents.read(member).decode("utf-8-sig", errors="replace")
        else:
            text = path.read_text("utf-8-sig", errors="replace")
        for line in text.splitlines():
            if match := LOC_LINE.match(line):
                names[match[1]] = match[2].replace(r'\"', '"')
    return names


def game_names(layers, locale):
    english = _catalog(layers, "english")
    language = LANGUAGES.get(locale, "english")
    return english if language == "english" else english | _catalog(layers, language)
