#pragma once

#include <string>

namespace iag::native_runtime {
class GameApi;
class NativeCommandBuilder;

// Non-submitting A/B experiment. Input is an already-owned Builder object,
// never caller-supplied binary data or a pointer from a previous capture.
[[nodiscard]] std::string ProbeNativeSerializationRoundtrip(
    const GameApi& game, const NativeCommandBuilder& source, bool parameters_valid);
}  // namespace iag::native_runtime
