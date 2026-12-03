/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#pragma once

#include <QObject>
#include <QVariant>

namespace McpLocalControls {
inline constexpr auto Property = "kdenliveMcpLocalControl";

inline bool contains(const QObject *object)
{
    for (; object; object = object->parent()) {
        if (object->property(Property).toBool()) return true;
    }
    return false;
}
}
