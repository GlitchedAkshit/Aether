"""Joins the scanner, the room, this PC and the assistant, and routes commands from the HUD."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, ValidationError

from . import winnet
from .adapters import Refused, Unreachable
from .assistant import Assistant, Thing, World
from .config import ConfigStore
from .lan import LanScanner
from .pc import PcControl
from .room import Room
from .voice import Voice

SPEECH_MODEL = Path(__file__).resolve().parents[1] / "models" / "whisper"

log = logging.getLogger("aether.control")


class Command(BaseModel):
    """{"id": 7, "to": "desk", "action": "brightness", "value": 40}"""

    model_config = ConfigDict(extra="forbid")
    id: int = Field(ge=0)
    to: str = Field(max_length=32)
    action: str = Field(max_length=16)
    value: StrictBool | StrictInt | StrictFloat | StrictStr | None = None


def describe(scene: dict, names: dict[str, str]) -> str:
    """'Desk lamp off, Ceiling 8%', so the model can tell what a scene is for."""
    parts = []
    for id, wanted in scene.items():
        level = f"{wanted.brightness}%" if wanted.brightness else "off" if wanted.on is False else "on"
        parts.append(f"{names.get(id, id)} {level}")
    return ", ".join(parts[:8])


class Control:
    def __init__(self, store: ConfigStore, publish: Callable[[str, dict], None], active: Callable[[], bool]) -> None:
        self.store = store
        self.lan = LanScanner(lambda body: publish("lan", body))
        self.room = Room(
            lambda body: publish("room", body),
            find=self.lan.find,
            broadcast=lambda: self.lan.net.broadcast if self.lan.net and not self.lan.showing_demo else None,
        )
        self.pc = PcControl(lambda body: publish("pc", body))
        self.assistant = Assistant(lambda body: publish("assistant", body), self.world, self.act)
        self.voice = Voice(lambda body: publish("voice", body), SPEECH_MODEL, self._names)
        self.voice.announce()
        for part in (self.lan, self.room, self.pc, self.assistant):
            part.active = active
        self._tasks: list[asyncio.Task] = []

    def start(self) -> None:
        parts = (self._watch_config(), self.lan.run(), self.room.run(), self.pc.run(), self.assistant.run(), self.voice.prepare())
        self._tasks = [asyncio.create_task(part) for part in parts]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, self.voice.close(), return_exceptions=True)

    async def left(self) -> None:
        """The last HUD closed. Never leave the microphone open with nobody there."""
        await self.voice.cancel()

    def world(self) -> World:
        entries = self.room.entries.values()
        names = {e.id: e.cfg.name for e in entries}
        return World(
            [Thing(e.id, e.cfg.name, e.cfg.kind, e.link == "demo", e.state) for e in entries],
            {name: describe(scene, names) for name, scene in self.room.scenes.items()},
            [app.name for app in self.pc.apps],
            self.pc.level,
        )

    def _names(self) -> str:
        """Words the speech model should expect."""
        world = self.world()
        return ", ".join(["AETHER", "HUD", "telemetry", "Wi-Fi", "GPU", *world.scenes, *(t.name for t in world.things), *world.apps])

    async def _watch_config(self) -> None:
        while True:
            if await asyncio.to_thread(self.store.refresh):
                config = self.store.current
                self.lan.demo = config.demo == "always"
                self.lan.demo_if_offline = config.demo == "auto"
                self.lan.auto, self.lan.every_s = config.scan.auto, config.scan.every_s
                self.pc.apps = config.apps
                self.pc.announce()
                self.room.configure(config, self.store.error)
                self.assistant.hotkey = config.assistant.hotkey
                self.assistant.ollama.wanted = config.assistant.model
                self.assistant.announce()
            await asyncio.sleep(1.5)

    async def handle(self, text: str) -> dict | None:
        """Run one command. Returns the reply, or None for something unreadable."""
        try:
            command = Command.model_validate(json.loads(text))
        except (ValueError, ValidationError):
            log.warning("Ignored an unreadable command")
            return None
        result = None
        try:
            result = await self._route(command)
        except (Refused, Unreachable) as exc:
            return {"id": command.id, "ok": False, "error": str(exc)}
        except Exception:
            log.exception("Command %s %s failed", command.to, command.action)
            return {"id": command.id, "ok": False, "error": "Something went wrong. The sidecar log has details."}
        return {"id": command.id, "ok": True, "error": "", "result": result}

    async def _route(self, c: Command) -> dict | None:
        match c.to, c.action:
            case "assistant", "ask":
                return await self.assistant.ask(str(c.value or ""))
            case "assistant", "warm":
                await self.assistant.warm()
            case "voice", "start":
                await self.voice.start()
                self._warming = asyncio.create_task(self.assistant.warm())  # While you are still speaking.
            case "voice", "stop":
                heard = await self.voice.stop()
                self.voice.announce(heard=heard)  # Shown at once, before the answer.
                return {"heard": heard, **await self.assistant.ask(heard)}
            case "voice", "cancel":
                await self.voice.cancel()
            case _:
                await self.act(c.to, c.action, c.value)
        return None

    async def act(self, to: str, action: str, value) -> None:
        """Everything that can change a device or this PC goes through here."""
        if to == "lan" and action == "scan":
            self.lan.scan_now()
        elif to == "lan" and action == "wake":
            host = self.lan.hosts.get(str(value))
            if host is None or not host.mac:  # Only devices the scan has actually seen.
                raise Refused("That device has no known hardware address")
            if not self.lan.showing_demo:
                winnet.send_magic_packet(host.mac, self.lan.net.broadcast if self.lan.net else None)
        elif to == "pc":
            await self.pc.do(action, value)
        elif to == "scene":
            await self.room.activate(str(value))
        else:
            await self.room.do(to, action, value)
