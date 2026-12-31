/** Three.js scene for the system core. Holds no behaviour: it draws a CoreFrame. */

import * as THREE from "three";
import {
  flatVertex, floorFragment, lensFragment, pointFragment, pointVertex, ringFragment, wireFragment, wireVertex,
} from "./shaders";

export interface CoreFrame {
  /** 0 nested rings, 1 pulled apart. */
  open: number;
  /** 0 asleep, 1 a hand is present. */
  energy: number;
  /** 0 hidden, 1 fully drawn. */
  reveal: number;
  /** 0 clean, 1 full chromatic and scanline break-up. */
  glitch: number;
  /** One value per layer, 0..1, in LAYERS order. */
  loads: number[];
  yaw: number;
  pitch: number;
  spin: number;
  time: number;
  hot: number;
  lock: number;
  /** Hand position over the canvas, -1..1, and how strongly it attracts. */
  pointer: { x: number; y: number; pull: number };
}

/** From the innermost ring out, and from the top down when open. */
export const LAYERS = [
  { id: "cpu", radius: 1.02, ticks: 120 },
  { id: "gpu", radius: 1.28, ticks: 144 },
  { id: "memory", radius: 1.54, ticks: 180 },
  { id: "network", radius: 1.8, ticks: 216 },
] as const;

const SPREAD = 0.82;
const HALF_VIEW = 2.25;
const POINTS = 2600;
const FOV = 24;

export class CoreScene {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 50);
  private readonly tilt = new THREE.Group();
  private readonly turn = new THREE.Group();
  private readonly nucleus = new THREE.Group();
  private readonly layers: THREE.Mesh<THREE.PlaneGeometry, THREE.ShaderMaterial>[] = [];
  private readonly lens: THREE.Mesh<THREE.PlaneGeometry, THREE.ShaderMaterial>;
  private readonly floor: THREE.Mesh<THREE.PlaneGeometry, THREE.ShaderMaterial>;
  private readonly points: THREE.Points<THREE.BufferGeometry, THREE.ShaderMaterial>;
  private readonly wire: THREE.LineSegments<THREE.BufferGeometry, THREE.ShaderMaterial>;
  private readonly scratch = new THREE.Vector3();
  private size = 1;

  constructor(canvas: HTMLCanvasElement) {
    this.renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
    this.renderer.setClearColor(0x000000, 0);
    this.camera.position.z = HALF_VIEW / Math.tan(THREE.MathUtils.degToRad(FOV / 2));

    this.lens = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), material(flatVertex, lensFragment, {}));
    this.floor = new THREE.Mesh(new THREE.PlaneGeometry(5.6, 5.6), material(flatVertex, floorFragment, {}));
    this.floor.rotation.x = -Math.PI / 2;

    for (const layer of LAYERS) {
      const mesh = new THREE.Mesh(
        new THREE.PlaneGeometry(layer.radius * 2 + 0.4, layer.radius * 2 + 0.4),
        material(flatVertex, ringFragment, {
          uRadius: layer.radius, uTicks: layer.ticks, uLoad: 0, uSpin: 0, uGlitch: 0, uHot: 0,
        }),
      );
      mesh.rotation.x = -Math.PI / 2;
      this.layers.push(mesh);
      this.turn.add(mesh);
    }

    this.points = new THREE.Points(
      fibonacciSphere(POINTS, 0.62),
      material(pointVertex, pointFragment, { uTime: 0, uLoad: 0, uPixel: 1, uLock: 0, uPointer: new THREE.Vector3() }),
    );
    this.wire = new THREE.LineSegments(
      new THREE.WireframeGeometry(new THREE.IcosahedronGeometry(0.76, 2)),
      material(wireVertex, wireFragment, { uGlitch: 0 }),
    );
    this.nucleus.add(this.wire, this.points);
    this.turn.add(this.nucleus);
    this.tilt.add(this.floor, this.turn);
    this.scene.add(this.lens, this.tilt);

    // Everything is transparent and overlapping, so draw order is set by hand.
    [this.floor, this.lens, ...this.layers, this.wire, this.points].forEach((object, i) => (object.renderOrder = i));
  }

  resize(size: number): void {
    this.size = size;
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.setSize(size, size, false);
  }

  render(f: CoreFrame): void {
    this.tilt.rotation.set(f.pitch, 0, -0.1);
    this.turn.rotation.y = f.yaw;
    this.floor.position.y = -0.75 - 0.85 * f.open;
    this.nucleus.rotation.y = f.spin * 1.5;
    this.nucleus.scale.setScalar(1 - 0.2 * f.open);
    this.lens.scale.setScalar(0.94 * (1 - 0.2 * f.open));

    this.layers.forEach((mesh, i) => {
      mesh.position.y = (1.5 - i) * SPREAD * f.open;
      const u = mesh.material.uniforms;
      u.uLoad!.value = f.loads[i] ?? 0;
      u.uSpin!.value = (i % 2 ? -1 : 1) * f.spin * 0.12;
      u.uGlitch!.value = f.glitch;
      u.uHot!.value = f.hot;
    });

    const p = this.points.material.uniforms;
    p.uTime!.value = f.time;
    p.uLoad!.value = f.loads[0] ?? 0;
    p.uPixel!.value = (this.size / 720) * 1.35 * this.renderer.getPixelRatio();
    p.uLock!.value = f.lock;
    (p.uPointer!.value as THREE.Vector3).set(f.pointer.x, f.pointer.y, f.pointer.pull);
    this.wire.material.uniforms.uGlitch!.value = f.glitch;

    for (const object of [this.lens, this.floor, ...this.layers, this.points, this.wire]) {
      object.material.uniforms.uReveal!.value = f.reveal;
      object.material.uniforms.uEnergy!.value = f.energy;
    }
    this.renderer.render(this.scene, this.camera);
  }

  /** Right-hand edge of a ring in canvas pixels, where its label attaches. */
  anchor(layer: number, open: number): { x: number; y: number } {
    const v = this.scratch.set(LAYERS[layer]!.radius + 0.12, (1.5 - layer) * SPREAD * open, 0);
    this.tilt.localToWorld(v).project(this.camera);
    return { x: ((v.x + 1) / 2) * this.size, y: ((1 - v.y) / 2) * this.size };
  }

  dispose(): void {
    for (const object of [this.lens, this.floor, ...this.layers, this.points, this.wire]) {
      object.geometry.dispose();
      object.material.dispose();
    }
    this.renderer.dispose();
  }
}

function material(vertexShader: string, fragmentShader: string, own: Record<string, unknown>): THREE.ShaderMaterial {
  const uniforms: Record<string, THREE.IUniform> = { uReveal: { value: 0 }, uEnergy: { value: 0 } };
  for (const [name, value] of Object.entries(own)) uniforms[name] = { value };
  return new THREE.ShaderMaterial({
    vertexShader, fragmentShader, uniforms,
    transparent: true, depthTest: false, depthWrite: false, side: THREE.DoubleSide,
  });
}

/** Evenly spaced points on a sphere, each with a fixed random brightness. */
function fibonacciSphere(count: number, radius: number): THREE.BufferGeometry {
  const positions = new Float32Array(count * 3);
  const seeds = new Float32Array(count);
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < count; i++) {
    const y = 1 - (2 * (i + 0.5)) / count;
    const ring = Math.sqrt(1 - y * y);
    positions.set([Math.cos(golden * i) * ring * radius, y * radius, Math.sin(golden * i) * ring * radius], i * 3);
    seeds[i] = Math.abs((Math.sin(i * 78.233) * 43758.5453) % 1);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("aSeed", new THREE.BufferAttribute(seeds, 1));
  return geometry;
}
