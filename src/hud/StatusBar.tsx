import { useLayoutEffect, useRef } from "react";
import { command } from "../lib/command";
import { hud, WORKSPACES, type HudState } from "../lib/hud";
import type { LinkState } from "../lib/link";
import { useReveal } from "../lib/reveal";
import { quit } from "../lib/shell";
import { stage } from "../lib/stage";
import { useDrag } from "./controls";

/** The bar in the corner. With the HUD hidden it folds down to a small status pill. */
export function StatusBar({ state, view }: { state: LinkState; view: HudState }) {
  const root = useRef<HTMLElement>(null);
  const fold = useRef<HTMLDivElement>(null);
  const tools = useRef<HTMLDivElement>(null);
  const ask = useRef<HTMLButtonElement>(null);
  const { collapsed, workspace, soundOn } = view;

  useLayoutEffect(() => stage.addFixed("status", root.current!), []);
  useReveal(!collapsed, 17, (k) => {
    fold.current!.style.width = k === 1 ? "auto" : `${(tools.current!.offsetWidth * k).toFixed(1)}px`;
  });
  // A pinch cannot type, so holding one here talks instead. The mouse clicks to type.
  useDrag(ask, {
    start: (_x, _y, air) => air && command.beginTalk(),
    move: () => {},
    end: (air) => air && void command.endTalk(),
  });

  const { online, source, handCount } = state;
  const tracking = !online || !source ? "offline" : source.state === "live" ? "tracking" : source.state;

  return (
    <footer ref={root} className="status">
      <button type="button" className="lead" aria-expanded={!collapsed} title={collapsed ? "Show the HUD" : "Hide the HUD"} onClick={() => hud.setCollapsed(!collapsed)}>
        <strong>AETHER</strong>
        <span className="mono count" data-active={handCount > 0}>
          {tracking === "tracking" ? `${handCount} ${handCount === 1 ? "hand" : "hands"}` : tracking}
        </span>
      </button>
      <div ref={fold} className="fold" inert={collapsed}>
        <div ref={tools} className="tools">
          {WORKSPACES.map((w) => (
            <button
              key={w.id} type="button" data-air aria-pressed={w === workspace}
              // Pressing the one you are in clears the middle of the screen.
              onClick={() => (w === workspace && w.centre ? hud.toggleCentre() : hud.setWorkspace(w.id))}
            >
              {w.tab}
            </button>
          ))}
          <button ref={ask} type="button" data-air="drag" onClick={() => command.openTyping()}>Ask</button>
          <button type="button" data-air onClick={() => hud.setSound(!soundOn)}>{soundOn ? "Mute" : "Unmute"}</button>
          <button type="button" data-air onClick={() => hud.setCollapsed(true)}>Hide</button>
          <button type="button" onClick={quit}>Quit</button>
        </div>
      </div>
    </footer>
  );
}
