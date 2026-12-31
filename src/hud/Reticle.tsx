import { useEffect, useRef } from "react";
import type { HandId } from "../lib/protocol";
import { stage } from "../lib/stage";

const SIZE = 96;
const C = SIZE / 2;
const SWEEP = 2 * Math.PI;
const DWELL_R = 32;

/** Cross-hair for one hand. Drawn imperatively at the display's refresh rate. */
export function Reticle({ id }: { id: HandId }) {
  const root = useRef<HTMLDivElement>(null);
  const readout = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const el = root.current!;
    const all = <T extends Element>(name: string) => [...el.querySelectorAll<T>(`[data-part="${name}"]`)];
    const rings = all<SVGCircleElement>("ring");
    const closures = all<SVGCircleElement>("closure");
    const ticks = all<SVGGElement>("ticks");
    const dwells = all<SVGCircleElement>("dwell");

    return stage.addReticle(id, (f) => {
      el.style.opacity = f.presence.toFixed(3);
      if (f.presence === 0) return;
      el.style.transform = `translate3d(${(f.x - C).toFixed(2)}px, ${(f.y - C).toFixed(2)}px, 0)`;
      el.dataset.locked = String(f.locked);

      // Over a target the ring opens up; as the fingers close it tightens to a point.
      const radius = Math.max(4, 15 + 6 * f.hover - 11 * f.closure);
      for (const ring of rings) ring.setAttribute("r", radius.toFixed(2));

      const outer = radius + 6;
      const length = SWEEP * outer;
      for (const arc of closures) {
        arc.setAttribute("r", outer.toFixed(2));
        arc.setAttribute("stroke-dasharray", `${(length * f.closure).toFixed(2)} ${length.toFixed(2)}`);
      }
      // Holding a gesture fills a wider ring. When it closes, the gesture happens.
      for (const arc of dwells) arc.setAttribute("stroke-dasharray", `${(SWEEP * DWELL_R * f.dwell).toFixed(2)} 999`);
      // Aiming slowly draws the ticks in through the ring into a fine cross-hair.
      const wide = radius + 3;
      const spread = wide + (4 - wide) * f.steady * (1 - f.closure);
      for (const g of ticks) g.style.setProperty("--spread", `${spread.toFixed(2)}px`);

      readout.current!.textContent = `${id} ${pad(f.x)} ${pad(f.y)}`;
    });
  }, [id]);

  return (
    <div ref={root} className="reticle" aria-hidden="true">
      <svg width={SIZE} height={SIZE} viewBox={`${-C} ${-C} ${SIZE} ${SIZE}`}>
        {/* The dark copy underneath keeps the reticle visible over white windows. */}
        {["under", "ink"].map((layer) => (
          <g key={layer} className={layer}>
            <circle data-part="ring" r="15" />
            <circle data-part="closure" r="21" transform="rotate(-90)" className="arc" />
            <circle data-part="dwell" r={DWELL_R} transform="rotate(-90)" className="dwell" strokeDasharray="0 999" />
            <g data-part="ticks">
              {[0, 90, 180, 270].map((angle) => (
                <g key={angle} transform={`rotate(${angle})`}>
                  <line x1="0" x2="9" className="tick" />
                </g>
              ))}
            </g>
            <circle r="1.25" className="dot" />
          </g>
        ))}
      </svg>
      <span ref={readout} className="mono" />
    </div>
  );
}

const pad = (n: number) => String(Math.max(0, Math.round(n))).padStart(4, "0");
