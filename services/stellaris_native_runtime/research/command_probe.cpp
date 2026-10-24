#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cxxabi.h>
#include <dlfcn.h>
#include <elf.h>
#include <errno.h>
#include <execinfo.h>
#include <fcntl.h>
#include <link.h>
#include <limits>
#include <limits.h>
#include <initializer_list>
#include <pthread.h>
#include <string>
#include <string_view>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <typeinfo>
#include <unistd.h>

#include "rotating_probe_log.h"
#include "../include/iag_native_runtime/command_body_scope.h"

#if defined(IAG_COMMAND_PROBE_4_5_2)
#if defined(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER)
#include IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER
#else
#include "../versions/generated/stellaris_4_5_2_linux_sdk.hpp"
#endif
#endif

namespace {

#if defined(IAG_COMMAND_PROBE_4_5_2)
constexpr char kExpectedBuildId[] = "121ecb516cbc5f1d39917fbcc36620534384e2c2";
constexpr char kDefaultLogPath[] = "/tmp/ogas-command-probe-4-5-2.jsonl";
constexpr char kSchema[] = "iag.stellaris.command_probe.v4";
constexpr std::uintptr_t kSessionPostOffset = 0x3ca7880;
constexpr std::uintptr_t kDispatchOrderOffset = 0x3d4d660;
constexpr std::uintptr_t kExecuteSyncOffset = 0x3ca891d;
constexpr std::uintptr_t kTurnTickCommandVtableOffset = 0x5212d18;
constexpr std::uintptr_t kAddBuildableToQueueCommandVptrOffset = 0x5261f80;
constexpr std::uintptr_t kOrdinaryBuildableBuildingVptrOffset = 0x5216908;
constexpr std::size_t kOrdinaryBuildableBuildingSize = 0x20;
constexpr std::uintptr_t kCreateCommandBytesOffset = 0x3c9fe00;
constexpr std::uintptr_t kDummyServerCreateReturnOffset = 0x3d525c2;
constexpr std::uintptr_t kUpdateCloneReturnOffset = 0x3d52427;
constexpr std::uintptr_t kProcessSyncOffset = 0x3ca8300;
constexpr std::uintptr_t kDispatcherValidReturnOffset = 0x3ca841f;
constexpr std::array<unsigned char, 8> kUpdateCloneReturnPrefix = {
    0x48,0x89,0x44,0x24,0x08,0x8b,0x4b,0x18};
constexpr std::array<unsigned char, 9> kUpdateCloneCallPrefix = {
    0x48,0x8b,0x03,0x48,0x89,0xdf,0xff,0x50,0x68};
constexpr std::array<unsigned char, 5> kProcessSyncPrefix = {0x55,0x41,0x57,0x41,0x56};
constexpr std::array<unsigned char, 8> kDispatcherValidReturnPrefix = {
    0x84,0xc0,0x0f,0x84,0x89,0x00,0x00,0x00};
constexpr std::size_t kCreateCommandBytesHookLength = 6;
constexpr std::array<unsigned char, 16> kCreateCommandBytesPrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x53, 0x48, 0x81,
    0xec, 0xa8, 0x05, 0x00, 0x00, 0x89, 0xf2, 0x48};
constexpr std::size_t kSerializedBodyCapacity = 2560;
#else
constexpr char kExpectedBuildId[] =
    "c6969e60fd81d738948222a94c0b5a0841abbffc";
constexpr char kDefaultLogPath[] = "/tmp/iag-stellaris-command-probe.jsonl";
constexpr char kSchema[] = "iag.stellaris.command_probe.v3";

// Stellaris 4.4.6 (fdde), ELF build-id c6969e60... . Offsets are relative
// to the main executable module base and are guarded by instruction prefixes.
constexpr std::uintptr_t kSessionPostOffset = 0x38250d0;
constexpr std::uintptr_t kDispatchOrderOffset = 0x38c8c80;
constexpr std::uintptr_t kExecuteSyncOffset = 0x3826178;
constexpr std::uintptr_t kTurnTickCommandVtableOffset = 0x42c7228;
#endif
constexpr std::size_t kSessionPostHookLength = 6;
constexpr std::size_t kDispatchOrderHookLength = 5;
constexpr std::size_t kExecuteSyncHookLength = 7;
constexpr std::size_t kAbsoluteJumpLength = 14;
constexpr std::size_t kRelativeJumpLength = 5;
constexpr std::size_t kCommonHeaderSize = 0x1c;
constexpr std::size_t kKnownPayloadCapacity = 0x60;
// COfferTradeDealAction is the largest currently mapped nested diplomatic
// action. Keeping the record below PIPE_BUF preserves the probe's atomic
// writer hand-off while allowing one complete action object per record.
constexpr std::size_t kKnownNestedPayloadCapacity = 0x2a0;
constexpr std::size_t kRelatedIdCapacity = 16;
constexpr std::size_t kStackCapacity = 14;
constexpr std::size_t kVtableMethodCapacity = 8;
constexpr std::size_t kSeenCapacity = 4096;

// Object vptr offsets (the exported vtable symbol plus the Itanium ABI's two
// header entries) for the exact build guarded below. Full objects are copied
// only when their size is recovered; selected larger objects may expose a
// separately labelled, statically recovered prefix. Unknown commands continue
// to expose only the common CCommand header.
constexpr std::uintptr_t kFleetFlyCommandVptrOffset = 0x42f63a8;
constexpr std::uintptr_t kFleetCancelOrdersCommandVptrOffset = 0x42f6480;
constexpr std::uintptr_t kFleetCancelOrderCommandVptrOffset = 0x42f6558;
constexpr std::uintptr_t kFleetOrbitCommandVptrOffset = 0x42f6630;
constexpr std::uintptr_t kFleetUpgradeCommandVptrOffset = 0x42f67e0;
constexpr std::uintptr_t kSendFleetCommandVptrOffset = 0x42f6990;
constexpr std::uintptr_t kFleetEmergencyFtlCommandVptrOffset = 0x42f7128;
constexpr std::uintptr_t kMergeFleetsCommandVptrOffset = 0x42f73b0;
constexpr std::uintptr_t kQueueFleetCommandVptrOffset = 0x42f77e8;
constexpr std::uintptr_t kQueueFleetsCommandVptrOffset = 0x42f78c0;
constexpr std::uintptr_t kFollowFleetCommandVptrOffset = 0x42f7dd0;

// Non-fleet command layouts selected from the long-running human_ai capture.
// The market and diplomacy wrappers are copied in full. Event selection owns
// an embedded CEventScope, so only its statically recovered scalar prefix is
// copied; the full object size is still reported separately.
constexpr std::uintptr_t kAiPrepareWarCommandVptrOffset = 0x42ee3a0;
constexpr std::uintptr_t kAddSystemClaimCommandVptrOffset = 0x42efb40;
constexpr std::uintptr_t kRemoveSystemClaimCommandVptrOffset = 0x42efc18;
constexpr std::uintptr_t kDiploActionProposeCommandVptrOffset = 0x42f32e0;
constexpr std::uintptr_t kDiploActionRespondCommandVptrOffset = 0x42f33b8;
constexpr std::uintptr_t kDiploActionVoteCommandVptrOffset = 0x42f3490;
constexpr std::uintptr_t kDiploActionSetDefenderWarGoalCommandVptrOffset =
    0x42f3568;
constexpr std::uintptr_t kSelectEventOptionCommandVptrOffset = 0x437a6c0;
constexpr std::uintptr_t kExecuteEventAfterCommandVptrOffset = 0x437a798;
constexpr std::uintptr_t kSetSituationApproachCommandVptrOffset = 0x42f0560;
constexpr std::uintptr_t kMarketBuyResourceCommandVptrOffset = 0x47a2c90;
constexpr std::uintptr_t kMarketSellResourceCommandVptrOffset = 0x47a2d68;

constexpr std::uintptr_t kReturnOrderVptrOffset = 0x43b2510;
constexpr std::uintptr_t kMoveOrderVptrOffset = 0x43cec30;
constexpr std::uintptr_t kOrbitOrderVptrOffset = 0x43ceda0;
constexpr std::uintptr_t kFollowOrderVptrOffset = 0x43cfc00;
constexpr std::uintptr_t kMergeOrderVptrOffset = 0x43cfee0;
constexpr std::uintptr_t kRepairOrderVptrOffset = 0x43cf7b0;
constexpr std::uintptr_t kJumpDriveOrderVptrOffset = 0x43d1b38;
constexpr std::uintptr_t kDeclareWarActionVptrOffset = 0x438f7e8;
constexpr std::uintptr_t kOfferPeaceActionVptrOffset = 0x438f9a0;
constexpr std::uintptr_t kInviteToFederationActionVptrOffset = 0x438fec8;
constexpr std::uintptr_t kFormDefensivePactActionVptrOffset = 0x4390ff8;
constexpr std::uintptr_t kFormCommercialPactActionVptrOffset = 0x43916d8;
constexpr std::uintptr_t kBreakCommercialPactActionVptrOffset = 0x4391890;
constexpr std::uintptr_t kFormResearchAgreementActionVptrOffset = 0x4391a48;
constexpr std::uintptr_t kFormMigrationPactActionVptrOffset = 0x4391db8;
constexpr std::uintptr_t kBreakMigrationPactActionVptrOffset = 0x4391f70;
constexpr std::uintptr_t kMakeRivalActionVptrOffset = 0x4392ee8;
constexpr std::uintptr_t kInsultActionVptrOffset = 0x4393258;
constexpr std::uintptr_t kCloseBordersActionVptrOffset = 0x4393410;
constexpr std::uintptr_t kOpenBordersActionVptrOffset = 0x43935c8;
constexpr std::uintptr_t kCreateEmbassyActionVptrOffset = 0x4393ca8;
constexpr std::uintptr_t kOfferTradeDealActionVptrOffset = 0x4395f98;
constexpr std::uintptr_t kDemandSubjugationActionVptrOffset = 0x4398928;

constexpr std::array<unsigned char, kSessionPostHookLength>
    kSessionPostPrefix = {
        0x41, 0x56, 0x53, 0x50, 0x31, 0xc0,
};
constexpr std::array<unsigned char, kDispatchOrderHookLength>
    kDispatchOrderPrefix = {
        0x41, 0x57, 0x41, 0x56, 0x53,
};
constexpr std::array<unsigned char, kExecuteSyncHookLength>
    kExecuteSyncPrefix = {
        0x49, 0x8b, 0x04, 0x24, 0x4c, 0x89, 0xe7,
};

using SessionPostFn = bool (*)(void*, void*);
using DispatchOrderFn = void (*)(void*, void*);

enum class Phase : std::uint8_t {
  kSessionPost = 1,
  kDispatchOrder = 2,
  kExecuteSync = 3,
  kSessionAccepted = 4,
  kSessionRejected = 5,
  kSerializedBody = 6,
  kReaderConstructed = 7,
  kUpdateClone = 8,
  kDispatchPassBegin = 9,
  kDispatcherValid = 10,
};

struct ProbeEvent {
  std::uintptr_t world = 0;
  std::uint32_t game_date = 0;
  std::uint64_t sequence = 0;
  std::uint64_t monotonic_ns = 0;
  std::uint64_t realtime_ns = 0;
  std::uint64_t thread_id = 0;
  std::uint64_t dropped_before = 0;
  std::uintptr_t command = 0;
  std::uintptr_t vtable = 0;
  std::uintptr_t type_info = 0;
  std::uintptr_t caller = 0;
  std::uint32_t serial = 0;
  std::uint32_t recipient_address = 0;
  std::uint16_t recipient_port = 0;
  std::uint16_t field_12_u16 = 0;
  std::uint32_t field_18_u32 = 0;
  std::uint8_t field_14_u8 = 0;
  std::uint8_t field_15_u8 = 0;
  std::uint8_t field_16_u8 = 0;
  std::uint8_t field_17_u8 = 0;
  Phase phase = Phase::kSessionPost;
  std::uint8_t stack_depth = 0;
  std::uint16_t known_command_object_size = 0;
  std::uint16_t known_command_size = 0;
  std::uint16_t known_nested_object_size = 0;
  std::uint16_t known_nested_size = 0;
  std::uint8_t related_id_count = 0;
  std::uint8_t known_nested_complete = 0;
  std::uint8_t command_vtable_fingerprint_included = 0;
  std::uint8_t nested_vtable_fingerprint_included = 0;
  std::uintptr_t nested_object = 0;
  std::uintptr_t nested_vtable = 0;
  std::uintptr_t nested_type_info = 0;
  std::array<unsigned char, kCommonHeaderSize> common_header{};
  std::array<unsigned char, kKnownPayloadCapacity> known_command_payload{};
  std::array<unsigned char, kKnownNestedPayloadCapacity> known_nested_payload{};
  std::array<std::uint32_t, kRelatedIdCapacity> related_ids{};
  std::array<std::uintptr_t, kStackCapacity> stack{};
  std::array<std::uintptr_t, kVtableMethodCapacity> command_vtable_methods{};
  std::array<std::uintptr_t, kVtableMethodCapacity> nested_vtable_methods{};
#if defined(IAG_COMMAND_PROBE_4_5_2)
  std::uint32_t serialized_body_size = 0;
  std::uint32_t serialized_body_token = 0;
  std::uint16_t serialized_body_copied = 0;
  std::uintptr_t serialized_source_command = 0;
  std::array<unsigned char, kSerializedBodyCapacity> serialized_body{};
#endif
};

static_assert(sizeof(ProbeEvent) <= PIPE_BUF);
#if defined(IAG_COMMAND_PROBE_4_5_2)
static_assert(sizeof(ProbeEvent) == 3840U);  // Reuse body-only fields; do not enlarge the pipe record.
#endif

struct KnownLayout {
  std::size_t object_size = 0;
  std::size_t capture_size = 0;
  std::size_t nested_pointer_offset = 0;
  std::size_t fleet_array_offset = 0;
};

struct MainModuleIdentity {
  std::uintptr_t base = 0;
  std::uintptr_t end = 0;
  std::string build_id;
};

struct HookPatch {
  unsigned char* target = nullptr;
  void* trampoline = nullptr;
  void* relay = nullptr;
  std::size_t length = 0;
  std::array<unsigned char, 32> original{};
  bool applied = false;
};

std::uintptr_t g_module_base = 0;
std::uintptr_t g_module_end = 0;
SessionPostFn g_original_session_post = nullptr;
DispatchOrderFn g_original_dispatch_order = nullptr;
HookPatch g_session_post_patch;
HookPatch g_dispatch_order_patch;
HookPatch g_execute_sync_patch;
#if defined(IAG_COMMAND_PROBE_4_5_2)
using CreateCommandBytesFn = void* (*)(const unsigned char*, unsigned int);
CreateCommandBytesFn g_original_create_command_bytes = nullptr;
HookPatch g_create_command_bytes_patch;
HookPatch g_update_clone_patch;
HookPatch g_dispatcher_valid_patch;
HookPatch g_process_sync_patch;
using ProcessSyncFn = void (*)(void*);
ProcessSyncFn g_original_process_sync = nullptr;
bool g_body_capture_enabled = false;
thread_local void* g_command_being_posted = nullptr;
thread_local std::uint64_t g_sync_pass_serial = 0;
thread_local std::uint64_t g_active_sync_pass = 0;
thread_local bool g_pending_clone_pass = false;
#endif
std::array<std::atomic<std::uintptr_t>, kSeenCapacity> g_seen_vtables{};
std::array<std::atomic<std::uintptr_t>, kSeenCapacity> g_seen_nested_vtables{};
std::atomic<std::uint64_t> g_sequence{0};
std::atomic<std::uint64_t> g_dropped{0};
int g_event_read_fd = -1;
int g_event_write_fd = -1;
std::atomic<bool> g_capture_enabled{true};
std::atomic<std::uint64_t> g_captured_total{0};
std::atomic<std::uint64_t> g_drop_total{0};
std::atomic<std::uint64_t> g_writer_drop_total{0};
iag::stellaris::research::RotatingProbeLog g_event_log;
char g_probe_status[256] = "not_initialized";
thread_local bool g_inside_session_post = false;
thread_local bool g_inside_dispatch_order = false;

std::size_t Align4(std::size_t value) {
  return (value + 3U) & ~std::size_t{3U};
}

int ReadMainModuleIdentity(dl_phdr_info* info, std::size_t, void* opaque) {
  if (info->dlpi_name != nullptr && info->dlpi_name[0] != '\0') {
    return 0;
  }
  auto* identity = static_cast<MainModuleIdentity*>(opaque);
  identity->base = static_cast<std::uintptr_t>(info->dlpi_addr);
  for (ElfW(Half) index = 0; index < info->dlpi_phnum; ++index) {
    const auto& header = info->dlpi_phdr[index];
    if (header.p_type == PT_LOAD) {
      const auto end = identity->base + header.p_vaddr + header.p_memsz;
      if (end > identity->end) {
        identity->end = end;
      }
    }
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
      }
      cursor += name_size + description_size;
    }
  }
  return 1;
}

template <std::size_t Size>
bool HasPrefix(std::uintptr_t address,
               const std::array<unsigned char, Size>& expected) {
  return std::memcmp(
             reinterpret_cast<const void*>(address), expected.data(), Size) == 0;
}

void WriteAbsoluteJump(unsigned char* destination, const void* target) {
  destination[0] = 0xff;
  destination[1] = 0x25;
  std::memset(destination + 2, 0, 4);
  const auto value = reinterpret_cast<std::uintptr_t>(target);
  std::memcpy(destination + 6, &value, sizeof(value));
}

bool PrepareHook(HookPatch* patch, std::uintptr_t address, std::size_t length) {
  if (length < kRelativeJumpLength || length > patch->original.size()) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "invalid_hook_length");
    return false;
  }
  patch->target = reinterpret_cast<unsigned char*>(address);
  patch->length = length;
  std::memcpy(patch->original.data(), patch->target, length);
  const std::size_t trampoline_size = length + kAbsoluteJumpLength;
  patch->trampoline = ::mmap(
      nullptr,
      trampoline_size,
      PROT_READ | PROT_WRITE | PROT_EXEC,
      MAP_PRIVATE | MAP_ANONYMOUS,
      -1,
      0);
  if (patch->trampoline == MAP_FAILED) {
    patch->trampoline = nullptr;
    std::snprintf(g_probe_status, sizeof(g_probe_status), "trampoline_mmap_failed");
    return false;
  }
  std::memcpy(patch->trampoline, patch->target, length);
  WriteAbsoluteJump(
      static_cast<unsigned char*>(patch->trampoline) + length,
      patch->target + length);
  __builtin___clear_cache(
      static_cast<char*>(patch->trampoline),
      static_cast<char*>(patch->trampoline) + trampoline_size);
  if (::mprotect(patch->trampoline, trampoline_size, PROT_READ | PROT_EXEC) != 0) {
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "trampoline_mprotect_failed");
    return false;
  }
  return true;
}

bool SetTargetProtection(const HookPatch& patch, int protection) {
  const long page_size = ::sysconf(_SC_PAGESIZE);
  if (page_size <= 0) {
    return false;
  }
  const auto page_mask = static_cast<std::uintptr_t>(page_size - 1);
  const auto first_page =
      reinterpret_cast<std::uintptr_t>(patch.target) & ~page_mask;
  const auto last_byte = reinterpret_cast<std::uintptr_t>(patch.target) +
                         patch.length - 1U;
  const auto last_page = last_byte & ~page_mask;
  const auto size = static_cast<std::size_t>(last_page - first_page) +
                    static_cast<std::size_t>(page_size);
  return ::mprotect(reinterpret_cast<void*>(first_page), size, protection) == 0;
}

void* AllocateRelayNear(std::uintptr_t target, std::size_t size) {
#if defined(IAG_COMMAND_PROBE_4_5_2)
  // The 4.5.2 executable is PIE. MAP_32BIT is not within rel32 reach of it.
  // Never replace an existing mapping, including executable/game allocations.
  constexpr std::uintptr_t step = 0x1000000U;
  const auto page = target & ~std::uintptr_t{0xfffU};
  for (std::uintptr_t distance = step; distance <= 0x70000000U; distance += step) {
    for (const bool above : {false, true}) {
      const auto address = above ? page + distance : page - distance;
      void* memory = ::mmap(reinterpret_cast<void*>(address), size,
          PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
      if (memory != MAP_FAILED) return memory;
    }
  }
  return MAP_FAILED;
#else
  (void)target;
  return ::mmap(nullptr, size, PROT_READ | PROT_WRITE,
      MAP_PRIVATE | MAP_ANONYMOUS | MAP_32BIT, -1, 0);
#endif
}

bool ApplyHook(HookPatch* patch, void* hook) {
  patch->relay = AllocateRelayNear(reinterpret_cast<std::uintptr_t>(patch->target),
      kAbsoluteJumpLength);
  if (patch->relay == MAP_FAILED) {
    patch->relay = nullptr;
    std::snprintf(g_probe_status, sizeof(g_probe_status), "relay_mmap_failed");
    return false;
  }
  const auto relative_distance =
      reinterpret_cast<std::intptr_t>(patch->relay) -
      (reinterpret_cast<std::intptr_t>(patch->target) +
       static_cast<std::intptr_t>(kRelativeJumpLength));
  if (relative_distance < std::numeric_limits<std::int32_t>::min() ||
      relative_distance > std::numeric_limits<std::int32_t>::max()) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "relay_out_of_range");
    return false;
  }
  WriteAbsoluteJump(static_cast<unsigned char*>(patch->relay), hook);
  __builtin___clear_cache(
      static_cast<char*>(patch->relay),
      static_cast<char*>(patch->relay) + kAbsoluteJumpLength);
  if (::mprotect(patch->relay, kAbsoluteJumpLength, PROT_READ | PROT_EXEC) != 0) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "relay_mprotect_failed");
    return false;
  }
  if (!SetTargetProtection(*patch, PROT_READ | PROT_WRITE | PROT_EXEC)) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "hook_mprotect_failed");
    return false;
  }
  std::array<unsigned char, 32> bytes{};
  bytes.fill(0x90);
  bytes[0] = 0xe9;
  const auto encoded_distance = static_cast<std::int32_t>(relative_distance);
  std::memcpy(bytes.data() + 1, &encoded_distance, sizeof(encoded_distance));
  std::memcpy(patch->target, bytes.data(), patch->length);
  __builtin___clear_cache(
      reinterpret_cast<char*>(patch->target),
      reinterpret_cast<char*>(patch->target) + patch->length);
  patch->applied = true;
  if (!SetTargetProtection(*patch, PROT_READ | PROT_EXEC)) {
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "hook_restore_protection_failed");
    return false;
  }
  return true;
}

void RestoreHook(HookPatch* patch) {
  if (!patch->applied ||
      !SetTargetProtection(*patch, PROT_READ | PROT_WRITE | PROT_EXEC)) {
    return;
  }
  std::memcpy(patch->target, patch->original.data(), patch->length);
  __builtin___clear_cache(
      reinterpret_cast<char*>(patch->target),
      reinterpret_cast<char*>(patch->target) + patch->length);
  (void)SetTargetProtection(*patch, PROT_READ | PROT_EXEC);
  patch->applied = false;
}

std::uint64_t ClockNanoseconds(clockid_t clock) {
  timespec value{};
  if (::clock_gettime(clock, &value) != 0) {
    return 0;
  }
  return static_cast<std::uint64_t>(value.tv_sec) * 1000000000ULL +
         static_cast<std::uint64_t>(value.tv_nsec);
}

bool ClaimFirstVtable(
    std::uintptr_t vtable,
    std::array<std::atomic<std::uintptr_t>, kSeenCapacity>& seen_vtables) {
  std::size_t slot = (vtable >> 4U) % kSeenCapacity;
  for (std::size_t probe = 0; probe < 32; ++probe) {
    auto& entry = seen_vtables[(slot + probe) % kSeenCapacity];
    std::uintptr_t observed = entry.load(std::memory_order_relaxed);
    if (observed == vtable) {
      return false;
    }
    if (observed == 0 && entry.compare_exchange_strong(
                             observed, vtable, std::memory_order_relaxed)) {
      return true;
    }
  }
  return false;
}

KnownLayout CommandLayout(std::uintptr_t vptr_offset) {
#if defined(IAG_COMMAND_PROBE_4_5_2)
  if (vptr_offset == kAddBuildableToQueueCommandVptrOffset) {
    // The owning Buildable is captured separately only after its runtime
    // vtable proves the ordinary-new subtype. Its object is fully bounded at
    // 0x20 bytes; other buildable subtypes remain deliberately unsupported.
    return {.object_size = 0x30,
            .capture_size = 0x30,
            .nested_pointer_offset = 0x20};
  }
  for (const auto& command : iag::native_runtime::generated::kCommands) {
    if (command.vtable_rva != vptr_offset || command.factory_rva == 0U ||
        command.size < kCommonHeaderSize || command.size > 65535U) continue;
    // Capture inline object bytes only. No owning pointer/container is followed
    // using an old-build offset. Truncation is explicit in the two size fields.
    return {.object_size = command.size,
            .capture_size = command.size < kKnownPayloadCapacity ? command.size : kKnownPayloadCapacity};
  }
  return {};
#else
  switch (vptr_offset) {
    case kFleetFlyCommandVptrOffset:
    case kSendFleetCommandVptrOffset:
      return {.object_size = 0x50, .capture_size = 0x50};
    case kFleetCancelOrdersCommandVptrOffset:
      return {
          .object_size = 0x38,
          .capture_size = 0x38,
          .fleet_array_offset = 0x20,
      };
    case kFleetCancelOrderCommandVptrOffset:
    case kFollowFleetCommandVptrOffset:
      return {.object_size = 0x28, .capture_size = 0x28};
    case kFleetEmergencyFtlCommandVptrOffset:
      return {.object_size = 0x20, .capture_size = 0x20};
    case kFleetOrbitCommandVptrOffset:
      return {.object_size = 0x40, .capture_size = 0x40};
    case kFleetUpgradeCommandVptrOffset:
      return {.object_size = 0x30, .capture_size = 0x30};
    case kMergeFleetsCommandVptrOffset:
      return {
          .object_size = 0x40,
          .capture_size = 0x40,
          .fleet_array_offset = 0x20,
      };
    case kQueueFleetCommandVptrOffset:
      return {
          .object_size = 0x30,
          .capture_size = 0x30,
          .nested_pointer_offset = 0x28,
      };
    case kQueueFleetsCommandVptrOffset:
      return {
          .object_size = 0x48,
          .capture_size = 0x48,
          .nested_pointer_offset = 0x40,
          .fleet_array_offset = 0x20,
      };
    case kMarketBuyResourceCommandVptrOffset:
    case kMarketSellResourceCommandVptrOffset:
      return {.object_size = 0x40, .capture_size = 0x40};
    case kSelectEventOptionCommandVptrOffset:
      return {.object_size = 0x1a0, .capture_size = 0x30};
    case kExecuteEventAfterCommandVptrOffset:
      return {.object_size = 0x198, .capture_size = 0x28};
    case kSetSituationApproachCommandVptrOffset:
      return {.object_size = 0x50, .capture_size = 0x50};
    case kAiPrepareWarCommandVptrOffset:
      return {.object_size = 0x48, .capture_size = 0x48};
    case kAddSystemClaimCommandVptrOffset:
      return {.object_size = 0x30, .capture_size = 0x30};
    case kRemoveSystemClaimCommandVptrOffset:
      return {.object_size = 0x28, .capture_size = 0x28};
    case kDiploActionProposeCommandVptrOffset:
      return {
          .object_size = 0x28,
          .capture_size = 0x28,
          .nested_pointer_offset = 0x20,
      };
    case kDiploActionRespondCommandVptrOffset:
      return {.object_size = 0x30, .capture_size = 0x30};
    case kDiploActionVoteCommandVptrOffset:
      return {.object_size = 0x30, .capture_size = 0x30};
    case kDiploActionSetDefenderWarGoalCommandVptrOffset:
      return {.object_size = 0x48, .capture_size = 0x48};
    default:
      return {};
  }
#endif
}

std::size_t NestedObjectSize(std::uintptr_t vptr_offset) {
#if defined(IAG_COMMAND_PROBE_4_5_2)
  if (vptr_offset == kOrdinaryBuildableBuildingVptrOffset) {
    return kOrdinaryBuildableBuildingSize;
  }
#endif
  switch (vptr_offset) {
    case kReturnOrderVptrOffset:
    case kRepairOrderVptrOffset:
    case kJumpDriveOrderVptrOffset:
      return 0x28;
    case kMoveOrderVptrOffset:
      return 0x50;
    case kOrbitOrderVptrOffset:
      return 0x60;
    case kFollowOrderVptrOffset:
      return 0x58;
    case kMergeOrderVptrOffset:
      return 0x30;
    case kOpenBordersActionVptrOffset:
    case kCloseBordersActionVptrOffset:
    case kMakeRivalActionVptrOffset:
    case kCreateEmbassyActionVptrOffset:
    case kFormCommercialPactActionVptrOffset:
    case kFormDefensivePactActionVptrOffset:
    case kFormResearchAgreementActionVptrOffset:
    case kFormMigrationPactActionVptrOffset:
    case kBreakMigrationPactActionVptrOffset:
    case kBreakCommercialPactActionVptrOffset:
    case kInsultActionVptrOffset:
      return 0x50;
    case kDeclareWarActionVptrOffset:
      return 0x90;
    case kOfferPeaceActionVptrOffset:
      return 0x68;
    case kInviteToFederationActionVptrOffset:
      return 0xb8;
    case kOfferTradeDealActionVptrOffset:
      return 0x2a0;
    case kDemandSubjugationActionVptrOffset:
      return 0x1e0;
    default:
      return 0;
  }
}

void CaptureVtableFingerprint(
    std::uintptr_t vtable,
    std::array<std::uintptr_t, kVtableMethodCapacity>* destination) {
  if (vtable == 0) {
    return;
  }
  const auto* methods = reinterpret_cast<const std::uintptr_t*>(vtable);
  std::memcpy(destination->data(), methods, sizeof(*destination));
}

void CaptureKnownFields(ProbeEvent* event, const void* command) {
  const auto* bytes = static_cast<const unsigned char*>(command);
  const auto vptr_offset = event->vtable - g_module_base;
  const KnownLayout layout = CommandLayout(vptr_offset);
  if (layout.capture_size == 0 ||
      layout.capture_size > event->known_command_payload.size()) {
    return;
  }
  event->known_command_object_size =
      static_cast<std::uint16_t>(layout.object_size);
  event->known_command_size = static_cast<std::uint16_t>(layout.capture_size);
  std::memcpy(
      event->known_command_payload.data(), command, layout.capture_size);

  if (layout.fleet_array_offset != 0) {
    const auto* array = bytes + layout.fleet_array_offset;
    const auto* ids = *reinterpret_cast<const std::uint32_t* const*>(array + 0x08);
    const int count = *reinterpret_cast<const int*>(array + 0x14);
    if (ids != nullptr && count > 0) {
      const auto copied = static_cast<std::size_t>(count) < kRelatedIdCapacity
                              ? static_cast<std::size_t>(count)
                              : kRelatedIdCapacity;
      std::memcpy(
          event->related_ids.data(), ids, copied * sizeof(std::uint32_t));
      event->related_id_count = static_cast<std::uint8_t>(copied);
    }
  }

  if (layout.nested_pointer_offset == 0) {
    return;
  }
  const void* nested = *reinterpret_cast<void* const*>(
      bytes + layout.nested_pointer_offset);
  if (nested == nullptr) {
    return;
  }
  event->nested_object = reinterpret_cast<std::uintptr_t>(nested);
  event->nested_vtable = *reinterpret_cast<const std::uintptr_t*>(nested);
  if (event->nested_vtable == 0) {
    return;
  }
  event->nested_type_info = *(reinterpret_cast<const std::uintptr_t*>(
                                event->nested_vtable) - 1);
  const std::size_t nested_size =
      NestedObjectSize(event->nested_vtable - g_module_base);
  if (nested_size == 0) {
    if (vptr_offset == kDiploActionProposeCommandVptrOffset) {
      constexpr std::size_t kDiplomaticActionBasePrefixSize = 0x50;
      event->known_nested_size = kDiplomaticActionBasePrefixSize;
      std::memcpy(
          event->known_nested_payload.data(),
          nested,
          kDiplomaticActionBasePrefixSize);
    }
    return;
  }
  if (nested_size > event->known_nested_payload.size()) {
    return;
  }
  event->known_nested_object_size =
      static_cast<std::uint16_t>(nested_size);
  event->known_nested_size = static_cast<std::uint16_t>(nested_size);
  event->known_nested_complete = 1;
  std::memcpy(event->known_nested_payload.data(), nested, nested_size);
}

void QueueEvent(const ProbeEvent& event) {
  const ssize_t written = ::write(g_event_write_fd, &event, sizeof(event));
  if (written != static_cast<ssize_t>(sizeof(event))) {
    g_drop_total.fetch_add(1U, std::memory_order_relaxed);
    g_dropped.fetch_add(event.dropped_before + 1U, std::memory_order_relaxed);
  } else {
    g_captured_total.fetch_add(1U, std::memory_order_relaxed);
  }
}

void CaptureEvent(Phase phase, void* command, std::uintptr_t caller,
                  ProbeEvent* snapshot = nullptr,
                  const unsigned char* serialized_body = nullptr, unsigned int body_size = 0,
                  std::uintptr_t serialized_source = 0, unsigned int dispatcher_validity = 0) {
#if !defined(IAG_COMMAND_PROBE_4_5_2)
  (void)dispatcher_validity;
#endif
  if (command == nullptr || g_event_write_fd < 0 || !g_capture_enabled.load(std::memory_order_relaxed)) {
    return;
  }
  const auto vtable = *reinterpret_cast<const std::uintptr_t*>(command);
  if (vtable == g_module_base + kTurnTickCommandVtableOffset) {
    return;
  }
  ProbeEvent event;
#if defined(IAG_COMMAND_PROBE_4_5_2)
  event.serialized_source_command = serialized_source;
  event.world = *reinterpret_cast<const std::uintptr_t*>(g_module_base + 0x5733568);
  if (event.world != 0U) std::memcpy(&event.game_date,
      reinterpret_cast<const unsigned char*>(event.world) + 0xc0, sizeof(event.game_date));
#endif
  event.sequence = g_sequence.fetch_add(1, std::memory_order_relaxed) + 1U;
  event.monotonic_ns = ClockNanoseconds(CLOCK_MONOTONIC);
  event.realtime_ns = ClockNanoseconds(CLOCK_REALTIME);
  event.thread_id = static_cast<std::uint64_t>(::syscall(SYS_gettid));
  event.dropped_before = g_dropped.exchange(0, std::memory_order_relaxed);
  event.command = reinterpret_cast<std::uintptr_t>(command);
  event.vtable = vtable;
  event.type_info = event.vtable == 0
                        ? 0
                        : *(reinterpret_cast<const std::uintptr_t*>(event.vtable) - 1);
  event.caller = caller;
  event.serial = *reinterpret_cast<const std::uint32_t*>(
      static_cast<const unsigned char*>(command) + 0x08);
  event.recipient_address = *reinterpret_cast<const std::uint32_t*>(
      static_cast<const unsigned char*>(command) + 0x0c);
  event.recipient_port = *reinterpret_cast<const std::uint16_t*>(
      static_cast<const unsigned char*>(command) + 0x10);
  event.field_12_u16 = *reinterpret_cast<const std::uint16_t*>(
      static_cast<const unsigned char*>(command) + 0x12);
  event.field_14_u8 = *reinterpret_cast<const std::uint8_t*>(
      static_cast<const unsigned char*>(command) + 0x14);
  event.field_15_u8 = *reinterpret_cast<const std::uint8_t*>(
      static_cast<const unsigned char*>(command) + 0x15);
  event.field_16_u8 = *reinterpret_cast<const std::uint8_t*>(
      static_cast<const unsigned char*>(command) + 0x16);
  event.field_17_u8 = *reinterpret_cast<const std::uint8_t*>(
      static_cast<const unsigned char*>(command) + 0x17);
  event.field_18_u32 = *reinterpret_cast<const std::uint32_t*>(
      static_cast<const unsigned char*>(command) + 0x18);
  event.phase = phase;
#if defined(IAG_COMMAND_PROBE_4_5_2)
  if (phase == Phase::kSerializedBody) {
    event.serialized_body_size = body_size;
    for (const auto& metadata : iag::native_runtime::generated::kCommands) {
      if (event.vtable == g_module_base + metadata.vtable_rva) {
        event.serialized_body_token = metadata.token;
        break;
      }
    }
    if (serialized_body && body_size > 0U && body_size <= event.serialized_body.size()) {
      event.serialized_body_copied = static_cast<std::uint16_t>(body_size);
      std::memcpy(event.serialized_body.data(), serialized_body, body_size);
    }
  } else if (phase == Phase::kUpdateClone || phase == Phase::kExecuteSync || phase == Phase::kDispatcherValid) {
    const auto pass = phase == Phase::kUpdateClone
        ? (g_active_sync_pass == 0U ? g_sync_pass_serial + 1U : 0U) : g_active_sync_pass;
    event.serialized_body_size = static_cast<std::uint32_t>(pass);
    event.serialized_body_token = static_cast<std::uint32_t>(pass >> 32U);
    event.serialized_body_copied = phase == Phase::kDispatcherValid && dispatcher_validity != 0U ? 1U : 0U;
  }
#else
  (void)serialized_body;
  (void)body_size;
  (void)serialized_source;
#endif
  std::memcpy(event.common_header.data(), command, event.common_header.size());
  CaptureKnownFields(&event, command);
  if (ClaimFirstVtable(event.vtable, g_seen_vtables) || phase == Phase::kSerializedBody) {
    event.command_vtable_fingerprint_included = 1;
    CaptureVtableFingerprint(
        event.vtable, &event.command_vtable_methods);
    void* frames[kStackCapacity]{};
    const int depth = ::backtrace(frames, static_cast<int>(kStackCapacity));
    event.stack_depth = static_cast<std::uint8_t>(depth > 0 ? depth : 0);
    for (int index = 0; index < depth; ++index) {
      event.stack[static_cast<std::size_t>(index)] =
          reinterpret_cast<std::uintptr_t>(frames[index]);
    }
  }
  if (event.nested_vtable != 0 &&
      ClaimFirstVtable(event.nested_vtable, g_seen_nested_vtables)) {
    event.nested_vtable_fingerprint_included = 1;
    CaptureVtableFingerprint(
        event.nested_vtable, &event.nested_vtable_methods);
  }
  if (snapshot != nullptr) *snapshot = event;
  QueueEvent(event);
}

void CaptureExecuteEventBridge(void* command) {
  CaptureEvent(Phase::kExecuteSync, command, g_module_base + kExecuteSyncOffset);
}

bool PrepareExecuteHook(HookPatch* patch, std::uintptr_t address, std::size_t length = kExecuteSyncHookLength) {
  patch->target = reinterpret_cast<unsigned char*>(address);
  patch->length = length;
  std::memcpy(patch->original.data(), patch->target, patch->length);
  return true;
}

bool ApplyObservationRelay(HookPatch* patch, const void* bridge,
    std::span<const unsigned char> argument_moves, std::uintptr_t zero_branch = 0U) {
  constexpr std::size_t kRelayCapacity = 192;
  patch->relay = AllocateRelayNear(reinterpret_cast<std::uintptr_t>(patch->target), kRelayCapacity);
  if (patch->relay == MAP_FAILED) {
    patch->relay = nullptr;
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "execute_relay_mmap_failed");
    return false;
  }
  auto* code = static_cast<unsigned char*>(patch->relay);
  std::size_t cursor = 0;
  const auto emit_bytes = [&](std::initializer_list<unsigned char> values) {
    for (const auto value : values) {
      code[cursor++] = value;
    }
  };
  const auto emit_address = [&](std::uintptr_t value) {
    std::memcpy(code + cursor, &value, sizeof(value));
    cursor += sizeof(value);
  };

  // Preserve the full caller-saved integer state and flags. The original
  // virtual Execute call remains in the Stellaris text segment, so exception
  // unwinding and its return address are unchanged.
  emit_bytes({0x9c, 0x50, 0x51, 0x52, 0x56, 0x57});
  emit_bytes({0x41, 0x50, 0x41, 0x51, 0x41, 0x52, 0x41, 0x53});
  for (const auto value : argument_moves) code[cursor++] = value;
  emit_bytes({0x48, 0xb8});  // movabs observation bridge, rax
  emit_address(reinterpret_cast<std::uintptr_t>(bridge));
  emit_bytes({0xff, 0xd0});  // call rax
  emit_bytes({0x41, 0x5b, 0x41, 0x5a, 0x41, 0x59, 0x41, 0x58});
  emit_bytes({0x5f, 0x5e, 0x5a, 0x59, 0x58, 0x9d});
  if (zero_branch) {
    // The displaced test/je is relocated explicitly; the native IsValid call
    // stays in the game's text, with its original return/unwind address.
    emit_bytes({0x84,0xc0,0x75,0x0e});  // test al,al; jnz past the absolute zero branch
    WriteAbsoluteJump(code + cursor, reinterpret_cast<void*>(zero_branch));
    cursor += kAbsoluteJumpLength;
  } else {
    std::memcpy(code + cursor, patch->original.data(), patch->length);
    cursor += patch->length;
  }
  WriteAbsoluteJump(code + cursor, patch->target + patch->length);
  cursor += kAbsoluteJumpLength;
  if (cursor > kRelayCapacity) {
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "execute_relay_overflow");
    return false;
  }
  __builtin___clear_cache(
      reinterpret_cast<char*>(code), reinterpret_cast<char*>(code + cursor));
  if (::mprotect(patch->relay, kRelayCapacity, PROT_READ | PROT_EXEC) != 0) {
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "execute_relay_mprotect_failed");
    return false;
  }
  const auto relative_distance =
      reinterpret_cast<std::intptr_t>(patch->relay) -
      (reinterpret_cast<std::intptr_t>(patch->target) +
       static_cast<std::intptr_t>(kRelativeJumpLength));
  if (relative_distance < std::numeric_limits<std::int32_t>::min() ||
      relative_distance > std::numeric_limits<std::int32_t>::max()) {
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "execute_relay_out_of_range");
    return false;
  }
  if (!SetTargetProtection(*patch, PROT_READ | PROT_WRITE | PROT_EXEC)) {
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "execute_hook_mprotect_failed");
    return false;
  }
  std::array<unsigned char, 32> bytes{};
  bytes.fill(0x90);
  bytes[0] = 0xe9;
  const auto encoded_distance = static_cast<std::int32_t>(relative_distance);
  std::memcpy(bytes.data() + 1, &encoded_distance, sizeof(encoded_distance));
  std::memcpy(patch->target, bytes.data(), patch->length);
  __builtin___clear_cache(
      reinterpret_cast<char*>(patch->target),
      reinterpret_cast<char*>(patch->target) + patch->length);
  patch->applied = true;
  if (!SetTargetProtection(*patch, PROT_READ | PROT_EXEC)) {
    std::snprintf(
        g_probe_status,
        sizeof(g_probe_status),
        "execute_hook_restore_protection_failed");
    return false;
  }
  return true;
}

bool ApplyExecuteHook(HookPatch* patch) {
  constexpr std::array<unsigned char,3> arguments{0x4c,0x89,0xe7};  // rdi = r12
  return ApplyObservationRelay(patch,reinterpret_cast<const void*>(&CaptureExecuteEventBridge),arguments);
}

#if defined(IAG_COMMAND_PROBE_4_5_2)
void CaptureUpdateCloneBridge(void* reader, void* clone) {
  if (!clone || *static_cast<const std::uintptr_t*>(clone) == g_module_base + kTurnTickCommandVtableOffset) return;
  g_pending_clone_pass = true;
  CaptureEvent(Phase::kUpdateClone,clone,g_module_base+kUpdateCloneReturnOffset,
      nullptr,nullptr,0U,reinterpret_cast<std::uintptr_t>(reader));
}

void CaptureDispatcherValidityBridge(void* command, unsigned int valid) {
  CaptureEvent(Phase::kDispatcherValid,command,g_module_base+kDispatcherValidReturnOffset,
      nullptr,nullptr,0U,0U,valid & 0xffU);
}

void ProcessSyncHook(void* session) {
  struct PassScope {
    std::uint64_t previous = g_active_sync_pass;
    PassScope() { g_active_sync_pass = ++g_sync_pass_serial; }
    ~PassScope() { g_active_sync_pass = previous; }
  } scope;
  if (g_pending_clone_pass && g_capture_enabled.load(std::memory_order_relaxed)) {
    ProbeEvent event;
    event.phase = Phase::kDispatchPassBegin;
    event.caller = g_module_base+kProcessSyncOffset;
    event.world = *reinterpret_cast<const std::uintptr_t*>(g_module_base+0x5733568);
    if (event.world) std::memcpy(&event.game_date,reinterpret_cast<const unsigned char*>(event.world)+0xc0,4U);
    event.sequence = g_sequence.fetch_add(1U,std::memory_order_relaxed)+1U;
    event.monotonic_ns = ClockNanoseconds(CLOCK_MONOTONIC);
    event.realtime_ns = ClockNanoseconds(CLOCK_REALTIME);
    event.thread_id = static_cast<std::uint64_t>(::syscall(SYS_gettid));
    event.dropped_before = g_dropped.exchange(0U,std::memory_order_relaxed);
    event.serialized_body_size = static_cast<std::uint32_t>(g_active_sync_pass);
    event.serialized_body_token = static_cast<std::uint32_t>(g_active_sync_pass >> 32U);
    QueueEvent(event);
  }
  g_pending_clone_pass = false;
  g_original_process_sync(session);
}
#endif

bool SessionPostHook(void* session, void* command) {
  const auto caller = reinterpret_cast<std::uintptr_t>(
      __builtin_extract_return_addr(__builtin_return_address(0)));
  ProbeEvent before;
  if (!g_inside_session_post) {
    g_inside_session_post = true;
    CaptureEvent(Phase::kSessionPost, command, caller, &before);
    g_inside_session_post = false;
  }
#if defined(IAG_COMMAND_PROBE_4_5_2)
  struct PostedCommandScope {
    void* previous = g_command_being_posted;
    explicit PostedCommandScope(void* current) { g_command_being_posted = current; }
    ~PostedCommandScope() { g_command_being_posted = previous; }
  } posted(command);
#endif
  const bool accepted = g_original_session_post(session, command);
#if defined(IAG_COMMAND_PROBE_4_5_2)
  // Post may synchronously consume/destroy a Command. Only use the entry copy
  // after the call, never dereference the possibly transferred object again.
  if (before.command && g_capture_enabled.load(std::memory_order_relaxed)) {
    before.phase = accepted ? Phase::kSessionAccepted : Phase::kSessionRejected;
    before.sequence = g_sequence.fetch_add(1U, std::memory_order_relaxed) + 1U;
    before.monotonic_ns = ClockNanoseconds(CLOCK_MONOTONIC);
    before.realtime_ns = ClockNanoseconds(CLOCK_REALTIME);
    before.dropped_before = g_dropped.exchange(0U, std::memory_order_relaxed);
    QueueEvent(before);
  }
#endif
  return accepted;
}

#if defined(IAG_COMMAND_PROBE_4_5_2)
void* CreateCommandBytesHook(const unsigned char* body, unsigned int size) {
  const auto caller = reinterpret_cast<std::uintptr_t>(
      __builtin_extract_return_addr(__builtin_return_address(0)));
  // The native Writer has completed; the original Command is still alive.
  // Ignore replay/network callers and diagnostic Writer round trips.
  const auto source = reinterpret_cast<std::uintptr_t>(g_command_being_posted);
  const bool capture = source && caller == g_module_base + kDummyServerCreateReturnOffset;
  if (capture) {
    CaptureEvent(Phase::kSerializedBody, g_command_being_posted, caller, nullptr, body, size, source);
  }
  void* decoded = g_original_create_command_bytes(body, size);
  if (capture && decoded) {
    CaptureEvent(Phase::kReaderConstructed, decoded, caller, nullptr, nullptr, 0U, source);
  }
  return decoded;
}
#endif

void DispatchOrderHook(void* server, void* command) {
  const auto caller = reinterpret_cast<std::uintptr_t>(
      __builtin_extract_return_addr(__builtin_return_address(0)));
  if (!g_inside_dispatch_order) {
    g_inside_dispatch_order = true;
    CaptureEvent(Phase::kDispatchOrder, command, caller);
    g_inside_dispatch_order = false;
  }
  g_original_dispatch_order(server, command);
}

std::string JsonEscape(std::string_view input) {
  std::string output;
  output.reserve(input.size() + 16U);
  for (const unsigned char character : input) {
    switch (character) {
      case '\\':
        output += "\\\\";
        break;
      case '"':
        output += "\\\"";
        break;
      case '\n':
        output += "\\n";
        break;
      case '\r':
        output += "\\r";
        break;
      case '\t':
        output += "\\t";
        break;
      default:
        if (character < 0x20) {
          char encoded[7]{};
          std::snprintf(encoded, sizeof(encoded), "\\u%04x", character);
          output += encoded;
        } else {
          output.push_back(static_cast<char>(character));
        }
    }
  }
  return output;
}

std::string Hex(std::uintptr_t value) {
  char buffer[2U + sizeof(value) * 2U + 1U]{};
  std::snprintf(buffer, sizeof(buffer), "0x%lx", static_cast<unsigned long>(value));
  return buffer;
}

template <std::size_t Size>
std::string BytesHex(
    const std::array<unsigned char, Size>& bytes,
    std::size_t count = Size) {
  static constexpr char kHexDigits[] = "0123456789abcdef";
  if (count > Size) {
    count = Size;
  }
  std::string output;
  output.reserve(count * 2U);
  for (std::size_t index = 0; index < count; ++index) {
    const auto byte = bytes[index];
    output.push_back(kHexDigits[byte >> 4U]);
    output.push_back(kHexDigits[byte & 0x0fU]);
  }
  return output;
}

std::string TypeName(std::uintptr_t type_info_address) {
  if (type_info_address == 0) {
    return "";
  }
  const auto* information =
      reinterpret_cast<const std::type_info*>(type_info_address);
  const char* mangled = information->name();
  if (mangled == nullptr) {
    return "";
  }
  int status = -1;
  char* demangled = abi::__cxa_demangle(mangled, nullptr, nullptr, &status);
  if (status == 0 && demangled != nullptr) {
    std::string output(demangled);
    std::free(demangled);
    return output;
  }
  std::free(demangled);
  return mangled;
}

std::string AddressLabel(std::uintptr_t address) {
  if (address >= g_module_base && address < g_module_end) {
    return "stellaris+" + Hex(address - g_module_base);
  }
  Dl_info information{};
  if (::dladdr(reinterpret_cast<void*>(address), &information) != 0 &&
      information.dli_fname != nullptr && information.dli_fbase != nullptr) {
    std::string module(information.dli_fname);
    const std::size_t slash = module.find_last_of('/');
    if (slash != std::string::npos) {
      module.erase(0, slash + 1U);
    }
    return module + "+" +
           Hex(address - reinterpret_cast<std::uintptr_t>(information.dli_fbase));
  }
  return Hex(address);
}

void AppendJsonString(std::string* output, std::string_view value) {
  output->push_back('"');
  *output += JsonEscape(value);
  output->push_back('"');
}

std::string SerializeEvent(
    const ProbeEvent& event, std::uint64_t writer_dropped_before) {
  std::string output;
  output.reserve(1536);
  output += "{\"schema\":\"";
  output += kSchema;
  output += "\",\"kind\":\"command\",\"sequence\":";
  output += std::to_string(event.sequence);
  output += ",\"phase\":\"";
  if (event.phase == Phase::kSessionPost) {
    output += "session_post";
  } else if (event.phase == Phase::kDispatchOrder) {
    output += "dispatch_order";
  } else if (event.phase == Phase::kSessionAccepted) {
    output += "session_accepted";
  } else if (event.phase == Phase::kSessionRejected) {
    output += "session_rejected";
  } else if (event.phase == Phase::kSerializedBody) {
    output += "serialized_body";
  } else if (event.phase == Phase::kReaderConstructed) {
    output += "reader_constructed";
  } else if (event.phase == Phase::kUpdateClone) {
    output += "update_clone";
  } else if (event.phase == Phase::kDispatchPassBegin) {
    output += "dispatch_pass_begin";
  } else if (event.phase == Phase::kDispatcherValid) {
    output += "dispatcher_validated";
  } else {
    output += "execute_sync";
  }
  output += "\",\"monotonic_ns\":" + std::to_string(event.monotonic_ns);
  output += ",\"world_identity\":" + std::to_string(event.world);
  output += ",\"game_date\":" + std::to_string(event.game_date);
#if defined(IAG_COMMAND_PROBE_4_5_2)
  if (event.phase == Phase::kUpdateClone) {
    output += ",\"clone_input\":\""+Hex(event.serialized_source_command)+"\"";
    output += ",\"clone_output\":\""+Hex(event.command)+"\"";
  } else if (event.serialized_source_command) {
    output += ",\"serialized_source_command\":\"" + Hex(event.serialized_source_command) + "\"";
  }
  if (event.phase == Phase::kUpdateClone || event.phase == Phase::kExecuteSync ||
      event.phase == Phase::kDispatcherValid || event.phase == Phase::kDispatchPassBegin) {
    const auto pass = static_cast<std::uint64_t>(event.serialized_body_size) |
        (static_cast<std::uint64_t>(event.serialized_body_token) << 32U);
    output += ",\"dispatch_pass_id\":"+std::to_string(pass);
  }
  if (event.phase == Phase::kDispatcherValid)
    output += ",\"dispatcher_is_valid\":"+std::string(event.serialized_body_copied ? "true" : "false");
  if (event.phase == Phase::kSerializedBody) {
    output += ",\"serialized_body_size\":" + std::to_string(event.serialized_body_size);
    output += ",\"serialized_body_token\":" + std::to_string(event.serialized_body_token);
    output += ",\"serialized_body_complete\":" + std::string(
        event.serialized_body_size > 0U && event.serialized_body_copied == event.serialized_body_size ? "true" : "false");
    output += ",\"serialized_body_hex\":\"" + BytesHex(event.serialized_body, event.serialized_body_copied) + "\"";
    if(event.serialized_body_copied==event.serialized_body_size) {
      const auto members=iag::native_runtime::CanonicalCommandMembers(
          std::span<const unsigned char>(event.serialized_body.data(),event.serialized_body_copied));
      if(members) {
        output += ",\"serialized_member_scope\":\""+std::string(iag::native_runtime::kCommandMemberScope)+"\"";
        output += ",\"serialized_member_sha256\":\""+iag::native_runtime::BodyDigestSha256(members->canonical)+"\"";
      }
    }
    output += ",\"serialized_body_sdk_fingerprint\":\"";
    output += iag::native_runtime::generated::kRecoveredSdk.metadata_fingerprint;
    output += "\"";
  }
#endif
  output += ",\"inline_payload_truncated\":" + std::string(event.known_command_object_size > event.known_command_size ? "true" : "false");
  output += ",\"realtime_ns\":" + std::to_string(event.realtime_ns);
  output += ",\"thread_id\":" + std::to_string(event.thread_id);
  output += ",\"dropped_before\":" + std::to_string(event.dropped_before);
  output += ",\"writer_dropped_before\":" +
            std::to_string(writer_dropped_before);
  output += ",\"command\":\"" + Hex(event.command) + "\"";
  output += ",\"vtable\":\"" + AddressLabel(event.vtable) + "\"";
  output += ",\"type_info\":\"" + AddressLabel(event.type_info) + "\"";
  output += ",\"command_type\":";
  AppendJsonString(&output, TypeName(event.type_info));
  output += ",\"serial\":" + std::to_string(event.serial);
  output +=
      ",\"recipient_address\":" + std::to_string(event.recipient_address);
  output += ",\"recipient_port\":" + std::to_string(event.recipient_port);
  output += ",\"field_12_u16\":" + std::to_string(event.field_12_u16);
  output += ",\"field_14_u8\":" + std::to_string(event.field_14_u8);
  output += ",\"field_15_u8\":" + std::to_string(event.field_15_u8);
  output += ",\"field_16_u8\":" + std::to_string(event.field_16_u8);
  output += ",\"field_17_u8\":" + std::to_string(event.field_17_u8);
  output += ",\"field_18_u32\":" + std::to_string(event.field_18_u32);
  output += ",\"caller\":";
  AppendJsonString(&output, AddressLabel(event.caller));
  output += ",\"common_header_hex\":\"" + BytesHex(event.common_header) + "\"";
  output += ",\"known_command_object_size\":" +
            std::to_string(event.known_command_object_size);
  output += ",\"known_command_size\":" +
            std::to_string(event.known_command_size);
  output += ",\"known_command_hex\":\"" +
            BytesHex(event.known_command_payload, event.known_command_size) +
            "\"";
  output += ",\"nested_object\":\"" + Hex(event.nested_object) + "\"";
  output += ",\"nested_vtable\":\"" + AddressLabel(event.nested_vtable) +
            "\"";
  output += ",\"nested_type_info\":\"" +
            AddressLabel(event.nested_type_info) + "\"";
  output += ",\"nested_type\":";
  AppendJsonString(&output, TypeName(event.nested_type_info));
  output += ",\"known_nested_object_size\":" +
            std::to_string(event.known_nested_object_size);
  output += ",\"known_nested_size\":" +
            std::to_string(event.known_nested_size);
  output += ",\"known_nested_complete\":" +
            std::string(event.known_nested_complete ? "true" : "false");
  output += ",\"known_nested_hex\":\"" +
            BytesHex(event.known_nested_payload, event.known_nested_size) +
            "\"";
  output += ",\"related_ids\":[";
  for (std::size_t index = 0; index < event.related_id_count; ++index) {
    if (index != 0) {
      output.push_back(',');
    }
    output += std::to_string(event.related_ids[index]);
  }
  output += "]";
  output += ",\"command_vtable_methods\":[";
  if (event.command_vtable_fingerprint_included) {
    for (std::size_t index = 0; index < event.command_vtable_methods.size();
         ++index) {
      if (index != 0) {
        output.push_back(',');
      }
      AppendJsonString(
          &output, AddressLabel(event.command_vtable_methods[index]));
    }
  }
  output += "]";
  output += ",\"nested_vtable_methods\":[";
  if (event.nested_vtable_fingerprint_included) {
    for (std::size_t index = 0; index < event.nested_vtable_methods.size();
         ++index) {
      if (index != 0) {
        output.push_back(',');
      }
      AppendJsonString(
          &output, AddressLabel(event.nested_vtable_methods[index]));
    }
  }
  output += "]";
  output += ",\"first_seen_stack\":[";
  for (std::size_t index = 0; index < event.stack_depth; ++index) {
    if (index != 0) {
      output.push_back(',');
    }
    AppendJsonString(&output, AddressLabel(event.stack[index]));
  }
  output += "]}\n";
  return output;
}

void* WriterThread(void*) {
  ProbeEvent event;
  std::uint64_t writer_dropped = 0;
  while (true) {
    const ssize_t received = ::read(g_event_read_fd, &event, sizeof(event));
    if (received == static_cast<ssize_t>(sizeof(event))) {
      const std::string line = SerializeEvent(event, writer_dropped);
      if (g_event_log.Write(line, event.monotonic_ns)) {
        writer_dropped = 0;
      } else {
        ++writer_dropped;
        g_writer_drop_total.fetch_add(1U, std::memory_order_relaxed);
      }
      continue;
    }
    if (received < 0 && errno == EINTR) {
      continue;
    }
    if (received == 0) {
      break;
    }
  }
  return nullptr;
}

#if defined(IAG_COMMAND_PROBE_4_5_2)
struct EventPipeBuffer {
  int capacity = -1;
  int resize_error = 0;
};

EventPipeBuffer ReserveEventPipeBuffer(int descriptor) {
  EventPipeBuffer result;
  result.capacity = ::fcntl(descriptor, F_GETPIPE_SZ);
  if (result.capacity < 0) {
    result.resize_error = errno;
    return result;
  }
  constexpr int desired = 1024 * 1024;
  if (result.capacity < desired) {
    const int enlarged = ::fcntl(descriptor, F_SETPIPE_SZ, desired);
    if (enlarged < 0) {
      result.resize_error = errno;
    } else {
      result.capacity = enlarged;
    }
  }
  return result;
}
#endif

bool OpenEventStream() {
  const char* configured_path = std::getenv("IAG_COMMAND_PROBE_LOG");
  const char* log_path = configured_path != nullptr && configured_path[0] != '\0'
                             ? configured_path
                             : kDefaultLogPath;
  int descriptors[2]{};
  if (::pipe2(descriptors, O_CLOEXEC) != 0) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "pipe_create_failed");
    return false;
  }
  g_event_read_fd = descriptors[0];
  g_event_write_fd = descriptors[1];
#if defined(IAG_COMMAND_PROBE_4_5_2)
  // Reserve burst capacity once at startup; permission failure keeps the
  // original nonblocking stream and is reported instead of changing sysctls.
  const auto pipe_buffer = ReserveEventPipeBuffer(g_event_write_fd);
#endif
  const int write_flags = ::fcntl(g_event_write_fd, F_GETFL, 0);
  if (write_flags < 0 ||
      ::fcntl(g_event_write_fd, F_SETFL, write_flags | O_NONBLOCK) != 0) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "pipe_nonblock_failed");
    return false;
  }

  std::string header = "{\"schema\":\"";
  header += kSchema;
  header += "\",\"kind\":\"probe_started\",\"pid\":";
  header += std::to_string(static_cast<unsigned long>(::getpid()));
  header += ",\"build_id\":\"";
  header += kExpectedBuildId;
#if defined(IAG_COMMAND_PROBE_4_5_2)
  header += "\",\"payload_scope\":\"inline_plus_exact_ordinary_new_buildable\",\"sdk_fingerprint\":\"";
  header += iag::native_runtime::generated::kRecoveredSdk.metadata_fingerprint;
  header += "\",\"event_pipe_capacity_bytes\":" + std::to_string(pipe_buffer.capacity);
  header += ",\"event_pipe_resize_errno\":" + std::to_string(pipe_buffer.resize_error);
  header += ",\"event_record_size_bytes\":" + std::to_string(sizeof(ProbeEvent));
  header += ",\"serialized_body_capture_enabled\":" + std::string(g_body_capture_enabled ? "true" : "false");
  header += ",\"update_clone_capture_enabled\":" + std::string(g_body_capture_enabled ? "true" : "false");
  header += ",\"update_clone_return_offset\":\""+Hex(kUpdateCloneReturnOffset)+"\"";
  header += ",\"dispatcher_valid_return_offset\":\""+Hex(kDispatcherValidReturnOffset)+"\"";
  header += ",\"dispatch_pass_bound\":\"first_pass_after_clone\"";
  header += ",\"serialized_body_capacity_bytes\":" + std::to_string(kSerializedBodyCapacity);
  header += ",\"create_command_bytes_offset\":\"" + Hex(kCreateCommandBytesOffset) + "\"";
  header += ",\"session_post_offset\":\"" + Hex(kSessionPostOffset);
#else
  header += "\",\"session_post_offset\":\"" + Hex(kSessionPostOffset);
#endif
  header += "\",\"dispatch_order_offset\":\"" + Hex(kDispatchOrderOffset);
  header += "\",\"execute_sync_offset\":\"" + Hex(kExecuteSyncOffset);
  header += "\"}\n";
  if (!g_event_log.Open(
          log_path,
          std::move(header),
          "IAG_COMMAND_PROBE_ROTATE_BYTES",
          "IAG_COMMAND_PROBE_ROTATE_SECONDS",
          "IAG_PROBE_MIN_FREE_BYTES",
          128ULL * 1024ULL * 1024ULL,
          15ULL * 60ULL,
          5ULL * 1024ULL * 1024ULL * 1024ULL)) {
    std::snprintf(
        g_probe_status,
        sizeof(g_probe_status),
        "%s",
        g_event_log.error());
    return false;
  }

  pthread_t thread{};
  if (::pthread_create(&thread, nullptr, &WriterThread, nullptr) != 0) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "writer_thread_failed");
    return false;
  }
  (void)::pthread_detach(thread);
  return true;
}

bool VerifyExecutable() {
  MainModuleIdentity identity;
  ::dl_iterate_phdr(ReadMainModuleIdentity, &identity);
  if (identity.build_id != kExpectedBuildId) {
    std::snprintf(
        g_probe_status,
        sizeof(g_probe_status),
        "build_id_mismatch:%s",
        identity.build_id.c_str());
    return false;
  }
  g_module_base = identity.base;
  g_module_end = identity.end;
#if defined(IAG_COMMAND_PROBE_4_5_2)
  if (g_body_capture_enabled && !HasPrefix(g_module_base + kCreateCommandBytesOffset, kCreateCommandBytesPrefix)) {
    std::snprintf(g_probe_status, sizeof(g_probe_status), "body_entry_signature_mismatch");
    return false;
  }
  if (g_body_capture_enabled) {
    if (!HasPrefix(g_module_base+kUpdateCloneReturnOffset,kUpdateCloneReturnPrefix) ||
        !HasPrefix(g_module_base+kUpdateCloneReturnOffset-kUpdateCloneCallPrefix.size(),kUpdateCloneCallPrefix) ||
        !HasPrefix(g_module_base+kProcessSyncOffset,kProcessSyncPrefix) ||
        !HasPrefix(g_module_base+kDispatcherValidReturnOffset,kDispatcherValidReturnPrefix)) {
      std::snprintf(g_probe_status,sizeof(g_probe_status),"clone_dispatch_signature_mismatch");
      return false;
    }
    const auto* call = reinterpret_cast<const unsigned char*>(g_module_base + kDummyServerCreateReturnOffset - 5U);
    std::int32_t displacement = 0;
    std::memcpy(&displacement, call + 1U, sizeof(displacement));
    if (call[0] != 0xe8 || g_module_base + kDummyServerCreateReturnOffset + displacement !=
        g_module_base + kCreateCommandBytesOffset) {
      std::snprintf(g_probe_status, sizeof(g_probe_status), "body_callsite_signature_mismatch");
      return false;
    }
  }
#endif
  if (!HasPrefix(g_module_base + kSessionPostOffset, kSessionPostPrefix) ||
      !HasPrefix(g_module_base + kDispatchOrderOffset, kDispatchOrderPrefix) ||
      !HasPrefix(g_module_base + kExecuteSyncOffset, kExecuteSyncPrefix)) {
    std::snprintf(
        g_probe_status, sizeof(g_probe_status), "function_signature_mismatch");
    return false;
  }
  return true;
}

bool InstallHooks() {
#if defined(IAG_COMMAND_PROBE_4_5_2)
  if (g_body_capture_enabled && !PrepareHook(&g_create_command_bytes_patch,
      g_module_base + kCreateCommandBytesOffset, kCreateCommandBytesHookLength)) return false;
  g_original_create_command_bytes = reinterpret_cast<CreateCommandBytesFn>(g_create_command_bytes_patch.trampoline);
  if (g_body_capture_enabled && (!PrepareHook(&g_process_sync_patch,g_module_base+kProcessSyncOffset,kProcessSyncPrefix.size()) ||
      !PrepareExecuteHook(&g_update_clone_patch,g_module_base+kUpdateCloneReturnOffset,kUpdateCloneReturnPrefix.size()) ||
      !PrepareExecuteHook(&g_dispatcher_valid_patch,g_module_base+kDispatcherValidReturnOffset,kDispatcherValidReturnPrefix.size()))) return false;
  g_original_process_sync = reinterpret_cast<ProcessSyncFn>(g_process_sync_patch.trampoline);
#endif
  if (!PrepareHook(
          &g_session_post_patch,
          g_module_base + kSessionPostOffset,
          kSessionPostHookLength) ||
      !PrepareHook(
          &g_dispatch_order_patch,
          g_module_base + kDispatchOrderOffset,
          kDispatchOrderHookLength) ||
      !PrepareExecuteHook(
          &g_execute_sync_patch, g_module_base + kExecuteSyncOffset)) {
    return false;
  }
  g_original_session_post =
      reinterpret_cast<SessionPostFn>(g_session_post_patch.trampoline);
  g_original_dispatch_order =
      reinterpret_cast<DispatchOrderFn>(g_dispatch_order_patch.trampoline);
  if (!ApplyHook(
          &g_session_post_patch,
          reinterpret_cast<void*>(&SessionPostHook))) {
    return false;
  }
  if (!ApplyHook(
          &g_dispatch_order_patch,
          reinterpret_cast<void*>(&DispatchOrderHook))) {
    RestoreHook(&g_session_post_patch);
    return false;
  }
  if (!ApplyExecuteHook(&g_execute_sync_patch)) {
    RestoreHook(&g_dispatch_order_patch);
    RestoreHook(&g_session_post_patch);
    return false;
  }
#if defined(IAG_COMMAND_PROBE_4_5_2)
  if (g_body_capture_enabled && !ApplyHook(&g_create_command_bytes_patch, reinterpret_cast<void*>(&CreateCommandBytesHook))) {
    RestoreHook(&g_execute_sync_patch);
    RestoreHook(&g_dispatch_order_patch);
    RestoreHook(&g_session_post_patch);
    return false;
  }
  if (g_body_capture_enabled) {
    constexpr std::array<unsigned char,6> clone_args{0x48,0x89,0xdf,0x48,0x89,0xc6};  // rdi=rbx, rsi=rax
    constexpr std::array<unsigned char,6> valid_args{0x4c,0x89,0xe7,0x0f,0xb6,0xf0};  // rdi=r12, esi=al
    if (!ApplyObservationRelay(&g_update_clone_patch,reinterpret_cast<const void*>(&CaptureUpdateCloneBridge),clone_args) ||
        !ApplyObservationRelay(&g_dispatcher_valid_patch,reinterpret_cast<const void*>(&CaptureDispatcherValidityBridge),valid_args,
            g_module_base+0x3ca84b0) ||
        !ApplyHook(&g_process_sync_patch,reinterpret_cast<void*>(&ProcessSyncHook))) {
      RestoreHook(&g_process_sync_patch);
      RestoreHook(&g_dispatcher_valid_patch);
      RestoreHook(&g_update_clone_patch);
      RestoreHook(&g_create_command_bytes_patch);
      RestoreHook(&g_execute_sync_patch);
      RestoreHook(&g_dispatch_order_patch);
      RestoreHook(&g_session_post_patch);
      return false;
    }
  }
#endif
  return true;
}

__attribute__((constructor)) void InitializeProbe() {
#if defined(IAG_COMMAND_PROBE_4_5_2)
  const char* body_capture = std::getenv("IAG_COMMAND_PROBE_CAPTURE_BODIES");
  g_body_capture_enabled = body_capture && std::strcmp(body_capture, "1") == 0;
#endif
  if (!VerifyExecutable()) {
    return;
  }
  if (!OpenEventStream()) {
    return;
  }
  if (!InstallHooks()) {
    return;
  }
  std::snprintf(
      g_probe_status,
      sizeof(g_probe_status),
      "ready:pid=%lu:post=0x%lx:dispatch=0x%lx:execute=0x%lx",
      static_cast<unsigned long>(::getpid()),
      static_cast<unsigned long>(kSessionPostOffset),
      static_cast<unsigned long>(kDispatchOrderOffset),
      static_cast<unsigned long>(kExecuteSyncOffset));
}

}  // namespace

extern "C" const char* iag_stellaris_command_probe_status() {
  return g_probe_status;
}

#if defined(IAG_COMMAND_PROBE_4_5_2)
// Non-submitting serialization diagnostics must not mistake our own exact
// entry hook for a foreign binary. Return only the still-owned original path.
extern "C" void* iag_stellaris_command_probe_original_creator(
    const void* expected_entry, const char* expected_build) {
  const auto& patch = g_create_command_bytes_patch;
  if (!g_body_capture_enabled || !patch.applied || !patch.trampoline || !patch.relay ||
      patch.length != kCreateCommandBytesHookLength || !expected_build ||
      std::strcmp(expected_build, kExpectedBuildId) != 0 ||
      std::strncmp(g_probe_status, "ready:", 6U) != 0 ||
      expected_entry != patch.target ||
      reinterpret_cast<std::uintptr_t>(expected_entry) != g_module_base + kCreateCommandBytesOffset ||
      std::memcmp(patch.original.data(), kCreateCommandBytesPrefix.data(), patch.length) != 0 ||
      std::memcmp(patch.trampoline, kCreateCommandBytesPrefix.data(), patch.length) != 0 ||
      std::memcmp(patch.target + patch.length, kCreateCommandBytesPrefix.data() + patch.length,
                  kCreateCommandBytesPrefix.size() - patch.length) != 0 || patch.target[0] != 0xe9) return nullptr;
  std::int32_t displacement = 0;
  std::memcpy(&displacement, patch.target + 1U, sizeof(displacement));
  if (reinterpret_cast<std::uintptr_t>(patch.target) + 5U + displacement !=
      reinterpret_cast<std::uintptr_t>(patch.relay)) return nullptr;
  constexpr std::array<unsigned char, 6> indirect_jump{0xff,0x25,0,0,0,0};
  const auto* relay = static_cast<const unsigned char*>(patch.relay);
  const auto* tail = static_cast<const unsigned char*>(patch.trampoline) + patch.length;
  std::uintptr_t handler = 0, continuation = 0;
  std::memcpy(&handler, relay + indirect_jump.size(), sizeof(handler));
  std::memcpy(&continuation, tail + indirect_jump.size(), sizeof(continuation));
  if (std::memcmp(relay, indirect_jump.data(), indirect_jump.size()) != 0 ||
      std::memcmp(tail, indirect_jump.data(), indirect_jump.size()) != 0 ||
      handler != reinterpret_cast<std::uintptr_t>(&CreateCommandBytesHook) ||
      continuation != reinterpret_cast<std::uintptr_t>(patch.target + patch.length) ||
      reinterpret_cast<void*>(g_original_create_command_bytes) != patch.trampoline) return nullptr;
  return patch.trampoline;
}
#endif

// Stopping capture never unpatches a live instruction stream. The original
// functions continue to run; only the bounded recording path is disabled.
extern "C" void iag_stellaris_command_probe_set_enabled(bool enabled) {
  g_capture_enabled.store(enabled, std::memory_order_relaxed);
}

extern "C" std::uint64_t iag_stellaris_command_probe_records() {
  return g_captured_total.load(std::memory_order_relaxed);
}
extern "C" std::uint64_t iag_stellaris_command_probe_dropped() {
  return g_drop_total.load(std::memory_order_relaxed) + g_writer_drop_total.load(std::memory_order_relaxed);
}
