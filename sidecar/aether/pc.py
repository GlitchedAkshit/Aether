"""Controls for this PC: master volume, media keys and an app launcher."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from .adapters import Refused
from .config import App

log = logging.getLogger("aether.pc")

MEDIA_KEYS = {"play": 0xB3, "next": 0xB0, "previous": 0xB1}
EXTENDED, KEY_UP = 0x1, 0x2


def _com_thread() -> None:
    import comtypes

    comtypes.CoInitialize()


class Volume:
    """Windows master volume for whichever output is the default right now."""

    def _endpoint(self):
        from pycaw.pycaw import AudioUtilities

        return AudioUtilities.GetSpeakers().EndpointVolume

    def read(self) -> tuple[int, bool]:
        endpoint = self._endpoint()
        return round(endpoint.GetMasterVolumeLevelScalar() * 100), bool(endpoint.GetMute())

    def set_level(self, percent: int) -> None:
        self._endpoint().SetMasterVolumeLevelScalar(percent / 100, None)

    def set_muted(self, muted: bool) -> None:
        self._endpoint().SetMute(int(muted), None)


def press_media_key(name: str) -> None:
    code = MEDIA_KEYS[name]
    ctypes.windll.user32.keybd_event(code, 0, EXTENDED, 0)
    ctypes.windll.user32.keybd_event(code, 0, EXTENDED | KEY_UP, 0)


def launch(app: App) -> None:
    if isinstance(app.run, str):
        os.startfile(app.run)  # A program, document, folder or link such as ms-settings:
    else:
        subprocess.Popen(app.run, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


class PcControl:
    POLL_S = 0.5

    def __init__(self, publish: Callable[[dict], None], volume: Volume | None = None) -> None:
        self.publish = publish
        self.volume = volume or Volume()
        self.press = press_media_key
        self.launch = launch
        self.apps: list[App] = []
        self.active: Callable[[], bool] = lambda: True
        self.level: int | None = None
        self.muted = False
        self._sent: dict | None = None
        self._pending: int | None = None
        # Windows audio objects must stay on the thread that created them.
        self._audio = ThreadPoolExecutor(1, "audio", initializer=_com_thread)

    def snapshot(self) -> dict:
        return {"volume": self.level, "muted": self.muted, "apps": [a.name for a in self.apps]}

    def announce(self) -> None:
        now = self.snapshot()
        if now != self._sent:
            self._sent = now
            self.publish(now)

    async def _on_audio(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._audio, fn, *args)

    async def run(self) -> None:
        try:
            while True:
                if self.active():
                    await self._refresh()
                await asyncio.sleep(self.POLL_S)
        finally:
            self._audio.shutdown(wait=False)

    async def _refresh(self) -> None:
        try:
            self.level, self.muted = await self._on_audio(self.volume.read)
        except Exception as exc:  # comtypes raises its own types when no output exists
            if self.level is not None:
                log.info("No audio output to control (%s)", type(exc).__name__)
            self.level, self.muted = None, False
        self.announce()

    async def do(self, action: str, value=None) -> None:
        if action == "volume" and isinstance(value, (int, float)) and not isinstance(value, bool):
            self._pending = round(min(100, max(0, value)))
            await self._audio_action(self._apply_pending)
        elif action == "muted" and isinstance(value, bool):
            await self._audio_action(self.volume.set_muted, value)
        elif action == "media" and value in MEDIA_KEYS:
            self.press(value)
        elif action == "launch":
            app = next((a for a in self.apps if a.name == value), None)
            if app is None:  # Only what is listed in devices.json can be started.
                raise Refused("That app is not in devices.json")
            try:
                await asyncio.to_thread(self.launch, app)
            except OSError:
                raise Refused(f"Windows could not start {app.name}") from None
        else:
            raise Refused(f"This PC cannot do '{action}'")

    def _apply_pending(self) -> None:
        # While dragging, values pile up; the first run applies the newest one.
        if (level := self._pending) is not None:
            self._pending = None
            self.volume.set_level(level)

    async def _audio_action(self, fn, *args) -> None:
        try:
            await self._on_audio(fn, *args)
        except Exception as exc:
            log.warning("Audio change failed: %s", type(exc).__name__)
            raise Refused("Windows has no sound output to control") from None
        await self._refresh()
