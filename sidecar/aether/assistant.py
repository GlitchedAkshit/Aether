"""Turns a spoken or typed request into steps, and carries them out.

Short, exact phrases ("mute", "cinema mode") are matched here, instantly and without
a model. Everything else goes to Ollama on this PC, which must answer in a schema
built from your own devices, scenes and apps. So the model can only ever pick from
what the HUD's own buttons can already do."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from .adapters import Refused, Unreachable

log = logging.getLogger("aether.assistant")

OLLAMA = "http://127.0.0.1:11434"
KEEP_LOADED = "10m"  # The model holds about 5 GB of graphics memory while loaded.
MAX_TEXT = 300
MAX_STEPS = 4
CHECK_S = 10.0

WORKSPACES = {"system": "System", "room": "Room", "focus": "Focus"}
MEDIA = {"play_pause": "play", "next": "next", "previous": "previous"}


# --- What can be controlled right now ----------------------------------------------


@dataclass
class Thing:
    """One device from devices.json."""

    id: str
    name: str
    kind: str  # tv, light, plug or computer
    demo: bool = False
    state: dict = field(default_factory=dict)

    def choices(self, key: str) -> dict[str, str]:
        """Names to ids of a TV's inputs or apps."""
        return {c["name"][:40]: c["id"] for c in self.state.get(key) or []}


@dataclass
class World:
    things: list[Thing] = field(default_factory=list)
    scenes: dict[str, str] = field(default_factory=dict)  # Name to a short description.
    apps: list[str] = field(default_factory=list)
    volume: int | None = None

    def of(self, *kinds: str) -> list[Thing]:
        return [t for t in self.things if t.kind in kinds]

    def thing(self, id: str) -> Thing | None:
        return next((t for t in self.things if t.id == id), None)


# --- Exact phrases --------------------------------------------------------------------

FILLER = re.compile(r"^(?:(?:hey|ok|okay)\s+)?(?:aether|ether)\b\s*|\b(?:please|now|the|my)\b|^(?:can|could|would) you\b", re.I)


def plain(text: str) -> str:
    """'Hey Aether, turn on the Desk Lamp, please.' becomes 'turn on desk lamp'."""
    text = re.sub(r"[^\w\s%]", " ", text.lower())
    return " ".join(FILLER.sub(" ", " ".join(text.split())).split())


FIXED: dict[str, dict] = {
    phrase: step
    for phrases, step in (
        (("play", "pause", "resume", "play music", "pause music"), {"tool": "media", "key": "play_pause"}),
        (("next", "skip", "next song", "next track", "skip song", "skip track"), {"tool": "media", "key": "next"}),
        (("previous", "previous song", "previous track", "go back a song"), {"tool": "media", "key": "previous"}),
        (("mute", "mute pc", "mute sound", "silence"), {"tool": "mute", "device": "pc", "on": True}),
        (("unmute", "unmute pc", "unmute sound"), {"tool": "mute", "device": "pc", "on": False}),
        (("louder", "volume up", "turn it up"), {"tool": "change_volume", "device": "pc", "by": 10}),
        (("quieter", "volume down", "turn it down"), {"tool": "change_volume", "device": "pc", "by": -10}),
        (("scan", "scan wifi", "scan wi fi", "scan network"), {"tool": "scan_network"}),
        (("hide", "hide hud", "collapse", "collapse hud", "close hud"), {"tool": "hud", "state": "collapse"}),
        (("show", "show hud", "expand", "expand hud", "open hud"), {"tool": "hud", "state": "expand"}),
    )
    for phrase in phrases
}


def match_phrase(text: str, world: World) -> list[dict] | None:
    """The steps for a phrase with only one possible meaning, or None."""
    said = plain(text)
    if step := FIXED.get(said):
        return [dict(step)]
    for scene in world.scenes:
        if said in {f"{plain(scene)}{end}" for end in ("", " mode", " scene")}:
            return [{"tool": "scene", "name": scene}]
    for id, name in WORKSPACES.items():
        if said in {f"{name.lower()} workspace", f"show {name.lower()}", f"{name.lower()} view"}:
            return [{"tool": "workspace", "name": id}]
    if found := re.fullmatch(r"(?:set )?volume (?:to |at )?(\d{1,3}) ?(?:%|percent)?", said):
        return [{"tool": "volume", "device": "pc", "percent": min(100, int(found[1]))}]
    for app in world.apps:
        if said in {f"open {plain(app)}", f"launch {plain(app)}", f"start {plain(app)}"}:
            return [{"tool": "open_app", "name": app}]
    groups = (("lights", ("light",)), ("everything", ("tv", "light", "plug")))
    for (group, kinds), on in ((g, on) for g in groups for on in (True, False)):
        word = "on" if on else "off"
        names = (group, f"all {group}")
        if any(said in {f"{n} {word}", f"turn {word} {n}", f"turn {n} {word}", f"switch {word} {n}", f"switch {n} {word}"} for n in names):
            # "Everything on" would be a surprise at night, so only off covers it all.
            if things := world.of(*kinds) if group == "lights" or not on else []:
                return [{"tool": "power", "device": t.id, "on": on} for t in things]
    for thing in world.of("tv", "light", "plug"):
        name = plain(thing.name)
        for on in (True, False):
            word = "on" if on else "off"
            if said in {f"{name} {word}", f"turn {word} {name}", f"turn {name} {word}", f"switch {word} {name}", f"switch {name} {word}"}:
                return [{"tool": "power", "device": thing.id, "on": on}]
    return None


# --- The model ----------------------------------------------------------------------------


def _tool(tool: str, /, **parts: dict) -> dict:
    properties = {"tool": {"const": tool}, **parts}
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _one_of(values) -> dict:
    return {"type": "string", "enum": list(values)}


def build_schema(world: World) -> dict:
    """Every answer the model is allowed to give. Ollama enforces this as it writes."""
    switch, percent = {"type": "boolean"}, {"type": "integer", "minimum": 0, "maximum": 100}
    change = {"type": "integer", "minimum": -100, "maximum": 100}
    ids = lambda *kinds: [t.id for t in world.of(*kinds)]  # noqa: E731
    loud = _one_of(["pc", *ids("tv")])
    tools = []
    if world.scenes:
        tools.append(_tool("scene", name=_one_of(world.scenes)))
    if powered := ids("tv", "light", "plug"):
        tools.append(_tool("power", device=_one_of(powered), on=switch))
    if lights := ids("light"):
        tools.append(_tool("brightness", device=_one_of(lights), percent=percent))
        tools.append(_tool("change_brightness", device=_one_of(lights), by=change))
    tools += [
        _tool("volume", device=loud, percent=percent),
        _tool("change_volume", device=loud, by=change),
        _tool("mute", device=loud, on=switch),
        _tool("media", key=_one_of(MEDIA)),
    ]
    for tv in world.of("tv"):
        if inputs := tv.choices("inputs"):
            tools.append(_tool("tv_input", device=_one_of([tv.id]), name=_one_of(inputs)))
        if apps := tv.choices("apps"):
            tools.append(_tool("tv_app", device=_one_of([tv.id]), name=_one_of(list(apps)[:60])))
    if world.apps:
        tools.append(_tool("open_app", name=_one_of(world.apps)))
    if computers := ids("computer"):
        tools.append(_tool("wake", device=_one_of(computers)))
    tools += [
        _tool("scan_network"),
        _tool("workspace", name=_one_of(WORKSPACES)),
        _tool("hud", state=_one_of(["collapse", "expand"])),
        _tool("hud_sounds", on=switch),
        _tool("unsupported"),
    ]
    steps = {"type": "array", "minItems": 1, "maxItems": MAX_STEPS, "items": {"anyOf": tools}}
    return {"type": "object", "properties": {"steps": steps}, "required": ["steps"]}


def build_prompt(world: World) -> str:
    devices = "; ".join(f"{t.id} = {t.name} ({t.kind})" for t in world.things)
    scenes = "; ".join(f"{name} ({about})" if about else name for name, about in world.scenes.items())
    return f"""You turn one request into the steps that carry it out, as JSON.
Do exactly what was asked and nothing more. Most requests need exactly one step. Use several only when the request names several things.

Devices: {devices + "; " if devices else ""}pc = this computer
Scenes: {scenes or "none"}

Steps you can use:
scene - the request names a scene, or an activity or mood that one suits. A scene sets every device itself, so it is always the only step.
power - turn one device on or off
brightness - an exact light level. change_brightness - brighter or dimmer by 20, or by 10 for "a bit"
volume - an exact sound level. change_volume - louder or quieter by 20, or by 10 for "a bit"
mute - on=true for silence, on=false for sound
media - play, pause or skip music on the PC
tv_input, tv_app - what the TV shows
open_app - start a program on the PC
wake - start a sleeping computer
scan_network - look for devices on the Wi-Fi
workspace - what the display shows: system = CPU, GPU, memory and hand tracking; room = network map and devices; focus = media controls only
hud - collapse hides the display, expand brings it back
hud_sounds - the clicks and ticks the display makes
unsupported - questions, chat, and anything the steps above cannot do, such as a device that is not listed

Sound, volume and mute mean pc unless the TV is named."""


def build_examples(world: World) -> list[tuple[str, list[dict]]]:
    """Worked examples from your own devices. They matter: without them the model
    gets about half of requests right, mostly by adding steps nobody asked for."""
    out: list[tuple[str, list[dict]]] = [
        ("quiet please", [{"tool": "mute", "device": "pc", "on": True}]),
        ("volume at 55", [{"tool": "volume", "device": "pc", "percent": 55}]),
        ("how tall is Everest", [{"tool": "unsupported"}]),
        ("start the dishwasher", [{"tool": "unsupported"}]),
        ("how hot is the graphics card running", [{"tool": "workspace", "name": "system"}]),
        ("get out of the way", [{"tool": "hud", "state": "collapse"}]),
        ("make it louder", [{"tool": "change_volume", "device": "pc", "by": 20}]),
    ]
    if world.scenes:
        scene = next(iter(world.scenes))
        out.append((f"set things up for {scene.lower()}", [{"tool": "scene", "name": scene}]))
    lights, plugs, tvs = world.of("light"), world.of("plug"), world.of("tv")
    if lights:
        first, last = lights[0], lights[-1]
        out += [
            (f"could you switch the {last.name.lower()} on", [{"tool": "power", "device": last.id, "on": True}]),
            (f"dim the {first.name.lower()}", [{"tool": "change_brightness", "device": first.id, "by": -20}]),
            (f"{last.name.lower()} at 70", [{"tool": "brightness", "device": last.id, "percent": 70}]),
            ("lights on", [{"tool": "power", "device": t.id, "on": True} for t in lights[:MAX_STEPS]]),
        ]
    if tvs:
        tv = tvs[0]
        out.append(("turn the tv up a bit", [{"tool": "change_volume", "device": tv.id, "by": 10}]))
        if apps := list(tv.choices("apps")):
            out.append((f"open {apps[0]} on the television", [{"tool": "tv_app", "device": tv.id, "name": apps[0]}]))
    if plugs:
        off = {"tool": "power", "device": plugs[0].id, "on": False}
        out.append((f"play the next one and turn off the {plugs[0].name.lower()}", [{"tool": "media", "key": "next"}, off]))
    return out


def tidy(text: str, steps: list[dict], world: World) -> list[dict]:
    """Rules the model mostly follows, enforced."""
    said = plain(text)
    tv_words = {"tv", "television", "telly", *(w for t in world.of("tv") for w in plain(t.name).split())}
    names_tv = bool(tv_words & set(said.split()))
    names_pc = bool({"pc", "computer", "laptop"} & set(said.split()))
    out: list[dict] = []
    for step in steps:
        if step["tool"] in ("volume", "change_volume", "mute") and step["device"] != "pc" and not names_tv:
            step = step | {"device": "pc"}
        elif step["tool"] == "mute" and step["device"] == "pc" and names_tv and not names_pc and world.of("tv"):
            step = step | {"device": world.of("tv")[0].id}
        elif step["tool"] == "tv_input" and plain(step["name"]) not in said:
            # An app that was named beats an input that was not.
            tv = world.thing(step["device"])
            if app := next((a for a in tv.choices("apps") if plain(a) in said), None) if tv else None:
                step = {"tool": "tv_app", "device": tv.id, "name": app}
        if step not in out:
            out.append(step)
    # A scene already sets everything, and "unsupported" next to real steps is noise.
    if scene := next((s for s in out if s["tool"] == "scene"), None):
        return [scene]
    return [s for s in out if s["tool"] != "unsupported"] or [{"tool": "unsupported"}]


class Ollama:
    """The local model server."""

    def __init__(self, web: httpx.AsyncClient | None = None) -> None:
        # trust_env off: requests must go to this PC, never through a proxy.
        self.web = web or httpx.AsyncClient(base_url=OLLAMA, timeout=httpx.Timeout(60.0, connect=1.0), trust_env=False)
        self.wanted = ""  # From devices.json. Blank means whatever is installed.
        self.model = ""
        self.state = "checking"  # checking, ready, loading, offline or no_model

    async def check(self) -> None:
        try:
            tags = (await self.web.get("/api/tags", timeout=3.0)).raise_for_status().json()["models"]
        except (httpx.HTTPError, ValueError, KeyError):
            self.state, self.model = "offline", ""
            return
        # Embedding models cannot write. Older servers do not list capabilities.
        names = [m["name"] for m in tags if "completion" in m.get("capabilities", ["completion"])]
        chosen = next((n for n in names if self.wanted and n.split(":")[0] == self.wanted.split(":")[0]), None)
        if self.wanted in names:
            chosen = self.wanted
        self.model = chosen or ("" if self.wanted else next(iter(names), ""))
        if self.state != "loading":
            self.state = "ready" if self.model else "no_model"

    async def warm(self) -> None:
        """Load the model ahead of the question, since that takes far longer than answering."""
        await self._post("/api/generate", {"model": self.model, "keep_alive": KEEP_LOADED})

    async def loaded(self) -> bool:
        try:
            running = (await self.web.get("/api/ps", timeout=3.0)).raise_for_status().json()["models"]
            return any(m["name"] == self.model for m in running)
        except (httpx.HTTPError, ValueError, KeyError):
            return False

    async def steps(self, text: str, world: World) -> list[dict]:
        messages = [{"role": "system", "content": build_prompt(world)}]
        for request, answer in build_examples(world):
            messages.append({"role": "user", "content": request})
            messages.append({"role": "assistant", "content": json.dumps({"steps": answer})})
        messages.append({"role": "user", "content": text})
        answer = await self._post(
            "/api/chat",
            {
                "model": self.model,
                "messages": messages,
                "format": build_schema(world),
                "stream": False,
                "keep_alive": KEEP_LOADED,
                "options": {"temperature": 0, "num_predict": 200, "num_ctx": 4096},
            },
        )
        try:
            steps = json.loads(answer["message"]["content"])["steps"]
            assert steps and all(isinstance(s, dict) and "tool" in s for s in steps)
        except (KeyError, TypeError, ValueError, AssertionError):
            log.warning("The model gave an unusable answer")
            raise Refused("The model gave an answer AETHER could not use. Try other words.") from None
        return steps[:MAX_STEPS]

    async def _post(self, path: str, body: dict) -> dict:
        if not self.model:
            raise Refused(self.problem)
        try:
            response = await self.web.post(path, json=body)
        except httpx.TimeoutException:
            raise Refused("The model took too long to answer") from None
        except httpx.HTTPError:
            self.state, self.model = "offline", ""
            raise Refused(self.problem) from None
        if response.status_code != 200:
            log.warning("Ollama answered %s", response.status_code)
            raise Refused(f"Ollama could not run {self.model}")
        return response.json()

    @property
    def problem(self) -> str:
        if self.state == "no_model":
            what = self.wanted or "llama3.1"
            return f"Run 'ollama pull {what}' to understand requests like that"
        if self.state in ("offline", "checking"):
            return "Start Ollama to understand requests like that. Short ones such as 'mute' work without it."
        return ""


# --- Carrying steps out ------------------------------------------------------------------------


@dataclass
class Done:
    """What happened, in the words shown under the command bar."""

    label: str
    error: str = ""


class Assistant:
    def __init__(
        self,
        publish: Callable[[dict], None],
        world: Callable[[], World],
        act: Callable[[str, str, object], Awaitable[None]],
        ollama: Ollama | None = None,
    ) -> None:
        self.publish = publish
        self.world = world
        self.act = act
        self.ollama = ollama or Ollama()
        self.hotkey = ""
        self.active: Callable[[], bool] = lambda: True
        self._lock = asyncio.Lock()
        self._sent: dict | None = None

    def announce(self) -> None:
        now = {"state": self.ollama.state, "model": self.ollama.model, "hotkey": self.hotkey}
        if now != self._sent:
            self._sent = now
            self.publish(now)

    async def run(self) -> None:
        try:
            while True:
                if self.active():
                    await self.ollama.check()
                    self.announce()
                await asyncio.sleep(CHECK_S)
        finally:
            await self.ollama.web.aclose()

    async def warm(self) -> None:
        """Called when you open the command bar, so the model is ready as you finish."""
        if not self.ollama.model:
            await self.ollama.check()
        if self.ollama.model and self.ollama.state == "ready" and not await self.ollama.loaded():
            self.ollama.state = "loading"
            self.announce()
            started = time.monotonic()
            try:
                await self.ollama.warm()
                log.info("Loaded %s in %.1f s", self.ollama.model, time.monotonic() - started)
            except Refused:
                pass  # Shown when you ask something.
            if self.ollama.state == "loading":
                self.ollama.state = "ready"
        self.announce()

    async def ask(self, text: str) -> dict:
        """Returns {"steps": [...], "hud": [...]}. Raises Refused if nothing could be done."""
        text = " ".join(text.split())[:MAX_TEXT]
        if not text:
            raise Refused("Say or type what you want")
        async with self._lock:
            world = self.world()
            started = time.monotonic()
            steps, how = match_phrase(text, world), "phrase"
            if steps is None:
                if not self.ollama.model:
                    await self.ollama.check()
                    self.announce()
                steps, how = tidy(text, await self.ollama.steps(text, world), world), self.ollama.model
            # The words themselves stay out of the log: they are yours.
            log.info("%s in %.2f s (%s)", ", ".join(s["tool"] for s in steps), time.monotonic() - started, how)
            hud: list[dict] = []
            done = [await self._carry_out(step, world, hud) for step in steps]
            return {"steps": [d.__dict__ for d in done], "hud": hud}

    async def _carry_out(self, step: dict, world: World, hud: list[dict]) -> Done:
        try:
            label, order = self._plan(step, world)
            if "act" in order:
                await self.act(*order["act"])
            if "hud" in order:
                hud.append(order["hud"])
            return Done(label)
        except (Refused, Unreachable) as exc:
            return Done(self._subject(step, world), str(exc))
        except (KeyError, TypeError, ValueError):
            return Done(self._subject(step, world), "That request did not make sense")

    @staticmethod
    def _subject(step: dict, world: World) -> str:
        thing = world.thing(str(step.get("device", "")))
        return thing.name if thing else str(step.get("name", "This PC"))

    def _plan(self, step: dict, world: World) -> tuple[str, dict]:
        """A label for one step, and the command that does it, or a change to the HUD."""
        tool = step["tool"]
        device = step.get("device")
        thing = world.thing(device) if device else None
        if device and device != "pc" and thing is None:
            raise Refused("There is no such device")
        name = "PC" if device == "pc" else thing.name if thing else ""
        demo = " (demo)" if thing and thing.demo else ""
        do = lambda to, action, value=None: {"act": (to, action, value)}  # noqa: E731

        match tool:
            case "scene":
                return f"{step['name']} scene", do("scene", "activate", step["name"])
            case "power":
                on = bool(step["on"])
                return f"{name} {'on' if on else 'off'}{demo}", do(device, "on", on)
            case "brightness" | "change_brightness":
                if tool == "brightness":
                    level = int(step["percent"])
                else:
                    now = thing.state.get("brightness") or 0 if thing.state.get("on") else 0
                    level = min(100, max(0, now + int(step["by"])))
                if level == 0:
                    return f"{name} off{demo}", do(device, "on", False)
                return f"{name} {level}%{demo}", do(device, "brightness", level)
            case "volume" | "change_volume":
                now = world.volume if device == "pc" else thing.state.get("volume")
                if tool == "volume":
                    level = int(step["percent"])
                elif now is None:
                    raise Refused("Its current volume is unknown")
                else:
                    level = min(100, max(0, now + int(step["by"])))
                return f"{name} volume {level}{demo}", do(device, "volume", level)
            case "mute":
                on = bool(step["on"])
                return f"{name} {'muted' if on else 'unmuted'}{demo}", do(device, "muted", on)
            case "media":
                label = {"play_pause": "Play or pause", "next": "Next track", "previous": "Previous track"}[step["key"]]
                return label, do("pc", "media", MEDIA[step["key"]])
            case "tv_input":
                return f"{name}: {step['name']}{demo}", do(device, "input", thing.choices("inputs")[step["name"]])
            case "tv_app":
                return f"{name}: {step['name']}{demo}", do(device, "app", thing.choices("apps")[step["name"]])
            case "open_app":
                return f"Opened {step['name']}", do("pc", "launch", step["name"])
            case "wake":
                return f"Wake signal to {name}{demo}", do(device, "wake")
            case "scan_network":
                return "Scanning the network", do("lan", "scan") | {"hud": {"workspace": "room"}}  # Where the results are.
            case "workspace":
                return f"{WORKSPACES[step['name']]} workspace", {"hud": {"workspace": step["name"]}}
            case "hud":
                hide = step["state"] == "collapse"
                return "HUD hidden" if hide else "HUD shown", {"hud": {"collapsed": hide}}
            case "hud_sounds":
                on = bool(step["on"])
                return f"HUD sounds {'on' if on else 'off'}", {"hud": {"sounds": on}}
        raise Refused("AETHER cannot do that. It controls your devices, scenes, sound, media, apps and this HUD.")
