// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Pranjal Tripathi
// LOQsmith's window, tray panel and pages (loqsmith/gui) around the made-up laptop of laptop.js.

import { FanCurve, LineChart } from "./charts.js";
import { EXTRA, GAMES, LAUNCHERS, SOURCES } from "./games.js";
import { icon } from "./icons.js";
import { FAN_PRESETS, LENOVO_CURVE, LIMITS, Laptop, PRESETS, RATES, RPM, STEP_TEMPS, VERSION,
  popupFor } from "./laptop.js";
import { DeviceView, Hologram } from "./picture.js";
import { MAX_NAME, NAMES, SETTINGS, describeDo, describeWhen, validateRule } from "./rules.js";
import { Overlay, Popup, TitlePlate, ringLogo, trayIcon } from "./screen.js";
import { LABELS, RESULTS, TIPS, cap, changeOf, fansFollow, noteOf, settingOf, shortName, timeOf,
  withUnit } from "./words.js";

const lap = new Laptop();
const small = window.matchMedia("(max-width: 900px)");
const CHECKED = "Every change is checked against the firmware's limits, read back and logged.";
const MODES = [["quiet", "Quiet"], ["balanced", "Balanced"], ["performance", "Performance"], ["custom", "Custom"]];

// ---- building the page -----------------------------------------------------------------------

/** An element: h("button.btn", { onclick }, "Words", child...). */
function h(what, props = {}, ...inside) {
  const [tag, ...classes] = what.split("."), el = document.createElement(tag || "div");
  if (classes.length) el.className = classes.join(" ");
  for (const [k, v] of Object.entries(props)) {
    if (k === "data") Object.assign(el.dataset, v);
    else if (k === "html") el.innerHTML = v;
    else if (k in el && !k.startsWith("aria")) el[k] = v;
    else if (v != null) el.setAttribute(k, v);
  }
  el.append(...inside.filter((x) => x != null));
  return el;
}

const button = (words, onclick, { kind = "", tip = "", mode = null, icon: name = null, size = 18 } = {}) => h(
  `button.btn${kind && `.${kind.split(" ").join(".")}`}`, { type: "button", onclick, title: tip,
    ...(mode ? { data: { mode } } : {}) }, name && icon(name, size), words);

/** A few choices in one track, of which one is active. */
function segments(options, chosen, { short = false, label = "", tips = {} } = {}) {
  const el = h(`div.seg${short ? ".short" : ""}`, { role: "group", "aria-label": label }), all = new Map();
  for (const [key, words] of options) {
    const b = button(words, () => chosen(key), { tip: tips[key] || "" });
    all.set(key, b);
    el.append(b);
  }
  return { el, choose: (key) => all.forEach((b, k) => b.setAttribute("aria-pressed", k === key)),
    allow: (on) => all.forEach((b) => { b.disabled = !on; }) };
}

const put = (el, words) => { if (el.textContent !== words) el.textContent = words; };
const canvas = (kind) => { const c = h("canvas"); return { box: h(`div.${kind}`, {}, c), c }; };
const select = (label, options, onchange) => h("select.field", { "aria-label": label, onchange },
  ...options.map(([value, words]) => h("option", { value }, words)));

// ---- changes ---------------------------------------------------------------------------------

const status = h("p.status", { role: "status" });
const popup = new Popup(h("canvas.popup", { hidden: true, "aria-hidden": "true" }), h("p.sr", { "aria-live": "polite" }));
let quiet = 0;

function tell(words, level) {
  status.textContent = words;
  status.dataset.level = level;
  clearTimeout(quiet);
  quiet = setTimeout(rest, 15000);
}
function rest() {
  status.textContent = lap.readOnly ? "On this laptop LOQsmith only reads." : CHECKED;
  status.dataset.level = "";
}

/** Try a change, say how it went, and show the popup if it was applied. */
function run(label, change, osd = null) {
  try {
    const done = change(), is = (kind) => done.some((e) => e.status === kind);
    const bad = done.filter((e) => e.status === "mismatch");
    if (bad.length) {
      tell(`${label}: the firmware did not accept ${bad.length > 1 ? `${bad.length} of ${done.length} settings` : settingOf(bad[0])}. `
        + "See History.", "error");
    } else tell(done.length ? is("applied") ? `${label} ✓` : `${label}: already set` : `${label}: nothing to do`, "ok");
    if (osd && is("applied")) popup.show(...osd, lap.modeName);
  } catch (e) {
    tell(e.vantage ? `${label}: not changed while Lenovo Vantage is running. Pause it, or allow changes anyway.`
      : `${label}: ${e.message}`, "warn");
  }
  refresh(true);
}

const ONOFF = (on, a, b) => (on ? a : b);
const CHARGING = { normal: "Normal charging", conservation: "Conservation mode", rapid: "Rapid charge" };
const act = {
  mode: (name) => run(`${cap(name)} mode`, () => lap.setMode(name)),
  fans: (name) => run(name === "lenovo" ? "Lenovo fan curve" : `${cap(name)} fan curve`, () => lap.fanPreset(name)),
  curve: (levels) => run("Fan curve", () => lap.setCurve(levels)),
  limits: (changes) => { const n = Object.keys(changes).length; run(`${n} setting${ONOFF(n > 1, "s", "")}`, () => lap.setLimits(changes)); },
  preset: (name, words) => run(`${words} preset`, () => lap.tuningPreset(name)),
  battery: (mode) => run(CHARGING[mode], () => lap.setDevice("battery_mode", mode), ["battery", "Battery", CHARGING[mode]]),
  light: (n) => { const words = ["Off", "Low", "High"][n];
    run(`Keyboard light ${words.toLowerCase()}`, () => lap.setDevice("keyboard_backlight", n), ["keyboard", "Keyboard backlight", words]); },
  rate: (hz) => run(`${hz} Hz`, () => lap.setRate(hz), ["display", "Refresh rate", `${hz} Hz`]),
  lock: (key, on) => {
    const [name, title, yes, no] = { fn_lock: ["Fn lock", "Fn lock", "On", "Off"],
      win_key_lock: ["Win key", "Windows key", "Locked", "Unlocked"], touchpad_lock: ["Touchpad", "Touchpad", "Locked", "Unlocked"] }[key];
    run(`${name} ${ONOFF(on, yes, no).toLowerCase()}`, () => lap.setDevice(key, on), ["lock", title, ONOFF(on, yes, no)]);
  },
  restore: () => run("Restored original settings", () => lap.restore()),
  pause: () => run("Pause Lenovo Vantage", () => lap.pauseVantage()),
  resume: () => run("Resume Lenovo Vantage", () => lap.resumeVantage()),
};

// ---- the tray panel's controls: also on the Dashboard of a phone ------------------------------

const TIP = { lenovo: "Lenovo's own fan curve",
  cool: "Faster fans than Lenovo's. This switches to Custom, the only mode with a fan curve of its own.",
  max: "All fans at full speed. This switches to Custom, the only mode with a fan curve of its own.",
  normal: "Charges to 100%", conservation: "Stops charging at about 80%, which makes the battery last more years",
  rapid: "Charges as fast as possible, which wears the battery more" };

function quickControls() {
  const tiles = MODES.map(([mode, words]) => button(words, () => act.mode(mode), { kind: "own", mode, icon: mode, size: 22 }));
  const fans = segments([["lenovo", "Lenovo"], ["cool", "Cool"], ["max", "Max"]], act.fans, { label: "Fans", tips: TIP });
  const battery = segments([["normal", "Normal"], ["conservation", "Conserve"], ["rapid", "Rapid"]], act.battery, { label: "Battery", tips: TIP });
  const screen = segments([[60, "60 Hz"], [144, "144 Hz"]], act.rate, { label: "Screen" });
  const hint = h("p.dim.hint"), row = (name, { el }, ...more) => h("div.row", {}, h("span.name", {}, name), el, ...more);
  const el = h("div.quick", {}, h("div.tiles", { role: "group", "aria-label": "Power mode" }, ...tiles),
    row("Fans", fans), row("Battery", battery, hint), row("Screen", screen));
  return { el, update(st, free) {
    tiles.forEach((b) => { b.setAttribute("aria-pressed", b.dataset.mode === st.mode_name); b.disabled = !free; });
    fans.choose(st.mode_name === "custom" ? st.fan_choice : "lenovo");
    battery.choose(st.devices.battery_mode);
    screen.choose(st.display.hz);
    fans.allow(free);
    battery.allow(free);
    put(hint, `${ONOFF(st.devices.battery_mode === "conservation", "Stops at about 80%, health", "Health")} ${st.battery.health}%, ${st.battery.cycles} cycles`);
  } };
}

// ---- Dashboard ---------------------------------------------------------------------------------

function dashboard() {
  const line = h("p.dim.fanline"), holo = canvas("holo"), picture = new Hologram(holo.c), quick = quickControls();
  const plots = [["cpu", "CPU", "°", 30, 100, [40, 70, 100]], ["gpu", "GPU", "°", 30, 100, [40, 70, 100]],
    ["gpu_w", "GPU power", " W", 0, 65, [0, 30, 60]]].map(([key, ...rest]) => {
    const { box, c } = canvas("chart");
    return { key, box, chart: new LineChart(c, ...rest) };
  });
  quick.el.classList.add("phone");
  return { el: h("section.page", {}, line, holo.box, quick.el, h("div.charts", {}, ...plots.map((p) => p.box))),
    update(st, free) {
      put(line, fansFollow(st));
      picture.update(st);
      quick.update(st, free);
      for (const { key, chart } of plots) chart.set(past[key], lap.t, st.mode_name, key === "gpu_w" ? st.sensors.gpu_limit : null);
    } };
}

// ---- Games -------------------------------------------------------------------------------------

const overlay = new Overlay(h("canvas.overlay", { hidden: true, "aria-hidden": "true" }));
const library = { games: [...GAMES], hidden: [], auto: true, chosen: "harbour" };
overlay.corner = small.matches ? "bottom-right" : "top-right";

function start(game) {
  lap.game = game;
  popup.show("game", "Starting", game.name, lap.modeName);
  says(profileOf(game)?.enabled
    ? `${game.name} is a made-up game. LOQsmith notices it, switches to its profile, and goes back when you close it.`
    : `${game.name} is a made-up game without a profile, so your settings stay as they are.`);
  refresh(true);
}
const profileOf = (game) => lap.engine.rules.find((r) => r.when === "app" && r.apps.some((a) => game.exes.includes(a)));

function gamesPage() {
  const search = h("input.field.grow", { type: "search", placeholder: "Search games", "aria-label": "Search games", oninput: fillShelf });
  const source = select("Which launcher's games are shown", [["", "All launchers"], ...Object.entries(SOURCES)], fillShelf);
  const unhide = button("Show hidden", () => { library.games.push(...library.hidden.splice(0)); fillShelf(); });
  const note = h("p.dim"), shelf = h("div.grid"), empty = h("p.nothing.text"), count = h("span.dim.count");
  const add = button("Add game…", () => {
    if (!library.games.includes(EXTRA)) library.games.push(EXTRA);
    library.chosen = EXTRA.key;
    add.disabled = true;
    say("In the app you pick a program here. The demo added Moss Garden.");
    fillShelf();
  }, { tip: "For a game that no launcher knows" });
  const say = (words) => { note.textContent = words; };
  const title = h("h2"), where = h("p.dim"), folder = h("p.dim"), runs = h("p.text"), profile = h("p.text");
  const play = button("Play", () => { start(chosen()); say(`Starting ${chosen().name}…`); }, { kind: "main wide" });
  const edit = button("Make a profile", () => editProfile(chosen()), { kind: "wide" });
  const hide = h("button.link", { type: "button", onclick: () => {
    const game = chosen();
    library.games = library.games.filter((x) => x !== game);
    if (game === EXTRA) add.disabled = false; else library.hidden.push(game);
    library.chosen = null;
    fillShelf();
  } }, "Hide");
  const chosen = () => library.games.find((x) => x.key === library.chosen);
  const size = segments([["fps", "FPS only"], ["line", "One line"], ["full", "Full"]], (v) => { overlay.shape = v; refresh(true); },
    { short: true, label: "Size of the overlay" });
  const corner = select("Corner of the screen for the overlay", [["top-right", "Top right"], ["top-left", "Top left"],
    ["bottom-right", "Bottom right"], ["bottom-left", "Bottom left"]], (e) => { overlay.corner = e.target.value; refresh(true); });
  const auto = h("input", { type: "checkbox", checked: true, onchange: () => { library.auto = auto.checked; refresh(true); } });
  corner.value = overlay.corner;

  function fillShelf() {
    const text = search.value.trim().toLowerCase();
    const shown = library.games.filter((x) => x.name.toLowerCase().includes(text) && (!source.value || x.source === source.value));
    shelf.replaceChildren(...shown.map((game) => h("button.game", { type: "button", html: game.logo, title: `${game.name} (${SOURCES[game.source]})`,
      "aria-label": game.name, "aria-pressed": game.key === library.chosen, ondblclick: () => play.click(),
      onclick: (e) => {
        library.chosen = game.key;
        shelf.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", b === e.currentTarget));
        details();
      } })));
    empty.hidden = shown.length > 0;
    empty.textContent = text ? `No game matches “${search.value.trim()}”.` : "No games found here.";
    count.textContent = `${library.games.length} games`;
    unhide.hidden = !library.hidden.length;
    unhide.textContent = `Show hidden (${library.hidden.length})`;
    details();
  }

  function details() {
    const game = chosen();
    for (const b of [play, edit, hide]) b.disabled = !game;
    title.textContent = game ? game.name : "Pick a game";
    for (const w of [where, folder, runs, profile]) w.hidden = !game;
    if (!game) return;
    const rule = profileOf(game);
    where.textContent = SOURCES[game.source];
    folder.textContent = game.folder;
    runs.textContent = `Runs as: ${game.exes.join(", ")}`;
    profile.textContent = rule ? `Profile: ${rule.name} (${rule.enabled ? "on" : "switched off"})`
      : "Profile: none. A profile switches settings while this game runs and puts them back afterwards.";
    edit.textContent = rule ? "Edit profile" : "Make a profile";
    hide.textContent = game.source === "manual" ? "Remove" : "Hide";
  }

  const launchers = LAUNCHERS.map(([name, letters]) => button(letters, () => say(`Opening ${name}… In this demo nothing opens.`), { tip: `Open ${name}` }));
  const el = h("section.page", {}, h("div.line.find", {}, search, unhide, source,
    button("Rescan", () => say(`${library.games.length} games found.`)), add),
  h("div.games.grow", {}, h("div.card.shelf", {}, h("div.launchers", {}, h("span.dim", {}, "Launchers"), ...launchers, count), shelf, empty),
    h("div.card.about", {}, title, where, folder, runs, profile, play, edit, h("div", {}, hide), note)),
  h("div.overlay-look", {}, h("label.check", {}, auto, "Show the performance overlay while I play"), size.el, corner));
  fillShelf();
  return { el, update() { size.choose(overlay.shape); details(); } };
}

// ---- Tuning ------------------------------------------------------------------------------------

const CHEVRON = (up) => `<svg viewBox="0 0 10 7"><path d="${up ? "M1 5.5l4-4 4 4" : "M1 1.5l4 4 4-4"}"/></svg>`;

/** One limit: a slider and a number, or a button for each value if the firmware takes only a few. */
function limitRow(key, edited) {
  const { min, max, own, allowed, note } = LIMITS[key], unit = LABELS[key][1], info = h("p.dim");
  const name = h("span.name.grow", { title: TIPS[key] || "" }, shortName(key));
  let value = own, now = own, show, controls, free = true;
  if (allowed) {
    const seg = segments(allowed.map((v) => [v, withUnit(key, v)]), (v) => { value = v; show(); edited(); }, { short: true, label: shortName(key) });
    controls = [h("div.line", {}, name, seg.el)];
    show = () => { seg.choose(value); seg.allow(free); };
  } else {
    const set = (v) => { value = Math.max(min, Math.min(max, Math.round(v) || min)); show(); edited(); };
    const slider = h("input", { type: "range", min, max, value: own, "aria-label": shortName(key), oninput: () => set(+slider.value) });
    const number = h("input", { type: "number", min, max, value: own, "aria-label": `${shortName(key)} in ${unit}`, onchange: () => set(+number.value) });
    const step = (d) => h("button", { type: "button", tabIndex: -1, html: CHEVRON(d > 0), "aria-label": d > 0 ? "More" : "Less", onclick: () => set(value + d) });
    const [more, less] = [step(1), step(-1)], part = (v) => (v - min) / (max - min);
    const mark = h("i.now"), box = h("div.slide", {}, slider, h("i.own", { style: `--p:${part(own)}` }), mark);
    controls = [h("div.line", {}, name, h("div.spin", {}, number, h("span", {}, unit), h("div", {}, more, less))), box];
    show = () => {
      slider.value = number.value = value;
      box.style.setProperty("--p", part(value));
      mark.style.setProperty("--p", part(now));
      mark.hidden = now === value;
      for (const x of [slider, number]) x.disabled = !free;
      more.disabled = !free || value === max;
      less.disabled = !free || value === min;
    };
  }
  const row = { key, el: h("div.limit", {}, ...controls, info, note && h("p.dim", {}, note)), get value() { return value; },
    get changed() { return value !== now; },
    /** New data keeps what you chose and have not applied. */
    load(next, keep, can) {
      if (!keep || value === now) value = next;
      now = next;
      free = can;
      info.textContent = `Now ${withUnit(key, now)}, Lenovo's value ${withUnit(key, own)}${allowed ? "" : `, allowed ${min} to ${withUnit(key, max)}`}`;
      show();
    } };
  return row;
}

function tuningPage() {
  const pending = h("span.text.grow"), order = ["cpu_spl", "cpu_sppt", "cpu_fppt", "cpu_temp", "gpu_boost", "gpu_tgp", "gpu_temp", "gpu_aux"];
  const rows = order.map((key) => limitRow(key, sync)), changes = () => Object.fromEntries(rows.filter((r) => r.changed).map((r) => [r.key, r.value]));
  const discard = button("Discard", () => { rows.forEach((r) => r.load(lap.limits[r.key], false, !lap.readOnly)); sync(); });
  const apply = button("Apply changes", () => act.limits(changes()), { kind: "main" });
  const presets = [["cool", "Cooler"], ["max-gpu", "More GPU power"]].map(([key, words]) => button(words, () => act.preset(key, words),
    { tip: `Sets at once: ${Object.entries(PRESETS[key]).map(([k, v]) => `${LABELS[k][0]} ${withUnit(k, v)}`).join(", ")}` }));
  function sync() {
    const n = Object.keys(changes()).length;
    pending.textContent = n ? `${n} change${n > 1 ? "s" : ""}, not applied yet` : "";
    apply.disabled = discard.disabled = !n || Boolean(lap.readOnly);
  }
  const card = (title, from, to) => h("div.card", {}, h("h2", {}, title), h("div.limits", {}, ...rows.slice(from, to).map((r) => r.el)));
  return { el: h("section.page", {}, h("p.text", {}, "These limits work in Custom mode, and applying them switches to it. Only values that your laptop's firmware allows can be chosen."),
    h("div.line", {}, h("span.name", {}, "Presets"), ...presets), h("div.two.grow", {}, card("Processor", 0, 4), card("Graphics", 4, 8)),
    h("div.line", {}, pending, discard, apply)),
  update(st, free) {
    rows.forEach((r) => r.load(lap.limits[r.key], true, free));
    presets.forEach((b) => { b.disabled = !free; });
    sync();
  } };
}

// ---- Fans --------------------------------------------------------------------------------------

function fansPage() {
  const { box, c } = canvas("curve"), words = h("span.text.grow"), curves = { lenovo: LENOVO_CURVE, ...FAN_PRESETS };
  let free = true, seen = null;
  const editor = new FanCurve(c, sync), equal = (a, b) => String(a) === String(b), unsaved = () => !equal(editor.levels, lap.levels);
  const presets = segments([["lenovo", "Lenovo"], ["cool", "Cool"], ["max", "Max"]], (key) => editor.put(curves[key]), { short: true, label: "Curves" });
  const discard = button("Discard", () => editor.put(lap.levels)), apply = button("Apply curve", () => act.curve(editor.levels), { kind: "main" });
  editor.data(LENOVO_CURVE, LENOVO_CURVE, RPM, STEP_TEMPS);
  function sync() {
    presets.choose(Object.keys(curves).find((k) => equal(curves[k], editor.levels)));
    apply.disabled = discard.disabled = !free || !unsaved();
    words.textContent = unsaved() ? "Not applied yet" : lap.modeName === "custom" ? "The fans follow this curve now" : "Used as soon as Custom mode is on";
  }
  return { el: h("section.page", {}, h("p.text", {}, "Both fans follow this curve in Custom mode, and applying it switches to it. No point can go below Lenovo's curve; for quieter fans use Quiet mode."),
    box, h("div.under", {}, presets.el, words, discard, apply)),
  update(st, can) {
    free = can;
    if (!equal(seen, lap.levels)) { seen = [...lap.levels]; editor.levels = [...seen]; }
    presets.allow(free);
    if (editor.mode !== st.mode_name || editor.live !== free || !c.width) { editor.mode = st.mode_name; editor.live = free; }
    editor.draw();
    sync();
  } };
}

// ---- Device ------------------------------------------------------------------------------------

function devicePage() {
  const { box, c } = canvas("view"), view = new DeviceView(c), about = h("p.dim");
  const battery = segments([["normal", "Normal"], ["conservation", "Conservation"], ["rapid", "Rapid charge"]], act.battery, { label: "Battery", tips: {
    normal: "Charges to 100%.", conservation: "Stops at about 80% while plugged in, so the battery ages more slowly. Best if the laptop is mostly on its charger.",
    rapid: "Charges faster, with more heat. Turns conservation off." } });
  const light = segments([[0, "Off"], [1, "Low"], [2, "High"]], act.light, { label: "Keyboard light" });
  const screen = segments(RATES.map((hz) => [hz, `${hz} Hz`]), act.rate, { label: "Refresh rate" });
  const locks = [["fn_lock", "Fn lock", "F1 to F12 work without holding Fn"], ["win_key_lock", "Windows key lock", "The key does nothing, so it can't stop a game"],
    ["touchpad_lock", "Touchpad lock", "The touchpad stops responding"]].map(([key, name, note]) => ({ key, el: h("button.switch", { type: "button", role: "switch",
    onclick: () => act.lock(key, !lap.devices[key]) }, h("i"), h("b", {}, name), h("small", {}, note)) }));
  return { el: h("section.page", {}, h("div.device.grow", {}, h("div.cards", {},
    h("div.card", {}, h("h2", {}, "Battery"), battery.el, about),
    h("div.card", {}, h("h2", {}, "Keyboard and touchpad"), h("div.line", {}, h("span.name", {}, "Light"), h("div.grow", {}, light.el)), ...locks.map((l) => l.el)),
    h("div.card", {}, h("h2", {}, "Built-in screen"), screen.el, h("p.dim", {}, "A lower rate saves battery, a higher one makes games and scrolling smoother."))),
  h("div.right", {}, box, h("p.dim", {}, "Battery, keyboard and touchpad changes are read back and logged, and Restore all puts them back. The refresh rate is a normal Windows setting.")))),
  update(st, free) {
    const b = st.battery;
    view.update(st);
    battery.choose(st.devices.battery_mode);
    light.choose(st.devices.keyboard_backlight);
    screen.choose(st.display.hz);
    battery.allow(free);
    light.allow(free);
    for (const { key, el } of locks) { el.setAttribute("aria-checked", st.devices[key]); el.disabled = !free; }
    put(about, `${Math.round(b.percent)}% charged, ${b.on_ac ? "plugged in" : "on battery"}. Health ${b.health}% (${b.full.toFixed(1)} of ${b.design.toFixed(1)} Wh). Charged ${b.cycles} times.`);
  } };
}

// ---- Automation --------------------------------------------------------------------------------

const OPTIONS = {
  power_mode: MODES, fans: [["lenovo", "Lenovo's curve"], ["cool", "Cool"], ["max", "Max"]],
  battery_mode: [["normal", "Normal"], ["conservation", "Conserve (stops at about 80%)"], ["rapid", "Rapid charge"]],
  keyboard_light: [[0, "Off"], [1, "Low"], [2, "High"]],
  refresh_rate: [["lowest", "Lowest"], ["highest", "Highest"], ...RATES.map((hz) => [hz, `${hz} Hz`])],
};

/** Edit one rule. It is checked with the same rules as in the app before the dialog closes. */
function editRule(rule, done) {
  const title = rule.id ? "Edit rule" : "New rule", error = h("p.error", { role: "alert", hidden: true });
  const name = h("input.field.grow", { value: rule.name || "", maxLength: MAX_NAME, placeholder: "For example Gaming, or On battery", "aria-label": "Name of the rule" });
  const apps = h("input.field", { value: (rule.apps || []).join(", "), placeholder: "game.exe, launcher.exe", "aria-label": "Apps, with commas between them" });
  const pick = select("Add a running app", [["", "Add a running app…"], ...library.games.map((x) => [x.exes[0], x.exes[0]])], () => {
    const have = apps.value.split(",").map((a) => a.trim()).filter(Boolean);
    if (pick.value && !have.includes(pick.value)) have.push(pick.value);
    apps.value = have.join(", ");
    pick.value = "";
  });
  let when = rule.when || "battery";
  const triggers = segments([["battery", "On battery"], ["ac", "Plugged in"], ["app", "While an app runs"]], (key) => { when = key; sync(); }, { label: "When" });
  const sync = () => { triggers.choose(when); apps.disabled = pick.disabled = when !== "app"; };
  const sets = SETTINGS.map((key) => {
    const box = h("input", { type: "checkbox", checked: key in (rule.do || {}), onchange: () => { value.disabled = !box.checked; } });
    const value = select(NAMES[key], OPTIONS[key], null);
    if (box.checked) value.value = rule.do[key]; else value.disabled = true;
    return { key, box, value, get: () => OPTIONS[key].find(([v]) => String(v) === value.value)[0] };
  });
  const save = () => {
    try {
      done(validateRule({ ...(rule.id ? { id: rule.id } : {}), name: name.value, enabled: rule.enabled ?? true, when,
        apps: when === "app" ? apps.value.split(",").map((a) => a.trim()).filter(Boolean) : [],
        do: Object.fromEntries(sets.filter((s) => s.box.checked).map((s) => [s.key, s.get()])) }));
      box.close();
    } catch (e) { error.textContent = e.message; error.hidden = false; }
  };
  const box = h("dialog", { onclose: () => box.remove() }, h("form.edit", { onsubmit: (e) => { e.preventDefault(); save(); } }, h("h2", {}, title),
    h("div.line", {}, h("span.name", {}, "Name"), name),
    h("div.card", {}, h("h2", {}, "When"), triggers.el, h("div.pick", {}, apps, pick)),
    h("div.card", {}, h("h2", {}, "Change"), h("div.sets", {}, ...sets.flatMap((s) => [h("label.check", {}, s.box, NAMES[s.key]), s.value]))),
    h("p.dim", {}, "When the rule ends, each setting goes back to what it was before, unless you changed it yourself. The Cool and Max fan curves run in Custom mode."),
    error, h("div.end", {}, button("Cancel", () => box.close()), h("button.btn.main", { type: "submit" }, "Save rule"))));
  sync();
  document.body.append(box);
  box.showModal();
}

/** A game's profile: edit its rule, or start one with sensible gaming settings filled in. */
function editProfile(game) {
  const rule = profileOf(game);
  if (rule) editRule(rule, (next) => setRules(lap.engine.rules.map((r) => (r.id === rule.id ? next : r))));
  else {
    editRule({ name: game.name, when: "app", apps: game.exes, do: { power_mode: "performance", refresh_rate: "highest" } },
      (next) => setRules([...lap.engine.rules, next]));
  }
}

function setRules(rules) { lap.engine.setRules(rules); refresh(true); }

function automationPage() {
  let chosen = null, shown = "";
  const body = h("tbody"), log = h("ul"), rules = () => lap.engine.rules, at = () => rules().findIndex((r) => r.id === chosen);
  const none = h("p.nothing.text", { hidden: true }, "No rules yet. Add one for the time on battery, or for a game.");
  const edit = () => { const rule = rules()[at()]; if (rule) editRule(rule, (next) => setRules(rules().map((r) => (r.id === rule.id ? next : r)))); };
  const move = (step) => {
    const list = [...rules()], i = at(), j = i + step;
    if (i < 0 || !list[j]) return;
    [list[i], list[j]] = [list[j], list[i]];
    setRules(list);
  };
  const buttons = [button("Edit…", edit), button("Delete", () => setRules(rules().filter((r) => r.id !== chosen))),
    button("Move up", () => move(-1)), button("Move down", () => move(1))];
  const table = h("table.rules", {}, h("thead", {}, h("tr", {}, ...["On", "Rule", "When", "Changes"].map((w) => h("th", {}, w)))), body);
  return { el: h("section.page", {}, h("p.text", {}, "Rules change settings by themselves, when you unplug or while a game runs, and put them back afterwards. If two of them disagree, app rules win over power rules, then the one that is higher in the list."),
    h("div.card.table.rules-card", { style: "flex:3;min-height:130px" }, table, none),
    h("div.actions", {}, button("Add rule…", () => editRule({}, (next) => { chosen = next.id; setRules([...rules(), next]); }), { kind: "main" }), ...buttons),
    h("div.card.activity", { style: "flex:2;min-height:110px" }, h("h2", {}, "Recent activity"), log)),
  update() {
    const active = lap.engine.activeRules().map((r) => r.id), id = JSON.stringify([rules(), active, chosen]);
    if (id !== shown) {
      shown = id;
      body.replaceChildren(...rules().map((rule) => h("tr", { "aria-selected": rule.id === chosen, ondblclick: edit,
        onclick: () => { chosen = rule.id; this.update(); } },
      h("td", {}, h("input.tick", { type: "checkbox", checked: rule.enabled, "aria-label": `Rule ${rule.name}`, onclick: (e) => e.stopPropagation(),
        onchange: (e) => setRules(rules().map((r) => (r.id === rule.id ? { ...r, enabled: e.target.checked } : r))) })),
      h("td", {}, h(`span.name${active.includes(rule.id) ? ".on" : ""}`, {}, rule.name)), h("td", {}, describeWhen(rule)), h("td", {}, cap(describeDo(rule))))));
      table.hidden = !rules().length;
      none.hidden = !table.hidden;
      buttons.forEach((b) => { b.disabled = at() < 0; });
    }
    const lines = [...lap.engine.log].reverse();
    if (log.childElementCount !== Math.max(1, lines.length) || log.firstChild?.textContent !== lines[0]) {
      log.replaceChildren(...(lines.length ? lines : ["Nothing yet."]).map((w) => h("li", {}, w)));
    }
  } };
}

// ---- History -----------------------------------------------------------------------------------

function historyPage() {
  const body = h("tbody"), restore = button("Restore all", act.restore,
    { tip: "Puts back the mode, limits, fan curve, battery and keyboard settings from before LOQsmith's first change" });
  let shown = "";
  const filter = select("Which entries are shown", [["", "All entries"], ...Object.entries(RESULTS).map(([k, [name]]) => [k, name])], () => fillTable());
  function fillTable() {
    const id = [lap.journal.length, lap.journal.at(-1)?.time.getTime(), filter.value].join();
    if (id === shown) return;
    shown = id;
    body.replaceChildren(...[...lap.journal].reverse().filter((e) => !filter.value || e.status === filter.value).map((e) => {
      const [words, sign, color] = RESULTS[e.status], mark = icon(sign, 14, 1.7);
      mark.style.color = color;
      return h("tr", {}, h("td", {}, timeOf(e)), h("td", {}, settingOf(e)), h("td", {}, changeOf(e)),
        h("td", {}, h("span.result", {}, mark, words)), h("td", {}, noteOf(e)));
    }));
  }
  return { el: h("section.page", {}, h("div.line.head-line", {}, h("p.text.grow", {}, "Every change LOQsmith tried, refused ones too."), filter, restore),
    h("div.card.table.grow", {}, h("table.history", {}, h("thead", {}, h("tr", {}, ...["Time", "Setting", "Change", "Result", "Note"].map((w) => h("th", {}, w)))), body))),
  update(st, free) { fillTable(); restore.disabled = !free; } };
}

// ---- the window --------------------------------------------------------------------------------

const past = { cpu: [], gpu: [], gpu_w: [] };
function keepReading() {
  for (const [key, v] of [["cpu", lap.cpu], ["gpu", lap.gpu], ["gpu_w", lap.watts]]) {
    past[key].push([lap.t, v]);
    while (lap.t - past[key][0][0] > 300) past[key].shift();
  }
}
for (let i = 0; i < 300; i++) { lap.t++; lap.physics(); if (i % 2) keepReading(); }

const PAGES = [["dashboard", "Dashboard", dashboard], ["games", "Games", gamesPage], ["tuning", "Tuning", tuningPage], ["fans", "Fans", fansPage],
  ["device", "Device", devicePage], ["automation", "Automation", automationPage], ["history", "History", historyPage]]
  .map(([key, name, make]) => ({ key, name, ...make() }));
let page = PAGES[0], st;

const heading = h("h1.sr"), plateBox = canvas("plate"), plate = new TitlePlate(plateBox.c);
const modeButtons = MODES.map(([mode, words]) => button(words, () => act.mode(mode), { kind: "own", mode, icon: mode }));
const menu = PAGES.map((p) => h("button", { type: "button", onclick: () => open(p) }, icon(p.key, 19), p.name));
const activeRule = h("p.rule", { hidden: true }, h("span"), icon("rule", 15));
const pausedLine = h("p.dim", { hidden: true }, "Lenovo Vantage is paused ", h("button.link", { type: "button", onclick: act.resume,
  title: "LOQsmith paused it so that it can't change your settings. Its updates and warranty pages work again once it is resumed." }, "Resume it"));
const bannerWords = h("p"), pauseButton = button("Pause Vantage", act.pause, { kind: "own warn",
  tip: "Stops Lenovo Vantage's background services until you resume them. Nothing is uninstalled, and every step is logged." });
const allow = h("input", { type: "checkbox", onchange: () => { lap.force = allow.checked; if (allow.checked) lap.engine.retryFailed(); refresh(true); } });
const allowLabel = h("label.check", { title: "Write even while Vantage runs. It may undo your changes." }, allow, "Allow changes anyway");
const banner = h("div.banner", { hidden: true, role: "status" }, bannerWords, pauseButton, allowLabel);

document.getElementById("app").append(
  h("div.side", {}, h("div.logo", { html: `LOQsmith ${ringLogo(32)}` }), h("nav.menu", { "aria-label": "Pages" }, ...menu),
    h("p.says", { role: "status", hidden: small.matches }, "Pick a power mode, open Fans and drag the curve, or use the buttons below."),
    h("div.foot", {}, activeRule, pausedLine, h("p.dim.version", {}, `Version ${VERSION}`))),
  h("div.main", {}, heading, h("div.top", {}, plateBox.box, h("div.modes", { role: "group", "aria-label": "Power mode" }, ...modeButtons)),
    banner, h("div.pages", {}, ...PAGES.map((p) => p.el)), status),
  overlay.canvas);

function open(next) {
  page = next;
  history.replaceState(null, "", next === PAGES[0] ? location.pathname : `#${next.key}`);
  if (small.matches) window.scrollTo({ top: 0 });
  refresh(true);
  menu[PAGES.indexOf(next)].scrollIntoView({ block: "nearest", inline: "center" });
}

/** Show the laptop as it is now. */
function refresh() {
  st = lap.state();
  const free = !st.read_only;
  document.documentElement.dataset.mode = st.mode_name;
  PAGES.forEach((p, i) => { p.el.hidden = p !== page; if (p === page) menu[i].setAttribute("aria-current", "page"); else menu[i].removeAttribute("aria-current"); });
  put(heading, page === PAGES[0] ? `${cap(st.mode_name)} mode` : page.name);
  plate.set(page === PAGES[0] ? cap(st.mode_name) : page.name, st.mode_name);
  modeButtons.forEach((b) => { b.setAttribute("aria-pressed", b.dataset.mode === st.mode_name); b.disabled = !free; });
  const names = lap.engine.activeRules().map((r) => r.name).join(", ");
  activeRule.hidden = !names;
  put(activeRule.firstChild, names);
  pausedLine.hidden = !st.vantage_paused;
  banner.hidden = free && !st.conflicts.length;
  pauseButton.hidden = allowLabel.hidden = !free;
  allow.checked = st.force;
  put(bannerWords, st.read_only || "Lenovo Vantage is running and controls the same settings, so changes are refused.");
  if (status.dataset.level === "") rest();
  page.update(st, free);
  overlay.update(st.game && library.auto ? st : null);
  panel.update(st, free, names);
  events.update();
}

// ---- the tray panel ----------------------------------------------------------------------------

const panel = (() => {
  const holo = canvas("holo"), picture = new Hologram(holo.c), quick = quickControls(), rule = h("span.rule", { hidden: true }, h("span"), icon("rule", 17));
  const restore = button("Restore all", act.restore, { kind: "wide" });
  const el = h("div.panel", { hidden: true, role: "dialog", "aria-label": "LOQsmith's tray panel", id: "panel" },
    h("div.logo", {}, h("span", {}, "LOQsmith"), h("span", { html: ringLogo(33) }), rule), holo.box, quick.el,
    h("div.pair", {}, restore, button("Open LOQsmith", () => { panel.show(false); open(PAGES[0]); }, { kind: "main wide" })));
  document.body.append(el, popup.canvas, popup.aloud);
  document.addEventListener("pointerdown", (e) => { if (!el.hidden && !el.contains(e.target) && !e.target.closest(".tray button")) panel.show(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") panel.show(false); });
  return { el, show(on) { el.hidden = !on; events.trayButton.setAttribute("aria-expanded", on); if (on) refresh(true); },
    update(state, free, names) {
      if (el.hidden) return;
      picture.update(state);
      quick.update(state, free);
      restore.disabled = !free;
      rule.hidden = !names;
      put(rule.firstChild, names);
    } };
})();

// ---- things that happen to the laptop ----------------------------------------------------------

const bubble = document.querySelector(".says");
let talking = 0;
function says(words) {
  bubble.textContent = words;
  bubble.hidden = false;
  clearTimeout(talking);
  talking = setTimeout(() => { bubble.hidden = true; }, 9000);
}

const events = (() => {
  const watching = (when) => lap.engine.rules.some((r) => r.enabled && r.when === when);
  const event = (name, words, onclick) => h("button", { type: "button", onclick, "aria-pressed": "false" }, icon(name, 17), h("span", {}, words));
  const plug = event("battery", "Unplug the charger", () => {
    lap.plugged = !lap.plugged;
    if (!lap.plugged) says(watching("battery") ? "The charger is out. LOQsmith checks twice, then its rule for battery power takes over." : "The charger is out. No rule is switched on for that, so your settings stay.");
    else says(watching("battery") ? "The charger is back. The rule ends and puts your settings back." : "The charger is back.");
    refresh(true);
  });
  const game = event("games", "Start a game", () => {
    if (lap.game) { says(profileOf(lap.game)?.enabled ? "The game is closed, so its profile ends and your settings come back." : "The game is closed."); lap.game = null; refresh(true); } else start(library.games.find((x) => x.key === "harbour") || library.games[0] || EXTRA);
  });
  const keys = event("keyboard", "Press Fn+Q", () => {
    lap.pressFnQ();
    says("On a real LOQ, Fn+Q changes the power mode. LOQsmith follows it and notes it in History.");
    refresh(true);
  });
  const hot = event("performance", "Overheat it", () => {
    if (lap.readOnly) { says("LOQsmith only reads on an untested BIOS, so its heat protection is off too. Go back to the tested BIOS first."); return; }
    if (lap.mode !== 255) { try { lap.setMode("custom"); } catch { lap.mode = 255; } }
    lap.blocked = 45;
    says("The air vents are blocked. After three readings of 95° or more, LOQsmith leaves Custom mode by itself.");
    if (page !== PAGES[0]) open(PAGES[0]); else refresh(true);
  });
  const vantage = event("lock", "Install Lenovo Vantage", () => {
    lap.installVantage(lap.vantage === "none");
    says(lap.vantage === "running" ? "Lenovo's own app controls the same settings, so LOQsmith refuses changes until you pause it. Try a power mode."
      : "Lenovo Vantage is gone, so changes work again.");
    refresh(true);
  });
  const bios = event("device", "Update the BIOS", () => {
    lap.updateBios(!lap.readOnly);
    says(lap.readOnly ? "A new BIOS may use the same numbers for something else. Until it has been tested, LOQsmith only reads."
      : "Back on the BIOS that LOQsmith was tested with.");
    rest();
    refresh(true);
  });
  const trayButton = h("button", { type: "button", title: "LOQsmith", "aria-label": "Open LOQsmith's tray panel", "aria-expanded": "false", "aria-controls": "panel",
    onclick: () => panel.show(panel.el.hidden) }), clock = h("time");
  const label = (b, on, words) => { b.setAttribute("aria-pressed", on); put(b.lastChild, words); };
  const el = document.getElementById("events");
  keys.removeAttribute("aria-pressed");
  hot.removeAttribute("aria-pressed");
  el.append(h("h2", {}, "Make something happen"), h("div.happen", {}, plug, game, keys, hot, vantage, bios), h("div.tray", {}, trayButton, clock));
  return { trayButton, update() {
    label(plug, !lap.plugged, lap.plugged ? "Unplug the charger" : "Plug it in again");
    label(game, Boolean(lap.game), lap.game ? `Close ${lap.game.name}` : "Start a game");
    label(vantage, lap.vantage !== "none", lap.vantage === "none" ? "Install Lenovo Vantage" : "Remove Lenovo Vantage");
    label(bios, Boolean(lap.readOnly), lap.readOnly ? "Go back to the tested BIOS" : "Update the BIOS");
    const mode = lap.modeName;
    if (trayButton.dataset.of !== mode) { trayButton.dataset.of = mode; trayButton.innerHTML = trayIcon(mode); }
    trayButton.title = `LOQsmith: ${cap(mode)}  |  CPU ${Math.round(lap.cpu)}°C  GPU ${Math.round(lap.gpu)}°C`;
    put(clock, new Date().toTimeString().slice(0, 5));
  } };
})();

function alarm(message) {
  const old = document.querySelector(".toast");
  old?.remove();
  const toast = h("div.toast", { role: "alert" }, icon("warning", 26, 1.7), h("b", {}, "LOQsmith switched to Balanced"), h("p", {}, message));
  document.body.append(toast);
  setTimeout(() => toast.remove(), 9000);
}

// ---- once a second -----------------------------------------------------------------------------

function tick() {
  const { alert, changes } = lap.tick();
  keepReading();
  if (alert) alarm(alert);
  if (changes.length) popup.show(...popupFor(changes), lap.modeName);
  refresh();
}

const about = document.getElementById("about");
document.getElementById("about-open").onclick = () => about.showModal();
about.addEventListener("click", (e) => { if (e.target === about) about.close(); });

rest();
page = PAGES.find((p) => p.key === location.hash.slice(1)) || PAGES[0];
refresh(true);
const drawn = ["450 14px DINish", "500 14px DINish", "650 31px DINish"].map((f) => document.fonts.load(f));
Promise.all(drawn).then(() => { plate.mode = null; refresh(true); });
setInterval(() => { if (!document.hidden) tick(); }, 1000);
