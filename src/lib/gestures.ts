/** Decides when a held pose becomes an action. The sidecar says what your hand looks
 * like; this says whether you meant it. */

export type Pose = "fist" | "palm" | "";
export type Act = "menu" | "close" | "hide" | "show";

export interface HandState {
  pose: Pose;
  /** 0 moving fast, 1 nearly still. */
  steady: number;
  /** Pinching, or holding something. */
  busy: boolean;
  /** Over a panel or a control, where an open hand is probably just aiming. */
  aiming: boolean;
}

export interface Context {
  collapsed: boolean;
  menu: boolean;
}

/** Seconds to hold a pose. The ring on the reticle fills up over this time. */
export const HOLD_S: Record<Act, number> = { menu: 0.6, close: 0.3, hide: 0.55, show: 0.5 };
/** After letting go of something, the open hand is not a request. */
const AFTER_PINCH_S = 0.7;
/** A pose may drop out for a frame or two without losing progress. */
const GRACE_S = 0.14;
/** The ring stays hidden this long, so passing through a pose does not flash it. */
const QUIET_S = 0.12;

function meaning(hand: HandState, at: Context): Act | null {
  if (hand.busy) return null;
  if (hand.pose === "fist") return at.collapsed ? null : at.menu ? "close" : "hide";
  if (hand.pose !== "palm" || hand.steady < 0.5) return null;
  if (at.collapsed) return "show";
  return at.menu || hand.aiming ? null : "menu";
}

export class Dwell {
  private act: Act | null = null;
  private held = 0;
  private missing = 0;
  private sincePinch = Infinity;
  /** Set once a pose has done something. It must be let go before the next. */
  private spent = false;

  /** Returns the action once its pose has been held long enough. */
  update(dt: number, hand: HandState | null, at: Context): Act | null {
    this.sincePinch = hand?.busy ? 0 : this.sincePinch + dt;
    const act = hand && this.sincePinch > AFTER_PINCH_S ? meaning(hand, at) : null;
    if (this.spent) {
      this.missing = hand?.pose ? 0 : this.missing + dt;
      if (this.missing > GRACE_S) this.reset();
      return null;
    }
    if (act && act === this.act) {
      this.missing = 0;
      this.held += dt;
    } else if (this.act && !act && this.missing < GRACE_S && !hand?.busy) {
      this.missing += dt;
    } else {
      this.reset();
      this.act = act;
    }
    if (!this.act || this.held < HOLD_S[this.act]) return null;
    const done = this.act;
    this.reset();
    this.spent = true;
    return done;
  }

  /** Timing something, so it needs a steady stream of updates. */
  get pending(): boolean {
    return this.act !== null || this.spent || this.sincePinch <= AFTER_PINCH_S;
  }

  /** 0..1, for the ring. */
  get progress(): number {
    if (!this.act || this.held < QUIET_S) return 0;
    return Math.min(1, (this.held - QUIET_S) / (HOLD_S[this.act] - QUIET_S));
  }

  private reset(): void {
    this.act = null;
    this.held = this.missing = 0;
    this.spent = false;
  }
}
