"""Installed Windows adapter packages and their exact game identities."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462

LOADER_EXE = "iag_stellaris_native_runtime_loader.exe"
RUNTIME_DLL = "iag_stellaris_native_runtime.dll"
PE_MANIFEST = "native_pe_manifest.json"
EDITION_RECORD = "edition.json"
TOOL_MANIFEST = "native_tool_manifest.json"
ARTIFACTS = {"manifest": PE_MANIFEST, "runtime_dll": RUNTIME_DLL, "loader": LOADER_EXE}
PROFILE_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,127}")
SHA256 = re.compile(r"[0-9a-f]{64}")
STATUSES = {"adaptation_baseline", "edition"}

EVIDENCE_LEVELS = {"test_instance", "user_desktop"}
WINDOWS_462_PROFILE = "stellaris-4.6.2-windows-steam-27144646"
WINDOWS_462_BATCH02 = "windows_462_batch02"
WINDOWS_462_RELEASE = "windows_462_v060"
# Pin the 160 actions, game identity, runtime hashes and original evidence levels together.
WINDOWS_462_RELEASE_SHA256 = "e498791540e3c2eaff064945383ede264636628f30d86f39a9bb81b173607df2"
WINDOWS_462_COUNTRY_ALERTS_SHA256 = "e3b4e1ceb3de44f07b8ae2757fc69e53a02719b70d12cec3d96decd94cae62cd"
WINDOWS_462_BATCH02_ACTIONS = frozenset("""
    start_research build_building move_fleet build_district set_starbase_building enable_edict
    disable_edict set_empire_policy activate_ascension_perk build_zone set_starbase_module
    assign_special_project resettle_population start_special_project clear_blocker
    research_anomaly excavate_archaeological_site reinforce_selected_fleet repair_fleet
    return_fleet_to_base upgrade_fleet demolish_building stop_research set_system_restriction
    create_fleet_template copy_fleet_template destroy_fleet_template build_mining_station
    build_research_station set_colony_designation select_event_option
    respond_to_diplomatic_action vote_on_diplomatic_action cast_galactic_vote
    set_galactic_proposal_stance withdraw_galactic_proposal assign_diplomatic_leader
    propose_diplomatic_action create_federation join_federation invite_to_federation
    kick_from_federation propose_galactic_resolution prioritize_job change_job_workforce_limit
    recruit_army cancel_army_recruitment change_job_automated_workforce_limit
    assign_council_leader assign_fleet_commander assign_governor assign_scientist
    dismiss_civilian_leader dismiss_commander hire_commander hire_official hire_scientist
    join_galactic_community leave_galactic_community change_federation_association
    change_diplomatic_relationship track_first_contact pin_first_contact track_event_chain
    pin_event_chain add_system_claim remove_system_claim establish_spy_network
    gather_spy_network_information end_diplomatic_agreement cancel_construction
""".split())
WINDOWS_460_PROFILE = "stellaris-4.6.0-windows-steam-26639410"
WINDOWS_454_PROFILE = "stellaris-4.5.4-windows-steam-26557690"
WINDOWS_460_DESKTOP_PAYLOAD = {
    "runtime_dll": "c2c10618b7381dd641e4d0869da8984561fb5db52e4e5894b9c03f32808be960",
    "loader": "5edd6fa147f363357507687f2de2406ad7a54d6c90fafadb7a7cf40162a2ada8",
}
WINDOWS_460_R13_DESKTOP_PAYLOAD = {
    "runtime_dll": "d4b3734fff902a65f747156a61e30e269db58a4cc5b0d5a3da5c8ac4db6cb8e6",
    "loader": "40be2932850de0d64b09f94f3dfe9cce4fb934d8c60399213d0f45136f3634d4",
}
WINDOWS_460_R13_DESKTOP_ACCEPTANCE = "windows_460_r13_single_player_manual"
WINDOWS_460_R25_DESKTOP_PAYLOAD = {
    "runtime_dll": "1c2f398d0b608521787d91402911f00ebf32099a4048abc0c5a6c1e8b4edfdd3",
    "loader": "dd8d875699fcaacdaaa2ab87d277e6cf949a7e4760c3c4cdde108f1dc914aa67",
}
WINDOWS_460_R25_DESKTOP_ACCEPTANCE = "windows_460_r25_single_player_manual"
WINDOWS_460_STAGE_A_DESKTOP_ACCEPTANCE = "windows_460_stage_a_single_player_manual"
WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD = {
    "runtime_dll": "983cc79057f0d980d20909cba81fbe4f48b961bcabc822e323fa3109e35355df",
    "loader": "58e8605ff18d2925e4393a2817d66b740d905cb94199b8e32e963ca056bb4cd0",
}
WINDOWS_454_STAGE_A_PAYLOAD = {
    "runtime_dll": "f03ff12e8a7e435a77ae010e44b1a737fc1b62e475ec844a5f103e15bb9557d7",
    "loader": "0d8fa03698510cbe444efcdc7ec3d1d359e9d931e7cab39d0d5e5366631e4dad",
}


def matches_460_desktop_payload(profile, entries):
    return profile == WINDOWS_460_PROFILE and all(
        entries.get(role, {}).get("sha256") == digest
        for role, digest in WINDOWS_460_DESKTOP_PAYLOAD.items()
    )


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must be a JSON object")
    return value


def manifest_identity(manifest: dict) -> tuple[str, int, str]:
    profile = manifest.get("profile_id")
    binary = manifest.get("binary", {})
    size, digest = binary.get("size"), binary.get("sha256")
    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
            or manifest.get("platform") != "windows-x64"
            or not isinstance(profile, str) or not PROFILE_ID.fullmatch(profile)
            or type(size) is not int or size <= 0
            or not isinstance(digest, str) or not SHA256.fullmatch(digest)):
        raise ValueError("invalid Windows PE manifest identity")
    return profile, size, digest


def edition_identity(record: dict, manifest: dict) -> tuple[str, int, str]:
    profile, size, digest = manifest_identity(manifest)
    game = record.get("game", {})
    if (record.get("schema") != "ogas.edition.v1" or record.get("status") not in STATUSES
            or record.get("profile_id") != profile or game.get("profile_id") != profile
            or game.get("exe_size") != size or game.get("exe_sha256") != digest
            or game.get("pe_timestamp") != manifest["binary"].get("pe_timestamp")
            or not isinstance(game.get("version"), str) or not game["version"].strip()
            or not isinstance(game.get("steam_build"), str) or not game["steam_build"].strip()):
        raise ValueError("Edition and PE manifest identities disagree")
    return profile, size, digest


def supported_actions(record: dict) -> tuple[str, ...]:
    release = record.get("desktop_acceptance") == WINDOWS_462_RELEASE
    if release:
        payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        if hashlib.sha256(payload).hexdigest() not in (WINDOWS_462_RELEASE_SHA256, WINDOWS_462_COUNTRY_ALERTS_SHA256):
            raise ValueError("The Stellaris 4.6.2 release manifest differs from v0.6.0")
    actions = []
    evidence = {row["id"] for row in record["evidence"]}
    for feature in record["features"]:
        action, level, refs = feature["action"], feature["level"], feature["evidence"]
        if (not isinstance(action, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", action)
                or level not in EVIDENCE_LEVELS or not isinstance(refs, list) or not refs
                or not set(refs) <= evidence or (record["status"] == "edition" and not release and level != "user_desktop")):
            raise ValueError("invalid Edition feature or evidence")
        if action != "launch_and_observe":
            actions.append("build_building" if action == "build" else action)
    return tuple(dict.fromkeys(actions))


# Only the explicit acceptance build embeds a manifest in its frozen backend.
# A settings change, command-line flag or copied Edition cannot opt a release in.
ACCEPTANCE_BUILD = None


def candidate_actions(selected: dict | None) -> frozenset[str] | None:
    if not ACCEPTANCE_BUILD or not selected or selected.get("acceptance_candidate") != ACCEPTANCE_BUILD["build_id"]:
        return None
    return frozenset(ACCEPTANCE_BUILD["actions"]).intersection(selected["actions"])


@dataclass(frozen=True)
class EditionPackage:
    directory: Path
    profile_id: str
    game_size: int
    game_sha256: str
    record: dict
    actions: tuple[str, ...]

    def summary(self) -> dict:
        game = self.record["game"]
        entries = {row["role"]: row["sha256"] for row in self.record["package"]}
        candidate = ACCEPTANCE_BUILD
        if candidate and (self.game_sha256 != candidate["game_sha256"] or
                          self.profile_id != candidate["profile_id"] or entries != candidate["runtime"]):
            candidate = None
        payload = {role: entries.get(role) for role in WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD}
        seat_evidence = ("live" if self.profile_id == WINDOWS_460_PROFILE and payload == WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD
                         else "offline" if self.profile_id == WINDOWS_454_PROFILE and payload == WINDOWS_454_STAGE_A_PAYLOAD
                         else None)
        desktop_verified = {"build_building" if entry["action"] == "build" else entry["action"]
                            for entry in self.record["features"] if entry["level"] == "user_desktop"}
        actions = self.actions
        if candidate and self.record.get("acceptance_features"):
            # The installed Edition and non-candidate launches only see the formal list.
            additional = supported_actions({"features": self.record["acceptance_features"],
                                            "evidence": self.record["evidence"], "status": "adaptation_baseline"})
            actions += tuple(a for a in additional if a in candidate["actions"] and a not in self.actions)
        testing = self.record.get("testing_unpriced_actions")
        return {"profile_id": self.profile_id, "game_version": game["version"],
                **({"acceptance_candidate": candidate["build_id"]} if candidate else {}),
                "steam_build": game["steam_build"], "status": self.record["status"],
                "status_reason": self.record.get("status_reason"), "actions": list(actions),
                "action_labels": {action: {"en": descriptor.name_en, "zh-CN": descriptor.name_zh}
                                  for action in actions
                                  if (descriptor := PRODUCT_ACTIONS.get(action)) is not None},
                "desktop_verified_actions": [action for action in self.actions if action in desktop_verified],
                **({"testing_unpriced_actions": [action for action in self.actions if action in testing]}
                   if isinstance(testing, list) else {}),
                **({"seat_guard_verification": seat_evidence} if seat_evidence else {}),
                **({"desktop_acceptance": self.record["desktop_acceptance"]}
                   if self.record.get("desktop_acceptance") else {})}


def read_package(directory: Path) -> EditionPackage:
    edition = read_object(directory / EDITION_RECORD)
    manifest = read_object(directory / PE_MANIFEST)
    profile, size, digest = edition_identity(edition, manifest)
    if directory.name != profile:
        raise ValueError("package directory and manifest profile_id disagree")
    entries = {row["role"]: row for row in edition["package"]}
    for role, filename in ARTIFACTS.items():
        entry = entries.get(role, {})
        if entry.get("path") != filename or sha256(directory / filename) != entry.get("sha256"):
            raise ValueError(f"{filename} does not match the Edition hash")
    acceptance = edition.get("desktop_acceptance")
    if acceptance == WINDOWS_462_BATCH02 and (
        profile != WINDOWS_462_PROFILE or "sha256:" + digest != WINDOWS_462
        or edition["status"] != "edition" or set(supported_actions(edition)) != WINDOWS_462_BATCH02_ACTIONS
    ):
        raise ValueError("BATCH-02 requires the accepted 4.6.2 Edition and its exact desktop scope")
    desktop_payload = {
        "windows_460_single_player_manual": WINDOWS_460_DESKTOP_PAYLOAD,
        WINDOWS_460_R13_DESKTOP_ACCEPTANCE: WINDOWS_460_R13_DESKTOP_PAYLOAD,
        WINDOWS_460_R25_DESKTOP_ACCEPTANCE: WINDOWS_460_R25_DESKTOP_PAYLOAD,
        WINDOWS_460_STAGE_A_DESKTOP_ACCEPTANCE: WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD,
    }.get(acceptance)
    if desktop_payload and (profile != WINDOWS_460_PROFILE or any(
        entries[role]["sha256"] != digest for role, digest in desktop_payload.items()
    )):
        edition = {key: value for key, value in edition.items() if key != "desktop_acceptance"}
        edition.update(status="adaptation_baseline", status_reason="The staged payload has no matching desktop acceptance.",
                       features=[], evidence=[])
    return EditionPackage(directory, profile, size, digest, edition, supported_actions(edition))


def select_edition(game_exe: Path, root: Path):
    """Return the exact valid package, a loader for plain launch, and public evidence."""
    size, digest = game_exe.stat().st_size, sha256(game_exe)
    packages, invalid = [], []
    if root.is_dir():
        for directory in sorted(root.iterdir()):
            if not directory.is_dir():
                continue
            try:
                packages.append(read_package(directory))
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
                invalid.append({"profile_id": directory.name, "reason": str(error)})
    matches = [p for p in packages if (p.game_size, p.game_sha256) == (size, digest)]
    selected = matches[0] if len(matches) == 1 else None
    status = ("matched" if selected else "ambiguous" if matches else
              "no_match" if packages else "packages_unavailable")
    details = {"status": status, "game_size": size, "game_sha256": digest,
               "selected": selected.summary() if selected else None,
               "installed": [p.summary() for p in packages], "invalid": invalid}
    plain_loader = packages[0].directory / LOADER_EXE if status == "no_match" else None
    return selected, plain_loader, details
