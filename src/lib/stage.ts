/**
 * The interaction engine: pointers (two hands and the mouse) act on panels, the
 * controls inside them, the 3D core and the map, and springs move them. It writes
 * transforms straight to the DOM, outside React, so a 60 Hz hand stream never
 * triggers a render.
 */

import { Dwell, type Act, type Context, type Pose } from "./gestures";
import type { Hand, HandId } from "./protocol";
import { setCapture, setRegions, type Region } from "./shell";
import { coast, critical, settle, snap, spring, step, type Spring } from "./spring";

const MARGIN = 24;
const FOOT = 72; // Keeps panels clear of the status bar.
const FRICTION = 5.5;
const CARRY = { stiffness: 420, damping: 34 }; // Held: tight, with a little weight.
const THROW = { stiffness: 120, damping: 19 }; // Released: heavy glide into the snap point.
const EMPHASIS = { stiffness: 380, damping: 30 };
const REVEAL = { stiffness: 90, damping: 17 };
const AIM = critical(70); // Smooths 60 Hz hand data up to the display's refresh rate.
const DEPART = critical(13); // Panels leaving or arriving when the workspace changes.
const SLIDE = 220;
const LEAN = { stiffness: 210, damping: 19 }; // Slightly loose, so panels sway as they stop.
const PULSE_S = 0.11;

type PointerId = HandId | "mouse";

/** Moments worth hearing. */
export type Cue =
  | "hover" | "lock" | "release" | "land" | "acquire" | "toggle" | "discover"
  | "open" | "close" | "swipe" | "done" | "fail";

/** Sent to an element marked data-air="drag" while a pinch holds it. */
export interface AirDrag {
  phase: "start" | "move" | "end";
  x: number;
  y: number;
}

export interface HandView {
  id: HandId;
  x: number;
  y: number;
  /** Palm position in the camera image, both axes in image widths. */
  palmX: number;
  palmY: number;
  present: boolean;
}

/** Something hands can hold that is not a panel. Panels in front of it win. */
export interface Actor {
  covers(x: number, y: number): boolean;
  press(id: HandId, x: number, y: number): boolean;
  release(id: HandId): void;
  /** Advance one frame. Returns true when at rest. */
  tick(dt: number, hands: HandView[]): boolean;
}

export interface ReticleFrame {
  x: number;
  y: number;
  /** 0 hidden, 1 shown. */
  presence: number;
  /** 0 idle, 1 over a panel. */
  hover: number;
  /** 0 open hand, 1 fingers touching. */
  closure: number;
  /** 1 while slow movement is geared down. */
  steady: number;
  locked: boolean;
  /** 0..1 as a gesture is held. */
  dwell: number;
}

interface Pointer {
  x: Spring;
  y: Spring;
  tx: number;
  ty: number;
  present: boolean;
  down: boolean;
  ratio: number;
  pose: Pose;
  steadiness: number;
  palmX: number;
  palmY: number;
  presence: Spring;
  hover: Spring;
  closure: Spring;
  steady: Spring;
  drawn: boolean;
  /** What it was over last frame, to notice arrivals. */
  over: unknown;
}

interface Body {
  id: string;
  el: HTMLElement;
  w: number;
  h: number;
  x: Spring;
  y: Spring;
  tx: number;
  ty: number;
  /** Where you last left it. It returns here after growing or shrinking. */
  homeX: number;
  homeY: number;
  /** In the current workspace. */
  shown: boolean;
  /** 0 in place, 1 gone, and which way it goes. */
  away: Spring;
  awayX: number;
  awayY: number;
  heldBy: PointerId | null;
  grabX: number;
  grabY: number;
  hover: Spring;
  held: Spring;
  reveal: Spring;
  revealAt: number;
  leanX: Spring;
  leanY: Spring;
  /** Pointer position on the panel, 0..1. */
  lightX: number;
  lightY: number;
  /** Chromatic and scanline break-up, 1 fading to 0. */
  pulse: number;
  thrown: boolean;
  /** At rest and already painted, so there is nothing to write to the DOM. */
  painted: boolean;
}

const pointer = (): Pointer => ({
  x: spring(0),
  y: spring(0),
  tx: 0,
  ty: 0,
  present: false,
  down: false,
  ratio: 1,
  pose: "",
  steadiness: 0,
  palmX: 0,
  palmY: 0,
  presence: spring(0),
  hover: spring(0),
  closure: spring(0),
  steady: spring(0),
  drawn: false,
  over: undefined,
});

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const clamp01 = (v: number) => clamp(v, 0, 1);

export class Stage {
  /** Paint order, topmost last. */
  private bodies: Body[] = [];
  private readonly fixed = new Map<string, HTMLElement>();
  private readonly pointers: Record<PointerId, Pointer> = { L: pointer(), R: pointer(), mouse: pointer() };
  private readonly reticles = new Map<HandId, (frame: ReticleFrame) => void>();
  private readonly actors = new Set<Actor>();
  private readonly drags = new Map<HandId, HTMLElement>();
  private readonly dwell = new Dwell();
  private dwellBy: HandId | null = null;
  private context: Context = { collapsed: false, menu: false };
  private visible: ReadonlySet<string> = new Set();
  private lastSwipe = -1;
  private view = { w: innerWidth, h: innerHeight };
  private landing: { el: HTMLElement; x: Spring; y: Spring; shown: Spring; body: Body | null } | null = null;
  private hot: HTMLElement | null = null;
  /** Set by the app to hear cues. x is in CSS pixels. */
  onCue: (cue: Cue, x: number) => void = () => {};
  onGesture: (act: Act, x: number, y: number) => void = () => {};
  onSwipe: (to: "left" | "right") => void = () => {};
  private running = false;
  private last = 0;
  private sentRegions = "";
  private sentCapture = false;
  private regionsAt = 0;

  // --- Registration -------------------------------------------------------

  addPanel(id: string, el: HTMLElement, place: (w: number, h: number) => [number, number], order: number): () => void {
    const { offsetWidth: w, offsetHeight: h } = el;
    const [x, y] = recall(id, w, h) ?? place(w, h);
    const shown = this.visible.has(id);
    el.inert = !shown;
    const body: Body = {
      id, el, w, h,
      x: spring(x), y: spring(y), tx: x, ty: y, homeX: x, homeY: y,
      shown, away: spring(shown ? 0 : 1), awayX: 0, awayY: 0,
      heldBy: null, grabX: 0, grabY: 0,
      hover: spring(0), held: spring(0),
      reveal: spring(0), revealAt: performance.now() + 120 + order * 140,
      leanX: spring(0), leanY: spring(0), lightX: 0.5, lightY: 0, pulse: 1, thrown: false, painted: false,
    };
    this.bodies.push(body);
    const observer = new ResizeObserver(() => {
      body.w = el.offsetWidth;
      body.h = el.offsetHeight;
      if (!body.heldBy) this.rest(body, body.homeX, body.homeY);
      this.wake();
    });
    observer.observe(el);
    this.wake();
    return () => {
      observer.disconnect();
      this.bodies = this.bodies.filter((b) => b !== body);
      this.wake();
    };
  }

  /** An element that catches the mouse but does not move. */
  addFixed(id: string, el: HTMLElement): () => void {
    this.fixed.set(id, el);
    this.wake();
    return () => {
      this.fixed.delete(id);
      this.wake();
    };
  }

  addReticle(id: HandId, draw: (frame: ReticleFrame) => void): () => void {
    this.reticles.set(id, draw);
    return () => void this.reticles.delete(id);
  }

  addActor(actor: Actor): () => void {
    this.actors.add(actor);
    this.wake();
    return () => void this.actors.delete(actor);
  }

  /** The outline that shows where a held panel will come to rest. */
  addLanding(el: HTMLElement): () => void {
    this.landing = { el, x: spring(0), y: spring(0), shown: spring(0), body: null };
    return () => {
      this.landing = null;
    };
  }

  cue = (cue: Cue, x: number) => this.onCue(cue, x);

  /** Something outside changed; run the loop until it settles again. */
  nudge = () => this.wake();

  /** Which panels belong on screen. The others leave sideways (1 is to the left, as
   * the next workspace arrives from the right) or towards the corner pill. */
  setPanels(ids: readonly string[], exit: -1 | 0 | 1 | "corner" = 0): void {
    this.visible = new Set(ids);
    for (const body of this.bodies) {
      const shown = this.visible.has(body.id);
      if (shown === body.shown) continue;
      if (!shown && body.heldBy) this.release(body.heldBy);
      body.shown = shown;
      body.el.inert = !shown;
      body.painted = false;
      body.pulse = 0.7;
      if (exit === "corner") {
        body.awayX = (MARGIN - body.tx) * 0.4;
        body.awayY = (innerHeight - MARGIN - body.h / 2 - body.ty) * 0.4;
      } else if (exit !== 0) {
        body.awayX = shown ? SLIDE * exit : -SLIDE * exit;
        body.awayY = 0;
      }
    }
    this.wake();
  }

  setContext(context: Context): void {
    this.context = context;
  }

  resized = () => {
    // A panel docked right or halfway down stays so on the new screen.
    const { w, h } = this.view;
    this.view = { w: innerWidth, h: innerHeight };
    for (const body of this.bodies) {
      body.homeX = scaled(body.homeX, body.w, w, innerWidth);
      body.homeY = scaled(body.homeY, body.h, h - FOOT + MARGIN, innerHeight - FOOT + MARGIN);
      if (!body.heldBy) this.rest(body, body.homeX, body.homeY);
    }
    this.wake();
  };

  // --- Input --------------------------------------------------------------

  setHands(hands: Hand[]): void {
    for (const id of ["L", "R"] as const) {
      const hand = hands.find((h) => h.id === id);
      const p = this.pointers[id];
      if (!hand) {
        if (p.present) this.release(id);
        p.present = p.down = false;
        p.pose = "";
        p.over = undefined;
        continue;
      }
      p.tx = hand.cursor[0] * innerWidth;
      p.ty = hand.cursor[1] * innerHeight;
      p.ratio = hand.ratio;
      p.pose = hand.pose;
      p.steadiness = hand.steady;
      p.palmX = hand.anchor[0];
      p.palmY = hand.anchor[1] * 0.75; // The camera image is 4:3.
      if (!p.present) {
        p.present = true;
        p.x = spring(p.tx);
        p.y = spring(p.ty);
        this.cue("acquire", p.tx);
      }
      if (hand.pinch !== p.down) {
        p.down = hand.pinch;
        // Uses the raw target, not the smoothed reticle, so the grab lands where
        // the hand is and not where the reticle was a frame ago.
        if (p.down) this.press(id, p);
        else this.release(id);
      }
      const dragged = this.drags.get(id);
      if (dragged) airDrag(dragged, "move", p);
    }
    this.markHot();
    if (hands.length || this.running) this.wake();
  }

  /** Swipes arrive as a running count, so none is missed or repeated. */
  setSwipe(n: number, to: "left" | "right" | ""): void {
    if (to && this.lastSwipe >= 0 && n > this.lastSwipe) this.onSwipe(to);
    this.lastSwipe = n;
  }

  /** The sidecar went away. Its count starts again when it returns. */
  forgetSwipes = () => {
    this.lastSwipe = -1;
  };

  mouseMove(x: number, y: number): void {
    const p = this.pointers.mouse;
    p.present = true;
    p.tx = x;
    p.ty = y;
    this.wake();
  }

  mouseDown(x: number, y: number): boolean {
    this.mouseMove(x, y);
    this.pointers.mouse.down = true;
    return this.grab("mouse");
  }

  mouseUp(): void {
    this.pointers.mouse.down = false;
    this.release("mouse");
    this.wake();
  }

  mouseLeft = () => {
    const p = this.pointers.mouse;
    if (p.down) this.mouseUp();
    p.present = false;
    this.wake();
  };

  /** A pinch: controls first, then the panel under it, then the core or map. */
  private press(id: HandId, p: Pointer): void {
    if (this.context.collapsed) return; // Hidden means hands off.
    const control = airControl(p.tx, p.ty);
    if (control?.dataset.air === "drag") {
      this.drags.set(id, control);
      airDrag(control, "start", p);
      this.cue("lock", p.tx);
    } else if (control) {
      control.click();
    } else if (this.context.menu) {
      this.onGesture("close", p.tx, p.ty); // A pinch outside the menu dismisses it.
    } else if (!this.grab(id)) {
      for (const actor of this.actors) if (actor.press(id, p.tx, p.ty)) return this.cue("lock", p.tx);
    }
  }

  private markHot(): void {
    let hot: HTMLElement | null = null;
    let at = 0;
    for (const id of ["L", "R"] as const) {
      const p = this.pointers[id];
      hot ??= this.drags.get(id) ?? (p.present && !p.down && !this.context.collapsed ? airControl(p.tx, p.ty) : null);
      if (hot) at ||= p.tx;
    }
    if (hot === this.hot) return;
    this.hot?.removeAttribute("data-hot");
    hot?.setAttribute("data-hot", "");
    this.hot = hot;
    if (hot) this.cue("hover", at);
  }

  private bodyAt(x: number, y: number): Body | undefined {
    return this.bodies.findLast((b) => b.shown && x >= b.x.x && x <= b.x.x + b.w && y >= b.y.x && y <= b.y.x + b.h);
  }

  private grab(id: PointerId): boolean {
    const p = this.pointers[id];
    const body = this.bodyAt(p.tx, p.ty);
    if (!body || body.heldBy) return false;
    body.heldBy = id;
    body.pulse = 1;
    body.thrown = false;
    this.cue("lock", p.tx);
    body.grabX = p.tx - body.x.x;
    body.grabY = p.ty - body.y.x;
    this.bodies = [...this.bodies.filter((b) => b !== body), body];
    this.bodies.forEach((b, i) => (b.el.style.zIndex = String(i + 1)));
    this.wake();
    return true;
  }

  private release(id: PointerId): void {
    if (id !== "mouse") {
      this.actors.forEach((actor) => actor.release(id));
      const dragged = this.drags.get(id);
      if (dragged) airDrag(dragged, "end", this.pointers[id]);
      this.drags.delete(id);
    }
    const body = this.bodies.find((b) => b.heldBy === id);
    if (!body) return;
    body.heldBy = null;
    this.rest(body, coast(body.x.x, body.x.v, FRICTION), coast(body.y.x, body.y.v, FRICTION));
    [body.homeX, body.homeY] = [body.tx, body.ty];
    remember(body);
    body.thrown = Math.hypot(body.tx - body.x.x, body.ty - body.y.x) > 20;
    this.cue("release", body.x.x + body.w / 2);
  }

  private restingPlace(body: Body, x: number, y: number): [number, number] {
    const axis = { margin: MARGIN, magnet: 72, grid: 8 };
    return [
      snap(x, { ...axis, size: body.w, extent: innerWidth }),
      snap(y, { ...axis, size: body.h, extent: innerHeight - FOOT + MARGIN }),
    ];
  }

  private rest(body: Body, x: number, y: number): void {
    [body.tx, body.ty] = this.restingPlace(body, x, y);
  }

  // --- Frame loop ---------------------------------------------------------

  /** The loop stops when everything is at rest, so an idle HUD costs nothing. */
  private wake(): void {
    if (this.running) return;
    this.running = true;
    this.last = performance.now();
    requestAnimationFrame(this.frame);
  }

  private frame = (now: number) => {
    const dt = Math.min(0.05, Math.max(0.001, (now - this.last) / 1000));
    this.last = now;
    let resting = true;

    for (const p of Object.values(this.pointers)) {
      step(p.x, p.tx, AIM, dt);
      step(p.y, p.ty, AIM, dt);
      if (p.present && !(settle(p.x, p.tx) && settle(p.y, p.ty))) resting = false;
    }

    this.holdPose(dt);
    if (this.dwell.pending) resting = false;

    const over = new Map<Body, Pointer>();
    for (const [id, p] of Object.entries(this.pointers) as [PointerId, Pointer][]) {
      const body = p.present ? this.bodyAt(p.tx, p.ty) : undefined;
      if (body) over.set(body, p);
      const free = !body && id !== "mouse" && p.present;
      const target = body ?? (free ? [...this.actors].find((a) => a.covers(p.tx, p.ty)) : undefined);
      if (target && target !== p.over && !p.down) this.cue("hover", p.tx);
      p.over = target;
      if (id === "mouse") continue;
      const holding = this.bodies.some((b) => b.heldBy === id);
      const dwell = id === this.dwellBy ? this.dwell.progress : 0;
      const targets: [Spring, number][] = [
        // While the HUD is hidden, the reticle only shows for a gesture under way.
        [p.presence, p.present && (!this.context.collapsed || dwell > 0) ? 1 : 0],
        [p.hover, target || holding ? 1 : 0],
        [p.steady, p.present ? p.steadiness : 0],
        [p.closure, p.down ? 1 : clamp01((0.95 - p.ratio) / 0.6)],
      ];
      for (const [s, target] of targets) {
        step(s, target, EMPHASIS, dt);
        if (!settle(s, target, 0.004, 0.02)) resting = false;
      }
      if (!p.present && p.presence.x === 0 && !p.drawn) continue;
      p.drawn = p.presence.x > 0;
      this.reticles.get(id)?.({
        x: p.x.x,
        y: p.y.x,
        presence: clamp01(p.presence.x),
        hover: p.hover.x,
        closure: clamp01(p.closure.x),
        steady: clamp01(p.steady.x),
        locked: p.down,
        dwell,
      });
    }

    const hands = this.handViews();
    for (const actor of this.actors) if (!actor.tick(dt, hands)) resting = false;
    for (const body of this.bodies) if (!this.moveBody(body, over.get(body), now, dt)) resting = false;
    if (!this.moveLanding(dt)) resting = false;
    if (!this.syncShell(now)) resting = false;

    if (resting) this.running = false;
    else requestAnimationFrame(this.frame);
  };

  /** Gestures use one hand. Two raised hands are working on something. */
  private holdPose(dt: number): void {
    const hands = (["L", "R"] as const).filter((id) => this.pointers[id].present);
    const id = hands.length === 1 ? hands[0]! : null;
    if (id) this.dwellBy = id;
    const p = id ? this.pointers[id] : null;
    const act = this.dwell.update(
      dt,
      p && { pose: p.pose, steady: p.steadiness, busy: p.down, aiming: !!this.bodyAt(p.tx, p.ty) || !!airControl(p.tx, p.ty) },
      this.context,
    );
    if (act && p) this.onGesture(act, p.tx, p.ty);
  }

  private handViews(): HandView[] {
    return (["L", "R"] as const).map((id) => {
      const p = this.pointers[id];
      return { id, x: p.x.x, y: p.y.x, palmX: p.palmX, palmY: p.palmY, present: p.present };
    });
  }

  private moveBody(body: Body, hoverer: Pointer | undefined, now: number, dt: number): boolean {
    const gone = body.shown ? 0 : 1;
    step(body.away, gone, DEPART, dt);
    const settled = settle(body.away, gone, 0.002, 0.02);
    if (body.away.x === 1 && !body.shown) {
      if (body.el.style.visibility !== "hidden") body.el.style.visibility = "hidden";
      return true;
    }
    body.el.style.visibility = "visible";
    const holder = body.heldBy ? this.pointers[body.heldBy] : null;
    const active = holder ?? hoverer;
    if (holder) {
      body.tx = holder.tx - body.grabX;
      body.ty = holder.ty - body.grabY;
    }
    const spec = holder ? CARRY : THROW;
    step(body.x, body.tx, spec, dt);
    step(body.y, body.ty, spec, dt);

    if (active) {
      body.lightX = clamp01((active.tx - body.x.x) / body.w);
      body.lightY = clamp01((active.ty - body.y.x) / body.h);
    }
    // Speed makes the panel lean like something with mass; a pointer resting on
    // it presses it down slightly on that side.
    const press = hoverer && !holder ? 1 : 0;
    const leanY = clamp(body.x.v * 0.011, -13, 13) + (body.lightX - 0.5) * 4 * press;
    const leanX = clamp(-body.y.v * 0.011, -13, 13) - (body.lightY - 0.5) * 4 * press;
    step(body.leanX, leanX, LEAN, dt);
    step(body.leanY, leanY, LEAN, dt);

    step(body.hover, active ? 1 : 0, EMPHASIS, dt);
    step(body.held, holder ? 1 : 0, EMPHASIS, dt);
    const revealing = now >= body.revealAt;
    if (revealing) step(body.reveal, 1, REVEAL, dt);

    if (body.thrown && Math.hypot(body.tx - body.x.x, body.ty - body.y.x) < 4) {
      body.thrown = false;
      body.pulse = 0.6;
      this.cue("land", body.x.x + body.w / 2);
    }
    if (revealing) body.pulse = body.pulse > 0.01 ? body.pulse * Math.exp(-dt / PULSE_S) : 0;

    const still = [
      settled,
      settle(body.x, body.tx),
      settle(body.y, body.ty),
      settle(body.leanX, leanX, 0.01, 0.05),
      settle(body.leanY, leanY, 0.01, 0.05),
      settle(body.hover, active ? 1 : 0, 0.004, 0.02),
      settle(body.held, holder ? 1 : 0, 0.004, 0.02),
      revealing && settle(body.reveal, 1, 0.002, 0.01),
      body.pulse === 0,
    ].every(Boolean);
    if (still && !active && body.painted) return true;
    body.painted = still && !active;

    const { style, dataset } = body.el;
    const away = clamp01(body.away.x);
    const [px, py] = [body.x.x + body.awayX * away, body.y.x + body.awayY * away];
    const at = `translate3d(${px.toFixed(2)}px, ${py.toFixed(2)}px, 0)`;
    const flat = away === 0 && body.leanX.x === 0 && body.leanY.x === 0 && body.held.x === 0;
    // Dropping the 3D part at rest lets the text render on whole pixels.
    style.transform = flat
      ? at
      : `${at} perspective(900px) rotateX(${body.leanX.x.toFixed(3)}deg) rotateY(${body.leanY.x.toFixed(3)}deg) translateZ(${(body.held.x * 22 - away * 90).toFixed(2)}px)`;
    style.setProperty("--hover", clamp01(body.hover.x).toFixed(3));
    style.setProperty("--lift", clamp01(body.held.x).toFixed(3));
    style.setProperty("--pulse", body.pulse.toFixed(3));
    style.setProperty("--light-x", `${(body.lightX * 100).toFixed(1)}%`);
    style.setProperty("--light-y", `${(body.lightY * 100).toFixed(1)}%`);
    const reveal = clamp01(body.reveal.x);
    style.setProperty("--reveal", reveal.toFixed(3));
    style.opacity = (clamp01(reveal * 1.6) * (1 - away)).toFixed(3);
    style.clipPath = reveal < 1 ? `inset(0 ${((1 - clamp01(reveal * 1.5)) * 100).toFixed(2)}% 0 0)` : "none";
    dataset.held = holder ? "true" : "false";
    return still;
  }

  /** While a panel is held, outline the spot it would settle in if let go now. */
  private moveLanding(dt: number): boolean {
    const mark = this.landing;
    if (!mark) return true;
    const held = this.bodies.find((b) => b.heldBy);
    if (held) {
      const [x, y] = this.restingPlace(
        held, coast(held.x.x, held.x.v, FRICTION), coast(held.y.x, held.y.v, FRICTION),
      );
      if (mark.body !== held || mark.shown.x < 0.05) {
        mark.body = held;
        mark.x = spring(x);
        mark.y = spring(y);
      }
      step(mark.x, x, EMPHASIS, dt);
      step(mark.y, y, EMPHASIS, dt);
      mark.el.style.width = `${held.w}px`;
      mark.el.style.height = `${held.h}px`;
    }
    if (!held && mark.shown.x === 0) return true;
    step(mark.shown, held ? 1 : 0, EMPHASIS, dt);
    const still = settle(mark.shown, held ? 1 : 0, 0.004, 0.02);
    mark.el.style.opacity = clamp01(mark.shown.x).toFixed(3);
    mark.el.style.transform = `translate3d(${mark.x.x.toFixed(1)}px, ${mark.y.x.toFixed(1)}px, 0)`;
    return still && !held;
  }

  /** Tell the native window where the mouse should land. True when up to date. */
  private syncShell(now: number): boolean {
    const capture = this.bodies.some((b) => b.heldBy === "L" || b.heldBy === "R");
    if (capture !== this.sentCapture) {
      this.sentCapture = capture;
      setCapture(capture);
    }
    const regions: Region[] = this.bodies.filter((b) => b.shown).map((b) => ({
      x: Math.round(b.x.x), y: Math.round(b.y.x), w: b.w, h: b.h,
    }));
    for (const el of this.fixed.values()) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || el.closest("[inert]")) continue; // Hidden, or on its way out.
      regions.push({ x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) });
    }
    const key = JSON.stringify(regions);
    if (key === this.sentRegions) return true;
    if (now - this.regionsAt < 33) return false;
    this.regionsAt = now;
    this.sentRegions = key;
    setRegions(regions);
    return true;
  }
}

// --- Remembered places ----------------------------------------------------------

/** Move a coordinate to a screen of another size, keeping its share of the free space. */
function scaled(at: number, size: number, from: number, to: number): number {
  const free = (extent: number) => Math.max(1, extent - size - MARGIN * 2);
  return MARGIN + clamp01((at - MARGIN) / free(from)) * free(to);
}

function remember(body: Body): void {
  const place = { x: Math.round(body.homeX), y: Math.round(body.homeY), w: innerWidth, h: innerHeight };
  localStorage.setItem(`aether.place.${body.id}`, JSON.stringify(place));
}

/** Where you left this panel last time, if you ever moved it. */
function recall(id: string, w: number, h: number): [number, number] | null {
  try {
    const was = JSON.parse(localStorage.getItem(`aether.place.${id}`) ?? "null") as Record<"x" | "y" | "w" | "h", number> | null;
    if (!was || ![was.x, was.y, was.w, was.h].every(Number.isFinite)) return null;
    const foot = FOOT - MARGIN;
    return [scaled(was.x, w, was.w, innerWidth), scaled(was.y, h, was.h - foot, innerHeight - foot)];
  } catch {
    return null; // Unreadable: use the default place.
  }
}

/** Controls marked data-air can be pinched. Quit is not, so it cannot be hit by accident. */
const airControl = (x: number, y: number) =>
  document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-air]:not(:disabled)") ?? null;

const airDrag = (el: HTMLElement, phase: AirDrag["phase"], p: Pointer) =>
  el.dispatchEvent(new CustomEvent<AirDrag>("airdrag", { detail: { phase, x: p.tx, y: p.ty } }));

export const stage = new Stage();
