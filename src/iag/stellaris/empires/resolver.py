"""Resolve configured empires to country IDs in a generated day-0 save.

Every configured empire must match exactly one country and every matched
country exactly one configured empire. Any miss or collision fails the whole
resolution and no mapping is produced; there is no fallback to slot order,
country ID order or random choice.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from iag.stellaris.state.state_index import WorldStateIndex

from .fingerprint import (
    CountryProfile,
    Drift,
    SlotRole,
    compare,
    extract_country_profiles,
)
from .models import ConfiguredCampaignSpec

BINDINGS_SCHEMA_VERSION = "ogas.configured_empire_bindings.v1"


@dataclass(frozen=True)
class SaveIdentity:
    """The opening save the mapping is bound to."""

    path: str
    sha256: str
    version: str
    date: str
    world_sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "sha256": self.sha256, "version": self.version,
                "date": self.date, "world_sha256": self.world_sha256}


@dataclass(frozen=True)
class EmpireBinding:
    spec_id: str
    design_key: str
    slot_role: SlotRole
    country_id: int
    status: str
    drifts: tuple[Drift, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"spec_id": self.spec_id, "design_key": self.design_key,
                "slot_role": self.slot_role, "country_id": self.country_id,
                "status": self.status, "drifts": [d.as_dict() for d in self.drifts]}


@dataclass(frozen=True)
class ResolutionFailure:
    spec_id: str
    code: str
    message: str
    candidate_country_ids: tuple[int, ...] = ()
    closest_country_id: int | None = None
    closest_mismatches: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"spec_id": self.spec_id, "code": self.code, "message": self.message,
                "candidate_country_ids": list(self.candidate_country_ids),
                "closest_country_id": self.closest_country_id,
                "closest_mismatches": list(self.closest_mismatches)}


@dataclass(frozen=True)
class EmpireResolution:
    campaign_id: str
    campaign_sha256: str
    save: SaveIdentity
    player_country_ids: tuple[int, ...]
    default_country_ids: tuple[int, ...]
    bindings: tuple[EmpireBinding, ...]
    failures: tuple[ResolutionFailure, ...]

    @property
    def ok(self) -> bool:
        return not self.failures

    @property
    def spec_to_country(self) -> Mapping[str, int]:
        return MappingProxyType({b.spec_id: b.country_id for b in self.bindings})

    def as_dict(self) -> dict[str, Any]:
        bound = {b.country_id for b in self.bindings}
        return {
            "schema_version": BINDINGS_SCHEMA_VERSION,
            "ok": self.ok,
            "campaign_id": self.campaign_id,
            "campaign_sha256": self.campaign_sha256,
            "save": self.save.as_dict(),
            "player_country_ids": list(self.player_country_ids),
            "default_country_ids": list(self.default_country_ids),
            "spec_to_country": dict(self.spec_to_country),
            "bindings": [b.as_dict() for b in self.bindings],
            "unconfigured_default_country_ids": [
                c for c in self.default_country_ids if c not in bound],
            "failures": [f.as_dict() for f in self.failures],
        }


class EmpireResolutionError(RuntimeError):
    def __init__(self, resolution: EmpireResolution) -> None:
        self.resolution = resolution
        super().__init__("Configured empire resolution failed: " + "; ".join(
            f"{f.spec_id}: {f.code} ({f.message})" for f in resolution.failures))


def _header(gamestate: str, key: str) -> str:
    for line in gamestate.split("\n", 16)[:16]:
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip('"')
    raise ValueError(f"Save gamestate has no {key} header")


def _world_sha256(index: WorldStateIndex, version: str) -> str:
    """Content identity of the generated world, independent of the file bytes."""
    seed = next((line for line in index.text.split("\n")
                 if line.startswith("random_seed=")), None)
    if seed is None:
        raise ValueError("Save gamestate has no random_seed")
    payload = json.dumps({"version": version, "random_seed": seed,
                          "galaxy": index.section("galaxy")}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def resolve_campaign(campaign: ConfiguredCampaignSpec, save_path: str | Path) -> EmpireResolution:
    path = Path(save_path).resolve(strict=True)
    raw = path.read_bytes()
    with zipfile.ZipFile(path) as archive:
        gamestate = archive.read("gamestate").decode("utf-8")
    index = WorldStateIndex(gamestate)
    version = _header(gamestate, "version")
    save = SaveIdentity(str(path), hashlib.sha256(raw).hexdigest(), version,
                        _header(gamestate, "date"), _world_sha256(index, version))
    players, countries = extract_country_profiles(index)
    return match_profiles(campaign, save, players, countries)


def match_profiles(campaign: ConfiguredCampaignSpec, save: SaveIdentity,
                   players: tuple[int, ...],
                   countries: tuple[CountryProfile, ...]) -> EmpireResolution:
    matches: dict[str, list[tuple[CountryProfile, tuple[Drift, ...]]]] = {}
    closest: dict[str, tuple[int | None, tuple[str, ...]]] = {}
    claimants: dict[int, list[str]] = {}
    for spec in campaign.empires:
        role = campaign.slot_role(spec.spec_id)
        matches[spec.spec_id] = []
        best: tuple[int | None, tuple[str, ...]] = (None, ())
        for country in countries:
            mismatches, drifts = compare(spec, role, country)
            if not mismatches:
                matches[spec.spec_id].append((country, drifts))
                claimants.setdefault(country.country_id, []).append(spec.spec_id)
            elif best[0] is None or len(mismatches) < len(best[1]):
                best = (country.country_id, mismatches)
        closest[spec.spec_id] = best

    bindings: list[EmpireBinding] = []
    failures: list[ResolutionFailure] = []
    for spec in campaign.empires:
        found = matches[spec.spec_id]
        if not found:
            country_id, mismatches = closest[spec.spec_id]
            failures.append(ResolutionFailure(
                spec.spec_id, "not_spawned",
                f"No country in the save carries design {spec.key!r} ({spec.name!r}); "
                "the engine skipped or truncated it",
                closest_country_id=country_id, closest_mismatches=mismatches))
            continue
        if len(found) > 1:
            failures.append(ResolutionFailure(
                spec.spec_id, "ambiguous_countries",
                f"Design {spec.key!r} matches {len(found)} countries",
                candidate_country_ids=tuple(c.country_id for c, _ in found)))
            continue
        country, drifts = found[0]
        if len(claimants[country.country_id]) > 1:
            failures.append(ResolutionFailure(
                spec.spec_id, "fingerprint_collision",
                f"Country {country.country_id} matches designs "
                f"{claimants[country.country_id]}",
                candidate_country_ids=(country.country_id,)))
            continue
        bindings.append(EmpireBinding(
            spec.spec_id, spec.key, campaign.slot_role(spec.spec_id), country.country_id,
            "matched_with_drift" if drifts else "matched", drifts))

    return EmpireResolution(
        campaign_id=campaign.campaign_id,
        campaign_sha256=campaign.sha256(),
        save=save,
        player_country_ids=players,
        default_country_ids=tuple(c.country_id for c in countries),
        bindings=() if failures else tuple(bindings),
        failures=tuple(failures),
    )
