"""Desired favorite-job removal using the actual player command's toggle protocol."""
from __future__ import annotations
from typing import Annotated
from types import SimpleNamespace
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.department_action_facts import owned_colony_planet
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")]


class PlayerParameterFavoriteTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    colony_id: Ref
    job_type: Key
    enabled: bool | None = None

    def model_dump(self, **kwargs):
        kwargs.setdefault("exclude_none", True)
        return super().model_dump(**kwargs)


def target_data(target):
    return PlayerParameterFavoriteTargetT378.model_validate(target).model_dump(mode="json")


def removal(target):
    return target.get("enabled") is False


def parameters(action):
    if action != "prioritize_job":
        raise ValueError("favorite_parameter_action_unsupported")
    return (
        NativeRuntimeParameter(name="colony_id", parameter_type="uint32", required=True,
                               minimum=0, maximum=0xFFFFFFFE, description="Owned colony"),
        NativeRuntimeParameter(name="job_type", parameter_type="string", required=True,
                               maximum_length=160, description="Job type to prioritize"),
        NativeRuntimeParameter(name="enabled", parameter_type="boolean", required=False,
                               description="False removes this currently favored job"),
    )


def measure(index, owner, target):
    carrier = owned_colony_planet(index, owner, target["colony_id"])
    if carrier is None:
        return None
    colony = dict(parse_clausewitz(index.numeric_map("colony")[target["colony_id"]]))
    entries = [{"category": k, "job_type": v} for k, v in colony.get("favorite_jobs", ())]
    return {"planet_id": carrier[0], "colony_id": target["colony_id"], "favorite_jobs": entries}


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    from .candidate_filters import SCAN_ROW_CAP, validate_where
    if action != "prioritize_job" or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP:
        raise ValueError("favorite_removal_candidate_request_unsupported")
    if target is not None:
        target = target_data(target)
    where = validate_where(SimpleNamespace(target_model=PlayerParameterFavoriteTargetT378), where)
    where = dict(where or {})
    if not removal(target or where):
        from . import job_governance as legacy
        result = legacy.candidates(action, saved, limit=limit,
            target={k: v for k, v in (target or {}).items() if k != "enabled"} if target else None,
            lots=lots, definition_key=definition_key,
            where={k: v for k, v in where.items() if k != "enabled"}, resource_key=resource_key)
        if (target or where).get("enabled") is True:
            result = {**result, "candidates": [
                {**row, "parameters": {**row["parameters"], "enabled": True}}
                for row in result["candidates"]]}
        return result
    if lots != 1 or resource_key is not None:
        raise ValueError("favorite_removal_candidate_request_unsupported")
    rows = []
    if saved.same_version:
        for colony in sorted(saved.snapshot.index.numeric_map("colony")):
            if target and target["colony_id"] != colony:
                continue
            state = measure(saved.snapshot.index, saved.actor, {"colony_id": colony})
            if state is None:
                continue
            for entry in state["favorite_jobs"]:
                probe = {"colony_id": colony, "job_type": entry["job_type"], "enabled": False}
                if ((target is not None and target != probe)
                        or (definition_key is not None and definition_key != probe["job_type"])
                        or any(probe.get(k) != v for k, v in where.items())):
                    continue
                rows.append({"parameters": probe, "evidence": {
                    "source": "actual_owned_colony_favorite_jobs",
                    "category": entry["category"], "planet_id": state["planet_id"],
                    "native_protocol": "same_job_definition_toggle_remove",
                    "current_native_validation_required": True}})
                if len(rows) > limit:
                    return {"candidates": rows[:limit], "truncated": True}
    return {"candidates": rows, "truncated": False}


def bindings(action, target, owner, index, catalog=None):
    target = target_data(target)
    if not removal(target):
        from . import job_governance as legacy
        return legacy.bindings(action, {k: v for k, v in target.items() if k != "enabled"},
                               owner, index, catalog=catalog)
    state = measure(index, owner, target)
    if state is None or not any(r["job_type"] == target["job_type"] for r in state["favorite_jobs"]):
        raise ValueError("favorite_removal_requires_actual_current_favorite")
    return (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
        NativeProbeBinding(field="colony", storage_kind="ref", reference_type="CColony", value=target["colony_id"]),
        NativeProbeBinding(field="job", storage_kind="definition_pointer", reference_type="",
                           value=0, text_value=target["job_type"]),
    )


def basis(action, target, owner, saved, **proof):
    target = target_data(target)
    if not removal(target):
        from . import job_governance as legacy
        return legacy.basis(action, {k: v for k, v in target.items() if k != "enabled"},
                            owner, saved, **proof)
    bindings(action, target, owner, saved.snapshot.index)
    return {**proof, "owner": owner, "target": target,
            "before": measure(saved.snapshot.index, owner, target)}


def read_effect(action, target, owner, save, posted):
    target = target_data(target)
    if not removal(target):
        from . import job_governance as legacy
        result = legacy.read_effect(action, {k: v for k, v in target.items() if k != "enabled"},
                                    owner, save, posted)
        return {**result, "expected": target}
    from .save_reconciliation import _evidence
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    after = measure(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target)
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verified = None
    if (proof.get("owner") == owner and proof.get("target") == target and before is not None
            and after is not None and before["planet_id"] == after["planet_id"]
            and all(dates) and dates[1] >= dates[0]
            and any(r["job_type"] == target["job_type"] for r in before["favorite_jobs"])
            and not any(r["job_type"] == target["job_type"] for r in after["favorite_jobs"])):
        verified = True
    return _evidence(save, posted, target, {"before": before, "after": after}, verified,
                     "favorite_job_removed" if verified else "favorite_job_removal_unconfirmed")
