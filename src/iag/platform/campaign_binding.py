"""Which campaign the game is actually playing, verified affirmatively (T-058 / T-070).

OGAS binds a session to one campaign directory (``save games/<campaign>/``) and observes
only that directory.  To decide whether the game is playing the bound campaign:

1. Primary source: direct read-only query to the OGAS native runtime
   (``inspect_campaign_identity``, schema ``ogas.campaign_identity.v1``).
   - ``in_campaign`` matching the bound directory (and matching ``galaxy_uuid`` when both
     the observed save and the runtime supply one) -> ``bound`` (``source="runtime"``).
   - ``in_campaign`` in another directory, or same directory with a different
     ``galaxy_uuid`` -> ``campaign_mismatch`` (``source="runtime"``), immediately.
   - ``not_in_campaign`` (e.g. main menu, initializing) -> ``unverified``
     (``source="runtime"``, ``reason="game_not_in_campaign"``); never falls back to an
     older save.
2. Fallback source: only when the runtime is unavailable or explicitly returns
   ``state="unknown"``, fall back to the T-058 save-based judgement across all campaign
   directories under the save root for saves written since the loader started
   (``source="save"`` when a readable save exists, else ``source="none"`` / ``unverified``).

Affirmative write gate: ONLY ``state == "bound"`` allows game writes; both
``campaign_mismatch`` and ``unverified`` return a non-empty ``denial_reason``.
"""

from __future__ import annotations

import os
import re
import threading
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from .bridge import read_save_meta

BOUND = "bound"
MISMATCH = "campaign_mismatch"
UNVERIFIED = "unverified"

SOURCE_RUNTIME = "runtime"
SOURCE_SAVE = "save"
SOURCE_NONE = "none"

RUNTIME_SCHEMA = "ogas.campaign_identity.v1"

_GALAXY_BLOCK_RE = re.compile(r"^galaxy=\s*\{(.*?)\n\}", re.S | re.M)
_GALAXY_NAME_RE = re.compile(r'(?:^|\n)\s*name="([^"\r\n]+)"')
_UUID_CACHE_LOCK = threading.Lock()
_UUID_CACHE: dict[tuple[str, int, int], str | None] = {}
_UUID_CACHE_LIMIT = 128


def bound_campaign_dir(settings: dict) -> Path | None:
    if settings.get("save_directory"):
        return Path(settings["save_directory"]).expanduser()
    if settings.get("save_path"):
        return Path(settings["save_path"]).expanduser().parent
    return None


def saves_written_since(root: Path, since: float) -> list[Path]:
    """``root/*.sav`` and ``root/*/*.sav`` modified at or after ``since``, oldest first."""
    found = []
    for path in [*root.glob("*.sav"), *root.glob("*/*.sav")]:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime >= since:
            found.append((mtime, path))
    return [path for _, path in sorted(found)]


def _key(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


def inside(path: Path, directory: Path) -> bool:
    return _key(path).startswith(_key(directory).rstrip("/" + os.sep) + os.sep)


def snapshot_galaxy_uuid(snapshot):
    from iag.stellaris.execution.live_world_reader import LiveWorldSnapshot
    return snapshot.galaxy_uuid if isinstance(snapshot, LiveWorldSnapshot) else read_save_galaxy_uuid(snapshot.path)


def read_save_galaxy_uuid(path: Path | None) -> str | None:
    """Read ``galaxy.name`` (the campaign's galaxy UUID) from a ``.sav`` zip's ``gamestate``."""
    if path is None:
        return None
    try:
        st = path.stat()
    except OSError:
        return None
    cache_key = (str(path), st.st_size, st.st_mtime_ns)
    with _UUID_CACHE_LOCK:
        if cache_key in _UUID_CACHE:
            return _UUID_CACHE[cache_key]
    uuid_val: str | None = None
    try:
        with zipfile.ZipFile(path, "r") as archive:
            if "gamestate" in archive.namelist():
                gamestate = archive.read("gamestate").decode("utf-8", errors="replace")
                start = 0 if gamestate.startswith("galaxy=") else gamestate.find("\ngalaxy=") + 1
                block = _GALAXY_BLOCK_RE.match(gamestate, start)
                if block:
                    match = _GALAXY_NAME_RE.search(block.group(1))
                    if match:
                        candidate = match.group(1).strip()
                        if candidate:
                            uuid_val = candidate
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
    with _UUID_CACHE_LOCK:
        if len(_UUID_CACHE) >= _UUID_CACHE_LIMIT:
            _UUID_CACHE.clear()
        _UUID_CACHE[cache_key] = uuid_val
    return uuid_val


def _is_safe_dir_name(name: str) -> bool:
    if not name or name in {".", ".."}:
        return False
    return "/" not in name and "\\" not in name and ".." not in name


def _runtime_dir_matches(bound_dir: Path, runtime_dir: str) -> bool:
    if not _is_safe_dir_name(runtime_dir):
        return False
    if os.path.normcase(bound_dir.name) == os.path.normcase(runtime_dir):
        return True
    # A session bound to the whole save root ("save games") contains every campaign subfolder.
    return bound_dir.name.lower() == "save games"


def describe(path: Path) -> dict:
    meta = read_save_meta(path)
    return {
        "campaign": path.parent.name,
        "campaign_dir": str(path.parent),
        "save_name": path.name,
        "save_path": str(path),
        "empire_name": meta.get("empire_name"),
        "game_date": meta.get("game_date"),
        "written_at": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds"),
        "galaxy_uuid": read_save_galaxy_uuid(path),
    }


def _describe_runtime(bound_dir: Path, runtime_identity: dict, runtime_dir: str, runtime_uuid: str | None) -> dict:
    actual_dir = (
        str(bound_dir / runtime_dir)
        if bound_dir.name.lower() == "save games"
        else str(bound_dir.parent / runtime_dir)
    )
    campaign_name = str(runtime_identity.get("campaign_name") or "").strip() or None
    player_name = str(runtime_identity.get("player_country_name") or "").strip() or None
    return {
        "campaign": runtime_dir,
        "campaign_dir": actual_dir,
        "save_name": None,
        "save_path": None,
        "empire_name": player_name or campaign_name,
        "campaign_name": campaign_name,
        "game_date": str(runtime_identity.get("date") or "").strip() or None,
        "written_at": None,
        "galaxy_uuid": runtime_uuid,
        "save_dir_source": str(runtime_identity.get("save_dir_source") or "none"),
        "loaded_save_dir": str(runtime_identity.get("loaded_save_dir") or "").strip() or None,
        "derived_save_dir": str(runtime_identity.get("derived_save_dir") or "").strip() or None,
        "ironman": runtime_identity.get("ironman"),
        "player_country_id": runtime_identity.get("player_country_id"),
        "player_country_name": player_name,
    }


def binding_state(
    bound_dir: Path | None,
    saves: list[Path],
    *,
    game_started: bool,
    runtime_identity: dict | None = None,
    observed_galaxy_uuid: str | None = None,
) -> dict:
    """Compute the session's campaign-binding verdict.

    ``saves``: saves written since the game process started, oldest first.
    ``runtime_identity``: validated payload from ``inspect_campaign_identity`` (or ``None``).
    ``observed_galaxy_uuid``: ``galaxy.name`` from OGAS's currently observed save (or ``None``).
    """
    obs_uuid = str(observed_galaxy_uuid).strip() if isinstance(observed_galaxy_uuid, str) and observed_galaxy_uuid.strip() else None
    bound = (
        {"campaign": bound_dir.name, "campaign_dir": str(bound_dir), "galaxy_uuid": obs_uuid}
        if bound_dir
        else None
    )
    if not game_started or bound_dir is None:
        return {
            "state": UNVERIFIED,
            "source": SOURCE_NONE,
            "reason": "no_game_launched_by_ogas" if not game_started else "no_bound_campaign",
            "bound": bound,
            "actual": None,
        }

    # 1. Direct runtime evidence takes precedence whenever it gives a definite answer.
    if isinstance(runtime_identity, dict) and runtime_identity.get("schema") == RUNTIME_SCHEMA:
        rt_state = runtime_identity.get("state")
        if rt_state == "not_in_campaign":
            # Main menu / initializing: never fall back to an older save.
            return {
                "state": UNVERIFIED,
                "source": SOURCE_RUNTIME,
                "reason": "game_not_in_campaign",
                "runtime_reason": str(runtime_identity.get("reason") or "not_in_campaign"),
                "bound": bound,
                "actual": None,
            }
        if rt_state == "in_campaign":
            runtime_dir = str(runtime_identity.get("save_dir") or "").strip()
            if _is_safe_dir_name(runtime_dir):
                runtime_uuid = str(runtime_identity.get("galaxy_uuid") or "").strip() or None
                actual = _describe_runtime(bound_dir, runtime_identity, runtime_dir, runtime_uuid)
                if not _runtime_dir_matches(bound_dir, runtime_dir):
                    return {
                        "state": MISMATCH,
                        "source": SOURCE_RUNTIME,
                        "reason": "campaign_dir_mismatch",
                        "bound": bound,
                        "actual": actual,
                    }
                if obs_uuid and runtime_uuid and runtime_uuid != obs_uuid:
                    return {
                        "state": MISMATCH,
                        "source": SOURCE_RUNTIME,
                        "reason": "galaxy_uuid_mismatch",
                        "bound": bound,
                        "actual": actual,
                    }
                return {
                    "state": BOUND,
                    "source": SOURCE_RUNTIME,
                    "reason": None,
                    "bound": bound,
                    "actual": actual,
                }
        # rt_state == "unknown" (or malformed/empty save_dir): fall through to save fallback.

    # 2. Save-based fallback (T-058) when runtime is unavailable or returned "unknown".
    for latest in reversed(saves):
        try:
            actual = describe(latest)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            continue  # still being written; the next tick reads it
        if not inside(latest, bound_dir):
            return {
                "state": MISMATCH,
                "source": SOURCE_SAVE,
                "reason": "campaign_dir_mismatch",
                "bound": bound,
                "actual": actual,
            }
        save_uuid = actual.get("galaxy_uuid")
        if obs_uuid and save_uuid and save_uuid != obs_uuid:
            return {
                "state": MISMATCH,
                "source": SOURCE_SAVE,
                "reason": "galaxy_uuid_mismatch",
                "bound": bound,
                "actual": actual,
            }
        return {
            "state": BOUND,
            "source": SOURCE_SAVE,
            "reason": None,
            "bound": bound,
            "actual": actual,
        }

    return {
        "state": UNVERIFIED,
        "source": SOURCE_NONE,
        "reason": "no_save_since_launch",
        "bound": bound,
        "actual": None,
    }


def denial_reason(binding: dict) -> str | None:
    """Affirmative write gate: return ``None`` ONLY when ``state == 'bound'``."""
    state = binding.get("state")
    if state == BOUND:
        return None
    actual = binding.get("actual") or {}
    bound = binding.get("bound") or {}
    bound_campaign = bound.get("campaign") or "?"
    if state == MISMATCH:
        if binding.get("reason") == "galaxy_uuid_mismatch":
            return (
                f"campaign_mismatch: galaxy_uuid_mismatch — the game is in campaign "
                f"{actual.get('campaign') or '?'} ({actual.get('empire_name') or '?'}, "
                f"{actual.get('game_date') or '?'}, galaxy {actual.get('galaxy_uuid') or '?'}); "
                f"this session is bound to campaign {bound_campaign} "
                f"(galaxy {bound.get('galaxy_uuid') or '?'})"
            )
        if binding.get("source") == SOURCE_RUNTIME or not actual.get("save_name"):
            return (
                f"campaign_mismatch: the game is currently in campaign "
                f"{actual.get('campaign') or '?'} ({actual.get('empire_name') or '?'}, "
                f"{actual.get('game_date') or '?'}); "
                f"this session is bound to campaign {bound_campaign}"
            )
        return (
            f"campaign_mismatch: the game last saved campaign {actual['campaign']} "
            f"({actual['empire_name'] or '?'}, {actual['game_date'] or '?'}, {actual['save_name']}); "
            f"this session is bound to campaign {bound_campaign}"
        )
    reason = binding.get("reason") or "campaign_not_confirmed"
    if reason == "game_not_in_campaign":
        return (
            f"campaign_unverified: game_not_in_campaign — the game is not currently in a campaign "
            f"(this session is bound to campaign {bound_campaign})"
        )
    if reason == "no_save_since_launch":
        return (
            f"campaign_unverified: no_save_since_launch — cannot confirm the game is playing "
            f"campaign {bound_campaign} (runtime unavailable and no save written since launch)"
        )
    if reason == "no_game_launched_by_ogas":
        return "campaign_unverified: no_game_launched_by_ogas — no OGAS-launched game session to verify"
    if reason == "no_bound_campaign":
        return "campaign_unverified: no_bound_campaign — this session has no bound campaign directory"
    return f"campaign_unverified: {reason}"
