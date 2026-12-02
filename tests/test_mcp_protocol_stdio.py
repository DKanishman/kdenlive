# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulate modern and legacy clients against the same native relay."""

import base64
import hashlib
import io
import json
import random
import struct
import unittest
import zlib

from test_kdenlive_mcp_proxy import MemoryTransport, proxy, request, response, wire


def modern(method, request_id, params=None, *, version="2026-07-28"):
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": {**(params or {}), "_meta": {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "fixture-client", "version": "1.0"},
        }},
    }


def native_init(protocol_version="2025-11-25", request_id="kdenlive-bridge-1"):
    return response(request_id, {"protocolVersion": protocol_version, "capabilities": {"tools": {}}})


def native_result(number, result):
    return response(f"kdenlive-bridge-{number}", result)


def preview_png(width, height):
    """Encode valid, deliberately poorly compressible RGBA preview pixels."""
    generator = random.Random(4136)
    pixels = b"".join(b"\0" + generator.randbytes(width * 4) for _ in range(height))

    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


class StdioProtocolTests(unittest.TestCase):
    def run_stdio(self, incoming, replies=(), *, raw_reply=b"", chunk=97):
        transport = MemoryTransport(b"".join(map(wire, replies)) + raw_reply, chunk)
        output, diagnostics = io.BytesIO(), io.StringIO()
        connections = []

        def connect(_remaining):
            connections.append(transport)
            return transport

        code = proxy.run_proxy(io.BytesIO(b"".join(map(wire, incoming))), output,
                               diagnostics, connect, 1.0)
        messages = [json.loads(line) for line in output.getvalue().split(b"\n") if line]
        return code, messages, diagnostics.getvalue(), connections, transport.writes

    def test_discovery_and_version_errors_need_no_native_editor(self):
        probe = modern("server/discover", "probe")
        unsupported = modern("server/discover", 2, version="2027-01-01")
        code, replies, diagnostics, connections, writes = self.run_stdio([probe, unsupported])
        self.assertEqual((code, diagnostics, connections, writes), (0, "", [], []))
        result = replies[0]["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual(result["supportedVersions"], ["2026-07-28"])
        self.assertEqual(result["capabilities"], {"tools": {}})
        self.assertEqual(result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "kdenlive-mcp-bridge")
        self.assertEqual((result["ttlMs"], result["cacheScope"]), (0, "private"))
        self.assertEqual(replies[1]["error"]["code"], -32022)
        self.assertEqual(replies[1]["error"]["data"], {
            "requested": "2027-01-01", "supported": ["2026-07-28"]})

    def test_metadata_is_required_per_request_and_notifications_stay_silent(self):
        missing_capabilities = modern("tools/list", 3)
        del missing_capabilities["params"]["_meta"]["io.modelcontextprotocol/clientCapabilities"]
        malformed_client = modern("tools/list", 4)
        malformed_client["params"]["_meta"]["io.modelcontextprotocol/clientInfo"] = {"name": "only"}
        modern_notification = modern("tools/call", 9, {"name": "edit"})
        del modern_notification["id"]
        inputs = [modern("server/discover", 1), request(2, "tools/list"), missing_capabilities,
                  malformed_client, modern("ping", None), modern("ping", 1.5),
                  modern("ping", 10**1200), modern_notification]
        code, replies, diagnostics, connections, writes = self.run_stdio(inputs)
        self.assertEqual((code, diagnostics, connections, writes), (0, "", [], []))
        self.assertEqual([reply["error"]["code"] for reply in replies[1:]],
                         [-32602, -32602, -32602, -32600, -32600, -32600])

    def test_modern_call_can_start_without_discovery_and_preserves_editor_result(self):
        client_id = 9007199254740993
        arguments = {"expectedState": "revision-שלום", "clipId": 13}
        call = modern("tools/call", client_id, {"name": "move_clip", "arguments": arguments})
        del call["params"]["_meta"]["io.modelcontextprotocol/clientInfo"]
        native = {"content": [{"type": "text", "text": "moved"}],
                  "structuredContent": {"ok": True, "clipId": 13}, "isError": False}
        inputs = [call, request(7, "tools/call"), modern("ping", "live")]
        code, replies, diagnostics, connections, writes = self.run_stdio(
            inputs, [native_init(), native_result(2, native), native_result(3, {})])
        self.assertEqual((code, diagnostics, len(connections)), (0, "", 1))
        private = list(map(json.loads, writes))
        self.assertEqual([msg["method"] for msg in private],
                         ["initialize", "notifications/initialized", "tools/call", "ping"])
        self.assertEqual(private[0]["params"]["protocolVersion"], "2025-11-25")
        self.assertNotEqual(private[2]["id"], client_id)
        self.assertEqual(private[2]["params"], {"name": "move_clip", "arguments": arguments})
        self.assertEqual(replies[0]["id"], client_id)
        self.assertEqual(replies[1]["error"]["code"], -32602)
        self.assertEqual(replies[2]["result"]["resultType"], "complete")
        result = replies[0]["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual({key: result[key] for key in native}, native)

    def test_catalog_pages_are_sorted_refetched_and_bound_to_same_catalog(self):
        tools = [{"name": f"tool_{i:03}", "inputSchema": {"type": "object"}}
                 for i in range(70)]
        digest = hashlib.sha256(json.dumps(tools, sort_keys=True,
                                          separators=(",", ":")).encode("utf-8")).hexdigest()
        first_cursor, last_cursor = f"{digest}:32", f"{digest}:64"
        inputs = [modern("tools/list", 1), modern("tools/list", 2, {"cursor": first_cursor}),
                  modern("tools/list", 3, {"cursor": last_cursor}),
                  modern("tools/list", 4, {"cursor": first_cursor}),
                  modern("tools/list", 5, {"cursor": f"{digest}:0"})]
        native = [native_init()] + [native_result(i, {"tools": listing}) for i, listing in
                                    enumerate([tools[::-1], tools, tools[::-1], tools[:-1], tools], 2)]
        code, replies, diagnostics, connections, writes = self.run_stdio(inputs, native)
        self.assertEqual((code, diagnostics, len(connections), len(writes)), (0, "", 1, 7))
        results = [reply["result"] for reply in replies[:3]]
        self.assertEqual([len(result["tools"]) for result in results], [32, 32, 6])
        self.assertEqual([tool for result in results for tool in result["tools"]], tools)
        self.assertEqual([result.get("nextCursor") for result in results], [first_cursor, last_cursor, None])
        self.assertEqual([(result["ttlMs"], result["cacheScope"]) for result in results], [(0, "private")] * 3)
        self.assertEqual([reply["error"]["code"] for reply in replies[3:]], [-32602, -32602])
        self.assertTrue(all(json.loads(frame)["params"] == {} for frame in writes[2:]))

    def test_legacy_initialize_after_probe_remains_byte_exact(self):
        initialize = {**request("legacy-init", "initialize"), "params": {"protocolVersion": "2025-06-18"}}
        initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        legacy_list = request("legacy-list", "tools/list")
        probe = modern("server/discover", "probe", version="2027-01-01")
        legacy_reply = response("legacy-list", {"tools": [{"name": "legacy"}]})
        inputs = [probe, initialize, initialized, legacy_list, modern("ping", "modern")]
        code, replies, diagnostics, connections, writes = self.run_stdio(
            inputs, [native_init("2025-06-18", "legacy-init"), legacy_reply, native_result(1, {})])
        self.assertEqual((code, diagnostics, len(connections)), (0, "", 1))
        self.assertEqual(writes[:3], [wire(initialize), wire(initialized), wire(legacy_list)])
        self.assertEqual(replies[2], legacy_reply)
        self.assertEqual(replies[3]["result"]["resultType"], "complete")

    def test_private_handshake_failure_never_sends_public_edit(self):
        first = modern("tools/call", "edit", {"name": "move_clip"})
        for native in ([], [native_init("1900-01-01")]):
            with self.subTest(native=native):
                code, replies, diagnostics, connections, writes = self.run_stdio([first, first], native)
                self.assertEqual((code, len(connections), len(writes), len(replies)), (1, 1, 1, 1))
                self.assertIn("stopped", diagnostics)
                self.assertEqual(json.loads(writes[0])["method"], "initialize")
                self.assertEqual(replies[0]["id"], "edit")
                self.assertEqual(replies[0]["error"]["data"], {
                    "outcome": "not_sent", "retrySafe": True, "proxyTerminating": True})

    def test_lost_edit_response_is_uncertain_and_not_replayed(self):
        call = modern("tools/call", "edit", {"name": "move_clip"})
        code, replies, diagnostics, connections, writes = self.run_stdio(
            [call, modern("ping", "later")], [native_init()])
        self.assertEqual((code, len(connections), len(writes), len(replies)), (1, 1, 3, 1))
        self.assertIn("stopped", diagnostics)
        self.assertEqual(json.loads(writes[2])["method"], "tools/call")
        self.assertEqual(replies[0]["error"]["data"], {
            "outcome": "uncertain", "retrySafe": False, "proxyTerminating": True})

    def test_unsupported_features_or_params_never_send_native_commands(self):
        inputs = [modern("resources/list", 1), modern("tools/call", 2, {"name": "clip", "requestState": "opaque"}),
                  modern("tools/list", 3, {"cursor": 50}), modern("tools/call", 4, {"name": "clip", "arguments": []}),
                  modern("tools/list", 5, {"cursor": "user-entered"})]
        code, replies, diagnostics, connections, writes = self.run_stdio(inputs)
        self.assertEqual((code, diagnostics, connections, writes), (0, "", [], []))
        self.assertEqual([reply["error"]["code"] for reply in replies], [-32601, -32602, -32602, -32602, -32602])

    def test_tool_error_result_keeps_is_error_and_structured_data(self):
        native_error = {"content": [{"type": "text", "text": "State moved"}], "isError": True,
                        "structuredContent": {"ok": False, "error": {"code": "STALE_STATE"}}}
        code, replies, _, _, _ = self.run_stdio(
            [modern("tools/call", "edit", {"name": "move_clip"})], [native_init(), native_result(2, native_error)])
        self.assertEqual(code, 0)
        result = replies[0]["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual({key: result[key] for key in native_error}, native_error)

    def test_inline_source_preview_preserves_image_text_and_provenance_in_both_eras(self):
        width, height = 512, 256
        png = preview_png(width, height)
        image = {"type": "image", "mimeType": "image/png", "data": base64.b64encode(png).decode("ascii")}
        provenance = {"ok": True, "binId": "104", "frame": 16, "expectedState": "native-שלום", "width": width, "height": height,
                      "nativeVerified": True, "detached": True, "sourceHash": "7" * 64,
                      "sourceHashKind": "native_state_and_file_metadata_sha256"}
        native = {"content": [{"type": "text", "text": json.dumps(provenance, ensure_ascii=False)}, image],
                  "structuredContent": provenance, "isError": False, "_meta": {"org.kde.kdenlive/preview": "fixture"}}
        params = {"name": "get_source_preview", "arguments": {"binId": "104", "frame": 16, "width": width,
                                                               "height": height, "expectedState": "native-שלום"}}
        initialize = {**request("legacy-init", "initialize"), "params": {"protocolVersion": "2025-11-25"}}
        cases = (
            ("legacy", [initialize, {**request("preview", "tools/call"), "params": params}],
             [native_init(request_id="legacy-init"), response("preview", native)], proxy.MAX_FRAME_BYTES),
            ("modern", [modern("tools/call", "preview", params)],
             [native_init(), native_result(2, native)], proxy.MAX_MODERN_RESPONSE_BYTES),
        )
        self.assertGreater(len(image["data"]), 512 * 1024)
        for era, inputs, native_replies, bound in cases:
            with self.subTest(era=era):
                code, replies, diagnostics, connections, writes = self.run_stdio(inputs, native_replies, chunk=65536)
                self.assertEqual((code, diagnostics, len(connections)), (0, "", 1))
                self.assertEqual(json.loads(writes[-1])["params"], params)
                self.assertEqual(replies[-1]["id"], "preview")
                result = replies[-1]["result"]
                self.assertEqual(result["structuredContent"], provenance)
                self.assertEqual(json.loads(result["content"][0]["text"]), provenance)
                self.assertEqual(result["content"][1], image)
                self.assertEqual(base64.b64decode(result["content"][1]["data"], validate=True), png)
                self.assertFalse(result["isError"])
                self.assertEqual(result["_meta"]["org.kde.kdenlive/preview"], "fixture")
                if era == "legacy":
                    self.assertEqual(replies[-1], native_replies[-1])
                else:
                    self.assertEqual(result["resultType"], "complete")
                    self.assertEqual(result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "kdenlive-mcp-bridge")
                self.assertLessEqual(len(wire(replies[-1])) - 1, bound)

    def test_oversize_native_preview_is_rejected_without_relay_or_replay(self):
        image = {"type": "image", "mimeType": "image/png", "data": "A" * proxy.MAX_FRAME_BYTES}
        native = native_result(2, {"content": [image], "structuredContent": {"ok": True}, "isError": False})
        call = modern("tools/call", "preview", {"name": "get_source_preview", "arguments": {"binId": "104", "frame": 16}})
        code, replies, diagnostics, connections, writes = self.run_stdio([call, call], [native_init(), native], chunk=65536)
        self.assertEqual((code, len(replies), len(connections), len(writes)), (1, 1, 1, 3))
        self.assertEqual(replies[0]["id"], "preview")
        self.assertIn("frame limit", replies[0]["error"]["message"])
        self.assertFalse(replies[0]["error"]["data"]["retrySafe"])
        self.assertIn("stopped", diagnostics)

    def test_response_envelope_keeps_a_full_native_frame_bounded(self):
        native = native_result(2, {"content": [{"type": "text", "text": ""}]})
        limit = proxy.MAX_FRAME_BYTES - len(wire(native)) + 1
        native["result"]["content"][0]["text"] = "X" * limit
        code, replies, _, _, _ = self.run_stdio([modern("tools/call", "x" * 128, {"name": "proof"})],
                                                [native_init(), native], chunk=65536)
        self.assertEqual(code, 0)
        self.assertEqual(len(replies[0]["result"]["content"][0]["text"]), limit)
        self.assertLessEqual(len(wire(replies[0])) - 1, proxy.MAX_MODERN_RESPONSE_BYTES)


if __name__ == "__main__":
    unittest.main()
