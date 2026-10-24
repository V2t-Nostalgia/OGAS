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

// Research only, not an Action or a second execution queue. All methods run on
// the existing Idle request lane. A new world invalidates the entire grant.
class ResearchSession final {
 public:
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
      std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint) const;
  [[nodiscard]] StateQueryResult InspectObjects(
      const GameApi& game, const RecoveredSdk& sdk, std::span<const NativeObjectQuery> queries,
      std::uint32_t country, std::uint64_t world, std::uint64_t instance,
      std::uint32_t date, std::string_view token, std::string_view sdk_fingerprint) const;

 private:
  [[nodiscard]] bool AuthorizeContext(
      const GameApi& game, std::uint32_t country, std::uint64_t world,
      std::uint64_t instance, std::uint32_t date, std::string_view token,
      std::string& error) const;
  std::uint64_t world_ = 0U;
  std::uint64_t instance_ = 0U;
  std::uint32_t country_ = UINT32_MAX;
  std::uint32_t initial_date_ = 0U;
  std::uint32_t posts_ = 0U;
  std::string token_;
  bool pause_owned_ = false;
  // Single-use, exact-payload approvals, never a whole-Catalog allowlist.
  std::map<std::string, std::string> permits_;
};

}  // namespace iag::native_runtime
