"""Definition identities and provenance; never script evaluation or engine quotes."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path

from iag.stellaris.game_knowledge import normalized_version, parse_clausewitz

DIRECTORIES = {
    "authority": "common/governments/authorities",
    "civic": "common/governments/civics",
    "agenda": "common/council_agendas",
    "tradition_tree": "common/tradition_categories",
    "tradition": "common/traditions",
    "edict": "common/edicts",
    "leader_trait": "common/traits",
}


def _metadata(kind, entries):
    """Only identifiers and literal tree membership, not arbitrary script ASTs."""
    data = dict(entries)
    if kind == "leader_trait":
        classes = data.get("leader_class")
        return {"leader_classes": [v for k, v in classes if k == "__value__"]
                if isinstance(classes, list) else None}
    if kind == "tradition_tree":
        def keys(value):
            return [v for k, v in value if k == "__value__" and isinstance(v, str)] \
                if isinstance(value, list) else None
        return {"adoption_bonus_key": data.get("adoption_bonus")
                if isinstance(data.get("adoption_bonus"), str) else None,
                "finish_bonus_key": data.get("finish_bonus")
                if isinstance(data.get("finish_bonus"), str) else None,
                "tradition_keys": keys(data.get("traditions"))}
    return {}


def indexed_catalog(index):
    """Preferred effective RulesIndex adapter, preserving override provenance."""
    result = []
    for kind, directory in DIRECTORIES.items():
        family = directory.split("/")[1]
        for source, node in index.effective_roots(family):
            if not source.relative_path.startswith(directory + "/") or node.children is None:
                continue
            if not node.key or node.key == "inline_script" or node.key.startswith("@"):
                continue
            def value(child):
                return child.value if child.children is None else [
                    (c.key if c.key is not None else "__value__", value(c))
                    for c in child.children]
            entries = [(c.key, value(c)) for c in node.children]
            if kind == "leader_trait" and not isinstance(dict(entries).get("leader_class"), list):
                continue
            result.append({"kind": kind, "key": node.key, **_metadata(kind, entries),
                "provenance": {"source": "effective_rules_index",
                    "relative_path": source.relative_path, "sha256": source.sha256,
                    "line": source.line, "layer": source.layer_name}})
    return {"status": "effective_index", "definitions": result,
            "current_eligibility": None}


@lru_cache(maxsize=2)
def _installed_catalog(root, revision):
    game_root = Path(root)
    settings = json.loads((game_root / "launcher-settings.json").read_text(encoding="utf-8-sig"))
    if normalized_version(settings.get("rawVersion") or settings.get("version")) != "4.6.2":
        raise ValueError("governance_rules_require_current_4_6_2")
    definitions = {}
    source_hashes = {"launcher-settings.json": hashlib.sha256(
        (game_root / "launcher-settings.json").read_bytes()).hexdigest()}
    unresolved_inline_files = set()
    for kind, directory in DIRECTORIES.items():
        for path in sorted((game_root / directory).rglob("*.txt")):
            data = path.read_bytes()
            relative = path.relative_to(game_root).as_posix()
            source_hashes[relative] = hashlib.sha256(data).hexdigest()
            for key, entries in parse_clausewitz(data.decode("utf-8-sig")):
                if key == "inline_script":
                    unresolved_inline_files.add(relative)
                    continue
                if not isinstance(entries, list) or key.startswith("@"):
                    continue
                if kind == "leader_trait" and not isinstance(dict(entries).get("leader_class"), list):
                    continue
                definitions[kind, key] = {"kind": kind, "key": key,
                    **_metadata(kind, entries), "provenance": {
                        "source": "installed_base_rules", "relative_path": relative,
                        "sha256": hashlib.sha256(data).hexdigest()}}
    return {"status": "installed_base_only", "game_version": "4.6.2",
            "definitions": list(definitions.values()), "current_eligibility": None,
            "source_hashes": source_hashes,
            "unexpanded_inline_files": sorted(unresolved_inline_files),
            "limitations": "Base definitions only; no mod override, inline expansion or eligibility evaluation."}


def installed_catalog(game_root):
    """Read installed base rules without starting the optional build-backed parser.

    Cache identity includes every relevant source's size/mtime, not just its path.
    Returned data is private to this observation.
    """
    from copy import deepcopy
    root = Path(game_root)
    paths = [root / "launcher-settings.json"]
    for directory in DIRECTORIES.values():
        paths.extend(sorted((root / directory).rglob("*.txt")))
    revision = tuple((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in paths)
    return deepcopy(_installed_catalog(str(root), revision))
