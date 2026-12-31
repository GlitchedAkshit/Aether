import { useLayoutEffect, useRef } from "react";
import type { HudState } from "../lib/hud";
import { critical, spring, step } from "../lib/spring";

const SPEC = critical(17);
const STAGGER_S = 0.014;
const HOLD_S = 1.05;

/** Names the workspace as it slides in, then gets out of the way. */
export function WorkspaceTitle({ view }: { view: HudState }) {
  // A new key restarts the animation even if the last one is still leaving.
  return view.changes ? <Title key={view.changes} name={view.workspace.name} from={view.from} /> : null;
}

function Title({ name, from }: { name: string; from: 1 | -1 }) {
  const root = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = root.current!;
    const letters = [...el.querySelectorAll<HTMLElement>("b")].map((node, i, all) => ({
      node,
      // The leading edge goes first, whichever way it is travelling.
      delay: (from > 0 ? i : all.length - 1 - i) * STAGGER_S,
      k: spring(0),
    }));
    const start = performance.now();
    let last = start;
    let frame = 0;
    const tick = (now: number) => {
      const t = (now - start) / 1000;
      const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
      last = now;
      let sum = 0;
      for (const { node, delay, k } of letters) {
        const leaving = t > HOLD_S + delay;
        step(k, t > delay && !leaving ? 1 : 0, SPEC, dt);
        const away = (leaving ? -1 : 1) * from * (1 - k.x) * 54;
        node.style.transform = `translate3d(${away.toFixed(2)}px, 0, 0)`;
        node.style.opacity = k.x.toFixed(3);
        node.style.setProperty("--pulse", Math.min(1, Math.abs(k.v) / 7).toFixed(3));
        sum += k.x;
      }
      el.style.setProperty("--plate", (sum / letters.length).toFixed(3));
      if (t < HOLD_S + 1.2) frame = requestAnimationFrame(tick);
      else el.hidden = true;
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [from]);
  return (
    <div ref={root} className="title" role="status" aria-label={name}>
      {[...name].map((letter, i) => <b key={i} aria-hidden="true">{letter === " " ? "\u00a0" : letter}</b>)}
    </div>
  );
}
