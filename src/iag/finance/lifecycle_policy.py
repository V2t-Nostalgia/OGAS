"""Two simple product rules; defaults confirmed by the user in R-15.

These functions return decisions only. They do not move cash, burn shares,
change authorizations, or execute a buyback.
"""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class LifecyclePolicy:
    annexation: Literal["original_estate", "successor_follows_assets"] = "original_estate"
    shutdown: Literal["dormant", "best_effort_buyback_once"] = "dormant"

    def __post_init__(self):
        if self.annexation not in ("original_estate", "successor_follows_assets"):
            raise ValueError("unsupported_annexation_policy")
        if self.shutdown not in ("dormant", "best_effort_buyback_once"):
            raise ValueError("unsupported_shutdown_policy")

    def on_annexation(self, security_id: str, original_issuer: str, successor: str):
        return LifecycleDecision("liquidate_original_estate" if self.annexation == "original_estate"
                                 else "propose_successor_corporate_action", security_id,
                                 original_issuer if self.annexation == "original_estate" else successor,
                                 "estate_only" if self.annexation == "original_estate" else "successor_acceptance_required")

    def on_shutdown(self, security_id: str, issuer: str):
        return LifecycleDecision("retain_dormant" if self.shutdown == "dormant"
                                 else "propose_one_funded_buyback_window", security_id, issuer,
                                 "no_resource_write" if self.shutdown == "dormant" else "available_funds_only_then_dormant")


@dataclass(frozen=True)
class LifecycleDecision:
    operation: str
    security_id: str
    responsible_account: str
    settlement_constraint: str
