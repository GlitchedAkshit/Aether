/** What the HUD is showing: the workspace, the menu, and whether it is hidden. */

import { sound } from "./audio";
import { stage } from "./stage";

export type WorkspaceId = "system" | "room" | "focus";

export interface Workspace {
  id: WorkspaceId;
  name: string;
  /** Short name for buttons. */
  tab: string;
  centre: "core" | "network" | null;
  panels: readonly string[];
}

export const WORKSPACES: readonly Workspace[] = [
  { id: "system", name: "System Core", tab: "System", centre: "core", panels: ["tracking", "telemetry"] },
  { id: "room", name: "Room and LAN", tab: "Room", centre: "network", panels: ["room", "pc"] },
  { id: "focus", name: "Media and Focus", tab: "Focus", centre: null, panels: ["pc"] },
];

export interface HudState {
  workspace: Workspace;
  /** The core or map can be cleared out of the way without leaving the workspace. */
  centreOn: boolean;
  collapsed: boolean;
  /** Where the radial menu is open, in CSS pixels. */
  menu: { x: number; y: number } | null;
  soundOn: boolean;
  /** Counts workspace changes, so the title can show for each one. */
  changes: number;
  /** The side the current workspace arrived from: 1 is the right. */
  from: 1 | -1;
}

const stored = (key: string) => localStorage.getItem(`aether.${key}`);
const store = (key: string, value: string) => localStorage.setItem(`aether.${key}`, value);

class Hud {
  private state: HudState = {
    workspace: WORKSPACES.find((w) => w.id === stored("workspace")) ?? WORKSPACES[0]!,
    centreOn: true,
    collapsed: false,
    menu: null,
    soundOn: stored("sound") !== "0",
    changes: 0,
    from: 1,
  };
  private readonly watchers = new Set<() => void>();

  subscribe = (watcher: () => void) => {
    this.watchers.add(watcher);
    return () => void this.watchers.delete(watcher);
  };
  snapshot = () => this.state;

  start(): void {
    sound.setEnabled(this.state.soundOn);
    stage.onGesture = (act, x, y) => {
      if (act === "menu") this.openMenu(x, y);
      else if (act === "close") this.closeMenu();
      else this.setCollapsed(act === "hide");
    };
    stage.onSwipe = (to) => this.swipe(to);
    stage.setContext({ collapsed: false, menu: false });
    stage.setPanels(this.state.workspace.panels);
  }

  setWorkspace(id: WorkspaceId, from?: "left" | "right"): void {
    const { workspace, collapsed } = this.state;
    const next = WORKSPACES.find((w) => w.id === id)!;
    if (collapsed) this.setCollapsed(false);
    if (next === workspace) return this.update({ centreOn: true, menu: null });
    const ahead = WORKSPACES.indexOf(next) > WORKSPACES.indexOf(workspace);
    store("workspace", id);
    const side = (from ? from === "right" : ahead) ? 1 : -1;
    this.update({ workspace: next, centreOn: true, menu: null, changes: this.state.changes + 1, from: side });
    stage.setPanels(next.panels, side);
    stage.cue("swipe", innerWidth / 2);
  }

  /** Swiping left brings in the workspace on the right, as on a phone. */
  swipe(to: "left" | "right"): void {
    const { workspace, collapsed, menu } = this.state;
    if (collapsed) return;
    if (menu) return this.closeMenu();
    const n = WORKSPACES.length;
    const next = WORKSPACES[(WORKSPACES.indexOf(workspace) + (to === "left" ? 1 : n - 1)) % n]!;
    this.setWorkspace(next.id, to === "left" ? "right" : "left");
  }

  toggleCentre(): void {
    this.update({ centreOn: !this.state.centreOn });
  }

  setCollapsed(collapsed: boolean): void {
    if (collapsed === this.state.collapsed) return;
    this.update({ collapsed, menu: null });
    stage.setPanels(collapsed ? [] : this.state.workspace.panels, collapsed ? "corner" : 0);
    stage.cue(collapsed ? "close" : "open", 24);
  }

  openMenu(x: number, y: number): void {
    this.update({ menu: { x, y } });
    stage.cue("open", x);
  }

  closeMenu(): void {
    if (!this.state.menu) return;
    stage.cue("close", this.state.menu.x);
    this.update({ menu: null });
  }

  setSound(on: boolean): void {
    store("sound", on ? "1" : "0");
    sound.setEnabled(on);
    this.update({ soundOn: on });
  }

  private update(patch: Partial<HudState>): void {
    this.state = { ...this.state, ...patch };
    stage.setContext({ collapsed: this.state.collapsed, menu: !!this.state.menu });
    this.watchers.forEach((watcher) => watcher());
    stage.nudge();
  }
}

export const hud = new Hud();
