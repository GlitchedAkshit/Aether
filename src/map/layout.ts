/** Where devices sit on the map. The router is the centre, because all their
 * traffic passes through it. Distance from it shows ping time. */

import type { LanHost } from "../lib/protocol";

/** Ping times that get a labelled ring, in milliseconds. */
export const RINGS = [5, 20, 80] as const;
const SLOWEST = 200;
const NEAREST = 0.26;
const FARTHEST = 0.84;
/** Devices with no ping time: silent to pings, or offline. */
export const SILENT = 1;

/** 0..1 from the centre. Logarithmic, since most pings on a LAN are a few ms. */
export function distance(ms: number | null): number {
  if (ms === null) return SILENT;
  const k = Math.min(1, Math.log1p(Math.max(0, ms)) / Math.log1p(SLOWEST));
  return NEAREST + (FARTHEST - NEAREST) * k;
}

/** Even spacing in address order, so devices keep their neighbours between scans. */
export function angles(devices: LanHost[]): Map<string, number> {
  const around = devices.filter((d) => d.kind !== "router");
  const slice = (Math.PI * 2) / Math.max(1, around.length);
  return new Map(around.map((d, i) => [d.key, -Math.PI / 2 + slice * (i + 0.5)]));
}

export const radiusOf = (d: LanHost): number =>
  d.kind === "router" ? 0 : d.kind === "self" ? NEAREST : distance(d.online ? d.latency_ms : null);

const KINDS: Record<LanHost["kind"], string> = {
  router: "Router", self: "This PC", tv: "TV", phone: "Phone", computer: "Computer", speaker: "Speaker",
  light: "Light", smart: "Smart device", printer: "Printer", unknown: "Device",
};
export const kindName = (d: LanHost) => KINDS[d.kind];

/** The best available name. Never a guess: an unknown device shows its address. With
 * only a maker to go on, the end of the address tells six identical cameras apart. */
export function title(d: LanHost): string {
  if (d.kind === "router") return "Router"; // Routers tend to call themselves things like "Unit".
  return d.name ?? (d.vendor ? `${d.vendor} ${d.ip.slice(d.ip.lastIndexOf("."))}` : d.ip);
}

export const ping = (d: LanHost): string =>
  d.kind === "self" ? "this PC" : !d.online ? "offline" : d.latency_ms === null ? "no ping" : `${d.latency_ms < 10 ? d.latency_ms.toFixed(1) : Math.round(d.latency_ms)} ms`;
