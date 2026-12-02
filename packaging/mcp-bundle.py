#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Assemble and verify a portable Windows MCP bundle from an installed prefix."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile
import zipfile


MANIFEST = "kdenlive-mcp-bundle.json"
REQUIRED_PREFIX = (
    "bin/kdenlive.exe",
    "bin/kdenlive_render.exe",
    "bin/kdenlive-mcp.py",
    "bin/kdenlive-mcp-launch.py",
    "bin/melt.exe",
    "bin/ffmpeg.exe",
    "bin/ffprobe.exe",
    "bin/SDL2.dll",
    "bin/Qt6Core.dll",
    "bin/Qt6Widgets.dll",
    "bin/plugins/platforms/qwindows.dll",
    "bin/qml/org/kde/desktop/qmldir",
    "share/mlt/profiles/dv_pal",
)
PYTHON_PREFIX = "runtime/python/"
REQUIRED_PYTHON = ("python.exe", "python3.dll", "LICENSE.txt", "_ctypes.pyd")
WINDOWS_AMD64 = 0x8664
RUNTIME_VARIANTS = (("bin/libkf6coreaddons.dll", "bin/kf6coreaddons.dll"),
               ("bin/libmlt-7.dll", "bin/mlt-7.dll", "bin/libmlt.dll", "bin/mlt.dll"),
               ("lib/mlt/libmltxml.dll", "lib/mlt/mltxml.dll"),
               ("lib/mlt/libmltavformat.dll", "lib/mlt/mltavformat.dll"),
               ("lib/mlt/libmltqt6.dll", "lib/mlt/mltqt6.dll"),
               ("lib/mlt/libmltsdl2.dll", "lib/mlt/mltsdl2.dll"))
RESERVED_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.I)


class BundleError(ValueError):
    """The inputs or archive do not satisfy the bundle contract."""


def inventory(stream, destination=None):
    digest = hashlib.sha256()
    size = 0
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
        size += len(block)
        if destination is not None:
            destination.write(block)
    return {"size": size, "sha256": digest.hexdigest()}


def check_member(name):
    parts = name.split("/")
    if any(not part or part in (".", "..") or part[-1] in ". " or
           re.search(r'[<>:"\\|?*\x00-\x1f]', part) or
           RESERVED_DEVICE.fullmatch(part.split(".", 1)[0].rstrip()) for part in parts):
        raise BundleError(f"Unsafe Windows archive path: {name!r}")


def unique_paths(names):
    paths = set()
    for name in names:
        check_member(name)
        key = name.casefold()
        if key in paths:
            raise BundleError(f"Duplicate Windows archive path: {name}")
        paths.add(key)
    for name in paths:
        parts = name.split("/")
        if any("/".join(parts[:i]) in paths for i in range(1, len(parts))):
            raise BundleError(f"Windows archive path has a file as a parent: {name}")
    return paths


def check_layout(paths):
    missing = [name for name in REQUIRED_PREFIX if name.casefold() not in paths]
    missing.extend(options[0] for options in RUNTIME_VARIANTS if not any(name in paths for name in options))
    missing.extend(PYTHON_PREFIX + name for name in REQUIRED_PYTHON if (PYTHON_PREFIX + name).casefold() not in paths)
    if not any(re.fullmatch(r"runtime/python/python3\d+\._pth", name) for name in paths):
        missing.append("isolated Python path configuration")
    if not any(re.fullmatch(r"runtime/python/python3\d+\.zip", name) for name in paths):
        missing.append("Python standard library")
    if missing:
        raise BundleError("Incomplete staged bundle: " + ", ".join(missing))


def check_zip_entries(entries):
    for entry in entries:
        kind = stat.S_IFMT(entry.external_attr >> 16)
        if entry.is_dir() or kind not in (0, stat.S_IFREG):
            raise BundleError(f"Expected a regular file in ZIP: {entry.filename!r}")


def check_x64(archive, names):
    for name in names:
        with archive.open(name) as executable:
            header = executable.read(64)
            if len(header) != 64 or not header.startswith(b"MZ"):
                raise BundleError(f"Expected a Windows PE executable: {name}")
            offset = struct.unpack_from("<I", header, 60)[0]
            if not 64 <= offset <= 1024 * 1024:
                raise BundleError(f"Invalid Windows PE header offset: {name}")
            executable.seek(offset)
            if executable.read(6) != b"PE\0\0" + struct.pack("<H", WINDOWS_AMD64):
                raise BundleError(f"Expected a Windows x64 executable: {name}")


def prefix_entries(prefix):
    entries = []
    for path in sorted(prefix.rglob("*")):
        metadata = path.lstat()
        if path.is_symlink() or getattr(metadata, "st_reparse_tag", None) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003):
            raise BundleError(f"Symbolic links and directory junctions cannot be bundled: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise BundleError(f"Expected a regular file below the install prefix: {path}")
        relative = path.relative_to(prefix).as_posix()
        if relative.casefold().startswith(PYTHON_PREFIX) or relative.casefold() == MANIFEST:
            raise BundleError(f"The bundle reserves this install path: {relative}")
        if relative.startswith(("include/", "lib/cmake/", "lib/pkgconfig/")) or path.suffix in (".a", ".lib"):
            continue
        entries.append((relative, path))
    return entries


def assemble(prefix, python_zip, expected_sha256, output):
    prefix = prefix.resolve(strict=True)
    output = output.parent.resolve(strict=True) / output.name
    if not prefix.is_dir() or output.is_relative_to(prefix) or python_zip.resolve(strict=True).is_relative_to(prefix):
        raise BundleError("Use an installed directory with both the Python ZIP and output path outside it.")
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Bundle path already exists: {output}")
    if not re.fullmatch(r"[0-9A-Fa-f]{64}", expected_sha256):
        raise BundleError("Supply the complete published SHA-256 of the Python runtime.")

    entries = prefix_entries(prefix)
    with python_zip.open("rb") as runtime_stream:
        runtime_identity = inventory(runtime_stream)
        if runtime_identity["sha256"] != expected_sha256.lower():
            raise BundleError("The Python runtime ZIP does not match the expected SHA-256.")
        runtime_stream.seek(0)
        with zipfile.ZipFile(runtime_stream) as runtime:
            runtime_entries = runtime.infolist()
            check_zip_entries(runtime_entries)
            if any("/" in entry.filename for entry in runtime_entries):
                raise BundleError("Expected the flat CPython embeddable ZIP layout.")
            paths = unique_paths([name for name, _ in entries] + [PYTHON_PREFIX + item.filename for item in runtime_entries])
            check_layout(paths)
            output_stream = tempfile.NamedTemporaryFile(prefix=".kdenlive-mcp-", suffix=".part", dir=output.parent, delete=False)
            temporary = Path(output_stream.name)
            try:
                with output_stream:
                    with zipfile.ZipFile(output_stream, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as bundle:
                        files = {}
                        for name, source in entries:
                            with source.open("rb") as stream, bundle.open(name, "w", force_zip64=True) as destination:
                                files[name] = inventory(stream, destination)
                        for entry in runtime_entries:
                            name = PYTHON_PREFIX + entry.filename
                            with runtime.open(entry) as source, bundle.open(name, "w") as destination:
                                files[name] = inventory(source, destination)
                        manifest = {"format": 1, "platform": "windows", "architecture": "x86_64",
                                    "pythonArchive": runtime_identity, "files": files}
                        bundle.writestr(MANIFEST, json.dumps(manifest, sort_keys=True, indent=2) + "\n")
                verify(temporary)
                if os.name == "nt":
                    temporary.rename(output)  # Windows rename refuses to replace an existing destination.
                else:
                    os.link(temporary, output)  # POSIX rename would overwrite an existing destination.
            finally:
                temporary.unlink(missing_ok=True)


def archive_file_identity(archive, entry):
    with archive.open(entry) as stream:
        return inventory(stream)


def verify(path):
    with zipfile.ZipFile(path) as bundle:
        entries = bundle.infolist()
        check_zip_entries(entries)
        paths = unique_paths(entry.filename for entry in entries)
        check_layout(paths)
        actual_names = {entry.filename.casefold(): entry.filename for entry in entries}
        if "bin/sdl3.dll" not in paths and b"sdl3.dll" in bundle.read(actual_names["bin/sdl2.dll"]).lower():
            raise BundleError("The SDL2 compatibility library requires bundled SDL3.dll.")
        executables = [actual_names[name.casefold()] for name in REQUIRED_PREFIX if name.endswith(".exe")]
        executables.append(actual_names[PYTHON_PREFIX + "python.exe"])
        check_x64(bundle, executables)
        if MANIFEST not in paths:
            raise BundleError("The MCP bundle manifest is missing.")
        with bundle.open(MANIFEST) as stream:
            manifest = json.load(stream)
        if (not isinstance(manifest, dict) or manifest.get("format") != 1
                or manifest.get("platform") != "windows" or manifest.get("architecture") != "x86_64"):
            raise BundleError("Unrecognized MCP bundle manifest.")
        expected = manifest.get("files")
        if not isinstance(expected, dict) or set(expected) != {entry.filename for entry in entries} - {MANIFEST}:
            raise BundleError("The manifest does not match the archive file list.")
        for entry in entries:
            if entry.filename != MANIFEST and archive_file_identity(bundle, entry) != expected[entry.filename]:
                raise BundleError(f"File does not match its bundle manifest: {entry.filename}")
        return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("assemble", help="Build a new ZIP from an installed Windows prefix")
    create.add_argument("--prefix", type=Path, required=True)
    create.add_argument("--python-archive", type=Path, required=True)
    create.add_argument("--python-sha256", required=True)
    create.add_argument("--output", type=Path, required=True)
    inspect = commands.add_parser("verify", help="Verify an existing ZIP and its file manifest")
    inspect.add_argument("bundle", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "assemble":
            assemble(args.prefix, args.python_archive, args.python_sha256, args.output)
            print(f"Created {args.output}")
        else:
            manifest = verify(args.bundle)
            print(f"Verified {len(manifest['files'])} files in {args.bundle}")
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f"Kdenlive MCP bundle: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
