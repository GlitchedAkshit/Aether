import { describe, expect, it } from "vitest";
import { coast, critical, settle, snap, spring, step } from "./spring";

const PANEL = { stiffness: 420, damping: 34 };

function run(fps: number, seconds: number, spec = PANEL) {
  const s = spring(0);
  let peak = 0;
  for (let i = 0; i < fps * seconds; i++) {
    step(s, 100, spec, 1 / fps);
    peak = Math.max(peak, s.x);
  }
  return { x: s.x, peak, s };
}

describe("spring", () => {
  it("moves the same at 60 and 144 Hz", () => {
    // 1/12 s is a whole number of frames at both rates (5 and 12).
    expect(Math.abs(run(60, 1 / 12).x - run(144, 1 / 12).x)).toBeLessThan(1);
  });

  it("stays stable through a long frame hitch", () => {
    const s = spring(0);
    step(s, 100, critical(80), 0.25);
    expect(s.x).toBeGreaterThan(99);
    expect(s.x).toBeLessThan(101);
  });

  it("does not overshoot when critically damped", () => {
    expect(run(60, 1, critical(60)).peak).toBeLessThanOrEqual(100.01);
  });

  it("settles exactly on target", () => {
    const { s } = run(60, 2);
    expect(settle(s, 100)).toBe(true);
    expect(s).toEqual({ x: 100, v: 0 });
  });
});

describe("snap", () => {
  const axis = { size: 260, extent: 1536, margin: 24, magnet: 72, grid: 8 };

  it("pulls to a nearby edge", () => {
    expect(snap(60, axis)).toBe(24);
    expect(snap(1200, axis)).toBe(1536 - 260 - 24);
  });

  it("keeps a hard throw on screen", () => {
    expect(snap(coast(700, 9000, 5), axis)).toBe(1252);
    expect(snap(coast(700, -9000, 5), axis)).toBe(24);
  });

  it("rests on the grid elsewhere", () => {
    expect(snap(603, axis)).toBe(600);
  });

  it("handles a panel larger than the screen", () => {
    expect(snap(10, { ...axis, extent: 200 })).toBe(24);
  });
});
