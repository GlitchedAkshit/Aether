/** Bridge to the Tauri window. Every call is a no-op in a plain browser. */

import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

export interface Region {
  x: number;
  y: number;
  w: number;
  h: number;
}

export const native = isTauri();

const call = (command: string, args?: Record<string, unknown>) => {
  if (native) invoke(command, args).catch((error) => console.error(`${command} failed`, error));
};

/** Areas that should catch the mouse. Everywhere else clicks pass through. */
export const setRegions = (regions: Region[]) => call("set_regions", { regions });

/** Hold the whole window interactive while a hand is carrying something. */
export const setCapture = (active: boolean) => call("set_capture", { active });

/** Register the global hotkey. Rejects with a readable reason if another app has it. */
export const setHotkey = (keys: string): Promise<void> => (native ? invoke("set_hotkey", { keys }) : Promise.resolve());

/** The HUD normally never takes the keyboard from your work. These borrow and return it. */
export const takeFocus = () => call("take_focus");
export const giveFocus = () => call("give_focus");

export function onHotkey(handler: (down: boolean) => void): void {
  if (native) listen<boolean>("hotkey", (e) => handler(e.payload)).catch((error) => console.error("listen failed", error));
}

export const quit = () => call("quit");

/** Fires when the mouse leaves the HUD. A click-through window gets no DOM event for it. */
export function onMouseLeft(handler: () => void): void {
  if (native) listen("mouse-left", handler).catch((error) => console.error("listen failed", error));
}
