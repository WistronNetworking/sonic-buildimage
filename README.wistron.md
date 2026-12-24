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

---

## Accelerated Build on a New `x86_64` Server

> This section describes how to deploy and run the **Phase 2 – Phase 2.7**
> accelerated SONiC 202511 cross-architecture build (`PLATFORM=marvell-prestera`,
> `PLATFORM_ARCH=arm64`, Wistron ES1227 / ES2227) on any new **`x86_64` Linux
> server** using `tools/x86_fast_build/`.
>
> - For general SONiC build documentation, see
>   [README.arm64_build_on_amd64.md](README.arm64_build_on_amd64.md) and
>   [README.buildsystem.md](README.buildsystem.md).
> - On `x86_64` hosts, start with `tools/x86_fast_build/prepare.sh`, which
>   creates an isolated build checkout. Native `arm64` build servers should
>   continue using the standard `## Usage` commands above (`make init`,
>   `./apply_patches.sh`, `make configure`, and `make`) in an unprepared
>   checkout.

### 1. Acceleration Architecture & Benchmarks

Building `arm64` SONiC on an `x86_64` host under QEMU user-mode emulation is
normally bottlenecked by single-threaded QEMU translation across C/C++
compilation, `autoconf`/shell tools, Go/Rust toolchains, `dpkg-deb` `xz`
compression, and chroot `pip3`/`apt`/`update-initramfs`. This workflow eliminates
most QEMU overhead in layers:

| Phase | Key Mechanisms | Measured Results (vs. Baseline) |
|---|---|---|
| **Phase 2** | CPU `performance` governor, `tmpfs` Docker data-root/`dockerfs`, `distccd` (GCC 12/14) + `ccache`, `PREBUILT_KERNEL_DIR` native `x86_64` kernel cross-build, `rwcache` | Kernel build **`10m 05.76s`**; `libnl3` `16m 59s` → `7m 05s`; `frr` `1h 03m` → `30m 11s` |
| **Phase 2.5** | Static musl `x86_64` GNU CLI tools (`grep/sed/awk/m4/make/tar/git/file/patch/find`), `dpkg-deb -Zgzip -z1`, native `x86_64` Go & Rust cross-compilers | `sonic-supervisord-utilities-rs` `18m 18s` → **`1m 35s` (11.6×)**; `sonic-gnmi` `11m 08s` → **`5m 32s` (2.0×)**; `sonic-device-data` `1h 28m 32s` → **`40m 56s` (2.16×)** |
| **Phase 2.6** | `sudoers` `secure_path`, `fsroot` on `tmpfs`, persistent `apt-archives`/`pip-wheelhouse` caches, 6-way parallel `docker-x86 load`, native `x86_64` `j2`, dev fast repack script | Stage 2 `.bin`: `37m 58s` → **`30m 08s`**; **dev fast repack `17.6s – 21.2s` (>100×)** |
| **Phase 2.7** | `sonic-host-pip` (host Python 3.13 installing aarch64/pure-py wheels into `fsroot`), batched `apt-get install`/`apt-mark`, warm wheelhouse skipping `-dev`, deferred single `update-initramfs` + native `zstd` squashfs compression | Stage 2 `.bin`: `30m 08s` → **`14m 56s` (2.54× overall vs. Phase 2)** |

### 2. Hardware & Memory Sizing

- **CPU**: `>= 32` `x86_64` threads recommended (Xeon / EPYC; high core counts
  accelerate `distccd`, kernel cross-compilation, and `pigz`/`mksquashfs`).
- **OS**: Ubuntu 22.04 / 24.04 LTS or Debian 12 / 13 (`x86_64`) with `sudo`
  privileges and Docker.
- **Disk space**: Reserve at least **120 GB** free (repo + Docker images +
  DPKG/ccache/fsroot caches + `target/`).

#### Memory & `tmpfs` Tiering

| Host RAM | `march-fast` Docker `tmpfs` | `dockerfs` `tmpfs` | `fsroot` `tmpfs` (`SONIC_FSROOT_TMPFS`) | `SONIC_CONFIG_BUILD_JOBS` / `MAKE_JOBS` |
|---|---:|---:|:---:|:---:|
| **>= 96 GiB (Recommended)** | `48G` | `16G` | `1` (default, mounts `16G tmpfs`) | `24` / `24` (tune as needed) |
| **64 GiB** | `32G` (use SSD if full) | `12G` | `0` (use NVMe SSD) | `12 – 16` / `16` |
| **<= 32 GiB** | Do not mount `tmpfs` (use SSD) | Do not mount `tmpfs` | `0` (required to avoid OOM) | `4 – 8` / `8 – 16` |

### 3. One-Time `x86_64` Host Prerequisites

#### 3.1 Install Base Packages and Register `qemu-aarch64` (`binfmt_misc`)

```shell
sudo apt-get update
sudo apt-get install -y \
    docker.io qemu-user qemu-user-binfmt acl pigz zstd \
    squashfs-tools jq zip rsync curl git python3 make j2cli

# Add current user to the docker group (re-login or run `newgrp docker` afterward)
sudo usermod -aG docker "$USER"

# qemu-user-binfmt registers qemu-aarch64 without the C (preserve credentials)
# flag. The build needs both F and C, so add a local override with flags OPCF.
sed -E 's/:[A-Z]*$/:OPCF/' /usr/lib/binfmt.d/qemu-aarch64.conf \
    | sudo tee /etc/binfmt.d/qemu-aarch64.conf
sudo systemctl restart systemd-binfmt

# Verify binfmt_misc: both F (fix binary) and C (preserve credentials) flags must be set
cat /proc/sys/fs/binfmt_misc/qemu-aarch64
```

Confirm the output includes `enabled`, `interpreter /usr/bin/qemu-aarch64`, and
`flags:` containing both **`F`** and **`C`** (for example, `flags: POCF`).

> **Do not** run `docker run --rm --privileged multiarch/qemu-user-static --reset`.
> It replaces the host registration with qemu 7.2.0 (January 2023, no longer
> maintained). That binary is a static non-PIE build and segfaults on hosts with
> ASLR, which shows up as `gcc: internal compiler error: Segmentation fault`.
> See [#107](https://github.com/WistronNetworking/sonic-buildimage/pull/107).

#### 3.2 Lock CPU Governor to `performance` (Recommended)

High-core Xeon/EPYC CPUs running under powersave governors throttle
single-threaded QEMU execution. Locking `performance` stabilizes build times:

```shell
sudo tee /etc/systemd/system/cpu-performance.service > /dev/null << 'EOF'
[Unit]
Description=Set CPU governor and EPP to performance
After=multi-user.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/bash -c 'for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference; do [ -w "$f" ] && echo performance > "$f"; done'

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now cpu-performance.service
```

#### 3.3 Clone Source Repository and Create Cache Directories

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

### 4. Deploy Native `x86_64` Host Toolchain (`/opt/sonic-x86-*`, ~2.46 GB)

The host toolchain under `/opt/sonic-x86-*` is automatically bind-mounted `:ro`
into slave containers by `Makefile.work`.

#### Option A: Build from Scratch via Repository Scripts (~5 minutes)

```shell
cd "$SOURCE_DIR/tools/x86_fast_build"

# 1. Static GNU CLI, compression, squashfs, docker-x86, jq, zip, dpkg-deb wrapper, and sudoers-x86-path
./build_x86_tools_v2.sh

# 2. Native Jinja2 CLI (/opt/sonic-x86-j2 and /opt/sonic-x86-bin/bin/j2)
./build_x86_j2.sh

# 3. Native Go 1.19.8 (Bookworm) and 1.24.4 (Trixie) + trampoline (/opt/sonic-x86-go-*)
./build_x86_go.sh

# 4. Native Rust 1.86.0 + aarch64 sysroot + libclang (/opt/sonic-x86-rust)
./build_x86_rust.sh

# 5. Native Python 3.13 + sonic_host_pip.py (/opt/sonic-x86-pip and /opt/sonic-x86-bin/bin/sonic-host-pip)
./build_x86_pip.sh

# If j2cli was not installed via apt, expose the generated j2 wrapper on PATH:
command -v j2 >/dev/null || sudo ln -sfn /opt/sonic-x86-bin/bin/j2 /usr/local/bin/j2
```

> `build_x86_tools_v2.sh` creates `/opt/sonic-x86-bin/etc/sudoers-x86-path` with
> `root:root` `0440` permissions automatically.

#### Option B: Copy Bundle from an Existing Host (~1 minute)

```shell
# 1. Pack on a configured source host (e.g., samurai):
sudo tar -I pigz -cf /tmp/sonic-x86-bundle.tar.gz -C / \
    opt/sonic-x86-bin \
    opt/sonic-x86-go-bookworm \
    opt/sonic-x86-go-trixie \
    opt/sonic-x86-j2 \
    opt/sonic-x86-pip \
    opt/sonic-x86-rust

# 2. Unpack on the new target host:
sudo tar -I pigz -xf /tmp/sonic-x86-bundle.tar.gz -C /
```

#### Verify `/opt/sonic-x86-*` Toolchain

```shell
file /opt/sonic-x86-bin/libexec/tar /opt/sonic-x86-bin/libexec/zstd /opt/sonic-x86-bin/libexec/docker-x86
/opt/sonic-x86-bin/bin/zstd --version
/opt/sonic-x86-bin/bin/j2 --version || true
/opt/sonic-x86-bin/bin/sonic-host-pip --help || true
/opt/sonic-x86-go-trixie/bin/go version
/opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin/rustc --version
ls -l /opt/sonic-x86-bin/etc/sudoers-x86-path
```

### 5. Build and Start Persistent `distccd` Cross-Compile Containers

Bookworm (GCC 12) and Trixie (GCC 14) slaves connect to dedicated ports (`3632`
and `3633`):

```shell
cd "$SOURCE_DIR/tools/x86_fast_build"

docker build --platform linux/amd64 -t sonic-distccd-bookworm ./distccd-bookworm
docker build --platform linux/amd64 -t sonic-distccd-trixie ./distccd-trixie

docker rm -f sonic-distccd-bookworm sonic-distccd-trixie 2>/dev/null || true
docker run -d --name sonic-distccd-bookworm --restart unless-stopped -p 3632:3632 sonic-distccd-bookworm
docker run -d --name sonic-distccd-trixie   --restart unless-stopped -p 3633:3633 sonic-distccd-trixie

# Confirm both containers are Up and listening
docker ps --filter "name=sonic-distccd"
ss -tlnp | grep -E '3632|3633'
```

### 6. Prepare Checkout, Configure, and Prebuild Kernel

#### 6.1 Prepare Isolated Build Checkout (`prepare.sh`)

Ensure Docker, `make`, `j2`, and the `/opt/sonic-x86-*` tools from Section 4 are
installed first. Always target a dedicated build path and keep `SOURCE_DIR`
clean for pulling branch updates:

```shell
SOURCE_DIR="$HOME/sonic-buildimage-202511-x86-source"
REPO_DIR="$HOME/sonic-buildimage-202511-fast"

# When updating to newer upstream commits, pull SOURCE_DIR and choose a new REPO_DIR
git -C "$SOURCE_DIR" pull --ff-only
"$SOURCE_DIR/tools/x86_fast_build/prepare.sh" "$REPO_DIR"
cd "$REPO_DIR"
```

`prepare.sh` creates an independent clone from the source Git commit, applies the
x86 build and packaging patches locally, initializes public submodules, restores
12 Wistron submodule commits, applies package patches, and records local build
commits so package caches recognize the committed sources. Re-running the same
command safely resumes after transient errors.

The Marvell SAI patch enables parallel `syncd` and `swss` compilation for
non-RPC Bookworm ARM64 QEMU builds; native ARM servers continue using the
standard `202511` SAI package rules.

#### Mount `tmpfs` (Optional, `>= 96 GiB` RAM Only)

```shell
sudo mkdir -p /var/lib/march-fast/docker "$REPO_DIR/dockerfs"
mountpoint -q /var/lib/march-fast/docker || sudo mount -t tmpfs -o size=48G,mode=0755 tmpfs /var/lib/march-fast/docker
mountpoint -q "$REPO_DIR/dockerfs" || sudo mount -t tmpfs -o size=16G,mode=0755 tmpfs "$REPO_DIR/dockerfs"
```

Re-mount `tmpfs` after host reboots, or skip this step when using SSD for the
Docker data-root.

#### Pull Prebuilt ARM64 Build Slaves from Docker Hub (Optional, Saves ~2.5 Hours)

Docker Hub hosts prebuilt Bookworm and Trixie slave base images. Run `showtag`
with the same flags as `make configure`; only matching tags are pulled and
re-tagged locally. See
[Docker Hub image tags](https://hub.docker.com/r/rjunjun/sonic-x86-fast-build/tags).

```shell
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

# Use </dev/null in scripts so docker run -i does not consume stdin.
# Re-run make configure whenever target/ is removed.
make configure PLATFORM=marvell-prestera PLATFORM_ARCH=arm64 </dev/null
```

If overriding `DEFAULT_CONTAINER_REGISTRY` or APT sources, pass identical
settings to both `showtag` and `make configure`.

#### 6.2 Create `rules/config.user`

```shell
cat > "$REPO_DIR/rules/config.user" << EOF
SONIC_CONFIG_BUILD_JOBS = 24
SONIC_CONFIG_MAKE_JOBS = 24
SONIC_DPKG_CACHE_METHOD = rwcache
SONIC_DPKG_CACHE_SOURCE = $HOME/sonic-dpkg-cache-fast
SONIC_VERSION_CACHE_METHOD = rwcache
SONIC_VERSION_CACHE_SOURCE = $HOME/sonic-dpkg-cache-fast/vcache
EOF
```

`swss` defaults to `32` make jobs on `x86_64` hosts (`2` on ARM hosts). Inspect
`nproc` and `free -h` first; on `<= 64 GiB` RAM hosts, add
`SONIC_FSROOT_TMPFS = 0`, lower `SONIC_CONFIG_BUILD_JOBS` /
`SONIC_CONFIG_MAKE_JOBS` to `12`–`16`, and set:

```makefile
SWSS_BUILD_JOBS = 16
```

`SWSS_BUILD_JOBS` can also be overridden on the `make -f Makefile.work` command
line. Check `target/debs/bookworm/swss_1.0.0_arm64.deb.log` for `CACHE::LOADED`
or the `make -j` invocation.

#### 6.3 Prebuild Linux Kernel 6.12.41 (Optional, Saves ~2–4 Hours)

```shell
cd "$REPO_DIR/tools/x86_fast_build"
docker build --platform linux/amd64 -t sonic-kernel-xbuild ./kernel-xbuild
./build_kernel_x86.sh </dev/null
# Outputs 4 kernel .deb packages to $HOME/sonic-prebuilt-kernel-202511/
# Makefile.work automatically enables PREBUILT_KERNEL_DIR when .deb files are present
```

To build the kernel inside the standard slave container instead, keep
`$HOME/sonic-prebuilt-kernel-202511` empty (or pass `SONIC_PREBUILT_KERNEL_DIR=`).

### 7. Daily Build & Repack Commands

#### 7.1 Full Installer Build (Detached with `setsid` for SSH Safety)

```shell
cd "$REPO_DIR"
setsid bash -c '
  target=target/sonic-marvell-prestera-arm64.bin
  make -f Makefile.work BLDENV=bookworm BUILD_LOG_TIMESTAMP=simple EXTRA_DOCKER_TARGETS="${target##*/}" bookworm &&
  make -f Makefile.work BLDENV=trixie BUILD_LOG_TIMESTAMP=simple SONIC_SAVE_REPACK_CACHE=1 "$target"
  echo $? > "$HOME/sonic-build.rc"
' </dev/null >"$HOME/sonic-build.log" 2>&1 &
```

- `SONIC_SAVE_REPACK_CACHE=1` saves `fsroot/` + `dockerfs.tar.gz` + `fs.squashfs`
  + `repack.env` into `$HOME/sonic-fsroot-cache/repack-marvell-prestera/` (~2.5 GB
  with `fsroot/`) for ~20-second platform repacks.
- Monitor progress with `tail -f "$HOME/sonic-build.log"` or
  `tail -f "$REPO_DIR/target/sonic-marvell-prestera-arm64.bin.log"`, and check
  `cat "$HOME/sonic-build.rc"` (`0`) plus `sha256sum "$REPO_DIR/target/sonic-marvell-prestera-arm64.bin"`.

#### 7.2 Incremental `.deb` / Docker `.gz` Rebuild

```shell
# Rebuild a single Wistron platform .deb (add SONIC_DPKG_CACHE_METHOD=none to bypass cache)
make BLDENV=trixie -f Makefile.work \
    target/debs/trixie/sonic-platform-es1227-54ts_0.1_arm64.deb

# Rebuild a single Bookworm Docker image
make -f Makefile.work target/docker-orchagent.gz
```

#### 7.3 Repack `.bin` Only (~15–22 Minutes)

```shell
rm -f target/sonic-marvell-prestera-arm64.bin
make BLDENV=trixie -f Makefile.work BUILD_LOG_TIMESTAMP=simple target/sonic-marvell-prestera-arm64.bin
```

#### 7.4 Dev Fast Repack (~20 Seconds, After `SONIC_SAVE_REPACK_CACHE=1` Build)

```shell
REPACK="$REPO_DIR/tools/x86_fast_build/fast_repack_platform_bin.sh"

# Option 1: Inject rebuilt platform .debs and recompress fs.squashfs + sharch (~21s)
"$REPACK"

# Option 2: Rebuild all 5 Wistron platform .debs and fast-repack
"$REPACK" --rebuild-platform

# Option 3: Reuse cached fs.squashfs and update lazy platform .debs only (~18-20s)
"$REPACK" --reuse-squashfs

# Option 4: Inject specific .deb files to a custom output path
"$REPACK" --out /tmp/sonic-dev-test.bin target/debs/trixie/sonic-platform-es1227-54ts_0.1_arm64.deb
```

#### 7.5 `x86_64` Checkout Build Variables

`Makefile.work` supports overriding the defaults below via environment or
`make` arguments:

| Variable | Default | Description |
|---|---|---|
| `SONIC_X86_ACCEL` | `1` | Set to `0` to disable optional host tools/cache mounts while keeping x86 build/packaging rules |
| `SONIC_FSROOT_TMPFS` | `1` | Set to `0` to write `./fsroot-marvell-prestera` on disk (for low-RAM hosts) |
| `SONIC_FAST_DEB_COMPRESS` | `1` | Set to `0` to restore standard `.deb` `xz` compression (smallest `.deb` size for release handoff) |
| `SONIC_CCACHE_DIR` | `$HOME/sonic-ccache-fast` | Persistent `ccache` directory |
| `SONIC_PREBUILT_KERNEL_DIR` | `$HOME/sonic-prebuilt-kernel-202511` | Prebuilt kernel `.deb` directory |
| `SONIC_FSROOT_CACHE_DIR` | `$HOME/sonic-fsroot-cache` | Stage 2 `apt` / `pip-wheelhouse` / `repack` cache directory |
| `SONIC_SUDOERS_X86_PATH` | `/opt/sonic-x86-bin/etc/sudoers-x86-path` (or `~/sonic-phase2-infra/sudoers-x86-path`) | In-container `sudo` PATH rule file (`root:root` `0440`) |

### 8. Troubleshooting

1. **Build fails immediately with `DOCKER_MULTIARCH_CHECK` / `binfmt_misc` error**:
   Verify `cat /proc/sys/fs/binfmt_misc/qemu-aarch64` shows
   `interpreter /usr/bin/qemu-aarch64` and flags with both `F` and `C`. If not,
   repeat the registration in Section 3.1. Do not use
   `multiarch/qemu-user-static --reset` (see Section 3.1).
2. **SSH or terminal hangs after `make` finishes**:
   Background `march-fast` / `d-march-fast` `dockerd` inherited stdout/stderr.
   Use `setsid ... </dev/null >log 2>&1 &` (Section 7.1), or inspect
   `ps -ef | grep -E 'march-fast|d-march-fast'`.
3. **`No space left on device` in `/var/lib/march-fast/docker` or `./fsroot-marvell-prestera`**:
   Resize `tmpfs` live if host RAM permits (`sudo mount -o remount,size=64G /var/lib/march-fast/docker`),
   or set `SONIC_FSROOT_TMPFS=0` and move `march-fast` back to SSD.
4. **`pip3` cache permission warnings in chroot**:
   `build_debian.sh` (`mount_fsroot_caches`) automatically runs
   `chown -R 0:0 /fsroot_cache/*`. To clear cached wheels and APT packages for
   a cold Stage 2 run:
   `sudo rm -rf "$HOME/sonic-fsroot-cache/pip-wheelhouse"/*.whl "$HOME/sonic-fsroot-cache/apt-archives"/*.deb`
5. **Reset `march-fast` / `dockerfs` daemons and release `tmpfs` after a build**:
   ```shell
   sudo pkill -9 -f 'march-fast/docker' || true
   sudo rm -rf /var/run/march-fast /tmp/d-march-fast
   mountpoint -q "$REPO_DIR/dockerfs" && sudo umount -lf "$REPO_DIR/dockerfs"
   ```