#include "iag_native_runtime/serialization_probe.h"

#include <array>
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <memory>
#include <stdexcept>
#include <vector>
#include <bit>
#include <chrono>
#if !defined(_WIN32)
#include <dlfcn.h>
#endif

#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/command_body_scope.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/affordance_probe.h"

namespace iag::native_runtime {
namespace {

unsigned char Nibble(char c) {
  return static_cast<unsigned char>(c <= '9' ? c - '0' : c - 'a' + 10);
}

using CreateCommandBytesFn = void* (*)(const unsigned char*, unsigned int);

CreateCommandBytesFn Creator(const GameApi& game) {
  const auto& anchor = game.profile().serialization_io.creator;
  if (!anchor.rva || !anchor.prefix || std::strlen(anchor.prefix) != 32U) return nullptr;
  const auto entry = reinterpret_cast<void*>(game.Address(anchor.rva));
  const auto* bytes = static_cast<const unsigned char*>(entry);
  bool original = game.IsTextPointer(entry) && game.IsTextPointer(bytes + 15U);
  for (std::size_t i = 0; original && i < 16U; ++i) {
    original = bytes[i] == static_cast<unsigned char>((Nibble(anchor.prefix[i*2U]) << 4U) |
                                                     Nibble(anchor.prefix[i*2U+1U]));
  }
  if (original) return reinterpret_cast<CreateCommandBytesFn>(entry);
#if !defined(_WIN32)
  using ResolveFn = void* (*)(const void*, const char*);
  const auto resolve = reinterpret_cast<ResolveFn>(::dlsym(RTLD_DEFAULT, "iag_stellaris_command_probe_original_creator"));
  if (resolve) return reinterpret_cast<CreateCommandBytesFn>(resolve(entry, game.profile().build_id));
#endif
  return nullptr;
}

bool Exact(const GameApi& game) {
  if (game.profile().platform_id != std::string_view{"linux-x86_64"} || !Creator(game)) return false;
  const auto& b = game.profile().serialization_io;
  for (const auto& anchor : {b.blob_constructor, b.blob_destructor,
       b.file_constructor, b.file_destructor, b.writer_constructor,
       b.writer_destructor, b.write_command}) {
    if (!anchor.rva || !anchor.prefix || std::strlen(anchor.prefix) != 32U) return false;
    const auto* code = reinterpret_cast<const unsigned char*>(game.Address(anchor.rva));
    if (!game.IsTextPointer(code) || !game.IsTextPointer(code + 15U)) return false;
    for (std::size_t i = 0; i < 16U; ++i) {
      if (code[i] != static_cast<unsigned char>((Nibble(anchor.prefix[i*2U]) << 4U) |
                                                Nibble(anchor.prefix[i*2U+1U]))) return false;
    }
  }
  return true;
}

template <typename T>
T Read(const void* value, std::size_t offset) {
  T result{};
  std::memcpy(&result, static_cast<const unsigned char*>(value) + offset, sizeof(T));
  return result;
}

std::string Hex(const std::vector<unsigned char>& body) {
  constexpr char hex[] = "0123456789abcdef";
  std::string result;
  result.reserve(body.size()*2U);
  for (const auto byte : body) {
    result += hex[byte >> 4U];
    result += hex[byte & 15U];
  }
  return result;
}

class NativeWriter final {
 public:
  explicit NativeWriter(const GameApi& game) : game_(game) {
    game_.FunctionAt<void (*)(void*)>(game_.profile().serialization_io.blob_constructor.rva)(blob_.data());
    blob_ready_ = true;
    try {
      game_.FunctionAt<void (*)(void*, void*, int, int, bool)>(game_.profile().serialization_io.file_constructor.rva)(file_.data(), blob_.data(), 0, 1, false);
      file_ready_ = true;
      game_.FunctionAt<void (*)(void*, void*, bool)>(game_.profile().serialization_io.writer_constructor.rva)(writer_.data(), file_.data(), false);
      writer_ready_ = true;
    } catch (...) {
      Close();
      throw;
    }
  }
  ~NativeWriter() { Close(); }
  std::vector<unsigned char> Write(void* command, int token) {
    game_.FunctionAt<void (*)(void*, int, void*)>(game_.profile().serialization_io.write_command.rva)(writer_.data(), token, command);
    const auto bytes = Finish(8192U);
    return {bytes.begin(), bytes.end()};
  }
  NativeObjectBytes WriteMembers(void* object, std::uintptr_t rva, std::size_t budget,
      std::string_view mode, std::span<const CBinPath> paths,
      const std::function<void(std::size_t)>& observe_size, std::size_t response_budget) {
    const auto start = std::chrono::steady_clock::now();
    game_.FunctionAt<void (*)(void*, void*)>(rva)(object, writer_.data());
    const auto bytes = Finish(16U * 1024U * 1024U, observe_size, true);
    const auto written = std::chrono::steady_clock::now();
    auto result = BoundNativeObjectBytes(bytes, budget, mode, paths, response_budget);
    result.writer_elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(written-start).count();
    return result;
  }
 private:
  std::span<const unsigned char> Finish(std::size_t limit,
      const std::function<void(std::size_t)>& observe_size = {}, bool allow_empty_members = false) {
    // The caller owns CBlob; both native wrappers explicitly do not own it.
    game_.FunctionAt<void (*)(void*)>(game_.profile().serialization_io.writer_destructor.rva)(writer_.data());
    writer_ready_ = false;
    game_.FunctionAt<void (*)(void*)>(game_.profile().serialization_io.file_destructor.rva)(file_.data());
    file_ready_ = false;
    const auto* bytes = Read<const unsigned char*>(blob_.data(), 8U);
    const auto size = Read<std::int32_t>(blob_.data(), 0x14U);
    if (size >= 0 && observe_size) observe_size(static_cast<std::size_t>(size));
    // An object Writer may omit every member (e.g. an empty global market).
    // A serialized Command body still requires its complete nonempty framing.
    if (size == 0 && allow_empty_members) return {};
    if (!bytes || size <= 0 || static_cast<std::size_t>(size) > limit)
      throw std::runtime_error("serialization_body_outside_budget");
    return {bytes, static_cast<std::size_t>(size)};
  }
  void Close() {
    if (writer_ready_) game_.FunctionAt<void (*)(void*)>(game_.profile().serialization_io.writer_destructor.rva)(writer_.data());
    if (file_ready_) game_.FunctionAt<void (*)(void*)>(game_.profile().serialization_io.file_destructor.rva)(file_.data());
    if (blob_ready_) game_.FunctionAt<void (*)(void*)>(game_.profile().serialization_io.blob_destructor.rva)(blob_.data());
    writer_ready_ = file_ready_ = blob_ready_ = false;
  }
  const GameApi& game_;
  // CDummyServer uses rsp+0x50, rsp+0x68 and rsp+0x08 respectively:
  // eight-byte alignment is sufficient for all three native wrappers.
  alignas(8) std::array<unsigned char, 0x18> blob_{};
  alignas(8) std::array<unsigned char, 0xa0> file_{};
  alignas(8) std::array<unsigned char, 0x48> writer_{};
  bool blob_ready_ = false, file_ready_ = false, writer_ready_ = false;
};

}  // namespace

std::string SerializedBodySha256(std::span<const unsigned char> bytes) {
  constexpr std::array<std::uint32_t,64> k{
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
  std::array<std::uint32_t,8> h{0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
  std::vector<unsigned char> data(bytes.begin(),bytes.end());
  data.push_back(0x80);
  while(data.size()%64U != 56U) data.push_back(0);
  const auto bits=static_cast<std::uint64_t>(bytes.size())*8U;
  for(int i=7;i>=0;--i) data.push_back(static_cast<unsigned char>(bits>>(i*8)));
  for(std::size_t start=0;start<data.size();start+=64U) {
    std::array<std::uint32_t,64> w{};
    for(std::size_t i=0;i<16;++i) for(std::size_t j=0;j<4;++j) w[i]=(w[i]<<8U)|data[start+i*4U+j];
    for(std::size_t i=16;i<64;++i) {
      const auto s0=std::rotr(w[i-15],7)^std::rotr(w[i-15],18)^(w[i-15]>>3U);
      const auto s1=std::rotr(w[i-2],17)^std::rotr(w[i-2],19)^(w[i-2]>>10U);
      w[i]=w[i-16]+s0+w[i-7]+s1;
    }
    auto [a,b,c,d,e,f,g,v]=h;
    for(std::size_t i=0;i<64;++i) {
      const auto s1=std::rotr(e,6)^std::rotr(e,11)^std::rotr(e,25);
      const auto t1=v+s1+((e&f)^((~e)&g))+k[i]+w[i];
      const auto s0=std::rotr(a,2)^std::rotr(a,13)^std::rotr(a,22);
      const auto t2=s0+((a&b)^(a&c)^(b&c));
      v=g;g=f;f=e;e=d+t1;d=c;c=b;b=a;a=t1+t2;
    }
    h[0]+=a;h[1]+=b;h[2]+=c;h[3]+=d;h[4]+=e;h[5]+=f;h[6]+=g;h[7]+=v;
  }
  std::vector<unsigned char> digest;
  for(auto word:h) for(int i=3;i>=0;--i) digest.push_back(static_cast<unsigned char>(word>>(i*8)));
  return Hex(digest);
}

NativeObjectBytes BoundNativeObjectBytes(std::span<const unsigned char> bytes, std::size_t wire_budget,
    std::string_view mode, std::span<const CBinPath> paths, std::size_t response_budget) {
  if (!wire_budget || wire_budget > 524288U || bytes.size() > 16U * 1024U * 1024U ||
      (mode != "hash" && mode != "full" && mode != "paths") || (mode == "paths") != !paths.empty() ||
      response_budget < 4096U || response_budget > 2U*1024U*1024U)
    throw std::invalid_argument("native_object_serialization_budget_invalid");
  NativeObjectBytes result;
  std::size_t metadata = 2048U;
  for (const auto& path : paths) metadata += path.size()*6U+4U;
  if (metadata >= response_budget) throw std::invalid_argument("native_object_path_metadata_budget");
  result.effective_max_bytes = std::min(wire_budget, (response_budget-metadata)/2U);
  result.total_bytes = bytes.size();
  const auto digest_start = std::chrono::steady_clock::now();
  result.sha256 = SerializedBodySha256(bytes);
  const auto projected_start = std::chrono::steady_clock::now();
  result.digest_elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(projected_start-digest_start).count();
  if (mode != "paths") {
    const auto prefix = bytes.first(std::min(bytes.size(), result.effective_max_bytes));
    result.prefix.assign(prefix.begin(), prefix.end());
    result.truncated = prefix.size() != bytes.size();
    result.projection_elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now()-projected_start).count();
    return result;
  }
  const auto ranges = bytes.empty() ? std::optional<std::vector<CBinPathRange>>{std::vector<CBinPathRange>{}}
                                    : SelectCBinPaths(bytes, paths);
  if (!ranges) throw std::invalid_argument("native_object_path_framing_unresolved");
  result.matched_paths = ranges->size();
  std::size_t used = 0;
  for (const auto& range : *ranges) {
    const auto size = range.end-range.begin;
    const auto entry_metadata = 256U+range.path.size()*6U;
    if (size > result.effective_max_bytes-used ||
        metadata+entry_metadata+2U*(used+size) > response_budget) { result.truncated = true; continue; }
    const auto selected = bytes.subspan(range.begin, size);
    result.selections.push_back({range.path, range.begin, range.end, {selected.begin(), selected.end()}});
    used += size;
    metadata += entry_metadata;
  }
  for (const auto& path : paths)
    if (std::none_of(ranges->begin(), ranges->end(), [&](const auto& r) { return r.path == path; }))
      result.missing_paths.push_back(path);
  result.projection_elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now()-projected_start).count();
  return result;
}

NativeObjectBytes WriteNativeObjectMembers(
    const GameApi& game, void* object, std::uintptr_t qualified_writer_rva, std::size_t wire_budget,
    std::string_view mode, std::span<const CBinPath> paths, const std::function<void(std::size_t)>& observe_size,
    std::size_t response_budget) {
  if (!Exact(game) || !object || !wire_budget || wire_budget > 524288U)
    throw std::invalid_argument("native_object_writer_context_invalid");
  return NativeWriter(game).WriteMembers(object, qualified_writer_rva, wire_budget, mode, paths, observe_size, response_budget);
}

ReaderProbeResult RunOrderedReaderProbe(const ReaderProbeOperations& operations,
    BodyProvenance provenance, bool check_validity, const BodyProbeTrace& trace) {
  const auto stage=[&](std::string_view value){if(trace) trace(value);};
  if(provenance==BodyProvenance::kUntrusted && !check_validity)
    throw std::invalid_argument("untrusted_body_requires_is_valid");
  ReaderProbeResult result;
  stage("reader_enter");
  void* decoded=operations.create();
  stage("reader_return");
  if(!decoded) return result;
  const auto destroy=[&](void* value){stage("destroy_enter");operations.destroy(value);stage("destroy_return");};
  std::unique_ptr<void,decltype(destroy)> owner(decoded,destroy);
  result.created=true;
  operations.check_identity(decoded);
  stage("identity_checked");
  if(check_validity) {
    stage("is_valid_enter");
    result.valid=operations.is_valid(decoded);
    stage(*result.valid?"is_valid_true":"is_valid_false");
  }
  if(result.valid!=false || provenance!=BodyProvenance::kUntrusted) {
    stage("writer_enter");
    result.rewritten=operations.write(decoded);
    result.writer_invoked=true;
    stage("writer_return");
  }
  owner.reset();
  return result;
}

ReaderProbeResult RunProductionReaderProbe(const ReaderProbeOperations& operations, const BodyProbeTrace& trace) {
  return RunOrderedReaderProbe(operations,BodyProvenance::kUntrusted,true,trace);
}

std::string NativeSubmissionBodyEvidence(const GameApi& game, NativeCommandBuilder& source) {
  if(!Exact(game) || !source.owns_command() || !source.IsValid())
    return "{\"available\":false,\"reason\":\"submission_writer_requires_exact_valid_object\"}";
  const auto token=source.ResolvedToken();
  if(!token) return "{\"available\":false,\"reason\":\"submission_token_binding_unavailable\"}";
  const auto body=NativeWriter(game).Write(reinterpret_cast<void*>(source.evidence_identity()),
      static_cast<int>(*token));
  const auto members=CanonicalCommandMembers(body);
  if(!members) return "{\"available\":false,\"reason\":\"submission_member_scope_unsupported\"}";
  if((static_cast<std::uint32_t>(body[0]) | (static_cast<std::uint32_t>(body[1]) << 8U)) != *token)
    return "{\"available\":false,\"reason\":\"submission_writer_token_mismatch\"}";
  return "{\"available\":true,\"scope\":\""+std::string(kCommandMemberScope)+
      "\",\"command_token\":"+std::to_string(*token)+
      ",\"token_source\":\""+(source.metadata().token_global_rva ? "module_global" : "immediate")+
      "\",\"token_getter_rva\":"+std::to_string(source.metadata().token_getter_rva)+
      ",\"token_global_rva\":"+std::to_string(source.metadata().token_global_rva)+
      ",\"member_sha256\":\""+BodyDigestSha256(members->canonical)+
      "\",\"full_sha256\":\""+BodyDigestSha256(body)+"\",\"full_body_hex\":\""+Hex(body)+"\"}";
}

bool SerializedBodyResearchEnabled() {
#if defined(_WIN32)
  return false;
#else
  const char* enabled = std::getenv("IAG_NATIVE_RUNTIME_BODY_RESEARCH");
  return enabled && std::string_view(enabled) == "1";
#endif
}

std::optional<std::vector<unsigned char>> DecodeSerializedProbeBody(std::string_view hex) {
  if (hex.size() < 4U || hex.size() > 5120U || hex.size()%2U ||
      !std::all_of(hex.begin(), hex.end(), [](char c) {
        return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
      })) return std::nullopt;
  std::vector<unsigned char> result;
  result.reserve(hex.size()/2U);
  for (std::size_t i = 0; i < hex.size(); i += 2U) {
    result.push_back(static_cast<unsigned char>((Nibble(hex[i]) << 4U) | Nibble(hex[i+1U])));
  }
  return result;
}

std::string ProbeNativeSerializedBody(
    const GameApi& game, const RecoveredSdk& sdk, std::string_view command_name,
    std::string_view body_hex, bool check_validity, std::string_view provenance,
    std::string_view provenance_sha256, const BodyProbeTrace& trace,
    std::string_view affordance_family, std::uint32_t country) {
  if (!Exact(game) || sdk.build_id != game.profile().build_id)
    return "{\"status\":\"rejected\",\"reason\":\"exact_serialization_anchors_required\",\"submitted\":false}";
  const auto* metadata = FindRecoveredCommand(sdk, command_name);
  if (!affordance_family.empty() && (!check_validity || !metadata ||
      !QualifiedAffordanceLayout(*metadata,affordance_family)))
    return "{\"status\":\"rejected\",\"reason\":\"qualified_affordance_family_required\",\"submitted\":false}";
  const auto body = DecodeSerializedProbeBody(body_hex);
  if (!metadata || !body || metadata->token > UINT16_MAX ||
      (static_cast<unsigned int>((*body)[0]) | (static_cast<unsigned int>((*body)[1]) << 8U)) != metadata->token)
    return "{\"status\":\"rejected\",\"reason\":\"body_size_hex_or_token_mismatch\",\"submitted\":false}";
  const auto digest=SerializedBodySha256(*body);
  const bool trusted=provenance=="captured_native_writer" && provenance_sha256==digest;
  if ((!trusted && provenance!="untrusted") ||
      (provenance=="untrusted" && (!check_validity || provenance_sha256!="-")))
    return "{\"status\":\"rejected\",\"reason\":\"serialized_body_provenance_mismatch\",\"submitted\":false}";
  std::string affordance;
  std::int64_t reader_validate_ns = 0;
  const auto result=RunOrderedReaderProbe({
      [&](){return Creator(game)(body->data(),static_cast<unsigned int>(body->size()));},
      [&](void* value){
        if(Read<std::uintptr_t>(value,0U)!=game.Address(metadata->vtable_rva) ||
           game.FunctionAt<int (*)(const void*)>(metadata->token_getter_rva)(value)!=static_cast<int>(metadata->token))
          throw std::runtime_error("serialization_decoded_type_mismatch");},
      [&](void* value){
        const auto begin = std::chrono::steady_clock::now();
        const bool valid = game.IsCommandValid(value);
        reader_validate_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-begin).count();
        if (!affordance_family.empty()) {
          if (trace) trace("affordance_enter");
          affordance = ProbeQualifiedAffordance(game,sdk,*metadata,value,country,affordance_family);
          if (trace) trace("affordance_return");
        }
        return valid;
      },
      [&](void* value){return NativeWriter(game).Write(value,static_cast<int>(metadata->token));},
      [&](void* value){game.DestroyCommand(value);}},
      trusted?BodyProvenance::kCapturedNativeWriter:BodyProvenance::kUntrusted,check_validity,trace);
  if(!result.created) return "{\"status\":\"reader_returned_null\",\"submitted\":false}";
  const auto& repeated=result.rewritten;
  const std::string valid=result.valid.has_value()?(*result.valid?"true":"false"):"null";
  return "{\"status\":\"reader_probe_complete\",\"validated_object\":\"native_reader\","
      "\"construction_source\":\"captured_reader\",\"construction_attestation_revision\":1,"
      "\"command_name\":\""+std::string(metadata->name)+"\",\"class_name\":\""+std::string(metadata->class_name)+
      "\",\"build_id\":\""+std::string(sdk.build_id)+"\",\"sdk_fingerprint\":\""+std::string(sdk.metadata_fingerprint)+
      "\",\"country_id\":"+std::to_string(country)+
      ",\"vtable_rva\":"+std::to_string(metadata->vtable_rva)+
      ",\"object_size\":"+std::to_string(metadata->size)+
      ",\"deleting_destructor_rva\":"+std::to_string(metadata->deleting_destructor_rva)+
      ",\"structure_checked\":true,\"constructed\":true,\"is_valid_first\":"+(check_validity?"true":"false")+
      ",\"validator_kind\":\""+(metadata->context_free_validator?std::string("context_free_constant"):std::string("native_predicate"))+"\","
      "\"input_body_hex\":\"" + Hex(*body) + "\",\"reserialized_body_hex\":\"" + Hex(repeated) +
      "\",\"bytes_equal\":" + (result.writer_invoked?(*body == repeated ? "true" : "false"):"null") +
      ",\"body_provenance\":\""+std::string(provenance)+"\",\"provenance_sha256\":\""+digest+"\""+
      ",\"writer_invoked\":"+(result.writer_invoked?"true":"false")+
      ",\"body_token\":" + std::to_string(metadata->token) +
      ",\"native_is_valid\":" + valid +
      (affordance.empty() ? "" : ",\"affordance_observation\":"+affordance+",\"reader_validate_ns\":"+std::to_string(reader_validate_ns)) +
      ",\"destroyed\":true,\"submitted\":false,\"effects_verified\":false}";
}

std::string ProbeNativeSerializationRoundtrip(
    const GameApi& game, const NativeCommandBuilder& source, bool parameters_valid) {
  if (!Exact(game)) return "{\"status\":\"unavailable\",\"reason\":\"exact_serialization_anchors_required\"}";
  const auto& queries = game.profile().producer_queries;
  const auto* idler_global = reinterpret_cast<const void*>(game.Address(queries.current_in_game_idler));
  if (!queries.current_in_game_idler || !game.IsModulePointer(idler_global)) {
    return "{\"status\":\"unavailable\",\"reason\":\"single_player_identity_required\"}";
  }
  const auto* idler = Read<const void*>(idler_global, 0U);
  if (!idler || Read<std::uintptr_t>(idler, 0U) != game.Address(queries.in_game_idler_vtable) ||
      Read<unsigned char>(idler, 0x180U) != 0U) {
    return "{\"status\":\"unavailable\",\"reason\":\"single_player_identity_required\"}";
  }
  const auto& metadata = source.metadata();
  void* original = reinterpret_cast<void*>(source.evidence_identity());
  if (!source.owns_command() || Read<std::uintptr_t>(original, 0U) != game.Address(metadata.vtable_rva)) {
    throw std::runtime_error("serialization_source_type_changed");
  }
  const auto token = game.FunctionAt<int (*)(const void*)>(metadata.token_getter_rva)(original);
  const auto expected_token=metadata.token_global_rva ?
      Read<std::uint32_t>(reinterpret_cast<const void*>(game.Address(metadata.token_global_rva)),0U) : metadata.token;
  if (token != static_cast<int>(expected_token)) throw std::runtime_error("serialization_source_token_changed");
  const auto body = NativeWriter(game).Write(original, token);
  void* decoded = Creator(game)(
      body.data(), static_cast<unsigned int>(body.size()));
  if (!decoded) return "{\"status\":\"reader_returned_null\",\"submitted\":false}";
  const auto deleter = [&game](void* value) { game.DestroyCommand(value); };
  std::unique_ptr<void, decltype(deleter)> owner(decoded, deleter);
  if (Read<std::uintptr_t>(decoded, 0U) != game.Address(metadata.vtable_rva)) {
    throw std::runtime_error("serialization_decoded_type_mismatch");
  }
  // Never call a validator on an unpopulated factory default merely to collect
  // a true/false. Complex defaults may require non-null semantic references.
  const std::string valid = parameters_valid ? (game.IsCommandValid(decoded) ? "true" : "false") : "null";
  // This body was produced by the native Writer in this same request. It may
  // be rewritten for fidelity even if its current predicate is false.
  const auto repeated = NativeWriter(game).Write(decoded, token);
  owner.reset();
  return "{\"status\":\"roundtrip_complete\",\"native_writer_body_hex\":\"" + Hex(body) +
      "\",\"reserialized_body_hex\":\"" + Hex(repeated) + "\",\"bytes_equal\":" +
      (body == repeated ? "true" : "false") + ",\"decoded_type_matches\":true,\"destroyed\":true," +
      "\"native_is_valid\":" + valid + ",\"submitted\":false,\"effects_verified\":false}";
}
}  // namespace iag::native_runtime
