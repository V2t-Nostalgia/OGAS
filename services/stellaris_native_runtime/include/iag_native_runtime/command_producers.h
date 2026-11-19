#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "iag_native_runtime/sdk_metadata.h"

namespace iag::native_runtime {
[[nodiscard]] bool NativeMovementTargetAvailable(const class GameApi&, const struct RecoveredSdk&);

class GameApi;
class NativeCommandBuilder;
struct RecoveredConstraintCandidate;

// Addressable native selector positions, not a per-request scan budget.
inline constexpr std::uint32_t kNativeProducerIndexLimit = 16384U * 4096U;

inline constexpr std::array<std::string_view, 8> kNativeObjectCountryTypes = {
    "CFleet", "CShip", "CLeader", "CArmy", "CPopFaction", "CPlanet", "CColony", "CStarbase"};
inline constexpr std::array<std::string_view, 4> kNativeObjectRoleTypes = {
    "CFleet.controlled", "CFleet.owned", "CShip.controlled", "CShip.owned"};

// Game-thread-local correlated inputs. Native pointers never leave this scope
// or become model-facing targets. These providers do not score AI decisions.
struct NativeProducerCandidate {
  std::string source;
  std::string identity;
  std::string definition_key;
  std::string reason;
  std::uint32_t country_id = UINT32_MAX;
  std::uint32_t colony_id = UINT32_MAX;
  std::uint32_t zone_id = UINT32_MAX;
  std::uint32_t fleet_id = UINT32_MAX;
  std::uint32_t destination_id = UINT32_MAX;
  std::optional<std::uint32_t> fleet_order_mode;
  std::uint32_t source_megastructure_id = UINT32_MAX;
  std::array<std::int64_t, 3> coordinate{};
  bool randomized = false;
  std::size_t candidate_count = 0;
  std::size_t query_calls = 0;
  bool truncated = false;
  std::optional<bool> native_rule_valid;
  const void* definition = nullptr;
  const void* colony = nullptr;
  const void* zone = nullptr;
};

[[nodiscard]] std::vector<std::string_view> NativeProducerCommands(
    const GameApi& game, const RecoveredSdk& sdk);
// Observes the exact-build native pause state; unknown never authorizes a probe.
[[nodiscard]] std::optional<bool> NativeProducerFixturePaused(const GameApi& game);
// Resolve the execution Country from a current typed object. Unknown types or
// changed exact-build query signatures never yield an actor.
[[nodiscard]] std::optional<std::uint32_t> NativeObjectCountryRef(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view type,
    std::uint32_t identity);
[[nodiscard]] std::optional<std::uint32_t> NativeObjectRoleCountryRef(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view type,
    std::uint32_t identity, std::string_view role);
[[nodiscard]] bool NativeRoleActorMatches(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    const RecoveredConstraintCandidate& candidate, std::string_view selector, std::uint32_t country);
[[nodiscard]] NativeProducerCandidate ResolveNativeProducerCandidate(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    std::uint32_t country_id, std::uint32_t candidate_index);
// Exact semantic target; no enumeration index or caller-supplied coordinates.
[[nodiscard]] std::optional<std::array<std::uint32_t, 2>> ParseNativeMovementSelector(std::string_view value);
[[nodiscard]] NativeProducerCandidate ResolveNativeMovementTarget(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    std::uint32_t country_id, const std::array<std::uint32_t, 2>& target);
// Mode 0 is an active jump-drive order, mode 1 an active catapult order.
[[nodiscard]] bool NativeFleetOrderAvailable(const GameApi&, const RecoveredSdk&);
[[nodiscard]] std::optional<std::array<std::uint32_t, 3>> ParseNativeFleetOrderSelector(std::string_view value);
[[nodiscard]] NativeProducerCandidate ResolveNativeFleetOrderTarget(
    const GameApi&, const RecoveredSdk&, const RecoveredCommand&, std::uint32_t country,
    const std::array<std::uint32_t, 3>& target);
[[nodiscard]] bool PopulateNativeFleetOrder(
    const GameApi&, const RecoveredSdk&, const NativeProducerCandidate&, NativeCommandBuilder&, std::string& error);
[[nodiscard]] bool PopulateNativeProducerCandidate(
    const GameApi& game, const RecoveredSdk& sdk,
    const NativeProducerCandidate& candidate, NativeCommandBuilder& builder,
    std::string& error);

}  // namespace iag::native_runtime
