#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Test the Windows launcher smoke using a real fixture ZIP and simulated children."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile


PACKAGING = Path(__file__).resolve().parents[1] / "packaging"
BUNDLE = runpy.run_path(str(PACKAGING / "mcp-bundle.py"))
SMOKE = runpy.run_path(str(PACKAGING / "mcp-windows-smoke.py"))


@unittest.skipUnless(SMOKE["tomllib"] is not None, "The launcher smoke uses Python 3.11 TOML support")
class WindowsSmokeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.system = self.root / "Windows"
        (self.system / "System32").mkdir(parents=True)
        self.work_directory = self.root / "work"
        self.work_directory.mkdir()
        environment = {"SYSTEMROOT": str(self.system), "PATH": "developer-sdk",
                       "PYTHONPATH": "developer-python", "QT_PLUGIN_PATH": "developer-qt",
                       "OPENAI_API_KEY": "dummy-secret", "APPDATA": "stock-app-data"}
        patch = mock.patch.dict(os.environ, environment)
        patch.start()
        self.addCleanup(patch.stop)

        pe = b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0d\x86"
        prefix = self.root / "stage"
        for filename in (*BUNDLE["REQUIRED_PREFIX"], *(names[0] for names in BUNDLE["RUNTIME_VARIANTS"])):
            path = prefix / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(pe if filename.endswith(".exe") else filename.encode("ascii"))
        runtime = self.root / "python.zip"
        with zipfile.ZipFile(runtime, "w") as archive:
            for name in (*BUNDLE["REQUIRED_PYTHON"], "python314.zip", "python314._pth"):
                archive.writestr(name, pe if name.endswith(".exe") else name.encode("ascii"))
        self.bundle = self.root / "preview.zip"
        BUNDLE["assemble"](prefix, runtime, hashlib.sha256(runtime.read_bytes()).hexdigest(), self.bundle)
        self.operations = []
        self.start_editor_config = False
        self.missing_editor_outcome = "not_sent"

    def child(self, command, **options):
        bindir = options["cwd"]
        environment = options["env"]
        temporary = bindir.parents[1]
        runtime = bindir.parent / "runtime/python/python.exe"
        launcher = bindir / "kdenlive-mcp-launch.py"
        self.assertEqual(command[:3], [str(runtime), "-I", "-B"])
        self.assertTrue((bindir / "kdenlive.exe").is_file())
        self.assertIn(" ", temporary.name)
        self.assertFalse(temporary.name.isascii())
        self.assertTrue(temporary.is_relative_to(self.work_directory))
        self.assertEqual(environment["PATH"], os.pathsep.join((str(self.system / "System32"), str(self.system))))
        self.assertEqual(Path(environment["APPDATA"]), temporary / "profile/Roaming")
        self.assertEqual(Path(environment["LOCALAPPDATA"]), temporary / "profile/Local")
        self.assertTrue({"OPENAI_API_KEY", "PYTHONPATH", "QT_PLUGIN_PATH"}.isdisjoint(environment))
        self.assertEqual(options["timeout"], SMOKE["CHILD_TIMEOUT_SECONDS"])
        self.assertEqual(options["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))

        if command[3:] == ["--version"]:
            self.operations.append("version")
            return subprocess.CompletedProcess(command, 0, b"Python 3.14.10\n", b"")
        self.assertEqual(command[3], str(launcher))
        operation = command[4]
        self.operations.append(operation if operation != "config" else command[6])
        if operation == "doctor":
            report = {"installationReady": True, "missing": [], "python": str(runtime),
                      "bridge": str(bindir / "kdenlive-mcp.py"), "editorArguments": [str(bindir / "kdenlive.exe")],
                      "runtimeDirectory": str(Path(environment["LOCALAPPDATA"]) / "KdenliveMcp"),
                      "access": "read-only", "fileRoots": []}
            return subprocess.CompletedProcess(command, 0, json.dumps(report).encode("ascii"), b"")
        arguments = ["-I", "-B", str(launcher), "serve", "--access", "read-only", "--timeout", "30.0"]
        if operation == "config":
            if self.start_editor_config and command[6] == "antigravity":
                arguments.append("--start-editor")
            if command[6] == "codex":
                output = "[mcp_servers.kdenlive]\ncommand = " + json.dumps(str(runtime), ensure_ascii=False)
                output += "\nargs = " + json.dumps(arguments, ensure_ascii=False)
            else:
                output = json.dumps({"mcpServers": {"kdenlive": {"command": str(runtime), "args": arguments}}})
            return subprocess.CompletedProcess(command, 0, output.encode("utf-8"), b"")

        self.assertEqual(command[4:], arguments[3:])
        requests = [json.loads(line) for line in options["input"].splitlines()]
        self.assertEqual([request["method"] for request in requests], ["server/discover", "tools/list"])
        self.assertTrue(all(request["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == SMOKE["PROTOCOL"]
                            for request in requests))
        discovery = {"resultType": "complete", "supportedVersions": [SMOKE["PROTOCOL"]], "capabilities": {"tools": {}}}
        error = {"data": {"outcome": self.missing_editor_outcome, "retrySafe": True}}
        replies = [{"jsonrpc": "2.0", "id": "discover", "result": discovery},
                   {"jsonrpc": "2.0", "id": "list", "error": error}]
        output = b"".join(json.dumps(reply).encode("ascii") + b"\n" for reply in replies)
        return subprocess.CompletedProcess(command, 1, output, b"No matching Kdenlive MCP session is open")

    def test_reports_verified_archive_and_console_only_relocated_checks(self):
        with mock.patch.object(subprocess, "run", side_effect=self.child):
            report = SMOKE["smoke"](self.bundle, self.work_directory)
        self.assertEqual(self.operations, ["version", "doctor", "codex", "antigravity", "generic", "serve"])
        self.assertEqual(report["bundle"]["sha256"], hashlib.sha256(self.bundle.read_bytes()).hexdigest())
        self.assertEqual(report["binaries"]["bin/kdenlive.exe"], BUNDLE["verify"](self.bundle)["files"]["bin/kdenlive.exe"])
        self.assertEqual(report["checks"]["publicDiscoveryProtocol"], SMOKE["PROTOCOL"])
        self.assertEqual(report["checks"]["missingEditorOutcome"], "not_sent")
        self.assertIs(report["checks"]["editorLaunched"], False)
        self.assertEqual(list(self.work_directory.iterdir()), [])

    def test_refuses_configuration_that_enables_editor_startup(self):
        self.start_editor_config = True
        with mock.patch.object(subprocess, "run", side_effect=self.child), \
                self.assertRaisesRegex(SMOKE["SmokeError"], "antigravity configuration"):
            SMOKE["smoke"](self.bundle, self.work_directory)
        self.assertNotIn("serve", self.operations)
        self.assertEqual(list(self.work_directory.iterdir()), [])

    def test_refuses_uncertain_missing_editor_outcome(self):
        self.missing_editor_outcome = "uncertain"
        with mock.patch.object(subprocess, "run", side_effect=self.child), \
                self.assertRaisesRegex(SMOKE["SmokeError"], "no native request was sent"):
            SMOKE["smoke"](self.bundle, self.work_directory)
        self.assertEqual(list(self.work_directory.iterdir()), [])

    def test_timeout_cleans_up_and_stops_the_smoke(self):
        expired = subprocess.TimeoutExpired("bundled-python", SMOKE["CHILD_TIMEOUT_SECONDS"])
        with mock.patch.object(subprocess, "run", side_effect=expired) as child, \
                self.assertRaisesRegex(SMOKE["SmokeError"], "exceeded"):
            SMOKE["smoke"](self.bundle, self.work_directory)
        child.assert_called_once()
        self.assertEqual(list(self.work_directory.iterdir()), [])

    def test_rejects_tampering_before_any_child_process(self):
        modified = self.root / "modified.zip"
        with zipfile.ZipFile(self.bundle) as original, zipfile.ZipFile(modified, "w") as edited:
            for item in original.infolist():
                content = b"changed" if item.filename == "bin/kdenlive-mcp.py" else original.read(item)
                edited.writestr(item, content)
        with mock.patch.object(subprocess, "run") as child, self.assertRaisesRegex(ValueError, "kdenlive-mcp.py"):
            SMOKE["smoke"](modified, self.work_directory)
        child.assert_not_called()
        self.assertEqual(list(self.work_directory.iterdir()), [])

    def test_media_requires_a_complete_catalog_and_a_changed_decoded_picture(self):
        install = self.root / "portable media"
        profile = self.root / "media-profile"
        operations = []
        hashes = iter((b"0" * 64, b"1" * 64))

        def media_child(command, **options):
            program, *arguments = command
            operations.append((Path(program).name, arguments))
            self.assertEqual(options["env"]["SDL_VIDEODRIVER"], "dummy")
            self.assertEqual(options["env"]["SDL_AUDIODRIVER"], "dummy")
            self.assertEqual(Path(options["env"]["MLT_DATA"]), install / "share/mlt")
            self.assertNotIn("developer-sdk", options["env"]["PATH"])
            self.assertEqual(options["timeout"], SMOKE["MEDIA_TIMEOUT_SECONDS"])
            if arguments == ["-query", "filters"]:
                output = b"---\nfilters:\n  - frei0r.rgbparade\n  - volume\n...\n"
            elif arguments == ["-query", "filter=frei0r.rgbparade"]:
                output = b"identifier: frei0r.rgbparade\nparameters:\n"
            elif Path(program).name == "ffprobe.exe":
                output = b'{"streams":[{"codec_name":"h264","width":1280,"height":720,"nb_read_frames":"12"}]}'
            elif Path(program).name == "ffmpeg.exe":
                output = b"SHA256=" + next(hashes) + b"\n"
            else:
                output = b""
            return subprocess.CompletedProcess(command, 0, output, b"")

        with mock.patch.object(subprocess, "run", side_effect=media_child):
            result = SMOKE["check_media"](install, profile)
        self.assertEqual(result["filterCount"], 2)
        self.assertEqual(result["decodedFramesPerClip"], 12)
        renders = [args for program, args in operations if program == "melt.exe" and args[:1] == ["-profile"]]
        self.assertEqual(len(renders), 2)
        self.assertNotIn("-filter", renders[0])
        self.assertIn("frei0r.rgbparade", renders[1])

        interrupted = subprocess.CompletedProcess([], 0, b"---\nfilters:\n  - frei0r.rgbparade\n", b"")
        with mock.patch.object(subprocess, "run", return_value=interrupted) as child, \
                self.assertRaisesRegex(SMOKE["SmokeError"], "complete filter catalog"):
            SMOKE["check_media"](install, profile)
        child.assert_called_once()


if __name__ == "__main__":
    unittest.main()
