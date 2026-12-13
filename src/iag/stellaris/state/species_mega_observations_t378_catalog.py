"""Source-backed species/mega definitions, never evaluated engine menus."""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from iag.stellaris.game_knowledge import normalized_version, parse_clausewitz

DIRECTORIES = {
    "species_trait": "common/traits",
    "species_class": "common/species_classes",
    "species_archetype": "common/species_archetypes",
    "megastructure": "common/megastructures",
    "megastructure_module": "common/megastructure_modules",
    "megastructure_overclock": "common/megastructure_overclock_types",
}
RIGHT_FAMILIES = {
    "living_standard": "living_standards", "citizenship": "citizenship_types",
    "military_service": "military_service_types", "slavery": "slavery_types",
    "purge": "purge_types", "population_control": "population_controls",
    "colonization_control": "colonization_controls", "migration_control": "migration_controls",
    "subspecies_integration": "subspecies_integration_types",
}
DIRECTORIES.update({"right_" + key: "common/species_rights/" + value
                    for key, value in RIGHT_FAMILIES.items()})


def scalar(entries, key):
    values = [v for k, v in entries if k == key]
    return values[0] if len(values) == 1 and isinstance(values[0], str) else None


def members(entries, key):
    """Literal identity links only; no predicate/script expansion."""
    return [v for k, values in entries if k == key and isinstance(values, list)
            for name, v in values if name == "__value__" and isinstance(v, str)]


def definition(kind, key, entries, provenance):
    if not key or key.startswith("@") or key == "inline_script":
        return None
    if kind == "species_trait":
        # Keep species-specific definitions, not leader-only traits.
        if not members(entries, "allowed_archetypes"):
            return None
        details = {"allowed_archetype_keys": members(entries, "allowed_archetypes"),
                   "rule_trait_point_cost_expression": scalar(entries, "cost"),
                   "opposite_trait_keys": members(entries, "opposites")}
    elif kind == "species_class":
        details = {"archetype_key": scalar(entries, "archetype")}
    elif kind == "species_archetype":
        details = {"rule_base_trait_points_expression": scalar(entries, "species_trait_points"),
                   "rule_base_max_traits_expression": scalar(entries, "species_max_traits"),
                   "inherit_trait_points_from_key": scalar(entries, "inherit_trait_points_from")}
    elif kind == "megastructure":
        details = {"upgrade_from_keys": members(entries, "upgrade_from")}
    else:
        details = {}
    return {"kind": kind, "key": key, "details": details, "provenance": provenance}


def indexed_catalog(index):
    """Use the parent's existing effective RulesIndex without starting a parser."""
    rows = []
    for kind, directory in DIRECTORIES.items():
        for source, node in index.effective_roots(directory.split("/")[1]):
            if not source.relative_path.startswith(directory + "/") or node.children is None:
                continue
            def value(child):
                return child.value if child.children is None else [
                    (c.key if c.key is not None else "__value__", value(c))
                    for c in child.children]
            entries = [(c.key, value(c)) for c in node.children]
            row = definition(kind, node.key, entries, {
                "source": "effective_rules_index", "relative_path": source.relative_path,
                "sha256": source.sha256, "line": source.line, "layer": source.layer_name})
            if row is not None:
                rows.append(row)
    return {"status": "effective_index", "definitions": rows,
            "current_menu": None, "limitations": "Script conditions and current engine values are not evaluated."}


@lru_cache(maxsize=2)
def _installed(root, revision):
    root = Path(root)
    launcher = (root / "launcher-settings.json").read_bytes()
    settings = json.loads(launcher.decode("utf-8-sig"))
    if normalized_version(settings.get("rawVersion") or settings.get("version")) != "4.6.2":
        raise ValueError("species_mega_rules_require_current_4_6_2")
    hashes = {"launcher-settings.json": hashlib.sha256(launcher).hexdigest()}
    rows, inline_files = {}, set()
    for kind, directory in DIRECTORIES.items():
        for path in sorted((root / directory).rglob("*.txt")):
            data = path.read_bytes()
            relative = path.relative_to(root).as_posix()
            hashes[relative] = hashlib.sha256(data).hexdigest()
            for key, entries in parse_clausewitz(data.decode("utf-8-sig")):
                if key == "inline_script":
                    inline_files.add(relative)
                if not isinstance(entries, list):
                    continue
                row = definition(kind, key, entries, {
                    "source": "installed_base_rules", "relative_path": relative,
                    "sha256": hashes[relative]})
                if row is not None:
                    rows[kind, key] = row
    return {"status": "installed_base_only", "game_version": "4.6.2",
            "definitions": list(rows.values()), "source_hashes": hashes,
            "unexpanded_inline_files": sorted(inline_files), "current_menu": None,
            "limitations": "Base definitions only; no mod overrides, inline expansion, current legality, price or ETA."}


def installed_catalog(game_root):
    root = Path(game_root)
    paths = [root / "launcher-settings.json"]
    for directory in DIRECTORIES.values():
        paths.extend(sorted((root / directory).rglob("*.txt")))
    revision = tuple((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in paths)
    return deepcopy(_installed(str(root), revision))
