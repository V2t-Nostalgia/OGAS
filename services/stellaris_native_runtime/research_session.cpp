#include "iag_native_runtime/research_session.h"
#include "iag_native_runtime/actor_control.h"
#include "iag_native_runtime/typed_constructor.h"
#include "iag_native_runtime/native_object_query.h"

#include <array>
#include <algorithm>
#include <fstream>
#include <charconv>
#include <chrono>
#include <cstring>
#include <sstream>
#include <vector>
#if !defined(_WIN32)
#include <dlfcn.h>
#endif

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/command_producers.h"
#include "iag_native_runtime/native_navigation.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/multiplayer_guard.h"
#include "iag_native_runtime/serialization_probe.h"

namespace iag::native_runtime {
namespace {

template <typename T>
T Read(const void* value, std::size_t offset) {
  T result{};
  std::memcpy(&result, static_cast<const unsigned char*>(value) + offset, sizeof(T));
  return result;
}

bool Prefix(const GameApi& game, std::uintptr_t rva, std::span<const unsigned char> bytes) {
  return game.IsTextPointer(reinterpret_cast<const void*>(game.Address(rva))) &&
      std::memcmp(reinterpret_cast<const void*>(game.Address(rva)), bytes.data(), bytes.size()) == 0;
}

bool ExactSession(const GameApi& game) {
  // Recovered from this exact ELF: IsMultiplayer(), GetLocalPlayer(), and the
  // named CPauseGame(CString const&, bool) producer, not a raw pause-bit write.
  const auto& p = game.profile().session;
  const auto verified = [&](const FunctionAnchor& anchor) {
    return anchor.offset && anchor.prefix && anchor.prefix_size &&
        Prefix(game, anchor.offset, {anchor.prefix, anchor.prefix_size});
  };
  return game.profile().platform_id == std::string_view{"linux-x86_64"} &&
      verified(p.is_multiplayer) && verified(p.get_local_player) &&
      verified(p.pause_constructor) && p.cheat_manager && p.pause_destructor;
}

const void* Idler(const GameApi& game) {
  const auto& p = game.profile().producer_queries;
  if (!p.current_in_game_idler || !p.in_game_idler_vtable) return nullptr;
  const auto* idler = Read<const void*>(reinterpret_cast<const void*>(game.Address(p.current_in_game_idler)), 0U);
  return idler && Read<std::uintptr_t>(idler, 0U) == game.Address(p.in_game_idler_vtable) ? idler : nullptr;
}

std::uint32_t Date(const GameApi& game) {
  return game.CurrentGameState() ? Read<std::uint32_t>(game.CurrentGameState(),
      game.profile().claim_war_commands.current_game_date_offset) : 0U;
}

bool SinglePlayerController(const GameApi& game, std::uint32_t country) {
  if (!MultiplayerWriteAllowed(game)) return false;
  const void* idler = Idler(game);
  if (!idler || Read<unsigned char>(idler, 0x180U) != 0U || !game.CurrentGameState()) return false;
  const void* actor = game.LocalObservedCountry();
  const auto* player = game.FunctionAt<const void* (*)(const void*)>(game.profile().session.get_local_player.offset)(game.CurrentGameState());
  return actor && actor == player && game.CountryId(actor) == country && country != UINT32_MAX;
}

const void* LiveExecutionCountry(const GameApi& game, std::uint32_t country) {
  if (country == UINT32_MAX) return nullptr;
  const auto& sdk = ActiveRecoveredSdk();
  const RecoveredObjectDatabase* countries = nullptr;
  for (const auto& database : sdk.object_databases) {
    if (database.class_name != "CCountry") continue;
    if (countries != nullptr) return nullptr;
    countries = &database;
  }
  if (countries == nullptr || sdk.build_id != game.profile().build_id) return nullptr;
  const auto* actor = game.ResolvePdxObject(
      {countries->database_rva, countries->null_rva, countries->id_offset}, country);
  return actor != nullptr && game.CountryId(actor) == country ? actor : nullptr;
}

std::string PauseOwner(const GameApi& game) {
  const void* idler = Idler(game);
  if (!idler) return {};
  const auto* value = static_cast<const unsigned char*>(idler) + 0x598U;
  const auto& p = game.profile().c_string;
  const int length = game.FunctionAt<int (*)(const void*)>(p.get_size)(value);
  if (length < 0 || length > 96) return {};
  const char* text = game.FunctionAt<const char* (*)(const void*)>(p.get_tchar_ptr)(value);
  return text ? std::string(text, static_cast<std::size_t>(length)) : std::string{};
}

std::unique_ptr<NativeCommandBuilder> PauseCommand(
    const GameApi& game, const RecoveredSdk& sdk, const std::string& who,
    bool paused, std::string& error) {
  auto command = NativeCommandBuilder::Create(game, sdk, "pausegame", error);
  if (!command) return nullptr;
  const auto& strings = game.profile().c_string;
  std::vector<unsigned char> name(strings.object_size);
  game.FunctionAt<void (*)(void*, const char*)>(strings.construct)(name.data(), who.c_str());
  bool populated = false;
  try {
    populated = command->ReconstructFromProducer(game.profile().session.pause_destructor,
        [&](void* value) {
          game.FunctionAt<void (*)(void*, const void*, bool)>(game.profile().session.pause_constructor.offset)(value, name.data(), paused);
        }, error);
  } catch (...) {
    game.FunctionAt<void (*)(void*)>(strings.destroy)(name.data());
    throw;
  }
  game.FunctionAt<void (*)(void*)>(strings.destroy)(name.data());
  if (!populated || !command->IsValid(&error)) return nullptr;
  return command;
}

bool Token(std::string_view token) {
  if (token.size() != 64U) return false;
  for (const char c : token) if (!((c >= 'a' && c <= 'f') || (c >= '0' && c <= '9'))) return false;
  return true;
}

bool NativeProducerAvailable(const GameApi& game, std::string_view name) {
  // Use the same exact-build, signature-qualified producers as discovery.
  // Effect verification is a separate receipt tier, not a second family list.
  const auto commands = NativeProducerCommands(game, ActiveRecoveredSdk());
  return std::find(commands.begin(), commands.end(), name) != commands.end();
}

StateQueryResult Rejected(std::string detail) {
  return {"rejected", "{}", std::move(detail)};
}

bool IsResearchProjectSentinel(const GameApi& game, const void* definition) {
  struct Profile { std::string_view build; std::uintptr_t global, vptr, invalid; };
  // Exact CTechQueueItem project constructors use this singleton, not nullptr.
  constexpr Profile profiles[]{
      {"121ecb516cbc5f1d39917fbcc36620534384e2c2",0x572cc08U,0x51db3b0U,0x1a42810U},
      {"d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46",0x460fe88U,0x40be410U,0x91b800U}};
  constexpr std::array<unsigned char,3> invalid{0x31,0xc0,0xc3};
  for (const auto& p : profiles) {
    if (p.build != game.profile().build_id) continue;
    const auto* global = reinterpret_cast<const void*>(game.Address(p.global));
    const auto* table = reinterpret_cast<const void*>(game.Address(p.vptr));
    if (!definition || !game.IsModulePointer(global) ||
        !game.IsModulePointer(static_cast<const unsigned char*>(global)+sizeof(void*)-1U) ||
        !game.IsModulePointer(table) ||
        !game.IsModulePointer(static_cast<const unsigned char*>(table)+0x18U-1U) ||
        !Prefix(game,p.invalid,invalid)) return false;
    return Read<const void*>(global,0U)==definition &&
        Read<std::uintptr_t>(definition,0U)==game.Address(p.vptr) &&
        Read<std::uintptr_t>(table,0x10U)==game.Address(p.invalid);
  }
  return false;
}

std::string ResearchState(const GameApi& game, const RecoveredSdk& sdk, const void* actor) {
  if (!actor) return "null";
  const auto* country = static_cast<const unsigned char*>(actor);
  const auto* status = country + game.profile().producer_queries.technology_status_offset;
  if (Read<const void*>(status, 0x10U) != country) return "null";
  std::ostringstream out;
  out << '[';
  bool first = true;
  for (std::size_t area = 0; area < 3U; ++area) {
    const auto* data = Read<const unsigned char*>(status, 0x50U + area * 24U);
    const auto count = Read<std::int32_t>(status, 0x5cU + area * 24U);
    if (count < 0 || count > 64 || (count && !data)) return "null";
    for (std::int32_t index = 0; index < count; ++index) {
      const auto* entry = data + static_cast<std::size_t>(index) * 0x28U;
      const auto* definition = Read<const void*>(entry,0x18U);
      const auto project = Read<std::uint32_t>(entry,0x20U);
      std::string key;
      if (project != UINT32_MAX) {
        if (!IsResearchProjectSentinel(game,definition)) return "null";
      } else {
        key = NativeCommandBuilder::DefinitionKeyForObject(game,sdk,"CTechnology",definition);
        if (key.empty() || key.find_first_of("\"\\\t\r\n") != std::string::npos) return "null";
      }
      if (!first) out << ',';
      first = false;
      out << "{\"area\":" << area;
      if (project != UINT32_MAX) out << ",\"special_project_id\":" << project;
      else out << ",\"technology\":\"" << key << '"';
      out << '}';
    }
  }
  out << ']';
  return out.str();
}

std::string CaptureStats(bool stop, bool resume) {
#if !defined(_WIN32)
  const auto records = reinterpret_cast<std::uint64_t (*)()>(::dlsym(RTLD_DEFAULT, "iag_stellaris_command_probe_records"));
  const auto dropped = reinterpret_cast<std::uint64_t (*)()>(::dlsym(RTLD_DEFAULT, "iag_stellaris_command_probe_dropped"));
  const auto toggle = reinterpret_cast<void (*)(bool)>(::dlsym(RTLD_DEFAULT, "iag_stellaris_command_probe_set_enabled"));
  if (records && dropped && toggle) {
    if (stop || resume) toggle(resume);
    return "{\"available\":true,\"records\":" + std::to_string(records()) +
        ",\"dropped\":" + std::to_string(dropped()) + '}';
  }
#else
  (void)stop; (void)resume;
#endif
  return "{\"available\":false,\"records\":null,\"dropped\":null}";
}

StateQueryResult InspectFederationNullObject(const GameApi& game, const RecoveredSdk& sdk, std::uint32_t country) {
#if defined(_WIN32)
  (void)game;(void)sdk;(void)country;
  return Rejected("federation_null_inspection_linux_only");
#else
  const auto& session=game.profile().session;
  const auto& getter=session.get_country_ship_designs;
  if(!SerializedBodyResearchEnabled() || !getter.offset || !getter.prefix || !getter.prefix_size ||
     !session.null_federation || !session.federation_vtable ||
     !Prefix(game,getter.offset,{getter.prefix,getter.prefix_size}))
    return Rejected("federation_null_inspection_exact_getter_required");
  struct Mapping {std::uintptr_t begin,end;std::string permissions,path;};
  std::vector<Mapping> maps;
  std::ifstream stream("/proc/self/maps");
  for(std::string line;std::getline(stream,line);) {
    std::istringstream row(line);std::string range,permissions,offset,device,inode,path;
    if(!(row>>range>>permissions>>offset>>device>>inode)) continue;
    std::getline(row,path);
    const auto dash=range.find('-');
    if(dash==std::string::npos) continue;
    maps.push_back({std::stoull(range.substr(0,dash),nullptr,16),std::stoull(range.substr(dash+1),nullptr,16),permissions,path});
  }
  const auto readable=[&](std::uintptr_t pointer,std::size_t bytes){
    for(const auto& map:maps) if(pointer>=map.begin && pointer<map.end && bytes<=map.end-pointer && map.permissions.starts_with("r")) return true;
    return false;
  };
  const auto global=game.Address(session.null_federation);
  if(!readable(global,sizeof(void*))) return Rejected("federation_null_global_unreadable");
  const auto instance=Read<std::uintptr_t>(reinterpret_cast<const void*>(global),0U);
  if(!instance || !readable(instance,0x270U)) return Rejected("federation_null_instance_unreadable");
  const void* actor=nullptr;
  for(const auto& database:sdk.object_databases) if(database.class_name=="CCountry")
    actor=game.ResolvePdxObject({database.database_rva,database.null_rva,database.id_offset},country);
  if(!actor || !readable(reinterpret_cast<std::uintptr_t>(actor)+0x1be8,4U)) return Rejected("federation_null_actor_unresolved");
  const auto federation=Read<std::uint32_t>(actor,0x1be8U);
  if(federation!=UINT32_MAX) return Rejected("federation_null_actor_has_non_null_federation_reference");
  const auto* result=game.FunctionAt<const void* (*)(const void*,int)>(getter.offset)(actor,1);
  const auto vptr=Read<std::uintptr_t>(reinterpret_cast<const void*>(instance),0U);
  const auto map=std::find_if(maps.begin(),maps.end(),[&](const auto& value){return instance>=value.begin && instance<value.end;});
  if(map==maps.end() || Read<std::uintptr_t>(reinterpret_cast<const void*>(global),0U)!=instance ||
      Read<std::uint32_t>(actor,0x1be8U)!=federation) return Rejected("federation_null_state_changed");
  std::ostringstream out;
  out<<"{\"country\":"<<country<<",\"federation_reference\":"<<federation
     <<",\"null_instance\":"<<instance<<",\"mapping_begin\":"<<map->begin<<",\"mapping_end\":"<<map->end
     <<",\"mapping_size\":"<<map->end-map->begin<<",\"mapping_permissions\":\""<<map->permissions
     <<"\",\"anonymous\":"<<(map->path.find_first_not_of(' ')==std::string::npos?"true":"false")
     <<",\"first_qword\":"<<vptr<<",\"expected_null_vptr\":"<<game.Address(session.federation_vtable)+0x10U
     <<",\"expected_null_vptr_matches\":"<<(vptr==game.Address(session.federation_vtable)+0x10U?"true":"false")
     <<",\"const_getter_result\":"<<reinterpret_cast<std::uintptr_t>(result)
     <<",\"getter_equals_null_plus_a8\":"<<(reinterpret_cast<std::uintptr_t>(result)==instance+0xa8U?"true":"false")
     <<",\"world_identity\":"<<reinterpret_cast<std::uintptr_t>(game.CurrentGameState())
     <<",\"game_date\":"<<Date(game)<<",\"read_only\":true,\"submitted\":false}";
  return {"confirmed",out.str(),"federation_null_const_getter_observed"};
#endif
}

}  // namespace

bool SetHeadlessPause(const GameApi& game, const RecoveredSdk& sdk, bool paused) {
  if (!MultiplayerWriteAllowed(game) || !ExactSession(game) ||
      sdk.build_id != game.profile().build_id || !Idler(game)) return false;
  const auto owner = PauseOwner(game);
  if (owner.starts_with("OGAS-") && owner != "OGAS-Headless") return false;
  std::string error;
  auto command = PauseCommand(game, sdk, "OGAS-Headless", paused, error);
  if (!command) return false;
  void* value = command->ReleaseForSubmission();
  if (!value) return false;
  if (game.PostCommand(value)) return true;
  game.DestroyCommand(value);
  return false;
}

StateQueryResult ResearchSession::BindReadOnly(
    const GameApi& game, const RecoveredSdk& sdk, std::uint32_t actor, std::uint32_t controller,
    std::uint64_t world, std::uint64_t instance, std::uint64_t actual_instance,
    std::string_view token, std::string_view sdk_fingerprint) {
  if (!NativeObjectQueriesAvailable(game,sdk) || sdk_fingerprint != sdk.metadata_fingerprint ||
      !ExactSession(game) || !SinglePlayerController(game,controller) || !LiveExecutionCountry(game,actor) ||
      !world || world != reinterpret_cast<std::uintptr_t>(game.CurrentGameState()) ||
      !instance || instance != actual_instance || !Token(token)) return Rejected("native_read_grant_identity_or_authority_mismatch");
  const auto generation=ActorControlWorldGeneration();
  for (auto it=read_grants_.begin(); it!=read_grants_.end();) {
    if (it->second.world!=world || it->second.instance!=instance || it->second.generation!=generation)
      it=read_grants_.erase(it);
    else ++it;
  }
  const auto key=std::string(token);
  const auto found=read_grants_.find(key);
  if (found!=read_grants_.end() && (found->second.actor!=actor || found->second.controller!=controller))
    return Rejected("native_read_grant_token_conflict");
  if (found==read_grants_.end() && read_grants_.size()>=128U) return Rejected("native_read_grant_capacity");
  read_grants_[key]={actor,controller,world,instance,generation};
  return {"confirmed", "{\"schema\":\"ogas.native_read_grant.v1\",\"world_identity\":" + std::to_string(world) +
      ",\"instance_id\":" + std::to_string(instance) + ",\"actor_country_id\":" + std::to_string(actor) +
      ",\"controller_country_id\":" + std::to_string(controller) + ",\"game_date\":" + std::to_string(Date(game)) +
      ",\"read_only\":true,\"submitted\":false,\"post_budget\":null}", "native_read_only_session_grant"};
}

bool ResearchSession::AuthorizeRead(
    const GameApi& game, std::uint32_t country, std::uint64_t world, std::uint64_t instance,
    std::string_view token, bool read_only, std::string& error) const {
  std::uint32_t controller=country_;
  if (read_only) {
    const auto found=read_grants_.find(std::string(token));
    if (found==read_grants_.end() || found->second.actor!=country ||
        found->second.world!=world || found->second.instance!=instance ||
        found->second.generation!=ActorControlWorldGeneration()) {
      error="native_read_grant_mismatch"; return false;
    }
    controller=found->second.controller;
  } else if (world!=world_ || instance!=instance_ || token!=token_ || world_generation_!=ActorControlWorldGeneration()) {
    error="native_read_research_grant_mismatch"; return false;
  }
  if (!ExactSession(game) || !SinglePlayerController(game,controller) || !LiveExecutionCountry(game,country) ||
      !world || reinterpret_cast<std::uintptr_t>(game.CurrentGameState())!=world) {
    error="native_read_session_authority_changed"; return false;
  }
  return true;
}

StateQueryResult ResearchSession::Control(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view operation,
    std::uint32_t country, std::uint64_t world, std::uint64_t instance,
    std::uint64_t actual_instance, std::uint32_t date, std::string_view token) {
  if (world_ && world_generation_ != ActorControlWorldGeneration()) {
    world_=0U; instance_=0U; country_=UINT32_MAX; initial_date_=0U; posts_=0U;
    token_.clear(); pause_owned_=false; permits_.clear(); read_grants_.clear();
  }
  if (operation == "actor_status" || operation == "actor_claim" || operation == "actor_release") {
    // The controller owns the existing grant; the requested actor is a live
    // generation-bearing reference. Status neither binds nor grants writes.
    if (sdk.metadata_fingerprint.size() != 64U || sdk.build_id != game.profile().build_id ||
        !world_ || !instance_ || !Token(token) || !instance || instance != actual_instance ||
        Date(game) != date) return Rejected("research_actor_state_identity_mismatch");
    std::string error;
    if (!AuthorizeRead(game, country, world, instance, token, false, error)) return Rejected(error);
    const auto paused = NativeProducerFixturePaused(game);
    if (!paused) return Rejected("research_pause_state_unknown");
    const auto* actor = LiveExecutionCountry(game, country);
    const auto state = ResearchState(game, sdk, actor);
    if (state == "null") return Rejected("research_actor_state_unresolved");
    const auto guard = MultiplayerGuardStatus();
    if (!MultiplayerAdmissionOpen()) return Rejected("research_actor_state_guard_unconfirmed");
    if (!AuthorizeRead(game, country, world, instance, token, false, error)) return Rejected(error);
    if (Date(game) != date || NativeProducerFixturePaused(game) != paused ||
        LiveExecutionCountry(game, country) != actor)
      return Rejected("research_actor_state_changed");
    if (operation != "actor_status") {
      if (!*paused) return Rejected("actor_control_requires_paused_session");
      const bool changed = operation == "actor_claim"
          ? ClaimActorControl(game,actor,country,world,instance,error)
          : ReleaseActorControl(game,country,world,instance,error);
      if (!changed) return Rejected(error);
    }
    std::ostringstream out;
    out << "{\"schema\":\"ogas.phase2.actor_state.v1\",\"world_identity\":" << world_
        << ",\"instance_id\":" << instance_ << ",\"country_id\":" << country
        << ",\"controller_country_id\":" << country_ << ",\"game_date\":" << date
        << ",\"paused\":" << (*paused ? "true" : "false")
        << ",\"single_player\":true,\"authorized\":true,\"multiplayer_guard\":" << guard
        << ",\"post_invocations\":" << posts_ << ",\"research_state\":" << state
        << ",\"native_ai_control\":" << ActorControlStatus(game,country,world,instance)
        << ",\"submitted\":false}";
    return {"confirmed", out.str(), "research_actor_state_no_world_change"};
  }
  if (sdk.metadata_fingerprint.size() != 64U || sdk.build_id != game.profile().build_id ||
      !ExactSession(game) || !SinglePlayerController(game, country)) return Rejected("research_exact_single_player_actor_required");
  if (!world || reinterpret_cast<std::uintptr_t>(game.CurrentGameState()) != world ||
      !instance || instance != actual_instance || Date(game) != date || !Token(token)) return Rejected("research_stale_identity_or_date");
  const auto paused = NativeProducerFixturePaused(game);
  if (!paused) return Rejected("research_pause_state_unknown");
  if (operation == "bind") {
    if (world_ || !*paused) return Rejected("research_binding_requires_fresh_paused_session");
    world_ = world; instance_ = instance; country_ = country; initial_date_ = date; token_ = token;
    world_generation_ = ActorControlWorldGeneration();
  } else if (world_ != world || instance_ != instance || country_ != country || token_ != token) {
    return Rejected("research_grant_mismatch");
  }
  if (operation == "check_pause_constructor") {
    std::string error;
    auto command = PauseCommand(game, sdk, "OGAS-" + token_.substr(0, 24), true, error);
    if (!command) return Rejected("research_pause_constructor:" + error);
  } else if(operation=="inspect_federation_null") {
    if(!*paused) return Rejected("federation_null_inspection_requires_paused_fixture");
    return InspectFederationNullObject(game,sdk,country);
  } else if (operation == "pause" || operation == "resume") {
    const std::string owner = "OGAS-" + token_.substr(0, 24);
    if (operation == "pause") {
      if (*paused) return Rejected("research_user_or_existing_pause_not_owned");
    } else if (!pause_owned_ || !*paused || PauseOwner(game) != owner) {
      pause_owned_ = false;
      return Rejected("research_resume_ownership_not_proven");
    }
    std::string error;
    auto command = PauseCommand(game, sdk, owner, operation == "pause", error);
    if (!command) return Rejected("research_pause_constructor:" + error);
    void* value = command->ReleaseForSubmission();
    if (!value) return Rejected("research_ownership_transfer_failed");
    if (!game.PostCommand(value)) {
      game.DestroyCommand(value);
      return Rejected(MultiplayerGuardReason());
    }
    pause_owned_ = operation == "pause";
    return {"pending", "{\"post_invoked\":true,\"submitted\":false,\"executed\":false}",
            "research_pause_post_returned_verify_state_and_capture"};
  } else if (operation != "bind" && operation != "status" &&
             operation != "capture_stop" && operation != "capture_resume") {
    return Rejected("research_control_operation_unknown");
  }
  std::ostringstream out;
  out << "{\"schema\":\"ogas.phase2.session.v1\",\"world_identity\":" << world_
      << ",\"instance_id\":" << instance_ << ",\"country_id\":" << country_
      << ",\"game_date\":" << date << ",\"initial_date\":" << initial_date_
      << ",\"single_player\":true,\"human_ai\":"
      << (Read<unsigned char>(reinterpret_cast<const void*>(game.Address(game.profile().session.cheat_manager)), 0x79U) ? "true" : "false")
      << ",\"paused\":" << (*paused ? "true" : "false")
      << ",\"authorized\":true,\"multiplayer_guard\":" << MultiplayerGuardStatus()
      << ",\"pause_owned\":" << (pause_owned_ && *paused && PauseOwner(game) == "OGAS-" + token_.substr(0,24) ? "true" : "false")
      << ",\"research_state\":" << ResearchState(game, sdk, game.LocalObservedCountry())
      << ",\"capture\":" << CaptureStats(operation == "capture_stop", operation == "capture_resume")
      << ",\"post_invocations\":" << posts_ << ",\"submitted\":false}";
  return {"confirmed", out.str(), "research_session_no_world_change"};
}

bool ResearchSession::AuthorizeSubmission(
    const GameApi& game, std::string_view command, std::uint32_t country,
    std::uint64_t world, std::uint64_t instance, std::uint32_t date,
    std::string_view token, std::string& error) const {
  if (!AuthorizeContext(game, country, world, instance, date, token, error)) return false;
  if (!ActorControlAllowsSubmission(game,country,world,instance,error)) return false;
  if (!NativeProducerAvailable(game, command)) { error = "research_native_producer_unavailable"; return false; }
  return true;
}

StateQueryResult ResearchSession::InspectSerializedCommand(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    std::uint32_t country, std::uint64_t world, std::uint64_t instance,
    std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint,
    std::string_view body_hex, bool check_validity, std::string_view provenance,
    std::string_view provenance_sha256, const std::function<void(std::string_view)>& trace,
    std::string_view affordance_family) const {
  if (!SerializedBodyResearchEnabled()) return Rejected("serialized_body_research_disabled");
  if (sdk.metadata_fingerprint != sdk_fingerprint) return Rejected("serialized_body_sdk_mismatch");
  std::string error;
  if (!AuthorizeContext(game, country, world, instance, date, token, error)) return Rejected(error);
  auto result = ProbeNativeSerializedBody(game, sdk, command_name, body_hex, check_validity,
                                        provenance, provenance_sha256, trace, affordance_family, country);
  if (reinterpret_cast<std::uintptr_t>(game.CurrentGameState()) != world || Date(game) != date ||
      NativeProducerFixturePaused(game) != true) return Rejected("serialized_body_probe_state_changed");
  result.pop_back();
  result += ",\"world_identity\":" + std::to_string(world) + ",\"instance_id\":" + std::to_string(instance) +
      ",\"game_date_before\":" + std::to_string(date) + ",\"game_date_after\":" + std::to_string(Date(game)) + '}';
  // This diagnostic cannot transfer an object, increment posts_, or grant a
  // capability. Reader/Writer exceptions reach the existing Idle boundary.
  return {"confirmed", std::move(result), "serialized_body_probe_non_submitting"};
}

StateQueryResult ResearchSession::InspectObject(
    const GameApi& game, const RecoveredSdk& sdk, const NativeObjectQuery& query,
    std::uint32_t country, std::uint64_t world, std::uint64_t instance,
    std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint,
    std::uint64_t tick, bool read_only) const {
  if (sdk.metadata_fingerprint != sdk_fingerprint) return Rejected("native_object_sdk_mismatch");
  std::string error;
  if (!AuthorizeRead(game, country, world, instance, token, read_only, error)) return Rejected(error);
  if (read_only && NativeObjectQueryRequiresResearch(query))
    return Rejected("native_selector_requires_research_qualification");
  if (query.operation == "scoped_ids" && query.reference != country)
    return Rejected("scoped_query_actor_mismatch");
  const auto before=Date(game);
  if (query.require_frozen_date && (before!=date || NativeProducerFixturePaused(game)!=true))
    return Rejected("native_object_fixed_date_required");
  if (!ValidNativeObjectQuery(query)) return Rejected("native_object_query_not_qualified");
  auto result = query.operation == "navigation"
      ? InspectNativeNavigation(game, sdk, country, query.reference, *ParseNavigationTarget(query.accessor))
      : InspectNativeObject(game, sdk, query);
  if (!AuthorizeRead(game, country, world, instance, token, read_only, error)) return Rejected(error);
  const auto after=Date(game);
  if (before!=after) return Rejected("native_object_changed_inside_game_thread_query");
  if (result.outcome != "confirmed") return result;
  result.payload.pop_back();
  result.payload += ",\"world_identity\":" + std::to_string(world) + ",\"instance_id\":" + std::to_string(instance) +
      ",\"game_date_before\":" + std::to_string(before) + ",\"game_date_after\":" + std::to_string(after) +
      ",\"tick\":" + std::to_string(tick) + ",\"actor_country_id\":" + std::to_string(country) +
      ",\"frozen_date_required\":" + (query.require_frozen_date ? "true" : "false") +
      ",\"authorization\":\"" + (read_only ? "read_only" : "research") + "\"}";
  if (result.payload.size()>query.response_budget) return Rejected("native_object_response_metadata_budget");
  return result;
}

StateQueryResult ResearchSession::InspectObjects(
    const GameApi& game, const RecoveredSdk& sdk, std::span<const NativeObjectQuery> queries,
    std::uint32_t country, std::uint64_t world, std::uint64_t instance,
    std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint,
    std::uint64_t tick, bool read_only, std::uint32_t response_budget, std::uint32_t time_budget_us) const {
  if (queries.empty() || response_budget<4096U || response_budget>kNativeObjectResponseBudget ||
      !time_budget_us || time_budget_us>kNativeObjectFrozenTimeBudgetUs) return Rejected("native_object_batch_outside_budget");
  for (const auto& query : queries) {
    if (!ValidNativeObjectQuery(query) ||
        (query.operation != "serialize" && query.operation != "serialize_root") ||
        (time_budget_us>kNativeObjectTimeBudgetUs && !query.require_frozen_date))
      return Rejected("native_object_batch_query_not_qualified");
    if (read_only && NativeObjectQueryRequiresResearch(query))
      return Rejected("native_selector_requires_research_qualification");
  }
  std::string error;
  if (sdk.metadata_fingerprint!=sdk_fingerprint || !NativeObjectQueriesAvailable(game,sdk)) return Rejected("native_object_sdk_mismatch");
  if (!AuthorizeRead(game,country,world,instance,token,read_only,error)) return Rejected(error);
  const auto before=Date(game);
  for (const auto& query : queries)
    if (query.require_frozen_date && (before!=date || NativeProducerFixturePaused(game)!=true))
      return Rejected("native_object_fixed_date_required");
  const auto started=std::chrono::steady_clock::now();
  std::string payload = "{\"schema\":\"ogas.native_objects.v3\",\"submitted\":false,\"objects\":[";
  bool first = true;
  std::size_t completed=0, unresolved=0;
  std::string stopped="complete";
  for (auto query : queries) {
    if (completed && std::chrono::steady_clock::now()-started>=std::chrono::microseconds(time_budget_us)) {
      stopped="time_budget"; break;
    }
    // Each member consumes the remaining wire budget, including its metadata.
    if (payload.size()+5120U>response_budget) { stopped="response_budget"; break; }
    query.response_budget=static_cast<std::uint32_t>(response_budget-payload.size()-1024U);
    auto result = InspectObject(game, sdk, query, country, world, instance, date, token, sdk_fingerprint, tick, read_only);
    // Serialized collections may retain dead references. Preserve the failed
    // selector in this same Idle snapshot; never substitute a different generation.
    if (result.outcome == "rejected" && result.detail == "native_object_reference_stale") {
      result = {"confirmed", NativeObjectUnresolvedJson(query, sdk_fingerprint, country, world, instance,
          before, tick, read_only), "native_object_reference_stale"};
      ++unresolved;
    }
    if (result.outcome != "confirmed") return result;
    if (payload.size()+result.payload.size()+1024U>response_budget) return Rejected("native_object_response_metadata_budget");
    if (!first) payload += ',';
    first = false;
    payload += result.payload;
    ++completed;
  }
  if (!AuthorizeRead(game,country,world,instance,token,read_only,error) || Date(game)!=before)
    return Rejected("native_object_batch_context_changed");
  payload += "],\"world_identity\":" + std::to_string(world) + ",\"instance_id\":" + std::to_string(instance) +
      ",\"game_date\":" + std::to_string(before) + ",\"tick\":" + std::to_string(tick) +
      ",\"actor_country_id\":" + std::to_string(country) + ",\"sdk_fingerprint\":\"" + std::string(sdk_fingerprint) +
      "\",\"requested_count\":" + std::to_string(queries.size()) + ",\"completed_count\":" + std::to_string(completed) +
      ",\"unresolved_count\":" + std::to_string(unresolved) +
      ",\"next_index\":" + (completed<queries.size() ? std::to_string(completed) : "null") +
      ",\"stop_reason\":\"" + stopped + "\",\"response_budget\":" + std::to_string(response_budget) +
      ",\"time_budget_us\":" + std::to_string(time_budget_us) + ",\"elapsed_ns\":" +
      std::to_string(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-started).count()) + '}';
  return {"confirmed", std::move(payload), "native_objects_read_only_batch"};
}

bool ResearchSession::AuthorizeContext(
    const GameApi& game, std::uint32_t country, std::uint64_t world,
    std::uint64_t instance, std::uint32_t date, std::string_view token,
    std::string& error) const {
  // The grant belongs to this single-player world/controller. The Command's
  // actor is an ordinary generation-bearing invocation argument, not a player
  // or AI capability class. Native IsValid and the actor binding still apply.
  if (!ExactSession(game) || !SinglePlayerController(game, country_)) error = "research_exact_single_player_actor_required";
  else if (!LiveExecutionCountry(game, country)) error = "research_execution_country_reference_unresolved";
  else if (world_generation_ != ActorControlWorldGeneration() || world != world_ || instance != instance_ || token != token_ ||
           reinterpret_cast<std::uintptr_t>(game.CurrentGameState()) != world_ || date != Date(game)) error = "research_grant_or_fixture_mismatch";
  else if (NativeProducerFixturePaused(game) != true) error = "research_submission_requires_paused_fixture";
  else if (posts_ >= 1024U) error = "research_session_post_budget_exhausted";
  else return true;
  return false;
}

bool ResearchSession::TransferValidated(
    const GameApi& game, NativeCommandBuilder& builder,
    std::uint32_t country, std::string_view identity,
    std::string_view expected_identity, std::string& error, std::string* writer_evidence) {
  if (identity.empty() || identity != expected_identity) {
    error = "research_candidate_identity_changed";
    return false;
  }
  if (!AuthorizeSubmission(game, builder.metadata().name, country, world_, instance_, Date(game), token_, error)) return false;
  if(writer_evidence) *writer_evidence=NativeSubmissionBodyEvidence(game,builder);
  void* value = builder.ReleaseForSubmission();
  if (!value) { error = "research_ownership_transfer_failed"; return false; }
  if (!game.PostCommand(value)) {
    game.DestroyCommand(value);
    error = MultiplayerGuardReason();
    return false;
  }
  ++posts_;
  return true;
}

bool ResearchSession::ConstraintPermit(
    const GameApi& game, NativeCommandBuilder& builder,
    const RecoveredConstraintCandidate& candidate, std::uint32_t country,
    std::string_view token, std::string_view actor_field,
    std::string_view postcondition, std::string_view evidence_digest,
    bool post, std::string& error, std::string* writer_evidence) {
  if (!AuthorizeContext(game, country, candidate.expected_world,
      candidate.expected_instance, candidate.expected_date, token, error)) return false;
  const auto& meta = builder.metadata();
  const bool typed=candidate.constructor.has_value();
  if ((!typed && (!meta.lifecycle_probe_safe || (!meta.flat_layout_complete && !meta.population_layout_complete))) ||
      meta.context_free_validator ||
      (typed && !QualifiedTypedConstructor(ActiveRecoveredSdk(),meta.name,candidate)) ||
      !Token(candidate.sdk_fingerprint) || !Token(evidence_digest)) {
    error = "research_candidate_layout_lifecycle_or_review_proof_missing";
    return false;
  }
  if (postcondition != "research_state" && postcondition != "fleet_order" &&
      postcondition != "state_delta" && postcondition != "object_lifecycle") {
    error = "research_postcondition_contract_missing";
    return false;
  }
  bool actor_bound = typed && TypedConstructorActorMatches(game,ActiveRecoveredSdk(),meta.name,candidate,actor_field,country);
  std::string payload(meta.name);
  payload += ':' + std::to_string(candidate.expected_date) + ':' +
      std::to_string(country) + ':' + std::string(actor_field) + ':' +
      std::string(postcondition) + ':' + std::string(evidence_digest);
  if (typed) payload += ":native_typed_constructor:"+std::to_string(candidate.constructor->rva)+':' +
      candidate.constructor->profile_sha256+':' +candidate.constructor->parameter_map_sha256;
  for (const auto& binding : candidate.bindings) {
    if (!typed && binding.field == actor_field && binding.storage_kind == "ref" && binding.value == std::to_string(country)) {
      for (const auto& field : meta.fields) {
        if (field.name == actor_field && field.reference_type == "CCountry") actor_bound = true;
      }
    }
    payload += '|' + binding.field + '~' + binding.storage_kind + '~' + binding.value;
  }
  const bool fleet_actor = actor_field.starts_with("fleet_controller.");
  const bool object_actor = actor_field.starts_with("object_country.");
  if (!typed && !actor_bound && actor_field.starts_with("object_roles."))
    actor_bound = NativeRoleActorMatches(game,ActiveRecoveredSdk(),meta,candidate,actor_field,country);
  if (!typed && !actor_bound && (fleet_actor || object_actor)) {
    const auto prefix = fleet_actor ? std::string_view{"fleet_controller."}
                                    : std::string_view{"object_country."};
    const auto name = actor_field.substr(prefix.size());
    const RecoveredField* sole_reference = nullptr;
    std::size_t reference_count = 0U;
    for (const auto& field : meta.fields) {
      if (field.storage_kind == "ref" || field.storage_kind == "reference_array") {
        ++reference_count;
        sole_reference = &field;
      }
    }
    if (reference_count == 1U && sole_reference != nullptr &&
        sole_reference->name == name &&
        (!fleet_actor || (sole_reference->storage_kind == "ref" && sole_reference->reference_type == "CFleet"))) {
      for (const auto& binding : candidate.bindings) {
        if (binding.field != name || binding.storage_kind != sole_reference->storage_kind) continue;
        const auto refs = DecodeRecoveredReferenceIds(binding.value);
        if (!refs || (binding.storage_kind == "ref" && refs->size() != 1U)) continue;
        actor_bound = true;
        for (const auto ref : *refs) {
          if (NativeObjectCountryRef(game, ActiveRecoveredSdk(), sole_reference->reference_type, ref)
              != std::optional<std::uint32_t>{country}) {
            actor_bound = false;
            break;
          }
        }
      }
    }
  }
  if (!actor_bound) { error = "research_reviewed_actor_field_not_bound"; return false; }
  const auto key = std::string(candidate.identity);
  const auto found = permits_.find(key);
  if (!post) {
    if (permits_.size() >= 64U || found != permits_.end()) {
      error = "research_candidate_review_capacity_or_duplicate";
      return false;
    }
    permits_.emplace(key, std::move(payload));
    error = "research_candidate_approved_not_posted";
    return false;
  }
  if (found == permits_.end() || found->second != payload) {
    error = "research_exact_candidate_approval_missing";
    return false;
  }
  if (!ActorControlAllowsSubmission(game,country,candidate.expected_world,candidate.expected_instance,error)) return false;
  // Consume before transfer. Even an uncertain result can never replay this
  // permit; the transport also retains its side-effect request ID.
  permits_.erase(found);
  if(writer_evidence) *writer_evidence=NativeSubmissionBodyEvidence(game,builder);
  void* value = builder.ReleaseForSubmission();
  if (!value) { error = "research_ownership_transfer_failed"; return false; }
  if (!game.PostCommand(value)) {
    game.DestroyCommand(value);
    error = MultiplayerGuardReason();
    return false;
  }
  ++posts_;
  return true;
}

}  // namespace iag::native_runtime
