// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// The app's colours and small drawing helpers (loqsmith/gui/theme.py), for a web page.

export const C = {
  bgTop: "#070b11", bgBottom: "#0f1a24", side: "#12171c", card: "#141d26", well: "#0c131a",
  line: "#2f404d", lineSoft: "#22303b", glass: "#9fdcf0", steel: "#5b97af",
  text: "#eef4f8", soft: "#b3c0ca", dim: "#8797a4",
  ok: "#4fe0a2", warn: "#ffc24d", bad: "#ff8a92", info: "#7dbdff",
};
export const ACCENTS = { quiet: "#4aa3ff", balanced: "#dbe7f0", performance: "#ff4d5d",
  custom: "#a978ff" };
export const accentOf = (mode) => ACCENTS[mode] || "#9aabb8";

export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// ---- colours -------------------------------------------------------------------------------

const rgb = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
const hex = (v) => "#" + v.map((x) => Math.round(clamp(x, 0, 255)).toString(16)
  .padStart(2, "0")).join("");

export function mix(a, b, t) {
  const x = rgb(a), y = rgb(b), k = clamp(t, 0, 1);
  return hex(x.map((v, i) => v + (y[i] - v) * k));
}
export const col = (c, alpha = 1) => `rgba(${rgb(c).join(",")},${clamp(alpha, 0, 1)})`;

export function lighter(c, percent) {
  const [r, g, b] = rgb(c).map((v) => v / 255);
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  let v = max * percent / 100, s = max ? (max - min) / max : 0;
  if (v > 1) { s = Math.max(0, s - (v - 1)); v = 1; }
  if (max === min) return hex([v, v, v].map((x) => x * 255));
  const part = (x) => (x - min) / (max - min);                    // where between low and high
  return hex([r, g, b].map((x) => 255 * v * (1 - s + s * part(x))));
}

// ---- drawing -------------------------------------------------------------------------------

const HEAD = '"DINish","Bahnschrift","Segoe UI",sans-serif';
const BODY = '"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,Roboto,sans-serif';
export const head = (px, weight = 400) => `${weight} ${px}px ${HEAD}`;
export const body = (px, weight = 400) => `${weight} ${px}px ${BODY}`;

/** The canvas, cleared and as sharp as the screen. */
export function surface(canvas) {
  const r = clamp(window.devicePixelRatio || 1, 1, 3);
  const w = canvas.clientWidth, h = canvas.clientHeight;
  const pw = Math.round(w * r), ph = Math.round(h * r);
  if (canvas.width !== pw || canvas.height !== ph) { canvas.width = pw; canvas.height = ph; }
  const g = canvas.getContext("2d");
  g.setTransform(r, 0, 0, r, 0, 0);
  g.clearRect(0, 0, w, h);
  return { g, w, h, r };
}

export function poly(points, closed = false) {
  const path = new Path2D();
  points.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)));
  if (closed) path.closePath();
  return path;
}

export function round(x, y, w, h, r) {
  const path = new Path2D();
  path.roundRect(x, y, w, h, r);
  return path;
}

export function stroke(g, path, style, width = 1, cap = "round", dash = []) {
  g.strokeStyle = style;
  g.lineWidth = width;
  g.lineCap = cap;
  g.lineJoin = "round";
  g.setLineDash(dash);
  g.stroke(path);
  g.setLineDash([]);
}

export function fill(g, path, style) {
  g.fillStyle = style;
  g.fill(path);
}

/** Soft light around a shape: wide, faint strokes on top of each other. */
export function glow(g, path, color, reach = 8, strength = 0.5, draw = stroke) {
  const n = clamp(Math.round(reach / 1.3), 4, 10);
  let seen = 0;
  for (let i = 0; i < n; i++) {
    const part = (i + 1) / n, want = 0.67 * part ** 1.8;
    draw(g, path, col(color, (want - seen) / (1 - seen) * strength), 2 * reach * (1 - i / n));
    seen = want;
  }
}

/** Words whose middle is at y. room: narrower letters first, then smaller ones, until they fit. */
export function write(g, words, x, y, { px = 13, weight = 400, plain = false, align = "left",
  color = C.text, room = 0, glowing = null } = {}) {
  const font = plain ? body : head;
  let size = px, narrow = 1;
  g.font = font(size, weight);
  if (room && g.measureText(words).width > room) {
    narrow = Math.max(0.75, room / g.measureText(words).width);
    while (g.measureText(words).width * narrow > room + 0.5 && size > 8) {
      g.font = font(--size, weight);
    }
  }
  const m = g.measureText(words), wide = m.width * narrow;
  const base = y + (m.fontBoundingBoxAscent - m.fontBoundingBoxDescent) / 2;
  const left = align === "center" ? x - wide / 2 : align === "right" ? x - wide : x;
  g.save();
  g.translate(left, base);
  g.scale(narrow, 1);
  g.textAlign = "left";
  if (glowing) {
    glow(g, null, glowing.color, glowing.reach, glowing.strength, (_g, _p, style, width) => {
      g.strokeStyle = style;
      g.lineWidth = width;
      g.lineJoin = "round";
      g.strokeText(words, 0, 0);
    });
  }
  g.fillStyle = color;
  g.fillText(words, 0, 0);
  g.restore();
  return wide;
}

export function wide(g, words, px, weight = 400, plain = false) {
  g.font = (plain ? body : head)(px, weight);
  return g.measureText(words).width;
}

/** Dark glass with two cut corners, and light at the other two. */
export function plate(g, x, y, w, h, color, alpha) {
  const right = x + w, low = y + h, cut = 11;
  const frame = poly([[x, y], [right - cut, y], [right, y + cut], [right, low], [x + cut, low],
    [x, low - cut]], true);
  const shade = g.createLinearGradient(0, y, 0, low);
  shade.addColorStop(0, col(C.bgTop, alpha));
  shade.addColorStop(1, col(C.bgBottom, alpha));
  fill(g, frame, shade);
  stroke(g, frame, col(C.steel, 0.6), 1);
  const corners = new Path2D();
  for (const [cx, cy, inwards] of [[x, y, 1], [right, low, -1]]) {
    corners.moveTo(cx, cy + 16 * inwards);
    corners.lineTo(cx, cy);
    corners.lineTo(cx + 22 * inwards, cy);
  }
  glow(g, corners, color, 6, 0.9);
  stroke(g, corners, color, 2, "square");
}

export const calm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Redraw what a canvas shows whenever its size changes. */
export function watch(canvas, draw) {
  new ResizeObserver(() => { if (canvas.clientWidth && canvas.clientHeight) draw(); })
    .observe(canvas);
}
