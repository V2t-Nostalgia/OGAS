#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <new>
#include <stdexcept>
#include <string>
#include <vector>

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/command_body_scope.h"
#include "iag_native_runtime/command_producers.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/sdk_probe.h"
#include "iag_native_runtime/serialization_probe.h"
#include "iag_native_runtime/affordance_probe.h"
#include "iag_native_runtime/native_object_query.h"
#include "iag_native_runtime/native_navigation.h"
#if defined(IAG_NATIVE_RUNTIME_GAME_454)
#include "iag_native_runtime/native_object_profiles_4_5_4.h"
#else
#include "iag_native_runtime/native_object_profiles_4_5_2.h"
#endif

namespace {
using namespace iag::native_runtime;
constexpr std::uint32_t kCountry = 0x03000003U;
constexpr std::uint32_t kColony = 0x04000004U;
constexpr std::uint32_t kZone = 0x05000005U;
constexpr std::uint32_t kDistrict = 0x06000006U;
constexpr std::uint32_t kQueue = 0x07000007U;
constexpr std::uint32_t kOtherQueue = 0x08000008U;

template <typename T> void Put(void* at, std::size_t offset, T value) {
  std::memcpy(static_cast<unsigned char*>(at) + offset, &value, sizeof(value));
}
template <typename T> T Read(const void* at, std::size_t offset) {
  T value{}; std::memcpy(&value, static_cast<const unsigned char*>(at) + offset, sizeof(value)); return value;
}
bool Expect(bool value, const char* message) {
  if (!value) std::cerr << message << '\n';
  return value;
}

std::array<std::uintptr_t, 12> g_table{};
std::array<unsigned char, 6> g_token{0xb8, 0x34, 0x12, 0, 0, 0xc3};
std::uintptr_t g_buildable_vtable = 0;
int g_factories = 0, g_value_dtors = 0, g_deleting_dtors = 0;
int g_children = 0, g_child_dtors = 0, g_validators = 0, g_producers = 0, g_queries = 0;
int g_research_posts = 0;
bool g_rule = true, g_bad_zone = false, g_bad_producer = false, g_throw_producer = false;
bool g_capture_i64 = false;
std::array<std::int64_t, 2> g_populated_i64{};
struct ReferenceArray {
  std::uintptr_t vtable = 0U;
  std::uint32_t* data = nullptr;
  std::int32_t capacity = 0;
  std::int32_t count = 0;
};
static_assert(sizeof(ReferenceArray) == 24U);
struct ExtendedFields {
  std::string text;
  std::string native_text;
  ReferenceArray refs;
  std::uint32_t date = 0U;
  ~ExtendedFields() { delete[] refs.data; }
};
constexpr std::size_t kExtendedOffset = 0x40U;
bool g_extended_fields = false;
std::string g_populated_text, g_populated_native_text;
std::vector<std::uint32_t> g_populated_refs;
std::uint32_t g_populated_date = 0U;
int g_native_text_constructed = 0, g_native_text_destroyed = 0;
void* g_change_date_on_validate = nullptr;
std::size_t g_factory_size = 0x30U;
void* g_last_allocation = nullptr;
std::array<unsigned char, 0x2800> g_country{};
std::array<unsigned char, 0xa0> g_colony{};
std::array<unsigned char, 0x40> g_district{};
std::array<unsigned char, 0x20> g_zone{}, g_queue{}, g_null_building{};
std::array<unsigned char, 0x20> g_other_queue{};
const void* g_scoped_country = nullptr;
const void* g_scoped_object = nullptr;
std::uint32_t g_scoped_id = 0;
int g_scoped_lookups = 0;
bool g_scoped_mismatch = false, g_scoped_mutate = false, g_scoped_all_members = false;

const void* ScopedLookup(const void* country, std::uint32_t id) {
  ++g_scoped_lookups;
  if (g_scoped_mutate) Put(g_country.data(), 0x10cU, std::int32_t{0});
  if (g_scoped_all_members && !g_scoped_mismatch && country == g_scoped_country) {
    const void* const* members = *reinterpret_cast<const void* const* const*>(g_country.data()+0x100U);
    const auto count = *reinterpret_cast<const std::int32_t*>(g_country.data()+0x10cU);
    for (std::int32_t i=0; i<count; ++i) {
      if (members[i] && *reinterpret_cast<const std::uint32_t*>(static_cast<const unsigned char*>(members[i])+0x10U)==id)
        return members[i];
    }
  }
  return !g_scoped_mismatch && country == g_scoped_country && id == g_scoped_id ? g_scoped_object : nullptr;
}

ExtendedFields& Extra(void* object) {
  return *reinterpret_cast<ExtendedFields*>(static_cast<unsigned char*>(object) + kExtendedOffset);
}

void DestroyValue(void* object) {
  ++g_value_dtors;
  if (auto* child = Read<unsigned char*>(object, 0x20U)) {
    ++g_child_dtors; delete[] child;
  }
}
void Delete(void* object) {
  ++g_deleting_dtors; DestroyValue(object);
  if (g_extended_fields) Extra(object).~ExtendedFields();
  if (g_last_allocation == object) g_last_allocation = nullptr;
  ::operator delete(object);
}
void TestPost(void* object, bool network_bypass) {
  if (network_bypass) throw std::runtime_error("research bypassed normal PostCommand policy");
  ++g_research_posts;
  Delete(object);
}
void* Factory() {
  ++g_factories;
  auto* object = ::operator new(g_factory_size);
  g_last_allocation = object;
  std::memset(object, 0, g_factory_size);
  Put(object, 0U, reinterpret_cast<std::uintptr_t>(g_table.data()));
  if (g_extended_fields) new (static_cast<unsigned char*>(object) + kExtendedOffset) ExtendedFields;
  return object;
}
bool Validate(const void* object, void*) {
  ++g_validators;
  if (g_capture_i64) g_populated_i64 = {Read<std::int64_t>(object, 0x30U), Read<std::int64_t>(object, 0x38U)};
  if (g_extended_fields) {
    const auto& extra = Extra(const_cast<void*>(object));
    g_populated_text = extra.text;
    g_populated_native_text = extra.native_text;
    g_populated_refs.clear();
    if (extra.refs.count > 0) g_populated_refs.assign(extra.refs.data, extra.refs.data + extra.refs.count);
    g_populated_date = extra.date;
  }
  if (g_change_date_on_validate) Put(g_change_date_on_validate, 8U, std::uint32_t{12346});
  return Read<std::uint32_t>(object, 0x28U) == kCountry && g_rule;
}

struct Definition { std::array<unsigned char, 16> pad{}; std::string key; };
Definition g_building{{}, "building_fixture"}, g_tech{{}, "tech_fixture"};
struct Slot { std::uint64_t engaged; const void* district; const void* zone; };
void FindSlot(Slot* slot, const void* country, const void* colony, const void* type, bool mode) {
  ++g_queries;
  if (country != g_country.data() || colony != g_colony.data() || type != &g_building || mode) throw std::runtime_error("wrong query context");
  *slot = {1U, g_district.data(), g_bad_zone ? g_queue.data() : g_zone.data()};
}
void* Produce(void* destination, std::uint32_t country, const void* colony, const void* zone,
              const void* type, const void* building, bool mode) {
  ++g_producers;
  if (g_throw_producer) throw std::runtime_error("fixture constructor failed");
  if (country != kCountry || colony != g_colony.data() || zone != g_zone.data() ||
      type != &g_building || building != g_null_building.data() || mode) throw std::runtime_error("wrong producer ABI/arguments");
  auto* child = new unsigned char[0x20U]{}; ++g_children;
  Put(child, 0U, g_buildable_vtable);
  Put(child, 8U, type); Put(child, 0x10U, kColony); Put(child, 0x14U, kZone);
  Put(child, 0x18U, UINT32_MAX);
  Put(destination, 0U, reinterpret_cast<std::uintptr_t>(g_table.data()));
  Put(destination, 0x20U, child); Put(destination, 0x28U, country);
  Put(destination, 0x2cU, g_bad_producer ? UINT32_MAX : kQueue);
  return destination;
}
bool CanResearch(const void* status, const void* technology, void*) {
  ++g_queries;
  if (status != g_country.data() + 0x15e0U || technology != &g_tech) throw std::runtime_error("wrong research context");
  return g_rule;
}
void TextConstruct(void* value, const char* text) { new (value) std::string(text); }
void TextDestroy(void* value) { static_cast<std::string*>(value)->~basic_string(); }
void TextAssign(void* value, const char* text) { *static_cast<std::string*>(value) = text; }
void NativeTextConstruct(void* value, const char* text, bool literal) {
  if (!literal) throw std::runtime_error("native text literal mode was lost");
  new (value) std::string(text);
  ++g_native_text_constructed;
}
void NativeTextMove(void* value, void* source) {
  *static_cast<std::string*>(value) = std::move(*static_cast<std::string*>(source));
}
void NativeTextDestroy(void* value) {
  ++g_native_text_destroyed;
  TextDestroy(value);
}
void* InsertReference(void* value, int index) {
  auto& refs = *static_cast<ReferenceArray*>(value);
  if (index != refs.count || index < 0 || index >= 16) return nullptr;
  auto* next = new std::uint32_t[static_cast<std::size_t>(index + 1)];
  for (int i = 0; i < index; ++i) next[i] = refs.data[i];
  delete[] refs.data;
  refs.data = next;
  refs.capacity = refs.count = index + 1;
  return &refs.data[index];
}
std::string TextWire(std::string_view text) {
  constexpr char hex[] = "0123456789abcdef";
  std::string result = "hex:";
  for (const unsigned char c : text) {
    result += hex[c >> 4U];
    result += hex[c & 0x0fU];
  }
  return result;
}
const char* TextData(const void* value) { return static_cast<const std::string*>(value)->data(); }
int TextSize(const void* value) { return static_cast<int>(static_cast<const std::string*>(value)->size()); }

struct Entry { std::uintptr_t pad; const void* object; };
struct ObjectDb { std::array<unsigned char, 24> pad{}; const Entry* entries; std::uint32_t count; };
struct DefinitionDb { std::array<unsigned char, 0x50> pad{}; const void* const* data; std::uint32_t capacity; std::int32_t count; };

FunctionAnchor Anchor(const char* name, std::uintptr_t address, std::array<unsigned char, 16>& prefix) {
  std::memcpy(prefix.data(), reinterpret_cast<const void*>(address), prefix.size());
  return {name, address, prefix.data(), prefix.size()};
}

// Test-only stdio transport for the real Python codec and C++ probe/Builder.
// All function pointers, objects and database entries belong to this fixture.
int ConstraintWireFixture(const GameApi& game, const RecoveredSdk& sdk, const void* state) {
  std::cout << "{\"world_identity\":" << reinterpret_cast<std::uintptr_t>(state)
            << ",\"game_date\":12345,\"country_id\":" << kCountry << ",\"queue_id\":" << kQueue
            << ",\"catalog\":" << DescribeRecoveredCommands(sdk, 1U, 99U) << "}\n" << std::flush;
  std::string line;
  while (std::getline(std::cin, line)) {
    std::vector<std::string> fields;
    std::size_t start = 0U;
    for (;;) {
      const auto end = line.find('\t', start);
      fields.push_back(line.substr(start, end == std::string::npos ? end : end - start));
      if (end == std::string::npos) break;
      start = end + 1U;
    }
    if (fields.size() != 14U || fields[0] != "IAG1" || fields[2] != "validate_recovered_command" ||
        fields[4] != sdk.commands.front().name || fields[7] != "constraint_plan") return 2;
    auto candidate = ParseRecoveredConstraintCandidate(std::span<const std::string>(fields).subspan(8U));
    if (!candidate || candidate->expected_instance != 99U) return 2;
    RecoveredProbeOptions options{}; options.constraint_candidate = &*candidate;
    const int before = g_factories;
    const auto result = ProbeRecoveredCommand(game, sdk, fields[4], options);
    for (const auto& binding : candidate->bindings) {
      if (g_capture_i64 && binding.storage_kind == "i64") {
        const auto index = binding.field == "point.x" ? 0U : 1U;
        if (g_populated_i64[index] != std::stoll(binding.value)) return 3;
      }
    }
    if (g_factories != before + 1 || g_factories != g_deleting_dtors || g_producers != 0) return 3;
    std::cout << "IAG1\t" << fields[1] << '\t' << fields[2] << '\t' << result.outcome << '\t'
              << sdk.build_id << '\t' << fields[3] << '\t' << result.payload << '\t' << result.detail
              << '\n' << std::flush;
  }
  return 0;
}
}  // namespace

int main(int argc, char** argv) {
  if(argc==2 && std::string_view(argv[1])=="--member-scope") {
    for(std::string line;std::getline(std::cin,line);) {
      const auto bytes=DecodeSerializedProbeBody(line);
      const auto scope=bytes?CanonicalCommandMembers(*bytes):std::nullopt;
      std::cout<<(scope?BodyDigestSha256(scope->canonical):"rejected")<<std::endl;
    }
    return 0;
  }
  bool ok = true;
  {
    BuildProfile profile{};
    profile.platform_id = "linux-x86_64";
    profile.build_id = object_profiles::kBuild.data();
    std::array<unsigned char, 64> image{};
    std::vector<std::array<unsigned char, 32>> objects(600U);
    std::vector<Entry> entries(600U);
    for (std::uint32_t i = 0; i < objects.size(); ++i) {
      Put(objects[i].data(), 16U, 0x04000000U + i);
      entries[i] = {0U, objects[i].data()};
    }
    entries[0].object = nullptr;
    ObjectDb database{{}, entries.data(), static_cast<std::uint32_t>(entries.size())};
    Put(image.data(), 8U, &database);
    const RecoveredObjectDatabase definitions[] = {{"CCountry", 8U, 24U, 16U},
        {"CReferenceOnlyFixture", 8U, 24U, 16U}};
    RecoveredSdk sdk{};
    sdk.build_id = object_profiles::kBuild;
    sdk.binary_sha256 = object_profiles::kBinary;
    sdk.metadata_fingerprint = object_profiles::kSdk;
    sdk.object_databases = definitions;
    GameApi game(reinterpret_cast<std::uintptr_t>(image.data()), profile);
    const ObjectDatabaseProfile object_db{8U, 24U, 16U};
    ok &= Expect(game.ReferenceForPdxObject(object_db, objects[599].data()) == 0x04000257U,
        "native pointer-returning getter lost the full reference generation");
    ok &= Expect(game.ReferenceForPdxObject(object_db, nullptr) == UINT32_MAX,
        "native null getter result became a valid country zero");
    Put(image.data(), 24U, objects[0].data());
    ok &= Expect(game.ReferenceForPdxObject(object_db, objects[0].data()) == UINT32_MAX,
        "typed database sentinel became a valid reference");
    Put(image.data(), 24U, static_cast<void*>(nullptr));
    NativeObjectQuery query{"CCountry", 0U, "enumerate", "-", 0U};
    query.time_budget_us = kNativeObjectFrozenTimeBudgetUs;
    auto result = InspectNativeObject(game, sdk, query);
    ok &= Expect(result.outcome == "confirmed" && result.payload.find("\"scanned_slots\":600") != std::string::npos &&
        result.payload.find("\"complete\":true") != std::string::npos &&
        result.payload.find(std::to_string(0x04000000U + 599U)) != std::string::npos,
        "native reference scan lost objects after the old global prefix");
    query.native_type = "CReferenceOnlyFixture";
    result = InspectNativeObject(game, sdk, query);
    ok &= Expect(result.outcome == "confirmed" && result.payload.find("\"complete\":true") != std::string::npos,
        "typed reference enumeration incorrectly requires a recovered Writer");
    query.native_type = "CNoRecoveredDatabase";
    ok &= Expect(InspectNativeObject(game, sdk, query).detail == "native_object_database_missing",
        "reference enumeration accepted an unbound database");
    query.native_type = "CCountry";
    const auto manifest = DescribeRecoveredCommands(sdk, 1U, 2U, &game);
    ok &= Expect(manifest.find("\"native_reference_query_types\":[\"CCountry\",\"CReferenceOnlyFixture\"]") != std::string::npos,
        "manifest omitted independent reference enumeration support");
    query.response_budget = 4096U;
    result = InspectNativeObject(game, sdk, query);
    ok &= Expect(result.outcome == "confirmed" && result.payload.find("\"complete\":false") != std::string::npos &&
        result.payload.find("\"stop_reason\":\"response_budget\"") != std::string::npos,
        "bounded reference scan claimed complete emptiness");
    query.response_budget = kNativeObjectResponseBudget;
    Put(objects[599].data(), 16U, 0x04000002U);
    ok &= Expect(!game.ReferenceForPdxObject(object_db, objects[599].data()),
        "pointer-returning getter accepted another object's reference");
    ok &= Expect(InspectNativeObject(game, sdk, query).detail == "native_reference_database_generation_mismatch",
        "native reference scan accepted an invalid full generation reference");
    query.reference = 1U;
    ok &= Expect(!ValidNativeObjectQuery(query), "enumerator accepted an object address/index selector");
  }
  {
    ok &= Expect(ValidNativeObjectQuery({"CFleet", 0x04000001U, "serialize", "-", 8192U}),
                 "generation-bearing native object query rejected");
    ok &= Expect(ValidNativeObjectQuery({"CFleet", 0U, "accessor", "owner_ref", 0U}), "qualified getter rejected");
    NativeObjectQuery navigation{"CFleet", 0x04000001U, "navigation", "16777218", 0U};
    ok &= Expect(ValidNativeObjectQuery(navigation) && NativeObjectQueryRequiresResearch(navigation),
                 "frozen research navigation rejected");
    for (const auto* invalid : {"-1", "4294967295", "4294967296", "1:2", "01", "0x20", ""}) {
      navigation.accessor=invalid;
      ok &= Expect(!ValidNativeObjectQuery(navigation), "invalid navigation reference accepted");
    }
    navigation.accessor="16777218";
    navigation.require_frozen_date=false;
    ok &= Expect(!ValidNativeObjectQuery(navigation), "running navigation accepted");
    navigation.require_frozen_date=true;
    navigation.native_type="CPlanet";
    ok &= Expect(!ValidNativeObjectQuery(navigation), "wrong navigation receiver accepted");
    NativeObjectQuery selector{"CFleet", 0x02000001U, "accessor", "nearest_shipyard_queue_ref", 0U};
    ok &= Expect(ValidNativeObjectQuery(selector) && NativeObjectQueryRequiresResearch(selector),
                 "selector qualification lost its explicit research gate");
    selector.require_frozen_date = false;
    ok &= Expect(!ValidNativeObjectQuery(selector), "running selector qualification accepted");
    ok &= Expect(!NativeObjectQueryRequiresResearch({"CFleet", 0U, "serialize", "-", 8192U}),
                 "ordinary Writer query unexpectedly invokes a selector");
    ok &= Expect(!ValidNativeObjectQuery({"CColony", 0U, "accessor", "nearest_shipyard_queue_ref", 0U}),
                 "selector accepted an unqualified receiver");
    ok &= Expect(ValidNativeObjectQuery({"CFleet", 0U, "accessor", "is_mobile", 0U}), "qualified mobile predicate rejected");
    ok &= Expect(ValidNativeObjectQuery({"CFleet", 0U, "accessor", "is_space_station", 0U}), "qualified station predicate rejected");
    ok &= Expect(!ValidNativeObjectQuery({"CPlanet", 0U, "accessor", "is_mobile", 0U}), "wrong predicate receiver accepted");
    ok &= Expect(ValidNativeObjectQuery({"CColony", 0U, "accessor", "has_branch_office", 0U}),
        "qualified branch-office predicate rejected");
    ok &= Expect(ValidNativeObjectQuery({"CColony", 0U, "accessor", "branch_office_owner_ref", 0U}),
        "qualified pointer-returning branch-office getter rejected");
    ok &= Expect(!ValidNativeObjectQuery({"CCountry", 0U, "accessor", "branch_office_owner_ref", 0U}),
        "branch-office getter accepted another receiver type");
    for (const auto type : NativeObjectQueryTypes())
      ok &= Expect(ValidNativeObjectQuery({std::string(type), 0x02000001U, "serialize", "-", 524288U}),
                   "compiled Writer profile and query parser disagree");
    ok &= Expect(!ValidNativeObjectQuery({"CSlaveMarketManager", 0U, "serialize", "-", 8192U}),
                 "global manager without a typed reference resolver was invented");
    for (const auto type : NativeObjectRootQueryTypes()) {
      ok &= Expect(ValidNativeObjectQuery({std::string(type), 0U, "serialize_root", "-", 8192U}),
                   "qualified world root rejected");
      ok &= Expect(!ValidNativeObjectQuery({std::string(type), 1U, "serialize_root", "-", 8192U}) &&
                   !ValidNativeObjectQuery({std::string(type), 0U, "accessor", "owner_ref", 0U}),
                   "world manager accepted a fake reference or country owner");
    }
    ok &= Expect(!ValidNativeObjectQuery({"CFleet", 0U, "serialize_root", "-", 8192U}),
                 "typed object accepted as a global root");
    for (const auto& invalid : std::vector<NativeObjectQuery>{
        {"CFleet", UINT32_MAX, "resolve", "-", 0U}, {"CFleet", 1U, "serialize", "-", 524289U},
        {"CFleet", 1U, "accessor", "0x2916560", 0U}, {"CFleet", 1U, "execute", "-", 0U},
        {"CColony", 1U, "accessor", "owner_ref", 0U}, {"Unknown", 1U, "resolve", "-", 0U}})
      ok &= Expect(!ValidNativeObjectQuery(invalid), "unqualified object query accepted");
    const std::vector<unsigned char> bytes{1U, 2U, 3U, 4U};
    const auto whole = BoundNativeObjectBytes(bytes, 8U);
    const auto prefix = BoundNativeObjectBytes(bytes, 2U);
    const auto empty = BoundNativeObjectBytes({}, 8U, "full");
    const std::vector<CBinPath> empty_paths{{0x3c3aU}};
    const auto empty_projection = BoundNativeObjectBytes({}, 8U, "paths", empty_paths);
    ok &= Expect(empty.total_bytes == 0U && empty.prefix.empty() && !empty.truncated &&
        empty.sha256 == SerializedBodySha256({}) && empty_projection.missing_paths == empty_paths &&
        empty_projection.matched_paths == 0U && !empty_projection.truncated && !CanonicalCommandMembers({}),
        "empty object members were confused with an incomplete Command body");
    ok &= Expect(whole.total_bytes == 4U && whole.prefix == bytes && prefix.total_bytes == 4U &&
        prefix.prefix.size() == 2U && prefix.sha256 == whole.sha256 &&
        SerializedBodySha256(prefix.prefix) != prefix.sha256, "prefix budget changed full-object hash");
    bool rejected = false;
    try { (void)BoundNativeObjectBytes(bytes, 0U); } catch (const std::invalid_argument&) { rejected = true; }
    ok &= Expect(rejected, "zero native query budget accepted");
    const auto batch = ParseNativeObjectBatch("CFleet:67108865,CPlanet:2,CCountry:0", 8192U);
    ok &= Expect(batch && batch->size() == 3U && (*batch)[0].reference == 67108865U,
                 "bounded batch lost type or generation");
    for (const auto selectors : {"", "CFleet:1,CFleet:1", "CFleet:4294967296", "CFleet:-1",
        "CFleet:1,", "CFleet:1junk", "CFleet:0x1", "Unqualified:1"})
      ok &= Expect(!ParseNativeObjectBatch(selectors, 8192U), "malformed or over-budget query batch accepted");
    ok &= Expect(ParseNativeObjectBatch("CFleet:1,CPlanet:2,CCountry:0,CColony:3",524288U).has_value(),
                 "wire parser imposed the retired 24 KiB combined bound");
    const auto paths=ParseNativeObjectPaths("100/101+102");
    ok &= Expect(paths && paths->size()==2U && paths->at(0)==CBinPath{100U,101U}, "token path parse lost nesting");
    for (const auto invalid : {"", "100/", "+100", "100+", "100/1", "100+100", "65536", "-1", "100//101"})
      ok &= Expect(!ParseNativeObjectPaths(invalid), "invalid token path accepted");
    ok &= Expect(ParseNativeObjectBatch("CFleet:1~100/101+102,CCountry:0~100",4096U,"paths").has_value(),
                 "per-object path selectors rejected");
    ok &= Expect(!ParseNativeObjectBatch("CFleet:1",4096U,"paths"), "paths without a selector accepted");
    const auto compact = ParseNativeObjectBatch("v2;CFleet~100/101+102:67108865+83886082;CCountry~100:0;CFleet~102:3",4096U,"paths");
    ok &= Expect(compact && compact->size()==4U && compact->at(1).reference==83886082U &&
        compact->at(1).paths==*paths && compact->at(2).native_type=="CCountry" &&
        compact->at(3).paths==std::vector<CBinPath>{{102U}}, "grouped selectors lost order, generation or per-run paths");
    const auto selected_parameters = ParseNativeObjectBatch(
        "v3;CCountry~100:0;CFleet!nearest_shipyard_queue_ref~100/101:4261412865+4261412866",4096U,"paths");
    ok &= Expect(selected_parameters && selected_parameters->size()==3U && selected_parameters->at(2).reference==0xfe000002U &&
        selected_parameters->at(1).parameter_selectors==std::vector<std::string>{"nearest_shipyard_queue_ref"} &&
        selected_parameters->at(2).paths==std::vector<CBinPath>{{100U,101U}} &&
        !NativeObjectQueryRequiresResearch(selected_parameters->at(0)) && !NativeObjectQueryRequiresResearch(selected_parameters->at(1)),
        "qualified same-Idle selection lost the receiver, paths, full generation or read-only scope");
    if (selected_parameters) {
      auto running=selected_parameters->at(1);
      running.require_frozen_date=false;
      ok &= Expect(!ValidNativeObjectQuery(running),"running explicit parameter selector accepted");
    }
    for (const auto invalid : {
        "v3;CFleet!:1", "v3;CFleet!nearest_shipyard_queue_ref+:1", "v3;CFleet!unknown:1",
        "v3;CFleet!owner_ref:1", "v3;CColony!nearest_shipyard_queue_ref:1",
        "v3;CFleet!nearest_shipyard_queue_ref+nearest_shipyard_queue_ref:1",
        "v3;CMarket!nearest_shipyard_queue_ref:@", "v2;CFleet!nearest_shipyard_queue_ref:1"})
      ok &= Expect(!ParseNativeObjectBatch(invalid,4096U),"unqualified explicit parameter selector accepted");
    const auto profiles = NativeParameterSelectorProfilesJson();
#if defined(IAG_NATIVE_RUNTIME_GAME_454)
    constexpr auto selector_rva = "\"function_rva\":26102752";
#else
    constexpr auto selector_rva = "\"function_rva\":44059440";
#endif
    ok &= Expect(profiles.find(selector_rva)!=std::string::npos &&
        profiles.find("\"research_only\":false")!=std::string::npos &&
        profiles.find("\"receiver_type\":\"CFleet\"")!=std::string::npos,
        "selector manifest differs from its compiled qualification boundary");
    for (const auto invalid : {"v2;", "v2;CFleet:1;", "v2;CFleet:1+", "v2;CFleet:+1",
        "v2;CFleet:1++2", "v2;CFleet:4294967295", "v2;CFleet:4294967296", "v2;CFleet:1;CFleet:1",
        "v2;CFleet:1+1", "v2;CFleet:-1", "v2;CFleet~100:1", "v2;Unknown:1", "v2;CFleet:1junk"})
      ok &= Expect(!ParseNativeObjectBatch(invalid,4096U), "invalid grouped selector accepted");
    std::string large_selectors="v2;CFleet~100/101+102:";
    for (unsigned i=0;i<4096U;++i) {
      if (i) large_selectors+='+';
      large_selectors+=std::to_string(0xfe000000U+i);
    }
    const auto large_batch = ParseNativeObjectBatch(large_selectors,4096U,"paths");
    ok &= Expect(large_batch && large_batch->size()==4096U && large_batch->back().reference==0xfe000fffU,
                 "complete grouped snapshot retained the legacy wire prefix limit");
    ok &= Expect(!ParseNativeObjectBatch("v2;CFleet:"+std::string(60000U,'1'),4096U), "grouped wire budget bypassed");
    const auto roots = ParseNativeObjectBatch("v2;CCountry:0;CSlaveMarketManager:@;CMarket:@",4096U);
    ok &= Expect(roots && roots->size()==3U && (*roots)[1].operation=="serialize_root" &&
        (*roots)[2].operation=="serialize_root" && (*roots)[0].operation=="serialize",
        "world roots must share the typed snapshot without fabricated references");
    for (const auto invalid : {"v2;CCountry:@", "v2;CMarket:0", "v2;CMarket:@+0",
        "v2;CMarket:@;CMarket:@", "CMarket:@", "v2;CMarket:@@"})
      ok &= Expect(!ParseNativeObjectBatch(invalid,4096U), "invalid world-root batch selector accepted");
    const auto unresolved = NativeObjectUnresolvedJson(
        {"CFleet",0xfe000001U,"serialize","-",8192U}, std::string(64U,'a'),0x03000002U,9U,10U,11U,12U,true);
    ok &= Expect(unresolved.find("\"resolved\":false")!=std::string::npos &&
        unresolved.find("\"reference\":4261412865")!=std::string::npos &&
        unresolved.find("\"tick\":12")!=std::string::npos &&
        unresolved.find("native_object_reference_stale")!=std::string::npos &&
        unresolved.find("data_hex")==std::string::npos && unresolved.find("sha256")==std::string::npos,
        "stale selector was disguised as a complete serialized object");
    rejected=false;
    try { (void)NativeObjectUnresolvedJson({"CFleet",UINT32_MAX,"serialize","-",8192U},
        std::string(64U,'a'),0U,9U,10U,11U,12U,true); }
    catch (const std::invalid_argument&) { rejected=true; }
    ok &= Expect(rejected,"unresolved selector discarded full-reference validation");
    std::vector<unsigned char> members;
    const auto word=[&](unsigned n) {
      members.push_back(static_cast<unsigned char>(n&255U));
      members.push_back(static_cast<unsigned char>(n>>8U));
    };
    word(100);word(1);word(3);word(101);word(1);word(0x17);word(4);
    word(3);word(4);  // Braces are string bytes, not scopes.
    word(4);word(102);word(1);word(0x14);word(0xffff);word(0xffff);
    const auto selected=BoundNativeObjectBytes(members,4096U,"paths",*paths);
    ok &= Expect(selected.selections.size()==2U && selected.missing_paths.empty() && !selected.truncated &&
        selected.selections[0].path==CBinPath{100U,101U}, "path lexer interpreted string bytes as braces");
    const auto limited=BoundNativeObjectBytes(members,1U,"paths",*paths);
    ok &= Expect(limited.selections.empty() && limited.matched_paths==2U && limited.truncated,
                 "partial field was presented as complete path data");
    const auto broken=std::span<const unsigned char>(members).first(19U);
    ok &= Expect(!SelectCBinPaths(broken,*paths), "incomplete CBin was accepted");
    std::vector<unsigned char> repeated;
    for (int i=0;i<1000;++i) { repeated.insert(repeated.end(),members.begin(),members.end()); }
    const auto bounded=BoundNativeObjectBytes(repeated,524288U,"paths",*paths,4096U);
    ok &= Expect(bounded.truncated && bounded.selections.size()<10U && bounded.matched_paths==2000U,
                 "path metadata bypassed response budget");
    const auto full=BoundNativeObjectBytes(repeated,524288U,"full",{},4096U);
    ok &= Expect(full.truncated && full.prefix.size()==1024U && full.effective_max_bytes==1024U,
                 "full content bypassed response budget");
    members.clear();
    word(100);word(1);word(3);
    word(0x17);word(1);members.push_back('k');word(1);word(3);
    word(101);word(1);word(0x14);word(1);word(0);word(4);
    word(3);word(101);word(1);word(0x14);word(2);word(0);word(4);
    word(4);word(101);word(1);word(0x14);word(3);word(0);
    const CBinPath sibling_paths[]={{100U,101U},{101U}};
    const auto siblings=SelectCBinPaths(members,sibling_paths);
    ok &= Expect(siblings && siblings->size()==3U && siblings->at(0).path==sibling_paths[0] &&
        siblings->at(1).path==sibling_paths[0] && siblings->at(2).path==sibling_paths[1],
        "mutable path leaked across anonymous, dynamic-key or sibling scopes");
    auto unterminated=members;
    unterminated.resize(unterminated.size()-1U);
    ok &= Expect(!SelectCBinPaths(unterminated,sibling_paths), "truncated scalar accepted by path projection");
  }
  {
    RecoveredField fields[] = {
        {"actor","ref","CCountry",28U,4U,true},
        {"definition","definition_pointer","",32U,8U,true,"CTraditionType"}};
    RecoveredCommand metadata{};
    metadata.class_name = "CCountryActivateTraditionCommand";
    metadata.size = 40U;
    metadata.fields = fields;
    ok &= Expect(QualifiedAffordanceLayout(metadata,"tradition_is_possible"),"typed diagnostic family rejected");
    ok &= Expect(!QualifiedAffordanceLayout(metadata,"economy_can_buy") &&
        !IsQualifiedAffordanceFamily("arbitrary_native_call"),"diagnostic family broadened");
    fields[1].native_type = "CString";
    ok &= Expect(!QualifiedAffordanceLayout(metadata,"tradition_is_possible"),"definition ABI mismatch accepted");
    fields[1].native_type = "CTraditionType";
    fields[1].offset = 36U;
    ok &= Expect(!QualifiedAffordanceLayout(metadata,"tradition_is_possible"),"out-of-bounds Reader field accepted");
    fields[1] = fields[0];
    ok &= Expect(!QualifiedAffordanceLayout(metadata,"tradition_is_possible"),"ambiguous Country field accepted");
  }
  {
    BuildProfile p{};
    p.platform_id="linux-x86_64";p.build_id="121ecb516cbc5f1d39917fbcc36620534384e2c2";
    std::vector<unsigned char> image(0x5800000U);
    p.core.image_size=image.size();p.core.text_size=image.size();
    p.move_fleet.fleet_get_controller_ref=0x2916560U;
    constexpr unsigned char fleet_getter[]={0x8b,0x87,0x48,0x04,0,0,0xc3};
    std::memcpy(image.data()+0x2916560U,fleet_getter,sizeof(fleet_getter));
    constexpr unsigned char leader[] = {0x8b,0x87,0xd8,0x00,0x00,0x00,0xc3};
    std::memcpy(image.data()+0x1d088a0U, leader, sizeof(leader));
    constexpr unsigned char army[] = {0x48,0x8b,0x05,0xf1,0x54,0x50,0x03,0x48,0x85,0xc0,0x74,0x2a,0x8b,0x8f,0x6c,0x01,0x00,0x00,0x89,0xca,0x81,0xe2,0xff,0xff,0xff,0x00,0x3b,0x50,0x20,0x73,0x17,0x48,0x8b,0x40,0x18,0x48,0xc1,0xe2,0x04,0x48,0x8b,0x44,0x10,0x08,0x48,0x85,0xc0,0x74,0x05,0x39,0x48,0x20,0x74,0x07,0x48,0x8b,0x05,0x4b,0x01,0x50,0x03,0xc3};
    std::memcpy(image.data()+0x222d090U, army, sizeof(army));
    constexpr unsigned char faction[] = {0x89,0x77,0x20,0xc3};
    std::memcpy(image.data()+0x1e8e810U, faction, sizeof(faction));
    constexpr unsigned char ship[] = {0x48,0x8b,0x0d,0x81,0x10,0xc6,0x02,0x48,0x85,0xc9,0x74,0x2a,0x8b,0x87,0xc0,0x09,0x00,0x00,0x89,0xc2,0x81,0xe2,0xff,0xff,0xff,0x00,0x3b,0x51,0x20,0x73,0x17,0x48,0x8b,0x49,0x18,0x48,0xc1,0xe2,0x04,0x48,0x8b,0x7c,0x11,0x08,0x48,0x85,0xff,0x74,0x05,0x39,0x47,0x30,0x74,0x07,0x48,0x8b,0x3d,0x53,0x10,0xc6,0x02,0xe9,0x2e,0xa5,0xe4,0xff};
    std::memcpy(image.data()+0x2acbff0U, ship, sizeof(ship));
    constexpr unsigned char planet[] = {0x8b,0x87,0xa8,0x04,0x00,0x00,0xc3};
    std::memcpy(image.data()+0x1a4e830U, planet, sizeof(planet));
    constexpr unsigned char starbase_prefix[] = {0x48,0x8b,0x0d,0xe9,0xfa,0x70,0x03,0x48,0x85,0xc9,0x74,0x2a,0x8b,0x87,0x98,0x00};
    p.object_ownership = {
      {"leader",0x1d088a0U,leader,sizeof(leader)},
      {"army",0x222d090U,army,sizeof(army)},
      {"faction",0x1e8e810U,faction,sizeof(faction)},
      {"ship",0x2acbff0U,ship,sizeof(ship)},
      {"planet",0x1a4e830U,planet,sizeof(planet)},
      {"starbase",33697424U,starbase_prefix,sizeof(starbase_prefix)}};
    constexpr std::uint32_t country=0x03000000U, ref=0x04000000U;
    std::array<unsigned char,0x1000> object{},fleet{},colony{},starbase{};
    std::array<unsigned char,0x2800> actor{},other_actor{};
    Put(object.data(),0x10U,ref);Put(fleet.data(),0x10U,ref);Put(actor.data(),0x10U,country);
    Put(fleet.data(),0x448U,country);
    std::array<Entry,1> object_entries{{{0U,object.data()}}},fleet_entries{{{0U,fleet.data()}}},
        colony_entries{{{0U,colony.data()}}},starbase_entries{{{0U,starbase.data()}}};
    std::array<Entry,2> actor_entries{{{0U,actor.data()},{0U,other_actor.data()}}};
    ObjectDb object_db{{},object_entries.data(),1U},fleet_db{{},fleet_entries.data(),1U},actor_db{{},actor_entries.data(),2U},
        colony_db{{},colony_entries.data(),1U},starbase_db{{},starbase_entries.data(),1U};
    Put(image.data(),0x1000U,&object_db);Put(image.data(),0x1020U,&fleet_db);Put(image.data(),0x1040U,&actor_db);
    Put(image.data(),0x1060U,&colony_db);Put(image.data(),0x10a0U,&starbase_db);
    const RecoveredObjectDatabase databases[]={
      {"CLeader",0x1000U,0x1080U,0x10U},{"CArmy",0x1000U,0x1080U,0x10U},
      {"CPopFaction",0x1000U,0x1080U,0x10U},{"CShip",0x1000U,0x1080U,0x10U},
      {"CPlanet",0x1000U,0x1080U,0x10U},{"CFleet",0x1020U,0x1080U,0x10U},
      {"CCountry",0x1040U,0x1080U,0x10U},{"CColony",0x1060U,0x1080U,0x10U},
      {"CStarbase",0x10a0U,0x1080U,0x10U}};
    RecoveredSdk actor_sdk{};actor_sdk.build_id=p.build_id;actor_sdk.object_databases=databases;
    GameApi game(reinterpret_cast<std::uintptr_t>(image.data()),p);
    const std::pair<std::string_view,std::size_t> projections[]={
      {"CLeader",0xd8U},{"CArmy",0x16cU},{"CPopFaction",0x20U},{"CPlanet",0x4a8U},{"CShip",0x9c0U}};
    for(const auto& [type,offset]:projections) {
      Put(object.data(),offset,type=="CShip"?ref:country);
      ok &= Expect(NativeObjectCountryRef(game,actor_sdk,type,ref)==std::optional<std::uint32_t>{country},
                   "Recovered object Country discarded generation or relationship");
      ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,type,ref+0x01000000U),"Stale object generation accepted");
      Put(object.data(),offset,type=="CShip"?ref+0x01000000U:country+0x01000000U);
      ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,type,ref),"Stale Country/intermediate Fleet generation accepted");
      Put(object.data(),offset,type=="CShip"?ref:country);
    }
    const auto code = [&](std::uintptr_t rva, std::string_view hex) {
      for (std::size_t i = 0U; i < hex.size(); i += 2U)
        image[rva+i/2U] = static_cast<unsigned char>(std::stoul(std::string(hex.substr(i,2U)),nullptr,16));
    };
    code(42353264U,"50488bbf700f0000e833190700488b084889c758ff6160");
    code(42818480U,"4883ec184889f848897c241048c1e81d25f8070000488d0d2c5e9902488d7c2408488d742410ff14084883c418c3");
    code(42840736U,"488b0d6187e5024885c974268b0689c281e2ffffff003b51207317488b491848c1e204488b4c11084885c974053941187407488b0d0f1de502488d41204885c9480f44c1c3");
    code(42840816U,"488b0d8976e5024885c974268b0689c281e2ffffff003b51207317488b491848c1e204488b4c11084885c974053941187407488b0d371de502488d41404885c9480f44c1c3");
    code(27494128U,"8b87b0000000c3");
    code(27594496U,"488b0d71c1cd034885c9742a8b878009000089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947307407488b3d43c1cd03e9fe69ec00");
    code(0x2917940U,"8b874c040000c3");
    std::array<std::vector<unsigned char>,7> binding_bytes;
    std::size_t binding_index=0;
    const auto bind=[&](std::uintptr_t rva,std::size_t size) {
      auto& bytes=binding_bytes[binding_index++];
      bytes.assign(image.begin()+rva,image.begin()+rva+size);
      return FunctionAnchor{"fixture",rva,bytes.data(),bytes.size()};
    };
    p.colony_carrier.getter=bind(42353264U,23);
    p.colony_carrier.lookup=bind(42818480U,46);
    p.colony_carrier.planet_visitor=bind(42840736U,69);
    p.colony_carrier.ship_visitor=bind(42840816U,69);
    p.colony_carrier.planet_owner=bind(27494128U,7);
    p.colony_carrier.ship_owner=bind(27594496U,66);
    p.navigation.fleet_owner=bind(0x2917940U,7);
    p.colony_carrier.dispatch_table=86424056U;
    p.colony_carrier.planet_interface_vtable=86462576U+912U;
    p.colony_carrier.ship_interface_vtable=86468016U+992U;
    {
      constexpr std::uint32_t owner=0x05000001U;
      Put(other_actor.data(),0x10U,owner);
      Put(fleet.data(),0x44cU,owner);
      Put(object.data(),0x9c0U,ref);
      ok &= Expect(NativeObjectRoleCountryRef(game,actor_sdk,"CFleet",ref,"owned")==
          std::optional<std::uint32_t>{owner},"Fleet ownership confused with controller");
      ok &= Expect(NativeObjectRoleCountryRef(game,actor_sdk,"CShip",ref,"owned")==
          std::optional<std::uint32_t>{owner},"Ship ownership did not inherit full Fleet reference");
      ok &= Expect(NativeObjectRoleCountryRef(game,actor_sdk,"CShip",ref,"controlled")==
          std::optional<std::uint32_t>{country},"Ship control confused with ownership");
      const RecoveredField subjects[]={{"first","ref","CFleet",28U,4U,true},
          {"ships","reference_array","CShip",32U,24U,true}};
      RecoveredCommand command{};command.fields=subjects;
      RecoveredConstraintCandidate candidate{};
      candidate.bindings={{"first","ref",std::to_string(ref)},{"ships","reference_array",std::to_string(ref)}};
      const auto selector="object_roles.controlled.first:controlled.ships";
      ok &= Expect(NativeRoleActorMatches(game,actor_sdk,command,candidate,selector,country),
          "Qualified multi-object actor rejected");
      ok &= Expect(!NativeRoleActorMatches(game,actor_sdk,command,candidate,
          "object_roles.owned.first:controlled.ships",country),"Conflicting owner/controller accepted");
      Put(fleet.data(),0x448U,owner);
      ok &= Expect(!NativeRoleActorMatches(game,actor_sdk,command,candidate,selector,country),
          "Changed controller was not rechecked");
      Put(fleet.data(),0x448U,country);
      for (const auto value:{"object_roles.","object_roles.host.first","object_roles.controlled.missing",
           "object_roles.controlled.first:owned.first","object_roles.controlled.ships:controlled.first",
           "object_roles.controlled.first:"})
        ok &= Expect(!NativeRoleActorMatches(game,actor_sdk,command,candidate,value,country),
            "Malformed actor role selector accepted");
      for (const auto& value:{std::string{},std::to_string(ref)+","+std::to_string(ref),
           std::to_string(ref+0x01000000U)}) {
        candidate.bindings[1].value=value;
        ok &= Expect(!NativeRoleActorMatches(game,actor_sdk,command,candidate,selector,country),
            "Empty, repeated or stale subject accepted");
      }
      image[0x2917940U]=0U;
      ok &= Expect(!NativeObjectRoleCountryRef(game,actor_sdk,"CFleet",ref,"owned"),
          "Changed native owner signature accepted");
      code(0x2917940U,"8b874c040000c3");
      Put(fleet.data(),0x44cU,country);
    }
    code(33697424U,"488b0de9fa70034885c9742a8b879800000089c281e2ffffff003b51207317488b491848c1e204488b7c11084885ff74053947187407488b3d93a17003488b07ffa0b0000000");
    const auto address = [&](std::uintptr_t rva) { return reinterpret_cast<std::uintptr_t>(image.data()+rva); };
    Put(image.data(),86424056U,address(42840736U));
    Put(image.data(),86424064U,address(42840816U));
    Put(image.data(),86462576U+912U+0x60U,address(27494128U));
    Put(image.data(),86468016U+992U+0x60U,address(27594496U));
    Put(object.data(),0x20U,address(86462576U+912U));
    Put(object.data(),0x40U,address(86468016U+992U));
    Put(object.data(),0xd0U,country);
    Put(colony.data(),0x10U,ref);Put(starbase.data(),0x10U,ref);
    Put(colony.data(),0xf70U,std::uint64_t{ref});
    std::array<std::uint32_t,2> owned{ref,ref};
    p.producer_queries.owned_colonies_data_offset=0x2690U;
    p.producer_queries.owned_colonies_count_offset=0x269cU;
    Put(actor.data(),0x2690U,owned.data());Put(actor.data(),0x269cU,std::int32_t{1});
    const auto colony_country = [&]() { return NativeObjectCountryRef(game,actor_sdk,"CColony",ref); };
    ok &= Expect(colony_country()==std::optional<std::uint32_t>{country},"Planet-carried Colony owner not resolved");
    ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,"CColony",ref+0x01000000U),"Stale Colony generation accepted");
    Put(actor.data(),0x269cU,std::int32_t{0});
    ok &= Expect(!colony_country(),"Colony absent from current Country membership accepted");
    Put(actor.data(),0x269cU,std::int32_t{2});
    ok &= Expect(!colony_country(),"Duplicate Country Colony membership accepted");
    Put(actor.data(),0x269cU,std::int32_t{4097});
    ok &= Expect(!colony_country(),"Unbounded Country Colony membership accepted");
    Put(actor.data(),0x269cU,std::int32_t{1});owned[0]=ref+0x01000000U;
    ok &= Expect(!colony_country(),"Stale membership full reference accepted");
    owned[0]=ref;Put(actor.data(),0x2690U,static_cast<const void*>(nullptr));
    ok &= Expect(!colony_country(),"Null membership storage accepted");
    Put(actor.data(),0x2690U,owned.data());
    Put(colony.data(),0xf70U,std::uint64_t{ref+0x01000000U});
    ok &= Expect(!colony_country(),"Stale Colony carrier generation accepted");
    Put(colony.data(),0xf70U,(std::uint64_t{2}<<32U)|ref);
    ok &= Expect(!colony_country(),"Unknown Colony carrier variant accepted");
    Put(colony.data(),0xf70U,std::uint64_t{ref});
    Put(object.data(),0x20U,address(86462576U));
    ok &= Expect(!colony_country(),"Wrong Colony carrier secondary vptr accepted");
    Put(object.data(),0x20U,address(86462576U+912U));
    Put(image.data(),86462576U+912U+0x60U,address(27494128U)+1U);
    ok &= Expect(!colony_country(),"Wrong Colony owner virtual target accepted");
    Put(image.data(),86462576U+912U+0x60U,address(27494128U));
    Put(image.data(),86424056U,address(42840816U));
    ok &= Expect(!colony_country(),"Wrong Colony carrier dispatch accepted");
    Put(image.data(),86424056U,address(42840736U));
    image[42353264U]=0;
    ok &= Expect(!colony_country(),"Changed Colony getter signature accepted");
    image[42353264U]=0x50;
    Put(object.data(),0xd0U,country+0x01000000U);
    ok &= Expect(!colony_country(),"Stale carrier owner Country accepted");
    Put(object.data(),0xd0U,country);
    constexpr std::uint32_t controller=0x05000001U;
    Put(other_actor.data(),0x10U,controller);
    Put(fleet.data(),0x44cU,country);Put(fleet.data(),0x448U,controller);
    Put(colony.data(),0xf70U,(std::uint64_t{1}<<32U)|ref);
    ok &= Expect(colony_country()==std::optional<std::uint32_t>{country},"Ship-carried Colony confused owner with controller");
    Put(object.data(),0x9c0U,ref+0x01000000U);
    ok &= Expect(!colony_country(),"Stale carrier Fleet generation accepted");
    Put(object.data(),0x9c0U,ref);
    Put(fleet.data(),0x44cU,country+0x01000000U);
    ok &= Expect(!colony_country(),"Stale Fleet owner generation accepted");
    Put(fleet.data(),0x44cU,country);
    Put(starbase.data(),0x98U,ref);Put(object.data(),0U,address(0x1200U));
    Put(image.data(),0x1200U+0xb0U,address(0x2acbff0U));
    const auto starbase_country = [&]() { return NativeObjectCountryRef(game,actor_sdk,"CStarbase",ref); };
    ok &= Expect(starbase_country()==std::optional<std::uint32_t>{controller},"Starbase station Ship controller not resolved");
    Put(image.data(),0x1200U+0xb0U,address(0x2acbff0U)+1U);
    ok &= Expect(!starbase_country(),"Wrong station Ship virtual target accepted");
    Put(image.data(),0x1200U+0xb0U,address(0x2acbff0U));
    Put(starbase.data(),0x98U,ref+0x01000000U);
    ok &= Expect(!starbase_country(),"Stale station Ship full reference accepted");
    Put(starbase.data(),0x98U,ref);image[33697424U]=0;
    ok &= Expect(!starbase_country(),"Changed Starbase getter signature accepted");
    image[33697424U]=0x48;
    image[0x1d088a0U]=0;
    ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,"CLeader",ref),"Changed object getter accepted");
    ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,"CArchaeologicalSite",ref),"Historical excavator treated as current actor");
    p.build_id="d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46";
    ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,"CArmy",ref),"Cross-build SDK accepted by ownership projection");
    actor_sdk.build_id=p.build_id;
    Put(object.data(),0x16cU,country);
    ok &= Expect(NativeObjectCountryRef(game,actor_sdk,"CArmy",ref)==std::optional<std::uint32_t>{country},
        "Exact configured ownership projection still hard-coded to an older build");
    p.object_ownership.faction={};
    ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,"CPopFaction",ref),"Unrecovered ownership binding accepted");
    p.build_id="unreviewed";
    ok &= Expect(!NativeObjectCountryRef(game,actor_sdk,"CArmy",ref),"Unreviewed object query build accepted");
    const auto ids=DecodeRecoveredReferenceIds("16777217,33554434");
    ok &= Expect(ids && ids->size()==2U && ids->back()==33554434U,"Shared actor array parser lost generation");
    for(const auto bad:{"","1,1","1,","-1","4294967295","01","1 2"})
      ok &= Expect(!DecodeRecoveredReferenceIds(bad),"Malformed actor reference array accepted");
  }
  {
    BuildProfile fleet_profile{};
    fleet_profile.platform_id = "linux-x86_64";
    fleet_profile.build_id = "121ecb516cbc5f1d39917fbcc36620534384e2c2";
    std::array<unsigned char, 32> image{};
    constexpr unsigned char getter[] = {0x8b, 0x87, 0x48, 0x04, 0, 0, 0xc3};
    std::memcpy(image.data() + 8, getter, sizeof(getter));
    fleet_profile.core.text_rva = 8U; fleet_profile.core.text_size = sizeof(getter);
    fleet_profile.move_fleet.fleet_get_controller_ref = 8U;
    std::array<unsigned char, 0x450> fleet{};
    Put(fleet.data(), 0x448U, kCountry);
    GameApi fleet_game(reinterpret_cast<std::uintptr_t>(image.data()), fleet_profile);
    ok &= Expect(fleet_game.FleetControllerRef(fleet.data()) == std::optional<std::uint32_t>{kCountry},
                 "Fleet controller getter discarded reference generation");
    ok &= Expect(!fleet_game.FleetControllerRef(nullptr), "Null Fleet accepted");
    Put(fleet.data(), 0x448U, UINT32_MAX);
    ok &= Expect(!fleet_game.FleetControllerRef(fleet.data()), "Null controller accepted");
    Put(fleet.data(), 0x448U, kCountry);
    image[8] = 0U;
    ok &= Expect(!fleet_game.FleetControllerRef(fleet.data()), "Changed getter signature accepted");
    image[8] = getter[0];
    fleet_profile.build_id = "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46";
    ok &= Expect(fleet_game.FleetControllerRef(fleet.data()) == std::optional<std::uint32_t>{kCountry},
                 "Reviewed 4.5.4 controller getter rejected");
    fleet_profile.build_id = "different-build";
    ok &= Expect(!fleet_game.FleetControllerRef(fleet.data()), "Unreviewed build actor projection accepted");
    fleet_profile.build_id = "121ecb516cbc5f1d39917fbcc36620534384e2c2";
    fleet_profile.platform_id = "windows-x64";
    ok &= Expect(!fleet_game.FleetControllerRef(fleet.data()), "Unreviewed platform actor projection accepted");
  }
  {
    // No native call: exercise all active-order byte gates and SDK identity.
    std::array<unsigned char,32> image{};
    image[8]=0xc3;
    const unsigned char prefix[]={0xc3};
    BuildProfile navigation_profile{};
    navigation_profile.platform_id="linux-x86_64";
    navigation_profile.build_id="d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46";
    navigation_profile.core.text_rva=8;
    navigation_profile.core.text_size=1;
    auto& n=navigation_profile.navigation;
    const FunctionAnchor anchor{"fixture",8,prefix,1};
    for (auto* binding : {&n.fleet_mobile,&n.jump_construct,&n.jump_ready,&n.jump_possible,
        &n.jump_clone,&n.jump_destroy,&n.queue_construct,&n.queue_destroy,&n.queue_valid,
        &n.catapult_find,&n.catapult_construct,&n.catapult_ready,&n.catapult_possible,
        &n.catapult_destroy,&n.catapult_clone,&n.coordinate_to_galactic}) *binding=anchor;
    RecoveredSdk navigation_sdk{};
    navigation_sdk.platform=navigation_profile.platform_id;
    navigation_sdk.build_id=navigation_profile.build_id;
    GameApi navigation_game(reinterpret_cast<std::uintptr_t>(image.data()),navigation_profile);
    ok &= Expect(NativeFleetOrderAvailable(navigation_game,navigation_sdk),"Matched navigation bindings rejected");
    navigation_sdk.build_id="121ecb516cbc5f1d39917fbcc36620534384e2c2";
    ok &= Expect(!NativeFleetOrderAvailable(navigation_game,navigation_sdk),"Cross-build navigation SDK accepted");
    navigation_sdk.build_id=navigation_profile.build_id;
    n.coordinate_to_galactic={};
    ok &= Expect(!NativeFleetOrderAvailable(navigation_game,navigation_sdk),"Missing coordinate helper accepted");
    n.coordinate_to_galactic=anchor;
    for (auto* binding : {&n.path_construct,&n.path_destroy,&n.path_days,&n.path_extra,
        &n.path_access,&n.bypass_extra,&n.bypass_usable,&n.calculate_ftl_point,
        &n.fleet_origin,&n.system_hyperlane_writer,&n.hyperlane_writer,&n.hyperlane_stride}) *binding=anchor;
    ok &= Expect(NativeNavigationAvailable(navigation_game,navigation_sdk),"Matched path bindings rejected");
    n.path_access={};
    ok &= Expect(!NativeNavigationAvailable(navigation_game,navigation_sdk),"Missing path access predicate accepted");
    n.path_access=anchor;
    image[8]=0;
    ok &= Expect(!NativeFleetOrderAvailable(navigation_game,navigation_sdk),"Changed navigation function accepted");
    ok &= Expect(!NativeNavigationAvailable(navigation_game,navigation_sdk),"Changed path function accepted");
  }
  BuildProfile profile{};
  profile.platform_id = "linux-x86_64"; profile.build_id = "producer-fixture";
  profile.claim_war_commands.current_game_date_offset = 8U;
  profile.c_string = {sizeof(std::string), reinterpret_cast<std::uintptr_t>(&TextConstruct),
      reinterpret_cast<std::uintptr_t>(&TextDestroy), reinterpret_cast<std::uintptr_t>(&TextData), reinterpret_cast<std::uintptr_t>(&TextSize)};
  std::array<unsigned char, 16> query_prefix{}, slot_prefix{}, producer_prefix{}, destructor_prefix{};
  auto& b = profile.producer_queries;
  b.can_queue_research = Anchor("rule", reinterpret_cast<std::uintptr_t>(&CanResearch), query_prefix);
  b.find_building_slot = Anchor("slot", reinterpret_cast<std::uintptr_t>(&FindSlot), slot_prefix);
  b.create_building_command = Anchor("producer", reinterpret_cast<std::uintptr_t>(&Produce), producer_prefix);
  b.destroy_building_command_value = Anchor("dtor", reinterpret_cast<std::uintptr_t>(&DestroyValue), destructor_prefix);
  b.technology_status_offset = 0x15e0U; b.owned_colonies_data_offset = 0x2690U; b.owned_colonies_count_offset = 0x269cU;
  b.building_definition_key_offset = 0x10U;
  b.paused_trigger = b.can_queue_research;
  std::array<unsigned char, 16> idler{};
  const void* idler_pointer = idler.data();
  b.current_in_game_idler = reinterpret_cast<std::uintptr_t>(&idler_pointer);
  b.in_game_idler_vtable = reinterpret_cast<std::uintptr_t>(g_table.data());
  b.idler_paused_offset = 8U;
  Put(idler.data(), 0U, b.in_game_idler_vtable);
  Put(idler.data(), 8U, static_cast<unsigned char>(1U));
  b.ordinary_buildable_vtable = reinterpret_cast<std::uintptr_t>(&g_buildable_vtable);
  g_buildable_vtable = b.ordinary_buildable_vtable;
  g_table[0] = reinterpret_cast<std::uintptr_t>(&DestroyValue);
  g_table[1] = reinterpret_cast<std::uintptr_t>(&Delete);
  g_table[9] = reinterpret_cast<std::uintptr_t>(&Validate);
  g_table[11] = reinterpret_cast<std::uintptr_t>(g_token.data());
  const std::array<RecoveredField, 2> fields{{
      {"country", "ref", "CCountry", 0x28U, 4U, true},
      {"queue", "ref", "CConstructionQueue", 0x2cU, 4U, true}}};
  std::array<RecoveredCommand, 1> commands{{{"building", "CAddBuildableToQueueCommand", 0x1234U,
      reinterpret_cast<std::uintptr_t>(g_table.data()), reinterpret_cast<std::uintptr_t>(&Factory), 0x30U,
      g_table[9], g_table[1], g_table[11], 9U, 1U, 11U, fields, false, false, 0U, true, false}}};
  RecoveredSdk sdk{"linux-x86_64", "producer-fixture", "fixture", commands, {}, {}};
  std::array<Entry, 16> entries{};
  entries[3].object = g_country.data(); entries[4].object = g_colony.data(); entries[5].object = g_zone.data();
  entries[6].object = g_district.data(); entries[7].object = g_queue.data();
  entries[8].object = g_other_queue.data();
  ObjectDb db{{}, entries.data(), static_cast<std::uint32_t>(entries.size())};
  const void* database = &db;
  const void* null_object = nullptr;
  std::array<RecoveredObjectDatabase, 5> objects{{
      {"CCountry", reinterpret_cast<std::uintptr_t>(&database), reinterpret_cast<std::uintptr_t>(&null_object), 0x20U},
      {"CColony", reinterpret_cast<std::uintptr_t>(&database), reinterpret_cast<std::uintptr_t>(&null_object), 0x10U},
      {"CZone", reinterpret_cast<std::uintptr_t>(&database), reinterpret_cast<std::uintptr_t>(&null_object), 8U},
      {"CDistrict", reinterpret_cast<std::uintptr_t>(&database), reinterpret_cast<std::uintptr_t>(&null_object), 8U},
      {"CConstructionQueue", reinterpret_cast<std::uintptr_t>(&database), reinterpret_cast<std::uintptr_t>(&null_object), 8U}}};
  sdk.object_databases = objects;
  profile.diplomatic_action.countries = {objects[0].database_rva, objects[0].null_rva, 0x20U};
  std::array<unsigned char, 16> world{};
  Put(world.data(), 8U, std::uint32_t{12345}); const void* state = world.data();
  profile.core.current_game_state = reinterpret_cast<std::uintptr_t>(&state);
  Put(g_country.data(), 0x20U, kCountry); Put(g_colony.data(), 0x10U, kColony);
  Put(g_zone.data(), 8U, kZone); Put(g_district.data(), 8U, kDistrict); Put(g_queue.data(), 8U, kQueue);
  Put(g_other_queue.data(), 8U, kOtherQueue);
  Put(g_null_building.data(), 8U, UINT32_MAX);
  const void* empty_building = g_null_building.data();
  b.null_building_instance = reinterpret_cast<std::uintptr_t>(&empty_building);
  std::array<std::uint32_t, 1> colonies{kColony};
  std::array<std::uint32_t, 2> districts{kDistrict, UINT32_MAX}, zones{kZone, UINT32_MAX};
  Put(g_country.data(), 0x2690U, colonies.data()); Put(g_country.data(), 0x269cU, std::int32_t{1});
  Put(g_colony.data(), 0x88U, districts.data()); Put(g_colony.data(), 0x94U, std::int32_t{2});
  Put(g_district.data(), 0x30U, zones.data()); Put(g_district.data(), 0x3cU, std::int32_t{2});
  std::array<const void*, 1> building_types{&g_building}, technologies{&g_tech};
  DefinitionDb types{{}, building_types.data(), 1U, 1}; const void* types_ptr = &types;
  b.building_types_database = reinterpret_cast<std::uintptr_t>(&types_ptr);
  GameApi game(0U, profile);
  const std::array<RecoveredField, 4> coordinate_fields{{
      fields[0], fields[1], {"point.x", "i64", "", 0x30U, 8U, true}, {"point.y", "i64", "", 0x38U, 8U, true}}};
  const std::array<RecoveredField, 6> extended_fields{{
      fields[0], fields[1],
      {"name", "string", "", kExtendedOffset + offsetof(ExtendedFields, text), sizeof(std::string), true,
       "CString", reinterpret_cast<std::uintptr_t>(&TextAssign)},
      {"native_name", "native_text_value", "", kExtendedOffset + offsetof(ExtendedFields, native_text),
       sizeof(std::string), true, "CTestNativeText", reinterpret_cast<std::uintptr_t>(&NativeTextMove)},
      {"queues", "reference_array", "CConstructionQueue", kExtendedOffset + offsetof(ExtendedFields, refs),
       sizeof(ReferenceArray), true, "", reinterpret_cast<std::uintptr_t>(&InsertReference)},
      {"date", "game_date32", "", kExtendedOffset + offsetof(ExtendedFields, date), 4U, true}}};
  const std::array<RecoveredNativeTextValue, 1> text_types{{{"CTestNativeText", sizeof(std::string),
      reinterpret_cast<std::uintptr_t>(&NativeTextConstruct), reinterpret_cast<std::uintptr_t>(&NativeTextMove),
      reinterpret_cast<std::uintptr_t>(&NativeTextDestroy)}}};
  if (argc == 3 && std::string_view(argv[1]) == "--expanded-wire") {
    const std::string fingerprint(64U, 'a');
    profile.build_id = argv[2]; sdk.build_id = argv[2]; sdk.metadata_fingerprint = fingerprint;
    sdk.native_text_values = text_types;
    commands[0].name = "expanded_fixture";
    commands[0].fields = extended_fields;
    commands[0].size = g_factory_size = kExtendedOffset + sizeof(ExtendedFields);
    commands[0].population_layout_complete = true;
    g_extended_fields = true;
    return ConstraintWireFixture(game, sdk, state);
  }
  if (argc == 3 && std::string_view(argv[1]) == "--i64-wire") {
    const std::string fingerprint(64U, 'a');
    profile.build_id = argv[2];
    sdk.build_id = argv[2];
    sdk.metadata_fingerprint = fingerprint;
    commands[0].name = "coordinate_fixture";
    commands[0].fields = coordinate_fields;
    commands[0].size = g_factory_size = 0x40U;
    commands[0].flat_layout_complete = true;
    g_capture_i64 = true;
    return ConstraintWireFixture(game, sdk, state);
  }
  if (argc != 1) return 2;
  RecoveredProbeOptions options{}; options.country_id = kCountry; options.native_domain = true;
  const auto first = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(first.payload.find("\"native_is_valid\":true") != std::string::npos &&
      first.payload.find("building=building_fixture;mode=new") != std::string::npos &&
      first.payload.find(std::to_string(kCountry)) != std::string::npos, "producer did not preserve correlated IDs/key or validate");
  ok &= Expect(g_producers == 1 && g_factories == 1 && g_validators == 1 && g_deleting_dtors == 1 &&
      g_value_dtors == 2 && g_children == g_child_dtors, "factory/value/owned child lifetime was not paired");
  const auto repeated = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(repeated.payload.find("building=building_fixture;mode=new") != std::string::npos &&
      g_children == g_child_dtors, "same state repeated construction lost semantic identity or ownership");
  const int before_missing_zones = g_factories;
  zones[1] = kZone ^ 0x01000000U;
  const auto stale_zone = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(stale_zone.payload.find("current_colony_zone_domain_unavailable") != std::string::npos &&
      g_factories == before_missing_zones, "non-null stale zone was silently skipped");
  zones[0] = zones[1] = UINT32_MAX;
  const auto empty_zones = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(empty_zones.payload.find("current_colony_zone_domain_unavailable") != std::string::npos &&
      g_factories == before_missing_zones, "empty zone list reached native building slot query");
  zones[0] = kZone;
  // A generated constraint plan uses the exact same factory/field setters/
  // IsValid/destructor lane. No native producer or session submission is used.
  const std::string fingerprint(64U, 'a');
  sdk.metadata_fingerprint = fingerprint;
  {
    const std::array<std::string,4> values{std::to_string(reinterpret_cast<std::uintptr_t>(state)),
        "12345",fingerprint,"99"};
    auto frame=ParseRecoveredProbeFrame(values);
    ok &= Expect(frame.has_value(),"native Provider decision frame did not parse");
    for (const auto index : {0U,2U,3U}) {
      auto invalid=values;invalid[index]="0";
      ok &= Expect(!ParseRecoveredProbeFrame(invalid),"invalid Provider frame accepted");
    }
    auto overflow=values;overflow[1]="4294967296";
    ok &= Expect(!ParseRecoveredProbeFrame(overflow),"date overflow accepted");
    if (!frame) return 1;
    options.expected_frame=&*frame;
    const auto before=g_factories;
    ++frame->expected_world;
    auto result=ProbeRecoveredCommand(game,sdk,"building",options);
    ok &= Expect(result.payload.find("native_domain_decision_frame_changed")!=std::string::npos && g_factories==before,
                 "stale world reached Provider construction");
    --frame->expected_world;++frame->expected_date;
    result=ProbeRecoveredCommand(game,sdk,"building",options);
    ok &= Expect(result.payload.find("native_domain_decision_frame_changed")!=std::string::npos && g_factories==before,
                 "stale date reached Provider construction");
    --frame->expected_date;frame->sdk_fingerprint=std::string(64U,'b');
    result=ProbeRecoveredCommand(game,sdk,"building",options);
    ok &= Expect(result.payload.find("native_domain_decision_frame_changed")!=std::string::npos && g_factories==before,
                 "changed SDK reached Provider construction");
    frame->sdk_fingerprint=fingerprint;
    result=ProbeRecoveredCommand(game,sdk,"building",options);
    ok &= Expect(result.payload.find("\"native_is_valid\":true")!=std::string::npos && g_factories==before+1,
                 "matching Provider frame lost native validity");
    options.expected_frame=nullptr;
  }
  const std::array<std::string, 6> constraint_fields{{
      std::to_string(reinterpret_cast<std::uintptr_t>(state)), "12345", std::string(64U, 'b'), fingerprint,
      "country~ref~" + std::to_string(kCountry) + "|queue~ref~" + std::to_string(kQueue), "99"}};
  auto constraint = ParseRecoveredConstraintCandidate(constraint_fields);
  {
    const std::string selector="native_typed_constructor:36527584:"+std::string(64,'a')+":"+std::string(64,'b');
    const auto parsed=ParseRecoveredConstructorSelection(selector);
    ok &= Expect(parsed && parsed->rva==36527584U && parsed->profile_sha256==std::string(64,'a') &&
        parsed->parameter_map_sha256==std::string(64,'b'),"qualified constructor selector lost compiled identity");
    for (const auto& malformed : {std::string("constraint_plan"),std::string("typed_constructor_36527584"),
        selector+":",selector.substr(0,selector.size()-1),
        std::string("native_typed_constructor:0:")+std::string(64,'a')+":"+std::string(64,'b'),
        std::string("native_typed_constructor:36527584:")+std::string(64,'A')+":"+std::string(64,'b')}) {
      ok &= Expect(!ParseRecoveredConstructorSelection(malformed),"incomplete or raw ABI selector entered production");
    }
  }
  ok &= Expect(constraint.has_value(), "typed constraint plan did not parse");
  auto invalid_fields = constraint_fields;
  invalid_fields[4] += "|country~ref~1";
  ok &= Expect(!ParseRecoveredConstraintCandidate(invalid_fields), "duplicate constraint fields accepted");
  invalid_fields[4] = "country~raw_pointer~123";
  ok &= Expect(!ParseRecoveredConstraintCandidate(invalid_fields), "raw pointer field accepted");
  invalid_fields = constraint_fields; invalid_fields[0] = "18446744073709551616";
  ok &= Expect(!ParseRecoveredConstraintCandidate(invalid_fields), "overflowing world identity accepted");
  if (!constraint) return 1;
  RecoveredProbeOptions constraint_options{};
  constraint_options.constraint_candidate = &*constraint;
  commands[0].flat_layout_complete = true;
  const int constraint_factory_before = g_factories, constraint_validator_before = g_validators;
  const int constraint_producer_before = g_producers;
  const auto constraint_result = ProbeRecoveredCommand(game, sdk, "building", constraint_options);
  ok &= Expect(constraint_result.payload.find("\"candidate_source\":\"constraint_plan\"") != std::string::npos &&
      constraint_result.payload.find("\"native_is_valid\":true") != std::string::npos &&
      g_factories == constraint_factory_before + 1 && g_validators == constraint_validator_before + 1 &&
      g_factories == g_deleting_dtors && g_producers == constraint_producer_before,
      "constraint plan did not share the paired non-submitting Builder lane");
  constraint->expected_date = 12346U;
  const auto stale_constraint = ProbeRecoveredCommand(game, sdk, "building", constraint_options);
  ok &= Expect(stale_constraint.payload.find("constraint_plan_stale_world_date_or_sdk") != std::string::npos &&
      g_factories == constraint_factory_before + 1, "stale constraint plan called a factory");
  constraint->expected_date = 12345U;
  constraint->bindings[0].value = "3";  // same slot, wrong generation
  const auto wrong_generation = ProbeRecoveredCommand(game, sdk, "building", constraint_options);
  ok &= Expect(wrong_generation.payload.find("constraint_plan_reference_generation_unresolved") != std::string::npos &&
      g_factories == constraint_factory_before + 1, "stale reference reached a factory");
  constraint->bindings[0].value = std::to_string(kCountry);
  constraint->bindings[0].storage_kind = "u32";
  const auto wrong_type = ProbeRecoveredCommand(game, sdk, "building", constraint_options);
  ok &= Expect(wrong_type.payload.find("constraint_plan_field_or_type_mismatch") != std::string::npos &&
      g_factories == constraint_factory_before + 1, "wrong typed field reached a factory");
  commands[0].lifecycle_probe_safe = false;
  ok &= Expect(ParseNativeMovementSelector("native_movement.16777220.43")==
      std::optional{std::array<std::uint32_t,2>{16777220U,43U}}, "full movement references lost");
  for (const auto value : {"native_movement.1.2;country=0", "native_movement.01.2",
       "native_movement.1.4294967295", "native_movement.-1.2", "native_movement.1.2.3",
       "native_movement.1.", "native_domain", "native_movement.4294967296.2"})
    ok &= Expect(!ParseNativeMovementSelector(value), "invalid semantic movement selector accepted");
  const auto unproven_lifecycle = ProbeRecoveredCommand(game, sdk, "building", constraint_options);
  ok &= Expect(ParseNativeFleetOrderSelector("native_fleet_order.jump.16777220.43")==
      std::optional{std::array<std::uint32_t,3>{0U,16777220U,43U}}, "jump order selector lost full references");
  ok &= Expect(ParseNativeFleetOrderSelector("native_fleet_order.catapult.7.43")==
      std::optional{std::array<std::uint32_t,3>{1U,7U,43U}}, "catapult order selector changed mode");
  for (const auto value : {"native_fleet_order.unknown.1.2", "native_fleet_order.jump.01.2",
       "native_fleet_order.jump.1.4294967295", "native_fleet_order.jump.-1.2",
       "native_fleet_order.catapult.1.2;country=0", "native_fleet_order.jump.1.2.3",
       "native_fleet_order.jump.1.", "native_fleet_order.jump.4294967296.2"})
    ok &= Expect(!ParseNativeFleetOrderSelector(value), "invalid active order selector accepted");
  ok &= Expect(unproven_lifecycle.payload.find("constraint_plan_lifecycle_not_proven_safe") != std::string::npos &&
      g_factories == constraint_factory_before + 1, "unproven lifecycle reached a factory");
  commands[0].lifecycle_probe_safe = true;
  {
    const auto original = commands[0];
    // Reversed wire/metadata order and neutral field names: only the exact
    // generated country_field_offset establishes this non-TPdxRef ID's scope.
    std::array<RecoveredField, 2> scoped_fields{{
        {"member", "u32", "", 0x2cU, 4U, true},
        {"scope", "ref", "CCountry", 0x28U, 4U, true}}};
    std::array<RecoveredScopedIdBinding, 1> scoped{{{
        commands[0].class_name, 0x2cU, 0x28U, "CScopedFixture", ScopedIdKind::member_u32,
        reinterpret_cast<std::uintptr_t>(&ScopedLookup), reinterpret_cast<std::uintptr_t>(&null_object),
        0x100U, 0x10cU, 0x10U, false}}};
    std::array<std::array<unsigned char, 0x20>, 257> members{};
    std::array<const void*, 257> pointers{};
    for (std::size_t i = 0; i < members.size(); ++i) {
      pointers[i] = members[i].data();
      Put(members[i].data(), 0x10U, static_cast<std::uint32_t>(i));
    }
    g_scoped_country = g_country.data();
    g_scoped_object = members[24].data();
    g_scoped_id = 0xfe000123U;
    Put(members[24].data(), 0x10U, g_scoped_id);
    Put(g_country.data(), 0x100U, pointers.data());
    Put(g_country.data(), 0x10cU, std::int32_t{25});
    sdk.scoped_id_bindings = scoped;
    commands[0].fields = scoped_fields;
    const auto read_domain = [&]() { return InspectRecoveredScopedIds(game,sdk,"building","member",kCountry,65536U,2000000U); };
    const auto factory_count = g_factories;
    auto domain = read_domain();
    ok &= Expect(domain.outcome=="confirmed" && domain.payload.find("\"complete\":false")!=std::string::npos &&
        domain.payload.find("member_lookup_unresolved")!=std::string::npos &&
        domain.payload.find(std::to_string(g_scoped_id))!=std::string::npos,
        "scoped domain hid unmatched membership or masked the scoped ID");
    g_scoped_all_members = true;
    domain = read_domain();
    ok &= Expect(domain.outcome=="confirmed" && domain.payload.find("\"complete\":true")!=std::string::npos &&
        domain.payload.find("\"scanned_members\":25")!=std::string::npos &&
        domain.payload.find(std::to_string(g_scoped_id))!=std::string::npos && g_factories==factory_count,
        "read-only scoped domain stopped at the legacy first-16 limit or constructed an object");
    Put(g_country.data(),0x10cU,std::int32_t{257});
    domain = read_domain();
    ok &= Expect(domain.payload.find("\"complete\":false")!=std::string::npos &&
        domain.payload.find("\"scanned_members\":256")!=std::string::npos,
        "scoped member budget was reported as a complete domain");
    Put(g_country.data(),0x10cU,std::int32_t{25});
    g_scoped_all_members = false;
    ok &= Expect(InspectRecoveredScopedIds(game,sdk,"building","member",3U,65536U,2000000U).outcome=="rejected",
        "scoped domain accepted a stale Country generation");
    ok &= Expect(ValidNativeObjectQuery({"building",kCountry,"scoped_ids","member",0U}) &&
        !ValidNativeObjectQuery({"building",kCountry,"scoped_ids","member;address",0U}),
        "scoped query selector validation failed");
    auto input = constraint_fields;
    input[4] = "member~u32~" + std::to_string(g_scoped_id) + "|scope~ref~" + std::to_string(kCountry);
    auto parsed = ParseRecoveredConstraintCandidate(input);
    if (!Expect(parsed.has_value(), "scoped constraint did not parse")) return 1;
    RecoveredProbeOptions scoped_options{};
    scoped_options.constraint_candidate = &*parsed;
    const auto probe = [&]() { return ProbeRecoveredCommand(game, sdk, "building", scoped_options); };
    const auto rejected = [&](std::string_view reason) {
      const int factories = g_factories, validators = g_validators;
      const auto result = probe();
      return result.payload.find(reason) != std::string::npos && g_factories == factories && g_validators == validators;
    };
    const auto accepted = probe();
    ok &= Expect(accepted.payload.find("\"native_is_valid\":true") != std::string::npos &&
        accepted.payload.find(std::to_string(g_scoped_id)) != std::string::npos &&
        accepted.payload.find("\"scoped_lookup_calls\":1") != std::string::npos,
        "current scoped ID beyond the enumeration candidate limit was not resolved intact");
    std::array<unsigned char, 0x120> other_country{};
    constexpr std::uint32_t other_country_ref = 0x08000009U;
    Put(other_country.data(), 0x20U, other_country_ref);
    Put(other_country.data(), 0x100U, pointers.data());
    Put(other_country.data(), 0x10cU, std::int32_t{25});
    entries[9].object = other_country.data();
    parsed->bindings[1].value = std::to_string(other_country_ref);
    g_scoped_country = other_country.data();
    const auto other_scope = probe();
    ok &= Expect(other_scope.payload.find("\"native_is_valid\":false") != std::string::npos &&
        other_scope.payload.find("\"scoped_lookup_calls\":1") != std::string::npos,
        "scoped lookup used the local Country instead of the recovered bound Country field");
    entries[9].object = nullptr;
    parsed->bindings[1].value = std::to_string(kCountry);
    g_scoped_country = g_country.data();
    int transfer_checks = 0;
    scoped_options.country_id = kCountry;
    scoped_options.transfer_validated = [&](NativeCommandBuilder&, std::uint32_t, std::string_view, std::string& error) {
      ++transfer_checks;
      error = "fixture_not_posted";
      return false;
    };
    ok &= Expect(probe().payload.find("fixture_not_posted") != std::string::npos && transfer_checks == 1,
        "valid scoped candidate did not reach the shared guarded transfer boundary");
    Put(g_country.data(), 0x10cU, std::int32_t{0});
    ok &= Expect(rejected("constraint_plan_scoped_member_unresolved") && transfer_checks == 1,
        "previous scoped approval survived removal at a later transfer attempt");
    Put(g_country.data(), 0x10cU, std::int32_t{25});
    scoped_options.transfer_validated = {};
    parsed->bindings[0].value = std::to_string(g_scoped_id & 0x00ffffffU);
    ok &= Expect(rejected("constraint_plan_scoped_member_unresolved"), "scoped ID was treated as a masked TPdxRef");
    parsed->bindings[0].value = std::to_string(g_scoped_id);
    parsed->bindings[1].value = "3";
    const int lookups = g_scoped_lookups;
    ok &= Expect(rejected("constraint_plan_reference_generation_unresolved") && g_scoped_lookups == lookups,
        "stale Country generation reached a scoped native query");
    parsed->bindings[1].value = std::to_string(kCountry);
    g_scoped_mismatch = true;
    ok &= Expect(rejected("constraint_plan_scoped_member_unresolved"), "lookup/member pointer disagreement reached Factory");
    g_scoped_mismatch = false;
    Put(g_country.data(), 0x10cU, std::int32_t{0});
    ok &= Expect(rejected("constraint_plan_scoped_member_unresolved"), "old ID survived removal from the current Country");
    Put(g_country.data(), 0x10cU, std::int32_t{-1});
    ok &= Expect(rejected("scoped_array_bounds_invalid"), "invalid scoped count reached Factory");
    Put(g_country.data(), 0x10cU, std::int32_t{25});
    g_scoped_mutate = true;
    ok &= Expect(rejected("scoped_membership_changed_during_lookup"), "mutated membership reached Factory");
    g_scoped_mutate = false;
    Put(g_country.data(), 0x10cU, std::int32_t{257});
    g_scoped_id = 100000U;
    Put(members[256].data(), 0x10U, g_scoped_id);
    parsed->bindings[0].value = std::to_string(g_scoped_id);
    ok &= Expect(rejected("constraint_plan_scoped_member_not_proven_within_budget"), "scoped scan escaped its 256-member bound");
    scoped[0].reverse = true;
    g_scoped_object = members[256].data();
    ok &= Expect(probe().payload.find("\"native_is_valid\":true") != std::string::npos, "recovered reverse lookup order was lost");
    scoped[0].reverse = false;
    Put(g_country.data(), 0x10cU, std::int32_t{25});
    g_scoped_object = members[24].data();
    g_scoped_id = 60000U;
    Put(members[24].data(), 0x10U, g_scoped_id | 0x12340000U);
    parsed->bindings[0].value = std::to_string(g_scoped_id);
    scoped[0].kind = ScopedIdKind::member_u16;
    ok &= Expect(probe().payload.find("\"native_is_valid\":true") != std::string::npos, "scoped u16 identity recipe was not reused");
    // Definition-index scoped identities use the same generated native lookup,
    // not independent definition IDs treated as globally owned objects.
    const std::array<const void*, 2> definitions{nullptr, &g_tech};
    DefinitionDb definition_db{{}, definitions.data(), 2U, 2};
    const void* definition_ptr = &definition_db;
    scoped[0].kind = ScopedIdKind::definition_index;
    scoped[0].member_offset = 0x18U;
    scoped[0].definition_database_rva = reinterpret_cast<std::uintptr_t>(&definition_ptr);
    scoped[0].definition_null_rva = reinterpret_cast<std::uintptr_t>(&null_object);
    scoped[0].definition_data_offset = 0x50U;
    scoped[0].definition_count_offset = 0x5cU;
    Put(members[24].data(), 0x18U, static_cast<const void*>(&g_tech));
    g_scoped_id = 1U;
    parsed->bindings[0].value = "1";
    ok &= Expect(probe().payload.find("\"native_is_valid\":true") != std::string::npos, "scoped definition-index recipe was not reused");
    const std::array<std::int64_t, 1> restricted_domain{2};
    scoped_fields[0].scalar_candidates = restricted_domain;
    domain = read_domain();
    ok &= Expect(domain.payload.find("\"values\":[]")!=std::string::npos,
        "scoped read bypassed the additional recovered scalar domain");
    ok &= Expect(rejected("constraint_plan_scalar_without_recovered_domain"), "scoped membership bypassed an additional recovered scalar domain");
    scoped_fields[0].scalar_candidates = {};
    scoped[0].country_field_offset = 0x2cU;
    ok &= Expect(rejected("constraint_plan_scoped_recipe_invalid_or_ambiguous"), "invalid scoped Country field supplied a scalar domain");
    scoped[0].country_field_offset = 0x28U;
    const std::array<RecoveredScopedIdBinding, 2> duplicates{scoped[0], scoped[0]};
    sdk.scoped_id_bindings = duplicates;
    ok &= Expect(rejected("constraint_plan_scoped_recipe_invalid_or_ambiguous"), "ambiguous scoped recipe reached Factory");
    sdk.scoped_id_bindings = {};
    ok &= Expect(rejected("constraint_plan_scalar_without_recovered_domain"), "unproven u32 became an arbitrary write domain");
    commands[0] = original;
    ok &= Expect(g_factories == g_deleting_dtors && g_research_posts == 0,
        "scoped guarded probe leaked a command or submitted gameplay");
  }
  {
    const auto original = commands[0];
    const auto original_market = profile.market_trade;
    std::array<unsigned char, 0x42> constructor{};
    constexpr unsigned char tail[] = {0x0f,0x10,0x46,0x08,0x0f,0x11,0x47,0x28,
                                     0x89,0x57,0x38,0xc3};
    std::memcpy(constructor.data()+0x36U, tail, sizeof(tail));
    profile.market_trade.command_size = 0x40U;
    profile.market_trade.construct_buy_command = reinterpret_cast<std::uintptr_t>(constructor.data());
    profile.market_trade.construct_sell_command = profile.market_trade.construct_buy_command;
    profile.market_trade.validate_buy_command = g_table[9];
    profile.market_trade.validate_sell_command = g_table[9];
    const std::array<std::int64_t, 1> default_quantity{1};
    std::array<RecoveredField, 3> market_fields{{fields[0], fields[1],
        {"multiplier", "i32", "", 0x38U, 4U, true, "", 0U, 0U, default_quantity}}};
    commands[0].fields = market_fields;
    commands[0].size = g_factory_size = 0x40U;
    auto input = constraint_fields;
    auto probe_quantity = [&](std::string_view value) {
      input[4] = constraint_fields[4] + "|multiplier~i32~" + std::string(value);
      const auto parsed = ParseRecoveredConstraintCandidate(input);
      RecoveredProbeOptions market_options{};
      market_options.constraint_candidate = &*parsed;
      return ProbeRecoveredCommand(game, sdk, commands[0].name, market_options).payload;
    };
    for (const bool buy : {true, false}) {
      commands[0].name = buy ? "market_buy_resource_command" : "market_sell_resource_command";
      commands[0].class_name = buy ? "CMarketBuyResourceCommand" : "CMarketSellResourceCommand";
      for (const auto* value : {"1", "2", "5", "2147483647"})
        ok &= Expect(probe_quantity(value).find("\"native_is_valid\":true") != std::string::npos,
            "market quantity was treated as a Factory-default enum");
      for (const auto* value : {"0", "-1"})
        ok &= Expect(probe_quantity(value).find("constraint_plan_scalar_without_recovered_domain") != std::string::npos,
            "invalid signed market quantity reached native validation");
      constructor[0x40U] ^= 1U;
      ok &= Expect(probe_quantity("2").find("constraint_plan_scalar_without_recovered_domain") != std::string::npos,
          "changed market constructor store accepted");
      constructor[0x40U] ^= 1U;
      market_fields[2].native_type = "EMarketTradeType";
      ok &= Expect(probe_quantity("2").find("constraint_plan_scalar_without_recovered_domain") != std::string::npos,
          "market quantity rule widened an enum field");
      market_fields[2].native_type = "";
    }
    input[4] = constraint_fields[4] + "|multiplier~i32~2147483648";
    ok &= Expect(!ParseRecoveredConstraintCandidate(input), "overflowing market i32 parsed");
    commands[0].class_name = "OtherCommand";
    ok &= Expect(probe_quantity("2").find("constraint_plan_scalar_without_recovered_domain") != std::string::npos,
        "market quantity rule widened a different command");
    profile.market_trade = {};
    commands[0].class_name = "CMarketSellResourceCommand";
    ok &= Expect(probe_quantity("2").find("constraint_plan_scalar_without_recovered_domain") != std::string::npos,
        "unqualified market ABI accepted");
    profile.market_trade = original_market;
    commands[0] = original;
    g_factory_size = original.size;
    ok &= Expect(g_factories == g_deleting_dtors && g_research_posts == 0,
        "market quantity validation leaked a command or submitted gameplay");
  }
  {
    const auto original = commands[0];
    commands[0].fields = coordinate_fields;
    commands[0].size = g_factory_size = 0x40U;
    g_capture_i64 = true;
    const std::array<std::int64_t, 8> values{{INT64_MIN, -4294967297LL, -1, 0, INT32_MAX, 4294967296LL,
                                             9007199254740993LL, INT64_MAX}};
    for (const auto number : values) {
      auto input = constraint_fields;
      const auto opposite = number == INT64_MIN ? INT64_MAX : -number;
      input[4] += "|point.x~i64~" + std::to_string(number) + "|point.y~i64~" + std::to_string(opposite);
      const auto parsed = ParseRecoveredConstraintCandidate(input);
      if (!Expect(parsed.has_value(), "i64 boundary did not parse")) return 1;
      RecoveredProbeOptions signed_options{}; signed_options.constraint_candidate = &*parsed;
      const int factories_before = g_factories;
      const int validators_before = g_validators;
      const auto result = ProbeRecoveredCommand(game, sdk, "building", signed_options);
      ok &= Expect(g_factories == factories_before + 1 && g_factories == g_deleting_dtors &&
          g_validators == validators_before + 1 && g_populated_i64[0] == number && g_populated_i64[1] == opposite &&
          result.payload.find("\"native_is_valid\":true") != std::string::npos &&
          result.payload.find("\"value\":" + std::to_string(number) + ",") != std::string::npos &&
          result.payload.find("\"value\":" + std::to_string(opposite) + ",") != std::string::npos,
          "i64 wire/population/JSON echo truncated, changed sign or lost lifecycle pairing");
    }
    for (const auto* invalid : {"-9223372036854775809", "9223372036854775808", "18446744073709551615",
                                "+1", "1.0", "1e2", " 1", "1 ", "0x10", "1junk"}) {
      auto input = constraint_fields;
      input[4] += "|point.x~i64~" + std::string(invalid);
      ok &= Expect(!ParseRecoveredConstraintCandidate(input), "invalid or overflowing i64 wire accepted");
    }
    auto input = constraint_fields;
    input[4] += "|point.x~i64~-1|point.y~i64~9223372036854775807";
    auto parsed = ParseRecoveredConstraintCandidate(input);
    if (!parsed) return 1;
    RecoveredProbeOptions signed_options{}; signed_options.constraint_candidate = &*parsed;
    const int factories_before = g_factories;
    auto wrong_fields = coordinate_fields;
    const std::array<std::int64_t, 1> recovered_domain{{0}};
    wrong_fields[2].scalar_candidates = recovered_domain;
    commands[0].fields = wrong_fields;
    const auto domain = ProbeRecoveredCommand(game, sdk, "building", signed_options);
    ok &= Expect(domain.payload.find("constraint_plan_i64_outside_recovered_domain") != std::string::npos &&
        g_factories == factories_before, "i64 bypassed an SDK recovered scalar domain");
    wrong_fields = coordinate_fields;
    wrong_fields[2].width = 4U;
    const auto width = ProbeRecoveredCommand(game, sdk, "building", signed_options);
    ok &= Expect(width.payload.find("constraint_plan_invalid_i64_value_or_width") != std::string::npos &&
        g_factories == factories_before, "i64 with incorrect SDK width reached the factory");
    wrong_fields = coordinate_fields; wrong_fields[2].writable = false;
    const auto read_only = ProbeRecoveredCommand(game, sdk, "building", signed_options);
    ok &= Expect(read_only.payload.find("constraint_plan_field_or_type_mismatch") != std::string::npos &&
        g_factories == factories_before, "read-only i64 reached the factory");
    wrong_fields = coordinate_fields; wrong_fields[2].offset = commands[0].size - 4U;
    const int validators_before = g_validators;
    const auto bounds = ProbeRecoveredCommand(game, sdk, "building", signed_options);
    ok &= Expect(bounds.payload.find("recovered_field_not_safely_writable") != std::string::npos &&
        g_factories == factories_before + 1 && g_factories == g_deleting_dtors &&
        g_validators == validators_before, "out-of-bounds i64 reached validation or bypassed cleanup");
    commands[0] = original;
    g_factory_size = original.size;
    g_capture_i64 = false;
  }
  {
    const auto original = commands[0];
    commands[0].fields = extended_fields;
    commands[0].size = g_factory_size = kExtendedOffset + sizeof(ExtendedFields);
    commands[0].flat_layout_complete = false;
    commands[0].population_layout_complete = true;
    sdk.native_text_values = text_types;
    g_extended_fields = true;
    const std::string complex_text = "OGAS |~\t\n\"\\ \xc3\xa9 \xe4\xb8\xad \xf0\x9f\x8c\x8d";
    const std::string native_text(200U, 'n');
    const auto wire = [&](std::string_view text) {
      auto input = constraint_fields;
      input[4] += "|name~string~" + TextWire(text) + "|native_name~native_text_value~" + TextWire(native_text) +
          "|queues~reference_array~" + std::to_string(kQueue) + "," + std::to_string(kOtherQueue) +
          "|date~game_date32~12345";
      return input;
    };
    RecoveredProbeOptions expanded_options{};
    expanded_options.country_id = kCountry;
    {
      RecoveredProbeOptions legacy_options{};
      legacy_options.country_id = kCountry;
      const std::array<RecoveredField, 3> legacy_fields{{fields[0], fields[1], extended_fields[4]}};
      commands[0].fields = legacy_fields;
      const int factories_before = g_factories;
      const auto legacy = ProbeRecoveredCommand(game, sdk, "building", legacy_options);
      ok &= Expect(legacy.payload.find("\"native_is_valid\":true") != std::string::npos &&
          legacy.payload.find("\"field\":\"queues\",\"storage_kind\":\"reference_array\","
                              "\"reference_type\":\"CConstructionQueue\",\"value\":0,") != std::string::npos &&
          g_populated_refs == std::vector<std::uint32_t>{kQueue, kOtherQueue} &&
          g_factories == factories_before + 1 && g_factories == g_deleting_dtors,
          "legacy reference-array report cannot roundtrip the strict binding codec or lost generation/lifecycle");
      commands[0].fields = extended_fields;
    }
    for (const auto& text : {std::string{}, complex_text, std::string(512U, 'x')}) {
      const auto parsed = ParseRecoveredConstraintCandidate(wire(text));
      if (!Expect(parsed.has_value(), "bounded text/array/date wire did not parse")) return 1;
      expanded_options.constraint_candidate = &*parsed;
      const int factories_before = g_factories, validators_before = g_validators;
      const auto result = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
      ok &= Expect(g_factories == factories_before + 1 && g_factories == g_deleting_dtors &&
          g_validators == validators_before + 1 && g_populated_text == text &&
          g_populated_native_text == native_text && g_populated_date == 12345U &&
          g_populated_refs == std::vector<std::uint32_t>{kQueue, kOtherQueue} &&
          g_native_text_constructed == g_native_text_destroyed &&
          result.payload.find("\"native_is_valid\":true") != std::string::npos &&
          result.payload.find("\"producer_relationship_proven\":false") != std::string::npos &&
          result.payload.find("\"parameter_source\":\"external_constraint_plan\"") != std::string::npos,
          "expanded constraint lost text/generation/date/lifecycle or overstated producer proof");
      if (text == complex_text) {
        ok &= Expect(result.payload.find("\\u0009\\u000a\\\"\\\\") != std::string::npos &&
            result.payload.find("\xe4\xb8\xad") != std::string::npos,
            "constraint report dropped delimiters, JSON controls or UTF-8");
      }
    }
    for (const auto* bad : {"text", "hex:0", "hex:gg", "HEX:41", "hex:4A", "hex:00", "hex:410042",
                           "hex:80", "hex:c080", "hex:e08080", "hex:eda080", "hex:f0808080",
                           "hex:f4908080", "hex:f5808080", "hex:c2", "hex:e4b8", "hex:f09f8c",
                           "hex:c241", "hex:41~evil", "hex:41|evil"}) {
      auto input = wire(complex_text);
      input[4] = "name~string~" + std::string(bad);
      ok &= Expect(!ParseRecoveredConstraintCandidate(input), "unsafe text encoding parsed");
      input[4] = "native_name~native_text_value~" + std::string(bad);
      ok &= Expect(!ParseRecoveredConstraintCandidate(input), "unsafe native text encoding parsed");
    }
    ok &= Expect(!ParseRecoveredConstraintCandidate(wire(std::string(513U, 'x'))),
        "513-byte decoded text escaped Builder bound");
    for (const auto* bad : {"", "1,", ",1", "1,,2", "1,1", "01", "-1", "+1", "4294967295",
                           "4294967296", "1, 2", "0x01", "1.0"}) {
      auto input = constraint_fields;
      input[4] = "queues~reference_array~" + std::string(bad);
      ok &= Expect(!ParseRecoveredConstraintCandidate(input), "invalid, duplicate or unbounded reference array parsed");
    }
    {
      auto input = constraint_fields;
      input[4] = "queues~reference_array~0";
      for (int i = 1; i < 16; ++i) input[4] += "," + std::to_string(i);
      ok &= Expect(ParseRecoveredConstraintCandidate(input).has_value(), "16-reference wire bound was rejected");
      input[4] += ",16";
      ok &= Expect(!ParseRecoveredConstraintCandidate(input), "17-reference wire escaped Builder bound");
      input[4] = "date~game_date32~4294967296";
      ok &= Expect(!ParseRecoveredConstraintCandidate(input), "overflowing date parsed");
      input[4] = "date~game_date32~-1";
      ok &= Expect(!ParseRecoveredConstraintCandidate(input), "negative date parsed");
    }
    auto parsed = ParseRecoveredConstraintCandidate(wire(complex_text));
    if (!parsed) return 1;
    expanded_options.constraint_candidate = &*parsed;
    const auto pristine = *parsed;
    const int factories_before = g_factories;
    parsed->bindings[4].value = std::to_string(kQueue) + "," + std::to_string(kOtherQueue ^ 0x01000000U);
    const auto stale_array = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(stale_array.payload.find("constraint_plan_reference_generation_unresolved") != std::string::npos &&
        g_factories == factories_before, "one stale array generation reached construction");
    *parsed = pristine;
    parsed->bindings[4].value = std::to_string(kQueue) + "," + std::to_string(kQueue);
    const auto duplicate_array = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(duplicate_array.payload.find("constraint_plan_invalid_reference_array") != std::string::npos &&
        g_factories == factories_before, "direct C++ binding bypassed reference-list parser");
    *parsed = pristine;
    parsed->bindings[2].value = "hex:00";
    const auto nul_text = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(nul_text.payload.find("constraint_plan_invalid_text_encoding") != std::string::npos &&
        g_factories == factories_before, "direct C++ binding bypassed text parser");
    *parsed = pristine;
    parsed->bindings[5].value = "12346";
    const auto future_date = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(future_date.payload.find("constraint_plan_game_date_not_current_fixture_date") != std::string::npos &&
        g_factories == factories_before, "arbitrary game date reached construction");
    *parsed = pristine;
    parsed->sdk_fingerprint[0] = 'c';
    const auto different_sdk = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(different_sdk.payload.find("constraint_plan_stale_world_date_or_sdk") != std::string::npos &&
        g_factories == factories_before, "expanded fields bypassed exact SDK fingerprint");
    *parsed = pristine;
    auto wrong_fields = extended_fields;
    commands[0].fields = wrong_fields;
    wrong_fields[4].reference_type = "CUnrecoveredQueueType";
    const auto wrong_array_type = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(wrong_array_type.payload.find("constraint_plan_reference_generation_unresolved") != std::string::npos &&
        g_factories == factories_before, "reference array guessed an object database");
    wrong_fields = extended_fields;
    wrong_fields[5].width = 8U;
    const auto wrong_date_width = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(wrong_date_width.payload.find("constraint_plan_game_date_not_current_fixture_date") != std::string::npos &&
        g_factories == factories_before, "game date ignored SDK field width");
    const std::array<std::int64_t, 1> date_domain{{12344}};
    wrong_fields = extended_fields; wrong_fields[5].scalar_candidates = date_domain;
    const auto date_outside_domain = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(date_outside_domain.payload.find("constraint_plan_game_date_not_current_fixture_date") != std::string::npos &&
        g_factories == factories_before, "game date bypassed recovered scalar domain");
    wrong_fields = extended_fields; wrong_fields[2].writable = false;
    const auto read_only_text = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(read_only_text.payload.find("constraint_plan_field_or_type_mismatch") != std::string::npos &&
        g_factories == factories_before, "read-only text reached construction");
    commands[0].fields = extended_fields;
    sdk.native_text_values = {};
    const int validators_before = g_validators;
    const auto unresolved_text = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(unresolved_text.payload.find("native_text_value_lifecycle_unresolved") != std::string::npos &&
        g_validators == validators_before && g_factories == g_deleting_dtors,
        "unknown native text lifecycle was called or leaked its command");
    sdk.native_text_values = text_types;
    profile.core.post_command_to_session = reinterpret_cast<std::uintptr_t>(&TestPost);
    bool post = false;
    int transfers = 0;
    const int posts_before = g_research_posts;
    expanded_options.transfer_validated = [&](NativeCommandBuilder& builder, std::uint32_t country,
                                              std::string_view identity, std::string& transfer_error) {
      ++transfers;
      ok &= Expect(builder.evidence_identity() == reinterpret_cast<std::uintptr_t>(g_last_allocation) &&
          country == kCountry && identity == pristine.identity && g_populated_text == complex_text &&
          Extra(g_last_allocation).refs.data[1] == kOtherQueue,
          "transfer received a different command or different populated values");
      if (!post) {
        transfer_error = "research_candidate_approved_not_posted";
        return false;
      }
      void* command = builder.ReleaseForSubmission();
      ok &= Expect(!game.PostCommand(command), "fake build bypassed multiplayer guard");
      TestPost(command, false);
      return true;
    };
    const auto approved = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(approved.payload.find("\"status\":\"candidate_approved\"") != std::string::npos &&
        transfers == 1 && g_research_posts == posts_before && g_factories == g_deleting_dtors,
        "approval lane submitted or lost its validation-only ownership");
    post = true;
    const auto posted = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(posted.payload.find("\"post_invoked\":true") != std::string::npos &&
        posted.payload.find("\"execution_verified\":false") != std::string::npos &&
        posted.payload.find("\"destroyed\":false") != std::string::npos &&
        transfers == 2 && g_research_posts == posts_before + 1 && g_factories == g_deleting_dtors,
        "expanded Post lane diverged from shared Builder, leaked or claimed execution proof");
    g_rule = false;
    const auto invalid = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(invalid.payload.find("\"native_is_valid\":false") != std::string::npos && transfers == 2,
        "invalid expanded candidate reached transfer");
    g_rule = true; commands[0].context_free_validator = true;
    const auto constant = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(constant.payload.find("research_context_free_validator_cannot_authorize_submission") != std::string::npos &&
        constant.payload.find("\"validation_scope\":\"context_free_constant_only\"") != std::string::npos && transfers == 2,
        "context-free constant was allowed to authorize transfer");
    commands[0].context_free_validator = false;
    g_change_date_on_validate = world.data();
    const auto changed = ProbeRecoveredCommand(game, sdk, "building", expanded_options);
    ok &= Expect(changed.payload.find("constraint_plan_fixture_changed_during_validation") != std::string::npos &&
        changed.payload.find("\"native_is_valid\":null") != std::string::npos && transfers == 2 &&
        g_research_posts == posts_before + 1 && g_factories == g_deleting_dtors,
        "fixture mutation reached transfer before shared validation invalidated it");
    g_change_date_on_validate = nullptr; Put(world.data(), 8U, std::uint32_t{12345});
    commands[0] = original; g_factory_size = original.size;
    sdk.native_text_values = {}; g_extended_fields = false;
    ok &= Expect(g_native_text_constructed == g_native_text_destroyed, "native text temporary ownership leaked");
  }
  commands[0].flat_layout_complete = false;
  const int before = g_factories;
  g_bad_zone = true;
  const auto foreign = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(foreign.payload.find("native_slot_relationship_mismatch") != std::string::npos && g_factories == before,
      "foreign native slot reached a factory"); g_bad_zone = false;
  colonies[0] = 4U;  // same slot, wrong generation
  const auto stale = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(stale.payload.find("current_colony_zone_domain_unavailable") != std::string::npos && g_factories == before,
      "stale generation was silently repaired"); colonies[0] = kColony;
  slot_prefix[0] ^= 1U;
  const auto anchor = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(anchor.payload.find("provider_unavailable") != std::string::npos && g_factories == before,
      "mismatched function signature still invoked producer"); slot_prefix[0] ^= 1U;
  profile.platform_id = "windows-x64";
  ok &= Expect(NativeProducerCommands(game, sdk).empty(), "unrecovered Windows producer ABI advertised");
  profile.platform_id = "linux-x86_64";
  options.run_game_update = true;
  Put(idler.data(), 8U, static_cast<unsigned char>(0U));
  const auto unpaused = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(unpaused.payload.find("requires_paused_fixture") != std::string::npos && g_factories == before,
      "unpaused native domain query reached a factory");
  Put(idler.data(), 8U, static_cast<unsigned char>(1U));
  Put(idler.data(), 0U, std::uintptr_t{1U});
  const auto unknown_pause = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(unknown_pause.payload.find("pause_state_unavailable") != std::string::npos && g_factories == before,
      "unknown idler layout authorized a native query");
  Put(idler.data(), 0U, b.in_game_idler_vtable);
  const auto updating = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(updating.payload.find("\"native_is_valid\":true") != std::string::npos &&
      updating.payload.find("\"fixture_paused\":true") != std::string::npos && g_factories == before + 1,
      "Idle(true) incorrectly rejected a natively paused fixture"); options.run_game_update = false;
  const int after_paused = g_validators;
  g_bad_producer = true;
  const auto wrong = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(wrong.payload.find("branch_or_identity_mismatch") != std::string::npos &&
      g_children == g_child_dtors && g_validators == after_paused, "mismatched produced identity was validated or leaked");
  g_bad_producer = false;
  g_throw_producer = true;
  const int before_exception = g_validators;
  const auto exception = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(exception.payload.find("\"status\":\"call_exception\"") != std::string::npos &&
      exception.payload.find("\"destroyed\":false") != std::string::npos && g_validators == before_exception,
      "constructor exception claimed successful cleanup or continued validation");
  // Only this fixture knows that its throwing constructor wrote nothing.
  // Real runtime code must quarantine, stop, and never guess a destructor.
  ::operator delete(g_last_allocation); g_last_allocation = nullptr;
  g_throw_producer = false;

  // Research candidates must come from this country's alternatives/tasks and
  // also belong to the effective definition database, not the first global IDs.
  Put(g_country.data(), 0x15e0U + 0x10U, static_cast<const void*>(g_country.data()));
  Put(g_country.data(), 0x15e0U + 0x110U, technologies.data());
  Put(g_country.data(), 0x15e0U + 0x11cU, std::int32_t{1});
  DefinitionDb tech_db{{}, technologies.data(), 1U, 1}; const void* tech_db_ptr = &tech_db;
  std::array<RecoveredDefinitionDatabase, 1> definitions{{{"CTechnology", reinterpret_cast<std::uintptr_t>(&tech_db_ptr),
      reinterpret_cast<std::uintptr_t>(&null_object), 0x50U, 0x5cU, 0x10U}}};
  sdk.definition_databases = definitions;
  const auto building_metadata = commands[0];
  commands[0].name = "research"; commands[0].class_name = "CResearchTechnologyCommand";
  const auto candidate = ResolveNativeProducerCandidate(game, sdk, commands[0], kCountry, 0U);
  ok &= Expect(candidate.definition == &g_tech && candidate.definition_key == "tech_fixture" &&
      candidate.native_rule_valid == true && candidate.candidate_count == 1U, "research did not bind country alternatives + native rules");
  g_rule = false;
  const auto rejected = ResolveNativeProducerCandidate(game, sdk, commands[0], kCountry, 0U);
  ok &= Expect(rejected.definition == &g_tech && rejected.native_rule_valid == false,
      "normal rule false was misclassified as structure failure");
  g_rule = true;
  const auto exhausted = ResolveNativeProducerCandidate(game, sdk, commands[0], kCountry, 1U);
  ok &= Expect(exhausted.reason == "candidate_index_exhausted", "candidate exhaustion wrapped and replayed another input");
  Put(g_country.data(), 0x15e0U + 0x10U, static_cast<const void*>(g_colony.data()));
  const auto owner_mismatch = ResolveNativeProducerCandidate(game, sdk, commands[0], kCountry, 0U);
  ok &= Expect(owner_mismatch.reason == "technology_status_country_mismatch", "foreign country status accepted");
  ok &= Expect(g_children == g_child_dtors && g_deleting_dtors + 1 == g_factories,
      "producer tests leaked or double deleted a command outside the explicit quarantine");
  commands[0] = building_metadata;
  sdk.definition_databases = {};
  // A later selector position is reachable without rescanning/repeating the
  // first sixteen; null definition slots still consume cursor positions.
  std::array<const void*, 18> paged_types{};
  paged_types[16] = &g_building;
  types.data = paged_types.data(); types.count = 18; types.capacity = 18;
  const int before_page = g_queries;
  const auto late_building = ResolveNativeProducerCandidate(game, sdk, commands[0], kCountry, 16U);
  ok &= Expect(late_building.reason.empty() && late_building.definition == &g_building &&
      late_building.candidate_count == 18U && !late_building.truncated && g_queries == before_page + 1,
      "native building page lost a selector position beyond the first sixteen");
  const auto empty_building_position = ResolveNativeProducerCandidate(game, sdk, commands[0], kCountry, 17U);
  ok &= Expect(empty_building_position.reason == "building_definition_slot_empty" &&
      empty_building_position.candidate_count == 18U && g_queries == before_page + 1,
      "empty definition position wrapped or performed a native query");
  const auto end_buildings = ResolveNativeProducerCandidate(game, sdk, commands[0], kCountry, 18U);
  ok &= Expect(end_buildings.reason == "candidate_index_exhausted", "native building page failed to terminate");
  options.candidate_index = 16U;
  const auto late_validation = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(late_validation.payload.find("\"native_is_valid\":true") != std::string::npos &&
      late_validation.payload.find("\"candidate_index\":16") != std::string::npos,
      "native probe rejected a qualified paged building input");
  options.candidate_index = 0U;
  types.data = building_types.data(); types.count = 1; types.capacity = 1;
  profile.core.post_command_to_session = reinterpret_cast<std::uintptr_t>(&TestPost);
  int transfers = 0;
  const int final_posts_before = g_research_posts;
  options.transfer_validated = [&](NativeCommandBuilder& builder, std::uint32_t country,
                                   std::string_view identity, std::string&) {
    ++transfers;
    if (country != kCountry || identity.empty()) return false;
    void* command = builder.ReleaseForSubmission();
    ok &= Expect(!game.PostCommand(command), "fake build bypassed multiplayer guard");
    TestPost(command, false);
    return true;
  };
  const auto posted = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(posted.payload.find("\"post_invoked\":true") != std::string::npos &&
      posted.payload.find("\"submitted\":false") != std::string::npos &&
      posted.payload.find("\"destroyed\":false") != std::string::npos && transfers == 1 && g_research_posts == final_posts_before + 1 &&
      g_children == g_child_dtors && g_deleting_dtors + 1 == g_factories,
      "shared native provider transfer leaked/double-destroyed or claimed unproven acceptance");
  g_rule = false;
  const auto no_post = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(no_post.payload.find("\"post_invoked\":false") != std::string::npos &&
      transfers == 1 && g_research_posts == final_posts_before + 1 && g_children == g_child_dtors,
      "native IsValid=false reached the transfer callback");
  const auto calls_before_roundtrip = g_factories;
  options.serialization_roundtrip = true;
  const auto no_roundtrip_post = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(no_roundtrip_post.payload.find("serialization_probe_cannot_transfer_or_post") != std::string::npos &&
      g_factories == calls_before_roundtrip && transfers == 1,
      "serialization comparison entered a submitting invocation");
  options.transfer_validated = {};
  const auto decoded_body = DecodeSerializedProbeBody("01020304");
  ok &= Expect(SerializedBodySha256({}) == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "empty SHA256 mismatch");
  const std::array<unsigned char,3> abc{'a','b','c'};
  ok &= Expect(SerializedBodySha256(abc) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", "SHA256 abc mismatch");
  const std::vector<unsigned char> multi(1000,'a');
  ok &= Expect(SerializedBodySha256(multi) == "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3", "multiblock SHA256 mismatch");
  for(const bool predicate : {false,true}) {
    std::string order;
    const auto result=RunOrderedReaderProbe({
      [&]()->void*{order+='R';return &order;},
      [&](void*){order+='I';},[&](void*){order+='V';return predicate;},
      [&](void*){order+='W';return std::vector<unsigned char>{1};},
      [&](void*){order+='D';}},BodyProvenance::kUntrusted,true);
    ok &= Expect(order==(predicate?"RIVWD":"RIVD") && result.valid==predicate && result.writer_invoked==predicate,
        "untrusted Reader order or false-predicate destruction changed");
  }
  {
    bool created=false;
    try { (void)RunOrderedReaderProbe({[&]()->void*{created=true;return nullptr;},{},{},{},{}},BodyProvenance::kUntrusted,false);
      ok=false; } catch(const std::invalid_argument&) {}
    ok &= Expect(!created,"untrusted read-only bypass reached Reader");
    std::string order;
    (void)RunOrderedReaderProbe({[&]()->void*{order+='R';return &order;},[&](void*){order+='I';},
      [&](void*){order+='V';return false;},[&](void*){order+='W';return std::vector<unsigned char>{1};},
      [&](void*){order+='D';}},BodyProvenance::kCapturedNativeWriter,true);
    ok &= Expect(order=="RIVWD","explicit native provenance lost invalid-body fidelity exception");
    // A matching provenance digest is not an argument to the production API.
    // The same operations still must validate and destroy without Writer.
    order.clear();
    const auto production=RunProductionReaderProbe({[&]()->void*{order+='R';return &order;},[&](void*){order+='I';},
      [&](void*){order+='V';return false;},[&](void*){order+='W';return std::vector<unsigned char>{1};},
      [&](void*){order+='D';}});
    ok &= Expect(order=="RIVD" && !production.writer_invoked,"production accepted a provenance Writer exception");
    order.clear();
    try { (void)RunOrderedReaderProbe({[&]()->void*{order+='R';return &order;},[&](void*){order+='I';},
      [&](void*){order+='V';return true;},[&](void*)->std::vector<unsigned char>{order+='W';throw std::runtime_error("writer");},
      [&](void*){order+='D';}},BodyProvenance::kUntrusted,true); ok=false; } catch(const std::runtime_error&) {}
    ok &= Expect(order=="RIVWD","writer exception failed to destroy Reader object");
  }
  ok &= Expect(decoded_body && *decoded_body == std::vector<unsigned char>({1,2,3,4}),
      "serialized diagnostic body hex changed its bytes");
  for (const auto invalid : {"", "0", "00", "000", "gg00", "AA00"}) {
    ok &= Expect(!DecodeSerializedProbeBody(invalid), "malformed body hex reached native Reader");
  }
  ok &= Expect(!DecodeSerializedProbeBody(std::string(5122U, 'a')),
      "oversized serialized diagnostic body accepted");
  commands[0].lifecycle_probe_safe = false;
  const auto no_roundtrip_lifecycle = ProbeRecoveredCommand(game, sdk, "building", options);
  ok &= Expect(no_roundtrip_lifecycle.payload.find("serialization_probe_factory_lifecycle_unresolved") != std::string::npos &&
      g_factories == calls_before_roundtrip,
      "serialization comparison bypassed an unresolved Factory lifecycle");
  return ok ? 0 : 1;
}
