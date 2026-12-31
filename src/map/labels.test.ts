import { describe, expect, it } from "vitest";
import { angles, distance } from "./layout";
import { nameBox, overlap, placeNames, around, type Named } from "./labels";

/** Repeatable random numbers. */
function dice(seed: number): () => number {
  return () => {
    seed = (seed * 1664525 + 1013904223) % 4294967296;
    return seed / 4294967296;
  };
}

/** A router, this PC close to it, and other devices at random ping times. */
function network(count: number, roll: () => number, open: number): Named[] {
  const [rx, ry] = [330 * (0.82 + 0.18 * open), 270 * (0.82 + 0.18 * open)];
  const turn = roll() * 6.28;
  const places = [...angles(Array.from({ length: count }, (_, i) => ({ key: String(i), kind: "smart" }) as never)).values()];
  const size = () => ({ w: 60 + roll() * 80, h: 21 + 30 * open, side: "right" as const });
  return [
    { x: 0, y: 0, ...size() },
    ...places.map((a, i) => {
      const r = i === 0 ? 0.26 : distance(roll() < 0.8 ? 2 + roll() * 12 : 30 + roll() * 100);
      return { x: Math.cos(a + turn) * rx * r, y: Math.sin(a + turn) * ry * r, ...size() };
    }),
  ];
}

const clashes = (nodes: Named[]) => {
  const names = nodes.map((n) => nameBox(n, n.side));
  let count = 0;
  names.forEach((a, i) => {
    nodes.forEach((n, j) => {
      if (j > i && overlap(a, names[j]!) > 12) count++;
      if (j !== i && overlap(a, around(n.x, n.y, 26, 26)) > 12) count++;
    });
  });
  return count;
};

describe("names on the map", () => {
  // Eleven names do not always fit, least of all opened, when each is three lines
  // tall. The limits are what the placer manages on random layouts, plus a little.
  it.each([[8, 0, 0.05], [8, 1, 0.05], [11, 0, 0.1], [11, 1, 0.3]])("%i devices, opened %i: names rarely touch", (count, open, limit) => {
    const roll = dice(count * 7 + open);
    let bad = 0;
    for (let i = 0; i < 300; i++) {
      const nodes = network(count, roll, open);
      placeNames(nodes);
      if (clashes(nodes) > 0) bad++;
    }
    expect(bad / 300).toBeLessThan(limit);
  });

  it("points a lone name away from the middle, and leaves a settled layout alone", () => {
    const nodes: Named[] = [
      { x: 0, y: 0, w: 60, h: 21, side: "right" },
      { x: -200, y: 10, w: 100, h: 21, side: "right" },
      { x: 5, y: -180, w: 100, h: 21, side: "right" },
    ];
    placeNames(nodes);
    expect(nodes.map((n) => n.side)).toEqual(["below", "left", "above"]);
    placeNames(nodes);
    expect(nodes.map((n) => n.side)).toEqual(["below", "left", "above"]);
  });
});
