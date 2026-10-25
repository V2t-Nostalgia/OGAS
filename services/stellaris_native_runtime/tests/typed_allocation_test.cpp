#include <array>
#include <cstring>
#include <iostream>
#include <limits>
#include <new>
#include <stdexcept>
#include <string>

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/game_api.h"

namespace {
using namespace iag::native_runtime;
struct Command {
  std::uintptr_t vtable;
  std::array<unsigned char, 24> header{};
  std::string owned;
  explicit Command(std::uintptr_t table) : vtable(table), owned(256, 'x') {}
};
int allocations = 0, constructions = 0, destructions = 0;
void* last_allocation = nullptr;
std::array<std::uintptr_t, 12> table{};
std::array<unsigned char, 5> factory_call{}, clone_call{};
void* Allocate(std::size_t size) {
  ++allocations;
  last_allocation = ::operator new(size);
  return last_allocation;
}
void Destroy(void* value) { ++destructions; delete static_cast<Command*>(value); }
bool IsValid(const void* value, void*) { return static_cast<const Command*>(value)->owned.size() == 256; }
// This fixture intentionally matches Stellaris' b8-immediate/c3 getter. The
// production verifier must not accept this toolchain's optional endbr prefix.
#if defined(__GNUC__) && defined(__CET__)
__attribute__((nocf_check))
#endif
int Token(const void*) { return 0x1234; }
bool Expect(bool value, const char* detail) {
  if (!value) std::cerr << detail << '\n';
  return value;
}
void CallBytes(std::array<unsigned char, 5>& bytes) {
  const auto delta = reinterpret_cast<std::intptr_t>(&Allocate)-reinterpret_cast<std::intptr_t>(bytes.data()+5U);
  if (delta < INT32_MIN || delta > INT32_MAX) throw std::runtime_error("fixture relative call outside range");
  bytes[0] = 0xe8;
  const auto rel = static_cast<std::int32_t>(delta);
  std::memcpy(bytes.data()+1U, &rel, sizeof(rel));
}
}

int main() {
  bool ok = true;
  CallBytes(factory_call);
  CallBytes(clone_call);
  const auto factory_expected = factory_call, clone_expected = clone_call;
  const auto* allocator_code = reinterpret_cast<const unsigned char*>(&Allocate);
  unsigned char allocator_prefix = allocator_code[0];
  BuildProfile profile{};
  profile.build_id = "typed-fixture";
  profile.platform_id = "linux-x86_64";
  profile.command_allocation = {
      {"fixture allocator", reinterpret_cast<std::uintptr_t>(&Allocate), &allocator_prefix, 1},
      {"fixture factory call", reinterpret_cast<std::uintptr_t>(factory_call.data()), factory_expected.data(), 5},
      {"fixture clone call", reinterpret_cast<std::uintptr_t>(clone_call.data()), clone_expected.data(), 5},
  };
  table[1] = reinterpret_cast<std::uintptr_t>(&Destroy);
  table[9] = reinterpret_cast<std::uintptr_t>(&IsValid);
  table[11] = reinterpret_cast<std::uintptr_t>(&Token);
  RecoveredCommand metadata{};
  metadata.name = "owning_fixture";
  metadata.class_name = "COwningFixture";
  metadata.token = 0x1234;
  metadata.vtable_rva = reinterpret_cast<std::uintptr_t>(table.data());
  metadata.factory_rva = 0;
  metadata.size = sizeof(Command);
  metadata.is_valid_rva = table[9];
  metadata.deleting_destructor_rva = table[1];
  metadata.token_getter_rva = table[11];
  metadata.is_valid_slot = 9;
  metadata.deleting_destructor_slot = 1;
  metadata.token_slot = 11;
  metadata.lifecycle_probe_safe = false;
  metadata.flat_layout_complete = false;
  RecoveredSdk sdk{"linux-x86_64", "typed-fixture", "fixture", std::span(&metadata,1), {}, {}};
  GameApi game(0, profile);
  std::string error;
  const auto construct = [](void* destination) {
    ++constructions;
    new (destination) Command(reinterpret_cast<std::uintptr_t>(table.data()));
  };
  {
    auto builder = NativeCommandBuilder::CreateFromConstructor(game, sdk, metadata.name, construct, error);
    ok &= Expect(builder != nullptr, error.c_str());
    if (builder) {
      ok &= Expect(builder->ReleaseForSubmission() == nullptr, "unvalidated raw object released");
      ok &= Expect(builder->IsValid(), "raw object IsValid failed");
      void* object = builder->ReleaseForSubmission();
      ok &= Expect(object != nullptr && !builder->owns_command(), "raw ownership transfer failed");
      if (object) Destroy(object);
    }
  }
  ok &= Expect(allocations == 1 && constructions == 1 && destructions == 1,
               "raw lifecycle did not construct/destroy exactly once without Factory");
  factory_call[1] ^= 1;
  ok &= Expect(!NativeCommandBuilder::CreateFromConstructor(game, sdk, metadata.name, construct, error),
               "changed allocator callsite accepted");
  factory_call = factory_expected;
  clone_call[1] ^= 1;
  ok &= Expect(!NativeCommandBuilder::CreateFromConstructor(game, sdk, metadata.name, construct, error),
               "changed clone callsite accepted");
  clone_call = clone_expected;
  allocator_prefix ^= 1;
  ok &= Expect(!NativeCommandBuilder::CreateFromConstructor(game, sdk, metadata.name, construct, error),
               "changed allocator instruction accepted");
  allocator_prefix ^= 1;
  metadata.deleting_destructor_slot = 0;
  ok &= Expect(!NativeCommandBuilder::CreateFromConstructor(game, sdk, metadata.name, construct, error),
               "non-deleting destructor accepted");
  metadata.deleting_destructor_slot = 1;
  ok &= Expect(allocations == 1, "failed preflight allocated native memory");
  try {
    (void)NativeCommandBuilder::CreateFromConstructor(game, sdk, metadata.name,
        [](void*) { throw std::runtime_error("fixture constructor failed"); }, error);
    ok &= Expect(false, "constructor failure swallowed");
  } catch (const std::runtime_error&) {
    ok &= Expect(destructions == 1, "partially initialized object was destroyed");
    ::operator delete(last_allocation); // Fixture owns its deliberate quarantine.
  }
  return ok ? 0 : 1;
}
