// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// The see-through laptop of the Dashboard and the Device page: loqsmith/gui/hologram.py and
// device_view.py, drawn on a canvas instead of with Qt.

import { C, accentOf, calm, clamp, col, fill, glow, lighter, mix, poly, round, stroke, surface,
  watch, wide, write } from "./look.js";
import { drawIcon } from "./icons.js";

const RAD = Math.PI / 180;
const { glass: GLASS, steel: STEEL } = C;

// ---- the laptop in centimetres: x to the right, y to the back, z up --------------------------
const WIDE = 36, DEEP = 26.5, THICK = 2.1;
const HINGE = 23.4, TILT = 17 * RAD, LID = 23.6;
const FLOOR = -3;
const CHIPS = { cpu: [10.4, 17], gpu: [23.2, 14.6] };
const KEYS_AT = [1.7, 21.7, 32.6, 11.6];
const TOUCHPAD = [9.8, 1.5, 21.6, 8.6];
const LABELS = { cpu: "CPU", gpu: "GPU", gpu_w: "GPU power", battery: "Battery" };

const onLid = (across, up, back = 0) => [across,
  HINGE + up * Math.sin(TILT) + back * Math.cos(TILT),
  THICK + up * Math.cos(TILT) - back * Math.sin(TILT)];

const OUTLINE = [[-4, -3.4, -2.6], [WIDE + 4, -3.4, -2.6], [WIDE + 4, DEEP + 3, -2.6],
  [-4, DEEP + 3, -2.6], onLid(0, LID + 0.65), onLid(WIDE, LID + 0.65)];

/** The LOQ's own key layout: name -> left, front, right, back in cm. */
const KEYS = (() => {
  const pad = 14.6, fs = Array.from({ length: 12 }, (_, i) => [`F${i + 1}`, 0.9]);
  const rows = [
    [0, 0, 0.72, [["Esc", 1], ...fs, ["Ins", 0.9], ["PrtSc", 0.9], ["Del", 0.9]]],
    [0, pad, 0.72, ["Home", "End", "PgUp", "PgDn"]],
    [0.8, 0, 1, ["`", ..."1234567890", "-", "=", ["Backspace", 1.5]]],
    [0.8, pad, 1, ["Num", "n/", "n*", "n-"]],
    [1.8, 0, 1, [["Tab", 1.4], ..."QWERTYUIOP", "[", "]", ["\\", 1.1]]],
    [1.8, pad, 1, ["n7", "n8", "n9"]],
    [2.8, 0, 1, [["Caps", 1.65], ..."ASDFGHJKL", ";", "'", ["Enter", 1.85]]],
    [2.8, pad, 1, ["n4", "n5", "n6"]],
    [3.8, 0, 1, [["Shift", 2.15], ..."ZXCVBNM", ",", ".", "/", ["Shift right", 2.35]]],
    [3.8, pad, 1, ["n1", "n2", "n3"]],
    [4.8, 0, 1, [["Ctrl", 1.25], "Fn", "Win", "Alt", ["Space", 5.25], "Alt right", "Ctrl right"]],
    [4.8, pad, 1, [["n0", 2], "n."]],
    [1.8, pad + 3, 2, ["n+"]], [3.8, pad + 3, 2, ["n Enter"]],
    [5, 12.5, 1, ["Up"]], [6, 11.5, 1, ["Left", "Down", "Right"]],
  ];
  const [left, back, width, depth] = KEYS_AT;
  const ux = width / 18.6, uy = depth / 7, gap = 0.13, keys = {};
  for (const [y, start, height, names] of rows) {
    let x = start;
    for (const item of names) {
      const [name, w] = Array.isArray(item) ? item : [item, 1];
      keys[name] = [left + (x + gap) * ux, back - (y + height - gap) * uy,
        left + (x + w - gap) * ux, back - (y + gap) * uy];
      x += w;
    }
  }
  return keys;
})();

/** Looks at the laptop from the front right, a little from above, as large as fits in box. */
function camera(x, y, w, h) {
  const a = 34 * RAD, b = 35 * RAD, far = 165;
  const c = Math.cos(a), s = Math.sin(a), cp = Math.cos(b), sp = Math.sin(b);
  let scale = 1, ox = 0, oy = 0;
  const cam = (px, py, pz = 0) => {
    const dx = px - 18, dy = py - 12.5, dz = pz - 5.5;
    const across = dx * c + dy * s, away = dy * c - dx * s;
    const up = away * sp + dz * cp, depth = away * cp - dz * sp;
    const k = scale * far / (far + depth);
    return [ox + across * k, oy - up * k];
  };
  const seen = OUTLINE.map((p) => cam(...p));
  const xs = seen.map((p) => p[0]), ys = seen.map((p) => p[1]);
  const [l, r, t, d] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  scale = Math.min(w / (r - l), h / (d - t));
  ox = x + w / 2 - scale * (l + r) / 2;
  oy = y + h / 2 - scale * (t + d) / 2;
  cam.scale = scale;
  cam.stroke = scale / 13;
  return cam;
}

/** Where the laptop and its rings go in a picture of this size. */
function place(w, h) {
  let r, cam, spots;
  if (w / h < 1.7) {
    r = Math.min(w * 0.098, h * 0.15);
    cam = camera(w * 0.17, h * 0.09, w * 0.66, h * 0.80);
    spots = [[0.165, 0.245], [0.845, 0.325], [0.175, 0.80], [0.840, 0.835]];
  } else {
    r = Math.min(h * 0.15, w * 0.07);
    cam = camera(w * 0.205, h * 0.035, w * 0.60, h * 0.93);
    spots = [[0.150, 0.290], [0.865, 0.375], [0.165, 0.785], [0.850, 0.825]];
  }
  const sizes = [[1, 1], [1, 1], [1.10, 0.56], [1, 0.56]], rings = {};
  Object.keys(LABELS).forEach((key, i) => {
    rings[key] = { x: w * spots[i][0], y: h * spots[i][1], r: r * sizes[i][0], flat: sizes[i][1] };
  });
  return { cam, rings };
}

// ---- readings ------------------------------------------------------------------------------

function readings(st) {
  const s = st.sensors, out = {};
  for (const key of ["cpu", "gpu"]) {
    const t = s[`${key}_temp_c`];
    out[key] = t ? { text: `${Math.round(t)}°`, part: Math.min(1, t / 100) } : { text: "–" };
  }
  out.gpu_w = s.gpu_w == null ? { text: "idle" }
    : { text: `${Math.round(s.gpu_w)} W`, part: Math.min(1, s.gpu_w / s.gpu_limit) };
  out.battery = { text: `${Math.round(st.battery.percent)}%`, part: st.battery.percent / 100 };
  return out;
}

/** How high the hot air is drawn, in cm: nothing up to 45 °C, most from 90 °C. */
const heat = (t) => (t == null || t <= 45 ? 0 : 3 + 14 * Math.min(1, (t - 45) / 45));

/** The mode's colour up to 58 °C, then more and more orange up to 90 °C. */
function chipColor(accent, t) {
  const x = clamp(((t || 0) - 58) / 32, 0, 1);
  return mix(accent, "#ff7a45", x * x * (3 - 2 * x));
}

// ---- drawing: small parts ------------------------------------------------------------------

function corners(x0, y0, x1, y1, r, steps = 5) {
  const points = [];
  for (const [cx, cy, start] of [[x1 - r, y0 + r, -90], [x1 - r, y1 - r, 0], [x0 + r, y1 - r, 90],
    [x0 + r, y0 + r, 180]]) {
    for (let i = 0; i <= steps; i++) {
      const a = (start + 90 * i / steps) * RAD;
      points.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]);
    }
  }
  return points;
}

const shape = (cam, points, closed = true) => poly(points.map((p) => cam(...p)), closed);
const flat = (cam, x0, y0, x1, y1, r, z) => shape(cam,
  corners(x0, y0, x1, y1, r).map(([x, y]) => [x, y, z]));

function join(...paths) {
  const all = new Path2D();
  paths.forEach((p) => all.addPath(p));
  return all;
}

function dot(g, [x, y], rx, ry, style) {
  g.beginPath();
  g.ellipse(x, y, rx, ry, 0, 0, 2 * Math.PI);
  g.fillStyle = style;
  g.fill();
}

function line(g, path, color, alpha, width, shine = 0) {
  if (shine) {
    for (const part of [1, 0.55]) stroke(g, path, col(color, shine * (1.2 - part)), 6 * width * part);
  }
  stroke(g, path, col(color, alpha), width);
}

/** A lit edge of glass: wide soft light, narrow bright light, a white core. */
function edge(g, path, k) {
  for (const [width, alpha, color] of [[13, 0.05, GLASS], [7, 0.10, GLASS], [3.2, 0.30, GLASS],
    [1.25, 0.95, "#c9f0fb"]]) stroke(g, path, col(color, alpha), width * k);
}

/** A round pool of light that fades out softly. */
function glowAt(g, [x, y], rx, ry, color, alpha) {
  g.save();
  g.globalCompositeOperation = "lighter";
  g.translate(x, y);
  g.scale(1, ry / rx);
  const light = g.createRadialGradient(0, 0, 0, 0, 0, rx);
  for (let i = 0; i < 9; i++) {
    light.addColorStop(i / 8, col(color, alpha * (Math.cos(i / 8 * Math.PI) + 1) / 2));
  }
  dot(g, [0, 0], rx, rx, light);
  g.restore();
}

function gradient(g, [x0, y0], [x1, y1], stops) {
  const out = g.createLinearGradient(x0, y0, x1, y1);
  for (const [at, color, alpha] of stops) out.addColorStop(at, col(color, alpha));
  return out;
}

/** Maps a flat w x h picture onto four corners, with perspective. */
function onto(w, h, [[x0, y0], [x1, y1], [x2, y2], [x3, y3]]) {
  const dx1 = x1 - x2, dx2 = x3 - x2, sx = x0 - x1 + x2 - x3;
  const dy1 = y1 - y2, dy2 = y3 - y2, sy = y0 - y1 + y2 - y3, det = dx1 * dy2 - dx2 * dy1;
  const p = (sx * dy2 - dx2 * sy) / det, q = (dx1 * sy - sx * dy1) / det;
  const map = (u, v) => {
    const a = u / w, b = v / h, k = p * a + q * b + 1;
    return [((x1 - x0 + p * x1) * a + (x3 - x0 + q * x3) * b + x0) / k,
      ((y1 - y0 + p * y1) * a + (y3 - y0 + q * y3) * b + y0) / k];
  };
  /** For letters and icons, which a canvas can only slant: right around this point. */
  map.slant = (g, u, v) => {
    const [px, py] = map(u, v), [ax, ay] = map(u + 1, v), [bx, by] = map(u, v + 1);
    const [a, b, c, d] = [ax - px, ay - py, bx - px, by - py];
    g.transform(a, b, c, d, px - a * u - c * v, py - b * u - d * v);
  };
  return map;
}

const cubic = (p, a, b, q, n = 26) => Array.from({ length: n + 1 }, (_, i) => {
  const t = i / n, s = 1 - t;
  return [0, 1].map((k) => s ** 3 * p[k] + 3 * s * s * t * a[k] + 3 * s * t * t * b[k] + t ** 3 * q[k]);
});
const quad = (p, a, q, n = 12) => Array.from({ length: n + 1 }, (_, i) => {
  const t = i / n, s = 1 - t;
  return [0, 1].map((k) => s * s * p[k] + 2 * s * t * a[k] + t * t * q[k]);
});

// ---- drawing: the scene --------------------------------------------------------------------

function paintFloor(g, cam, width) {
  const [x, y] = cam(18, 13, FLOOR), light = g.createRadialGradient(x, y, 0, x, y, width * 0.56);
  light.addColorStop(0, col("#3e6b82", 0.60));
  light.addColorStop(0.55, col("#335a6f", 0.30));
  light.addColorStop(1, col("#2a4a5c", 0));
  const grid = new Path2D(), step = 11;
  for (let i = -9; i < 13; i++) {
    for (const [a, b] of [[[i * step, -99], [i * step, 132]], [[-99, i * step], [143, i * step]]]) {
      grid.moveTo(...cam(...a, FLOOR));
      grid.lineTo(...cam(...b, FLOOR));
    }
  }
  stroke(g, grid, light, 0.8);
  for (let i = -9; i < 13; i++) {
    for (let j = -9; j < 13; j++) {
      if (((i * 7 + j * 3) % 4 + 4) % 4 === 0) dot(g, cam(i * step, j * step, FLOOR), 1.7, 1.2, light);
    }
  }
}

const keyShape = (cam, [x0, y0, x1, y1]) => shape(cam, [[x0, y0, THICK], [x1, y0, THICK],
  [x1, y1, THICK], [x0, y1, THICK]]);

/** light: keyboard light from 0 to 1; hz: what the screen shows. */
function paintLaptop(g, cam, light, hz) {
  const k = cam.stroke;
  for (const [z, alpha, shine] of [[-2.6, 0.45, 0], [-1.7, 0.85, 0.10]]) {
    const below = flat(cam, -4, -3.4, WIDE + 4, DEEP + 3, 1.5, z);
    fill(g, below, col("#3b6577", 0.13));
    line(g, below, STEEL, alpha, k, shine);
  }
  paintBody(g, cam, k);
  const keys = join(...Object.values(KEYS).map((key) => keyShape(cam, key)));
  fill(g, keys, col("#0d1a23", 0.55));
  fill(g, keys, col(GLASS, 0.05 + 0.19 * light));
  line(g, keys, GLASS, 0.42 + 0.33 * light, 0.75 * k);
  paintLid(g, cam, k, hz);
}

function paintBody(g, cam, k) {
  const bottom = flat(cam, 0, 0, WIDE, DEEP, 1.4, 0), top = flat(cam, 0, 0, WIDE, DEEP, 1.4, THICK);
  fill(g, join(bottom, top), col("#0b1a24", 0.72));
  fill(g, top, gradient(g, cam(0, 0, THICK), cam(WIDE, DEEP, THICK), [[0, "#8fd6ee", 0.20],
    [0.30, "#3d6f84", 0.07], [0.75, "#3d6f84", 0.06], [1, "#8fd6ee", 0.17]]));
  line(g, bottom, STEEL, 0.65, k);
  edge(g, top, k);
  const openings = new Path2D();
  for (let i = 0; i < 11; i++) {
    const y = 13.6 + i * 0.85;
    openings.moveTo(...cam(WIDE, y, 0.55));
    openings.lineTo(...cam(WIDE, y, 1.55));
  }
  for (const y of [4.6, 7.4]) {
    openings.addPath(shape(cam, [[WIDE, y, 0.7], [WIDE, y + 1.5, 0.7], [WIDE, y + 1.5, 1.3],
      [WIDE, y, 1.3]]));
  }
  line(g, openings, GLASS, 0.5, k);
  const pad = flat(cam, ...TOUCHPAD, 0.5, THICK);
  fill(g, pad, col(GLASS, 0.05));
  line(g, pad, GLASS, 0.55, 0.9 * k);
  const power = new Path2D();
  power.ellipse(...cam(18.2, 22.6, THICK), 5.2 * k, 2.6 * k, 0, 0, 2 * Math.PI);
  line(g, power, GLASS, 0.8, 1.1 * k);
}

function paintLid(g, cam, k, hz) {
  const lid = (points, back = 0) => shape(cam, points.map(([x, y]) => onLid(x, y, back)));
  const soft = corners(0, 0.3, WIDE, LID, 1.2);
  const rim = [[WIDE, 0.3], ...soft.slice(6, 12), [24.5, LID], [23.6, LID + 0.65], [12.4, LID + 0.65],
    [11.5, LID], ...soft.slice(12, 18), [0, 0.3]];
  const behind = lid(rim, 0.55), front = lid(rim);
  fill(g, join(behind, front), col("#0b1821", 0.50));
  const screen = lid(corners(0.75, 1.9, WIDE - 0.75, LID - 0.75, 0.5));
  fill(g, screen, gradient(g, cam(...onLid(0, LID)), cam(...onLid(WIDE, 0)), [[0, "#8fd3ea", 0.20],
    [0.42, "#5a93aa", 0.11], [0.43, "#0c1a24", 0.30], [1, "#6fb4cc", 0.13]]));
  paintScreen(g, cam, k, hz);
  line(g, screen, GLASS, 0.55, 0.9 * k);
  line(g, behind, STEEL, 0.50, 0.9 * k);
  edge(g, front, k);
  for (const x of [4.4, 28.2]) {
    const hinge = shape(cam, [[x, HINGE - 0.7, THICK], [x + 3.6, HINGE - 0.7, THICK],
      onLid(x + 3.6, 1), onLid(x, 1)]);
    fill(g, hinge, col("#10222c", 0.8));
    line(g, hinge, GLASS, 0.75, k);
  }
}

/** A crosshair, a wave and the refresh rate, tilted with the screen. */
function paintScreen(g, cam, k, hz) {
  const map = onto(340, 210, [[0.75, LID - 0.75], [WIDE - 0.75, LID - 0.75], [WIDE - 0.75, 1.9],
    [0.75, 1.9]].map(([x, y]) => cam(...onLid(x, y))));
  const lay = (points, closed) => poly(points.map((p) => map(...p)), closed);
  const ring = (r) => Array.from({ length: 48 }, (_, i) => [170 + r * Math.cos(i * 7.5 * RAD),
    105 + r * Math.sin(i * 7.5 * RAD)]);
  line(g, join(lay([[0, 105], [120, 105]]), lay([[170, 0], [170, 74]]), lay([[170, 136], [170, 210]]),
    lay(ring(22), true), lay(ring(31), true)), GLASS, 0.26, 0.9 * k);
  const wave = [];
  for (let i = 0; i < 13; i++) {
    const s = (i - 6) / 6;
    wave.push(lay(cubic([196, 105 + s * 3], [236, 105 + s * 8], [250, 105 + s * 62],
      [340, 105 + s * 78 + 8 * Math.sin(i)])));
  }
  for (let i = 0; i < 12; i++) {
    const x = 206 + i * 12, e = 1 / (1 + Math.exp(-(x - 262) / 17));
    wave.push(lay(quad([x, 101 - 72 * e], [x + 5, 105], [x, 109 + 74 * e])));
  }
  line(g, join(...wave), GLASS, 0.20, 0.7 * k);
  if (hz) {
    const w = wide(g, hz, 34, 500);
    g.save();
    map.slant(g, 18 + w / 2, 34);
    g.textAlign = "left";
    g.fillStyle = col(GLASS, 0.72);
    g.fillText(hz, 18, 46);
    g.restore();
  }
}

/** Thin conductor lines that leave the laptop on both sides. */
function paintTraces(g, cam, accent) {
  const k = cam.stroke;
  for (const [points, color, alpha] of [
    [[[0, 17, 0], [-6, 17, FLOOR], [-8, 19, FLOOR], [-12, 19, FLOOR]], accent, 0.75],
    [[[0, 19, 0], [-7, 19, FLOOR], [-10, 23, FLOOR]], STEEL, 0.8],
    [[[0, 14, 0], [-8, 14, FLOOR], [-11, 11, FLOOR], [-15, 11, FLOOR]], accent, 0.55],
    [[[WIDE, 9, 0], [47, 9, FLOOR], [52, 14, FLOOR], [60, 14, FLOOR]], STEEL, 0.7],
    [[[WIDE, 7, 0], [48, 7, FLOOR], [55, 0, FLOOR], [62, 0, FLOOR]], STEEL, 0.6]]) {
    line(g, shape(cam, points, false), color, alpha, 1.1 * k, 0.08);
    dot(g, cam(...points.at(-1)), 2.4 * k, 2 * k, col(color, alpha));
  }
}

/** A ring of light that runs over the floor, t from 0 to 1. */
function paintWave(g, cam, accent, t) {
  const r = 12 + 95 * t;
  const ring = shape(cam, Array.from({ length: 72 }, (_, i) => [18 + r * Math.cos(i * 5 * RAD),
    13 + r * Math.sin(i * 5 * RAD), FLOOR]));
  for (const [width, alpha] of [[26, 0.10], [12, 0.20], [2.4, 0.95]]) {
    stroke(g, ring, col(accent, alpha * (1 - t)), width * cam.stroke);
  }
}

function paintChip(g, cam, [x, y], temp, accent) {
  const k = cam.stroke, color = chipColor(accent, temp);
  const warm = clamp(((temp || 30) - 35) / 55, 0, 1);
  glowAt(g, cam(x, y, THICK + 0.3), (50 + 70 * warm) * k, (31 + 42 * warm) * k, color,
    0.30 + 0.45 * warm);
  for (const [r, z, alpha, full] of [[2.9, 0.05, 0.55, 0.10], [2.35, 0.35, 0.95, 0.24],
    [1.45, 0.55, 1, 0.85]]) {
    const layer = flat(cam, x - r, y - r, x + r, y + r, 0.45, THICK + z);
    fill(g, layer, col(color, full * (0.55 + 0.45 * warm)));
    line(g, layer, lighter(color, 118), alpha, 1.2 * k, 0.16 * warm);
  }
  fill(g, flat(cam, x - 1, y - 1, x + 1, y + 1, 0.3, THICK + 0.55),
    col(mix(color, "#ffe0b0", 0.25 + 0.45 * warm), 0.5 + 0.5 * warm));
  const rise = heat(temp);
  if (rise) paintHeat(g, cam, x, y, rise, color);
}

/** Hot air: waves that fade on their way up. */
function paintHeat(g, cam, x, y, rise, color) {
  const waves = new Path2D(), steps = 14;
  for (let i = 0; i < 9; i++) {
    const high = rise * (1 - 0.25 * Math.abs(i - 4) / 4);
    for (let j = 0; j <= steps; j++) {
      const z = high * j / steps, swing = (0.35 + 0.055 * z) * Math.sin(z * 0.55 + i * 0.30);
      const at = cam(x - 1.8 + i * 0.45 + swing + z * 0.16, y + 1.2, THICK + 0.8 + z);
      if (j) waves.lineTo(...at); else waves.moveTo(...at);
    }
  }
  const low = cam(x, y + 1.2, THICK + 0.8), top = cam(x, y + 1.2, THICK + 0.8 + rise);
  stroke(g, waves, gradient(g, low, [low[0], top[1]], [[0, color, 0.95], [0.35, color, 0.70],
    [0.75, color, 0.25], [1, color, 0]]), 1.5 * cam.stroke);
}

/** Part of a circle k times as large as the ring; angles in degrees, counter-clockwise. */
function arc(g, ring, k, start, span, style, width, cap = "round") {
  const path = new Path2D();
  path.ellipse(ring.x, ring.y, ring.r * k, ring.r * ring.flat * k, 0, -start * RAD,
    -(start + span) * RAD, span > 0);
  stroke(g, path, style, width, cap);
}

function spokes(ring, angles, inner, outer) {
  const path = new Path2D();
  for (const a of angles) {
    const x = ring.r * Math.cos(a * RAD), y = ring.r * ring.flat * Math.sin(a * RAD);
    path.moveTo(ring.x + x * inner, ring.y - y * inner);
    path.lineTo(ring.x + x * outer, ring.y - y * outer);
  }
  return path;
}

const range = (from, to, step) => Array.from({ length: Math.ceil((to - from) / step) },
  (_, i) => from + i * step);

/** The part of a gauge that never changes. mirrored: its outer marks are on the right. */
function paintDial(g, ring, mirrored) {
  const u = ring.r / 56, middle = mirrored ? 0 : 180;
  dot(g, [ring.x, ring.y], ring.r * 1.12, ring.r * ring.flat * 1.12, col("#070c12", 0.72));
  arc(g, ring, 1.13, 0, 360, col("#6e8492", 0.55), 1.3 * u);
  arc(g, ring, 1, 0, 360, col("#7f93a0", 0.30), 6.4 * u);
  for (const [start, span, k, width, alpha] of [[100, 60, 1.42, 1.1, 0.55], [170, 62, 1.42, 1.1, 0.55],
    [112, 22, 1.34, 6, 0.32], [232, 26, 1.34, 6, 0.32], [-62, 40, 1.36, 1, 0.40]]) {
    arc(g, ring, k, mirrored ? 180 - start - span : start, span, col("#8fa5b3", alpha), width * u, "butt");
  }
  const fine = col("#8ca0ad", 0.45), plain = col("#8fa5b3", 0.60), cross = col("#8fa5b3", 0.55);
  stroke(g, spokes(ring, range(0, 360, 6).filter((a) => a % 30), 0.80, 0.86), fine, 0.9 * u);
  stroke(g, spokes(ring, range(0, 360, 30), 0.76, 0.86), fine, 0.9 * u);
  stroke(g, spokes(ring, range(middle - 30, middle + 31, 6), 1.22, 1.29), fine, 0.9 * u);
  stroke(g, spokes(ring, [45, 135, 225, 315], 1.13, 1.44), plain, 1.1 * u);
  stroke(g, spokes(ring, [90, 270], 1.15, 1.62), cross, u, "butt", [4 * u, 2 * u]);
  stroke(g, spokes(ring, [middle], 1.45, 1.75), cross, u, "butt", [4 * u, 2 * u]);
}

/** The part that changes: light that fills the ring clockwise from the top, and the text. */
function paintReading(g, ring, label, reading, color) {
  const { x, y, r } = ring, u = r / 56, lying = ring.flat < 1;
  if (reading.part) {
    const span = -360 * Math.min(reading.part, 0.99999);
    for (const [width, alpha] of [[17, 0.07], [12, 0.12], [6.4, 1]]) {
      arc(g, ring, 1, 90, span, col(color, alpha), width * u, "butt");
    }
    arc(g, ring, 1, 90, span, col(lighter(color, 125), 0.55), 1.6 * u, "butt");
  }
  write(g, label, x, y - r * (lying ? 0.41 : 0.50) + r * 0.20,
    { px: r * 0.30, weight: 420, align: "center", room: r * 1.36 });
  write(g, reading.text, x, y - r * (lying ? 0.09 : 0.16) + r * 0.31,
    { px: r * (lying ? 0.48 : 0.58), weight: 650, align: "center", color });
}

/** The line between a ring and what it measures, with a dot at both ends. */
function leader(g, points, color, k) {
  line(g, poly(points), color, 0.95, 1.5 * k, 0.16);
  dot(g, points[0], 3.4 * k, 3.4 * k, color);
  dot(g, points.at(-1), 3 * k, 3 * k, color);
}

/** The point on a ring's edge that faces another point. */
function rimOf(ring, [tx, ty], k = 1.15) {
  const a = Math.atan2((ring.y - ty) / ring.flat, tx - ring.x);
  return [ring.x + ring.r * k * Math.cos(a), ring.y - ring.r * ring.flat * k * Math.sin(a)];
}

// ---- the Dashboard's picture ---------------------------------------------------------------

export class Hologram {
  constructor(canvas) {
    this.canvas = canvas;
    this.layers = {};
    this.wave = null;
    canvas.setAttribute("role", "img");
    canvas.addEventListener("pointermove", (e) => { canvas.title = this.tipAt(e.offsetX, e.offsetY); });
    watch(canvas, () => this.draw());
  }

  update(st) {
    const first = !this.st, accent = accentOf(st.mode_name);
    if (!first && this.st.mode_name !== st.mode_name) {
      this.from = this.now || accentOf(this.st.mode_name);
      if (!calm() && this.canvas.clientWidth) this.move();
    }
    this.st = st;
    this.accent = accent;
    this.readings = readings(st);
    this.canvas.setAttribute("aria-label", "The simulated laptop. " + Object.entries(this.readings)
      .map(([key, r]) => `${LABELS[key]} ${r.text}`).join(", "));
    if (this.wave == null) this.draw();
  }

  move() {
    const start = performance.now(), step = (t) => {
      const x = clamp((t - start) / 450, 0, 1);
      this.wave = 1 - (1 - x) ** 3;
      if (x >= 1) this.wave = null;
      this.draw();
      if (x < 1) requestAnimationFrame(step);
    };
    this.wave = 0;
    requestAnimationFrame(step);
  }

  /** Drawn once for each size, then only copied. */
  layer(name, key, { w, h, r }, paint) {
    const id = [w, h, r, key].join();
    if (this.layers[name]?.id !== id) {
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(w * r);
      canvas.height = Math.round(h * r);
      const g = canvas.getContext("2d");
      g.setTransform(r, 0, 0, r, 0, 0);
      paint(g);
      this.layers[name] = { id, canvas };
    }
    return this.layers[name].canvas;
  }

  draw() {
    if (!this.st || !this.canvas.clientWidth || !this.canvas.clientHeight) return;
    const s = surface(this.canvas), { g, w, h } = s, { cam, rings } = place(w, h);
    const moving = this.wave != null;
    const accent = this.now = moving ? mix(this.from, this.accent, this.wave) : this.accent;
    const put = (...args) => g.drawImage(this.layer(...args), 0, 0, w, h);
    const light = this.st.devices.keyboard_backlight / 2, hz = `${this.st.display.hz} Hz`;
    put("floor", "", s, (q) => paintFloor(q, cam, w));
    if (moving) paintWave(g, cam, accent, this.wave);
    paintTraces(g, cam, accent);
    put("laptop", `${light}${hz}${fontsReady}`, s, (q) => paintLaptop(q, cam, light, hz));
    for (const [key, at] of Object.entries(CHIPS)) {
      paintChip(g, cam, at, this.st.sensors[`${key}_temp_c`], accent);
    }
    this.leaders(g, cam, rings, accent);
    put("dials", "", s, (q) => {
      for (const key in rings) paintDial(q, rings[key], key === "gpu" || key === "battery");
    });
    for (const [key, r] of Object.entries(this.readings)) {
      paintReading(g, rings[key], LABELS[key], r, key === "battery" ? GLASS : accent);
    }
  }

  leaders(g, cam, rings, accent) {
    const k = cam.stroke;
    for (const [key, side, bend, [dx, dy]] of [["cpu", 1, 0.38, [-0.6, 2.2]],
      ["gpu", -1, 0.34, [1.4, 2]]]) {
      const ring = rings[key], [x, y] = CHIPS[key];
      const start = [ring.x + side * ring.r * 1.13, ring.y], end = cam(x + dx, y + dy, THICK + 0.4);
      leader(g, [start, [start[0] + (end[0] - start[0]) * bend, start[1]], end], accent, k);
    }
    const middle = cam(14.5, 5.2, THICK), front = cam(WIDE, 3, 1);
    leader(g, [rimOf(rings.gpu_w, middle, 1.24), middle], accent, k);
    leader(g, [rimOf(rings.battery, front), front], STEEL, k);
  }

  tipAt(x, y) {
    if (!this.st) return "";
    const { rings } = place(this.canvas.clientWidth, this.canvas.clientHeight), s = this.st.sensors;
    const key = Object.keys(rings).find((k) => Math.hypot(x - rings[k].x,
      (y - rings[k].y) / rings[k].flat) <= rings[k].r * 1.13);
    if (key === "battery") {
      return `Battery: ${this.readings.battery.text}, ${this.st.battery.on_ac ? "plugged in" : "on battery"}`;
    }
    if (key === "gpu_w") return `GPU power: ${Math.round(s.gpu_w)} W of at most ${s.gpu_limit} W`;
    if (key) return `${LABELS[key]} temperature: ${Math.round(s[`${key}_temp_c`])} °C`;
    return "A drawing of the laptop. In the app its readings are live; here they are simulated.";
  }
}

let fontsReady = 0;
document.fonts?.ready.then(() => { fontsReady = 1; });

// ---- the Device page's picture -------------------------------------------------------------

const BATTERY = [2.2, 0.9, 33.8, 9.3], INSIDE = 1, CELLS = 4, STOP = 0.8;
const WORDS = { fn_lock: "Fn lock is on", win_key_lock: "Windows key locked",
  touchpad_lock: "Touchpad locked" };
const LEFT = { fn_lock: 0.10, win_key_lock: 0.19, touchpad_lock: 0.86, battery: 0.95 };

export class DeviceView {
  constructor(canvas) {
    this.canvas = canvas;
    canvas.setAttribute("role", "img");
    watch(canvas, () => this.draw());
  }

  update(st) {
    this.st = st;
    const dev = st.devices;
    this.words = {};
    for (const key in WORDS) if (dev[key]) this.words[key] = WORDS[key];
    this.words.battery = `Battery ${Math.round(st.battery.percent)}%`
      + (dev.battery_mode === "conservation" ? ", stops at about 80%" : "");
    this.canvas.setAttribute("aria-label", [`Screen ${st.display.hz} Hz`,
      `Keyboard light ${["off", "low", "high"][dev.keyboard_backlight]}`, ...Object.values(this.words)]
      .join(", "));
    this.draw();
  }

  draw() {
    if (!this.st || !this.canvas.clientWidth || !this.canvas.clientHeight) return;
    const { g, w, h } = surface(this.canvas), dev = this.st.devices;
    const cam = camera(w * 0.05, h * 0.02, w * 0.93, h * 0.90), accent = accentOf(this.st.mode_name);
    const light = dev.keyboard_backlight / 2;
    paintFloor(g, cam, w);
    if (light) {
      const [x, y, across, deep] = KEYS_AT;
      glowAt(g, cam(x + across / 2, y - deep / 2, THICK), 17 * cam.scale, 9 * cam.scale, "#cfeeff",
        0.50 * light);
    }
    paintLaptop(g, cam, light * 1.6, `${this.st.display.hz} Hz`);
    this.battery(g, cam);
    if (dev.fn_lock) this.keys(g, cam, ["Fn", ...range(1, 13, 1).map((i) => `F${i}`)], accent);
    if (dev.win_key_lock) this.keys(g, cam, ["Win"], accent);
    if (dev.touchpad_lock) this.touchpad(g, cam, accent);
    this.labels(g, cam, accent, w, h);
  }

  battery(g, cam) {
    const [left, front, right, back] = BATTERY, k = cam.stroke, across = (right - left) / CELLS;
    const upto = left + (right - left) * this.st.battery.percent / 100;
    for (let i = 0; i < CELLS; i++) {
      const a = left + i * across + 0.25, b = left + (i + 1) * across - 0.25;
      const cell = flat(cam, a, front, b, back, 0.5, INSIDE);
      fill(g, cell, col(GLASS, 0.05));
      line(g, cell, GLASS, 0.55, 0.9 * k);
      if (upto > a) {
        const end = Math.min(b - 0.3, upto);
        fill(g, shape(cam, [[a + 0.3, front + 0.4, INSIDE], [end, front + 0.4, INSIDE],
          [end, back - 0.4, INSIDE], [a + 0.3, back - 0.4, INSIDE]]), col(GLASS, 0.34));
      }
    }
    const bar = (x) => shape(cam, [[x, front - 0.5, INSIDE], [x, back + 0.5, INSIDE]], false);
    line(g, bar(upto), "#e6f8ff", 0.95, 1.8 * k, 0.18);
    if (this.st.devices.battery_mode === "conservation") {
      line(g, bar(left + (right - left) * STOP), C.warn, 0.95, 1.6 * k, 0.18);
    }
  }

  keys(g, cam, names, accent) {
    const keys = join(...names.map((name) => keyShape(cam, KEYS[name])));
    glow(g, keys, accent, 7 * cam.stroke, 1);
    fill(g, keys, col(accent, 0.55));
    line(g, keys, lighter(accent, 130), 1, 1.1 * cam.stroke);
  }

  touchpad(g, cam, accent) {
    const [x0, y0, x1, y1] = TOUCHPAD, k = cam.stroke, pad = flat(cam, ...TOUCHPAD, 0.5, THICK);
    const stripes = new Path2D(), step = 1.1;
    for (let i = 0; i < Math.round((x1 - x0 + y1 - y0) / step); i++) {
      const a = x0 + i * step, lo = Math.max(a - (y1 - y0), x0), hi = Math.min(a, x1);
      stripes.moveTo(...cam(hi, y0 + (a - hi), THICK));
      stripes.lineTo(...cam(lo, y0 + (a - lo), THICK));
    }
    fill(g, pad, col(C.well, 0.75));
    line(g, stripes, accent, 0.42, k);
    line(g, pad, accent, 1, 1.3 * k, 0.20);
    const mx = (x0 + x1) / 2, my = (y0 + y1) / 2, half = 2.2;
    const map = onto(24, 24, [[-1, 1], [1, 1], [1, -1], [-1, -1]].map(([dx, dy]) => cam(mx + dx * half,
      my + dy * half, THICK)));
    g.save();
    map.slant(g, 12, 12);
    fill(g, round(-3, -3, 30, 30, 5), col(C.well, 0.9));
    drawIcon(g, "lock", 1, 1, 22, lighter(accent, 125), 2);
    g.restore();
  }

  /** Where the words go: in the two corners the laptop leaves free. */
  labels(g, cam, accent, w, h) {
    const px = Math.min(14, w / 24), boxes = {};
    for (const [key, words] of Object.entries(this.words)) {
      boxes[key] = { y: Math.min(h * LEFT[key], h - 12), w: Math.min(wide(g, words, px, 500), w * 0.46) + 4 };
    }
    if (boxes.touchpad_lock) boxes.touchpad_lock.y = Math.min(boxes.touchpad_lock.y, boxes.battery.y - 22);
    if (boxes.fn_lock && boxes.win_key_lock) {
      boxes.win_key_lock.y = Math.max(boxes.win_key_lock.y, boxes.fn_lock.y + 22);
    }
    const middle = (name) => { const [a, b, c, d] = KEYS[name]; return cam((a + c) / 2, (b + d) / 2, THICK); };
    const ends = { touchpad_lock: cam(TOUCHPAD[0], TOUCHPAD[1] + 1.6, THICK), fn_lock: middle("F1"),
      win_key_lock: middle("Win"), battery: cam(BATTERY[0] + 16, BATTERY[1], INSIDE) };
    for (const [key, box] of Object.entries(boxes)) {
      const start = [8 + box.w + 6, box.y], end = ends[key], down = end[1] > box.y;
      let slant = 0.6;
      for (const [right, y] of [[start[0], box.y + (down ? 9 : -9)],
        ...Object.values(boxes).filter((b) => b !== box).map((b) => [8 + b.w + 16, b.y])]) {
        if (Math.min(box.y, end[1]) < y && y < Math.max(box.y, end[1])) {
          slant = Math.min(slant, (end[0] - right) / Math.abs(end[1] - y));
        }
      }
      const knee = Math.max(start[0], end[0] - slant * Math.abs(end[1] - box.y));
      leader(g, [start, [knee, box.y], end], key === "battery" ? GLASS : accent, cam.stroke);
      write(g, this.words[key], 8, box.y, { px, weight: 500, room: w * 0.46 });
    }
  }
}
