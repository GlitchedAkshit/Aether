import { useLayoutEffect, useRef, useSyncExternalStore } from "react";
import { CoreView } from "./core/CoreView";
import { CommandBar } from "./hud/CommandBar";
import { PcPanel } from "./hud/PcPanel";
import { RadialMenu } from "./hud/RadialMenu";
import { Reticle } from "./hud/Reticle";
import { RoomPanel } from "./hud/RoomPanel";
import { StatusBar } from "./hud/StatusBar";
import { TelemetryPanel } from "./hud/TelemetryPanel";
import { TrackingPanel } from "./hud/TrackingPanel";
import { WorkspaceTitle } from "./hud/WorkspaceTitle";
import { hud } from "./lib/hud";
import { link } from "./lib/link";
import { stage } from "./lib/stage";
import { MapView } from "./map/MapView";

export function App() {
  const state = useSyncExternalStore(link.subscribe, link.snapshot);
  const view = useSyncExternalStore(hud.subscribe, hud.snapshot);
  const landing = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => stage.addLanding(landing.current!), []);

  const centre = view.collapsed || !view.centreOn ? null : view.workspace.centre;
  return (
    <>
      <CoreView shown={centre === "core"} telemetry={state.telemetry} />
      <MapView shown={centre === "network"} lan={state.lan} room={state.room} />
      <div ref={landing} className="landing" aria-hidden="true" />
      <TrackingPanel source={state.source} online={state.online} handCount={state.handCount} />
      <TelemetryPanel telemetry={state.telemetry} history={state.history} online={state.online} />
      <RoomPanel room={state.room} online={state.online} />
      <PcPanel pc={state.pc} online={state.online} />
      <WorkspaceTitle view={view} />
      <StatusBar state={state} view={view} />
      <CommandBar assistant={state.assistant} />
      <RadialMenu view={view} handCount={state.handCount} />
      <Reticle id="L" />
      <Reticle id="R" />
    </>
  );
}
