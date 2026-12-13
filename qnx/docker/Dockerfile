# Lean QNX 8.0 build container (SYS). The SDP host tools are Linux x86_64 binaries, so this runs as linux/amd64
# (Rosetta/QEMU on Apple Silicon). The SDP itself is NOT in the image: $HOME (with ~/qnx800, ~/.qnx) is mounted.
# Derived from QNX's docker-mac (https://gitlab.com/qnx/projects/docker-mac) minus ROS/CMake/python3.11 extras.
FROM --platform=linux/amd64 ubuntu:22.04
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash coreutils make python3 python3-venv file xxd ca-certificates openssh-client \
      e2fsprogs dosfstools mtools fdisk rsync bc sudo locales && \
    locale-gen en_US.UTF-8 && rm -rf /var/lib/apt/lists/*
ENV LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
ARG USER_NAME=qnx
ARG USER_ID=1000
ARG GROUP_ID=1000
RUN groupadd -o -g ${GROUP_ID} ${USER_NAME} || true && \
    useradd -o -m -u ${USER_ID} -g ${GROUP_ID} -s /bin/bash ${USER_NAME} && \
    echo "${USER_NAME} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/${USER_NAME}
USER ${USER_NAME}
