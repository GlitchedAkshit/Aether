"""Push-to-talk speech, recognised on this PC.

The microphone is open only while you hold the key. Audio stays in memory, is never
written to disk, and is thrown away as soon as it has been turned into text."""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .adapters import Refused

log = logging.getLogger("aether.voice")

RATE = 16_000
LONGEST_S = 15.0
SHORTEST_S = 0.25
LEVEL_S = 0.05
QUIET = 0.003  # Loudest sample of a microphone that is muted or unplugged.
THREADS = 6  # Leaves the rest of the processor to hand tracking.


class Recorder:
    """Collects sound from the microphone Windows is set to use."""

    def __init__(self) -> None:
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self._lock = threading.Lock()
        self.level = 0.0

    @staticmethod
    def _device() -> int | None:
        """The sound mapper follows the Windows default, even after you change it."""
        import sounddevice as sd

        for index, device in enumerate(sd.query_devices()):
            if device["max_input_channels"] and "Sound Mapper" in device["name"]:
                return index
        return None

    def prepare(self) -> None:
        import sounddevice  # noqa: F401  Takes over half a second, so not on first use.

    def open(self) -> None:
        import sounddevice as sd

        self._chunks, self.level = [], 0.0
        room = [int(LONGEST_S * RATE)]

        def heard(data, _frames, _time, _status) -> None:
            chunk = data[:, 0].copy()
            with self._lock:
                if room[0] > 0:
                    self._chunks.append(chunk[: room[0]])
                    room[0] -= len(chunk)
            self.level = float(np.sqrt(np.mean(chunk**2)))

        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", device=self._device(), blocksize=800, callback=heard)
        self._stream.start()

    def close(self) -> np.ndarray:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        with self._lock:
            sound = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.float32)
            self._chunks = []
        self.level = 0.0
        return sound


class Recogniser:
    """Whisper, from a folder on disk. It never reaches for the internet."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._model = None

    @property
    def installed(self) -> bool:
        return (self.folder / "model.bin").exists()

    def load(self) -> None:
        if self._model is None:
            from faster_whisper import WhisperModel

            started = time.monotonic()
            self._model = WhisperModel(str(self.folder), device="cpu", compute_type="int8", cpu_threads=THREADS, local_files_only=True)
            log.info("Loaded the speech model in %.1f s", time.monotonic() - started)

    def text(self, sound: np.ndarray, names: str) -> str:
        self.load()
        peak = float(np.abs(sound).max())
        segments, _ = self._model.transcribe(
            sound / max(peak, 0.05) * 0.7,  # Quiet microphones are common on laptops.
            language="en",
            beam_size=5,
            vad_filter=True,  # Without it, Whisper invents words for silence.
            hotwords=names,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        return " ".join(s.text.strip() for s in segments).strip()


class Voice:
    """idle -> listening -> thinking -> idle"""

    def __init__(
        self,
        publish: Callable[[dict], None],
        folder: Path,
        names: Callable[[], str] = lambda: "",
        recorder: Recorder | None = None,
        recogniser: Recogniser | None = None,
    ) -> None:
        self.publish = publish
        self.names = names
        self.recorder = recorder or Recorder()
        self.recogniser = recogniser or Recogniser(folder)
        self.state = "idle"
        self._meter: asyncio.Task | None = None
        # One thread, because sound streams must be closed where they were opened.
        self._thread = ThreadPoolExecutor(1, "voice")

    def announce(self, level: float = 0.0, heard: str = "") -> None:
        self.publish({"state": self.state, "installed": self.recogniser.installed, "level": round(level, 3), "heard": heard})

    async def _off_loop(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._thread, fn, *args)

    async def start(self) -> None:
        if self.state != "idle":
            raise Refused("Already listening")
        if not self.recogniser.installed:
            raise Refused("The speech model is missing. Start AETHER with an internet connection once to fetch it.")
        self.state = "listening"
        try:
            await self._off_loop(self.recorder.open)
        except Exception as exc:  # PortAudio raises its own types.
            log.warning("The microphone did not open: %s", type(exc).__name__)
            self.state = "idle"
            self.announce()
            raise Refused("Windows has no microphone AETHER can use. Check microphone access in Privacy settings.") from None
        if self.state != "listening":  # Cancelled while it was opening.
            await self._off_loop(self.recorder.close)
            return
        self.announce()
        self._meter = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        until = time.monotonic() + LONGEST_S
        while self.state == "listening" and time.monotonic() < until:
            self.announce(self.recorder.level)
            await asyncio.sleep(LEVEL_S)

    async def stop(self) -> str:
        """Close the microphone and return what was said."""
        if self.state != "listening":
            raise Refused("Not listening")
        self.state = "thinking"
        self.announce()
        try:
            sound = await self._off_loop(self.recorder.close)
            if len(sound) < SHORTEST_S * RATE:
                raise Refused("Hold the key while you speak, then let go")
            if float(np.abs(sound).max()) < QUIET:
                raise Refused("The microphone is silent. It may be muted.")
            started = time.monotonic()
            text = await self._off_loop(self.recogniser.text, sound, self.names())
            log.info("Recognised %.1f s of speech in %.2f s", len(sound) / RATE, time.monotonic() - started)
            if not text:
                raise Refused("No words in that. Try again, a little closer to the microphone.")
            return text
        finally:
            self.state = "idle"
            self.announce()

    async def cancel(self) -> None:
        if self.state == "listening":
            self.state = "idle"
            await self._off_loop(self.recorder.close)
            self.announce()

    async def prepare(self) -> None:
        """Get everything slow out of the way. The microphone stays closed."""
        if self.recogniser.installed:
            await self._off_loop(self.recorder.prepare)
            await self._off_loop(self.recogniser.load)

    async def close(self) -> None:
        await self.cancel()
        self._thread.shutdown(wait=False)


def fetch(folder: Path, size: str) -> None:
    """Download the speech model. Used by start.ps1, once."""
    from faster_whisper import download_model

    download_model(size, output_dir=str(folder))
    shutil.rmtree(folder / ".cache", ignore_errors=True)  # Only used to resume a download.


if __name__ == "__main__":
    import sys

    fetch(Path(sys.argv[1]), sys.argv[2])
