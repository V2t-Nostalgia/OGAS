#include "iag_native_runtime/native_navigation.h"

#include <array>
#include <charconv>
#include <cstring>
#include <functional>
#include <sstream>
#include <vector>
#include "iag_native_runtime/command_builder.h"
#include "iag_native_runtime/command_producers.h"
#include "iag_native_runtime/game_api.h"
#include "iag_native_runtime/native_reason.h"
#include "iag_native_runtime/sdk_metadata.h"

namespace iag::native_runtime {
namespace {
template <typename T> T Read(const void* object, std::size_t offset) {
  T value{};
  std::memcpy(&value, static_cast<const unsigned char*>(object)+offset, sizeof(T));
  return value;
}
bool Signature(const GameApi& game, const FunctionAnchor& anchor) {
  if (!anchor.offset || !anchor.prefix || !anchor.prefix_size) return false;
  const auto* bytes=reinterpret_cast<const unsigned char*>(game.Address(anchor.offset));
  return game.IsTextPointer(bytes) && game.IsTextPointer(bytes+anchor.prefix_size-1U) &&
      std::memcmp(bytes,anchor.prefix,anchor.prefix_size)==0;
}
bool ExactBuild(const GameApi& game, const RecoveredSdk& sdk) {
  return sdk.platform=="linux-x86_64" && sdk.platform==game.profile().platform_id &&
      sdk.build_id==game.profile().build_id;
}
StateQueryResult Reject(std::string reason) { return {"rejected", "{}", std::move(reason)}; }
struct PathLifetime {
  const GameApi& game;
  void* value;
  ~PathLifetime() { game.FunctionAt<void (*)(void*)>(game.profile().navigation.path_destroy.offset)(value); }
};
std::string Quote(std::string_view text) {
  constexpr char hex[]="0123456789abcdef";
  std::string result="\"";
  for (const unsigned char c : text) {
    if (c=='"' || c=='\\') { result+='\\'; result+=static_cast<char>(c); }
    else if (c<32U) { result+="\\u00"; result+=hex[c>>4U]; result+=hex[c&15U]; }
    else result+=static_cast<char>(c);
  }
  return result+'"';
}
const void* Object(const GameApi& game, const RecoveredSdk& sdk,
                   std::string_view type, std::uint32_t ref) {
  for (const auto& db : sdk.object_databases)
    if (db.class_name==type) return game.ResolvePdxObject({db.database_rva,db.null_rva,db.id_offset},ref);
  return nullptr;
}
std::optional<std::uint32_t> Identity(const GameApi& game, const RecoveredSdk& sdk,
                                     std::string_view type, const void* object) {
  if (!object) return std::nullopt;
  for (const auto& db : sdk.object_databases) {
    if (db.class_name!=type) continue;
    const auto ref=game.ReferenceForPdxObject({db.database_rva,db.null_rva,db.id_offset},object);
    // Native FindInSystem returns the class Null Object when no source exists.
    if (!ref || *ref==UINT32_MAX) return std::nullopt;
    return ref;
  }
  return std::nullopt;
}
struct NativeLifetime {
  const GameApi& game;
  void* value;
  std::uintptr_t destructor;
  ~NativeLifetime() { game.FunctionAt<void (*)(void*)>(destructor)(value); }
};
bool ActiveOrderAbi(const GameApi& game) {
  if (!Signature(game,game.profile().navigation.fleet_mobile) ||
      !Signature(game,game.profile().navigation.jump_construct) ||
      !Signature(game,game.profile().navigation.jump_ready) ||
      !Signature(game,game.profile().navigation.jump_possible) ||
      !Signature(game,game.profile().navigation.jump_clone) ||
      !Signature(game,game.profile().navigation.jump_destroy) ||
      !Signature(game,game.profile().navigation.queue_construct) ||
      !Signature(game,game.profile().navigation.queue_destroy) ||
      !Signature(game,game.profile().navigation.queue_valid) ||
      !Signature(game,game.profile().navigation.catapult_find) ||
      !Signature(game,game.profile().navigation.catapult_construct) ||
      !Signature(game,game.profile().navigation.catapult_ready) ||
      !Signature(game,game.profile().navigation.catapult_possible) ||
      !Signature(game,game.profile().navigation.catapult_destroy) ||
      !Signature(game,game.profile().navigation.catapult_clone) ||
      !Signature(game,game.profile().navigation.coordinate_to_galactic))
    return false;
  return true;
}
std::string ActiveMoves(const GameApi& game, const RecoveredSdk& sdk, const void* country,
                        const void* fleet, const void* origin, const void* target, std::uint32_t target_ref) {
  // UI OnClick 0x2dbe4d0/0x2dc16c0: typed order -> owned clone -> queue-mode 2
  // command. Here only IsValid is called; the stack command destroys its clone.
  if (!ActiveOrderAbi(game)) return "{\"status\":\"unqualified_abi\",\"execution_authorized\":false}";
  const bool mobile=game.FunctionAt<bool (*)(const void*)>(game.profile().navigation.fleet_mobile.offset)(fleet);
  const auto queue_check=[&](void* order,std::uintptr_t clone,NativeReason& reason) {
    void* owned=game.FunctionAt<void* (*)(const void*)>(clone)(order);
    if (!owned) return false;
    alignas(8) std::array<unsigned char,48> command{};
    game.FunctionAt<void (*)(void*,const void*,const void*,void*,int)>(game.profile().navigation.queue_construct.offset)(
        command.data(),country,fleet,owned,2);
    NativeLifetime lifetime{game,command.data(),game.profile().navigation.queue_destroy.offset};
    return game.FunctionAt<bool (*)(const void*,void*)>(game.profile().navigation.queue_valid.offset)(command.data(),reason.get());
  };
  std::ostringstream out;
  out << std::boolalpha << "{\"status\":\"native_predicates\",\"execution_authorized\":false,\"jump_drive\":{";
  {
    alignas(8) std::array<unsigned char,40> order{};
    game.FunctionAt<void (*)(void*,std::uint32_t)>(game.profile().navigation.jump_construct.offset)(order.data(),target_ref);
    NativeLifetime lifetime{game,order.data(),game.profile().navigation.jump_destroy.offset};
    NativeReason fleet_reason(game), target_reason(game), command_reason(game);
    const bool ready=game.FunctionAt<bool (*)(const void*,void*)>(game.profile().navigation.jump_ready.offset)(fleet,fleet_reason.get());
    const bool possible=game.FunctionAt<bool (*)(const void*,const void*,void*)>(game.profile().navigation.jump_possible.offset)(order.data(),fleet,target_reason.get());
    const bool valid=queue_check(order.data(),game.profile().navigation.jump_clone.offset,command_reason);
    out << "\"fleet_ready\":" << ready << ",\"target_possible\":" << possible
        << ",\"command_valid\":" << valid << ",\"fleet_mobile\":" << mobile << ",\"available_now\":" << (mobile&&ready&&possible&&valid)
        << ",\"fleet_reason\":" << Quote(fleet_reason.text()) << ",\"target_reason\":" << Quote(target_reason.text())
        << ",\"command_reason\":" << Quote(command_reason.text()) << ",\"combat_effect\":null";
    // CalcJumpDriveCooldown returns the maximum current ship cooldown in days,
    // or -1 when no ship has an active cooldown. It accepts a null tooltip.
    if (Signature(game,game.profile().navigation.jump_cooldown)) {
      const auto days=game.FunctionAt<int (*)(const void*,void*)>(game.profile().navigation.jump_cooldown.offset)(fleet,nullptr);
      if (days>=-1) {
        out << ",\"cooldown_active\":" << (days>=0) << ",\"cooldown_remaining_days\":";
        if (days<0) out << "null"; else out << days;
      }
    }
    out << '}';
  }
  out << ",\"quantum_catapult\":{";
  const auto* mega=game.FunctionAt<const void* (*)(const void*,const void*)>(game.profile().navigation.catapult_find.offset)(origin,country);
  const auto mega_ref=Identity(game,sdk,"CMegaStructure",mega);
  out << "\"source_available\":" << mega_ref.has_value();
  if (mega_ref) {
    // Same native galactic-coordinate selection as the UI. No generated coordinates.
    const auto* provider_vtable=Read<const std::uintptr_t*>(target,0U);
    if (!game.IsModulePointer(provider_vtable) ||
        !game.IsTextPointer(reinterpret_cast<const void*>(provider_vtable[0x58U/8U])))
      return "{\"status\":\"unqualified_coordinate\",\"execution_authorized\":false}";
    const auto* coordinate=reinterpret_cast<const void* (*)(const void*)>(provider_vtable[0x58U/8U])(target);
    const auto* galactic=game.FunctionAt<const void* (*)(const void*)>(game.profile().navigation.coordinate_to_galactic.offset)(coordinate);
    alignas(8) std::array<unsigned char,184> order{};
    game.FunctionAt<void (*)(void*,std::uint32_t,const void*)>(game.profile().navigation.catapult_construct.offset)(order.data(),*mega_ref,galactic);
    NativeLifetime lifetime{game,order.data(),game.profile().navigation.catapult_destroy.offset};
    NativeReason fleet_reason(game), target_reason(game), command_reason(game);
    const bool ready=game.FunctionAt<bool (*)(const void*,void*)>(game.profile().navigation.catapult_ready.offset)(fleet,fleet_reason.get());
    const bool possible=game.FunctionAt<bool (*)(const void*,const void*,void*)>(game.profile().navigation.catapult_possible.offset)(order.data(),fleet,target_reason.get());
    const bool valid=queue_check(order.data(),game.profile().navigation.catapult_clone.offset,command_reason);
    out << ",\"source_ref\":" << *mega_ref << ",\"fleet_ready\":" << ready << ",\"target_possible\":" << possible
        << ",\"command_valid\":" << valid << ",\"fleet_mobile\":" << mobile << ",\"available_now\":" << (mobile&&ready&&possible&&valid)
        << ",\"fleet_reason\":" << Quote(fleet_reason.text()) << ",\"target_reason\":" << Quote(target_reason.text())
        << ",\"command_reason\":" << Quote(command_reason.text()) << ",\"scatter_radius_raw\":" << Read<std::int64_t>(order.data(),0x68U)
        << ",\"scatter_scale\":100000,\"arrival_system_guaranteed\":false";
  } else out << ",\"available_now\":false,\"reason\":\"native_no_usable_catapult_in_current_system\"";
  out << "}}";
  return out.str();
}

// The visitor cannot retain the borrowed stack order. Native Clone creates the
// allocation owned by CQueueFleetOrderCommand; value destructors release both
// successful validation and rejected construction paths without a Post.
using OrderVisitor=std::function<bool(const void*,const void*,const void*,std::uintptr_t)>;
NativeProducerCandidate WithFleetOrder(const GameApi& game,const RecoveredSdk& sdk,std::uint32_t actor,
    const std::array<std::uint32_t,3>& request,const OrderVisitor& visitor) {
  NativeProducerCandidate result;
  result.source="controlled_fleet_typed_active_order";
  result.country_id=actor; result.fleet_order_mode=request[0];
  result.fleet_id=request[1]; result.destination_id=request[2]; result.candidate_count=1;
  if (!ExactBuild(game,sdk) ||
      request[0]>1U || !ActiveOrderAbi(game)) {
    result.reason="native_fleet_order_exact_abi_required"; return result;
  }
  const auto* country=Object(game,sdk,"CCountry",actor);
  const auto* fleet=Object(game,sdk,"CFleet",request[1]);
  const auto* target=Object(game,sdk,"CGalacticObject",request[2]);
  if (!country || !fleet || !target || game.FleetControllerRef(fleet)!=std::optional<std::uint32_t>{actor}) {
    result.reason="native_fleet_order_reference_or_controller_mismatch"; return result;
  }
  // This capability operates mobile fleets. Queue IsValid alone also accepts
  // some orbital stations; preserve that distinction instead of teleporting them.
  if (!game.FunctionAt<bool (*)(const void*)>(game.profile().navigation.fleet_mobile.offset)(fleet)) {
    result.reason="native_fleet_order_requires_mobile_fleet"; return result;
  }
  const auto& bindings=game.profile().move_fleet;
  const auto* origin=game.FunctionAt<const void* (*)(const void*)>(bindings.fleet_get_coordinate_origin)(fleet);
  const auto origin_ref=Identity(game,sdk,"CGalacticObject",origin);
  if (!origin_ref || *origin_ref==request[2]) {
    result.reason="native_fleet_order_current_or_unresolved_origin"; return result;
  }
  alignas(8) std::array<unsigned char,184> order{};
  std::uintptr_t destructor=0U, clone=0U;
  if (request[0]==0U) {
    game.FunctionAt<void (*)(void*,std::uint32_t)>(game.profile().navigation.jump_construct.offset)(order.data(),request[2]);
    destructor=game.profile().navigation.jump_destroy.offset; clone=game.profile().navigation.jump_clone.offset;
  } else {
    const auto* source=game.FunctionAt<const void* (*)(const void*,const void*)>(game.profile().navigation.catapult_find.offset)(origin,country);
    const auto source_ref=Identity(game,sdk,"CMegaStructure",source);
    if (!source_ref) { result.reason="native_no_usable_catapult_in_current_system"; return result; }
    result.source_megastructure_id=*source_ref;
    const auto* table=Read<const std::uintptr_t*>(target,0U);
    if (!game.IsModulePointer(table) || !game.IsTextPointer(reinterpret_cast<const void*>(table[0x58U/8U]))) {
      result.reason="native_fleet_order_coordinate_abi_required"; return result;
    }
    const auto* coordinate=reinterpret_cast<const void* (*)(const void*)>(table[0x58U/8U])(target);
    const auto* galactic=game.FunctionAt<const void* (*)(const void*)>(game.profile().navigation.coordinate_to_galactic.offset)(coordinate);
    game.FunctionAt<void (*)(void*,std::uint32_t,const void*)>(game.profile().navigation.catapult_construct.offset)(order.data(),*source_ref,galactic);
    destructor=game.profile().navigation.catapult_destroy.offset; clone=game.profile().navigation.catapult_clone.offset;
  }
  NativeLifetime lifetime{game,order.data(),destructor};
  NativeReason fleet_reason(game),target_reason(game);
  const bool ready=game.FunctionAt<bool (*)(const void*,void*)>(request[0]==0U?game.profile().navigation.jump_ready.offset:game.profile().navigation.catapult_ready.offset)(fleet,fleet_reason.get());
  const bool possible=game.FunctionAt<bool (*)(const void*,const void*,void*)>(request[0]==0U?game.profile().navigation.jump_possible.offset:game.profile().navigation.catapult_possible.offset)(
      order.data(),fleet,target_reason.get());
  result.query_calls=2;
  result.native_rule_valid=ready&&possible;
  const std::string mode=request[0]==0U?"jump":"catapult";
  result.identity="native_fleet_order."+mode+'.'+std::to_string(request[1])+'.'+std::to_string(request[2])+
      ";country="+std::to_string(actor)+";origin="+std::to_string(*origin_ref)+
      ";source="+std::to_string(result.source_megastructure_id)+";queue=2";
  if (!ready || !possible) {
    result.reason="native_fleet_order_rule_rejected: "+fleet_reason.text()+"; "+target_reason.text(); return result;
  }
  if (Object(game,sdk,"CFleet",request[1])!=fleet || Object(game,sdk,"CGalacticObject",request[2])!=target ||
      game.FleetControllerRef(fleet)!=std::optional<std::uint32_t>{actor} ||
      game.FunctionAt<const void* (*)(const void*)>(bindings.fleet_get_coordinate_origin)(fleet)!=origin) {
    result.reason="native_fleet_order_context_changed"; return result;
  }
  if (visitor && !visitor(country,fleet,order.data(),clone)) result.reason="native_fleet_order_population_failed";
  return result;
}
}

NativeProducerCandidate ResolveNativeFleetOrderTarget(const GameApi& game,const RecoveredSdk& sdk,
    const RecoveredCommand& command,std::uint32_t actor,const std::array<std::uint32_t,3>& request) {
  if (command.class_name!="CQueueFleetOrderCommand" || command.size!=48U || command.vtable_rva!=game.profile().navigation.queue_vtable) {
    NativeProducerCandidate result; result.reason="native_fleet_order_command_abi_required"; return result;
  }
  return WithFleetOrder(game,sdk,actor,request,{});
}

bool NativeFleetOrderAvailable(const GameApi& game,const RecoveredSdk& sdk) {
  return ExactBuild(game,sdk) &&
      ActiveOrderAbi(game);
}

bool PopulateNativeFleetOrder(const GameApi& game,const RecoveredSdk& sdk,const NativeProducerCandidate& candidate,
    NativeCommandBuilder& builder,std::string& error) {
  if (!candidate.fleet_order_mode || builder.metadata().class_name!="CQueueFleetOrderCommand" ||
      builder.metadata().size!=48U || builder.metadata().vtable_rva!=game.profile().navigation.queue_vtable) {
    error="native_fleet_order_command_abi_required"; return false;
  }
  bool matches=false;
  const auto current=WithFleetOrder(game,sdk,candidate.country_id,
      {*candidate.fleet_order_mode,candidate.fleet_id,candidate.destination_id},
      [&](const void* country,const void* fleet,const void* order,std::uintptr_t clone) {
        return builder.ReconstructFromProducer(game.profile().navigation.queue_destroy.offset,[&](void* destination) {
          void* owned=game.FunctionAt<void* (*)(const void*)>(clone)(order);
          game.FunctionAt<void (*)(void*,const void*,const void*,void*,int)>(game.profile().navigation.queue_construct.offset)(destination,country,fleet,owned,2);
          matches=owned && Read<std::uintptr_t>(destination,0U)==game.Address(game.profile().navigation.queue_vtable) &&
              Read<std::uint32_t>(destination,0x1cU)==2U &&
              Read<std::uint32_t>(destination,0x20U)==candidate.country_id &&
              Read<std::uint32_t>(destination,0x24U)==candidate.fleet_id && Read<void*>(destination,0x28U)==owned;
        },error);
      });
  if (!current.reason.empty() || current.identity!=candidate.identity || !matches) {
    if (error.empty()) error=current.reason.empty()?"native_fleet_order_identity_changed":current.reason;
    return false;
  }
  return true;
}

std::optional<std::uint32_t> ParseNavigationTarget(std::string_view value) {
  if (value.empty() || value.size()>10U || (value.size()>1U && value.front()=='0')) return std::nullopt;
  std::uint32_t result{};
  const auto [end, error]=std::from_chars(value.data(),value.data()+value.size(),result);
  if (error!=std::errc{} || end!=value.data()+value.size() || result==UINT32_MAX) return std::nullopt;
  return result;
}

bool NativeNavigationAvailable(const GameApi& game, const RecoveredSdk& sdk) {
  const auto& n=game.profile().navigation;
  return ExactBuild(game,sdk) && Signature(game,n.path_construct) &&
      Signature(game,n.path_destroy) && Signature(game,n.path_days) &&
      Signature(game,n.path_extra) && Signature(game,n.path_access) &&
      Signature(game,n.bypass_extra) && Signature(game,n.bypass_usable) &&
      Signature(game,n.calculate_ftl_point);
}

StateQueryResult InspectNativeNavigation(const GameApi& game, const RecoveredSdk& sdk,
    std::uint32_t actor, std::uint32_t fleet_ref, std::uint32_t target_ref) {
  // Complete ABI/lifetime evidence is archived in ftl-native-20261111-01.
  // The non-deleting destructor frees the native node array, not this stack value.
  if (!NativeNavigationAvailable(game,sdk)) return Reject("native_navigation_exact_abi_required");
  const auto& bindings=game.profile().move_fleet;
  const auto* fleet=game.ResolvePdxObject(bindings.fleets,fleet_ref);
  const auto* target=game.ResolvePdxObject(bindings.galactic_objects,target_ref);
  const auto* country=Object(game,sdk,"CCountry",actor);
  if (!fleet || !target || !country) return Reject("native_navigation_reference_stale");
  if (game.FleetControllerRef(fleet)!=std::optional<std::uint32_t>{actor})
    return Reject("native_navigation_controller_mismatch");
  // Existing qualified origin getter and native point selector. No supplied coordinates.
  const auto* origin=game.FunctionAt<const void* (*)(const void*)>(bindings.fleet_get_coordinate_origin)(fleet);
  const auto origin_ref=game.ReferenceForPdxObject(bindings.galactic_objects,origin);
  if (!origin_ref || *origin_ref==UINT32_MAX) return Reject("native_navigation_no_current_system");
  const auto* from=static_cast<const unsigned char*>(fleet)+0x580U;
  if (Read<std::uintptr_t>(from,0U)!=game.Address(game.profile().navigation.coordinate_vtable) || Read<std::uint32_t>(from,0x20U)!=*origin_ref)
    return Reject("native_navigation_coordinate_mismatch");
  alignas(8) std::array<unsigned char,40> point{};
  game.FunctionAt<void (*)(void*,const void*,const void*)>(game.profile().navigation.calculate_ftl_point.offset)(point.data(),target,origin);
  if (Read<std::uintptr_t>(point.data(),0U)!=game.Address(game.profile().navigation.coordinate_vtable) || Read<std::uint32_t>(point.data(),0x20U)!=target_ref)
    return Reject("native_navigation_destination_mismatch");
  alignas(8) std::array<unsigned char,40> path{};
  game.FunctionAt<void (*)(void*,const void*,const void*,const void*)>(game.profile().navigation.path_construct.offset)(path.data(),from,point.data(),fleet);
  PathLifetime lifetime{game,path.data()};
  const auto count=Read<std::int32_t>(path.data(),0x1cU);
  const auto* nodes=Read<const unsigned char*>(path.data(),0x10U);
  if (Read<std::uintptr_t>(path.data(),0U)!=game.Address(game.profile().navigation.path_vtable) || count<0 || count>4096 || (count && !nodes))
    return Reject("native_navigation_path_outside_budget");
  // CalcEstimatedDays writes the cumulative time BEFORE processing each node.
  std::vector<std::int64_t> before_node_days(static_cast<std::size_t>(count));
  const auto days=game.FunctionAt<std::int64_t (*)(const void*,const void*,std::int64_t*)>(game.profile().navigation.path_days.offset)(
      path.data(),fleet,before_node_days.empty()?nullptr:before_node_days.data());
  const bool access=game.FunctionAt<bool (*)(const void*,const void*)>(game.profile().navigation.path_access.offset)(path.data(),fleet);
  std::ostringstream out;
  out << "{\"schema\":\"ogas.native_navigation.v1\",\"native_type\":\"CFleet\",\"reference\":" << fleet_ref
      << ",\"operation\":\"navigation\",\"accessor\":\"" << target_ref << "\",\"sdk_fingerprint\":\""
      << sdk.metadata_fingerprint << "\",\"resolved\":true,\"submitted\":false,\"origin_system_id\":" << *origin_ref
      << ",\"destination_system_id\":" << target_ref << ",\"native_path_found\":" << (count?"true":"false")
      << ",\"native_path_access\":" << (access?"true":"false")
      << ",\"estimated_days_raw\":" << days << ",\"estimated_days_scale\":100000,\"nodes\":[";
  for (std::int32_t i=0;i<count;++i) {
    const auto* node=nodes+static_cast<std::size_t>(i)*0x30U;
    const auto system=Read<std::uint32_t>(node,0x20U);
    if (Read<std::uintptr_t>(node,0U)!=game.Address(game.profile().navigation.coordinate_vtable) || !game.ResolvePdxObject(bindings.galactic_objects,system))
      return Reject("native_navigation_path_reference_invalid");
    if (i) out << ',';
    const auto bypass_ref=Read<std::uint32_t>(node,0x2cU);
    const auto* bypass=Object(game,sdk,"CBypass",bypass_ref);
    out << "{\"system_id\":" << system << ",\"native_method\":" << Read<std::uint32_t>(node,0x28U)
        << ",\"bypass_ref\":" << bypass_ref
        << ",\"cumulative_before_node_days_raw\":" << before_node_days[static_cast<std::size_t>(i)]
        << ",\"bypass\":";
    if (bypass) {
      const auto* type=Read<const unsigned char*>(bypass,0x50U);
      const auto& c=game.profile().c_string;
      const auto size=type?game.FunctionAt<int (*)(const void*)>(c.get_size)(type+0x18U):0;
      if (size<=0 || size>160) return Reject("native_navigation_bypass_definition_unavailable");
      const auto* key=game.FunctionAt<const char* (*)(const void*)>(c.get_tchar_ptr)(type+0x18U);
      if (!key || Read<unsigned char>(bypass,0x68U)>1U) return Reject("native_navigation_bypass_state_invalid");
      const bool usable=game.FunctionAt<bool (*)(const void*,const void*)>(game.profile().navigation.bypass_usable.offset)(bypass,country);
      out << "{\"type\":" << Quote(std::string_view(key,static_cast<std::size_t>(size)))
          << ",\"active\":" << (Read<unsigned char>(bypass,0x68U)?"true":"false")
          << ",\"pathfind_usable\":" << (usable?"true":"false") << '}';
    } else out << "null";
    out << '}';
  }
  if (count && Read<std::uint32_t>(nodes+static_cast<std::size_t>(count-1)*0x30U,0x20U)!=target_ref)
    return Reject("native_navigation_path_did_not_reach_target");
  const auto active_moves=ActiveMoves(game,sdk,country,fleet,origin,target,target_ref);
  if (game.ResolvePdxObject(bindings.fleets,fleet_ref)!=fleet || game.FleetControllerRef(fleet)!=std::optional<std::uint32_t>{actor} ||
      game.ResolvePdxObject(bindings.galactic_objects,target_ref)!=target ||
      Read<std::uint32_t>(from,0x20U)!=*origin_ref) return Reject("native_navigation_context_changed");
  out << "],\"active_jump_included\":false,\"catapult_included\":false,\"execution_authorized\":false"
      << ",\"active_moves\":" << active_moves << '}';
  return {"confirmed",out.str(),"native_navigation_non_submitting"};
}
}
