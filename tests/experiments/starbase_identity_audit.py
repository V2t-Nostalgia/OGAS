"""Read-only before/after replay of the retained 4.5.2 starbase identity save.

Requires the original pre-edit modules in EVIDENCE/before; never loads a game.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from iag.platform.observation import ObservationSource
from iag.stellaris.state.expansion_profiles import _owned_starbase_profiles
from iag.stellaris.state.fleet_profiles import extract_fleet_profiles, owned_fleet_ids
from iag.stellaris.state.invasion_profiles import _owned_recruitment_starbases
from iag.stellaris.state.planet_profiles import load_gamestate
from iag.stellaris.state.ship_profiles import extract_ship_profiles
from iag.stellaris.state.state_index import WorldStateIndex


def baseline(path):
    spec = importlib.util.spec_from_file_location("baseline_" + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def visible(index, profile, evidence):
    source = ObservationSource(evidence)
    source.snapshot = SimpleNamespace(
        identity=SimpleNamespace(
            campaign_id="starbase-audit", sha256="read-only-replay"
        ),
        index=index,
        economy_state=lambda **kwargs: {},
        research_profile=lambda **kwargs: {},
        fleet_profile=lambda **kwargs: profile,
    )
    return source.visible(0)["domains"]["military"]["systems"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--output", default="real-save-audit01.json")
    args = parser.parse_args()
    evidence = args.evidence
    save = evidence / "source.sav"
    index = WorldStateIndex(load_gamestate(save))
    old = baseline(evidence / "before/fleet_profiles.py").extract_fleet_profiles(
        index.text, owner=0
    )
    new = extract_fleet_profiles(index.text, owner=0, state_index=index)
    old_ship = baseline(evidence / "before/ship_profiles.py").extract_ship_profiles(
        index.text, owner=0
    )
    new_ship = extract_ship_profiles(index.text, owner=0, state_index=index)
    identities = index.starbase_identities()
    old_systems = {row["system_id"]: row for row in old["systems"]}
    new_systems = {row["system_id"]: row for row in new["systems"]}
    old_visible = {row["system_id"]: row for row in visible(index, old, evidence)}
    new_visible = {row["system_id"]: row for row in visible(index, new, evidence)}
    countries = index.numeric_map("country")
    fleets = index.optional_numeric_map("fleet")
    ships = index.optional_numeric_map("ships")
    systems = index.numeric_map("galactic_object")
    starbases = index.starbases()
    own_fleets = set(owned_fleet_ids(countries[0]))
    recruitment_before = baseline(
        evidence / "before/invasion_profiles.py"
    )._owned_recruitment_starbases(
        owner=0,
        country_block=countries[0],
        starbases=starbases,
        systems=systems,
        queues=index.construction_queues(),
    )
    recruitment_after = _owned_recruitment_starbases(
        owner=0,
        identities=identities,
        starbases=starbases,
        systems=systems,
    )
    # Ownership projection only: no installed rules or candidate legality claimed.
    expansion_args = {
        "owner": 0,
        "starbases": starbases,
        "systems": new_systems,
        "queues": index.construction_queues(),
        "known_technologies": set(),
        "game_root": evidence / "no-installed-game-rules",
    }
    expansion_before = baseline(
        evidence / "before/expansion_profiles.py"
    )._owned_starbase_profiles(
        country_block=countries[0],
        **expansion_args,
    )
    expansion_after = _owned_starbase_profiles(identities=identities, **expansion_args)
    cases = []
    for system_id in (2, 29, 139, 224, 263, 377, 507):
        rows = []
        for manager_id in new_systems[system_id]["starbase_indices"]:
            identity = identities[manager_id]
            ship_id = identity["station_ship_id"]
            fleet_id = identity["station_fleet_id"]
            owner = identity["owner_country_id"]
            rows.append(
                {
                    **identity,
                    "same_number_owned_fleet_collision": ship_id in own_fleets,
                    "raw_manager": starbases[manager_id],
                    "raw_station_ship": ships[ship_id],
                    "raw_station_fleet": fleets[fleet_id],
                    "raw_colliding_fleet": fleets.get(ship_id)
                    if ship_id in own_fleets
                    else None,
                    "country_current_owned_fleet_ids": owned_fleet_ids(countries[owner])
                    if owner is not None
                    else [],
                }
            )
        cases.append(
            {
                "system_id": system_id,
                "raw_system": systems[system_id],
                "manager_entries": rows,
                "before": old_systems[system_id],
                "after": new_systems[system_id],
                "before_visible": old_visible.get(system_id),
                "after_visible": new_visible.get(system_id),
                "removed_visible_fields": sorted(
                    set(old_visible.get(system_id, {}))
                    - set(new_visible.get(system_id, {}))
                ),
            }
        )

    def counts(profile, visible_rows, ship_profile):
        return {
            "fleet_class_counts": dict(
                Counter(row.get("ship_class") for row in profile["fleets"])
            ),
            "owned_starbase_references": sum(
                len(row["owned_starbase_indices"]) for row in profile["systems"]
            ),
            "owned_systems": sum(
                row["owned_by_owner"] is True for row in profile["systems"]
            ),
            "visible_systems": len(visible_rows),
            "fleet_projection_shipyards": len(profile["shipyards"]),
            "ship_projection_shipyards": len(ship_profile["shipyards"]),
        }

    result = {
        "schema": "ogas.starbase_identity_audit.v1",
        "save_sha256": hashlib.sha256(save.read_bytes()).hexdigest(),
        "game_date": new["game_date"],
        "owner": 0,
        "scope": "Read-only saved-state replay. No Native calls or game operations.",
        "visibility_replay": "Production ObservationSource.visible military filter; unrelated economy/research domains stubbed empty.",
        "before": counts(old, old_visible, old_ship),
        "after": counts(new, new_visible, new_ship),
        "all_manager_entries": len(identities),
        "unresolved_manager_entries": [
            key for key, row in identities.items() if row["owner_country_id"] is None
        ],
        "removed_visible_systems": sorted(set(old_visible) - set(new_visible)),
        "fleet_records_unchanged": old["fleets"] == new["fleets"],
        "downstream_identity_projection": {
            "expansion_before": [row["starbase_index"] for row in expansion_before],
            "expansion_after": [row["starbase_index"] for row in expansion_after],
            "recruitment_before": [row["starbase_index"] for row in recruitment_before],
            "recruitment_after": [row["starbase_index"] for row in recruitment_after],
            "scope": "Membership only; expansion uses no installed definitions, not Native legality.",
        },
        "cases": cases,
        "after_shipyards": new_ship["shipyards"],
        "raw_queues": index.construction_queues(),
        "resolved_identities": identities,
        "baseline_source_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (evidence / "before").glob("*.py")
        },
    }
    output = evidence / args.output
    if output.exists():
        raise FileExistsError(f"Preserve prior evidence: {output}")
    output.write_text(
        json.dumps(result, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                key: result[key]
                for key in (
                    "save_sha256",
                    "before",
                    "after",
                    "all_manager_entries",
                    "unresolved_manager_entries",
                    "removed_visible_systems",
                    "fleet_records_unchanged",
                )
            },
            indent=2,
        )
    )
    print(
        "Seven cases:",
        [(row["system_id"], row["removed_visible_fields"]) for row in cases],
    )


if __name__ == "__main__":
    main()
