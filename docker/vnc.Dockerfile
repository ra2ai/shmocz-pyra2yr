FROM ubuntu:26.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        git \
        openbox \
        python3 \
        xfonts-terminus \
        tigervnc-standalone-server \
        xterm \
        libgl1-mesa-dri && \
    apt-get clean -y && \
    rm -rf /var/lib/apt/lists/*

RUN git clone "https://github.com/novnc/noVNC.git" --depth 1
RUN git clone "https://github.com/novnc/websockify" --depth 1 /noVNC/utils/websockify

RUN useradd -m user
USER user
WORKDIR /home/user
CMD sh -c 'echo "overwrite this" && exit 1'
