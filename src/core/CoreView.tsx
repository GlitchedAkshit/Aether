import { useEffect, useRef } from "react";
import { link } from "../lib/link";
import type { TelemetryMessage } from "../lib/protocol";
import { gigabytes, percent, rate } from "../lib/format";
import { stage } from "../lib/stage";
import { Core } from "./core";
import { CoreScene, LAYERS } from "./scene";

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

function readings(t: TelemetryMessage | null): Record<(typeof LAYERS)[number]["id"], [string, string, string]> {
  return {
    cpu: ["CPU", t ? percent(t.cpu.load) : "--", t ? `${t.cpu.threads} threads` : ""],
    gpu: ["GPU", t?.gpu ? percent(t.gpu.load) : "--", t?.gpu ? `${t.gpu.temp_c}°C` : ""],
    memory: ["Memory", t ? percent(t.ram.load) : "--", t ? gigabytes(t.ram.used, t.ram.total) : ""],
    network: ["Network", t ? rate(t.net.down_bps + t.net.up_bps) : "--", t?.net.interface ?? ""],
  };
}

/** The 3D system core, with crisp HTML labels that appear when it is pulled open. */
export function CoreView({ shown, telemetry }: { shown: boolean; telemetry: TelemetryMessage | null }) {
  const root = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const core = useRef<Core>(null);

  useEffect(() => {
    const el = root.current!;
    const labels = [...el.querySelectorAll<HTMLElement>(".callout")];
    let scene: CoreScene;
    try {
      scene = new CoreScene(canvas.current!);
    } catch (error) {
      console.error("WebGL is unavailable, so the 3D core is off", error);
      el.hidden = true;
      return;
    }

    let column = 0;
    let labelled = false;
    const instance = new Core(
      scene,
      (points, open, reveal) => {
        const visible = open > 0.3 && reveal > 0;
        if (!visible && !labelled) return;
        labelled = visible;
        points.forEach((p, i) => {
          const label = labels[i]!;
          // Each layer's label follows its ring out, one shortly after another.
          const k = clamp01((open - 0.3 - i * 0.08) / 0.35) * reveal;
          label.style.opacity = k.toFixed(3);
          label.style.transform = `translate3d(${p.x.toFixed(1)}px, ${p.y.toFixed(1)}px, 0)`;
          label.style.setProperty("--reach", `${Math.max(0, (column - p.x) * k).toFixed(1)}px`);
        });
      },
      stage.cue,
    );
    core.current = instance;

    const fit = () => {
      const size = Math.round(Math.min(innerHeight * 0.84, innerWidth * 0.5, 760));
      const x = Math.round((innerWidth - size) / 2);
      const y = Math.round((innerHeight - size) / 2);
      column = size * 0.96;
      Object.assign(el.style, { left: `${x}px`, top: `${y}px`, width: `${size}px`, height: `${size}px` });
      instance.resize(x, y, size);
      stage.nudge();
    };
    fit();
    addEventListener("resize", fit);
    const remove = stage.addActor(instance);
    return () => {
      remove();
      removeEventListener("resize", fit);
      instance.dispose();
    };
  }, []);

  useEffect(() => {
    core.current?.show(shown);
    stage.nudge();
  }, [shown]);

  useEffect(
    () =>
      link.subscribe(() => {
        const t = link.snapshot().telemetry;
        if (!t) return;
        core.current?.setTelemetry(t);
        stage.nudge();
      }),
    [],
  );

  const values = readings(telemetry);
  return (
    <div ref={root} className="core" aria-hidden="true">
      <canvas ref={canvas} />
      {LAYERS.map(({ id }) => (
        <div key={id} className="callout">
          <i />
          <div>
            <span>{values[id][0]}</span>
            <strong className="mono">{values[id][1]}</strong>
            <span className="mono dim">{values[id][2]}</span>
          </div>
        </div>
      ))}
    </div>
  );
}
