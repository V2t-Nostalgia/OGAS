#include "iag_native_runtime/multiplayer_guard.h"
#include "iag_native_runtime/request_lane.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/multiplayer_profile.h"
#include <atomic>
#include <cassert>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <future>
#include <chrono>
#include <cstring>
#if !defined(_WIN32)
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

using iag::native_runtime::MultiplayerAdmissionGate;
#if !defined(_WIN32)
// Isolated synthetic mappings, not real-game acceptance. Fork keeps each
// process-lifetime gate independent without introducing a production reset API.
void CheckStatusDetectsMissingHook(const char* build, std::size_t hook_index) {
  using namespace iag::native_runtime;
  const auto child=::fork();
  assert(child>=0);
  if (!child) {
    const auto* profile=MultiplayerProfile(build);
    assert(profile);
    const std::size_t size=profile->lobby_state+4096;
    auto* memory=static_cast<unsigned char*>(::mmap(nullptr,size,PROT_READ|PROT_WRITE,
        MAP_PRIVATE|MAP_ANONYMOUS,-1,0));
    assert(memory!=MAP_FAILED);
    for (const auto& hook:profile->hooks)
      std::memcpy(memory+hook.rva,hook.bytes.data(),hook.size);
    BuildProfile fake{};
    fake.platform_id="linux-x86_64";
    fake.build_id=build;
    fake.core.current_game_state=4096;
    GameApi game(reinterpret_cast<std::uintptr_t>(memory),fake);
    assert(InstallMultiplayerGuard(game));
    const auto idler=reinterpret_cast<std::uintptr_t>(memory+8192);
    const auto vtable=game.Address(profile->idler_vtable);
    std::memcpy(memory+profile->idler_slot,&idler,sizeof(idler));
    std::memcpy(memory+8192,&vtable,sizeof(vtable));
    std::memcpy(memory+4096,&idler,sizeof(idler));
    RefreshMultiplayerGuard(game);
    assert(MultiplayerAdmissionOpen());
    std::thread query([] {
      const auto status=MultiplayerGuardStatus();
      assert(status.find("\"write_allowed\":true")!=std::string::npos);
      assert(status.find("\"sticky_locked\":false")!=std::string::npos);
    });
    query.join();
    for (const auto slot:{profile->idler_slot,fake.core.current_game_state}) {
      const std::uintptr_t absent=0;
      std::memcpy(memory+slot,&absent,sizeof(absent));
      std::thread menu([] {
        const auto status=MultiplayerGuardStatus();
        assert(status.find("\"write_allowed\":false")!=std::string::npos);
        assert(status.find("\"sticky_locked\":false")!=std::string::npos);
      });
      menu.join();
      std::memcpy(memory+slot,&idler,sizeof(idler));
      assert(MultiplayerGuardStatus().find("\"write_allowed\":false")!=std::string::npos);
      RefreshMultiplayerGuard(game);
      assert(MultiplayerAdmissionOpen());
    }
    const auto& hook=profile->hooks[hook_index];
    auto* entry=memory+hook.rva;
    const auto page_size=static_cast<std::uintptr_t>(::sysconf(_SC_PAGESIZE));
    auto* page=reinterpret_cast<void*>(reinterpret_cast<std::uintptr_t>(entry)&~(page_size-1));
    assert(::mprotect(page,page_size,PROT_READ|PROT_WRITE|PROT_EXEC)==0);
    const auto saved=entry[0];
    entry[0]^=1;
    // No Refresh/Idle between losing the hook and this socket-thread query.
    std::thread lost([] {
      const auto status=MultiplayerGuardStatus();
      assert(status.find("\"write_allowed\":false")!=std::string::npos);
      assert(status.find("\"sticky_locked\":true")!=std::string::npos);
      assert(status.find("multiplayer_guard_hook_integrity_lost")!=std::string::npos);
    });
    lost.join();
    entry[0]=saved;
    RefreshMultiplayerGuard(game);
    assert(MultiplayerLocked() && !MultiplayerAdmissionOpen());
    assert(GuardedEngineCall([](void*){assert(false);},nullptr,0)==0);
    assert(::munmap(memory,size)==0);
    ::_exit(0);
  }
  int status=0;
  assert(::waitpid(child,&status,0)==child);
  assert(WIFEXITED(status) && WEXITSTATUS(status)==0);
}
#endif
int main() {
  struct Request {
    std::string request_id;
    std::uint64_t generation=0;
    iag::native_runtime::RequestPhase phase=iag::native_runtime::RequestPhase::kPending;
  };
  iag::native_runtime::RequestLane<Request> lane;
  auto original=lane.Enqueue({"original"},"exact",true);
  auto reject=[] {return std::string{"multiplayer_locked"};};
  assert(lane.Enqueue({"original"},"exact",true,{},reject).ticket==original.ticket);
  assert(lane.Enqueue({"original"},"changed",true,{},reject).error=="request_id_payload_conflict");
  assert(lane.Enqueue({"new"},"new",true,{},reject).error=="multiplayer_locked");
  MultiplayerAdmissionGate gate;
  int posts=0;
  assert(!gate.SubmitIfAllowed([]{return true;},[&]{++posts;}));
  gate.Installed();
  assert(!gate.SubmitIfAllowed([]{return false;},[&]{++posts;}));
  assert(gate.SubmitIfAllowed([]{return true;},[&]{++posts;}));
  assert(posts==1);
  gate.Latch("host");
  gate.Installed();
  assert(!gate.SubmitIfAllowed([]{return true;},[&]{++posts;}));
  assert(gate.locked());

  MultiplayerAdmissionGate concurrent;
  concurrent.Installed();
  std::mutex mutex;
  std::condition_variable cv;
  bool entered=false, release=false;
  std::atomic<bool> hook_started=false, transition=false;
  std::thread submit([&]{
    assert(concurrent.SubmitIfAllowed([]{return true;},[&]{
      std::unique_lock lock(mutex); entered=true; cv.notify_all();
      cv.wait(lock,[&]{return release;});
      assert(!transition.load());
    }));
  });
  { std::unique_lock lock(mutex); cv.wait(lock,[&]{return entered;}); }
  std::thread hook([&]{hook_started=true; concurrent.Latch("join"); transition=true;});
  while(!hook_started.load()) std::this_thread::yield();
  { std::lock_guard lock(mutex); release=true; } cv.notify_all();
  submit.join(); hook.join();
  assert(transition && concurrent.locked());
  assert(!concurrent.SubmitIfAllowed([]{return true;},[]{assert(false);}));

  MultiplayerAdmissionGate reentrant;
  reentrant.Installed();
  assert(reentrant.SubmitIfAllowed([]{return true;},[&]{
    assert(!reentrant.SubmitIfAllowed([]{return true;},[]{assert(false);}));
    reentrant.Latch("reentrant_transition_after_handoff");
  }));
  assert(reentrant.locked());

  // A prior boolean permit never authorizes a later direct engine call.
  MultiplayerAdmissionGate late;
  late.Installed();
  const bool stale_permit=!late.locked();
  late.Latch("between_dispatch_check_and_effect");
  assert(stale_permit);
  int mutations=0;
  assert(!late.ExecuteIfAllowed([]{return true;},[&]{++mutations;}));
  assert(mutations==0);

  MultiplayerAdmissionGate scoped;
  scoped.Installed();
  entered=false; release=false; hook_started=false; transition=false;
  std::thread effect([&] {
    assert(scoped.ExecuteIfAllowed([]{return true;},[&] {
      assert(!scoped.ExecuteIfAllowed([]{return true;},[]{assert(false);}));
      assert(scoped.SubmitIfAllowed([]{return true;},[&]{++mutations;}));
      std::unique_lock lock(mutex); entered=true; cv.notify_all();
      cv.wait(lock,[&]{return release;});
      assert(!transition);
      assert(scoped.closing());
      // No subsequent Post or operation may enter while the hook drains this unit.
      assert(!scoped.SubmitIfAllowed([]{return true;},[]{assert(false);}));
      ++mutations;
    }));
  });
  { std::unique_lock lock(mutex); cv.wait(lock,[&]{return entered;}); }
  std::thread scope_hook([&] { scoped.Latch("scope_race"); transition=true; });
  while (!scoped.closing()) std::this_thread::yield();
  assert(!transition);
  { std::lock_guard lock(mutex); release=true; } cv.notify_all();
  effect.join(); scope_hook.join();
  assert(transition && mutations==2);

  MultiplayerAdmissionGate unwind;
  unwind.Installed();
  int destroyed=0;
  struct Owned { int& count; ~Owned() {++count;} } owned{destroyed};
  try {
    unwind.ExecuteIfAllowed([]{return true;},[&]{throw 7;});
    assert(false);
  } catch (int value) { assert(value==7); }
  assert(destroyed==0); // Context belongs to the caller, even after exceptions.
  assert(!unwind.ExecuteIfAllowed([]{return false;},[]{assert(false);}));
  assert(unwind.ExecuteIfAllowed([]{return true;},[&] {
    unwind.Latch("same_thread_transition");
    assert(!unwind.SubmitIfAllowed([]{return true;},[]{assert(false);}));
    std::promise<void> done;
    auto returned=done.get_future();
    std::thread second_hook([&] {unwind.Latch("already_closed"); done.set_value();});
    assert(returned.wait_for(std::chrono::seconds(2))==std::future_status::ready);
    second_hook.join(); // The admitted callback no longer holds a networking wait lock.
  }));
  using iag::native_runtime::GuardedEngineCall;
  assert(GuardedEngineCall(nullptr,nullptr,0)==0);
  assert(GuardedEngineCall([](void*){assert(false);},&owned,99)==0);
  std::thread wrong_thread([&] {
    assert(GuardedEngineCall([](void*){assert(false);},&owned,0)==0);
  });
  wrong_thread.join();
  assert(destroyed==0);
#if !defined(_WIN32)
  for (const char* build:{"121ecb516cbc5f1d39917fbcc36620534384e2c2",
                          "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46"})
    for (std::size_t hook=0;hook<8;++hook) CheckStatusDetectsMissingHook(build,hook);
  // A late menu-only attach has no in-game idler and lobby=0, but still cannot
  // establish whether this process previously entered multiplayer.
  using namespace iag::native_runtime;
  const auto* profile=MultiplayerProfile("121ecb516cbc5f1d39917fbcc36620534384e2c2");
  assert(profile && !MultiplayerProfile("unknown"));
  const std::size_t size=profile->lobby_state+4096;
  void* memory=::mmap(nullptr,size,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  assert(memory!=MAP_FAILED);
  std::uintptr_t front_end=1;
  std::memcpy(static_cast<unsigned char*>(memory)+profile->current_idler_slot,&front_end,sizeof(front_end));
  BuildProfile fake{};
  fake.platform_id="linux-x86_64";
  fake.build_id="121ecb516cbc5f1d39917fbcc36620534384e2c2";
  GameApi game(reinterpret_cast<std::uintptr_t>(memory),fake);
  assert(!InstallMultiplayerGuard(game));
  assert(MultiplayerLocked());
  assert(std::string{MultiplayerGuardReason()}=="multiplayer_guard_late_attachment_or_state_unknown");
  assert(::munmap(memory,size)==0);
#endif
}
