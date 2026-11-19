#include "iag_native_runtime/actor_control.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/multiplayer_guard.h"
#include "iag_native_runtime/sdk_probe.h"

#include <array>
#include <atomic>
#include <cstring>
#include <fstream>
#include <map>
#include <mutex>
#include <sstream>
#if !defined(_WIN32)
#include <sys/mman.h>
#include <sys/uio.h>
#include <unistd.h>
#endif

namespace iag::native_runtime {
#if !defined(_WIN32)
namespace {
struct Anchor { std::uintptr_t rva; std::array<unsigned char,18> bytes; std::size_t size; };
struct Profile {
  std::string_view build;
  std::uintptr_t ai_vtable;
  std::array<Anchor,4> hooks;
};
constexpr std::array<unsigned char,18> flush{0x41,0x57,0x41,0x56,0x53,0x49,0x89,0xff,0x44,0x8b,0xb7,0x2c,0x05,0,0};
constexpr std::array<unsigned char,18> construct{0x55,0x41,0x57,0x41,0x56,0x41,0x55,0x41,0x54,0x53,0x48,0x83,0xec,0x38};
constexpr std::array<unsigned char,18> load{0x55,0x41,0x57,0x41,0x56,0x41,0x54,0x53,0x49,0x89,0xf7,0x48,0x89,0xfb};
constexpr Profile profiles[]{
  {"121ecb516cbc5f1d39917fbcc36620534384e2c2",0x5265348,{{
    {0x26ebcb0,{0x55,0x41,0x57,0x41,0x56,0x41,0x54,0x53,0x48,0x89,0xfb,0x48,0x8b,0x0d,0xc6,0x68,0x04,0x03},18},
    {0x26fdd90,flush,15},{0x1b03640,construct,14},{0x1b42470,load,14}}}},
  {"d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46",0x4148338,{{
    {0x15ce800,{0x55,0x41,0x57,0x41,0x56,0x41,0x54,0x53,0x48,0x89,0xfb,0x48,0x8b,0x0d,0xf6,0x6f,0x04,0x03},18},
    {0x15e0530,flush,15},{0x9dc640,construct,14},{0xa1bac0,load,14}}}}
};
struct Registration {
  std::uint64_t world, instance, generation;
  const void* actor;
  void* ai;
  std::uint64_t updates = 0, flushes = 0;
};
struct Activity { std::uint64_t updates=0, flushes=0; };
struct State {
  const GameApi* game = nullptr;
  const Profile* profile = nullptr;
  ObjectDatabaseProfile countries{};
  std::array<void*,4> original{};
  std::array<std::array<unsigned char,18>,4> patches{};
  std::atomic<bool> installed{false};
  std::atomic<std::uint64_t> generation{0};
  std::mutex mutex;
  std::map<std::uint32_t,Registration> actors;
  std::map<std::uint32_t,Activity> activity;
  std::string start_ticks;
};
State& Get() { static State state; return state; }
template<class T> bool Read(const void* pointer, std::size_t offset, T& value) {
  iovec local{&value,sizeof(value)}, remote{reinterpret_cast<void*>(reinterpret_cast<std::uintptr_t>(pointer)+offset),sizeof(value)};
  return ::process_vm_readv(::getpid(),&local,1,&remote,1,0)==sizeof(value);
}
std::string StartTicks() {
  std::ifstream input("/proc/self/stat");
  std::string line,value;
  std::getline(input,line);
  const auto end=line.rfind(')');
  if(end==std::string::npos) return {};
  std::istringstream fields(line.substr(end+2));
  for(int i=0;i<=19;++i) if(!(fields>>value)) return {};
  return value;
}
bool Healthy() {
  const auto& s=Get();
  if(!s.installed.load(std::memory_order_acquire)) return false;
  for(std::size_t i=0;i<4;++i) {
    const auto& a=s.profile->hooks[i];
    if(std::memcmp(reinterpret_cast<const void*>(s.game->Address(a.rva)),s.patches[i].data(),a.size)) return false;
  }
  return true;
}
bool Identity(const GameApi& game, const Registration& r, std::uint32_t country) {
  const auto& s=Get();
  if(r.generation!=s.generation.load() || r.world!=reinterpret_cast<std::uintptr_t>(game.CurrentGameState())) return false;
  const auto* actor=game.ResolvePdxObject(s.countries,country);
  void* ai=nullptr; std::uint32_t reference=UINT32_MAX; std::uintptr_t vptr=0;
  return actor==r.actor && actor && game.CountryId(actor)==country &&
      Read(actor,0x1ad8U,ai) && ai==r.ai && Read(ai,0U,vptr) &&
      vptr==game.Address(s.profile->ai_vtable) && Read(ai,0x3a0U,reference) && reference==country;
}
bool Suppressed(void* ai, bool flushing) {
  auto& s=Get();
  // Do not mutate AI flags. Revocation restores native behavior by falling
  // through, including its still-owned pending command queue.
  if(!s.installed.load(std::memory_order_acquire)) return false;
  std::uint32_t country=UINT32_MAX;
  if(!Read(ai,0x3a0U,country)) return false;
  std::lock_guard lock(s.mutex);
  const auto found=s.actors.find(country);
  if(found==s.actors.end() || found->second.ai!=ai || !Identity(*s.game,found->second,country) ||
      !MultiplayerAdmissionOpen() || !Healthy()) {
    auto& activity=s.activity[country];
    if(flushing) ++activity.flushes; else ++activity.updates;
    return false;
  }
  if(flushing) ++found->second.flushes; else ++found->second.updates;
  return true;
}
bool Update(void* ai) {
  // CAICore::Update calls all four periodic virtual methods. Returning true
  // matches CCountryAI::Update's native stopped-AI branch.
  if(Suppressed(ai,false)) return true;
  return reinterpret_cast<bool(*)(void*)>(Get().original[0])(ai);
}
void Flush(void* ai) {
  if(!Suppressed(ai,true)) reinterpret_cast<void(*)(void*)>(Get().original[1])(ai);
}
void Invalidate() {
  auto& s=Get();
  std::lock_guard lock(s.mutex);
  ++s.generation;
  s.actors.clear();
  s.activity.clear();
}
void Construct(void* world) {
  Invalidate();
  reinterpret_cast<void(*)(void*)>(Get().original[2])(world);
}
void Load(void* world, void* reader) {
  Invalidate();
  reinterpret_cast<void(*)(void*,void*)>(Get().original[3])(world,reader);
}
void Jump(unsigned char* code, const void* target) {
  code[0]=0xff; code[1]=0x25; std::memset(code+2,0,4); std::memcpy(code+6,&target,8);
}
bool Ready(const GameApi& game, std::string& error) {
  if(&game!=Get().game || !Healthy()) error="actor_control_hooks_unavailable";
  else if(!MultiplayerWriteAllowed(game)) error=MultiplayerGuardReason();
  else return true;
  return false;
}
bool Check(const GameApi& game, std::uint32_t country, std::uint64_t world,
           std::uint64_t instance, std::string& error) {
  auto& s=Get();
  const auto found=s.actors.find(country);
  if(found==s.actors.end()) error="actor_control_not_claimed";
  else if(found->second.world!=world || found->second.instance!=instance || !Identity(game,found->second,country))
    error="actor_control_identity_changed";
  else return true;
  return false;
}
}

bool InstallActorControl(const GameApi& game) noexcept {
  auto& s=Get();
  if(s.game || game.CurrentGameState() || std::string_view{game.profile().platform_id}!="linux-x86_64") return false;
  s.game=&game;
  for(const auto& profile:profiles) if(profile.build==game.profile().build_id) s.profile=&profile;
  if(!s.profile) return false;
  for(const auto& db:ActiveRecoveredSdk().object_databases) if(db.class_name=="CCountry")
    s.countries={db.database_rva,db.null_rva,db.id_offset};
  s.start_ticks=StartTicks();
  if(s.start_ticks.empty()) return false;
  for(const auto& a:s.profile->hooks)
    if(!game.IsTextPointer(reinterpret_cast<const void*>(game.Address(a.rva))) ||
       std::memcmp(reinterpret_cast<const void*>(game.Address(a.rva)),a.bytes.data(),a.size)) return false;
  const long page=::sysconf(_SC_PAGESIZE);
  if(page<=0) return false;
  const std::array<void*,4> targets{reinterpret_cast<void*>(&Update),reinterpret_cast<void*>(&Flush),
      reinterpret_cast<void*>(&Construct),reinterpret_cast<void*>(&Load)};
  for(std::size_t i=0;i<4;++i) {
    const auto& a=s.profile->hooks[i];
    auto* entry=reinterpret_cast<unsigned char*>(game.Address(a.rva));
    auto* code=static_cast<unsigned char*>(::mmap(nullptr,64,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0));
    if(code==MAP_FAILED) return false;
    std::size_t length=a.size;
    if(i==0) {
      // Exact RIP-relative mov rcx,[country_database], relocated without a
      // near-allocation assumption or changing any live register.
      std::memcpy(code,entry,11);
      std::int32_t displacement=0; std::memcpy(&displacement,entry+14,4);
      const auto address=game.Address(a.rva)+18+displacement;
      code[11]=0x48; code[12]=0xb9; std::memcpy(code+13,&address,8);
      code[21]=0x48; code[22]=0x8b; code[23]=0x09; length=24;
    } else std::memcpy(code,entry,a.size);
    Jump(code+length,entry+a.size);
    if(::mprotect(code,64,PROT_READ|PROT_EXEC)) return false;
    s.original[i]=code;
    s.patches[i].fill(0x90); Jump(s.patches[i].data(),targets[i]);
    const auto first=reinterpret_cast<std::uintptr_t>(entry)&~(static_cast<std::uintptr_t>(page)-1);
    const auto last=(reinterpret_cast<std::uintptr_t>(entry)+a.size+page-1)&~(static_cast<std::uintptr_t>(page)-1);
    if(::mprotect(reinterpret_cast<void*>(first),last-first,PROT_READ|PROT_WRITE|PROT_EXEC)) return false;
    std::memcpy(entry,s.patches[i].data(),a.size);
    __builtin___clear_cache(reinterpret_cast<char*>(entry),reinterpret_cast<char*>(entry)+a.size);
    if(::mprotect(reinterpret_cast<void*>(first),last-first,PROT_READ|PROT_EXEC)) return false;
  }
  s.installed.store(true,std::memory_order_release);
  return true;
}
std::uint64_t ActorControlWorldGeneration() noexcept { return Get().generation.load(); }
bool ClaimActorControl(const GameApi& game, const void* actor, std::uint32_t country,
                       std::uint64_t world, std::uint64_t instance, std::string& error) {
  if(!Ready(game,error)) return false;
  auto& s=Get();
  std::lock_guard lock(s.mutex);
  void* ai=nullptr; std::int32_t queued=-1, updating=-1;
  Registration candidate{world,instance,s.generation.load(),actor,nullptr};
  if(!actor || !instance || !Read(actor,0x1ad8U,ai)) { error="actor_control_ai_unresolved"; return false; }
  candidate.ai=ai;
  if(!Identity(game,candidate,country)) { error="actor_control_identity_changed"; return false; }
  if(!Read(ai,0x52cU,queued) || !Read(game.CurrentGameState(),0x9cU,updating) || queued!=0 || updating!=0) {
    error="actor_control_requires_empty_native_queue_and_idle_dispatch"; return false;
  }
  const auto found=s.actors.find(country);
  if(found!=s.actors.end()) return Check(game,country,world,instance,error);
  s.actors.emplace(country,candidate);
  return true;
}
bool ReleaseActorControl(const GameApi& game, std::uint32_t country,
                         std::uint64_t world, std::uint64_t instance, std::string& error) {
  if(!Ready(game,error)) return false;
  auto& s=Get(); std::lock_guard lock(s.mutex);
  if(!Check(game,country,world,instance,error)) return false;
  s.actors.erase(country);
  return true;
}
bool ActorControlAllowsSubmission(const GameApi& game, std::uint32_t country,
                                  std::uint64_t world, std::uint64_t instance, std::string& error) {
  if(!Ready(game,error)) return false;
  auto& s=Get(); std::lock_guard lock(s.mutex);
  if(!Check(game,country,world,instance,error)) return false;
  std::int32_t queued=-1;
  if(!Read(s.actors.at(country).ai,0x52cU,queued) || queued!=0) {
    error="actor_control_native_queue_not_empty"; return false;
  }
  return true;
}
std::string ActorControlStatus(const GameApi& game, std::uint32_t country,
                               std::uint64_t world, std::uint64_t instance) {
  auto& s=Get(); std::string error;
  const bool ready=Ready(game,error);
  std::lock_guard lock(s.mutex);
  const bool registered=Check(game,country,world,instance,error);
  const bool active=ready && registered;
  std::int32_t queued=-1; std::uint64_t updates=0,flushes=0;
  if(registered) {
    const auto& r=s.actors.at(country);
    if(!Read(r.ai,0x52cU,queued)) queued=-1;
    updates=r.updates; flushes=r.flushes;
  }
  std::ostringstream out;
  out<<"{\"schema\":\"ogas.native_ai_control.v1\",\"method\":\"country_ai_dispatch_guard\",\"registered\":"<<(registered?"true":"false")
     <<",\"active\":"<<(active?"true":"false")<<",\"reason\":\""<<(active?"actor_control_active":error)
     <<"\",\"process_id\":"<<::getpid()<<",\"process_start_ticks\":\""<<s.start_ticks
     <<"\",\"world_identity\":"<<world<<",\"instance_id\":"<<instance<<",\"world_generation\":"<<s.generation.load()
     <<",\"country_id\":"<<country<<",\"pending_native_commands\":";
  if(queued<0) out<<"null"; else out<<queued;
  const auto activity=s.activity.find(country);
  out<<",\"suppressed_updates\":"<<updates<<",\"deferred_flushes\":"<<flushes
     <<",\"native_updates_passed\":"<<(activity==s.activity.end()?0:activity->second.updates)
     <<",\"native_flushes_passed\":"<<(activity==s.activity.end()?0:activity->second.flushes)
     <<",\"submitted\":false}";
  return out.str();
}
#else
bool InstallActorControl(const GameApi&) noexcept { return false; }
std::uint64_t ActorControlWorldGeneration() noexcept { return 0; }
bool ClaimActorControl(const GameApi&,const void*,std::uint32_t,std::uint64_t,std::uint64_t,std::string& error) { error="actor_control_linux_only"; return false; }
bool ReleaseActorControl(const GameApi&,std::uint32_t,std::uint64_t,std::uint64_t,std::string& error) { error="actor_control_linux_only"; return false; }
bool ActorControlAllowsSubmission(const GameApi&,std::uint32_t,std::uint64_t,std::uint64_t,std::string& error) { error="actor_control_linux_only"; return false; }
std::string ActorControlStatus(const GameApi&,std::uint32_t,std::uint64_t,std::uint64_t) { return "{\"active\":false,\"reason\":\"actor_control_linux_only\"}"; }
#endif
}  // namespace iag::native_runtime
