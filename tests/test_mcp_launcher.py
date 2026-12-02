# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Launcher, configuration and local IPC identity tests without a graphical editor."""

import argparse
import ctypes
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

try:
    import tomllib
except ImportError:
    tomllib = None


PATH = Path(__file__).resolve().parents[1] / "src/mcp/kdenlive-mcp-launch.py"
SPEC = importlib.util.spec_from_file_location("kdenlive_mcp_launcher", PATH)
launcher = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = launcher
SPEC.loader.exec_module(launcher)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="kdenlive-mcp-launch-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        bindir = self.root / "installed editor 界 🚆" / "bin"
        bindir.mkdir(parents=True)
        self.installation = launcher.Installation(bindir / PATH.name, bindir / "kdenlive-mcp.py",
                                                  bindir / "kdenlive.exe", Path(sys.executable))
        for component in (self.installation.launcher, self.installation.bridge, self.installation.editor):
            component.touch()
        directory = self.root / "session"
        self.identity = mock.Mock()
        self.session = launcher.Session(self.installation, directory, "kdenlive-mcp-0123456789abcdef-read-only",
                                        "read-only", b"test-user", self.identity)

    def config(self, client, start=False):
        return launcher.configuration(self.installation, argparse.Namespace(
            client=client, access="read-only", timeout=30.0, start_editor=start))

    def fake_native(self, *, access="read-only", roots=(), legacy=False):
        result = {"application": "Kdenlive", "endpointProtocol": 1,
                  "socketName": self.session.name, "accessMode": access,
                  "fileGrantRequired": access == "edit", "fileRoots": list(map(str, roots))}
        response = {"jsonrpc": "2.0", "id": launcher.IDENTITY_REQUEST_ID}
        if legacy:
            response["error"] = {"code": -32601, "message": "Method not found"}
        else:
            response["result"] = result
        native = mock.Mock()
        native.read.return_value = json.dumps(response).encode("ascii") + b"\n"
        bridge = launcher.load_bridge(PATH.with_name("kdenlive-mcp.py"))
        return SimpleNamespace(connect_local=mock.Mock(return_value=native),
                               NativeFrames=bridge.NativeFrames, load_json=bridge.load_json,
                               ProtocolFailure=bridge.ProtocolFailure), native

    def test_json_configs_preserve_unicode_and_default_to_attach(self):
        for client in ("antigravity", "generic"):
            with self.subTest(client=client):
                config = json.loads(self.config(client))["mcpServers"]["kdenlive"]
                self.assertEqual(config["command"], str(self.installation.python))
                self.assertEqual(config["args"], ["-I", "-B", str(self.installation.launcher), "serve",
                                                   "--access", "read-only", "--timeout", "30.0"])

    @unittest.skipUnless(tomllib is not None, "TOML reader is available on Python 3.11 and later")
    def test_codex_config_round_trips_paths_and_explicit_start(self):
        config = tomllib.loads(self.config("codex", start=True))["mcp_servers"]["kdenlive"]
        self.assertEqual(config["command"], str(self.installation.python))
        self.assertEqual(config["args"][2], str(self.installation.launcher))
        self.assertEqual(config["args"][-1], "--start-editor")
        self.assertGreater(config["startup_timeout_sec"], 30)

    def test_installation_uses_co_located_private_runtime(self):
        bindir = self.installation.launcher.parent
        runtime = bindir.parent / "runtime/python"
        runtime.mkdir(parents=True)
        python = runtime / "python.exe"
        python.touch()
        with mock.patch.object(launcher, "__file__", str(self.installation.launcher)), \
                mock.patch.object(launcher.sys, "platform", "win32"):
            actual = launcher.Installation.locate()
        self.assertEqual(actual, launcher.Installation(self.installation.launcher, self.installation.bridge,
                                                       self.installation.editor, python))

    def test_file_grants_are_edit_only_and_local_directories(self):
        with self.assertRaisesRegex(launcher.LaunchError, "requires --access edit"):
            launcher.canonical_file_roots("read-only", [self.root])
        with self.assertRaisesRegex(launcher.LaunchError, "existing local directories"):
            launcher.canonical_file_roots("edit", [self.installation.editor])
        self.assertEqual(launcher.canonical_file_roots("edit", [self.root, self.root]), (self.root.resolve(),))

    def test_edit_file_grants_are_stable_in_config_socket_selection_and_editor_arguments(self):
        music, video = self.root / "Music", self.root / "Video"
        music.mkdir()
        video.mkdir()
        with mock.patch.dict(os.environ, LOCALAPPDATA=str(self.root), XDG_RUNTIME_DIR=str(self.root)):
            one = launcher.Session.locate(self.installation, "edit", [video, music])
            two = launcher.Session.locate(self.installation, "edit", [music, video, music])
            narrower = launcher.Session.locate(self.installation, "edit", [music])
        self.assertEqual(one.name, two.name)
        self.assertNotEqual(one.name, narrower.name)
        self.assertEqual(one.editor_arguments()[-4:], ["--mcp-file-root", str(music.resolve()),
                                                       "--mcp-file-root", str(video.resolve())])
        config = launcher.configuration(self.installation, argparse.Namespace(
            client="antigravity", access="edit", timeout=30.0, start_editor=True), one.file_roots)
        arguments = json.loads(config)["mcpServers"]["kdenlive"]["args"]
        self.assertEqual(arguments[-5:], ["--file-root", str(music.resolve()), "--file-root",
                                         str(video.resolve()), "--start-editor"])
        self.assertTrue(one.matches_file_roots([str(video), str(music)]))
        self.assertFalse(one.matches_file_roots([str(music), str(music)]))
        self.assertFalse(one.matches_file_roots([str(self.root), str(music)]))

    def test_doctor_reads_installation_without_spawning_or_creating_runtime(self):
        output = io.StringIO()
        self.installation.editor.unlink()
        with mock.patch.object(launcher.Installation, "locate", return_value=self.installation), \
                mock.patch.object(launcher.Session, "locate", return_value=self.session), \
                mock.patch.object(launcher.subprocess, "Popen") as popen, \
                mock.patch.object(launcher.sys, "stdout", output):
            self.assertEqual(launcher.main(["doctor"]), 1)
        popen.assert_not_called()
        report = json.loads(output.getvalue())
        self.assertFalse(report["installationReady"])
        self.assertEqual(report["missing"], [str(self.installation.editor)])
        self.assertEqual(report["editorArguments"][-4:], ["--mcp-access", "read-only", "--mcp-socket", self.session.name])
        self.assertFalse(self.session.directory.exists())

    def test_missing_attach_only_session_never_starts_editor(self):
        bridge = mock.Mock()
        bridge.connect_local.side_effect = FileNotFoundError
        with mock.patch.object(launcher, "start_editor") as start, \
                self.assertRaisesRegex(launcher.LaunchError, "No matching"):
            launcher.connect_editor(bridge, self.session, 1, allow_start=False)
        start.assert_not_called()

    def test_existing_verified_session_never_starts_second_editor(self):
        bridge, native = self.fake_native()
        native.handle = 17
        self.identity.peer.return_value = (20, self.session.user, self.installation.editor)
        with mock.patch.object(launcher, "start_editor") as start:
            self.assertIs(launcher.connect_editor(bridge, self.session, 1, allow_start=True), native)
        self.identity.peer.assert_called_once_with(17)
        self.assertEqual(json.loads(native.write.call_args.args[0])["method"], "kdenlive/endpointInfo")
        start.assert_not_called()

    def test_wrong_user_or_binary_closes_pipe_before_writing(self):
        for user, path in ((b"other user", self.installation.editor), (self.session.user, self.installation.launcher)):
            with self.subTest(user=user, path=path):
                bridge = mock.Mock()
                native = bridge.connect_local.return_value
                self.identity.peer.return_value = (44, user, path)
                with mock.patch.object(launcher, "start_editor") as start, self.assertRaises(launcher.LaunchError):
                    launcher.connect_editor(bridge, self.session, 1, allow_start=True)
                native.close.assert_called_once()
                native.write.assert_not_called()
                start.assert_not_called()

    def test_cold_start_waits_for_exact_child(self):
        bridge, native = self.fake_native()
        native.handle = 75
        bridge.connect_local.side_effect = [FileNotFoundError, FileNotFoundError, native]
        self.identity.peer.return_value = (51, self.session.user, self.installation.editor)
        with mock.patch.object(launcher, "start_editor", return_value=mock.Mock(pid=51, poll=lambda: None)) as start, \
                mock.patch.object(launcher.time, "sleep"):
            self.assertIs(launcher.connect_editor(bridge, self.session, 1, allow_start=True), native)
        start.assert_called_once_with(self.session)
        self.assertEqual(bridge.connect_local.call_count, 3)
        self.identity.peer.assert_called_once_with(75)

    def test_legacy_or_wrong_access_peer_never_receives_a_client_request(self):
        for parameters in ({"legacy": True}, {"access": "interactive"}):
            with self.subTest(parameters=parameters):
                bridge, native = self.fake_native(**parameters)
                self.identity.peer.return_value = (44, self.session.user, self.installation.editor)
                with mock.patch.object(launcher, "start_editor") as start, \
                        self.assertRaisesRegex(launcher.LaunchError, "expected MCP endpoint version, access mode or file grants"):
                    launcher.connect_editor(bridge, self.session, 1, allow_start=True)
                native.close.assert_called_once()
                native.write.assert_called_once()
                self.assertEqual(json.loads(native.write.call_args.args[0])["method"], "kdenlive/endpointInfo")
                start.assert_not_called()

    def test_edit_peer_with_different_file_grants_receives_only_attestation(self):
        other = self.root / "other files"
        other.mkdir()
        self.session = launcher.Session(self.installation, self.session.directory,
                                        "kdenlive-mcp-0123456789abcdef-edit", "edit",
                                        self.session.user, self.identity, (self.root,))
        bridge, native = self.fake_native(access="edit", roots=(other,))
        self.identity.peer.return_value = (44, self.session.user, self.installation.editor)
        with self.assertRaisesRegex(launcher.LaunchError, "file grants"):
            launcher.connect_editor(bridge, self.session, 1, allow_start=False)
        native.close.assert_called_once()
        native.write.assert_called_once()
        self.assertEqual(json.loads(native.write.call_args.args[0])["method"], "kdenlive/endpointInfo")

    def test_cold_start_rejects_another_process_of_the_same_binary(self):
        bridge = mock.Mock()
        native = mock.Mock()
        bridge.connect_local.side_effect = [FileNotFoundError, native]
        self.identity.peer.return_value = (50, self.session.user, self.installation.editor)
        with mock.patch.object(launcher, "start_editor", return_value=mock.Mock(pid=51, poll=lambda: None)), \
                self.assertRaisesRegex(launcher.LaunchError, "different editor session"):
            launcher.connect_editor(bridge, self.session, 1, allow_start=True)
        native.close.assert_called_once()

    def test_cold_start_has_a_deadline_and_never_starts_again(self):
        bridge = mock.Mock()
        bridge.connect_local.side_effect = FileNotFoundError
        clock = [0.0]

        def sleep(delay):
            clock[0] += delay

        with mock.patch.object(launcher.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(launcher.time, "sleep", side_effect=sleep), \
                mock.patch.object(launcher, "start_editor", return_value=mock.Mock(pid=51, poll=lambda: None)) as start, \
                self.assertRaisesRegex(TimeoutError, "did not open"):
            launcher.connect_editor(bridge, self.session, 0.1, allow_start=True)
        self.assertEqual(clock[0], 0.1)
        self.assertGreater(bridge.connect_local.call_count, 1)
        start.assert_called_once()

    def test_exited_editor_returns_its_status(self):
        bridge = mock.Mock()
        bridge.connect_local.side_effect = FileNotFoundError
        process = mock.Mock(pid=56, poll=lambda: 3, returncode=3)
        with mock.patch.object(launcher, "start_editor", return_value=process), \
                self.assertRaisesRegex(launcher.LaunchError, "exit status 3"):
            launcher.connect_editor(bridge, self.session, 1, allow_start=True)
        bridge.connect_local.assert_called_once()

    def test_busy_or_stale_endpoint_never_triggers_cold_start(self):
        for error in (TimeoutError, ConnectionRefusedError):
            with self.subTest(error=error):
                bridge = mock.Mock()
                bridge.connect_local.side_effect = error
                with mock.patch.object(launcher, "start_editor") as start, self.assertRaises(launcher.LaunchError):
                    launcher.connect_editor(bridge, self.session, 1, allow_start=True)
                start.assert_not_called()

    def test_linux_editor_launch_uses_private_runtime_and_detached_stdio(self):
        session = launcher.Session(self.installation, self.session.directory, self.session.name,
                                   self.session.access, self.session.user)
        prefix = self.installation.editor.parent.parent
        (prefix / "lib/mlt-7").mkdir(parents=True)
        (prefix / "share/mlt-7/profiles").mkdir(parents=True)
        with mock.patch.object(launcher.subprocess, "Popen") as popen:
            launcher.start_editor(session)
        self.assertEqual(popen.call_args.args[0], session.editor_arguments())
        options = popen.call_args.kwargs
        self.assertTrue(options["start_new_session"])
        for key in ("stdin", "stdout", "stderr"):
            self.assertEqual(options[key], subprocess.DEVNULL)
        self.assertEqual(options["env"]["TMPDIR"], str(session.directory))
        self.assertEqual(options["env"]["MLT_REPOSITORY"], str(prefix / "lib/mlt-7"))
        self.assertEqual(options["env"]["MLT_PROFILES_PATH"], str(prefix / "share/mlt-7/profiles"))

    def test_session_lock_refuses_a_second_connector_and_releases_on_exit(self):
        if os.name == "nt":
            identity = self.identity
        elif sys.platform.startswith("linux"):
            identity = None
        else:
            self.skipTest("Windows and Linux launcher locks")
        session = launcher.Session(self.installation, self.session.directory, self.session.name,
                                   self.session.access, self.session.user, identity)
        with launcher.session_lock(session), self.assertRaisesRegex(launcher.LaunchError, "Another MCP client"):
            with launcher.session_lock(session):
                self.fail("The second connection unexpectedly acquired the session lock")
        with launcher.session_lock(session):
            self.assertTrue((session.directory / (session.name + ".lock")).is_file())

    def test_generated_launcher_command_uses_stdio_from_a_staged_installation(self):
        if os.name != "nt" and not sys.platform.startswith("linux"):
            self.skipTest("Native launcher platforms")
        # This is a placeholder file. The generated command is attach-only and
        # so cannot execute it, even when there is no native listener.
        if os.name != "nt":
            (self.installation.editor.parent / "kdenlive").touch()
        shutil.copyfile(PATH, self.installation.launcher)
        shutil.copyfile(PATH.with_name("kdenlive-mcp.py"), self.installation.bridge)
        variables = dict(os.environ, LOCALAPPDATA=str(self.root), XDG_RUNTIME_DIR=str(self.root))
        command = [sys.executable, "-I", "-B", str(self.installation.launcher)]
        config = subprocess.run([*command, "config", "--client", "generic"], capture_output=True,
                                env=variables, check=True, timeout=10)
        entry = json.loads(config.stdout)["mcpServers"]["kdenlive"]
        request = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                              "clientInfo": {"name": "test", "version": "1"}}}
        reply = subprocess.run([entry["command"], *entry["args"]], input=json.dumps(request).encode("ascii") + b"\n",
                               capture_output=True, env=variables, timeout=10)
        self.assertEqual(reply.returncode, 1)
        response = json.loads(reply.stdout)
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["error"]["data"]["outcome"], "not_sent")
        self.assertIn(b"No matching Kdenlive MCP session is open", reply.stderr)

    @unittest.skipUnless(os.name == "nt", "Requires Windows account token and a test named pipe")
    def test_windows_peer_identity_comes_from_the_real_pipe(self):
        name = "kdenlive-mcp-identity-" + uuid.uuid4().hex
        bridge, _, _ = self.open_test_pipe(name)
        transport = bridge.connect_windows(name, 1)
        self.addCleanup(transport.close)
        identity = launcher.WindowsIdentity()
        pid, owner, image = identity.peer(transport.handle)
        self.assertEqual(pid, os.getpid())
        self.assertEqual(owner, identity.current_user())
        self.assertTrue(image.samefile(sys.executable))

    def open_test_pipe(self, name):
        from ctypes import wintypes

        bridge = launcher.load_bridge(PATH.with_name("kdenlive-mcp.py"))
        pipe_api = bridge.Win32PipeApi()
        create = pipe_api.kernel.CreateNamedPipeW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                           wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        create.restype = wintypes.HANDLE
        pipe = create("\\\\.\\pipe\\" + name, 3, 0, 1, 4096, 4096, 1000, None)
        self.assertNotEqual(pipe, ctypes.c_void_p(-1).value)
        self.addCleanup(pipe_api.close, pipe)
        return bridge, pipe_api, pipe

    @unittest.skipUnless(os.name == "nt", "Requires Windows named pipes")
    def test_launcher_keeps_attested_stdio_on_the_same_simulated_editor(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "get_info", "arguments": {}}},
        ]
        initialized = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                       "serverInfo": {"name": "native-test", "version": "1"}}
        tool_result = {"content": [{"type": "text", "text": "test-only state"}]}
        seen, messages = self.run_with_simulated_editor(requests, [initialized, tool_result])
        self.assertEqual([request["method"] for request in seen], ["kdenlive/endpointInfo", "initialize", "tools/call"])
        self.assertEqual([message["id"] for message in messages], [1, 2])
        self.assertEqual(messages[1]["result"], tool_result)

    @unittest.skipUnless(os.name == "nt", "Requires Windows named pipes")
    def test_modern_launcher_discovery_and_allowed_tool_stay_on_attested_pipe(self):
        metadata = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                    "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"}}
        public_ids = ["discover", 9007199254740993, "info-界"]
        arguments = {"name": "get_info", "arguments": {}}
        requests = [
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": {**params, "_meta": metadata}}
            for request_id, method, params in zip(
                public_ids, ("server/discover", "tools/list", "tools/call"), ({}, {}, arguments))
        ]
        initialized = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                       "serverInfo": {"name": "native-test", "version": "1"}}
        tools = [{"name": "get_info", "inputSchema": {"type": "object"},
                  "annotations": {"readOnlyHint": True}}]
        content = [{"type": "text", "text": "test-only state"}]
        seen, messages = self.run_with_simulated_editor(
            requests, [initialized, None, {"tools": tools}, {"content": content}])
        self.assertEqual([request["method"] for request in seen],
                         ["kdenlive/endpointInfo", "initialize", "notifications/initialized", "tools/list", "tools/call"])
        self.assertEqual(seen[0]["id"], launcher.IDENTITY_REQUEST_ID)
        self.assertEqual(seen[1]["params"]["protocolVersion"], "2025-11-25")
        self.assertNotIn("id", seen[2])
        self.assertEqual(seen[4]["params"], arguments)
        self.assertTrue(set(public_ids).isdisjoint(request.get("id") for request in seen))
        self.assertEqual([message["id"] for message in messages], public_ids)
        results = [message["result"] for message in messages]
        self.assertEqual([result["resultType"] for result in results], ["complete"] * 3)
        self.assertEqual(results[0]["supportedVersions"], ["2026-07-28"])
        self.assertEqual(results[0]["capabilities"], {"tools": {}})
        self.assertEqual(results[1]["tools"], tools)
        self.assertEqual(results[2]["content"], content)

    def run_with_simulated_editor(self, requests, native_results):
        from ctypes import wintypes

        # The listening test process is CPython. Point the installed editor path
        # at the same file so the test exercises genuine OS peer authentication.
        installation = launcher.Installation(PATH, PATH.with_name("kdenlive-mcp.py"),
                                             Path(sys.executable), Path(sys.executable))
        with mock.patch.dict(os.environ, LOCALAPPDATA=str(self.root)):
            session = launcher.Session.locate(installation, "read-only")
        bridge, pipe_api, pipe = self.open_test_pipe(session.name)
        accept = pipe_api.kernel.ConnectNamedPipe
        accept.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        accept.restype = wintypes.BOOL
        seen, errors = [], []
        attestation = {"application": "Kdenlive", "endpointProtocol": 1,
                       "socketName": session.name, "accessMode": "read-only",
                       "fileGrantRequired": False, "fileRoots": []}

        def simulated_editor():
            try:
                if not accept(pipe, None) and ctypes.get_last_error() != 535:  # ERROR_PIPE_CONNECTED
                    raise ctypes.WinError(ctypes.get_last_error())
                transport = bridge.WindowsPipeTransport(pipe_api, pipe)
                frames = bridge.NativeFrames(transport)
                for result in (attestation, *native_results):
                    request = json.loads(frames.read())
                    seen.append(request)
                    if result is not None:
                        response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
                        transport.write(json.dumps(response).encode("ascii") + b"\n")
            except Exception as error:
                errors.append(error)

        worker = threading.Thread(target=simulated_editor, daemon=True)
        worker.start()
        wire = b"".join(json.dumps(request).encode("ascii") + b"\n" for request in requests)
        output, diagnostics = io.BytesIO(), io.StringIO()
        with mock.patch.dict(os.environ, LOCALAPPDATA=str(self.root)), \
                mock.patch.object(launcher.Installation, "locate", return_value=installation), \
                mock.patch.object(launcher.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(wire), fileno=lambda: 0)), \
                mock.patch.object(launcher.sys, "stdout", SimpleNamespace(buffer=output, fileno=lambda: 1)), \
                mock.patch.object(launcher.sys, "stderr", diagnostics), \
                mock.patch("msvcrt.setmode"):
            code = launcher.main(["serve", "--timeout", "3"])
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive(), "The simulated editor did not finish its exchange")
        self.assertFalse(errors)
        self.assertEqual(code, 0, diagnostics.getvalue())
        self.assertFalse(diagnostics.getvalue())
        return seen, [json.loads(line) for line in output.getvalue().splitlines()]


if __name__ == "__main__":
    unittest.main()
