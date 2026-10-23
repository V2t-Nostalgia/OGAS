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
