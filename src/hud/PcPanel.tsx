import type { PcMessage } from "../lib/protocol";
import { Chip, Dial, useCommands } from "./controls";
import { Panel } from "./Panel";

const ICONS = {
  previous: "M4 3v10 M13 3L6 8l7 5z",
  play: "M2.5 3l6 5-6 5z M11 3v10 M14 3v10",
  next: "M12 3v10 M3 3l7 5-7 5z",
};
const NAMES = { previous: "Previous track", play: "Play or pause", next: "Next track" };

export function PcPanel({ pc, online }: { pc: PcMessage | null; online: boolean }) {
  const { fault, send } = useCommands();
  return (
    <Panel id="pc" title="This PC" order={3} place={(w) => [innerWidth - w - 24, 24]}>
      <div className="stack" data-stale={!online}>
        <div className="sound">
          {pc?.volume != null ? (
            <Dial label="Volume" value={pc.volume} dim={pc.muted} onChange={(v) => send("pc", "volume", v)} />
          ) : (
            <p className="dim">{pc ? "No sound output" : "Waiting for the sidecar"}</p>
          )}
          <div className="transport">
            <div className="chips even">
              {(["previous", "play", "next"] as const).map((key) => (
                <button key={key} type="button" data-air className="chip" aria-label={NAMES[key]} onClick={() => send("pc", "media", key)}>
                  <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d={ICONS[key]} /></svg>
                </button>
              ))}
            </div>
            <Chip label={pc?.muted ? "Unmute" : "Mute"} active={!!pc?.muted} disabled={pc?.volume == null} onClick={() => send("pc", "muted", !pc?.muted)} />
          </div>
        </div>
        {!!pc?.apps.length && (
          <div className="chips" role="group" aria-label="Apps">
            {pc.apps.map((name) => <Chip key={name} label={name} onClick={() => send("pc", "launch", name)} />)}
          </div>
        )}
        {fault && <p className="fault" role="alert">{fault}</p>}
      </div>
    </Panel>
  );
}
