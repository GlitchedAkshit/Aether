/** Tactile sound, synthesised on the fly. No audio files. */

import type { Cue } from "./stage";

const MASTER = 0.5;
/** An open audio stream can keep Windows awake, so close it when quiet. */
const IDLE_MS = 4000;
const MIN_GAP_MS: Record<Cue, number> = {
  hover: 45, lock: 60, release: 60, land: 90, acquire: 1500, toggle: 60, discover: 110, open: 80, close: 80, swipe: 120, done: 80, fail: 80,
};

interface Chain {
  input: AudioNode;
  hiss: AudioBuffer;
}

class Sound {
  enabled = true;
  private ctx: AudioContext | null = null;
  private chain: Chain | null = null;
  private idle = 0;
  private readonly lastPlayed = new Map<Cue, number>();

  /** pan runs from -1 (left edge of the screen) to 1 (right). */
  play(cue: Cue, pan = 0): void {
    if (!this.enabled) return;
    const now = performance.now();
    if (now - (this.lastPlayed.get(cue) ?? -Infinity) < MIN_GAP_MS[cue]) return;
    this.lastPlayed.set(cue, now);

    const ctx = this.wake();
    // A browser tab blocks sound until a click. Drop the cue: played late, it
    // would no longer match what you see.
    void ctx.resume().then(() => {
      if (this.chain && performance.now() - now < 120) renderCue(cue, ctx, this.chain, pan);
    });
  }

  setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    if (!enabled) void this.ctx?.suspend();
  }

  private wake(): AudioContext {
    if (!this.ctx) {
      this.ctx = new AudioContext({ latencyHint: "interactive" });
      this.chain = createChain(this.ctx);
    }
    clearTimeout(this.idle);
    this.idle = setTimeout(() => void this.ctx?.suspend(), IDLE_MS);
    return this.ctx;
  }
}

/** Volume, a soft ceiling so overlapping cues never clip, and shared noise. A
 * compressor is the usual choice, but it swallows sounds this short. */
export function createChain(ctx: BaseAudioContext): Chain {
  const input = new GainNode(ctx, { gain: MASTER });
  const curve = Float32Array.from({ length: 1025 }, (_, i) => Math.tanh(i / 512 - 1));
  input.connect(new WaveShaperNode(ctx, { curve })).connect(ctx.destination);
  const hiss = new AudioBuffer({ length: ctx.sampleRate / 10, sampleRate: ctx.sampleRate });
  const data = hiss.getChannelData(0);
  for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
  return { input, hiss };
}

/** Schedule one cue to start now. */
export function renderCue(cue: Cue, ctx: BaseAudioContext, chain: Chain, pan: number): void {
  const bus = new StereoPannerNode(ctx, { pan: Math.max(-1, Math.min(1, pan)) * 0.6 });
  bus.connect(chain.input);
  const tone = (from: number, to: number, length: number, level: number, delay = 0, type: OscillatorType = "sine") => {
    const t = ctx.currentTime + delay;
    const osc = new OscillatorNode(ctx, { type, frequency: from });
    osc.frequency.exponentialRampToValueAtTime(to, t + length);
    const env = new GainNode(ctx, { gain: 0 });
    env.gain.setValueAtTime(0, t);
    env.gain.linearRampToValueAtTime(level, t + 0.002);
    env.gain.setTargetAtTime(0, t + 0.002, length / 4);
    osc.connect(env).connect(bus);
    osc.start(t);
    osc.stop(t + length * 1.8);
  };
  const click = (centre: number, length: number, level: number) => {
    const t = ctx.currentTime;
    const noise = new AudioBufferSourceNode(ctx, { buffer: chain.hiss });
    const filter = new BiquadFilterNode(ctx, { type: "bandpass", frequency: centre, Q: 1.4 });
    const env = new GainNode(ctx, { gain: 0 });
    env.gain.setValueAtTime(level, t);
    env.gain.setTargetAtTime(0, t, length / 4);
    noise.connect(filter).connect(env).connect(bus);
    noise.start(t, 0, length * 1.8);
  };

  switch (cue) {
    case "hover": // A soft low tick.
      tone(170, 85, 0.045, 0.22);
      break;
    case "lock": // Struck metal: partials that are not whole multiples of each other.
      click(5200, 0.014, 0.35);
      tone(2093, 2080, 0.09, 0.09);
      tone(3322, 3310, 0.06, 0.05);
      tone(5107, 5090, 0.04, 0.03);
      tone(140, 70, 0.05, 0.25);
      break;
    case "release": // The same metal, let go.
      click(2600, 0.012, 0.4);
      tone(1568, 1540, 0.06, 0.13);
      break;
    case "land": // Weight meeting a stop.
      tone(96, 46, 0.12, 0.42);
      click(420, 0.02, 0.2);
      break;
    case "acquire": // Two muted pulses.
      tone(330, 326, 0.13, 0.16);
      tone(495, 490, 0.16, 0.12, 0.08);
      break;
    case "discover": // A sonar-like pulse, kept low so a busy scan stays gentle.
      tone(294, 262, 0.16, 0.13);
      tone(588, 524, 0.1, 0.03);
      break;
    case "open": // Something unfolding.
      tone(196, 294, 0.14, 0.16);
      tone(392, 588, 0.12, 0.07, 0.04);
      break;
    case "close":
      tone(294, 175, 0.13, 0.17);
      click(900, 0.015, 0.12);
      break;
    case "swipe": // A heavy slide.
      click(700, 0.07, 0.16);
      tone(130, 90, 0.16, 0.24);
      break;
    case "done":
      tone(660, 660, 0.07, 0.12);
      tone(990, 988, 0.12, 0.12, 0.07);
      break;
    case "fail":
      tone(220, 208, 0.1, 0.18);
      tone(165, 155, 0.16, 0.18, 0.09);
      break;
    case "toggle":
      tone(740, 720, 0.04, 0.18);
      click(3000, 0.01, 0.3);
      break;
  }
}

export const sound = new Sound();
