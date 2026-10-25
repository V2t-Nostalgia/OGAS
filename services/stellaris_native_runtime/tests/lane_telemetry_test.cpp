#include "iag_native_runtime/lane_telemetry.h"
#include "iag_native_runtime/request_lane.h"

#include <iostream>
#include <stdexcept>
#include <thread>
#include <vector>

using namespace iag::native_runtime;

void Require(bool condition) {
  if (!condition) throw std::runtime_error("lane telemetry contract failed");
}

struct TestRequest {
  std::string request_id, result;
  std::uint64_t generation = 0;
  RequestPhase phase = RequestPhase::kPending;
};

void TestFifo() {
  RequestLane<TestRequest> lane;
  auto response = [](const TestRequest& request) { return request.result; };
  auto cancel = [](TestRequest& request) { request.result = "not_started"; };
  auto first = lane.Enqueue({"a", {}}, "same", true);
  auto duplicate = lane.Enqueue({"a", {}}, "same", true);
  Require(first.fresh && !duplicate.fresh && first.ticket == duplicate.ticket);
  Require(lane.Enqueue({"a", {}}, "different", true).error == "request_id_payload_conflict");
  auto second = lane.Enqueue({"b", {}}, "next", false);
  Require(!lane.Take([](const auto&) { return false; }));
  auto active = lane.Take([](const auto&) { return true; });
  Require(active && active->request_id == "a");
  Require(!lane.Take([](const auto&) { return true; }));
  Require(lane.Wait(first.ticket, std::chrono::milliseconds(0), cancel, response).response.empty());
  Require(lane.Wait(second.ticket, std::chrono::milliseconds(0), cancel, response).cancelled);
  Require(lane.Result("b") == "not_started" && lane.PendingCount() == 0);
  lane.UpdateActive(active->generation, [](auto& request) { request.phase = RequestPhase::kPosted; });
  Require(!lane.Take([](const auto&) { return true; }));
  lane.Complete(active->generation + 1, [](auto& request) { request.result = "wrong"; }, response);
  Require(lane.Result("a").empty());
  lane.Complete(active->generation, [](auto& request) { request.result = "accepted"; }, response);
  Require(lane.Wait(first.ticket, std::chrono::milliseconds(0), cancel, response).response == "accepted");
  Require(lane.Enqueue({"a", {}}, "same", true).ticket == first.ticket);
  for (std::size_t i = 0; i < RequestLane<TestRequest>::kPendingCapacity; ++i)
    Require(lane.Enqueue({"q" + std::to_string(i), {}}, "read", false).fresh);
  Require(lane.Enqueue({"overflow", {}}, "read", false).error == "runtime_queue_capacity_reached");
  for (std::size_t i = 0; i < RequestLane<TestRequest>::kPendingCapacity; ++i) {
    auto next = lane.Take([](const auto&) { return true; });
    Require(next && next->request_id == "q" + std::to_string(i));
    lane.Complete(next->generation, [](auto& request) { request.result = "read"; }, response);
  }
  Require(lane.Result("a") == "accepted");
}

void TestWaitersAndEviction() {
  RequestLane<TestRequest> lane;
  auto respond = [](const TestRequest& request) { return request.result; };
  auto cancel = [](TestRequest& request) { request.result = "not_started"; };
  auto permanent = lane.Enqueue({"post", {}}, "post-body", true);
  auto post = lane.Take([](const auto&) { return true; });
  lane.Complete(post->generation, [](auto& r) { r.result = "posted"; }, respond);
  std::vector<std::thread> waiters;
  for (unsigned i = 0; i < 16; ++i) {
    waiters.emplace_back([&] {
      auto duplicate = lane.Enqueue({"post", {}}, "post-body", true);
      Require(lane.Wait(duplicate.ticket, std::chrono::seconds(1), cancel, respond).response == "posted");
    });
  }
  for (auto& waiter : waiters) waiter.join();
  for (unsigned i = 0; i < 300; ++i) {
    auto ticket = lane.Enqueue({"read" + std::to_string(i), {}}, "query", false);
    auto active = lane.Take([](const auto&) { return true; });
    lane.Complete(active->generation, [](auto& r) { r.result = r.request_id; }, respond);
    Require(lane.Wait(ticket.ticket, std::chrono::seconds(1), cancel, respond).response == "read" + std::to_string(i));
  }
  Require(lane.Result("read0").empty());
  Require(lane.Result("post") == "posted");
  Require(lane.Enqueue({"post", {}}, "post-body", true).ticket == permanent.ticket);
}

void TestAtomicBatchAndBudgetCancellation() {
  RequestLane<TestRequest> lane;
  using Entry = RequestLane<TestRequest>::BatchEntry;
  const std::vector<Entry> page{{{"page-a", {}}, "page-body"}, {{"page-b", {}}, "page-body"}};
  auto respond = [](const TestRequest& r) { return r.result; };
  auto cancel = [](TestRequest& r) { r.result = "budget_not_started"; };
  Require(lane.EnqueueBatch({page.front(), page.front()}).error == "duplicate_batch_request_id");
  Require(lane.PendingCount() == 0);
  auto admitted = lane.EnqueueBatch(page);
  Require(admitted.fresh && admitted.tickets.size() == 2 && lane.PendingCount() == 2);
  auto duplicate = lane.EnqueueBatch(page);
  Require(!duplicate.fresh && duplicate.tickets == admitted.tickets);
  Require(lane.EnqueueBatch({page.front(), {{"new", {}}, "page-body"}}).error == "partial_validation_batch_cache");
  Require(lane.PendingCount() == 2);
  Require(lane.EnqueueBatch({{{"page-a", {}}, "altered"}, page.back()}).error == "request_id_payload_conflict");
  auto first = lane.Take([](const auto&) { return true; });
  Require(first && first->request_id == "page-a");
  lane.CancelPending([](const auto& r) { return r.request_id.starts_with("page-"); }, cancel, respond);
  Require(lane.Result("page-a").empty() && lane.Result("page-b") == "budget_not_started");
  Require(lane.Snapshot(admitted.tickets[1]).phase == RequestPhase::kDone);
  Require(lane.Snapshot(admitted.tickets[0]).generation != lane.Snapshot(admitted.tickets[1]).generation);
  lane.Complete(first->generation, [](auto& r) { r.result = "valid"; }, respond);
  Require(!lane.Take([](const auto&) { return true; }));
  Require(lane.EnqueueBatch(page).tickets == admitted.tickets);
  for (unsigned i = 0; i < RequestLane<TestRequest>::kPendingCapacity-1; ++i)
    Require(lane.Enqueue({"fill"+std::to_string(i), {}}, "body", false).fresh);
  const std::vector<Entry> overflow{{{"overflow-a", {}}, "overflow"}, {{"overflow-b", {}}, "overflow"}};
  Require(lane.EnqueueBatch(overflow).error == "runtime_queue_capacity_reached");
  Require(lane.PendingCount() == RequestLane<TestRequest>::kPendingCapacity-1);
  Require(lane.Result("overflow-a").empty());
}

int main() {
  TestFifo();
  TestWaitersAndEviction();
  TestAtomicBatchAndBudgetCancellation();
  LaneTelemetry lane;
  Require(lane.RequestJson("missing") == "{\"known\":false}");
  lane.Enqueue("read-1", "inspect_native_object", 1);
  Require(lane.RequestJson("read-1").find("queued_not_started") != std::string::npos);
  const auto tick = lane.BeginIdle();
  lane.Dequeued("read-1", tick);
  Require(lane.RequestJson("read-1").find("dequeued_not_entered") != std::string::npos);
  lane.Enter("read-1");
  Require(lane.RequestJson("read-1").find("in_native_call") != std::string::npos);
  std::thread observer([&] { Require(lane.IdleJson(0, 10).find("\"active_sequence\":1") != std::string::npos); });
  observer.join();
  lane.Returned("read-1");
  Require(lane.RequestJson("read-1").find("awaiting_dispatch_observation") != std::string::npos);
  lane.Ready("read-1");
  Require(lane.RequestJson("read-1").find("response_ready_unconfirmed") != std::string::npos);
  lane.Written("read-1");
  Require(lane.RequestJson("read-1").find("\"state\":\"response_written\"") != std::string::npos);
  lane.Enqueue("read-1", "inspect_native_object", 100);
  const auto replacement = lane.RequestJson("read-1");
  Require(replacement.find("\"generation\":100") != std::string::npos);
  Require(replacement.find("queued_not_started") != std::string::npos);
  Require(replacement.find("\"native_enter_ns\":0") != std::string::npos);
  lane.EndIdle({tick, 1, 2, 3, 4, false});
  Require(lane.IdleJson(0, 10).find("[1,1,2,3,4,false]") != std::string::npos);
  lane.Enqueue("cancel-1", "validate_recovered_command", 2);
  lane.Cancelled("cancel-1");
  Require(lane.RequestJson("cancel-1").find("\"state\":\"not_started\"") != std::string::npos);
  for (std::size_t i = 0; i < LaneTelemetry::kIdleCapacity; ++i) {
    const auto sequence = lane.BeginIdle();
    lane.EndIdle({sequence, 1, 2, 3, 4, true});
  }
  Require(lane.IdleJson(0, 1).find("[2,1,2,3,4,true]") != std::string::npos);
  const auto sequence = lane.BeginIdle();
  lane.EndIdle({sequence, 1, 2, 3, 4, true});
  Require(lane.IdleJson(1, 1).find("\"history_lost\":true") != std::string::npos);
  std::cout << "lane telemetry contracts passed\n";
}
