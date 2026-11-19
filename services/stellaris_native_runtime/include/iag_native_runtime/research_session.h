#pragma once
#include <functional>

#include <cstdint>
#include <memory>
#include <map>
#include <string>
#include <string_view>
#include <span>

#include "iag_native_runtime/sdk_probe.h"

namespace iag::native_runtime {

class NativeCommandBuilder;
struct NativeObjectQuery;

// Dedicated Headless clock setup, using the existing qualified pause producer.
// Caller supplies the engine-thread guard scope; existing research ownership wins.
bool SetHeadlessPause(const GameApi& game, const RecoveredSdk& sdk, bool paused);

// Research and read-only session grants, not Actions or a second execution
// queue. All methods run on the existing Idle lane. World changes invalidate grants.
class ResearchSession final {
 public:
  [[nodiscard]] StateQueryResult BindReadOnly(
      const GameApi& game, const RecoveredSdk& sdk, std::uint32_t actor, std::uint32_t controller,
      std::uint64_t world, std::uint64_t instance, std::uint64_t actual_instance,
      std::string_view token, std::string_view sdk_fingerprint);
  [[nodiscard]] StateQueryResult Control(
      const GameApi& game, const RecoveredSdk& sdk, std::string_view operation,
      std::uint32_t country, std::uint64_t world, std::uint64_t instance,
      std::uint64_t actual_instance, std::uint32_t date, std::string_view token);
  [[nodiscard]] bool AuthorizeSubmission(
      const GameApi& game, std::string_view command, std::uint32_t country,
      std::uint64_t world, std::uint64_t instance, std::uint32_t date,
      std::string_view token, std::string& error) const;
  [[nodiscard]] bool TransferValidated(
      const GameApi& game, NativeCommandBuilder& builder,
      std::uint32_t country, std::string_view candidate_identity,
      std::string_view expected_identity, std::string& error, std::string* writer_evidence = nullptr);
  [[nodiscard]] StateQueryResult InspectSerializedCommand(
      const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
      std::uint32_t country, std::uint64_t world, std::uint64_t instance,
      std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint,
      std::string_view body_hex, bool check_validity, std::string_view provenance,
      std::string_view provenance_sha256, const std::function<void(std::string_view)>& trace,
      std::string_view affordance_family = {}) const;
  [[nodiscard]] bool ConstraintPermit(
      const GameApi& game, NativeCommandBuilder& builder,
      const RecoveredConstraintCandidate& candidate, std::uint32_t country,
      std::string_view token, std::string_view actor_field,
      std::string_view postcondition, std::string_view evidence_digest,
      bool post, std::string& error, std::string* writer_evidence = nullptr);
  [[nodiscard]] StateQueryResult InspectObject(
      const GameApi& game, const RecoveredSdk& sdk, const NativeObjectQuery& query,
      std::uint32_t country, std::uint64_t world, std::uint64_t instance,
      std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint,
      std::uint64_t tick = 0U, bool read_only = false) const;
  [[nodiscard]] StateQueryResult InspectObjects(
      const GameApi& game, const RecoveredSdk& sdk, std::span<const NativeObjectQuery> queries,
      std::uint32_t country, std::uint64_t world, std::uint64_t instance,
      std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint,
      std::uint64_t tick = 0U, bool read_only = false,
      std::uint32_t response_budget = 2U*1024U*1024U, std::uint32_t time_budget_us = 8000U) const;

 private:
  [[nodiscard]] bool AuthorizeRead(
      const GameApi& game, std::uint32_t country, std::uint64_t world, std::uint64_t instance,
      std::string_view token, bool read_only, std::string& error) const;
  struct ReadGrant { std::uint32_t actor, controller; std::uint64_t world, instance, generation; };
  std::map<std::string, ReadGrant> read_grants_;
  [[nodiscard]] bool AuthorizeContext(
      const GameApi& game, std::uint32_t country, std::uint64_t world,
      std::uint64_t instance, std::uint32_t date, std::string_view token,
      std::string& error) const;
  std::uint64_t world_ = 0U;
  std::uint64_t instance_ = 0U;
  std::uint64_t world_generation_ = 0U;
  std::uint32_t country_ = UINT32_MAX;
  std::uint32_t initial_date_ = 0U;
  std::uint32_t posts_ = 0U;
  std::string token_;
  bool pause_owned_ = false;
  // Single-use, exact-payload approvals, never a whole-Catalog allowlist.
  std::map<std::string, std::string> permits_;
};

}  // namespace iag::native_runtime
