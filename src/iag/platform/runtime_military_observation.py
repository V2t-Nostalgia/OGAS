"""Stage-0 military facts from qualified Native reads, with dated save fallback.

No memory layouts, pause acquisition, save capture, retries or parallel store.
The platform owns admission and the existing replay sink.
"""

from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import copy
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from iag.stellaris.execution.native_object_state import NativeMemberDecoder, decode_native_members
from iag.stellaris.execution.native_windows import WINDOWS_PLATFORM

FRAME_KEYS = (
    "build_id",
    "sdk_fingerprint",
    "world_identity",
    "instance_id",
    "country_id",
    "player_country_id",
    "game_date",
    "native_game_date",
    "paused",
    "authorized",
    "single_player",
)


def frame_identity(frame: Mapping) -> dict:
    """Whitelist identities only; never persist a session token."""
    identity = {key: frame.get(key) for key in FRAME_KEYS}
    if frame.get("single_player") is False:
        guard = frame.get("multiplayer_guard") or {}
        identity["multiplayer_guard"] = {key: guard.get(key) for key in (
            "schema", "installed", "sticky_locked", "write_allowed", "room_state", "room_reason",
            "live_player_country_id", "session_server_type", "room_route", "room_generation", "room_sequence")}
    return identity


def _admit(frame: Mapping, country: int) -> None:
    if (
        frame.get("authorized") is not True
        or not player_session(frame)
    ):
        raise ValueError("runtime_military_authorized_single_player_required")
    if frame.get("country_id") != country or frame.get("player_country_id") is None:
        raise ValueError("runtime_military_actor_mismatch")
    if any(frame.get(key) is None for key in FRAME_KEYS):
        raise ValueError("runtime_military_frame_incomplete")


def _members(entries: list) -> dict:
    """Only labelled SDK members can become semantic facts."""
    result = {}
    for item in entries:
        name = (item.get("key") or {}).get("name")
        if not name:
            continue
        value = item["value"]
        kind = value["kind"]
        if kind == "scope":
            result[name] = _members(value["entries"])
        elif kind == "integer_bits":
            result[name] = value["value_uint"]
        elif kind in {"boolean", "float32"}:
            result[name] = value["value"]
        elif kind == "token" and value.get("name"):
            result[name] = value["name"]
        elif kind == "string_bytes" and value.get("text") is not None:
            result[name] = value["text"]
    return result


@lru_cache(maxsize=2)
def windows_fleet_decoder(path: Path, build_id: str, fingerprint: str) -> NativeMemberDecoder:
    """Use the exact package's token registry, never the command-name projection."""
    if not path.is_file():
        raise ValueError("runtime_military_serialization_sdk_missing")
    sdk = json.loads(path.read_bytes())
    if not isinstance(sdk, dict) or (sdk.get("build_id"), sdk.get("platform")) != (build_id, WINDOWS_PLATFORM):
        raise ValueError("runtime_military_serialization_sdk_mismatch")
    decoder = NativeMemberDecoder.from_sdk(sdk)
    # The release ships the token registry alone. Its pinned digest also covers
    # the original catalog fingerprint used by the runtime.
    if decoder.sdk_fingerprint == "9bffcf42558f4757fa169f6bacf501f87544b97f42f9072d2d5e15edefc6e665":
        decoder = replace(decoder, sdk_fingerprint=sdk["sdk_fingerprint"])
    if decoder.sdk_fingerprint != fingerprint:
        raise ValueError("runtime_military_serialization_sdk_mismatch")
    return decoder


def read_native_fleets(
    client,
    *,
    catalog,
    context: Mapping,
    frame: Mapping,
    fleet_ids: tuple[int, ...],
    sdk: Mapping,
    serialization_sdk: Path | None = None,
) -> dict:
    """One existing frozen object batch; capability/profile gates stay intact."""
    identity = frame_identity(frame)
    try:
        _admit(frame, frame["country_id"])
        if (
            catalog.build_id != frame["build_id"]
            or catalog.sdk_fingerprint != frame["sdk_fingerprint"]
            or catalog.instance_id != frame["instance_id"]
        ):
            raise ValueError("runtime_military_catalog_frame_mismatch")
        if "CFleet" not in catalog.native_object_query_types:
            raise ValueError(
                "runtime_military_reader_missing_CFleet_serialization_export"
            )
        if not fleet_ids:
            return {
                "status": "native_observation",
                "frame": identity,
                "fleets": [],
                "evidence": {},
            }
        decoder = (windows_fleet_decoder(serialization_sdk, frame["build_id"], frame["sdk_fingerprint"])
                   if serialization_sdk is not None else sdk)
        client.bind_native_read(
            request_id="military-read-grant-" + uuid.uuid4().hex,
            country_id=frame["country_id"],
            controller_country_id=frame["player_country_id"],
            catalog=catalog,
            expected_world=frame["world_identity"],
            expected_date=frame["native_game_date"],
            token=context["token"],
        )
        is_paused = bool(frame.get("paused"))
        batch = client.inspect_native_objects(
            request_id="military-read-" + uuid.uuid4().hex,
            country_id=frame["country_id"],
            catalog=catalog,
            expected_world=frame["world_identity"],
            expected_date=frame["native_game_date"],
            token=context["token"],
            objects=tuple(("CFleet", value) for value in fleet_ids),
            max_bytes_per_object=min(8192, catalog.native_object_query_max_bytes),
            output_mode="full",
            frozen=is_paused,
            authorization="read_only",
            time_budget_us=(
                catalog.native_object_frozen_time_budget_us
                if is_paused
                else catalog.native_object_time_budget_us
            ),
        )
        if (
            batch.completed_count != len(fleet_ids)
            or batch.world_identity != frame["world_identity"]
            or batch.instance_id != frame["instance_id"]
            or batch.actor_country_id != frame["country_id"]
            or (is_paused and batch.game_date != frame["native_game_date"])
            or batch.sdk_fingerprint != frame["sdk_fingerprint"]
        ):
            return {
                "status": "unavailable",
                "reason": "runtime_military_read_incomplete_or_frame_changed",
                "frame": identity,
                "fleets": [],
                "evidence": {"batch_progress": {
                    "stop_reason": batch.stop_reason, "requested": len(fleet_ids),
                    "completed": batch.completed_count, "elapsed_ns": batch.elapsed_ns,
                    "time_budget_us": batch.time_budget_us,
                }},
            }
        rows = []
        for state in batch.objects:
            decoded = decode_native_members(state, decoder)
            fields = _members(decoded["content"][0]["members"])
            getters = {g.accessor: g.value for g in state.qualified_accessors}
            movement = fields.get("movement_manager", {})
            origin = movement.get("coordinate", {}).get("origin")
            if "owner_ref" not in getters or origin is None or "state" not in movement:
                raise ValueError(
                    "runtime_military_reader_missing_owner_origin_or_movement_state"
                )
            target = movement.get("target", {}).get("coordinate", {}).get("origin")
            row = {
                "fleet_id": state.reference,
                "owner_country_id": getters["owner_ref"],
                "movement": {
                    "current_system_id": None if origin == 0xFFFFFFFF else origin,
                    "target_system_id": None
                    if target in (None, 0xFFFFFFFF)
                    else target,
                    "state": movement["state"],
                },
            }
            if fields.get("ship_class"):
                row["ship_class"] = fields["ship_class"]
            rows.append(row)
        if {r["fleet_id"] for r in rows} != set(fleet_ids):
            raise ValueError("runtime_military_fleet_identity_mismatch")
        return {
            "status": "native_observation",
            "frame": identity,
            "fleets": rows,
            "evidence": {"native_batch": batch.model_dump(mode="json")},
        }
    except (ValueError, KeyError, OSError, RuntimeError) as error:
        return {
            "status": "unavailable",
            "reason": str(error),
            "frame": identity,
            "fleets": [],
        }


def observe_runtime_military(
    saved_observation: Mapping,
    *,
    frame: Mapping,
    read_fleets: Callable[[tuple[int, ...]], Mapping] | None,
    sink: Callable[[Mapping], None],
) -> dict:
    """Merge facts, label every field's source/time, and use the caller's sink."""
    result = copy.deepcopy(dict(saved_observation))
    domain = result.setdefault("domains", {}).setdefault("military", {})
    identity = frame_identity(frame)
    prior_source = result.get("saved_source") or domain.get("saved_source") or {}
    saved = {
        "source": "save",
        "snapshot_id": prior_source.get("snapshot_id", result.get("snapshot_id")),
        "game_date": prior_source.get(
            "game_date", domain.get("game_date", result.get("game_date"))
        ),
    }
    facts = {}
    for fleet in domain.get("fleets", []):
        facts[str(fleet["fleet_id"])] = {
            key: dict(saved) for key in fleet if key != "fleet_id"
        }
    status = {
        "status": "unavailable",
        "reason": "runtime_military_reader_unavailable",
        "frame": identity,
        "saved_source": saved,
    }
    read = None
    try:
        _admit(frame, int(result["country_id"]))
        result["game_date"] = frame["game_date"]
        result["source"] = "runtime_military_observation"
        result["runtime_frame"] = identity
        current_sources = result.setdefault("fact_sources", {})
        for key in (
            "game_date",
            "paused",
            "country_id",
            "player_country_id",
            "world_identity",
            "instance_id",
        ):
            result[key] = frame[key]
            current_sources[key] = {
                "source": "native_runtime",
                "game_date": frame["game_date"],
                "native_game_date": frame["native_game_date"],
                "build_id": frame["build_id"],
            }
        if read_fleets is None:
            raise ValueError("runtime_military_reader_unavailable")
        ids = tuple(f["fleet_id"] for f in domain.get("fleets", []))
        read = read_fleets(ids)
        if read.get("status") != "native_observation":
            raise ValueError(
                str(read.get("reason") or "runtime_military_reader_unavailable")
            )
        if read.get("frame") != identity:
            raise ValueError("runtime_military_reader_frame_mismatch")
        rows = {r["fleet_id"]: r for r in read["fleets"]}
        if set(rows) != set(ids):
            raise ValueError("runtime_military_fleet_identity_mismatch")
        for fleet in domain.get("fleets", []):
            row = rows[fleet["fleet_id"]]
            if row.get("owner_country_id") != frame["country_id"]:
                raise ValueError("runtime_military_fleet_actor_mismatch")
            if any(
                key not in row.get("movement", {})
                for key in ("current_system_id", "target_system_id", "state")
            ):
                raise ValueError("runtime_military_reader_missing_movement_fields")
        for fleet in domain.get("fleets", []):
            row = rows[fleet["fleet_id"]]
            for key in ("owner_country_id", "movement", "ship_class"):
                if key in row:
                    fleet[key] = copy.deepcopy(row[key])
                    facts[str(fleet["fleet_id"])][key] = {
                        "source": "native_runtime",
                        "game_date": frame["game_date"],
                        "native_game_date": frame["native_game_date"],
                        "build_id": frame["build_id"],
                        "world_identity": frame["world_identity"],
                        "instance_id": frame["instance_id"],
                    }
        status.update(status="native_observation", reason=None)
    except (ValueError, KeyError, OSError, RuntimeError) as error:
        status["reason"] = str(error)
    domain["fact_sources"] = facts
    domain["runtime_observation"] = status
    sink(
        {
            "schema": "ogas.runtime_military_observation.v1",
            "observation": copy.deepcopy(result),
            "native_read": copy.deepcopy(read),
        }
    )
    return result


def fleet_quote_source(observation: Mapping) -> dict:
    domain = observation["domains"]["military"]
    runtime = domain.get("runtime_observation", {})
    return {
        "game_date": observation.get("game_date"),
        "save_sha256": observation.get("snapshot_id"),
        "profiles": {
            "fleets": domain.get("fleets", []),
            "systems": domain.get("systems", []),
        },
        "runtime_observation": runtime,
        "fact_sources": domain.get("fact_sources", {}),
    }
