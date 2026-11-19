"""Reject retired decision identities; migration is an explicit offline operation."""

from __future__ import annotations

import json
from collections.abc import Mapping

RETIRED_APPLICATION = "research_strategy"
RETIRED_CONFIG = frozenset({"research_decision_mode", "research_priorities"})
RETIRED_PLANNING_ROLE = "coordinator"


def require_current_config(value: Mapping) -> None:
    if RETIRED_PLANNING_ROLE in value or RETIRED_PLANNING_ROLE in value.get(
        "roles", {}
    ):
        raise ValueError(
            "Coordinator was removed; run the explicit coordinator retirement migration."
        )
    if RETIRED_PLANNING_ROLE in value.get("application_model_bindings", {}):
        raise ValueError(
            "Retired Coordinator model binding requires explicit migration."
        )
    if RETIRED_CONFIG.intersection(value) or "research" in value.get("roles", {}):
        raise ValueError(
            "Retired research decision configuration; run the explicit research ownership migration."
        )
    if RETIRED_APPLICATION in value.get("application_model_bindings", {}):
        raise ValueError(
            "Retired research model binding; migrate configuration before startup."
        )
    for owner in value.get("native_capability_assignments", {}).values():
        require_current_application(owner)
    for profile in value.get("application_model_profiles", []):
        require_current_application(profile.get("application_id"))
        require_current_application(profile.get("inherit_model_from_application_id"))


def require_current_application(application_id: str | None) -> None:
    if application_id == RETIRED_PLANNING_ROLE:
        raise ValueError(
            "Coordinator is not an Application or decision owner; explicit migration required."
        )
    if application_id == RETIRED_APPLICATION:
        raise ValueError(
            "Research is owned by economy_governance; retired Application identities require offline migration."
        )


def require_current_database(connection) -> None:
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    for table in ("current_plans", "schedule", "intents", "corrections"):
        if (
            table in tables
            and connection.execute(
                f"SELECT 1 FROM {table} WHERE role='coordinator' LIMIT 1"
            ).fetchone()
        ):
            raise ValueError(
                "Retired Coordinator plan ownership requires explicit migration; no department is inferred."
            )
        if (
            table in tables
            and connection.execute(
                f"SELECT 1 FROM {table} WHERE role='research' LIMIT 1"
            ).fetchone()
        ):
            raise ValueError(
                "Research ownership migration required before opening this database."
            )
    for table, field in (("current_plans", "plan_json"), ("schedule", "action_json")):
        if table in tables:
            for row in connection.execute(f"SELECT {field} FROM {table}"):
                _require_current_contract(json.loads(row[0]))
    if "harness_state" in tables:
        for row in connection.execute("SELECT key,value_json FROM harness_state"):
            value = json.loads(row[1])
            if isinstance(value, dict):
                if (
                    row[0] == "context.role_summaries.v2"
                    and RETIRED_PLANNING_ROLE in value
                ):
                    raise ValueError(
                        "Coordinator summary requires explicit archival migration."
                    )
                if row[0] == "context.role_summaries.v2" and "research" in value:
                    raise ValueError("Research summary ownership migration required.")
                if (
                    RETIRED_CONFIG.intersection(value)
                    or RETIRED_PLANNING_ROLE in value
                    or RETIRED_PLANNING_ROLE in value.get("roles", {})
                ):
                    require_current_config(value)
    if (
        "messages" in tables
        and connection.execute(
            "SELECT 1 FROM messages WHERE role='coordinator' LIMIT 1"
        ).fetchone()
    ):
        raise ValueError(
            "Retired Coordinator conversation requires explicit archival migration."
        )
    if "settings" in tables:
        for row in connection.execute(
            "SELECT value FROM settings WHERE namespace LIKE 'config/%'"
        ):
            require_current_config(json.loads(row[0]))
    if "state" in tables:
        for key, encoded in connection.execute("SELECT key,value_json FROM state"):
            if key.endswith(
                (":" + RETIRED_PLANNING_ROLE, "." + RETIRED_PLANNING_ROLE)
            ) or (
                key == "native_capability_permissions"
                and RETIRED_PLANNING_ROLE in json.loads(encoded)
            ):
                raise ValueError(
                    "Coordinator-owned state requires explicit ownership review."
                )
            if key.endswith((":" + RETIRED_APPLICATION, "." + RETIRED_APPLICATION)):
                raise ValueError("Research conversation ownership migration required.")
            if (
                key == "native_capability_permissions"
                and RETIRED_APPLICATION in json.loads(encoded)
            ):
                raise ValueError("Research permission ownership migration required.")


def _require_current_contract(value) -> None:
    if isinstance(value, dict):
        if value.get("role") == RETIRED_PLANNING_ROLE:
            raise ValueError(
                "Retired Coordinator plan requires explicit ownership resolution."
            )
        require_current_application(value.get("application_id"))
        for item in value.values():
            _require_current_contract(item)
    elif isinstance(value, list):
        for item in value:
            _require_current_contract(item)
