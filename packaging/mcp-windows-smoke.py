#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check a trusted Windows MCP ZIP without starting Kdenlive."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import zipfile

try:
    import tomllib
except ImportError:
    tomllib = None


CHILD_TIMEOUT_SECONDS = 20
MEDIA_TIMEOUT_SECONDS = 240
PROTOCOL = "2026-07-28"
BINARY_PATHS = ("bin/kdenlive.exe", "bin/kdenlive_render.exe", "runtime/python/python.exe")


class SmokeError(ValueError):
    """The launcher or artifact did not meet the console-only smoke contract."""


def check(condition, message):
    if not condition:
        raise SmokeError(message)


def isolated_environment(profile):
    system = Path(os.environ.get("SYSTEMROOT", ""))
    check(system.is_absolute() and (system / "System32").is_dir(), "A valid Windows SystemRoot is required.")
    environment = {"SYSTEMROOT": str(system), "WINDIR": str(system),
                   "PATH": os.pathsep.join((str(system / "System32"), str(system)))}
    for key, relative in (("USERPROFILE", ""), ("HOME", ""), ("APPDATA", "Roaming"),
                          ("LOCALAPPDATA", "Local"), ("TEMP", "Temp"), ("TMP", "Temp")):
        directory = profile / relative
        directory.mkdir(parents=True, exist_ok=True)
        environment[key] = str(directory)
    return environment


def check_launcher(install, profile):
    environment = isolated_environment(profile)
    bin_dir = install / "bin"
    runtime = install / "runtime/python/python.exe"
    launcher = bin_dir / "kdenlive-mcp-launch.py"
    editor = bin_dir / "kdenlive.exe"
    python = [str(runtime), "-I", "-B"]

    def run(arguments, expected_exit=0, request=None):
        options = {"stdin": subprocess.DEVNULL} if request is None else {"input": request}
        try:
            result = subprocess.run(
                [*python, *map(str, arguments)], cwd=bin_dir, env=environment,
                capture_output=True, timeout=CHILD_TIMEOUT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)
        except subprocess.TimeoutExpired as error:
            raise SmokeError(f"The bundled Python check exceeded {CHILD_TIMEOUT_SECONDS} seconds.") from error
        if result.returncode != expected_exit:
            diagnostic = result.stderr[-1000:].decode("utf-8", errors="replace").strip()
            raise SmokeError(f"Bundled Python exited with {result.returncode}, expected {expected_exit}. {diagnostic}")
        return result

    python_version = run(["--version"]).stdout.decode("ascii").strip()
    check(python_version.startswith("Python "), "The bundled interpreter did not report a Python version.")
    doctor = json.loads(run([launcher, "doctor"]).stdout)
    check(doctor["installationReady"] is True and doctor["missing"] == [], "The relocated installation is incomplete.")
    check(Path(doctor["python"]).samefile(runtime) and Path(doctor["bridge"]).samefile(bin_dir / "kdenlive-mcp.py")
          and Path(doctor["editorArguments"][0]).samefile(editor), "Doctor located a component outside the bundle.")
    runtime_directory = Path(environment["LOCALAPPDATA"]) / "KdenliveMcp"
    check(Path(doctor["runtimeDirectory"]) == runtime_directory,
          "Doctor did not select the isolated per-user runtime directory.")
    check(doctor["access"] == "read-only" and doctor["fileRoots"] == [],
          "The portable launcher must default to read-only without file grants.")

    clients = ("codex", "antigravity", "generic")
    expected = ["serve", "--access", "read-only", "--timeout", "30.0"]
    for client in clients:
        output = run([launcher, "config", "--client", client]).stdout
        if client == "codex":
            entry = tomllib.loads(output.decode("utf-8"))["mcp_servers"]["kdenlive"]
        else:
            entry = json.loads(output)["mcpServers"]["kdenlive"]
        arguments = entry["args"]
        check(Path(entry["command"]).samefile(runtime) and arguments[:2] == ["-I", "-B"]
              and arguments[3:] == expected and Path(arguments[2]).samefile(launcher),
              f"{client} configuration did not describe the bundled attach-only command.")
    check(not runtime_directory.exists(), "Doctor or configuration unexpectedly created a session directory.")

    # Run only the checked attach-only form from the generated configurations.
    # Public discovery is answered by the bridge. Listing requires an editor,
    # so an empty temporary installation must return a definite not-sent error.
    metadata = {"io.modelcontextprotocol/protocolVersion": PROTOCOL,
                "io.modelcontextprotocol/clientCapabilities": {},
                "io.modelcontextprotocol/clientInfo": {"name": "windows-launcher-smoke", "version": "1"}}
    requests = [{"jsonrpc": "2.0", "id": request_id, "method": method, "params": {"_meta": metadata}}
                for request_id, method in (("discover", "server/discover"), ("list", "tools/list"))]
    wire = b"".join(json.dumps(request).encode("ascii") + b"\n" for request in requests)
    result = run([launcher, *expected], expected_exit=1, request=wire)
    messages = [json.loads(line) for line in result.stdout.splitlines()]
    check([message.get("id") for message in messages] == ["discover", "list"]
          and all(message.get("jsonrpc") == "2.0" for message in messages),
          "Attach-only stdout did not contain exactly the two expected protocol replies.")
    discovery, error = messages[0]["result"], messages[1]["error"]
    check(discovery["resultType"] == "complete" and PROTOCOL in discovery["supportedVersions"]
          and isinstance(discovery["capabilities"].get("tools"), dict), "Public discovery failed.")
    check(error["data"]["outcome"] == "not_sent" and error["data"]["retrySafe"] is True
          and b"No matching Kdenlive MCP session is open" in result.stderr,
          "Missing-editor handling did not affirm that no native request was sent.")
    return {"bundledPython": python_version, "doctor": "passed", "configuredClients": list(clients),
            "defaultAccess": doctor["access"], "publicDiscoveryProtocol": PROTOCOL,
            "missingEditorOutcome": "not_sent", "editorLaunched": False}


def check_media(install, profile):
    environment = isolated_environment(profile)
    bin_dir = install / "bin"
    environment["PATH"] = os.pathsep.join((str(bin_dir), environment["PATH"]))
    environment["MLT_DATA"] = str(install / "share/mlt")
    environment["SDL_VIDEODRIVER"] = "dummy"
    environment["SDL_AUDIODRIVER"] = "dummy"

    def run(program, *arguments):
        try:
            result = subprocess.run([str(bin_dir / program), *map(str, arguments)], cwd=bin_dir, env=environment,
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=MEDIA_TIMEOUT_SECONDS,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as error:
            raise SmokeError(f"{program} {arguments[0]} exceeded {MEDIA_TIMEOUT_SECONDS} seconds.") from error
        if result.returncode:
            diagnostic = result.stderr[-1200:].decode("utf-8", errors="replace").strip()
            raise SmokeError(f"{program} {arguments[0]} exited with {result.returncode}. {diagnostic}")
        return result.stdout

    filters = run("melt.exe", "-query", "filters").splitlines()
    check(b"  - frei0r.rgbparade" in filters and filters[-1:] == [b"..."],
          "MLT did not enumerate the complete filter catalog with RGB Parade.")
    metadata = run("melt.exe", "-query", "filter=frei0r.rgbparade")
    check(b"identifier: frei0r.rgbparade" in metadata and b"parameters:" in metadata,
          "MLT did not return RGB Parade metadata.")

    def render(name, filters):
        clip = profile / f"{name}.mp4"
        run("melt.exe", "-profile", "atsc_720p_25", "color:#34538a", "out=11", *filters,
            "-consumer", f"avformat:{clip}", "vcodec=libx264", "an=1", "real_time=-2")
        probe = json.loads(run("ffprobe.exe", "-v", "error", "-count_frames",
                               "-show_entries", "stream=codec_name,width,height,nb_read_frames",
                               "-of", "json", clip))
        check(probe["streams"] == [{"codec_name": "h264", "width": 1280, "height": 720, "nb_read_frames": "12"}],
              f"{name} did not decode as 12 H.264 frames at 1280×720.")
        decoded = run("ffmpeg.exe", "-nostdin", "-v", "error", "-i", clip,
                      "-map", "0:v:0", "-f", "hash", "-hash", "sha256", "-").decode("ascii").strip()
        check(re.fullmatch(r"SHA256=[0-9a-f]{64}", decoded), f"FFmpeg did not hash the decoded {name} frames.")
        return decoded.removeprefix("SHA256=")

    reference = render("reference", ())
    filtered = render("rgb-parade", ("-filter", "frei0r.rgbparade"))
    check(reference != filtered, "RGB Parade did not change the decoded frames.")
    return {"filterCount": sum(line.startswith(b"  - ") for line in filters),
            "rgbParade": "passed", "codec": "h264", "decodedFramesPerClip": 12,
            "referenceFrameHash": reference, "filteredFrameHash": filtered}


def smoke(artifact, work_directory, *, media=False):
    bundle = runpy.run_path(str(Path(__file__).with_name("mcp-bundle.py")))
    artifact, work_directory = artifact.resolve(strict=True), work_directory.resolve(strict=True)
    with artifact.open("rb") as stream:
        manifest = bundle["verify"](stream)
        stream.seek(0)
        identity = bundle["inventory"](stream)
        stream.seek(0)
        prefix = "MCP media " if media else "MCP 工作 "
        with tempfile.TemporaryDirectory(prefix=prefix, dir=work_directory) as temporary:
            folder = Path(temporary).resolve()
            check(folder.is_relative_to(work_directory), "The smoke directory escaped the requested work directory.")
            install = folder / "install"
            with zipfile.ZipFile(stream) as archive:
                # The verifier checked each member path and rejected links on
                # the same open archive before extraction into a fresh tree.
                archive.extractall(install)
            checks = check_launcher(install, folder / "profile")
            if media:
                checks["media"] = check_media(install, folder / "profile")
    files = {path.casefold(): value for path, value in manifest["files"].items()}
    binaries = BINARY_PATHS
    if media:
        binaries += ("bin/melt.exe", "bin/ffmpeg.exe", "bin/ffprobe.exe", "bin/libgavl-1.dll")
    return {"format": 1, "status": "passed", "scope": "windows-launcher-and-media" if media else "windows-launcher",
            "bundle": {"path": str(artifact), **identity, "architecture": manifest["architecture"],
                       "verifiedFiles": len(files), "pythonArchive": manifest["pythonArchive"]},
            "binaries": {path: files[path] for path in binaries},
            "checks": checks}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--work-dir", type=Path, required=True,
                        help="Existing directory for the temporary extraction and isolated user profile.")
    parser.add_argument("--media", action="store_true",
                        help="Also exercise the complete MLT filter catalog and synthetic video output.")
    args = parser.parse_args(argv)
    try:
        check(os.name == "nt", "Run this smoke check on Windows.")
        check(tomllib is not None, "Run the smoke check with Python 3.11 or newer.")
        # Return DLL-loader and application errors through the console.
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
        print(json.dumps(smoke(args.bundle, args.work_dir, media=args.media), indent=2))
        return 0
    except (OSError, ValueError, KeyError, IndexError, TypeError, zipfile.BadZipFile) as error:
        print(f"Kdenlive MCP Windows smoke check: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
