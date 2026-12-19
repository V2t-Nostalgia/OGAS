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

    actor = view["country_id"]
    if not service._desktop_native:
        raise ValueError("desktop_runtime_required")
    context = None
    if not native_player(service._require_own_runtime(), actor):
        if action not in {"recruit_army", "set_situation_approach"}:
            raise ValueError("managed_domain_preview_unavailable")
        service.require_scope(service.session_id, actor)
        controller = service._managed_controller()
        context, _ = controller.bind(actor, read_only=True)
    saved = service._windows_department_snapshot(actor)
    if not saved:
        raise ValueError("department_rules_unavailable")
    client = NativeRuntimeClient(service._session_launch["pipe"])
    if context is None:
        return observe(client, saved, action, where, limit)
    result = observe(client, saved, action, where, limit, context=context)
    current, _ = controller.bind(actor, read_only=True)
    if current != context:
        raise ValueError("managed_claim_changed")
    return result


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(x) for x in value]
    if isinstance(value, str) and Path(value).is_absolute():
        return Path(value).name
    return value


def contains_id(value, needle):
    return needle in _ids(value)


def _ids(value):
    if isinstance(value, list):
        for child in value:
            yield from _ids(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            if str(key).endswith(("_id", "_index", "_handle")) or key in (
                    "id", "planet", "system", "archaeological_site", "special_project"):
                yield str(child)
            if isinstance(child, (list, dict)):
                yield from _ids(child)


def _system_view(service, owner):
    from iag.core.tool_timing import batch
    reads = batch.get()
    if not reads or not reads.get("world"):
        return service.focused_world(owner, "system")
    cached = reads.get("system_view")
    if cached is None or cached[1] is not reads["world"] or cached[0]["country_id"] != owner:
        cached = reads["system_view"] = service.focused_world(owner, "system")
    return cached


def _records(q, snapshot, view, root, needle=""):
    from iag.core.tool_timing import batch
    reads = batch.get()
    if q.key != "system" or reads is None or reads.get("world") is not snapshot:
        return records(q, snapshot, view, root)
    # Numeric searches and pagination reuse the same owned projection within this script.
    cached = reads.get("systems")
    if cached is None or cached[0] is not snapshot or cached[1] != view["country_id"]:
        cached = reads["systems"] = (snapshot, view["country_id"], tuple(records(q, snapshot, view, root)), {})
    if needle.isdecimal():
        by_id = cached[3]
        if not by_id:
            for row in cached[2]:
                for ref in {str(row[1]), *_ids(row[2])}:
                    by_id.setdefault(ref, []).append(row)
        return by_id.get(needle, ())
    return cached[2]


def query(service, owner, key, args, *, batch=None, point=None):
    from iag.stellaris.execution.native_runtime import NativeRuntimeError

    if not isinstance(key, str) or key not in DIRECTORY or not isinstance(args, dict):
        raise ValueError("unknown_domain_query")
    if set(args) - {"search", "limit", "offset", "action", "where"}:
        raise ValueError("unknown_query_selector")
    q = DIRECTORY[key]
    limit, offset, search = args.get("limit", 8), args.get("offset", 0), args.get("search", "")
    if (type(limit) is not int or not 1 <= limit <= 32 or type(offset) is not int or offset < 0
            or not isinstance(search, str) or len(search) > 120):
        raise ValueError("invalid_query_window: limit 1..32, offset >= 0, search up to 120 characters. Page with offset.")
    action = args.get("action")
    if action is not None:
        if not isinstance(action, str) or action not in q.actions.split() or offset or search:
            raise ValueError(f"invalid_engine_query: use action with where, omit search and offset. Available actions: {q.actions}")
    elif "where" in args:
        raise ValueError("engine_action_required")
    if point is not None and action == "set_situation_approach":
        snapshot = point
        view = dict(country_id=point.country_id, session_id=point.identity.campaign_id,
                    snapshot_id=point.identity.sha256, game_version=point.game_version, game_date=point.game_date,
                    source="running_game", domain_timestamps={"situations": point.domain_timestamps["situations"]})
    elif point is not None:
        view, snapshot = service.focused_world(owner, key, snapshot=point)
    elif batch is not None:
        view, snapshot = batch.observation, service.observations.world(owner)
    else:
        if key in ("system", "outliner", "fleet_orders", "situation_log", "government", "traditions",
                   "civics", "edicts", "armies", "planet_armies", "discoveries", "construction_queues", "leaders") and hasattr(service, "focused_world"):
            view, snapshot = _system_view(service, owner) if key == "system" else service.focused_world(owner, key)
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
    if point is not None and key == "system":
        answer["refreshed_system_id"] = int(search)
    domain = view.get("domains", {}).get(q.domain, {})
    answer.update(read_status=domain.get("read_status", "read"),
                  stale_domains=domain.get("stale_domains", []))
    if q.domain in answer["errors"]:
        return {**answer, "status": "unavailable", "read_status": "failed", "reason": answer["errors"][q.domain]}
    if action:
        try:
            from iag.core.tool_timing import batch as current_batch
            token = current_batch.set({"scope": (service.session_id, owner, service.observations.timeline),
                                       "world": point}) if point is not None else None
            try:
                rows, partial = _native(service, view, action, args.get("where", {}), min(limit, 16))
            finally:
                if token is not None:
                    current_batch.reset(token)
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
        rules = service._ready_rules() if key == "situation_log" and root else None
        projects = (rules.saved_department_actions.project_requirements if rules is not None
                    and normalized_version(rules.package.game_version) == "4.6.2" else {})
        for kind, identity, data in _records(q, snapshot, view, Path(root) if root else None, needle):
            if kind == "special_project" and (rule := projects.get(data["project_key"])):
                data = {**data, "project_rule": rule}
            row = {"kind": kind, "identity": str(identity), "details": data}
            if needle:
                if needle.isdecimal():
                    if str(identity) != needle and not contains_id(data, needle):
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
