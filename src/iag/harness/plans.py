"""Public durable plan-book and GameDate scheduler views."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from iag.harness.calendar import GameDate
from iag.harness.contracts import StructuredPlan
from iag.harness.storage import HarnessStore


class PlanBook:
    """Persist executable structured plans, tasks, and provenance."""

    def __init__(
        self,
        store: HarnessStore,
        application_resolver: Callable[[str, str, str, Any, dict[str, Any]], str | None]
        | None = None,
    ) -> None:
        self.store = store
        self.application_resolver = application_resolver

    def persist(
        self,
        session_id: str,
        country_id: str,
        plan: StructuredPlan,
        *,
        current_date: GameDate | str,
    ) -> dict[str, Any]:
        if self.application_resolver is not None:
            tasks = []
            for task in plan.tasks:
                application_id = task.action.application_id
                if not application_id:
                    application_id = self.application_resolver(
                        session_id,
                        country_id,
                        task.action.action_type,
                        plan.role,
                        dict(task.action.arguments),
                    )
                tasks.append(
                    task.model_copy(
                        update={
                            "action": task.action.model_copy(
                                update={"application_id": application_id}
                            )
                        },
                        deep=True,
                    )
                )
            plan = plan.model_copy(update={"tasks": tasks}, deep=True)
        self.store.replace_plan(
            session_id,
            country_id,
            plan,
            current_date=GameDate.parse(current_date),
        )
        return self.inspect(session_id, country_id)

    def inspect(self, session_id: str, country_id: str) -> dict[str, Any]:
        return {
            "schema": "iag.harness.plan_book.v1",
            "plans": self.store.current_plans(session_id, country_id),
            "schedule": self.store.schedule(session_id, country_id),
        }

    def cancel(
        self,
        session_id: str,
        country_id: str,
        *,
        reason: str,
    ) -> None:
        self.store.cancel_active_schedule(
            session_id,
            country_id,
            reason=reason,
        )


class GameDateScheduler:
    """Query and claim durable tasks on Stellaris' 360-day clock."""

    def __init__(self, store: HarnessStore) -> None:
        self.store = store

    def tasks(self, session_id: str, country_id: str) -> list[dict[str, Any]]:
        return self.store.schedule(session_id, country_id)

    def next_due(
        self,
        session_id: str,
        country_id: str,
        current_date: GameDate | str,
    ) -> dict[str, Any] | None:
        return self.store.next_due_task(
            session_id,
            country_id,
            GameDate.parse(current_date),
        )

    def claim_due(
        self,
        session_id: str,
        country_id: str,
        current_date: GameDate | str,
    ) -> dict[str, Any] | None:
        return self.store.claim_next_task(
            session_id,
            country_id,
            GameDate.parse(current_date),
        )
