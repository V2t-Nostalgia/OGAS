#include "iag_native_runtime/native_object_query.h"

#include <chrono>
#include <charconv>
#include <cstring>
#include <set>
#include <sstream>
#include <map>

#include "iag_native_runtime/game_api.h"
#if defined(IAG_NATIVE_RUNTIME_GAME_454)
#include "iag_native_runtime/native_object_profiles_4_5_4.h"
#else
#include "iag_native_runtime/native_object_profiles_4_5_2.h"
#endif
#include "iag_native_runtime/native_navigation.h"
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
  bool boolean_value = false;
  std::string_view pointer_result_type{};
  bool research_only = false;
  bool explicit_only = false;
};
struct WorldRootProfile {
  object_profiles::WriterProfile writer;
  std::size_t game_state_offset;
  std::uint16_t game_state_token;
  std::uintptr_t writer_load_rva;
  std::string_view writer_load_prefix;
  std::uintptr_t consumer_rva;
  std::string_view consumer_prefix;
  std::uintptr_t getter_rva;
};
// Exact GameState Writer + independent native consumer evidence:
// manager-224-static-01.json / manager-225-consumers-01.json. These are
// world-owned CPersistent roots, not fabricated TPdxRefs or Country owners.
#if defined(IAG_NATIVE_RUNTIME_GAME_454)
#include "iag_native_runtime/native_query_helpers_4_5_4.inc"
#else
constexpr WorldRootProfile kWorldRoots[] = {
    {{"CMarket", 85968856U, 30707168U,
      "554889e54157415641554154534883ec684989f54989fc8b4f2c85c97412498b", 524288U},
     0xad8U, 0x33b8U, 28345873U, "488b90d80a00004c89efbeb8330000e86b907e02",
     28570656U, "488b87d80a0000c3", 28570656U},
    {{"CSlaveMarketManager", 86028528U, 33122496U,
      "4157415641554154534883ec20837f1c00747d4989f74989fe4889f7be3a3c00", 524288U},
     0x740U, 0x3c39U, 28345897U, "488b90400700004c89efbe393c0000e853907e02",
     62909408U,
     "415653504989fe488d057a49b301488b00488b98400700004889f7e8c0d396fe4885c0"
     "74058b7010eb05beffffffff4889dfe8e98739fe4180be10020000000f94c130c84883c4085b415ec3", 0U},
};
#endif
const WorldRootProfile* WorldRoot(std::string_view type) {
  for (const auto& profile : kWorldRoots) if (profile.writer.type == type) return &profile;
  return nullptr;
}
// Getter evidence remains independent of Writer field names or inferred roles.
#if !defined(IAG_NATIVE_RUNTIME_GAME_454)
constexpr AccessorProfile kAccessors[] = {
    {"CFleet", "controller_ref", 43083104U, "8b8748040000c3"},
    {"CFleet", "owner_ref", 43088192U, "8b874c040000c3"},
    {"CPlanet", "controller_ref", 27584560U, "8b87a8040000c3"},
    // Complete const predicate bodies, independently checked against the ELF.
    // native-predicates-200-01.json, SHA e96585fb67e471cd24aeb6757c37180c46f09d2e0d8c5402aac8db0efc87e4d5.
    {"CFleet", "is_mobile", 43099120U, "8a87611200002402d0e8c3", true},
    {"CFleet", "is_space_station", 43193696U,
     "448b972c0300004585d27e6f4c8b050d14e002488b05e6badf024d85c074534c8b8f20030000"
     "458b582031c90f1f4000418b3c8989fe81e6ffffff004889c24439de731a498b501848c1e604"
     "488b5432084885d27405397a1874034889c280bae808000007751b4883c1014939ca75c0eb09"
     "80b8e80800000775074d85d20f95c0c331c0c3", true},
    // Complete bodies from native-branch-getters-209-01.json (exact 4.5.2 ELF).
    {"CColony", "has_branch_office", 42356960U,
     "4863477c4885c0742e488b4f70488d0480488d14c5d8ffffff31f60f1f440000"
     "837c3104010f94c0740c488d7e284839f24889fe75eac331c0c3", true},
    {"CColony", "branch_office_owner_ref", 42461904U,
     "48634f7c4885c9745b488b477048c1e103488d148931c9660f1f840000000000"
     "837c080401740b4883c1284839ca75f0eb32488b157f3aeb024885d274268b0c0889c8"
     "25ffffff003b42207317488b521848c1e004488b4402084885c074053948207407488b05dde6ea02c3",
     false, "CCountry"},
    // AI Producer 0x27ba580 calls this selector before constructing the upgrade
    // Command. It allocates local search data and joins its native jobs before
    // returning a borrowed queue. S1/S2 qualification: selector268/281, including
    // repeated calls and byte-identical saves. Only explicit frozen batches use
    // the production path; ordinary D2 serialization never runs this search.
    {"CFleet", "nearest_shipyard_queue_ref", 44059440U,
     "534883ec304889fbe8231af1ff890424488d0d51ff7e0248894c24084889e148894c2420c644242801"
     "48894c241048b9010000000100000048894c2418488b0d14dad2024885c9742689c281e2ffffff00"
     "3b51207319488b491889d248c1e204488b7c11084885ff74053947207407488b3d7286d202"
     "488d5424084889dee83dbd00004889c3488d7c2408e820c119ff4889d84883c4305bc3"
     "4889c3488d7c2408e80ac119ff4889dfe8a20ce2fe", false, "CConstructionQueue", false, true},
};
#endif
const object_profiles::WriterProfile* Profile(std::string_view type) {
  for (const auto& profile : object_profiles::kWriters) if (profile.type == type) return &profile;
  return nullptr;
}
const AccessorProfile* Accessor(std::string_view type, std::string_view accessor) {
  for (const auto& profile : kAccessors)
    if (profile.type == type && profile.accessor == accessor) return &profile;
  return nullptr;
}
std::string AccessorType(const AccessorProfile& profile) {
  return profile.boolean_value ? "bool" : profile.pointer_result_type.empty() ? "CCountry_ref"
      : std::string(profile.pointer_result_type) + "_ref";
}
std::optional<std::uint32_t> AccessorValue(
    const GameApi& game, const RecoveredSdk& sdk, const AccessorProfile& profile, const void* object) {
  if (!profile.pointer_result_type.empty()) {
    const RecoveredObjectDatabase* database = nullptr;
    for (const auto& db : sdk.object_databases) if (db.class_name == profile.pointer_result_type) {
      if (database) return std::nullopt;
      database = &db;
    }
    if (!database || !database->database_rva || !database->null_rva) return std::nullopt;
    const auto* value = game.FunctionAt<const void* (*)(const void*)>(profile.rva)(object);
    const ObjectDatabaseProfile db{database->database_rva, database->null_rva, database->id_offset};
    return game.ReferenceForPdxObject(db, value);
  }
  // A bool result is defined in AL; reading the complete EAX would retain
  // unspecified upper bits from these actual native predicates.
  return profile.boolean_value ? (game.FunctionAt<bool (*)(const void*)>(profile.rva)(object) ? 1U : 0U)
      : game.FunctionAt<std::uint32_t (*)(const void*)>(profile.rva)(object);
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
const void* ResolveWorldRoot(const GameApi& game, const WorldRootProfile& profile, const void* world) {
  if (!world || game.CurrentGameState() != world ||
      !Signature(game, profile.writer_load_rva, profile.writer_load_prefix) ||
      !Signature(game, profile.consumer_rva, profile.consumer_prefix)) return nullptr;
  const void* member = nullptr;
  std::memcpy(&member, static_cast<const unsigned char*>(world) + profile.game_state_offset, sizeof(member));
  if (profile.getter_rva && game.FunctionAt<const void* (*)(const void*)>(profile.getter_rva)(world) != member)
    return nullptr;
  return member;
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

bool NativeObjectQueryRequiresResearch(const NativeObjectQuery& query) noexcept {
  if (query.operation == "navigation") return true;
  const auto* accessor = query.operation == "accessor" ? Accessor(query.native_type, query.accessor) : nullptr;
  if (accessor && (accessor->research_only || accessor->explicit_only)) return true;
  for (const auto& name : query.parameter_selectors) {
    const auto* selected = Accessor(query.native_type, name);
    if (selected && selected->research_only) return true;
  }
  return false;
}

bool ValidNativeObjectQuery(const NativeObjectQuery& query) noexcept {
  if (query.operation == "navigation")
    return query.native_type == "CFleet" && query.reference != UINT32_MAX &&
        ParseNavigationTarget(query.accessor).has_value() && query.mode == "hash" &&
        query.paths.empty() && query.parameter_selectors.empty() && query.max_bytes == 0U &&
        query.require_frozen_date && query.response_budget >= 4096U &&
        query.response_budget <= kNativeObjectResponseBudget && query.time_budget_us > 0U &&
        query.time_budget_us <= kNativeObjectFrozenTimeBudgetUs;
  if (NativeObjectQueryRequiresResearch(query) && !query.require_frozen_date) return false;
  if (!query.parameter_selectors.empty()) {
    if (query.operation != "serialize" || !query.require_frozen_date || query.parameter_selectors.size() > 8U)
      return false;
    for (std::size_t i = 0; i < query.parameter_selectors.size(); ++i) {
      const auto& name = query.parameter_selectors[i];
      const auto* selected = Accessor(query.native_type, name);
      if (!selected || !selected->explicit_only || selected->pointer_result_type.empty() ||
          std::find(query.parameter_selectors.begin(), query.parameter_selectors.begin()+i, name) !=
              query.parameter_selectors.begin()+i) return false;
    }
  }
  const auto* root = query.operation == "serialize_root" ? WorldRoot(query.native_type) : nullptr;
  const auto* profile = root ? &root->writer : Profile(query.native_type);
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
  if (query.operation == "serialize" || query.operation == "serialize_root") {
    if (query.operation == "serialize_root" && (!root || query.reference != 0U)) return false;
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
std::vector<std::string_view> NativeObjectRootQueryTypes() {
  std::vector<std::string_view> result;
  for (const auto& profile : kWorldRoots) result.push_back(profile.writer.type);
  return result;
}

std::string NativeParameterSelectorProfilesJson() {
  std::ostringstream out;
  out << '[';
  bool first = true;
  for (const auto& profile : kAccessors) {
    if (!profile.explicit_only) continue;
    if (!first) out << ',';
    first = false;
    out << "{\"receiver_type\":\"" << profile.type << "\",\"accessor\":\"" << profile.accessor
        << "\",\"result_type\":\"" << profile.pointer_result_type << "\",\"function_rva\":" << profile.rva
        << ",\"research_only\":" << (profile.research_only ? "true" : "false") << '}';
  }
  return out.str() + ']';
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
  const bool with_selectors = selectors.starts_with("v3;");
  const bool grouped = with_selectors || selectors.starts_with("v2;");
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
      auto receiver = descriptor.substr(0, path_at);
      const auto selector_at = with_selectors ? receiver.find('!') : std::string_view::npos;
      NativeObjectQuery query{std::string(receiver.substr(0, selector_at)), 0U, "serialize", "-", max_bytes_per_object};
      query.mode = mode;
      if (selector_at != std::string_view::npos) {
        auto names = receiver.substr(selector_at+1U);
        if (names.empty()) return std::nullopt;
        while (!names.empty()) {
          const auto plus = names.find('+');
          query.parameter_selectors.emplace_back(names.substr(0, plus));
          if (query.parameter_selectors.size() > 8U) return std::nullopt;
          if (plus == std::string_view::npos) break;
          names.remove_prefix(plus+1U);
          if (names.empty()) return std::nullopt;
        }
      }
      if (path_at != std::string_view::npos) {
        auto paths = ParseNativeObjectPaths(descriptor.substr(path_at + 1U));
        if (!paths) return std::nullopt;
        query.paths = std::move(*paths);
      }
      auto references = group.substr(colon + 1U);
      // World managers are not reference zero. The explicit marker is only
      // accepted for the separately qualified GameState persistent profiles.
      if (references == "@") {
        query.operation = "serialize_root";
        if (!ValidNativeObjectQuery(query) || !seen.emplace(query.native_type, 0U).second ||
            result.size() >= 16384U) return std::nullopt;
        result.push_back(query);
        if (delimiter == std::string_view::npos) break;
        selectors.remove_prefix(delimiter + 1U);
        if (selectors.empty()) return std::nullopt;
        continue;
      }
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
  if (query.operation == "navigation") return Rejected("native_navigation_requires_actor_bound_session");
  if (!NativeObjectQueriesAvailable(game, sdk)) return Rejected("native_object_exact_profile_required");
  if (!ValidNativeObjectQuery(query)) return Rejected("native_object_query_not_qualified");
  if (query.operation == "scoped_ids") return InspectRecoveredScopedIds(game, sdk, query.native_type,
      query.accessor, query.reference, query.response_budget, query.time_budget_us);
  const auto* root = query.operation == "serialize_root" ? WorldRoot(query.native_type) : nullptr;
  const auto* profile = root ? &root->writer : Profile(query.native_type);
  const RecoveredObjectDatabase* database = nullptr;
  for (const auto& db : sdk.object_databases) if (!root && db.class_name == query.native_type) {
    if (database) return Rejected("native_object_database_ambiguous");
    database = &db;
  }
  if (!root && !database) return Rejected("native_object_database_missing");
  const ObjectDatabaseProfile db = database ? ObjectDatabaseProfile{
      database->database_rva, database->null_rva, database->id_offset} : ObjectDatabaseProfile{};
  if (query.operation == "enumerate") return ReferenceDomain(game, sdk, query, db);
  const auto start = std::chrono::steady_clock::now();
  const auto* world = root ? game.CurrentGameState() : nullptr;
  const auto* object = root ? ResolveWorldRoot(game, *root, world) : game.ResolvePdxObject(db, query.reference);
  if (!object) return Rejected(root ? "native_world_root_unavailable_or_unqualified" : "native_object_reference_stale");
  std::uintptr_t vtable = 0;
  std::memcpy(&vtable, object, sizeof(vtable));
  if (vtable != game.Address(profile->vtable)) return Rejected("native_object_vtable_mismatch");
  std::ostringstream out;
  out << "{\"schema\":\"ogas.native_object.v2\",\"native_type\":\"" << query.native_type
      << "\",\"reference\":" << (root ? "null" : std::to_string(query.reference)) << ",\"operation\":\"" << query.operation
      << "\",\"accessor\":\"" << query.accessor << "\",\"sdk_fingerprint\":\""
      << sdk.metadata_fingerprint << "\",\"resolved\":true,\"submitted\":false";
  if (root) out << ",\"world_root\":{\"kind\":\"game_state_persistent_member\",\"token\":"
      << root->game_state_token << ",\"writer_load_rva\":" << root->writer_load_rva
      << ",\"consumer_rva\":" << root->consumer_rva << ",\"vtable_rva\":" << root->writer.vtable << '}';
  if (query.operation == "accessor") {
    const auto* accessor = Accessor(profile->type, query.accessor);
    if (!accessor || !Signature(game, accessor->rva, accessor->prefix))
      return Rejected("native_object_accessor_signature_mismatch");
    const auto value = AccessorValue(game, sdk, *accessor, object);
    if (!value) return Rejected("native_object_accessor_reference_unresolved");
    out << ",\"value\":" << *value << ",\"value_type\":\""
        << AccessorType(*accessor) << "\",\"function_rva\":" << accessor->rva;
  } else if (query.operation == "serialize" || root) {
    if (!Signature(game, profile->writer, profile->writer_prefix))
      return Rejected("native_object_writer_signature_mismatch");
    // Corroborate serialized relations in this same Idle, using only the
    // already-qualified D2 getters. No inferred field offset or new accessor.
    out << ",\"qualified_accessors\":[";
    bool first_accessor = true;
    for (const auto& accessor : kAccessors) {
      if (accessor.type != profile->type || accessor.research_only || accessor.explicit_only) continue;
      if (!Signature(game, accessor.rva, accessor.prefix))
        return Rejected("native_object_accessor_signature_mismatch");
      const auto value = AccessorValue(game, sdk, accessor, object);
      if (!value) return Rejected("native_object_accessor_reference_unresolved");
      if (!first_accessor) out << ',';
      first_accessor = false;
      out << "{\"accessor\":\"" << accessor.accessor << "\",\"value\":" << *value
          << ",\"value_type\":\"" << AccessorType(accessor)
          << "\",\"function_rva\":" << accessor.rva << '}';
    }
    out << ']';
    if (!query.parameter_selectors.empty()) {
      // Explicit selectors are parameter provenance, not ownership getters or
      // fabricated Writer edges. Their return and the Writer share this Idle.
      out << ",\"parameter_selectors\":[";
      bool first = true;
      for (const auto& name : query.parameter_selectors) {
        const auto* selected = Accessor(profile->type, name);
        if (!selected || !Signature(game, selected->rva, selected->prefix))
          return Rejected("native_parameter_selector_signature_mismatch");
        const auto selection_start = std::chrono::steady_clock::now();
        const auto value = AccessorValue(game, sdk, *selected, object);
        if (!value) return Rejected("native_parameter_selector_reference_unresolved");
        if (!first) out << ',';
        first = false;
        out << "{\"accessor\":\"" << selected->accessor << "\",\"value\":" << *value
            << ",\"value_type\":\"" << AccessorType(*selected) << "\",\"function_rva\":" << selected->rva
            << ",\"research_only\":" << (selected->research_only ? "true" : "false")
            << ",\"elapsed_ns\":" << std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now()-selection_start).count() << '}';
      }
      out << ']';
    }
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
  if ((root ? ResolveWorldRoot(game, *root, world) : game.ResolvePdxObject(db, query.reference)) != object)
    return Rejected(root ? "native_world_root_changed" : "native_object_reference_changed");
  std::uintptr_t after_vtable = 0;
  std::memcpy(&after_vtable, object, sizeof(after_vtable));
  if (after_vtable != vtable) return Rejected("native_object_vtable_changed");
  out << ",\"elapsed_ns\":" << std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now() - start).count() << '}';
  return {"confirmed", out.str(), "native_object_read_only_query"};
}
}  // namespace iag::native_runtime
