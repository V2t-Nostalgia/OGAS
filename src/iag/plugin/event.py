"""Event queues with attractor dynamics that decide when a department is woken.

Carried over from the ogas-plugin-sdk design: every department has a bucket of pending
events and a raw attractor; events add urgency, pending events grow it, time decays it,
and a department wakes when its normalized score crosses its threshold. An emergency
wakes at once. Dispatch here is synchronous: ``on_wake`` hands the batch to the
department and returns whether it took it; a department that is busy keeps its events.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from uuid import uuid4
from math import expm1, isfinite

from pydantic import BaseModel, ConfigDict, Field


class EventMessage(BaseModel):
    """One thing a department should know about."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: str = Field(default_factory=lambda: uuid4().hex)
    event_name: str = Field(min_length=1)
    emergency_level_float: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    IsEmergency: bool = False
    detail: str = ""            # what happened, in words the department can act on
    game_date: str | None = None
    source: str = "platform"    # who raised it: the platform, a plugin id, another department


class AttractorConfig(BaseModel):
    """Per-department wake threshold and continuous-time attractor parameters.

    The threshold applies to the normalized score, not the raw attractor.
    Decay uses dA/dt = growth_per_month * pending_events - decay_rate_per_month * A.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    spike_threshold: float = Field(default=1.0, allow_inf_nan=False)
    growth_per_month: float = Field(default=0.25, ge=0, allow_inf_nan=False)
    decay_rate_per_month: float = Field(default=0.5, ge=0, allow_inf_nan=False)


WakeCallback = Callable[[str, tuple[EventMessage, ...]], bool]
Normalizer = Callable[[Mapping[str, float]], Mapping[str, float]]


class EventBucket:
    """A department's raw attractor and pending events."""

    def __init__(self, config: AttractorConfig) -> None:
        self.config = config
        self.bucket: list[EventMessage] = []
        self.attractor = 0.0
        self.delivered = set()

    def push(self, event: EventMessage) -> None:
        if any(e.event_id == event.event_id for e in self.bucket):
            return
        self.bucket.append(event)
        self.attractor += event.emergency_level_float

    def advance(self, months: float) -> None:
        """Evolve the attractor for elapsed game months, including decay."""
        if not isfinite(months) or months < 0:
            raise ValueError("months must be finite and nonnegative")
        growth = self.config.growth_per_month * sum(e.event_id not in self.delivered for e in self.bucket)
        decay = self.config.decay_rate_per_month
        if decay == 0:
            self.attractor += growth * months
        else:
            fraction = -expm1(-decay * months)
            self.attractor = self.attractor * (1 - fraction) + growth * fraction / decay

    def dump(self) -> dict:
        return {"attractor": self.attractor, "delivered": sorted(self.delivered), "events": [event.model_dump() for event in self.bucket]}

    def load(self, value: Mapping) -> None:
        self.delivered = set(value.get("delivered", ()))
        self.attractor = float(value.get("attractor", 0.0))
        self.bucket = [EventMessage.model_validate(event) for event in value.get("events", ())]


class EventRouter:
    """Route events and wake departments. ``normalize`` receives all raw attractors and
    returns their scores, so scores may be independent or coupled (a softmax, say)."""

    def __init__(
        self,
        departments: tuple[str, ...],
        on_wake: WakeCallback,
        *,
        config: AttractorConfig | Mapping[str, AttractorConfig] = AttractorConfig(),
        normalize: Normalizer = dict,
    ) -> None:
        self.on_wake = on_wake
        self.normalize = normalize
        self.buckets = {name: EventBucket(config[name] if isinstance(config, Mapping) else config)
                        for name in departments}

    def normalized_attractors(self) -> Mapping[str, float]:
        return self.normalize({name: bucket.attractor for name, bucket in self.buckets.items()})

    def _dispatch(self, department: str, *, force: bool = False) -> bool:
        bucket = self.buckets[department]
        if not bucket.bucket and not force:
            return False
        # The board itself keeps outstanding signatures. A new report or overdue
        # review has its own id. Include each edition in the wake-up once.
        batch = tuple(e for e in bucket.bucket
                      if e.source != "llm_bulletin_board" or e.event_id not in bucket.delivered)
        if not self.on_wake(department, batch):
            return False
        # Clock ticks and requested alarms fire once. The underlying work has its own receipt.
        for event in batch:
            if event.event_id == "review/" + department or (
                    event.source == "platform" and event.event_name == "your_own_reminder"):
                self.resolve(department, event.event_id)
            else:
                bucket.delivered.add(event.event_id)
        bucket.attractor = sum(e.emergency_level_float for e in bucket.bucket if e.event_id not in bucket.delivered)
        return True

    def resolve(self, department, event_id):
        bucket = self.buckets[department]
        event = next(e for e in bucket.bucket if e.event_id == event_id)
        bucket.bucket.remove(event)
        bucket.delivered.discard(event_id)
        if not bucket.bucket:
            bucket.attractor = 0.0

    def observe(self, source, items, date, *, complete=True, notify=True):
        """Replace one complete source observation. Missing reads never call this."""
        for role, bucket in self.buckets.items():
            current = {key: (name, detail) for target, key, name, detail in items if target == role}
            for old in tuple(bucket.bucket):
                if old.source != source:
                    continue
                if old.event_id not in current:
                    if complete:
                        self.resolve(role, old.event_id)
                else:
                    name, detail = current.pop(old.event_id)
                    if (old.event_name, old.detail) != (name, detail):
                        bucket.bucket[bucket.bucket.index(old)] = old.model_copy(update={"event_name": name, "detail": detail})
            for key, (name, detail) in current.items():
                bucket.push(EventMessage(event_id=key, source=source, event_name=name, detail=detail,
                                         emergency_level_float=bucket.config.spike_threshold if notify else 0, game_date=date))
                if not notify:
                    bucket.delivered.add(key)

    def check(self) -> list[str]:
        """Wake every department whose score has reached its threshold."""
        woken: list[str] = []
        tried: set[str] = set()
        while True:
            scores = self.normalized_attractors()
            ready = next((name for name, bucket in self.buckets.items()
                          if name not in tried and bucket.bucket
                          and scores[name] >= bucket.config.spike_threshold), None)
            if ready is None:
                return woken
            tried.add(ready)
            if self._dispatch(ready):
                woken.append(ready)

    def join_bucket(self, department: str, event: EventMessage) -> bool:
        """Queue an event; an emergency bypasses the normalizer and threshold."""
        if any(e.event_id == event.event_id for e in self.buckets[department].bucket):
            return False
        self.buckets[department].push(event)
        if event.IsEmergency:
            bucket = self.buckets[department]
            bucket.attractor = max(bucket.attractor, bucket.config.spike_threshold)
        woke = event.IsEmergency and self._dispatch(department, force=True)
        return woke or department in self.check()

    def advance(self, months: float = 1.0) -> list[str]:
        for bucket in self.buckets.values():
            bucket.advance(months)
        return self.check()

    def wake(self, department: str) -> bool:
        """Wake a department regardless of score or queue contents."""
        return self._dispatch(department, force=True)
