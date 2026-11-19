#pragma once

#include <array>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <string_view>
#include <span>
#include <vector>

#include "iag_native_runtime/sdk_metadata.h"
#include "iag_native_runtime/state_query.h"

namespace iag::native_runtime {

class NativeCommandBuilder;

inline constexpr std::uint32_t kRecoveredConstraintCodecVersion = 2U;
inline constexpr std::array<std::string_view, 10> kRecoveredConstraintStorageKinds{{
    "ref", "i32", "i64", "u32", "bool", "definition_pointer", "string",
    "native_text_value", "game_date32", "reference_array"}};

struct RecoveredConstraintBinding {
  std::string field;
  std::string storage_kind;
  // Retain the exact wire value for single-use permit equality. Text is hex:
  // plus lowercase hexadecimal UTF-8 (empty allowed, no NUL, <=512 bytes).
  // Arrays are 1..16 unique comma-separated decimal generation-bearing IDs.
  // Decode only through the shared strict codec, including actor rechecks.
  std::string value;
};

struct RecoveredConstructorSelection {
  std::uintptr_t rva = 0U;
  std::string profile_sha256;
  std::string parameter_map_sha256;
};
[[nodiscard]] std::optional<RecoveredConstructorSelection> ParseRecoveredConstructorSelection(
    std::string_view selector);

// Research inputs are semantic field names and typed values, never offsets or
// pointers. All fields are rechecked against the active generated SDK on Idle.
// game_date32 is limited to the same paused date as expected_date. Native
// IsValid of these inputs does not establish their producer relationships.
struct RecoveredConstraintCandidate {
  std::uint64_t expected_world = 0U;
  std::uint32_t expected_date = 0U;
  std::string identity;
  std::string sdk_fingerprint;
  std::vector<RecoveredConstraintBinding> bindings;
  std::uint64_t expected_instance = 0U;
  std::optional<RecoveredConstructorSelection> constructor{};
};

[[nodiscard]] std::optional<RecoveredConstraintCandidate> ParseRecoveredConstraintCandidate(
    std::span<const std::string> fields);
[[nodiscard]] std::optional<std::vector<std::uint32_t>> DecodeRecoveredReferenceIds(
    std::string_view wire);
[[nodiscard]] std::optional<std::string> DecodeRecoveredConstraintText(std::string_view wire);

struct RecoveredProbeFrame {
  std::uint64_t expected_world = 0U;
  std::uint32_t expected_date = 0U;
  std::string sdk_fingerprint;
  std::uint64_t expected_instance = 0U;
};
[[nodiscard]] std::optional<RecoveredProbeFrame> ParseRecoveredProbeFrame(
    std::span<const std::string> fields);

struct RecoveredProbeOptions {
  std::optional<std::uint32_t> country_id;
  std::optional<std::uint32_t> leader_id;
  std::uint32_t candidate_index = 0U;
  bool run_game_update = false;
  bool native_domain = false;
  const RecoveredConstraintCandidate* constraint_candidate = nullptr;
  // Absent for every validation request. Research submission supplies a
  // session/effect-gated ownership transfer after the shared native IsValid.
  std::function<bool(NativeCommandBuilder&, std::uint32_t, std::string_view, std::string&)> transfer_validated{};
  // Explicit, non-submitting Writer/Reader comparison only. Does not select a
  // production construction backend or admit an unproven parameter source.
  bool serialization_roundtrip = false;
  // Independent native Writer receipt, filled by the ownership-transfer lane.
  const std::string* submission_writer = nullptr;
  bool typed_constructor_probe = false;
  std::uintptr_t typed_constructor_rva = 0U;
  const RecoveredProbeFrame* expected_frame = nullptr;
  std::optional<std::array<std::uint32_t, 2>> native_movement_target{};
  std::optional<std::array<std::uint32_t, 3>> native_fleet_order_target{};
};

// Bounded research mapping, not an Action descriptor. Runs on the existing
// CGameIdler request lane and never transfers command ownership to the session.
[[nodiscard]] StateQueryResult ProbeRecoveredCommand(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    const RecoveredProbeOptions& options);
[[nodiscard]] std::string DescribeRecoveredCommands(
    const RecoveredSdk& sdk, std::uint32_t process_id = 0U,
    std::uint64_t instance_id = 0U, const GameApi* game = nullptr);

// Read-only current inputs, not a command construction or an authority grant.
// Uses the same SDK-bound member/lookup recipe as guarded validation and Post.
[[nodiscard]] StateQueryResult InspectRecoveredScopedIds(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    std::string_view field_name, std::uint32_t country, std::size_t response_budget,
    std::uint32_t time_budget_us);

// Research uses the existing Idle thread without advancing simulation;
// production Prepare/Post/Verify retain their original update gate.
[[nodiscard]] constexpr bool ShouldDispatchPending(
    bool run_game_update, bool recovered_probe) noexcept {
  return run_game_update || recovered_probe;
}

}  // namespace iag::native_runtime
