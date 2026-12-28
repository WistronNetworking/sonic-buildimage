FROM --platform=linux/amd64 debian:trixie

RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    distcc gcc-14-aarch64-linux-gnu g++-14-aarch64-linux-gnu binutils-aarch64-linux-gnu \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /usr/lib/distcc-cross /etc/distcc && \
    ln -sf /usr/bin/aarch64-linux-gnu-gcc-14 /usr/lib/distcc-cross/gcc && \
    ln -sf /usr/bin/aarch64-linux-gnu-gcc-14 /usr/lib/distcc-cross/cc && \
    ln -sf /usr/bin/aarch64-linux-gnu-gcc-14 /usr/lib/distcc-cross/gcc-14 && \
    ln -sf /usr/bin/aarch64-linux-gnu-gcc-14 /usr/lib/distcc-cross/aarch64-linux-gnu-gcc && \
    ln -sf /usr/bin/aarch64-linux-gnu-gcc-14 /usr/lib/distcc-cross/aarch64-linux-gnu-gcc-14 && \
    ln -sf /usr/bin/aarch64-linux-gnu-g++-14 /usr/lib/distcc-cross/g++ && \
    ln -sf /usr/bin/aarch64-linux-gnu-g++-14 /usr/lib/distcc-cross/c++ && \
    ln -sf /usr/bin/aarch64-linux-gnu-g++-14 /usr/lib/distcc-cross/g++-14 && \
    ln -sf /usr/bin/aarch64-linux-gnu-g++-14 /usr/lib/distcc-cross/aarch64-linux-gnu-g++ && \
    ln -sf /usr/bin/aarch64-linux-gnu-g++-14 /usr/lib/distcc-cross/aarch64-linux-gnu-g++-14 && \
    printf '%s\n' \
      '/usr/lib/distcc-cross/gcc' \
      '/usr/lib/distcc-cross/cc' \
      '/usr/lib/distcc-cross/gcc-14' \
      '/usr/lib/distcc-cross/aarch64-linux-gnu-gcc' \
      '/usr/lib/distcc-cross/aarch64-linux-gnu-gcc-14' \
      '/usr/lib/distcc-cross/g++' \
      '/usr/lib/distcc-cross/c++' \
      '/usr/lib/distcc-cross/g++-14' \
      '/usr/lib/distcc-cross/aarch64-linux-gnu-g++' \
      '/usr/lib/distcc-cross/aarch64-linux-gnu-g++-14' \
      'gcc' 'cc' 'gcc-14' 'aarch64-linux-gnu-gcc' 'aarch64-linux-gnu-gcc-14' \
      'g++' 'c++' 'g++-14' 'aarch64-linux-gnu-g++' 'aarch64-linux-gnu-g++-14' \
      > /etc/distcc/commands.allow

ENV PATH="/usr/lib/distcc-cross:/usr/bin:/bin"
ENV DISTCC_CMDLIST="/etc/distcc/commands.allow"
EXPOSE 3633
CMD ["distccd", "--daemon", "--no-detach", "--allow", "172.16.0.0/12", "--allow", "127.0.0.1", "--port", "3633", "--jobs", "64", "--nice", "0", "--log-stderr", "--log-level", "warning", "--user", "distccd"]
