#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Kdenlive MCP contributors
# SPDX-License-Identifier: GPL-3.0-or-later

set -euo pipefail

if [[ ${MSYSTEM:-} != UCRT64 || $# != 2 ]]; then
    printf '%s\n' 'Run in MSYS2 UCRT64: bash build-gavl.sh <downloads-directory> <new-build-directory>' >&2
    exit 2
fi

patch_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
downloads=$(cd -- "$1" && pwd -P)
(
    cd -- "$downloads"
    sha256sum --check --strict <<'EOF'
51aaac41391a915bd9bad07710957424b046410a276e7deaff24a870929d33ce  gavl-1.4.0.tar.gz
5d4b74dd6caa0d8c87945820785bc63918d2b74edaba07a4b1c566c9e544e976  0001-gavl-1.4.0-fix-64-bit-compilation.patch
091f2990f75ddb212752b8ed5e0ab509dd6292e2593411ca387a44fc7ec9ece3  0002-gavl-1.4.0-fix-shared-dll-installation.patch
ff1f349d891d64859f9de1458a3374db6021fa86e4c5c9cf0838a7189c79043d  0003-missing-include.patch
EOF
)

mkdir -- "$2"
cd -- "$2"
tar -xf "$downloads/gavl-1.4.0.tar.gz"
(
    cd gavl-1.4.0
    patch -Np1 -i "$downloads/0001-gavl-1.4.0-fix-64-bit-compilation.patch"
    patch -Np1 -i "$downloads/0002-gavl-1.4.0-fix-shared-dll-installation.patch"
    patch -Np1 -i "$downloads/0003-missing-include.patch"
    patch -Np1 -i "$patch_dir/gavl-use-crt-memcpy-win64.patch"
    autoreconf -fiv
)

mkdir build
cd build
../gavl-1.4.0/configure --prefix="$MINGW_PREFIX" --build="$MINGW_CHOST" --host="$MINGW_CHOST" \
    --with-cpuflags=none --enable-static --enable-shared --without-doxygen
make -j "${GAVL_JOBS:-4}"
test -f gavl/.libs/libgavl-1.dll
printf 'Built %s/gavl/.libs/libgavl-1.dll\n' "$(pwd -P)"
