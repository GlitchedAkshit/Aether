import { describe, expect, it } from "vitest";
import { detent, netLoad, pull } from "./gesture";

describe("pull", () => {
  it("does nothing until the hands move", () => {
    expect(pull(0, 0.2, 0.2)).toBe(0);
    expect(pull(1, 0.6, 0.6)).toBe(1);
  });

  it("opens as the hands part and closes as they meet", () => {
    expect(pull(0, 0.2, 0.34)).toBeCloseTo(0.5);
    expect(pull(1, 0.6, 0.32)).toBeCloseTo(0);
  });

  it("resists past both ends", () => {
    expect(pull(1, 0.2, 0.9)).toBeLessThan(1.13);
    expect(pull(0, 0.9, 0)).toBeGreaterThan(-0.13);
  });
});

describe("detent", () => {
  it("rests at the nearer end", () => {
    expect(detent(0.7, 0)).toBe(1);
    expect(detent(0.3, 0)).toBe(0);
  });

  it("honours a flick", () => {
    expect(detent(0.3, 3)).toBe(1);
    expect(detent(0.7, -3)).toBe(0);
  });
});

describe("netLoad", () => {
  it("stays between 0 and 1 and grows with speed", () => {
    expect(netLoad(0)).toBe(0);
    expect(netLoad(1e6)).toBeCloseTo(0.5, 1);
    expect(netLoad(1e10)).toBe(1);
  });
});
