#!/usr/bin/env bash
set -euo pipefail

mkdir -p /tmp/go-dl
for pair in "bookworm:1.19.8" "trixie:1.24.4"; do
  env="${pair%%:*}"
  ver="${pair##*:}"
  tarball="/tmp/go-dl/go${ver}.linux-amd64.tar.gz"
  dest="/opt/sonic-x86-go-${env}"
  if [ ! -f "$tarball" ]; then
    curl -fsSL -o "$tarball" "https://go.dev/dl/go${ver}.linux-amd64.tar.gz"
  fi
  sudo rm -rf "$dest"
  sudo mkdir -p "$dest"
  sudo tar -C "$dest" --strip-components=1 -xzf "$tarball"
  echo "=== Check $dest ELF linkage ==="
  ldd "$dest/bin/go" 2>&1 || true
  ldd "$dest/pkg/tool/linux_amd64/compile" 2>&1 || true
  "$dest/bin/go" version
  sudo chmod -R a+rX "$dest"
done

# Compile static x86_64 Go trampoline binary using Alpine amd64
sudo mkdir -p /opt/sonic-x86-bin/libexec
docker run --rm --platform linux/amd64 -v /opt/sonic-x86-bin:/out alpine:latest sh -eux -c '
  apk add --no-cache gcc musl-dev
  cat > /tmp/go_trampoline.c << '\''GOC'\''
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static const char *base_name(const char *s) {
    const char *p = strrchr(s, '\''/'\'');
    return p ? p + 1 : s;
}

int main(int argc, char **argv) {
    const char *name = base_name(argv[0]);
    char path[256];

    unsetenv("LD_PRELOAD");
    unsetenv("LD_LIBRARY_PATH");

    setenv("GOROOT", "/opt/sonic-x86-go", 1);
    setenv("GOOS", "linux", 0);
    setenv("GOARCH", "arm64", 0);
    setenv("CGO_ENABLED", "1", 0);
    setenv("CC", "gcc", 0);
    setenv("CXX", "g++", 0);

    if (strcmp(name, "gofmt") == 0) {
        snprintf(path, sizeof(path), "/opt/sonic-x86-go/bin/gofmt");
    } else {
        snprintf(path, sizeof(path), "/opt/sonic-x86-go/bin/go");
    }
    execv(path, argv);
    perror(path);
    return 127;
}
GOC
  gcc -static -Os -s -Wall -Werror -o /out/libexec/x86-go-trampoline /tmp/go_trampoline.c
  ln -f /out/libexec/x86-go-trampoline /out/bin/go
  ln -f /out/libexec/x86-go-trampoline /out/bin/gofmt
'
sudo chmod -R a+rX /opt/sonic-x86-bin
ls -lh /opt/sonic-x86-bin/bin/go /opt/sonic-x86-bin/bin/gofmt
