#pragma once

#include <cstdint>
#include <optional>
#include <string_view>
#include "iag_native_runtime/state_query.h"

namespace iag::native_runtime {
class GameApi;
struct RecoveredSdk;
[[nodiscard]] bool NativeNavigationAvailable(const GameApi&, const RecoveredSdk&);
// Only a current full System reference is accepted, never a pointer or index.
[[nodiscard]] std::optional<std::uint32_t> ParseNavigationTarget(std::string_view value);
[[nodiscard]] StateQueryResult InspectNativeNavigation(
    const GameApi&, const RecoveredSdk&, std::uint32_t actor,
    std::uint32_t fleet, std::uint32_t destination);
}
