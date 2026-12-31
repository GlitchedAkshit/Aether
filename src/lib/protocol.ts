/** Messages the Python sidecar streams. Mirrors sidecar/aether/server.py. */

export type HandId = "L" | "R";

export interface Hand {
  id: HandId;
  /** Screen position, 0..1 on both axes. */
  cursor: [number, number];
  /** Centre of the palm in the camera image: the point that steers the reticle. */
  anchor: [number, number];
  /** False while the hand rests. A resting hand is drawn but controls nothing. */
  raised: boolean;
  /** 0 at full speed, 1 when slow movement is geared down for fine aiming. */
  steady: number;
  pinch: boolean;
  /** A deliberate shape: a closed fist, or an open palm with fingers spread. */
  pose: "fist" | "palm" | "";
  /** Thumb-to-index distance over palm length. Small means pinched. */
  ratio: number;
  score: number;
  /** 21 landmarks: x and y in mirrored image space (0..1), z is relative depth. */
  pts: [number, number, number][];
}

export interface SourceStatus {
  kind: "camera" | "simulated";
  state: "starting" | "live" | "error";
  detail: string;
  fps: number;
  infer_ms: number;
}

export interface HandsMessage {
  t: "hands";
  seq: number;
  hands: Hand[];
  /** The latest air swipe. n goes up with each one. */
  swipe: { n: number; to: "left" | "right" | "" };
  source: SourceStatus;
}

export interface TelemetryMessage {
  t: "telemetry";
  host: string;
  cpu: { load: number; threads: number };
  ram: { used: number; total: number; load: number };
  gpu: { name: string; load: number; temp_c: number; vram_used: number; vram_total: number } | null;
  net: { interface: string | null; address: string | null; down_bps: number; up_bps: number };
}

export type HostKind =
  | "router" | "self" | "tv" | "phone" | "computer" | "speaker" | "light" | "smart" | "printer" | "unknown";

export interface LanHost {
  /** MAC address, or the IP until the MAC is known. */
  key: string;
  ip: string;
  mac: string | null;
  /** The device invented this MAC, so it does not reveal the maker. */
  private_mac: boolean;
  name: string | null;
  vendor: string | null;
  model: string | null;
  kind: HostKind;
  /** Null when it ignores pings but answers in other ways, or is offline. */
  latency_ms: number | null;
  online: boolean;
  /** Goes up with every answer. */
  beats: number;
}

export interface LanMessage {
  t: "lan";
  state: "idle" | "scanning" | "offline" | "error";
  /** An invented network, shown when there is no real one. */
  demo: boolean;
  subnet: string | null;
  devices: LanHost[];
}

export interface Choice {
  id: string;
  name: string;
}

export interface RoomDevice {
  id: string;
  name: string;
  kind: "tv" | "light" | "plug" | "computer";
  /** demo: a stand-in, nothing real happens. offline: there, but not usable; see note. */
  link: "checking" | "live" | "demo" | "offline";
  note: string;
  actions: string[];
  mac: string | null;
  host: string | null;
  state: {
    on?: boolean | null;
    brightness?: number | null;
    volume?: number | null;
    muted?: boolean | null;
    input?: string | null;
    inputs?: Choice[];
    apps?: Choice[];
  };
}

export interface RoomMessage {
  t: "room";
  /** What is wrong with devices.json, if anything. */
  problem: string;
  scenes: string[];
  scene: string | null;
  devices: RoomDevice[];
}

export interface PcMessage {
  t: "pc";
  volume: number | null;
  muted: boolean;
  apps: string[];
}

export interface AssistantMessage {
  t: "assistant";
  state: "checking" | "ready" | "loading" | "offline" | "no_model";
  model: string;
  hotkey: string;
}

export interface VoiceMessage {
  t: "voice";
  state: "idle" | "listening" | "thinking";
  /** The speech model is on disk. */
  installed: boolean;
  /** Loudness right now, 0..1. */
  level: number;
  heard: string;
}

export interface StepResult {
  label: string;
  error: string;
}

/** What came of a request to the assistant. */
export interface AskResult {
  heard?: string;
  steps: StepResult[];
  /** Changes only the HUD itself can make. */
  hud: { workspace?: string; collapsed?: boolean; sounds?: boolean }[];
}

export interface ReplyMessage {
  t: "reply";
  id: number;
  ok: boolean;
  error: string;
  result?: unknown;
}

export type Value = boolean | number | string | null;

export type SidecarMessage =
  | HandsMessage | TelemetryMessage | LanMessage | RoomMessage | PcMessage | AssistantMessage | VoiceMessage | ReplyMessage;
