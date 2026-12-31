import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { link } from "../lib/link";
import type { LanHost, LanMessage, RoomMessage } from "../lib/protocol";
import { stage } from "../lib/stage";
import { Glyph } from "./glyphs";
import { kindName, ping, title } from "./layout";
import { CROWDED, NetMap } from "./map";

/** Side panels are 264 px wide with 24 px margins; the map keeps clear of them. */
const SIDE = 300;

interface NodeProps {
  host: LanHost;
  map: NetMap | null;
  selected: boolean;
  onSelect: () => void;
}

function NodeButton({ host, map, selected, onSelect }: NodeProps) {
  const ref = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (!map) return;
    map.attach(host.key, ref.current);
    const remove = stage.addFixed(`node-${host.key}`, ref.current!);
    return () => {
      map.attach(host.key, null);
      remove();
    };
  }, [map, host.key]);

  return (
    <button
      ref={ref}
      type="button"
      data-air
      className="node"
      data-online={host.online}
      aria-pressed={selected}
      aria-label={`${title(host)}, ${host.ip}, ${ping(host)}`}
      onClick={onSelect}
    >
      <Glyph kind={host.kind} />
      <span className="tag">
        <b>{title(host)}</b>
        <small className="mono">{host.ip}</small>
        <small className="mono">{ping(host)}</small>
      </span>
    </button>
  );
}

function Details({ host, room, demo }: { host: LanHost; room: RoomMessage | null; demo: boolean }) {
  const [message, setMessage] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => stage.addFixed("details", ref.current!), []);
  useEffect(() => setMessage(""), [host.key]);

  const entry = room?.devices.find((d) => (d.mac && d.mac === host.mac) || (d.host && d.host === host.ip));
  const role = !entry ? kindName(host) : entry.link === "live" ? `Controlled as ${entry.name}` : `Listed as ${entry.name}, not connected`;
  const facts: [string, string][] = [
    ["Address", host.ip],
    ["Hardware", host.mac ? `${host.mac}${host.private_mac ? " (private)" : ""}` : "--"],
    ["Maker", [...new Set([host.vendor, host.model ?? (host.kind === "router" ? host.name : null)])].filter(Boolean).join(" ") || "unknown"],
    ["Ping", ping(host)],
  ];
  const wake = async () => {
    const error = await link.send("lan", "wake", host.key);
    setMessage(error || (demo ? "Demo device, nothing was sent" : "Wake signal sent"));
  };

  return (
    <div ref={ref} className="details" role="region" aria-label={`Details for ${title(host)}`}>
      <header>
        <h2>{title(host)}</h2>
        <span className="dim">{message || role}</span>
        {host.mac && host.kind !== "self" && host.kind !== "router" && (
          <button type="button" data-air className="chip" onClick={wake}>Wake</button>
        )}
      </header>
      <dl>
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt className="dim">{name}</dt>
            <dd className="mono">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export function MapView({ shown, lan, room }: { shown: boolean; lan: LanMessage | null; room: RoomMessage | null }) {
  const root = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<NetMap | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  useLayoutEffect(() => {
    const instance = new NetMap(root.current!, canvas.current!, stage.cue);
    const fit = () => {
      const w = Math.min(1000, Math.max(420, innerWidth - SIDE * 2));
      const h = innerHeight - 32;
      const x = Math.round((innerWidth - w) / 2);
      Object.assign(root.current!.style, { left: `${x}px`, top: "16px", width: `${w}px`, height: `${h}px` });
      instance.resize(x, 16, w, h);
      stage.nudge();
    };
    fit();
    setMap(instance);
    addEventListener("resize", fit);
    const removers = [stage.addActor(instance), stage.addFixed("map-bar", bar.current!)];
    return () => {
      removers.forEach((remove) => remove());
      removeEventListener("resize", fit);
    };
  }, []);

  useLayoutEffect(() => {
    map?.show(shown);
    stage.nudge();
  }, [map, shown]);
  useLayoutEffect(() => {
    map?.setNetwork(lan);
    stage.nudge();
  }, [map, lan]);
  useLayoutEffect(() => {
    map?.select(selected);
    stage.nudge();
  }, [map, selected]);

  const devices = lan?.devices ?? [];
  const online = devices.filter((d) => d.online).length;
  const chosen = devices.find((d) => d.key === selected);
  const status = !lan
    ? "Waiting for the sidecar"
    : lan.state === "offline"
      ? "Not connected to a private network"
      : lan.state === "error"
        ? "The scan failed. The sidecar log says why."
        : `${online} of ${devices.length} online`;

  return (
    <div ref={root} className="map" data-crowded={devices.length > CROWDED} hidden>
      <canvas ref={canvas} aria-hidden="true" />
      <div ref={bar} className="map-bar">
        <strong>Network</strong>
        {lan?.demo ? <span className="dim">demo devices</span> : lan?.subnet && <span className="mono dim">{lan.subnet}</span>}
        <span className="mono" data-active={lan?.state === "scanning"}>{lan?.state === "scanning" ? "scanning" : status}</span>
        <button type="button" data-air disabled={!lan || lan.state === "scanning"} onClick={() => void link.send("lan", "scan")}>
          Scan
        </button>
      </div>
      {devices.map((host) => (
        <NodeButton
          key={host.key}
          host={host}
          map={map}
          selected={host.key === selected}
          onSelect={() => setSelected(host.key === selected ? null : host.key)}
        />
      ))}
      {chosen ? (
        <Details host={chosen} room={room} demo={!!lan?.demo} />
      ) : (
        devices.length > 0 && <p className="map-hint">Further from the router means a slower ping from this PC</p>
      )}
    </div>
  );
}
