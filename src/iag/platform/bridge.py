"""Player-viewpoint projections for the desktop bridge.

The bridge renders one empire: the human player's own, as confirmed against the
loaded save. Everything here is derived from the platform's existing
observation, Harness, ledger and diplomacy state; nothing is synthesized. Other
managed empires contribute configuration health only, never private state.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from iag.platform.ui_messages import (
    attention_messages,
    error_message,
    event_messages,
    identity_messages,
    is_decision_window_hold,
    message,
    setup_message,
    startup_messages,
    tagged,
)
from iag import __version__
from iag.platform.bridge_player_events import player_event_cards
from iag.platform.native_refusal import present_native_refusal, raw_native_refusal
from iag.platform.strategic_chart import charted_geometry
from iag.stellaris.game_knowledge import normalized_version
from iag.stellaris.state.fleet_profiles import float_scalar, optional_section

PLATFORM_VERSION = __version__

META_FIELD = re.compile(r'(?m)^(name|date|version|ironman|multiplayer)\s*=\s*"?([^"\n]*)"?\s*$')
ROLE_LABELS = {
    "supreme_leader": "Supreme Leader",
    "economy": "Economy & Domestic Affairs",
    "diplomacy": "Diplomacy",
    "military": "Military",
}
HARNESS_ROLE = {"supreme_leader": "supreme"}
PRIVATE_ROUTES = frozenset({"chat", "plans", "state"})
EXECUTION_PHASES = {
    "dispatching": ("submitted", None),
    "provisional_pending_save": ("accepted", None),
    "execution_observed": ("accepted", None),
    "pending_save": ("accepted", None),
    "confirmed_by_packet": ("verified", "packet"),
    "confirmed_by_live_read": ("verified", "live_read"),
    "confirmed_by_save": ("verified", "save"),
    "effect_refuted_by_save": ("failed", "save"),
    "rejected_before_post": ("rejected", None),
    "discarded_after_revalidation": ("cancelled", None),
    "confirmed_domain_state": ("verified", "domain_state"),
    "uncertain": ("uncertain", None),
    "rejected": ("rejected", None),
    "failed": ("failed", None),
    "cancelled": ("cancelled", None),
}


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def default_save_roots() -> list[Path]:
    home = Path.home()
    roots = []
    for documents in (home / "Documents", home / "OneDrive" / "Documents", home / "My Documents"):
        roots.append(documents / "Paradox Interactive" / "Stellaris" / "save games")
    if sys.platform.startswith("linux"):
        roots.append(home / ".local" / "share" / "Paradox Interactive" / "Stellaris" / "save games")
    for value in os.environ.get("OGAS_SAVE_ROOTS", "").split(os.pathsep):
        if value.strip():
            roots.append(Path(value.strip()).expanduser())
    return roots


_META_CACHE: dict[tuple[str, int, int], dict] = {}


def read_save_meta(path: Path) -> dict:
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _META_CACHE:
        with zipfile.ZipFile(path) as archive:
            text = archive.read("meta").decode("utf-8-sig", errors="replace")
            if "gamestate" not in archive.namelist():
                raise ValueError("Save has no gamestate.")
        fields = dict(META_FIELD.findall(text))
        _META_CACHE[key] = {
            "empire_name": fields.get("name") or None,
            "game_date": fields.get("date") or None,
            "version": fields.get("version") or None,
            "ironman": fields.get("ironman") == "yes",
            "multiplayer": fields.get("multiplayer") == "yes",
            "synthetic_fixture": "ogas_fixture=" in text,
        }
    return dict(_META_CACHE[key])


def snapshot_meta(snapshot) -> dict:
    """Header facts of an observation: from memory for a running game, from the file for a save."""
    from iag.stellaris.execution.live_world_reader import LiveWorldSnapshot
    if isinstance(snapshot, LiveWorldSnapshot):
        return {"empire_name": None, "game_date": snapshot.game_date, "version": snapshot.game_version,
                "ironman": snapshot.ironman, "multiplayer": False, "synthetic_fixture": False}
    return read_save_meta(snapshot.path)


def _save_location(path: Path) -> Path:
    # Path equality also normalizes case on Windows. Keep the original spelling for display.
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return Path(os.path.abspath(path))


def scan_saves(extra: list[str | Path] = (), limit: int = 300) -> dict:
    requested = {}
    for root in [*default_save_roots(), *(Path(p).expanduser() for p in extra if p)]:
        requested.setdefault(_save_location(root), root)
    roots = [root for key, root in requested.items() if not any(p in requested for p in key.parents)]
    # A selected campaign may already be a child of a default root. Preserve each
    # explicit choice's one-level coverage but enumerate each directory's files once.
    folders = {}
    for key, root in requested.items():
        if root.is_dir():
            folders.setdefault(key, root)
            for child in root.glob("*/"):
                folders.setdefault(_save_location(child), child)
    saves = []
    seen = set()
    for folder in folders.values():
        for path in folder.glob("*.sav"):
            key = _save_location(path)
            if key in seen:
                continue
            seen.add(key)
            try:
                meta = read_save_meta(path)
                stat = path.stat()
            except (OSError, ValueError, zipfile.BadZipFile, KeyError):
                continue
            saves.append(
                {
                    "path": str(path),
                    "file": path.name,
                    "campaign": path.parent.name,
                    "campaign_dir": str(path.parent),
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
                    "size": stat.st_size,
                    **meta,
                }
            )
    saves.sort(key=lambda item: item["modified_at"], reverse=True)
    return {
        "roots": [{"path": str(root), "exists": root.is_dir()} for root in roots],
        "saves": saves[:limit],
    }


def campaign_session_id(campaign_dir: Path) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", campaign_dir.name).strip("_")[:80] or "campaign"
    digest = hashlib.sha256(str(campaign_dir.resolve()).encode()).hexdigest()[:8]
    return f"stellaris:{slug}:{digest}"


class BridgeService:
    """Application-boundary projections over one PlatformService."""

    def __init__(self, service):
        self.service = service
        self._lock = threading.RLock()
        self._galaxy_cache: tuple[tuple, dict] | None = None
        self._overview_cache: tuple[tuple, dict] | None = None
        self._watch: dict[str, Any] = {}
        self.observed_at: str | None = None
        self.checked_at: str | None = None

    # ------------------------------------------------------------------ identity
    def identity_record(self) -> dict | None:
        return self.service.store.get("identity", self.service.session_id)

    def player_country_id(self) -> int | None:
        record = self.identity_record()
        return int(record["country_id"]) if record else None

    def is_player(self, country_id: int) -> bool:
        player = self.player_country_id()
        return player is not None and int(country_id) == player

    def inspect(self, payload: dict, *, job=None) -> dict:
        path = Path(str(payload.get("save_path") or "")).expanduser()
        if not path.is_file() or path.suffix.lower() != ".sav":
            raise ValueError("Choose an existing Stellaris .sav file.")
        meta = read_save_meta(path)
        follow_latest = payload.get("follow_latest", True)
        if not isinstance(follow_latest, bool):
            raise ValueError("follow_latest must be a boolean.")
        campaign = path.parent
        session_id = campaign_session_id(campaign)
        self.service.save_settings(
            {
                "session_id": session_id,
                "name": meta.get("empire_name") or campaign.name,
                "save_path": "" if follow_latest else str(path),
                "save_directory": str(campaign),
            },
            switch_job=job,
        )
        # Follow-latest binds to the newest save in the campaign; the chosen file
        # is still what the player inspected when it is the newest one.
        self.service.observations.update(self.service.settings(), session_id)
        self.service.sync_agent_history()
        self.service.gate.invalidate("save_timeline_reloaded")
        self._mark_observed(changed=True)
        countries = self.service.observations.countries()
        candidates = [c for c in countries if c["normal"] and c["human_player"]]
        return {
            "session_id": session_id,
            "game_date": self.service.observations.game_date,
            "save": {"path": str(path), "campaign_dir": str(campaign), "follow_latest": follow_latest, **meta},
            "observed_save": str(self.service.observations.original) if self.service.observations.original else None,
            "countries": countries,
            "player_candidates": candidates,
        }

    def confirm(self, payload: dict) -> dict:
        service = self.service
        if service.observations.snapshot is None:
            raise ValueError("Inspect a save before confirming the player's empire.")
        country_id = int(payload["country_id"])
        country = next((c for c in service.observations.countries() if c["country_id"] == country_id), None)
        if country is None or not country["normal"] or not country["human_player"]:
            raise ValueError("Confirm the save's human-player empire; other countries are not your viewpoint.")
        settings = service.settings()
        record = {
            "session_id": service.session_id,
            "country_id": country_id,
            "name": country["name"],
            "name_key": country["name_key"],
            "name_resolution": country["name_resolution"],
            "save_path": settings.get("save_path") or str(service.observations.original or ""),
            "campaign_dir": settings.get("save_directory") or "",
            "follow_latest": not settings.get("save_path"),
            "confirmed_at": now_iso(),
            "confirmed_snapshot_id": service.observations.snapshot.identity.sha256,
        }
        selection = service.store.get("selection", service.session_id, {}) or {}
        governed = bool(selection.get("manage_player") and selection.get("player_country_id") == country_id)
        current = service.store.get("empires/" + service.session_id, str(country_id), {})
        with service._lock:
            service.store.put("identity", service.session_id, record)
            service.store.put(
                "empires/" + service.session_id,
                str(country_id),
                {**current, "country_id": country_id, "name": country["name"], "enabled": governed},
            )
            if service._diplomacy:
                # Identities changed: rebuild the diplomacy session on next use.
                service.async_runtime.run(service._diplomacy.close())
                service._diplomacy = None
        service.store.event(service.session_id, country_id, "identity_confirmed", {"name": country["name"]})
        return {"identity": self.identity()}

    def clear(self) -> dict:
        self.service.store.put("identity", self.service.session_id, None)
        return {"identity": None}

    def identity(self) -> dict | None:
        record = self.identity_record()
        if not record:
            return None
        service = self.service
        verified, reason = True, "identity matches the current observation"
        if record.get("session_id") != service.session_id:
            verified, reason = False, "the bound game session changed"
        elif service.observations.snapshot is None:
            verified, reason = False, "no current observation of the save"
        else:
            country = next(
                (c for c in service.observations.countries() if c["country_id"] == record["country_id"]),
                None,
            )
            if country is None:
                verified, reason = False, "the empire is absent from the current save"
            elif not country["human_player"]:
                verified, reason = False, "the empire is no longer the save's human player"
            else:
                record = {**record, **{key: country[key] for key in ("name", "name_key", "name_resolution", "saved_name")}}
        return identity_messages({**record, "verified": verified, "reason": reason})

    def require_player(self) -> int:
        identity = self.identity()
        if identity is None:
            raise PermissionError("Confirm your empire before opening the bridge.")
        return int(identity["country_id"])

    def guard_private(self, country_id: int) -> None:
        player = self.player_country_id()
        if player is not None and int(country_id) != player:
            raise PermissionError(
                "Private empire state is only available for your own empire; "
                "other managed empires expose configuration and health only."
            )

    # --------------------------------------------------------------- observation
    def _mark_observed(self, *, changed: bool) -> None:
        stamp = now_iso()
        self.checked_at = stamp
        if changed or self.observed_at is None:
            self.observed_at = stamp

    def observation(self) -> dict:
        service = self.service
        obs = service.observations
        return {
            "game_date": obs.game_date,
            "live": service.live_clock(),
            "revision": obs.revision,
            "timeline": obs.timeline,
            "snapshot_id": obs.snapshot.identity.sha256 if obs.snapshot else None,
            "source": str(obs.original) if obs.original else None,
            "save_name": obs.original.name if obs.original else None,
            "observed_at": self.observed_at,
            "checked_at": self.checked_at,
            "error": service.errors.get("observation"),
        }

    # ------------------------------------------------------------------ overview
    def diagnostics(self) -> dict:
        """Read the player's latest timing samples only when requested by the developer panel."""
        service = self.service
        player = self.require_player()
        branch = (service.session_id, service.observations.timeline)
        data = {}
        poll = getattr(service, "last_poll", None)
        if poll and poll[:2] == branch:
            sample = poll[2]
            rows = [row for row in sample["observations"] if row["country"] == player]
            if rows:
                data["observation_timing"] = {"poll_ms": sample["elapsed_ms"], "observations": rows}
        coverage = getattr(service, "last_notification_coverage", None)
        if coverage and coverage[:3] == (*branch, player):
            data["notification_coverage"] = coverage[3]

        def timing(row):
            result = {key: row[key] for key in ("name", "at", "elapsed_ms", "thread_cpu_ms") if key in row}
            result["phases"] = row.get("phases", {})
            if row.get("callbacks"):
                result["callbacks"] = [timing(child) for child in row["callbacks"]]
            return result

        for role in ROLE_LABELS:
            key = service.agents.key(player, role)
            latest = service.agents.events.history(key, ("tool.timing",), limit=1)
            if latest:
                data.setdefault("tool_timing", {})[role] = timing(latest[0])
        return data

    def overview(self, locale: str | None = None) -> dict:
        service = self.service
        player = self.require_player()
        identity = self.identity()
        key = (service.session_id, service.observations.revision, service.observations.timeline,
               service.observations.name_revision, player)
        with self._lock:
            cached = self._overview_cache
        if cached and cached[0] == key:
            observed = cached[1]
        else:
            observed = self._observed_sections(player)
            with self._lock:
                self._overview_cache = (key, observed)
        config = (service.execution_config(player) if service._desktop_native
                  else service.store.get("config/" + service.session_id, str(player), {}) or {})
        selection = service.store.get("selection", service.session_id, {}) or {}
        governed = service.empire_enabled(player)
        result = {
            "schema": "ogas.bridge.overview.v1",
            "identity": identity,
            "observation": self.observation(),
            **{key: value for key, value in observed.items() if key != "_player_event_state"},
            "player_events": self._player_events(observed.get("_player_event_state"), locale),
            "departments": self._departments(player, config, governed),
            "governance": {
                "delegated": bool(selection.get("manage_player") and selection.get("player_country_id") == player),
                "governed": governed,
                "autonomy_enabled": bool(service.settings().get("autonomy_enabled", False)),
                "execution_authorized": bool(config.get("execution_authorized", False)),
                "allowed_actions": list(config.get("allowed_actions", [])),
            },
            "diplomacy": self._diplomacy_availability(),
        }
        result["attention"] = [attention_messages(item) for item in self._attention(player, result)]
        return result

    def _player_events(self, event_state, locale):
        service = self.service
        with service._lock:
            rules = service._rules
        game_version, saved = event_state if event_state is not None else (None, None)
        matching = (saved is not None and rules is not None and rules.package.status == "ready"
                    and normalized_version(game_version) == normalized_version(rules.package.game_version))
        from .player_event_windows import observe_live_events

        language = locale or service.settings().get("player_language")
        player = self.player_country_id()
        live = observe_live_events(service, player, language) if player is not None else None
        return player_event_cards(saved, rules.event_choices if matching else None, language, live=live)

    @staticmethod
    def _fleet_rows(military_raw, display_name):
        systems = military_raw.get("systems") or []
        by_id = {s["system_id"]: s for s in systems}
        fleets = []
        for fleet in military_raw.get("fleets") or []:
            movement = fleet.get("movement") or {}
            system_id = movement.get("current_system_id")
            route = movement.get("route_system_ids", [])
            fleets.append(
                {
                    "fleet_id": fleet.get("fleet_id"),
                    "name": fleet.get("display_name"),
                    "saved_name": fleet.get("saved_name"),
                    "kind": "military" if fleet.get("ship_class") == "shipclass_military" else "civilian",
                    "ship_class": fleet.get("ship_class"),
                    "ship_class_name": display_name(fleet.get("ship_class")),
                    "system_id": system_id,
                    "system_name": (by_id.get(system_id) or {}).get("display_name"),
                    "target_system_id": movement.get("target_system_id"),
                    "route_legs": [[a, b] for a, b in zip(route, route[1:])
                                   if b in (by_id.get(a) or {}).get("hyperlane_neighbors", [])],
                    "movement": movement.get("state"),
                    "power": fleet.get("military_power"),
                    "ships": fleet.get("ship_count"),
                    "state": fleet.get("operational_state"),
                    "in_combat": bool(fleet.get("in_combat_with")),
                    "needs_repair": bool(fleet.get("needs_repair")),
                }
            )
        return fleets

    def _observed_sections(self, player: int) -> dict:
        service = self.service
        try:
            view = service.observations.visible(player, None)
        except (RuntimeError, ValueError) as error:
            unavailable = {"available": False, "error": str(error)}
            return {
                "posture": "unknown", "wars": [], "economy": dict(unavailable),
                "research": dict(unavailable), "military": dict(unavailable),
                "territory": dict(unavailable), "game_diplomacy": dict(unavailable),
            }
        domains, errors = view["domains"], view.get("errors", {})
        display_name = service.observations.name_resolver()
        names = {c["country_id"]: {k: c[k] for k in ("name", "name_key", "name_resolution")}
                 for c in service.observations.countries()}
        economy_raw = domains.get("economy") or {}
        military_raw = domains.get("military") or {}
        research_raw = domains.get("research") or {}
        systems = military_raw.get("systems") or []
        # Economy planet_count counts extracted economic profiles (requiring
        # colony/queue records), not all owned colonies. Both overview sections
        # use the same player-scoped ownership projection, even without details.
        colony_count = (
            len({planet_id for system in systems for planet_id in system["owned_planet_ids"]})
            if "military" not in errors
            and isinstance(military_raw.get("systems"), list)
            and all(isinstance(system.get("owned_planet_ids"), list) for system in systems)
            else None
        )
        country = economy_raw.get("country") or {}
        stockpile = country.get("stockpile") or {}
        balance = country.get("monthly_balance") or {}
        keys = list(dict.fromkeys([*stockpile, *[k for k in balance if k != "research_total"]]))
        economy = {
            "available": "economy" in domains and "economy" not in errors,
            "error": errors.get("economy"),
            "resources": [
                {"key": key, "stockpile": stockpile.get(key), "net_monthly": balance.get(key)}
                for key in keys
            ],
            "research_total_monthly": balance.get("research_total"),
            "colonies": colony_count,
            "pops": country.get("num_sapient_pops_raw"),
            "population_source": country.get("population_source", "unknown"),
            "power": country.get("power") or {},
        }
        fields = (research_raw.get("fields") or {})
        research = {
            "available": "research" in domains and "research" not in errors,
            "error": errors.get("research"),
            "fields": [
                {
                    "area": area,
                    "current": (
                        {
                            "technology_id": value["current"].get("technology_id"),
                            "technology_name": display_name(value["current"].get("technology_id")),
                            "progress_points": value["current"].get("progress"),
                        }
                        if isinstance(value, dict) and isinstance(value.get("current"), dict)
                        else None
                    ),
                    "auto_researching": bool(value.get("auto_researching")) if isinstance(value, dict) else None,
                    "slot_status": value.get("slot_status", "unknown"),
                    "progress_quality": value.get("progress_quality", "unknown"),
                    "selection_started_at": value.get("selection_started_at"),
                    "stored_research_points": value.get("stored_research_points"),
                    "queue_observation": value.get("queue_observation"),
                    "queue": value.get("queue"),
                    "queue_reason": value.get("queue_reason"),
                    "progress_unknown_reason": value.get("progress_unknown_reason"),
                    "monthly_output": balance.get(f"{area}_research"),
                }
                for area, value in fields.items()
            ],
            "known_technologies": len(research_raw.get("known_technologies") or []),
            "semantics": research_raw.get("semantics") or {},
        }
        fleets = self._fleet_rows(military_raw, display_name)
        military_fleets = [f for f in fleets if f["kind"] == "military"]
        military = {
            "available": "military" in domains and "military" not in errors,
            "error": errors.get("military"),
            "fleet_count": len(military_fleets),
            "military_power": round(sum(float(f["power"] or 0) for f in military_fleets), 2),
            "fleets": fleets,
            "hostile_targets": len(military_raw.get("hostile_targets") or []),
        }
        territory = {
            "available": bool(systems),
            "error": errors.get("military"),
            "systems_owned": sum(1 for s in systems if s.get("owned_by_owner")),
            "systems_known": len(systems),
            "systems_surveyed": sum(1 for s in systems if s.get("survey_status") == "surveyed"),
            "colonies": colony_count,
            "starbases": sum(len(s.get("owned_starbase_indices") or []) for s in systems),
        }
        war_ids = military_raw.get("active_war_ids") or (country.get("war") or {}).get("active_war_ids") or []
        opponents = military_raw.get("active_war_opponent_country_ids") or []
        wars = [
            {
                "war_id": war_id,
                "opponents": [{"country_id": c, **names.get(c, {"name": None, "name_key": None,
                                                               "name_resolution": "missing"})}
                              for c in opponents],
            }
            for war_id in war_ids
        ]
        posture = "war" if war_ids else ("peace" if "military" in domains or "economy" in domains else "unknown")
        return {"posture": posture, "wars": wars, "economy": economy, "research": research, "military": military, "territory": territory,
                "_player_event_state": (view.get("game_version"), view.get("player_events")),
                "game_diplomacy": {"available": "diplomacy" in domains and "diplomacy" not in errors,
                                   "error": errors.get("diplomacy"), **(domains.get("diplomacy") or {})}}

    def _departments(self, player: int, config: dict, governed: bool) -> list[dict]:
        service = self.service
        roles = config.get("roles", {}) or {}
        plans_by_role: dict[str, dict] = {}
        setup_errors: list[str] = []
        try:
            inspected = service.harness(player).inspect_empire(service.session_id, str(player))
            setup_errors = list(inspected.get("config_setup_errors") or [])
            for item in inspected.get("plans") or []:
                if item.get("status") != "active":
                    continue
                plan = item.get("plan") or {}
                tasks = plan.get("tasks") or []
                plans_by_role[item.get("role")] = {
                    "plan_id": item.get("plan_id"),
                    "title": plan.get("title"),
                    "done": sum(1 for t in tasks if t.get("state") == "verified"),
                    "total": len(tasks),
                    "updated_at": item.get("updated_at"),
                }
        except Exception as error:  # noqa: BLE001 - an unavailable Harness is reported, not fatal
            setup_errors.append(f"harness_unavailable:{type(error).__name__}: {error}")
        jobs = [
            job for job in service.jobs.values()
            if job.get("session_id") == service.session_id and job.get("country_id") == player
        ]
        working = any(job["state"] in {"queued", "running"} for job in jobs)
        latest = next((job for job in reversed(jobs) if job["state"] in {"completed", "failed"}), {})
        failure = latest.get("error") if latest.get("state") == "failed" else None
        if latest.get("kind") in {"governance", "chat"} and is_decision_window_hold(failure):
            failure = None
        from .agents import session_key
        reason = service.desktop_window_state(player)[0] if service._desktop_native else None
        session = service.agent_history.scope
        from .office_tasks import scope
        routines = service.store.items(scope(service, player, "routines")) if governed else {}
        published = getattr(service.agents, "_published_work", {})
        departments = []
        for role, label in ROLE_LABELS.items():
            model = ((roles.get(role) or {}).get("model") or {})
            configured = bool(model.get("model") and model.get("base_url"))
            harness_role = HARNESS_ROLE.get(role, role)
            if not governed:
                state = "disabled"
            elif not configured:
                state = "unconfigured"
            elif reason == "multiplayer_locked":
                state = "write_locked"
            elif working or service.agents.runtime.busy(session_key(session, player, role)):
                state = "working"
            elif failure or any(e.endswith(":" + harness_role) for e in setup_errors if not e.startswith("model_not_configured")):
                state = "error"
            else:
                state = "idle"
            department = {
                "turn_started_at": service.agents.runtime.started_at(session_key(session, player, role)),
                "last_observation_at": service.agents.last_observation.get((session, player, role)),
                "role": role,
                "label": label,
                "kind": "model",
                "configured": configured,
                "state": state,
                "model": f"{model.get('provider', '')}/{model.get('model')}" if configured else None,
                "active_plan": plans_by_role.get(harness_role),
                "error": failure if state == "error" else None,
            }
            # Only the player's own branch. Project actionable exceptions, never program source.
            work = [dict(id=e.event_id, name=e.event_name, game_date=e.game_date, detail=e.detail)
                    for e in published.get((session, player, role), ()) if governed and e.event_name in {
                        "occupied_colony", "resource_deficit", "planetary_revolt", "front_blocked", "review_proposal"}]
            for name, script in routines.get(role, {}).items():
                if script.get("timeouts", 0) >= 2:
                    last = script["last"]
                    work.append(dict(id="routine/" + name, name="paused_routine", game_date=last["game_date"],
                                     detail={"name": name, "revision": script["revision"],
                                             "orders": last.get("orders", []), "error": last.get("error")}))
            if work:
                department["work"] = work
            if department["error"]:
                department = tagged(department, error=error_message(failure) or message("platform.api.job_failed"))
            departments.append(department)
        return departments

    def _diplomacy_availability(self) -> dict:
        service = self.service
        module = next((m for m in service.modules.status()["modules"] if m["module_id"] == "galaxy_meeting"), None)
        if module and module.get("enabled") is False:
            return tagged({"available": False, "reason": "The Galaxy Meeting module is disabled.", "counterparts": 0}, reason=message("platform.dip_disabled"))
        player = self.player_country_id()
        counterparts = [
            e for e in service.empires()
            if e.get("enabled") and e["country_id"] != player
            and (not service._desktop_native or service._diplomacy_peer(e["country_id"]))
        ]
        if not counterparts:
            return tagged({"available": False, "reason": "No other OGAS-managed empire takes part in diplomacy yet.", "counterparts": 0}, reason=message("platform.dip_no_peer"))
        return {"available": True, "reason": None, "counterparts": len(counterparts)}

    def _attention(self, player: int, overview: dict) -> list[dict]:
        items = []
        observation = overview["observation"]
        if observation.get("error"):
            items.append({"id": "observation", "severity": "critical", "kind": "observation_error", "title": "Save observation is failing", "detail": observation["error"], "route": "settings", "refs": {}})
        for war in overview.get("wars", []):
            names = ", ".join(o["name"] for o in war["opponents"] if o.get("name"))
            items.append(tagged({"id": f"war:{war['war_id']}", "severity": "warning", "kind": "war", "title": "At war", "detail": f"Active war against {names or 'unknown belligerents'}.", "route": "military", "refs": {"war_id": war["war_id"]}}, detail=message("platform.war_detail", names=names or message("platform.unknown_belligerents"))))
        for department in overview["departments"]:
            if department["state"] == "unconfigured" and overview["governance"]["governed"]:
                items.append({"id": f"config:{department['role']}", "severity": "notice", "kind": "config_error", "title": f"{department['label']} has no model", "detail": "Configure a model endpoint so this department can work.", "route": "settings", "refs": {"role": department["role"]}})
        for row in self.service.store.executions(self.service.session_id, player, limit=50):
            if row["state"] in {"uncertain", "dispatching"}:
                items.append({"id": f"execution:{row['request_id']}", "severity": "warning", "kind": "execution_uncertain", "title": "Execution outcome uncertain", "detail": "OGAS will not resend it; inspect the receipt.", "route": "events", "refs": {"request_id": row["request_id"]}})
        try:
            inspected = self.service.harness(player).inspect_empire(self.service.session_id, str(player))
            for correction in inspected.get("corrections") or []:
                if correction.get("status") == "pending":
                    items.append(tagged({"id": f"correction:{correction['correction_id']}", "severity": "notice", "kind": "correction_required", "title": "A plan step needs correction", "detail": f"Expected {correction.get('expected')}; observed {correction.get('observed')}.", "route": "command", "refs": {"plan_id": correction.get("plan_id"), "role": correction.get("role")}}, detail=message("platform.correction_detail", expected=correction.get("expected"), observed=correction.get("observed"))))
        except Exception:  # noqa: BLE001 - attention is best-effort over available state
            pass
        if overview["diplomacy"]["available"] and self.service._diplomacy is not None:
            try:
                view = self.service.diplomacy_status(player)
                items.extend(self._diplomacy_attention(view))
            except Exception:  # noqa: BLE001
                pass
        return items

    @staticmethod
    def _diplomacy_attention(view: dict) -> list[dict]:
        me = (view.get("country") or {}).get("mxid")
        items = []
        for meeting in view.get("meetings") or []:
            if meeting.get("meeting_status") == "requested" and me not in (meeting.get("invitation_approvals") or []):
                items.append({"id": f"meeting:{meeting['meeting_session_id']}", "severity": "notice", "kind": "meeting_invitation", "title": "Meeting invitation awaiting your answer", "detail": meeting.get("topic") or "", "route": "diplomacy", "refs": {"meeting_session_id": meeting["meeting_session_id"]}})
        for draft in view.get("drafts") or []:
            if draft.get("status") == "draft" and me not in (draft.get("approvals") or {}) and me not in (draft.get("rejections") or []):
                items.append({"id": f"draft:{draft['draft_id']}", "severity": "notice", "kind": "draft_awaiting_signature", "title": "Joint document awaiting your signature", "detail": draft.get("title") or "", "route": "diplomacy", "refs": {"draft_id": draft["draft_id"]}})
        for note in view.get("notes") or []:
            senders = [ref.get("mxid") for ref in (note["mail"].get("fromPoliticalEntityRef") or [])] if isinstance(note["mail"].get("fromPoliticalEntityRef"), list) else [note["mail"].get("fromPoliticalEntityRef", {}).get("mxid")]
            if me in senders and note.get("status") in {"uncertain", "failed"}:
                items.append(tagged({"id": f"mail:{note['mail']['id']}", "severity": "warning", "kind": "delivery_uncertain", "title": "Diplomatic delivery needs attention", "detail": f"Delivery state: {note['status']}", "route": "diplomacy", "refs": {"mail_id": note["mail"]["id"]}}, detail=message("platform.delivery_detail", state=message("tier." + note["status"]))))
        return items

    # -------------------------------------------------------------------- galaxy
    def galaxy(self, since: str | None = None) -> dict:
        service = self.service
        player = self.require_player()
        snapshot = service.observations.snapshot
        if snapshot is None:
            raise RuntimeError("No game observation is available.")
        cache_key = (snapshot.identity.sha256, player, service.observations.name_revision)
        with self._lock:
            cached = self._galaxy_cache
        if not cached or cached[0] != cache_key:
            cached = (cache_key, self._build_galaxy(player))
            with self._lock:
                self._galaxy_cache = cached
        value = dict(cached[1])
        if since and since == value["geometry_key"]:
            value["geometry"] = None
            value["chart"] = {**value["chart"], "geometry": None}
        return value

    def _build_galaxy(self, player: int) -> dict:
        service = self.service
        snapshot = service.observations.snapshot
        view = service.observations.visible(player, None)
        military = view["domains"].get("military") or {}
        systems = military.get("systems") or []
        known = {s["system_id"] for s in systems}
        index = snapshot.index
        raw_systems = index.optional_numeric_map("galactic_object")
        owners = {s["system_id"]: s.get("owner_country_id") for s in systems}
        geometry_systems, lanes, xs, ys = [], set(), [], []
        display_name = service.observations.name_resolver()
        for system in systems:
            key = system["system_id"]
            coordinate = optional_section(raw_systems.get(key) or "", "coordinate")
            x, y = float_scalar(coordinate, "x"), float_scalar(coordinate, "y")
            if x is None or y is None:
                continue
            xs.append(x)
            ys.append(y)
            geometry_systems.append(
                {"id": key, "name": system.get("display_name"), "saved_name": system.get("saved_name"),
                 "x": x, "y": y, "star_class": system.get("star_class"),
                 "star_class_name": display_name(system.get("star_class"))}
            )
            lanes.update(tuple(sorted((key, n))) for n in system.get("hyperlane_neighbors", []) if n in known)
        chart = charted_geometry(index, player, geometry_systems, lanes, display_name=display_name)
        geometry_key = hashlib.sha256(
            json.dumps([service.session_id, service.observations.timeline, geometry_systems, sorted(lanes), chart],
                       ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:24]
        countries = {c["country_id"]: c for c in service.observations.countries()}
        public_countries = [
            {"country_id": row["country_id"], "name": row["name"]}
            for row in (view["domains"].get("diplomacy") or {}).get("contacts", [])
            if row.get("communications") is True
        ]
        opponents = set(military.get("active_war_opponent_country_ids") or [])
        seen_countries = {player} | {o for o in owners.values() if o is not None}
        overview_fleets = self._fleet_rows(military, display_name)
        fleets = [
            {**fleet, "owner_country_id": player, "hostile": False, "in_transit": fleet.get("movement") not in (None, "move_idle")}
            for fleet in overview_fleets
        ]
        for target in military.get("hostile_targets") or []:
            fleets.append(
                {
                    "fleet_id": target.get("fleet_id", target.get("target_fleet_object")),
                    "name": target.get("display_name"),
                    "saved_name": target.get("saved_name"),
                    "owner_country_id": target.get("owner_country_id"),
                    "system_id": target.get("system_id", target.get("current_system_id")),
                    "power": target.get("military_power"),
                    "ships": target.get("ship_count"),
                    "kind": "military",
                    "in_transit": False,
                    "target_system_id": None,
                    "hostile": True,
                }
            )
            if target.get("owner_country_id") is not None:
                seen_countries.add(target["owner_country_id"])
        return {
            "schema": "ogas.bridge.galaxy.v1",
            "geometry_key": geometry_key,
            "snapshot_id": snapshot.identity.sha256,
            "game_date": service.observations.game_date,
            "chart": {"geometry": chart, "countries": public_countries},
            "geometry": {
                "bounds": {"min_x": min(xs, default=0), "max_x": max(xs, default=0), "min_y": min(ys, default=0), "max_y": max(ys, default=0)},
                "systems": geometry_systems,
                "hyperlanes": [list(pair) for pair in sorted(lanes)],
                "orientation": "save_coordinates; mirror x to match the in-game map",
            },
            "dynamic": {
                "systems": [
                    {
                        "id": s["system_id"],
                        "surveyed": s["survey_status"] == "surveyed",
                        "survey_status": s["survey_status"],
                        "owner_country_id": player if s.get("owned_by_owner") else owners.get(s["system_id"]),
                        "owned_by_player": bool(s.get("owned_by_owner")),
                        "colonies": len(s.get("owned_planet_ids") or []),
                        "starbase": bool(s.get("owned_starbase_indices")),
                    }
                    for s in systems
                ],
                "countries": [
                    {
                        "country_id": c,
                        "name": (countries.get(c) or {}).get("name"),
                        "name_key": (countries.get(c) or {}).get("name_key"),
                        "name_resolution": (countries.get(c) or {}).get("name_resolution", "missing"),
                        "relation": "self" if c == player else ("at_war" if c in opponents else "known"),
                        "country_type": (countries.get(c) or {}).get("country_type"),
                    }
                    for c in sorted(seen_countries)
                ],
                "fleets": fleets,
            },
            "visibility": "player_known_systems_only",
        }

    # ---------------------------------------------------------------- executions
    def _execution_refusal(self, phase, receipt, backend=None):
        if phase != "rejected" or not (raw := raw_native_refusal(receipt, backend)):
            return {}
        with self.service._lock:
            rules = self.service._rules
        labels = rules.event_choices if rules is not None and rules.package.status == "ready" else None
        refusal = present_native_refusal(raw, self.service.settings().get("player_language"), labels)
        return {"error": refusal["text"], "native_refusal": refusal}

    def _ledger_saves(self, player, rows):
        """Batch-join player-ledger receipts using the same scoped Native stores as diplomacy."""
        from .game_diplomacy import ORIGIN
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

        requests, runs = {}, {}
        galaxy = None
        for row in rows:
            payload = row.get("payload") or {}
            entry = PRODUCT_ACTIONS.get(payload.get("action_type"))
            if entry is None:
                continue
            if ((payload.get("origin") == ORIGIN and row["state"] == "accepted") or
                    (payload.get("origin") == "agent" and row["state"] == "provisional_pending_save")):
                if payload.get("application_id") != entry.application:
                    continue
                run = (row.get("result") or {}).get("run_id")
            elif row["request_id"].startswith("byoa-") and row["state"] in {
                    "dispatched", "accepted_unverified", "indeterminate", "effect_verified"}:
                scope = payload.get("execution_scope") or {}
                if (scope.get("kind") != "local_player" or scope.get("campaign_id") != self.service.session_id
                        or scope.get("identity", {}).get("country_id") != player):
                    continue
                if galaxy is None:
                    galaxy = self.service._observed_galaxy_uuid() or ""
                if not galaxy or payload.get("galaxy_uuid") != galaxy:
                    continue
                run = payload.get("native_id")
            else:
                continue
            if run:
                requests.setdefault(entry.application, []).append(run)
                runs[row["request_id"]] = run
        if not requests:
            return {}
        receipts = self.service.desktop_receipt_evidence(player, requests)
        return {key: receipts.get(run, {}).get("evidence", {}).get("save_evidence") for key, run in runs.items()}

    @staticmethod
    def _save_state(raw, save, action_type):
        from iag.stellaris.execution.native_capabilities import is_pending_save_stage

        if raw in {"accepted", "dispatched", "accepted_unverified"}:
            raw = "provisional_pending_save"
        if not save:
            return raw
        if save.get("verified") is True and is_pending_save_stage(action_type, save.get("effect_stage")):
            return "provisional_pending_save"
        if save.get("settlement_tier") == "consumption_verified":
            return "provisional_pending_save"
        if save.get("verified") is True:
            return "confirmed_by_save"
        if save.get("verified") is False:
            return "effect_refuted_by_save"
        return raw

    def executions(self, limit: int = 50) -> dict:
        player = self.require_player()
        limit = min(max(limit, 1), 200)
        from .store import verification_tier
        rows = self.service.store.executions(self.service.session_id, player, limit=limit)
        ledger_saves = self._ledger_saves(player, rows)
        output = []
        for row in rows:
            payload = row.get("payload") or {}
            action = payload.get("action", payload) if isinstance(payload, dict) else {}
            receipt = row.get("result") or {}
            raw = row["state"]
            verified = (receipt.get("evidence") or {}).get("native_effect_verified")
            agent = payload.get("origin") == "agent"
            if agent and receipt.get("verified"):
                verified = True
                if raw == "confirmed_by_packet" and verification_tier(receipt) == "live_read":
                    raw = "confirmed_by_live_read"
            provenance = {}
            if row["request_id"] in ledger_saves:
                from .game_diplomacy import response_status
                save = ledger_saves[row["request_id"]] or {}
                raw = self._save_state(raw, save, action.get("action_type"))
                verified = {"confirmed_by_save": True, "effect_refuted_by_save": False}.get(raw)
                provenance = {k: save[k] for k in ("save_date", "posted_game_date", "save_sha256", "effect_stage")
                              if k in save}
                if agent and save.get("save_name"):
                    provenance["save_name"] = save["save_name"]
                provenance["verified"] = verified
                if (action.get("action_type") == "merge_fleets" and verified
                        and save.get("surviving_fleet_id") is not None):
                    # BYOA exposes only a summary of the two fleets, never the store's full observation.
                    pair = {k: save["expected"][k] for k in ("fleet_id", "other_fleet_id")}
                    provenance.update(expected=pair, surviving_fleet_id=save["surviving_fleet_id"],
                                      consumed_fleet_ids=save["consumed_fleet_ids"],
                                      participant_ship_counts={
                                          str(i): {phase: len(save["observed"][phase]["fleets"][str(i)]["ships"])
                                                   for phase in ("before", "after")} for i in pair.values()})
                status = response_status(save, (payload.get("target") or {}).get("proposal"))
                if status in {"sent", "accepted", "consumed"} or save.get("effect_stage") == "proposal_declined":
                    provenance["response_status"] = status
            phase, tier = EXECUTION_PHASES.get(raw, ("uncertain", None))
            output.append(
                {
                    "request_id": row["request_id"],
                    "created_at": row["created_at"],
                    "action_type": action.get("action_type"),
                    "application_id": action.get("application_id"),
                    "origin": "domain" if row["request_id"].startswith("domain-") else "native",
                    "phase": phase,
                    "verification_tier": tier,
                    "raw_state": raw,
                    "error": receipt.get("error"),
                    "summary": raw if provenance else receipt.get("status") or raw,
                    **({"native_request_id": receipt["run_id"], "role": payload["role"],
                        "plan_id": payload["plan_id"], "node_id": payload["node_id"]} if agent else {}),
                    "receipt": receipt,
                    "effect_scope": (receipt.get("evidence") or {}).get("effect_scope"),
                    "native_effect_verified": verified,
                    **({"save_evidence": provenance} if provenance else {}),
                    "arguments": action.get("arguments") or action.get("target"),
                    **self._execution_refusal(phase, receipt),
                }
            )
        if self.service._desktop_native:
            output.extend(self._desktop_executions(player))
        return {"executions": sorted(output, key=lambda row: row["created_at"], reverse=True)[:limit]}

    def _desktop_executions(self, player, *, plan_id=None):
        from .native_composition import DESKTOP_APPLICATIONS

        service = self.service
        if not (service._harness_path("harness.sqlite3")).is_file():
            return []
        from iag.harness.storage import HarnessStore

        actions = {action: app for app, _, names in DESKTOP_APPLICATIONS for action in names}
        harness = service._harness
        store = harness.store if harness is not None and not service.read_only_planning else HarnessStore(
            service._harness_path("harness.sqlite3"))
        intents = [row for row in store.intents(service.session_id, str(player), plan_id=plan_id)
                   if actions.get(row["request"].get("action_type")) == row["request"].get("application_id")
                   and row["state"] in {"submitting", "accepted", "verified", "rejected", "failed", "uncertain"}]
        requests = {}
        for row in intents:
            request, receipt = row["request"], row["receipt"]
            handle = request["arguments"].get("instance_id")
            run_id = receipt.get("run_id") or (f"play-{handle}" if handle else None)
            if run_id:
                requests.setdefault(request["application_id"], []).append(run_id)
        evidence = service.desktop_receipt_evidence(player, requests)
        audit = store.verification_audit(service.session_id, str(player), [row["intent_id"] for row in intents])
        output = []
        for row in intents:
            request, receipt = row["request"], row["receipt"]
            handle = request["arguments"].get("instance_id")
            run_id = receipt.get("run_id") or (f"play-{handle}" if handle else None)
            native = receipt.get("evidence", {})
            recorded = audit.get(row["intent_id"], {}).get("evidence", {})
            verification = recorded.get("native_result") or native.get("native_result", {})
            backend = verification.get("evidence", {}).get("backend_evidence", {})
            native_evidence = evidence.get(run_id, {}).get("evidence", {}) or backend
            save = native_evidence.get("save_evidence")
            price = (native_evidence.get("execution_receipt") or {}).get("validated_price")
            raw = {"submitting": "dispatching", "accepted": "provisional_pending_save",
                   "verified": verification.get("status") or "uncertain"}.get(row["state"], row["state"])
            if save:
                raw = self._save_state(raw, save, request["action_type"])
            elif native.get("outcome_tier") in {"rejected_before_post", "discarded_after_revalidation"}:
                raw = native["outcome_tier"]
            phase, tier = EXECUTION_PHASES.get(raw, ("uncertain", None))
            output.append({"request_id": row["intent_id"], "native_request_id": run_id,
                           "plan_id": row["plan_id"], "node_id": row["node_id"], "role": row["role"],
                           "created_at": row["created_at"], "application_id": request["application_id"],
                           "action_type": request["action_type"], "origin": "native", "phase": phase,
                           "raw_state": raw, "verification_tier": tier, "summary": raw,
                           "error": row["error"] or (save["reason"] if raw == "effect_refuted_by_save" else None),
                           "native_effect_verified": raw in {"confirmed_by_save", "confirmed_by_packet"},
                           "save_evidence": save, "receipt": receipt, "arguments": request["arguments"],
                           **({"validated_price": price} if price else {}),
                           **self._execution_refusal(phase, {**receipt, "error": row["error"] or receipt.get("error")}, backend)})
        return output

    # ------------------------------------------------------------------- startup
    def startup(self) -> dict:
        service = self.service
        steps = [{"id": "backend", "label": "Platform backend", "state": "ok", "detail": f"OGAS platform {PLATFORM_VERSION}", "at": now_iso()}]
        steps.append({"id": "store", "label": "Durable store", "state": "ok", "detail": str(service.store.path.name), "at": now_iso()})
        modules = service.modules.status()["modules"]
        broken = [m for m in modules if m.get("error")]
        steps.append({"id": "modules", "label": "Modules", "state": "warning" if broken else "ok", "detail": "; ".join(f"{m['module_id']}: {m['error']}" for m in broken) or ", ".join(f"{m['module_id']} {'loaded' if m.get('loaded') else 'idle'}" for m in modules) or "no optional modules", "at": now_iso()})
        observation_error = service.errors.get("observation")
        if service.observations.snapshot is not None:
            steps.append({"id": "observation", "label": "Save observation", "state": "warning" if observation_error else "ok", "detail": f"{service.observations.game_date} · revision {service.observations.revision}" + (f" · {observation_error}" if observation_error else ""), "at": self.observed_at})
        else:
            steps.append({"id": "observation", "label": "Save observation", "state": "error" if observation_error else "running", "detail": observation_error or "waiting for the first observation", "at": None})
        identity = self.identity()
        steps.append({"id": "identity", "label": "Empire identity", "state": "ok" if identity and identity["verified"] else ("error" if identity else "pending"), "detail": (f"{identity['name']} · {identity['reason']}" if identity else "no empire confirmed"), "at": (identity or {}).get("confirmed_at")})
        try:
            if self._diplomacy_availability()["available"]:
                service.diplomacy()
                steps.append({"id": "diplomacy", "label": "Galaxy Meeting diplomacy", "state": "ok", "detail": "Embedded local rooms", "at": now_iso()})
            else:
                steps.append({"id": "diplomacy", "label": "Galaxy Meeting diplomacy", "state": "unavailable", "detail": self._diplomacy_availability()["reason"], "at": None})
        except Exception as error:  # noqa: BLE001 - shown as a real startup failure
            steps.append({"id": "diplomacy", "label": "Galaxy Meeting diplomacy", "state": "error", "detail": f"{type(error).__name__}: {error}", "at": now_iso()})
        try:
            service.military()
            steps.append({"id": "military", "label": "Military planning store", "state": "ok", "detail": "operations ledger open", "at": now_iso()})
        except Exception as error:  # noqa: BLE001
            steps.append({"id": "military", "label": "Military planning store", "state": "error", "detail": str(error), "at": now_iso()})
        if identity:
            try:
                errors = service.harness(int(identity["country_id"])).inspect_empire(service.session_id, str(identity["country_id"])).get("config_setup_errors") or []
                step = {"id": "harness", "label": "Agent Harness", "state": "warning" if errors else "ok", "detail": ", ".join(errors[:6]) or "all departments configured", "at": now_iso()}
                if errors:
                    step = tagged(step, detail=message("platform.setup_errors", errors=[setup_message(error) for error in errors[:6]]))
                steps.append(step)
            except Exception as error:  # noqa: BLE001
                steps.append({"id": "harness", "label": "Agent Harness", "state": "error", "detail": str(error), "at": now_iso()})
        else:
            steps.append({"id": "harness", "label": "Agent Harness", "state": "pending", "detail": "waiting for empire identity", "at": None})
        try:
            native = service.executor.native_status()
        except Exception as error:  # noqa: BLE001
            native, native_error = None, f"{type(error).__name__}: {error}"
        else:
            native_error = None
        session = service.gate.status()
        if native is None:
            steps.append({"id": "native", "label": "Native game runtime", "state": "unavailable", "detail": native_error or "not attached; game writes are disabled", "at": None})
        else:
            steps.append({"id": "native", "label": "Native game runtime", "state": "ok" if session.write_allowed else "warning", "detail": session.reason, "at": now_iso()})
        scheduler = service.scheduler_state()
        detail = {"manual": "manual ticks only", "inactive": "scheduler stopped",
                  "running": f"poll every {service.settings().get('poll_seconds', 3)} s"}
        steps.append({"id": "scheduler", "label": "GameDate scheduler",
                      "state": "ok" if scheduler == "running" else "warning",
                      "detail": detail[scheduler], "at": now_iso()})
        required = {"backend", "store", "observation", "identity"}
        ready = all(s["state"] in {"ok", "warning"} for s in steps if s["id"] in required)
        localized_steps = [startup_messages(step) for step in steps]
        for step in localized_steps:
            if step["id"] == "observation" and service.observations.snapshot is not None:
                step["_messages"]["detail"] = message("platform.observation_revision", date=service.observations.game_date, revision=service.observations.revision, error=observation_error or "")
            elif step["id"] == "identity" and identity:
                step["_messages"]["detail"] = message("platform.identity_detail", name=identity["name"], reason=identity.get("_messages", {}).get("reason", identity["reason"]))
            elif step["id"] == "scheduler" and scheduler == "running":
                step["_messages"]["detail"] = message("platform.poll_interval", seconds=service.settings().get("poll_seconds", 3))
            elif step["id"] == "diplomacy" and step["state"] == "ok":
                step["_messages"]["detail"] = message("platform.diplomacy_local")
            elif step["id"] == "modules" and not broken:
                step["_messages"]["detail"] = message("platform.modules_count", loaded=sum(bool(m.get("loaded")) for m in modules), total=len(modules))
        return {"steps": localized_steps, "ready": ready}

    # -------------------------------------------------------------------- health
    def health(self, country_id: int) -> dict:
        service = self.service
        service.require_scope(service.session_id, country_id)
        config = service.empire_config(country_id)
        roles = {}
        for role in ROLE_LABELS:
            model = ((config.get("roles", {}).get(role) or {}).get("model") or {})
            roles[role] = {"configured": bool(model.get("model") and model.get("base_url")), "has_api_key": bool(model.get("has_api_key"))}
        tool_schema_limit = None
        try:
            harness = service._harness_config(country_id)
            errors = harness.setup_errors()
            tool_schema_limit = harness.max_tool_schemas
            for name, status in roles.items():
                role = getattr(harness, HARNESS_ROLE.get(name, name))
                if role:
                    endpoint = role.endpoint
                    status["model_budget"] = {
                        "model_context_window_tokens": endpoint.model_context_window_tokens,
                        "max_input_tokens": endpoint.input_token_limit(),
                        "max_output_tokens": endpoint.max_output_tokens,
                    }
        except Exception as error:  # noqa: BLE001 - invalid configuration is health information
            errors = [f"invalid_configuration: {error}"]
        return {
            "country_id": country_id,
            "enabled": bool(service.store.get("empires/" + service.session_id, str(country_id), {}).get("enabled")),
            "governed": service.empire_enabled(country_id),
            "is_player": self.is_player(country_id),
            "config_setup_errors": errors,
            "roles": roles,
            "max_tool_schemas": tool_schema_limit,
            "execution_authorized": bool((service.execution_config(country_id) if service._desktop_native
                                          else config).get("execution_authorized")),
        }

    # -------------------------------------------------------------------- events
    def events(self, after: int = 0, limit: int = 100) -> dict:
        service = self.service
        player = self.player_country_id()
        # The first page may cover only a fraction of the saved notifications.
        history = {"history_through": service.store.latest_event_id()} if after == 0 else {}
        self._watch_diplomacy(player)
        rows = service.store.events_after(service.session_id, (player,) if player is not None else (), after, limit)
        events = [event_messages(event, row["payload"] or {}, row["kind"]) for row in rows if (event := self._project_event(row)) is not None]
        cursor = rows[-1]["id"] if rows else max(int(after), 0)
        return {**history, "events": events, "latest_seq": cursor, "scanned_through": cursor}

    def mark(self, payload: dict, column: str) -> dict:
        service = self.service
        if "through_seq" in payload:
            player = self.player_country_id()
            rows = service.store.events_after(service.session_id, (player,) if player is not None else (), 0, 500)
            ids = [r["id"] for r in rows if r["id"] <= int(payload["through_seq"])]
        else:
            ids = [int(value) for value in payload.get("seqs", [payload.get("seq")]) if value is not None]
        return {"updated": service.store.mark_events(ids, column)}

    def _project_event(self, row: dict) -> dict | None:
        kind, payload = row["kind"], row["payload"] or {}
        base = {
            "seq": row["id"], "created_at": row["created_at"], "game_date": payload.get("game_date"),
            "country_id": row["country_id"], "read": bool(row.get("read_at")), "acknowledged": bool(row.get("acknowledged_at")),
            "refs": {},
        }
        if kind == "automatic_turn":
            warning = payload.get("phase") in {"not_resumed", "interrupted", "pause_unconfirmed"}
            return {**base, "kind": kind, "category": "execution", "severity": "warning" if warning else "info",
                    "requires_attention": warning, "title": "Automatic turn", "detail": "", "automatic_pause": payload}
        if kind == "automatic_external_pause":
            return {**base, "kind": kind, "category": "execution", "severity": "warning",
                    "requires_attention": True, "title": "Stellaris paused", "detail": "",
                    "automatic_pause": {"phase": "external_pause", "waiting": payload["waiting"],
                                        "cause": payload.get("cause", {"kind": "unknown", "event_key": None})}}
        if kind == "automatic_planning" and payload.get("phase") == "deadline":
            return {**base, "kind": "automatic_turn", "category": "execution", "severity": "warning",
                    "requires_attention": False, "title": "Automatic turn", "detail": "",
                    "automatic_pause": {**payload, "phase": "planning_deadline"}}
        if kind == "automatic_review" and payload.get("limit"):
            token_limit = payload["limit"] == "department_model_token_budget_exhausted"
            chinese = self.service.settings().get("player_language") == "zh-CN"
            if chinese:
                title = "部门审议已达到模型用量上限" if token_limit else "部门审议已达到模型请求次数上限"
                detail = "游戏暂停时，OGAS 仍会核对已经就绪的决定。"
            else:
                title = "Department review reached its token limit" if token_limit else "Department review reached its request limit"
                detail = "Ready decisions will still be checked when the game is paused."
            return {**base, "kind": "automatic_review_limit", "category": "department", "severity": "info",
                    "requires_attention": False, "title": title, "detail": detail,
                    "review_limit": {"batch_id": payload["batch_id"], "role": payload["role"], "reason": payload["limit"]}}
        if kind == "harness_tick":
            if not (payload.get("planned_roles") or payload.get("submitted") or payload.get("verified") or payload.get("corrections") or payload.get("errors")):
                return None
            errors = [str(e) for e in payload.get("errors") or []]
            parts = []
            if payload.get("planned_roles"):
                parts.append("plans revised by " + ", ".join(payload["planned_roles"]))
            if payload.get("submitted"):
                parts.append(f"{len(payload['submitted'])} submitted")
            if payload.get("verified"):
                parts.append(f"{len(payload['verified'])} verified")
            if payload.get("corrections"):
                parts.append(f"{len(payload['corrections'])} need correction")
            return {**base, "kind": "plan_updated", "category": "department", "severity": "warning" if errors else "info", "requires_attention": bool(payload.get("corrections")), "title": "Departments reported progress", "detail": "; ".join(parts + errors[:3]), "game_date": payload.get("game_date")}
        if kind == "department_reply":
            return {**base, "kind": kind, "category": "department", "severity": "info", "requires_attention": False, "title": f"{ROLE_LABELS.get(payload.get('role'), payload.get('role'))} replied", "detail": str(payload.get("excerpt") or ""), "refs": {"role": payload.get("role"), "job_id": payload.get("job_id")}}
        if kind == "proposal_observed":
            target = payload["target"]
            stage = payload["stage"]
            if stage in {"sent", "awaiting_reply", "established", "declined", "outcome_unknown", "ended"}:
                return {**base, "kind": kind, "category": "diplomacy", "severity": "info",
                        "requires_attention": False, "title": target["proposal"], "detail": stage,
                        "game_date": payload.get("observed") or payload["submitted"],
                        "refs": {"run_id": payload["run_id"], "stage": stage, **target,
                                 "pending_ids": (payload.get("witness") or {}).get("ids", [])}}
        if kind in {"diplomatic_mail_archived", "diplomatic_mail_settled"}:
            return {**base, "kind": kind, "category": "diplomacy", "severity": "info",
                    "requires_attention": False, "title": kind, "detail": "",
                    "refs": {k: payload[k] for k in ("mail_id", "reply_id", "received_event_id") if k in payload}}
        if kind == "execution_finished":
            phase, tier = EXECUTION_PHASES.get(payload.get("state"), ("uncertain", None))
            severity = {"verified": "info", "accepted": "info", "submitted": "info", "uncertain": "warning", "failed": "warning", "rejected": "warning", "cancelled": "notice"}[phase]
            label = {"verified": "verified" if tier != "domain_state" else "recorded", "accepted": "accepted by the runtime (effect not yet verified)", "submitted": "submitted", "uncertain": "outcome uncertain", "failed": "failed", "rejected": "rejected", "cancelled": "cancelled"}[phase]
            if payload.get("verification_tier") == "live_read" and phase == "verified":
                tier = "live_read"
            return {**base, "kind": "execution_uncertain" if phase == "uncertain" else "execution_finished", "category": "execution", "severity": severity, "requires_attention": phase in {"uncertain", "failed"}, "title": f"{payload.get('action_type') or 'Action'} {label}", "detail": str(payload.get("error") or ""), "refs": {"request_id": payload.get("request_id")}, "phase": phase, "verification_tier": tier}
        if kind == "job_failed":
            if payload.get("job_kind") in {"governance", "chat"} and is_decision_window_hold(payload.get("error")):
                return None
            return {**base, "kind": kind, "category": "system", "severity": "warning", "requires_attention": False, "title": f"{payload.get('job_kind', 'Background work')} failed", "detail": str(payload.get("error") or ""), "refs": {"job_id": payload.get("job_id")}}
        if kind == "observation_changed":
            return {**base, "kind": kind, "category": "system", "severity": "info", "requires_attention": False, "title": "New observation", "detail": f"Save observed at {payload.get('game_date')}", "game_date": payload.get("game_date")}
        if kind in {"campaign_mismatch", "campaign_binding_restored"}:
            # Older backends could mark a return to the main menu as restored.
            if kind == "campaign_binding_restored" and not payload.get("actual"):
                return None
            mismatch = kind == "campaign_mismatch"
            return {**base, "kind": kind, "category": "connection",
                    "severity": "warning" if mismatch else "info", "requires_attention": False,
                    "title": "Campaign mismatch" if mismatch else "Campaign binding verified",
                    "detail": "", "refs": {"route": "settings/launch"}}
        if kind == "identity_confirmed":
            return {**base, "kind": "connection", "category": "connection", "severity": "info", "requires_attention": False, "title": "Empire identity confirmed", "detail": str(payload.get("name") or "")}
        if kind.startswith("diplomacy_"):
            mapping = {
                "diplomacy_inbound": ("Diplomatic note received", "notice", False),
                "diplomacy_meeting_invitation": ("Meeting invitation", "notice", True),
                "diplomacy_draft_awaiting_signature": ("Joint document awaiting your signature", "notice", True),
                "diplomacy_published": ("Joint document published", "info", False),
                "diplomacy_delivery": ("Diplomatic delivery state changed", "warning", True),
                "diplomacy_trigger_error": ("Diplomacy department error", "warning", False),
                "diplomacy_trigger_terminal_failure": ("Diplomacy department failed", "warning", False),
                "diplomacy_trigger_planning_hold": ("Diplomacy planning paused", "warning", True),
            }
            title, severity, attention = mapping.get(kind, ("Diplomacy update", "info", False))
            public_kind = {"diplomacy_meeting_invitation": "meeting_invitation", "diplomacy_draft_awaiting_signature": "draft_awaiting_signature"}.get(kind, kind)
            return {**base, "kind": public_kind, "category": "diplomacy", "severity": severity, "requires_attention": attention, "title": title, "detail": str(payload.get("detail") or payload.get("error") or ""), "refs": {k: payload[k] for k in ("mail_id", "meeting_session_id", "draft_id", "trigger_id", "event_id", "plan_id") if k in payload}, "planning": payload if "trigger" in kind else None}
        return None

    def _watch_diplomacy(self, player: int | None) -> None:
        """Turn new player-visible diplomacy records into durable events."""
        service = self.service
        if player is None or service._diplomacy is None:
            return
        try:
            view = service.diplomacy_status(player)
        except Exception:  # noqa: BLE001 - diplomacy may be unavailable; no events then
            return
        me = (view.get("country") or {}).get("mxid")
        key = "bridge_watch/" + service.session_id
        seen = service.store.get(key, str(player), {"notes": {}, "meetings": [], "drafts": {}}) or {}
        notes, meetings, drafts = dict(seen.get("notes", {})), set(seen.get("meetings", [])), dict(seen.get("drafts", {}))
        first_run = not seen.get("initialized")
        for note in view.get("notes") or []:
            mail = note["mail"]
            mail_id, status = str(mail["id"]), note.get("status")
            recipients = [r.get("mxid") for r in (mail.get("toPoliticalEntityRef") if isinstance(mail.get("toPoliticalEntityRef"), list) else [mail.get("toPoliticalEntityRef") or {}])]
            if mail_id not in notes and not first_run and me in recipients:
                service.store.event(service.session_id, player, "diplomacy_inbound", {"mail_id": mail_id, "detail": (mail.get("content") or "")[:200]})
            elif mail_id in notes and notes[mail_id] != status and status in {"uncertain", "failed"}:
                service.store.event(service.session_id, player, "diplomacy_delivery", {"mail_id": mail_id, "detail": f"delivery {status}"})
            notes[mail_id] = status
        for meeting in view.get("meetings") or []:
            meeting_id = str(meeting["meeting_session_id"])
            if meeting_id not in meetings and not first_run and meeting.get("meeting_status") == "requested" and me not in (meeting.get("invitation_approvals") or []):
                service.store.event(service.session_id, player, "diplomacy_meeting_invitation", {"meeting_session_id": meeting_id, "detail": meeting.get("topic") or ""})
            meetings.add(meeting_id)
        for draft in view.get("drafts") or []:
            draft_id, marker = str(draft["draft_id"]), f"{draft.get('revision')}:{draft.get('status')}"
            if drafts.get(draft_id) != marker and not first_run:
                if draft.get("status") == "draft" and me not in (draft.get("approvals") or {}):
                    service.store.event(service.session_id, player, "diplomacy_draft_awaiting_signature", {"draft_id": draft_id, "detail": draft.get("title") or ""})
                elif draft.get("status") == "published":
                    service.store.event(service.session_id, player, "diplomacy_published", {"draft_id": draft_id, "detail": draft.get("title") or ""})
            drafts[draft_id] = marker
        service.store.put(key, str(player), {"initialized": True, "notes": notes, "meetings": sorted(meetings), "drafts": drafts})
