import asyncio
import ipaddress

import pytest
from zeroconf import DNSOutgoing, DNSPointer, DNSText

from aether.discovery import Facts, classify, clean, description_url, is_private_mac, read_description, read_mdns, vendor
from aether.lan import DEMO_HOSTS, LanScanner
from aether.winnet import Network, scan_range

NET = Network("Wi-Fi", "192.168.77.8", "10:00:00:00:00:08", "192.168.77.1", ipaddress.ip_network("192.168.77.0/28"))


class FakeProbe:
    """A small network whose devices can come, go and refuse pings."""

    def __init__(self):
        self.net = NET
        self.pings = {"192.168.77.1": 2.0, "192.168.77.5": 9.0}
        self.macs = {"192.168.77.1": "10:00:00:00:00:01", "192.168.77.5": "10:00:00:00:00:05", "192.168.77.7": "10:00:00:00:00:07"}

    def network(self): return self.net
    def ping(self, ip): return self.pings.get(ip)
    def neighbours(self, subnet): return {ip: (mac, True) for ip, mac in self.macs.items()}
    def arp(self, ip): return self.macs.get(ip)
    def host_name(self, ip): return "nas.home" if ip.endswith(".5") else ""
    def mdns(self, address): return {"192.168.77.7": Facts(friendly="Anna's iPhone")}
    def ssdp(self, address): return {}


def scanner(probe):
    sent = []
    return LanScanner(sent.append, probe), sent


def by_ip(s):
    return {d["ip"]: d for d in s.snapshot()["devices"]}


def test_finds_devices_including_ones_that_ignore_pings():
    async def run():
        s, _ = scanner(FakeProbe())
        await s._round()
        found = by_ip(s)
        assert set(found) == {"192.168.77.1", "192.168.77.5", "192.168.77.7", "192.168.77.8"}
        assert found["192.168.77.1"]["kind"] == "router" and found["192.168.77.8"]["kind"] == "self"
        assert found["192.168.77.5"]["name"] == "nas" and found["192.168.77.5"]["latency_ms"] == 9.0
        phone = found["192.168.77.7"]
        assert phone["online"] and phone["latency_ms"] is None and phone["kind"] == "phone"
        assert s.state == "idle"

    asyncio.run(run())


def test_device_goes_offline_after_two_misses_and_comes_back():
    async def run():
        probe = FakeProbe()
        s, _ = scanner(probe)
        await s._round()
        probe.pings.pop("192.168.77.5")
        mac = probe.macs.pop("192.168.77.5")
        await s._round()
        assert by_ip(s)["192.168.77.5"]["online"], "one miss is not enough"
        await s._round()
        assert not by_ip(s)["192.168.77.5"]["online"]
        probe.pings["192.168.77.5"], probe.macs["192.168.77.5"] = 4.0, mac
        await s._round()
        assert by_ip(s)["192.168.77.5"]["online"]

    asyncio.run(run())


def test_a_device_that_changes_address_stays_one_device():
    async def run():
        probe = FakeProbe()
        s, _ = scanner(probe)
        await s._round()
        probe.pings["192.168.77.9"] = probe.pings.pop("192.168.77.5")
        probe.macs["192.168.77.9"] = probe.macs.pop("192.168.77.5")
        s.scan_now()
        await s._round()
        matches = [d for d in s.snapshot()["devices"] if d["mac"] == "10:00:00:00:00:05"]
        assert [d["ip"] for d in matches] == ["192.168.77.9"] and matches[0]["name"] == "nas"
        assert s.find("10:00:00:00:00:05") == "192.168.77.9"

    asyncio.run(run())


def test_no_scan_until_asked_when_auto_is_off():
    async def run():
        s, _ = scanner(FakeProbe())
        s.auto = False
        await s._round()
        assert s.snapshot()["devices"] == []
        s.scan_now()
        await s._round()
        assert len(s.snapshot()["devices"]) == 4

    asyncio.run(run())


def test_demo_network_is_labelled_and_replaced_by_a_real_one():
    async def run():
        probe = FakeProbe()
        probe.net = None
        s, _ = scanner(probe)
        await s._round()
        assert s.snapshot()["demo"] and len(s.snapshot()["devices"]) == len(DEMO_HOSTS)
        probe.net = NET
        await s._round()
        assert not s.snapshot()["demo"] and "192.0.2.21" not in by_ip(s)

    asyncio.run(run())


@pytest.mark.parametrize(
    "address, mask, expected",
    [
        ("192.168.77.8", "255.255.255.0", "192.168.77.0/24"),
        ("10.20.30.40", "255.0.0.0", "10.20.30.0/24"),  # An office-sized network is cut down.
        ("172.20.10.2", "255.255.255.240", "172.20.10.0/28"),
        ("81.2.69.160", "255.255.255.0", None),  # Public addresses are never scanned.
    ],
)
def test_scan_range(address, mask, expected):
    found = scan_range(address, mask)
    assert (str(found) if found else None) == expected


def test_description_is_only_fetched_from_the_device_that_sent_it():
    reply = b"HTTP/1.1 200 OK\r\nLOCATION: http://%s/d.xml\r\n\r\n"
    assert description_url(reply % b"192.168.77.10:52323", "192.168.77.10") == "http://192.168.77.10:52323/d.xml"
    for bad in (b"192.168.77.1:80", b"evil.example:80", b"user@evil.example:80", b"192.168.77.10@evil.example:80", b"[bad"):
        assert description_url(reply % bad, "192.168.77.10") is None


def test_reads_descriptions_and_mdns():
    facts = read_description("<friendlyName>TV &amp; Sound\n</friendlyName><manufacturer>Sony</manufacturer><modelName>KD-55</modelName>")
    assert (facts.friendly, facts.maker, facts.model) == ("TV & Sound", "Sony", "KD-55")

    packet = DNSOutgoing(0x8400)
    name = "abc._googlecast._tcp.local."
    packet.add_answer_at_time(DNSPointer("_googlecast._tcp.local.", 12, 1, 120, name), 0)
    packet.add_answer_at_time(DNSText(name, 16, 0x8001, 120, b"\x0afn=Kitchen\x00"[:11] + b"\x0cmd=Nest Mini"), 0)
    facts = read_mdns(packet.packets()[0])
    assert facts.friendly == "Kitchen" and facts.model == "Nest Mini" and facts.services == {"googlecast"}
    assert read_mdns(b"\x00\x01garbage").friendly == ""


def test_vendor_and_kind():
    assert vendor("ac:9b:0a:11:22:33") == "Sony"
    assert is_private_mac("26:aa:bb:cc:dd:ee") and vendor("26:aa:bb:cc:dd:ee") == ""
    assert classify(Facts(model="BRAVIA 4K"), "", "Sony") == "tv"
    assert classify(Facts(), "", "Espressif") == "smart"
    assert classify(Facts(), "", "") == "unknown"
    assert clean("a\x00b\x1b[31m  c" + "x" * 100) == ("a b [31m c" + "x" * 100)[:48]
