# Changelog

## Unreleased

### Added
- Grafana dashboard template `dashboards/jetson.json` (this exporter plus node_exporter;
  data source, jobs and host selectable), checked against the exported metrics in CI.

### Changed
- README: alert example no longer names a module family.
- README: JetPack 6 needs `python3-venv` for the virtual environment install; JetPack 6
  is now tested on hardware (6.2.1 with jetson-stats 4.3.2).

### Fixed
- `jetson_info{jetpack}` was empty with jetson-stats 4.3.2 on L4T 36.4.x (its release
  table ends earlier). The exporter now falls back to the version of the installed
  `nvidia-jetpack` package (from the dpkg database under `--rootfs`, so it also works in
  the container).

## 1.0.1

### Fixed
- Docker image: jetson-stats' library detection crashed with a traceback in the log
  (`No such file or directory: 'which'`); the distroless image now has a minimal `which`.
  Metrics were not affected.
- Release workflow: container images get their build provenance attestation (missing
  for 1.0.0).

### Changed
- Build requirement setuptools `>=84.2.1`.

## 1.0.0

Support for JetPack 7 (L4T R38/R39, Ubuntu 24.04) and a rework of the exporter.
**Breaking changes** are marked with ⚠️; see "Upgrading from 0.1.x" in the README.

### Fixed
- **Metrics no longer freeze.** 0.1.x closed its jtop connection right after start and
  served the first reading forever (on every JetPack). The exporter now keeps the
  connection open in a background thread and reconnects when the jtop service restarts.
- GPU temperature stuck at -256 (#29): a consequence of the freeze (the GPU sensor is
  offline while the GPU is power-gated, which is often the case at start). Offline
  sensors are now left out instead of being reported as -256.
- Disk metrics in containers (#7): the exporter measures the filesystem given by the new
  `--rootfs` option (like node_exporter's `--path.rootfs`). In Docker, mount the host's
  root (`-v /:/host:ro`) and pass `--rootfs /host`. psutil is no longer used.
- `disk_GB{mountpoint="percent"}` was divided by 1e9.

### Changed
- ⚠️ New metric names following Prometheus conventions (`jetson_*`, base units: hertz,
  bytes, watts, volts, amperes, ratios 0-1; correct labels). The 0.1.x names are still
  available with `--legacy-metrics` (deprecated, will be removed in 2.0).
- ⚠️ Default port is 9101 (was 9100, the port of the official node_exporter).
  `--port 9100` keeps the old behaviour.
- jetson-stats is no longer pinned (`>=4.3.2`), so the exporter works with the version
  already on the device: 4.3.2 on JetPack 6 (unchanged), 7.2.2 or newer on JetPack 7.
  CI checks both lines (install, jtop API, Docker image).
- New metrics: GPU load and power gating, CPU load per core, accelerator engines (NVDEC,
  NVENC, NVJPG, DLA, PVA, OFA, VIC, ...), per-rail power/voltage/current, fan speed and
  RPM, nvpmodel power mode, jetson_clocks, JetPack/L4T/library versions, largest free
  memory block, `jetson_up` (0 when jtop data is missing or stale).
- Command line: `--interval` (float; `--update_period` still works), `--listen-address`,
  `--max-age`, `--reconnect-interval`, `--rootfs`, `--legacy-metrics`, `--log-level`, `--version`. `--logfile_cleanup_interval_hours`
  is accepted but ignored (it never had an effect).
- Installable command `jetson-stats-node-exporter` (`python3 -m jetson_stats_node_exporter`
  still works).
- ⚠️ Docker: ready-made arm64 images on `ghcr.io/laminair/jetson-stats-node-exporter`,
  one per jtop line (`jtop4.3`, `jtop7.2`, `jtop7.3`; jtop needs the same major.minor
  on client and service). The image is distroless (Python only, no shell or package
  manager) and runs as a non-root user by default: give it the host's `jtop` group with
  `--group-add "$(getent group jtop | cut -d: -f3)"`. The `JTOP_VERSION` build argument
  still builds for any other jetson-stats version.
- A clear hint in the log when the jtop socket is not accessible.
- Dependencies: removed `schedule` and `psutil`; prometheus-client `>=0.21`.
- `--reconnect-interval`; a clear error when the port is taken or jetson-stats is missing.
- Container healthcheck follows `--port`/`--listen-address`
  (`python3 -m jetson_stats_node_exporter.healthcheck`).
- Collectors tolerate missing or malformed jtop fields: a bad field drops only its metric.
- Test suite: unit tests per metric on JetPack 6 (jetson-stats 4.x) and JetPack 7 readings,
  robustness, Prometheus conventions (promtool), golden files, comparison with the 0.1.3
  exporter, process and Docker image tests. CI: lint (ruff, mypy, hadolint), Python
  3.10-3.13, oldest dependencies, packaging, jetson-stats 4.3.2/7.2.2/7.3.0/latest,
  Docker on arm64 with vulnerability scan; Dependabot.
- Release automation: a signed `vX.Y.Z` tag runs the full suite, then publishes to PyPI
  (trusted publishing with attestations) and the images to ghcr.io (with build
  provenance and an SBOM per image), after approval. Daily Trivy scans of the
  dependencies and the published images report to the Security tab.
