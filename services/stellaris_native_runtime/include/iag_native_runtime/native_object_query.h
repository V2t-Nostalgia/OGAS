#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <optional>
#include <vector>

#include "iag_native_runtime/state_query.h"

namespace iag::native_runtime {
class GameApi;
struct RecoveredSdk;

struct NativeObjectQuery {
  std::string native_type;
  std::uint32_t reference = UINT32_MAX;
  std::string operation;
  std::string accessor;
  std::uint32_t max_bytes = 0;
};

[[nodiscard]] bool ValidNativeObjectQuery(const NativeObjectQuery& query) noexcept;
[[nodiscard]] std::optional<std::vector<NativeObjectQuery>> ParseNativeObjectBatch(
    std::string_view selectors, std::uint32_t max_bytes_per_object);
[[nodiscard]] bool NativeObjectQueriesAvailable(const GameApi& game, const RecoveredSdk& sdk) noexcept;
// Called only on the existing game-thread lane inside an authorized frozen session.
// References are resolved afresh; no caller-supplied pointer or function address.
[[nodiscard]] StateQueryResult InspectNativeObject(
    const GameApi& game, const RecoveredSdk& sdk, const NativeObjectQuery& query);
}  // namespace iag::native_runtime
