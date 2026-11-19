// Exact Stellaris 4.5.4 Probe bindings, recovered from exact RTTI/function identities.
constexpr char kExpectedBuildId[] = "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46";
constexpr char kDefaultLogPath[] = "/tmp/ogas-command-probe-4-5-4.jsonl";
constexpr char kSchema[] = "iag.stellaris.command_probe.v4";
constexpr std::uintptr_t kSessionPostOffset = 0x2b879d0;
constexpr std::uintptr_t kDispatchOrderOffset = 0x2c2db00;
constexpr std::uintptr_t kExecuteSyncOffset = 0x2b88a6d;
constexpr std::uintptr_t kTurnTickCommandVtableOffset = 0x40f5d08;
constexpr std::uintptr_t kAddBuildableToQueueCommandVptrOffset = 0x4144f70;
constexpr std::uintptr_t kOrdinaryBuildableBuildingVptrOffset = 0x40f98f8;
constexpr std::size_t kOrdinaryBuildableBuildingSize = 0x20;
constexpr std::uintptr_t kCreateCommandBytesOffset = 0x2b7ff50;
constexpr std::uintptr_t kDummyServerCreateReturnOffset = 0x2c32a62;
constexpr std::uintptr_t kUpdateCloneReturnOffset = 0x2c328c7;
constexpr std::uintptr_t kProcessSyncOffset = 0x2b88450;
constexpr std::uintptr_t kDispatcherValidReturnOffset = 0x2b8856f;
constexpr std::array<unsigned char, 8> kUpdateCloneReturnPrefix = {
    0x48,0x89,0x44,0x24,0x08,0x8b,0x4b,0x18};
constexpr std::array<unsigned char, 9> kUpdateCloneCallPrefix = {
    0x48,0x8b,0x03,0x48,0x89,0xdf,0xff,0x50,0x68};
constexpr std::array<unsigned char, 5> kProcessSyncPrefix = {0x55,0x41,0x57,0x41,0x56};
constexpr std::array<unsigned char, 8> kDispatcherValidReturnPrefix = {
    0x84,0xc0,0x0f,0x84,0x89,0x00,0x00,0x00};
constexpr std::size_t kCreateCommandBytesHookLength = 6;
constexpr std::array<unsigned char, 16> kCreateCommandBytesPrefix = {
    0x55, 0x41, 0x57, 0x41, 0x56, 0x53, 0x48, 0x81,
    0xec, 0xa8, 0x05, 0x00, 0x00, 0x89, 0xf2, 0x48};
constexpr std::size_t kSerializedBodyCapacity = 2560;
constexpr std::uintptr_t kCurrentGameStateOffset = 0x46167e8;
constexpr std::uintptr_t kDispatcherInvalidTargetOffset = 0x2b88600;
