// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// The page's title, the popup after a change and the performance overlay (TitlePlate in
// loqsmith/gui/controls.py, osd.py and overlay.py).

import { C, accentOf, calm, clamp, col, fill, glow, lighter, mix, plate, poly, round, stroke, surface,
  watch, wide, write } from "./look.js";
import { drawIcon } from "./icons.js";

// ---- the title -----------------------------------------------------------------------------

/** The page's title in large glowing letters, framed like a head-up display. */
export class TitlePlate {
  constructor(canvas) {
    this.canvas = canvas;
    canvas.setAttribute("aria-hidden", "true");
    watch(canvas, () => this.draw());
  }

  set(title, mode) {
    if (this.title === title && this.mode === mode) return;
    Object.assign(this, { title, mode });
    this.draw();
  }

  draw() {
    if (!this.title || !this.canvas.clientWidth) return;
    const { g, w: all, h } = surface(this.canvas), tint = accentOf(this.mode), px = all < 420 ? 28 : 31;
    const w = wide(g, this.title, px, 650) + 44, top = 4, low = h - 5, middle = (top + low) / 2;
    const frame = [[24, top], [w - 6, top], [w + 4, top + 10], [w + 4, low - 10], [w - 4, low - 2],
      [w - 34, low - 2], [w - 42, low - 8], [w * 0.52, low - 8], [w * 0.52 - 8, low], [24, low]];
    fill(g, poly([...frame, [3, low], [3, top]], true), col(C.well, 0.75));
    stroke(g, poly(frame), col(C.steel, 0.60), 1);
    for (const [a, b, y] of [[w * 0.52 + 6, w * 0.52 + 22, low - 8], [w - 30, w - 8, low - 2]]) {
      stroke(g, poly([[a, y], [b, y]]), col(C.steel, 0.75), 3, "butt");
    }
    if (all > w + 30) {
      stroke(g, poly([[w + 4, middle], [all - 7, middle]]), col(C.steel, 0.65), 1);
      const end = new Path2D();
      end.arc(all - 6, middle, 2.8, 0, 2 * Math.PI);
      fill(g, end, C.steel);
    }
    const corners = new Path2D();
    for (const [y, inwards] of [[top, 1], [low, -1]]) {
      corners.moveTo(18, y);
      corners.lineTo(3, y);
      corners.lineTo(3, y + 14 * inwards);
    }
    corners.moveTo(3, middle - 5);
    corners.lineTo(3, middle + 5);
    glow(g, corners, tint, 6, 0.9);
    stroke(g, corners, tint, 2.2, "square");
    write(g, this.title, 22, middle - 1, { px, weight: 650, color: mix(tint, "#ffffff", 0.10),
      glowing: { color: tint, reach: 9, strength: 0.42 } });
  }
}

// ---- the popup -----------------------------------------------------------------------------

const EDGE = 7, TEXT_LEFT = EDGE + 84, TEXT_RIGHT = EDGE + 24;
const KINDS = ["display", "keyboard", "lock", "battery", "game", "rule"];

/** What changed and its new value, near the bottom of the screen. It fades out by itself. */
export class Popup {
  constructor(canvas, aloud) { Object.assign(this, { canvas, aloud }); }

  show(kind, title, value, mode) {
    const g = this.canvas.getContext("2d");
    const words = Math.max(wide(g, title, 14, 450), wide(g, value, 24, 600));
    const w = clamp(Math.ceil(words) + 2 + TEXT_LEFT + TEXT_RIGHT, 320, Math.min(470, innerWidth - 16));
    Object.assign(this.canvas.style, { width: `${w}px`, height: "96px", transition: "none", opacity: 1 });
    this.canvas.hidden = false;
    this.aloud.textContent = `${title}: ${value}`;
    this.draw(kind, title, value, accentOf(mode));
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      if (!calm()) this.canvas.style.transition = "opacity .35s";
      this.canvas.style.opacity = 0;
      this.timer = setTimeout(() => { this.canvas.hidden = true; }, 400);
    }, 1800);
  }

  draw(kind, title, value, tint) {
    const { g, w } = surface(this.canvas), middle = 48, room = w - TEXT_LEFT - TEXT_RIGHT;
    plate(g, EDGE, EDGE, w - 2 * EDGE, 96 - 2 * EDGE, tint, 0.94);
    const name = KINDS.includes(kind) ? kind : "check";
    for (const [alpha, width] of [[0.10, 9], [0.16, 5.5], [1, 2.2]]) {
      drawIcon(g, name, EDGE + 17, middle - 18, 36, col(tint, alpha), width);
    }
    stroke(g, poly([[EDGE + 68, middle - 22], [EDGE + 68, middle + 22]]), col(C.steel, 0.55), 1);
    write(g, title, TEXT_LEFT, middle - 18, { px: 14, weight: 450, color: C.soft, room });
    write(g, value, TEXT_LEFT, middle + 10, { px: 24, weight: 600, room });
  }
}

// ---- the performance overlay ---------------------------------------------------------------

const LABEL = "#c9d5dd", MS_60 = 1000 / 60;
const PAD = 12, OUT = 6, WIDE = 252, FPS_H = 34, GRAPH_H = 36, ROW_H = 21, LABEL_W = 44, COLUMNS = [90, 138, 214];
const heatColor = (t) => (t < 75 ? C.ok : t < 88 ? C.warn : C.bad);

/** The frame rate, temperatures and GPU power in a corner of the screen, above a game. */
export class Overlay {
  constructor(canvas) { Object.assign(this, { canvas, shape: "line", corner: "top-right" }); }

  update(st) {
    this.canvas.hidden = !st;
    if (!st?.fps) return;
    this.canvas.dataset.corner = this.corner;
    if (this.shape === "full") this.full(st); else this.line(st);
  }

  size(w, h) { Object.assign(this.canvas.style, { width: `${w}px`, height: `${h}px` }); }

  /** A number has the room of a long one, so nothing moves when it changes. */
  line(st) {
    const s = st.sensors, g0 = this.canvas.getContext("2d");
    const cells = [["FPS", st.fps.fps, "", "888", "#ffffff"]];
    if (this.shape === "line") {
      cells.push(["1%", st.fps.low1, "", "888", "#ffffff"],
        ["CPU", s.cpu_temp_c, "°", "88°", heatColor(s.cpu_temp_c)],
        ["GPU", s.gpu_temp_c, "°", "88°", heatColor(s.gpu_temp_c)], ["", s.gpu_w, " W", "88 W", "#ffffff"]);
    }
    const pieces = [];
    let x = 8;
    for (const [label, number, unit, widest, color] of cells) {
      const first = label === "FPS", font = first ? { px: 16, weight: 650 } : { px: 14, weight: 550 };
      const value = `${Math.round(number)}${unit}`, own = wide(g0, value, font.px, font.weight);
      const room = Math.max(wide(g0, widest, font.px, font.weight), own), name = wide(g0, label, 12, 450);
      const small = { px: 12, weight: 450, color: LABEL };
      if (label && !first) {
        x += 12;
        pieces.push([label, x, small], [value, x + name + 4, { ...font, color }]);
        x += name + 4 + room;
      } else {
        x += first ? 0 : 7;
        pieces.push([value, x + room - own, { ...font, color }]);
        x += room;
        if (first) { pieces.push([label, x + 4, small]); x += 4 + name; }
      }
    }
    this.size(Math.ceil(x + 8), 23);
    const { g, w, h } = surface(this.canvas);
    fill(g, round(0, 0, w, h, 6), col("#0a1218", 0.80));
    for (const [words, at, look] of pieces) write(g, words, at, h / 2, look);
  }

  full(st) {
    const s = st.sensors, rows = 4, tint = accentOf(st.mode_name);
    this.size(WIDE, 2 * (OUT + PAD) + FPS_H + GRAPH_H + 8 + rows * ROW_H);
    const { g, w, h } = surface(this.canvas), left = OUT + PAD, right = w - OUT - PAD, soft = { color: C.soft };
    plate(g, OUT, OUT, w - 2 * OUT, h - 2 * OUT, tint, 0.86);
    const fps = `${Math.round(st.fps.fps)}`, now = wide(g, fps, 38, 650);
    write(g, fps, left - 1, left + 14.5, { px: 38, weight: 650, glowing: { color: tint, reach: 7, strength: 0.35 } });
    write(g, "FPS", left + now + 5, left + 21, { px: 14, weight: 500, ...soft });
    write(g, `1% low ${Math.round(st.fps.low1)}`, right, left + 21, { px: 14, weight: 450, align: "right", ...soft });
    let y = left + FPS_H;
    this.graph(g, st.fps.frames, left, y, right - left, tint);
    y += GRAPH_H + 8;
    const cell = (words, end, color, weight) => write(g, words, left + end, y + ROW_H / 2,
      { px: 15, weight, align: "right", color });
    for (const [label, cells, color] of [["CPU", [`${Math.round(s.cpu_temp_c)}°C`], heatColor(s.cpu_temp_c)],
      ["GPU", [`${Math.round(s.gpu_temp_c)}°C`, `${Math.round(s.gpu_w)} W`, `${s.clock} MHz`], heatColor(s.gpu_temp_c)],
      ["Load", [`${s.load}%`], C.text], ["Mode"]]) {
      write(g, label, left, y + ROW_H / 2, { px: 13, ...soft });
      (cells || []).forEach((words, i) => cell(words, COLUMNS[i], i ? C.soft : color, i ? 450 : 600));
      if (label === "Load") {
        const from = left + COLUMNS[0] + 14, wideBar = right - from, at = y + ROW_H / 2 - 2.5;
        fill(g, round(from, at, wideBar, 5, 2.5), C.line);
        fill(g, round(from, at, Math.max(5, wideBar * s.load / 100), 5, 2.5), tint);
      }
      if (label === "Mode") {
        drawIcon(g, st.mode_name, left + LABEL_W, y + ROW_H / 2 - 7, 14, tint, 1.5);
        write(g, st.mode_name[0].toUpperCase() + st.mode_name.slice(1), left + LABEL_W + 20, y + ROW_H / 2,
          { px: 15, weight: 600, color: mix(tint, "#ffffff", 0.45) });
      }
      y += ROW_H;
    }
  }

  /** Frame times: a flat line is smooth, a peak is a stutter. */
  graph(g, frames, x, y, w, tint) {
    const top = Math.min(Math.max(2 * MS_60, ...frames), 100), step = w / (frames.length - 1);
    const points = frames.map((ms, i) => [x + i * step, y + GRAPH_H * (1 - Math.min(ms, top) / top)]);
    const y60 = y + GRAPH_H * (1 - MS_60 / top), shade = g.createLinearGradient(0, y, 0, y + GRAPH_H);
    stroke(g, poly([[x, y60], [x + w - 34, y60]]), col(C.soft, 0.45), 1, "butt", [3, 4]);
    write(g, "60 FPS", x + w, y60, { px: 10, color: C.soft, align: "right" });
    shade.addColorStop(0, col(tint, 0.30));
    shade.addColorStop(1, col(tint, 0.02));
    fill(g, poly([...points, [x + w, y + GRAPH_H], [x, y + GRAPH_H]], true), shade);
    stroke(g, poly(points), tint, 1.6);
  }
}

// ---- small drawings ------------------------------------------------------------------------

/** LOQsmith's sign: a ring in the colours of the four power modes. */
export function ringLogo(size) {
  const ring = [C.steel, "", "", ""].map((_, i) => ["quiet", "balanced", "performance", "custom"][i])
    .map((mode, i) => {
      const at = (deg) => { const a = deg * Math.PI / 180; return `${50 + 39 * Math.cos(a)} ${50 - 39 * Math.sin(a)}`; };
      return `<path d="M${at(90 * i + 7)}A39 39 0 0 0 ${at(90 * i + 83)}" stroke="${mix(accentOf(mode), C.bgBottom, 0.12)}"/>`;
    }).join("");
  return `<svg viewBox="0 0 100 100" width="${size}" height="${size}" fill="none" stroke-width="22" aria-hidden="true">${ring}</svg>`;
}

/** The icon next to the clock: Lenovo's colour and the first letter of the power mode. */
export function trayIcon(mode, size = 26) {
  const color = { quiet: "#3b82f6", balanced: "#e5e7eb", performance: "#ef4444", custom: "#a855f7" }[mode];
  return `<svg viewBox="0 0 64 64" width="${size}" height="${size}" aria-hidden="true"><rect x="2" y="2" width="60" height="60" rx="14" fill="#111827"/><circle cx="32" cy="32" r="19.2" fill="none" stroke="${color}" stroke-width="5.8"/><text x="32" y="40.3" text-anchor="middle" font-size="23" font-weight="700" font-family="'Segoe UI',system-ui,sans-serif" fill="${color}">${mode[0].toUpperCase()}</text></svg>`;
}
export { lighter };
