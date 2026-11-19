#pragma once

#include <cstdint>
#include <string>

namespace iag::native_runtime {
class GameApi;

// Runtime-owned admission, not a model tool or an alternative command queue.
bool InstallActorControl(const GameApi& game) noexcept;
std::uint64_t ActorControlWorldGeneration() noexcept;
bool ClaimActorControl(const GameApi& game, const void* actor, std::uint32_t country,
                       std::uint64_t world, std::uint64_t instance, std::string& error);
bool ReleaseActorControl(const GameApi& game, std::uint32_t country,
                         std::uint64_t world, std::uint64_t instance, std::string& error);
bool ActorControlAllowsSubmission(const GameApi& game, std::uint32_t country,
                                  std::uint64_t world, std::uint64_t instance, std::string& error);
std::string ActorControlStatus(const GameApi& game, std::uint32_t country,
                               std::uint64_t world, std::uint64_t instance);
}  // namespace iag::native_runtime
