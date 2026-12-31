/** Two-hand pull: the maths, kept apart from the rendering so it can be tested. */

/** How much further apart your hands must get to open the core fully, as a share
 * of the camera's view. */
const TRAVEL = 0.28;

/** Openness while pulling, given where the pull started. Stretches slightly past
 * the ends, so the limit feels like resistance and not a wall. */
export function pull(startOpen: number, startGap: number, gap: number): number {
  const raw = startOpen + (gap - startGap) / TRAVEL;
  if (raw > 1) return 1 + 0.12 * Math.tanh(raw - 1);
  if (raw < 0) return 0.12 * Math.tanh(raw);
  return raw;
}

/** Where the core comes to rest after you let go: open or shut, never between.
 * A quick flick counts even if it did not reach half way. */
export const detent = (open: number, velocity: number): 0 | 1 => (open + velocity * 0.12 > 0.5 ? 1 : 0);

/** Network speed on a log scale, 0..1: 1 MB/s is about half, 100 MB/s is full. */
export const netLoad = (bytesPerSecond: number): number =>
  Math.min(1, Math.log10(1 + bytesPerSecond / 1e4) / Math.log10(1 + 1e8 / 1e4));
