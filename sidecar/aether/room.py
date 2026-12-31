"""Your configured devices: polling, commands, scenes, and demo stand-ins."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from . import winnet
from .adapters import Adapter, DemoAdapter, Refused, Unreachable, make_adapter
from .config import Config, Device

log = logging.getLogger("aether.room")

POLL_LIVE_S = 5.0
POLL_AWAY_S = 15.0
SETTLE_S = 1.2  # Leave a device alone this long after a command before reading it back.


@dataclass
class Entry:
    id: str
    cfg: Device
    real: Adapter | None
    demo: Adapter
    link: str = "checking"  # checking, live, demo or offline
    note: str = ""
    state: dict = field(default_factory=dict)
    due: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    newest: dict[str, object] = field(default_factory=dict)


class Room:
    def __init__(
        self,
        publish: Callable[[dict], None],
        find: Callable[[str], str | None] = lambda mac: None,
        broadcast: Callable[[], str | None] = lambda: None,
        web: httpx.AsyncClient | None = None,
    ) -> None:
        self.publish = publish
        self.find = find
        self.broadcast = broadcast
        # trust_env off: a system proxy must never see device keys.
        self.web = web or httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=1.5), follow_redirects=False, trust_env=False)
        self.entries: dict[str, Entry] = {}
        self.scenes: dict = {}
        self.scene: str | None = None
        self.mode = "auto"
        self.problem = ""
        self.active: Callable[[], bool] = lambda: True
        self._sent: dict | None = None

    # --- Configuration --------------------------------------------------------

    def configure(self, config: Config, problem: str = "") -> None:
        """Apply new settings, keeping the state of devices that did not change."""
        self.mode, self.scenes, self.problem = config.demo, config.scenes, problem
        old, self.entries = self.entries, {}
        for id, cfg in config.devices.items():
            before = old.get(id)
            if before and before.cfg == cfg and bool(before.real) == self._wants_real(cfg):
                self.entries[id] = before
                continue
            real = make_adapter(cfg, self.web, self.find, self.broadcast) if self._wants_real(cfg) else None
            self.entries[id] = Entry(id, cfg, real, DemoAdapter(cfg.kind))
        self.scene = self.scene if self.scene in self.scenes else None
        self.announce()

    def _wants_real(self, cfg: Device) -> bool:
        return cfg.configured and self.mode != "always"

    def snapshot(self) -> dict:
        return {
            "problem": self.problem,
            "scenes": list(self.scenes),
            "scene": self.scene,
            "devices": [
                {
                    "id": e.id,
                    "name": e.cfg.name,
                    "kind": e.cfg.kind,
                    "link": e.link,
                    "note": e.note,
                    "actions": list((e.demo if e.link == "demo" else e.real or e.demo).actions),
                    "mac": getattr(e.cfg, "mac", "") or None,
                    "host": getattr(e.cfg, "host", "") or None,
                    "state": e.state,
                }
                for e in self.entries.values()
            ],
        }

    def announce(self) -> None:
        now = self.snapshot()
        if now != self._sent:
            self._sent = now
            self.publish(now)

    # --- Polling -----------------------------------------------------------------

    async def run(self) -> None:
        try:
            while True:
                if self.active():
                    now = time.monotonic()
                    due = [e for e in self.entries.values() if e.due <= now and not e.lock.locked()]
                    await asyncio.gather(*(self._poll(e) for e in due))
                    self.announce()
                await asyncio.sleep(0.25)
        finally:
            await self.web.aclose()

    async def _poll(self, e: Entry) -> None:
        async with e.lock:
            await self._read(e)

    async def _read(self, e: Entry) -> None:
        if e.real is None:
            if self.mode == "never":
                e.link, e.note, e.state = "offline", "Add its details to devices.json", {}
            else:
                e.link, e.note, e.state = "demo", "", await e.demo.read()
            e.due = time.monotonic() + POLL_AWAY_S
            return
        try:
            e.state = await e.real.read()
            e.link, e.note = "live", ""
        except Unreachable as exc:
            self._stand_in(e, str(exc))
            if e.link == "demo":
                e.state = await e.demo.read()
        except Refused as exc:
            # It is there but will not cooperate. A stand-in would hide that.
            e.link, e.note, e.state = "offline", str(exc), {}
        except Exception as exc:  # An odd answer from one device must not stop the rest.
            log.warning("Reading %s failed: %s", e.id, type(exc).__name__)
            e.link, e.note, e.state = "offline", "Sent an answer AETHER does not understand", {}
        e.due = time.monotonic() + (POLL_LIVE_S if e.link == "live" else POLL_AWAY_S)

    def _stand_in(self, e: Entry, why: str) -> None:
        e.note = why
        e.link = "offline" if self.mode == "never" else "demo"
        if e.link == "offline":
            e.state = {}

    # --- Commands ------------------------------------------------------------------

    async def do(self, id: str, action: str, value=None) -> None:
        """Raises Refused or Unreachable with a message fit to show."""
        e = self.entries.get(id)
        if e is None:
            raise Refused(f"There is no device called '{id}'")
        value = self._checked(action, value)
        ticket = e.newest[action] = object()
        async with e.lock:
            # While dragging a slider, values queue up here. Only the newest matters.
            if e.newest.get(action) is not ticket and action in ("volume", "brightness"):
                return
            if e.link == "checking":
                await self._read(e)
            try:
                await self._perform(e, action, value)
            finally:
                self.announce()
        if self.scene and action != "key" and id in self.scenes.get(self.scene, {}):
            self.scene = None
            self.announce()

    @staticmethod
    def _checked(action: str, value):
        if action in ("on", "muted") and isinstance(value, bool):
            return value
        if action in ("volume", "brightness") and isinstance(value, (int, float)) and not isinstance(value, bool):
            return round(min(100, max(1 if action == "brightness" else 0, value)))
        if action in ("input", "app", "key") and isinstance(value, str) and len(value) <= 300:
            return value
        if action == "wake":
            return None
        raise Refused(f"'{action}' does not take that value")

    async def _perform(self, e: Entry, action: str, value) -> None:
        if e.link == "demo":
            # A TV in deep standby is off the network, but can be woken by its MAC.
            if e.real and action == "on" and value and getattr(e.cfg, "mac", ""):
                winnet.send_magic_packet(e.cfg.mac, self.broadcast())
                e.note, e.due = "Wake signal sent", time.monotonic() + SETTLE_S
                return
            if action not in e.demo.actions:
                raise Refused(f"{e.cfg.name} cannot do that")
            await e.demo.do(action, value)
            e.state = await e.demo.read()
            return
        if e.real is None:
            raise Refused(f"{e.cfg.name} has no details in devices.json")
        if action not in e.real.actions:
            raise Refused(f"{e.cfg.name} cannot do that")
        try:
            await e.real.do(action, value)
        except Unreachable as exc:
            self._stand_in(e, str(exc))
            if e.link == "demo":
                e.state = await e.demo.read()
            raise
        e.link, e.note = "live", "Wake signal sent" if action == "wake" else ""
        if action in ("on", "volume", "muted", "brightness", "input"):
            e.state = e.state | {action: value} | ({"on": True} if action == "brightness" else {})
        e.due = time.monotonic() + SETTLE_S

    async def activate(self, name: str) -> None:
        if name not in self.scenes:
            raise Refused(f"There is no scene called '{name}'")
        self.scene = None
        failures = await asyncio.gather(*(self._apply(id, w) for id, w in self.scenes[name].items()))
        failed = [f for f in failures if f]
        self.scene = None if failed else name
        self.announce()
        if failed:
            raise Refused("; ".join(failed))

    async def _apply(self, id: str, wanted) -> str:
        steps = wanted.model_dump(exclude_none=True)
        if "on" not in steps and steps:
            steps = {"on": True} | steps
        if steps.get("on") is False:
            steps = {"on": False}  # Setting a level would turn it back on.
        elif "brightness" in steps:
            steps.pop("on")  # Setting a level turns it on by itself, without a flash.
        try:
            for action in ("on", "input", "app", "volume", "muted", "brightness"):
                if action in steps:
                    await self.do(id, action, steps[action])
        except (Refused, Unreachable) as exc:
            return f"{self.entries[id].cfg.name}: {exc}"
        return ""
