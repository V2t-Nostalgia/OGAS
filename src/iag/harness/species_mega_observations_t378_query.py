"""Register an additive dataset inside the existing Economy observation query."""
from copy import deepcopy

DATASET = "species_megastructures"


def install_species_mega(provider, variable_type):
    source = (provider.raw or {}).get("species_mega_observations")
    valid = (isinstance(source, dict)
             and source.get("schema") == "ogas.species_mega_observations.v1"
             and source.get("snapshot_id") == provider.observation.snapshot_id
             and source.get("country_id") == provider.observation.country_id
             and source.get("game_date") == provider.observation.game_date)
    if source is not None and not valid:
        raise ValueError("species_mega_source_outside_pinned_snapshot")
    rows = source.get("records") if valid else None
    if rows is not None and (not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or row.get("country_id") != provider.observation.country_id
        or row.get("provenance", {}).get("country_id") != provider.observation.country_id
        or row.get("provenance", {}).get("snapshot_id") != provider.observation.snapshot_id
        or row.get("provenance", {}).get("game_date") != provider.observation.game_date
        for row in rows
    )):
        raise ValueError("species_mega_rows_outside_pinned_country")
    provider.species_mega_complete = valid and isinstance(rows, list)
    provider.rows[DATASET] = [
        (deepcopy(row), f"/domains/economy/species_mega_observations/records/{i}")
        for i, row in enumerate(rows or [])]
    provider.variables[DATASET] = {
        key: variable_type(description, unit, kind, (key,))
        for key, description, unit, kind in (
            ("kind", "Saved fact or definition kind", "identifier", "string"),
            ("identity", "Complete persistent reference or definition key; filter kind", "identifier", "string"),
            ("country_id", "Pinned selected country full reference", "identifier", "string"),
            ("reference_type", "CSpecies, CMegaStructure or CCountry; null for definitions", "type", "string"),
            ("details", "Allowlisted facts and rule links, not an eligible menu", "structured_records", "object"),
            ("provenance", "Snapshot/date/source hash and parity gaps", "source_evidence", "object"),
            ("current_engine", "Unobserved engine facts and required missing evidence", "engine_evidence", "object"),
        )}
