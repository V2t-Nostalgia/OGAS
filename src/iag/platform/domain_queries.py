"""One query dispatcher for scoped department reads and the player Bridge."""
from __future__ import annotations

import json
from pathlib import Path

from iag.stellaris.game_knowledge import normalized_version
from iag.stellaris.state.domain_facts import records
from .domain_directory import DIRECTORY, directory


def desktop(service, body=None):
    identity = service.bridge.identity()
    if not identity or identity.get("verified") is not True:
        raise PermissionError("verified_player_required")
    if body is None:
        return {"queries": directory()}
    if not isinstance(body, dict):
        raise ValueError("query_object_required")
    args = dict(body)
    key = args.pop("key", None)
    result = query(service, identity["country_id"], key, args)
    current = service.bridge.identity()
    if not current or not current.get("verified") or current["country_id"] != identity["country_id"]:
        raise PermissionError("player_changed")
    return result


def _native(service, view, action, where, limit):
    from iag.stellaris.execution.domain_observer import observe
    from iag.stellaris.execution.native_runtime import NativeRuntimeClient
    from .session_policy import native_player

    if not service._desktop_native or not native_player(service._require_own_runtime(), view["country_id"]):
        raise ValueError("local_player_required")
    saved = service._windows_department_snapshot(view["country_id"])
    if not saved:
        raise ValueError("department_rules_unavailable")
    return observe(NativeRuntimeClient(service._session_launch["pipe"]), saved, action, where, limit)


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(x) for x in value]
    if isinstance(value, str) and Path(value).is_absolute():
        return Path(value).name
    return value


def query(service, owner, key, args, *, batch=None):
    from iag.stellaris.execution.native_runtime import NativeRuntimeError

    if not isinstance(key, str) or key not in DIRECTORY or not isinstance(args, dict):
        raise ValueError("unknown_domain_query")
    if set(args) - {"search", "limit", "offset", "action", "where"}:
        raise ValueError("unknown_query_selector")
    q = DIRECTORY[key]
    limit, offset, search = args.get("limit", 8), args.get("offset", 0), args.get("search", "")
    if (type(limit) is not int or not 1 <= limit <= 32 or type(offset) is not int or offset < 0
            or not isinstance(search, str) or len(search) > 120):
        raise ValueError("invalid_query_window")
    action = args.get("action")
    if action is not None:
        if not isinstance(action, str) or action not in q.actions.split() or offset or search:
            raise ValueError("invalid_engine_query")
    elif "where" in args:
        raise ValueError("engine_action_required")
    if batch is not None:
        view, snapshot = batch.observation, service.observations.world(owner)
    else:
        if key in ("system", "outliner", "fleet_orders") and hasattr(service, "focused_world"):
            view, snapshot = service.focused_world(owner, key)
        else:
            view, snapshot = service.visible_world(owner)
    if (not snapshot or str(owner) != str(view["country_id"]) or view["session_id"] != service.session_id
            or snapshot.identity.sha256 != view["snapshot_id"]):
        raise ValueError("domain_snapshot_changed")
    if normalized_version(view.get("game_version") or "") != "4.6.2":
        raise ValueError("unsupported_domain_version")
    data_source = "running_game_and_rules" if view.get("source") == "running_game" else "save_and_rules"
    answer = {"schema": "ogas.domain_query.v1", "key": key, "country_id": owner,
              "snapshot_id": view["snapshot_id"], "game_date": view["game_date"], "rows": [],
              "source": "engine" if action else data_source, "status": "observed",
              "errors": view.get("errors", {}), "read_sources": view.get("domain_timestamps", {})}
    domain = view.get("domains", {}).get(q.domain, {})
    answer.update(read_status=domain.get("read_status", "read"),
                  stale_domains=domain.get("stale_domains", []))
    if q.domain in answer["errors"]:
        return {**answer, "status": "unavailable", "read_status": "failed", "reason": answer["errors"][q.domain]}
    if action:
        try:
            rows, partial = _native(service, view, action, args.get("where", {}), min(limit, 16))
        except (NativeRuntimeError, ValueError, RuntimeError, OSError, PermissionError) as exc:
            return {**answer, "status": "unavailable", "reason": str(exc)[:240]}
        # The validator answers a command question. In particular a template
        # can pass even while the species editor is locked on the same day.
        for row in rows:
            details = row["details"]
            details["native_command_valid"] = details["eligible"]
            if action == "create_species_template" and details["eligible"] is True:
                details.update(eligible=None, reason="template_editor_availability_unknown")
        answer.update(rows=_clean(rows), action=action, eligibility_basis="native_command",
                      coverage={"bounded": True, "has_more": partial})
    else:
        root = service.settings().get("game_root")
        needle = search.strip().casefold()
        if key == "system" and needle.replace(" ", "") in {"l-gate", "l_gate", "lgate", "l星门", "l-星门"}:
            needle = "lgate"
        matches = 0
        for kind, identity, data in records(q, snapshot, view, Path(root) if root else None):
            row = {"kind": kind, "identity": str(identity), "details": data}
            if needle:
                if needle.isdecimal():
                    if str(identity) != needle and not any(str(v) == needle for k, v in data.items() if k.endswith("_id")):
                        continue
                elif needle not in json.dumps(row, ensure_ascii=False).casefold():
                    continue
            if offset <= matches < offset + limit:
                answer["rows"].append(_clean(row))
            matches += 1
        answer["coverage"] = {"total": matches, "offset": offset, "has_more": matches > offset + limit}
        if not root:
            answer["rules_status"] = "unavailable"
    return answer
