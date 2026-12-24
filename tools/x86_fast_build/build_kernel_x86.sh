#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_REPO="$HOME/sonic-buildimage-202511-fast"
if [[ -f "$SCRIPT_DIR/../../Makefile.work" ]]; then
    DEFAULT_REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
fi
REPO_DIR="${REPO_DIR:-$DEFAULT_REPO}"
SRC_KERNEL="${SRC_KERNEL:-$REPO_DIR/src/sonic-linux-kernel}"
OUT_DIR="${OUT_DIR:-$HOME/sonic-prebuilt-kernel-202511}"
NPROC="$(nproc)"
DEFAULT_JOBS="$(( NPROC > 48 ? 48 : NPROC ))"
KERNEL_JOBS="${KERNEL_JOBS:-$DEFAULT_JOBS}"

mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR"/*.deb "$OUT_DIR"/*.changes "$OUT_DIR"/*.buildinfo 2>/dev/null || true

docker run --rm --platform linux/amd64 \
  -v "$SRC_KERNEL:/sonic_kernel:ro" \
  -v "$OUT_DIR:/prebuilt_kernel:rw" \
  sonic-kernel-xbuild bash -eux -c "
    rm -rf /tmp/kernel-build
    cp -a /sonic_kernel /tmp/kernel-build
    cd /tmp/kernel-build
    # Remove submodule .git pointer so dpkg-source/git tools do not fail on broken relative gitdir
    rm -f .git
    time make \\
      CROSS_BUILD_ENVIRON=y \\
      CONFIGURED_ARCH=arm64 \\
      CONFIGURED_PLATFORM=marvell-prestera \\
      SONIC_CONFIG_MAKE_JOBS=$KERNEL_JOBS \\
      DEST=/prebuilt_kernel \\
      /prebuilt_kernel/linux-headers-6.12.41+deb13-common-sonic_6.12.41-1_all.deb
    ls -lh /prebuilt_kernel
  "
