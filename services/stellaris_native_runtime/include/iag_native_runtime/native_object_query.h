#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <optional>
#include <vector>

#include "iag_native_runtime/state_query.h"
#include "iag_native_runtime/command_body_scope.h"

namespace iag::native_runtime {
class GameApi;
struct RecoveredSdk;

struct NativeObjectQuery {
  std::string native_type;
  std::uint32_t reference = UINT32_MAX;
  std::string operation;
  std::string accessor;
  std::uint32_t max_bytes = 0;
  std::string mode = "hash";
  std::vector<CBinPath> paths{};
  bool require_frozen_date = true;
  std::uint32_t response_budget = 2U*1024U*1024U;
  std::uint32_t time_budget_us = 8000U;
  std::vector<std::string> parameter_selectors{};
};
inline constexpr std::uint32_t kNativeObjectResponseBudget = 2U*1024U*1024U;
inline constexpr std::uint32_t kNativeObjectDataBudget = 524288U;
inline constexpr std::uint32_t kNativeObjectTimeBudgetUs = 8000U;
// Explicit frozen snapshot reads may exceed the default drain slice. A native
// Country Writer alone measures >20ms; do not silently merge separate Idle ticks.
inline constexpr std::uint32_t kNativeObjectFrozenTimeBudgetUs = 2'000'000U;

[[nodiscard]] bool ValidNativeObjectQuery(const NativeObjectQuery& query) noexcept;
[[nodiscard]] bool NativeObjectQueryRequiresResearch(const NativeObjectQuery& query) noexcept;
[[nodiscard]] std::vector<std::string_view> NativeObjectQueryTypes();
[[nodiscard]] std::vector<std::string_view> NativeObjectRootQueryTypes();
[[nodiscard]] std::string NativeParameterSelectorProfilesJson();
[[nodiscard]] std::optional<std::vector<CBinPath>> ParseNativeObjectPaths(std::string_view paths);
[[nodiscard]] std::optional<std::vector<NativeObjectQuery>> ParseNativeObjectBatch(
    std::string_view selectors, std::uint32_t max_bytes_per_object, std::string_view mode = "hash");
[[nodiscard]] bool NativeObjectQueriesAvailable(const GameApi& game, const RecoveredSdk& sdk) noexcept;
// Used only after the typed resolver rejected a member of a read-only batch.
[[nodiscard]] std::string NativeObjectUnresolvedJson(
    const NativeObjectQuery& query, std::string_view sdk_fingerprint, std::uint32_t actor,
    std::uint64_t world, std::uint64_t instance, std::uint32_t date, std::uint64_t tick, bool read_only);
// Called only on the existing game-thread lane inside an authorized session.
// References are resolved afresh; no caller-supplied pointer or function address.
[[nodiscard]] StateQueryResult InspectNativeObject(
    const GameApi& game, const RecoveredSdk& sdk, const NativeObjectQuery& query);
}  // namespace iag::native_runtime
