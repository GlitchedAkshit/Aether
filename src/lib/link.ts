/** WebSocket link to the sidecar, with automatic reconnect. */

import type {
  AssistantMessage, HandsMessage, LanMessage, PcMessage, RoomMessage, SidecarMessage, SourceStatus, TelemetryMessage,
  Value, VoiceMessage,
} from "./protocol";

export const SIDECAR = `127.0.0.1:${import.meta.env.VITE_SIDECAR_PORT ?? 8765}`;
export const HISTORY = 60;

export interface History {
  cpu: number[];
  ram: number[];
  gpu: number[];
  down: number[];
  up: number[];
}

/** Slow-changing state for React. Hand positions deliberately bypass this. */
export interface LinkState {
  online: boolean;
  source: SourceStatus | null;
  /** Raised hands only. */
  handCount: number;
  telemetry: TelemetryMessage | null;
  history: History;
  lan: LanMessage | null;
  room: RoomMessage | null;
  pc: PcMessage | null;
  assistant: AssistantMessage | null;
}

export interface Reply<T> {
  /** "" when it worked. */
  error: string;
  result: T | null;
}

const REPLY_MS = 12_000;
const EMPTY: History = { cpu: [], ram: [], gpu: [], down: [], up: [] };
const push = (list: number[], value: number) => [...list.slice(1 - HISTORY), value];

export class Link {
  private state: LinkState = { online: false, source: null, handCount: 0, telemetry: null, history: EMPTY, lan: null, room: null, pc: null, assistant: null };
  private readonly watchers = new Set<() => void>();
  private readonly handListeners = new Set<(message: HandsMessage | null) => void>();
  private readonly voiceListeners = new Set<(message: VoiceMessage) => void>();
  private readonly waiting = new Map<number, (error: string, result?: unknown) => void>();
  private ws: WebSocket | null = null;
  private commandId = 0;
  private retryMs = 400;
  private statusAt = 0;

  /** For useSyncExternalStore. */
  subscribe = (watcher: () => void) => {
    this.watchers.add(watcher);
    return () => void this.watchers.delete(watcher);
  };
  snapshot = () => this.state;

  /** Every hands message at the full 60 Hz; null when the link drops. */
  onHands(listener: (message: HandsMessage | null) => void) {
    this.handListeners.add(listener);
    return () => void this.handListeners.delete(listener);
  }

  /** Microphone level and state, 20 times a second while listening. */
  onVoice(listener: (message: VoiceMessage) => void) {
    this.voiceListeners.add(listener);
    return () => void this.voiceListeners.delete(listener);
  }

  /** Ask the sidecar to do something. Resolves to "" or to a message saying why not. */
  send(to: string, action: string, value: Value = null): Promise<string> {
    return this.request(to, action, value).then((reply) => reply.error);
  }

  /** The same, for commands that answer with more than success. */
  request<T>(to: string, action: string, value: Value = null, patience = REPLY_MS): Promise<Reply<T>> {
    if (this.ws?.readyState !== WebSocket.OPEN) return Promise.resolve({ error: "The sidecar is not running", result: null });
    const id = ++this.commandId;
    this.ws.send(JSON.stringify({ id, to, action, value }));
    return new Promise((resolve) => {
      const timer = setTimeout(() => finish("No reply from the sidecar"), patience);
      const finish = (error: string, result: unknown = null) => {
        clearTimeout(timer);
        this.waiting.delete(id);
        resolve({ error, result: result as T | null });
      };
      this.waiting.set(id, finish);
    });
  }

  connect(): void {
    const ws = (this.ws = new WebSocket(`ws://${SIDECAR}/ws`));
    ws.onopen = () => {
      this.retryMs = 400;
      this.update({ online: true });
    };
    ws.onmessage = (event) => this.receive(JSON.parse(event.data as string) as SidecarMessage);
    ws.onclose = () => {
      this.update({ online: false, source: null, handCount: 0, lan: null, room: null, pc: null, assistant: null });
      [...this.waiting.values()].forEach((finish) => finish("The sidecar stopped"));
      this.handListeners.forEach((listener) => listener(null));
      setTimeout(() => this.connect(), this.retryMs);
      this.retryMs = Math.min(3000, this.retryMs * 1.6);
    };
  }

  private receive(message: SidecarMessage): void {
    if (message.t === "hands") {
      this.handListeners.forEach((listener) => listener(message));
      const { source, handCount } = this.state;
      const raised = message.hands.filter((h) => h.raised).length;
      const changed = source?.state !== message.source.state || handCount !== raised;
      const now = performance.now();
      if (changed || now - this.statusAt > 250) {
        this.statusAt = now;
        this.update({ source: message.source, handCount: raised });
      }
      return;
    }
    if (message.t === "lan") return this.update({ lan: message });
    if (message.t === "room") return this.update({ room: message });
    if (message.t === "pc") return this.update({ pc: message });
    if (message.t === "assistant") return this.update({ assistant: message });
    if (message.t === "voice") return this.voiceListeners.forEach((listener) => listener(message));
    if (message.t === "reply") return this.waiting.get(message.id)?.(message.error, message.result);
    const h = this.state.history;
    this.update({
      telemetry: message,
      history: {
        cpu: push(h.cpu, message.cpu.load),
        ram: push(h.ram, message.ram.load),
        gpu: push(h.gpu, message.gpu?.load ?? 0),
        down: push(h.down, message.net.down_bps),
        up: push(h.up, message.net.up_bps),
      },
    });
  }

  private update(patch: Partial<LinkState>): void {
    this.state = { ...this.state, ...patch };
    this.watchers.forEach((watcher) => watcher());
  }
}

export const link = new Link();
