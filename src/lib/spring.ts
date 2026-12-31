/** Spring-damper kinematics. Everything that moves in the HUD goes through here. */

export interface Spring {
  x: number;
  v: number;
}

export interface SpringSpec {
  stiffness: number;
  damping: number;
}

const SUBSTEP = 1 / 240;

export const spring = (x: number): Spring => ({ x, v: 0 });

/**
 * Advance a spring toward `target`. Fixed substeps keep the motion identical at
 * 60, 144 or an uneven frame rate, and stable for the stiffest spec used here.
 */
export function step(s: Spring, target: number, spec: SpringSpec, dt: number): void {
  const n = Math.max(1, Math.ceil(dt / SUBSTEP));
  const h = dt / n;
  for (let i = 0; i < n; i++) {
    s.v += (spec.stiffness * (target - s.x) - spec.damping * s.v) * h;
    s.x += s.v * h;
  }
}

/** Snap to rest once movement is invisible. Returns true when settled. */
export function settle(s: Spring, target: number, epsX = 0.05, epsV = 1): boolean {
  if (Math.abs(target - s.x) > epsX || Math.abs(s.v) > epsV) return false;
  s.x = target;
  s.v = 0;
  return true;
}

/** Critically damped spec with natural frequency `omega` (rad/s): no overshoot. */
export const critical = (omega: number): SpringSpec => ({ stiffness: omega * omega, damping: 2 * omega });

/** Where a thrown body would coast to under exponential friction. */
export const coast = (x: number, v: number, friction: number): number => x + v / friction;

export interface SnapAxis {
  size: number;
  extent: number;
  margin: number;
  magnet: number;
  grid: number;
}

/** Resting place for one axis: edges pull within `magnet` px, else the grid. */
export function snap(landing: number, a: SnapAxis): number {
  const near = a.margin;
  const far = Math.max(near, a.extent - a.size - a.margin);
  if (landing - near < a.magnet) return near;
  if (far - landing < a.magnet) return far;
  return Math.min(far, Math.max(near, Math.round(landing / a.grid) * a.grid));
}
