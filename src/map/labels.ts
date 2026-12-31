/** Places device names around their nodes so they stay readable: each name takes the
 * side that covers the least of anything else, with a lean towards pointing outward. */

export type Side = "left" | "right" | "above" | "below";
export const SIDES: readonly Side[] = ["left", "right", "above", "below"];

export interface Box {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface Named {
  /** Offset from the middle of the map, in px. */
  x: number;
  y: number;
  /** Size of the name. A width of 0 means it is not shown. */
  w: number;
  h: number;
  side: Side;
}

const REACH = 17; // Node radius, plus a little air.
/** Costs in square px of overlap that a tidier side is worth. */
const TILT = 70;
const STAY = 25; // Stops a name flipping back and forth between equal sides.

export const around = (x: number, y: number, w: number, h: number): Box => ({
  x0: x - w / 2, y0: y - h / 2, x1: x + w / 2, y1: y + h / 2,
});

/** Where a name lies on each side. Matches .tag in styles.css. */
export function nameBox({ x, y, w, h }: Named, side: Side): Box {
  if (side === "left") return { x0: x - 21 - w, y0: y - h / 2, x1: x - 21, y1: y + h / 2 };
  if (side === "right") return { x0: x + 21, y0: y - h / 2, x1: x + 21 + w, y1: y + h / 2 };
  if (side === "above") return { x0: x - w / 2, y0: y - 19 - h, x1: x + w / 2, y1: y - 19 };
  return { x0: x - w / 2, y0: y + 19, x1: x + w / 2, y1: y + 19 + h };
}

export const overlap = (a: Box, b: Box): number =>
  Math.max(0, Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0)) * Math.max(0, Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0));

const nodeBox = (n: Named) => around(n.x, n.y, REACH * 2, REACH * 2);

/** 0 when the side points straight away from the middle, 1 when straight at it. */
function inward(n: Named, side: Side): number {
  const far = Math.hypot(n.x, n.y);
  if (far < 1) return side === "below" ? 0 : 0.5;
  const along = side === "left" ? -n.x : side === "right" ? n.x : side === "above" ? -n.y : n.y;
  return (1 - along / far) / 2;
}

/** Sets `side` on every node. A few rounds let names make room for each other. */
export function placeNames(nodes: Named[]): void {
  const circles = nodes.map(nodeBox);
  const names = nodes.map((n) => nameBox(n, n.side));
  for (let round = 0; round < 4; round++) {
    let moved = false;
    nodes.forEach((n, i) => {
      let best = n.side;
      let least = Infinity;
      for (const side of SIDES) {
        const box = nameBox(n, side);
        let cost = inward(n, side) * TILT + (side === n.side ? 0 : STAY);
        for (let j = 0; j < nodes.length; j++) if (j !== i) cost += overlap(box, circles[j]!) + overlap(box, names[j]!);
        if (cost < least) [best, least] = [side, cost];
      }
      if (best === n.side) return;
      n.side = best;
      names[i] = nameBox(n, best);
      moved = true;
    });
    if (!moved) return;
  }
}

/** The candidate whose boxes cover the least, preferring the current one. */
export function clearest(candidates: Box[][], nodes: Named[], current: number): number {
  const taken = nodes.flatMap((n) => [nodeBox(n), nameBox(n, n.side)]);
  let best = 0;
  let least = Infinity;
  candidates.forEach((boxes, i) => {
    let cost = i === current ? 0 : STAY;
    for (const box of boxes) for (const other of taken) cost += overlap(box, other);
    if (cost < least) [best, least] = [i, cost];
  });
  return best;
}
