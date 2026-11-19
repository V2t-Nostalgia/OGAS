#pragma once

#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <utility>
#include <vector>
#include <set>

namespace iag::native_runtime {

enum class RequestPhase { kPending, kRunning, kPosted, kDone };

// The Runtime's existing request lane. Only the game thread takes work; socket
// workers wait on their own ticket, never on the identity of the active slot.
template <class Request>
class RequestLane {
 public:
  struct Ticket {
    Request request;
    std::string fingerprint, response;
    bool permanent = false;
  };
  struct Admission { std::shared_ptr<Ticket> ticket; std::string error; bool fresh = false; };
  struct BatchEntry { Request request; std::string fingerprint; };
  struct BatchAdmission { std::vector<std::shared_ptr<Ticket>> tickets; std::string error; bool fresh = false; };
  struct Completion { std::string response; bool cancelled = false; };
  static constexpr std::size_t kPendingCapacity = 64, kEffectCapacity = 4096;
  static constexpr std::size_t kReadCacheCapacity = 256, kReadCacheBytes = 16 * 1024 * 1024;

  Admission Enqueue(Request request, std::string fingerprint, bool permanent,
                    std::function<void(const Request&)> enqueued = {},
                    std::function<std::string()> rejection = {}) {
    std::lock_guard lock(mutex_);
    if (auto found = records_.find(request.request_id); found != records_.end()) {
      if (found->second->fingerprint != fingerprint) return {{}, "request_id_payload_conflict"};
      return {found->second, {}};
    }
    if (rejection) {
      auto reason = rejection();
      if (!reason.empty()) return {{}, std::move(reason)};
    }
    if (pending_.size() + (active_ && active_->request.phase != RequestPhase::kDone ? 1U : 0U) >= kPendingCapacity)
      return {{}, "runtime_queue_capacity_reached"};
    if (permanent && permanent_count_ >= kEffectCapacity) return {{}, "research_idempotency_capacity_reached"};
    request.generation = ++generation_;
    auto ticket = std::make_shared<Ticket>(Ticket{std::move(request), std::move(fingerprint), {}, permanent});
    if (enqueued) enqueued(ticket->request);
    records_.emplace(ticket->request.request_id, ticket);
    pending_.push_back(ticket);
    if (permanent) ++permanent_count_;
    return {ticket, {}, true};
  }

  // Admission is atomic: the game thread cannot take a prefix of a page before
  // its other members arrive. Existing tickets must all match, never a mixture
  // of cached old results and newly executed requests from another tick.
  BatchAdmission EnqueueBatch(std::vector<BatchEntry> entries,
                             std::function<void(const Request&)> enqueued = {},
                             std::function<std::string()> rejection = {}) {
    std::lock_guard lock(mutex_);
    if (entries.empty() || entries.size() > kPendingCapacity) return {{}, "invalid_validation_batch_size"};
    std::set<std::string> ids;
    std::vector<std::shared_ptr<Ticket>> existing;
    for (const auto& entry : entries) {
      if (!ids.insert(entry.request.request_id).second) return {{}, "duplicate_batch_request_id"};
      if (auto found = records_.find(entry.request.request_id); found != records_.end()) {
        if (found->second->fingerprint != entry.fingerprint) return {{}, "request_id_payload_conflict"};
        existing.push_back(found->second);
      }
    }
    if (!existing.empty()) {
      if (existing.size() != entries.size()) return {{}, "partial_validation_batch_cache"};
      return {std::move(existing), {}, false};
    }
    if (rejection) {
      auto reason = rejection();
      if (!reason.empty()) return {{}, std::move(reason)};
    }
    if (pending_.size() + (active_ && active_->request.phase != RequestPhase::kDone ? 1U : 0U) + entries.size() > kPendingCapacity)
      return {{}, "runtime_queue_capacity_reached"};
    std::vector<std::shared_ptr<Ticket>> tickets;
    tickets.reserve(entries.size());
    for (auto& entry : entries) {
      entry.request.generation = ++generation_;
      auto ticket = std::make_shared<Ticket>(Ticket{std::move(entry.request), std::move(entry.fingerprint), {}, false});
      if (enqueued) enqueued(ticket->request);
      records_.emplace(ticket->request.request_id, ticket);
      pending_.push_back(ticket);
      tickets.push_back(std::move(ticket));
    }
    return {std::move(tickets), {}, true};
  }

  template <class Allowed>
  std::optional<Request> Take(Allowed allowed) {
    std::lock_guard lock(mutex_);
    if (active_ && active_->request.phase != RequestPhase::kDone) return std::nullopt;
    active_.reset();
    if (pending_.empty() || !allowed(pending_.front()->request)) return std::nullopt;
    active_ = pending_.front();
    pending_.pop_front();
    active_->request.phase = RequestPhase::kRunning;
    return active_->request;
  }

  std::optional<Request> Active() const {
    std::lock_guard lock(mutex_);
    return active_ ? std::optional<Request>(active_->request) : std::nullopt;
  }

  Request Snapshot(const std::shared_ptr<Ticket>& ticket) const {
    std::lock_guard lock(mutex_);
    return ticket->request;
  }

  std::optional<Request> Recorded(const std::string& id) const {
    std::lock_guard lock(mutex_);
    const auto found = records_.find(id);
    return found == records_.end() ? std::nullopt : std::optional<Request>(found->second->request);
  }

  template <class Match, class Cancel, class Respond>
  void CancelPending(Match match, Cancel cancel, Respond respond) {
    std::lock_guard lock(mutex_);
    for (auto it = pending_.begin(); it != pending_.end();) {
      if (!match((*it)->request)) { ++it; continue; }
      auto ticket = *it;
      it = pending_.erase(it);
      cancel(ticket->request);
      Seal(ticket, respond);
    }
  }

  template <class Update>
  bool UpdateActive(std::uint64_t generation, Update update) {
    std::lock_guard lock(mutex_);
    if (!active_ || active_->request.generation != generation || active_->request.phase == RequestPhase::kDone) return false;
    update(active_->request);
    return true;
  }


  template <class Update, class Respond>
  void Complete(std::uint64_t generation, Update update, Respond respond) {
    std::lock_guard lock(mutex_);
    if (!active_ || active_->request.generation != generation || active_->request.phase == RequestPhase::kDone) return;
    update(active_->request);
    Seal(active_, respond);
  }

  template <class Rep, class Period, class Cancel, class Respond>
  Completion Wait(const std::shared_ptr<Ticket>& ticket, std::chrono::duration<Rep, Period> timeout,
                  Cancel cancel, Respond respond) {
    std::unique_lock lock(mutex_);
    if (changed_.wait_for(lock, timeout, [&] { return ticket->request.phase == RequestPhase::kDone; }))
      return {ticket->response, false};
    // Removal and the game-thread take use the same lock. Only never-started
    // requests can be cancelled. A timeout in native code remains uncertain.
    if (ticket->request.phase == RequestPhase::kPending) {
      auto found = std::find(pending_.begin(), pending_.end(), ticket);
      if (found != pending_.end()) {
        pending_.erase(found);
        cancel(ticket->request);
        Seal(ticket, respond);
        return {ticket->response, true};
      }
    }
    return {};
  }

  std::string Result(const std::string& id) const {
    std::lock_guard lock(mutex_);
    auto found = records_.find(id);
    return found != records_.end() && found->second->request.phase == RequestPhase::kDone ? found->second->response : "";
  }
  std::size_t PendingCount() const {
    std::lock_guard lock(mutex_);
    return pending_.size();
  }
 private:
  template <class Respond>
  void Seal(const std::shared_ptr<Ticket>& ticket, Respond respond) {
    ticket->response = respond(ticket->request);
    ticket->request.phase = RequestPhase::kDone;
    if (!ticket->permanent) {
      read_cache_.push_back(ticket->request.request_id);
      read_bytes_ += ticket->response.size();
      while (read_cache_.size() > kReadCacheCapacity || read_bytes_ > kReadCacheBytes) {
        auto found = records_.find(read_cache_.front());
        if (found != records_.end()) {
          read_bytes_ -= found->second->response.size();
          records_.erase(found);
        }
        read_cache_.pop_front();
      }
    }
    changed_.notify_all();
  }
  mutable std::mutex mutex_;
  std::condition_variable changed_;
  std::uint64_t generation_ = 0;
  std::size_t permanent_count_ = 0, read_bytes_ = 0;
  std::map<std::string, std::shared_ptr<Ticket>> records_;
  std::deque<std::shared_ptr<Ticket>> pending_;
  std::shared_ptr<Ticket> active_;
  std::deque<std::string> read_cache_;
};

}  // namespace iag::native_runtime
