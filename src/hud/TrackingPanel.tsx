import { useEffect, useRef } from "react";
import { link, SIDECAR } from "../lib/link";
import type { Hand, SourceStatus } from "../lib/protocol";
import { Panel } from "./Panel";

const W = 232;
const H = 174;
const INK = "232, 236, 239";
const ACCENT = "#ff9f1c";

const BONES: [number, number][] = [
  [0, 1], [1, 2], [2, 3], [3, 4],
  [0, 5], [5, 6], [6, 7], [7, 8],
  [5, 9], [9, 10], [10, 11], [11, 12],
  [9, 13], [13, 14], [14, 15], [15, 16],
  [13, 17], [17, 18], [18, 19], [19, 20], [0, 17],
];

/** Wireframe of what the tracker sees. No camera image is ever sent to the HUD. */
function drawHand(ctx: CanvasRenderingContext2D, hand: Hand): void {
  ctx.globalAlpha = hand.raised ? 1 : 0.35;
  const at = (i: number) => {
    const [x, y, z] = hand.pts[i]!;
    return { x: x * W, y: y * H, z };
  };
  for (const [a, b] of BONES) {
    const p = at(a);
    const q = at(b);
    // Nearer joints draw brighter, which makes the pose readable without shading.
    const alpha = Math.min(0.95, Math.max(0.25, 0.55 - (p.z + q.z) * 2.5));
    ctx.strokeStyle = `rgba(${INK}, ${alpha})`;
    ctx.beginPath();
    ctx.moveTo(p.x, p.y);
    ctx.lineTo(q.x, q.y);
    ctx.stroke();
  }
  ctx.fillStyle = `rgb(${INK})`;
  for (const i of [4, 8, 12, 16, 20]) ctx.fillRect(at(i).x - 1, at(i).y - 1, 2, 2);

  if (!hand.raised) return;

  // The palm point that steers the reticle.
  const x = hand.anchor[0] * W;
  const y = hand.anchor[1] * H;
  ctx.strokeStyle = `rgb(${INK})`;
  ctx.beginPath();
  ctx.moveTo(x - 5, y);
  ctx.lineTo(x + 5, y);
  ctx.moveTo(x, y - 5);
  ctx.lineTo(x, y + 5);
  ctx.stroke();

  if (hand.pinch) {
    const thumb = at(4);
    const index = at(8);
    ctx.strokeStyle = ACCENT;
    ctx.beginPath();
    ctx.arc((thumb.x + index.x) / 2, (thumb.y + index.y) / 2, 6, 0, Math.PI * 2);
    ctx.stroke();
  }
}

const poseName = (h: Hand) => (h.pinch ? "Pinch" : h.pose === "palm" ? "Open palm" : h.pose === "fist" ? "Fist" : "Relaxed");

interface Props {
  source: SourceStatus | null;
  online: boolean;
  handCount: number;
}

export function TrackingPanel({ source, online, handCount }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const ratios = useRef<HTMLSpanElement>(null);
  const poses = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const el = canvas.current!;
    const ctx = el.getContext("2d")!;
    let hands: Hand[] = [];
    let queued = 0;

    const draw = () => {
      queued = 0;
      const scale = devicePixelRatio;
      if (el.width !== Math.round(W * scale)) {
        el.width = Math.round(W * scale);
        el.height = Math.round(H * scale);
      }
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.lineWidth = 1;
      hands.forEach((hand) => drawHand(ctx, hand));
      ratios.current!.textContent = hands.map((h) => `${h.id} ${h.ratio.toFixed(2)}`).join("  ") || "--";
      poses.current!.textContent = hands.filter((h) => h.raised).map(poseName).join(", ") || "--";
    };
    draw();
    let drawnAt = 0;
    const stop = link.onHands((message) => {
      const next = message?.hands ?? [];
      const now = performance.now();
      // Full rate only for a hand in control. An empty view needs no redraw, and
      // a resting hand needs few, so the HUD costs little while you work.
      if (next.length === hands.length && !next.some((h) => h.raised) && (!next.length || now - drawnAt < 200)) return;
      drawnAt = now;
      hands = next;
      queued ||= requestAnimationFrame(draw);
    });
    return () => {
      stop();
      cancelAnimationFrame(queued);
    };
  }, []);

  const live = source?.state === "live";
  let notice = "";
  if (!online) notice = `Waiting for the sidecar on ${SIDECAR}`;
  else if (source?.state === "error") notice = source.detail;
  else if (!live) notice = "Starting the camera and hand model";
  else if (handCount === 0) notice = "Raise a hand into view";

  return (
    <Panel id="tracking" title="Hand tracking" note={live ? source.detail : undefined} order={0} place={() => [24, 24]}>
      <div className="viewport">
        <canvas ref={canvas} style={{ width: W, height: H }} />
        {notice && <p>{notice}</p>}
      </div>
      <dl className="facts">
        <dt>{source?.kind === "simulated" ? "Simulated" : "Camera"}</dt>
        <dd className="mono">{live ? `${source.fps.toFixed(0)} fps` : "--"}</dd>
        <dt>Inference</dt>
        <dd className="mono">{live && source.kind === "camera" ? `${source.infer_ms.toFixed(0)} ms` : "--"}</dd>
        <dt>Pinch ratio</dt>
        <dd className="mono"><span ref={ratios} /></dd>
        <dt>Gesture</dt>
        <dd><span ref={poses} /></dd>
      </dl>
    </Panel>
  );
}
