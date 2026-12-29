// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// The two charts of the app (loqsmith/gui/widgets.py): a reading over the last five minutes, and
// the fan curve you can edit.

import { C, accentOf, clamp, col, fill, glow, mix, poly, round, stroke, surface, watch, wide,
  write } from "./look.js";

const DASH = [6, 4];

function card(g, w, h) {
  const box = round(0.5, 0.5, w - 1, h - 1, 8);
  fill(g, box, C.card);
  stroke(g, box, C.line, 1);
}

/** With a ring in the card's colour, so that it stands out from the line it is on. */
function dot(g, [x, y], radius, color) {
  const path = new Path2D();
  path.arc(x, y, radius, 0, 2 * Math.PI);
  fill(g, path, color);
  stroke(g, path, C.card, 2);
}

function wash(g, tint, top, bottom, strong) {
  const shade = g.createLinearGradient(0, top, 0, bottom);
  shade.addColorStop(0, col(tint, strong));
  shade.addColorStop(1, col(tint, 0.03));
  return shade;
}

export class LineChart {
  constructor(canvas, title, unit, lo, hi, ticks) {
    Object.assign(this, { canvas, title, unit, lo, hi, ticks, points: [], at: null });
    canvas.setAttribute("role", "img");
    canvas.addEventListener("pointermove", (e) => this.point(e.offsetX));
    canvas.addEventListener("pointerleave", () => this.point(null));
    watch(canvas, () => this.draw());
  }

  /** points: [seconds, value], oldest first. */
  set(points, now, mode, limit = null) {
    Object.assign(this, { points: points.filter(([t]) => now - t <= 300), now, mode, limit });
    if (this.at && !this.points.includes(this.at)) this.at = null;
    this.canvas.setAttribute("aria-label", `${this.title}, last 5 minutes: ${this.summary()}`);
    this.draw();
  }

  summary() {
    if (this.at) {
      const [t, v] = this.at, ago = Math.round(this.now - t);
      return `${Math.round(v)}${this.unit}, ` + (ago < 1 ? "now" : ago < 60 ? `${ago} s ago`
        : `${Math.floor(ago / 60)} min ${ago % 60} s ago`);
    }
    return this.points.length ? `peak ${Math.round(Math.max(...this.points.map((p) => p[1])))}${this.unit}` : "";
  }

  area() {
    return { l: 38, t: 34, r: this.canvas.clientWidth - 14, b: this.canvas.clientHeight - 24 };
  }

  place([t, v]) {
    const a = this.area(), all = this.points.map((p) => p[1]).concat(this.limit || []);
    const lo = Math.min(this.lo, ...all), hi = Math.max(this.hi, ...all);
    return [a.r - (this.now - t) / 300 * (a.r - a.l), a.b - (v - lo) / (hi - lo) * (a.b - a.t)];
  }

  point(x) {
    const at = x == null || !this.points.length ? null : this.points.reduce((best, p) => (
      Math.abs(this.place(p)[0] - x) < Math.abs(this.place(best)[0] - x) ? p : best));
    if (at !== this.at) { this.at = at; this.draw(); }
  }

  draw() {
    if (!this.points.length || !this.canvas.clientWidth) return;
    const { g, w, h } = surface(this.canvas), a = this.area(), tint = accentOf(this.mode);
    const small = { px: 11, plain: true, color: C.dim };
    card(g, w, h);
    write(g, this.title, 14.5, 16.5, { px: 14, weight: 500 });
    write(g, this.summary(), w - 14.5, 16.5, { px: 13, weight: 450, align: "right",
      color: this.at ? C.text : C.soft });
    for (const tick of this.ticks) {
      const y = this.place([this.now, tick])[1];
      stroke(g, poly([[a.l, y], [a.r, y]]), C.lineSoft, 1);
      write(g, `${tick}`, a.l - 7, y, { ...small, align: "right" });
    }
    for (let minute = 0; minute < 6; minute++) {
      const x = a.r - minute / 5 * (a.r - a.l);
      stroke(g, poly([[x, a.t], [x, a.b]]), C.lineSoft, 1);
    }
    write(g, "5 min ago", a.l, a.b + 11, small);
    write(g, "now", a.r, a.b + 11, { ...small, align: "right" });
    if (this.limit) this.drawLimit(g, a);
    const line = this.points.map((p) => this.place(p));
    if (line.length > 1) {
      fill(g, poly([...line, [line.at(-1)[0], a.b], [line[0][0], a.b]], true), wash(g, tint, a.t, a.b, 0.24));
      const path = poly(line);
      glow(g, path, tint, 4, 0.45);
      stroke(g, path, tint, 2);
    }
    if (this.at) {
      const at = this.place(this.at);
      stroke(g, poly([[at[0], a.t], [at[0], a.b]]), col(C.soft, 0.8), 1);
      dot(g, at, 5, tint);
    } else dot(g, line.at(-1), 4.5, tint);
  }

  drawLimit(g, a) {
    const y = this.place([this.now, this.limit])[1], words = `limit ${Math.round(this.limit)}${this.unit}`;
    stroke(g, poly([[a.l, y], [a.r, y]]), col(C.soft, 0.9), 1.5, "butt", DASH);
    const room = wide(g, words, 11, 400, true) + 8;
    g.fillStyle = C.card;
    g.fillRect(a.l + 6, y - 8, room, 16);
    write(g, words, a.l + 6 + room / 2, y, { px: 11, plain: true, color: C.soft, align: "center" });
  }
}

/** Ten points, each a fan step. A point can never go below Lenovo's curve (the dashed line), and a
 * hotter step never runs slower than a cooler one. */
export class FanCurve {
  constructor(canvas, changed) {
    Object.assign(this, { canvas, changed, levels: [], floor: [], rpm: [], temps: [], drag: null, at: null,
      live: true, most: 8 });
    canvas.tabIndex = 0;
    canvas.setAttribute("role", "slider");
    canvas.setAttribute("aria-valuemin", "1400");
    canvas.setAttribute("aria-valuemax", "4800");
    canvas.setAttribute("aria-label", "Fan curve. Left and right pick a point, up and down move it");
    const near = (e) => {
      const far = this.levels.map((v, i) => {
        const [x, y] = this.pt(i, v);
        return Math.abs(x - e.offsetX) + Math.abs(y - e.offsetY);
      });
      const best = Math.min(...far);
      return best < (e.pointerType === "touch" ? 44 : 30) ? far.indexOf(best) : null;
    };
    canvas.addEventListener("pointerdown", (e) => {
      if (!this.live) return;
      this.drag = this.at = near(e);
      if (this.drag == null) return;
      canvas.setPointerCapture(e.pointerId);
      e.preventDefault();
      canvas.focus({ preventScroll: true });
      this.set(this.drag, this.levelAt(e.offsetY));
    });
    canvas.addEventListener("pointermove", (e) => {
      if (this.drag != null) this.set(this.drag, this.levelAt(e.offsetY));
      else if (this.live && near(e) !== this.at) { this.at = near(e); this.draw(); }
      canvas.style.cursor = this.live && this.at != null ? "ns-resize" : "";
    });
    for (const name of ["pointerup", "pointercancel"]) {
      canvas.addEventListener(name, () => { this.drag = null; this.draw(); });
    }
    canvas.addEventListener("pointerleave", () => { if (this.drag == null) { this.at = null; this.draw(); } });
    canvas.addEventListener("touchstart", (e) => { if (this.drag != null) e.preventDefault(); }, { passive: false });
    canvas.addEventListener("touchmove", (e) => { if (this.drag != null) e.preventDefault(); }, { passive: false });
    canvas.addEventListener("keydown", (e) => this.key(e));
    canvas.addEventListener("focus", () => { this.at ??= 0; this.draw(); });
    canvas.addEventListener("blur", () => { this.at = null; this.draw(); });
    watch(canvas, () => this.draw());
  }

  data(levels, floor, rpm, temps) {
    Object.assign(this, { levels: [...levels], floor, rpm, temps, most: rpm.indexOf(Math.max(...rpm)) + 1 });
    this.draw();
  }

  put(levels) {
    this.levels = levels.map((v, i) => Math.max(v, this.floor[i]));
    this.draw();
    this.changed();
  }

  key(e) {
    const i = this.at ?? 0, step = { ArrowUp: 1, ArrowDown: -1 }[e.key], side = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!this.live || (!step && !side)) return;
    e.preventDefault();
    this.at = side ? clamp(i + side, 0, this.levels.length - 1) : i;
    if (step) this.set(i, this.levels[i] + step); else this.draw();
  }

  set(i, level) {
    const lo = Math.max(this.floor[i], i ? this.levels[i - 1] : 1), v = clamp(level, lo, this.most);
    if (v !== this.levels[i]) {
      this.levels[i] = v;
      for (let j = i + 1; j < this.levels.length; j++) this.levels[j] = Math.max(this.levels[j], this.levels[j - 1]);
      this.changed();
    }
    this.draw();
  }

  area() {
    const w = this.canvas.clientWidth, slim = w < 560;
    return { l: slim ? 52 : 116, t: 46, r: w - (slim ? 22 : 34), b: this.canvas.clientHeight - 63, slim };
  }

  pt(i, level) {
    const a = this.area();
    return [a.l + (a.r - a.l) * i / 9, a.b - (a.b - a.t) * (level - 1) / (this.most - 1)];
  }

  levelAt(y) {
    const a = this.area();
    return Math.round(1 + (a.b - y) / (a.b - a.t) * (this.most - 1));
  }

  draw() {
    if (!this.levels.length || !this.canvas.clientWidth) return;
    const { g, w, h } = surface(this.canvas), a = this.area(), live = this.live;
    const tint = live ? accentOf(this.mode) : mix(C.card, C.soft, 0.45), small = { px: 12, plain: true };
    const i = this.drag ?? this.at;
    if (i != null) {
      this.canvas.setAttribute("aria-valuenow", this.rpm[this.levels[i] - 1]);
      this.canvas.setAttribute("aria-valuetext", `from ${this.temps[i]}°: ${this.rpm[this.levels[i] - 1]} RPM`);
    }
    card(g, w, h);
    write(g, "RPM", a.l - 12, 21, { ...small, color: C.dim, align: "right" });
    for (let level = 1; level <= this.most; level++) {
      const y = this.pt(0, level)[1];
      stroke(g, poly([[a.l - 6, y], [a.r + 14, y]]), C.lineSoft, 1);
      write(g, `${this.rpm[level - 1]}`, a.l - 12, y, { ...small, color: C.soft, align: "right" });
    }
    const words = a.slim ? "Lenovo's curve, the minimum" : "Lenovo's curve, the slowest allowed";
    const from = a.r + 14 - wide(g, words, 12, 400, true);
    write(g, words, from, 21, { ...small, color: C.soft });
    stroke(g, poly([[from - 36, 21], [from - 8, 21]]), col(C.soft, 0.9), 1.5, "butt", DASH);
    this.temperatures(g, a, w, small);
    const curve = this.levels.map((v, n) => this.pt(n, v)), path = poly(curve);
    fill(g, poly([...curve, [a.r, a.b], [a.l, a.b]], true), wash(g, tint, a.t, a.b, 0.22));
    if (live) glow(g, path, tint, 6, 0.6);
    stroke(g, path, tint, 2.4);
    stroke(g, poly(this.floor.map((v, n) => this.pt(n, v))), col(C.soft, live ? 0.9 : 0.5), 1.5, "butt", DASH);
    this.levels.forEach((v, n) => {
      const picked = live && n === i;
      dot(g, this.pt(n, v), picked ? 9 : 7, picked ? "#ffffff" : tint);
    });
    if (i != null && live) this.picked(g, i, w);
  }

  /** From which temperature on each step runs, below its point. */
  temperatures(g, a, w, small) {
    const y = a.b + 32.5;
    g.fillStyle = col(C.well, 0.55);
    g.fillRect(10, y - 10.5, w - 20, 21);
    if (!a.slim) write(g, "Sensor 1", 18, y, { px: 12, weight: 420, color: C.soft });
    this.temps.forEach((t, n) => {
      if (a.slim && n % 2 && n !== 9) return;
      if (a.slim && n === 8) return;
      write(g, `${t}°`, this.pt(n, 1)[0], y, { ...small, align: "center", color: n === this.at ? C.text : C.soft });
    });
  }

  picked(g, i, w) {
    const words = `${this.rpm[this.levels[i] - 1]} RPM`, [x, at] = this.pt(i, this.levels[i]);
    const room = wide(g, words, 13, 550) + 14, y = at - 38 > 4 ? at - 36 : at + 14;
    const left = clamp(x - room / 2, 6, w - room - 6), box = round(left, y, room, 22, 5);
    fill(g, box, C.well);
    stroke(g, box, col(accentOf(this.mode), 0.9), 1);
    write(g, words, left + room / 2, y + 11, { px: 13, weight: 550, align: "center" });
  }
}
