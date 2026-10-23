// Isolated fake Commands and memory mappings; never attaches to Stellaris.
#define IAG_COMMAND_PROBE_4_5_2 1
#include "command_probe.cpp"

#include <iostream>

namespace {
bool g_accept_fixture = true;
std::size_t g_fixture_page = 0;
bool ConsumeFixture(void*, void* command) {
  // Returning from Post must not read an object whose ownership was consumed.
  (void)::munmap(command, g_fixture_page);
  return g_accept_fixture;
}
bool Check(bool condition, const char* message) {
  if (!condition) std::cerr << message << '\n';
  return condition;
}
}

int main() {
  bool ok = true;
  g_fixture_page = static_cast<std::size_t>(::sysconf(_SC_PAGESIZE));
  constexpr std::size_t image_size = 0x5800000U;
  void* image = ::mmap(nullptr, image_size, PROT_READ | PROT_WRITE,
      MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (image == MAP_FAILED) return 1;
  g_module_base = reinterpret_cast<std::uintptr_t>(image);
  g_module_end = g_module_base + image_size;
  int pipe[2]{};
  if (::pipe2(pipe, O_CLOEXEC | O_NONBLOCK) != 0) return 1;
  g_event_read_fd = pipe[0]; g_event_write_fd = pipe[1];
  const int original_flags = ::fcntl(pipe[1], F_GETFL, 0);
  const int original_capacity = ::fcntl(pipe[1], F_GETPIPE_SZ);
  const auto capacity = ReserveEventPipeBuffer(pipe[1]);
  ok &= Check(capacity.capacity >= original_capacity &&
      capacity.capacity == ::fcntl(pipe[1], F_GETPIPE_SZ), "event pipe capacity was not measured");
  ok &= Check(capacity.resize_error != 0 || capacity.capacity >= 1024 * 1024,
      "event pipe resize success claimed without capacity");
  ok &= Check(::fcntl(pipe[1], F_GETFL, 0) == original_flags,
      "event pipe reservation changed nonblocking flags");
  const auto repeated = ReserveEventPipeBuffer(pipe[1]);
  ok &= Check(repeated.capacity == capacity.capacity, "event pipe reservation is not stable");
  const auto invalid = ReserveEventPipeBuffer(-1);
  ok &= Check(invalid.capacity == -1 && invalid.resize_error == EBADF,
      "event pipe reservation hid a descriptor error");
  std::array<std::uintptr_t, 10> table{};
  table[1] = reinterpret_cast<std::uintptr_t>(&typeid(ProbeEvent));
  g_original_session_post = &ConsumeFixture;
  for (const bool accept : {true, false}) {
    g_accept_fixture = accept;
    void* command = ::mmap(nullptr, g_fixture_page, PROT_READ | PROT_WRITE,
        MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (command == MAP_FAILED) return 1;
    const auto vptr = reinterpret_cast<std::uintptr_t>(table.data() + 2U);
    std::memcpy(command, &vptr, sizeof(vptr));
    const auto identity = reinterpret_cast<std::uintptr_t>(command);
    ok &= Check(SessionPostHook(nullptr, command) == accept, "Post return value changed");
    ok &= Check(g_command_being_posted == nullptr, "Post body source escaped its native call lifetime");
    ProbeEvent entry, result;
    ok &= Check(::read(pipe[0], &entry, sizeof(entry)) == static_cast<ssize_t>(sizeof(entry)), "entry record missing");
    ok &= Check(::read(pipe[0], &result, sizeof(result)) == static_cast<ssize_t>(sizeof(result)), "result record missing");
    ok &= Check(entry.command == identity && result.command == identity &&
        entry.common_header == result.common_header && entry.phase == Phase::kSessionPost &&
        result.phase == (accept ? Phase::kSessionAccepted : Phase::kSessionRejected),
        "Post result was not associated with the immutable entry copy");
    ok &= Check(SerializeEvent(result, 0U).find(accept ? "session_accepted" : "session_rejected") != std::string::npos,
        "session outcome mislabeled as Execute");
  }
  ok &= Check(g_captured_total.load() == 4U && g_drop_total.load() == 0U, "record/loss counters disagree");
  void* body_command = ::mmap(nullptr, g_fixture_page, PROT_READ | PROT_WRITE,
      MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (body_command == MAP_FAILED) return 1;
  const auto vptr = reinterpret_cast<std::uintptr_t>(table.data() + 2U);
  std::memcpy(body_command, &vptr, sizeof(vptr));
  const std::array<unsigned char, 4> body{0x01,0x02,0x03,0x04};
  for (const unsigned int size : {4U, static_cast<unsigned int>(kSerializedBodyCapacity+1U)}) {
    CaptureEvent(Phase::kSerializedBody,body_command,g_module_base+kDummyServerCreateReturnOffset,nullptr,body.data(),size);
    ProbeEvent captured;
    ok &= Check(::read(pipe[0],&captured,sizeof(captured)) == static_cast<ssize_t>(sizeof(captured)), "body record missing");
    ok &= Check(captured.serialized_body_size == size, "body declared size lost");
    const auto json = SerializeEvent(captured,0U);
    ok &= Check(json.find("\"phase\":\"serialized_body\"") != std::string::npos, "body mislabeled as Execute");
    if (size == 4U) {
      ok &= Check(captured.serialized_body_copied == 4U &&
          json.find("\"serialized_body_hex\":\"01020304\"") != std::string::npos &&
          json.find("\"serialized_body_complete\":true") != std::string::npos, "body copy is not complete and exact");
    } else {
      ok &= Check(captured.serialized_body_copied == 0U &&
          json.find("\"serialized_body_complete\":false") != std::string::npos,
          "oversized body was copied or labelled replayable");
    }
  }
  (void)::munmap(body_command,g_fixture_page);
  const auto creator_entry = g_module_base+kCreateCommandBytesOffset;
  ok &= Check(iag_stellaris_command_probe_original_creator(reinterpret_cast<void*>(creator_entry),kExpectedBuildId) == nullptr,
      "uninstalled creator hook supplied a trampoline");
  std::memcpy(reinterpret_cast<void*>(creator_entry),kCreateCommandBytesPrefix.data(),kCreateCommandBytesPrefix.size());
  g_body_capture_enabled = true;
  ok &= Check(PrepareHook(&g_create_command_bytes_patch,creator_entry,kCreateCommandBytesHookLength),
      "creator hook prepare failed");
  g_original_create_command_bytes = reinterpret_cast<CreateCommandBytesFn>(g_create_command_bytes_patch.trampoline);
  ok &= Check(ApplyHook(&g_create_command_bytes_patch,reinterpret_cast<void*>(&CreateCommandBytesHook)),
      "creator hook installation failed");
  std::snprintf(g_probe_status,sizeof(g_probe_status),"ready:fixture");
  ok &= Check(iag_stellaris_command_probe_original_creator(reinterpret_cast<void*>(creator_entry),kExpectedBuildId) ==
      g_create_command_bytes_patch.trampoline, "verified owned creator hook was not resolved");
  ok &= Check(iag_stellaris_command_probe_original_creator(reinterpret_cast<void*>(creator_entry+1U),kExpectedBuildId) == nullptr &&
      iag_stellaris_command_probe_original_creator(reinterpret_cast<void*>(creator_entry),"foreign-build") == nullptr,
      "foreign creator entry/build accepted");
  g_original_create_command_bytes = nullptr;
  ok &= Check(iag_stellaris_command_probe_original_creator(reinterpret_cast<void*>(creator_entry),kExpectedBuildId) == nullptr,
      "creator trampoline identity mismatch accepted");
  g_original_create_command_bytes = reinterpret_cast<CreateCommandBytesFn>(g_create_command_bytes_patch.trampoline);
  RestoreHook(&g_create_command_bytes_patch);
  ok &= Check(iag_stellaris_command_probe_original_creator(reinterpret_cast<void*>(creator_entry),kExpectedBuildId) == nullptr,
      "retired creator hook supplied a trampoline");
  void* relay = AllocateRelayNear(g_module_base, g_fixture_page);
  ok &= Check(relay != MAP_FAILED, "PIE rel32 relay allocation failed");
  if (relay != MAP_FAILED) {
    const auto distance = reinterpret_cast<std::intptr_t>(relay) - static_cast<std::intptr_t>(g_module_base);
    ok &= Check(distance >= INT32_MIN && distance <= INT32_MAX && relay != image,
        "relay overwrote the module or exceeded rel32 range");
    (void)::munmap(relay, g_fixture_page);
  }
  ::close(pipe[0]); ::close(pipe[1]);
  (void)::munmap(image, image_size);
  return ok ? 0 : 1;
}
