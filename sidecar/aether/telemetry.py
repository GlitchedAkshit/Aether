"""Live host telemetry: CPU, memory, NVIDIA GPU and network throughput."""

from __future__ import annotations

import logging
import platform
import socket
import time

import psutil

log = logging.getLogger("aether.telemetry")


class GpuProbe:
    """NVIDIA readings through NVML. Reports None on machines without one."""

    def __init__(self) -> None:
        self._nvml = None
        self._handle = None
        self.name: str | None = None
        try:
            import pynvml

            pynvml.nvmlInit()
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            name = pynvml.nvmlDeviceGetName(self._handle)
            self.name = name.decode() if isinstance(name, bytes) else name
            self._nvml = pynvml
        except Exception as exc:  # NVML raises its own types, plus OSError for a missing DLL
            log.info("No NVIDIA GPU telemetry: %s", exc)

    def read(self) -> dict | None:
        nvml = self._nvml
        if nvml is None:
            return None
        try:
            memory = nvml.nvmlDeviceGetMemoryInfo(self._handle)
            return {
                "name": self.name,
                "load": float(nvml.nvmlDeviceGetUtilizationRates(self._handle).gpu),
                "temp_c": int(nvml.nvmlDeviceGetTemperature(self._handle, nvml.NVML_TEMPERATURE_GPU)),
                "vram_used": int(memory.used),
                "vram_total": int(memory.total),
            }
        except nvml.NVMLError as exc:
            log.debug("GPU read failed: %s", exc)
            return None


def primary_interface() -> tuple[str | None, str | None]:
    """(adapter name, local IPv4) of the adapter that carries internet traffic.

    connect() on a UDP socket only picks a route. No packet is sent.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            address = probe.getsockname()[0]
    except OSError:
        return None, None
    for name, entries in psutil.net_if_addrs().items():
        if any(e.family == socket.AF_INET and e.address == address for e in entries):
            return name, address
    return None, address


class Telemetry:
    INTERFACE_REFRESH_S = 10.0

    def __init__(self) -> None:
        self.gpu = GpuProbe()
        self.host = platform.node()
        self._interface: str | None = None
        self._address: str | None = None
        self._interface_t = float("-inf")
        self._net_prev: tuple[str, float, int, int] | None = None
        psutil.cpu_percent(interval=None)  # The first call only sets the baseline.

    def read(self) -> dict:
        now = time.perf_counter()
        if now - self._interface_t > self.INTERFACE_REFRESH_S:
            self._interface, self._address = primary_interface()
            self._interface_t = now
        memory = psutil.virtual_memory()
        return {
            "host": self.host,
            "cpu": {"load": psutil.cpu_percent(interval=None), "threads": psutil.cpu_count()},
            "ram": {"used": memory.total - memory.available, "total": memory.total, "load": memory.percent},
            "gpu": self.gpu.read(),
            "net": self._net(now),
        }

    def _net(self, now: float) -> dict:
        down = up = 0.0
        name = self._interface
        counters = psutil.net_io_counters(pernic=True).get(name) if name else None
        if name and counters:
            if self._net_prev and self._net_prev[0] == name:
                _, t, recv, sent = self._net_prev
                dt = max(now - t, 1e-3)
                down = max(0.0, (counters.bytes_recv - recv) / dt)
                up = max(0.0, (counters.bytes_sent - sent) / dt)
            self._net_prev = (name, now, counters.bytes_recv, counters.bytes_sent)
        return {"interface": name, "address": self._address, "down_bps": round(down), "up_bps": round(up)}
