import { useEffect, useLayoutEffect, useRef } from "react";
import { command } from "../lib/command";
import { hud, WORKSPACES, type HudState } from "../lib/hud";
import { useReveal } from "../lib/reveal";
import { stage } from "../lib/stage";
import { useDrag } from "./controls";

const INNER = 46;
const OUTER = 134;
const HALF = OUTER + 6;
const EDGE = 12;
/** With no hand in view, the menu puts itself away. */
const IDLE_MS = 5000;

const at = (degrees: number, r: number) => {
  const a = (degrees * Math.PI) / 180;
  return [HALF + Math.cos(a) * r, HALF + Math.sin(a) * r] as const;
};
const path = (points: string) => points.replace(/-?\d+\.\d+/g, (n) => Number(n).toFixed(2));
const wedge = (middle: number) => {
  const [a, b] = [middle - 30, middle + 30];
  return path(`M${at(a, INNER)}A${INNER} ${INNER} 0 0 1 ${at(b, INNER)}L${at(b, OUTER)}A${OUTER} ${OUTER} 0 0 0 ${at(a, OUTER)}Z`);
};
const SPOKES = path([-60, 0, 60, 120, 180, 240].map((a) => `M${at(a, INNER)}L${at(a, OUTER)}`).join(""));

const place = (middle: number) => {
  const [x, y] = at(middle, (INNER + OUTER) / 2 + 2);
  return { clip: { clipPath: `path("${wedge(middle)}")` }, label: { left: x, top: y } };
};
/** Places along the top, actions along the bottom. */
const TOP = [-150, -90, -30].map(place);
const [SOUND, TALK, HIDE] = [30, 90, 150].map(place) as [ReturnType<typeof place>, ReturnType<typeof place>, ReturnType<typeof place>];

const clamp = (v: number, extent: number) => Math.min(extent - HALF - EDGE, Math.max(HALF + EDGE, v));

/** Opens around your hand when you hold an open palm. Move to a slice and pinch. */
export function RadialMenu({ view, handCount }: { view: HudState; handCount: number }) {
  const root = useRef<HTMLDivElement>(null);
  const centre = useRef({ x: 0, y: 0 });
  const { menu } = view;
  if (menu) centre.current = { x: clamp(menu.x, innerWidth), y: clamp(menu.y, innerHeight) };

  const shown = useReveal(!!menu, 20, (k) => {
    const el = root.current;
    if (!el) return;
    el.style.opacity = Math.min(1, k * 1.4).toFixed(3);
    el.style.transform = `translate(-50%, -50%) rotate(${((k - 1) * 14).toFixed(2)}deg) scale(${(0.72 + 0.28 * k).toFixed(4)})`;
    el.style.setProperty("--pulse", (1 - k).toFixed(3));
  });
  useEffect(() => {
    if (!menu || handCount > 0) return;
    const timer = setTimeout(() => hud.closeMenu(), IDLE_MS);
    return () => clearTimeout(timer);
  }, [menu, handCount]);

  if (!shown) return null;
  return (
    <div ref={root} className="radial" inert={!menu} role="menu" aria-label="AETHER menu" style={{ left: centre.current.x, top: centre.current.y, width: HALF * 2, height: HALF * 2 }}>
      <Slices view={view} />
      <svg width={HALF * 2} height={HALF * 2} aria-hidden="true">
        <circle cx={HALF} cy={HALF} r={INNER} />
        <circle cx={HALF} cy={HALF} r={OUTER} />
        <path d={SPOKES} />
      </svg>
    </div>
  );
}

function Slices({ view }: { view: HudState }) {
  const area = useRef<HTMLDivElement>(null);
  const talk = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => stage.addFixed("menu", area.current!), []);
  useDrag(talk, {
    start: () => command.beginTalk(),
    move: () => {},
    end: () => {
      void command.endTalk();
      hud.closeMenu();
    },
  });
  return (
    <div ref={area} className="slices">
      {WORKSPACES.map((w, i) => (
        <button key={w.id} type="button" role="menuitem" data-air style={TOP[i]!.clip} data-current={w === view.workspace} onClick={() => hud.setWorkspace(w.id)}>
          <span style={TOP[i]!.label}>{w.tab}</span>
        </button>
      ))}
      <button type="button" role="menuitem" data-air style={SOUND.clip} onClick={() => { hud.setSound(!view.soundOn); hud.closeMenu(); }}>
        <span style={SOUND.label}>{view.soundOn ? "Mute" : "Unmute"}</span>
      </button>
      <button ref={talk} type="button" role="menuitem" data-air="drag" style={TALK.clip}>
        <span style={TALK.label}>Hold<br />to talk</span>
      </button>
      <button type="button" role="menuitem" data-air style={HIDE.clip} onClick={() => hud.setCollapsed(true)}>
        <span style={HIDE.label}>Hide</span>
      </button>
    </div>
  );
}
