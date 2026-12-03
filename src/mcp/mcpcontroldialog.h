/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#pragma once

#include "mcpaccess.h"
#include "mcpfilegrants.h"

class QApplication;
class MainWindow;

int runMcpEditor(QApplication &app, MainWindow &window, const std::optional<QString> &socket, McpAccess::Mode access, const McpFileGrants &grants);
