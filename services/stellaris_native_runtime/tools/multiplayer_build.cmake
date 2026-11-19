# Isolated experiment integration; main CMake ownership remains with the parent.
function(add_multiplayer_guard_sources)
  foreach(target iag_stellaris_native_runtime iag_native_runtime_action_contract_test
      iag_native_runtime_command_builder_test iag_native_runtime_command_producers_test
      iag_native_runtime_typed_constructor_abi_test iag_native_runtime_typed_allocation_test)
    if(TARGET ${target})
      target_sources(${target} PRIVATE multiplayer_guard.cpp multiplayer_profile.cpp)
    endif()
  endforeach()
  add_executable(iag_multiplayer_guard_test tests/multiplayer_guard_test.cpp
    multiplayer_guard.cpp multiplayer_profile.cpp game_api.cpp)
  target_include_directories(iag_multiplayer_guard_test PRIVATE include)
  target_compile_features(iag_multiplayer_guard_test PRIVATE cxx_std_20)
  target_compile_options(iag_multiplayer_guard_test PRIVATE -Wall -Wextra -Wpedantic -Werror -UNDEBUG)
  target_link_libraries(iag_multiplayer_guard_test PRIVATE pthread)
  add_test(NAME multiplayer_guard_concurrency COMMAND iag_multiplayer_guard_test)
endfunction()
cmake_language(DEFER CALL add_multiplayer_guard_sources)
