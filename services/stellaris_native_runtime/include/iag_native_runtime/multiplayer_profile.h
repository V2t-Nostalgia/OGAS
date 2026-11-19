#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace iag::native_runtime {
struct MultiplayerHookAnchor {
  std::uintptr_t rva;
  std::array<unsigned char, 17> bytes;
  std::size_t size;
};
struct MultiplayerBuildProfile {
  std::string_view build_id;
  std::uintptr_t lobby_state, idler_slot, idler_vtable, current_idler_slot;
  // Host, direct join, connection, hotjoin reopen, hotjoin player, lobby setter,
  // multiplayer setter, matchmaking target. Setter prefixes include verified
  // padding, not the next function's code.
  std::array<MultiplayerHookAnchor, 8> hooks;
};
const MultiplayerBuildProfile* MultiplayerProfile(std::string_view build_id) noexcept;
}  // namespace iag::native_runtime
