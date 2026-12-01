cmake_minimum_required(VERSION 3.19)
project(roc_programmer LANGUAGES CXX)

# Use the same configured DAQ environment/compiler as the tracker library.
# This directory can also be added after the tracker Ui subdirectory in its build.
if(NOT TARGET otsdaq-mu2e-tracker::Ui)
  find_package(otsdaq-mu2e-tracker CONFIG REQUIRED)
endif()
find_package(nlohmann_json CONFIG REQUIRED)

add_executable(roc-programmer roc_programmer.cc backend/StandaloneProgrammingBackend.cc)
set_target_properties(roc-programmer PROPERTIES OUTPUT_NAME roc-programmer-core)
# Configure next to the backend, including generator-specific output directories.
# The launcher captures messages emitted before main() by linked DAQ libraries.
add_custom_command(TARGET roc-programmer POST_BUILD
  COMMAND ${CMAKE_COMMAND} -E copy
    "${CMAKE_CURRENT_SOURCE_DIR}/roc-programmer"
    "$<TARGET_FILE_DIR:roc-programmer>/roc-programmer"
  COMMAND chmod +x "$<TARGET_FILE_DIR:roc-programmer>/roc-programmer"
  VERBATIM)
set_property(TARGET roc-programmer APPEND PROPERTY LINK_DEPENDS
  "${CMAKE_CURRENT_SOURCE_DIR}/roc-programmer")
target_compile_features(roc-programmer PRIVATE cxx_std_20)
target_link_libraries(roc-programmer PRIVATE
  otsdaq-mu2e-tracker::Ui nlohmann_json::nlohmann_json)
install(TARGETS roc-programmer RUNTIME DESTINATION bin)
install(PROGRAMS roc-programmer DESTINATION bin)

