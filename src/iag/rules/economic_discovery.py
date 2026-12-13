"""Rank saved subsidy and established district targets during basic-resource deficits."""
from collections.abc import Iterator

# Economic purposes of the game's basic production districts and subsidy edicts.
# The effective rules and saved candidate provider decide whether each exists.
PRODUCTION = {
    "energy": ("capacity_subsidies", "district_generator"),
    "minerals": ("mining_subsidies", "district_mining"),
    "food": ("farming_subsidies", "district_farming"),
}

# Minimum mineral stock for promoting a district investment during discovery.
DISTRICT_REVIEW_MINERALS = 500


def district_investment_funded(economy: dict) -> bool:
    stock = economy.get("country", {}).get("stockpile", {})
    return stock.get("minerals", 0) >= DISTRICT_REVIEW_MINERALS


def shortage_resources(economy: dict) -> list[str]:
    country = economy.get("country", {})
    balances = country.get("monthly_balance", {})
    stock = country.get("stockpile", {})
    deficits = [key for key in PRODUCTION if balances.get(key, 0) < 0]
    return sorted(deficits, key=lambda key: stock.get(key, float("inf")) / -balances[key])


def established_districts(economy: dict, district: str) -> Iterator[int]:
    for planet in economy.get("planets", ()):
        levels = planet.get("districts", ())
        if (planet.get("colony_id") is not None and planet.get("construction", {}).get("queue_depth") == 0
                and any(row.get("type") == district and (row.get("level") or 0) > 0 for row in levels)
                and all(isinstance(row.get("level"), int) for row in levels)
                and sum(row["level"] for row in levels) < (planet.get("planet_size") or 0)):
            yield planet["colony_id"]
