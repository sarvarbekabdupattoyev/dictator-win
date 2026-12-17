# Local GNU (MinGW) builds of whisper.cpp through whisper-rs-sys only (docs/NATIVE_HELPER.md, "Build and ship").
#
# ggml drops the `lib` prefix of its static libraries on Windows (ggml.a, ggml-base.a, ggml-cpu.a), but rustc on the
# x86_64-pc-windows-gnu target only looks for lib<name>.a, so whisper-rs-sys cannot link them. Passed as
# CMAKE_PROJECT_INCLUDE (whisper-rs-sys forwards every CMAKE_* environment variable to CMake), this file runs after
# each project() call and, once the whole tree is configured, gives the ggml targets their `lib` prefix back
# (the GPU backends too: ggml-vulkan for the `gpu-vulkan` feature, T09).
# MSVC builds (CI, releases) produce ggml.lib, which rustc finds, and never use this file.
if(NOT COMMAND dictator_ggml_lib_prefix)
    function(dictator_ggml_lib_prefix)
        foreach(target ggml ggml-base ggml-cpu ggml-vulkan ggml-cuda)
            if(TARGET ${target})
                set_target_properties(${target} PROPERTIES PREFIX "lib")
            endif()
        endforeach()
    endfunction()
    cmake_language(DEFER DIRECTORY "${CMAKE_SOURCE_DIR}" CALL dictator_ggml_lib_prefix)
endif()
