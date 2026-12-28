#!/usr/bin/env bash
set -euo pipefail

DEST="/opt/sonic-x86-j2"
STAGE="/opt/sonic-x86-j2.new"
BIN_DIR="/opt/sonic-x86-bin/bin"

sudo rm -rf "$STAGE"
sudo mkdir -p "$STAGE/lib" "$STAGE/usr/lib" "$STAGE/usr/bin" "$BIN_DIR"

# NOTE: Use alpine:3.19 (Python 3.11 + setuptools with pkg_resources required by j2cli==0.3.12b0)
# CRITICAL: Never run patchelf on ld-musl-x86_64.so.1 or any musl ELF inside /opt/sonic-x86-j2!
docker run --rm --platform linux/amd64 -v "$STAGE:/dest" alpine:3.19 sh -eux -c '
  apk add --no-cache python3 py3-pip py3-setuptools py3-yaml py3-jinja2
  pip3 install --no-cache-dir --break-system-packages j2cli==0.3.12b0
  cp -a /lib/ld-musl-x86_64.so.1 /lib/libc.musl-x86_64.so.1 /dest/lib/ 2>/dev/null || cp -a /lib/*.so* /dest/lib/
  cp -a /usr/lib/*.so* /dest/usr/lib/
  cp -a /usr/bin/python3* /dest/usr/bin/
  cp -a /usr/lib/python3.11 /dest/usr/lib/
'

sudo rm -rf "${DEST}.bak"
if [[ -d "$DEST" ]]; then
    sudo mv "$DEST" "${DEST}.bak"
fi
sudo mv "$STAGE" "$DEST"
sudo rm -rf "${DEST}.bak"
sudo chmod -R a+rX "$DEST"

sudo tee "$BIN_DIR/j2" > /dev/null << 'J2WRAP'
#!/bin/sh
unset LD_PRELOAD LD_LIBRARY_PATH
export PYTHONHOME=/opt/sonic-x86-j2/usr
export PYTHONPATH=/opt/sonic-x86-j2/usr/lib/python3.11/site-packages
exec /opt/sonic-x86-j2/lib/ld-musl-x86_64.so.1 --library-path /opt/sonic-x86-j2/lib:/opt/sonic-x86-j2/usr/lib /opt/sonic-x86-j2/usr/bin/python3 -c 'import sys; from j2cli.cli import main; sys.exit(main())' "$@"
J2WRAP
sudo chmod 755 "$BIN_DIR/j2"

"$BIN_DIR/j2" --version || true
echo "Installed $DEST and $BIN_DIR/j2 OK"
