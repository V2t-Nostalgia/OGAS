cmake_minimum_required(VERSION 3.20)

project(iag_stellaris_native_runtime LANGUAGES CXX)

set(IAG_STELLARIS_VERSION "4.5.2" CACHE STRING "Exact supported game build profile")
set_property(CACHE IAG_STELLARIS_VERSION PROPERTY STRINGS "4.5.2" "4.5.4")
if(NOT IAG_STELLARIS_VERSION MATCHES "^4\\.5\\.(2|4)$")
  message(FATAL_ERROR "Unsupported Stellaris profile: ${IAG_STELLARIS_VERSION}")
endif()

file(
  GLOB IAG_NATIVE_RUNTIME_ACTION_SOURCES
  CONFIGURE_DEPENDS
  "${CMAKE_CURRENT_SOURCE_DIR}/actions/*.cpp"
)

if(WIN32)
  if(NOT IAG_STELLARIS_VERSION STREQUAL "4.5.2")
    message(FATAL_ERROR "The 4.5.4 port is Linux-only")
  endif()
  set(IAG_NATIVE_RUNTIME_PLATFORM_SOURCE runtime_windows.cpp)
  set(IAG_NATIVE_RUNTIME_VERSION_SOURCE versions/stellaris_4_5_2_windows.cpp)
else()
  set(IAG_NATIVE_RUNTIME_PLATFORM_SOURCE runtime.cpp)
  if(IAG_STELLARIS_VERSION STREQUAL "4.5.4")
    set(IAG_NATIVE_RUNTIME_VERSION_SOURCE versions/stellaris_4_5_4.cpp)
    add_compile_definitions(IAG_NATIVE_RUNTIME_GAME_454=1)
  else()
    set(IAG_NATIVE_RUNTIME_VERSION_SOURCE versions/stellaris_4_5_2.cpp)
  endif()
endif()

add_library(
  iag_stellaris_native_runtime
  SHARED
    ${IAG_NATIVE_RUNTIME_PLATFORM_SOURCE}
    game_api.cpp
    multiplayer_guard.cpp
    multiplayer_profile.cpp
    command_builder.cpp
    command_producers.cpp
    sdk_metadata.cpp
    sdk_probe.cpp
    serialization_probe.cpp
    native_object_query.cpp
    native_navigation.cpp
    affordance_probe.cpp
    typed_constructor.cpp
    research_session.cpp
    actor_control.cpp
    state_query.cpp
    ${IAG_NATIVE_RUNTIME_ACTION_SOURCES}
    ${IAG_NATIVE_RUNTIME_VERSION_SOURCE}
)
target_compile_features(iag_stellaris_native_runtime PRIVATE cxx_std_20)
target_include_directories(
  iag_stellaris_native_runtime
  PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/actions
)
set(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER "" CACHE FILEPATH
    "Optional generated SDK for an isolated research acceptance build")
if(IAG_STELLARIS_VERSION STREQUAL "4.5.4" AND NOT IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER)
  message(FATAL_ERROR "4.5.4 requires its independently recovered exact-ELF SDK header")
endif()
if(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER)
  if(NOT IS_ABSOLUTE "${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}" OR
     NOT EXISTS "${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
    message(FATAL_ERROR "Research SDK header must be an existing absolute path")
  endif()
  target_compile_definitions(iag_stellaris_native_runtime PRIVATE
    IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
endif()
set(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER "" CACHE FILEPATH
    "Optional exact-ELF constructor ABI metadata for disposable validation")
if(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
  if(NOT IS_ABSOLUTE "${IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER}" OR
     NOT EXISTS "${IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER}")
    message(FATAL_ERROR "Constructor profile must be an existing absolute generated header")
  endif()
  target_compile_definitions(iag_stellaris_native_runtime PRIVATE
    IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER="${IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER}")
endif()
if(MSVC)
  target_compile_definitions(
    iag_stellaris_native_runtime
    PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX
  )
  target_compile_options(
    iag_stellaris_native_runtime
    PRIVATE /W4 /WX /EHsc /permissive-
  )
else()
  target_compile_options(
    iag_stellaris_native_runtime
    PRIVATE -Wall -Wextra -Wpedantic -Werror -fvisibility=hidden
  )
  target_link_libraries(iag_stellaris_native_runtime PRIVATE dl pthread)
endif()
set_target_properties(
  iag_stellaris_native_runtime
  PROPERTIES
    OUTPUT_NAME "iag_stellaris_native_runtime"
)
if(WIN32)
  set_target_properties(iag_stellaris_native_runtime PROPERTIES PREFIX "")
else()
  set_target_properties(iag_stellaris_native_runtime PROPERTIES PREFIX "lib")
endif()

if(WIN32)
  add_executable(
    iag_stellaris_native_runtime_loader
    platform/windows/native_runtime_loader.cpp
  )
  target_compile_features(
    iag_stellaris_native_runtime_loader PRIVATE cxx_std_20
  )
  target_compile_definitions(
    iag_stellaris_native_runtime_loader
    PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX
  )
  target_compile_options(
    iag_stellaris_native_runtime_loader
    PRIVATE /W4 /WX /EHsc /permissive-
  )
endif()

option(
  IAG_NATIVE_RUNTIME_BUILD_TESTS
  "Build native runtime contract tests"
  OFF
)
if(IAG_NATIVE_RUNTIME_BUILD_TESTS)
  enable_testing()
  if(NOT WIN32)
    add_executable(iag_native_actor_control_test tests/actor_control_test.cpp game_api.cpp)
    target_compile_features(iag_native_actor_control_test PRIVATE cxx_std_20)
    target_include_directories(iag_native_actor_control_test PRIVATE include)
    target_compile_options(iag_native_actor_control_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    target_link_libraries(iag_native_actor_control_test PRIVATE pthread)
    add_test(NAME native_actor_control COMMAND iag_native_actor_control_test)
  endif()
  add_executable(iag_native_runtime_lane_test tests/lane_telemetry_test.cpp)
  target_compile_features(iag_native_runtime_lane_test PRIVATE cxx_std_20)
  target_include_directories(iag_native_runtime_lane_test PRIVATE include)
  if(MSVC)
    target_compile_options(iag_native_runtime_lane_test PRIVATE /W4 /WX /EHsc /permissive-)
  else()
    target_compile_options(iag_native_runtime_lane_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    target_link_libraries(iag_native_runtime_lane_test PRIVATE pthread)
  endif()
  add_test(NAME native_runtime_request_lane COMMAND iag_native_runtime_lane_test)
  add_executable(
    iag_native_runtime_action_contract_test
      tests/action_contract_test.cpp
      game_api.cpp
      state_query.cpp
      ${IAG_NATIVE_RUNTIME_ACTION_SOURCES}
      ${IAG_NATIVE_RUNTIME_VERSION_SOURCE}
  )
  target_compile_features(
    iag_native_runtime_action_contract_test
    PRIVATE cxx_std_20
  )
  target_include_directories(
    iag_native_runtime_action_contract_test
    PRIVATE
      ${CMAKE_CURRENT_SOURCE_DIR}/include
      ${CMAKE_CURRENT_SOURCE_DIR}/actions
  )
  if(MSVC)
    target_compile_definitions(
      iag_native_runtime_action_contract_test
      PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX
    )
    target_compile_options(
      iag_native_runtime_action_contract_test
      PRIVATE /W4 /WX /EHsc /permissive-
    )
  else()
    target_compile_options(
      iag_native_runtime_action_contract_test
      PRIVATE -Wall -Wextra -Wpedantic -Werror
    )
  endif()
  add_test(
    NAME native_runtime_action_contract
    COMMAND iag_native_runtime_action_contract_test
  )
  add_test(
    NAME native_runtime_manifest_dump
    COMMAND iag_native_runtime_action_contract_test --dump-manifest
  )
  add_executable(
    iag_native_runtime_command_builder_test
      tests/command_builder_test.cpp
      research_session.cpp
      actor_control.cpp
      command_builder.cpp
      command_producers.cpp
      sdk_metadata.cpp
      sdk_probe.cpp
      serialization_probe.cpp
      native_object_query.cpp
      native_navigation.cpp
      affordance_probe.cpp
      typed_constructor.cpp
      game_api.cpp
      ${IAG_NATIVE_RUNTIME_VERSION_SOURCE}
  )
  target_compile_features(iag_native_runtime_command_builder_test PRIVATE cxx_std_20)
  target_include_directories(iag_native_runtime_command_builder_test PRIVATE include)
  if(MSVC)
    target_compile_options(iag_native_runtime_command_builder_test PRIVATE /W4 /WX /EHsc /permissive-)
  else()
    target_compile_options(iag_native_runtime_command_builder_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
    target_link_libraries(iag_native_runtime_command_builder_test PRIVATE dl)
    target_link_options(iag_native_runtime_command_builder_test PRIVATE
      "-Wl,--wrap=_ZN3iag14native_runtime27ActorControlWorldGenerationEv")
  endif()
  add_test(
    NAME native_runtime_generated_command_builder
    COMMAND iag_native_runtime_command_builder_test
  )
  add_executable(iag_native_runtime_command_producers_test
    tests/command_producers_test.cpp command_builder.cpp command_producers.cpp
    sdk_metadata.cpp sdk_probe.cpp serialization_probe.cpp native_object_query.cpp native_navigation.cpp affordance_probe.cpp typed_constructor.cpp game_api.cpp ${IAG_NATIVE_RUNTIME_VERSION_SOURCE})
  target_compile_features(iag_native_runtime_command_producers_test PRIVATE cxx_std_20)
  target_include_directories(iag_native_runtime_command_producers_test PRIVATE include)
  if(MSVC)
    target_compile_options(iag_native_runtime_command_producers_test PRIVATE /W4 /WX /EHsc /permissive-)
  else()
    target_compile_options(iag_native_runtime_command_producers_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
  endif()
  add_test(NAME native_runtime_domain_command_producers COMMAND iag_native_runtime_command_producers_test)
  add_executable(iag_native_runtime_typed_constructor_abi_test
    tests/typed_constructor_abi_test.cpp game_api.cpp)
  target_compile_features(iag_native_runtime_typed_constructor_abi_test PRIVATE cxx_std_20)
  target_include_directories(iag_native_runtime_typed_constructor_abi_test PRIVATE include)
  if(MSVC)
    target_compile_options(iag_native_runtime_typed_constructor_abi_test PRIVATE /W4 /WX /EHsc /permissive-)
  else()
    target_compile_options(iag_native_runtime_typed_constructor_abi_test PRIVATE -Wall -Wextra -Wpedantic -Werror)
  endif()
  if(IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER)
    target_compile_definitions(iag_native_runtime_typed_constructor_abi_test PRIVATE
      IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER="${IAG_NATIVE_RUNTIME_TYPED_CONSTRUCTOR_HEADER}")
  endif()
  add_test(NAME native_runtime_typed_constructor_abi COMMAND iag_native_runtime_typed_constructor_abi_test)
  set_tests_properties(native_runtime_typed_constructor_abi PROPERTIES SKIP_RETURN_CODE 77)
  add_executable(iag_native_runtime_typed_allocation_test
    tests/typed_allocation_test.cpp command_builder.cpp game_api.cpp)
  target_compile_features(iag_native_runtime_typed_allocation_test PRIVATE cxx_std_20)
  target_include_directories(iag_native_runtime_typed_allocation_test PRIVATE include)
  if(MSVC)
    target_compile_options(iag_native_runtime_typed_allocation_test PRIVATE /W4 /WX /EHsc /permissive- /O2)
  else()
    target_compile_options(iag_native_runtime_typed_allocation_test PRIVATE -Wall -Wextra -Wpedantic -Werror -O2)
  endif()
  add_test(NAME native_runtime_typed_raw_allocation COMMAND iag_native_runtime_typed_allocation_test)
  if(IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER)
    foreach(target iag_native_runtime_command_builder_test iag_native_runtime_command_producers_test)
      target_compile_definitions(${target} PRIVATE
        IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER="${IAG_NATIVE_RUNTIME_RECOVERED_SDK_HEADER}")
    endforeach()
  endif()
  foreach(target iag_native_runtime_action_contract_test
      iag_native_runtime_command_builder_test iag_native_runtime_command_producers_test
      iag_native_runtime_typed_constructor_abi_test iag_native_runtime_typed_allocation_test)
    target_sources(${target} PRIVATE multiplayer_guard.cpp multiplayer_profile.cpp)
    if(NOT MSVC)
      target_link_libraries(${target} PRIVATE pthread)
    endif()
  endforeach()
  add_executable(iag_multiplayer_guard_test tests/multiplayer_guard_test.cpp
    multiplayer_guard.cpp multiplayer_profile.cpp game_api.cpp)
  target_include_directories(iag_multiplayer_guard_test PRIVATE include)
  target_compile_features(iag_multiplayer_guard_test PRIVATE cxx_std_20)
  if(MSVC)
    target_compile_options(iag_multiplayer_guard_test PRIVATE /W4 /WX /EHsc /permissive- /UNDEBUG)
  else()
    target_compile_options(iag_multiplayer_guard_test PRIVATE -Wall -Wextra -Wpedantic -Werror -UNDEBUG)
    target_link_libraries(iag_multiplayer_guard_test PRIVATE pthread)
  endif()
  add_test(NAME multiplayer_guard_concurrency COMMAND iag_multiplayer_guard_test)
endif()
