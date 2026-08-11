cmake_minimum_required(VERSION 3.16)
project(nuwa_shim CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

if(CMAKE_SYSTEM_PROCESSOR MATCHES "aarch64")
    set(NUWA_VENDOR_ARCH "aarch64-linux-gnu")
elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|AMD64")
    set(NUWA_VENDOR_ARCH "x86_64-linux-gnu")
elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "arm")
    set(NUWA_VENDOR_ARCH "arm-linux-gnueabihf")
else()
    message(FATAL_ERROR "Unsupported architecture for the Angstrong vendor SDK: ${CMAKE_SYSTEM_PROCESSOR}")
endif()

set(NUWA_VENDOR_DIR ${CMAKE_CURRENT_SOURCE_DIR}/vendor)
set(NUWA_VENDOR_LIB_DIR ${NUWA_VENDOR_DIR}/lib/${NUWA_VENDOR_ARCH})

if(NOT EXISTS ${NUWA_VENDOR_LIB_DIR})
    message(FATAL_ERROR "No vendored Angstrong SDK libs for ${NUWA_VENDOR_ARCH} at ${NUWA_VENDOR_LIB_DIR}")
endif()

add_library(nuwa_shim SHARED nuwa_shim.cpp)
target_include_directories(nuwa_shim PRIVATE ${NUWA_VENDOR_DIR}/include)
target_link_directories(nuwa_shim PRIVATE ${NUWA_VENDOR_LIB_DIR})
target_link_libraries(nuwa_shim PRIVATE AngstrongCameraSdk pthread)

# Runtime-load the vendor .so siblings (libasusb, libasuvc, ...) from the vendored
# lib dir itself, so users don't need to set LD_LIBRARY_PATH.
set_target_properties(nuwa_shim PROPERTIES
    BUILD_WITH_INSTALL_RPATH TRUE
    INSTALL_RPATH "${NUWA_VENDOR_LIB_DIR}"
)
