#include "iag_native_runtime/action.h"

#include <algorithm>
#include <charconv>
#include <mutex>
#include <sstream>
#include <utility>

#include "iag_native_runtime/version_profile.h"
#include "iag_native_runtime/sdk_metadata.h"
#include "iag_native_runtime/command_producers.h"

namespace iag::native_runtime {
namespace {

std::vector<const ActionDescriptor*>& MutableDescriptors() {
  static std::vector<const ActionDescriptor*> descriptors;
  return descriptors;
}

std::mutex& DescriptorMutex() {
  static std::mutex mutex;
  return mutex;
}

std::string JsonEscape(std::string_view value) {
  std::string escaped;
  escaped.reserve(value.size() + 8U);
  for (const unsigned char character : value) {
    switch (character) {
      case '\"':
        escaped += "\\\"";
        break;
      case '\\':
        escaped += "\\\\";
        break;
      case '\b':
        escaped += "\\b";
        break;
      case '\f':
        escaped += "\\f";
        break;
      case '\n':
        escaped += "\\n";
        break;
      case '\r':
        escaped += "\\r";
        break;
      case '\t':
        escaped += "\\t";
        break;
      default:
        if (character < 0x20U) {
          static constexpr char kHex[] = "0123456789abcdef";
          escaped += "\\u00";
          escaped.push_back(kHex[character >> 4U]);
          escaped.push_back(kHex[character & 0x0fU]);
        } else {
          escaped.push_back(static_cast<char>(character));
        }
    }
  }
  return escaped;
}

std::string_view ParameterTypeName(ActionParameterType type) {
  switch (type) {
    case ActionParameterType::kUint32:
      return "uint32";
    case ActionParameterType::kUint64:
      return "uint64";
    case ActionParameterType::kString:
      return "string";
    case ActionParameterType::kBoolean:
      return "boolean";
  }
  return "unknown";
}

bool DescriptorLess(
    const ActionDescriptor* left,
    const ActionDescriptor* right) {
  if (left->action_type != right->action_type) {
    return left->action_type < right->action_type;
  }
  return left->action_version < right->action_version;
}

}  // namespace

ActionRegistration::ActionRegistration(
    const ActionDescriptor& descriptor) noexcept {
  std::lock_guard lock(DescriptorMutex());
  MutableDescriptors().push_back(&descriptor);
}

PrepareResult PrepareResult::Ready(void* command) {
  return {PreparationStatus::kReady, command, {}};
}

PrepareResult PrepareResult::Rejected(std::string detail) {
  return {PreparationStatus::kRejected, nullptr, std::move(detail)};
}

PrepareResult PrepareResult::Failed(std::string detail) {
  return {PreparationStatus::kFailed, nullptr, std::move(detail)};
}

bool IsSemanticToken(std::string_view value, std::size_t maximum) noexcept {
  if (value.empty() || value.size() > maximum) {
    return false;
  }
  return std::all_of(value.begin(), value.end(), [](unsigned char character) {
    return (character >= 'a' && character <= 'z') ||
           (character >= 'A' && character <= 'Z') ||
           (character >= '0' && character <= '9') || character == '_' ||
           character == '-' || character == '.' || character == ':';
  });
}

std::optional<std::uint32_t> ParseUint32(std::string_view value) noexcept {
  if (value.empty() || value.size() > 10U ||
      !std::all_of(value.begin(), value.end(), [](unsigned char character) {
        return character >= '0' && character <= '9';
      })) {
    return std::nullopt;
  }
  std::uint32_t parsed = 0;
  const auto result = std::from_chars(
      value.data(), value.data() + value.size(), parsed, 10);
  if (result.ec != std::errc{} || result.ptr != value.data() + value.size()) {
    return std::nullopt;
  }
  return parsed;
}

std::optional<std::uint64_t> ParseUint64(std::string_view value) noexcept {
  if (value.empty() || value.size() > 20U ||
      !std::all_of(value.begin(), value.end(), [](unsigned char character) {
        return character >= '0' && character <= '9';
      })) {
    return std::nullopt;
  }
  std::uint64_t parsed = 0;
  const auto result = std::from_chars(
      value.data(), value.data() + value.size(), parsed, 10);
  if (result.ec != std::errc{} || result.ptr != value.data() + value.size()) {
    return std::nullopt;
  }
  return parsed;
}

const ActionDescriptor* FindActionDescriptor(
    std::string_view action_type) noexcept {
  std::lock_guard lock(DescriptorMutex());
  const auto& descriptors = MutableDescriptors();
  const auto found = std::find_if(
      descriptors.begin(), descriptors.end(), [action_type](const auto* item) {
        return item != nullptr && item->action_type == action_type;
      });
  return found == descriptors.end() ? nullptr : *found;
}

std::vector<const ActionDescriptor*> RegisteredActionDescriptors() {
  std::lock_guard lock(DescriptorMutex());
  auto descriptors = MutableDescriptors();
  std::sort(descriptors.begin(), descriptors.end(), DescriptorLess);
  return descriptors;
}

bool ValidateActionDescriptors(std::string& error_detail) {
  const auto descriptors = RegisteredActionDescriptors();
  if (descriptors.empty()) {
    error_detail = "no_registered_actions";
    return false;
  }
  for (std::size_t index = 0; index < descriptors.size(); ++index) {
    const auto* descriptor = descriptors[index];
    if (descriptor == nullptr || descriptor->action_version == 0U ||
        descriptor->parse == nullptr || descriptor->supported == nullptr ||
        !IsSemanticToken(descriptor->action_type, 64U) ||
        !IsSemanticToken(descriptor->application_id, 64U) ||
        !IsSemanticToken(descriptor->risk_class, 64U) ||
        !IsSemanticToken(descriptor->verification_state, 64U)) {
      error_detail = "invalid_action_descriptor";
      return false;
    }
    if (index != 0U &&
        descriptors[index - 1U]->action_type == descriptor->action_type &&
        descriptors[index - 1U]->action_version == descriptor->action_version) {
      error_detail = "duplicate_action_descriptor";
      return false;
    }
    for (const auto& parameter : descriptor->parameters) {
      if (!IsSemanticToken(parameter.name, 64U) ||
          parameter.description.empty()) {
        error_detail = "invalid_action_parameter_descriptor";
        return false;
      }
    }
  }
  error_detail.clear();
  return true;
}

std::string BuildToolManifestJson(const BuildProfile& profile, const RecoveredSdk* recovered_sdk) {
  std::ostringstream output;
  output << "{\"schema_version\":\"iag.native_tool_manifest.v1\","
         << "\"platform\":\"" << JsonEscape(profile.platform_id) << "\","
         << "\"game_version\":\"" << JsonEscape(profile.game_version) << "\","
         << "\"build_id\":\"" << JsonEscape(profile.build_id) << "\","
         << "\"tools\":[";
  bool first_tool = true;
  for (const auto* descriptor : RegisteredActionDescriptors()) {
    if (descriptor == nullptr || !descriptor->supported(profile)) {
      continue;
    }
    const std::string_view verification_state =
        descriptor->verification_state == "live_verified" &&
                profile.live_verification_override != nullptr &&
                profile.live_verification_override[0] != '\0'
            ? std::string_view{profile.live_verification_override}
            : descriptor->verification_state;
    if (!first_tool) {
      output << ',';
    }
    first_tool = false;
    output << "{\"action_type\":\"" << JsonEscape(descriptor->action_type)
           << "\",\"action_version\":" << descriptor->action_version
           << ",\"application_id\":\""
           << JsonEscape(
                  descriptor->application_id.empty()
                      ? std::string_view{"etc"}
                      : descriptor->application_id)
           << "\",\"description\":\""
           << JsonEscape(descriptor->description)
           << "\",\"risk_class\":\""
           << JsonEscape(descriptor->risk_class)
           << "\",\"verification_state\":\""
           << JsonEscape(verification_state)
           << "\",\"parameters\":[";
    bool first_parameter = true;
    for (const auto& parameter : descriptor->parameters) {
      if (!first_parameter) {
        output << ',';
      }
      first_parameter = false;
      output << "{\"name\":\"" << JsonEscape(parameter.name)
             << "\",\"type\":\"" << ParameterTypeName(parameter.type)
             << "\",\"required\":"
             << (parameter.required ? "true" : "false")
             << ",\"description\":\""
             << JsonEscape(parameter.description) << '\"';
      if (parameter.type == ActionParameterType::kUint32 ||
          parameter.type == ActionParameterType::kUint64) {
        output << ",\"minimum\":" << parameter.minimum
               << ",\"maximum\":" << parameter.maximum;
      } else if (parameter.type == ActionParameterType::kString) {
        output << ",\"maximum_length\":" << parameter.maximum_length;
      }
      output << '}';
    }
    output << "]}";
  }
  output << ']';
  // This advertises the existing shared Builder lane, not 351 executable
  // Actions. Broker registration still requires candidate-bound evidence.
  if (recovered_sdk != nullptr && recovered_sdk->build_id == profile.build_id &&
      recovered_sdk->metadata_fingerprint.size() == 64U) {
    const bool object_actor = profile.platform_id == std::string_view{"linux-x86_64"} &&
        (profile.build_id == std::string_view{"121ecb516cbc5f1d39917fbcc36620534384e2c2"} ||
         profile.build_id == std::string_view{"d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46"}) &&
        profile.move_fleet.fleet_get_controller_ref != 0U;
    output << ",\"recovered_capabilities\":{\"sdk_fingerprint\":\""
           << JsonEscape(recovered_sdk->metadata_fingerprint)
           << "\",\"command_count\":" << recovered_sdk->commands.size()
           << ",\"validation_action\":\"validate_recovered_command\","
           << "\"submission_action\":\"post_recovered_candidate\","
           << "\"game_thread\":\"CGameIdler\",\"candidate_bound\":true,"
           << "\"single_player_only\":true,\"actor_binding\":\""
           << (object_actor ? "command_parameter_or_object_country" : "command_parameter")
           << "\",\"object_country_types\":[";
    if (object_actor) {
      for (std::size_t i = 0U; i < kNativeObjectCountryTypes.size(); ++i) {
        if (i) output << ',';
        output << '"' << JsonEscape(kNativeObjectCountryTypes[i]) << '"';
      }
    }
    output << "],\"object_role_types\":[";
    if (object_actor) {
      for (std::size_t i = 0U; i < kNativeObjectRoleTypes.size(); ++i) {
        if (i) output << ',';
        output << '"' << JsonEscape(kNativeObjectRoleTypes[i]) << '"';
      }
    }
    output << "]}";
  }
  output << '}';
  return output.str();
}

}  // namespace iag::native_runtime
