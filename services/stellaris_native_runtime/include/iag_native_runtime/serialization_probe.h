#pragma once

#include <string>
#include <string_view>
#include <optional>
#include <vector>

namespace iag::native_runtime {
class GameApi;
class NativeCommandBuilder;
struct RecoveredSdk;

[[nodiscard]] std::optional<std::vector<unsigned char>> DecodeSerializedProbeBody(std::string_view hex);
[[nodiscard]] bool SerializedBodyResearchEnabled();
// Research only: Reader -> Writer -> optional IsValid -> native destruction.
// The caller must establish the exact paused single-player research grant.
// This function has no Post/Execute path and grants no capability grade.
[[nodiscard]] std::string ProbeNativeSerializedBody(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    std::string_view body_hex, bool check_validity);

// Non-submitting A/B experiment. Input is an already-owned Builder object,
// never caller-supplied binary data or a pointer from a previous capture.
[[nodiscard]] std::string ProbeNativeSerializationRoundtrip(
    const GameApi& game, const NativeCommandBuilder& source, bool parameters_valid);
}  // namespace iag::native_runtime
