#pragma once

#if !defined(_WIN32)
#include "iag_native_runtime/multiplayer_guard.h"
#include "iag_native_runtime/multiplayer_profile.h"
#include "iag_native_runtime/native_object_query.h"
#if defined(IAG_NATIVE_RUNTIME_GAME_454)
#include "iag_native_runtime/native_object_profiles_4_5_4.h"
#else
#include "iag_native_runtime/native_object_profiles_4_5_2.h"
#endif
#include <algorithm>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

// Link wrapping changes only this test executable's observed world epoch.
// Production Load/constructor invalidation is exercised in actor_control_test.
inline std::uint64_t actor_fixture_generation = 0;
extern "C" std::uint64_t __real__ZN3iag14native_runtime27ActorControlWorldGenerationEv() noexcept;
extern "C" std::uint64_t __wrap__ZN3iag14native_runtime27ActorControlWorldGenerationEv() noexcept {
  return __real__ZN3iag14native_runtime27ActorControlWorldGenerationEv()+actor_fixture_generation;
}

namespace actor_status_fixture {
using namespace iag::native_runtime;

inline const void* controller = nullptr;
inline std::function<void()> during_read;
inline const void* Local(const void*) { return controller; }
inline int Size(const void* value) {
  if (during_read) {
    auto callback = std::move(during_read);
    during_read = {};
    callback();
  }
  return static_cast<int>(static_cast<const std::string*>(value)->size());
}
inline const char* Text(const void* value) { return static_cast<const std::string*>(value)->data(); }
template<class T> void Put(void* destination, std::size_t offset, T value) {
  std::memcpy(static_cast<unsigned char*>(destination)+offset, &value, sizeof(value));
}
inline void Require(bool result, const char* message) {
  if (!result) throw std::runtime_error(message);
}

// Runs real session/guard code over isolated synthetic memory, not a game.
// Fork preserves the production process-lifetime lock without a reset API.
inline void Run() {
  const auto& active = ActiveRecoveredSdk();
  const auto* guard = MultiplayerProfile(active.build_id);
  Require(guard != nullptr, "actor fixture requires exact Linux guard profile");
  const RecoveredObjectDatabase* countries = nullptr;
  for (const auto& db : active.object_databases)
    if (db.class_name == "CCountry") countries = &db;
  Require(countries != nullptr, "actor fixture requires recovered country database");
  auto size = std::max({guard->lobby_state, guard->idler_slot, guard->current_idler_slot,
                        countries->database_rva, countries->null_rva})+4096U;
  for (const auto& hook : guard->hooks) size = std::max(size, hook.rva+4096U);
  auto* memory = static_cast<unsigned char*>(::mmap(nullptr, size, PROT_READ|PROT_WRITE,
      MAP_PRIVATE|MAP_ANONYMOUS, -1, 0));
  Require(memory != MAP_FAILED, "actor fixture mmap failed");
  const auto base = reinterpret_cast<std::uintptr_t>(memory);
  for (const auto& hook : guard->hooks) std::memcpy(memory+hook.rva, hook.bytes.data(), hook.size);
  BuildProfile profile{};
  profile.platform_id = "linux-x86_64";
  profile.build_id = active.build_id.data();
  profile.core.current_game_state = 4096U;
  profile.core.get_local_observed = reinterpret_cast<std::uintptr_t>(&Local)-base;
  profile.core.country_id_offset = countries->id_offset;
  const FunctionAnchor anchor{"fixture", reinterpret_cast<std::uintptr_t>(&Local)-base,
      reinterpret_cast<const unsigned char*>(&Local), 16U};
  profile.session.is_multiplayer = anchor;
  profile.session.get_local_player = anchor;
  profile.session.pause_constructor = anchor;
  profile.session.pause_destructor = anchor.offset;
  profile.session.cheat_manager = 0x6000U;
  profile.producer_queries.current_in_game_idler = guard->idler_slot;
  profile.producer_queries.in_game_idler_vtable = guard->idler_vtable;
  profile.producer_queries.idler_paused_offset = 0x200U;
  profile.producer_queries.paused_trigger = anchor;
  profile.producer_queries.technology_status_offset = 0x100U;
  profile.claim_war_commands.current_game_date_offset = 0x20U;
  profile.c_string.get_size = reinterpret_cast<std::uintptr_t>(&Size)-base;
  profile.c_string.get_tchar_ptr = reinterpret_cast<std::uintptr_t>(&Text)-base;
  GameApi game(base, profile);
  const std::array<RecoveredDefinitionDatabase,1> definitions{{
      {"CTechnology",0x5000U,0x5008U,0U,8U,0U}}};
  auto sdk = active;
  sdk.definition_databases = definitions;
  const std::string fingerprint(64U,'b');
  sdk.metadata_fingerprint = fingerprint;
  alignas(void*) std::array<unsigned char,4096> world{}, idler{}, human{}, actor{};
  const std::uint32_t actor_id = 0x01000001U;
  controller = human.data();
  Put(human.data(),countries->id_offset,std::uint32_t{0U});
  Put(actor.data(),countries->id_offset,actor_id);
  alignas(void*) std::array<unsigned char,0x28> country_database{};
  alignas(void*) std::array<unsigned char,0x20> entries{};
  Put(entries.data(),8U,static_cast<const void*>(human.data()));
  Put(entries.data(),24U,static_cast<const void*>(actor.data()));
  Put(country_database.data(),0x18U,entries.data());
  Put(country_database.data(),0x20U,std::uint32_t{2U});
  Put(memory,countries->database_rva,country_database.data());
  std::string human_tech="tech_controller", actor_tech="tech_target";
  std::array<const void*,2> techs{{&human_tech,&actor_tech}};
  alignas(void*) std::array<unsigned char,16> tech_database{};
  Put(tech_database.data(),0U,techs.data());
  Put(tech_database.data(),8U,std::int32_t{2});
  Put(memory,0x5000U,tech_database.data());
  alignas(void*) std::array<unsigned char,0x28> human_research{}, actor_research{};
  Put(human_research.data(),0x18U,static_cast<const void*>(&human_tech));
  Put(actor_research.data(),0x18U,static_cast<const void*>(&actor_tech));
  Put(human_research.data(),0x20U,UINT32_MAX);
  Put(actor_research.data(),0x20U,UINT32_MAX);
  Put(human.data(),0x110U,static_cast<const void*>(human.data()));
  Put(actor.data(),0x110U,static_cast<const void*>(actor.data()));
  Put(human.data(),0x150U,human_research.data());
  Put(actor.data(),0x150U,actor_research.data());
  Put(human.data(),0x15cU,std::int32_t{1});
  Put(actor.data(),0x15cU,std::int32_t{1});
  new (idler.data()+0x598U) std::string{};
  const auto identity = reinterpret_cast<std::uintptr_t>(world.data());
  const std::string token(64U,'a');
  ResearchSession session;
  const auto request = [&](std::string_view operation, std::uint32_t country=0x01000001U) {
    return session.Control(game,sdk,operation,country,identity,7U,7U,100U,token);
  };
  const auto denied = [&](const char* message) {
    const auto result=request("actor_status");
    Require(result.outcome=="rejected" && result.payload=="{}",message);
  };
  denied("unbound/absent guard granted actor observation");
  Require(InstallMultiplayerGuard(game),"synthetic hook installation failed");
  Put(memory,4096U,world.data());
  Put(memory,guard->idler_slot,idler.data());
  Put(idler.data(),0U,game.Address(guard->idler_vtable));
  Put(idler.data(),0x200U,std::uint8_t{1U});
  Put(world.data(),0x20U,std::uint32_t{100U});
  RefreshMultiplayerGuard(game);
  denied("actor_status bound an unbound session");
  const auto bound=request("bind",0U);
  if (bound.outcome!="confirmed" || bound.payload.find("tech_controller")==std::string::npos)
    std::cerr << "bind fixture: " << bound.outcome << ' ' << bound.detail << ' ' << bound.payload << '\n';
  Require(bound.outcome=="confirmed" && bound.payload.find("tech_controller")!=std::string::npos,
          "controller binding/global state semantics changed");
  const auto initial=request("status",0U);
  {
    ResearchSession read_session;
    auto read_sdk=sdk;
    read_sdk.binary_sha256=object_profiles::kBinary;
    read_sdk.metadata_fingerprint=object_profiles::kSdk;
    const auto bind_read=[&] {
      return read_session.BindReadOnly(game,read_sdk,actor_id,0U,identity,7U,7U,token,read_sdk.metadata_fingerprint);
    };
    NativeObjectQuery query{};
    query.operation="invalid";
    const auto read=[&] {
      return read_session.InspectObject(game,read_sdk,query,actor_id,identity,7U,100U,
                                       token,read_sdk.metadata_fingerprint,0U,true);
    };
    Require(bind_read().outcome=="confirmed","read-only epoch fixture bind failed");
    Require(read().detail=="native_object_query_not_qualified","fresh read grant did not reach query validation");
    ++actor_fixture_generation;
    Require(read().detail=="native_read_grant_mismatch",
            "same-pointer load retained old read grant before any Control call");
    Require(bind_read().outcome=="confirmed" && read().detail=="native_object_query_not_qualified",
            "explicit read rebind failed after generation change");
    --actor_fixture_generation;
  }
  for (int repeat=0;repeat<3;++repeat) {
    const auto result=request("actor_status");
    Require(result.outcome=="confirmed" &&
        result.payload.find("\"schema\":\"ogas.phase2.actor_state.v1\"")!=std::string::npos &&
        result.payload.find("\"country_id\":16777217")!=std::string::npos &&
        result.payload.find("\"controller_country_id\":0")!=std::string::npos &&
        result.payload.find("tech_target")!=std::string::npos &&
        result.payload.find("tech_controller")==std::string::npos &&
        result.payload.find("\"post_invocations\":0")!=std::string::npos &&
        result.payload.find("\"submitted\":false")!=std::string::npos,
        "actor snapshot substituted controller state or changed Post accounting");
  }
  Require(request("status",0U).payload==initial.payload,"actor observation mutated session");
  {
    const bool version454=active.build_id=="d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46";
    const auto global=version454?0x460fe88U:0x572cc08U;
    const auto vptr=version454?0x40be410U:0x51db3b0U;
    const auto invalid=version454?0x91b800U:0x1a42810U;
    const std::array<unsigned char,3> signature{0x31,0xc0,0xc3};
    alignas(void*) std::array<unsigned char,8> singleton{}, imposter{};
    alignas(void*) std::array<unsigned char,0x50> mixed{};
    Put(memory,global,singleton.data());
    Put(singleton.data(),0U,game.Address(vptr));
    Put(imposter.data(),0U,game.Address(vptr));
    Put(memory,vptr+0x10U,game.Address(invalid));
    std::memcpy(memory+invalid,signature.data(),signature.size());
    Put(mixed.data(),0x18U,static_cast<const void*>(singleton.data()));
    Put(mixed.data(),0x20U,std::uint32_t{237});
    std::memcpy(mixed.data()+0x28U,actor_research.data(),actor_research.size());
    Put(actor.data(),0x150U,mixed.data());
    Put(actor.data(),0x15cU,std::int32_t{2});
    const auto mixed_state=request("actor_status");
    Require(mixed_state.outcome=="confirmed" && mixed_state.payload.find(
        "\"research_state\":[{\"area\":0,\"special_project_id\":237},{\"area\":0,\"technology\":\"tech_target\"}]")!=std::string::npos,
        "mixed project/technology queue was rejected or projected as empty");
    Put(actor.data(),0x15cU,std::int32_t{1});
    Require(request("actor_status").payload.find(
        "\"research_state\":[{\"area\":0,\"special_project_id\":237}]")!=std::string::npos,
        "project-only queue was projected as empty");
    for (const auto operation : {"actor_claim", "actor_release"})
      Require(request(operation).detail=="actor_control_hooks_unavailable",
              "valid project blocked before the independent actor-control gate");
    Put(mixed.data(),0x18U,static_cast<const void*>(nullptr));
    denied("raw nullptr was treated as a project sentinel");
    Put(mixed.data(),0x18U,static_cast<const void*>(imposter.data()));
    denied("same-vptr non-singleton was treated as a project sentinel");
    Put(mixed.data(),0x20U,UINT32_MAX);
    denied("unknown ordinary technology was treated as an empty queue");
    Put(mixed.data(),0x20U,std::uint32_t{237});
    Put(mixed.data(),0x18U,static_cast<const void*>(&actor_tech));
    denied("technology with a non-sentinel project ID was accepted");
    Put(mixed.data(),0x18U,static_cast<const void*>(singleton.data()));
    Put(mixed.data(),0x20U,UINT32_MAX);
    denied("null technology without a project ID was treated as empty");
    Put(mixed.data(),0x20U,std::uint32_t{163});
    Put(singleton.data(),0U,std::uintptr_t{0});
    denied("wrong singleton vptr was accepted");
    Put(singleton.data(),0U,game.Address(vptr));
    Put(memory,vptr+0x10U,std::uintptr_t{0});
    denied("wrong singleton IsValid target was accepted");
    Put(memory,vptr+0x10U,game.Address(invalid));
    memory[invalid]=0x90;
    denied("changed singleton IsValid signature was accepted");
    memory[invalid]=signature[0];
    Require(request("actor_status").payload.find("\"special_project_id\":163")!=std::string::npos,
        "confirmed project ID was lost after signature restoration");
    Put(actor.data(),0x150U,actor_research.data());
    Put(actor.data(),0x15cU,std::int32_t{1});
    Put(memory,global,static_cast<const void*>(nullptr));
  }
  Require(request("status").outcome=="rejected" && request("pause").outcome=="rejected",
          "actor_status changed global status/pause controller authority");
  Require(session.Control(game,sdk,"actor_status",actor_id,identity,7U,7U,100U,std::string(64U,'c')).outcome=="rejected",
          "wrong token authorized actor state");
  sdk.build_id="wrong-build";
  denied("SDK build mismatch accepted");
  sdk.build_id=active.build_id;
  sdk.metadata_fingerprint="short";
  denied("missing SDK qualification accepted");
  sdk.metadata_fingerprint=fingerprint;
  Require(session.Control(game,sdk,"actor_status",actor_id,identity,8U,8U,100U,token).outcome=="rejected",
          "different current instance inherited an old grant");
  for (const auto operation : {"actor_status","bind","status"})
    Require(session.Control(game,sdk,operation,actor_id,identity,8U,7U,100U,token).outcome=="rejected",
            "stale instance accepted");
  Require(session.Control(game,sdk,"actor_status",actor_id,identity,7U,7U,99U,token).outcome=="rejected",
          "stale date accepted");
  Require(session.Control(game,sdk,"actor_status",actor_id,identity+8U,7U,7U,100U,token).outcome=="rejected",
          "wrong world accepted");
  Require(request("actor_status",1U).outcome=="rejected" && request("actor_status",UINT32_MAX).outcome=="rejected",
          "stale generation or null actor accepted");
  Put(actor.data(),0x110U,static_cast<const void*>(human.data()));
  denied("foreign technology owner accepted");
  for (const auto operation : {"actor_claim", "actor_release"})
    Require(request(operation).detail=="research_actor_state_unresolved",
            "actor control mutation reached before snapshot validation");
  Put(actor.data(),0x110U,static_cast<const void*>(actor.data()));
  Put(actor.data(),0x15cU,std::int32_t{65});
  denied("unbounded technology list accepted");
  Put(actor.data(),0x15cU,std::int32_t{0});
  Require(request("actor_status").payload.find("\"research_state\":[]")!=std::string::npos,
          "empty target research incorrectly fell back to controller");
  Put(actor.data(),0x15cU,std::int32_t{1});
  Put(actor.data(),0x150U,static_cast<const void*>(nullptr));
  denied("missing technology array accepted");
  Put(actor.data(),0x150U,actor_research.data());
  Put(idler.data(),0x200U,std::uint8_t{2U});
  denied("unknown pause state accepted");
  Put(idler.data(),0x200U,std::uint8_t{0U});
  Require(request("actor_status").payload.find("\"paused\":false")!=std::string::npos,
          "known unpaused read incorrectly requires a write fixture");
  Put(idler.data(),0x200U,std::uint8_t{1U});
  during_read=[&]{Put(world.data(),0x20U,std::uint32_t{101U});};
  denied("date changed during read accepted");
  Put(world.data(),0x20U,std::uint32_t{100U});
  for (const auto operation : {"actor_claim", "actor_release"}) {
    during_read=[&]{Put(world.data(),0x20U,std::uint32_t{101U});};
    Require(request(operation).detail=="research_actor_state_changed",
            "actor control mutation reached before snapshot revalidation");
    Put(world.data(),0x20U,std::uint32_t{100U});
  }
  during_read=[&]{Put(actor.data(),countries->id_offset,std::uint32_t{0x02000001U});};
  denied("actor generation changed during read accepted");
  Put(actor.data(),countries->id_offset,actor_id);
  controller=actor.data();
  denied("changed local controller retained authority");
  controller=human.data();
  Put(memory,4096U,static_cast<const void*>(nullptr));
  denied("world teardown retained authority");
  Require(MultiplayerGuardStatus().find("\"write_allowed\":false")!=std::string::npos,
          "world teardown did not revoke cached confirmation");
  Put(memory,4096U,world.data());
  denied("actor_status established a new SP confirmation without engine Refresh");
  RefreshMultiplayerGuard(game);
  during_read=[&]{Put(idler.data(),0x180U,std::uint8_t{1U});};
  denied("multiplayer entry during read returned authorized state");
  Put(idler.data(),0x180U,std::uint8_t{0U});
  RefreshMultiplayerGuard(game);
  denied("multiplayer exit cleared actor read lock");
  Require(MultiplayerLocked(),"synthetic multiplayer lock was not sticky");
  std::string error;
  Require(!session.AuthorizeSubmission(game,"select_technology",actor_id,identity,7U,100U,token,error),
          "locked actor state authorized submission");
  reinterpret_cast<std::string*>(idler.data()+0x598U)->~basic_string();
  Require(::munmap(memory,size)==0,"actor fixture unmap failed");
}

inline bool Check() {
  const auto child=::fork();
  if (child<0) return false;
  if (!child) {
    try { Run(); ::_exit(0); }
    catch (const std::exception& error) { std::cerr<<"actor_status: "<<error.what()<<'\n'; ::_exit(1); }
  }
  int status=0;
  const bool passed=::waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==0;
  if (passed) std::cout << "actor_status fixture passed: " << ActiveRecoveredSdk().build_id
      << " target/controller, grant lifecycle, pause, read-time revocation, sticky denial\n";
  return passed;
}
}  // namespace actor_status_fixture
#endif
