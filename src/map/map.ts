/** Behaviour and drawing of the network map. Labels are HTML; lines are canvas. */

import { detent, pull } from "../core/gesture";
import type { HandId, LanMessage } from "../lib/protocol";
import { critical, settle, spring, step, type Spring, type SpringSpec } from "../lib/spring";
import type { Actor, Cue, HandView } from "../lib/stage";
import { around, clearest, placeNames, type Named } from "./labels";
import { angles, distance, radiusOf, RINGS, SILENT } from "./layout";

const INK = "232, 236, 239";
const VOID = "6, 8, 10";
const ACCENT = "255, 159, 28";
const OPEN = { stiffness: 130, damping: 17 };
const FOLLOW = { stiffness: 420, damping: 38 };
const DRIFT = critical(3.2); // Ping times jump about; nodes glide.
const REVEAL = critical(5);
const TRAVEL_S = 0.5; // A reply's trip along its link.
const PULSE_S = 1.1;
const SWEEP_S = 2.4;
/** Pulses and drift run by themselves all day, so on fast displays they redraw at
 * about 72 Hz. Anything you are moving still gets every frame. */
const AMBIENT_S = 1 / 75;
/** Past this many devices, names only show on hover. Matches .map[data-crowded]. */
export const CROWDED = 18;
/** Size while closed, as a share of the open size. */
const CLOSED = 0.82;

interface Node extends Named {
  key: string;
  centre: boolean;
  online: boolean;
  angle: Spring;
  angleTo: number;
  radius: Spring;
  radiusTo: number;
  shown: Spring;
  order: number;
  beats: number;
  /** Seconds since the last reply set off, or null when nothing is travelling. */
  pulse: number | null;
  /** 1 when just discovered, fading to 0. */
  fresh: number;
}

export class NetMap implements Actor {
  private readonly nodes = new Map<string, Node>();
  private readonly elements = new Map<string, HTMLElement>();
  private readonly ctx: CanvasRenderingContext2D;
  private readonly open = spring(0);
  private openTo = 0;
  private readonly reveal = spring(0);
  private readonly sweep = spring(0);
  private sweepAngle = 0;
  private yaw = 0;
  /** The gap between devices that holds the ring labels. */
  private gap = 0;
  private unmeasured = true;
  private yawRate = 0;
  private scanning = false;
  private shown = false;
  private painted = false;
  private sinceDraw = 0;
  private known = false;
  private selected: string | null = null;
  private box = { x: 0, y: 0, w: 1, h: 1, cx: 0, cy: 0, rx: 1, ry: 1 };
  private readonly grips = new Map<HandId, { x: number; y: number }>();
  private start: { open: number; gap: number } | null = null;

  constructor(
    private readonly root: HTMLElement,
    private readonly canvas: HTMLCanvasElement,
    private readonly cue: (cue: Cue, x: number) => void,
  ) {
    this.ctx = canvas.getContext("2d")!;
  }

  // --- Inputs from React ---------------------------------------------------

  resize(x: number, y: number, w: number, h: number): void {
    // Room is left at the sides for labels, and below for the detail card.
    this.box = { x, y, w, h, cx: w / 2, cy: h * 0.455, rx: Math.max(120, w / 2 - 138), ry: Math.max(100, h * 0.345) };
    this.canvas.width = Math.round(w * devicePixelRatio);
    this.canvas.height = Math.round(h * devicePixelRatio);
    this.painted = false;
  }

  show(shown: boolean): void {
    this.shown = shown;
    this.unmeasured = true; // Sizes read as 0 while it is hidden.
    this.root.inert = !shown; // While it fades out, clicks already pass through.
    if (!shown) {
      this.grips.clear();
      this.start = null;
    }
  }

  select(key: string | null): void {
    this.selected = key;
    this.painted = false;
  }

  attach(key: string, el: HTMLElement | null): void {
    if (el) this.elements.set(key, el);
    else this.elements.delete(key);
    this.painted = false;
  }

  setNetwork(lan: LanMessage | null): void {
    this.scanning = lan?.state === "scanning";
    const devices = lan?.devices ?? [];
    const places = angles(devices);
    const present = new Set(devices.map((d) => d.key));
    for (const key of this.nodes.keys()) if (!present.has(key)) this.nodes.delete(key);

    devices.forEach((d, order) => {
      const angleTo = places.get(d.key) ?? 0;
      const radiusTo = radiusOf(d);
      let node = this.nodes.get(d.key);
      if (!node) {
        // Devices already there when the HUD connects are not discoveries.
        const fresh = this.known && !lan!.demo ? 1 : 0;
        node = {
          key: d.key, centre: false, online: true, angle: spring(angleTo), angleTo, radius: spring(radiusTo), radiusTo,
          shown: spring(0), order, beats: d.beats, pulse: null, fresh,
          x: 0, y: 0, w: 0, h: 0, side: "right",
        };
        this.nodes.set(d.key, node);
        if (fresh) this.cue("discover", this.box.x + this.box.cx + Math.cos(angleTo) * this.box.rx);
      }
      if (d.beats !== node.beats && d.online) {
        node.beats = d.beats;
        // Spread out, so replies that arrive together do not blink in unison.
        node.pulse ??= -(order % 8) * 0.09;
      }
      Object.assign(node, { angleTo, radiusTo, order, centre: d.kind === "router", online: d.online });
    });
    if (lan) this.known = true;
    this.unmeasured = true;
    this.painted = false;
  }

  // --- Actor ------------------------------------------------------------------

  covers(x: number, y: number): boolean {
    const { box } = this;
    const scale = this.scale;
    return this.shown && Math.hypot((x - box.x - box.cx) / (box.rx * scale), (y - box.y - box.cy) / (box.ry * scale)) < 1.08;
  }

  press(id: HandId, x: number, y: number): boolean {
    if (!this.covers(x, y) && !(this.shown && this.grips.size === 1)) return false;
    this.grips.set(id, { x, y });
    this.start = null;
    return true;
  }

  release(id: HandId): void {
    const pulling = this.grips.size === 2;
    if (!this.grips.delete(id)) return;
    this.start = null;
    if (pulling) {
      this.openTo = detent(this.open.x, this.open.v);
      this.cue("lock", this.box.x + this.box.cx);
    }
  }

  tick(dt: number, hands: HandView[]): boolean {
    if (!this.shown && this.reveal.x === 0) return true;
    this.root.hidden = false;
    this.applyGrips(hands, dt);

    let resting = true;
    const move = (s: Spring, to: number, spec: SpringSpec, eps: number) => {
      step(s, to, spec, dt);
      if (!settle(s, to, eps, eps * 8)) resting = false;
    };
    move(this.open, this.openTo, this.grips.size === 2 ? FOLLOW : OPEN, 0.001);
    move(this.reveal, this.shown ? 1 : 0, REVEAL, 0.002);
    move(this.sweep, this.scanning ? 1 : 0, critical(8), 0.004);
    if (this.grips.size === 0) {
      this.yaw += this.yawRate * dt;
      this.yawRate *= Math.exp(-dt * 2.4);
      if (Math.abs(this.yawRate) < 0.004) this.yawRate = 0;
      else resting = false;
    }
    const ambient = resting && !hands.some((h) => h.present); // So far, nothing but the devices themselves.
    if (this.sweep.x > 0) this.sweepAngle = (this.sweepAngle + (dt / SWEEP_S) * Math.PI * 2) % (Math.PI * 2);

    for (const n of this.nodes.values()) {
      move(n.angle, n.angleTo, DRIFT, 0.001);
      move(n.radius, n.radiusTo, DRIFT, 0.0015);
      const due = this.shown && this.reveal.x > Math.min(0.8, n.order * 0.05);
      move(n.shown, due ? 1 : 0, critical(11), 0.004);
      if (n.pulse !== null) {
        n.pulse += dt;
        if (n.pulse > TRAVEL_S + PULSE_S) n.pulse = null;
        else resting = false;
      }
      if (n.fresh > 0) {
        n.fresh = n.fresh > 0.01 ? n.fresh * Math.exp(-dt / 0.9) : 0;
        resting = false;
      }
    }
    if (this.grips.size > 0) resting = false;
    this.sinceDraw += dt;
    if (resting ? !this.painted : !ambient || this.sinceDraw >= AMBIENT_S) {
      this.draw();
      this.sinceDraw = 0;
    }
    this.painted = resting;
    // Hide in the same tick the fade ends: the loop may not run again after it.
    if (!this.shown && this.reveal.x === 0) this.root.hidden = true;
    return resting;
  }

  private applyGrips(hands: HandView[], dt: number): void {
    const held = hands.filter((h) => this.grips.has(h.id));
    if (held.length === 2) {
      const gap = Math.hypot(held[0]!.palmX - held[1]!.palmX, held[0]!.palmY - held[1]!.palmY);
      this.start ??= { open: this.open.x, gap };
      this.openTo = pull(this.start.open, this.start.gap, gap);
    } else if (held.length === 1) {
      const hand = held[0]!;
      const grip = this.grips.get(hand.id)!;
      const { box } = this;
      const at = (x: number, y: number) => Math.atan2((y - box.y - box.cy) / box.ry, (x - box.x - box.cx) / box.rx);
      let turn = at(hand.x, hand.y) - at(grip.x, grip.y);
      if (turn > Math.PI) turn -= Math.PI * 2;
      if (turn < -Math.PI) turn += Math.PI * 2;
      this.yaw += turn;
      this.yawRate += (turn / dt - this.yawRate) * Math.min(1, dt * 14);
      this.grips.set(hand.id, { x: hand.x, y: hand.y });
    }
  }

  // --- Drawing ------------------------------------------------------------------

  private get scale(): number {
    return CLOSED + (1 - CLOSED) * this.open.x;
  }

  /** Every line gets a dark edge, so it stays visible over a white window. */
  private stroke(alpha: number, colour = INK, width = 1): void {
    const { ctx } = this;
    ctx.lineWidth = width + 2;
    ctx.strokeStyle = `rgba(${VOID}, ${0.4 * alpha})`;
    ctx.stroke();
    ctx.lineWidth = width;
    ctx.strokeStyle = `rgba(${colour}, ${alpha})`;
    ctx.stroke();
  }

  private draw(): void {
    const { ctx, box } = this;
    const reveal = Math.min(1, Math.max(0, this.reveal.x));
    const open = Math.min(1, Math.max(0, this.open.x));
    const rx = box.rx * this.scale;
    const ry = box.ry * this.scale;
    this.arrange(rx, ry, open);
    ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
    ctx.clearRect(0, 0, box.w, box.h);
    ctx.save();
    ctx.translate(box.cx, box.cy);

    const ring = (r: number, end = reveal) => {
      ctx.beginPath();
      ctx.ellipse(0, 0, rx * r, ry * r, 0, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * end);
    };
    ring(1.06, 1);
    ctx.fillStyle = `rgba(${VOID}, ${0.7 * reveal})`;
    ctx.fill();
    ring(1.06);
    this.stroke(0.3 * reveal);

    ctx.font = '10px "JetBrains Mono Variable", monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const ms of RINGS) {
      const r = distance(ms);
      ring(r);
      this.stroke(0.26 * reveal);
      const [x, y] = this.onRing(this.gap, r, rx, ry);
      ctx.fillStyle = `rgba(${VOID}, ${0.85 * reveal})`;
      ctx.fillRect(x - 20, y - 7, 40, 14);
      ctx.fillStyle = `rgba(${INK}, ${0.7 * reveal})`;
      ctx.fillText(`${ms} ms`, x, y);
    }
    ctx.setLineDash([2, 6]);
    ring(SILENT);
    this.stroke(0.24 * reveal);
    ctx.setLineDash([]);

    if (this.sweep.x > 0) this.drawSweep(rx, ry);
    for (const n of this.nodes.values()) this.drawNode(n);
    ctx.restore();

    for (const n of this.nodes.values()) {
      const el = this.elements.get(n.key);
      if (!el) continue;
      const k = Math.min(1, Math.max(0, n.shown.x));
      el.style.transform = `translate3d(${(box.cx + n.x).toFixed(1)}px, ${(box.cy + n.y).toFixed(1)}px, 0)`;
      el.style.opacity = (k * (n.online ? 1 : 0.55)).toFixed(3);
      if (el.dataset.side !== n.side) el.dataset.side = n.side;
    }
    this.root.style.setProperty("--open", open.toFixed(3));
    this.root.style.setProperty("--shown", reveal.toFixed(3));
  }

  /** Put every node in its place, then find room for the names and ring labels. */
  private arrange(rx: number, ry: number, open: number): void {
    const nodes = [...this.nodes.values()];
    const crowded = nodes.length > CROWDED;
    for (const n of nodes) {
      const r = n.centre ? 0 : n.radius.x;
      n.x = Math.cos(n.angle.x + this.yaw) * rx * r;
      n.y = Math.sin(n.angle.x + this.yaw) * ry * r;
      if (this.unmeasured) n.w = crowded ? 0 : (this.elements.get(n.key)?.querySelector<HTMLElement>(".tag")?.offsetWidth ?? 0);
      n.h = 21 + 30 * open;
    }
    this.unmeasured = false;
    placeNames(nodes);
    const gaps = Math.max(1, nodes.filter((n) => !n.centre).length);
    this.gap = clearest(
      Array.from({ length: gaps }, (_, i) => RINGS.map((ms) => {
        const [x, y] = this.onRing(i, distance(ms), rx, ry);
        return around(x, y, 40, 14);
      })),
      nodes,
      this.gap,
    );
  }

  /** A point on a ring, in the middle of the given gap between two devices. */
  private onRing(gap: number, r: number, rx: number, ry: number): [number, number] {
    const devices = Math.max(1, [...this.nodes.values()].filter((n) => !n.centre).length);
    const a = this.yaw - Math.PI / 2 + ((Math.PI * 2) / devices) * gap;
    return [Math.cos(a) * rx * r, Math.sin(a) * ry * r];
  }

  private drawSweep(rx: number, ry: number): void {
    const { ctx } = this;
    ctx.save();
    ctx.scale(rx, ry);
    const beam = ctx.createConicGradient(this.sweepAngle, 0, 0);
    beam.addColorStop(0, `rgba(${ACCENT}, 0)`);
    beam.addColorStop(0.8, `rgba(${ACCENT}, 0)`);
    beam.addColorStop(1, `rgba(${ACCENT}, ${0.2 * this.sweep.x})`);
    ctx.fillStyle = beam;
    ctx.beginPath();
    ctx.arc(0, 0, 1.06, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(Math.cos(this.sweepAngle) * rx * 1.06, Math.sin(this.sweepAngle) * ry * 1.06);
    this.stroke(0.8 * this.sweep.x, ACCENT);
  }

  private drawNode(n: Node): void {
    const { ctx } = this;
    const k = Math.min(1, Math.max(0, n.shown.x));
    if (!n.centre) {
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(n.x * k, n.y * k);
      if (!n.online) ctx.setLineDash([3, 5]);
      this.stroke((n.key === this.selected ? 0.75 : n.online ? 0.26 : 0.14) * k);
      ctx.setLineDash([]);
    }
    if (n.pulse !== null && n.pulse > 0) {
      const trip = Math.min(1, n.pulse / TRAVEL_S);
      if (trip < 1 && !n.centre) {
        // The reply on its way back from the device.
        ctx.fillStyle = `rgba(${ACCENT}, ${k})`;
        ctx.beginPath();
        ctx.arc(n.x * (1 - trip), n.y * (1 - trip), 1.8, 0, Math.PI * 2);
        ctx.fill();
      }
      const age = n.pulse / PULSE_S;
      if (age < 1) {
        ctx.beginPath();
        ctx.arc(n.x, n.y, 13 + 14 * (1 - (1 - age) ** 3), 0, Math.PI * 2);
        this.stroke(0.5 * (1 - age) ** 2 * k);
      }
    }
    if (n.fresh > 0) {
      ctx.beginPath();
      ctx.arc(n.x, n.y, 15 + 46 * (1 - n.fresh), 0, Math.PI * 2);
      this.stroke(n.fresh * k, ACCENT, 1.5);
    }
  }
}
