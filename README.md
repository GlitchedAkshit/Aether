# AETHER

A transparent Windows HUD you control with your bare hands. A webcam tracks your hands, and you
pinch in the air to move panels that float over your desktop, or type or say what you want. Everything
runs on this PC: the camera image never leaves the sidecar process, speech is recognised here, and nothing
is sent to the cloud. Room controls talk only to the addresses you put in `devices.json`.

## Run

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

The first run installs dependencies, downloads a speech model (141 MB, from Hugging Face) and compiles the
app. Later runs start straight away.

| Option | What it does |
| --- | --- |
| `-Simulate` | Uses a scripted hand instead of the webcam |
| `-Demo` | Shows an invented network and invented devices instead of yours |
| `-Camera 1` | Uses a different webcam |
| `-Dev` | Hot reload while editing the HUD |

You need Python 3.11, Node.js 20.19 or newer, Rust, and the Visual Studio C++ Build Tools. Commands in your
own words also need [Ollama](https://ollama.com) with a model, such as `ollama pull llama3.1`.

## Use

- **Raise a hand**, fingers up, to take control. A hand resting on the desk or keyboard is drawn dimmed
  in the tracking panel and ignored.
- **Move your whole hand** to move the reticle. It follows the centre of your palm, so your fingers are
  free to pinch without shifting your aim. Slow movement is geared down for precision: the reticle's
  ticks close in to a fine cross-hair when that is active.
- **Pinch** thumb and index over a panel to pick it up. A dashed outline shows where it will land. Open
  your fingers to let go or throw it.
- **Pinch the 3D core** with one hand and move to turn it. **Pinch with both hands** and pull apart to
  open it into CPU, GPU, memory and network layers; push together to close it.
- **Pinch a button** to press it. **Pinch a slider or the volume dial** and move to change it; it starts
  from its current value, so grabbing it off-centre does not make it jump.
- **System**, **Room** and **Focus** in the status bar switch workspace. Press the active one to clear the
  middle of the screen. **Mute** silences AETHER's own sounds, and **Hide** folds it all into the corner.
  Panels stay where you leave them, also after a restart.
- **On the network map**, pinch a device for its details. Pull apart with both hands to show every
  address and ping, or move one pinched hand to turn the map. Distance from the router shows ping time.
- **The mouse** works on panels too. Everywhere else, clicks go to the window underneath.
- **Quit** from the status bar at the bottom left or the tray icon.

### Gestures

Each held gesture fills an amber ring around the reticle and happens when the ring closes. Open or relax
your hand before then to cancel. They work with one raised hand; two hands are for the core and the map.

| Do this | What happens |
| --- | --- |
| Hold an **open palm**, fingers spread wide, away from any panel | The menu opens around your hand. Move to a slice and pinch. |
| Hold a **fist** | Hides the HUD. If the menu is open, closes that instead. |
| Hold an **open palm** while the HUD is hidden | Brings it back |
| **Swipe** an open palm sideways, fast | Next or previous workspace |

### Commands

- **Hold `Ctrl+Alt+A`**, speak, and let go. The microphone is open only while you hold.
- **Tap `Ctrl+Alt+A`** to type instead. Enter runs it, Esc closes, and the up arrow brings back earlier ones.
- With your hand: pinch and hold **Ask** in the status bar, or **Hold to talk** in the menu.

Try "cinema mode", "mute the TV", "scan the wifi", "how is my GPU doing", "dim the desk lamp a bit and turn
the fan on", or "hide the HUD". Short, plain ones run instantly and work without Ollama. Anything else goes to
your Ollama model, which can only pick from the devices, scenes and apps in your `devices.json`. The first
question after a while takes about 20 seconds while Ollama loads the model.

Speech is English only. For better accuracy at about three times the wait, delete `sidecar\models\whisper` and
run this from the `sidecar` folder: `.venv\Scripts\python -m aether.voice models/whisper small.en`

## Your devices

The first start creates `devices.json` from `devices.example.json`. Open it in any editor: changes apply
as soon as you save, and the Room panel says what is wrong if there is a mistake. A device with blank
details runs as a demo, so you can try everything first.

| `type` | Fill in | Where to find it |
| --- | --- | --- |
| `bravia` | `host`, `psk`, `mac` | On the TV, in the network settings, open *IP control*. Set authentication to *Normal and Pre-Shared Key* and choose a key. Turn on *Remote start* so it can be switched on from standby. Menu names vary by model. |
| `hue` | `host`, `key`, `light` | The bridge's address, an API username, and the light's number |
| `home_assistant` | `url`, `token`, `entity` | A long-lived access token from your Home Assistant profile page |
| `tuya` | `host`, `device_id`, `local_key`, `version`, `plug` | Run `sidecar\.venv\Scripts\python -m tinytuya wizard` |
| `webhook` | `on`, `off`, optional `brightness`, `method` | Any links that switch the device, such as Shelly, Tasmota or WLED. Write `{brightness}` where the number goes. |
| `computer` | `mac`, optional `host` | Click the PC on the network map to see its MAC. Wake-on-LAN must be on in its BIOS and network adapter. |

- **`scenes`** set several devices at once. Leave out anything a scene should not touch.
- **`apps`** are the buttons under *This PC*. `run` takes a program, file, folder or link, or a list such as
  `["code.cmd", "D:\\Projects"]`. Nothing outside this list can be started from the HUD.
- **`assistant.model`** picks an Ollama model by name. Blank uses the first one you have. **`assistant.hotkey`**
  changes the hotkey, for example `"Ctrl+Shift+Space"`.
- **`demo`** is `auto` (stand-ins for devices that do not answer, labelled *demo*), `never` or `always`.
- **`scan.auto`**: set it to `false` to scan only when you press *Scan*, for example on a work network.

`devices.json` holds real addresses and keys, so `.gitignore` keeps it out of git. Keys stay in the
sidecar: they are never sent to the HUD or written to the log.

## If tracking feels off

- **Low frame rate:** webcams slow down in dim light. Add light in front of you. The Hand tracking
  panel shows the real camera rate.
- **Pinch triggers too early or too late:** watch *Pinch ratio* in that panel while you pinch, then
  change `pinch_enter` and `pinch_exit` in `sidecar/aether/hands.py`.
- **A raised hand is ignored:** come closer to the camera, or lower `raise_size` in the same file.
- **The reticle is too sensitive or too slow:** in the same file, `slow_gain` sets fine aiming (lower is
  finer), and a larger `region` makes all movement less sensitive.
- **Gestures happen when you did not mean them, or not when you did:** *Gesture* in that panel shows what it
  sees. In the same file, raise `spread` if the menu opens by itself, or lower it if it will not open. Raise
  `swipe_speed` and `swipe_distance` for fewer accidental swipes.
- **Camera will not open:** close other apps using it, and check Windows Settings > Privacy > Camera.

## Layout

```
start.ps1      Launcher
sidecar/       Python: camera, hand tracking, gestures, telemetry, network scan, device control, commands, voice
src/core/      Three.js system core and its GLSL shaders
src/map/       Network map
src/hud/       Panels, controls, reticle, status bar, menu and command bar
src/lib/       Interaction engine, gestures, workspaces, spring physics, sound, sidecar link
src-tauri/     Rust: transparent window, click-through, hotkey, tray icon
```

## Tests

```powershell
npm test
sidecar\.venv\Scripts\python -m pytest sidecar -c sidecar\pytest.ini
cargo test --manifest-path src-tauri\Cargo.toml
```

The Python tests need the dev packages first: `sidecar\.venv\Scripts\pip install -r sidecar\requirements-dev.txt`
