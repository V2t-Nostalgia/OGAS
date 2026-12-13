"""Read and forecast the local player's research slots for automatic refills."""
from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

from collections import deque
from math import ceil, isfinite
from threading import Lock
import time

from iag.harness.calendar import GameDate
from iag.stellaris.execution.native_windows import ResearchStatusRejected, current_session_status
from iag.stellaris.state.research_profiles import RESEARCH_AREAS


def observe_research_slots(frame):
    rows = frame.get("research_state")
    if not isinstance(rows, (list, tuple)):
        return None
    slots = {area: [] for area in RESEARCH_AREAS}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("area")) is not int or not 0 <= row["area"] < 3:
            return None
        technology = row.get("technology")
        if isinstance(technology, str) and technology:
            slots[RESEARCH_AREAS[row["area"]]].append(technology)
        elif type(row.get("special_project_id")) is int:
            slots[RESEARCH_AREAS[row["area"]]].append(None)
        else:
            return None
    return {area: tuple(queue) for area, queue in slots.items()}


class ResearchSampleTrace:
    """Bounded diagnostics for the read-only scheduler lane."""

    def __init__(self):
        self._samples = deque(maxlen=256)
        self._lock = Lock()
        self._sequence = 0

    def record(self, **sample):
        with self._lock:
            self._sequence += 1
            self._samples.append({"sequence": self._sequence, "at_unix": time.time(), **sample})

    def view(self):
        with self._lock:
            return {"capacity": self._samples.maxlen, "sequence": self._sequence,
                    "samples": list(self._samples)}


def read_research_sample(client, session):
    started = time.monotonic()
    result = {"sent": False, "outcome": "unavailable", "reason": None}

    def sent():
        result["sent"] = True

    try:
        frame = current_session_status(client, session, on_status_request=sent)
    except ResearchStatusRejected as error:
        result.update(outcome=error.outcome, reason=error.detail)
        slots = None
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        result.update(reason=str(error)[:160])
        slots = None
    else:
        result.update(outcome="confirmed", raw_game_date=frame.get("game_date"), paused=frame.get("paused"))
        slots = observe_research_slots(frame) if player_session(frame) and frame.get("authorized") is True else None
        if slots is None:
            result["reason"] = ("research_queue_unavailable" if frame.get("authorized") is True
                                else "research_read_authority_unconfirmed")
    result["elapsed_seconds"] = round(time.monotonic() - started, 4)
    return slots, result


def research_samples(visible):
    profile = visible["domains"].get("research", {})
    return {area: (slot["current"]["technology_id"], slot["current"]["progress"])
            for area, slot in profile.get("fields", {}).items()
            if not slot.get("auto_researching") and slot.get("current")
            and type(slot["current"].get("progress")) in (int, float)
            and isfinite(slot["current"]["progress"])}


def refill_forecast(rules, visible, samples, previous, area, live_date):
    """Estimate a planning date. Only the Native empty-slot check admits a write."""
    technology, progress = samples[area]
    saved_date = GameDate.parse(visible["game_date"])
    rate = 0
    if previous is not None:
        prior_date, prior_samples = previous
        prior = prior_samples.get(area)
        span = prior_date.days_until(saved_date)
        if prior and prior[0] == technology and span > 0:
            rate = (progress - prior[1]) / span
    if rate <= 0:
        country = visible["domains"].get("economy", {}).get("country", {})
        monthly_points = (country.get("monthly_balance") or {}).get(f"{area}_research")
        if not isinstance(monthly_points, (int, float)) or monthly_points <= 0:
            return None
        rate = monthly_points / 30
    facts = rules.definition_facts(technology, "technology")["facts"]
    cost = [fact["value"] for fact in facts if fact["metric"] == "base_research_cost"
            and fact["condition"] == "definition declaration" and fact["quality"] == "known"]
    if len(cost) != 1 or cost[0] <= 0:
        return None
    elapsed = max(0, saved_date.days_until(live_date))
    return max(0, ceil((cost[0] - progress) / rate - elapsed))
