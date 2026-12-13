"""Exact semantic binding for the clear-blocker buildable producer.

SPDX-FileCopyrightText: 2026 Nostalgia and Imperial Auto Governor contributors
SPDX-License-Identifier: GPL-3.0-only
Adapted from OGAS actions-player@ce35867402487b45414d959ab629845a5017946d,
src/iag/stellaris/execution/blocker_native_bindings.py. No engine offsets live here.
"""
from pydantic import ConfigDict, Field

from iag.core.contracts import FrozenContract
from .native_runtime import NativeProbeBinding


class ClearBlockerTarget(FrozenContract):
    """Field contract inherited by the parent's SemanticTarget registration."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    deposit_id: int = Field(ge=0, lt=0xFFFFFFFF)


def bindings(action, target, owner, index, catalog=None):
    from .blocker_actions import ACTION, measure

    if action != ACTION:
        raise ValueError("Unsupported blocker action")
    target = ClearBlockerTarget.model_validate(target).model_dump(mode="json")
    before = measure(action, target, owner, index)
    if before is None or not before["deposit_present"]:
        raise ValueError("Blocker deposit is absent from the exact owned colony or queue")
    if before["pending_target_items"]:
        raise ValueError("This exact blocker is already queued")
    selector = f"clear_blocker.{target['colony_id']}.{target['deposit_id']}.{before['queue']}.none"
    return (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
        NativeProbeBinding(field="queue", storage_kind="ref", reference_type="CConstructionQueue", value=before["queue"]),
        NativeProbeBinding(field="buildable", storage_kind="buildable_producer", reference_type="CBuildable",
                           value=0, text_value=selector),
    )
