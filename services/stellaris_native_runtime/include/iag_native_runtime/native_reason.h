#pragma once

#include <string>
#include <vector>

#include "iag_native_runtime/game_api.h"

namespace iag::native_runtime {

// The engine constructs and destroys its CString; no owning layout is forged.
class NativeReason final {
 public:
  explicit NativeReason(const GameApi& game, bool enabled = true, const char* initial_text = "") : game_(game) {
    if (!enabled) return;
    const auto& c = game.profile().c_string;
    if (c.object_size == 0U || c.object_size > 256U || c.construct == 0U ||
        c.destroy == 0U || c.get_tchar_ptr == 0U || c.get_size == 0U) return;
    for (const auto rva : {c.construct, c.destroy, c.get_tchar_ptr, c.get_size}) {
      if (!game.IsTextPointer(reinterpret_cast<const void*>(game.Address(rva)))) return;
    }
    storage_.resize(c.object_size);
    game.FunctionAt<void (*)(void*, const char*)>(c.construct)(storage_.data(), initial_text);
    constructed_ = true;
  }
  ~NativeReason() {
    if (constructed_) game_.FunctionAt<void (*)(void*)>(game_.profile().c_string.destroy)(storage_.data());
  }
  NativeReason(const NativeReason&) = delete;
  NativeReason& operator=(const NativeReason&) = delete;
  void* get() { return constructed_ ? storage_.data() : nullptr; }
  std::string text() {
    if (!constructed_) return {};
    const auto& c = game_.profile().c_string;
    const auto size = game_.FunctionAt<int (*)(const void*)>(c.get_size)(storage_.data());
    if (size <= 0 || size > 4096) return {};
    const auto* data = game_.FunctionAt<const char* (*)(const void*)>(c.get_tchar_ptr)(storage_.data());
    return data != nullptr ? std::string(data, static_cast<std::size_t>(size)) : std::string{};
  }
 private:
  const GameApi& game_;
  std::vector<unsigned char> storage_;
  bool constructed_ = false;
};

}  // namespace iag::native_runtime
