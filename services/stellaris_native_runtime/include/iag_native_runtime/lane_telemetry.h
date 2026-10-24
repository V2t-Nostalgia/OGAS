#pragma once

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <deque>
#include <map>
#include <mutex>
#include <sstream>
#include <string>

namespace iag::native_runtime {

inline std::uint64_t LaneClockNs() {
  return static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now().time_since_epoch()).count());
}

struct IdleSample {
  std::uint64_t sequence = 0, enter = 0, drained = 0, original_return = 0, exit = 0;
  bool update = false;
};

struct RequestTiming {
  std::string id, action;
  std::uint64_t generation = 0, enqueued = 0, dequeued = 0, native_enter = 0;
  std::uint64_t native_return = 0, response_written = 0, tick = 0, response_ready = 0;
  bool cancelled_before_start = false;
};

// Diagnostic history only, never an authority or an idempotency cache. Snapshots
// copy under the lock and format off the game thread; no disk I/O in the hook.
class LaneTelemetry {
 public:
  static constexpr std::size_t kIdleCapacity = 65536, kRequestCapacity = 4096;

  std::uint64_t BeginIdle() {
    std::lock_guard lock(mutex_);
    active_idle_ = ++sequence_;
    active_enter_ = LaneClockNs();
    return sequence_;
  }
  void EndIdle(IdleSample sample) {
    std::lock_guard lock(mutex_);
    if (idle_.size() == kIdleCapacity) idle_.pop_front();
    idle_.push_back(sample);
    active_idle_ = 0;
  }
  void Enqueue(std::string id, std::string action, std::uint64_t generation) {
    std::lock_guard lock(mutex_);
    // A read ID can be reused after its separate response cache expires.
    // Its new generation must not inherit the old lifecycle timestamps.
    if (requests_.erase(id)) {
      order_.erase(std::remove(order_.begin(), order_.end(), id), order_.end());
    }
    if (requests_.size() == kRequestCapacity) {
      requests_.erase(order_.front());
      order_.pop_front();
    }
    order_.push_back(id);
    requests_.emplace(id, RequestTiming{id, std::move(action), generation, LaneClockNs()});
  }
  void Dequeued(const std::string& id, std::uint64_t tick) {
    std::lock_guard lock(mutex_);
    if (auto it = requests_.find(id); it != requests_.end()) {
      it->second.dequeued = LaneClockNs();
      it->second.tick = tick;
    }
  }
  void Enter(const std::string& id) { Stamp(id, &RequestTiming::native_enter); }
  void Returned(const std::string& id) { Stamp(id, &RequestTiming::native_return); }
  void Ready(const std::string& id) { Stamp(id, &RequestTiming::response_ready); }
  void Written(const std::string& id) { Stamp(id, &RequestTiming::response_written); }
  void Cancelled(const std::string& id) {
    std::lock_guard lock(mutex_);
    if (auto it = requests_.find(id); it != requests_.end()) it->second.cancelled_before_start = true;
  }
  std::string RequestJson(const std::string& id) const {
    RequestTiming value;
    {
      std::lock_guard lock(mutex_);
      const auto it = requests_.find(id);
      if (it == requests_.end()) return "{\"known\":false}";
      value = it->second;
    }
    const char* state = value.cancelled_before_start ? "not_started" :
        value.response_written ? "response_written" : value.response_ready ? "response_ready_unconfirmed" :
        value.native_return ? "awaiting_dispatch_observation" :
        value.native_enter ? "in_native_call" : value.dequeued ? "dequeued_not_entered" : "queued_not_started";
    std::ostringstream out;
    out << "{\"known\":true,\"request_id\":\"" << value.id << "\",\"action\":\"" << value.action
        << "\",\"generation\":" << value.generation << ",\"state\":\"" << state
        << "\",\"enqueued_ns\":" << value.enqueued << ",\"dequeued_ns\":" << value.dequeued
        << ",\"native_enter_ns\":" << value.native_enter << ",\"native_return_ns\":" << value.native_return
        << ",\"response_ready_ns\":" << value.response_ready
        << ",\"response_written_ns\":" << value.response_written << ",\"idle_sequence\":" << value.tick << '}';
    return out.str();
  }
  std::string IdleJson(std::uint64_t after, std::size_t limit) const {
    std::deque<IdleSample> rows;
    std::uint64_t oldest = 0, latest = 0, active = 0, entered = 0;
    {
      std::lock_guard lock(mutex_);
      oldest = idle_.empty() ? 0 : idle_.front().sequence;
      latest = sequence_; active = active_idle_; entered = active_enter_;
      for (const auto& row : idle_) {
        if (row.sequence > after && rows.size() < limit) rows.push_back(row);
      }
    }
    std::ostringstream out;
    out << "{\"clock\":\"steady_monotonic_ns\",\"oldest_sequence\":" << oldest
        << ",\"latest_sequence\":" << latest << ",\"active_sequence\":" << active
        << ",\"active_enter_ns\":" << entered << ",\"history_lost\":"
        << (after && oldest > after + 1 ? "true" : "false")
        << ",\"columns\":[\"sequence\",\"enter_ns\",\"drained_ns\",\"original_return_ns\",\"exit_ns\",\"run_game_update\"],\"samples\":[";
    bool first = true;
    for (const auto& row : rows) {
      if (!first) out << ',';
      first = false;
      out << '[' << row.sequence << ',' << row.enter << ',' << row.drained << ','
          << row.original_return << ',' << row.exit << ',' << (row.update ? "true" : "false") << ']';
    }
    out << "]}";
    return out.str();
  }
 private:
  void Stamp(const std::string& id, std::uint64_t RequestTiming::*member) {
    std::lock_guard lock(mutex_);
    if (auto it = requests_.find(id); it != requests_.end() && it->second.*member == 0)
      it->second.*member = LaneClockNs();
  }
  mutable std::mutex mutex_;
  std::uint64_t sequence_ = 0, active_idle_ = 0, active_enter_ = 0;
  std::deque<IdleSample> idle_;
  std::map<std::string, RequestTiming> requests_;
  std::deque<std::string> order_;
};

}  // namespace iag::native_runtime
