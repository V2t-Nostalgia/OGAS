#include <array>
#include <atomic>
#include <chrono>
#include <charconv>
#include <condition_variable>
#include <cstdarg>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <link.h>
#include <memory>
#include <map>
#include <mutex>
#include <new>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <thread>
#include <unistd.h>
#include <utility>
#include <vector>

#include "iag_native_runtime/action.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/multiplayer_guard.h"
#include "iag_native_runtime/command_producers.h"
#include "iag_native_runtime/sdk_probe.h"
#include "iag_native_runtime/research_session.h"
#include "iag_native_runtime/actor_control.h"
#include "iag_native_runtime/serialization_probe.h"
#include "iag_native_runtime/affordance_probe.h"
#include "iag_native_runtime/state_query.h"
#include "iag_native_runtime/native_object_query.h"
#include "iag_native_runtime/lane_telemetry.h"
#include "iag_native_runtime/request_lane.h"
#include "iag_native_runtime/version_profile.h"

namespace iag::native_runtime {
namespace {

using namespace std::chrono_literals;

constexpr char kDefaultSocketPath[] = "/tmp/iag-stellaris-native.sock";
constexpr char kProtocolVersion[] = "IAG1";
constexpr char kDescribeToolsAction[] = "describe_tools";
constexpr char kInspectOpenEventsAction[] = "inspect_open_events";
constexpr char kInspectPendingDiplomaticActionsAction[] =
    "inspect_pending_diplomatic_actions";
constexpr char kValidateRecoveredCommandAction[] = "validate_recovered_command";
constexpr auto kExecutionTimeout = 15s;
constexpr auto kResponseTimeout = 20s;

using GameIdlerIdleFn = void (*)(void*, bool);

enum class RequestKind {
  kAction,
  kResearchSession,
  kResearchSubmission,
  kResearchConstraint,
  kSerializedBodyProbe,
  kNativeObjectQuery,
  kNativeReadGrant,
  kInspectOpenEvents,
  kValidateRecoveredCommand,
  kInspectPendingDiplomaticActions
};

struct RuntimeRequest {
  std::uint64_t generation = 0;
  std::string request_id;
  std::string action_type;
  std::string target_echo;
  std::uint32_t country_id = 0;
  std::optional<std::uint32_t> probe_leader_id;
  std::uint32_t probe_candidate_index = 0;
  bool probe_auto_country = false;
  std::string probe_command_name;
  bool probe_native_domain = false;
  std::optional<std::array<std::uint32_t,2>> probe_movement_target{};
  std::optional<std::array<std::uint32_t,3>> probe_fleet_order_target{};
  bool probe_serialization_roundtrip = false;
  bool probe_typed_constructor = false;
  std::uint32_t probe_constructor_rva = 0U;
  std::string probe_serialized_body;
  std::string probe_serialized_sdk;
  std::string probe_body_provenance;
  std::string probe_body_provenance_sha;
  bool probe_body_check_validity = false;
  std::string probe_affordance_family;
  NativeObjectQuery object_query;
  std::vector<NativeObjectQuery> object_queries;
  bool object_read_only = false;
  std::uint32_t object_response_budget = kNativeObjectResponseBudget;
  std::uint32_t object_time_budget_us = kNativeObjectTimeBudgetUs;
  std::uint32_t read_controller = UINT32_MAX;
  std::string research_operation;
  std::string research_token;
  std::string research_identity;
  std::string research_actor_field;
  std::string research_postcondition;
  std::string research_evidence_digest;
  std::uint64_t research_world = 0U;
  std::uint64_t research_instance = 0U;
  std::uint32_t research_date = 0U;
  std::optional<RecoveredConstraintCandidate> probe_constraint_candidate;
  std::optional<RecoveredProbeFrame> probe_expected_frame;
  std::string decision_batch;
  std::uint64_t decision_tick = 0, decision_world = 0;
  std::uint32_t decision_date = 0;
  bool decision_frame_stable = false;
  std::shared_ptr<ActionInvocation> invocation;
  RequestKind kind = RequestKind::kAction;
  RequestPhase phase = RequestPhase::kPending;
  std::chrono::steady_clock::time_point deadline;
  RuntimeResult result;
};

GameIdlerIdleFn g_original_game_idler_idle = nullptr;
std::unique_ptr<GameApi> g_game;
RequestLane<RuntimeRequest> g_request_lane;
constexpr auto kDrainBudget = 8ms;
ResearchSession g_research_session;
std::mutex g_log_mutex;
char g_runtime_status[256] = "not_initialized";
thread_local bool g_inside_idle_hook = false;
LaneTelemetry g_lane_telemetry;
thread_local std::uint64_t g_idle_sequence = 0;
std::atomic<unsigned> g_connections{0};

const BuildProfile& Profile() { return ActiveStellarisProfile(); }

void Log(const char* format, ...) {
  std::lock_guard lock(g_log_mutex);
  const char* configured = std::getenv("IAG_NATIVE_RUNTIME_LOG");
  const char* path = configured != nullptr && configured[0] == '/'
                         ? configured
                         : "/tmp/iag-stellaris-native.log";
  const int fd = ::open(path, O_CREAT | O_WRONLY | O_APPEND, 0600);
  if (fd < 0) {
    return;
  }
  va_list arguments;
  va_start(arguments, format);
  ::vdprintf(fd, format, arguments);
  va_end(arguments);
  ::close(fd);
}

std::size_t Align4(std::size_t value) {
  return (value + 3U) & ~std::size_t{3U};
}

struct MainModuleIdentity {
  std::uintptr_t base = 0;
  std::string build_id;
};

int ReadMainModuleIdentity(dl_phdr_info* info, std::size_t, void* opaque) {
  if (info->dlpi_name != nullptr && info->dlpi_name[0] != '\0') {
    return 0;
  }
  auto* identity = static_cast<MainModuleIdentity*>(opaque);
  identity->base = static_cast<std::uintptr_t>(info->dlpi_addr);
  for (ElfW(Half) index = 0; index < info->dlpi_phnum; ++index) {
    const auto& header = info->dlpi_phdr[index];
    if (header.p_type != PT_NOTE) {
      continue;
    }
    const auto* cursor = reinterpret_cast<const unsigned char*>(
        identity->base + header.p_vaddr);
    const auto* end = cursor + header.p_memsz;
    while (cursor + sizeof(ElfW(Nhdr)) <= end) {
      const auto* note = reinterpret_cast<const ElfW(Nhdr)*>(cursor);
      cursor += sizeof(ElfW(Nhdr));
      const std::size_t name_size = Align4(note->n_namesz);
      const std::size_t description_size = Align4(note->n_descsz);
      if (cursor + name_size + description_size > end) {
        break;
      }
      const auto* name = cursor;
      const auto* description = cursor + name_size;
      if (note->n_type == NT_GNU_BUILD_ID && note->n_namesz == 4 &&
          std::memcmp(name, "GNU", 4) == 0) {
        static constexpr char kHex[] = "0123456789abcdef";
        identity->build_id.reserve(note->n_descsz * 2U);
        for (std::size_t byte = 0; byte < note->n_descsz; ++byte) {
          identity->build_id.push_back(kHex[description[byte] >> 4U]);
          identity->build_id.push_back(kHex[description[byte] & 0x0fU]);
        }
        return 1;
      }
      cursor += name_size + description_size;
    }
  }
  return 1;
}

bool VerifyExecutable() {
  MainModuleIdentity identity;
  ::dl_iterate_phdr(ReadMainModuleIdentity, &identity);
  if (identity.build_id != Profile().build_id) {
    std::snprintf(
        g_runtime_status,
        sizeof(g_runtime_status),
        "build_id_mismatch:%s",
        identity.build_id.c_str());
    return false;
  }
  const auto& sdk = ActiveRecoveredSdk();
  if (sdk.build_id != Profile().build_id || sdk.platform != Profile().platform_id) {
    std::snprintf(g_runtime_status, sizeof(g_runtime_status), "sdk_profile_identity_mismatch");
    return false;
  }
  g_game = std::make_unique<GameApi>(identity.base, Profile());
  if (!g_game->VerifyRequiredAnchors()) {
    std::snprintf(
        g_runtime_status, sizeof(g_runtime_status), "function_signature_mismatch");
    g_game.reset();
    return false;
  }
  return true;
}

void WriteAbsoluteJump(unsigned char* destination, const void* target) {
  destination[0] = 0xff;
  destination[1] = 0x25;
  std::memset(destination + 2, 0, 4);
  const auto value = reinterpret_cast<std::uintptr_t>(target);
  std::memcpy(destination + 6, &value, sizeof(value));
}

bool InstallGameIdlerIdleHook(void* hook) {
  const std::size_t hook_length = Profile().core.hook_length;
  auto* target = reinterpret_cast<unsigned char*>(
      g_game->Address(Profile().core.game_idler_idle));
  void* trampoline = ::mmap(
      nullptr,
      hook_length * 2U,
      PROT_READ | PROT_WRITE | PROT_EXEC,
      MAP_PRIVATE | MAP_ANONYMOUS,
      -1,
      0);
  if (trampoline == MAP_FAILED) {
    std::snprintf(
        g_runtime_status, sizeof(g_runtime_status), "trampoline_mmap_failed");
    return false;
  }
  std::memcpy(trampoline, target, hook_length);
  WriteAbsoluteJump(
      static_cast<unsigned char*>(trampoline) + hook_length,
      target + hook_length);
  __builtin___clear_cache(
      static_cast<char*>(trampoline),
      static_cast<char*>(trampoline) + hook_length * 2U);
  if (::mprotect(trampoline, hook_length * 2U, PROT_READ | PROT_EXEC) != 0) {
    std::snprintf(
        g_runtime_status, sizeof(g_runtime_status), "trampoline_mprotect_failed");
    return false;
  }

  const long page_size = ::sysconf(_SC_PAGESIZE);
  if (page_size <= 0) {
    std::snprintf(g_runtime_status, sizeof(g_runtime_status), "invalid_page_size");
    return false;
  }
  const auto page_mask = static_cast<std::uintptr_t>(page_size - 1);
  const auto page = reinterpret_cast<void*>(
      reinterpret_cast<std::uintptr_t>(target) & ~page_mask);
  if (::mprotect(
          page,
          static_cast<std::size_t>(page_size),
          PROT_READ | PROT_WRITE | PROT_EXEC) != 0) {
    std::snprintf(
        g_runtime_status, sizeof(g_runtime_status), "hook_mprotect_failed");
    return false;
  }
  std::vector<unsigned char> patch(hook_length);
  WriteAbsoluteJump(patch.data(), hook);
  std::memcpy(target, patch.data(), patch.size());
  __builtin___clear_cache(
      reinterpret_cast<char*>(target),
      reinterpret_cast<char*>(target) + patch.size());
  if (::mprotect(
          page,
          static_cast<std::size_t>(page_size),
          PROT_READ | PROT_EXEC) != 0) {
    std::snprintf(
        g_runtime_status,
        sizeof(g_runtime_status),
        "hook_restore_protection_failed");
    return false;
  }
  g_original_game_idler_idle = reinterpret_cast<GameIdlerIdleFn>(trampoline);
  return true;
}

std::vector<std::string> SplitTabs(std::string_view line) {
  std::vector<std::string> fields;
  while (true) {
    const std::size_t separator = line.find('\t');
    fields.emplace_back(line.substr(0, separator));
    if (separator == std::string_view::npos) {
      return fields;
    }
    line.remove_prefix(separator + 1U);
  }
}

std::string SanitizeDetail(std::string detail) {
  for (char& character : detail) {
    if (character == '\t' || character == '\r' || character == '\n') {
      character = ' ';
    }
  }
  if (detail.size() > 240U) {
    detail.resize(240U);
  }
  return detail;
}

std::string BuildResponse(const RuntimeRequest& request) {
  return std::string(kProtocolVersion) + '\t' + request.request_id + '\t' +
         request.action_type + '\t' + request.result.outcome + '\t' +
         Profile().build_id + '\t' + std::to_string(request.country_id) + '\t' +
         request.target_echo + '\t' +
         SanitizeDetail(request.result.detail) + '\n';
}

std::string ImmediateResponse(
    std::string_view request_id,
    std::string_view action,
    std::string_view outcome,
    std::string_view detail) {
  return std::string(kProtocolVersion) + '\t' + std::string(request_id) + '\t' +
         std::string(action) + '\t' + std::string(outcome) + '\t' +
         Profile().build_id + "\t0\t-\t" +
         SanitizeDetail(std::string(detail)) + '\n';
}

std::string ToolManifestResponse(std::string_view request_id) {
  return std::string(kProtocolVersion) + '\t' + std::string(request_id) + '\t' +
         kDescribeToolsAction + "\tconfirmed\t" + Profile().build_id +
         "\t0\t" + BuildToolManifestJson(Profile(), &ActiveRecoveredSdk()) +
         "\truntime_tool_manifest\n";
}

void StampDecisionFrame(RuntimeRequest& request) {
  if (request.decision_batch.empty()) return;
  const auto* world = g_game->CurrentGameState();
  std::uint32_t date = 0;
  if (world && Profile().claim_war_commands.current_game_date_offset)
    std::memcpy(&date, static_cast<const unsigned char*>(world) +
        Profile().claim_war_commands.current_game_date_offset, sizeof(date));
  request.decision_frame_stable = request.decision_tick != 0 && request.decision_world != 0 &&
      reinterpret_cast<std::uintptr_t>(world) == request.decision_world && date == request.decision_date;
}

void FinishRequest(
    std::uint64_t generation,
    std::string outcome,
    std::string detail) {
  g_request_lane.Complete(generation, [&](RuntimeRequest& request) {
    request.result = {std::move(outcome), std::move(detail)};
    StampDecisionFrame(request);
    g_lane_telemetry.Ready(request.request_id);
  }, BuildResponse);
}

void FinishStateQuery(
    std::uint64_t generation,
    StateQueryResult result) {
  g_request_lane.Complete(generation, [&](RuntimeRequest& request) {
    request.target_echo = std::move(result.payload);
    request.result = {std::move(result.outcome), std::move(result.detail)};
    StampDecisionFrame(request);
    g_lane_telemetry.Ready(request.request_id);
  }, BuildResponse);
}

void FailActiveRequest(std::string detail) {
  const auto active = g_request_lane.Active();
  if (active) FinishRequest(active->generation, "failed", std::move(detail));
}

void ProcessRequest(const RuntimeRequest& request, bool run_game_update) {
  g_lane_telemetry.Enter(request.request_id);
  struct ReturnStamp {
    std::string id;
    ~ReturnStamp() { g_lane_telemetry.Returned(id); }
  } stamp{request.request_id};
  if (!MultiplayerWriteAllowed(*g_game)) {
    FinishRequest(request.generation, "rejected", MultiplayerGuardReason());
    return;
  }
  if (request.kind == RequestKind::kNativeReadGrant) {
    FinishStateQuery(request.generation, g_research_session.BindReadOnly(*g_game, ActiveRecoveredSdk(),
        request.country_id, request.read_controller, request.research_world, request.research_instance,
        reinterpret_cast<std::uintptr_t>(&g_request_lane), request.research_token, request.probe_serialized_sdk));
    return;
  }
  if (request.kind == RequestKind::kResearchSession) {
    FinishStateQuery(request.generation, g_research_session.Control(*g_game, ActiveRecoveredSdk(),
        request.research_operation, request.country_id, request.research_world,
        request.research_instance, reinterpret_cast<std::uintptr_t>(&g_request_lane),
        request.research_date, request.research_token));
    return;
  }
  if (request.kind == RequestKind::kSerializedBodyProbe) {
    FinishStateQuery(request.generation, g_research_session.InspectSerializedCommand(
        *g_game, ActiveRecoveredSdk(), request.probe_command_name, request.country_id,
        request.research_world, request.research_instance, request.research_date,
        request.research_token, request.probe_serialized_sdk, request.probe_serialized_body,
        request.probe_body_check_validity, request.probe_body_provenance, request.probe_body_provenance_sha,
        [&](std::string_view stage){ Log("body_probe request=%s stage=%.*s\n",request.request_id.c_str(),
                                        static_cast<int>(stage.size()),stage.data()); },request.probe_affordance_family));
    return;
  }
  if (request.kind == RequestKind::kNativeObjectQuery) {
    if (!request.object_queries.empty()) {
      FinishStateQuery(request.generation, g_research_session.InspectObjects(
          *g_game, ActiveRecoveredSdk(), request.object_queries, request.country_id,
          request.research_world, request.research_instance, request.research_date,
          request.research_token, request.probe_serialized_sdk, g_idle_sequence, request.object_read_only,
          request.object_response_budget, request.object_time_budget_us));
    } else FinishStateQuery(request.generation, g_research_session.InspectObject(
        *g_game, ActiveRecoveredSdk(), request.object_query, request.country_id,
        request.research_world, request.research_instance, request.research_date,
        request.research_token, request.probe_serialized_sdk, g_idle_sequence, request.object_read_only));
    return;
  }
  if (request.kind == RequestKind::kResearchSubmission) {
    std::string error;
    if (!g_research_session.AuthorizeSubmission(*g_game, request.probe_command_name,
        request.country_id, request.research_world, request.research_instance,
        request.research_date, request.research_token, error)) {
      FinishRequest(request.generation, "rejected", error);
      return;
    }
    RecoveredProbeOptions options{request.country_id, std::nullopt,
        request.probe_candidate_index, run_game_update, true, nullptr};
    options.native_movement_target=request.probe_movement_target;
    options.native_fleet_order_target=request.probe_fleet_order_target;
    std::string writer_evidence;
    options.submission_writer=&writer_evidence;
    options.transfer_validated = [&](NativeCommandBuilder& builder, std::uint32_t country,
                                     std::string_view identity, std::string& detail) {
      if (!g_research_session.AuthorizeSubmission(*g_game, request.probe_command_name,
          country, request.research_world, request.research_instance,
          request.research_date, request.research_token, detail)) return false;
      Log("research request=%s command=%s world=%llu country=%u transfer_started\n",
          request.request_id.c_str(), request.probe_command_name.c_str(),
          static_cast<unsigned long long>(request.research_world), country);
      return g_research_session.TransferValidated(*g_game, builder, country, identity, request.research_identity, detail,&writer_evidence);
    };
    FinishStateQuery(request.generation, ProbeRecoveredCommand(
        *g_game, ActiveRecoveredSdk(), request.probe_command_name, options));
    return;
  }
  if (request.kind == RequestKind::kResearchConstraint) {
    RecoveredProbeOptions options{request.country_id, std::nullopt, 0U, run_game_update,
        false, &*request.probe_constraint_candidate};
    std::string writer_evidence;
    options.submission_writer=&writer_evidence;
    options.transfer_validated = [&](NativeCommandBuilder& builder, std::uint32_t country,
                                     std::string_view, std::string& detail) {
      return g_research_session.ConstraintPermit(*g_game, builder, *request.probe_constraint_candidate,
          country, request.research_token, request.research_actor_field,
          request.research_postcondition, request.research_evidence_digest,
          request.research_operation == "post", detail,&writer_evidence);
    };
    FinishStateQuery(request.generation, ProbeRecoveredCommand(*g_game, ActiveRecoveredSdk(),
        request.probe_command_name, options));
    return;
  }
  if (request.kind == RequestKind::kInspectOpenEvents) {
    FinishStateQuery(
        request.generation,
        InspectOpenEvents(*g_game, request.country_id));
    return;
  }
  if (request.kind == RequestKind::kInspectPendingDiplomaticActions) {
    FinishStateQuery(
        request.generation,
        InspectPendingDiplomaticActions(*g_game, request.country_id));
    return;
  }
  if (request.kind == RequestKind::kValidateRecoveredCommand) {
    RecoveredProbeOptions options{
        request.probe_auto_country ? std::nullopt : std::optional{request.country_id},
        request.probe_leader_id, request.probe_candidate_index, run_game_update, request.probe_native_domain,
        request.probe_constraint_candidate ? &*request.probe_constraint_candidate : nullptr,
        {}, request.probe_serialization_roundtrip};
    options.typed_constructor_probe=request.probe_typed_constructor;
    options.typed_constructor_rva=request.probe_constructor_rva;
    options.expected_frame=request.probe_expected_frame ? &*request.probe_expected_frame : nullptr;
    options.native_movement_target=request.probe_movement_target;
    options.native_fleet_order_target=request.probe_fleet_order_target;
    FinishStateQuery(request.generation, ProbeRecoveredCommand(
        *g_game, ActiveRecoveredSdk(), request.probe_command_name, options));
    return;
  }

  const void* local_country = g_game->LocalObservedCountry();
  if (local_country == nullptr) {
    FinishRequest(request.generation, "rejected", "no_local_observed_country");
    return;
  }
  if (g_game->CountryId(local_country) != request.country_id) {
    FinishRequest(
        request.generation, "rejected", "authority_country_mismatch");
    return;
  }

  std::string actor_error;
  if (!ActorControlAllowsSubmission(*g_game,request.country_id,
      reinterpret_cast<std::uintptr_t>(g_game->CurrentGameState()),
      reinterpret_cast<std::uintptr_t>(&g_request_lane),actor_error)) {
    FinishRequest(request.generation,"rejected",actor_error);
    return;
  }
  PrepareResult prepared = request.invocation->Prepare(
      *g_game, request.country_id, local_country);
  if (prepared.status != PreparationStatus::kReady) {
    const char* outcome = prepared.status == PreparationStatus::kRejected
                              ? "rejected"
                              : "failed";
    FinishRequest(request.generation, outcome, std::move(prepared.detail));
    return;
  }
  if (prepared.command == nullptr) {
    FinishRequest(request.generation, "failed", "action_returned_null_command");
    return;
  }

  if (!g_game->PostCommand(prepared.command)) {
    g_game->DestroyCommand(prepared.command);
    FinishRequest(request.generation, "rejected", MultiplayerGuardReason());
    return;
  }
  if (!g_request_lane.UpdateActive(request.generation, [](RuntimeRequest& active) {
      active.deadline = std::chrono::steady_clock::now() + kExecutionTimeout;
      active.phase = RequestPhase::kPosted;
    })) {
    // Ownership already belongs to the engine. Never destroy or replay here.
    return;
  }
  Log(
      "request=%s action=%s country=%u target=%s posted\n",
      request.request_id.c_str(),
      request.action_type.c_str(),
      request.country_id,
      request.target_echo.c_str());
}

void ProcessPendingBeforeUpdate(bool run_game_update) {
  const auto started = std::chrono::steady_clock::now();
  std::string batch;
  std::uint64_t frame_world = 0;
  std::uint32_t frame_date = 0;
  bool processed = false;
  std::string cancel_reason = "semantic_batch_budget_not_started";
  const auto frame_matches = [&] {
    const auto* world = g_game->CurrentGameState();
    std::uint32_t date = 0;
    if (world && Profile().claim_war_commands.current_game_date_offset)
      std::memcpy(&date, static_cast<const unsigned char*>(world) +
          Profile().claim_war_commands.current_game_date_offset, sizeof(date));
    return frame_world != 0 && reinterpret_cast<std::uintptr_t>(world) == frame_world && date == frame_date;
  };
  do {
    auto request = g_request_lane.Take([&](const RuntimeRequest& queued) {
      if (processed && queued.decision_batch != batch) return false;
      return ShouldDispatchPending(run_game_update,
          queued.kind == RequestKind::kValidateRecoveredCommand || queued.kind == RequestKind::kResearchSession ||
          queued.kind == RequestKind::kResearchSubmission || queued.kind == RequestKind::kResearchConstraint ||
          queued.kind == RequestKind::kSerializedBodyProbe || queued.kind == RequestKind::kNativeObjectQuery ||
          queued.kind == RequestKind::kNativeReadGrant);
    });
    if (!request) break;
    if (!processed && !request->decision_batch.empty()) {
      batch = request->decision_batch;
      const auto* world = g_game->CurrentGameState();
      frame_world = reinterpret_cast<std::uintptr_t>(world);
      if (world && Profile().claim_war_commands.current_game_date_offset)
        std::memcpy(&frame_date, static_cast<const unsigned char*>(world) +
            Profile().claim_war_commands.current_game_date_offset, sizeof(frame_date));
    }
    processed = true;
    if (!batch.empty()) {
      request->decision_tick = g_idle_sequence;
      request->decision_world = frame_world;
      request->decision_date = frame_date;
      g_request_lane.UpdateActive(request->generation, [&](RuntimeRequest& active) {
        active.decision_tick = g_idle_sequence;
        active.decision_world = frame_world;
        active.decision_date = frame_date;
      });
    }
    g_lane_telemetry.Dequeued(request->request_id, g_idle_sequence);
    try { ProcessRequest(*request, run_game_update); }
    catch (...) { FailActiveRequest("action_prepare_exception"); }
    if (!batch.empty()) {
      const auto active = g_request_lane.Active();
      if (!active || !active->decision_frame_stable || active->result.outcome != "confirmed" ||
          active->target_echo.find("\"status\":\"call_exception\"") != std::string::npos) {
        cancel_reason = "semantic_batch_isolated_not_started";
        break;
      }
    }
    // Do not let another Post or a state mutation overtake the native dispatch
    // pass. A single native call cannot be preempted; over-budget calls end this drain.
    const bool barrier = request->kind == RequestKind::kAction || request->kind == RequestKind::kResearchSubmission ||
        (request->kind == RequestKind::kResearchConstraint && request->research_operation == "post") ||
        (request->kind == RequestKind::kResearchSession && request->research_operation != "status");
    if (barrier) break;
  } while (std::chrono::steady_clock::now() - started < kDrainBudget);
  if (!batch.empty()) {
    // A semantic decision never spills into a later physical tick. Each
    // unstarted member keeps its identity and explicit non-execution result.
    g_request_lane.CancelPending([&](const RuntimeRequest& queued) { return queued.decision_batch == batch; },
        [&](RuntimeRequest& queued) {
          queued.decision_tick = g_idle_sequence;
          queued.decision_world = frame_world;
          queued.decision_date = frame_date;
          queued.decision_frame_stable = frame_matches();
          queued.result = {"rejected", cancel_reason};
          g_lane_telemetry.Cancelled(queued.request_id);
          g_lane_telemetry.Ready(queued.request_id);
        }, BuildResponse);
  }
}

void VerifyPostedAfterUpdate() {
  const auto active = g_request_lane.Active();
  if (!active || active->phase != RequestPhase::kPosted) return;
  const RuntimeRequest& request = *active;

  const void* local_country = g_game->LocalObservedCountry();
  if (local_country != nullptr &&
      g_game->CountryId(local_country) == request.country_id) {
    const auto result = request.invocation->Verify(
        *g_game, request.country_id, local_country);
    if (result.has_value()) {
      FinishRequest(request.generation, result->outcome, result->detail);
      Log(
          "request=%s action=%s country=%u target=%s confirmed detail=%s\n",
          request.request_id.c_str(),
          request.action_type.c_str(),
          request.country_id,
          request.target_echo.c_str(),
          result->detail.c_str());
      return;
    }
  }
  if (std::chrono::steady_clock::now() >= request.deadline) {
    FinishRequest(
        request.generation,
        "pending",
        std::string(request.invocation->TimeoutDetail()));
  }
}

void GameIdlerIdleHook(void* idler, bool run_game_update) {
  if (g_inside_idle_hook || g_original_game_idler_idle == nullptr) {
    if (g_original_game_idler_idle != nullptr) {
      g_original_game_idler_idle(idler, run_game_update);
    }
    return;
  }
  g_inside_idle_hook = true;
  IdleSample sample;
  sample.enter = LaneClockNs();
  sample.sequence = g_idle_sequence = g_lane_telemetry.BeginIdle();
  sample.update = run_game_update;
  RefreshMultiplayerGuard(*g_game);
  if (MultiplayerLocked()) {
    g_request_lane.CancelPending([](const RuntimeRequest&) { return true; },
        [](RuntimeRequest& request) {
          request.result = {"rejected", MultiplayerGuardReason()};
          g_lane_telemetry.Cancelled(request.request_id);
          g_lane_telemetry.Ready(request.request_id);
        }, BuildResponse);
  }
  try {
    ProcessPendingBeforeUpdate(run_game_update);
  } catch (...) {
    FailActiveRequest("action_prepare_exception");
  }
  sample.drained = LaneClockNs();
  g_original_game_idler_idle(idler, run_game_update);
  sample.original_return = LaneClockNs();
  if (run_game_update) {
    try {
      VerifyPostedAfterUpdate();
    } catch (...) {
      FailActiveRequest("action_verify_exception");
    }
  }
  g_inside_idle_hook = false;
  sample.exit = LaneClockNs();
  g_lane_telemetry.EndIdle(sample);
}

bool SendAll(int socket, std::string_view data) {
  while (!data.empty()) {
    const ssize_t written = ::send(socket, data.data(), data.size(), MSG_NOSIGNAL);
    if (written <= 0) {
      return false;
    }
    data.remove_prefix(static_cast<std::size_t>(written));
  }
  return true;
}

std::optional<std::string> ReceiveLine(int socket) {
  std::string line;
  std::array<char, 256> buffer{};
  while (line.size() <= 65'536U) {
    const ssize_t count = ::recv(socket, buffer.data(), buffer.size(), 0);
    if (count <= 0) {
      return std::nullopt;
    }
    line.append(buffer.data(), static_cast<std::size_t>(count));
    const std::size_t newline = line.find('\n');
    if (newline != std::string::npos) {
      line.resize(newline);
      return line;
    }
  }
  return std::nullopt;
}

std::string HexResponse(std::string_view value) {
  static constexpr char hex[] = "0123456789abcdef";
  std::string encoded;
  encoded.reserve(value.size() * 2U);
  for (unsigned char byte : value) { encoded += hex[byte >> 4U]; encoded += hex[byte & 15U]; }
  return encoded;
}

std::string HandleValidationBatch(std::string_view line, const std::vector<std::string>& fields,
                                  std::vector<std::string>& written_ids) {
  constexpr std::size_t width = 12U, maximum = 16U;
  if (fields.size() <= 4U || fields[3] != "0" || !IsSemanticToken(fields[1], 96U) ||
      (fields.size()-4U) % width || (fields.size()-4U)/width > maximum || line.size() > 65536U)
    return ImmediateResponse(fields[1], fields[2], "rejected", "invalid_validation_batch");
  const auto batch = SerializedBodySha256({reinterpret_cast<const unsigned char*>(line.data()), line.size()});
  std::vector<RequestLane<RuntimeRequest>::BatchEntry> entries;
  std::optional<RecoveredProbeFrame> frame;
  for (std::size_t offset = 4U; offset < fields.size(); offset += width) {
    const auto row = std::span<const std::string>(fields).subspan(offset, width);
    const auto country = ParseUint32(row[1]);
    const bool native_domain = row[5] == "native_domain";
    const auto index = ParseUint32(row[4]);
    auto candidate = native_domain ? std::optional<RecoveredConstraintCandidate>{} :
        ParseRecoveredConstraintCandidate(row.subspan(6U));
    const auto constructor=ParseRecoveredConstructorSelection(row[5]);
    if (candidate) candidate->constructor=constructor;
    const std::array<std::string, 4> frame_fields{row[6], row[7], row[9], row[11]};
    const auto expected = ParseRecoveredProbeFrame(frame_fields);
    if (!IsSemanticToken(row[0], 96U) || row[0] == fields[1] || !country ||
        !IsSemanticToken(row[2], 96U) || row[3] != "auto" || !index ||
        *index >= (native_domain ? kNativeProducerIndexLimit : 16U) ||
        (!native_domain && ((row[5] != "constraint_plan" && !constructor) || *index != 0U || !candidate)) ||
        (native_domain && (row[8] != "-" || row[10] != "-" || *country == UINT32_MAX)) || !expected ||
        expected->expected_instance != reinterpret_cast<std::uintptr_t>(&g_request_lane))
      return ImmediateResponse(fields[1], fields[2], "rejected", "invalid_validation_batch_member");
    if (frame && (frame->expected_world != expected->expected_world || frame->expected_date != expected->expected_date ||
                  frame->sdk_fingerprint != expected->sdk_fingerprint || frame->expected_instance != expected->expected_instance))
      return ImmediateResponse(fields[1], fields[2], "rejected", "validation_batch_frame_mismatch");
    frame = expected;
    RuntimeRequest request;
    request.request_id = row[0];
    request.action_type = kValidateRecoveredCommandAction;
    request.country_id = *country;
    request.probe_auto_country = *country == UINT32_MAX;
    request.probe_command_name = row[2];
    request.kind = RequestKind::kValidateRecoveredCommand;
    request.probe_constraint_candidate = candidate;
    request.probe_expected_frame = expected;
    request.probe_native_domain = native_domain;
    request.probe_candidate_index = *index;
    request.decision_batch = batch;
    request.target_echo = row[2] + ":" + row[5];
    entries.push_back({std::move(request), std::string(line)});
  }
  const auto admitted = g_request_lane.EnqueueBatch(std::move(entries), [](const RuntimeRequest& request) {
    g_lane_telemetry.Enqueue(request.request_id, request.action_type, request.generation);
  }, [] { return MultiplayerAdmissionOpen() ? std::string{} : std::string{MultiplayerGuardReason()}; });
  if (!admitted.error.empty()) return ImmediateResponse(fields[1], fields[2],
      admitted.error == "request_id_payload_conflict" ? "conflict" : "rejected", admitted.error);
  const auto deadline = std::chrono::steady_clock::now() + kResponseTimeout;
  std::string payload = "{\"batch_id\":\"" + batch + "\",\"results\":[";
  bool first = true;
  for (const auto& ticket : admitted.tickets) {
    const auto completion = g_request_lane.Wait(ticket, std::max(std::chrono::steady_clock::duration::zero(),
        deadline - std::chrono::steady_clock::now()), [](RuntimeRequest& request) {
      request.result = {"rejected", "runtime_queue_timeout_not_started"};
      g_lane_telemetry.Cancelled(request.request_id);
      g_lane_telemetry.Ready(request.request_id);
    }, BuildResponse);
    const auto request = g_request_lane.Snapshot(ticket);
    if (!first) payload += ',';
    first = false;
    const auto response = completion.response.empty() ?
        ImmediateResponse(request.request_id, request.action_type, "pending", "runtime_response_timeout") : completion.response;
    payload += "{\"request_id\":\"" + request.request_id + "\",\"generation\":" + std::to_string(request.generation) +
        ",\"idle_sequence\":" + std::to_string(request.decision_tick) +
        ",\"world_identity\":" + std::to_string(request.decision_world) +
        ",\"game_date\":" + std::to_string(request.decision_date) +
        ",\"frame_stable\":" + (request.decision_frame_stable ? "true" : "false") +
        ",\"response_hex\":\"" + HexResponse(response) + "\"}";
    if (!completion.response.empty()) written_ids.push_back(request.request_id);
    if (payload.size() > 1024U*1024U-1024U) {
      written_ids.clear();
      return ImmediateResponse(fields[1], fields[2], "failed", "validation_batch_response_budget_cached_members");
    }
  }
  payload += "]}";
  return std::string(kProtocolVersion) + '\t' + fields[1] + '\t' + fields[2] + "\tconfirmed\t" +
      Profile().build_id + "\t0\t" + payload + "\tsemantic_validation_batch\n";
}

std::string HandleRequest(std::string_view line, std::vector<std::string>& written_ids) {
  const auto fields = SplitTabs(line);
  if (fields.size()==4U && fields[0]==kProtocolVersion && fields[2]=="inspect_multiplayer_guard" && fields[3]=="0") {
    if (!IsSemanticToken(fields[1],96U)) return ImmediateResponse("invalid",fields[2],"rejected","invalid_request_id");
    return std::string(kProtocolVersion)+'\t'+fields[1]+'\t'+fields[2]+"\tconfirmed\t"+
        Profile().build_id+"\t0\t"+MultiplayerGuardStatus()+"\tmultiplayer_guard_status\n";
  }
  if (fields.size() >= 4U && fields[0] == kProtocolVersion && fields[2] == "validate_constraint_candidates")
    return HandleValidationBatch(line, fields, written_ids);
  if (fields.size() >= 4U && fields[0] == kProtocolVersion && fields[3] == "0" &&
      (fields[2] == "inspect_runtime_lane" || fields[2] == "inspect_request_lifecycle" ||
       fields[2] == "inspect_request_result")) {
    if (!IsSemanticToken(fields[1], 96U))
      return ImmediateResponse("invalid", fields[2], "rejected", "invalid_request_id");
    std::string payload;
    if (fields[2] == "inspect_runtime_lane" && fields.size() == 6U) {
      const auto after = ParseUint32(fields[4]), limit = ParseUint32(fields[5]);
      if (after && limit && *limit > 0U && *limit <= 4096U) {
        payload = g_lane_telemetry.IdleJson(*after, *limit);
        payload.pop_back();
        payload += ",\"pending_requests\":" + std::to_string(g_request_lane.PendingCount()) +
            ",\"queue_capacity\":64,\"drain_budget_us\":8000}";
      }
    } else if (fields[2] == "inspect_request_lifecycle" && fields.size() == 5U &&
               IsSemanticToken(fields[4], 96U)) payload = g_lane_telemetry.RequestJson(fields[4]);
    else if (fields[2] == "inspect_request_result" && fields.size() == 5U && IsSemanticToken(fields[4], 96U)) {
      const auto response = g_request_lane.Result(fields[4]);
      static constexpr char hex[] = "0123456789abcdef";
      payload = "{\"cached_response_hex\":\"";
      for (unsigned char c : response) { payload += hex[c >> 4U]; payload += hex[c & 15U]; }
      payload += "\",\"lifecycle\":" + g_lane_telemetry.RequestJson(fields[4]);
      const auto recorded = g_request_lane.Recorded(fields[4]);
      if (recorded && !recorded->decision_batch.empty()) {
        payload += ",\"decision_frame\":{\"batch_id\":\"" + recorded->decision_batch +
            "\",\"request_id\":\"" + recorded->request_id + "\",\"generation\":" + std::to_string(recorded->generation) +
            ",\"idle_sequence\":" + std::to_string(recorded->decision_tick) +
            ",\"world_identity\":" + std::to_string(recorded->decision_world) +
            ",\"game_date\":" + std::to_string(recorded->decision_date) +
            ",\"frame_stable\":" + (recorded->decision_frame_stable ? "true" : "false") + '}';
      }
      payload += '}';
    }
    if (payload.empty()) return ImmediateResponse(fields[1], fields[2], "rejected", "invalid_telemetry_selector");
    return std::string(kProtocolVersion) + '\t' + fields[1] + '\t' + fields[2] +
        "\tconfirmed\t" + Profile().build_id + "\t0\t" + payload + "\tlane_telemetry\n";
  }
  if (fields.size() == 4U && fields[0] == kProtocolVersion &&
      fields[2] == kDescribeToolsAction && fields[3] == "0") {
    if (!IsSemanticToken(fields[1], 96U)) {
      return ImmediateResponse(
          fields[1], fields[2], "rejected", "invalid_request_id");
    }
    return ToolManifestResponse(fields[1]);
  }
  if (fields.size() == 4U && fields[0] == kProtocolVersion &&
      fields[2] == "describe_recovered_commands" && fields[3] == "0") {
    if (!IsSemanticToken(fields[1], 96U)) {
      return ImmediateResponse(fields[1], fields[2], "rejected", "invalid_request_id");
    }
    return std::string(kProtocolVersion) + '\t' + fields[1] + '\t' + fields[2] +
        "\tconfirmed\t" + Profile().build_id + "\t0\t" +
        DescribeRecoveredCommands(ActiveRecoveredSdk(), static_cast<std::uint32_t>(::getpid()),
            reinterpret_cast<std::uintptr_t>(&g_request_lane), g_game.get()) +
        "\trecovered_command_catalog\n";
  }
  const bool inspect_open_events =
      fields.size() == 4U && fields[0] == kProtocolVersion &&
      fields[2] == kInspectOpenEventsAction;
  const bool inspect_pending_diplomatic_actions =
      fields.size() == 4U && fields[0] == kProtocolVersion &&
      fields[2] == kInspectPendingDiplomaticActionsAction;
  const bool state_query =
      inspect_open_events || inspect_pending_diplomatic_actions;
  const bool validate_recovered_command =
      (fields.size() == 6U || fields.size() == 7U || fields.size() == 8U || fields.size() == 14U) && fields[0] == kProtocolVersion &&
      fields[2] == kValidateRecoveredCommandAction;
  const bool research_session = fields.size() == 9U && fields[2] == "research_session";
  const bool serialized_body_probe = (fields.size() == 14U || fields.size() == 15U) && fields[2] == "inspect_serialized_command";
  const bool native_object_query = (fields.size() == 14U || fields.size() == 20U) &&
      (fields[2] == "inspect_native_object" || fields[2] == "inspect_native_objects");
  const bool native_read_grant = fields.size() == 10U && fields[2] == "bind_native_read";
  const bool research_submission = fields.size() == 11U && fields[2] == "submit_recovered_command";
  const bool research_constraint = fields.size() == 18U &&
      (fields[2] == "approve_recovered_candidate" || fields[2] == "post_recovered_candidate");
  // Targetless semantic actions still carry the protocol, request, action,
  // and authority fields. Their descriptor receives an empty target span.
  if ((!state_query && fields.size() < 4U) ||
      fields[0] != kProtocolVersion) {
    return ImmediateResponse("invalid", "unknown", "rejected", "bad_request");
  }
  const std::string& request_id = fields[1];
  const std::string& action_type = fields[2];
  if (!IsSemanticToken(request_id, 96U)) {
    return ImmediateResponse(
        request_id, action_type, "rejected", "invalid_semantic_target");
  }
  const bool auto_country = validate_recovered_command &&
      (fields[3] == "auto" || fields[3] == "4294967295");
  const auto country_id = auto_country ? std::optional<std::uint32_t>{UINT32_MAX}
                                       : ParseUint32(fields[3]);
  if (!country_id.has_value()) {
    return ImmediateResponse(
        request_id, action_type, "rejected", "country_id_out_of_range");
  }
  RuntimeRequest parsed_request;
  parsed_request.request_id = request_id;
  parsed_request.action_type = action_type;
  parsed_request.country_id = *country_id;
  if (research_constraint) {
    auto candidate = ParseRecoveredConstraintCandidate(std::span<const std::string>(fields).subspan(8U, 6U));
    const auto constructor=ParseRecoveredConstructorSelection(fields[7]);
    if (candidate) candidate->constructor=constructor;
    if (!candidate || fields[5] != "auto" || fields[6] != "0" || (fields[7] != "constraint_plan" && !constructor) ||
        !IsSemanticToken(fields[4],96U) || fields[14].size() != 64U || !IsSemanticToken(fields[15],96U) ||
        !IsSemanticToken(fields[16],96U) || fields[17].size() != 64U ||
        candidate->expected_instance != reinterpret_cast<std::uintptr_t>(&g_request_lane))
      return ImmediateResponse(request_id, action_type, "rejected", "invalid_research_constraint");
    parsed_request.kind = RequestKind::kResearchConstraint;
    parsed_request.research_operation = fields[2] == "approve_recovered_candidate" ? "approve" : "post";
    parsed_request.probe_constraint_candidate = candidate;
    parsed_request.probe_command_name = fields[4];
    parsed_request.research_token = fields[14];
    parsed_request.research_actor_field = fields[15];
    parsed_request.research_postcondition = fields[16];
    parsed_request.research_evidence_digest = fields[17];
    for (std::size_t i = 4U; i < fields.size(); ++i) parsed_request.target_echo += fields[i] + ":";
  } else if (research_session || research_submission || serialized_body_probe || native_object_query || native_read_grant) {
    const auto number64 = [](const std::string& text) -> std::optional<std::uint64_t> {
      std::uint64_t value = 0U;
      const auto parsed = std::from_chars(text.data(), text.data() + text.size(), value);
      if (text.empty() || parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size()) return std::nullopt;
      return value;
    };
    const std::size_t start = research_session || serialized_body_probe || native_object_query || native_read_grant ? 5U : 6U;
    const auto world = number64(fields[start]);
    const auto instance = number64(fields[start + 1U]);
    const auto date = ParseUint32(fields[start + 2U]);
    if (!world || !instance || !date || fields[start + 3U].size() != 64U ||
        !IsSemanticToken(fields[4], 96U)) return ImmediateResponse(request_id, action_type, "rejected", "invalid_research_selector");
    parsed_request.research_world = *world;
    parsed_request.research_instance = *instance;
    parsed_request.research_date = *date;
    parsed_request.research_token = fields[start + 3U];
    parsed_request.kind = research_session ? RequestKind::kResearchSession :
        serialized_body_probe ? RequestKind::kSerializedBodyProbe :
        native_object_query ? RequestKind::kNativeObjectQuery : native_read_grant ? RequestKind::kNativeReadGrant : RequestKind::kResearchSubmission;
    parsed_request.research_operation = fields[4];
    if (native_read_grant) {
      const auto controller=ParseUint32(fields[4]);
      if (!controller || fields[9].size()!=64U) return ImmediateResponse(request_id,action_type,"rejected","invalid_native_read_grant");
      parsed_request.read_controller=*controller;
      parsed_request.probe_serialized_sdk=fields[9];
    }
    if (research_submission) {
      const auto index = ParseUint32(fields[5]);
      if (!index || *index >= kNativeProducerIndexLimit || fields[10].empty() || fields[10].size() > 512U)
        return ImmediateResponse(request_id, action_type, "rejected", "invalid_research_candidate");
      parsed_request.probe_command_name = fields[4];
      parsed_request.probe_candidate_index = *index;
      parsed_request.research_identity = fields[10];
      if (fields[10].starts_with("native_movement.")) {
        const auto end=fields[10].find(';');
        const auto target=ParseNativeMovementSelector(std::string_view(fields[10]).substr(0,end));
        if (!target || end==std::string::npos || fields[4]!="fleet_fly_to_coordinates" || *index!=0U)
          return ImmediateResponse(request_id,action_type,"rejected","invalid_native_movement_selector");
        parsed_request.probe_movement_target=target;
      }
      if (fields[10].starts_with("native_fleet_order.")) {
        const auto end=fields[10].find(';');
        const auto target=ParseNativeFleetOrderSelector(std::string_view(fields[10]).substr(0,end));
        if (!target || end==std::string::npos || fields[4]!="queue_fleet_order_command" || *index!=0U)
          return ImmediateResponse(request_id,action_type,"rejected","invalid_native_fleet_order_selector");
        parsed_request.probe_fleet_order_target=target;
      }
    }
    if (serialized_body_probe) {
      if (fields.size() == 15U && (fields[11] != "read_validate" || !IsQualifiedAffordanceFamily(fields[14])))
        return ImmediateResponse(request_id,action_type,"rejected","invalid_qualified_affordance_family");
      if (fields[9].size() != 64U || !DecodeSerializedProbeBody(fields[10]) ||
          (fields[11] != "read_only" && fields[11] != "read_validate") ||
          (fields[12] != "untrusted" && fields[12] != "captured_native_writer") ||
          (fields[12] == "untrusted" && (fields[11] != "read_validate" || fields[13] != "-")) ||
          (fields[12] == "captured_native_writer" && fields[13].size()!=64U))
        return ImmediateResponse(request_id, action_type, "rejected", "invalid_serialized_body_probe");
      parsed_request.probe_command_name = fields[4];
      parsed_request.probe_serialized_sdk = fields[9];
      parsed_request.probe_serialized_body = fields[10];
      parsed_request.probe_body_check_validity = fields[11] == "read_validate";
      parsed_request.probe_body_provenance = fields[12];
      parsed_request.probe_body_provenance_sha = fields[13];
      if (fields.size() == 15U) parsed_request.probe_affordance_family = fields[14];
    }
    if (native_object_query) {
      const auto budget = ParseUint32(fields[13]);
      if (!budget || fields[9].size() != 64U)
        return ImmediateResponse(request_id, action_type, "rejected", "invalid_native_object_selector");
      const auto mode = fields.size()==20U ? fields[14] : "hash";
      const auto paths_text = fields.size()==20U ? fields[15] : "-";
      bool frozen=true;
      if (fields.size()==20U) {
        const auto response_budget=ParseUint32(fields[16]), time_budget=ParseUint32(fields[17]);
        if (!response_budget || *response_budget<4096U || *response_budget>kNativeObjectResponseBudget ||
            !time_budget || !*time_budget || *time_budget>kNativeObjectFrozenTimeBudgetUs ||
            (*time_budget>kNativeObjectTimeBudgetUs && fields[19]!="frozen") ||
            (fields[18]!="research" && fields[18]!="read_only") || (fields[19]!="frozen" && fields[19]!="running"))
          return ImmediateResponse(request_id,action_type,"rejected","invalid_native_object_budget_or_authorization");
        parsed_request.object_response_budget=*response_budget;
        parsed_request.object_time_budget_us=*time_budget;
        parsed_request.object_read_only=fields[18]=="read_only";
        frozen=fields[19]=="frozen";
      }
      if (action_type == "inspect_native_objects") {
        auto batch = ParseNativeObjectBatch(fields[10], *budget, mode);
        if (!batch || fields[4] != "batch" || fields[11] != "serialize" || fields[12] != "-")
          return ImmediateResponse(request_id, action_type, "rejected", "invalid_native_object_batch");
        if (paths_text!="-") return ImmediateResponse(request_id,action_type,"rejected","native_object_paths_belong_to_selectors");
        for (auto& query : *batch) query.require_frozen_date=frozen;
        parsed_request.object_queries = std::move(*batch);
      } else {
        const auto reference = ParseUint32(fields[10]);
        if (!reference) return ImmediateResponse(request_id, action_type, "rejected", "invalid_native_object_selector");
        parsed_request.object_query = {fields[4], *reference, fields[11], fields[12], *budget};
        auto paths=ParseNativeObjectPaths(paths_text);
        if (!paths) return ImmediateResponse(request_id,action_type,"rejected","invalid_native_object_paths");
        parsed_request.object_query.mode=mode;
        parsed_request.object_query.paths=std::move(*paths);
        parsed_request.object_query.require_frozen_date=frozen;
        parsed_request.object_query.response_budget=parsed_request.object_response_budget;
        parsed_request.object_query.time_budget_us=parsed_request.object_time_budget_us;
        if (!ValidNativeObjectQuery(parsed_request.object_query))
          return ImmediateResponse(request_id, action_type, "rejected", "native_object_query_not_qualified");
      }
      parsed_request.probe_serialized_sdk = fields[9];
    }
    for (std::size_t i = 4U; i < fields.size(); ++i) parsed_request.target_echo += fields[i] + ":";
  } else if (validate_recovered_command) {
    const auto leader_id = fields[5] == "auto" ? std::optional<std::uint32_t>{}
                                              : ParseUint32(fields[5]);
    const auto candidate_index = fields.size() >= 7U ? ParseUint32(fields[6])
                                                     : std::optional<std::uint32_t>{0U};
    const bool roundtrip = fields.size() >= 8U && (fields[7] == "serialized_roundtrip" ||
        fields[7] == "native_roundtrip" || fields[7] == "constraint_roundtrip");
    constexpr std::string_view constructor_prefix="typed_constructor_";
    const bool constructor_probe=fields.size()==14U && fields[7].starts_with(constructor_prefix);
    std::uint32_t constructor_rva=0U;
    if (constructor_probe) {
      const auto parsed=ParseUint32(std::string_view(fields[7]).substr(constructor_prefix.size()));
      if (!parsed || *parsed==0U)
        return ImmediateResponse(request_id,action_type,"rejected","invalid_probe_selector");
      constructor_rva=*parsed;
    }
    const auto constructor=fields.size()==14U ? ParseRecoveredConstructorSelection(fields[7]) :
        std::optional<RecoveredConstructorSelection>{};
    const bool constraint_plan = fields.size() == 14U &&
        (fields[7] == "constraint_plan" || fields[7] == "constraint_roundtrip" || constructor_probe || constructor);
    auto constraint = constraint_plan
        ? ParseRecoveredConstraintCandidate(std::span<const std::string>(fields).subspan(8U))
        : std::optional<RecoveredConstraintCandidate>{};
    if (constraint) constraint->constructor=constructor;
    const auto movement_target=fields.size()==8U ? ParseNativeMovementSelector(fields[7]) :
        std::optional<std::array<std::uint32_t,2>>{};
    const auto fleet_order_target=fields.size()==8U ? ParseNativeFleetOrderSelector(fields[7]) :
        std::optional<std::array<std::uint32_t,3>>{};
    if ((fields[5] != "auto" && !leader_id) ||
        !candidate_index || *candidate_index >= (fields.size() == 8U && fields[7] == "native_domain"
            ? kNativeProducerIndexLimit : 16U) || !IsSemanticToken(fields[4], 96U) ||
        (fields.size() == 8U && fields[7] != "native_domain" && fields[7] != "native_roundtrip" &&
         fields[7] != "serialized_roundtrip" && !movement_target && !fleet_order_target) ||
        (movement_target && (fields[4]!="fleet_fly_to_coordinates" || *candidate_index!=0U || auto_country)) ||
        (fleet_order_target && (fields[4]!="queue_fleet_order_command" || *candidate_index!=0U || auto_country)) ||
        (fields.size() == 8U && fields[5] != "auto") ||
        (fields.size() == 14U && (!constraint || fields[5] != "auto" ||
         constraint->expected_instance != reinterpret_cast<std::uintptr_t>(&g_request_lane)))) {
      return ImmediateResponse(request_id, action_type, "rejected", "invalid_probe_selector");
    }
    parsed_request.kind = RequestKind::kValidateRecoveredCommand;
    parsed_request.probe_leader_id = leader_id;
    parsed_request.probe_auto_country = auto_country;
    parsed_request.probe_candidate_index = *candidate_index;
    parsed_request.probe_command_name = fields[4];
    parsed_request.probe_native_domain = fields.size() == 8U && fields[7] != "serialized_roundtrip";
    parsed_request.probe_movement_target=movement_target;
    parsed_request.probe_fleet_order_target=fleet_order_target;
    parsed_request.probe_serialization_roundtrip = roundtrip;
    parsed_request.probe_typed_constructor = constructor_probe;
    parsed_request.probe_constructor_rva = constructor_rva;
    parsed_request.probe_constraint_candidate = constraint;
    parsed_request.target_echo = fields[4] + ":" + fields[5] + ":" +
                                 std::to_string(*candidate_index);
    if (parsed_request.probe_native_domain) parsed_request.target_echo += ":native_domain";
    if (constraint) {
      for (std::size_t i = 7U; i < fields.size(); ++i) parsed_request.target_echo += ":" + fields[i];
    }
  } else if (inspect_open_events) {
    parsed_request.kind = RequestKind::kInspectOpenEvents;
    parsed_request.target_echo = "open-events";
  } else if (inspect_pending_diplomatic_actions) {
    parsed_request.kind = RequestKind::kInspectPendingDiplomaticActions;
    parsed_request.target_echo = "pending-diplomatic-actions";
  } else {
    const ActionDescriptor* descriptor = FindActionDescriptor(action_type);
    if (descriptor == nullptr || !descriptor->supported(Profile())) {
      return ImmediateResponse(
          request_id, action_type, "rejected", "unsupported_action");
    }

    std::string parse_error;
    const auto target_fields = std::span<const std::string>(fields).subspan(4U);
    std::unique_ptr<ActionInvocation> parsed =
        descriptor->parse(target_fields, parse_error);
    if (parsed == nullptr) {
      return ImmediateResponse(
          request_id,
          action_type,
          "rejected",
          parse_error.empty() ? "invalid_semantic_target" : parse_error);
    }
    const std::string target_echo = parsed->TargetEcho();
    if (parsed->action_type() != descriptor->action_type ||
        !IsSemanticToken(target_echo, 160U)) {
      return ImmediateResponse(
          request_id,
          action_type,
          "failed",
          "action_handler_contract_violation");
    }
    parsed_request.target_echo = target_echo;
    parsed_request.invocation =
        std::shared_ptr<ActionInvocation>(std::move(parsed));
  }
  // Bind the entire validated wire request, including selector mode, SDK,
  // instance and authorization. The response echo may later become state JSON.
  const std::string fingerprint(line);
  const bool research_effect = parsed_request.kind == RequestKind::kAction ||
      parsed_request.kind == RequestKind::kResearchSubmission ||
      parsed_request.kind == RequestKind::kResearchConstraint ||
      parsed_request.kind == RequestKind::kSerializedBodyProbe ||
      (parsed_request.kind == RequestKind::kResearchSession &&
       (parsed_request.research_operation == "pause" || parsed_request.research_operation == "resume" ||
        parsed_request.research_operation == "bind"));

  const auto admission = g_request_lane.Enqueue(std::move(parsed_request), fingerprint, research_effect,
      [](const RuntimeRequest& request) {
        g_lane_telemetry.Enqueue(request.request_id, request.action_type, request.generation);
      }, [] { return MultiplayerAdmissionOpen() ? std::string{} : std::string{MultiplayerGuardReason()}; });
  if (!admission.ticket) return ImmediateResponse(request_id, action_type,
      admission.error == "request_id_payload_conflict" ? "conflict" : "rejected", admission.error);
  const auto completion = g_request_lane.Wait(admission.ticket, kResponseTimeout,
      [](RuntimeRequest& request) {
        request.result = {"rejected", "runtime_queue_timeout_not_started"};
        g_lane_telemetry.Cancelled(request.request_id);
        g_lane_telemetry.Ready(request.request_id);
      }, BuildResponse);
  if (!completion.response.empty()) written_ids.push_back(request_id);
  return completion.response.empty() ?
      ImmediateResponse(request_id, action_type, "pending", "runtime_response_timeout") : completion.response;
}

void SocketServer() {
  const char* configured = std::getenv("IAG_NATIVE_RUNTIME_SOCKET");
  const std::string path = configured != nullptr && configured[0] == '/'
                               ? configured
                               : kDefaultSocketPath;
  sockaddr_un address{};
  if (path.size() >= sizeof(address.sun_path)) {
    Log("socket path too long: %s\n", path.c_str());
    return;
  }
  const int server = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
  if (server < 0) {
    Log("socket creation failed\n");
    return;
  }
  ::unlink(path.c_str());
  address.sun_family = AF_UNIX;
  std::memcpy(address.sun_path, path.c_str(), path.size() + 1U);
  if (::bind(server, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0 ||
      ::chmod(path.c_str(), 0600) != 0 || ::listen(server, 32) != 0) {
    Log("socket bind/listen failed: %s\n", path.c_str());
    ::close(server);
    return;
  }
  Log(
      "runtime ready socket=%s build_id=%s hook=CGameIdler::Idle\n",
      path.c_str(),
      Profile().build_id);
  while (true) {
    const int client = ::accept4(server, nullptr, nullptr, SOCK_CLOEXEC);
    if (client < 0) {
      continue;
    }
    if (g_connections.fetch_add(1) >= 16U) {
      --g_connections;
      ::close(client);
      continue;
    }
    const timeval timeout{25, 0};
    ::setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    ::setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
    try {
      std::thread([client] {
        try {
          const auto line = ReceiveLine(client);
          std::vector<std::string> written_ids;
          const auto response = line ? HandleRequest(*line, written_ids) :
              ImmediateResponse("invalid", "unknown", "rejected", "request_read_failed");
          const auto reply_fields = SplitTabs(response);
          if (SendAll(client, response) && line && reply_fields.size() >= 4U &&
              reply_fields[3] != "pending" && reply_fields[3] != "busy" && reply_fields[3] != "conflict") {
            // IDs are collected only from the completed tickets included in
            // this response, never from an arbitrary echoed diagnostic ID.
            for (const auto& id : written_ids) g_lane_telemetry.Written(id);
          }
        } catch (...) { Log("socket request handler exception\n"); }
        ::close(client);
        --g_connections;
      }).detach();
    } catch (...) {
      ::close(client);
      --g_connections;
    }
  }
}

void InitializeRuntime() {
  std::string descriptor_error;
  if (!ValidateActionDescriptors(descriptor_error)) {
    std::snprintf(
        g_runtime_status,
        sizeof(g_runtime_status),
        "action_registry_invalid:%s",
        descriptor_error.c_str());
    Log("runtime rejected: %s\n", g_runtime_status);
    return;
  }
  if (!VerifyExecutable()) {
    Log("runtime rejected: %s\n", g_runtime_status);
    return;
  }
  if (!InstallMultiplayerGuard(*g_game)) {
    std::snprintf(g_runtime_status,sizeof(g_runtime_status),"%s",MultiplayerGuardReason());
    Log("runtime multiplayer guard failed: %s\n",g_runtime_status);
    return;
  }
  if (!InstallGameIdlerIdleHook(reinterpret_cast<void*>(&GameIdlerIdleHook))) {
    Log("runtime hook failed: %s\n", g_runtime_status);
    return;
  }
  if (!InstallActorControl(*g_game)) {
    std::snprintf(g_runtime_status,sizeof(g_runtime_status),"actor_control_install_failed");
    Log("runtime actor control installation failed\n");
    return;
  }
  std::snprintf(g_runtime_status, sizeof(g_runtime_status), "ready");
  std::thread(SocketServer).detach();
}

}  // namespace

const char* RuntimeStatus() noexcept { return g_runtime_status; }

int HeadlessPause(bool paused) noexcept {
  struct Call { bool paused; bool posted = false; } call{paused};
  const int outcome = GuardedEngineCall([](void* opaque) {
    auto& call = *static_cast<Call*>(opaque);
    if (g_game) call.posted = SetHeadlessPause(*g_game, ActiveRecoveredSdk(), call.paused);
  }, &call, 0);
  return outcome == 1 ? (call.posted ? 1 : 0) : outcome;
}

void Initialize() { InitializeRuntime(); }

}  // namespace iag::native_runtime

extern "C" __attribute__((visibility("default"))) const char*
iag_native_runtime_status() {
  return iag::native_runtime::RuntimeStatus();
}

extern "C" __attribute__((visibility("default"))) int
iag_headless_set_pause(bool paused) {
  return iag::native_runtime::HeadlessPause(paused);
}

__attribute__((constructor)) static void IagNativeRuntimeInitialize() {
  iag::native_runtime::Initialize();
}
