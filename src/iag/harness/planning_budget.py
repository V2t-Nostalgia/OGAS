"""Fit the projected planning request without editing stored facts or authority."""

from __future__ import annotations

import json
from copy import deepcopy

from iag.core.context_window import estimate_text_tokens
from iag.infrastructure.llm.model_client import planning_input_tokens


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def planning_directory(directory):
    """One scoped index per query route. No enumeration or speculative game queries."""
    routes, other = {}, []
    for action in directory["actions"]:
        params = action["arguments_schema"]
        if (action["instance_queries"] and params.get("required") == ["instance_id"]
                and set(params.get("properties", {})) == {"instance_id"}):
            for query in action["instance_queries"]:
                routes[query] = routes.get(query, 0) + 1
        else:
            other.append(action)
    if not routes:
        return directory
    return {
        "role": directory["role"], "other_actions": other,
        "policy": directory["policy"] if other else "A grant is not current legality. Writes are plan-only.",
        "native_index": routes,
        "native_plan": (
            "Counts by query. Search authorized actions with search_tools by keyword or name; "
            "it returns target_fields and instance_queries. Query candidates first. Only actions with "
            "current handles enter the Native plan list. Copy the selected instance_id into "
            "action.arguments. No handles yet means discover first, not lack of permission."
        ),
    }


def candidate_plan_schema(schema, directory, offers):
    """Scope each request to this turn's observed handles, retaining non-Native contracts."""
    result = deepcopy(schema)
    tasks = result["properties"]["tasks"]
    field = tasks["items"]["properties"]["action"]["properties"]["action_type"]
    names = {action for action, handle in offers}
    names.update(row["action_type"] for row in directory["other_actions"])
    selected = [name for name in field.pop("enum") if name in names]
    if selected:
        field["enum"] = selected
    else:
        tasks["maxItems"] = 0
    return result


def planning_schemas(schemas):
    """Project repeated discovery metadata only. Keep plan enums and provider definitions intact."""
    result = []
    for schema in schemas:
        fn = schema["function"]
        name = fn["name"].split("__")[-1]
        if name in ("inspect_native_instances", "inspect_saved_action_candidates", "inspect_saved_targets"):
            schema = deepcopy(schema)
            fn = schema["function"]
            props = fn["parameters"]["properties"]
            field = props.get("action_type", {})
            if field.pop("enum", None):
                field["description"] = "Use an authorized action. See search_tools for its query and target fields."
            # Both the current target field and older catalogs may carry the generated list.
            for obj in (fn, props.get("target", {})):
                if " Current semantic fields: " in obj.get("description", ""):
                    obj["description"] = obj["description"].split(" Current semantic fields: ", 1)[0]
        result.append(schema)
    return result


def planning_discovery_message(message):
    """The callable schemas already describe each discovery function."""
    header, _, body = message["content"].partition("\n")
    tools = [{k: item[k] for k in ("name", "domain", "read_only")} for item in json.loads(body)]
    return {**message, "content": header + "\n" + _encode(tools)}


def fit_planning_request(endpoint, messages, schemas, options, role, round_number, *, answer_packet=None):
    # Reserve the configured output ceiling, even when a call requests less.
    limit = endpoint.input_token_limit()
    wire = list(messages)

    def size():
        return planning_input_tokens(endpoint, wire, options, schemas)

    initial = size()
    if initial <= limit:
        return messages, None

    layers = {}
    answers = None
    for i, message in enumerate(wire):
        if message["role"] not in ("system", "user"):
            continue
        header, _, body = message["content"].partition("\n")
        if message is answer_packet:
            prefix, _, packet = message["content"].rpartition("\n")
            answers = i, prefix, json.loads(packet)
        if header.startswith("[LAYER "):
            layers[header] = (i, body)
            if header == "[LAYER 7: current_context]":
                break  # Never interpret model/tool replies as trusted prompt layers.
    current_header = "[LAYER 7: current_context]"
    if current_header not in layers:
        return messages, None
    index, raw = layers[current_header]
    current = json.loads(raw)
    omitted = []
    current["context_omissions"] = {
        "meaning": "Missing facts are unknown. Query authorized sources for detail.",
        "fields": omitted,
    }

    def set_layer(i, header, content):
        wire[i] = {**wire[i], "content": header + "\n" + content}

    def edits():
        # The directory and callable schemas remain authoritative. Drop their
        # repeated schema copies before removing any observation.
        header = "[LAYER 4: scoped_tools]"
        if header in layers:
            i, body = layers[header]
            catalog = json.loads(body)
            if any("parameters" in item or "description" in item for item in catalog):
                set_layer(i, header, _encode([{k: item[k] for k in ("name", "domain", "read_only")}
                                               for item in catalog]))
                yield "scoped_tools.descriptions_and_parameter_copies"
        for key in ("changes_since_baseline", "recent_changes"):
            if current.get(key):
                del current[key]
                yield key
        header = "[LAYER 6: compressed_previous_context]"
        if header in layers:
            i, body = layers[header]
            if body != "No previous planning context.":
                set_layer(i, header, "Previous context omitted for budget.")
                yield "compressed_previous_context"
        if current.get("localized_game_names"):
            del current["localized_game_names"]
            yield "localized_game_names"
        if answers is not None:
            i, prefix, packet = answers
            # Keep source/coverage, governance and the most relevant answer
            # evidence. Remove whole rows, never part of a cited fact.
            detail = [ref for ref, row in packet.items() if ref not in {"S1", "S2", "S3"}
                      and row.get("domain") != "coverage"]
            while detail:
                removed = detail[len(detail) // 2:]
                del detail[len(detail) // 2:]
                for ref in removed:
                    del packet[ref]
                set_layer(i, prefix, _encode(packet))
                yield "department_answer_evidence." + ",".join(removed)
        # Preserve the identity, source dates, visibility, operator direction,
        # active event and evidence protocol. Prefer summaries over inventories.
        state = current.get("current_state", {})
        protected = {"schema", "source", "binding", "fact_sources", "country_id", "session_id",
                     "game_date", "snapshot_id", "timeline", "visibility", "world_id", "revision"}
        domains = state.get("domains", {})
        candidates = []
        for name, domain in domains.items():
            if isinstance(domain, dict):
                for key, value in domain.items():
                    if key not in protected:
                        priority = 2 if key in {"summary", "country", "totals", "overview"} else 0
                        candidates.append((priority, -estimate_text_tokens(_encode(value)),
                                           f"current_state.domains.{name}.{key}", domain, key))
        for key, value in state.items():
            if key not in protected and key != "domains" and isinstance(value, (dict, list)):
                candidates.append((1, -estimate_text_tokens(_encode(value)), f"current_state.{key}", state, key))
        for _, _, path, parent, key in sorted(candidates, key=lambda row: row[:3]):
            del parent[key]
            yield path

    remaining = initial
    for path in edits():
        omitted.append(path)
        set_layer(index, current_header, _encode(current))
        remaining = size()
        if remaining <= limit:
            break
    # The transport retains its hard check if the instructions and schemas
    # alone are too large. Never discard a directive or an outstanding call.
    return wire, {"role": role, "round": round_number, "input_limit": limit,
                  "estimated_before": initial, "estimated_after": remaining, "omitted": omitted}
