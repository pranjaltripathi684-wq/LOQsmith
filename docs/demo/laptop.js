// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// A made-up LOQ 15ARP9. It keeps the app's own rules for every change (loqsmith/ops.py, tuning.py,
// fans.py, safety.py, watchdog.py): tested laptop first, then Lenovo's software, then the limits
// that the real firmware reported, then a read-back and a line in the journal.

import { clamp } from "./look.js";
import { Engine, newId, short } from "./rules.js";

export const VERSION = "0.14.0";
export const MODES = { quiet: 1, balanced: 2, performance: 3, custom: 255 };
export const RATES = [60, 75, 100, 120, 144];
export const RPM = [1400, 1700, 1900, 2200, 2500, 3100, 3500, 4800, 4800, 4800];
export const LENOVO_CURVE = [1, 2, 3, 4, 5, 6, 7, 8, 8, 8];
export const STEP_TEMPS = [42, 63, 74, 76, 78, 80, 90, 95, 105, 120];
export const FAN_PRESETS = { cool: [3, 4, 5, 6, 7, 8, 8, 8, 8, 8], max: Array(10).fill(8) };
export const PRESETS = {
  cool: { cpu_sppt: 45, cpu_spl: 40, cpu_fppt: 55, gpu_boost: 10, gpu_tgp: 50 },
  "max-gpu": { gpu_boost: 15, gpu_temp: 87 },
};
/** What the firmware of the real laptop allows in Custom mode (tests/fixtures). */
export const LIMITS = {
  cpu_sppt: { id: "01.01", own: 54, min: 45, max: 100, step: 1 },
  cpu_spl: { id: "01.02", own: 54, min: 40, max: 70, step: 1 },
  cpu_fppt: { id: "01.03", own: 65, min: 55, max: 125, step: 1 },
  cpu_temp: { id: "01.04", own: 100, min: 85, max: 100, step: 1 },
  gpu_boost: { id: "02.01", own: 10, min: 10, max: 25, allowed: [10, 15],
    note: "Changes the NVIDIA driver's power limit immediately (60 → 65 W tested)." },
  gpu_tgp: { id: "02.02", own: 50, min: 50, max: 65, allowed: [50, 55, 60, 65],
    note: "Stored by firmware, but the NVIDIA driver ignores it on RTX 3050 A." },
  gpu_temp: { id: "02.03", own: 87, min: 75, max: 87, step: 1 },
  gpu_aux: { id: "02.04", own: 45, min: 10, max: 60, step: 1 },
};
const TARGETS = { battery_mode: "battery charge mode", fn_lock: "Fn lock", win_key_lock: "Win-key lock",
  touchpad_lock: "touchpad lock", keyboard_backlight: "keyboard backlight" };
const VANTAGE = [["Critical Service for Lenovo Vantage (LenovoVantageService)", "automatic (delayed)"],
  ["System Interface Foundation Service (ImControllerService)", "manual"]];
const CPU_MAX = 95, GPU_MAX = 85;             // of the watchdog for Custom mode
const TESTED = "PQCN31WW", NEWER = "PQCN32WW";

export class Refused extends Error {}         // by a safety rule
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const nameOf = (value) => Object.keys(MODES).find((k) => MODES[k] === value);

export function checkCurve(levels, floor = LENOVO_CURVE, most = RPM.length) {
  if (levels.length !== 10) throw new Error(`a curve needs exactly 10 levels, got ${levels.length}`);
  levels.forEach((v, i) => {
    if (!Number.isInteger(v) || v < 1 || v > most) {
      throw new Error(`point ${i + 1}: level ${v} is outside 1-${most}`);
    }
    if (v < floor[i]) {
      throw new Error(`point ${i + 1}: level ${v} is below Lenovo's Custom curve (${floor[i]}); `
        + "LOQsmith never runs the fans slower than Lenovo's own curve");
    }
  });
  if (levels.some((v, i) => i && v < levels[i - 1])) {
    throw new Error("levels must not decrease as temperature rises");
  }
}

export function checkLimit(key, value) {
  const { min, max, step, allowed } = LIMITS[key];
  if (value < min || value > max) throw new Error(`${value} is outside the firmware range ${min}-${max}`);
  if (allowed) {
    if (!allowed.includes(value)) {
      throw new Error(`${value} is not an allowed value; firmware allows [${allowed.join(", ")}]`);
    }
  } else if ((value - min) % step) throw new Error(`${value} is not on the firmware step of ${step}`);
}

export class Laptop {
  constructor() {
    this.mode = MODES.performance;
    this.levels = [...LENOVO_CURVE];
    this.limits = Object.fromEntries(Object.entries(LIMITS).map(([k, v]) => [k, v.own]));
    this.devices = { battery_mode: "conservation", fn_lock: false, win_key_lock: false,
      touchpad_lock: false, keyboard_backlight: 1 };
    this.hz = 144;
    this.percent = 79;
    this.plugged = true;
    this.vantage = "none";                    // none, running or paused
    this.bios = TESTED;
    this.force = false;                       // "Allow changes anyway"
    this.game = null;
    this.blocked = 0;                         // seconds for which the air vents stay blocked
    this.hot = 0;
    this.t = 0;
    this.cpu = 66;
    this.gpu = 57;
    this.watts = 30;
    this.load = 0.5;
    this.journal = [];
    this.originals = {};
    this.reason = null;
    this.engine = new Engine([
      { id: newId(), name: "Harbour Nine", enabled: true, when: "app", apps: ["harbournine.exe"],
        do: { power_mode: "custom", fans: "cool", refresh_rate: "highest" } },
      { id: newId(), name: "On battery: save power", enabled: true, when: "battery", apps: [],
        do: { power_mode: "quiet", keyboard_light: 0, refresh_rate: "lowest" } },
    ]);
    this.engine.observe({ on_ac: true, running: [] });
    this.engine.plan(this.current(), RATES);
    this.remember();
  }

  /** What was in the journal before you came. */
  remember() {
    const ago = (minutes) => new Date(Date.now() - minutes * 60000);
    const old = [
      [64, "set_battery_mode", TARGETS.battery_mode, "normal", "conservation", "conservation", "applied"],
      [52, "external_mode_change", "power_mode", 1, null, 2, "observed",
        { source: "outside LOQsmith: Fn+Q, Lenovo Vantage or the firmware" }],
      [31, "set_feature", "gpu_tgp (02.02)", null, 62, null, "blocked",
        { error: "62 is not an allowed value; firmware allows [50, 55, 60, 65]" }],
      [9, "set_keyboard_backlight", TARGETS.keyboard_backlight, 2, 1, 1, "applied",
        { via: "lighting", lighting_level: 1 }],
      [6, "set_power_mode", "power_mode", 2, 3, 3, "applied"]];
    for (const [when, action, target, before, requested, readback, status, more] of old) {
      this.journal.push({ time: ago(when), action, target, old: before, requested, readback, status, ...more });
    }
    this.originals = { power_mode: 2, battery_mode: "normal", keyboard_backlight: 2 };
  }

  record(action, target, old, requested, readback, status, more = {}) {
    const entry = { time: new Date(), action, target, old, requested, readback, status, ...more };
    if (this.reason) entry.reason = this.reason;
    this.journal.push(entry);
    if (this.journal.length > 300) this.journal.shift();
    return entry;
  }

  // ---- reads ---------------------------------------------------------------------------

  get modeName() { return nameOf(this.mode); }

  get readOnly() {
    return this.bios === TESTED ? null : `LOQsmith has not been tested with this BIOS version (${this.bios}; `
      + `tested: ${TESTED}), so it can show Lenovo settings but not change them.`;
  }

  get conflicts() { return this.vantage === "running" ? VANTAGE.map(([name]) => name) : []; }

  get gpuLimit() {
    const boost = { quiet: 5, balanced: 10, performance: 15 }[this.modeName] ?? this.limits.gpu_boost;
    return Math.min(65, 50 + boost);
  }

  get fanChoice() {
    if (same(this.levels, LENOVO_CURVE)) return "lenovo";
    return Object.keys(FAN_PRESETS).find((k) => same(this.levels, FAN_PRESETS[k])) ?? "custom";
  }

  current() {
    return { power_mode: this.modeName, fans: this.fanChoice, battery_mode: this.devices.battery_mode,
      keyboard_light: this.devices.keyboard_backlight, refresh_rate: this.hz };
  }

  state() {
    return { mode_name: this.modeName, fan_choice: this.fanChoice, read_only: this.readOnly,
      conflicts: this.conflicts, vantage_paused: this.vantage === "paused", force: this.force,
      sensors: { cpu_temp_c: this.cpu, gpu_temp_c: this.gpu, gpu_w: this.watts, gpu_limit: this.gpuLimit,
        load: Math.round(this.gpuLoad * 100), clock: Math.round(1100 + 1420 * this.gpuLoad) },
      battery: { percent: this.percent, on_ac: this.plugged, health: 97, cycles: 124, full: 58.3, design: 60 },
      devices: { ...this.devices }, display: { hz: this.hz, rates: RATES }, fps: this.fps,
      game: this.game };
  }

  // ---- the gate in front of every change ----------------------------------------------

  gate(action, target, old, requested) {
    if (this.readOnly) {
      this.record(action, target, old, requested, null, "blocked", { error: this.readOnly });
      throw new Refused(this.readOnly);
    }
    if (this.conflicts.length && !this.force) {
      this.record(action, target, old, requested, null, "blocked",
        { error: "conflicting Lenovo software running", conflicts: this.conflicts });
      const e = new Refused("Lenovo Vantage is running");
      e.vantage = true;
      throw e;
    }
  }

  keep(key, value) { if (!(key in this.originals)) this.originals[key] = structuredClone(value); }

  // ---- writes --------------------------------------------------------------------------

  setModeValue(value, action = "set_power_mode", safety = false) {
    const old = this.mode;
    if (!safety) this.gate(action, "power_mode", old, value);
    this.keep("power_mode", old);
    this.mode = value;
    return this.record(action, "power_mode", old, value, value, old === value ? "noop" : "applied");
  }

  setMode(name) { return [this.setModeValue(MODES[name])]; }

  ensureCustom(action = "enter_custom") {
    return this.mode === MODES.custom ? [] : [this.setModeValue(MODES.custom, action)];
  }

  writeLimit(key, value, action) {
    const target = `${key} (${LIMITS[key].id})`, old = this.limits[key];
    this.gate(action, target, old, value);
    this.keep(`feature:${key}`, old);
    if (old === value) return this.record(action, target, old, value, old, "noop");
    // On battery the real firmware kept its own three CPU power limits. LOQsmith noticed.
    const kept = !this.plugged && ["cpu_spl", "cpu_sppt", "cpu_fppt"].includes(key);
    if (!kept) this.limits[key] = value;
    return this.record(action, target, old, value, this.limits[key], kept ? "mismatch" : "applied");
  }

  setLimits(changes) {
    for (const [key, value] of Object.entries(changes)) {            // all of them, or none
      try { checkLimit(key, value); } catch (e) {
        this.record("set_feature", `${key} (${LIMITS[key].id})`, null, value, null, "blocked",
          { error: `batch of ${Object.keys(changes).length} refused: ${e.message}` });
        throw new Error(`${key} = ${value}: ${e.message}. Nothing was changed.`);
      }
    }
    this.ensureCustom();
    return Object.entries(changes).map(([key, value]) => this.writeLimit(key, value, "set_feature"));
  }

  tuningPreset(name) {
    this.ensureCustom();
    return Object.entries(PRESETS[name]).map(([k, v]) => this.writeLimit(k, v, "apply_preset"));
  }

  writeCurve(levels, action) {
    const target = "fan curve (fan 1 / sensor 1)", old = [...this.levels];
    this.gate(action, target, old, levels);
    this.keep("fan_table", old);
    this.levels = [...levels];
    return this.record(action, target, old, [...levels], [...levels], same(old, levels) ? "noop" : "applied");
  }

  setCurve(levels) {
    checkCurve(levels);
    this.ensureCustom();
    return [this.writeCurve(levels, "fan_set")];
  }

  /** Lenovo's own curve needs no change of the mode. */
  fanPreset(choice) {
    return choice === "lenovo" ? [this.writeCurve(LENOVO_CURVE, "fan_set")] : this.setCurve(FAN_PRESETS[choice]);
  }

  setDevice(key, value, action = `set_${key}`) {
    const old = this.devices[key], target = TARGETS[key];
    this.gate(action, target, old, value);
    this.keep(key, old);
    const more = key === "keyboard_backlight" && old !== value ? { via: "lighting", lighting_level: value } : {};
    this.devices[key] = value;
    return [this.record(action, target, old, value, value, old === value ? "noop" : "applied", more)];
  }

  /** An ordinary Windows setting: not in the journal, and never refused. */
  setRate(hz) {
    const old = this.hz;
    this.hz = hz;
    return [{ status: old === hz ? "noop" : "applied" }];
  }

  /** Back to the values from before LOQsmith's first change. */
  restore() {
    const was = this.originals, done = [];
    if (was.fan_table) {
      done.push(...this.ensureCustom("restore"), this.writeCurve(was.fan_table, "restore"));
    }
    const limits = Object.keys(was).filter((k) => k.startsWith("feature:"));
    if (limits.length) done.push(...this.ensureCustom("restore"));
    for (const k of limits) done.push(this.writeLimit(k.slice(8), was[k], "restore"));
    done.push(this.setModeValue(was.power_mode ?? MODES.balanced, "restore"));
    for (const key of Object.keys(TARGETS)) if (key in was) done.push(...this.setDevice(key, was[key], "restore"));
    this.engine.forget();
    return done;
  }

  pauseVantage() {
    if (this.readOnly) throw new Refused(this.readOnly);
    this.vantage = "paused";
    this.engine.retryFailed();
    return VANTAGE.map(([name, start]) => this.record("vantage_pause", name, `${start}, running`,
      "disabled, stopped", "disabled, stopped", "applied"));
  }

  resumeVantage() {
    this.vantage = "running";
    return VANTAGE.map(([name, start]) => this.record("vantage_resume", name, "disabled, stopped",
      `${start}, running`, `${start}, running`, "applied"));
  }

  // ---- things that happen outside LOQsmith --------------------------------------------

  /** Fn+Q on a real LOQ: Balanced, Performance, Custom, Quiet, and round again. */
  pressFnQ() {
    const order = [2, 3, 255, 1], old = this.mode;
    this.mode = order[(order.indexOf(old) + 1) % 4];
    this.record("external_mode_change", "power_mode", old, null, this.mode, "observed",
      { source: "outside LOQsmith: Fn+Q, Lenovo Vantage or the firmware" });
  }

  installVantage(on) {
    this.vantage = on ? "running" : "none";
    this.force = false;
  }

  updateBios(on) { this.bios = on ? NEWER : TESTED; }

  // ---- once a second --------------------------------------------------------------------

  get cooling() {
    if (this.mode !== MODES.custom) return { quiet: 0.9, balanced: 1, performance: 1.12 }[this.modeName];
    const mean = this.levels.reduce((a, b) => a + b) / 10;
    return 1 + (mean - 5.2) / 2.8 * 0.3;
  }

  physics() {
    const t = this.t, noise = () => Math.random() - 0.5;
    const waves = 0.42 + 0.17 * Math.sin(t / 21) + 0.13 * Math.sin(t / 8.3 + 1) + 0.05 * noise();
    const want = this.game ? 0.93 + 0.05 * noise() : clamp(waves, 0.08, 0.8);
    this.load += (want - this.load) * 0.35;
    const spl = { quiet: 45, balanced: 54, performance: 60 }[this.modeName] ?? this.limits.cpu_spl;
    const share = this.plugged ? 1 : 0.6, fans = this.cooling;
    this.gpuLoad = clamp(this.game ? this.load + 0.04 : this.load * 0.85, 0, 0.99);
    const watts = 6 + (this.gpuLimit - 6.4) * share * this.gpuLoad + noise();
    this.watts += (watts - this.watts) * 0.45;
    let cpu = 40 + 52 * this.load ** 0.8 * (spl / 60) * share / fans;
    let gpu = 38 + 34 * (this.watts / 60) / fans;
    let speed = 0.12;
    if (this.blocked > 0) { cpu = 108; gpu = 84; speed = 0.34; this.blocked--; }
    const most = this.mode === MODES.custom ? this.limits.cpu_temp : 100;
    this.cpu = clamp(this.cpu + (Math.min(cpu, most - 2) - this.cpu) * speed + noise() * 0.7, 35, most);
    this.gpu = clamp(this.gpu + (gpu - this.gpu) * speed * 0.8 + noise() * 0.5, 34, 87);
    if (this.plugged) {
      const top = this.devices.battery_mode === "conservation" ? Math.max(80, this.percent) : 100;
      const pace = this.devices.battery_mode === "rapid" ? 0.12 : 0.05;
      if (this.percent < top - 0.6) this.percent = Math.min(100, this.percent + pace);
    } else this.percent = Math.max(6, this.percent - 0.05 * (0.5 + this.load));
    this.fps = this.game ? this.frames(noise) : null;
  }

  frames(noise) {
    const fps = this.game.fps * Math.sqrt(this.watts / 60) + 5 * noise();
    this.times ??= [];
    for (let i = 0; i < 16; i++) {
      this.times.push(1000 / fps * (1 + 0.16 * noise()) * (Math.random() < 0.012 ? 2.1 : 1));
    }
    this.times.splice(0, this.times.length - 160);
    return { fps, low1: fps * 0.7, frames: [...this.times] };
  }

  /** Custom mode ends by itself if the laptop stays too hot for three readings in a row. */
  watchdog() {
    this.hot = this.cpu >= CPU_MAX || this.gpu >= GPU_MAX ? this.hot + 1 : 0;
    if (this.hot < 3 || this.mode !== MODES.custom || this.readOnly) return null;
    this.setModeValue(MODES.balanced, "watchdog_revert", true);
    this.hot = 0;
    this.blocked = 0;
    return `CPU ${Math.round(this.cpu)} C / GPU ${Math.round(this.gpu)} C stayed too hot in Custom mode.`;
  }

  /** What the rules want now. Gives the changes that were made. */
  rules() {
    if (!this.engine.observe({ on_ac: this.plugged, running: this.game ? this.game.exes : [] })) return [];
    const done = [];
    for (const change of this.engine.plan(this.current(), RATES)) {
      this.reason = change.why;
      try {
        const { setting, value } = change;
        if (setting === "power_mode") this.setMode(value);
        else if (setting === "fans") this.fanPreset(value);
        else if (setting === "refresh_rate") this.setRate(value);
        else this.setDevice(setting === "keyboard_light" ? "keyboard_backlight" : setting, value);
        this.engine.note(change.text());
        done.push(change);
      } catch (e) { this.engine.failedChange(change, e.message); }
      this.reason = null;
    }
    return done;
  }

  tick() {
    this.t++;
    this.physics();
    return { alert: this.watchdog(), changes: this.rules() };
  }
}

/** One popup for a batch of rule changes. */
export function popupFor(changes) {
  const [first] = changes, words = { power_mode: (v) => v[0].toUpperCase() + v.slice(1),
    fans: (v) => `${v[0].toUpperCase()}${v.slice(1)} fans`, keyboard_light: (v) => `Light ${["off", "low", "high"][v]}`,
    refresh_rate: (v) => `${v} Hz` };
  const parts = changes.map((c) => (words[c.setting] || ((v) => short(c.setting, v)))(c.value));
  return ["rule", first.rule ? first.rule.name : `${first.ended} ended`,
    parts.slice(0, 3).join(" · ") + (parts.length > 3 ? ` +${parts.length - 3}` : "")];
}
