"""Install governance rows in the ordinary, already authorized economic query."""
from copy import deepcopy


def install_governance(provider, variable_type):
    source = (provider.raw or {}).get("governance_observations")
    records = None
    if source is not None:
        # The live clock can advance while the save is being projected. Every
        # record still belongs to one country, one snapshot and one save date.
        obs = provider.observation
        if (source.get("schema") != "ogas.governance_observations.v1"
                or source.get("snapshot_id") != obs.snapshot_id or source.get("country_id") != obs.country_id
                or not source.get("game_date") or source["game_date"] > obs.game_date):
            raise ValueError("governance_source_mismatch")
        records = source.get("records")
        for row in records or ():
            provenance = row["provenance"]
            if row.get("country_id") != obs.country_id or any(
                    provenance.get(k) != source[k] for k in ("snapshot_id", "country_id", "game_date")):
                raise ValueError("governance_record_mismatch")
    provider.governance_complete = isinstance(records, list)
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
