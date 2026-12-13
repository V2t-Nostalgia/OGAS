"""OGAS-owned Stellaris mod playsets: discovery, Launcher import, materialization."""

from .catalog import ModCatalog, ModInfo, discover_mods, local_mod_id, steam_mod_id
from .consistency import compare_loaded_mods, meta_mods
from .descriptor import Descriptor, DescriptorError, parse_descriptor, version_matches
from .launcher import LauncherImportError, LauncherSnapshot, read_launcher_playsets
from .materialize import MaterializationError, Materializer, resolve_entries
from .service import PlaysetService
from .steam import parse_vdf, steam_libraries
from .store import PlaysetConflict, PlaysetError, PlaysetNotFound, PlaysetStore, apply_operations

__all__ = [
    "Descriptor", "DescriptorError", "LauncherImportError", "LauncherSnapshot", "MaterializationError",
    "Materializer", "ModCatalog", "ModInfo", "PlaysetConflict", "PlaysetError", "PlaysetNotFound",
    "PlaysetService", "PlaysetStore", "apply_operations", "compare_loaded_mods", "discover_mods",
    "local_mod_id", "meta_mods", "parse_descriptor", "parse_vdf", "read_launcher_playsets",
    "resolve_entries", "steam_libraries", "steam_mod_id", "version_matches",
]
