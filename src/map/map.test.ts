import { beforeEach, expect, it, vi } from "vitest";
import type { LanMessage } from "../lib/protocol";
import type { HandView } from "../lib/stage";
import { NetMap } from "./map";

const AWAY: HandView[] = (["L", "R"] as const).map((id) => ({ id, x: 0, y: 0, palmX: 0, palmY: 0, present: false }));
const network = (beats: number, ms: number): LanMessage => ({
  t: "lan", state: "idle", demo: false, subnet: "192.0.2.0/24",
  devices: Array.from({ length: 10 }, (_, i) => ({
    key: String(i), ip: `192.0.2.${i + 1}`, mac: null, private_mac: false, name: null, vendor: null, model: null,
    kind: i ? "smart" : "router", latency_ms: ms + i, online: true, beats,
  })),
});

let draws = 0;
let root: { hidden: boolean; inert: boolean; style: { setProperty: () => void } };
let map: NetMap;

/** Tick until the map rests. Returns how many frames that took. */
function settle(hz: number, hands = AWAY): number {
  draws = 0;
  for (let frames = 1; frames < hz * 10; frames++) if (map.tick(1 / hz, hands)) return frames;
  throw new Error("the map never came to rest");
}

beforeEach(() => {
  vi.stubGlobal("devicePixelRatio", 1.25);
  const ctx = new Proxy({}, {
    get: (_, name) => () => {
      if (name === "clearRect") draws++;
      return { addColorStop() {} };
    },
    set: () => true,
  });
  root = { hidden: true, inert: false, style: { setProperty() {} } };
  map = new NetMap(root as unknown as HTMLElement, { getContext: () => ctx } as unknown as HTMLCanvasElement, () => {});
  map.resize(0, 0, 900, 780);
  map.show(true);
  map.setNetwork(network(1, 4));
  settle(144);
});

it("hides once it has faded out, and ignores clicks at once", () => {
  expect(root.hidden).toBe(false);
  map.show(false);
  expect(root.inert).toBe(true);
  settle(144);
  expect(root.hidden).toBe(true); // Or its invisible devices would block the mouse.
});

it("rests between replies, and redraws pulses at a reduced rate", () => {
  map.setNetwork(network(2, 7));
  const frames = settle(144);
  expect(frames / 144).toBeLessThan(5);
  expect(draws / frames).toBeLessThan(0.6);

  map.setNetwork(network(3, 4));
  const slow = settle(60);
  expect(draws).toBeGreaterThanOrEqual(slow - 1); // A 60 Hz display still gets every frame.
});

it("draws every frame while a hand is in view", () => {
  map.setNetwork(network(2, 7));
  const frames = settle(144, AWAY.map((h) => ({ ...h, present: true })));
  expect(draws).toBeGreaterThanOrEqual(frames - 1);
});
