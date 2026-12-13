"""Keep dated save facts explicit beside a current authorized decision header."""

from copy import deepcopy


def dated_decision_facts(observation, saved, *, military=False):
    result = deepcopy(observation)
    source = {
        "source": "save",
        "snapshot_id": saved["snapshot_id"],
        "game_date": saved["game_date"],
    }
    result["saved_source"] = source
    if result.get("runtime_frame") is not None and not military:
        result["source"] = "runtime_decision_observation"
    for domain in result.get("domains", {}).values():
        if not isinstance(domain, dict):
            continue
        domain.setdefault(
            "fact_sources",
            {
                key: dict(source)
                for key in domain
                if key not in {"fact_sources", "runtime_observation", "saved_source"}
            },
        )
        domain["saved_source"] = dict(source)
    return result
