#!/usr/bin/env bash
set -euo pipefail

DEST="/opt/sonic-x86-bin"
STAGE="/opt/sonic-x86-bin.new"
sudo rm -rf "$STAGE"
sudo mkdir -p "$STAGE/bin" "$STAGE/lib" "$STAGE/libexec" "$STAGE/share/misc" "$STAGE/share/git-core"

docker run --rm --platform linux/amd64 -v "$STAGE:/out" alpine:latest sh -eux -c '
  apk add --no-cache gcc musl-dev xz pigz gzip zstd squashfs-tools grep sed gawk m4 diffutils findutils make tar patch git file patchelf binutils docker-cli jq zip

  # Verify GNU implementations (not busybox)
  /bin/gzip --version 2>&1 | grep -qiE "Free Software Foundation|gzip 1\."
  grep --version 2>&1 | grep -qi "GNU"
  sed --version 2>&1 | grep -qi "GNU"
  gawk --version 2>&1 | grep -qi "GNU"
  m4 --version 2>&1 | grep -qi "GNU"
  diff --version 2>&1 | grep -qi "GNU"
  find --version 2>&1 | grep -qi "GNU"
  make --version 2>&1 | grep -qi "GNU"
  tar --version 2>&1 | grep -qi "GNU"
  patch --version 2>&1 | grep -qi "GNU"

  # 1. Copy real binaries into /out/libexec
  ELFS="xz pigz gzip zstd mksquashfs unsquashfs grep sed gawk m4 diff cmp find make tar patch file git jq zip"
  for t in $ELFS; do
    src=$(PATH="/usr/bin:/bin" command -v "$t")
    real=$(readlink -f "$src")
    cp -f "$real" "/out/libexec/$t"
  done
  docker_real=$(readlink -f "$(PATH="/usr/bin:/bin" command -v docker)")
  cp -f "$docker_real" /out/libexec/docker-x86

  ln -sf xz /out/libexec/unxz
  ln -sf xz /out/libexec/xzcat
  ln -sf pigz /out/libexec/unpigz
  ln -sf zstd /out/libexec/unzstd
  ln -sf gawk /out/libexec/awk

  # Copy file magic database
  cp -f /usr/share/misc/magic.mgc /out/share/misc/magic.mgc

  # Copy git support files
  cp -a /usr/libexec/git-core /out/libexec/git-core
  cp -a /usr/share/git-core/templates /out/share/git-core/templates

  # 2. Bundle musl dynamic loader & all shared libraries
  cp -f /lib/ld-musl-x86_64.so.1 /out/lib/
  for f in /out/libexec/* /out/libexec/git-core/*; do
    [ -L "$f" ] && continue
    [ -d "$f" ] && continue
    if file "$f" | grep -q "ELF"; then
      ldd "$f" 2>/dev/null | awk "{if (\$3 ~ /^\\//) print \$3; else if (\$1 ~ /^\\//) print \$1}" | while read -r lib; do
        [ -f "$lib" ] && cp -L -f "$lib" "/out/lib/$(basename "$lib")"
      done
    fi
  done

  # 3. Patchelf every ELF executable
  for f in /out/libexec/* /out/libexec/git-core/*; do
    [ -L "$f" ] && continue
    [ -d "$f" ] && continue
    if file "$f" | grep -q "ELF"; then
      patchelf --set-interpreter /opt/sonic-x86-bin/lib/ld-musl-x86_64.so.1 --set-rpath /opt/sonic-x86-bin/lib "$f" || true
    fi
  done

  # 4. Compile tiny static x86_64 trampoline
  cat > /tmp/trampoline.c << '\''TRAMP'\''
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static const char *base_name(const char *s) {
    const char *p = strrchr(s, '\''/'\'');
    return p ? p + 1 : s;
}

static int is_fakeroot_sensitive(const char *name) {
    return strcmp(name, "make") == 0 ||
           strcmp(name, "tar") == 0 ||
           strcmp(name, "patch") == 0 ||
           strcmp(name, "gzip") == 0 ||
           strcmp(name, "gunzip") == 0 ||
           strcmp(name, "find") == 0;
}

int main(int argc, char **argv) {
    const char *name = base_name(argv[0]);
    char path[512];

    if (is_fakeroot_sensitive(name) && getenv("FAKEROOTKEY") != NULL) {
        snprintf(path, sizeof(path), "/usr/bin/%s", name);
        if (access(path, X_OK) == 0) execv(path, argv);
        snprintf(path, sizeof(path), "/bin/%s", name);
        if (access(path, X_OK) == 0) execv(path, argv);
    }

    unsetenv("LD_PRELOAD");
    unsetenv("LD_LIBRARY_PATH");

    if (strcmp(name, "file") == 0) {
        setenv("MAGIC", "/opt/sonic-x86-bin/share/misc/magic.mgc", 0);
    } else if (strcmp(name, "git") == 0) {
        setenv("GIT_EXEC_PATH", "/opt/sonic-x86-bin/libexec/git-core", 0);
        setenv("GIT_TEMPLATE_DIR", "/opt/sonic-x86-bin/share/git-core/templates", 0);
    } else if (strcmp(name, "egrep") == 0 || strcmp(name, "fgrep") == 0) {
        char **nargv = calloc((size_t)(argc + 2), sizeof(char *));
        if (!nargv) return 127;
        nargv[0] = "/opt/sonic-x86-bin/libexec/grep";
        nargv[1] = (name[0] == '\''e'\'') ? "-E" : "-F";
        for (int i = 1; i <= argc; i++) nargv[i + 1] = argv[i];
        execv(nargv[0], nargv);
        perror("execv grep");
        return 127;
    } else if (strcmp(name, "gunzip") == 0) {
        char **nargv = calloc((size_t)(argc + 2), sizeof(char *));
        if (!nargv) return 127;
        nargv[0] = "/opt/sonic-x86-bin/libexec/gzip";
        nargv[1] = "-d";
        for (int i = 1; i <= argc; i++) nargv[i + 1] = argv[i];
        execv(nargv[0], nargv);
        perror("execv gzip -d");
        return 127;
    } else if (strcmp(name, "make") == 0) {
        char **nargv = calloc((size_t)(argc + 2), sizeof(char *));
        if (!nargv) return 127;
        nargv[0] = "/opt/sonic-x86-bin/libexec/make";
        nargv[1] = "--jobserver-style=pipe";
        for (int i = 1; i <= argc; i++) nargv[i + 1] = argv[i];
        execv(nargv[0], nargv);
        perror("execv make");
        return 127;
    }

    snprintf(path, sizeof(path), "/opt/sonic-x86-bin/libexec/%s", name);
    execv(path, argv);
    perror(path);
    return 127;
}
TRAMP
  gcc -static -Os -s -Wall -Werror -o /out/libexec/x86-trampoline /tmp/trampoline.c

  TOOLS="xz unxz xzcat pigz unpigz gzip gunzip zstd unzstd mksquashfs unsquashfs grep egrep fgrep sed gawk awk m4 diff cmp find make tar patch file git docker-x86 jq zip"
  for t in $TOOLS; do
    ln -f /out/libexec/x86-trampoline "/out/bin/$t"
  done
'

# 5. Install #2 fakeroot-safe dpkg-deb wrapper (uses arm64 /usr/bin/dpkg-deb with LD_PRELOAD intact)
sudo tee "$STAGE/bin/dpkg-deb" > /dev/null << 'DEBWRAP'
#!/bin/sh
if [ "${SONIC_FAST_DEB_COMPRESS:-0}" = "1" ]; then
    is_build=0
    for a in "$@"; do
        case "$a" in
            -b|--build) is_build=1 ;;
        esac
    done
    if [ "$is_build" = "1" ]; then
        n=$#
        skip_next=0
        for a in "$@"; do
            if [ "$skip_next" = "1" ]; then
                skip_next=0
                continue
            fi
            case "$a" in
                -Z|-z|-S|--compression|--compress-level|--compress-strategy)
                    skip_next=1
                    continue
                    ;;
                -Z*|-z*|-S*|--compression=*|--compress-level=*|--compress-strategy=*)
                    continue
                    ;;
                *)
                    set -- "$@" "$a"
                    ;;
            esac
        done
        shift "$n"
        exec /usr/bin/dpkg-deb -Zgzip -z1 "$@"
    fi
fi
exec /usr/bin/dpkg-deb "$@"
DEBWRAP
sudo chmod 755 "$STAGE/bin/dpkg-deb"
# 6. Install root-owned sudoers secure_path drop-in for slave containers
sudo mkdir -p "$STAGE/etc"
printf 'Defaults secure_path="/opt/sonic-x86-bin/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"\n' \
  | sudo tee "$STAGE/etc/sudoers-x86-path" > /dev/null
sudo chmod -R a+rX "$STAGE"
sudo chown root:root "$STAGE/etc/sudoers-x86-path"
sudo chmod 0440 "$STAGE/etc/sudoers-x86-path"

sudo rm -rf "$DEST"
sudo mv "$STAGE" "$DEST"
ls -la "$DEST/bin" "$DEST/lib" | head -n 45
