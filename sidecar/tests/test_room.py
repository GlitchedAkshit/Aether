import asyncio
import json

import httpx
import pytest

from aether import room as room_module
from aether.adapters import Refused, Unreachable
from aether.config import App, Config
from aether.pc import PcControl
from aether.room import Room

PSK, KEY, TOKEN = "tv-psk-1", "hue-key-1", "ha-token-1"
DEVICES = {
    "tv": {"name": "TV", "type": "bravia", "host": "10.0.0.2", "psk": PSK, "mac": "aa:bb:cc:00:00:02"},
    "desk": {"name": "Desk", "type": "hue", "host": "10.0.0.3", "key": KEY, "light": "4"},
    "ceiling": {"name": "Ceiling", "type": "home_assistant", "url": "http://10.0.0.4:8123", "token": TOKEN, "entity": "light.ceiling"},
    "strip": {"name": "Strip", "type": "webhook", "on": "http://10.0.0.5/on", "off": "http://10.0.0.5/off", "brightness": "http://10.0.0.5/set?b={brightness}"},
}


class House:
    """Fake devices that follow the documented Bravia, Hue and Home Assistant formats."""

    def __init__(self):
        self.away: set[str] = set()
        self.tv = {"status": "active", "volume": 20, "mute": False, "uri": "extInput:hdmi?port=1"}
        self.hue = {"on": True, "bri": 127, "reachable": True}
        self.ha = {"state": "off", "attributes": {}}
        self.calls: list[tuple[str, dict]] = []
        self.keys = {PSK, KEY, TOKEN}

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.002)  # Real devices take a moment, which is when commands pile up.
        host = request.url.host
        if host in self.away:
            raise httpx.ConnectTimeout("timed out", request=request)
        body = request.content.decode()
        return {"10.0.0.2": self.bravia, "10.0.0.3": self.bridge, "10.0.0.4": self.assistant, "10.0.0.5": self.links}[host](request, body)

    def bravia(self, request, body):
        if request.headers.get("X-Auth-PSK") not in self.keys:
            return httpx.Response(403)
        if request.url.path == "/sony/ircc":
            self.calls.append(("ircc", {"body": body, "action": request.headers["SOAPACTION"]}))
            return httpx.Response(200, text="<ok/>")
        call = json.loads(body)
        method, params = call["method"], call["params"]
        answers = {
            "getPowerStatus": [{"status": self.tv["status"]}],
            "getVolumeInformation": [[{"target": "speaker", "volume": self.tv["volume"], "mute": self.tv["mute"], "maxVolume": 80, "minVolume": 0}]],
            "getPlayingContentInfo": [{"uri": self.tv["uri"], "source": "extInput:hdmi", "title": "HDMI 1"}],
            "getCurrentExternalInputsStatus": [[{"uri": f"extInput:hdmi?port={n}", "title": f"HDMI {n}", "label": "PS5" if n == 2 else "", "connection": True, "icon": ""} for n in (1, 2)]],
            "getApplicationList": [[{"title": "YouTube", "uri": "com.sony.dtv.youtube", "icon": ""}]],
            "getRemoteControllerInfo": [{"bundled": True, "type": "x"}, [{"name": "Home", "value": "AAAAAQAAAAEAAABgAw=="}]],
        }
        if method in answers:
            return httpx.Response(200, json={"id": 1, "result": answers[method]})
        self.calls.append((method, params[0]))
        if method == "setPowerStatus":
            self.tv["status"] = "active" if params[0]["status"] else "standby"
        elif self.tv["status"] != "active":
            return httpx.Response(200, json={"id": 1, "error": [40005, "Display Is Turned off"]})
        elif method == "setAudioVolume":
            self.tv["volume"] = int(params[0]["volume"])
        return httpx.Response(200, json={"id": 1, "result": []})

    def bridge(self, request, body):
        _, api, key, *path = request.url.path.split("/")
        if key not in self.keys:
            return httpx.Response(200, json=[{"error": {"type": 1, "description": "unauthorized user"}}])
        assert path[:2] == ["lights", "4"]
        if request.method == "GET":
            return httpx.Response(200, json={"state": self.hue, "name": "Desk"})
        self.calls.append(("hue", json.loads(body)))
        self.hue |= json.loads(body)
        return httpx.Response(200, json=[{"success": {}}])

    def assistant(self, request, body):
        if request.headers.get("Authorization") != f"Bearer {TOKEN}" or TOKEN not in self.keys:
            return httpx.Response(401)
        if request.method == "GET":
            return httpx.Response(200, json={"entity_id": "light.ceiling", **self.ha})
        self.calls.append((request.url.path, json.loads(body)))
        return httpx.Response(200, json=[])

    def links(self, request, body):
        self.calls.append((str(request.url), {}))
        return httpx.Response(200)


@pytest.fixture
def house():
    return House()


@pytest.fixture
def packets(monkeypatch):
    sent = []
    monkeypatch.setattr(room_module.winnet, "send_magic_packet", lambda mac, broadcast: sent.append(mac))
    return sent


def make(house, devices=DEVICES, **config):
    sent = []
    room = Room(sent.append, web=httpx.AsyncClient(transport=httpx.MockTransport(house)))
    room.configure(Config.model_validate({"devices": devices, **config}))
    return room, sent


async def poll(room):
    await asyncio.gather(*(room._poll(e) for e in room.entries.values()))
    return {d["id"]: d for d in room.snapshot()["devices"]}


def test_reads_every_kind_of_device(house):
    async def run():
        room, _ = make(house)
        seen = await poll(room)
        assert {d["link"] for d in seen.values()} == {"live"}
        tv = seen["tv"]["state"]
        assert tv["on"] and tv["volume"] == 25 and tv["muted"] is False  # 20 of 80 is 25%.
        assert [i["name"] for i in tv["inputs"]] == ["HDMI 1", "PS5"] and tv["apps"][0]["name"] == "YouTube"
        assert seen["desk"]["state"] == {"on": True, "brightness": 50}
        assert seen["ceiling"]["state"] == {"on": False, "brightness": None}

    asyncio.run(run())


def test_commands_reach_the_devices(house):
    async def run():
        room, _ = make(house)
        await poll(room)
        await room.do("tv", "volume", 50)
        await room.do("tv", "input", "PS5")
        await room.do("tv", "key", "home")
        await room.do("desk", "brightness", 100)
        await room.do("ceiling", "brightness", 30)
        await room.do("ceiling", "on", False)
        await room.do("strip", "brightness", 7)
        calls = [c for c in house.calls if c[0] != "ircc"]
        assert calls == [
            ("setAudioVolume", {"target": "speaker", "volume": "40"}),
            ("setPlayContent", {"uri": "extInput:hdmi?port=2"}),
            ("hue", {"on": True, "bri": 254}),
            ("/api/services/light/turn_on", {"entity_id": "light.ceiling", "brightness_pct": 30}),
            ("/api/services/light/turn_off", {"entity_id": "light.ceiling"}),
            ("http://10.0.0.5/set?b=7", {}),
        ]
        soap = next(c for name, c in house.calls if name == "ircc")
        assert "<IRCCCode>AAAAAQAAAAEAAABgAw==</IRCCCode>" in soap["body"]
        assert soap["action"] == '"urn:schemas-sony-com:service:IRCC:1#X_SendIRCC"'

    asyncio.run(run())


def test_absent_device_gets_a_labelled_stand_in_and_recovers(house):
    async def run():
        room, _ = make(house)
        house.away = {"10.0.0.3"}
        desk = (await poll(room))["desk"]
        assert desk["link"] == "demo" and desk["note"] and desk["state"]
        await room.do("desk", "brightness", 20)
        assert not house.calls and room.entries["desk"].state["brightness"] == 20
        house.away = set()
        assert (await poll(room))["desk"]["link"] == "live"

    asyncio.run(run())


def test_never_mode_shows_offline_instead_of_a_stand_in(house):
    async def run():
        room, _ = make(house, demo="never")
        house.away = {"10.0.0.3"}
        desk = (await poll(room))["desk"]
        assert desk["link"] == "offline" and desk["state"] == {}
        with pytest.raises(Unreachable):
            await room.do("desk", "on", True)

    asyncio.run(run())


def test_wrong_keys_are_reported_and_never_leak(house, caplog):
    async def run():
        caplog.set_level("DEBUG")
        house.keys = set()
        room, sent = make(house)
        seen = await poll(room)
        for id in ("tv", "desk", "ceiling"):
            assert seen[id]["link"] == "offline" and "rejected the" in seen[id]["note"]
        with pytest.raises(Refused):
            await room.do("desk", "on", True)
        house.away = {"10.0.0.2", "10.0.0.3", "10.0.0.4"}
        await poll(room)
        room.announce()
        for secret in (PSK, KEY, TOKEN):
            assert secret not in json.dumps(sent) and secret not in caplog.text

    asyncio.run(run())


def test_tv_in_deep_standby_is_woken_by_mac(house, packets):
    async def run():
        room, _ = make(house)
        house.away = {"10.0.0.2"}
        await poll(room)
        await room.do("tv", "on", True)
        assert packets == ["aa:bb:cc:00:00:02"]

    asyncio.run(run())


def test_tv_in_standby_explains_itself(house):
    async def run():
        room, _ = make(house)
        house.tv["status"] = "standby"
        assert (await poll(room))["tv"]["state"]["on"] is False
        with pytest.raises(Refused, match="has to be on"):
            await room.do("tv", "volume", 10)

    asyncio.run(run())


def test_dragging_a_slider_sends_the_last_value_not_every_one(house):
    async def run():
        room, _ = make(house)
        await poll(room)
        await asyncio.gather(*(room.do("desk", "brightness", v) for v in range(10, 60)))
        levels = [c[1]["bri"] for c in house.calls]
        assert levels[-1] == round(59 * 254 / 100) and len(levels) <= 2

    asyncio.run(run())


def test_scene_applies_everywhere_and_reports_what_failed(house):
    async def run():
        scenes = {"Cinema": {"tv": {"on": True, "volume": 30}, "desk": {"on": False}, "ceiling": {"on": True, "brightness": 8}}}
        room, _ = make(house, scenes=scenes)
        await poll(room)
        await room.activate("Cinema")
        assert room.snapshot()["scene"] == "Cinema"
        assert ("hue", {"on": False}) in house.calls and house.tv["volume"] == 24
        await room.do("desk", "on", True)
        assert room.snapshot()["scene"] is None, "a manual change ends the scene"
        house.keys.discard(KEY)
        with pytest.raises(Refused, match="Desk"):
            await room.activate("Cinema")
        assert room.snapshot()["scene"] is None

    asyncio.run(run())


@pytest.mark.parametrize("action, value", [("on", "yes"), ("volume", True), ("volume", "9"), ("input", 3), ("format", None)])
def test_nonsense_values_are_refused(house, action, value):
    async def run():
        room, _ = make(house)
        await poll(room)
        with pytest.raises(Refused):
            await room.do("tv", action, value)
        assert not house.calls

    asyncio.run(run())


class FakeVolume:
    def __init__(self): self.level, self.muted, self.sets = 40, False, []
    def read(self): return self.level, self.muted
    def set_level(self, v): self.level = v; self.sets.append(v)
    def set_muted(self, m): self.muted = m


def test_pc_volume_media_and_apps():
    async def run():
        sent, pressed, started = [], [], []
        pc = PcControl(sent.append, FakeVolume())
        pc.press, pc.launch = pressed.append, started.append
        pc.apps = [App(name="Notes", run="notepad.exe")]
        await pc.do("volume", 140)
        await pc.do("muted", True)
        await pc.do("media", "next")
        await pc.do("launch", "Notes")
        assert sent[-1] == {"volume": 100, "muted": True, "apps": ["Notes"]}
        assert pressed == ["next"] and started[0].run == "notepad.exe"
        for action, value in (("launch", "cmd.exe"), ("launch", "notepad.exe"), ("media", "eject"), ("volume", "50"), ("shell", "x")):
            with pytest.raises(Refused):
                await pc.do(action, value)
        assert len(started) == 1

    asyncio.run(run())
