import asyncio
import json

import httpx
import pytest

from aether.adapters import Refused
from aether.assistant import Assistant, Ollama, Thing, World, build_examples, build_schema, match_phrase, tidy


def choices(*names):
    return [{"id": f"id-{n}", "name": n} for n in names]


def make_world():
    tv = Thing("tv", "Living room TV", "tv", state={"on": True, "volume": 24, "inputs": choices("HDMI 1"), "apps": choices("YouTube")})
    lamp = Thing("desk", "Desk lamp", "light", demo=True, state={"on": True, "brightness": 60})
    return World([tv, lamp, Thing("fan", "Fan plug", "plug"), Thing("tower", "Tower PC", "computer")], {"Cinema": "", "Night": ""}, ["Terminal"], 36)


WORLD = make_world()


@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("Mute.", {"tool": "mute", "device": "pc", "on": True}),
        ("Hey Aether, cinema mode please", {"tool": "scene", "name": "Cinema"}),
        ("Set the volume to 30%.", {"tool": "volume", "device": "pc", "percent": 30}),
        ("volume 400", {"tool": "volume", "device": "pc", "percent": 100}),
        ("turn off the desk lamp", {"tool": "power", "device": "desk", "on": False}),
        ("Collapse HUD", {"tool": "hud", "state": "collapse"}),
        ("open the terminal", {"tool": "open_app", "name": "Terminal"}),
    ],
)
def test_plain_phrases_need_no_model(said, want):
    assert match_phrase(said, WORLD) == [want]


@pytest.mark.parametrize("said", ["make it cosy in here", "mute the tv", "open cmd", "cinema mode but keep the lamp on", "everything on", ""])
def test_anything_unclear_is_left_to_the_model(said):
    assert match_phrase(said, WORLD) is None


def test_everything_off_reaches_every_device_but_not_computers():
    assert [s["device"] for s in match_phrase("turn everything off", WORLD)] == ["tv", "desk", "fan"]
    assert [s["device"] for s in match_phrase("all lights on", WORLD)] == ["desk"]


def test_schema_only_offers_what_exists():
    text = json.dumps(build_schema(WORLD))
    assert "Terminal" in text and "YouTube" in text and '"tower"' in text
    bare = json.dumps(build_schema(World()))
    for tool in ("scene", "power", "brightness", "tv_app", "open_app", "wake"):
        assert f'"const": "{tool}"' not in bare
    assert '"const": "volume"' in bare


def test_examples_only_use_steps_the_schema_allows():
    for world in (WORLD, World()):
        allowed = {t["properties"]["tool"]["const"] for t in build_schema(world)["properties"]["steps"]["items"]["anyOf"]}
        for _, steps in build_examples(world):
            assert {s["tool"] for s in steps} <= allowed


def test_sound_means_the_pc_unless_the_tv_is_named():
    up = {"tool": "change_volume", "device": "tv", "by": 20}
    assert tidy("crank the volume up", [up], WORLD)[0]["device"] == "pc"
    assert tidy("crank the tv up", [up], WORLD)[0]["device"] == "tv"
    assert tidy("silence the television", [{"tool": "mute", "device": "pc", "on": True}], WORLD)[0]["device"] == "tv"


def test_a_scene_stands_alone_and_noise_is_dropped():
    scene, off = {"tool": "scene", "name": "Night"}, {"tool": "power", "device": "desk", "on": False}
    assert tidy("good night", [scene, off], WORLD) == [scene]
    assert tidy("lamp off", [off, off, {"tool": "unsupported"}], WORLD) == [off]


def test_a_named_app_beats_an_input_nobody_mentioned():
    assert tidy("put youtube on", [{"tool": "tv_input", "device": "tv", "name": "HDMI 1"}], WORLD) == [
        {"tool": "tv_app", "device": "tv", "name": "YouTube"}
    ]


# --- The whole path, with a stand-in for Ollama ---


def rig(answer=None, status=200, tags=("llama3.1:latest",)):
    """An assistant whose model always gives `answer`, and a list of what it did."""
    done, sent = [], []

    def serve(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": t, "capabilities": ["embedding" if "embed" in t else "completion"]} for t in tags]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        sent.append(json.loads(request.content))
        return httpx.Response(status, json={"message": {"content": answer if isinstance(answer, str) else json.dumps({"steps": answer})}})

    async def act(to, action, value):
        if to == "tv":
            raise Refused("The TV said no")
        done.append((to, action, value))

    web = httpx.AsyncClient(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(serve))
    return Assistant(lambda body: None, make_world, act, Ollama(web)), done, sent


def ask(assistant, text):
    return asyncio.run(assistant.ask(text))


def test_carries_out_steps_and_reports_each_one():
    steps = [{"tool": "change_brightness", "device": "desk", "by": -20}, {"tool": "power", "device": "tv", "on": False}]
    assistant, done, _ = rig(steps)
    result = ask(assistant, "dim the lamp a little and kill the telly")
    assert done == [("desk", "brightness", 40)]  # From 60.
    assert result["steps"] == [{"label": "Desk lamp 40% (demo)", "error": ""}, {"label": "Living room TV", "error": "The TV said no"}]


def test_hud_steps_go_back_to_the_hud():
    assistant, done, _ = rig([{"tool": "workspace", "name": "system"}])
    assert ask(assistant, "how is the gpu doing")["hud"] == [{"workspace": "system"}]
    assert done == []
    assert ask(assistant, "scan the wifi")["hud"] == [{"workspace": "room"}]
    assert done == [("lan", "scan", None)]


@pytest.mark.parametrize(
    "answer",
    ["not json", "{}", [], [{"no": "tool"}]],
)
def test_an_unusable_answer_changes_nothing(answer):
    assistant, done, _ = rig(answer)
    with pytest.raises(Refused, match="could not use"):
        ask(assistant, "do something odd")
    assert done == []


@pytest.mark.parametrize(
    "step",
    [
        {"tool": "format_disk"},
        {"tool": "power", "device": "neighbour", "on": True},
        {"tool": "brightness", "device": "desk"},
        {"tool": "tv_app", "device": "tv", "name": "Not installed"},
        {"tool": "volume", "device": "fan", "percent": "loud"},
    ],
)
def test_steps_outside_the_schema_are_refused(step):
    """Ollama enforces the schema, but nothing here relies on that."""
    assistant, done, _ = rig([step])
    result = ask(assistant, "please do something unusual")
    assert result["steps"][0]["error"] and done == []


def test_works_without_ollama_for_simple_phrases():
    def refuse(request):
        raise httpx.ConnectError("refused")

    web = httpx.AsyncClient(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(refuse))
    done = []

    async def act(*call):
        done.append(call)

    async def go():
        assistant = Assistant(lambda body: None, make_world, act, Ollama(web))
        await assistant.ask("cinema mode")
        with pytest.raises(Refused, match="Start Ollama"):
            await assistant.ask("make it cosy")
        assert assistant.ollama.state == "offline"

    asyncio.run(go())
    assert done == [("scene", "activate", "Cinema")]


@pytest.mark.parametrize(
    ("tags", "wanted", "model", "state"),
    [
        (("nomic-embed:latest", "llama3.1:latest"), "", "llama3.1:latest", "ready"),
        (("llama3.1:latest", "qwen3:8b"), "qwen3", "qwen3:8b", "ready"),
        (("llama3.1:latest",), "mistral", "", "no_model"),
        ((), "", "", "no_model"),
    ],
)
def test_picks_a_model_that_can_write(tags, wanted, model, state):
    async def go():
        assistant, _, _ = rig(tags=tags)
        assistant.ollama.wanted = wanted
        await assistant.ollama.check()
        return assistant.ollama

    ollama = asyncio.run(go())
    assert (ollama.model, ollama.state) == (model, state)


def test_long_requests_are_cut_short():
    assistant, _, sent = rig([{"tool": "unsupported"}])
    ask(assistant, "blah " * 5000)
    assert len(sent[-1]["messages"][-1]["content"]) <= 300
