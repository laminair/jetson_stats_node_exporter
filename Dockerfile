# Jetson Stats Node Exporter (container variant)
#
# Ready-made images (arm64): ghcr.io/laminair/jetson-stats-node-exporter
#
# The container talks to the jtop service of the host through its socket. jtop only
# connects when client and service have the same major.minor version, so pick the image
# for the host's jetson-stats line (`jtop --version`), e.g. :jtop7.3 or :jtop4.3, or build:
#
#   docker build --build-arg JTOP_VERSION=$(jtop --version | cut -d" " -f2) -t jetson-stats-node-exporter .
#   docker run -d --name jetson-stats-node-exporter --restart unless-stopped \
#     --group-add "$(getent group jtop | cut -d: -f3)" \
#     -p 9101:9101 -v /run/jtop.sock:/run/jtop.sock -v /:/host:ro \
#     jetson-stats-node-exporter --rootfs /host
#
# The runtime image is distroless (Python and its runtime libraries only; no shell, no
# package manager) and runs as a non-root user: --group-add gives it the jtop socket.

# Python minor version of the builder = the one of the distroless image (Debian 13: 3.13).
FROM python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS build

ARG JTOP_VERSION=7.3.0
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY jetson_stats_node_exporter ./jetson_stats_node_exporter
# A virtualenv: jetson-stats 4.x runs install hooks that set up the jtop host service
# unless it is installed into a virtualenv. Only its site-packages go into the image.
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --disable-pip-version-check "jetson-stats==${JTOP_VERSION}" . \
 && /opt/venv/bin/pip uninstall --yes --disable-pip-version-check pip setuptools wheel \
 && find /opt/venv -name __pycache__ -prune -exec rm -rf {} + \
 && mkdir /out \
 && cp -a /opt/venv/lib/python3.13/site-packages /out/dist-packages \
 && /opt/venv/bin/python -c "import importlib.metadata as m; assert m.version('jetson-stats') == '${JTOP_VERSION}'"


FROM gcr.io/distroless/python3-debian13:nonroot@sha256:ea9e345788506e3b546f48ac256f461ab4c98bd08360878ae27fb1ec500304f0

ARG JTOP_VERSION=7.3.0
# Debian's python3 reads /usr/lib/python3/dist-packages; PYTHONPATH stays free for users.
COPY --from=build /out/dist-packages /usr/lib/python3/dist-packages
# jetson-stats calls `which` (see the file); a tiny Python version, still no shell.
COPY --chmod=0755 docker/which /usr/local/bin/which

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

LABEL org.opencontainers.image.title="jetson-stats-node-exporter" \
      org.opencontainers.image.description="Prometheus exporter for NVIDIA Jetson (JetPack 6 and 7), based on jetson-stats" \
      org.opencontainers.image.source="https://github.com/laminair/jetson_stats_node_exporter" \
      org.opencontainers.image.licenses="AGPL-3.0-only" \
      io.github.laminair.jtop-version="${JTOP_VERSION}"

WORKDIR /
EXPOSE 9101
# Healthy = answers and has fresh jtop data; follows --port/--listen-address of PID 1.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python3", "-m", "jetson_stats_node_exporter.healthcheck"]

ENTRYPOINT ["python3", "-m", "jetson_stats_node_exporter"]
CMD []
