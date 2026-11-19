cmake_minimum_required(VERSION 3.20)

project(iag_stellaris_command_probe LANGUAGES CXX)

add_library(iag_stellaris_command_probe SHARED command_probe.cpp)
target_compile_features(iag_stellaris_command_probe PRIVATE cxx_std_20)
target_compile_options(
  iag_stellaris_command_probe
  PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer
)
target_link_libraries(iag_stellaris_command_probe PRIVATE dl pthread)

# Same bounded recording/writer/rotation implementation, exact new-build hooks
# and generated inline Command layouts. The 4.4.6 target remains unchanged.
add_library(iag_stellaris_command_probe_4_5_2 SHARED command_probe.cpp)
target_compile_features(iag_stellaris_command_probe_4_5_2 PRIVATE cxx_std_20)
target_include_directories(iag_stellaris_command_probe_4_5_2 PRIVATE ../include)
target_compile_definitions(iag_stellaris_command_probe_4_5_2 PRIVATE IAG_COMMAND_PROBE_4_5_2=1)
target_compile_options(iag_stellaris_command_probe_4_5_2 PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer)
target_link_libraries(iag_stellaris_command_probe_4_5_2 PRIVATE dl pthread)
add_library(iag_stellaris_command_probe_4_5_4 SHARED command_probe.cpp)
target_compile_features(iag_stellaris_command_probe_4_5_4 PRIVATE cxx_std_20)
target_include_directories(iag_stellaris_command_probe_4_5_4 PRIVATE ../include)
target_compile_definitions(iag_stellaris_command_probe_4_5_4 PRIVATE
  IAG_COMMAND_PROBE_PROFILE_HEADER="command_probe_4_5_4.h")
target_compile_options(iag_stellaris_command_probe_4_5_4 PRIVATE
  -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer)
target_link_libraries(iag_stellaris_command_probe_4_5_4 PRIVATE dl pthread)
set(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER "" CACHE FILEPATH "Existing recovered SDK for isolated capture validation")
if(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER)
  if(NOT IS_ABSOLUTE "${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}" OR NOT EXISTS "${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
    message(FATAL_ERROR "Research SDK header must be an existing absolute file")
  endif()
  target_compile_definitions(iag_stellaris_command_probe_4_5_2 PRIVATE
    IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
  target_compile_definitions(iag_stellaris_command_probe_4_5_4 PRIVATE
    IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
endif()

add_library(iag_stellaris_payload_probe SHARED payload_probe.cpp)
target_compile_features(iag_stellaris_payload_probe PRIVATE cxx_std_20)
target_compile_options(
  iag_stellaris_payload_probe
  PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer
)
target_link_libraries(iag_stellaris_payload_probe PRIVATE dl pthread)

add_library(iag_stellaris_event_state_probe SHARED event_state_probe.cpp)
target_compile_features(iag_stellaris_event_state_probe PRIVATE cxx_std_20)
target_compile_options(
  iag_stellaris_event_state_probe
  PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer
)
target_link_libraries(iag_stellaris_event_state_probe PRIVATE dl pthread)

# Exact-call counter for the AI megastructure siting investigation. This is a
# research-only target: it is deliberately not linked into the runtime or any
# production probe and refuses to install unless explicitly armed.
add_library(
  iag_stellaris_ai_megastructure_counter_probe
  SHARED
  ai_megastructure_counter_probe.cpp
)
target_compile_features(
  iag_stellaris_ai_megastructure_counter_probe
  PRIVATE cxx_std_20
)
target_compile_options(
  iag_stellaris_ai_megastructure_counter_probe
  PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer
)
target_link_libraries(
  iag_stellaris_ai_megastructure_counter_probe
  PRIVATE dl pthread
)

option(
  IAG_STELLARIS_RESEARCH_BUILD_TESTS
  "Build research probe support tests"
  OFF
)
if(IAG_STELLARIS_RESEARCH_BUILD_TESTS)
  enable_testing()
  add_executable(
    iag_rotating_probe_log_test
    rotating_probe_log_test.cpp
  )
  target_compile_features(iag_rotating_probe_log_test PRIVATE cxx_std_20)
  target_compile_options(
    iag_rotating_probe_log_test
    PRIVATE -Wall -Wextra -Wpedantic -Werror
  )
  add_test(
    NAME rotating_probe_log
    COMMAND iag_rotating_probe_log_test
  )
  add_executable(iag_command_probe_4_5_2_test command_probe_test.cpp)
  target_compile_features(iag_command_probe_4_5_2_test PRIVATE cxx_std_20)
  target_include_directories(iag_command_probe_4_5_2_test PRIVATE ../include)
  target_compile_options(iag_command_probe_4_5_2_test PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer)
  target_link_libraries(iag_command_probe_4_5_2_test PRIVATE dl pthread)
  if(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER)
    target_compile_definitions(iag_command_probe_4_5_2_test PRIVATE
      IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
  endif()
  add_test(NAME command_probe_4_5_2_consumed_ownership COMMAND iag_command_probe_4_5_2_test)
  add_executable(iag_command_probe_4_5_4_test command_probe_test.cpp)
  target_compile_features(iag_command_probe_4_5_4_test PRIVATE cxx_std_20)
  target_include_directories(iag_command_probe_4_5_4_test PRIVATE ../include)
  target_compile_definitions(iag_command_probe_4_5_4_test PRIVATE
    IAG_COMMAND_PROBE_PROFILE_HEADER="command_probe_4_5_4.h")
  target_compile_options(iag_command_probe_4_5_4_test PRIVATE
    -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer)
  target_link_libraries(iag_command_probe_4_5_4_test PRIVATE dl pthread)
  if(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER)
    target_compile_definitions(iag_command_probe_4_5_4_test PRIVATE
      IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
  endif()
  add_test(NAME command_probe_4_5_4_consumed_ownership COMMAND iag_command_probe_4_5_4_test)
endif()

add_library(
  iag_stellaris_observer_takeover_probe
  SHARED
    observer_takeover_probe.cpp
    ../game_api.cpp
    ../actions/action_registry.cpp
    ../actions/move_fleet.cpp
    ../versions/stellaris_4_4_6.cpp
)
target_compile_features(
  iag_stellaris_observer_takeover_probe
  PRIVATE cxx_std_20
)
target_include_directories(
  iag_stellaris_observer_takeover_probe
  PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../include
    ${CMAKE_CURRENT_SOURCE_DIR}/../actions
)
target_compile_options(
  iag_stellaris_observer_takeover_probe
  PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-omit-frame-pointer
)
target_link_libraries(
  iag_stellaris_observer_takeover_probe
  PRIVATE dl pthread
)

set_target_properties(
  iag_stellaris_command_probe
  PROPERTIES
    OUTPUT_NAME "iag_stellaris_command_probe"
    PREFIX "lib"
)

set_target_properties(
  iag_stellaris_payload_probe
  PROPERTIES
    OUTPUT_NAME "iag_stellaris_payload_probe"
    PREFIX "lib"
)

set_target_properties(
  iag_stellaris_event_state_probe
  PROPERTIES
    OUTPUT_NAME "iag_stellaris_event_state_probe"
    PREFIX "lib"
)

set_target_properties(
  iag_stellaris_ai_megastructure_counter_probe
  PROPERTIES
    OUTPUT_NAME "iag_stellaris_ai_megastructure_counter_probe"
    PREFIX "lib"
)

set_target_properties(
  iag_stellaris_observer_takeover_probe
  PROPERTIES
    OUTPUT_NAME "iag_stellaris_observer_takeover_probe"
    PREFIX "lib"
)
