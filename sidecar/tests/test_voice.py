import asyncio
from pathlib import Path

import numpy as np
import pytest

from aether.adapters import Refused
from aether.voice import RATE, Recogniser, Voice


class FakeMic:
    def __init__(self, sound=None, broken=False):
        self.sound = np.full(RATE, 0.2, np.float32) if sound is None else sound
        self.broken, self.level, self.is_open, self.opened = broken, 0.1, False, 0

    def prepare(self):
        pass

    def open(self):
        if self.broken:
            raise OSError("no device")
        self.is_open, self.opened = True, self.opened + 1

    def close(self):
        self.is_open = False
        return self.sound


class FakeEar:
    installed = True

    def __init__(self, text="mute"):
        self.said = text

    def load(self):
        pass

    def text(self, sound, names):
        return self.said


def make(mic=None, ear=None):
    sent = []
    mic = mic or FakeMic()
    return Voice(sent.append, Path("nowhere"), recorder=mic, recogniser=ear or FakeEar()), mic, sent


def test_the_microphone_is_open_only_while_you_hold():
    async def go():
        voice, mic, sent = make()
        assert not mic.is_open
        await voice.start()
        assert mic.is_open
        await asyncio.sleep(0.12)
        assert await voice.stop() == "mute"
        assert not mic.is_open
        return sent

    sent = asyncio.run(go())
    assert [s["state"] for s in sent if s["state"] != "listening"] == ["thinking", "idle"]
    assert max(s["level"] for s in sent) > 0


@pytest.mark.parametrize(
    ("mic", "ear", "why"),
    [
        (FakeMic(np.zeros(RATE, np.float32)), None, "silent"),
        (FakeMic(np.full(800, 0.2, np.float32)), None, "Hold the key"),
        (None, FakeEar(""), "No words"),
    ],
)
def test_says_what_went_wrong_and_recovers(mic, ear, why):
    async def go():
        voice, used, _ = make(mic, ear)
        await voice.start()
        with pytest.raises(Refused, match=why):
            await voice.stop()
        assert voice.state == "idle" and not used.is_open
        await voice.start()  # Usable again straight away.
        await voice.cancel()
        assert not used.is_open

    asyncio.run(go())


def test_a_missing_microphone_or_model_is_explained():
    async def go():
        voice, _, _ = make(FakeMic(broken=True))
        with pytest.raises(Refused, match="no microphone"):
            await voice.start()
        assert voice.state == "idle"
        voice, mic, _ = make(ear=Recogniser(Path("nowhere")))
        with pytest.raises(Refused, match="speech model is missing"):
            await voice.start()
        assert mic.opened == 0

    asyncio.run(go())


def test_letting_go_while_it_is_still_opening_closes_it():
    async def go():
        voice, mic, _ = make()
        opening = asyncio.create_task(voice.start())
        await asyncio.sleep(0)
        await voice.cancel()
        await opening
        assert not mic.is_open and voice.state == "idle"

    asyncio.run(go())
