"""Install governance rows in the ordinary, already authorized economic query."""
from copy import deepcopy


def install_governance(provider, variable_type):
    source = (provider.raw or {}).get("governance_observations")
    valid = (isinstance(source, dict)
             and source.get("schema") == "ogas.governance_observations.v1"
             and source.get("snapshot_id") == provider.observation.snapshot_id
             and source.get("country_id") == provider.observation.country_id
             and source.get("game_date") == provider.observation.game_date)
    if source is not None and not valid:
        raise ValueError("governance_source_outside_pinned_snapshot")
    records = source.get("records") if valid else None
    if isinstance(records, list) and any(
            not isinstance(row, dict)
            or row.get("country_id") != provider.observation.country_id
            or row.get("provenance", {}).get("snapshot_id") != provider.observation.snapshot_id
            or row.get("provenance", {}).get("country_id") != provider.observation.country_id
            or row.get("provenance", {}).get("game_date") != provider.observation.game_date
            for row in records):
        raise ValueError("governance_rows_outside_pinned_country")
    provider.governance_complete = valid and isinstance(records, list)
    provider.rows["governance"] = [
        (deepcopy(row), f"/domains/economy/governance_observations/records/{i}")
        for i, row in enumerate(records or [])]
    provider.variables["governance"] = {
        key: variable_type(description, unit, kind, (key,), scope="empire")
        for key, description, unit, kind in (
            ("kind", "Saved observation or rule definition kind", "identifier", "string"),
            ("identity", "Full persistent reference or definition key; filter kind", "identifier", "string"),
            ("country_id", "Selected actor country full reference", "identifier", "string"),
            ("details", "Allowlisted recorded facts; missing evidence remains null", "structured_records", "object"),
            ("provenance", "Snapshot/date/source and T403 parity mapping", "source_evidence", "object"),
            ("current_engine", "Current engine cost/time/eligibility; unknown without current query", "engine_evidence", "object"),
        )}
