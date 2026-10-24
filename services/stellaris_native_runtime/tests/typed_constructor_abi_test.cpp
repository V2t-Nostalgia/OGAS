#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

#include "iag_native_runtime/typed_constructor.h"
#if defined(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
#include IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER
#endif

#if defined(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
namespace {
using namespace iag::native_runtime;
struct Seen { std::uint32_t first=0, second=0; std::int32_t integer=0; bool a=false,b=false; const void* text=nullptr; };
void ValueText(void* destination, NativeReferenceValue first, const void* text) {
  auto& seen=*static_cast<Seen*>(destination); seen.first=first.id; seen.text=text;
}
void RefBoolRef(void* destination, const NativeReferenceValue* first, bool boolean, const NativeReferenceValue* second) {
  auto& seen=*static_cast<Seen*>(destination); seen.first=first->id; seen.second=second->id; seen.a=boolean;
}
void ValueValueInt(void* destination, NativeReferenceValue first, NativeReferenceValue second, std::int32_t integer) {
  auto& seen=*static_cast<Seen*>(destination); seen.first=first.id; seen.second=second.id; seen.integer=integer;
}
void RefValueBoolBool(void* destination, const NativeReferenceValue* first, NativeReferenceValue second, bool a, bool b) {
  auto& seen=*static_cast<Seen*>(destination); seen.first=first->id; seen.second=second.id; seen.a=a; seen.b=b;
}
}
#endif

int main() {
#if !defined(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
  std::cout << "No external generated constructor profile: ABI experiment skipped\n";
  return 77;
#else
  using namespace iag::native_runtime;
  BuildProfile build{};
  GameApi game(0U,build);
  std::array<bool,4> exercised{};
  const std::string text="constructor CString pointer identity";
  for (const auto& profile : generated_typed::kConstructors) {
    std::string signature;
    for (const auto& parameter : profile.parameters) {
      if (!signature.empty()) signature+=',';
      signature+=parameter.kind;
    }
    std::array<TypedConstructorValue,5> args{};
    args[0].reference.id=0x81234567U;
    Seen seen;
    if (signature=="reference_value,text_const") {
      args[1].text=&text;
      profile.invoke(game,reinterpret_cast<std::uintptr_t>(&ValueText),&seen,args);
      if (seen.first!=args[0].reference.id || seen.text!=&text) throw std::runtime_error("ref-value/CString pointer ABI");
      exercised[0]=true;
    } else if (signature=="reference_const,bool,reference_const") {
      args[1].boolean=true; args[2].reference.id=0xfe123456U;
      profile.invoke(game,reinterpret_cast<std::uintptr_t>(&RefBoolRef),&seen,args);
      if (seen.first!=args[0].reference.id || !seen.a || seen.second!=args[2].reference.id)
        throw std::runtime_error("ref-const/bool/ref-const ABI");
      exercised[1]=true;
    } else if (signature=="reference_value,reference_value,int32") {
      args[1].reference.id=0xfe123456U; args[2].integer=-17;
      profile.invoke(game,reinterpret_cast<std::uintptr_t>(&ValueValueInt),&seen,args);
      if (seen.first!=args[0].reference.id || seen.second!=args[1].reference.id || seen.integer!=-17)
        throw std::runtime_error("ref-value/ref-value/int32 ABI");
      exercised[2]=true;
    } else if (signature=="reference_const,reference_value,bool,bool") {
      args[1].reference.id=0xfe123456U; args[2].boolean=true; args[3].boolean=false;
      profile.invoke(game,reinterpret_cast<std::uintptr_t>(&RefValueBoolBool),&seen,args);
      if (seen.first!=args[0].reference.id || seen.second!=args[1].reference.id || !seen.a || seen.b)
        throw std::runtime_error("ref-const/ref-value/bool/bool ABI");
      exercised[3]=true;
    }
  }
  for (const bool tested : exercised) if (!tested) throw std::runtime_error("target signature class absent from generated profile");
  std::cout << "4 generated signature classes preserve full refs, const-reference pointers, CString pointer, bool and signed int\n";
  return 0;
#endif
}
