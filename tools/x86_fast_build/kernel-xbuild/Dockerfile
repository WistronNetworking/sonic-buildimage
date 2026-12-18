FROM --platform=linux/amd64 debian:trixie

RUN dpkg --add-architecture arm64 && \
    sed -i "s/^Types: deb$/Types: deb deb-src/" /etc/apt/sources.list.d/debian.sources && \
    apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates wget curl git patch quilt debhelper dpkg-dev rsync cpio kmod bc bison flex \
      build-essential crossbuild-essential-arm64 dwarves python3 python3-dev python3-jinja2 python3-debian \
      zstd xz-utils openssl libssl-dev libelf-dev kernel-wedge python3-dacite && \
    DEBIAN_FRONTEND=noninteractive apt-get build-dep -y -a arm64 -P cross,nocheck,nodoc linux && \
    rm -rf /var/lib/apt/lists/*
