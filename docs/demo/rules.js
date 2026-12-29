// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// Automatic profiles: the app's rule engine (loqsmith/automation.py), line for line.

export const SETTINGS = ["power_mode", "fans", "battery_mode", "keyboard_light", "refresh_rate"];
export const NAMES = { power_mode: "Power mode", fans: "Fans", battery_mode: "Battery",
  keyboard_light: "Keyboard light", refresh_rate: "Refresh rate" };
const CHOICES = { power_mode: ["quiet", "balanced", "performance", "custom"],
  fans: ["lenovo", "cool", "max"], battery_mode: ["normal", "conservation", "rapid"] };
const RATE_WORDS = ["lowest", "highest"];
const LIGHT = ["off", "low", "high"];
export const MAX_RULES = 50, MAX_APPS = 20, MAX_NAME = 60;
const TICKS_TO_SWITCH = 2;
const APP = /^[A-Za-z0-9 _.()+-]{1,96}\.exe$/i, ID = /^[0-9a-f]{8}$/;

export const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(4)),
  (b) => b.toString(16).padStart(2, "0")).join("");
const title = (s) => String(s).replace(/[a-z]+/gi, (w) => w[0].toUpperCase() + w.slice(1).toLowerCase());

// ---- checking rules --------------------------------------------------------------------

export function checkValue(key, value) {
  if (CHOICES[key]) {
    if (!CHOICES[key].includes(value)) throw new Error(`${NAMES[key]}: one of ${CHOICES[key].join(", ")}`);
  } else if (key === "keyboard_light") {
    if (!Number.isInteger(value) || value < 0 || value > 15) throw new Error("Keyboard light: a level, 0 = off");
  } else if (key === "refresh_rate") {
    if (!RATE_WORDS.includes(value) && (!Number.isInteger(value) || value < 30 || value > 500)) {
      throw new Error("Refresh rate: lowest, highest or a rate in Hz");
    }
  } else throw new Error(`unknown setting '${key}'`);
  return value;
}

/** A clean copy of one rule, or an Error saying what is wrong with it. */
export function validateRule(raw) {
  const name = raw.name;
  if (typeof name !== "string" || !name.trim() || [...name].length > MAX_NAME) {
    throw new Error(`Name: 1 to ${MAX_NAME} characters`);
  }
  const id = raw.id || newId();
  if (!ID.test(id)) throw new Error("id: 8 hex digits");
  if (!["battery", "ac", "app"].includes(raw.when)) {
    throw new Error("When: on battery, plugged in, or when an app runs");
  }
  const apps = [];
  if (raw.when === "app") {
    const given = raw.apps;
    if (!Array.isArray(given) || given.length < 1 || given.length > MAX_APPS) {
      throw new Error(`Apps: 1 to ${MAX_APPS} program names, like game.exe`);
    }
    for (const app of given) {
      if (!APP.test(app.trim())) throw new Error(`Apps: '${app}' is not a program name like game.exe`);
      const clean = app.trim().toLowerCase();
      if (!apps.includes(clean)) apps.push(clean);
    }
  } else if (raw.apps?.length) throw new Error("Apps only go with 'when an app runs'");
  const wanted = raw.do || {};
  if (!Object.keys(wanted).length) throw new Error("Pick at least one setting to change");
  const values = {};
  for (const key of SETTINGS) if (key in wanted) values[key] = checkValue(key, wanted[key]);
  if (["cool", "max"].includes(values.fans)) {
    // LOQsmith's fan curves only run in Custom mode, and setting one switches to it
    values.power_mode ??= "custom";
    if (values.power_mode !== "custom") {
      throw new Error("Fans: the Cool and Max curves only run in Custom mode, so the power mode must "
        + "be Custom (or left out)");
    }
  }
  const clean = {};
  for (const key of SETTINGS) if (key in values) clean[key] = values[key];
  return { id, name: name.trim(), enabled: raw.enabled ?? true, when: raw.when, apps, do: clean };
}

// ---- rules in words --------------------------------------------------------------------

export const describeWhen = (rule) => (rule.when === "app" ? `When ${rule.apps.join(", ")} runs`
  : { battery: "On battery", ac: "Plugged in" }[rule.when]);

function describeValue(key, value) {
  if (key === "keyboard_light") return `light ${LIGHT[value] ?? value}`;
  if (key === "refresh_rate") return RATE_WORDS.includes(value) ? `${value} refresh` : `${value} Hz`;
  if (key === "fans") return `${value} fans`;
  if (key === "battery_mode") {
    return { conservation: "conserve battery", rapid: "rapid charge" }[value] ?? "normal charging";
  }
  return `${value} mode`;
}

export const describeDo = (rule) => Object.entries(rule.do).map(([k, v]) => describeValue(k, v)).join(", ");

/** One setting and value as a person would say it, for the activity log. */
export function short(key, value) {
  if (key === "power_mode") return `${title(value)} mode`;
  if (key === "fans") return value === "lenovo" ? "Lenovo's fan curve" : `${title(value)} fans`;
  if (key === "battery_mode") {
    return { conservation: "Conserve battery", rapid: "Rapid charge" }[value] ?? "Normal charging";
  }
  if (key === "keyboard_light") return `Keyboard light ${LIGHT[value] ?? value}`;
  return RATE_WORDS.includes(value) ? `${title(value)} refresh rate` : `${value} Hz`;
}

// ---- the engine ------------------------------------------------------------------------

/** One setting to change now. rule: the one asking for it, or null when the setting goes back to
 * what it was before (ended names the rule that ended). */
export class Change {
  constructor(setting, value, rule, ended = null) { Object.assign(this, { setting, value, rule, ended }); }
  get why() { return this.rule ? `Rule: ${this.rule.name}` : `Rule ended: ${this.ended}`; }
  text() {
    const what = short(this.setting, this.value);
    return this.rule ? `${this.rule.name}: ${what}` : `${this.ended} ended: ${what} (back to before)`;
  }
}

const matches = (rule, facts) => (rule.when === "battery" ? facts.on_ac === false
  : rule.when === "ac" ? facts.on_ac === true
    : rule.apps.some((app) => (facts.running || []).includes(app)));

export class Engine {
  constructor(rules = [], clock = () => new Date()) {
    this.rules = [...rules];
    this.active = {};                     // rule id -> the trigger holds
    this.streak = {};                     // rule id -> checks the trigger disagreed
    this.owner = {};                      // setting -> id of the rule that set it
    this.applied = {};                    // setting -> the value that rule set
    this.baseline = {};                   // setting -> value before any rule changed it
    this.failed = new Set();              // settings whose last change was refused
    this.log = [];
    this.names = Object.fromEntries(rules.map((r) => [r.id, r.name]));
    this.dirty = true;
    this.clock = clock;
  }

  setRules(rules) {
    this.rules = [...rules];
    for (const r of rules) this.names[r.id] = r.name;
    for (const id of Object.keys(this.active)) {
      const rule = rules.find((r) => r.id === id);
      if (!rule?.enabled) { delete this.active[id]; delete this.streak[id]; }
    }
    this.dirty = true;
  }

  /** Update which triggers hold. True when something started or stopped, or the rules changed. */
  observe(facts) {
    let changed = this.dirty;
    for (const r of this.rules) {
      const now = r.enabled && matches(r, facts);
      if (now === Boolean(this.active[r.id])) { this.streak[r.id] = 0; continue; }
      this.streak[r.id] = (this.streak[r.id] || 0) + 1;
      if (this.streak[r.id] >= TICKS_TO_SWITCH) {
        this.active[r.id] = now;
        this.streak[r.id] = 0;
        changed = true;
        this.note(`${r.name}: ${now ? "started" : "stopped"}`);
      }
    }
    return changed;
  }

  activeRules() { return this.rules.filter((r) => r.enabled && this.active[r.id]); }

  desired() {
    const want = {};
    for (const r of [...this.rules.filter((x) => x.when === "app"), ...this.rules.filter((x) => x.when !== "app")]) {
      if (r.enabled && this.active[r.id]) {
        for (const [key, value] of Object.entries(r.do)) want[key] ??= { rule: r, asked: value };
      }
    }
    return want;
  }

  static resolve(key, value, rates) {
    if (key !== "refresh_rate") return value;
    const all = [...new Set(rates || [])].sort((a, b) => a - b);
    if (!all.length) return null;
    if (value === "lowest") return all[0];
    if (value === "highest") return all.at(-1);
    return all.reduce((best, r) => (Math.abs(r - value) < Math.abs(best - value) ? r : best));
  }

  /** Settings to change now, in a safe order (power mode before fans). */
  plan(current, rates) {
    this.dirty = false;
    const want = this.desired(), changes = [];
    for (const key of SETTINGS) {
      const owner = this.owner[key];
      if (want[key]) {
        const { rule, asked } = want[key], value = Engine.resolve(key, asked, rates);
        if (value == null) {
          this.note(`${rule.name}: ${NAMES[key].toLowerCase()} skipped (the built-in screen is not active)`);
          continue;
        }
        if (owner === rule.id && this.applied[key] === value) continue;
        if (!(key in this.baseline)) this.baseline[key] = current[key] ?? null;
        this.owner[key] = rule.id;
        this.applied[key] = value;
        this.failed.delete(key);
        changes.push(new Change(key, value, rule));
      } else if (owner != null) {
        const ended = this.names[owner] ?? "a deleted rule";
        const back = this.baseline[key], now = current[key];
        if (now !== this.applied[key]) this.note(`${NAMES[key]} stays as you set it (${ended} ended)`);
        else if (back == null) {
          this.note(`${NAMES[key]} stays: no earlier value to go back to (${ended} ended)`);
        } else if (back !== now) changes.push(new Change(key, back, null, ended));
        delete this.owner[key];
        delete this.applied[key];
        delete this.baseline[key];
        this.failed.delete(key);
      }
    }
    return changes;
  }

  /** The change was refused (Lenovo Vantage running, for example). */
  failedChange(change, reason) {
    if (change.rule) this.failed.add(change.setting);
    this.note(`${change.text()}: not changed - ${reason}`);
  }

  retryFailed() {
    if (!this.failed.size) return;
    for (const key of this.failed) { delete this.owner[key]; delete this.applied[key]; }
    this.failed.clear();
    this.dirty = true;
  }

  /** After Restore all: nothing left for rules to undo. */
  forget() {
    this.owner = {};
    this.applied = {};
    this.baseline = {};
    this.failed.clear();
  }

  note(text) {
    this.log.push(`${this.clock().toTimeString().slice(0, 8)}  ${text}`);
    if (this.log.length > 40) this.log.shift();
  }
}
