#include "iag_native_runtime/sdk_probe.h"

#include <algorithm>
#include <chrono>
#include <charconv>
#include <cstring>
#include <exception>
#include <map>
#include <optional>
#include <sstream>
#include <vector>

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/command_producers.h"
#include "iag_native_runtime/native_navigation.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/serialization_probe.h"
#include "iag_native_runtime/native_object_query.h"
#include "iag_native_runtime/typed_constructor.h"

namespace iag::native_runtime {
namespace {

constexpr std::size_t kScanLimit = 16384U;
constexpr std::size_t kCandidateLimit = 16U;
using Clock = std::chrono::steady_clock;

template <typename T>
std::optional<T> Number(std::string_view value) {
  T result{};
  const auto parsed = std::from_chars(value.data(), value.data() + value.size(), result);
  if (value.empty() || parsed.ec != std::errc{} || parsed.ptr != value.data() + value.size()) return std::nullopt;
  return result;
}

bool ConstraintToken(std::string_view value, std::size_t maximum) {
  return !value.empty() && value.size() <= maximum && std::all_of(value.begin(), value.end(), [](char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
        c == '_' || c == '.' || c == ':' || c == '-';
  });
}

bool ImmediateMarketQuantity(const GameApi& game, const RecoveredCommand& command,
                             const RecoveredField& field, std::int64_t value) {
  const auto& market = game.profile().market_trade;
  const bool buy = command.name == "market_buy_resource_command" &&
      command.class_name == "CMarketBuyResourceCommand";
  const bool sell = command.name == "market_sell_resource_command" &&
      command.class_name == "CMarketSellResourceCommand";
  if ((!buy && !sell) || value <= 0 || value > INT32_MAX ||
      field.name != "multiplier" || field.storage_kind != "i32" ||
      field.offset != 0x38U || field.width != 4U || !field.native_type.empty() ||
      market.command_size != 0x40U || command.size != market.command_size) return false;
  const auto constructor = buy ? market.construct_buy_command : market.construct_sell_command;
  const auto predicate = buy ? market.validate_buy_command : market.validate_sell_command;
  if (!constructor || !predicate || command.is_valid_rva != predicate) return false;
  // The qualified Linux constructor copies STradeData then stores its signed
  // integer argument. Factory's default 1 is a sample, not an enum domain.
  // Keep the same positive-int contract as the existing market Action; the
  // current native predicate still decides affordability and trade legality.
  constexpr unsigned char tail[] = {0x0f,0x10,0x46,0x08,0x0f,0x11,0x47,0x28,
                                    0x89,0x57,0x38,0xc3};
  const auto* address = reinterpret_cast<const unsigned char*>(game.Address(constructor + 0x36U));
  return game.profile().platform_id == std::string_view{"linux-x86_64"} &&
      game.IsTextPointer(address) && game.IsTextPointer(address + sizeof(tail) - 1U) &&
      std::memcmp(address, tail, sizeof(tail)) == 0;
}

bool ValidUtf8Text(std::string_view text) {
  for (std::size_t i = 0; i < text.size();) {
    const auto lead = static_cast<unsigned char>(text[i++]);
    if (lead == 0U) return false;
    if (lead < 0x80U) continue;
    const std::size_t count = lead >= 0xc2U && lead <= 0xdfU ? 1U :
        lead >= 0xe0U && lead <= 0xefU ? 2U : lead >= 0xf0U && lead <= 0xf4U ? 3U : 0U;
    if (count == 0U || count > text.size() - i) return false;
    std::uint32_t point = lead & (count == 1U ? 0x1fU : count == 2U ? 0x0fU : 0x07U);
    for (std::size_t n = 0; n < count; ++n) {
      const auto next = static_cast<unsigned char>(text[i++]);
      if ((next & 0xc0U) != 0x80U) return false;
      point = (point << 6U) | (next & 0x3fU);
    }
    const std::uint32_t minimum = count == 1U ? 0x80U : count == 2U ? 0x800U : 0x10000U;
    if (point < minimum || point > 0x10ffffU || (point >= 0xd800U && point <= 0xdfffU)) return false;
  }
  return true;
}

std::optional<std::string> ConstraintText(std::string_view wire) {
  if (!wire.starts_with("hex:")) return std::nullopt;
  wire.remove_prefix(4U);
  if (wire.size() % 2U != 0U || wire.size() / 2U > NativeCommandBuilder::kMaximumTextBytes) return std::nullopt;
  const auto digit = [](char c) -> int {
    return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
  };
  std::string text;
  text.reserve(wire.size() / 2U);
  for (std::size_t i = 0; i < wire.size(); i += 2U) {
    const int high = digit(wire[i]), low = digit(wire[i + 1U]);
    if (high < 0 || low < 0) return std::nullopt;
    text += static_cast<char>((high << 4) | low);
  }
  return ValidUtf8Text(text) ? std::optional<std::string>{std::move(text)} : std::nullopt;
}

std::optional<std::vector<std::uint32_t>> ConstraintReferences(std::string_view wire) {
  std::vector<std::uint32_t> ids;
  while (!wire.empty()) {
    if (ids.size() == NativeCommandBuilder::kMaximumReferenceCount) return std::nullopt;
    const auto end = wire.find(',');
    const auto value = wire.substr(0U, end);
    const auto id = Number<std::uint32_t>(value);
    if (!id || *id == UINT32_MAX || value != std::to_string(*id) ||
        std::find(ids.begin(), ids.end(), *id) != ids.end()) return std::nullopt;
    ids.push_back(*id);
    if (end == std::string_view::npos) return ids;
    wire.remove_prefix(end + 1U);
  }
  return std::nullopt;  // Empty lists and trailing separators are not supported.
}

bool ConstraintValueSupported(std::string_view kind, std::string_view value) {
  if (kind == "string" || kind == "native_text_value") return ConstraintText(value).has_value();
  if (kind == "reference_array") return ConstraintReferences(value).has_value();
  if (kind == "definition_pointer") return ConstraintToken(value, 128U);
  if (kind == "i64") return Number<std::int64_t>(value).has_value();
  if (kind == "i32") return Number<std::int32_t>(value).has_value();
  if (kind == "bool") {
    const auto number = Number<std::uint32_t>(value);
    return number && *number <= 1U;
  }
  if (kind == "ref" || kind == "u32" || kind == "game_date32") {
    const auto number = Number<std::uint32_t>(value);
    return number && (kind != "ref" || *number != UINT32_MAX);
  }
  return false;
}

template <typename T>
T Read(const void* object, std::size_t offset) {
  T value{};
  std::memcpy(&value, static_cast<const unsigned char*>(object) + offset, sizeof(T));
  return value;
}

std::string Quote(std::string_view value) {
  std::string result = "\"";
  constexpr char hex[] = "0123456789abcdef";
  for (const unsigned char c : value) {
    if (c < 0x20U) {
      result += "\\u00";
      result += hex[c >> 4U];
      result += hex[c & 0x0fU];
    } else {
      if (c == '"' || c == '\\') result += '\\';
      result += static_cast<char>(c);
    }
  }
  return result + '"';
}

std::optional<ObjectDatabaseProfile> DatabaseFor(
    const BuildProfile& p, const RecoveredSdk& sdk, std::string_view type) {
  for (const auto& db : sdk.object_databases) {
    if (db.class_name == type) return ObjectDatabaseProfile{db.database_rva, db.null_rva, db.id_offset};
  }
  ObjectDatabaseProfile db{};
  if (type == "CCountry") db = p.diplomatic_action.countries;
  else if (type == "CFleet") db = p.move_fleet.fleets;
  else if (type == "CGalacticObject") db = p.move_fleet.galactic_objects;
  else if (type == "CLeader") db = p.leader_commands.leaders;
  else if (type == "CResolution") db = p.galactic_community_commands.resolutions;
  else if (type == "CWar") db = p.diplomatic_action.wars;
  else if (type == "CSpecies") db = p.species_rights_commands.species;
  else if (type == "CSituation") db = p.situation_espionage_commands.situations;
  else if (type == "CSpyNetwork") db = p.situation_espionage_commands.spy_networks;
  else if (type == "CEspionageOperation") db = p.situation_espionage_commands.espionage_operations;
  if (db.database_instance == 0U || db.null_object_instance == 0U) return std::nullopt;
  return db;
}

struct Candidates {
  std::vector<std::uint32_t> ids;
  bool truncated = false;
  std::size_t member_count = 0U;
  std::size_t scanned_members = 0U;
  bool unresolved_members = false;
};

const RecoveredScopedIdBinding* ScopedBindingFor(
    const RecoveredSdk& sdk, const RecoveredCommand& command, const RecoveredField& field) {
  const RecoveredScopedIdBinding* result = nullptr;
  if (field.storage_kind != "u32" || field.width != 4U || !field.writable) return nullptr;
  for (const auto& binding : sdk.scoped_id_bindings) {
    if (binding.command_class != command.class_name || binding.field_offset != field.offset) continue;
    if (result != nullptr) return nullptr;
    const auto country = std::find_if(command.fields.begin(), command.fields.end(), [&](const auto& f) {
      return f.offset == binding.country_field_offset && f.storage_kind == "ref" &&
          f.reference_type == "CCountry" && f.width == 4U && f.writable;
    });
    if (country == command.fields.end() || binding.country_field_offset == field.offset) return nullptr;
    result = &binding;
  }
  return result;
}

Candidates EnumerateScoped(
    const GameApi& game, const RecoveredScopedIdBinding& binding, const void* country,
    std::size_t& lookup_calls, std::string& error,
    std::optional<std::uint32_t> required_id = std::nullopt,
    std::size_t result_limit = kCandidateLimit,
    Clock::time_point deadline = Clock::time_point::max()) {
  constexpr std::size_t kMemberScanLimit = 256U;
  Candidates result;
  const auto global = [&](std::uintptr_t rva) -> const void* {
    if (rva == 0U || !game.IsModulePointer(reinterpret_cast<const void*>(game.Address(rva))) ||
        !game.IsModulePointer(reinterpret_cast<const void*>(game.Address(rva) + sizeof(void*) - 1U))) {
      error = "scoped_global_outside_module";
      return nullptr;
    }
    return Read<const void*>(reinterpret_cast<const void*>(game.Address(rva)), 0U);
  };
  if (country == nullptr || binding.lookup_rva == 0U ||
      !game.IsTextPointer(reinterpret_cast<const void*>(game.Address(binding.lookup_rva))) ||
      (binding.kind != ScopedIdKind::member_u32 && binding.kind != ScopedIdKind::member_u16 &&
       binding.kind != ScopedIdKind::definition_index) ||
      binding.data_offset > 65535U || binding.count_offset > 65535U || binding.member_offset > 65535U) {
    error = "scoped_recipe_or_resolver_invalid";
    return result;
  }
  const void* null_object = global(binding.null_rva);
  if (!error.empty()) return result;
  const auto count = Read<std::int32_t>(country, binding.count_offset);
  const auto* objects = Read<const unsigned char*>(country, binding.data_offset);
  if (count < 0 || count > 1000000 || (count != 0 && objects == nullptr)) {
    error = "scoped_array_bounds_invalid";
    return result;
  }
  result.member_count = static_cast<std::size_t>(count);
  std::map<const void*, std::uint32_t> definitions;
  const void* definition_database = nullptr;
  const unsigned char* definition_data = nullptr;
  std::int32_t definition_count = 0;
  if (count != 0 && binding.kind == ScopedIdKind::definition_index) {
    if (binding.definition_data_offset > 65535U || binding.definition_count_offset > 65535U) {
      error = "scoped_definition_offsets_invalid";
      return result;
    }
    const void* database = global(binding.definition_database_rva);
    const void* null_definition = global(binding.definition_null_rva);
    if (!error.empty() || database == nullptr) return result;
    const auto size = Read<std::int32_t>(database, binding.definition_count_offset);
    const auto* data = Read<const unsigned char*>(database, binding.definition_data_offset);
    if (size < 0 || size > 1000000 || (size != 0 && data == nullptr)) {
      error = "scoped_definition_bounds_invalid";
      return result;
    }
    definition_database = database;
    definition_data = data;
    definition_count = size;
    const auto scan = std::min<std::size_t>(static_cast<std::size_t>(size), 4096U);
    result.truncated = static_cast<std::size_t>(size) > scan;
    for (std::size_t index = 0; index < scan; ++index) {
      if (Clock::now() >= deadline) { result.truncated = true; break; }
      const void* definition = Read<const void*>(data, index * sizeof(void*));
      if (definition != nullptr && definition != null_definition) {
        definitions.emplace(definition, static_cast<std::uint32_t>(index));
      }
    }
  }
  const auto scan = std::min<std::size_t>(static_cast<std::size_t>(count), kMemberScanLimit);
  result.truncated = result.truncated || static_cast<std::size_t>(count) > scan;
  using LookupFn = const void* (*)(const void*, std::uint32_t);
  const auto lookup = game.FunctionAt<LookupFn>(binding.lookup_rva);
  for (std::size_t i = 0; i < scan; ++i) {
    if (Clock::now() >= deadline) { result.truncated = true; break; }
    result.scanned_members = i + 1U;
    const auto index = binding.reverse ? static_cast<std::size_t>(count) - i - 1U : i;
    const void* object = Read<const void*>(objects, index * sizeof(void*));
    if (object == nullptr || object == null_object) continue;
    std::uint32_t id;
    if (binding.kind == ScopedIdKind::member_u32) id = Read<std::uint32_t>(object, binding.member_offset);
    else if (binding.kind == ScopedIdKind::member_u16) id = Read<std::uint16_t>(object, binding.member_offset);
    else if (binding.kind == ScopedIdKind::definition_index) {
      const auto found = definitions.find(Read<const void*>(object, binding.member_offset));
      if (found == definitions.end()) { result.unresolved_members = true; continue; }
      id = found->second;
    } else {
      error = "scoped_identity_kind_unsupported";
      return {};
    }
    if ((required_id && id != *required_id) ||
        std::find(result.ids.begin(), result.ids.end(), id) != result.ids.end()) continue;
    if (lookup_calls >= kMemberScanLimit) {
      result.truncated = true;
      break;
    }
    ++lookup_calls;
    if (lookup(country, id) != object) { result.unresolved_members = true; continue; }
    result.ids.push_back(id);
    if (result.ids.size() == result_limit) {
      result.truncated = result.truncated || i + 1U < scan;
      break;
    }
  }
  if (Read<std::int32_t>(country, binding.count_offset) != count ||
      Read<const unsigned char*>(country, binding.data_offset) != objects) {
    error = "scoped_membership_changed_during_lookup";
    return {};
  }
  if (definition_database && (global(binding.definition_database_rva) != definition_database ||
      Read<std::int32_t>(definition_database, binding.definition_count_offset) != definition_count ||
      Read<const unsigned char*>(definition_database, binding.definition_data_offset) != definition_data)) {
    error = "scoped_definition_changed_during_lookup";
    return {};
  }
  return result;
}

Candidates Enumerate(
    const GameApi& game, const ObjectDatabaseProfile& db,
    std::string_view type, std::uint32_t country, bool foreign_fleets = false) {
  Candidates result;
  const auto* global = reinterpret_cast<const void*>(game.Address(db.database_instance));
  const auto* null_global = reinterpret_cast<const void*>(game.Address(db.null_object_instance));
  if (!game.IsModulePointer(global) || !game.IsModulePointer(null_global)) return result;
  const void* database = Read<const void*>(global, 0U);
  const void* null_object = Read<const void*>(null_global, 0U);
  if (database == nullptr) return result;
  const auto count = Read<std::uint32_t>(database, 0x20U);
  const auto* entries = Read<const unsigned char*>(database, 0x18U);
  if (count > 1000000U || entries == nullptr) return result;
  std::vector<std::uint32_t> other;
  const auto scan = std::min<std::size_t>(count, kScanLimit);
  for (std::size_t index = 0; index < scan; ++index) {
    const void* object = Read<const void*>(entries, index * 0x10U + 8U);
    if (object == nullptr || object == null_object) continue;
    const auto id = Read<std::uint32_t>(object, db.object_id_offset);
    if (id == UINT32_MAX || (id & 0x00ffffffU) != index ||
        game.ResolvePdxObject(db, id) != object) continue;
    bool preferred = false;
    if (type == "CFleet" && game.profile().move_fleet.fleet_get_controller_ref != 0U) {
      using ControllerFn = std::uint32_t (*)(const void*);
      const auto owner = game.FunctionAt<ControllerFn>(
          game.profile().move_fleet.fleet_get_controller_ref)(object);
      preferred = foreign_fleets ? owner != country : owner == country;
    } else if (type == "CCountry") {
      preferred = id == country;
    }
    auto& destination = preferred ? result.ids : other;
    if (destination.size() < kCandidateLimit) destination.push_back(id);
    if (result.ids.size() == kCandidateLimit) break;
  }
  result.truncated = count > scan;
  for (const auto id : other) {
    if (result.ids.size() >= kCandidateLimit) break;
    result.ids.push_back(id);
  }
  return result;
}

struct Binding {
  const RecoveredField* field;
  std::uint32_t value;
  std::string text{};
  std::vector<std::uint32_t> ids{};
  std::int64_t signed_value = 0;
};

struct Report {
  const TypedConstructorProfile* typed_profile = nullptr;
  bool typed_fixture_unchanged = false;
  std::string serialization_comparison = "null";
  bool transferred = false;
  std::uintptr_t command_identity = 0U;
  std::string status = "not_tested";
  std::string reason;
  bool structure_checked = false;
  bool constructed = false;
  bool destroyed = false;
  bool populated = false;
  std::optional<bool> valid;
  std::optional<bool> fixture_paused;
  std::optional<std::uint32_t> country;
  std::optional<std::uint32_t> date_before;
  std::optional<std::uint32_t> date_after;
  std::uintptr_t world_identity = 0U;
  std::size_t candidate_count = 0;
  bool scan_truncated = false;
  std::size_t scoped_lookup_calls = 0;
  std::vector<Binding> bindings;
  std::string native_reason;
  std::optional<NativeProducerCandidate> producer;
  std::int64_t create_us = 0;
  std::int64_t populate_us = 0;
  std::int64_t validate_us = 0;
  std::int64_t destroy_us = 0;
};

bool PlanConstraintCandidate(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    const RecoveredConstraintCandidate& candidate, Report& report) {
  report.status = "not_tested";
  if (!command.lifecycle_probe_safe) {
    report.reason = "constraint_plan_lifecycle_not_proven_safe";
    return false;
  }
  if (candidate.sdk_fingerprint != sdk.metadata_fingerprint ||
      candidate.expected_world != reinterpret_cast<std::uintptr_t>(game.CurrentGameState()) ||
      !report.date_before || candidate.expected_date != *report.date_before) {
    report.reason = "constraint_plan_stale_world_date_or_sdk";
    return false;
  }
  if (!command.flat_layout_complete && !command.population_layout_complete) {
    report.reason = "incomplete_or_nonflat_serializer_layout";
    return false;
  }
  if (candidate.bindings.empty() || candidate.bindings.size() != command.fields.size()) {
    report.reason = "constraint_plan_incomplete_fields";
    return false;
  }
  for (const auto& value : candidate.bindings) {
    const auto field = std::find_if(command.fields.begin(), command.fields.end(),
        [&](const auto& f) { return f.name == value.field; });
    if (field == command.fields.end() || !field->writable || field->storage_kind != value.storage_kind ||
        std::any_of(report.bindings.begin(), report.bindings.end(), [&](const auto& b) { return b.field == &*field; })) {
      report.reason = "constraint_plan_field_or_type_mismatch";
      return false;
    }
    Binding binding{&*field, 0U};
    if (field->storage_kind == "ref") {
      const auto id = Number<std::uint32_t>(value.value);
      const auto database = DatabaseFor(game.profile(), sdk, field->reference_type);
      if (!id || *id == UINT32_MAX || !database || game.ResolvePdxObject(*database, *id) == nullptr) {
        report.reason = "constraint_plan_reference_generation_unresolved";
        return false;
      }
      binding.value = *id;
    } else if (field->storage_kind == "reference_array") {
      const auto ids = ConstraintReferences(value.value);
      const auto database = DatabaseFor(game.profile(), sdk, field->reference_type);
      if (!ids) {
        report.reason = "constraint_plan_invalid_reference_array";
        return false;
      }
      if (!database || std::any_of(ids->begin(), ids->end(), [&](const auto id) {
            return game.ResolvePdxObject(*database, id) == nullptr;
          })) {
        report.reason = "constraint_plan_reference_generation_unresolved";
        return false;
      }
      binding.ids = *ids;
    } else if (field->storage_kind == "string" || field->storage_kind == "native_text_value") {
      const auto text = ConstraintText(value.value);
      if (!text) {
        report.reason = "constraint_plan_invalid_text_encoding";
        return false;
      }
      binding.text = *text;
    } else if (field->storage_kind == "game_date32") {
      const auto date = Number<std::uint32_t>(value.value);
      if (!date || field->width != sizeof(std::uint32_t) || *date != candidate.expected_date ||
          (!field->scalar_candidates.empty() && std::find(field->scalar_candidates.begin(),
              field->scalar_candidates.end(), *date) == field->scalar_candidates.end())) {
        report.reason = "constraint_plan_game_date_not_current_fixture_date";
        return false;
      }
      binding.value = *date;
    } else if (field->storage_kind == "definition_pointer") {
      if (!ConstraintToken(value.value, 128U)) {
        report.reason = "constraint_plan_invalid_definition_key";
        return false;
      }
      binding.text = value.value;
    } else if (field->storage_kind == "i64") {
      const auto number = Number<std::int64_t>(value.value);
      if (!number || field->width != sizeof(std::int64_t)) {
        report.reason = "constraint_plan_invalid_i64_value_or_width";
        return false;
      }
      if (!field->scalar_candidates.empty() &&
          std::find(field->scalar_candidates.begin(), field->scalar_candidates.end(), *number) == field->scalar_candidates.end()) {
        report.reason = "constraint_plan_i64_outside_recovered_domain";
        return false;
      }
      binding.signed_value = *number;
    } else if (field->storage_kind == "i32" || field->storage_kind == "u32" || field->storage_kind == "bool") {
      const auto number = Number<std::int64_t>(value.value);
      const auto* scoped = ScopedBindingFor(sdk, command, *field);
      if (scoped == nullptr && std::any_of(sdk.scoped_id_bindings.begin(), sdk.scoped_id_bindings.end(), [&](const auto& b) {
            return b.command_class == command.class_name && b.field_offset == field->offset;
          })) {
        report.reason = "constraint_plan_scoped_recipe_invalid_or_ambiguous";
        return false;
      }
      if (!number || (field->storage_kind == "i32" && (*number < INT32_MIN || *number > INT32_MAX)) ||
          (field->storage_kind == "u32" && (*number < 0 || *number > UINT32_MAX)) ||
          (field->storage_kind == "bool" && (*number < 0 || *number > 1)) ||
          (field->storage_kind != "bool" && !ImmediateMarketQuantity(game, command, *field, *number) &&
           (scoped == nullptr || !field->scalar_candidates.empty()) &&
           std::find(field->scalar_candidates.begin(), field->scalar_candidates.end(), *number) == field->scalar_candidates.end())) {
        report.reason = "constraint_plan_scalar_without_recovered_domain";
        return false;
      }
      binding.value = static_cast<std::uint32_t>(*number);
      binding.signed_value = *number;
    } else {
      report.reason = "constraint_plan_field_kind_not_supported";
      return false;
    }
    report.bindings.push_back(std::move(binding));
  }
  // Scope is recovered from the recipe's exact Country field, not wire order,
  // a field name, or the local player. Reuse discovery's bounded native lookup
  // to prove this ID still denotes a current member before Factory/Populate.
  for (const auto& binding : report.bindings) {
    const auto* scoped = ScopedBindingFor(sdk, command, *binding.field);
    if (scoped == nullptr) continue;
    const auto country = std::find_if(report.bindings.begin(), report.bindings.end(), [&](const auto& b) {
      return b.field->offset == scoped->country_field_offset && b.field->storage_kind == "ref" &&
          b.field->reference_type == "CCountry";
    });
    const auto database = DatabaseFor(game.profile(), sdk, "CCountry");
    const void* actor = country == report.bindings.end() || !database ? nullptr :
        game.ResolvePdxObject(*database, country->value);
    if (actor == nullptr) {
      report.reason = "constraint_plan_scoped_country_unresolved";
      return false;
    }
    std::string error;
    const auto members = EnumerateScoped(game, *scoped, actor, report.scoped_lookup_calls, error, binding.value);
    report.scan_truncated = report.scan_truncated || members.truncated;
    if (!error.empty() || members.ids.empty()) {
      report.reason = !error.empty() ? error : members.truncated ?
          "constraint_plan_scoped_member_not_proven_within_budget" : "constraint_plan_scoped_member_unresolved";
      return false;
    }
  }
  report.candidate_count = 1U;
  report.status = "not_tested";
  report.reason.clear();
  return true;
}

bool PopulateBindings(NativeCommandBuilder& builder, std::span<const Binding> bindings,
                      std::string& error) {
  for (const auto& b : bindings) {
    const auto kind = b.field->storage_kind;
    const bool populated =
        kind == "ref" ? builder.SetObjectId(b.field->name, b.field->reference_type, b.value, error) :
        kind == "reference_array" ? builder.SetReferenceList(b.field->name, b.field->reference_type, b.ids, error) :
        kind == "definition_pointer" ? builder.SetDefinitionKey(b.field->name, b.field->native_type, b.text, error) :
        kind == "string" || kind == "native_text_value" ? builder.SetText(b.field->name, b.text, error) :
        kind == "i64" ? builder.SetSigned(b.field->name, b.signed_value, error) :
        kind == "i32" ? builder.SetSigned(b.field->name, b.signed_value, error) :
        builder.SetUnsigned(b.field->name, b.value, error);
    if (!populated) return false;
  }
  return true;
}

bool ConstraintFixtureUnchanged(const GameApi& game, const RecoveredConstraintCandidate& candidate) {
  const void* world = game.CurrentGameState();
  const auto offset = game.profile().claim_war_commands.current_game_date_offset;
  return world != nullptr && reinterpret_cast<std::uintptr_t>(world) == candidate.expected_world &&
      offset != 0U && Read<std::uint32_t>(world, offset) == candidate.expected_date &&
      NativeProducerFixturePaused(game) == true;
}

std::int64_t Elapsed(Clock::time_point start) {
  return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - start).count();
}

bool PlanBindings(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    const RecoveredProbeOptions& options, Report& report) {
  if (!command.flat_layout_complete && !command.population_layout_complete) {
    report.reason = "incomplete_or_nonflat_serializer_layout";
    return false;
  }
  bool has_reference = false;
  for (const auto& field : command.fields) {
    const bool scalar_enum = field.storage_kind == "i32" && !field.scalar_candidates.empty();
    const bool text = ((field.storage_kind == "string" && field.native_type == "CString") || field.storage_kind == "native_text_value") &&
        (field.name == "name" || field.name == "male" || field.name == "female");
    const bool scoped_id = ScopedBindingFor(sdk, command, field) != nullptr;
    if (!field.writable || (field.storage_kind != "ref" && field.storage_kind != "bool" &&
        field.storage_kind != "reference_array" && field.storage_kind != "definition_pointer" && field.storage_kind != "game_date32" && !scalar_enum && !text && !scoped_id)) {
      report.reason = "semantic_mapping_required:" + std::string(field.name) + ":" +
                      std::string(field.storage_kind);
      return false;
    }
    if (field.storage_kind == "ref" || field.storage_kind == "reference_array") {
      has_reference = true;
      if (!DatabaseFor(game.profile(), sdk, field.reference_type)) {
        report.reason = "object_resolver_unavailable:" + std::string(field.reference_type);
        return false;
      }
    }
  }
  if (!has_reference && !command.context_free_validator) {
    report.reason = "no_game_object_scope";
    return false;
  }
  if (game.CurrentGameState() == nullptr) {
    report.reason = "probe_requires_loaded_session";
    return false;
  }
  const auto countries = DatabaseFor(game.profile(), sdk, "CCountry");
  if (!countries) {
    report.reason = "object_resolver_unavailable:CCountry";
    return false;
  }
  auto country = options.country_id;
  if (!country) {
    const void* local = game.LocalObservedCountry();
    if (local != nullptr) {
      const auto id = game.CountryId(local);
      if (game.ResolvePdxObject(*countries, id) == local) country = id;
    }
    if (!country) {
      const auto candidates = Enumerate(game, *countries, "CCountry", UINT32_MAX);
      if (!candidates.ids.empty()) country = candidates.ids.front();
    }
  }
  if (!country || game.ResolvePdxObject(*countries, *country) == nullptr) {
    report.status = "missing_parameters";
    report.reason = "no_live_country_candidate";
    return false;
  }
  report.country = country;
  report.world_identity = reinterpret_cast<std::uintptr_t>(game.CurrentGameState());
  std::map<std::pair<std::string_view, bool>, Candidates> pools;
  std::size_t combinations = 1U;
  for (const auto& field : command.fields) {
    if (const auto* scoped = ScopedBindingFor(sdk, command, field)) {
      const void* actor = game.ResolvePdxObject(*countries, *country);
      std::string error;
      const auto candidates = EnumerateScoped(game, *scoped, actor, report.scoped_lookup_calls, error);
      report.scan_truncated = report.scan_truncated || candidates.truncated;
      if (!error.empty()) {
        report.status = "structure_failed";
        report.reason = error;
        return false;
      }
      if (candidates.ids.empty()) {
        report.status = "missing_parameters";
        report.reason = "no_live_scoped_candidate:" + std::string(scoped->class_name);
        return false;
      }
      report.bindings.push_back({&field, candidates.ids[options.candidate_index % candidates.ids.size()]});
      combinations = std::min(kCandidateLimit, combinations * candidates.ids.size());
      continue;
    }
    if (field.storage_kind == "bool") {
      report.bindings.push_back({&field, 0U});
      continue;
    }
    if (field.storage_kind == "game_date32") {
      const auto off = game.profile().claim_war_commands.current_game_date_offset;
      if (off == 0U) {
        report.reason = "game_date_source_unavailable";
        return false;
      }
      report.bindings.push_back({&field, Read<std::uint32_t>(game.CurrentGameState(), off)});
      continue;
    }
    if (field.storage_kind == "i32" && !field.scalar_candidates.empty()) {
      const auto value = field.scalar_candidates[(options.candidate_index + report.bindings.size()) % field.scalar_candidates.size()];
      if (value < INT32_MIN || value > INT32_MAX) {
        report.reason = "enum_candidate_out_of_supported_range";
        return false;
      }
      report.bindings.push_back({&field, static_cast<std::uint32_t>(value), {}, {}, value});
      combinations = std::min(kCandidateLimit, combinations * field.scalar_candidates.size());
      continue;
    }
    if (field.storage_kind == "definition_pointer") {
      const auto keys = NativeCommandBuilder::DefinitionCandidates(game, sdk, field.native_type, kCandidateLimit);
      if (keys.empty()) {
        report.status = "missing_parameters";
        report.reason = "definition_candidates_unavailable:" + std::string(field.native_type);
        return false;
      }
      report.bindings.push_back({&field, 0U, keys[(options.candidate_index + report.bindings.size()) % keys.size()]});
      combinations = std::min(kCandidateLimit, combinations * keys.size());
      continue;
    }
    if (field.storage_kind == "string" || field.storage_kind == "native_text_value") {
      report.bindings.push_back({&field, 0U, "OGAS SDK validation"});
      continue;
    }
    std::vector<std::uint32_t> ids;
    if (field.reference_type == "CCountry" &&
        (field.name == "country" || field.name == "actor" || field.name == "owner" ||
         field.name == "paying_country" || field.name.ends_with(".country") ||
         std::any_of(command.fields.begin(), command.fields.end(), [&](const auto& f) {
           const auto* b = ScopedBindingFor(sdk, command, f);
           return b != nullptr && b->country_field_offset == field.offset;
         }))) {
      // Actor roles are fixed; other typed country references are candidates,
      // not a claim that any proposed diplomatic relationship is legal.
      ids.push_back(*country);
    } else if (field.reference_type == "CLeader" && options.leader_id) {
      const auto db = DatabaseFor(game.profile(), sdk, field.reference_type);
      if (game.ResolvePdxObject(*db, *options.leader_id) != nullptr) {
        ids.push_back(*options.leader_id);
      }
    } else {
      const bool foreign = field.reference_type == "CFleet" &&
          (field.name == "target" || field.name == "target_fleet");
      const auto pool_key = std::make_pair(field.reference_type, foreign);
      if (!pools.contains(pool_key)) {
        pools.emplace(pool_key, Enumerate(
            game, *DatabaseFor(game.profile(), sdk, field.reference_type),
            field.reference_type, *country, foreign));
      }
      const auto& pool = pools.at(pool_key);
      ids = pool.ids;
      report.scan_truncated = report.scan_truncated || pool.truncated;
    }
    if (ids.empty()) {
      report.status = "missing_parameters";
      report.reason = "no_live_candidate:" + std::string(field.reference_type);
      return false;
    }
    const auto selection = (options.candidate_index + report.bindings.size()) % ids.size();
    const auto selected = ids[selection];
    Binding binding{&field, selected};
    if (field.storage_kind == "reference_array") {
      binding.value = 0U;
      binding.ids.push_back(selected);
      if (ids.size() > 1U) binding.ids.push_back(ids[(selection + 1U) % ids.size()]);
    }
    report.bindings.push_back(std::move(binding));
    combinations = std::min(kCandidateLimit, combinations * ids.size());
  }
  report.candidate_count = combinations;
  if (options.candidate_index >= combinations) {
    report.reason = "candidate_index_exhausted";
    return false;
  }
  return true;
}

bool PlanNativeProducer(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    const RecoveredProbeOptions& options, Report& report) {
  const auto countries = DatabaseFor(game.profile(), sdk, "CCountry");
  if (!countries || game.CurrentGameState() == nullptr) {
    report.reason = "native_domain_requires_loaded_country_database";
    return false;
  }
  std::vector<std::uint32_t> ids;
  if (options.country_id) {
    ids.push_back(*options.country_id);
  } else {
    if (const auto* local = game.LocalObservedCountry()) {
      const auto local_id = game.CountryId(local);
      if (game.ResolvePdxObject(*countries, local_id) == local) ids.push_back(local_id);
    }
    for (const auto id : Enumerate(game, *countries, "CCountry", UINT32_MAX).ids) {
      if (ids.size() == kCandidateLimit) break;
      if (std::find(ids.begin(), ids.end(), id) == ids.end()) ids.push_back(id);
    }
  }
  if (ids.empty()) {
    report.status = "missing_parameters";
    report.reason = "no_live_country_candidate";
    return false;
  }
  report.world_identity = reinterpret_cast<std::uintptr_t>(game.CurrentGameState());
  for (const auto id : ids) {
    report.country = id;
    report.producer = options.native_fleet_order_target
        ? ResolveNativeFleetOrderTarget(game,sdk,command,id,*options.native_fleet_order_target)
        : options.native_movement_target
        ? ResolveNativeMovementTarget(game,sdk,command,id,*options.native_movement_target)
        : ResolveNativeProducerCandidate(game, sdk, command, id, options.candidate_index);
    // Skip empty countries without native calls. Do not multiply the native
    // query budget by scanning many countries after a rule evaluation.
    if (report.producer->reason.empty() || report.producer->query_calls != 0U || options.country_id ||
        report.producer->reason == "native_domain_provider_unavailable_for_exact_build" ||
        report.producer->reason.find("mismatch") != std::string::npos) break;
  }
  report.candidate_count = report.producer->candidate_count;
  report.scan_truncated = report.producer->truncated;
  report.reason = report.producer->reason;
  if (!report.reason.empty()) {
    report.status = report.reason == "native_domain_provider_unavailable_for_exact_build" ? "not_tested" : "missing_parameters";
    return false;
  }
  return true;
}

StateQueryResult Serialize(
    const RecoveredSdk& sdk, const RecoveredCommand* command,
    std::string_view name, const RecoveredProbeOptions& options,
    const Report& r, Clock::time_point start) {
  std::ostringstream out;
  const bool relationship_proven = r.producer && r.populated && r.producer->reason.empty();
  out << "{\"schema_version\":\"iag.native_command_validation.v2\","
      << "\"command_name\":" << Quote(name)
      << ",\"class_name\":" << Quote(command == nullptr ? "" : command->class_name)
      << ",\"build_id\":" << Quote(sdk.build_id)
      << ",\"status\":" << Quote(r.status) << ",\"reason\":" << Quote(r.reason)
      << ",\"structure_checked\":" << (r.structure_checked ? "true" : "false")
      << ",\"constructed_from_generated_metadata\":" << (r.constructed ? "true" : "false")
      << ",\"destroyed\":" << (r.destroyed ? "true" : "false")
      << ",\"parameters_populated\":" << (r.populated ? "true" : "false")
      << ",\"serialization_comparison\":" << r.serialization_comparison
      << ",\"native_is_valid\":" << (r.valid ? (*r.valid ? "true" : "false") : "null")
      << ",\"native_reason\":" << Quote(r.native_reason)
      << ",\"validator_kind\":" << Quote(command != nullptr && command->context_free_validator
          ? "context_free_constant" : "native_predicate")
      << ",\"validation_scope\":" << Quote(!r.valid ? "not_evaluated" :
          command != nullptr && command->context_free_validator ? "context_free_constant_only" :
          "native_predicate_for_exact_candidate")
      << ",\"producer_relationship_proven\":" << (relationship_proven ? "true" : "false")
      << ",\"country_id\":" << (r.country ? std::to_string(*r.country) : "null")
      << ",\"world_identity\":" << r.world_identity
      << ",\"candidate_index\":" << options.candidate_index
      << ",\"candidate_count\":" << r.candidate_count
      << ",\"candidate_scan_truncated\":" << (r.scan_truncated ? "true" : "false")
      << ",\"candidate_source\":" << Quote(r.typed_profile ? "native_typed_constructor" : options.constraint_candidate ? "constraint_plan" : options.native_domain ? "native_domain" : "legacy_bounded")
      << ",\"parameter_source\":" << Quote(options.constraint_candidate ? "external_constraint_plan" : r.producer ? r.producer->source : "legacy_independent_pools")
      << ",\"candidate_identity\":" << Quote(options.constraint_candidate ? options.constraint_candidate->identity : r.producer ? r.producer->identity : "")
      << ",\"domain_query_calls\":" << (r.producer ? r.producer->query_calls : 0U)
      << ",\"native_rule_valid\":" << (r.producer && r.producer->native_rule_valid
            ? (*r.producer->native_rule_valid ? "true" : "false") : "null")
      << ",\"scoped_lookup_calls\":" << r.scoped_lookup_calls
      << ",\"run_game_update\":" << (options.run_game_update ? "true" : "false")
      << ",\"fixture_paused\":" << (r.fixture_paused ? (*r.fixture_paused ? "true" : "false") : "null")
      << ",\"game_date_before\":" << (r.date_before ? std::to_string(*r.date_before) : "null")
      << ",\"game_date_after\":" << (r.date_after ? std::to_string(*r.date_after) : "null")
      << ",\"elapsed_us\":" << Elapsed(start)
      << ",\"create_us\":" << r.create_us << ",\"populate_us\":" << r.populate_us
      << ",\"validate_us\":" << r.validate_us << ",\"destroy_us\":" << r.destroy_us
      << ",\"factory_rva\":" << (command == nullptr ? 0U : command->factory_rva)
      << ",\"vtable_rva\":" << (command == nullptr ? 0U : command->vtable_rva)
      << ",\"object_size\":" << (command == nullptr ? 0U : command->size)
      << ",\"submitted\":false,\"execution_verified\":false";
  if (options.transfer_validated) out << ",\"post_invoked\":" << (r.transferred ? "true" : "false")
      << ",\"ownership_transferred\":" << (r.transferred ? "true" : "false")
      << ",\"command_identity\":" << r.command_identity;
  if(options.submission_writer && !options.submission_writer->empty())
    out << ",\"submission_writer\":" << *options.submission_writer;
  if (r.typed_profile) {
    out << ",\"construction_source\":\"native_typed_constructor\",\"allocation_strategy\":\"native_operator_new\""
        << ",\"validated_object\":\"typed_constructor_object\""
        << ",\"factory_invoked\":false,\"constructed\":" << (r.constructed ? "true" : "false")
        << ",\"constructor_rva\":" << r.typed_profile->constructor_rva
        << ",\"constructor_profile_sha256\":" << Quote(r.typed_profile->profile_sha256)
        << ",\"parameter_map_sha256\":" << Quote(r.typed_profile->parameter_map_sha256)
        << ",\"fixture_unchanged\":" << (r.typed_fixture_unchanged ? "true" : "false");
  }
  out << ",\"bindings\":[";
  bool first = true;
  for (const auto& b : r.bindings) {
    if (!first) out << ',';
    first = false;
    out << "{\"field\":" << Quote(b.field->name)
        << ",\"storage_kind\":" << Quote(b.field->storage_kind)
        << ",\"reference_type\":" << Quote(b.field->reference_type)
        << ",\"value\":";
    if (b.field->storage_kind == "i64") out << b.signed_value;
    else out << b.value;
    out << ",\"text_value\":" << Quote(b.text)
        << ",\"reference_ids\":[";
    for (std::size_t i = 0; i < b.ids.size(); ++i) {
      if (i) out << ',';
      out << b.ids[i];
    }
    out << "]}";
  }
  if (r.typed_profile && options.constraint_candidate) {
    for (const auto& b : options.constraint_candidate->bindings) {
      const auto parameter=std::find_if(r.typed_profile->parameters.begin(),r.typed_profile->parameters.end(),
          [&](const auto& p){return p.field==b.field;});
      if (parameter==r.typed_profile->parameters.end()) continue;
      if (!first) out << ',';
      first=false;
      const auto text=b.storage_kind=="string" ? ConstraintText(b.value) : std::optional<std::string>{};
      const auto number=b.storage_kind=="i32" ?
          static_cast<std::uint32_t>(Number<std::int32_t>(b.value).value_or(0)) : Number<std::uint32_t>(b.value).value_or(0U);
      out << "{\"field\":" << Quote(b.field) << ",\"storage_kind\":" << Quote(b.storage_kind)
          << ",\"reference_type\":" << Quote(parameter->native_type) << ",\"value\":" << number
          << ",\"text_value\":" << Quote(text.value_or("")) << ",\"reference_ids\":[]}";
    }
  }
  out << "]}";
  return {r.transferred ? "pending" : "confirmed", out.str(),
          r.transferred ? "research_post_returned_await_capture_and_postcondition" : "native_validation_only_no_submission"};
}

}  // namespace

std::optional<RecoveredConstructorSelection> ParseRecoveredConstructorSelection(std::string_view selector) {
  constexpr std::string_view prefix="native_typed_constructor:";
  if (!selector.starts_with(prefix)) return std::nullopt;
  selector.remove_prefix(prefix.size());
  const auto split=selector.find(':');
  if (split==std::string_view::npos) return std::nullopt;
  const auto rva=Number<std::uint32_t>(selector.substr(0U,split));
  selector.remove_prefix(split+1U);
  if (!rva || !*rva || selector.size()!=129U || selector[64U]!=':') return std::nullopt;
  for (std::size_t i=0; i<selector.size(); ++i) {
    if (i==64U) continue;
    const char c=selector[i];
    if (!((c>='0' && c<='9') || (c>='a' && c<='f'))) return std::nullopt;
  }
  return RecoveredConstructorSelection{*rva,std::string(selector.substr(0U,64U)),std::string(selector.substr(65U))};
}

StateQueryResult InspectRecoveredScopedIds(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    std::string_view field_name, std::uint32_t country_id, std::size_t response_budget,
    std::uint32_t time_budget_us) {
  const auto reject = [](std::string_view error) { return StateQueryResult{"rejected", "{}", std::string(error)}; };
  if (!time_budget_us || response_budget < 4096U) return reject("scoped_query_budget_invalid");
  const auto* command = FindRecoveredCommand(sdk, command_name);
  if (!command) return reject("scoped_query_command_unknown");
  const RecoveredField* field = nullptr;
  for (const auto& candidate : command->fields) if (candidate.name == field_name) {
    if (field) return reject("scoped_query_field_ambiguous");
    field = &candidate;
  }
  const auto* recipe = field ? ScopedBindingFor(sdk, *command, *field) : nullptr;
  if (!recipe) return reject("scoped_query_recipe_missing_or_ambiguous");
  const auto db = DatabaseFor(game.profile(), sdk, "CCountry");
  const void* country = db ? game.ResolvePdxObject(*db, country_id) : nullptr;
  if (!country) return reject("scoped_query_country_generation_unresolved");
  const auto started = Clock::now();
  std::string error;
  std::size_t lookups = 0U;
  const auto values = EnumerateScoped(game, *recipe, country, lookups, error, std::nullopt,
      std::min<std::size_t>(256U, (response_budget - 2048U) / 11U),
      started + std::chrono::microseconds(time_budget_us));
  if (!error.empty()) return reject(error);
  if (game.ResolvePdxObject(*db, country_id) != country) return reject("scoped_query_country_changed");
  const bool complete = !values.truncated && !values.unresolved_members;
  std::ostringstream out;
  out << "{\"schema\":\"ogas.native_scoped_domain.v1\",\"native_type\":" << Quote(command_name)
      << ",\"command_class\":" << Quote(command->class_name) << ",\"reference\":" << country_id
      << ",\"operation\":\"scoped_ids\",\"accessor\":" << Quote(field_name)
      << ",\"storage_kind\":\"u32\",\"output_mode\":\"hash\",\"submitted\":false"
      << ",\"sdk_fingerprint\":" << Quote(sdk.metadata_fingerprint)
      << ",\"country_field_offset\":" << recipe->country_field_offset
      << ",\"field_offset\":" << recipe->field_offset << ",\"lookup_rva\":" << recipe->lookup_rva
      << ",\"member_type\":" << Quote(recipe->class_name) << ",\"member_count\":" << values.member_count
      << ",\"scanned_members\":" << values.scanned_members << ",\"lookup_calls\":" << lookups
      << ",\"complete\":" << (complete ? "true" : "false") << ",\"stop_reason\":"
      << Quote(values.truncated ? "scan_or_response_or_time_budget" : values.unresolved_members ?
               "member_lookup_unresolved" : "complete") << ",\"values\":[";
  bool first = true;
  for (const auto id : values.ids) {
    if (!field->scalar_candidates.empty() &&
        std::find(field->scalar_candidates.begin(), field->scalar_candidates.end(), id) == field->scalar_candidates.end()) continue;
    if (!first) out << ',';
    first = false;
    out << id;
  }
  out << "],\"elapsed_ns\":" << std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-started).count() << '}';
  return {"confirmed", out.str(), "native_scoped_domain_read_only"};
}

std::optional<std::vector<std::uint32_t>> DecodeRecoveredReferenceIds(std::string_view wire) {
  return ConstraintReferences(wire);
}

std::optional<std::string> DecodeRecoveredConstraintText(std::string_view wire) {
  return ConstraintText(wire);
}

std::optional<RecoveredProbeFrame> ParseRecoveredProbeFrame(std::span<const std::string> fields) {
  if (fields.size() != 4U || fields[2].size() != 64U ||
      !std::all_of(fields[2].begin(), fields[2].end(), [](char c) {
        return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
      })) return std::nullopt;
  const auto world = Number<std::uint64_t>(fields[0]);
  const auto date = Number<std::uint32_t>(fields[1]);
  const auto instance = Number<std::uint64_t>(fields[3]);
  if (!world || !*world || !date || !instance || !*instance) return std::nullopt;
  return RecoveredProbeFrame{*world, *date, fields[2], *instance};
}

std::optional<RecoveredConstraintCandidate> ParseRecoveredConstraintCandidate(std::span<const std::string> fields) {
  if (fields.size() != 6U || fields[4].size() > 8192U) return std::nullopt;
  const auto world = Number<std::uint64_t>(fields[0]);
  const auto date = Number<std::uint32_t>(fields[1]);
  const auto instance = Number<std::uint64_t>(fields[5]);
  const auto hash = [](std::string_view text) {
    return text.size() == 64U && std::all_of(text.begin(), text.end(), [](char c) {
      return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
    });
  };
  if (!world || *world == 0U || !date || !instance || *instance == 0U || !hash(fields[2]) || !hash(fields[3])) return std::nullopt;
  RecoveredConstraintCandidate candidate{*world, *date, fields[2], fields[3], {}, *instance};
  std::string_view remaining = fields[4];
  while (!remaining.empty()) {
    if (candidate.bindings.size() >= 32U) return std::nullopt;
    const auto end = remaining.find('|');
    const auto entry = remaining.substr(0U, end);
    const auto first = entry.find('~');
    const auto second = first == std::string_view::npos ? first : entry.find('~', first + 1U);
    if (second == std::string_view::npos || entry.find('~', second + 1U) != std::string_view::npos) return std::nullopt;
    const auto name = entry.substr(0U, first);
    const auto kind = entry.substr(first + 1U, second - first - 1U);
    const auto value = entry.substr(second + 1U);
    if (!ConstraintToken(name, 96U) || !ConstraintValueSupported(kind, value)) return std::nullopt;
    if (std::any_of(candidate.bindings.begin(), candidate.bindings.end(), [&](const auto& b) { return b.field == name; })) return std::nullopt;
    candidate.bindings.push_back({std::string(name), std::string(kind), std::string(value)});
    if (end == std::string_view::npos) break;
    remaining.remove_prefix(end + 1U);
    if (remaining.empty()) return std::nullopt;
  }
  if (candidate.bindings.empty()) return std::nullopt;
  return candidate;
}

std::string DescribeRecoveredCommands(
    const RecoveredSdk& sdk, std::uint32_t process_id, std::uint64_t instance_id, const GameApi* game) {
  std::ostringstream out;
  out << "{\"schema_version\":\"iag.recovered_command_catalog.v1\",\"build_id\":"
      << Quote(sdk.build_id) << ",\"process_id\":" << process_id
      << ",\"sdk_fingerprint\":" << Quote(sdk.metadata_fingerprint)
      << ",\"instance_id\":" << instance_id << ",\"probe_revision\":46"
      << ",\"native_navigation_query_version\":"
      << (game && NativeNavigationAvailable(*game,sdk) ? 1 : 0);
  out << ",\"native_movement_target_version\":"
      << (game && NativeMovementTargetAvailable(*game,sdk) ? 1 : 0);
  out << ",\"native_fleet_order_target_version\":"
      << (game && NativeFleetOrderAvailable(*game,sdk) ? 1 : 0);
#if defined(__linux__)
  out << ",\"request_lane_capacity\":64,\"request_pipeline_limit\":8,\"request_drain_budget_us\":8000,\"semantic_validation_batch_limit\":16";
  out << ",\"semantic_validation_sources\":[\"constraint_plan\",\"native_domain\",\"native_typed_constructor\"]";
#else
  out << ",\"request_lane_capacity\":1,\"request_pipeline_limit\":1,\"request_drain_budget_us\":0,\"semantic_validation_batch_limit\":0";
#endif
  const bool object_queries=game && NativeObjectQueriesAvailable(*game,sdk);
  const bool navigation_queries=game && NativeNavigationAvailable(*game,sdk);
  if (object_queries) {
    out << ",\"native_object_query_types\":[";
    bool first_profile = true;
    for (const auto type : NativeObjectQueryTypes()) {
      if (!first_profile) out << ',';
      first_profile = false;
      out << Quote(type);
    }
    out << "],\"native_world_root_query_types\":[";
    bool first_root = true;
    for (const auto type : NativeObjectRootQueryTypes()) {
      if (!first_root) out << ',';
      first_root = false;
      out << Quote(type);
    }
    out << "],\"native_parameter_selectors\":" << NativeParameterSelectorProfilesJson()
        << ",\"native_reference_query_types\":[";
    bool first_database = true;
    for (const auto& db : sdk.object_databases) {
      NativeObjectQuery query{std::string(db.class_name), 0U, "enumerate", "-", 0U};
      query.time_budget_us = kNativeObjectTimeBudgetUs;
      if (!ValidNativeObjectQuery(query) || !db.database_rva || !db.null_rva) continue;
      if (!first_database) out << ',';
      first_database = false;
      out << Quote(db.class_name);
    }
    out << "],\"native_object_query_max_bytes\":524288,\"native_object_query_batch_max_objects\":0"
        << ",\"native_object_read_only_grants\":true,\"native_scoped_parameter_queries\":true";
  }
  if (object_queries || navigation_queries) {
    // Navigation uses the same bounded query wire, independently of serializer
    // qualification. Do not advertise object types or selectors on its behalf.
    out << ",\"native_object_output_modes\":" << (object_queries ? "[\"hash\",\"full\",\"paths\"]" : "[\"hash\"]")
        << ",\"native_object_response_budget\":2097152"
        << ",\"native_object_time_budget_us\":8000,\"native_object_frozen_time_budget_us\":2000000";
  }
  if (game != nullptr && game->profile().platform_id == std::string_view{"linux-x86_64"} &&
      sdk.platform == game->profile().platform_id && sdk.build_id == game->profile().build_id &&
      game->profile().serialization_io.creator.rva != 0U) {
    out << ",\"serialization_probe\":\"native_writer_reader_roundtrip_non_submitting\"";
    out << ",\"serialized_body_inspection\":" << (SerializedBodyResearchEnabled() ? "true" : "false");
    out << ",\"qualified_affordance_families\":[\"economy_can_buy\",\"tradition_is_possible\"]";
    out << ",\"typed_constructor_experiments\":[";
    bool first_constructor=true;
    for (const auto& profile : ExperimentalTypedConstructors()) {
      if (!first_constructor) out << ',';
      first_constructor=false;
      out << Quote(profile.command);
    }
    out << ']';
    out << ",\"typed_constructor_profiles\":{";
    first_constructor=true;
    for (const auto& profile : ExperimentalTypedConstructors()) {
      if (!first_constructor) out << ',';
      first_constructor=false;
      out << Quote(std::to_string(profile.constructor_rva)) << ':' << Quote(profile.command);
    }
    out << '}';
    out << ",\"qualified_typed_constructors\":[";
    first_constructor=true;
    if (SerializedBodyResearchEnabled()) for (const auto& profile : ExperimentalTypedConstructors()) {
      if (profile.profile_sha256.empty() || profile.parameter_map_sha256.empty() ||
          profile.actor_field.empty() || profile.actor_proof_sha256.empty()) continue;
      if (!first_constructor) out << ',';
      first_constructor=false;
      out << "{\"command\":" << Quote(profile.command) << ",\"class_name\":" << Quote(profile.class_name)
          << ",\"constructor_rva\":" << profile.constructor_rva
          << ",\"profile_sha256\":" << Quote(profile.profile_sha256)
          << ",\"parameter_map_sha256\":" << Quote(profile.parameter_map_sha256)
          << ",\"actor_field\":" << Quote(profile.actor_field)
          << ",\"actor_proof_sha256\":" << Quote(profile.actor_proof_sha256) << ",\"parameters\":[";
      bool first_parameter=true;
      for (const auto& parameter : profile.parameters) {
        if (!first_parameter) out << ',';
        first_parameter=false;
        out << "{\"field\":" << Quote(parameter.field) << ",\"kind\":" << Quote(parameter.kind)
            << ",\"native_type\":" << Quote(parameter.native_type) << '}';
      }
      out << "]}";
    }
    out << ']';
  }
  out << ",\"constraint_codec_version\":" << kRecoveredConstraintCodecVersion
      << ",\"constraint_storage_kinds\":[";
  for (std::size_t i = 0; i < kRecoveredConstraintStorageKinds.size(); ++i) {
    if (i) out << ',';
    out << Quote(kRecoveredConstraintStorageKinds[i]);
  }
  out << "],\"native_candidate_commands\":[";
  bool first_provider = true;
  if (game != nullptr) {
    for (const auto name : NativeProducerCommands(*game, sdk)) {
      if (!first_provider) out << ',';
      first_provider = false;
      out << Quote(name);
    }
  }
  out << "],\"native_candidate_index_limits\":{";
  first_provider = true;
  if (game != nullptr) {
    for (const auto name : NativeProducerCommands(*game, sdk)) {
      const auto* command = FindRecoveredCommand(sdk, name);
      if (!first_provider) out << ',';
      first_provider = false;
      out << Quote(name) << ':' << (command && (command->class_name == "CAddBuildableToQueueCommand" ||
          command->class_name == "CFleetFlyToCoordinatesCommand")
          ? kNativeProducerIndexLimit : kCandidateLimit);
    }
  }
  out << "},\"commands\":[";
  bool first = true;
  for (const auto& command : sdk.commands) {
    if (!first) out << ',';
    first = false;
    out << Quote(command.name);
  }
  out << "]}";
  return out.str();
}

StateQueryResult ProbeRecoveredCommand(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    const RecoveredProbeOptions& options) {
  if (options.typed_constructor_probe) {
    if (!options.constraint_candidate || options.transfer_validated || options.serialization_roundtrip)
      return {"rejected", "", "typed_constructor_validation_only"};
    return ProbeTypedConstructor(game,sdk,command_name,*options.constraint_candidate,options.typed_constructor_rva);
  }
  const auto start = Clock::now();
  const auto* command = FindRecoveredCommand(sdk, command_name);
  Report report;
  const bool typed = options.constraint_candidate && options.constraint_candidate->constructor.has_value();
  if (typed) report.typed_profile=QualifiedTypedConstructor(sdk,command_name,*options.constraint_candidate);
  if (options.constraint_candidate) report.country = options.country_id;
  const void* initial_world = game.CurrentGameState();
  const auto date_offset = game.profile().claim_war_commands.current_game_date_offset;
  if (initial_world != nullptr) {
    report.world_identity = reinterpret_cast<std::uintptr_t>(initial_world);
    if (date_offset) report.date_before = Read<std::uint32_t>(initial_world, date_offset);
  }
  std::string error;
  if (options.native_domain || options.constraint_candidate || options.serialization_roundtrip)
    report.fixture_paused = NativeProducerFixturePaused(game);
  if (options.expected_frame && (options.expected_frame->sdk_fingerprint != sdk.metadata_fingerprint ||
      options.expected_frame->expected_world != report.world_identity ||
      options.expected_frame->expected_date != report.date_before)) {
    report.reason = "native_domain_decision_frame_changed";
  } else if (options.candidate_index >= (options.native_domain ? kNativeProducerIndexLimit : kCandidateLimit)) {
    report.reason = "candidate_index_out_of_range";
  } else if (options.transfer_validated && !options.native_domain && !options.constraint_candidate) {
    report.reason = "research_submission_requires_reviewed_native_provider";
  } else if (options.serialization_roundtrip && options.transfer_validated) {
    report.reason = "serialization_probe_cannot_transfer_or_post";
  } else if (!typed && options.serialization_roundtrip && command != nullptr && !command->lifecycle_probe_safe) {
    report.reason = "serialization_probe_factory_lifecycle_unresolved";
  } else if ((options.native_domain || options.constraint_candidate || options.serialization_roundtrip) && report.fixture_paused != true) {
    report.reason = report.fixture_paused ? "native_domain_requires_paused_fixture"
                                          : "native_domain_pause_state_unavailable";
  } else if (typed && (!command || !report.typed_profile)) {
    report.status = "structure_failed";
    report.reason = "typed_constructor_qualified_semantic_map_required";
  } else if (typed && !TypedConstructorActorMatches(game,sdk,command_name,*options.constraint_candidate,
      report.typed_profile->actor_field,options.country_id.value_or(UINT32_MAX))) {
    report.reason = "typed_constructor_current_actor_binding_mismatch";
  } else if (!typed && !NativeCommandBuilder::Preflight(game, sdk, command_name, error)) {
    report.status = "structure_failed";
    report.reason = error;
  } else {
    report.structure_checked = true;
    bool population_ready = false;
    try {
      population_ready = typed ? true : options.constraint_candidate ? PlanConstraintCandidate(game, sdk, *command, *options.constraint_candidate, report)
                          : options.native_domain ? PlanNativeProducer(game, sdk, *command, options, report)
                                               : PlanBindings(game, sdk, *command, options, report);
    } catch (...) {
      report.status = "call_exception";
      report.reason = "native_candidate_resolution_exception";
      return Serialize(sdk, command, command_name, options, report, start);
    }
    const bool lifecycle_only = !options.native_domain && !options.constraint_candidate && !population_ready && report.status != "structure_failed" &&
        command->lifecycle_probe_safe && game.CurrentGameState() != nullptr;
    if (population_ready || lifecycle_only) {
      const void* world = game.CurrentGameState();
      if (world != nullptr && date_offset != 0U) {
        report.date_before = Read<std::uint32_t>(world, date_offset);
      }
      std::unique_ptr<NativeCommandBuilder> builder;
      try {
        auto stage = Clock::now();
        builder = typed ? ConstructTypedCommand(game,sdk,command_name,*options.constraint_candidate,
            report.typed_profile->constructor_rva,true,error) : NativeCommandBuilder::Create(game, sdk, command_name, error);
        report.create_us = Elapsed(stage);
        if (builder == nullptr) {
          report.status = "structure_failed";
          report.reason = error;
        } else {
          report.constructed = true;
          stage = Clock::now();
          bool populated = population_ready;
          if (options.native_domain && report.producer) {
            populated = PopulateNativeProducerCandidate(game, sdk, *report.producer, *builder, error);
          }
          if (populated && !typed) populated = PopulateBindings(*builder, report.bindings, error);
          report.populate_us = Elapsed(stage);
          report.populated = populated;
          if (options.serialization_roundtrip && !populated) {
            report.serialization_comparison = "{\"status\":\"source_parameter_gap\",\"submitted\":false,"
                "\"reason\":\"native_writer_requires_semantically_populated_source_not_unsafe_factory_defaults\"}";
          }
          if (populated) {
            stage = Clock::now();
            report.valid = builder->IsValid(&report.native_reason);
            report.validate_us = Elapsed(stage);
            report.status = *report.valid ? "native_valid" : "native_invalid";
            report.reason = *report.valid ? "native_is_valid_true" : "native_is_valid_false_unclassified";
            if (options.serialization_roundtrip) {
              report.serialization_comparison = ProbeNativeSerializationRoundtrip(game, *builder, *report.valid);
            }
            if (options.constraint_candidate && !ConstraintFixtureUnchanged(game, *options.constraint_candidate)) {
              report.valid.reset();
              report.status = "not_tested";
              report.reason = "constraint_plan_fixture_changed_during_validation";
            } else if (*report.valid && options.transfer_validated && command->context_free_validator) {
              report.status = "submission_blocked";
              report.reason = "research_context_free_validator_cannot_authorize_submission";
            } else if (*report.valid && options.transfer_validated) {
              report.command_identity = builder->evidence_identity();
              const std::string identity = options.constraint_candidate ? options.constraint_candidate->identity :
                  report.producer ? report.producer->identity : "";
              report.transferred = options.transfer_validated(*builder, report.country.value_or(UINT32_MAX), identity, error);
              report.status = report.transferred ? "post_invoked" : "submission_blocked";
              if (error == "research_candidate_approved_not_posted") report.status = "candidate_approved";
              report.reason = report.transferred ? "post_returned_acceptance_not_yet_proven" : error;
            }
          } else if (population_ready) {
            report.status = error == "native_building_subtype_not_covered" ? "not_tested" : "structure_failed";
            report.reason = error;
          }
          stage = Clock::now();
          builder.reset();
          report.destroy_us = Elapsed(stage);
          report.destroyed = !report.transferred;
        }
      } catch (const std::exception&) {
        const bool owned = builder != nullptr && builder->owns_command();
        builder.reset();
        report.destroyed = owned;
        report.status = "call_exception";
        report.reason = "native_cpp_exception";
      } catch (...) {
        const bool owned = builder != nullptr && builder->owns_command();
        builder.reset();
        report.destroyed = owned;
        report.status = "call_exception";
        report.reason = "native_unknown_cpp_exception";
      }
      if (world != nullptr && date_offset != 0U && game.CurrentGameState() == world) {
        report.date_after = Read<std::uint32_t>(world, date_offset);
      }
    }
  }
  if (initial_world != nullptr && date_offset && game.CurrentGameState() == initial_world) {
    report.date_after = Read<std::uint32_t>(initial_world, date_offset);
  }
  if (options.constraint_candidate && report.valid &&
      (game.CurrentGameState() != initial_world || report.date_before != report.date_after ||
       report.date_after != options.constraint_candidate->expected_date || NativeProducerFixturePaused(game) != true)) {
    report.valid.reset();
    report.status = "not_tested";
    report.reason = "constraint_plan_fixture_changed_during_validation";
  }
  if (options.expected_frame && report.valid &&
      (game.CurrentGameState() != initial_world || report.date_before != report.date_after ||
       report.date_after != options.expected_frame->expected_date || NativeProducerFixturePaused(game) != true)) {
    report.valid.reset();
    report.status = "not_tested";
    report.reason = "native_domain_fixture_changed_during_validation";
  }
  if (typed) report.typed_fixture_unchanged=ConstraintFixtureUnchanged(game,*options.constraint_candidate);
  return Serialize(sdk, command, command_name, options, report, start);
}

}  // namespace iag::native_runtime
