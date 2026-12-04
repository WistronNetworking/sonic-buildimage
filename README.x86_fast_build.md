# SONiC 202511 (`marvell-prestera` arm64) x86_64 主機加速建置手冊

> 本手冊說明如何在任意新的 **`x86_64` Linux Server** 上，透過本分支內建的 `tools/x86_fast_build/` 工具腳本，從零部署並執行經過 **Phase 2 ～ Phase 2.7** 優化後的 SONiC 202511（Wistron ES1227 / ES2227，`PLATFORM=marvell-prestera`、`PLATFORM_ARCH=arm64`）跨架構建置環境。
>
> - 其他官方基本說明請參閱：[README.wistron.md](README.wistron.md)、[README.arm64_build_on_amd64.md](README.arm64_build_on_amd64.md)、[README.buildsystem.md](README.buildsystem.md)。
> - 加速流程從 x86_64 主機執行 `tools/x86_fast_build/prepare.sh`，它會建立專用建置 checkout。ARM server 繼續在一般 checkout 使用 `make init`、`./apply_patches.sh`、`make configure` 和 `make`。

---

## 1. 加速架構與實測成效

傳統在 `x86_64` 主機透過 QEMU user-mode 建置 `arm64` SONiC，主要瓶頸來自單執行緒 QEMU 指令轉譯（C/C++ 編譯、`autoconf`/shell、Go/Rust、`dpkg-deb` `xz` 壓縮、chroot `pip3`/`apt` 與 `update-initramfs`）。本加速版透過以下分層優化消除絕大多數 QEMU 開銷：

| 階段 | 核心機制 | 實測成果（相對基準） |
|---|---|---|
| **Phase 2** | CPU `performance`、`tmpfs` Docker data-root/dockerfs、`distccd` (GCC 12/14) + `ccache`、`PREBUILT_KERNEL_DIR` 原生 `x86_64` 交叉編譯、`rwcache` | Kernel 編譯 **`10m 05.76s`**；`libnl3` `16m 59s` → `7m 05s`；`frr` `1h 03m` → `30m 11s` |
| **Phase 2.5** | 靜態 musl `x86_64` GNU CLI 工具集（`grep/sed/awk/m4/make/tar/git/file/patch/find`）、`dpkg-deb -Zgzip -z1`、原生 `x86_64` Go & Rust 交叉編譯 | `sonic-supervisord-utilities-rs` `18m 18s` → **`1m 35s`（11.6×）**；`sonic-gnmi` `11m 08s` → **`5m 32s`（2.0×）**；`sonic-device-data` `1h 28m 32s` → **`40m 56s`（2.16×）** |
| **Phase 2.6** | `sudoers` `secure_path`、`fsroot` 掛載 `tmpfs`、`apt-archives`/`pip-wheelhouse` 持久化快取、6 路平行 `docker-x86 load`、原生 `x86_64` `j2`、Dev 快速重包腳本 | Stage 2 `.bin`：`37m 58s` → **`30m 08s`**；**Dev 快速重包 `17.6s ～ 21.2s`（>100×）** |
| **Phase 2.7** | `sonic-host-pip`（於主機原生 Python 3.13 直裝 aarch64/pure-py wheel 進 `fsroot`）、批次 `apt-get install`/`apt-mark`、暖 wheelhouse 跳過 `-dev`、消除 `kdump-tools` 重複 `initramfs` + 原生 `zstd` 壓縮 | Stage 2 `.bin`：`30m 08s` → **`14m 56s`（整體 2.54× vs Phase 2 基準）** |

---

## 2. 硬體與記憶體配置建議

- **CPU**：建議 ≥ 32 執行緒 `x86_64`（Xeon / EPYC，多核對 `distccd`、Kernel 交叉編譯、`pigz`/`mksquashfs` 極為有感）。
- **作業系統**：Ubuntu 22.04 / 24.04 LTS 或 Debian 12 / 13（`x86_64`），具備可用 `sudo` 權限與 Docker。
- **磁碟空間**：至少預留 **120 GB** 可用空間（Repo + Docker images + DPKG/ccache/fsroot caches + `target/`）。

### 記憶體與 `tmpfs` 分級建議

| 主機記憶體 | `march-fast` Docker `tmpfs` | `dockerfs` `tmpfs` | `fsroot` `tmpfs` (`SONIC_FSROOT_TMPFS`) | `SONIC_CONFIG_BUILD_JOBS` / `MAKE_JOBS` |
|---|---:|---:|:---:|:---:|
| **≥ 96 GiB（推薦）** | `48G` | `16G` | `1`（預設開啟，掛 `16G tmpfs`） | `24` / `24`（或依需求微調） |
| **64 GiB** | `32G`（若爆滿改 SSD） | `12G` | `0`（改用 NVMe SSD） | `12 ～ 16` / `16` |
| **≤ 32 GiB** | 不掛 `tmpfs`（改 SSD） | 不掛 `tmpfs` | `0`（必須關閉，避免 OOM） | `4 ～ 8` / `8 ～ 16` |

---

## 3. 新 x86_64 主機一次性前置設定

### 3.1 安裝基礎套件並驗證 `qemu-user-static` (`binfmt_misc`)

```bash
sudo apt-get update
sudo apt-get install -y \
    docker.io qemu-user-static binfmt-support acl pigz zstd \
    squashfs-tools jq zip rsync curl git python3 make

# 將當前使用者加入 docker 群組（加入後需重新登入或執行 newgrp docker）
sudo usermod -aG docker "$USER"

# 驗證 binfmt_misc：F (fix binary) 與 C (preserve credentials) 必須啟用
cat /proc/sys/fs/binfmt_misc/qemu-aarch64
```

確認輸出必須包含 `enabled` 且 `flags:` 內含 **`F`** 與 **`C`**（如 `flags: POCF`）。若缺失請執行一次重新註冊：

```bash
docker run --rm --privileged multiarch/qemu-user-static --reset -p yes -c yes
cat /proc/sys/fs/binfmt_misc/qemu-aarch64
```

### 3.2 鎖定 CPU `performance` 模式（建議）

高核心 Xeon/EPYC 在動態省電模式下跑單緒 QEMU 會降頻，鎖定 `performance` 可顯著穩定效能：

```bash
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

### 3.3 拉取 Repo 與建立快取目錄

```bash
SOURCE_DIR="$HOME/sonic-buildimage-202511-x86-source"
git clone git@github.com:WistronNetworking/sonic-buildimage.git -b dev-202511-x86-fast-build "$SOURCE_DIR"

mkdir -p \
  "$HOME/sonic-dpkg-cache-fast/vcache" \
  "$HOME/sonic-ccache-fast" \
  "$HOME/sonic-prebuilt-kernel-202511" \
  "$HOME/sonic-fsroot-cache/apt-archives/partial" \
  "$HOME/sonic-fsroot-cache/pip-wheelhouse" \
  "$HOME/sonic-fsroot-cache/pip-cache" \
  "$HOME/sonic-fsroot-cache/repack-marvell-prestera"
```

---

## 4. 部署原生 `x86_64` 工具鏈（`/opt/sonic-x86-*`，約 `2.46 GB`）

工具鏈安裝於主機 `/opt/sonic-x86-*`，並由 `Makefile.work` 自動以 `:ro` 掛進 slave 容器。提供兩種部署方式：

### 方式 A：在新主機透過 Repo 內建腳本從零重建（約 5 分鐘，不需另行搬檔）

```bash
cd "$HOME/sonic-buildimage-202511-x86-source/tools/x86_fast_build"

# 1. 建立基礎 GNU CLI、壓縮、squashfs、docker-x86、jq、zip、dpkg-deb wrapper 及 sudoers-x86-path
./build_x86_tools_v2.sh

# 2. 建立原生 Jinja2 CLI (/opt/sonic-x86-j2 與 /opt/sonic-x86-bin/bin/j2)
./build_x86_j2.sh

# 3. 建立原生 Go 1.19.8 (Bookworm) 與 1.24.4 (Trixie) + trampoline (/opt/sonic-x86-go-*)
./build_x86_go.sh

# 4. 建立原生 Rust 1.86.0 + aarch64 sysroot + libclang (/opt/sonic-x86-rust)
./build_x86_rust.sh

# 5. 建立原生 Python 3.13 + sonic_host_pip.py (/opt/sonic-x86-pip 與 /opt/sonic-x86-bin/bin/sonic-host-pip)
./build_x86_pip.sh
```

> `build_x86_tools_v2.sh` 會自動在 `/opt/sonic-x86-bin/etc/sudoers-x86-path` 建立 `root:root` `0440` 權限的 sudoers 設定，不需手動設定權限。

### 方式 B：從現有主機打包搬移（最快，約 1 分鐘）

```bash
# 1. 在已建置好的來源機（如 samurai）打包：
sudo tar -I pigz -cf /tmp/sonic-x86-bundle.tar.gz -C / \
    opt/sonic-x86-bin \
    opt/sonic-x86-go-bookworm \
    opt/sonic-x86-go-trixie \
    opt/sonic-x86-j2 \
    opt/sonic-x86-pip \
    opt/sonic-x86-rust

# 2. 在目標新主機解壓：
sudo tar -I pigz -xf /tmp/sonic-x86-bundle.tar.gz -C /
```

### 驗證 `/opt/sonic-x86-*` 工具正常運作

```bash
file /opt/sonic-x86-bin/libexec/tar /opt/sonic-x86-bin/libexec/zstd /opt/sonic-x86-bin/libexec/docker-x86
/opt/sonic-x86-bin/bin/zstd --version
/opt/sonic-x86-bin/bin/j2 --version || true
/opt/sonic-x86-bin/bin/sonic-host-pip --help || true
/opt/sonic-x86-go-trixie/bin/go version
/opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin/rustc --version
ls -l /opt/sonic-x86-bin/etc/sudoers-x86-path
```

---

## 5. 建置並常駐啟動 `distccd` 交叉編譯容器

Bookworm slave（GCC 12）與 Trixie slave（GCC 14）各自對應獨立端口（`3632` 與 `3633`）：

```bash
cd "$HOME/sonic-buildimage-202511-x86-source/tools/x86_fast_build"

docker build --platform linux/amd64 -t sonic-distccd-bookworm ./distccd-bookworm
docker build --platform linux/amd64 -t sonic-distccd-trixie ./distccd-trixie

docker rm -f sonic-distccd-bookworm sonic-distccd-trixie 2>/dev/null || true
docker run -d --name sonic-distccd-bookworm --restart unless-stopped -p 3632:3632 sonic-distccd-bookworm
docker run -d --name sonic-distccd-trixie --restart unless-stopped -p 3633:3633 sonic-distccd-trixie

# 確認兩個容器皆為 Up 且監聽中
docker ps --filter "name=sonic-distccd"
ss -tlnp | grep -E '3632|3633'
```

---

## 6. 初始化 SONiC Submodules、`rules/config.user` 與預編 Kernel

### 6.1 Submodules、Wistron Patches 與 Configure

先在 x86_64 主機安裝 Docker、`make`、`j2` 和第 4 節的工具。指定安裝映像用的專用路徑，來源 checkout 保留用來更新分支。

```bash
SOURCE_DIR="$HOME/sonic-buildimage-202511-x86-source"
REPO_DIR="$HOME/sonic-buildimage-202511-fast"
"$SOURCE_DIR/tools/x86_fast_build/prepare.sh" "$REPO_DIR"
cd "$REPO_DIR"
```

`prepare.sh` 會從來源的目前 Git commit 建立獨立 clone，在本機套用建置與封裝 patch，初始化公開 submodules，再還原 12 筆 Wistron 提交。它會套用套件 patch 並建立本機建置提交，讓套件快取能識別已提交的來源。準備期間遇到暫時性錯誤，可用同一個指令重試。更新來源 commit 後，指定新的建置路徑。ARM server 請使用一般 checkout。

Marvell SAI patch 讓 `marvell-prestera` 的 Bookworm ARM64 QEMU 非 RPC 建置可平行編譯 `syncd` 與 `swss`。ARM server 沿用 `202511` 的 SAI 套件規則。

#### 掛載 tmpfs（選用）

```bash
# 掛載 march-fast tmpfs（48G）與 repo/dockerfs tmpfs（16G）（僅建議 >=96 GiB RAM 主機）
sudo mkdir -p /var/lib/march-fast/docker "$REPO_DIR/dockerfs"
mountpoint -q /var/lib/march-fast/docker || sudo mount -t tmpfs -o size=48G,mode=0755 tmpfs /var/lib/march-fast/docker
mountpoint -q "$REPO_DIR/dockerfs" || sudo mount -t tmpfs -o size=16G,mode=0755 tmpfs "$REPO_DIR/dockerfs"
```

重開機後可重新掛載 tmpfs。以 SSD 做 Docker data-root 時，可略過這一步。

#### Configure 前載入 Docker Hub 的 ARM64 build slave（選用）

Docker Hub 提供 Bookworm 和 Trixie 的建置基底映像。先用與下方 `make configure` 相同的設定執行 `showtag`。基底 tag 會依 Dockerfile、APT 來源和套件版本檔案計算，只有相符的映像才重新標成 Makefile 會查找的本機名稱。

```bash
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
            printf '%s 的基底 tag 為 %s，交由 configure 建立。\n' "$distro" "$expected"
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
```

已載入相符的基底時，`make configure` 會沿用它，並依需要建立含本機帳號、UID 和 GID 的使用者映像。這組映像使用原先的預設基底 registry 設定。若覆寫 `DEFAULT_CONTAINER_REGISTRY` 或 APT 來源，請在 `showtag` 和 `make configure` 使用相同設定。 [Docker Hub 映像標籤](https://hub.docker.com/r/rjunjun/sonic-x86-fast-build/tags)

```bash
make configure PLATFORM=marvell-prestera PLATFORM_ARCH=arm64
```

### 6.2 建立個人化建置設定 `rules/config.user`

```bash
cat > "$HOME/sonic-buildimage-202511-fast/rules/config.user" << EOF
SONIC_CONFIG_BUILD_JOBS = 24
SONIC_CONFIG_MAKE_JOBS = 24
SONIC_DPKG_CACHE_METHOD = rwcache
SONIC_DPKG_CACHE_SOURCE = $HOME/sonic-dpkg-cache-fast
SONIC_VERSION_CACHE_METHOD = rwcache
SONIC_VERSION_CACHE_SOURCE = $HOME/sonic-dpkg-cache-fast/vcache
EOF
```

`swss` 在 x86_64 主機預設使用 32 jobs。新 server 請先用 `nproc` 和 `free -h` 檢查可用 CPU 與記憶體，並考慮其他同時執行的工作。在 `rules/config.user` 加入下列設定可調整，例如：

```makefile
SWSS_BUILD_JOBS = 16
```

也可以在執行 `make -f Makefile.work` 時加入 `SWSS_BUILD_JOBS=16`，命令列設定優先。該設定只影響 `swss` 的 make jobs。ARM 主機的預設值維持 2。套件命中快取時不會重新編譯，可在 `target/debs/bookworm/swss_1.0.0_arm64.deb.log` 檢查 `CACHE::LOADED` 或實際的 `make -j` 指令。

### 6.3 預編 Linux Kernel 6.12.41（可選，強烈建議，節省約 2～4 小時）

```bash
cd "$HOME/sonic-buildimage-202511-fast/tools/x86_fast_build"
docker build --platform linux/amd64 -t sonic-kernel-xbuild ./kernel-xbuild
./build_kernel_x86.sh
# 預設從本 repo 的 src/sonic-linux-kernel 編譯並產出 4 個 .deb 至 $HOME/sonic-prebuilt-kernel-202511/
# Makefile.work 偵測到該目錄有 .deb 時會自動啟用 PREBUILT_KERNEL_DIR
```

> 若暫時不想預編 Kernel，只要保持 `$HOME/sonic-prebuilt-kernel-202511` 為空（或設 `SONIC_PREBUILT_KERNEL_DIR=`），建置會自動改走標準容器內編譯。

---

## 7. 日常建置指令速查

### 7.1 完整映像建置（建議使用 `setsid` 背景執行，避免 SSH 結束掛起）

```bash
cd "$HOME/sonic-buildimage-202511-fast"
setsid bash -c '
  target=target/sonic-marvell-prestera-arm64.bin
  make -f Makefile.work BLDENV=bookworm BUILD_LOG_TIMESTAMP=simple EXTRA_DOCKER_TARGETS="${target##*/}" bookworm &&
  make -f Makefile.work BLDENV=trixie BUILD_LOG_TIMESTAMP=simple SONIC_SAVE_REPACK_CACHE=1 "$target"
  echo $? > "$HOME/sonic-build.rc"
' </dev/null >"$HOME/sonic-build.log" 2>&1 &
```

- `SONIC_SAVE_REPACK_CACHE=1`：會於首次完成 `.bin` 時順便將 `fsroot` + `dockerfs.tar.gz` + `boot/` 快照存到 `$HOME/sonic-fsroot-cache/repack-marvell-prestera/`（約 `2.5 GB`），供後續開發 **20 秒快速重包** 使用。
- 查看進度：`tail -f "$HOME/sonic-build.log"` 或 `tail -f target/sonic-marvell-prestera-arm64.bin.log`；完成後檢查 `cat "$HOME/sonic-build.rc"` 應為 `0`。

### 7.2 僅重編單一 `.deb` / Docker `.gz`（增量開發）

```bash
# 例：重編 Wistron 平台套件（無快取強制重編可加上 SONIC_DPKG_CACHE_METHOD=none）
make BLDENV=trixie -f Makefile.work \
    target/debs/trixie/sonic-platform-es1227-54ts_0.1_arm64.deb

# 例：重編單一 Bookworm Docker 映像
make -f Makefile.work target/docker-orchagent.gz
```

### 7.3 只重新封裝 `.bin`（約 `15 分鐘`）

```bash
rm -f target/sonic-marvell-prestera-arm64.bin
make BLDENV=trixie -f Makefile.work BUILD_LOG_TIMESTAMP=simple target/sonic-marvell-prestera-arm64.bin
```

### 7.4 Dev 20 秒快速重包（改 `sonic-platform-wistron` 時使用）

需先跑過一次含 `SONIC_SAVE_REPACK_CACHE=1` 的完整 `.bin` 建立快照，之後修改平台驅動／外掛時：

```bash
REPACK="$HOME/sonic-buildimage-202511-fast/tools/x86_fast_build/fast_repack_platform_bin.sh"

# 方式 1：只替換剛重編好的 .deb 並重壓 fs.squashfs + sharch（實測 ~21 秒）
"$REPACK"

# 方式 2：自動呼叫 make 重編 5 個 Wistron platform .deb 後快速重包
"$REPACK" --rebuild-platform

# 方式 3：連 fs.squashfs 都沿用（僅更新 platform.tar.gz 中的 lazy .deb，實測 ~18 秒）
"$REPACK" --reuse-squashfs

# 方式 4：注入自訂指定的 .deb 到特定輸出路徑
"$REPACK" --out /tmp/sonic-dev-test.bin target/debs/trixie/sonic-platform-es1227-54ts_0.1_arm64.deb
```

### 7.5 x86 專用 checkout 的建置變數

`Makefile.work` 支援透過環境變數或 `make` 參數覆寫預設行為：

| 變數名稱 | 預設值 | 說明 |
|---|---|---|
| `SONIC_X86_ACCEL` | `1` | 設為 `0` 可關閉可選的主機工具及快取掛載，仍使用已套用的 x86 建置與封裝規則 |
| `SONIC_FSROOT_TMPFS` | `1` | 設為 `0` 可讓 `./fsroot-marvell-prestera` 改寫磁碟（小記憶體主機用） |
| `SONIC_FAST_DEB_COMPRESS` | `1` | 設為 `0` 恢復標準 `.deb` `xz` 壓縮（交機 release 如需最小 `.deb` 體積） |
| `SONIC_CCACHE_DIR` | `$HOME/sonic-ccache-fast` | `ccache` 持久化目錄 |
| `SONIC_PREBUILT_KERNEL_DIR` | `$HOME/sonic-prebuilt-kernel-202511` | 預編 Kernel `.deb` 目錄 |
| `SONIC_FSROOT_CACHE_DIR` | `$HOME/sonic-fsroot-cache` | Stage 2 `apt` / `pip-wheelhouse` / `repack` 快取目錄 |
| `SONIC_SUDOERS_X86_PATH` | `/opt/sonic-x86-bin/etc/sudoers-x86-path`（或 `~/sonic-phase2-infra/sudoers-x86-path`） | 容器內 `sudo` PATH 規則檔（須為 `root:root` `0440`） |

---

## 8. 常見問題與排錯（Troubleshooting）

1. **建置一開始失敗，提示 `DOCKER_MULTIARCH_CHECK` / `binfmt_misc` 錯誤**
   - 執行 `cat /proc/sys/fs/binfmt_misc/qemu-aarch64` 檢查是否含 `F` 與 `C` flags；若無，重跑：
     `docker run --rm --privileged multiarch/qemu-user-static --reset -p yes -c yes`
2. **SSH 或 `make` 結束後終端機卡住不回 prompt**
   - 原因為 `march-fast` 或 `d-fast` `dockerd` 背景程序繼承了 stdout/stderr FD。請使用第 7.1 節的 `setsid ... </dev/null >log 2>&1 &` 啟動；或於完成後檢查：`ps -ef | grep -E 'march-fast|d-march-fast'`。
3. **`No space left on device` 出現在 `/var/lib/march-fast/docker` 或 `./fsroot-marvell-prestera`**
   - `tmpfs` 可直接線上擴容而不必重跑（前提是主機剩餘記憶體足夠）：
     `sudo mount -o remount,size=64G /var/lib/march-fast/docker`
   - 若記憶體不足，請改設 `SONIC_FSROOT_TMPFS=0` 並將 `march-fast` 改回 SSD。
4. **`pip3` 在 chroot 內顯示 cache permission warning 或無法寫入快取**
   - `build_debian.sh` 的 `mount_fsroot_caches` 會自動執行 `chown -R 0:0 /fsroot_cache/*`。若要徹底清除 Python/APT 快取重新暖機：
     `sudo rm -rf "$HOME/sonic-fsroot-cache/pip-wheelhouse"/*.whl "$HOME/sonic-fsroot-cache/apt-archives"/*.deb`
5. **需要重整 `march-fast` Docker daemon 狀態**
   ```bash
   sudo pkill -9 -f 'march-fast/docker' || true
   sudo rm -rf /var/run/march-fast/
   ```
