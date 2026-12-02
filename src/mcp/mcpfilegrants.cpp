/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#include "mcpfilegrants.h"

#include <QDir>
#include <QFileInfo>
#include <QJsonArray>
#ifdef Q_OS_WIN
#include <QRegularExpression>
#include <qt_windows.h>
#endif

namespace {
QString localAbsolutePath(const QString &value)
{
    if (value.isEmpty() || value.size() > 32760 || value.contains(QChar::Null)) return {};
    QString path = value;
#ifdef Q_OS_WIN
    // Check the native spelling before Qt normalizes separators or strips a
    // Win32 device-path prefix.
    if (path.size() < 3 || !((path[0] >= QLatin1Char('A') && path[0] <= QLatin1Char('Z')) ||
                             (path[0] >= QLatin1Char('a') && path[0] <= QLatin1Char('z'))) ||
        path[1] != QLatin1Char(':') || (path[2] != QLatin1Char('/') && path[2] != QLatin1Char('\\'))) {
        return {};
    }
    path = QDir::fromNativeSeparators(path);
    path[0] = path[0].toUpper();
    const QString drive = QDir::toNativeSeparators(path.left(3));
    const UINT type = GetDriveTypeW(reinterpret_cast<const wchar_t *>(drive.utf16()));
    if (type == DRIVE_UNKNOWN || type == DRIVE_NO_ROOT_DIR || type == DRIVE_REMOTE) return {};
    static const QString reserved = QStringLiteral("<>:\"|?*");
    static const QRegularExpression deviceNames(QStringLiteral("^(?:CON|PRN|AUX|NUL|CONIN\\$|CONOUT\\$|COM[1-9\u00b9\u00b2\u00b3]|"
                                                                 "LPT[1-9\u00b9\u00b2\u00b3]) *(?:\\.|$)"),
                                                QRegularExpression::CaseInsensitiveOption);
    for (const QString &component : path.mid(3).split(QLatin1Char('/'), Qt::SkipEmptyParts)) {
        if (component.endsWith(QLatin1Char('.')) || component.endsWith(QLatin1Char(' ')) || deviceNames.match(component).hasMatch()) return {};
        for (const QChar c : component)
            if (c.unicode() < 32 || reserved.contains(c)) return {};
    }
#else
    if (!path.startsWith(QLatin1Char('/')) || path.startsWith(QLatin1String("//"))) return {};
#endif
    if (path.split(QLatin1Char('/'), Qt::SkipEmptyParts).contains(QStringLiteral(".."))) return {};
    return QDir::cleanPath(path);
}

bool descendantOf(const QString &path, const QString &root)
{
    if (path == root) return false;
    // Preserve component case even on Windows. NTFS can have case-sensitive
    // directories. localAbsolutePath normalizes only the drive letter.
    return path.startsWith(root.endsWith(QLatin1Char('/')) ? root : root + QLatin1Char('/'));
}
} // namespace

std::optional<McpFileGrants> McpFileGrants::fromDirectories(const QStringList &paths, QString *error)
{
    if (error) error->clear();
    if (paths.size() > 32) {
        if (error) *error = QStringLiteral("Use at most 32 MCP file directories.");
        return std::nullopt;
    }
    McpFileGrants grants;
    for (const QString &path : paths) {
        const QString local = localAbsolutePath(path);
        const QFileInfo directory(local);
        const QString canonical = local.isEmpty() || !directory.isDir() ? QString() : localAbsolutePath(directory.canonicalFilePath());
        if (canonical.isEmpty()) {
            if (error) *error = QStringLiteral("MCP file roots must be existing absolute local directories: %1").arg(path);
            return std::nullopt;
        }
        if (!grants.m_roots.contains(canonical)) grants.m_roots.append(canonical);
    }
    grants.m_roots.sort();
    return grants;
}

const QStringList &McpFileGrants::roots() const
{
    return m_roots;
}

QString McpFileGrants::resolve(const QString &path) const
{
    if (m_roots.isEmpty()) return {};
    const QString lexical = localAbsolutePath(path);
    QStringList candidates;
    for (const QString &root : m_roots)
        if (descendantOf(lexical, root)) candidates.append(root);
    if (candidates.isEmpty()) return {};

    const QFileInfo file(lexical);
    if (file.isSymLink() || file.isJunction()) return {};
    QString canonical;
    if (file.exists()) {
        canonical = localAbsolutePath(file.canonicalFilePath());
    } else {
        const QFileInfo parent(file.absolutePath());
        if (!parent.isDir()) return {};
        const QString canonicalParent = localAbsolutePath(parent.canonicalFilePath());
        if (!canonicalParent.isEmpty()) canonical = QDir(canonicalParent).filePath(file.fileName());
    }
    for (const QString &root : candidates)
        if (descendantOf(canonical, root)) return canonical;
    return {};
}

bool McpFileGrants::resolveToolPaths(const QString &tool, QJsonObject &arguments, const QString &currentProjectPath) const
{
    static const QStringList directPathTools{QStringLiteral("extract_preview"), QStringLiteral("import_media"), QStringLiteral("inspect_marker_file"),
                                             QStringLiteral("marker_file"), QStringLiteral("open_project"), QStringLiteral("preview_source_frame"),
                                             QStringLiteral("relink_media"), QStringLiteral("save_document"), QStringLiteral("save_project"),
                                             QStringLiteral("start_render"), QStringLiteral("start_transcode"), QStringLiteral("subtitle_file")};
    const auto path = QStringLiteral("path");
    if (directPathTools.contains(tool)) {
        const QString requested = tool == QLatin1String("save_document") && !arguments.contains(path) ? currentProjectPath : arguments.value(path).toString();
        const QString allowed = resolve(requested);
        if (allowed.isEmpty()) return false;
        arguments.insert(path, allowed);
    }
    if (tool == QLatin1String("set_project_profile") && !currentProjectPath.isEmpty() && resolve(currentProjectPath).isEmpty()) return false;
    if (tool == QLatin1String("create_title")) {
        const auto items = QStringLiteral("items");
        auto elements = arguments.value(items).toArray();
        for (qsizetype index = 0; index < elements.size(); ++index) {
            auto item = elements.at(index).toObject();
            if (item.value(QStringLiteral("type")) != QLatin1String("image")) continue;
            const QString allowed = resolve(item.value(path).toString());
            if (allowed.isEmpty()) return false;
            item.insert(path, allowed);
            elements[index] = item;
        }
        arguments.insert(items, elements);
    }
    return true;
}
