import { useEffect, useLayoutEffect, useRef, useSyncExternalStore } from "react";
import { command, type CommandState } from "../lib/command";
import { link } from "../lib/link";
import type { AssistantMessage } from "../lib/protocol";
import { useReveal } from "../lib/reveal";
import { critical, spring, step } from "../lib/spring";
import { stage } from "../lib/stage";

/** Type or say what you want. Opens with the hotkey, Ask, or the menu. */
export function CommandBar({ assistant }: { assistant: AssistantMessage | null }) {
  const state = useSyncExternalStore(command.subscribe, command.snapshot);
  const root = useRef<HTMLDivElement>(null);
  const open = state.mode !== "closed";
  const last = useRef(state);
  if (open) last.current = state; // What it says stays put while it leaves.

  const shown = useReveal(open, 19, (k) => {
    // Notes at the bottom of the map make room for it.
    document.documentElement.style.setProperty("--covered", k.toFixed(3));
    const el = root.current;
    if (!el) return;
    el.style.opacity = Math.min(1, k * 1.5).toFixed(3);
    el.style.transform = `translate3d(-50%, ${((1 - k) * 26).toFixed(2)}px, 0)`;
    el.style.clipPath = `inset(0 ${((1 - k) * 36).toFixed(2)}%)`;
    el.style.setProperty("--pulse", (Math.max(0, 1 - k) * 0.9).toFixed(3));
  });
  if (!shown) return null;
  // Only typing needs the mouse. Everything else lets clicks through.
  return (
    <div ref={root} className="command" inert={state.mode !== "typing"}>
      <span className="scan" />
      <Content state={last.current} assistant={assistant} />
    </div>
  );
}

function Content({ state, assistant }: { state: CommandState; assistant: AssistantMessage | null }) {
  const { mode, text, steps, error } = state;
  if (mode === "typing") return <Entry assistant={assistant} />;
  if (mode === "opening" || mode === "listening") {
    return (
      <div className="line">
        <Meter />
        <span className="dim">{mode === "opening" ? "Opening the microphone" : "Listening. Let go when you are done."}</span>
      </div>
    );
  }
  return (
    <div role="status" aria-live="polite">
      {(mode === "thinking" || text) && (
        <div className="line">
          <p className="said">{text || "Working out what you said"}</p>
          {mode === "thinking" && <span className="dim">{assistant?.state === "loading" ? "Loading the model" : "Working"}</span>}
        </div>
      )}
      {mode === "thinking" && <Sweep />}
      {steps.length > 0 && (
        <ul>
          {steps.map((step, i) => (
            <li key={i} data-failed={!!step.error}><b>{step.label}</b>{step.error && <span>{step.error}</span>}</li>
          ))}
        </ul>
      )}
      {error && <p className="fault">{error}</p>}
    </div>
  );
}

function Entry({ assistant }: { assistant: AssistantMessage | null }) {
  const input = useRef<HTMLInputElement>(null);
  const back = useRef(0);
  useLayoutEffect(() => stage.addFixed("command", input.current!.closest<HTMLElement>(".command")!), []);
  useEffect(() => {
    // The window gets the keyboard a moment after it asks for it.
    const focus = () => input.current?.focus();
    focus();
    addEventListener("focus", focus);
    return () => removeEventListener("focus", focus);
  }, []);

  const recall = (by: number) => {
    const { past } = command;
    back.current = Math.min(past.length, Math.max(0, back.current + by));
    input.current!.value = back.current ? past[past.length - back.current]! : "";
  };
  const keys: Record<string, () => void> = {
    Enter: () => void command.submit(input.current!.value),
    Escape: () => command.close(),
    ArrowUp: () => recall(1),
    ArrowDown: () => recall(-1),
  };
  return (
    <>
      <input
        ref={input} type="text" aria-label="Command" placeholder="Cinema mode" maxLength={300} spellCheck={false} autoComplete="off"
        onKeyDown={(e) => {
          const action = keys[e.key];
          if (!action || e.nativeEvent.isComposing) return;
          e.preventDefault();
          action();
        }}
      />
      <p className="hint dim">{hint(assistant)}</p>
    </>
  );
}

function hint(assistant: AssistantMessage | null): string {
  if (!assistant) return "The sidecar is not running, so commands will not work.";
  if (assistant.state === "offline") return "Ollama is not running. Short commands such as “mute” or “cinema mode” still work.";
  if (assistant.state === "no_model") return "Ollama has no model to use. Short commands still work; the README says how to add one.";
  return assistant.hotkey ? `Enter to run, Esc to close. Hold ${assistant.hotkey} to talk instead.` : "Enter to run, Esc to close.";
}

const BARS = 40;
const [METER_W, METER_H] = [160, 28];
const FOLLOW = critical(34);

/** Your voice as a trace that runs outward from the middle. */
function Meter() {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const el = canvas.current!;
    const ctx = el.getContext("2d")!;
    el.width = METER_W * devicePixelRatio;
    el.height = METER_H * devicePixelRatio;
    ctx.scale(devicePixelRatio, devicePixelRatio);
    const heard: number[] = Array(BARS / 2).fill(0);
    const bars = heard.map(() => spring(0));
    const stop = link.onVoice((message) => {
      heard.unshift(message.state === "listening" ? message.level : 0);
      heard.pop();
    });
    let last = performance.now();
    let frame = 0;
    const draw = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      ctx.clearRect(0, 0, METER_W, METER_H);
      bars.forEach((bar, i) => {
        step(bar, heard[i]!, FOLLOW, dt);
        const h = Math.max(1, Math.min(1, bar.x) * METER_H);
        ctx.fillStyle = i < 2 ? "#ff9f1c" : `rgba(232, 236, 239, ${(0.95 - i * 0.035).toFixed(3)})`;
        for (const side of [-1, 1]) ctx.fillRect(METER_W / 2 + side * (i * 4 + 2) - 0.75, (METER_H - h) / 2, 1.5, h);
      });
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => {
      stop();
      cancelAnimationFrame(frame);
    };
  }, []);
  return <canvas ref={canvas} aria-hidden="true" style={{ width: METER_W, height: METER_H }} />;
}

/** A short bright segment patrols the line until the answer arrives. */
function Sweep() {
  const bar = useRef<HTMLElement>(null);
  useEffect(() => {
    let frame = 0;
    const start = performance.now();
    const draw = (now: number) => {
      const t = ((now - start) / 1300) * Math.PI;
      bar.current!.style.transform = `translate3d(${(-Math.cos(t) * 50 + 50) * 4}%, 0, 0)`;
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, []);
  return <div className="sweep" aria-hidden="true"><i ref={bar} /></div>;
}
