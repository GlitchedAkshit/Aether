"""Works out what each device is: mDNS, SSDP and the IEEE vendor list.

Everything heard here comes from other machines, so it is treated as untrusted:
text is cleaned and shortened, packets are size-limited, and a description page is
only fetched from the device that announced it.
"""

from __future__ import annotations

import logging
import re
import socket
import time
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import urlsplit

import httpx
import netaddr
from zeroconf import DNSAddress, DNSIncoming, DNSOutgoing, DNSPointer, DNSQuestion, DNSService, DNSText

log = logging.getLogger("aether.discovery")

MDNS = ("224.0.0.251", 5353)
SSDP = ("239.255.255.250", 1900)
SERVICES = (
    "_googlecast", "_androidtvremote2", "_airplay", "_raop", "_companion-link", "_hap", "_hue", "_matter",
    "_spotify-connect", "_sonos", "_ipp", "_printer", "_pdl-datastream", "_smb", "_workstation", "_ssh",
    "_home-assistant", "_shelly", "_esphomelib", "_wled",
)
DESCRIPTION_LIMIT = 64 * 1024
PTR, IN, QUERY = 12, 1, 0


@dataclass
class Facts:
    """What a device says about itself."""

    friendly: str = ""
    host: str = ""
    maker: str = ""
    model: str = ""
    services: set[str] = field(default_factory=set)

    def merge(self, other: Facts) -> None:
        for name in ("friendly", "host", "maker", "model"):
            setattr(self, name, getattr(self, name) or getattr(other, name))
        self.services |= other.services


def clean(text: str, limit: int = 48) -> str:
    text = "".join(c if c.isprintable() else " " for c in text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


# --- Vendors ---------------------------------------------------------------

_NOISE = re.compile(
    r"[,.]|\b(co|ltd|inc|llc|corp|corporation|gmbh|limited|company|technologies|technology|electronics|"
    r"communications?|international|s\.?a|b\.?v|a\.?g|p\.?t|bhd|sdn)\b",
    re.I,
)


def is_private_mac(mac: str) -> bool:
    """Phones and laptops often invent a MAC per network, which hides the maker."""
    return bool(mac) and bool(int(mac[:2], 16) & 2)


def vendor(mac: str) -> str:
    if not mac or is_private_mac(mac):
        return ""
    try:
        name = netaddr.EUI(mac).oui.registration().org
    except (netaddr.core.NotRegisteredError, netaddr.core.AddrFormatError):
        return ""
    # "Sony Interactive Entertainment Inc." reads better without the legal form.
    short = re.sub(r"\s+", " ", _NOISE.sub(" ", re.sub(r"\(.*?\)", " ", name))).strip()
    return clean(short or name, 32)


# --- mDNS ------------------------------------------------------------------


def _multicast_socket(address: str) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)  # Never leaves this network.
    s.bind((address, 0))
    return s


def _listen(s: socket.socket, seconds: float):
    deadline = time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        s.settimeout(left)
        try:
            yield s.recvfrom(9000)
        except TimeoutError:
            return
        except OSError:  # A "port unreachable" reply surfaces here on Windows.
            continue


def read_mdns(packet: bytes) -> Facts:
    facts = Facts()
    message = DNSIncoming(packet)
    if not message.valid:
        return facts
    for record in message.answers():
        service = next((x for x in record.name.split(".") if x.startswith("_") and x not in ("_tcp", "_udp", "_sub")), "")
        if service in SERVICES:
            facts.services.add(service[1:])
        if isinstance(record, DNSPointer) and service in ("_airplay", "_googlecast", "_companion-link", "_ipp", "_hue"):
            instance = record.alias.split("._")[0]
            # Chromecast instances are "model-<long id>", not a name.
            if service != "_googlecast" and "@" not in instance:
                facts.friendly = facts.friendly or clean(instance)
        elif isinstance(record, (DNSService, DNSAddress)):
            host = record.server if isinstance(record, DNSService) else record.name
            if host and "._" not in host:
                facts.host = facts.host or clean(host.rstrip(".").removesuffix(".local"))
        elif isinstance(record, DNSText):
            for key, value in _txt(record.text).items():
                if key == "fn":
                    facts.friendly = clean(value)  # What the owner called it.
                elif key in ("md", "model", "rpmd", "am", "ty"):
                    facts.model = facts.model or clean(value)
                elif key == "manufacturer":
                    facts.maker = facts.maker or clean(value)
    return facts


def _txt(raw: bytes) -> dict[str, str]:
    out, i = {}, 0
    while i < len(raw):
        entry = raw[i + 1 : i + 1 + raw[i]]
        i += 1 + raw[i]
        key, _, value = entry.partition(b"=")
        out[key.decode("utf-8", "replace").lower()] = value.decode("utf-8", "replace")
    return out


def browse_mdns(address: str, seconds: float = 2.5) -> dict[str, Facts]:
    """Asks from a throwaway port, so replies come straight back to us and Windows
    does not need a firewall rule for incoming mDNS."""
    found: dict[str, Facts] = {}
    with _multicast_socket(address) as s:
        for i in range(0, len(SERVICES), 7):
            query = DNSOutgoing(QUERY)
            for service in SERVICES[i : i + 7]:
                for protocol in ("_udp",) if service == "_matter" else ("_tcp",):
                    query.add_question(DNSQuestion(f"{service}.{protocol}.local.", PTR, IN))
            for packet in query.packets():
                s.sendto(packet, MDNS)
        for packet, (sender, _) in _listen(s, seconds):
            try:
                found.setdefault(sender, Facts()).merge(read_mdns(packet))
            except Exception:  # A malformed packet must not end the scan.
                log.debug("Unreadable mDNS packet from %s", sender)
    return found


# --- SSDP ------------------------------------------------------------------


def description_url(reply: bytes, sender: str) -> str | None:
    """The description link, only if it points back at the device that sent it."""
    match = re.search(rb"^location:\s*(\S+)", reply, re.I | re.M)
    if not match:
        return None
    url = match.group(1).decode("ascii", "replace")
    try:
        parts = urlsplit(url)
        return url if parts.scheme == "http" and parts.hostname == sender and parts.port else None
    except ValueError:
        return None


def read_description(xml: str) -> Facts:
    def tag(name: str) -> str:
        match = re.search(rf"<{name}>([^<]{{1,200}})</{name}>", xml)
        return clean(unescape(match.group(1))) if match else ""

    facts = Facts(friendly=tag("friendlyName"), maker=tag("manufacturer"), model=tag("modelName"))
    if "MediaRenderer" in xml:
        facts.services.add("dlna")
    if "InternetGatewayDevice" in xml:
        facts.services.add("gateway")
    return facts


def browse_ssdp(address: str, seconds: float = 2.5) -> dict[str, Facts]:
    links: dict[str, set[str]] = {}
    with _multicast_socket(address) as s:
        search = "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\nST: ssdp:all\r\n\r\n"
        for _ in range(2):  # UDP: ask twice in case one is lost.
            s.sendto(search.encode(), SSDP)
        for packet, (sender, _) in _listen(s, seconds):
            urls = links.setdefault(sender, set())
            if (url := description_url(packet, sender)) and len(urls) < 3:
                urls.add(url)

    found = {sender: Facts() for sender in links}
    # Only plain http links get this far, so skip loading the certificate store.
    with httpx.Client(timeout=1.5, follow_redirects=False, trust_env=False, verify=False) as web:
        for sender, urls in links.items():
            for url in sorted(urls):
                try:
                    with web.stream("GET", url) as response:
                        body = b""
                        for chunk in response.iter_bytes():
                            body += chunk
                            if len(body) > DESCRIPTION_LIMIT:
                                break
                    found[sender].merge(read_description(body[:DESCRIPTION_LIMIT].decode("utf-8", "replace")))
                except httpx.HTTPError:
                    log.debug("No description from %s", sender)
    return found


# --- What kind of thing is it? ---------------------------------------------

_RULES: tuple[tuple[str, str], ...] = (
    ("tv", r"bravia|\btv\b|webos|tizen|androidtvremote2|chromecast|fire ?tv|apple ?tv|roku"),
    ("printer", r"\b(ipp|printer|pdl-datastream)\b|laserjet|officejet|deskjet|ecotank|pixma"),
    ("speaker", r"sonos|homepod|echo|nest (mini|audio|hub)|google home|soundbar|\braop\b|spotify-connect"),
    ("light", r"\bhue\b|signify|philips lighting|lifx|yeelight|wled|nanoleaf|wiz\b"),
    ("smart", r"\b(hap|matter|shelly|esphomelib)\b|espressif|tuya|tasmota|shelly|sonoff|tp-link.*(plug|switch)|tapo|kasa|camera|ring\b|aditya infotech|hikvision|dahua|reolink|ezviz"),
    ("phone", r"iphone|ipad|android|galaxy|pixel|redmi|oneplus|phone|\boppo\b|\bvivo\b|realme"),
    ("computer", r"desktop-|laptop|macbook|imac|\bpc\b|\b(smb|workstation|ssh)\b|raspberry"),
)


def classify(facts: Facts, name: str, maker: str) -> str:
    text = " ".join((name, facts.friendly, facts.host, facts.model, facts.maker, maker, *sorted(facts.services))).lower()
    return next((kind for kind, pattern in _RULES if re.search(pattern, text)), "unknown")
