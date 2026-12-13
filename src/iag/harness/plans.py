"""Public durable plan-book and GameDate scheduler views."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from iag.harness.calendar import GameDate
from iag.harness.contracts import PlanNodeState, StructuredPlan
from iag.harness.storage import HarnessStore


class PlanBook:
    """Persist structured plans and, in execution mode, their scheduled tasks."""

    def __init__(
        self,
        store: HarnessStore,
        application_resolver: Callable[[str, str, str, Any, dict[str, Any]], str | None]
        | None = None,
        action_preparer: Callable | None = None,
        *,
        read_only_planning: bool = False,
    ) -> None:
        self.store = store
        self.application_resolver = application_resolver
        self.action_preparer = action_preparer
        self.read_only_planning = read_only_planning

    def prepare(
        self,
        session_id: str,
        country_id: str,
        plan: StructuredPlan,
    ) -> StructuredPlan:
        """Resolve and check plan inputs without storing or dispatching intent."""
        if self.read_only_planning:
            return plan.model_copy(update={"tasks": [
                task.model_copy(update={
                    "state": PlanNodeState.UNGROUNDED if task.state == PlanNodeState.UNGROUNDED else PlanNodeState.SUGGESTED,
                    "accepted_at": None, "verified_at": None, "failure": None,
                    "action": task.action.model_copy(update={"application_id": None}),
                }) for task in plan.tasks
            ]}, deep=True)
        if self.application_resolver is not None:
            tasks = []
            for task in plan.tasks:
                if task.state == PlanNodeState.UNGROUNDED:
                    tasks.append(task)
                    continue
                application_id = task.action.application_id
                resolved = self.application_resolver(
                    session_id,
                    country_id,
                    task.action.action_type,
                    plan.role,
                    dict(task.action.arguments),
                )
                if application_id and application_id != resolved:
                    raise ValueError("Plan Application differs from the current compiled owner")
                application_id = resolved
                action = task.action.model_copy(update={"application_id": application_id}, deep=True)
                if self.action_preparer is not None:
                    action = self.action_preparer(session_id, country_id, action)
                tasks.append(
                    task.model_copy(
                        update={
                            "action": action
                        },
                        deep=True,
                    )
                )
            plan = plan.model_copy(update={"tasks": tasks}, deep=True)
        return plan

    def persist(self, session_id: str, country_id: str, plan: StructuredPlan,
                *, current_date: GameDate | str) -> dict[str, Any]:
        plan = self.prepare(session_id, country_id, plan)
        self.store.replace_plan(
            session_id,
            country_id,
            plan,
            current_date=GameDate.parse(current_date),
            advisory=self.read_only_planning,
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
        if self.read_only_planning:
            self.store.invalidate_advisory_plans(session_id, country_id)
            return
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
