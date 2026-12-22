cmake_minimum_required(VERSION 3.24)

project(ctk_boost LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

option(CTK_BOOST_BUILD_PYTHON "Build the _ctk_boost Python extension module" ON)
option(CTK_BOOST_BUILD_TESTS "Build the pure C++ GoogleTest suite" OFF)
option(CTK_BOOST_BUILD_FUZZ "Build the libFuzzer render pipeline harness" OFF)
option(CTK_BOOST_ENABLE_SANITIZERS "Enable AddressSanitizer and UndefinedBehaviorSanitizer" OFF)

# ------------------------------------------------------------------------------
# Dependencies (pure C++20 SDF rasterizer — no Blend2D / AsmJit required)
# ------------------------------------------------------------------------------
include(${CMAKE_CURRENT_SOURCE_DIR}/cmake/CPM.cmake)

# ------------------------------------------------------------------------------
# Helper for compiler/sanitizer flags
# ------------------------------------------------------------------------------
function(ctk_boost_apply_flags target_name)
    if(MSVC)
        target_compile_options(${target_name} PRIVATE /W4 /permissive- /EHsc)
        if(CMAKE_BUILD_TYPE STREQUAL "Release")
            target_compile_options(${target_name} PRIVATE /O2)
        endif()
        if(CTK_BOOST_ENABLE_SANITIZERS)
            target_compile_options(${target_name} PRIVATE /fsanitize=address /Zi)
        endif()
    else()
        target_compile_options(${target_name} PRIVATE -Wall -Wextra -Wno-unused-parameter -fexceptions)
        if(CTK_BOOST_ENABLE_SANITIZERS)
            target_compile_options(${target_name} PRIVATE -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer)
            target_link_options(${target_name} PRIVATE -fsanitize=address,undefined)
        elseif(CMAKE_BUILD_TYPE STREQUAL "Debug")
            target_compile_options(${target_name} PRIVATE -O0 -g)
        elseif(CMAKE_BUILD_TYPE STREQUAL "ReleaseWithDebInfo" OR CMAKE_BUILD_TYPE STREQUAL "RelWithDebInfo")
            target_compile_options(${target_name} PRIVATE -O3 -g -fno-omit-frame-pointer -fno-math-errno)
        else()
            target_compile_options(${target_name} PRIVATE -O3 -fno-math-errno)
        endif()
    endif()
endfunction()

# ------------------------------------------------------------------------------
# Pure C++ Core Library (zero Python / Tk dependency)
# ------------------------------------------------------------------------------
add_library(ctk_boost_core STATIC
    src/renderer.cpp
)
target_include_directories(ctk_boost_core
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
)
ctk_boost_apply_flags(ctk_boost_core)

# ------------------------------------------------------------------------------
# Pure C++ Unit Tests (GoogleTest via CPM)
# ------------------------------------------------------------------------------
if(CTK_BOOST_BUILD_TESTS)
    enable_testing()
    CPMAddPackage(
        NAME googletest
        GITHUB_REPOSITORY google/googletest
        GIT_TAG v1.15.2
        GIT_SHALLOW TRUE
        OPTIONS
            "INSTALL_GTEST OFF"
            "gtest_force_shared_crt ON"
    )
    add_executable(test_renderer
        tests/cpp/test_renderer.cpp
        tests/cpp/test_adversarial_renderer.cpp
    )
    target_link_libraries(test_renderer PRIVATE ctk_boost_core GTest::gtest_main)
    ctk_boost_apply_flags(test_renderer)

    include(GoogleTest)
    gtest_discover_tests(test_renderer)
endif()

# ------------------------------------------------------------------------------
# LibFuzzer Guided Fuzz Target (Clang + ASan + UBSan)
# ------------------------------------------------------------------------------
if(CTK_BOOST_BUILD_FUZZ)
    add_executable(ctk_boost_fuzz
        tests/fuzz/fuzz_render_pipeline.cpp
    )
    target_link_libraries(ctk_boost_fuzz PRIVATE ctk_boost_core)
    target_compile_options(ctk_boost_fuzz PRIVATE -O1 -g -fsanitize=fuzzer,address,undefined -fno-omit-frame-pointer)
    target_link_options(ctk_boost_fuzz PRIVATE -fsanitize=fuzzer,address,undefined)
endif()

# ------------------------------------------------------------------------------
# Python Extension Module (_ctk_boost via nanobind + Tcl/Tk stubs)
# ------------------------------------------------------------------------------
if(CTK_BOOST_BUILD_PYTHON)
    find_package(Python COMPONENTS Interpreter Development.Module REQUIRED)

    find_package(nanobind CONFIG QUIET)
    if(NOT nanobind_FOUND)
        CPMAddPackage(
            NAME nanobind
            GITHUB_REPOSITORY wjakob/nanobind
            GIT_TAG v2.5.0
            GIT_SHALLOW TRUE
        )
    endif()

    find_package(PkgConfig QUIET)
    if(PkgConfig_FOUND)
        pkg_check_modules(TK_PKG QUIET tk tk8.6 tk86)
        pkg_check_modules(TCL_PKG QUIET tcl tcl8.6 tcl86)
    endif()

    find_path(TK_INCLUDE_PATH
        NAMES tk.h
        HINTS
            ${TK_PKG_INCLUDE_DIRS}
            ${Python_INCLUDE_DIRS}
            /opt/homebrew/opt/tcl-tk/include
            /usr/local/opt/tcl-tk/include
            /usr/include/tcl8.6
            /usr/include/tk8.6
            /usr/include
        PATH_SUFFIXES tcl8.6 tk8.6 tcl tk include
    )
    find_path(TCL_INCLUDE_PATH
        NAMES tcl.h
        HINTS
            ${TCL_PKG_INCLUDE_DIRS}
            ${Python_INCLUDE_DIRS}
            /opt/homebrew/opt/tcl-tk/include
            /usr/local/opt/tcl-tk/include
            /usr/include/tcl8.6
            /usr/include
        PATH_SUFFIXES tcl8.6 tcl include
    )
    find_library(TK_STUB_LIBRARY
        NAMES tkstub8.6 tkstub86 tkstub
        HINTS
            ${TK_PKG_LIBRARY_DIRS}
            ${Python_LIBRARY_DIRS}
            /opt/homebrew/opt/tcl-tk/lib
            /usr/local/opt/tcl-tk/lib
            /usr/lib
            /usr/lib/x86_64-linux-gnu
            /usr/lib/aarch64-linux-gnu
    )
    find_library(TCL_STUB_LIBRARY
        NAMES tclstub8.6 tclstub86 tclstub
        HINTS
            ${TCL_PKG_LIBRARY_DIRS}
            ${Python_LIBRARY_DIRS}
            /opt/homebrew/opt/tcl-tk/lib
            /usr/local/opt/tcl-tk/lib
            /usr/lib
            /usr/lib/x86_64-linux-gnu
            /usr/lib/aarch64-linux-gnu
    )

    if(NOT TK_INCLUDE_PATH OR NOT TCL_INCLUDE_PATH OR NOT TK_STUB_LIBRARY OR NOT TCL_STUB_LIBRARY)
        message(FATAL_ERROR "Tcl/Tk headers and stub libraries are required to build _ctk_boost.")
    endif()

    nanobind_add_module(
        _ctk_boost
        NB_STATIC
        src/bindings.cpp
    )
    target_include_directories(_ctk_boost PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/src
        ${TK_INCLUDE_PATH}
        ${TCL_INCLUDE_PATH}
    )
    target_compile_definitions(_ctk_boost PRIVATE USE_TCL_STUBS USE_TK_STUBS)
    target_link_libraries(_ctk_boost PRIVATE
        ctk_boost_core
        ${TK_STUB_LIBRARY}
        ${TCL_STUB_LIBRARY}
    )
    ctk_boost_apply_flags(_ctk_boost)

    install(TARGETS _ctk_boost LIBRARY DESTINATION ctk_boost RUNTIME DESTINATION ctk_boost ARCHIVE DESTINATION ctk_boost)
endif()
