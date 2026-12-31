import { gigabytes, percent, rate } from "../lib/format";
import type { History } from "../lib/link";
import type { TelemetryMessage } from "../lib/protocol";
import { Panel } from "./Panel";
import { Trace } from "./Trace";

interface Props {
  telemetry: TelemetryMessage | null;
  history: History;
  online: boolean;
}

export function TelemetryPanel({ telemetry: t, history, online }: Props) {
  return (
    <Panel id="telemetry" title="System" note={t?.host} order={1} place={(w) => [innerWidth - w - 24, 24]}>
      <div className="traces" data-stale={!online}>
        <Trace label="CPU" values={history.cpu} max={100} format={percent} detail={t ? `${t.cpu.threads} threads` : ""} />
        <Trace
          label="GPU"
          values={t?.gpu ? history.gpu : []}
          max={100}
          format={percent}
          detail={t ? (t.gpu ? `${t.gpu.temp_c}°C  ${gigabytes(t.gpu.vram_used, t.gpu.vram_total)}` : "no NVIDIA GPU") : ""}
        />
        <Trace
          label="Memory"
          values={history.ram}
          max={100}
          format={percent}
          detail={t ? gigabytes(t.ram.used, t.ram.total) : ""}
        />
        <Trace label="Down" values={history.down} format={rate} detail={t?.net.interface ?? ""} />
        <Trace label="Up" values={history.up} format={rate} detail={t?.net.address ?? ""} />
      </div>
    </Panel>
  );
}
