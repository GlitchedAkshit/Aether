/** Controls that work the same with a mouse and with a pinch in the air. */

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { link } from "../lib/link";
import type { Value } from "../lib/protocol";
import { stage, type AirDrag } from "../lib/stage";

const SEND_MS = 90;
/** How long to trust your setting over the device's own report. */
const SETTLE_MS = 1500;
const FAULT_MS = 6000;

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/** Send commands to one target, and keep the latest failure on show for a moment. */
export function useCommands(): { fault: string; send: (to: string, action: string, value?: Value) => void } {
  const [fault, setFault] = useState("");
  useEffect(() => {
    if (!fault) return;
    const timer = setTimeout(() => setFault(""), FAULT_MS);
    return () => clearTimeout(timer);
  }, [fault]);
  const send = useCallback((to: string, action: string, value: Value = null) => {
    void link.send(to, action, value).then(setFault);
  }, []);
  return { fault, send };
}

interface Drag {
  /** x and y are how far you moved since the start; air is true for a pinch. */
  start: (x: number, y: number, air: boolean) => void;
  move: (dx: number, dy: number) => void;
  end: (air: boolean) => void;
}

export function useDrag(ref: RefObject<HTMLElement | null>, drag: Drag): void {
  const latest = useRef(drag);
  latest.current = drag;
  useEffect(() => {
    const el = ref.current!;
    let from: { x: number; y: number; air: boolean } | null = null;
    const start = (x: number, y: number, air: boolean) => {
      from = { x, y, air };
      latest.current.start(x, y, air);
    };
    const move = (x: number, y: number) => from && latest.current.move(x - from.x, y - from.y);
    const end = () => {
      if (from) latest.current.end(from.air);
      from = null;
    };
    const events: Record<string, (e: Event) => void> = {
      pointerdown: (e) => {
        const p = e as PointerEvent;
        if (p.button !== 0) return;
        el.setPointerCapture(p.pointerId);
        start(p.clientX, p.clientY, false);
      },
      pointermove: (e) => move((e as PointerEvent).clientX, (e as PointerEvent).clientY),
      pointerup: end,
      pointercancel: end,
      airdrag: (e) => {
        const { phase, x, y } = (e as CustomEvent<AirDrag>).detail;
        if (phase === "start") start(x, y, true);
        else if (phase === "move") move(x, y);
        else end();
      },
    };
    Object.entries(events).forEach(([name, handler]) => el.addEventListener(name, handler));
    return () => Object.entries(events).forEach(([name, handler]) => el.removeEventListener(name, handler));
  }, [ref]);
}

/** A 0..100 value that follows your hand at once, and the device a moment later. */
function useLevel(value: number, onChange: (value: number) => void, min: number) {
  const [mine, setMine] = useState<number | null>(null);
  const state = useRef({ sentAt: 0, sent: NaN, timer: 0, base: 0, dragging: false });
  const shown = mine ?? value;

  const push = (next: number) => {
    const s = state.current;
    clearTimeout(s.timer);
    const send = () => {
      if (next === s.sent) return;
      s.sentAt = performance.now();
      s.sent = next;
      onChange(next);
    };
    const wait = SEND_MS - (performance.now() - s.sentAt);
    if (wait <= 0) send();
    else s.timer = window.setTimeout(send, wait);
  };
  const set = (next: number) => {
    const v = Math.round(clamp(next, min, 100));
    // A soft tick every ten percent, so a drag has notches you can hear.
    if (Math.floor(v / 10) !== Math.floor(shown / 10)) stage.cue("hover", innerWidth / 2);
    setMine(v);
    push(v);
  };
  const begin = (at: number) => Object.assign(state.current, { base: at, dragging: true, sent: NaN });
  const finish = () => {
    state.current.dragging = false;
    setTimeout(() => !state.current.dragging && setMine(null), SETTLE_MS);
  };
  useEffect(() => () => clearTimeout(state.current.timer), []);
  return { shown, set, begin, finish, base: () => state.current.base };
}

interface LevelProps {
  label: string;
  value: number;
  min?: number;
  dim?: boolean;
  onChange: (value: number) => void;
}

export function Slider({ label, value, min = 0, dim = false, onChange }: LevelProps) {
  const ref = useRef<HTMLDivElement>(null);
  const level = useLevel(value, onChange, min);
  useDrag(ref, {
    start: (x, _y, air) => {
      const box = ref.current!.getBoundingClientRect();
      const at = ((x - box.x) / box.width) * 100;
      // A click jumps to that point. A pinch picks up the current value instead,
      // so a slightly-off grab cannot send the volume to full.
      level.begin(air ? level.shown : clamp(at, min, 100));
      if (!air) level.set(at);
    },
    move: (dx) => level.set(level.base() + (dx / ref.current!.offsetWidth) * 100),
    end: level.finish,
  });
  return (
    <div
      ref={ref} className="slider" data-air="drag" data-dim={dim} role="slider"
      aria-label={label} aria-valuemin={min} aria-valuemax={100} aria-valuenow={level.shown}
    >
      <i style={{ width: `${level.shown}%` }} />
      <span className="mono">{level.shown}</span>
    </div>
  );
}

const SIZE = 104;
const R = 44;
const SWEEP = 270;
const point = (percent: number, r: number) => {
  const a = ((percent / 100) * SWEEP + 135) * (Math.PI / 180);
  return [SIZE / 2 + Math.cos(a) * r, SIZE / 2 + Math.sin(a) * r] as const;
};
const arc = (percent: number) => {
  const [x0, y0] = point(0, R);
  const [x1, y1] = point(percent, R);
  return `M${x0} ${y0}A${R} ${R} 0 ${(percent / 100) * SWEEP > 180 ? 1 : 0} 1 ${x1} ${y1}`;
};
const TICKS = Array.from({ length: 41 }, (_, i) => {
  const [x0, y0] = point(i * 2.5, 48);
  const [x1, y1] = point(i * 2.5, i % 4 === 0 ? 52 : 50);
  return `M${x0.toFixed(2)} ${y0.toFixed(2)}L${x1.toFixed(2)} ${y1.toFixed(2)}`;
}).join("");

/** Drag up or right to raise, down or left to lower. */
export function Dial({ label, value, dim = false, onChange }: LevelProps) {
  const ref = useRef<HTMLDivElement>(null);
  const level = useLevel(value, onChange, 0);
  useDrag(ref, {
    start: () => level.begin(level.shown),
    move: (dx, dy) => level.set(level.base() + (dx - dy) * 0.4),
    end: level.finish,
  });
  const [hx0, hy0] = point(level.shown, R - 5);
  const [hx1, hy1] = point(level.shown, R + 5);
  return (
    <div
      ref={ref} className="dial" data-air="drag" data-dim={dim} role="slider"
      aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={level.shown}
    >
      <svg width={SIZE} height={SIZE} viewBox={`0 0 ${SIZE} ${SIZE}`} aria-hidden="true">
        <path className="ticks" d={TICKS} />
        <path className="track" d={arc(100)} />
        {level.shown > 0 && <path className="fill" d={arc(level.shown)} />}
        <path className="head" d={`M${hx0} ${hy0}L${hx1} ${hy1}`} />
      </svg>
      <strong className="mono">{level.shown}</strong>
      <span className="dim">{label}</span>
    </div>
  );
}

interface ToggleProps {
  label: string;
  on: boolean;
  disabled?: boolean;
  onToggle: () => void;
}

/** A named on/off switch. The whole row is the target, so it is easy to pinch. */
export const Toggle = ({ label, on, disabled, onToggle }: ToggleProps) => (
  <button type="button" data-air className="toggle" role="switch" aria-checked={on} disabled={disabled} onClick={onToggle}>
    <i />
    <b>{label}</b>
  </button>
);

export const Chip = ({ label, active, disabled, onClick }: { label: string; active?: boolean; disabled?: boolean; onClick: () => void }) => (
  <button type="button" data-air className="chip" aria-pressed={active} disabled={disabled} onClick={onClick}>
    {label}
  </button>
);
