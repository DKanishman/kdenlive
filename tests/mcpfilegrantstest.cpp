/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#include "../src/mcp/mcpfilegrants.h"

#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <QTemporaryDir>
#include <iostream>

int main()
{
    const QTemporaryDir temp;
    const QDir base(temp.path());
    if (!temp.isValid() || !base.mkdir(QStringLiteral("Approved")) || !base.mkdir(QStringLiteral("Approved-sibling"))) return 1;
    const auto approved = base.filePath(QStringLiteral("Approved"));
    const auto sibling = base.filePath(QStringLiteral("Approved-sibling"));
    const auto parsed = McpFileGrants::fromDirectories({approved, approved});
    if (!parsed || parsed->roots().size() != 1) return 1;
    const auto &grants = *parsed;
    const auto root = grants.roots().constFirst();
    const auto allowed = QDir(root).filePath(QStringLiteral("project.kdenlive"));
    const auto denied = QDir(sibling).filePath(QStringLiteral("project.kdenlive"));
    QFile file(allowed);
    if (!file.open(QIODevice::WriteOnly)) return 1;
    file.close();

    bool success = true;
    const auto check = [&success](bool condition, const char *description) {
        if (!condition) {
            std::cerr << "MCP file grant check failed: " << description << '\n';
            success = false;
        }
    };
    check(grants.resolve(allowed) == allowed, "existing file in approved root");
    const auto output = QDir(root).filePath(QStringLiteral("new-output.png"));
    check(grants.resolve(output) == output, "new output with an approved existing parent");
    check(grants.resolve(denied).isEmpty(), "sibling prefix does not confer access");
    check(grants.resolve(root).isEmpty(), "grant root itself is not a file destination");
    check(grants.resolve(root + QStringLiteral("/../Approved-sibling/escape.png")).isEmpty(), "directory traversal");
    check(grants.resolve(root + QStringLiteral("/nonexistent/escape.png")).isEmpty(), "nonexistent output parent");
    check(grants.resolve(QStringLiteral("relative.kdenlive")).isEmpty(), "relative path");
    check(grants.resolve(QStringLiteral(":/project.kdenlive")).isEmpty(), "Qt resource path");
    check(grants.resolve(QStringLiteral("//remote/share/file.kdenlive")).isEmpty(), "remote UNC path");
    check(McpFileGrants{}.resolve(allowed).isEmpty(), "no file access without a grant");
    check(!McpFileGrants::fromDirectories({allowed}), "file cannot grant directory access");
#ifdef Q_OS_WIN
    check(grants.resolve(allowed + QStringLiteral(":alternate-stream")).isEmpty(), "Windows alternate data stream");
    check(grants.resolve(output + QLatin1Char('.')).isEmpty(), "Windows final dot alias");
    check(grants.resolve(QStringLiteral("\\\\?\\") + QDir::toNativeSeparators(allowed)).isEmpty(), "Windows device path");
    check(grants.resolve(QDir(root).filePath(QStringLiteral("CON.png"))).isEmpty(), "Windows reserved device name");
    const auto alternateCase = QDir(base.filePath(QStringLiteral("approved"))).filePath(QStringLiteral("project.kdenlive"));
    check(grants.resolve(alternateCase).isEmpty(), "do not assume Windows root components are case insensitive");
#else
    const auto link = QDir(root).filePath(QStringLiteral("redirect"));
    if (!QFile::link(sibling, link)) return 1;
    check(grants.resolve(link + QStringLiteral("/new-output.png")).isEmpty(), "symlink parent escaping approved root");
    const auto fileAlias = QDir(root).filePath(QStringLiteral("file-alias.kdenlive"));
    if (!QFile::link(allowed, fileAlias)) return 1;
    check(grants.resolve(fileAlias).isEmpty(), "refuse direct symlink even for an otherwise approved file");
#endif
    const auto path = QStringLiteral("path");
    QJsonObject implicitSave;
    check(grants.resolveToolPaths(QStringLiteral("save_document"), implicitSave, allowed) && implicitSave.value(path) == allowed,
          "authorize and rewrite the implicit save destination");
    QJsonObject outsideSave;
    check(!grants.resolveToolPaths(QStringLiteral("save_document"), outsideSave, denied), "deny an implicit save outside approved directories");
    check(!grants.resolveToolPaths(QStringLiteral("set_project_profile"), outsideSave, denied), "guard implicit project conversion");
    check(grants.resolveToolPaths(QStringLiteral("set_project_profile"), outsideSave, {}), "allow profile selection for a new project");
    QJsonObject newRender{{path, output}};
    check(grants.resolveToolPaths(QStringLiteral("start_render"), newRender, {}) && newRender.value(path) == output, "authorize a new render destination");
    QJsonObject import{{path, denied}};
    check(!grants.resolveToolPaths(QStringLiteral("import_media"), import, {}), "deny outside import");
    QJsonObject pointer{{path, QStringLiteral("/state/tracks/0")}};
    check(grants.resolveToolPaths(QStringLiteral("get_result_page"), pointer, {}) && pointer.value(path) == QStringLiteral("/state/tracks/0"),
          "JSON pointer path is not a filesystem path");
    const auto items = QStringLiteral("items");
    const auto type = QStringLiteral("type");
    QJsonObject title{{items, QJsonArray{QJsonObject{{type, QStringLiteral("text")}, {QStringLiteral("text"), denied}},
                                        QJsonObject{{type, QStringLiteral("image")}, {path, allowed}}}}};
    check(grants.resolveToolPaths(QStringLiteral("create_title"), title, {}), "approved title image and non-file title text");
    QJsonObject outsideTitle{{items, QJsonArray{QJsonObject{{type, QStringLiteral("image")}, {path, denied}}}}};
    check(!grants.resolveToolPaths(QStringLiteral("create_title"), outsideTitle, {}), "deny nested title image outside grants");
    return success ? 0 : 1;
}
