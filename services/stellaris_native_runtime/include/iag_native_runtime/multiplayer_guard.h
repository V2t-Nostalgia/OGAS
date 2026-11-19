#pragma once

#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>
#include <thread>

namespace iag::native_runtime {
class GameApi;

// One gate for the lifetime of a game process. No reset or unlock operation.
class MultiplayerAdmissionGate {
 public:
  void Installed() noexcept;
  void Latch(const char* reason) noexcept;
  bool locked() const noexcept { return locked_.load(std::memory_order_acquire); }
  bool closing() const noexcept { return closing_.load(std::memory_order_acquire); }
  bool installed() const noexcept { return installed_.load(std::memory_order_acquire); }
  const char* reason() const noexcept { return reason_.load(std::memory_order_acquire); }

  template<class Validate, class Submit>
  bool SubmitIfAllowed(Validate validate, Submit submit) {
    std::lock_guard lock(mutex_);
    if (!installed() || closing() || locked() || submitting_ || !validate() || closing() || locked()) return false;
    submitting_ = true;
    struct Exit { bool& flag; ~Exit() { flag = false; } } exit{submitting_};
    submit();
    return true;
  }

  // One synchronous engine entry, never a transport wait or a multi-step loop.
  // The callback owns its arguments; admission never transfers their ownership.
  template<class Validate, class Execute>
  bool ExecuteIfAllowed(Validate validate, Execute execute) {
    std::unique_lock lock(mutex_);
    if (!installed() || closing() || locked() || executing_ || submitting_ || !validate() || closing() || locked()) return false;
    executing_ = true;
    execution_owner_ = std::this_thread::get_id();
    execution_lock_ = &lock;
    struct Exit {
      MultiplayerAdmissionGate& gate;
      std::unique_lock<std::recursive_mutex>& lock;
      ~Exit() {
        if (!lock.owns_lock()) lock.lock();
        gate.execution_lock_ = nullptr;
        gate.execution_owner_ = {};
        gate.executing_ = false;
      }
    } exit{*this,lock};
    execute();
    return true;
  }

 private:
  // Final handoff or one synchronous engine entry, never planning/transport waits.
  // Recursive entry can latch, but cannot submit a second command.
  std::recursive_mutex mutex_;
  std::atomic<bool> installed_{false};
  std::atomic<bool> locked_{false};
  std::atomic<bool> closing_{false};
  std::atomic<const char*> reason_{"multiplayer_guard_not_installed"};
  bool submitting_ = false;
  bool executing_ = false;
  std::thread::id execution_owner_;
  std::unique_lock<std::recursive_mutex>* execution_lock_ = nullptr;
};

bool InstallMultiplayerGuard(const GameApi& game) noexcept;
void RefreshMultiplayerGuard(const GameApi& game) noexcept;
bool MultiplayerWriteAllowed(const GameApi& game) noexcept;
bool MultiplayerAdmissionOpen() noexcept;
bool MultiplayerLocked() noexcept;
const char* MultiplayerGuardReason() noexcept;
std::string MultiplayerGuardStatus();
// False leaves command ownership with the caller; true transfers to the engine.
bool GuardedPostCommand(const GameApi& game, void* command) noexcept;
// 0: not called; 1: returned; 2: threw after admission (unknown outcome, no retry).
// Mode 0 requires in-game SP; mode 1 permits startup/menu with installed hooks.
int GuardedEngineCall(void (*callback)(void*), void* context, unsigned mode) noexcept;
}  // namespace iag::native_runtime
