/*
    SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#pragma once

#include <QBuffer>
#include <QImage>
#include <QJsonObject>

namespace McpPreviewImage {
constexpr int MaxDimension = 512;
constexpr int MaxPixels = 128 * 1024;
constexpr int MaxPngBytes = 600 * 1024;

inline bool validSize(int width, int height)
{
    return width >= 8 && height >= 8 && width <= MaxDimension && height <= MaxDimension && width * height <= MaxPixels;
}

inline QJsonObject encode(const QImage &image)
{
    if (!validSize(image.width(), image.height())) return {};
    QByteArray png;
    QBuffer bytes(&png);
    if (!bytes.open(QIODevice::WriteOnly) || !image.save(&bytes, "PNG") || png.isEmpty() || png.size() > MaxPngBytes) return {};
    return {{QStringLiteral("type"), QStringLiteral("image")},
            {QStringLiteral("mimeType"), QStringLiteral("image/png")},
            {QStringLiteral("data"), QString::fromLatin1(png.toBase64())}};
}
} // namespace McpPreviewImage
