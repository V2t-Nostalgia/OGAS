#include "iag_native_runtime/native_object_query.h"

#include <chrono>
#include <charconv>
#include <cstring>
#include <set>
#include <sstream>

#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/sdk_metadata.h"
#include "iag_native_runtime/serialization_probe.h"

namespace iag::native_runtime {
namespace {
constexpr std::string_view kBuild = "121ecb516cbc5f1d39917fbcc36620534384e2c2";
constexpr std::string_view kSdk = "6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4";
constexpr std::string_view kBinary = "1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b";
struct QueryProfile {
  std::string_view type;
  std::uintptr_t vtable;
  std::uintptr_t writer;
  std::string_view writer_prefix;
  std::uintptr_t controller;
  std::string_view controller_prefix;
  std::uintptr_t owner;
  std::string_view owner_prefix;
};
// Exact ELF symbols, primary Itanium vtables (+16), typed SDK databases and
// instruction bytes. One object profile serves every Command using that object.
// Qualification evidence: native-query-symbols-117.json and query-profile audit.
constexpr QueryProfile kProfiles[] = {
    {"CFleet", 86428288U + 16U, 43105392U,
     "554157415641554154534881ec280100004989f44989fe4883c708e800ac60ff",
     43083104U, "8b8748040000c3", 43088192U, "8b874c040000c3"},
    {"CPlanet", 86462576U + 16U, 44429280U,
     "415741564154534883ec184989f64989fc4881c758040000e893784cff498d7c",
     27584560U, "8b87a8040000c3", 0U, {}},
    {"CColony", 86419904U + 16U, 42319888U,
     "554889e54157415641554154534881ec680100004989f54989fc488d97f80e00",
     0U, {}, 0U, {}},
    {"CCountry", 86165640U + 16U, 36937616U,
     "554157415641554154534881ec380100004989f74989fe4883c708e8e0c8beff",
     0U, {}, 0U, {}},
};
const QueryProfile* Profile(std::string_view type) {
  for (const auto& profile : kProfiles) if (profile.type == type) return &profile;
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
}  // namespace

bool ValidNativeObjectQuery(const NativeObjectQuery& query) noexcept {
  const auto* profile = Profile(query.native_type);
  if (!profile || query.reference == UINT32_MAX) return false;
  if (query.operation == "serialize")
    return query.accessor == "-" && query.max_bytes > 0U && query.max_bytes <= 24576U;
  if (query.max_bytes != 0U) return false;
  if (query.operation == "resolve") return query.accessor == "-";
  return query.operation == "accessor" &&
      ((query.accessor == "controller_ref" && profile->controller) ||
       (query.accessor == "owner_ref" && profile->owner));
}

bool NativeObjectQueriesAvailable(const GameApi& game, const RecoveredSdk& sdk) noexcept {
  return game.profile().platform_id == std::string_view{"linux-x86_64"} &&
      game.profile().build_id == kBuild && sdk.build_id == kBuild &&
      sdk.binary_sha256 == kBinary && sdk.metadata_fingerprint == kSdk;
}

std::optional<std::vector<NativeObjectQuery>> ParseNativeObjectBatch(
    std::string_view selectors, std::uint32_t max_bytes_per_object) {
  if (selectors.empty() || selectors.size() > 1024U || !max_bytes_per_object || max_bytes_per_object > 24576U)
    return std::nullopt;
  std::vector<NativeObjectQuery> result;
  std::set<std::pair<std::string, std::uint32_t>> seen;
  while (!selectors.empty()) {
    const auto delimiter = selectors.find(',');
    const auto item = selectors.substr(0, delimiter);
    const auto separator = item.find(':');
    if (separator == std::string_view::npos || separator + 1U >= item.size()) return std::nullopt;
    std::uint32_t ref = UINT32_MAX;
    const auto number = item.substr(separator + 1U);
    const auto parsed = std::from_chars(number.data(), number.data() + number.size(), ref);
    if (parsed.ec != std::errc{} || parsed.ptr != number.data() + number.size()) return std::nullopt;
    NativeObjectQuery query{std::string(item.substr(0, separator)), ref, "serialize", "-", max_bytes_per_object};
    if (!ValidNativeObjectQuery(query) || !seen.emplace(query.native_type, ref).second) return std::nullopt;
    result.push_back(std::move(query));
    // The entire hex payload plus metadata must fit the existing 64 KiB transport.
    if (result.size() > 8U || result.size() * max_bytes_per_object > 24576U) return std::nullopt;
    if (delimiter == std::string_view::npos) break;
    selectors.remove_prefix(delimiter + 1U);
    if (selectors.empty()) return std::nullopt;
  }
  return result;
}

StateQueryResult InspectNativeObject(const GameApi& game, const RecoveredSdk& sdk, const NativeObjectQuery& query) {
  if (!NativeObjectQueriesAvailable(game, sdk)) return Rejected("native_object_exact_profile_required");
  if (!ValidNativeObjectQuery(query)) return Rejected("native_object_query_not_qualified");
  const auto* profile = Profile(query.native_type);
  const RecoveredObjectDatabase* database = nullptr;
  for (const auto& db : sdk.object_databases) if (db.class_name == query.native_type) {
    if (database) return Rejected("native_object_database_ambiguous");
    database = &db;
  }
  if (!database) return Rejected("native_object_database_missing");
  const ObjectDatabaseProfile db{database->database_rva, database->null_rva, database->id_offset};
  const auto start = std::chrono::steady_clock::now();
  const auto* object = game.ResolvePdxObject(db, query.reference);
  if (!object) return Rejected("native_object_reference_stale");
  std::uintptr_t vtable = 0;
  std::memcpy(&vtable, object, sizeof(vtable));
  if (vtable != game.Address(profile->vtable)) return Rejected("native_object_vtable_mismatch");
  std::ostringstream out;
  out << "{\"schema\":\"ogas.native_object.v1\",\"native_type\":\"" << query.native_type
      << "\",\"reference\":" << query.reference << ",\"operation\":\"" << query.operation
      << "\",\"accessor\":\"" << query.accessor << "\",\"sdk_fingerprint\":\""
      << sdk.metadata_fingerprint << "\",\"resolved\":true,\"submitted\":false";
  if (query.operation == "accessor") {
    const bool owner = query.accessor == "owner_ref";
    const auto rva = owner ? profile->owner : profile->controller;
    if (!Signature(game, rva, owner ? profile->owner_prefix : profile->controller_prefix))
      return Rejected("native_object_accessor_signature_mismatch");
    const auto value = game.FunctionAt<std::uint32_t (*)(const void*)>(rva)(object);
    out << ",\"value\":" << value << ",\"value_type\":\"CCountry_ref\",\"function_rva\":" << rva;
  } else if (query.operation == "serialize") {
    if (!Signature(game, profile->writer, profile->writer_prefix))
      return Rejected("native_object_writer_signature_mismatch");
    const auto bytes = WriteNativeObjectMembers(game, const_cast<void*>(object), profile->writer, query.max_bytes);
    out << ",\"encoding\":\"cbinwriter_members\",\"function_rva\":" << profile->writer
        << ",\"total_bytes\":" << bytes.total_bytes << ",\"returned_bytes\":" << bytes.prefix.size()
        << ",\"max_bytes\":" << query.max_bytes << ",\"truncated\":"
        << (bytes.prefix.size() < bytes.total_bytes ? "true" : "false")
        << ",\"sha256\":\"" << bytes.sha256 << "\",\"prefix_sha256\":\""
        << SerializedBodySha256(bytes.prefix) << "\",\"data_hex\":\"" << Hex(bytes.prefix) << '"';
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
