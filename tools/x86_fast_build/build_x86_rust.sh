#!/usr/bin/env bash
set -euo pipefail

DEST="/opt/sonic-x86-rust"
STAGE="/opt/sonic-x86-rust.new"
sudo rm -rf "$STAGE"
sudo mkdir -p "$STAGE/syslib" "$STAGE/host-sysroot" "$STAGE/bin"

docker run --rm --platform linux/amd64 -v "$STAGE:/rust" debian:bookworm bash -eux -c '
  apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    curl ca-certificates gcc binutils libc6-dev libgcc-12-dev patchelf file

  # 1. Install rustup 1.86.0 x86_64 + aarch64-unknown-linux-gnu target
  export RUSTUP_HOME=/rust
  export CARGO_HOME=/tmp/cargo
  curl -fsSL https://sh.rustup.rs -o /tmp/rustup-init
  chmod +x /tmp/rustup-init
  /tmp/rustup-init -y --no-modify-path --profile minimal --default-toolchain 1.86.0-x86_64-unknown-linux-gnu
  /tmp/cargo/bin/rustup target add aarch64-unknown-linux-gnu

  TC="/rust/toolchains/1.86.0-x86_64-unknown-linux-gnu"

  # 2. Copy minimal x86_64 C sysroot for build.rs / proc-macros
  mkdir -p /rust/host-sysroot/usr
  cp -a /usr/bin /usr/lib /usr/include /usr/libexec /rust/host-sysroot/usr/ 2>/dev/null || cp -a /usr/bin /usr/lib /usr/include /rust/host-sysroot/usr/
  ln -sfn usr/bin /rust/host-sysroot/bin
  ln -sfn usr/lib /rust/host-sysroot/lib
  ln -sfn usr/lib /rust/host-sysroot/lib64

  # 3. Collect all runtime shared libs for Rust + host GCC/binutils
  cp -L -f /lib64/ld-linux-x86-64.so.2 /rust/syslib/
  for lib in /lib/x86_64-linux-gnu/{libc.so.6,libm.so.6,libdl.so.2,libpthread.so.0,librt.so.1,libgcc_s.so.1,libstdc++.so.6,libz.so.1,libresolv.so.2,libnss_dns.so.2,libnss_files.so.2} /usr/lib/x86_64-linux-gnu/{libssl.so.3,libcrypto.so.3,libcurl.so.4,libz.so.1}; do
    [ -f "$lib" ] && cp -L -f "$lib" "/rust/syslib/$(basename "$lib")" || true
  done

  scan_deps() {
    for f in "$@"; do
      [ -L "$f" ] && continue
      [ -f "$f" ] || continue
      if file "$f" | grep -qE "dynamically linked|shared object"; then
        ldd "$f" 2>/dev/null | awk "{if (\$3 ~ /^\\//) print \$3; else if (\$1 ~ /^\\//) print \$1}" | while read -r dep; do
          [ -f "$dep" ] && cp -L -f "$dep" "/rust/syslib/$(basename "$dep")" || true
        done
      fi
    done
  }
  scan_deps "$TC"/bin/* "$TC"/libexec/* "$TC"/lib/*.so* "$TC"/lib/rustlib/x86_64-unknown-linux-gnu/bin/* \
    /rust/host-sysroot/usr/bin/{gcc,x86_64-linux-gnu-gcc-12,ld,ld.bfd,as,ar} \
    /rust/host-sysroot/usr/lib/gcc/x86_64-linux-gnu/12/*

  # 4. Patchelf all x86_64 executables & toolchain shared libs
  RPATH="/opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/lib:/opt/sonic-x86-rust/syslib"
  INTERP="/opt/sonic-x86-rust/syslib/ld-linux-x86-64.so.2"
  patch_elffiles() {
    for f in "$@"; do
      [ -L "$f" ] && continue
      [ -f "$f" ] || continue
      if file "$f" | grep -q "ELF 64-bit LSB.*x86-64"; then
        if patchelf --print-interpreter "$f" >/dev/null 2>&1; then
          patchelf --set-interpreter "$INTERP" --set-rpath "$RPATH" "$f" || true
        elif file "$f" | grep -q "shared object"; then
          patchelf --set-rpath "$RPATH" "$f" || true
        fi
      fi
    done
  }
  patch_elffiles "$TC"/bin/* "$TC"/libexec/* "$TC"/lib/*.so* "$TC"/lib/rustlib/x86_64-unknown-linux-gnu/bin/* \
    /rust/host-sysroot/usr/bin/* /rust/host-sysroot/usr/lib/gcc/x86_64-linux-gnu/12/*
'

# 5. Host x86-cc wrapper for x86_64 build.rs & proc-macros
sudo tee "$STAGE/bin/x86-cc" > /dev/null << 'XCC'
#!/bin/sh
unset LD_PRELOAD
unset LD_LIBRARY_PATH
link_mode=1
is_shared=0
for a in "$@"; do
    case "$a" in
        -c|-E|-S|-M|-MM) link_mode=0 ;;
        -shared) is_shared=1 ;;
    esac
done
if [ "$link_mode" = "1" ]; then
    if [ "$is_shared" = "1" ]; then
        exec /opt/sonic-x86-rust/host-sysroot/usr/bin/gcc \
            --sysroot=/opt/sonic-x86-rust/host-sysroot \
            -B/opt/sonic-x86-rust/host-sysroot/usr/bin \
            -B/opt/sonic-x86-rust/host-sysroot/usr/lib/gcc/x86_64-linux-gnu/12 \
            -B/opt/sonic-x86-rust/host-sysroot/usr/lib/x86_64-linux-gnu \
            -L/opt/sonic-x86-rust/syslib \
            -Wl,-rpath=/opt/sonic-x86-rust/syslib "$@"
    else
        exec /opt/sonic-x86-rust/host-sysroot/usr/bin/gcc \
            --sysroot=/opt/sonic-x86-rust/host-sysroot \
            -B/opt/sonic-x86-rust/host-sysroot/usr/bin \
            -B/opt/sonic-x86-rust/host-sysroot/usr/lib/gcc/x86_64-linux-gnu/12 \
            -B/opt/sonic-x86-rust/host-sysroot/usr/lib/x86_64-linux-gnu \
            -L/opt/sonic-x86-rust/syslib \
            -Wl,-dynamic-linker=/opt/sonic-x86-rust/syslib/ld-linux-x86-64.so.2 \
            -Wl,-rpath=/opt/sonic-x86-rust/syslib "$@"
    fi
fi
exec /opt/sonic-x86-rust/host-sysroot/usr/bin/gcc \
    --sysroot=/opt/sonic-x86-rust/host-sysroot \
    -B/opt/sonic-x86-rust/host-sysroot/usr/bin \
    -B/opt/sonic-x86-rust/host-sysroot/usr/lib/gcc/x86_64-linux-gnu/12 \
    -B/opt/sonic-x86-rust/host-sysroot/usr/lib/x86_64-linux-gnu "$@"
XCC
sudo chmod 755 "$STAGE/bin/x86-cc"
sudo chmod -R a+rX "$STAGE"

sudo rm -rf "$DEST"
sudo mv "$STAGE" "$DEST"

# 6. Install /opt/sonic-x86-bin/bin/{cargo,rustc} wrappers
sudo tee /opt/sonic-x86-bin/bin/rustc > /dev/null << 'RUSTCW'
#!/bin/sh
if [ "${SONIC_X86_RUST:-0}" = "1" ] && [ -x /opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin/rustc ]; then
    unset LD_PRELOAD
    unset LD_LIBRARY_PATH
    export RUSTUP_HOME=/opt/sonic-x86-rust
    exec /opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin/rustc "$@"
fi
exec /usr/.cargo/bin/rustc "$@"
RUSTCW

sudo tee /opt/sonic-x86-bin/bin/cargo > /dev/null << 'CARGOW'
#!/bin/sh
if [ "${SONIC_X86_RUST:-0}" != "1" ] || [ ! -x /opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin/cargo ]; then
    exec /usr/.cargo/bin/cargo "$@"
fi
unset LD_PRELOAD
unset LD_LIBRARY_PATH
export RUSTUP_HOME=/opt/sonic-x86-rust
export RUSTC=/opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin/rustc
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=/usr/bin/cc
export CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=/opt/sonic-x86-rust/bin/x86-cc
export CC_aarch64_unknown_linux_gnu=gcc
export CXX_aarch64_unknown_linux_gnu=g++
export AR_aarch64_unknown_linux_gnu=ar
export CC_x86_64_unknown_linux_gnu=/opt/sonic-x86-rust/bin/x86-cc
export PKG_CONFIG_ALLOW_CROSS=1

sub=""
has_target=0
for a in "$@"; do
    case "$a" in
        -*) ;;
        *) [ -z "$sub" ] && sub="$a" ;;
    esac
    case "$a" in
        --target|--target=*) has_target=1 ;;
    esac
done

case "$sub" in
    build|check|test|clippy|rustc|clean)
        if [ "$has_target" = "0" ] && [ -z "${CARGO_BUILD_TARGET:-}" ]; then
            export CARGO_BUILD_TARGET=aarch64-unknown-linux-gnu
        fi
        ;;
esac

/opt/sonic-x86-rust/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin/cargo "$@"
rc=$?
if [ "$rc" = "0" ] && [ "$sub" = "build" ]; then
    if [ -d target/aarch64-unknown-linux-gnu/release ]; then
        mkdir -p target/release
        find target/aarch64-unknown-linux-gnu/release -maxdepth 1 -type f -perm /111 ! -name "*.d" -exec cp -f {} target/release/ \;
    fi
    if [ -d target/aarch64-unknown-linux-gnu/debug ]; then
        mkdir -p target/debug
        find target/aarch64-unknown-linux-gnu/debug -maxdepth 1 -type f -perm /111 ! -name "*.d" -exec cp -f {} target/debug/ \;
    fi
fi
exit $rc
CARGOW
sudo chmod 755 /opt/sonic-x86-bin/bin/rustc /opt/sonic-x86-bin/bin/cargo
du -sh "$DEST"
ls -la "$DEST/toolchains/1.86.0-x86_64-unknown-linux-gnu/bin"
