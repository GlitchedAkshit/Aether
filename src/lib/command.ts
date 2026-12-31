/** The command bar: typing, push-to-talk, and carrying out what comes back. */

import { hud, type WorkspaceId } from "./hud";
import { link } from "./link";
import type { AskResult, StepResult } from "./protocol";
import { giveFocus, takeFocus } from "./shell";
import { stage } from "./stage";

export type Mode = "closed" | "typing" | "opening" | "listening" | "thinking" | "done";

export interface CommandState {
  mode: Mode;
  /** What you typed or said. */
  text: string;
  steps: StepResult[];
  error: string;
}

/** A shorter press than this is a tap, which opens the bar for typing. */
const TAP_MS = 300;
const SHOW_MS = 2600;
const SHOW_ERROR_MS = 6000;
/** Loading a model from disk can take most of a minute on the first question. */
const ANSWER_MS = 70_000;

class CommandBar {
  private state: CommandState = { mode: "closed", text: "", steps: [], error: "" };
  private readonly watchers = new Set<() => void>();
  private starting: Promise<string> | null = null;
  private pressedAt = 0;
  private closing = 0;
  /** Goes up whenever a newer request makes an older answer irrelevant. */
  private turn = 0;
  readonly past: string[] = [];

  subscribe = (watcher: () => void) => {
    this.watchers.add(watcher);
    return () => void this.watchers.delete(watcher);
  };
  snapshot = () => this.state;

  /** The hotkey: hold to talk, tap to type. */
  hotkey(down: boolean): void {
    if (down) {
      if (this.state.mode === "typing") return this.close();
      this.pressedAt = performance.now();
      this.beginTalk();
    } else if (performance.now() - this.pressedAt < TAP_MS) {
      this.cancelTalk();
      this.openTyping();
    } else {
      void this.endTalk();
    }
  }

  openTyping(): void {
    this.turn++;
    this.set({ mode: "typing", text: "", steps: [], error: "" });
    takeFocus();
    void link.request("assistant", "warm", null, ANSWER_MS);
  }

  beginTalk(): void {
    if (this.starting) return;
    const turn = ++this.turn;
    this.set({ mode: "opening", text: "", steps: [], error: "" });
    this.starting = link.send("voice", "start");
    void this.starting.then((error) => {
      if (turn !== this.turn) return;
      if (error) this.finish(turn, { steps: [], hud: [] }, error);
      else if (this.state.mode === "opening") this.set({ mode: "listening" });
    });
  }

  async endTalk(): Promise<void> {
    const { starting, turn } = this;
    if (!starting) return;
    this.starting = null;
    if (await starting) return; // It never opened, and beginTalk has said why.
    if (turn !== this.turn) return void link.send("voice", "cancel");
    this.set({ mode: "thinking" });
    const { error, result } = await link.request<AskResult>("voice", "stop", null, ANSWER_MS);
    this.finish(turn, result, error);
  }

  private cancelTalk(): void {
    const { starting } = this;
    this.starting = null;
    void starting?.then((error) => error || link.send("voice", "cancel"));
  }

  /** Something the user should know that they did not ask about. */
  notify(error: string): void {
    this.finish(++this.turn, { steps: [], hud: [], heard: "" }, error);
  }

  /** The HUD keeps its own sounds out of the recording. */
  get listening(): boolean {
    return this.state.mode === "opening" || this.state.mode === "listening";
  }

  /** Shown as soon as the words are known, before anything is done about them. */
  heard(text: string): void {
    if (text && this.state.mode === "thinking") this.set({ text });
  }

  async submit(text: string): Promise<void> {
    if (!text.trim()) return this.close();
    giveFocus();
    const turn = ++this.turn;
    this.past.push(text);
    this.set({ mode: "thinking", text, steps: [], error: "" });
    const { error, result } = await link.request<AskResult>("assistant", "ask", text, ANSWER_MS);
    this.finish(turn, result, error);
  }

  close(): void {
    this.turn++;
    this.cancelTalk();
    giveFocus();
    this.set({ mode: "closed" });
  }

  /** You clicked into another app. Typing is over, but an answer may still show. */
  blurred(): void {
    if (this.state.mode === "typing") this.close();
  }

  private finish(turn: number, result: AskResult | null, error: string): void {
    // Changes to the HUD still apply if you have moved on; only the text is stale.
    for (const order of result?.hud ?? []) {
      if (order.workspace) hud.setWorkspace(order.workspace as WorkspaceId);
      if (order.collapsed !== undefined) hud.setCollapsed(order.collapsed);
      if (order.sounds !== undefined) hud.setSound(order.sounds);
    }
    if (turn !== this.turn) return;
    this.starting = null;
    const steps = result?.steps ?? [];
    const failed = !!error || steps.some((s) => s.error);
    this.set({ mode: "done", text: result?.heard ?? this.state.text, steps, error });
    stage.cue(failed ? "fail" : "done", innerWidth / 2);
    this.closing = window.setTimeout(() => this.set({ mode: "closed" }), failed ? SHOW_ERROR_MS : SHOW_MS);
  }

  private set(patch: Partial<CommandState>): void {
    clearTimeout(this.closing);
    this.state = { ...this.state, ...patch };
    this.watchers.forEach((watcher) => watcher());
    stage.nudge();
  }
}

export const command = new CommandBar();
