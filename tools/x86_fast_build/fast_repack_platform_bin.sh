#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/sonic-x86-bin/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_REPO="$HOME/sonic-buildimage-202511-fast"
if [[ -f "$SCRIPT_DIR/../../Makefile.work" ]]; then
    DEFAULT_REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
fi
REPO="${REPO:-$DEFAULT_REPO}"
CACHE_DIR="${CACHE_DIR:-$HOME/sonic-fsroot-cache/repack-marvell-prestera}"
REBUILD_PLATFORM=0
REUSE_SQUASHFS=0
OUTPUT_BIN=""

usage() {
    cat << 'USAGE'
Usage: fast_repack_platform_bin.sh [options] [deb_file ...]

Options:
  --repo <dir>          SONiC buildimage repo (default: parent repo or $HOME/sonic-buildimage-202511-fast)
  --cache <dir>         Repack cache dir (default: $HOME/sonic-fsroot-cache/repack-marvell-prestera)
  --rebuild-platform    Rebuild sonic-platform-wistron .deb packages before repacking
  --reuse-squashfs      Reuse cached fs.squashfs when only lazy platform debs changed
  --out <path>          Output .bin path (default: <repo>/target/sonic-marvell-prestera-arm64.bin)
  -h, --help            Show this help

Positional args:
  deb_file ...          Optional .deb files to inject into image.
                        Defaults to <repo>/target/debs/trixie/sonic-platform-es*.deb
USAGE
}

DEBS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --repo) REPO="$2"; shift 2 ;;
        --cache) CACHE_DIR="$2"; shift 2 ;;
        --rebuild-platform) REBUILD_PLATFORM=1; shift ;;
        --reuse-squashfs) REUSE_SQUASHFS=1; shift ;;
        --out) OUTPUT_BIN="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "Unknown option: $1" >&2; usage; exit 2 ;;
        *) DEBS+=("$1"); shift ;;
    esac
done

START_TS=$(date +%s.%N)

cd "$REPO"

if [[ "$REBUILD_PLATFORM" -eq 1 ]]; then
    echo "[fast-repack] Rebuilding sonic-platform-wistron packages..."
    rm -f target/debs/trixie/sonic-platform-es*.deb
    make BLDENV=trixie -f Makefile.work \
        target/debs/trixie/sonic-platform-es1227-54ts_0.1_arm64.deb
fi

if [[ ! -f "$CACHE_DIR/repack.env" ]]; then
    echo "ERROR: Missing $CACHE_DIR/repack.env. Run a build with SONIC_SAVE_REPACK_CACHE=1 first." >&2
    exit 1
fi

# shellcheck disable=SC1091
source "$CACHE_DIR/repack.env"
if [[ "$CONFIGURED_ARCH" == armhf || "$CONFIGURED_ARCH" == arm64 ]]; then
    unset TARGET_PLATFORM ONIE_IMAGE_PART_SIZE
    if [[ -r "$REPO/platform/${CONFIGURED_PLATFORM}/onie-image-${CONFIGURED_ARCH}.conf" ]]; then
        # shellcheck disable=SC1090
        source "$REPO/platform/${CONFIGURED_PLATFORM}/onie-image-${CONFIGURED_ARCH}.conf"
    elif [[ -r "$REPO/onie-image-${CONFIGURED_ARCH}.conf" ]]; then
        # shellcheck disable=SC1090
        source "$REPO/onie-image-${CONFIGURED_ARCH}.conf"
    fi
fi

if [[ ! -d "$CACHE_DIR/fsroot" || ! -f "$CACHE_DIR/${FILESYSTEM_DOCKERFS:-dockerfs.tar.gz}" ]]; then
    echo "ERROR: Missing repack cache fsroot or dockerfs in $CACHE_DIR." >&2
    exit 1
fi

if [[ -z "$OUTPUT_BIN" ]]; then
    OUTPUT_BIN="$REPO/target/sonic-${TARGET_MACHINE}-${CONFIGURED_ARCH}.bin"
fi
mkdir -p "$(dirname "$OUTPUT_BIN")"

if [[ ${#DEBS[@]} -eq 0 ]]; then
    shopt -s nullglob
    DEBS=(target/debs/trixie/sonic-platform-es*.deb)
    shopt -u nullglob
fi

if [[ ${#DEBS[@]} -eq 0 ]]; then
    echo "ERROR: No .deb files specified or found matching target/debs/trixie/sonic-platform-es*.deb" >&2
    exit 1
fi

LAZY_DEBS=()
ROOTFS_DEBS=()
for d in "${DEBS[@]}"; do
    [[ -f "$d" ]] || { echo "ERROR: Deb not found: $d" >&2; exit 1; }
    base=$(basename "$d")
    if [[ -f "$CACHE_DIR/fsroot/$PLATFORM_DIR/common/$base" ]]; then
        LAZY_DEBS+=("$d")
    else
        ROOTFS_DEBS+=("$d")
    fi
done

echo "[fast-repack] Lazy platform debs (${#LAZY_DEBS[@]}), rootfs debs (${#ROOTFS_DEBS[@]})"

WORKDIR=$(mktemp -d /dev/shm/sonic-fast-repack.XXXXXX)
cleanup() {
    sudo rm -rf "$WORKDIR"
}
trap cleanup EXIT

if [[ ${#ROOTFS_DEBS[@]} -eq 0 ]]; then
    echo "[fast-repack] Using fast path (no QEMU dpkg -i needed)..."
    sudo mkdir -p "$WORKDIR/$PLATFORM_DIR" "$WORKDIR/boot"
    sudo cp -a "$CACHE_DIR/fsroot/$PLATFORM_DIR/." "$WORKDIR/$PLATFORM_DIR/"
    sudo cp -a "$CACHE_DIR/fsroot/boot/." "$WORKDIR/boot/"
    sudo chmod -R go-wx "$WORKDIR/boot"

    for d in "${LAZY_DEBS[@]}"; do
        base=$(basename "$d")
        echo "[fast-repack]   Updating $PLATFORM_DIR/common/$base"
        sudo cp -f "$d" "$WORKDIR/$PLATFORM_DIR/common/$base"
    done

    if [[ "$REUSE_SQUASHFS" -eq 1 && -f "$CACHE_DIR/$FILESYSTEM_SQUASHFS" ]]; then
        echo "[fast-repack] Reusing cached $FILESYSTEM_SQUASHFS..."
        cp -f "$CACHE_DIR/$FILESYSTEM_SQUASHFS" "$WORKDIR/$FILESYSTEM_SQUASHFS"
    else
        echo "[fast-repack] Repacking $FILESYSTEM_SQUASHFS with native 96T mksquashfs..."
        sudo /opt/sonic-x86-bin/bin/mksquashfs "$CACHE_DIR/fsroot" "$WORKDIR/$FILESYSTEM_SQUASHFS" -comp zstd -b 1M -e boot -e var/lib/docker -e "$PLATFORM_DIR"
    fi
else
    echo "[fast-repack] Rootfs deb detected; cloning fsroot to tmpfs & installing via chroot dpkg..."
    sudo mkdir -p "$WORKDIR/fsroot"
    sudo rsync -aHAX "$CACHE_DIR/fsroot/" "$WORKDIR/fsroot/"
    for d in "${LAZY_DEBS[@]}"; do
        base=$(basename "$d")
        sudo cp -f "$d" "$WORKDIR/fsroot/$PLATFORM_DIR/common/$base"
    done
    NEED_DEPMOD=0
    INSTALL_LIST=()
    for d in "${ROOTFS_DEBS[@]}"; do
        base=$(basename "$d")
        sudo cp -f "$d" "$WORKDIR/fsroot/$base"
        INSTALL_LIST+=("/$base")
        if dpkg-deb -c "$d" | grep -q '\.ko'; then
            NEED_DEPMOD=1
        fi
    done
    sudo mount proc "$WORKDIR/fsroot/proc" -t proc 2>/dev/null || true
    sudo LANG=C DEBIAN_FRONTEND=noninteractive chroot "$WORKDIR/fsroot" dpkg --force-unsafe-io -i "${INSTALL_LIST[@]}"
    for b in "${INSTALL_LIST[@]}"; do
        sudo rm -f "$WORKDIR/fsroot$b"
    done
    if [[ "$NEED_DEPMOD" -eq 1 && -n "${kversion:-}" ]]; then
        sudo LANG=C chroot "$WORKDIR/fsroot" depmod -a "$kversion"
    fi
    sudo umount "$WORKDIR/fsroot/proc" 2>/dev/null || sudo umount -l "$WORKDIR/fsroot/proc" 2>/dev/null || true

    sudo mkdir -p "$WORKDIR/$PLATFORM_DIR" "$WORKDIR/boot"
    sudo cp -a "$WORKDIR/fsroot/$PLATFORM_DIR/." "$WORKDIR/$PLATFORM_DIR/"
    sudo cp -a "$WORKDIR/fsroot/boot/." "$WORKDIR/boot/"
    sudo chmod -R go-wx "$WORKDIR/boot"
    sudo /opt/sonic-x86-bin/bin/mksquashfs "$WORKDIR/fsroot" "$WORKDIR/$FILESYSTEM_SQUASHFS" -comp zstd -b 1M -e boot -e var/lib/docker -e "$PLATFORM_DIR"
fi

echo "[fast-repack] Packing platform.tar.gz + $INSTALLER_PAYLOAD (using cached $FILESYSTEM_DOCKERFS)..."
sudo tar -I /opt/sonic-x86-bin/bin/pigz -cf "$WORKDIR/platform.tar.gz" -C "$WORKDIR/$PLATFORM_DIR" .
ln -sf "$CACHE_DIR/$FILESYSTEM_DOCKERFS" "$WORKDIR/$FILESYSTEM_DOCKERFS"

pushd "$WORKDIR" > /dev/null
sudo /opt/sonic-x86-bin/bin/zip -q -n .squashfs:.gz "$WORKDIR/$INSTALLER_PAYLOAD" -r boot/ platform.tar.gz "$FILESYSTEM_SQUASHFS" "$FILESYSTEM_DOCKERFS"
popd > /dev/null

echo "[fast-repack] Building ONIE sharch installer -> $OUTPUT_BIN"
rm -rf ./installer/platforms/ ./installer/platforms_asic
mkdir -p ./installer/platforms/
for VENDOR in $(ls ./device); do
    for PLATFORM in $(ls "./device/$VENDOR" | grep "^${TARGET_PLATFORM}"); do
        if [[ -f "./device/$VENDOR/$PLATFORM/installer.conf" ]]; then
            cp "./device/$VENDOR/$PLATFORM/installer.conf" "./installer/platforms/$PLATFORM"
        fi
    done
done

: > ./installer/platforms_asic
for d in $(find -L ./device -maxdepth 2 -mindepth 2 -type d); do
    if [[ -f "$d/platform_asic" ]]; then
        if [[ "$TARGET_MACHINE" = "generic" ]] || grep -Fxq "$TARGET_MACHINE" "$d/platform_asic"; then
            echo "${d##*/}" >> ./installer/platforms_asic
        fi
    fi
done

platform_conf_file="platform/$TARGET_MACHINE/platform_${CONFIGURED_ARCH}.conf"
if [[ ! -f "$platform_conf_file" ]]; then
    platform_conf_file="platform/$TARGET_MACHINE/platform.conf"
fi

export SECURE_UPGRADE_MODE="${SECURE_UPGRADE_MODE:-no_sign}"
export SECURE_UPGRADE_DEV_SIGNING_KEY="${SECURE_UPGRADE_DEV_SIGNING_KEY:-}"
export SECURE_UPGRADE_SIGNING_CERT="${SECURE_UPGRADE_SIGNING_CERT:-}"
export ENABLE_FIPS="${ENABLE_FIPS:-n}"
export EXTRA_CMDLINE_LINUX="${EXTRA_CMDLINE_LINUX:-}"

sudo rm -f "$OUTPUT_BIN"
./onie-mk-demo.sh "$CONFIGURED_ARCH" "$TARGET_MACHINE" "${TARGET_PLATFORM}-${TARGET_MACHINE}-${ONIEIMAGE_VERSION}" \
    installer "$platform_conf_file" "$OUTPUT_BIN" OS "$SONIC_IMAGE_VERSION" "$ONIE_IMAGE_PART_SIZE" \
    "$WORKDIR/$INSTALLER_PAYLOAD" "$SECURE_UPGRADE_SIGNING_CERT" "$SECURE_UPGRADE_DEV_SIGNING_KEY"

END_TS=$(date +%s.%N)
ELAPSED=$(awk -v s="$START_TS" -v e="$END_TS" 'BEGIN { printf "%.2f", e - s }')
echo "[fast-repack] Done in ${ELAPSED}s"
ls -lh "$OUTPUT_BIN"
sha256sum "$OUTPUT_BIN"
