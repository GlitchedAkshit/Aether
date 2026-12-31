"""devices.json: your devices, scenes and apps. Secrets stay in this process."""

from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Annotated, Literal, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, ValidationError

log = logging.getLogger("aether.config")


def normal_mac(value: str) -> str:
    """'' or aa:bb:cc:dd:ee:ff, whatever separators were typed."""
    if not value.strip():
        return ""
    digits = re.sub(r"[\s:.\-]", "", value).lower()
    if not re.fullmatch(r"[0-9a-f]{12}", digits):
        raise ValueError("should look like AA:BB:CC:DD:EE:FF")
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def plain_host(value: str) -> str:
    value = value.strip()
    if value and not re.fullmatch(r"[A-Za-z0-9.\-]+(:\d{1,5})?", value):
        raise ValueError("should be just an IP address or name, such as 192.168.1.50")
    return value


def web_url(value: str) -> str:
    value = value.strip()
    if value and not re.match(r"https?://[^/\s]+", value):
        raise ValueError("should start with http:// or https://")
    return value


Mac = Annotated[str, AfterValidator(normal_mac)]
Host = Annotated[str, AfterValidator(plain_host)]
Url = Annotated[str, AfterValidator(web_url)]
BLANK = SecretStr("")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # A misspelt setting is an error, not a surprise.


class Device(Strict):
    name: str = Field(min_length=1, max_length=40)

    @property
    def kind(self) -> str:
        return "light"

    @property
    def configured(self) -> bool:
        """False while its details are blank, which makes it a demo device."""
        raise NotImplementedError


class Bravia(Device):
    type: Literal["bravia"]
    host: Host = ""
    psk: SecretStr = BLANK
    mac: Mac = ""

    kind = property(lambda self: "tv")
    configured = property(lambda self: bool((self.host or self.mac) and self.psk.get_secret_value()))


class Hue(Device):
    type: Literal["hue"]
    host: Host = ""
    key: SecretStr = BLANK
    light: str = Field(default="1", pattern=r"^\w+$")

    configured = property(lambda self: bool(self.host and self.key.get_secret_value()))


class HomeAssistant(Device):
    type: Literal["home_assistant"]
    url: Url = ""
    token: SecretStr = BLANK
    entity: str = Field(pattern=r"^[a-z_]+\.[a-z0-9_]+$")

    kind = property(lambda self: "light" if self.entity.startswith("light.") else "plug")
    configured = property(lambda self: bool(self.url and self.token.get_secret_value()))


class Webhook(Device):
    """Anything with plain on/off links: Shelly, Tasmota, WLED, your own scripts."""

    type: Literal["webhook"]
    on: Url = ""
    off: Url = ""
    brightness: Url = ""
    method: Literal["GET", "POST"] = "GET"

    kind = property(lambda self: "light" if self.brightness else "plug")
    configured = property(lambda self: bool(self.on and self.off))


class Tuya(Device):
    type: Literal["tuya"]
    host: Host = ""
    device_id: str = ""
    local_key: SecretStr = BLANK
    version: Literal[3.1, 3.2, 3.3, 3.4, 3.5] = 3.3
    plug: bool = False

    kind = property(lambda self: "plug" if self.plug else "light")
    configured = property(lambda self: bool(self.host and self.device_id and self.local_key.get_secret_value()))


class Computer(Device):
    type: Literal["computer"]
    mac: Mac = ""
    host: Host = ""

    kind = property(lambda self: "computer")
    configured = property(lambda self: bool(self.mac))


AnyDevice = Annotated[Union[Bravia, Hue, HomeAssistant, Webhook, Tuya, Computer], Field(discriminator="type")]


class Wanted(Strict):
    """What a scene sets on one device. Anything left out is not touched."""

    on: bool | None = None
    brightness: int | None = Field(default=None, ge=1, le=100)
    volume: int | None = Field(default=None, ge=0, le=100)
    muted: bool | None = None
    input: str | None = None
    app: str | None = None


class App(Strict):
    name: str = Field(min_length=1, max_length=24)
    run: str | list[str] = Field(min_length=1)


class Scan(Strict):
    auto: bool = True
    every_s: int = Field(default=120, ge=30)


class AssistantSettings(Strict):
    model: str = Field(default="", max_length=80)  # An Ollama model. Blank uses the one you have.
    hotkey: str = Field(default="Ctrl+Alt+A", pattern=r"^((Ctrl|Alt|Shift|Super)\+){1,3}\w+$")


class Config(Strict):
    readme: str = ""
    demo: Literal["auto", "always", "never"] = "auto"
    scan: Scan = Scan()
    devices: dict[Annotated[str, Field(pattern=r"^[a-z0-9_\-]{1,32}$")], AnyDevice] = {}
    scenes: dict[Annotated[str, Field(min_length=1, max_length=24)], dict[str, Wanted]] = {}
    apps: list[App] = []
    assistant: AssistantSettings = AssistantSettings()

    def model_post_init(self, _) -> None:
        if reserved := {"lan", "pc", "scene", "assistant", "voice"} & self.devices.keys():
            raise ValueError(f"'{reserved.pop()}' is a reserved device id, pick another")
        for scene, wanted in self.scenes.items():
            for device in wanted:
                if device not in self.devices:
                    raise ValueError(f"scene '{scene}' mentions '{device}', which is not in devices")


def explain(error: Exception) -> str:
    """One readable line. Never includes the offending value: it could be a key."""
    if isinstance(error, json.JSONDecodeError):
        return f"devices.json line {error.lineno}: {error.msg}"
    if isinstance(error, ValidationError):
        first = error.errors(include_input=False, include_url=False, include_context=False)[0]
        types = {"bravia", "hue", "home_assistant", "webhook", "tuya", "computer"}
        where = ".".join(str(part) for part in first["loc"] if part not in types)
        message = first["msg"].removeprefix("Value error, ")
        return f"devices.json {where}: {message}" if where else f"devices.json: {message}"
    if isinstance(error, UnicodeDecodeError):
        return "devices.json is not saved as UTF-8 text"
    return f"devices.json could not be read ({type(error).__name__})"


class ConfigStore:
    """Loads devices.json and notices edits. A broken edit keeps the last good
    settings and reports what is wrong."""

    def __init__(self, path: Path, template: Path | None = None, demo: bool = False) -> None:
        self.path = path
        self.template = template
        self.demo = demo
        self.current = Config()
        self.error = ""
        self._stamp: tuple[int, int] | None = None

    def refresh(self) -> bool:
        """Reload if the file changed. True when anything is different."""
        try:
            if not self.path.exists() and self.template and self.template.exists():
                shutil.copyfile(self.template, self.path)
                log.info("Created %s from the template", self.path.name)
            info = self.path.stat()
        except OSError as exc:
            changed = self.error == "" or self._stamp is not None
            self._stamp, self.error = None, explain(exc)
            return changed
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        try:
            # utf-8-sig, because Notepad and PowerShell may add a byte order mark.
            config = Config.model_validate(json.loads(self.path.read_text("utf-8-sig")))
            self.error = ""
        except (ValueError, OSError) as exc:  # Covers JSON, encoding and validation errors.
            self.error = explain(exc)
            log.warning("%s", self.error)
            return True
        if self.demo:
            config.demo = "always"
        self.current = config
        log.info("Loaded %d devices, %d scenes, %d apps", len(config.devices), len(config.scenes), len(config.apps))
        return True
