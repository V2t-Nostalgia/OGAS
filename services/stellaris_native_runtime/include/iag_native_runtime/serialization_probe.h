#pragma once

#include <string>
#include <cstdint>
#include <string_view>
#include <optional>
#include <vector>
#include <functional>
#include <span>
#include "iag_native_runtime/command_body_scope.h"

namespace iag::native_runtime {
class GameApi;
class NativeCommandBuilder;
struct RecoveredSdk;

[[nodiscard]] std::optional<std::vector<unsigned char>> DecodeSerializedProbeBody(std::string_view hex);
[[nodiscard]] bool SerializedBodyResearchEnabled();
enum class BodyProvenance { kUntrusted, kCapturedNativeWriter, kNativeWriterImage };
using BodyProbeTrace = std::function<void(std::string_view)>;
struct ReaderProbeOperations {
  std::function<void*()> create;
  std::function<void(void*)> check_identity;
  std::function<bool(void*)> is_valid;
  std::function<std::vector<unsigned char>(void*)> write;
  std::function<void(void*)> destroy;
};
struct ReaderProbeResult {
  bool created = false;
  std::optional<bool> valid;
  bool writer_invoked = false;
  std::vector<unsigned char> rewritten;
};
[[nodiscard]] std::string SerializedBodySha256(std::span<const unsigned char> bytes);
struct NativeObjectBytes {
  std::size_t total_bytes = 0;
  std::size_t effective_max_bytes = 0;
  std::vector<unsigned char> prefix;
  std::string sha256;
  struct Selection {
    CBinPath path;
    std::size_t begin, end;
    std::vector<unsigned char> bytes;
  };
  std::vector<Selection> selections;
  std::vector<CBinPath> missing_paths;
  std::size_t matched_paths = 0;
  bool truncated = false;
  std::uint64_t writer_elapsed_ns = 0;
  std::uint64_t digest_elapsed_ns = 0;
  std::uint64_t projection_elapsed_ns = 0;
};
// The wire budget bounds the returned prefix, not the native Writer's allocation.
// An over-limit native result is rejected rather than hashed as a complete object.
[[nodiscard]] NativeObjectBytes BoundNativeObjectBytes(
    std::span<const unsigned char> bytes, std::size_t wire_budget,
    std::string_view mode = "hash", std::span<const CBinPath> paths = {},
    std::size_t response_budget = 2U*1024U*1024U);
[[nodiscard]] NativeObjectBytes WriteNativeObjectMembers(
    const GameApi& game, void* object, std::uintptr_t qualified_writer_rva,
    std::size_t wire_budget, std::string_view mode = "hash", std::span<const CBinPath> paths = {},
    const std::function<void(std::size_t)>& observe_size = {},
    std::size_t response_budget = 2U*1024U*1024U);
[[nodiscard]] ReaderProbeResult RunOrderedReaderProbe(
    const ReaderProbeOperations& operations, BodyProvenance provenance,
    bool check_validity, const BodyProbeTrace& trace = {});
// Production has no provenance exception and no optional IsValid flag.
[[nodiscard]] ReaderProbeResult RunProductionReaderProbe(
    const ReaderProbeOperations& operations, const BodyProbeTrace& trace = {});
[[nodiscard]] std::string NativeSubmissionBodyEvidence(
    const GameApi& game, NativeCommandBuilder& source);
// Research only; untrusted bodies must pass IsValid before any Writer call.
// The caller must establish the exact paused single-player research grant.
// This function has no Post/Execute path and grants no capability grade.
[[nodiscard]] std::string ProbeNativeSerializedBody(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    std::string_view body_hex, bool check_validity, std::string_view provenance,
    std::string_view provenance_sha256, const BodyProbeTrace& trace = {},
    std::string_view affordance_family = {}, std::uint32_t country = UINT32_MAX);

// Non-submitting A/B experiment. Input is an already-owned Builder object,
// never caller-supplied binary data or a pointer from a previous capture.
[[nodiscard]] std::string ProbeNativeSerializationRoundtrip(
    const GameApi& game, const NativeCommandBuilder& source, bool parameters_valid);
}  // namespace iag::native_runtime
