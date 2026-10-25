#include "iag_native_runtime/native_object_query.h"

#include <chrono>
#include <charconv>
#include <cstring>
#include <set>
#include <sstream>
#include <map>

#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/native_object_profiles_4_5_2.h"
#include "iag_native_runtime/sdk_metadata.h"
#include "iag_native_runtime/sdk_probe.h"
#include "iag_native_runtime/serialization_probe.h"

namespace iag::native_runtime {
namespace {
struct AccessorProfile {
  std::string_view type;
  std::string_view accessor;
  std::uintptr_t rva;
  std::string_view prefix;
};
// Getter evidence remains independent of Writer field names or inferred roles.
constexpr AccessorProfile kAccessors[] = {
    {"CFleet", "controller_ref", 43083104U, "8b8748040000c3"},
    {"CFleet", "owner_ref", 43088192U, "8b874c040000c3"},
    {"CPlanet", "controller_ref", 27584560U, "8b87a8040000c3"},
};
const object_profiles::WriterProfile* Profile(std::string_view type) {
  for (const auto& profile : object_profiles::kWriters) if (profile.type == type) return &profile;
  return nullptr;
}
const AccessorProfile* Accessor(std::string_view type, std::string_view accessor) {
  for (const auto& profile : kAccessors)
    if (profile.type == type && profile.accessor == accessor) return &profile;
  return nullptr;
}
bool Signature(const GameApi& game, std::uintptr_t rva, std::string_view hex) {
  if (!rva || hex.empty() || hex.size() % 2U) return false;
  const auto* bytes = reinterpret_cast<const unsigned char*>(game.Address(rva));
  if (!game.IsTextPointer(bytes) || !game.IsTextPointer(bytes + hex.size() / 2U - 1U)) return false;
  const auto nibble = [](char c) { return c <= '9' ? c - '0' : c - 'a' + 10; };
  for (std::size_t i = 0; i < hex.size() / 2U; ++i)
    if (bytes[i] != ((nibble(hex[i*2U]) << 4U) | nibble(hex[i*2U+1U]))) return false;
  return true;
}
std::string Hex(std::span<const unsigned char> bytes) {
  constexpr char digits[] = "0123456789abcdef";
  std::string result;
  result.reserve(bytes.size() * 2U);
  for (auto byte : bytes) { result += digits[byte >> 4U]; result += digits[byte & 15U]; }
  return result;
}
StateQueryResult Rejected(std::string_view reason) { return {"rejected", "{}", std::string(reason)}; }
StateQueryResult ReferenceDomain(const GameApi& game, const RecoveredSdk& sdk,
                                const NativeObjectQuery& query, const ObjectDatabaseProfile& db) {
  const auto started = std::chrono::steady_clock::now();
  const auto* database = *reinterpret_cast<const unsigned char* const*>(game.Address(db.database_instance));
  if (!database) return Rejected("native_reference_database_not_loaded");
  const auto* entries = *reinterpret_cast<const unsigned char* const*>(database + 0x18U);
  const auto count = *reinterpret_cast<const std::uint32_t*>(database + 0x20U);
  if (count > 65536U || (count && !entries)) return Rejected("native_reference_database_outside_budget");
  const auto* null_object = *reinterpret_cast<const void* const*>(game.Address(db.null_object_instance));
  std::vector<std::uint32_t> references;
  std::string stop = "complete";
  std::uint32_t scanned = 0;
  for (; scanned < count; ++scanned) {
    const auto elapsed = std::chrono::steady_clock::now() - started;
    if (std::chrono::duration_cast<std::chrono::microseconds>(elapsed).count() >= query.time_budget_us) {
      stop = "time_budget";
      break;
    }
    // The worst-case decimal reference plus its separator occupies 11 bytes.
    if (references.size() * 11U + 2048U > query.response_budget) { stop = "response_budget"; break; }
    const auto* object = *reinterpret_cast<const unsigned char* const*>(entries + scanned * 16U + 8U);
    if (!object || object == null_object) continue;
    const auto reference = *reinterpret_cast<const std::uint32_t*>(object + db.object_id_offset);
    if (reference == UINT32_MAX || (reference & 0xffffffU) != scanned || game.ResolvePdxObject(db, reference) != object)
      return Rejected("native_reference_database_generation_mismatch");
    references.push_back(reference);
  }
  if (*reinterpret_cast<const unsigned char* const*>(game.Address(db.database_instance)) != database ||
      *reinterpret_cast<const unsigned char* const*>(database + 0x18U) != entries ||
      *reinterpret_cast<const std::uint32_t*>(database + 0x20U) != count ||
      *reinterpret_cast<const void* const*>(game.Address(db.null_object_instance)) != null_object)
    return Rejected("native_reference_database_changed");
  std::ostringstream out;
  out << "{\"schema\":\"ogas.native_reference_domain.v1\",\"native_type\":\"" << query.native_type
      << "\",\"reference\":0,\"operation\":\"enumerate\",\"accessor\":\"-\",\"output_mode\":\"hash\","
      << "\"sdk_fingerprint\":\"" << sdk.metadata_fingerprint << "\",\"submitted\":false,"
      << "\"database_rva\":" << db.database_instance << ",\"slot_count\":" << count
      << ",\"scanned_slots\":" << scanned << ",\"complete\":" << (stop == "complete" ? "true" : "false")
      << ",\"stop_reason\":\"" << stop << "\",\"references\":[";
  for (std::size_t i = 0; i < references.size(); ++i) { if (i) out << ','; out << references[i]; }
  out << "],\"elapsed_ns\":" << std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now() - started).count() << '}';
  return {"confirmed", out.str(), "native_reference_domain_read_only"};
}
std::string PathJson(const CBinPath& path) {
  std::string result = "[";
  for (const auto token : path) { if (result.size()>1U) result += ','; result += std::to_string(token); }
  return result + ']';
}
// Game-thread only. A measured oversized profile stays refused in this Runtime,
// including across world changes. This does not claim to preempt the first Writer.
std::map<std::string_view, std::size_t> g_observed_sizes;
}  // namespace

bool ValidNativeObjectQuery(const NativeObjectQuery& query) noexcept {
  const auto* profile = Profile(query.native_type);
  if (query.reference == UINT32_MAX || query.response_budget<4096U ||
      query.response_budget>kNativeObjectResponseBudget) return false;
  if (query.operation == "scoped_ids") {
    const auto semantic = [](std::string_view text) {
      return !text.empty() && text.size() <= 96U && std::all_of(text.begin(), text.end(), [](char c) {
        return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || c == '_' || c == '.';
      });
    };
    return semantic(query.native_type) && semantic(query.accessor) && query.mode == "hash" &&
        query.paths.empty() && query.max_bytes == 0U && query.require_frozen_date &&
        query.time_budget_us > 0U && query.time_budget_us <= kNativeObjectFrozenTimeBudgetUs;
  }
  // Enumeration uses the exact generated typed database, not a Writer. The
  // database identity is checked in InspectNativeObject before any memory read.
  if (query.operation == "enumerate") {
    const auto& type = query.native_type;
    if (type.size()<2U || type.size()>96U || type.front()!='C') return false;
    for (const auto c : type) if (!((c>='A' && c<='Z') || (c>='a' && c<='z') ||
                                   (c>='0' && c<='9') || c=='_')) return false;
    return query.reference == 0U && query.accessor == "-" && query.mode == "hash" &&
        query.paths.empty() && query.max_bytes == 0U && query.time_budget_us > 0U &&
        query.time_budget_us <= (query.require_frozen_date ?
            kNativeObjectFrozenTimeBudgetUs : kNativeObjectTimeBudgetUs);
  }
  if (!profile) return false;
  if (query.operation == "serialize") {
    if (query.accessor != "-" || !query.max_bytes || query.max_bytes > kNativeObjectDataBudget ||
        (query.mode != "hash" && query.mode != "full" && query.mode != "paths") ||
        (query.mode == "paths") != !query.paths.empty() || query.paths.size()>128U) return false;
    for (std::size_t index=0; index<query.paths.size(); ++index) {
      const auto& path = query.paths[index];
      if (path.empty() || path.size()>64U ||
          std::find(query.paths.begin(), query.paths.begin()+index, path) != query.paths.begin()+index) return false;
      for (auto token : path) if (token<=4U) return false;
    }
    return true;
  }
  if (query.mode != "hash" || !query.paths.empty()) return false;
  if (query.max_bytes != 0U) return false;
  if (query.operation == "resolve") return query.accessor == "-";
  return query.operation == "accessor" && Accessor(profile->type, query.accessor);
}

std::vector<std::string_view> NativeObjectQueryTypes() {
  std::vector<std::string_view> result;
  for (const auto& profile : object_profiles::kWriters) result.push_back(profile.type);
  return result;
}

bool NativeObjectQueriesAvailable(const GameApi& game, const RecoveredSdk& sdk) noexcept {
  return game.profile().platform_id == std::string_view{"linux-x86_64"} &&
      game.profile().build_id == object_profiles::kBuild && sdk.build_id == object_profiles::kBuild &&
      sdk.binary_sha256 == object_profiles::kBinary && sdk.metadata_fingerprint == object_profiles::kSdk;
}

std::optional<std::vector<CBinPath>> ParseNativeObjectPaths(std::string_view paths) {
  if (paths == "-") return std::vector<CBinPath>{};
  if (paths.empty() || paths.size()>8192U) return std::nullopt;
  std::vector<CBinPath> result;
  std::set<CBinPath> seen;
  while (!paths.empty()) {
    const auto delimiter = paths.find('+');
    auto text = paths.substr(0,delimiter);
    CBinPath path;
    while (!text.empty()) {
      const auto slash = text.find('/');
      const auto number = text.substr(0,slash);
      std::uint16_t token = 0;
      const auto parsed = std::from_chars(number.data(),number.data()+number.size(),token);
      if (parsed.ec!=std::errc{} || parsed.ptr!=number.data()+number.size() || token<=4U) return std::nullopt;
      path.push_back(token);
      if (path.size()>64U) return std::nullopt;
      if (slash==std::string_view::npos) break;
      text.remove_prefix(slash+1U);
      if (text.empty()) return std::nullopt;
    }
    if (path.empty() || !seen.insert(path).second) return std::nullopt;
    result.push_back(std::move(path));
    if (result.size()>128U) return std::nullopt;
    if (delimiter==std::string_view::npos) break;
    paths.remove_prefix(delimiter+1U);
    if (paths.empty()) return std::nullopt;
  }
  return result;
}

std::optional<std::vector<NativeObjectQuery>> ParseNativeObjectBatch(
    std::string_view selectors, std::uint32_t max_bytes_per_object, std::string_view mode) {
  const bool grouped = selectors.starts_with("v2;");
  if (selectors.empty() || selectors.size() > (grouped ? 60000U : 32768U) ||
      !max_bytes_per_object || max_bytes_per_object > kNativeObjectDataBudget)
    return std::nullopt;
  std::vector<NativeObjectQuery> result;
  std::set<std::pair<std::string, std::uint32_t>> seen;
  // Share type/path metadata without splitting the game-thread snapshot. Runs
  // preserve caller order, including a repeated type after another type.
  if (grouped) {
    selectors.remove_prefix(3U);
    if (selectors.empty()) return std::nullopt;
    while (!selectors.empty()) {
      const auto delimiter = selectors.find(';');
      const auto group = selectors.substr(0, delimiter);
      const auto colon = group.find(':');
      if (colon == std::string_view::npos || colon + 1U >= group.size()) return std::nullopt;
      const auto descriptor = group.substr(0, colon);
      const auto path_at = descriptor.find('~');
      NativeObjectQuery query{std::string(descriptor.substr(0, path_at)), 0U, "serialize", "-", max_bytes_per_object};
      query.mode = mode;
      if (path_at != std::string_view::npos) {
        auto paths = ParseNativeObjectPaths(descriptor.substr(path_at + 1U));
        if (!paths) return std::nullopt;
        query.paths = std::move(*paths);
      }
      auto references = group.substr(colon + 1U);
      while (!references.empty()) {
        const auto plus = references.find('+');
        const auto number = references.substr(0, plus);
        const auto parsed = std::from_chars(number.data(), number.data()+number.size(), query.reference);
        if (parsed.ec != std::errc{} || parsed.ptr != number.data()+number.size() ||
            !ValidNativeObjectQuery(query) || !seen.emplace(query.native_type, query.reference).second ||
            result.size() >= 16384U) return std::nullopt;
        result.push_back(query);
        if (plus == std::string_view::npos) break;
        references.remove_prefix(plus + 1U);
        if (references.empty()) return std::nullopt;
      }
      if (delimiter == std::string_view::npos) break;
      selectors.remove_prefix(delimiter + 1U);
      if (selectors.empty()) return std::nullopt;
    }
    return result;
  }
  while (!selectors.empty()) {
    const auto delimiter = selectors.find(',');
    const auto item = selectors.substr(0, delimiter);
    const auto separator = item.find(':');
    if (separator == std::string_view::npos || separator + 1U >= item.size()) return std::nullopt;
    std::uint32_t ref = UINT32_MAX;
    const auto paths_at = item.find('~');
    if (paths_at != std::string_view::npos && paths_at <= separator) return std::nullopt;
    const auto number = item.substr(separator + 1U, paths_at == std::string_view::npos ? paths_at : paths_at-separator-1U);
    const auto parsed = std::from_chars(number.data(), number.data() + number.size(), ref);
    if (parsed.ec != std::errc{} || parsed.ptr != number.data() + number.size()) return std::nullopt;
    NativeObjectQuery query{std::string(item.substr(0, separator)), ref, "serialize", "-", max_bytes_per_object};
    query.mode = mode;
    if (paths_at != std::string_view::npos) {
      auto paths = ParseNativeObjectPaths(item.substr(paths_at+1U));
      if (!paths) return std::nullopt;
      query.paths = std::move(*paths);
    }
    if (!ValidNativeObjectQuery(query) || !seen.emplace(query.native_type, ref).second) return std::nullopt;
    result.push_back(std::move(query));
    if (delimiter == std::string_view::npos) break;
    selectors.remove_prefix(delimiter + 1U);
    if (selectors.empty()) return std::nullopt;
  }
  return result;
}

std::string NativeObjectUnresolvedJson(
    const NativeObjectQuery& query, std::string_view sdk_fingerprint, std::uint32_t actor,
    std::uint64_t world, std::uint64_t instance, std::uint32_t date, std::uint64_t tick, bool read_only) {
  if (!ValidNativeObjectQuery(query) || query.operation != "serialize" || sdk_fingerprint.size()!=64U ||
      sdk_fingerprint.find_first_not_of("0123456789abcdef")!=std::string_view::npos ||
      actor==UINT32_MAX || !world || !instance || !tick)
    throw std::invalid_argument("native_object_unresolved_identity_invalid");
  std::ostringstream out;
  out << "{\"schema\":\"ogas.native_object_unresolved.v1\",\"native_type\":\"" << query.native_type
      << "\",\"reference\":" << query.reference << ",\"operation\":\"serialize\",\"resolved\":false"
      << ",\"submitted\":false,\"reason\":\"native_object_reference_stale\",\"sdk_fingerprint\":\"" << sdk_fingerprint
      << "\",\"world_identity\":" << world << ",\"instance_id\":" << instance
      << ",\"game_date_before\":" << date << ",\"game_date_after\":" << date
      << ",\"tick\":" << tick << ",\"actor_country_id\":" << actor
      << ",\"frozen_date_required\":" << (query.require_frozen_date ? "true" : "false")
      << ",\"authorization\":\"" << (read_only ? "read_only" : "research")
      << "\",\"output_mode\":\"" << query.mode << "\",\"max_bytes\":" << query.max_bytes << '}';
  return out.str();
}

StateQueryResult InspectNativeObject(const GameApi& game, const RecoveredSdk& sdk, const NativeObjectQuery& query) {
  if (!NativeObjectQueriesAvailable(game, sdk)) return Rejected("native_object_exact_profile_required");
  if (!ValidNativeObjectQuery(query)) return Rejected("native_object_query_not_qualified");
  if (query.operation == "scoped_ids") return InspectRecoveredScopedIds(game, sdk, query.native_type,
      query.accessor, query.reference, query.response_budget, query.time_budget_us);
  const auto* profile = Profile(query.native_type);
  const RecoveredObjectDatabase* database = nullptr;
  for (const auto& db : sdk.object_databases) if (db.class_name == query.native_type) {
    if (database) return Rejected("native_object_database_ambiguous");
    database = &db;
  }
  if (!database) return Rejected("native_object_database_missing");
  const ObjectDatabaseProfile db{database->database_rva, database->null_rva, database->id_offset};
  if (query.operation == "enumerate") return ReferenceDomain(game, sdk, query, db);
  const auto start = std::chrono::steady_clock::now();
  const auto* object = game.ResolvePdxObject(db, query.reference);
  if (!object) return Rejected("native_object_reference_stale");
  std::uintptr_t vtable = 0;
  std::memcpy(&vtable, object, sizeof(vtable));
  if (vtable != game.Address(profile->vtable)) return Rejected("native_object_vtable_mismatch");
  std::ostringstream out;
  out << "{\"schema\":\"ogas.native_object.v2\",\"native_type\":\"" << query.native_type
      << "\",\"reference\":" << query.reference << ",\"operation\":\"" << query.operation
      << "\",\"accessor\":\"" << query.accessor << "\",\"sdk_fingerprint\":\""
      << sdk.metadata_fingerprint << "\",\"resolved\":true,\"submitted\":false";
  if (query.operation == "accessor") {
    const auto* accessor = Accessor(profile->type, query.accessor);
    if (!accessor || !Signature(game, accessor->rva, accessor->prefix))
      return Rejected("native_object_accessor_signature_mismatch");
    const auto value = game.FunctionAt<std::uint32_t (*)(const void*)>(accessor->rva)(object);
    out << ",\"value\":" << value << ",\"value_type\":\"CCountry_ref\",\"function_rva\":" << accessor->rva;
  } else if (query.operation == "serialize") {
    if (!Signature(game, profile->writer, profile->writer_prefix))
      return Rejected("native_object_writer_signature_mismatch");
    const auto previous = g_observed_sizes[profile->type];
    if (previous > profile->expected_size_ceiling) return Rejected("native_object_last_observed_size_exceeds_profile");
    NativeObjectBytes bytes;
    try {
      bytes = WriteNativeObjectMembers(game, const_cast<void*>(object), profile->writer, query.max_bytes,
          query.mode, query.paths, [&](std::size_t size) { g_observed_sizes[profile->type] = size; }, query.response_budget);
    } catch (const std::invalid_argument& error) { return Rejected(error.what()); }
    std::size_t returned = bytes.prefix.size();
    for (const auto& selection : bytes.selections) returned += selection.bytes.size();
    const auto encoding_start = std::chrono::steady_clock::now();
    out << ",\"encoding\":\"cbinwriter_members\",\"function_rva\":" << profile->writer
        << ",\"output_mode\":\"" << query.mode << "\",\"expected_size_ceiling\":" << profile->expected_size_ceiling
        << ",\"previous_observed_bytes\":" << previous
        << ",\"profile_size_exceeded\":" << (bytes.total_bytes > profile->expected_size_ceiling ? "true" : "false")
        << ",\"total_bytes\":" << bytes.total_bytes << ",\"returned_bytes\":" << returned
        << ",\"max_bytes\":" << query.max_bytes << ",\"effective_max_bytes\":" << bytes.effective_max_bytes
        << ",\"truncated\":"
        << (bytes.truncated ? "true" : "false")
        << ",\"sha256\":\"" << bytes.sha256 << "\",\"prefix_sha256\":\""
        << (bytes.prefix.size() == bytes.total_bytes ? bytes.sha256 : SerializedBodySha256(bytes.prefix))
        << "\",\"data_hex\":\"" << Hex(bytes.prefix) << '"';
    if (query.mode == "paths") {
      out << ",\"matched_paths\":" << bytes.matched_paths << ",\"selections\":[";
      bool first = true;
      for (const auto& selection : bytes.selections) {
        if (!first) out << ',';
        first = false;
        out << "{\"path\":" << PathJson(selection.path) << ",\"begin\":" << selection.begin << ",\"end\":" << selection.end
            << ",\"sha256\":\"" << SerializedBodySha256(selection.bytes) << "\",\"data_hex\":\"" << Hex(selection.bytes) << "\"}";
      }
      out << "],\"missing_paths\":[";
      first = true;
      for (const auto& path : bytes.missing_paths) { if (!first) out << ','; first = false; out << PathJson(path); }
      out << ']';
    }
    const auto encoding_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now()-encoding_start).count();
    out << ",\"timing\":{\"writer_ns\":" << bytes.writer_elapsed_ns
        << ",\"digest_ns\":" << bytes.digest_elapsed_ns << ",\"projection_ns\":" << bytes.projection_elapsed_ns
        << ",\"encoding_ns\":" << encoding_ns << '}';
  }
  if (game.ResolvePdxObject(db, query.reference) != object) return Rejected("native_object_reference_changed");
  std::uintptr_t after_vtable = 0;
  std::memcpy(&after_vtable, object, sizeof(after_vtable));
  if (after_vtable != vtable) return Rejected("native_object_vtable_changed");
  out << ",\"elapsed_ns\":" << std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now() - start).count() << '}';
  return {"confirmed", out.str(), "native_object_read_only_query"};
}
}  // namespace iag::native_runtime
