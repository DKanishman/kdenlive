/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#pragma once

#include <QJsonObject>
#include <QStringList>
#include <optional>

/** Direct filesystem arguments supplied to typed MCP edit tools. Existing
 *  project references, editor-managed files and concurrent filesystem changes
 *  remain outside this path policy.
 */
class McpFileGrants
{
public:
    static std::optional<McpFileGrants> fromDirectories(const QStringList &paths, QString *error = nullptr);
    const QStringList &roots() const;
    QString resolve(const QString &path) const;
    bool resolveToolPaths(const QString &tool, QJsonObject &arguments, const QString &currentProjectPath) const;

private:
    QStringList m_roots;
};
