#pragma once

#include <array>
#include <cstdint>
#include <span>
#include <string>
#include <string_view>

#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/sdk_probe.h"

namespace iag::native_runtime {

// SysV TPdxRef<T> by value is a four-byte, trivially copyable aggregate.
// const& uses a pointer to this value, never an object pointer or slot index.
struct NativeReferenceValue { std::uint32_t id = UINT32_MAX; };
static_assert(sizeof(NativeReferenceValue) == 4U);
struct TypedConstructorValue {
  NativeReferenceValue reference;
  const void* text = nullptr;
  const void* object = nullptr;
  std::int32_t integer = 0;
  bool boolean = false;
};
struct TypedConstructorParameter {
  std::string_view kind;
  std::string_view native_type;
  std::string_view parameter_type;
};
using TypedConstructorInvoker = void (*)(const GameApi&, std::uintptr_t, void*,
    std::span<const TypedConstructorValue>);
struct TypedConstructorProfile {
  std::string_view command;
  std::string_view class_name;
  std::uintptr_t constructor_rva;
  std::uintptr_t value_destructor_rva;
  std::string_view signature;
  std::span<const TypedConstructorParameter> parameters;
  TypedConstructorInvoker invoke;
};

[[nodiscard]] std::span<const TypedConstructorProfile> ExperimentalTypedConstructors();
[[nodiscard]] std::string_view ExperimentalTypedConstructorSdk();
// Runs only through the existing Idle validation lane. No transfer callback,
// Session Post or Action registration is reachable from this experiment.
[[nodiscard]] StateQueryResult ProbeTypedConstructor(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command,
    const RecoveredConstraintCandidate& candidate, std::uintptr_t constructor_rva);

}  // namespace iag::native_runtime
