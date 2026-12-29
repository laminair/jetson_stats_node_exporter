"""Prometheus exporter for NVIDIA Jetson devices, based on jetson-stats (jtop)."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("jetson-stats-node-exporter")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0+unknown"

__author__ = "Herbert Woisetschläger"
