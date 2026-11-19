// Exact Stellaris 4.5.2 Probe bindings, extracted without changing values.
constexpr char kExpectedBuildId[] = "121ecb516cbc5f1d39917fbcc36620534384e2c2";
constexpr char kDefaultLogPath[] = "/tmp/ogas-command-probe-4-5-2.jsonl";
constexpr char kSchema[] = "iag.stellaris.command_probe.v4";
constexpr std::uintptr_t kSessionPostOffset = 0x3ca7880;
constexpr std::uintptr_t kDispatchOrderOffset = 0x3d4d660;
constexpr std::uintptr_t kExecuteSyncOffset = 0x3ca891d;
constexpr std::uintptr_t kTurnTickCommandVtableOffset = 0x5212d18;
constexpr std::uintptr_t kAddBuildableToQueueCommandVptrOffset = 0x5261f80;
constexpr std::uintptr_t kOrdinaryBuildableBuildingVptrOffset = 0x5216908;
constexpr std::size_t kOrdinaryBuildableBuildingSize = 0x20;
constexpr std::uintptr_t kCreateCommandBytesOffset = 0x3c9fe00;
constexpr std::uintptr_t kDummyServerCreateReturnOffset = 0x3d525c2;
constexpr std::uintptr_t kUpdateCloneReturnOffset = 0x3d52427;
constexpr std::uintptr_t kProcessSyncOffset = 0x3ca8300;
constexpr std::uintptr_t kDispatcherValidReturnOffset = 0x3ca841f;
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
constexpr std::uintptr_t kCurrentGameStateOffset = 0x5733568;
constexpr std::uintptr_t kDispatcherInvalidTargetOffset = 0x3ca84b0;
