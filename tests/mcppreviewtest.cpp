/*
    SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#include "../src/mcp/mcppreviewimage.h"
#include <QCoreApplication>
#include <QJsonDocument>
#include <random>

int main(int argc, char *argv[])
{
    QCoreApplication app(argc, argv);
    if (McpPreviewImage::validSize(512, 512) || McpPreviewImage::validSize(7, 8) || McpPreviewImage::validSize(513, 8) ||
        !McpPreviewImage::validSize(512, 256) || !McpPreviewImage::encode(QImage()).isEmpty()) {
        qCritical("Inline preview size guards rejected a valid size or accepted an invalid size.");
        return 1;
    }

    QImage expected(512, 256, QImage::Format_ARGB32);
    std::mt19937 pixels(4136);
    for (int y = 0; y < expected.height(); ++y) {
        for (int x = 0; x < expected.width(); ++x) {
            expected.setPixel(x, y, QRgb(pixels()));
        }
    }
    const auto content = McpPreviewImage::encode(expected);
    if (content.value(QStringLiteral("type")) != QStringLiteral("image") || content.value(QStringLiteral("mimeType")) != QStringLiteral("image/png") ||
        QJsonDocument(content).toJson(QJsonDocument::Compact).size() >= 900 * 1024) {
        qCritical("Inline preview content is missing, malformed or too large for the MCP envelope.");
        return 1;
    }
    const auto png = QByteArray::fromBase64(content.value(QStringLiteral("data")).toString().toLatin1());
    const auto actual = QImage::fromData(png, "PNG");
    if (actual.convertToFormat(expected.format()) != expected) {
        qCritical("PNG round trip changed the source image.");
        return 1;
    }
    return 0;
}
