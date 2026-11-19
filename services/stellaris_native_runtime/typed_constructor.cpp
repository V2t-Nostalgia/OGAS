#include "iag_native_runtime/typed_constructor.h"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstring>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <vector>

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/command_producers.h"
#include "iag_native_runtime/native_reason.h"
#include "iag_native_runtime/native_object_query.h"
#include "iag_native_runtime/serialization_probe.h"

#if defined(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
#include IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER
#endif

namespace iag::native_runtime {
namespace {
template <typename T> T Read(const void* object, std::size_t offset) {
  T result{};
  std::memcpy(&result, static_cast<const unsigned char*>(object)+offset, sizeof(T));
  return result;
}
std::string Quote(std::string_view text) {
  constexpr char hex[] = "0123456789abcdef";
  std::string result = "\"";
  for (const unsigned char c : text) {
    if (c == '"' || c == '\\') { result += '\\'; result += static_cast<char>(c); }
    else if (c < 32U) { result += "\\u00"; result += hex[c >> 4U]; result += hex[c & 15U]; }
    else result += static_cast<char>(c);
  }
  return result+'"';
}
template <typename T> std::optional<T> Number(std::string_view text) {
  T value{};
  const auto result=std::from_chars(text.data(), text.data()+text.size(), value);
  if (result.ec != std::errc{} || result.ptr != text.data()+text.size()) return std::nullopt;
  return value;
}
StateQueryResult Gap(std::string_view reason) {
  return {"confirmed", "{\"status\":\"construction_gap\",\"reason\":"+Quote(reason)+
      ",\"submitted\":false,\"effects_verified\":false}", "typed_constructor_not_invoked"};
}
bool Exact(const GameApi& game, const TypedConstructorProfile& profile) {
  if (profile.signature.empty() || profile.signature.size()%2U || profile.signature.size()>32768U) return false;
  const auto* code=reinterpret_cast<const unsigned char*>(game.Address(profile.constructor_rva));
  const auto nibble=[](char c) { return c>='0' && c<='9' ? c-'0' : c-'a'+10; };
  if (!game.IsTextPointer(code) || !game.IsTextPointer(code+profile.signature.size()/2U-1U)) return false;
  for (std::size_t i=0; i<profile.signature.size()/2U; ++i) {
    if (code[i] != (nibble(profile.signature[i*2U])<<4U | nibble(profile.signature[i*2U+1U]))) return false;
  }
  return true;
}
bool SinglePlayer(const GameApi& game) {
  const auto& q=game.profile().producer_queries;
  if (!q.current_in_game_idler || !q.in_game_idler_vtable) return false;
  const auto* global=reinterpret_cast<const void*>(game.Address(q.current_in_game_idler));
  if (!game.IsModulePointer(global)) return false;
  const auto* idler=Read<const void*>(global,0U);
  return idler && Read<std::uintptr_t>(idler,0U)==game.Address(q.in_game_idler_vtable)
      && Read<unsigned char>(idler,0x180U)==0U;
}
bool Fixture(const GameApi& game, const RecoveredConstraintCandidate& candidate) {
  const auto* world=game.CurrentGameState();
  const auto offset=game.profile().claim_war_commands.current_game_date_offset;
  return world && offset && reinterpret_cast<std::uintptr_t>(world)==candidate.expected_world
      && Read<std::uint32_t>(world,offset)==candidate.expected_date
      && NativeProducerFixturePaused(game)==true && SinglePlayer(game);
}
bool Digest(std::string_view value) {
  return value.size()==64U && std::all_of(value.begin(),value.end(),[](char c) {
    return (c>='0' && c<='9') || (c>='a' && c<='f');
  });
}
}

std::span<const TypedConstructorProfile> ExperimentalTypedConstructors() {
#if defined(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
  return generated_typed::kConstructors;
#else
  return {};
#endif
}

std::string_view ExperimentalTypedConstructorSdk() {
#if defined(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
  return generated_typed::kSdkFingerprint;
#else
  return {};
#endif
}

const TypedConstructorProfile* QualifiedTypedConstructor(
    const RecoveredSdk& sdk, std::string_view command,
    const RecoveredConstraintCandidate& candidate) {
  if (!candidate.constructor || candidate.sdk_fingerprint!=sdk.metadata_fingerprint ||
      sdk.metadata_fingerprint!=ExperimentalTypedConstructorSdk()) return nullptr;
  const auto& selection=*candidate.constructor;
  if (!Digest(selection.profile_sha256) || !Digest(selection.parameter_map_sha256)) return nullptr;
  const TypedConstructorProfile* selected=nullptr;
  for (const auto& profile : ExperimentalTypedConstructors()) {
    if (profile.command!=command || profile.constructor_rva!=selection.rva) continue;
    if (selected || profile.profile_sha256!=selection.profile_sha256 ||
        profile.parameter_map_sha256!=selection.parameter_map_sha256 ||
        profile.actor_field.empty() || !Digest(profile.actor_proof_sha256) ||
        profile.parameters.empty() || profile.parameters.size()!=candidate.bindings.size()) return nullptr;
    std::vector<std::string_view> names;
    for (const auto& parameter : profile.parameters) {
      if (parameter.field.empty() || parameter.field.starts_with("arg_") ||
          std::find(names.begin(),names.end(),parameter.field)!=names.end()) return nullptr;
      names.push_back(parameter.field);
      if (std::count_if(candidate.bindings.begin(),candidate.bindings.end(),[&](const auto& binding) {
            return binding.field==parameter.field;
          })!=1) return nullptr;
    }
    selected=&profile;
  }
  return selected;
}

std::unique_ptr<NativeCommandBuilder> ConstructTypedCommand(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command,
    const RecoveredConstraintCandidate& candidate, std::uintptr_t constructor_rva,
    bool semantic_fields, std::string& error) {
  const auto gap=[&](std::string_view reason)->std::unique_ptr<NativeCommandBuilder> {
    error=reason;
    return nullptr;
  };
  if (!SerializedBodyResearchEnabled() || sdk.platform!="linux-x86_64" ||
      sdk.platform!=game.profile().platform_id || sdk.build_id!=game.profile().build_id ||
      sdk.metadata_fingerprint!=ExperimentalTypedConstructorSdk() ||
      sdk.metadata_fingerprint!=candidate.sdk_fingerprint || !Fixture(game,candidate))
    return gap("typed_constructor_exact_armed_singleplayer_fixture_required");
  const TypedConstructorProfile* profile=nullptr;
  if (semantic_fields) {
    profile=QualifiedTypedConstructor(sdk,command,candidate);
  } else {
    for (const auto& row : ExperimentalTypedConstructors()) {
      if (row.command!=command || row.constructor_rva!=constructor_rva) continue;
      if (profile) return gap("typed_constructor_overload_selection_unresolved");
      profile=&row;
    }
  }
  const auto* metadata=FindRecoveredCommand(sdk,command);
  if (!profile || !metadata || profile->constructor_rva!=constructor_rva ||
      profile->class_name!=metadata->class_name || !profile->invoke ||
      profile->parameters.empty() || profile->parameters.size()>5U ||
      candidate.bindings.size()!=profile->parameters.size() || !Exact(game,*profile))
    return gap("typed_constructor_profile_arguments_or_signature_unavailable");
  std::vector<TypedConstructorValue> arguments(profile->parameters.size());
  std::vector<std::unique_ptr<NativeReason>> strings;
  for (std::size_t i=0; i<arguments.size(); ++i) {
    const auto& parameter=profile->parameters[i];
    const std::string name=semantic_fields ? std::string(parameter.field) : "arg_"+std::to_string(i);
    const auto binding=std::find_if(candidate.bindings.begin(),candidate.bindings.end(),
        [&](const auto& row){return row.field==name;});
    if (binding==candidate.bindings.end()) return gap("typed_constructor_argument_missing");
    auto& value=arguments[i];
    if (parameter.kind=="reference_value" || parameter.kind=="reference_const" || parameter.kind=="object_const") {
      const auto id=Number<std::uint32_t>(binding->value);
      const RecoveredObjectDatabase* db=nullptr;
      for (const auto& row : sdk.object_databases) if (row.class_name==parameter.native_type) {
        if (db) return gap("typed_constructor_reference_database_ambiguous");
        db=&row;
      }
      if (binding->storage_kind!="ref" || !id || *id==UINT32_MAX || !db)
        return gap("typed_constructor_current_full_reference_required");
      value.object=game.ResolvePdxObject({db->database_rva,db->null_rva,db->id_offset},*id);
      if (!value.object) return gap("typed_constructor_current_full_reference_required");
      value.reference.id=*id;
    } else if (parameter.kind=="text_const") {
      const auto text=DecodeRecoveredConstraintText(binding->value);
      if (binding->storage_kind!="string" || !text) return gap("typed_constructor_text_argument_invalid");
      strings.push_back(std::make_unique<NativeReason>(game,true,text->c_str()));
      value.text=strings.back()->get();
      if (!value.text) return gap("typed_constructor_native_cstring_unavailable");
    } else if (parameter.kind=="bool") {
      if (binding->storage_kind!="bool" || (binding->value!="0" && binding->value!="1"))
        return gap("typed_constructor_bool_argument_invalid");
      value.boolean=binding->value=="1";
    } else if (parameter.kind=="int32") {
      const auto number=Number<std::int32_t>(binding->value);
      if (binding->storage_kind!="i32" || !number) return gap("typed_constructor_int32_argument_invalid");
      value.integer=*number;
    } else return gap("typed_constructor_argument_binder_not_implemented");
  }
  if (!Fixture(game,candidate)) return gap("typed_constructor_fixture_changed_before_allocation");
  return NativeCommandBuilder::CreateFromConstructor(game,sdk,command,
      [&](void* destination){profile->invoke(game,profile->constructor_rva,destination,arguments);},error);
}

bool TypedConstructorActorMatches(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command,
    const RecoveredConstraintCandidate& candidate, std::string_view actor_field,
    std::uint32_t country) {
  const auto* profile=QualifiedTypedConstructor(sdk,command,candidate);
  if (!profile || profile->actor_field!=actor_field || !Digest(profile->actor_proof_sha256)) return false;
  constexpr std::string_view prefix="fleet_controller.";
  const bool controlled=actor_field.starts_with(prefix);
  const auto name=controlled ? actor_field.substr(prefix.size()) : actor_field;
  for (const auto& parameter : profile->parameters) {
    if (parameter.field!=name) continue;
    for (const auto& binding : candidate.bindings) {
      if (binding.field!=name || binding.storage_kind!="ref") continue;
      const auto ref=Number<std::uint32_t>(binding.value);
      if (!ref || *ref==UINT32_MAX) return false;
      if (!controlled) return parameter.native_type=="CCountry" && *ref==country;
      return parameter.native_type=="CFleet" &&
          NativeObjectCountryRef(game,sdk,parameter.native_type,*ref)==std::optional<std::uint32_t>{country};
    }
  }
  return false;
}

StateQueryResult ProbeTypedConstructor(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command,
    const RecoveredConstraintCandidate& candidate, std::uintptr_t constructor_rva) {
  if (!SerializedBodyResearchEnabled() || sdk.platform!="linux-x86_64" ||
      sdk.platform!=game.profile().platform_id || sdk.build_id!=game.profile().build_id ||
      sdk.metadata_fingerprint!=ExperimentalTypedConstructorSdk() ||
      sdk.metadata_fingerprint!=candidate.sdk_fingerprint || !Fixture(game,candidate))
    return Gap("typed_constructor_exact_armed_singleplayer_fixture_required");
  const TypedConstructorProfile* profile=nullptr;
  for (const auto& item : ExperimentalTypedConstructors()) {
    if (item.command==command && item.constructor_rva==constructor_rva) {
      if (profile) return Gap("typed_constructor_overload_selection_unresolved");
      profile=&item;
    }
  }
  const auto* metadata=FindRecoveredCommand(sdk,command);
  if (!profile || !metadata || profile->class_name!=metadata->class_name || !profile->invoke ||
      profile->parameters.empty() || profile->parameters.size()>5U ||
      candidate.bindings.size()!=profile->parameters.size() || !Exact(game,*profile))
    return Gap("typed_constructor_profile_arguments_or_signature_unavailable");
  std::string error, native_reason, comparison;
  std::unique_ptr<NativeCommandBuilder> builder;
  bool constructed=false, valid=false, destroyed=false;
  const auto begin=std::chrono::steady_clock::now();
  try {
    builder=ConstructTypedCommand(game,sdk,command,candidate,constructor_rva,false,error);
    if (!builder)
      return Gap(error);
    constructed=true;
    const auto token=game.FunctionAt<int (*)(const void*)>(metadata->token_getter_rva)(
        reinterpret_cast<const void*>(builder->evidence_identity()));
    const auto expected_token=metadata->token_global_rva ?
        Read<std::uint32_t>(reinterpret_cast<const void*>(game.Address(metadata->token_global_rva)),0U) : metadata->token;
    if (token!=static_cast<int>(expected_token)) throw std::runtime_error("typed_constructor_token_changed");
    valid=builder->IsValid(&native_reason);
    // External semantic args are not Writer provenance. IsValid-first remains
    // mandatory even though the constructor itself is native.
    if (valid) comparison=ProbeNativeSerializationRoundtrip(game,*builder,true);
    builder.reset();
    destroyed=true;
  } catch (const std::exception& exception) {
    const bool owned=builder && builder->owns_command();
    builder.reset();
    return {"confirmed", "{\"status\":\"call_exception\",\"reason\":"+Quote(exception.what())+
        ",\"constructed\":"+(constructed?"true":"false")+",\"destroyed\":"+(owned?"true":"false")+
        ",\"allocation_quarantine_possible\":true,\"submitted\":false}", "typed_constructor_native_exception"};
  }
  const bool stable=Fixture(game,candidate);
  std::ostringstream out;
  out << "{\"status\":\"typed_constructor_probe_complete\",\"construction_source\":\"native_typed_constructor\""
      << ",\"allocation_strategy\":\"native_operator_new\",\"factory_invoked\":false"
      << ",\"command_name\":" << Quote(command) << ",\"class_name\":" << Quote(metadata->class_name)
      << ",\"candidate_identity\":" << Quote(candidate.identity)
      << ",\"constructor_rva\":" << profile->constructor_rva
      << ",\"world_identity\":" << candidate.expected_world << ",\"game_date\":" << candidate.expected_date
      << ",\"fixture_unchanged\":" << (stable?"true":"false")
      << ",\"native_is_valid\":" << (stable?(valid?"true":"false"):"null")
      << ",\"native_reason\":" << Quote(native_reason) << ",\"constructed\":" << (constructed?"true":"false")
      << ",\"destroyed\":" << (destroyed?"true":"false")
      << ",\"serialization_comparison\":" << (comparison.empty()?"null":comparison)
      << ",\"elapsed_us\":" << std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now()-begin).count()
      << ",\"submitted\":false,\"effects_verified\":false}";
  return {"confirmed",out.str(),"typed_constructor_validation_only_no_submission"};
}
}  // namespace iag::native_runtime
