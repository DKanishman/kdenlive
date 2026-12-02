# SPDX-License-Identifier: BSD-2-Clause
# SPDX-FileCopyrightText: Julius Künzel <julius.kuenzel@kde.org>

set(config_files)
foreach(config renderprofiles wipes keyboardschemes titles luts effects)
    set(filename "${CMAKE_CURRENT_BINARY_DIR}/${KDENLIVE_COMPONENT_NAME}_${config}.knsrc")
    configure_file("kdenlive_${config}.knsrc.in" "${filename}" @ONLY)
    list(APPEND config_files "${filename}")
endforeach()

install(FILES ${config_files} DESTINATION ${KDE_INSTALL_KNSRCDIR})
set(KDENLIVE_KNS_CONFIG_FILES "${config_files}" PARENT_SCOPE)
set(KDENLIVE_KNS_CONFIG_DIR "${CMAKE_CURRENT_BINARY_DIR}" PARENT_SCOPE)

