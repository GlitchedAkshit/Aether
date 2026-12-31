import "@fontsource-variable/jetbrains-mono";
import "@fontsource-variable/space-grotesk";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { sound } from "./lib/audio";
import { command } from "./lib/command";
import { hud } from "./lib/hud";
import { link } from "./lib/link";
import { native, onHotkey, onMouseLeft, setHotkey } from "./lib/shell";
import { stage } from "./lib/stage";
import "./styles.css";

// In a browser there is no desktop behind the HUD, so give it a dark backdrop.
document.documentElement.dataset.shell = native ? "native" : "browser";

stage.onCue = (cue, x) => {
  if (!command.listening) sound.play(cue, (x / innerWidth) * 2 - 1);
};
link.onHands((message) => {
  stage.setHands(message?.hands.filter((h) => h.raised) ?? []);
  if (message) stage.setSwipe(message.swipe.n, message.swipe.to);
  else stage.forgetSwipes();
});
link.onVoice((message) => command.heard(message.heard));

// The hotkey is set in devices.json, so it can change while the HUD runs.
let hotkey: string | undefined;
link.subscribe(() => {
  const wanted = link.snapshot().assistant?.hotkey;
  if (wanted === undefined || wanted === hotkey) return;
  hotkey = wanted;
  setHotkey(wanted).catch((error) => command.notify(`${error}. Set "hotkey" in devices.json to change it.`));
});
onHotkey((down) => command.hotkey(down));
hud.start();
link.connect();

// Every button press ticks, whether it came from the mouse or a pinch.
addEventListener("click", (e) => {
  const button = (e.target as Element).closest("button");
  if (!button || command.listening) return;
  const box = button.getBoundingClientRect();
  sound.play("toggle", ((box.x + box.width / 2) / innerWidth) * 2 - 1);
});
addEventListener("pointermove", (e) => stage.mouseMove(e.clientX, e.clientY));
addEventListener("pointerup", () => stage.mouseUp());
addEventListener("pointercancel", () => stage.mouseLeft());
addEventListener("blur", () => {
  stage.mouseLeft();
  command.blurred();
});
addEventListener("resize", stage.resized);
addEventListener("contextmenu", (e) => e.preventDefault());
document.documentElement.addEventListener("pointerleave", () => stage.mouseLeft());
onMouseLeft(stage.mouseLeft);

// No StrictMode: its double mount would register every panel twice in dev.
createRoot(document.getElementById("root")!).render(<App />);
