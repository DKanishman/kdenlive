#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Configure and connect a same-machine MCP client to an installed Kdenlive."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import errno
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import sys
import time


ACCESS_MODES = ("read-only", "edit", "interactive")
SOCKET_PATH_BYTES = 107
IDENTITY_REQUEST_ID = "kdenlive-launcher-endpoint"


class LaunchError(Exception):
    pass


@dataclass(frozen=True)
class Installation:
    launcher: Path
    bridge: Path
    editor: Path
    python: Path

    @classmethod
    def locate(cls):
        launcher = Path(__file__).resolve()
        bindir = launcher.parent
        windows = sys.platform == "win32"
        runtime = bindir.parent / "runtime/python"
        bundled = runtime / ("python.exe" if windows else "bin/python3")
        python = bundled if bundled.is_file() else Path(sys.executable).resolve()
        return cls(launcher, bindir / "kdenlive-mcp.py",
                   bindir / ("kdenlive.exe" if windows else "kdenlive"), python)

    def missing(self):
        paths = (self.launcher, self.bridge, self.editor, self.python)
        return [str(path) for path in paths if not path.is_file()]


class WindowsIdentity:
    """Read the process behind the connected pipe and its account SID."""

    def __init__(self):
        from ctypes import wintypes

        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.security = ctypes.WinDLL("advapi32", use_last_error=True)
        handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        pdword = ctypes.POINTER(dword)
        bindings = (
            (self.kernel.GetCurrentProcess, [], handle),
            (self.kernel.GetNamedPipeServerProcessId, [handle, pdword], boolean),
            (self.kernel.OpenProcess, [dword, boolean, dword], handle),
            (self.kernel.CloseHandle, [handle], boolean),
            (self.kernel.QueryFullProcessImageNameW, [handle, dword, wintypes.LPWSTR, pdword], boolean),
            (self.security.OpenProcessToken, [handle, dword, ctypes.POINTER(handle)], boolean),
            (self.security.GetTokenInformation, [handle, ctypes.c_int, ctypes.c_void_p, dword, pdword], boolean),
            (self.security.GetLengthSid, [ctypes.c_void_p], dword),
        )
        for function, arguments, result in bindings:
            function.argtypes, function.restype = arguments, result
        self.dword, self.handle = dword, handle

    def user_sid(self, process):
        token = self.handle()
        if not self.security.OpenProcessToken(process, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            size = self.dword()
            self.security.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
            if not size.value:
                raise ctypes.WinError(ctypes.get_last_error())
            buffer = ctypes.create_string_buffer(size.value)
            if not self.security.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            # TOKEN_USER starts with a SID_AND_ATTRIBUTES, whose first member is the SID.
            sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
            length = self.security.GetLengthSid(sid)
            if not length:
                raise ctypes.WinError(ctypes.get_last_error())
            return ctypes.string_at(sid, length)
        finally:
            self.kernel.CloseHandle(token)

    def current_user(self):
        return self.user_sid(self.kernel.GetCurrentProcess())

    def peer(self, pipe_handle):
        pid = self.dword()
        if not self.kernel.GetNamedPipeServerProcessId(pipe_handle, ctypes.byref(pid)):
            raise ctypes.WinError(ctypes.get_last_error())
        process = self.kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            image = ctypes.create_unicode_buffer(32768)
            length = self.dword(len(image))
            if not self.kernel.QueryFullProcessImageNameW(process, 0, image, ctypes.byref(length)):
                raise ctypes.WinError(ctypes.get_last_error())
            return pid.value, self.user_sid(process), Path(image.value)
        finally:
            self.kernel.CloseHandle(process)


def canonical_file_roots(access, roots):
    if access != "edit" and roots:
        raise LaunchError("--file-root requires --access edit.")
    canonical = set()
    for root in roots:
        path = root.expanduser().absolute()
        if path.anchor.startswith("\\\\"):
            raise LaunchError("File grants must name local directories.")
        path = path.resolve(strict=True)
        if path.anchor.startswith("\\\\") or not path.is_dir():
            raise LaunchError("File grants must name existing local directories.")
        canonical.add(str(path))
    # Sort resolved spellings without folding the case of path segments.
    # Windows can enable case-sensitive directories on a per-directory basis.
    return tuple(map(Path, sorted(canonical)))


@dataclass(frozen=True)
class Session:
    installation: Installation
    directory: Path
    name: str
    access: str
    user: bytes
    windows_identity: WindowsIdentity | None = None
    file_roots: tuple[Path, ...] = ()

    @classmethod
    def locate(cls, installation, access, file_roots=()):
        roots = canonical_file_roots(access, file_roots)
        windows = None
        if sys.platform == "win32":
            windows = WindowsIdentity()
            user = windows.current_user()
            app_data = Path(os.environ.get("LOCALAPPDATA", ""))
            if not app_data.is_absolute() or app_data.anchor.startswith("\\\\"):
                raise LaunchError("LOCALAPPDATA must identify a local per-user directory.")
            directory = app_data / "KdenliveMcp"
        elif sys.platform.startswith("linux"):
            uid = os.getuid()
            user = str(uid).encode("ascii")
            runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
            directory = runtime / "kdenlive-mcp" if runtime.is_absolute() else Path(f"/tmp/kdenlive-mcp-{uid}")
        else:
            raise LaunchError("The native Kdenlive MCP endpoint supports Windows and Linux.")
        identity = hashlib.sha256(b"\0".join([user, os.fsencode(installation.editor),
                                             *map(os.fsencode, roots)])).hexdigest()[:16]
        return cls(installation, directory, f"kdenlive-mcp-{identity}-{access}", access, user, windows, roots)

    @property
    def endpoint(self):
        if self.windows_identity is not None:
            return self.name
        path = self.directory / self.name
        if len(os.fsencode(path)) > SOCKET_PATH_BYTES:
            raise LaunchError("The private Unix socket path is too long. Use a shorter XDG_RUNTIME_DIR.")
        return str(path)

    def editor_arguments(self):
        arguments = [str(self.installation.editor), "--no-welcome", "--mcp-access", self.access, "--mcp-socket", self.name]
        for root in self.file_roots:
            arguments.extend(("--mcp-file-root", str(root)))
        return arguments

    def verify_peer(self, transport, expected_pid=None):
        try:
            if self.windows_identity is not None:
                pid, user, executable = self.windows_identity.peer(transport.handle)
            else:
                credentials = transport.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII"))
                pid, uid, _ = struct.unpack("iII", credentials)
                user, executable = str(uid).encode("ascii"), Path(f"/proc/{pid}/exe")
            if pid <= 0 or user != self.user or (expected_pid is not None and pid != expected_pid):
                raise LaunchError("The endpoint belongs to a different editor session or user.")
            if not executable.samefile(self.installation.editor):
                raise LaunchError("The endpoint does not belong to the co-installed Kdenlive executable.")
        except OSError as error:
            raise LaunchError("Could not verify the process behind the Kdenlive endpoint.") from error

    def verify_endpoint(self, bridge, transport, timeout):
        """Verify the installed endpoint's permission contract before relaying calls."""
        if timeout <= 0:
            raise TimeoutError("The Kdenlive MCP connection timed out before endpoint verification.")
        request = {"jsonrpc": "2.0", "id": IDENTITY_REQUEST_ID, "method": "kdenlive/endpointInfo"}
        if self.windows_identity is None:
            transport.connection.settimeout(timeout)
        try:
            transport.write(json.dumps(request, separators=(",", ":")).encode("ascii") + b"\n")
            frames = bridge.NativeFrames(transport)
            response = bridge.load_json(frames.read())
        except (bridge.ProtocolFailure, ValueError, RecursionError, OSError) as error:
            raise LaunchError("Kdenlive did not verify its native MCP endpoint.") from error
        finally:
            if self.windows_identity is None:
                transport.connection.settimeout(None)
        result = response.get("result") if isinstance(response, dict) else None
        if (frames.pending or not isinstance(result, dict) or "error" in response or "method" in response
                or response.get("jsonrpc") != "2.0" or response.get("id") != IDENTITY_REQUEST_ID
                or result.get("application") != "Kdenlive" or type(result.get("endpointProtocol")) is not int
                or result["endpointProtocol"] != 1 or result.get("socketName") != self.name
                or result.get("accessMode") != self.access or result.get("fileGrantRequired") is not (self.access == "edit")
                or not self.matches_file_roots(result.get("fileRoots"))):
            raise LaunchError("The running editor lacks the expected MCP endpoint version, access mode or file grants. "
                              "Use the co-installed editor.")

    def matches_file_roots(self, reported):
        if not isinstance(reported, list) or len(reported) != len(self.file_roots):
            return False
        expected = list(self.file_roots)
        try:
            for value in reported:
                if not isinstance(value, str) or not value:
                    return False
                path = Path(value)
                if not path.is_absolute() or path.anchor.startswith("\\\\"):
                    return False
                for index, root in enumerate(expected):
                    if root.samefile(path):
                        expected.pop(index)
                        break
                else:
                    return False
        except (OSError, ValueError):
            return False
        return True


def is_reparse_point(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def verify_runtime_directory(session):
    parent = session.directory.parent

    def check(path):
        info = path.lstat()
        if is_reparse_point(info) or not stat.S_ISDIR(info.st_mode):
            raise LaunchError("The Kdenlive MCP runtime path must be a real directory.")
        if session.windows_identity is None and path != Path("/tmp"):
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise LaunchError("The Kdenlive MCP runtime directory must be owned by you and private (0700).")

    check(parent)
    session.directory.mkdir(mode=0o700, exist_ok=True)
    check(session.directory)


@contextmanager
def session_lock(session):
    """Hold one launcher connection per endpoint. The OS releases locks on exit."""
    verify_runtime_directory(session)
    path = session.directory / (session.name + ".lock")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NOINHERIT", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info, opened = path.lstat(), os.fstat(fd)
        if is_reparse_point(info) or not stat.S_ISREG(info.st_mode) or not os.path.samestat(info, opened):
            raise LaunchError("The Kdenlive MCP lock must be a regular local file.")
        if session.windows_identity is None and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise LaunchError("The Kdenlive MCP lock must be owned by you and private.")
        try:
            if session.windows_identity is not None:
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise LaunchError("Another MCP client is already using this Kdenlive session.") from error
            raise
        yield
    finally:
        os.close(fd)


def prepend(env, key, paths, *, default=""):
    installed = [str(path) for path in paths if path.is_dir()]
    if installed:
        existing = env.get(key) or default
        env[key] = os.pathsep.join([*installed, *([existing] if existing else [])])


def editor_environment(session):
    env = os.environ.copy()
    bindir = session.installation.editor.parent
    prefix = bindir.parent
    prepend(env, "PATH", [bindir])
    if session.windows_identity is None:
        env["TMPDIR"] = str(session.directory)
        data = prefix / "share/mlt-7"
        repository = next((path for path in (prefix / "lib/mlt-7", prefix / "lib64/mlt-7") if path.is_dir()), None)
        if prefix != Path("/usr") and repository is not None and data.is_dir():
            prepend(env, "LD_LIBRARY_PATH", [prefix / "lib", prefix / "lib64"])
            prepend(env, "XDG_DATA_DIRS", [prefix / "share"], default="/usr/local/share:/usr/share")
            env.update(MLT_PREFIX=str(prefix), MLT_REPOSITORY=str(repository), MLT_DATA=str(data))
            for key, directory in (("MLT_PROFILES_PATH", "profiles"), ("MLT_PRESETS_PATH", "presets")):
                path = data / directory
                if path.is_dir():
                    env[key] = str(path)
    return env


def start_editor(session):
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   cwd=session.installation.editor.parent, env=editor_environment(session))
    if session.windows_identity is not None:
        options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    return subprocess.Popen(session.editor_arguments(), **options)


def connect_editor(bridge, session, timeout, allow_start):
    deadline = time.monotonic() + timeout
    endpoint = session.endpoint

    def attach(expected_pid=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("The Kdenlive MCP connection timed out.")
        if session.windows_identity is None:
            metadata = Path(endpoint).lstat()
            if not stat.S_ISSOCK(metadata.st_mode) or metadata.st_uid != os.getuid():
                raise LaunchError("The Kdenlive MCP socket path is occupied by an unexpected file.")
        transport = bridge.connect_local(endpoint, min(remaining, 0.25))
        try:
            session.verify_peer(transport, expected_pid)
            session.verify_endpoint(bridge, transport, deadline - time.monotonic())
        except BaseException:
            transport.close()
            raise
        return transport

    try:
        return attach()
    except FileNotFoundError:
        if not allow_start:
            raise LaunchError("No matching Kdenlive MCP session is open. Use the launch configuration that explicitly starts the editor.") from None
    except ConnectionRefusedError as error:
        raise LaunchError("The Kdenlive MCP socket is present without a listener. Inspect it before starting another editor.") from error
    except TimeoutError as error:
        raise LaunchError("The existing Kdenlive MCP endpoint did not accept a connection. Check for another client.") from error

    editor = start_editor(session)
    while time.monotonic() < deadline:
        if editor.poll() is not None:
            raise LaunchError(f"Kdenlive exited before opening MCP (exit status {editor.returncode}).")
        try:
            return attach(editor.pid)
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(max(0, min(0.05, deadline - time.monotonic())))
    raise TimeoutError("Kdenlive did not open its MCP endpoint before the deadline. Check the editor for a setup dialog.")


def toml_string(value):
    # TOML uses a full Unicode scalar escape outside the BMP, unlike JSON.
    return "".join(character if ord(character) < 0x7f else f"\\U{ord(character):08X}"
                   for character in json.dumps(value, ensure_ascii=False))


def configuration(installation, args, file_roots=()):
    command = str(installation.python)
    arguments = ["-I", "-B", str(installation.launcher), "serve",
                 "--access", args.access, "--timeout", str(args.timeout)]
    for root in file_roots:
        arguments.extend(("--file-root", str(root)))
    if args.start_editor:
        arguments.append("--start-editor")
    if args.client == "codex":
        startup = math.ceil(args.timeout) + 5
        return ("[mcp_servers.kdenlive]\n"
                f"command = {toml_string(command)}\n"
                f"args = [{', '.join(map(toml_string, arguments))}]\n"
                f"startup_timeout_sec = {startup}\n"
                f"tool_timeout_sec = {max(60, startup)}")
    return json.dumps({"mcpServers": {"kdenlive": {"command": command, "args": arguments}}}, indent=2)


def load_bridge(path):
    spec = importlib.util.spec_from_file_location("kdenlive_mcp_bridge", path)
    if spec is None or spec.loader is None:
        raise LaunchError("Could not load the co-installed Kdenlive MCP bridge.")
    bridge = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = bridge
    spec.loader.exec_module(bridge)
    return bridge


def timeout_value(value):
    try:
        seconds = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Expected a number of seconds.") from error
    if not math.isfinite(seconds) or not 0 < seconds <= 120:
        raise argparse.ArgumentTypeError("Expected a deadline greater than 0 and at most 120 seconds.")
    return seconds


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Connect the current stdio client.")
    config = commands.add_parser("config", help="Print configuration without editing client settings.")
    doctor = commands.add_parser("doctor", help="Inspect the installed files and local endpoint selection.")
    for command in (serve, config, doctor):
        command.add_argument("--access", choices=ACCESS_MODES, default="read-only")
        command.add_argument("--file-root", type=Path, action="append", default=[],
                             help="Grant edit-mode access to this local directory. Repeat for additional directories.")
    for command in (serve, config):
        command.add_argument("--start-editor", action="store_true",
                             help="Allow the connector to start the co-installed editor on first use.")
        command.add_argument("--timeout", type=timeout_value, default=30.0,
                             help="Whole-request deadline in seconds (default: 30).")
    config.add_argument("--client", choices=("generic", "codex", "antigravity"), default="generic")
    args = parser.parse_args(argv)
    try:
        installation = Installation.locate()
        missing = installation.missing()
        session = Session.locate(installation, args.access, args.file_root)
        if args.command == "doctor":
            print(json.dumps({"installationReady": not missing, "missing": missing, "python": str(installation.python),
                              "bridge": str(installation.bridge), "editorArguments": session.editor_arguments(),
                              "endpoint": session.endpoint, "runtimeDirectory": str(session.directory),
                              "access": session.access, "fileRoots": list(map(str, session.file_roots)),
                              "fileGrantRequired": session.access == "edit"}, indent=2))
            return 1 if missing else 0
        if missing:
            raise LaunchError("Missing co-installed Kdenlive component(s): " + ", ".join(missing))
        if args.command == "config":
            _ = session.endpoint
            print(configuration(installation, args, session.file_roots))
            return 0
        bridge = load_bridge(installation.bridge)
        if session.windows_identity is not None:
            import msvcrt

            msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
            msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
        with session_lock(session):
            return bridge.run_proxy(sys.stdin.buffer, sys.stdout.buffer, sys.stderr,
                                    lambda timeout: connect_editor(bridge, session, timeout, args.start_editor),
                                    args.timeout)
    except (LaunchError, OSError) as error:
        print(f"Kdenlive MCP launcher: {error}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
