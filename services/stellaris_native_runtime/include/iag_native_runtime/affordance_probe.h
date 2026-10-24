#pragma once

#include <cstdint>
#include <string>
#include <string_view>

#include "iag_native_runtime/sdk_metadata.h"

namespace iag::native_runtime {
class GameApi;

[[nodiscard]] bool IsQualifiedAffordanceFamily(std::string_view family) noexcept;
[[nodiscard]] bool QualifiedAffordanceLayout(
    const RecoveredCommand& metadata, std::string_view family) noexcept;

// Two staged diagnostic families only. The caller owns a checked Reader copy
// and holds the existing frozen single-player research grant. Never submits.
[[nodiscard]] std::string ProbeQualifiedAffordance(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& metadata,
    const void* reader, std::uint32_t country, std::string_view family);
}  // namespace iag::native_runtime
