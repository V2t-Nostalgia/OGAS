"""Short views for the model. Programs receive the original structures."""
from iag.core.tool_timing import batch


def reply(name, data):
    if batch.get() is not None or not isinstance(data, dict):
        return data
    if name == "galaxy_map":
        known = {s["system_id"] for s in data["systems"] if s.get("map_known") or s["discovered"] or s["owned"]}
        edges = [e for e in data["edges"] if e["source"] in known or e["target"] in known]
        nearby = known | {ref for edge in edges for ref in (edge["source"], edge["target"])}
        return {**data, "systems":[s for s in data["systems"] if s["system_id"] in nearby],
                "edges":edges, "total_systems":len(data["systems"]),
                "scope":"Map-known systems and adjacent lanes. Use galaxy_map() in run_python for full geometry."}
    if name == "military_status" and data.get("map"):
        return {**{k:v for k,v in data.items() if k not in ("map", "ship_names")},
                "detail":"Use military_status() in run_python for map and ship_names."}
    if name.endswith("__inspect_native_instances") and data.get("rejected"):
        return {**data,"rejected":[{k:v for k,v in item.items() if k != "native_validation" or not item.get("reason")}
                                   for item in data["rejected"]],
                "validation_detail":"Read rejected[].native_validation in run_python for the full validator trace."}
    if name == "do_action" and data.get("run_id"):
        evidence = data.get("evidence") or {}
        native = evidence.get("native_result") or {}
        trace = native.get("evidence") or {}
        backend = trace.get("backend_evidence") or {}
        if "execution_receipt" in backend:
            receipt = backend["execution_receipt"]
            outcome = backend.get("native_runtime_result") or {}
            details = {k:v for k,v in receipt.items() if k in (
                "submitted","correlated_post","validated_price","posted_save_game_date","observation_source")}
            short = {**backend, "execution_receipt":details,
                     "native_runtime_result":{k:v for k,v in outcome.items() if k != "evidence"}}
            record = {**native,"evidence":{**trace,"backend_evidence":short}}
            return {**data,"evidence":{**evidence,"native_result":record},
                    "trace":"Use the application's inspect_native_receipt with request_id=run_id for full evidence."}
    return data
