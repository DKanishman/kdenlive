# Package Kdenlive

## Overview

Package Type     | OS      | Script Location
---------------- | ------- | ----------------------------------------
Appimage         | Linux   | [Craft Blueprints Repository][craft]
Flatpak          | Linux   | [Flathub Repository][flatpak]
Nightly Flatpak  | Linux   | [../packaging/flatpak][nightly-flatpak]
Snap             | Linux   | [KDE Snapcraft Repository][snap]
exe              | Windows | [Craft Blueprints Repository][craft]
dmg              | macOS   | [Craft Blueprints Repository][craft]

## How to package

* For **Flatpak** you can find instructions in the README.md file of the [nightly script folder][nightly-flatpak].

* For **Snap** there is a [KDE guide][snap-kde-guide] with instructions.

* For **Craft** based packing the command is `craft --package kdenlive`. For further instructions see https://community.kde.org/Craft.

### Portable Windows MCP bundle

Build and install Kdenlive and the [pinned patched MLT](../packaging/patches/README.md) into a dedicated prefix, using the same MSYS2 UCRT64 compiler and libraries for both. Configure MLT with `WINDOWS_DEPLOY=OFF`. Configure Kdenlive with `Mlt7_DIR` pointing to that installed MLT and with `KDENLIVE_WINDOWS_MCP_PREVIEW=ON`, `KDE_INSTALL_BINDIR=bin`, `KDE_INSTALL_LIBDIR=lib`, `KDE_INSTALL_QMLDIR=bin/qml` and `KDE_INSTALL_PLUGINDIR=bin/plugins`. The preview option selects separate Kdenlive settings, app-data, cache and add-on download paths alongside stock Kdenlive. Use a fresh staging prefix for the preview. The MSYS2 packages for the full selected plugin set include Aspell, Hunspell, libvoikko, GAVL and OpenCV.

Build the editor, renderer and thumbnail plug-in before installing Kdenlive into the prefix that already contains MLT.

```text
cmake --build <editor-build> --target kdenlive kdenlive_render mltpreview
cmake --install <editor-build>
```

Build the patched Windows GAVL DLL before staging the SDK's Frei0r effects. Place the GAVL 1.4.0 source archive and the three MSYS2 compatibility patches from the package recipe in a downloads directory. The build script checks their pinned SHA-256 values and builds in a new directory. It uses Bash, patch, make and the Autotools in the UCRT64 shell. [MSYS2 GAVL package recipe](https://github.com/msys2/MINGW-packages/tree/master/mingw-w64-gavl)

```text
bash packaging/windows/build-gavl.sh <downloads-directory> <new-gavl-build-directory>
```

Stage the Qt and KDE runtime and package the prefix with the official CPython Windows embeddable ZIP for the same architecture. Use the SHA-256 published on its [Python release page](https://www.python.org/downloads/windows/).

```text
cmake -DPREFIX=<install-prefix> -DMSYS2_UCRT64=<ucrt64-prefix> -DGAVL_DLL=<new-gavl-build-directory>/build/gavl/.libs/libgavl-1.dll -P packaging/stage-mcp-windows.cmake
python -B packaging/mcp-bundle.py assemble --prefix <install-prefix> --python-archive <python-embed.zip> --python-sha256 <published-sha256> --output <new-bundle.zip>
python -B packaging/mcp-bundle.py verify <new-bundle.zip>
```

Staging scans native DLL imports and installs the selected SDK runtime into the dedicated prefix. Bundle verification checks the archive layout and each file's size and SHA-256. These steps can run in a terminal without starting the editor. A portable bundle still needs clean-machine installation and live client verification before distribution. Release signing and third-party redistribution checks apply to published builds.

Run the smoke check with Python 3.11 or newer. It verifies the ZIP, relocates it into a temporary directory with spaces and runs the bundled Python with a temporary user profile. The launcher-only check includes a Unicode installation path. The media check exercises the complete filter catalog and compares two decoded synthetic H.264 clips to confirm RGB Parade changes the output. Both emit a JSON receipt and leave Kdenlive closed.

```text
python -I -B packaging/mcp-windows-smoke.py <new-bundle.zip> --work-dir <existing-work-directory>
python -I -B packaging/mcp-windows-smoke.py <new-bundle.zip> --work-dir <existing-work-directory> --media
```

In a verified installed prefix, the bundled runtime can produce client configuration and check expected binary paths without launching the editor.

```powershell
& '.\runtime\python\python.exe' -B '.\bin\kdenlive-mcp-launch.py' doctor
& '.\runtime\python\python.exe' -B '.\bin\kdenlive-mcp-launch.py' config --client codex
& '.\runtime\python\python.exe' -B '.\bin\kdenlive-mcp-launch.py' config --client antigravity
```

The launcher defaults to read-only access and attach-only operation. When generating configuration, select `--access edit` for typed edits and include `--file-root <project-folder>` for directly selected files. Repeat the root option for additional approved folders. Include `--start-editor` only when the client should be allowed to start the co-installed editor. Copy or import the generated entry into the client to enable it. To run only console tests from a configured editor build, use `ctest --test-dir <editor-build> -L mcp-headless --output-on-failure`.

### PPA

⚠️ With the switch to Qt6 it has become almost impossible for us to maintain the PPA with the latest version of Kdenlive, hence we do not officially support it anymore.

#### Permissions

You need to be in the kdenlive team on launchpad so you can push into git clones hosted there, to update the code

#### Repositories

The source code repositories of Kdenlive and MLT are mirrors of the original repositories and get updated automatically. You can not push to these repositories manually.

For translations and packaging data there are `*-packaging` repositories:


| Software | Command to clone repositories                                                   |
| -------- | ------------------------------------------------------------------------------- |
| MLT      | `git clone git+ssh://$USER@git.launchpad.net/~kdenlive/+git/mlt-packaging`      |
| Kdenlive | `git clone git+ssh://$USER@git.launchpad.net/~kdenlive/+git/kdenlive-packaging` |

Replace `$USER` by your Launchpad username.

#### Packaging data

The `*-packaging` repositores on Launchpad host a `debian` branch with the packaging data (from debian/ubuntu + few adjustments from Vincent)

* package metadata (like build or runtime dependencies) are in `debian/control` file
* build instructions are in `debian/rules` (highly automated)
* install instructions into sub-packages are in `debian/*.install`

##### Modify packaging data

It is recommended to test your packaging before pushing to builders with a command like `debuild -us -uc`

#### Trigger build

"master" builds are automatic every night; "stable" builds are triggered manually:

| Software | Url                                                          |
| -------- | ------------------------------------------------------------ |
| MLT      | https://code.launchpad.net/~kdenlive/+recipe/mlt-release     |
| Kdenlive | https://code.launchpad.net/~kdenlive/+recipe/kdenlive-stable |

1. Scroll down to "Recipe content"
2. Update the deb-version number
3. Update the branch or tag you want to load on the 2nd line
4. That's it for the base operation!

[flatpak]: https://github.com/flathub/org.kde.kdenlive
[nightly-flatpak]: ../packaging/flatpak
[snap]: https://invent.kde.org/packaging/snapcraft-kde-applications/-/tree/Neon/release/kdenlive
[snap-kde-guide]: https://community.kde.org/Guidelines_and_HOWTOs/Snap
[craft]: https://invent.kde.org/packaging/craft-blueprints-kde/-/blob/master/kde/kdemultimedia/kdenlive
[kde-release-tars]: https://download.kde.org/stable/release-service
