// Generated from reviewed 4.5.4 symbol identities and byte anchors; see HEADLESS_4_5_4_PORT.md.
#include "iag_native_runtime/version_profile.h"

#if !defined(_WIN32)

#include <array>

namespace iag::native_runtime {
namespace {

constexpr std::array<unsigned char, 17> kGameIdlerIdlePrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x81, 0xec, 0xa8, 0x01, 0x00, 0x00,
};
constexpr unsigned char kPausedTriggerPrefix[] = {
    0x48, 0x8d, 0x05, 0x79, 0xc6, 0xb4, 0x01, 0x48, 0x8b, 0x00, 0x80, 0xb8, 0x94, 0x05, 0x00, 0x00, 0x00,
};
constexpr unsigned char kCommandNewPlt[] = {
    0xff, 0x25, 0x5a, 0xc0, 0xc2, 0x03, 0x68, 0xf1, 0x01, 0x00, 0x00, 0xe9, 0xd0, 0xe0, 0xff, 0xff,
};
constexpr unsigned char kFactoryNewCall[] = {
    0x41, 0x56, 0x53, 0x50, 0xbf, 0x60, 0x05, 0x00, 0x00, 0xe8, 0x42, 0x8d, 0x4f, 0xfd,
};
constexpr unsigned char kCloneNewCall[] = {
    0x50, 0x49, 0x89, 0xfe, 0xbf, 0x40, 0x00, 0x00, 0x00, 0xe8, 0x8f, 0x37, 0x53, 0xff,
};
constexpr std::array<unsigned char, 16> kPostCommandPrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x54, 0x53, 0x89, 0xf5, 0x49, 0x89, 0xff, 0x4c, 0x8d, 0x25,
};
constexpr std::array<unsigned char, 16> kCommandCtorPrefix = {
    0xb8, 0xff, 0xff, 0xff, 0xff, 0x48, 0x89, 0x47, 0x08, 0xc7, 0x47, 0x10, 0x00, 0x00, 0xff, 0xff,
};
constexpr std::array<unsigned char, 16> kIsResearchingPrefix = {
    0x8b, 0x57, 0x5c, 0x85, 0xd2, 0x7e, 0x2b, 0x4c, 0x8b, 0x47, 0x50, 0x49, 0x8d, 0x40, 0x18, 0x31,
};
constexpr std::array<unsigned char, 16> kAccessTechnologyModulePrefix = {
    0x53, 0x48, 0x89, 0xfb, 0x48, 0x8b, 0xbf, 0x68, 0x2a, 0x00, 0x00, 0x48, 0x81, 0xc3, 0x68, 0x2a,
};
constexpr std::array<unsigned char, 16> kMoveFleetIsValidPrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x50, 0x49, 0x89, 0xff, 0x4c, 0x8d,
};
constexpr std::array<unsigned char, 16> kCalcFtlPointWithPrefix = {
    0x41, 0x56, 0x53, 0x50, 0x48, 0x89, 0xf3, 0x49, 0x89, 0xfe, 0x48, 0x8b, 0x02, 0x48, 0x89, 0xd7,
};
constexpr std::array<unsigned char, 16> kAttackFleetCtorPrefix = {
    0x44, 0x8a, 0x54, 0x24, 0x08, 0xb8, 0xff, 0xff, 0xff, 0xff, 0x48, 0x89, 0x47, 0x08, 0xc7, 0x47,
};
constexpr std::array<unsigned char, 16> kAttackFleetIsValidPrefix = {
    0x41, 0x56, 0x53, 0x50, 0x48, 0x89, 0xfb, 0xbf, 0x58, 0x00, 0x00, 0x00, 0xe8, 0x0f, 0xbe, 0x53,
};
constexpr std::array<unsigned char, 16> kFleetGetExecutingOrderPrefix = {
    0x48, 0x8b, 0xbf, 0xc8, 0x02, 0x00, 0x00, 0xe9, 0xc4, 0x0b, 0x07, 0x00, 0x0f, 0x1f, 0x40, 0x00,
};
constexpr std::array<unsigned char, 16> kGetResourcePrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x50, 0x44, 0x8b, 0x7f, 0x14, 0x45,
};
constexpr std::array<unsigned char, 16> kSelectEventCtorPrefix = {
    0x41, 0x56, 0x53, 0x50, 0x49, 0x89, 0xd6, 0x48, 0x89, 0xfb, 0xb8, 0xff, 0xff, 0xff, 0xff, 0x48,
};
constexpr std::array<unsigned char, 16> kGetOpenEventPrefix = {
    0x48, 0x63, 0x8f, 0x8c, 0x01, 0x00, 0x00, 0x48, 0x85, 0xc9, 0x74, 0x29, 0x48, 0x8b, 0x97, 0x80,
};
constexpr std::array<unsigned char, 16> kEventOptionFirstKeyPrefix = {
    0x53, 0x48, 0x89, 0xfb, 0x48, 0x81, 0xc6, 0xb8, 0x04, 0x00, 0x00, 0xe8, 0x40, 0x11, 0xfe, 0xff,
};
constexpr std::array<unsigned char, 16> kCanRespondPrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x68, 0x48, 0x85,
};
constexpr std::array<unsigned char, 16> kHasAscensionPerkPrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x18, 0x48, 0x89,
};
constexpr std::array<unsigned char, 16> kSpyNetworkGetTargetPrefix = {
    0x48, 0x8b, 0x05, 0x11, 0xed, 0x71, 0x03, 0x48, 0x85, 0xc0, 0x74, 0x27, 0x8b, 0x4f, 0x1c, 0x89,
};
constexpr std::array<unsigned char, 16> kScopeSetCountryPrefix = {
    0x8b, 0x46, 0x20, 0x48, 0xc7, 0x47, 0x08, 0x04, 0x00, 0x00, 0x00, 0x89, 0x47, 0x10, 0x0f, 0x57,
};

constexpr std::array<FunctionAnchor, 21> kRequiredAnchors = {{
    {"CGameIdler::Idle", 0x9d6770, kGameIdlerIdlePrefix.data(),
     kGameIdlerIdlePrefix.size()},
    {"PostCommandToSession", 0x9db540, kPostCommandPrefix.data(),
     kPostCommandPrefix.size()},
    {"CCancelResearchTechnologyCommand::CCancelResearchTechnologyCommand",
     0x1183ad0, kCommandCtorPrefix.data(), kCommandCtorPrefix.size()},
    {"CTechnologyStatus::IsResearching", 0xf8bd90,
     kIsResearchingPrefix.data(), kIsResearchingPrefix.size()},
    {"CCountry::AccessTechnologyModule", 0x1287f30,
     kAccessTechnologyModulePrefix.data(), kAccessTechnologyModulePrefix.size()},
    {"CFleetFlyToCoordinatesCommand::CFleetFlyToCoordinatesCommand",
     0x11b4a10, kCommandCtorPrefix.data(), kCommandCtorPrefix.size()},
    {"CFleetFlyToCoordinatesCommand::IsValid", 0x11b4d40,
     kMoveFleetIsValidPrefix.data(), kMoveFleetIsValidPrefix.size()},
    {"CGalacticObject::CalcFTLPointWith", 0x14ed490,
     kCalcFtlPointWithPrefix.data(), kCalcFtlPointWithPrefix.size()},
    {"CFollowFleetCommand::CFollowFleetCommand", 0x11c2fe0,
     kAttackFleetCtorPrefix.data(), kAttackFleetCtorPrefix.size()},
    {"CFollowFleetCommand::IsValid", 0x11c3120,
     kAttackFleetIsValidPrefix.data(), kAttackFleetIsValidPrefix.size()},
    {"CFleet::GetExecutingOrder", 0x18103d0,
     kFleetGetExecutingOrderPrefix.data(),
     kFleetGetExecutingOrderPrefix.size()},
    {"CMarketBuyResourceCommand::CMarketBuyResourceCommand", 0x3208b60,
     kCommandCtorPrefix.data(), kCommandCtorPrefix.size()},
    {"CStrategicResourceDatabase::GetResource", 0xf56630,
     kGetResourcePrefix.data(), kGetResourcePrefix.size()},
    {"CSelectEventOptionCommand::CSelectEventOptionCommand", 0x143b9a0,
     kSelectEventCtorPrefix.data(), kSelectEventCtorPrefix.size()},
    {"CGameState::GetOpenPlayerEvent", 0xa22750,
     kGetOpenEventPrefix.data(), kGetOpenEventPrefix.size()},
    {"CEventOption::GetFirstKey", 0x1447220,
     kEventOptionFirstKeyPrefix.data(), kEventOptionFirstKeyPrefix.size()},
    {"CDiploActionRespondCommand::CDiploActionRespondCommand", 0x11a78a0,
     kCommandCtorPrefix.data(), kCommandCtorPrefix.size()},
    {"CCountry::CanRespondToDiploAction", 0x12455f0,
     kCanRespondPrefix.data(), kCanRespondPrefix.size()},
    {"CCountry::HasAscensionPerk", 0x128f060,
     kHasAscensionPerkPrefix.data(), kHasAscensionPerkPrefix.size()},
    {"CSpyNetwork::GetTarget", 0xef6af0,
     kSpyNetworkGetTargetPrefix.data(), kSpyNetworkGetTargetPrefix.size()},
    {"CScopeObjectReference::SetCountry", 0x144bdc0,
     kScopeSetCountryPrefix.data(), kScopeSetCountryPrefix.size()},
}};

// Optional research bindings, independently byte-checked on every explicit
// native_domain request. Evidence: 4.5.4 exact-ELF profile address/anchor audit.
constexpr unsigned char kCanQueueResearch[] = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x50, 0x49, 0x89, 0xd6, 0x48, 0x89,
};
constexpr unsigned char kFindBuildingSlot[] = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x38, 0x44, 0x89,
};
constexpr unsigned char kCreateBuildingCommand[] = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x18, 0x4d, 0x89,
};
constexpr unsigned char kDestroyBuildingValue[] = {
    0x48, 0x8d, 0x05, 0xb9, 0x1e, 0xb9, 0x02, 0x48, 0x89, 0x07, 0x48, 0x8b, 0x7f, 0x20, 0x48, 0x85,
};

constexpr unsigned char kMultiplayer[] = {0x8a,0x87,0x80,0x01,0,0,0xc3};
constexpr unsigned char kLocalPlayer[] = {0x53,0x48,0x89,0xfb,0xe8,0x67,0x9c,0xff,0xff};
constexpr unsigned char kPauseConstructor[] = {0x55,0x41,0x57,0x41,0x56,0x41,0x54,0x53,0x41,0x89,0xd7};
constexpr unsigned char kCountryShipDesigns[] = {0x83,0xfe,0x02,0x74,0x14,0x83,0xfe,0x01,0x74,0x25,0x85,0xf6,0x75,0x63};

constexpr unsigned char kNav_fleet_mobile[] = {0x8a, 0x87, 0x61, 0x12, 0x00, 0x00, 0x24, 0x02, 0xd0, 0xe8, 0xc3};
constexpr unsigned char kNav_jump_construct[] = {0x48, 0x8b, 0x05, 0xd1, 0xff, 0xd5, 0x02, 0x48, 0x89, 0x47, 0x08, 0x66, 0xc7, 0x47, 0x10, 0x00};
constexpr unsigned char kNav_jump_ready[] = {0x41, 0x56, 0x53, 0x50, 0x48, 0x89, 0xf3, 0x49, 0x89, 0xfe, 0xe8, 0x21, 0xf9, 0xff, 0xff, 0x84};
constexpr unsigned char kNav_jump_possible[] = {0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x40, 0x49, 0x89, 0xd6};
constexpr unsigned char kNav_jump_clone[] = {0x41, 0x56, 0x53, 0x50, 0x49, 0x89, 0xfe, 0xbf, 0x28, 0x00, 0x00, 0x00, 0xe8, 0xbf, 0xbd, 0xda};
constexpr unsigned char kNav_jump_destroy[] = {0x53, 0x48, 0x89, 0xfb, 0x48, 0x8d, 0x05, 0x45, 0x4a, 0x89, 0x02, 0x48, 0x89, 0x07, 0x48, 0x8b};
constexpr unsigned char kNav_jump_cooldown[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x78, 0x48, 0x89};
constexpr unsigned char kNav_queue_construct[] = {0xb8, 0xff, 0xff, 0xff, 0xff, 0x48, 0x89, 0x47, 0x08, 0xc7, 0x47, 0x10, 0x00, 0x00, 0xff, 0xff};
constexpr unsigned char kNav_queue_destroy[] = {0x53, 0x48, 0x89, 0xfb, 0x48, 0x8d, 0x05, 0xbd, 0xbf, 0xf4, 0x02, 0x48, 0x89, 0x07, 0x48, 0x8b};
constexpr unsigned char kNav_queue_valid[] = {0x41, 0x57, 0x41, 0x56, 0x53, 0x49, 0x89, 0xf6, 0x49, 0x89, 0xff, 0x48, 0x8b, 0x0d, 0xe6, 0x07};
constexpr unsigned char kNav_catapult_find[] = {0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x4c, 0x63, 0xbf, 0x1c, 0x05, 0x00, 0x00};
constexpr unsigned char kNav_catapult_construct[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x18, 0x49, 0x89};
constexpr unsigned char kNav_catapult_ready[] = {0x41, 0x56, 0x53, 0x48, 0x83, 0xec, 0x68, 0x49, 0x89, 0xf6, 0x48, 0x89, 0xfb, 0x48, 0x8b, 0x07};
constexpr unsigned char kNav_catapult_possible[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x54, 0x53, 0x48, 0x81, 0xec, 0x80, 0x00, 0x00, 0x00, 0x49};
constexpr unsigned char kNav_catapult_destroy[] = {0x53, 0x48, 0x89, 0xfb, 0x48, 0x8d, 0x05, 0x75, 0x0e, 0x80, 0x03, 0x48, 0x83, 0xc0, 0x10, 0x48};
constexpr unsigned char kNav_catapult_clone[] = {0x41, 0x57, 0x41, 0x56, 0x41, 0x54, 0x53, 0x50, 0x48, 0x89, 0xfb, 0xbf, 0xb8, 0x00, 0x00, 0x00};
constexpr unsigned char kNav_coordinate_to_galactic[] = {0x8b, 0x47, 0x20, 0xb9, 0xff, 0xff, 0xff, 0xff, 0x48, 0x39, 0xc8, 0x74, 0x3d, 0x48, 0x8b, 0x0d};
constexpr unsigned char kNav_calculate_ftl_point[] = {0x41, 0x56, 0x53, 0x50, 0x48, 0x89, 0xf3, 0x49, 0x89, 0xfe, 0x48, 0x8b, 0x02, 0x48, 0x89, 0xd7};
constexpr unsigned char kNav_path_construct[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x50, 0x49, 0x89, 0xce, 0x49, 0x89};
constexpr unsigned char kNav_path_destroy[] = {0x53, 0x48, 0x89, 0xfb, 0x48, 0x8d, 0x05, 0x55, 0xe3, 0x8d, 0x02, 0x48, 0x89, 0x07, 0x48, 0x8d};
constexpr unsigned char kNav_path_days[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x81, 0xec, 0x88, 0x00, 0x00};
constexpr unsigned char kNav_path_extra[] = {0x41, 0x57, 0x41, 0x56, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x18, 0x49, 0x89, 0xf6, 0x49, 0x89};
constexpr unsigned char kNav_path_access[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x50, 0x48, 0x89, 0x34, 0x24, 0x44};
constexpr unsigned char kNav_bypass_extra[] = {0x41, 0x57, 0x41, 0x56, 0x53, 0x49, 0x89, 0xf6, 0x48, 0x89, 0xfb, 0x48, 0x8b, 0x57, 0x50, 0x48};
constexpr unsigned char kNav_bypass_usable[] = {0x48, 0x8b, 0x47, 0x50, 0x80, 0xb8, 0xe4, 0x05, 0x00, 0x00, 0x00, 0x74, 0x0c, 0xba, 0x03, 0x00};

constexpr unsigned char kAff_economy_can_buy[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x70, 0x49, 0x89, 0xd4, 0x49};
constexpr unsigned char kAff_tradition_possible[] = {0x55, 0x41, 0x57, 0x41, 0x56, 0x41, 0x55, 0x41, 0x54, 0x53, 0x48, 0x83, 0xec, 0x68, 0x49, 0x89};
constexpr unsigned char kAff_economy_getter[] = {0x53, 0x48, 0x89, 0xfb, 0x48, 0x8b, 0xbf, 0x50, 0x2a, 0x00, 0x00, 0x48, 0x81, 0xc3, 0x50, 0x2a};

constexpr unsigned char kNav_fleet_owner[] = {0x8b, 0x87, 0x4c, 0x04, 0x00, 0x00, 0xc3};
constexpr unsigned char kNav_fleet_origin[] = {0x48, 0x81, 0xc7, 0x80, 0x05, 0x00, 0x00, 0xe9, 0x34, 0x2c, 0x94, 0xff};
constexpr unsigned char kNav_system_hyperlane_writer[] = {0x41, 0x8b, 0x8c, 0x24, 0x9c, 0x05, 0x00, 0x00, 0x85, 0xc9, 0x74, 0x15, 0x49, 0x8b, 0x94, 0x24};
constexpr unsigned char kNav_hyperlane_writer[] = {0x41, 0x56, 0x53, 0x50, 0x49, 0x89, 0xf6, 0x48, 0x89, 0xfb, 0x48, 0x8d, 0x57, 0x08, 0x48, 0x89};
constexpr unsigned char kNav_hyperlane_stride[] = {0x48, 0x83, 0xc3, 0x20, 0x48, 0x83, 0xc5, 0xff, 0x74, 0x1f, 0x4c, 0x89, 0xf7, 0x48, 0x89, 0xde};

constexpr unsigned char kCarrier_getter[] = {0x50, 0x48, 0x8b, 0xbf, 0x70, 0x0f, 0x00, 0x00, 0xe8, 0xd3, 0xf4, 0x06, 0x00, 0x48, 0x8b, 0x08};
constexpr unsigned char kCarrier_lookup[] = {0x48, 0x83, 0xec, 0x18, 0x48, 0x89, 0xf8, 0x48, 0x89, 0x7c, 0x24, 0x10, 0x48, 0xc1, 0xe8, 0x1d};
constexpr unsigned char kCarrier_planet_visitor[] = {0x48, 0x8b, 0x0d, 0x11, 0xc0, 0xe5, 0x02, 0x48, 0x85, 0xc9, 0x74, 0x26, 0x8b, 0x06, 0x89, 0xc2};
constexpr unsigned char kCarrier_ship_visitor[] = {0x48, 0x8b, 0x0d, 0xa9, 0xae, 0xe5, 0x02, 0x48, 0x85, 0xc9, 0x74, 0x26, 0x8b, 0x06, 0x89, 0xc2};
constexpr unsigned char kCarrier_planet_owner[] = {0x8b, 0x87, 0xb0, 0x00, 0x00, 0x00, 0xc3};
constexpr unsigned char kCarrier_ship_owner[] = {0x48, 0x8b, 0x0d, 0x01, 0x64, 0xce, 0x03, 0x48, 0x85, 0xc9, 0x74, 0x2a, 0x8b, 0x87, 0x80, 0x09};

constexpr unsigned char kOwner_leader[] = {0x8b,0x87,0xd8,0x00,0x00,0x00,0xc3};
constexpr unsigned char kOwner_army[] = {0x48,0x8b,0x05,0x51,0x91,0x50,0x03,0x48,0x85,0xc0,0x74,0x2a,0x8b,0x8f,0x6c,0x01};
// Initialize(CCountry const&, ...) copies the country's full reference to +0x20.
constexpr unsigned char kOwner_faction[] = {0x41,0x57,0x41,0x56,0x41,0x54,0x53,0x48,0x81,0xec,0xb8,0x01,0x00,0x00,0x48,0x89,0xd3,0x49,0x89,0xff,0x8b,0x46,0x20,0x89,0x47,0x20,0x48,0x89,0x57,0x18};
constexpr unsigned char kOwner_ship[] = {0x48,0x8b,0x0d,0x51,0x42,0xc6,0x02,0x48,0x85,0xc9,0x74,0x2a,0x8b,0x87,0xc0,0x09};
constexpr unsigned char kOwner_planet[] = {0x8b,0x87,0xa8,0x04,0x00,0x00,0xc3};
constexpr unsigned char kOwner_starbase[] = {0x48,0x8b,0x0d,0x59,0x37,0x71,0x03,0x48,0x85,0xc9,0x74,0x2a,0x8b,0x87,0x98,0x00};

const BuildProfile kProfile = {
    .platform_id = "linux-x86_64",
    .game_version = "Stellaris 4.5.4 (1b4f), Steam build 26557690",
    .build_id = "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46",
    .core = {
        .game_idler_idle = 0x9d6770,
        .post_command_to_session = 0x9db540,
        .current_game_state = 0x46167e8,
        .get_local_observed = 0xa1ca00,
        .country_id_offset = 0x20,
        .hook_length = 17,
        .pe_timestamp = 0,
        .image_size = 0x5152000U,
        .text_rva = 0x6ffab0U,
        .text_size = 0x2d99d12U,
    },
    .c_string = {
        .object_size = 0x30,
        .construct = 0x312e4b0,
        .destroy = 0x863650,
        .get_tchar_ptr = 0x312fd40,
        .get_size = 0x31306b0,
    },
    .stop_research = {
        .command_size = 0x28,
        .construct_command = 0x1183ad0,
        .command_is_valid = 0x1183bf0,
        .is_researching_technology = 0xf8bd90,
        .access_technology = 0xf78830,
        .access_technology_module = 0x1287f30,
        .technology_database_instance = 0x4611fa0,
        .null_technology_instance = 0x460fe88,
        .technology_status_offset = 0,
    },
    .move_fleet = {
        .command_size = 0x50,
        .celestial_coordinate_size = 0x28,
        .construct_command = 0x11b4a10,
        .command_is_valid = 0x11b4d40,
        .calculate_ftl_point_with = 0x14ed490,
        .fleet_get_controller_ref = 0x17f5c80,
        .fleet_get_coordinate_origin = 0x1821de0,
        .fleet_count_orders = 0x18101e0,
        .fleet_has_player_movement_order = 0x1810650,
        .fleets = {
            .database_instance = 0x46102f8,
            .null_object_instance = 0x4610300,
            .object_id_offset = 0x30,
        },
        .galactic_objects = {
            .database_instance = 0x460f520,
            .null_object_instance = 0x460f528,
            .object_id_offset = 0x08,
        },
        .command_vtable = 0,
        .clone_command = 0,
        .celestial_coordinate_vtable = 0,
        .fleet_coordinate_provider_offset = 0,
        .fleet_executing_order_offset = 0,
        .order_type_offset = 0,
        .move_order_type = 0,
    },
    .attack_fleet = {
        .command_size = 0x28,
        .construct_command = 0x11c2fe0,
        .command_is_valid = 0x11c3120,
        .fleet_get_controller_ref = 0x17f5c80,
        .fleet_get_executing_order = 0x18103d0,
        .follow_fleet_order_vptr = 0x4152a00,
        .order_target_fleet_offset = 0x24,
        .order_attack_offset = 0x50,
        .order_cancelled_offset = 0x51,
        .fleets = {
            .database_instance = 0x46102f8,
            .null_object_instance = 0x4610300,
            .object_id_offset = 0x30,
        },
    },
    .market_trade = {
        .command_size = 0x40,
        .construct_buy_command = 0x3208b60,
        .construct_sell_command = 0x3208e10,
        .validate_buy_command = 0x3208bb0,
        .validate_sell_command = 0x3208e60,
        .resource_database_instance = 0x4637520,
        .null_resource_instance = 0x460fb68,
        .get_resource = 0xf56630,
    },
    .open_event = {
        .command_size = 0x1a0,
        .construct_select_command = 0x143b9a0,
        .get_open_player_event = 0xa22750,
        .null_open_player_event_instance = 0x46109a8,
        .option_is_allowed = 0x1445e00,
        .option_get_first_key = 0x1447220,
        .open_events_data_offset = 0x180,
        .open_events_count_offset = 0x18c,
        .open_event_handle_offset = 0x08,
        .open_event_scope_offset = 0x10,
        .open_event_id_offset = 0x180,
        .open_event_country_ref_offset = 0x184,
        .event_definition_id_offset = 0x08,
        .event_title_key_offset = 0x110,
        .event_options_offset = 0x5e0,
        .event_options_data_offset = 0x08,
        .event_options_count_offset = 0x14,
    },
    .diplomatic_action = {
        .propose_command_size = 0x28,
        .construct_propose_command = 0x11a76b0,
        .respond_command_size = 0x30,
        .construct_respond_command = 0x11a78a0,
        .vote_command_size = 0x30,
        .construct_vote_command = 0x11a7a10,
        .can_respond_to_action = 0x12455f0,
        .countries = {
            .database_instance = 0x4615808,
            .null_object_instance = 0x4610498,
            .object_id_offset = 0x20,
        },
        .incoming_actions_data_offset = 0x19d0,
        .incoming_actions_count_offset = 0x19dc,
        .incoming_action_stride = 0x10,
        .incoming_action_pointer_offset = 0x08,
        .action_actor_ref_offset = 0x20,
        .action_recipient_ref_offset = 0x24,
        .action_id_offset = 0x30,
        .action_tag_vtable_offset = 0x78,
        .construct_open_borders_action = 0x1549a30,
        .construct_close_borders_action = 0x1548ec0,
        .construct_make_rival_action = 0x1546540,
        .construct_create_embassy_action = 0x154b220,
        .construct_form_commercial_pact_action = 0x153d510,
        .construct_form_defensive_pact_action = 0x1539ab0,
        .construct_form_research_agreement_action = 0x153f3b0,
        .construct_form_migration_pact_action = 0x15413a0,
        .construct_break_migration_pact_action = 0x1542720,
        .construct_break_commercial_pact_action = 0x153ed50,
        .construct_insult_action = 0x1548430,
        .select_war_goal_type = 0x16cb550,
        .null_war_goal_type_instance = 0x4611128,
        .construct_war_goal = 0x1025a60,
        .destroy_war_goal = 0x1025ad0,
        .construct_declare_war_action = 0x1527790,
        .wars = {
            .database_instance = 0x4616d98,
            .null_object_instance = 0x4610660,
            .object_id_offset = 0x20,
        },
        .construct_peace_offer = 0xd18140,
        .construct_offer_peace_action = 0x152b100,
        .construct_invite_to_federation_action = 0x152d4e0,
        .construct_demand_subjugation_action = 0x1561c50,
        .construct_abstract_trade_deal_action = 0x1544be0,
        .offer_trade_deal_vtable = 0x4140c60,
        .trade_deal_access_side = 0xfb9940,
        .trade_deal_set_resource = 0xfb2920,
    },
    .governance_commands = {
        .set_policy_command_size = 0x38,
        .construct_set_policy_command = 0x1189870,
        .policy_groups = {
            .database_instance = 0x46122a8,
            .null_object_instance = 0x46105b8,
            .objects_data_offset = 0x50,
            .objects_count_offset = 0x5c,
            .object_key_offset = 0x10,
        },
        .policy_group_get_option = 0xd320f0,
        .null_policy_option_instance = 0x46105d0,
        .edict_command_size = 0x58,
        .construct_enable_edict_command = 0x11889c0,
        .construct_disable_edict_command = 0x1188f10,
        .tradition_command_size = 0x28,
        .construct_activate_tradition_command = 0x118eee0,
        .construct_activate_ascension_perk_command = 0x118f110,
        .country_has_ascension_perk = 0x128f060,
        .traditions = {
            .database_instance = 0x4612260,
            .null_object_instance = 0x4610fa8,
            .objects_data_offset = 0x50,
            .objects_count_offset = 0x5c,
            .object_key_offset = 0x10,
        },
        .ascension_perks = {
            .database_instance = 0x4612390,
            .null_object_instance = 0x4610fa8,
            .objects_data_offset = 0x50,
            .objects_count_offset = 0x5c,
            .object_key_offset = 0x10,
        },
        .council_agenda_command_size = 0x58,
        .construct_set_council_agenda_command = 0x11893b0,
        .unlock_council_position_command_size = 0x28,
        .construct_unlock_council_position_command = 0x1186810,
        .council_positions = {
            .database_instance = 0x46123b8,
            .null_object_instance = 0x4611008,
            .objects_data_offset = 0x50,
            .objects_count_offset = 0x5c,
            .object_key_offset = 0x10,
        },
    },
    .leader_commands = {
        .hire_and_assign_command_size = 0x38,
        .construct_hire_and_assign_command = 0x11871b0,
        .assign_command_size = 0x38,
        .construct_assign_command = 0x3206310,
        .leaders = {
            .database_instance = 0x4615bf8,
            .null_object_instance = 0x46104c8,
            .object_id_offset = 0x20,
        },
    },
    .galactic_community_commands = {
        .join_command_size = 0x28,
        .construct_join_command = 0x15bbf30,
        .propose_resolution_command_size = 0x30,
        .construct_propose_resolution_command = 0x15b8e30,
        .support_resolution_command_size = 0x28,
        .construct_support_resolution_command = 0x15baaf0,
        .oppose_resolution_command_size = 0x28,
        .construct_oppose_resolution_command = 0x15bb1b0,
        .withdraw_resolution_command_size = 0x28,
        .construct_withdraw_resolution_command = 0x15bdc40,
        .cast_vote_command_size = 0x30,
        .construct_cast_vote_command = 0x15ba400,
        .emergency_measure_command_size = 0x28,
        .construct_emergency_measure_command = 0x15bd6d0,
        .resolution_types = {
            .database_instance = 0x4612270,
            .null_object_instance = 0x4611380,
            .objects_data_offset = 0x50,
            .objects_count_offset = 0x5c,
            .object_key_offset = 0x10,
        },
        .resolutions = {
            .database_instance = 0x4616e10,
            .null_object_instance = 0x4611398,
            .object_id_offset = 0x08,
        },
    },
    .claim_war_commands = {
        .add_claim_command_size = 0x30,
        .construct_add_claim_command = 0x1190270,
        .remove_claim_command_size = 0x28,
        .construct_remove_claim_command = 0x11908a0,
        .galactic_objects = {
            .database_instance = 0x460f520,
            .null_object_instance = 0x460f528,
            .object_id_offset = 0x08,
        },
        .current_game_date_offset = 0xc0,
        .set_defender_war_goal_command_size = 0x48,
        .construct_set_defender_war_goal_command = 0x11a7be0,
        .wars = {
            .database_instance = 0x4616d98,
            .null_object_instance = 0x4610660,
            .object_id_offset = 0x20,
        },
        .war_goal_types = {
            .database_instance = 0x46123f8,
            .null_object_instance = 0x4611128,
            .objects_data_offset = 0x50,
            .objects_count_offset = 0x5c,
            .object_key_offset = 0x10,
        },
        .war_goal_size = 0x20,
        .construct_war_goal = 0x1025a60,
        .destroy_war_goal = 0x1025ad0,
    },
    .species_rights_commands = {
        .set_default_rights_command_size = 0xe8,
        .construct_set_default_rights_command = 0x118f860,
        .set_species_rights_command_size = 0xf8,
        .construct_set_species_rights_command = 0x118f310,
        .species = {
            .database_instance = 0x4615818,
            .null_object_instance = 0x460ff00,
            .object_id_offset = 0x10,
        },
        .country_get_species_rights_module = 0x123e3d0,
        .get_species_rights_config = 0xee6620,
    },
    .situation_espionage_commands = {
        .set_situation_approach_command_size = 0x50,
        .construct_set_situation_approach_command = 0x1193890,
        .situations = {
            .database_instance = 0x4616d20,
            .null_object_instance = 0x4611760,
            .object_id_offset = 0x08,
        },
        .start_espionage_command_size = 0x78,
        .construct_start_espionage_command = 0x3202b10,
        .cancel_espionage_command_size = 0x28,
        .construct_cancel_espionage_command = 0x3203920,
        .spy_networks = {
            .database_instance = 0x4616e38,
            .null_object_instance = 0x4611508,
            .object_id_offset = 0x08,
        },
        .espionage_operations = {
            .database_instance = 0x4616d08,
            .null_object_instance = 0x4611568,
            .object_id_offset = 0x08,
        },
        .espionage_operation_types = {
            .database_instance = 0x46124a0,
            .null_object_instance = 0x4611550,
            .objects_data_offset = 0x50,
            .objects_count_offset = 0x5c,
            .object_key_offset = 0x10,
        },
        .scope_object_reference_size = 0x28,
        .construct_empty_scope_object_reference = 0x144b6b0,
        .spy_network_get_target = 0xef6af0,
        .scope_object_reference_set_country = 0x144bdc0,
        .destroy_scope_object_reference = 0,
    },
    // The 4.4.6 capture bodies contain version-bound token/layout bytes. The
    // common virtual slots remain valid for typed commands, but old captured
    // bodies are deliberately disabled until matching 4.5.4 fixtures are collected.
    .serialized_command = {
        .create_command_from_bytes = 0,
        .command_serial_offset = 0x08,
        .command_is_valid_vtable_offset = 0x48,
        .command_deleting_destructor_vtable_offset = 0x08,
    },
    .live_verification_override = "build_validation_pending",
    .required_anchors = kRequiredAnchors.data(),
    .required_anchor_count = kRequiredAnchors.size(),
    .producer_queries = {
        .can_queue_research = {"CTechnologyStatus::CanQueueResearch", 0xf8f990, kCanQueueResearch, sizeof(kCanQueueResearch)},
        .find_building_slot = {"NPlanetBuildingUtil::FindBestBuildingSlot", 0x195ea40, kFindBuildingSlot, sizeof(kFindBuildingSlot)},
        .create_building_command = {"NConstruction::CreateAddBuildableCommand", 0x15b4b70, kCreateBuildingCommand, sizeof(kCreateBuildingCommand)},
        .destroy_building_command_value = {"CAddBuildableToQueueCommand::~value", 0x15b30b0, kDestroyBuildingValue, sizeof(kDestroyBuildingValue)},
        .technology_status_offset = 0x15e0,
        .owned_colonies_data_offset = 0x2690,
        .owned_colonies_count_offset = 0x269c,
        .building_types_database = 0x4612058,
        .null_building_instance = 0x4611418,
        .ordinary_buildable_vtable = 0x40f98f8,
        // CBuildableBuilding serializer 0x106286e..0x1062880 reads
        // buildable+8 (CBuildingType*) then +0x10 (CString key).
        .building_definition_key_offset = 0x10,
        // CIsPausedTrigger reads this singleton's +0x594; SetPaused writes it.
        // The CGameIdler::Idle(bool) argument is not the simulation pause state.
        .paused_trigger = {"CIsPausedTrigger::ActualEvaluate", 0x2ac99e0, kPausedTriggerPrefix, sizeof(kPausedTriggerPrefix)},
        .current_in_game_idler = 0x4616060,
        .in_game_idler_vtable = 0x40da520,
        .idler_paused_offset = 0x594,
    },
    .command_allocation = {
        .operator_new = {"operator new(unsigned long)@plt", 0x6fef40, kCommandNewPlt, sizeof(kCommandNewPlt)},
        .factory_call = {"CRemoveDesignFromFleetTemplateCommand factory allocation", 0x32061f0,
                         kFactoryNewCall, sizeof(kFactoryNewCall)},
        .clone_call = {"CCancelFleetsContractCommand clone allocation", 0x11cb7a3,
                       kCloneNewCall, sizeof(kCloneNewCall)},
        // Exact ELF section 13 is AX; allocator PLT stubs precede .text.
        .executable_plt_rva = 0x6fd020U,
        .executable_plt_size = 0x2a30U,
    },
    .session = {
        .is_multiplayer = {"CGameIdler::IsMultiplayer", 0x9d7a60, kMultiplayer, sizeof(kMultiplayer)},
        .get_local_player = {"CGameState::GetLocalPlayer", 0x9e19e0, kLocalPlayer, sizeof(kLocalPlayer)},
        .pause_constructor = {"CPauseGame::CPauseGame", 0xfa83e0, kPauseConstructor, sizeof(kPauseConstructor)},
        .pause_destructor = 0xfa9040,
        .get_country_ship_designs = {"CCountry::GetShipDesigns", 0x12203f0, kCountryShipDesigns, sizeof(kCountryShipDesigns)},
        .null_federation = 0x46106c0,
        .federation_vtable = 0x40c4290,
        .cheat_manager = 0x460eb40,
    },
    // Complete Writer/Reader bodies match after external-reference relocation.
    // Actual byte anchors: evidence/serialization-binding-audit.json.
    .serialization_io = {
        .blob_constructor = {0x30fc0b0, "488d05c96a06014889070f57c00f1147"},
        .blob_destructor = {0x30fc120, "534889fb488d05556a0601488907c747"},
        .file_constructor = {0x3114e20, "554157415641554154534883ec384589"},
        .file_destructor = {0x3114f00, "415653504889fb488d05a2821e014889"},
        .writer_constructor = {0x31d12d0, "488d05a9fd1201488907c74708000000"},
        .writer_destructor = {0x31d1300, "488d0579fd1201488907807f1900740f"},
        .write_command = {0x31d1b50, "415653504989d64889fbe82100000049"},
        .creator = {0x2b7ff50, "5541574156534881eca805000089f248"},
    },
    // Function-body/RTTI audit: native454-full-20261115/ftl-profile-input.json.
    // 4.5.4 native path access and jump checks own their changed internal ABI.
    .navigation = {
        .fleet_mobile = {"_ZNK6CFleet8IsMobileEv", 0x17f9b10U, kNav_fleet_mobile, sizeof(kNav_fleet_mobile)},
        .jump_construct = {"_ZN20CJumpDriveFleetOrderC2E7TPdxRefI15CGalacticObjectE", 0x18b0090U, kNav_jump_construct, sizeof(kNav_jump_construct)},
        .jump_ready = {"_ZN20CJumpDriveFleetOrder21IsPossible_CheckFleetEPK6CFleetP7CString", 0x18b0800U, kNav_jump_ready, sizeof(kNav_jump_ready)},
        .jump_possible = {"_ZNK20CJumpDriveFleetOrder10IsPossibleEPK6CFleetP7CString", 0x1881990U, kNav_jump_possible, sizeof(kNav_jump_possible)},
        .jump_clone = {"_ZNK20CJumpDriveFleetOrder5CloneEv", 0x953170U, kNav_jump_clone, sizeof(kNav_jump_clone)},
        .jump_destroy = {"_ZN11CFleetOrderD2Ev", 0x18bce70U, kNav_jump_destroy, sizeof(kNav_jump_destroy)},
        .jump_cooldown = {"_ZNK6CFleet21CalcJumpDriveCooldownEP7CString", 0x180ef00U, kNav_jump_cooldown, sizeof(kNav_jump_cooldown)},
        .queue_construct = {"_ZN23CQueueFleetOrderCommandC2EPK8CCountryPK6CFleetP11CFleetOrder10EQueueMode", 0x11bf8e0U, kNav_queue_construct, sizeof(kNav_queue_construct)},
        .queue_destroy = {"_ZN23CQueueFleetOrderCommandD1Ev", 0x11bf9e0U, kNav_queue_destroy, sizeof(kNav_queue_destroy)},
        .queue_valid = {"_ZNK23CQueueFleetOrderCommand7IsValidEP7CString", 0x11bfb00U, kNav_queue_valid, sizeof(kNav_queue_valid)},
        .catapult_find = {"_ZN9NCatapult12FindInSystemERK15CGalacticObjectRK8CCountry", 0x18adf30U, kNav_catapult_find, sizeof(kNav_catapult_find)},
        .catapult_construct = {"_ZN26CQuantumCatapultFleetOrderC1E7TPdxRefI14CMegaStructureERK20CCelestialCoordinate", 0x18ae0f0U, kNav_catapult_construct, sizeof(kNav_catapult_construct)},
        .catapult_ready = {"_ZN26CQuantumCatapultFleetOrder21IsPossible_CheckFleetEPK6CFleetP7CString", 0x18ae630U, kNav_catapult_ready, sizeof(kNav_catapult_ready)},
        .catapult_possible = {"_ZNK26CQuantumCatapultFleetOrder10IsPossibleEPK6CFleetP7CString", 0x1882850U, kNav_catapult_possible, sizeof(kNav_catapult_possible)},
        .catapult_destroy = {"_ZN26CQuantumCatapultFleetOrderD2Ev", 0x9534e0U, kNav_catapult_destroy, sizeof(kNav_catapult_destroy)},
        .catapult_clone = {"_ZNK26CQuantumCatapultFleetOrder5CloneEv", 0x953370U, kNav_catapult_clone, sizeof(kNav_catapult_clone)},
        .coordinate_to_galactic = {"_ZNK20CCelestialCoordinate21GetGalacticCoordinateEv", 0x1165e00U, kNav_coordinate_to_galactic, sizeof(kNav_coordinate_to_galactic)},
        .calculate_ftl_point = {"_ZNK15CGalacticObject16CalcFTLPointWithEPKS_", 0x14ed490U, kNav_calculate_ftl_point, sizeof(kNav_calculate_ftl_point)},
        .path_construct = {"_ZN10CFleetPathC1ERK20CCelestialCoordinateS2_PK6CFleet", 0x1867f30U, kNav_path_construct, sizeof(kNav_path_construct)},
        .path_destroy = {"_ZN10CFleetPathD2Ev", 0x1873090U, kNav_path_destroy, sizeof(kNav_path_destroy)},
        .path_days = {"_ZNK10CFleetPath17CalcEstimatedDaysEPK6CFleetP11CFixedPoint", 0x1868220U, kNav_path_days, sizeof(kNav_path_days)},
        .path_extra = {"_ZN10CFleetPath12WriteMembersER7CWriter", 0x1869060U, kNav_path_extra, sizeof(kNav_path_extra)},
        .path_access = {"_ZNK10CFleetPath9HasAccessEPK6CFleet", 0x1869420U, kNav_path_access, sizeof(kNav_path_access)},
        .bypass_extra = {"_ZN7CBypass12WriteMembersER7CWriter", 0x1158680U, kNav_bypass_extra, sizeof(kNav_bypass_extra)},
        .bypass_usable = {"_ZNK7CBypass19CanBeUsedInPathfindEPK8CCountry", 0x1158f80U, kNav_bypass_usable, sizeof(kNav_bypass_usable)},
        .coordinate_vtable = 0x41025b0U,
        .path_vtable = 0x41513f0U,
        .queue_vtable = 0x410b9a8U,
        .fleet_owner = {"fleet_owner", 0x17f7060U, kNav_fleet_owner, sizeof(kNav_fleet_owner)},
        .fleet_origin = {"fleet_origin", 0x1821de0U, kNav_fleet_origin, sizeof(kNav_fleet_origin)},
        .system_hyperlane_writer = {"system_hyperlane_writer", 0x14daaaeU, kNav_system_hyperlane_writer, sizeof(kNav_system_hyperlane_writer)},
        .hyperlane_writer = {"hyperlane_writer", 0xb5bf40U, kNav_hyperlane_writer, sizeof(kNav_hyperlane_writer)},
        .hyperlane_stride = {"hyperlane_stride", 0x14fb780U, kNav_hyperlane_stride, sizeof(kNav_hyperlane_stride)},
    },
    .affordance = {
        .economy_can_buy = {"_ZNK21CEconomyCountryModule14CanBuyResourceERK18CStrategicResourceP7CString", 0x13cdd30U, kAff_economy_can_buy, sizeof(kAff_economy_can_buy)},
        .tradition_possible = {"_ZNK14CTraditionType10IsPossibleEPK8CCountryP7CString", 0xfcf7d0U, kAff_tradition_possible, sizeof(kAff_tradition_possible)},
        .economy_getter = {"_ZNK8CCountry10GetEconomyEv", 0x1223d50U, kAff_economy_getter, sizeof(kAff_economy_getter)},
    },
    .colony_carrier = {
        .getter = {"colony_getter", 0x1746130U, kCarrier_getter, sizeof(kCarrier_getter)},
        .lookup = {"colony_lookup", 0x17b5610U, kCarrier_lookup, sizeof(kCarrier_lookup)},
        .planet_visitor = {"colony_variant_planet", 0x17bad00U, kCarrier_planet_visitor, sizeof(kCarrier_planet_visitor)},
        .ship_visitor = {"colony_variant_ship", 0x17bad50U, kCarrier_ship_visitor, sizeof(kCarrier_ship_visitor)},
        .planet_owner = {"colony_planet_owner", 0x9116e0U, kCarrier_planet_owner, sizeof(kCarrier_planet_owner)},
        .ship_owner = {"colony_ship_owner", 0x929ef0U, kCarrier_ship_owner, sizeof(kCarrier_ship_owner)},
        .dispatch_table = 0x414e9c8U,
        .planet_interface_vtable = 0x41583d0U,
        .ship_interface_vtable = 0x4159958U,
    },

    .object_ownership = {
        .leader = {"leader", 12477440U, kOwner_leader, sizeof(kOwner_leader)},
        .army = {"army", 17876656U, kOwner_army, sizeof(kOwner_army)},
        .faction = {"_ZN11CPopFaction10InitializeERK8CCountryRK15CPopFactionType", 14059456U, kOwner_faction, sizeof(kOwner_faction)},
        .ship = {"ship", 26919072U, kOwner_ship, sizeof(kOwner_ship)},
        .planet = {"planet", 9599008U, kOwner_planet, sizeof(kOwner_planet)},
        .starbase = {"starbase", 15738016U, kOwner_starbase, sizeof(kOwner_starbase)},
    },
};

}  // namespace

const BuildProfile& Stellaris454Profile() { return kProfile; }
const BuildProfile& ActiveStellarisProfile() { return kProfile; }

}  // namespace iag::native_runtime

#endif
