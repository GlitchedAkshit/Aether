import { describe, expect, it } from "vitest";
import type { LanHost } from "../lib/protocol";
import { angles, distance, ping, radiusOf, SILENT, title } from "./layout";

const host = (over: Partial<LanHost>): LanHost => ({
  key: "k", ip: "192.0.2.5", mac: null, private_mac: false, name: null, vendor: null, model: null,
  kind: "unknown", latency_ms: 4, online: true, beats: 1, ...over,
});

describe("map layout", () => {
  it("puts slower devices further out, inside the silent ring", () => {
    const steps = [0, 1, 5, 20, 80, 200, 5000].map(distance);
    expect([...steps].sort((a, b) => a - b)).toEqual(steps);
    expect(Math.max(...steps)).toBeLessThan(SILENT);
    expect(distance(null)).toBe(SILENT);
  });

  it("centres the router and moves offline devices to the edge", () => {
    expect(radiusOf(host({ kind: "router", latency_ms: 90 }))).toBe(0);
    expect(radiusOf(host({ online: false, latency_ms: 3 }))).toBe(SILENT);
  });

  it("spaces devices evenly and leaves the router out", () => {
    const list = ["a", "b", "c", "d"].map((key) => host({ key }));
    const found = angles([host({ key: "gw", kind: "router" }), ...list]);
    expect([...found.keys()]).toEqual(["a", "b", "c", "d"]);
    expect(found.get("b")! - found.get("a")!).toBeCloseTo(Math.PI / 2);
  });

  it("names devices without guessing", () => {
    expect(title(host({ name: "Kitchen", vendor: "Sony" }))).toBe("Kitchen");
    expect(title(host({ vendor: "Sony" }))).toBe("Sony .5");
    expect(title(host({ kind: "router", name: "Unit" }))).toBe("Router");
    expect(title(host({}))).toBe("192.0.2.5");
    expect(ping(host({ latency_ms: null }))).toBe("no ping");
    expect(ping(host({ online: false }))).toBe("offline");
  });
});
