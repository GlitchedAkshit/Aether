/** GLSL for the system core. All output is straight alpha over a clear canvas, so
 * the desktop shows through and no full-screen bloom pass is needed: the glow is
 * worked out per line, which also keeps edges sharp. */

const INK = "vec3(0.910, 0.925, 0.937)";
const ACCENT = "vec3(1.0, 0.624, 0.110)";
const VOID = "vec3(0.024, 0.031, 0.039)";

export const flatVertex = /* glsl */ `
  varying vec2 vPos;
  void main() {
    vPos = position.xy;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

/** One gauge: hairline track, turning tick scale, load arc and an amber marker. */
export const ringFragment = /* glsl */ `
  uniform float uRadius, uLoad, uTicks, uSpin, uEnergy, uGlitch, uReveal, uHot;
  varying vec2 vPos;
  const float TAU = 6.28318530718;
  const float SPAN = 0.75;

  float band(float d, float halfWidth, float aa) {
    return 1.0 - smoothstep(halfWidth, halfWidth + aa * 1.4, abs(d));
  }

  // x: neutral ink, y: accent.
  vec2 ring(float r, float turn, float aaR, float aaT) {
    float d = r - uRadius;
    float inSpan = step(turn, SPAN);
    float dash = step(0.5, fract(turn * 96.0));
    float track = band(d, 0.0024, aaR) * mix(0.20 * dash, 0.42, inSpan);

    float scale = fract(turn + uSpin) * uTicks;
    float index = floor(scale + 0.5);
    float across = (scale - index) / uTicks * TAU * r;
    float tall = mix(0.030, 0.066, step(mod(index, 6.0), 0.5));
    float ticks = band(across, 0.0022, aaT)
      * smoothstep(0.036 - aaR, 0.036, d) * (1.0 - smoothstep(0.036 + tall, 0.036 + tall + aaR, d)) * 0.5;

    float end = uLoad * SPAN;
    float filled = step(turn, end);
    float arc = band(d, 0.011 + 0.005 * uHot, aaR) * filled;
    float glow = exp(-abs(d) * 24.0) * 0.20 * filled * uEnergy;

    float marker = band((turn - end) * TAU * r, 0.008, aaT) * band(d, 0.062, aaR);
    return vec2(max(max(track, ticks), arc) + glow, marker);
  }

  void main() {
    float r = length(vPos);
    if (abs(r - uRadius) > 0.18) discard;
    float turn = fract(atan(vPos.y, vPos.x) / TAU + 0.125);
    // Pixel footprint along and across the ring. Taken from the position, not the
    // angle, so there is no seam where the angle wraps.
    vec2 radial = vPos / r;
    vec2 tangent = vec2(-radial.y, radial.x);
    vec2 dx = dFdx(vPos), dy = dFdy(vPos);
    float aaR = abs(dot(dx, radial)) + abs(dot(dy, radial));
    float aaT = abs(dot(dx, tangent)) + abs(dot(dy, tangent));

    vec2 mid = ring(r, turn, aaR, aaT);
    vec3 ink = vec3(mid.x);
    if (uGlitch > 0.01) {
      float split = 0.035 * uGlitch;
      ink.r = ring(r - split, turn, aaR, aaT).x;
      ink.b = ring(r + split, turn, aaR, aaT).x;
    }
    float cover = max(ink.r, max(ink.g, ink.b));
    vec3 color = mix(${INK} * ink / max(cover, 1e-4), ${ACCENT}, mid.y);
    float alpha = min(1.0, max(cover, mid.y));

    alpha *= 1.0 - 0.6 * uGlitch * step(0.5, fract(gl_FragCoord.y / 4.0));
    alpha *= mix(0.45, 1.0, uEnergy);

    // Smoked glass under the scale, so pale lines stay readable over a white
    // window. On a dark desktop it all but disappears.
    float d = r - uRadius;
    float glass = smoothstep(-0.075 - aaR, -0.075, d) * (1.0 - smoothstep(0.125, 0.125 + aaR, d));
    glass *= mix(0.44, 0.66, uEnergy);

    float total = alpha + glass * (1.0 - alpha);
    color = (color * alpha + ${VOID} * glass * (1.0 - alpha)) / max(total, 1e-4);
    gl_FragColor = vec4(color, total * (1.0 - smoothstep(uReveal * 1.1 - 0.1, uReveal * 1.1, turn)));
  }
`;

/** Nucleus: a sphere of points that ripples with CPU load and swells to meet a hand. */
export const pointVertex = /* glsl */ `
  uniform float uTime, uLoad, uPixel, uEnergy, uReveal, uLock;
  uniform vec3 uPointer;
  attribute float aSeed;
  varying float vAlpha, vAccent;
  void main() {
    vec3 n = normalize(position);
    float t = uTime * 0.4;
    float flow = sin(n.x * 3.1 + t + 1.4 * sin(n.y * 2.7 - t * 1.3)) * sin(n.z * 3.7 - t * 0.8 + n.y * 2.0);
    float radius = mix(0.35, 1.0, uReveal) * (1.0 + flow * (0.03 + 0.14 * uLoad));
    vec4 view = modelViewMatrix * vec4(position * radius, 1.0);
    vec3 normal = normalize(normalMatrix * n);

    vec4 clip = projectionMatrix * view;
    float near = distance(clip.xy / clip.w, uPointer.xy);
    float pull = uPointer.z * exp(-near * near * 22.0) * smoothstep(-0.2, 0.6, normal.z);
    view.xyz += normal * pull * 0.17;
    gl_Position = projectionMatrix * view;

    float facing = normal.z * 0.5 + 0.5;
    vAlpha = mix(0.05, 0.92, facing * facing) * (0.5 + 0.5 * aSeed) * mix(0.45, 1.0, uEnergy) * uReveal;
    vAccent = clamp(pull * 1.6, 0.0, 1.0) * uLock;
    gl_PointSize = uPixel * (1.0 + 1.1 * facing + 1.6 * pull);
  }
`;

export const pointFragment = /* glsl */ `
  varying float vAlpha, vAccent;
  void main() {
    float dot = 1.0 - smoothstep(0.32, 0.5, length(gl_PointCoord - 0.5));
    gl_FragColor = vec4(mix(${INK}, ${ACCENT}, vAccent), dot * vAlpha);
  }
`;

/** Geodesic cage. Lines at the back fade, so it reads as a solid. */
export const wireVertex = /* glsl */ `
  varying float vFacing;
  void main() {
    vFacing = normalize(normalMatrix * normalize(position)).z * 0.5 + 0.5;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

export const wireFragment = /* glsl */ `
  uniform float uEnergy, uReveal, uGlitch;
  varying float vFacing;
  void main() {
    float scan = 1.0 - 0.7 * uGlitch * step(0.5, fract(gl_FragCoord.y / 4.0));
    gl_FragColor = vec4(${INK}, mix(0.03, 0.26, vFacing * vFacing) * mix(0.5, 1.0, uEnergy) * uReveal * scan);
  }
`;

/** Smoked-glass lens behind the nucleus: a hard edge and a hairline rim, no blur. */
export const lensFragment = /* glsl */ `
  uniform float uReveal, uEnergy;
  varying vec2 vPos;
  void main() {
    float r = length(vPos);
    float aa = fwidth(r);
    float edge = mix(0.4, 0.96, uReveal);
    float disc = 1.0 - smoothstep(edge, edge + aa, r);
    float rim = 1.0 - smoothstep(aa * 0.4, aa * 1.6, abs(r - edge + aa));
    vec3 color = mix(${VOID}, ${INK}, rim * 0.34);
    gl_FragColor = vec4(color, disc * mix(0.50, 0.72, uEnergy) * uReveal);
  }
`;

/** Floor lattice under the core: the only thing that says "this has depth". */
export const floorFragment = /* glsl */ `
  uniform float uReveal, uEnergy;
  varying vec2 vPos;
  void main() {
    float r = length(vPos);
    vec2 cell = vPos / 0.22;
    vec2 off = (fract(cell + 0.5) - 0.5) * 0.22;
    vec2 aa = fwidth(vPos);
    float dot = 1.0 - smoothstep(0.7, 1.6, length(off / max(aa, vec2(0.004))));
    float front = uReveal * 2.9;
    float wave = exp(-pow((r - front) * 5.0, 2.0)) * (1.0 - uReveal);
    float fade = (1.0 - smoothstep(0.9, 2.6, r)) * step(r, front);
    gl_FragColor = vec4(${INK}, dot * (fade * 0.34 + wave) * mix(0.4, 1.0, uEnergy));
  }
`;
