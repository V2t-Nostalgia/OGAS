#include "iag_native_runtime/serialization_probe.h"

#include <array>
#include <cstdint>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <vector>

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/game_api.h"

namespace iag::native_runtime {
namespace {

struct Anchor { std::uintptr_t rva; const char* prefix; };
// Exact 4.5.2 ELF and CDummyServer::Post's stack-object call sequence.
// Evidence: serialization-4.5.2-20261022-01/{elf-inventory-55,abi-and-samples-56}.json.
constexpr Anchor kAnchors[] = {
    {0x421bc20, "488d05993f06014889070f57c00f114708"},
    {0x421bc90, "534889fb488d05253f0601488907c74714"},
    {0x4234990, "554157415641554154534883ec384589c6"},
    {0x4234a70, "415653504889fb488d0532571e01488907"},
    {0x42f0e40, "488d0539d21201488907c7470800000000"},
    {0x42f0e70, "488d0509d21201488907807f1900740f48"},
    {0x42f16c0, "415653504989d64889fbe821000000498b"},
    {0x3c9fe00, "5541574156534881eca805000089f24889"},
};

unsigned char Nibble(char c) {
  return static_cast<unsigned char>(c <= '9' ? c - '0' : c - 'a' + 10);
}

bool Exact(const GameApi& game) {
  if (game.profile().platform_id != std::string_view{"linux-x86_64"} ||
      game.profile().build_id != std::string_view{"121ecb516cbc5f1d39917fbcc36620534384e2c2"}) return false;
  for (const auto& anchor : kAnchors) {
    const auto* code = reinterpret_cast<const unsigned char*>(game.Address(anchor.rva));
    if (!game.IsTextPointer(code) || !game.IsTextPointer(code + 15U)) return false;
    for (std::size_t i = 0; i < 16U; ++i) {
      if (code[i] != static_cast<unsigned char>((Nibble(anchor.prefix[i*2U]) << 4U) |
                                                Nibble(anchor.prefix[i*2U+1U]))) return false;
    }
  }
  return true;
}

template <typename T>
T Read(const void* value, std::size_t offset) {
  T result{};
  std::memcpy(&result, static_cast<const unsigned char*>(value) + offset, sizeof(T));
  return result;
}

std::string Hex(const std::vector<unsigned char>& body) {
  constexpr char hex[] = "0123456789abcdef";
  std::string result;
  result.reserve(body.size()*2U);
  for (const auto byte : body) {
    result += hex[byte >> 4U];
    result += hex[byte & 15U];
  }
  return result;
}

class NativeWriter final {
 public:
  explicit NativeWriter(const GameApi& game) : game_(game) {
    game_.FunctionAt<void (*)(void*)>(0x421bc20)(blob_.data());
    blob_ready_ = true;
    try {
      game_.FunctionAt<void (*)(void*, void*, int, int, bool)>(0x4234990)(file_.data(), blob_.data(), 0, 1, false);
      file_ready_ = true;
      game_.FunctionAt<void (*)(void*, void*, bool)>(0x42f0e40)(writer_.data(), file_.data(), false);
      writer_ready_ = true;
    } catch (...) {
      Close();
      throw;
    }
  }
  ~NativeWriter() { Close(); }
  std::vector<unsigned char> Write(void* command, int token) {
    game_.FunctionAt<void (*)(void*, int, void*)>(0x42f16c0)(writer_.data(), token, command);
    // The caller owns CBlob; both native wrappers explicitly do not own it.
    game_.FunctionAt<void (*)(void*)>(0x42f0e70)(writer_.data());
    writer_ready_ = false;
    game_.FunctionAt<void (*)(void*)>(0x4234a70)(file_.data());
    file_ready_ = false;
    const auto* bytes = Read<const unsigned char*>(blob_.data(), 8U);
    const auto size = Read<std::int32_t>(blob_.data(), 0x14U);
    if (!bytes || size <= 0 || size > 8192) throw std::runtime_error("serialization_body_outside_budget");
    return {bytes, bytes + size};
  }
 private:
  void Close() {
    if (writer_ready_) game_.FunctionAt<void (*)(void*)>(0x42f0e70)(writer_.data());
    if (file_ready_) game_.FunctionAt<void (*)(void*)>(0x4234a70)(file_.data());
    if (blob_ready_) game_.FunctionAt<void (*)(void*)>(0x421bc90)(blob_.data());
    writer_ready_ = file_ready_ = blob_ready_ = false;
  }
  const GameApi& game_;
  // CDummyServer uses rsp+0x50, rsp+0x68 and rsp+0x08 respectively:
  // eight-byte alignment is sufficient for all three native wrappers.
  alignas(8) std::array<unsigned char, 0x18> blob_{};
  alignas(8) std::array<unsigned char, 0xa0> file_{};
  alignas(8) std::array<unsigned char, 0x48> writer_{};
  bool blob_ready_ = false, file_ready_ = false, writer_ready_ = false;
};

}  // namespace

std::string ProbeNativeSerializationRoundtrip(
    const GameApi& game, const NativeCommandBuilder& source, bool parameters_valid) {
  if (!Exact(game)) return "{\"status\":\"unavailable\",\"reason\":\"exact_serialization_anchors_required\"}";
  const auto& queries = game.profile().producer_queries;
  const auto* idler_global = reinterpret_cast<const void*>(game.Address(queries.current_in_game_idler));
  if (!queries.current_in_game_idler || !game.IsModulePointer(idler_global)) {
    return "{\"status\":\"unavailable\",\"reason\":\"single_player_identity_required\"}";
  }
  const auto* idler = Read<const void*>(idler_global, 0U);
  if (!idler || Read<std::uintptr_t>(idler, 0U) != game.Address(queries.in_game_idler_vtable) ||
      Read<unsigned char>(idler, 0x180U) != 0U) {
    return "{\"status\":\"unavailable\",\"reason\":\"single_player_identity_required\"}";
  }
  const auto& metadata = source.metadata();
  void* original = reinterpret_cast<void*>(source.evidence_identity());
  if (!source.owns_command() || Read<std::uintptr_t>(original, 0U) != game.Address(metadata.vtable_rva)) {
    throw std::runtime_error("serialization_source_type_changed");
  }
  const auto token = game.FunctionAt<int (*)(const void*)>(metadata.token_getter_rva)(original);
  if (token != static_cast<int>(metadata.token)) throw std::runtime_error("serialization_source_token_changed");
  const auto body = NativeWriter(game).Write(original, token);
  void* decoded = game.FunctionAt<void* (*)(const unsigned char*, unsigned int)>(0x3c9fe00)(
      body.data(), static_cast<unsigned int>(body.size()));
  if (!decoded) return "{\"status\":\"reader_returned_null\",\"submitted\":false}";
  const auto deleter = [&game](void* value) { game.DestroyCommand(value); };
  std::unique_ptr<void, decltype(deleter)> owner(decoded, deleter);
  if (Read<std::uintptr_t>(decoded, 0U) != game.Address(metadata.vtable_rva)) {
    throw std::runtime_error("serialization_decoded_type_mismatch");
  }
  const auto repeated = NativeWriter(game).Write(decoded, token);
  // Never call a validator on an unpopulated factory default merely to collect
  // a true/false. Complex defaults may require non-null semantic references.
  const std::string valid = parameters_valid ? (game.IsCommandValid(decoded) ? "true" : "false") : "null";
  owner.reset();
  return "{\"status\":\"roundtrip_complete\",\"native_writer_body_hex\":\"" + Hex(body) +
      "\",\"reserialized_body_hex\":\"" + Hex(repeated) + "\",\"bytes_equal\":" +
      (body == repeated ? "true" : "false") + ",\"decoded_type_matches\":true,\"destroyed\":true," +
      "\"native_is_valid\":" + valid + ",\"submitted\":false,\"effects_verified\":false}";
}
}  // namespace iag::native_runtime
