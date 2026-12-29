"""jetson-stats-node-exporter: Prometheus metrics for NVIDIA Jetson from the jtop service."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

from prometheus_client import REGISTRY, start_http_server

from . import __version__
from .collector import JetsonCollector
from .legacy import LegacyCollector
from .source import JtopSource

log = logging.getLogger("jetson_stats_node_exporter")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jetson-stats-node-exporter", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--listen-address", default="0.0.0.0", help="address to listen on (default: 0.0.0.0)")
    parser.add_argument(
        "--port",
        type=int,
        default=9101,
        help="port for /metrics (default: 9101; 0.1.x used 9100, the node_exporter port)",
    )
    parser.add_argument(
        "--interval",
        "--update-period",
        "--update_period",
        dest="interval",
        type=float,
        default=1.0,
        help="jtop sampling interval in seconds, at least 0.5 (default: 1)",
    )
    parser.add_argument(
        "--max-age",
        type=float,
        default=15.0,
        help="readings older than this many seconds are not exported; jetson_up becomes 0 (default: 15)",
    )
    parser.add_argument(
        "--reconnect-interval",
        type=float,
        default=10.0,
        help="seconds to wait before reconnecting to the jtop service (default: 10)",
    )
    parser.add_argument(
        "--rootfs",
        "--path.rootfs",
        dest="rootfs",
        default="/",
        help="mount point of the filesystem reported as jetson_disk_root_* (default: /; "
        "in a container: where the host's / is mounted, e.g. /host)",
    )
    parser.add_argument(
        "--legacy-metrics",
        action="store_true",
        help="also export the metric names of 0.1.x (cpu_Hz, ram_kB, temperature_C, ...)",
    )
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"], type=str.upper)
    # Accepted so that 0.1.x service files keep working; it never had an effect.
    parser.add_argument(
        "--logfile_cleanup_interval_hours",
        "--logfile-cleanup-interval-hours",
        dest="logfile_cleanup_interval_hours",
        type=int,
        default=None,
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args(argv)
    if args.interval < 0.5:
        parser.error("--interval must be at least 0.5 seconds (jtop limit)")
    if args.reconnect_interval <= 0 or args.max_age <= 0:
        parser.error("--reconnect-interval and --max-age must be positive")
    if not 0 < args.port < 65536:
        parser.error("--port must be between 1 and 65535")
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.logfile_cleanup_interval_hours is not None:
        log.warning("--logfile_cleanup_interval_hours is ignored and will be removed")

    source = JtopSource(interval=args.interval, retry=args.reconnect_interval, rootfs=args.rootfs)
    REGISTRY.register(JetsonCollector(source.snapshot, max_age=args.max_age))
    if args.legacy_metrics:
        log.warning("--legacy-metrics: also exporting the 0.1.x metric names (deprecated, see README)")
        REGISTRY.register(LegacyCollector(source.snapshot, max_age=args.max_age))
    try:
        start_http_server(args.port, addr=args.listen_address)
    except OSError as exc:
        log.error("cannot listen on %s:%d: %s", args.listen_address, args.port, exc)
        sys.exit(1)
    source.start()
    log.info("jetson-stats-node-exporter %s listening on %s:%d", __version__, args.listen_address, args.port)

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    stop.wait()


if __name__ == "__main__":
    main()
