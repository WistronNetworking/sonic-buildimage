# Build SONiC Switch Images

## Description

Following are the instructions on how to build an ONIE compatible
network operating system (NOS) installer image for Wistron network switches.

## Usage

To build SONiC installer image, run the following commands:

```shell
# Enter the source directory
cd sonic-buildimage

# (Optional) Checkout a specific branch. By default, it uses master branch.
git checkout master-mrvl-prestera

# Execute make init once after cloning the repo,
# or after fetching remote repo with submodule updates
time make init

# Execute `apply_patches.sh` for platform specific modifications and issue fixing.
# Usage & options:
# Default: Apply standard patches
./apply_patches.sh
# Enable ZTP workaround patches
./apply_patches.sh -z
# Revert ZTP workaround patches
./apply_patches.sh ZTP=no
# Show help options
./apply_patches.sh -h

# Execute make configure once to configure ASIC
time make configure PLATFORM=marvell-prestera PLATFORM_ARCH=arm64

# Build SONiC image with 3 jobs in parallel.
# Note: You can set this higher, but 3 is a good number for most cases
#       and is well-tested.

time make NOJESSIE=1 NOSTRETCH=1 NOBUSTER=1 NOBULLSEYE=1 SONIC_BUILD_JOBS=8 \
     target/sonic-marvell-prestera-arm64.bin

```

## Accelerated Build on a New x86_64 Server

To cross-build the `marvell-prestera` `arm64` installer on an `x86_64` Linux host
using the isolated x86 acceleration workflow, follow the steps below.
Native `arm64` build servers should continue using the standard `## Usage`
commands above (do **not** run `prepare.sh` on `arm64`).

For architecture details, tuning options, and troubleshooting, see
[README.x86_fast_build.md](README.x86_fast_build.md).

### 1. One-Time x86_64 Host Setup

Reserve at least **120 GB** of free disk space and install prerequisites:

```shell
sudo apt-get update
sudo apt-get install -y \
    docker.io qemu-user-static binfmt-support acl pigz zstd \
    squashfs-tools jq zip rsync curl git python3 make j2cli

sudo usermod -aG docker "$USER"
newgrp docker

# Verify binfmt_misc shows enabled and both F and C flags (e.g., flags: POCF)
cat /proc/sys/fs/binfmt_misc/qemu-aarch64 || true
```

If `qemu-aarch64` is missing `F` or `C` flags, re-register it:

```shell
docker run --rm --privileged multiarch/qemu-user-static --reset -p yes -c yes
cat /proc/sys/fs/binfmt_misc/qemu-aarch64
```

Clone the source checkout and create cache directories:

```shell
SOURCE_DIR="$HOME/sonic-buildimage-202511-x86-source"
git clone -b dev-202511-x86-fast-build \
    git@github.com:WistronNetworking/sonic-buildimage.git "$SOURCE_DIR"

mkdir -p \
    "$HOME/sonic-dpkg-cache-fast/vcache" \
    "$HOME/sonic-ccache-fast" \
    "$HOME/sonic-prebuilt-kernel-202511" \
    "$HOME/sonic-fsroot-cache/apt-archives/partial" \
    "$HOME/sonic-fsroot-cache/pip-wheelhouse" \
    "$HOME/sonic-fsroot-cache/pip-cache" \
    "$HOME/sonic-fsroot-cache/repack-marvell-prestera"
```

Build the native `x86_64` host toolchain under `/opt/sonic-x86-*` (~5 minutes)
and start the `distccd` and `kernel-xbuild` Docker helpers:

```shell
cd "$SOURCE_DIR/tools/x86_fast_build"
./build_x86_tools_v2.sh
./build_x86_j2.sh
./build_x86_go.sh
./build_x86_rust.sh
./build_x86_pip.sh

# If j2cli was not installed via apt, expose the generated j2 wrapper on PATH:
command -v j2 >/dev/null || sudo ln -sfn /opt/sonic-x86-bin/bin/j2 /usr/local/bin/j2

docker build --platform linux/amd64 -t sonic-distccd-bookworm ./distccd-bookworm
docker build --platform linux/amd64 -t sonic-distccd-trixie ./distccd-trixie
docker build --platform linux/amd64 -t sonic-kernel-xbuild ./kernel-xbuild

docker rm -f sonic-distccd-bookworm sonic-distccd-trixie 2>/dev/null || true
docker run -d --name sonic-distccd-bookworm --restart unless-stopped -p 3632:3632 sonic-distccd-bookworm
docker run -d --name sonic-distccd-trixie   --restart unless-stopped -p 3633:3633 sonic-distccd-trixie
```

### 2. Prepare Dedicated Build Checkout, Configure, and Prebuild Kernel

```shell
SOURCE_DIR="$HOME/sonic-buildimage-202511-x86-source"
REPO_DIR="$HOME/sonic-buildimage-202511-fast"

"$SOURCE_DIR/tools/x86_fast_build/prepare.sh" "$REPO_DIR"
cd "$REPO_DIR"
```

Configure `tmpfs` (recommended only on hosts with `>= 96 GiB` RAM) and
`rules/config.user` (on `<= 64 GiB` RAM hosts, skip `tmpfs`, add
`SONIC_FSROOT_TMPFS = 0`, and lower `SONIC_CONFIG_BUILD_JOBS` / `SWSS_BUILD_JOBS`
to `12`–`16`):

```shell
sudo mkdir -p /var/lib/march-fast/docker "$REPO_DIR/dockerfs"
mountpoint -q /var/lib/march-fast/docker || sudo mount -t tmpfs -o size=48G,mode=0755 tmpfs /var/lib/march-fast/docker
mountpoint -q "$REPO_DIR/dockerfs" || sudo mount -t tmpfs -o size=16G,mode=0755 tmpfs "$REPO_DIR/dockerfs"

cat > "$REPO_DIR/rules/config.user" << EOF
SONIC_CONFIG_BUILD_JOBS = 24
SONIC_CONFIG_MAKE_JOBS = 24
SONIC_DPKG_CACHE_METHOD = rwcache
SONIC_DPKG_CACHE_SOURCE = $HOME/sonic-dpkg-cache-fast
SONIC_VERSION_CACHE_METHOD = rwcache
SONIC_VERSION_CACHE_SOURCE = $HOME/sonic-dpkg-cache-fast/vcache
EOF
```

Load matching prebuilt ARM64 slave base images from Docker Hub (optional, saves
~2.5 hours), run `make configure`, and prebuild the Linux kernel (~10 minutes):

```shell
cd "$REPO_DIR"

(
    set -euo pipefail
    registry=docker.io/rjunjun/sonic-x86-fast-build
    for spec in "bookworm b66d3f6bc0b" "trixie 7df9ddf6d73"; do
        read -r distro tag <<< "$spec"
        base="sonic-slave-$distro-march-arm64:$tag"
        tags=$(make -s -f Makefile.work BLDENV="$distro" \
            PLATFORM=marvell-prestera PLATFORM_ARCH=arm64 showtag)
        expected=$(printf '%s\n' "$tags" | awk '/^sonic-slave-/ {tag=$0} END {print tag}')
        if [ "$expected" != "$base" ]; then
            printf '%s base tag is %s; make configure will build it.\n' "$distro" "$expected"
            continue
        fi
        arch=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$base" 2>/dev/null || true)
        if [ "$arch" != linux/arm64 ]; then
            remote="$registry:slave-$distro-arm64-$tag"
            docker pull --platform linux/arm64 "$remote"
            docker tag "$remote" "$base"
        fi
    done
)

# Use </dev/null when scripting so docker run -i does not consume stdin.
# Re-run make configure whenever target/ is removed.
make configure PLATFORM=marvell-prestera PLATFORM_ARCH=arm64 </dev/null

cd "$REPO_DIR/tools/x86_fast_build"
./build_kernel_x86.sh </dev/null
```

### 3. Build, Monitor, and Repack

Run the full build detached with `setsid` so background `dockerd` processes do
not keep SSH sessions open:

```shell
cd "$REPO_DIR"
setsid bash -c '
  target=target/sonic-marvell-prestera-arm64.bin
  make -f Makefile.work BLDENV=bookworm BUILD_LOG_TIMESTAMP=simple EXTRA_DOCKER_TARGETS="${target##*/}" bookworm &&
  make -f Makefile.work BLDENV=trixie BUILD_LOG_TIMESTAMP=simple SONIC_SAVE_REPACK_CACHE=1 "$target"
  echo $? > "$HOME/sonic-build.rc"
' </dev/null >"$HOME/sonic-build.log" 2>&1 &
```

Monitor logs, verify output, or run fast platform repacks (~20 seconds after a
build with `SONIC_SAVE_REPACK_CACHE=1`):

```shell
tail -f "$HOME/sonic-build.log"
cat "$HOME/sonic-build.rc"
sha256sum "$REPO_DIR/target/sonic-marvell-prestera-arm64.bin"

# Rebuild Wistron platform .debs and fast-repack the installer:
"$REPO_DIR/tools/x86_fast_build/fast_repack_platform_bin.sh" --rebuild-platform

# Stop march-fast / dockerfs daemons and release tmpfs after a build:
sudo pkill -9 -f 'march-fast/docker' || true
sudo rm -rf /var/run/march-fast /tmp/d-march-fast
mountpoint -q "$REPO_DIR/dockerfs" && sudo umount -lf "$REPO_DIR/dockerfs"
```
