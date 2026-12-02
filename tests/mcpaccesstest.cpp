/*
    SPDX-FileCopyrightText: 2026 Kdenlive contributors
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/
#include "../src/mcp/mcpaccess.h"

#include <iostream>

using McpAccess::Decision;
using McpAccess::Mode;

static_assert(McpAccess::parseMode("read-only") == Mode::ReadOnly);
static_assert(McpAccess::parseMode("edit") == Mode::Edit);
static_assert(McpAccess::parseMode("interactive") == Mode::Interactive);
static_assert(!McpAccess::parseMode(""));
static_assert(!McpAccess::parseMode("write"));
static_assert(!McpAccess::parseMode("read-only "));

static_assert(McpAccess::managedEndpointMode("kdenlive-mcp-0123456789abcdef-read-only") == Mode::ReadOnly);
static_assert(McpAccess::managedEndpointMode("kdenlive-mcp-0123456789abcdef-edit") == Mode::Edit);
static_assert(McpAccess::managedEndpointMode("kdenlive-mcp-0123456789abcdef-interactive") == Mode::Interactive);
static_assert(McpAccess::managedEndpointMode("KDENLIVE-MCP-0123456789AbCdEf-READ-ONLY") == Mode::ReadOnly);
static_assert(!McpAccess::managedEndpointMode("kdenlive-mcp-0123456789abcdeg-read-only"));
static_assert(!McpAccess::managedEndpointMode("kdenlive-mcp-0123456789abcde-read-only"));
static_assert(!McpAccess::managedEndpointMode("kdenlive-mcp-0123456789abcdef0-read-only"));
static_assert(!McpAccess::managedEndpointMode("kdenlive-mcp-0123456789abcdef-read-only-extra"));
static_assert(!McpAccess::managedEndpointMode("kdenlive-mcp-local"));

int main()
{
    struct Case
    {
        std::string_view tool;
        bool interactiveTool;
        Decision readOnly;
        Decision edit;
    };
    constexpr Case cases[]{
        {"get_info", false, Decision::Allowed, Decision::Allowed},
        {"get_capabilities", false, Decision::Allowed, Decision::Allowed},
        {"get_project_metadata", false, Decision::Allowed, Decision::Allowed},
        {"get_source_preview", false, Decision::Allowed, Decision::Allowed},
        {"get_state", false, Decision::Allowed, Decision::Allowed},
        {"get_state_page", false, Decision::Allowed, Decision::Allowed},
        {"release_result_receipt", false, Decision::Allowed, Decision::Allowed},
        {"get_ui_model", true, Decision::ReadOnly, Decision::Allowed},
        {"get_quick_ui", true, Decision::ReadOnly, Decision::Allowed},
        {"list_actions", true, Decision::ReadOnly, Decision::Allowed},
        {"inspect_marker_file", false, Decision::ReadOnly, Decision::Allowed},
        {"extract_preview", false, Decision::ReadOnly, Decision::Allowed},
        {"preview_source_frame", false, Decision::ReadOnly, Decision::Allowed},
        {"import_media", false, Decision::ReadOnly, Decision::Allowed},
        {"edit_project_metadata", false, Decision::ReadOnly, Decision::Allowed},
        {"start_render", false, Decision::ReadOnly, Decision::Allowed},
        {"save_document", false, Decision::ReadOnly, Decision::Allowed},
        {"trigger_action", true, Decision::ReadOnly, Decision::InteractiveDisabled},
        {"set_ui_value", true, Decision::ReadOnly, Decision::InteractiveDisabled},
        {"activate_ui_control", true, Decision::ReadOnly, Decision::InteractiveDisabled},
        {"select_ui_rows", true, Decision::ReadOnly, Decision::InteractiveDisabled},
        {"set_quick_value", true, Decision::ReadOnly, Decision::InteractiveDisabled},
        {"activate_quick_control", true, Decision::ReadOnly, Decision::InteractiveDisabled},
        {"new_editor_action", true, Decision::ReadOnly, Decision::InteractiveDisabled},
    };
    for (const auto &test : cases) {
        if (McpAccess::decide(Mode::ReadOnly, test.tool, test.interactiveTool) != test.readOnly ||
            McpAccess::decide(Mode::Edit, test.tool, test.interactiveTool) != test.edit ||
            McpAccess::decide(Mode::Interactive, test.tool, test.interactiveTool) != Decision::Allowed) {
            std::cerr << "Unexpected tool access for " << test.tool << '\n';
            return 1;
        }
    }
    return 0;
}
