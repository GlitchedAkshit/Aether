import json
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from aether.config import ConfigStore
from aether.hands import HandPipeline
from aether.server import create_app
from aether.sources import SimulatedSource


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app(SimulatedSource(HandPipeline())), base_url="http://127.0.0.1") as c:
        yield c


def test_health(client):
    body = client.get("/health").json()
    assert body["app"] == "aether"
    assert body["source"]["kind"] == "simulated"


def test_streams_hands_and_telemetry(client):
    with client.websocket_connect("ws://127.0.0.1/ws", headers={"origin": "http://tauri.localhost"}) as ws:
        seen = {}
        deadline = time.time() + 5
        while time.time() < deadline and not {"hands", "telemetry"} <= seen.keys():
            message = ws.receive_json()
            seen[message["t"]] = message
        hand = seen["hands"]["hands"][0]
        assert len(hand["pts"]) == 21 and len(hand["pts"][0]) == 3
        assert 0 <= seen["telemetry"]["cpu"]["load"] <= 100
        assert seen["telemetry"]["ram"]["total"] > 0


@pytest.mark.parametrize("origin", ["https://evil.example", "http://localhost:3000", "null"])
def test_refuses_other_origins(client, origin):
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("ws://127.0.0.1/ws", headers={"origin": origin}):
            pass
    assert refused.value.code == 1008  # Refused for its origin, not for some other reason.


def test_refuses_dns_rebinding(client):
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 400


@pytest.fixture(scope="module")
def controlled(tmp_path_factory):
    """The whole app with demo devices, so nothing on the real network is touched."""
    path = tmp_path_factory.mktemp("cfg") / "devices.json"
    path.write_text(json.dumps({
        "demo": "always",
        "devices": {"desk": {"name": "Desk", "type": "hue"}},
        "scenes": {"Night": {"desk": {"on": True, "brightness": 12}}},
    }))
    app = create_app(SimulatedSource(HandPipeline()), ConfigStore(path))
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c


class Feed:
    """Remembers the newest message of each kind, as the HUD does."""

    def __init__(self, ws):
        self.ws, self.latest = ws, {}

    def until(self, kind, test=lambda m: True, seconds=6):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if kind in self.latest and test(self.latest[kind]):
                return self.latest[kind]
            message = self.ws.receive_json()
            self.latest[message["t"]] = message
        raise AssertionError(f"no matching {kind} message; last was {self.latest.get(kind)}")


def test_hud_receives_the_network_and_room_and_controls_devices(controlled):
    with controlled.websocket_connect("ws://127.0.0.1/ws") as ws:
        feed = Feed(ws)
        lan = feed.until("lan", lambda m: m["devices"])
        assert lan["demo"] and any(d["kind"] == "tv" for d in lan["devices"])
        feed.until("room", lambda m: m["devices"] and m["devices"][0]["link"] == "demo")
        ws.send_json({"id": 1, "to": "scene", "action": "activate", "value": "Night"})
        room = feed.until("room", lambda m: m["scene"] == "Night")
        assert room["devices"][0]["state"]["brightness"] == 12
        ws.send_json({"id": 2, "to": "nope", "action": "on", "value": True})
        reply = feed.until("reply", lambda m: m["id"] == 2)
        assert not reply["ok"] and "nope" in reply["error"]
    with controlled.websocket_connect("ws://127.0.0.1/ws") as late:
        Feed(late).until("room", lambda m: m["scene"] == "Night")


def test_unreadable_commands_are_ignored(controlled):
    with controlled.websocket_connect("ws://127.0.0.1/ws") as ws:
        for junk in ("", "[]", '{"id": -1}', '{"id": 1, "to": "desk", "action": "on", "value": {"a": 1}}', '{"id": 1, "to": "desk", "action": "on", "extra": 1}'):
            ws.send_text(junk)
        ws.send_json({"id": 9, "to": "desk", "action": "on", "value": False})
        assert Feed(ws).until("reply")["id"] == 9


def test_other_origins_cannot_send_commands(controlled):
    with pytest.raises(WebSocketDisconnect) as refused:
        with controlled.websocket_connect("ws://127.0.0.1/ws", headers={"origin": "https://evil.example"}):
            pass
    assert refused.value.code == 1008


def test_a_typed_request_changes_a_device_and_the_hud(controlled):
    with controlled.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.send_json({"id": 90, "to": "assistant", "action": "ask", "value": "Night mode"})
        ws.send_json({"id": 91, "to": "assistant", "action": "ask", "value": "hide the HUD"})
        replies = {}
        while len(replies) < 2:
            message = ws.receive_json()
            if message["t"] == "reply":
                replies[message["id"]] = message
        assert replies[90]["result"]["steps"] == [{"label": "Night scene", "error": ""}]
        assert replies[91]["result"]["hud"] == [{"collapsed": True}]
