import { useState } from "react";
import { HISTORY } from "../lib/link";

const W = 232;
const H = 26;
const STEP = W / (HISTORY - 1);
const SAMPLE_S = 0.5;

interface TraceProps {
  label: string;
  values: number[];
  /** Fixed top of the scale. Leave out to scale to the visible peak. */
  max?: number;
  format: (value: number) => string;
  detail?: string;
}

/** One measure: label, live value and the last 30 seconds. Hover to read the past. */
export function Trace({ label, values, max, format, detail }: TraceProps) {
  const [hover, setHover] = useState<number | null>(null);
  const top = max ?? Math.max(1, ...values) * 1.1;
  const first = HISTORY - values.length;
  const x = (i: number) => (first + i) * STEP;
  const y = (v: number) => H - 1.5 - (Math.min(v, top) / top) * (H - 4);

  const latest = values.length - 1;
  const index = hover === null ? latest : Math.min(latest, Math.max(0, hover - first));
  const value = values[index];
  const past = hover !== null && index < latest;

  return (
    <div className="trace">
      <div className="reading">
        <span className="label">{label}</span>
        <span className="mono dim">{past ? `${((latest - index) * SAMPLE_S).toFixed(1)}s ago` : detail}</span>
        <span className="mono value">{value === undefined ? "--" : format(value)}</span>
      </div>
      <svg
        width={W}
        height={H}
        role="img"
        aria-label={`${label}, last ${HISTORY * SAMPLE_S} seconds`}
        onPointerMove={(e) => setHover(Math.round((e.clientX - e.currentTarget.getBoundingClientRect().x) / STEP))}
        onPointerLeave={() => setHover(null)}
      >
        <line x1="0" x2={W} y1={H - 0.5} y2={H - 0.5} className="axis" />
        {values.length > 1 && (
          <polyline points={values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ")} className="line" />
        )}
        {past && <line x1={x(index)} x2={x(index)} y1="0" y2={H} className="cursor" />}
        {value !== undefined && <circle cx={x(index)} cy={y(value)} r="2" className="head" />}
      </svg>
    </div>
  );
}
