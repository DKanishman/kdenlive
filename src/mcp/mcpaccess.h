/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#pragma once

#include <array>
#include <cstddef>
#include <optional>
#include <string_view>

namespace McpAccess {

enum class Mode { ReadOnly, Edit, Interactive };
enum class Decision { Allowed, ReadOnly, InteractiveDisabled };

constexpr std::array Modes{Mode::ReadOnly, Mode::Edit, Mode::Interactive};

constexpr std::string_view modeName(Mode mode)
{
    switch (mode) {
    case Mode::ReadOnly:
        return "read-only";
    case Mode::Edit:
        return "edit";
    case Mode::Interactive:
        return "interactive";
    }
    return {};
}

constexpr std::optional<Mode> parseMode(std::string_view value)
{
    for (const auto mode : Modes)
        if (value == modeName(mode)) return mode;
    return std::nullopt;
}

constexpr char lowerAscii(char value)
{
    return value >= 'A' && value <= 'Z' ? char(value + ('a' - 'A')) : value;
}

constexpr bool equalsIgnoreAsciiCase(std::string_view left, std::string_view right)
{
    if (left.size() != right.size()) return false;
    for (std::size_t i = 0; i < left.size(); ++i)
        if (lowerAscii(left[i]) != lowerAscii(right[i])) return false;
    return true;
}

// Keep this format aligned with the co-installed launcher. Compare in ASCII
// without case sensitivity because Windows pipe names are case insensitive.
constexpr std::optional<Mode> managedEndpointMode(std::string_view endpoint)
{
    constexpr std::string_view prefix = "kdenlive-mcp-";
    constexpr std::size_t hashLength = 16;
    if (endpoint.size() <= prefix.size() + hashLength + 1 || !equalsIgnoreAsciiCase(endpoint.substr(0, prefix.size()), prefix)) return std::nullopt;
    endpoint.remove_prefix(prefix.size());
    for (const auto value : endpoint.substr(0, hashLength)) {
        const char lower = lowerAscii(value);
        if (!(lower >= '0' && lower <= '9') && !(lower >= 'a' && lower <= 'f')) return std::nullopt;
    }
    if (endpoint[hashLength] != '-') return std::nullopt;
    endpoint.remove_prefix(hashLength + 1);
    for (const auto mode : Modes)
        if (equalsIgnoreAsciiCase(endpoint, modeName(mode))) return mode;
    return std::nullopt;
}

template<std::size_t Size> constexpr bool contains(const std::array<std::string_view, Size> &allowlist, std::string_view tool)
{
    for (const auto entry : allowlist)
        if (entry == tool) return true;
    return false;
}

// These names are reviewed inspection and protocol housekeeping operations.
// Catalog annotations describe behavior to clients and do not grant access.
// Tools that write previews, consume arbitrary caller paths, or expose the UI
// model are excluded here even when they do not write to the active project.
inline constexpr std::array<std::string_view, 27> InspectionTools{
    "asset_catalog", "get_bin", "get_capabilities", "get_compositions", "get_custom_profiles", "get_effect_stack", "get_info", "get_marker_settings",
    "get_markers", "get_monitors", "get_profile_template", "get_project_metadata", "get_project_notes", "get_result_page",
    "get_source_preview", "get_speech_transcript", "get_state", "get_state_page", "get_subtitles", "get_title", "inspect_unused_sources",
    "list_media_streams", "list_profiles", "list_render_presets", "list_sequences", "list_transcode_profiles", "release_result_receipt",
};

inline constexpr std::array<std::string_view, 7> InteractiveInspectionTools{
    "get_quick_model", "get_quick_ui", "get_ui", "get_ui_model", "list_actions", "quick_job_status", "ui_job_status",
};

constexpr Decision decide(Mode mode, std::string_view tool, bool interactiveTool)
{
    if (mode == Mode::ReadOnly && !contains(InspectionTools, tool)) return Decision::ReadOnly;
    if (mode == Mode::Edit && interactiveTool && !contains(InteractiveInspectionTools, tool)) return Decision::InteractiveDisabled;
    return Decision::Allowed;
}

} // namespace McpAccess
