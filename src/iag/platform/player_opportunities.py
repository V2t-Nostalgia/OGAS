"""Schedule bounded reviews of department-owned opportunities in the player's latest save."""
from collections import deque
from dataclasses import dataclass

from .automatic_planning import PlanningBatch, SavedTargets, affordable_construction, target_key
from .native_composition import DESKTOP_ROLES


ACTIONS = {"survey_system", "activate_tradition", "build_ship", "build_mining_station", "market_buy_resource",
           "build_building"}
RESERVE = {"activate_tradition": "unity", "build_ship": "alloys", "build_mining_station": "minerals"}


def saved_evidence(saved, rules, country, visible, actions):
    if not actions or saved is None or not saved.same_version or saved.visible["snapshot_id"] != visible["snapshot_id"]:
        return {}
    batch = PlanningBatch("", "", "", country, visible, rules, 0, (), ())
    finder = SavedTargets(batch, actions, department_candidates=saved)
    economy = visible["domains"].get("economy", {}).get("country", {})
    stock = economy.get("stockpile", {})
    balance = economy.get("monthly_balance", {})
    evidence = {}
    for action in sorted(actions):
        if action == "build_building":
            idle = {p["colony_id"] for p in visible["domains"].get("economy", {}).get("planets", ())
                    if p.get("construction", {}).get("queue_depth") == 0}
            for colony in affordable_construction(saved, rules, visible, country, idle) if idle else ():
                evidence[action, colony] = 1
            continue
        resource = RESERVE.get(action)
        # Use power-of-two reserve bands where the save has no binding live price.
        band = int(max(0, stock.get(resource, 0))).bit_length() if resource else 0
        for target in finder.targets(action):
            signal = band
            if action == "market_buy_resource":
                resource = target["resource_key"]
                deficit = -balance.get(resource, 0)
                if deficit <= 0 or stock.get(resource, 0) >= 3 * deficit:
                    continue
                signal = int(stock.get(resource, 0) // deficit)
            evidence[action, target_key(action, target)] = signal
    return evidence


@dataclass
class Review:
    signal: int
    month: int
    batch_id: str
    expired_snapshot: str | None = None


class PlayerOpportunities:
    def __init__(self):
        self.snapshot = None
        self.evidence = {}
        self.reviewed = {}
        self.refresh_months = deque()

    def observe(self, snapshot, evidence):
        # Disappearance closes an opportunity. Re-entry gets a fresh first review.
        self.snapshot = snapshot
        self.evidence = evidence
        self.reviewed = {k: v for k, v in self.reviewed.items() if k in evidence}

    def can_refresh(self, month, limit):
        while self.refresh_months and self.refresh_months[0] <= month - 12:
            self.refresh_months.popleft()
        return len(self.refresh_months) < limit and month not in self.refresh_months

    def due(self, month, backoff, limit, *, changed_only=False):
        if self.snapshot is None or not self.can_refresh(month, limit):
            return {}
        result = {}
        for key, signal in self.evidence.items():
            action, target = key
            previous = self.reviewed.get(key)
            retry = previous and previous.expired_snapshot and previous.expired_snapshot != self.snapshot[0]
            if previous is None or previous.signal != signal or retry or (not changed_only and month - previous.month >= backoff):
                result.setdefault(action, set()).add(target)
        return result

    def admitted(self, month, roles, triggers, refresh, batch_id):
        if self.snapshot is None:
            return
        for (action, target), signal in self.evidence.items():
            if DESKTOP_ROLES[action] in roles and (triggers is None or target in triggers.get(action, ())):
                self.reviewed[action, target] = Review(signal, month, batch_id)
        if refresh:
            self.refresh_months.append(month)

    def expired(self, batch):
        prepared_roles = {r.value for r in batch.plans}
        for (action, _), review in self.reviewed.items():
            if review.batch_id == batch.id and DESKTOP_ROLES[action] not in prepared_roles:
                review.expired_snapshot = batch.observation["snapshot_id"]
