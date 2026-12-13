"""Explicit observations for employment, foreign adjacency and agreements."""

from math import isfinite


def project_decision_evidence(domains):
    if (economy := domains.get("economy")) is not None:
        employment = {}
        for planet in economy.get("planets", []):
            colony = planet.get("colony_id")
            if type(colony) is not int:
                continue
            metrics = planet.get("metrics", {})
            unemployed = metrics.get("unemployed_raw")
            known = type(unemployed) in (int, float) and isfinite(unemployed) and unemployed >= 0
            employment[str(colony)] = {
                "planet_id": planet.get("planet_id"),
                "full_employment": unemployed == 0 if known else None,
                "unemployed_raw": unemployed if known else None,
                "unfilled_workforce_capacity_raw": metrics.get("free_workforce_raw"),
                "new_job_staffing": None,
                "source": f"/domains/economy/employment_evidence/{colony}",
            }
        economy["employment_evidence"] = employment

    diplomacy = domains.get("diplomacy")
    if diplomacy is None:
        return
    systems = {row["system_id"]: row for row in domains.get("military", {}).get("systems", [])}
    contacts = {}
    for row in diplomacy.get("contacts", []):
        country = row["country_id"]
        edges = sorted([
            [origin, target] for origin, system in systems.items() if system.get("owned_by_owner")
            for target in system.get("hyperlane_neighbors", [])
            if target in systems and systems[target].get("owner_country_id") == country
        ])
        recorded = [k for k in ("commercial_pact", "research_agreement") if row.get(k) is True]
        prefix = f"/domains/diplomacy/contact_evidence/{country}"
        contacts[str(country)] = {
            "adjacency": {"value": True if edges else None, "hyperlanes": edges, "source": prefix + "/adjacency"},
            "agreement": {"value": True if recorded else None, "recorded": recorded, "source": prefix + "/agreement"},
        }
    diplomacy["contact_evidence"] = contacts
    diplomacy["agreement_evidence"] = {
        "value": True if any(row["agreement"]["value"] is True for row in contacts.values()) else None,
        "source": "/domains/diplomacy/agreement_evidence",
        "coverage": "explicit observed pact flags; absence is unknown",
    }
