"""One small driver per kind of device. Each can read its state and carry out an action.

Actions: on (bool), brightness (1-100), volume (0-100), muted (bool), input, app
and key (names from the device's own lists), and wake.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import httpx

from . import config, winnet

# httpx logs every address it calls, and a Hue key is part of the address.
logging.getLogger("httpx").setLevel(logging.WARNING)


class Unreachable(Exception):
    """Nothing answered. The device may be off, away, or on a new address."""


class Refused(Exception):
    """The device is there but said no: wrong key, or a setting is off."""


class Adapter:
    actions: tuple[str, ...] = ("on",)

    async def read(self) -> dict:
        raise NotImplementedError

    async def do(self, action: str, value) -> None:
        raise NotImplementedError


async def _send(web: httpx.AsyncClient, method: str, url: str, what: str, **kwargs) -> httpx.Response:
    """Errors name the device, never the address: that could contain a key."""
    try:
        response = await web.request(method, url, **kwargs)
    except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.PoolTimeout, httpx.WriteTimeout):
        raise Unreachable(f"No answer from the {what}") from None
    except httpx.ConnectError as exc:
        if "10061" in str(exc) or "refused" in str(exc).lower():
            raise Refused(f"The {what} is on the network but is not accepting control") from None
        raise Unreachable(f"Cannot reach the {what}") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise Unreachable(f"The connection to the {what} failed") from None
    if response.status_code in (401, 403):
        raise Refused(f"The {what} rejected the key in devices.json")
    if response.status_code >= 400:
        raise Refused(f"The {what} answered with error {response.status_code}")
    return response


def _json(response: httpx.Response, what: str):
    try:
        return response.json()
    except ValueError:
        raise Refused(f"The {what} sent an answer AETHER cannot read") from None


class BraviaAdapter(Adapter):
    """Sony's REST API, plus IRCC (remote-control codes) for keys."""

    actions = ("on", "volume", "muted", "input", "app", "key")
    KEYS = {"home": "Home", "back": "Return", "play": "Play", "pause": "Pause"}

    def __init__(self, cfg: config.Bravia, web: httpx.AsyncClient, find: Callable[[str], str | None]) -> None:
        self.cfg, self.web, self.find = cfg, web, find
        self._lists: dict[str, list[dict]] = {}
        self._codes: dict[str, str] = {}

    @property
    def _base(self) -> str:
        host = self.cfg.host or self.find(self.cfg.mac)
        if not host:
            raise Unreachable("The TV has not been seen on the network yet")
        return f"http://{host}/sony"

    async def _call(self, service: str, method: str, *params) -> list:
        body = {"method": method, "id": 1, "params": list(params), "version": "1.0"}
        headers = {"X-Auth-PSK": self.cfg.psk.get_secret_value()}
        try:
            reply = _json(await _send(self.web, "POST", f"{self._base}/{service}", "TV", json=body, headers=headers), "TV")
        except Refused as exc:
            if "not accepting control" in str(exc):
                raise Refused("Turn on IP control in the TV's network settings") from None
            raise
        if error := reply.get("error"):
            code = error[0] if isinstance(error, list) and error else None
            if code in (401, 403):
                raise Refused("The TV rejected the PSK in devices.json")
            raise _TvSaidNo(code, method)
        return reply.get("result", [])

    async def _ask(self, service: str, method: str) -> list:
        """For details some models or power states do not offer."""
        try:
            return await self._call(service, method)
        except _TvSaidNo:
            return []

    async def read(self) -> dict:
        power = await self._ask("system", "getPowerStatus")
        on = bool(power) and power[0].get("status") == "active"
        state: dict = {"on": on, "volume": None, "muted": None, "input": None}
        if on:
            for target in (await self._ask("audio", "getVolumeInformation") or [[]])[0]:
                if target.get("target") in ("speaker", ""):
                    span = max(1, target.get("maxVolume", 100) - target.get("minVolume", 0))
                    state["volume"] = round(100 * (target["volume"] - target.get("minVolume", 0)) / span)
                    state["muted"] = bool(target.get("mute"))
                    self._span = (target.get("minVolume", 0), span)
            playing = await self._ask("avContent", "getPlayingContentInfo")
            state["input"] = playing[0].get("uri") if playing else None
            if not self._lists.get("inputs"):
                found = (await self._ask("avContent", "getCurrentExternalInputsStatus") or [[]])[0]
                self._lists["inputs"] = [{"id": i["uri"], "name": i.get("label") or i["title"]} for i in found if "uri" in i]
            if not self._lists.get("apps"):
                found = (await self._ask("appControl", "getApplicationList") or [[]])[0]
                self._lists["apps"] = [{"id": a["uri"], "name": a["title"]} for a in found if "uri" in a and "title" in a]
        return state | {"inputs": self._lists.get("inputs", []), "apps": self._lists.get("apps", [])}

    _span = (0, 100)

    async def do(self, action: str, value) -> None:
        if action == "on":
            await self._call("system", "setPowerStatus", {"status": bool(value)})
        elif action == "volume":
            low, span = self._span
            await self._call("audio", "setAudioVolume", {"target": "speaker", "volume": str(round(low + span * value / 100))})
        elif action == "muted":
            await self._call("audio", "setAudioMute", {"status": bool(value)})
        elif action == "input":
            await self._call("avContent", "setPlayContent", {"uri": self._pick("inputs", value)})
        elif action == "app":
            await self._call("appControl", "setActiveApp", {"uri": self._pick("apps", value)})
        elif action == "key":
            await self._press(value)

    def _pick(self, kind: str, value: str) -> str:
        """Accepts an id from the TV's own list, or the name shown for it."""
        for item in self._lists.get(kind, []):
            if value == item["id"] or value.lower() == item["name"].lower():
                return item["id"]
        raise Refused(f"The TV has no {kind.removesuffix('s')} called '{value}'")

    async def _press(self, key: str) -> None:
        if key not in self.KEYS:
            raise Refused(f"Unknown TV key '{key}'")
        if not self._codes:
            result = await self._call("system", "getRemoteControllerInfo")
            entries = result[1] if len(result) > 1 else []
            self._codes = {e["name"]: e["value"] for e in entries if "name" in e and "value" in e}
        code = self._codes.get(self.KEYS[key], "")
        if not code.rstrip("=").isalnum():
            raise Refused(f"This TV has no '{key}' key")
        soap = (
            '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            '<u:X_SendIRCC xmlns:u="urn:schemas-sony-com:service:IRCC:1">'
            f"<IRCCCode>{code}</IRCCCode></u:X_SendIRCC></s:Body></s:Envelope>"
        )
        headers = {
            "X-Auth-PSK": self.cfg.psk.get_secret_value(),
            "Content-Type": "text/xml; charset=UTF-8",
            "SOAPACTION": '"urn:schemas-sony-com:service:IRCC:1#X_SendIRCC"',
        }
        await _send(self.web, "POST", f"{self._base}/ircc", "TV", content=soap, headers=headers)


class _TvSaidNo(Refused):
    def __init__(self, code, method: str) -> None:
        asleep = code in (7, 40005)
        super().__init__("The TV has to be on for that" if asleep else f"The TV refused that (error {code})")


class HueAdapter(Adapter):
    actions = ("on", "brightness")

    def __init__(self, cfg: config.Hue, web: httpx.AsyncClient) -> None:
        self.cfg, self.web = cfg, web

    async def _call(self, method: str, path: str = "", **kwargs):
        url = f"http://{self.cfg.host}/api/{self.cfg.key.get_secret_value()}/lights/{self.cfg.light}{path}"
        reply = _json(await _send(self.web, method, url, "light bridge", **kwargs), "light bridge")
        # The bridge reports failures as a list of {"error": ...} with status 200.
        for item in reply if isinstance(reply, list) else []:
            if error := item.get("error"):
                kind = error.get("type")
                raise Refused(
                    "The light bridge rejected the key in devices.json" if kind == 1
                    else f"The light bridge has no light {self.cfg.light}" if kind == 3
                    else f"The light bridge refused that (error {kind})"
                )
        return reply

    async def read(self) -> dict:
        state = (await self._call("GET"))["state"]
        if state.get("reachable") is False:
            raise Unreachable("The bridge cannot reach this light")
        return {"on": bool(state["on"]), "brightness": round(state["bri"] * 100 / 254) if "bri" in state else None}

    async def do(self, action: str, value) -> None:
        body = {"on": bool(value)} if action == "on" else {"on": True, "bri": max(1, round(value * 254 / 100))}
        await self._call("PUT", "/state", json=body)


class HomeAssistantAdapter(Adapter):
    def __init__(self, cfg: config.HomeAssistant, web: httpx.AsyncClient) -> None:
        self.cfg, self.web = cfg, web
        self.actions = ("on", "brightness") if cfg.kind == "light" else ("on",)

    async def _call(self, method: str, path: str, **kwargs):
        headers = {"Authorization": f"Bearer {self.cfg.token.get_secret_value()}"}
        url = f"{self.cfg.url.rstrip('/')}/api/{path}"
        try:
            return _json(await _send(self.web, method, url, "Home Assistant server", headers=headers, **kwargs), "Home Assistant server")
        except Refused as exc:
            if "error 404" in str(exc):
                raise Refused(f"Home Assistant has no {self.cfg.entity}") from None
            raise

    async def read(self) -> dict:
        found = await self._call("GET", f"states/{self.cfg.entity}")
        if found.get("state") == "unavailable":
            raise Unreachable("Home Assistant cannot reach this device")
        level = (found.get("attributes") or {}).get("brightness")
        return {"on": found.get("state") == "on", "brightness": round(level * 100 / 255) if level is not None else None}

    async def do(self, action: str, value) -> None:
        domain = self.cfg.entity.split(".")[0]
        if action == "brightness":
            await self._call("POST", "services/light/turn_on", json={"entity_id": self.cfg.entity, "brightness_pct": int(value)})
        else:
            await self._call("POST", f"services/{domain}/turn_{'on' if value else 'off'}", json={"entity_id": self.cfg.entity})


class WebhookAdapter(Adapter):
    """Plain links cannot be read back, so this shows what was last sent."""

    def __init__(self, cfg: config.Webhook, web: httpx.AsyncClient) -> None:
        self.cfg, self.web = cfg, web
        self.actions = ("on", "brightness") if cfg.brightness else ("on",)
        self.state: dict = {"on": None, "brightness": None}

    async def read(self) -> dict:
        return dict(self.state)

    async def do(self, action: str, value) -> None:
        if action == "brightness":
            url = self.cfg.brightness.replace("{brightness}", str(int(value)))
            sent = {"on": True, "brightness": int(value)}
        else:
            url = self.cfg.on if value else self.cfg.off
            sent = {"on": bool(value)}
        await _send(self.web, self.cfg.method, url, "device")
        self.state |= sent


class TuyaAdapter(Adapter):
    """Tuya devices over the local network, through tinytuya (a blocking library)."""

    def __init__(self, cfg: config.Tuya) -> None:
        self.cfg = cfg
        self.actions = ("on",) if cfg.plug else ("on", "brightness")
        self._device = None

    def _open(self):
        if self._device is None:
            import tinytuya

            make = tinytuya.OutletDevice if self.cfg.plug else tinytuya.BulbDevice
            self._device = make(
                self.cfg.device_id, self.cfg.host, self.cfg.local_key.get_secret_value(),
                version=self.cfg.version, connection_timeout=2, connection_retry_limit=1,
            )
        return self._device

    @staticmethod
    def _check(reply) -> dict:
        if not isinstance(reply, dict):
            return {}
        if code := reply.get("Err"):
            if str(code) in ("901", "902", "905"):
                raise Unreachable("No answer from the Tuya device")
            if str(code) == "914":
                raise Refused("The Tuya device rejected the key or version in devices.json")
            raise Refused(f"The Tuya device answered with error {code}")
        return reply

    def _read(self) -> dict:
        points = self._check(self._open().status()).get("dps", {})
        # Plugs and older bulbs switch on point 1, newer bulbs on 20 (level on 22).
        on = points.get("20", points.get("1"))
        level = points.get("22")
        return {"on": bool(on) if on is not None else None, "brightness": round(level / 10) if isinstance(level, int) else None}

    def _do(self, action: str, value) -> None:
        device = self._open()
        if action == "brightness":
            self._check(device.set_brightness_percentage(int(value)))
        else:
            self._check(device.turn_on() if value else device.turn_off())

    async def read(self) -> dict:
        return await asyncio.to_thread(self._read)

    async def do(self, action: str, value) -> None:
        await asyncio.to_thread(self._do, action, value)


class ComputerAdapter(Adapter):
    """Wake-on-LAN. There is no reply to a wake signal; the PC simply comes online."""

    actions = ("wake",)

    def __init__(self, cfg: config.Computer, find: Callable[[str], str | None], broadcast: Callable[[], str | None]) -> None:
        self.cfg, self.find, self.broadcast = cfg, find, broadcast

    async def read(self) -> dict:
        host = self.cfg.host or self.find(self.cfg.mac)
        return {"on": bool(host) and await asyncio.to_thread(winnet.ping, host) is not None}

    async def do(self, action: str, value) -> None:
        winnet.send_magic_packet(self.cfg.mac, self.broadcast())


class DemoAdapter(Adapter):
    """Stands in for a device that is not there. Remembers what you set."""

    ACTIONS = {
        "tv": BraviaAdapter.actions, "light": ("on", "brightness"), "plug": ("on",), "computer": ("wake",),
    }
    START = {
        "tv": {
            "on": True, "volume": 24, "muted": False, "input": "hdmi1",
            "inputs": [{"id": "hdmi1", "name": "HDMI 1"}, {"id": "hdmi2", "name": "HDMI 2"}, {"id": "tuner", "name": "TV"}],
            "apps": [{"id": "youtube", "name": "YouTube"}, {"id": "netflix", "name": "Netflix"}],
        },
        "light": {"on": True, "brightness": 60},
        "plug": {"on": False},
        "computer": {"on": False},
    }

    def __init__(self, kind: str) -> None:
        self.actions = self.ACTIONS[kind]
        self.state = dict(self.START[kind])

    async def read(self) -> dict:
        return dict(self.state)

    async def do(self, action: str, value) -> None:
        if action == "wake":
            self.state["on"] = True
        elif action == "app":
            self.state |= {"on": True, "input": None}
        elif action != "key":
            self.state[action] = value
            if action in ("brightness", "input"):
                self.state["on"] = True


def make_adapter(cfg: config.Device, web: httpx.AsyncClient, find, broadcast) -> Adapter:
    match cfg:
        case config.Bravia():
            return BraviaAdapter(cfg, web, find)
        case config.Hue():
            return HueAdapter(cfg, web)
        case config.HomeAssistant():
            return HomeAssistantAdapter(cfg, web)
        case config.Webhook():
            return WebhookAdapter(cfg, web)
        case config.Tuya():
            return TuyaAdapter(cfg)
        case config.Computer():
            return ComputerAdapter(cfg, find, broadcast)
    raise TypeError(type(cfg).__name__)
