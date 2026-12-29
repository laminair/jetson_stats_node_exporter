# Jetson Stats Node Exporter

Prometheus exporter for NVIDIA Jetson devices (AGX Orin, Orin NX/Nano, Xavier, ...),
built on [jetson-stats](https://github.com/rbonghi/jetson_stats) (jtop). It exports
what jtop knows about the device: CPU, GPU, memory, memory controller, accelerator
engines, power rails, temperatures, fan, root disk, power mode and release information.

| JetPack | L4T | Ubuntu | jetson-stats | Status |
|---|---|---|---|---|
| 7.x | R38, R39 | 24.04 | 7.2.2 or newer | supported, tested on hardware with JetPack 7.2.2 |
| 6.x | R36 | 22.04 | 4.3.2 (usual) or 7.x | supported; compatibility with jetson-stats 4.3.2 checked in CI |
| 5.x and older | R35 | 20.04 | | not supported by 1.x (Python 3.8); use 0.0.6 |

It runs well on its own. If you also run the official
[node_exporter](https://github.com/prometheus/node_exporter) (network, filesystems,
kernel statistics), use both: this exporter adds the Jetson specific parts that
node_exporter cannot see, and it uses port 9101 so both fit on the same host.

Upgrading from 0.1.x? See [Upgrading from 0.1.x](#upgrading-from-01x). 0.1.x served
frozen values (the first reading after start) on every JetPack; 1.0 fixes that.

## Installation

The exporter talks to the jtop service (`jtop.service`, socket `/run/jtop.sock`), so
jetson-stats must be installed and running on the device. Check with `jtop --version`.

**The jtop client used by the exporter must have the same version as the jtop service**,
otherwise jtop refuses to connect. The exporter accepts any jetson-stats from 4.3.2 on,
so it uses whatever version the device already has.

### JetPack 6: next to the system jetson-stats (as with 0.1.x)

On JetPack 6, jetson-stats is usually installed system-wide (`sudo pip3 install jetson-stats`).
Install the exporter the same way; pip keeps the installed jetson-stats version:

```bash
sudo pip3 install jetson-stats-node-exporter
```

### JetPack 7 (and JetPack 6): in a virtual environment

Ubuntu 24.04 (JetPack 7) does not allow `pip install` into the system Python. Use a
virtual environment and pin jetson-stats to the version of the jtop service:

```bash
sudo python3 -m venv /opt/jetson-stats-node-exporter
sudo /opt/jetson-stats-node-exporter/bin/pip install jetson-stats-node-exporter \
    "jetson-stats==$(jtop --version | cut -d' ' -f2)"
/opt/jetson-stats-node-exporter/bin/jetson-stats-node-exporter --version
```

This also works with jetson-stats 4.3.2: inside a virtual environment its installer only
installs the client and leaves the jtop service of the host alone. To install from a git
checkout instead, replace the package name with the path of the checkout.

### Run as a systemd service

`/etc/systemd/system/jetson-stats-node-exporter.service`:

```ini
[Unit]
Description=Jetson Stats Node Exporter (Prometheus)
Wants=jtop.service network-online.target
After=jtop.service network-online.target

[Service]
# virtualenv install; for a system-wide install (JetPack 6): /usr/local/bin/jetson-stats-node-exporter
ExecStart=/opt/jetson-stats-node-exporter/bin/jetson-stats-node-exporter --port 9101
# No root needed: membership in the jtop group gives access to /run/jtop.sock
DynamicUser=yes
SupplementaryGroups=jtop
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now jetson-stats-node-exporter
curl -s localhost:9101/metrics | grep jetson_up    # jetson_up 1.0
```

### Run with Docker

The image must contain the same jtop version as the host, so build it on the device:

```bash
git clone https://github.com/laminair/jetson_stats_node_exporter.git
cd jetson_stats_node_exporter
docker build --build-arg JTOP_VERSION=$(jtop --version | cut -d' ' -f2) -t jetson-stats-node-exporter .
docker run -d --name jetson-stats-node-exporter --restart unless-stopped \
    -p 9101:9101 -v /run/jtop.sock:/run/jtop.sock -v /:/host:ro \
    jetson-stats-node-exporter --rootfs /host
```

docker compose:

```yaml
services:
  jetson-stats-node-exporter:
    build:
      context: ./jetson_stats_node_exporter
      args:
        JTOP_VERSION: "7.3.0"   # output of: jtop --version
    restart: unless-stopped
    ports:
      - "9101:9101"
    volumes:
      - /run/jtop.sock:/run/jtop.sock
      - /:/host:ro
    command: ["--rootfs", "/host"]
```

`-v /:/host:ro` with `--rootfs /host` makes the disk metrics describe the host's root
filesystem instead of the container's (issue #7). Without it everything else works, but
`jetson_disk_root_*` shows the container.

### Options

```
jetson-stats-node-exporter [--listen-address 0.0.0.0] [--port 9101] [--interval 1]
                           [--max-age 15] [--reconnect-interval 10] [--rootfs /]
                           [--legacy-metrics] [--log-level INFO]
```

| Option | Default | Meaning |
|---|---|---|
| `--listen-address` | `0.0.0.0` | Address to listen on (e.g. `127.0.0.1` or a VPN address) |
| `--port` | `9101` | Port for `/metrics` |
| `--interval` | `1` | jtop sampling interval in seconds (at least 0.5). `--update_period` still works |
| `--max-age` | `15` | Readings older than this are not exported and `jetson_up` becomes 0 |
| `--reconnect-interval` | `10` | Seconds to wait before reconnecting after the jtop service went away |
| `--rootfs` | `/` | Filesystem reported as `jetson_disk_root_*`; in a container the path where the host's / is mounted |
| `--legacy-metrics` | off | Also export the 0.1.x metric names (deprecated) |
| `--log-level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

## Prometheus

```yaml
scrape_configs:
  - job_name: jetson
    static_configs:
      - targets: ["jetson.example:9101"]
```

Useful alert expressions:

```yaml
- alert: JetsonNoData           # exporter runs, but jtop gives no (fresh) data
  expr: jetson_up == 0
  for: 5m
- alert: JetsonHot              # Orin modules throttle at about 99 °C junction temperature
  expr: jetson_temperature_celsius{sensor="tj"} > 85
  for: 5m
```

## Metrics

All values in base units: hertz, bytes, watts, volts, amperes, seconds, ratios 0-1.

| Metric | Labels | Meaning |
|---|---|---|
| `jetson_up` | | 1 if a fresh jtop reading is available (always present) |
| `jetson_info` | model, module, soc, cuda_arch, l4t, jetpack | board and release (value 1) |
| `jetson_library_info` | library, version | CUDA, cuDNN, TensorRT, VPI, OpenCV |
| `jetson_cpu_online` | cpu | 1 if the core is online |
| `jetson_cpu_load_ratio` | cpu | core load |
| `jetson_cpu_frequency_hertz` / `_min_hertz` / `_max_hertz` | cpu | core clock and governor limits |
| `jetson_gpu_load_ratio` | gpu | GPU load |
| `jetson_gpu_frequency_hertz` / `_min_hertz` / `_max_hertz` | gpu | GPU clock and limits |
| `jetson_gpu_railgated` | gpu | 1 while the GPU is power-gated (idle, switched off) |
| `jetson_memory_ram_{total,used,free,available,buffers,cached}_bytes` | | RAM (shared by CPU and GPU); `available` needs jetson-stats 7 |
| `jetson_memory_swap_{total,used,cached}_bytes` | | swap (incl. zram) |
| `jetson_memory_gpu_bytes` | | memory allocated by the GPU (NvMap) |
| `jetson_memory_largest_free_block_bytes` | | largest free contiguous block (fragmentation) |
| `jetson_emc_frequency_hertz` / `_max_hertz` | | memory controller clock |
| `jetson_emc_load_ratio` | | memory bandwidth use |
| `jetson_engine_online` / `jetson_engine_frequency_hertz` | group, engine | NVDEC, NVENC, NVJPG, DLA, PVA, OFA, VIC, APE, SE |
| `jetson_rail_power_watts` / `_average_watts` | rail | power per rail (online rails) |
| `jetson_rail_voltage_volts` / `jetson_rail_current_amperes` | rail | |
| `jetson_power_total_watts` / `_average_watts` | | total as computed by jtop |
| `jetson_temperature_celsius` | sensor | online sensors only, see below |
| `jetson_fan_speed_ratio` / `jetson_fan_rpm` | fan, index | |
| `jetson_disk_root_{total,used,available}_bytes` | | root filesystem (`--rootfs`; `available` as in `df`) |
| `jetson_power_mode` | mode | nvpmodel mode, value = mode id as shown by `nvpmodel -q` |
| `jetson_clocks_enabled` | | 1 if jetson_clocks pins the clocks |
| `jetson_uptime_seconds` | | |

**Temperatures:** sensors that are switched off are left out (jtop reports them as
-256). The GPU and CV sensors are off while their power rail is gated, that is whenever
the GPU is idle, so `sensor="gpu"` comes and goes. Use `sensor="tj"` (junction
temperature, the hottest point of the chip) for alerts.

Which rails, engines and sensors exist depends on the module, e.g. `VDD_GPU_SOC` and
`VDD_CPU_CV` on AGX modules, `VDD_IN`, `VDD_CPU_GPU_CV` and `VDD_SOC` on Orin NX/Nano.

## Upgrading from 0.1.x

1. The default port changed from 9100 to 9101. Pass `--port 9100` to keep the old port,
   or update the Prometheus target.
2. jetson-stats is no longer pinned to 4.3.2: on JetPack 6 nothing changes (4.3.2 keeps
   working), on JetPack 7 install next to jetson-stats 7.2.2 or newer (see Installation).
3. Metric names changed. Start with `--legacy-metrics` to export the old names next to
   the new ones while you move your dashboards, then drop the flag. In legacy mode the
   old series are exported unchanged, except for these value fixes: values are current,
   offline temperatures are left out instead of -256, and `disk_GB{mountpoint="percent"}`
   is a percentage. Docker users: add `-v /:/host:ro` and `--rootfs /host` for host disk values.

| 0.1.x | 1.0 |
|---|---|
| `cpu_Hz{core,statistic="freq"}` (kHz) | `jetson_cpu_frequency_hertz{cpu}` (Hz) |
| `cpu_Hz{core,statistic="min_freq"/"max_freq"}` | `jetson_cpu_frequency_min_hertz` / `_max_hertz` |
| `cpu_Hz{core,statistic="val"}` (idle %) | `1 - jetson_cpu_load_ratio{cpu}` |
| `gpu_utilization_percentage_Hz{statistic=<gpu>,nvidia_gpu="freq"}` (kHz) | `jetson_gpu_frequency_hertz{gpu}`; load: `jetson_gpu_load_ratio` |
| `ram_kB{statistic="total"/"used"/"free"/"buffers"/"cached"}` | `jetson_memory_ram_*_bytes` |
| `ram_kB{statistic="lfb"}` (4 MiB blocks) | `jetson_memory_largest_free_block_bytes` |
| `gpuram_kB{statistic=<gpu>,nvidia_gpu="mem"}` | `jetson_memory_gpu_bytes` |
| `swap_kB{statistic=...}` | `jetson_memory_swap_*_bytes` |
| `emc_Hz{statistic="total"}` (current, kHz) | `jetson_emc_frequency_hertz` |
| `emc_Hz{statistic="used"}` (max, kHz) | `jetson_emc_frequency_max_hertz` |
| `temperature_C{statistic=<sensor>}` | `jetson_temperature_celsius{sensor}` |
| `integrated_power{statistic="power",machine_part=<rail>}` (mW) | `jetson_rail_power_watts{rail}` |
| `integrated_power{statistic="voltage"/"current",...}` (mV/mA) | `jetson_rail_voltage_volts` / `jetson_rail_current_amperes` |
| `integrated_power_mW{statistic="power"/"avg_power"}` | `jetson_power_total_watts` / `_average_watts` |
| `disk_GB{mountpoint="total"/"used"/"free"}` | `jetson_disk_root_{total,used,available}_bytes` |
| `uptime_s{statistic="alive"}` | `jetson_uptime_seconds` |

## Troubleshooting

- **`jetson_up 0`**, log shows `jtop connection failed`: is the jtop service running
  (`systemctl status jtop`)? Is the exporter allowed to open `/run/jtop.sock` (root or
  group `jtop`)? A message about a version mismatch means the jetson-stats version in
  the exporter's environment differs from the service: reinstall with the pinned
  version, or restart `jtop.service` after a jetson-stats upgrade.
- **No GPU temperature** while idle: expected, see Temperatures.
- **Port already in use**: node_exporter uses 9100; this exporter defaults to 9101.
- **`NvRmMemMgrInit failed` / `Host1x Emulated Syncpoint not supported` in the log** at
  start: printed by `vulkaninfo`, which jtop runs once to detect the installed libraries.
  Harmless.

## Development

```bash
uv sync
uv run pytest                 # everything except the Docker tests
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

No Jetson is needed: a fake jtop client (`tests/fakes/jtop`) serves recorded jtop
readings in the formats of jetson-stats 7.x (JetPack 7) and 4.x (JetPack 6) from
`tests/fixtures/`. The suite:

| Directory | What it checks |
|---|---|
| `tests/unit` | every metric per fixture; robustness (each field of each fixture removed or replaced by a wrong type, one at a time); Prometheus naming conventions and `promtool check metrics` (if installed); README metrics table vs. exported metrics; golden files with the complete output; CLI, healthcheck, jtop connection handling |
| `tests/compat` | `--legacy-metrics` against the unchanged 0.1.3 exporter (`tests/reference`) on the same readings: same series, values, types |
| `tests/integration` | the exporter as a process: HTTP, changing values, jtop outage and recovery, missing jetson-stats, signals, port conflicts, invalid arguments |
| `tests/docker` | the image: metadata, jtop version, healthcheck (incl. jtop outage, other port), `--rootfs`, read-only/non-root runtime, graceful stop |

Golden files: after an intended change of the output, regenerate them and review the diff:

```bash
UPDATE_GOLDEN=1 uv run pytest tests/unit/test_golden.py && git diff tests/golden
```

Docker tests (run in CI for jetson-stats 4.3.2 and 7.3.0):

```bash
docker build --build-arg JTOP_VERSION=7.3.0 -t jsne:test .
JSNE_IMAGE=jsne:test JSNE_JTOP_VERSION=7.3.0 uv run pytest -m docker
```

CI (`.github/workflows/ci.yml`) also runs the suite on Python 3.10 to 3.13 and with the
oldest supported dependencies, checks the package, installs the exporter with
jetson-stats 4.3.2, 7.2.2, 7.3.0 and the latest release, and scans the image.

To capture a new fixture on a device, store the dict returned by
`jetson_stats_node_exporter.source.take_snapshot()` as JSON; remove serial numbers and
replace the board model and module with placeholders.

## Credits

Originally based on [lipovsek/jetson_prometheus_exporter](https://github.com/lipovsek/jetson_prometheus_exporter) (tegrastats).
