#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise the Windows package layout without running any bundled executable."""

import hashlib
from pathlib import Path
import runpy
import stat
import struct
import tempfile
import unittest
import zipfile


PACKAGE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging" / "mcp-bundle.py"))


def simulated_pe(machine=0x8664):
    return b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<H", machine)


class BundleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.prefix = self.root / "staged application"
        self.runtime = self.root / "python.zip"
        self.output = self.root / "Kdenlive MCP.zip"
        for name in (*PACKAGE["REQUIRED_PREFIX"], *(options[0] for options in PACKAGE["RUNTIME_VARIANTS"])):
            path = self.prefix / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(simulated_pe() if name.endswith(".exe") else name.encode())
        self.write_runtime()

    def write_runtime(self, extra=(), machine=0x8664):
        with zipfile.ZipFile(self.runtime, "w") as archive:
            for name in (*PACKAGE["REQUIRED_PYTHON"], "python314.zip", "python314._pth"):
                archive.writestr(name, simulated_pe(machine) if name.endswith(".exe") else name.encode())
            for member in extra:
                archive.writestr(member, b"invalid runtime entry")

    def assemble(self, checksum=None, output=None):
        checksum = checksum or hashlib.sha256(self.runtime.read_bytes()).hexdigest()
        PACKAGE["assemble"](self.prefix, self.runtime, checksum, output or self.output)

    def test_assembles_and_verifies_relocatable_layout(self):
        self.assemble()
        manifest = PACKAGE["verify"](self.output)
        launcher = manifest["files"]["bin/kdenlive-mcp-launch.py"]
        self.assertEqual(launcher["sha256"], hashlib.sha256(b"bin/kdenlive-mcp-launch.py").hexdigest())
        self.assertIn("runtime/python/python.exe", manifest["files"])
        self.assertFalse((self.prefix / "runtime").exists())

    def test_missing_runtime_layout_and_wrong_hash_fail_before_output(self):
        with self.assertRaisesRegex(PACKAGE["BundleError"], "SHA-256"):
            self.assemble("0" * 64)
        (self.prefix / "bin/ffprobe.exe").unlink()
        with self.assertRaisesRegex(PACKAGE["BundleError"], "ffprobe"):
            self.assemble()
        self.assertFalse(self.output.exists())

    def test_unsafe_or_case_duplicate_runtime_entries_are_rejected(self):
        for entry in ("../escape", "PYTHON.EXE", "COM1.txt", "C:drive-relative"):
            with self.subTest(entry=entry):
                self.write_runtime((entry,))
                with self.assertRaises(PACKAGE["BundleError"]):
                    self.assemble()
                self.assertFalse(self.output.exists())

    def test_runtime_links_are_refused(self):
        link = zipfile.ZipInfo("alias.exe")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.write_runtime((link,))
        with self.assertRaisesRegex(PACKAGE["BundleError"], "regular file"):
            self.assemble()

    def test_mismatched_runtime_architecture_is_not_published(self):
        self.write_runtime(machine=0xAA64)
        with self.assertRaisesRegex(PACKAGE["BundleError"], "Windows x64"):
            self.assemble()
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob("*.part")), [])

    def test_sdl2_compatibility_library_requires_the_dynamic_sdl3_dependency(self):
        (self.prefix / "bin/SDL2.dll").write_bytes(b"Load SDL3.dll")
        with self.assertRaisesRegex(PACKAGE["BundleError"], "SDL3.dll"):
            self.assemble()
        self.assertFalse(self.output.exists())
        (self.prefix / "bin/SDL3.dll").write_bytes(simulated_pe())
        self.assemble()
        self.assertIn("bin/SDL3.dll", PACKAGE["verify"](self.output)["files"])

    def test_refuses_output_overwrite_or_self_inclusion(self):
        self.output.write_bytes(b"already here")
        with self.assertRaises(FileExistsError):
            self.assemble()
        self.assertEqual(self.output.read_bytes(), b"already here")
        with self.assertRaisesRegex(PACKAGE["BundleError"], "outside"):
            self.assemble(output=self.prefix / "nested.zip")

    def test_verification_detects_modified_file(self):
        self.assemble()
        tampered = self.root / "tampered.zip"
        with zipfile.ZipFile(self.output) as original, zipfile.ZipFile(tampered, "w") as edited:
            for entry in original.infolist():
                content = b"changed" if entry.filename == "bin/kdenlive-mcp.py" else original.read(entry)
                edited.writestr(entry, content)
        with self.assertRaisesRegex(PACKAGE["BundleError"], "kdenlive-mcp.py"):
            PACKAGE["verify"](tampered)


if __name__ == "__main__":
    unittest.main()
