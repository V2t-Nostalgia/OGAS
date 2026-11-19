#include "iag_native_runtime/multiplayer_guard.h"
#include "iag_native_runtime/multiplayer_profile.h"
#include "iag_native_runtime/game_api.h"

#include <array>
#include <cstring>
#include <fstream>
#include <sstream>
#if !defined(_WIN32)
#include <sys/mman.h>
#include <sys/uio.h>
#include <sys/syscall.h>
#include <thread>
#include <unistd.h>
#endif

namespace iag::native_runtime {
void MultiplayerAdmissionGate::Installed() noexcept {
  std::lock_guard lock(mutex_);
  if (!locked()) { reason_.store("single_player_confirmation_required"); installed_.store(true); }
}
void MultiplayerAdmissionGate::Latch(const char* reason) noexcept {
  // Stop new units immediately; a waiting hook must not be starved by Step.
  closing_.store(true,std::memory_order_release);
  std::lock_guard lock(mutex_);
  if (!locked()) { reason_.store(reason); locked_.store(true, std::memory_order_release); }
  // A reentrant transition must not carry an outer engine-call lock into the
  // game's networking original. Closing already prevents every new admission.
  // Preserve the separate, existing final Post handoff when it is active.
  if (!submitting_ && execution_lock_ && execution_owner_==std::this_thread::get_id() &&
      execution_lock_->owns_lock()) execution_lock_->unlock();
}
#if !defined(_WIN32)
namespace {
struct State {
  MultiplayerAdmissionGate gate;
  const GameApi* game = nullptr;
  const MultiplayerBuildProfile* profile = nullptr;
  std::array<void*,8> original{};
  std::array<std::array<unsigned char,17>,8> patches{};
  std::atomic<bool> confirmed{false};
  std::thread::id owner;
};
State& Get() { static State state; return state; }
std::string ProcessStartTicks() {
  std::ifstream input("/proc/self/stat");
  std::string line, value;
  std::getline(input,line);
  const auto end=line.rfind(')');
  if (end==std::string::npos) return {};
  std::istringstream fields(line.substr(end+2));
  for (int i=0;i<=19;++i) if (!(fields>>value)) return {};
  return value;
}
template<class T> bool Read(std::uintptr_t address, T& result) {
  iovec local{&result,sizeof(result)}, remote{reinterpret_cast<void*>(address),sizeof(result)};
  return ::process_vm_readv(::getpid(),&local,1,&remote,1,0) == sizeof(result);
}
void Latch(const char* reason) { Get().confirmed.store(false); Get().gate.Latch(reason); }
void Host(void* self) { Latch("multiplayer_host_attempt"); reinterpret_cast<void(*)(void*)>(Get().original[0])(self); }
void Join(void* self, const void* address, const char* password, int type, unsigned flags) {
  Latch("multiplayer_join_attempt");
  reinterpret_cast<void(*)(void*,const void*,const char*,int,unsigned)>(Get().original[1])(self,address,password,type,flags);
}
void Connect(void* self) { Latch("multiplayer_connect_attempt"); reinterpret_cast<void(*)(void*)>(Get().original[2])(self); }
void Reopen(void* self) { Latch("multiplayer_hotjoin_reopen"); reinterpret_cast<void(*)(void*)>(Get().original[3])(self); }
void Player(void* self, const void* name) { Latch("multiplayer_hotjoin_player"); reinterpret_cast<void(*)(void*,const void*)>(Get().original[4])(self,name); }
void Matchmaking(void* self, const void* address, const void* password) {
  // Both exact builds call this setter with an empty SNetAddress on startup.
  // This is the audited IsValid predicate, read safely before the original copy.
  const auto p=reinterpret_cast<std::uintptr_t>(address);
  std::uint32_t kind=0; std::uint64_t a=0,b=0,c=0;
  if (!Read(p,kind) || !Read(p+4,a) || !Read(p+0xc,b) || !Read(p+0x18,c))
    Latch("multiplayer_matchmaking_address_unreadable");
  else if (kind==5 || (a|b|c)) Latch("multiplayer_matchmaking_connect");
  reinterpret_cast<void(*)(void*,const void*,const void*)>(Get().original[7])(self,address,password);
}
void Lobby(int value) {
  if (value == 1 || value == 2) Latch("multiplayer_lobby_transition");
  else if (value != 0) Latch("multiplayer_lobby_state_unknown");
  // Exact replacement of the seven-byte RIP-relative setter, including its ABI.
  std::memcpy(reinterpret_cast<void*>(Get().game->Address(Get().profile->lobby_state)),&value,sizeof(value));
}
void Multiplayer(void* self, bool value) {
  if (value) Latch("multiplayer_idler_transition");
  std::memcpy(static_cast<unsigned char*>(self)+0x180,&value,sizeof(value));
}
void Jump(unsigned char* target, const void* destination) {
  target[0]=0xff; target[1]=0x25; std::memset(target+2,0,4);
  std::memcpy(target+6,&destination,sizeof(destination));
}
bool Healthy() {
  auto& s=Get();
  if (!s.profile || !s.game) return false;
  for (std::size_t i=0;i<s.patches.size();++i) {
    std::array<unsigned char,17> actual{};
    // Read only the verified entry region; the 14/16-byte hooks have shorter windows.
    iovec local{actual.data(),s.profile->hooks[i].size};
    iovec remote{reinterpret_cast<void*>(s.game->Address(s.profile->hooks[i].rva)),local.iov_len};
    if (::process_vm_readv(::getpid(),&local,1,&remote,1,0)!=static_cast<ssize_t>(local.iov_len) ||
        std::memcmp(actual.data(),s.patches[i].data(),local.iov_len)) return false;
  }
  return true;
}
bool ObserveSinglePlayer(const GameApi& game) {
  auto& s=Get();
  int lobby=-1; std::uintptr_t idler=0, world=0, vptr=0; unsigned char multiplayer=255;
  if (!Read(game.Address(s.profile->lobby_state),lobby) ||
      !Read(game.Address(s.profile->idler_slot),idler) ||
      !game.profile().core.current_game_state ||
      !Read(game.Address(game.profile().core.current_game_state),world)) {
    Latch("multiplayer_guard_state_unreadable"); return false;
  }
  if (lobby==1 || lobby==2) { Latch("multiplayer_lobby_observed"); return false; }
  if (lobby!=0) { Latch("multiplayer_guard_unknown_lobby"); return false; }
  if (!idler || !world) return false;
  if (!Read(idler,vptr) || vptr!=game.Address(s.profile->idler_vtable) || !Read(idler+0x180,multiplayer)) {
    Latch("multiplayer_guard_idler_identity_invalid"); return false;
  }
  if (multiplayer) { Latch(multiplayer==1 ? "multiplayer_idler_observed" : "multiplayer_guard_invalid_flag"); return false; }
  return true;
}
bool Validate(const GameApi& game) {
  auto& s=Get();
  if (&game!=s.game || !s.gate.installed() || s.gate.locked()) return false;
  if (s.owner!=std::this_thread::get_id()) return false;
  if (!Healthy()) { Latch("multiplayer_guard_hook_integrity_lost"); return false; }
  return ObserveSinglePlayer(game);
}
}

bool InstallMultiplayerGuard(const GameApi& game) noexcept {
  auto& s=Get();
  if (s.game) return false;
  s.game=&game; s.profile=MultiplayerProfile(game.profile().build_id);
  if (!s.profile || std::string_view{game.profile().platform_id}!="linux-x86_64") { Latch("multiplayer_guard_exact_profile_required"); return false; }
  std::uintptr_t idler=0, current_idler=0; int lobby=-1;
  if (!Read(game.Address(s.profile->idler_slot),idler) ||
      !Read(game.Address(s.profile->current_idler_slot),current_idler) ||
      !Read(game.Address(s.profile->lobby_state),lobby) || idler || current_idler || lobby) {
    Latch("multiplayer_guard_late_attachment_or_state_unknown"); return false;
  }
  const std::array<void*,8> targets={reinterpret_cast<void*>(&Host),reinterpret_cast<void*>(&Join),
    reinterpret_cast<void*>(&Connect),reinterpret_cast<void*>(&Reopen),reinterpret_cast<void*>(&Player),
    reinterpret_cast<void*>(&Lobby),reinterpret_cast<void*>(&Multiplayer),reinterpret_cast<void*>(&Matchmaking)};
  // Validate every anchor before modifying any instruction. Copied prologues
  // have no PC-relative or branch instructions.
  for (const auto& anchor:s.profile->hooks) {
    if (!game.IsTextPointer(reinterpret_cast<void*>(game.Address(anchor.rva))) ||
        std::memcmp(reinterpret_cast<void*>(game.Address(anchor.rva)),anchor.bytes.data(),anchor.size)) {
      Latch("multiplayer_guard_signature_mismatch"); return false;
    }
  }
  const long page_size=::sysconf(_SC_PAGESIZE);
  if (page_size<=0) { Latch("multiplayer_guard_page_size_failed"); return false; }
  for (std::size_t i=0;i<targets.size();++i) {
    const auto& anchor=s.profile->hooks[i];
    auto* entry=reinterpret_cast<unsigned char*>(game.Address(anchor.rva));
    if (i<5 || i==7) {
      auto* code=static_cast<unsigned char*>(::mmap(nullptr,64,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0));
      if (code==MAP_FAILED) { Latch("multiplayer_guard_trampoline_failed"); return false; }
      std::memcpy(code,entry,anchor.size); Jump(code+anchor.size,entry+anchor.size);
      if (::mprotect(code,64,PROT_READ|PROT_EXEC)) { Latch("multiplayer_guard_trampoline_protection_failed"); return false; }
      s.original[i]=code;
    }
    s.patches[i].fill(0x90); Jump(s.patches[i].data(),targets[i]);
    const auto first=reinterpret_cast<std::uintptr_t>(entry)&~(static_cast<std::uintptr_t>(page_size)-1);
    const auto last=(reinterpret_cast<std::uintptr_t>(entry)+anchor.size+page_size-1)&~(static_cast<std::uintptr_t>(page_size)-1);
    if (::mprotect(reinterpret_cast<void*>(first),last-first,PROT_READ|PROT_WRITE|PROT_EXEC)) {
      Latch("multiplayer_guard_patch_protection_failed"); return false;
    }
    std::memcpy(entry,s.patches[i].data(),anchor.size);
    __builtin___clear_cache(reinterpret_cast<char*>(entry),reinterpret_cast<char*>(entry)+anchor.size);
    if (::mprotect(reinterpret_cast<void*>(first),last-first,PROT_READ|PROT_EXEC)) {
      Latch("multiplayer_guard_restore_protection_failed"); return false;
    }
  }
  s.gate.Installed();
  return true;
}
void RefreshMultiplayerGuard(const GameApi& game) noexcept {
  auto& s=Get();
  if (s.owner==std::thread::id{}) s.owner=std::this_thread::get_id();
  s.confirmed.store(Validate(game),std::memory_order_release);
}
bool MultiplayerWriteAllowed(const GameApi& game) noexcept { return Validate(game); }
bool MultiplayerAdmissionOpen() noexcept { return Get().gate.installed() && !Get().gate.closing() && !Get().gate.locked() && Get().confirmed.load(std::memory_order_acquire); }
bool MultiplayerLocked() noexcept { return Get().gate.closing() || Get().gate.locked(); }
const char* MultiplayerGuardReason() noexcept {
  if (Get().gate.closing() && !Get().gate.locked()) return "multiplayer_guard_revocation_started";
  return MultiplayerAdmissionOpen() ? "single_player_confirmed" : Get().gate.reason();
}
std::string MultiplayerGuardStatus() {
  const auto& s=Get();
  // This socket-thread query can precede the next Idle. Do not advertise a
  // cached SP confirmation after a hook has disappeared. Unlike admission
  // callbacks under RequestLane, this query holds no queue mutex while latching.
  if (s.gate.installed() && !MultiplayerLocked()) {
    if (!Healthy()) Latch("multiplayer_guard_hook_integrity_lost");
    // Leaving InGame may stop Idle altogether. Safe reads may revoke its last
    // confirmation, but only the engine-thread Refresh can establish a grant.
    else if (!ObserveSinglePlayer(*s.game)) Get().confirmed.store(false,std::memory_order_release);
  }
  const bool allowed=MultiplayerAdmissionOpen();
  const bool locked=MultiplayerLocked();
  return std::string{"{\"schema\":\"ogas.multiplayer_guard.v1\",\"installed\":"}+(s.gate.installed()?"true":"false")+
    ",\"sticky_locked\":"+(locked?"true":"false")+",\"write_allowed\":"+(allowed && !locked?"true":"false")+
    ",\"reason\":\""+MultiplayerGuardReason()+"\",\"process_id\":"+std::to_string(::getpid())+
    ",\"process_start_ticks\":\""+ProcessStartTicks()+"\"}";
}
bool GuardedPostCommand(const GameApi& game, void* command) noexcept {
  if (!command) return false;
  return Get().gate.SubmitIfAllowed([&]{return Validate(game);},[&]{
    game.FunctionAt<void(*)(void*,bool)>(game.profile().core.post_command_to_session)(command,false);
  });
}
int GuardedEngineCall(void (*callback)(void*), void* context, unsigned mode) noexcept {
  if (!callback || mode>1) return 0;
  auto& s=Get();
  try {
    return s.gate.ExecuteIfAllowed([&] {
      if (!s.game || ::syscall(SYS_gettid)!=::getpid()) return false;
      if (mode==0) return Validate(*s.game);
      if (!Healthy()) { Latch("multiplayer_guard_hook_integrity_lost"); return false; }
      int lobby=-1; std::uintptr_t idler=0;
      if (!Read(s.game->Address(s.profile->lobby_state),lobby) ||
          !Read(s.game->Address(s.profile->idler_slot),idler)) {
        Latch("multiplayer_guard_state_unreadable"); return false;
      }
      if (lobby!=0) { Latch("multiplayer_guard_non_single_player_lobby"); return false; }
      return !idler || Validate(*s.game);
    },[&] { callback(context); }) ? 1 : 0;
  } catch (...) {
    Latch("multiplayer_guard_engine_call_exception");
    return 2;
  }
}
#else
bool InstallMultiplayerGuard(const GameApi&) noexcept { return false; }
void RefreshMultiplayerGuard(const GameApi&) noexcept {}
bool MultiplayerWriteAllowed(const GameApi&) noexcept { return false; }
bool MultiplayerAdmissionOpen() noexcept { return false; }
bool MultiplayerLocked() noexcept { return true; }
const char* MultiplayerGuardReason() noexcept { return "multiplayer_guard_exact_profile_required"; }
std::string MultiplayerGuardStatus() { return "{\"schema\":\"ogas.multiplayer_guard.v1\",\"installed\":false,\"sticky_locked\":true,\"write_allowed\":false,\"reason\":\"multiplayer_guard_exact_profile_required\"}"; }
bool GuardedPostCommand(const GameApi&, void*) noexcept { return false; }
int GuardedEngineCall(void (*)(void*), void*, unsigned) noexcept { return 0; }
#endif
}

#if !defined(_WIN32)
extern "C" __attribute__((visibility("default"))) bool iag_multiplayer_write_allowed() {
  return iag::native_runtime::MultiplayerAdmissionOpen();
}
extern "C" __attribute__((visibility("default"))) bool iag_multiplayer_is_locked() {
  return !iag::native_runtime::Get().gate.installed() || iag::native_runtime::MultiplayerLocked();
}
extern "C" __attribute__((visibility("default"))) bool iag_multiplayer_post_command(void* command) {
  const auto* game=iag::native_runtime::Get().game;
  return game && iag::native_runtime::GuardedPostCommand(*game,command);
}
extern "C" __attribute__((visibility("default"))) int iag_multiplayer_execute_guarded(
    void (*callback)(void*), void* context, unsigned mode) {
  return iag::native_runtime::GuardedEngineCall(callback,context,mode);
}
extern "C" __attribute__((visibility("default"))) const char* iag_multiplayer_guard_status() {
  static thread_local std::string result;
  result=iag::native_runtime::MultiplayerGuardStatus(); return result.c_str();
}
#endif
