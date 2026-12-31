"""FastAPI app. One WebSocket streams hands at 60 Hz, telemetry at 2 Hz and changes
to the network, room and PC, and takes commands back from the HUD."""

from __future__ import annotations

import asyncio
import json
import os
import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .config import ConfigStore
from .control import Control
from .sources import HandSource
from .telemetry import Telemetry

log = logging.getLogger("aether.server")

HANDS_HZ = 60.0
TELEMETRY_S = 0.5
IDLE_HANDS_S = 0.25
MAX_COMMANDS = 32  # At once, per HUD.

# Browsers let any web page open a WebSocket to localhost, so without this check
# a random site could read your hands and network, or switch your devices. The first two origins are the
# packaged Tauri window, the rest are the Vite dev server.
ALLOWED_ORIGINS = {
    "http://tauri.localhost",
    "tauri://localhost",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
}


class Client:
    """Holds only the newest message of each type, so a slow HUD skips frames
    instead of falling behind."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self._latest: dict[str, str] = {}
        self._wake = asyncio.Event()

    def offer(self, kind: str, payload: str) -> None:
        self._latest[kind] = payload
        self._wake.set()

    async def pump(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            batch, self._latest = self._latest, {}
            for payload in batch.values():
                await self.ws.send_text(payload)


def encode(kind: str, body: dict) -> str:
    return json.dumps({"t": kind, **body}, separators=(",", ":"))


class Hub:
    def __init__(self) -> None:
        self.clients: set[Client] = set()
        self._kept: dict[str, str] = {}

    def join(self, client: Client) -> None:
        """Newcomers get the latest of everything that is only sent on change."""
        self.clients.add(client)
        for kind, payload in self._kept.items():
            client.offer(kind, payload)

    def keep(self, kind: str, body: dict) -> None:
        payload = encode(kind, body)
        self._kept[kind] = payload
        self.publish(kind, payload)

    def publish(self, kind: str, payload: str) -> None:
        for client in self.clients:
            client.offer(kind, payload)


class Broadcaster:
    """Runs on its own threads. asyncio timers on Windows tick every ~15.6 ms,
    too coarse for an even 60 Hz; time.sleep has been high-resolution since 3.11."""

    def __init__(self, hub: Hub, source: HandSource, loop: asyncio.AbstractEventLoop) -> None:
        self.hub = hub
        self.source = source
        self.loop = loop
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._hands_loop, name="hands-60hz", daemon=True),
            threading.Thread(target=self._telemetry_loop, name="telemetry", daemon=True),
        ]

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=2.0)

    def _publish(self, kind: str, body: dict) -> None:
        payload = encode(kind, body)
        try:
            self.loop.call_soon_threadsafe(self.hub.publish, kind, payload)
        except RuntimeError:  # The loop closed during shutdown.
            self._stop.set()

    def _hands_loop(self) -> None:
        period = 1.0 / HANDS_HZ
        due = time.perf_counter()
        seq = 0
        was_empty = False
        last_sent = 0.0
        while not self._stop.is_set():
            due += period
            delay = due - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            elif delay < -0.25:
                due = time.perf_counter()  # Woke from sleep: do not burst to catch up.
            if not self.hub.clients:
                continue
            now = time.perf_counter()
            hands = self.source.pipeline.sample(now)
            # With no hands in view, one empty message is enough; after that only
            # a slow heartbeat carries camera status.
            if not hands and was_empty and now - last_sent < IDLE_HANDS_S:
                continue
            was_empty = not hands
            last_sent = now
            seq += 1
            self._publish("hands", {"seq": seq, "hands": hands, "swipe": self.source.pipeline.swipe, "source": self.source.status()})

    def _telemetry_loop(self) -> None:
        telemetry = Telemetry()
        while not self._stop.wait(TELEMETRY_S):
            if self.hub.clients:
                try:
                    self._publish("telemetry", telemetry.read())
                except Exception:
                    log.exception("Telemetry read failed")


def create_app(source: HandSource, store: ConfigStore | None = None) -> FastAPI:
    """Without a store there is no scanning and nothing to control."""
    hub = Hub()
    control = Control(store, hub.keep, lambda: bool(hub.clients)) if store else None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        broadcaster = Broadcaster(hub, source, asyncio.get_running_loop())
        source.start()
        broadcaster.start()
        if control:
            control.start()
        try:
            yield
        finally:
            if control:
                await control.stop()
            await asyncio.to_thread(broadcaster.stop)
            await asyncio.to_thread(source.stop)

    app = FastAPI(title="AETHER sidecar", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    # Blocks DNS-rebinding: a hostile domain pointed at 127.0.0.1 fails this check.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.get("/health")
    async def health() -> dict:
        return {
            "app": "aether",
            "version": __version__,
            "pid": os.getpid(),
            "clients": len(hub.clients),
            "source": source.status(),
        }

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        origin = socket.headers.get("origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            log.warning("Refused a WebSocket from origin %s", origin)
            await socket.close(code=1008)
            return
        await socket.accept()
        client = Client(socket)
        hub.join(client)
        pump = asyncio.create_task(client.pump())
        running: set[asyncio.Task] = set()

        async def carry_out(text: str) -> None:
            if reply := await control.handle(text):
                client.offer(f"reply-{reply['id']}", encode("reply", reply))

        try:
            while True:
                text = await socket.receive_text()
                # Each command gets its own task, so a slow device holds up only itself.
                if control and len(running) < MAX_COMMANDS:
                    task = asyncio.create_task(carry_out(text))
                    running.add(task)
                    task.add_done_callback(running.discard)
        except WebSocketDisconnect:
            pass
        finally:
            hub.clients.discard(client)
            if control and not hub.clients:
                await control.left()
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    return app
