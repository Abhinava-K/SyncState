import React, { useEffect, useRef } from 'react';
import type { CSSProperties } from 'react';

export interface GradientWavesProps {
  horizonColor?: string;
  waveColor?: string;
  crestColor?: string;
  speed?: number;
  amplitude?: number;
  relief?: number;
  lightAngle?: number;
  mouseInteraction?: boolean;
  swellOnClick?: boolean;
  className?: string;
  style?: CSSProperties;
}

const VERT = `
attribute vec2 aPos;
void main() {
  gl_Position = vec4(aPos, 0.0, 1.0);
}
`;

const FRAG = `
uniform vec2 uResolution;
uniform float uTime;
uniform vec3 uHorizonColor;
uniform vec3 uWaveColor;
uniform vec3 uCrestColor;
uniform vec3 uBgColor;
uniform float uAmplitude;
uniform float uRelief;
uniform float uLightAngle;
uniform vec2 uMouse;
uniform float uMouseActive;
uniform vec2 uSwellPos;
uniform float uSwellTime;

float hash12(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

float noise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  float a = hash12(i);
  float b = hash12(i + vec2(1.0, 0.0));
  float c = hash12(i + vec2(0.0, 1.0));
  float d = hash12(i + vec2(1.0, 1.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float waveHeight(vec2 p, float t) {
  float h = 0.0;
  // Rolling satin wave layers
  h += sin(p.x * 1.15 + p.y * 0.85 + t * 1.1) * 0.45;
  h += sin(p.x * -0.75 + p.y * 1.35 + t * 0.85) * 0.32;
  h += cos(p.x * 1.9 + p.y * -0.6 - t * 0.7) * 0.18;

  // Smooth organic domain-warped undulation
  vec2 q = vec2(
    noise(p * 0.55 + vec2(t * 0.18, -t * 0.12)),
    noise(p * 0.55 + vec2(-t * 0.14, t * 0.21) + 5.2)
  );
  h += (noise(p * 0.85 + q * 1.6 + vec2(0.0, t * 0.22)) - 0.5) * 1.15;

  // Click swell ripple
  if (uSwellTime > 0.0 && uSwellTime < 2.2) {
    float dist = length(p - uSwellPos);
    float ring = sin(dist * 3.8 - uSwellTime * 7.5);
    float env = exp(-dist * 0.45) * exp(-uSwellTime * 1.6);
    h += ring * env * 0.9;
  }

  return h * uAmplitude * 0.28;
}

void main() {
  vec2 uv = gl_FragCoord.xy / uResolution.xy;
  float aspect = uResolution.x / max(uResolution.y, 1.0);

  // Horizon line sits at ~70% height, rolling waves fill the lower canvas
  float horizon = 0.70;
  float dy = horizon - uv.y;

  if (dy <= -0.02) {
    float g = (hash12(gl_FragCoord.xy + fract(uTime) * 100.0) - 0.5) * (5.0 / 255.0);
    gl_FragColor = vec4(clamp(uBgColor + g, 0.0, 1.0), 1.0);
    return;
  }

  float depth = 1.0 / max(dy + 0.08, 0.04);
  vec2 world = vec2((uv.x - 0.5) * aspect * depth * 1.35, depth * 1.15);

  float eps = 0.045;
  float hC = waveHeight(world, uTime);
  float hX = waveHeight(world + vec2(eps, 0.0), uTime);
  float hZ = waveHeight(world + vec2(0.0, eps), uTime);

  vec3 N = normalize(vec3((hC - hX) * uRelief / eps, 1.35, (hC - hZ) * uRelief / eps));
  vec3 V = normalize(vec3((uv.x - 0.5) * -0.5, 0.55, 0.85));

  // Base light direction from lightAngle + strong cursor follow
  float rad = radians(uLightAngle);
  vec2 cursorShift = (uMouse - 0.5) * vec2(2.8, 1.8) * uMouseActive;
  vec3 L = normalize(vec3(cos(rad) * 0.7 + cursorShift.x, 0.55 + cursorShift.y * 0.6, sin(rad) * 0.7));
  vec3 H = normalize(L + V);

  // Satin wrap diffuse + broad specular
  float diff = clamp(dot(N, L) * 0.54 + 0.46, 0.0, 1.0);
  float spec = pow(max(dot(N, H), 0.0), 10.0) * 0.72;

  // Cursor-following radial spotlight across the waves
  vec2 spotDelta = (uv - uMouse) * vec2(aspect, 1.0);
  float spot = exp(-dot(spotDelta, spotDelta) * 5.0) * uMouseActive;
  float spotHighlight = spot * (0.35 + 0.65 * max(dot(N, normalize(vec3(-spotDelta.x, 0.6, -spotDelta.y))), 0.0));

  float crest = smoothstep(0.15, 0.85, diff + spec * 0.55 + spotHighlight * 0.4);

  // Color blend: deep horizon -> main orange wave -> lit crest
  vec3 col = mix(uHorizonColor * 0.45, uWaveColor, smoothstep(0.08, 0.76, diff + spotHighlight * 0.35));
  col = mix(col, uCrestColor, spec * 0.68 + pow(crest, 2.8) * 0.28 + spotHighlight * 0.32);

  // Atmospheric horizon haze fading cleanly into background
  float haze = smoothstep(0.0, 0.34, dy);
  col = mix(uBgColor, col, haze);

  // Subtle bottom vignette for grounded contrast
  float bottomFade = smoothstep(0.0, 0.14, uv.y);
  col *= 0.82 + 0.18 * bottomFade;

  // Fine satin film grain
  float grain = (hash12(gl_FragCoord.xy + fract(uTime) * 60.0) - 0.5) * (10.0 / 255.0);
  col = clamp(col + grain, 0.0, 1.0);

  gl_FragColor = vec4(col, 1.0);
}
`;

function hexToLinearRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '').trim();
  const full =
    clean.length === 3
      ? clean
          .split('')
          .map((c) => c + c)
          .join('')
      : clean;
  const n = parseInt(full.slice(0, 6), 16);
  if (Number.isNaN(n)) return [0, 0, 0];
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

export const GradientWaves: React.FC<GradientWavesProps> = ({
  horizonColor = '#7A1C05',
  waveColor = '#FF4D22',
  crestColor = '#FFD4C2',
  speed = 0.4,
  amplitude = 2.5,
  relief = 1,
  lightAngle = 120,
  mouseInteraction = true,
  swellOnClick = true,
  className = '',
  style,
}) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const propsRef = useRef({
    horizonColor,
    waveColor,
    crestColor,
    speed,
    amplitude,
    relief,
    lightAngle,
    mouseInteraction,
    swellOnClick,
  });
  propsRef.current = {
    horizonColor,
    waveColor,
    crestColor,
    speed,
    amplitude,
    relief,
    lightAngle,
    mouseInteraction,
    swellOnClick,
  };

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const gl = (canvas.getContext('webgl', { alpha: false, antialias: false }) ||
      canvas.getContext('experimental-webgl')) as WebGLRenderingContext | null;
    if (!gl) return;

    const compile = (type: number, src: string) => {
      const s = gl.createShader(type);
      if (!s) return null;
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
        console.error('GradientWaves shader error:', gl.getShaderInfoLog(s));
        gl.deleteShader(s);
        return null;
      }
      return s;
    };

    const hp = gl.getShaderPrecisionFormat(gl.FRAGMENT_SHADER, gl.HIGH_FLOAT);
    const prelude = `precision ${hp && hp.precision > 0 ? 'highp' : 'mediump'} float;\n`;
    const vs = compile(gl.VERTEX_SHADER, VERT);
    const fs = compile(gl.FRAGMENT_SHADER, prelude + FRAG);
    if (!vs || !fs) return;

    const prog = gl.createProgram();
    if (!prog) return;
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, 'aPos');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    gl.useProgram(prog);

    const uni = {
      uResolution: gl.getUniformLocation(prog, 'uResolution'),
      uTime: gl.getUniformLocation(prog, 'uTime'),
      uHorizonColor: gl.getUniformLocation(prog, 'uHorizonColor'),
      uWaveColor: gl.getUniformLocation(prog, 'uWaveColor'),
      uCrestColor: gl.getUniformLocation(prog, 'uCrestColor'),
      uBgColor: gl.getUniformLocation(prog, 'uBgColor'),
      uAmplitude: gl.getUniformLocation(prog, 'uAmplitude'),
      uRelief: gl.getUniformLocation(prog, 'uRelief'),
      uLightAngle: gl.getUniformLocation(prog, 'uLightAngle'),
      uMouse: gl.getUniformLocation(prog, 'uMouse'),
      uMouseActive: gl.getUniformLocation(prog, 'uMouseActive'),
      uSwellPos: gl.getUniformLocation(prog, 'uSwellPos'),
      uSwellTime: gl.getUniformLocation(prog, 'uSwellTime'),
    };

    let disposed = false;
    let raf = 0;
    let lastNow = performance.now();
    let simTime = 0;
    const mouse = { tx: 0.5, ty: 0.5, x: 0.5, y: 0.5, active: 0 };
    const swell = { x: 0, y: 0, elapsed: 99 };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.round(rect.width * dpr));
      const h = Math.max(1, Math.round(rect.height * dpr));
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
        gl.viewport(0, 0, w, h);
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      if (!propsRef.current.mouseInteraction) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      mouse.tx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      mouse.ty = Math.max(0, Math.min(1, 1 - (e.clientY - rect.top) / rect.height));
      mouse.active = 1;
    };

    const onPointerDown = (e: PointerEvent) => {
      if (!propsRef.current.swellOnClick) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const u = (e.clientX - rect.left) / rect.width;
      const v = 1 - (e.clientY - rect.top) / rect.height;
      const aspect = rect.width / rect.height;
      const dy = Math.max(0.70 - v + 0.08, 0.08);
      const depth = 1.0 / dy;
      swell.x = (u - 0.5) * aspect * depth * 1.35;
      swell.y = depth * 1.15;
      swell.elapsed = 0;
    };

    window.addEventListener('pointermove', onPointerMove, { passive: true });
    window.addEventListener('pointerdown', onPointerDown, { passive: true });
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null;
    if (ro) ro.observe(canvas);
    resize();

    const loop = (now: number) => {
      if (disposed) return;
      raf = requestAnimationFrame(loop);
      const dt = Math.min((now - lastNow) / 1000, 0.1);
      lastNow = now;

      const p = propsRef.current;
      simTime += dt * p.speed;
      swell.elapsed += dt;

      const ease = 1 - Math.exp(-dt * 9.0);
      mouse.x += (mouse.tx - mouse.x) * ease;
      mouse.y += (mouse.ty - mouse.y) * ease;

      resize();

      const hCol = hexToLinearRgb(p.horizonColor);
      const wCol = hexToLinearRgb(p.waveColor);
      const cCol = hexToLinearRgb(p.crestColor);
      const bgCol = hexToLinearRgb('#09090B');

      gl.uniform2f(uni.uResolution, canvas.width, canvas.height);
      gl.uniform1f(uni.uTime, simTime);
      gl.uniform3f(uni.uHorizonColor, hCol[0], hCol[1], hCol[2]);
      gl.uniform3f(uni.uWaveColor, wCol[0], wCol[1], wCol[2]);
      gl.uniform3f(uni.uCrestColor, cCol[0], cCol[1], cCol[2]);
      gl.uniform3f(uni.uBgColor, bgCol[0], bgCol[1], bgCol[2]);
      gl.uniform1f(uni.uAmplitude, p.amplitude);
      gl.uniform1f(uni.uRelief, p.relief);
      gl.uniform1f(uni.uLightAngle, p.lightAngle);
      gl.uniform2f(uni.uMouse, mouse.x, mouse.y);
      gl.uniform1f(uni.uMouseActive, p.mouseInteraction ? mouse.active : 0);
      gl.uniform2f(uni.uSwellPos, swell.x, swell.y);
      gl.uniform1f(uni.uSwellTime, swell.elapsed);

      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };

    raf = requestAnimationFrame(loop);

    return () => {
      disposed = true;
      cancelAnimationFrame(raf);
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerdown', onPointerDown);
      if (ro) ro.disconnect();
      if (buf) gl.deleteBuffer(buf);
      if (prog) gl.deleteProgram(prog);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className={className}
      style={{
        position: 'absolute',
        inset: 0,
        width: '100%',
        height: '100%',
        display: 'block',
        ...style,
      }}
    />
  );
};

export default GradientWaves;
