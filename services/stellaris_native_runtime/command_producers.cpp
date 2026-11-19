#include "iag_native_runtime/command_producers.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <cstring>
#include <stdexcept>
#include <unordered_set>
#include <utility>

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/sdk_probe.h"

namespace iag::native_runtime {
namespace {

constexpr std::size_t kCandidates = 16U;
constexpr std::size_t kQueryBudget = 64U;

template <typename T>
T Read(const void* object, std::size_t offset) {
  T value{};
  std::memcpy(&value, static_cast<const unsigned char*>(object) + offset, sizeof(T));
  return value;
}

bool AnchorMatches(const GameApi& game, const FunctionAnchor& anchor) {
  return anchor.offset && anchor.prefix && anchor.prefix_size >= 16U && anchor.prefix_size <= 64U &&
      game.IsTextPointer(reinterpret_cast<const void*>(game.Address(anchor.offset))) &&
      game.IsTextPointer(reinterpret_cast<const void*>(game.Address(anchor.offset) + anchor.prefix_size - 1U)) &&
      std::memcmp(reinterpret_cast<const void*>(game.Address(anchor.offset)), anchor.prefix, anchor.prefix_size) == 0;
}

const void* Global(const GameApi& game, std::uintptr_t rva) {
  if (!rva || !game.IsModulePointer(reinterpret_cast<const void*>(game.Address(rva))) ||
      !game.IsModulePointer(reinterpret_cast<const void*>(game.Address(rva) + sizeof(void*) - 1U))) return nullptr;
  return Read<const void*>(reinterpret_cast<const void*>(game.Address(rva)), 0U);
}

const RecoveredObjectDatabase* Database(const RecoveredSdk& sdk, std::string_view type) {
  const RecoveredObjectDatabase* result = nullptr;
  for (const auto& db : sdk.object_databases) {
    if (db.class_name != type) continue;
    if (result != nullptr || !db.database_rva || !db.null_rva) return nullptr;
    result = &db;
  }
  return result;
}

const void* Object(const GameApi& game, const RecoveredSdk& sdk,
                   std::string_view type, std::uint32_t id) {
  const auto* db = Database(sdk, type);
  if (db == nullptr || !game.IsModulePointer(reinterpret_cast<const void*>(game.Address(db->database_rva))) ||
      !game.IsModulePointer(reinterpret_cast<const void*>(game.Address(db->null_rva)))) return nullptr;
  return game.ResolvePdxObject({db->database_rva, db->null_rva, db->id_offset}, id);
}

std::optional<std::uint32_t> Identity(const GameApi& game, const RecoveredSdk& sdk,
                                     std::string_view type, const void* object) {
  const auto* db = Database(sdk, type);
  if (db == nullptr || object == nullptr) return std::nullopt;
  const auto id = Read<std::uint32_t>(object, db->id_offset);
  return Object(game, sdk, type, id) == object ? std::optional{id} : std::nullopt;
}

bool Array(const void* object, std::size_t data_offset, std::size_t count_offset,
           std::size_t maximum, const unsigned char*& data, std::size_t& count) {
  const auto size = Read<std::int32_t>(object, count_offset);
  data = Read<const unsigned char*>(object, data_offset);
  if (size < 0 || static_cast<std::size_t>(size) > maximum || (size && !data)) return false;
  count = static_cast<std::size_t>(size);
  return true;
}

bool BytesMatch(const GameApi& game, std::uintptr_t rva,
                std::span<const unsigned char> signature) {
  const auto* first = reinterpret_cast<const unsigned char*>(game.Address(rva));
  return !signature.empty() && signature.size() <= 128U && game.IsTextPointer(first) &&
      game.IsTextPointer(first + signature.size() - 1U) &&
      std::memcmp(first, signature.data(), signature.size()) == 0;
}

bool BindingMatches(const GameApi& game, const FunctionAnchor& anchor) {
  return anchor.offset && anchor.prefix &&
      BytesMatch(game,anchor.offset,{anchor.prefix,anchor.prefix_size});
}

bool VirtualMatches(const GameApi& game, const void* object, std::size_t slot,
                    std::uintptr_t expected, std::optional<std::uintptr_t> vtable = std::nullopt) {
  const auto pointer = Read<std::uintptr_t>(object, 0U);
  if ((vtable && pointer != game.Address(*vtable)) ||
      !game.IsModulePointer(reinterpret_cast<const void*>(pointer)) ||
      !game.IsModulePointer(reinterpret_cast<const void*>(pointer + slot + sizeof(void*) - 1U))) return false;
  return Read<std::uintptr_t>(reinterpret_cast<const void*>(pointer), slot) == game.Address(expected) &&
      game.IsTextPointer(reinterpret_cast<const void*>(game.Address(expected)));
}

std::optional<std::uint32_t> ColonyCountryRef(
    const GameApi& game, const RecoveredSdk& sdk, const void* colony, std::uint32_t identity) {
  // Reuse the typed Planet/Ship carrier projection. The Ship carrier's owner
  // is its Fleet owner, not the Fleet's possibly different controller.
  const auto& b=game.profile().colony_carrier;
  struct Variant {
    std::string_view type;
    std::size_t interface_offset;
    std::uintptr_t vtable;
    const FunctionAnchor& visitor;
    const FunctionAnchor& owner;
  };
  const Variant variants[] = {
      {"CPlanet",0x20U,b.planet_interface_vtable,b.planet_visitor,b.planet_owner},
      {"CShip",0x40U,b.ship_interface_vtable,b.ship_visitor,b.ship_owner}};
  if (!BindingMatches(game,b.getter) || !BindingMatches(game,b.lookup) ||
      !b.dispatch_table || !b.planet_interface_vtable || !b.ship_interface_vtable) return std::nullopt;
  const auto raw = Read<std::uint64_t>(colony, 0xf70U);
  const auto reference = static_cast<std::uint32_t>(raw);
  const auto tag = static_cast<unsigned char>(raw >> 32U);
  if (tag >= std::size(variants)) return std::nullopt;
  const auto& variant = variants[tag];
  const auto dispatch = game.Address(b.dispatch_table + tag * sizeof(void*));
  if (!game.IsModulePointer(reinterpret_cast<const void*>(dispatch)) ||
      !game.IsModulePointer(reinterpret_cast<const void*>(dispatch + sizeof(void*) - 1U)) ||
      Read<std::uintptr_t>(reinterpret_cast<const void*>(dispatch), 0U) != game.Address(variant.visitor.offset) ||
      !BindingMatches(game,variant.visitor) ||
      !BindingMatches(game,variant.owner)) return std::nullopt;
  const auto* carrier = Object(game, sdk, variant.type, reference);
  if (carrier == nullptr) return std::nullopt;
  const auto* interface = static_cast<const unsigned char*>(carrier) + variant.interface_offset;
  if (!VirtualMatches(game, interface, 0x60U, variant.owner.offset, variant.vtable)) return std::nullopt;
  const void* fleet = nullptr;
  std::uint32_t fleet_ref = UINT32_MAX;
  const void* owner_source = interface;
  std::size_t owner_offset = 0xb0U;
  if (tag == 1U) {
    if (!BindingMatches(game,game.profile().navigation.fleet_owner)) return std::nullopt;
    fleet_ref = Read<std::uint32_t>(carrier, 0x9c0U);
    fleet = Object(game, sdk, "CFleet", fleet_ref);
    if (fleet == nullptr) return std::nullopt;
    owner_source = fleet;
    owner_offset = 0x44cU;
  }
  const auto country = Read<std::uint32_t>(owner_source, owner_offset);
  const auto* actor = Object(game, sdk, "CCountry", country);
  const auto& bindings = game.profile().producer_queries;
  const unsigned char* data = nullptr;
  std::size_t count = 0U;
  if (actor == nullptr || bindings.owned_colonies_data_offset != 0x2690U ||
      bindings.owned_colonies_count_offset != 0x269cU ||
      !Array(actor, bindings.owned_colonies_data_offset, bindings.owned_colonies_count_offset, 4096U, data, count)) return std::nullopt;
  std::vector<std::uint32_t> refs;
  std::unordered_set<std::uint32_t> seen;
  bool member = false;
  for (std::size_t i = 0U; i < count; ++i) {
    const auto ref = Read<std::uint32_t>(data, i * sizeof(std::uint32_t));
    if (!seen.insert(ref).second || Object(game, sdk, "CColony", ref) == nullptr) return std::nullopt;
    refs.push_back(ref);
    member = member || ref == identity;
  }
  if (!member || Object(game, sdk, "CCountry", country) != actor ||
      Read<const void*>(actor, bindings.owned_colonies_data_offset) != data ||
      Read<std::int32_t>(actor, bindings.owned_colonies_count_offset) != static_cast<std::int32_t>(count) ||
      std::memcmp(data, refs.data(), count * sizeof(std::uint32_t)) != 0 ||
      Object(game, sdk, "CColony", identity) != colony || Read<std::uint64_t>(colony, 0xf70U) != raw ||
      Object(game, sdk, variant.type, reference) != carrier ||
      !VirtualMatches(game, interface, 0x60U, variant.owner.offset, variant.vtable) ||
      Read<std::uint32_t>(owner_source, owner_offset) != country ||
      (tag == 1U && (Object(game, sdk, "CFleet", fleet_ref) != fleet || Read<std::uint32_t>(carrier, 0x9c0U) != fleet_ref))) return std::nullopt;
  return country;
}

std::string BuildingKey(const GameApi& game, const void* object) {
  const auto& strings = game.profile().c_string;
  const auto offset = game.profile().producer_queries.building_definition_key_offset;
  if (!offset || !strings.get_size || !strings.get_tchar_ptr) return {};
  const auto* key = static_cast<const unsigned char*>(object) + offset;
  const int size = game.FunctionAt<int (*)(const void*)>(strings.get_size)(key);
  if (size <= 0 || size > 256) return {};
  const auto* data = game.FunctionAt<const char* (*)(const void*)>(strings.get_tchar_ptr)(key);
  return data ? std::string(data, static_cast<std::size_t>(size)) : std::string{};
}

bool Research(std::string_view type) {
  return type == "CResearchTechnologyCommand" || type == "CCancelResearchTechnologyCommand";
}

bool FleetMovementAvailable(const GameApi& game, const RecoveredSdk& sdk) {
  // Typed Writer chain: System.hyperlane -> CHyperlane.to, stride 0x20.
  // Per-build whole-function audits preserve the native destination selector.
  const auto& n=game.profile().navigation;
  return sdk.platform=="linux-x86_64" && sdk.platform==game.profile().platform_id &&
      sdk.build_id==game.profile().build_id &&
      BindingMatches(game,n.fleet_origin) && BindingMatches(game,n.system_hyperlane_writer) &&
      BindingMatches(game,n.hyperlane_writer) && BindingMatches(game,n.hyperlane_stride) &&
      BindingMatches(game,n.calculate_ftl_point) && Database(sdk,"CFleet") && Database(sdk,"CGalacticObject");
}

NativeProducerCandidate MovementPoint(const GameApi& game, const RecoveredSdk& sdk,
    std::uint32_t country, std::uint32_t fleet_id, std::uint32_t destination_id) {
  NativeProducerCandidate result;
  result.country_id=country;
  result.candidate_count=1U;
  const auto* fleet=Object(game,sdk,"CFleet",fleet_id);
  const auto* destination=Object(game,sdk,"CGalacticObject",destination_id);
  if (!fleet || !destination ||
      game.FleetControllerRef(fleet)!=std::optional<std::uint32_t>{country}) {
    result.reason="fleet_movement_context_changed"; return result;
  }
  const auto origin_id=Read<std::uint32_t>(fleet,0x5a0U);
  const auto* origin=Object(game,sdk,"CGalacticObject",origin_id);
  if (!origin || origin_id==destination_id) {
    result.reason="native_movement_current_or_unresolved_origin"; return result;
  }
  alignas(8) std::array<unsigned char,40> coordinate{};
  game.FunctionAt<void (*)(void*,const void*,const void*)>(game.profile().navigation.calculate_ftl_point.offset)(coordinate.data(),destination,origin);
  ++result.query_calls;
  if (Read<std::uintptr_t>(coordinate.data(),0U)!=game.Address(game.profile().navigation.coordinate_vtable) ||
      Read<std::uint32_t>(coordinate.data(),32U)!=destination_id ||
      Read<unsigned char>(coordinate.data(),37U)>1U ||
      Object(game,sdk,"CFleet",fleet_id)!=fleet || Read<std::uint32_t>(fleet,0x5a0U)!=origin_id ||
      Object(game,sdk,"CGalacticObject",destination_id)!=destination ||
      game.FleetControllerRef(fleet)!=std::optional<std::uint32_t>{country}) {
    result.reason="native_movement_point_or_context_mismatch"; return result;
  }
  result.fleet_id=fleet_id;
  result.destination_id=destination_id;
  for (std::size_t i=0;i<3;++i) result.coordinate[i]=Read<std::int64_t>(coordinate.data(),8U+i*8U);
  result.randomized=Read<unsigned char>(coordinate.data(),37U)!=0U;
  result.identity="country="+std::to_string(country)+";fleet="+std::to_string(fleet_id)+
      ";origin="+std::to_string(origin_id)+";destination="+std::to_string(destination_id)+
      ";x="+std::to_string(result.coordinate[0])+";y="+std::to_string(result.coordinate[1])+
      ";height="+std::to_string(result.coordinate[2])+";randomized="+std::to_string(result.randomized);
  return result;
}

NativeProducerCandidate FleetMovementCandidate(const GameApi& game, const RecoveredSdk& sdk,
                                               std::uint32_t country_id, std::uint32_t index) {
  NativeProducerCandidate result;
  result.country_id = country_id;
  result.source = "controlled_fleet_current_origin_hyperlane_native_point";
  const auto* metadata = Database(sdk,"CFleet");
  const auto* database = metadata ? Global(game,metadata->database_rva) : nullptr;
  const unsigned char* entries = nullptr;
  std::size_t count = 0;
  // Scan the complete reference table, not its first N objects. Only controlled
  // fleets contribute rows, so foreign ownership is not confused with authority.
  if (!database || !Array(database,0x18U,0x20U,65536U,entries,count)) {
    result.reason = "fleet_reference_domain_unavailable";
    return result;
  }
  struct Row { std::uint32_t fleet, origin, destination; };
  std::vector<Row> rows;
  std::unordered_set<std::uint32_t> fleets;
  for (std::size_t i=0; i<count; ++i) {
    const auto* fleet = Read<const void*>(entries,i*16U+8U);
    if (!fleet || fleet == Global(game,metadata->null_rva)) continue;
    const auto id = Identity(game,sdk,"CFleet",fleet);
    if (!id) { result.reason="fleet_reference_generation_mismatch"; return result; }
    if (game.FleetControllerRef(fleet) != std::optional<std::uint32_t>{country_id}) continue;
    if (!fleets.insert(*id).second) { result.reason="duplicate_controlled_fleet"; return result; }
    // GetCoordinateOrigin is an exact tail call on the fleet's inline coordinate.
    const auto origin_id = Read<std::uint32_t>(fleet,0x5a0U);
    const auto* origin = Object(game,sdk,"CGalacticObject",origin_id);
    if (!origin) continue;  // Fleets in transit have no current System domain.
    const unsigned char* lanes = nullptr;
    std::size_t lane_count = 0;
    if (!Array(origin,0x590U,0x59cU,256U,lanes,lane_count)) {
      result.reason="current_system_hyperlane_domain_unavailable"; return result;
    }
    std::unordered_set<std::uint32_t> destinations;
    for (std::size_t j=0;j<lane_count;++j) {
      const auto destination = Read<std::uint32_t>(lanes,j*0x20U+8U);
      if (!destinations.insert(destination).second || destination==origin_id ||
          !Object(game,sdk,"CGalacticObject",destination)) {
        result.reason="hyperlane_target_invalid_or_duplicate"; return result;
      }
      rows.push_back({*id,origin_id,destination});
    }
    if (Read<const void*>(origin,0x590U)!=lanes || Read<std::int32_t>(origin,0x59cU)!=static_cast<std::int32_t>(lane_count)) {
      result.reason="hyperlane_domain_changed"; return result;
    }
  }
  if (Read<const void*>(database,0x18U)!=entries || Read<std::int32_t>(database,0x20U)!=static_cast<std::int32_t>(count)) {
    result.reason="fleet_reference_domain_changed"; return result;
  }
  std::sort(rows.begin(),rows.end(),[](const Row& a,const Row& b){
    return a.fleet<b.fleet || (a.fleet==b.fleet && a.destination<b.destination);
  });
  result.candidate_count=rows.size();
  if (index>=rows.size()) { result.reason="candidate_index_exhausted"; return result; }
  const auto row=rows[index];
  auto point=MovementPoint(game,sdk,country_id,row.fleet,row.destination);
  point.source=result.source;
  point.candidate_count=rows.size();
  return point;
}

NativeProducerCandidate ResearchCandidate(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    const void* country, std::uint32_t country_id, std::uint32_t index) {
  NativeProducerCandidate result;
  result.country_id = country_id;
  result.source = command.class_name == "CResearchTechnologyCommand" ? "country_research_alternatives" : "country_current_research";
  const auto* status = static_cast<const unsigned char*>(country) + game.profile().producer_queries.technology_status_offset;
  if (Read<const void*>(status, 0x10U) != country) {
    result.reason = "technology_status_country_mismatch";
    return result;
  }
  std::vector<std::pair<const void*, std::string>> candidates;
  for (std::size_t area = 0; area < 3U; ++area) {
    const bool alternatives = command.class_name == "CResearchTechnologyCommand";
    const unsigned char* data = nullptr;
    std::size_t count = 0;
    if (!Array(status, (alternatives ? 0x110U : 0x50U) + area * 24U,
               (alternatives ? 0x11cU : 0x5cU) + area * 24U, 1024U, data, count)) {
      result.reason = "technology_candidate_array_invalid";
      return result;
    }
    const auto scan = std::min(count, kQueryBudget);
    result.truncated = result.truncated || scan != count;
    for (std::size_t i = 0; i < scan; ++i) {
      const auto* technology = Read<const void*>(data, alternatives ? i * 8U : i * 0x28U + 0x18U);
      if (std::any_of(candidates.begin(), candidates.end(), [&](const auto& c) { return c.first == technology; })) continue;
      const auto key = NativeCommandBuilder::DefinitionKeyForObject(game, sdk, "CTechnology", technology);
      if (!key.empty()) candidates.emplace_back(technology, key);
      if (candidates.size() == kCandidates) {
        result.truncated = result.truncated || i + 1U < count || area < 2U;
        break;
      }
    }
    if (candidates.size() == kCandidates) break;
  }
  result.candidate_count = candidates.size();
  if (index >= candidates.size()) {
    result.reason = candidates.empty() ? "no_country_research_candidate" : "candidate_index_exhausted";
    return result;
  }
  result.definition = candidates[index].first;
  result.definition_key = candidates[index].second;
  result.identity = "country=" + std::to_string(country_id) + ";technology=" + result.definition_key;
  if (command.class_name == "CResearchTechnologyCommand") {
    result.native_rule_valid = game.FunctionAt<bool (*)(const void*, const void*, void*)>(
        game.profile().producer_queries.can_queue_research.offset)(status, result.definition, nullptr);
    result.query_calls = 1U;
  }
  return result;
}

// Bound the lists traversed by the native slot query, and validate the returned
// pair against those very lists. Foreign or stale-generation zones never pass.
bool ColonyZones(const GameApi& game, const RecoveredSdk& sdk, const void* colony,
                 std::vector<std::pair<const void*, const void*>>& zones) {
  const unsigned char* districts = nullptr;
  std::size_t count = 0;
  if (!Array(colony, 0x88U, 0x94U, 256U, districts, count)) return false;
  for (std::size_t i = 0; i < count; ++i) {
    const auto district_id = Read<std::uint32_t>(districts, i * 4U);
    if (district_id == UINT32_MAX) continue;
    const auto* district = Object(game, sdk, "CDistrict", district_id);
    if (district == nullptr) return false;
    const unsigned char* data = nullptr;
    std::size_t size = 0;
    if (!Array(district, 0x30U, 0x3cU, 64U, data, size)) return false;
    for (std::size_t j = 0; j < size; ++j) {
      const auto zone_id = Read<std::uint32_t>(data, j * 4U);
      // CDistrict::RemoveZone (4.5.2 ELF, 0x24cc4ec) writes this empty-slot
      // sentinel. A non-null stale reference still invalidates the traversal.
      if (zone_id == UINT32_MAX) continue;
      const auto* zone = Object(game, sdk, "CZone", zone_id);
      if (zone == nullptr) return false;
      zones.emplace_back(district, zone);
      if (zones.size() > 1024U) return false;
    }
  }
  return !zones.empty();
}

NativeProducerCandidate BuildingCandidate(
    const GameApi& game, const RecoveredSdk& sdk, const void* country,
    std::uint32_t country_id, std::uint32_t index) {
  NativeProducerCandidate result;
  result.source = "owned_colony_native_building_slot";
  result.country_id = country_id;
  const auto& bindings = game.profile().producer_queries;
  const void* database = Global(game, bindings.building_types_database);
  const unsigned char* colonies = nullptr;
  const unsigned char* types = nullptr;
  std::size_t colony_count = 0, type_count = 0;
  if (database == nullptr || !Array(database, 0x50U, 0x5cU, 16384U, types, type_count) ||
      !Array(country, bindings.owned_colonies_data_offset, bindings.owned_colonies_count_offset, 4096U, colonies, colony_count)) {
    result.reason = "building_domain_array_invalid_or_unavailable";
    return result;
  }
  // A position identifies a selector invocation, never an independent Zone
  // combination. Empty/rejected positions remain addressable so pagination
  // cannot wrap onto the first sixteen successful slot queries.
  result.candidate_count = type_count * colony_count;
  if (index >= result.candidate_count) {
    result.reason = "candidate_index_exhausted";
    return result;
  }
  const auto c = index % colony_count;
  const auto t = index / colony_count;
  const auto id = Read<std::uint32_t>(colonies, c * 4U);
  const auto* colony = Object(game, sdk, "CColony", id);
  std::vector<std::pair<const void*, const void*>> zones;
  if (colony == nullptr || !ColonyZones(game, sdk, colony, zones)) {
    result.reason = "current_colony_zone_domain_unavailable";
    return result;
  }
  const auto* definition = Read<const void*>(types, t * 8U);
  const auto key = definition ? BuildingKey(game, definition) : std::string{};
  if (key.empty()) {
    result.reason = "building_definition_slot_empty";
    return result;
  }
  // Native optional return: engaged byte, padding, district*, zone*. Explicit
  // sret is required on Linux; this function is never called on Windows.
  struct Slot { std::uint64_t engaged; const void* district; const void* zone; };
  static_assert(sizeof(Slot) == 24U);
  using SlotFn = void (*)(Slot*, const void*, const void*, const void*, bool);
  Slot slot{};
  ++result.query_calls;
  game.FunctionAt<SlotFn>(bindings.find_building_slot.offset)(&slot, country, colony, definition, false);
  const unsigned char *current_colonies = nullptr, *current_types = nullptr;
  std::size_t current_colony_count = 0, current_type_count = 0;
  if (!Array(country, bindings.owned_colonies_data_offset, bindings.owned_colonies_count_offset, 4096U,
             current_colonies, current_colony_count) ||
      !Array(database, 0x50U, 0x5cU, 16384U, current_types, current_type_count) ||
      current_colonies != colonies || current_types != types || current_colony_count != colony_count ||
      current_type_count != type_count || Read<std::uint32_t>(colonies, c * 4U) != id ||
      Read<const void*>(types, t * 8U) != definition || Object(game, sdk, "CColony", id) != colony) {
    result.reason = "native_building_domain_changed";
    return result;
  }
  if ((slot.engaged & 0xffU) == 0U) {
    result.reason = "native_building_slot_unavailable";
    result.native_rule_valid = false;
    return result;
  }
  const auto zone_id = Identity(game, sdk, "CZone", slot.zone);
  if (!zone_id || !Identity(game, sdk, "CDistrict", slot.district) ||
      std::find(zones.begin(), zones.end(), std::make_pair(slot.district, slot.zone)) == zones.end()) {
    result.reason = "native_slot_relationship_mismatch";
    return result;
  }
  result.colony_id = id;
  result.zone_id = *zone_id;
  result.colony = colony;
  result.zone = slot.zone;
  result.definition = definition;
  result.definition_key = key;
  result.native_rule_valid = true;
  result.identity = "country=" + std::to_string(country_id) + ";colony=" + std::to_string(id) +
      ";zone=" + std::to_string(*zone_id) + ";building=" + key + ";mode=new";
  return result;
}

}  // namespace

static std::optional<std::uint32_t> ObjectCountryRef(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view type,
    std::uint32_t identity, bool fleet_owner) {
  if (game.profile().platform_id == nullptr || game.profile().build_id == nullptr ||
      game.profile().platform_id != std::string_view{"linux-x86_64"} ||
      sdk.build_id != game.profile().build_id) return std::nullopt;
  const auto* object = Object(game, sdk, type, identity);
  if (object == nullptr) return std::nullopt;
  if (type == "CColony") return ColonyCountryRef(game, sdk, object, identity);
  if (type == "CFleet") {
    if (fleet_owner) {
      if (!BindingMatches(game,game.profile().navigation.fleet_owner)) return std::nullopt;
      const auto country = Read<std::uint32_t>(object,0x44cU);
      if (Object(game,sdk,"CCountry",country)==nullptr || Object(game,sdk,type,identity)!=object ||
          Read<std::uint32_t>(object,0x44cU)!=country) return std::nullopt;
      return country;
    }
    const auto country = game.FleetControllerRef(object);
    if (!country || Object(game, sdk, "CCountry", *country) == nullptr ||
        Object(game, sdk, type, identity) != object ||
        game.FleetControllerRef(object) != country) return std::nullopt;
    return country;
  }
  // Offsets and typed relations are qualified by each build's native accessors.
  struct Projection {
    std::string_view type;
    std::size_t offset;
    const FunctionAnchor& anchor;
    std::string_view through_type;
    std::size_t virtual_slot = 0U;
    std::uintptr_t virtual_target = 0U;
  };
  const auto& ownership = game.profile().object_ownership;
  const Projection projections[] = {
      {"CLeader", 0xd8U, ownership.leader, {}},
      {"CArmy", 0x16cU, ownership.army, {}},
      {"CPopFaction", 0x20U, ownership.faction, {}},
      {"CShip", 0x9c0U, ownership.ship, "CFleet"},
      {"CPlanet", 0x4a8U, ownership.planet, {}},
      {"CStarbase", 0x98U, ownership.starbase, "CShip", 0xb0U, ownership.ship.offset}
  };
  for (const auto& projection : projections) {
    if (projection.type != type) continue;
    if (!BindingMatches(game, projection.anchor)) return std::nullopt;
    const auto reference = Read<std::uint32_t>(object, projection.offset);
    const auto* child = projection.through_type.empty() ? nullptr : Object(game, sdk, projection.through_type, reference);
    if (!projection.through_type.empty() && (child == nullptr ||
        (projection.virtual_target && !VirtualMatches(game, child, projection.virtual_slot, projection.virtual_target)))) return std::nullopt;
    const auto country = !projection.through_type.empty()
        ? ObjectCountryRef(game, sdk, projection.through_type, reference, fleet_owner)
        : std::optional<std::uint32_t>{reference};
    if (!country || Object(game, sdk, "CCountry", *country) == nullptr ||
        Object(game, sdk, type, identity) != object ||
        Read<std::uint32_t>(object, projection.offset) != reference ||
        (!projection.through_type.empty() && Object(game, sdk, projection.through_type, reference) != child) ||
        (projection.virtual_target && !VirtualMatches(game, child, projection.virtual_slot, projection.virtual_target))) return std::nullopt;
    return country;
  }
  return std::nullopt;
}

std::optional<std::uint32_t> NativeObjectCountryRef(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view type, std::uint32_t identity) {
  return ObjectCountryRef(game,sdk,type,identity,false);
}

std::optional<std::uint32_t> NativeObjectRoleCountryRef(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view type,
    std::uint32_t identity, std::string_view role) {
  if ((type!="CFleet" && type!="CShip") || (role!="owned" && role!="controlled")) return std::nullopt;
  return ObjectCountryRef(game,sdk,type,identity,role=="owned");
}

bool NativeRoleActorMatches(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    const RecoveredConstraintCandidate& candidate, std::string_view selector, std::uint32_t country) {
  if (!selector.starts_with("object_roles.") || selector.size()>96U) return false;
  selector.remove_prefix(std::string_view{"object_roles."}.size());
  std::string_view previous;
  std::size_t count=0U;
  while (!selector.empty()) {
    const auto end=selector.find(':');
    const auto item=selector.substr(0U,end);
    const auto split=item.find('.');
    if (split==std::string_view::npos) return false;
    const auto role=item.substr(0U,split), name=item.substr(split+1U);
    if (name.empty() || (!previous.empty() && name<=previous) || ++count>16U) return false;
    previous=name;
    const RecoveredField* field=nullptr;
    for (const auto& value:command.fields) if (value.name==name) {
      if (field) return false;
      field=&value;
    }
    const RecoveredConstraintBinding* binding=nullptr;
    for (const auto& value:candidate.bindings) if (value.field==name) {
      if (binding) return false;
      binding=&value;
    }
    if (!field || !binding || field->storage_kind!=binding->storage_kind ||
        (binding->storage_kind!="ref" && binding->storage_kind!="reference_array")) return false;
    const auto refs=DecodeRecoveredReferenceIds(binding->value);
    if (!refs || refs->empty() || (binding->storage_kind=="ref" && refs->size()!=1U)) return false;
    for (auto ref:*refs) if (NativeObjectRoleCountryRef(game,sdk,field->reference_type,ref,role)!=
        std::optional<std::uint32_t>{country}) return false;
    if (end==std::string_view::npos) break;
    selector.remove_prefix(end+1U);
    if (selector.empty()) return false;
  }
  return count>0U;
}

std::optional<bool> NativeProducerFixturePaused(const GameApi& game) {
  const auto& b = game.profile().producer_queries;
  if (std::string_view(game.profile().platform_id) != "linux-x86_64" ||
      !b.in_game_idler_vtable || !b.idler_paused_offset ||
      !AnchorMatches(game, b.paused_trigger)) return std::nullopt;
  const auto* idler = Global(game, b.current_in_game_idler);
  if (idler == nullptr || Read<std::uintptr_t>(idler, 0U) != game.Address(b.in_game_idler_vtable))
    return std::nullopt;
  const auto paused = Read<unsigned char>(idler, b.idler_paused_offset);
  return paused <= 1U ? std::optional<bool>{paused == 1U} : std::nullopt;
}

bool NativeMovementTargetAvailable(const GameApi& game, const RecoveredSdk& sdk) {
  return FleetMovementAvailable(game,sdk);
}

std::vector<std::string_view> NativeProducerCommands(const GameApi& game, const RecoveredSdk& sdk) {
  std::vector<std::string_view> result;
  if (sdk.platform != "linux-x86_64" || sdk.platform != game.profile().platform_id || sdk.build_id != game.profile().build_id) return result;
  const auto& b = game.profile().producer_queries;
  if (!b.current_in_game_idler || !b.in_game_idler_vtable || !b.idler_paused_offset ||
      !AnchorMatches(game, b.paused_trigger)) return result;
  for (const auto& command : sdk.commands) {
    if (command.class_name == "CQueueFleetOrderCommand" && command.size == 48U &&
        command.vtable_rva == game.profile().navigation.queue_vtable && NativeFleetOrderAvailable(game,sdk)) result.push_back(command.name);
    if (command.class_name == "CFleetFlyToCoordinatesCommand" && command.size == 80U &&
        FleetMovementAvailable(game,sdk)) result.push_back(command.name);
    if (Research(command.class_name) && b.technology_status_offset && AnchorMatches(game, b.can_queue_research)) result.push_back(command.name);
    if (command.class_name == "CAddBuildableToQueueCommand" && b.owned_colonies_data_offset &&
        b.building_types_database && b.null_building_instance && b.ordinary_buildable_vtable && b.building_definition_key_offset &&
        AnchorMatches(game, b.find_building_slot) && AnchorMatches(game, b.create_building_command) &&
        AnchorMatches(game, b.destroy_building_command_value)) result.push_back(command.name);
  }
  return result;
}

std::optional<std::array<std::uint32_t,2>> ParseNativeMovementSelector(std::string_view value) {
  constexpr std::string_view prefix="native_movement.";
  if (!value.starts_with(prefix)) return std::nullopt;
  value.remove_prefix(prefix.size());
  const auto separator=value.find('.');
  if (separator==std::string_view::npos) return std::nullopt;
  std::array<std::uint32_t,2> result{};
  const std::array<std::string_view,2> parts{value.substr(0,separator),value.substr(separator+1)};
  for (std::size_t i=0;i<2;++i) {
    const auto part=parts[i];
    if (part.empty() || part.size()>10 || (part.size()>1 && part.front()=='0')) return std::nullopt;
    const auto [end,error]=std::from_chars(part.data(),part.data()+part.size(),result[i]);
    if (error!=std::errc{} || end!=part.data()+part.size() || result[i]==UINT32_MAX) return std::nullopt;
  }
  return result;
}

NativeProducerCandidate ResolveNativeMovementTarget(const GameApi& game, const RecoveredSdk& sdk,
    const RecoveredCommand& command, std::uint32_t country, const std::array<std::uint32_t,2>& target) {
  NativeProducerCandidate result;
  result.country_id=country;
  if (command.class_name!="CFleetFlyToCoordinatesCommand" || command.size!=80U ||
      !FleetMovementAvailable(game,sdk) || !Object(game,sdk,"CCountry",country)) {
    result.reason="native_domain_provider_unavailable_for_exact_build"; return result;
  }
  result=MovementPoint(game,sdk,country,target[0],target[1]);
  result.source="controlled_fleet_semantic_target_native_point";
  if (result.reason.empty()) result.identity="native_movement."+std::to_string(target[0])+'.'+
      std::to_string(target[1])+';'+result.identity;
  return result;
}

std::optional<std::array<std::uint32_t,3>> ParseNativeFleetOrderSelector(std::string_view value) {
  constexpr std::string_view prefix="native_fleet_order.";
  if (!value.starts_with(prefix)) return std::nullopt;
  value.remove_prefix(prefix.size());
  const auto dot=value.find('.');
  if (dot==std::string_view::npos) return std::nullopt;
  const auto mode=value.substr(0,dot);
  if (mode!="jump" && mode!="catapult") return std::nullopt;
  const auto pair=ParseNativeMovementSelector("native_movement."+std::string(value.substr(dot+1U)));
  if (!pair) return std::nullopt;
  return std::array<std::uint32_t,3>{mode=="jump"?0U:1U,(*pair)[0],(*pair)[1]};
}

NativeProducerCandidate ResolveNativeProducerCandidate(
    const GameApi& game, const RecoveredSdk& sdk, const RecoveredCommand& command,
    std::uint32_t country_id, std::uint32_t index) {
  const auto supported = NativeProducerCommands(game, sdk);
  NativeProducerCandidate result;
  if (command.class_name == "CQueueFleetOrderCommand") {
    result.reason = "native_fleet_order_explicit_semantic_target_required";
    return result;
  }
  if (index >= kNativeProducerIndexLimit || (Research(command.class_name) && index >= kCandidates) ||
      std::find(supported.begin(), supported.end(), command.name) == supported.end()) {
    result.reason = "native_domain_provider_unavailable_for_exact_build";
    return result;
  }
  const auto* country = Object(game, sdk, "CCountry", country_id);
  if (game.CurrentGameState() == nullptr || country == nullptr) {
    result.reason = "native_domain_requires_live_country";
    return result;
  }
  if (command.class_name == "CFleetFlyToCoordinatesCommand") return FleetMovementCandidate(game,sdk,country_id,index);
  return Research(command.class_name) ? ResearchCandidate(game, sdk, command, country, country_id, index)
                                    : BuildingCandidate(game, sdk, country, country_id, index);
}

bool PopulateNativeProducerCandidate(
    const GameApi& game, const RecoveredSdk& sdk, const NativeProducerCandidate& candidate,
    NativeCommandBuilder& builder, std::string& error) {
  if (!candidate.reason.empty() ||
      Object(game, sdk, "CCountry", candidate.country_id) == nullptr) {
    error = "native_candidate_unresolved_or_stale";
    return false;
  }
  if (candidate.fleet_order_mode) return PopulateNativeFleetOrder(game,sdk,candidate,builder,error);
  if (builder.metadata().class_name == "CFleetFlyToCoordinatesCommand") {
    if (!FleetMovementAvailable(game,sdk) || NativeObjectCountryRef(game,sdk,"CFleet",candidate.fleet_id)!=
        std::optional<std::uint32_t>{candidate.country_id}) { error="fleet_actor_changed"; return false; }
    return builder.SetObjectId("fleet","CFleet",candidate.fleet_id,error) &&
        builder.SetObjectId("target.origin","CGalacticObject",candidate.destination_id,error) &&
        builder.SetSigned("target.x",candidate.coordinate[0],error) &&
        builder.SetSigned("target.y",candidate.coordinate[1],error) &&
        builder.SetSigned("target.visual_height",candidate.coordinate[2],error) &&
        builder.SetUnsigned("target.randomized",candidate.randomized,error) &&
        builder.SetUnsigned("queue",0U,error) && builder.SetUnsigned("queue_to_front",0U,error);
  }
  if (!candidate.definition) { error="native_candidate_definition_unavailable"; return false; }
  if (Research(builder.metadata().class_name)) {
    return builder.SetObjectId("country", "CCountry", candidate.country_id, error) &&
        builder.SetDefinitionKey("technology", "CTechnology", candidate.definition_key, error);
  }
  if (builder.metadata().class_name != "CAddBuildableToQueueCommand" || builder.metadata().size != 0x30U ||
      Object(game, sdk, "CColony", candidate.colony_id) != candidate.colony ||
      Object(game, sdk, "CZone", candidate.zone_id) != candidate.zone) {
    error = "native_producer_target_or_layout_mismatch";
    return false;
  }
  const auto& b = game.profile().producer_queries;
  const auto* empty_building = Global(game, b.null_building_instance);
  if (empty_building == nullptr) {
    error = "native_null_building_unavailable";
    return false;
  }
  // The native sret function constructs the complete Command and owns its
  // Buildable. Factory allocation + value destructor + sret + deleting dtor
  // avoids both cross-allocator copies and double destruction of scoped_ptr.
  using ProducerFn = void* (*)(void*, std::uint32_t, const void*, const void*, const void*, const void*, bool);
  bool matches = false;
  bool ordinary_branch = false;
  const auto constructed = builder.ReconstructFromProducer(b.destroy_building_command_value.offset,
      [&](void* destination) {
        if (game.FunctionAt<ProducerFn>(b.create_building_command.offset)(destination, candidate.country_id,
            candidate.colony, candidate.zone, candidate.definition, empty_building, false) != destination) return;
        if (Read<std::uintptr_t>(destination, 0U) != game.Address(builder.metadata().vtable_rva)) return;
        const auto* buildable = Read<const void*>(destination, 0x20U);
        if (buildable == nullptr || Read<std::uintptr_t>(buildable, 0U) != game.Address(b.ordinary_buildable_vtable)) return;
        ordinary_branch = true;
        matches = Read<std::uint32_t>(destination, 0x28U) == candidate.country_id &&
            Object(game, sdk, "CConstructionQueue", Read<std::uint32_t>(destination, 0x2cU)) != nullptr &&
            Read<const void*>(buildable, 0x08U) == candidate.definition &&
            Read<std::uint32_t>(buildable, 0x10U) == candidate.colony_id &&
            Read<std::uint32_t>(buildable, 0x14U) == candidate.zone_id &&
            Read<std::uint32_t>(buildable, 0x18U) == Read<std::uint32_t>(empty_building, 8U);
      }, error);
  if (!constructed) return false;
  // Validate only the ordinary new-building branch; other native subtypes are
  // correctly destroyed but not silently assumed to share this semantic mode.
  if (!matches) error = ordinary_branch ? "native_building_producer_branch_or_identity_mismatch"
                                        : "native_building_subtype_not_covered";
  return matches;
}

}  // namespace iag::native_runtime
