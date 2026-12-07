FROM ubuntu:26.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive \
    apt-get install -y --no-install-recommends tigervnc-standalone-server \
        xfonts-terminus libgl1-mesa-dri mesa-utils && \
    apt-get clean -y && \
    rm -rf /var/lib/apt/lists/*

RUN install -d -m 1777 /tmp/.X11-unix
RUN useradd -m probe

COPY probe.sh /usr/local/bin/gpu-probe.sh
USER probe
ENTRYPOINT ["bash", "/usr/local/bin/gpu-probe.sh"]
