"""The few Windows networking calls the scanner needs. None require admin rights."""

from __future__ import annotations

import ctypes
import ipaddress
import socket
import time
from ctypes import wintypes
from dataclasses import dataclass

import psutil

from .telemetry import primary_interface

_ip = ctypes.WinDLL("iphlpapi")
_ip.IcmpCreateFile.restype = wintypes.HANDLE
_ip.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
_ip.IcmpSendEcho.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, ctypes.c_char_p, wintypes.WORD,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
]
_ip.IcmpSendEcho.restype = wintypes.DWORD
_ip.SendARP.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]
_ip.GetIpNetTable2.argtypes = [wintypes.USHORT, ctypes.POINTER(ctypes.c_void_p)]
_ip.FreeMibTable.argtypes = [ctypes.c_void_p]
_ip.GetBestRoute.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]

INCOMPLETE, REACHABLE = 1, 5
INVALID_HANDLE = wintypes.HANDLE(-1).value


class _EchoReply(ctypes.Structure):
    _fields_ = [
        ("address", wintypes.DWORD), ("status", wintypes.DWORD), ("rtt", wintypes.DWORD),
        ("size", wintypes.USHORT), ("reserved", wintypes.USHORT), ("data", ctypes.c_void_p),
        ("options", ctypes.c_byte * 16),
    ]


class _Neighbour(ctypes.Structure):  # MIB_IPNET_ROW2
    _fields_ = [
        ("family", wintypes.USHORT), ("port", wintypes.USHORT), ("ipv4", ctypes.c_ubyte * 4),
        ("ipv6_rest", ctypes.c_ubyte * 20), ("interface", wintypes.ULONG), ("luid", ctypes.c_uint64),
        ("mac", ctypes.c_ubyte * 32), ("mac_length", wintypes.ULONG), ("state", ctypes.c_int),
        ("flags", ctypes.c_ubyte), ("reachability", wintypes.ULONG),
    ]


@dataclass(frozen=True)
class Network:
    interface: str
    address: str
    mac: str
    gateway: str
    subnet: ipaddress.IPv4Network

    @property
    def broadcast(self) -> str:
        return str(self.subnet.broadcast_address)

    @property
    def hosts(self) -> list[str]:
        return [str(h) for h in self.subnet.hosts() if str(h) != self.address]


def _dword(address: str) -> int:
    return int.from_bytes(socket.inet_aton(address), "little")


def _mac(raw) -> str:
    return ":".join(f"{b:02x}" for b in raw[:6])


def scan_range(address: str, netmask: str) -> ipaddress.IPv4Network | None:
    """The subnet to scan, or None if this is not a private network. Big networks
    are cut down to the /24 around this PC, so a sweep never floods an office."""
    network = ipaddress.ip_network(f"{address}/{netmask}", strict=False)
    home = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    if not any(network.subnet_of(n) for n in home):
        return None
    if network.prefixlen < 22:
        network = ipaddress.ip_network(f"{address}/24", strict=False)
    return network


def current_network() -> Network | None:
    name, address = primary_interface()
    if not name or not address:
        return None
    entries = psutil.net_if_addrs()[name]
    netmask = next((e.netmask for e in entries if e.address == address), None)
    mac = next((e.address.replace("-", ":").lower() for e in entries if e.family == psutil.AF_LINK), "")
    subnet = scan_range(address, netmask) if netmask else None
    if subnet is None:
        return None
    route = (wintypes.DWORD * 14)()
    gateway = ""
    if _ip.GetBestRoute(_dword("8.8.8.8"), 0, route) == 0:
        gateway = socket.inet_ntoa(int(route[3]).to_bytes(4, "little"))
    return Network(name, address, mac, gateway, subnet)


def ping(address: str, timeout_ms: int = 700) -> float | None:
    """Round trip in milliseconds, or None without an answer."""
    handle = _ip.IcmpCreateFile()
    if handle in (None, INVALID_HANDLE):
        return None
    try:
        payload = b"aether"
        reply = ctypes.create_string_buffer(ctypes.sizeof(_EchoReply) + len(payload) + 64)
        started = time.perf_counter()
        answers = _ip.IcmpSendEcho(handle, _dword(address), payload, len(payload), None, reply, len(reply), timeout_ms)
        measured = (time.perf_counter() - started) * 1000
        echo = _EchoReply.from_buffer(reply)
        # "Host unreachable" also counts as an answer, but comes from another machine.
        if not answers or echo.status != 0 or echo.address != _dword(address):
            return None
        # Windows rounds to whole milliseconds, too coarse for a LAN. Use our own
        # clock for the fraction only, since it includes thread wake-up time.
        return round(min(max(measured, echo.rtt - 1.0, 0.1), echo.rtt + 1.0), 1)
    finally:
        _ip.IcmpCloseHandle(handle)


def neighbours(subnet: ipaddress.IPv4Network) -> dict[str, tuple[str, bool]]:
    """{ip: (mac, fresh)} from Windows' own address table. fresh means the device
    answered an ARP request in the last half minute, which finds phones and PCs
    that ignore pings. The rest may have left."""
    table = ctypes.c_void_p()
    if _ip.GetIpNetTable2(socket.AF_INET, ctypes.byref(table)) != 0:
        return {}
    try:
        count = wintypes.ULONG.from_address(table.value).value
        rows = (_Neighbour * count).from_address(table.value + 8)
        found = {}
        for row in rows:
            address = ipaddress.IPv4Address(bytes(row.ipv4))
            # An odd first byte marks a multicast address, not a device.
            if row.state > INCOMPLETE and row.mac_length == 6 and address in subnet and not row.mac[0] & 1:
                found[str(address)] = (_mac(row.mac), row.state == REACHABLE)
        return found
    finally:
        _ip.FreeMibTable(table)


def arp(address: str) -> str | None:
    """Ask one address directly for its MAC. Takes about 3 s when nobody answers."""
    raw = (ctypes.c_ubyte * 8)()
    length = wintypes.ULONG(6)
    if _ip.SendARP(_dword(address), 0, raw, ctypes.byref(length)) != 0 or length.value != 6:
        return None
    return _mac(raw)


def host_name(address: str) -> str:
    """Asks DNS first, then the device itself (NetBIOS or LLMNR). Can take seconds."""
    try:
        name = socket.gethostbyaddr(address)[0]
    except OSError:
        return ""
    return "" if name == address else name


def send_magic_packet(mac: str, broadcast: str | None) -> None:
    """Wake-on-LAN: six 0xFF bytes, then the MAC sixteen times."""
    packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in {broadcast or "255.255.255.255", "255.255.255.255"}:
            for port in (9, 7):
                s.sendto(packet, (target, port))
