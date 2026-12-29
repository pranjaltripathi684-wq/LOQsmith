// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// The app's names for settings, and its journal in plain words (loqsmith/gui/pages.py, history.py).

import { C } from "./look.js";
import { FAN_PRESETS, LENOVO_CURVE, MODES } from "./laptop.js";

export const LABELS = {
  cpu_spl: ["CPU sustained power limit", "W"], cpu_sppt: ["CPU boost limit (slow PPT)", "W"],
  cpu_fppt: ["CPU fast boost limit", "W"], cpu_temp: ["CPU temperature limit", "°C"],
  gpu_boost: ["GPU Dynamic Boost", "W"], gpu_tgp: ["GPU TGP", "W"],
  gpu_temp: ["GPU temperature limit", "°C"], gpu_aux: ["GPU-related limit (meaning unconfirmed)", "W"],
};
export const TIPS = {
  cpu_spl: "The power the processor may use all the time.",
  cpu_sppt: "The power it may use for a while, until it has to go down to the sustained limit.",
  cpu_fppt: "The highest peak, for a few seconds.",
  cpu_temp: "The processor slows down so that it does not get hotter than this.",
  gpu_boost: "Extra power for the GPU, taken from what the processor does not need.",
  gpu_tgp: "The power the GPU may use without Dynamic Boost.",
  gpu_temp: "The GPU slows down so that it does not get hotter than this.",
};
export const withUnit = (key, value) => `${value} ${LABELS[key][1]}`;
export const cap = (s) => s.slice(0, 1).toUpperCase() + s.slice(1);
/** Without "CPU" or "GPU", which the card already says. */
export const shortName = (key) => cap(LABELS[key][0].replace(/^(CPU|GPU) /, ""));

export const RESULTS = { applied: ["Applied", "check", C.ok], blocked: ["Refused", "warning", C.warn],
  mismatch: ["Not accepted", "error", C.bad], failed: ["Failed", "error", C.bad],
  noop: ["Already set", "check", C.dim], observed: ["Changed elsewhere", "rule", C.info] };
const NAMES = { power_mode: "Power mode", "battery charge mode": "Battery charging",
  "keyboard backlight": "Keyboard light" };
const WHY = { restore: "Restore all", apply_preset: "Preset",
  enter_custom: "Limits and fan curves need Custom mode",
  watchdog_revert: "Too hot, so LOQsmith went back to Balanced" };
const VIA = { lighting: "set through Lenovo's lighting interface" };
const CURVES = [[LENOVO_CURVE, "Lenovo"], [FAN_PRESETS.cool, "Cool"], [FAN_PRESETS.max, "Max"]];

const keyOf = (target) => target.split(": ").at(-1).split(" (")[0];

export function settingOf(e) {
  if (e.action.startsWith("vantage_")) return "Lenovo Vantage";
  const key = keyOf(e.target);
  if (LABELS[key]) return LABELS[key][0];
  if (key.startsWith("fan ")) return "Fan curve";
  return NAMES[key] ?? cap(e.target);
}

function valueOf(e, value) {
  const key = keyOf(e.target);
  if (e.target === "power_mode") return cap(Object.keys(MODES).find((k) => MODES[k] === value));
  if (LABELS[key]) return withUnit(key, value);
  if (e.target === "keyboard backlight") return ["Off", "Low", "High"][value];
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (Array.isArray(value)) {
    return CURVES.find(([curve]) => String(curve) === String(value))?.[1] ?? value.join(" ");
  }
  return cap(String(value));
}

/** "Balanced → Quiet", or only the new value if there is nothing to compare it with. */
export function changeOf(e) {
  const back = e.readback, now = e.requested ?? back, same = (a, b) => String(a) === String(b);
  let words = valueOf(e, now);
  if (e.old != null && !same(e.old, now)) words = `${valueOf(e, e.old)} → ${words}`;
  if (back != null && !same(back, now)) words += `, but it is still ${valueOf(e, back)}`;
  return words;
}

/** Why it was changed, what went wrong, and through which of Lenovo's interfaces. */
export function noteOf(e) {
  const bits = [WHY[e.action]];
  if (e.action.startsWith("vantage_")) bits.push(e.target);
  bits.push(e.reason, e.error, e.note, VIA[e.via]);
  if ("lighting_level" in e) bits.push(`lighting interface reports ${e.lighting_level}`);
  if (e.status === "observed") bits.push(e.source);
  return cap(bits.filter(Boolean).join("; "));
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const timeOf = (e) => `${e.time.getDate()} ${MONTHS[e.time.getMonth()]}, ${e.time.toTimeString().slice(0, 8)}`;

export function fansFollow(st) {
  if (st.mode_name !== "custom") return "Fans follow Lenovo's curve for this mode";
  return { lenovo: "Fans follow Lenovo's curve for Custom mode", cool: "Fans follow the Cool curve",
    max: "Fans run at full speed", custom: "Fans follow your own curve" }[st.fan_choice];
}
