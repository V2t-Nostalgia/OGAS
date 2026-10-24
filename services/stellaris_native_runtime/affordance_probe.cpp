#include "iag_native_runtime/affordance_probe.h"

#include <chrono>
#include <cstring>
#include <sstream>

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/native_reason.h"

namespace iag::native_runtime {
namespace {
constexpr char kBuild[] = "121ecb516cbc5f1d39917fbcc36620534384e2c2";

template <typename T>
T Read(const void* value, std::size_t offset) {
  T result{};
  std::memcpy(&result, static_cast<const unsigned char*>(value)+offset, sizeof(T));
  return result;
}

const RecoveredField* UniqueField(
    const RecoveredCommand& metadata, std::string_view storage, std::string_view type,
    std::size_t width) {
  const RecoveredField* result = nullptr;
  for (const auto& field : metadata.fields) {
    if (field.storage_kind != storage ||
        (storage == "ref" ? field.reference_type : field.native_type) != type) continue;
    if (result || field.width != width || field.offset < 28U || field.offset > metadata.size ||
        width > metadata.size-field.offset) return nullptr;
    result = &field;
  }
  return result;
}

bool ExactPrefix(const GameApi& game, std::uintptr_t rva, std::string_view hex) {
  const auto* code = reinterpret_cast<const unsigned char*>(game.Address(rva));
  if (hex.empty() || hex.size()%2U || !game.IsTextPointer(code) ||
      !game.IsTextPointer(code+hex.size()/2U-1U)) return false;
  const auto nibble = [](char c) { return c <= '9' ? c-'0' : c-'a'+10; };
  for (std::size_t i = 0; i < hex.size()/2U; ++i)
    if (code[i] != (nibble(hex[2U*i])<<4U | nibble(hex[2U*i+1U]))) return false;
  return true;
}

std::string HexText(std::string_view text) {
  constexpr char digits[] = "0123456789abcdef";
  std::string result;
  for (const unsigned char byte : text) {
    result += digits[byte>>4U];
    result += digits[byte&15U];
  }
  return result;
}

std::string Gap(std::string_view reason) {
  return "{\"status\":\"unavailable\",\"reason\":\""+std::string(reason)+
      "\",\"called\":false,\"submitted\":false}";
}
}  // namespace

bool IsQualifiedAffordanceFamily(std::string_view family) noexcept {
  return family == "economy_can_buy" || family == "tradition_is_possible";
}

bool QualifiedAffordanceLayout(const RecoveredCommand& metadata, std::string_view family) noexcept {
  const bool economy = family == "economy_can_buy" && metadata.class_name == "CMarketBuyResourceCommand";
  const bool tradition = family == "tradition_is_possible" && metadata.class_name == "CCountryActivateTraditionCommand";
  return (economy || tradition) &&
      UniqueField(metadata,"ref","CCountry",4U) &&
      UniqueField(metadata,"definition_pointer",economy ? "CStrategicResource" : "CTraditionType",8U);
}

std::string ProbeQualifiedAffordance(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& metadata,
    const void* reader, std::uint32_t country, std::string_view family) {
  if (game.profile().platform_id != std::string_view{"linux-x86_64"} ||
      game.profile().build_id != std::string_view{kBuild} || sdk.build_id != kBuild ||
      !reader || !QualifiedAffordanceLayout(metadata,family)) return Gap("qualified_family_layout_required");
  if (Read<std::uintptr_t>(reader,0U) != game.Address(metadata.vtable_rva)) return Gap("reader_vtable_changed");
  const bool economy = family == "economy_can_buy";
  const auto type = economy ? "CStrategicResource" : "CTraditionType";
  const auto* actor_field = UniqueField(metadata,"ref","CCountry",4U);
  const auto* definition_field = UniqueField(metadata,"definition_pointer",type,8U);
  if (Read<std::uint32_t>(reader,actor_field->offset) != country) return Gap("reader_actor_country_mismatch");
  const void* actor = nullptr;
  for (const auto& db : sdk.object_databases) {
    if (db.class_name != "CCountry") continue;
    const auto* value = game.ResolvePdxObject({db.database_rva,db.null_rva,db.id_offset},country);
    if (!value || (actor && actor != value)) return Gap("current_country_reference_unresolved");
    actor = value;
  }
  if (!actor || game.CountryId(actor) != country) return Gap("current_country_reference_unresolved");
  const auto* subject = Read<const void*>(reader,definition_field->offset);
  const auto key = NativeCommandBuilder::DefinitionKeyForObject(game,sdk,type,subject);
  if (key.empty()) return Gap("current_definition_membership_unresolved");
  // Signatures, receiver recovery and call arguments are in the exact ELF
  // two-family-call-abi evidence. No UI receiver or EventScope is constructed.
  const std::uintptr_t rva = economy ? 0x24edb00U : 0x20f04c0U;
  const auto prefix = economy ? "55415741564154534883ec704989d44989f74989fe488b5f20488b034889dfff5010" :
      "554157415641554154534883ec684989d64989f74889fb488b07ff501084c00f84b2";
  if (!ExactPrefix(game,rva,prefix)) return Gap("qualified_predicate_signature_mismatch");
  const void* receiver = subject;
  const void* argument = actor;
  if (economy) {
    if (!ExactPrefix(game,0x23443d0U,
        "534889fb488bbf502a00004881c3502a0000488b07ff9088000000488d0dae933e0384c0480f45cb488b015bc3"))
      return Gap("economy_getter_signature_mismatch");
    receiver = game.FunctionAt<const void* (*)(const void*)>(0x23443d0U)(actor);
    if (!receiver || Read<const void*>(receiver,0x10U) != actor) return Gap("economy_country_backlink_mismatch");
    argument = subject;
  }
  NativeReason reason(game);
  if (!reason.get()) return Gap("native_reason_lifecycle_unavailable");
  const auto begin = std::chrono::steady_clock::now();
  const bool value = game.FunctionAt<bool (*)(const void*,const void*,void*)>(rva)(receiver,argument,reason.get());
  const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-begin).count();
  std::ostringstream out;
  out << "{\"status\":\"observed\",\"called\":true,\"family\":\"" << family
      << "\",\"predicate_rva\":" << rva << ",\"country_id\":" << country
      << ",\"subject_key_hex\":\"" << HexText(key) << "\",\"result\":" << (value ? "true" : "false")
      << ",\"native_reason_utf8_hex\":\"" << HexText(reason.text()) << "\",\"predicate_ns\":" << elapsed
      << ",\"actor_field_offset\":" << actor_field->offset << ",\"subject_field_offset\":" << definition_field->offset
      << ",\"source\":\"current_reader_fields_and_typed_databases\",\"submitted\":false}";
  return out.str();
}
}  // namespace iag::native_runtime
