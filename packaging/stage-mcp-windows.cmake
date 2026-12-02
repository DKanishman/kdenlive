# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later

# See dev-docs/packaging.md for the native build and pinned GAVL replacement.
# PREFIX must be a separate CMake install tree containing Kdenlive and patched MLT.
cmake_minimum_required(VERSION 3.21)
if(POLICY CMP0207)
    cmake_policy(SET CMP0207 NEW)
endif()

if(NOT CMAKE_HOST_WIN32)
    message(FATAL_ERROR "Run this stage script on Windows with the matching MSYS2 UCRT64 SDK.")
endif()

if(NOT IS_DIRECTORY "${PREFIX}" OR NOT IS_DIRECTORY "${MSYS2_UCRT64}")
    message(FATAL_ERROR "Pass two existing directories with -DPREFIX and -DMSYS2_UCRT64.")
endif()
file(REAL_PATH "${PREFIX}" prefix)
file(REAL_PATH "${MSYS2_UCRT64}" sdk)
string(TOLOWER "${prefix}" folded_prefix)
string(TOLOWER "${sdk}" folded_sdk)
cmake_path(IS_PREFIX folded_prefix "${folded_sdk}" NORMALIZE sdk_inside_prefix)
cmake_path(IS_PREFIX folded_sdk "${folded_prefix}" NORMALIZE prefix_inside_sdk)
if(sdk_inside_prefix OR prefix_inside_sdk)
    message(FATAL_ERROR "The installer stage and the compiler SDK must be separate trees.")
endif()
set(bin "${prefix}/bin")
set(qt "${sdk}/share/qt6")

foreach(required bin/kdenlive.exe bin/kdenlive_render.exe bin/kdenlive-mcp.py
        bin/kdenlive-mcp-launch.py bin/melt.exe share/mlt/profiles/dv_pal
        bin/data/kdenlive-mcp-preview/effects bin/data/kdenlive-mcp-preview/profiles
        bin/data/knotifications6/kdenlive-mcp-preview.notifyrc)
    if(NOT EXISTS "${prefix}/${required}")
        message(FATAL_ERROR "Missing ${required}. Install the matching native editor and patched MLT into PREFIX first.")
    endif()
endforeach()

find_program(deployqt NAMES windeployqt.exe windeployqt6.exe PATHS "${sdk}/bin" NO_DEFAULT_PATH REQUIRED)
find_program(objdump NAMES objdump.exe PATHS "${sdk}/bin" NO_DEFAULT_PATH REQUIRED)
set(replaced_dlls qt6core.dll)
if(EXISTS "${sdk}/lib/frei0r-1/rgbparade.dll")
    if(NOT EXISTS "${GAVL_DLL}" OR IS_DIRECTORY "${GAVL_DLL}")
        message(FATAL_ERROR "Pass -DGAVL_DLL=<patched libgavl-1.dll> from packaging/windows/build-gavl.sh to keep the bundled Frei0r effects.")
    endif()
    file(SHA256 "${GAVL_DLL}" gavl_sha)
    file(SHA256 "${sdk}/bin/libgavl-1.dll" sdk_gavl_sha)
    if(gavl_sha STREQUAL sdk_gavl_sha)
        message(FATAL_ERROR "GAVL_DLL points to an unmodified SDK runtime. Build the patched Windows DLL first.")
    endif()
    execute_process(COMMAND "${objdump}" -p "${GAVL_DLL}" OUTPUT_VARIABLE gavl_exports COMMAND_ERROR_IS_FATAL ANY)
    if(NOT gavl_exports MATCHES "pei-x86-64" OR NOT gavl_exports MATCHES "gavl_video_frame_copy")
        message(FATAL_ERROR "GAVL_DLL must be a compatible Windows x64 GAVL runtime.")
    endif()
    file(COPY_FILE "${GAVL_DLL}" "${bin}/libgavl-1.dll" ONLY_IF_DIFFERENT)
    list(APPEND replaced_dlls libgavl-1.dll)
endif()
find_file(mlt_runtime NAMES libmlt-7.dll mlt-7.dll PATHS "${bin}" NO_DEFAULT_PATH REQUIRED)
execute_process(COMMAND "${objdump}" -p "${mlt_runtime}" OUTPUT_VARIABLE mlt_exports COMMAND_ERROR_IS_FATAL ANY)
if(NOT mlt_exports MATCHES "mlt_playlist_get_entries_info")
    message(FATAL_ERROR "The installed MLT lacks the MCP playlist snapshot export. Build and install the pinned patched MLT first.")
endif()
get_filename_component(source "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)
execute_process(
    COMMAND "${CMAKE_COMMAND}" -E env "PATH=${sdk}/bin;$ENV{PATH}"
        "${deployqt}" --dir "${bin}" --plugindir "${bin}/plugins"
        --qml-deploy-dir "${bin}/qml" --qmldir "${source}/src"
        --force --no-compiler-runtime "${bin}/kdenlive.exe"
    COMMAND_ERROR_IS_FATAL ANY
)

# Kdenlive selects org.kde.desktop at startup. The style and other KDE modules
# can be loaded dynamically and need to be present in the package's Qt paths.
file(COPY "${qt}/qml/org/kde" DESTINATION "${bin}/qml/org")
foreach(group iconengines kf6 kiconthemes6 styles)
    if(IS_DIRECTORY "${qt}/plugins/${group}")
        file(COPY "${qt}/plugins/${group}" DESTINATION "${bin}/plugins")
    endif()
endforeach()
foreach(group icons kf6 locale)
    if(IS_DIRECTORY "${sdk}/bin/data/${group}")
        file(COPY "${sdk}/bin/data/${group}" DESTINATION "${bin}/data")
    endif()
endforeach()
if(IS_DIRECTORY "${sdk}/lib/frei0r-1")
    file(COPY "${sdk}/lib/frei0r-1" DESTINATION "${prefix}/lib")
endif()
foreach(tool ffmpeg ffprobe ffplay kioworker)
    file(COPY_FILE "${sdk}/bin/${tool}.exe" "${bin}/${tool}.exe" ONLY_IF_DIFFERENT)
endforeach()
# MSYS2 can provide SDL2 through sdl2-compat. It loads SDL3 at runtime,
# so the SDL3 dependency does not appear in a scan of PE import tables.
find_file(sdl2_runtime NAMES SDL2.dll PATHS "${bin}" "${sdk}/bin" NO_DEFAULT_PATH REQUIRED)
file(STRINGS "${sdl2_runtime}" sdl3_dependency REGEX "[Ss][Dd][Ll]3\\.[Dd][Ll][Ll]" LIMIT_COUNT 1)
if(sdl3_dependency)
    find_file(sdl3_runtime NAMES SDL3.dll PATHS "${sdk}/bin" NO_DEFAULT_PATH REQUIRED)
    file(COPY_FILE "${sdl3_runtime}" "${bin}/SDL3.dll" ONLY_IF_DIFFERENT)
endif()
file(WRITE "${bin}/qt.conf" "[Paths]\nPrefix=.\nPlugins=plugins\nQmlImports=qml\n")

# Parse imports without executing the editor, renderer, or any plugin. Search
# only the selected SDK and the stage for redistributable dependencies.
set(CMAKE_GET_RUNTIME_DEPENDENCIES_PLATFORM windows+pe)
set(CMAKE_GET_RUNTIME_DEPENDENCIES_TOOL objdump)
set(CMAKE_GET_RUNTIME_DEPENDENCIES_COMMAND "${objdump}")
file(GLOB executables "${bin}/*.exe")
file(GLOB_RECURSE modules "${bin}/*.dll" "${prefix}/lib/*.dll")
file(GET_RUNTIME_DEPENDENCIES
    EXECUTABLES ${executables}
    LIBRARIES ${modules}
    DIRECTORIES "${bin}" "${sdk}/bin"
    PRE_EXCLUDE_REGEXES "^api-ms-win-" "^ext-ms-win-"
    RESOLVED_DEPENDENCIES_VAR resolved
    UNRESOLVED_DEPENDENCIES_VAR unresolved
    CONFLICTING_DEPENDENCIES_PREFIX conflicts
)
if(unresolved)
    message(FATAL_ERROR "DLLs missing from this runtime SDK: ${unresolved}")
endif()
file(REAL_PATH "$ENV{SystemRoot}" system_root)
string(TOLOWER "${system_root}" folded_system_root)
string(TOLOWER "${bin}" folded_bin)

# windeployqt installs Qt dependencies in bin, while SDK modules can resolve a
# dependency to that same file in the SDK. Prefer the staged application copy,
# rejecting any unrelated variant. The two selected runtime replacements may
# differ from their SDK copies because of deployment or the Windows GAVL fix.
foreach(name IN LISTS conflicts_FILENAMES)
    string(TOLOWER "${name}" folded_name)
    set(candidate_list "conflicts_${name}")
    set(staged "${bin}/${name}")
    if(NOT EXISTS "${staged}")
        message(FATAL_ERROR "Conflicting DLL ${name} has no installed copy: ${${candidate_list}}")
    endif()
    file(SHA256 "${staged}" staged_sha)
    foreach(candidate IN LISTS ${candidate_list})
        file(REAL_PATH "${candidate}" candidate_path)
        string(TOLOWER "${candidate_path}" folded_candidate)
        if(folded_candidate STREQUAL "${folded_bin}/${folded_name}")
            continue()
        endif()
        cmake_path(IS_PREFIX folded_sdk "${folded_candidate}" NORMALIZE candidate_in_sdk)
        file(SHA256 "${candidate_path}" candidate_sha)
        if(NOT candidate_in_sdk OR (NOT candidate_sha STREQUAL staged_sha AND NOT folded_name IN_LIST replaced_dlls))
            message(FATAL_ERROR "Conflicting DLL ${name} has an incompatible copy: ${candidate}")
        endif()
    endforeach()
endforeach()

foreach(dll IN LISTS resolved)
    file(REAL_PATH "${dll}" resolved_dll)
    string(TOLOWER "${resolved_dll}" folded_dll)
    cmake_path(IS_PREFIX folded_sdk "${folded_dll}" NORMALIZE in_sdk)
    cmake_path(IS_PREFIX folded_prefix "${folded_dll}" NORMALIZE in_stage)
    cmake_path(IS_PREFIX folded_system_root "${folded_dll}" NORMALIZE in_windows)
    if(in_sdk)
        get_filename_component(name "${resolved_dll}" NAME)
        if(NOT EXISTS "${bin}/${name}")
            file(COPY "${resolved_dll}" DESTINATION "${bin}")
        endif()
    elseif(NOT in_stage AND NOT in_windows)
        message(FATAL_ERROR "Unexpected DLL outside the install, SDK, and Windows directories: ${dll}")
    endif()
endforeach()

message(STATUS "Prepared the Windows MCP install tree at ${prefix}")
