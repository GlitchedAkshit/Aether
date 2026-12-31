import { useState } from "react";
import type { Choice, RoomDevice, RoomMessage } from "../lib/protocol";
import { Chip, Slider, Toggle, useCommands } from "./controls";
import { Panel } from "./Panel";

type Send = (action: string, value?: boolean | number | string | null) => void;

const FAVOURITES = /youtube|netflix|prime|disney|hotstar|spotify|plex/i;
/** A TV lists dozens of apps. Show the ones people open, and few enough to pinch. */
const shortlist = (apps: Choice[]) => [...apps].sort((a, b) => +FAVOURITES.test(b.name) - +FAVOURITES.test(a.name)).slice(0, 4);

/** What the row says about itself. Demo is only repeated per row when some devices are real. */
function status(d: RoomDevice, mixed: boolean): string {
  if (d.link === "demo") return mixed ? "demo" : "";
  if (d.link !== "live") return d.link === "checking" ? "checking" : "unavailable";
  return d.kind === "computer" ? (d.state.on ? "online" : "asleep") : "";
}

function Sources({ device, send }: { device: RoomDevice; send: Send }) {
  const [open, setOpen] = useState(false);
  const { inputs = [], apps = [], input } = device.state;
  const current = inputs.find((i) => i.id === input);
  return (
    <>
      <div className="chips">
        <Chip label={open ? "Hide sources" : `Source${current ? `: ${current.name}` : "s"}`} active={open} onClick={() => setOpen(!open)} />
        <Chip label="Home" onClick={() => send("key", "home")} />
      </div>
      {open && (
        <div className="chips">
          {inputs.map((i) => (
            <Chip key={i.id} label={i.name} active={i.id === input} onClick={() => send("input", i.id)} />
          ))}
          {shortlist(apps).map((a) => (
            <Chip key={a.id} label={a.name} onClick={() => send("app", a.id)} />
          ))}
        </div>
      )}
    </>
  );
}

function DeviceRow({ device: d, mixed, send }: { device: RoomDevice; mixed: boolean; send: Send }) {
  const { on, brightness, volume, muted } = d.state;
  const usable = d.link === "live" || d.link === "demo";
  const can = (action: string) => usable && d.actions.includes(action);
  return (
    <li className="device" data-link={d.link}>
      <div className="device-head">
        {d.kind === "computer" ? (
          <span className="toggle" data-static>
            <i data-on={!!on} />
            <b>{d.name}</b>
          </span>
        ) : (
          <Toggle label={d.name} on={!!on} disabled={!usable} onToggle={() => send("on", !on)} />
        )}
        {can("brightness") && (
          <Slider label={`${d.name} brightness`} value={on ? (brightness ?? 100) : 0} min={1} dim={!on} onChange={(v) => send("brightness", v)} />
        )}
        {status(d, mixed) && <span className="mono dim">{status(d, mixed)}</span>}
        {can("wake") && !on && <Chip label="Wake" onClick={() => send("wake")} />}
      </div>
      {d.kind === "tv" && on && usable && (
        <>
          {volume != null && (
            <div className="row">
              <Slider label={`${d.name} volume`} value={volume} dim={!!muted} onChange={(v) => send("volume", v)} />
              <Chip label={muted ? "Unmute" : "Mute"} active={!!muted} onClick={() => send("muted", !muted)} />
            </div>
          )}
          <Sources device={d} send={send} />
        </>
      )}
      {d.note && <p className="note">{d.note}</p>}
    </li>
  );
}

export function RoomPanel({ room, online }: { room: RoomMessage | null; online: boolean }) {
  const { fault, send } = useCommands();
  const devices = room?.devices ?? [];
  const demos = devices.filter((d) => d.link === "demo").length;
  const note = !devices.length ? undefined : demos === devices.length ? "demo devices" : `${devices.length - demos} of ${devices.length} real`;

  return (
    <Panel id="room" title="Room" note={note} order={2} place={() => [24, 24]}>
      <div className="stack" data-stale={!online}>
        {room?.problem && <p className="fault">{room.problem}</p>}
        {!!room?.scenes.length && (
          <div className="chips even" role="group" aria-label="Scenes">
            {room.scenes.map((name) => (
              <Chip key={name} label={name} active={name === room.scene} onClick={() => send("scene", "activate", name)} />
            ))}
          </div>
        )}
        {devices.length ? (
          <ul className="devices">
            {devices.map((d) => (
              <DeviceRow key={d.id} device={d} mixed={demos < devices.length} send={(action, value = null) => send(d.id, action, value)} />
            ))}
          </ul>
        ) : (
          <p className="dim">{room ? "Add your TV and lights to devices.json" : "Waiting for the sidecar"}</p>
        )}
        {fault && <p className="fault" role="alert">{fault}</p>}
      </div>
    </Panel>
  );
}
