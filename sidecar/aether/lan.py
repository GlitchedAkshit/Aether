"""Finds the devices on this network and keeps checking that they still answer."""

from __future__ import annotations

import asyncio
import logging
import math
import platform
import random
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import discovery, winnet
from .discovery import Facts
from .winnet import Network

log = logging.getLogger("aether.lan")

CHECK_S = 8.0  # How often known devices are pinged between full scans.
MISSES = 2  # Failed checks in a row before a device counts as offline.
PUBLISH_S = 0.12
WORKERS = 48


@dataclass
class Host:
    ip: str
    mac: str = ""
    vendor: str = ""
    kind: str = "unknown"
    facts: Facts = field(default_factory=Facts)
    dns_name: str = ""
    named: bool = False
    latency: float | None = None
    online: bool = True
    misses: int = 0
    beats: int = 0  # Goes up with every answer. The HUD draws a pulse for each.

    @property
    def key(self) -> str:
        return self.mac or self.ip

    @property
    def name(self) -> str:
        return self.facts.friendly or self.facts.host or self.dns_name.split(".")[0]


class Probe:
    """The real network. Tests swap in a fake one."""

    network = staticmethod(winnet.current_network)
    ping = staticmethod(winnet.ping)
    neighbours = staticmethod(winnet.neighbours)
    arp = staticmethod(winnet.arp)
    host_name = staticmethod(winnet.host_name)
    mdns = staticmethod(discovery.browse_mdns)
    ssdp = staticmethod(discovery.browse_ssdp)


class LanScanner:
    def __init__(self, publish: Callable[[dict], None], probe: Probe | None = None) -> None:
        self.publish = publish
        self.probe = probe or Probe()
        self.auto = True
        self.every_s = 120.0
        self.demo = False  # Show an invented network instead of scanning.
        self.demo_if_offline = True
        self.active: Callable[[], bool] = lambda: True
        self.on_change: Callable[[], None] = lambda: None
        self.hosts: dict[str, Host] = {}
        self.net: Network | None = None
        self.state = "idle"
        self.showing_demo = False
        self._scanned_at = -math.inf
        self._wake = asyncio.Event()
        self._asked = False
        self._dirty = False
        self._pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="lan")

    # --- Outside interface --------------------------------------------------

    def scan_now(self) -> None:
        self._asked = True
        self._wake.set()

    def find(self, mac: str) -> str | None:
        """Current address of a device known by MAC."""
        host = self.hosts.get(mac)
        return host.ip if host and mac else None

    def snapshot(self) -> dict:
        own = self.net.address if self.net else ""
        gateway = self.net.gateway if self.net else ""
        ordered = sorted(self.hosts.values(), key=lambda h: tuple(int(p) for p in h.ip.split(".")))
        return {
            "state": self.state,
            "demo": self.showing_demo,
            "subnet": str(self.net.subnet) if self.net else None,
            "devices": [
                {
                    "key": h.key,
                    "ip": h.ip,
                    "mac": h.mac or None,
                    "private_mac": discovery.is_private_mac(h.mac),
                    "name": h.name or None,
                    "vendor": h.facts.maker or h.vendor or None,
                    "model": h.facts.model or None,
                    "kind": "router" if h.ip == gateway else "self" if h.ip == own else h.kind,
                    "latency_ms": h.latency,
                    "online": h.online,
                    "beats": h.beats,
                }
                for h in ordered
            ],
        }

    # --- Loop ----------------------------------------------------------------

    async def run(self) -> None:
        flusher = asyncio.create_task(self._flush())
        try:
            while True:
                if self.active():
                    try:
                        await self._round()
                    except Exception:
                        log.exception("Scan failed")
                        self._set_state("error")
                self._wake.clear()
                if self._asked:
                    continue
                try:
                    await asyncio.wait_for(self._wake.wait(), CHECK_S if self.active() else 0.5)
                except TimeoutError:
                    pass
        finally:
            flusher.cancel()
            self._pool.shutdown(wait=False, cancel_futures=True)

    async def _round(self) -> None:
        net = None if self.demo else await self._call(self.probe.network)
        if net is None and (self.demo or self.demo_if_offline):
            self._demo_round()
            return
        if net != self.net or self.showing_demo:
            self.net, self.hosts, self.showing_demo = net, {}, False
            self._scanned_at = -math.inf
            self._touch()
        if net is None:
            self._set_state("offline")
            return
        due = self.auto and time.monotonic() - self._scanned_at > self.every_s
        if self._asked or due:
            self._asked = False
            await self._scan(net)
        elif self.hosts:
            await self._check(net)

    async def _call(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._pool, fn, *args)

    async def _scan(self, net: Network) -> None:
        self._set_state("scanning")
        started = time.monotonic()
        try:
            self._see(net.address, None, net.mac).facts.host = platform.node()

            async def knock(ip: str) -> None:
                latency = await self._call(self.probe.ping, ip)
                if latency is not None:
                    self._see(ip, latency)

            facts = asyncio.gather(self._call(self.probe.mdns, net.address), self._call(self.probe.ssdp, net.address))
            answered_before = {k: h.beats for k, h in self.hosts.items()}
            await asyncio.gather(*(knock(ip) for ip in net.hosts))
            # The pings made Windows look up every address, so its table now holds
            # MACs, including those of devices that ignore pings.
            for ip, (mac, fresh) in (await self._call(self.probe.neighbours, net.subnet)).items():
                if ip != net.address and (fresh or self._by_ip(ip)):
                    self._learn_mac(ip, mac)
            silent = [h for k, h in self.hosts.items() if h.beats == answered_before.get(k, -1) and h.ip != net.address]
            await self._recheck(silent)
            for host in [h for h in self.hosts.values() if h.mac and not h.vendor]:
                host.vendor = await self._call(discovery.vendor, host.mac)
                self._identify(host)
            for found in await facts:
                for ip, about in found.items():
                    if host := self._by_ip(ip):
                        host.facts.merge(about)
                        self._identify(host)
            await asyncio.gather(*(self._name(h) for h in list(self.hosts.values()) if not h.named))
            await self._check(net)  # Pings sent during the sweep ran slow; measure again.
        finally:
            self._scanned_at = time.monotonic()
            self._set_state("idle")
        log.info("Found %d devices in %.1f s", len(self.hosts), time.monotonic() - started)

    async def _check(self, net: Network) -> None:
        async def check(host: Host) -> None:
            latency = await self._call(self.probe.ping, host.ip)
            if latency is None:
                await self._recheck([host])
            else:
                self._see(host.ip, latency)

        await asyncio.gather(*(check(h) for h in list(self.hosts.values()) if h.ip != net.address))
        if own := self._by_ip(net.address):
            own.beats += 1
        self._touch()

    async def _recheck(self, silent) -> None:
        """No ping reply: ask by ARP, which devices answer even with a firewall on."""

        async def ask(host: Host) -> None:
            if await self._call(self.probe.arp, host.ip):
                host.online, host.misses, host.latency = True, 0, None
                host.beats += 1
            else:
                host.misses += 1
                if host.misses >= MISSES:
                    host.online, host.latency = False, None
            self._touch()

        await asyncio.gather(*(ask(h) for h in silent))

    # --- Bookkeeping -----------------------------------------------------------

    def _by_ip(self, ip: str) -> Host | None:
        return next((h for h in self.hosts.values() if h.ip == ip), None)

    def _see(self, ip: str, latency: float | None, mac: str = "") -> Host:
        host = self._by_ip(ip)
        if host is None:
            host = self.hosts[ip] = Host(ip)
        host.latency, host.online, host.misses = latency, True, 0
        host.beats += 1
        if mac:
            host = self._learn_mac(ip, mac)
        self._touch()
        return host

    def _learn_mac(self, ip: str, mac: str) -> Host:
        host = self._by_ip(ip) or Host(ip, beats=1)
        self.hosts.pop(host.key, None)
        if host.mac and host.mac != mac:
            host = Host(ip, beats=host.beats, latency=host.latency)  # The address moved to another device.
        elif known := self.hosts.get(mac):
            # The same device on a new address: keep what we know about it.
            known.ip, known.latency, known.online, known.misses = ip, host.latency, True, 0
            known.beats = max(known.beats + 1, host.beats)
            host = known
        host.mac = mac
        self.hosts[mac] = host
        self._identify(host)
        self._touch()
        return host

    def _identify(self, host: Host) -> None:
        host.kind = discovery.classify(host.facts, host.dns_name, host.vendor)
        self._touch()

    async def _name(self, host: Host) -> None:
        host.named = True
        if not host.facts.host:
            host.dns_name = discovery.clean(await self._call(self.probe.host_name, host.ip))
            self._identify(host)

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self._touch()

    def _touch(self) -> None:
        self._dirty = True

    async def _flush(self) -> None:
        """Send changes in small batches, so devices appear one by one as found."""
        while True:
            await asyncio.sleep(PUBLISH_S)
            if self._dirty:
                self._dirty = False
                self.publish(self.snapshot())
                self.on_change()

    # --- Demo -------------------------------------------------------------------

    def _demo_round(self) -> None:
        self._asked = False
        if not self.showing_demo:
            self.net, self.showing_demo = DEMO_NETWORK, True
            self.hosts = {
                mac: Host(ip, mac, maker, kind, Facts(friendly=name), latency=latency)
                for ip, mac, maker, kind, name, latency in DEMO_HOSTS
            }
        for host in self.hosts.values():
            if host.latency:
                host.latency = round(max(0.4, host.latency * random.uniform(0.85, 1.2)), 1)
            host.online = host.kind != "printer"
            host.beats += host.online
        self._set_state("idle")
        self._touch()


# 192.0.2.0/24 is reserved for documentation, so none of these can be real.
DEMO_NETWORK = Network("Demo", "192.0.2.10", "02:00:5e:00:00:10", "192.0.2.1", winnet.ipaddress.ip_network("192.0.2.0/24"))
DEMO_HOSTS = (
    ("192.0.2.1", "02:00:5e:00:00:01", "TP-Link", "router", "Router", 1.8),
    ("192.0.2.10", "02:00:5e:00:00:10", "Intel", "self", "This PC", 0.0),
    ("192.0.2.21", "02:00:5e:00:00:21", "Sony", "tv", "BRAVIA 55", 4.2),
    ("192.0.2.30", "02:00:5e:00:00:30", "Signify", "light", "Hue Bridge", 2.6),
    ("192.0.2.41", "02:00:5e:00:00:41", "Espressif", "smart", "Fan plug", 11.0),
    ("192.0.2.52", "02:00:5e:00:00:52", "Google", "speaker", "Nest Mini", 7.5),
    ("192.0.2.63", "02:00:5e:00:00:63", "", "phone", "Pixel 9", 48.0),
    ("192.0.2.64", "02:00:5e:00:00:64", "", "phone", "iPhone", 96.0),
    ("192.0.2.70", "02:00:5e:00:00:70", "HP", "printer", "OfficeJet", 9.0),
    ("192.0.2.80", "02:00:5e:00:00:80", "ASUSTek", "computer", "Tower PC", 3.1),
)
