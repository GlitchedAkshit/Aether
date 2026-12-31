/** Behaviour of the system core: what hands, telemetry and time do to it. */

import type { HandId, TelemetryMessage } from "../lib/protocol";
import { critical, settle, spring, step, type Spring, type SpringSpec } from "../lib/spring";
import type { Actor, Cue, HandView } from "../lib/stage";
import { detent, netLoad, pull } from "./gesture";
import { CoreScene, LAYERS } from "./scene";

const OPEN = { stiffness: 130, damping: 17 };
const FOLLOW = { stiffness: 420, damping: 38 };
const WAKE = critical(5);
const LOAD = critical(7);
const REVEAL = critical(4.2);
const LEAVE = critical(15); // Quicker, so it is gone before the map arrives.
const PITCH = 0.5;
const DETENTS = 4;

export interface Label {
  /** Leader start and row height, in canvas pixels. */
  x: number;
  y: number;
}

export class Core implements Actor {
  private readonly open = spring(0);
  private openTarget = 0;
  private readonly energy = spring(0);
  private readonly reveal = spring(0);
  private readonly hot = spring(0);
  private readonly lock = spring(0);
  private readonly pull = spring(0);
  private readonly spinRate = spring(0);
  private readonly loads: Spring[] = LAYERS.map(() => spring(0));
  private readonly loadTargets = LAYERS.map(() => 0);
  private readonly pitch = spring(PITCH);
  private yaw = 0.4;
  private yawRate = 0;
  private spin = 0;
  private time = 0;
  private glitch = 0;
  private shown = true;
  private visible = false;
  private notch = 0;
  private readonly grips = new Map<HandId, { x: number; y: number }>();
  private start: { open: number; gap: number } | null = null;
  private pointer = { x: 0, y: 0 };
  private box = { x: 0, y: 0, size: 1 };

  constructor(
    private readonly scene: CoreScene,
    private readonly place: (labels: Label[], open: number, reveal: number) => void,
    private readonly cue: (cue: Cue, x: number) => void,
  ) {}

  resize(x: number, y: number, size: number): void {
    this.box = { x, y, size };
    this.scene.resize(size);
  }

  show(shown: boolean): void {
    if (shown === this.shown) return;
    this.shown = shown;
    this.glitch = 1;
    if (!shown) {
      this.grips.clear();
      this.start = null;
    }
  }

  setTelemetry(t: TelemetryMessage): void {
    const values = [t.cpu.load / 100, (t.gpu?.load ?? 0) / 100, t.ram.load / 100, netLoad(t.net.down_bps + t.net.up_bps)];
    values.forEach((value, i) => (this.loadTargets[i] = value));
  }

  // --- Actor --------------------------------------------------------------

  covers(x: number, y: number): boolean {
    const { box } = this;
    return this.shown && Math.hypot(x - box.x - box.size / 2, y - box.y - box.size / 2) < box.size * 0.42;
  }

  press(id: HandId, x: number, y: number): boolean {
    // With one hand already on the core, the other may grab from further out.
    if (!this.covers(x, y) && !(this.shown && this.grips.size === 1)) return false;
    this.grips.set(id, { x, y });
    this.start = null;
    return true;
  }

  release(id: HandId): void {
    const pulling = this.grips.size === 2;
    if (!this.grips.delete(id)) return;
    this.start = null;
    if (pulling) this.settleOpen(detent(this.open.x, this.open.v));
  }

  private settleOpen(target: 0 | 1): void {
    this.openTarget = target;
    this.glitch = 1;
    this.cue("lock", this.box.x + this.box.size / 2);
  }

  tick(dt: number, hands: HandView[]): boolean {
    const present = hands.filter((h) => h.present);
    this.applyGrips(hands, dt);

    const over = present.find((h) => this.covers(h.x, h.y));
    if (over) {
      this.pointer.x = ((over.x - this.box.x) / this.box.size) * 2 - 1;
      this.pointer.y = 1 - ((over.y - this.box.y) / this.box.size) * 2;
    }
    const gripping = this.grips.size > 0;
    const awake = present.length > 0 && this.shown;
    // With nobody there, take new readings in one step. Easing them would keep the
    // core drawing non-stop just because telemetry arrives twice a second.
    if (!awake && this.energy.x === 0) this.loads.forEach((s, i) => Object.assign(s, { x: this.loadTargets[i]!, v: 0 }));

    const moves: [Spring, number, SpringSpec, number][] = [
      [this.open, this.openTarget, this.grips.size === 2 ? FOLLOW : OPEN, 0.001],
      [this.energy, awake ? 1 : 0, WAKE, 0.002],
      [this.reveal, this.shown ? 1 : 0, this.shown ? REVEAL : LEAVE, 0.001],
      [this.hot, over || gripping ? 1 : 0, critical(14), 0.004],
      [this.lock, gripping ? 1 : 0, critical(22), 0.004],
      [this.pull, over ? 1 : 0, critical(9), 0.004],
      [this.spinRate, awake ? 1 : 0, critical(2.2), 0.004],
      ...this.loads.map((s, i): [Spring, number, SpringSpec, number] => [s, this.loadTargets[i]!, LOAD, 0.0008]),
    ];
    let resting = true;
    for (const [s, target, spec, eps] of moves) {
      step(s, target, spec, dt);
      if (!settle(s, target, eps, eps * 8)) resting = false;
    }

    this.spin += this.spinRate.x * dt * 0.22;
    this.time += this.spinRate.x * dt;
    if (!gripping) {
      this.yaw += this.yawRate * dt;
      this.yawRate *= Math.exp(-dt * 2.4);
      if (Math.abs(this.yawRate) < 0.002) this.yawRate = 0;
    }
    this.glitch *= Math.exp(-dt / 0.13);
    if (this.glitch < 0.01) this.glitch = 0;
    if (this.yawRate !== 0 || this.glitch > 0 || this.spinRate.x > 0) resting = false;

    // A tick as each layer comes free, so the pull has something to feel.
    const notch = Math.round(Math.min(1, Math.max(0, this.open.x)) * DETENTS);
    if (notch !== this.notch) {
      this.notch = notch;
      if (this.grips.size === 2) this.cue("hover", this.box.x + this.box.size / 2);
    }

    if (this.shown || this.visible) this.draw();
    this.visible = this.reveal.x > 0;
    return resting;
  }

  private applyGrips(hands: HandView[], dt: number): void {
    const held = hands.filter((h) => this.grips.has(h.id));
    if (held.length === 2) {
      // Palm distance, not reticle distance: a stretch should follow your hands
      // directly, without the gearing that steadies fine aiming.
      const gap = Math.hypot(held[0]!.palmX - held[1]!.palmX, held[0]!.palmY - held[1]!.palmY);
      this.start ??= { open: this.open.x, gap };
      this.openTarget = pull(this.start.open, this.start.gap, gap);
    } else if (held.length === 1) {
      const hand = held[0]!;
      const grip = this.grips.get(hand.id)!;
      const turn = (hand.x - grip.x) * 0.007;
      this.yaw += turn;
      this.yawRate += (turn / dt - this.yawRate) * Math.min(1, dt * 14);
      this.pitch.x = Math.min(1.15, Math.max(0.12, this.pitch.x + (hand.y - grip.y) * 0.004));
      this.grips.set(hand.id, { x: hand.x, y: hand.y });
    }
  }

  private draw(): void {
    const reveal = Math.min(1, Math.max(0, this.reveal.x));
    this.scene.render({
      open: this.open.x,
      energy: Math.min(1, Math.max(0, this.energy.x)),
      reveal,
      glitch: this.glitch,
      loads: this.loads.map((s) => s.x),
      yaw: this.yaw,
      pitch: this.pitch.x,
      spin: this.spin,
      time: this.time,
      hot: this.hot.x,
      lock: this.lock.x,
      pointer: { ...this.pointer, pull: this.pull.x },
    });
    this.place(LAYERS.map((_, i) => this.scene.anchor(i, this.open.x)), this.open.x, reveal);
  }

  dispose(): void {
    this.scene.dispose();
  }
}
