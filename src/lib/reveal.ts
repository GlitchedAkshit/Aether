import { useLayoutEffect, useRef, useState } from "react";
import { critical, settle, spring, step } from "./spring";
import { stage } from "./stage";

/**
 * Springs a value between 0 and 1 and hands it to `paint` each frame, outside React.
 * Returns whether to render: true from the first frame in to the last frame out.
 */
export function useReveal(on: boolean, omega: number, paint: (k: number) => void): boolean {
  const [mounted, setMounted] = useState(on);
  const value = useRef(spring(0));
  const latest = useRef(paint);
  latest.current = paint;
  if (on && !mounted) setMounted(true);

  useLayoutEffect(() => {
    if (!mounted) return;
    const target = on ? 1 : 0;
    const spec = critical(omega);
    let last = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      step(value.current, target, spec, Math.min(0.05, Math.max(0, (now - last) / 1000)));
      last = now;
      const rest = settle(value.current, target, 0.002, 0.03);
      latest.current(value.current.x);
      if (!rest) frame = requestAnimationFrame(tick);
      else {
        stage.nudge(); // Its mouse region is now where it will stay.
        if (!on) setMounted(false);
      }
    };
    latest.current(value.current.x);
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [on, mounted, omega]);

  return mounted;
}
