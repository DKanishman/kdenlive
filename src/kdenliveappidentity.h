/*
SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#pragma once

#include "config-kdenlive.h"

#include <QDir>
#include <QFileInfo>
#include <QStandardPaths>
#include <QStringView>

namespace KdenliveAppIdentity
{
inline QString uiDefinitionResource()
{
    return QStringLiteral(":/kxmlgui5/" KDENLIVE_COMPONENT_NAME "/" KDENLIVE_COMPONENT_NAME "ui.rc");
}

inline QString existingUiCustomization()
{
    const auto relativePath = QStringLiteral("kxmlgui5/" KDENLIVE_COMPONENT_NAME "/" KDENLIVE_COMPONENT_NAME "ui.rc");
    if constexpr (KDENLIVE_WINDOWS_MCP_PREVIEW) {
        const auto dataDirectory = QStandardPaths::writableLocation(QStandardPaths::GenericDataLocation);
        if (dataDirectory.isEmpty()) {
            return {};
        }
        const auto userFile = QDir(dataDirectory).filePath(relativePath);
        return QFileInfo(userFile).isFile() ? userFile : QString();
    }
    return QStandardPaths::locate(QStandardPaths::GenericDataLocation, relativePath);
}

inline QString startupLockFile()
{
    return QDir::temp().absoluteFilePath(QStringLiteral(KDENLIVE_COMPONENT_NAME "lock"));
}

inline QString knewStuffConfig(QStringView category)
{
    return QStringLiteral(":data/" KDENLIVE_COMPONENT_NAME "_%1.knsrc").arg(category);
}

inline QString resolveKnewStuffConfig(const QString &configFile)
{
    if constexpr (KDENLIVE_WINDOWS_MCP_PREVIEW) {
        // Older effect and transition definitions name the stock resource prefix.
        for (const auto prefix : {QLatin1StringView(":data/kdenlive_"), QLatin1StringView(":/data/kdenlive_")}) {
            if (configFile.startsWith(prefix)) {
                return QStringLiteral(":data/" KDENLIVE_COMPONENT_NAME "_") + configFile.sliced(prefix.size());
            }
        }
    }
    return configFile;
}
}
