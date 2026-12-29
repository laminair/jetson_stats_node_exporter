# Jetson Stats Node Exporter (container variant)
#
# The container talks to the jtop service of the host through its socket. The jtop
# client in the image must have the SAME version as jtop on the host (jtop refuses to
# connect otherwise), so build with the host's version:
#
#   docker build --build-arg JTOP_VERSION=$(jtop --version | cut -d" " -f2) -t jetson-stats-node-exporter .
#   docker run -d --name jetson-stats-node-exporter --restart unless-stopped \
#     -p 9101:9101 -v /run/jtop.sock:/run/jtop.sock -v /:/host:ro \
#     jetson-stats-node-exporter --rootfs /host
#
# JetPack 7 needs jetson-stats 7.2.2 or newer on the host; JetPack 6 hosts usually run
# 4.3.2 (JTOP_VERSION=4.3.2).
FROM python:3.12-slim

ARG JTOP_VERSION=7.3.0
LABEL io.github.laminair.jtop-version="${JTOP_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY jetson_stats_node_exporter ./jetson_stats_node_exporter
# A virtualenv: jetson-stats 4.x runs install hooks that set up the jtop host service
# unless it is installed into a virtualenv (or detects Docker, which is not reliable
# under BuildKit).
RUN python3 -m venv /opt/venv \
 && pip install --no-cache-dir "jetson-stats==${JTOP_VERSION}" . \
 && rm -rf /src
WORKDIR /

LABEL org.opencontainers.image.title="jetson-stats-node-exporter" \
      org.opencontainers.image.description="Prometheus exporter for NVIDIA Jetson (JetPack 6 and 7), based on jetson-stats" \
      org.opencontainers.image.source="https://github.com/laminair/jetson_stats_node_exporter" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

EXPOSE 9101
# Healthy = answers and has fresh jtop data; follows --port/--listen-address of PID 1.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python3", "-m", "jetson_stats_node_exporter.healthcheck"]

ENTRYPOINT ["jetson-stats-node-exporter"]
CMD []
