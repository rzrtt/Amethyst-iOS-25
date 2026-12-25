# MobileGlues for this machine. It comes with libraries for Android and iOS only, so the shader converter is built from
# source here. This needs Clang 18 or newer.

cmake_minimum_required(VERSION 3.22.1)
project(mobileglues_test C CXX)

set(SOURCE ${CMAKE_CURRENT_SOURCE_DIR}/../../Natives/external/MobileGlues/src/main/cpp CACHE PATH "MobileGlues")
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
add_compile_options(-w)

foreach(option ENABLE_OPT ENABLE_HLSL GLSLANG_TESTS ENABLE_GLSLANG_BINARIES BUILD_EXTERNAL GLSLANG_ENABLE_INSTALL
        SPIRV_CROSS_CLI SPIRV_CROSS_ENABLE_TESTS SPIRV_CROSS_SHARED SPIRV_CROSS_ENABLE_HLSL SPIRV_CROSS_ENABLE_MSL)
    set(${option} OFF CACHE BOOL "" FORCE)
endforeach()
# The version in the app, its headers are in include/glslang. The source in 3rdparty is newer and turns discard into
# something that SPIRV-Cross refuses.
include(FetchContent)
FetchContent_Declare(glslang URL https://github.com/KhronosGroup/glslang/archive/refs/tags/15.0.0.tar.gz
        URL_HASH SHA256=c31c8c2e89af907507c0631273989526ee7d5cdf7df95ececd628fd7b811e064)
FetchContent_MakeAvailable(glslang)
add_subdirectory(${SOURCE}/3rdparty/SPIRV-Cross spirv-cross)

# The same files in the same order as in the app
file(READ ${SOURCE}/CMakeLists.txt text)
string(REGEX MATCH "SHARED([^)]*)" _ "${text}")
string(REGEX MATCHALL "[^ \t\r\n]+" files "${CMAKE_MATCH_1}")
list(TRANSFORM files PREPEND ${SOURCE}/)

add_library(mobileglues SHARED ${files})
target_include_directories(mobileglues PRIVATE include ${SOURCE}/include ${SOURCE}/3rdparty/glm ${SOURCE}/3rdparty/xxhash)
# The standard library of Android and iOS includes these headers on its own
target_compile_options(mobileglues PRIVATE "SHELL:-include math.h" "SHELL:-include stdarg.h")
target_link_libraries(mobileglues PRIVATE glslang SPIRV spirv-cross-c ${CMAKE_DL_LIBS})
